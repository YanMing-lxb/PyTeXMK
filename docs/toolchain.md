# 工具链地图

本文件记录 PyTeXMK 当前生效的工具链分工、入口命令与易错项，供 AI 与贡献者判断
“该用哪个工具”。配置事实以 `pyproject.toml`、`justfile`、`.github/workflows/` 为准；
本文件只做索引与约束说明，不复制长配置。

## 总览

| 环节 | 工具 | 配置 / 入口 | 常用命令 |
| --- | --- | --- | --- |
| 依赖与环境 | **uv**（唯一） | `pyproject.toml`、`uv.lock`、`.venv` | `uv sync --all-extras --dev`、`uv run …` |
| Python 版本 | ≥ 3.15（开发 venv 3.15.2） | `requires-python = ">=3.15"` | 见下“环境事实” |
| 代码检查 | ruff | `[tool.ruff]`（target py315，行宽 120） | `uv run ruff check src tools tests` |
| 测试 | pytest ≥ 9.2 | `[tool.pytest.ini_options]`，`tests/` | `uv run pytest -q tests` |
| 国际化 | Babel / pybabel | `tools/i18n/babel.py`、`babel.cfg` | `just pot/add-lang/update/mo` |
| 二进制打包 | PyInstaller onedir | `tools/build/pack_binary.py` | `just build` |
| 分发包 | uv build（setuptools 后端） | `pyproject.toml` build-system | `uv build` |
| 平台 zip / 水位门禁 | `tools/build/pack_zip.py`、`tools/build/check_glibc.py` | 打包后处理 | 见打包一节 |
| 发布 / CI 辅助 | `tools/release/`（`upload.py`、`download.py`、`promote.py`、`rollback.py`、`ci_dryrun.py`、`github_release.py`、`changelog_notes.py`、`assets.py`、`check_actions.py`）、`tools/quality/check_workflows.py` | 标准库脚本（不联网可离线演练） | 见发布一节 |

## tools 目录分组

| 分组 | 目录 | 脚本职责 |
| --- | --- | --- |
| 共享（非 CLI 入口） | `tools/shared/` | `config.py`（路径/版本常量）、`utils.py`（跨脚本复用辅助） |
| 构建产物 | `tools/build/` | `pack_binary.py`（onedir 打包/清理）、`pack_zip.py`（平台 zip）、`check_glibc.py`（glibc 门禁）、`generate_icon.py`（图标生成）、`bench_startup.py`（启动耗时基准）、`bench_batch.py`（`-ap` 批量耗时/worker 决策基准） |
| 国际化 | `tools/i18n/` | `babel.py`（pybabel 四命令封装） |
| 发布与 CI 辅助 | `tools/release/` | `github_release.py`（git/gh 公共封装）、`upload.py`（打 tag 推送并等草稿）、`download.py`（下载候选并校验清单）、`promote.py`（复核并触发晋升）、`rollback.py`（撤销未公开内容）、`changelog_notes.py`（由 CHANGELOG 生成 Release notes）、`assets.py`（`record`/`verify`/`verify-manifest` 清单校验）、`ci_dryrun.py`（触发 dry_run）、`check_actions.py`（action 版本检查） |
| 工作流离线校验 | `tools/quality/` | `check_workflows.py`（workflow 语法与两段式发布不变量；本机有 actionlint 时自动调用） |

命名规则：入口脚本 `动词_名词.py`；检查/门禁脚本 `check_<对象>.py`；`shared/` 内模块不做
CLI 入口。各脚本先把 tools 根目录加入 `sys.path`，再 `from shared.config import …` /
`from shared.utils import …` 引用共享模块。

## 依赖与环境（uv）

- **开发环境与依赖一律用 uv 管理**：锁文件是 `uv.lock`，虚拟环境是 `.venv`；不要用
  pip、conda、poetry 建环境或往环境里装依赖。
- 首次拉取后：`uv sync --all-extras --dev`；日常跑命令走 `uv run …`。
- 包源一律使用官方 PyPI（`https://pypi.org/simple/`，见 `[[tool.uv.index]]`），
  不再使用第三方镜像，避免镜像同步延迟或不可达导致 `uv sync --locked` 失败。
- **dev 依赖必须写两处且逐条一致**（`tests/unit/test_packaging.py` 会校验）：
  - `[project.optional-dependencies].dev`：给 `pip install pytexmk[dev]` 的下游；
  - `[dependency-groups].dev`：给 `uv sync`（PEP 735，不进 wheel METADATA）。
- 新增或调整运行时依赖可用 `uv add "包名>=版本"`，它会更新依赖声明和锁文件。
  手改 `pyproject.toml` 时，先同步两处 dev 声明（如有改动），再运行
  `uv lock` 和 `uv lock --check`，将 `pyproject.toml` 与 `uv.lock` 一起提交。
  `uv lock` 会尽量沿用已有的锁定版本。主动升级单个已锁定包时用
  `uv lock --upgrade-package 包名`。
- CI 在启动跨平台构建和 TeX 测试前检查锁文件，后续任务使用 `uv sync --locked`。
  若报锁文件过期，在本地重新生成并提交，合并冲突解决后也要重新运行 `uv lock --check`。
- 环境事实：编译/测试必须用 `.venv`（Python 3.15.2）；系统 Python 3.13 无法解析
  PEP 758 逗号 `except A, B:`，不要拿系统解释器跑测试或编译。

### PyTeXLogs 配置契约

PyTeXMK 会读取项目根或父目录的 `pytexlogs.toml` / `pyproject.toml` 里的
`[tool.pytexlogs]`。配置到 `run_pipeline` 入参的归一全部由库
`Config.pipeline_kwargs()` 完成（`ignore` → `ignore_specs`，`lang` →
`language`，`width` → `summary_width`，`max_entries` →
`summary_max_entries`）；本层不自维护字段白名单或映射表。

库 `Config.unsupported_fields()` 标记的字段（`severity`、`fail_on`、`baseline`、
`max_warnings`、`max_rule`、`max_non_error`）属于独立 CLI 的门禁策略，PyTeXMK
不消费；配置里出现非空值时 warning 一次，避免误以为已生效。MK 显式语言优先于
配置 `lang`。构建失败摘要最多显示 5 条错误（`MAX_FAILURE_ERRORS`），不跟随
`max_entries`。配置非法（`ConfigError`）降级为默认行为并提示，不阻断编译。

## 代码检查（ruff）

- 配置在 `[tool.ruff]`：`target-version = "py315"`，`line-length = 120`；
  规则集 `E4/E7/E9/F/W/I/UP/B`，忽略 `E501`（行宽交给 formatter）。
- 检查命令：`uv run ruff check src tools tests`。
- 格式化：`uv run ruff format src tools tests`（本项目不强制在每次改动后跑，
  但不要引入与 formatter 冲突的手写格式）。

## 测试（pytest）

- 配置在 `[tool.pytest.ini_options]`：`testpaths = ["tests"]`，`pythonpath = ["src"]`，
  标记 `unit / cli / integration / regression`。
- 全量：`uv run pytest -q tests`；单个用例：`uv run pytest -q tests/unit/test_x.py -k 关键词`。
- 提交前闸门：`just verify`（ruff + compileall + 全量 pytest + 残留扫描 + `check_doc_counts.py`）。
- 自家代码的 `DeprecationWarning` 与 `SyntaxWarning` 按配置视为失败，不要在测试里
  用 `-W ignore` 绕过。

## 国际化（Babel，不是 gettext 工具链）

- 抽取 / 初始化 / 合并 / 编译全部走 **Babel 的 `pybabel`**，封装在 `tools/i18n/babel.py`，
  配置 `babel.cfg`；依赖 `babel>=2.18.0`。
- 工作流：`just pot`（extract）→ `just add-lang`（init，新增语言）→
  `just update`（合并新 msgid）→ `just mo`（compile 成 `.mo`）。
- **只有运行时加载 `.mo` 才用 Python 标准库 `gettext`**（`language.py`）；
  不要把整套 i18n 工具链笼统称作 gettext。
- 不要手改 `.mo`（二进制产物）；改完 `.po` 必须跑 `just mo` 重新编译。

## 打包

- **二进制（onedir）**：`tools/build/pack_binary.py` 调 PyInstaller，产物 `dist/pytexmk/`；
  入口 `just build`（先 `just mo` 保证打进的是最新译文）。
- **分发包（sdist + wheel）**：`uv build`，产物 `dist/`；不要用 `setup.py bdist_wheel`
  或手动 setuptools 命令。
- **平台 zip**：`tools/build/pack_zip.py` 把 onedir 压成
  `pytexmk-<ver>-<platform>-<arch>.zip`；Linux 产物另由
  `tools/build/check_glibc.py` 断言 glibc 水位 ≤ 2.28。
- **图标**：`tools/build/generate_icon.py`（Pillow，dev 依赖），`just icon`。
- **瘦身口径**：分组 `--exclude-module` 清单（dev/构建期包、rich 可选惰性依赖、未使用
  标准库扩展）、必留大块与回退规则见 [打包瘦身经验](打包瘦身经验.md)；每加一组排除必须重打
  并过静态检查 / 测试 / 二进制冒烟门禁。

## 发布与 CI 辅助

采用**两段式发布**：推送版本标签只构建并创建 GitHub **草稿** Release；只有手动晋升
（`just promote` → `Release.yml` 的 `workflow_dispatch`，`dry_run=false`）才会公开 Release、
提交 WinGet PR 并发布 PyPI。`publish-to-pypi` 仍只在 `Release.yml` 中通过 PyPI 可信发布
（`id-token: write` + `environment: pypi`）上传。所有发布脚本只用标准库，经
`uv run --no-project` 调用，可在离线单测中演练。

发布五步（`just dryrun/upload/download/promote` 会打印同一份引导；中途放弃用 `just rollback`）：

1. `git push origin main`：工作区干净，本地 HEAD 与 `origin/main` 一致。
2. `just dryrun`（可选）：触发 `Release.yml` 的 `dry_run`，只构建、不建草稿、不发布。
3. `just upload`：前置检查（main、HEAD==origin/main、远端无同名 tag、CHANGELOG 无 `## 未发布`
   且有当前版本章节、工作区干净）→ 交互确认 → 创建并推送 `v<版本>` 标签 → 等待标签构建
   生成草稿 Release 与 `release-candidate` 工件。
4. `just download`（可选）：下载候选工件与草稿资产到 `dist/candidate/`，按
   `release-assets.json` 校验字节数与 SHA-256，并核对 `candidate.json` 的 schema/tag/commit/run_id。
5. `just promote`：复核本地标签、候选运行与草稿存在性 → 触发 `Release.yml` 的
   `workflow_dispatch`（`dry_run=false`、`winget_auto_submit`、`candidate_run_id`）→ 远端
   `promote-release` 再次校验候选清单后公开草稿，随后 `publish-to-winget`、`publish-to-pypi`。

- `tools/release/github_release.py`：公共 git/gh 封装（命令可替换注入，供离线单测）。
- `tools/release/upload.py`（`just upload`）：打 tag 推送并默认等待构建；`--no-wait` / `--interval` / `--yes`。
- `tools/release/download.py`（`just download`）：下载候选并校验；`--run-id` / `--no-wait` / `--force`。
- `tools/release/promote.py`（`just promote`）：复核并派发晋升；`--no-watch` / `--no-winget-submit` / `--yes`。
- `tools/release/rollback.py`（`just rollback`）：按「草稿 Release → 远端标签 → 本地标签」顺序撤销，
  已公开的 Release 拒绝删除；`--check` 只列计划，`--yes` 跳过确认。
- `tools/release/ci_dryrun.py`（`just dryrun`）：触发 Release 工作流 dry_run，只构建不发布。
- `tools/release/check_actions.py`（`just actions`）：扫描 workflow / composite 里的 `uses:`，对比上游最新
  release；`--apply` 只升级 semver 引用，主版本浮动标签不动。
- `tools/quality/check_workflows.py`：离线校验 `.github/workflows/` 与 `.github/actions/`（不依赖
  PyYAML；本机装有 actionlint 时自动调用）。`just release-check` 一条命令串起 workflow 校验 +
  5 个发布单测 + ruff。
- 工作流结构：`Release.yml` 只做编排，调用可复用工作流 `build-package.yml`、`build-binary.yml`、
  `build-binary-linux.yml`、`publish-winget.yml` 以及 `release-gate.yml`（由 CI.yml 的
  `workflow-lint` job 安装 actionlint 做语义校验）。
- winget 发布没有本地 / just 入口：在 `publish-winget.yml`（由 `Release.yml` 的
  `publish-to-winget` job 调用）内完成。路径 B：`wingetcreate update -o` 只导出清单并算 SHA256，
  `tools/winget/overlay.py` 把仓库模板（`tools/winget/templates`）与导出的发布字段叠加，本地
  `winget validate` 后克隆 fork 建分支推送，PR 人工打开；不在本地脚本里重复打包。

## just 配方

| 配方 | 作用 |
| --- | --- |
| `just build` | PyInstaller onedir 二进制（先编译 `.mo`） |
| `just icon` | 生成各平台图标 |
| `just whl` | 清理后 `uv build` 出 wheel + sdist（先编译 `.mo`） |
| `just inswhl` | 本地安装编译出的 wheel（外层调 `uv tool`，不在 `uv run` 内嵌套） |
| `just clean` | 清理 build/dist/staging 与 `.spec` |
| `just pot / add-lang / update / mo` | i18n 四步流程 |
| `just dryrun` | 触发 CI dry_run（后面的参数透传给 `release/ci_dryrun.py`，如 `just dryrun --check`） |
| `just upload` | 创建并推送版本标签，等待标签构建生成草稿 Release（确认后执行） |
| `just download` | 下载候选工件与草稿资产到 `dist/candidate/` 并校验 SHA-256 |
| `just promote` | 复核候选并触发 Release.yml 晋升：公开草稿 + WinGet + PyPI |
| `just rollback` | 撤销未公开的发布内容（草稿 Release、远端/本地标签） |
| `just actions` | 检查 action 版本（`just actions --apply` 升级 semver 引用） |
| `just release-check` | 离线发布链路检查：workflow 校验 + 发布单测 + ruff |
| `just quality` | 软目标债务报告（不阻塞） |
| `just verify` | 提交前闸门（ruff + compileall + 全量 pytest + 残留扫描 + 文档统计） |

## 易错项（不要用错工具）

- 不要用 pip / conda / poetry 建环境或装依赖；开发环境只走 uv。
- 不要在 `uv run` 里嵌套 `uv tool`：父 uv 持有工具目录锁，Windows 上子 uv 会因
  `.lock` 拒绝访问；`inswhl` 这类工具安装必须在 justfile 外层执行。
- 不要直接用系统 Python 跑测试 / 编译；用 `.venv` 或 `uv run`。
- 不要手改 `.mo`；改 `.po` 后走 `just mo`。
- 不要手动跑 `setup.py bdist_wheel` 等旧 setuptools 命令；分发包走 `uv build`。
- 加 dev 依赖时两处（extras.dev 与 dependency-groups.dev）必须同步。
- 不修改系统环境变量或 MiKTeX 本体，不联网，不提交，除非用户明确要求。
