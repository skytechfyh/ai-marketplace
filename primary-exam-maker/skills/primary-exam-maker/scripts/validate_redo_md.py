#!/usr/bin/env python3
"""纯题重做单 Markdown 校验门禁（不依赖 exam.json）。

用于拍照错题原题摘录、`build_redo_md.py` 与 `mistake_bank.py export --redo` 产出的纯 Markdown 校验，
确保孩子拿到的重做单无来源/整理口径/批改残留、无空壳题或口述替图、按标准题型分组、配图零丢失、
表格格式合法、应用题有答题留白。

用法:
  python3 validate_redo_md.py <重做单.md> [--strict] [--json] [--crops-dir <目录>]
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
_REVIEW_RESIDUE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("批改残留", re.compile(r"红叉|红圈|红箭头|红笔批改|红笔标注|讲解规律批注|无孩子作答")),
    ("整理过程语", re.compile(r"未错概览|本页其余题目均无|为孩子铅笔填写|最后一行为孩子自己")),
    ("裁切或辨认说明", re.compile(r"页边裁切|无法辨认|字迹下半部|前半被照片.*裁掉|上边缘裁切|大题题号在本页未印")),
    ("编注说明", re.compile(r"[（(]说明[：:]")),
]
_INTERNAL_MARKUP_RE = re.compile(r"\{\{(?:blank|workspace)\b|<div\b", re.IGNORECASE)

_STD_SECTION_RE = re.compile(r"^##\s*([一二三四五六七八九十]+)、\S+")
_H2_RE = re.compile(r"^##\s+(.*)$")
_H3_RE = re.compile(r"^###\s+(.*)$")
_RESIDUAL_QTYPE_H3_RE = re.compile(
    r"^###\s*(?:\d+\.|第\s*\d+\s*题)\s*(?:[一二三四五六七八九十]+\s+)?(?:填空|选择|判断|计算|算一算|解决问题|应用题|拓展提优|操作|按要求)"
)
_QNO_RE = re.compile(r"^(?:第\s*(\d+)\s*题|(\d+)\s*[.、．])")
_QNO_ONLY_RE = re.compile(r"^(?:第\s*\d+\s*题|\d+\s*[.、．])$")
_RESIDUAL_BODY_QNO_RE = re.compile(
    r"^\s*\d+\s*(?:[、．]|\.\s*(?=[\u4e00-\u9fff（(「“\"〔☆△○□]))"
)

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

_ORIG_LOCATOR_RE = re.compile(
    r"^(?:"
    r"[一二三四五六七八九十]+(?:[、.．]\s*\d+)?(?:\s*(?:第\s*\d+\s*(?:[个道空题式项]|小题|行|列|层)|中间计算|表格部分|右塔|左塔|——|[（(]).*)?"
    r"|第\s*\d+\s*[关题](?:\s*(?:第\s*\d+\s*[题关小]|[\d.、．]).*)?"
    r"|\d+\s*[、.．]\s*第\s*\d+\s*式.*"
    r"|[一二三四五六七八九十]+、(?:填空题?|选择题?|判断题?|计算题?|看图列式|操作与作图|解决问题|应用题|拓展提优|综合题)"
    r"|\d+(?:\s*[（(][^）)]*[）)])?"
    r")$"
)
_FALLBACK_STEM_RE = re.compile(
    r"^(?:请按题意直接作答[。.]?|同上(?:[（(]|$)|同(?:错题|第)\s*\d+|本题无文字题干)"
)
_TEXT_SUBSTITUTE_IMG_RE = re.compile(
    r"〔[^〕]{0,24}(?:图|插图|方框|图形题)[^〕]{0,24}〕"
    r"|[（(](?:[^）)]{0,12}图|图[：:][^）)]+|人物与对话框见图|本题无文字题干)[）)]"
    r"|对话框内(?:印刷)?文字"
    r"|……\s*[（(]图[）)]\s*……"
)
_NON_PROSE_STEM_RE = re.compile(r"[0-9+\-×÷=＝<>＜＞□○＿_()（）?？]")
_PUNCT_SPACE_RE = re.compile(r"[\s，。、；：！？,.!?;:'\"“”‘’—\-·（）()〔〕\[\]「」]+")
_BACKTICK_WRAP_RE = re.compile(r"^`([^`]+)`$")
_HR_LINE_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")

_IMG_MD_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_VISUAL_REF_RE = re.compile(
    r"如图|下图|右图|图中|左图|看图|下面这些|下面的图(?!形)|观察下面的|在右面的|"
    r"按下面的顺序|下面的顺序|如下表|下列图形|右面这幅|左面这幅|"
    r"上面(?:的物品|这些图)|下面两条信息|表格如下|"
    r"算盘上表示的数|(?:下面|右面|左面)的?(?:算盘|计数器|数轴)|数轴上跳格|线路图|统计表"
)
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:-]+\|")
_MD_TABLE_ANY_RE = re.compile(r"\|[\s:-]+\|")
_FIG_DIRECTIVE_RE = re.compile(r"\{\{fig_")

_WORKSPACE_SECTION_RE = re.compile(r"解决问题|应用题|解答题|拓展提优|操作|画图|按要求")
_ANSWER_BOX_RE = re.compile(
    r"^>\s*(?:\*\*)?(?:解|列式|解答|列式解答|画一画|作答区|写一写)[：:]"
)
_ANSWER_TAIL_RE = re.compile(r"^>\s*(?:\*\*)?答[：:]")
_FULLWIDTH_WRITE_LINE_RE = re.compile(r"＿{6,}")
_INLINE_LAYOUT_RE = re.compile(r"\{\{(?:tianzige|pinyin_tianzige|fourline)\b")

_CN_DIGIT = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}


def parse_cn_num(text: str) -> int | None:
    """将一～二十等常见中文大题序号转为整数，无法解析返回 None。"""
    s = text.strip()
    if s in _CN_DIGIT:
        return _CN_DIGIT[s]
    if s == "十":
        return 10
    if s.startswith("十") and len(s) == 2 and s[1] in _CN_DIGIT:
        return 10 + _CN_DIGIT[s[1]]
    if s.endswith("十") and len(s) == 2 and s[0] in _CN_DIGIT:
        return _CN_DIGIT[s[0]] * 10
    if len(s) == 3 and s[1] == "十" and s[0] in _CN_DIGIT and s[2] in _CN_DIGIT:
        return _CN_DIGIT[s[0]] * 10 + _CN_DIGIT[s[2]]
    return None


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


def _resolve_local_image(raw_target: str, base_dir: Path | None) -> Path:
    decoded = unquote(raw_target)
    if decoded.lower().startswith("file://"):
        return Path(decoded[7:])
    cand = Path(decoded)
    if not cand.is_absolute() and base_dir is not None:
        return base_dir / cand
    return cand


def _strip_answer_boxes(body_lines: list[str]) -> list[str]:
    """剔除答题引用块（> 解：... 及其连续 > 行）和分隔线/空行，保留纯题干行。"""
    stem_lines: list[str] = []
    in_answer_box = False
    for ln in body_lines:
        stripped = ln.strip()
        if not stripped:
            in_answer_box = False
            continue
        if in_answer_box:
            if stripped.startswith(">"):
                continue
            in_answer_box = False
        if _ANSWER_BOX_RE.match(stripped) or _ANSWER_TAIL_RE.match(stripped):
            in_answer_box = True
            continue
        if _HR_LINE_RE.match(stripped):
            continue
        stem_lines.append(ln)
    return stem_lines


def normalize_stem_for_dedup(stem_text: str) -> str:
    """将题干规范化用于重复检测（去空白与全角空格）。"""
    return re.sub(r"[\s\u3000]+", "", stem_text).strip()


def has_residual_body_qno(first_line: str) -> bool:
    """判断剥离外层反引号后的首行是否仍残留原卷小题号（不误伤 3.5 元等小数）。"""
    s = first_line.strip()
    m_bt = _BACKTICK_WRAP_RE.match(s)
    if m_bt:
        s = m_bt.group(1).strip()
    return bool(_RESIDUAL_BODY_QNO_RE.match(s))


def check_item_stem(
    stem_lines: list[str],
    *,
    heading: str = "",
    qno: int | None = None,
    check_residual_qno: bool = True,
) -> list[str]:
    """校验单道小题有效题干（不含答题框），返回错误描述列表。供 build_redo_md.py 复用。"""
    errs: list[str] = []
    stem_text = "\n".join(ln.strip() for ln in stem_lines).strip()
    has_img = bool(_IMG_MD_RE.search(stem_text))
    has_table = bool(_MD_TABLE_ANY_RE.search(stem_text))
    has_fig = bool(_FIG_DIRECTIVE_RE.search(stem_text))
    has_visual = has_img or has_table or has_fig
    heading_is_bare_qno = not heading or bool(_QNO_ONLY_RE.match(heading.strip()))

    # 1) 空题干 / 仅有答题框
    if not stem_text and not has_visual and heading_is_bare_qno:
        errs.append("题干为空（仅有题号或答题框，无题目内容）")
        return errs

    # 2) 原卷定位符裸壳
    if stem_text and not has_visual and _ORIG_LOCATOR_RE.match(stem_text):
        errs.append(f"题干仅剩原卷题号/定位符（请补全完整题干或移至家长核对清单）：{stem_text[:40]}")

    # 3) 兜底/跨题引用占位语
    if stem_text and _FALLBACK_STEM_RE.search(stem_text):
        errs.append(f"禁止使用兜底占位或跨题引用语代替题干：{stem_text[:40]}")

    # 4) 无图无表无算式/问号/下划线的过短主题短语
    if stem_text and not has_visual and heading_is_bare_qno and not _ORIG_LOCATOR_RE.match(stem_text):
        if not _NON_PROSE_STEM_RE.search(stem_text):
            compact = _PUNCT_SPACE_RE.sub("", stem_text)
            if 0 < len(compact) <= 8:
                errs.append(f"题干过短，疑似主题短语而非完整题目：{stem_text[:40]}")

    # 5) 批改残留、整理过程语与裁切说明
    for label, pat in _REVIEW_RESIDUE_PATTERNS:
        m_res = pat.search(stem_text)
        if m_res:
            errs.append(f"禁止包含{label}「{m_res.group(0)}」：{stem_text[:40]}")

    # 6) 口述替图（无真实配图/表格/矢量图时）
    if not has_visual:
        m_sub = _TEXT_SUBSTITUTE_IMG_RE.search(stem_text)
        if m_sub:
            errs.append(f"禁止用文字描述代替配图「{m_sub.group(0)}」（请配图或重绘）：{stem_text[:40]}")

    # 7) 视觉指代词缺图
    m_vis = _VISUAL_REF_RE.search(stem_text)
    if m_vis and not has_visual:
        errs.append(f"含视觉指代词「{m_vis.group(0)}」，但缺少配图、Markdown 表格或 {{{{fig_...}}}} 指令")

    # 8) 整段被反引号包裹
    for ln in stem_lines:
        s = ln.strip()
        if len(s) >= 12 and _BACKTICK_WRAP_RE.match(s):
            errs.append(f"禁止用反引号包裹整行题干：{s[:40]}")
            break

    # 9) 正文首行残留原卷小题号
    if check_residual_qno and qno is not None and stem_lines:
        if has_residual_body_qno(stem_lines[0]):
            errs.append(f"正文首行残留原卷小题号（请去掉原题号）：{stem_lines[0].strip()[:40]}")

    return errs


def validate_redo_markdown(
    md_text: str,
    base_dir: Path | None = None,
    *,
    crops_dir: Path | None = None,
) -> dict[str, Any]:
    """校验纯题重做单 Markdown 文本，返回 {ok, errors, warnings, stats}。"""
    errors: list[str] = []
    warnings: list[str] = []
    lines = _strip_fenced_code(md_text)

    std_sections: list[tuple[int, str, int | None]] = []
    all_h2: list[tuple[int, str]] = []
    images_checked = 0
    images_missing = 0
    referenced_images: set[Path] = set()
    items_total = 0

    sections: list[dict[str, Any]] = []
    cur_sec: dict[str, Any] | None = None
    cur_item: dict[str, Any] | None = None

    # 表格前缺空行检查
    for idx in range(2, len(lines)):
        lineno, cur = lines[idx]
        prev = lines[idx - 1][1]
        prev2 = lines[idx - 2][1]
        if (
            _MD_TABLE_SEP_RE.match(cur)
            and prev.lstrip().startswith("|")
            and prev2.strip()
            and not prev2.lstrip().startswith(("|", "#", ">"))
        ):
            errors.append(f"L{lineno}: Markdown 表格前缺少空行（会导致源码直接印出）：{prev2.strip()[:40]}")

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
            cand = _resolve_local_image(raw_target, base_dir)
            try:
                referenced_images.add(cand.resolve())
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
            m_std = _STD_SECTION_RE.match(line)
            if m_std:
                std_sections.append((lineno, title, parse_cn_num(m_std.group(1))))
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

    # 必须存在至少一个标准中文大题分组，且序号从 1 连续递增
    if not std_sections:
        errors.append("缺少标准中文大题二级标题（例如：## 一、填空题 / ## 二、解决问题）")
    else:
        nums = [n for _, _, n in std_sections]
        if all(n is not None for n in nums):
            expected_secs = list(range(1, len(nums) + 1))
            if nums != expected_secs:
                first_ln = std_sections[0][0]
                titles = [t for _, t, _ in std_sections]
                errors.append(
                    f"L{first_ln}: 大题中文序号不连续（期望从一连续递增）：{titles}"
                )

    seen_stems: dict[str, str] = {}

    # 逐大题校验编号连续性、题干完整性、视觉指代词、重复题干与答题留白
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
            stem_lines = _strip_answer_boxes(body_lines)
            stem_text = "\n".join(ln.strip() for ln in stem_lines).strip()

            item_errs = check_item_stem(
                stem_lines,
                heading=it["heading"],
                qno=it["qno"],
                check_residual_qno=True,
            )
            for e in item_errs:
                errors.append(f"L{it['lineno']}: 小题「{it['heading'][:24]}」{e}")

            # 重复题干检测（WARN）
            norm = normalize_stem_for_dedup(stem_text)
            if len(norm) >= 10:
                if norm in seen_stems:
                    warnings.append(
                        f"L{it['lineno']}: 小题「{it['heading'][:24]}」与「{seen_stems[norm]}」题干完全重复"
                    )
                else:
                    seen_stems[norm] = f"L{it['lineno']} {it['heading'][:16]}"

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

    # 可选孤立配图检查（WARN）
    if crops_dir is not None and crops_dir.is_dir():
        for img_file in sorted(crops_dir.iterdir()):
            if not img_file.is_file() or img_file.suffix.lower() not in _IMAGE_EXTS:
                continue
            try:
                resolved = img_file.resolve()
            except OSError:
                continue
            if resolved not in referenced_images:
                warnings.append(f"配图目录存在未被引用的孤立图片：{img_file.name}")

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
    ap.add_argument("--crops-dir", type=Path, default=None, help="可选：检查该目录下未被引用的孤立配图")
    args = ap.parse_args(argv)

    if not args.md.is_file():
        sys.exit(f"错误：文件不存在：{args.md}")

    md_text = args.md.read_text(encoding="utf-8")
    result = validate_redo_markdown(
        md_text,
        base_dir=args.md.resolve().parent,
        crops_dir=args.crops_dir.resolve() if args.crops_dir else None,
    )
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
