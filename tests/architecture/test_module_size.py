"""单文件尺寸闸：任一源文件不得超过 750 行。

阈值来自本次重构的验收标准：上帝模块拆除后，单文件应保持在可一次读完、
可独立评审的规模内。新增功能若逼近阈值，优先按职责拆分，而不是调高阈值。
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "pytexmk"
MAX_LINES = 750


def test_no_module_exceeds_750_lines():
    oversized = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        count = len(path.read_text(encoding="utf-8").splitlines())
        if count > MAX_LINES:
            oversized.append(f"{path.relative_to(PACKAGE_ROOT)}: {count}")
    assert not oversized, "以下模块超过 750 行：\n" + "\n".join(oversized)
