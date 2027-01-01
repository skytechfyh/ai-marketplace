#!/usr/bin/env python3
"""将分批提取的拍照错题 JSON/JSONL 确定性合并组装为纯题重做单 Markdown。

用于大批量拍照错题（≥10 张或需多轮续跑）场景：
- 模型只需逐批读取照片，追加结构化 JSON/JSONL（不直接手改总表或写临时清洗脚本）；
- 本脚本负责 confirmed/doubt 分流、题干确定性清洗、逐条预检门禁、去重、标准题型分组、
  连续编号、答题框补齐、可选家长核对清单输出，以及终审调用 validate_redo_md.py。

每条记录常见字段：
  {
    "page": "p07",                 // 可选：照片页码（仅用于错误定位与家长核对清单，绝不写入孩子重做单）
    "orig_no": "二、3",            // 可选：原卷题号（仅用于错误定位与家长核对清单）
    "status": "confirmed",         // confirmed（默认）| doubt | uncertain | skipped
    "qtype": "填空",               // 题型（自动归并为标准大题名）
    "context": "公共题干或前提",   // 可选：公共题干/条件/图表，合并时自动拼在 stem 前，用于单问错题主动补全上下文
    "stem": "题干原文",            // 完整题干（confirmed 必填）
    "image": "crops/p07_q1.png",   // 可选：字符串或字符串列表
    "doubt_reason": "...",         // doubt/uncertain/skipped 时写入家长核对清单
    "needs_workspace": true        // 可选：显式覆盖是否附加答题框
  }

用法：
  python3 build_redo_md.py <input1.json|jsonl|dir> [input2 ...] \
    --title "睿睿数学错题重做单" \
    -o 睿睿_数学错题重做单.md \
    [--parent-checklist 睿睿_家长核对清单.md] \
    [--exclude-type 口算,算一算] \
    [--crops-dir crops] \
    [--strict]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import directives  # noqa: E402
import mistake_bank  # noqa: E402
import validate_redo_md  # noqa: E402

_NONFIRST_ORIG_SUBQ_RE = re.compile(r"(?:[（(]\s*[2-9]\s*[）)]|[②③④⑤⑥⑦⑧⑨])\s*$")

_BACKTICK_LINE_RE = re.compile(r"^`([^`]+)`$")
_INLINE_BACKTICK_CLEAN_RE = re.compile(r"`([^`\n]+)`")
_TRAILING_DASH_CLEAN_RE = re.compile(r"([）)。？?！!])\s*[—–]+\s*$|\s+[—–]+\s*$")
_LEADING_QNO_STRIP_RE = re.compile(
    r"^\s*\d+\s*(?:[、．]|\.\s*(?=[\u4e00-\u9fff（(「“\"〔☆△○□]))"
)
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:-]+\|")
_IMG_MD_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_DOUBT_STATUSES = {"doubt", "uncertain", "skipped", "pending"}
_WORKSPACE_DIRECTIVES = (
    "{{workspace",
    "{{tianzige",
    "{{pinyin_tianzige",
    "{{fourline",
    "{{caizimi",
    "{{zhaopengyou",
    "{{tupian_xuanzi",
    "{{lianxian",
)
_FULLWIDTH_LINE_RE = re.compile(r"＿{6,}")
_BQ_FW_SPACE_LINE_RE = re.compile(r">[ \t]*\u3000+[ \t]*")


def _collect_input_files(inputs: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in inputs:
        if p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in {".json", ".jsonl"}:
                    files.append(child)
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"输入路径不存在：{p}")
    return files


def _load_records_from_file(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    records: list[dict[str, Any]] = []
    if path.suffix.lower() == ".jsonl":
        for lineno, raw in enumerate(text.splitlines(), 1):
            s = raw.strip()
            if not s:
                continue
            obj = json.loads(s)
            if not isinstance(obj, dict):
                raise ValueError(f"{path}:{lineno}: JSONL 每行必须是对象")
            rec = dict(obj)
            rec.setdefault("_src", f"{path.name}:{lineno}")
            records.append(rec)
        return records

    data = json.loads(text)
    if isinstance(data, list):
        for idx, obj in enumerate(data, 1):
            if not isinstance(obj, dict):
                raise ValueError(f"{path}[{idx}]: 数组元素必须是对象")
            rec = dict(obj)
            rec.setdefault("_src", f"{path.name}#{idx}")
            records.append(rec)
        return records

    if isinstance(data, dict):
        for key in ("items", "questions", "confirmed"):
            arr = data.get(key)
            if isinstance(arr, list):
                for idx, obj in enumerate(arr, 1):
                    if not isinstance(obj, dict):
                        continue
                    rec = dict(obj)
                    rec.setdefault("status", "confirmed")
                    rec.setdefault("_src", f"{path.name}:{key}#{idx}")
                    records.append(rec)
        for key in ("doubts", "uncertain", "skipped"):
            arr = data.get(key)
            if isinstance(arr, list):
                for idx, obj in enumerate(arr, 1):
                    if not isinstance(obj, dict):
                        continue
                    rec = dict(obj)
                    rec.setdefault("status", "doubt" if key != "skipped" else "skipped")
                    rec.setdefault("_src", f"{path.name}:{key}#{idx}")
                    records.append(rec)
        if not any(isinstance(data.get(k), list) for k in ("items", "questions", "confirmed", "doubts", "uncertain", "skipped")):
            raise ValueError(f"{path}: JSON 对象缺少 items/questions/confirmed/doubts 数组字段")
        return records

    raise ValueError(f"{path}: 不支持的 JSON 顶层类型 {type(data).__name__}")


def _clean_stem_text(stem: str) -> str:
    """确定性清洗：去整行外层反引号、剥离首行残留原卷题号、在表格前自动补空行。"""
    raw_lines = [
        "> 　" if _BQ_FW_SPACE_LINE_RE.fullmatch(ln) else ln.rstrip()
        for ln in str(stem or "").replace("\r\n", "\n").splitlines()
    ]
    # 去除首尾空行
    while raw_lines and not raw_lines[0].strip():
        raw_lines.pop(0)
    while raw_lines and not raw_lines[-1].strip():
        raw_lines.pop()
    if not raw_lines:
        return ""

    # 1) 去除整行外层反引号、行内反引号与行尾孤立破折号；保留引用块全角留白行，折叠连续空引用行
    cleaned: list[str] = []
    for ln in raw_lines:
        if _BQ_FW_SPACE_LINE_RE.fullmatch(ln):
            cleaned.append("> 　")
            continue
        stripped = ln.strip()
        if stripped == ">":
            if cleaned and cleaned[-1] == ">":
                continue
            cleaned.append(">")
            continue
        m_bt = _BACKTICK_LINE_RE.match(stripped)
        if m_bt and len(stripped) >= 4:
            cur = m_bt.group(1).strip()
        else:
            cur = ln
        cur = _INLINE_BACKTICK_CLEAN_RE.sub(r"\1", cur)
        cur = _TRAILING_DASH_CLEAN_RE.sub(lambda m: m.group(1) or "", cur).rstrip()
        cleaned.append(cur)

    # 2) 剥离首行残留原卷小题号（保留 3.5 元等小数与 （1））
    if cleaned and _LEADING_QNO_STRIP_RE.match(cleaned[0]):
        stripped_first = _LEADING_QNO_STRIP_RE.sub("", cleaned[0], count=1).strip()
        if stripped_first:
            cleaned[0] = stripped_first

    # 3) 在缺少前导空行的 Markdown 表格表头前自动补空行
    out_lines: list[str] = []
    for ln in cleaned:
        if (
            _TABLE_SEP_RE.match(ln)
            and len(out_lines) >= 2
            and out_lines[-1].lstrip().startswith("|")
            and out_lines[-2].strip()
            and not out_lines[-2].lstrip().startswith(("|", "#", ">"))
        ):
            out_lines.insert(len(out_lines) - 1, "")
        out_lines.append(ln)

    return "\n".join(out_lines).strip()


def _normalize_images(image_field: Any) -> list[str]:
    if not image_field:
        return []
    raw_list: list[str] = []
    if isinstance(image_field, str):
        raw_list = [image_field.strip()]
    elif isinstance(image_field, list):
        raw_list = [str(x).strip() for x in image_field if str(x).strip()]
    deduped: list[str] = []
    for img in raw_list:
        if img and img not in deduped:
            deduped.append(img)
    return deduped


def _parse_type_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [s.strip() for s in raw.split(",") if s.strip()]


def _is_excluded_type(qtype_raw: str, canonical: str, exclude_canonicals: set[str], exclude_raw: set[str]) -> bool:
    if not exclude_canonicals and not exclude_raw:
        return False
    norm_raw = re.sub(r"\s+", "", qtype_raw).lower()
    if canonical in exclude_canonicals:
        return True
    if norm_raw and norm_raw in exclude_raw:
        return True
    for exc in exclude_raw:
        if exc and (exc in norm_raw or exc in canonical.lower()):
            return True
    return False


def _render_parent_checklist(
    title: str,
    doubts: list[dict[str, Any]],
    skipped: list[dict[str, Any]],
    duplicate_count: int,
) -> str:
    lines = [f"# {title} · 家长核对清单", ""]
    if duplicate_count > 0:
        lines.append(f"> 合并时已自动去重：{duplicate_count} 题")
        lines.append("")

    if doubts:
        lines.append(f"## 待核对 / 存疑题目（共 {len(doubts)} 题）")
        lines.append("")
        by_page: dict[str, list[dict[str, Any]]] = {}
        for rec in doubts:
            page = str(rec.get("page") or "未标页码").strip()
            by_page.setdefault(page, []).append(rec)
        for page, recs in by_page.items():
            lines.append(f"### {page}")
            lines.append("")
            for idx, rec in enumerate(recs, 1):
                orig = str(rec.get("orig_no") or "").strip()
                qt = str(rec.get("qtype") or "").strip()
                tag_parts = [p for p in (qt, orig) if p]
                tag = f"[{' / '.join(tag_parts)}] " if tag_parts else ""
                stem = str(rec.get("stem") or "").strip() or "（无题干摘要）"
                reason = str(rec.get("doubt_reason") or rec.get("reason") or "未注明原因").strip()
                lines.append(f"{idx}. {tag}{stem}")
                lines.append(f"   - 原因：{reason}")
            lines.append("")

    if skipped:
        lines.append(f"## 已按题型跳过（共 {len(skipped)} 题）")
        lines.append("")
        for idx, rec in enumerate(skipped, 1):
            page = str(rec.get("page") or "未标页码").strip()
            orig = str(rec.get("orig_no") or "").strip()
            qt = str(rec.get("qtype") or "").strip()
            reason = str(rec.get("doubt_reason") or rec.get("reason") or "按题型过滤跳过").strip()
            stem = str(rec.get("stem") or "").strip()
            head = " / ".join(p for p in (page, qt, orig) if p)
            suffix = f"：{stem[:40]}" if stem else ""
            lines.append(f"{idx}. [{head}] {reason}{suffix}")
        lines.append("")

    if not doubts and not skipped:
        lines.append("本次无待核对或跳过题目。")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_redo_from_records(
    records: list[dict[str, Any]],
    *,
    title: str,
    base_dir: Path,
    exclude_types: list[str] | None = None,
    crops_dir: Path | None = None,
    strict: bool = False,
    materialize_figs: bool = False,
    figures_dir: Path | None = None,
) -> dict[str, Any]:
    """将结构化错题记录组装为重做单 Markdown，并完成逐条预检与终审校验。"""
    exc_list = exclude_types or []
    exc_raw = {re.sub(r"\s+", "", x).lower() for x in exc_list}
    exc_canon = {mistake_bank.canonical_question_type(x) for x in exc_list}

    confirmed: list[dict[str, Any]] = []
    doubts: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    item_errors: list[str] = []
    build_warnings: list[str] = []

    for rec in records:
        status = str(rec.get("status") or "confirmed").strip().lower()
        src = str(rec.get("_src") or "unknown")
        page = str(rec.get("page") or "-").strip()
        orig_no = str(rec.get("orig_no") or "-").strip()
        qtype_raw = str(rec.get("qtype") or "").strip()
        canonical = mistake_bank.canonical_question_type(qtype_raw)

        if status == "skipped":
            skipped.append(rec)
            continue
        if status in _DOUBT_STATUSES:
            doubts.append(rec)
            continue
        if status != "confirmed":
            item_errors.append(f"[{src} | {page} | {orig_no}] 未知 status={status!r}（仅支持 confirmed/doubt/uncertain/skipped）")
            continue
        if _is_excluded_type(qtype_raw, canonical, exc_canon, exc_raw):
            rec_copy = dict(rec)
            rec_copy.setdefault("doubt_reason", f"按题型排除（{qtype_raw or canonical}）")
            skipped.append(rec_copy)
            continue

        context_raw = str(rec.get("context") or "").strip()
        context_clean = _clean_stem_text(context_raw) if context_raw else ""
        stem_clean = _clean_stem_text(str(rec.get("stem") or ""))
        if context_clean and stem_clean:
            cleaned_stem = stem_clean if stem_clean.startswith(context_clean) else f"{context_clean}\n{stem_clean}"
        else:
            cleaned_stem = stem_clean or context_clean
        images = _normalize_images(rec.get("image") or rec.get("images"))
        # 避免重复插入 stem 已引用的图片
        existing_imgs = {
            validate_redo_md._extract_img_path(m.group(1))
            for m in _IMG_MD_RE.finditer(cleaned_stem)
        }
        extra_imgs = [img for img in images if img not in existing_imgs]

        full_lines = cleaned_stem.splitlines() if cleaned_stem else []
        for img in extra_imgs:
            if full_lines:
                full_lines.append("")
            full_lines.append(f"![原题配图]({img})")

        # 逐条预检题干质量
        errs = validate_redo_md.check_item_stem(
            full_lines,
            heading="1.",
            qno=1,
            section_title=canonical,
            check_residual_qno=True,
        )
        # 检查图片是否存在且非空
        for m in _IMG_MD_RE.finditer("\n".join(full_lines)):
            raw_target = validate_redo_md._extract_img_path(m.group(1))
            lower = raw_target.lower()
            if not raw_target or lower.startswith(("http://", "https://", "data:")):
                continue
            cand = validate_redo_md._resolve_local_image(raw_target, base_dir)
            try:
                ok_file = cand.is_file() and cand.stat().st_size > 0
            except OSError:
                ok_file = False
            if not ok_file:
                errs.append(f"引用图片不存在或为空：{raw_target}")

        if errs:
            snippet = cleaned_stem.replace("\n", " ")[:40]
            for e in errs:
                item_errors.append(f"[{src} | {page} | {orig_no}] {e}（摘要：{snippet}）")
            continue

        if (
            _NONFIRST_ORIG_SUBQ_RE.search(orig_no)
            and not context_clean
            and not rec.get("standalone")
            and not validate_redo_md._SUBQ_1_RE.search(cleaned_stem)
        ):
            build_warnings.append(
                f"[{src} | {page} | {orig_no}] 非首子问缺少 context 公共题干（若本题独立完整请标 \"standalone\": true，否则请补全上下文或标 doubt）"
            )

        confirmed.append({
            "qtype": canonical,
            "stem_lines": full_lines,
            "stem_norm": validate_redo_md.normalize_stem_for_dedup(cleaned_stem),
            "img_count": len(_IMG_MD_RE.findall("\n".join(full_lines))),
            "needs_workspace": rec.get("needs_workspace"),
        })

    if item_errors:
        return {
            "ok": False,
            "md": "",
            "checklist_md": _render_parent_checklist(title, doubts, skipped, 0),
            "errors": item_errors,
            "warnings": [],
            "stats": {
                "confirmed": len(confirmed),
                "doubts": len(doubts),
                "skipped": len(skipped),
                "duplicates": 0,
            },
        }

    # 按规范化题干去重（若重复且后者带更多图片，替换保留带图版本）
    deduped: list[dict[str, Any]] = []
    seen_idx: dict[str, int] = {}
    duplicates = 0
    for item in confirmed:
        key = item["stem_norm"]
        if key and key in seen_idx:
            duplicates += 1
            prev_idx = seen_idx[key]
            if item["img_count"] > deduped[prev_idx]["img_count"]:
                deduped[prev_idx] = item
            continue
        if key:
            seen_idx[key] = len(deduped)
        deduped.append(item)

    # 按标准题型分组
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in deduped:
        grouped.setdefault(item["qtype"], []).append(item)
    ordered_types = sorted(grouped.keys(), key=lambda qt: (mistake_bank._QTYPE_ORDER.get(qt, 500), qt))

    md_lines = [
        f"# {title}",
        "",
        "> 姓名：＿＿＿＿　　日期：＿＿＿＿　　用时：＿＿分钟",
        "",
    ]
    for sec_idx, qt in enumerate(ordered_types, 1):
        items = grouped[qt]
        cn_no = mistake_bank._to_cn_num(sec_idx)
        md_lines.append(f"## {cn_no}、{qt}（共 {len(items)} 题）")
        md_lines.append("")
        for q_idx, item in enumerate(items, 1):
            md_lines.append(f"### {q_idx}.")
            md_lines.append("")
            md_lines.extend(item["stem_lines"])
            stem_joined = "\n".join(item["stem_lines"])
            has_layout = any(tok in stem_joined for tok in _WORKSPACE_DIRECTIVES)
            has_box = any(validate_redo_md._ANSWER_BOX_RE.match(ln.strip()) for ln in item["stem_lines"])
            has_line = bool(_FULLWIDTH_LINE_RE.search(stem_joined))
            calc_ws = validate_redo_md.needs_calc_workspace(stem_joined, qt)
            explicit_ws = item["needs_workspace"]
            if explicit_ws is True:
                add_ws = not (has_box or has_layout)
            elif explicit_ws is False:
                add_ws = False
            elif calc_ws:
                add_ws = not (has_box or has_layout)
            else:
                add_ws = (
                    qt not in mistake_bank._INLINE_ANSWER_QTYPES
                    and qt != "看图列式"
                    and not (has_box or has_layout or has_line)
                )
            if add_ws:
                md_lines.append("")
                if calc_ws:
                    calc_label = validate_redo_md.calc_workspace_label(stem_joined)
                    md_lines.append(f"> {calc_label}")
                    md_lines.append(">")
                    md_lines.append("> 　")
                elif qt == "操作与作图":
                    md_lines.append("> 画一画：")
                    md_lines.append(">")
                    md_lines.append("> 　")
                else:
                    md_lines.append("> 解：")
                    md_lines.append(">")
                    md_lines.append("> 　")
                    md_lines.append(">")
                    md_lines.append("> 答：＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿")
            md_lines.append("")

    md_text = "\n".join(md_lines).rstrip() + "\n"
    if materialize_figs:
        target_fig_dir = figures_dir or (base_dir / "figures")
        try:
            rel_prefix = target_fig_dir.resolve().relative_to(base_dir.resolve()).as_posix()
        except ValueError:
            rel_prefix = "figures"
        md_text, _ = directives.materialize_figures(
            md_text,
            target_fig_dir,
            rel_prefix=rel_prefix,
        )
    checklist_md = _render_parent_checklist(title, doubts, skipped, duplicates)
    val_res = validate_redo_md.validate_redo_markdown(
        md_text,
        base_dir=base_dir,
        crops_dir=crops_dir,
    )
    all_warnings = build_warnings + list(val_res["warnings"])
    ok = val_res["ok"] and (not strict or not all_warnings)
    return {
        "ok": ok,
        "md": md_text,
        "checklist_md": checklist_md,
        "errors": list(val_res["errors"]),
        "warnings": all_warnings,
        "stats": {
            "confirmed": len(deduped),
            "doubts": len(doubts),
            "skipped": len(skipped),
            "duplicates": duplicates,
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", type=Path, help="输入 JSON/JSONL 文件或目录")
    ap.add_argument("--title", default="错题重做单", help="重做单主标题")
    ap.add_argument("-o", "--out", type=Path, required=True, help="输出重做单 Markdown 路径")
    ap.add_argument("--parent-checklist", type=Path, default=None, help="可选：输出家长核对清单 Markdown 路径")
    ap.add_argument("--exclude-type", default=None, help="可选：排除题型（逗号分隔，如 口算,算一算）")
    ap.add_argument("--crops-dir", type=Path, default=None, help="可选：检查该目录下未被引用的孤立配图")
    ap.add_argument("--materialize-figs", action="store_true", help="将 {{fig_*}} 指令导出为 figures/*.svg 并替换为标准图片引用")
    ap.add_argument("--strict", action="store_true", help="将 warning 也视为失败")
    args = ap.parse_args(argv)

    try:
        files = _collect_input_files(args.inputs)
    except FileNotFoundError as exc:
        sys.exit(f"错误：{exc}")
    if not files:
        sys.exit("错误：未找到任何 .json / .jsonl 输入文件")

    all_records: list[dict[str, Any]] = []
    try:
        for f in files:
            all_records.extend(_load_records_from_file(f))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"错误：读取输入失败：{exc}")

    out_path = args.out.resolve()
    result = build_redo_from_records(
        all_records,
        title=args.title,
        base_dir=out_path.parent,
        exclude_types=_parse_type_list(args.exclude_type),
        crops_dir=args.crops_dir.resolve() if args.crops_dir else None,
        strict=args.strict,
        materialize_figs=args.materialize_figs,
    )

    if not result["ok"]:
        print(f"FAIL: 拒绝生成残缺重做单（共 {len(result['errors'])} 条错误，{len(result['warnings'])} 条警告）")
        for err in result["errors"]:
            print(f"  [ERROR] {err}")
        for warn in result["warnings"]:
            print(f"  [WARN]  {warn}")
        return 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(result["md"], encoding="utf-8")
    if args.parent_checklist is not None:
        cp = args.parent_checklist.resolve()
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(result["checklist_md"], encoding="utf-8")

    st = result["stats"]
    print(
        f"PASS: 已生成 {out_path.name} "
        f"（收录 {st['confirmed']} 题，去重 {st['duplicates']} 题，"
        f"待核对 {st['doubts']} 题，跳过 {st['skipped']} 题，"
        f"警告 {len(result['warnings'])}）"
    )
    for warn in result["warnings"]:
        print(f"  [WARN]  {warn}")
    if args.parent_checklist is not None:
        print(f"CHECKLIST: {args.parent_checklist.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
