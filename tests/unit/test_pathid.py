"""用例：跨平台文件身份（``pathid``）。

身份键的两个不变量：
  1. **同一个文件**无论走相对路径、绝对路径还是硬链接，都必须得到同一个键；
  2. **不同文件**绝不能合并（大小写变体在大小写敏感的 Linux 上是两个文件）。

这两侧的后果不对称：漏合并只是多 stat 一次（轻微），误合并会让"源文件未变"
判断看不到真实改动（严重）。所以第 2 条要有专门用例。
"""

import os
import sys
from pathlib import Path

import pytest

from pytexmk.pathid import PathContext, file_key


def test_relative_and_absolute_path_share_key(tmp_path, monkeypatch):
    (tmp_path / "a.tex").write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert file_key("a.tex") == file_key(tmp_path / "a.tex")


def test_dotdot_segments_share_key(tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    sub.mkdir()
    (tmp_path / "a.tex").write_text("x", encoding="utf-8")
    monkeypatch.chdir(sub)
    assert file_key("../a.tex") == file_key(tmp_path / "a.tex")


def test_hardlink_shares_key(tmp_path):
    """硬链接是同一个 inode：应当收敛成一个身份（内容改动仍由 mtime/size 反映）。"""
    first = tmp_path / "a.tex"
    first.write_text("x", encoding="utf-8")
    second = tmp_path / "b.tex"
    try:
        os.link(first, second)
    except OSError:
        pytest.skip("当前平台/文件系统不支持硬链接")
    assert file_key(first) == file_key(second)


def test_distinct_files_do_not_collide(tmp_path):
    first = tmp_path / "a.tex"
    second = tmp_path / "b.tex"
    first.write_text("a", encoding="utf-8")
    second.write_text("b", encoding="utf-8")
    assert file_key(first) != file_key(second)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 默认大小写不敏感，同名文件无法共存")
def test_case_variants_are_distinct_on_case_sensitive_fs(tmp_path):
    lower = tmp_path / "a.tex"
    upper = tmp_path / "A.tex"
    lower.write_text("a", encoding="utf-8")
    try:
        upper.write_text("b", encoding="utf-8")
    except OSError:
        pytest.skip("当前文件系统大小写不敏感")
    assert file_key(lower) != file_key(upper)


def test_missing_file_falls_back_to_normalized_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    missing = tmp_path / "missing.tex"
    key = file_key(missing)
    assert key[0] == "path"
    assert key == file_key("missing.tex")
    assert key == file_key("./missing.tex")


def test_stat_result_is_reused(tmp_path):
    """调用方已经 stat 过时，传入 st 不应再触发一次系统调用（语义仍一致）。"""
    target = tmp_path / "a.tex"
    target.write_text("x", encoding="utf-8")
    st = os.stat(target)
    assert file_key(target, st) == file_key(target)


def test_path_context_relativizes_through_symlinked_root(tmp_path):
    """根是符号链接时也要能相对化（macOS /tmp → /private/tmp、Linux ~/work → /mnt）。"""
    real = tmp_path / "real"
    real.mkdir()
    (real / "main.tex").write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("当前平台不允许创建符号链接")
    ctx = PathContext(link)
    assert ctx.relative(real / "main.tex") == Path("main.tex")
    assert ctx.display(real / "main.tex") == Path("main.tex")


def test_path_context_display_falls_back_outside_root(tmp_path):
    ctx = PathContext(tmp_path)
    outside = tmp_path.parent / "elsewhere.tex"
    assert ctx.display(outside) == outside
