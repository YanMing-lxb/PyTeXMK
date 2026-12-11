"""检测器 facade：按缓存/快照/文献/索引/日志组合 mixin。"""

from .bib import DetectorBibMixin
from .cache_aux import DetectorAuxSnapshotMixin, DetectorCacheMixin
from .index import DetectorIndexMixin
from .log import DetectorLogMixin


class CompilationDetector(
    DetectorCacheMixin,
    DetectorAuxSnapshotMixin,
    DetectorBibMixin,
    DetectorIndexMixin,
    DetectorLogMixin,
):
    """六维检测 facade：方法按缓存/快照/文献/索引/日志拆到 mixin，公开 API 不变。"""

