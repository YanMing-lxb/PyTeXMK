"""PyTeXMK 应用路径相关工具。

下面这段是原来的模块说明，解释为什么把“路径身份”与“相对化”放在同一层：


跨平台的“文件身份”与“相对化”工具（性能关键的路径层）。

为什么单独一个模块
------------------
“这个路径是不是同一个文件”和“这个文件在项目里的相对位置”是两件事，
历史上都交给 ``Path.resolve()`` 回答：

* identity 需要 resolve —— 但 resolve 每个路径都要对**每一段目录**做一次
  ``lstat``（Windows 上还走 ``GetFinalPathNameByHandle``，实测 0.26 ms/次，
  一个 1000 条 INPUT 的 ``.fls`` 就要 0.26 s，且一轮编译会算两遍）；
* 展示需要 resolve —— 但它只在少数地方需要（根目录、``-output-directory``、
  相对化），可以按**目录**缓存，而不是按文件。

这里把两者拆开：

``file_key(path)``
    跨平台文件身份。存在且 ``st_ino`` 可用时返回 ``("ino", st_dev, st_ino)``：
    符号链接、大小写变体（macOS 默认大小写不敏感）、APFS 的 NFD 文件名、
    bind mount 的同一文件，都会收敛到同一个键。只有文件缺失/``st_ino`` 为 0
    （部分 SMB/FUSE 挂载）时才回退到规范化的路径字符串。

``PathContext``
    绑定一个项目根，``root`` 与 ``root_real`` 各解析一次；``real_dir()`` 按目录
    缓存 ``realpath``。这样 hot path 上零 resolve，同时保留
    macOS ``/tmp → /private/var``、Linux ``~/work → /mnt/data/work`` 的相对化能力。

设计约束（改这里必须一起守住）
------------------------------
1. 身份只用于去重与缓存键，**不能**用于展示：展示路径始终保留调用方给的形式。
2. 回退键最小化：只做 ``normpath+abspath``；macOS 额外做 NFC 归一化。
   不要加 ``casefold`` —— macOS 可以是大小写敏感卷，折叠会合并两个真实文件。
3. 不在这里猜缓存失效：内容缓存的作用域由调用方（编译轮次）显式管理。"""

import importlib.resources
import os
import sys
import unicodedata
from pathlib import Path

from pytexmk.base.i18n import set_language

_ = set_language("paths")


def get_app_path():
    """获取 PyTeXMK 应用根路径（兼容 Nuitka 打包/frozen 运行）。"""
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(importlib.resources.files("pytexmk"))

# ---------------------------------------------------------------------------
# 文件身份与相对化（原 pathid.py）
# ---------------------------------------------------------------------------

#: `file_key` 的两种前缀，方便调用方断言与日志排查
_KEY_INODE = "ino"
_KEY_PATH = "path"


def _fallback_key(path: str | os.PathLike[str]) -> tuple[str, str]:
    """stat 不可用时的身份：规范化路径字符串。"""
    normalized = os.path.normpath(os.path.abspath(os.fspath(path)))
    if sys.platform == "darwin":
        # APFS/HFS+ 的文件名在 readdir 里是 NFD，而用户输入/TeX 记录可能是 NFC
        normalized = unicodedata.normalize("NFC", normalized)
    return (_KEY_PATH, normalized)


def file_key(
    path: str | os.PathLike[str],
    st: os.stat_result | None = None,
) -> tuple[str, ...]:
    """返回跨平台稳定的文件身份键（可哈希，可直接放进 ``set``/``dict``）。

    ``st`` 允许调用方复用刚刚做过的 ``os.stat``：快照本来就需要
    ``st_size``/``st_mtime_ns``，不必为一个身份再 stat 一次。
    """
    if st is None:
        try:
            st = os.stat(path)
        except OSError:
            return _fallback_key(path)
    ino = getattr(st, "st_ino", 0)
    if ino:
        return (_KEY_INODE, st.st_dev, ino)
    # Windows 的网络盘、部分 FUSE/SMB 挂载会给出 st_ino == 0
    return _fallback_key(path)


def stat_or_none(path: str | os.PathLike[str]) -> os.stat_result | None:
    """``os.stat`` 的容错版：缺失/无权限返回 ``None``，不抛异常。"""
    try:
        return os.stat(path)
    except OSError:
        return None


class PathContext:
    """项目根的相对化上下文：根解析一次，其余按**目录**缓存。"""

    def __init__(self, root: str | os.PathLike[str] = ".") -> None:
        """绑定根目录；``root_real`` 用于处理符号链接根（macOS ``/private/var``）。"""
        self.root = Path(root)
        try:
            self.root_real = Path(os.path.realpath(self.root))
        except OSError:
            self.root_real = self.root
        self._real_dirs: dict[str, Path] = {}

    def real_dir(self, directory: str | os.PathLike[str]) -> Path:
        """把目录解析成真实路径；同一目录只解析一次（不是每个文件一次）。"""
        key = os.fspath(directory)
        cached = self._real_dirs.get(key)
        if cached is None:
            try:
                cached = Path(os.path.realpath(key))
            except OSError:
                cached = Path(key)
            self._real_dirs[key] = cached
        return cached

    def relative(self, path: str | os.PathLike[str]) -> Path | None:
        """相对化；根是符号链接时两种形式都试，失败返回 ``None``。"""
        candidate = Path(path)
        for base in (self.root, self.root_real):
            try:
                return candidate.relative_to(base)
            except ValueError:
                continue
        return None

    def display(self, path: str | os.PathLike[str]) -> Path:
        """展示用路径：能相对化就相对化，否则保留原样（不报错、不改写）。"""
        return self.relative(path) or Path(path)
