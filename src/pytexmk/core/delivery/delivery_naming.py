"""交付层的路径命名与目标定位辅助。"""

from pathlib import Path

from pytexmk.io import layout

from ..shared.plan import BuildPlan

#: 命名索引（imakeidx）的产物后缀：主干不是 jobname，静态 aux_files 覆盖不到
NAMED_INDEX_SUFFIXES = layout.NAMED_INDEX_SUFFIXES

#: 只由索引工具生成的辅助后缀。native 构建前清理根目录残留时只动这些，
#: 避免把用户手放的 .bbl / .aux 之类一并处理。
#: 这里**不含** `.ist`：makeindex 的样式文件是用户输入，删掉就等于静默删源码。
INDEX_ARTIFACT_SUFFIXES = layout.INDEX_ARTIFACT_SUFFIXES

#: 可能由用户手写、不能无条件删除的索引类后缀：即使 auxdir 已有同名文件，
#: 也要先确认两份内容一致（即根目录只是同一产物的旧副本）才删。
USER_EDITABLE_INDEX_SUFFIXES = layout.INDEX_USER_EDITABLE_SUFFIXES


def jobname(plan: BuildPlan) -> str:
    return plan.jobname or plan.project_name


def same_directory(left: str | Path, right: str | Path) -> bool:
    """两个目录路径是否指向同一位置（用于避免"自己搬给自己"）。"""
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return str(left) == str(right)


def named_index_aux(
    auxdir: str | Path, jobname: str, aux_files: tuple[str, ...] | list[str],
) -> tuple[str, ...]:
    """把命名索引的产物补进辅助文件清单。

    根目录与 auxdir 都会被扫描，主干取自磁盘上真实存在的 ``*.idx``；与 jobname
    同名的那份已在静态列表里，跳过。返回新清单而不改入参，调用方自行决定
    是否回写自己的状态对象。
    """
    names = list(aux_files)
    for base in (Path(), Path(auxdir)):
        for idx_file in base.glob("*.idx"):
            stem = idx_file.stem
            if stem == jobname:
                continue
            for suffix in NAMED_INDEX_SUFFIXES:
                name = f"{stem}{suffix}"
                if name not in names:
                    names.append(name)
    return tuple(names)


def find_synctex_sidecar(outdir: str | Path, jobname: str) -> Path | None:
    """按 jobname 找实际存在的 SyncTeX 文件（压缩格式优先）。"""
    for suffix in layout.SYNCTEX_SUFFIXES:
        candidate = Path(outdir) / f"{jobname}{suffix}"
        if candidate.exists():
            return candidate
    return None
