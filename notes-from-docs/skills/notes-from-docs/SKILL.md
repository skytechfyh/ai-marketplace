---
name: notes-from-docs
description: Convert .docx/.doc/.pdf/.html/.htm training docs, GeekTime .mhtml columns, or course-package directories into structured Obsidian Markdown notes with diagrams (Mermaid, HTML cards, LaTeX), content/render verification, and freshness checks. Use when transforming study docs, merging lecture batches, or checking existing notes for outdated APIs.
metadata:
  surface-gui: supported
  surface-cli: supported
  trigger-hints: 资料转换, 培训文档整理, 学习笔记, 批量合并笔记, 极客时间专栏, 课程资料包整合, 时效性检查, Obsidian笔记, docx转笔记, pdf转笔记, mhtml转笔记, notes from docs
  preferred-tools: bash, readLocalFile, writeLocalFile, glob, grep, visionInspect
---

# Notes from Docs

统一把学习/培训资料转换为结构化 Obsidian Markdown 笔记。本文件只放**编排骨架**——格式检测路由、对所有格式生效的全局硬规则与共享阶段指引；具体解析、写入与核验细则都在 `reference/` 下按格式或主题分文件展开。

## 路径约定（先读这一条）

本 skill 的所有脚本与参考文档都在**本 SKILL.md 所在目录**下。执行任何脚本命令前，先把该目录解析成绝对路径 `SKILL_DIR`，后续命令一律使用 `"$SKILL_DIR/scripts/..."`（不要用相对路径或自造占位符）：

```bash
SKILL_DIR="$(cd "$(dirname "<本 SKILL.md 的绝对路径>")" && pwd)"
```

- 优先直接使用运行时提供的 `SKILL.md` 绝对路径或 skill 目录（Pi、Antigravity、Perch、Codex、OpenCode、`~/.agents/skills/` 等均会提供）。
- 若运行时未直接提供绝对路径（部分环境），可在对应插件安装缓存目录下确认版本后拼出绝对路径。
- 在新环境首次运行，或遇到依赖缺失、OSS 环境变量、OCR 不可用等报错时，先运行 `python3 "$SKILL_DIR/scripts/check_env.py"`（支持 `--json`，不会打印密钥明文）做环境与依赖预检。

## Step 0 — 检测输入格式，路由到对应流程

| 输入 | 路由到 |
|---|---|
| `.docx` / `.doc` / `.pdf` 文件路径（单个或一批逻辑上属于一篇内容的文件） | [reference/extract-docx-pdf.md](reference/extract-docx-pdf.md) |
| `.html` / `.htm` 文件路径（本地保存的通用网页，单个或一批逻辑上属于一篇内容的文件；非极客时间专栏） | 同样走 [reference/extract-docx-pdf.md](reference/extract-docx-pdf.md) 主流程，A0 提取按 [reference/extract-html.md](reference/extract-html.md) 的规则用 `extract_html.py` |
| `.mhtml` 文件路径，且内容来自 **time.geekbang.org**（极客时间专栏） | [reference/extract-mhtml.md](reference/extract-mhtml.md) |
| `.mhtml` 但非极客时间站点 | **不要**套用极客时间专属提取规则（`data-slate-string`/`articleInfo` 等选择器对其它站点不成立），明确告知用户暂不支持该站点 |
| 目录路径，内含 `md版本`/`md版`/`md` 开头的子目录（实操任务 md 文件，可选 + 根目录 PDF 课件） | [reference/organize-course-package.md](reference/organize-course-package.md) |
| 用户对**已有笔记**发起时效性检查（而非从源文档生成新笔记） | 跳过本文件其余步骤，直接进入 [reference/freshness-check.md](reference/freshness-check.md) |

路由确定后，进入对应 reference 文件的完整步骤序列（docx/pdf/html 为 A0…A7；mhtml 为 B1…B6；资料包目录为 Step 1…3），过程中按需链接回本文件全局规则及 [visualization.md](reference/visualization.md)、[verification.md](reference/verification.md)、[math-latex.md](reference/math-latex.md)。

## 🚨 全局硬规则（对所有格式生效，优先级最高）

### 规则 1 — Chunk everything（120s 超时）

代理层单次响应超时通常为 **120s**，单次过大的文件写入或编辑会超时并破坏已写入状态。因此：
- **脚本承担重活**（提取结构、图片上传等）在一次批处理里完成。
- 模型**一次只处理一个输出单元**——docx/pdf/html 路径是一个 `chapter_NN.json`，mhtml 路径是一个 `##` 章节——绝不在一次调用里处理整个 manifest 或整篇文章。
- 大文件按「先写骨架 → 逐节编辑」或「先建主文件 → 逐节写临时片段并通过命令行 `cat >>` 追加」的方式分步落盘，具体节点见各自 reference 文件。
- 图片视觉分析**每批最多 4 张**，读完立即归纳成摘要表再读下一批，防止图片 base64 撑爆上下文。

**永远不要**一次性写完多个章节，也永远不要一次性写完整篇正文。

### 规则 2 — 全局换行规则：统一用 `<br/>`，禁止用 `\n`

写入任何 Markdown 文件时（正文段落、callout 块、表格单元格、Mermaid 节点标签等所有位置），**禁止使用 `\n` 作为换行**，统一改用 `<br/>`。

| 位置 | 正确写法 | 错误写法 |
|---|---|---|
| Mermaid 节点标签 | `A["第一行<br/>第二行"]` | `A["第一行\n第二行"]` |
| **Mermaid 边标签（edge label）** | `-->\|"第一行<br/>第二行"\|`（**必须加双引号**） | `-->\|第一行<br/>第二行\|`（无引号→解析失败） |
| **Mermaid timeline 图** | `1956 : 事件一 : 事件二`（**冒号分隔多事件**） | `1956 : 事件一<br/>事件二`（Obsidian 不渲染→显示字面 `<br/>`） |
| 表格单元格 | `内容A<br/>内容B` | `内容A\n内容B` |
| callout / 正文段落内联换行 | `说明第一句。<br/>说明第二句。` | `说明第一句。\n说明第二句。` |

> ⚠️ **不同图表类型的 `<br/>` 规则不一样**：
> - **节点标签** `["...<br/>..."]`（方括号）：直接支持 ✓
> - **边标签** `|...|`：**必须加双引号** `|"...<br/>..."|`，否则 `< > /` 致解析失败
> - **timeline**：**不支持** `<br/>`（Obsidian 下显示字面文本），改用冒号 ` : ` 分隔为多个事件
> - 任何位置都只认 `<br/>` 或 `<br>`，**不要写 `<br />`（带空格）**

### 规则 3 — 内容守恒规则：提炼重组，绝不删减

整理 = **提炼 + 重组 + 图解**，不是摘要。源文档里的每一个事实点（定义、步骤、参数、案例、数据、结论、举的每一个例子）都必须在笔记中保留——可以合并同类、改写得更清晰、配图解释，但**不能丢信息**。

- ✅ 允许：把零散段落按主题合并；口语化表述改写得更准确；长流程配 Mermaid；枚举配表格。
- ❌ 禁止：跳过某个小节；把"讲了 5 点"概括成"讲了几点"；删掉案例只留结论；漏掉某张图承载的信息。
- **单文件/单篇输出模式尤其要警惕**：必须**逐节**搭骨架、逐节填充，写完后核对标题数量与原文章节数一致，绝不能写到一半就收尾。

### 规则 4 — Obsidian 实时预览与插件兼容排版

所有路径生成的笔记必须同时在 Obsidian 阅读视图与**编辑视图（Live Preview）**正常渲染，并避开常见插件语法冲突：

- **泛型尖括号必须用反引号包裹**：标题与正文中的类型参数（如 `` `Option<T>` ``、`` `Vec<T>` ``、`` `HashMap<K, V>` ``、`` `for<'a>` ``）严禁裸写，防止 Live Preview 将其误判为未闭合 HTML 标签导致下文排版塌陷。
- **禁止写以 `'='` 或 `'$='` 开头的行内代码**：Dataview 插件默认将 `'='` 前缀的行内代码（如未转义的 `'=='` / `'='` / `'=>'`）解析为行内查询并报 `PARSING FAILED`，统一写成带上下文的形式（如 `` `a == b` ``、`` `(=)` ``、`` `k=v` ``、`` `pat => expr` ``）。
- **围栏代码块顶格且上下留空行**：不在列表项下写 2~3 空格缩进围栏；Callout 内嵌代码块前后须加空 `>` 分隔；行内引用三反引号时外层用四反引号包裹（```` ```` ```rust ```` ````）。

### 规则 5 — Obsidian 单篇体量与渲染预算（防卡顿 / 内存暴涨）

Obsidian 对单篇超长 Markdown（CodeMirror 6 + 几十张 Mermaid SVG + 代码块高亮）的内存开销极高，因此所有路径都要控制单篇体量：

- **舒适区（推荐）**：单篇 `.md` 控制在 **`40–90 KB`**（`≤ 2,500` 行，Mermaid `≤ 8–10` 张，代码块 `≤ 80` 个）。
- **硬拆分红线**：成稿超过 **`120 KB`**（或 `> 3,000` 行 / `> 12` 张 Mermaid）时，**必须**按课程模块或 H2 拆分为多篇并配 `00-索引.md`，切勿把多讲长文硬塞进单篇 200+ KB 文件。
- `check_mermaid.py` 会通过 `[W7]`（体量超限）与 `[W8]`（组件过密）自动提示。

## 共享阶段：判定文档类型（technical / conceptual，仅 docx/pdf/html、mhtml）

docx/pdf/html 与 mhtml 都在解析阶段判定文档类型（docx/pdf/html 见 [extract-docx-pdf.md](reference/extract-docx-pdf.md) A2，html 复用同一逻辑；mhtml 见 [extract-mhtml.md](reference/extract-mhtml.md) B1），决定可视化强度、版本重对齐是否执行（仅 docx/pdf/html 路径）、核查阈值（`verify_content.py --type`）。判定结果必须在输出中显式声明。资料包目录路径（[organize-course-package.md](reference/organize-course-package.md)）跳过此步骤。

## 共享阶段：可视化

按 [reference/visualization.md](reference/visualization.md) 的规则作图：**有方向的拓扑 → Mermaid；无方向的陈列/矩阵 → HTML 卡片；精确查找 → 表格；数学公式 → LaTeX**（LaTeX 规则见 [reference/math-latex.md](reference/math-latex.md)）。

## 共享阶段：写入文件

具体写入方式（分段策略、目录/文件命名规则、frontmatter 结构、输出模板）由各自 reference 文件定义——docx/pdf/html 路径按原文章节结构拆分或单篇合并，mhtml 路径固定为单文章模板，不强行统一成同一种输出风格。

> **Vault 规范优先**：写入目标知识库前，先检查其根目录是否存在 `AGENTS.md` / `CLAUDE.md`。若存在，**优先遵循目标 Vault 的目录布局、frontmatter 字段（如 `created`/`updated`/`cssclasses`）、封闭标签白名单与索引页规则**；仅在无 Vault 规范时回退到各自 reference 文件的默认示例。

## 共享阶段：内容核验（必做）

用 [reference/verification.md](reference/verification.md) 里说明的脚本核验，核验不通过不算完成任务：`check_mermaid.py` 三条路径都要跑；`verify_content.py`、`check_links.py` 仅 docx/pdf/html、mhtml 两组路径需要（资料包目录路径不做深度提炼，不适用）。html 走 `verify_content.py` 的 manifest 分支（传 `extract_html.py` 产出的 `manifest.json`，不要传原始 `.html` 文件，见 [extract-html.md](reference/extract-html.md)）。

## 时效性复查（按需，非日常流程）

用户对**已有笔记**（不论来自哪种源格式）要求核对内容是否与官方最新文档一致时，完整流程见 [reference/freshness-check.md](reference/freshness-check.md)。
