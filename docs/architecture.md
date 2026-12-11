# PyTeXMK 架构设计文档

> 当前基线：**2026-12-11**，`src/pytexmk` 共 **102** 个 Python 文件（含 `__init__.py` 与
> 数据/语言包占位）。本文描述 **1.2.18 重构后** 的五层结构与 import 纪律，不再是
> v1.2.5 的历史快照。模块行数以当前源码为准；行为契约以 `tests/contract/` 为准。

---

## 1. 五层依赖图

目标结构：**`cli → core → config → io → base`**，只允许上层 import 下层，禁止反向。

```
┌──────────────────────────────────────────────────────────────┐
│ L4  cli/       命令行入口、参数、分派、面板、批处理与监视     │
│     __main__  cli_args  workflow  bootstrap  build  clean     │
│     pack  panel  state  cli_batch  batch_worker  cli_watch     │
│     cli_early  cli_report  inspect  output  diagnostics_view   │
│     timing_view  pdf_view                                      │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L3  core/      编译计划、收敛引擎、检测、交付、诊断、投稿包   │
│     plan  engine  runner  detector  signals  delivery        │
│     diagnostics  reports  preflight  project  context        │
│     deps  indextools  integrity  draft  state  subprojects   │
│     submission/{model,compat,collect,verify,em,pack}         │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L2  config/    TOML 加载、rc 文本层、schema 校验              │
│     loader  rc  schema                                        │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L1  io/        文件、路径、进程、PDF、TeX 文件、目录布局      │
│     file_ops  paths  process  command  pdf  texfiles  layout  env │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L0  base/      退出码、i18n、日志/控制台、消息、布局、计时、端口、版本 │
│     exit  i18n  console  messages  layout  output  timing  version │
└──────────────────────────────────────────────────────────────┘
```

根包 `__init__.py` / `__main__.py` 是公共壳：只做惰性转发与 `python -m pytexmk` 入口，
不参与上面的层间依赖统计。

**当前边计数（AST 静态统计，2026-12-11）**：

| 源 → 目标 | 边数 |
|---|---:|
| `cli → core` | 21 |
| `cli → config` | 5 |
| `cli → io` | 8 |
| `cli → base` | 59 |
| `core → config` | 1 |
| `core → io` | 21 |
| `core → base` | 31 |
| `config → io` | 2 |
| `config → base` | 3 |
| `io → base` | 7 |

不存在任何反向边；`core` 不 import `cli`，也不直接 import `argparse` / `rich` / `sys.exit`。
`core` / `io` 不再直接 import `base.console` / `base.messages`：用户可见输出经
`base.output.OutputPort` 描述，Rich 排版集中在 `cli/output.py`、`cli/diagnostics_view.py`、
`cli/timing_view.py` 与 `cli/pdf_view.py`。因此 core 的核心逻辑可在无终端环境复用。

---

## 2. 三个核心契约

| 契约 | 位置 | 作用 |
|---|---|---|
| `BuildPlan` | `core/plan.py` | 一次编译的完整输入（项目名、引擎、落点、开关、索引配置、`force_rebuild`）。CLI 只负责组装，core 只读计划。 |
| `BuildOutcome` | `core/engine.py` | 一次收敛编译的**事实结果**：`runtime`（计时键值）、`stop_reason`、`rounds`。不参与判定；`build_key` / `fingerprint` / `dims` / `converged` / `sources` / `diagnostics` 等完整轮次信息由 `BuildState` 持久化。 |
| `PyTeXMKError` | `base/exit.py` | core 表达“以某退出码结束”的唯一异常；CLI 边界统一捕获并调用 `exit_pytexmk(code)`。 |

`IndexOptions` 随 `BuildPlan` 传递，不再有模块级 `_INDEX_OPTIONS` / `configure_index()`。
`BuildState.save_round` 的落盘字段保持原样：`fingerprint` / `round` / `dims` /
`artifacts` / `converged` / `stop_reason` / `build_key` / `signals` / `sources` /
`diagnostics` / `shell_escape`。

---

## 3. 模块矩阵

行数为当前文件行数（`wc -l` 口径）；只列有运行时职责的模块，`__init__.py` 占位与
`data/`、`locale/` 资源不计入职责表。

### 3.1 CLI（L4，21 个功能模块）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `cli/__main__.py` | 148 | 进程入口：UTF-8 硬兜底、`--version` 快速路径、`--batch-worker` 分派、`KeyboardInterrupt` 收口 |
| `cli/cli_args.py` | 406 | 27 个命令行选项、帮助页、互斥与未知参数校验 |
| `cli/workflow.py` | 132 | 唯一分派层：早退出 → `-ap` → watch → 清理 → 报告 → explain → 编译 |
| `cli/bootstrap.py` | 406 | 子项目解析、进入工作根、主文件/魔法注释扫描、配置与命令行合并 |
| `cli/build.py` | 398 | 编译计划组装、预检、编译执行、产物归档、收尾 |
| `cli/clean.py` | 303 | `-c/-C/-ca/-Ca` 四条清理路径与完成面板 |
| `cli/pack.py` | 393 | `-sp` 投稿包编排、验证摘要与失败面板 |
| `cli/panel.py` | 215 | `CuratedPanel` 三阶段实时面板 |
| `cli/state.py` | 154 | `WorkflowState` 六组合对象与后缀常量 |
| `cli/cli_batch.py` | 490 | `-ap` 串行/并发调度、worker 池、结果汇总 |
| `cli/batch_command.py` | 91 | 批处理子进程参数复制与命令行构造 |
| `cli/batch_io.py` | 123 | 批处理子进程尾部日志、ANSI 清理与一次性回退执行 |
| `cli/batch_worker.py` | 80 | `--batch-worker` 常驻子进程协议（仅 `__main__` 引用） |
| `cli/cli_watch.py` | 289 | `--watch` / `-ap -w` 快照轮询与去抖 |
| `cli/cli_early.py` | 134 | `-i/-iu/-ls/--show-config` 早退出子命令 |
| `cli/cli_report.py` | 68 | `-r` 从最近日志生成报告 |
| `cli/inspect.py` | 109 | `-sc` 配置展示与 `-e` 编译解释 |
| `cli/output.py` | 72 | `OutputPort` 的 Rich 适配器 |
| `cli/diagnostics_view.py` | 64 | 成功/失败诊断纯文本块的终端落位 |
| `cli/timing_view.py` | 205 | 耗时统计表、双列统计表与运行总时长 |
| `cli/pdf_view.py` | 67 | PDF 修复结果的终端展示 |

### 3.2 core（L3，44 个功能模块）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/plan.py` | 94 | `BuildPlan` / `BuildPaths` / `IndexOptions` |
| `core/engine.py` | 671 | `run(plan) -> BuildOutcome` 收敛循环；`_ToolRunner` 承担文献/索引调度 |
| `core/runner.py` | 560 | `CompileLaTeX` 单次执行、外部工具调用、命令构造 |
| `core/detector.py` | 750 | `CompilationDetector` facade：缓存/文献/索引/日志拆为 mixin |
| `core/signals.py` | 272 | 日志正则表、信号分类事实、辅助文件读取/归一化原语 |
| `core/delivery.py` | 560 | 复用判定、产物捕获/发布/归档、过期 SyncTeX 清理 |
| `core/diagnostics.py` | 435 | pytexlogs 诊断分析（只返回结构化结果，不生成终端文本） |
| `core/reports.py` | 232 | `-r` 报告数据组装 |
| `core/preflight.py` | 384 | 编译前静态检查 |
| `core/project.py` | 380 | 主文件判定、魔法注释、草稿改写入口 |
| `core/context.py` | 333 | 子项目上下文解析与三类项目异常 |
| `core/deps.py` | 325 | `.fls` 依赖收集与文献依赖 |
| `core/indextools.py` | 334 | 索引触发/发现/命令构造注册表 |
| `core/integrity.py` | 180 | 辅助文件截断修复 |
| `core/draft.py` | 47 | `\documentclass` 草稿选项纯文本规则 |
| `core/state.py` | 319 | `BuildState` 构建基线持久化 |
| `core/subprojects.py` | 22 | 子项目公开入口 facade |
| `core/subproject_scan.py` | 347 | 主 `.tex` 扫描、标签分配与条目构造 |
| `core/subproject_merge.py` | 193 | 手写条目合并与 `[subprojects]` 写回 |
| `core/submission/` | 2230 | 投稿包六拆：`model` 106 / `collect` 215 / `compat` 188 / `verify` 434 / `em` 599 / `pack` 657 / `__init__` 31 |

### 3.3 config（L2）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `config/loader.py` | 169 | 默认/用户/项目三层 TOML 合并 |
| `config/rc.py` | 291 | `.pytexmkrc` 行解析、转义、渲染、写回 |
| `config/schema.py` | 149 | 配置键与取值校验 |

### 3.4 io（L1，8 个功能模块）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `io/file_ops.py` | 231 | 原子替换、移动/删除、批量清理 |
| `io/paths.py` | 141 | 应用/数据/配置目录与资源定位 |
| `io/process.py` | 546 | 子进程执行、输出捕获、环境净化（输出走 OutputPort） |
| `io/command.py` | 185 | 外部命令展示：引号、相对路径、折行与打印 |
| `io/pdf.py` | 359 | PDF 预览、页数/校验、修复（返回结构化结果） |
| `io/texfiles.py` | 283 | TeX 文件扫描与 `\input` 解析 |
| `io/layout.py` | 141 | 输出/辅助后缀与目录布局常量 |
| `io/env.py` | 143 | 子进程环境变量构造 |

### 3.5 base（L0）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `base/exit.py` | 54 | 退出码常量、`exit_pytexmk`、`PyTeXMKError` |
| `base/i18n.py` | 176 | Babel `.mo` 运行时加载、语言选择 |
| `base/console.py` | 215 | Rich 主题、`console`、日志 handler |
| `base/messages.py` | 336 | 横幅、面板、KV、折行等输出构件 |
| `base/layout.py` | 11 | 终端宽度与显示列数计算（无 Rich） |
| `base/output.py` | 107 | `OutputPort` 协议与 `NullOutput`（无 Rich） |
| `base/timing.py` | 50 | 纯计时逻辑（`Timed` / `time_count` / `ordinal`） |
| `base/version.py` | 46 | 版本号与应用名唯一来源 |

> 根包 `__init__.py` 43 行、`__main__.py` 35 行；`data/`、`locale/` 为资源目录。

---

## 4. 新代码放哪：五问决策树

1. **只与命令行入口/参数/面板/批处理有关？** → `cli/`。
2. **是编译语义、检测、交付、诊断、投稿包等业务规则？** → `core/`。
3. **只处理 TOML/rc 的读写、合并、校验？** → `config/`。
4. **只处理文件、路径、进程、PDF、TeX 文件枚举？** → `io/`。
5. **是退出码、翻译、日志/控制台、消息、计时、版本？** → `base/`。

跨层判断顺序固定为 `cli → core → config → io → base`；能放在下层就不要放上层。

尺寸与复杂度采用双层标准：

- **硬闸（CI 必须失败）**：单模块 ≤ 750 行；单类 ≤ 400 行且直接方法 ≤ 25；单函数
  ≤ 120 行；C901 ≤ 15；`__all__` 不得导出下划线私有名；不得新增测试专用兼容别名。
- **软目标（评审目标，不阻塞 CI）**：单模块 ≤ 500 行；单类 ≤ 300 行且直接方法 ≤ 20；
  单函数 ≤ 80 行；C901 ≤ 12；新增模块 fan-out 原则上不超过 12。

软目标只约束新增和本次改动的代码，存量按阶段下降；超过软目标但未超过硬闸的代码，
评审时必须说明“为什么这是一个职责”，不能靠新增 allowlist 规避。阶段性例外必须记录
文件、定义、原因、清理阶段与负责人，并在对应阶段删除。`test_module_size.py`、
`test_definition_size.py`、`test_public_api.py` 与 ruff C901 共同承担硬闸。

---

## 5. import 纪律

### 5.1 只允许向下

`cli` 可 import 全部下层；`core` 可 import `config/io/base`；`config` 可 import `io/base`；
`io` 只能 import `base`；`base` 不 import 任何上层。同层 import 允许，但不得形成环。

### 5.2 core / io 的硬边界

- 不 import `argparse`、`rich`；
- 不 import `base.console` / `base.messages`（用户可见输出走 `base.output.OutputPort`）；
- 不调用 `sys.exit`（用 `raise PyTeXMKError(code)`，由 CLI 边界收口）。

`OutputPort` 只定义语义（`message` / `line` / `command` / `separator` /
`compile_report`）；Rich 渲染由 `cli/output.py::RichOutput` 实现，测试与纯计算可用
`base/output.py::NullOutput`。样式名（`bold cyan`、`yellow` 等）只允许出现在
`cli/output.py`，core/io 只传语义级别。

### 5.3 同层协作也只走公开符号

同层/同一子包内的复用同样不得 import 下划线私有名；需要跨模块复用的规则，
在来源模块改为公开名（例如 `core.signals.read_file_content`、
`core.submission.verify.validation_warning_items`）。

函数内 import 只允许四类，且必须在 `tests/architecture/test_import_budget.py`
的 `ALLOWLIST` 登记文件、函数、模块、分类与原因：

- `optional`：`pytexlogs`、`pypdf` 等可选第三方依赖；
- `cli-dispatch`：CLI 入口/子命令延迟分派；
- `platform`：`importlib`、`subprocess`、`contextlib`、`json` 等平台能力；
- `cycle-break`：core 内部为打断循环依赖或保留替换点而延迟导入。

新增函数内 import 默认失败；白名单条目失效（对应 import 已删除）同样失败，
避免名单腐化。

### 5.4 校验方式

```powershell
uv run pytest -q tests/architecture
uv run ruff check --config pyproject.toml src tests
```

`tests/architecture/test_layering.py` 检查向上依赖、core/io 的终端 UI 依赖、
跨层/同层私有导入与运行期 import 环；`test_import_budget.py` 检查函数内
import 是否全部落在分类白名单内；`test_module_size.py` 检查 750 行上限；
`test_definition_size.py` 检查类 ≤400 行 / 方法数 ≤25、函数 ≤120 行，尺寸
allowlist 已清空，历史超限定义不再保留豁免。

---

## 6. 本次重构的关键决策

1. **先基座后上层**：S1 base → S2 io → S3 config → S4 core 项目域 → S5 编译核心 →
   S6 交付/错误传播 → S7 诊断/投稿包 → S8 CLI → S9 减法与文档。
2. **双上帝模块拆除**：`submission.py` 2119 行拆为 7 文件；`cli_compile.py` 1084 行
   拆为 `build/clean/pack`；`cli_workflow.py` 只留 130 行分派。
3. **`BuildPlan` 单一计划源**：复用判定与真正编译读同一份计划，避免两套字段拼装漂移。
4. **错误传播**：core 抛 `PyTeXMKError`，CLI 边界统一 `exit_pytexmk`；原有
   `except SystemExit` 路径不变。
5. **i18n 域不随模块改名**：`set_language("cli_workflow")` 等域字符串保持原值，
   否则英文 `.mo` 找不到译文；模块名变了，翻译域没变。
6. **公共导入面保留**：`pytexmk.cli_workflow` 由根包 `__getattr__` 继续转发到
   `pytexmk.cli.workflow`；深路径 `pytexmk.cli.cli_workflow` 不再提供。
7. **删除死能力**：`synctex.py` 是 1.3.0 起无 CLI 入口的只读连通性自检器，已整体删除；
   与 `.synctex` **产物文件**相关的归档/清理规则仍保留在 `core.delivery`。
8. **`WorkflowState` 组合化（S11）**：原约 50 个平铺字段收为 `context` / `project` /
   `build` / `submission` / `stats` / `tools` 六个 `slots=True` dataclass；不保留平铺字段
   或 `__getattr__` 兼容层。
9. **UI 边界显式化（S12/S13）**：core/io 通过 `base.output.OutputPort` 描述输出；
   diagnostics 只返回纯文本块，计时表、诊断、PDF 与子进程输出由 CLI 展示层渲染。

---

## 7. 历史文档说明

`docs/2026-11-23-源码功能分包架构建议.md`、`docs/2026-11-24-源码功能分包执行方案.md`
是重构前的调查记录，保留作决策溯源；其中出现的 `compile_engine.py`、`cli_compile.py`、
`submission.py` 等路径均为历史路径，当前以本文与源码为准。
