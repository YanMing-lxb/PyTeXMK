"""
PyTeXMK

模块职责边界（五层架构 core 层）：**索引系统的声明式规则 + 命令行生成**。

  ``IndexRule`` / ``IndexSpec`` —— 一条索引规则（trigger / discover / cmd_builder）
      与它要处理的一套输入输出扩展名。
  ``INDEX_REGISTRY`` —— glossaries / nomencl / makeidx(imakeidx) 三条规则。
  三个使用方（``detector._collect_index_aux_content`` / ``index_judgment`` /
  ``run_full_detection``）统一遍历注册表，不写 ``if rule.name == ...`` 分支。

可配置项走 ``plan.IndexOptions``（由调用方传入 ``cmd_builder``），不再有
模块级可变字典，因此同一进程里多个项目 / 投稿包复编不会互相串味。
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..shared.plan import IndexOptions


@dataclass(frozen=True, slots=True)
class IndexRule:
    """索引系统注册表的一条规则（glossaries / nomencl / makeidx / imakeidx）。

    原先用 dict 存放三个 callable，取值靠 `rule["trigger"](...)` 这类字符串下标，
    键名拼错、少写一个键都只有在运行到那条分支时才会暴露；改成不可变 dataclass 后
    键名由属性访问约束，IDE / 类型检查可直接跳转，且 slots 让实例更省内存。
    `discover` 返回 list[IndexSpec]，`cmd_builder` 返回 [显示名, shell 命令]。
    """

    name: str
    #: (jobname, 主 .aux 内容, auxdir) → 该索引系统本轮是否需要跑
    trigger: Callable[[str, str, Path], bool]
    #: (jobname, 主 .aux 内容, .log 内容, auxdir) → 本轮的每一套索引
    discover: Callable[[str, str, str, Path], list[IndexSpec]]
    #: (jobname, spec, 索引配置) → [显示名, shell 命令]
    cmd_builder: Callable[[str, IndexSpec, IndexOptions], list[str]]


@dataclass(frozen=True, slots=True)
class IndexSpec:
    """索引系统的一套「输入扩展名 / 输出扩展名 / 透传上下文」。

    ``stem`` 是索引文件名的主干，``None`` 表示与 jobname 同名（makeidx 默认、
    nomencl、glossaries 都是这种）。imakeidx 的命名索引（``\\makeindex[name=author]``）
    会产出 ``author.idx`` / ``author.ind``，主干与 jobname 不同，必须显式带上。
    """

    ext_in: str
    ext_out: str
    ctx: object = None
    stem: str | None = None

    def in_name(self, jobname: str) -> str:
        return f"{self.stem or jobname}.{self.ext_in}"

    def out_name(self, jobname: str) -> str:
        return f"{self.stem or jobname}.{self.ext_out}"


# ── 索引系统注册表（数据驱动） ──────────────────────────────────────────
# 三条使用方（_index_aux_content_get / index_judgment / run_full_detection）
# 统一遍历注册表，不包含任何 "if rule['name'] == ..." 特殊分支。
#
# 每条规则必须提供三个 callable（无可选字段，见下方 IndexRule / IndexSpec）：
#   trigger(proj, aux_content) -> bool
#     决定该索引系统是否参与本项目的编译流程。
#     基于文件扩展名（nomencl/makeidx）或 .aux 内容（glossaries）都可以。
#
#   discover(proj, aux_content, log_content) -> list[IndexSpec]
#     返回该索引系统要处理的每一套 (输入扩展名, 输出扩展名, 命令生成上下文)。
#     glossaries 因为一个项目可能有多个 glossary 类型（main/acronym/symbols/自定义），
#     所以 discover 返回多个 IndexSpec；其余系统固定返回 1 个。
#     ctx 是传递给 cmd_builder 的透传参数，类型由各规则自己定义。
#
#   cmd_builder(proj, ext_o, ext_i, ctx) -> list
#     返回两条元素：[display_name, shell_command_string]。
#
# 新增一种索引系统时，只需在 INDEX_REGISTRY 里追加一条 IndexRule，
# 三个 callable 都在 registry 内部完成行为封装，使用方零修改。
#   这样所有 glossary 类型（含自定义）都能自动发现。

# glossaries 的 \\@newglossary 行有两种格式：
#   带可选方括号参数：\\@newglossary[alg2]{grafik}{acr2}{acn2}{Grafikpakete}
#   不带方括号参数：  \\@newglossary{main}{gls}{glo}{Glossary}
# 方括号内常写 .alg（glossary log）的扩展名，同时也可以携带 backend 标记（xindy）。
# 使用命名分组：discover 里按语义取值（match.group("glo")），
# 而不是记住「第 5 个组是 glo、第 4 个组是 gls」这类位置约定。
_NGLOSSARY_PATTERN = re.compile(
    r"\\@newglossary(?:\[(?P<opts>[^\]]*)\])?"
    r"\{(?P<name>[^{}]+)\}\{(?P<glg>[^{}]+)\}\{(?P<gls>[^{}]+)\}\{(?P<glo>[^{}]+)\}"
)

# xindy 后端的 .xdy 文件标记：当 \\@newglossary 方括号参数中含 "xindy" 字样、
# 或 .aux 中出现 \\xindyLoadHyphFile / \\XindySetup 等宏时，说明 glossaries 使用 xindy 后端。
_XINDY_IN_BRACKET = re.compile(r"xindy", re.IGNORECASE)
_XINDY_AUX_MACRO = re.compile(r"\\xindy|\\Xindy", re.IGNORECASE)


def _detect_xindy_language(log_content: str) -> str:
    """从 LaTeX .log 推断 xindy 语言参数，默认 english。

    推断优先级：
      1. ctex / xeCJK 中文文档 → ``simplified-chinese``（旧版只认 polyglossia/babel，
         ctex 文档会错误地退化成 english，中文索引排序全部乱掉）
      2. polyglossia 包加载行 → 语言名
      3. babel 包最后一次加载行 → 语言名
      4. 都没有 → "english"
    """
    if re.search(r"Package: (?:ctex|xeCJK)", log_content) or re.search(
        r"ctex(?:art|book|rep|beamer)?\.(?:cls|sty)", log_content
    ):
        return "simplified-chinese"

    # polyglossia: "Package polyglossia Info: ... Setting default language to English."
    # 语言名可能是多词（Brazilian Portuguese）、带连字符（simplified-chinese）
    # 或带变音符（Français，含分解写法 e + U+0301）；用 Unicode 字母而不是
    # [A-Za-z]，否则会静默退回 english。组合用变音符 U+0300–U+036F 单独放行。
    m = re.search(
        r"Setting default language to "
        r"([^\W\d_][\w\u0300-\u036f-]*(?: [\w\u0300-\u036f-]+)*)\.",
        log_content,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).split()[0].lower()

    # babel: "Package babel Info: Using the language definitions for `english'."
    # 先认 babel 的完整提示语，避免日志里其它 "for `...'" 文本（宏包说明、
    # 用户 \typeout）冒充语言名；只有旧版 babel 没有这句提示时才退回宽匹配。
    matches = list(
        re.finditer(
            r"Using the language definitions? for `([^']+)'",
            log_content,
        )
    )
    if not matches:
        matches = list(
            re.finditer(
                r"for `([^\W\d_][\w\u0300-\u036f-]*)'",
                log_content,
            )
        )
    if matches:
        # babel 可能加载多语言，取最后一次（通常是主语言）
        return matches[-1].group(1).lower()

    return "english"


def _resolve_glossaries_backend(
    proj: str, bracket_arg: str | None, aux_content: str, log_content: str, auxdir: Path | str = "."
) -> dict[str, str]:
    """为单个 glossary 类型判断后端（makeindex vs xindy）并返回参数。

    返回 dict 含：
      backend : "makeindex" | "xindy"
      lang    : （仅 xindy）语言参数
    判断条件（任一命中即 xindy）：
      1. ``<proj>.xdy`` 存在（CWD 或 auxdir）—— glossaries 只在 xindy 后端写它，
         makeindex 后端写的是 ``<proj>.ist``，这是最可靠的文件级信号
      2. \\@newglossary 方括号参数含 "xindy"
      3. .aux 中有 xindy 专属宏
    """
    is_xindy = Path(f"{proj}.xdy").exists() or (Path(auxdir) / f"{proj}.xdy").exists()
    if not is_xindy and bracket_arg and _XINDY_IN_BRACKET.search(bracket_arg):
        is_xindy = True
    if not is_xindy and _XINDY_AUX_MACRO.search(aux_content):
        is_xindy = True

    if is_xindy:
        return {"backend": "xindy", "lang": _detect_xindy_language(log_content)}
    return {"backend": "makeindex", "lang": "english"}


# ── Registry 辅助函数（各规则的 trigger / discover / cmd_builder 工厂） ────


def _glossaries_trigger(proj: str, aux_content: str, _auxdir: Path) -> bool:
    """glossaries 触发条件：.aux 中存在 \\@newglossary 行。"""
    return bool(_NGLOSSARY_PATTERN.search(aux_content))


def glossaries_discover(proj: str, aux_content: str, log_content: str, auxdir: Path) -> list[IndexSpec]:
    """发现 .aux 中所有 glossary 类型（可能多套：main / acronym / 自定义 ...）。

    glossaries v4+ 的 \\@newglossary 行格式：
        \\@newglossary[alg2]{grafik}{acr2}{acn2}
                      ↑opt bracket  ↑name  ↑glg  ↑gls  ↑glo
                      (可选)       类型名 log  输出  输入

    返回 list[IndexSpec]，ext_in = glo_ext，ext_out = gls_ext。
    ctx 是 cmd_builder 所需的 backend dict + 类型名称。
    """
    results: list[IndexSpec] = []
    for match in _NGLOSSARY_PATTERN.finditer(aux_content):
        bracket_arg = match.group("opts")
        name = match.group("name")
        glg = match.group("glg")
        backend = _resolve_glossaries_backend(proj, bracket_arg, aux_content, log_content, auxdir)
        results.append(
            IndexSpec(
                ext_in=match.group("glo"),
                ext_out=match.group("gls"),
                ctx={
                    "backend": backend,
                    "name": name,
                    "glg": glg,  # cmd_builder 可能需要（xindy 的 .xdy 等）
                },
            )
        )
    return results


def _index_glossaries_cmd_builder_v2(proj: str, spec: IndexSpec, options: IndexOptions) -> list[str]:
    """glossaries v2：spec.ctx 里携带 backend + glossary 名称 + glg。

    参数语义（统一）：
        spec.ext_out = gls_out  (输出扩展名：gls / acr / 自定义)
        spec.ext_in  = glo_in   (输入扩展名：glo / acn / 自定义)
        ctx["glg"]   = log 扩展名  (glg / alg / 自定义)
    """
    ctx = spec.ctx
    backend = ctx["backend"]
    _name = ctx["name"]
    _glg = ctx.get("glg", "")
    ext_o, ext_i = spec.ext_out, spec.ext_in
    if options.glossaries_tool == "makeglossaries":
        # makeglossaries 会自己解析 .aux 里的全部 glossary 类型（含自定义/xindy），
        # 多 glossary 项目比逐个手写 makeindex/xindy 更稳；调用处会去重。
        return ["makeglossaries", f"makeglossaries {proj}"]
    if backend["backend"] == "xindy":
        return [
            f"glossaries ({_name}, xindy)",
            (f"xindy -L {backend['lang']} -I xindy -M {proj}.xdy -t {proj}.{_glg} -o {proj}.{ext_o} {proj}.{ext_i}"),
        ]
    # makeindex 后端：
    #   -s proj.ist （glossaries 自动生成的样式文件）
    #   -t proj.glg  （glossary log，有助于调试）
    #   -o proj.gls  （输出）
    #   proj.glo     （输入，注意：makeindex 不写 -i 直接接文件名）
    return [
        f"glossaries {_name}",
        f"makeindex -s {proj}.ist -t {proj}.{_glg} -o {proj}.{ext_o} {proj}.{ext_i}",
    ]


def _make_extension_trigger(extensions: list[str]):
    """工厂：基于文件扩展名存在性的 trigger。用于 nomencl / makeidx。

    必须同时查 auxdir 与 CWD：native 构建（``-output-directory``）把
    ``.nlo`` / ``.idx`` 写在 Auxiliary 里，0.5 只查 CWD 会让
    ``\\printnomenclature`` / ``\\makeindex`` 在默认配置下永不触发。
    """

    def trigger(proj: str, _aux_content: str, auxdir: Path) -> bool:
        for ext in extensions:
            file_name = f"{proj}{ext}"
            if (Path() / file_name).exists() or (Path(auxdir) / file_name).exists():
                return True
        return False

    return trigger


def _make_fixed_discover(ext_i: str, ext_o: str):
    """工厂：固定 ext_i / ext_o 的 discover。nomencl 只有一套。"""

    def discover(_proj: str, _aux_content: str, _log_content: str, _auxdir: Path) -> list[IndexSpec]:
        return [IndexSpec(ext_in=ext_i, ext_out=ext_o)]

    return discover


def _discover_index_stems(auxdir: Path | str) -> list[str]:
    """收集所有 ``*.idx`` 的主干（按名排序，去重）。

    覆盖 makeidx 与 imakeidx：``\\makeindex`` 写 ``<jobname>.idx``，
    而 ``\\makeindex[name=author]`` 写 ``author.idx``——这是过去只按 jobname
    拼文件名时被整个漏掉的一类。glossaries 用 ``.glo/.acn``、nomencl 用
    ``.nlo``，都不会落进这里，因此不需要额外的排除规则。
    """
    stems = {path.stem for base in (Path(), Path(auxdir)) for path in base.glob("*.idx") if path.is_file()}
    return sorted(stems)


def _makeidx_trigger(proj: str, _aux_content: str, auxdir: Path) -> bool:
    """makeidx / imakeidx：只要存在任意 ``*.idx`` 就触发。

    不能只查 ``<jobname>.idx``：imakeidx 只写 ``\\makeindex[name=author]``
    而不写默认 ``\\makeindex`` 时，磁盘上只有 ``author.idx``，旧 trigger
    会让整条 makeidx 规则静默跳过。
    """
    return bool(_discover_index_stems(auxdir))


def _makeidx_discover(proj: str, _aux_content: str, _log_content: str, auxdir: Path) -> list[IndexSpec]:
    """makeidx / imakeidx：每个 ``*.idx`` 一套 spec（命名索引各自一个主干）。"""
    stems = _discover_index_stems(auxdir)
    if not stems:
        # 触发条件已保证至少有一个 .idx；这里兜底成 jobname，避免空列表
        # 让"索引未生成"这类首次编译场景失去判断依据。
        return [IndexSpec(ext_in="idx", ext_out="ind")]
    return [IndexSpec(ext_in="idx", ext_out="ind", stem=stem) for stem in stems]


def _makeidx_cmd_builder(proj: str, spec: IndexSpec, _options: IndexOptions) -> list[str]:
    """makeidx / imakeidx：``makeindex <stem>.idx``，输出默认落在同名 ``.ind``。"""
    stem = spec.stem or proj
    # 命名索引在时长统计表里带上主干名，否则多个索引会显示成同一条 "makeidx"
    display = "makeidx" if stem == proj else f"makeidx ({stem})"
    return [display, f"makeindex {stem}.{spec.ext_in}"]


def quote_cmd_path(path: str) -> str:
    """命令串里的路径：含空白时加引号，供后续分词还原成一个参数。"""
    return f'"{path}"' if any(ch.isspace() for ch in path) else path


def _nomencl_cmd_builder(proj: str, spec: IndexSpec, options: IndexOptions) -> list[str]:
    """nomencl 命令：样式文件取自 ``[index] index_style_file``，不再硬编码。

    样式文件可能是 ``C:\\Program Files\\...\\nomencl.ist`` 这类带空格的绝对
    路径，命令串里必须加引号，否则分词后会被拆成两个参数。
    """
    ist = quote_cmd_path(str(options.nomencl_ist))
    return [
        "nomencl",
        f"makeindex -s {ist} -o {proj}.{spec.ext_out} {proj}.{spec.ext_in}",
    ]


# ── 索引系统注册表（数据驱动） ─────────────────────────────────────────

INDEX_REGISTRY: tuple[IndexRule, ...] = (
    IndexRule(
        name="glossaries",
        trigger=_glossaries_trigger,
        discover=glossaries_discover,
        cmd_builder=_index_glossaries_cmd_builder_v2,
    ),
    IndexRule(
        name="nomencl",
        trigger=_make_extension_trigger([".nlo"]),
        discover=_make_fixed_discover("nlo", "nls"),
        cmd_builder=_nomencl_cmd_builder,
    ),
    IndexRule(
        name="makeidx",
        trigger=_makeidx_trigger,
        discover=_makeidx_discover,
        cmd_builder=_makeidx_cmd_builder,
    ),
)
