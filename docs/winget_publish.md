# Winget 发布开发者文档

本文档记录 PyTeXMK 向 [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs) 仓库发布 winget 清单的完整流程、权限配置、审核说明与常见问题排查。

当前采用**路径 B**：仓库内维护一份 winget 清单元数据模板，CI 先用官方 `wingetcreate` 从上游导出清单并计算安装包 SHA256，再用 `tools/winget/overlay.py` 把仓库模板叠加到导出清单上，本地 `winget validate` 全绿后由 `wingetcreate submit` 同步 fork、从上游 master 切分支并自动向上游开 PR；关闭自动提交时回退到手动 fork 推送 + compare 链接。

---

## 主题 1：WINGET_GITHUB_TOKEN 申请步骤与权限范围

`publish-to-winget` job 需要一个具有 GitHub 公开仓库读写权限的 Personal Access Token (PAT)，通过仓库 Secret `WINGET_GITHUB_TOKEN` 注入。

### 申请步骤

1. **登录 GitHub** → 点击右上角头像 → **Settings**
2. 左侧菜单底部 → **Developer settings**
3. 选择 **Personal access tokens** → 推荐使用 **Fine-grained tokens**（细粒度，权限更受控），或 **Tokens (classic)**（经典，配置更简单）

#### 选项 A：Classic Token（推荐，最简单）

1. 点击 **Generate new token (classic)**
2. **Note** 填：`PyTeXMK winget-pkgs publish CI`（或任意能识别用途的名称）
3. **Expiration** 建议选择 **90 days**（到期前循环重新生成并更新 Secret）
4. **Select scopes** 仅勾选：
   - ✅ `public_repo`（属于 `repo` 大类下的子项）

   > winget-pkgs 是公开仓库，路径 B 流程仅需要：fork 仓库权限 + 在 fork 中创建分支 + 提交 commit 的权限，`public_repo` 恰好覆盖这一范围，无需更广泛的 `repo` 全权限。
5. 点击 **Generate token**
6. **立即复制生成的 token**（离开页面后不可再次查看，若丢失需重新生成）

#### 选项 B：Fine-grained Token（权限最小化）

1. 点击 **Generate new token**（Fine-grained）
2. **Token name** 同上
3. **Expiration** 建议 90 天
4. **Repository access** 选择 **Only select repositories** → 添加 `microsoft/winget-pkgs`（如果无法直接选上游，也可选 **Public Repositories (read-only)**，然后在 Permissions 中单独配置，通常 classic 更省事）
5. **Permissions → Repository permissions**：
   - **Contents**：Read and write（需要提交 commit 写入 fork 的分支）
   - **Pull requests**：Read and write（需要读取 PR 状态；路径 B 不在 CI 内创建 PR）
   - **Metadata**：Read-only（默认必填）
6. 生成并复制 token

### 配置到仓库 Secret

1. 进入 **PyTeXMK 仓库主页** → **Settings**
2. 左侧 → **Secrets and variables** → **Actions**
3. 点击 **New repository secret**
4. **Name** 填：`WINGET_GITHUB_TOKEN`
5. **Secret** 粘贴刚才复制的 token 值
6. 点击 **Add secret**

### 安全提示

- **🔴 绝对不要** 在任何 Issue 评论、PR 描述、截图、CI 日志、本地调试脚本中粘贴该 token 的明文值（即使是 "测试用临时 token" 也不行）
- GitHub 会自动扫描公网内容中的 PAT，一旦检测到泄漏会立即 revoke 并邮件通知，但仍应主动防范
- 若**怀疑泄漏**：立即进入 Developer settings → 对应 token 点击 **Revoke** → 重新生成 → 更新仓库 Secret
- 日志安全：token 一律通过环境变量注入（CI 里来自 `secrets.WINGET_GITHUB_TOKEN`），wingetcreate 从 `WINGET_CREATE_GITHUB_TOKEN` 读取，手动兜底的 fork 推送从 `WINGET_GITHUB_TOKEN` 读取，**不会出现在命令行参数/argv**，因此也不会落日志；本地执行时不要把它写进命令行历史或脚本

---

## 主题 2：仓库内清单模板与叠加脚本

### 目录结构

```
tools/winget/
├── overlay.py                       # 叠加脚本（仅标准库）
└── templates/
    ├── YanMing-lxb.PyTeXMK.yaml.tpl                       # 版本清单
    ├── YanMing-lxb.PyTeXMK.installer.yaml.tpl              # 安装器静态字段
    ├── YanMing-lxb.PyTeXMK.locale.en-US.yaml.tpl          # 默认语言元数据
    └── YanMing-lxb.PyTeXMK.locale.zh-CN.yaml.tpl          # 中文语言元数据
```

### 模板与生成清单的职责划分

| 内容 | 归属 | 说明 |
| --- | --- | --- |
| 描述（Description）、Tags、Moniker、文档链接、ShortDescription、Publisher 等 | **仓库模板** | 改文案直接改 `templates/` 下对应文件 |
| 安装器静态字段：`InstallerType`、`NestedInstallerType`、`NestedInstallerFiles`、`PortableCommandAlias`、`Architecture` | **仓库模板** | 打包结构变化时才改 |
| `PackageVersion`、`InstallerUrl`、`InstallerSha256`、`ReleaseDate` | **wingetcreate 导出** | 模板内用 `{{PLACEHOLDER}}` 占位，脚本从导出清单取值填入，**不允许在模板里写死版本/URL/哈希** |

### 占位符约定

模板中可用的占位符：

- `{{PackageVersion}}`：版本号（如 `1.2.19`）
- `{{InstallerUrl}}`：安装包下载地址
- `{{InstallerSha256}}`：安装包 SHA256（64 位十六进制）
- `{{ReleaseDate}}`：发布日期 `YYYY-MM-DD`；导出清单缺失时整行删除

`overlay.py` 的硬校验：

- 导出清单缺少版本 / URL / 哈希，或哈希不是 64 位十六进制 → 直接报错退出；
- 输出清单中残留未解析的 `{{...}}` 占位符 → 报错退出；
- 安装器清单若仍含 `ArchiveBinariesDependOnPath` → 报错退出（该字段是卸载 PATH 残留警告的根因，必须保持移除）；
- 安装器清单必须含 `PortableCommandAlias: pytexmk`；locale 清单必须含 `Description:`。

### 受限字段：Icons 等发布者验证字段

`Icons`、`Agreements` 正文等字段属于 **Verified Publisher（已验证发布者）** 专属字段。当前 `YanMing-lxb.PyTeXMK` 尚未通过验证，**模板中不要写 `Icons`**；未验证就提交会被审核要求移除。待 Publisher-Verified 开放申请并通过后，再在模板中补图标条目（图标资产见 `imgs/pytexmk-logo.png` / `.svg`）。

> 不要与 Entra ID 应用发布者验证、Authenticode 代码签名证书混淆；个人 GitHub 账号 + 源码仓库本身不足以构成 winget 的开发者身份核验。

---

## 主题 3：CI 发布流程

`publish-to-winget` job 在手动晋升时触发：推送 `v*` 标签只构建并生成草稿 Release；运行 `just promote`（`Release.yml` 的 `workflow_dispatch`，`dry_run=false`）后，先由 `promote-release` 复核并公开草稿，`publish-to-winget` 再消费公开的 Release 资产（`--urls` 指向的 windows zip 已上传）。

### 执行步骤

1. **Checkout**：拉取本仓库（需要模板与 `overlay.py`）。
2. **Set up Python 3.15**：运行叠加脚本（仅标准库）。
3. **Derive version and installer URL**：从 tag `v<version>` 剥离前导 `v` 得到版本号，拼出 Release zip URL。
4. **Download wingetcreate**：从 `https://aka.ms/wingetcreate/latest` 下载官方 `wingetcreate.exe`。
5. **Export manifests from upstream**：
   ```
   wingetcreate.exe update <PackageIdentifier> --version <ver> --urls <url> -o <generated>
   ```
   **不带 `--submit`**；wingetcreate 从上游读取既有清单、下载安装包并计算 SHA256，导出到本地目录。
6. **Overlay repo templates**：
   ```
   python tools/winget/overlay.py --generated <generated> --templates tools/winget/templates --out .winget-out/<ver>
   ```
7. **Validate manifests**：`winget validate --manifest .winget-out/<ver> --ignore-warnings`，必须全绿（schema header 版本差仅为警告，错误仍会以非零退出拦截）。
8. **Submit manifests to winget-pkgs**：
   ```
   wingetcreate.exe submit --prtitle "Update package: YanMing-lxb.PyTeXMK v<ver>" --no-open .winget-out/<ver>
   ```
   工具自动同步 fork、从上游 `master` 切出分支（分支名为 `<PackageIdentifier>-<ver>-<guid>`，不由我们指定）、把四份清单提交到 `manifests/y/YanMing-lxb/PyTeXMK/<ver>/`，并向上游 `microsoft/winget-pkgs` 开 PR；`--no-open` 避免在无头 CI 拉起浏览器。token 从 `WINGET_CREATE_GITHUB_TOKEN` 环境变量读取，不走命令行。

### PR 自动提交与手动兜底

- **默认（自动提交）**：`inputs.winget_auto_submit=true`，第 8 步由 `wingetcreate submit` 直接创建 PR，日志里打印 PR 链接。等待机器人校验标签与维护者审核，按评论要求修改后 force-push 到同一分支。
- **手动兜底**：把 `winget_auto_submit` 关掉（或未配置 token 时的旧流程），CI 克隆 fork、基于 `master` 建分支 `pytexmk-<ver>` 推送四份清单，日志最后打印 compare 链接：
  ```
  https://github.com/microsoft/winget-pkgs/compare/master...<owner>:pytexmk-<ver>
  ```
  在浏览器打开该链接，基部分支保持 `microsoft/winget-pkgs:master`，对比分支为 fork 的 `pytexmk-<ver>`，PR 标题建议 `Update package: YanMing-lxb.PyTeXMK v<ver>`。

### 边界与约束

- **winget-pkgs PR 只含四份清单**：叠加脚本、模板、文档都留在 PyTeXMK 仓库，不得进入上游 PR。
- **不要回写静态版本/URL/哈希**：这些由 wingetcreate 从 Release 资产算出；模板写死会导致哈希不一致、404 或版本错误。
- 路径 B 与路径 A 在安装包侧风险相同：哈希匹配、AV/PUA 干净、标准用户静默安装成功、可发现 exe，这些都由打包本身决定，与清单生成方式无关。

---

## 主题 4：本地手动预检与首次入库兜底

### 本地预检（复刻 CI 的导出 → 叠加 → 校验）

```powershell
# 1. wingetcreate 导出清单到本地目录（不 --submit）
wingetcreate update YanMing-lxb.PyTeXMK -v <ver> -u <url> -o <generated>

# 2. 叠加仓库模板
python tools/winget/overlay.py --generated <generated> --templates tools/winget/templates --out <out>/<ver>

# 3. 校验（指向版本目录，不是单个文件）
winget validate --manifest <out>/<ver>
```

预期输出：`Manifest validation succeeded.`（中文环境为「清单验证成功。」）若失败请参考「主题 5」。

### 首次入库（包尚未存在于 winget-pkgs）

`wingetcreate update` 只能更新已入库的包；首次入库需手动执行 `new`（交互式向导，CI 无人值守跑不通）：

```bash
WINGET_CREATE_GITHUB_TOKEN=<你的PAT> wingetcreate new \
  https://github.com/YanMing-lxb/PyTeXMK/releases/download/v<ver>/pytexmk-<ver>-windows-x64.zip \
  -v <ver> --submit --no-open
```

- `<ver>` 与 Release 资产里的版本一致，例如 `1.3.0`
- wingetcreate 会下载 zip → 计算 SHA256 → 生成清单 → 校验 → 提交 PR 到 `microsoft/winget-pkgs`（自动 fork + 建分支 + 提 PR）
- 首次 PR 通常需维护者人工审核（1–7 天），便于第一时间响应审核反馈

### 完全手工兜底（不依赖 wingetcreate 自动提 PR）

1. 浏览器访问 [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs) → 右上角 **Fork** 到自己账号
2. 克隆 fork 到本地：`git clone https://github.com/<你的用户名>/winget-pkgs.git`
3. 新建分支：`git checkout -b pytexmk-<ver>`
4. 将本地预检生成的四份 YAML 复制到 fork 的对应路径：
   ```
   winget-pkgs/manifests/y/YanMing-lxb/PyTeXMK/<ver>/
   ```
   （首次提交需逐层新建 `y/` / `YanMing-lxb/` / `PyTeXMK/` / `<ver>` 目录）
5. commit + push：
   ```bash
   git add manifests/y/YanMing-lxb/PyTeXMK/<ver>/
   git commit -m "New package: YanMing-lxb.PyTeXMK version <ver>"
   git push origin pytexmk-<ver>
   ```
6. 浏览器打开 fork 仓库 → 点击 **Compare & pull request** → 提 PR 到上游 `microsoft/winget-pkgs:master`
7. PR 标题建议：`New package: YanMing-lxb.PyTeXMK v<ver>`

---

## 主题 5：清单验证失败常见排查思路

`winget validate` 或 winget-pkgs PR 的自动化流水线报错时，按以下清单逐项排查。

### 1. SHA256 不匹配

**报错特征**：`InstallerSha256 mismatch` / `Hash validation failed`

**排查步骤**：
- 重新从 **GitHub Release 页面**手动下载 zip 资产（不要用本地 build 的 zip）
- 本地计算哈希校验：
  ```powershell
  Get-FileHash "pytexmk-1.3.0-windows-x64.zip" -Algorithm SHA256 | Select-Object Hash
  ```
- 对比安装器清单中 `InstallerSha256` 字段
- **根因 A**：执行 wingetcreate 时 GitHub Release 资产尚未上传完成 → Release workflow 中 `needs: [publish-to-github-release]` 已保证时序，本地手动执行时请等待 Release 页面 Assets 列表加载稳定后再执行
- **根因 B**：Release 资产被覆盖重新上传 → 重新发布

### 2. RelativeFilePath 错误

**报错特征**：`Relative file path does not exist within the archive` / `NestedInstallerFiles[0].RelativeFilePath invalid`

**排查步骤**：
- 用解压工具或命令行检查 zip 包的目录结构：
  ```powershell
  tar -tf pytexmk-1.3.0-windows-x64.zip
  ```
- 预期顶层目录为 `pytexmk/`，内部存在 `pytexmk.exe`，即完整路径为 `pytexmk/pytexmk.exe`
- 检查清单中 `RelativeFilePath: pytexmk\pytexmk.exe` 是否与实际 zip 结构一致
- 若 `pack_zip.py` 的 staging 目录结构有变更（如去掉顶层目录或改名为 `PyTeXMK`），需同步调整模板或打包脚本

### 3. NestedInstallerType=portable 的作用域限制

**报错特征**：`NestedInstallerType portable does not support machine scope` / `Scope machine not allowed`

**说明**：winget 中 `NestedInstallerType: portable`（便携版，解包即可用）**仅支持 user 级安装**，不支持 machine 级（所有用户）。

**处理方式**：
- 本清单**不写 `Scope` 字段**；portable 类型清单显式写 `Scope: user` 会触发校验警告，不要添加
- 若未来要支持机器级安装，有两条路径：
  - (a) 改用 MSI / Inno Setup / NSIS 打包 EXE，将 `InstallerType` 改为 `msi` / `exe` 并配置 `InstallerSwitches`
  - (b) 在清单中显式声明仅支持 user，并在 `InstallModes` 中不包含 `machine`

### 4. winget validate 返回 Unknown error

**报错特征**：`Manifest validation failed: Unknown error` / 错误信息不含具体字段名

**排查步骤**：
- 检查 winget 客户端版本：`winget --version`，建议 ≥ `v1.6.x`
- 检查清单 schema 版本：清单顶层应有 `ManifestVersion: 1.28.0`（与模板一致）
- 用较新版本的 winget 客户端校验：前往 [winget-cli Releases](https://github.com/microsoft/winget-cli/releases) 升级 App Installer
- 或使用 winget-pkgs 官方验证工具：在 [winget-pkgs PR 验证页面](https://github.com/microsoft/winget-pkgs/blob/master/doc/tools.md) 用 `SandboxTest` 环境复现

### 5. schema header 警告（SchemaHeaderUrlPatternMismatch）

**报错特征**：`Manifest validation succeeded with warnings`，随后报
`Manifest Warning: The schema header URL does not match the expected pattern`（四份清单各一条）。
这是**警告级**提示：runner 内置 winget 的内嵌 schema 版本与模板声明的 `ManifestVersion: 1.28.0`
存在版本差，导致内嵌 schema `$id` 与头部 URL 比对不上；清单本身字段有效。

**处理**：
- CI 的 Validate 步骤已带 `--ignore-warnings`：忽略此类 schema header 警告，但真实 schema 错误
  仍会以非零退出拦截，不会被一并掩盖。
- 本地严格校验（较新 winget 客户端）应直接全绿；若本地也报该警告，先按上一节升级 App Installer。

### 6. PR 创建失败 403 Forbidden

**报错特征**：fork 分支推送或 API 调用抛错 `403 Forbidden` / `Resource not accessible by integration` / `Bad credentials`

**排查步骤**：
- 进入仓库 **Settings → Secrets and variables → Actions**，确认 `WINGET_GITHUB_TOKEN` Secret 存在
- 确认对应 PAT **未过期**：Developer settings 中查看 Expiration
- （Classic Token）确认已勾选 `public_repo` 权限：仅有 `read:user` 等会 fork 失败
- （Fine-grained Token）确认 Repository Permissions 中 `Contents` 为 Read and write
- 可通过 `gh api` 本地快速验证 token 权限：
  ```bash
  set WINGET_GITHUB_TOKEN=<值>
  gh api repos/microsoft/winget-pkgs --header "Authorization: Bearer %WINGET_GITHUB_TOKEN%"
  ```
  返回仓库元数据 = 权限正常；401/403 = token 有问题

### 7. 安装后命令找不到（pytexmk 未加入 PATH）

**用户端现象**：winget install 成功后，执行 `pytexmk` 提示 "不是内部或外部命令"

**排查步骤**：
- 检查清单中 `PortableCommandAlias`：应为 `pytexmk`（与安装器的嵌套 portable 对应）
- 检查是否为 PATH 未刷新：winget 安装完成后，**新开一个终端**再运行（当前已打开的终端会话不会自动刷新 PATH 环境变量）
- 检查实际安装位置：默认在 `%LOCALAPPDATA%\Microsoft\WinGet\Packages\YanMing-lxb.PyTeXMK_Microsoft.Winget.Source_8wekyb3d8bbwe\`，确认其中 `pytexmk\pytexmk.exe` 存在，且 `%LOCALAPPDATA%\Microsoft\WinGet\Links\` 下存在指向它的 shim
- 卸载后 PATH 残留 ownership 警告的根因是旧版清单的 `ArchiveBinariesDependOnPath: true`；该字段已从模板移除，新版不再把解压目录直接追加进 PATH

### 8. fork 未同步（`The forked repository could not be synced with the upstream commits`）

**报错特征**：

```
Manifest validation succeeded: True
Submitting pull request for manifest...
The forked repository could not be synced with the upstream commits. Sync your fork manually and try again.
```

**原因**：路径 B 在克隆 fork 建分支时，token 所属账号的 `winget-pkgs` fork 的 `master` 落后于 `microsoft/winget-pkgs:master`，基于旧基线创建 PR 会被拒绝。

**处理**：

1. 打开 `https://github.com/<token-owner>/winget-pkgs`，点 **Sync fork → Update branch**；
2. 或使用 GitHub CLI：
   ```bash
   gh repo sync <token-owner>/winget-pkgs \
     --source microsoft/winget-pkgs --branch master
   ```
3. 确认 fork 的 `master` 与上游一致后，重新运行失败的 `Publish to WinGet` job；
4. **不要**执行 `wingetcreate new`。包已入库时只需重跑 `update -o` 导出流程。

`Release.yml` 的 `release-gate` 会在晋升前检查并尝试 fast-forward 同步该 fork；如果 fork 有本地提交导致无法快进，会直接阻断晋升（`promote-release` 依赖 `release-gate`），避免 GitHub Release / PyPI 已经发布后才发现 winget 失败。

---

## 机器人可能打的标签与应对

PR 期间 winget-pkgs 机器人会根据验证结果打标签，**每个标签都需要对应处理**：

| 标签前缀 | 含义 | 常见应对 |
| --- | --- | --- |
| `Validation-*` | 自动化验证未通过（如 SHA256 不匹配、格式错误） | 按机器人评论中的具体报错修改清单，force-push 到同一分支 |
| `Needs:*` | 维护者要求补充信息（如 `Needs: Author Feedback` 要求回复、`Needs: Internal Review` 等待内部团队核验） | 在 PR 评论区回复对应要求；若要求修改则 commit 更新 |
| `Blocking-Issue` | 清单存在严重问题阻断合并（如 URL 404、InstallerType 非法） | 按评论指出的问题点修复后 force-push，然后回复机器人 re-trigger 验证 |

> 提示：首次通过后，后续版本更新的 PR 机器人会自动验证（`Azure-Pipelines` 校验通过），通常无需人工审核即可自动合并。
