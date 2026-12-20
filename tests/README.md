# 测试目录说明

测试按"能跑多快、能证什么"分层。目录即层，标记由 `conftest.py` 依据父目录自动打上，
新增文件不需要手写 `@pytest.mark.unit`。

| 目录 | 文件数 | 关注点 | 典型耗时 |
| --- | --- | --- | --- |
| `unit/` | 61 | 纯函数/类、文件搬移、指纹、参数拼装、发布链路离线演练 | 约 55 秒（发布链路含 git/假 gh 子进程） |
| `cli/` | 10 | 参数解析、分派、日志/报告解析 | 秒级 |
| `integration/` | 9 | 真实子进程、完整 CLI、报告导出、验证失败矩阵、真实 TeX 场景 | 约 70 秒（含 TeX 约 18 秒） |
| `regressions/` | 8 | 按修复轮次归档的跨模块回归 | 秒级 |
| `contract/` | 5 | CLI/产物/配置/投稿包公共契约 | 秒级 |
| `architecture/` | 6 | 分层、尺寸、公开 API 与 import 预算 | 约 10 秒 |

当前共 99 个文件、1051 条用例（1050 passed / 1 skipped）。**每个文件测什么、什么时候该改，见
[`docs/测试索引与修改指南.md`](../docs/测试索引与修改指南.md)**——新增/删除/改名
测试文件时必须在同一次改动里更新那份索引。

真实编译用例单独打 `latex` 标记：本机装了 TeX 会正常跑，缺引擎/工具则按夹具的
`expect.toml` 自动 skip，所以同一个全量命令在 CI 与本地都能过。`run_cli` 会把当前
解释器目录前置到 `PATH`，minted/pythontex 调用的 `python` 因而自带 `pygments` 开发依赖。

## 运行

```powershell
# 全量（提交前必跑）
python -m pytest -q

# 只跑不需要真实子进程的部分（改纯逻辑时用）
python -m pytest -q -m "unit or cli"

# 只跑端到端
python -m pytest -q -m integration

# 只跑真实 TeX 场景（需要本机有 pdflatex/xelatex 等；缺工具自动 skip）
python -m pytest -q -m latex

# 单个文件 / 单条用例
python -m pytest -q tests/unit/test_compile_engine.py
python -m pytest -q tests/cli/test_cli_args.py -k draft
```

`pyproject.toml` 已声明四个标记，`--strict-markers` 下拼错标记会直接失败。标记只用于
选择范围，不改变用例本身的断言。

## 命名

- `unit/`：`test_<源模块>_<方面>.py`，如 `test_file_ops_move.py`；
- `cli/`：`test_cli_<阶段>.py`，如 `test_cli_workflow.py`；
- `integration/`：`test_<场景>.py`，如 `test_build_delivery.py`；
- `regressions/`：`test_<YYYY_MM_DD>_<主题>.py`，如 `test_2026_11_23_review.py`。

不用 `fixes`/`improvements`/`deep`/`misc`；跨层也不要同名 basename（pytest 会报
import mismatch）。

## 共享 fixture（`tests/conftest.py`）

- `repo_root`：仓库根目录。新用例**不要**再写 `Path(__file__).parents[N]`——目录挪一层
  就会静默指错，而 editable 安装会让它"假通过"。
- `run_cli`：在指定项目目录里跑 `python -m pytexmk`，自动带 `PYTHONPATH=<repo>/src`，
  返回 `CompletedProcess`。
- `make_parser`：把用户 rc 路径指向临时目录，避免读到真实的 `~/.pytexmkrc`。
- `project_factory`：把 `tests/fixtures/projects/<场景>/` 复制到 `tmp_path` 再交给 CLI；
  传 `relocate="报告 草稿"` 可在含中文与空格的目录里跑同一份夹具。
- `repo_residue_guard`（会话级 autouse）：整轮测试结束时比对仓库文件树，出现新文件即失败。

## 写用例的硬要求

1. **断言行为，不断言"没抛异常"**。只进出上下文、只调用函数而不检查结果的用例视为
   无效用例；负向用例要用 `pytest.raises` / `pytest.fail` 明确表达。
2. **新开关必须进契约表**。新增/改名 CLI 旗标时，同步修改
   `tests/cli/test_cli_args.py` 的 `FLAG_CASES` 与帮助页清单，否则契约测试会红——
   这是唯一能发现"旗标被删/被改名"的地方。
3. **外部命令用间谍断言 argv**。涉及 biber/bib2gls/TeX 的 quiet、目录、旗标时，
   替换 `MSP.run_command` 捕获完整命令，而不是只断言"调用过"。
4. **路径用 `repo_root` 拼**，不要依赖当前工作目录；子进程统一用 `run_cli`。
5. **回归用例按日期/轮次命名**，放在 `regressions/`，一条用例对应一个曾经的故障。
6. **更新索引**：新增/删除/改名文件，改的是哪条契约，都要写回
   `docs/测试索引与修改指南.md`，否则下次功能变动会找不到该改的用例。
7. **只写 `tmp_path`**：任何用例（含 CLI 子进程）都必须在临时目录里编译，仓库根与
   `tests/` 只读。真实编译的夹具用 `project_factory` 复制到 `tmp_path` 再跑；
   会话级 `repo_residue_guard` 会在整轮测试结束时比对仓库文件树，新增文件即判失败。
   手工样例放 `tests/manual/`（各自 `.pytexmkrc` 把产物关在本地），由
   `tools/quality/check_repo_residue.py` 与 `just verify` 兜底扫描。

## 盲区与守护

2026-11-24 的变异审计发现并已补上的盲区（对应用例见括号）：

- CLI 短旗标契约（`cli/test_cli_args.py`、`integration/test_cli_invocation.py`）
- biber/bib2gls 的 quiet 旗标（`unit/test_compile_tool_flags.py`）
- 构建指纹漏版本维度（`unit/test_build_key.py`）
- 文件搬移失败后的回滚（`unit/test_file_ops_move.py`）
- `stage_bib` 重复收集（`unit/test_submission_bib.py`）
- 首轮 `tools_pending` 判定（`unit/test_compile_engine_first_round.py`）
- 非打包运行时误触碰 DLL 搜索路径（`unit/test_runtime_env.py`）

完整审计过程、19 条变异的结果与逐文件结论见
`docs/2026-11-24-测试审计与整理.md`；目录与修改流程见
`docs/测试索引与修改指南.md`。
