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
import os
import re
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
_IMG_SRC_RE = re.compile(r'(<img\b[^>]*\bsrc=)(["\'])([^"\']+)\2', re.IGNORECASE)
_MAX_INLINE_IMG_BYTES = 8 * 1024 * 1024


def _inline_local_images(html_text: str, base_dir: Path | None, *, strict: bool = False) -> str:
    """将本地图片 src 转为 base64 data URI（>8MB 时转为 file://），避免临时 HTML 目录加载失败。"""
    missing: list[str] = []

    def _replace(m: re.Match) -> str:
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
        if resolved.stat().st_size <= _MAX_INLINE_IMG_BYTES:
            mime = _MIME_TYPES.get(resolved.suffix.lower(), "application/octet-stream")
            b64 = base64.b64encode(resolved.read_bytes()).decode("ascii")
            return f"{prefix}{quote}data:{mime};base64,{b64}{quote}"
        return f"{prefix}{quote}{resolved.as_uri()}{quote}"

    out = _IMG_SRC_RE.sub(_replace, html_text)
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
_MATH_OP_RE = re.compile(r"([□＿0-9\)）])([ \t\u3000]*)○(?=[ \t\u3000]*[□＿0-9\(（])")
_MATH_BOX_CONTEXT_RE = re.compile(r"math-op|[＝=+＋×÷\-－]")
_MATH_BOX_RE = re.compile(r"(?<![A-Za-z\u4e00-\u9fff])□(?![A-Za-z\u4e00-\u9fff])")
_FULLWIDTH_LINE_RE = re.compile(r"＿{2,}")


def _enhance_pure_md_blanks(html_text: str) -> str:
    """将纯 Markdown 中的算式 □/○ 放大为书写框/圆圈，并将连续全角 ＿ 转为平滑实线。

    跳过 svg/code/pre/table/style/script 与 HTML 标签属性，避免误伤复核勾选框、比较题题干或代码。
    """
    def _transform_text(txt: str) -> str:
        # 顺序固定：先识别 ○（依赖邻接的 □/＿），再放大算式 □，最后把 ＿{2,} 转为实线。
        out = _MATH_OP_RE.sub(r'\1\2<span class="math-op"></span>', txt)
        if "□" in out and _MATH_BOX_CONTEXT_RE.search(out):
            out = _MATH_BOX_RE.sub('<span class="math-box"></span>', out)
        if "＿" in out:
            out = _FULLWIDTH_LINE_RE.sub(
                lambda m: f'<span class="write-line" style="width:{min(len(m.group(0)) * 4.5, 120.0):.1f}mm"></span>',
                out,
            )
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
_ANSWER_BOX_PREFIX_RE = re.compile(r"^(?:解|列式|解答|列式解答|画一画|作答区|写一写)[：:]")
_EMPTY_P_RE = re.compile(r"<p\b[^>]*>(?:\s|\u3000|&nbsp;|<br\s*/?>)*</p>", re.IGNORECASE)
_CODE_SVG_PROTECTED_RE = re.compile(
    r"(<(?:svg|code|pre|style|script)\b[^>]*>.*?</(?:svg|code|pre|style|script)>)",
    re.IGNORECASE | re.DOTALL,
)


def _enhance_answer_boxes(html_text: str) -> str:
    """将纯 Markdown 标准答题引用块（> 解： / > 画一画： 等）自动美化为 .answer-box。"""
    def _replace_bq(m: re.Match) -> str:
        inner = m.group(1)
        first_p = _FIRST_P_RE.match(inner)
        if not first_p:
            return m.group(0)
        lead_text = re.sub(r"</?(?:strong|b)\b[^>]*>", "", first_p.group(1), flags=re.IGNORECASE)
        lead_text = html.unescape(re.sub(r"<[^>]+>", "", lead_text)).strip()
        if not _ANSWER_BOX_PREFIX_RE.match(lead_text):
            return m.group(0)
        cleaned = _EMPTY_P_RE.sub("", inner)
        return f'<blockquote class="answer-box">{cleaned}</blockquote>'

    chunks = _CODE_SVG_PROTECTED_RE.split(html_text)
    for i in range(0, len(chunks), 2):
        chunks[i] = _BLOCKQUOTE_RE.sub(_replace_bq, chunks[i])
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
    body = _enhance_pure_md_blanks(body)
    body = _enhance_answer_boxes(body)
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
