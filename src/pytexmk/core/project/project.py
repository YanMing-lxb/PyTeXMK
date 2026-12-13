import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pytexmk.base.errors import EXIT_ERROR, PyTeXMKError
from pytexmk.base.i18n import set_language

from .draft_lifecycle import DraftManager
from .subprojects import has_magic

_ = set_language("tex_project")


@dataclass(frozen=True, slots=True)
class MainFileSelection:
    """主文件选择结果：只表达事实，不携带终端样式。"""

    project_name: str
    source: Literal["args", "single", "magic_root", "default_name"]


#: 匹配 ``\documentclass[opts]{class}``（跳过被注释掉的行首命令）。
#: 开/关草稿模式共用同一个模式与同一个替换函数，避免两处正则漂移。


def standardize_name(compiled_program: str) -> str:
    """将小写/混合大小写编译程序名统一为规范标题形式。"""
    standard_names = {
        "xelatex": "XeLaTeX",
        "pdflatex": "PdfLaTeX",
        "lualatex": "LuaLaTeX",
    }
    return standard_names.get(compiled_program.lower(), compiled_program)


class MainFileOperation:
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.drafts = DraftManager(self.logger)

    def check_project_name(self, main_files: list, check_project_name: str, suffix: str) -> str:
        path_obj = Path(check_project_name)

        # 放开相对路径，但禁止绝对路径与".."越界
        if path_obj.is_absolute():
            self.logger.error(_("不支持绝对路径: ") + check_project_name)
            raise PyTeXMKError(EXIT_ERROR)
        if ".." in path_obj.parts:
            self.logger.error(_("路径不能越过项目根目录: ") + check_project_name)
            raise PyTeXMKError(EXIT_ERROR)

        base_name = path_obj.stem
        file_extension = path_obj.suffix

        if file_extension and file_extension != suffix:
            self.logger.error(
                _("文件类型非 %(args)s: ") % {"args": suffix} + f"{check_project_name}{suffix}"
            )
            raise PyTeXMKError(EXIT_ERROR)

        if base_name in main_files and path_obj.parent == Path("."):
            # 只允许不带目录的裸 stem 回退；`missing/main` 这类带目录的路径
            # 必须真实存在，否则会把根目录同名主文件当成用户指定的文件。
            return base_name

        # 带子目录的相对路径：允许直接命中文件本身；目录不得被当成主文件
        if path_obj.exists():
            if not path_obj.is_file():
                self.logger.error(_("路径是目录，不是主文件: ") + check_project_name)
                raise PyTeXMKError(EXIT_ERROR)
            return path_obj.stem

        self.logger.error(_("未找到主文件 %(args)s") % {"args": f"{check_project_name}{suffix}"})
        raise PyTeXMKError(EXIT_ERROR)

    def get_suffix_files_in_dir(self, dir: str, suffix: str, *, required: bool = True) -> list:
        suffix_files_in_dir = []
        current_path = Path(dir)
        try:
            for file in current_path.glob(f"*{suffix}"):
                base_name = file.stem
                suffix_files_in_dir.append(base_name)
                self.logger.info(_("搜索到: ") + f"{base_name}{suffix}")

            if suffix_files_in_dir:
                self.logger.info(f"{suffix}" + _("文件数目: ") + str(len(suffix_files_in_dir)))
            elif required:
                self.logger.error(_("文件不存在于当前路径下, 请检查终端显示路径是否是项目路径"))
                self.logger.warning(_("当前终端路径: ") + str(current_path))
                raise PyTeXMKError(EXIT_ERROR)
        except OSError as e:
            self.logger.error(_("文件搜索失败: ") + f"{suffix} --> {e}")
        return suffix_files_in_dir

    def find_tex_commands(self, tex_files_in_root: list, *, required: bool = True) -> list:
        """扫描根目录下的候选主文件。

        ``required=False`` 用于 ``-ca/-Ca``：清理辅助产物不应该依赖“能唯一确定
        主文件”，没有 ``\\documentclass`` 或存在多个主文件时返回空清单，
        由调用方按保守所有权规则处理，而不是直接退出。
        """
        main_tex_files = []
        for file_name in tex_files_in_root:
            try:
                if has_magic(Path(file_name).with_suffix(".tex")):
                    main_tex_files.append(file_name)
                    self.logger.info(_("通过特征命令检索到主文件: ") + str(file_name))
            except (OSError, UnicodeDecodeError) as e:
                self.logger.error(_("打开文件失败: ") + f"{file_name}.tex --> {e}")

        if main_tex_files:
            self.logger.info(_("发现主文件数量: ") + str(len(main_tex_files)))
        elif required:
            self.logger.error(_("终端路径下不存在主文件! 请检查终端显示路径是否是项目路径!"))
            self.logger.warning(_("当前终端路径: ") + str(Path.cwd()))
            raise PyTeXMKError(EXIT_ERROR)
        else:
            self.logger.info(_("未发现主文件；本次只按后缀清理辅助产物"))
        return main_tex_files

    def search_magic_comments(
        self, main_files_in_root: list[str], magic_comment_keys: list[str]
    ) -> dict[str, dict[str, str]]:
        file_magic_comments = defaultdict(dict)

        for file_path in main_files_in_root:
            try:
                file_path_obj = Path(file_path).with_suffix(".tex")
                with file_path_obj.open("r", encoding="utf-8") as file:
                    for line_number, line_content in enumerate(file, start=1):
                        if line_number > 50:
                            break
                        for magic_comment_key in magic_comment_keys:
                            pattern = (
                                rf"(?<!\\)%(?:\s*)!TEX {re.escape(magic_comment_key)}(?:\s*)=(?:\s*)(.*?)(?=\s|%|$)"
                            )
                            match_result = re.search(pattern, line_content, re.IGNORECASE)
                            if match_result:
                                matched_comment_value = match_result.group(1).strip()
                                file_magic_comments[file_path][magic_comment_key] = matched_comment_value
                                break
            except (OSError, UnicodeDecodeError) as e:
                self.logger.error(_("打开文件失败: ") + f"{file_path} --> {e}")
                continue

        all_magic_comments = defaultdict(dict)
        for file_path, comments in file_magic_comments.items():
            for key, value in comments.items():
                all_magic_comments[key][file_path] = value
        return dict(all_magic_comments)

    def get_main_file(
        self,
        default_file: str,
        args_document: str,
        main_files_in_root: list[str],
        all_magic_comments: dict[str, dict[str, str]],
    ) -> MainFileSelection:
        project_name = ""
        current_path = Path.cwd()

        if args_document:
            project_name = args_document
            project_name = self.check_project_name(main_files_in_root, project_name, ".tex")
            return MainFileSelection(project_name, "args")

        if len(main_files_in_root) == 1:
            return MainFileSelection(main_files_in_root[0], "single")

        if "root" in all_magic_comments:
            self.logger.info(_("魔法注释 % !TEX root 在当前根目录下主文件中有被定义"))
            if len(all_magic_comments["root"]) == 1:
                file_path, root_value = next(iter(all_magic_comments["root"].items()))
                self.logger.info(_("魔法注释 % !TEX root 只存在于: ") + f"{file_path}.tex")
                check_file = self.check_project_name(main_files_in_root, root_value, ".tex")
                if file_path == check_file:
                    return MainFileSelection(check_file, "magic_root")
                else:
                    self.logger.warning(
                        _("魔法注释 % !TEX root 指定的文件名与当前文件名不同, 无法确定主文件: ")
                        + f"{check_file}.tex, {file_path}.tex "
                    )
            elif len(all_magic_comments["root"]) > 1:
                self.logger.warning(
                    _("魔法注释 % !TEX root 在当前根目录下的多个主文件中同时被定义, 无法根据魔法注释确定待编译主文件")
                )

        if not project_name:
            self.logger.info(_("无法根据魔法注释判断出待编译主文件, 尝试根据默认主文件名指定待编译主文件"))
            for file in main_files_in_root:
                if file == default_file:
                    return MainFileSelection(file, "default_name")
                else:
                    self.logger.info(_('当前根目录下不存在名为 "%(args)s.tex" 的文件') % {"args": default_file})

        if not project_name:
            self.logger.error(_("无法进行编译, 当前根目录下存在多个主文件: ") + ", ".join(main_files_in_root))
            self.logger.warning(
                _(
                    '请修改待编译主文件名为默认文件名 "%(args)s.tex" 或在文件中加入魔法注释 "%% !TEX root = [待编译主文件名]" 或在终端输入 "pytexmk [待编译主文件名]" 进行编译, 或删除当前根目录下多余的 tex 文件'
                )
                % {"args": default_file}
            )
            self.logger.warning(_("当前根目录是: ") + str(current_path))
            raise PyTeXMKError(EXIT_ERROR)

        return MainFileSelection(project_name, "default_name")

    def draft_model(
        self,
        project_name: str,
        enabled: bool,
        auxdir: str | Path = ".",
    ) -> None:
        """草稿模式开关；具体改写、标记与恢复由 ``DraftManager`` 负责。"""
        if enabled:
            self.drafts.enable(project_name, auxdir)
        else:
            self.drafts.recover(auxdir, project_name)

    def restore_draft(self) -> None:
        """在当前源文件内容上摘除 ``draft`` 选项（可重复调用）。"""
        self.drafts.restore()
