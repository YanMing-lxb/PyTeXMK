"""检测器：BibTeX / Biber / Bib2gls 判断。"""

import re
from pathlib import Path

from pytexmk.base.i18n import set_language

from ..shared.signals import (
    BIB2GLS_AUX_PATTERN,
    BIB2GLS_BCF_PATTERN,
    BIBER_BIB_PATTERN,
    BIBER_PATTERN,
    BIBTEX_BIB_PATTERN,
    BIBTEX_PATTERN,
    BIBTEX_STYLE_PATTERN,
    BibEngine,
)

_ = set_language("detection")


class DetectorBibMixin:
    def _resolve_bib_files(self, raw: str, suffix: str = ".bib") -> list[Path]:
        """把 .aux/.bcf 里声明的文献数据名解析成真实存在的 .bib 文件。

        ``\\bibdata{References}`` 只给出不带扩展名的名字（还可能用逗号分隔多个），
        直接 ``Path("References").exists()`` 永远是 False，这正是历史上
        "文献检测一直要求重编译、编译次数冲到上限" 的根因。这里按
        ``<name>.bib`` → ``<name>`` 的顺序逐个探测。
        """
        resolved: list[Path] = []
        for name in str(raw).split(","):
            name = name.strip()
            if not name:
                continue
            for candidate in (Path(f"{name}{suffix}"), Path(name)):
                if candidate.is_file():
                    resolved.append(candidate)
                    break
        return resolved

    def _bib_output_path(self) -> Path | None:
        """返回当前已存在的 .bbl（先项目根目录，再 auxdir）。"""
        for candidate in self._candidate_paths(".bbl"):
            if candidate.is_file():
                return candidate
        return None

    def _bib_needs_refresh(self, styles: list[Path]) -> bool:
        """.bbl 缺失或早于本地文献输入、样式时重新生成。"""
        bbl_path = self._bib_output_path()
        if bbl_path is None:
            return True
        try:
            bbl_mtime = bbl_path.stat().st_mtime_ns
        except OSError:
            return True
        for bib_path in (*self.bib_files, *styles):
            try:
                if bib_path.stat().st_mtime_ns > bbl_mtime:
                    return True
            except OSError:
                continue
        return False

    def bib_judgment(self, old_cite_counter):
        """判断文献维度需要多少次额外编译。

        返回 ``(bib_engine, latex_compilation_times, target_name_bib)``。
        判断顺序（任何一步判定"已稳定"都会立刻归零，避免无休止重编译）：

            1. 没有文献引擎 → 交给 ``\\bibcite`` 计数比较
            2. 找不到任何 .bib 数据文件 → 归零并告警（bibtex 无法产出 .bbl，
               继续重跑只会把编译次数推到上限）
            3. 引用计数稳定 且 .bbl 存在 且 日志无 "No file *.bbl" /
               "Citation undefined" 且 .bbl 不比 .bib 旧 → 归零
            4. 其余情况 → 需要 2 次（跑一次 bibtex/biber + 重新编译）
        """
        self.bib2gls_mode = False  # bib2gls (glossaries-extra) 检测标记
        self.bib_files = []

        aux_content, bcf_content = self._read_bib_inputs()
        if aux_content is None:
            return None, 0, None

        bib_engine, target_name_bib = self._detect_bib_engine(aux_content, bcf_content)
        if bib_engine is None:
            if self.bib2gls_mode:
                # 纯 bib2gls：.glstex 由 bib2gls 生成，之后至少两轮 LaTeX 才能
                # 把术语表排进 PDF（一轮读入 .glstex、一轮收敛交叉引用/页码）
                self.logger.info(_("检测到 bib2gls 术语表（record 模式），将调用 bib2gls"))
                return None, 2, None
            return None, self._bibcite_compilations(aux_content, old_cite_counter), None

        self.bib_files = self._resolve_bib_files(self.bib_file)
        styles = []
        if bib_engine == BibEngine.BIBTEX:
            styles = self._resolve_bib_files(",".join(BIBTEX_STYLE_PATTERN.findall(aux_content)), ".bst")
        return bib_engine, self._bib_engine_compilations(bib_engine, old_cite_counter, styles), target_name_bib

    def _read_bib_inputs(self) -> tuple[str | None, str]:
        """读取 .aux 与（存在时的）.bcf 内容；.aux 缺失返回 ``(None, "")``。"""
        aux_file_path = self._locate(".aux")
        if not aux_file_path.exists():
            self.logger.warning(_("未找到辅助文件: ") + f"{self.jobname}.aux")
            return None, ""
        aux_content = self._cached_text(aux_file_path)
        bcf_file_path = self._locate(".bcf")
        bcf_content = self._cached_text(bcf_file_path) if bcf_file_path.exists() else ""
        return aux_content, bcf_content

    def _detect_bib_engine(self, aux_content: str, bcf_content: str):
        """从 .aux/.bcf 判定 biber/bibtex，并设置 bib2gls 标记与 bib_file。"""
        bib_engine = None
        target_name_bib = None

        # bib2gls（glossaries-extra 的 record 模式）检测**不能**嵌在 biber 分支里：
        # record 模式只在 .aux 里写 \glsxtr@record，不会写 \abx@aux@refcontext
        # （那是 biblatex/biber 的标记），因此"只做术语表、不做文献"的项目
        # 以前既匹配不到 biber 分支、也永远不会被识别成 bib2gls 项目，
        # 术语表既不交给 makeindex/xindy、也不交给 bib2gls，静默为空。
        if BIB2GLS_AUX_PATTERN.search(aux_content) or (bcf_content and BIB2GLS_BCF_PATTERN.search(bcf_content)):
            self.bib2gls_mode = True

        match_biber = BIBER_PATTERN.search(aux_content)
        match_bibtex = BIBTEX_PATTERN.search(aux_content)
        if match_biber:
            if bcf_content:
                datasources = [item.strip() for item in BIBER_BIB_PATTERN.findall(bcf_content) if item.strip()]
                if datasources:
                    self.bib_file = ",".join(datasources)
                    bib_engine = BibEngine.BIBER
        elif match_bibtex:
            match_bibtex_bib = BIBTEX_BIB_PATTERN.search(aux_content)
            if match_bibtex_bib:
                self.bib_file = match_bibtex_bib.group(1)
                bib_engine = BibEngine.BIBTEX

        if bib_engine is not None:
            target_name_bib = bib_engine
        return bib_engine, target_name_bib

    def _bibcite_compilations(self, aux_content: str, old_cite_counter) -> int:
        """thebibliography 环境：只按 ``\\bibcite`` 计数判断是否再编一次。"""
        if re.search(r"\\bibcite", aux_content):
            return 0 if old_cite_counter == self._generate_citation_counter() else 1
        return 0

    def _bib_engine_compilations(self, bib_engine, old_cite_counter, styles: list[Path]) -> int:
        """有 biber/bibtex 引擎时，按 .bbl 存在性、引用计数与日志决定 0/2 次。"""
        citations_stable = old_cite_counter == self._generate_citation_counter()
        log_content = self._read_log_content()
        bbl_missing = bool(re.search(rf"No file {re.escape(self.jobname)}\.bbl", log_content))
        cite_undefined = bool(re.search(r"LaTeX Warning: Citation .* undefined", log_content))

        if not self.bib_files:
            # 声明了文献引擎却找不到任何 .bib 数据文件：bibtex/biber 无法产出 .bbl。
            # 此时继续要求额外编译只会把次数推到安全上限，因此归零并由最终报告提示。
            self.logger.warning(
                _("未找到参考文献数据文件(.bib): %(args)s，已跳过 %(engine)s 调用")
                % {"args": self.bib_file or "?", "engine": bib_engine}
            )
            return 0
        if citations_stable and not bbl_missing and not cite_undefined and not self._bib_needs_refresh(styles):
            return 0
        return 2
