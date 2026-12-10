import argparse
import glob
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.config import (
    ICON_FILE,
    PROJECT_NAME,
    ROOT_DIR,
    SRC_DATA_DIR,
    SRC_ENTRY_POINT,
    SRC_LOCALE_DIR,
    __team__,
    __version__,
)
from shared.utils import PerformanceTracker, console, delete_folder, run_command

tracker = PerformanceTracker()

# ---------------------------------------------------------------------------
# 冻结产物排除清单（--exclude-module）。
# 分组登记，每加一组必须重新打包并过验收门禁；失败只回退当前组，不连带
# 已验证组。判定口径见 docs/ 打包瘦身经验文档：
#   · 运行时必需：src/pytexmk 直接 import，或核心 C 扩展加载期依赖 → 保留；
#   · 开发期 / 构建期：仅 dev 依赖、打包脚本、测试使用 → 排除；
#   · 可选惰性依赖：第三方库可选功能分支，本程序未走该路径 → 确认惰性后排除。
# ---------------------------------------------------------------------------

# A 组：开发期 / 构建期包。运行时源码不导入，仅 dev 依赖或 PyInstaller 工具链使用。
EXCLUDE_DEV_BUILD = [
    "setuptools",
    "distutils",
    "_distutils_hack",
    "packaging",
    "babel",
    "PIL",
    "pytest",
    "pluggy",
    "iniconfig",
    "pyinstaller",
    "altgraph",
    "pefile",
    "win32ctypes",
    "pywin32_ctypes",
    "pyinstaller_hooks_contrib",
]

# B 组：rich 可选惰性依赖。源码未使用 rich.Markdown / rich.Syntax /
# rich.traceback 高亮分支；这些包仅被 rich.markdown / rich.syntax /
# rich.traceback 模块在函数或分支内引用，排除后正常打印路径不受影响。
EXCLUDE_RICH_OPTIONAL = [
    "pygments",
    "markdown_it",
    "mdurl",
]

# C 组：未使用的标准库扩展。CLI 无网络访问、不读 bz2/lzma/zstd 压缩流。
# 逐项以二进制冒烟为准；已核实必须保留：
#   hashlib（_hashlib 已被 D 组排除，回退内置 _sha2/_md5）、zlib（pypdf FlateDecode）、
#   _ctypes（runtime_env）、unicodedata、queue、threading、json、tomllib、
#   decimal/_decimal（pypdf _page/_writer/xmp）、pyexpat/_elementtree
#   （pytexlogs biber 解析器在注册中心顶层导入）、select（selectors/threading 链）。
EXCLUDE_STDLIB_UNUSED = [
    "ssl",
    "_ssl",
    "socket",
    "_socket",
    "multiprocessing",
    "_multiprocessing",
    "bz2",
    "_bz2",
    "lzma",
    "_lzma",
    "zstd",
    "_zstd",
    "_wmi",
]

# D 组：OpenSSL 哈希后端。CPython 自带 _sha2 / _md5，hashlib 在 _hashlib 缺席时
# 会自动回退；本程序只用 sha1 / sha256 / sha384 / sha512 / md5 / file_digest，
# 不含 pbkdf2 / scrypt / sha3 / blake2 等只有 OpenSSL 才提供的算法。排除后
# libcrypto-3-x64.dll（约 7.5 MB）不再随产物分发。
EXCLUDE_OPENSSL = [
    "_hashlib",
]

# PyInstaller 编译期字节码优化级别：2 = 去掉 assert 与 docstring。
# 源码内没有运行时 assert（tests 除外），-OO 不影响行为；改回 0 可完全恢复原字节码。
BYTECODE_OPTIMIZE = 2


def _strip_args(platform: str) -> list[str]:
    """Linux ELF 产物剥离符号表；macOS 会破坏签名，Windows 无此概念。"""
    return ["--strip"] if platform.startswith("linux") else []


def check_icon():
    if not ICON_FILE.exists():
        console.print(f"⚠️ 图标文件不存在: {ICON_FILE}", style="warning")
        try:
            from generate_icon import main as generate_icon_main
            console.print("正在生成图标文件...", style="status")
            generate_icon_main()
        except (ImportError, OSError) as e:
            console.print(f"⚠️ 生成图标文件异常: {e}", style="warning")
            console.print("请先运行 generate_icon.py 生成图标文件", style="warning")
            return False
    return ICON_FILE.exists()


def _clean_pycache(root: Path) -> None:
    """打包前删除数据 / locale 目录下的陈旧字节码，避免旧解释器版本 .pyc 进产物。"""
    if not root or not root.exists():
        return
    for cache in root.rglob("__pycache__"):
        delete_folder(cache)


def _strip_dev_locale(locale_dest: Path) -> None:
    """从冻结产物的 locale 目录剔除开发期资源：.po 译文源、.pot 模板、templates/。

    运行时 ``language.py`` 只读编译产物 ``.mo``；.po/.pot 是 i18n 工作流源文件，
    不随二进制分发（sdist/wheel 的 package-data 仍保留 .pot 供译者使用）。
    """
    if not locale_dest or not locale_dest.exists():
        return
    for entry in locale_dest.rglob("*"):
        if entry.is_file() and entry.suffix in (".po", ".pot"):
            entry.unlink()
    templates = locale_dest / "templates"
    if templates.exists():
        delete_folder(templates)


def pack_app(entry_point: Path, data_dir: Path, locale_dir: Path) -> bool:
    dist_dir = ROOT_DIR / "dist"
    work_dir = ROOT_DIR / "build"
    sep = os.pathsep

    for directory in [data_dir, locale_dir]:
        if directory and not directory.exists():
            console.print(f"⚠️ 数据目录不存在: {directory}", style="warning")

    # 打包前清理数据 / locale 目录残留的陈旧 __pycache__（多解释器环境下可能
    # 混入 cpython-313/314 等旧版本字节码）。
    _clean_pycache(data_dir)
    _clean_pycache(locale_dir)

    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name", PROJECT_NAME,
        "--distpath", str(dist_dir),
        "--workpath", str(work_dir),
        "--onedir",
    ]

    args.append("--noupx")
    console.print("ℹ️ 已禁用 UPX 压缩（避免系统 DLL NotCompressibleException 大段 WARNING）", style="info")

    strip_args = _strip_args(sys.platform)
    if strip_args:
        args.extend(strip_args)
        console.print("ℹ️ 已启用 Linux 符号表剥离 --strip（不改变 glibc 水位）", style="info")

    # PyInstaller 6.22+ 的编译期字节码优化：-O 去掉 assert、-OO 再去 __doc__。
    # 这是构建期开关，不改源码语义；若产物或冒烟异常，直接删掉这一行即可回退。
    args.append(f"--optimize={BYTECODE_OPTIMIZE}")
    console.print("ℹ️ 已启用字节码优化 --optimize=2（去掉 assert 与 docstring）", style="info")

    icon_exists = check_icon()
    if icon_exists:
        args.append(f"--icon={ICON_FILE.resolve()}")

    if data_dir and data_dir.exists():
        args.append(f"--add-data={data_dir.resolve()}{sep}data")
    # locale 仅在存在编译产物 .mo 时打入；.po/.pot/templates 属开发期资源，
    # 打包后再从产物目录剔除（见 _strip_dev_locale）。
    if locale_dir and locale_dir.exists() and any(locale_dir.rglob("*.mo")):
        args.append(f"--add-data={locale_dir.resolve()}{sep}locale")

    args.extend([
        "--hidden-import=tomllib",
        f"--paths={ROOT_DIR!s}",
        str(entry_point.resolve()),
    ])

    for module in (*EXCLUDE_DEV_BUILD, *EXCLUDE_RICH_OPTIONAL, *EXCLUDE_STDLIB_UNUSED, *EXCLUDE_OPENSSL):
        args.append(f"--exclude-module={module}")

    delete_folder(dist_dir)
    delete_folder(work_dir)

    success = run_command(
        command=args,
        success_msg="打包成功",
        error_msg="打包失败",
        process_name="打包应用",
    )

    if sys.platform == "win32":
        bin_path = dist_dir / PROJECT_NAME / f"{PROJECT_NAME}.exe"
    else:
        bin_path = dist_dir / PROJECT_NAME / PROJECT_NAME

    if success:
        _strip_dev_locale(dist_dir / PROJECT_NAME / "_internal" / "locale")
        size_mb = bin_path.stat().st_size / (1024 * 1024) if bin_path.exists() else 0
        if bin_path.is_file():
            console.print(
                f"✓ 构建产物已生成: {bin_path} ({size_mb:.2f} MB)",
                style="success",
            )
        else:
            console.print(
                f"✗ 构建产物不存在: {bin_path}",
                style="error",
            )
            success = False

    warn_txt = ROOT_DIR / "build" / PROJECT_NAME / f"warn-{PROJECT_NAME}.txt"
    if warn_txt.is_file():
        console.print(
            f"ℹ️ PyInstaller missing modules 报告已生成（已知全部为 POSIX/可选依赖条件导入，不影响 Windows 打包运行），路径：{warn_txt}",
            style="info",
        )

    return success


def clean_build():
    delete_folder(ROOT_DIR / "build")
    delete_folder(ROOT_DIR / "dist")
    delete_folder(ROOT_DIR / "staging")
    for spec in glob.glob(str(ROOT_DIR / "*.spec")):
        os.remove(spec)
        console.print(f"已删除 spec 文件: {spec}")
    return True


def pack():
    parser = argparse.ArgumentParser(description=f"{__team__} - {PROJECT_NAME} 打包工具 v{__version__}")
    parser.add_argument("mode", nargs="?", default="pack", choices=["pack", "clean"], help="运行模式: pack(打包程序), clean(清理构建文件)")
    args = parser.parse_args()

    if args.mode == "clean":
        clean_result, clean_data = tracker.execute_with_timing(clean_build, "清理构建文件")
        tracker.add_record(clean_data)
        tracker.generate_report()
        if clean_result:
            console.print("\n🎉 清理完成！", style="success")
        else:
            console.print("\n⚠️ 清理过程中出现问题，请检查上方日志", style="warning")
            sys.exit(1)
        return

    os.chdir(ROOT_DIR)

    steps_result = []

    console.rule("[bold]📦 打包模式 (onedir)[/]")
    entry_point = SRC_ENTRY_POINT
    data_dir = SRC_DATA_DIR
    locale_dir = SRC_LOCALE_DIR

    if not entry_point.exists():
        console.print(f"✗ 入口文件不存在: {entry_point}", style="error")
        sys.exit(1)

    mode_str = "源码"
    console.print(f"打包模式: onedir 目录 ({mode_str})", style="info")
    console.print(f"入口文件: {entry_point}", style="info")

    pack_result, pack_data = tracker.execute_with_timing(
        lambda: pack_app(entry_point, data_dir, locale_dir),
        "打包程序"
    )
    tracker.add_record(pack_data)
    steps_result.append(pack_result)

    tracker.generate_report()

    if steps_result and all(steps_result):
        console.print("\n🎉 所有操作成功完成！", style="success")
    else:
        console.print("\n⚠️ 部分操作失败，请检查上方日志", style="warning")
        sys.exit(1)


def main():
    try:
        pack()
    except KeyboardInterrupt:
        console.print("\n⚠️ 用户中断操作 (Ctrl+C)，程序已终止", style="warning")
        sys.exit(1)
    except BaseException as e:
        if isinstance(e, SystemExit):
            raise
        console.print(f"::error::pack failed: {type(e).__name__}: {e}", style="error")
        console.print("\n💥 发生未知异常！", style="error")
        console.print(f"异常类型: {type(e).__name__}", style="error")
        console.print(f"异常内容: {e!s}", style="error")
        console.print_exception()
        sys.exit(1)


if __name__ == "__main__":
    main()
