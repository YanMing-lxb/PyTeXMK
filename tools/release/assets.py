"""Record build artifacts and verify the exact files selected for publication."""

import argparse
import hashlib
import json
import os
from pathlib import Path

MANIFEST_NAME = "release-assets.json"
PYTHON_SUFFIXES = (".whl", ".tar.gz")


def describe(path: Path) -> dict:
    with path.open("rb") as stream:
        return {"bytes": path.stat().st_size, "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}


def record_path(path: Path) -> Path:
    return path.with_name(path.name + ".asset.json")


def record(paths: list[Path], commit: str) -> None:
    for path in paths:
        entry = {"commit": commit, "name": path.name, **describe(path)}
        record_path(path).write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")


def verify(directory: Path, tag: str, commit: str, python_only: bool) -> None:
    version = tag.removeprefix("v")
    names = {f"pytexmk-{version}-py3-none-any.whl", f"pytexmk-{version}.tar.gz"}
    if not python_only:
        names.update(f"pytexmk-{version}-{target}.zip" for target in ("linux-x64", "macos-arm64", "windows-x64"))
    expected = names | {name + ".asset.json" for name in names}
    # release-assets.json 由本函数在 verify 之后写入；同一目录重跑 verify 时
    # 不能把它当成多余资产，否则本地复验不幂等（CI 干净工作区不会遇到）。
    actual = {path.name for path in directory.iterdir() if path.name != MANIFEST_NAME}
    if actual != expected:
        raise SystemExit(
            f"Release assets differ: missing={sorted(expected - actual)}, extra={sorted(actual - expected)}"
        )

    entries = []
    for name in sorted(names):
        path = directory / name
        entry = {"commit": commit, "name": name, **describe(path)}
        if json.loads(record_path(path).read_text(encoding="utf-8")) != entry:
            raise SystemExit(f"Release asset differs from its build record: {name}")
        entries.append(entry)
        print(f"{entry['sha256']}  {name}  ({entry['bytes']} bytes)")
    if not python_only:
        manifest = {"tag": tag, "commit": commit, "assets": entries}
        (directory / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def verify_manifest(
    directory: Path,
    manifest_path: Path,
    *,
    python_only: bool = False,
    expect_tag: str | None = None,
    expect_commit: str | None = None,
) -> None:
    """按候选清单复核目录里的发布资产（字节数与 SHA-256）。

    ``--python-only`` 只核对 wheel / sdist（PyPI 发布前的子集复核），不检查多余文件；
    完整模式要求目录内文件恰好等于清单列出的资产（清单文件本身除外）。
    期望的 tag/commit 必须由调用方显式传入：不读取环境变量，避免在 CI 上误用
    当前工作流的 ``GITHUB_REF_NAME`` / ``GITHUB_SHA``（如 tag 构建或单测运行时）。
    """
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        tag = str(manifest["tag"])
        commit = str(manifest["commit"])
        assets = list(manifest["assets"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"无法读取候选清单 {manifest_path}: {exc}") from exc

    if expect_tag and expect_tag != tag:
        raise SystemExit(f"Candidate manifest tag {tag} differs from {expect_tag}")
    if expect_commit and expect_commit != commit:
        raise SystemExit(f"Candidate manifest commit {commit} differs from {expect_commit}")

    entries = [entry for entry in assets if not python_only or str(entry.get("name", "")).endswith(PYTHON_SUFFIXES)]
    if not entries:
        raise SystemExit("Candidate manifest has no matching assets")

    names = {str(entry["name"]) for entry in entries}
    for entry in entries:
        name = str(entry["name"])
        path = directory / name
        if not path.is_file():
            raise SystemExit(f"Missing release asset: {name}")
        actual = describe(path)
        if (
            str(entry.get("commit")) != commit
            or entry.get("bytes") != actual["bytes"]
            or entry.get("sha256") != actual["sha256"]
        ):
            raise SystemExit(f"Release asset differs from candidate manifest: {name}")
        print(f"{actual['sha256']}  {name}  ({actual['bytes']} bytes)")

    if not python_only:
        actual_names = {path.name for path in directory.iterdir() if path.name != manifest_path.name}
        if actual_names != names:
            raise SystemExit(
                f"Release directory differs from candidate manifest: "
                f"missing={sorted(names - actual_names)}, extra={sorted(actual_names - names)}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("record")
    build.add_argument("files", nargs="+", type=Path)
    publish = commands.add_parser("verify")
    publish.add_argument("directory", type=Path)
    publish.add_argument("tag")
    publish.add_argument("--python-only", action="store_true")
    manifest = commands.add_parser("verify-manifest")
    manifest.add_argument("directory", type=Path)
    manifest.add_argument("manifest", type=Path)
    manifest.add_argument("--python-only", action="store_true")
    manifest.add_argument("--expect-tag", default=None, help="要求清单 tag 与该值一致")
    manifest.add_argument("--expect-commit", default=None, help="要求清单 commit 与该值一致")
    args = parser.parse_args()

    if args.command == "verify-manifest":
        verify_manifest(
            args.directory,
            args.manifest,
            python_only=args.python_only,
            expect_tag=args.expect_tag,
            expect_commit=args.expect_commit,
        )
        return

    commit = os.environ["GITHUB_SHA"]
    if args.command == "record":
        record(args.files, commit)
    else:
        verify(args.directory, args.tag, commit, args.python_only)


if __name__ == "__main__":
    main()
