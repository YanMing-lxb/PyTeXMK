<div align="center">
  <img src="https://github.com/YanMing-lxb/PyTeXMK/blob/main/imgs/pytexmk-logo.png?raw=true" alt="PyTeXMK Logo" width="128" height="128">
  <h1>PyTeXMK</h1>
  <p>LaTeX 辅助编译命令行工具</p>

  <p>
    <a href="https://pypi.python.org/pypi/pytexmk/">
      <img src="https://img.shields.io/pypi/v/pytexmk.svg?color=blue" alt="PyPI version">
    </a>
    <a href="https://pypi.org/project/pytexmk/">
      <img src="https://img.shields.io/pypi/dm/pytexmk.svg?label=PyPI%20downloads" alt="PyPI Downloads">
    </a>
    <a href="https://github.com/YanMing-lxb/PyTeXMK/releases/latest">
      <img src="https://img.shields.io/github/release/YanMing-lxb/PyTeXMK.svg?color=blueviolet&label=release" alt="GitHub release">
    </a>
    <a href="https://github.com/YanMing-lxb/PyTeXMK/blob/main/LICENSE">
      <img src="https://img.shields.io/badge/license-GPLv3-aff" alt="License">
    </a>
    <a href="#">
      <img src="https://img.shields.io/badge/OS-Linux%20%7C%20Windows%20%7C%20macOS-pink.svg" alt="OS">
    </a>
  </p>

  <p>
    <a href="https://github.com/YanMing-lxb/PyTeXMK/issues">
      <img src="https://img.shields.io/github/issues/YanMing-lxb/PyTeXMK" alt="Issues">
    </a>
    <a href="https://github.com/YanMing-lxb/PyTeXMK">
      <img src="https://img.shields.io/github/last-commit/YanMing-lxb/PyTeXMK" alt="Last Commit">
    </a>
    <a href="https://github.com/YanMing-lxb/PyTeXMK">
      <img src="https://img.shields.io/github/repo-size/YanMing-lxb/PyTeXMK" alt="Repo Size">
    </a>
    <a href="https://star-history.com/#YanMing-lxb/PyTeXMK&Date">
      <img src="https://img.shields.io/github/stars/YanMing-lxb/PyTeXMK?style=social" alt="Stars">
    </a>
  </p>

  <p>
    <a href="README.md">简体中文</a>
    ·
    <a href="README.en.md">English</a>
  </p>
</div>

---

**PyTeXMK**（Python TeX Make）是一个用 Python 编写的 LaTeX 自动化编译工具，灵感来源于 `latexmk`。它能够根据辅助文件变化智能决定编译轮次，配合 Rich 彩色输出、参考文献/索引工具链自动调度，让 LaTeX 编译工作流一键完成。

> 🆕 **1.2.19**：PyTeXLogs 0.6.6/0.6.7 全量接入，`-r` 报告文件名与 JSON 键随库对齐（`caller_version`、`report_write`）；`cli → core → config → io → base` 五层依赖收敛、软目标清零。

---

## ✨ 功能特性

### 核心编译

- 🚀 **多引擎支持**：XeLaTeX、PdfLaTeX、LuaLaTeX，通过命令行参数或魔法注释灵活切换
- 🔁 **智能多次编译检测**：自动比较 `.aux`/`.out` 文件内容并解析日志 Rerun 警告，确保交叉引用、hyperref 书签、总页数等收敛稳定
- 📋 **结构化编译检测报告**：每轮编译结束后输出 6 维检测状态（参考文献、索引、目录、交叉引用、书签文件、日志重编译），清晰展示各维度是否稳定及预期下一步
- 🐍 **PythonTeX 自动调度**：首轮生成 `.pytxcode` 后自动运行 `pythontex` 并补一轮 LaTeX，native 构建在辅助目录内执行

### 参考文献与索引

- 📚 **参考文献**：自动调度 bibtex / biblatex（biber）/ thebibliography
- 📑 **索引与术语表**：glossaries（含 glossaries-extra + bib2gls + biber）、nomencl、makeidx，自动选择 xindy 或 makeindex 后端
- 🔮 **魔法注释**：通过 `% !TEX` 注释指定编译引擎、主文件、输出目录、辅助目录等

### 辅助工具

- 🧹 **智能清理**：多种清理模式，支持按目录范围和文件后缀精确清理辅助文件
- 🔍 **日志解析**：编译失败后自动解析 LaTeX 日志，定位错误位置
- 🖼 **PDF 修复与预览**：损坏 PDF 自动修复，编译后自动预览

> 差异对比不再内置：1.2.18 起请用 `latexdiff old.tex new.tex > LaTeXDiff.tex` 自行生成差异稿，再 `pytexmk LaTeXDiff` 编译。

### 配置与扩展

- 🌍 **国际化**：支持多语言界面，默认中文
- ⚙️ **两级配置文件**：用户级 + 项目级 `.pytexmkrc`，所有参数均可自定义
- 🧩 **多子项目管理**：一个根目录下管理多个独立子项目，支持自动扫描和逐一编译
- 🧪 **CI 与诊断**：编译失败以退出码 `5` 结束；`-r` 把最近一次日志导出为 JSON + Markdown 报告，便于归档与贴到 issue

---

## 📸 预览

<div align="center">
  <img src="https://github.com/YanMing-lxb/PyTeXMK/blob/main/imgs/show1.png?raw=true" alt="PyTeXMK 预览 1" width="45%" style="border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.15);">
  <img src="https://github.com/YanMing-lxb/PyTeXMK/blob/main/imgs/show2.png?raw=true" alt="PyTeXMK 预览 2" width="45%" style="border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.15);">
</div>

---

## 🚀 快速开始

### 前置条件

在安装 PyTeXMK 之前，请确保你的系统已安装以下组件：

1. **Python 3.15+**（通过 uv 管理推荐）
2. **LaTeX 发行版**（任选其一）：
   - **Windows**: [MiKTeX](https://miktex.org/) 或 [TeX Live](https://tug.org/texlive/)
   - **macOS**: [MacTeX](https://www.tug.org/mactex/) 或 BasicTeX
   - **Linux**: TeX Live（发行版自带或官方安装）
3. **可选工具**（按需安装）：
   - `biber`（biblatex 后端，用于参考文献处理）
   - `xindy`（glossaries 后端，用于术语表编译）
   - `latexdiff`（仅在需要手动生成差异稿时使用）

### 安装

#### 通过 pip 或 uv

```bash
# 使用 pip 安装
pip install pytexmk

# 使用 uv 安装 CLI（推荐）
uv tool install pytexmk
```

#### Windows winget（推荐，无需 Python 环境）

```powershell
winget install --id YanMing-lxb.PyTeXMK
```

#### Linux / macOS 二进制包（推荐，无需 Python 环境）

从 [Releases](https://github.com/YanMing-lxb/PyTeXMK/releases) 下载对应资产：

- Linux x86_64：`pytexmk-<版本>-linux-x64.zip`
- macOS Apple Silicon：`pytexmk-<版本>-macos-arm64.zip`

或用一条命令安装（安装脚本会自动识别平台与架构、取最新版本、校验 glibc、创建启动器；重复执行即为就地升级）：

```bash
curl -fsSL https://raw.githubusercontent.com/YanMing-lxb/PyTeXMK/main/tools/install.sh | bash -s
```

默认安装到 `~/.local/opt/pytexmk`，启动器软链到 `~/.local/bin/pytexmk`。需要自定义时在末尾追加 `--` 再带参数：

```bash
# 指定程序目录与软链目录
curl -fsSL https://raw.githubusercontent.com/YanMing-lxb/PyTeXMK/main/tools/install.sh | bash -s -- -d ~/opt/pytexmk -b ~/.local/bin

# 固定版本
curl -fsSL https://raw.githubusercontent.com/YanMing-lxb/PyTeXMK/main/tools/install.sh | bash -s -- -v 1.2.19

# 改用 uv 渠道（从 PyPI 源码安装，需已装 uv；适用于 Intel Mac 或 glibc 过低的系统）
curl -fsSL https://raw.githubusercontent.com/YanMing-lxb/PyTeXMK/main/tools/install.sh | bash -s -- -m uv

# 查看全部参数
curl -fsSL https://raw.githubusercontent.com/YanMing-lxb/PyTeXMK/main/tools/install.sh | bash -s -- -h
```

> **注意**
> - 脚本只需要 `curl` 与 `unzip`（如 `sudo apt install curl unzip`），LaTeX 发行版（TeX Live / MiKTeX / MacTeX）仍需按「前置条件」另行安装。
> - 输出语言跟随系统 locale（中文环境自动用中文，其余用英文），也可用 `-l zh` / `-l en` 指定。
> - **二进制资产只有两种架构**：Linux 为 `x64`、macOS 为 `arm64`。Intel Mac 请走 uv 通道（`uv tool install pytexmk`，或给脚本加 `-m uv`），脚本会拒绝安装架构不符的包。
> - **Linux 要求 glibc ≥ 2.28**（即 Ubuntu 20.04+、Debian 10+、RHEL 8+ 等）。二进制在 `manylinux_2_28` 容器内构建，CI 会断言产物（含 `_internal` 里的 `.so`）不超出该水位；脚本下载前也会自检，版本过低时直接提示改用 `uv tool install pytexmk`；确需强制安装可加 `-f`。
> - 安装位置在用户目录（`~/.local/opt/pytexmk`），全程无需 `sudo`；若 `~/.local/bin` 不在 `PATH` 中，脚本会打印需要追加的那条 `export`。
> - 压缩包是 PyInstaller onedir 目录：启动器 `pytexmk` 与 `_internal/`（内含 `_internal/data`、`_internal/locale` 语言包）必须放在同一目录。脚本会整目录替换；手动安装时**不要只单独拷走 `pytexmk` 这一个文件**。

### 升级

```bash
# pip
pip install --upgrade pytexmk

# uv（升级到最新版）
uv tool upgrade pytexmk

# winget
winget upgrade --id YanMing-lxb.PyTeXMK
```

Linux / macOS 二进制包重跑安装命令即可（脚本检测到已有安装时会在原位置替换旧版本；`pytexmk --help` 的升级提示给出的也是这条命令）：

```bash
curl -fsSL https://raw.githubusercontent.com/YanMing-lxb/PyTeXMK/main/tools/install.sh | bash -s
```

### 卸载

```bash
# Linux 二进制包：删除程序目录与启动器软链（曾用 -d/-b 自定义过就换成对应路径）
rm -rf ~/.local/opt/pytexmk ~/.local/bin/pytexmk

# pip 安装
pip uninstall pytexmk

# uv 安装
uv tool uninstall pytexmk
```

### 基本使用

在 LaTeX 项目根目录下运行：

```bash
# 使用默认配置（XeLaTeX + main.tex + Build/）编译
pytexmk

# 指定主文件编译
pytexmk main.tex

# 使用 PdfLaTeX 编译
pytexmk -p main.tex

# 编译并预览 PDF
pytexmk main.tex -pv

# 只读最近一次编译日志，生成 JSON + Markdown 报告（不触发编译）
pytexmk main.tex -r

# 清理辅助文件（-c：辅助目录；-C：再加根目录并删除输出）
pytexmk -c
```

> **注意**：PyTeXMK 仅支持 UTF-8 编码的 TeX 文件。

---

## ⚙️ 默认配置

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| 编译程序 | `XeLaTeX` | 可选：XeLaTeX、PdfLaTeX、LuaLaTeX |
| 主文件名 | `main.tex` | 待编译的 LaTeX 主文件 |
| 输出目录 | `Build` | 编译结果存放目录 |
| 辅助目录 | `Auxiliary` | 辅助文件存放目录 |
| 安静模式 | `quiet_mode = true` | 不回显 TeX 子进程输出；与 TeX 的 `-interaction` 互不影响 |
| 交互模式 | `[build] interaction` 留空（按 `nonstopmode`） | 可设 `batchmode` / `nonstopmode` / `errorstopmode` |

> **提示**：以上参数均可在配置文件中修改，详见 [配置文件说明](#配置文件说明)。
>
> **VSCode 用户**：在 `settings.json` 中设置 `"latex-workshop.latex.outDir": "./Build"` 以便 LaTeX-Workshop 找到 PDF 文件。

---

## 📖 使用说明

### 编译引擎与模式

| 选项 | 说明 |
| --- | --- |
| `-p`, `--pdflatex` | 使用 PdfLaTeX 编译 |
| `-x`, `--xelatex` | 使用 XeLaTeX 编译（默认） |
| `-l`, `--lualatex` | 使用 LuaLaTeX 编译 |
| `-d`, `--draft` | 草稿模式，编译时不包含图片（加速） |
| `-f`, `--force-rebuild` | 忽略构建缓存，强制重新编译 |
| `-nq`, `--non-quiet` | 非安静模式：编译过程日志实时输出到终端（覆盖配置里的 `quiet_mode = true`；**不影响** `-interaction`） |
| `-vb`, `--verbose` | 详细模式：控制台显示 INFO 级流程日志（与 1.2.7 口径一致，不会升到 DEBUG；安静模式也不改变日志级别） |
| `-pa ARG`, `--pass-arg ARG` | 透传额外参数给 TeX 引擎，可重复（如 `-pa=-8bit`） |
| `-w`, `--watch` | 监视源文件变化并自动重编译（轮询 1s，去抖 400ms，Ctrl+C 退出）；与 `-ap` 连用时监听根项目和全部子项目，只重编发生变化的目标 |
| `-ap`, `--all-subprojects` | 先编译根主文件，再按根配置 `[subprojects]` 顺序编译子项目。失败后继续，批次汇总后返回非零退出码；与 `-w` 连用进入全子项目监视 |
| `--jobs N` | 仅与 `-ap` 连用：`N > 1` 时用独立子进程并发编译，默认 `1` 保持串行；并发数过高会争抢内存 |
| `-r`, `--report` | 只读最近一次编译日志，生成 `Auxiliary/<主文件>.pytexlogs-report.json` 与同名 `.md`；不触发编译 |
| `-e`, `--explain` | 只打印本次编译的有效配置与决策（最终 PDF 绝对路径），不编译 |
| `-sc`, `--show-config` | 打印合并后的完整配置（默认 < 用户 < 项目） |

> TeX 的 `-interaction` 只由配置 `[build] interaction` 决定，命令行不再提供该开关。
>
> 短开关以单字符为主；只有语义需要时才保留两字符（`-nq`/`-ca`/`-Ca`/`-pa`/`-sp`/`-vb`/`-pv`/`-iu`/`-ls`/`-sc`/`-ap`/`-rp`）。短开关不能合并书写（`-dc` 这类会退出 `2`）。
>
> `-p`/`-x`/`-l` 编译引擎三选一，同时给出多个时报参数错误并退出 `2`。

构建类开关只放在配置文件里，命令行不再重复提供：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `[build] native` | `"auto"` | 原生命名目录构建（辅助文件直接写进 `Auxiliary/`） |
| `[build] shell_escape` | `"true"` | 是否允许 `\write18`（默认开启；`"auto"` 按 minted/pythontex 等判断） |
| `[build] synctex` | `true` | 是否生成 `.synctex.gz`；关闭后编辑器无法跳转 |
| `[build] max_extra_compilations` | `8` | 首轮之后的额外编译轮次上限 |
| `[build] interaction` | 留空（按 `nonstopmode`） | TeX 交互级别：`batchmode` / `nonstopmode` / `errorstopmode`，与安静模式互不影响 |
| `[index] glossaries_tool` | `makeindex` | `makeindex` 或 `makeglossaries`（多术语表建议后者） |
| `[project_scan] depth` | `5` | `-ls` 扫描子项目的目录深度，仅根配置生效 |
| `[preflight] enabled` | `true` | 编译前静态检查（缺 `\end{document}`、`.bib`、图片等） |
| `[preflight] depth` | `2` | 预检扫描输入引用时的目录递归深度，范围 `1–20`；越大越完整，也越慢 |

### CI 与诊断报告

```bash
# 正常编译；终端会显示警告/错误摘要，退出码 5 表示编译失败
pytexmk -x main

# 只读最近一次日志，落盘 JSON 与 Markdown 报告（不触发编译）
pytexmk main -r
```

`-r` 不接收参数，路径固定为 `Auxiliary/<主文件>.pytexlogs-report.json`
与 `Auxiliary/<主文件>.pytexlogs-report.md`。找不到可读日志时以退出码 `1`
退出；JSON 已写入而 Markdown 转换失败时保留该 JSON，并以退出码 `9` 结束。

终端里的 `ERROR` / `WARNING` 长消息最多按 100 列折行（窄终端跟随终端宽度），
续行缩进 9 个空格与正文首列对齐，行尾不再补空格。

CI 建议直接使用退出码：

| 退出码 | 含义 |
| --- | --- |
| `0` | 编译 / 清理 / 打包 / 报告导出成功 |
| `1` | 一般错误：主文件无法确定、路径不可用、`-r` 找不到可读日志 |
| `2` | 命令行参数错误（互斥开关同时给出、未知选项、`-sp em` 位置不对等） |
| `3` | `-s` 指定的子项目标签未命中根配置 |
| `4` | 配置文件解析失败 |
| `5` | LaTeX / BibTeX / 索引等子进程编译失败 |
| `9` | `-r` 报告写盘失败 |

需要归档诊断时，在编译命令之后追加一次 `pytexmk -r`。

### 投稿与兼容性

| 选项 | 说明 |
| --- | --- |
| `-sp`, `--submission-pack` | 生成 `Submission/<项目>-submission.zip`：`.fls` 依赖 + **被当前主稿引用的 `.bib`**（既不在 `.fls`、也未被正文引用的库告警后排除） + 原样提交副本 + 说明文件；默认预设不附编译产物 `.bbl`，`em` 平铺包携带本轮 `.bbl`/`.bst` 等文献产物；同目录另写 `<项目>-submission.log` 诊断日志（不进包），`em` 包的上传指南放在 ZIP 旁 `<项目>-em-submission-notes.md`（不进包）。单独使用时**只打包、不编译**（直接用现有 `Build`/`Auxiliary`）；要连编带打用 `-f -sp`；命令行跟 `em`（`pytexmk -sp em`）即启用平铺预设，会编译平铺副本并在本机验证 |

投稿包目录与导言区处理改由 `[submission]` 段控制：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `[submission] reproducible` | `true` | 固定文件时间戳与排序，保证打包可复现 |
| `[submission] output_dir` | `"./Submission/"` | 投稿包输出目录 |
| `[submission] keep_preamble` | `false` | `true` = 保留原导言区（默认注释 fontspec/unicode-math/ctex） |
| `[submission] preset` | `"default"` | `default` = 保留目录结构打包；`em` = Editorial Manager 平铺 ZIP，上传指南置于 ZIP 旁 |

EM 平铺包按后缀自动归类，无需配置：主稿/章节 `.tex`、`.bib`、`.bbl`、`.bst`、样式宏包与索引/术语表产物归 **Manuscript**；插图后缀（`.png/.jpg/.jpeg/.eps/.pdf/.svg/.tif/.tiff/.gif` 等）归 **Figure**；`.nlo/.nls/.ilg` 属官方指南列举的 Manuscript，其余官方未列举的索引/术语表产物（`.idx/.ind/.glstex` 等）在指南中标「需核对」。命中 EM/系统非法字符或 Windows 保留名（`CON/PRN/AUX/NUL/COMx/LPTx`）的文件名会在落盘前阻断并列出，不自动改名；原始 `.log` 推断出的构建引擎与本次打包验证引擎不一致时给出告警（不阻断）。各平台/流程的官方要求、链接与人工核对记录见 [docs/submission-presets.md](docs/submission-presets.md)。

> 期刊只支持 pdflatex 时，`-sp` 会注释 fontspec/unicode-math/ctex 等不兼容
> 宏包并补 `fontenc`/`inputenc`/`textcomp`，但**不转换正文里的 Unicode 字符**：
> 提交副本保持原样，希腊字母、`°`、中文等由工具报告出来，需要你自己改成
> pdflatex 能吃的写法。终端在摘要面板最后一条分隔线下方列出前 5 项问题，更多
> 项则提示去看诊断日志；已被净化注释的宏包只面板提示“无需手改”，不占用这几行；
> 发现问题不会中断流程，退出码仍为 0。默认预设包内只带被主稿引用的
> `.bib`、不附编译产物 `.bbl`；`em` 平铺包另收本轮 `.bbl` 与 `.bst`，按 Manuscript 上传。
> 逐字计数、`文件:行号` 明细和宏包原因写进同目录的 `<项目>-submission.log`。
> 兼容性体检只针对**进包的文件**：没有被 `.fls` 引用、也没进 zip 的稿件（如另一语种版本）不参与统计。

### 清理

| 选项 | 说明 |
| --- | --- |
| `-c`, `--clean` | 清除当前主文件的辅助文件（仅辅助目录） |
| `-C`, `--clean-out` | 清除当前主文件的辅助文件（辅助目录 + 根目录），并删除输出目录里的 PDF/SyncTeX |
| `-ca`, `--clean-recursive` | 递归清理全项目的辅助文件（不要求唯一主文件） |
| `-Ca`, `--clean-recursive-out` | 递归清理全项目辅助文件，并删除根主文件及各子项目主文件的 PDF / SyncTeX 输出 |

- `-c/-C` 需要唯一主文件；根目录有多个主文件又没有 `default_file` 时直接退出 `1`。
- `-ca/-Ca` 按后缀递归清理，跳过 `tests/`、`examples/`、`dist/`、`docs/`、`.venv`
  等依赖/示例目录；`.bbl`、`.xdv`、`.xdy` 也按产物处理，不再保留“可能属于作者”的清单。
- 四种清理方式互斥（与 `-p/-x/-l` 引擎三选一一致）；同时给出多个清理标志直接报参数错误、退出 `2`，不做范围合并。清理完成即结束本次运行，不再继续编译。

### PDF 工具

| 选项 | 说明 |
| --- | --- |
| `-rp [PDF ...]`, `--pdf-repair` | 修复被项目真实引用的 PDF（按 `.fls` 判定范围）：不带文件名时只修被引用者，也可点名一个或多个 PDF |
| `-pv [FILE_NAME]`, `--pdf-preview` | 编译完成后打开 PDF；给出 `FILE_NAME` 时只打开该文件（限输出目录），不触发编译 |

### 多子项目管理

PyTeXMK 支持在一个项目根目录下管理多个相互独立的子项目，各自拥有独立的编译配置和输出目录。

**典型流程**：

```bash
# 1. 生成根配置文件
pytexmk -i

# 2. 扫描、展示并写回子项目清单（保留手写别名、段内注释与原有次序）
pytexmk -ls

# 3. 按 -ls 清单里的标签编译指定子项目
pytexmk -s Initial

# 4. 一次性并行编译根项目和全部子项目（默认串行；--jobs 默认 1）
pytexmk -ap --jobs 2

# 5. 监听根项目和全部子项目，只重编发生变化的项目
pytexmk -ap -w
```

**标签规则**（`-ls` 一次性分配，确定性可复现）：

- 主规则取叶子目录名（如 `Cover/Initial` → `Initial`）；
- 叶子名撞名时逐级用父目录名消歧成 `父_叶`（如 `Cover_Initial`、`Review_Initial`），紧邻父目录仍撞名时继续向上补祖父目录；
- 叶子名含 TOML 裸键不接受的字符时，标签退回完整相对路径；标签仍重复时追加 `_2/_3` 序号保证唯一。

清单同时解析目录内主文件（前 16 KB 含 `\documentclass` / `\begin{document}`，或被 `% !TEX root` 指向的同目录文件）：单候选记录其主文件，多候选取排序首个并标“歧义”，无候选标“未识别主文件”。`-s` 选中目录后直接接管该主文件，不再进入目录二次扫描；记录缺失时回扫目录。

**配置写法**：识别到主文件的条目以行内表写回 `标签 = { path = "相对路径", main = "主文件stem" }`；无主文件时写回扁平 `标签 = "相对路径"`。分组写法 `[subprojects.x] path/main` 仅读取支持，`main` 为主文件 stem（不带 `.tex`）。扫描写回时，指向失效路径或目录内无可编译主文件的手写别名会被自动淘汰，面板末尾黄字列出已清理项。

| 选项 | 说明 |
| --- | --- |
| `-s`, `--subproject <标签>` | 按 `-ls` 清单标签选中子项目，在其目录下编译/清理；位置参数也可直接填标签 |
| `-ls`, `--list-subprojects` | 扫描子项目并以面板展示标签 / 路径 / 主文件，写回根配置 `[subprojects]` 段；根配置缺失时先用内置模板自动创建 |

> `-l/--lualatex` 是 LuaLaTeX 引擎开关，不是“加载文件”；主文件由位置参数给出。

### 配置文件生成

| 选项 | 说明 |
| --- | --- |
| `-i`, `--init` | 在当前目录生成项目级 `.pytexmkrc`；已有文件会被直接覆盖 |
| `-iu`, `--init-user` | 在用户主目录生成用户级 `.pytexmkrc`；已有文件会被直接覆盖 |

> 普通编译与 `-r` 不会自动创建用户 / 项目配置文件；`-ls` 在根配置缺失时会自动创建项目配置。

### 其他

| 选项 | 说明 |
| --- | --- |
| `document` | 位置参数，指定要编译的主文件名或子项目标签（可省略后缀） |
| `-h`, `--help` | 显示帮助信息 |
| `-v`, `--version` | 显示程序版本号 |

### 魔法注释

PyTeXMK 支持在 LaTeX 主文件前 50 行使用魔法注释来自定义编译行为：

| 魔法注释 | 说明 | 示例 |
| --- | --- | --- |
| `% !TEX program = <引擎>` | 指定编译引擎 | `% !TEX program = PdfLaTeX` |
| `% !TEX root = <文件名>` | 指定待编译主文件 | `% !TEX root = main` |
| `% !TEX outdir = <目录>` | 指定输出目录 | `% !TEX outdir = output` |
| `% !TEX auxdir = <目录>` | 指定辅助目录 | `% !TEX auxdir = auxfiles` |

> **注意**：魔法注释仅在主文件中定义有效，子文件中的注释会被忽略。

### 工作原理

<details>
<summary><b>📂 主文件自动识别</b></summary>

1. 命令行参数明确指定 → 使用该文件
2. 当前目录仅一个 `.tex` 文件 → 自动选中
3. 存在 `% !TEX root` 魔法注释 → 使用注释值
4. 检索 `\documentclass` 或 `\begin{document}`（前 16 KB，跳过注释与 verbatim）→ 识别主文件
5. 默认回退到 `main.tex`

</details>

<details>
<summary><b>⚙️ 编译引擎选择</b></summary>

1. 命令行参数 `-p` / `-x` / `-l` → 最高优先级
2. 魔法注释 `% !TEX program` → 使用注释值
3. 均未指定 → 默认 `XeLaTeX`

</details>

<details>
<summary><b>🔁 自动编译轮次</b></summary>

1. 第一次编译 LaTeX
2. 若 `.aux` 中存在参考文献引用，调度 bibtex / biber
3. 若存在术语表/索引，调度 makeindex / xindy
4. 继续编译 LaTeX，每轮结束后检测各维度是否收敛
5. 所有维度稳定或达到安全上限后停止

</details>

### 配置文件说明

PyTeXMK 支持两级配置文件，均为 TOML 格式：

| 类型 | Windows | Linux / macOS |
| --- | --- | --- |
| 用户级 | `C:\Users\用户名\.pytexmkrc` | `~/.pytexmkrc` |
| 项目级 | 当前目录 `.pytexmkrc` | 当前目录 `.pytexmkrc` |

**优先级**：项目级 > 用户级 > 内置默认值

配置文件可通过 `pytexmk -i`（项目级）或 `pytexmk -iu`（用户级）生成模板，生成的模板中包含详细注释。

---

## 🛠 开发与构建

### 环境要求

- Python 3.15+
- [uv](https://github.com/astral-sh/uv)（推荐）或 pip

### 开发环境搭建

```bash
# 克隆项目
git clone https://github.com/YanMing-lxb/PyTeXMK.git
cd PyTeXMK

# 安装开发依赖
uv sync --all-extras --dev

# 运行开发版本
uv run pytexmk --help
```

### 构建分发包

```bash
# 构建 wheel 和 sdist
uv build
```

### 构建可执行程序

```bash
# 生成平台图标
just icon

# 构建源码模式的可执行程序（onedir 目录）
just build

# 清理构建产物
just clean
```

> **Windows 中的构建配方**由 [just](https://github.com/casey/just) 驱动，不依赖 make；执行 `just` 查看全部配方与产物说明，等价工具入口见 [工具链分工](docs/toolchain.md)。
> 安装 just：`winget install Casey.Just`、`scoop install just` 或 `uv tool install rust-just`。

### 代码检查

```bash
uv run ruff check src tools tests
uv run ruff format src tools tests
```

> 改代码前先读 [仓库约定 AGENTS.md](AGENTS.md)；其中记录了 Python 3.15 迁移、行为修复与纯风格清理的边界。

### 国际化工作流

```bash
# 新增语言
just add-lang

# 更新所有 pot/po
just update

# 编译 po → mo
just mo

# 重新抽取所有 pot 模板
just pot
```

> 工作流基于 Babel（`pybabel extract/init/update/compile`，封装在 `tools/i18n/babel.py`）；`.mo` 在运行时由标准库 gettext 加载。

---

## 📄 许可证

本项目基于 [GPLv3](LICENSE) 许可证开源。

---

## 📝 更新记录

详细更新记录请参阅 [CHANGELOG.md](CHANGELOG.md)。

---

## 🤝 参与贡献

欢迎提交 Issue 和 Pull Request！

- 🐛 遇到 Bug？请在 [Issues](https://github.com/YanMing-lxb/PyTeXMK/issues) 中提交
- 💡 有新功能建议？欢迎讨论
- 🌍 想帮助翻译？请查看 [国际化工作流](#国际化工作流)

---

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=YanMing-lxb/PyTeXMK&type=Date)](https://star-history.com/#YanMing-lxb/PyTeXMK&Date)

---

<div align="center">

**如果这个项目对你有帮助，欢迎点个 Star ⭐ 支持一下！**

</div>
