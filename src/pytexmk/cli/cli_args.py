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
from .argparse_groups import (
    add_batch_args,
    add_build_args,
    add_clean_args,
    add_diagnostic_args,
    add_misc_args,
    add_pack_args,
    create_argument_groups,
    restore_registration_order,
)

_ = set_language("cli_args")

# `-sp` 家族：当前仅开放 em 预设；后续新增投稿参数在此扩展。
_SUBMISSION_FLAGS = {"-sp", "--submission-pack"}
_SUBMISSION_PRESETS = frozenset({"em"})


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
    groups = create_argument_groups(parser)
    add_build_args(groups)
    add_clean_args(groups)
    add_pack_args(groups)
    add_batch_args(groups)
    add_diagnostic_args(groups)
    add_misc_args(groups)
    restore_registration_order(parser)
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
