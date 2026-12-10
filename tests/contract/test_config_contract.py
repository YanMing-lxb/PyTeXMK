"""INV-2：配置文件的生成与写回契约。

``-i`` / ``-iu`` 的模板内容、``-ls`` 写回的 ``[subprojects]`` 段与面板输出全部钉住。
配置格式一旦漂移，用户仓库里的 ``.pytexmkrc`` 就会失配，属最高优先级红线。
"""

from __future__ import annotations

TEX = "\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}\n"


def test_init_project_config_bytes(cli, golden):
    result = cli.run("-i")
    assert result.code == 0

    rc = (cli.project / ".pytexmkrc").read_text(encoding="utf-8")
    golden("init_project_rc.toml", rc)
    golden("init_project_panel.txt", cli.normalize(result.text))


def test_init_user_config_bytes(cli, golden):
    result = cli.run("-iu")
    assert result.code == 0

    rc = (cli.home / ".pytexmkrc").read_text(encoding="utf-8")
    golden("init_user_rc.toml", rc)


def test_list_subprojects_writes_rc(cli, golden):
    cli.write("main.tex", TEX)
    for name in ("chap1", "chap2"):
        cli.write(f"{name}/main.tex", TEX)

    result = cli.run("-ls")
    assert result.code == 0

    rc = (cli.project / ".pytexmkrc").read_text(encoding="utf-8")
    golden("list_subprojects_rc.toml", rc)
    golden("list_subprojects_panel.txt", cli.normalize(result.text))


def test_list_subprojects_is_idempotent(cli):
    """重复 ``-ls`` 不得改动已有 ``[subprojects]`` 段（保手写别名的前提）。"""
    cli.write("main.tex", TEX)
    cli.write("chap1/main.tex", TEX)

    assert cli.run("-ls").code == 0
    first = (cli.project / ".pytexmkrc").read_text(encoding="utf-8")

    assert cli.run("-ls").code == 0
    second = (cli.project / ".pytexmkrc").read_text(encoding="utf-8")

    assert first == second
