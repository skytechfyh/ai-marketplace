#!/usr/bin/env python3
"""
Mermaid + Obsidian 渲染检查（notes-from-docs 版）：扫描笔记 .md，检测 Mermaid 语法错误
和会触发 Obsidian 插件/编辑器误解析的写法，输出 [ERROR] / [WARN] / [OK] 报告。

用法：
    python3 check_mermaid.py <笔记.md 或笔记目录>

检测规则：
    ERROR  — 肯定会导致渲染报错（Mermaid 红框 / Dataview 错误 / 标签吞没 / 块塌陷）
    WARN   — 可能在某些版本/渲染器下失败，建议修正
    OK     — 未发现问题

Mermaid 规则：
    [E1] flowchart/graph **未加引号** 的 edge label 含 <br/> 或 \\n
    [E2] Mermaid 围栏未闭合（缺少结束 ```）
    [E3] 图表类型声明缺失（```mermaid 后第一行不是合法图表类型）
    [W1] mindmap 节点（括号类）含 <br/>
    [W2] 任意节点标签含字面 \\n（应改用 <br/>）
    [W3] 使用了 <br />（带空格）—— Mermaid 只认 <br> 或 <br/>
    [W4] timeline 图含 <br/> —— Obsidian 等渲染下不换行，改用冒号 ` : ` 分隔

Obsidian / Markdown 规则：
    [E4] code 段（反引号 `...` 或 HTML <code>...</code>）以 = 或 $= 开头 → Dataview 误解析
    [E5] </div> 后紧接 > 引用块/callout 但缺少空行
    [E6] 正文裸露泛型尖括号 <T> / List<String>（非代码、非 HTML/SVG 标签、非自动链接）
    [W5] 顶层/列表围栏使用 2~3 个空格缩进（建议 4 空格或顶格另起）
    [W6] callout 内嵌代码块围栏前后缺少空 `>` 分隔行
    [W7] 单篇体量过大（> 120 KB 或 > 3,000 行）—— Obsidian 打开易高内存/卡顿，建议按主题或 H2 拆篇
    [W8] 渲染组件过密（Mermaid > 10 个或代码块 > 100 个）—— 建议拆篇或改用表格/紧凑卡片
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import sys

VALID_DIAGRAM_TYPES = {
    "flowchart", "graph", "sequencediagram", "classdiagram", "statediagram",
    "statediagram-v2", "erdiagram", "gantt", "pie", "mindmap", "timeline",
    "gitgraph", "xychart-beta", "block-beta", "quadrantchart", "sankey-beta",
    "requirementdiagram", "c4context",
}

MAX_NOTE_BYTES = 120 * 1024       # 120 KB
MAX_NOTE_LINES = 3000             # 3,000 lines
MAX_MERMAID_BLOCKS = 10           # per-note Mermaid ceiling
MAX_CODE_BLOCKS = 100             # per-note fenced code block ceiling

EDGE_LABEL_RE = re.compile(r"\|([^|\n]+)\|")
FLOW_TYPES = {"flowchart", "graph"}
MINDMAP_PAREN_NODE_RE = re.compile(r"\(+([^)]+)\)+")

# HTML code 标签：<code>内容</code>
CODE_TAG_RE = re.compile(r"<code>([^<\n]+)</code>", re.IGNORECASE)

# 标准 HTML/SVG 标签白名单（跳过闭合/自闭合/带属性写法，避免 E6 误报）
ALLOWED_HTML_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "circle", "code", "col",
    "colgroup", "dd", "del", "details", "dfn", "div", "dl", "dt", "em",
    "figcaption", "figure", "font", "g", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "i", "iframe", "img", "input", "ins", "kbd", "li", "line", "mark",
    "ol", "p", "path", "polygon", "polyline", "pre", "q", "rect", "ruby",
    "rp", "rt", "s", "samp", "section", "small", "span", "strong", "sub",
    "summary", "sup", "svg", "table", "tbody", "td", "text", "tfoot", "th",
    "thead", "time", "tr", "u", "ul", "var", "wbr",
}

HTML_TAG_RE = re.compile(
    r"</?(?:" + "|".join(sorted(ALLOWED_HTML_TAGS)) + r")(?:\s+[^>\n]*)?/?>",
    re.IGNORECASE,
)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->")
AUTOLINK_RE = re.compile(r"<(?:https?://[^>\s]+|mailto:[^>\s]+|[^<>\s@]+@[^<>\s@]+)>")

# [E6] 裸露泛型尖括号：
# 1) Identifier<T>, pkg.Type<K, V>, for<'a>, WatermarkStrategy.<T>
# 2) Standalone <T>, <K, V>, <'a>
ATTACHED_GENERIC_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*\.)?[A-Za-z_][A-Za-z0-9_]*<([A-Za-z_'?][A-Za-z0-9_,'?:.\s\[\]()*&+-]*)>"
)
STANDALONE_GENERIC_RE = re.compile(
    r"(?<![A-Za-z0-9_/<])<([A-Z](?:[A-Z0-9_]|\s*,\s*[A-Z][A-Za-z0-9_]*)*|'[a-z_][a-z0-9_]*)>"
)

_OPEN_FENCE_RE = re.compile(r"^( *)(`{3,}|~{3,})(.*)$")
_CALLOUT_OPEN_FENCE_RE = re.compile(r"^(\s*(?:>\s*)+)(`{3,}|~{3,})(.*)$")
_CALLOUT_NONEMPTY_RE = re.compile(r"^\s*(?:>\s*)+\S")


def is_flow_diagram(diagram_type: str) -> bool:
    return diagram_type.lower() in FLOW_TYPES


def is_mindmap(diagram_type: str) -> bool:
    return diagram_type.lower() == "mindmap"


def is_timeline(diagram_type: str) -> bool:
    return diagram_type.lower() == "timeline"


# ── CommonMark 行内代码跨度解析 ────────────────────────────────────────────────

def extract_inline_code_spans(line: str) -> list[tuple[int, int, str]]:
    """
    按 CommonMark 规则解析单行内的反引号代码段，返回 [(start, end, content), ...]。
    要求起止反引号长度严格相等；若首尾各有 1 个空格且不全为空格，则按规范各剥离 1 个。
    例如 `` `===` `` 解析结果 content 为 "`===`"（首字符是反引号而非 "="）。
    """
    spans: list[tuple[int, int, str]] = []
    n = len(line)
    i = 0
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        k = 0
        while i + k < n and line[i + k] == "`":
            k += 1
        j = i + k
        matched_end = -1
        p = j
        while p < n:
            if line[p] != "`":
                p += 1
                continue
            m = 0
            while p + m < n and line[p + m] == "`":
                m += 1
            if m == k:
                matched_end = p
                break
            p += m
        if matched_end != -1:
            raw = line[j:matched_end]
            if len(raw) >= 2 and raw.startswith(" ") and raw.endswith(" ") and raw.strip(" ") != "":
                content = raw[1:-1]
            else:
                content = raw
            spans.append((i, matched_end + k, content))
            i = matched_end + k
        else:
            i = j
    return spans


def mask_inline_code(line: str, spans: list[tuple[int, int, str]]) -> str:
    """用空格替换行内代码跨度，避免后续正则扫描反引号内部文本。"""
    if not spans:
        return line
    chars = list(line)
    for start, end, _ in spans:
        for idx in range(start, end):
            chars[idx] = " "
    return "".join(chars)


# ── 提取围栏与 Mermaid 块 ─────────────────────────────────────────────────────

def analyze_fences(md: str, rel: str = "") -> tuple[set[int], list[tuple[str, str, int, str]]]:
    """
    扫描全文围栏代码块（顶层围栏 + callout 内嵌 > ``` 围栏）。
    返回:
        fenced_lines: 1-based 行号集合（所有处于围栏内的行，含起止行）
        warnings: [("WARN", "W5"|"W6", lineno, msg), ...]
    """
    lines = md.splitlines()
    fenced_lines: set[int] = set()
    warnings: list[tuple[str, str, int, str]] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    is_callout_fence = False

    for i, line in enumerate(lines):
        lineno = i + 1
        if in_fence:
            fenced_lines.add(lineno)
            if is_callout_fence:
                cm_close = re.match(
                    rf"^\s*(?:>\s*)+({re.escape(fence_char)}{{{fence_len},}})\s*$",
                    line,
                )
                if cm_close:
                    if i + 1 < len(lines) and _CALLOUT_NONEMPTY_RE.match(lines[i + 1]):
                        warnings.append((
                            "WARN", "W6", lineno,
                            f"{rel}:{lineno} — callout 内嵌代码块下方缺少空 '>' 分隔行: {lines[i + 1].strip()[:60]}",
                        ))
                    in_fence = False
            else:
                # 顶层围栏结束：允许前导 0-3 空格（或与 W5 一致的窄缩进）
                m_close = re.match(
                    rf"^\s*({re.escape(fence_char)}{{{fence_len},}})\s*$",
                    line,
                )
                if m_close and not line.lstrip().startswith(">"):
                    in_fence = False
            continue

        # 先尝试 callout 内嵌围栏 `> ```...`
        cm_open = _CALLOUT_OPEN_FENCE_RE.match(line)
        if cm_open:
            marker = cm_open.group(2)
            fence_char = marker[0]
            fence_len = len(marker)
            is_callout_fence = True
            in_fence = True
            fenced_lines.add(lineno)
            if i - 1 >= 0 and _CALLOUT_NONEMPTY_RE.match(lines[i - 1]):
                warnings.append((
                    "WARN", "W6", lineno,
                    f"{rel}:{lineno} — callout 内嵌代码块上方缺少空 '>' 分隔行: {lines[i - 1].strip()[:60]}",
                ))
            continue

        # 再尝试普通围栏（0~3 空格为顶格围栏，4~8 空格兼容列表内嵌套围栏；2~3 空格报 W5）
        m_open = _OPEN_FENCE_RE.match(line)
        if m_open:
            indent = len(m_open.group(1))
            if indent <= 8:
                marker = m_open.group(2)
                fence_char = marker[0]
                fence_len = len(marker)
                is_callout_fence = False
                in_fence = True
                fenced_lines.add(lineno)
                if indent in (2, 3):
                    warnings.append((
                        "WARN", "W5", lineno,
                        f"{rel}:{lineno} — 代码围栏使用 {indent} 空格缩进（建议顶格或使用 4 空格缩进）: {line.strip()}",
                    ))

    return fenced_lines, warnings


def extract_fenced_ranges(md: str) -> list[tuple[int, int]]:
    """返回所有已闭合顶层/callout 围栏的 0-based 行号范围 [(start, end), ...]。"""
    ranges: list[tuple[int, int]] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        cm_open = _CALLOUT_OPEN_FENCE_RE.match(line)
        m_open = None if cm_open else _OPEN_FENCE_RE.match(line)
        if cm_open:
            fence_char = cm_open.group(2)[0]
            fence_len = len(cm_open.group(2))
            start = i
            i += 1
            while i < len(lines):
                if re.match(rf"^\s*(?:>\s*)+{re.escape(fence_char)}{{{fence_len},}}\s*$", lines[i]):
                    ranges.append((start, i))
                    i += 1
                    break
                i += 1
        elif m_open and len(m_open.group(1)) <= 8:
            fence_char = m_open.group(2)[0]
            fence_len = len(m_open.group(2))
            start = i
            i += 1
            while i < len(lines):
                if (
                    not lines[i].lstrip().startswith(">")
                    and re.match(rf"^\s*{re.escape(fence_char)}{{{fence_len},}}\s*$", lines[i])
                ):
                    ranges.append((start, i))
                    i += 1
                    break
                i += 1
        else:
            i += 1
    return ranges


def extract_mermaid_blocks(md: str):
    """
    提取所有顶层 mermaid 代码块（自动忽略嵌套在其他代码块如 ```markdown 内的示例）。
    返回 [(start_line, content_lines, closed), ...]，start_line 为 1-based。
    """
    blocks = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        m_open = _OPEN_FENCE_RE.match(lines[i])
        if not m_open or len(m_open.group(1)) > 8:
            i += 1
            continue

        fence_char = m_open.group(2)[0]
        fence_len = len(m_open.group(2))
        info = m_open.group(3).strip().lower()
        start_line = i + 1
        i += 1
        content = []
        closed = False
        while i < len(lines):
            close_m = re.match(
                rf"^\s*({re.escape(fence_char)}{{{fence_len},}})\s*$",
                lines[i],
            )
            if close_m and not lines[i].lstrip().startswith(">"):
                closed = True
                i += 1
                break
            content.append(lines[i])
            i += 1

        if info == "mermaid":
            blocks.append((start_line, content, closed))
    return blocks


# ── 检查 Mermaid 块 ───────────────────────────────────────────────────────────

def check_mermaid_block(start_line: int, content_lines: list, closed: bool, filepath: str):
    issues = []
    rel = os.path.basename(filepath)

    if not closed:
        issues.append((
            "ERROR", "E2", start_line,
            f"{rel}:{start_line} — mermaid 围栏未闭合（缺少结束 ```）",
        ))
        return issues

    if not content_lines:
        return issues

    first = content_lines[0].strip().lower()
    diagram_type = first.split()[0] if first.split() else ""

    if diagram_type not in VALID_DIAGRAM_TYPES:
        issues.append((
            "ERROR", "E3", start_line,
            f"{rel}:{start_line} — 图表类型 '{diagram_type}' 不合法（应为 flowchart/mindmap/… 等）",
        ))

    for idx, line in enumerate(content_lines[1:], start=start_line + 2):
        if is_flow_diagram(diagram_type):
            for m in EDGE_LABEL_RE.finditer(line):
                label = m.group(1).strip()
                quoted = label.startswith('"') and label.endswith('"')
                if not quoted and ("<br" in label.lower() or "\\n" in label):
                    issues.append((
                        "ERROR", "E1", idx,
                        f"{rel}:{idx} — 未加引号的 edge label 含 <br/>/\\n（请加双引号 |\"...\"|）: {line.strip()}",
                    ))
                    break

        if is_mindmap(diagram_type):
            for m in MINDMAP_PAREN_NODE_RE.finditer(line):
                if "<br" in m.group(1).lower():
                    issues.append((
                        "WARN", "W1", idx,
                        f"{rel}:{idx} — mindmap (( )) 节点含 <br/>（多数渲染器可用，个别不渲染；如遇问题改单行或 markdown 字符串）: {line.strip()}",
                    ))
                    break

        if is_timeline(diagram_type) and "<br" in line.lower():
            issues.append((
                "WARN", "W4", idx,
                f"{rel}:{idx} — timeline 含 <br/>（Obsidian 下不渲染，会显示字面 <br/>；改用冒号 ` : ` 分隔为多个事件）: {line.strip()}",
            ))

        if r"\n" in line:
            issues.append((
                "WARN", "W2", idx,
                f"{rel}:{idx} — 节点含字面 \\n（应改用 <br/>）: {line.strip()}",
            ))

        if "<br />" in line:
            issues.append((
                "WARN", "W3", idx,
                f"{rel}:{idx} — 使用了 <br />（带空格），Mermaid 只认 <br> 或 <br/>: {line.strip()}",
            ))

    return issues


# ── 检查 HTML 块与 Markdown 切换 ─────────────────────────────────────────────

def check_html_div_quote_gap(md: str, filepath: str, fenced_lines: set[int]) -> list:
    """检测 </div> 后紧接 > 引用块但缺少空行 [E5]。"""
    issues = []
    rel = os.path.basename(filepath)
    lines = md.splitlines()

    for i in range(len(lines) - 1):
        lineno = i + 1
        if lineno in fenced_lines:
            continue
        if not lines[i].rstrip().endswith("</div>"):
            continue
        next_line = lines[i + 1]
        if next_line.strip().startswith(">"):
            next_lineno = i + 2
            issues.append((
                "ERROR", "E5", next_lineno,
                f"{rel}:{next_lineno} — </div> 后缺少空行直接跟 > 引用块"
                f"（Obsidian 停留在 HTML 模式，callout/引用块显示为纯文本）"
                f": {next_line.strip()[:60]}",
            ))
    return issues


# ── 检查 Obsidian 插件与编辑器兼容问题 ────────────────────────────────────────

def _strip_safe_angle_constructs(masked_line: str) -> str:
    cleaned = HTML_COMMENT_RE.sub(" ", masked_line)
    cleaned = AUTOLINK_RE.sub(" ", cleaned)
    cleaned = HTML_TAG_RE.sub(" ", cleaned)
    return cleaned


def check_obsidian_issues(
    md: str,
    filepath: str,
    fenced_lines: set[int] | None = None,
) -> list:
    """检测 Dataview inline query [E4] 与裸露泛型尖括号 [E6]。"""
    issues = []
    rel = os.path.basename(filepath)
    lines = md.splitlines()

    if fenced_lines is None:
        fenced_lines, _ = analyze_fences(md, rel)

    for i, line in enumerate(lines):
        lineno = i + 1
        if lineno in fenced_lines:
            continue

        spans = extract_inline_code_spans(line)
        for _, _, content in spans:
            stripped_c = content.lstrip()
            if stripped_c.startswith(("=", "$=")):
                issues.append((
                    "ERROR", "E4", lineno,
                    f"{rel}:{lineno} — 反引号代码段以 '=' 或 '$=' 开头，会被 Dataview 当作 inline query 解析: `{content}`",
                ))

        # 在屏蔽掉所有反引号代码段后的文本上检查 <code>...</code> 与裸泛型 [E6]
        masked = mask_inline_code(line, spans)
        for m in CODE_TAG_RE.finditer(masked):
            content = m.group(1)
            if content.lstrip().startswith(("=", "$=")):
                issues.append((
                    "ERROR", "E4", lineno,
                    f"{rel}:{lineno} — <code> 段以 '=' 或 '$=' 开头，同样会被 Dataview 解析（<code> 绕不过）: <code>{content}</code>",
                ))

        cleaned_for_e6 = _strip_safe_angle_constructs(masked)
        generic_hits: list[str] = []
        for gm in ATTACHED_GENERIC_RE.finditer(cleaned_for_e6):
            generic_hits.append(gm.group(0))
        if not generic_hits:
            for gm in STANDALONE_GENERIC_RE.finditer(cleaned_for_e6):
                generic_hits.append(gm.group(0))
        if generic_hits:
            issues.append((
                "ERROR", "E6", lineno,
                f"{rel}:{lineno} — 正文出现裸露泛型尖括号（未用反引号包裹，Obsidian Live Preview 会误吞内容）: {generic_hits[0]}",
            ))

    return issues


def check_note_budget(
    md: str,
    filepath: str,
    mermaid_count: int,
    fenced_block_count: int,
) -> list:
    """检测单篇体量 [W7] 与渲染组件密度 [W8]，避免 Obsidian 高内存/卡顿。"""
    issues = []
    rel = os.path.basename(filepath)
    size_bytes = len(md.encode("utf-8"))
    line_count = len(md.splitlines())

    if size_bytes > MAX_NOTE_BYTES or line_count > MAX_NOTE_LINES:
        issues.append((
            "WARN", "W7", 0,
            f"{rel} — 单篇体量过大（{size_bytes / 1024:.1f} KB，{line_count} 行；建议 ≤ {MAX_NOTE_BYTES // 1024} KB 且 ≤ {MAX_NOTE_LINES} 行），Obsidian 打开易高内存/卡顿，建议按主题或 H2 拆分为多篇并配 00-索引.md",
        ))
    if mermaid_count > MAX_MERMAID_BLOCKS or fenced_block_count > MAX_CODE_BLOCKS:
        issues.append((
            "WARN", "W8", 0,
            f"{rel} — 渲染组件过密（Mermaid {mermaid_count} 个 / 代码块 {fenced_block_count} 个；建议 Mermaid ≤ {MAX_MERMAID_BLOCKS}、代码块 ≤ {MAX_CODE_BLOCKS}），建议拆篇或将简单对比/清单改为表格/紧凑 HTML 卡片",
        ))
    return issues


# ── 文件级入口 ─────────────────────────────────────────────────────────────────

def check_file(filepath: str) -> list:
    try:
        with open(filepath, encoding="utf-8") as f:
            md = f.read()
    except OSError as e:
        return [("ERROR", "IO", 0, f"{filepath}: 无法读取 — {e}")]

    rel = os.path.basename(filepath)
    fenced_lines, fence_warns = analyze_fences(md, rel)
    fenced_ranges = extract_fenced_ranges(md)
    mermaid_blocks = extract_mermaid_blocks(md)

    issues = []
    for start_line, content_lines, closed in mermaid_blocks:
        issues.extend(check_mermaid_block(start_line, content_lines, closed, filepath))
    issues.extend(check_obsidian_issues(md, filepath, fenced_lines=fenced_lines))
    issues.extend(check_html_div_quote_gap(md, filepath, fenced_lines))
    issues.extend(fence_warns)
    issues.extend(check_note_budget(md, filepath, len(mermaid_blocks), len(fenced_ranges)))
    return issues


def check_path(path: str) -> list:
    if os.path.isfile(path):
        return check_file(path)
    if os.path.isdir(path):
        issues = []
        for f in sorted(glob.glob(os.path.join(path, "**", "*.md"), recursive=True)):
            issues.extend(check_file(f))
        return issues
    return [("ERROR", "IO", 0, f"路径不存在: {path}")]


# ── 主程序 ─────────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description="Mermaid + Obsidian 渲染检查 (notes-from-docs)")
    ap.add_argument("note", help="笔记 .md 路径或目录")
    args = ap.parse_args()

    issues = check_path(args.note)
    errors = [i for i in issues if i[0] == "ERROR"]
    warns = [i for i in issues if i[0] == "WARN"]

    print("=== Mermaid + Obsidian 渲染检查 ===")
    if not issues:
        print("✅ 未发现渲染问题")
        return 0

    for level, code, line, msg in issues:
        print(f"  [{level} {code}]  {msg}")

    print()
    print(f"合计: {len(errors)} 个 ERROR，{len(warns)} 个 WARN")
    if errors:
        print("⚠️  存在 ERROR，请修复后重新运行。")
        print()
        print("常见修复方法:")
        print("  [E1] 给 edge label 加双引号：把 |text<br/>more| 改为 |\"text<br/>more\"|")
        print("  [E2] 补上结束 ``` 围栏")
        print("  [E3] 首行写合法图表类型：flowchart TD / mindmap / sequenceDiagram 等")
        print("  [E4] code 段不能以 = 或 $= 开头（<code> 也不行）。三种修法：")
        print("       ① 改括号/上下文开头：(===) 或 k=v")
        print("       ② 把 = 移到 code 外：= `a / b`")
        print("       ③ Dataview Inline Query Prefix 改为 dv=")
        print("  [E5] 在 </div> 与 > 引用块/callout 之间插入一个空行")
        print("  [E6] 泛型尖括号必须用反引号包裹：如 `Option<T>`、`HashMap<K, V>`")
        print("  [W1] mindmap 括号节点改为方括号 [text<br/>more] 或纯文本")
        print("  [W4] timeline 改用冒号分隔：period : 事件1 : 事件2")
        print("  [W5] 代码围栏改用 0 或 4 空格缩进")
        print("  [W6] callout 内嵌代码块围栏前后插入空 `>` 分隔行")
        print("  [W7] 单篇体量过大（> 120 KB 或 > 3,000 行）：按主题或 H2 拆分为多篇并配 00-索引.md")
        print("  [W8] 渲染组件过密（Mermaid > 10 或代码块 > 100）：拆篇或改用表格/紧凑 HTML 卡片")
        return 1

    print("（WARN 多数不致命，但 W2/W4/W6 影响展示，W7/W8 提示单篇体量/渲染过载，建议按需拆分）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
