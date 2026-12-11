"""主文件选择结果的终端展示：core 只返回选择事实，样式在这里决定。"""

from __future__ import annotations

from pytexmk.base.i18n import set_language
from pytexmk.base.output import OutputPort
from pytexmk.core.project import MainFileSelection

_ = set_language("tex_project")


def report(
    selection: MainFileSelection,
    *,
    default_file: str = "",
    output: OutputPort | None = None,
) -> None:
    """把 ``MainFileSelection`` 渲染成既有的两段式提示；无 output 时静默。"""
    if output is None:
        return

    if selection.source == "args":
        label = _("通过命令行命令指定待编译主文件为: ")
        value = selection.project_name
    elif selection.source == "single":
        label = _("通过根目录下唯一主文件指定待编译主文件为: ")
        value = f"{selection.project_name}.tex"
    elif selection.source == "magic_root":
        label = _("通过魔法注释 % !TEX root 指定待编译主文件为: ")
        value = f"{selection.project_name}.tex"
    else:
        label = _('通过默认文件名 "%(args)s.tex" 指定待编译主文件为: ') % {"args": default_file}
        value = f"{selection.project_name}.tex"

    output.segments([(label, "plain"), (value, "bold cyan")])
