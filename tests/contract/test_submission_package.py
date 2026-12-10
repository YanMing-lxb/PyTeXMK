"""S7 契约：投稿包逐文件内容在结构重构前后保持一致。

只锁**包内文件清单与内容 CRC**（换行统一为 LF 后计算），不锁 ZIP 时间戳与压缩率；
投稿包是用户直接上传给期刊的产物，文件多一个/少一个、正文被改写都属于对外行为变化。
"""

from __future__ import annotations

import json
import zipfile
import zlib
from pathlib import Path

from pytexmk.core.submission import EmValidation, build_pack

MAIN_TEX = (
    "\\documentclass{article}\n"
    "\\usepackage{fontspec}\n"
    "\\input{sec/intro}\n"
    "\\begin{document}\n"
    "Hello α ≤ 5.\n"
    "\\bibliography{refs/library}\n"
    "\\end{document}\n"
)


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "sec").mkdir(parents=True)
    (root / "refs").mkdir()
    (root / "Build").mkdir()
    (root / "Auxiliary").mkdir()
    (root / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
    (root / "sec" / "intro.tex").write_text("Intro section.\n", encoding="utf-8")
    (root / "refs" / "library.bib").write_text(
        "@book{a, title={T}, author={A}, year={2026}}\n", encoding="utf-8"
    )
    inputs = [root / "main.tex", root / "sec" / "intro.tex", root / "refs" / "library.bib"]
    (root / "Auxiliary" / "main.fls").write_text(
        "PWD " + str(root) + "\n" + "".join(f"INPUT {p}\n" for p in inputs),
        encoding="utf-8",
    )
    return root


def _ok_validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
    return EmValidation(ok=True, engine=engine, pdf_pages=1, rounds=2)


def _normalized_crc(data: bytes) -> str:
    return f"{zlib.crc32(data.replace(b'\r\n', b'\n')):08x}"


def test_submission_package_manifest(golden, tmp_path):
    root = _make_project(tmp_path)
    result = build_pack(
        root,
        "main",
        root / "Build",
        root / "Auxiliary",
        submit_dir=root / "Submission",
        validator=_ok_validator,
        reproducible=True,
    )
    with zipfile.ZipFile(result.zip_path) as zf:
        manifest = {info.filename: _normalized_crc(zf.read(info.filename)) for info in zf.infolist()}

    actual = json.dumps(dict(sorted(manifest.items())), ensure_ascii=False, indent=2) + "\n"
    golden("submission_manifest.json", actual)
