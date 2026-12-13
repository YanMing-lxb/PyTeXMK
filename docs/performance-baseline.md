# PyTeXMK 微基准基线

测量日期：2026-12-12。用途：给不依赖 TeX 的高频纯 Python 路径一条可复现基线，
后续改动 `deps` / `batch_io` 时按同一脚本、同一机器复测 median；单次波动
超过 20% 再排查，不把单轮噪声当回归。

## 测量条件

- 机器：Windows 11（10.0.26320），Python 3.15.2，仓库源码模式（非冻结产物）。
- 脚本：`tools/quality/bench_micro.py`；临时工程含 120 个章节目录（每章一个
  `.tex` 与一个 `.png`）、根文件、文献库、样式文件、隐藏目录、`Build/` 与带
  `.pytexmkrc` 的兄弟子项目；另生成 2.28 MB 日志用于尾读。
- 每项先 warmup 2 次，再计时 5 次取 median；`iter_tex_sources` /
  `iter_source_files` 的计时包含生成器完整消费。

## 基线

| 用例 | 产出文件数 | min (ms) | median (ms) | p90 (ms) |
| --- | ---: | ---: | ---: | ---: |
| `iter_tex_sources("main")` | 121 | 17.148 | 21.039 | 23.432 |
| `iter_source_files("main")`（无 `.fls` 兜底） | 243 | 37.678 | 56.571 | 59.217 |
| `tail_file(2.28 MB)` | — | 0.118 | 0.126 | 0.214 |

`iter_source_files` 比 `iter_tex_sources` 慢，主要成本是每个候选文件一次
`file_key`/`stat` 去重；这是“跳过编译”判定必须付的成本，基线只用于防止
后续无意中退化成逐文件 `resolve()`。

## 复现

```powershell
uv run python tools/quality/bench_micro.py --repeat 7 --json .bench/micro.json
```

启动/冻结产物的基线见 `docs/启动性能基线.md`，两者口径不同，不要混用。
