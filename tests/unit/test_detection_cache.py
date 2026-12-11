"""用例：检测器的“轮次缓存”。

缓存是性能优化，不是语义变化。这里守三条线：
  1. 同一轮次内同一文件只读一次（``.log`` 历史上一轮被读 7 次）；
  2. 缓存命中与否，``run_full_detection`` 的结果必须逐字段相同；
  3. ``invalidate_cache()`` 之后必须看到磁盘的新内容（否则会漏掉重编译）。
"""

import pytexmk.core.detection.cache_aux as detection
from pytexmk.core.detection import CompilationDetector, LogFacts

AUX = r"""\relax
\@writefile{toc}{\contentsline {section}{A}{1}}
\bibcite{key1}{1}
"""

LOG = (
    "LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right.\n"
    "LaTeX Warning: Reference `sec:x' on page 1 undefined on input line 5.\n"
)


def _detector(tmp_path) -> CompilationDetector:
    return CompilationDetector(
        project_name="main",
        compiled_program="XeLaTeX",
        out_files=[".pdf"],
        aux_files=[".aux"],
        outdir=str(tmp_path),
        auxdir=str(tmp_path),
        non_quiet=True,
        MRO=None,
        jobname="main",
        native=True,
    )


def _seed(tmp_path):
    (tmp_path / "main.aux").write_text(AUX, encoding="utf-8")
    (tmp_path / "main.out").write_text("\\bookmark{1}{A}\n", encoding="utf-8")
    (tmp_path / "main.toc").write_text("\\contentsline {section}{A}{1}\n", encoding="utf-8")
    (tmp_path / "main.log").write_text(LOG, encoding="utf-8")


def test_log_read_once_per_round(tmp_path, monkeypatch):
    """签名 / 分类 / 残留提示共用同一次读取与同一次扫描。"""
    _seed(tmp_path)
    detector = _detector(tmp_path)

    reads: list[str] = []
    original = detection.read_file_content

    def _counting(path):
        reads.append(str(path))
        return original(path)

    monkeypatch.setattr(detection, "read_file_content", _counting)

    signature = detector.log_rerun_signature()
    signals = detector.classify_signals()
    notes = detector.residual_warnings()
    detector.state_fingerprint()

    assert signature
    assert signals["permanent"]
    assert notes
    assert len([path for path in reads if path.endswith("main.log")]) == 1

    # 失效之后必须重新读盘（否则子进程写出的新日志永远不会被看到）
    detector.invalidate_cache()
    detector.log_rerun_signature()
    assert len([path for path in reads if path.endswith("main.log")]) == 2


def test_log_facts_are_consistent(tmp_path):
    """三个对外接口都从同一份 LogFacts 派生，不得出现口径漂移。"""
    _seed(tmp_path)
    detector = _detector(tmp_path)
    facts = detector.log_facts()
    assert isinstance(facts, LogFacts)
    assert facts.signature == detector.log_rerun_signature()
    assert {
        "permanent": list(facts.permanent),
        "transient": list(facts.transient),
    } == detector.classify_signals()
    assert list(facts.residual) == detector.residual_warnings()
    assert set(facts.permanent) | set(facts.transient) == set(facts.signature)
    assert set(facts.permanent) & set(facts.transient) == set()


def test_explicit_log_path_does_not_pollute_round_cache(tmp_path, monkeypatch):
    """诊断用的“单次分析”不能覆盖当前轮次的日志结论。"""
    _seed(tmp_path)
    other = tmp_path / "other.log"
    other.write_text("LaTeX Warning: Rerun to get cross-references right.\n", encoding="utf-8")
    detector = _detector(tmp_path)

    reads: list[str] = []
    original = detection.read_file_content

    def _counting(path):
        reads.append(str(path))
        return original(path)

    monkeypatch.setattr(detection, "read_file_content", _counting)

    explicit = detector.log_facts(log_path=other)
    assert explicit.signature == ()
    assert not [path for path in reads if path.endswith("main.log")]

    facts = detector.log_facts()
    assert facts.signature == detector.log_rerun_signature()
    assert len([path for path in reads if path.endswith("main.log")]) == 1


def test_run_full_detection_is_idempotent_with_cache(tmp_path):
    """缓存命中不能改变六维检测结果（dims / 次数 / 命令列表全部相等）。"""
    _seed(tmp_path)
    detector = _detector(tmp_path)
    cite, toc, index_old = detector.prepare_LaTeX_output_files()
    aux_old, out_old = detector.prepare_aux_out_snapshots()

    kwargs = {
        "cite_counter_old": cite,
        "toc_file_old": toc,
        "index_aux_content_old": index_old,
        "aux_content_old": aux_old,
        "out_content_old": out_old,
    }
    first = detector.run_full_detection(**kwargs)
    second = detector.run_full_detection(**kwargs)
    assert first == second


def test_detection_sees_changes_after_invalidate(tmp_path):
    """失效边界之后必须重新读盘：这是“不猜 mtime”的前提。"""
    _seed(tmp_path)
    detector = _detector(tmp_path)
    cite, toc, index_old = detector.prepare_LaTeX_output_files()
    aux_old, out_old = detector.prepare_aux_out_snapshots()
    kwargs = {
        "cite_counter_old": cite,
        "toc_file_old": toc,
        "index_aux_content_old": index_old,
        "aux_content_old": aux_old,
        "out_content_old": out_old,
    }
    before = detector.run_full_detection(**kwargs)
    assert before.dims["aux"] == 0

    # 模拟一次 LaTeX 子进程：改写 .aux 后引擎调用 invalidate_cache()
    (tmp_path / "main.aux").write_text(AUX + "\\newlabel{sec:x}{{1}{1}}\n", encoding="utf-8")
    detector.invalidate_cache()
    after = detector.run_full_detection(**kwargs)
    assert after.dims["aux"] == 1


def test_normalized_snapshot_matches_direct_computation(tmp_path):
    _seed(tmp_path)
    detector = _detector(tmp_path)
    raw = (tmp_path / "main.aux").read_text(encoding="utf-8")
    assert detector._normalized(".aux") == CompilationDetector._normalize_aux_like(raw)


def test_index_snapshot_cache_is_mode_sensitive(tmp_path):
    """bib2gls 模式下 glossaries 分支被跳过，两种结果不能共用缓存。"""
    (tmp_path / "main.aux").write_text(AUX + "\\@newglossary{main}{glg}{gls}{glo}\n", encoding="utf-8")
    (tmp_path / "main.glo").write_text("\\glossaryentry{x}{name={X}}\n", encoding="utf-8")
    detector = _detector(tmp_path)

    normal = detector._index_aux_content_get()
    detector.bib2gls_mode = True
    filtered = detector._index_aux_content_get()

    assert "main.glo" in normal
    assert "main.glo" not in filtered
