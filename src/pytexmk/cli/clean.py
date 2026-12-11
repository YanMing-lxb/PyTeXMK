"""PyTeXMK CLI 清理路径：-c/-C/-ca/-Ca 的判定、执行与面板。"""

import time
from dataclasses import dataclass
from pathlib import Path

from rich.text import Text

from ..base.console import console, get_text_len, total_len
from ..base.exit import EXIT_ERROR, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import (
    category_header as _category_header,
)
from ..base.messages import (
    panel_kv as _panel_kv,
)
from ..base.messages import (
    panel_rule as _panel_rule,
)
from ..base.messages import (
    print_message,
)
from ..base.messages import (
    wrap_display as _wrap_display,
)
from ..base.timing import time_count
from ..core import delivery
from ..core.project.context import ContextResolver
from ..core.project.subprojects import discover_subprojects, has_magic
from ..core.shared.state import discard_build_state
from ..io.file_ops import iter_matched_files
from ..io.layout import OUT_SUFFIXES
from .state import WorkflowState

_ = set_language("cli_workflow")

@dataclass
class _CleanResult:
    """清理结果及分组计数。"""

    removed: list[Path]
    failed: list[tuple[Path, str]]
    source_count: int
    build_count: int
    build_paths: list[Path]
    folder_count: int = 0


def _clean_elapsed(state: WorkflowState) -> float:
    """清理动作的墙钟耗时：优先单调时钟，退化为开始时间戳。"""
    if state.stats.start_perf is not None:
        return max(time.perf_counter() - state.stats.start_perf, 0.0)
    return max((time.time() - state.stats.start_time.timestamp()), 0.0)


def _clean_mode_label(args) -> str:
    """四个清理开关对应的“方式”文案。"""
    recursive = getattr(args, "clean_recursive", False) or getattr(
        args, "clean_recursive_out", False
    )
    with_output = getattr(args, "clean_out", False) or getattr(
        args, "clean_recursive_out", False
    )
    if recursive:
        return _("全项目辅助文件 + 输出") if with_output else _("全项目辅助文件")
    return _("辅助文件 + 输出") if with_output else _("辅助文件")


def _clean_reason(path: Path, reason: str) -> str:
    """把删除失败原因压成一行，并去掉 Windows 消息尾部重复的路径。"""
    text = " ".join(str(reason).split()).replace("\\\\", "\\")
    for tail in (f": '{path}'", f': "{path}"', f": {path}"):
        if text.endswith(tail):
            text = text[: -len(tail)]
            break
    return text


def _print_clean_failure(path: Path, reason: str) -> None:
    """一条删除失败：``路径 --> 原因``，超宽时换行并对齐到原因列。

    原因列深（路径过长）时退化为 8 空格续行，避免首行只剩几个字符。
    """
    head = f"{path} --> "
    indent = 4 + get_text_len(head)
    if indent > 40:
        indent = 8
    rows = _wrap_display(_clean_reason(path, reason), total_len - indent)
    console.print(Text("    " + head + rows[0], style="red"))
    for row in rows[1:]:
        console.print(Text(" " * indent + row, style="red"))


def _print_clean_report(args, result: _CleanResult, *, state: WorkflowState) -> None:
    """清理完成面板：数量、分组、用时；失败逐条列出（只在有失败时出现）。

    清理与编译互斥，原来那张“运行时长统计表”只剩下 0.0009 s 的删除步骤，
    对用户没有信息量，因此不再打印；耗时压成一行 ``用时``。
    """
    print_message(_("清理完成"), "success")

    _panel_kv(_("方式"), _clean_mode_label(args))
    _panel_kv(_("已删除文件"), _("%(n)s 个") % {"n": len(result.removed)})
    with_output = getattr(args, "clean_out", False) or getattr(
        args, "clean_recursive_out", False
    )
    recursive = getattr(args, "clean_recursive", False) or getattr(
        args, "clean_recursive_out", False
    )
    # 递归清理会横跨多个目录，才需要“命中几个文件夹”；-c/-C 的范围是固定的。
    if recursive:
        _panel_kv(_("对应文件夹"), _("%(n)s 个") % {"n": result.folder_count})
    if with_output:
        # 没有输出可删时只报数量，不要留下 `0 个（）` 这种空括号。
        names = _("、").join(sorted({path.name for path in result.build_paths}))
        if len(names) > 40:
            names = names[:37] + "…"
        detail = _("%(n)s 个") % {"n": result.build_count}
        if names:
            detail = _("%(n)s 个（%(names)s）") % {
                "n": result.build_count,
                "names": names,
            }
        _panel_kv("Build", detail)
    _panel_kv(_("用时"), f"{_clean_elapsed(state):.2f} s")

    if result.failed:
        console.print()
        _category_header(_("失败"), f"{len(result.failed)}")
        for path, reason in result.failed:
            _print_clean_failure(path, reason)
    console.print()
    _panel_rule("=", style="white")


def clean_main(args, state: WorkflowState) -> None:
    """处理 ``-c/-C``：清理当前主文件的辅助文件（-C 额外清理根目录与输出）。

    两个入口都需要唯一主文件（由 resolve_target 保证），只按 ``aux_files``
    静态清单工作，不做递归扫描。
    """
    result = _clean(args, state)
    _print_clean_report(args, result, state=state)
    if result.failed:
        exit_pytexmk(EXIT_ERROR)


def clean_recursive(args, state: WorkflowState) -> None:
    """处理 ``-ca/-Ca``：按后缀递归清理全项目辅助文件。

    ``-Ca`` 额外删除根主文件和各子项目的 PDF/SyncTeX。
    """
    build_paths = _recursive_build_targets(args, state)
    targets = _recursive_clean_targets(args, state, build_paths=build_paths)
    build_set = set(build_paths)
    removed, failed = state.tools.mro.remove_paths(targets)
    state.stats.runtime_dict["clear_all_aux_auxdir"] = 0

    # Build 行是“实际删掉了哪些输出”：删失败的 PDF 只能留在失败块里，
    # 不能再算进 Build 的数量与文件名，否则与 `已删除文件` 自相矛盾。
    removed_set = set(removed)
    deleted_build = [path for path in build_paths if path in removed_set]

    result = _CleanResult(
        removed=removed,
        failed=failed,
        source_count=len([path for path in removed if path not in build_set]),
        build_count=len(deleted_build),
        build_paths=deleted_build,
        folder_count=len({path.parent for path in removed if path not in build_set}),
    )
    _print_clean_report(args, result, state=state)
    if failed:
        exit_pytexmk(EXIT_ERROR)


def _recursive_clean_targets(
    args, state: WorkflowState, *, build_paths: list[Path] | None = None,
) -> list[Path]:
    """递归清理的实际目标清单（后缀匹配，无保护清单）。

    ``-Ca`` 额外把 outdir 里的主输出文件（PDF / SyncTeX）纳入同一清单；
    ``-ca`` 不删任何输出。主文件名未确定时 ``state.project.output_name`` 为空，
    此时不会加入 ``.pdf``/``.synctex.gz`` 这类无主名称。
    """
    if build_paths is None:
        build_paths = _recursive_build_targets(args, state)
    return list(dict.fromkeys([*iter_matched_files(".", state.project.aux_regex_files), *build_paths]))


def _recursive_build_targets(args, state: WorkflowState) -> list[Path]:
    """``-Ca`` 额外要删的输出文件（PDF/SyncTeX 等）；``-ca`` 返回空清单。"""
    if not getattr(args, "clean_recursive_out", False):
        return []
    outdir = Path(state.project.outdir)
    targets = [
        candidate
        for name in state.project.out_files
        if state.project.output_name and (candidate := outdir / name).is_file()
    ]
    if getattr(state.context, "config_dict", None) is not None:
        targets.extend(_subproject_output_targets(state))
    return list(dict.fromkeys(targets))


def _subproject_output_targets(state: WorkflowState) -> list[Path]:
    root = Path.cwd().resolve()
    resolver = ContextResolver(None)
    config = state.context.config_dict
    sources = {
        root / entry.rel / f"{name}.tex"
        for entry in discover_subprojects(root, config)
        for name in entry.candidates or ([entry.main] if entry.main else [])
    }
    for alias, target in resolver.build_subprojects(config, root).items():
        if target.is_file() and target.suffix.lower() == ".tex":
            sources.add(target)
        elif target.is_dir() and target != root:
            if main := resolver.subproject_mains.get(alias):
                sources.add(target / f"{main}.tex")
            sources.update(
                path for path in target.glob("*.tex") if path.is_file() and has_magic(path)
            )

    default_outdir = (config.get("folder") or {}).get("outdir") or "./Build/"
    targets = []
    for source in sorted(sources):
        if not source.is_file() or not source.resolve().is_relative_to(root):
            continue
        magic = state.tools.mfo.search_magic_comments([source], ["outdir"])
        outdir = (source.parent / magic.get("outdir", {}).get(source, default_outdir)).resolve()
        if not outdir.is_relative_to(root):
            continue
        for suffix in OUT_SUFFIXES:
            candidate = outdir / f"{source.stem}{suffix}"
            if candidate.is_file() and candidate.resolve().is_relative_to(root):
                targets.append(candidate.relative_to(root))
    return targets


def _clean(args, state: WorkflowState) -> tuple[list[Path], list[tuple[Path, str]]]:
    """-c / -C：清理主文件的辅助文件（-C 额外清理输出文件）。

    返回 ``_CleanResult``；干跑不删除
    任何文件，计数因此为 0。
    """
    # 命名索引（author.idx/ind）与多套 glossary 产物不在静态列表里，先补齐
    state.project.aux_files = list(
        delivery.named_index_aux(state.project.auxdir, state.project.output_name, state.project.aux_files)
    )

    # -c 只看辅助目录；-C 再连同项目根目录里的同名副本一起清理。
    folders = [state.project.auxdir]
    if args.clean_out and not delivery.same_directory(state.project.auxdir, "."):
        folders.append(".")

    targets: list[Path] = []
    for folder in folders:
        for name in state.project.aux_files:
            candidate = Path(folder) / name
            if candidate.exists() and candidate not in targets:
                targets.append(candidate)

    # 每个目录单独计时，但仍然只删一次；旧实现先 remove_specific_files 再取
    # JSON 清单，删除结果与清单来自两套调用，无法证明“cleaned 真的删掉了”。
    removed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    for folder in folders:
        folder_targets = [path for path in targets if path.parent == Path(folder)]
        timed = time_count(state.tools.mro.remove_paths, folder_targets)
        removed.extend(timed.value[0])
        failed.extend(timed.value[1])
        key = "clear_aux_auxdir" if folder == state.project.auxdir else "clear_aux_root"
        state.stats.runtime_dict[key] = timed.seconds

    # 构建基线必须同步作废：否则下次编译会把"已删除的产物"误判为"未变动"
    discard_build_state(state.project.auxdir, state.project.output_name)

    build_paths: list[Path] = []
    if args.clean_out:
        out_targets: list[Path] = []
        if state.project.output_name:
            for name in state.project.out_files:
                candidate = Path(state.project.outdir) / name
                if candidate.exists() and candidate not in targets:
                    out_targets.append(candidate)
        timed_out = time_count(state.tools.mro.remove_paths, out_targets)
        removed.extend(timed_out.value[0])
        failed.extend(timed_out.value[1])
        build_paths = list(timed_out.value[0])
        state.stats.runtime_dict["clear_out_outdir"] = timed_out.seconds

    in_build = set(build_paths)
    return _CleanResult(
        removed=removed,
        failed=failed,
        source_count=len([path for path in removed if path not in in_build]),
        build_count=len(build_paths),
        build_paths=build_paths,
        folder_count=len({path.parent for path in removed if path not in in_build}),
    )
