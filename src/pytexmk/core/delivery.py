"""
PyTeXMK

模块职责边界（五层架构 core 层）：**编译产物的归档、复用判定与构建基线记账**。

  ``capture(plan)``        —— 编译前后记录产物签名，识别"本轮新写的文件"
  ``archive(plan, ...)``   —— 把 PDF / SyncTeX 搬到 outdir，并给出可核对结果
  ``validate(plan, ...)``  —— 硬校验：本轮的、完整的、有页面的 PDF
  ``can_skip(plan)``       —— 源 / 参数 / 产物 / 诊断四重一致才整次复用
  ``current_build_key``    —— 构建参数指纹（与 ``core.engine`` 落盘同口径）

判定条件、比较精度、耗时键名全部逐字沿用原 ``cli_compile`` 实现；变化只有
签名：``(args, state)`` → ``BuildPlan``，以及运行期协作者（文件搬运器、
耗时累加字典）由调用方显式传入——core 不持有 CLI 的 ``WorkflowState``。
"""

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

from .deps import iter_source_files as _iter_source_files
from .deps import iter_tex_sources
from .engine import DEFAULT_MAX_EXTRA_COMPILATIONS, build_key
from .plan import BuildPlan
from .state import BuildState, digest_file, discard_build_state

# 沿用既有翻译域，保证英文环境下的归档/复用文案与改造前完全一致
_ = set_language("cli_workflow")

#: 命名索引（imakeidx）的产物后缀：主干不是 jobname，静态 aux_files 覆盖不到
_NAMED_INDEX_SUFFIXES = layout.NAMED_INDEX_SUFFIXES

#: 只由索引工具生成的辅助后缀。native 构建前清理根目录残留时只动这些，
#: 避免把用户手放的 .bbl / .aux 之类一并处理。
#: 这里**不含** `.ist`：makeindex 的样式文件是用户输入，删掉就等于静默删源码。
INDEX_ARTIFACT_SUFFIXES = layout.INDEX_ARTIFACT_SUFFIXES

#: 可能由用户手写、不能无条件删除的索引类后缀：即使 auxdir 已有同名文件，
#: 也要先确认两份内容一致（即根目录只是同一产物的旧副本）才删。
_USER_EDITABLE_INDEX_SUFFIXES = layout.INDEX_USER_EDITABLE_SUFFIXES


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


@dataclass(frozen=True, slots=True)
class SkipDecision:
    """整次复用判定结果。

    当前只区分"能否跳过"；保留数据类而不是布尔值，是为了让后续补充诊断
    理由时不再改调用方签名。
    """

    skip: bool


def _jobname(plan: BuildPlan) -> str:
    return plan.jobname or plan.project_name


def same_directory(left: str | Path, right: str | Path) -> bool:
    """两个目录路径是否指向同一位置（用于避免"自己搬给自己"）。"""
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return str(left) == str(right)


def named_index_aux(
    auxdir: str | Path, jobname: str, aux_files: tuple[str, ...] | list[str],
) -> tuple[str, ...]:
    """把命名索引的产物补进辅助文件清单。

    根目录与 auxdir 都会被扫描，主干取自磁盘上真实存在的 ``*.idx``；与 jobname
    同名的那份已在静态列表里，跳过。返回新清单而不改入参，调用方自行决定
    是否回写自己的状态对象。
    """
    names = list(aux_files)
    for base in (Path(), Path(auxdir)):
        for idx_file in base.glob("*.idx"):
            stem = idx_file.stem
            if stem == jobname:
                continue
            for suffix in _NAMED_INDEX_SUFFIXES:
                name = f"{stem}{suffix}"
                if name not in names:
                    names.append(name)
    return tuple(names)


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
        with (folder / f"{_jobname(plan)}.log").open("rb") as log:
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
    jobname = _jobname(plan)
    # 若 outdir 与源目录是同一个目录，跳过搬移 —— 否则 src 与 dest 是同一文件，
    # 旧实现会“先删 dest 再 move”，等于把刚编译出来的 PDF/SyncTeX 直接删掉。
    archive_src = plan.auxdir if plan.native else "."
    pdf_in_src = Path(archive_src) / f"{jobname}.pdf"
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
        aux_files = named_index_aux(plan.auxdir, jobname, plan.aux_files)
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
    jobname = _jobname(plan)
    out_pdf = Path(plan.outdir) / f"{jobname}.pdf"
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

    out_sync = _find_synctex_sidecar(plan.outdir, jobname)
    if plan.synctex and out_sync is None:
        out.line(
            _("提示：输出目录里缺少 SyncTeX 定位文件（%(n)s.synctex 或 .synctex.gz），编辑器将无法反向跳转")
            % {"n": jobname},
            "warning",
        )


def _find_synctex_sidecar(outdir: str | Path, jobname: str) -> Path | None:
    """按 jobname 找实际存在的 SyncTeX 文件（压缩格式优先）。"""
    for suffix in layout.SYNCTEX_SUFFIXES:
        candidate = Path(outdir) / f"{jobname}{suffix}"
        if candidate.exists():
            return candidate
    return None


def _fail(
    plan: BuildPlan, message: str, *, output: OutputPort | None = None
) -> None:
    """产物不可交付时统一以 ``EXIT_COMPILE_FAILED`` 结束。

    先作废构建基线、再打印红字；退出码说明由 CLI 边界打印，顺序与旧实现一致。
    """
    discard_build_state(plan.auxdir, _jobname(plan))
    (output or NULL_OUTPUT).line(message, "error")
    raise PyTeXMKError(EXIT_COMPILE_FAILED)


def record_output_digests(plan: BuildPlan) -> None:
    """把本轮 PDF/SyncTeX 的摘要写进构建基线（配对校验的依据）。"""
    with contextlib.suppress(Exception):
        jobname = _jobname(plan)
        outdir = Path(plan.outdir)
        pdf = outdir / f"{jobname}.pdf"
        sync: Path | None = None
        if plan.synctex:
            sync = _find_synctex_sidecar(outdir, jobname)
        BuildState(plan.auxdir, jobname).record_outputs(pdf, sync)


def discard_stale_synctex(
    plan: BuildPlan,
    *,
    keep: tuple[str, ...] = (),
    output: OutputPort | None = None,
) -> None:
    """新 PDF 已归档，清掉未随它生成的同名 SyncTeX。"""
    name = _jobname(plan)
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
    for name in named_index_aux(plan.auxdir, _jobname(plan), plan.aux_files):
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
                if suffix in _USER_EDITABLE_INDEX_SUFFIXES and not same_bytes(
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


def can_skip(plan: BuildPlan) -> SkipDecision:
    """判断本次是否可以整次跳过编译（源文件与产物都和上次一致）。

    必要条件缺一不可：
      1. 上次编译判定为收敛（存在无法消除的残留警告时也照样算收敛，
         因为再编译也改变不了它们）；
      2. 所有 ``.tex`` 源文件的 ``(size, mtime_ns)`` 与上次快照一致；
      3. 构建参数指纹（换引擎/换目录/开关 shell-escape/轮次预算）与上次一致；
      4. 构建产物摘要与上次基线一致；
      5. PDF **与 .synctex.gz 都在** outdir 里 —— 只查 PDF 会漏掉“编辑器清理脚本
         删了 synctex.gz”的情形，那样跳过后永远不会自愈，跳转一直是死的；
      6. 日志摘要仍与磁盘上的 ``.log`` 一致（否则终端会漏报真实警告）；
      7. PDF/SyncTeX 仍是上次一起产出的那一对。
    用户显式指定 ``-f/--force-rebuild`` 或 ``-d/--draft`` 时永不跳过。

    判定按“代价从低到高”排序：源文件没动是最常见的失效原因，先查它就能在
    一次目录遍历后返回，不必再算 6 个产物摘要、PDF 摘要与 pypdf 解析。
    """
    if plan.force_rebuild or plan.draft:
        return SkipDecision(False)

    try:
        tracker = BuildState(plan.auxdir, _jobname(plan))
        if not tracker.was_converged():
            return SkipDecision(False)
        if not tracker.sources_unchanged(iter_source_files(plan)):
            return SkipDecision(False)
        # 换引擎/换目录/开关 shell-escape/改轮次预算后，"源文件没动"不再成立：
        # 两个不可比的 PDF 会被当成同一个。
        previous_key = tracker.build_key()
        if not previous_key or previous_key != current_build_key(plan):
            return SkipDecision(False)
        if not tracker.baseline_matches_current():
            return SkipDecision(False)
        if not outputs_present(plan, tracker):
            return SkipDecision(False)
        # 复用产物必须同时能复用**诊断**：日志被删除/清空/替换后，PyTeXLogs
        # 只会返回全零摘要，终端会漏报真实的警告 / 错误。
        if not diagnostics_reusable(tracker):
            return SkipDecision(False)
        # PDF 与 SyncTeX 必须仍是上次一起产出的那一对；外部替换任意一份都重编。
        return SkipDecision(outputs_match_record(plan, tracker))
    except Exception:  # 状态文件不可用就老老实实编译
        return SkipDecision(False)


def outputs_match_record(plan: BuildPlan, tracker: BuildState) -> bool:
    """outdir 的 PDF/SyncTeX 是否与上次记录的摘要一致。

    摘要只有在“文件确实变了”时才重算：``(size, mtime_ns)`` 与记录一致即可
    证明没被替换过，此时再读一遍 1 MB 的 PDF 只为验证一个已知结论，纯属浪费。
    """
    record = tracker.output_record()
    if not record or not record.get("pdf"):
        return False
    jobname = _jobname(plan)
    outdir = Path(plan.outdir)
    pdf = outdir / f"{jobname}.pdf"
    if not tracker.output_stat_matches("pdf", pdf) and record.get("pdf") != digest_file(pdf):
        return False
    if not plan.synctex:
        return record.get("synctex") is None and _find_synctex_sidecar(outdir, jobname) is None
    synced = [
        outdir / f"{jobname}{suffix}" for suffix in layout.SYNCTEX_SUFFIXES
        if (outdir / f"{jobname}{suffix}").is_file()
    ]
    if len(synced) != 1:
        return False
    if tracker.output_stat_matches("synctex", synced[0]):
        return True
    return record.get("synctex") == digest_file(synced[0])


def diagnostics_reusable(tracker: BuildState) -> bool:
    """上一轮记录的日志摘要是否仍与磁盘上的 ``.log`` 一致。"""
    record = tracker.diagnostics_record()
    if not record.get("available"):
        return False
    log_path = tracker.log_path()
    if not log_path.is_file():
        return False
    return record.get("digest") == digest_file(log_path)


def outputs_present(plan: BuildPlan, tracker: BuildState | None = None) -> bool:
    """outdir 里是否同时有**可交付**的 PDF 与 SyncTeX（缺任一都必须重编）。

    PDF 不能只查存在：被覆盖成文本、解析失败或零页的旧文件同样会让缓存跳过，
    用户拿到的就是一份坏产物。

    传入 ``tracker`` 时先比身份：上次成功构建已把 ``(size, mtime_ns)`` 与摘要
    一起落盘，身份一致就说明是本轮验过的那份 PDF，无需再让 pypdf 解析一遍
    （0.86 MB 论文 ≈ 117 ms，Linux 上还有 ~118 ms 的 ``import pypdf``）。
    """
    jobname = _jobname(plan)
    outdir = Path(plan.outdir)
    pdf = outdir / f"{jobname}.pdf"
    if tracker is None or not tracker.output_stat_matches("pdf", pdf):
        if not inspect_pdf(pdf).ok:
            return False
    if not plan.synctex:
        return True
    return _find_synctex_sidecar(outdir, jobname) is not None


def current_build_key(plan: BuildPlan) -> str:
    """按计划计算构建参数指纹（与 core.engine 落盘时同口径）。"""
    from pytexmk.base.version import __version__

    # 延迟导入：与旧实现保持一致，调用方（含测试）仍可替换
    # ``pytexmk.core.runner`` 上的这三个函数。
    from .runner import detect_shell_escape, effective_interaction, normalize_shell_escape_flag

    jobname = _jobname(plan)
    if str(plan.shell_escape).lower() == "auto":
        # 源文件未变时没有必要把全部 .tex 再读一遍判断 \write18/minted；
        # 上次成功构建已把实际生效值落盘，直接复用。旧状态没有该字段时才扫描。
        recorded = BuildState(plan.auxdir, jobname).shell_escape_record()
        if recorded is not None:
            shell_escape = recorded
        else:
            shell_escape = detect_shell_escape(iter_tex_sources(plan.project_name))
    else:
        shell_escape = normalize_shell_escape_flag(plan.shell_escape)

    max_extra = (
        DEFAULT_MAX_EXTRA_COMPILATIONS if plan.max_extra is None else int(plan.max_extra)
    )
    return build_key({
        "engine": plan.engine,
        "interaction": effective_interaction(plan.interaction),
        "shell_escape": bool(shell_escape),
        "synctex": bool(plan.synctex),
        "draft": bool(plan.draft),
        "native": bool(plan.native),
        "outdir": str(plan.outdir),
        "auxdir": str(plan.auxdir),
        "extra_args": list(plan.extra_args),
        "jobname": jobname,
        # 轮次预算必须进复用键：`--max-runs 0` 与默认 8 的收敛程度不同，
        # 旧实现漏了它，改预算后仍会复用上一轮 PDF。
        "max_extra": max_extra,
        "version": __version__,
    })


def iter_source_files(plan: BuildPlan):
    """C1：源快照覆盖 .tex + .fls 依赖（图片/宏包/bib）。"""
    yield from _iter_source_files(
        plan.project_name, plan.auxdir, fls_name=_jobname(plan)
    )
