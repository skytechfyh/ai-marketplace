# 极客时间 .mhtml 后置质量核查清单与输出规范 (B6)

本文件配合主流程 [extract-mhtml.md](extract-mhtml.md) 使用，包含 B6 后置质量核查完整命令、12 项核查清单以及输出规范约束。脚本原理解读见 [verification.md](verification.md)。

占位符替换：`<FILE>` = 笔记绝对路径；`<SOURCE_MHTML>` = 原始 `.mhtml` 绝对路径；`<TYPE>` = B1 判定的文档类型（`technical` 或 `conceptual`）；`$SKILL_DIR` = 本 skill 目录绝对路径。

**通过命令行工具执行核查，不要整体回读刚写完的大文件**（全文再次进入上下文叠加原文与图片，极易导致上下文超限）。

## 核查命令序列

```bash
# 核查 1：文件存在且有实质内容（字符数 > 1000）
wc -m "<FILE>"

# 核查 8 & 11：内容完整性机械核查（见 verification.md）
python3 "$SKILL_DIR/scripts/verify_content.py" "<SOURCE_MHTML>" "<FILE>" --type <TYPE>

# 核查 2：Frontmatter 字段（期望输出 5 行，覆盖 title/course/tags/date/source）
grep -E "^(title|course|tags|date|source):" "<FILE>"
# 核查 2b：tags 列表非空（期望输出 ≥ 2，至少 geektime + 1 个领域标签）
awk '/^tags:/{flag=1; next} flag && /^[^[:space:]-]/ {flag=0} flag && /^[[:space:]]*-/{count++} END{print count+0}' "<FILE>"

# 核查 3：章节级标题列表（对照 B1 覆盖清单逐一确认）
grep "^## " "<FILE>"

# 核查 4：可视化块计数与 Mermaid/Obsidian 渲染检查
grep -c '```mermaid' "<FILE>"
grep -c 'mindmap' "<FILE>"
grep -cE 'display:(grid|flex)' "<FILE>"
grep -c '```mindmap' "<FILE>"
python3 "$SKILL_DIR/scripts/check_mermaid.py" "<FILE>"

# 核查 6：思考题（原文有思考题时期望 ≥ 1）
grep -c '\[!QUESTION\]' "<FILE>"

# 核查 7：外部资源污染（三项期望均为 0）
grep -c '!\[\](https://' "<FILE>"
grep -cF '<img src="http' "<FILE>"
grep -c '<style>' "<FILE>"

# 核查 10：mindmap 结构合法性（单 root + 缩进一致；期望输出 OK）
python3 -c "
import re
content = open('<FILE>', encoding='utf-8').read()
blocks = re.findall(r'\`\`\`mermaid\n(.*?)\`\`\`', content, re.DOTALL)
errs = []
for b in blocks:
    lines = [l for l in b.split('\n') if l.strip()]
    if not lines or lines[0].strip() != 'mindmap':
        continue
    body = lines[1:]
    if not body:
        continue
    indents = [len(l) - len(l.lstrip()) for l in body]
    min_indent = min(indents)
    if min_indent == 0:
        errs.append('root 未缩进（与 mindmap 关键字同级）')
    roots = [i for i, ind in enumerate(indents) if ind == min_indent]
    if len(roots) > 1:
        errs.append(f'检测到 {len(roots)} 个 root 层节点（应只有 1 个）: ' + ', '.join(body[i].strip() for i in roots))
print('OK' if not errs else 'MINDMAP ERRORS: ' + ' | '.join(errs))
"

# 核查 5：HTML 卡片块内无空行（期望输出 OK）
python3 -c "
import re
content = open('<FILE>', encoding='utf-8').read()
pattern = re.compile(r'<div[^>]*style=\"[^\"]*display:(grid|flex)[^\"]*\"[^>]*>(.*?)</div>\s*(?=<div|\n##|\n---|\Z)', re.DOTALL)
violations = []
for m in pattern.finditer(content):
    block = m.group(0)
    if re.search(r'\n\s*\n', block):
        violations.append(content[:m.start()].count(chr(10)) + 1)
print('VIOLATIONS at lines:', violations) if violations else print('OK')
"
```

## 12 项核查标准

| # | 核查项 | 通过标准 |
|---|---|---|
| 1 | 文件存在且有实质内容 | 文件可读，字符数 > 1000 |
| 2 | Frontmatter 完整 | 包含 `title` / `course` / `tags` / `date` / `source`；`tags` 至少含 2 项 |
| 3 | 章节级覆盖无遗漏 | 对照 B1 覆盖清单，原文每个有效章节或逻辑主题块在笔记中都有对应节 |
| 4 | 可视化块充分 | ① 至少 2 个可视化块且总结含 1 个 `mindmap`；② Mermaid 无单字母显示标签；③ 有方向图箭头 ≥ 80% 带关系说明；④ 若用 HTML 卡片须遵循 [visualization.md](visualization.md) |
| 5 | HTML 卡片块内无空行 | 容器内不得有 `\n\s*\n`，否则 Obsidian 会用 `<p>` 破坏 grid/flex |
| 6 | 思考题处理正确 | 原文有思考题 → 笔记有 `[!QUESTION]` 与折叠参考答案；原文无 → 自动通过 |
| 7 | 无外部资源污染 | 不含 `![](https://`、`<img src="http`、`<style>` 或外部脚本 |
| 8 | 散文未过度压缩 | `verify_content.py` 输出 `RATIO` 为 **PASS**（technical ≥ 60% / conceptual ≥ 80%） |
| 9 | Mermaid 与 Obsidian 语法通过 | `check_mermaid.py` 0 个 `[ERROR]`（覆盖无 `\n`、edge label 引号、Dataview `'='/'$='`、HTML 后空行、泛型反引号等） |
| 10 | mindmap 结构合法 | 栅栏是 ` ```mermaid `，且核查 10 输出 `OK`（单 root 且缩进一致） |
| 11 | 关键内容元素无丢失 | `verify_content.py` 无 `[MISSING]`/`[FLAG]`；人工复核“N 个 X”均已逐项展开 |
| 12 | HTML 卡片 `</div>` 后有空行 | `check_mermaid.py` `[E5]` 0 报错 |

## 输出清单格式与核查失败处理

```markdown
## 质量核查结果
- [x] 文件存在且有实质内容（xxxx 字符）
- [x] Frontmatter 完整（tags 列表 N 项）
- [x] 章节级覆盖无遗漏（原文章节级 = H1/H2，共 N 个，笔记已覆盖 N 个）
- [x] 可视化块充分（Mermaid N 个 + HTML 卡片 M 个，含 mindmap）
- [x] HTML 卡片块内无空行
- [x] 思考题处理正确
- [x] 无外部资源污染
- [ ] 散文未过度压缩 ⚠️ verify_content.py RATIO=xx.x% < 阈值（type=conceptual/80%），FAIL
- [x] Mermaid 与 Obsidian 语法通过（check_mermaid 0 ERROR）
- [x] mindmap 结构合法（栅栏=mermaid，单 root，缩进一致）
- [x] 关键内容元素无丢失（数字 0 处 MISSING，长枚举 0 处 FLAG）
- [x] HTML 卡片 </div> 后有空行
```

- **1-2 项未通过**：标出 `⚠️`，写明原因并提示可补充之处。
- **3 项及以上未通过**：标出 `❌` 并提示“建议重新处理此文件”，列出全部失败项。
- **完成报告**：核查 checklist 之后，附一段简短报告，包含文章标题 & 课程名、文件完整路径、Mermaid 图表数量及类型、思考题状态。

## 📜 输出规范与约束 (Rules & Constraints)

- **语言**：笔记内容必须使用中文（代码、技术术语、专有名词除外）。
- **准确性**：严禁捏造文章中不存在的概念；路径、配置项名称、环境变量、数字参数等与原文完全一致；保留原文强调性副词/限定语的语气强度。
- **内容深度**：笔记散文满足 `verify_content.py` 阈值，不允许过度压缩导致关键细节丢失。
- **思考题处理**：若文章含"思考题"H2，必须完整保留并附参考答案；无思考题则跳过。
- **示例代码语言偏好**：当原文未指定语言或需要自创示例（思考题参考答案、最佳实践对比等）时，必须使用 **Java** 或 **Python**，**不得使用 Go**（除非原文本身就是 Go 代码或原文讨论 Go 生态特性）。
