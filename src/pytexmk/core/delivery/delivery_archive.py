"""编译产物归档、校验与构建基线记账。"""

from __future__ import annotations

import contextlib
import filecmp
from dataclasses import dataclass
from pathlib import Path

from pytexmk.base.errors import EXIT_COMPILE_FAILED, PyTeXMKError
from pytexmk.base.i18n import set_language
from pytexmk.base.output import NULL_OUTPUT, OutputPort
from pytexmk.base.timing import time_count
from pytexmk.io import layout
from pytexmk.io.file_ops import FileMoveRemoveManager
from pytexmk.io.pdf import inspect_pdf

from ..shared.plan import BuildPlan
from ..shared.state import BuildState, digest_file, discard_build_state
from .delivery_naming import (
    INDEX_ARTIFACT_SUFFIXES,
    USER_EDITABLE_INDEX_SUFFIXES,
    find_synctex_sidecar,
    jobname,
    named_index_aux,
    same_directory,
)

_ = set_language("cli_workflow")


@dataclass(slots=True)
class ArchiveResult:
    """一次归档的可核对结果。

    ``had_pdf``     归档前编译落点是否有本轮产生的 PDF；
    ``moved``       实际搬动的文件个数（PDF + SyncTeX）；
    ``source_pdf``  归档后编译落点仍残留的 PDF；非空说明搬移没有真正完成。
    """

    had_pdf: bool
    moved: int
    source_pdf: Path | None


def capture(plan: BuildPlan, *, output: OutputPort | None = None) -> dict[str, tuple]:
    """记录编译落点的同名产物，供归档识别本轮新文件。"""
    source = Path(plan.auxdir if plan.native else ".")
    try:
        return {
            name: signature for name in plan.out_files
            if (signature := _output_signature(source / name)) is not None
        }
    except OSError as exc:
        _fail(plan, _("无法读取编译产物: ") + str(exc), output=output)


def publish(
    plan: BuildPlan,
    before: dict[str, tuple],
    *,
    mover: FileMoveRemoveManager | None = None,
    runtime: dict | None = None,
    archive_aux: bool = True,
    output: OutputPort | None = None,
) -> None:
    """归档本轮写入的 PDF/SyncTeX，并校验可交付结果。"""
    after = capture(plan, output=output)
    produced = [name for name, signature in after.items() if signature != before.get(name)]
    if _engine_reported_no_pages(plan):
        produced.clear()
    result = archive(
        plan,
        produced,
        mover=mover,
        runtime=runtime,
        archive_aux=archive_aux,
        output=output,
    )
    validate(plan, result, output=output)


def _engine_reported_no_pages(plan: BuildPlan) -> bool:
    """最后一轮没有页面时，即使前一轮生成过 PDF 也不能交付。"""
    folder = Path(plan.auxdir if plan.native else ".")
    try:
        with (folder / f"{jobname(plan)}.log").open("rb") as log:
            log.seek(max(0, log.seek(0, 2) - 8192))
            tail = b"\n" + log.read()
    except OSError:
        return False
    return tail.rfind(b"\nNo pages of output.") > tail.rfind(b"\nOutput written on ")


def _output_signature(path: Path) -> tuple[int, int, int, int, int, str | None] | None:
    """区分本轮写入和原地残留的产物，兼容时间戳精度较低的文件系统。"""
    try:
        stamp = path.stat()
    except FileNotFoundError:
        return None
    return (
        stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns,
        stamp.st_ctime_ns, digest_file(path),
    )


def archive(
    plan: BuildPlan,
    produced: list[str] | None = None,
    *,
    mover: FileMoveRemoveManager | None = None,
    runtime: dict | None = None,
    archive_aux: bool = True,
    output: OutputPort | None = None,
) -> ArchiveResult:
    """把 PDF / SyncTeX 从编译落点搬到 outdir，返回可核对的归档结果。"""
    out = output or NULL_OUTPUT
    mover = mover if mover is not None else FileMoveRemoveManager()
    name = jobname(plan)
    # 若 outdir 与源目录是同一个目录，跳过搬移 —— 否则 src 与 dest 是同一文件，
    # 旧实现会“先删 dest 再 move”，等于把刚编译出来的 PDF/SyncTeX 直接删掉。
    archive_src = plan.auxdir if plan.native else "."
    pdf_in_src = Path(archive_src) / f"{name}.pdf"
    if produced is None:
        produced = [name for name in plan.out_files if (Path(archive_src) / name).is_file()]
    had_pdf = pdf_in_src.name in produced
    delivered = produced if had_pdf else []
    archived = _("PDF / synctex") if plan.synctex else "PDF"
    moved = 0
    pdf_published = False
    same_dir = same_directory(archive_src, plan.outdir)
    if same_dir:
        out.line(
            _("输出目录与辅助目录相同，%(p)s 已在目标位置，跳过归档") % {"p": archived},
            "warning",
        )
    elif had_pdf:
        out.line(_("归档 %(p)s 到输出目录...") % {"p": archived}, "warning")
        pdf_move = time_count(
            mover.move_specific_files, [pdf_in_src.name], archive_src, plan.outdir
        )
        moved = pdf_move.value
        elapsed = pdf_move.seconds
        sidecars = [name for name in delivered if name != pdf_in_src.name]
        pdf_published = moved == 1
        if pdf_published and sidecars:
            sync_move = time_count(
                mover.move_specific_files, sidecars, archive_src, plan.outdir
            )
            moved += sync_move.value
            elapsed += sync_move.seconds
        if runtime is not None:
            runtime["move_out_outdir"] = round(elapsed, 4)

    if archive_aux and not plan.native:
        # 本轮新建的命名索引（首次出现的主干）只有编译后才在磁盘上看到
        aux_files = named_index_aux(plan.auxdir, name, plan.aux_files)
        out.line(_("移动辅助文件到辅助目录..."), "warning")
        runtime_move_aux_auxdir = time_count(
            mover.move_specific_files, list(aux_files), ".", plan.auxdir
        ).seconds
        if runtime is not None:
            runtime["move_aux_auxdir"] = runtime_move_aux_auxdir

    # 只有真的尝试过搬移，才把“源目录仍残留 PDF”当作归档失败；
    # outdir 与 auxdir 相同（如 `-o .`）时 PDF 本来就在目标位置，不能误判。
    leftover = pdf_in_src if had_pdf and not same_dir and pdf_in_src.exists() else None
    if had_pdf and not same_dir and moved != len(delivered) and leftover is None:
        if pdf_published:
            discard_stale_synctex(plan, output=out)
        _fail(plan, _("编译产物未能完整归档: ") + str(plan.outdir), output=out)
    if had_pdf and leftover is None:
        discard_stale_synctex(plan, keep=tuple(delivered), output=out)
    return ArchiveResult(had_pdf=had_pdf, moved=moved, source_pdf=leftover)


def validate(
    plan: BuildPlan, result: ArchiveResult, *, output: OutputPort | None = None
) -> None:
    """归档后的硬校验：产物必须是**本轮的、完整的、有页面的** PDF。

    旧实现只查 outdir 里“有没有同名文件”。于是：搬移失败时看的是旧 PDF；
    编译没产出 PDF 时看的是上一轮 PDF；被覆盖成文本的文件也照样算成功。
    归档结果必须包含本轮写入的 PDF，且文件可解析并至少有一页。
    """
    out = output or NULL_OUTPUT
    name = jobname(plan)
    out_pdf = Path(plan.outdir) / f"{name}.pdf"
    if result.source_pdf is not None:
        _fail(
            plan,
            _("编译产物归档失败：%(p)s 仍留在 %(s)s（可能被占用或目录不可写）")
            % {"p": out_pdf, "s": result.source_pdf.parent},
            output=out,
        )

    if not result.had_pdf:
        _fail(plan, _("本轮编译没有生成新 PDF: ") + str(out_pdf), output=out)
    status = inspect_pdf(out_pdf)
    if not status.ok:
        reason_text = {
            "missing": _("输出目录里没有 PDF（编译可能未产出页面）"),
            "empty": _("PDF 是空文件"),
            "not-pdf": _("PDF 文件内容不是有效的 PDF（可能被其他程序覆盖）"),
            "no-pages": _("PDF 没有页面（文档为空或只含不可排版内容）"),
            "corrupt": _("PDF 结构损坏，无法解析"),
            "unreadable": _("PDF 无法读取（可能被占用）"),
        }.get(status.reason, _("PDF 校验失败"))
        _fail(
            plan,
            _("编译产物校验失败: %(p)s（%(r)s）") % {"p": out_pdf, "r": reason_text},
            output=out,
        )

    out_sync = find_synctex_sidecar(plan.outdir, name)
    if plan.synctex and out_sync is None:
        out.line(
            _("提示：输出目录里缺少 SyncTeX 定位文件（%(n)s.synctex 或 .synctex.gz），编辑器将无法反向跳转")
            % {"n": name},
            "warning",
        )


def _fail(
    plan: BuildPlan, message: str, *, output: OutputPort | None = None
) -> None:
    """产物不可交付时统一以 ``EXIT_COMPILE_FAILED`` 结束。

    先作废构建基线、再打印红字；退出码说明由 CLI 边界打印，顺序与旧实现一致。
    """
    discard_build_state(plan.auxdir, jobname(plan))
    (output or NULL_OUTPUT).line(message, "error")
    raise PyTeXMKError(EXIT_COMPILE_FAILED)


def record_output_digests(plan: BuildPlan) -> None:
    """把本轮 PDF/SyncTeX 的摘要写进构建基线（配对校验的依据）。"""
    with contextlib.suppress(Exception):
        name = jobname(plan)
        outdir = Path(plan.outdir)
        pdf = outdir / f"{name}.pdf"
        sync: Path | None = None
        if plan.synctex:
            sync = find_synctex_sidecar(outdir, name)
        BuildState(plan.auxdir, name).record_outputs(pdf, sync)


def discard_stale_synctex(
    plan: BuildPlan,
    *,
    keep: tuple[str, ...] = (),
    output: OutputPort | None = None,
) -> None:
    """新 PDF 已归档，清掉未随它生成的同名 SyncTeX。"""
    name = jobname(plan)
    if not name:
        return
    for suffix in layout.SYNCTEX_SUFFIXES:
        filename = f"{name}{suffix}"
        if filename in keep:
            continue
        path = Path(plan.outdir) / filename
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            _fail(
                plan,
                _("无法清除旧 SyncTeX: ") + f"{path}: {exc}",
                output=output,
            )


def same_bytes(left: Path, right: Path) -> bool:
    """两份文件内容是否完全相同；读不了就当不同（保守，宁可保留）。"""
    try:
        return filecmp.cmp(left, right, shallow=False)
    except OSError:
        return False


def sweep_stale_root_aux(plan: BuildPlan, *, output: OutputPort | None = None) -> None:
    """native 构建前清掉根目录里残留的索引类辅助文件。

    TeX 找输入文件时根目录优先于 ``-output-directory``：如果之前用过
    ``--no-native``（文件留在根目录），本次 native 构建新生成的 ``auxdir/main.ind``
    会被根目录那份旧 ``main.ind`` 遮住，``\\printindex`` 打出来的是旧索引。
    这里对索引类后缀做一次清理：auxdir 已有同名文件就删根目录的旧副本，
    auxdir 还没有就把它挪进去。
    """
    auxdir = Path(plan.auxdir)
    out = output or NULL_OUTPUT
    # `auxdir = "."`（或等价路径）时，根目录副本与辅助目录里的就是同一批文件：
    # 旧实现把 main.ind 移进 "."（自己搬给自己）后又被删除，有效索引直接消失。
    if same_directory(auxdir, "."):
        return
    for name in named_index_aux(plan.auxdir, jobname(plan), plan.aux_files):
        suffix = Path(name).suffix
        if suffix not in INDEX_ARTIFACT_SUFFIXES:
            continue
        root_copy = Path(name)
        aux_copy = auxdir / name
        if not root_copy.exists():
            continue
        try:
            if root_copy.resolve() == aux_copy.resolve():
                continue
            if aux_copy.exists():
                if suffix in USER_EDITABLE_INDEX_SUFFIXES and not same_bytes(
                    root_copy, aux_copy
                ):
                    # 同名但内容不同：根目录这份可能是用户手写的样式文件，
                    # 删掉就再也回不来了。保留并明确告知，让用户自己决定。
                    out.line(
                        _(
                            "根目录 %(f)s 与辅助目录同名但内容不同，已保留（疑似手写样式文件）"
                        )
                        % {"f": name},
                        "warning",
                    )
                    continue
                root_copy.unlink()
                out.line(
                    _("清理根目录残留的辅助文件: %(f)s") % {"f": name},
                    "muted",
                )
            else:
                auxdir.mkdir(parents=True, exist_ok=True)
                root_copy.replace(aux_copy)
        except OSError:
            # 文件被占用（编辑器/预览器）时保持原样，不能因此让编译失败
            continue
