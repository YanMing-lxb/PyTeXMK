"""验证失败矩阵：损坏 ZIP、缺主入口、缺文件与验证器异常。

``run_validation`` 是投稿包最后一道闸门。这里的用例只守边界契约：
可预期的输入问题返回 ``EmValidation(ok=False)``，验证器自身的编程错误
照常抛出，不被吞成一份“看起来失败”的验证结果。
"""

import zipfile
from pathlib import Path

import pytest

from pytexmk.core.submission.model import EmValidation
from pytexmk.core.submission.verify import run_validation


def _run(candidate: Path, unpack_parent: Path, validator=None) -> EmValidation:
    return run_validation(
        validator,
        candidate,
        unpack_parent,
        "main",
        "PdfLaTeX",
        shell_escape=False,
        interaction=None,
        extra_args=None,
        max_extra=0,
        on_validation_start=None,
        on_validation_round=None,
    )


def _write_zip(path: Path, names: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name in names:
            zf.writestr(name, "\\documentclass{article}\n")
    return path


def test_run_validation_missing_main_entry_returns_failure(tmp_path):
    candidate = _write_zip(tmp_path / "candidate.zip", ["other.tex"])

    result = _run(candidate, tmp_path / "unpack")

    assert result.ok is False
    assert result.engine == "PdfLaTeX"
    assert "主入口缺失" in result.error


def test_run_validation_corrupt_zip_returns_failure_not_traceback(tmp_path):
    candidate = tmp_path / "candidate.zip"
    candidate.write_bytes(b"not a zip archive")

    result = _run(candidate, tmp_path / "unpack")

    assert result.ok is False
    assert result.engine == "PdfLaTeX"
    assert result.error.startswith("BadZipFile:")


def test_run_validation_propagates_validator_exception(tmp_path):
    candidate = _write_zip(tmp_path / "candidate.zip", ["main.tex"])

    def broken_validator(*_args, **_kwargs):
        raise RuntimeError("validator bug")

    with pytest.raises(RuntimeError, match="validator bug"):
        _run(candidate, tmp_path / "unpack", broken_validator)


def test_run_validation_returns_missing_file_result_unchanged(tmp_path):
    candidate = _write_zip(tmp_path / "candidate.zip", ["main.tex"])
    expected = EmValidation(ok=False, engine="PdfLaTeX", missing_files=["missing.sty"])

    def missing_file_validator(*_args, **_kwargs):
        return expected

    result = _run(candidate, tmp_path / "unpack", missing_file_validator)

    assert result is expected
    assert result.ok is False
    assert result.missing_files == ["missing.sty"]
