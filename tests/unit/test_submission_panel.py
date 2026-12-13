"""``-sp`` 完成面板：包信息合成一行，问题用 ``+-- [扫描解析]`` 分类头列前 5 项。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from pytexmk.cli import build as cli_build
from pytexmk.cli import pack as cli_pack
from pytexmk.core.reporting.diagnostics import LogSummary
from pytexmk.core.submission import MissingFlsError


def _make_pack(tmp_path: Path) -> Path:
    submit = tmp_path / "Submission"
    submit.mkdir(parents=True, exist_ok=True)
    pack = submit / "main-submission.zip"
    pack.write_bytes(b"x")
    return pack


def _run(
    tmp_path, monkeypatch, result, *, keep_preamble: bool = False,
    verbose: bool = False, preset: str = "default", pack_only: bool = False,
):
    from pytexmk.core import submission

    monkeypatch.chdir(tmp_path)

    def fake_build_pack(*args, on_validation_start, on_validation_round, **kwargs):
        if result.em_validation is not None:
            on_validation_start()
            for round_no, seconds in enumerate(result.em_validation.round_times, start=1):
                on_validation_round(result.em_validation.engine, round_no, seconds)
        return result

    monkeypatch.setattr(submission, "build_pack", fake_build_pack)
    args = SimpleNamespace(
        verbose=verbose,
        submission_pack=pack_only,
        force_rebuild=False,
        pdf_repair=None,
    )
    state = SimpleNamespace(
        context=SimpleNamespace(args=args),
        project=SimpleNamespace(
            project_name="main",
            outdir="Build",
            auxdir="Auxiliary",
            output_name="main",
            compiled_program="PdfLaTeX",
            index_options=None,
        ),
        build=SimpleNamespace(
            shell_escape="true",
            interaction=None,
            max_extra_compilations=8,
        ),
        submission=SimpleNamespace(
            submission_reproducible=True,
            submission_output_dir="./Submission/",
            submission_keep_preamble=keep_preamble,
            submission_preset=preset,
        ),
    )
    if not pack_only:
        monkeypatch.setattr(cli_build, "_compile", lambda *_, **__: True)
        args.submission_pack = args.force_rebuild = True
    cli_build.run(args, state)


def _compat(**overrides):
    fields = {
        "ok": True,
        "non_ascii_chars": {},
        "incompatible_packages": {},
        "char_locations": {},
        "tex_files": [],
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _result(pack: Path, **overrides):
    fields = {
        "zip_path": pack,
        "files": ["main.tex"],
        "pdf_pages": 3,
        "pdf_bytes": 1024,
        "rounds": 2,
        "sanitized": [],
        "sha256": "deadbeef",
        "log_path": pack.with_suffix(".log"),
        "compat": _compat(),
        # 产物检查的默认是“一切正常”，单个用例按需覆盖
        "fls_path": Path("Auxiliary/main.fls"),
        "stale_sources": [],
        "sanitize": True,
        "preset": "default",
        "notes_path": None,
        "warnings": [],
        "em_validation": None,
        "em_ok": True,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_panel_reports_issues_below_last_rule(tmp_path, monkeypatch, capsys):
    pack = _make_pack(tmp_path)
    result = _result(
        pack,
        compat=_compat(
            ok=False,
            non_ascii_chars={"板": 2, "式": 1},
            char_locations={"板": ["main.tex:9"], "式": ["main.tex:9"]},
            incompatible_packages={"ctex": "ctex 依赖 xeCJK/fontspec"},
        ),
    )
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "诊断日志" in out
    assert "main-submission.log" in out
    # 已净化的宏包只面板提示“无需手改”，不进红字错误清单
    assert "已在提交副本中注释，无需手改" in out
    assert "ctex:" not in out
    assert "未自动转换" not in out
    # 同一 文件:行号 的多个字符合并成一行，重复出现才写 ×N（不再显示 U+ 码）
    assert "main.tex:9  板×2 式（2 种）" in out
    assert "其余" not in out  # 合并后仅 1 项，不超过 5 行
    # 分类头给出“字符数/文件数”，块内标题带看日志的指引
    assert "+-- [扫描解析] · 2c/1f" in out
    assert "逐字位置与全部计数见诊断日志" in out
    # 体积与文件数/页数合成“包信息”一行；轮次归验证复编段，不在此行展示
    assert "包信息" in out and "个文件，PDF 3 页)" in out


def test_panel_lists_packages_as_errors_when_preamble_kept(tmp_path, monkeypatch, capsys):
    """``keep_preamble=true`` 时宏包没被注释，必须进红字清单。"""
    pack = _make_pack(tmp_path)
    result = _result(
        pack,
        compat=_compat(
            ok=False,
            incompatible_packages={"ctex": "ctex 依赖 xeCJK/fontspec"},
        ),
    )
    _run(tmp_path, monkeypatch, result, keep_preamble=True)

    out = capsys.readouterr().out
    assert "ctex: ctex 依赖" in out
    assert "已在提交副本中注释" not in out


def test_panel_has_no_error_block_when_only_packages_are_sanitized(
    tmp_path, monkeypatch, capsys
):
    """只有被自动注释的宏包时，面板不应出现“需人工修改”的红字块。"""
    pack = _make_pack(tmp_path)
    result = _result(
        pack,
        compat=_compat(ok=False, incompatible_packages={"fontspec": "pdflatex 不支持 fontspec"}),
    )
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "未自动转换" not in out
    assert "fontspec（已在提交副本中注释，无需手改）" in out


def test_panel_pack_info_marks_unknown_pages(tmp_path, monkeypatch, capsys):
    """页数解析不到时从包信息省略；不打印 ``?``。"""
    pack = _make_pack(tmp_path)
    result = _result(pack, pdf_pages=None, rounds=None)
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "包信息" in out
    assert "体积 0.00 MB (1 个文件)" in out
    assert "?" not in out


def test_panel_file_count_excludes_notes_txt(tmp_path, monkeypatch, capsys):
    """包内说明 txt 是随附 README，面板文件数不计入。"""
    from pytexmk.core.submission import SUBMISSION_NOTES_TXT

    pack = _make_pack(tmp_path)
    result = _result(pack, files=["main.tex", SUBMISSION_NOTES_TXT])
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "1 个文件" in out
    assert "2 个文件" not in out


def test_panel_stops_after_five_issues_and_points_to_log(tmp_path, monkeypatch, capsys):
    pack = _make_pack(tmp_path)
    chars = {chr(0x4E00 + i): 1 for i in range(8)}
    result = _result(pack, compat=_compat(ok=False, non_ascii_chars=chars))
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    issue_lines = [
        line for line in out.splitlines() if line.startswith("    ") and "其余" not in line
    ]
    assert len(issue_lines) == 5
    assert "其余 3 项见诊断日志" in out
    assert "+-- [扫描解析] · 8c " in out  # 全部字符都没位置信息时只报字符数


def test_cli_does_not_abort_when_pack_has_issues(tmp_path, monkeypatch, capsys):
    """有问题也只打印，不抛异常/不退出。"""
    pack = _make_pack(tmp_path)
    result = _result(pack, compat=_compat(ok=False, non_ascii_chars={"板": 1}))
    _run(tmp_path, monkeypatch, result)  # 不抛异常即通过
    assert "板" in capsys.readouterr().out


def test_panel_explains_counts_only_in_verbose(tmp_path, monkeypatch, capsys):
    """``-vb`` 才在分类头下加一行“c/f/p 是什么”。"""
    pack = _make_pack(tmp_path)
    result = _result(
        pack,
        compat=_compat(ok=False, non_ascii_chars={"板": 1}, char_locations={"板": ["main.tex:9"]}),
    )
    _run(tmp_path, monkeypatch, result)
    assert "c 字符" not in capsys.readouterr().out

    _run(tmp_path, monkeypatch, result, verbose=True)
    verbose_out = capsys.readouterr().out
    assert "计数：c 字符 / f 文件 / p 宏包" in verbose_out
    assert "main.tex:9  板 (U+677F)" in verbose_out  # 逐字符带码位


def test_panel_omits_issue_line_when_pack_is_clean(tmp_path, monkeypatch, capsys):
    pack = _make_pack(tmp_path)
    _run(tmp_path, monkeypatch, _result(pack))

    out = capsys.readouterr().out
    assert "main-submission.log" in out
    assert "扫描解析" not in out
    assert "依赖清单" not in out and "PDF 一致性" not in out


def test_panel_reports_missing_pdf_instead_of_green_pass(tmp_path, monkeypatch, capsys):
    """没有 PDF 时不能报“通过”：`.fls` 齐也不能证明包里有可核对的 PDF。"""
    pack = _make_pack(tmp_path)
    result = _result(pack, pdf_pages=None, pdf_bytes=None)
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    flat = "".join(line.strip() for line in out.splitlines())
    assert "PDF 产物" in out
    assert "未找到" in flat and "Build/main.pdf" in flat
    assert "包内不带 PDF" in flat
    assert "通过：" not in out
    assert "main-submission.zip" in out  # 仍照常出包，不中断


def test_panel_em_missing_pdf_is_neutral_when_validation_generated_pdf(
    tmp_path, monkeypatch, capsys
):
    """EM 验证已出 PDF：原工程 PDF 缺失只给中性说明，不报“建议先编译”告警。"""
    pack = _make_pack(tmp_path)
    validation = _validation(pdf_pages=28)
    result = _result(
        pack,
        preset="em",
        pdf_pages=28,
        pdf_bytes=None,
        em_validation=validation,
        em_ok=True,
    )
    _run(tmp_path, monkeypatch, result, preset="em")

    out = capsys.readouterr().out
    flat = "".join(line.strip() for line in out.splitlines())
    assert "PDF 产物" in out
    assert "源码包不附编译 PDF" in flat
    assert flat.count("28 页") == 1
    assert "建议先编译再打包" not in flat
    assert "包内不带 PDF" not in flat


def test_panel_warns_on_stale_pdf(tmp_path, monkeypatch, capsys):
    """产物检查只提示：PDF 旧于包内材料一行黄字，仍照常出包；缺 .fls 已在打包期阻断。"""
    pack = _make_pack(tmp_path)
    result = _result(
        pack,
        fls_path=Path("Auxiliary/main.fls"),
        stale_sources=["Section/en/Section1.tex"],
    )
    _run(tmp_path, monkeypatch, result)  # 不抛异常即证明未中断

    out = capsys.readouterr().out
    flat = "".join(line.strip() for line in out.splitlines())  # 折行会把词切开，先压平
    assert "依赖清单" not in out
    assert "PDF 一致性" in out
    assert "PDF 早于 1 个包内文件" in flat
    assert "main-submission.zip" in out  # 面板正常收尾，说明流程未被打断


def _validation(**overrides):
    fields = {
        "ok": True,
        "engine": "XeLaTeX",
        "pdf_pages": 3,
        "rounds": 2,
        "engine_version": "?",
        "distribution": "?",
        "undefined_refs": [],
        "undefined_citations": [],
        "missing_files": [],
        "round_times": [],
        "summary_available": True,
        "summary_errors": 0,
        "summary_warnings": 0,
        "summary_typesetting": 0,
        "warning_summary": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_panel_groups_stages_with_banners(tmp_path, monkeypatch, capsys):
    """成功面板按 投稿包处理 → 验证复编 → 投稿包已生成 三段横幅分段。"""
    pack = _make_pack(tmp_path)
    result = _result(pack, em_validation=_validation(), em_ok=True)
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert out.index("开始投稿包处理") < out.index("开始验证复编")
    assert out.index("开始验证复编") < out.index("编译结束") < out.index("投稿包已生成")
    assert "普通投稿包" in out
    # 重编形态省略主文件名 / 编译程序两行（主编译段已展示）。
    assert "main.tex" not in out
    assert "PdfLaTeX" not in out


def test_panel_pack_only_shows_main_file_and_engine(tmp_path, monkeypatch, capsys):
    """只打包形态（裸 -sp）处理段保留主文件名 / 编译程序，并标注处理类型。"""
    pack = _make_pack(tmp_path)
    result = _result(pack, em_validation=_validation(), em_ok=True)
    _run(tmp_path, monkeypatch, result, pack_only=True)

    out = capsys.readouterr().out
    assert "开始投稿包处理" in out
    assert "普通投稿包" in out
    assert "main.tex" in out
    assert "PdfLaTeX" in out


def test_panel_lists_validation_rounds_and_diagnostic_counts(tmp_path, monkeypatch, capsys):
    """编译段列逐轮 [√] 行；后处理段给警告/报错计数、日志路径与分组块。"""
    pack = _make_pack(tmp_path)
    validation = _validation(
        round_times=[2.4287, 2.3865],
        summary_warnings=3,
        summary_typesetting=0,
        summary_errors=0,
        warning_summary=LogSummary(typesetting_entries=[object()] * 3),
    )
    result = _result(pack, em_validation=validation, em_ok=True)
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "运行 1 次 XeLaTeX 成功" in out
    assert "2.4287s" in out
    assert "运行 2 次 XeLaTeX 成功" in out
    assert "2.3865s" in out
    assert "警告问题" in out and "3 个" in out
    assert "报错问题" in out and "0 个" in out
    assert "诊断日志" in out
    assert out.index("运行 2 次 XeLaTeX 成功") < out.index("编译结束")
    assert "另有 3 条排版提示" not in out

    _run(tmp_path, monkeypatch, result, verbose=True)
    out = capsys.readouterr().out
    assert out.index("另有 3 条排版提示") < out.index("诊断日志")


def test_panel_marks_incomplete_validation_diagnostics(tmp_path, monkeypatch, capsys):
    """验证复编日志不可用时，面板必须显式标注，不能看起来像零警告。"""
    pack = _make_pack(tmp_path)
    validation = _validation(
        summary_available=False,
        warning_summary=LogSummary(
            available=False,
            source="unavailable",
            diagnostics_complete=False,
        ),
    )
    result = _result(pack, em_validation=validation, em_ok=True)
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "诊断状态" in out
    assert "诊断不完整" in out
    assert "警告问题" not in out


def test_em_panel_banner_marks_em_preset(tmp_path, monkeypatch, capsys):
    """em 预设横幅与处理类型显式标注 EM 投稿包，与 default 归档包区分。"""
    pack = _make_pack(tmp_path)
    result = _result(pack, em_validation=_validation(), em_ok=True)
    _run(tmp_path, monkeypatch, result, preset="em")

    out = capsys.readouterr().out
    assert "EM 投稿包已生成" in out
    assert "EM 投稿包" in out


def test_validation_citation_warning_is_only_shown_once(tmp_path, monkeypatch, capsys):
    pack = _make_pack(tmp_path)
    validation = _validation(undefined_citations=["missing-key"])
    result = _result(
        pack,
        em_validation=validation,
        warnings=["未定义文献引用: missing-key", "bibtex 未解析 1 条文献"],
    )
    _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert out.count("missing-key") == 1
    assert "bibtex 未解析 1 条文献" in out


def test_validation_failure_panel_single_failure_block(tmp_path, monkeypatch, capsys):
    """验证失败面板收拢为单个 ``+-- [失败]`` 块，信息以 KV 行列出。"""
    pack = _make_pack(tmp_path)
    validation = _validation(
        ok=False,
        error="编译进程退出码 5",
        missing_files=["figs/chart.png"],
        undefined_citations=["missing-key"],
    )
    result = _result(pack, em_validation=validation, em_ok=False, notes_path=None)

    with pytest.raises(SystemExit):
        _run(tmp_path, monkeypatch, result)

    out = capsys.readouterr().out
    assert "+-- [失败]" in out
    assert "+-- [失败阶段]" not in out
    assert "+-- [缺失项/定位信息]" not in out
    assert "编译进程退出码 5" in out
    assert "figs/chart.png" in out


def test_missing_fls_panel_single_failure_block(tmp_path, monkeypatch, capsys):
    """缺 .fls 阻断面板收拢为单个 ``+-- [失败]`` 块，并给出可执行命令建议。"""
    from pytexmk.core import submission

    def _raise(*_a, **_k):
        raise MissingFlsError(
            ".fls 未覆盖当前主文件",
            main_file=tmp_path / "main.tex",
            fls_path=tmp_path / "Auxiliary/main.fls",
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(submission, "build_pack", _raise)
    state = SimpleNamespace(
        project=SimpleNamespace(
            project_name="main",
            outdir="Build",
            auxdir="Auxiliary",
            output_name="main",
            compiled_program="XeLaTeX",
            index_options=None,
        ),
        build=SimpleNamespace(
            shell_escape="true",
            interaction=None,
            max_extra_compilations=8,
        ),
        submission=SimpleNamespace(
            submission_reproducible=True,
            submission_output_dir="./Submission/",
            submission_keep_preamble=False,
            submission_preset="default",
        ),
    )

    with pytest.raises(SystemExit):
        cli_pack.run_submission_pack(SimpleNamespace(verbose=False), state)

    out = capsys.readouterr().out
    assert "+-- [失败]" in out
    assert "+-- [失败阶段]" not in out
    assert "+-- [缺失项/定位信息]" not in out
    assert "pytexmk -f main.tex" in out
