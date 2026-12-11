"""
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
Date         : 2024-08-06 22:17:51 +0800
LastEditTime : 2025-04-30 17:49:55 +0800
Github       : https://github.com/YanMing-lxb/
FilePath     : /PyTeXMK/src/pytexmk/core/engine.py
Description  : 主编译流程编排 + while 收敛调度
 -----------------------------------------------------------------------
模块职责边界（五层架构 core 层）：
    1. ``run(plan)`` 的收敛循环驱动、max_extra 安全上限、草稿模式开关与自愈。
    2. 子步骤时间统计：latex_1 / detect_aux / bib_bibtex_1 … 键名逐字保持。
    3. XeLaTeX 非 native 的 dvipdfmx 后置调度；最终「完成所有编译」Banner。
  调用依赖关系拓扑：
    cli.cli_compile 组装 ``BuildPlan`` 后调用 ``run(plan)``；
    core.runner.CompileLaTeX 执行真实子进程，core.detector 负责六维检测。
  下游依赖：
    core.plan / core.runner / core.detector / core.deps / core.state / base.*
"""

import contextlib
import hashlib
import json
from dataclasses import dataclass, replace

from pytexmk.base.i18n import set_language
from pytexmk.base.output import NULL_OUTPUT, CompileReport, OutputPort
from pytexmk.base.timing import ordinal, time_count
from pytexmk.base.version import __version__
from pytexmk.core.project import MainFileOperation, standardize_name
from pytexmk.core.state import BuildState

from .deps import iter_source_files, iter_tex_sources
from .plan import BuildPlan
from .runner import (
    CompileLaTeX,
    detect_shell_escape,
    effective_interaction,
    normalize_shell_escape_flag,
)

_ = set_language("compile_engine")
MFO = MainFileOperation()  # 实例化 MainFileOperation 类

# 变更类维度：只有这些维度非零，才代表"再编译一次可能改变结果"。
# log 维度只是警告信号，它本身无法被继续编译消除，因此不参与推进判断。
ACTIONABLE_DIMS = ("bib", "idx", "toc", "aux", "out")


def _accumulate_tool_time(
    runtime_dict: dict[str, float],
    prefix: str,
    tool: str,
    seconds: float,
    round_no: int,
) -> None:
    """累加同类工具的总时长，并按轮次留一条明细键供调用次数统计。

    旧实现用同一个键反复赋值：第二遍 ``bibtex`` 直接覆盖第一遍，表里只
    剩一轮耗时，差额被总时长减法的残差算进 “Python 时长”。现在合计键
    保留（兼容 ``--json``），``bib_bibtex_1`` / ``bib_bibtex_2`` 明细键
    给出真实调用次数。
    """
    total_key = f"{prefix}_{tool}"
    runtime_dict[total_key] = round(runtime_dict.get(total_key, 0.0) + seconds, 4)
    runtime_dict[f"{total_key}_{round_no}"] = seconds


# 额外编译次数的安全上限（总编译次数 = 1 + 该值）。
# 正常情况下不动点检测会在 3~4 轮内收敛，上限仅用于防御"每轮都产生新指纹"的
# 病态项目（例如某宏包把时间戳写进 .aux），把最坏情况限制在 9 次以内。
#: 额外编译轮次的安全上限默认值。每轮编译都通过 ``RUN(max_extra=...)``
#: 解析成局部值传进编译主体：0.5 把它当模块级全局并在 RUN 里改写，``-ap`` 多
#: 子项目 / ``--watch`` 多轮之间会互相串味，且不是线程安全的。
DEFAULT_MAX_EXTRA_COMPILATIONS = 8



def _ordinal(n: int) -> str:
    """1 → "1st"、2 → "2nd"、11 → "11th"；实现见 ``timing.ordinal``。"""
    return ordinal(n)


def _has_actionable_work(dims: dict[str, int]) -> bool:
    """是否还存在"继续编译可能改变结果"的维度。"""
    return any(dims.get(key, -1) > 0 for key in ACTIONABLE_DIMS)


def _extra_round_allowed(
    stop_reason: str,
    next_extra: int,
    tools_pending: bool,
    current_times: int,
    max_extra: int,
) -> bool:
    """收敛循环是否还允许再编一轮。

    除了变更维度仍非零，外部工具刚写出、尚未被本轮 TeX 读入的产物
    （``.bbl``/``.ind``/``.glstex`` 等）也必须补一轮，否则产物进不了 PDF。
    这与 ``_first_round_stop_reason`` 把 ``tools_pending`` 视为不可停保持一致；
    纯 bib2gls 工程没有文献引擎维度，续编只能由这个待消费标记兜底。
    """
    if stop_reason:
        return False
    if (current_times - 1) >= max_extra:
        return False
    return next_extra > 0 or tools_pending


def _first_round_stop_reason(dims: dict[str, int], tools_pending: bool) -> str:
    """首轮能否直接判定 ``stable``。

    变更类维度全部归零只说明前一次留下的辅助文件已到不动点；若外部工具刚写出
    尚未被 TeX 消费的 ``.bbl/.ind``，必须再编一轮，不能提前收工。
    """
    if _has_actionable_work(dims) or tools_pending:
        return ""
    return "stable"


def _convergence_stop_reason(
    dims: dict[str, int],
    seen_fingerprints: list[str],
    current_fingerprint: str,
    signals: dict[str, list[str]] | None = None,
) -> str:
    """判断是否应当停止 while 收敛，返回停止原因（空串表示继续编译）。

    判定优先级（自上而下，命中即停）：

    1. ``fixed_point`` / ``cycle`` —— 本轮产物指纹已在历史中出现过。
       指纹相同意味着"再跑一次 LaTeX 会得到完全一样的结果"，继续编译纯属空转。
    2. ``stable`` —— 所有变更类维度归零（bib/idx/toc/aux/out 全为 0），
       即辅助文件已经不动了，说明上一轮写出的内容已被完整读回并固化。
    3. ``log_stalled`` —— 仍有变更类维度非零，但日志里只剩**永久性**信号
       （未定义引用 / 重复标签），且没有 `Label(s) may have changed` 这类
       跨轮引用警告。这些维度是被永久信号"连累"的：再编一轮也只会得到同样的
       警告，属于无效等待，直接停。

    第 3 条就是省掉"确认轮"的核心：当辅助文件还在动、但日志已明确告诉我们
    "剩下的问题改源码才能解决"时，不必真的再编一轮去验证。

    反过来，只要日志里存在 ``transient`` 信号（`Label(s) may have changed`、
    `Rerun to get cross-references right` 等），就必须再编一轮让 LaTeX 自己
    确认引用已收敛 —— 这类信号正是 LaTeX 内核给出的权威判断，可信度高于任何
    文件摘要比对。
    """
    if current_fingerprint in seen_fingerprints:
        previous = seen_fingerprints[-1] if seen_fingerprints else None
        return "fixed_point" if current_fingerprint == previous else "cycle"

    if not _has_actionable_work(dims):
        return "stable"

    if dims.get("log", -1) > 0 and signals is not None:
        transient = signals.get("transient") or []
        permanent = signals.get("permanent") or []
        # 只剩永久信号时，非零维度只是被它们拖着的"伪需求"
        if permanent and not transient:
            return "log_stalled"

    return ""


# --------------------------------------------------------------------------------
# 整体进行编译
# --------------------------------------------------------------------------------
def _run_xdv_if_needed(
    compiled_program,
    native,
    compile_model,
    runtime_dict,
    *,
    quiet=False,
    output: OutputPort | None = None,
) -> None:
    """XeLaTeX 传统两段式：**非 native** 时才需要 dvipdfmx 把 `.xdv` 转 PDF。

    判断集中在这一处：漏过 `not native` 时，native 构建（xelatex 直接输出 PDF、
    根本没有 `.xdv`）仍会调用 `dvipdfmx Auxiliary\\xxx.xdv`，得到“编译成功却以
    退出码 5 结束”。``quiet`` 下抑制阶段横幅。
    """
    if compiled_program != "XeLaTeX" or native:
        return
    if not quiet:
        (output or NULL_OUTPUT).message(_("DVIPDFMX 编译"), "running")
    runtime_dict["dvipdfmx"] = time_count(compile_model.compile_xdv).seconds


@dataclass(frozen=True, slots=True)
class BuildOutcome:
    """一次主编译的事实结果：计时累加器 + 停止原因 + 实际轮次。

    ``runtime`` 与旧 ``RUN`` 返回的 dict 逐键一致（``latex_1`` / ``detect_aux``
    / ``bib_bibtex_1`` …），调用方直接 ``update`` 进自己的统计表即可。
    """

    runtime: dict[str, float]
    stop_reason: str
    rounds: int


def run(
    plan: BuildPlan,
    *,
    round_callback=None,
    output: OutputPort | None = None,
    failure_reporter=None,
) -> BuildOutcome:
    """主编译唯一入口：草稿模式、多轮 LaTeX/Bib/Index 编译、统计时长。

    全部输入来自 ``plan``；返回 ``BuildOutcome`` 只做事实汇报，不参与判定。
    ``shell_escape="auto"`` 在这里一次性解析成 bool 并写回计划，后续
    （编译、构建指纹）读到的都是同一个生效值，不会出现“探测一次、落盘另一个”。
    """
    out = output or NULL_OUTPUT
    max_extra = DEFAULT_MAX_EXTRA_COMPILATIONS if plan.max_extra is None else int(plan.max_extra)

    if str(plan.shell_escape).lower() == "auto":
        shell_escape = detect_shell_escape(iter_tex_sources(plan.project_name))
    else:
        shell_escape = normalize_shell_escape_flag(plan.shell_escape)
    plan = replace(plan, shell_escape=shell_escape)

    # draft=True：加 draft 并写跨进程标记；draft=False：消费上次崩溃留下的
    # 标记（没有标记就不碰作者的 documentclass）。
    MFO.draft_model(plan.project_name, enabled=plan.draft, auxdir=plan.auxdir)

    # 编译前的准备工作
    paths = plan.derive()
    compile_model = CompileLaTeX(
        plan.project_name,
        plan.engine,
        list(plan.out_files),
        list(plan.aux_files),
        plan.outdir,
        plan.auxdir,
        non_quiet=plan.non_quiet,
        shell_escape=plan.shell_escape,
        synctex=plan.synctex,
        native=plan.native,
        extra_args=list(plan.extra_args),
        interaction=plan.interaction,
        jobname=paths.jobname,
        index_options=plan.index,
        output=out,
        failure_reporter=failure_reporter,
    )
    detector = compile_model.detector

    try:
        return _run_impl(
            plan,
            compile_model,
            detector,
            max_extra=max_extra,
            round_callback=round_callback,
            output=out,
        )
    finally:
        # C3：草稿模式必须自愈。无论是正常结束、编译失败调用 exit_pytexmk，
        # 还是 Ctrl+C，源文件都要恢复原样，绝不能把 draft 选项留在用户仓库里。
        MFO.restore_draft()


def _run_pythontex_if_present(
    compile_model,
    runtime_dict,
    compiled_program,
    *,
    quiet=False,
    output: OutputPort | None = None,
) -> bool:
    """若首轮 LaTeX 生成了 ``.pytxcode``，先跑 pythontex，再补一轮 LaTeX。

    pythontex 是「LaTeX → pythontex → LaTeX」的三段式流程；不补最后一轮
    LaTeX，用户只会看到代码块未展开的 PDF。这里不新增收敛维度，补跑后
    仍交给正常检测循环判断是否还需要更多轮。``quiet`` 下抑制阶段横幅。
    """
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


def _run_impl(
    plan: BuildPlan,
    compile_model,
    detector,
    *,
    max_extra,
    round_callback=None,
    output: OutputPort | None = None,
):
    """``run`` 的实际主体（拆出来才能用 try/finally 包住草稿模式自愈）。

    ``plan.quiet`` 用于批量子项目：抑制阶段横幅、每轮检测报告与收尾横幅，
    不影响编译行为、计时落盘与退出码。
    """
    out = output or NULL_OUTPUT
    runtime_dict: dict[str, float] = {}
    quiet = plan.quiet
    fingerprint_options = build_options(plan, compile_model, max_extra)

    runtime_read, return_read, _err = time_count(
        detector.prepare_LaTeX_output_files,
    )  # 读取 LaTeX 文件
    # time_count 返回 Timed(seconds, value, error)，这里只关心耗时与返回值
    cite_counter, toc_file, index_aux_content_dict_old = return_read  # 获取 read_LaTeX_files 函数得到的参数
    runtime_dict["detect_aux"] = runtime_read

    aux_content_old, out_content_old = detector.prepare_aux_out_snapshots()

    # 构建基线：上次编译落盘在共享状态文件里的产物摘要与收敛标记。
    # 它在进程重启后依然有效，因此冷启动时不必靠"多编一轮"重新观察。
    build_state = BuildState(plan.auxdir, compile_model.jobname)

    # 首次编译 LaTeX 文档
    if not quiet:
        out.message(_("1 次 %(args)s 编译") % {"args": plan.engine}, "running")
    runtime_Latex = time_count(
        compile_model.compile_tex,
    ).seconds
    runtime_dict["latex_1"] = runtime_Latex
    if round_callback is not None:
        round_callback(1, runtime_Latex)
    # 子进程刚重写了 .aux/.log/.toc…：本轮开始前缓存的派生结果全部作废
    detector.invalidate_cache()

    # PythonTeX 的中间代码只会在首轮 LaTeX 后出现；先处理并补一轮 LaTeX，
    # 再进入常规六维检测，避免用户拿到代码块未展开的 PDF。
    _run_pythontex_if_present(
        compile_model, runtime_dict, plan.engine, quiet=quiet, output=out
    )
    detector.invalidate_cache()

    # 首次编译后：run_full_detection 聚合 6 维检测 + 返回子步骤 schedule 所需值
    runtime_detect, return_detect, _err = time_count(
        detector.run_full_detection,
        cite_counter_old=cite_counter,
        toc_file_old=toc_file,
        index_aux_content_old=index_aux_content_dict_old,
        aux_content_old=aux_content_old,
        out_content_old=out_content_old,
    )
    detection = return_detect
    dims = detection.dims
    latex_compilation_times = detection.latex_compilation_times
    runtime_dict["detect_state"] = runtime_detect

    # 记录已经跑过的文献/索引任务，避免同一状态下重复调用外部工具
    bib_signature_done: str | None = None
    bib2gls_done = False
    index_signature_done: str | None = None
    #: 当前 LaTeX 轮次（1 = 首轮）；closure 在首轮工具调用前就要读到它。
    current_times = 1
    total_compilations = 1
    #: 外部工具（bibtex/biber/bib2gls/makeindex）是否在最近一轮 TeX 之后写出了
    #: 尚未被 TeX 消费的新产物。此时不能把构建标成“稳定”——否则下一轮会跳过
    #: 编译，PDF 里永远是旧参考文献/旧索引。
    tools_pending = False

    def _record_tool_time(prefix: str, tool: str, seconds: float) -> None:
        _accumulate_tool_time(runtime_dict, prefix, tool, seconds, current_times)

    def _run_bib_if_needed(det) -> None:
        """按需执行 bibtex/biber（以及 glossaries-extra 的 bib2gls）。

        同一 ``.aux`` 状态只跑一次外部工具。bib2gls 分支的开关必须从
        ``detector.bib2gls_mode`` 读：``det`` 是 ``DetectionResult``，它只带
        dims/次数/bib_engine 等聚合结果，从来没有 ``bib2gls_mode`` 字段，
        早期用 ``getattr(det, "bib2gls_mode", False)`` 求值恒为 False，
        导致 bib2gls 项目既不跑索引工具、也不跑 bib2gls，术语表静默为空。

        另外 bib2gls 与文献引擎解耦：只用 ``\\gls`` 而不 ``\\cite`` 的文档
        ``bib_engine`` 可能为空，但术语表仍然要由 bib2gls 生成。
        """
        nonlocal bib_signature_done, bib2gls_done, tools_pending
        needs_bib = bool(det.bib_engine) and det.latex_compilation_times_bib != 0
        needs_bib2gls = bool(getattr(detector, "bib2gls_mode", False)) and not bib2gls_done
        if not needs_bib and not needs_bib2gls:
            return
        signature = detector.aux_signature()
        if signature == bib_signature_done and not needs_bib2gls:
            return
        if needs_bib:
            if not quiet:
                out.message(_("%(args)s 编译文献") % {"args": det.bib_engine}, "running")
            runtime_bib = time_count(compile_model.compile_bib, det.bib_engine).seconds
            _record_tool_time("bib", det.bib_engine, runtime_bib)
            tools_pending = True
        if needs_bib2gls:
            if not quiet:
                out.message(_("bib2gls 编译术语表"), "running")
            runtime_b2g = time_count(compile_model.compile_bib2gls).seconds
            runtime_dict["bib2gls"] = round(runtime_dict.get("bib2gls", 0.0) + runtime_b2g, 4)
            bib2gls_done = True
            tools_pending = True
        bib_signature_done = signature
        # biber/bibtex/bib2gls 刚写出 .bbl/.glstex：缓存里任何“日志/产物”结论都过期了
        detector.invalidate_cache()

    def _run_index_if_needed(det) -> None:
        """按需执行 makeindex/xindy；同一索引输入状态只跑一次。"""
        nonlocal index_signature_done, tools_pending
        if not det.index_run_cmds:
            return
        signature = detector.index_signature()
        if signature == index_signature_done:
            return
        for cmd in det.index_run_cmds:
            if not quiet:
                out.message(_("%(args)s 编译") % {"args": cmd[0]}, "running")
            runtime_index = time_count(compile_model.compile_index, cmd).seconds
            _record_tool_time("index", cmd[0], runtime_index)
            tools_pending = True
        index_signature_done = signature
        # makeindex/xindy/makeglossaries 刚写出 .ind/.gls/.nls
        detector.invalidate_cache()

    # 编译参考文献 / 索引（首轮）
    _run_bib_if_needed(detection)
    _run_index_if_needed(detection)

    seen_fingerprints: list[str] = [detector.state_fingerprint()]
    stop_reason = ""
    signals: dict[str, list[str]] = detector.classify_signals()

    # 首轮就可能已收敛：若首轮后所有变更维度归零，说明前一次编译留下的辅助
    # 文件已经把结果带到了不动点，无需再编。但如果外部工具刚写出尚未消费的
    # .bbl/.ind，就不能算稳定——必须再跑一轮 LaTeX 把它读进来。
    stop_reason = _first_round_stop_reason(dims, tools_pending)

    if not quiet:
        out.separator()
        out.compile_report(
            CompileReport(
                round_index=1,
                next_extra_compilations=latex_compilation_times,
                total_compilations=1,
                dims=dims,
                compiled_program=standardize_name(plan.engine),
                reached_limit=False,
                stop_reason=stop_reason,
                max_extra=max_extra,
            )
        )

    # 进行额外的 LaTeX 编译（迭代收敛直到状态不再变化，或达到安全上限）
    while _extra_round_allowed(stop_reason, latex_compilation_times, tools_pending, current_times, max_extra):
        current_times += 1
        total_compilations += 1

        # 本轮编译前：更新基线并保存快照（与首轮同样计时，避免“有时计、有时不计”）
        runtime_prep, return_prep, _err = time_count(detector.prepare_LaTeX_output_files)
        cite_counter, toc_file, index_aux_content_dict_old = return_prep
        runtime_dict["detect_aux"] = round(runtime_dict.get("detect_aux", 0.0) + runtime_prep, 4)
        runtime_snap, snapshots, _err = time_count(detector.prepare_aux_out_snapshots)
        aux_content_old, out_content_old = snapshots
        runtime_dict["detect_aux"] = round(runtime_dict.get("detect_aux", 0.0) + runtime_snap, 4)

        # 执行本轮 LaTeX 编译
        if not quiet:
            out.message(
                _("%(args1)s 次 %(args2)s 编译") % {"args1": str(current_times), "args2": plan.engine},
                "running",
            )
        tools_pending = False  # 本轮 TeX 会消费掉上一轮工具写出的产物
        runtime_Latex = time_count(
            compile_model.compile_tex,
        ).seconds
        runtime_dict[f"latex_{current_times}"] = runtime_Latex
        if round_callback is not None:
            round_callback(current_times, runtime_Latex)
        detector.invalidate_cache()

        runtime_detect, return_detect, _err = time_count(
            detector.run_full_detection,
            cite_counter_old=cite_counter,
            toc_file_old=toc_file,
            index_aux_content_old=index_aux_content_dict_old,
            aux_content_old=aux_content_old,
            out_content_old=out_content_old,
        )
        detection = return_detect
        runtime_dict["detect_state"] = round(runtime_dict.get("detect_state", 0.0) + runtime_detect, 4)
        dims = detection.dims
        latex_compilation_times = detection.latex_compilation_times

        # 本轮若仍需要文献/索引处理，就地补跑（历史实现只在循环外跑一次，
        # 导致 idx/bib 维度永远非零、循环空转到上限）
        _run_bib_if_needed(detection)
        _run_index_if_needed(detection)

        current_fingerprint = detector.state_fingerprint()
        signals = detector.classify_signals()
        stop_reason = _convergence_stop_reason(dims, seen_fingerprints, current_fingerprint, signals)
        seen_fingerprints.append(current_fingerprint)

        reached_limit = (current_times - 1) >= max_extra and latex_compilation_times > 0
        if stop_reason and tools_pending:
            # 外部工具刚写出新 .bbl/.ind：即使辅助文件指纹已稳定，也还要一轮
            # LaTeX 才能把它们读进 PDF。预算耗尽时单独记为 tool-pending。
            stop_reason = "tool-pending" if reached_limit else ""
        if not stop_reason and reached_limit:
            stop_reason = "limit"

        if not quiet:
            out.separator()
            out.compile_report(
                CompileReport(
                    round_index=current_times,
                    next_extra_compilations=latex_compilation_times,
                    total_compilations=total_compilations,
                    dims=dims,
                    compiled_program=standardize_name(plan.engine),
                    reached_limit=reached_limit,
                    stop_reason=stop_reason,
                    max_extra=max_extra,
                )
            )
        if stop_reason:
            break

    # 编译完成, 开始判断编译 XDV 文件
    _run_xdv_if_needed(
        plan.engine, plan.native, compile_model, runtime_dict, quiet=quiet, output=out
    )
    detector.invalidate_cache()

    # 停止原因的最终归一化：空串绝不能落到“stable”。
    # - `tool-pending`：外部工具产物尚未被 TeX 消费（预算耗尽时）；
    # - `limit`：LaTeX 仍要求再跑，但额外轮次预算用完；
    # - `stable`：确实没有变更类工作。
    if not stop_reason:
        if tools_pending:
            stop_reason = "tool-pending"
        elif latex_compilation_times > 0:
            stop_reason = "limit"
        else:
            stop_reason = "stable"
    elif stop_reason == "stable" and tools_pending:
        stop_reason = "tool-pending"

    if not compile_model.verify_pdf_exists():
        if not quiet:
            out.message(_("未检测到编译输出的 PDF，请检查日志"), "warning")

    # 显示编译过程中关键信息
    if not quiet:
        out.message(_("完成所有编译"), "success")

    # 收尾提示：把"再编译也消不掉"的警告明确告诉用户，避免用户以为是编译流程的问题
    residual_notes = detector.residual_warnings()
    if residual_notes and not quiet:
        for note in residual_notes:
            out.message(_("未能消除：%(args)s") % {"args": note}, "additional")

    # 落盘构建基线：产物摘要 + 收敛标记 + 源快照 + 构建参数指纹。
    # 有了它，下次运行时"源文件是否变过"无需再编一轮就能判断。
    _persist_build_state(
        build_state,
        round_no=total_compilations,
        fingerprint=detector.state_fingerprint(),
        dims=dims,
        signals=signals,
        stop_reason=stop_reason,
        project_name=plan.project_name,
        build_key=build_key(fingerprint_options),
        shell_escape=bool(fingerprint_options["shell_escape"]),
    )

    return BuildOutcome(
        runtime=runtime_dict,
        stop_reason=stop_reason,
        rounds=total_compilations,
    )


def _persist_build_state(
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
    """把本轮结束时的状态写进共享状态文件（失败绝不阻断编译结果）。

    注意：**只有收敛的构建才标记 ``converged``**。若停在 ``limit``（安全上限
    用尽）或 ``tool-pending``（外部工具产物尚未被 TeX 消费），结果可能并未稳定，
    此时绝不能写入收敛标记，否则下一次运行会误判"源未变可跳过"。
    """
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
            # 记录日志摘要：缓存命中时必须能证明“复用到的诊断”就是这一轮的日志，
            # 而不是被删除/替换过的旧文件。
            diagnostics=build_state.log_record(),
        )


def build_options(plan: BuildPlan, compile_model, max_extra: int) -> dict:
    """收集参与构建指纹的参数；改这里必须同步 ``tests/unit/test_build_key.py``。

    全部取自 ``plan`` 与已解析好的 ``compile_model``：``shell_escape`` 是
    ``run`` 里归一化后的 bool（auto 已探测完毕），不会把字符串 "auto" 当 True。
    """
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
        # 轮次预算也是构建参数：0 与 8 得到的收敛程度完全不同，不能共用同一份
        # 复用基线（旧实现漏了它，改预算后仍会跳过编译）。
        "max_extra": int(max_extra),
        "version": __version__,
    }


def build_key(options: dict) -> str:
    """构建参数指纹：任何一项变化都必须让"源未变可跳过"失效。"""
    payload = json.dumps(options, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


