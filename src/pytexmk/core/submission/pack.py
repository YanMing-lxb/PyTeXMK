"""投稿包编排与落盘：暂存、清单、诊断日志、ZIP 写入，默认包与 EM 包入口。"""

import hashlib
import shutil
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ...base.i18n import set_language
from ..plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from .collect import (
    _engine_mismatch_warning,
    _fls_files,
    _is_excluded_submission_path,
    _locate_build_file,
    _pdf_summary,
    _read_rounds,
    _require_fls,
    _stale_sources,
)
from .compat import CompatReport, sanitize_preamble, scan_compat
from .em import (
    EM_PRESET,
    EmEntry,
    EmPackError,
    _build_em_guide,
    _em_candidates,
    _em_classify,
    _em_collect_artifacts,
    _em_dedupe,
    _em_detect_backends,
    _em_flatten,
    _em_order_entries,
    _em_rewrite_tex,
    _em_scan_static,
    _invalid_flat_name,
    _rel_posix,
)
from .verify import (
    EmValidation,
    _diagnostic_log_text,
    _em_diagnostic_text,
    _manifest_checklist,
    _run_validation,
    _sanitize_manifest_lines,
    _validation_warning_items,
    _write_diagnostic_log,
)

_ = set_language("submission")


SUBMISSION_NOTES_TXT = "pytexmk-submission-notes.txt"


def count_submission_files(files: Iterable[str]) -> int:
    """面板入包文件计数：包内说明 txt 是随附 README，不计入投稿文件数。"""
    return sum(1 for name in files if name != SUBMISSION_NOTES_TXT)


@dataclass
class PackResult:
    """投稿包生成结果。"""

    zip_path: Path
    files: list[str]
    compat: CompatReport
    pdf_pages: int | None = None
    pdf_bytes: int | None = None
    sha256: str = ""
    rounds: int | None = None
    #: 本次是否对导言区做净化（决定“不兼容宏包”算已处理还是需手改）
    sanitize: bool = False
    #: 导言区被注释/补丁的命令
    sanitized: list[str] = field(default_factory=list)
    #: 应存在的 ``.fls`` 路径（硬前置校验通过后写入）
    fls_path: Path | None = None
    #: 比 PDF 新的入包源文件（相对项目根）；空表示 PDF 不旧于源码
    stale_sources: list[str] = field(default_factory=list)
    #: 详细信息日志（与 zip 同目录，不进包）
    log_path: Path | None = None
    #: EM 上传指南（包外 Markdown，与 zip 同目录；默认包说明仍在包内）
    notes_path: Path | None = None
    # ── EM（Editorial Manager）平铺包专用 ──────────────────────────
    #: 打包预设：``default`` 或 ``em``
    preset: str = "default"
    #: EM 指南逐文件条目（dict：file/type/purpose/order）
    em_entries: list[dict] = field(default_factory=list)
    #: 候选 ZIP 本机编译验证结果；非 EM 模式为 None
    em_validation: EmValidation | None = None
    #: EM 验证是否通过；默认模式恒为 True
    em_ok: bool = True
    #: 打包/验证阶段的告警与未能自动解析的动态路径（文件:行号）
    warnings: list[str] = field(default_factory=list)


def _build_manifest(
    *,
    project_name: str,
    sanitize: bool,
    sanitized: list[str],
    compat: CompatReport,
) -> str:
    """生成包内 ``pytexmk-submission-notes.txt`` 的全文。"""
    lines = _manifest_header(project_name, sanitize)
    if sanitized:
        lines.extend(_sanitize_manifest_lines(sanitized))
    if not compat.ok:
        lines.extend(_compat_manifest_lines(compat, sanitize))
    lines.extend(_manifest_checklist())
    return "\n".join(lines) + "\n"


def _manifest_header(project_name: str, sanitize: bool) -> list[str]:
    """说明文件的表头。"""
    return [
        _("# PyTeXMK 投稿包说明"),
        f"# {_('项目')}: {project_name}",
        f"# {_('字符处理')}: {_('仅报告，未自动转换（正文保持原样）')}",
        f"# {_('导言区净化')}: {_('是') if sanitize else _('否')}",
        "",
    ]


def _compat_manifest_lines(compat: CompatReport, sanitize: bool) -> list[str]:
    """pdflatex 兼容性警告：非 ASCII 字符与不兼容宏包（包内不附逐处位置，位置在本地日志）。

    ``sanitize=True`` 时宏包已由导言区净化注释，只需说明、不需手改。
    """
    lines = [_("## pdflatex 兼容性警告")]
    if compat.non_ascii_chars:
        lines.append(_("- 以下非 ASCII 字符在提交副本里保持原样，pdflatex 无法处理，需手工改："))
        for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: -kv[1]):
            lines.append(f"- {_('非 ASCII 字符')} {char} (U+{ord(char):04X}) × {count}")
    if compat.incompatible_packages:
        if sanitize:
            lines.append(_("- 以下不兼容宏包已在提交副本中注释，无需手工处理："))
        else:
            lines.append(_("- 以下不兼容宏包仍留在提交副本里，pdflatex 无法编译，需手工处理："))
        for package, reason in compat.incompatible_packages.items():
            lines.append(f"- {_('不兼容宏包')} {package}: {reason}")
    lines.append("")
    return lines


def _write_zip(staging: Path, staged: list[str], zip_path: Path, *, reproducible: bool) -> None:
    """把暂存目录打成 zip（先写 ``.zip.tmp`` 再原子替换）。

    ``reproducible=False`` 时使用源文件的修改时间。旧实现两个分支都落回
    ``ZipInfo`` 的默认 1980-01-01，开关等于没生效；现在关闭可复现才真的写入
    时间戳，开启时仍固定时间并按名称排序，保证同一内容两次打包哈希一致。
    """
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(set(staged)):
                info = zipfile.ZipInfo(name)
                if reproducible:
                    info.date_time = (1980, 1, 1, 0, 0, 0)  # 固定时间戳，便于复现
                else:
                    info.date_time = _zip_date_time(staging / name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with zf.open(info, "w") as dest, (staging / name).open("rb") as src:
                    shutil.copyfileobj(src, dest)
        tmp_zip.replace(zip_path)
    finally:
        tmp_zip.unlink(missing_ok=True)


def _zip_date_time(path: Path) -> tuple[int, int, int, int, int, int]:
    """文件的本地修改时间 → ZIP 可接受的时间戳（1980–2107，偶数秒）。"""
    try:
        stamp = time.localtime(path.stat().st_mtime)[:6]
    except OSError:
        return (1980, 1, 1, 0, 0, 0)
    year, month, day, hour, minute, second = stamp
    if year < 1980:
        return (1980, 1, 1, 0, 0, 0)
    if year > 2107:
        return (2107, 12, 31, 23, 59, 58)
    # ZIP 的 DOS 时间字段只保存 2 秒精度；先截断，读回时才不会出现 1 秒偏差。
    return (year, month, day, hour, minute, second - second % 2)


@dataclass
class _SubmissionStager:
    """把候选文件写入 staging，并按配置净化导言区。

    字符一律原样复制：``-sp`` 只负责报告 pdflatex 处理不了的内容，
    不再自动改写正文。
    """

    root: Path
    staging: Path
    sanitize: bool
    staged: list[str] = field(default_factory=list)
    sanitized: list[str] = field(default_factory=list)

    def stage_candidate(self, source: Path) -> None:
        """按后缀处理一个 ``.fls``/fallback 候选；默认打包路径不收录编译产物 ``.bbl``。"""
        try:
            relative = source.relative_to(self.root)
        except ValueError:
            return
        suffix = source.suffix.lower()
        if suffix == ".bbl":
            return

        target = self.staging / relative
        if suffix == ".tex" and self.sanitize:
            self._stage_tex(source, target, relative.as_posix())
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.copy(target, preserve_metadata=True)
        self.staged.append(relative.as_posix())

    def _stage_tex(self, source: Path, target: Path, relative: str) -> None:
        """按需净化导言区；没有改动就按字节复制，避免 CRLF/编码被顺手改掉。"""
        text = source.read_text(encoding="utf-8", errors="replace")
        cleaned, notes = sanitize_preamble(text)
        if not notes:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.copy(target, preserve_metadata=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(cleaned, encoding="utf-8")
        self.sanitized.extend(f"{relative}: {note}" for note in notes)

    def stage_bib(self, referenced: Iterable[Path], warnings: list[str]) -> None:
        """补入被当前主稿引用的 ``.bib``；未引用的数据库告警后排除出包。

        来源有二：``.fls`` 候选阶段已收的（按 ``staged`` 去重），以及静态扫描
        ``\\bibliography``/``\\addbibresource`` 解析出的库。既不在 ``.fls``、也未被
        正文引用的 ``.bib``（另一稿件或废弃库）不打入 ZIP，只在 ``warnings`` 点名。
        """
        seen = set(self.staged)
        referenced_resolved = {path.resolve() for path in referenced}
        for bib in sorted(self.root.rglob("*.bib")):
            try:
                relative = bib.relative_to(self.root)
            except ValueError:
                continue
            if _is_excluded_submission_path(relative):
                continue
            name = relative.as_posix()
            if name in seen:
                continue
            if bib.resolve() not in referenced_resolved:
                warnings.append(_("未被当前主稿引用，未打入投稿包: ") + name)
                continue
            target = self.staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            bib.copy(target, preserve_metadata=True)
            self.staged.append(name)
            seen.add(name)


def build_pack(
    root: str | Path,
    project_name: str,
    outdir: str | Path,
    auxdir: str | Path,
    *,
    pdf_name: str | None = None,
    submit_dir: str | Path = "./Submission",
    sanitize: bool = True,
    reproducible: bool = True,
    preset: str = "default",
    extra_files: list[str] | None = None,
    validator=None,
    engine: str | None = None,
    shell_escape: str | bool = "true",
    interaction: str | None = None,
    extra_args: list[str] | None = None,
    max_extra: int = 8,
    index: IndexOptions = DEFAULT_INDEX_OPTIONS,
    on_validation_start: Callable[[], None] | None = None,
    on_validation_round: Callable[[str, int, float], None] | None = None,
) -> PackResult:
    """生成投稿 zip：正文原样复制，只做导言区净化与兼容性报告。

    默认预设只带源 ``.bib``，不附编译产物 ``.bbl``；``preset="em"`` 走
    Editorial Manager 平铺包分支：所有条目落在 ZIP 根层级，收录本轮文献/索引
    产物（含 BibTeX/Biber 的 ``.bbl`` 与 ``.bst``），并生成逐文件标注 EM 类型
    与顺序的上传指南。两种预设都把候选 ZIP 解包到临时目录用本机引擎编译验证一次。
    验证分两级：阻断级（编译进程错误、未生成 PDF、缺失文件）保留上次成功的
    ZIP，不覆盖发布目录；告警级（未定义交叉引用、文献引用）照常发布，仅在面板
    与诊断日志中黄色提示。
    """
    if str(preset).lower() == EM_PRESET:
        return build_pack_em(
            root,
            project_name,
            outdir,
            auxdir,
            pdf_name=pdf_name,
            submit_dir=submit_dir,
            reproducible=reproducible,
            extra_files=extra_files,
            validator=validator,
            engine=engine,
            shell_escape=shell_escape,
            interaction=interaction,
            extra_args=extra_args,
            max_extra=max_extra,
            index=index,
            on_validation_start=on_validation_start,
            on_validation_round=on_validation_round,
        )

    root = Path(root).resolve()
    outdir = Path(outdir)
    auxdir = Path(auxdir)
    # build_name 是 TeX 的 jobname（--jobname 后的输出名）；源 .tex 仍按 project_name。
    build_name = pdf_name or project_name
    staging_parent = Path(tempfile.mkdtemp(prefix="pytexmk_submission_"))
    staging = staging_parent / project_name
    staging.mkdir(parents=True)

    main_source = root / f"{project_name}.tex"
    if not main_source.exists():
        raise FileNotFoundError(_("主文件不存在，无法生成投稿包: ") + str(main_source))
    # .fls 是硬前置：缺失 / 空白 / 不覆盖主文件即阻断，不再按后缀兜底扫全项目。
    fls = _require_fls(root, auxdir, build_name, main_source)
    candidates = _fls_files(root, fls)

    stager = _SubmissionStager(root=root, staging=staging, sanitize=sanitize)

    try:
        for source in sorted(set(candidates)):
            stager.stage_candidate(source)
        # 投稿系统要求包内存在可编译的主入口：.fls 漏记主文件（或候选被过滤器
        # 排除）时，必须显式补进 <project_name>.tex，否则包里有 PDF 没有入口。
        # zip 内的名字统一用 POSIX 分隔符；Windows 的 `project_name` 可能带 `\`。
        main_entry = Path(f"{project_name}.tex").as_posix()
        if main_entry not in {Path(name).as_posix() for name in stager.staged}:
            stager.stage_candidate(main_source)

        # 体检与文献静态扫描都以已入包 .tex 为种子；章节文件由扫描递归展开。
        packed_tex = sorted(
            root / Path(name) for name in stager.staged if name.lower().endswith(".tex")
        )
        static_extra, _static_index = _em_scan_static(root, packed_tex)
        referenced_bibs = {
            path
            for path in list(candidates) + static_extra
            if path.suffix.lower() == ".bib"
        }
        bib_warnings: list[str] = []
        stager.stage_bib(referenced_bibs, bib_warnings)
        engine_warning = _engine_mismatch_warning(auxdir, root, project_name, engine)
        if engine_warning:
            bib_warnings.append(engine_warning)

        # 只体检真正进包的 .tex：没被这次编译引用、也没打进去的稿件（如另一语种
        # 版本）不该出现在报告里，否则告警数量会被无关文件稀释。
        compat = scan_compat(root, packed_tex)

        manifest = _build_manifest(
            project_name=project_name,
            sanitize=sanitize,
            sanitized=stager.sanitized,
            compat=compat,
        )
        (staging / SUBMISSION_NOTES_TXT).write_text(manifest, encoding="utf-8")
        stager.staged.append(SUBMISSION_NOTES_TXT)

        pdf_path = outdir / f"{build_name}.pdf"
        pages, pdf_bytes = _pdf_summary(pdf_path)
        # 入包源码/文献/图像比 PDF 新 → 用户核对的 PDF 与包内材料不是同一版。
        packed_files = [
            root / Path(name)
            for name in stager.staged
            if name != SUBMISSION_NOTES_TXT
        ]
        stale = _stale_sources(pdf_path, packed_files, root)

        submit = Path(submit_dir)
        if not submit.is_absolute():
            submit = root / submit
        submit.mkdir(parents=True, exist_ok=True)
        zip_path = submit / f"{project_name}-submission.zip"
        previous_zip = zip_path if zip_path.exists() else None

        # 先写临时候选包，解包验证通过后才覆盖发布目录；失败保留上次成功包。
        candidate_zip = staging_parent / "candidate.zip"
        _write_zip(staging, stager.staged, candidate_zip, reproducible=reproducible)
        validation = _run_validation(
            validator,
            candidate_zip,
            staging_parent,
            project_name,
            engine or "XeLaTeX",
            shell_escape=shell_escape,
            interaction=interaction,
            extra_args=extra_args,
            max_extra=max_extra,
            index=index,
            on_validation_start=on_validation_start,
            on_validation_round=on_validation_round,
        )

        if not validation.ok:
            result = PackResult(
                zip_path=previous_zip if previous_zip is not None else zip_path,
                files=sorted(set(stager.staged)),
                compat=compat,
                preset="default",
                em_validation=validation,
                em_ok=False,
                warnings=bib_warnings,
            )
            result.log_path = submit / f"{project_name}-submission.log"
            result.log_path.write_text(_diagnostic_log_text(result), encoding="utf-8")
            return result

        _write_zip(staging, stager.staged, zip_path, reproducible=reproducible)
        with zip_path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        rounds = _read_rounds(auxdir)
        try:
            fls_display: Path = fls.resolve().relative_to(root)
        except (OSError, ValueError):
            fls_display = fls

        result = PackResult(
            zip_path=zip_path,
            files=sorted(set(stager.staged)),
            compat=compat,
            pdf_pages=pages,
            pdf_bytes=pdf_bytes,
            sha256=digest,
            rounds=rounds,
            sanitize=sanitize,
            sanitized=stager.sanitized,
            fls_path=fls_display,
            stale_sources=stale,
            em_validation=validation,
            em_ok=True,
            warnings=bib_warnings
            + [
                f"{label}: {', '.join(names)}"
                for label, names in _validation_warning_items(validation)
            ],
        )
        # 与 zip 同目录的 <包名>.log：终端只提示路径，明细全部落盘。
        result.log_path = _write_diagnostic_log(result, zip_path.with_suffix(".log"))
        return result
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def build_pack_em(
    root: str | Path,
    project_name: str,
    outdir: str | Path,
    auxdir: str | Path,
    *,
    pdf_name: str | None,
    submit_dir: str | Path,
    reproducible: bool,
    extra_files: list[str] | None,
    validator,
    engine: str | None,
    shell_escape: str | bool,
    interaction: str | None,
    extra_args: list[str] | None,
    max_extra: int,
    index: IndexOptions = DEFAULT_INDEX_OPTIONS,
    on_validation_start: Callable[[], None] | None = None,
    on_validation_round: Callable[[str, int, float], None] | None = None,
) -> PackResult:
    """EM 平铺包：收集依赖 → 平铺改写 → 从原项目 auxdir 收本轮产物 → 解包验证 ZIP → 落最终包。"""
    root = Path(root).resolve()
    auxdir = Path(auxdir)
    outdir = Path(outdir)
    build_name = pdf_name or project_name
    warnings: list[str] = []
    engine_warning = _engine_mismatch_warning(auxdir, root, project_name, engine)
    if engine_warning:
        warnings.append(engine_warning)

    main_source = root / f"{project_name}.tex"
    if not main_source.exists():
        raise FileNotFoundError(_("主文件不存在，无法生成 EM 投稿包: ") + str(main_source))

    fls = _require_fls(root, auxdir, build_name, main_source)
    candidates = _em_candidates(root, fls, extra_files)
    tex_sources = [p for p in candidates if p.suffix.lower() == ".tex"]
    extra, ref_index = _em_scan_static(root, tex_sources)
    candidates = _em_dedupe(candidates + extra)
    if main_source.resolve() not in {p.resolve() for p in candidates}:
        candidates.append(main_source)

    flat_map, name_warnings = _em_flatten(root, candidates)
    warnings.extend(name_warnings)
    # 主入口固定平铺名，不参与消歧前缀。
    main_flat = f"{project_name}.tex"
    main_invalid = _invalid_flat_name(main_flat)
    if main_invalid is not None:
        raise EmPackError(
            _("文件名非法或为系统保留名，未自动改名"),
            missing=[f"{main_source.as_posix()} → {main_flat}（{main_invalid}）"],
        )
    flat_map[main_source.resolve()] = main_flat

    staging_parent = Path(tempfile.mkdtemp(prefix="pytexmk_em_"))
    staging = staging_parent / project_name
    staging.mkdir(parents=True)

    issues: list[str] = []
    staged: list[str] = []
    flat_by_rel = {_rel_posix(root, source): flat for source, flat in flat_map.items()}

    try:
        # 1) 平铺暂存源文件；静态路径改写与收集共用同一套解析索引。
        for resolved, flat in sorted(flat_map.items(), key=lambda kv: kv[1]):
            rel = Path(_rel_posix(root, resolved))
            target = staging / flat
            if resolved.suffix.lower() == ".tex":
                text = resolved.read_text(encoding="utf-8", errors="replace")
                rewritten = _em_rewrite_tex(
                    text, rel, flat_by_rel, root, issues, ref_index
                )
                target.write_text(rewritten, encoding="utf-8")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                resolved.copy(target, preserve_metadata=True)
            staged.append(flat)

        if issues:
            raise EmPackError(_("存在无法自动解析的动态路径"), missing=issues)

        # 2) 从原项目本轮 auxdir 收录文献/索引产物；不再在平铺暂存稿另跑一次构建，
        #    也不回读旧目录里过期的同名 .nls / .ind。
        from .. import detector as det

        aux_path = _locate_build_file(auxdir, root, f"{project_name}.aux")
        bcf_path = _locate_build_file(auxdir, root, f"{project_name}.bcf")
        aux_content = det._read_file_content(aux_path) if aux_path and aux_path.exists() else ""
        bcf_content = det._read_file_content(bcf_path) if bcf_path and bcf_path.exists() else ""
        info = _em_detect_backends(aux_content, bcf_content)
        artifacts, backends, fatal, optional = _em_collect_artifacts(
            root, auxdir, project_name, info
        )
        if fatal:
            raise EmPackError(_("EM 打包缺少必备产物"), task=_("文献/索引"), missing=fatal)
        warnings.extend(_("缺少可选日志文件: ") + name for name in optional)

        # 3) 产物并入平铺映射；统一根层级 / 大小写 / 指南名冲突检查，防止暂存覆盖。
        artifact_flats: list[str] = []
        existing = {name.lower() for name in staged}
        existing_resolved = {path.resolve() for path in flat_map}
        for artifact in artifacts:
            if artifact.resolve() in existing_resolved:
                continue
            flat = artifact.name
            if flat.lower() in existing:
                prefix = artifact.parent.stem or "art"
                flat = f"{prefix}-{artifact.name}"
            invalid_reason = _invalid_flat_name(flat)
            if invalid_reason is not None:
                raise EmPackError(
                    _("文件名非法或为系统保留名，未自动改名"),
                    missing=[f"{artifact.as_posix()} → {flat}（{invalid_reason}）"],
                )
            if flat.lower() in existing:
                raise EmPackError(_("平铺文件名冲突，无法自动消歧"), missing=[artifact.name])
            flat_map[artifact] = flat
            target = staging / flat
            if artifact.resolve() != target.resolve():
                artifact.copy(target, preserve_metadata=True)
            staged.append(flat)
            existing.add(flat.lower())
            artifact_flats.append(flat)

        entries: list[EmEntry] = []
        for flat in staged:
            rel = next(
                (rel_key for rel_key, name in flat_by_rel.items() if name == flat), flat
            )
            kind, em_type, purpose, rank = _em_classify(
                flat, is_main=(flat == f"{project_name}.tex")
            )
            entries.append(
                EmEntry(
                    flat=flat, rel=rel, kind=kind, em_type=em_type,
                    purpose=purpose, purpose_rank=rank,
                )
            )
        ordered = _em_order_entries(entries, project_name)

        submit = Path(submit_dir)
        if not submit.is_absolute():
            submit = root / submit
        submit.mkdir(parents=True, exist_ok=True)
        final_zip = submit / f"{project_name}-em-submission.zip"
        previous_zip = final_zip if final_zip.exists() else None
        # 上传指南随包外发布：ZIP 内只留实际投稿文件，整包上传时无需再进网站删除作者说明。
        notes_path = submit / f"{project_name}-em-submission-notes.md"
        previous_notes = notes_path if notes_path.exists() else None

        candidate_zip = staging_parent / "candidate.zip"
        _write_zip(staging, staged, candidate_zip, reproducible=reproducible)

        # 4) 解包验证待发布 ZIP；同时单独核对 ZIP 本身是否已含本轮产物。
        validation = _run_validation(
            validator,
            candidate_zip,
            staging_parent,
            project_name,
            engine or "XeLaTeX",
            shell_escape=shell_escape,
            interaction=interaction,
            extra_args=extra_args,
            max_extra=max_extra,
            index=index,
            on_validation_start=on_validation_start,
            on_validation_round=on_validation_round,
        )
        validation.backends = backends

        with zipfile.ZipFile(candidate_zip) as zf:
            zip_names = {name.lower() for name in zf.namelist()}
        missing_in_zip = [name for name in artifact_flats if name.lower() not in zip_names]
        if missing_in_zip:
            validation.ok = False
            validation.missing_files = sorted(set(validation.missing_files + missing_in_zip))

        entry_dicts = [
            {"order": e.order, "type": e.em_type, "file": e.flat, "purpose": e.purpose}
            for e in ordered
        ]

        if not validation.ok:
            # 验证失败：保留上次成功 ZIP 及其对应指南，只写本次诊断；候选包不落最终目录。
            result = PackResult(
                zip_path=previous_zip if previous_zip is not None else final_zip,
                files=staged,
                compat=CompatReport(),
                preset=EM_PRESET,
                em_entries=entry_dicts,
                em_validation=validation,
                em_ok=False,
                notes_path=previous_notes,
                warnings=warnings,
            )
            result.log_path = submit / f"{project_name}-em-submission.log"
            result.log_path.write_text(
                _em_diagnostic_text(result, backends=backends, validation=validation),
                encoding="utf-8",
            )
            return result

        # 指南回填验证结论后再落盘，保证清单、结论与 ZIP 一致。
        notes = _build_em_guide(
            ordered, project_name=project_name, backends=backends, validation=validation
        )
        notes_path.write_text(notes, encoding="utf-8")
        _write_zip(staging, staged, final_zip, reproducible=reproducible)
        with final_zip.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()

        # 页数取本次验证的临时 PDF；发行版 / 引擎版本 / 时间只进包外诊断日志。
        result = PackResult(
            zip_path=final_zip,
            files=staged,
            compat=CompatReport(),
            pdf_pages=validation.pdf_pages,
            sha256=digest,
            rounds=_read_rounds(auxdir),
            preset=EM_PRESET,
            em_entries=entry_dicts,
            em_validation=validation,
            em_ok=True,
            notes_path=notes_path,
            warnings=warnings
            + [
                f"{label}: {', '.join(names)}"
                for label, names in _validation_warning_items(validation)
            ],
        )
        result.log_path = result.zip_path.with_suffix(".log")
        result.log_path.write_text(
            _em_diagnostic_text(result, backends=backends, validation=validation),
            encoding="utf-8",
        )
        return result
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)
