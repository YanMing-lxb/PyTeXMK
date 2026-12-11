"""EM 上传指南生成。"""

from pathlib import Path

from ...base.i18n import set_language
from .em import EM_OFFICIAL_SUFFIXES
from .model import EmEntry, EmValidation

_ = set_language("submission")


def build_em_guide(
    entries: list[EmEntry],
    *,
    project_name: str,
    backends: list[str],
    validation: EmValidation | None,
) -> str:
    lines = [
        _("# PyTeXMK · Editorial Manager 上传指南"),
        f"# {_('项目')}: {project_name}",
    ]
    if validation is not None:
        verdict = _("通过") if validation.ok else _("未通过")
        lines.append(f"# {_('本机编译验证')}: {verdict}")
        if backends:
            lines.append(f"# {_('运行后端')}: {', '.join(backends)}")
    lines.append("")

    lines.append(_("## 逐文件上传清单（主稿最先，图像最后）"))
    lines.append(_("顺序 | EM 类型 | 文件 | 用途"))
    lines.append("|---|---|---|---|")
    for entry in entries:
        lines.append(f"{entry.order} | {entry.em_type} | {entry.flat} | {entry.purpose}")
    lines.append("")

    review = [
        e.flat for e in entries if Path(e.flat).suffix.lower() not in EM_OFFICIAL_SUFFIXES
    ]
    if review:
        lines.append(_("## 需核对的文件"))
        lines.append(
            _(
                "- 以下格式未在 EM 官方 LaTeX 指南中列举（含索引/术语表产物），建议先按 Manuscript 归类，"
                "并核对期刊是否允许上传:"
            )
        )
        for name in review:
            lines.append(f"  - {name}")
        lines.append("")

    lines.extend(
        [
            _("## 上传说明"),
            _("- .tex 源文件（主稿与章节）属于 LaTeX source files，按 Manuscript 上传，不要归为 Supplemental。"),
            _("- 插图（含作为插图的 PDF）按 Figure 上传；其余源码、文献与样式文件按 Manuscript 上传。"),
            "",
            _("## 上传方式 A：期刊允许单独提交稿件 PDF"),
            _("1. 使用你自己核对过的 PDF 作为 Manuscript 上传。"),
            _("2. 按期刊要求上传本 ZIP 中的源文件归档。"),
            "",
            _("## 上传方式 B：由 EM 编译"),
            _("1. 按上表顺序逐文件上传，逐项核对类型与顺序。"),
            _("2. 确认主稿与源文件为 Manuscript，图像为 Figure。"),
            "",
        ]
    )
    return "\n".join(lines) + "\n"
