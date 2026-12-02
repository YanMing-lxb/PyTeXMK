# 投稿预设与平台规则追踪

本文档记录 PyTeXMK 投稿包（`-sp`）各预设对应的平台/流程要求、官方依据与人工核对
状态。预设只表达会改变交付物的几项规则：目录保留或平铺、PDF 在哪里交付、需要哪些
编译产物、由谁编译、是否改写引用、本地如何验证。具体期刊的作者指南与当前上传页面
优先于本表。

## 预设边界

| 预设 | 交付物 | 适用流程 | 代码入口 |
| --- | --- | --- | --- |
| `default` | 保留目录结构的源码 ZIP，包内附说明文件；只带被当前主稿引用的源 `.bib`（既不在 `.fls`、也未被正文引用的库告警后排除），不附 `.bbl` | 由作者自行编译 PDF、源码作为归档提交的流程 | `build_pack` |
| `em` | 根层级平铺 ZIP，ZIP 内只留实际投稿文件；上传指南放在 ZIP 旁（包外 Markdown）；收录本轮 `.bbl`/`.bst` 等文献产物，并在本机解包编译验证 | 采用 Editorial Manager 配置、由平台解包并生成审稿 PDF 的期刊 | `build_pack_em` |

第三预设（如 Snapp、ReX 等）暂不新增：只有现有包无法满足、且交付物差异可通过测试
验证时，再按可验证的差异命名并补预设。

## 平台 / 流程对照表

> 核对日期指本次人工对照公开指南的日期；“官网更新时间”以页面/文档标注为准，未标注
> 记为“未标注”。规则是否变化必须人工判断，页面可访问只说明链接有效。

### Editorial Manager（Aries Systems）

- **官网确认要求**：源码与依赖放在 ZIP 同一层级；主 `.tex` 优先，图像靠后；逐件类别
  按期刊页面核对。指南明确列举的 Manuscript 类型含 `.tex`/`.bib`/`.bbl`/`.bst`/
  `.sty`/`.nls`/`.ilg`/`.nlo`；图像后缀归 Figure；LaTeX 文件不要标 Supplemental。
- **对 PyTeXMK 的规则影响**：`em` 平铺、改写提交副本中的引用、打包并本机验证；
  `.nlo`/`.nls`/`.ilg` 归入官方 Manuscript；其余索引/术语表产物（`.idx`/`.ind`/
  `.glo`/`.gls`/`.glg`/`.alg`/`.acn`/`.acr`/`.glstex`）在指南中标「需核对」。
- **官方链接**：<https://ariessys.com/wp-content/uploads/EM_PM_LaTeX_Guide.pdf>
- **官网更新时间**：未标注；**人工核对日期**：2026-12-02
- **受影响代码/测试**：`src/pytexmk/submission.py`（`_em_classify`、
  `_EM_OFFICIAL_SUFFIXES`、`_build_em_guide`、`build_pack_em`）；
  `tests/unit/test_submission_em.py`

### Elsevier 新版提交流程

- **官网确认要求**：作者上传自行编译的 PDF 作为主稿；提供 LaTeX 源码入口时，源码 ZIP
  可选，系统作为归档接收。修回仍可能在 EM 中处理，入口与阶段不同，文件要求需重新核对。
- **对 PyTeXMK 的规则影响**：文档指引「PDF 主稿 + 源码 ZIP」；`default` 预设的源码归档
  形态与之匹配；`em` 平铺包仅在期刊入口确为 EM 解包编译时使用。
- **官方链接**：
  - <https://www.elsevier.support/publishing/answer/how-to-submit-a-latex-file-in-editorial-manager>
  - <https://www.elsevier.support/publishing/answer/author-guide-to-editorial-managers-new-submission-experience>
- **官网更新时间**：未标注；**人工核对日期**：2026-12-02
- **受影响代码/测试**：暂无独立规则；README 投稿段说明两种入口的区别。

### Springer Nature Snapp

- **官网确认要求**：上传 LaTeX ZIP，文件须能用 pdflatex 编译，平台生成审稿 PDF；目录
  层级与参考文献要求待按目标期刊核实。
- **对 PyTeXMK 的规则影响**：列为下一项预设候选；核实目录层级与参考文献要求后，再判断
  是否需要独立预设。
- **官方链接**：<https://www.springernature.com/it/authors/campaigns/latex-author-support>
- **官网更新时间**：未标注；**人工核对日期**：2026-12-02
- **受影响代码/测试**：暂无。

### Wiley Research Exchange（ReX）

- **官网确认要求**：允许通过 ReX 上传一个包含主 `.tex`、已编译 PDF 与支持文件的 ZIP；
  各刊对何时接收源码有区别。
- **对 PyTeXMK 的规则影响**：有具体目标期刊时，再验证是否需要「PDF 放在 ZIP 内」的打包
  选项；当前不新增预设。
- **官方链接**：<https://authors.aws.wiley.com/author-resources/Journal-Authors/Prepare/latex-template.html>
- **官网更新时间**：未标注；**人工核对日期**：2026-12-02
- **受影响代码/测试**：暂无。

### ScholarOne / People & Nature 修回

- **官网确认要求**：源码归档带 README；使用 `.bib` 时连同 `.bbl` 一并提供。
- **对 PyTeXMK 的规则影响**：按「期刊 + 投稿阶段」记录规则；与 `em` 收 `.bbl` 的口径
  一致，但归档附带 README 的形态与 `em` 包外指南不同，暂不合并。
- **官方链接**：<https://besjournals.onlinelibrary.wiley.com/hub/journal/25758314/author_guidelines_revisions>
- **官网更新时间**：未标注；**人工核对日期**：2026-12-02
- **受影响代码/测试**：暂无。

### IEEE 终稿流程

- **官网确认要求**：源码可压缩上传，最终 PDF 单独上传。
- **对 PyTeXMK 的规则影响**：与「PDF 主稿 + 源码归档」形态一致；当前不新增预设。
- **官方链接**：<https://open.ieee.org/wp-content/uploads/Final-Spain-Author-Symposium-30-April-2024-Slides.pdf>
- **官网更新时间**：2024-04-30（培训材料标注）；**人工核对日期**：2026-12-02
- **受影响代码/测试**：暂无。

## 标签口径

- `Manuscript`、`Figure` 是 EM 界面上可能出现的英文标签，保留原值不翻译；不同期刊
  可能采用不同类别名，以投稿页面为准。
- 指南中「需核对」清单只表示该后缀未在官方 LaTeX 指南中列举，不代表文件不能上传。

## 维护流程

1. **季度复核**：每季度核对现有预设对应的平台指南，更新本表的核对日期与规则变化。
2. **行为变更前复核**：涉及预设行为的发布前，复核对应条目；用户反馈平台拒收时，专项
   复核该期刊入口与投稿阶段。
3. **核对顺序**：先查目标期刊作者指南与当前投稿阶段，再查出版社帮助与平台指南；优先
   比较 ZIP 是否解包、目录层级、主稿 PDF 的上传位置、源码类型及后端支持。
4. **链接检查**：页面可访问只说明链接有效，规则是否变化仍需人工判断；人工维护吃力后
   再考虑按需触发的链接失效检查。
