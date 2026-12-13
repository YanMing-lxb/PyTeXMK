"""检测器：日志事实、信号与整体状态指纹。"""

import hashlib
import re
from pathlib import Path

from pytexmk.base.i18n import set_language

from ..shared.signals import (
    BIBER_PATTERN,
    BIBTEX_PATTERN,
    PERMANENT_PATTERN_TOKENS,
    RERUN_LOG_PATTERNS,
    RERUN_MULTIPLY_DEFINED_LABELS,
    RERUN_UNDEFINED_CITATION,
    UNDEFINED_REF_PATTERN,
    UNDEFINED_REFERENCE_ONLY,
    DetectionResult,
    LogFacts,
    extract_loaded_packages,
    stable_digest,
)
from ..tools.indextools import INDEX_REGISTRY

_ = set_language("detection")


class DetectorLogMixin:
    def _read_log_content(self, log_path=None) -> str:
        """读取 .log 内容；文件缺失或读取异常时返回空串。"""
        if log_path is None:
            return self._read_aux_like(".log")
        try:
            return self._cached_text(Path(log_path))
        except OSError, UnicodeDecodeError:
            return ""

    def log_facts(self, log_path=None) -> LogFacts:
        """一次算出日志的签名、permanent/transient 分类与残留提示。

        缺省路径（当前 ``<jobname>.log``）按轮次缓存；显式传入 ``log_path`` 时
        直接即时计算，不污染当前轮次的缓存（供测试/诊断单次分析使用）。
        """
        if log_path is not None:
            return self._analyze_log(self._read_log_content(log_path))
        if self._log_facts is None:
            self._log_facts = self._analyze_log(self._read_log_content())
        return self._log_facts

    def _analyze_log(self, log_content: str) -> LogFacts:
        """对一份日志文本做唯一一次扫描，返回全部事实（顺序与旧实现一致）。"""
        if not log_content:
            return LogFacts((), (), (), ())

        loaded_pkgs = extract_loaded_packages(log_content)

        matched: set[str] = set()
        for idx, (pkg_name, pattern) in enumerate(RERUN_LOG_PATTERNS):
            if pkg_name is not None and pkg_name not in loaded_pkgs:
                continue
            if pattern.search(log_content):
                matched.add(f"pat{idx}")
        for match in UNDEFINED_REF_PATTERN.finditer(log_content):
            matched.add(f"undef:{match.group(1)}")
        signature = tuple(sorted(matched))

        permanent: list[str] = []
        transient: list[str] = []
        for token in signature:
            if token.startswith("undef:") or token in PERMANENT_PATTERN_TOKENS:
                permanent.append(token)
            else:
                transient.append(token)

        return LogFacts(
            signature=signature,
            permanent=tuple(sorted(permanent)),
            transient=tuple(sorted(transient)),
            residual=tuple(self._residual_messages(log_content)),
        )

    @staticmethod
    def _residual_messages(log_content: str) -> list[str]:
        """“再编译也消不掉”的提示文案；只读同一份日志文本。"""
        messages: list[str] = []
        # 只数 Reference 键：Citation 键的提示由下一行的“未定义文献引用”单独给出，
        # 用合并正则会把文献条数算进交叉引用计数。
        undefined_refs = sorted({m.group(1) for m in UNDEFINED_REFERENCE_ONLY.finditer(log_content)})
        if undefined_refs:
            preview = ", ".join(undefined_refs[:5])
            if len(undefined_refs) > 5:
                preview += ", ..."
            messages.append(
                _("未定义的交叉引用 %(count)s 个: %(keys)s") % {"count": str(len(undefined_refs)), "keys": preview}
            )
        if RERUN_UNDEFINED_CITATION.search(log_content):
            messages.append(_("存在未定义的文献引用（.bib 中缺少对应条目）"))
        if RERUN_MULTIPLY_DEFINED_LABELS.search(log_content):
            messages.append(_("存在重复定义的标签"))
        return messages

    def log_rerun_signature(self, log_path=None) -> tuple[str, ...]:
        """返回本轮 .log 命中的重编译警告签名（去重排序的元组）。

        签名供 compile_engine 跨轮差分：签名相同表示警告集合未发生变化，
        签名不同表示出现了新的 / 消失的警告。仅记录“命中了哪类警告”不足以
        识别实质变化，因此额外纳入具体的未定义引用 / 引用键。

        仅检查两类模式：
          1. 通用模式（包名=None）—— LaTeX 核心引擎产生，任何项目都可能出现
          2. 包专属模式（包名=str）—— 先确认 log 中出现过该包名再匹配正则，
             避免对未加载包做无用扫描
        .log 文件不存在时返回空元组（视作 log 维度未启用，调用方应标 -1）。
        """
        return self.log_facts(log_path).signature

    def classify_signals(self, log_path=None) -> dict[str, list[str]]:
        """把日志信号分成 ``permanent``（再编译也消不掉）与 ``transient``（有望消除）。

        区分依据是"这条警告是否只取决于源文件本身"：

        * ``permanent`` —— 未定义引用 / 未定义文献引用 / 重复标签 / ``Citation
          ... undefined``。只要源文件不改写，LaTeX 每轮都会原样警告，重编译
          纯粹空转。这类信号**不得**参与"还需再编译几次"的决策。
        * ``transient`` —— 跨轮次引用类警告（``Label(s) may have changed``、
          ``Rerun to get cross-references right``、上一次运行留下的未解析引用
          等）。它们会随 .aux 轮次推进而消失，是"还该不该再编一轮"的正当依据。

        这个分类是省掉"确认轮"的关键：只有当所有变更维度归零、且剩下的是
        permanent 信号时，才能断定"再编译无意义"，而不必真编一轮去看。
        """
        facts = self.log_facts(log_path)
        if not facts.signature:
            return {"permanent": [], "transient": []}
        return {"permanent": list(facts.permanent), "transient": list(facts.transient)}

    def residual_warnings(self) -> list[str]:
        """返回当前 .log 中"再编译也无法消除"的警告摘要，供最终报告展示。

        未定义引用 / 未定义文献这类警告只要源文件不改就永远存在，
        它们不是编译流程的问题，但用户需要知道成品 PDF 里可能有 [?]。
        """
        return list(self.log_facts().residual)

    def aux_signature(self) -> str:
        """当前 .aux 内容摘要，用于避免同一状态下重复调用 bibtex/biber。

        bibtex/biber 的输入就是 .aux（biber 还看 .bcf），只要 .aux 没变，
        再跑一次得到的 .bbl 完全相同，因此可以直接跳过。
        """
        digest = hashlib.sha256()
        for suffix in (".aux", ".bcf"):
            for candidate in self._candidate_paths(suffix):
                if candidate.is_file():
                    digest.update(suffix.encode("utf-8"))
                    digest.update(stable_digest(self._cached_text(candidate)))
                    break
        return digest.hexdigest()

    def _update_index_digest(self, digest) -> None:
        """把各索引系统的输入文件内容喂进 digest（两处指纹共用同一口径）。"""
        for name, content in sorted(self._index_aux_content_get().items()):
            digest.update(name.encode("utf-8"))
            digest.update(stable_digest(content))

    def index_signature(self) -> str:
        """当前索引输入文件的内容摘要，用于避免重复执行 makeindex/xindy。"""
        digest = hashlib.sha256()
        self._update_index_digest(digest)
        return digest.hexdigest()

    def state_fingerprint(self) -> str:
        """计算"本轮可推进状态"指纹，用于判断再编译一次是否可能改变任何东西。

        只纳入真正会驱动重编译的产物：.aux/.out/.toc 的归一化内容、
        各索引系统的输入文件、.log 警告签名、.bbl 的内容摘要。
        两轮指纹相同 ⇒ 再跑一次 LaTeX 也不会产生任何差异，循环应当收敛。

        与逐维 dims 判断相比，指纹是"整体是否原地踏步"的最终裁判：
        即使某个维度因为特殊宏包 churn 一直非零，只要所有产物都不再变化，
        继续编译也只是浪费时间。
        """
        digest = hashlib.sha256()
        for suffix in (".aux", ".out", ".toc"):
            digest.update(suffix.encode("utf-8"))
            digest.update(stable_digest(self._normalized(suffix)))
        self._update_index_digest(digest)
        for item in self.log_rerun_signature():
            digest.update(item.encode("utf-8"))
        bbl_path = self._bib_output_path()
        if bbl_path is not None:
            # 只看文件大小会把“内容变了但字节数相同”的 .bbl 判成未变，导致
            # 提前收敛。用内容摘要，与 .aux/.toc 等产物同一口径。
            digest.update(b"bbl:")
            try:
                digest.update(stable_digest(self._cached_text(bbl_path)))
            except (OSError, UnicodeError):
                digest.update(b"bbl:?")
        return digest.hexdigest()

    def run_full_detection(
        self, *, cite_counter_old, toc_file_old, index_aux_content_old, aux_content_old, out_content_old
    ):
        """六维状态检测聚合接口（FR-A5 Task 2.3）。一次性返回 (dims, next_extra, bib_engine, index_run_cmds, times_bib, log_signature)。

        返回：
            dims: dict[str, int]
                每个维度取值语义：
                  -1 = 未启用（项目未使用该功能模块，跳过检测报告）
                   0 = 启用且状态稳定
                  1+ = 启用且需要额外编译的次数
                键集合：bib / idx / toc / aux / out / log
            next_extra: int
                max(启用维度) 的仍需额外 LaTeX 编译次数，供 compile_engine while 收敛判断。
                仅计算 dim>=0 的维度，未启用维度不参与 max。
            bib_engine: str|None
                BibTeX/Biber 引擎名，供 compile_engine 内 schedule 决定是否调用 compile_bib。
            times_bib: int
                bib 维度需要的 LaTeX 额外次数（供调用方复用，dim 中已编码相同值）。
            index_run_cmds: list
                index 维度的实际执行命令列表，空列表表示无需执行索引编译。
            log_signature: tuple[str, ...]
                本轮 .log 命中的重编译警告签名（供 compile_engine 跨轮差分）。
        """
        bib_engine, times_bib, _name_target = self.bib_judgment(cite_counter_old)
        index_run_cmds = self.index_judgment(index_aux_content_old)
        times_toc = 1 if self.toc_changed_judgment(toc_file_old) else 0
        aux = 1 if self.aux_changed_judgment(aux_content_old) else 0
        out = 1 if self.out_changed_judgment(out_content_old) else 0
        log_signature = self.log_rerun_signature()
        log_rerun = bool(log_signature)

        # ── 按需检测：判断各维度是否被项目实际启用 ──────────────────────
        # 未启用的维度标记 -1，后续 dims 和 next_extra 都跳过它们。
        # 判断策略：
        #   bib   → .aux 存在 且 有 bibliography 引擎标记（biblatex/bibtex/thebibliography）
        #   idx   → 任一索引系统的 trigger 扩展名文件存在
        #   toc   → .toc 文件存在
        #   aux   → LaTeX 每次编译必生成 .aux，始终启用
        #   out   → .out 文件存在（hyperref 加载后才生成）
        #   log   → .log 文件存在
        aux_path = self._locate(".aux")
        aux_exists = aux_path.exists()

        main_aux = ""
        bib_enabled = False
        if aux_exists:
            main_aux = self._cached_text(aux_path)
            bib_enabled = bool(
                BIBER_PATTERN.search(main_aux) or BIBTEX_PATTERN.search(main_aux) or re.search(r"\\bibcite", main_aux)
            )

        idx_enabled = any(rule.trigger(self.jobname, main_aux, Path(self.auxdir)) for rule in INDEX_REGISTRY)

        toc_enabled = self._locate(".toc").exists()

        out_enabled = self._locate(".out").exists()

        log_enabled = self._locate(".log").exists()

        dims = {
            "bib": (times_bib if bib_enabled else -1),
            "idx": ((1 if len(index_run_cmds) > 0 else 0) if idx_enabled else -1),
            "toc": (times_toc if toc_enabled else -1),
            "aux": aux,  # 始终启用
            "out": (out if out_enabled else -1),
            "log": ((1 if log_rerun else 0) if log_enabled else -1),
        }
        # next_extra 只聚合启用维度的最大值，-1 不参与计算
        next_extra = max((v for v in dims.values() if v >= 0), default=0)
        return DetectionResult(
            dims=dims,
            latex_compilation_times=next_extra,
            bib_engine=bib_engine,
            index_run_cmds=index_run_cmds,
            latex_compilation_times_bib=times_bib,
            log_signature=log_signature,
        )
