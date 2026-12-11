"""按命令职责注册 argparse 参数，保持原有分组、顺序与帮助文案。"""

import argparse
from dataclasses import dataclass

from ..base.i18n import set_language
from ..base.version import __version__, script_name

_ = set_language("cli_args")


def positive_int(value: str) -> int:
    """argparse 类型：并发数必须是正整数，避免 0/负数进入进程池。"""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(_("必须是正整数：%(value)s") % {"value": value}) from exc
    if number < 1:
        raise argparse.ArgumentTypeError(_("必须是正整数：%(value)s") % {"value": value})
    return number


@dataclass(frozen=True)
class ArgumentGroups:
    """帮助页的八个参数组；创建顺序决定帮助页分组顺序。"""

    doc: argparse._ArgumentGroup
    engine: argparse._ArgumentGroup
    run: argparse._ArgumentGroup
    clean: argparse._ArgumentGroup
    conf: argparse._ArgumentGroup
    sub: argparse._ArgumentGroup
    out: argparse._ArgumentGroup
    common: argparse._ArgumentGroup


def create_argument_groups(parser: argparse.ArgumentParser) -> ArgumentGroups:
    """按原顺序创建参数组，确保 ``--help`` 分组不漂移。"""
    return ArgumentGroups(
        doc=parser.add_argument_group(_("编译主文件")),
        engine=parser.add_argument_group(_("编译引擎")),
        run=parser.add_argument_group(_("编译行为")),
        clean=parser.add_argument_group(_("清理辅助文件")),
        conf=parser.add_argument_group(_("报告与配置")),
        sub=parser.add_argument_group(_("子项目")),
        out=parser.add_argument_group(_("投稿与预览")),
        common=parser.add_argument_group(_("通用")),
    )


def add_build_args(groups: ArgumentGroups) -> None:
    """编译引擎与编译行为开关。"""
    groups.engine.add_argument(
        "-p", "--pdflatex", action="store_true", help=_("用 PdfLaTeX 编译")
    )
    groups.engine.add_argument(
        "-x", "--xelatex", action="store_true", help=_("用 XeLaTeX 编译")
    )
    groups.engine.add_argument(
        "-l", "--lualatex", action="store_true", help=_("用 LuaLaTeX 编译")
    )

    groups.run.add_argument(
        "-d",
        "--draft",
        action="store_true",
        help=_("草稿模式：跳过图片加载，编译更快"),
    )
    groups.run.add_argument(
        "-nq",
        "--non-quiet",
        action="store_true",
        help=_("实时显示 TeX/biber/makeindex 的输出"),
    )
    groups.run.add_argument(
        "-pa",
        "--pass-arg",
        dest="extra_args",
        action="append",
        default=None,
        metavar="ARG",
        help=_("向引擎追加一个参数，可重复（如 -pa=-8bit）"),
    )
    groups.run.add_argument(
        "-w",
        "--watch",
        action="store_true",
        help=_("监视源文件并自动重编（Ctrl+C 退出）；与 -ap 连用监听全部子项目"),
    )
    groups.run.add_argument(
        "-vb",
        "--verbose",
        action="store_true",
        help=_("显示详细运行信息"),
    )
    groups.run.add_argument(
        "-f",
        "--force-rebuild",
        action="store_true",
        help=_("忽略构建缓存，强制重新编译"),
    )


def add_clean_args(groups: ArgumentGroups) -> None:
    """辅助文件清理的四种范围。"""
    groups.clean.add_argument(
        "-c",
        "--clean",
        action="store_true",
        help=_("清除当前主文件的辅助文件（仅辅助目录）"),
    )
    groups.clean.add_argument(
        "-C",
        "--clean-out",
        action="store_true",
        help=_("清除当前主文件的辅助文件与输出文件（辅助目录 + 根目录）"),
    )
    groups.clean.add_argument(
        "-ca",
        "--clean-recursive",
        action="store_true",
        help=_("递归清理全项目的辅助文件（不要求唯一主文件）"),
    )
    groups.clean.add_argument(
        "-Ca",
        "--clean-recursive-out",
        action="store_true",
        help=_("递归清理全项目的辅助文件，以及根主文件和各子项目的主输出文件"),
    )


def add_pack_args(groups: ArgumentGroups) -> None:
    """投稿包、PDF 修复与预览。"""
    groups.out.add_argument(
        "-sp",
        "--submission-pack",
        action="store_true",
        help=_(
            "生成 LaTeX 投稿 ZIP（按 .fls 收集依赖）；可跟预设 em 启用 "
            "Editorial Manager 平铺包。单独使用复用已有构建结果打包，不重编译原项目；"
            "-sp em 会编译平铺投稿副本并在本机验证；先重编译项目再打包用 -f -sp"
        ),
    )
    groups.out.add_argument(
        "-rp",
        "--pdf-repair",
        nargs="*",
        default=None,
        metavar="PDF",
        help=_(
            "修复被项目真实引用的 PDF（按 .fls 判定范围）。"
            "不带文件名时只修复被引用的文件；可指定一个或多个 PDF"
        ),
    )
    groups.out.add_argument(
        "-pv",
        "--pdf-preview",
        nargs="?",
        const="preview after compile",
        metavar="FILE_NAME",
        help=_(
            "编译后打开 PDF 预览。指定 FILE_NAME 时只打开该文件（限输出目录），不再编译；"
            "主文件名可写在 document 位置，如 pytexmk main -pv"
        ),
    )


def add_batch_args(groups: ArgumentGroups) -> None:
    """全子项目批量编译与子项目选择。"""
    groups.sub.add_argument(
        "-ap",
        "--all-subprojects",
        action="store_true",
        help=_("编译根主文件和根配置 \\[subprojects] 中的全部子项目；与 -w 连用进入全子项目监视"),
    )
    groups.sub.add_argument(
        "--jobs",
        type=positive_int,
        default=1,
        metavar="N",
        help=_("批量编译的并发子进程数（仅与 -ap 连用；默认 1，保持串行）"),
    )
    groups.sub.add_argument(
        "-s",
        "--subproject",
        metavar="NAME",
        help=_("编译根配置 \\[subprojects] 中指定的子项目（标签可用 -ls 查看）"),
    )
    groups.sub.add_argument(
        "-ls",
        "--list-subprojects",
        action="store_true",
        help=_("扫描子项目并列出标签清单，写回根配置的 \\[subprojects] 段"),
    )


def add_diagnostic_args(groups: ArgumentGroups) -> None:
    """报告、配置解释与配置查看。"""
    groups.conf.add_argument(
        "-r",
        "--report",
        dest="report",
        action="store_true",
        help=_("从最近一次编译日志生成报告（不触发编译）"),
    )
    groups.conf.add_argument(
        "-e",
        "--explain",
        action="store_true",
        help=_("只显示本次编译配置，不编译"),
    )
    groups.conf.add_argument(
        "-sc",
        "--show-config",
        action="store_true",
        help=_("显示合并后的配置（默认 < 用户 < 项目）"),
    )


def add_misc_args(groups: ArgumentGroups) -> None:
    """版本/帮助、内部批量子进程、初始化与主文件位置参数。"""
    groups.common.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"{script_name} {__version__}",
        help=_("显示版本并退出"),
    )
    groups.common.add_argument("-h", "--help", action="help", help=_("显示本帮助并退出"))
    # 内部批量子进程标记：不对外展示，也不能被用户误用为普通选项。
    groups.common.add_argument("--batch-child", action="store_true", help=argparse.SUPPRESS)
    # 内部常驻 worker：由 -ap --jobs 的父进程启动，不对外展示。
    groups.common.add_argument("--batch-worker", action="store_true", help=argparse.SUPPRESS)

    groups.conf.add_argument(
        "-i", "--init", action="store_true", help=_("生成项目配置 .pytexmkrc（覆盖已有文件）")
    )
    groups.conf.add_argument(
        "-iu",
        "--init-user",
        action="store_true",
        help=_("生成用户配置 ~/.pytexmkrc（覆盖已有文件）"),
    )
    groups.doc.add_argument("document", nargs="?", help=_("待编译主文件名或子项目标签"))


#: 原 ``build_parser`` 的全局注册顺序；usage 行与错误提示顺序都依赖它。
_ACTION_ORDER = (
    "-v", "-h", "--batch-child", "--batch-worker",
    "-r", "-p", "-x", "-l", "-d", "-c", "-C", "-ca", "-Ca",
    "-nq", "-pa", "-sp", "-w", "-e", "-sc", "-ap", "--jobs",
    "-vb", "-rp", "-f", "-pv", "-s", "-ls", "-i", "-iu", "document",
)


def restore_registration_order(parser: argparse.ArgumentParser) -> None:
    """按历史顺序归一化 ``_actions``，保证 usage 行逐字不变。

    分组注册会改变全局注册次序，但 argparse 的 usage 与错误提示按
    ``_actions`` 顺序输出；这里只重排动作列表，不增删或改写任何动作。
    """
    rank = {name: index for index, name in enumerate(_ACTION_ORDER)}
    parser._actions.sort(  # noqa: SLF001 - argparse 无公开排序接口
        key=lambda action: rank.get(
            action.option_strings[0] if action.option_strings else action.dest,
            len(rank),
        )
    )
