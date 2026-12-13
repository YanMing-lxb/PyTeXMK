# 手工 LaTeX 样例

这里放的是**给人手动跑**的 LaTeX 样例，不参与 pytest 收集（没有 `test_*.py`）。
它们原先散落在 `tests/` 根目录，直接在原地跑 `pytexmk` 会把 `Build/`、`Auxiliary/`、
`*.aux` 落进 `tests/`，因此统一迁到本目录，并给每个场景配一份自包含 `.pytexmkrc`：

```toml
[folder]
auxdir = "./.aux/"
outdir = "./.build/"
```

产物因此只落在各场景目录里（已被 `.gitignore` 忽略），仓库根与 `tests/` 根保持干净。

## 场景

| 目录 | 主文件 | 覆盖的写法 | 需要的工具 |
| --- | --- | --- | --- |
| `bibtex/` | `bibtex-test.tex` | BibTeX + 多条目 `\cite` | xelatex、bibtex |
| `thebibliography/` | `thebibliography-test.tex` | 手写 `thebibliography` 环境 | xelatex |
| `biblatex/` | `biblatex-test.tex` | biblatex + biber；`pdflatex-biblatex-test.tex` 走 PdfLaTeX | xelatex/pdflatex、biber |
| `glossaries/` | `glossaries-test.tex` | glossaries 多类型术语表、`acro`、`acronym` | xelatex、makeindex/makeglossaries |
| `glossaries-xindy/` | `glossaries-xindy-test.tex` | glossaries + xindy 后端 | xelatex、xindy |
| `glossaries-bib2gls/` | `glossaries-extra-bib2gls-test.tex` | glossaries-extra + bib2gls + biber | xelatex、bib2gls、java |
| `index-nomencl/` | `makeidx-test.tex` | makeidx + nomencl 索引；`nomencl-test.tex` 单跑 | pdflatex、makeindex |
| `layout/` | `contents-test.tex` | 目录/图表清单、hyperref + cleveref | xelatex |
| `engines/` | `lualatex-test.tex` | LuaLaTeX 引擎路径 | lualatex |
| `magic-comments/` | `magic-comment-main.tex` | `% !TEX root/outdir` 魔术注释、`\include` 子文件 | xelatex |
| `full-sample/` | `main.tex` | bibtex + nomencl + graphics 的组合长样例 | xelatex、bibtex、makeindex |

## 用法

```powershell
cd tests/manual/bibtex
python -m pytexmk            # 读同目录 .pytexmkrc，产物进 ./.build/ 与 ./.aux/
python -m pytexmk -c         # 强制全量重编
```

一个目录里有多个主文件时（`biblatex/`、`glossaries/`、`index-nomencl/`、`layout/`），
显式给文件名：

```powershell
python -m pytexmk pdflatex-biblatex-test.tex
python -m pytexmk nomencl-test.tex
```

## 约定

- 新增手工样例 → 在本目录下新建场景子目录，带自己的 `.pytexmkrc` 和 `README` 一行说明；
  **不要**把 `.tex` 直接丢在 `tests/` 根或仓库根。
- 这些样例同时是 `tests/fixtures/projects/` 自动化夹具的素材来源；改样例时，
  顺手看一眼对应夹具是否也需要同步。
- 自动化回归请写进 `tests/integration/test_latex_scenarios.py`，不要靠人跑手工样例兜底。
