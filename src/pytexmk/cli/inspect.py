"""配置查看 / 编译决策解释（U4）。

两个子命令分工：

* ``--show-config``：原样打印「默认 ← 用户 rc ← 项目 rc」合并后的完整配置；
* ``--explain``：解释“这次编译到底会用哪套参数”，不打印整份配置。
"""

from pathlib import Path

from rich.text import Text

from ..base.console import console
from ..base.i18n import set_language
from ..base.messages import panel_kv, panel_rule, print_message
from ..core.engine.runner import effective_interaction

_ = set_language("cli_workflow")


def show_config(cp, project_root: Path = Path()) -> dict:
    """打印合并后的完整配置与来源路径，并返回该配置。"""
    config = cp.load_config(project_root)
    console.print("[bold]" + _("配置来源") + "[/bold]")
    if cp.user_config_path:
        console.print("  " + _("用户: ") + str(cp.user_config_path))
    console.print("  " + _("项目: ") + str((project_root / ".pytexmkrc").resolve()))
    console.print("[bold]" + _("合并后的配置") + "[/bold]")
    import json

    console.print(json.dumps(config, ensure_ascii=False, indent=2, sort_keys=True))
    return config


def print_config_errors(errors: list[str], title: str | None = None) -> None:
    """按统一格式打印配置错误。"""
    console.print("[bold red]" + (title or _("配置校验失败")) + "[/bold red]")
    for error in errors:
        console.print(f"  [red]{error}[/red]")


def _explain_relative(path: Path) -> str:
    """面板路径一律相对项目根显示；项目外路径退回原样。"""
    root = Path().resolve()
    try:
        return path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return str(path)


def _explain_dir_label(value: str) -> str:
    """目录展示去掉尾部分隔符，与另一目录用 `` / `` 并排。"""
    return value.rstrip("\\/")


def explain(state) -> None:
    """解释本次编译的有效参数，不产生任何编译动作。"""
    output_name = state.project.output_name or state.project.project_name

    print_message(_("有效配置"), "success")

    # ── 文件与引擎 ──
    main_text = Text(f"{state.project.project_name}.tex")
    if output_name and output_name != state.project.project_name:
        main_text.append(f" （{_('输出文件名')} {output_name}）", style="dim")
    panel_kv(_("主文件"), main_text)

    engine_parts = [
        state.project.compiled_program,
        f"{_('shell-escape')} {state.build.shell_escape}",
        effective_interaction(state.build.interaction),
    ]
    panel_kv(_("编译器"), " · ".join(engine_parts))

    build_mode = _("原生目录构建") if state.build.native_build else _("两段式搬运")
    dir_text = Text(
        f"{_explain_dir_label(state.project.outdir)} / {_explain_dir_label(state.project.auxdir)}"
    )
    dir_text.append(f" （{build_mode}）", style="dim")
    panel_kv(_("目录"), dir_text)

    # ── 构建行为 ──
    panel_kv(_("最大编译轮次"), str(state.build.max_extra_compilations))
    panel_kv(_("SyncTeX"), _("开启") if state.build.synctex else _("关闭"))
    extra_args = " ".join(state.build.extra_args)
    panel_kv(
        _("额外参数"), extra_args or "-", value_style="dim" if not extra_args else ""
    )
    panel_kv(_("编译前检查"), _("开启") if state.build.preflight_enabled else _("关闭"))
    panel_kv(_("草稿模式"), _("是") if getattr(state.context.args, "draft", False) else _("否"))
    panel_kv(_("编译后预览"), _("是") if state.stats.preview_after_compile else _("否"))
    panel_kv(_("安静模式"), _("是") if not state.project.non_quiet else _("否"))

    # ── 投稿 ──
    preamble = _("保留导言区：%(v)s") % {
        "v": _("是") if state.submission.submission_keep_preamble else _("否")
    }
    submission_text = Text(state.submission.submission_output_dir)
    submission_text.append(f" （{preamble}）", style="dim")
    panel_kv(_("投稿目录"), submission_text)

    panel_rule("-", style="dim")
    pdf_path = _explain_relative(Path(state.project.outdir) / f"{output_name}.pdf")
    panel_kv(_("最终 PDF"), pdf_path, value_style="dim")
    console.print(
        "[dim]"
        + _("参数优先级：命令行 > 项目 .pytexmkrc > 用户 ~/.pytexmkrc > 内置默认；主文件魔法注释仅覆盖引擎等少数项")
        + "[/dim]"
    )
