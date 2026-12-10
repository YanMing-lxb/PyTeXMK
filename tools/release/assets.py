"""Record build artifacts and verify the exact files selected for publication."""

import argparse
import hashlib
import json
import os
from pathlib import Path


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
    actual = {path.name for path in directory.iterdir() if path.name != "release-assets.json"}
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
        (directory / "release-assets.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("record")
    build.add_argument("files", nargs="+", type=Path)
    publish = commands.add_parser("verify")
    publish.add_argument("directory", type=Path)
    publish.add_argument("tag")
    publish.add_argument("--python-only", action="store_true")
    args = parser.parse_args()
    commit = os.environ["GITHUB_SHA"]
    if args.command == "record":
        record(args.files, commit)
    else:
        verify(args.directory, args.tag, commit, args.python_only)


if __name__ == "__main__":
    main()
