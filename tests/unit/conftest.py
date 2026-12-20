"""发布链路单测共享 fixture：临时 git 仓库 + 假 gh 可执行脚本（离线、不联网）。

假 gh 以 ``python fake_gh.py`` 形式通过 ``github_release.GH_COMMAND`` 注入；它的
状态与调用日志都落在 tmp_path 下的 JSON 文件里，用例可断言每一条 gh 调用参数。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from release import github_release  # noqa: E402

FAKE_GH_SCRIPT = r'''
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
stdin_data = ""
if "--input" in args:
    stdin_data = sys.stdin.read()
log_path = Path(os.environ["FAKE_GH_LOG"])
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"args": args, "input": stdin_data}, ensure_ascii=False) + "\n")

state = json.loads(Path(os.environ["FAKE_GH_STATE"]).read_text(encoding="utf-8"))
counter_path = Path(os.environ["FAKE_GH_COUNTER"])
counter = json.loads(counter_path.read_text(encoding="utf-8")) if counter_path.exists() else {}


def emit(entry):
    if "json" in entry:
        sys.stdout.write(json.dumps(entry["json"], ensure_ascii=False))
    else:
        sys.stdout.write(entry.get("stdout", ""))
    sys.stderr.write(entry.get("stderr", ""))
    raise SystemExit(int(entry.get("exit", 0) or 0))


def option(flag):
    return args[args.index(flag) + 1] if flag in args else None


def write_files(directory, files):
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))


if args[:1] == ["api"]:
    path = args[1]
    method = option("--method") or "GET"
    key = f"{method} {path}"
    entries = state.get("api", {}).get(key)
    if not entries:
        emit({"exit": 1, "stderr": f"fake gh: no response for {key}"})
    index = counter.get(key, 0)
    entry = entries[min(index, len(entries) - 1)]
    counter[key] = index + 1
    counter_path.write_text(json.dumps(counter), encoding="utf-8")
    emit(entry)
if args[:2] == ["run", "download"]:
    name = option("--name")
    write_files(option("--dir"), state.get("run_download", {}).get(name, {}))
    emit({"exit": 0})
if args[:2] == ["release", "download"]:
    write_files(option("--dir"), state.get("release_download", {}))
    emit({"exit": 0})
if args[:2] == ["release", "view"]:
    emit(state.get("release_view", {"exit": 1, "stderr": "release not found"}))
if args[:2] == ["release", "delete"]:
    emit(state.get("release_delete", {"exit": 0}))
emit({"exit": 0})
'''


def resp_json(payload, *, exit_code: int = 0, stderr: str = "") -> dict:
    """构造假 gh 的 JSON 响应条目。"""
    return {"exit": exit_code, "json": payload, "stderr": stderr}


def resp_text(text: str = "", *, exit_code: int = 0, stderr: str = "") -> dict:
    return {"exit": exit_code, "stdout": text, "stderr": stderr}


class FakeGh:
    """可编程的假 gh：按 (方法, API 路径) 顺序返回响应，并记录全部调用。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dir = base / "fake-gh"
        self.dir.mkdir()
        script = self.dir / "fake_gh.py"
        script.write_text(FAKE_GH_SCRIPT, encoding="utf-8")
        self.state_path = self.dir / "state.json"
        self.log_path = self.dir / "calls.jsonl"
        self.counter_path = self.dir / "counter.json"
        self.state: dict = {
            "api": {},
            "run_download": {},
            "release_download": {},
            "release_view": resp_text("", exit_code=1, stderr="release not found"),
            "release_delete": resp_text(""),
        }
        self.save()
        monkeypatch.setenv("FAKE_GH_STATE", str(self.state_path))
        monkeypatch.setenv("FAKE_GH_LOG", str(self.log_path))
        monkeypatch.setenv("FAKE_GH_COUNTER", str(self.counter_path))
        monkeypatch.setattr(github_release, "GH_COMMAND", [sys.executable, str(script)])

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")

    def respond(self, method: str, path: str, *entries: dict) -> None:
        self.state["api"][f"{method} {path}"] = list(entries)
        self.save()

    def set_release_view(self, payload: dict) -> None:
        self.state["release_view"] = resp_text(json.dumps(payload, ensure_ascii=False))
        self.save()

    def set_release_missing(self) -> None:
        self.state["release_view"] = resp_text("", exit_code=1, stderr="release not found")
        self.save()

    def set_run_download(self, name: str, files: dict[str, str]) -> None:
        self.state["run_download"][name] = files
        self.save()

    def set_release_download(self, files: dict[str, str]) -> None:
        self.state["release_download"] = files
        self.save()

    def calls(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def api_calls(self) -> list[dict]:
        return [call for call in self.calls() if call["args"][:1] == ["api"]]

    def api_payloads(self, method: str, path: str) -> list[dict | list]:
        payloads = []
        for call in self.calls():
            args = call["args"]
            if args[:2] != ["api", path]:
                continue
            if (args[args.index("--method") + 1] if "--method" in args else "GET") != method:
                continue
            payloads.append(json.loads(call["input"]) if call["input"] else {})
        return payloads


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeGh:
    return FakeGh(tmp_path, monkeypatch)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout.strip()


@pytest.fixture(scope="module")
def release_repo_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """模块级模板仓库：只做一次 git init + commit，各用例复制后只建独立远端并推送。"""
    repo = tmp_path_factory.mktemp("release-repo-template") / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "core.autocrlf", "false")
    version_file = repo / "src" / "pytexmk" / "base" / "version.py"
    version_file.parent.mkdir(parents=True)
    version_file.write_text('__version__ = "1.2.19"\n', encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(
        "# CHANGELOG\n\n## v1.2.19 - 2026-12-14\n\n### 测试\n\n- 示例条目\n",
        encoding="utf-8",
    )
    (repo / ".gitignore").write_text("dist/\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


@pytest.fixture
def release_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_gh: FakeGh, release_repo_template: Path
) -> Path:
    """临时仓库：main 已推送到本地 bare 远端，版本 1.2.19，CHANGELOG 就绪。"""
    repo = tmp_path / "repo"
    shutil.copytree(release_repo_template, repo)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True, text=True)
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-u", "origin", "main")
    monkeypatch.setattr(github_release, "repo_slug", lambda root=None: "Owner/PyTeXMK")
    return repo


@pytest.fixture
def git_helper():
    return _git


@pytest.fixture
def run_factory():
    def make(
        run_id: int = 100,
        *,
        event: str = "push",
        tag: str = "v1.2.19",
        sha: str = "",
        status: str = "completed",
        conclusion: str = "success",
        path: str = github_release.WORKFLOW_PATH,
        repo: str = "Owner/PyTeXMK",
        branch: str | None = None,
    ) -> dict:
        return {
            "id": run_id,
            "path": path,
            "event": event,
            "status": status,
            "conclusion": conclusion,
            "head_sha": sha,
            "head_branch": tag if branch is None else branch,
            "head_repository": {"full_name": repo},
            "html_url": f"https://github.com/{repo}/actions/runs/{run_id}",
        }

    return make


@pytest.fixture
def asset_bundle():
    """生成一套候选资产文件 + release-assets.json 清单 + candidate.json（内容确定性）。"""

    def make(commit: str, tag: str = "v1.2.19", run_id: int = 100) -> dict:
        version = tag.removeprefix("v")
        names = [
            f"pytexmk-{version}-py3-none-any.whl",
            f"pytexmk-{version}.tar.gz",
            f"pytexmk-{version}-linux-x64.zip",
            f"pytexmk-{version}-macos-arm64.zip",
            f"pytexmk-{version}-windows-x64.zip",
        ]
        files = {name: f"content of {name}\n" for name in names}
        entries = []
        for name in sorted(names):
            data = files[name].encode("utf-8")
            entries.append(
                {
                    "commit": commit,
                    "name": name,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        manifest = {"tag": tag, "commit": commit, "assets": entries}
        candidate = {
            "schema": 1,
            "tag": tag,
            "commit": commit,
            "run_id": run_id,
            "run_url": f"https://github.com/Owner/PyTeXMK/actions/runs/{run_id}",
        }
        return {
            "files": files,
            "manifest": manifest,
            "candidate": candidate,
            "manifest_text": json.dumps(manifest, ensure_ascii=False, indent=2),
            "candidate_text": json.dumps(candidate, ensure_ascii=False, indent=2),
        }

    return make
