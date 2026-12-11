"""草稿模式生命周期：改写记录、崩溃标记与恢复，不参与主文件选择。"""

import atexit
import logging
from pathlib import Path

from pytexmk.base.i18n import set_language
from pytexmk.io.file_ops import atomic_write_text

from .draft import add_draft_option, remove_draft_option

_ = set_language("tex_project")


class DraftManager:
    """``-d`` 草稿模式的进程内状态与文件恢复。

    只记录**被本进程改写的文件**，恢复时在当前内容上精确摘除 ``draft`` 选项，
    不用旧快照覆盖编译期间用户的其它编辑。
    """

    def __init__(self, logger: logging.Logger | None = None):
        self.logger = logger or logging.getLogger(__name__)
        self.modified: set[str] = set()
        self.marker: Path | None = None
        self._atexit_registered = False

    def enable(self, project_name: str, auxdir: str | Path = ".") -> None:
        marker = Path(auxdir) / ".pytexmk-draft"
        file_path = Path(f"{project_name}.tex")
        self.marker = marker
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(marker, f"{file_path.resolve()}\n")
        except OSError as exc:
            self.logger.warning(_("写入草稿标记失败，崩溃后可能无法自动恢复: ") + str(exc))
        try:
            with file_path.open("r", encoding="utf-8", newline="") as handle:
                content = handle.read()
            modified_content = add_draft_option(content)
            if modified_content == content:
                self.logger.info(_("未匹配到内容, 文件未修改."))
                return
            self.modified.add(str(file_path))
            atomic_write_text(file_path, modified_content)
            self.logger.info(_("启用草稿模式"))
            file_size = file_path.stat().st_size / 1024**2
            self.logger.info(
                _("处理文件: %(args)s, 文件大小: %(size).3f MB")
                % {"args": file_path.name, "size": file_size}
            )
            if not self._atexit_registered:
                atexit.register(self.restore)
                self._atexit_registered = True
        except FileNotFoundError:
            self.logger.error(_("文件未找到: ") + file_path.name)
        except PermissionError:
            self.logger.error(_("权限错误: 无法读取或写入文件: ") + file_path.name)
        except UnicodeError as exc:
            self.logger.error(
                _("草稿模式需要 UTF-8 源文件（请另存为 UTF-8）: ")
                + f"{file_path.name} --> {exc}"
            )
        except OSError as e:
            self.logger.error(_("更新草稿模式时出错: ") + str(e))
        except Exception as e:
            self.logger.error(_("草稿模式正则匹配出错: ") + str(e))

    def recover(self, auxdir: str | Path = ".") -> None:
        marker = Path(auxdir) / ".pytexmk-draft"
        if not marker.is_file():
            return
        try:
            name = marker.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            self.logger.warning(_("读取草稿标记失败: ") + str(exc))
            return
        if not name:
            marker.unlink(missing_ok=True)
            return
        file_path = Path(name)
        if self._strip_file(file_path):
            marker.unlink(missing_ok=True)

    def restore(self) -> None:
        for name in list(self.modified):
            path = Path(name)
            try:
                if not path.exists():
                    continue
                with path.open("r", encoding="utf-8", newline="") as handle:
                    content = handle.read()
                cleaned = remove_draft_option(content)
                if cleaned != content:
                    atomic_write_text(path, cleaned)
                    self.logger.info(_("关闭草稿模式"))
            except UnicodeError as exc:
                self.logger.error(
                    _("恢复草稿模式失败：源文件不是有效 UTF-8（请手动检查 %(f)s）: %(e)s")
                    % {"f": name, "e": exc}
                )
            except OSError as exc:
                self.logger.error(
                    _("恢复草稿模式失败（请手动检查 %(f)s）: %(e)s")
                    % {"f": name, "e": exc}
                )
            finally:
                self.modified.discard(name)
        self.modified.clear()
        if self.marker is not None:
            try:
                self.marker.unlink(missing_ok=True)
            except OSError as exc:
                self.logger.warning(_("删除草稿标记失败: ") + str(exc))
        self.marker = None

    def _strip_file(self, file_path: Path) -> bool:
        if not file_path.exists():
            return True
        try:
            with file_path.open("r", encoding="utf-8", newline="") as handle:
                content = handle.read()
            cleaned = remove_draft_option(content)
            if cleaned != content:
                atomic_write_text(file_path, cleaned)
                self.logger.info(_("关闭草稿模式"))
            return True
        except UnicodeError as exc:
            self.logger.error(
                _("关闭草稿模式失败：源文件不是有效 UTF-8（请另存为 UTF-8）: ")
                + f"{file_path} --> {exc}"
            )
        except OSError as exc:
            self.logger.error(_("关闭草稿模式失败: ") + str(exc))
        return False
