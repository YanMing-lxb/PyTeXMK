"""Curated 分段面板：``-ap`` 子项目 / ``-f -sp`` 编译段的实时三阶段呈现。

与 standalone 单独编译的横幅、检测报告、分组摘要、时长统计表互不影响。面板走
独立 ``presenter`` 通道：批次/打包静默原始 chatter（共享 console 切到 devnull）
时，阶段头、逐轮行与后处理块仍能实时落到真实 stdout。
"""

from pathlib import Path
from typing import Any

from rich.text import Text

from ..base.console import presenter
from ..base.i18n import set_language
from ..base.messages import panel_kv, phase_header

_ = set_language("cli_workflow")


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
        self.root_cwd = getattr(state, "root_cwd", None) or original_cwd

    def _rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root_cwd).as_posix()
        except (OSError, ValueError):
            return str(path)

    # ── 阶段一 · 预处理 ──
    def preprocess(self) -> None:
        phase_header(_("开始预处理"), output=presenter)
        work_root = self.state.work_root
        if work_root is not None:
            panel_kv(_("项目路径"), self._rel(Path(work_root)), value_style="dim", output=presenter)
        if self.state.output_name:
            panel_kv(_("主文件名"), f"{self.state.output_name}.tex", output=presenter)
        if self.state.compiled_program:
            panel_kv(_("编译程序"), self.state.compiled_program, output=presenter)

    # ── 阶段二 · 编译 ──
    def compile_header(self) -> None:
        presenter.print()
        phase_header(_("开始编译"), output=presenter)

    def round(self, round_no: int, seconds: float) -> None:
        print_compile_round(self.state.compiled_program, round_no, seconds)

    # ── 阶段三 · 后处理 ──
    def postprocess(self) -> None:
        presenter.print()
        phase_header(_("开始后处理"), output=presenter)
        archived = (
            _("PDF / synctex 到输出目录") if self.state.synctex else _("PDF 到输出目录")
        )
        panel_kv(_("归档文件"), archived, output=presenter)

        summary = self.state.last_summary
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

        work_root = Path(self.state.work_root) if self.state.work_root else self.root_cwd
        log = Path(self.state.auxdir) / f"{self.state.output_name}.log"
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

        if self.state.warning_block:
            presenter.print()
            for line in self.state.warning_block.splitlines():
                presenter.print(line, markup=False)

