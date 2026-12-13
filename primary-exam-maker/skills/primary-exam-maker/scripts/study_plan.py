#!/usr/bin/env python3
"""小学复习计划与预习计划（含跨学期新知识预习）生成、打卡、顺延与 PDF 打印。

个人计划统一按孩子隔离保存在 `~/.primary-exam/children/<id>/plans/<plan_id>/`
（支持 `PRIMARY_EXAM_HOME` 环境变量覆盖，绝不写入插件仓库）。

用法示例:
  python3 study_plan.py create --child 老二 --mode review --subjects math,chinese --days 7
  python3 study_plan.py create --child 老二 --mode preview --next-term --days 14 --with-guide
  python3 study_plan.py create --child 老大 --mode preview --grade 3 --term down --days 10 --with-guide
  python3 study_plan.py list --child 老二
  python3 study_plan.py show --child 老二 [--today | --day 1]
  python3 study_plan.py checkin --child 老二 --day 1 --status done --rerender
  python3 study_plan.py defer --child 老二 --shift 2 --rerender
  python3 study_plan.py render --child 老二 --guide [--days 1-5]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = SKILL_DIR / "data"
SCRIPTS_DIR = Path(__file__).resolve().parent

sys.path.insert(0, str(SCRIPTS_DIR))
from mistake_bank import clean_num, load_bank  # noqa: E402
from practice_log import append_simple_record, load_log  # noqa: E402
from profile import enrich_child, exam_home, find_child, load_store  # noqa: E402
from study_plan_render import (  # noqa: E402
    _chunk_chars,
    _sanitize_attr,
    render_plan_markdown,
    render_preview_guide_markdown,
    write_rendered_output,
)

SUBJECT_ORDER = ("math", "chinese", "english")
SUBJECT_CN = {"math": "数学", "chinese": "语文", "english": "英语"}
GRADE_CN = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六"}
TERM_CN = {"up": "上", "down": "下"}
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
STATUS_ICON = {"done": "☑", "partial": "◐", "pending": "☐", "skipped": "—"}
STATUS_CN = {"done": "已完成", "partial": "部分完成", "pending": "待完成", "skipped": "已跳过"}
VALID_STATUSES = ("done", "partial", "pending", "skipped")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_child(query: str, ref_date: date | None = None) -> dict:
    data = load_store()
    c = find_child(data, query)
    if not c:
        sys.exit(f"未找到孩子档案：{query}（用 profile.py list 查看或 profile.py add 建档）")
    return enrich_child(c, ref_date=ref_date)


def plans_root(child_id: str) -> Path:
    return exam_home() / "children" / child_id / "plans"


def term_label(grade: int, term: str) -> str:
    return f"{GRADE_CN.get(grade, str(grade))}年级{TERM_CN.get(term, term)}册"


def term_short(grade: int, term: str) -> str:
    return f"{GRADE_CN.get(grade, str(grade))}{TERM_CN.get(term, term)}"


def term_order(grade: int, term: str) -> int:
    return grade * 2 + (0 if term == "up" else 1)


def next_term_of(grade: int, term: str) -> tuple[int, str]:
    if term == "up":
        ng, nt = grade, "down"
    elif term == "down":
        ng, nt = grade + 1, "up"
    else:
        sys.exit(f"错误：不支持的学期代号 {term!r}")
    if ng not in (2, 3):
        sys.exit(
            f"当前教材库仅覆盖二、三年级（二上/二下/三上/三下），"
            f"由 {term_label(grade, term)} 推算的下一学期（{term_label(ng, nt)}）暂未收录教材数据。"
        )
    return ng, nt


def validate_subject_book(subject: str, grade: int, term: str) -> None:
    if subject not in SUBJECT_CN:
        sys.exit(f"错误：不支持的学科 {subject!r}，可选：math、chinese、english")
    if subject == "english" and grade == 2:
        sys.exit(
            "提示：译林版英语从三年级上册起步，二年级暂无英语教材。"
            "如需提前启蒙预习英语，请显式指定 `--grade 3 --term up --subjects english`"
            "（或对二年级下册孩子使用 `--next-term` 自动衔接到三上）。"
        )
    c_path = DATA_DIR / "curriculum" / subject / f"{subject}_g{grade}_{term}.json"
    if not c_path.exists():
        sys.exit(f"错误：缺少教材目录数据：{c_path}")


def parse_int_spec(spec: str) -> list[int]:
    vals: list[int] = []
    for raw in spec.split(","):
        part = raw.strip()
        if not part:
            continue
        if "-" in part:
            a_s, b_s = part.split("-", 1)
            a, b = int(a_s.strip()), int(b_s.strip())
            if a <= 0 or b < a:
                raise ValueError(f"非法范围：{part}")
            vals.extend(range(a, b + 1))
        else:
            v = int(part)
            if v <= 0:
                raise ValueError(f"序号必须为正整数：{part}")
            vals.append(v)
    if not vals:
        raise ValueError("范围不能为空")
    return sorted(set(vals))


def parse_subjects(spec: str | None, grade: int) -> list[str]:
    if not spec:
        return ["math", "chinese"] if grade == 2 else ["math", "chinese", "english"]
    out: list[str] = []
    for s in spec.split(","):
        k = s.strip().lower()
        if k and k not in out:
            out.append(k)
    if not out:
        sys.exit("错误：--subjects 不能为空")
    return out


def parse_rest_days(spec: str | None) -> set[int]:
    if not spec:
        return set()
    alias = {k: i for i, k in enumerate(WEEKDAY_KEYS)}
    alias.update({str(i + 1): i for i in range(7)})
    alias.update({"周一": 0, "周二": 1, "周三": 2, "周四": 3, "周五": 4, "周六": 5, "周日": 6, "周天": 6})
    out: set[int] = set()
    for part in spec.split(","):
        p = part.strip().lower()
        if not p:
            continue
        if p not in alias:
            sys.exit(f"错误：无法识别的休息日 {part!r}，支持 mon..sun / 1..7 / 周一..周日")
        out.add(alias[p])
    return out


def load_curriculum(subject: str, grade: int, term: str) -> dict:
    return load_json(DATA_DIR / "curriculum" / subject / f"{subject}_g{grade}_{term}.json")


def load_knowledge(subject: str, grade: int, term: str) -> dict:
    path = DATA_DIR / "knowledge" / subject / f"{subject}_g{grade}_{term}.json"
    if not path.exists():
        return {"unit_goals": {}, "knowledge_points": []}
    return load_json(path)


def load_kp_index(subject: str) -> dict[str, dict]:
    """加载该学科全部已建册次的知识点索引，支持跨册解析 prereq。"""
    index: dict[str, dict] = {}
    kdir = DATA_DIR / "knowledge" / subject
    if not kdir.exists():
        return index
    for p in sorted(kdir.glob(f"{subject}_g*.json")):
        m = re.search(r"_g(\d+)_(up|down)\.json$", p.name)
        g = int(m.group(1)) if m else 0
        t = m.group(2) if m else ""
        data = load_json(p)
        for kp in data.get("knowledge_points", []):
            index[kp["id"]] = {
                "id": kp["id"],
                "name": kp["name"],
                "grade": g,
                "term": t,
                "unit": kp.get("unit"),
                "pages": kp.get("pages", []),
            }
    return index


def load_chinese_lesson_tables(
    grade: int, term: str, curriculum: dict
) -> tuple[dict[tuple[int, int], dict], dict[int, dict]]:
    """映射语文各课与语文园地的识字表/多音字/写字表/词语表。

    兼容二年级（section 为 "阅读"/"识字" 且各自从 1 编号）与
    三年级（tables 中 section 为 null，课号连续递增）。
    """
    tpath = DATA_DIR / "curriculum" / "chinese" / f"chinese_g{grade}_{term}_tables.json"
    if not tpath.exists():
        return {}, {}
    tables = load_json(tpath).get("tables", {})

    exact_map: dict[tuple[str, int], tuple[int, int]] = {}
    no_map: dict[int, tuple[int, int]] = {}
    for u in curriculum.get("units", []):
        u_no = u["no"]
        u_kind = u.get("kind", "阅读")
        for it in u.get("items", []):
            if it.get("type") == "lesson" and it.get("no") is not None:
                l_no = int(it["no"])
                exact_map[(u_kind, l_no)] = (u_no, l_no)
                no_map.setdefault(l_no, (u_no, l_no))

    lesson_data: dict[tuple[int, int], dict] = {}
    garden_data: dict[int, dict] = {}

    for mode in ("literacy", "writing", "words"):
        for sec in tables.get(mode, []):
            sec_kind = sec.get("section")
            is_garden = bool(sec.get("garden"))
            if is_garden:
                after_no = sec.get("after")
                target = None
                if after_no is not None:
                    if sec_kind is not None:
                        target = exact_map.get((sec_kind, int(after_no)))
                    if target is None:
                        target = no_map.get(int(after_no))
                if target is None:
                    continue
                u_no = target[0]
                g_bucket = garden_data.setdefault(u_no, {"literacy": [], "polyphones": [], "writing": [], "words": []})
                g_bucket[mode].extend(sec.get("items", []))
                if mode == "literacy":
                    g_bucket["polyphones"].extend(sec.get("blue", []))
            else:
                l_no = sec.get("no")
                if l_no is None:
                    continue
                target = exact_map.get((sec_kind, int(l_no))) if sec_kind is not None else None
                if target is None:
                    target = no_map.get(int(l_no))
                if target is None:
                    continue
                bucket = lesson_data.setdefault(target, {"literacy": [], "polyphones": [], "writing": [], "words": []})
                bucket[mode].extend(sec.get("items", []))
                if mode == "literacy":
                    bucket["polyphones"].extend(sec.get("blue", []))
    return lesson_data, garden_data


def load_english_wordlist(grade: int, term: str) -> dict[int, list[dict]]:
    path = DATA_DIR / "curriculum" / "english" / f"english_g{grade}_{term}_wordlist.json"
    if not path.exists():
        return {}
    by_unit: dict[int, list[dict]] = {}
    for u in load_json(path).get("units", []):
        words = []
        for w in u.get("words", []):
            words.append({
                "en": w.get("en_primary") or w["en"],
                "zh": w.get("zh", ""),
                "core": bool(w.get("core")),
                "page": w.get("page"),
            })
        by_unit[int(u["unit"])] = words
    return by_unit


def available_units(subject: str, grade: int, term: str) -> list[int]:
    cur = load_curriculum(subject, grade, term)
    return [int(u["no"]) for u in cur.get("units", [])]


def _page_span(pages: list[int] | None) -> str:
    clean = sorted({int(p) for p in (pages or []) if p is not None})
    if not clean:
        return ""
    if len(clean) == 1 or clean[0] == clean[-1]:
        return f"P.{clean[0]}"
    return f"P.{clean[0]}–{clean[-1]}"


def _match_chinese_lesson_kps(lesson_title: str, lesson_page: int | None, next_page: int | None, unit_kps: list[dict]) -> list[dict]:
    matched = [k for k in unit_kps if lesson_title and lesson_title in k.get("name", "")]
    if matched or lesson_page is None:
        return matched
    hi = next_page if next_page and next_page > lesson_page else lesson_page + 4
    out = []
    for k in unit_kps:
        k_pages = k.get("pages") or []
        if any(lesson_page <= p < hi for p in k_pages):
            out.append(k)
    return out


def build_preview_items(
    subject: str,
    grade: int,
    term: str,
    units: list[int],
    kp_index: dict[str, dict],
) -> tuple[list[dict], list[dict]]:
    """生成指定学科与单元范围的预习学习项及单元概览。"""
    cur = load_curriculum(subject, grade, term)
    know = load_knowledge(subject, grade, term)
    unit_goals = know.get("unit_goals", {})
    all_kps = know.get("knowledge_points", [])
    items: list[dict] = []
    unit_summaries: list[dict] = []

    if subject == "chinese":
        lesson_tables, garden_tables = load_chinese_lesson_tables(grade, term, cur)
        for u in cur.get("units", []):
            u_no = int(u["no"])
            if u_no not in units:
                continue
            u_goal = unit_goals.get(str(u_no), "")
            u_kps = [k for k in all_kps if int(k.get("unit", 0)) == u_no]
            u_items = u.get("items", [])
            lessons = [it for it in u_items if it.get("type") == "lesson"]
            extras = [it for it in u_items if it.get("type") != "lesson"]
            u_pages = [it.get("page") for it in u_items if it.get("page") is not None]
            unit_summaries.append({
                "subject": "chinese",
                "unit": u_no,
                "title": f"第 {u_no} 单元（{u.get('kind', '阅读')}）",
                "page_span": _page_span(u_pages),
                "goal": u_goal,
            })

            for idx, lsn in enumerate(lessons):
                l_no = lsn.get("no")
                l_title = lsn.get("title", "")
                l_page = lsn.get("page")
                next_page = lessons[idx + 1].get("page") if idx + 1 < len(lessons) else (extras[0].get("page") if extras else None)
                tbl = lesson_tables.get((u_no, int(l_no)), {}) if l_no is not None else {}
                matched_kps = _match_chinese_lesson_kps(l_title, l_page, next_page, u_kps)
                skim_tag = "（略读）" if lsn.get("skim") else ""
                p_list = [p for p in (l_page, (next_page - 1) if (next_page and l_page and next_page - 1 > l_page) else None) if p]
                p_span = _page_span(p_list)

                lit = list(tbl.get("literacy", []))
                poly = list(tbl.get("polyphones", []))
                wrt = list(tbl.get("writing", []))
                wds = list(tbl.get("words", []))
                steps = [
                    f"朗读课文《{l_title}》2 遍并标出自然段（{p_span or '对照教材目录页'}）",
                    f"认读识字表 {len(lit)} 字" + (f"（重点区分多音字：{'、'.join(poly)}）" if poly else ""),
                ]
                if wrt:
                    steps.append(f"对照写字表描红/试写 {len(wrt)} 字：{'、'.join(wrt)}")
                if wds:
                    steps.append(f"圈画并认读词语表 {len(wds)} 词（试着用 1–2 个词口头造句）")

                items.append({
                    "subject": "chinese",
                    "unit": u_no,
                    "title": f"第{l_no}课《{l_title}》{skim_tag}" if l_no is not None else f"《{l_title}》",
                    "page_span": p_span,
                    "unit_goal": u_goal,
                    "kps": [{"id": k["id"], "name": k["name"], "level": k["level"]} for k in matched_kps],
                    "literacy": lit,
                    "polyphones": poly,
                    "writing": wrt,
                    "words": wds,
                    "steps": steps,
                    "companion_cmd": (
                        f'python3 "$SKILL_DIR/scripts/generate_dictation.py" --subject chinese '
                        f'--grade {grade} --term {term} --units {u_no} --mode writing --count {max(6, min(12, len(wrt) or 8))} -o dict.json'
                        if wrt or wds else ""
                    ),
                })

            g_tbl = garden_tables.get(u_no, {})
            if extras or any(g_tbl.get(k) for k in ("literacy", "writing", "words")):
                ex_names = [e.get("title", "") for e in extras if e.get("title")]
                ex_pages = [e.get("page") for e in extras if e.get("page") is not None]
                g_lit = list(g_tbl.get("literacy", []))
                g_poly = list(g_tbl.get("polyphones", []))
                g_wds = list(g_tbl.get("words", []))
                steps = [f"通读本单元园地/表达板块：{'、'.join(ex_names)}" if ex_names else f"回顾第 {u_no} 单元语文园地"]
                if g_lit:
                    steps.append(f"认读语文园地识字表 {len(g_lit)} 字：{'、'.join(g_lit)}")
                if u_goal:
                    steps.append(f"对照单元目标口头回顾：{u_goal}")
                items.append({
                    "subject": "chinese",
                    "unit": u_no,
                    "title": f"第 {u_no} 单元 · 园地与表达预习",
                    "page_span": _page_span(ex_pages),
                    "unit_goal": u_goal,
                    "kps": [{"id": k["id"], "name": k["name"], "level": k["level"]} for k in u_kps if "园地" in k.get("name", "") or "口语" in k.get("name", "") or "习作" in k.get("name", "") or "写话" in k.get("name", "")],
                    "literacy": g_lit,
                    "polyphones": g_poly,
                    "writing": list(g_tbl.get("writing", [])),
                    "words": g_wds,
                    "steps": steps,
                    "companion_cmd": "",
                })

    elif subject == "math":
        for u in cur.get("units", []):
            u_no = int(u["no"])
            if u_no not in units:
                continue
            u_title = u.get("title", f"第 {u_no} 单元")
            u_goal = unit_goals.get(str(u_no), "")
            u_kps = sorted(
                [k for k in all_kps if int(k.get("unit", 0)) == u_no],
                key=lambda k: (min(k.get("pages") or [999]), k["id"]),
            )
            u_pages = [u.get("page")] + [p for k in u_kps for p in (k.get("pages") or [])]
            unit_summaries.append({
                "subject": "math",
                "unit": u_no,
                "title": f"第 {u_no} 单元 · {u_title}",
                "page_span": _page_span(u_pages),
                "goal": u_goal,
            })

            if not u_kps:
                items.append({
                    "subject": "math",
                    "unit": u_no,
                    "title": f"U{u_no}《{u_title}》教材概览",
                    "page_span": _page_span([u.get("page")]),
                    "unit_goal": u_goal,
                    "kps": [],
                    "prereqs": [],
                    "error_types": [],
                    "steps": [f"通读教材第 {u_no} 单元例题与试一试", "口头说出本单元要学的新方法"],
                    "companion_cmd": "",
                })
                continue

            # 按 2-3 个知识点切分成专注预习块
            n = len(u_kps)
            n_chunks = 1 if n <= 3 else math.ceil(n / 2.5)
            chunks: list[list[dict]] = []
            start = 0
            for i in range(n_chunks):
                sz = math.ceil((n - start) / (n_chunks - i))
                chunks.append(u_kps[start : start + sz])
                start += sz

            u_extras = [ex.get("title", "") for ex in u.get("extras", []) if ex.get("title")]
            for c_idx, chunk in enumerate(chunks, 1):
                chunk_ids = {k["id"] for k in chunk}
                c_pages = [p for k in chunk for p in (k.get("pages") or [])]
                p_span = _page_span(c_pages)

                prereq_labels: list[str] = []
                seen_pre: set[str] = set()
                for k in chunk:
                    for pid in k.get("prereq", []):
                        if pid in chunk_ids or pid in seen_pre:
                            continue
                        seen_pre.add(pid)
                        info = kp_index.get(pid)
                        if info:
                            prereq_labels.append(
                                f"{pid} {info['name']}（{term_short(info['grade'], info['term'])}U{info['unit']}）"
                            )
                        else:
                            prereq_labels.append(pid)

                err_hints: list[str] = []
                for k in chunk:
                    for e in k.get("error_types", []):
                        if e not in err_hints:
                            err_hints.append(e)

                kp_names = "、".join(k["name"] for k in chunk)
                part_tag = f"（{c_idx}/{len(chunks)}）" if len(chunks) > 1 else ""
                steps = []
                if prereq_labels:
                    steps.append(f"先唤醒旧知：{'；'.join(prereq_labels[:3])}")
                steps.append(f"精读教材 {p_span or '对应页'} 例题，理解：{kp_names}")
                steps.append("用自己的话讲清计算/解题道理，试做 3–5 道基础例题后的「想想做做」（预习重理解，不做难题）")
                if c_idx == len(chunks) and u_extras:
                    steps.append(f"延伸浏览本单元综合与实践：{'、'.join(u_extras)}")

                kp_ids_csv = ",".join(k["id"] for k in chunk)
                items.append({
                    "subject": "math",
                    "unit": u_no,
                    "title": f"U{u_no}《{u_title}》{part_tag}：{chunk[0]['name']}" + (" 等" if len(chunk) > 1 else ""),
                    "page_span": p_span,
                    "unit_goal": u_goal,
                    "kps": [{"id": k["id"], "name": k["name"], "level": k["level"]} for k in chunk],
                    "prereqs": prereq_labels,
                    "error_types": err_hints[:4],
                    "steps": steps,
                    "companion_cmd": (
                        f'python3 "$SKILL_DIR/scripts/plan_kp_drill.py" --subject math '
                        f'--grade {grade} --term {term} --kp {kp_ids_csv} --count 6'
                    ),
                })

    elif subject == "english":
        wl_by_unit = load_english_wordlist(grade, term)
        for u in cur.get("units", []):
            u_no = int(u["no"])
            if u_no not in units:
                continue
            u_title = u.get("title", f"Unit {u_no}")
            u_goal = unit_goals.get(str(u_no), "")
            u_words = wl_by_unit.get(u_no, [])
            core_words = [w for w in u_words if w["core"]]
            word_pages = [w.get("page") for w in u_words if w.get("page") is not None]
            u_pages = [u.get("page")] + word_pages
            u_kps = [k for k in all_kps if int(k.get("unit", 0)) == u_no]
            focus = u.get("letters_in_focus") or u.get("sounds_in_focus") or ""
            big_q = u.get("big_question") or ""
            cartoon = (u.get("cartoon_time") or {}).get("title", "")

            unit_summaries.append({
                "subject": "english",
                "unit": u_no,
                "title": f"Unit {u_no} {u_title}",
                "page_span": _page_span(u_pages),
                "goal": u_goal,
            })

            # 若核心词（或总词）>= 8，拆成两半避免一次背太多
            pool = core_words if core_words else u_words
            halves = [pool[: len(pool) // 2], pool[len(pool) // 2 :]] if len(pool) >= 8 else [pool]
            for h_idx, sub_words in enumerate(halves, 1):
                part_tag = f"（{h_idx}/{len(halves)}）" if len(halves) > 1 else ""
                sub_pages = [u.get("page")] if h_idx == 1 else []
                sub_pages += [w.get("page") for w in sub_words if w.get("page") is not None]
                p_span = _page_span(sub_pages) or _page_span(u_pages)
                steps = []
                if h_idx == 1:
                    if big_q:
                        steps.append(f"看教材 {p_span} 单元导入问题「{big_q}」与 Cartoon time「{cartoon}」")
                    if focus:
                        steps.append(f"跟读字母/语音聚焦：{focus}")
                else:
                    steps.append(f"复习前半部分核心词并朗读 Story time 情景对话（{p_span}）")
                if sub_words:
                    preview_w = "、".join(w["en"] for w in sub_words[:6]) + (" 等" if len(sub_words) > 6 else "")
                    steps.append(f"听读并指认本段词汇 {len(sub_words)} 个：{preview_w}")
                steps.append("用四线三格规范描摹 2–3 个核心单词/字母，尝试口头问答 1 组句型")

                items.append({
                    "subject": "english",
                    "unit": u_no,
                    "title": f"U{u_no} {u_title}{part_tag}",
                    "page_span": p_span,
                    "unit_goal": u_goal,
                    "big_question": big_q,
                    "focus": focus,
                    "words": sub_words,
                    "kps": [{"id": k["id"], "name": k["name"], "level": k["level"]} for k in u_kps],
                    "steps": steps,
                    "companion_cmd": (
                        f'python3 "$SKILL_DIR/scripts/generate_dictation.py" --subject english '
                        f'--grade {grade} --term {term} --units {u_no} --count {max(4, min(10, len(core_words) or len(u_words)))} --audio unit{u_no}.m4a -o dict.json'
                        if (core_words or u_words) else ""
                    ),
                })

    return items, unit_summaries


def build_review_items(
    child_id: str,
    subjects: list[str],
    grade: int,
    term: str,
    units_by_subject: dict[str, list[int]],
    ref_date: str,
) -> tuple[list[dict], list[dict], dict]:
    """聚合练习薄弱单元、错题库到期错题与分册知识点，生成复习项与诊断摘要。"""
    log = load_log(child_id)
    bank = load_bank(child_id)

    # 统计 (subject, unit) 的历史得分率
    unit_rates: dict[tuple[str, int], dict] = {}
    for e in log.get("entries", []):
        subj = e.get("subject")
        if subj not in subjects:
            continue
        for u_k, u_stat in (e.get("units") or {}).items():
            key = (subj, int(u_k))
            b = unit_rates.setdefault(key, {"score": 0.0, "total": 0.0})
            b["score"] += float(u_stat.get("score", 0))
            b["total"] += float(u_stat.get("total", 0))

    active_mistakes = [
        m for m in bank.get("mistakes", [])
        if not m.get("mastered") and m.get("subject") in subjects
    ]
    due_mistakes = [m for m in active_mistakes if (m.get("next_review") or "9999-12-31") <= ref_date]

    review_items: list[dict] = []
    weak_units_diag: list[dict] = []

    for subj in subjects:
        cur = load_curriculum(subj, grade, term)
        know = load_knowledge(subj, grade, term)
        unit_goals = know.get("unit_goals", {})
        all_kps = know.get("knowledge_points", [])
        cur_units = {int(u["no"]): u for u in cur.get("units", [])}

        for u_no in units_by_subject[subj]:
            u_info = cur_units.get(u_no, {})
            u_title = u_info.get("title") or (f"第 {u_no} 单元（{u_info.get('kind', '阅读')}）" if subj == "chinese" else f"第 {u_no} 单元")
            u_kps = [k for k in all_kps if int(k.get("unit", 0)) == u_no]
            u_goal = unit_goals.get(str(u_no), "")

            stat = unit_rates.get((subj, u_no))
            rate = round(stat["score"] / stat["total"] * 100) if (stat and stat["total"] > 0) else None
            u_mistakes = [m for m in active_mistakes if m.get("subject") == subj and m.get("unit") == u_no]
            u_due = [m for m in u_mistakes if (m.get("next_review") or "9999-12-31") <= ref_date]
            is_weak = (rate is not None and rate < 80) or len(u_mistakes) >= 2 or len(u_due) >= 1

            err_types: list[str] = []
            for m in u_mistakes:
                et = (m.get("error_type") or "").strip()
                if et and et not in err_types:
                    err_types.append(et)
            for k in u_kps:
                for et in k.get("error_types", []):
                    if et not in err_types:
                        err_types.append(et)

            if is_weak:
                weak_units_diag.append({
                    "subject": subj,
                    "unit": u_no,
                    "title": u_title,
                    "practice_rate": rate,
                    "mistake_count": len(u_mistakes),
                    "due_count": len(u_due),
                })

            if subj == "math":
                cmd = f'python3 "$SKILL_DIR/scripts/plan_kp_drill.py" --subject math --grade {grade} --term {term} --unit {u_no} --count 10'
            elif subj == "chinese":
                cmd = f'python3 "$SKILL_DIR/scripts/generate_dictation.py" --subject chinese --grade {grade} --term {term} --units {u_no} --count 12 -o dict_u{u_no}.json'
            else:
                cmd = f'python3 "$SKILL_DIR/scripts/generate_dictation.py" --subject english --grade {grade} --term {term} --units {u_no} --count 10 -o dict_u{u_no}.json'

            steps = [f"对照单元目标梳理核心考点：{u_goal or u_title}"]
            if err_types:
                steps.append(f"重点排查易错点：{'、'.join(err_types[:4])}")
            if u_mistakes:
                steps.append(f"重做本单元错题库记录 {len(u_mistakes)} 题（其中到期 {len(u_due)} 题）并口头说清错因")
            else:
                steps.append("完成 8–12 道基础+变式巩固题，错题当日入库")

            review_items.append({
                "subject": subj,
                "unit": u_no,
                "title": f"U{u_no} {u_title}",
                "unit_goal": u_goal,
                "practice_rate": rate,
                "mistake_count": len(u_mistakes),
                "due_count": len(u_due),
                "is_weak": is_weak,
                "error_types": err_types[:5],
                "kps": [{"id": k["id"], "name": k["name"], "level": k["level"]} for k in u_kps[:6]],
                "steps": steps,
                "companion_cmd": cmd,
            })

    # 薄弱单元优先排在复习前列，同优先级内按学科交错、单元升序
    review_items.sort(key=lambda x: (0 if x["is_weak"] else 1, x["unit"], SUBJECT_ORDER.index(x["subject"])))

    diag = {
        "weak_units": weak_units_diag,
        "active_mistakes": len(active_mistakes),
        "due_mistakes": len(due_mistakes),
        "mistake_subjects": sorted({m.get("subject", "") for m in active_mistakes if m.get("subject")}),
    }
    return review_items, active_mistakes, diag


def _allocate_minutes(tasks: list[dict], budget: int) -> None:
    if not tasks or budget <= 0:
        return
    base = budget // len(tasks)
    rem = budget % len(tasks)
    for idx, t in enumerate(tasks):
        t["minutes"] = base + (1 if idx < rem else 0)


def _merge_preview_tasks(tasks: list[dict]) -> list[dict]:
    """若同一天分配到多个同科相邻预习项，保持清晰拆分但合并展示元数据。"""
    return tasks


def schedule_review_days(
    slots: list[dict],
    review_items: list[dict],
    mistake_pool: list[dict],
    subjects: list[str],
    grade: int,
    term: str,
    units_by_subject: dict[str, list[int]],
) -> None:
    active_slots = [s for s in slots if not s["is_rest"]]
    S = len(active_slots)

    # 计算阶段天数划分
    if S == 1:
        phases = [("考前冲刺清单", 1)]
    elif S == 2:
        phases = [("基础梳理与薄弱突破", 1), ("错题清零与综合自测", 1)]
    elif S == 3:
        phases = [("基础梳理与薄弱突破", 2), ("错题清零与综合自测", 1)]
    elif S <= 9:
        n_p1 = max(2, round(S * 0.6))
        n_p2 = max(1, round(S * 0.25))
        while n_p1 + n_p2 >= S and n_p1 > 1:
            n_p1 -= 1
        n_p3 = S - n_p1 - n_p2
        phases = [("基础梳理与查漏", n_p1), ("错题清零与专项突破", n_p2), ("模拟自测与考前定心", n_p3)]
    else:
        n_p1 = max(2, round(S * 0.55))
        n_p2 = max(1, round(S * 0.20))
        n_p3 = max(1, round(S * 0.15))
        n_p4 = S - n_p1 - n_p2 - n_p3
        if n_p4 < 1:
            n_p1 -= 1 - n_p4
            n_p4 = 1
        phases = [
            ("基础梳理", n_p1),
            ("错题清零与薄弱突破", n_p2),
            ("综合模考与订正", n_p3),
            ("考前回归课本与错题复盘", n_p4),
        ]

    # 按阶段给 active_slots 贴标签
    p_cursor = 0
    for pname, count in phases:
        for _ in range(count):
            active_slots[p_cursor]["phase"] = pname
            p_cursor += 1

    # 将 review_items 分配给第 1 阶段（或全部天当 S==1）
    p1_slots = [s for s in active_slots if s["phase"].startswith("基础") or s["phase"] == "考前冲刺清单"]
    for idx, item in enumerate(review_items):
        slot = p1_slots[idx % len(p1_slots)]
        weak_tag = "【薄弱优先】" if item["is_weak"] else ""
        slot["tasks"].append({
            "kind": "review_unit",
            "subject": item["subject"],
            "unit": item["unit"],
            "title": f"{weak_tag}{SUBJECT_CN[item['subject']]} · {item['title']}",
            "page_span": "",
            "detail": item,
            "steps": list(item["steps"]),
            "companion_cmd": item["companion_cmd"],
        })
    for slot in p1_slots:
        if not slot["tasks"]:
            subj = subjects[slot["day_no"] % len(subjects)]
            slot["tasks"].append({
                "kind": "review_drill",
                "subject": subj,
                "unit": None,
                "title": f"{SUBJECT_CN[subj]} · 阶段基础巩固抽查",
                "page_span": "",
                "steps": ["抽测本阶段重点字词/口算/核心句型", "检查错因并标记重点"],
                "companion_cmd": "",
            })

    # 第 2 阶段：错题清零与专项突破
    p2_slots = [s for s in active_slots if "错题清零" in s["phase"] and s not in p1_slots]
    weak_items = [it for it in review_items if it["is_weak"]] or review_items
    for i, slot in enumerate(p2_slots):
        if mistake_pool:
            chunk_size = max(1, math.ceil(len(mistake_pool) / len(p2_slots)))
            sub_m = mistake_pool[i * chunk_size : (i + 1) * chunk_size]
            if not sub_m:
                sub_m = mistake_pool[:3]
            m_stems = [f"[{m.get('id', '')}] {m.get('stem', '')[:28]}" for m in sub_m[:4]]
            slot["tasks"].append({
                "kind": "mistake_clear",
                "subject": sub_m[0].get("subject", subjects[0]),
                "unit": None,
                "title": f"错题本集中重做与变式巩固（{len(sub_m)} 题）",
                "page_span": "",
                "steps": [
                    f"重点复盘错题：{'；'.join(m_stems)}",
                    "先遮住答案独立重做，再用 `mistake_bank.py review` 标记通过/未通过",
                ],
                "companion_cmd": 'python3 "$SKILL_DIR/scripts/mistake_bank.py" due --child <孩子称呼>',
            })
        w_it = weak_items[i % len(weak_items)]
        slot["tasks"].append({
            "kind": "weak_drill",
            "subject": w_it["subject"],
            "unit": w_it["unit"],
            "title": f"{SUBJECT_CN[w_it['subject']]} · {w_it['title']} 专项补弱",
            "page_span": "",
            "steps": w_it["steps"][:2] + ["按「理解→基础→变式」做 6–10 道专项题"],
            "companion_cmd": w_it["companion_cmd"],
        })

    # 第 3 阶段：模拟自测与订正
    p3_slots = [s for s in active_slots if "模拟自测" in s["phase"] or "综合模考" in s["phase"]]
    for i, slot in enumerate(p3_slots):
        subj = subjects[i % len(subjects)]
        u_list = units_by_subject[subj]
        all_u = available_units(subj, grade, term)
        if len(u_list) >= len(all_u):
            exam_kind = "final"
            u_arg = ""
        elif len(u_list) >= max(2, len(all_u) // 2):
            exam_kind = "midterm"
            u_arg = f" --units {','.join(str(x) for x in u_list)}"
        else:
            exam_kind = "unit"
            u_arg = f" --units {','.join(str(x) for x in u_list)}"
        slot["tasks"].append({
            "kind": "mock_exam",
            "subject": subj,
            "unit": None,
            "title": f"{SUBJECT_CN[subj]} · 模拟综合自测与订正",
            "page_span": "",
            "steps": [
                f"限时完成 1 份{SUBJECT_CN[subj]}阶段自测卷（难度以巩固基础为主）",
                "用 `practice_log.py record --sync-mistakes` 记成绩并同步错题",
            ],
            "companion_cmd": f'python3 "$SKILL_DIR/scripts/plan_exam.py" --subject {subj} --grade {grade} --term {term} --kind {exam_kind}{u_arg}',
        })

    # 第 4 阶段（或 S==1 合并）：考前回归课本与错题复盘
    p4_slots = [s for s in active_slots if "回归课本" in s["phase"] or s["phase"] == "考前冲刺清单"]
    for slot in p4_slots:
        slot["tasks"].append({
            "kind": "final_recap",
            "subject": "general",
            "unit": None,
            "title": "考前轻装回归：翻看课本目录、古诗/单词/公式与高频错题",
            "page_span": "",
            "steps": [
                "不刷难题、不做大卷，只看错题本标记题与基础概念",
                "口算/听写 5 分钟保持手感，早休息保证专注力",
            ],
            "companion_cmd": 'python3 "$SKILL_DIR/scripts/mistake_bank.py" export --child <孩子称呼>',
        })

    for slot in active_slots:
        _allocate_minutes(slot["tasks"], slot["budget_minutes"])


def schedule_preview_days(
    slots: list[dict],
    items_by_subject: dict[str, list[dict]],
    subjects: list[str],
    grade: int,
    term: str,
) -> None:
    active_slots = [s for s in slots if not s["is_rest"]]
    S = len(active_slots)

    # 确定阶段小复盘日与成果展示日
    review_indices: set[int] = set()
    showcase_idx: int | None = S - 1 if S >= 4 else None
    if S >= 7:
        step = 5
        idx = step - 1
        while idx < S - 1:
            if idx != showcase_idx:
                review_indices.add(idx)
            idx += step

    learning_slots: list[dict] = []
    for i, slot in enumerate(active_slots):
        if i == showcase_idx:
            slot["phase"] = "预习成果小展示"
            slot["tasks"].append({
                "kind": "preview_showcase",
                "subject": "general",
                "unit": None,
                "title": "预习成果展示：给家长当小老师讲 1 个新概念 + 5 分钟轻热身",
                "page_span": "",
                "steps": [
                    "孩子挑最喜欢的 1 课课文或 1 道数学例题讲给家长听",
                    "对照预习导学单勾选已认识的字词/单词，记录带进新学期的 1 个问题",
                ],
                "companion_cmd": "",
            })
        elif i in review_indices:
            slot["phase"] = "阶段小复盘"
            slot["tasks"].append({
                "kind": "preview_recap",
                "subject": "general",
                "unit": None,
                "title": "阶段小复盘：回看前几天新预习的字词、单词与概念",
                "page_span": "",
                "steps": [
                    "把前面标出的多音字、难写字再指读一遍（不要求默写满分）",
                    "口头复述 1 条刚预习的数学算理或英语新句型",
                ],
                "companion_cmd": "",
            })
        else:
            slot["phase"] = "新知预习"
            learning_slots.append(slot)

    if not learning_slots:
        # 极端天数很短时退化为直接放在第一个 active slot
        learning_slots = [active_slots[0]]
        active_slots[0]["phase"] = "新知预习"
        active_slots[0]["tasks"] = []

    L = len(learning_slots)

    # 按学科顺序将每个学科的 items 均匀切分到分配给该科的天数槽中，保持教材顺序不乱
    # 若日预算 >= 25 分钟且多学科，允许每天安排多科各 1 个紧凑任务；否则按天轮转学科
    for subj in subjects:
        s_items = items_by_subject.get(subj, [])
        if not s_items:
            continue
        if len(subjects) >= 2 and learning_slots[0]["budget_minutes"] < 25 and L >= len(subjects):
            # 轮转分配给属于该学科的槽位
            subj_slots = [sl for idx, sl in enumerate(learning_slots) if idx % len(subjects) == subjects.index(subj)]
            if not subj_slots:
                subj_slots = learning_slots
        else:
            subj_slots = learning_slots

        K = len(subj_slots)
        if len(s_items) <= K:
            # 均匀分布，避免全挤在前面或留后半截纯空
            for idx, it in enumerate(s_items):
                slot_idx = math.floor(idx * K / len(s_items))
                subj_slots[slot_idx]["tasks"].append({
                    "kind": "preview_item",
                    "subject": subj,
                    "unit": it.get("unit"),
                    "title": f"{SUBJECT_CN[subj]} · {it['title']}",
                    "page_span": it.get("page_span", ""),
                    "detail": it,
                    "steps": list(it.get("steps", [])),
                    "companion_cmd": it.get("companion_cmd", ""),
                })
        else:
            # 项数多于槽位：按顺序均匀切段打包到每个学习日，保证教材全覆盖
            pos = 0
            for i, sl in enumerate(subj_slots):
                cnt = math.ceil((len(s_items) - pos) / (K - i))
                batch = s_items[pos : pos + cnt]
                pos += cnt
                for it in batch:
                    sl["tasks"].append({
                        "kind": "preview_item",
                        "subject": subj,
                        "unit": it.get("unit"),
                        "title": f"{SUBJECT_CN[subj]} · {it['title']}",
                        "page_span": it.get("page_span", ""),
                        "detail": it,
                        "steps": list(it.get("steps", [])),
                        "companion_cmd": it.get("companion_cmd", ""),
                    })

    # 若仍有空的学习日（例如项数少于天数），补充轻量诵读/巩固任务
    last_seen_by_subj: dict[str, str] = {}
    for slot in learning_slots:
        for t in slot["tasks"]:
            last_seen_by_subj[t["subject"]] = t["title"]
        if not slot["tasks"]:
            ref_subj = subjects[slot["day_no"] % len(subjects)]
            ref_title = last_seen_by_subj.get(ref_subj, f"{term_label(grade, term)}{SUBJECT_CN[ref_subj]}")
            slot["tasks"].append({
                "kind": "preview_consolidate",
                "subject": ref_subj,
                "unit": None,
                "title": f"{SUBJECT_CN[ref_subj]} · 轻巩固与诵读（衔接：{ref_title}）",
                "page_span": "",
                "steps": [
                    "大声朗读近期预习的课文或英语单词 10 分钟",
                    "回看导学单上标记为「有疑问」的地方，标好记号",
                ],
                "companion_cmd": "",
            })

    for slot in active_slots:
        _allocate_minutes(slot["tasks"], slot["budget_minutes"])


def build_calendar_slots(
    start: date,
    days: int,
    daily_minutes: int,
    weekend_minutes: int,
    rest_days: set[int],
) -> list[dict]:
    slots: list[dict] = []
    for i in range(days):
        d = start + timedelta(days=i)
        wd = d.weekday()
        is_wknd = wd >= 5
        is_rest = wd in rest_days
        budget = 0 if is_rest else (weekend_minutes if is_wknd else daily_minutes)
        slots.append({
            "day_no": i + 1,
            "date": d.isoformat(),
            "weekday": WEEKDAY_CN[wd],
            "is_weekend": is_wknd,
            "is_rest": is_rest,
            "budget_minutes": budget,
            "phase": "弹性缓冲" if is_rest else "",
            "status": "pending",
            "completed_on": None,
            "note": "",
            "tasks": (
                [{
                    "kind": "rest",
                    "subject": "general",
                    "unit": None,
                    "title": "休息日 / 自由阅读（或用于补齐本周未完成任务）",
                    "page_span": "",
                    "minutes": 0,
                    "steps": ["保持轻松作息，阅读喜欢的课外书 15 分钟即可"],
                    "companion_cmd": "",
                }] if is_rest else []
            ),
        })
    return slots


def unique_plan_dir(child_id: str, base_id: str) -> tuple[str, Path]:
    root = plans_root(child_id)
    root.mkdir(parents=True, exist_ok=True)
    cand = base_id
    idx = 2
    while (root / cand).exists():
        cand = f"{base_id}-{idx}"
        idx += 1
    pdir = root / cand
    pdir.mkdir(parents=True, exist_ok=True)
    return cand, pdir


# 渲染与 PDF 输出函数已拆至 study_plan_render.py 并于文件顶部重新导出


def load_plan(child_id: str, plan_id: str | None) -> tuple[dict, Path]:
    root = plans_root(child_id)
    if not root.exists():
        sys.exit(f"该孩子暂无任何学习计划（目录：{root}）")
    if plan_id:
        pfile = root / plan_id / "plan.json"
        if not pfile.exists():
            sys.exit(f"未找到计划 {plan_id}（{pfile}）")
        return load_json(pfile), pfile
    # 默认选最近创建的计划
    candidates = sorted(
        (d / "plan.json" for d in root.iterdir() if d.is_dir() and (d / "plan.json").exists()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        sys.exit(f"该孩子暂无任何学习计划（目录：{root}）")
    pfile = candidates[0]
    return load_json(pfile), pfile


def save_plan(plan: dict, pfile: Path) -> None:
    pfile.parent.mkdir(parents=True, exist_ok=True)
    pfile.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cmd_create(args) -> int:
    start_d = date.fromisoformat(args.start_date) if args.start_date else date.today()
    child = resolve_child(args.child, ref_date=start_d)
    cur = child["current"]
    cur_grade, cur_term = int(cur["grade"]), cur["term_en"]

    if args.next_term and (args.grade is not None or args.term is not None):
        sys.exit("错误：--next-term 不能与 --grade / --term 同时使用")

    if args.next_term:
        if cur_grade not in (2, 3):
            sys.exit(f"错误：孩子当前推算为 {term_label(cur_grade, cur_term)}，暂不支持自动推导二/三年级以外的教材。")
        t_grade, t_term = next_term_of(cur_grade, cur_term)
    else:
        t_grade = args.grade if args.grade is not None else cur_grade
        t_term = args.term if args.term is not None else cur_term
        if t_grade not in (2, 3):
            sys.exit(f"错误：当前教材库仅支持二、三年级，收到 grade={t_grade}")

    subjects = parse_subjects(args.subjects, t_grade)
    for s in subjects:
        validate_subject_book(s, t_grade, t_term)

    rel_cmp = term_order(t_grade, t_term) - term_order(cur_grade, cur_term)
    relation = "ahead" if rel_cmp > 0 else ("behind" if rel_cmp < 0 else "same")

    # 确定各科单元范围
    cli_units = parse_int_spec(args.units) if args.units else None
    units_by_subject: dict[str, list[int]] = {}
    for s in subjects:
        all_u = available_units(s, t_grade, t_term)
        if cli_units:
            chosen = [u for u in cli_units if u in all_u]
            if not chosen:
                sys.exit(f"错误：{term_label(t_grade, t_term)}{SUBJECT_CN[s]}没有单元 {cli_units}（可选：{all_u}）")
            units_by_subject[s] = chosen
        elif args.to_current:
            if relation == "ahead":
                sys.exit("错误：--to-current 仅适用于当前学期，跨学期预习请直接用全册或 --units。")
            cu = (child.get("subjects", {}).get(s) or {}).get("current_unit")
            if cu:
                units_by_subject[s] = [u for u in all_u if u <= int(cu)]
            else:
                units_by_subject[s] = all_u
        elif args.mode == "preview" and relation == "same":
            cu = (child.get("subjects", {}).get(s) or {}).get("current_unit")
            if cu and int(cu) < max(all_u):
                units_by_subject[s] = [u for u in all_u if u > int(cu)]
            else:
                units_by_subject[s] = all_u
        else:
            units_by_subject[s] = all_u

    stages: list[dict] = []
    if args.mode == "holiday":
        if args.review_days is not None and args.preview_days is not None:
            review_days, preview_days = args.review_days, args.preview_days
            days = review_days + preview_days
        elif args.review_days is not None:
            review_days = args.review_days
            preview_days = (args.days - review_days) if args.days is not None else review_days
            days = review_days + preview_days
        elif args.preview_days is not None:
            preview_days = args.preview_days
            review_days = (args.days - preview_days) if args.days is not None else preview_days
            days = review_days + preview_days
        elif args.days is not None:
            days = args.days
            if days < 2:
                sys.exit("错误：holiday 模式 --days 至少需要 2 天（复习与预习各至少 1 天）")
            review_days = max(1, days // 2)
            preview_days = days - review_days
        else:
            review_days, preview_days, days = 7, 7, 14

        if review_days < 1 or preview_days < 1 or days > 90:
            sys.exit("错误：holiday 模式的复习/预习天数须各 >= 1 且总天数 <= 90")

        if args.preview_grade is not None or args.preview_term is not None:
            p_grade = args.preview_grade if args.preview_grade is not None else t_grade
            p_term = args.preview_term if args.preview_term is not None else t_term
        else:
            p_grade, p_term = next_term_of(t_grade, t_term)

        preview_subjects = parse_subjects(args.preview_subjects or args.subjects, p_grade)
        for s in preview_subjects:
            validate_subject_book(s, p_grade, p_term)
        preview_units_by_subj = {s: available_units(s, p_grade, p_term) for s in preview_subjects}

        daily_minutes = args.daily_minutes
        weekend_minutes = args.weekend_minutes if args.weekend_minutes is not None else daily_minutes
        rest_days = parse_rest_days(args.rest_days)
        slots = build_calendar_slots(start_d, days, daily_minutes, weekend_minutes, rest_days)
        active_slots = [s for s in slots if not s["is_rest"]]

        review_slots = slots[:review_days]
        preview_slots = slots[review_days:]
        for sl in review_slots:
            sl["stage"] = "review"
        for sl in preview_slots:
            sl["stage"] = "preview"

        if not any(not s["is_rest"] for s in review_slots) or not any(not s["is_rest"] for s in preview_slots):
            sys.exit("错误：holiday 模式下复习阶段与预习阶段在排除休息日后必须各有至少 1 个学习日。")

        diag = {}
        unit_summaries: list[dict] = []
        review_items, mistake_pool, diag = build_review_items(
            child["id"], subjects, t_grade, t_term, units_by_subject, start_d.isoformat()
        )
        schedule_review_days(review_slots, review_items, mistake_pool, subjects, t_grade, t_term, units_by_subject)

        items_by_subj: dict[str, list[dict]] = {}
        for s in preview_subjects:
            kp_idx = load_kp_index(s)
            p_items, u_sums = build_preview_items(s, p_grade, p_term, preview_units_by_subj[s], kp_idx)
            items_by_subj[s] = p_items
            unit_summaries.extend(u_sums)
        schedule_preview_days(preview_slots, items_by_subj, preview_subjects, p_grade, p_term)

        stages = [
            {
                "stage": "review",
                "label": "巩固复习",
                "grade": t_grade,
                "term": t_term,
                "code": f"g{t_grade}_{t_term}",
                "subjects": subjects,
                "units": units_by_subject,
                "day_range": [review_slots[0]["day_no"], review_slots[-1]["day_no"]],
            },
            {
                "stage": "preview",
                "label": "新知预习",
                "grade": p_grade,
                "term": p_term,
                "code": f"g{p_grade}_{p_term}",
                "subjects": preview_subjects,
                "units": preview_units_by_subj,
                "day_range": [preview_slots[0]["day_no"], preview_slots[-1]["day_no"]],
            },
        ]
        all_subjects = list(dict.fromkeys(subjects + preview_subjects))
    else:
        max_units_len = max(len(v) for v in units_by_subject.values())
        days = args.days if args.days is not None else (14 if (relation == "ahead" or max_units_len > 3) else 7)
        if days < 1 or days > 90:
            sys.exit("错误：--days 必须在 1～90 之间")

        daily_minutes = args.daily_minutes
        weekend_minutes = args.weekend_minutes if args.weekend_minutes is not None else daily_minutes
        rest_days = parse_rest_days(args.rest_days)
        slots = build_calendar_slots(start_d, days, daily_minutes, weekend_minutes, rest_days)
        active_slots = [s for s in slots if not s["is_rest"]]
        if not active_slots:
            sys.exit("错误：指定日期与休息日设置下没有任何可用学习日，请增加天数或调整 --rest-days。")

        diag = {}
        unit_summaries: list[dict] = []
        if args.mode == "review":
            review_items, mistake_pool, diag = build_review_items(
                child["id"], subjects, t_grade, t_term, units_by_subject, start_d.isoformat()
            )
            schedule_review_days(slots, review_items, mistake_pool, subjects, t_grade, t_term, units_by_subject)
        else:
            items_by_subj: dict[str, list[dict]] = {}
            for s in subjects:
                kp_idx = load_kp_index(s)
                p_items, u_sums = build_preview_items(s, t_grade, t_term, units_by_subject[s], kp_idx)
                items_by_subj[s] = p_items
                unit_summaries.extend(u_sums)
            schedule_preview_days(slots, items_by_subj, subjects, t_grade, t_term)
        all_subjects = subjects

    subj_tag = "-".join(all_subjects)
    base_id = f"{start_d:%Y%m%d}-{child['id']}-{args.mode}-g{t_grade}_{t_term}-{subj_tag}"
    plan_id, pdir = unique_plan_dir(child["id"], base_id)
    pfile = pdir / "plan.json"

    if args.mode == "review":
        mode_cn = "复习计划"
    elif args.mode == "holiday":
        mode_cn = "假期双轨计划"
    else:
        mode_cn = "跨学期预习计划" if relation == "ahead" else "预习计划"
    subj_cn = "、".join(SUBJECT_CN[s] for s in all_subjects)
    default_title = f"{child['nickname']} · {term_label(t_grade, t_term)}{subj_cn}{mode_cn}"

    plan = {
        "schema": 1,
        "plan_id": plan_id,
        "created_at": date.today().isoformat(),
        "mode": args.mode,
        "title": args.title or default_title,
        "child": {
            "id": child["id"],
            "nickname": child["nickname"],
        },
        "current_at_creation": {
            "grade": cur_grade,
            "term": cur_term,
            "code": cur["code"],
        },
        "target": {
            "grade": t_grade,
            "term": t_term,
            "code": f"g{t_grade}_{t_term}",
            "units": units_by_subject,
        },
        "relation": relation,
        "subjects": all_subjects,
        "schedule": {
            "start_date": start_d.isoformat(),
            "end_date": (start_d + timedelta(days=days - 1)).isoformat(),
            "total_days": days,
            "active_days": len(active_slots),
            "rest_days_count": days - len(active_slots),
            "daily_minutes": daily_minutes,
            "weekend_minutes": weekend_minutes,
            "rest_weekdays": sorted(rest_days),
        },
        "diagnostics": diag,
        "unit_summaries": unit_summaries,
        "days": slots,
    }
    if stages:
        plan["stages"] = stages
    save_plan(plan, pfile)

    artifacts: dict[str, dict | None] = {"plan": None, "guide": None}
    if not args.no_render:
        plan_md = render_plan_markdown(plan)
        artifacts["plan"] = write_rendered_output(
            plan_md,
            pdir / f"{plan_id}_学习计划.pdf",
            md_only=args.md_only,
            keep_md=args.keep_md,
            chrome=args.chrome,
        )
        if args.with_guide:
            if args.mode not in ("preview", "holiday"):
                sys.exit("错误：--with-guide 仅适用于预习计划（--mode preview / holiday）。")
            guide_md = render_preview_guide_markdown(plan)
            artifacts["guide"] = write_rendered_output(
                guide_md,
                pdir / f"{plan_id}_预习导学单.pdf",
                md_only=args.md_only,
                keep_md=args.keep_md,
                chrome=args.chrome,
            )

    out = {
        "plan_id": plan_id,
        "plan_file": str(pfile),
        "mode": plan["mode"],
        "relation": relation,
        "target": plan["target"],
        "schedule": plan["schedule"],
        "artifacts": artifacts,
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_list(args) -> int:
    child = resolve_child(args.child)
    root = plans_root(child["id"])
    items = []
    if root.exists():
        for d in sorted(root.iterdir(), reverse=True):
            pf = d / "plan.json"
            if not d.is_dir() or not pf.exists():
                continue
            pl = load_json(pf)
            if args.mode and pl.get("mode") != args.mode:
                continue
            active = [x for x in pl.get("days", []) if not x.get("is_rest")]
            done = [x for x in active if x.get("status") == "done"]
            items.append({
                "plan_id": pl["plan_id"],
                "mode": pl["mode"],
                "relation": pl.get("relation"),
                "title": pl.get("title"),
                "target": pl["target"]["code"],
                "subjects": pl["subjects"],
                "start_date": pl["schedule"]["start_date"],
                "end_date": pl["schedule"]["end_date"],
                "progress": f"{len(done)}/{len(active)}",
                "plan_file": str(pf),
            })
    print(json.dumps({"child": child["nickname"], "plans": items}, ensure_ascii=False, indent=2))
    return 0


def cmd_show(args) -> int:
    child = resolve_child(args.child)
    plan, _ = load_plan(child["id"], args.plan)
    days = plan["days"]
    if args.day is not None:
        days = [d for d in days if d["day_no"] == args.day]
    elif args.today:
        today_s = date.today().isoformat()
        days = [d for d in days if d["date"] == today_s]

    if args.json:
        out = dict(plan)
        if args.day is not None or args.today:
            out["days"] = days
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    print(f"# {plan['title']}（{plan['plan_id']}）")
    print(f"目标：{term_label(plan['target']['grade'], plan['target']['term'])} ｜ 周期：{plan['schedule']['start_date']} ～ {plan['schedule']['end_date']}")
    if not days:
        print("（指定筛选下暂无安排）")
        return 0
    for d in days:
        icon = STATUS_ICON.get(d.get("status", "pending"), "☐")
        print(f"\n- Day {d['day_no']} {d['date']} ({d['weekday']}) [{d['phase']}] {icon} {STATUS_CN.get(d.get('status', 'pending'))}")
        for t in d["tasks"]:
            print(f"  - {t['title']} ({t.get('minutes', 0)}分)")
    return 0


def _stage_grade_term(plan: dict, day: dict) -> tuple[int, str]:
    stage_name = day.get("stage")
    if plan.get("mode") == "holiday" and stage_name and plan.get("stages"):
        for st in plan["stages"]:
            if st.get("stage") == stage_name:
                return int(st["grade"]), st["term"]
    return int(plan["target"]["grade"]), plan["target"]["term"]


def _run_py_script(script_name: str, cli_args: list[str]) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-B", str(SCRIPTS_DIR / script_name), *cli_args]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def record_plan_activity(
    child_id: str,
    *,
    plan_id: str | None = None,
    day_no: int | None = None,
    exam_id: str = "",
    subject: str = "",
    score: float | None = None,
    total: float | None = None,
    rec_date: str | None = None,
    auto_checkin: bool = True,
) -> dict:
    """将一次练习记录回写到指定学习计划日（可选同步打卡为 done）。"""
    plan, pfile = load_plan(child_id, plan_id)
    comp_date = rec_date or date.today().isoformat()
    target_day = None
    if day_no is not None:
        for d in plan["days"]:
            if d["day_no"] == day_no:
                target_day = d
                break
        if target_day is None:
            sys.exit(f"错误：计划 {plan['plan_id']} 中没有 Day {day_no}")
    else:
        for d in plan["days"]:
            if d.get("date") == comp_date and not d.get("is_rest"):
                target_day = d
                break
        if target_day is None:
            for d in plan["days"]:
                if not d.get("is_rest") and d.get("status") != "done":
                    target_day = d
                    break
        if target_day is None:
            target_day = next((d for d in plan["days"] if not d.get("is_rest")), plan["days"][0])

    act: dict = {
        "date": comp_date,
        "exam_id": exam_id,
        "subject": subject,
        "score": clean_num(score) if score is not None else None,
        "total": clean_num(total) if total is not None else None,
    }
    target_day.setdefault("activities", []).append(act)
    if auto_checkin and target_day.get("status", "pending") == "pending":
        target_day["status"] = "done"
        target_day["completed_on"] = comp_date
    save_plan(plan, pfile)
    return {
        "plan_id": plan["plan_id"],
        "day_no": target_day["day_no"],
        "status": target_day.get("status", "pending"),
        "activity": act,
    }


def cmd_checkin(args) -> int:
    child = resolve_child(args.child)
    plan, pfile = load_plan(child["id"], args.plan)
    target_days = set(parse_int_spec(args.day))
    comp_date = args.date or date.today().isoformat()

    has_score = args.score is not None or args.total is not None
    if has_score:
        if args.score is None or args.total is None or not args.subject:
            sys.exit("错误：打卡同时记分须完整提供 --subject、--score、--total")
        if args.total <= 0 or args.score < 0 or args.score > args.total + 1e-9:
            sys.exit(f"错误：得分 {args.score} / 总分 {args.total} 不合法")

    matched = 0
    for d in plan["days"]:
        if d["day_no"] in target_days:
            matched += 1
            d["status"] = args.status
            d["completed_on"] = comp_date if args.status in ("done", "partial") else None
            if args.note is not None:
                d["note"] = args.note
    if matched == 0:
        sys.exit(f"错误：计划 {plan['plan_id']} 中没有 Day {sorted(target_days)}")

    save_plan(plan, pfile)

    logged_entry = None
    if has_score or args.exam_id or args.subject:
        for d_no in sorted(target_days):
            record_plan_activity(
                child["id"],
                plan_id=plan["plan_id"],
                day_no=d_no,
                exam_id=args.exam_id or "",
                subject=args.subject or "",
                score=args.score,
                total=args.total,
                rec_date=comp_date,
                auto_checkin=False,
            )
        if has_score:
            logged_entry = append_simple_record(
                child["id"],
                subject=args.subject,
                score=args.score,
                total=args.total,
                rec_date=comp_date,
                exam_id=args.exam_id or "",
                kind="plan_checkin",
                plan_id=plan["plan_id"],
                plan_day=sorted(target_days)[0],
            )
        plan, pfile = load_plan(child["id"], plan["plan_id"])

    rendered = None
    if args.rerender:
        rendered = write_rendered_output(
            render_plan_markdown(plan),
            pfile.parent / f"{plan['plan_id']}_学习计划.pdf",
            md_only=args.md_only,
            chrome=args.chrome,
        )
    active = [x for x in plan["days"] if not x.get("is_rest")]
    done = [x for x in active if x.get("status") == "done"]
    print(json.dumps({
        "plan_id": plan["plan_id"],
        "updated_days": sorted(target_days),
        "status": args.status,
        "progress": f"{len(done)}/{len(active)}",
        "logged_entry": logged_entry,
        "rendered": rendered,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_defer(args) -> int:
    if args.shift < 1:
        sys.exit("错误：--shift 必须 >= 1")
    child = resolve_child(args.child)
    plan, pfile = load_plan(child["id"], args.plan)
    from_day = args.from_day
    if from_day is None:
        pending = [d["day_no"] for d in plan["days"] if not d.get("is_rest") and d.get("status") != "done"]
        if not pending:
            sys.exit("该计划所有学习日已全部完成，无需顺延。")
        from_day = pending[0]

    shifted = []
    for d in plan["days"]:
        if d["day_no"] >= from_day:
            nd = date.fromisoformat(d["date"]) + timedelta(days=args.shift)
            d["date"] = nd.isoformat()
            d["weekday"] = WEEKDAY_CN[nd.weekday()]
            d["is_weekend"] = nd.weekday() >= 5
            shifted.append(d["day_no"])
    if not shifted:
        sys.exit(f"错误：没有满足 day_no >= {from_day} 的日程")

    plan["schedule"]["start_date"] = plan["days"][0]["date"]
    plan["schedule"]["end_date"] = plan["days"][-1]["date"]
    save_plan(plan, pfile)

    rendered = None
    if args.rerender:
        rendered = write_rendered_output(
            render_plan_markdown(plan),
            pfile.parent / f"{plan['plan_id']}_学习计划.pdf",
            md_only=args.md_only,
            chrome=args.chrome,
        )
    print(json.dumps({
        "plan_id": plan["plan_id"],
        "from_day": from_day,
        "shift_days": args.shift,
        "new_end_date": plan["schedule"]["end_date"],
        "rendered": rendered,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_render(args) -> int:
    child = resolve_child(args.child)
    plan, pfile = load_plan(child["id"], args.plan)
    day_filter = set(parse_int_spec(args.days)) if args.days else None
    if args.guide:
        md_text = render_preview_guide_markdown(plan, day_filter=day_filter)
        out_path = args.out or (pfile.parent / f"{plan['plan_id']}_预习导学单.pdf")
    else:
        md_text = render_plan_markdown(plan)
        out_path = args.out or (pfile.parent / f"{plan['plan_id']}_学习计划.pdf")

    res = write_rendered_output(
        md_text,
        out_path,
        md_only=args.md_only,
        keep_md=args.keep_md,
        chrome=args.chrome,
    )
    print(json.dumps({"plan_id": plan["plan_id"], "rendered": res}, ensure_ascii=False, indent=2))
    return 0


def cmd_materialize(args) -> int:
    child = resolve_child(args.child)
    plan, pfile = load_plan(child["id"], args.plan)
    day_filter = set(parse_int_spec(args.days)) if args.days else None
    all_day_nos = {d["day_no"] for d in plan["days"]}
    if day_filter is not None:
        missing = sorted(day_filter - all_day_nos)
        if missing:
            sys.exit(f"错误：计划 {plan['plan_id']} 中不存在 Day {missing}")

    target_days = [
        d for d in plan["days"]
        if not d.get("is_rest") and (day_filter is None or d["day_no"] in day_filter)
    ]
    if not target_days:
        sys.exit("错误：指定筛选下没有可物化的学习日（休息日不生成练习卷）")

    materials_root = pfile.parent / "materials"
    manual_tasks: list[dict] = []
    generated_count = 0
    days_processed = []

    manual_kinds = {
        "mistake_clear",
        "mock_exam",
        "final_recap",
        "preview_showcase",
        "preview_recap",
        "preview_consolidate",
    }

    for d in target_days:
        d_no = int(d["day_no"])
        days_processed.append(d_no)
        grade, term = _stage_grade_term(plan, d)
        day_dir = materials_root / f"day_{d_no:02d}"
        day_dir.mkdir(parents=True, exist_ok=True)
        day_mats: list[dict] = []
        seen_keys: set[tuple] = set()

        for task in d.get("tasks", []):
            kind = task.get("kind", "")
            subj = task.get("subject", "")
            unit = task.get("unit")
            title = task.get("title", "")

            if kind in manual_kinds or subj not in ("math", "chinese", "english"):
                manual_tasks.append({
                    "day_no": d_no,
                    "date": d["date"],
                    "kind": kind,
                    "subject": subj,
                    "unit": unit,
                    "title": title,
                    "reason": "需结合错题本重做/综合模考或课文导读完成（无纯模板自动出题）",
                    "companion_cmd": task.get("companion_cmd", ""),
                })
                continue

            if subj == "math":
                gen_type = "daily" if (kind in ("review_unit", "weak_drill") and unit is not None) else "oral"
            else:
                gen_type = "daily" if (kind in ("review_unit", "weak_drill") and unit is not None) else "dictation"

            dedup_key = (gen_type, subj, unit, grade, term)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            u_part = f"_u{unit}" if unit is not None else ""
            stem = f"day{d_no:02d}_{subj}{u_part}_{gen_type}"
            out_json = day_dir / f"{stem}.json"
            used_generator = None

            if subj == "math" and gen_type == "daily":
                res = _run_py_script("generate_daily_practice.py", [
                    "--subject", "math",
                    "--grade", str(grade),
                    "--term", term,
                    "--current-unit", str(unit),
                    "--count", "12",
                    "--child-id", child["id"],
                    "--child-nickname", child["nickname"],
                    "-o", str(out_json),
                ])
                if res.returncode == 0 and out_json.exists():
                    used_generator = "generate_daily_practice.py"
                else:
                    gen_type = "oral"
                    stem = f"day{d_no:02d}_{subj}{u_part}_oral"
                    out_json = day_dir / f"{stem}.json"

            if subj == "math" and gen_type == "oral":
                base_args = [
                    "--grade", str(grade),
                    "--term", term,
                    "--count", "15",
                    "--seed", str(d_no),
                    "--child-id", child["id"],
                    "--child-nickname", child["nickname"],
                    "-o", str(out_json),
                ]
                res = _run_py_script(
                    "generate_oral_math.py",
                    base_args + (["--units", str(unit)] if unit is not None else []),
                )
                if res.returncode != 0 and unit is not None:
                    # 几何/概念等非计算单元自动降级为本册热身口算
                    res = _run_py_script("generate_oral_math.py", base_args)
                if res.returncode == 0 and out_json.exists():
                    used_generator = "generate_oral_math.py"

            elif subj in ("chinese", "english"):
                if gen_type == "daily":
                    res = _run_py_script("generate_daily_practice.py", [
                        "--subject", subj,
                        "--grade", str(grade),
                        "--term", term,
                        "--current-unit", str(unit),
                        "--count", "10",
                        "--child-id", child["id"],
                        "--child-nickname", child["nickname"],
                        "-o", str(out_json),
                    ])
                    if res.returncode == 0 and out_json.exists():
                        used_generator = "generate_daily_practice.py"
                    else:
                        gen_type = "dictation"
                        stem = f"day{d_no:02d}_{subj}{u_part}_dictation"
                        out_json = day_dir / f"{stem}.json"

                if gen_type == "dictation":
                    d_args = [
                        "--subject", subj,
                        "--grade", str(grade),
                        "--term", term,
                        "--count", "8" if kind == "preview_item" else "10",
                        "--child-id", child["id"],
                        "--child-nickname", child["nickname"],
                        "-o", str(out_json),
                    ]
                    if unit is not None:
                        d_args.extend(["--units", str(unit)])
                    if subj == "chinese":
                        d_args.extend(["--mode", "writing"])
                    res = _run_py_script("generate_dictation.py", d_args)
                    if res.returncode != 0 and subj == "chinese" and unit is not None:
                        # 若该单元暂无写字表，尝试字词混合或识字表
                        d_args_mix = [x for x in d_args if x != "writing"]
                        idx_m = d_args_mix.index("--mode")
                        d_args_mix.insert(idx_m + 1, "mixed")
                        res = _run_py_script("generate_dictation.py", d_args_mix)
                    if res.returncode == 0 and out_json.exists():
                        used_generator = "generate_dictation.py"

            if not used_generator:
                manual_tasks.append({
                    "day_no": d_no,
                    "date": d["date"],
                    "kind": kind,
                    "subject": subj,
                    "unit": unit,
                    "title": title,
                    "reason": "该单元暂无足够词库/口算题可自动生成，请按导学步骤手动安排",
                    "companion_cmd": task.get("companion_cmd", ""),
                })
                continue

            mat_entry: dict = {
                "kind": gen_type,
                "subject": subj,
                "unit": unit,
                "grade": grade,
                "term": term,
                "generator": used_generator,
                "exam_json": str(out_json),
                "student_pdf": None,
                "answer_pdf": None,
                "student_md": None,
                "answer_md": None,
            }
            if not args.no_render:
                r_args = [
                    str(out_json),
                    "-o", str(day_dir),
                    "--flat",
                    "--stem", stem,
                    "--overwrite",
                ]
                if args.md_only:
                    r_args.append("--md-only")
                if args.chrome:
                    r_args.extend(["--chrome", args.chrome])
                r_res = _run_py_script("render_exam.py", r_args)
                if r_res.returncode != 0:
                    sys.exit(f"错误：渲染 {out_json} 失败：\n{r_res.stderr or r_res.stdout}")
                s_pdf = day_dir / f"{stem}_试卷.pdf"
                a_pdf = day_dir / f"{stem}_答案与评分.pdf"
                s_md = day_dir / f"{stem}_试卷.md"
                a_md = day_dir / f"{stem}_答案与评分.md"
                if s_pdf.exists():
                    mat_entry["student_pdf"] = str(s_pdf)
                if a_pdf.exists():
                    mat_entry["answer_pdf"] = str(a_pdf)
                if s_md.exists():
                    mat_entry["student_md"] = str(s_md)
                if a_md.exists():
                    mat_entry["answer_md"] = str(a_md)

            day_mats.append(mat_entry)
            generated_count += 1

        d["materials"] = day_mats

    plan["manual_tasks"] = manual_tasks
    plan["materials_summary"] = {
        "materials_root": str(materials_root),
        "days_processed": days_processed,
        "generated_count": generated_count,
        "manual_tasks_count": len(manual_tasks),
    }
    save_plan(plan, pfile)

    print(json.dumps({
        "plan_id": plan["plan_id"],
        "plan_file": str(pfile),
        "materials_root": str(materials_root),
        "days_processed": days_processed,
        "generated_count": generated_count,
        "manual_tasks_count": len(manual_tasks),
        "manual_tasks": manual_tasks,
    }, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="创建复习、预习或假期双轨学习计划（支持跨学期新知识预习）")
    p_create.add_argument("--child", required=True, help="孩子 id、昵称或别名")
    p_create.add_argument("--mode", required=True, choices=["review", "preview", "holiday"], help="review 复习 / preview 预习 / holiday 假期双轨")
    p_create.add_argument("--subjects", help="逗号分隔学科，如 math,chinese；二年级默认 math,chinese，三年级默认 math,chinese,english")
    p_create.add_argument("--grade", type=int, choices=[2, 3], help="目标年级（跨学期预习时显式指定，如二上预习二下/三上）")
    p_create.add_argument("--term", choices=["up", "down"], help="目标学期 up/down")
    p_create.add_argument("--next-term", action="store_true", help="自动按孩子当前学期的下一学期排期（如二上→二下，二下→三上）")
    p_create.add_argument("--units", help="单元范围，如 1,2 或 1-4")
    p_create.add_argument("--to-current", action="store_true", help="复习到孩子当前已学单元（含）")
    p_create.add_argument("--days", type=int, help="总日历天数（默认：跨学期或>3单元为14天，holiday为7+7=14天，否则7天）")
    p_create.add_argument("--review-days", type=int, help="holiday 模式复习阶段天数")
    p_create.add_argument("--preview-days", type=int, help="holiday 模式预习阶段天数")
    p_create.add_argument("--preview-grade", type=int, choices=[2, 3], help="holiday 模式预习阶段年级（默认顺延下一学期）")
    p_create.add_argument("--preview-term", choices=["up", "down"], help="holiday 模式预习阶段学期")
    p_create.add_argument("--preview-subjects", help="holiday 模式预习阶段学科（默认同 --subjects 或按预习年级推断）")
    p_create.add_argument("--start-date", help="开始日期 YYYY-MM-DD（默认今天）")
    p_create.add_argument("--daily-minutes", type=int, default=30, help="工作日每日预算分钟数（默认 30）")
    p_create.add_argument("--weekend-minutes", type=int, help="周末每日预算分钟数（默认同 --daily-minutes）")
    p_create.add_argument("--rest-days", help="休息日（不排学习任务），如 sun 或 sat,sun")
    p_create.add_argument("--title", help="自定义计划标题")
    p_create.add_argument("--with-guide", action="store_true", help="预习/假期计划同时生成可打印《预习导学单》")
    p_create.add_argument("--keep-md", action="store_true", help="渲染 PDF 后保留 .md")
    p_create.add_argument("--md-only", action="store_true", help="只输出 .md，不调用 Chrome")
    p_create.add_argument("--no-render", action="store_true", help="只保存 plan.json，不渲染")
    p_create.add_argument("--chrome", help="Chrome/Chromium/Edge 路径")
    p_create.add_argument("--json", action="store_true", help="输出 JSON")

    p_list = sub.add_parser("list", help="列出孩子的学习计划")
    p_list.add_argument("--child", required=True)
    p_list.add_argument("--mode", choices=["review", "preview", "holiday"])
    p_list.add_argument("--json", action="store_true")

    p_show = sub.add_parser("show", help="查看计划详情或当日任务")
    p_show.add_argument("--child", required=True)
    p_show.add_argument("--plan", help="计划 ID（默认最新计划）")
    p_show.add_argument("--day", type=int, help="只看第 N 天")
    p_show.add_argument("--today", action="store_true", help="只看今天日期的任务")
    p_show.add_argument("--json", action="store_true")

    p_check = sub.add_parser("checkin", help="打卡记录计划完成情况")
    p_check.add_argument("--child", required=True)
    p_check.add_argument("--plan", help="计划 ID（默认最新计划）")
    p_check.add_argument("--day", required=True, help="天数，如 1 或 1-3")
    p_check.add_argument("--status", default="done", choices=VALID_STATUSES)
    p_check.add_argument("--note", help="家长备注")
    p_check.add_argument("--date", help="完成日期 YYYY-MM-DD")
    p_check.add_argument("--exam-id", help="联动写入的试卷/练习 ID")
    p_check.add_argument("--subject", choices=["math", "chinese", "english"], help="联动记分学科")
    p_check.add_argument("--score", type=float, help="联动写入得分（须配合 --subject 和 --total）")
    p_check.add_argument("--total", type=float, help="联动写入总分")
    p_check.add_argument("--rerender", action="store_true", help="同步重渲计划 PDF/MD")
    p_check.add_argument("--md-only", action="store_true")
    p_check.add_argument("--chrome")

    p_def = sub.add_parser("defer", help="将未完成计划往后顺延 N 天")
    p_def.add_argument("--child", required=True)
    p_def.add_argument("--plan", help="计划 ID（默认最新计划）")
    p_def.add_argument("--from-day", type=int, help="从第几天起顺延（默认首个未完成学习日）")
    p_def.add_argument("--shift", type=int, default=1, help="顺延天数（默认 1）")
    p_def.add_argument("--rerender", action="store_true", help="同步重渲计划 PDF/MD")
    p_def.add_argument("--md-only", action="store_true")
    p_def.add_argument("--chrome")

    p_ren = sub.add_parser("render", help="重渲学习计划或预习导学单 PDF")
    p_ren.add_argument("--child", required=True)
    p_ren.add_argument("--plan", help="计划 ID（默认最新计划）")
    p_ren.add_argument("--guide", action="store_true", help="渲染《预习导学单》而不是计划总表")
    p_ren.add_argument("--days", help="导学单只渲染指定天数，如 1-5")
    p_ren.add_argument("-o", "--out", type=Path)
    p_ren.add_argument("--keep-md", action="store_true")
    p_ren.add_argument("--md-only", action="store_true")
    p_ren.add_argument("--chrome")

    p_mat = sub.add_parser("materialize", help="按计划任务批量生成每日口算/听写/练习材料及 PDF")
    p_mat.add_argument("--child", required=True)
    p_mat.add_argument("--plan", help="计划 ID（默认最新计划）")
    p_mat.add_argument("--days", help="只物化指定天数，如 1-3 或 1,3")
    p_mat.add_argument("--md-only", action="store_true", help="只输出 Markdown，不调用 Chrome")
    p_mat.add_argument("--no-render", action="store_true", help="只生成试卷 JSON，不渲染 PDF/MD")
    p_mat.add_argument("--chrome", help="Chrome/Chromium/Edge 路径")
    p_mat.add_argument("--json", action="store_true", help="输出 JSON")

    args = ap.parse_args()
    dispatch = {
        "create": cmd_create,
        "list": cmd_list,
        "show": cmd_show,
        "checkin": cmd_checkin,
        "defer": cmd_defer,
        "render": cmd_render,
        "materialize": cmd_materialize,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
