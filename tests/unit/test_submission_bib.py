"""投稿包 stage_bib 的收包与去重契约。

``stage_bib`` 只补入被当前主稿引用的 ``.bib``：``.fls`` 候选阶段已收过的按
``staged`` 去重；既不在 ``.fls``、也未被正文静态扫描引用的库告警后排除，不打
入 ZIP。重复调用不得把同一文件写第二遍。
"""
from pathlib import Path

from pytexmk.core.submission.pack_builder import SubmissionStager


def _stager(tmp_path: Path) -> SubmissionStager:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "refs.bib").write_text("@book{a, title={A}}", encoding="utf-8")
    (root / "chapters").mkdir()
    (root / "chapters" / "extra.bib").write_text("@book{b}", encoding="utf-8")
    (root / "orphan.bib").write_text("@book{c}", encoding="utf-8")
    staging = tmp_path / "stage"
    staging.mkdir()
    return SubmissionStager(root=root, staging=staging, sanitize=False)


def _refs(stager: SubmissionStager, *names: str) -> list[Path]:
    return [stager.root / name for name in names]


def test_stage_bib_collects_only_referenced_bib_files(tmp_path):
    stager = _stager(tmp_path)
    warnings: list[str] = []

    stager.stage_bib(_refs(stager, "refs.bib", "chapters/extra.bib"), warnings)

    assert sorted(stager.staged) == ["chapters/extra.bib", "refs.bib"]
    assert (stager.staging / "refs.bib").is_file()
    assert (stager.staging / "chapters" / "extra.bib").is_file()
    assert not (stager.staging / "orphan.bib").exists()
    assert any("orphan.bib" in warning for warning in warnings)


def test_stage_bib_is_idempotent(tmp_path):
    stager = _stager(tmp_path)
    refs = _refs(stager, "refs.bib", "chapters/extra.bib")

    stager.stage_bib(refs, [])
    stager.stage_bib(refs, [])

    assert sorted(stager.staged) == ["chapters/extra.bib", "refs.bib"]
    assert len(stager.staged) == len(set(stager.staged))


def test_stage_bib_respects_files_staged_by_candidate_phase(tmp_path):
    stager = _stager(tmp_path)
    # 候选阶段（.fls 记录）已经收过 refs.bib
    stager.staged.append("refs.bib")

    stager.stage_bib(_refs(stager, "chapters/extra.bib"), [])

    assert stager.staged.count("refs.bib") == 1
    assert "chapters/extra.bib" in stager.staged
    assert "orphan.bib" not in stager.staged
