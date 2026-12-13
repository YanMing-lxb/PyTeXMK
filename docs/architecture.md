# PyTeXMK 架构设计文档

> 当前基线：**2026-12-14**，`src/pytexmk` 共 **115** 个 Python 文件（含 `__init__.py` 与
> 数据/语言包占位）。本文描述 **1.2.19 重构后** 的五层结构与 import 纪律，不再是
> v1.2.5 的历史快照。模块行数以当前源码为准；行为契约以 `tests/contract/` 为准。

---

## 1. 五层依赖图

目标结构：**`cli → core → config → io → base`**，只允许上层 import 下层，禁止反向。

```
┌──────────────────────────────────────────────────────────────┐
│ L4  cli/       命令行入口、参数、分派、面板、批处理与监视     │
│     __main__  cli_args  argparse_groups  workflow  bootstrap  │
│     build  clean  pack  panel  state  cli_batch  batch_command│
│     batch_io  batch_worker  cli_watch  cli_early  cli_report   │
│     inspect  output  diagnostics_view  timing_view  pdf_view   │
│     selection_view  display_paths                             │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L3  core/      core 内按域分子包，根目录只留 __init__（S25–S30）       │
│     shared/{plan,build_key,signals,deps,state}                        │
│     project/{project,context,preflight,draft,draft_lifecycle,         │
│       subprojects,subproject_scan,subproject_merge}                   │
│     tools/{external_tools,indextools,xindy}                           │
│     detection/{facade,bib,index,log,cache_aux}                        │
│     engine/{engine,compilation_loop,convergence,runner,latex_command} │
│     delivery/{delivery,delivery_archive,delivery_naming,               │
│       delivery_reuse,integrity}                                       │
│     reporting/{diagnostics,pytexlogs_config,reports}                  │
│     submission/{model,compat,collect,verify,verify_log,em_scan        │
│       em_rewrite,em_artifacts,em_guide,em_pack,pack,                  │
│       pack_builder}                                                   │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L2  config/    TOML 加载、rc 文本层、schema 校验              │
│     loader  rc  schema                                        │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L1  io/        文件、路径、进程、PDF、TeX 文件、目录布局      │
│     file_ops  paths  process  process_stream  pipe_pump      │
│     stream_policy  command  pdf  texfiles  layout  env        │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│ L0  base/      退出码、i18n、日志/控制台、消息、布局、计时、端口、版本 │
│     exit  errors  i18n  console  messages  terminal_layout    │
│     output  timing  version                                   │
└──────────────────────────────────────────────────────────────┘
```

根包 `__init__.py` / `__main__.py` 是公共壳：只做惰性转发与 `python -m pytexmk` 入口，
不参与上面的层间依赖统计。

**当前边计数（AST 静态统计，2026-12-11）**：

| 源 → 目标 | 导入语句数 |
|---|---:|
| `cli → core` | 27 |
| `cli → config` | 5 |
| `cli → io` | 10 |
| `cli → base` | 71 |
| `core → config` | 2 |
| `core → io` | 27 |
| `core → base` | 44 |
| `config → io` | 2 |
| `config → base` | 3 |
| `io → base` | 8 |

不存在任何反向边；`core` 不 import `cli`，也不直接 import `argparse` / `rich` / `sys.exit`。
`core` / `io` 不再直接 import `base.console` / `base.messages`：用户可见输出经
`base.output.OutputPort` 描述，Rich 排版集中在 `cli/output.py`、`cli/diagnostics_view.py`、
`cli/timing_view.py` 与 `cli/pdf_view.py`。因此 core 的核心逻辑可在无终端环境复用。

---

## 2. 三个核心契约

| 契约 | 位置 | 作用 |
|---|---|---|
| `BuildPlan` | `core/shared/plan.py` | 一次编译的完整输入（项目名、引擎、落点、开关、索引配置、`force_rebuild`）。CLI 只负责组装，core 只读计划。 |
| `BuildOutcome` | `core/engine/` | 一次收敛编译的**事实结果**：`runtime`（计时键值）、`stop_reason`、`rounds`。不参与判定；`build_key` / `fingerprint` / `dims` / `converged` / `sources` / `diagnostics` 等完整轮次信息由 `BuildState` 持久化。 |
| `PyTeXMKError` | `base/exit.py` | core 表达“以某退出码结束”的唯一异常；CLI 边界统一捕获并调用 `exit_pytexmk(code)`。 |

`IndexOptions` 随 `BuildPlan` 传递，不再有模块级 `_INDEX_OPTIONS` / `configure_index()`。
`BuildState.save_round` 的落盘字段保持原样：`fingerprint` / `round` / `dims` /
`artifacts` / `converged` / `stop_reason` / `build_key` / `signals` / `sources` /
`diagnostics` / `shell_escape`。

---

## 3. 模块矩阵

行数为当前文件行数（`wc -l` 口径）；只列有运行时职责的模块，`__init__.py` 占位与
`data/`、`locale/` 资源不计入职责表。

### 3.1 CLI（L4，27 个功能模块）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `cli/__main__.py` | 148 | 进程入口：UTF-8 硬兜底、`--version` 快速路径、`--batch-worker` 分派、`KeyboardInterrupt` 收口 |
| `cli/cli_args.py` | 228 | `CustomArgumentParser` / `CustomHelpFormatter` / `parse_args` |
| `cli/argparse_groups.py` | 268 | 按职责注册 argparse 参数，保持分组、顺序与帮助文案 |
| `cli/workflow.py` | 168 | 唯一分派层：早退出 → `-ap` → watch → 清理 → 报告 → explain → 编译 |
| `cli/bootstrap.py` | 424 | 子项目解析、进入工作根、主文件/魔法注释扫描、配置与命令行合并 |
| `cli/build.py` | 405 | 编译计划组装、预检、编译执行、产物归档、收尾 |
| `cli/clean.py` | 302 | `-c/-C/-ca/-Ca` 四条清理路径与完成面板 |
| `cli/pack.py` | 91 | `-sp` 投稿包编排：参数、验证调度与公开入口 |
| `cli/pack_state.py` | 21 | 投稿包编排与展示层共享的 `SubmissionContext` |
| `cli/pack_view.py` | 277 | 投稿包成功/失败/缺 `.fls` 面板与产物摘要 |
| `cli/pack_issues.py` | 95 | 兼容性问题压缩、告警与扫描解析块 |
| `cli/panel.py` | 229 | `CuratedPanel` 三阶段实时面板与子项目清单 |
| `cli/state.py` | 154 | `WorkflowState` 六组合对象与后缀常量 |
| `cli/cli_batch.py` | 330 | `-ap` 串行/并发调度与结果汇总 |
| `cli/batch_command.py` | 99 | 批处理子进程参数复制与命令行构造 |
| `cli/batch_io.py` | 121 | 批处理子进程尾部日志、ANSI 清理与一次性回退执行 |
| `cli/batch_worker.py` | 302 | worker 进程池与 `--batch-worker` 常驻子进程协议 |
| `cli/cli_watch.py` | 322 | `--watch` / `-ap -w` 快照轮询与去抖 |
| `cli/cli_early.py` | 134 | `-i/-iu/-ls/--show-config` 早退出子命令 |
| `cli/cli_report.py` | 76 | `-r` 从最近日志生成 JSON + Markdown 报告 |
| `cli/inspect.py` | 109 | `-sc` 配置展示与 `-e` 编译解释 |
| `cli/output.py` | 79 | `OutputPort` 的 Rich 适配器 |
| `cli/diagnostics_view.py` | 321 | 结构化诊断结果到终端文本的落位 |
| `cli/timing_view.py` | 205 | 耗时统计表、双列统计表与运行总时长 |
| `cli/pdf_view.py` | 64 | PDF 修复结果的终端展示 |
| `cli/selection_view.py` | 36 | 主文件选择结果的终端展示 |
| `cli/display_paths.py` | 11 | 统一的项目根相对路径显示 |

### 3.2 core（L3，45 个功能模块，按域分子包）

core 根目录只保留 `__init__.py`；每个域子包的 `__init__.py` 是跨域公开面，
域内实现可以继续拆模块，但跨域只经公开名（见 §5.3）。

#### shared（跨域契约，被 3 个以上域复用）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/shared/plan.py` | 94 | `BuildPlan` / `BuildPaths` / `IndexOptions` |
| `core/shared/build_key.py` | 18 | `build_key` 纯函数与 `DEFAULT_MAX_EXTRA_COMPILATIONS` |
| `core/shared/signals.py` | 281 | 日志正则表、信号分类事实、辅助文件读取/归一化 |
| `core/shared/deps.py` | 365 | `.fls` 依赖收集、统一项目遍历、源文件枚举与文献依赖 |
| `core/shared/state.py` | 319 | `BuildState` 产物基线、源快照与收敛标记 |

#### project（项目身份）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/project/project.py` | 226 | 主文件判定、魔法注释、草稿改写入口 |
| `core/project/context.py` | 331 | 子项目上下文解析与三类项目异常 |
| `core/project/preflight.py` | 384 | 编译前静态检查 |
| `core/project/draft.py` | 60 | `\documentclass` 草稿选项纯文本规则 |
| `core/project/draft_lifecycle.py` | 168 | 草稿改写记录、崩溃标记与恢复 |
| `core/project/subprojects.py` | 22 | 子项目公开入口 facade |
| `core/project/subproject_scan.py` | 349 | 主 `.tex` 扫描、标签分配与条目构造 |
| `core/project/subproject_merge.py` | 213 | 手写条目合并与 `[subprojects]` 写回 |

#### tools（外部工具调度）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/tools/external_tools.py` | 278 | BibTeX/Biber、索引、PythonTeX 与 XDV 转换；失败时上报 step/output |
| `core/tools/indextools.py` | 357 | 索引触发/发现/命令构造注册表 |
| `core/tools/xindy.py` | 111 | xindy 命令识别与 Windows 启动失败兜底 |

#### detection（编译状态检测）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/detection/` | 809 | 检测五拆：`facade` 59 / `bib` 166 / `index` 66 / `log` 272 / `cache_aux` 224（两个 mixin；构造由 facade 持有，另 `__init__` 22） |

#### engine（编译收敛）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/engine/engine.py` | 137 | `run(plan) -> BuildOutcome` 主编译入口 |
| `core/engine/compilation_loop.py` | 429 | 首轮、额外轮次、检测、工具调度与构建基线落盘 |
| `core/engine/convergence.py` | 56 | 可推进维度、额外轮次与停止原因的纯策略判断 |
| `core/engine/runner.py` | 247 | `CompileLaTeX` 单次执行、失败上下文与命令调度 |
| `core/engine/distribution.py` | 139 | 发行版探测（MiKTeX / TeX Live）与专用参数画像表 |
| `core/engine/latex_command.py` | 145 | LaTeX 命令行参数构造（不执行子进程，查表取发行版参数） |

#### delivery（交付归档）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/delivery/delivery_archive.py` | 331 | 产物捕获/发布/归档、校验与基线记账 |
| `core/delivery/delivery_reuse.py` | 173 | 源、参数、产物与诊断四重复用判定 |
| `core/delivery/delivery_naming.py` | 62 | 交付路径命名与目标定位 |
| `core/delivery/integrity.py` | 197 | 辅助文件截断修复 |

#### reporting（诊断与报告）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/reporting/diagnostics.py` | 459 | pytexlogs 0.6.6 诊断分析（只返回结构化结果） |
| `core/reporting/pytexlogs_config.py` | 212 | `pytexlogs.toml` / `[tool.pytexlogs]` 配置适配；经库 `pipeline_kwargs()` / `unsupported_fields()` 归一 |
| `core/reporting/reports.py` | 285 | `-r` 报告数据组装、构建诊断表与 Markdown 导出 |

#### submission（投稿包，内部单向链不变）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `core/submission/` | 2719 | 投稿包十三文件：`model` 108 / `collect` 215 / `compat` 199 / `verify` 328 / `verify_log` 272 / `em` 56 / `em_scan` 258 / `em_rewrite` 70 / `em_artifacts` 298 / `em_guide` 68 / `em_pack` 350 / `pack` 128 / `pack_builder` 369（另 `__init__` 31） |

### 3.3 config（L2）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `config/loader.py` | 169 | 默认/用户/项目三层 TOML 合并与手动初始化 |
| `config/rc.py` | 291 | 根 `.pytexmkrc` 的 `[subprojects]` 文本层：保注释解析与渲染 |
| `config/schema.py` | 172 | 配置键、类型与语义取值校验 |

### 3.4 io（L1，11 个功能模块）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `io/file_ops.py` | 239 | 原子替换、移动/删除、批量清理 |
| `io/paths.py` | 141 | 应用/数据/配置目录与资源定位 |
| `io/process.py` | 385 | 子进程执行、环境净化与失败收口 |
| `io/process_stream.py` | 207 | 编译输出的队列消费、有界等待、批量显示与截断告警 |
| `io/stream_policy.py` | 144 | 有界队列与尾部缓冲的统一策略层（QueuePolicy / TailPolicy） |
| `io/pipe_pump.py` | 73 | 文本管道读取线程的唯一实现（逐行读取、EOF 关闭与哨兵） |
| `io/command.py` | 183 | 外部命令展示：引号、相对路径、折行与打印 |
| `io/pdf.py` | 359 | PDF 预览、页数/校验、原地修复 |
| `io/texfiles.py` | 300 | `.fls` INPUT 解析与 TeX 非代码掩码 |
| `io/layout.py` | 141 | 输出/辅助后缀与目录布局常量 |
| `io/env.py` | 143 | 打包环境下的子进程运行期净化 |

### 3.5 base（L0）

| 模块 | 行数 | 职责 |
|---|---:|---|
| `base/exit.py` | 39 | 退出码常量、`exit_pytexmk`、`PyTeXMKError` |
| `base/errors.py` | 24 | 纯错误类型与退出码，不依赖终端 |
| `base/i18n.py` | 182 | Babel `.mo` 运行时加载、语言选择与 `hint_language` |
| `base/console.py` | 215 | Rich 主题、`console`、日志 handler |
| `base/messages.py` | 336 | 横幅、面板、KV、折行等输出构件 |
| `base/terminal_layout.py` | 11 | 终端宽度与显示列数计算（无 Rich；与 `io/layout.py` 的文件布局无关） |
| `base/output.py` | 67 | `OutputPort` 协议与 `NullOutput`（无 Rich） |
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
  ≤ 120 行；C901 ≤ 15（ruff 全仓检查 `src`、`tools`、`tests`）；`__all__` 不得导出
  下划线私有名；不得新增测试专用兼容别名。
- **软目标（评审目标，不阻塞 CI）**：单模块 ≤ 500 行；单类 ≤ 300 行且直接方法 ≤ 20；
  单函数 ≤ 80 行；C901 ≤ 12；新增模块 fan-out 原则上不超过 12。

软目标只约束新增和本次改动的代码，存量按阶段下降；超过软目标但未超过硬闸的代码，
评审时必须说明“为什么这是一个职责”，不能靠新增 allowlist 规避。阶段性例外必须记录
文件、定义、原因、清理阶段与负责人，并在对应阶段删除。`test_module_size.py`、
`test_definition_size.py`、`test_public_api.py` 与 ruff C901 共同承担硬闸。

软目标债务用 `make quality`（`tools/quality/report_soft_targets.py`，标准库 + ruff JSON）
查看：只打印模块 >500 行、类 >300 行/20 方法、函数 >80 行与 C901 >12 的清单，退出码
恒为 0。S22g 记录的 5 项债务已在 S23 清零：`DetectorCacheAuxMixin` 拆为
`DetectorCacheMixin` 与 `DetectorAuxSnapshotMixin`；`_run_workflow`、
`EmPackBuilder._publish`、`CompileLaTeX.__init__`、`SubprocessStreamMixin._drain_stream`
四个 80–92 行函数均拆到不超过 43 行的阶段函数或 helper。S24 又把
`compilation_loop` 的收敛策略抽到 `core/engine/convergence.py`，并把投稿包面板拆到
`cli/pack_view.py` / `cli/pack_issues.py`，为后续功能留出模块余量。当前四段均为 0；
`make quality` 此后作为回归哨兵，新增或改动一旦超过软目标，应在同一批内处理，不进入
硬闸 allowlist。

---

## 5. import 纪律

### 5.1 只允许向下

`cli` 可 import 全部下层；`core` 可 import `config/io/base`；`config` 可 import `io/base`；
`io` 只能 import `base`；`base` 不 import 任何上层。同层 import 允许，但不得形成环。

### 5.2 core / io 的硬边界

- 不 import `argparse`、`rich`；
- 不 import `base.console` / `base.messages`（用户可见输出走 `base.output.OutputPort`）；
- 不直接调用 `print` 或访问 `sys.stderr`，终端写入只由 CLI 边界负责；
- 不调用 `sys.exit`（用 `raise PyTeXMKError(code)`，由 CLI 边界收口）。

`OutputPort` 只定义语义（`message` / `line` / `command` / `separator` /
`compile_report`）；Rich 渲染由 `cli/output.py::RichOutput` 实现，测试与纯计算可用
`base/output.py::NullOutput`。样式名（`bold cyan`、`yellow` 等）只允许出现在
`cli/output.py`，core/io 只传语义级别。

### 5.3 同层协作也只走公开符号

同层/同一子包内的复用同样不得 import 下划线私有名；需要跨模块复用的规则，
在来源模块改为公开名（例如 `core.shared.signals.read_file_content`、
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
跨层/同层私有导入与运行期 import 环；`test_core_subpackages.py` 检查 core 八个域子包
的根目录薄门面、依赖方向、域图无环与跨域公开符号；`test_import_budget.py` 检查函数内
import 是否全部落在分类白名单内；`test_module_size.py` 检查 750 行上限；
`test_definition_size.py` 检查类 ≤400 行 / 方法数 ≤25、函数 ≤120 行，尺寸
allowlist 已清空，历史超限定义不再保留豁免。

---

## 6. 本次重构的关键决策

1. **先基座后上层**：S1 base → S2 io → S3 config → S4 core 项目域 → S5 编译核心 →
   S6 交付/错误传播 → S7 诊断/投稿包 → S8 CLI → S9 减法与文档。
2. **双上帝模块拆除**：`submission.py` 2119 行拆为 7 文件；`cli_compile.py` 1084 行
   拆为 `build/clean/pack`；`cli/workflow.py` 只留 168 行分派。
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
10. **core 分域子包（S25–S30，方案 A）**：保留五层技术分层，在 `core/` 内按功能域拆
    `shared/project/tools/detection/engine/delivery/reporting/submission` 八个子包；
    共享契约先抽 `shared`，域间单向依赖（`DOMAIN_RANK`），门面只导出公开名。
    不提升为顶层功能包，不改 `BuildState` 落盘格式、命令行语义与退出码契约。

---

## 7. 历史文档说明

`docs/2026-11-23-源码功能分包架构建议.md`、`docs/2026-11-24-源码功能分包执行方案.md`
是重构前的调查记录，保留作决策溯源；其中出现的 `compile_engine.py`、`cli_compile.py`、
`submission.py` 等路径均为历史路径，当前以本文与源码为准。
