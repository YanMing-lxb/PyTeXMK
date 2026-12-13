"""用例：tools/winget/overlay.py 的模板叠加与硬校验。

背景：路径 B 流程由 wingetcreate 导出清单并算 SHA256，overlay.py 把仓库模板
与导出的发布字段合并；这里锁定占位符替换、缺失/非法字段报错与输出不变量。
"""

import importlib.util
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools" / "winget"
OVERLAY = TOOLS_DIR / "overlay.py"
TEMPLATES = TOOLS_DIR / "templates"
PACKAGE_ID = "YanMing-lxb.PyTeXMK"
SHA = "A" * 64


def _load_module():
    spec = importlib.util.spec_from_file_location("winget_overlay", OVERLAY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_generated_installer(
    dir_path: Path,
    *,
    version: str = "1.2.19",
    url: str = "https://example.com/pytexmk.zip",
    sha: str = SHA,
    release_date: str = "2026-12-12",
    subdir: str | None = None,
) -> None:
    target = dir_path / subdir if subdir else dir_path
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{PACKAGE_ID}.installer.yaml").write_text(
        f"PackageIdentifier: {PACKAGE_ID}\n"
        f"PackageVersion: {version}\n"
        f"InstallerUrl: {url}\n"
        f"InstallerSha256: {sha}\n"
        f"ReleaseDate: {release_date}\n",
        encoding="utf-8",
    )


def test_extract_fields_reads_installer(tmp_path: Path) -> None:
    module = _load_module()
    gen = tmp_path / "gen"
    gen.mkdir()
    _write_generated_installer(gen)

    fields = module.extract_installer_fields(gen, PACKAGE_ID)

    assert fields["PackageVersion"] == "1.2.19"
    assert fields["InstallerUrl"].endswith("pytexmk.zip")
    assert len(fields["InstallerSha256"]) == 64
    assert fields["ReleaseDate"] == "2026-12-12"


def test_extract_fields_rejects_bad_hash(tmp_path: Path) -> None:
    module = _load_module()
    gen = tmp_path / "gen"
    gen.mkdir()
    _write_generated_installer(gen, sha="not-a-64-hex-hash")

    with pytest.raises(SystemExit, match="64 位十六进制"):
        module.extract_installer_fields(gen, PACKAGE_ID)


def test_extract_fields_missing_required(tmp_path: Path) -> None:
    module = _load_module()
    gen = tmp_path / "gen"
    gen.mkdir()
    (gen / f"{PACKAGE_ID}.installer.yaml").write_text(
        f"PackageIdentifier: {PACKAGE_ID}\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="缺少发布字段"):
        module.extract_installer_fields(gen, PACKAGE_ID)


def test_render_substitutes_and_drops_empty_release_date() -> None:
    module = _load_module()
    values = {
        "PackageVersion": "1.2.19",
        "InstallerUrl": "u",
        "InstallerSha256": SHA,
        "ReleaseDate": "",
    }
    template = "PackageVersion: {{PackageVersion}}\nReleaseDate: {{ReleaseDate}}\nInstallerUrl: {{InstallerUrl}}\n"

    out = module.render(template, values)

    assert "PackageVersion: 1.2.19" in out
    assert "InstallerUrl: u" in out
    assert "ReleaseDate" not in out


def test_render_refuses_unresolved_placeholder() -> None:
    module = _load_module()

    with pytest.raises(SystemExit, match="未解析占位符"):
        module.render("PackageVersion: {{PackageVersion}}\n", {})


def test_end_to_end_writes_four_manifests_and_invariants(tmp_path: Path) -> None:
    module = _load_module()
    gen = tmp_path / "gen"
    gen.mkdir()
    # 模拟 wingetcreate 按 manifests/y/... 嵌套落盘的布局，rglob 必须能找到。
    _write_generated_installer(
        gen, subdir="manifests/y/YanMing-lxb/PyTeXMK/1.2.19"
    )
    out = tmp_path / "out"

    raise_code = module.main(
        [
            "--generated", str(gen),
            "--templates", str(TEMPLATES),
            "--out", str(out),
            "--package-id", PACKAGE_ID,
        ]
    )
    assert raise_code == 0

    names = sorted(p.name for p in out.iterdir())
    assert names == [
        f"{PACKAGE_ID}.installer.yaml",
        f"{PACKAGE_ID}.locale.en-US.yaml",
        f"{PACKAGE_ID}.locale.zh-CN.yaml",
        f"{PACKAGE_ID}.yaml",
    ]

    installer = (out / f"{PACKAGE_ID}.installer.yaml").read_text(encoding="utf-8")
    assert "ArchiveBinariesDependOnPath" not in installer
    assert "PortableCommandAlias: pytexmk" in installer

    for path in out.iterdir():
        text = path.read_text(encoding="utf-8")
        assert "{{" not in text
        if "locale" in path.name:
            assert "Description:" in text
