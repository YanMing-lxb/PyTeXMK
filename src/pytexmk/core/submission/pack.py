"""投稿包公开入口：默认包与 EM 包分发到各自 builder。"""

from collections.abc import Callable
from pathlib import Path

from ..shared.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from .em import EM_PRESET
from .em_pack import EmPackBuilder
from .model import PackResult
from .pack_builder import (
    SUBMISSION_NOTES_TXT,
    PackBuilder,
    count_submission_files,
)

__all__ = [
    "SUBMISSION_NOTES_TXT",
    "build_pack",
    "build_pack_em",
    "count_submission_files",
]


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
    """生成投稿 zip：默认包走平铺保留目录，``preset="em"`` 走 EM 分支。"""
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
    return PackBuilder(
        root,
        project_name,
        outdir,
        auxdir,
        pdf_name=pdf_name,
        submit_dir=submit_dir,
        sanitize=sanitize,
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
    ).build()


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
    """EM 平铺包入口。"""
    return EmPackBuilder(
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
    ).build()
