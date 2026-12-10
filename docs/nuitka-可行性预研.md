# Nuitka 可行性预研（Python 3.15 + MSVC v145）

日期：2026-12-10。性质：时间盒预研，只判定可行性，不迁移打包路线。

## 环境

- 主机：Windows 11（10.0.26320）。
- Python：3.15.2（uv 管理）。
- 编译器：VS 生成工具 2026 18.12，MSVC 14.52.37025（v145），cl 14.5；Windows SDK 10.0.26100。
- Nuitka：4.4.2（仓库外临时 venv，未触碰项目 `.venv`、`pyproject.toml`、`uv.lock`）。

## 执行与结果

| 检查项 | 命令 / 做法 | 结果 |
| --- | --- | --- |
| Python 3.15 支持 | `python -m nuitka --version` + `--standalone hello.py` | 通过，声明并在 3.15.2 上完成编译 |
| MSVC v145 识别 | 观察 Scons 后端 | 通过，`Backend C compiler: cl (cl 14.5)`，未触发 MinGW 下载 |
| rich 运行 | `import rich` + 构造并打印 `Table` 的探针编译后运行 | 通过，表格正常渲染 |
| PEP 810 惰性导入 | 探针内 `hasattr(sys, "set_lazy_imports")` + `sys.set_lazy_imports("all")` | 通过，属性存在、调用不崩溃，随后 rich 正常加载 |
| 产物体积 | `hello.dist` / `probe_rich.dist` | 13.59 MB / 51.08 MB |
| 构建耗时 | 首次 standalone 编译 | 分钟级（Scons 全量；hello 约 5–8 分钟，rich 探针约 4 分钟） |

补充事实：

- Nuitka 在 Windows 上做 standalone **强制依赖 Dependency Walker**；无该工具时会直接 `FATAL`，不是可选项。
- 允许下载后，它把 `depends22_x64.zip` 解压到用户缓存 `%LOCALAPPDATA%\Nuitka\Nuitka\Cache\downloads\depends\x86_64\depends.exe`，没有安装 MinGW，也没有改系统环境。
- 探针脚本与产物都放在 `%TEMP%\nuitka-probe`，预研结束后已删除。

## 结论

**技术上可行**：Nuitka 4.4.2 能在本机 Python 3.15.2 + MSVC v145 上完成 standalone 编译，rich 与 `sys.set_lazy_imports` 都正常。上一轮担心的两个阻塞点（3.15 支持、v145 识别）都不成立。

**但不建议现在迁移**，理由是代价明确大于收益：

- 体积：一个只打印 hello 的程序 13.59 MB，带 rich 的探针 51.08 MB；PyTeXMK 当前 onedir 合计 24.50 MB。Nuitka 产物会明显更大，和"更稳的分发"目标相反。
- 构建：首次分钟级，CI 需要额外缓存（clcache）与更长超时；PyInstaller 当前约 15 秒。
- 改造面：`pack_binary.py`、`pack_zip.py`、`smoke_zip.py`、`_internal` 布局相关文档与 winget 嵌套约定都要跟着改。

**保留为备选路线**：如果后续出现"源码保护"或"彻底摆脱 PyInstaller bootloader 库路径污染"的硬需求，再按单平台试点推进；届时的前置条件是接受体积上升、给 CI 加编译缓存、并同步改发布脚本。

## 复现

```powershell
uv venv $env:TEMP\nuitka-probe --python 3.15
uv pip install --python $env:TEMP\nuitka-probe\Scripts\python.exe nuitka rich
$env:TEMP\nuitka-probe\Scripts\python.exe -m nuitka --standalone --assume-yes-for-downloads --output-dir=out hello.py
```
