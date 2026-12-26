#!/usr/bin/env python3
"""纯题重做单 Markdown 校验门禁（不依赖 exam.json）。

用于拍照错题原题摘录与 `mistake_bank.py export --redo` 产出的纯 Markdown 校验，
确保孩子拿到的重做单无来源/整理口径残留、按标准题型分组、配图零丢失、应用题有答题留白。

用法:
  python3 validate_redo_md.py <重做单.md> [--strict] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_PROCESS_RESIDUE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("来源元数据", re.compile(r"来源[：:]")),
    ("整理口径说明", re.compile(r"整理口径")),
    ("跳过统计说明", re.compile(r"已按题型跳过")),
    ("文末统计指引", re.compile(r"详见文末统计")),
    ("拍摄顺序说明", re.compile(r"按拍摄顺序")),
    ("跳过位置清单", re.compile(r"按题型跳过的具体位置")),
    ("统计章节标题", re.compile(r"^#{1,2}\s*统计\b")),
]
_ABS_PATH_RE = re.compile(r"/(?:[U]sers|[h]ome)/|[A-Za-z]:\\")
_PHOTO_PAGE_H2_RE = re.compile(r"^##\s*[pP]\d+\b")
_PAPER_NAME_HEADING_RE = re.compile(r"^#{2,3}\s+.*(?:测试卷|期中卷|期末卷|单元卷|月考卷|周测卷)")
_DOUBT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("存疑标注", re.compile(r"〔存疑〕|\[存疑\]")),
    ("待核对标注", re.compile(r"〔待核对〕|\[待核对\]")),
    ("答案线索箭头行", re.compile(r"^→\s*")),
]
_INTERNAL_MARKUP_RE = re.compile(r"\{\{(?:blank|workspace)\b|<div\b", re.IGNORECASE)

_STD_SECTION_RE = re.compile(r"^##\s*[一二三四五六七八九十]+、\S+")
_H2_RE = re.compile(r"^##\s+(.*)$")
_H3_RE = re.compile(r"^###\s+(.*)$")
_RESIDUAL_QTYPE_H3_RE = re.compile(
    r"^###\s*(?:\d+\.|第\s*\d+\s*题)\s*(?:[一二三四五六七八九十]+\s+)?(?:填空|选择|判断|计算|算一算|解决问题|应用题|拓展提优|操作|按要求)"
)
_QNO_RE = re.compile(r"^(?:第\s*(\d+)\s*题|(\d+)\s*[.、．])")

_PLACEHOLDER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("图见原卷占位", re.compile(r"图见原卷")),
    ("见原卷占位", re.compile(r"见原卷")),
    ("见原图占位", re.compile(r"见原图")),
    ("翻原照片指引", re.compile(r"请翻对应页码")),
    ("箭头需看图占位", re.compile(r"箭头位置需看图")),
    ("算盘图占位", re.compile(r"算盘图见")),
    ("数轴图占位", re.compile(r"数轴图见")),
    ("计数器图占位", re.compile(r"计数器图见")),
    ("情境图占位", re.compile(r"情境图见")),
    ("线路图占位", re.compile(r"线路图见")),
    ("价目表见原占位", re.compile(r"价目表.*见原")),
]

_IMG_MD_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_VISUAL_REF_RE = re.compile(
    r"如图|下图|右图|图中|左图|看图|下面这些|下面的图(?!形)|观察下面的|在右面的|"
    r"按下面的顺序|下面的顺序|如下表|"
    r"算盘上表示的数|(?:下面|右面|左面)的?(?:算盘|计数器|数轴)|数轴上跳格|线路图|统计表"
)
_MD_TABLE_SEP_RE = re.compile(r"\|[\s:-]+\|")
_FIG_DIRECTIVE_RE = re.compile(r"\{\{fig_")

_WORKSPACE_SECTION_RE = re.compile(r"解决问题|应用题|解答题|拓展提优|操作|画图|按要求")
_ANSWER_BOX_RE = re.compile(
    r"^>\s*(?:\*\*)?(?:解|列式|解答|列式解答|画一画|作答区|写一写)[：:]"
)
_FULLWIDTH_WRITE_LINE_RE = re.compile(r"＿{6,}")
_INLINE_LAYOUT_RE = re.compile(r"\{\{(?:tianzige|pinyin_tianzige|fourline)\b")


def _strip_fenced_code(md_text: str) -> list[tuple[int, str]]:
    """返回跳过围栏代码块后的 (1-based 行号, 文本) 列表。"""
    lines: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for lineno, raw in enumerate(md_text.splitlines(), 1):
        m = _FENCE_RE.match(raw)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            continue
        if not in_fence:
            lines.append((lineno, raw))
    return lines


def _extract_img_path(raw_target: str) -> str:
    """从 Markdown 图片目标中去掉可选标题与尖括号。"""
    target = raw_target.strip()
    if target.startswith("<") and ">" in target:
        return target[1 : target.index(">")].strip()
    parts = target.split(None, 1)
    return parts[0].strip() if parts else ""


def validate_redo_markdown(md_text: str, base_dir: Path | None = None) -> dict[str, Any]:
    """校验纯题重做单 Markdown 文本，返回 {ok, errors, warnings, stats}。"""
    errors: list[str] = []
    warnings: list[str] = []
    lines = _strip_fenced_code(md_text)

    std_sections: list[tuple[int, str]] = []
    all_h2: list[tuple[int, str]] = []
    images_checked = 0
    images_missing = 0
    items_total = 0

    # 按 ## 大题与 ### 小题切分结构，用于编号/视觉词/留白检查
    sections: list[dict[str, Any]] = []
    cur_sec: dict[str, Any] | None = None
    cur_item: dict[str, Any] | None = None

    for lineno, line in lines:
        stripped = line.strip()

        # 1) 纯净正文检查
        for label, pat in _PROCESS_RESIDUE_PATTERNS:
            if pat.search(stripped):
                errors.append(f"L{lineno}: 禁止包含{label}：{stripped[:48]}")
        if _ABS_PATH_RE.search(stripped):
            errors.append(f"L{lineno}: 禁止包含本地绝对路径：{stripped[:48]}")
        if _PHOTO_PAGE_H2_RE.search(stripped):
            errors.append(f"L{lineno}: 禁止以照片页码作大题标题：{stripped[:48]}")
        if _PAPER_NAME_HEADING_RE.search(stripped):
            errors.append(f"L{lineno}: 标题禁止残留原卷名称：{stripped[:48]}")
        for label, pat in _DOUBT_PATTERNS:
            if pat.search(stripped):
                errors.append(f"L{lineno}: 孩子重做单禁止包含{label}（请移至家长核对清单）：{stripped[:48]}")
        if _INTERNAL_MARKUP_RE.search(line):
            errors.append(f"L{lineno}: 纯题重做单禁止包含内部指令或裸 HTML：{stripped[:48]}")

        # 2) 占位替图短语检查
        for label, pat in _PLACEHOLDER_PATTERNS:
            if pat.search(stripped):
                errors.append(f"L{lineno}: 禁止使用{label}代替真实配图：{stripped[:48]}")

        # 3) 本地图片存在性检查
        for m in _IMG_MD_RE.finditer(line):
            raw_target = _extract_img_path(m.group(1))
            lower = raw_target.lower()
            if not raw_target or lower.startswith(("http://", "https://", "data:")):
                continue
            images_checked += 1
            decoded = unquote(raw_target)
            if decoded.lower().startswith("file://"):
                cand = Path(decoded[7:])
            else:
                cand = Path(decoded)
                if not cand.is_absolute():
                    cand = (base_dir / cand) if base_dir is not None else cand
            try:
                ok_file = cand.is_file() and cand.stat().st_size > 0
            except OSError:
                ok_file = False
            if not ok_file:
                images_missing += 1
                errors.append(f"L{lineno}: 引用图片不存在或为空：{raw_target}")

        # 4) 章节与小题解析
        m_h2 = _H2_RE.match(line)
        if m_h2:
            title = m_h2.group(1).strip()
            all_h2.append((lineno, title))
            if _STD_SECTION_RE.match(line):
                std_sections.append((lineno, title))
            cur_sec = {"lineno": lineno, "title": title, "items": []}
            sections.append(cur_sec)
            cur_item = None
            continue

        m_h3 = _H3_RE.match(line)
        if m_h3:
            if _RESIDUAL_QTYPE_H3_RE.match(line):
                errors.append(f"L{lineno}: 小题标题禁止残留原卷大题号或题型名：{stripped[:48]}")
            heading_text = m_h3.group(1).strip()
            m_no = _QNO_RE.match(heading_text)
            qno = int(m_no.group(1) or m_no.group(2)) if m_no else None
            if cur_sec is None:
                cur_sec = {"lineno": lineno, "title": "", "items": []}
                sections.append(cur_sec)
            cur_item = {
                "lineno": lineno,
                "heading": heading_text,
                "qno": qno,
                "lines": [],
            }
            cur_sec["items"].append(cur_item)
            items_total += 1
            continue

        if cur_item is not None:
            cur_item["lines"].append(line)

    # 必须存在至少一个标准中文大题分组
    if not std_sections:
        errors.append("缺少标准中文大题二级标题（例如：## 一、填空题 / ## 二、解决问题）")

    # 逐大题校验编号连续性、视觉指代词、答题留白
    for sec in sections:
        sec_title = sec["title"]
        items = sec["items"]
        if sec_title and items:
            qnos = [it["qno"] for it in items]
            if all(n is not None for n in qnos):
                expected = list(range(1, len(qnos) + 1))
                if qnos != expected:
                    warnings.append(
                        f"L{sec['lineno']}: 大题「{sec_title}」内小题编号未从 1 连续递增：{qnos}"
                    )

        needs_workspace = bool(sec_title and _WORKSPACE_SECTION_RE.search(sec_title))
        for it in items:
            body_lines = it["lines"]
            body_text = "\n".join(body_lines)
            # 视觉指代词检查
            m_vis = _VISUAL_REF_RE.search(body_text)
            if m_vis:
                has_img = bool(_IMG_MD_RE.search(body_text))
                has_table = bool(_MD_TABLE_SEP_RE.search(body_text))
                has_fig = bool(_FIG_DIRECTIVE_RE.search(body_text))
                if not (has_img or has_table or has_fig):
                    errors.append(
                        f"L{it['lineno']}: 小题「{it['heading'][:24]}」含视觉指代词「{m_vis.group(0)}」，"
                        "但缺少配图、Markdown 表格或 {{fig_...}} 指令"
                    )
            # 应用题/拓展提优/操作题留白检查
            if needs_workspace:
                has_box = any(_ANSWER_BOX_RE.match(ln.strip()) for ln in body_lines)
                non_bq_text = "\n".join(ln for ln in body_lines if not ln.strip().startswith(">"))
                has_line = bool(_FULLWIDTH_WRITE_LINE_RE.search(non_bq_text))
                has_layout = bool(_INLINE_LAYOUT_RE.search(body_text))
                if not (has_box or has_line or has_layout):
                    errors.append(
                        f"L{it['lineno']}: 大题「{sec_title}」下小题「{it['heading'][:24]}」缺少答题留白"
                        "（请使用 > 解： / > 答：＿＿＿、> 画一画： 或足够长的全角书写横线）"
                    )

    stats = {
        "sections": len(all_h2),
        "std_sections": len(std_sections),
        "items": items_total,
        "images_checked": images_checked,
        "images_missing": images_missing,
        "error_count": len(errors),
        "warning_count": len(warnings),
    }
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("md", type=Path, help="纯题重做单 Markdown 文件路径")
    ap.add_argument("--strict", action="store_true", help="将 warning 也视为失败")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出校验结果")
    args = ap.parse_args(argv)

    if not args.md.is_file():
        sys.exit(f"错误：文件不存在：{args.md}")

    md_text = args.md.read_text(encoding="utf-8")
    result = validate_redo_markdown(md_text, base_dir=args.md.resolve().parent)
    passed = result["ok"] and (not args.strict or not result["warnings"])

    if args.json:
        out = dict(result)
        out["ok"] = passed
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        st = result["stats"]
        tag = "PASS" if passed else "FAIL"
        print(
            f"{tag}: {args.md.name} "
            f"（大题 {st['std_sections']}/{st['sections']}，小题 {st['items']}，"
            f"配图 {st['images_checked']} 张/缺失 {st['images_missing']}，"
            f"错误 {st['error_count']}，警告 {st['warning_count']}）"
        )
        for err in result["errors"]:
            print(f"  [ERROR] {err}")
        for warn in result["warnings"]:
            print(f"  [WARN]  {warn}")

    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
