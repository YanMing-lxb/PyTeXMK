"""``FileMoveRemoveManager._replace`` 的失败回滚契约。

搬移 PDF 时若原子替换失败，必须回到"源文件还在原处、目标文件保持原样"，
否则一次磁盘错误就会把编译产物变成两边都没有。
"""
import re
from pathlib import Path

from pytexmk.io.file_ops import FileMoveRemoveManager


def test_replace_failure_keeps_source_and_old_dest(tmp_path, monkeypatch):
    src = tmp_path / "new.pdf"
    src.write_bytes(b"fresh-pdf")
    dest = tmp_path / "dest" / "old.pdf"
    dest.parent.mkdir()
    dest.write_bytes(b"old-pdf")

    real_replace = Path.replace

    def boom(self, target):
        if Path(target) == dest:
            raise OSError("模拟原子替换失败")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", boom)

    manager = FileMoveRemoveManager()
    assert manager._replace(src, dest, "dest/old.pdf") is False

    # 源文件必须还在，内容未变；目标维持旧内容，没有被清空
    assert src.read_bytes() == b"fresh-pdf"
    assert dest.read_bytes() == b"old-pdf"
    # 临时文件不能留在目标目录
    assert list(dest.parent.glob("*.pytexmk-*.tmp")) == []


def test_replace_success_moves_and_overwrites(tmp_path):
    src = tmp_path / "src.pdf"
    src.write_bytes(b"v2")
    dest = tmp_path / "dest.pdf"
    dest.write_bytes(b"v1")

    manager = FileMoveRemoveManager()
    assert manager._replace(src, dest, "dest.pdf") is True

    assert not src.exists()
    assert dest.read_bytes() == b"v2"


def test_same_file_is_not_moved(tmp_path):
    """outdir 与 auxdir 相同时，源与目标是同一个文件，不能删了再搬。"""
    same = tmp_path / "main.pdf"
    same.write_bytes(b"pdf")

    manager = FileMoveRemoveManager()
    assert manager._replace(same, same, "main.pdf") is False
    assert same.read_bytes() == b"pdf"


def test_move_matched_files_is_top_level_only(tmp_path):
    """同名文件在子目录里时，只搬顶层那份，不能递归覆盖。"""
    src = tmp_path / "Auxiliary"
    nested = src / "nested"
    nested.mkdir(parents=True)
    (src / "main.aux").write_text("top", encoding="utf-8")
    (src / "main.log").write_text("log", encoding="utf-8")
    (src / "keep.txt").write_text("keep", encoding="utf-8")
    (nested / "main.aux").write_text("nested", encoding="utf-8")

    dest = tmp_path / "Build"
    manager = FileMoveRemoveManager()
    moved = manager.move_matched_files(
        [re.compile(r".*\.aux$")], str(src), str(dest)
    )

    assert moved == 1
    assert (dest / "main.aux").read_text(encoding="utf-8") == "top"
    assert (nested / "main.aux").read_text(encoding="utf-8") == "nested"
    assert (src / "main.log").exists()
    assert (src / "keep.txt").exists()


def test_move_matched_files_accepts_string_patterns_and_counts_once(tmp_path):
    """字符串正则可用；一个文件命中多条规则也只搬一次。"""
    src = tmp_path / "Auxiliary"
    src.mkdir()
    (src / "main.aux").write_text("aux", encoding="utf-8")
    (src / "main.log").write_text("log", encoding="utf-8")
    (src / "main.txt").write_text("txt", encoding="utf-8")

    dest = tmp_path / "Build"
    manager = FileMoveRemoveManager()
    moved = manager.move_matched_files(
        [r".*\.aux$", r".*\.log$", r".*"], str(src), str(dest)
    )

    assert moved == 3
    assert sorted(path.name for path in dest.iterdir()) == [
        "main.aux",
        "main.log",
        "main.txt",
    ]
    assert list(src.iterdir()) == []
