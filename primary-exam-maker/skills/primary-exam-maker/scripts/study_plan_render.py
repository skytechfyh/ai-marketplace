#!/usr/bin/env python3
"""学习计划与预习导学单的 Markdown 组装及 PDF 渲染模块。"""
from __future__ import annotations

import sys
from html import escape
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import render_pdf  # noqa: E402

SUBJECT_CN = {"math": "数学", "chinese": "语文", "english": "英语"}
GRADE_CN = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六"}
TERM_CN = {"up": "上", "down": "下"}
STATUS_ICON = {"done": "☑", "partial": "◐", "pending": "☐", "skipped": "—"}
STATUS_CN = {"done": "已完成", "partial": "部分完成", "pending": "待完成", "skipped": "已跳过"}
STAGE_CN = {"review": "巩固复习", "preview": "新知预习"}


def _term_label(grade: int, term: str) -> str:
    return f"{GRADE_CN.get(grade, str(grade))}年级{TERM_CN.get(term, term)}册"


def _chunk_chars(chars: list[str], size: int = 6) -> list[list[str]]:
    return [chars[i : i + size] for i in range(0, len(chars), size)]


def _sanitize_attr(val: str) -> str:
    return val.replace('"', "").replace("'", "")


def _render_diagnostics_block(diag: dict) -> list[str]:
    lines = [
        f"- **未掌握错题**：{diag.get('active_mistakes', 0)} 道（其中计划首日到期 {diag.get('due_mistakes', 0)} 道）",
    ]
    weak = diag.get("weak_units") or []
    if weak:
        w_strs = [
            f"{SUBJECT_CN.get(w['subject'], w['subject'])}第{w['unit']}单元（得分率 "
            f"{w['practice_rate'] if w['practice_rate'] is not None else '待测'}%，错题 {w['mistake_count']} 道）"
            for w in weak
        ]
        lines.append(f"- **薄弱优先单元**：{'；'.join(w_strs)}")
    else:
        lines.append("- **薄弱优先单元**：暂无低于 80% 的历史单元记录，按全范围均衡梳理并结合教材易错点排查。")
    return lines


def _render_unit_summaries_table(unit_summaries: list[dict]) -> list[str]:
    if not unit_summaries:
        return []
    lines = [
        "",
        "| 学科 | 单元 | 页码 | 教材学习目标 |",
        "|---|---|---|---|",
    ]
    for us in unit_summaries:
        lines.append(
            f"| {SUBJECT_CN.get(us['subject'], us['subject'])} | {us['title']} | "
            f"{us.get('page_span') or '-'} | {us.get('goal') or '-'} |"
        )
    return lines


def render_plan_markdown(plan: dict) -> str:
    child = plan["child"]
    target = plan["target"]
    cur = plan["current_at_creation"]
    sched = plan["schedule"]
    days = plan["days"]
    mode = plan["mode"]
    stages = plan.get("stages") or []

    active_days = [d for d in days if not d.get("is_rest")]
    done_days = [d for d in active_days if d.get("status") == "done"]
    if mode == "review":
        mode_cn = "复习计划"
    elif mode == "holiday":
        mode_cn = "假期双轨计划（巩固复习 + 新知预习）"
    else:
        mode_cn = "预习计划"

    rel_note = ""
    if mode != "holiday":
        if plan.get("relation") == "ahead":
            rel_note = (
                f"（跨学期超前新知预习：{_term_label(cur['grade'], cur['term'])} → "
                f"{_term_label(target['grade'], target['term'])}）"
            )
        elif plan.get("relation") == "behind":
            rel_note = (
                f"（跨册巩固回溯：{_term_label(cur['grade'], cur['term'])} → "
                f"{_term_label(target['grade'], target['term'])}）"
            )

    subj_names = "、".join(SUBJECT_CN.get(s, s) for s in plan["subjects"])
    stage_meta_line = ""
    if mode == "holiday" and stages:
        parts = []
        for st in stages:
            st_subjs = "、".join(SUBJECT_CN.get(s, s) for s in st.get("subjects", []))
            dr = st.get("day_range") or [1, 1]
            parts.append(
                f"{escape(st.get('label', STAGE_CN.get(st['stage'], st['stage'])))}："
                f"{escape(_term_label(st['grade'], st['term']))}（{escape(st_subjs)} · Day {dr[0]}–{dr[1]}）"
            )
        stage_meta_line = "<br><strong>双轨阶段</strong>：" + " ｜ ".join(parts)

    lines = [
        f"# {plan['title']}",
        "",
        "<div class='plan-meta-box'>",
        f"<strong>孩子</strong>：{escape(child['nickname'])}（当前推算 {escape(_term_label(cur['grade'], cur['term']))}） ｜ "
        f"<strong>目标册次</strong>：{escape(_term_label(target['grade'], target['term']))} {escape(rel_note)}<br>",
        f"<strong>计划类型</strong>：{mode_cn} ｜ <strong>学科</strong>：{subj_names} ｜ "
        f"<strong>周期</strong>：{sched['start_date']} ～ {sched['end_date']}（共 {sched['total_days']} 天，学习日 {sched['active_days']} 天 / 缓冲日 {sched['rest_days_count']} 天）<br>",
        f"<strong>时长预算</strong>：工作日 {sched['daily_minutes']} 分钟 / 周末 {sched['weekend_minutes']} 分钟 ｜ "
        f"<strong>当前进度</strong>：{len(done_days)} / {len(active_days)} 天已完成"
        f"{stage_meta_line}",
        "</div>",
        "",
    ]

    if mode == "review":
        lines.extend(["## 一、学情诊断与复习策略", ""])
        lines.extend(_render_diagnostics_block(plan.get("diagnostics", {})))
        lines.append("")
    elif mode == "holiday":
        lines.extend(["## 一、假期双轨诊断与衔接策略", ""])
        rev_stage = next((s for s in stages if s.get("stage") == "review"), None)
        pre_stage = next((s for s in stages if s.get("stage") == "preview"), None)
        if rev_stage:
            dr = rev_stage["day_range"]
            lines.append(
                f"- **阶段一 · 巩固复习（Day {dr[0]}–{dr[1]}）**：面向 **{_term_label(rev_stage['grade'], rev_stage['term'])}**，"
                "优先处理到期错题与薄弱单元。"
            )
        lines.extend(_render_diagnostics_block(plan.get("diagnostics", {})))
        if pre_stage:
            dr = pre_stage["day_range"]
            lines.append(
                f"- **阶段二 · 新知预习（Day {dr[0]}–{dr[1]}）**：面向 **{_term_label(pre_stage['grade'], pre_stage['term'])}**，"
                "仅做认读、算理理解与兴趣热身（**绝不修改孩子档案的当前进度**）。"
            )
            if cur["grade"] == 2 and pre_stage["grade"] == 3 and "english" in pre_stage.get("subjects", []):
                lines.append(
                    "- **三上英语启蒙提示**：译林版英语从三年级上册零基础起步，建议配合课本录音与 `generate_dictation.py --audio` 先磨耳朵、学字母。"
                )
        lines.extend(_render_unit_summaries_table(plan.get("unit_summaries") or []))
        lines.append("")
    else:
        lines.extend(["## 一、预习定位与衔接提示", ""])
        if plan.get("relation") == "ahead":
            lines.append(
                f"- **跨学期新知定位**：当前为 **{_term_label(cur['grade'], cur['term'])}**，"
                f"本计划面向 **{_term_label(target['grade'], target['term'])}** 新教材（已保留原学期进度不覆盖）。"
                "预习原则：**重看书、重算理、重认读，不硬做拔高难题**。"
            )
        if cur["grade"] == 2 and target["grade"] == 3 and "english" in plan["subjects"]:
            lines.append("- **三上英语启蒙提示**：译林版英语从三年级上册零基础起步，建议配合课本录音与 `generate_dictation.py --audio` 先磨耳朵、学字母。")
        lines.extend(_render_unit_summaries_table(plan.get("unit_summaries") or []))
        lines.append("")

    # 每日总览与打卡表
    lines.extend([
        "## 二、每日安排与打卡总表",
        "",
        "<table class='plan-table'>",
        "<thead><tr><th>天数</th><th>日期</th><th>阶段</th><th>当日任务</th><th>教材页码/重点</th><th>时长</th><th>打卡</th><th>家长签字</th></tr></thead>",
        "<tbody>",
    ])
    for d in days:
        task_titles = "<br>".join(escape(t["title"]) for t in d["tasks"])
        pages = "、".join(p for p in (t.get("page_span") for t in d["tasks"]) if p) or "-"
        icon = STATUS_ICON.get(d.get("status", "pending"), "☐")
        mins = f"{d['budget_minutes']}分" if not d.get("is_rest") else "缓冲"
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        lines.append(
            f"<tr><td>Day {d['day_no']}</td><td>{d['date'][5:]} {d['weekday']}</td>"
            f"<td>{escape(st_prefix + d['phase'])}</td><td>{task_titles}</td><td>{escape(pages)}</td>"
            f"<td>{mins}</td><td>{icon}</td><td></td></tr>"
        )
    lines.extend(["</tbody></table>", "", "## 三、每日执行明细", ""])

    for d in days:
        icon = STATUS_ICON.get(d.get("status", "pending"), "☐")
        status_txt = STATUS_CN.get(d.get("status", "pending"), "待完成")
        mins_txt = "弹性缓冲日" if d.get("is_rest") else f"约 {d['budget_minutes']} 分钟"
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        lines.extend([
            "<div class='plan-day'>",
            f"<div class='plan-day-head'><span>Day {d['day_no']} · {d['date']}（{d['weekday']}）｜ {escape(st_prefix + d['phase'])}</span>"
            f"<span>{mins_txt} · {icon} {status_txt}</span></div>",
        ])
        for t in d["tasks"]:
            p_tag = f"（{t['page_span']}）" if t.get("page_span") else ""
            m_tag = f"[{t['minutes']}分钟] " if t.get("minutes") else ""
            lines.append(f"<p><strong>{escape(m_tag + t['title'] + p_tag)}</strong></p>")
            if t.get("steps"):
                lines.append("<ul>")
                for st in t["steps"]:
                    lines.append(f"<li>{escape(st)}</li>")
                lines.append("</ul>")
            detail = t.get("detail") or {}
            if detail.get("prereqs"):
                lines.append(f"<p><small>前置旧知：{'；'.join(escape(x) for x in detail['prereqs'][:4])}</small></p>")
            if t.get("companion_cmd"):
                lines.append(f"<p><small>配套出题：<code>{escape(t['companion_cmd'])}</code></small></p>")
        if d.get("materials"):
            mat_names = [Path(m.get("student_pdf") or m.get("student_md") or m.get("exam_json") or "").name for m in d["materials"]]
            mat_names = [n for n in mat_names if n]
            if mat_names:
                lines.append(f"<p><small>已物化练习材料：{'、'.join(escape(n) for n in mat_names)}</small></p>")
        if d.get("activities"):
            act_strs = []
            for act in d["activities"]:
                s_name = SUBJECT_CN.get(act.get("subject", ""), act.get("subject", ""))
                if act.get("score") is not None and act.get("total"):
                    act_strs.append(f"{s_name} {act['score']}/{act['total']}（{act.get('date', '')}）")
                elif act.get("exam_id"):
                    act_strs.append(f"{s_name} {act['exam_id']}（{act.get('date', '')}）")
            if act_strs:
                lines.append(f"<p><small>已完成练习回写：{'；'.join(escape(x) for x in act_strs)}</small></p>")
        if d.get("note"):
            lines.append(f"<p><small>备注：{escape(d['note'])}</small></p>")
        lines.append("</div>")

    return "\n".join(lines) + "\n"


def render_preview_guide_markdown(plan: dict, day_filter: set[int] | None = None) -> str:
    if plan["mode"] not in ("preview", "holiday"):
        sys.exit("错误：只有 `preview`（预习计划）或 `holiday`（假期双轨计划）才能生成预习导学单。")
    child = plan["child"]
    target = plan["target"]
    if plan["mode"] == "holiday":
        pre_stage = next((s for s in plan.get("stages") or [] if s.get("stage") == "preview"), None)
        guide_grade = pre_stage["grade"] if pre_stage else target["grade"]
        guide_term = pre_stage["term"] if pre_stage else target["term"]
        selected_days = [
            d for d in plan["days"]
            if not d.get("is_rest")
            and d.get("stage") == "preview"
            and (day_filter is None or d["day_no"] in day_filter)
        ]
    else:
        guide_grade = target["grade"]
        guide_term = target["term"]
        selected_days = [
            d for d in plan["days"]
            if not d.get("is_rest") and (day_filter is None or d["day_no"] in day_filter)
        ]

    lines = [
        f"# {child['nickname']} · {_term_label(guide_grade, guide_term)}预习导学单",
        "",
        f"> 对应计划：`{plan['plan_id']}` ｜ 使用方法：每天按页码先看教材再勾框完成，**只做基础认读与理解，遇到卡壳直接标在疑问框里带去课堂**。",
        "",
    ]
    if not selected_days:
        sys.exit("错误：指定的天数范围内没有可生成的预习学习日。")

    for d_idx, d in enumerate(selected_days):
        if d_idx > 0:
            lines.append("<div class='pagebreak'></div>\n")
        lines.append(f"## Day {d['day_no']} · {d['date']}（{d['weekday']}）｜ {d['phase']}（约 {d['budget_minutes']} 分钟）")
        lines.append("")

        for t in d["tasks"]:
            subj = t["subject"]
            detail = t.get("detail") or {}
            lines.append("<div class='guide-card'>")
            p_tag = f"（教材 {t['page_span']}）" if t.get("page_span") else ""
            lines.append(f"<h3>{escape(t['title'] + p_tag)}</h3>")

            if t["kind"] in ("preview_recap", "preview_showcase", "preview_consolidate") or subj == "general":
                lines.append("<ul>")
                for st in t.get("steps", []):
                    lines.append(f"<li>☐ {escape(st)}</li>")
                lines.append("</ul>")
                lines.append("\n{{workspace h=18 label=\"今日复盘记录 / 我的收获：\"}}\n")
                lines.append("</div>")
                continue

            if subj == "chinese":
                lines.append("<p>☐ 朗读课文第 1 遍 &nbsp;&nbsp; ☐ 朗读课文第 2 遍（读准字音） &nbsp;&nbsp; ☐ 标出自然段序号</p>")
                lit = detail.get("literacy") or []
                poly = set(detail.get("polyphones") or [])
                if lit:
                    annotated = [f"{ch}(多音字)" if ch in poly else ch for ch in lit]
                    lines.append(f"<p><strong>识字表认读（{len(lit)} 字）</strong>：<span class='char-list'>{' '.join(escape(x) for x in annotated)}</span></p>")
                wrt = detail.get("writing") or []
                if wrt:
                    lines.append(f"<p><strong>写字表描红与临写（{len(wrt)} 字，先描红再空写 1 遍）</strong>：</p>")
                    for grp in _chunk_chars(wrt, 6):
                        spaced = _sanitize_attr(" ".join(grp))
                        n_boxes = len(grp) * 2
                        lines.append(f"\n{{{{tianzige n={n_boxes} chars=\"{spaced}\"}}}}\n")
                wds = detail.get("words") or []
                if wds:
                    lines.append(f"<p><strong>词语表认读（{len(wds)} 词）</strong>：{'、'.join(escape(w) for w in wds)}</p>")
                lines.append("\n{{workspace h=16 label=\"预习小问题 / 我喜欢的句子：\"}}\n")

            elif subj == "math":
                prereqs = detail.get("prereqs") or []
                if prereqs:
                    lines.append("<p><strong>前置旧知唤醒</strong>：</p><ul>")
                    for pr in prereqs[:4]:
                        lines.append(f"<li>☐ {escape(pr)}</li>")
                    lines.append("</ul>")
                kps = detail.get("kps") or []
                if kps:
                    lines.append("<p><strong>本课新知看书重点</strong>：</p><ul>")
                    for kp in kps:
                        lines.append(f"<li>☐ {escape(kp['name'])}（目标：{escape(kp.get('level', ''))}）</li>")
                    lines.append("</ul>")
                lines.append("<p><strong>看书自评</strong>：☐ 看懂例题思路 &nbsp;&nbsp; ☐ 能用自己的话讲给家长听 &nbsp;&nbsp; ☐ 试做例题后基础练习 &nbsp;&nbsp; ☐ 有疑问待问</p>")
                lines.append("\n{{workspace h=24 label=\"试一试 / 算理或疑问记录：\"}}\n")

            elif subj == "english":
                if detail.get("big_question"):
                    lines.append(f"<p><strong>Big Question</strong>：{escape(detail['big_question'])}</p>")
                if detail.get("focus"):
                    lines.append(f"<p><strong>Letters / Sounds in focus</strong>：{escape(detail['focus'])}</p>")
                words = detail.get("words") or []
                if words:
                    lines.append(f"<p><strong>核心词汇认读（{len(words)} 个）</strong>：</p><div class='word-grid'>")
                    for w in words:
                        star = "★" if w.get("core") else ""
                        lines.append(f"<span>☐ <strong>{escape(w['en'])}</strong>{star} {escape(w.get('zh', ''))}</span>")
                    lines.append("</div>")
                lines.append("<p><strong>四线三格规范描摹与听读打卡</strong>（☐ 听读 2 遍 &nbsp;&nbsp; ☐ 开口对话 1 次）：</p>")
                lines.append("\n{{fourline rows=2}}\n")

            lines.append("</div>")
        lines.append("")

    return "\n".join(lines) + "\n"


def write_rendered_output(
    md_text: str,
    out_pdf: Path,
    *,
    md_only: bool = False,
    keep_md: bool = False,
    chrome: str | None = None,
) -> dict:
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    md_path = out_pdf.with_suffix(".md")
    result = {"pdf": None, "md": None}
    if md_only:
        md_path.write_text(md_text, encoding="utf-8")
        result["md"] = str(md_path)
        return result
    try:
        render_pdf.render_md_text_to_pdf(md_text, out_pdf, chrome=chrome)
    except RuntimeError as e:
        sys.exit(str(e))
    result["pdf"] = str(out_pdf)
    if keep_md:
        md_path.write_text(md_text, encoding="utf-8")
        result["md"] = str(md_path)
    return result
