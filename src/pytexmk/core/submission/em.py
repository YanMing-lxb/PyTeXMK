"""Editorial Manager 平铺包的稳定常量与异常。"""

EM_PRESET = "em"


EM_FIGURE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".eps", ".pdf", ".svg", ".tif", ".tiff", ".gif"}
)


EM_MANUSCRIPT_SUFFIXES = frozenset(
    {
        ".tex", ".bib", ".bbl", ".bst", ".cls", ".clo", ".sty", ".cfg", ".def",
        ".bbx", ".cbx", ".lbx", ".ist", ".xdy", ".nlo", ".nls", ".ilg", ".idx",
        ".ind", ".glo", ".gls", ".glg", ".alg", ".acn", ".acr", ".glstex",
    }
)


EM_KNOWN_SUFFIXES = EM_FIGURE_SUFFIXES | EM_MANUSCRIPT_SUFFIXES


EM_OFFICIAL_SUFFIXES = EM_FIGURE_SUFFIXES | {
    ".tex", ".bib", ".bbl", ".bst", ".cls", ".clo", ".sty", ".cfg", ".def",
    ".bbx", ".cbx", ".lbx", ".nlo", ".nls", ".ilg",
}


EM_INDEX_ARTIFACT_SUFFIXES = {
    ".idx", ".ind", ".glo", ".gls", ".glg",
    ".alg", ".acn", ".acr", ".glstex",
}


EM_OFFICIAL_INDEX_SUFFIXES = {".nlo", ".nls", ".ilg"}


class EmPackError(Exception):
    """EM 打包阻断：冲突 / 非法名 / 动态路径无法解析 / 必备产物缺失。"""

    def __init__(self, message: str, *, task: str = "", missing: list[str] | None = None):
        super().__init__(message)
        self.task = task
        self.missing = missing or []


__all__ = [
    "EM_FIGURE_SUFFIXES",
    "EM_INDEX_ARTIFACT_SUFFIXES",
    "EM_KNOWN_SUFFIXES",
    "EM_MANUSCRIPT_SUFFIXES",
    "EM_OFFICIAL_INDEX_SUFFIXES",
    "EM_OFFICIAL_SUFFIXES",
    "EM_PRESET",
    "EmPackError",
]
