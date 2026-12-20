<!--
 *  =======================================================================
 *  ·······································································
 *  ·······································································
 *  ····Y88b···d88P················888b·····d888·d8b·······················
 *  ·····Y88b·d88P·················8888b···d8888·Y8P·······················
 *  ······Y88o88P··················88888b·d88888···························
 *  ·······Y888P··8888b···88888b···888Y88888P888·888·88888b·····d88b·······
 *  ········888······"88b·888·"88b·888·Y888P·888·888·888·"88b·d88P"88b·····
 *  ········888···d888888·888··888·888··Y8P··888·888·888··888·888··888·····
 *  ········888··888··888·888··888·888···"···888·888·888··888·Y88b·888·····
 *  ········888··"Y888888·888··888·888·······888·888·888··888··"Y88888·····
 *  ·······························································888·····
 *  ··························································Y8b·d88P·····
 *  ···························································"Y88P"······
 *  ·······································································
 *  =======================================================================
 * 
 *  -----------------------------------------------------------------------
 * Author       : 焱铭
 * Date         : 2026-07-24 22:39:23 +0800
 * LastEditTime : 2026-12-04 00:00:00 +0800
 * Github       : https://github.com/YanMing-lxb/
 * FilePath     : /PyTeXMK/CHANGELOG.md
 * Description  : 
 *  -----------------------------------------------------------------------
 -->

# CHANGELOG

## 未发布

### 📦 依赖源统一为官方 PyPI

- `pyproject.toml` 移除清华镜像与 `pytexlogs` 的独立官方源配置，`[[tool.uv.index]]` 仅保留官方 PyPI（`https://pypi.org/simple/`，`publish-url` 不变）；`uv.lock` 全部包源同步更新为 `pypi.org`，避免镜像同步延迟或不可达导致 `uv sync --locked` 失败。

### 🚀 发布链路改造（两段式发布：先草稿，后晋升）

- **两段式发布**：推送 `v*` 标签只构建并创建 GitHub **草稿** Release（附带 `release-candidate` 工件与 `release-assets.json`/`candidate.json` 清单）；手动运行 `just promote` 触发 `Release.yml` 的 `workflow_dispatch`（`dry_run=false`，传入 `candidate_run_id`），`promote-release` 校验候选运行与资产 SHA-256 后才 `gh release edit --draft=false --latest`，随后才执行 `publish-to-winget` 与 `publish-to-pypi`（保留 `environment: pypi` + `id-token: write` 可信发布）。不引入 egasp 的 records 人工验收体系。
- **新增 just 发布配方**：`just upload`（前置检查干净工作区/main/HEAD==origin/main/远端无冲突 tag/CHANGELOG 无 `未发布` 章节，交互确认后推标签并等草稿）、`just download`（下载候选工件与草稿资产到 `dist/candidate/` 并校验字节数与 SHA-256）、`just promote`（复核候选后派发晋升并跟踪 job）、`just rollback`（按草稿 Release → 远端标签 → 本地标签撤销，已公开 Release 拒绝删除，`--check` 只列计划）；`just dryrun` 保留。`dryrun/upload/download/promote` 均打印统一的 5 步发布引导（`_release_banner` 私有配方）；`tools/release/` 下的 `github_release.py`、`upload.py`、`download.py`、`promote.py`、`rollback.py`、`changelog_notes.py` 均为纯标准库实现，经 `uv run --no-project` 调用。
- **发布脚本纯标准库且可离线单测**：`tools/release/github_release.py` 抽出可替换的 `GIT_COMMAND`/`GH_COMMAND` 封装；`assets.py` 新增 `verify-manifest`（按 tag/commit/字节/SHA-256 校验，`--python-only` 仅核对 wheel/sdist），供云端正交复核。新增 5 个离线单测文件（41 条用例）覆盖前置检查、状态分支、确认取消、篡改拦截与删除顺序。
- **GitHub Actions 瘦身与复用**：`Release.yml` 从 688 行缩短为 324 行编排文件，拆出可复用工作流 `build-package.yml`、`build-binary.yml`、`build-binary-linux.yml`、`publish-winget.yml` 以及 `release-gate.yml`；`concurrency` 设 `cancel-in-progress: false` 防止晋升被并发取消；全部 checkout 设 `persist-credentials: false`，顶层权限收紧为 `contents: read`。
- **CI.yml 加固**：新增 `workflow-lint` job（安装指定版本 Go + `go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.11`，再跑 `tools/quality/check_workflows.py --no-actionlint`）；`setup-python` 统一读取 `.python-version`；所有 checkout 关闭凭据持久化。
- **离线检查入口**：新增 `tools/quality/check_workflows.py`（无 PyYAML 依赖，校验 workflow 语法、本地 `uses:` 路径、action 固定 ref、两段式发布不变量：只有 `Release.yml` 可 push tags、`stage-release` 必须 `--draft`、`promote-release` 必须 `--draft=false` 且 `verify-manifest`、`publish-to-pypi` 仅在晋升运行且保留可信发布）与 `just release-check`（workflow 校验 + 5 个发布单测 + ruff 一条命令离线跑完）。

### 🛠️ 构建脚本迁移（make → just）

- **justfile 替代 Makefile**：仓库根的构建/开发配方改由 [just](https://github.com/casey/just) 驱动，删除 `Makefile`。配方与原先一一对应：`build`（依赖 `mo`）、`icon`、`whl`（依赖 `clean mo`）、`inswhl`、`clean`、`pot / add-lang / update / mo`、`upload`、`dryrun`、`actions`、`quality`、`verify`；不带参数运行 `just` 等价于 `just help`（`just --list`，按「构建 / 国际化 / 发布 / 检查 / 维护」分组显示）。
- **参数传递方式变化**：`make dryrun ARGS=--check` → `just dryrun --check`，`make actions ARGS=--apply` → `just actions --apply`（配方用 `*args` 接收剩余参数并原样透传给脚本）。
- **跨平台 shell**：Windows 配方用 `powershell.exe` 执行，macOS/Linux 用 `sh -euo pipefail` 执行；`inswhl` 按 `os_family()` 分平台取 `dist/` 下第一个 `.whl`，仍在外层直接调用 `uv tool`，不嵌套 `uv run`。
- **文档与提示同步**：README / README.en / `docs/toolchain.md` / `docs/architecture.md` / `docs/测试索引与修改指南.md` / `tests/README.md` / `AGENTS.md`、`tools/i18n/babel.py` 提示语、`tools/release/ci_dryrun.py` 注释与 `Release.yml` 注释统一改为 `just` 用法；README 补充 Windows 下 just 的安装方式。

## v1.2.19 - 2026-12-14

> 合并 2026-12-04 至 12-14 的改动。重点：PyTeXLogs 0.6.6/0.6.7 全量接入、`cli → core → config → io → base` 五层重构与软目标清零、一轮缺陷审查（A/B/P0–P2）与提交前收口，以及 12-14 的测试夹具与残留门禁。CLI 参数、配置格式、编译产物与退出码保持不变；`-r` 报告文件名与 JSON 键随 PyTeXLogs 0.6.7 对齐。

### ⚠️ 升级前必读

- **`-r` 报告文件名与键**：JSON 改为 `<主文件>.pytexlogs-report.json`（沿用库模板），Markdown 为同名 `.md`，不再是 `.pytexmk-report.*`；顶层 `pytexmk_version` 键改为 `caller_version`，`report_write` 为唯一写盘结果。
- **排查命令**：摘要面板给出的 `pytexlogs … --open` 已随库移除，改为由编辑器直接打开报告文件。
- **内部导入路径**：`pytexmk.cli.cli_workflow`、`pytexmk.cli.cli_context` 等旧深路径不再提供；包级属性访问（`from pytexmk import cli_workflow`）保留，CLI 用法不受影响。
- **共享状态文件**：随库更名为 `.pytexlogs-state.json`，旧名 `.pytexmk_refcache.json` 不再读写，升级后第一次构建会重建。

### 🧱 内部结构调整

- **五层重构（行为零变更）**：源码按 `cli → core → config → io → base` 重新分包；`submission.py`（2119 行）拆为 `core/submission/` 多文件（当前 13 个功能文件，另 `__init__`），`cli_compile.py`（1084 行）拆为 `cli/build.py` + `clean.py` + `pack.py`，`cli_workflow.py` 收窄为 130 行分派层。CLI 参数、配置格式、编译产物、面板文案与默认行为均未改变；契约、架构与 golden 全绿。
- **删除死能力**：移除 `pytexmk.synctex` 只读连通性自检模块（1.3.0 起无 CLI 入口，src 内零调用）；`.synctex` / `.synctex.gz` 作为**产物文件**的归档、复用与清理规则仍保留。
- **架构闸启用**：新增 `tests/architecture/test_layering.py`（单向依赖 / core 边界 / 跨层私有导入）与 `test_module_size.py`（单文件 ≤ 750 行）。
- **第二批结构收口（行为零变更）**：`io/process.py` 的展示层拆到 `io/command.py`（720 → 543 + 185 行）；`cli/cli_batch.py` 的命令构造与尾部日志拆到 `batch_command.py` / `batch_io.py`（676 → 490 行）；`core/submission/` 新增 `model.py` 下沉 `CompatReport` / `EmEntry` / `EmValidation` / `PackResult`，解除 `em → verify` 与 `verify → pack` 的类型依赖，包导出由 79 项收敛为 14 项。CLI 参数、配置格式、编译产物与默认行为不变。
- **第三批结构收口（行为零变更）**：`WorkflowState` 由约 50 个平铺字段收为六个组合 dataclass；新增 `base/output.py::OutputPort` 与 `cli/output.py::RichOutput`，core/io 不再直接依赖 Rich / `base.console` / `base.messages`；诊断、计时、PDF 与子进程输出的终端渲染移到 `cli/diagnostics_view.py`、`cli/timing_view.py`、`cli/pdf_view.py`。CLI 参数、配置格式、编译产物、退出码与终端文案不变。
- **第六批结构收口（行为零变更）**：架构尺寸标准升级为“硬闸 + 软目标”双层：硬闸为模块 ≤750 行、类 ≤400 行/25 方法、函数 ≤120 行、C901 ≤15，软目标为模块 ≤500 行、类 ≤300 行/20 方法、函数 ≤80 行、C901 ≤12；新增 `make quality` 软目标报告。同期完成 `core/delivery`、`core/submission/em`、`core/subprojects`、CLI 批处理/监视/面板、IO/依赖/诊断等职责边界收口，硬闸全绿。
- **第七批软目标清零（行为零变更）**：检测缓存与辅助快照拆为 `DetectorCacheMixin` / `DetectorAuxSnapshotMixin`；`_run_workflow` 拆为 banner、早退出、状态构建、清理、只读、构建六个阶段函数；`EmPackBuilder._publish` 拆为路径解析、候选验证、ZIP 产物检查、失败与成功两条出口；`CompileLaTeX.__init__` 的 detector/command/tools 构造下沉为 `_make_detector` / `_make_command` / `_make_tools`；`_drain_stream` 的输出泵启动抽为 `_start_stream_reader`。`make quality` 的模块、类、函数、C901 四段全部归零。
- **第八批边界收口（行为零变更）**：`core/reports.py` 不再直接写 stderr，`-r` 导出失败文案归 `cli/cli_report.py`；架构闸新增 core/io 禁止裸 `print` 与 `sys.stderr`。`cli/pack.py` 拆为编排层与 `pack_state` / `pack_view` / `pack_issues` 展示层；`compilation_loop` 的收敛策略抽到 `core/convergence.py`；`CompilationDetector` / `MySubProcess` 的构造从 mixin 移到 facade。`make quality` 四段仍全零。
- **内部导入路径**：`pytexmk.cli.cli_workflow`、`pytexmk.cli.cli_context` 等旧深路径不再提供；包级属性访问（`from pytexmk import cli_workflow`）保留。CLI 参数、配置格式、编译产物与默认行为不受影响。

### 🐞 审查修复（2026-12-12）

- **验证目录残留（A1）**：`core/submission/verify.py` 在解包候选 ZIP 前先 `rmtree` 上一轮的 `verify/`，只覆盖写会留下旧 PDF/aux/log，让“本次没产出 PDF”或引用检查读到过期证据。
- **子项目排除口径（A2）**：`.pytexmkrc` 判定收敛为 `core/shared/deps.py::is_subproject_dir`，`scan_tool_inputs`、`_fallback_source_files` 与 `pack_builder.stage_bib` 三处补上剪枝；投稿包不再把兄弟项目的 `.bib` 混进来，也不再对它发“未被引用”告警。
- **索引工具 stderr（A3）**：`external_tools.compile_index` 失败时把 stdout 与 stderr 一起交给失败面板；makeindex/xindy 的真原因通常只写在 stderr。
- **配置缓存与告警（A4）**：`pytexlogs_config` 按项目根缓存解析结果（配置文件 mtime/size 指纹失效，上限 8 条），降级/不支持字段的提示按根目录去重；批处理 worker 连续处理多个项目时不再只提示第一个。
- **管道读取统一（B1）**：新增 `io/pipe_pump.py::PipePump`，`io/process_stream.py` 与 `cli/batch_io.py` 共用同一套“守护线程逐行读、EOF 关闭读端、带超时 join”的骨架，避免两处 EOF 语义再次分叉。
- **缓存与启发式收敛（B2/B3）**：`pdf_summary_cache` 增加 32 条上限；辅助文件修复只对“花括号不配平”执行删除，4096 字节边界且无尾换行的文件降级为告警（`find_boundary_suspects`），避免误删恰好写满缓冲区的合法 `.toc`/`.bbl`。
- **死参数与正则（B5–B8）**：删除 `CompileLaTeX.__init__` 从未使用的 `max_extra_args`；`\@input{...}` 只匹配单个花括号组；xindy 语言识别支持连字符、Unicode 变音符与分解写法（`français` / `cafe\u0301`）；`No file ...` 允许文件名含点（`chap-1.rev.tex`）。
- **日志尾部与摘要契约（B9/B10）**：`tail_file` 按行边界截断，丢掉切在多字节字符中间的半行；`analyze_summary` 增加 `step_status` / `captured_outputs`，与 `analyze_failure` 对齐。
- **多键引用（B11）**：`count_citations_content` 按逗号拆分 `\citation{a,b}`，合并写一行与拆成多行不再影响引用集合判定。
- **生命周期与命名（P1）**：`engine.run` 的草稿状态改为每次构建一个 `MainFileOperation` 实例，并把草稿改写纳入 `try/finally`；`base/layout.py` 更名为 `base/terminal_layout.py`，与 `io/layout.py`（文件布局）区分。
- **二次复核补丁**：`PipePump` 去掉多余的一层中转线程；`tail_file` 在窗口恰好落在行首时保留完整首行；`verify` 在旧 `verify/` 无法清空时自动换用全新同级目录，避免继续读取过期 PDF；`pytexlogs_config` 的 `ConfigError`/加载异常也纳入按项目去重，非法配置按指纹缓存空结果；`belongs_to_subproject` 与三处目录剪枝统一用 `.pytexmkrc` 文件判定；xindy 语言识别优先匹配 babel 的完整提示语，避免日志里其它 “for '...'” 文本冒充语言名；草稿改写先登记恢复状态再落盘，`engine.run` 把草稿改写纳入 `try/finally`，`KeyboardInterrupt` 也不会把 `draft` 留在源码里；`_TailBuffer.text()` 加锁，`capture_tail` 在 join 超时后停止读线程，避免与 `deque` 并发改写相撞。
- **回归覆盖**：新增 `tests/regressions/test_2026_12_12_review.py`，并补齐 `test_failure_reporter`（空输出/超长捕获输出边界）、`test_cli_batch`（worker 死亡后同批次继续回退）、`test_preflight`（`depth=0` 归一与 20 层上限）三处缺口；全量 **939 passed / 3 skipped**（当轮基线），`ruff check src tools tests` 与 `compileall` 通过。
- **审查后优化（P0–P2）**：`verify` 的旧 `verify/` 清空失败时改用系统临时目录并在 `finally` 删除；`tail_file` 修正 CRLF 被窗口截断时丢掉半个换行；`pytexlogs_config` 的发现结果按“父目录 mtime + 候选文件 mtime/size”缓存；`integrity` 的辅助文件检查改为单次遍历。新增 `io/stream_policy.py`，`process_stream` 与 `batch_io` 共用 `QueuePolicy` / `TailPolicy`，删除重复的队列与尾缓冲实现；`deps.walk_project_tree` 统一四处项目遍历；`_probe_engine` 按 `(engine, PATH)` 缓存。损坏候选 ZIP 现在返回 `EmValidation(ok=False)` 而不是抛出 `BadZipFile`。新增 `test_verify_failure_matrix.py`、`tools/quality/check_doc_counts.py` 与 `tools/quality/bench_micro.py`，文档统计改为脚本核对；全量 **954 passed / 3 skipped**。
- **提交前收口（三批合并：清理 / 行为修复 / PDF 检查）**：诊断视图抽出 `_group_render_kwargs` / `_summary_trailing_lines`，plain 组装与 console 落地共用同一行列表；`pack_view` 的告警块收敛为 `_panel_validation_warnings`，`notice` 只算一次并以可选参数透传给 `render_warning_block`；`verify_log` 两处手写告警循环改走 `validation_warning_items`；删掉 `_build_failure_plan` 里不可达的 `kind=="empty"` 分支（`source` 与 `available` 恒一致）。行为侧：`signals` 拆出 `UNDEFINED_REFERENCE_ONLY` / `UNDEFINED_CITATION_ONLY`，`verify` 用 `undefined_keys_from_log` 分流未定义交叉引用与文献键，检测层「未定义交叉引用 N 个」不再把文献键算进引用；「完整摘要」命令改由 `_groups_fold` 按「等级 × 类别」真实分组判断，任一组超过 `MAX_SUCCESS_WARNINGS` 才提示，两组各 8 条不再误报；成功摘要页脚按 `has_errors=bool(summary.errors)` 走「先修错误」口径。`collect.pdf_summary` 改为投影 `io/pdf.inspect_pdf`，删除自带 `pdf_summary_cache` 与独立 `PdfReader` 解析，页数/体积与交付校验共用同一份缓存与身份键。异常口径顺带收窄：`config/loader` 的 `Path.home()` 只捕 `OSError`，`_version_string` 只捕 `ImportError`。新增 4 条回归（引用/文献分流、组合不折叠、单组折叠提示、ERROR 页脚口径）并改写 2 条缓存用例；全量 **965 passed / 3 skipped**（968 采集，skip 为本机无创建符号链接权限），`--version` 为 PyTeXMK 1.2.19。

### 🔌 依赖与兼容

- **PyTeXLogs 0.6.6 全量接入**：最低版本与 `uv.lock` 同步为 `>=0.6.6`；诊断展示以 `ReportWriteResult.ok` 为唯一成功判据，`-r` 的延迟写盘以公共 `write_report()` 的返回路径判断；日志可用性、截断结局与解析完整性使用 `report.pipeline.log_available/outcome/outcome_detail/diagnostics_complete/parse_failures/log_file`。摘要条目通过 `ToolResultReport.to_parsed_log(entries=...)` 转换，`ReportEntry.rule_id` 原样保留；Markdown 报告回读改用 `load_report()`。
- **对齐 PyTeXLogs 0.6.7 破坏性变更**：版本号关键字 `pytexmk_version` 改为 `caller_version`；报告默认文件名复用库 `REPORT_FILENAME_TEMPLATE`（`<jobname>.pytexlogs-report.json`，Markdown 同名 `.md` 从 JSON 路径派生）；配置适配改用库 `Config.pipeline_kwargs()` / `unsupported_fields()` / `ignore_specs`，删除自维护字段白名单与直读 `config.ignore`；共享状态读取切到 `get_namespace("pytexmk")` + `update_section("pytexmk", "build", ...)`，状态文件名跟随库 `.pytexlogs-state.json`；排查命令去掉已删除的 `--open`。依赖下限与 `uv.lock` 已随本版一并抬升到 0.6.7。
- **`-r` 报告安全与构建诊断**：首次只解析、不写盘，确认日志可用后才调用 `write_report` 原子写入正式路径；缺日志不再创建空 JSON，也不会覆盖或删除上一次有效报告，写盘失败仍按 `ReportWriteError` 返回退出码 `9`。Markdown 报告新增构建诊断表，含 `outcome` / `outcome_detail`、`failed_steps`、`diagnostics_complete` / `parse_failures`、`fls_missing_inputs` / `fls_missing_outputs`、`references_tracked` 与 `log_file`。
- **新增覆盖**：`report_write.ok`、`-r` 缺日志保留旧报告、构建诊断表、诊断不完整提示、外部工具 `step_status` / `captured_outputs`。
- **PyTeXLogs 项目配置窄契约**：构建诊断只共享 `ignore` 过滤，不再把 `lang/width/max_entries` 注入 `run_pipeline` 假装生效；配置中的 `lang`、`width`、`max_entries`、`fail_on`、`baseline`、`max_*`、`severity` 等字段由 PyTeXMK 自己的 CLI/UI 契约管理，检测到非空值时只提示一次。`ConfigError` 单独捕获并降级，未知异常保留 traceback，不静默吞掉。
- **构建期不再消费引用基线**：`analyze_failure` / `analyze_summary` 传 `include_references=False`，省去每次构建的 aux/bcf 扫描与状态回写；引用跟踪只保留在 `-r` 报告路径，构建后 `-r` 的 `references.added/removed` 不再恒为空。
- **页脚文案单一来源**：改用 `format_footer(language=hint_language())`，删除本地硬编码英文副本（pytexlogs <0.6.6 无 `language` 参数时回退上下文语言，仍复用库文案）。
- **诊断不完整可见**：成功摘要、失败摘要与投稿验证面板在 `diagnostics_complete=False` 或日志不可用时显示明确提示，不再把“读不到/解析失败”静默表现为“零警告”；失败摘要使用 `pipeline.log_file` 的真实路径，缺失主日志时不展示假的“完整日志”。失败分组启用 `show_context=True`，成功摘要保持关闭以避免噪声。
- **外部工具失败可定位**：`biber` / `bibtex` / `bib2gls` / `pythontex` / `dvipdfmx` / LaTeX 引擎失败时总是向 PyTeXLogs 传 `step_status`；仅在对应 `.blg/.glg` 或主 `.log` 不存在时传 `captured_outputs`，避免重复解析。实测 biber 无 `.blg` 时可得到 `failed_steps=["biber"]` 与 `rule_id="missing_bib"`，而不是只有“日志里没有 error”。
- **排查命令可执行性**：`pytexlogs` 不在 PATH 时，失败/成功摘要给出的排查命令回退 `"<当前解释器>" -m pytexlogs`；路径含空格或 `&|<>^()` 等元字符时加引号。冻结分发无独立解释器，保持原提示。
- **新增覆盖**：`tests/unit/test_diagnostics_integration.py`（配置窄契约/降级、引用开关、页脚语言、命令回退、捕获输出诊断）；架构闸白名单登记 `core/reporting/pytexlogs_config.py` 的 pytexlogs 延迟导入。全量 904 passed / 3 skipped。
- **日志行宽放宽（双发行版分流）**：TeX 默认在 79 列硬折行，深绝对路径会断在字符中间，解析侧只能拿到半截路径（编辑器跳转、SARIF 定位与 diff 文件聚合随之失效）。发行版探测与专用参数画像抽到独立模块 `core/engine/distribution.py`：判定顺序为 `MIKTEX_HOME` 环境变量 → 引擎实际可执行路径（`shutil.which` 解析，落在 MiKTeX 目录下）→ PATH 标记二进制兜底 → 其余按 Web2C/TeX Live；判定不缓存，命令构造层只查表、不写发行版分支。两套参数体系互不兼容，误传未知选项会让引擎直接报错退出：**MiKTeX** 追加 `-max-print-line=10000`；**TeX Live / Web2C** 追加 `-cnf-line=max_print_line=100000`（kpathsea 命令行覆盖，pdftex/xetex/luatex 均认）。参数只出现在本次编译命令行上，不写全局环境变量或 `texmf.cnf`，不影响 latexmk 等其他工具。落盘 `.log` 保持长行不折断；`-nq` 终端实时回显走独立 `stream_line()` 通道，按日志口径（上限 100、下限 40）在显示层折行，不回写日志文件。
- **配置降级不再静默**：`pytexlogs_config.project_config_kwargs` 在 `ImportError`（pytexlogs <0.6.6）时不再直接返回空：若项目确有 `pytexlogs.toml` 或 `[tool.pytexlogs]`，按与 PyTeXLogs 一致的发现顺序检查并提示一次（模块级标志防刷屏），说明当前只共享 ignore 过滤及升级目标版本。
- **契约 golden 更新**：`compile_success.txt` / `exit_5_compile_failed.txt` 的运行命令行补 `-max-print-line=10000`，编译失败行号随折行消失由 76 变为 70；`report_keys.json` 补首轮已引入的 `report_write` 键。全量 904 passed / 3 skipped。

### 🚀 新增

- **批量并发编译**：新增 `--jobs N`（默认 `1`，保持串行）。`-ap --jobs N` 为每个子项目启动独立子进程并发编译；子进程沿用引擎、草稿/安静/详细、清理、额外参数与 `-sp` 预设，不继承 `-ap/-w/--jobs`。`--jobs>1` 现在复用内部 `--batch-worker` 进程池；worker 异常时自动回退一次性子进程。
- **全子项目监视**：`-ap -w` 先编译全部目标，之后轮询所有项目，只重编源文件发生变化的项目；根 `.pytexmkrc` 变化时全量重编，编译失败或轮询期间再次变化时保留旧基线。`--jobs>1` 在 watch 下仅提示，实际逐项目串行。
- **预检深度可配置**：`[preflight] depth` 默认 `2`，范围钳制在 `1–20`，正常编译与预检命令共用该深度。

### ⚡ 性能与构建

- **批量编译固定开销与输出内存**：新增 `bench_batch.py`，用 3/5/10 子项目、`jobs=1/2/4` 测量启动占比；`--jobs>1` 的 worker 复用使 6 目标强制重编从 2.83 s 降到 2.22 s（−21.5%）。并发子进程的完整 stdout 改为 16 KB 尾缓冲，降低大日志的峰值内存，失败时仍保留最后错误行。
- **Linux 产物启用 `--strip`**：`pack_binary.py` 仅 Linux 追加 `--strip`。同版本 WSL 对照：`_internal` 37.2 MB → 23.9 MB（−35.9%），`dist/pytexmk` 41.4 MB → 28.0 MB（−32.3%），发布 zip 16.1 MB → 13.3 MB（−17.5%）；`readelf` 确认 `.symtab` 已移除，Linux zip smoke 通过。
- **发布包与安装流程加固**：zip 压缩级别改为 `9`；按平台校验 `_internal` 中的 `base_library.zip` 与 Python 运行时；安装脚本下载后校验 `release-assets.json` 中的 SHA-256，检查解压布局，并用「备份旧目录 → 新目录就位 → 启动自检 → 失败回滚」替换原地覆盖；glibc 最低要求修正为 `2.28`。
- **扫描与构建缓存**：子项目扫描一次读取 16 KB 头信息并共享缓存；`shell_escape=auto` 优先复用 BuildState 记录，源文件未变时不再重复扫描 `.tex`。
- **脚本修复**：`make whl inswhl` 在 recipe 内展开 wheel；`assets.py verify` 忽略 `release-assets.json`，同目录重复校验幂等；`smoke_zip.py` 补充 `-sc` 冒烟。

### 🩹 修复

- 冻结包排除 `urllib/socket` 时，`cli_panel.py` 的日志 `Path.as_uri()` 不再抛 `ImportError`；回退为普通文本路径，仍显示日志位置但不做可点击链接。
- **纯命名索引不触发**：`imakeidx` 只写 `\makeindex[name=author]`、没有默认 `\makeindex` 时，makeidx trigger 原先只查 `<jobname>.idx`，导致命名索引被静默跳过；现改为检测 CWD/auxdir 任意 `*.idx`，由 `_discover_index_stems` 为每个主干生成 spec。真实工程验证 2 次 XeLaTeX + 1 次 `makeidx (author)`，正常产出 `author.idx/author.ind` 与 PDF。
- **EM 验证失败分支的集成覆盖**：`em_broken` 夹具改为引用工程目录外的 `../outside.tex`，原工程可编译出 `.fls`，但投稿包按规则不收录外部依赖，解包复编稳定失败；真实 CLI 用例现在覆盖“非零退出、诊断日志可读、不发布 ZIP”，不再因缺 `.fls` 跳过。
- **缺陷审查修复（数据安全与生命周期）**：`-ca` 递归清理按平台归一化目录名，`Tests/`、`Docs/` 不再绕过排除集；依赖源快照纳入 `EXCLUDED_DIRS`，第三方 `node_modules`/`vendor`/`venv` 中的 `.tex` 不再触发 `shell-escape` 或污染快照。草稿标记只在源码确实被改写时写入，恢复时校验项目边界；注释与 verbatim 内的 `\documentclass` 不再被改写。EM 重写只替换命令参数跨度，`\input{input}` 不再损坏命令名；非 native 中断警告移到辅助文件搬移之前；缺失子目录路径不再静默回退到根目录同名主文件；`glossaries_tool` 在运行时按大小写不敏感规范化。
- **子进程与监视生命周期**：输出泵线程在 EOF/截断时关闭管道并响应停止信号，批量 `capture_tail()` 不再陪后台孙进程无限等待；`-ap --jobs` worker 关闭 stdout；单项目 `--watch` 遇到项目目录消失等 `OSError` 时保留监视循环。`.bbl` 状态指纹改用内容摘要，避免大小相同但内容变化时提前收敛；主文件判定跳过注释/verbatim。

### ✅ 验证

- `pytest -q tests`：**965 passed, 3 skipped**（968 采集；skip 为本机缺符号链接特权与大小写不敏感文件系统）；`tests/architecture` 全绿；`ruff check src tests`、`compileall`、`bash -n tools/install.sh` 通过；`--version` 输出 `PyTeXMK 1.2.19`。
- Windows：`pytexmk.exe` 4.31 MiB，产物合计 16.33 MiB，zip 9,514,048 B；`smoke_zip.py windows x64` 通过。
- Linux：strip/no-strip 成对构建与 `smoke_zip.py linux x64` 通过；`check_glibc.py 2.28` 仍需 manylinux CI 复验（WSL 宿主 glibc 2.43 不能作为 2.28 门禁证据）。
- `install.sh` mock Release 覆盖正常安装、SHA-256 不匹配、新版本启动失败回滚三类路径。

### 🧪 测试与文档收尾（2026-12-14）

- **死代码**：删 `core/shared/signals.py::_count_citations` 与 `io/pipe_pump.py::PipePump.stopped`（源码与测试均零调用）。
- **测试替身**：四份同构 `_ok_validator` 合并为 `tests/_stubs.py` 一份，契约文件用 `partial(ok_validator, pdf_pages=1)` 保留原页数语义；`test_synctex.py` 更名为 `test_delivery_artifacts.py`，`--watch` 的 `OSError` 用例补“确实跑过一轮”的断言。
- **覆盖补齐**：新增 `test_output_render.py`、`test_timing_view.py`、`test_pdf_view.py`、`test_cli_report.py`、`test_process_launch_errors.py`、`test_batch_io.py`，覆盖编译检测报告渲染、耗时表、PDF 修复三分支、报告失败文案、`Popen` 启动失败装配与 16 KB 回显截断。
- **文档**：测试索引与 `tests/README.md` 的计数、通过数对齐（93 文件 / 994 用例 / 991 passed、3 skipped），补登 4 个历史漏登记文件；`architecture.md` 源码文件数与五层结构版本改为 1.2.19；README 徽标与安装示例更新到 1.2.19。
- **文档校正**：README 的默认配置改为「安静模式 `quiet_mode` + `[build] interaction`」两行；主文件识别口径由「前 200 行」改为「前 16 KB，跳过注释与 verbatim」；`-rp`/`-pv` 按当前 `--help` 补上可选文件名与 `.fls` 范围，`-sp em` 写明可在命令行指定；新增退出码 0/1/2/3/4/5/9 对照表，`-r` 的 JSON 保留条件改为「JSON 已写入、Markdown 失败」；`-i` 模板与契约 golden 的标签消歧文案统一为「父_叶」；`docs/developer_notes.md` 标注旧 Nuitka 命令仅作历史记录。
- **验证**：`ruff check src tests`、`compileall`、`pytest -q tests`（991 passed / 3 skipped）、`check_doc_counts.py --run` 全部通过；`--version` 仍输出 `PyTeXMK 1.2.19`。

### 🧪 测试基础设施

- **手工样例收拢**：原先散在 `tests/` 根的 18 个 `.tex` 与配套 `.bib` 迁到 `tests/manual/<场景>/`，每个场景自带 `.pytexmkrc`，把 `outdir`/`auxdir` 关进本地 `.build/`、`.aux/`；仓库根的 `.pytexmkrc` 与空 `Auxiliary/` 一并清除。手工跑样例不再往 `tests/` 根写产物。
- **真实编译场景矩阵**：新增 `tests/fixtures/projects/` 十三个夹具（嵌套 `\input`/`\include` 与多 `\graphicspath`、BibTeX、`thebibliography`、biblatex+biber、makeidx、glossaries、子项目同名叶子、pythontex 后置轮次、minted 代码高亮、CRLF、UTF-8 BOM、非 ASCII 与含空格路径、draft 往返），每个夹具用 `expect.toml` 声明所需工具、预期产物、禁用日志与源文件不变；`tests/integration/test_latex_scenarios.py` 以 `latex` 标记驱动，缺引擎/工具自动 skip。开发依赖为此新增 `pygments`（pythontex/minted 需要），`run_cli` 把当前解释器目录前置到 `PATH`，子工具固定用装了测试依赖的 Python。
- **夹具只读**：新增 `project_factory`，夹具先复制到 `tmp_path` 再交给 CLI，源目录断言零新增。

### 🛡️ 残留门禁

- `tests/conftest.py` 新增会话级 `repo_residue_guard`：整轮测试前后比对仓库文件树，出现新文件直接失败并点名。
- 新增 `tools/quality/check_repo_residue.py`：静态扫描 `Build/`、`Auxiliary/`、`Submission/`、`_minted-*` 与散落的 `.pytexmkrc`、`.aux/.log/.bbl` 等，接入 `make verify` 与 CI 单测步之后。

### 📊 基线

- 94 个测试文件、1007 条用例：**1006 passed / 1 skipped**（本机口径；大小写不敏感文件系统 1 条固定跳过，符号链接两条视 Windows 权限而定）。全量约 82 秒，其中真实 TeX 场景约 34 秒；`-m latex` 可单独跑。

## v1.2.18 - 2026-12-04

> 合并 2026-11-18 至 12-04 的改动。重点：投稿包健壮性与分级验证、子项目标签体系、CLI 收口、面板版式重构与一轮性能优化。

### ⚠️ 升级前必读

- **CLI 大幅精简**：`--json`、`--doctor`、`--completion`、`--validate-config`、`--report [PATH]`、`--fail-on`、`--pdflatex-check`、`--synctex-check`、`-q/--quiet`、`-io/--includeonly`、`--sync-subprojects`、`--clean-dry-run`、`--native`、`--shell-escape`、`--synctex`、`--max-runs`、`--jobname`、`--submit-dir`、`--keep-preamble`、`--include-bib`、`--pack-verify` 均已移除，继续使用会按未知参数退出 `2`。
- **`-r` 只生成报告**：读取最近一次编译日志，在 `Auxiliary/` 生成 JSON 与 Markdown 报告（Markdown 为 `<主文件>.pytexmk-report.md`），不再触发编译；无日志退出 `1`，Markdown 写入失败退出 `9`。
- **投稿包 `.bib` 收包口径收紧**：`default` 预设不再把项目内所有 `.bib` 打入 ZIP，只收 `.fls` 候选阶段已记录、或静态扫描 `\bibliography`/`\addbibresource` 解析出的库；既不在 `.fls`、也未被当前主稿引用的 `.bib` 在面板/诊断日志告警后排除出包。默认预设只带源 `.bib`，不附编译产物 `.bbl`；`em` 平铺包另收本轮 `.bbl`/`.bst` 按 Manuscript 上传。`include_bbl` 配置项与 `--include-bib` 开关已移除，参考文献由期刊端重跑 bibtex/biber。
- **投稿包不再做 Unicode → LaTeX 自动转换**：`convert_text` 及整套字符映射（含全角、连字、NFKD 组合音标、`\bbl` 文本转换）与 `[submission] unicode_to_latex` / `--pack-*` 相关开关已移除；提交副本按字节原样复制（仅导言区仍可净化），希腊字母、`°`、中文等一律只报告不改写，由用户自行改成 pdflatex 能处理的写法。
- **移除投稿包表格清单与类别覆盖配置**：`[submission] table_files`、`type_overrides` 及对应 CLI 开关 `--table-file`、`--type-override` 下线；EM 平铺包归类简化为两类——除插图后缀归 **Figure** 外，其余源码、文献、样式与索引产物一律归 **Manuscript**，不再存在 `Table` 类别。
- **解包验证分级**：候选 ZIP 本机编译验证原先把未定义交叉引用、文献引用与缺失文件一并判为失败并保留旧包；现拆为两级——阻断级（编译进程错误、未生成 PDF、缺失文件）保留上次成功 ZIP 并以退出码 `1` 结束，告警级（未定义交叉引用、文献引用）照常发布新包，面板黄色 KV 与诊断日志告警段列出。旧退出码 `8`（投稿包试编译）随 `--pack-verify` 一起退役；`9` 保留为报告导出失败。
- **`-sp` 单独使用只打包**：`pytexmk -sp` 直接用现有 `Build`/`Auxiliary` 打包，跳过预处理、预检、编译与警告汇总，也不再打印“开始预处理/已跳过编译”。要连编带打用 `-f -sp`；与任一清理开关组合（`-c/-C/-ca/-Ca`）时仍先编译，否则会打出一份缺 `.fls` 的兜底包。
- **shell-escape 默认开启**：`[build] shell_escape` 默认值由 `"auto"` 改为 `"true"`，普通编译默认加 `-shell-escape`（minted、svg、`\write18` 不再需要预先触发探测）；需要收紧时仍可设 `"auto"`（按 minted/pythontex/`\write18` 探测）或 `"false"`（按发行版传 `-no-shell-escape` / `--disable-write18` 真正关闭）。
- **配置成为唯一入口**：native、shell_escape、synctex、轮次上限由 `[build]` 控制；投稿输出目录/导言区保留、预检开关分别由 `[submission]`、`[preflight]` 控制。
- **CLI 命名统一，不做旧名兼容**：短开关以单字符为主（`-p`/`-x`/`-l`/`-d`/`-c`/`-C`/`-r`/`-w`/`-e`/`-f`/`-i`/`-s` 等），确需语义时才保留两字符（`-nq`/`-ca`/`-Ca`/`-pa`/`-sp`/`-vb`/`-pv`/`-iu`/`-ls`/`-sc`/`-ap`/`-rp`）；长开关统一小写（`--pdflatex`、`--clean-out`、`--clean-recursive`、`--clean-recursive-out`）。`-A` 改为 `-ap`、`-pr` 改为 `-rp`、`-fr` 改为 `-f`，`--pass-arg`/`--watch`/`--explain`/`--show-config` 新增 `-pa`/`-w`/`-e`/`-sc`。`--interaction` 删除，`-interaction` 只由 `[build] interaction` 决定。旧写法一律按未知参数退出 `2`，不提供别名。
- **LaTeXDiff 功能移除**：`-dc`、`--LaTeXDiff`、`--LaTeXDiff-compile`、`--diff-style` 与 `[latexdiff]` 配置段一并删除（含新旧文件、差异稿名、显示风格）；`-d` 改作草稿模式短开关。这些旧开关已不存在，继续使用退出 `2`（长开关按未知参数拦截，`-dc` 按合并短开关拦下）。需要对比稿时请用 latexdiff 自行生成 `LaTeXDiff.tex`，再 `pytexmk LaTeXDiff` 编译。
- **`-i/-iu` 直接覆盖**：不再需要额外的强制确认开关，重复执行会覆盖已有配置文件；普通编译与 `-r` 不会自动创建配置。
- **`-ls` 会写回**：列出并同步根配置 `[subprojects]`；配置缺失时先用模板创建再写入。
- **安静模式**：`-q` 移除，默认是否安静由配置 `quiet_mode` 决定；`-nq` 仅临时打开实时输出。`-interaction` 不再随安静模式变化，默认恒为 `nonstopmode`。

### 🚀 亮点

- **`-d` 成为草稿短开关**：`-dr` 删除，草稿模式改用 `-d`（`-d` 此前是差异对比，现让位给草稿模式）。草稿模式现在真的会加 `draft` 并在编译结束后摘除；异常中断留下的标记可在下次运行自愈。照旧写 `-dr` 会被合并短开关检查拦下并退出 `2`。
- **交付不再假成功**：旧 PDF、零页或损坏 PDF、归档/搬移失败都会明确报错；`outdir` 与 `auxdir` 同一目录时不会再把刚生成的 PDF 删掉。
- **诊断统一版式**：成功与失败摘要都按「等级 + 分类」分组，逐条给出 `file:line`、建议与可执行命令；`-r` 额外生成 Markdown 报告。
- **启动更快、默认零联网**：`pytexmk --version` 不再导入完整 CLI，也不做更新检查。
- **Windows 环境更稳**：临时目录不可写时自动改用项目内目录；xindy 启动失败会自动换目录或改用 perl 调用；native biber 正确读取辅助目录的 `.bcf`。
- **投稿包健壮性改造：非法名阻断、引擎错配告警、草稿态复位、面板计数与 PDF 摘要缓存**：平铺阶段命中 EM/系统非法字符或 Windows 保留名（`CON/PRN/AUX/NUL/COMx/LPTx`）的文件名在落盘前阻断并列出，不再自动清洗改名；解析原始 `.log` 首段 banner 推断构建引擎，与本次打包验证引擎不一致时给出告警（只告警不阻断）；草稿模式 `restore_draft` 后清空进程内改写集合与标记引用，保证同一进程两轮草稿开关后状态干净、源文件无残留 draft；成功面板文件计数扣除包内说明 README txt，与 ZIP 投稿条目数对齐；`_pdf_summary` 按「路径 + mtime + 大小」身份缓存页数与体积，身份失效自动重算。验证失败面板补回链保留的旧指南路径；新增不依赖本机 TeX 工具链的离线 EM 集成夹具（离线出包 / 引擎错配告警 / 缺必备产物阻断 / 失败轮保留旧包两轮循环）。
- **子项目 `-ls`/`-s` 标签体系与主文件接管**：`-ls` 扫描时按确定性规则分配调用标签——叶子目录名优先，叶子撞名用紧邻父目录名消歧成 `父_叶`，非法叶子退回完整相对路径，末尾重复再追加 `_2/_3` 序号保证唯一；同时复用既有 `has_magic` 规则解析目录内主文件：单候选记录其 stem，多候选取排序首个并标“歧义”，无候选标“未识别主文件”。`-ls` 输出改为面板风格（横幅 + 子项目数量/扫描深度/歧义计数 KV + 逐条 `标签 · 路径 · main.tex` + 分隔线 + 编译示例）。`-s` 命中目录条目后直接接管记录的主文件 stem（与文件条目同样置 `default_file`/`explicit_default`），不再进入目录二次扫描被根配置 `default_file` 带偏；记录缺失时回扫目录。报错分级：别名未命中列出可用标签（退出码 3）；目录存在但识别不到主 `.tex` 定向报错并提示检查目录内文件（退出码 1）。`check_project_name` 显式拒绝目录、文件命中返回短 stem；document 位置参数先匹配子项目标签/路径，再走嵌套 `.tex` 路径。
- **子项目第二轮优化（深度/分隔符/判定/面板/健壮性/持久化/i18n）**：默认扫描深度由 3 提至 5（钳制在 `[1,10]`），标签分隔符统一为 `_`；主文件判定额外识别 `% !TEX root` 指向的同目录文件，歧义目录被 `-s` 选中时告警并列全部候选；面板补手写保留/自动新增/歧义/无主文件徽标与自动新增/手写保留/失效淘汰计数及 rc 路径；撞名消歧支持逐级向上补祖父目录，标签撞手写别名且路径冲突时告警并保留手写别名，歧义简称命中多个目标走独立报错分支；`project_scan.exclude` 明确为追加黑名单，目录名按 basename 规范化且大小写不敏感；识别到主文件的条目以行内表 `标签 = { path = "...", main = "..." }` 落盘，`-ap` 批量编译直接复用记录的 main 免重复回扫；en 各 domain 遗留空 `msgstr` 补齐至 100%。
- **内置扫描排除黑名单扩充**：第三方依赖目录（`vendor`、`third_party`、`extern`、`external`、`bower_components`、`jspm_packages`、`pods`、`carthage`、`lua_modules`、`__pypackages__`）、各语言构建/中间产物目录（`target`、`obj`、`packages`、`artifacts`、`cmakefiles`、`meson-build`、`meson-private`、`build-aux`、`autom4te.cache`、`dist-newstyle`、`wheels`、`wheelhouse`、`htmlcov`）与通用缓存/日志目录（`cache`、`caches`、`logs`、`log`）纳入 `EXCLUDED_DIRS`，扫描、递归清理与 watch 轮询一并跳过；R 包库目录 `renv`、`packrat` 纳入子项目扫描私有排除清单。带版本/平台后缀（`*.egg-info`、`*.dist-info`）与前缀命名（`cmake-build-*`、`Debug/Release`）的目录仍受 basename 全等匹配口径限制，不在内置名单内。
- **EM 投稿包说明移至包外并接入多语言**：EM 平铺包的上传指南从 ZIP 内移出，写到 ZIP 旁 `<项目>-em-submission-notes.md`，ZIP 内只留实际投稿文件；验证失败时保留上次成功 ZIP 及其对应指南，只更新诊断日志。`.nlo/.nls/.ilg` 按 Aries/Elsevier 指南归入官方 Manuscript，其余未列举的索引/术语表产物（`.idx/.ind/.glstex` 等）仍在指南中标「需核对」。包内说明、EM 指南、诊断日志与打包告警/阻断/校验文案接入新 Babel `submission` 域并补齐英文译文；终端 EM 验证摘要默认只显示结论、短引擎名与页数，引擎版本/发行版进入诊断日志，`-vb` 另起一行展示。新增 `docs/submission-presets.md` 记录各平台/流程官方要求、链接与人工核对日期。
- **`-sp`/`-ap` 分段面板与静默通道**：`-ap` 批次子流程经静默通道抑制内部横幅、每轮检测报告与警告摘要、时长表，只向批次侧回传分步面板与汇总；每个子项目出 `预处理 → 编译 → 后处理` 分步面板，有异常附错误块，失败项归入 `+-- [失败]` 分类块（不显退出码），子项目不补各自完成横幅。批次标题横幅走 `additional`（蓝粗线，同「开始预处理」），子项目条幅走 `running`（黄粗线，同 `1 次 X 编译`）；成功 `▓`、告警 `!`、错误 `✕` 配色不变。失败分支统一为「失败阶段 → 缺失项/定位信息 → 旧包状态」三段式，收尾补空行与白色收尾线后再非零退出；面板耗时统一 2 位小数。`category_header` 上提为共享构件。
- **陈旧检查纳入文献与图像、轮数未知显式标注**：PDF 与材料同版检查由仅比对入包 `.tex` 扩展到全部入包文件（`.bib`、图像晚于 PDF 同样提示重编译）。解析不到编译轮数时，包信息行与验证轮数项显式标注“轮数未知/未知”，与 0 轮区分，不再静默省略。

### 🩹 修复

**编译与产物**

- 草稿模式修复后，`-d` 正常生效；非 UTF-8 源文件只报可读错误，不改写文件。
- SyncTeX：取样行从正文开始，支持 `\input`/`\include` 子文件；明文 `.synctex` 与 `.gz` 一样归档、校验和清理；缺产物会触发重编并给出 `-f` 提示。
- PDF 修复只处理项目内被真实引用的文件，失败保留原件；辅助文件自愈不再把注释里的花括号误判成截断。
- 投稿包强制包含主入口 `.tex`；原样模式按字节复制，不再把 CRLF 归一成 LF。

**清理与文件**

- 清理恢复 2×2 语义：`-c` 只清辅助文件，`-C` 再加根目录并删输出，`-ca` 递归全项目，`-Ca` 递归并在能确定主文件时删输出；`-c/-C` 缺唯一主文件退出 `1`，`-ca/-Ca` 不再要求。
- 递归清理只删构建产物：`.xml`、`.tmp`、用户手写 `.ist` 与图片不会被误删；`.bbl`、`.xdv`、`.xdy` 按产物清理。
- 搬移改为「临时文件 + 原子替换」，失败回滚，任何时刻目标位置都不会出现空窗。
- 配置、草稿标记与 `.pytexmkrc` 改为原子写；外部命令结束清理 `.pytexmk-tmp`。
- **清理命令改用完成面板**：`-c/-C/-ca/-Ca` 不再打印“运行时长统计表”（清理与编译互斥，表里只剩 0.000x s 的删除步骤），也不再打印“已完成清除…的指令”。改为 `▓` 底纹的「清理完成」横幅 + `方式`（辅助文件 / 辅助文件 + 输出 / 全项目辅助文件 / 全项目辅助文件 + 输出）、`已删除文件`、`用时`；`-ca/-Ca` 额外给出 `对应文件夹`（命中文件夹数），`-C/-Ca` 额外给出 `Build`（输出文件数及文件名）。失败时按 `+-- [失败] · N` 列出全部失败项（超宽时在标点处换行、续行对齐到 `-->` 之后），无失败不显示该块。`-vb` 继续在删除过程中逐文件打印 `INFO 删除成功: …`。`Build` 行只统计真正删除成功的输出文件（删失败的文件只留在 `[失败]` 块里），没有输出可删时只报 `0 个`，不再输出空括号。

**索引与参考文献**

- 命名索引真正调度（如 `\makeindex[name=author]`），索引工具在辅助目录执行，陈旧根目录副本不再遮蔽新产物。
- nomencl、makeidx 在 native 构建下同时检查项目根与辅助目录，`\printnomenclature` 不再长期空白。
- glossaries 的 xindy 后端能正确识别 `.xdy`，遇到 Windows 启动器 `720005` 或 `267` 时自动重试，仍失败才报原始错误。
- 纯 `glossaries-extra` 项目会调用 `bib2gls`，术语表不再为空；`.bib` 变化会进入依赖快照并触发重编。
- 纯 bib2gls（无 biber/bibtex）项目在外部工具写出 `.glstex` 后，续编闸门凭「待消费产物」标记再补一轮，避免产物尚未被 TeX 读入就提前收敛、术语表停留在旧状态。
- biber/bib2gls 默认静音，`-nq` 时才把工具输出送到终端。

**诊断与输出**

- 成功/失败摘要统一分组版式，警告与错误按类别折叠，附建议和可直接执行的命令；日志缺失或解析失败不再当成「零警告」。
- 计时口径修正：多轮 BibTeX/makeindex 累加而不是覆盖；编译结束只打印各步骤时长与总计。
- 帮助页固定 96 列，不再随超宽终端拉伸；移除退出码表，改为出错时直接说明原因与下一步；魔法注释说明明确「只扫描主文件前 50 行」。
- 终端日志按宽度折行，续行与正文首列对齐；安静模式只打一行静态进度，不再转圈，也不会因终端写阻塞而卡死。
- **投稿包面板改为分区式**：`投稿包已生成` 用 `print_message(..., "additional")` 的 X 底纹横幅。摘要第一区为 `包路径`、`包信息`（体积、文件数、PDF 页数、编译轮数合成一行，缺页数/轮数时自动省略）、`导言区`、`诊断日志`、`SHA-256`；第二区为 `产物检查`（通过时绿色一行，缺 `.fls`/PDF 陈旧时黄色两行）；问题改为 `+-- [扫描解析] · 5c/2f` 分类头，标题里带“逐字位置与全部计数见诊断日志”，条目仍只列前 5 项。引导线由 `...` 改为 `:`；`包路径`/`诊断日志` 按项目根相对显示；同一 `文件:行号` 上的多个字符合并成一行（`ć Č č ş（4 种）`），只有重复出现才写 `×N`，U+ 码移入日志；问题块末尾白线收尾。`-vb/--verbose` 展开完整 SHA-256、打包耗时，并在分类头下补一行 `计数：c 字符 / f 文件 / p 宏包` 说明计数含义，逐字符列出全部位置、问题不再截断到 5 条。
- **`-sp` 产物检查（只提示不拦截）**：面板新增三行黄字，均同步写入诊断日志的“产物检查”小节——缺少 `.fls` 时提示“已按后缀兜底收集，可能混入未引用文件，建议先编译一次”；入包源文件比 PDF 新时提示“PDF 早于 N 个源文件，建议重编译后再提交”；`Build/<名>.pdf` 不存在时提示“包内不带 PDF，建议先编译再打包”（此前这种情况仍会绿色报“通过”）。三者都只提示，不改变打包结果，退出码仍为 0。
- **`-sp` 仍在最后一条分割线下报错**：终端在摘要面板末尾的 `=` 线下方逐条打印前 5 项问题（每个字符的首现位置与次数；`keep_preamble=true` 时的未处理宏包），超过 5 项则追加“其余 N 项见诊断日志”；发现问题不中断流程，退出码保持 0。已被导言区净化自动注释的宏包不算待办，改在面板里以“已在提交副本中注释，无需手改”一行提示，不占用这 5 行；诊断日志、包内说明与结论同步区分“已处理/需手改”。逐字计数与全部 `文件:行号` 仍写进 `<项目>-submission.log`。

**CLI 与配置**

- `-ap` 按 `[subprojects]` 书写顺序编译，不继承 `-w`，失败不中断其余项目，最终以首个失败子项目的退出码结束。
- `-s` 支持叶子目录名、大小写不敏感与反斜杠；未知别名退出 `3`。
- `-ls` 写回时保留手写别名、注释与原顺序；写盘失败以配置错误 `4` 退出。
- 配置段类型错误、TOML 语法错误以退出码 `4` 结束并说明位置，不再抛 traceback。
- 短开关不再被 argparse 合并或缩写：`-dc`、`-dr`、`-cr` 这类写法会直接报错并要求分开书写（退出 `2`），不会再被拆成 `-d -c`（草稿 + 清理）或 `-d -r` 两个动作；`allow_abbrev=False` 让 `-n`、`--draf` 这类前缀写法直接报未知参数（退出 `2`），不会静默等于 `-nq`、`--draft`。
- **子项目清单无效别名自动清理与面板路径/徽标修正**：合并阶段校验手写别名有效性——命中本次扫描结果、指向实体文件、同级 `<路径>.tex` 存在，或目录内可识别主 `.tex`，否则从 rc 淘汰并在面板黄字列出已清理项（别名 + 路径）；面板条目第一列为 `-s` 调用标签，第二列按当前 OS 原生分隔符显示子项目相对路径，配置文件位置同样相对项目根显示，不再打印完整绝对路径；状态徽标（保留/自动/无主文件/歧义）改为分段 `Text` 渲染，不再把 `[green]自动[/green]` 这类 Rich 标记当明文泄漏到终端；编译示例只在带可识别主文件的条目中选取，避免首条不可编译时给出必然失败的 `-s` 命令。
- **watch 快照关闭目录句柄、变化去抖二次确认、产物清单变动才重扫基线**。

**平台与打包**

- 系统 `TEMP` 不可写时，把 `TEMP/TMP/TMPDIR` 一起指向项目内 `.pytexmk-tmp`，并打印一条警告。
- `python -m pytexmk --version` 走快速路径；不再自动检查更新，帮助、编译收尾与版本输出均零联网。
- 打包与依赖对齐 Python 3.15；`pytexmk.data` 同时包含中英文 README，英文环境不再回退到中文。

**投稿扫描与兼容性**

- **修复多目录 `\graphicspath` 被正则截断**：投稿包静态扫描原先用 `[^}]*` 捕获参数体，在第一个内层目录的收尾 `}` 处截断，导致 `{{a/}{b/}}` 中第二个及以后的插图搜索目录丢失；改为复用 preflight 的花括号配对与条目拆分，相邻/逗号分隔的多目录均能完整解析，并补多目录收图回归测试。
- **投稿扫描跳过注释内容**：非 ASCII 字符与 pdflatex 兼容性扫描复用 `mask_tex_noncode`，行内注释（行首或行尾）、`comment`/verbatim/lstlisting 等环境以及 `\verb` 内容里的字符一律不计入告警；注释内的字符也不再出现在包内清单。
- **`\iffalse` 块不再特殊屏蔽**：条件块要靠 `\if…`/`\fi` 配对深度判定，注释或宏式条件（`\ifthenelse{}` 等）一掺进来就极易算错，漏屏蔽会把整篇正文当注释、静默判“干净”且导言区不净化。现在块内内容一律按正文统计：字符照报、块里的 `\usepackage` 也按真实加载处理，宁可多报不漏报。
- **URL 与代码片段参数按字面处理**：`\url`/`\nolinkurl`/`\path`/`\href` 的首个参数、`\lstinline` 的代码参数都按字面读取，其中的 `%` 不再被当作注释起点（此前 `\url{.../a%20b} 正文` 会把同一行后半段一起吞掉）；参数内容原样保留、不参与字符统计，`\href` 的第二个参数仍按普通正文解析。
- **兼容性体检只看进包文件**：`scan_compat` 改为只接收显式源文件列表（整项目扫描分支与其兜底逻辑已删除），`build_pack` 在打包完成后按实际 staged 的 `.tex` 调它；未被 `.fls` 引用、没进 zip 的稿件（如另一语种 `main-cn.tex`、`Section/cn/*`）不再计入字符告警、包内说明与诊断日志。`.fls` 的相对 `INPUT` 改按项目根解析，不再依赖调用方工作目录。
- **导言区净化修复**：同一行 `\usepackage{a,b}` 摘除不兼容宏包时不再丢失换行（此前会把下一行拼上来）；CRLF 源文件保持 CRLF；注释里提到的宏包/命令不再被当成"已加载"。
- **补齐 `cli_workflow` 域遗留中文面板/校验文案**：清理结果文件名分隔符、不兼容宏包注释提示、配置校验错误（未知键/类型不符/枚举取值/子项目段/解析失败）、配置来源标签、批量编译子项目面板行与 Ctrl+C 中断提示接入 `cli_workflow` 域并补齐英文译文；`submission` 域残留的文件名分隔符一并接入。
- **澄清 `.bbl` 收包口径并清理 i18n 废弃条目**：README 中英与源码 docstring 区分默认预设（只带源 `.bib`，不附 `.bbl`）与 `em` 平铺包（另收本轮 `.bbl`/`.bst`，按 Manuscript 上传）；各 `.po` 中 babel `--previous` 保留的注释态废弃条目（`#~`）全部清空并重编译 `.mo`。
- **`-sp` 诊断日志**：投稿包生成时在 zip 同目录另写 `<项目>-submission.log`（不进包），内容包括逐字计数、每个字符前 10 处 `文件:行号`、不兼容宏包原因、导言区净化项、SHA-256 与结论；终端面板只保留摘要和一行数量指引，不再刷长清单。扫描阶段记录每个非 ASCII 字符的出现位置（注释已跳过）。

### ⚡ 性能

- **文件身份不再靠 `resolve()`**：新增 `pathid`（`st_dev + st_ino` 为身份，取不到时回退到词法规范化路径），源文件清单、`.fls` 依赖、辅助文件链、工具输入的去重全部改用它。Windows 上 384 个依赖文件的 `Path.resolve()` 从 ~0.26 s 降到接近 0（`nt._getfinalpathname` 不再被逐段调用）；Linux 上 `resolve()` 本就便宜，这项收益相应更小。
- **跳过编译的判定改为按代价排序**：先查“是否收敛”“源文件是否变过”，任何一条不满足就立即返回，不再为 6 个产物算 SHA-256、为 PDF 算摘要并跑 pypdf 解析。实测同一份已收敛 30 页论文工程、第二次调用的总耗时由 1117–1224 ms 降到 440–506 ms（约 −60%）。
- **检测器改为“一轮一读”**：`CompilationDetector` 增加轮次缓存与 `LogFacts`，`.log` 一轮只读一次、只扫一次（此前同一轮被读 7 次），`.aux`/`.toc`/`.out` 的读取与归一化结果同样按轮复用；`invalidate_cache()` 在每次外部工具（xelatex/biber/makeindex/pythontex）跑完后显式失效，不靠 mtime 猜测。六维检测结果、重跑签名、残留提示仍逐字段一致。
- **源文件枚举改用一次 `os.walk` 剪枝**：隐藏目录、输出/辅助目录、带独立 `.pytexmkrc` 的子项目在下降前就从 `dirnames` 里摘掉，不再先枚举整棵树再按路径分量过滤，也不再为每个 `.tex` 反复向上查配置文件。
- **PDF 校验只在“真的变了”时解析**：`inspect_pdf` 结果按 `(路径, dev, inode, size, mtime_ns)` 进程内缓存；构建基线同时记录 PDF/SyncTeX 的 `(size, mtime_ns)`，跳过编译的判定先比身份、命中就直接复用上次验过的结论。`pypdf` 只在确需解析时导入。实测 30 页 0.86 MB 论文：冷调用 94 ms（含导入），身份命中后 0.01 ms/次。
- **`--watch` 轮询改用 `os.scandir` 剪枝**：`rglob("*")` 会先把 `Build/`、`Auxiliary/`、点目录整棵枚举再过滤；改为下降前剪枝 + `DirEntry.stat()` 复用目录项信息。同一棵树（82 个监控文件）单次快照由 64.5 ms 降到 1.1 ms。
- **子进程输出按批渲染**：非安静模式此前逐行 `console.print`（3000 行日志 225 ms）；改为一次把队列里已排好的行合并成一段渲染（上限 200 行/次），行序与内容不变，3000 行降到 95 ms；安静模式仍然一个字都不打印。
- 本机基准（Windows、XeLaTeX+biber、30 页、3 轮）：全量路径的 Python 时长由 ~1.80 s 降到 ~0.37 s（−79%），跳过编译路径由 1117–1224 ms 降到 382–411 ms（约 −65%）；编译产物逐字节等价（同长度目录下 `.log` 除时间戳外完全一致，PDF 页数与抽取文本 SHA-256 相同）。

### ✅ 验证

- `uv run pytest -q tests`：**784 passed, 2 skipped**（Windows；跳过项：本机缺预编译 `.fls` 的 EM 解包用例、Windows 大小写不敏感下的 pathid 用例）。
- `uv run ruff check src tools tests`：`All checks passed!`。
- `uv run python -m compileall -q src\pytexmk`：通过。
- `uv run python -m pytexmk.cli --version`：`PyTeXMK 1.2.18`。

## v1.2.17 - 2026-11-16

### Smoke test 的 SIGPIPE 修复

- Rocky Linux 8 的 smoke test 同样使用 `ldd --version | head -n 1`，在 `pipefail` 下返回 141，导致 Linux 二进制明明已构建成功、smoke 却失败，GitHub Release 被跳过。
- 改为 `ldd --version 2>&1 | awk 'NR==1'`，读取完整输出后再取首行。

## v1.2.16 - 2026-11-16

### Linux 二进制改用带共享库的 managed CPython

- **根因**：manylinux_2_28 镜像自带的 `/opt/python/cp315-cp315` 是静态构建，PyInstaller 报 `Python was built without a shared library`，导致 `Pack binary` 直接退出。
- **修复**：容器内先 `uv python install 3.15`，再以 `UV_PYTHON=3.15` 执行 `uv sync`，使用 uv 管理的带 `libpython.so` 的 CPython 3.15；镜像自带的静态 Python 只用于安装 uv。
- glibc 水位仍由 `check_glibc.py` 对产物做硬门禁，不因更换解释器而放松。

## v1.2.15 - 2026-11-16

### CI 失败尾行逐行注释

- `run_command` 在 Actions 中除汇总错误外，把最近 8 行输出逐行打成独立 `::error::tailN::` 注释，避免长命令或单条注释被截断后看不到 PyInstaller 的真实错误。
- 用于定位 manylinux 容器内 `pack.py` 在 PyInstaller 启动阶段退出的具体原因。

## v1.2.14 - 2026-11-16

### 容器内 PyInstaller 显式安装与失败尾行

- Release 在 `uv sync --locked --dev` 后增加 `uv pip install 'pyinstaller>=6.22.3'`，把 PyInstaller 明确装进 manylinux 的 `.venv`，不再依赖 dev 组在容器内的解析/安装结果。
- `run_command` 的 Actions 错误注释改为只输出退出码与最近输出尾行，避免长命令列表把真正的 PyInstaller 报错挤出注释。

## v1.2.13 - 2026-11-16

### CI 打包失败可观测与命令回退

- Release 的 `Pack binary` 回退为项目环境内的 `uv run python tools/pack.py pack`；上一版额外叠加 `--with pyinstaller` 会在容器内重新解析并安装依赖，反而引入网络/临时环境变量。
- `tools/utils.py` 的 `run_command` 在 GitHub Actions 中失败时输出 `::error::` 注释，并附带最近 8 行命令输出；无需登录 GitHub 即可在 job 注释中看到 PyInstaller 的真实错误行。
- 本地 `uv run python tools/pack.py pack` 在 Windows 与 WSL/Linux 均已成功（Linux 产物约 6.95 MB）。

## v1.2.12 - 2026-11-16

### Linux Release 诊断步骤修复

- **真实根因**：manylinux 容器的 `Show versions for diagnostics` 使用 `ldd --version | head -n 1`，在 GitHub Actions 的 `bash -e -o pipefail` 下被 `head` 提前关闭管道触发 SIGPIPE，步骤返回 141，后续 `Pack binary` 全部被跳过。改为 `awk 'NR==1'`（读取完整输入，不再产生 SIGPIPE）。
- `gcc -dumpfullversion -dumpversion` 增加 `|| true`，避免诊断命令本身成为发布门禁。
- 保留 `uv run --with 'pyinstaller>=6.22.3'` 与 `::error::` 注释，作为后续 CI 打包的可观测性保障。

## v1.2.11 - 2026-11-16

### CI 打包诊断与依赖显式化

- **Linux 打包命令**：Release 工作流改为 `uv run --with 'pyinstaller>=6.22.3'`，不依赖开发依赖组是否已进入运行环境；解决 manylinux 容器中 `python -m PyInstaller` 找不到模块时快速失败、但普通日志不可见的问题。
- **失败可观测**：`tools/pack.py` 未捕获异常时额外输出 GitHub Actions `::error::` 注释，未登录也能在 job 注释里看到异常类型与消息，不再只看到 `Process completed with exit code 1`。
- 本版本仅用于验证并补齐 GitHub Release 的三平台二进制；PyPI `1.2.10` 已发布。

## v1.2.10 - 2026-11-16

### 发布工具链修复

- **Linux 二进制打包**：`tools/pack.py` 改为 `sys.executable -m PyInstaller` 调用，不再依赖 PATH 中的 `pyinstaller` 可执行脚本；避免 manylinux 容器里 `uv run` 环境下入口脚本不可见时，`Pack binary (onedir, source mode)` 在启动阶段直接失败。
- **`make upload` 返回值校验**：`git tag` / `git push` 失败时立即停止并返回非零退出码，不再打印“成功上传标签”的假成功日志；标签已存在且指向当前 HEAD 时视为可重试成功，指向其他提交时拒绝覆盖。
- 本版本是 `1.2.9` 的发布工具链补丁；`1.2.9` 的 PyPI 发行已成功，补发 `1.2.10` 以补齐 GitHub Release 的三平台二进制资产。

## v1.2.9 - 2026-11-16

### PyTeXLogs 0.5.0 接入与诊断增强

- **依赖升级**：`pytexlogs>=0.5.0`，删除 `diagnostics.py` 中对 0.4 的 `inspect.signature` 参数探测和 `TypeError` 最小参数降级；直接使用 `write_report_file` / `report_path`。
- **可执行建议上下文**：改用 `hint_for_entry(..., jobname=..., root_file=..., language=...)`，失败命令里的 `biber <jobname>`、`xelatex <主文件>.tex` 会显示成 `biber main`、`xelatex main.tex`。
- **警告也有建议**：成功摘要的 top-3 警告不再只给一行文本，同样打印 `↳` 建议与命令；中英文跟随终端 locale。
- **排序修正**：错误/警告按级别、文件、行号排序，不再只按文件排序。
- **uv 源**：为 `pytexlogs` 单独指定官方 PyPI 源，避免刚发布时清华镜像未同步导致 `uv sync --locked` 失败；`publish-url` 修正为 `https://upload.pypi.org/legacy/`。
- **PythonTeX 自动调度**：首轮 LaTeX 生成 `*.pytxcode` 后，自动在该文件所在目录运行 `pythontex <jobname>`，再补一轮 LaTeX；native 构建在 `Auxiliary` 内运行，传统构建在项目根目录运行。`MySubProcess.run_command` 新增 `cwd` 参数，不改变既有调用的默认行为。
- **preflight 误报修复**：`\input`/`\include` 正则增加控制序列边界，避免把 `\inputsection{...}` 解析成 `\input section`；路径中含 `#1` 或 `\langdir` 等宏时只给 warning 并跳过存在性检查；`\newcommand`/`\def`/`\newenvironment` 的定义体先屏蔽再检查，定义里的模板 `\input` 不再被当成真实输入。真实缺失的静态文件仍报错。
- **`make inswhl` 嵌套 uv 锁修复**：原目标先用 `uv run` 启动脚本，父 uv 持有工具目录锁，脚本内再调 `uv tool uninstall/install` 会在 Windows 报 `.lock` 拒绝访问；现改为在 Makefile 外层直接执行两条 `uv tool` 命令，并用 `$(wildcard dist/*.whl)` 传入 wheel。
- **Windows venv 兼容修复**：项目 `.venv` 被 WSL `uv` 创建成 Linux 布局后，Windows `uv` 会因 `lib64 -> lib` reparse point 拒绝删除而让 `make clean` / `make whl` 在脚本启动前失败；已在 Windows 侧重跑 `uv sync` 重建为 `Scripts/` + `Lib/` 布局，并让符号链接权限不足的测试按环境跳过。
- 测试：`tests/test_diagnostics.py` 新增 4 项，`tests/test_external_tools.py` 新增 3 项，preflight 新增 4 项，全量 **176 passed, 1 skipped**；ruff 通过。

> 依据 `docs/2026-11-16-功能与CLI审查.md` 的全量整改。编译正确性（C1–C6）、
> 失败诊断（3.3）、原生命名目录（3.7）、投稿打包与 Unicode 转换（3.9）
> 已落地；`preflight`（3.2）、`--diff-style`（3.5）、索引样式配置（3.8）、
> 清理安全（U6）同步补齐。**尚未落地**的条目见 `docs/2026-11-16-整改遗留.md`。

### 🔴 编译正确性（C1–C6）

- **C1 源文件快照**：改用 `.fls` 的 `INPUT` 记录识别真实依赖（跨目录 `\input`、图片、`.bib`、`.cls`），无 `.fls` 时才按后缀兜底；按 `resolve()` 去重，`--skip` 判断不再漏判。
- **C2 构建指纹**：`BuildState.save_round` 落盘 `build_key`（引擎/交互模式/shell-escape/草稿/原生/输出目录/辅助目录/额外参数/版本 的 sha256）。参数一变即重编译；同参数重复运行才跳过。
- **C3 草稿模式自愈**：开启时先完整备份源文件并注册 `atexit`，`try/finally` 中调用 `restore_draft()` 精确还原；异常退出也不再把 `\includeonly`/草稿标记留在正文里。
- **C4 bib2gls**：识别 `.pytxcode`/bib2gls 信号后单独调度一次，原生命名目录下传 `--dir=<auxdir>`。
- **C5 shell-escape**：`detect_shell_escape()` 扫描 minted/pythontex/shellesc/svg/gnuplottex/tikzexternalize/`\write18`，默认 `auto` 只在需要时加 `-shell-escape`。
- **C6 PDF 修复零残留**：同目录临时文件 → `fsync` → `os.replace` 原子替换；失败只删临时文件，原 PDF 逐字节不变；不再产生 `.bak`/`.tmp`。优先 `qpdf`（保留书签/元数据），`pypdf` 兜底。

### 🧭 构建与目录（3.3 / 3.6 / 3.7 / 3.9）

- **原生目录构建（3.7 中期方案）**：`[build] native = auto` 时 `xelatex` 直接 `-output-directory=<auxdir> -jobname=<project>`，辅助文件从源头写进 `Auxiliary/`，根目录不再"搬进搬出"；`-o` 归档只移动最终 PDF/SyncTeX。
- **失败诊断（3.3）**：新增 `diagnostics.py`，失败打印"发现 N 个错误 + 最多 5 条 `file:line` + ↳ 可执行建议 + 安装命令 + `pytexlogs <log> --open`"；成功只报 top-3 警告并给出剩余条数。
- **投稿打包（3.9）**：新增 `submission.py`。按 `.fls` 收集项目内依赖、复制 `.bbl`、生成 `pytexmk-submission-notes.txt`（转换清单 + pdflatex 兼容警告），zip 固定 1980 时间戳可复现，staging 目录必删、无 `.tmp` 残留。
- **Unicode 深度转换**：覆盖希腊字母大小写、集合/逻辑/运算/箭头、`°℃µ‰§©®™€£¥Å•`、破折号/引号、全部上下标数字、`½¼¾`、全角标点、连字 `ﬁﬂ`，以及 NFKD 组合音标（`é`→`\'{e}`）与全角字符；`\verb`/verbatim/lstlisting/minted 内的内容不转换。
- **导言区净化**：`-sp` 默认注释 `fontspec/unicode-math/ctex/xeCJK/luacode/luatexja/polyglossia/selnolig` 及 `\setmainfont` 等字体设置，补 `fontenc`/`inputenc`/`textcomp`；一行多宏包只摘掉不兼容项。可用 `--keep-preamble` 关闭。
- **`.bbl` 也转换**：biber 生成的 `.bbl` 常带 Unicode，投稿包会对它做同一套转换，否则 pdflatex 在参考文献处仍会炸。
- **残留字符定位**：无法转换的字符（中文、日文、emoji、`☃` 等）不再"静默保留"，而是按 `file:line` 列进说明文件与终端，并明确提示 pdflatex 无法处理中文正文。
- **`--pack-verify`**：在临时 staging 目录真跑一次 pdflatex，结果（通过/失败 + 日志尾部）写进说明文件；`--include-bib` 可把 `.bib` 一并打包。

### 🧰 CLI 体验（U1–U8 部分）

- `-d/-dc` 由 `nargs="*"` 改为 `nargs="?"` + 后处理：`-d OLD NEW` 不再吞掉 `document`，`-d` 单独使用等价于全部。
- 新增 `-q/--quiet`、`--native/--no-native`、`--shell-escape/--no-shell-escape`、`--interaction`、`--pass-arg`、`--max-runs`、`-sp/--submission-pack`、`-pc/--pdflatex-check`、`--submit-dir`、`--no-preflight`、`--clean-dry-run`、`--diff-style`、`--doctor`、`--watch`、`--keep-preamble`、`--pack-verify`、`--include-bib`。
- 新增 `-io/--includeonly`（隔离的 `Build/partial`、`Auxiliary/partial`）、`-A/--all-subprojects`（批量编译 + 汇总表）、`--synctex-check`（正向/反向定位校验，错误码 7）、`--report [PATH]`（PyTeXLogs JSON 报告，成功/失败都写）、`--fail-on warning`（警告/排版提示触发退出码 6）、`--explain`（只解释本次有效配置）、`--show-config`、`--validate-config`。
- 新增 `--jobname NAME`：PDF/aux/synctex/报告与构建状态按输出名组织，`.tex` 源文件仍按主文件名；投稿包把 `.bbl` 回落到主文件名，避免期刊端缺 `.bbl`。
- `-ls` 会保留仍指向真实路径的手写子项目别名，不再整体清空。
- `[index] glossaries_tool = "makeglossaries"` 可让多 glossary 项目改走 `makeglossaries`（默认仍 `makeindex`；相同命令自动去重）。
- `finalize` 预览后不再提前 `exit`，后续步骤仍会执行。
- 退出码在 epilog 公开：0 成功 / 1 参数或环境错误 / 3 子项目未找到 / 4 配置错误 / 5 编译失败 / 6 `--fail-on warning` / 7 SyncTeX 校验失败 / 8 投稿包 pdflatex 验证失败。
- 版本串去掉 `[i]`；更新检查可用 `PYTEXMK_NO_UPDATE_CHECK` 关闭。

### 🧪 质量验证

- 新增 `--completion bash|zsh|fish|powershell`：从 argparse 自动提取全部选项，输出纯文本补全脚本后退出（不经过 rich 横幅）。
- 全量 `pytest`：**176 passed, 1 skipped**（Windows 专属用例在 Linux 跳过）。
- WSL + MiKTeX 26.5 真机端到端：失败用例 exit 5 且根目录零辅助文件残留；成功用例 `Build/main.pdf` + `Auxiliary/main.{aux,fls,log,out}`；二次运行正确跳过；`-sp` 产出可复现 zip 并列出 fontspec 不兼容项；`-pc` 正确报错。
- 投稿包真机验证：含 fontspec/unicode-math/`α β ≤ ° ² é µ`/verbatim 的稿件，`-sp --pack-verify` 在临时目录 pdflatex **编译通过**；含中文的稿件正确报出 `cjk.tex:18 中` 并以验证失败提示人工处理。
- 新增能力真机验证：`--synctex-check` 正向第 1 页 / 反向 `main.tex` 行定位通过；`-io sec1` 只输出指定 `\include` 章节到 `Build/partial`；`-A` 批量编译两个子项目并汇总；`--fail-on warning` 对 Overfull 警告返回 6；`--explain` / `--show-config` / `--validate-config` 输出正常。


## v1.2.8 - 2026-11-15

### ⚠️ 破坏性变更（二进制分发）

- **Linux 二进制的 glibc 水位从 2.38 降到 2.28**：以前在 `ubuntu-latest`（已升至 26.04 / glibc 2.43）上编译，产物实际要求 2.38，Ubuntu 22.04、Debian 11/12 等一大批发行版装上也起不来。现在改为在 `quay.io/pypa/manylinux_2_28_x86_64`（AlmaLinux 8 / glibc 2.28）容器内构建，覆盖 Ubuntu 20.04+ / Debian 10+ / RHEL 8+；构建环境不再随 runner 升级而漂移。
- **macOS 二进制只发布 arm64**：`macos-latest` 早已切到 arm64，但 `zip_release.py` 里写死了 `-x64` 后缀，导致发出去的是"名字写 x64、实际是 arm64"的错标包，`install.sh` 又只接受 x64 因而直接拒绝安装。现在资产统一为 `pytexmk-<版本>-macos-arm64.zip`，Intel Mac 走 uv 通道（`uv tool install pytexmk` 或给脚本加 `-m uv`）。

### 🏗 打包与 CI

- `Release.yml` 拆出独立的 `build-binary-linux` job（容器内构建），Windows / macOS 留在矩阵里，macOS 指定 `macos-26` + `arm64`，并在打 zip 前用 `file` 断言架构。
- 新增 `tools/check_glibc.py`：扫描产物（连同 `_internal` 里捆绑的 `.so`）引用的 `GLIBC_*` 符号，超过基线就让 CI 失败，不再把问题留给用户。
- 新增 `smoke-linux-artifact` job：在 `rockylinux:8`（真实 glibc 2.28）里解压并运行一次 `pytexmk --version`，验证"声称能跑的最老环境"确实能启动。
- 新增子进程环境回归探针：用假 TeX 引擎回写 `LD_LIBRARY_PATH`，断言外部程序拿不到打包目录（防止 `OPENSSL_3.2.0` 类问题复发）。
- `tools/zip_release.py` 支持 `--arch {x64,arm64}`（默认 `x64`），资产命名由平台 + 架构共同决定。

### 🐛 Bug 修复

- **🔴 打包后调用 lualatex 报 `version 'OPENSSL_3.2.0' not found`**：PyInstaller 把 `_internal` 前插到 `LD_LIBRARY_PATH`（Windows 上还有 `SetDllDirectoryW`），子进程继承后优先加载了打包目录里的 `libssl.so.3` / `libcrypto.so.3`。新增 `pytexmk.runtime_env`：
  - `child_env()`：有 `*_ORIG` 就用它还原（空值表示原本没有该变量），否则按 `realpath` 把打包目录条目摘掉
  - `external_process_scope()`：Windows 下在 spawn 的瞬间 `SetDllDirectoryW(None)`，退出后恢复
  - `subprocess_runner` 的两处 `Popen` 均已接线；配 `tests/test_runtime_env.py`（源码运行 / 摘除 / `*_ORIG` 优先 / 空值删除 / `DYLD_LIBRARY_PATH` / 软链 realpath / Windows 清空-恢复）

### 🛠️ 安装与升级

- `tools/install.sh` 新增 `-m zip|uv` 双通道：`zip`（默认，下载打包二进制）与 `uv`（从 PyPI 源码安装，适用于 Intel Mac、glibc 过低或想要源码版）；uv 通道用 `uv tool dir --bin` 定位启动器，`-d/-b` 会给出"被忽略"的提示。
- 架构映射补齐 `arm64`：Linux arm64 / macOS x64 明确拒绝并指向 uv；glibc 门槛文案改为 2.28。
- 修复消息以 `-` 开头时 `printf` 把格式串当成选项（`printf: -m: invalid option`）的问题，四个打印助手统一改为 `printf -- "$fmt"`。
- `check_version` 的升级文案按平台分流：Linux/macOS 的 `onedir`（zip 解压版）统一提示**重跑 `install.sh`**（`curl -fsSL … | bash -s`）并附 uv 备选；`unknown` 的 Linux/mac 渠道补上"安装脚本"一行。en 译文同步更新（`make pot` → `update` → 手工 msgstr → 编译 `.mo`）。

### 🧪 质量验证

- 全量 `pytest`：**118 passed, 1 skipped**（Windows 专属用例在 Linux 上跳过）；`ruff check src tests tools` 全绿。
- `install.sh` 真机验证：`bash -n` 通过；zip 通道装 1.2.7 后 `--version` 正常、重复执行即就地升级；uv 通道 `-m uv -v 1.2.7` 安装成功且启动器路径正确；macOS Intel / Linux arm64 / macOS arm64 三个架构分支行为符合预期。
- `check_glibc.py` 自测：对 `/usr/bin/git`（需 GLIBC_2.38）用基线 2.28 判失败、2.99 判通过，退出码 1 / 0 正确。
- `zip_release.py` 自测：`macos --arch arm64` 生成 `pytexmk-<版本>-macos-arm64.zip`，内含 `pytexmk/pytexmk`。

## v1.2.7 - 2026-10-17

### 🐛 Bug 修复

- **🔴 `pytexmk -l` 一直编译到安全上限（11 次）**：`bib_judgment()` 里 `bib_file_path = Path(self.bib_file)` 拿的是 `.aux` 中 `\bibdata{References}` 的**裸文件名**（无 `.bib` 后缀），`Path("References").exists()` 永远为 False，于是每一轮都重新判定"文献需要 2 次编译"；而 `_is_log_stalled()` 要求 `bib/idx/toc/aux/out` **全部**归零才肯判定停滞，只要 bib 维度非零就一路空转到 `max_extra_compilations=10`（合计 11 次）。修复三处：
  - 新增 `_resolve_bib_files()`，按 `<name>.bib` → `<name>` 逐个探测（支持 `\bibdata{a,b}` 逗号分隔多文件），`self.bib_files` 保存真实存在的路径
  - 判定改为"引用计数稳定 **且** `.bbl` 存在 **且** 日志无 `No file *.bbl` / `Citation undefined` **且** `.bbl` 不比 `.bib` 旧 → 归零"；找不到任何 `.bib` 时直接归零并告警（bibtex 无法产出 `.bbl`，继续重跑只是空转）
  - 删除 `self.out` 相关的死代码（该属性只在 `__init__` 赋值 `""`，此后从未更新，`re.search(..., self.out)` 恒为 False），改用真实 `.log` 内容
- **🔴 收敛判据过于脆弱，任何一个维度卡住就跑到上限**：`_is_log_stalled()` 的"全维度归零 + 相邻两轮日志签名相同"条件在实践中几乎不可能满足（lineno 的 `\def\@LN@column{N}` 会让 `.aux` 每轮都变）。改为**状态指纹不动点检测** `_convergence_stop_reason()`：
  - 新增 `CompilationDetector.state_fingerprint()`：把 `.aux/.out/.toc` 的归一化内容、各索引系统输入、日志警告签名、`.bbl` 大小合成一个 sha256 指纹
  - 指纹**等于上一轮** → `fixed_point`；指纹**等于更早轮次** → `cycle`（两态震荡）；没有任何变更类维度非零 → `log_stalled`（日志仍有警告）或 `stable`
  - `log` 维度被明确排除在"可推进维度"之外（`ACTIONABLE_DIMS`），它只是警告信号，继续编译无法消除
  - 结果：指纹是"整体是否原地踏步"的最终裁判，某个维度因宏包 churn 长期非零也不会再拖满 10 轮
- **🔴 循环内从不重跑 bibtex/makeindex，`bib`/`idx` 维度必然长期非零**：原实现只在循环**外**跑一次 `compile_bib` / `compile_index`，之后每轮 `run_full_detection` 又报告"需要文献/索引处理"，而循环体丢弃了返回的 `bib_engine` / `index_run_cmds`。修复：循环内就地补跑，并用 `aux_signature()` / `index_signature()` 去重，保证"同一输入状态只调用一次外部工具"
- **🔴 中断的编译留下截断辅助文件，之后每次编译都在同一处失败**：Ctrl+C 或关闭终端时 LaTeX 正在写 `.aux`，磁盘上留下半截文件（例如 16384 字节、末尾停在 `\@writefile{toc}{\contentsline`），下一次编译直接报 `! File ended while scanning use of \@writefile.` + `==> Fatal error occurred`，且此后每次重现——因为坏文件还在。新增 `aux_repair.py`：编译前检查 `.aux/.toc/.lof/.lot/.out/.bbl/.idx/.ind/.nlo/.nls/.glo/.gls/.nav/.snm`，按"花括号是否配平"+"文件大小是否正好是 4 KiB 整数倍却无结尾换行"识别截断文件，删除后由本轮编译重建
- **🟡 `-ls` 在根 `.pytexmkrc` 缺失时是空操作**：`write_subprojects_to_rc()` 遇到不存在的文件直接返回 False，`_list_subprojects()` 只打印"请先运行 pytexmk -i"，于是 `-ls` 扫描出了清单却什么都没保存，紧接着的 `-s <名字>` 必然失败。修复：`-ls` 先用模板自动创建根配置再写入 `[subprojects]`
- **🟡 `-s` 子项目解析脆弱**：`build_subprojects()` 只读持久化的 `[subprojects]`，别名表为空就抛 `ProjectNotFoundError`（"扫描得到却编译不了"）；深层子项目的别名是完整相对路径（如 `Section/en02`），用户写 `en02` 匹配不上；条目直接指向 `.tex` 时把文件路径交给 `os.chdir()` 会抛 `NotADirectoryError`。修复：新增 `discover_subprojects()` 兜底扫描、`_match()` 四级匹配（精确别名 → 大小写不敏感 → 相对路径后缀 → 叶子目录名，并兼容反斜杠）、`ProjectContext.work_file` 记录 `.tex` 条目并把 `work_root` 落到其父目录
- **🟡 `abbreviations_num` 固定 13 元组**：编译次数超过 13 会抛 `IndexError`（v1.2.6 已从 6 扩到 13，只是把边界推远）。改为 `_ordinal()` 按需生成，上限调整不再有越界风险

### ✨ 新增

- **`residual_warnings()` 收尾提示**：编译结束后明确告诉用户"哪些警告是再编译也消不掉的"（未定义的交叉引用键名、`.bib` 缺少条目、重复标签），避免用户误以为是编译流程的问题
- **`aux_repair` 独立 i18n domain**（`.po` / `.pot` / `.mo`）

### ⚙️ 调整

- `MAX_EXTRA_COMPILATIONS` 从 `10` 降到 `8`：正常情况下指纹不动点检测在 2~4 轮收敛，上限只用于防御"每轮都产生新指纹"的病态项目，把最坏情况限制在 9 次以内
- `print_compile_report()` 的 `stalled` 参数保留为兼容层（等价 `stop_reason="log_stalled"`），新增 `stop_reason` / `residual_notes` 参数，停止原因文案集中在 `STOP_REASON_MESSAGES` 常量表里

### 🧪 质量验证

- `pytest -q`：**68 passed**（新增 `tests/test_compile_convergence.py` 31 例 + `tests/test_subproject_resolution.py` 9 例）
- 真实论文项目（30 页，`paper-01-dr-ym`）**冷启动全量构建**：清空 `Auxiliary/` + `Build/` 后 `pytexmk -l` → **4 次** LuaLaTeX 收敛（bib 维度第 3 轮归零），bibtex 跑 2 次（第 1、2 轮，`.aux` 变化后需要重跑）、makeindex 跑 1 次，随后去重生效
- 同一项目**热态重建**：**2 次** LuaLaTeX 收敛，第 2 轮命中 `fixed_point`
- **截断辅助文件自愈**：把 `main.aux` 截断到 16384 字节后直接 `pytexmk -l` → 自动删除并重建，3 次编译收敛，输出 PDF 与修复前**字节完全一致**（11530517 B，30 页）
- `-s Review -l`：子项目正常编译（1 次 LuaLaTeX，无额外空转）
- `python -m compileall src/pytexmk`：通过；所有新增 msgid 已同步到 `.po` / `.pot` / `.mo`，`LANGUAGE=en` 下译文正确加载

### ⚡ 收敛判定 v2：省掉确认轮 + 跨进程基线复用

> 承接上文：修复后冷启动仍需 4 次编译（实测第 4 轮），热态 1~2 次。多出的那一轮是**纯粹的观察轮**——辅助文件其实早已稳定，但因为"上一轮快照只活在内存里"，进程每次都必须再编一次才能确认。本节把这一轮彻底消掉。

#### 1. 单文件多命名空间状态（依赖 PyTeXLogs 0.4.0）

- **不新增任何辅助文件**：`.pytexmk_refcache.json` 本来由依赖库 `pytexlogs` 写入（存引用缓存），现升级为**多工具共享状态文件**（schema v3）：

  ```jsonc
  {
    "schema_version": 3,
    "pytexlogs": { "refs": { "keys": [...], "key_counts": {...} } },
    "pytexmk":   { "build": { "fingerprint": "...", "artifacts": {...}, "sources": {...}, "converged": true, "stop_reason": "stable", "signals": {...} } },
    "jobs":      { "main": { "updated_at": "..." } }
  }
  ```

- 读写统一交给 `pytexlogs.ProjectStateStore`：**命名空间隔离**（各写各的键，不会互相覆盖）+ **原子写**（临时文件 + `os.replace`）+ **轻量文件锁**（超时降级，不阻塞编译）
- 新增 `src/pytexmk/build_state.py`：`BuildState` 负责产物摘要、源快照、收敛标记的业务读写；**PyTeXMK 不自己碰 JSON**

#### 2. 判定矩阵：信号分类 + 省掉确认轮

核心变化是把日志信号分成两类（`CompilationDetector.classify_signals()`）：

| 类别 | 内容 | 含义 | 决策作用 |
|------|------|------|---------|
| `permanent` | 未定义引用、`Citation undefined`、重复标签 | 只有改源码才能消除 | **不得**作为"再编一轮"的理由 |
| `transient` | `Label(s) may have changed`、`Rerun to get cross-references right`、lastpage/rerunfilecheck rerun | 会随轮次消失 | **必须**再编一轮让 LaTeX 自行确认 |

只有 `transient` 需继续编译，`permanent` 不能触发额外编译——这样“至少编一轮确认”就不再需要：

| 优先级 | 情形 | 判定 | 停止原因 |
|--------|------|------|---------|
| 1 | 本轮指纹等于上一轮 / 更早轮次 | **停** | `fixed_point` / `cycle` |
| 2 | `bib/idx/toc/aux/out` 全为 0 | **停** | `stable` |
| 3 | 仍有维度非零，但日志**只剩 permanent** 信号、无 transient | **停** | `log_stalled`（新增路径） |
| 4 | 仍有 transient 信号 / 维度非零且无信号信息 | **继续** | — |

- 第 3 条只保留为兜底：第 2 条已覆盖绝大多数情况，这里只防止“被永久信号拖着的伪需求”空转到上限
- 若 `RERUN_LOG_PATTERNS` 顺序被调整，`_PERMANENT_PATTERN_TOKENS` 会由正则文本自动重算，不会错位

#### 3. 源文件未改动则整次跳过编译

- 新增 `-fr / --force-rebuild` 参数；不指定时，满足以下全部条件则**完全跳过编译**：
  1. 上次判定为收敛（`converged: true`）
  2. 所有 `.tex` 源文件的 `(size, mtime_ns)` 与快照一致（用纳秒，避免“同秒内修改”漏判）
  3. 产物摘要与基线一致，且输出 PDF 确实存在
- 源快照**不递归别人的子项目**：`Cover/`、`Review/` 这类自带 `.pytexmkrc` 的目录有自己的 PDF，改动它们不该触发主项目重编译；同时排除隐藏目录与 `Build/`、`Auxiliary/` 等产物目录
- `-dr/--draft` 与 `-fr` 永不跳过
- **只有收敛的构建才写 `converged`**：停在 `limit`（安全上限用尽）不写，避免把未收敛的 PDF 当成成品

#### 4. 清理与状态一致性

- `-c / -C`：调用 `BuildState.discard()`，**只删 `pytexmk.build`**，保留 `pytexlogs.refs`（引用缓存不属于 PyTeXMK）
- `-ca / -Ca` 及状态文件为空骨架时自动删除文件
- 所有状态读写异常一律降级（最多多编一轮），**绝不阻断编译**

#### 5. 其他修正

- 首轮若所有变更维度已归零，直接判 `stable`，不再多编一轮（对应此前"行为退化：首轮必编 2 次"）
- `-s NAME` 支持按目录名 / 相对路径末段匹配（`-s en02` 可命中 `Section/en02`）；`ProjectContext` 新增 `work_file`，条目直接指向 `.tex` 时会正确设置主文件
- `-ls` 在根 `.pytexmkrc` 缺失时自动创建（此前只打印警告、扫描结果被丢弃，导致随后 `-s` 无处可查）

#### 性能实测（`paper-01-dr-ym`，30 页）

| 场景 | 改造前 | 改造后 |
|------|--------|--------|
| 清除辅助文件后全量重建 | 4 次（约 16 s） | 4 次 |
| 无改动重复运行 | 2 次（约 8 s） | **0 次（0.3 s，直接跳过）** |
| 修改某个章节后 | 2 次 | 1 次 |

#### 测试

- `pytest -q`：**108 passed**（新增 `tests/test_build_state.py` 24 例 + `tests/test_signal_classification.py` 12 例，`test_compile_convergence.py` 扩展判定矩阵用例）
- 真实项目端到端：`-fr` 刷新快照 → 无改动 0.3 s 跳过 → 改章节立即重编 → `-c` 只清 `pytexmk.build`（`pytexlogs.refs` 的 39 条引用缓存保留）→ 清理后首次编译自动重建 4 次 → 再跑即跳过
- `ruff check src/pytexmk tests`：通过

---

## v1.2.6 - 2026-09-25

### 🐛 Bug 修复

- **🔴 魔法注释正则误匹配 TeX 转义百分号 `\%`**：`tex_project.py` 中魔法注释正则 `rf"%(?:\s*)!TEX ..."` 开头的 `%` 不检查前导反斜杠，导致行内 TeX 代码 `\texttt{\% !TEX program = XeLaTeX}` 中的 `\%` 被误识别为魔法注释的起始标记，值末尾多带 `}`。修复：正则开头加 `(?<!\\)` 否定后行断言，确保 `%` 前不是反斜杠（TeX 转义百分号）。真实注释行（行首 `%`）行为不变
- **🔴 bib2gls（glossaries-extra 后端 + biber）模式下错误触发 makeindex**：`bib_judgment()` 正确检测到 bib2gls 模式并设置 `self.bib2gls_mode = True`，但 `_INDEX_REGISTRY` 驱动的 glossaries 规则不知道该标记，仍按普通 glossaries 返回 makeindex 命令。bib2gls 的 glossary 条目由 biber 统一处理（写 `.gls` / `.glstex`），完全不生成 `.glo` / `.ist` / `.xdy`，makeindex 调用必然因输入文件缺失而失败。修复：在 `_INDEX_REGISTRY` 两处遍历循环（`_index_aux_content_get` 快照采集 + `index_judgment` 命令生成）里，若 `bib2gls_mode` 且 `rule["name"] == "glossaries"` 则 `continue` 跳过

### 🧪 质量验证

- `ruff check src/pytexmk/tex_project.py src/pytexmk/detection.py`：**All checks passed!**
- 正则对比测试：旧版 `\texttt{\% !TEX program = XeLaTeX}` → 误匹配 `XeLaTeX}`；新版 → None ✅
- bib2gls 端到端（`pytexmk -x glossaries-extra-bib2gls-test`）：3 XeLaTeX + DVIPDFMX 收敛，**零 makeindex/xindy 调用** ✅
- 普通 glossaries 回归（`pytexmk -x glossaries-test`）：`glossaries main 编译 makeindex -s ...` 正常调度 ✅
- 综合项目回归（`pytexmk -x main`）：运行 LaTeX 程序数目 = 5，与修复前一致 ✅

---

## v1.2.5 - 2026-09-25

### 🏗 架构变更

- **CLI 工作流拆分（方案 C）**：`cli/cli_workflow.py` 从 437 行单函数瘦身至 30 行薄入口，具体实现下沉到 4 个叶子模块 + 1 个共享状态容器：
  - `cli_state.py`（叶子模块，不 import 任何其他 cli_*）：`WorkflowState` dataclass 承载 20+ 运行时变量 + `PREVIEW_AFTER_COMPILE / SUFFIXES_OUT / SUFFIXES_AUX / MAGIC_COMMENT_KEYS` 四组常量
  - `cli_early.py`：`handle(args, cp, logger)` 处理 `-r / -i / -iu / -ls` 早退出子命令
  - `cli_context.py`：`build → resolve_target → apply_magic_comments` 三步完成 上下文解析 + 三层配置合并 + 魔法注释覆盖 + 文件清单派生
  - `cli_compile.py`：`handle_clean_any / run / finalize` 覆盖 `-ca/-Ca / -c/-C / -pr / 完整编译 / PDF 预览 / time_print / UpdateChecker`
  - `cli_latexdiff.py`：`run` 覆盖 LaTeXDiff 全流程（校验 → 辅助文件检查 → flatten → 风格交互 → 差异编译 → finally 归还辅助文件）
  - 依赖严格单向：`cli_workflow → {cli_early, cli_context, cli_compile, cli_latexdiff} → cli_state`，无循环依赖
  - 全流程共享状态由隐式全局变量 → 显式 `WorkflowState` dataclass，消除 20 个散落变量的层层覆盖
  - 13 处函数内 import 全部上移顶部，依赖关系静态可见
  - 所有新模块沿用 `set_language("cli_workflow")` 域，**翻译文件 `cli_workflow.mo` 无需修改**
  - 对外接口 `run_workflow(args)` 签名不变，`__main__.py` / 打包配置 / CI 无感

- **索引系统重构**：`detection._index_aux_content_get` 与 `index_judgment` 两套 50 行分支逻辑统一改为 `_INDEX_REGISTRY` 注册表驱动，glossaries/nomencl/makeidx 三种索引的触发条件、解析规则、文件后缀、命令模板集中管理，新增第四种索引系统（如 acronym）只需在注册表追加一条
- **`standardize_name()` 三处重复定义合并**：`compile_engine.py / compile_report.py / cli_workflow.py` 各自拷贝的 7 行函数 → 统一 `tex_project.standardize_name`，原位置改为 import 复用
- **compile.py 四段相同错误处理提取**：`compile_tex / compile_bib / compile_index / compile_xdv` 四个方法的 `except SubprocessFailedError` 块一字不差 → 提取为类方法 `_on_subprocess_failure`

### 🐛 Bug 修复

- **🔴 glossaries 快照读错文件**：`detection._index_aux_content_get` glossaries 分支快照 `_read_file_content(Path(f"{ext_o}"))` 但 key 用 `{ext_i}`，导致快照存了输出文件 `.gls` 内容却标为输入文件 `.glo`，检测阶段永远在拿不同文件比较 → 每轮编译都误判需要重跑索引。修正为 `_read_file_content(Path(f"{ext_i}"))`（与 nomencl/makeidx 分支保持一致，都以输入文件 ext_i 为快照/比较对象）
- **🔴 配置项 `pdf_preview_status` 完全失效**：三层证据
  1. `config.py` 默认值为 `False`（布尔），但 L205 被 `args.pdf_preview`（`-pv` 未传时 argparse const 为 `None`）无条件覆盖
  2. L429 又拿布尔值去和字符串哨兵 `"preview after compile"` 比较 → 永远不相等
  3. 出厂 `default_user_config.toml` 注释写着"编译结束后是否打开 PDF"，却因上述三层矛盾静默不生效。修复：统一为 `state.preview_after_compile: bool`，配置合并（L132-137）与 `-pv` 合并（L165-182）都以布尔语义赋值，消除字符串哨兵 + 无条件覆盖
- **🔴 `[index]` 段三参数静默谎言**：`index_style_file / input_suffix / output_suffix` 在原 `cli_workflow.py:177-186` 中被读取后只打日志、下文零引用，而实际索引后缀由 `detection._INDEX_REGISTRY` 硬编码统一管理；glossaries 输入后缀又本就由 `.aux` 动态解析多个值，单一后缀覆盖语义不成立。已从 `cli_context._apply_config_file` 删除该段读取，留注释说明原因；配置文件中的 `[index]` 段暂时保留兼容但不参与运行时
- **恒真条件**：`cli_workflow.py:232` `elif not args.readme:`（此时已在 L83-98 走 `finally: exit_pytexmk()` 退出）→ `else:`

### 🛠️ 完善

- **13 处函数内冗余 `set_language("detection")` 清理**：`detection.py` 模块级已调一次，函数体内的重复调用完全多余（运行时模块级 state 已就绪），已删除
- **移除 `from __future__ import annotations`**：`context.py / subproject_scanner.py` 中该 import 在 Python 3.14 下（PEP 563 延迟注解默认启用）完全多余，已删除
- **`_count_citations` 三重嵌套简化**：先用 `.search()` 再 `.finditer()` 导致 search 结果被忽略 → 直接用 tuple + 单层 `for pattern in _CITE_PATTERNS` 迭代，一次遍历完成三模式匹配
- **未使用的 `get_gettext()` 删除**：`language.py:74-75` 此函数仅做 `return set_language(lang_file)`，搜索全 src 目录无任何调用方
- **`print_message` dict 查表替代 if/elif**：`ui_messages.py` 三种 state 对应的 `in_dec_chars / out_dec_chars / *_style` 硬编码 if/elif → 用 `_STATE_STYLES` 集中管理的 dict 查表
- **`pyproject.toml` per-file-ignores 清理**：6 条指向不存在文件（`scripts/*`、`tests/test.py`、`tests/test_tr21_manager_compare.py`、`tests/test_tr22_register_compat.py`、`scripts/check_log_decouple.py`）的忽略规则已清理
- **`_index_changed_judgment` `.get()` 兜底**：原裸 `dict[key]` 查找有隐性 KeyError 风险（快照用 `all()`、检测用 `any()` 的触发条件不一致时），改为 `.get(key, "")`

### 📝 文档更新

- `docs/architecture.md` 同步至 v1.2.5：模块规模 23 → 28、Layer 1 CLI 子包列表 4 → 9、职责矩阵重写（含 `cli_state/cli_early/cli_context/cli_compile/cli_latexdiff` 新行）、烟检命令更新、子包拆分阈值背景补充说明"CLI 域扩展后三阈值条件仍成立"

### 🧪 质量验证

- `ruff check src/pytexmk/`：**All checks passed**（0 错误；修复前 1 条 SIM102 同步消除）
- `pytest -q`：**14 passed**（无新增失败）
- 6 个新模块静态导入烟检：**ALL IMPORT OK**
- 真实端到端 XeLaTeX 编译（XeLaTeX×3 + bibtex + nomencl + dvipdfmx + 日志解析 + 统计表 + UpdateChecker）：**Exit=0，全绿**
- 7 组 CLI 路径逐一冒烟：`-i` 初始化、`-ls` 子项目清单、`-d / -dc` LaTeXDiff 参数校验、`-c / -C / -ca` 清理路径、`-pv FILE` 单次预览：全部符合预期

---

## v1.2.4 - 2026-09-18

### 🎉 新增

- 📚 **多子项目编译**：新增 `-s/--subproject`、`-ls/--list-subprojects`、`-i/--init`、`-iu/--init-user`、`-f/--force` 子命令，支持在一个项目根目录下管理并逐一编译多个相互独立的子项目
  - `-s/--subproject <名称>`：从根 `.pytexmkrc` 的 `[subprojects]` 段选中一个子项目并进入其 root 编译/清理；进程内部切换工作根，**不改变用户终端 cwd**，可与位置参数 `document` 共存（如 `pytexmk -s 子项目 main`）；alias 未命中时报错并提示先运行 `-ls`，以「项目不存在」退出码退出
  - `-ls/--list-subprojects`：按根配置 `[project_scan]` 规则扫描并表格展示子项目清单；若根 `.pytexmkrc` 存在，会将 `[subprojects]` 段**整体替换**为扫描结果（结果幂等，含用户手写内容一并覆盖），`[project_scan]` 段**不被改动**；若 rc 不存在则提示先运行 `-i`、不写盘
  - `-i/--init`：生成根项目 `.pytexmkrc`；`-iu/--init-user`：生成用户级 `~/.pytexmkrc`
  - `-f/--force`：仅配合 `-i/-iu` 覆盖已存在文件；目标已存在且未加 `-f` 时提示且不写入

### ⚠️ 破坏性变更（BREAKING）

- **移除 `project_config_auto_init` 配置键**：正常运行**不再自动生成配置文件、不再有 `input()` 交互**
- 配置为纯读取合并，优先级：内置默认 ← 用户级 rc ← 项目级 rc；缺失配置用内置默认静默运行，键不匹配仅警告、不写盘
- 用户级 `~/.pytexmkrc` 不再自动生成，改用 `-iu` 手动生成

### ⚡ 性能优化

- **子项目发现器重写**：`discover_subprojects` 改用 `Path.walk(top_down=True)` 单遍遍历 + `dirnames[:]` 原地剪枝（排除/超深/动态黑名单/命中目录零下钻），免重复 glob/readdir，`-ls` 明显更快；全程 pathlib
- **主文件判定提速**：改为共享 `has_magic`（一次字节读前 16KB，检查 `\documentclass`/`\begin{document}`，避免 utf-8 全量解码与逐行迭代），发现器与编译期 `find_tex_commands` 共用

### 🎉 新增

- 🪟 **新增 winget 发布渠道**：Windows 10 1809+ / Windows 11 用户可通过 `winget install --id YanMing-lxb.PyTeXMK -e` 一键安装 PyTeXMK，无需 Python 环境；清单由官方 wingetcreate 直接生成（仅 en-US 单语言），InstallerType=zip + NestedInstallerType=portable，安装后 `pytexmk` 命令自动加入 PATH
- 🔄 **Release 工作流新增 publish-to-winget job**：打 tag 发布（非 dry_run）时在 job 内**直接内联官方 wingetcreate**（curl 下载 + `wingetcreate update --submit`）生成清单并提交 PR 到 `microsoft/winget-pkgs`；不再依赖本地发布脚本。winget 发布失败会让 job 红标，确保发布问题可立即暴露（首次提交需人工审核合并）
- 🔒 **Token 安全**：仅从环境变量 `WINGET_CREATE_GITHUB_TOKEN` 读取 PAT（CI 由 `secrets.WINGET_GITHUB_TOKEN` 注入），wingetcreate 同从该环境变量读取，token **不进入命令行参数/argv**，也不会落日志
- 📚 **新增 docs/winget_publish.md 开发者文档**：涵盖 PAT 申请步骤、首次提交人工审核说明、清单验证失败排查思路，便于长期维护

### 🛠️ 完善

- 🐛 **修复 GBK 编码辅助文件导致的编译检测崩溃**：中文字典类文档（CTeX/cct 的 GBK 方案）生成的 `.aux`/`.toc`/`.out`/`.bcf` 等辅助文件为本地编码而非 UTF-8，`detection.py` 中硬编码 `encoding="utf-8"` 逐字节解码会抛出 `UnicodeDecodeError`，使 `run_full_detection` 报错并返回 `None`，进一步在 `compile_engine` 解包时崩溃。新增容错读取函数 `_read_file_content`（优先 UTF-8 严格解码，失败退回系统本地编码 cp936，最后以 `errors="replace"` 兜底），并将全部辅助文件快照读取统一改走该函数，保证「快照—重读」解码一致、永不因编码异常中断检测

---

## v1.2.2 - 2026-08-04

### 🐛 Bug 修复

- **修复 `uv build` / `uv build --wheel` 构建时 setuptools `Package 'pytexmk.data' is absent from the packages configuration` 警告**：为 `src/pytexmk/data/`、`src/pytexmk/locale/`、`src/pytexmk/locale/templates/` 补充 `__init__.py`，将隐式命名空间包转为显式包，setuptools `find_packages()` 可正确发现并纳入 wheel/sdist

### 🧪 质量验证

- 📦 `uv build` 全量构建验证：源码分发包 (tar.gz) + wheel 均成功生成，setuptools 包发现零警告（`pytexmk.data` / `pytexmk.locale.templates` 已通过 `__init__.py` 显式注册）

---

## v1.2.1 - 2026-08-03

### 🏗 架构变更

- **🔪 彻底移除 Cython 加密打包链路：永久切换源码模式 onedir（单一打包入口）**
  - 删除 [tools/pydmk.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/tools/pydmk.py) 整体文件（move_src_to_srcpyd / encrypt_py_to_pyd / _check_compiler_available / clean_cython_artifacts / pydmk CLI 19 个子函数全部物理删除，不复用、不兼容）
  - [tools/config.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/tools/config.py#L1-L72) 删除 `SRCPYD_DIR` / `SRCPYD_ENTRY_POINT` 常量与 `__all__` 对应项（srcpyd 目录不再是合法打包入口）
  - [tools/pack.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/tools/pack.py#L1-L244) 删除 `--source/-s` 参数、`use_cython` 分支、`from pydmk import pydmk` import、整个 🔐 Cython 加密模式区块与 vcvars64 pwsh 分支；`clean_build()` 同步删除清理 `srcpyd/`；入口永久固定 `SRC_ENTRY_POINT`，Banner 改为 `📦 打包模式 (onedir)`
- **🧰 构建配置全链路去 Cython 依赖**
  - [Makefile](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/Makefile#L1-L148) 删除 `pydmk` target 整段（6 行）+ help 表中 `pydmk    Cython compile all .py to .pyd/.so` 行 + build/help/clean 注释中所有「Cython 加密」字样，统一改「源码模式 onedir」
  - [pyproject.toml](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/pyproject.toml#L49-L64) `[project.optional-dependencies] dev` 与 `[dependency-groups] dev` 两处删除 `"cython>=3.2.9"`（不再需要 MSVC/gcc/clang 编译器链参与打包）
  - [.github/workflows/Release.yml](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/.github/workflows/Release.yml#L18-L110) 删除 Ubuntu apt `build-essential`、macOS `Ensure clang toolchain`、Windows `Setup MSVC v143 x64 (ilammy/msvc-dev-cmd@v1)` 三步；Show versions 去掉 `--- Cython ---` 段和 `cythonize --version`；三平台 Pack 统一合并为 `Pack binary (onedir, source mode)`（不分叉 shell/pwsh）
  - [.github/workflows/CI.yml](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/.github/workflows/CI.yml#L45-L46) Pack step 改名：`Pack binary (onedir, Cython)` → `Pack binary (onedir, source mode)`
  - [.gitignore](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/.gitignore#L149-L151) 删除 `# Cython debug symbols` / `cython_debug/` 两行（历史配置不再保留）

### 🎉 新增 / 质量改进

- **📦 打包链路「单一源码模式」化：构建环境跨三平台零编译器依赖**
  - Release / CI 两个 workflow 的构建矩阵从「每平台先装编译工具链 → Cython 加密 → PyInstaller」简化为「uv sync → PyInstaller onedir」，平均 runner 准备阶段耗时下降 30~60 秒
  - [tools/pack.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/tools/pack.py#L1-L244) 的 `verify_pack` 断言仍保留三层强校验：二进制文件存在 + `exitcode == 0` + stdout 包含 `${__version__}` 版本字符串；只要任意一层不满足 → 立即 sys.exit(1) 中断，避免打包假阳性
- **🧹 全仓（排除文档）Cython / 加密关键字零残留（发布前 grep 硬断言）**
  - 过滤集合：`**/*.py / *.toml / Makefile / *.yml / *.yaml / .gitignore / tools/*`
  - 关键字正则 `cython|Cython|pydmk|SRCPYD|srcpyd|加密` → 命中 = 0 处

### 🐛 Bug 修复（打包链路）

- **修复「本地 Cython 缺 MSVC 仍被判定为打包成功」的假阳性**：删除了整条会被吞错的 🔐 Cython 加密分支，现在打包路径只有一条，verify_pack 三层强校验确保 exit 非零即失败
- **修复「GitHub Actions runner 2 核机器 cythonize -j 8 OOM → Error: The operation was canceled」**：因 Cython 并行加密整体删除，OOM/临时目录过长/Windows 未初始化 vcvars 三类 Cython 特有构建错误全部消失
- **修复 `ImportError: attempted relative import with no known parent package`（历史遗留 srcpyd/__main__.py 相对导入 Bug）**：入口薄转发已在 v1.2.0 迁移到 `src/pytexmk/__main__.py`（绝对导入），本次 v1.2.1 永久删除 srcpyd 入口避免回退

### 🧪 质量验证（发布前硬验证）

- 🔎 单元测试：`pytest tests -q` → **19 passed**（0 failures / 0 skips，较 v1.2.0 的 9 passed 新增 10 条 i18n/locale 专项用例）
- 📝 Lint：`ruff check --select=F401,F841 src/ tools/ tests/` → 0 问题
- 📦 源码模式 onedir 打包：`uv run python tools/pack.py pack` → 结束横幅 `🎉 所有操作成功完成！`，耗时 ≤ 30s
- 🧩 二进制启动：`dist/pytexmk/pytexmk(.exe) --version` → stdout 包含 `PyTeXMK: version 1.2.1` 且 exitcode = 0
- 🧭 架构断言（全仓 *.py/*.toml/Makefile/*.yml/*.yaml/.gitignore）：`rg -i 'cython|pydmk|srcpyd|加密'` → 0 命中（文档区不在校验域内，允许历史版本 CHANGELOG 描述留存）
- 🔗 Locale 证据：仍沿用 v1.2.0 的 pybabel extract/init/update/compile 官方工作流；`locale/zh/LC_MESSAGES/` 存在 `compile_engine.mo` 等各独立域文件

---

## v1.2.0 - 2026-08-02

### 🏗 架构变更

- **🔪 检测与编译拆 2 独立文件：新建 `detection.py`，`compile.py` 仅保留 subprocess 级编译执行；彻底消除薄转发（NFR-1 硬约束）**
  - 新建 [src/pytexmk/detection.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/src/pytexmk/detection.py)，承载 `class CompilationDetector`：6 大 judgment 系列、prepare 系列、`run_full_detection`、`_normalize_aux_like`、`_count_citations` + 8 个正则常量（共 13 个检测方法整体从 `compile.py` 剪切迁移）
  - [compile.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/src/pytexmk/compile.py) 仅保留编译执行逻辑，`CompileLaTeX.__init__` 中组合 `self.detector = CompilationDetector(...)`；禁止任何 `def prepare_LaTeX_output_files(self,*a,**kw): return self.detector.prepare_LaTeX_output_files(*a,**kw)` 形式的薄转发（薄转发 grep=0，零违反）
  - [compile_engine.py](file:///d:/Document%20YM/Desktop%20Document/Tools_Development/PyTeXMK/src/pytexmk/compile_engine.py) 6/6 检测调用点全部改写为 `compile_model.detector.*`（无 detector 的中间裸调用=0）
- **🧱 `run.py` → `compile_engine.py`：单一职责明确，**不保留任何兼容层**（FR-9 硬约束）
  - 兼容 wrapper `from .compile_engine import RUN as RUN` + `DeprecationWarning` 整体删除，不再维护旧 `pytexmk.run` 入口
  - 所有 `from pytexmk.run import RUN` / `try:.*import.*except ImportError` 回退模式全部物理删除，唯一合法入口为 `from pytexmk.compile_engine import RUN, LaTeXDiffRUN`
- **📂 文件操作类语义重命名：`MoveRemoveOperation` → `FileMoveRemoveManager`**，`move_specific_files` 新增返回实际移动文件数（预处理差异化日志的必要信息源）

### 🎉 新增

- **✅ 检测报告 6 条 [OK] 稳定文案**从固定「状态稳定」改为 **6 维度各自独立、用户可看懂的动态描述**（FR-5.2 动态化需求）：
  - 文献检测 (bib) → 参考文献引用计数无变化，参考文献解析稳定
  - 索引检测 (idx) → 索引词汇表内容未变动，索引生成稳定
  - 目录变化 (toc) → 目录条目未发生变更，目录生成稳定
  - 交叉引用 (aux) → 交叉引用锚点未发生变更，引用解析稳定
  - 书签文件 (out) → PDF 书签条目未发生变更，书签生成稳定
  - 日志信号 (log) → 未检测到需要重编译的 LaTeX 警告信号，本次迭代稳定
- **🎨 Rich 美化报告：禁用 Table 网格，5 种颜色 + 粗体分层语义**
  - 标题：洋红「【检测报告」」+ 黄色「(第 X 轮)」
  - 维度名称青粗、`[OK]` 绿粗 + `[!!]` 黄粗 + 结论分支黄/绿粗 + 安全上限红粗
  - 全程 0 import `rich.table`，视觉采用条目列表（无网格线）
- **🪧 预处理 Banner 回归复古三行统一风格**
  - 统一走 `ui_messages.print_message`（与「1 次 LuaLaTeX 编译」「完成所有编译」等其他 Banner 同源）
  - 结构 `=*78 / X32|开始预处理|X32 / =*78`，中间文字 `[bold]` 粗体；左右各 32 个 `X`，半角空格 + 半角 `|`，**无全角括号**
  - 物理删除「结束预处理」Banner（grep=0）
- **🌐 国际化（i18n）全链路升级：5 模块 domain 对齐 + 100% `_()` 包装 + `xgettext` 自动抽取 .pot（Q1/Q2 硬约束）**
  - 模块名与 `set_language("<module>")` 一一对应：compile_engine / detection / compile_report / cli_workflow / file_ops（5 模块）
  - 翻译字符串 100% `_()` 包裹：ORDER 6×3=18 条（名称+stable+unstable）、检测报告标题、结论 2 句、累计次数、安全上限、预处理 Banner 中间 4 汉字、差异化 4 句文案全部 `_("…") %(占位符)s` 形式（禁用 f-string 内直接中文插值）
  - .pot 抽取严格使用 `xgettext --language=Python --keyword=_`（系统 gettext 工具链，非 pybabel）；每个 .pot 首 10 行含 `# SOME DESCRIPTIVE TITLE.` 模板头 + 典型 msgid 上方带 `#: src/...:LINE` 自动定位行（xgettext 特征）
  - Q2：**不生成任何 .mo**（避免 .mo 与最新 .pot 不同步）
- **🧹 冗余代码清理（FR-10）**：静态扫描 + 肉眼扫描双轮 5 核心模块
  - ruff `F401（未用 import）+ F841（未用本地变量）= 0` 问题（共清理 4 处：compile_engine `Path`/`console` 两 F401 + 1 处 F841 + detection `FileMoveRemoveManager` F401）
  - 死注释 `# old:/# TODO.*remove/# 兼容保留/# 薄转发/# 旧实现` = 0
  - `compile.py` 独立 `open(aux/out/toc/idx/...)` = 0（组合设计，compile 仅负责 subprocess，文件读取全部收敛于 `CompilationDetector` 属性缓存，避免二次 I/O）

### 🐛 语义 / Bug 修复

- **📏 结论行 actual_next 语义严格对齐：2→1→无需，永不兜底为 1**（FR-1 硬约束）
  - 物理删除 `actual_next = next_extra_compilations if next_extra_compilations >= 1 else 1` 兜底语句；6 维全 0（all_zero）时直接走「无需额外执行 X 编译。」+「本次累计编译总次数：N 次」分支，**绝不打印「需额外进行 0 次」字样**
  - `next_extra_compilations` = `max(6 维)` 原样透传（不做 +/- 1 调整），Cover-letter 实测：首轮检测 bib=1→需 1 次；再编译后全 0→无需+累计 2 次，与用户样例严格等价
- **🎯 结论行编译名动态替换**：不再硬编码 PdfLaTeX，`standardize_name()` 内部映射大小写不敏感的 `xelatex→XeLaTeX / pdflatex→PdfLaTeX / lualatex→LuaLaTeX`，结论/累计/安全上限全部按实际编译程序展示
- **🎫 初始化文案去重（AC-4 硬约束）**
  - `compile_engine.RUN()` 内首次识别 aux_exist 的 6 行打印**整块物理删除**；仅 `cli_workflow.py:367` 保留 1 处「未检测到已有辅助文件，进行初始化」（全局 .py 命中=1，无重复）
- **🔧 附带修复 Banner 行缺 f-prefix 隐性 Bug**：cli_workflow.py 预处理 Banner 第二行 `{'X' * 32}` 若缺 f-prefix 会被当作字面量输出；现已补齐，32 个 X 展开正确

### 🧪 质量验证（发布前硬验证）

- 🔎 单元测试：`pytest tests -q` → **9 passed**（0 failures / 0 skips）
- 📝 Lint：`ruff check --select=F401,F841 src/pytexmk/compile_engine.py compile.py detection.py compile_report.py cli/cli_workflow.py` → **All checks passed!（0 问题）**
- 🛠 Cover-letter LuaLaTeX 端到端：
  - 第 1 次干净编译：先后【检测报告 (第 1 轮)】→【检测报告 (第 2 轮)】2 条，末尾「无需额外执行 LuaLaTeX 编译。」+「本次累计编译总次数：2 次」（2 次收敛）
  - 第 2 次不清理：首次编译直接收敛（stdout 不含「需额外进行 N 次」字样），累计 1 次
- 🧩 架构断言：`rg 'return self.detector.' compile.py` = 0（薄转发=0）；`rg 'try:.*import|except.*ImportError:' src/pytexmk/` = 0（零 fallback 兼容）；`rg 'DeprecationWarning' src/ tests/` = 0
- 🧾 LOC 膨胀率闸：5 模块合计 1275 行 vs 基线 1263，**膨胀率 100.95% ≤ 105% 上限** ✅
- 🌐 i18n 证据：`locale/en/` 5 个 `.pot`（`cli_workflow / compile_engine / compile_report / detection / file_ops`）全部 xgettext 头通过；典型 `msgid "文献检测"` 上方有 `#: src/pytexmk/compile_report.py:32` 定位行（非手写）

---

## v1.1.4 - 2026-08-01

### 🏗 架构变更

- **📦 按「凝聚度硬阈值」拆分出 `src/pytexmk/cli/` 子包（唯一达标的功能域）**
  - 基于 23 模块静态拓扑调查：6 候选功能域中 **仅 cli 域** 满足「同域模块 ≥4 且 内部 import ≥3 且 耦合系数（外部/(内部+外部)）≥0.7」的子包拆分硬阈值，其余 5 域（core_run/domain_ops/infra/i18n/api）凝聚度不足，保持扁平避免过度工程
  - 迁移 4 个业务模块：`__main__.py / cli_args.py / cli_workflow.py / check_version.py` → `src/pytexmk/cli/`，并在子包根放置 `cli/__init__.py`（空文件，setuptools 子包发现锚点）
  - 新增根包 `src/pytexmk/__main__.py` 3 行薄转发（`from .cli.__main__ import main`），保持 `python -m pytexmk` 与 entry point `pytexmk = pytexmk:main` 对外行为 100% 等价
  - i18n 域不变：cli 子包内 4 模块的 `set_language()` domain 字符串维持迁移前的 `__main__ / check_version`，翻译文件仍锚定在 `pytexmk/locale/**` 原相对路径

- **🔗 打破静态 2 节点 SCC 环「`run.py ↔ cli_workflow.py`」→ import 图正式 DAG 化**
  - 删除 `run.py:323` 一行薄 re-export：`from .cli.cli_workflow import run_workflow  # noqa: F401`（仅为 1 条反向导出引入的双向边，无任何实际功能）
  - 结果：基于全仓 49 模块静态 import 行做 Tarjan SCC，**SCC 大小 ≥ 2 的分量数 = 0**，拓扑排序首次直接成功；5 条跨 5 域长 import 链 circular 烟检全部 exit=0

- **📖 新增 `docs/architecture.md`（285 行，架构制度化）**
  - 章节 1「分层依赖图」：ASCII 绘制 6 层向下依赖架构（Layer 0 API → Layer 1 CLI / Layer 2 Core-Run / Layer 3 Domain-Ops / Layer 4 Infra / Layer 5 I18N-UI），明确禁止任何向上引
  - 章节 2「23 模块职责矩阵」：逐行列 No./文件名/行数/对外符号/一句话职责，cli 子包 4 个带 `[cli 子包]` 标签
  - 章节 3「新功能放哪的决策树」：Q1~Q4 判定 + **规则 5 硬阈值重申**（≥4 模块 AND ≥3 内引 AND ≥0.7 耦合系数三者缺一不可，禁止为拆而拆）
  - 章节 4「import 纪律（3 条）」：(a) 禁跨层上引（给出允许矩阵）；(b) 相对 import 点数规则表（cli 内部 `.X` / cli 回根包 `..X` / 根包进 cli `.cli.X`）；(c) 子包对外 API 必经子包 `__init__.py` 显式 re-export
  - 效果：未来任何新增模块/子包拆分决策都有单一事实源，架构熵增速率可量化约束

- **🧰 打包兼容修复：src-layout 下 setuptools 子包发现显式声明**
  - `pyproject.toml` 新增 `[tool.setuptools.packages.find]`：`where = ["src"]` / `include = ["pytexmk*"]` / `namespaces = false`
  - 修复前问题：默认 setuptools 对 `src/pytexmk/` src-layout 的子包目录识别不足，构建的 wheel 内完全缺失 `pytexmk/cli/__init__.py` 及 4 个业务模块
  - 修复后验证：`uv run python -m build --wheel` 生成的 `pytexmk-1.1.4-py3-none-any.whl`，展开后包含 cli 子包 5 文件 + 11 个 locale `.mo` 文件（含 `__main__.mo / additional.mo / auxiliary_fun.mo / info_print.mo / run.mo` 等）

### 🧪 测试骨架升级（为 2 次收敛验证提供可持续锚点）

- **Cover-letter 用例 TeX 结构增强（可稳定触发 2 次 LuaLaTeX 收敛）**
  - 原 TeX 过于简单导致 aux/out/log 三维首轮即稳定，达不到 2 次收敛锚点；现插入 `\section{Experience/Education/Skills/References}` 4 节，并在 `\label{sec:experience}` 定义前 8 行就出现 `\ref{sec:experience}` 前向引用，穿插 `\pageref{LastPage}×N` + `\cite{ref1,ref2,ref3}` + `\pageref{sec:refs}`
  - 结果：`aux_changed / out_changed / log_has_warn / bib` 四维在第 1 轮检测报告中均为「⚠ 需额外编译」，第 2 轮全部转为「✓ 稳定」，最终统一报告结论稳定落在「无需额外编译，共完成 2 次 LuaLaTeX 编译」

### 🧪 质量验证（发布前硬验证）

- 🔎 单元测试：`pytest tests -q` → **9 passed**（0 failures / 0 skips，与上一版本锚点全同）
- 📝 Lint：`ruff check src/pytexmk tests` → **All checks passed!**（0 errors / 0 warnings）
- 🛠 Cover-letter LuaLaTeX 端到端：2 次收敛 / 完成横幅下方无三行冗余 / Build/Cover_Letter.pdf 生成
- 📄 极简 LuaLaTeX 端到端（`\documentclass{article} hello`）：1 次编译 + 检测报告含「无需额外编译」+ 完成横幅下方无三行冗余
- 🌐 Locale AC-6：`LANGUAGE=en uv run pytexmk --help` 中 `-l/--lualatex` help 文本命中英文关键词 ≥2 次（pytexmk/locale/en/LC_MESSAGES/__main__.mo 加载成功，无 fallback 中文）
- ⚡ Import 冷启动耗时：卸载所有 `pytexmk.*` sys.modules 后重测 `cold import = 0.62 ms`（代理判据 ≤ 100 ms，远未触发 NFR-2 20% 阈值）
- 📦 Build Wheel：1 个 whl 生成；内部 `pytexmk/cli/__init__.py` 存在；`pytexmk/locale/en/LC_MESSAGES/__main__.mo` 存在
- 🔗 DAG 结构断言：Tarjan SCC ≥2 分量 = 0；5 条跨 5 域长 import circular 烟检全部 pass

## v1.1.3 - 2026-08-01

### 🎉 新增

- **📋 每次编译后的结构化检测报告（统一报告区块 + 分隔线美化）**
  - 新增 `info_print.print_compile_separator()`：在「✓ 运行 XX 成功」行与检测提示之间打印 78 宽 cyan bold 分隔线，用于视觉区分
  - 新增 `info_print.print_compile_report(current_times, compiled_program, total_compilations, next_extra_compilations, dims, bib_status, index_status, reached_limit, max_extra_compilations)`：将 6 维检测状态、参考文献状态、目录索引状态、本轮结论整合为一个报告区块，按固定顺序输出
  - 6 维检测维度：`参考文献检测 (bib)` / `索引检测 (index)` / `目录变化 (toc)` / `交叉引用 (aux)` / `书签文件 (out)` / `日志 Rerun 信号 (log)`，稳定显示 `✓ 稳定`，触发显示 `⚠ <原因>`
  - 结论文案三分支：`需额外进行 N 次 XX 编译`（还需要时）/ `无需额外编译，共完成 N 次 XX 编译`（已收敛时）/ `已达 N 次额外编译安全上限，停止调度`（达到 while 安全上限时）
  - `RUN()` 首次编译后与 while 循环每一轮编译后**都调用同一个 helper**（DRY），不再在两处复制粘贴大段打印代码

### 🚀 改进

- **输出去重：删除「完成所有编译」横幅后重复的三行汇总**
  - `RUN()` 末尾删除 `文档整体: XX 编译 N 次` / `参考文献: ...` / `目录索引: ...` 三行，因为这些内容已在最后一轮检测报告的参考文献/索引状态与结论行中呈现
  - `LaTeXDiffRUN()` 末尾删除 `文档整体: XX 编译 2 次` 一行（与成功横幅之后的结论/横幅内容去重）
- **while 循环内保存最新参考文献/索引状态字符串**
  - 原循环内 `bib_judgment()` 与 `index_judgment()` 返回的 `print_bib` / `print_index` 被 `_unused_print_*` 丢弃，导致若循环内状态变化无法反映到后续报告
  - 改为接收 `print_bib_latest` / `print_index_latest`，非空时回写到外层同名变量，保证第 2/3/N 轮统一报告的状态字符串与第 1 轮一致（不是 `-` 占位符）

### 🐛 修复

- **修复 `abbreviations_num` 长度不足（6 项）引发的 IndexError**：当达到 `max_extra_compilations=10` 时，`current_times-1` 可达 10（第 11 次编译），超出原 `("1st".."6th")` 的长度。现已扩展至 `13 项（1st..13th）`
- **修复极简文档（无引用/无索引/无 toc）aux/out 被误判为「有变更」引发的无限循环与多余编译**：
  - 新增 `CompileLaTeX._normalize_aux_like()` 静态方法，归一化比较前的 aux/out 内容：过滤 `\relax`、整行/行内 `%` 注释、空行、`\bookmarksetup{}`、`\@outlinefile{}`、`\gdef\xdef \@abspage@last{}`、`\global\@namedef{ver@*}{}` 等内核初始化写入，仅保留结构性行（`\newlabel/\citation/\bibcite/\@writefile/\abx@aux@…` 等）用于比较
  - `aux_changed_judgment()` 与 `out_changed_judgment()` 统一改为 `_normalize_aux_like(current) != _normalize_aux_like(old)` 比较，避免「初始化占位 → 初始化占位内容」被误判为真正变更
- **修复 thebibliography 场景参考文献维度恒=1 引发的多余编译**：
  - `bib_judgment()` 原 `\bibcite` 分支硬编码 `Latex_compilation_times = 1`，不比较新旧引用计数，导致 Cover-letter 这类使用 `thebibliography` 的项目 bib 维度永远触发额外编译，最终依赖 reached_limit 或其他维度归零才能退出
  - 改为与 bibtex/biber 分支等价：调用 `_generate_citation_counter()` 获取最新引用计数，与旧 `cite_counter` 比较，相等时 `Latex_compilation_times = 0`，描述字符串保持 `thebibliography 环境实现排版` 不变
- **修复 `_count_citations()` 未统计 `\bibcite{key}{*}` 导致 thebibliography 新旧字典都是空的问题**：
  - 新增 `THEBIB_CITE_PATTERN = re.compile(r"\\bibcite\{(.*?)\}")`
  - `_count_citations()` 在 BIBER / BIBTEX 两种模式之后，新增 THEBIB 分支，将 `\bibcite{…}` 统计进同一个 counter 字典，保证旧新字典比较有实际内容
- **修复 run.py 模块顶部 info_print 导入顺序（ruff I001）**：按字母重排为 `print_compile_report, print_compile_separator, print_message, time_count`

### 🧪 质量验证（发布前硬验证）

- 🔎 单元测试：`pytest tests -q` → **9 passed**（0 failures / 0 skips）
- 📝 Lint：`ruff check src tests --line-length 120 --config pyproject.toml` → **All checks passed!**（0 errors / 0 warnings）
- 🛠 Cover-letter 端到端（LuaLaTeX）：清空 `Auxiliary/` / `Build/` 后运行 `pytexmk -l Cover_Letter`
  - `lualatex` 实际执行 **2 次**，最后一轮统一报告结论为「无需额外编译，共完成 2 次 LuaLaTeX 编译」
  - 每次 `✓ 运行 LuaLaTeX 成功` 之后立即出现 78 宽 cyan 分隔线，报告区块包含 6 维检测 + 参考文献/索引状态 + 结论，结构完整
  - 「完成所有编译」 success 横幅之后**不再出现** `文档整体:` / `参考文献:` / `目录索引:` 三行
  - 第 1 轮与第 2 轮报告的参考文献状态、目录索引状态字符串完全一致（非 `-` 占位符）
- 📄 极简 LuaLaTeX 文档端到端（`\documentclass{article}\begin{document}Hello.\end{document}`）：
  - 仅 1 次统一报告，结论为「无需额外编译，共完成 1 次 LuaLaTeX 编译」，退出码为 0
  - 成功横幅后无三行重复汇总
- 🛡 安全上限场景（Mock 构造 max_extra_compilations=1，aux 恒变）：
  - 报告结论出现「已达 1 次额外编译安全上限，停止调度。共完成 2 次 LuaLaTeX 编译」，while 循环正常退出（无死循环），RUN() 返回 dict 正常

## v1.1.2 - 2026-08-01

### 🐛 修复

- **修复多次编译漏检测：Cover-letter 等 lastpage/tikz/hyperref 项目只编译 1 次的问题**
  - 新增 `aux_changed_judgment()` 与 `out_changed_judgment()`：基于 CWD → `auxdir` 两级回退读取 `.aux` / `.out` 文件快照，比较编译前后内容差异决定是否需要额外编译
  - 新增 `log_has_rerun_warnings()`：集中定义 6 类 Rerun 信号正则（`undefined references`、`Label(s) may have changed`、`lastpage Rerun`、`rerunfilecheck Rerun`、`Citation undefined`、`multiply-defined labels`），任一命中即触发额外编译
  - `RUN()` 聚合逻辑由 `max(bib, index, toc)` 扩展为 6 维 `max(bib, index, toc, aux_changed, out_changed, log_has_warn)`，新维度权重与原有三维度平等并入
  - 原固定 `for` 循环改造为 `while` 收敛循环，并加入 `max_extra_compilations=10` 安全上限防止死循环；每轮编译前更新基线、每轮后重算全部 6 维度直至稳定
  - 修复 while 循环内丢弃变量误使用裸 `_` 导致的 `UnboundLocalError: cannot access local variable '_' ...`（与模块级翻译函数 `_ = set_language("run")` 作用域冲突），统一改用 `_unused_*` 前缀

### 🎉 新增

- **触发额外编译的原因打印（可观测性增强）**
  - 首次编译后与 while 每轮结束后，对 `aux_changed` / `out_changed` / `log_has_warn` 三分量分别打印 `[yellow]Rich markup[/]` 提示：
    - 「检测到 aux 文件变化，需要额外编译。」
    - 「检测到 out 文件变化，需要额外编译。」
    - 「检测到 Rerun 警告（lastpage/undefined references 等），需要额外编译。」
  - 仅当对应分量为 1 时输出，不干扰原有成功/失败汇总结构

### 🧪 质量验证（发布前硬验证）

- 🔎 单元测试：`pytest tests -q` → **9 passed**（0 failures / 0 skips，含 TR-1.1 / TR-1.2 / TR-1.3 / TR-2.3 / TR-2.4 / Checkpoint 9 边界全量覆盖）
- 📝 Lint：`ruff check src tests --line-length 120 --config pyproject.toml` → **All checks passed!**（0 errors / 0 warnings）
- 🛠 Cover-letter 端到端：清空 `Auxiliary/` / `Build/` 后运行 `pytexmk -l Cover_Letter`
  - `lualatex` 实际执行 **2 次**，最终打印「文档整体: LuaLaTeX 编译 2 次」
  - 最终 `Auxiliary/Cover_Letter.log` 中 6 类 Rerun/undefined/multiply-defined 信号匹配数 **全部为 0**（收敛稳定）
  - 输出含触发原因提示：aux 文件变化 + Rerun 警告检测

## v1.1.1 - 2026-07-31

### 🚀 架构变更

- **pytexlogs 正式「独立库化」：彻底移除中间层与内嵌子包**
  - 删除 `src/pytexmk/_pytexlogs_compat.py` 适配层（原实现「remote 独立库优先 / bundled 内嵌子包 fallback」双轨逻辑），现改为单轨直连 PyPI 包
  - 删除整个内嵌子包 `src/pytexmk/pytexlogs/`（18 个文件：所有 parser / manager / summary / registry / _facade 等），PyTeXMK 不再捆绑一份 pytexlogs 源码
  - 顶层调用改写：`src/pytexmk/__main__.py` / `src/pytexmk/additional.py` 统一改为 `import pytexlogs` + `pytexlogs.run_log_pipeline(...)`，版本号与翻译函数仍按原参数注入
  - 全量脚本/测试改写：`scripts/check_log_decouple.py`（30+ 处 bundled 路径 import）+ `tests/test_log_parsers.py` / `test_summary.py` / `test_tr21_manager_compare.py` / `test_tr22_register_compat.py` 全部切换为顶级 `from pytexlogs import ...` / `from pytexlogs.<submod> import ...`

### 🧩 依赖管理

- **pytexlogs 从「内嵌可选」变为「必选直接依赖」**
  - `pyproject.toml` 的 `[project].dependencies` 新增 `pytexlogs>=0.1.0`（对应 PyPI 已发布的同名首版包，零运行时依赖）
  - 安装 PyTeXMK 时会从 PyPI 拉取独立 `pytexlogs`，不再需要从本仓库内嵌子包加载
- **保持零运行时副作用**：pytexlogs 包本身（0.1.0）无任何第三方运行时依赖，不会因引入该包增加 PyTeXMK 的闭包数量

### 🔗 运行时一致性（日志桥接保留）

- **无中间层后仍保证独立库日志与主程序一致**
  - 在 `src/pytexmk/logger_config.py` 中新增公开函数 `attach_pytexlogs_handlers_to_pytexmk_logger()`
  - 逻辑：以 `logging.getLogger("pytexmk")` 为参考，把 `pytexlogs` 顶级 logger 的 level / propagate / handlers 完全对齐，并基于 `type(h).__name__ + baseFilename` 键实现幂等挂载，重复调用不会重复添加 handler
  - 挂载时机统一收敛到 `setup_logger(verbose)` 末尾调用（等价于旧 compat 层 import-time 自动桥接的 UX）

### 🧪 质量验证（发布前硬验证）

- 🔎 架构断言：`importlib.util.find_spec('pytexmk.pytexlogs') is None` + `find_spec('pytexmk._pytexlogs_compat') is None` → **均为 None，彻底移除成功**
- 📦 独立库来源断言：`pytexlogs.__file__` 指向 `.venv\Lib\site-packages\pytexlogs\__init__.py`（**site-packages 唯一路径，无 bundled 泄漏**）
- 🧹 Lint：`ruff check src scripts tests` → **All checks passed!**（0 errors / 0 warnings）
- ✅ 单元测试：`pytest tests -v` → **9 passed**（含 PythonTeX/Minted/Asymptote 三解析器 + summary 5 项 + TR-2.2 register/lookup 兼容）
- 🛞 构建产物：`uv build` 成功生成 `pytexmk-1.1.1-py3-none-any.whl`（~93 KB）+ `pytexmk-1.1.1.tar.gz`（~91 KB）

## v1.1.0 - 2026-07-30

### 🎉 新增

- **独立日志解析子包 `pytexlogs`（G6 可提取独立第三方库架构）**：
  - 新增 `src/pytexmk/pytexlogs/` 独立子包（原 `log_parsers/` 统一更名），可整体复制为顶级包 `pytexlogs/`，在不含 `pytexmk` 环境下独立导入与运行（NFR-3 命名空间 B 全 4 PASS 验证通过）
  - 对外纯数据常量：`LATEX_LOG_HINTS` / `BIBTEX_ERROR_HINTS` / `BIBER_WARNING_HINTS`（含 9/4/3 条常见错误修复建议映射）
  - 对外纯函数工具：`format_editor_jumps(entries) -> list[str]` / `log_editor_jumps(entries, logger=None)` / `show_log_entries(entries, use_logger, show_info)` 替代旧类方法
  - 对外解析入口：`run_log_pipeline(tex_engine, tex_output, bibtex_output, biber_output, other_engine_outputs, quiet=True, ref_tracker_translate_fn=None, pytexmk_version=None)` 关键字-only 版本号/翻译函数纯参数注入
  - 对外解析器：`LatexLogParser.parse_lines(lines: list[str], root_file=None)` + `quiet:bool` 兼容参数

### 🚀 改进

- **旧 API 全部升级到新 API（零兼容层）**：彻底删除 `src/pytexmk/log_parser.py` 旧 `LogType`/`LogEntry` 别名/`LatexLogParser`/`BibTeXLogParser` 薄转发，仓库内 0 残留
- **反向依赖清零（跨层解耦 FR-1）**：`pytexlogs/` 子包内部**禁止** `from ..xxx` 跳出子包与 `from pytexmk.xxx` 非子包导入；i18n 翻译函数（`language._`）与版本号（`version.__version__`）均由上层 `additional.py / __main__.py` 通过参数注入，独立库默认回退英文/`unknown`
- **重命名 `log_parsers` → `pytexlogs`（与 `pytexmk` 家族命名对齐）**：
  - 顶层调用：`__main__.py / additional.py` → `from pytexmk.pytexlogs`
  - 脚本：`scripts/check_log_decouple.py` 8 类路径/import/`parts[0]=='pytexlogs'` 架构断言 全部对齐
  - 测试：`tests/test_log_parsers.py / test_summary.py / test_tr21_manager_compare.py / test_tr22_register_compat.py` 10 文件全量子模块 import 对齐
  - logger 名：`pytexmk.log_parsers` → `pytexmk.pytexlogs`
- **架构约束加强**：Check31 跨层断言由「正则全部在 pytexlogs/ 内」，顶层非 pytexlogs 子目录 0 处 `re.compile` 日志解析正则

### 🧪 测试（发布前硬验证）

- V1 命名空间 A：`from pytexmk.pytexlogs import {LatexLogParser,...,run_log_pipeline,RefChangeTracker}` 全部公共符号导入链完整
- V2 解耦脚本：`scripts/check_log_decouple.py` **31/31 checks passed**
- V3 pytest：`tests/test_log_parsers.py + test_summary.py + test_tr22_register_compat.py` **9 passed**
- 🥇 G6 命名空间 B：临时目录复制 `src/pytexmk/pytexlogs/ → 顶级包 pytexlogs/`（sys.path 仅临时目录、无 pytexmk），4 PASS → **`G6_PASS_NAMESPACE_B: pytexlogs standalone OK`** exit_code=0

## v1.0.5 - 2025-07-25

### 🎉 新增

- **三平台 CI/CD 构建**：新增 GitHub Actions 工作流，支持 Linux / Windows / macOS 三平台自动构建可执行程序
  - CI 工作流：每次推送自动测试三平台构建并上传 artifact
  - Release 工作流：推送 tag 时自动发布三平台安装包到 GitHub Release 和 PyPI
- **Cython 跨平台加密**：打包工具支持在 Linux（.so）和 macOS（.so）上进行 Cython 编译，不再仅限 Windows（.pyd）
- **跨平台打包工具**：`tools/pack.py` 支持源码模式和 Cython 加密模式，默认 Cython onedir 模式
- **图标生成工具**：`tools/generate_icon.py` 自动从 logo 生成 Windows ICO（多尺寸）、macOS ICNS、Linux PNG 图标
- **统一构建命令**：Makefile 新增 `build` 目标（默认 Cython 加密）

### 🚀 改进

- **Python 版本升级**：最低支持版本提升至 Python 3.14，充分利用新版本特性
- **TOML 库迁移**：从已停止维护的第三方 `toml` 库迁移至标准库 `tomllib`（读取）+ `tomli-w`（写入），减少第三方依赖
- **类型注解现代化**：全面采用 PEP 585（内置泛型 `dict/list`）与 PEP 604（`X | Y` 联合类型）类型注解风格，移除 `typing.Optional/Dict/List/Union` 旧式注解
- **代码清理**：移除 Python 2 时代遗留的兼容代码（`# -*- coding: utf-8 -*-` 声明、`class Foo(object):` 继承、`sys.version_info` 分支判断）
- **CLI 体验优化**：启用 argparse `suggest_on_error` 特性，参数值拼错时给出智能建议
- **第三方库升级**：rich 15.0.0、pypdf 6.14.2、packaging 26.2、platformdirs 4.11.0、rich_argparse 1.8.0 等全部升级至最新稳定版
- **依赖管理**：全面迁移到 [uv](https://github.com/astral-sh/uv) 进行 Python 包管理
- **打包默认 onedir 模式**：移除 onefile 选项，统一使用 onedir 目录模式，提升稳定性和加载速度
- **macOS 大小写兼容修复**：PyInstaller 打包时 --add-data 目标路径统一小写，避免 macOS 大小写敏感路径问题
- **Lint 修复**：修复现代化过程中引入的 lint 问题（类型注解精度、导入排序等）

### 🐛 修复

- 修正 `tools/utils.py` 中错误的类型注解 `func: any` 为 `Callable[..., Any]`
- 修正 4 处 `str = None` 不精确的类型注解为 `str | None = None`
- 修复 `tools/pack.py` 中 pack 模式代码不可达的 bug
- 修复 `--add-data` 路径分隔符硬编码 `;` 导致的跨平台问题，改用 `os.pathsep`
- 修复 `tools/pydmk.py` 中编码硬编码 `gbk` 的问题，改用 `locale.getpreferredencoding()`

### 📝 文档

- 全面美化 README（中英文），新增项目 Logo、功能特性章节、快速开始、开发构建指南
- 更新构建说明为 uv 方式

### 其他

- 移除未使用的 `toml` 依赖，新增 `tomli-w` 作为 TOML 写入依赖
- 新增 `pillow` 开发依赖用于图标生成
- 14 个文件通过 `ruff format` 统一代码格式
- GitHub Actions workflow 文件重命名为更规范的 `CI.yml` 和 `Release.yml`

## v1.0.4.251001 - 2025-10-01

### 🐛 修复

- 修改转义错误

## v1.0.3.251001 - 2025-10-01

### 🐛 修复

- 依赖更正

## v1.0.2.250515 - 2025-05-15

### 🚀 改进

- 日志分析器中的优化路径处理
- 优化了日志分析器中的路径处理，使其更通用
- 编译失败后，启用日志解析器

### 🐛 修复

- 修复 LaTeX 编译器运行错误不及时终止程序的问题

## v1.0.1.250506 - 2025-05-06

### 🚀 改进

- 日志分析器拆分 warning 和 info 信息

## v1.0.0.250506 - 2025-05-06

### 🎉 新增

- 新增日志分析器，编译结束后会解析日志内容，并显示在终端中

## v0.9.6.250430 - 2025-04-30

### 🐛 修复

- 国际化

## v0.9.5.250430 - 2025-04-30

### 🎉 新增

- 新增程序运行动画

## v0.9.4.250424 - 2025-04-24

### 🚀 改进

- 优化版本更新检查代码，使其更通用

## v0.9.4.250314 - 2025-03-14

### 🎉 新增

- 🛠 新增配置文件错误检查功能，如果配置文件存在错误，则可以根据提示进行修复
- 📂 新增 auxiliary_fun.py，调整部分函数到辅助方法中

### 🚀 改进

- ⚙ make: 优化代码，提高自动化程度
- 📋 改正配置文件的名称分类，现在分为用户配置和项目配置两种（user config and project config）

### 🐛 修复

- 🔧 更新后由于项目配置文件错误而导致的报错，现在已修复

## v0.9.3.250308 - 2025-03-08

### 🎉 新增

- LaTeXDiff 新增风格选择，支持在参考文献和符号索引中显示修改痕迹，编译过程中会提醒输入选项 1 或者 2
  - 1 - 显示参考文献/符号说明的修改
  - 2 - 不显示参考文献/符号说明的修改

### 🚀 改进

- 调整 LaTeXDiff 相关的代码结构，提高可读性
- 优化文件夹创建命令，优化部分代码逻辑
- 解决模块路径解析的问题：采用绝对路径
- 重新分类库的导入，mfo, mro, pfo, cp 这些对象只在 main() 里初始化，避免不必要的资源占用
- PDF 修复采用 pikepdf 库来处理，避免打包体积过大
- 解决 -r 参数运行多余程序的问题，解决打包程序路径问题
- 完善 pdf_repair 方法，更换使用 pypdf 库

### 🐛 修复

- 完善 `-d` 命令报错机制

## v0.9.2.241006 - 2024-10-06

### 🚀 改进

- 去掉冗余代码，调整显示
- 完善 README，新增基础使用
- 调整提示信息内容，避免误解

### 🐛 修复

- 修复 log 文件中存在 "No file {self.project_name}.bbl" 时，编译次数判断错误的问题 [#2](https://github.com/YanMing-lxb/PyTeXMK/issues/2)

### 贡献

感谢 @nathanhsuuu 的反馈并提供错误复现最小案例

## v0.9.1.240921 - 2024-09-21

### 🚀 改进

- 添加 pytexmk 运行报错信息的显示

### 🐛 修复

- 调整编译过程显示内容
- 解决 ubuntu 下 makindex 命令寻找不到的问题
- 修复 BUG 解决 linux 下 latex 运行 batch 模式失效的问题

## v0.9.0.240916 - 2024-09-16

### 🐛 修复

- 调整 LaTeX 命令改为小写，避免 linux 不报错

## v0.8.13.240912 - 2024-09-12

### 🎉 新增功能

- 增加 `-dr` 选项，启用草稿模式编译

## v0.8.12.240902 - 2024-09-02

### 🐛 修复

- 修复检查更新部分的 INFO 内容显示不正确的问题
- 修复在 `thebibliography` 环境下参考文献编译次数过多的问题

## v0.8.11.240901 - 2024-09-01

### 🐛 修复

- 修复了在 `thebibliography` 环境下参考文献无法正确编译的问题
- 修复 `-vb` 参数下部分显示结果不对的问题

### 📝 其他

- 新增 `CHANGELOG.md` 文件，用于记录版本更新日志
- 新增 `Actions` 工作流，用于自动化在 PYPI 和 GitHub 发布
- 新增英文 `README.md` 文件，用于介绍 PyTeXMK
