"""PDF 修复/预览的终端展示层；PDF 操作本身留在 :mod:`pytexmk.io.pdf`。"""

from pathlib import Path

from ..base.i18n import set_language
from ..io.pdf import PdfFileOperation, PdfRepairResult
from .output import RichOutput

_ = set_language("pdf_tools")


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def repair(
    operation: PdfFileOperation,
    project_name: str,
    root_dir: str,
    excluded_folder: str,
    auxdir: str | None = None,
    targets: list[str] | None = None,
    *,
    output: RichOutput | None = None,
) -> PdfRepairResult:
    """执行 PDF 修复并按既有版式显示结果。"""
    out = output
    root = Path(root_dir)

    def _show_candidates(candidates: list[Path]) -> None:
        if out is not None:
            out.segments(
                [
                    (_("找到 PDF 文件数目: "), "plain"),
                    (str(len(candidates)), "bold cyan"),
                ]
            )

    result = operation.pdf_repair(
        project_name,
        root_dir,
        excluded_folder,
        auxdir,
        targets,
        on_candidates=_show_candidates,
    )
    if out is None:
        return result
    if result.status == "no-recorder":
        out.line(_("未找到可信的 .fls recorder，未执行任何修复。"), "warning")
        if result.listing:
            out.line(
                _("以下 PDF 是潜在候选（只读列出，可用 -rp 显式指定要修复的文件）:")
            )
            for path in result.listing[:20]:
                out.line("  " + _relative(path, root), "muted")
            if len(result.listing) > 20:
                out.line(
                    _("其余 %(n)s 个候选未列出") % {"n": len(result.listing) - 20},
                    "muted",
                )
    elif result.status == "none":
        out.line(_("当前路径下没有被引用的 PDF 文件"), "warning")
    elif result.ok:
        out.message(_("PDF 修复完成"), "success")
        out.panel_kv(_("修复文件"), f"{len(result.candidates)} 个")
    return result
