# ==============================================================================
# PyTeXMK justfile - 项目构建与开发自动化脚本
# ==============================================================================
# 使用方法：just <配方>
# 示例：
#   just build   - 构建源码模式的可执行程序（onedir 目录）
#   just clean   - 清理所有构建产物
#   just whl     - 构建 wheel 和 sdist 分发包
#   just --list  - 显示所有可用配方及说明（直接运行 just 等价于 just help）
# ==============================================================================

# Shell 约定：
# - Windows 用 powershell.exe（系统自带）；macOS/Linux 用 sh。
# - sh 带 -euo pipefail：任一步失败立即返回非零，不会“带病继续”。
# - just 的每条配方行在独立 shell 中执行，跨行不共享变量。
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]
set shell := ["sh", "-euo", "pipefail", "-c"]

# 发布流程引导（dryrun / upload / download / promote 共用，保证步骤与命令一致）
release_guide := '''
pytexmk 发布流程（共 5 步，完整说明见 docs/toolchain.md；中途放弃发布用 just rollback）：
  1) git push origin main    提交并推送 main（工作区干净，HEAD 与 origin/main 一致）
  2) just dryrun             远端演练构建（只构建，不建草稿、不发布）
  3) just upload             创建并推送 v<版本> 标签，等构建完成并生成 GitHub 草稿 Release
  4) just download           下载候选工件与草稿资产并校验 SHA-256（可选，本地核对）
  5) just promote            复核候选后将草稿 Release 公开，并发布 WinGet 与 PyPI
  放弃发布：just rollback    撤销本地/远端 v<版本> 标签并删除未公开的草稿 Release
'''

# 显示可用配方及说明（等价于 just --list）
[doc('显示可用配方及说明（等价于 just --list）')]
help:
    @just --list

# 打印发布引导标题与 5 步流程（私有辅助配方，不作为公开命令展示）
[private]
_release_banner step title:
    @echo ""
    @echo "pytexmk 发布引导（当前：第 {{ step }} 步 / 共 5 步 —— {{ title }}）"
    @echo "{{ release_guide }}"

# ------------------------------------------------------------------------------
# 构建相关
# ------------------------------------------------------------------------------

# 构建源码模式可执行文件（单目录打包） - 产物：dist/pytexmk/
# 依赖 mo：保证打包进二进制的 .mo 与当前 .po 一致，避免发布旧译文。
[group('构建')]
[doc('构建源码模式可执行文件（单目录打包，产物 dist/pytexmk/；先编译 .mo）')]
build: mo
    @uv run python ./tools/build/pack_binary.py pack

# 从项目 logo 生成各平台特定的图标文件
# - 输入: imgs/pytexmk-logo.png
# - 输出:
#   - tools/icon.ico  - Windows 多尺寸图标 (16/32/48/64/128/256px)
#   - tools/icon.icns - macOS 图标包（仅在 macOS 上生成）
#   - tools/icon.png  - Linux 256x256 PNG 图标
# - 需要 Pillow 库（已在 dev 依赖中）
[group('构建')]
[doc('根据标志图生成各平台图标（tools/icon.ico、tools/icon.icns、tools/icon.png）')]
icon:
    @uv run python ./tools/build/generate_icon.py

# 清理后构建 Python 分发包（wheel + sdist）
# - 先执行 clean 清理旧产物
# - 再执行 mo：.po 改过但忘记编译时，不能把旧 .mo 打进 wheel
# - 最后 uv build 构建 wheel 和源码分发包，产物输出到 dist/ 目录
# 依赖按声明顺序执行：clean → mo → uv build
[group('构建')]
[doc('清理后构建 wheel + sdist 到 dist/（先清理、再编译 .mo、最后 uv build）')]
whl: clean mo
    uv build

# 安装本地构建的 wheel 包（取 dist/ 下第一个 *.whl），用于本地测试安装后的程序行为
# 注意：不要在 `uv run` 里再调 `uv tool`：父 uv 会持有工具目录锁，
# Windows 上子 uv 会因 `.lock` 拒绝访问；这里直接在 just 外层执行两条 `uv tool` 命令。
# 卸载失败（尚未安装）不阻断后续安装；wheel 路径按平台分到两个私有配方取值。
[group('构建')]
[doc('安装本地构建的 wheel 包（取 dist/ 下第一个 *.whl）')]
inswhl:
    -@uv tool uninstall pytexmk
    @just _inswhl-{{ os_family() }}

[private]
_inswhl-windows:
    @$whl = Get-ChildItem dist/*.whl | Select-Object -First 1; if (-not $whl) { Write-Error 'dist/ 下没有 .whl 文件，请先运行 just whl'; exit 1 }; uv tool install $whl.FullName

[private]
_inswhl-unix:
    @set -- dist/*.whl; [ -f "$1" ] || { echo 'dist/ 下没有 .whl 文件，请先运行 just whl' >&2; exit 1; }; uv tool install "$1"

# ------------------------------------------------------------------------------
# 清理相关
# ------------------------------------------------------------------------------

# 清理所有构建和打包产生的临时文件与目录
# - 删除 build/ (PyInstaller 工作目录)
# - 删除 dist/ (打包产物目录)
# - 删除 staging/ (CI 打包临时目录)
# - 删除根目录下所有 .spec 文件 (PyInstaller 规格文件)
[group('维护')]
[doc('清理所有构建产物（build/、dist/、staging/ 与根目录 *.spec）')]
clean:
    @uv run python ./tools/build/pack_binary.py clean

# ------------------------------------------------------------------------------
# 国际化 (i18n) 相关配方 —— 严格遵循 pybabel 官方 4 命令工作流
# 工作流：pot (extract) → add-lang (init) → update (合并新 msgid) → mo (compile)
# ------------------------------------------------------------------------------

# 1) pot：从 Python 源码的 _() 标记中提取 msgid，生成 POT 翻译模板（语言无关）
#    · 仅扫 src/pytexmk/**/*.py
#    · 输出到 src/pytexmk/locale/templates/<domain>.pot（模板单独存放，不隶属于具体 locale）
[group('国际化')]
[doc('提取 _() 标记的 msgid，生成 POT 模板（src/pytexmk/locale/templates/*.pot）')]
pot:
    @uv run python ./tools/i18n/babel.py pot

# 2) add-lang：交互式新增一种语言 —— 终端询问 locale code（如 en_US / ja_JP / fr_FR / zh_Hans）
#    · 先确保 pot 最新；为所有 domain 生成对应的 .po 翻译文件
#    · 若该语言已存在则不覆盖，改为提示使用 update
[group('国际化')]
[doc('交互式新增语言代码，并为所有 domain 初始化 .po 翻译文件（已存在则不覆盖）')]
add-lang:
    @uv run python ./tools/i18n/babel.py add-lang

# 3) update：重新抽取 POT 模板，然后将新 msgid 合并到所有已存在 locale 的 .po 文件
#    · 自动扫所有 locale（只要 locale/<x>/LC_MESSAGES/ 存在即视为一种语言）
#    · 使用 pybabel update 合并，保留已填的 msgstr，不会被覆盖；缺的 domain 自动补 init
#    · 合并完成后人工补空 msgstr，再跑 mo 编译
[group('国际化')]
[doc('重新提取 POT 并把新 msgid 合并到所有已有 .po（保留已填 msgstr）')]
update:
    @uv run python ./tools/i18n/babel.py update

# 4) mo：将所有已存在 locale 的 .po 翻译文件编译为二进制 .mo
#    （pybabel compile；运行时由标准库 gettext 加载）
#    · 某个 .po 缺只会 warning 跳过，不会抛错阻塞其他语言
[group('国际化')]
[doc('把所有 locale 的 .po 编译为二进制 .mo（运行时由标准库 gettext 加载）')]
mo:
    @uv run python ./tools/i18n/babel.py mo

# ------------------------------------------------------------------------------
# 发布相关
# ------------------------------------------------------------------------------
# 发布顺序（完整说明见 docs/toolchain.md 的「发布与 CI 辅助」；运行 just dryrun /
# upload / download / promote 时会自动打印引导）：
#   1) git push origin main                  本地 HEAD 必须与 origin/main 一致
#   2) just dryrun                           远端演练构建（不建草稿、不发布）
#   3) just upload                           确认后创建并推送 v<版本> 标签，等构建并生成草稿
#   4) just download                         自动等待标签构建并下载候选工件/草稿资产，校验哈希
#   5) just promote                          复核候选后触发 Release.yml 晋升：公开草稿 + WinGet + PyPI
#   放弃发布：just rollback                  撤销本地/远端标签并删除未公开的草稿 Release

# 发布第 2 步：打印发布引导并触发 Release.yml 的 dry_run：只构建、不建草稿、不发布
#   just dryrun                触发并跟踪到结束（失败时命令返回非 0）
#   just dryrun --check        只校验 token 与目标，不触发
#   just dryrun --no-watch     触发后立即返回，只打印运行地址
[group('发布')]
[no-exit-message]
[doc('触发 CI dry_run（只构建、不建草稿、不发布；参数透传，如 just dryrun --check）')]
dryrun *args: (_release_banner "2" "演练构建 dryrun")
    @echo "本命令只触发远端只构建不发布的演练，不会创建标签、草稿或公开发布。"
    @echo "前置条件：工作区干净、HEAD 与 origin/main 一致、GH_TOKEN 或已登录 gh（需 actions:write）。"
    @echo ""
    @uv run --no-project python ./tools/release/ci_dryrun.py {{args}}

# 发布第 3 步：先打印引导并交互确认（y/yes 确认，n 或回车取消），确认后创建并推送版本标签，
# 并等待标签构建完成、草稿 Release 生成（附加 --no-wait 立即返回，--interval <秒> 调整轮询间隔）
[group('发布')]
[no-exit-message]
[doc('创建并推送版本标签，等标签构建完成并生成草稿 Release（确认后执行）')]
upload *args: (_release_banner "3" "创建并推送版本标签")
    @echo "本步骤会创建并推送 v<版本> 标签（版本取自 src/pytexmk/base/version.py），并等待构建生成草稿 Release。"
    @echo "不会直接公开 Release 或上传 PyPI；前置条件：工作区干净、在 main、HEAD 与 origin/main 一致、远端无冲突标签。"
    @echo ""
    @uv run --no-project python ./tools/release/upload.py {{args}}

# 发布第 4 步（可选）：自动等待标签构建并下载候选工件与草稿资产到 dist/candidate/，按候选清单校验 SHA-256
# （附加 --run-id <ID> 指定运行；--no-wait 不等待；--force 覆盖上次下载）
[group('发布')]
[no-exit-message]
[doc('下载标签候选工件与草稿资产到 dist/candidate/ 并校验 SHA-256（可选）')]
download *args: (_release_banner "4" "下载候选工件并校验")
    @echo "自动定位标签对应的 Release 构建（进行中会自动等待直到出结果），下载 release-candidate 工件与"
    @echo "草稿资产到 dist/candidate/，按候选清单校验每个文件的字节数与 SHA-256。"
    @echo "前置条件：当前 HEAD 位于版本标签上、工作区干净、gh 已登录。"
    @echo ""
    @uv run --no-project python ./tools/release/download.py {{args}}

# 发布第 5 步：打印引导并交互确认（y/yes 确认，n 或回车取消），复核候选后触发 Release.yml 晋升：
# 公开草稿 Release → 提交 WinGet PR → 发布 PyPI（附加 --no-watch 立即返回，--no-winget-submit 手动提 winget）
[group('发布')]
[no-exit-message]
[doc('复核候选后触发 Release.yml 晋升：公开草稿 Release + WinGet + PyPI（确认后执行）')]
promote *args: (_release_banner "5" "复核并晋升发布")
    @echo "本步骤会复核本地版本标签与标签构建运行，然后触发远端 Release.yml："
    @echo "复核候选运行与草稿资产哈希后公开 GitHub Release，再提交 WinGet PR 并发布到 PyPI。"
    @echo "前置条件：已完成 just upload 且标签构建成功生成草稿，gh 已登录（需 actions:write）。"
    @echo ""
    @uv run --no-project python ./tools/release/promote.py {{args}}

# 发布兜底：撤销当前版本尚未公开的发布内容（本地标签、远端标签与 GitHub 草稿 Release；
# 附加 --check 只检查，--yes 跳过确认；已公开的 Release 拒绝删除）
[group('发布')]
[no-exit-message]
[doc('撤销未公开的发布内容（本地/远端标签与草稿 Release；--check 只检查）')]
rollback *args:
    @echo ""
    @echo "pytexmk 发布清理（仅撤销未公开内容）"
    @echo "会先列出将删除的本地标签、远端标签与 GitHub 草稿 Release 并二次确认；已公开的 Release 会拒绝删除。"
    @echo "不会改动 main 分支提交、Actions 运行记录以及本地 dist/。"
    @echo ""
    @uv run --no-project python ./tools/release/rollback.py {{args}}

# 检查 .github/workflows 与 .github/actions 引用的 action 版本
#   just actions              只读检查；有过期引用时退出码 1
#   just actions --apply      把可升级的 semver 引用改写为最新标签（主版本标签不动）
[group('发布')]
[doc('检查 CI 引用的 action 版本（加 --apply 升级 semver 引用）')]
actions *args:
    @uv run --no-project python ./tools/release/check_actions.py {{args}}

# ------------------------------------------------------------------------------
# 质量与门禁
# ------------------------------------------------------------------------------

# 软目标债务报告：只打印模块 >500 行、类 >300 行/20 方法、函数 >80 行与 C901 >12，
# 退出码恒为 0；硬闸仍由 `ruff check` 与 tests/architecture 负责。
[group('检查')]
[doc('软目标债务报告（模块/类/函数尺寸与 C901，不阻塞）')]
quality:
    @uv run python ./tools/quality/report_soft_targets.py

# 离线发布链路检查：workflow 不变量校验 + 发布脚本单测 + ruff 检查（不联网、不真发版）
[group('检查')]
[doc('离线发布链路检查：workflow 校验 + 发布脚本单测 + ruff')]
release-check:
    @uv run python ./tools/quality/check_workflows.py
    @uv run python -m pytest -q tests/unit/test_release_github.py tests/unit/test_release_upload.py tests/unit/test_release_download.py tests/unit/test_release_promote.py tests/unit/test_release_rollback.py
    @uv run ruff check --config pyproject.toml src tools tests

# 提交前闸门：任何一项失败都立刻返回非 0；文档统计由脚本而不是人眼维护。
# ruff → compileall → 全量 pytest → 仓库残留扫描 → 文档统计核对
[group('检查')]
[doc('提交前闸门：ruff + compileall + 全量 pytest + 仓库残留 + 文档统计')]
verify:
    @uv run ruff check --config pyproject.toml src tools tests
    @uv run python -m compileall -q src/pytexmk
    @uv run python -m pytest -q
    @uv run python ./tools/quality/check_repo_residue.py
    @uv run python ./tools/quality/check_doc_counts.py

# 注意：winget 发布不提供本地 / just 入口。
# 发布在 GitHub Action（Release.yml 的 publish-to-winget job）内完成：
# wingetcreate 导出清单 → overlay.py 叠加仓库模板 → winget validate → 推 fork 分支，
# PR 人工打开；版本号取 src/pytexmk/version.py 的 __version__。