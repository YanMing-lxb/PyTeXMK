"""用例：源文件枚举的语义等价（``.fls`` 解析与 ``os.walk`` 剪枝）。

这两个函数决定了"源是否变过"，误判的后果是漏编译，因此用例只守两条：
  * 同一文件的不同写法只能出现一次，产物不能混进依赖清单；
  * 独立子项目 / 隐藏目录里的 ``.tex`` 不得进入本项目。
"""

import os

import pytest

from pytexmk.core.shared.deps import (
    fls_inputs,
    iter_tex_sources,
    scan_tool_inputs,
    walk_project_tree,
)


def test_fls_inputs_dedupes_spellings_and_drops_outputs(tmp_path, monkeypatch):
    (tmp_path / "a.tex").write_text("x", encoding="utf-8")
    (tmp_path / "b.tex").write_text("y", encoding="utf-8")
    (tmp_path / "main.pdf").write_bytes(b"%PDF-1.5")
    (tmp_path / "main.fls").write_text(
        "PWD {}\nINPUT ./a.tex\nINPUT a.tex\nINPUT {}\nOUTPUT main.pdf\nINPUT missing.tex\n".format(
            tmp_path.as_posix(), (tmp_path / "b.tex").as_posix()
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    paths = fls_inputs("main", ".")
    names = sorted(path.name for path in paths)
    assert names == ["a.tex", "b.tex"]
    assert all(path.is_file() for path in paths)


@pytest.mark.skipif(not hasattr(os, "link"), reason="无硬链接支持")
def test_fls_inputs_collapses_hardlinks(tmp_path, monkeypatch):
    first = tmp_path / "a.tex"
    first.write_text("x", encoding="utf-8")
    second = tmp_path / "a_link.tex"
    try:
        os.link(first, second)
    except OSError:
        pytest.skip("当前平台/文件系统不支持硬链接")
    (tmp_path / "main.fls").write_text(
        f"PWD {tmp_path.as_posix()}\nINPUT a.tex\nINPUT a_link.tex\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    assert len(fls_inputs("main", ".")) == 1


def test_iter_tex_sources_prunes_subprojects_and_hidden_dirs(tmp_path, monkeypatch):
    (tmp_path / "main.tex").write_text("x", encoding="utf-8")
    (tmp_path / "chap").mkdir()
    (tmp_path / "chap" / "intro.tex").write_text("x", encoding="utf-8")
    (tmp_path / "Cover").mkdir()
    (tmp_path / "Cover" / ".pytexmkrc").write_text("", encoding="utf-8")
    (tmp_path / "Cover" / "cover.tex").write_text("x", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hook.tex").write_text("x", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    found = {path.as_posix() for path in iter_tex_sources("main")}
    assert found == {"main.tex", "chap/intro.tex"}


def test_iter_tex_sources_extension_matching_follows_platform_case_rules(tmp_path, monkeypatch):
    """扩展名匹配必须与旧 ``rglob("*.tex")`` 同语义：Windows 折叠、POSIX 敏感。

    POSIX 上 TeX 不会读 ``Notes.TEX``；把它当源会让 shell-escape 探测与
    “源是否变过”的快照看到无关文件。
    """
    (tmp_path / "main.tex").write_text("x", encoding="utf-8")
    (tmp_path / "Notes.TEX").write_text("x", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    found = {path.as_posix() for path in iter_tex_sources("main")}
    if os.path.normcase("Notes.TEX") == "notes.tex":
        # 大小写不敏感文件系统（Windows）：与旧 rglob 一致，收录
        assert found == {"main.tex", "Notes.TEX"}
    else:
        # 大小写敏感文件系统（Linux/macOS 默认）：不收录
        assert found == {"main.tex"}


def test_walk_project_tree_shares_pruning_and_suffix_rules(tmp_path):
    """统一遍历入口必须同时守住隐藏目录、产物目录、子项目与后缀。"""
    (tmp_path / "keep.bib").write_text("x", encoding="utf-8")
    (tmp_path / "Notes.BIB").write_text("x", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hidden.bib").write_text("x", encoding="utf-8")
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "built.bib").write_text("x", encoding="utf-8")
    (tmp_path / "Cover").mkdir()
    (tmp_path / "Cover" / ".pytexmkrc").write_text("", encoding="utf-8")
    (tmp_path / "Cover" / "cover.bib").write_text("x", encoding="utf-8")

    found = {
        path.name
        for path in walk_project_tree(
            tmp_path, suffixes=frozenset({".bib"})
        )
    }
    assert found == {"keep.bib", "Notes.BIB"}


def test_scan_tool_inputs_keeps_absolute_paths(tmp_path, monkeypatch):
    """统一遍历不能把兜底扫描的绝对路径改成相对路径。"""
    (tmp_path / "refs.bib").write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    found = scan_tool_inputs()

    assert [path.name for path in found] == ["refs.bib"]
    assert found[0].is_absolute()
