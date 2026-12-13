"""真实 LaTeX 场景矩阵：夹具工程复制到 tmp_path 后跑完整 CLI。

每个场景在 ``tests/fixtures/projects/<场景>/`` 下自带 ``.pytexmkrc`` 与
``expect.toml``；本文件只负责：检查所需外部工具、复制夹具、跑 CLI、按声明断言
产物与日志。新增场景时只要加目录和 expect.toml，不必在这里写分支。

产物一律落在复制后的临时目录：夹具源目录必须保持零新增文件（仓库残留门禁
的另一半，见 ``tools/quality/check_repo_residue.py``）。
"""

from __future__ import annotations

import shutil
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.latex

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "projects"

CASES = sorted(path.name for path in FIXTURES.iterdir() if path.is_dir())


def _load_expect(case: str) -> dict:
    return tomllib.loads((FIXTURES / case / "expect.toml").read_text(encoding="utf-8"))


def _missing_tools(tools: list[str]) -> list[str]:
    return [tool for tool in tools if shutil.which(tool) is None]


def _read_log(project: Path) -> str:
    logs = sorted(project.rglob("*.log"))
    assert logs, "编译没有产出 .log，无法校验日志内容"
    return "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in logs)


@pytest.mark.parametrize("case", CASES)
def test_scenario(case: str, project_factory, run_cli, repo_root):
    """按 expect.toml 跑一个场景，并断言产物、日志与源目录洁净度。"""
    spec = _load_expect(case)
    missing = _missing_tools(spec.get("tools", []))
    if missing:
        pytest.skip(f"缺少外部工具：{', '.join(missing)}（安装后自动纳入）")

    source = FIXTURES / case
    before = {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()}
    project = project_factory(source, relocate=spec.get("relocate"))
    tex_before = {
        path.relative_to(project): path.read_bytes()
        for path in project.rglob("*.tex")
        if path.is_file()
    }

    pre_args = spec.get("pre_args")
    if pre_args:
        pre = run_cli(project, *pre_args)
        assert pre.returncode == 0, f"{case}: 预处理 {pre_args} 失败\n{pre.stdout}\n{pre.stderr}"
        for label in spec.get("labels", []):
            assert label in pre.stdout, f"{case}: -ls 输出缺少消歧标签 {label}\n{pre.stdout}"

    proc = run_cli(project, *spec.get("args", []))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"{case}: 编译失败\n{combined}"

    for artifact in spec.get("artifacts", []):
        target = project / artifact
        assert target.exists(), f"{case}: 缺少预期产物 {artifact}\n{combined}"

    log = _read_log(project)
    for forbidden in spec.get("log_forbid", []):
        assert forbidden not in log, f"{case}: 日志仍含「{forbidden}」"

    for rel in spec.get("source_unchanged", []):
        assert (project / rel).read_bytes() == tex_before[Path(rel)], (
            f"{case}: {rel} 在编译后被改写（draft 等开关不得改动源文件）"
        )

    # 临时工程内部：产物只应出现在 .build/.aux，不应在根散落辅助文件
    stray = [
        path.name
        for path in project.iterdir()
        if path.is_file() and path.suffix.lower() in {".aux", ".log", ".pdf", ".bbl", ".blg"}
    ]
    assert not stray, f"{case}: 临时工程根出现散落产物 {stray}"
    assert not (project / "Auxiliary").exists(), f"{case}: 仍生成了 Auxiliary/"

    # 夹具源目录零新增：上面复制出去后，仓库里这一份必须原样不动
    after = {path.relative_to(source) for path in source.rglob("*") if path.is_file()}
    assert after == set(before), f"{case}: 夹具源目录被写入 {sorted(after - set(before))}"

    # 顺带守住仓库根：本用例不得在仓库内留下构建目录
    assert not (repo_root / "Auxiliary").exists()
    assert not (repo_root / "Build").exists()
