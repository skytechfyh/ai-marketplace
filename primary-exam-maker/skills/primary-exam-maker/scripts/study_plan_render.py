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


def render_plan_markdown(plan: dict, *, dev_hints: bool = False) -> str:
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
        lines.extend(_render_unit_summaries_table(plan.get("unit_summaries") or []))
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
                cli_hint = "（配套音频命令：<code>generate_dictation.py --audio</code>）" if dev_hints else ""
                lines.append(
                    "- **三上英语启蒙提示**：译林版英语从三年级上册零基础起步，建议配合课本点读或听读音频先磨耳朵、学字母，不急于默写。"
                    + cli_hint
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
            cli_hint = "（配套音频命令：<code>generate_dictation.py --audio</code>）" if dev_hints else ""
            lines.append(
                "- **三上英语启蒙提示**：译林版英语从三年级上册零基础起步，建议配合课本点读或听读音频先磨耳朵、学字母，不急于默写。"
                + cli_hint
            )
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
        d_no = d["day_no"]
        lines.append(
            f"<tr><td><a class='toc-link' href='#plan-day-{d_no}'>Day {d_no}</a>"
            f"<br><small><a class='toc-link' href='#plan-day-{d_no}'><span class='toc-page' data-toc-ref='plan-day-{d_no}'>—</span></a></small></td>"
            f"<td>{d['date'][5:]} {d['weekday']}</td>"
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
            f"<h3 id='plan-day-{d['day_no']}' class='plan-day-head'><span>Day {d['day_no']} · {d['date']}（{d['weekday']}）｜ {escape(st_prefix + d['phase'])}</span>"
            f" <span>{mins_txt} · {icon} {status_txt}</span></h3>",
        ])
        for t in d["tasks"]:
            p_tag = f"（{t['page_span']}）" if t.get("page_span") else ""
            rec_mins = t.get("recommended_minutes")
            if rec_mins and rec_mins > (t.get("minutes") or 0):
                m_tag = f"[{t['minutes']}分钟｜建议预留 {rec_mins} 分钟] "
            elif t.get("minutes"):
                m_tag = f"[{t['minutes']}分钟] "
            else:
                m_tag = ""
            lines.append(f"<p><strong>{escape(m_tag + t['title'] + p_tag)}</strong></p>")
            if t.get("steps"):
                lines.append("<ul>")
                for st in t["steps"]:
                    lines.append(f"<li>{escape(st)}</li>")
                lines.append("</ul>")
            detail = t.get("detail") or {}
            if detail.get("prereqs"):
                lines.append(f"<p><small>前置旧知：{'；'.join(escape(x) for x in detail['prereqs'][:4])}</small></p>")
            if dev_hints and t.get("companion_cmd"):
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


def _format_day_heading(d: dict, *, heading_level: int = 2, anchor_id: str | None = None) -> str:
    lvl = max(1, min(6, heading_level))
    prefix = f"{'#' * lvl} Day {d['day_no']} · "
    rest = f"{d['date']}（{d['weekday']}）｜ {d['phase']}（约 {d['budget_minutes']} 分钟）"
    if anchor_id:
        return f'{prefix}<span id="{escape(anchor_id, quote=True)}"></span>{rest}'
    return f"{prefix}{rest}"


def _render_guide_toc_lines(selected_days: list[dict]) -> list[str]:
    """多日导学卡/预习导学单首页生成带页码与跳转链接的目录总表。"""
    if len(selected_days) <= 1:
        return []
    lines = [
        "## 导学日程目录",
        "",
        "<table class='bundle-summary-table'>",
        "<thead><tr><th>天数</th><th>日期</th><th>阶段主题</th><th>导学内容</th><th>建议用时</th><th class='toc-page-col'>页码</th></tr></thead>",
        "<tbody>",
    ]
    for d in selected_days:
        d_no = d["day_no"]
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        task_titles = "；".join(escape(t["title"]) for t in d.get("tasks") or []) or "-"
        lines.append(
            f"<tr><td><a class='toc-link' href='#guide-day-{d_no}'>Day {d_no}</a></td>"
            f"<td>{d['date'][5:]} {d['weekday']}</td>"
            f"<td>{escape(st_prefix + d['phase'])}</td>"
            f"<td>{task_titles}</td>"
            f"<td>约 {d.get('budget_minutes', 0)} 分钟</td>"
            f"<td class='toc-page-col'><a class='toc-link' href='#guide-day-{d_no}'><span class='toc-page' data-toc-ref='guide-day-{d_no}'>—</span></a></td></tr>"
        )
    lines.extend(["</tbody></table>", "", "<div class='pagebreak'></div>", ""])
    return lines


def render_preview_guide_day_markdown(
    plan: dict,
    d: dict,
    *,
    heading_level: int = 2,
    anchor_id: str | None = None,
) -> list[str]:
    """渲染预习计划（或假期双轨预习段）单日的《预习导学单》。"""
    lines = [
        _format_day_heading(d, heading_level=heading_level, anchor_id=anchor_id),
        "",
    ]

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
            lines.append(
                "<p>☐ 朗读课文第 1 遍 &nbsp;&nbsp; ☐ 朗读课文第 2 遍（读准字音） &nbsp;&nbsp; "
                "☐ 标出自然段序号 &nbsp;&nbsp; ☐ 圈出识字表生字并对照课文注音认读</p>"
            )
            kps = detail.get("kps") or []
            if kps:
                kp_txt = "、".join(escape(k["name"]) for k in kps[:3] if k.get("name"))
                if kp_txt:
                    lines.append(f"<p><small><strong>本课初读重点</strong>：{kp_txt}</small></p>")
            lit = detail.get("literacy") or []
            poly = set(detail.get("polyphones") or [])
            if lit:
                annotated = [f"{ch}(多音字)" if ch in poly else ch for ch in lit]
                lines.append(
                    f"<p><strong>识字表认读（{len(lit)} 字）</strong>：<span class='char-list'>{' '.join(escape(x) for x in annotated)}</span>"
                    " <small>（对照课文对应页码注音指读 2 遍，不要求默写）</small></p>"
                )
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
            err_types = detail.get("error_types") or []
            if err_types:
                lines.append(f"<p><small><strong>看书特别留意</strong>：{'；'.join(escape(e) for e in err_types[:3])}</small></p>")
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
            lines.append("<p><strong>四线三格规范描摹与听读打卡</strong>（☐ 听读 2 遍 &nbsp;&nbsp; ☐ 跟读对话并和家长问答 1 句）：</p>")
            lines.append("\n{{fourline rows=2}}\n")

        lines.append("</div>")
    return lines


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

    lines.extend(_render_guide_toc_lines(selected_days))

    for d_idx, d in enumerate(selected_days):
        if d_idx > 0:
            lines.append("<div class='pagebreak'></div>\n")
        lines.extend(
            render_preview_guide_day_markdown(
                plan, d, heading_level=2, anchor_id=f"guide-day-{d['day_no']}"
            )
        )
        lines.append("")

    return "\n".join(lines) + "\n"


def render_review_guide_day_markdown(
    plan: dict,
    d: dict,
    *,
    heading_level: int = 2,
    anchor_id: str | None = None,
) -> list[str]:
    """渲染复习计划单日的《复习导学卡》（含教材重点、易错提醒与考前急救锦囊）。"""
    lines = [
        _format_day_heading(d, heading_level=heading_level, anchor_id=anchor_id),
        "",
    ]
    for t in d.get("tasks") or []:
        subj = t.get("subject", "general")
        kind = t.get("kind", "")
        detail = t.get("detail") or {}
        p_tag = f"（教材 {t['page_span']}）" if t.get("page_span") else ""
        lines.append("<div class='review-guide-card'>")
        lines.append(f"<h3>{escape(t['title'] + p_tag)}</h3>")

        if kind == "final_recap":
            lines.append("<p><strong>《考前急救锦囊》 · 高频失分点最后排查：</strong></p><ul>")
            for st in t.get("steps") or []:
                lines.append(f"<li>☐ {escape(st)}</li>")
            lines.append("</ul>")
            pitfalls = detail.get("pitfalls") or []
            if pitfalls:
                lines.append("<div class='mistake-alert'><strong>考场自检口诀</strong>：")
                lines.append("<ul>")
                for pf in pitfalls:
                    lines.append(f"<li>{escape(pf)}</li>")
                lines.append("</ul></div>")
            lines.append("\n{{workspace h=18 label=\"我的考前易错备忘 / 需要再看一眼的题：\"}}\n")
            lines.append("</div>")
            continue

        if kind == "mistake_clear":
            lines.append("<p><strong>三步清错法</strong>：☐ 1. 遮住原答案重做 &nbsp; ☐ 2. 口述错因与关键条件 &nbsp; ☐ 3. 完成同构与迁移变式</p>")
            m_list = detail.get("mistakes") or []
            if m_list:
                lines.append("<div class='mistake-alert'><strong>今日重点攻克错题</strong>：<ul>")
                for m in m_list:
                    mid = m.get("id", "")
                    etype = m.get("error_type") or "待归因"
                    unit_tag = f"第{m['unit']}单元" if m.get("unit") is not None else "综合"
                    stem_txt = m.get("stem") or ""
                    lines.append(f"<li><code>{escape(mid)}</code>（{escape(unit_tag)} · {escape(etype)}）：{escape(stem_txt)}</li>")
                lines.append("</ul></div>")
            elif t.get("steps"):
                lines.append("<ul>")
                for st in t["steps"]:
                    lines.append(f"<li>☐ {escape(st)}</li>")
                lines.append("</ul>")
            lines.append("\n{{workspace h=18 label=\"错因口述要点 / 自编一道防错提示：\"}}\n")
            lines.append("</div>")
            continue

        if kind == "mock_exam":
            rec = t.get("recommended_minutes") or t.get("minutes") or 50
            lines.append(f"<p><strong>全真模拟要求</strong>：建议整块留足 <strong>{rec} 分钟</strong> 独立完成（不翻书、不打断），做完后自查 5 分钟。</p>")
            if t.get("steps"):
                lines.append("<ul>")
                for st in t["steps"]:
                    lines.append(f"<li>☐ {escape(st)}</li>")
                lines.append("</ul>")
            lines.append("</div>")
            continue

        if subj == "math":
            kps = detail.get("kps") or []
            if kps:
                lines.append("<p><strong>核心知识点回顾</strong>：</p><ul>")
                for kp in kps:
                    lvl = f"（{kp['level']}）" if kp.get("level") else ""
                    lines.append(f"<li>☐ {escape(kp['name'] + lvl)}</li>")
                lines.append("</ul>")
            lines.append("<p><strong>做题顺序</strong>：☐ 回顾课本例题算理 &nbsp; ☐ 完成今日练习单（基础计算 + 解决问题） &nbsp; ☐ 讲清楚解题思路</p>")
        elif subj == "chinese":
            cf = detail.get("chinese_focus") or {}
            if cf.get("writing"):
                lines.append(f"<p><strong>会写字过关（{len(cf['writing'])} 字）</strong>：<span class='char-list'>{' '.join(escape(x) for x in cf['writing'])}</span></p>")
            if cf.get("words"):
                lines.append(f"<p><strong>高频词语（{len(cf['words'])} 词）</strong>：{'、'.join(escape(x) for x in cf['words'])}</p>")
            if cf.get("polyphones"):
                lines.append(f"<p><strong>易错多音字</strong>：{'、'.join(escape(x) for x in cf['polyphones'])}</p>")
            if cf.get("literacy"):
                lines.append(f"<p><strong>识字认读（{len(cf['literacy'])} 字）</strong>：{' '.join(escape(x) for x in cf['literacy'][:24])}</p>")
            lines.append("<p><strong>复习任务</strong>：☐ 朗读/背诵重点段 &nbsp; ☐ 完成今日《看拼音写词语 + 微阅读》练习单</p>")
        elif subj == "english":
            ef = detail.get("english_focus") or {}
            if ef.get("focus"):
                lines.append(f"<p><strong>Letters / Sounds</strong>：{escape(ef['focus'])}</p>")
            words = ef.get("words") or []
            if words:
                lines.append(f"<p><strong>核心词汇（{len(words)} 词）</strong>：</p><div class='word-grid'>")
                for w in words:
                    lines.append(f"<span>☐ <strong>{escape(w['en'])}</strong> {escape(w.get('zh', ''))}</span>")
                lines.append("</div>")
            if t.get("steps"):
                lines.append("<ul>")
                for st in t["steps"]:
                    lines.append(f"<li>☐ {escape(st)}</li>")
                lines.append("</ul>")
        else:
            if t.get("steps"):
                lines.append("<ul>")
                for st in t["steps"]:
                    lines.append(f"<li>☐ {escape(st)}</li>")
                lines.append("</ul>")

        m_list = detail.get("mistakes") or []
        if m_list:
            lines.append(f"<div class='mistake-alert'><strong>本单元待清错题（{len(m_list)} 道）</strong>：<ul>")
            for m in m_list:
                lines.append(f"<li><code>{escape(m.get('id', ''))}</code>（{escape(m.get('error_type') or '待归因')}）：{escape(m.get('stem') or '')}</li>")
            lines.append("</ul></div>")
        lines.append("</div>")

    return lines


def render_review_guide_markdown(plan: dict, day_filter: set[int] | None = None) -> str:
    """渲染《复习导学卡》（支持 review 模式或 holiday 模式的复习阶段）。"""
    if plan["mode"] not in ("review", "holiday"):
        sys.exit("错误：只有 `review`（复习计划）或 `holiday`（假期双轨计划）才能生成复习导学卡。")
    child = plan["child"]
    target = plan["target"]
    if plan["mode"] == "holiday":
        rev_stage = next((s for s in plan.get("stages") or [] if s.get("stage") == "review"), None)
        rev_grade = rev_stage["grade"] if rev_stage else target["grade"]
        rev_term = rev_stage["term"] if rev_stage else target["term"]
        selected_days = [
            d for d in plan["days"]
            if not d.get("is_rest")
            and d.get("stage") == "review"
            and (day_filter is None or d["day_no"] in day_filter)
        ]
    else:
        rev_grade = target["grade"]
        rev_term = target["term"]
        selected_days = [
            d for d in plan["days"]
            if not d.get("is_rest") and (day_filter is None or d["day_no"] in day_filter)
        ]

    if not selected_days:
        sys.exit("错误：指定的天数范围内没有可生成的复习学习日。")

    lines = [
        f"# {child['nickname']} · {_term_label(rev_grade, rev_term)}复习导学卡",
        "",
        f"> 对应计划：`{plan['plan_id']}` ｜ 使用方式：每天先看 2 分钟导学重点与错题提醒，再独立完成当日练习单。",
        "",
    ]
    lines.extend(_render_guide_toc_lines(selected_days))
    for d_idx, d in enumerate(selected_days):
        if d_idx > 0:
            lines.append("<div class='pagebreak'></div>\n")
        lines.extend(
            render_review_guide_day_markdown(
                plan, d, heading_level=2, anchor_id=f"guide-day-{d['day_no']}"
            )
        )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _shift_markdown_headings(md_text: str, shift: int = 1) -> str:
    """将文本中的 Markdown 标题层级整体下移，避免嵌入合订本时顶层标题冲突。"""
    out = []
    for ln in md_text.splitlines():
        if ln.startswith("#"):
            hashes = len(ln) - len(ln.lstrip("#"))
            if 1 <= hashes <= 6 and (len(ln) == hashes or ln[hashes] == " "):
                new_h = "#" * min(6, hashes + shift)
                out.append(new_h + ln[hashes:])
                continue
        out.append(ln)
    return "\n".join(out).rstrip() + "\n"


def render_bundle_markdowns(
    plan: dict,
    day_worksheets: list[dict],
    *,
    include_guide: bool = True,
) -> tuple[str, str]:
    """生成严格分离的孩子版学习册与家长版答案与指导册 Markdown（兼容 review / preview / holiday）。

    day_worksheets: [{"day": day_dict, "worksheets": [{"title": str, "subject_cn": str, "minutes": int, "data": exam_dict}]}]
    """
    import render_exam  # noqa: E402

    child = plan["child"]
    target = plan["target"]
    cur = plan.get("current_at_creation") or target
    sched = plan["schedule"]
    mode = plan.get("mode", "review")
    stages = plan.get("stages") or []
    term_txt = _term_label(target["grade"], target["term"])
    subj_names = "、".join(SUBJECT_CN.get(s, s) for s in plan["subjects"])

    if mode == "preview":
        s_title = f"{child['nickname']} · {term_txt}预习导学与热身册（孩子版）"
        p_title = f"{child['nickname']} · {term_txt}预习指导与参考答案（家长版）"
        s_usage = "每天先对照导学单看教材并勾框认读，再完成 5–10 分钟轻热身（重理解、不追求默写满分或拔高难题），不会的地方标在疑问框里。"
        p_usage = "每日热身单均配紧凑答案与看书引导话术，帮家长 3 分钟定位重点、陪孩子用口头复述检验预习理解度。"
        p_sec1_heading = "## 一、预习定位与单元页码总览"
    elif mode == "holiday":
        s_title = f"{child['nickname']} · {term_txt}假期双轨学习册（孩子版）"
        p_title = f"{child['nickname']} · {term_txt}假期双轨指导与答案册（家长版）"
        s_usage = "前半段先巩固复习已学知识与薄弱点，后半段按预习导学单看新教材、做轻热身；每天做完后请家长核对《家长版指导与答案册》。"
        p_usage = "前半段聚焦复习清错与模考讲评，后半段提供预习轻热身参考答案与导学指引；日常练习单均采用紧凑排版方便快速核对。"
        p_sec1_heading = "## 一、假期双轨诊断与单元页码总览"
    else:
        s_title = f"{child['nickname']} · {term_txt}复习练习册（孩子版）"
        p_title = f"{child['nickname']} · {term_txt}复习答案与指导册（家长版）"
        s_usage = "每天先用 2 分钟阅读导学重点，再独立完成当日练习单；做完后请家长核对《家长版答案与指导册》。"
        p_usage = "日常练习单与清错单提供紧凑答案与讲评要点，帮家长 3 分钟快速核对；全真模拟卷附完整评分细则与家长阅卷表。"
        p_sec1_heading = "## 一、学情诊断与单元页码定位"

    # 1. 孩子版学习册（严禁出现任何参考答案、评分细则、CLI 命令）
    s_lines = [
        f"# {s_title}",
        "",
        "<div class='plan-meta-box'>",
        f"<strong>孩子</strong>：{escape(child['nickname'])} ｜ <strong>范围</strong>：{escape(term_txt)}（{escape(subj_names)}）<br>",
        f"<strong>周期</strong>：{sched['start_date']} ～ {sched['end_date']} ｜ "
        f"<strong>对应计划</strong>：<code>{escape(plan['plan_id'])}</code><br>",
        f"<strong>使用说明</strong>：{s_usage}",
        "</div>",
        "",
        "## 练习日程目录",
        "",
        "<table class='bundle-summary-table'>",
        "<thead><tr><th>天数</th><th>日期</th><th>阶段主题</th><th>包含练习单</th><th>建议用时</th><th class='toc-page-col'>页码</th><th>完成打卡</th></tr></thead>",
        "<tbody>",
    ]
    for entry in day_worksheets:
        d = entry["day"]
        d_no = d["day_no"]
        ws_list = entry.get("worksheets") or []
        if ws_list:
            ws_titles = "<br>".join(
                f"<a class='toc-link' href='#day-{d_no}-ws-{ws_idx}'>{escape(ws['title'])}</a> "
                f"<span class='toc-page-inline'>(<span class='toc-page' data-toc-ref='day-{d_no}-ws-{ws_idx}'>—</span>)</span>"
                for ws_idx, ws in enumerate(ws_list, start=1)
            )
        else:
            ws_titles = "导学/自主复盘"
        mins_sum = sum(int(ws.get("minutes") or 0) for ws in ws_list) or d.get("budget_minutes", 0)
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        s_lines.append(
            f"<tr><td><a class='toc-link' href='#day-{d_no}'>Day {d_no}</a></td><td>{d['date'][5:]} {d['weekday']}</td>"
            f"<td>{escape(st_prefix + d['phase'])}</td><td>{ws_titles}</td><td>约 {mins_sum} 分钟</td>"
            f"<td class='toc-page-col'><a class='toc-link' href='#day-{d_no}'><span class='toc-page' data-toc-ref='day-{d_no}'>—</span></a></td>"
            f"<td>☐</td></tr>"
        )
    s_lines.extend(["</tbody></table>", ""])

    for entry in day_worksheets:
        d = entry["day"]
        d_no = d["day_no"]
        is_preview_day = (mode == "preview") or (d.get("stage") == "preview")
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        has_day_guide = include_guide and not d.get("is_rest")
        s_lines.append("<div class='pagebreak'></div>")
        s_lines.append("")
        if has_day_guide:
            if is_preview_day:
                s_lines.extend(
                    render_preview_guide_day_markdown(plan, d, heading_level=2, anchor_id=f"day-{d_no}")
                )
            else:
                s_lines.extend(
                    render_review_guide_day_markdown(plan, d, heading_level=2, anchor_id=f"day-{d_no}")
                )
            s_lines.append("")
        else:
            s_lines.append(
                f"<h2 id='day-{d_no}' class='bundle-day-heading'>Day {d_no} · {d['date']}（{d['weekday']}）｜ {escape(st_prefix + d['phase'])}</h2>"
            )
            s_lines.append("")
        for ws_idx, ws in enumerate(entry.get("worksheets") or [], start=1):
            if has_day_guide or ws_idx > 1:
                s_lines.append("<div class='pagebreak'></div>")
                s_lines.append("")
            mins_hint = f"建议 {ws['minutes']} 分钟" if ws.get("minutes") else f"约 {d.get('budget_minutes', 20)} 分钟"
            banner = f"Day {d_no} · {d['date']}（{d['weekday']}）｜ {st_prefix}{d['phase']} ｜ {mins_hint}"
            s_lines.append(
                render_exam.build_student_md(
                    ws["data"],
                    day_banner=banner,
                    heading_level=3,
                    title_id=f"day-{d_no}-ws-{ws_idx}",
                ).rstrip()
            )
            s_lines.append("")

    # 2. 家长版答案与指导册（先给汇总/定位与诊断，再按天输出紧凑/完整答案）
    p_lines = [
        f"# {p_title}",
        "",
        "<div class='plan-meta-box'>",
        f"<strong>孩子</strong>：{escape(child['nickname'])} ｜ <strong>范围</strong>：{escape(term_txt)}（{escape(subj_names)}）<br>",
        f"<strong>周期</strong>：{sched['start_date']} ～ {sched['end_date']} ｜ "
        f"<strong>对应计划</strong>：<code>{escape(plan['plan_id'])}</code><br>",
        f"<strong>家长使用指南</strong>：{p_usage}",
        "</div>",
        "",
        p_sec1_heading,
        "",
    ]
    if mode == "preview":
        if plan.get("relation") == "ahead":
            p_lines.append(
                f"- **跨学期新知定位**：当前为 **{_term_label(cur['grade'], cur['term'])}**，"
                f"本册面向 **{_term_label(target['grade'], target['term'])}** 新教材（已保留原学期进度不覆盖）。"
                "预习原则：**重看书、重算理、重认读，不硬做拔高难题或未学单元盲拼听写**。"
            )
        else:
            p_lines.append("- **预习原则**：先看教材例题与生字注音，再完成 5–10 分钟轻热身，以激发兴趣、带着问题进课堂为目标。")
        if cur["grade"] == 2 and target["grade"] == 3 and "english" in plan["subjects"]:
            p_lines.append("- **三上英语启蒙提示**：译林版英语从三年级上册零基础起步，建议配合课本点读或听读音频先磨耳朵、学字母。")
    elif mode == "holiday":
        rev_stage = next((s for s in stages if s.get("stage") == "review"), None)
        pre_stage = next((s for s in stages if s.get("stage") == "preview"), None)
        if rev_stage:
            dr = rev_stage["day_range"]
            p_lines.append(
                f"- **阶段一 · 巩固复习（Day {dr[0]}–{dr[1]}）**：面向 **{_term_label(rev_stage['grade'], rev_stage['term'])}**，优先清错并巩固薄弱单元。"
            )
        p_lines.extend(_render_diagnostics_block(plan.get("diagnostics", {})))
        if pre_stage:
            dr = pre_stage["day_range"]
            p_lines.append(
                f"- **阶段二 · 新知预习（Day {dr[0]}–{dr[1]}）**：面向 **{_term_label(pre_stage['grade'], pre_stage['term'])}**，"
                "重认读、算理理解与兴趣热身（**不覆盖孩子当前学期进度**）。"
            )
            if cur["grade"] == 2 and pre_stage["grade"] == 3 and "english" in pre_stage.get("subjects", []):
                p_lines.append("- **三上英语启蒙提示**：译林版英语从三年级上册零基础起步，建议配合课本点读或听读音频先磨耳朵、学字母。")
    else:
        p_lines.extend(_render_diagnostics_block(plan.get("diagnostics", {})))

    p_lines.extend(_render_unit_summaries_table(plan.get("unit_summaries") or []))
    p_lines.extend([
        "",
        "## 二、每日打卡与参考指引总表",
        "",
        "<table class='bundle-summary-table'>",
        "<thead><tr><th>天数</th><th>日期</th><th>阶段主题</th><th>练习内容</th><th>错题/重点提示</th><th class='toc-page-col'>页码</th><th>核对</th></tr></thead>",
        "<tbody>",
    ])
    for entry in day_worksheets:
        d = entry["day"]
        d_no = d["day_no"]
        ws_list = entry.get("worksheets") or []
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        focus_notes = []
        for t in d.get("tasks") or []:
            det = t.get("detail") or {}
            if det.get("mistakes"):
                focus_notes.append(f"错题{len(det['mistakes'])}道")
            elif t.get("page_span"):
                focus_notes.append(t["page_span"])
        focus_str = "；".join(focus_notes[:3]) or "-"
        if ws_list:
            day_cell = f"<a class='toc-link' href='#ans-day-{d_no}'>Day {d_no}</a>"
            ws_titles = "<br>".join(
                f"<a class='toc-link' href='#ans-day-{d_no}-ws-{ws_idx}'>{escape(ws['title'])}</a> "
                f"<span class='toc-page-inline'>(<span class='toc-page' data-toc-ref='ans-day-{d_no}-ws-{ws_idx}'>—</span>)</span>"
                for ws_idx, ws in enumerate(ws_list, start=1)
            )
            page_cell = f"<td class='toc-page-col'><a class='toc-link' href='#ans-day-{d_no}'><span class='toc-page' data-toc-ref='ans-day-{d_no}'>—</span></a></td>"
        else:
            day_cell = f"Day {d_no}"
            ws_titles = "-"
            page_cell = "<td class='toc-page-col'>-</td>"
        p_lines.append(
            f"<tr><td>{day_cell}</td><td>{d['date'][5:]} {d['weekday']}</td>"
            f"<td>{escape(st_prefix + d['phase'])}</td><td>{ws_titles}</td><td>{escape(focus_str)}</td>{page_cell}<td>☐</td></tr>"
        )
    p_lines.extend(["</tbody></table>", "", "## 三、每日答案与讲评要点", ""])

    for entry_idx, entry in enumerate(day_worksheets):
        d = entry["day"]
        d_no = d["day_no"]
        ws_list = entry.get("worksheets") or []
        if not ws_list:
            continue
        has_full_mock = any(ws["data"].get("kind") in ("unit", "midterm", "final") for ws in ws_list)
        if entry_idx == 0 or has_full_mock:
            p_lines.append("<div class='pagebreak'></div>")
            p_lines.append("")
        st_prefix = f"[{STAGE_CN[d['stage']]}] " if d.get("stage") in STAGE_CN else ""
        p_lines.append(f"<h3 id='ans-day-{d_no}'>Day {d_no} · {d['date']}（{d['weekday']}）｜ {escape(st_prefix + d['phase'])}</h3>")
        p_lines.append("")
        for ws_idx, ws in enumerate(ws_list, start=1):
            kind = ws["data"].get("kind", "")
            compact = kind not in ("unit", "midterm", "final")
            ans_md = render_exam.build_answer_md(
                ws["data"],
                compact=compact,
                heading_level=4,
                title_id=f"ans-day-{d_no}-ws-{ws_idx}",
            )
            p_lines.append(ans_md.rstrip())
            p_lines.append("")

    return "\n".join(s_lines).rstrip() + "\n", "\n".join(p_lines).rstrip() + "\n"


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
