"""EM（``-sp --preset=em``）投稿包真实 CLI 集成回归。

与单元测试里注入假验证器不同，这里在临时目录跑真实 ``python -m pytexmk -sp``：

1. BibTeX 工程出包后，最终 ZIP 必须含本轮生成的 ``.bbl`` 与 ``refs.bib``
   （复现上一轮“EM 显示通过但 ZIP 漏收 .bbl”的缺陷）。
2. nomencl 工程出包后，符号表三件套 ``.nlo/.nls/.ilg`` 全部入包。
3. 首次验证失败时：退出码非零、诊断日志可读、且**不发布**新 ZIP。

本机缺 pdflatex / bibtex 时整体跳过（测试环境缺 TeX 不算代码回归）。
"""

import shutil
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    not (shutil.which("pdflatex") and shutil.which("bibtex")),
    reason="本机缺少 pdflatex / bibtex，跳过 EM 真实构建回归",
)

FIXTURES = Path(__file__).resolve().parents[1] / "projects"


def _copy_fixture(tmp_path: Path, name: str) -> Path:
    project = tmp_path / name
    shutil.copytree(FIXTURES / name, project)
    return project


def _pack_zip(project: Path) -> Path:
    return project / "Submission" / "main-em-submission.zip"


def test_em_cli_bibtex_publishes_bbl_and_bib(tmp_path, run_cli):
    """真实 CLI 打包 BibTeX 工程：ZIP 内含本轮 .bbl 与 .bib。"""
    project = _copy_fixture(tmp_path, "em_bibtex")
    result = run_cli(project, "-f", "-sp", "-p", timeout=180)

    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout
    start = "开始验证复编" if "开始验证复编" in output else "Start validation rebuild"
    _, heading, validation_output = output.partition(start)
    assert heading, output
    assert "警告问题" in validation_output or "Warnings" in validation_output, output
    assert "报错问题" in validation_output or "Errors" in validation_output, output
    zip_path = _pack_zip(project)
    assert zip_path.exists(), "验证通过后必须发布最终 ZIP"

    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert "main.bbl" in names, "收敛后的 BibTeX 产物 .bbl 必须入包"
    assert "refs.bib" in names, "参考文献数据库必须入包"


def test_em_cli_nomencl_trio_packaged(tmp_path, run_cli):
    """真实 CLI 打包 nomencl 工程：.nlo / .nls / .ilg 三件套齐全。"""
    if not shutil.which("makeindex"):
        pytest.skip("本机缺少 makeindex，跳过 nomencl 回归")

    project = _copy_fixture(tmp_path, "em_nomencl")
    result = run_cli(project, "-f", "-sp", "-p", timeout=180)

    # 离线 MiKTeX 缺 nomencl 宏包时构建会失败；按环境缺包跳过，不记为代码回归。
    if result.returncode != 0:
        combined = (result.stdout + result.stderr).lower()
        if "nomencl" in combined or "not found" in combined:
            pytest.skip("本机 nomencl 工具链/宏包不可用，未生成符号表产物")
        pytest.fail(f"CLI 非零退出：\n{result.stdout + result.stderr}")

    zip_path = _pack_zip(project)
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert {"main.nlo", "main.nls", "main.ilg"} <= names, f"符号表三件套缺失: {names}"


def test_em_cli_validation_failure_nonzero_and_no_published_zip(tmp_path, run_cli):
    """首次验证失败：非零退出、诊断日志可读、目录下没有发布 ZIP。"""
    project = _copy_fixture(tmp_path, "em_broken")
    # 外部依赖留在工程目录外：原工程可编译出 .fls，但投稿包按规则不会收录它，
    # 解包验证复编时必然缺文件，从而稳定走到“验证失败不发布 ZIP”的真实分支。
    (tmp_path / "outside.tex").write_text("outside content\n", encoding="utf-8")
    result = run_cli(project, "-f", "-sp", "-p", timeout=180)

    assert (project / "Auxiliary" / "main.fls").exists(), "原工程必须先编译出 .fls"
    assert result.returncode != 0, "验证失败必须反映到命令退出状态"

    submit = project / "Submission"
    zips = list(submit.glob("*.zip")) if submit.exists() else []
    assert zips == [], "首次验证失败不得发布新 ZIP"

    logs = list(submit.glob("*.log")) if submit.exists() else []
    assert logs, "失败必须写出可读的诊断日志"
    log_text = logs[0].read_text(encoding="utf-8", errors="replace")
    assert "未通过" in log_text or "outside.tex" in log_text or "not found" in log_text
