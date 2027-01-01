#!/usr/bin/env python3
"""试卷 MD → PDF（Chrome 无头打印）。

MD 里可用 {{指令}}（见 directives.py）。流程：展开指令 → markdown → 套 print.css → Chrome 打印。
用法：python3 render_pdf.py 试卷.md [-o 试卷.pdf] [--html-only]
"""
from __future__ import annotations

import argparse
import base64
import html
import importlib.util
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import directives  # noqa: E402

CSS = Path(__file__).resolve().parent.parent / "assets" / "print.css"

# Chrome/Chromium/Edge 候选路径（macOS 优先，含 Linux 常见路径）
_CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]


def find_chrome(override: str | None = None) -> str:
    """查找可用的 Chrome/Chromium/Edge；优先 --chrome 参数 > CHROME_PATH 环境变量 > 自动检测。"""
    candidates = []
    if override:
        candidates.append(override)
    env_path = os.environ.get("CHROME_PATH")
    if env_path:
        candidates.append(env_path)
    candidates.extend(_CHROME_CANDIDATES)
    for c in candidates:
        if c and Path(c).exists():
            return c
    return ""


_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_IMG_SRC_RE = re.compile(r'(\bsrc=)(["\'])([^"\']+)\2', re.IGNORECASE)
_SVG_VIEWBOX_RE = re.compile(
    r"""\bviewBox\s*=\s*["']\s*[-+]?\d*\.?\d+[\s,]+[-+]?\d*\.?\d+[\s,]+(\d*\.?\d+)[\s,]+(\d*\.?\d+)\s*["']""",
    re.IGNORECASE,
)
_AUTO_STRIP_RATIO = 3.2
_MAX_INLINE_IMG_BYTES = 8 * 1024 * 1024


def _read_image_dimensions(path: Path) -> tuple[int, int] | None:
    """读取本地图片像素/视口宽高（PNG/SVG 零依赖，其它格式按需使用 Pillow）。"""
    ext = path.suffix.lower()
    try:
        if ext == ".png":
            with path.open("rb") as f:
                header = f.read(24)
            if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
                w, h = struct.unpack(">II", header[16:24])
                if w > 0 and h > 0:
                    return (w, h)
            return None
        if ext == ".svg":
            head = path.read_text(encoding="utf-8", errors="ignore")[:2048]
            m = _SVG_VIEWBOX_RE.search(head)
            if m:
                w, h = float(m.group(1)), float(m.group(2))
                if w > 0 and h > 0:
                    return (max(1, int(round(w))), max(1, int(round(h))))
            return None
        if ext in {".jpg", ".jpeg", ".webp", ".gif"}:
            try:
                from PIL import Image, ImageOps

                with Image.open(path) as img:
                    img = ImageOps.exif_transpose(img)
                    w, h = img.size
                    if w > 0 and h > 0:
                        return (w, h)
            except ImportError:
                return None
    except OSError:
        return None
    return None


def _inline_local_images(html_text: str, base_dir: Path | None, *, strict: bool = False) -> str:
    """将本地图片 src 转为 base64 data URI（>8MB 时转为 file://），并标记宽矮条形图以便限幅。"""
    missing: list[str] = []

    def _replace_tag(tm: re.Match) -> str:
        tag = tm.group(0)
        is_strip = False

        def _replace_src(m: re.Match) -> str:
            nonlocal is_strip
            prefix, quote, raw_src = m.group(1), m.group(2), m.group(3)
            src_unesc = html.unescape(raw_src).strip()
            lower = src_unesc.lower()
            if lower.startswith(("http://", "https://", "data:", "file://")):
                return m.group(0)
            decoded = unquote(src_unesc)
            candidate = Path(decoded)
            if not candidate.is_absolute():
                candidate = (base_dir / candidate) if base_dir is not None else candidate
            try:
                resolved = candidate.resolve()
            except OSError:
                missing.append(raw_src)
                return m.group(0)
            if not resolved.is_file() or resolved.stat().st_size == 0:
                missing.append(raw_src)
                return m.group(0)
            dims = _read_image_dimensions(resolved)
            if dims is not None and dims[1] > 0 and (dims[0] / dims[1]) >= _AUTO_STRIP_RATIO:
                is_strip = True
            if resolved.stat().st_size <= _MAX_INLINE_IMG_BYTES:
                mime = _MIME_TYPES.get(resolved.suffix.lower(), "application/octet-stream")
                b64 = base64.b64encode(resolved.read_bytes()).decode("ascii")
                return f"{prefix}{quote}data:{mime};base64,{b64}{quote}"
            return f"{prefix}{quote}{resolved.as_uri()}{quote}"

        new_tag = _IMG_SRC_RE.sub(_replace_src, tag, count=1)
        if is_strip and 'data-auto-strip=' not in new_tag:
            new_tag = re.sub(r"(\s*/?)>$", r' data-auto-strip="1"\1>', new_tag)
        return new_tag

    out = _IMG_TAG_RE.sub(_replace_tag, html_text)
    if missing:
        msg = f"发现缺失或为空的本地配图：{', '.join(missing)}"
        if strict:
            raise ValueError(msg)
        print(f"WARN: {msg}", file=sys.stderr)
    return out


_PROTECTED_HTML_RE = re.compile(
    r"(<(?:svg|code|pre|table|style|script)\b[^>]*>.*?</(?:svg|code|pre|table|style|script)>)",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"(<[^>]+>)")
_MATH_OP_RE = re.compile(
    r"([□＿0-9A-Za-z★☆△▲◇■●\)）])([ \t\u3000]*)○(?=[ \t\u3000]*[□＿0-9A-Za-z★☆△▲◇■●\(（])"
)
_MATH_BOX_CONTEXT_RE = re.compile(r"math-op|[＝=+＋×÷\-－]")
_REF_BOX_PROSE_RE = re.compile(r"□[ \t\u3000]*(?:里|中|代表|表示)")
_MATH_BOX_RE = re.compile(r"(?<![A-Za-z\u4e00-\u9fff])□(?![A-Za-z\u4e00-\u9fff])")
_MATH_BOX_EXPR_RE = re.compile(
    r'(?:<span class="math-(?:box|op)"></span>|[0-9A-Za-z★☆△▲◇■●＝=+＋×÷\-－])'
    r'(?:[ \t]?(?:<span class="math-(?:box|op)"></span>|[0-9A-Za-z★☆△▲◇■●＝=+＋×÷\-－]))*'
    r"[。，；]?"
)
_FULLWIDTH_LINE_RE = re.compile(r"＿{2,}")
_EMPTY_PAREN_RE = re.compile(r"[（(][ \t\u3000\xa0]*[）)]")


def _enhance_pure_md_blanks(html_text: str) -> str:
    """将纯 Markdown 中的算式 □/○ 放大为书写框/圆圈，并将连续全角 ＿ 转为平滑实线、拓宽空白括号。

    跳过 svg/code/pre/table/style/script 与 HTML 标签属性，避免误伤复核勾选框、比较题题干或代码。
    """
    def _wrap_box_expr(m: re.Match) -> str:
        seg = m.group(0)
        if 'class="math-box"' in seg and ('class="math-op"' in seg or _MATH_BOX_CONTEXT_RE.search(seg)):
            return f'<span class="math-expr">{seg}</span>'
        return seg

    def _transform_text(txt: str) -> str:
        # 顺序固定：先识别 ○（依赖邻接的 □/＿），再放大算式 □（跳过“□里应填”等引用语境）并防断行，
        # 接着将 ＿{2,} 转为实线，最后拓宽空白填空括号 （　）/()。
        out = _MATH_OP_RE.sub(r'\1\2<span class="math-op"></span>', txt)
        if "□" in out and _MATH_BOX_CONTEXT_RE.search(out) and not _REF_BOX_PROSE_RE.search(out):
            out = _MATH_BOX_RE.sub('<span class="math-box"></span>', out)
            out = _MATH_BOX_EXPR_RE.sub(_wrap_box_expr, out)
        if "＿" in out:
            out = _FULLWIDTH_LINE_RE.sub(
                lambda m: f'<span class="write-line" style="width:{min(len(m.group(0)) * 4.5, 120.0):.1f}mm"></span>',
                out,
            )
        if "（" in out or "(" in out:
            out = _EMPTY_PAREN_RE.sub('<span class="paren-blank">（<span class="paren-gap"></span>）</span>', out)
        return out

    chunks = _PROTECTED_HTML_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        parts = _HTML_TAG_RE.split(chunks[i])
        for j in range(0, len(parts), 2):
            if parts[j]:
                parts[j] = _transform_text(parts[j])
        chunks[i] = "".join(parts)
    return "".join(chunks)


_BLOCKQUOTE_RE = re.compile(r"<blockquote>(.*?)</blockquote>", re.IGNORECASE | re.DOTALL)
_FIRST_P_RE = re.compile(r"^\s*<p\b[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)
_ANSWER_BOX_PREFIX_RE = re.compile(
    r"^(?:竖式计算|用竖式计算|列竖式计算|竖式|脱式计算|递等式计算|脱式|验算|计算过程|计算|列式解答|列式|解答|解|画一画|作答区|写一写)[：:]"
)
_CALC_BOX_PREFIX_RE = re.compile(
    r"^(?:竖式计算|用竖式计算|列竖式计算|竖式|脱式计算|递等式计算|脱式|验算|计算过程|计算)[：:]"
)
_CALC_EXPR_RE = re.compile(
    r"(?:[（(]\s*)?\d+(?:\.\d+)?(?:\s*[）)]?\s*[+＋\-－×÷]\s*[（(]?\s*\d+(?:\.\d+)?)+(?:\s*[）)])?"
)
_CALC_BOUNDARY_RE = re.compile(r"<(?:h[1-6]\b|blockquote\b)|</blockquote>", re.IGNORECASE)
_CALC_VERIFY_MARKER_RE = re.compile(r"带([★☆\*※△])的(?:要)?验算")
_EMPTY_P_RE = re.compile(r"<p\b[^>]*>(?:\s|\u3000|&nbsp;|<br\s*/?>)*</p>", re.IGNORECASE)
_CODE_SVG_PROTECTED_RE = re.compile(
    r"(<(?:svg|code|pre|style|script)\b[^>]*>.*?</(?:svg|code|pre|style|script)>)",
    re.IGNORECASE | re.DOTALL,
)


def _calc_box_min_height_mm(prev_text: str, lead_text: str) -> int:
    expr_count = len(_CALC_EXPR_RE.findall(prev_text))
    combined = f"{prev_text}\n{lead_text}"
    if "验算" in combined:
        m_mark = _CALC_VERIFY_MARKER_RE.search(combined)
        sym_count = prev_text.count(m_mark.group(1)) if m_mark else 0
        if m_mark and sym_count > 1:
            slots = expr_count + max(1, sym_count - 1)
        else:
            slots = max(2, expr_count * 2)
    else:
        slots = expr_count
    if slots <= 0:
        return 50
    rows = max(1, math.ceil(slots / 2))
    return min(145, max(45, 10 + rows * 34))


def _enhance_answer_boxes(html_text: str) -> str:
    """将纯 Markdown 标准答题引用块（> 解： / > 竖式： / > 画一画： 等）自动美化为 .answer-box。"""
    chunks = _CODE_SVG_PROTECTED_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        chunk = chunks[i]

        def _replace_bq(m: re.Match, _chunk: str = chunk) -> str:
            inner = m.group(1)
            first_p = _FIRST_P_RE.match(inner)
            if not first_p:
                return m.group(0)
            lead_text = re.sub(r"</?(?:strong|b)\b[^>]*>", "", first_p.group(1), flags=re.IGNORECASE)
            lead_text = html.unescape(re.sub(r"<[^>]+>", "", lead_text)).strip()
            if not _ANSWER_BOX_PREFIX_RE.match(lead_text):
                return m.group(0)
            cleaned = _EMPTY_P_RE.sub("", inner)
            if _CALC_BOX_PREFIX_RE.match(lead_text):
                prefix = _chunk[:m.start()]
                boundaries = list(_CALC_BOUNDARY_RE.finditer(prefix))
                seg_html = prefix[boundaries[-1].end():] if boundaries else prefix
                prev_text = html.unescape(re.sub(r"<[^>]+>", " ", seg_html))
                min_h = _calc_box_min_height_mm(prev_text, lead_text)
                return f'<blockquote class="answer-box calc-box" style="min-height:{min_h}mm">{cleaned}</blockquote>'
            return f'<blockquote class="answer-box">{cleaned}</blockquote>'

        chunks[i] = _BLOCKQUOTE_RE.sub(_replace_bq, chunk)
    return "".join(chunks)


_FILL_TABLE_SKIP_BLOCK_RE = re.compile(
    r"(<(?:svg|code|pre|style|script)\b[^>]*>.*?</(?:svg|code|pre|style|script)>|"
    r"<div\b[^>]*\bclass=['\"][^'\"]*\b(?:grading|compact-grading)\b[^'\"]*['\"][^>]*>.*?</div>)",
    re.IGNORECASE | re.DOTALL,
)
_TABLE_RE = re.compile(r"(<table\b[^>]*>)(.*?)(</table>)", re.IGNORECASE | re.DOTALL)
_TR_RE = re.compile(r"(<tr\b[^>]*>)(.*?)(</tr>)", re.IGNORECASE | re.DOTALL)
_TD_RE = re.compile(r"(<td\b[^>]*>)(.*?)(</td>)", re.IGNORECASE | re.DOTALL)
_CLASS_ATTR_RE = re.compile(r"""(\bclass\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL)
_FILL_TABLE_EXCLUDED_CLASSES = {"grading", "plan-table", "bundle-summary-table", "lx-table", "no-fill"}
_MEDIA_IN_CELL_RE = re.compile(r"<(?:img|svg|input|canvas)\b", re.IGNORECASE)
_BLANK_CELL_ONLY_RE = re.compile(r"^(?:[□○＿_]+|[（(][\s\u3000\xa0]*[）)])$")
_BLANK_CELL_PARTIAL_RE = re.compile(r"＿{2,}|[（(][\s\u3000\xa0]+[）)]")


def _extract_html_classes(open_tag: str) -> set[str]:
    m = _CLASS_ATTR_RE.search(open_tag)
    return set(m.group(3).split()) if m else set()


def _add_html_class(open_tag: str, cls: str) -> str:
    m = _CLASS_ATTR_RE.search(open_tag)
    if m:
        classes = m.group(3).split()
        if cls in classes:
            return open_tag
        classes.append(cls)
        return open_tag[:m.start()] + f"{m.group(1)}{m.group(2)}{' '.join(classes)}{m.group(2)}" + open_tag[m.end():]
    return re.sub(r"(\s*/?)>$", f' class="{cls}"\\1>', open_tag)


def _is_fill_cell(inner_html: str) -> bool:
    if _MEDIA_IN_CELL_RE.search(inner_html):
        return False
    raw_text = html.unescape(re.sub(r"<[^>]+>", "", inner_html))
    stripped = raw_text.strip(" \t\r\n\u3000\xa0")
    if not stripped:
        return True
    if _BLANK_CELL_ONLY_RE.match(stripped):
        return True
    if _BLANK_CELL_PARTIAL_RE.search(raw_text):
        return True
    return False


def _enhance_fill_tables(html_text: str) -> str:
    """将含留白填空单元格的普通 Markdown 表格标记为 .fill-table/.fill-row/.fill-cell，以便打印撑高书写格。"""
    def _replace_table(m: re.Match) -> str:
        t_open, t_inner, t_close = m.group(1), m.group(2), m.group(3)
        if _extract_html_classes(t_open) & _FILL_TABLE_EXCLUDED_CLASSES:
            return m.group(0)
        table_has_fill = False

        def _replace_row(rm: re.Match) -> str:
            nonlocal table_has_fill
            r_open, r_inner, r_close = rm.group(1), rm.group(2), rm.group(3)
            if not _TD_RE.search(r_inner):
                return rm.group(0)
            row_has_fill = False

            def _replace_cell(cm: re.Match) -> str:
                nonlocal row_has_fill
                c_open, c_inner, c_close = cm.group(1), cm.group(2), cm.group(3)
                if not _is_fill_cell(c_inner):
                    return cm.group(0)
                row_has_fill = True
                new_open = _add_html_class(c_open, "fill-cell")
                new_inner = "&nbsp;" if not re.sub(r"<[^>]+>", "", c_inner).strip() else c_inner
                return f"{new_open}{new_inner}{c_close}"

            new_r_inner = _TD_RE.sub(_replace_cell, r_inner)
            if not row_has_fill:
                return rm.group(0)
            table_has_fill = True
            return f"{_add_html_class(r_open, 'fill-row')}{new_r_inner}{r_close}"

        new_t_inner = _TR_RE.sub(_replace_row, t_inner)
        if not table_has_fill:
            return m.group(0)
        return f"{_add_html_class(t_open, 'fill-table')}{new_t_inner}{t_close}"

    chunks = _FILL_TABLE_SKIP_BLOCK_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        chunks[i] = _TABLE_RE.sub(_replace_table, chunks[i])
    return "".join(chunks)


_Q_LEAD_HEADING_RE = re.compile(r"^\s*(?:\d+\s*[.、．]|第\s*\d+\s*题|\[m_\d+\])")
_Q_LEAD_ID_OR_CLASS_RE = re.compile(r"\b(?:id|class)\s*=", re.IGNORECASE)
_Q_LEAD_TOKEN_RE = re.compile(
    r"<!--.*?-->|<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>|"
    r"<svg\b[^>]*>.*?</svg>|<code\b[^>]*>.*?</code>|<pre\b[^>]*>.*?</pre>|"
    r"<(/?)([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>",
    re.IGNORECASE | re.DOTALL,
)
_VOID_HTML_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
}
_VISUAL_INLINE_RE = re.compile(r"<(?:img|svg)\b", re.IGNORECASE)


def _enhance_question_leads(html_text: str) -> str:
    """仅将顶层无属性编号 <h3> 及其可选导语 <p> 与紧随的首图/首表包裹为 .q-lead，避免大片分页留白。"""
    elems: list[tuple[str, int, int, str]] = []
    depth = 0
    elem_tag = ""
    elem_open = ""
    elem_start = 0

    for m in _Q_LEAD_TOKEN_RE.finditer(html_text):
        tag_raw = m.group(2)
        if tag_raw is None:
            continue
        is_close = bool(m.group(1))
        tag = tag_raw.lower()
        attrs = m.group(3) or ""
        is_void_or_self = (tag in _VOID_HTML_TAGS) or attrs.rstrip().endswith("/")

        if not is_close:
            if depth == 0:
                if is_void_or_self:
                    elems.append((tag, m.start(), m.end(), m.group(0)))
                else:
                    depth = 1
                    elem_tag = tag
                    elem_open = m.group(0)
                    elem_start = m.start()
            elif not is_void_or_self:
                depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0:
                elems.append((elem_tag, elem_start, m.end(), elem_open))

    def _is_visual_elem(elem: tuple[str, int, int, str]) -> bool:
        e_tag, e_start, e_end, e_open = elem
        if e_tag == "table":
            return True
        if e_tag == "div" and "fig" in _extract_html_classes(e_open):
            return True
        if e_tag == "p" and _VISUAL_INLINE_RE.search(html_text[e_start:e_end]):
            return True
        return False

    def _is_adjacent(a: tuple[str, int, int, str], b: tuple[str, int, int, str]) -> bool:
        return not html_text[a[2]:b[1]].strip()

    spans: list[tuple[int, int]] = []
    i = 0
    n = len(elems)
    while i < n:
        tag, start, end, open_tag = elems[i]
        if tag == "h3" and not _Q_LEAD_ID_OR_CLASS_RE.search(open_tag):
            inner = html_text[start + len(open_tag):end]
            inner = re.sub(r"</h3>\s*$", "", inner, flags=re.IGNORECASE)
            heading_text = html.unescape(re.sub(r"<[^>]+>", "", inner))
            if _Q_LEAD_HEADING_RE.match(heading_text):
                if i + 1 < n and _is_adjacent(elems[i], elems[i + 1]) and _is_visual_elem(elems[i + 1]):
                    spans.append((start, elems[i + 1][2]))
                    i += 2
                    continue
                if (
                    i + 2 < n
                    and _is_adjacent(elems[i], elems[i + 1])
                    and _is_adjacent(elems[i + 1], elems[i + 2])
                    and elems[i + 1][0] == "p"
                    and not _is_visual_elem(elems[i + 1])
                    and _is_visual_elem(elems[i + 2])
                ):
                    spans.append((start, elems[i + 2][2]))
                    i += 3
                    continue
        i += 1

    if not spans:
        return html_text

    out: list[str] = []
    cursor = 0
    for s, e in spans:
        out.append(html_text[cursor:s])
        out.append(f'<div class="q-lead">{html_text[s:e]}</div>')
        cursor = e
    out.append(html_text[cursor:])
    return "".join(out)


_BLOCK_CODE_PROTECTED_RE = re.compile(
    r"(<(?:pre|style|script)\b[^>]*>.*?</(?:pre|style|script)>)",
    re.IGNORECASE | re.DOTALL,
)
_BARE_QNO_H3_RE = re.compile(
    r"<h3>\s*(\d+\s*[.、．]|第\s*\d+\s*题)\s*</h3>\s*<p(?:\s[^>]*)?>([\s\S]*?)</p>",
    re.IGNORECASE,
)


def _inline_question_numbers(html_text: str) -> str:
    """将无属性裸题号 <h3>1.</h3> 与紧随的文本 <p> 合并为同行悬挂缩进结构，纯图段落保持原样。"""
    def _replace_q(m: re.Match) -> str:
        qno = m.group(1).strip()
        p_inner = m.group(2)
        if _VISUAL_INLINE_RE.search(p_inner):
            plain = html.unescape(re.sub(r"<[^>]+>", "", p_inner)).strip(" \t\r\n\u3000\xa0")
            if not plain:
                return m.group(0)
        return (
            f'<div class="q-inline"><span class="q-no">{qno}</span>'
            f'<div class="q-body"><p>{p_inner}</p></div></div>'
        )

    chunks = _BLOCK_CODE_PROTECTED_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        chunks[i] = _BARE_QNO_H3_RE.sub(_replace_q, chunks[i])
    return "".join(chunks)


_P_BLOCK_RE = re.compile(r"(<p\b[^>]*>)([\s\S]*?)(</p>)", re.IGNORECASE)
_OPTION_NEWLINE_RE = re.compile(
    r"(?<!<br>)(?<!<br/>)(?<!<br />)[ \t]*\r?\n(?=[ \t]*(?:[①②③④⑤⑥⑦⑧⑨⑩]|[A-F][.、．](?![A-Za-z0-9])))"
)


def _preserve_option_line_breaks(html_text: str) -> str:
    """将段落内单换行分隔的 ①/②/③ 或 A./B./C. 选项转为 <br />，防止多行选项粘成一行。"""
    def _fix_p(m: re.Match) -> str:
        inner = _OPTION_NEWLINE_RE.sub("<br />\n", m.group(2))
        return f"{m.group(1)}{inner}{m.group(3)}"

    chunks = _PROTECTED_HTML_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        chunks[i] = _P_BLOCK_RE.sub(_fix_p, chunks[i])
    return "".join(chunks)


_IMG_TITLE_RE = re.compile(r"""\s*\btitle\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL)
_IMG_STYLE_RE = re.compile(r"""(\bstyle\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL)
_IMG_AUTO_STRIP_ATTR_RE = re.compile(r"""\s*\bdata-auto-strip\s*=\s*["']1["']""", re.IGNORECASE)
_IMG_HINT_CLASSES = {
    "aside": "img-aside",
    "bubble": "img-bubble",
    "callout": "img-bubble",
    "sm": "img-sm",
    "md": "img-md",
    "lg": "img-lg",
    "left": "img-left",
    "center": "img-center",
    "right": "img-right",
    "noborder": "img-noborder",
    "border": "img-border",
}
_IMG_EXPLICIT_SIZE_TOKENS = {"aside", "bubble", "callout", "sm", "md", "lg"}
_IMG_DIM_HINT_RE = re.compile(r"^([wh])=(\d+(?:\.\d+)?)(mm|cm|%|px)$", re.IGNORECASE)
_ASIDE_QINLINE_RE = re.compile(
    r'(<div class="q-inline"><span class="q-no">[^<]*</span><div class="q-body"><p>(?:(?!</p>)[\s\S])*?</p></div></div>)'
    r'\s*<p(?:\s[^>]*)?>\s*(<img\b[^>]*\bimg-aside\b[^>]*>)\s*</p>',
    re.IGNORECASE,
)
_ASIDE_PLAIN_P_RE = re.compile(
    r'(<p(?:\s[^>]*)?>(?:(?!</p>)[\s\S])*?</p>)'
    r'\s*<p(?:\s[^>]*)?>\s*(<img\b[^>]*\bimg-aside\b[^>]*>)\s*</p>',
    re.IGNORECASE,
)


def _merge_inline_style(tag: str, decls: list[str]) -> str:
    if not decls:
        return tag
    joined = ";".join(decls)
    m = _IMG_STYLE_RE.search(tag)
    if m:
        existing = m.group(3).strip().rstrip(";")
        merged = f"{existing};{joined}" if existing else joined
        return tag[:m.start()] + f"{m.group(1)}{m.group(2)}{merged}{m.group(2)}" + tag[m.end():]
    return re.sub(r"(\s*/?)>$", f' style="{joined}"\\1>', tag)


def _enhance_image_layout(html_text: str) -> str:
    """解析 Markdown 图片 title 排版提示（aside/bubble/sm/md/lg/w=mm/h=mm/对齐/边框）并限幅宽矮条图。"""
    def _transform_img(m: re.Match) -> str:
        tag = m.group(0)
        auto_strip = bool(_IMG_AUTO_STRIP_ATTR_RE.search(tag))
        tag = _IMG_AUTO_STRIP_ATTR_RE.sub("", tag)
        has_explicit_size = False
        tm = _IMG_TITLE_RE.search(tag)
        if tm:
            raw_title = html.unescape(tm.group(2)).strip()
            tokens = raw_title.split()
            classes: list[str] = []
            styles: list[str] = []
            all_valid = bool(tokens)
            for tok in tokens:
                low = tok.lower()
                if low in _IMG_HINT_CLASSES:
                    classes.append(_IMG_HINT_CLASSES[low])
                    if low in _IMG_EXPLICIT_SIZE_TOKENS:
                        has_explicit_size = True
                    continue
                dm = _IMG_DIM_HINT_RE.match(low)
                if dm and float(dm.group(2)) > 0:
                    prop = "max-width" if dm.group(1) == "w" else "max-height"
                    styles.append(f"{prop}:{dm.group(2)}{dm.group(3)}")
                    has_explicit_size = True
                    continue
                all_valid = False
                break
            if all_valid:
                tag = tag[:tm.start()] + tag[tm.end():]
                for cls in classes:
                    tag = _add_html_class(tag, cls)
                tag = _merge_inline_style(tag, styles)
        if auto_strip and not has_explicit_size:
            tag = _add_html_class(tag, "img-strip")
        return tag

    def _pair_plain_p(m: re.Match) -> str:
        p_html, img_html = m.group(1), m.group(2)
        if _VISUAL_INLINE_RE.search(p_html):
            return m.group(0)
        return (
            f'<div class="q-aside"><div class="q-aside-main">{p_html}</div>'
            f'<div class="q-aside-media">{img_html}</div></div>'
        )

    chunks = _CODE_SVG_PROTECTED_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        c = _IMG_TAG_RE.sub(_transform_img, chunks[i])
        c = _ASIDE_QINLINE_RE.sub(
            r'<div class="q-aside"><div class="q-aside-main">\1</div><div class="q-aside-media">\2</div></div>',
            c,
        )
        c = _ASIDE_PLAIN_P_RE.sub(_pair_plain_p, c)
        chunks[i] = c
    return "".join(chunks)


def build_html(md_text: str, *, base_dir: Path | None = None, strict_images: bool = False) -> str:
    try:
        import markdown
    except ImportError as exc:
        raise RuntimeError(
            "缺少 Python `markdown` 包，无法渲染 HTML/PDF；请先安装（如 `pip install markdown`），"
            "或使用 `--md-only` 仅生成 Markdown。"
        ) from exc
    body = markdown.markdown(
        directives.expand(md_text), extensions=["tables", "sane_lists", "md_in_html"]
    )
    body = _inline_local_images(body, base_dir, strict=strict_images)
    body = _preserve_option_line_breaks(body)
    body = _enhance_pure_md_blanks(body)
    body = _enhance_answer_boxes(body)
    body = _enhance_fill_tables(body)
    body = _enhance_question_leads(body)
    body = _inline_question_numbers(body)
    body = _enhance_image_layout(body)
    css = CSS.read_text(encoding="utf-8")
    css = css.replace("__CROSS__", directives.CROSS_URI).replace("__PYLINES__", directives.PINYIN_URI)
    return f"<!doctype html><html lang='zh'><head><meta charset='utf-8'><style>{css}</style></head><body>{body}</body></html>"


_TOC_PAGE_RE = re.compile(
    r"""(<span\b(?=[^>]*\bclass=['"]toc-page['"])[^>]*\bdata-toc-ref=['"]([^'"]+)['"][^>]*>)([^<]*)(</span>)"""
)


def _has_pdf_reader() -> bool:
    return bool(importlib.util.find_spec("pypdf") or importlib.util.find_spec("fitz"))


def _extract_named_dest_pages(pdf_path: Path) -> dict[str, int] | None:
    """读取 PDF 命名目标（#id）对应的 1-based 页码；无解析库时返回 None。"""
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(pdf_path))
        pages: dict[str, int] = {}
        for name, dest in reader.named_destinations.items():
            try:
                pno = reader.get_destination_page_number(dest)
            except Exception:
                continue
            if pno is not None and pno >= 0:
                pages[str(name).lstrip("/")] = pno + 1
        return pages
    except ImportError:
        pass
    except Exception:
        return None

    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        try:
            resolved = doc.resolve_names()
            pages = {}
            for name, info in resolved.items():
                pno = info.get("page") if isinstance(info, dict) else None
                if isinstance(pno, int) and pno >= 0:
                    pages[str(name).lstrip("/")] = pno + 1
            return pages
        finally:
            doc.close()
    except Exception:
        return None


def _replace_toc_placeholders(html: str, resolver) -> str:
    return _TOC_PAGE_RE.sub(
        lambda m: f"{m.group(1)}{resolver(m.group(2))}{m.group(4)}",
        html,
    )


def _run_chrome_pdf(chrome_bin: str, html: str, out_pdf: Path) -> None:
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "exam.html"
        src.write_text(html, encoding="utf-8")
        r = subprocess.run(
            [
                chrome_bin,
                "--headless=new",
                "--disable-gpu",
                f"--user-data-dir={td}/profile",
                "--no-pdf-header-footer",
                "--generate-pdf-document-outline",
                f"--print-to-pdf={out_pdf.resolve()}",
                src.as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    if not out_pdf.exists():
        raise RuntimeError(f"Chrome 未生成 PDF：\n{r.stderr[-800:]}")


def render_md_text_to_pdf(
    md_text: str,
    out_pdf: Path,
    chrome: str | None = None,
    *,
    base_dir: Path | None = None,
    strict_images: bool = False,
) -> Path:
    """将 Markdown 文本直接渲染为 PDF（不落盘 .md 中间文件）。"""
    html = build_html(md_text, base_dir=base_dir, strict_images=strict_images)
    chrome_bin = find_chrome(chrome)
    if not chrome_bin:
        raise RuntimeError(
            "找不到 Chrome/Chromium/Edge，请安装或通过 --chrome 参数 / CHROME_PATH 环境变量指定路径"
        )
    out_pdf = Path(out_pdf)
    refs = {m.group(2) for m in _TOC_PAGE_RE.finditer(html)}
    if refs and _has_pdf_reader():
        pass1_html = _replace_toc_placeholders(html, lambda _ref: "P.00")
        _run_chrome_pdf(chrome_bin, pass1_html, out_pdf)
        pages = _extract_named_dest_pages(out_pdf)
        if pages is not None:
            pass2_html = _replace_toc_placeholders(
                html, lambda ref: f"P.{pages[ref]}" if ref in pages else "—"
            )
            _run_chrome_pdf(chrome_bin, pass2_html, out_pdf)
            pages2 = _extract_named_dest_pages(out_pdf)
            if pages2 is not None and any(pages2.get(r) != pages.get(r) for r in refs):
                pass3_html = _replace_toc_placeholders(
                    html, lambda ref: f"P.{pages2[ref]}" if ref in pages2 else "—"
                )
                _run_chrome_pdf(chrome_bin, pass3_html, out_pdf)
        return out_pdf

    _run_chrome_pdf(chrome_bin, html, out_pdf)
    return out_pdf


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("md", type=Path)
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--html-only", action="store_true", help="只输出 HTML，便于调试版式")
    ap.add_argument("--strict-images", action="store_true", help="本地配图缺失或为空时直接报错退出")
    ap.add_argument("--chrome", help="Chrome/Chromium/Edge 可执行文件路径（默认自动检测，可用 CHROME_PATH 环境变量）")
    a = ap.parse_args()

    md_text = a.md.read_text(encoding="utf-8")
    base_dir = a.md.resolve().parent
    out = a.out or a.md.with_suffix(".pdf")
    if a.html_only:
        try:
            html = build_html(md_text, base_dir=base_dir, strict_images=a.strict_images)
        except (ValueError, RuntimeError) as e:
            sys.exit(f"错误：{a.md.name} {e}")
        out = out.with_suffix(".html")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
        print(out)
        return
    try:
        render_md_text_to_pdf(md_text, out, chrome=a.chrome, base_dir=base_dir, strict_images=a.strict_images)
    except ValueError as e:
        sys.exit(f"错误：{a.md.name} {e}")
    except RuntimeError as e:
        sys.exit(str(e))
    print(out)


if __name__ == "__main__":
    main()
