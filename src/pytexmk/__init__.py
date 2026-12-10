"""PyTeXMK 入口模块：版本快速路径与惰性公共 API。

``import pytexmk`` 不应拉起 rich / argparse / pypdf 等重依赖，因此包级只做惰性转发
（见 ``__getattr__``）；``--version`` 在导入 CLI 之前直接返回，真正的 CLI 在
``pytexmk.cli`` 下。
"""

import sys


def main() -> None:
    """CLI 入口（`pytexmk:main`）：版本快速路径 + 延迟加载 cli 子包。"""
    from .base.version import is_version_request, print_version

    if is_version_request(sys.argv):
        print_version()
        return

    # Python 3.15：版本快速路径之后再开启惰性导入，避免为 `-h`/普通命令
    # 一次性加载 rich、argparse 与全部 CLI 依赖；`--version` 已在上面返回，
    # 不会受该进程级开关影响。
    sys.set_lazy_imports("all")

    from .cli.__main__ import main as cli_main

    cli_main()


def __getattr__(name: str):
    """包级惰性导出：`pytexmk.cli_args` 在首次访问时才真正 import。

    子模块本身就是惰性的（`from .cli import ...` 才会加载），因此这里只做一层转发；
    好处是 `import pytexmk` 不会拉起 rich / pypdf / argparse 等重依赖。
    """
    if name == "cli_workflow":
        import importlib

        return importlib.import_module(".cli.workflow", __name__)
    if name in {"cli_args", "workflow", "__main__"}:
        import importlib

        return importlib.import_module(f".cli.{name}", __name__)
    raise AttributeError(f"{__name__!r} has no attribute {name!r}")
