"""构建复用判定：源、参数、产物与诊断四重一致性。"""

from dataclasses import dataclass
from pathlib import Path

from pytexmk.io import layout
from pytexmk.io.pdf import inspect_pdf

from ..shared.build_key import DEFAULT_MAX_EXTRA_COMPILATIONS, build_key
from ..shared.deps import iter_source_files as _iter_source_files
from ..shared.deps import iter_tex_sources
from ..shared.plan import BuildPlan
from ..shared.state import BuildState, digest_file
from .delivery_naming import find_synctex_sidecar, jobname


@dataclass(frozen=True, slots=True)
class SkipDecision:
    """整次复用判定结果。

    当前只区分"能否跳过"；保留数据类而不是布尔值，是为了让后续补充诊断
    理由时不再改调用方签名。
    """

    skip: bool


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
        tracker = BuildState(plan.auxdir, jobname(plan))
        if not tracker.was_converged():
            return SkipDecision(False)
        if not tracker.sources_unchanged(
            _iter_source_files(plan.project_name, plan.auxdir, fls_name=jobname(plan))
        ):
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
    name = jobname(plan)
    outdir = Path(plan.outdir)
    pdf = outdir / f"{name}.pdf"
    if not tracker.output_stat_matches("pdf", pdf) and record.get("pdf") != digest_file(pdf):
        return False
    if not plan.synctex:
        return record.get("synctex") is None and find_synctex_sidecar(outdir, name) is None
    synced = [
        outdir / f"{name}{suffix}" for suffix in layout.SYNCTEX_SUFFIXES
        if (outdir / f"{name}{suffix}").is_file()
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
    name = jobname(plan)
    outdir = Path(plan.outdir)
    pdf = outdir / f"{name}.pdf"
    if tracker is None or not tracker.output_stat_matches("pdf", pdf):
        if not inspect_pdf(pdf).ok:
            return False
    if not plan.synctex:
        return True
    return find_synctex_sidecar(outdir, name) is not None


def current_build_key(plan: BuildPlan) -> str:
    """按计划计算构建参数指纹（与 core.engine 落盘时同口径）。"""
    from pytexmk.base.version import __version__

    # 延迟导入：与旧实现保持一致，调用方（含测试）仍可替换
    # ``pytexmk.core.engine.runner`` 上的这三个函数。
    from ..engine.runner import detect_shell_escape, effective_interaction, normalize_shell_escape_flag

    name = jobname(plan)
    if str(plan.shell_escape).lower() == "auto":
        # 源文件未变时没有必要把全部 .tex 再读一遍判断 \\write18/minted；
        # 上次成功构建已把实际生效值落盘，直接复用。旧状态没有该字段时才扫描。
        recorded = BuildState(plan.auxdir, name).shell_escape_record()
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
        "jobname": name,
        # 轮次预算必须进复用键：`--max-runs 0` 与默认 8 的收敛程度不同，
        # 旧实现漏了它，改预算后仍会复用上一轮 PDF。
        "max_extra": max_extra,
        "version": __version__,
    })
