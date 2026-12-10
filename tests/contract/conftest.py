"""S0 契约快照的公共装置。

这个目录里的用例只做一件事：把"对外行为"钉成可比对的文本。它们不验证实现，
只验证**观察到的结果**（帮助页、配置输出、退出码、产物清单、报告结构）。

三条约定，改动它们等于改动契约本身：

* 子进程一律清空 ``PYTHONPATH``、把 ``HOME``/``USERPROFILE`` 指向临时目录，
  保证不读取开发者本机的 ``~/.pytexmkrc``；
* 固定 ``COLUMNS=100``，避免终端宽度变化改写折行位置；
* 输出先归一（临时路径、版本号、耗时、路径分隔符）再比对，归一规则集中在
  :func:`_normalize`，不允许在各用例里各写一份。
"""

from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"

SIMPLE_TEX = (
    "\\documentclass{article}\n"
    "\\usepackage{amsmath}\n"
    "\\begin{document}\n"
    "Hello, ref: \\ref{sec:x}.\n"
    "\\section{Intro}\\label{sec:x}\n"
    "Body text.\n"
    "\\end{document}\n"
)

BROKEN_TEX = (
    "\\documentclass{article}\n"
    "\\begin{document}\n"
    "\\undefinedmacro\n"
    "\\end{document}\n"
)


@dataclass
class Result:
    """一次 CLI 调用的观察结果。"""

    code: int
    out: str
    err: str

    @property
    def text(self) -> str:
        body = self.out
        if self.err.strip():
            body += "\n[stderr]\n" + self.err
        return body


def _replace_path(text: str, needle: str, repl: str) -> str:
    """大小写不敏感地替换路径（Windows 路径大小写不固定）。"""
    if not needle:
        return text
    return re.sub(re.escape(needle), lambda _m: repl, text, flags=re.IGNORECASE)


def _normalize(text: str, *, home: Path, project: Path) -> str:
    """把环境相关噪声抹平，只留下行为特征。"""
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    for path in {str(project), str(project.resolve())}:
        body = _replace_path(body, path, "<PROJ>")
    for path in {str(home), str(home.resolve())}:
        body = _replace_path(body, path, "<HOME>")
    # 路径分隔符统一成 "/"，否则同一份输出在 Windows / CI 上会分成两份 golden
    body = body.replace("\\", "/")
    body = re.sub(r"PyTeXMK 版本: \S+", "PyTeXMK 版本: <VER>", body)
    body = re.sub(r"PyTeXMK \d+\.\d+\.\d+", "PyTeXMK <VER>", body)
    body = re.sub(r"\d+ h \d+ min \d+ s \d+ ms \([^)]*\)", "<ELAPSED>", body)
    body = re.sub(r"\d+\.\d+ ?s\b", "<T>s", body)
    body = re.sub(r"\d+ ms\b", "<T>ms", body)
    body = re.sub(r"\d+(?:\.\d+)? KB\b", "<SIZE>", body)
    return body


class Cli:
    """在隔离环境里跑 ``python -m pytexmk``。"""

    def __init__(self, project: Path, home: Path) -> None:
        self.project = project
        self.home = home

    def write(self, relative: str, content: str) -> Path:
        target = self.project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def run(self, *args: str, cwd: Path | None = None) -> Result:
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("FORCE_COLOR", None)
        env.update(
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "COLUMNS": "100",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            }
        )
        completed = subprocess.run(
            [sys.executable, "-m", "pytexmk", *args],
            cwd=str(cwd or self.project),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        return Result(completed.returncode, completed.stdout, completed.stderr)

    def normalize(self, text: str) -> str:
        return _normalize(text, home=self.home, project=self.project)


@pytest.fixture
def golden():
    """读/写 golden 文本；``PYTEXMK_REGEN_GOLDEN=1`` 时改为就地重写。"""

    def check(name: str, actual: str) -> None:
        path = GOLDEN_DIR / name
        if os.environ.get("PYTEXMK_REGEN_GOLDEN") == "1":
            GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(actual, encoding="utf-8", newline="\n")
            return
        assert path.exists(), f"golden 缺失: {name}（用 PYTEXMK_REGEN_GOLDEN=1 生成）"
        expected = path.read_text(encoding="utf-8")
        if expected == actual:
            return
        diff = "\n".join(
            difflib.unified_diff(
                expected.splitlines(),
                actual.splitlines(),
                fromfile=f"golden/{name}",
                tofile="actual",
                lineterm="",
                n=2,
            )
        )
        raise AssertionError(f"契约输出与 golden 不一致: {name}\n{diff}")

    return check


def _make_cli(tmp_path: Path, tex: str | None) -> Cli:
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "proj"
    project.mkdir()
    if tex is not None:
        (project / "main.tex").write_text(tex, encoding="utf-8")
    return Cli(project=project, home=home)


@pytest.fixture
def cli(tmp_path: Path) -> Cli:
    """单文件可编译工程（含一次交叉引用，能触发第二轮编译）。"""
    return _make_cli(tmp_path, SIMPLE_TEX)


@pytest.fixture
def cli_empty(tmp_path: Path) -> Cli:
    """空目录：没有主文件。"""
    return _make_cli(tmp_path, None)


@pytest.fixture
def cli_broken(tmp_path: Path) -> Cli:
    """语法/宏错误工程：xelatex 必然失败。"""
    return _make_cli(tmp_path, BROKEN_TEX)
