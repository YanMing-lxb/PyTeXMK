#!/usr/bin/env python3
"""从 CHANGELOG.md 提取指定版本的章节，供 GitHub Release 正文与上传前预检使用。"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHANGELOG = ROOT / "CHANGELOG.md"


def extract(tag: str, changelog: Path = CHANGELOG) -> str:
    """返回 ``## v<版本> ...`` 到下一个二级标题之间的正文（含标题）。"""
    version = tag.removeprefix("v").strip()
    if not version:
        raise ValueError("tag/version 不能为空")
    lines = changelog.read_text(encoding="utf-8").splitlines()
    heading = re.compile(rf"^##\s+v?{re.escape(version)}(?:\s|$|（)")
    start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
    if start is None:
        raise ValueError(f"CHANGELOG 中找不到版本 {version} 的二级标题")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = "\n".join(lines[start:end]).strip()
    if not body:
        raise ValueError(f"版本 {version} 的章节为空")
    return body + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", help="标签或版本号，例如 v1.2.19 或 1.2.19")
    parser.add_argument("--changelog", type=Path, default=CHANGELOG)
    args = parser.parse_args(argv)
    try:
        sys.stdout.write(extract(args.tag, args.changelog))
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
