"""子项目发现排除规则/层深，以及显式同步时保留手写条目与次序。"""
from pytexmk.cli.panel import print_subproject_panel
from pytexmk.core.project.subproject_scan import _detect_main
from pytexmk.core.project.subprojects import (
    SubprojectEntry,
    discover_subprojects,
    merge_entries,
    write_subprojects_to_rc,
)


def _scan_config(depth=3):
    return {
        "project_scan": {"depth": depth, "exclude": []},
        "folder": {"outdir": "./Build/", "auxdir": "./Auxiliary/"},
    }


def _write_main(root, rel, text="\\documentclass{article}\n"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _pairs(entries):
    return [(entry.label, entry.rel) for entry in entries]


def test_discover_excludes_pictures_and_hits_main(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "chap1/main.tex")
    _write_main(root, "Pictures/deco.tex")  # 即使含主 tex 也应被排除

    assert _pairs(discover_subprojects(root, _scan_config(depth=3))) == [
        ("chap1", "chap1")
    ]


def test_discover_excludes_language_dep_and_build_dirs(tmp_path):
    """第三方依赖与各语言构建产物目录不被当成子项目（即使内含主 tex）。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "paper/main.tex")
    excluded = (
        "vendor", "third_party", "extern", "external", "bower_components",
        "jspm_packages", "pods", "carthage", "lua_modules", "__pypackages__",
        "target", "obj", "packages", "artifacts", "CMakeFiles",
        "meson-build", "meson-private", "build-aux", "autom4te.cache",
        "dist-newstyle", "wheels", "wheelhouse", "htmlcov",
        "cache", "caches", "logs", "log", "renv", "packrat",
    )
    for name in excluded:
        _write_main(root, f"{name}/main.tex")

    assert _pairs(discover_subprojects(root, _scan_config(depth=3))) == [
        ("paper", "paper")
    ]


def test_discover_depth1_no_drill_into_hit_subdir(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    # 命中层子项目内部更深层的子项目：命中后不下钻（任何 depth 都应如此）
    _write_main(root, "subA/main.tex")
    _write_main(root, "subA/nested/other.tex")
    # 需 >depth 次递归才能触达的子项目：depth=1 时不下钻、不命中
    _write_main(root, "aaa/bbb/ccc/deep.tex")

    assert _pairs(discover_subprojects(root, _scan_config(depth=1))) == [
        ("subA", "subA")
    ]
    # 放宽 depth=3 时能下钻命中，且 subA 命中后仍不下钻其 nested
    assert _pairs(discover_subprojects(root, _scan_config(depth=3))) == [
        ("ccc", "aaa/bbb/ccc"),
        ("subA", "subA"),
    ]


def test_discover_depth1_reaches_level2_but_not_level3(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    # depth 下钻层数=1 时检查到 level=depth+1=2：level2 子项目应命中；
    # level3（a/m/n）超出检查范围，不识别（贴合原始递归语义）。
    _write_main(root, "a/b/x.tex")       # level2 → 命中
    _write_main(root, "a/m/n/deep.tex")  # level3 → 不命中

    assert _pairs(discover_subprojects(root, _scan_config(depth=1))) == [
        ("b", "a/b")
    ]


def test_discover_sorted_results(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "b/main.tex")
    _write_main(root, "a/main.tex")

    assert _pairs(discover_subprojects(root, _scan_config(depth=3))) == [
        ("a", "a"),
        ("b", "b"),
    ]


def _sample_rc() -> str:
    return (
        "# file header comment\n"
        'owner = "me"\n'
        "\n"
        "[project_scan]\n"
        "depth = 2\n"
        "exclude = []\n"
        'keep_key = "untouched"\n'
        "\n"
        "[subprojects]\n"
        "# handwritten by user\n"
        '"manual" = "legacy/path"\n'
        "# interior comment\n"
        '"alpha" = "x"\n'
        "\n"
        "[other_section]\n"
        'keep = "this"\n'
        "# trailing comment\n"
    )


def test_write_subprojects_idempotent_and_sections_preserved(tmp_path):
    rc = tmp_path / ".pytexmkrc"
    rc.write_text(_sample_rc(), encoding="utf-8")

    entries = [SubprojectEntry("chap1", "chap1"), SubprojectEntry("b", "b")]

    assert write_subprojects_to_rc(rc, entries) is True
    text = rc.read_text(encoding="utf-8")

    # 托管块整体替换 [subprojects]，但段内注释保留
    assert "[subprojects]\n" in text
    assert "# 子项目清单（由 pytexmk -ls 维护）：标签 = 相对路径\n" in text
    assert 'chap1 = "chap1"\n' in text and 'b = "b"\n' in text
    # 旧条目指向的路径已不存在：条目淘汰，但用户注释不删
    assert '"manual" = "legacy/path"' not in text
    assert '"alpha" = "x"' not in text
    assert "interior comment" in text and "handwritten" in text

    # [project_scan] 段逐字节不变
    assert '[project_scan]\ndepth = 2\nexclude = []\nkeep_key = "untouched"\n' in text

    # 块外片外注释与其它段逐字节不变
    assert text.startswith('# file header comment\nowner = "me"\n\n')
    assert '[other_section]\nkeep = "this"\n# trailing comment\n' in text

    # 幂等：同输入重复写回结果逐字节一致
    first = rc.read_text(encoding="utf-8")
    assert write_subprojects_to_rc(rc, entries) is True
    assert rc.read_text(encoding="utf-8") == first


def test_write_subprojects_returns_false_on_write_error(monkeypatch, tmp_path):
    """配置只读/被占用时返回 False，让 CLI 以 4 退出而不是抛 traceback。"""
    rc = tmp_path / ".pytexmkrc"
    rc.write_text("[subprojects]\n", encoding="utf-8")

    def _fail(*_args, **_kwargs):
        raise OSError("read-only")

    monkeypatch.setattr("pytexmk.core.project.subproject_merge.atomic_write_text", _fail)
    assert write_subprojects_to_rc(rc, []) is False


def test_write_subprojects_missing_rc_returns_false(tmp_path):
    missing = tmp_path / "no_such" / ".pytexmkrc"
    assert write_subprojects_to_rc(missing, [SubprojectEntry("a", "a")]) is False
    assert not missing.exists()


def test_write_subprojects_drops_manual_alias_without_main(tmp_path):
    """手写别名指向空目录（目录内无主 .tex）时自动清理，不再写回 rc。"""
    manual = tmp_path / "manual_dir"
    manual.mkdir()
    rc = tmp_path / ".pytexmkrc"
    rc.write_text(
        '[subprojects]\n"manual" = "manual_dir"\n',
        encoding="utf-8",
    )
    assert write_subprojects_to_rc(rc, [SubprojectEntry("auto", "auto")]) is True
    text = rc.read_text(encoding="utf-8")
    assert '"manual" = "manual_dir"' not in text
    assert 'auto = "auto"' in text


def test_write_subprojects_keeps_manual_alias_with_main(tmp_path):
    """手写别名指向含主 .tex 的目录时保留原样。"""
    manual = tmp_path / "manual_dir"
    manual.mkdir()
    (manual / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    rc = tmp_path / ".pytexmkrc"
    rc.write_text(
        '[subprojects]\n"manual" = "manual_dir"\n',
        encoding="utf-8",
    )
    assert write_subprojects_to_rc(rc, []) is True
    text = rc.read_text(encoding="utf-8")
    assert '"manual" = "manual_dir"' in text


def test_write_subprojects_accepts_header_comment(tmp_path):
    """`[subprojects] # 手写说明` 是合法 TOML，同步后不能出现第二个同名表。"""
    (tmp_path / "manual").mkdir()
    (tmp_path / "manual" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text(
        '[subprojects]  # hand note\nalias = "manual"\n',
        encoding="utf-8",
    )

    assert write_subprojects_to_rc(rc, []) is True
    text = rc.read_text(encoding="utf-8")
    assert text.count("[subprojects]") == 1
    assert "[subprojects]  # hand note" in text
    assert 'alias = "manual"' in text


def test_write_subprojects_prefers_manual_alias_over_same_discovered_dir(tmp_path):
    """手写别名指向自动发现的目录时，保留别名并去掉同路径自动项，避免双编译。"""
    (tmp_path / "chap1").mkdir()
    (tmp_path / "chap1" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text('[subprojects]\nalias = "chap1"\n', encoding="utf-8")

    assert write_subprojects_to_rc(rc, [SubprojectEntry("chap1", "chap1")]) is True
    text = rc.read_text(encoding="utf-8")
    assert 'alias = "chap1"' in text
    assert "\nchap1 = " not in text
    assert write_subprojects_to_rc(rc, [SubprojectEntry("chap1", "chap1")]) is True
    assert rc.read_text(encoding="utf-8") == text


def test_write_subprojects_dedupes_same_dir_with_dot_slash(tmp_path):
    """`./chap1` 与 `chap1` 是同一目录，不能同时保留。"""
    (tmp_path / "chap1").mkdir()
    (tmp_path / "chap1" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text('[subprojects]\nalias = "./chap1"\n', encoding="utf-8")

    assert write_subprojects_to_rc(rc, [SubprojectEntry("chap1", "chap1")]) is True
    text = rc.read_text(encoding="utf-8")
    assert 'alias = "./chap1"' in text
    assert "\nchap1 = " not in text
    assert write_subprojects_to_rc(rc, [SubprojectEntry("chap1", "chap1")]) is True
    assert rc.read_text(encoding="utf-8") == text


def test_write_subprojects_preserves_inline_comment_and_quoted_key(tmp_path):
    """手写行的行尾注释、含等号的引号键都要原样保留。"""
    (tmp_path / "manual").mkdir()
    (tmp_path / "manual" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text(
        '[subprojects]\n"alias=x" = "manual"  # keep me\n',
        encoding="utf-8",
    )

    assert write_subprojects_to_rc(rc, []) is True
    text = rc.read_text(encoding="utf-8")
    assert '"alias=x" = "manual"  # keep me' in text


def test_write_subprojects_preserves_order_and_raw_key_style(tmp_path):
    """手写条目与自动条目都按原次序保留，裸键不补引号。"""
    for name in ("a", "b", "manual"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tex").write_text(
            "\\documentclass{article}\n", encoding="utf-8"
        )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text(
        "[subprojects]\n"
        '# keep alias first\n'
        'alias = "manual"\n'
        '"b" = "b"\n'
        'a = "a"\n',
        encoding="utf-8",
    )

    # 扫描结果按名称排序：a、b；但写回后必须保持 alias、b、a 的原次序
    assert write_subprojects_to_rc(rc, [SubprojectEntry("a", "a"), SubprojectEntry("b", "b")]) is True
    text = rc.read_text(encoding="utf-8")
    order = [
        line.split("=")[0].strip().strip('"')
        for line in text.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    ]
    assert order == ["alias", "b", "a"]
    assert 'alias = "manual"' in text
    assert '"b" = "b"' in text
    assert 'a = "a"' in text
    assert "# keep alias first" in text


def test_write_subprojects_appends_new_entries_in_scan_order(tmp_path):
    """新发现的项目追加在末尾，不插队、不重排已有条目。"""
    for name in ("a", "b", "manual"):
        (tmp_path / name).mkdir()
    (tmp_path / "manual" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text('[subprojects]\nalias = "manual"\n', encoding="utf-8")

    assert write_subprojects_to_rc(rc, [SubprojectEntry("a", "a"), SubprojectEntry("b", "b")]) is True
    text = rc.read_text(encoding="utf-8")
    assert text.count("alias") == 1
    assert text.index('alias = "manual"') < text.index('a = "a"')
    assert text.index('a = "a"') < text.index('b = "b"')


# --------------------------------------------------------------- 标签分配规则
def test_label_collision_adds_parent_prefix(tmp_path):
    """两个目录叶子同名时，用紧邻父目录名消歧成 ``父_叶``。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "Cover/Initial/Cover_Letter.tex")
    _write_main(root, "Review/Initial/other.tex")

    entries = discover_subprojects(root, _scan_config(depth=3))
    pairs = {entry.rel: entry.label for entry in entries}
    assert pairs["Cover/Initial"] == "Cover_Initial"
    assert pairs["Review/Initial"] == "Review_Initial"


def test_label_non_bare_leaf_falls_back_to_rel(tmp_path):
    """叶子名含 TOML 裸键不接受的字符时，标签退回完整相对路径。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "draft/v2.1/main.tex")

    entries = discover_subprojects(root, _scan_config(depth=3))
    assert [(e.label, e.rel) for e in entries] == [("draft/v2.1", "draft/v2.1")]


def test_detect_main_single_ambiguous_and_none(tmp_path):
    """单候选记主文件且不歧义；多候选取排序首个并标歧义；无候选返回 None。"""
    d = tmp_path / "d"
    d.mkdir()
    assert _detect_main(d, []) == (None, False, [])

    (d / "a.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    assert _detect_main(d, ["a.tex"]) == ("a", False, ["a"])

    (d / "b.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    assert _detect_main(d, ["a.tex", "b.tex"]) == ("a", True, ["a", "b"])


def test_discover_records_main_and_ambiguous_flag(tmp_path):
    """扫描条目携带主文件 stem 与歧义标记。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "Review/main.tex")
    (root / "Review" / "other.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )

    entries = discover_subprojects(root, _scan_config(depth=3))
    assert len(entries) == 1
    assert entries[0].main == "main"
    assert entries[0].ambiguous is True


def test_print_panel_shows_label_main_and_example(tmp_path, capsys):
    """面板输出包含标签、主文件与编译示例。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "Review/main.tex")

    entries = discover_subprojects(root, _scan_config())
    print_subproject_panel(entries, config=_scan_config())

    out = capsys.readouterr().out
    assert "Review" in out
    assert "main.tex" in out
    assert "-s Review" in out


# --------------------------------------------------------------- W1 magic root
def test_detect_main_follows_magic_root(tmp_path):
    """`% !TEX root` 指向的同目录文件识别为主文件。"""
    d = tmp_path / "d"
    d.mkdir()
    (d / "body.tex").write_text("% !TEX root = main.tex\n", encoding="utf-8")
    (d / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")

    main, ambiguous, candidates = _detect_main(d, ["body.tex", "main.tex"])
    assert main == "main"
    assert ambiguous is False
    assert candidates == ["main"]


# ----------------------------------------------------- W3 多级父目录消歧
def test_label_multi_level_disambiguation(tmp_path):
    """紧邻父目录仍撞名时，逐级向上补祖父目录前缀。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "x/p/Initial/a.tex")
    _write_main(root, "y/p/Initial/b.tex")

    pairs = {e.rel: e.label for e in discover_subprojects(root, _scan_config(depth=3))}
    assert pairs["x/p/Initial"] == "x_p_Initial"
    assert pairs["y/p/Initial"] == "y_p_Initial"


# ----------------------------------------------------------- W4 排除规范化
def test_exclude_normalizes_case_and_glob(tmp_path):
    """exclude 目录名大小写不敏感，`*`/前导点与路径成分按 basename 规范化。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "Keep/main.tex")
    _write_main(root, "Build/artifact.tex")
    _write_main(root, "Sub/Build/inner.tex")

    config = _scan_config()
    config["project_scan"]["exclude"] = ["*Build", "./sub/build"]
    pairs = {e.rel: e.label for e in discover_subprojects(root, config)}
    assert "Keep" in pairs
    assert "Build" not in pairs
    assert "Sub/Build" not in pairs


# ----------------------------------------------------- W5 内联表 main 往返
def test_write_back_persists_main_in_inline_table(tmp_path):
    """识别到主文件的条目以行内表持久化 main，二次写回幂等。"""
    (tmp_path / "Review").mkdir()
    (tmp_path / "Review" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text("[subprojects]\n", encoding="utf-8")

    entries = [
        SubprojectEntry(
            label="Review", rel="Review", main="main",
            ambiguous=False, candidates=["main"], manual=False,
        )
    ]
    assert write_subprojects_to_rc(rc, entries) is True
    text = rc.read_text(encoding="utf-8")
    assert 'Review = { path = "Review", main = "main" }' in text

    first = rc.read_text(encoding="utf-8")
    assert write_subprojects_to_rc(rc, entries) is True
    assert rc.read_text(encoding="utf-8") == first


def test_flat_manual_entry_upgraded_to_inline_table(tmp_path):
    """扁平行手写条目附带扫描主文件后，一次升级为内联表；注释保留。"""
    (tmp_path / "manual").mkdir()
    (tmp_path / "manual" / "main.tex").write_text(
        "\\documentclass{article}\n", encoding="utf-8"
    )
    rc = tmp_path / ".pytexmkrc"
    rc.write_text('[subprojects]\nalias = "manual"  # keep me\n', encoding="utf-8")

    entries = [
        SubprojectEntry(
            label="manual", rel="manual", main="main",
            ambiguous=False, candidates=["main"], manual=False,
        )
    ]
    assert write_subprojects_to_rc(rc, entries) is True
    text = rc.read_text(encoding="utf-8")
    assert 'alias = { path = "manual", main = "main" }  # keep me' in text


def _manual_entry(name: str, path: str, main: str | None = None) -> dict:
    return {
        "name": name,
        "path": path,
        "main": main,
        "orig_path": path,
        "raw_key": None,
        "raw_line": None,
        "comment": "",
        "index": None,
    }


def test_merge_drops_invalid_manual_entries(tmp_path):
    """目录无主文件、路径不存在的手写条目自动淘汰；命中扫描结果的保留。"""
    root = tmp_path / "root"
    root.mkdir()
    _write_main(root, "chap1/main.tex")
    (root / "empty_dir").mkdir()

    discovered = [
        SubprojectEntry(
            label="chap1", rel="chap1", main="main",
            ambiguous=False, candidates=["main"], manual=False,
        )
    ]
    existing = [
        _manual_entry("chap1", "chap1"),
        _manual_entry("empty", "empty_dir"),
        _manual_entry("gone", "no_such_dir"),
    ]
    merged, stats = merge_entries(root, discovered, existing)

    assert [item["name"] for item in merged] == ["chap1"]
    assert stats["dropped"] == 2
    assert stats["dropped_entries"] == [
        ("empty", "empty_dir"),
        ("gone", "no_such_dir"),
    ]


def test_panel_renders_badges_without_markup_leak(tmp_path, capsys):
    """徽标分段渲染不泄漏 `[style]` 标签；rc 按相对路径显示，示例选可编译条目。"""
    root = tmp_path / "root"
    root.mkdir()
    merged = [
        {"name": "Review", "path": "Review", "main": "main",
         "ambiguous": False, "candidates": [], "manual": True},
        {"name": "Initial", "path": "Cover/Initial", "main": "Cover_Letter",
         "ambiguous": False, "candidates": [], "manual": False},
    ]
    print_subproject_panel(
        merged,
        config={},
        stats={
            "added_auto": 1,
            "kept_manual": 1,
            "dropped": 1,
            "dropped_entries": [("Cover", "Cover")],
        },
        rc_path=root / ".pytexmkrc",
        root=root,
    )
    out = capsys.readouterr().out

    assert "[green]" not in out
    assert "[cyan]" not in out
    assert "[yellow]" not in out
    assert ".pytexmkrc" in out
    assert str(root) not in out
    assert "pytexmk -s Review" in out
    assert "已清理 1 个无效子项目别名: Cover (Cover)" in out
