"""
PyTeXMK

模块职责边界（五层架构 core 层）：**依赖集合的唯一枚举口径**。

  ``iter_tex_sources``  —— 参与编译的 ``.tex``（跳过隐藏目录/产物目录/独立子项目）
  ``iter_source_files`` —— "源是否变过"的完整集合：.tex + .fls INPUT + 文献/索引输入
  ``fls_inputs`` / ``tool_input_files`` / ``scan_tool_inputs`` —— 三类依赖来源
  ``belongs_to_subproject`` —— 目录归属判定

只统一"枚举"：``watch`` 的 mtime 快照与 ``delivery`` 的摘要比较语义不同，
比较逻辑仍留在各自调用方（S5 计划第 8 条）。
"""

import os
import re
import stat
from pathlib import Path

from ...io.layout import (
    DEPENDENCY_SUFFIXES,
    EXCLUDED_DIRS,
    GENERATED_DIRS,
    SUBMISSION_EXCLUDED_DIRS,
)
from ...io.paths import PathContext, file_key, stat_or_none
from ...io.texfiles import iter_fls_records
from .signals import BIBTEX_STYLE_PATTERN

#: 源快照要跳过的目录（产物副本、虚拟环境、第三方依赖都不是本项目源）
EXCLUDED_SOURCE_DIRS = frozenset(EXCLUDED_DIRS | GENERATED_DIRS)
#: 依赖快照要覆盖的源/资源后缀（定义见 pytexmk.layout）
SOURCE_SUFFIXES = DEPENDENCY_SUFFIXES

#: 子项目标记：目录里有它，就表示"与当前项目并列的另一个独立项目"。
SUBPROJECT_MARKER = ".pytexmkrc"


def is_subproject_dir(directory: str | Path) -> bool:
    """目录是否带独立 ``.pytexmkrc``（= 另一个项目，不属于当前编译单元）。

    ``iter_tex_sources``、``scan_tool_inputs``、``_fallback_source_files`` 与
    投稿包补入必须共用这一个判定：任何一处漏掉，兄弟子项目的 ``.bib`` /
    图片/宏包都会混进当前项目的依赖快照（触发无谓重编）或投稿包（误告警）。
    """
    try:
        return (Path(directory) / SUBPROJECT_MARKER).is_file()
    except OSError:
        return False


#: 外部文献/索引工具真正读取的输入后缀。`.fls` 不一定记录它们
#: （实测 MiKTeX 的 recorder 会漏掉 bib），必须单独纳入依赖快照，
#: 否则“只改 references.bib”永远触发不了重编。
TOOL_INPUT_SUFFIXES = frozenset({".bib", ".bst", ".ist", ".xdy"})


def walk_project_tree(
    root: str | Path = ".",
    *,
    suffixes: frozenset[str] | None = None,
    exclude_submission: bool = False,
):
    """按项目边界遍历文件；所有“扫整棵树”的入口共用这一份剪枝规则。

    剪枝发生在 ``dirnames`` 阶段，隐藏目录、产物目录和带独立
    ``.pytexmkrc`` 的兄弟子项目都不会被下降。``suffixes`` 为 ``None`` 时
    产出全部文件；否则只产出后缀命中的文件（大小写不敏感，与旧
    ``rglob("*.bib")`` / ``name.lower().endswith`` 的语义一致）。

    ``exclude_submission`` 额外剪掉投稿包/构建目录（``Submission``、
    ``Build`` 等）。依赖枚举要保留这些目录里的文件作为“已经存在”的输入，
    投稿打包则必须把它们排除，避免把自己的产物再打进去。
    """
    root_path = Path(root)
    for dirpath, dirnames, filenames in os.walk(
        root_path, topdown=True, followlinks=False
    ):
        base = Path(dirpath)
        dirnames[:] = [
            name
            for name in dirnames
            if not name.startswith(".")
            and name not in EXCLUDED_SOURCE_DIRS
            and not (exclude_submission and name in SUBMISSION_EXCLUDED_DIRS)
            and not is_subproject_dir(base / name)
        ]
        for name in filenames:
            path = base / name
            if suffixes is not None and path.suffix.lower() not in suffixes:
                continue
            yield path

BIBDATA_RE = re.compile(r"\\bibdata\{([^}]*)\}")
BCF_DATASOURCE_RE = re.compile(r"<bcf:datasource[^>]*>([^<]+)</bcf:datasource>", re.IGNORECASE)


def read_text(path: Path) -> str:
    """读文本，失败返回空串（依赖解析永不阻断编译）。"""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def aux_chain(main_aux: Path) -> list[Path]:
    """主 .aux 及其 ``\\@input{...}`` 引用到的章节 .aux（去重、保序）。

    去重键用文件身份而不是 ``Path.resolve()``：后者每个路径都要逐段
    ``lstat``，而这里每次编译会话要跑多遍（见 ``pathid`` 模块头注释）。
    """
    result: list[Path] = []
    seen: set[tuple[str, ...]] = set()

    def add(path: Path) -> None:
        st = stat_or_none(path)
        if st is None or not stat.S_ISREG(st.st_mode):
            return
        key = file_key(path, st)
        if key not in seen:
            seen.add(key)
            result.append(path)

    add(main_aux)
    if not main_aux.is_file():
        return result
    for name in re.findall(r"\\@input\{([^}]*)\}", read_text(main_aux)):
        target = Path(name.strip())
        if not target.is_absolute():
            target = main_aux.parent / target
        add(target)
    return result


def resolve_tool_input(raw: str, root: Path) -> Path | None:
    """把一个工具输入名解析成真实存在的文件（相对引擎工作目录）。"""
    name = raw.strip()
    if not name:
        return None
    candidate = Path(name.replace("\\", "/"))
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    probes = [root / candidate]
    if not candidate.suffix:
        probes.extend(root / f"{candidate}{suffix}" for suffix in (".bib", ".bst"))
    for probe in probes:
        if probe.is_file():
            return probe
    return None


def tool_input_files(project_name: str, auxdir: str, jobname: str) -> list[Path]:
    """从 ``.aux`` / ``.bcf`` 解析 BibTeX/Biber 的数据库与样式输入。

    解析不完整（没有 ``\\bibdata``/``datasource``）时返回空列表，由调用方按
    后缀做保守兜底扫描：宁可多编译一次，也不能漏掉作者改过的文献。
    """
    root = Path.cwd()
    names: list[str] = []
    main_aux = Path(auxdir) / f"{jobname}.aux"
    if not main_aux.is_file():
        main_aux = Path(f"{jobname}.aux")
    for aux_path in aux_chain(main_aux):
        text = read_text(aux_path)
        for match in BIBDATA_RE.finditer(text):
            names.extend(part for part in match.group(1).split(","))
        for match in BIBTEX_STYLE_PATTERN.finditer(text):
            names.append(match.group(1))

    bcf_candidates = [Path(auxdir) / f"{jobname}.bcf", Path(f"{jobname}.bcf")]
    for bcf in bcf_candidates:
        if bcf.is_file():
            names.extend(BCF_DATASOURCE_RE.findall(read_text(bcf)))
            break

    paths: list[Path] = []
    seen: set[tuple[str, ...]] = set()
    for raw in names:
        resolved = resolve_tool_input(raw, root)
        if resolved is None:
            continue
        key = file_key(resolved)
        if key not in seen:
            seen.add(key)
            paths.append(resolved)
    return paths


def scan_tool_inputs() -> list[Path]:
    """没有可信解析结果时的兜底：扫描项目内常见的工具输入文件。

    用 ``walk_project_tree`` 而不是 ``rglob("*")``：目录项在下降前就被剪掉
    （隐藏目录/输出目录/带 ``.pytexmkrc`` 的兄弟子项目），不必先枚举整棵树
    再按 ``parts`` 过滤。
    """
    return list(walk_project_tree(Path.cwd(), suffixes=TOOL_INPUT_SUFFIXES))


def fls_inputs(project_name: str, auxdir: str) -> list[Path]:
    """解析 ``-recorder`` 生成的 .fls 中的 INPUT 行（真实参与编译的文件）。

    ``.fls`` 里的路径本来就是引擎给出的绝对路径，这里只做**词法**规范化
    （``normpath``）与一次 ``stat``：

    * 不再对每条记录 ``resolve()``（1000 条 INPUT 在 Windows 上 ≈0.26 s）；
    * 同一次 ``stat`` 同时给出“是否普通文件”与去重身份（见 ``pathid``）；
    * INPUT/OUTPUT 用身份比较，符号链接或大小写变体不会让产物混进依赖清单。
    """
    for candidate in (Path(auxdir) / f"{project_name}.fls", Path(f"{project_name}.fls")):
        if not candidate.exists():
            continue
        workdir = Path.cwd()
        inputs: dict[tuple[str, ...], Path] = {}
        outputs: set[tuple[str, ...]] = set()
        for kind, raw in iter_fls_records(candidate):
            try:
                path = Path(raw) if Path(raw).is_absolute() else workdir / raw
                path = Path(os.path.normpath(path))
            except OSError, ValueError:
                continue
            if kind == "PWD":
                workdir = path
                continue
            if kind == "OUTPUT":
                outputs.add(file_key(path))
                continue
            st = stat_or_none(path)
            if st is None or not stat.S_ISREG(st.st_mode):
                continue
            inputs.setdefault(file_key(path, st), path)
        return [path for key, path in inputs.items() if key not in outputs]
    return []


def _unique_paths(paths, seen: set[tuple[str, ...]]):
    """按文件身份去重后产出路径，保持输入顺序。"""
    for path in paths:
        key = file_key(path)
        if key in seen:
            continue
        seen.add(key)
        yield path


def _project_fls_inputs(project_name: str, auxdir: str | None, fls_name: str | None) -> list[Path]:
    """找到项目的 .fls 并解析 INPUT；不存在时返回空列表。"""
    stem = fls_name or project_name
    for candidate in (Path(auxdir or ".") / f"{stem}.fls", Path(f"{stem}.fls")):
        if candidate.exists():
            return fls_inputs(stem, auxdir or ".")
    return []


def _fallback_source_files(project_name: str, stem: str, seen: set[tuple[str, ...]]):
    """没有 .fls 时按后缀兜底扫描，排除主输出 PDF。"""
    cwd = Path.cwd()
    # 主输出 PDF 也是 .pdf，但它不是“输入依赖”；只按路径身份排除根目录的
    # <jobname>.pdf，不能按后缀把 \includegraphics 引用的 PDF 图片一并跳过。
    output_pdf_names = {f"{project_name}.pdf", f"{stem}.pdf"}
    for path in walk_project_tree(cwd, suffixes=SOURCE_SUFFIXES):
        if path.parent == cwd and path.name in output_pdf_names:
            continue
        key = file_key(path)
        if key in seen:
            continue
        seen.add(key)
        yield path


def iter_source_files(project_name: str, auxdir: str | None = None, fls_name: str | None = None):
    """参与"源是否变过"判断的文件集合（C1）。

    组合三类来源，去重后逐个产出：
      1. 任意深度的 ``.tex``（与 ``iter_tex_sources`` 相同的排除规则）；
      2. ``-recorder`` 的 ``.fls`` 里 INPUT 记录的真实依赖（图片、宏包、bib…）；
      3. 没有 .fls（首次编译/被清理）时，按后缀兜底扫描常见资源类型。

    ``fls_name`` 是 TeX jobname（``--jobname`` 时 ``<jobname>.fls``），
    源文件枚举仍以 ``project_name`` 为准。

    去重键是 ``file_key``（优先 dev+inode），不再是 ``resolve()`` 后的字符串：
    后者让每个文件都要走一遍逐段 ``lstat``，而这正是“跳过编译”路径上
    Python 侧最大的单项开销。
    """
    seen: set[tuple[str, ...]] = set()
    stem = fls_name or project_name

    yield from _unique_paths(iter_tex_sources(project_name), seen)

    fls_paths = _project_fls_inputs(project_name, auxdir, fls_name)
    yield from _unique_paths(fls_paths, seen)

    # 外部工具的实际输入独立于 .fls：BibTeX 从 .aux 的 \bibdata/\bibstyle，
    # Biber 从 .bcf 的 datasource 读取。解析不到时按后缀保守兜底。
    tool_inputs = tool_input_files(project_name, auxdir or ".", stem)
    if not tool_inputs:
        tool_inputs = scan_tool_inputs()
    yield from _unique_paths(tool_inputs, seen)

    if fls_paths:
        return  # .fls 已经给出真实依赖清单，无需再做后缀兜底扫描

    yield from _fallback_source_files(project_name, stem, seen)


def iter_tex_sources(project_name: str):
    """枚举参与编译的 ``.tex`` 源文件。

    只看**当前工作目录**（``pytexmk -s`` 会先 chdir 到子项目目录）：
      * 主文件 ``<project>.tex``
      * 任意深度的 ``*.tex``，但跳过隐藏目录、输出/辅助目录，
        以及**带独立 ``.pytexmkrc`` 的子项目目录**

    为什么排除子项目：论文仓库里往往还躺着 ``Cover/``、``Review/`` 这类
    各自带主文件和配置的独立项目，它们编译出的是另一个 PDF，改动它们不该
    触发本项目重编译。判定依据是"该目录有自己的 ``.pytexmkrc``"——这比硬编码
    目录名可靠，用户自定义的子项目也能被正确识别。

    实现上用一次 ``os.walk`` 完成“剪枝 + 收集”：子项目目录在**下降前**就从
    ``dirnames`` 里摘掉，不必为每个 ``.tex`` 反复向上查 ``.pytexmkrc``，
    也不用先枚举整棵树再过滤。产出路径保持相对形式（与旧 ``rglob`` 一致）。

    扩展名匹配跟随**平台大小写规则**（``os.path.normcase``）：Windows 上
    ``MAIN.TEX`` 与旧 ``rglob("*.tex")`` 一样算源；POSIX 上 ``.TEX`` 不算源
    —— TeX 在大小写敏感文件系统上也不会去读它，把它列进源清单会让
    ``shell_escape="auto"`` 的探测和“源是否变过”的快照看到无关文件。
    """
    main_tex = Path(f"{project_name}.tex")
    seen: set[tuple[str, ...]] = set()

    if main_tex.exists():
        seen.add(file_key(main_tex))
        yield main_tex

    for path in walk_project_tree("."):
        # ``normcase`` 在 Windows 折叠大小写、在 POSIX 原样返回：正好等于
        # 旧 ``rglob("*.tex")`` 的平台语义（Windows 大小写不敏感、POSIX 敏感）
        if not os.path.normcase(path.name).endswith(".tex"):
            continue
        key = file_key(path)
        if key in seen:
            continue
        seen.add(key)
        yield path


def belongs_to_subproject(directory: Path, stop: Path, ctx: PathContext | None = None) -> bool:
    """判断 directory 是否位于某个子项目目录之内（含其本身）。

    从该目录逐级向上查找，直到当前工作目录为止；一旦遇到 ``.pytexmkrc``
    就说明它属于另一个独立项目。脚本工作目录本身的 ``.pytexmkrc`` 不算
    （那是本项目自己的配置）。

    ``ctx`` 让同一轮里的多次判定共享“目录 → 真实路径”缓存：macOS 的
    ``/private/var``、Linux 的符号链接工作目录都只需解析一次。
    """
    if ctx is None:
        ctx = PathContext(stop)
    current = ctx.real_dir(directory)
    stop_real = ctx.root_real
    while current != stop_real and stop_real in current.parents:
        if is_subproject_dir(current):
            return True
        current = current.parent
    return False
