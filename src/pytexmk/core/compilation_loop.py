"""编译收敛循环：首轮、额外轮次、检测、工具调度与构建基线落盘。"""

import contextlib
import hashlib
import json
from dataclasses import dataclass, field

from pytexmk.base.i18n import set_language
from pytexmk.base.output import NULL_OUTPUT, CompileReport, OutputPort
from pytexmk.base.timing import time_count
from pytexmk.base.version import __version__

from .deps import iter_source_files
from .plan import BuildPlan
from .project import standardize_name
from .runner import effective_interaction
from .state import BuildState

_ = set_language("compile_engine")

# 变更类维度：只有这些维度非零，才代表"再编译一次可能改变结果"。
# log 维度只是警告信号，它本身无法被继续编译消除，因此不参与推进判断。
ACTIONABLE_DIMS = ("bib", "idx", "toc", "aux", "out")


def accumulate_tool_time(
    runtime_dict: dict[str, float],
    prefix: str,
    tool: str,
    seconds: float,
    round_no: int,
) -> None:
    """累加同类工具的总时长，并按轮次留一条明细键供调用次数统计。"""
    total_key = f"{prefix}_{tool}"
    runtime_dict[total_key] = round(runtime_dict.get(total_key, 0.0) + seconds, 4)
    runtime_dict[f"{total_key}_{round_no}"] = seconds


def has_actionable_work(dims: dict[str, int]) -> bool:
    """是否还存在"继续编译可能改变结果"的维度。"""
    return any(dims.get(key, -1) > 0 for key in ACTIONABLE_DIMS)


def extra_round_allowed(
    stop_reason: str,
    next_extra: int,
    tools_pending: bool,
    current_times: int,
    max_extra: int,
) -> bool:
    """收敛循环是否还允许再编一轮。"""
    if stop_reason:
        return False
    if (current_times - 1) >= max_extra:
        return False
    return next_extra > 0 or tools_pending


def first_round_stop_reason(dims: dict[str, int], tools_pending: bool) -> str:
    """首轮能否直接判定 ``stable``。"""
    if has_actionable_work(dims) or tools_pending:
        return ""
    return "stable"


def convergence_stop_reason(
    dims: dict[str, int],
    seen_fingerprints: list[str],
    current_fingerprint: str,
    signals: dict[str, list[str]] | None = None,
) -> str:
    """判断是否应当停止 while 收敛，返回停止原因（空串表示继续编译）。"""
    if current_fingerprint in seen_fingerprints:
        previous = seen_fingerprints[-1] if seen_fingerprints else None
        return "fixed_point" if current_fingerprint == previous else "cycle"

    if not has_actionable_work(dims):
        return "stable"

    if dims.get("log", -1) > 0 and signals is not None:
        transient = signals.get("transient") or []
        permanent = signals.get("permanent") or []
        # 只剩永久信号时，非零维度只是被它们拖着的"伪需求"
        if permanent and not transient:
            return "log_stalled"

    return ""


def run_xdv_if_needed(
    compiled_program,
    native,
    compile_model,
    runtime_dict,
    *,
    quiet=False,
    output: OutputPort | None = None,
) -> None:
    """XeLaTeX 传统两段式：**非 native** 时才需要 dvipdfmx 把 `.xdv` 转 PDF。"""
    if compiled_program != "XeLaTeX" or native:
        return
    if not quiet:
        (output or NULL_OUTPUT).message(_("DVIPDFMX 编译"), "running")
    runtime_dict["dvipdfmx"] = time_count(compile_model.compile_xdv).seconds


def run_pythontex_if_present(
    compile_model,
    runtime_dict,
    compiled_program,
    *,
    quiet=False,
    output: OutputPort | None = None,
) -> bool:
    """若首轮 LaTeX 生成了 ``.pytxcode``，先跑 pythontex，再补一轮 LaTeX。"""
    if not compile_model.has_pythontex_code():
        return False
    out = output or NULL_OUTPUT
    if not quiet:
        out.message(_("pythontex 处理代码块"), "running")
    runtime_dict["pythontex"] = time_count(compile_model.compile_pythontex).seconds
    if not quiet:
        out.message(_("pythontex 后重新编译 LaTeX"), "running")
    runtime_dict["latex_after_pythontex"] = time_count(compile_model.compile_tex).seconds
    return True


class ToolRunner:
    """按需触发文献/索引工具，并记录“工具产物尚未被 TeX 消费”的状态。"""

    def __init__(self, detector, compile_model, runtime_dict, *, quiet, out):
        self.detector = detector
        self.compile_model = compile_model
        self.runtime_dict = runtime_dict
        self.quiet = quiet
        self.out = out
        self.bib_signature_done: str | None = None
        self.bib2gls_done = False
        self.index_signature_done: str | None = None
        self.tools_pending = False

    def _record(self, prefix: str, tool: str, seconds: float, round_no: int) -> None:
        accumulate_tool_time(self.runtime_dict, prefix, tool, seconds, round_no)

    def run_bib(self, det, round_no: int) -> None:
        needs_bib = bool(det.bib_engine) and det.latex_compilation_times_bib != 0
        needs_bib2gls = bool(getattr(self.detector, "bib2gls_mode", False)) and not self.bib2gls_done
        if not needs_bib and not needs_bib2gls:
            return
        signature = self.detector.aux_signature()
        if signature == self.bib_signature_done and not needs_bib2gls:
            return
        if needs_bib:
            if not self.quiet:
                self.out.message(_("%(args)s 编译文献") % {"args": det.bib_engine}, "running")
            runtime_bib = time_count(self.compile_model.compile_bib, det.bib_engine).seconds
            self._record("bib", det.bib_engine, runtime_bib, round_no)
            self.tools_pending = True
        if needs_bib2gls:
            if not self.quiet:
                self.out.message(_("bib2gls 编译术语表"), "running")
            runtime_b2g = time_count(self.compile_model.compile_bib2gls).seconds
            self.runtime_dict["bib2gls"] = round(
                self.runtime_dict.get("bib2gls", 0.0) + runtime_b2g, 4
            )
            self.bib2gls_done = True
            self.tools_pending = True
        self.bib_signature_done = signature
        self.detector.invalidate_cache()

    def run_index(self, det, round_no: int) -> None:
        if not det.index_run_cmds:
            return
        signature = self.detector.index_signature()
        if signature == self.index_signature_done:
            return
        for cmd in det.index_run_cmds:
            if not self.quiet:
                self.out.message(_("%(args)s 编译") % {"args": cmd[0]}, "running")
            runtime_index = time_count(self.compile_model.compile_index, cmd).seconds
            self._record("index", cmd[0], runtime_index, round_no)
            self.tools_pending = True
        self.index_signature_done = signature
        self.detector.invalidate_cache()


@dataclass(frozen=True, slots=True)
class BuildOutcome:
    """一次主编译的事实结果：计时累加器 + 停止原因 + 实际轮次。"""

    runtime: dict[str, float]
    stop_reason: str
    rounds: int


@dataclass
class RoundState:
    """一次主编译在轮次之间的可变状态。"""

    runtime: dict[str, float] = field(default_factory=dict)
    current_times: int = 1
    total_compilations: int = 1
    dims: dict[str, int] = field(default_factory=dict)
    signals: dict[str, list[str]] = field(default_factory=dict)
    stop_reason: str = ""
    seen_fingerprints: list[str] = field(default_factory=list)
    latex_compilation_times: int = 0
    tools_pending: bool = False
    cite_counter: object = None
    toc_file: str = ""
    index_aux_content_old: dict = field(default_factory=dict)
    aux_content_old: str = ""
    out_content_old: str = ""
    detection: object = None


class CompilationLoop:
    """按原 ``_run_impl`` 顺序驱动首轮、检测、工具与额外轮次。"""

    def __init__(
        self,
        plan: BuildPlan,
        compile_model,
        detector,
        *,
        max_extra: int,
        round_callback=None,
        output: OutputPort | None = None,
    ):
        self.plan = plan
        self.compile_model = compile_model
        self.detector = detector
        self.max_extra = max_extra
        self.round_callback = round_callback
        self.out = output or NULL_OUTPUT
        self.quiet = plan.quiet
        self.state = RoundState()
        self.build_state = BuildState(plan.auxdir, compile_model.jobname)
        self.fingerprint_options = build_options(plan, compile_model, max_extra)
        self.tools = ToolRunner(
            detector,
            compile_model,
            self.state.runtime,
            quiet=self.quiet,
            out=self.out,
        )

    def prepare_first_round(self) -> None:
        st = self.state
        runtime_read, return_read, _err = time_count(
            self.detector.prepare_LaTeX_output_files,
        )
        st.cite_counter, st.toc_file, st.index_aux_content_old = return_read
        st.runtime["detect_aux"] = runtime_read
        st.aux_content_old, st.out_content_old = self.detector.prepare_aux_out_snapshots()

        if not self.quiet:
            self.out.message(_("1 次 %(args)s 编译") % {"args": self.plan.engine}, "running")
        runtime_latex = time_count(self.compile_model.compile_tex).seconds
        st.runtime["latex_1"] = runtime_latex
        if self.round_callback is not None:
            self.round_callback(1, runtime_latex)
        self.detector.invalidate_cache()

        run_pythontex_if_present(
            self.compile_model, st.runtime, self.plan.engine, quiet=self.quiet, output=self.out
        )
        self.detector.invalidate_cache()

        self._detect(accumulate=False)
        self.tools.run_bib(st.detection, st.current_times)
        self.tools.run_index(st.detection, st.current_times)
        st.tools_pending = self.tools.tools_pending
        st.seen_fingerprints = [self.detector.state_fingerprint()]
        st.signals = self.detector.classify_signals()
        st.stop_reason = first_round_stop_reason(st.dims, st.tools_pending)
        self.emit_round_report(1, reached_limit=False)

    def run_latex_round(self) -> None:
        st = self.state
        st.current_times += 1
        st.total_compilations += 1

        runtime_prep, return_prep, _err = time_count(self.detector.prepare_LaTeX_output_files)
        st.cite_counter, st.toc_file, st.index_aux_content_old = return_prep
        st.runtime["detect_aux"] = round(st.runtime.get("detect_aux", 0.0) + runtime_prep, 4)
        runtime_snap, snapshots, _err = time_count(self.detector.prepare_aux_out_snapshots)
        st.aux_content_old, st.out_content_old = snapshots
        st.runtime["detect_aux"] = round(st.runtime.get("detect_aux", 0.0) + runtime_snap, 4)

        if not self.quiet:
            self.out.message(
                _("%(args1)s 次 %(args2)s 编译") % {
                    "args1": str(st.current_times),
                    "args2": self.plan.engine,
                },
                "running",
            )
        self.tools.tools_pending = False
        st.tools_pending = False
        runtime_latex = time_count(self.compile_model.compile_tex).seconds
        st.runtime[f"latex_{st.current_times}"] = runtime_latex
        if self.round_callback is not None:
            self.round_callback(st.current_times, runtime_latex)
        self.detector.invalidate_cache()

    def _detect(self, *, accumulate: bool) -> None:
        st = self.state
        runtime_detect, return_detect, _err = time_count(
            self.detector.run_full_detection,
            cite_counter_old=st.cite_counter,
            toc_file_old=st.toc_file,
            index_aux_content_old=st.index_aux_content_old,
            aux_content_old=st.aux_content_old,
            out_content_old=st.out_content_old,
        )
        st.detection = return_detect
        st.dims = return_detect.dims
        st.latex_compilation_times = return_detect.latex_compilation_times
        if accumulate:
            st.runtime["detect_state"] = round(st.runtime.get("detect_state", 0.0) + runtime_detect, 4)
        else:
            st.runtime["detect_state"] = runtime_detect

    def run_extra_rounds(self) -> None:
        st = self.state
        while extra_round_allowed(
            st.stop_reason,
            st.latex_compilation_times,
            st.tools_pending,
            st.current_times,
            self.max_extra,
        ):
            self.run_latex_round()
            self._detect(accumulate=True)
            self.tools.run_bib(st.detection, st.current_times)
            self.tools.run_index(st.detection, st.current_times)
            st.tools_pending = self.tools.tools_pending

            current_fingerprint = self.detector.state_fingerprint()
            st.signals = self.detector.classify_signals()
            st.stop_reason = convergence_stop_reason(
                st.dims, st.seen_fingerprints, current_fingerprint, st.signals
            )
            st.seen_fingerprints.append(current_fingerprint)

            reached_limit = (st.current_times - 1) >= self.max_extra and st.latex_compilation_times > 0
            if st.stop_reason and st.tools_pending:
                st.stop_reason = "tool-pending" if reached_limit else ""
            if not st.stop_reason and reached_limit:
                st.stop_reason = "limit"

            self.emit_round_report(st.current_times, reached_limit=reached_limit)
            if st.stop_reason:
                break

    def emit_round_report(self, round_index: int, *, reached_limit: bool) -> None:
        if self.quiet:
            return
        self.out.separator()
        self.out.compile_report(
            CompileReport(
                round_index=round_index,
                next_extra_compilations=self.state.latex_compilation_times,
                total_compilations=self.state.total_compilations,
                dims=self.state.dims,
                compiled_program=standardize_name(self.plan.engine),
                reached_limit=reached_limit,
                stop_reason=self.state.stop_reason,
                max_extra=self.max_extra,
            )
        )

    def finalize(self) -> BuildOutcome:
        st = self.state
        run_xdv_if_needed(
            self.plan.engine,
            self.plan.native,
            self.compile_model,
            st.runtime,
            quiet=self.quiet,
            output=self.out,
        )
        self.detector.invalidate_cache()

        if not st.stop_reason:
            if st.tools_pending:
                st.stop_reason = "tool-pending"
            elif st.latex_compilation_times > 0:
                st.stop_reason = "limit"
            else:
                st.stop_reason = "stable"
        elif st.stop_reason == "stable" and st.tools_pending:
            st.stop_reason = "tool-pending"

        if not self.compile_model.verify_pdf_exists() and not self.quiet:
            self.out.message(_("未检测到编译输出的 PDF，请检查日志"), "warning")

        if not self.quiet:
            self.out.message(_("完成所有编译"), "success")

        residual_notes = self.detector.residual_warnings()
        if residual_notes and not self.quiet:
            for note in residual_notes:
                self.out.message(_("未能消除：%(args)s") % {"args": note}, "additional")

        persist_build_state(
            self.build_state,
            round_no=st.total_compilations,
            fingerprint=self.detector.state_fingerprint(),
            dims=st.dims,
            signals=st.signals,
            stop_reason=st.stop_reason,
            project_name=self.plan.project_name,
            build_key=build_key(self.fingerprint_options),
            shell_escape=bool(self.fingerprint_options["shell_escape"]),
        )
        return BuildOutcome(
            runtime=st.runtime,
            stop_reason=st.stop_reason,
            rounds=st.total_compilations,
        )

    def run(self) -> BuildOutcome:
        self.prepare_first_round()
        self.run_extra_rounds()
        return self.finalize()


def persist_build_state(
    build_state: BuildState,
    *,
    round_no: int,
    fingerprint: str,
    dims: dict[str, int],
    signals: dict[str, list[str]],
    stop_reason: str,
    project_name: str,
    build_key: str = "",
    shell_escape: bool | None = None,
) -> None:
    """把本轮结束时的状态写进共享状态文件（失败绝不阻断编译结果）。"""
    converged = stop_reason in {"stable", "converged", "fixed_point", "log_stalled"}
    with contextlib.suppress(Exception):  # 状态文件问题不影响编译成功
        build_state.save_round(
            round_no=round_no,
            fingerprint=fingerprint,
            dims=dims,
            signals=signals,
            stop_reason=stop_reason,
            converged=converged,
            sources=build_state.source_snapshot(
                iter_source_files(
                    project_name,
                    str(build_state.auxdir),
                    fls_name=build_state.project_name,
                )
            ),
            build_key=build_key,
            shell_escape=shell_escape,
            diagnostics=build_state.log_record(),
        )


def build_options(plan: BuildPlan, compile_model, max_extra: int) -> dict:
    """收集参与构建指纹的参数；改这里必须同步 ``tests/unit/test_build_key.py``。"""
    return {
        "engine": plan.engine,
        "interaction": effective_interaction(plan.interaction),
        "shell_escape": bool(plan.shell_escape),
        "synctex": bool(compile_model.synctex),
        "draft": bool(plan.draft),
        "native": bool(plan.native),
        "outdir": str(plan.outdir),
        "auxdir": str(plan.auxdir),
        "jobname": compile_model.jobname,
        "extra_args": list(compile_model.extra_args),
        "max_extra": int(max_extra),
        "version": __version__,
    }


def build_key(options: dict) -> str:
    """构建参数指纹：任何一项变化都必须让"源未变可跳过"失效。"""
    payload = json.dumps(options, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
