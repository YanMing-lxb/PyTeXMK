"""共享 fixture、分层标记与真实 CLI 启动器。

测试按目录分层（unit / cli / integration / regressions），标记由本文件的
``pytest_collection_modifyitems`` 依据父目录自动打上，新增文件不必手写
``@pytest.mark.unit``。运行范围用 ``-m`` 选择即可。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# 测试进程统一按中文源语言解析。GitHub 等英文 locale 机器上若不固定，
# ``set_language`` 会加载英文 .mo，而用例断言的是中文源码文案，造成跨平台误报。
# 必须在首次导入 ``pytexmk.language`` 之前设置：语言探测与翻译结果都带
# ``@functools.cache``，导入后再改环境变量不会生效。LANGUAGE 在探测顺序里
# 优先级最高，直接覆盖；其余三项只在未设置时兜底。
os.environ["LANGUAGE"] = "zh_CN.UTF-8"
for _env in ("LC_ALL", "LC_CTYPE", "LANG"):
    os.environ.setdefault(_env, "zh_CN.UTF-8")

from pytexmk.base import i18n as language  # noqa: E402
from pytexmk.config import ConfigParser  # noqa: E402

#: 共享测试替身（``tests/_stubs.py``）要能被各层目录直接 import；pytest 的
#: prepend 导入模式只把测试文件所在目录放进 sys.path，这里显式补上 tests/。
_TESTS_ROOT = Path(__file__).resolve().parent
if str(_TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_TESTS_ROOT))

_LAYER_MARKERS = {
    "unit": "unit",
    "cli": "cli",
    "integration": "integration",
    "regressions": "regression",
}


@pytest.fixture(scope="session", autouse=True)
def _pin_chinese_locale():
    """固定测试语言为中文，并清掉语言探测/翻译缓存。

    ``get_locale_lang`` 与 ``set_language`` 都带 ``@functools.cache``；若进程在
    环境变量设置前已加载过某个翻译域，必须清缓存后重新探测，否则首次 locale
    会粘住。守卫断言失败时直接报「语言未固定」，而不是散成多条文案断言。
    """
    language.get_locale_lang.cache_clear()
    language.set_language.cache_clear()
    assert language.get_locale_lang().startswith("zh"), (
        "测试语言未固定为中文；请检查 LANGUAGE/LC_ALL/LANG 环境变量"
    )
    yield


def pytest_collection_modifyitems(config, items):
    """按测试文件所在目录补充分层标记，避免逐文件手写装饰器。"""
    for item in items:
        marker = _LAYER_MARKERS.get(Path(str(item.fspath)).parent.name)
        if marker:
            item.add_marker(getattr(pytest.mark, marker))


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """仓库根目录。测试不再各自数 ``parents`` 层数，避免目录调整后静默指错。"""
    return Path(__file__).resolve().parents[1]


#: 仓库树快照要跳过的目录：版本库、虚拟环境、各类工具缓存与本地产物目录。
#: 这些目录里的文件由工具自己管理，不算“测试往仓库里写文件”。
_TREE_SCAN_SKIP_DIRS = {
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
    "pytexmk.egg-info",
}


def _snapshot_repo_tree(root: Path) -> set[str]:
    """列出仓库里的文件相对路径（跳过工具缓存目录）。"""
    found: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _TREE_SCAN_SKIP_DIRS]
        for name in filenames:
            full = Path(dirpath, name)
            found.add(full.relative_to(root).as_posix())
    return found


@pytest.fixture(scope="session", autouse=True)
def repo_residue_guard(repo_root):
    """整轮测试前后比对仓库文件树：出现新文件即失败。

    测试只允许写 ``tmp_path``；任何用例把 ``.aux``/``Build/``/``.pytexmkrc``
    之类落到仓库里，都会在会话结束时作为“新增文件”被点名，而不是留到下次
    手工发现。缓存目录（``__pycache__``/``.pytest_cache`` 等）不计入。
    """
    before = _snapshot_repo_tree(repo_root)
    yield
    added = sorted(_snapshot_repo_tree(repo_root) - before)
    if added:
        pytest.fail(
            "测试在仓库内留下了文件（应全部写入 tmp_path）：\n"
            + "\n".join(f"  {path}" for path in added),
            pytrace=False,
        )


@pytest.fixture(scope="session")
def isolated_home(tmp_path_factory) -> Path:
    """空假家目录：子进程读不到真实 ``~/.pytexmkrc``，避免本机配置（如编译后预览）干扰测试。"""
    return tmp_path_factory.mktemp("pytexmk-test-home")


@pytest.fixture
def run_cli(repo_root, isolated_home):
    """返回启动器：在指定项目目录里跑真实 CLI，返回 CompletedProcess。

    子进程统一带 ``PYTHONPATH=<repo>/src``，不依赖当前 shell 是否已 editable 安装；
    家目录指向空临时目录，隔离真实用户级配置。
    """

    def _run(project: Path, *argv: str, timeout: int = 120) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        for _env in ("LANGUAGE", "LC_ALL", "LC_CTYPE", "LANG"):
            env.setdefault(_env, "zh_CN.UTF-8")
        env["PYTHONPATH"] = str(repo_root / "src") + os.pathsep + env.get("PYTHONPATH", "")
        # 子工具（minted/pythontex）会调用 PATH 上的 `python`：优先用跑测试的
        # 解释器目录，保证它们拿到的 Python 里装了测试依赖（如 pygments）。
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        env["HOME"] = str(isolated_home)
        env["USERPROFILE"] = str(isolated_home)
        return subprocess.run(
            [sys.executable, "-m", "pytexmk", *argv],
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    return _run


@pytest.fixture
def project_factory(tmp_path):
    """把夹具工程复制到 ``tmp_path`` 再交给 CLI，源目录永远只读。

    用法：``project = project_factory(repo_root / "tests/fixtures/projects/bibtex_cite")``；
    传 ``relocate="报告 草稿"`` 可把同一份夹具放进含中文与空格的目录，用来验证
    路径处理而不必在仓库里提交奇怪目录名。
    """

    def _make(source: Path, relocate: str | None = None) -> Path:
        target = tmp_path / (relocate or source.name)
        shutil.copytree(source, target)
        return target

    return _make


@pytest.fixture
def make_parser():
    """返回一个函数：把用户 rc 路径指向临时目录，避免读取真实 ~/.pytexmkrc。"""

    def _make(user_config_dir) -> ConfigParser:
        parser = ConfigParser()
        parser.user_config_path = user_config_dir / ".pytexmkrc"
        return parser

    return _make


@pytest.fixture
def make_plan():
    """返回一个函数：把 WorkflowState（或测试假 state）映射成 BuildPlan。

    只做字段改名与默认值兜底，不做任何业务判定——判定逻辑必须在
    ``pytexmk.core.delivery`` 里被真实执行，测试不得复制一份。
    """
    from pytexmk.core.shared.plan import BuildPlan

    def _make(state, **overrides) -> BuildPlan:
        def _read(group, name, default):
            group_obj = getattr(state, group, None)
            if group_obj is not None:
                return getattr(group_obj, name, default)
            return getattr(state, name, default)

        args = _read("context", "args", None)
        fields = {
            "project_name": (
                _read("project", "project_name", "")
                or _read("project", "output_name", "")
                or "main"
            ),
            "engine": _read("project", "compiled_program", "XeLaTeX"),
            "out_files": tuple(_read("project", "out_files", ()) or ()),
            "aux_files": tuple(_read("project", "aux_files", ()) or ()),
            "outdir": _read("project", "outdir", "Build"),
            "auxdir": _read("project", "auxdir", "Auxiliary"),
            "non_quiet": bool(_read("project", "non_quiet", False)),
            "draft": bool(getattr(args, "draft", False)),
            "force_rebuild": bool(getattr(args, "force_rebuild", False)),
            "shell_escape": _read("build", "shell_escape", "true"),
            "synctex": bool(_read("build", "synctex", True)),
            "native": bool(_read("build", "native_build", False)),
            "extra_args": tuple(_read("build", "extra_args", ()) or ()),
            "interaction": _read("build", "interaction", "") or None,
            "jobname": _read("project", "output_name", "") or None,
            "max_extra": _read("build", "max_extra_compilations", 8),
        }
        fields.update(overrides)
        return BuildPlan(**fields)

    return _make
