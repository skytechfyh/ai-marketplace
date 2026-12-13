#!/usr/bin/env python3
"""
Combine GeekTime 资料包 MD task files (实操任务 + SDD训练) into one Markdown file.
Also extracts PDF 课件 from the package root and prepends it as a structured section.
Uploads local images to Aliyun OSS via upload_oss.py (or copies to local assets with --local).

Usage:
    python3 organize.py <package_dir> <output_dir> [--filename <name>] [--local] [--assets-dir <dir>]

Requires (OSS mode): oss2  (pip install oss2)
Optional: PyMuPDF / fitz  (pip install pymupdf)  — enables PDF extraction
"""

from __future__ import annotations

import sys
import os
import re
import argparse
import datetime
from pathlib import Path

from upload_oss import copy_local_image, get_bucket, upload_image as _oss_upload_image

try:
    import fitz  # PyMuPDF
    _FITZ_AVAILABLE = True
except ImportError:
    _FITZ_AVAILABLE = False

_bucket = None


def _get_oss_bucket():
    """Lazily initialize and cache the OSS bucket when OSS upload is needed."""
    global _bucket
    if _bucket is None:
        _bucket = get_bucket()
    return _bucket

# Running totals for the final [DONE] summary line.
_upload_stats = {"uploaded": 0, "skipped": 0, "failed": 0}

# Bullet characters used in Chinese slide decks
_BULLET_CHARS = frozenset("•·–—▪◦‣⁃")

# Math / logic operators that signal a key-insight line worth quoting.
# Intentionally excludes plain "=" (too common in general text like "x = value").
_MATH_OPS = frozenset("≠×÷→←⇒⟹")


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------

def _render_table_md(table) -> str:
    """Convert a PyMuPDF Table object to a Markdown table string."""
    data = table.extract()
    if not data or not data[0]:
        return ""
    rows: list[str] = []
    for r, row in enumerate(data):
        cells = [str(c or "").replace("\n", " ").strip() for c in row]
        rows.append("| " + " | ".join(cells) + " |")
        if r == 0:
            rows.append("| " + " | ".join("---" for _ in cells) + " |")
    return "\n".join(rows)


def _format_body_lines(lines: list[str]) -> list[str]:
    """
    - Lines starting with a bullet character → markdown `- ` list items.
    - Short lines containing math/logic operators → Obsidian [!QUOTE] callouts.
    - Everything else → unchanged.
    """
    result: list[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s[0] in _BULLET_CHARS:
            result.append(f"- {s[1:].strip()}")
        elif any(c in _MATH_OPS for c in s) and 4 <= len(s) <= 60:
            result.append(f"> [!QUOTE]\n> {s}")
        else:
            result.append(s)
    return result


def _join_body_lines(formatted: list[str]) -> str:
    """
    Smart paragraph joining:
    - Consecutive `- ` list items → single newline (stay in same list block).
    - Each [!QUOTE] callout → its own paragraph (blank line above and below).
    - Plain text → grouped into paragraphs separated by blank lines on block change.
    """
    if not formatted:
        return ""

    paragraphs: list[str] = []
    current_block: list[str] = []
    current_type = "text"

    def flush() -> None:
        if current_block:
            paragraphs.append("\n".join(current_block))
        current_block.clear()

    for line in formatted:
        if line.startswith("> [!"):
            flush()
            current_type = "text"
            paragraphs.append(line)
        elif line.startswith("- "):
            if current_type != "list":
                flush()
                current_type = "list"
            current_block.append(line)
        else:
            if current_type == "list":
                flush()
                current_type = "text"
            current_block.append(line)

    flush()
    return "\n\n".join(paragraphs)


def _cover_abstract(page) -> str:
    """Build an [!ABSTRACT] callout from the cover slide (page 0)."""
    lines = [l.strip() for l in page.get_text().splitlines() if l.strip()]
    if not lines:
        return ""
    title = lines[0]
    if len(lines) > 1:
        detail = "  \n> ".join(lines[1:])
        return f"> [!ABSTRACT] 课件摘要\n> **{title}**  \n> {detail}\n"
    return f"> [!ABSTRACT] 课件摘要\n> **{title}**\n"


def _process_slide(page) -> tuple[str, str] | None:
    """
    Process one PDF slide page.
    Returns (title, body_md) or None if the page should be skipped (≤2 lines).
    Tables are extracted via find_tables() and rendered as Markdown tables;
    their cell text is deduplicated from the plain-text body.
    """
    raw_lines = [l.strip() for l in page.get_text().splitlines() if l.strip()]
    if len(raw_lines) <= 2:
        return None

    title = raw_lines[0]
    body_lines = raw_lines[1:]

    try:
        tables = page.find_tables().tables
    except Exception:
        tables = []

    if tables:
        # Collect all text present in table cells to avoid duplicates in body text
        table_cell_texts: set[str] = set()
        table_mds: list[str] = []
        for tbl in tables:
            md = _render_table_md(tbl)
            if md:
                table_mds.append(md)
            for row in (tbl.extract() or []):
                for cell in (row or []):
                    if cell:
                        for cell_line in str(cell).splitlines():
                            cl = cell_line.strip()
                            if cl:
                                table_cell_texts.add(cl)

        non_table = [l for l in body_lines if l not in table_cell_texts]
        parts: list[str] = []
        body_text = _join_body_lines(_format_body_lines(non_table))
        if body_text:
            parts.append(body_text)
        parts.extend(table_mds)
        body_md = "\n\n".join(parts)
    else:
        body_md = _join_body_lines(_format_body_lines(body_lines))

    return title, body_md


# ---------------------------------------------------------------------------
# PDF extraction
# ---------------------------------------------------------------------------

def collect_root_pdfs(package_dir: Path) -> list[Path]:
    """Return PDFs directly inside package_dir (not in subdirectories)."""
    return sorted(
        [f for f in package_dir.iterdir() if f.is_file() and f.suffix.lower() == ".pdf"],
        key=lambda f: f.name,
    )


def extract_pdf_content(pdf_path: Path) -> tuple[str, str]:
    """
    Extract slide content from a PDF.
    Returns (abstract_callout, slides_md).
    The cover page (page 0) becomes the [!ABSTRACT] callout and is not repeated as a slide.
    """
    if not _FITZ_AVAILABLE:
        msg = "> ⚠️ PyMuPDF 未安装，无法提取 PDF 内容。运行 `pip install pymupdf` 后重试。\n"
        return msg, ""

    doc = fitz.open(str(pdf_path))
    abstract = ""
    slides: list[str] = []

    for i, page in enumerate(doc):
        if i == 0:
            abstract = _cover_abstract(page)
            continue  # Cover page → abstract only, not a regular slide section

        result = _process_slide(page)
        if result is None:
            continue
        title, body_md = result
        slides.append(f"### {title}\n\n{body_md}" if body_md else f"### {title}")

    doc.close()
    raw_slides_md = "\n\n".join(slides)
    return abstract, raw_slides_md


def build_pdf_section(pdf_path: Path) -> tuple[str, str]:
    """Process one PDF file. Returns (abstract_callout, section_md)."""
    stem = pdf_path.stem
    print(f"\n  [PDF] {stem}")
    abstract, slides_md = extract_pdf_content(pdf_path)
    section_md = f"## {stem}\n\n{slides_md.strip()}"
    return abstract, section_md


# ---------------------------------------------------------------------------
# MD file processing
# ---------------------------------------------------------------------------

def find_md_folder(package_dir: Path) -> Path | None:
    for name in ["md版本", "md版", "md"]:
        p = package_dir / name
        if p.is_dir():
            return p
    for item in sorted(package_dir.iterdir()):
        if item.is_dir() and item.name.lower().startswith("md"):
            return item
    return None


def collect_md_files(md_folder: Path) -> list[Path]:
    return sorted(
        [f for f in md_folder.iterdir() if f.is_file() and f.suffix == ".md"],
        key=lambda f: f.name,
    )


def process_md_file(
    md_file: Path,
    md_folder: Path,
    *,
    local: bool = False,
    assets_dir: Path | None = None,
    base_dir: Path | None = None,
) -> str:
    """
    Read a single MD file, upload every local image via upload_oss.py (or copy to
    local assets_dir when local=True), and return the processed markdown content
    with image links rewritten to the OSS URL or relative local path.
    """
    content = md_file.read_text(encoding="utf-8")
    img_pattern = re.compile(r'!\[([^\]]*)\]\(([^)]+)\)')
    img_counter = 0

    def replace_image(match: re.Match) -> str:
        nonlocal img_counter
        alt = match.group(1)
        rel_path = match.group(2)

        if rel_path.startswith(("http://", "https://")):
            return match.group(0)

        abs_path = str((md_folder / rel_path).resolve())
        img_counter += 1

        if local:
            target_assets = assets_dir or (base_dir / "assets" if base_dir else md_folder / "assets")
            link, status = copy_local_image(abs_path, target_assets, base_dir=base_dir)
            if link:
                if status in ("reused", "kept", "skipped"):
                    _upload_stats["skipped"] += 1
                    tag = "已复用"
                else:
                    _upload_stats["uploaded"] += 1
                    tag = "已复制"
                print(f"    [{img_counter}] {os.path.basename(rel_path)} → {tag}: {link}")
                return f"![{alt}]({link})"
            _upload_stats["failed"] += 1
            return f"![{alt} ⚠️本地复制失败]({rel_path})"

        url, status = _oss_upload_image(_get_oss_bucket(), abs_path)
        if url:
            if status == "skipped":
                _upload_stats["skipped"] += 1
                tag = "已存在"
            else:
                _upload_stats["uploaded"] += 1
                tag = "已上传"
            print(f"    [{img_counter}] {os.path.basename(rel_path)} → {tag}: {url[url.rfind('/')+1:]}")
            return f"![{alt}]({url})"
        _upload_stats["failed"] += 1
        return f"![{alt} ⚠️上传失败]({rel_path})"

    content = img_pattern.sub(replace_image, content)

    # Collapse 3+ consecutive blank lines → 1 blank line (GeekTime MD source often has double spacing)
    content = re.sub(r'\n{3,}', '\n\n', content)

    return content


# ---------------------------------------------------------------------------
# Document assembly
# ---------------------------------------------------------------------------

def pdf_cover_title(pdf_path: Path) -> str:
    """Extract the lecture title from the PDF cover slide (first non-empty line of page 0)."""
    if not _FITZ_AVAILABLE or not pdf_path.exists():
        return ""
    try:
        doc = fitz.open(str(pdf_path))
        lines = [l.strip() for l in doc[0].get_text().splitlines() if l.strip()]
        doc.close()
        return lines[0] if lines else ""
    except Exception:
        return ""


def build_frontmatter(package_dir: Path, doc_title: str) -> str:
    """Build YAML frontmatter with title, course, tags, and today's date."""
    course = package_dir.parent.name
    today = datetime.date.today().isoformat()
    return (
        "---\n"
        f'title: "{doc_title}"\n'
        f'course: "{course}"\n'
        "tags:\n"
        "  - geektime\n"
        "  - agent\n"
        f"date: {today}\n"
        "---\n"
    )


def build_document(
    md_files: list[Path],
    md_folder: Path,
    package_dir: Path,
    pdf_files: list[Path] | None = None,
    *,
    local: bool = False,
    assets_dir: Path | None = None,
    base_dir: Path | None = None,
) -> str:
    sections: list[str] = []
    abstract_blocks: list[str] = []

    # Derive document title: "{pkg_num} {pdf_cover_title}" or package dir name
    m = re.match(r"^(\d+)", package_dir.name)
    pkg_num = m.group(1).zfill(2) if m else ""
    cover_title = pdf_cover_title(pdf_files[0]) if pdf_files else ""
    doc_title = f"{pkg_num} {cover_title}".strip() if cover_title else package_dir.name

    # Process PDFs first (collect abstracts + section content)
    pdf_sections: list[str] = []
    if pdf_files:
        for pdf_file in pdf_files:
            abstract, section_md = build_pdf_section(pdf_file)
            if abstract:
                abstract_blocks.append(abstract.strip())
            pdf_sections.append(section_md)

    # Document header block: H1 + abstract callout(s) + overview line
    pdf_count = len(pdf_files) if pdf_files else 0
    overview = (
        f"> 共 {len(md_files)} 份实操文档"
        + (f"，{pdf_count} 份课件" if pdf_count else "")
    )
    header_parts = [f"# {doc_title}"]
    if abstract_blocks:
        header_parts.extend(abstract_blocks)
    header_parts.append(overview)
    sections.append("\n\n".join(header_parts))

    # PDF 课件 sections
    sections.extend(pdf_sections)

    # 实操部分 divider
    sections.append(
        "## 动手实操\n\n"
        "> 以下为配套实操任务，包含环境配置、Step-by-step 操作步骤和截图验证。"
    )

    # MD task sections
    for i, md_file in enumerate(md_files, start=1):
        title = md_file.stem
        print(f"\n  [{i}/{len(md_files)}] {title}")
        content = process_md_file(
            md_file,
            md_folder,
            local=local,
            assets_dir=assets_dir,
            base_dir=base_dir,
        )

        # Demote any H1 headings in the content to H2 so the doc has one clear root
        content = re.sub(r"^# (.+)$", r"## \1", content, flags=re.MULTILINE)

        sections.append(f"## {title}\n\n{content.strip()}")

    body = "\n\n---\n\n".join(sections)
    return build_frontmatter(package_dir, doc_title) + "\n" + body


# ---------------------------------------------------------------------------
# Mermaid validation & auto-fix
# ---------------------------------------------------------------------------

def _fix_mermaid_block(src: str, block_num: int) -> tuple[str, list[str]]:
    """
    Auto-fix known Mermaid syntax issues in a single block.
    Returns (fixed_src, messages).  Messages are prefixed with "auto-fixed:" or "WARNING:".
    """
    fixed = src
    msgs: list[str] = []

    # Fix 1: literal \n inside quoted node labels → <br/>
    # e.g.  A["line1\nline2"]  →  A["line1<br/>line2"]
    def _replace_escaped_newline(m: re.Match) -> str:
        inner = m.group(0)
        if r"\n" in inner:
            msgs.append(r'  auto-fixed: \n in node label replaced with <br/>')
            return inner.replace(r"\n", "<br/>")
        return inner

    fixed = re.sub(r'"[^"]*\\n[^"]*"', _replace_escaped_newline, fixed)

    # Fix 2: real newlines inside quoted labels (happens when PDF text wraps)
    # e.g.  A["line1
    #         line2"]  →  A["line1<br/>line2"]
    def _replace_real_newline_in_label(m: re.Match) -> str:
        inner = m.group(0)
        if "\n" in inner[1:-1]:  # ignore surrounding quotes
            replacement = '"' + inner[1:-1].replace("\n", "<br/>").strip() + '"'
            msgs.append("  auto-fixed: real newline inside node label replaced with <br/>")
            return replacement
        return inner

    fixed = re.sub(r'"[^"]*\n[^"]*"', _replace_real_newline_in_label, fixed)

    # Warn: mismatched subgraph / end count
    n_sub = len(re.findall(r"\bsubgraph\b", fixed))
    n_end = len(re.findall(r"(?m)^\s*end\s*$", fixed))
    if n_sub != n_end:
        msgs.append(f"  WARNING: {n_sub} subgraph(s) but {n_end} end(s) — check manually")

    # Collect subgraph IDs (e.g. "subgraph FOO[...]" or "subgraph FOO")
    subgraph_ids: set[str] = set(
        re.findall(r"(?m)^\s*subgraph\s+([A-Za-z_][A-Za-z0-9_]*)", fixed)
    )

    # Warn: arrows using subgraph IDs as endpoints — Mermaid does not support this.
    # Pattern: "SG_ID --" or "--> SG_ID" on an arrow line (not inside a subgraph declaration)
    if subgraph_ids:
        for arrow_line in re.findall(r"(?m)^\s*[A-Za-z_].*-->.*$", fixed):
            # Skip subgraph declaration lines themselves
            if re.match(r"\s*subgraph\s", arrow_line):
                continue
            for sg_id in subgraph_ids:
                # Match if the subgraph ID appears at the start or end of an arrow
                if re.search(rf"\b{re.escape(sg_id)}\s*--", arrow_line) or \
                   re.search(rf"--[^>]*>\s*{re.escape(sg_id)}\b", arrow_line):
                    msgs.append(
                        f"  WARNING: arrow uses subgraph ID '{sg_id}' directly — "
                        f"connect internal nodes instead (e.g. '{sg_id}_node --> target')"
                    )

    # Collect node IDs actually defined in this block (best-effort)
    defined_ids: set[str] = set()
    for pat in (
        r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*[\[({|\"<]",
        r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*-->",
        r"(?m)-->\s*([A-Za-z_][A-Za-z0-9_]*)",
        r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*--",
    ):
        defined_ids.update(re.findall(pat, fixed))

    # Warn: style / classDef statements referencing IDs not seen above
    for m in re.finditer(r"(?m)^\s*style\s+(\S+)", fixed):
        nid = m.group(1)
        if nid not in defined_ids:
            msgs.append(f"  WARNING: `style {nid}` — node '{nid}' not detected in diagram")

    # Warn: graph type line present and valid
    first_line = fixed.strip().splitlines()[0] if fixed.strip() else ""
    valid_starts = (
        "graph ", "flowchart ", "sequenceDiagram", "classDiagram",
        "stateDiagram", "erDiagram", "gantt", "pie", "mindmap",
        "gitGraph", "timeline", "xychart",
    )
    if first_line and not any(first_line.startswith(s) for s in valid_starts):
        msgs.append(f"  WARNING: unexpected first line '{first_line}' — may be missing graph type declaration")

    return fixed, msgs


def validate_and_fix_mermaid(content: str) -> tuple[str, int, int]:
    """
    Scan all ```mermaid blocks in content, auto-fix what we can, warn about the rest.
    Prints a per-block report.
    Returns (fixed_content, total_blocks, total_issues).
    """
    pattern = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)
    total_blocks = 0
    total_issues = 0

    def _sub(m: re.Match) -> str:
        nonlocal total_blocks, total_issues
        total_blocks += 1
        src = m.group(1)
        fixed_src, msgs = _fix_mermaid_block(src, total_blocks)
        if msgs:
            total_issues += len(msgs)
            print(f"  [Mermaid #{total_blocks}] {len(msgs)} issue(s):")
            for msg in msgs:
                print(f"  {msg}")
        return f"```mermaid\n{fixed_src}```"

    fixed_content = pattern.sub(_sub, content)
    return fixed_content, total_blocks, total_issues


def fix_markdown_tables(content: str) -> tuple[str, int]:
    """
    Fix common Markdown table issues:
    1. Empty first header cell written as '||...' → '| |...' (Obsidian renders '||' incorrectly)
    2. Table row not preceded by a blank line → insert blank line before the table block
       (Obsidian requires a blank line before a table to render it; a bold label like
       '**检查清单：**' immediately followed by '|...' will display as raw pipe text.)
    Returns (fixed_content, fix_count).
    """
    fix_count = 0
    lines = content.splitlines(keepends=True)
    result: list[str] = []

    def _is_table_row(s: str) -> bool:
        return s.lstrip().startswith("|")

    def _is_blank(s: str) -> bool:
        return s.strip() == ""

    for i, line in enumerate(lines):
        # Fix 1: empty first header cell '||' → '| |'
        if re.match(r"^\|\|", line):
            line = "| " + line[1:]
            fix_count += 1

        # Fix 2: table row not preceded by a blank line
        # Insert '\n' before the first row of a table block when the previous
        # non-skipped output line is non-empty and not itself a table row.
        if _is_table_row(line) and result:
            prev = result[-1]
            if not _is_blank(prev) and not _is_table_row(prev):
                result.append("\n")  # inject blank line
                fix_count += 1

        result.append(line)

    fixed = "".join(result)
    if fix_count:
        print(f"  [Table] auto-fixed {fix_count} table formatting issue(s) ('||' headers / missing blank lines)")
    return fixed, fix_count


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def derive_filename(package_dir: Path, provided: str | None, pdf_files: list[Path] | None = None) -> str:
    if provided:
        return provided if provided.endswith(".md") else provided + ".md"
    m = re.match(r"^(\d+)", package_dir.name)
    pkg_num = m.group(1).zfill(2) if m else ""
    cover = pdf_cover_title(pdf_files[0]) if pdf_files else ""
    if cover:
        safe_title = re.sub(r"[^\w一-鿿\-]", "_", cover).strip("_")
        return f"{pkg_num} {safe_title}.md"
    safe = re.sub(r"[^\w一-鿿\-]", "_", package_dir.name).strip("_")
    return f"{safe}.md"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Combine 资料包 MD task files into one Markdown note (notes-from-docs)"
    )
    parser.add_argument("package_dir", help="Path to the 资料包 directory")
    parser.add_argument("output_dir", help="Target output directory")
    parser.add_argument("--filename", default=None, help="Output filename (without .md)")
    parser.add_argument(
        "--local",
        action="store_true",
        help="Copy images into a local assets directory instead of uploading to Aliyun OSS",
    )
    parser.add_argument(
        "--assets-dir",
        default=None,
        help="Target local assets directory when --local is enabled (default: <output_dir>/assets)",
    )
    args = parser.parse_args()

    package_dir = Path(args.package_dir).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    assets_dir = (
        Path(args.assets_dir).expanduser().resolve()
        if args.assets_dir
        else (output_dir / "assets")
    ) if args.local else None

    if not package_dir.is_dir():
        sys.exit(f"[ERROR] Not found: {package_dir}")

    md_folder = find_md_folder(package_dir)
    if not md_folder:
        sys.exit(f"[ERROR] No md folder found in: {package_dir}")

    md_files = collect_md_files(md_folder)
    if not md_files:
        sys.exit(f"[ERROR] No .md files in: {md_folder}")

    output_dir.mkdir(parents=True, exist_ok=True)

    pdf_files = collect_root_pdfs(package_dir)
    output_path = output_dir / derive_filename(package_dir, args.filename, pdf_files or None)

    print(f"[INFO] Package  : {package_dir.name}")
    print(f"[INFO] MD folder: {md_folder.name}  ({len(md_files)} files)")
    if pdf_files:
        print(f"[INFO] PDF 课件 : {', '.join(f.name for f in pdf_files)}")
    else:
        print(f"[INFO] PDF 课件 : (none found)")
    print(f"[INFO] Output   : {output_path}")
    print(f"[INFO] 图片模式 : {'本地素材 (' + str(assets_dir) + ')' if args.local else '阿里云 OSS'}")

    doc = build_document(
        md_files,
        md_folder,
        package_dir,
        pdf_files=pdf_files or None,
        local=args.local,
        assets_dir=assets_dir,
        base_dir=output_dir,
    )

    # Markdown table fixes
    print("\n[Table] 检查表格格式...")
    doc, table_fixes = fix_markdown_tables(doc)
    if table_fixes == 0:
        print("  ✓ 无问题")

    # Mermaid validation & auto-fix
    print("\n[Mermaid] 检查语法...")
    doc, mermaid_total, mermaid_issues = validate_and_fix_mermaid(doc)
    if mermaid_total == 0:
        print("  (无 Mermaid 图表)")
    elif mermaid_issues == 0:
        print(f"  ✓ {mermaid_total} 个图表，无问题")
    else:
        print(f"  ⚠ {mermaid_total} 个图表，{mermaid_issues} 处需人工检查（见上方 WARNING）")

    # Atomic write: write to a temp file then rename to avoid race conditions with oss_watcher
    tmp_path = output_path.with_suffix(".tmp")
    tmp_path.write_text(doc, encoding="utf-8")
    tmp_path.replace(output_path)

    pdf_info = f", {len(pdf_files)} PDF(s) extracted" if pdf_files else ""
    mermaid_info = f", {mermaid_total} Mermaid 图表" + (f" ({mermaid_issues} 处警告)" if mermaid_issues else "")
    total_images = _upload_stats["uploaded"] + _upload_stats["skipped"]
    action_label = "images processed locally" if args.local else "images uploaded"
    print(f"\n[DONE] {output_path.name}  ({total_images} {action_label}{pdf_info}{mermaid_info})")


if __name__ == "__main__":
    main()
