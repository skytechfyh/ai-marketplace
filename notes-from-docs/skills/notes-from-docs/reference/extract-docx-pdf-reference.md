# .docx / .doc / .pdf 补充参考（参数、Schema 与写作规范）

本文件配合主流程 [extract-docx-pdf.md](extract-docx-pdf.md) 按需查阅，包含 CLI 参数详解、分章逻辑、边界兼容、提取 JSON Schema、索引模板、版本重基线对照范式与代码块标准。

## Arguments (extract_docx.py)

| Arg | Default | Description |
|---|---|---|
| `doc_path` | — | `.docx` / `.doc` / `.pdf` 绝对路径 |
| `--output-dir` | `/tmp/doc_notes_<name>` | 覆盖提取输出目录 |
| `--max-img-px` | 2000 | 超过此边长的图片等比缩放 |
| `--split-level` | `auto` | 章节拆分层级：`auto` / `2` / `3` |
| `--no-split` | off | 全部内容写入单个 `chapter_01.json`。**仅限总 section ≤ 90 的小文档**；它只影响提取分块，与成稿是否单篇 md 无关（超过 90 时脚本打 `[WARN]`）。 |
| `--min-sections` | 15 | 小于此规模的同级子章自动合并（0 禁用） |

## Arguments (extract_batch.py — A0b)

| Arg | Default | Description |
|---|---|---|
| `paths` | — | 目录路径（glob 扫描）**或**显式文件列表（按给定顺序合并） |
| `--pattern` | 匹配 `.pdf`/`.docx`/`.doc`/`.html`/`.htm` | Glob 过滤模式（仅目录模式） |
| `--list` | off | 列出自然排序后的文件序号与单文件体积（KB），不执行提取 |
| `--slice` | — | 目录模式下按 1-based 闭区间切片提取（如 `1-4`），配合 `--list` 分批控制体量 |
| `--title` | 目录名 / 首个文件主干名 | 合并后文档标题 |
| `--title-from` | `filename` | 每个文件的 H2 章节标题来源：`filename`（默认）/ `heading`（用文档内 H1）/ `auto`（文件名含"第N节/讲/课"时用文件名，否则用 H1） |
| `--output-dir` | `/tmp/doc_notes_<title>` | 覆盖提取输出目录 |
| `--max-img-px` | 2000 | 同 `extract_docx.py` |
| `--split-level` | `auto` | 同 `extract_docx.py` |
| `--no-split` | off | 同 `extract_docx.py` |
| `--min-sections` | 15 | 同 `extract_docx.py` |

输出的 `manifest.json` / `chapter_NN.json` 与 `extract_docx.py` 单文件模式**同构**——每个源文件是一个 H2 章节，其余字段/结构完全一致，因此 A1 之后的流程无需区分来源。

## How chapters are split (one file per top-level chapter)

**默认（推荐）：按 H2 每章一个 `chapter_NN.json`。** 文档的 `1.` `2.` `3.` 标题是天然单元，典型文档只产出几个分块文件；缺少 H2 时自动回退到 H1 或 H3。这些只是**中间处理分块**——中小体量成稿仍是单篇 `.md`（A6 逐章填入同一个文件），仅在成稿超过 120 KB（A6d，或 `> 3,000` 行 / `> 12` 张 Mermaid）或超大型参考手册时拆分成多篇。

**`--no-split`：全部内容放进一个 `chapter_01.json`。** 仅适用于总 section ≤ 90 的小文档；大文档使用它会违反全局规则 1（脚本打 `[WARN]`）。

> **大章节不强制自动再拆**：超时限制的是单次写入/编辑，而不是文件大小。大章节（如 256 个 section）通过 **骨架 → 逐个 `###` 编辑填充** 安全完成；只有确实不便处理时，才改用 `--split-level 3` 重跑提取。

- `--no-split` — 单个 chunk 文件（仅小文档）。
- `--split-level 2`（默认 auto） / `3` — 强制更粗或更细的拆分。
- `--min-sections 15` — 按 H3 拆分时合并过小的同父章节（携带 `headings` 列表，如 `1.1` `1.2` `1.3`），避免碎片化小文件。

一个 `section` 指一条 heading / paragraph / code / list_item / table / image（不是字数），跨 chapter 内容完全守恒，不丢不重。

## Batch processing

按「单篇独立成笔记」还是「整批合为一篇」选择不同工具：

- **每文件一篇笔记**（主题相互独立）：循环调用 `extract_docx.py`：

    ```bash
    for f in "/path/to/资料"/*.docx; do
      [[ "$f" == *"(1).docx" ]] && continue   # 跳过重复副本
      python3 "$SKILL_DIR/scripts/extract_docx.py" "$f"
    done
    ```

- **整批合并为一篇笔记**（同一门课多讲讲义）：使用 `extract_batch.py`（见 A0b）。

## Edge cases & compatibility

| 情况 | 处理方式 |
|---|---|
| `.doc`（旧二进制格式） | macOS 通过 `textutil` 自动转 `.docx`；否则提示用户转换 |
| 单格表格内代码（常见培训讲义格式） | 自动识别为 `code` 块，并从首行映射 fence 语言 |
| 等宽字体段落代码 | 通过字体名识别为 `code` 块 |
| 无字号层级标题（纯编号结构） | 回退按 `1.`/`1.1` 编号深度识别标题层级 |
| 完全无 H2 章节 | 按 H1 → H3 回退；均无则输出单章（并警告） |
| 超大章节（>90 sections） | `auto` 模式下沉到 H3 保证可分块处理 |
| 图片 > 2000px | 上传及视觉分析前自动等比缩放 |
| 重复图片 | 按内容 md5 去重，仅上传一次 |
| PDF 散文碎片化 | 按文本块而非 span 合并，具备 CJK 断行拼接处理 |
| PDF 栏位/图层错乱 | `sort=True` 按从上到下、从左到右阅读序重排 |
| PDF 等宽代码列表（如 Menlo） | 保留换行缩进生成 `code` 块，跨行 CJK 注释与断块自动接回 |
| 以等宽术语开头的普通正文 | 若引号/注释外含中文标点，保留为 `paragraph` |
| PDF 康熙部首（`"⼯"` U+2F2F） | 提取时折回常规汉字；`verify_content.py` 两侧同步归一 |
| 版面/表格截断文本（`{"msgtype":"text","`） | 标 `truncated: true` 并打印到 stderr → 按 A6b 规则披露 |
| 表格单元格内嵌图 | 正常提取为独立图片，不丢失 |
| 仅存在于截图里的代码 | `ocr_image.py` 生成基线 + 视觉核对纠偏还原代码块 |
| 扫描版 PDF（无文字层） | `extract_docx.py` 产出很少 section；改对整页图跑 `ocr_image.py` |
| PDF 页码（`"2 / 10"`） | 提取时自动过滤 |
| ≥3 页重复的页眉/页脚 | 仅保留首次出现，其余按水印噪音过滤 |
| 标签墙/工具清单页（≥3 条无标点短块） | 归类为 `list_item`，防止验证阶段按散文段落误拆分 |
| 多份关联讲义/课前资料 | 用 `extract_batch.py`（A0b）合并为单份 manifest（勿加 `--no-split`） |
| 官方文档抓取受阻 | 走 A5 降级链（同站其它入口/注册表 JSON → `curl` → 搜版本号）；均失败则文首加 `[!WARNING]` |
| 目标目录已存在系列笔记（`01-…`） | 对齐系列命名与 frontmatter（A1），并在前一篇补入链（A7a′） |

## Extracted JSON Schema

`extract_docx.py`（及 `extract_html.py`/`extract_batch.py`）产出全量 `manifest.json` 和按章拆分的 `chapter_NN.json`。每条 `section` 的字段与成稿渲染对应关系如下：

| `type` | Fields | Render as |
|---|---|---|
| `heading` | `level` (1-4), `text` | `#`/`##`/`###`/`####` |
| `paragraph` | `text` | 按主题组织的散文段落 |
| `code` | `lang`, `text` (newlines preserved) | ` ```lang ` 代码块 |
| `list_item` | `ordered` (bool), `level` (indent), `text` | `-` 或 `1.` 缩进列表 |
| `table` | `rows`, `cols`, `markdown` | 原样输出 `markdown` 表格 |
| `quote` | `text` | `> [!NOTE]` 引用块 |
| `image` | `image_file`, `width`, `height`, `caption`, `duplicate?` | 按 A4 视觉决策处理 |

`chapter_NN.json` 还包含：`index`、`heading`、`parent`（面包屑）、`section_count` 以及 `headings`（合并进本文件的标题列表）。若 `headings` 含多个条目，文件名可取 `parent` 加标题范围（如 `01-Flink入门概念.md`）。

## Code Language Mapping (single-cell table first line → fence)

映射表：`Shell/Bash/sh→bash` · `YAML/yml→yaml` · `Plain Text/text→text` · `SQL/MySQL/FlinkSQL→sql` · `Java→java` · `Scala→scala` · `Python→python` · `JSON→json` · `XML→xml` · `Properties/conf→properties/ini` · `Dockerfile→dockerfile`。未标语言的代码块默认落为 ` ```text `，写作时若能从正文明确判断真实语言，应**主动修正语言标注**。

## Index File (`00-索引.md`) Template

```markdown
---
title: "[doc title] · 索引"
tags: [type/index, tech/big-data]   # 若目标 Vault 有 AGENTS.md，以其封闭标签白名单为准
created: <date>
updated: <date>
cssclasses: [moc]
---

# [doc title]

> [!INFO] 版本说明
> 本笔记以**当前最新稳定版 A.B** 为讲解主线（概念/API/配置/术语/推荐做法均为新版），原文档基于 X.Y；旧版差异以折叠的 [!WARNING] 迁移提示标注。

## 章节导航

1. [[01-离线批计算与流式计算]] — 批 vs 流的本质区别
2. [[02-Flink基本概念]] — 分布式有状态流处理框架

## 学习路径总览

> 📊 章节进阶链路（无方向陈列改用 HTML 卡片，避免 ROOT 树形扇出）

```mermaid
flowchart LR
  A["01 离线与流式认知"] -->|夯实概念| B["02 Flink 核心架构"] -->|上手编码| C["03 DataStream 编程"]
```
```

## Version Re-baseline Patterns (latest-first)

**核心原则**：正文以**当前最新稳定版**为主叙事线（概念、术语、API、配置、推荐做法均为新版）；旧版只在确有迁移必要时退居次要提示。不写“原来这样 → 现在改了”，而是直接写“（新版）这样做”。

**❌ Old-anchored（错误示范）：**
```markdown
### 生成 Watermark
旧版用 `BoundedOutOfOrdernessTimestampExtractor` 来分配时间戳……（大段讲旧 API）
> [!WARNING] 该类在新版已移除，请改用 WatermarkStrategy。
```

**✅ Latest-first（正确示范）：**
```markdown
### 生成 Watermark
通过 `WatermarkStrategy.forBoundedOutOfOrderness(...)` 提取事件时间并生成 Watermark：
```java
stream.assignTimestampsAndWatermarks(
    WatermarkStrategy.<T>forBoundedOutOfOrderness(Duration.ofSeconds(5))
        .withTimestampAssigner((e, ts) -> e.eventTime));
```
> [!WARNING]- 旧版（1.x）写法
> 1.x 用 `BoundedOutOfOrdernessTimestampExtractor`（继承抽象类、重写 `extractTimestamp`）。
> 自 1.11 起被 `WatermarkStrategy` 取代、并在 2.0 移除——遇到旧代码时按上面的新写法迁移即可。
```

**latest-first 模式下的 Callout 分工：**

```markdown
> [!WARNING]- 旧版（X.Y）写法
> 旧 API/机制是什么、从哪个版本起被取代、迁移到新写法的要点。（折叠，作为迁移参考）

> [!INFO] 新特性（A.B+）
> 原文档没有、但新版新增且与本节相关的能力，简述用途。

> [!TIP] 推荐做法
> 当"能跑的最简新 API"与"官方推荐做法"不同时，点明生产环境推荐怎么做。
```

> 术语也要同步更新：新版重命名了配置项、模块名或角色名时，正文一律使用新名，旧名只在迁移提示里交代一次（“旧称 X，现称 Y”）。

## Code Block Standards

- 必须标注语言：` ```java ` ` ```python ` ` ```yaml ` ` ```sql `
- 每个代码块上方加 `**📄 场景描述**`
- 关键行加行尾注释 `// ← 说明` 或 `# ← 说明`
- 超过 25 行的代码块用 `// --- 分段标题 ---` 分段
- 自创对照示例优先用 Java 或 Python（避免无故使用 Go）

### Code from screenshots (OCR + vision)

当代码只存在于截图里时，`ocr_image.py` 产出文本基线（`ocr_text.json`），但**绝不能原样粘贴 OCR 输出**——Apple Vision OCR 在以下细节上常出错：
- 缩进（会丢失前导空格）→ 对照原图恢复缩进
- `{ } ( ) ; →` 与引号 → 逐个对照原图核对
- `l`/`1`/`I`、`O`/`0`、`;`/`:` 混淆 → 结合上下文修正
- 中文注释里的全角/半角标点混用

标准流程：读取 `ocr_text.json[file].text` 作草稿骨架，同时用图像读取能力核对原图，输出**纠偏后的**代码块。若 `code_score` 较高但原图实际是工具栏/菜单等 UI 界面，按 UI 截图处理（嵌入 + `[!INFO]`）。

## Code Language Conversion (Scala/Kotlin → Java + Python)

- **Scala / Kotlin → Java**：源文档代码块为 `scala`、`scala/java` 或 `kotlin` 时，主代码块改写为基于 **A5 re-baseline map 最新 API** 的 Java 等价实现（先 re-baseline，再转语言），原 Scala/Kotlin 代码放入折叠 `> [!NOTE]- Scala 原版`（内嵌围栏前加空 `>` 行）。
- **Java / Scala / Kotlin → Python 补充**：每个 ≥3 行的实质性代码块后紧跟折叠 `> [!TIP]- Python 等价实现`，同样采用当前最新稳定版 Python SDK（`pyflink` / `pyspark` / `kafka-python` 等）推荐写法并经官方文档核对。单行 CLI、纯配置（YAML/JSON/XML/Properties）、`bash`/`shell`/`sql`/`text` 或不足 3 行的片段跳过；Python 块不替换主代码块。

## Splitting Oversized Single-File Output (> 120 KB)

当单篇输出大于 122,880 字节（120 KB）或超过 3,000 行 / 12 张 Mermaid 时，无需重跑提取：

1. 将单一 MD 重命名为 `_draft.md` 备份。
2. 同目录按课程模块或 H2 章节拆建 `01-xxx.md`、`02-xxx.md` …（每篇建议 `40–90 KB`），保留相同 frontmatter 与文末 `[!QUESTION]/[!SUCCESS]` 结构，并同步更新内部引用与互链。
3. 删除 `_draft.md`，补写 `00-索引.md` 链接所有章节。
