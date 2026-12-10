"""PyTeXMK CLI 参数解析模块：CustomArgumentParser / CustomHelpFormatter / parse_args.

 =======================================================================
 ····Y88b···d88P················888b·····d888·d8b·······················
 ·····Y88b·d88P·················8888b···d8888·Y8P·······················
 ······Y88o88P··················88888b·d88888···························
 ·······Y888P··8888b···88888b···888Y88888P888·888·88888b·····d88b·······
 ········888······"88b·888·"88b·888·Y888P·888·888·888·"88b·d88P"88b·····
 ········888···d888888·888··888·888··Y8P··888·888·888··888·888··888·····
 ········888··888··888·888··888·888···"···888·888·888··888·Y88b·888·····
 ········888··"Y888888·888··888·888·······888·888·888··888··"Y88888·····
 ·······························································888·····
 ··························································Y8b·d88P·····
 ···························································"Y88P"······
 =======================================================================

 -----------------------------------------------------------------------
Author       : 焱铭
Date         : 2024-02-28 23:11:52 +0800
LastEditTime : 2025-05-15 18:54:18 +0800
Github       : https://github.com/YanMing-lxb/
FilePath     : /PyTeXMK/src/pytexmk/cli_args.py
Description  :
 -----------------------------------------------------------------------
"""

import argparse
import sys

from rich_argparse import RichHelpFormatter

from ..base.console import console
from ..base.i18n import set_language
from ..base.messages import magic_comment_desc_table
from ..base.version import __version__, script_name

_ = set_language("cli_args")

# `-sp` 家族：当前仅开放 em 预设；后续新增投稿参数在此扩展。
_SUBMISSION_FLAGS = {"-sp", "--submission-pack"}
_SUBMISSION_PRESETS = frozenset({"em"})


def _positive_int(value: str) -> int:
    """argparse 类型：并发数必须是正整数，避免 0/负数进入进程池。"""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(_("必须是正整数：%(value)s") % {"value": value}) from exc
    if number < 1:
        raise argparse.ArgumentTypeError(_("必须是正整数：%(value)s") % {"value": value})
    return number


class CustomArgumentParser(argparse.ArgumentParser):
    """自定义 ArgumentParser：帮助页退出时打印魔法注释说明表。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._help_requested = False

    def print_help(self, file=None):
        # 标记"这次 exit 是 -h 触发的"：-v/--version 也走 exit(0)，
        # 但打印魔法注释表只应在帮助页出现（否则 `pytexmk --version`
        # 会先刷一屏表，既慢又答非所问）。
        self._help_requested = True
        super().print_help(file)

    def exit(self, status=0, message=None):
        """自定义 argparse 退出：帮助时打印魔法注释说明。"""
        if status == 0 and message is None and self._help_requested:
            console.print(
                _(
                    "\n魔法注释：只扫描每个主文件的前 50 行，可指定编译引擎、"
                    "根文件、输出目录和辅助目录。\n"
                )
            )
            table = magic_comment_desc_table()
            console.print(table)
        super().exit(status, message)


class CustomHelpFormatter(RichHelpFormatter):
    """自定义 RichHelpFormatter：固定帮助页宽度与帮助列宽，避免跟随超宽终端拉伸。"""

    def __init__(
        self,
        prog,
        indent_increment=2,
        max_help_position=40,
        width=100,
        **kwargs,
    ):
        super().__init__(
            prog,
            indent_increment=indent_increment,
            max_help_position=max_help_position,
            width=width,
            **kwargs,
        )


def build_parser():
    """构建 PyTeXMK 参数解析器（供 parse_args 与 shell 补全共用）。"""
    parser = CustomArgumentParser(
        prog="pytexmk",
        description=_("[i]LaTeX 辅助编译程序  ---- 焱铭[/]"),
        epilog=_(
            "提示：运行出错时会直接说明原因与下一步；"
            "问题反馈：https://github.com/YanMing-lxb/PyTeXMK/issues"
        ),
        formatter_class=CustomHelpFormatter,
        add_help=False,
        suggest_on_error=True,
        # 关掉缩写：长名（--draf → --draft）与单破折号短名（-n → -nq）都不再
        # 前缀匹配，未知写法直接报参数错误，避免“打错一个字却换了个功能”。
        allow_abbrev=False,
    )

    g_doc = parser.add_argument_group(_("编译主文件"))
    g_engine = parser.add_argument_group(_("编译引擎"))
    g_run = parser.add_argument_group(_("编译行为"))
    g_clean = parser.add_argument_group(_("清理辅助文件"))
    g_conf = parser.add_argument_group(_("报告与配置"))
    g_sub = parser.add_argument_group(_("子项目"))
    g_out = parser.add_argument_group(_("投稿与预览"))
    g_common = parser.add_argument_group(_("通用"))

    g_common.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"{script_name} {__version__}",
        help=_("显示版本并退出"),
    )
    g_common.add_argument("-h", "--help", action="help", help=_("显示本帮助并退出"))
    # 内部批量子进程标记：不对外展示，也不能被用户误用为普通选项。
    g_common.add_argument("--batch-child", action="store_true", help=argparse.SUPPRESS)
    # 内部常驻 worker：由 -ap --jobs 的父进程启动，不对外展示。
    g_common.add_argument("--batch-worker", action="store_true", help=argparse.SUPPRESS)

    g_conf.add_argument(
        "-r",
        "--report",
        dest="report",
        action="store_true",
        help=_("从最近一次编译日志生成报告（不触发编译）"),
    )

    g_engine.add_argument(
        "-p", "--pdflatex", action="store_true", help=_("用 PdfLaTeX 编译")
    )
    g_engine.add_argument(
        "-x", "--xelatex", action="store_true", help=_("用 XeLaTeX 编译")
    )
    g_engine.add_argument(
        "-l", "--lualatex", action="store_true", help=_("用 LuaLaTeX 编译")
    )

    g_run.add_argument(
        "-d",
        "--draft",
        action="store_true",
        help=_("草稿模式：跳过图片加载，编译更快"),
    )
    g_clean.add_argument(
        "-c",
        "--clean",
        action="store_true",
        help=_("清除当前主文件的辅助文件（仅辅助目录）"),
    )
    g_clean.add_argument(
        "-C",
        "--clean-out",
        action="store_true",
        help=_("清除当前主文件的辅助文件与输出文件（辅助目录 + 根目录）"),
    )
    g_clean.add_argument(
        "-ca",
        "--clean-recursive",
        action="store_true",
        help=_("递归清理全项目的辅助文件（不要求唯一主文件）"),
    )
    g_clean.add_argument(
        "-Ca",
        "--clean-recursive-out",
        action="store_true",
        help=_("递归清理全项目的辅助文件，以及根主文件和各子项目的主输出文件"),
    )
    g_run.add_argument(
        "-nq",
        "--non-quiet",
        action="store_true",
        help=_("实时显示 TeX/biber/makeindex 的输出"),
    )
    g_run.add_argument(
        "-pa",
        "--pass-arg",
        dest="extra_args",
        action="append",
        default=None,
        metavar="ARG",
        help=_("向引擎追加一个参数，可重复（如 -pa=-8bit）"),
    )
    g_out.add_argument(
        "-sp",
        "--submission-pack",
        action="store_true",
        help=_(
            "生成 LaTeX 投稿 ZIP（按 .fls 收集依赖）；可跟预设 em 启用 "
            "Editorial Manager 平铺包。单独使用复用已有构建结果打包，不重编译原项目；"
            "-sp em 会编译平铺投稿副本并在本机验证；先重编译项目再打包用 -f -sp"
        ),
    )
    g_run.add_argument(
        "-w",
        "--watch",
        action="store_true",
        help=_("监视源文件并自动重编（Ctrl+C 退出）；与 -ap 连用监听全部子项目"),
    )
    g_conf.add_argument(
        "-e",
        "--explain",
        action="store_true",
        help=_("只显示本次编译配置，不编译"),
    )
    g_conf.add_argument(
        "-sc",
        "--show-config",
        action="store_true",
        help=_("显示合并后的配置（默认 < 用户 < 项目）"),
    )
    g_sub.add_argument(
        "-ap",
        "--all-subprojects",
        action="store_true",
        help=_("编译根主文件和根配置 \\[subprojects] 中的全部子项目；与 -w 连用进入全子项目监视"),
    )
    g_sub.add_argument(
        "--jobs",
        type=_positive_int,
        default=1,
        metavar="N",
        help=_("批量编译的并发子进程数（仅与 -ap 连用；默认 1，保持串行）"),
    )
    g_run.add_argument(
        "-vb",
        "--verbose",
        action="store_true",
        help=_("显示详细运行信息"),
    )
    g_out.add_argument(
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
    g_run.add_argument(
        "-f",
        "--force-rebuild",
        action="store_true",
        help=_("忽略构建缓存，强制重新编译"),
    )
    g_out.add_argument(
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
    g_sub.add_argument(
        "-s",
        "--subproject",
        metavar="NAME",
        help=_("编译根配置 \\[subprojects] 中指定的子项目（标签可用 -ls 查看）"),
    )
    g_sub.add_argument(
        "-ls",
        "--list-subprojects",
        action="store_true",
        help=_("扫描子项目并列出标签清单，写回根配置的 \\[subprojects] 段"),
    )
    g_conf.add_argument(
        "-i", "--init", action="store_true", help=_("生成项目配置 .pytexmkrc（覆盖已有文件）")
    )
    g_conf.add_argument(
        "-iu",
        "--init-user",
        action="store_true",
        help=_("生成用户配置 ~/.pytexmkrc（覆盖已有文件）"),
    )
    g_doc.add_argument("document", nargs="?", help=_("待编译主文件名或子项目标签"))

    return parser


def _reject_clustered_short_flags(argv, parser):
    """拒绝把多个单字符短开关合并书写（如 ``-dc``）。

    argparse 默认把 ``-dc`` 拆成 ``-d -c``、``-pr`` 拆成 ``-p -r``，于是一个
    打错的 token 会静默触发两个动作（清理甚至会删辅助文件）。这里统一拦下，
    要求分开书写；已经是完整选项的 token（``-ca``、``-rp``、``-pa`` 等）不受影响。
    """

    known_single = {
        opt for opt in parser._option_string_actions if len(opt) == 2 and opt[0] == "-"
    }
    for token in argv:
        if (
            len(token) > 2
            and token[0] == "-"
            and not token.startswith("--")
            and "=" not in token
            and token not in parser._option_string_actions
            and all(f"-{ch}" in known_single for ch in token[1:])
        ):
            parser.error(
                _("不支持把短开关合并写成 %(token)s，请分开书写（如 -d -c）")
                % {"token": token}
            )


def _reject_multiple_engines(args, parser) -> None:
    """编译引擎三选一：同时给出多个引擎开关时报错，不做后写覆盖。"""
    engines = [
        name
        for name in ("pdflatex", "xelatex", "lualatex")
        if getattr(args, name, False)
    ]
    if len(engines) > 1:
        parser.error(
            _("只能选择一个编译引擎：-p/--pdflatex、-x/--xelatex、-l/--lualatex 互斥")
        )


def _reject_multiple_clean(args, parser) -> None:
    """清理方式四选一：同时给出多个清理开关时报错，不做范围合并。"""
    clean_flags = [
        name
        for name in ("clean", "clean_out", "clean_recursive", "clean_recursive_out")
        if getattr(args, name, False)
    ]
    if len(clean_flags) > 1:
        parser.error(
            _(
                "只能选择一种清理方式：-c/--clean、-C/--clean-out、"
                "-ca/--clean-recursive、-Ca/--clean-recursive-out 互斥"
            )
        )


def _extract_submission_preset(argv, parser) -> str | None:
    """提取紧跟 -sp/--submission-pack 的投稿预设值（当前仅 em）。

    预设值不是独立开关：单独写成 ``em``（未跟在 -sp 后）必须报参数错误；
    跟随了未知取值也直接报错，避免被当成主文件名静默吞掉。
    """
    preset = None
    i = 0
    while i < len(argv):
        if argv[i] in _SUBMISSION_FLAGS:
            if i + 1 < len(argv):
                nxt = argv[i + 1]
                if nxt in _SUBMISSION_PRESETS:
                    preset = nxt
                    del argv[i + 1]
                elif not nxt.startswith("-"):
                    parser.error(
                        _("投稿预设取值未知: %(value)s（当前仅支持 em）") % {"value": nxt}
                    )
        i += 1
    return preset


def _reject_standalone_preset(args, parser) -> None:
    """投稿预设必须跟在 -sp 之后；单独出现的 ``em`` 报参数错误。"""
    if getattr(args, "submission_preset", None) and not args.submission_pack:
        parser.error(_("投稿预设 em 必须跟在 -sp/--submission-pack 之后，不能单独使用"))
    if args.document == "em" and not args.submission_pack:
        parser.error(_("em 是 -sp 的投稿预设参数，不能单独使用"))


def parse_args(argv=None):
    """解析命令行参数，返回 argparse.Namespace。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    _reject_clustered_short_flags(argv, parser)
    submission_preset = _extract_submission_preset(argv, parser)
    args = parser.parse_args(argv)
    args.submission_preset = submission_preset
    args._batch_child = bool(getattr(args, "batch_child", False))
    _reject_multiple_engines(args, parser)
    _reject_multiple_clean(args, parser)
    _reject_standalone_preset(args, parser)
    if args.jobs > 1 and not args.all_subprojects:
        parser.error(_("--jobs 只能与 -ap/--all-subprojects 连用"))
    return args
