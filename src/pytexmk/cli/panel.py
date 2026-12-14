"""Curated 分段面板：``-ap`` 子项目 / ``-f -sp`` 编译段的实时三阶段呈现。

与 standalone 单独编译的横幅、检测报告、分组摘要、时长统计表互不影响。面板走
独立 ``presenter`` 通道：批次/打包静默原始 chatter（共享 console 切到 devnull）
时，阶段头、逐轮行与后处理块仍能实时落到真实 stdout。
"""

from pathlib import Path
from typing import Any

from rich.text import Text

from ..base.console import console, presenter
from ..base.i18n import set_language
from ..base.messages import panel_kv, panel_rule, phase_header, print_message
from ..core.project.subprojects import SubprojectEntry, scan_settings

_ = set_language("cli_workflow")
_subproject = set_language("subproject")



def is_curated(args: Any) -> bool:
    """批次子项目（``-ap``）或投稿包编译段（``-sp``）走分段面板。"""
    return bool(
        getattr(args, "_batch_child", False) or getattr(args, "submission_pack", False)
    )


def print_compile_round(engine: str, round_no: int, seconds: float) -> None:
    line = Text("  ")
    line.append("[√] ", style="green")
    line.append(_("运行 %(n)s 次 %(engine)s 成功") % {"n": round_no, "engine": engine})
    line.append(_(" (耗时: %(sec)s)") % {"sec": f"{seconds:.4f}s"}, style="dim")
    presenter.print(line)


class CuratedPanel:
    """三阶段分段面板：预处理 → 编译（逐轮实时）→ 后处理。"""

    def __init__(self, state: Any, original_cwd: Path) -> None:
        self.state = state
        self.root_cwd = getattr(state.context, "root_cwd", None) or original_cwd

    def _rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root_cwd).as_posix()
        except (OSError, ValueError):
            return str(path)

    # ── 阶段一 · 预处理 ──
    def preprocess(self) -> None:
        phase_header(_("开始预处理"), output=presenter)
        work_root = self.state.context.work_root
        if work_root is not None:
            panel_kv(_("项目路径"), self._rel(Path(work_root)), value_style="dim", output=presenter)
        if self.state.project.output_name:
            panel_kv(_("主文件名"), f"{self.state.project.output_name}.tex", output=presenter)
        if self.state.project.compiled_program:
            panel_kv(_("编译程序"), self.state.project.compiled_program, output=presenter)

    # ── 阶段二 · 编译 ──
    def compile_header(self) -> None:
        presenter.print()
        phase_header(_("开始编译"), output=presenter)

    def round(self, round_no: int, seconds: float) -> None:
        print_compile_round(self.state.project.compiled_program, round_no, seconds)

    # ── 阶段三 · 后处理 ──
    def postprocess(self) -> None:
        presenter.print()
        phase_header(_("开始后处理"), output=presenter)
        archived = (
            _("PDF / synctex 到输出目录") if self.state.build.synctex else _("PDF 到输出目录")
        )
        panel_kv(_("归档文件"), archived, output=presenter)

        summary = self.state.stats.last_summary
        warnings: int | None = None
        errors: int | None = None
        if summary is not None and summary.available:
            warnings = summary.warnings + summary.typesetting
            errors = summary.errors
        if warnings is not None:
            panel_kv(
                _("警告问题"),
                _("%(n)s 个") % {"n": warnings},
                value_style="yellow" if warnings else "",
                output=presenter,
            )
        if errors is not None:
            panel_kv(
                _("报错问题"),
                _("%(n)s 个") % {"n": errors},
                value_style="red" if errors else "",
                output=presenter,
            )

        work_root = Path(self.state.context.work_root) if self.state.context.work_root else self.root_cwd
        log = Path(self.state.project.auxdir) / f"{self.state.project.output_name}.log"
        if log.is_absolute() and log.is_relative_to(work_root):
            log = log.relative_to(work_root)
        if (work_root / log).is_file():
            try:
                uri = (work_root / log).resolve().as_uri()
            except (ImportError, OSError, ValueError):
                # 冻结产物排除了 socket/urllib 时，pathlib.as_uri 可能触发
                # 惰性导入失败；日志路径仍应显示，只是不做成可点击链接。
                label = Text(log.as_posix(), style="dim")
            else:
                label = Text(log.as_posix(), style=f"dim link {uri}")
            panel_kv(_("日志路径"), label, output=presenter)

        if self.state.stats.warning_block:
            presenter.print()
            for line in self.state.stats.warning_block.splitlines():
                presenter.print(line, markup=False)


def panel_fields(item: Any) -> tuple[str, str, str | None, bool, list[str], bool]:
    """把 SubprojectEntry / 合并 dict / 旧二元组归一化为面板展示字段。"""
    if isinstance(item, SubprojectEntry):
        return item.label, item.rel, item.main, item.ambiguous, list(item.candidates), item.manual
    if isinstance(item, dict):
        return (
            item.get("name") or "",
            item.get("path") or "",
            item.get("main"),
            bool(item.get("ambiguous")),
            list(item.get("candidates") or []),
            bool(item.get("manual")),
        )
    return item[0], item[1], None, False, [], False


def relative_display(path: Path, root: Path | None) -> str:
    """面板里路径按项目根相对显示（原生分隔符）；根缺失或路径不在项目内时退回原样。"""
    if root is not None:
        try:
            return str(path.resolve().relative_to(root.resolve()))
        except (OSError, ValueError):
            pass
    return str(path)


def _subproject_summary(
    entries: list[Any],
    config: dict[str, Any] | None,
    stats: dict[str, int] | None,
    rc_path: Path | None,
    root: Path | None,
) -> None:
    """打印数量、扫描深度、歧义与写回计数。"""
    panel_kv(_subproject("子项目数量"), str(len(entries)))
    if config is not None:
        depth, _exclude = scan_settings(config)
        panel_kv(_subproject("扫描深度"), str(depth))
    ambiguous = [item for item in entries if panel_fields(item)[3]]
    if ambiguous:
        panel_kv(_subproject("歧义主文件"), str(len(ambiguous)), value_style="yellow")
    if stats:
        panel_kv(_subproject("自动新增"), str(stats.get("added_auto", 0)))
        panel_kv(_subproject("手写保留"), str(stats.get("kept_manual", 0)))
        dropped = stats.get("dropped", 0)
        if dropped:
            panel_kv(_subproject("失效淘汰"), str(dropped), value_style="yellow")
    if rc_path is not None:
        panel_kv(_subproject("配置文件"), relative_display(rc_path, root))


def _subproject_row(item: Any) -> None:
    """打印单条子项目的路径、主文件与状态徽标。"""
    label, rel, main, ambiguous, _candidates, manual = panel_fields(item)
    badges: list[tuple[str, str]] = []
    if manual:
        badges.append((_subproject("保留"), "cyan"))
    else:
        badges.append((_subproject("自动"), "green"))
    if main:
        main_display = f"{main}.tex"
        value_style = "yellow" if ambiguous else ""
    else:
        main_display = _subproject("未识别主文件")
        value_style = "yellow"
        badges.append((_subproject("无主文件"), "yellow"))
    if ambiguous:
        badges.append((_subproject("歧义"), "yellow"))

    value = Text()
    value.append(f"{str(Path(rel))}  ·  {main_display}", style=value_style or None)
    for badge_text, badge_style in badges:
        value.append("  ")
        value.append(badge_text, style=badge_style)
    panel_kv(label, value)


def print_subproject_panel(
    entries: list[Any],
    *,
    config: dict[str, Any] | None = None,
    stats: dict[str, int] | None = None,
    rc_path: Path | None = None,
    root: Path | None = None,
) -> None:
    """参照投稿包面板风格打印子项目清单：横幅 + KV 汇总 + 逐条标签/路径/主文件。

    条目行带状态徽标：手写保留 / 歧义 / 无主文件 / 自动新增；汇总区给出
    自动新增、手写保留、失效淘汰计数与相对路径的 rc 文件位置。
    """
    print_message(_subproject("子项目清单已扫描"), "additional")
    _subproject_summary(entries, config, stats, rc_path, root)
    for item in entries:
        _subproject_row(item)

    console.print()
    panel_rule("=", style="white")
    compilable = [item for item in entries if panel_fields(item)[2]]
    if compilable:
        first_label = panel_fields(compilable[0])[0]
        console.print(_subproject("编译示例: pytexmk -s %(label)s") % {"label": first_label})

    dropped_entries = (stats or {}).get("dropped_entries") or []
    if dropped_entries:
        items = ", ".join(f"{name} ({path})" for name, path in dropped_entries)
        console.print(
            _subproject("已清理 %(n)s 个无效子项目别名: %(items)s")
            % {"n": len(dropped_entries), "items": items},
            style="yellow",
        )
