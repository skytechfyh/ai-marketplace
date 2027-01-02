#!/usr/bin/env python3
"""黄金样例与功能回归测试：对 tests/golden/ 下每份样例跑完整链路并核对产物。

链路：validate_exam.py → verify_exam.py → render_exam.py（默认子目录 + 仅 PDF）→ 产物断言。
另外跑数据层校验（知识点目录、试卷模板、英语词表主词形）、生成器冒烟与核心功能回归测试。

用法:
    python3 "$SKILL_DIR/scripts/run_golden.py" [--no-pdf] [-k 关键字] [-v]

    --no-pdf   跳过 PDF 渲染（无 Chrome 的机器用；只验 MD 与 JSON 链路）
    -k         只跑文件名含该关键字的样例
    -v         打印每条断言的细节

退出码：全部通过 0，否则 1。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from datetime import date, timedelta
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))
import render_exam as render_exam_mod  # noqa: E402


def find_golden_dir() -> Path:
    """定位黄金样例目录。

    样例默认放在插件根目录的 tests/golden/（不占 skill 的资源配额——
    Perch 对 skill 目录只登记 50 个资源文件，样例放里面会挤掉脚本）。
    也兼容放在 skill 内的 tests/golden/。
    """
    candidates = [
        SKILL_DIR.parent.parent / "tests" / "golden",  # 插件根：<plugin>/tests/golden
        SKILL_DIR / "tests" / "golden",                # skill 内
    ]
    for c in candidates:
        if c.is_dir():
            return c
    return candidates[0]


GOLDEN = find_golden_dir()

PASS, FAIL = "PASS", "FAIL"


def clean_pycache() -> None:
    """清理 skill 目录下的 __pycache__，避免 .pyc 占用 Perch 资源配额。"""
    import shutil
    for d in SKILL_DIR.rglob("__pycache__"):
        shutil.rmtree(d, ignore_errors=True)


class Report:
    def __init__(self, verbose: bool = False):
        self.rows: list[tuple[str, str, str]] = []
        self.verbose = verbose

    def add(self, name: str, status: str, detail: str = "") -> None:
        self.rows.append((name, status, detail))
        if status == FAIL or self.verbose:
            print(f"  {status} {name}" + (f" — {detail}" if detail else ""))

    @property
    def failed(self) -> list[tuple[str, str, str]]:
        return [r for r in self.rows if r[1] == FAIL]


def run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> tuple[int, str]:
    full_env = None
    if env is not None:
        full_env = os.environ.copy()
        full_env.update(env)
    proc = subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, env=full_env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def check_data_layer(rep: Report) -> None:
    """数据层校验：知识点目录、模板、英语词表。"""
    print("\n[数据层]")
    for label, cmd in [
        ("知识点目录", [sys.executable, "-I", str(SCRIPTS / "validate_knowledge.py")]),
        ("试卷模板", [sys.executable, "-I", str(SCRIPTS / "validate_templates.py")]),
        ("英语词表主词形", [sys.executable, "-I", str(SCRIPTS / "normalize_english_wordlist.py"), "--check"]),
    ]:
        code, out = run(cmd)
        tail = out.strip().splitlines()[-1] if out.strip() else ""
        rep.add(label, PASS if code == 0 else FAIL, tail)


def check_generators(rep: Report, tmp: Path, with_pdf: bool) -> None:
    """生成器冒烟：口算卡、语文听写、英语听写各出一份并走完整链路。"""
    print("\n[生成器冒烟]")
    cases = [
        ("口算卡 g2up", [
            sys.executable, str(SCRIPTS / "generate_oral_math.py"),
            "--grade", "2", "--term", "up", "--count", "20", "--seed", "42",
            "-o", str(tmp / "oral.json"),
        ], "oral.json"),
        ("口算卡·有余数", [
            sys.executable, str(SCRIPTS / "generate_oral_math.py"),
            "--grade", "2", "--term", "up", "--topics", "rem", "--count", "10", "--seed", "3",
            "-o", str(tmp / "rem.json"),
        ], "rem.json"),
        ("语文听写 g2up", [
            sys.executable, str(SCRIPTS / "generate_dictation.py"),
            "--subject", "chinese", "--grade", "2", "--term", "up",
            "--units", "1-2", "--count", "15", "--seed", "5",
            "-o", str(tmp / "dict_cn.json"),
        ], "dict_cn.json"),
        ("英语听写 g3up", [
            sys.executable, str(SCRIPTS / "generate_dictation.py"),
            "--subject", "english", "--grade", "3", "--term", "up",
            "--units", "1-2", "--count", "12", "--seed", "7",
            "-o", str(tmp / "dict_en.json"),
        ], "dict_en.json"),
        ("找朋友 g2up", [
            sys.executable, str(SCRIPTS / "generate_gamified_chinese.py"),
            "--grade", "2", "--term", "up", "--units", "1,2",
            "--type", "zhaopengyou", "--count", "4", "--seed", "42",
            "-o", str(tmp / "zhaopengyou.json"),
        ], "zhaopengyou.json"),
    ]
    for label, cmd, out_name in cases:
        code, out = run(cmd)
        if code != 0:
            rep.add(label, FAIL, out.strip().splitlines()[-1] if out.strip() else "生成失败")
            continue
        rep.add(label, PASS, "已生成")
        exam = tmp / out_name
        run_chain(rep, exam, tmp / (out_name + ".out"), with_pdf, prefix=label + " · ")


def run_chain(rep: Report, exam: Path, outdir: Path, with_pdf: bool, prefix: str = "") -> None:
    """对一份 exam.json 跑 validate → verify → render，并断言产物。"""
    code, out = run([sys.executable, "-I", str(SCRIPTS / "validate_exam.py"), str(exam)])
    tail = out.strip().splitlines()[-1] if out.strip() else ""
    rep.add(prefix + "validate", PASS if code == 0 else FAIL, tail)
    if code != 0:
        return

    code, out = run([sys.executable, "-I", str(SCRIPTS / "verify_exam.py"), str(exam)])
    tail = out.strip().splitlines()[-1] if out.strip() else ""
    rep.add(prefix + "verify", PASS if code == 0 else FAIL, tail)
    if code != 0:
        return

    cmd = [sys.executable, str(SCRIPTS / "render_exam.py"), str(exam), "-o", str(outdir)]
    if not with_pdf:
        cmd.append("--md-only")
    code, out = run(cmd)
    if code != 0:
        rep.add(prefix + "render", FAIL, out.strip().splitlines()[-1] if out.strip() else "渲染失败")
        return
    rep.add(prefix + "render", PASS, "已渲染")

    # 产物断言：默认落盘到独立子目录 <outdir>/<stem>/，归档 exam.json；PDF 模式下不残留 .md
    data = json.loads(exam.read_text(encoding="utf-8"))
    stem = data["exam_id"]
    exam_dir = outdir / stem
    if not exam_dir.is_dir():
        rep.add(prefix + "独立子目录", FAIL, str(exam_dir))
        return
    archived = exam_dir / "exam.json"
    rep.add(prefix + "exam.json 归档", PASS if archived.exists() else FAIL, str(archived))

    if with_pdf:
        student_pdf = exam_dir / f"{stem}_试卷.pdf"
        answer_pdf = exam_dir / f"{stem}_答案与评分.pdf"
        mds = list(exam_dir.glob("*.md"))
        ok_pdfs = student_pdf.exists() and answer_pdf.exists()
        rep.add(prefix + "PDF 产出", PASS if ok_pdfs else FAIL, f"{len(list(exam_dir.glob('*.pdf')))} 个 PDF")
        rep.add(prefix + "默认无残留 MD", PASS if not mds else FAIL, ", ".join(p.name for p in mds))
        s_text = render_exam_mod.build_student_md(data)
        a_text = render_exam_mod.build_answer_md(data)
    else:
        student = exam_dir / f"{stem}_试卷.md"
        answer = exam_dir / f"{stem}_答案与评分.md"
        if not student.exists():
            rep.add(prefix + "孩子卷存在", FAIL, str(student))
            return
        if not answer.exists():
            rep.add(prefix + "答案卷存在", FAIL, str(answer))
            return
        rep.add(prefix + "两卷分离", PASS)
        s_text = student.read_text(encoding="utf-8")
        a_text = answer.read_text(encoding="utf-8")

    # 孩子卷绝不能出现评分细则、提示、知识点编号
    leaks = []
    for marker in ("得分要点", "评分细则", "讲评", "知识卡", "错因"):
        if marker in s_text:
            leaks.append(marker)
    for kp in re.findall(r"\b[A-Z]\d[UD]-\d+-\d+\b", s_text):
        leaks.append(f"知识点编号 {kp}")
    rep.add(prefix + "孩子卷无泄漏", PASS if not leaks else FAIL, "、".join(leaks))

    # 答案卷必须含答案与阅卷表
    must = ["答案", "阅卷"]
    missing = [m for m in must if m not in a_text]
    rep.add(prefix + "答案卷完整", PASS if not missing else FAIL, "缺 " + "、".join(missing) if missing else "")


def check_golden(rep: Report, tmp: Path, with_pdf: bool, keyword: str | None) -> None:
    print("\n[黄金样例]")
    files = sorted(GOLDEN.glob("*.json"))
    if keyword:
        files = [f for f in files if keyword in f.name]
    if not files:
        rep.add("黄金样例存在", FAIL, f"{GOLDEN} 下没有匹配的样例")
        return
    for f in files:
        run_chain(rep, f, tmp / f.stem, with_pdf, prefix=f.stem + " · ")


def check_planners(rep: Report) -> None:
    """规划脚本冒烟：确认能跑通且输出非空。"""
    print("\n[规划脚本]")
    cases = [
        ("plan_exam 数学单元", [
            sys.executable, "-I", str(SCRIPTS / "plan_exam.py"),
            "--subject", "math", "--grade", "3", "--term", "up",
            "--kind", "unit", "--units", "1,2",
        ]),
        ("plan_exam 语文期末", [
            sys.executable, "-I", str(SCRIPTS / "plan_exam.py"),
            "--subject", "chinese", "--grade", "3", "--term", "down", "--kind", "final",
        ]),
        ("plan_kp_drill 知识点", [
            sys.executable, "-I", str(SCRIPTS / "plan_kp_drill.py"),
            "--subject", "math", "--grade", "2", "--term", "up",
            "--kp", "M2U-1-05", "--count", "20",
        ]),
    ]
    for label, cmd in cases:
        code, out = run(cmd)
        ok = code == 0 and len(out.strip()) > 100
        rep.add(label, PASS if ok else FAIL, f"{len(out)} 字符")


def check_regressions(rep: Report, tmp: Path, with_pdf: bool) -> None:
    """核心功能回归：子目录防重名、三种判分+错题同步、连续打卡、跨科单元隔离、报告 PDF。"""
    print("\n[功能回归]")
    reg_home = tmp / "pem-home"
    env = {"PRIMARY_EXAM_HOME": str(reg_home)}

    # 1) 建档
    code, out = run([
        sys.executable, str(SCRIPTS / "profile.py"), "add",
        "--id", "testbao", "--nickname", "测试宝", "--enrollment-year", "2024",
    ], env=env)
    rep.add("profile 建档", PASS if code == 0 else FAIL, out.strip().splitlines()[-1] if out.strip() else "")
    if code != 0:
        return
    child_id = "testbao"

    # 2) 构造一份含不同分值(4/5/6分)的数学试卷 JSON，测试 render_exam 子目录与防重名 + 判分
    sample_exam = {
        "schema": 1,
        "exam_id": "reg-math-01",
        "created_at": date.today().isoformat(),
        "child": {"id": child_id, "nickname": "测试宝", "grade": 2, "term": "up"},
        "subject": "math",
        "kind": "topic",
        "title": "二年级数学上册 · 回归测试卷",
        "scope": {"grade": 2, "term": "up", "units": [1, 2], "textbook_edition": "苏教版"},
        "difficulty_level": "standard",
        "total_points": 15,
        "suggested_minutes": 10,
        "sections": [{
            "id": "s1",
            "name": "计算与应用",
            "points": 15,
            "items": [
                {
                    "id": "q1", "no": 1, "stem": "3 × 4 = (   )", "type": "填空",
                    "points": 4, "unit": 1, "ability": "掌握", "tier": "基础",
                    "answer": "12", "scoring_rules": "填对得 4 分。",
                    "hint": "三四十二。", "knowledge_points": ["M2U-1-02"],
                },
                {
                    "id": "q2", "no": 2, "stem": "23 + 49 = (   )", "type": "填空",
                    "points": 5, "unit": 2, "ability": "掌握", "tier": "基础",
                    "answer": "72", "scoring_rules": "填对得 5 分。",
                    "hint": "个位满十向十位进一。", "knowledge_points": ["M2U-2-01"],
                },
                {
                    "id": "q3", "no": 3, "stem": "每行种 5 棵树，种了 6 行，一共种了多少棵树？", "type": "应用题",
                    "points": 6, "unit": 1, "ability": "运用", "tier": "基础",
                    "answer": "30 棵", "scoring_rules": "列式 5 × 6 = 30 得 4 分，答语得 2 分。",
                    "hint": "6 个 5 相加用乘法。", "knowledge_points": ["M2U-1-03"],
                },
            ],
        }],
    }
    exam_path = tmp / "reg-math-01.json"
    exam_path.write_text(json.dumps(sample_exam, ensure_ascii=False, indent=1), encoding="utf-8")

    # 2a) render_exam --child 自动子目录 + 同名碰撞自动 -2 + 原地重渲不建 -3
    base_cmd = [sys.executable, str(SCRIPTS / "render_exam.py"), str(exam_path), "--child", "测试宝"]
    if not with_pdf:
        base_cmd.append("--md-only")
    code1, out1 = run(base_cmd, env=env)
    code2, out2 = run(base_cmd, env=env)
    dir1 = reg_home / "children" / child_id / "exams" / "reg-math-01"
    dir2 = reg_home / "children" / child_id / "exams" / "reg-math-01-2"
    rep.add(
        "render --child 子目录与防重名(-2)",
        PASS if (code1 == 0 and code2 == 0 and dir1.is_dir() and dir2.is_dir()) else FAIL,
        f"code={code1},{code2}",
    )

    # 原地重渲 dir1/exam.json 不应创建 -3
    inplace_cmd = [sys.executable, str(SCRIPTS / "render_exam.py"), str(dir1 / "exam.json"), "--child", "测试宝"]
    if not with_pdf:
        inplace_cmd.append("--md-only")
    code3, _ = run(inplace_cmd, env=env)
    dir3 = reg_home / "children" / child_id / "exams" / "reg-math-01-3"
    rep.add("render 原地重渲不重复编号", PASS if (code3 == 0 and not dir3.exists()) else FAIL)

    # --flat + --md-only
    flat_dir = tmp / "flat-out"
    code_flat, _ = run([
        sys.executable, str(SCRIPTS / "render_exam.py"), str(exam_path),
        "-o", str(flat_dir), "--flat", "--md-only",
    ], env=env)
    rep.add(
        "render --flat 平铺模式",
        PASS if (code_flat == 0 and (flat_dir / "reg-math-01_试卷.md").exists() and not (flat_dir / "exam.json").exists()) else FAIL,
    )

    # 3) 三种判分口径 + 错题同步
    d_old1 = (date.today() - timedelta(days=10)).isoformat()
    d_old2 = (date.today() - timedelta(days=9)).isoformat()
    log_file = reg_home / "children" / child_id / "practice_log.json"
    bank_file = reg_home / "children" / child_id / "mistakes.json"

    # 3a) --wrong-nos "2" + --sync-mistakes (满分15，第2题5分错 → 得10分)
    c_wn, o_wn = run([
        sys.executable, str(SCRIPTS / "practice_log.py"), "record",
        "--child", "测试宝", "--exam-json", str(dir1 / "exam.json"),
        "--wrong-nos", "2", "--sync-mistakes", "--date", d_old1,
    ], env=env)
    ok_wn = False
    if c_wn == 0 and log_file.exists() and bank_file.exists():
        ent = json.loads(log_file.read_text(encoding="utf-8"))["entries"][-1]
        bank = json.loads(bank_file.read_text(encoding="utf-8"))["mistakes"]
        ok_wn = (
            ent["total"] == 15 and ent["score"] == 10
            and ent["correct_count"] == 2 and ent["item_count"] == 3
            and len(bank) == 1 and bank[0]["count"] == 1
        )
    rep.add("判分 --wrong-nos + 错题同步", PASS if ok_wn else FAIL, o_wn.strip().splitlines()[-1] if o_wn.strip() else "")

    # 3b) --scores 支持小数部分得分 (4, 2.5, 6 → 12.5/15，第2题未满分自动同步并去重合并)
    c_sc, o_sc = run([
        sys.executable, str(SCRIPTS / "practice_log.py"), "record",
        "--child", "测试宝", "--exam-json", str(dir1 / "exam.json"),
        "--scores", "4,2.5,6", "--sync-mistakes", "--date", d_old2,
    ], env=env)
    ok_sc = False
    if c_sc == 0 and log_file.exists() and bank_file.exists():
        ent = json.loads(log_file.read_text(encoding="utf-8"))["entries"][-1]
        bank = json.loads(bank_file.read_text(encoding="utf-8"))["mistakes"]
        ok_sc = (
            ent["total"] == 15 and ent["score"] == 12.5
            and len(bank) == 1 and bank[0]["count"] == 2
        )
    rep.add("判分 --scores 小数得分与同题合并", PASS if ok_sc else FAIL, o_sc.strip().splitlines()[-1] if o_sc.strip() else "")

    # 3c) 断签检测：最近练习在 9 天前，当前 streak 应归零，longest_streak 应为 2
    c_st, o_st = run([
        sys.executable, str(SCRIPTS / "practice_log.py"), "stats", "--child", "测试宝",
    ], env=env)
    ok_st = False
    if c_st == 0:
        st = json.loads(o_st)
        ok_st = (st.get("current_streak") == 0 and st.get("longest_streak") == 2)
    rep.add("连续打卡断签归零 + 历史最长保留", PASS if ok_st else FAIL)

    # 4) 跨学科单元隔离：再记一条今日语文 U1 记录，验证 weak-points 和报告分开展示数U1 / 语U1
    cn_exam = {
        "schema": 1,
        "exam_id": "reg-cn-01",
        "created_at": date.today().isoformat(),
        "child": {"id": child_id, "nickname": "测试宝", "grade": 2, "term": "up"},
        "subject": "chinese",
        "kind": "dictation",
        "title": "二年级语文上册 · 回归听写",
        "scope": {"grade": 2, "term": "up", "units": [1], "textbook_edition": "统编版"},
        "difficulty_level": "basic",
        "total_points": 2,
        "suggested_minutes": 5,
        "sections": [{
            "id": "d", "name": "听写", "points": 2,
            "items": [
                {"id": "d1", "no": 1, "stem": "{{tianzige n=2}}", "type": "听写", "points": 1, "unit": 1,
                 "ability": "掌握", "tier": "基础", "answer": "天空", "scoring_rules": "1分", "hint": "读两遍", "knowledge_points": ["待归类"]},
                {"id": "d2", "no": 2, "stem": "{{tianzige n=2}}", "type": "听写", "points": 1, "unit": 1,
                 "ability": "掌握", "tier": "基础", "answer": "傍晚", "scoring_rules": "1分", "hint": "读两遍", "knowledge_points": ["待归类"]},
            ],
        }],
    }
    cn_exam_path = tmp / "reg-cn-01.json"
    cn_exam_path.write_text(json.dumps(cn_exam, ensure_ascii=False, indent=1), encoding="utf-8")
    c_rs, o_rs = run([
        sys.executable, str(SCRIPTS / "practice_log.py"), "record",
        "--child", "测试宝", "--exam-json", str(cn_exam_path), "--results", "1,0",
    ], env=env)
    c_wp, o_wp = run([
        sys.executable, str(SCRIPTS / "practice_log.py"), "weak-points", "--child", "测试宝",
    ], env=env)
    ok_wp = False
    if c_rs == 0 and c_wp == 0:
        wp = json.loads(o_wp)
        all_u = wp.get("all_units", {})
        weak_pairs = {(w["subject"], w["unit"]) for w in wp.get("weak_units", [])}
        ok_wp = (
            "1" in all_u.get("math", {}) and "1" in all_u.get("chinese", {})
            and ("math", 2) in weak_pairs and ("chinese", 1) in weak_pairs
        )
    rep.add("跨学科单元统计隔离", PASS if ok_wp else FAIL)

    # 5) 错题本导出与进度报告默认落盘 reports/（PDF 或 --md-only）
    exp_cmd = [sys.executable, str(SCRIPTS / "mistake_bank.py"), "export", "--child", "测试宝"]
    rep_cmd = [sys.executable, str(SCRIPTS / "generate_progress_report.py"), "--child", "测试宝"]
    if not with_pdf:
        exp_cmd.append("--md-only")
        rep_cmd.append("--md-only")
    else:
        rep_cmd.append("--keep-md")
    c_exp, o_exp = run(exp_cmd, env=env)
    c_rep, o_rep = run(rep_cmd, env=env)
    reports_dir = reg_home / "children" / child_id / "reports"
    ext = "pdf" if with_pdf else "md"
    exp_file = reports_dir / f"{date.today():%Y%m%d}_错题本.{ext}"
    rep_file = reports_dir / f"{date.today():%Y%m%d}_学习进度报告.{ext}"
    rep.add("错题本默认导出到 reports/", PASS if (c_exp == 0 and exp_file.exists()) else FAIL, o_exp.strip())
    ok_rep = c_rep == 0 and rep_file.exists()
    if ok_rep:
        md_check = (reports_dir / f"{date.today():%Y%m%d}_学习进度报告.md").read_text(encoding="utf-8")
        ok_rep = ("数U1:" in md_check and "语U1:" in md_check)
    rep.add("进度报告默认导出与多科标签", PASS if ok_rep else FAIL, o_rep.strip())

    # 6) 找朋友真实组词质量检查（不得残留占位符）
    zpy_path = tmp / "zhaopengyou.json"
    if zpy_path.exists():
        zpy = json.loads(zpy_path.read_text(encoding="utf-8"))
        z_items = zpy["sections"][0]["items"]
        bad_z = [
            it["answer"] for it in z_items
            if not it.get("answer") or "示例" in it["answer"] or "待补" in it["answer"] or "字组" in it["answer"]
        ]
        rep.add("找朋友真实词表反推无占位", PASS if (z_items and not bad_z) else FAIL, ", ".join(bad_z))

    # 7) 学习计划：复习计划 + 跨学期新知预习（二上→二下）+ 三上语英 + 打卡顺延
    # 7a) 复习计划（显式指定 g2_up 以对齐测试宝的数学 U2 / 语文 U1 记录，验证薄弱单元与错题联动）
    rev_cmd = [
        sys.executable, str(SCRIPTS / "study_plan.py"), "create",
        "--child", "测试宝", "--mode", "review", "--grade", "2", "--term", "up",
        "--subjects", "math,chinese", "--days", "7", "--start-date", "2026-11-10", "--json",
    ]
    if not with_pdf:
        rev_cmd.append("--md-only")
    else:
        rev_cmd.append("--keep-md")
    c_rev, o_rev = run(rev_cmd, env=env)
    ok_rev = False
    if c_rev == 0:
        rev_out = json.loads(o_rev)
        rev_plan = json.loads(Path(rev_out["plan_file"]).read_text(encoding="utf-8"))
        weak_pairs = {(w["subject"], w["unit"]) for w in rev_plan.get("diagnostics", {}).get("weak_units", [])}
        art = rev_out["artifacts"]["plan"] or {}
        art_file = art.get("pdf" if with_pdf else "md")
        ok_rev = (
            ("math", 2) in weak_pairs and ("chinese", 1) in weak_pairs
            and rev_plan["diagnostics"]["active_mistakes"] >= 1
            and bool(art_file and Path(art_file).exists())
        )
    rep.add("复习计划联动薄弱单元与错题", PASS if ok_rev else FAIL, o_rev.strip().splitlines()[-1] if o_rev.strip() else "")

    # 7b) 跨学期新知预习：新建 2025 年入学孩子，在 2026-11-10 固定为二上，--next-term 自动推导二下并生成导学单
    c_add2, _ = run([
        sys.executable, str(SCRIPTS / "profile.py"), "add",
        "--id", "erbao", "--nickname", "二上宝", "--enrollment-year", "2025",
    ], env=env)
    run([
        sys.executable, str(SCRIPTS / "profile.py"), "update",
        "二上宝", "--subject", "math", "--current-unit", "3",
    ], env=env)
    prev_cmd = [
        sys.executable, str(SCRIPTS / "study_plan.py"), "create",
        "--child", "二上宝", "--mode", "preview", "--next-term",
        "--days", "10", "--start-date", "2026-11-10", "--with-guide", "--json",
    ]
    if not with_pdf:
        prev_cmd.append("--md-only")
    else:
        prev_cmd.append("--keep-md")
    c_prev, o_prev = run(prev_cmd, env=env)
    ok_prev = False
    prev_plan_id = None
    prev_plan_dir = None
    if c_add2 == 0 and c_prev == 0:
        p_out = json.loads(o_prev)
        prev_plan_id = p_out["plan_id"]
        prev_plan_dir = Path(p_out["plan_file"]).parent
        p_data = json.loads(Path(p_out["plan_file"]).read_text(encoding="utf-8"))
        guide_art = p_out["artifacts"]["guide"] or {}
        guide_md_path = prev_plan_dir / f"{prev_plan_id}_预习导学单.md"
        guide_target = guide_art.get("pdf" if with_pdf else "md")
        _, prof_out = run([sys.executable, str(SCRIPTS / "profile.py"), "get", "二上宝", "--date", "2026-11-10"], env=env)
        prof_json = json.loads(prof_out)
        has_cn_chars = any(
            t.get("detail", {}).get("writing") or t.get("detail", {}).get("literacy")
            for d in p_data["days"] for t in d["tasks"] if t["subject"] == "chinese"
        )
        has_math_pages = any(
            t.get("page_span") for d in p_data["days"] for t in d["tasks"] if t["subject"] == "math"
        )
        guide_has_tzg = guide_md_path.exists() and "{{tianzige" in guide_md_path.read_text(encoding="utf-8")
        ok_prev = (
            p_data["relation"] == "ahead"
            and p_data["target"]["grade"] == 2 and p_data["target"]["term"] == "down"
            and prof_json["subjects"]["math"]["current_unit"] == 3
            and has_cn_chars and has_math_pages
            and bool(guide_target and Path(guide_target).exists()) and guide_has_tzg
        )
    rep.add("跨学期预习(二上→二下)与导学单", PASS if ok_prev else FAIL, o_prev.strip().splitlines()[-1] if o_prev.strip() else "")

    # 7c) 三年级预习：验证三上语文 section=null 字表映射 + 英语词表
    g3_cmd = [
        sys.executable, str(SCRIPTS / "study_plan.py"), "create",
        "--child", "二上宝", "--mode", "preview", "--grade", "3", "--term", "up",
        "--subjects", "chinese,english", "--units", "1-2", "--days", "6",
        "--start-date", "2026-11-10", "--with-guide", "--md-only", "--json",
    ]
    c_g3, o_g3 = run(g3_cmd, env=env)
    ok_g3 = False
    g3_plan_id = None
    g3_plan_dir = None
    g3_plan_md_path = None
    if c_g3 == 0:
        g3_out = json.loads(o_g3)
        g3_plan_id = g3_out["plan_id"]
        g3_plan_dir = Path(g3_out["plan_file"]).parent
        g3_plan_md_path = Path((g3_out.get("artifacts", {}).get("plan") or {}).get("md") or "")
        g3_data = json.loads(Path(g3_out["plan_file"]).read_text(encoding="utf-8"))
        has_g3_cn = any(
            t.get("detail", {}).get("writing") and t.get("detail", {}).get("literacy")
            for d in g3_data["days"] for t in d["tasks"] if t["subject"] == "chinese"
        )
        has_g3_en = any(
            t.get("detail", {}).get("words") and t.get("detail", {}).get("focus")
            for d in g3_data["days"] for t in d["tasks"] if t["subject"] == "english"
        )
        ok_g3 = has_g3_cn and has_g3_en
    rep.add("三上语文(section:null)与英语预习", PASS if ok_g3 else FAIL, o_g3.strip().splitlines()[-1] if o_g3.strip() else "")

    # 7d) 二年级英语边界拦截
    c_en2, o_en2 = run([
        sys.executable, str(SCRIPTS / "study_plan.py"), "create",
        "--child", "二上宝", "--mode", "preview", "--grade", "2", "--term", "down",
        "--subjects", "english", "--no-render",
    ], env=env)
    rep.add("二年级英语预习提示拦截", PASS if (c_en2 != 0 and "三年级上册" in o_en2) else FAIL, o_en2.strip())

    # 7e) 打卡、顺延与查询
    ok_ops = False
    if prev_plan_id:
        c_chk, _ = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "checkin",
            "--child", "二上宝", "--plan", prev_plan_id, "--day", "1-2", "--status", "done",
        ], env=env)
        c_def, _ = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "defer",
            "--child", "二上宝", "--plan", prev_plan_id, "--shift", "2",
        ], env=env)
        c_lst, o_lst = run([sys.executable, str(SCRIPTS / "study_plan.py"), "list", "--child", "二上宝"], env=env)
        c_shw, o_shw = run([sys.executable, str(SCRIPTS / "study_plan.py"), "show", "--child", "二上宝", "--plan", prev_plan_id, "--json"], env=env)
        if c_chk == 0 and c_def == 0 and c_lst == 0 and c_shw == 0:
            shw = json.loads(o_shw)
            lst = json.loads(o_lst)
            ok_ops = (
                shw["days"][0]["status"] == "done" and shw["days"][1]["status"] == "done"
                and shw["days"][2]["date"] == "2026-11-14"
                and shw["schedule"]["end_date"] == "2026-11-21"
                and len(lst["plans"]) >= 2
            )
    rep.add("学习计划打卡、顺延与列表查询", PASS if ok_ops else FAIL)

    # 7f) 趣味汉字未补全骨架硬拦截（lianxian 含 needs_completion/占位符必须被 validate_exam.py 拦截）
    gamified_skel = tmp / "gamified_skeleton.json"
    c_gsk, _ = run([
        sys.executable, str(SCRIPTS / "generate_gamified_chinese.py"),
        "--grade", "2", "--term", "up", "--units", "1", "--type", "lianxian", "--count", "2",
        "-o", str(gamified_skel),
    ])
    c_val_sk, o_val_sk = run([sys.executable, "-I", str(SCRIPTS / "validate_exam.py"), str(gamified_skel)])
    ok_7f = c_gsk == 0 and c_val_sk != 0 and ("needs_completion" in o_val_sk or "占位符" in o_val_sk)
    rep.add("趣味汉字未补全骨架硬拦截", PASS if ok_7f else FAIL, o_val_sk.strip().splitlines()[-1] if o_val_sk.strip() else "")

    # 7g) 假期双轨模式（holiday）：stages 划分、导学单只含预习日、绝不覆盖孩子档案 current_unit
    _, prof_before_raw = run([sys.executable, str(SCRIPTS / "profile.py"), "list"], env=env)
    c_hol, o_hol = run([
        sys.executable, str(SCRIPTS / "study_plan.py"), "create",
        "--child", "二上宝", "--mode", "holiday", "--grade", "2", "--term", "up", "--units", "1-2",
        "--review-days", "3", "--preview-days", "3", "--start-date", "2026-12-20",
        "--with-guide", "--md-only", "--json",
    ], env=env)
    _, prof_after_raw = run([sys.executable, str(SCRIPTS / "profile.py"), "list"], env=env)
    ok_7g = False
    hol_plan_id = None
    hol_plan_file = None
    if c_hol == 0:
        hol_out = json.loads(o_hol)
        hol_plan_id = hol_out["plan_id"]
        hol_plan_file = Path(hol_out["plan_file"])
        hol_data = json.loads(hol_plan_file.read_text(encoding="utf-8"))
        guide_md_p = Path((hol_out.get("artifacts", {}).get("guide") or {}).get("md") or "")
        guide_txt = guide_md_p.read_text(encoding="utf-8") if guide_md_p.exists() else ""
        ok_7g = (
            len(hol_data.get("stages", [])) == 2
            and hol_data["days"][0].get("stage") == "review"
            and hol_data["days"][3].get("stage") == "preview"
            and "## Day 4 ·" in guide_txt
            and "## Day 1 ·" not in guide_txt
            and prof_before_raw == prof_after_raw
        )
    rep.add("假期双轨模式与导学单预习过滤", PASS if ok_7g else FAIL, o_hol.strip().splitlines()[-1] if o_hol.strip() else "")

    # 7h) 计划材料批量物化（materialize --md-only：复习日正常物化 + 预习日拦截非口算与空白听写，不跨单元混入）
    ok_7h = False
    if hol_plan_id and hol_plan_file:
        c_mat, o_mat = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "materialize",
            "--child", "二上宝", "--plan", hol_plan_id, "--days", "1,4", "--md-only", "--json",
        ], env=env)
        if c_mat == 0:
            mat_out = json.loads(o_mat)
            hol_after_mat = json.loads(hol_plan_file.read_text(encoding="utf-8"))
            d1_mats = hol_after_mat["days"][0].get("materials") or []
            d4_mats = hol_after_mat["days"][3].get("materials") or []
            d4_manual_subjs = {
                mt.get("subject")
                for mt in mat_out.get("manual_tasks", [])
                if mt.get("day_no") == 4
            }
            d4_mats_valid = all(
                m.get("subject") == "math" and m.get("kind") == "oral" and m.get("unit") == 3
                for m in d4_mats
            )
            ok_7h = (
                mat_out.get("generated_count", 0) >= 2
                and bool(d1_mats)
                and d4_mats_valid
                and not any(m.get("subject") == "chinese" for m in d4_mats)
                and not any(m.get("subject") == "math" and m.get("unit") in (1, 2) for m in d4_mats)
                and {"math", "chinese"}.issubset(d4_manual_subjs)
                and "materials_summary" in hol_after_mat
                and isinstance(hol_after_mat.get("manual_tasks"), list)
                and Path(d1_mats[0]["student_md"]).exists()
            )
    rep.add("学习计划材料批量物化(materialize与预习边界)", PASS if ok_7h else FAIL)

    # 7i) 双向联动：study_plan checkin -> practice_log & practice_log record -> study_plan
    ok_7i = False
    if hol_plan_id and hol_plan_file:
        c_chk_s, o_chk_s = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "checkin",
            "--child", "二上宝", "--plan", hol_plan_id, "--day", "1",
            "--subject", "math", "--score", "9", "--total", "10", "--exam-id", "hol_d1",
        ], env=env)
        c_rec_s, o_rec_s = run([
            sys.executable, str(SCRIPTS / "practice_log.py"), "record",
            "--child", "二上宝", "--subject", "chinese", "--score", "8", "--total", "10",
            "--exam-id", "hol_d4", "--plan", hol_plan_id, "--plan-day", "4",
        ], env=env)
        plog_erbao = reg_home / "children" / "erbao" / "practice_log.json"
        if c_chk_s == 0 and c_rec_s == 0 and plog_erbao.exists():
            plog_data = json.loads(plog_erbao.read_text(encoding="utf-8"))
            hol_synced = json.loads(hol_plan_file.read_text(encoding="utf-8"))
            has_log_link = any(
                e.get("plan_id") == hol_plan_id and e.get("plan_day") == 1 and e.get("exam_id") == "hol_d1"
                for e in plog_data.get("entries", [])
            )
            has_plan_d1 = any(a.get("exam_id") == "hol_d1" for a in hol_synced["days"][0].get("activities", []))
            has_plan_d4 = (
                hol_synced["days"][3].get("status") == "done"
                and any(a.get("exam_id") == "hol_d4" for a in hol_synced["days"][3].get("activities", []))
            )
            ok_7i = ("PLAN:" in o_rec_s) and has_log_link and has_plan_d1 and has_plan_d4
    rep.add("学习计划与练习记录双向联动", PASS if ok_7i else FAIL)

    # 7j) 复习计划：page_span、跨科均衡、去 CLI 泄漏与复习导学卡（含《考前急救锦囊》）
    ok_7j = False
    rev_plan_id = ""
    rev_plan_dir = None
    c_m4, _ = run([
        sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
        "--child", "二上宝", "--subject", "math", "--unit", "4",
        "--stem", "用 3、0、5 这三张数字卡片组成最大的三位数和最小的三位数，它们的差是多少？",
        "--wrong-answer", "350", "--correct-answer", "248",
        "--error-type", "数位概念理解偏差",
    ], env=env)
    c_rev, o_rev = run([
        sys.executable, str(SCRIPTS / "study_plan.py"), "create",
        "--child", "二上宝", "--mode", "review", "--subjects", "math,chinese",
        "--units", "1-4", "--days", "10", "--with-guide", "--md-only", "--keep-md", "--json",
    ], env=env)
    if c_m4 == 0 and c_rev == 0:
        rev_out = json.loads(o_rev)
        rev_plan_id = rev_out["plan_id"]
        rev_plan_file = Path(rev_out["plan_file"])
        rev_plan_dir = rev_plan_file.parent
        rev_data = json.loads(rev_plan_file.read_text(encoding="utf-8"))
        plan_md_path = Path(rev_out["artifacts"]["plan"]["md"])
        guide_md_path = Path(rev_out["artifacts"]["guide"]["md"])
        plan_md_txt = plan_md_path.read_text(encoding="utf-8") if plan_md_path.exists() else ""
        guide_md_txt = guide_md_path.read_text(encoding="utf-8") if guide_md_path.exists() else ""
        rev_unit_tasks = [t for d in rev_data["days"] for t in d.get("tasks", []) if t.get("kind") == "review_unit"]
        mock_tasks = [t for d in rev_data["days"] for t in d.get("tasks", []) if t.get("kind") == "mock_exam"]
        ok_7j = (
            bool(rev_data.get("unit_summaries"))
            and bool(rev_unit_tasks)
            and all(bool(t.get("page_span")) for t in rev_unit_tasks)
            and any(t.get("recommended_minutes", 0) >= 45 for t in mock_tasks)
            and "plan_kp_drill.py" not in plan_md_txt
            and "mistake_bank.py review" not in plan_md_txt
            and "practice_log.py record" not in plan_md_txt
            and "《考前急救锦囊》" in guide_md_txt
            and "3、0、5" in guide_md_txt
        )
    rep.add("复习计划页码/去CLI/导学卡与急救锦囊", PASS if ok_7j else FAIL, o_rev.strip().splitlines()[-1] if o_rev.strip() else "")

    # 7k) export-specs：数学应用题、语文看拼音写词语+微阅读、非口算 U4 护栏与清错完整规格
    ok_7k = False
    u4_math_day = None
    if rev_plan_id and rev_plan_dir:
        c_exp, o_exp = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "export-specs",
            "--child", "二上宝", "--plan", rev_plan_id,
        ], env=env)
        specs_idx_path = rev_plan_dir / "materials" / "specs_index.json"
        if c_exp == 0 and specs_idx_path.exists():
            specs_idx = json.loads(specs_idx_path.read_text(encoding="utf-8"))
            all_ws = []
            for d_entry in specs_idx.get("days", []):
                d_spec = json.loads(Path(d_entry["spec_file"]).read_text(encoding="utf-8"))
                for ws in d_spec.get("worksheets", []):
                    all_ws.append((d_spec["day_no"], ws))
            math_u4_ws = [(dn, w) for dn, w in all_ws if w["subject"] == "math" and w.get("unit") == 4]
            chi_ws = [w for _, w in all_ws if w["subject"] == "chinese" and w["task_kind"] == "review_unit"]
            mist_ws = [w for _, w in all_ws if w["task_kind"] == "mistake_clear"]
            if math_u4_ws:
                u4_math_day = math_u4_ws[0][0]
            ok_7k = (
                bool(math_u4_ws)
                and math_u4_ws[0][1].get("has_oral_topic") is False
                and any("解决问题" in bp.get("section_name", "") for bp in math_u4_ws[0][1].get("section_blueprint", []))
                and any("非口算" in bp.get("notes", "") for bp in math_u4_ws[0][1].get("section_blueprint", []))
                and bool(chi_ws)
                and any(bp.get("section_name") == "看拼音写词语" for bp in chi_ws[0].get("section_blueprint", []))
                and any(bp.get("section_name") == "微阅读" for bp in chi_ws[0].get("section_blueprint", []))
                and bool(chi_ws[0].get("vocab_scope", {}).get("writing"))
                and bool(mist_ws)
                and any("3、0、5" in m.get("stem", "") for m in mist_ws[0].get("target_mistakes", []))
            )
    rep.add("复习规格导出(export-specs)含应用题/微阅读/非口算约束", PASS if ok_7k else FAIL)

    # 7l) --strict-unit 拒绝非口算 U4 静默回退，materialize 转入 manual_tasks
    ok_7l = False
    strict_tmp = reg_home / "strict_u4.json"
    c_str, _ = run([
        sys.executable, str(SCRIPTS / "generate_daily_practice.py"),
        "--subject", "math", "--grade", "2", "--term", "up",
        "--current-unit", "4", "--strict-unit", "-o", str(strict_tmp),
    ], env=env)
    if c_str != 0 and not strict_tmp.exists() and rev_plan_id and u4_math_day is not None:
        c_m4, o_m4 = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "materialize",
            "--child", "二上宝", "--plan", rev_plan_id, "--days", str(u4_math_day), "--md-only", "--json",
        ], env=env)
        if c_m4 == 0:
            m4_out = json.loads(o_m4)
            u4_manual = [
                mt for mt in m4_out.get("manual_tasks", [])
                if mt.get("subject") == "math" and mt.get("unit") == 4
            ]
            u4_oral_files = list((rev_plan_dir / "materials" / f"day_{u4_math_day:02d}").glob("day*_math_u4_oral.json"))
            ok_7l = bool(u4_manual) and not u4_oral_files
    rep.add("严格单元隔离(--strict-unit)防非口算单元错位回退", PASS if ok_7l else FAIL)

    # 7m) bundle 严格分册（孩子版不含答案、家长版用紧凑答案、非法 JSON 拦截）
    ok_7m = False
    bundle_s_txt = ""
    bundle_p_txt = ""
    if rev_plan_id and rev_plan_dir:
        d1_dir = rev_plan_dir / "materials" / "day_01"
        d1_dir.mkdir(parents=True, exist_ok=True)
        # 清理先前物化的文件，写入可控的两份高质量 review_sheet 样例
        for old_f in d1_dir.glob("*.json"):
            if old_f.name not in ("spec.json", "specs_index.json"):
                old_f.unlink()
        math_sheet = {
            "schema": 1,
            "exam_id": "test_rev_math_d1",
            "subject": "math",
            "kind": "review_sheet",
            "title": "二年级上册数学 · 第1天复习单",
            "scope": {"grade": 2, "term": "up", "units": [1]},
            "suggested_minutes": 15,
            "sections": [
                {
                    "id": "s1",
                    "name": "基础计算",
                    "items": [{
                        "id": "q1", "no": 1, "unit": 1, "stem": "3 × 4 = ______",
                        "type": "口算", "ability": "掌握", "tier": "基础",
                        "knowledge_points": ["M2U-1-01"],
                        "answer": "12", "scoring_rules": "结果正确即可", "hint": "想口诀三四十二",
                    }],
                },
                {
                    "id": "s2",
                    "name": "解决问题",
                    "items": [{
                        "id": "q2", "no": 2, "unit": 1,
                        "stem": "每盒彩笔有 6 支，买了 4 盒，一共有多少支彩笔？{{workspace h=24}}",
                        "type": "解决问题", "ability": "运用", "tier": "中档",
                        "knowledge_points": ["M2U-1-01"],
                        "answer": "6 × 4 = 24（支）", "scoring_rules": "算式、得数、单位各占要点", "hint": "求 4 个 6 是多少用乘法",
                    }],
                },
            ],
        }
        chi_sheet = {
            "schema": 1,
            "exam_id": "test_rev_chi_d1",
            "subject": "chinese",
            "kind": "review_sheet",
            "title": "二年级上册语文 · 第1天复习单",
            "scope": {"grade": 2, "term": "up", "units": [1]},
            "suggested_minutes": 15,
            "sections": [
                {
                    "id": "s1",
                    "name": "看拼音写词语",
                    "items": [{
                        "id": "c1", "no": 1, "unit": 1,
                        "stem": "读拼音，写词语：\n\n{{pinyin_tianzige py=\"nǎ lǐ\"}}",
                        "type": "看拼音写词语", "ability": "掌握", "tier": "基础",
                        "knowledge_points": ["C2U-1-01"],
                        "answer": "哪里", "scoring_rules": "两字全对过关", "hint": "注意「哪」是左右结构",
                    }],
                },
                {
                    "id": "s2",
                    "name": "微阅读",
                    "passage": "春天来了，小水池边真热闹！小蝌蚪游来游去，快活地寻找着妈妈。池塘边的小草绿油油的，柳枝轻轻地摆动，好像在给小蝌蚪加油呢。",
                    "items": [{
                        "id": "c2", "no": 2, "unit": 1,
                        "stem": "短文写了池塘边的哪几种景物或小动物？请写出两种：____________、____________",
                        "type": "阅读理解", "ability": "理解", "tier": "基础",
                        "knowledge_points": ["C2U-1-01"],
                        "answer": "小蝌蚪、小草（或柳枝）", "scoring_rules": "写出任意两种即可", "hint": "回原文第二、三句圈画名词",
                    }],
                },
            ],
        }
        (d1_dir / "day01_math_u1_review.json").write_text(json.dumps(math_sheet, ensure_ascii=False, indent=2), encoding="utf-8")
        (d1_dir / "day01_chinese_u1_review.json").write_text(json.dumps(chi_sheet, ensure_ascii=False, indent=2), encoding="utf-8")
        bad_file = d1_dir / "bad_sheet.json"
        bad_file.write_text(json.dumps({"schema": 1, "exam_id": "bad", "subject": "math", "kind": "review_sheet", "title": "bad", "scope": {"grade": 2, "term": "up", "units": [1]}, "sections": []}, ensure_ascii=False), encoding="utf-8")
        c_bad, _ = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "bundle",
            "--child", "二上宝", "--plan", rev_plan_id, "--days", "1", "--md-only",
        ], env=env)
        bad_file.unlink()
        c_bun, o_bun = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "bundle",
            "--child", "二上宝", "--plan", rev_plan_id, "--days", "1", "--md-only",
        ], env=env)
        if c_bad != 0 and c_bun == 0:
            bun_out = json.loads(o_bun)
            s_md_p = Path(bun_out["student_booklet"]["md"])
            p_md_p = Path(bun_out["parent_booklet"]["md"])
            s_txt = s_md_p.read_text(encoding="utf-8") if s_md_p.exists() else ""
            p_txt = p_md_p.read_text(encoding="utf-8") if p_md_p.exists() else ""
            bundle_s_txt, bundle_p_txt = s_txt, p_txt
            ok_7m = (
                bun_out.get("worksheets_count") == 2
                and "plan-day-banner" in s_txt
                and "微阅读" in s_txt
                and "彩笔" in s_txt
                and "参考答案" not in s_txt
                and "评分细则" not in s_txt
                and "家长阅卷表" not in s_txt
                and "plan_kp_drill.py" not in s_txt
                and "ans-compact" in p_txt
                and "bundle-summary-table" in p_txt
                and "| 题号 | 满分 | 实得 | 判定 |" not in p_txt
                and ("6 × 4 = 24" in p_txt or "哪里" in p_txt)
            )
    rep.add("合订本分册(bundle)零泄漏与校验拦截", PASS if ok_7m else FAIL)

    # 7n) 预习规格导出(export-specs)：preview_sheet、单课/单块粒度、同日防重名与去 CLI 泄漏
    ok_7n = False
    prev_sample_day = None
    prev_math_spec = None
    prev_chi_spec = None
    if prev_plan_id and prev_plan_dir and g3_plan_id and g3_plan_dir:
        g3_md_ok = bool(
            g3_plan_md_path and g3_plan_md_path.exists()
            and "generate_dictation.py --audio" not in g3_plan_md_path.read_text(encoding="utf-8")
        )
        c_exp_p, _ = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "export-specs",
            "--child", "二上宝", "--plan", prev_plan_id,
        ], env=env)
        c_exp_g3, _ = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "export-specs",
            "--child", "二上宝", "--plan", g3_plan_id,
        ], env=env)
        p_idx_file = prev_plan_dir / "materials" / "specs_index.json"
        g3_idx_file = g3_plan_dir / "materials" / "specs_index.json"
        if c_exp_p == 0 and c_exp_g3 == 0 and p_idx_file.exists() and g3_idx_file.exists():
            p_idx = json.loads(p_idx_file.read_text(encoding="utf-8"))
            g3_idx = json.loads(g3_idx_file.read_text(encoding="utf-8"))
            unique_paths_ok = True
            all_prev_ws = []
            for d_entry in p_idx.get("days", []):
                d_spec = json.loads(Path(d_entry["spec_file"]).read_text(encoding="utf-8"))
                ws_list = d_spec.get("worksheets", [])
                paths = [w["suggested_json_path"] for w in ws_list]
                if len(paths) != len(set(paths)):
                    unique_paths_ok = False
                m_ws = next((w for w in ws_list if w["subject"] == "math" and w["task_kind"] == "preview_item"), None)
                c_ws = next((w for w in ws_list if w["subject"] == "chinese" and w["task_kind"] == "preview_item"), None)
                if prev_sample_day is None and m_ws and c_ws:
                    prev_sample_day = int(d_spec["day_no"])
                    prev_math_spec = m_ws
                    prev_chi_spec = c_ws
                all_prev_ws.extend(ws_list)

            g3_en_ws = []
            for d_entry in g3_idx.get("days", []):
                d_spec = json.loads(Path(d_entry["spec_file"]).read_text(encoding="utf-8"))
                for w in d_spec.get("worksheets", []):
                    if w["subject"] == "english" and w["task_kind"] == "preview_item":
                        g3_en_ws.append(w)

            math_prev_ws = [w for w in all_prev_ws if w["subject"] == "math" and w["task_kind"] == "preview_item"]
            chi_prev_ws = [w for w in all_prev_ws if w["subject"] == "chinese" and w["task_kind"] == "preview_item"]
            ok_7n = (
                g3_md_ok
                and unique_paths_ok
                and bool(all_prev_ws)
                and all(w.get("recommended_kind") == "preview_sheet" for w in all_prev_ws)
                and all(w.get("target_mistakes") == [] for w in all_prev_ws)
                and bool(math_prev_ws)
                and any("prereqs" in w for w in math_prev_ws)
                and any(bp.get("section_name") == "旧知唤醒热身" for bp in math_prev_ws[0].get("section_blueprint", []))
                and any(bp.get("section_name") == "看书例题仿练（试一试）" for bp in math_prev_ws[0].get("section_blueprint", []))
                and bool(chi_prev_ws)
                and any(w.get("vocab_scope", {}).get("scope_level") == "lesson" for w in chi_prev_ws)
                and any(bp.get("section_name") == "生字注音与多音字初认" for bp in chi_prev_ws[0].get("section_blueprint", []))
                and any("严禁直接出空白默写" in bp.get("notes", "") for bp in chi_prev_ws[0].get("section_blueprint", []))
                and bool(g3_en_ws)
                and g3_en_ws[0].get("vocab_scope", {}).get("scope_level") == "lesson_chunk"
                and any(bp.get("section_name") == "字母/语音与核心词初认" for bp in g3_en_ws[0].get("section_blueprint", []))
            )
    rep.add("预习规格导出(export-specs)单课粒度与防重名", PASS if ok_7n else FAIL)

    # 7o) preview 与 holiday 模式分册打包(bundle)端到端验证
    ok_7o = False
    if prev_plan_id and prev_plan_dir and prev_sample_day and prev_math_spec and prev_chi_spec and hol_plan_id and hol_plan_file:
        p_day_dir = prev_plan_dir / "materials" / f"day_{prev_sample_day:02d}"
        for old_f in p_day_dir.glob("*.json"):
            if old_f.name not in ("spec.json", "specs_index.json"):
                old_f.unlink()
        m_unit = int(prev_math_spec["unit"] or 1)
        m_kp = (prev_math_spec.get("knowledge_points") or [{}])[0].get("id") or f"M2D-{m_unit}-01"
        c_unit = int(prev_chi_spec["unit"] or 1)
        c_kp = (prev_chi_spec.get("knowledge_points") or [{}])[0].get("id") or f"C2D-{c_unit}-01"
        c_word = ((prev_chi_spec.get("vocab_scope") or {}).get("words") or ["春天"])[0]

        prev_math_sheet = {
            "schema": 1,
            "exam_id": "test_prev_math",
            "subject": "math",
            "kind": "preview_sheet",
            "title": "二年级下册数学 · 预习轻热身",
            "scope": {"grade": 2, "term": "down", "units": [m_unit]},
            "suggested_minutes": 10,
            "sections": [
                {
                    "id": "s1", "name": "旧知唤醒热身",
                    "items": [{
                        "id": "pm1", "no": 1, "unit": m_unit, "stem": "3 个十和 5 个一合起来是多少？",
                        "type": "填空", "ability": "理解", "tier": "基础",
                        "knowledge_points": [m_kp],
                        "answer": "35", "scoring_rules": "答对即可", "hint": "先回顾 100 以内数的组成",
                    }],
                },
                {
                    "id": "s2", "name": "生活入门小问",
                    "items": [{
                        "id": "pm2", "no": 2, "unit": m_unit, "stem": "看书例题后试一试：10 个十合起来是多少？{{workspace h=20}}",
                        "type": "填空", "ability": "了解", "tier": "基础",
                        "knowledge_points": [m_kp],
                        "answer": "100", "scoring_rules": "答出 100 即可", "hint": "对照教材例题十个十个地数",
                    }],
                },
            ],
        }
        prev_chi_sheet = {
            "schema": 1,
            "exam_id": "test_prev_chi",
            "subject": "chinese",
            "kind": "preview_sheet",
            "title": "二年级下册语文 · 课文预习热身",
            "scope": {"grade": 2, "term": "down", "units": [c_unit]},
            "suggested_minutes": 10,
            "sections": [
                {
                    "id": "s1", "name": "新词理解与初读小问答",
                    "items": [{
                        "id": "pc1", "no": 1, "unit": c_unit,
                        "stem": f"在课文中圈出词语「{c_word}」，再用它口头或书面写一句话：____________",
                        "type": "造句", "ability": "理解", "tier": "基础",
                        "knowledge_points": [c_kp],
                        "answer": f"示例：我喜欢「{c_word}」的画面。", "scoring_rules": "语句通顺即可", "hint": "先读课文再说句子",
                    }],
                }
            ],
        }
        Path(prev_math_spec["suggested_json_path"]).write_text(json.dumps(prev_math_sheet, ensure_ascii=False, indent=2), encoding="utf-8")
        Path(prev_chi_spec["suggested_json_path"]).write_text(json.dumps(prev_chi_sheet, ensure_ascii=False, indent=2), encoding="utf-8")

        c_pb, o_pb = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "bundle",
            "--child", "二上宝", "--plan", prev_plan_id, "--days", str(prev_sample_day), "--md-only",
        ], env=env)

        # 同时准备 holiday 计划 Day 1 (review_sheet) 与 Day 4 (preview_sheet)
        hol_dir = hol_plan_file.parent
        hol_d1 = hol_dir / "materials" / "day_01"
        hol_d4 = hol_dir / "materials" / "day_04"
        hol_d1.mkdir(parents=True, exist_ok=True)
        hol_d4.mkdir(parents=True, exist_ok=True)
        for d_clr in (hol_d1, hol_d4):
            for old_f in d_clr.glob("*.json"):
                if old_f.name not in ("spec.json", "specs_index.json"):
                    old_f.unlink()
        hol_rev_sheet = {
            "schema": 1, "exam_id": "test_hol_d1", "subject": "math", "kind": "review_sheet",
            "title": "二上数学第1天巩固复习", "scope": {"grade": 2, "term": "up", "units": [1]}, "suggested_minutes": 15,
            "sections": [{
                "id": "s1", "name": "解决问题",
                "items": [{
                    "id": "hr1", "no": 1, "unit": 1, "stem": "每盘有 5 个苹果，3 盘一共有多少个苹果？{{workspace h=20}}",
                    "type": "解决问题", "ability": "运用", "tier": "基础", "knowledge_points": ["M2U-1-01"],
                    "answer": "5 × 3 = 15（个）", "scoring_rules": "列式与单位正确", "hint": "求 3 个 5 是多少",
                }],
            }],
        }
        hol_pre_sheet = {
            "schema": 1, "exam_id": "test_hol_d4", "subject": "math", "kind": "preview_sheet",
            "title": "二下数学第4天预习热身", "scope": {"grade": 2, "term": "down", "units": [1]}, "suggested_minutes": 10,
            "sections": [{
                "id": "s1", "name": "旧知唤醒热身",
                "items": [{
                    "id": "hp1", "no": 1, "unit": 1, "stem": "回顾一下，10 个一是（    ）。",
                    "type": "填空", "ability": "了解", "tier": "基础", "knowledge_points": [m_kp],
                    "answer": "10", "scoring_rules": "填 10 即可", "hint": "数一数小棒",
                }],
            }],
        }
        (hol_d1 / "day01_math_u1_review.json").write_text(json.dumps(hol_rev_sheet, ensure_ascii=False, indent=2), encoding="utf-8")
        (hol_d4 / "day04_math_u1_preview.json").write_text(json.dumps(hol_pre_sheet, ensure_ascii=False, indent=2), encoding="utf-8")

        c_hb, o_hb = run([
            sys.executable, str(SCRIPTS / "study_plan.py"), "bundle",
            "--child", "二上宝", "--plan", hol_plan_id, "--days", "1,4", "--md-only",
        ], env=env)

        if c_pb == 0 and c_hb == 0:
            pb_out = json.loads(o_pb)
            ps_p = Path(pb_out["student_booklet"]["md"])
            pp_p = Path(pb_out["parent_booklet"]["md"])
            ps_txt = ps_p.read_text(encoding="utf-8") if ps_p.exists() else ""
            pp_txt = pp_p.read_text(encoding="utf-8") if pp_p.exists() else ""

            hb_out = json.loads(o_hb)
            hs_p = Path(hb_out["student_booklet"]["md"])
            hp_p = Path(hb_out["parent_booklet"]["md"])
            hs_txt = hs_p.read_text(encoding="utf-8") if hs_p.exists() else ""
            hp_txt = hp_p.read_text(encoding="utf-8") if hp_p.exists() else ""

            ok_7o = (
                ps_p.name.endswith("预习导学与热身册（孩子版）.md")
                and pp_p.name.endswith("预习指导与参考答案（家长版）.md")
                and "guide-card" in ps_txt
                and "识字表认读" in ps_txt
                and "参考答案" not in ps_txt
                and "评分细则" not in ps_txt
                and "家长阅卷表" not in ps_txt
                and "## 一、预习定位与单元页码总览" in pp_txt
                and "学情诊断" not in pp_txt
                and "ans-compact" in pp_txt
                and "| 题号 | 满分 | 实得 | 判定 |" not in pp_txt
                and hs_p.name.endswith("假期双轨学习册（孩子版）.md")
                and hp_p.name.endswith("假期双轨指导与答案册（家长版）.md")
                and "[巩固复习]" in hs_txt and "[新知预习]" in hs_txt
                and "review-guide-card" in hs_txt and "本课新知看书重点" in hs_txt
                and "参考答案" not in hs_txt
                and "## 一、假期双轨诊断与单元页码总览" in hp_txt
                and "[巩固复习]" in hp_txt and "[新知预习]" in hp_txt
                and "ans-compact" in hp_txt
                and "| 题号 | 满分 | 实得 | 判定 |" not in hp_txt
            )
    rep.add("预习与假期双轨分册打包(bundle)双段导学与零泄漏", PASS if ok_7o else FAIL)

    # 7p) PDF 大纲与目录页码校验（标题层级、命名目标、真实页码回填）
    ok_7p = False
    if rev_plan_id and bundle_s_txt and bundle_p_txt:
        s_h1_lines = [ln for ln in bundle_s_txt.splitlines() if ln.startswith("# ")]
        md_toc_ok = (
            len(s_h1_lines) == 1
            and "href='#day-1'" in bundle_s_txt
            and "href='#day-1-ws-1'" in bundle_s_txt
            and "data-toc-ref='day-1'" in bundle_s_txt
            and "data-toc-ref='day-1-ws-1'" in bundle_s_txt
            and 'class="exam-title"' in bundle_s_txt
            and "href='#ans-day-1'" in bundle_p_txt
            and "href='#ans-day-1-ws-1'" in bundle_p_txt
            and "data-toc-ref='ans-day-1'" in bundle_p_txt
        )
        if not with_pdf:
            ok_7p = md_toc_ok
        elif md_toc_ok:
            c_pdf_b, o_pdf_b = run([
                sys.executable, str(SCRIPTS / "study_plan.py"), "bundle",
                "--child", "二上宝", "--plan", rev_plan_id, "--days", "1",
            ], env=env)
            if c_pdf_b == 0:
                import pypdf

                pdf_b_out = json.loads(o_pdf_b)
                s_pdf = Path(pdf_b_out["student_booklet"]["pdf"])
                p_pdf = Path(pdf_b_out["parent_booklet"]["pdf"])
                if s_pdf.exists() and p_pdf.exists():
                    s_rd = pypdf.PdfReader(str(s_pdf))
                    p_rd = pypdf.PdfReader(str(p_pdf))
                    s_p1 = (s_rd.pages[0].extract_text() or "") if s_rd.pages else ""
                    p_p1 = (p_rd.pages[0].extract_text() or "") if p_rd.pages else ""
                    ok_7p = (
                        len(s_rd.outline) > 0
                        and any(isinstance(x, list) for x in s_rd.outline)
                        and "/day-1" in s_rd.named_destinations
                        and "/day-1-ws-1" in s_rd.named_destinations
                        and "P." in s_p1 and "P.00" not in s_p1
                        and len(p_rd.outline) > 0
                        and any(isinstance(x, list) for x in p_rd.outline)
                        and "/ans-day-1" in p_rd.named_destinations
                        and "/ans-day-1-ws-1" in p_rd.named_destinations
                        and "P." in p_p1 and "P.00" not in p_p1
                    )
    rep.add("PDF 大纲与目录页码校验", PASS if ok_7p else FAIL)

    def _make_tiny_png(width: int, height: int, rgb: tuple[int, int, int] = (210, 210, 210)) -> bytes:
        def _chunk(ctype: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

        raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")

    # 8) mistake_bank.py export --redo 纯题重做卷校验
    ok_8 = False
    c_rc, _ = run([
        sys.executable, str(SCRIPTS / "profile.py"), "add",
        "--id", "redo_test", "--nickname", "摘录宝", "--enrollment-year", "2024",
    ], env=env)
    if c_rc == 0:
        c_m1, o_m1 = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
            "--child", "摘录宝", "--subject", "math", "--stem", "23 + 49 = ?",
            "--wrong-answer", "62", "--correct-answer", "72", "--error-type", "进位错",
        ], env=env)
        c_m2, o_m2 = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
            "--child", "摘录宝", "--subject", "chinese", "--stem", "看拼音写词语：chūn tiān {{tianzige n=2}}",
            "--wrong-answer", "错字示例", "--correct-answer", "春天", "--error-type", "错别字",
        ], env=env)
        c_m3, o_m3 = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
            "--child", "摘录宝", "--subject", "math", "--stem", "看图计算阴影面积",
            "--image", "crops/q3.png",
        ], env=env)
        if c_m1 == 0 and c_m2 == 0 and c_m3 == 0:
            id1 = json.loads(o_m1)["mistake"]["id"]
            id3 = json.loads(o_m3)["mistake"]["id"]
            c_rd, o_rd = run([
                sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
                "--child", "摘录宝", "--redo", "--md-only",
            ], env=env)
            redo_md_path = reg_home / "children" / "redo_test" / "reports" / f"{date.today():%Y%m%d}_错题重做卷.md"
            sub_redo_path = tmp / "subset_redo.md"
            c_rs_sub, _ = run([
                sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
                "--child", "摘录宝", "--redo", "--ids", f"{id1},{id3}",
                "-o", str(sub_redo_path), "--md-only",
            ], env=env)
            if c_rd == 0 and c_rs_sub == 0 and redo_md_path.exists() and sub_redo_path.exists():
                import mistake_bank as mb_mod  # noqa: E402

                rd_txt = redo_md_path.read_text(encoding="utf-8")
                sub_txt = sub_redo_path.read_text(encoding="utf-8")
                bank_rows = json.loads(
                    (reg_home / "children" / "redo_test" / "mistakes.json").read_text(encoding="utf-8")
                )["mistakes"]
                pdf_redo_txt = mb_mod._build_redo_md("摘录宝的错题重做卷", bank_rows, 24, pure_md=False)
                forbidden = (
                    "62", "72", "进位错", "错字示例", "春天", "待复习", "[m_", "错次", "错答", "正解", "错因",
                    "{{workspace", "<div",
                )
                ok_8 = (
                    all(tok not in rd_txt for tok in forbidden)
                    and rd_txt.count("答：＿＿＿＿") == 2
                    and "{{tianzige n=2}}" in rd_txt
                    and "\n![原题配图](crops/q3.png)" in rd_txt
                    and "    ![原题配图](crops/q3.png)" not in rd_txt
                    and pdf_redo_txt.count("{{workspace h=24}}") == 2
                    and "{{tianzige n=2}}" in pdf_redo_txt
                    and "23 + 49 = ?" in sub_txt
                    and "看图计算阴影面积" in sub_txt
                    and "看拼音写词语" not in sub_txt
                )
    rep.add("错题重做卷(export --redo)纯题无答案校验", PASS if ok_8 else FAIL)

    # 9) render_pdf.py 本地图片自动内联校验
    ok_9 = False
    img_dir = tmp / "img_inline_test"
    img_dir.mkdir(parents=True, exist_ok=True)
    (img_dir / "sample.png").write_bytes(_make_tiny_png(4, 4))
    sample_md = img_dir / "doc.md"
    sample_md.write_text("# 配图测试\n\n1. 看图回答：\n\n    ![原图](sample.png)\n\n    {{workspace h=15}}\n", encoding="utf-8")
    sample_html = img_dir / "doc.html"
    c_ih, _ = run([
        sys.executable, str(SCRIPTS / "render_pdf.py"),
        str(sample_md), "--html-only", "-o", str(sample_html),
    ], env=env)
    if c_ih == 0 and sample_html.exists():
        h_txt = sample_html.read_text(encoding="utf-8")
        html_ok = ("data:image/png;base64," in h_txt) and ('src="sample.png"' not in h_txt)
        if not with_pdf:
            ok_9 = html_ok
        elif html_ok:
            sample_pdf = img_dir / "doc.pdf"
            c_ip, _ = run([
                sys.executable, str(SCRIPTS / "render_pdf.py"),
                str(sample_md), "-o", str(sample_pdf),
            ], env=env)
            ok_9 = c_ip == 0 and sample_pdf.exists() and sample_pdf.stat().st_size > 1000
    rep.add("render_pdf 本地图片自动内联校验", PASS if ok_9 else FAIL)

    # 10) crop_image.py 坐标解析与实图裁剪校验
    ok_10 = False
    crop_detail = ""
    import crop_image as crop_mod  # noqa: E402

    try:
        assert crop_mod.parse_norm_box("0.1,0.2,0.5,0.6") == (0.1, 0.2, 0.5, 0.6)
        assert crop_mod.norm_box_to_pixels((0.25, 0.25, 0.75, 0.75), 20, 20) == (5, 5, 15, 15)
        assert crop_mod.norm_box_to_pixels((0.0, 0.0, 0.5, 0.5), 100, 100, pad=0.1) == (0, 0, 60, 60)
        for bad_spec in ("0.8,0.2,0.5,0.6", "0,0,1.2,1", "0.1,0.2,0.3"):
            try:
                crop_mod.parse_norm_box(bad_spec)
                raise AssertionError(f"非法坐标未报错: {bad_spec}")
            except ValueError:
                pass
        safe_name = crop_mod.sanitize_crop_name("../a/b")
        assert ".." not in safe_name and "/" not in safe_name and safe_name

        try:
            backend = crop_mod.detect_backend()
        except RuntimeError:
            backend = ""

        if not backend:
            ok_10 = True
            crop_detail = "纯函数通过（无 PIL/sips，跳过实图裁剪）"
        else:
            cdir = tmp / "crop_test"
            cdir.mkdir(parents=True, exist_ok=True)
            photo = cdir / "photo.png"
            photo.write_bytes(_make_tiny_png(20, 20))
            c_info, o_info = run([sys.executable, str(SCRIPTS / "crop_image.py"), str(photo), "--info"], env=env)
            single_out = cdir / "out_single.png"
            c_sg, _ = run([
                sys.executable, str(SCRIPTS / "crop_image.py"), str(photo),
                "--box", "0.25,0.25,0.75,0.75", "--print-clean", "-o", str(single_out),
            ], env=env)
            c_sg_info, o_sg_info = run([sys.executable, str(SCRIPTS / "crop_image.py"), str(single_out), "--info"], env=env)
            batch_dir = cdir / "batch"
            c_bt, o_bt = run([
                sys.executable, str(SCRIPTS / "crop_image.py"), str(photo),
                "--crop", "q1=0.0,0.0,0.5,0.5", "--crop", "q2=0.5,0.5,1.0,1.0",
                "-o", str(batch_dir),
            ], env=env)
            if c_info == 0 and c_sg == 0 and c_sg_info == 0 and c_bt == 0:
                info_d = json.loads(o_info)
                sg_d = json.loads(o_sg_info)
                bt_list = json.loads(o_bt)
                ok_10 = (
                    info_d["width"] == 20 and info_d["height"] == 20
                    and single_out.exists() and sg_d["width"] == 10 and sg_d["height"] == 10
                    and len(bt_list) == 2
                    and all(Path(it["path"]).exists() and it["width"] == 10 and it["height"] == 10 for it in bt_list)
                )
                crop_detail = f"backend={backend}"
    except Exception as exc:
        crop_detail = str(exc)
    rep.add("crop_image 坐标解析与实图裁剪校验", PASS if ok_10 else FAIL, crop_detail)

    # 11) render_pdf 纯 Markdown 方框/横线增强与防误伤校验
    ok_11 = False
    enh_detail = ""
    try:
        import render_pdf as rp_mod  # noqa: E402

        sample_pure_md = "\n\n".join([
            "眼睛：□ ○ □ ＝ □（　　）",
            "腿：＿＿＿ ○ ＿＿＿ ＝ ＿＿＿（　　）",
            "复核：□粗心 □进退位",
            "在 ○ 里填 >、< 或 =，以及 ●●●　○○○○○○",
            "示例：`□ ○ □ ＝ □`",
        ])
        h = rp_mod.build_html(sample_pure_md)
        ok_11 = (
            h.count('class="math-box"') == 3
            and h.count('class="math-op"') == 2
            and h.count('class="write-line"') == 3
            and "□粗心" in h
            and "□进退位" in h
            and "在 ○ 里填" in h
            and "○○○○○○" in h
            and "<code>□ ○ □ ＝ □</code>" in h
        )
        if not ok_11:
            enh_detail = (
                f"box={h.count('class=\"math-box\"')} op={h.count('class=\"math-op\"')} "
                f"line={h.count('class=\"write-line\"')}"
            )
    except Exception as exc:
        enh_detail = str(exc)
    rep.add("render_pdf 纯 Markdown 方框/横线增强与防误伤校验", PASS if ok_11 else FAIL, enh_detail)

    # 12) 错题题型记录与排除/筛选过滤校验
    ok_12 = False
    qt_detail = ""
    try:
        tb_bank = json.loads(bank_file.read_text(encoding="utf-8"))["mistakes"]
        tb_has_qtype = any(m.get("id") == "m_001" and m.get("question_type") == "填空" for m in tb_bank)
        c_qt_add, _ = run([
            sys.executable, str(SCRIPTS / "profile.py"), "add",
            "--id", "qtype_test", "--nickname", "滤题宝", "--enrollment-year", "2024",
        ], env=env)
        adds = [
            ("口算", "4 × 4 = 16"),
            ("算一算", "5 × 6 = 30"),
            ("填空", "3 个 5 相加是（ ）"),
            ("解决问题", "青蛙有多少条腿？"),
        ]
        add_ok = c_qt_add == 0
        for qt, st in adds:
            rc, _ = run([
                sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
                "--child", "滤题宝", "--subject", "math", "--qtype", qt, "--stem", st,
            ], env=env)
            add_ok = add_ok and (rc == 0)

        out_exc = tmp / "qt_exc.md"
        out_inc = tmp / "qt_inc.md"
        out_def = tmp / "qt_def.md"
        out_nodef = tmp / "qt_nodef.md"
        c_exc, o_exc = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
            "--child", "滤题宝", "--redo", "--exclude-type", "算一算",
            "-o", str(out_exc), "--md-only",
        ], env=env)
        c_inc, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
            "--child", "滤题宝", "--redo", "--type", "应用题",
            "-o", str(out_inc), "--md-only",
        ], env=env)
        c_up1, _ = run([
            sys.executable, str(SCRIPTS / "profile.py"), "update",
            "滤题宝", "--exclude-types", "算一算",
        ], env=env)
        c_def, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
            "--child", "滤题宝", "--redo", "-o", str(out_def), "--md-only",
        ], env=env)
        c_nodef, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
            "--child", "滤题宝", "--redo", "--no-default-exclude",
            "-o", str(out_nodef), "--md-only",
        ], env=env)
        c_up2, _ = run([
            sys.executable, str(SCRIPTS / "profile.py"), "update",
            "滤题宝", "--exclude-types", "none",
        ], env=env)
        _, o_prof = run([sys.executable, str(SCRIPTS / "profile.py"), "get", "滤题宝"], env=env)
        prof_cleared = json.loads(o_prof).get("mistake_exclude_types") == []

        if (
            tb_has_qtype and add_ok and c_exc == 0 and c_inc == 0
            and c_up1 == 0 and c_def == 0 and c_nodef == 0 and c_up2 == 0
        ):
            t_exc = out_exc.read_text(encoding="utf-8")
            t_inc = out_inc.read_text(encoding="utf-8")
            t_def = out_def.read_text(encoding="utf-8")
            t_nodef = out_nodef.read_text(encoding="utf-8")
            ok_12 = (
                "4 × 4 = 16" not in t_exc and "5 × 6 = 30" not in t_exc
                and "3 个 5 相加是（ ）" in t_exc and "青蛙有多少条腿？" in t_exc
                and "已按题型排除 2 题" in o_exc
                and "青蛙有多少条腿？" in t_inc and "3 个 5 相加是（ ）" not in t_inc
                and "4 × 4 = 16" not in t_def and "5 × 6 = 30" not in t_def
                and "3 个 5 相加是（ ）" in t_def and "青蛙有多少条腿？" in t_def
                and "4 × 4 = 16" in t_nodef and "5 × 6 = 30" in t_nodef
                and prof_cleared
            )
        if not ok_12:
            qt_detail = (
                f"tb={tb_has_qtype} add={add_ok} rc=({c_exc},{c_inc},{c_up1},{c_def},{c_nodef},{c_up2}) "
                f"cleared={prof_cleared} exc_msg={o_exc.strip()}"
            )
    except Exception as exc:
        qt_detail = str(exc)
    rep.add("错题题型记录与排除/筛选过滤校验", PASS if ok_12 else FAIL, qt_detail)

    # 13) validate_redo_md.py 纯题重做单门禁校验（正例 + 各类反例）
    ok_13 = False
    vrd_detail = ""
    try:
        import validate_redo_md as vrd_mod  # noqa: E402

        vrd_dir = tmp / "vrd_test"
        (vrd_dir / "crops").mkdir(parents=True, exist_ok=True)
        (vrd_dir / "crops" / "q1.png").write_bytes(_make_tiny_png(6, 6))
        good_md = "\n".join([
            "# 二年级上册数学 · 错题重做单",
            "",
            "> 姓名：＿＿＿＿　　日期：＿＿＿＿　　用时：＿＿分钟",
            "",
            "## 一、填空题（共 3 题）",
            "",
            "### 1.",
            "",
            "如图，共有（　　）个苹果。",
            "",
            "![苹果图](crops/q1.png)",
            "",
            "### 2.",
            "",
            "下面的图形分别表示什么数？",
            "",
            "### 3.",
            "",
            "在计数器上，用 3 颗珠一共可以表示出（ ）个不同的三位数。",
            "",
            "## 二、解决问题（共 1 题）",
            "",
            "### 1.",
            "",
            "小明买了 5 支铅笔，每支 2 元，一共多少元？",
            "",
            "> 解：",
            ">",
            "> 　",
            ">",
            "> 答：＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿",
            "",
        ])
        r_good = vrd_mod.validate_redo_markdown(good_md, base_dir=vrd_dir)
        bad_cases = {
            "来源残留": good_md.replace("> 姓名", "来源：某目录\n\n> 姓名"),
            "照片页码": good_md.replace("## 一、填空题（共 3 题）", "## p66（第一单元）"),
            "占位替图": good_md.replace("![苹果图](crops/q1.png)", "（图见原卷 p67）"),
            "缺失图片": good_md.replace("crops/q1.png", "crops/missing.png"),
            "视觉词缺图": good_md.replace("\n![苹果图](crops/q1.png)\n", "\n"),
            "应用题无留白": good_md.split("> 解：")[0],
            "仅写答缺答题框": good_md.replace("> 解：\n>\n> 　\n>\n> 答：", "> 答："),
            "存疑批注": good_md + "\n〔存疑〕待家长确认\n",
        }
        bad_results = {k: vrd_mod.validate_redo_markdown(v, base_dir=vrd_dir)["ok"] for k, v in bad_cases.items()}
        ok_13 = r_good["ok"] and not any(bad_results.values())
        if not ok_13:
            vrd_detail = f"good={r_good} bad={bad_results}"
    except Exception as exc:
        vrd_detail = str(exc)
    rep.add("validate_redo_md 重做单门禁校验", PASS if ok_13 else FAIL, vrd_detail)

    # 14) crop_image.py --remove-red / --grid / --manifest 校验
    ok_14 = False
    ext_crop_detail = ""
    try:
        be_14 = ""
        try:
            be_14 = crop_mod.detect_backend()
        except RuntimeError:
            be_14 = ""
        if be_14 != "pil":
            ok_14 = True
            ext_crop_detail = f"跳过 Pillow 专属增强校验（backend={be_14 or 'none'}）"
        else:
            from PIL import Image  # noqa: E402

            mdir = tmp / "crop_ext_test"
            mdir.mkdir(parents=True, exist_ok=True)
            src_a = mdir / "a.png"
            src_b = mdir / "b.png"
            img_a = Image.new("RGB", (20, 20), (255, 255, 255))
            # 左侧画红笔像素，右侧画黑色印刷像素
            for y in range(4, 16):
                img_a.putpixel((5, y), (220, 30, 30))
                img_a.putpixel((14, y), (15, 15, 15))
            img_a.save(src_a)
            img_b = Image.new("RGB", (20, 20), (240, 240, 240))
            img_b.save(src_b)

            no_red_out = mdir / "no_red.png"
            grid_out = mdir / "grid.png"
            manifest_path = mdir / "crops.json"
            manifest_out_dir = mdir / "m_crops"
            manifest_path.write_text(json.dumps({
                "crops": [
                    {"image": "a.png", "name": "qa", "box": [0.0, 0.0, 1.0, 1.0], "remove_red": True},
                    {"image": "b.png", "name": "qb", "box": "0.0,0.0,0.5,0.5"},
                ]
            }, ensure_ascii=False), encoding="utf-8")

            c_nr, _ = run([
                sys.executable, str(SCRIPTS / "crop_image.py"), str(src_a),
                "--box", "0.0,0.0,1.0,1.0", "--remove-red", "-o", str(no_red_out),
            ], env=env)
            c_gr, _ = run([
                sys.executable, str(SCRIPTS / "crop_image.py"), str(src_a),
                "--grid", "-o", str(grid_out),
            ], env=env)
            mf_env = os.environ.copy()
            mf_env.update(env)
            mf_proc = subprocess.run([
                sys.executable, str(SCRIPTS / "crop_image.py"),
                "--manifest", str(manifest_path), "-o", str(manifest_out_dir),
            ], env=mf_env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            c_mf, o_mf = mf_proc.returncode, mf_proc.stdout
            if c_nr == 0 and c_gr == 0 and c_mf == 0:
                cleaned = Image.open(no_red_out).convert("RGB")
                red_px = cleaned.getpixel((5, 10))
                blk_px = cleaned.getpixel((14, 10))
                mf_list = json.loads(o_mf)
                ok_14 = (
                    red_px == (255, 255, 255)
                    and blk_px == (15, 15, 15)
                    and "WARN: --remove-red" in (mf_proc.stderr or "")
                    and grid_out.exists()
                    and len(mf_list) == 2
                    and all(Path(it["path"]).exists() for it in mf_list)
                )
                if not ok_14:
                    ext_crop_detail = f"red_px={red_px} blk_px={blk_px} mf={len(mf_list)}"
            else:
                ext_crop_detail = f"rc=({c_nr},{c_gr},{c_mf})"
    except Exception as exc:
        ext_crop_detail = str(exc)
    rep.add("crop_image 去红笔/网格/manifest 批处理校验", PASS if ok_14 else FAIL, ext_crop_detail)

    # 15) render_pdf.py 答题框美化 + --strict-images 阻断校验
    ok_15 = False
    ab_detail = ""
    try:
        import render_pdf as rp_mod2  # noqa: E402

        ab_md = "\n\n".join([
            "> 姓名：＿＿＿＿　　日期：＿＿＿＿",
            "## 一、解决问题（共 2 题）",
            "### 1.",
            "小明买了 5 支铅笔，每支 2 元，一共多少元？",
            "> 解：\n>\n> 　\n>\n> 答：＿＿＿＿＿＿＿＿＿＿",
            "### 2.",
            "请画一条 4 厘米长的线段。",
            "> 画一画：\n>\n> 　",
            "![缺失图](not_exist_12345.png)",
        ])
        h_ab = rp_mod2.build_html(ab_md, base_dir=tmp)
        strict_failed = False
        try:
            rp_mod2.build_html(ab_md, base_dir=tmp, strict_images=True)
        except ValueError:
            strict_failed = True
        ok_15 = (
            h_ab.count('class="answer-box"') == 2
            and h_ab.count("<blockquote>") == 1
            and "姓名：" in h_ab
            and strict_failed
        )
        if not ok_15:
            ab_detail = (
                f"answer_box={h_ab.count('class=\"answer-box\"')} "
                f"plain_bq={h_ab.count('<blockquote>')} strict={strict_failed}"
            )
    except Exception as exc:
        ab_detail = str(exc)
    rep.add("render_pdf 答题框美化与缺失配图严格阻断校验", PASS if ok_15 else FAIL, ab_detail)

    # 16) mistake_bank.py export --redo 按题型分组与差异化留白校验
    ok_16 = False
    grp_detail = ""
    try:
        c_gp, _ = run([
            sys.executable, str(SCRIPTS / "profile.py"), "add",
            "--id", "grp_test", "--nickname", "分组宝", "--enrollment-year", "2024",
        ], env=env)
        gp_items = [
            ("填空", "1 个十和 2 个一是（　　）"),
            ("应用题", "小红有 5 个苹果，妈妈又给了 3 个，现在有几个？"),
            ("操作", "请在下面画一条 4 厘米长的线段。"),
        ]
        gp_add_ok = c_gp == 0
        for qt, st in gp_items:
            rc, _ = run([
                sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
                "--child", "分组宝", "--subject", "math", "--qtype", qt, "--stem", st,
            ], env=env)
            gp_add_ok = gp_add_ok and (rc == 0)
        gp_md = tmp / "grp_redo.md"
        c_ge, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
            "--child", "分组宝", "--redo", "-o", str(gp_md), "--md-only",
        ], env=env)
        if gp_add_ok and c_ge == 0 and gp_md.exists():
            gt = gp_md.read_text(encoding="utf-8")
            import validate_redo_md as vrd_mod2  # noqa: E402

            vrd_gp = vrd_mod2.validate_redo_markdown(gt, base_dir=tmp)
            idx_fill = gt.find("## 一、填空题")
            idx_op = gt.find("## 二、操作与作图")
            idx_solve = gt.find("## 三、解决问题")
            fill_seg = gt[idx_fill:idx_op] if 0 <= idx_fill < idx_op else ""
            op_seg = gt[idx_op:idx_solve] if 0 <= idx_op < idx_solve else ""
            solve_seg = gt[idx_solve:] if idx_solve >= 0 else ""
            ok_16 = (
                0 <= idx_fill < idx_op < idx_solve
                and "### 1." in fill_seg and "### 1." in op_seg and "### 1." in solve_seg
                and "> 解：" not in fill_seg
                and "> 画一画：" in op_seg
                and "> 解：" in solve_seg and "> 答：＿＿" in solve_seg
                and vrd_gp["ok"]
            )
            if not ok_16:
                grp_detail = f"pos=({idx_fill},{idx_op},{idx_solve}) vrd={vrd_gp}"
        else:
            grp_detail = f"add={gp_add_ok} rc={c_ge}"
    except Exception as exc:
        grp_detail = str(exc)
    rep.add("错题重做卷按题型分组与差异化留白校验", PASS if ok_16 else FAIL, grp_detail)

    # 17) v0.9.0 新增矢量指令、JSON figure / stem SVG 校验与 render_pdf SVG 内联
    ok_17 = False
    fig17_detail = ""
    try:
        import directives as dir_mod2  # noqa: E402
        import render_pdf as rp_mod3  # noqa: E402
        import validate_exam as ve_mod2  # noqa: E402

        def _raises_val(fn) -> bool:
            try:
                fn()
            except ValueError:
                return True
            return False

        svg_c_empty = dir_mod2.fig_counter()
        svg_c_beads = dir_mod2.fig_counter(beads="2,0,3")
        err_c = _raises_val(lambda: dir_mod2.fig_counter(beads="10,0,0"))

        svg_t_one = dir_mod2.fig_target(hits="100:2,10:1")
        svg_t_grp = dir_mod2.fig_target(group="丽丽@100:2,10:3,1:1|萌萌@100:3,10:0,1:4")
        err_t = _raises_val(lambda: dir_mod2.fig_target(hits="50:1"))

        svg_p = dir_mod2.fig_pattern(seq="smile_w*3,smile_g*2", blank="2")
        err_p = _raises_val(lambda: dir_mod2.fig_pattern(seq="unknown_x"))

        svg_d = dir_mod2.fig_dotarray(rows="6", cols="7", split_col="5")
        err_d = _raises_val(lambda: dir_mod2.fig_dotarray(rows="20", cols="7"))

        svg_nl = dir_mod2.fig_numline(min="0", max="49", step="7", subticks="7", jumps="0:7:4")

        # validate_exam: figure: {"type": "target", ...} 与 stem 内联 ![图](figures/x.svg)
        fig_dir = tmp / "figures"
        fig_dir.mkdir(exist_ok=True)
        svg_file = fig_dir / "x.svg"
        svg_file.write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 20 20'>"
            "<circle cx='10' cy='10' r='8' fill='#fff' stroke='#000'/></svg>",
            encoding="utf-8",
        )
        ex17 = {
            "schema": 1,
            "exam_id": "20261226-fig17-test",
            "created_at": "2026-12-26",
            "child": {"id": "fig17", "nickname": "图图", "grade": 2, "term": "上"},
            "subject": "math",
            "kind": "topic",
            "title": "二年级数学上册 · 图形测试",
            "scope": {"grade": 2, "term": "up", "units": [1], "textbook_edition": "苏教版"},
            "difficulty_level": "standard",
            "total_points": 10,
            "suggested_minutes": 10,
            "sections": [{
                "id": "s1",
                "name": "一、看图题",
                "points": 10,
                "items": [
                    {
                        "id": "q1",
                        "stem": "看靶盘算得分。",
                        "type": "看图列式",
                        "points": 5,
                        "unit": 1,
                        "ability": "掌握",
                        "tier": "基础",
                        "answer": "231",
                        "scoring_rules": "算对得 5 分。",
                        "hint": "分别数出 100 环、10 环和 1 环。",
                        "figure": {"type": "target", "rings": "100,10,1", "hits": "100:2,10:3,1:1"},
                    },
                    {
                        "id": "q2",
                        "stem": "观察下面的图回答问题。\n![图](figures/x.svg)",
                        "type": "看图列式",
                        "points": 5,
                        "unit": 1,
                        "ability": "理解",
                        "tier": "基础",
                        "answer": "1",
                        "scoring_rules": "答对得 5 分。",
                        "hint": "数一数圆形个数。",
                    },
                ],
            }],
        }
        ve_errs, _ = ve_mod2.validate_exam(ex17)
        html_svg = rp_mod3.build_html("![图](figures/x.svg)", base_dir=tmp, strict_images=True)

        ok_17 = (
            "<svg" in svg_c_empty
            and svg_c_beads.count("<ellipse") == 5
            and err_c
            and "<svg" in svg_t_one
            and "丽丽" in svg_t_grp and "萌萌" in svg_t_grp
            and err_t
            and svg_p.count("stroke-dasharray") == 2
            and err_p
            and svg_d.count("<circle") == 42
            and "stroke-dasharray" in svg_d
            and err_d
            and svg_nl.count(" Q ") == 4
            and not ve_errs
            and "data:image/svg+xml;base64," in html_svg
        )
        if not ok_17:
            fig17_detail = (
                f"ell={svg_c_beads.count('<ellipse')} errs=({err_c},{err_t},{err_p},{err_d}) "
                f"dots={svg_d.count('<circle')} jumps={svg_nl.count(' Q ')} "
                f"ve={ve_errs} b64={'data:image/svg+xml;base64,' in html_svg}"
            )
    except Exception as exc:
        fig17_detail = str(exc)
    rep.add("v0.9.0 新增矢量指令/SVG 内联/figure 校验", PASS if ok_17 else FAIL, fig17_detail)

    # 18) generate_figure.py prompt / generate --dry-run / compose
    ok_18 = False
    gf_detail = ""
    try:
        import generate_figure as gf_mod  # noqa: E402

        presets_ok = True
        for pr in ("lineart", "icon", "redraw", "preserve-ratio", "scene"):
            rc_p, out_p = run([
                sys.executable, str(SCRIPTS / "generate_figure.py"),
                "prompt", "--desc", "一只小青蛙", "--preset", pr, "--json",
            ], env=env)
            if rc_p != 0:
                presets_ok = False
                gf_detail = f"prompt {pr} rc={rc_p}"
                break
            pj = json.loads(out_p)
            if not pj.get("prompt") or not pj.get("verify_checklist"):
                presets_ok = False
                gf_detail = f"prompt {pr} empty fields"
                break

        dry_env = {k: v for k, v in env.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")}
        rc_dr, out_dr = run([
            sys.executable, str(SCRIPTS / "generate_figure.py"),
            "generate", "--desc", "测试线稿", "--preset", "lineart", "--dry-run",
            "-o", str(tmp / "dry_out.png"),
        ], env=dry_env)
        dry_ok = (rc_dr == 0) and json.loads(out_dr).get("dry_run") is True

        comp_ok = False
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            comp_ok = gf_mod.expand_sequence("a*2,b*3", {"a", "b"}) == ["a", "a", "b", "b", "b"]
        else:
            icon_a = tmp / "icon_a.png"
            icon_b = tmp / "icon_b.png"
            ia = Image.new("RGB", (60, 60), (255, 255, 255))
            ImageDraw.Draw(ia).ellipse([10, 10, 50, 50], fill=(0, 0, 0))
            ia.save(icon_a)
            ib = Image.new("RGB", (60, 60), (255, 255, 255))
            ImageDraw.Draw(ib).rectangle([10, 10, 50, 50], fill=(0, 0, 0))
            ib.save(icon_b)
            comp_out = tmp / "comp_out.png"
            rc_c, out_c = run([
                sys.executable, str(SCRIPTS / "generate_figure.py"),
                "compose",
                "--item", f"a={icon_a}",
                "--item", f"b={icon_b}",
                "--seq", "a*2,b*3",
                "--labels", "①,②,③,④,⑤",
                "--frame", "--ellipsis", "--trim",
                "-o", str(comp_out),
            ], env=env)
            if rc_c == 0 and comp_out.exists():
                cj = json.loads(out_c)
                comp_ok = cj.get("count") == 5 and cj.get("sequence") == ["a", "a", "b", "b", "b"]
            else:
                gf_detail = f"compose rc={rc_c} out={out_c[:200]}"

        ok_18 = presets_ok and dry_ok and comp_ok
        if not ok_18 and not gf_detail:
            gf_detail = f"presets={presets_ok} dry={dry_ok} comp={comp_ok}"
    except Exception as exc:
        gf_detail = str(exc)
    rep.add("generate_figure 提示词/dry-run/compose 拼排校验", PASS if ok_18 else FAIL, gf_detail)

    # 19) crop_image.py --rotate / --auto-trim / --adaptive-clean / manifest 扩展字段
    ok_19 = False
    c19_detail = ""
    try:
        try:
            from PIL import Image
        except ImportError:
            ok_19 = True
            c19_detail = "无 Pillow 环境，跳过"
        else:
            src19 = tmp / "src19.png"
            W19, H19 = 60, 40
            im19 = Image.new("RGB", (W19, H19), (255, 255, 255))
            px19 = im19.load()
            for y in range(H19):
                for x in range(W19):
                    if x < 4 or x >= W19 - 4 or y < 4 or y >= H19 - 4:
                        px19[x, y] = (10, 10, 10)  # 四周 4px 黑边
                    else:
                        bg = 150 + int(70 * (x - 4) / max(1, W19 - 9))  # 渐变阴影背景
                        px19[x, y] = (bg, bg, bg)
            for x in range(12, 48):
                px19[x, 20] = (10, 10, 10)  # 中间黑线
                px19[x, 21] = (10, 10, 10)
            im19.save(src19)

            rot_out = tmp / "c19_rot.png"
            trim_out = tmp / "c19_trim.png"
            adap_out = tmp / "c19_adap.png"
            mf19_path = tmp / "c19_manifest.json"
            mf19_dir = tmp / "c19_mf_out"
            mf19_path.write_text(json.dumps({
                "crops": [{
                    "image": str(src19),
                    "name": "cleaned",
                    "box": [0, 0, 1, 1],
                    "rotate": 90,
                    "auto_trim": True,
                    "adaptive_clean": True,
                }]
            }), encoding="utf-8")

            c_r, _ = run([sys.executable, str(SCRIPTS / "crop_image.py"), str(src19), "--box", "0,0,1,1", "--rotate", "90", "-o", str(rot_out)], env=env)
            c_t, _ = run([sys.executable, str(SCRIPTS / "crop_image.py"), str(src19), "--box", "0,0,1,1", "--auto-trim", "-o", str(trim_out)], env=env)
            c_a, _ = run([sys.executable, str(SCRIPTS / "crop_image.py"), str(src19), "--box", "0,0,1,1", "--auto-trim", "--adaptive-clean", "-o", str(adap_out)], env=env)
            c_m, o_m = run([sys.executable, str(SCRIPTS / "crop_image.py"), "--manifest", str(mf19_path), "-o", str(mf19_dir)], env=env)

            if c_r == 0 and c_t == 0 and c_a == 0 and c_m == 0:
                rot_sz = Image.open(rot_out).size
                trim_im = Image.open(trim_out).convert("L")
                adap_im = Image.open(adap_out).convert("L")
                # auto-trim 应去掉四周黑边并明显缩小尺寸
                trimmed_smaller = trim_im.size[0] < W19 and trim_im.size[1] < H19
                corner_not_black = trim_im.getpixel((0, 0)) > 100
                # adaptive-clean 应把阴影背景拉白 (>240)，同时保留中间黑线 (<80)
                aw, ah = adap_im.size
                bg_sample = adap_im.getpixel((max(0, aw // 4), max(0, ah // 4)))
                line_min = min(adap_im.getpixel((aw // 2, y)) for y in range(ah))
                mf_list = json.loads(o_m)
                mf_im = Image.open(mf_list[0]["path"]).convert("L") if mf_list else None
                ok_19 = (
                    rot_sz == (H19, W19)
                    and trimmed_smaller
                    and corner_not_black
                    and bg_sample > 240
                    and line_min < 80
                    and mf_im is not None
                    and mf_im.size[0] < H19
                    and mf_im.size[1] < W19
                )
                if not ok_19:
                    c19_detail = (
                        f"rot={rot_sz} trim={trim_im.size} corner={trim_im.getpixel((0, 0))} "
                        f"bg={bg_sample} line_min={line_min} mf_sz={mf_im.size if mf_im else None}"
                    )
            else:
                c19_detail = f"rc=({c_r},{c_t},{c_a},{c_m})"
    except Exception as exc:
        c19_detail = str(exc)
    rep.add("crop_image 旋转/自动裁边/自适应去阴影/manifest 校验", PASS if ok_19 else FAIL, c19_detail)

    # 20) render_pdf _enhance_fill_tables 自动撑高学生填空表且不误伤评分/计划/连线/纯数据/图片表
    ok_20 = False
    c20_detail = ""
    try:
        if str(SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SCRIPTS))
        import render_pdf as _rp

        def _body(doc_html: str) -> str:
            return doc_html.split("<body>", 1)[1]

        h_empty = _body(_rp.build_html(
            "| 交通工具 | 约坐 900 人 | 约坐 200 人 | 约坐 30 人 |\n"
            "|---|---|---|---|\n"
            "| | | | |\n"
        ))
        ok_empty = (
            'class="fill-table"' in h_empty
            and 'class="fill-row"' in h_empty
            and 'class="fill-cell"' in h_empty
            and "&nbsp;" in h_empty
        )

        h_mixed = _body(_rp.build_html(
            "| 项目 | A | B |\n"
            "|:---:|:---:|:---:|\n"
            "| 名称 | | （　）元 |\n"
        ))
        ok_mixed = (
            'class="fill-table"' in h_mixed
            and 'class="fill-row"' in h_mixed
            and "text-align: center" in h_mixed
            and 'class="fill-cell">名称<' not in h_mixed
            and h_mixed.count("fill-cell") == 2
        )

        h_data = _body(_rp.build_html(
            "| 物品 | 铅笔 | 橡皮 |\n"
            "|---|---|---|\n"
            "| 单价 | 2元 | 3元 |\n"
        ))
        ok_data = "fill-table" not in h_data

        h_img = _body(_rp.build_html(
            '<table><tbody><tr><td><img src="data:image/png;base64,AA=="></td><td>A</td></tr></tbody></table>'
        ))
        ok_img = "fill-table" not in h_img

        h_grading = _body(_rp.build_html(
            '<div class="grading" markdown="1">\n\n'
            "| 题号 | 满分 | 实得 |\n"
            "|---|---|---|\n"
            "| 第 1 题 | 5 | |\n\n"
            "</div>\n"
        ))
        ok_grading = "fill-table" not in h_grading

        h_other = _body(_rp.build_html(
            '<table class="plan-table"><tbody><tr><td></td></tr></tbody></table>\n'
            '<table class="lx-table"><tbody><tr><td></td></tr></tbody></table>\n'
        ))
        ok_other = "fill-table" not in h_other

        ok_20 = ok_empty and ok_mixed and ok_data and ok_img and ok_grading and ok_other
        if not ok_20:
            c20_detail = (
                f"empty={ok_empty} mixed={ok_mixed} data={ok_data} "
                f"img={ok_img} grading={ok_grading} other={ok_other}"
            )
    except Exception as exc:
        c20_detail = str(exc)
    rep.add("render_pdf 填空表格自动撑高与排除保护", PASS if ok_20 else FAIL, c20_detail)

    # 21) render_pdf _enhance_question_leads 仅包裹题头+可选导语+首图/首表且排除保护
    ok_21 = False
    c21_detail = ""
    try:
        if str(SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SCRIPTS))
        import render_pdf as _rp21

        h_q = _rp21.build_html(
            "## 四、解决问题\n\n"
            "### 1. 三种交通工具\n\n"
            "下面有三种交通工具。\n\n"
            '<p><img src="data:image/png;base64,AA=="></p>\n\n'
            "（1）填空\n\n"
            "> 解：\n\n"
            "### 2. 跳格\n\n"
            '<div class="fig"><svg></svg></div>\n\n'
            "每次跳几格？\n\n"
            "### 3. 纯文字题\n\n"
            "小明有 5 本书。\n\n"
            "> 解：\n"
        ).split("<body>", 1)[1]
        parts_q = h_q.split('<div class="q-lead">')
        lead1 = parts_q[1].split("</div>", 1)[0] if len(parts_q) > 1 else ""
        lead2 = parts_q[2].split("</div>", 1)[0] if len(parts_q) > 2 else ""
        seg2 = h_q.split("<h3>2. 跳格</h3>", 1)[1].split("<h3>3. 纯文字题</h3>", 1)[0] if "<h3>2. 跳格</h3>" in h_q and "<h3>3. 纯文字题</h3>" in h_q else ""
        ok_wrap = (
            h_q.count('<div class="q-lead">') == 2
            and "<h2>四、解决问题</h2>" in parts_q[0]
            and "<h3>1. 三种交通工具</h3>" in lead1
            and "下面有三种交通工具。" in lead1
            and "<img" in lead1
            and "（1）填空" not in lead1
            and "answer-box" not in lead1
            and "<h3>2. 跳格</h3>" in lead2
            and 'class="fig"' in lead2
            and seg2.count("</div>") == 2
            and "每次跳几格？" in seg2.rsplit("</div>", 1)[1]
            and "<h3>3. 纯文字题</h3>" not in lead2
        )

        h_skip = _rp21.build_html(
            '<h3 id="ans-day-1">1. Day 1</h3>\n\n'
            '<p><img src="data:image/png;base64,AA=="></p>\n\n'
            "### 复习目标\n\n"
            '<p><img src="data:image/png;base64,AA=="></p>\n\n'
            '<div class="guide-card">\n\n'
            "<h3>1. 卡片</h3>\n\n"
            '<p><img src="data:image/png;base64,AA=="></p>\n\n'
            "</div>\n"
        ).split("<body>", 1)[1]
        ok_skip = '<div class="q-lead">' not in h_skip

        ok_21 = ok_wrap and ok_skip
        if not ok_21:
            q_count = h_q.count('<div class="q-lead">')
            c21_detail = f"wrap={ok_wrap} skip={ok_skip} count={q_count}"
    except Exception as exc:
        c21_detail = str(exc)
    rep.add("render_pdf 题头与首图/首表防拆页与排除保护", PASS if ok_21 else FAIL, c21_detail)

    # 22) render_pdf 符号比较/引用□/空括号与辅助校验增强
    ok_22 = False
    c22_detail = ""
    try:
        import io
        import urllib.request as _ureq

        if str(SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SCRIPTS))
        import generate_figure as _gf22
        import render_pdf as _rp22
        import validate_redo_md as _vr22

        h_sym = _rp22.build_html(
            "在○里填上“>”“<”或“=”。\n\n"
            "54÷★ ○ 45÷★\n\n"
            "a×3 ○ a×4\n"
        ).split("<body>", 1)[1]
        ok_op = (
            h_sym.count('class="math-op"') == 2
            and "在○里填" in h_sym
        )

        h_box = _rp22.build_html(
            "47+□2，要使得数是七十多，□里应填（　）。\n\n"
            "完成算式：□□-□□=35。\n"
        ).split("<body>", 1)[1]
        m_expr = re.search(
            r'<span class="math-expr">((?:<span class="math-(?:box|op)"></span>|[^<])+)</span>',
            h_box,
        )
        expr_inner = m_expr.group(1) if m_expr else ""
        ok_box = (
            h_box.count('class="math-box"') == 4
            and bool(m_expr)
            and expr_inner.count('class="math-box"') == 4
            and "=35。" in expr_inner
            and "47+□2" in h_box
        )

        h_paren = _rp22.build_html(
            "结果是（　）和( )，不是（高铁）或（1）。\n"
        ).split("<body>", 1)[1]
        ok_paren = (
            h_paren.count('class="paren-blank"') == 2
            and h_paren.count('class="paren-gap"') == 2
            and "（高铁）" in h_paren
            and "（1）" in h_paren
        )

        vr_bad = _vr22.validate_redo_markdown(
            "## 一、填空\n\n### 1. 排序\n\n按下面的顺序排列。\n\n### 2. 查表\n\n如下表所示。\n\n### 3. 观察\n\n看图列式。\n",
            tmp,
        )
        vr_good = _vr22.validate_redo_markdown(
            "## 一、填空\n\n### 1. 查表\n\n如下表所示。\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
            tmp,
        )
        bad_errs = vr_bad.get("errors", [])
        ok_vr = (
            not vr_bad.get("ok")
            and len(bad_errs) >= 3
            and any("按下面的顺序" in e for e in bad_errs)
            and any("如下表" in e for e in bad_errs)
            and any("看图" in e for e in bad_errs)
            and bool(vr_good.get("ok"))
            and not vr_good.get("errors")
            and not vr_good.get("warnings")
        )

        captured_req: list[object] = []

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        orig_urlopen = _ureq.urlopen

        def _fake_urlopen(req, timeout=120):
            captured_req.append(req)
            payload = json.dumps({
                "candidates": [{
                    "content": {
                        "parts": [{"inlineData": {"data": "iVBORw0KGgo="}}]
                    }
                }]
            }).encode("utf-8")
            return _FakeResp(payload)

        _ureq.urlopen = _fake_urlopen
        try:
            img_bytes = _gf22._call_gemini("test-secret", "gemini-test", "prompt", None, None)
        finally:
            _ureq.urlopen = orig_urlopen
        req_obj = captured_req[0] if captured_req else None
        ok_gem = (
            req_obj is not None
            and "?key=" not in req_obj.full_url
            and req_obj.get_header("X-goog-api-key") == "test-secret"
            and img_bytes == b"\x89PNG\r\n\x1a\n"
        )

        ok_22 = ok_op and ok_box and ok_paren and ok_vr and ok_gem
        if not ok_22:
            c22_detail = (
                f"op={ok_op} box={ok_box} paren={ok_paren} vr={ok_vr} gem={ok_gem} "
                f"bad_e={len(bad_errs)} good_e={len(vr_good.get('errors', []))}"
            )
    except Exception as exc:
        c22_detail = str(exc)
    rep.add("render_pdf 符号比较/引用□/空括号与辅助校验增强", PASS if ok_22 else FAIL, c22_detail)

    # 23) 重做单同行题号、强校验门禁与 build_redo_md 端到端合并
    ok_23 = False
    c23_detail = ""
    try:
        if str(SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SCRIPTS))
        import build_redo_md as _br23
        import render_pdf as _rp23
        import validate_redo_md as _vr23

        # 23a) render_pdf 裸题号同行合并（含行内 <code> 仍合并；纯图段落不误并，带标题 h3 不改动）+ 选项单换行保真 + 反向跳步数轴
        import directives as _dir23

        h_in = _rp23.build_html(
            "## 一、填空题（共 6 题）\n\n"
            "### 1.\n\n小明有 5 个苹果。\n\n"
            "### 2.\n\n"
            '<p><img src="data:image/png;base64,AA=="></p>\n\n'
            "### 3. 带标题小题\n\n正文内容。\n\n"
            "### 4.\n\n计算 `35 ÷ 5 × 9` 的得数是（　）。\n\n"
            "### 5.\n\n下面哪组不能凑出 24？（　）\n① 2　2　6\n② 3　4　6　7\nA. 甲\nB. 乙\n\n"
            "### 6.\n\n选出正确答案：① 甲　② 乙\n"
        ).split("<body>", 1)[1]
        nl_rev = _dir23.expand("{{fig_numline min=0 max=56 step=8 labels=all jumps=56:-8:7}}")
        ok_inline = (
            h_in.count('class="q-inline"') == 4
            and '<span class="q-no">1.</span>' in h_in
            and '<div class="q-body"><p>小明有 5 个苹果。</p></div>' in h_in
            and '<span class="q-no">4.</span>' in h_in
            and "<h3>4.</h3>" not in h_in
            and "<h3>2.</h3>" in h_in
            and "<h3>3. 带标题小题</h3>" in h_in
            and "<br />\n① 2" in h_in
            and "<br />\n② 3" in h_in
            and "<br />\nA. 甲" in h_in
            and "<br />\nB. 乙" in h_in
            and "正确答案：① 甲" in h_in
            and "<br />\n① 甲" not in h_in
            and "<svg" in nl_rev
            and nl_rev.count("<path d='M ") == 15  # 1 轴箭头 + 7 跳格弧线 + 7 弧线箭头
        )

        # 23b) validate_redo_md 新增拦截项 + 小数不误杀 + 重复题干/孤立图 WARN
        t23_dir = tmp / "redo_v10"
        t23_crops = t23_dir / "crops"
        t23_crops.mkdir(parents=True, exist_ok=True)
        (t23_crops / "used.png").write_bytes(_make_tiny_png(6, 6))
        (t23_crops / "orphan.png").write_bytes(_make_tiny_png(6, 6))

        base_good = (
            "# 测试重做单\n\n"
            "> 姓名：＿＿＿　日期：＿＿＿\n\n"
            "## 一、填空题（共 2 题）\n\n"
            "### 1.\n\n3.5 元比 2.1 元多（　）元。\n\n"
            "![图](crops/used.png)\n\n"
            "### 2.\n\n明明买了 3 本书，每本 6 元，一共（　）元。\n"
        )
        r_ok23 = _vr23.validate_redo_markdown(base_good, base_dir=t23_dir, crops_dir=t23_crops)
        ok_base23 = (
            r_ok23["ok"]
            and any("orphan.png" in w for w in r_ok23["warnings"])
        )

        bad_new = {
            "空题干": "## 一、解决问题\n\n### 1.\n\n> 解：\n>\n> 答：＿＿＿＿\n",
            "原卷定位符": "## 一、填空题\n\n### 1.\n\n二、7\n",
            "原卷定位符2": "## 一、解决问题\n\n### 1.\n\n五、1（表格部分，9分）\n\n> 解：\n",
            "兜底占位语": "## 一、填空题\n\n### 1.\n\n请按题意直接作答。\n",
            "过短主题": "## 一、填空题\n\n### 1.\n\n小红花换奖章\n",
            "批改残留": "## 一、填空题\n\n### 1.\n\n12 个苹果分给 3 人，红叉与红箭头为讲解规律批注。\n",
            "裁切说明": "## 一、填空题\n\n### 1.\n\n……（此行仅剩字迹下半部，无法辨认）……剩 38 袋？\n",
            "口述替图": "## 一、填空题\n\n### 1.\n\n〔草莓图〕+〔草莓图〕= 10，求草莓代表几？\n",
            "扩充视觉词": "## 一、填空题\n\n### 1.\n\n按下列图形这样摆下去，第 8 个是（　）。\n",
            "首行原题号": "## 一、填空题\n\n### 1.\n\n4. 乐乐有 12 颗糖，分给 3 个小朋友。\n",
            "反引号包裹": "## 一、填空题\n\n### 1.\n\n`乐乐有 12 颗糖，分给 3 个小朋友，每人几颗？`\n",
            "表格前缺空行": (
                "## 一、填空题\n\n### 1.\n\n"
                "先把表格补充完整。\n"
                "| A | B |\n|---|---|\n| 1 | （　） |\n"
            ),
            "大题跳号": (
                "## 一、填空题\n\n### 1.\n\n1 加 1 等于（　）。\n\n"
                "## 三、解决问题\n\n### 1.\n\n小明有 5 元，买了 2 元铅笔，剩多少？\n\n> 解：\n"
            ),
            "原卷定位前缀": "## 一、计算题\n\n### 1.\n\n一、1 中的 4×4＝（　）\n",
            "原卷直接写得数前缀": "## 一、计算题\n\n### 1.\n\n一、直接写出得数 840－40＝（　）\n",
            "题型前缀": "## 一、判断题\n\n### 1.\n\n判断题。把 15 个苹果分成 3 份，每份 5 个。（　）\n",
            "尾破折号": "## 一、填空题\n\n### 1.\n\n爷爷每天吃 3 粒，72 粒可以吃（　）天。—\n",
            "行内反引号": "## 一、计算题\n\n### 1.\n\n计算 `35 ÷ 5` 的得数是（　）。\n",
            "开头省略号": "## 一、填空题\n\n### 1.\n\n（2）…… 小刚买了同种商品正好花了 18 元。\n",
            "断头承接语": "## 一、填空题\n\n### 1.\n\n又来了 5 个小朋友加入，一共有（　）人。\n",
            "未定义填序号": "## 一、填空题\n\n### 1.\n\n小刚买了同种商品花了 18 元，他可能买了（　）（填序号）。\n",
            "空规律画图": "## 一、填空题\n\n### 1.\n\n按规律接着画 6 个图形，如果再画 2 个一共有（　）个。\n",
            "超长口述数轴": "## 一、填空题\n\n### 1.\n\n〔数轴图：0、7、14、21、28、35、42、49，每大格7小格〕青蛙每次跳（　）格。\n",
            "配图见下": "## 一、填空题\n\n### 1.\n\n妈妈至少带了（　）元。（上方配图见下；价格印在每盆盆栽正下方）\n",
            "零数字定量题": "## 一、解决问题\n\n### 1.\n\n小玲从迈皋桥站出发坐地铁到玄武门站，从上车到下车一共要用多少时间？\n\n> 解：\n",
            "估一估缺图": "## 一、选择题\n\n### 1.\n\n估一估，橘子大约有（　）个。① 800 ② 380 ③ 100\n",
            "裸数轴无跳步": "## 一、看图列式\n\n### 1.\n\n{{fig_numline min=0 max=56 step=8 labels=all}}\n□○□=□（　　）\n",
            "裸数轴空jumps": '## 一、看图列式\n\n### 1.\n\n{{fig_numline min=0 max=56 step=8 labels=all jumps=""}}\n□○□=□\n',
            "看图列式无图": "## 一、看图列式\n\n### 1.\n\n下面几组数中不能得出 24 的是（　）。（填序号）\n① 2　2　6\n② 3　4　6　7\n",
            "口述总答案框": "## 一、操作与作图\n\n### 1.\n\n36＋12＝□（总答案框）；左半部分 30＋10＝□；右半部分 36＋10＝□\n\n> 画一画：\n",
        }
        bad_res23 = {
            k: _vr23.validate_redo_markdown(v, base_dir=t23_dir)["ok"]
            for k, v in bad_new.items()
        }
        r_dup = _vr23.validate_redo_markdown(
            "## 一、填空题\n\n"
            "### 1.\n\n明明买了三本故事书，每本花去八元钱，一共多少钱？\n\n"
            "### 2.\n\n明明买了三本故事书，每本花去八元钱，一共多少钱？\n",
            base_dir=t23_dir,
        )
        # 正向不误杀：估一估含算式、填序号含 ①②、完整 (1)+(2)
        pos_cases = {
            "估一估算式": "## 一、计算题\n\n### 1.\n\n估一估，298 + 403 大约是多少？\n",
            "填序号含选项": (
                "## 一、填空题\n\n### 1.\n\n"
                "① 桃树 4 行　② 桃树每行 5 棵。选择（　）和（　）（填序号）可以计算桃树棵数。\n"
            ),
            "完整双子问": (
                "## 一、解决问题\n\n### 1.\n\n"
                "王大伯栽了 4 行桃树，每行 5 棵。(1) 一共有多少棵桃树？(2) 再栽 6 棵一共有多少棵？\n\n> 解：\n"
            ),
            "数轴含正向跳步": "## 一、看图列式\n\n### 1.\n\n{{fig_numline min=0 max=56 step=8 labels=all jumps=0:8:7}}\n□○□=□\n",
            "数轴含反向跳步": "## 一、看图列式\n\n### 1.\n\n{{fig_numline min=0 max=56 step=8 labels=all jumps=56:-8:7}}\n□○□=□\n",
            "数轴标点作图题": "## 一、操作与作图\n\n### 1.\n\n在下面的数轴上标出 16 和 40 的位置。\n\n{{fig_numline min=0 max=56 step=8 labels=all}}\n\n> 画一画：\n",
        }
        ok_pos23 = all(
            (res := _vr23.validate_redo_markdown(v, base_dir=tmp))["ok"] and not res["warnings"]
            for v in pos_cases.values()
        )
        # WARN 检查：孤立 (2)、多余单问 (1)、同目录 crops/ 有图但正文 0 图
        r_orphan_sub2 = _vr23.validate_redo_markdown(
            "## 一、填空题\n\n### 1.\n\n小芳买了 3 本书，每本 6 元，(2) 一共花了（　）元。\n",
            base_dir=t23_dir,
        )
        r_extra_sub1 = _vr23.validate_redo_markdown(
            "## 一、填空题\n\n### 1.\n\n(1) 小芳买了 3 本书，每本 6 元，一共花了（　）元。\n",
            base_dir=t23_dir,
        )
        r_zero_img_crops = _vr23.validate_redo_markdown(
            "## 一、填空题\n\n### 1.\n\n12 加 8 等于（　）。\n",
            base_dir=t23_dir,
        )
        ok_warn23 = (
            r_orphan_sub2["ok"] and any("孤立子问" in w for w in r_orphan_sub2["warnings"])
            and r_extra_sub1["ok"] and any("多余的原卷子编号" in w for w in r_extra_sub1["warnings"])
            and r_zero_img_crops["ok"] and any("未引用任何图片" in w for w in r_zero_img_crops["warnings"])
        )
        ok_bad23 = (not any(bad_res23.values())) and any("重复" in w for w in r_dup["warnings"]) and ok_pos23 and ok_warn23

        # 23c) build_redo_md.py 拦截空壳题、裸数轴、无图看图列式 + 正常合并清洗/去重/分流/严格校验通过
        b_bad = _br23.build_redo_from_records(
            [{"page": "p12", "orig_no": "二、7", "qtype": "填空", "stem": "二、7"}],
            title="测试单",
            base_dir=t23_dir,
        )
        b_bad_nl = _br23.build_redo_from_records(
            [{"page": "p13", "orig_no": "四、2", "qtype": "看图列式", "stem": "{{fig_numline min=0 max=56 step=8 labels=all}}\n□○□=□"}],
            title="测试单",
            base_dir=t23_dir,
        )
        b_bad_novis = _br23.build_redo_from_records(
            [{"page": "p14", "orig_no": "四、1", "qtype": "看图列式", "stem": "下面哪组不能得出 24？（　）（填序号）\n① 2　2　6\n② 3　4　6　7"}],
            title="测试单",
            base_dir=t23_dir,
        )
        ok_b_reject = (
            (not b_bad["ok"]) and any("p12" in e for e in b_bad["errors"])
            and (not b_bad_nl["ok"]) and any("p13" in e and "fig_numline" in e for e in b_bad_nl["errors"])
            and (not b_bad_novis["ok"]) and any("p14" in e and "看图列式" in e for e in b_bad_novis["errors"])
        )

        b_dir = tmp / "build_in"
        b_dir.mkdir(parents=True, exist_ok=True)
        (b_dir / "batch1.json").write_text(json.dumps([
            {
                "page": "p01",
                "orig_no": "1",
                "qtype": "填空",
                "stem": "`4. 乐乐有 12 颗糖，平均分给 3 个小朋友，每人（　）颗。`",
            },
            {
                "page": "p01",
                "orig_no": "2",
                "qtype": "填空",
                "stem": "先把表格补充完整。\n| 姓名 | 第一次 | 总计 |\n|---|---|---|\n| 小芳 | 35 | （　） |",
            },
            {
                "page": "p02",
                "orig_no": "3",
                "qtype": "填空",
                "status": "doubt",
                "stem": "模糊题目",
                "doubt_reason": "字迹模糊",
            },
        ], ensure_ascii=False), encoding="utf-8")
        (b_dir / "batch2.jsonl").write_text(
            "\n".join([
                json.dumps({
                    "page": "p03",
                    "orig_no": "二、1",
                    "qtype": "填空",
                    "stem": "乐乐有 12 颗糖，平均分给 3 个小朋友，每人（　）颗。",
                    "image": "crops/used.png",
                }, ensure_ascii=False),
                json.dumps({
                    "page": "p04",
                    "orig_no": "五、1",
                    "qtype": "应用题",
                    "stem": "1. 小明有 20 元，买了 3 本 5 元的本子，还剩多少元？",
                }, ensure_ascii=False),
                json.dumps({
                    "page": "p05",
                    "orig_no": "二、4",
                    "qtype": "填空",
                    "context": "商店里每支铅笔 2 元，每块橡皮 3 元。",
                    "stem": "小华买了 4 支铅笔，用算式 `2 × 4` 计算，一共花了（　）元。—",
                }, ensure_ascii=False),
            ]),
            encoding="utf-8",
        )
        out_md23 = t23_dir / "merged_redo.md"
        out_chk23 = t23_dir / "parent_check.md"
        rc_b, _ = run([
            sys.executable, str(SCRIPTS / "build_redo_md.py"),
            str(b_dir), "--title", "合并测试单",
            "-o", str(out_md23),
            "--parent-checklist", str(out_chk23),
            "--strict",
        ], env=env)
        ok_b_merge = False
        if rc_b == 0 and out_md23.is_file() and out_chk23.is_file():
            merged_txt = out_md23.read_text(encoding="utf-8")
            chk_txt = out_chk23.read_text(encoding="utf-8")
            vr_m = _vr23.validate_redo_markdown(merged_txt, base_dir=t23_dir)
            h_m = _rp23.build_html(merged_txt, base_dir=t23_dir, strict_images=True)
            ok_b_merge = (
                vr_m["ok"]
                and not vr_m["warnings"]
                and "crops/used.png" in merged_txt
                and "模糊题目" not in merged_txt
                and "模糊题目" in chk_txt
                and "`4." not in merged_txt
                and "`2 × 4`" not in merged_txt
                and "元。—" not in merged_txt
                and "商店里每支铅笔 2 元，每块橡皮 3 元。\n小华买了 4 支铅笔" in merged_txt
                and "## 一、填空题（共 3 题）" in merged_txt
                and "## 二、解决问题（共 1 题）" in merged_txt
                and "> 解：" in merged_txt
                and 'class="q-inline"' in h_m
            )

        ok_23 = ok_inline and ok_base23 and ok_bad23 and ok_b_reject and ok_b_merge
        if not ok_23:
            c23_detail = (
                f"inline={ok_inline} base={ok_base23} bad={ok_bad23}({bad_res23}) "
                f"reject={ok_b_reject} merge={ok_b_merge}(rc={rc_b})"
            )
    except Exception as exc:
        c23_detail = str(exc)
    rep.add("重做单同行题号/强门禁/build_redo_md 合并校验", PASS if ok_23 else FAIL, c23_detail)

    # 24) 竖式/脱式计算留白框识别、动态高度与门禁校验
    ok_24 = False
    c24_detail = ""
    try:
        import build_redo_md as _br24  # noqa: E402
        import render_pdf as _rp24  # noqa: E402
        import validate_redo_md as _vr24  # noqa: E402

        # 24a) render_pdf 动态计算框高度
        md_h = "\n\n".join([
            "## 一、计算题（共 3 题）",
            "### 1.\n\n先估计积是几位数，再用竖式计算。\n\n64×3（　）位数　9×420（　）位数\n\n452×6（　）位数　603×8（　）位数\n\n> 竖式：\n>\n> 　",
            "### 2.\n\n脱式计算。\n\n12+3×4　　50-6×7\n\n> 脱式计算：\n>\n> 　",
            "### 3.\n\n用竖式计算并验算。\n\n325+189　　604-278\n\n> 竖式计算：\n>\n> 　",
        ])
        h_24 = _rp24.build_html(md_h, base_dir=tmp)
        calc_box_cnt = h_24.count('class="answer-box calc-box"')
        ok_heights = (
            calc_box_cnt == 3
            and h_24.count('min-height:78mm') == 2
            and h_24.count('min-height:45mm') == 1
        )

        # 24b) validate_redo_md 门禁与概念题防误杀
        r_no_box = _vr24.validate_redo_markdown(
            "## 一、计算题（共 1 题）\n\n### 1.\n\n用竖式计算。\n\n64×3　　9×420\n",
            base_dir=tmp,
        )
        r_with_box = _vr24.validate_redo_markdown(
            "## 一、计算题（共 1 题）\n\n### 1.\n\n用竖式计算。\n\n64×3　　9×420\n\n> 竖式：\n>\n> 　\n",
            base_dir=tmp,
        )
        r_vert_novis = _vr24.validate_redo_markdown(
            "## 一、填空题（共 1 题）\n\n### 1.\n\n丽丽列出了 43×3 的竖式，竖式中的“12”表示买（　）块橡皮要（　）元。\n",
            base_dir=tmp,
        )
        r_concepts = _vr24.validate_redo_markdown(
            "\n\n".join([
                "## 一、填空题（共 4 题）",
                "### 1.\n\n在□里填合适的数字，把下面的除法竖式补充完整。\n\n| 4 | 2 | 4 |\n|---|---|---|\n| | □ | |",
                "### 2.\n\n丽丽列出了下面的竖式，竖式中的“12”表示买（　）块橡皮要（　）元。\n\n{{fig_vertical top=43 op=× bottom=3 result=129 box=12}}",
                "### 3.\n\n用竖式计算 43×3 时，十位上的 4 乘 3 表示（　）。",
                "### 4.\n\n一道除法算式可以用 2×9+3=21 进行验算，这道算式为（　）。",
                "## 二、计算题（共 1 题）",
                "### 1.\n\n直接写出得数。\n\n3×4=　　8÷2=",
            ]),
            base_dir=tmp,
        )
        ok_gate24 = (not r_no_box["ok"]) and r_with_box["ok"] and (not r_vert_novis["ok"]) and r_concepts["ok"]

        # 24c) build_redo_md 自动补框 + 保留全角留白 + 折叠多余裸 > + 口算不加框
        b24 = _br24.build_redo_from_records(
            [
                {"qtype": "计算题", "stem": "用竖式计算。\n64×3　　9×420"},
                {"qtype": "计算题", "stem": "脱式计算。\n12+3×4　　50-6×7"},
                {"qtype": "计算题", "stem": "列竖式计算下面各题。\n23×4\n\n> 竖式：\n>\n>\n>\n> 　\n>\n>"},
                {"qtype": "口算", "stem": "直接写出得数。\n3×4=　　8÷2="},
            ],
            title="竖式留白测试",
            base_dir=tmp,
            strict=True,
        )
        b24_md = b24["md"]
        ok_b24 = (
            b24["ok"]
            and b24_md.count("> 竖式计算：") == 1
            and b24_md.count("> 脱式计算：") == 1
            and b24_md.count("> 竖式：") == 1
            and ">\n>\n>" not in b24_md
            and "> 竖式：\n>\n> 　" in b24_md
            and "直接写出得数。\n3×4=　　8÷2=" in b24_md
            and "直接写出得数。\n3×4=　　8÷2=\n\n>" not in b24_md
        )

        # 24d) mistake_bank export --redo 计算题差异化留白
        c_cp, _ = run([
            sys.executable, str(SCRIPTS / "profile.py"), "add",
            "--id", "calc_ws_test", "--nickname", "竖式宝", "--enrollment-year", "2024",
        ], env=env)
        c_a1, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
            "--child", "竖式宝", "--subject", "math", "--qtype", "计算题",
            "--stem", "用竖式计算：64×3　　9×420",
        ], env=env)
        c_a2, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "add",
            "--child", "竖式宝", "--subject", "math", "--qtype", "计算题",
            "--stem", "直接写出得数：3×4=　　8÷2=",
        ], env=env)
        calc_md = tmp / "calc_redo.md"
        c_ce, _ = run([
            sys.executable, str(SCRIPTS / "mistake_bank.py"), "export",
            "--child", "竖式宝", "--redo", "-o", str(calc_md), "--md-only",
        ], env=env)
        ok_mb24 = False
        if c_cp == 0 and c_a1 == 0 and c_a2 == 0 and c_ce == 0 and calc_md.is_file():
            ct = calc_md.read_text(encoding="utf-8")
            vr_c = _vr24.validate_redo_markdown(ct, base_dir=tmp)
            ok_mb24 = vr_c["ok"] and ct.count("> 竖式计算：") == 1

        ok_24 = ok_heights and ok_gate24 and ok_b24 and ok_mb24
        if not ok_24:
            c24_detail = (
                f"heights={ok_heights}(cnt={calc_box_cnt}) "
                f"gate={ok_gate24}(no={r_no_box['ok']},yes={r_with_box['ok']},con={r_concepts['ok']}:{r_concepts['errors']}) "
                f"b24={ok_b24}(ok={b24['ok']},err={b24['errors']}) mb24={ok_mb24}"
            )
    except Exception as exc:
        c24_detail = str(exc)
    rep.add("竖式/脱式计算留白框识别/动态高度/门禁校验", PASS if ok_24 else FAIL, c24_detail)

    # 25) 防复发体系：fig_vertical / fig_bubble / materialize / 断头引用 / SVG体检 / 非首子问门禁
    ok_25 = False
    c25_detail = ""
    try:
        import directives as _dir25
        import validate_redo_md as _vr25
        import build_redo_md as _br25

        # 25a) fig_vertical（单行 + 多行部分积 + box + arrow）与 fig_bubble 合法纯黑白 SVG
        sv_1 = _dir25.render_fig_svg("fig_vertical", {"top": "43", "op": "×", "bottom": "3", "result": "129", "box": "12"})
        sv_2 = _dir25.render_fig_svg(
            "fig_vertical",
            {"top": "24", "op": "×", "bottom": "13", "rows": "72,24 ,312", "box": "2:24", "arrow": "2:表示24个十"},
        )
        sb_1 = _dir25.render_fig_svg(
            "fig_bubble",
            {"speaker": "妈妈", "text": "中途在高速公路服务区休息了 1 小时。", "width": "72"},
        )
        ok_svg_gen = (
            "<svg" in sv_1 and "viewBox=" in sv_1 and "1" in sv_1 and "#eeeeee" in sv_1
            and "表示24个十" in sv_2 and "polygon" in sv_2
            and "妈妈" in sb_1 and "中途在高速公路" in sb_1 and "1 小时。" in sb_1 and "viewBox=" in sb_1
        )

        # 25b) materialize_figures 只导出 fig_*，不碰 tianzige
        mat_dir = tmp / "mat_figs"
        src_md = (
            "## 一、操作与作图（共 2 题）\n\n### 1.\n\n"
            "{{fig_numline min=0 max=24 step=2}}\n\n"
            "### 2.\n\n{{fig_vertical top=43 op=× bottom=3 result=129 box=12}}\n\n"
            "{{tianzige n=4}}\n"
        )
        mat_md, mat_files = _dir25.materialize_figures(src_md, mat_dir, rel_prefix="figures", name_prefix="t25")
        ok_mat = (
            len(mat_files) == 2
            and all(f.is_file() and f.stat().st_size > 0 for f in mat_files)
            and "![](figures/t25_01_numline.svg)" in mat_md
            and "![](figures/t25_02_vertical.svg)" in mat_md
            and "{{tianzige n=4}}" in mat_md
            and "{{fig_" not in mat_md
        )

        # 25c) 拦截断头承接语、开放写算式无留白、缺 viewBox SVG 与彩色 SVG
        r_backref = _vr25.validate_redo_markdown(
            "## 一、填空题（共 1 题）\n\n### 1.\n\n运用你的发现写出两道除数是 3 且没有余数的算式。\n",
            base_dir=tmp,
        )
        r_open_eq = _vr25.validate_redo_markdown(
            "## 一、填空题（共 1 题）\n\n### 1.\n\n写出两道除数是 3 且没有余数的除法算式。\n",
            base_dir=tmp,
        )
        bad_svg = tmp / "bad_novb.svg"
        bad_svg.write_text("<svg><rect width='10' height='10'/></svg>", encoding="utf-8")
        color_svg = tmp / "color_fig.svg"
        color_svg.write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><rect width='10' height='10' fill='#e8d9b8' stroke='#c33'/></svg>",
            encoding="utf-8",
        )
        r_bad_svg = _vr25.validate_redo_markdown(
            "## 一、填空题（共 1 题）\n\n### 1.\n\n看图填一填。（　）\n\n![](bad_novb.svg)\n",
            base_dir=tmp,
        )
        r_color_svg = _vr25.validate_redo_markdown(
            "## 一、填空题（共 1 题）\n\n### 1.\n\n看图填一填。（　）\n\n![](color_fig.svg)\n",
            base_dir=tmp,
        )
        ok_vr25 = (
            (not r_backref["ok"])
            and r_open_eq["ok"] and any("开放写算式" in w for w in r_open_eq["warnings"])
            and (not r_bad_svg["ok"]) and any("viewBox" in e for e in r_bad_svg["errors"])
            and r_color_svg["ok"] and any("彩色" in w for w in r_color_svg["warnings"])
        )

        # 25d) build_redo_md 非首子问缺 context 预警（strict 拦截）+ --materialize-figs 导出
        b25_dir = tmp / "b25"
        b25_dir.mkdir(exist_ok=True)
        b25_fail = _br25.build_redo_from_records(
            [{"page": "p03", "orig_no": "4(2)", "qtype": "填空", "stem": "写出两道除数是 3 的除法算式：（　）、（　）。"}],
            title="非首子问测试",
            base_dir=b25_dir,
            strict=True,
        )
        b25_ok = _br25.build_redo_from_records(
            [
                {
                    "page": "p03", "orig_no": "4(2)", "qtype": "填空", "standalone": True,
                    "stem": "丽丽列出了下面的竖式，竖式中的“12”表示买（　）块橡皮要（　）元。\n\n{{fig_vertical top=43 op=× bottom=3 result=129 box=12}}",
                },
            ],
            title="物化导出测试",
            base_dir=b25_dir,
            strict=True,
            materialize_figs=True,
        )
        ok_br25 = (
            (not b25_fail["ok"]) and any("非首子问" in w for w in b25_fail["warnings"])
            and b25_ok["ok"] and "{{fig_" not in b25_ok["md"] and "![](figures/fig_01_vertical.svg)" in b25_ok["md"]
            and (b25_dir / "figures" / "fig_01_vertical.svg").is_file()
        )

        ok_25 = ok_svg_gen and ok_mat and ok_vr25 and ok_br25
        if not ok_25:
            c25_detail = (
                f"svg_gen={ok_svg_gen} mat={ok_mat}(n={len(mat_files)}) "
                f"vr25={ok_vr25}(br={r_backref['ok']},oe={r_open_eq['warnings']},bs={r_bad_svg['ok']},cs={r_color_svg['warnings']}) "
                f"br25={ok_br25}(f_ok={b25_fail['ok']},fw={b25_fail['warnings']},ok={b25_ok['ok']},ow={b25_ok['warnings']},oe={b25_ok['errors']})"
            )
    except Exception as exc:
        c25_detail = str(exc)
    rep.add("防复发体系：fig_vertical/fig_bubble/SVG物化/断头引用/SVG体检/子问门禁", PASS if ok_25 else FAIL, c25_detail)

    # 26) 配图打印尺寸与排版角色（aside/bubble/w=mm/宽矮条默认限幅/crop宽度估算）
    ok_26 = False
    c26_detail = ""
    try:
        import render_pdf as _rp26
        import validate_redo_md as _vr26

        d26 = tmp / "img_layout_26"
        d26.mkdir(exist_ok=True)
        strip_png = d26 / "strip.png"
        sq_png = d26 / "sq.png"
        strip_png.write_bytes(_make_tiny_png(800, 200))
        sq_png.write_bytes(_make_tiny_png(1000, 1000))

        h_aside = _rp26.build_html(
            '## 一、解决问题（共 2 题）\n\n### 1.\n\n普通无图题\n\n> 解：\n\n### 5.\n\n题干内容\n\n![](strip.png "aside")\n',
            base_dir=d26,
            strict_images=True,
        )
        h_bubble = _rp26.build_html('![](strip.png "bubble")\n', base_dir=d26, strict_images=True)
        h_custom = _rp26.build_html('![](strip.png "w=64mm noborder right")\n', base_dir=d26, strict_images=True)
        h_caption = _rp26.build_html('![](sq.png "图1 示意图")\n', base_dir=d26, strict_images=True)
        h_strip = _rp26.build_html('![](strip.png)\n', base_dir=d26, strict_images=True)

        b_aside = h_aside.split("<body>", 1)[1]
        b_bubble = h_bubble.split("<body>", 1)[1]
        b_custom = h_custom.split("<body>", 1)[1]
        b_caption = h_caption.split("<body>", 1)[1]
        b_strip = h_strip.split("<body>", 1)[1]

        ok_html26 = (
            b_aside.count('<div class="q-aside">') == 1
            and b_aside.find("普通无图题") < b_aside.find('<div class="q-aside">') < b_aside.find("题干内容")
            and '<div class="q-aside-main">' in b_aside
            and '<div class="q-aside-media">' in b_aside
            and 'class="img-aside" />' in b_aside
            and 'title="aside"' not in b_aside
            and "img-strip" not in b_aside
            and 'class="img-bubble" />' in b_bubble
            and 'title="bubble"' not in b_bubble
            and "max-width:64mm" in b_custom
            and 'class="img-noborder img-right"' in b_custom
            and 'title="w=64mm' not in b_custom
            and "img-strip" not in b_custom
            and 'title="图1 示意图"' in b_caption
            and 'class="img-strip" />' in b_strip
        )

        cropped_26 = d26 / "cropped_bubble.png"
        c_cr, o_cr = run([
            sys.executable, str(SCRIPTS / "crop_image.py"),
            str(sq_png), "--box", "0.63,0.40,0.998,0.52", "-o", str(cropped_26),
        ], env=env)
        cr_json = json.loads(o_cr) if c_cr == 0 else {}
        ok_crop26 = (
            c_cr == 0
            and 60 <= int(cr_json.get("print_width_mm", -1)) <= 68
            and cr_json.get("suggested_md_hint") == "aside"
        )

        r_vr26 = _vr26.validate_redo_markdown(
            '## 一、解决问题（共 2 题）\n\n### 1.\n\n如图。\n\n![](strip.png "aside")\n\n> 解：\n\n> 答：＿＿＿＿＿＿＿＿\n\n'
            '### 2.\n\n如图。\n\n![](sq.png "w=65mm noborder")\n\n> 解：\n\n> 答：＿＿＿＿＿＿＿＿\n',
            base_dir=d26,
        )
        ok_vr26 = r_vr26["ok"] and not r_vr26["errors"] and not r_vr26["warnings"]

        ok_26 = ok_html26 and ok_crop26 and ok_vr26
        if not ok_26:
            c26_detail = (
                f"html={ok_html26} crop={ok_crop26}(rc={c_cr},json={cr_json}) "
                f"vr={ok_vr26}(err={r_vr26['errors']},warn={r_vr26['warnings']})"
            )
    except Exception as exc:
        c26_detail = str(exc)
    rep.add("配图打印尺寸与排版角色（aside/bubble/w=mm/宽矮条限幅/crop估算）", PASS if ok_26 else FAIL, c26_detail)

    # 27) 判断与填空换行、单换行保留与括号填写提示校验
    ok_27 = False
    c27_detail = ""
    try:
        import render_pdf as _rp27
        import validate_exam as _ve27

        def _mk_profit_exam(c1_stem: str, c2_stem: str, inst: str = "先记住一句话：卖得比花掉的多是赚，少是亏。") -> dict:
            return {
                "schema": 1,
                "exam_id": "t27-profit-loss",
                "created_at": "2027-01-02",
                "child": {"id": "test", "nickname": "测试", "grade": 3, "term": "上"},
                "subject": "math",
                "kind": "mistake",
                "title": "判断与填空专项",
                "scope": {"grade": 3, "term": "up", "units": [1, 6], "textbook_edition": "苏教版"},
                "difficulty_level": "basic",
                "total_points": 10,
                "suggested_minutes": 10,
                "sections": [{
                    "id": "concept",
                    "name": "判断与填空",
                    "instructions": inst,
                    "points": 10,
                    "items": [
                        {
                            "id": "c1", "type": "判断", "points": 5, "unit": 1,
                            "ability": "理解", "tier": "基础",
                            "knowledge_points": ["M3U-6-06"],
                            "stem": c1_stem,
                            "answer": "×", "scoring_rules": "判断对得 5 分。",
                            "hint": "比较总赚与单个赚。",
                        },
                        {
                            "id": "c2", "type": "填空", "points": 5, "unit": 1,
                            "ability": "理解", "tier": "基础",
                            "knowledge_points": ["M3U-1-05", "M3U-6-06"],
                            "stem": c2_stem,
                            "answer": "赚；27；23。", "scoring_rules": "每空分值见细则。",
                            "hint": "207 大于 180。",
                        },
                    ],
                }],
            }

        bad_e1, bad_w1 = _ve27.validate_exam(_mk_profit_exam(
            "文具店买进 6 个文具盒，花了 90 元，一共得到 96 元。\n\n下面的说法对吗？（对的画“√”，错的画“×”）每个文具盒赚了 6 元。（　　）",
            "商店买进 9 个水杯，花了 180 元，全部卖出后得到 207 元。\n商店卖出这批水杯一共（　　）了（　　）元，每个水杯卖（　　）元。",
        ))
        no_hint_e, no_hint_w = _ve27.validate_exam(_mk_profit_exam(
            "每个文具盒赚了 6 元。（　　）",
            "商店买进 9 个水杯，花了 180 元，全部卖出后得到 207 元。\n商店卖出这批水杯一共（　　）（填“赚”或“亏”）了（　　）元，每个水杯卖（　　）元。",
        ))
        detached_idx_e, detached_idx_w = _ve27.validate_exam(_mk_profit_exam(
            "每个文具盒赚了 6 元。（对的画“√”，错的画“×”）\n每个文具盒赚了 6 元。（　　）",
            "商店买进 9 个水杯，花了 180 元，全部卖出后得到 207 元。\n商店卖出这批水杯一共（　　）了（　　）元（第 1 空填“赚”或“亏”），每个水杯卖（　　）元。",
        ))
        detached_tail_e, detached_tail_w = _ve27.validate_exam(_mk_profit_exam(
            "每个文具盒赚了 6 元。（对的画“√”，错的画“×”）\n每个文具盒赚了 6 元。（　　）",
            "商店买进 9 个水杯，花了 180 元，全部卖出后得到 207 元。\n商店卖出这批水杯一共（　　）了（　　）元（填“赚”或“亏”），每个水杯卖（　　）元。",
        ))
        good_exam = _mk_profit_exam(
            "文具店买进 6 个文具盒，花了 90 元，全部卖出后一共得到 96 元。\n下面的说法对吗？（对的画“√”，错的画“×”）\n每个文具盒赚了 6 元。（　　）",
            "商店买进 9 个水杯，花了 180 元，全部卖出后得到 207 元。\n商店卖出这批水杯一共（　　）（填“赚”或“亏”）了（　　）元，每个水杯卖（　　）元。",
        )
        good_e, good_w = _ve27.validate_exam(good_exam)

        s_md27 = render_exam_mod.build_student_md(good_exam)
        s_html27 = _rp27.build_html(s_md27)
        mixed_exam = _mk_profit_exam(
            "看表判断：（对的画“√”，错的画“×”）\n| 项 | 值 |\n|---|---|\n| 甲 | 1 |\n每个赚 6 元。（　　）",
            "第一段说明。\n\n第二段提问：（　　）元。\n{{blank n=4}}",
        )
        mixed_md27 = render_exam_mod.build_student_md(mixed_exam)

        ok_27 = (
            any("concept/c1" in e and "同一行" in e for e in bad_e1)
            and any("concept/c2" in w and "'赚'" in w for w in bad_w1)
            and not no_hint_e
            and any("concept/c1" in w and "填写符号" in w for w in no_hint_w)
            and not detached_idx_e
            and any("concept/c2" in w and "紧跟在对应括号后" in w for w in detached_idx_w)
            and not detached_tail_e
            and any("concept/c2" in w and "紧跟在对应括号后" in w for w in detached_tail_w)
            and not good_e
            and not good_w
            and "下面的说法对吗？（对的画“√”，错的画“×”）<br />" in s_html27
            and "全部卖出后得到 207 元。<br />" in s_html27
            and "第一段说明。  \n" not in mixed_md27
            and "看表判断：（对的画“√”，错的画“×”）  \n" not in mixed_md27
            and "第二段提问：（　　）元。  \n" not in mixed_md27
        )
        if not ok_27:
            c27_detail = (
                f"bad_e={bad_e1} bad_w={bad_w1} no_hint_w={no_hint_w} "
                f"detached_idx_w={detached_idx_w} detached_tail_w={detached_tail_w} "
                f"good_e={good_e} good_w={good_w}"
            )
    except Exception as exc:
        c27_detail = str(exc)
    rep.add("判断与填空换行、单换行保留与括号填写提示校验", PASS if ok_27 else FAIL, c27_detail)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-pdf", action="store_true", help="跳过 PDF 渲染")
    ap.add_argument("-k", dest="keyword", help="只跑文件名含该关键字的样例")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    with_pdf = not args.no_pdf
    rep = Report(args.verbose)
    print(f"skill 目录：{SKILL_DIR}")
    print(f"PDF 渲染：{'开启' if with_pdf else '跳过'}")

    try:
        with tempfile.TemporaryDirectory(prefix="pem-golden-") as td:
            tmp = Path(td)
            clean_pycache()  # 清理上次运行残留
            check_data_layer(rep)
            check_planners(rep)
            check_golden(rep, tmp, with_pdf, args.keyword)
            if not args.keyword:
                check_generators(rep, tmp, with_pdf)
                check_regressions(rep, tmp, with_pdf)
    finally:
        clean_pycache()  # 无论成功或异常都清理，避免 .pyc 占用资源配额

    total = len(rep.rows)
    failed = rep.failed
    print(f"\n{'='*60}")
    if failed:
        print(f"FAILED: {len(failed)}/{total} 项未通过")
        for name, _, detail in failed:
            print(f"  ✗ {name}" + (f" — {detail}" if detail else ""))
        return 1
    print(f"ALL PASS: {total} 项全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
