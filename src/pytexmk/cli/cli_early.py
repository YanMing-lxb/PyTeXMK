"""PyTeXMK CLI 早退出子命令：配置初始化 / 子项目清单 / 配置查看。"""

import re
from pathlib import Path

from ..base.console import console
from ..base.exit import EXIT_CONFIG_ERROR, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import panel_kv, panel_rule, print_message
from ..config import ConfigParser
from ..config.rc import load_existing_entries
from ..core.project.subprojects import (
    discover_subprojects,
    merge_entries,
    write_subprojects_to_rc,
)
from ..io.paths import get_app_path
from .panel import print_subproject_panel

_ = set_language("cli_workflow")

_SECTION_HEADER = re.compile(r"^\[([^\]]+)\]")


def _template_section_count(template_name: str) -> int:
    """统计内置模板中生效的 TOML 配置段数（注释掉的段不计入）。"""
    try:
        text = (get_app_path() / "data" / template_name).read_text(encoding="utf-8")
    except OSError:
        return 0
    return sum(
        1
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
        and _SECTION_HEADER.match(line.strip())
    )


def _init_config_panel(kind_label: str, rel_path: str, template_name: str) -> None:
    """初始化成功后的三行 KV 面板：类型 / 路径 / 说明，白色收尾线。"""
    sections = _template_section_count(template_name)
    panel_kv(_("配置文件类型"), kind_label)
    panel_kv(_("配置文件路径"), rel_path)
    if sections:
        detail = _("包含 %(n)s 个配置段，重复执行将覆盖已有文件") % {"n": sections}
    else:
        detail = _("重复执行将覆盖已有文件")
    panel_kv(_("配置文件说明"), detail, value_style="dim")
    console.print()
    panel_rule("=", style="white")


def handle(args, cp: ConfigParser, logger) -> None:
    """处理 -i / -iu / -ls / --show-config 早退出子命令。

    命中任意一个子命令都会在执行完后直接结束进程；全部未命中时直接返回，
    由调用方继续编译流程，普通运行不会自动创建用户 / 项目配置文件。
    """
    logger.info("-" * 70)
    if getattr(args, "show_config", False):
        from .inspect import show_config

        show_config(cp)
        if cp.load_errors:
            exit_pytexmk(EXIT_CONFIG_ERROR)
        exit_pytexmk()
    if args.init:
        if not cp.init_project_config():
            exit_pytexmk(EXIT_CONFIG_ERROR)
        print_message(_("项目配置已生成"), "success")
        _init_config_panel(
            _("项目配置"), ".pytexmkrc", "default_project_config.toml"
        )
        exit_pytexmk()
    if args.init_user:
        if not cp.init_user_config():
            exit_pytexmk(EXIT_CONFIG_ERROR)
        print_message(_("用户配置已生成"), "success")
        _init_config_panel(
            _("用户配置"), "~/.pytexmkrc", "default_user_config.toml"
        )
        exit_pytexmk()
    if args.list_subprojects:
        _list_subprojects(cp)


def _list_subprojects(cp: ConfigParser) -> None:
    """发现子项目，输出清单并写回根配置的 ``[subprojects]`` 段。

    写回会保留手写别名、段内注释与原有条目次序，避免一次同步改变 ``-ap``
    的编译顺序。配置缺失时先用内置模板创建根配置，再写入清单；配置解析
    失败以配置错误码退出，绝不用默认配置覆盖用户文件。
    """
    root_path = Path.cwd()
    config = cp.load_config(root_path)
    entries = discover_subprojects(root_path, config)
    rc_path = root_path / ".pytexmkrc"
    existing = load_existing_entries(rc_path)
    merged, stats = merge_entries(root_path, entries, existing)
    print_subproject_panel(
        merged, config=config, stats=stats, rc_path=rc_path, root=root_path
    )

    if getattr(cp, "load_errors", None):
        exit_pytexmk(EXIT_CONFIG_ERROR)
        return

    if not rc_path.exists():
        if not cp.init_project_config():
            console.print(_("[bold red]无法创建根配置文件 .pytexmkrc[/bold red]"))
            exit_pytexmk(EXIT_CONFIG_ERROR)
            return
        console.print(
            _("[bold green]已生成根项目配置文件 [/bold green]") + str(rc_path)
        )

    before = rc_path.read_text(encoding="utf-8")
    if write_subprojects_to_rc(rc_path, entries, merged=merged):
        after = rc_path.read_text(encoding="utf-8")
        if before == after:
            console.print(
                _("[bold green].pytexmkrc 中的 \\[subprojects] 段已是当前清单，未改动[/bold green]")
            )
        else:
            console.print(
                _("[bold green]已更新 .pytexmkrc 中的 \\[subprojects] 段[/bold green]")
            )
    else:
        console.print(
            _("[yellow]无法写入根 .pytexmkrc ，子项目清单仅在本次运行中有效[/yellow]")
        )
        exit_pytexmk(EXIT_CONFIG_ERROR)
        return
    exit_pytexmk()
