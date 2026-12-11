"""Editorial Manager 平铺包构建：依赖收集、平铺改写、产物合并与验证发布。"""

import hashlib
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

from ...base.i18n import set_language
from ..shared.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from ..shared.signals import read_file_content
from .collect import (
    engine_mismatch_warning,
    locate_build_file,
    read_rounds,
    require_fls,
)
from .em import EM_PRESET, EmPackError
from .em_artifacts import (
    em_classify,
    em_collect_artifacts,
    em_detect_backends,
    em_order_entries,
)
from .em_guide import build_em_guide
from .em_rewrite import em_rewrite_tex
from .em_scan import (
    em_candidates,
    em_dedupe,
    em_flatten,
    em_scan_static,
    invalid_flat_name,
    rel_posix,
)
from .model import CompatReport, EmEntry, PackResult
from .pack_builder import write_zip
from .verify import run_validation
from .verify_log import em_diagnostic_text, validation_warning_items

_ = set_language("submission")


def _publish_paths(
    submit_dir: str | Path, root: Path, project_name: str
) -> tuple[Path, Path, Path | None, Path, Path | None]:
    submit = Path(submit_dir)
    if not submit.is_absolute():
        submit = root / submit
    submit.mkdir(parents=True, exist_ok=True)
    final_zip = submit / f"{project_name}-em-submission.zip"
    previous_zip = final_zip if final_zip.exists() else None
    notes_path = submit / f"{project_name}-em-submission-notes.md"
    previous_notes = notes_path if notes_path.exists() else None
    return submit, final_zip, previous_zip, notes_path, previous_notes


class EmPackBuilder:
    """生成 EM 平铺包：收集依赖 → 平铺改写 → 收录产物 → 验证发布。"""

    def __init__(
        self,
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
    ):
        self.root_arg = root
        self.project_name = project_name
        self.outdir_arg = outdir
        self.auxdir_arg = auxdir
        self.pdf_name = pdf_name
        self.submit_dir = submit_dir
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
        self.warnings: list[str] = []

    def build(self) -> PackResult:
        self._prepare()
        self.staging_parent = Path(tempfile.mkdtemp(prefix="pytexmk_em_"))
        self.staging = self.staging_parent / self.project_name
        self.staging.mkdir(parents=True)
        self.issues: list[str] = []
        self.staged: list[str] = []
        self.flat_by_rel = {rel_posix(self.root, source): flat for source, flat in self.flat_map.items()}
        try:
            self._stage_sources()
            self._collect_artifacts()
            ordered = self._build_entries()
            return self._publish(ordered)
        finally:
            shutil.rmtree(self.staging_parent, ignore_errors=True)

    def _prepare(self) -> None:
        self.root = Path(self.root_arg).resolve()
        self.auxdir = Path(self.auxdir_arg)
        self.outdir = Path(self.outdir_arg)
        self.build_name = self.pdf_name or self.project_name
        engine_warning = engine_mismatch_warning(
            self.auxdir, self.root, self.project_name, self.engine
        )
        if engine_warning:
            self.warnings.append(engine_warning)

        self.main_source = self.root / f"{self.project_name}.tex"
        if not self.main_source.exists():
            raise FileNotFoundError(_("主文件不存在，无法生成 EM 投稿包: ") + str(self.main_source))

        self.fls = require_fls(self.root, self.auxdir, self.build_name, self.main_source)
        candidates = em_candidates(self.root, self.fls, self.extra_files)
        tex_sources = [p for p in candidates if p.suffix.lower() == ".tex"]
        extra, self.ref_index = em_scan_static(self.root, tex_sources)
        candidates = em_dedupe(candidates + extra)
        if self.main_source.resolve() not in {p.resolve() for p in candidates}:
            candidates.append(self.main_source)

        self.flat_map, name_warnings = em_flatten(self.root, candidates)
        self.warnings.extend(name_warnings)
        main_flat = f"{self.project_name}.tex"
        main_invalid = invalid_flat_name(main_flat)
        if main_invalid is not None:
            raise EmPackError(
                _("文件名非法或为系统保留名，未自动改名"),
                missing=[f"{self.main_source.as_posix()} → {main_flat}（{main_invalid}）"],
            )
        self.flat_map[self.main_source.resolve()] = main_flat

    def _stage_sources(self) -> None:
        # 平铺暂存源文件；静态路径改写与收集共用同一套解析索引。
        for resolved, flat in sorted(self.flat_map.items(), key=lambda kv: kv[1]):
            rel = Path(rel_posix(self.root, resolved))
            target = self.staging / flat
            if resolved.suffix.lower() == ".tex":
                text = resolved.read_text(encoding="utf-8", errors="replace")
                rewritten = em_rewrite_tex(
                    text, rel, self.flat_by_rel, self.root, self.issues, self.ref_index
                )
                target.write_text(rewritten, encoding="utf-8")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                resolved.copy(target, preserve_metadata=True)
            self.staged.append(flat)

        if self.issues:
            raise EmPackError(_("存在无法自动解析的动态路径"), missing=self.issues)

    def _collect_artifacts(self) -> None:
        # 从原项目本轮 auxdir 收录文献/索引产物；不再在平铺暂存稿另跑一次构建。
        aux_path = locate_build_file(self.auxdir, self.root, f"{self.project_name}.aux")
        bcf_path = locate_build_file(self.auxdir, self.root, f"{self.project_name}.bcf")
        aux_content = read_file_content(aux_path) if aux_path and aux_path.exists() else ""
        bcf_content = read_file_content(bcf_path) if bcf_path and bcf_path.exists() else ""
        info = em_detect_backends(aux_content, bcf_content)
        artifacts, self.backends, fatal, optional = em_collect_artifacts(
            self.root, self.auxdir, self.project_name, info
        )
        if fatal:
            raise EmPackError(_("EM 打包缺少必备产物"), task=_("文献/索引"), missing=fatal)
        self.warnings.extend(_("缺少可选日志文件: ") + name for name in optional)

        self.artifact_flats: list[str] = []
        existing = {name.lower() for name in self.staged}
        existing_resolved = {path.resolve() for path in self.flat_map}
        for artifact in artifacts:
            if artifact.resolve() in existing_resolved:
                continue
            flat = artifact.name
            if flat.lower() in existing:
                prefix = artifact.parent.stem or "art"
                flat = f"{prefix}-{artifact.name}"
            invalid_reason = invalid_flat_name(flat)
            if invalid_reason is not None:
                raise EmPackError(
                    _("文件名非法或为系统保留名，未自动改名"),
                    missing=[f"{artifact.as_posix()} → {flat}（{invalid_reason}）"],
                )
            if flat.lower() in existing:
                raise EmPackError(_("平铺文件名冲突，无法自动消歧"), missing=[artifact.name])
            self.flat_map[artifact] = flat
            target = self.staging / flat
            if artifact.resolve() != target.resolve():
                artifact.copy(target, preserve_metadata=True)
            self.staged.append(flat)
            existing.add(flat.lower())
            self.artifact_flats.append(flat)

    def _build_entries(self) -> list[EmEntry]:
        entries: list[EmEntry] = []
        for flat in self.staged:
            rel = next(
                (rel_key for rel_key, name in self.flat_by_rel.items() if name == flat), flat
            )
            kind, em_type, purpose, rank = em_classify(
                flat, is_main=(flat == f"{self.project_name}.tex")
            )
            entries.append(
                EmEntry(
                    flat=flat, rel=rel, kind=kind, em_type=em_type,
                    purpose=purpose, purpose_rank=rank,
                )
            )
        return em_order_entries(entries, self.project_name)

    def _validate_candidate(self, candidate_zip: Path):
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
        validation.backends = self.backends
        return validation

    @staticmethod
    def _check_zip_artifacts(candidate_zip: Path, validation, artifact_flats: list[str]):
        with zipfile.ZipFile(candidate_zip) as zf:
            zip_names = {name.lower() for name in zf.namelist()}
        missing_in_zip = [name for name in artifact_flats if name.lower() not in zip_names]
        if missing_in_zip:
            validation.ok = False
            validation.missing_files = sorted(set(validation.missing_files + missing_in_zip))
        return validation

    @staticmethod
    def _entry_dicts(ordered: list[EmEntry]) -> list[dict[str, object]]:
        return [
            {"order": e.order, "type": e.em_type, "file": e.flat, "purpose": e.purpose}
            for e in ordered
        ]

    def _failed_result(
        self,
        submit: Path,
        final_zip: Path,
        previous_zip: Path | None,
        previous_notes: Path | None,
        validation,
        entry_dicts: list[dict[str, object]],
    ) -> PackResult:
        result = PackResult(
            zip_path=previous_zip if previous_zip is not None else final_zip,
            files=self.staged,
            compat=CompatReport(),
            preset=EM_PRESET,
            em_entries=entry_dicts,
            em_validation=validation,
            em_ok=False,
            notes_path=previous_notes,
            warnings=self.warnings,
        )
        result.log_path = submit / f"{self.project_name}-em-submission.log"
        result.log_path.write_text(
            em_diagnostic_text(result, backends=self.backends, validation=validation),
            encoding="utf-8",
        )
        return result

    def _success_result(
        self,
        ordered: list[EmEntry],
        final_zip: Path,
        notes_path: Path,
        validation,
        entry_dicts: list[dict[str, object]],
    ) -> PackResult:
        notes = build_em_guide(
            ordered,
            project_name=self.project_name,
            backends=self.backends,
            validation=validation,
        )
        notes_path.write_text(notes, encoding="utf-8")
        write_zip(self.staging, self.staged, final_zip, reproducible=self.reproducible)
        with final_zip.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()

        result = PackResult(
            zip_path=final_zip,
            files=self.staged,
            compat=CompatReport(),
            pdf_pages=validation.pdf_pages,
            sha256=digest,
            rounds=read_rounds(self.auxdir),
            preset=EM_PRESET,
            em_entries=entry_dicts,
            em_validation=validation,
            em_ok=True,
            notes_path=notes_path,
            warnings=self.warnings
            + [
                f"{label}: {', '.join(names)}"
                for label, names in validation_warning_items(validation)
            ],
        )
        result.log_path = result.zip_path.with_suffix(".log")
        result.log_path.write_text(
            em_diagnostic_text(result, backends=self.backends, validation=validation),
            encoding="utf-8",
        )
        return result

    def _publish(self, ordered: list[EmEntry]) -> PackResult:
        submit, final_zip, previous_zip, notes_path, previous_notes = _publish_paths(
            self.submit_dir, self.root, self.project_name
        )
        candidate_zip = self.staging_parent / "candidate.zip"
        write_zip(self.staging, self.staged, candidate_zip, reproducible=self.reproducible)

        validation = self._validate_candidate(candidate_zip)
        validation = self._check_zip_artifacts(
            candidate_zip, validation, self.artifact_flats
        )
        entry_dicts = self._entry_dicts(ordered)

        if not validation.ok:
            return self._failed_result(
                submit, final_zip, previous_zip, previous_notes, validation, entry_dicts
            )
        return self._success_result(ordered, final_zip, notes_path, validation, entry_dicts)
