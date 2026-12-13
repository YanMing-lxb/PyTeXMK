"""扫描仓库里残留的 TeX 构建产物与项目配置，防止测试/手工试用污染工作树。

检查两类东西：

* 目录：``Build/``、``Auxiliary/``、``Submission/``、``_minted-*``；
* 文件：``.pytexmkrc``（手工样例与夹具目录除外），以及 ``.aux/.log/.bbl``
  等 LaTeX 中间文件。

``tests/manual/`` 是唯一允许出现构建产物的位置：那里是手工样例，每个场景都有
自己的 ``.pytexmkrc`` 把 ``outdir``/``auxdir`` 指到自身目录，产物已由
``.gitignore`` 忽略。其余任何位置出现上述文件都视为残留。

退出码：0 干净；1 有残留。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: 工具/版本库缓存目录，不参与扫描。
SKIP_DIRS = {
    ".git",
    ".venv",
    ".vscode",
    ".bench",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "__pycache__",
    "dist",
    "node_modules",
}

#: 手工样例根目录：允许存在构建产物（它们各自的 rc 把产物关在本目录内）。
MANUAL_ROOT = Path("tests") / "manual"

#: 允许存在 ``.pytexmkrc`` 的目录前缀（夹具工程与手工样例）。
RC_ALLOWED_PREFIXES = (
    Path("tests") / "manual",
    Path("tests") / "projects",
    Path("tests") / "fixtures",
)

RESIDUE_DIR_NAMES = {"Build", "Auxiliary", "Submission"}
RESIDUE_DIR_PREFIXES = ("_minted-",)
RESIDUE_SUFFIXES = (
    ".aux",
    ".log",
    ".fls",
    ".out",
    ".toc",
    ".lof",
    ".lot",
    ".bbl",
    ".blg",
    ".ind",
    ".ilg",
    ".gls",
    ".glg",
    ".bcf",
    ".run.xml",
    ".synctex.gz",
    ".synctex(busy)",
    ".xdv",
    ".fdb_latexmk",
    ".nav",
    ".snm",
    ".vrb",
)


def _is_under(path: Path, prefix: Path) -> bool:
    try:
        path.relative_to(prefix)
        return True
    except ValueError:
        return False


def _skip_dir(rel: Path, name: str) -> bool:
    if name in SKIP_DIRS:
        return True
    # 手工样例目录整棵跳过：产物与 rc 都是预期存在的。
    return rel == MANUAL_ROOT


def scan(root: Path) -> list[str]:
    """返回残留相对路径列表（按字典序）。"""
    findings: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath).relative_to(root)
        dirnames[:] = [name for name in dirnames if not _skip_dir(current, name)]
        for name in dirnames:
            if name in RESIDUE_DIR_NAMES or name.startswith(RESIDUE_DIR_PREFIXES):
                findings.append((current / name).as_posix() + "/")
        for name in filenames:
            rel = current / name
            if name == ".pytexmkrc":
                if not any(_is_under(rel, prefix) for prefix in RC_ALLOWED_PREFIXES):
                    findings.append(rel.as_posix())
                continue
            if name.endswith(RESIDUE_SUFFIXES):
                findings.append(rel.as_posix())
    return sorted(findings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="待扫描的仓库根目录（默认本仓库）",
    )
    args = parser.parse_args(argv)

    findings = scan(args.root.resolve())
    if not findings:
        print("仓库干净：没有发现 TeX 构建产物或散落的 .pytexmkrc")
        return 0

    print(f"发现 {len(findings)} 处残留（构建产物应写入 tmp_path 或 tests/manual/*/）：")
    for item in findings:
        print(f"  {item}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
