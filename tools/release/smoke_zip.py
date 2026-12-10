"""Exercise a release ZIP from an isolated project and user directory."""

import argparse
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZipFile


def smoke(archive: Path, platform: str, arch: str) -> None:
    version = archive.name.removeprefix("pytexmk-").removesuffix(f"-{platform}-{arch}.zip")
    with tempfile.TemporaryDirectory(prefix="pytexmk-smoke-") as directory:
        root = Path(directory)
        extracted = root / "extracted"
        project = root / "project"
        home = root / "home"
        project.mkdir()
        home.mkdir()
        if sys.platform == "win32":
            with ZipFile(archive) as zipped:
                zipped.extractall(extracted)
        else:
            # The Unix installer also uses unzip, which restores executable permissions.
            subprocess.run(["unzip", "-q", str(archive.resolve()), "-d", str(extracted)], check=True)

        exe = extracted / "pytexmk" / ("pytexmk.exe" if platform == "windows" else "pytexmk")
        env = {
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
            "LANGUAGE": "en",
            "PYTHONIOENCODING": "utf-8",
            "NO_COLOR": "1",
            "COLUMNS": "120",
        }

        def invoke(*args: str) -> str:
            result = subprocess.run(
                [exe, *args],
                cwd=project,
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if result.returncode:
                raise SystemExit(f"{args}: exit {result.returncode}\n{result.stdout}{result.stderr}")
            return result.stdout

        output = invoke("--version").strip()
        if output != f"PyTeXMK {version}":
            raise SystemExit(f"Unexpected version in {archive.name}: {output!r}")
        help_text = invoke("--help")
        if "Show this help and exit" not in help_text:
            raise SystemExit(f"English help translation missing:\n{help_text}")

        invoke("-i")
        with (project / ".pytexmkrc").open("rb") as config:
            generated = tomllib.load(config)
        bundled_template = exe.parent / "_internal" / "data" / "default_project_config.toml"
        with bundled_template.open("rb") as template:
            if generated != tomllib.load(template):
                raise SystemExit("Generated project configuration differs from the bundled template")
        (project / "main.tex").write_text(
            "\\documentclass{article}\n\\begin{document}Smoke\\end{document}\n",
            encoding="utf-8",
        )
        invoke("-ls")
        invoke("-sc")
    print(f"Verified release ZIP: {archive.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=("linux", "macos", "windows"))
    parser.add_argument("arch", choices=("x64", "arm64"))
    args = parser.parse_args()
    archives = list(Path.cwd().glob(f"pytexmk-*-{args.platform}-{args.arch}.zip"))
    if len(archives) != 1:
        parser.error(f"Expected one release ZIP, found {len(archives)}")
    smoke(archives[0], args.platform, args.arch)


if __name__ == "__main__":
    main()
