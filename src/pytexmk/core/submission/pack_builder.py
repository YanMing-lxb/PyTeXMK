"""普通投稿包构建：候选暂存、清单、ZIP 与诊断日志。"""

import hashlib
import shutil
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ...base.i18n import set_language
from ..shared.deps import walk_project_tree
from ..shared.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from .collect import (
    engine_mismatch_warning,
    fls_files,
    is_excluded_submission_path,
    pdf_summary,
    read_rounds,
    require_fls,
    stale_sources,
)
from .compat import sanitize_preamble, scan_compat
from .em_scan import em_scan_static
from .model import CompatReport, PackResult
from .verify import run_validation
from .verify_log import (
    diagnostic_log_text,
    manifest_checklist,
    sanitize_manifest_lines,
    validation_warning_items,
    write_diagnostic_log,
)

_ = set_language("submission")


SUBMISSION_NOTES_TXT = "pytexmk-submission-notes.txt"


def count_submission_files(files: Iterable[str]) -> int:
    """面板入包文件计数：包内说明 txt 是随附 README，不计入投稿文件数。"""
    return sum(1 for name in files if name != SUBMISSION_NOTES_TXT)


def build_manifest(
    *,
    project_name: str,
    sanitize: bool,
    sanitized: list[str],
    compat: CompatReport,
) -> str:
    """生成包内 ``pytexmk-submission-notes.txt`` 的全文。"""
    lines = manifest_header(project_name, sanitize)
    if sanitized:
        lines.extend(sanitize_manifest_lines(sanitized))
    if not compat.ok:
        lines.extend(compat_manifest_lines(compat, sanitize))
    lines.extend(manifest_checklist())
    return "\n".join(lines) + "\n"


def manifest_header(project_name: str, sanitize: bool) -> list[str]:
    """说明文件的表头。"""
    return [
        _("# PyTeXMK 投稿包说明"),
        f"# {_('项目')}: {project_name}",
        f"# {_('字符处理')}: {_('仅报告，未自动转换（正文保持原样）')}",
        f"# {_('导言区净化')}: {_('是') if sanitize else _('否')}",
        "",
    ]


def compat_manifest_lines(compat: CompatReport, sanitize: bool) -> list[str]:
    """pdflatex 兼容性警告：非 ASCII 字符与不兼容宏包。"""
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


def write_zip(staging: Path, staged: list[str], zip_path: Path, *, reproducible: bool) -> None:
    """把暂存目录打成 zip（先写 ``.zip.tmp`` 再原子替换）。"""
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(set(staged)):
                info = zipfile.ZipInfo(name)
                if reproducible:
                    info.date_time = (1980, 1, 1, 0, 0, 0)
                else:
                    info.date_time = zip_date_time(staging / name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with zf.open(info, "w") as dest, (staging / name).open("rb") as src:
                    shutil.copyfileobj(src, dest)
        tmp_zip.replace(zip_path)
    finally:
        tmp_zip.unlink(missing_ok=True)


def zip_date_time(path: Path) -> tuple[int, int, int, int, int, int]:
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
    return (year, month, day, hour, minute, second - second % 2)


@dataclass
class SubmissionStager:
    """把候选文件写入 staging，并按配置净化导言区。"""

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
        """按需净化导言区；没有改动就按字节复制。"""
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

        用 ``walk_project_tree`` 而不是 ``rglob("*.bib")``：带 ``.pytexmkrc``
        的兄弟子项目是另一个稿件，它的数据库既不该入包，也不该被当成"未引用"
        反复告警。
        """
        seen = set(self.staged)
        referenced_resolved = {path.resolve() for path in referenced}
        for bib in walk_project_tree(
            self.root,
            suffixes=frozenset({".bib"}),
            exclude_submission=True,
        ):
            try:
                relative = bib.relative_to(self.root)
            except ValueError:
                continue
            if is_excluded_submission_path(relative):
                continue
            entry = relative.as_posix()
            if entry in seen:
                continue
            if bib.resolve() not in referenced_resolved:
                warnings.append(_("未被当前主稿引用，未打入投稿包: ") + entry)
                continue
            target = self.staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            bib.copy(target, preserve_metadata=True)
            self.staged.append(entry)
            seen.add(entry)


class PackBuilder:
    """生成默认投稿 ZIP：正文原样复制，只做导言区净化与兼容性报告。"""

    def __init__(
        self,
        root: str | Path,
        project_name: str,
        outdir: str | Path,
        auxdir: str | Path,
        *,
        pdf_name: str | None,
        submit_dir: str | Path,
        sanitize: bool,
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
    ):
        self.root_arg = root
        self.project_name = project_name
        self.outdir_arg = outdir
        self.auxdir_arg = auxdir
        self.pdf_name = pdf_name
        self.submit_dir = submit_dir
        self.sanitize = sanitize
        self.reproducible = reproducible
        self.extra_files = extra_files
        self.validator = validator
        self.engine = engine
        self.shell_escape = shell_escape
        self.interaction = interaction
        self.extra_args = extra_args
        self.max_extra = max_extra
        self.index = index
        self.on_validation_start = on_validation_start
        self.on_validation_round = on_validation_round

    def build(self) -> PackResult:
        self.root = Path(self.root_arg).resolve()
        self.outdir = Path(self.outdir_arg)
        self.auxdir = Path(self.auxdir_arg)
        self.build_name = self.pdf_name or self.project_name
        self.staging_parent = Path(tempfile.mkdtemp(prefix="pytexmk_submission_"))
        self.staging = self.staging_parent / self.project_name
        self.staging.mkdir(parents=True)
        self.main_source = self.root / f"{self.project_name}.tex"
        if not self.main_source.exists():
            raise FileNotFoundError(_("主文件不存在，无法生成投稿包: ") + str(self.main_source))
        self.fls = require_fls(self.root, self.auxdir, self.build_name, self.main_source)
        self.candidates = fls_files(self.root, self.fls)
        self.stager = SubmissionStager(root=self.root, staging=self.staging, sanitize=self.sanitize)
        try:
            self._stage_sources()
            compat = self._prepare_metadata()
            return self._publish(compat)
        finally:
            shutil.rmtree(self.staging_parent, ignore_errors=True)

    def _stage_sources(self) -> None:
        for source in sorted(set(self.candidates)):
            self.stager.stage_candidate(source)
        main_entry = Path(f"{self.project_name}.tex").as_posix()
        if main_entry not in {Path(name).as_posix() for name in self.stager.staged}:
            self.stager.stage_candidate(self.main_source)

        self.packed_tex = sorted(
            self.root / Path(name) for name in self.stager.staged if name.lower().endswith(".tex")
        )
        static_extra, _static_index = em_scan_static(self.root, self.packed_tex)
        referenced_bibs = {
            path
            for path in list(self.candidates) + static_extra
            if path.suffix.lower() == ".bib"
        }
        self.warnings: list[str] = []
        self.stager.stage_bib(referenced_bibs, self.warnings)
        engine_warning = engine_mismatch_warning(
            self.auxdir, self.root, self.project_name, self.engine
        )
        if engine_warning:
            self.warnings.append(engine_warning)

    def _prepare_metadata(self) -> CompatReport:
        compat = scan_compat(self.root, self.packed_tex)
        manifest = build_manifest(
            project_name=self.project_name,
            sanitize=self.sanitize,
            sanitized=self.stager.sanitized,
            compat=compat,
        )
        (self.staging / SUBMISSION_NOTES_TXT).write_text(manifest, encoding="utf-8")
        self.stager.staged.append(SUBMISSION_NOTES_TXT)
        return compat

    def _publish(self, compat: CompatReport) -> PackResult:
        pdf_path = self.outdir / f"{self.build_name}.pdf"
        pages, pdf_bytes = pdf_summary(pdf_path)
        packed_files = [
            self.root / Path(name)
            for name in self.stager.staged
            if name != SUBMISSION_NOTES_TXT
        ]
        stale = stale_sources(pdf_path, packed_files, self.root)

        submit = Path(self.submit_dir)
        if not submit.is_absolute():
            submit = self.root / submit
        submit.mkdir(parents=True, exist_ok=True)
        zip_path = submit / f"{self.project_name}-submission.zip"
        previous_zip = zip_path if zip_path.exists() else None

        candidate_zip = self.staging_parent / "candidate.zip"
        write_zip(self.staging, self.stager.staged, candidate_zip, reproducible=self.reproducible)
        validation = run_validation(
            self.validator,
            candidate_zip,
            self.staging_parent,
            self.project_name,
            self.engine or "XeLaTeX",
            shell_escape=self.shell_escape,
            interaction=self.interaction,
            extra_args=self.extra_args,
            max_extra=self.max_extra,
            index=self.index,
            on_validation_start=self.on_validation_start,
            on_validation_round=self.on_validation_round,
        )

        if not validation.ok:
            result = PackResult(
                zip_path=previous_zip if previous_zip is not None else zip_path,
                files=sorted(set(self.stager.staged)),
                compat=compat,
                preset="default",
                em_validation=validation,
                em_ok=False,
                warnings=self.warnings,
            )
            result.log_path = submit / f"{self.project_name}-submission.log"
            result.log_path.write_text(diagnostic_log_text(result), encoding="utf-8")
            return result

        write_zip(self.staging, self.stager.staged, zip_path, reproducible=self.reproducible)
        with zip_path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        rounds = read_rounds(self.auxdir)
        try:
            fls_display: Path = self.fls.resolve().relative_to(self.root)
        except (OSError, ValueError):
            fls_display = self.fls

        result = PackResult(
            zip_path=zip_path,
            files=sorted(set(self.stager.staged)),
            compat=compat,
            pdf_pages=pages,
            pdf_bytes=pdf_bytes,
            sha256=digest,
            rounds=rounds,
            sanitize=self.sanitize,
            sanitized=self.stager.sanitized,
            fls_path=fls_display,
            stale_sources=stale,
            em_validation=validation,
            em_ok=True,
            warnings=self.warnings
            + [
                f"{label}: {', '.join(names)}"
                for label, names in validation_warning_items(validation)
            ],
        )
        result.log_path = write_diagnostic_log(result, zip_path.with_suffix(".log"))
        return result
