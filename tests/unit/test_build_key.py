"""构建指纹（``_build_key``）的维度契约。

缓存跳过编译时，只要指纹漏掉任何一个构建参数，改了那个参数也会被当成
"源未变"直接复用旧 PDF。这里逐个维度验证：改一项，指纹必须变。
"""
from types import SimpleNamespace

import pytest

from pytexmk.base.version import __version__
from pytexmk.core.engine import build_key, build_options
from pytexmk.core.shared.plan import BuildPlan

BASE = {
    "engine": "XeLaTeX",
    "interaction": "nonstopmode",
    "shell_escape": False,
    "synctex": True,
    "draft": False,
    "native": True,
    "outdir": "Build",
    "auxdir": "Auxiliary",
    "jobname": "",
    "extra_args": [],
    "max_extra": 8,
    "version": __version__,
}


def test_same_options_produce_same_key():
    assert build_key(dict(BASE)) == build_key(dict(BASE))


@pytest.mark.parametrize(
    ("field", "changed"),
    [
        ("engine", "LuaLaTeX"),
        ("interaction", "batchmode"),
        ("shell_escape", True),
        ("synctex", False),
        ("draft", True),
        ("native", False),
        ("outdir", "OtherBuild"),
        ("auxdir", "OtherAux"),
        ("jobname", "main"),
        ("extra_args", ["-8bit"]),
        ("max_extra", 0),
        ("version", "0"),
    ],
)
def test_each_build_knob_changes_key(field, changed):
    assert build_key({**BASE, field: changed}) != build_key(dict(BASE))


def test_key_format_is_sha256_prefixed():
    key = build_key(dict(BASE))
    assert key.startswith("sha256:")
    assert len(key) == len("sha256:") + 64
    int(key.removeprefix("sha256:"), 16)  # 必须是合法十六进制


def test_build_options_carry_version_and_all_knobs():
    """调用点必须真的把 version 等参数交给指纹，而不只是 build_key 会算。"""
    model = SimpleNamespace(synctex=True, jobname="", extra_args=[])
    plan = BuildPlan(
        project_name="main",
        engine="XeLaTeX",
        out_files=(),
        aux_files=(),
        outdir="Build",
        auxdir="Auxiliary",
        non_quiet=False,
        draft=False,
        shell_escape=False,
        native=True,
        interaction=None,
        jobname="",
        max_extra=8,
    )
    options = build_options(plan, model, 8)
    assert options == BASE
    assert options["version"] == __version__
    assert build_key(options) == build_key(dict(BASE))


def test_auto_shell_escape_reuses_recorded_value(tmp_path, monkeypatch, make_plan):
    """源未变时 auto 不应再全量扫描 .tex；直接复用上次落盘值。"""
    from pytexmk.core import delivery
    from pytexmk.core.shared.state import BuildState

    BuildState(tmp_path, "main").save_round(
        round_no=1, fingerprint="f", dims={}, shell_escape=False
    )
    state = SimpleNamespace(
        shell_escape="auto",
        project_name="main",
        auxdir=tmp_path,
        output_name="main",
        compiled_program="XeLaTeX",
        interaction=None,
        synctex=True,
        args=SimpleNamespace(draft=False),
        native_build=True,
        outdir=tmp_path / "Build",
        extra_args=[],
        max_extra_compilations=8,
    )

    def _boom(_sources):
        raise AssertionError("源未变时不应扫描 .tex")

    monkeypatch.setattr("pytexmk.core.engine.runner.detect_shell_escape", _boom)
    key = delivery.current_build_key(make_plan(state))
    assert key.startswith("sha256:")
