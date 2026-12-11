"""投稿包子系统的共享数据模型。

这些 dataclass 被 collect / compat / em / verify / pack 多端引用；集中定义后，
各实现模块只依赖本模块，不再互相为“拿一个类型”而串联。
"""

from dataclasses import dataclass, field
from pathlib import Path

from ..reporting.diagnostics import LogSummary


@dataclass
class CompatReport:
    """pdflatex 兼容性体检结果：只报问题，不做任何改写。"""

    #: 非 ASCII 字符 → 出现次数（提交副本原样保留，需用户自己改成 ASCII 写法）
    non_ascii_chars: dict[str, int] = field(default_factory=dict)
    incompatible_packages: dict[str, str] = field(default_factory=dict)  # 宏包 → 原因
    tex_files: list[Path] = field(default_factory=list)
    #: 字符 → 前若干处 ``文件:行号``，写进诊断日志供排查
    char_locations: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.non_ascii_chars and not self.incompatible_packages


@dataclass
class EmEntry:
    """指南清单中的一个包内条目。"""

    flat: str
    rel: str
    kind: str
    em_type: str
    purpose: str
    order: int = 0
    #: 用途排序优先级：主稿 0 / 源码样式 1 / 表格 2 / 索引产物 3 / 插图 4
    purpose_rank: int = 1


@dataclass
class EmValidation:
    """候选 ZIP 本机编译验证结果。

    ``ok`` 只反映**阻断级**检查：编译进程错误、未生成 PDF、缺失文件。
    未定义交叉引用 / 文献引用属**告警级**，仅记录在 ``undefined_refs`` /
    ``undefined_citations``，不置 ``ok=False``，候选包照常发布。
    """

    ok: bool = True
    engine: str = ""
    engine_version: str = ""
    distribution: str = ""
    backends: list[str] = field(default_factory=list)
    pdf_pages: int | None = None
    undefined_refs: list[str] = field(default_factory=list)
    undefined_citations: list[str] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    error: str = ""
    #: 本次解包验证构建跑了几轮（读验证目录的共享状态；缺失为 None）
    rounds: int | None = None
    #: 逐轮 LaTeX 耗时（秒），顺序与编译轮次一致；无回调时为空
    round_times: list[float] = field(default_factory=list)
    #: 验证日志的诊断计数；日志不可用时 ``summary_available=False``
    summary_available: bool = True
    summary_errors: int = 0
    summary_warnings: int = 0
    summary_typesetting: int = 0
    #: 结构化诊断结果（面板在后处理段按需渲染）
    warning_summary: LogSummary | None = None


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
