# 练习记录、错题库与进度报告（参考手册）

### 练习记录（`scripts/practice_log.py`）

记录每次练习成绩，存入 `~/.primary-exam/children/<id>/practice_log.json`，用于薄弱单元分析、间隔复习推荐与进度可视化。

```bash
# 详细记录（推荐，关联子目录中的 exam.json；支持三种判分口径，加 --sync-mistakes 同步入错题库）
python3 "$SKILL_DIR/scripts/practice_log.py" record --child 老大 --exam-json exam.json --wrong-nos "2,5" --sync-mistakes
python3 "$SKILL_DIR/scripts/practice_log.py" record --child 老大 --exam-json exam.json --results "1,0,1,1,0" --sync-mistakes
python3 "$SKILL_DIR/scripts/practice_log.py" record --child 老大 --exam-json exam.json --scores "4,0,5,6,2.5" --sync-mistakes

# 简单记录（只记总分，支持小数；可选联动学习计划自动打卡）
python3 "$SKILL_DIR/scripts/practice_log.py" record --child 老大 --subject math --total 100 --score 92.5 [--plan <plan_id> --plan-day 1]

# 查看统计 / 薄弱单元 / 历史记录（均支持 --subject 筛选，且分学科统计单元不跨科混淆）
python3 "$SKILL_DIR/scripts/practice_log.py" stats --child 老大 [--subject math]
python3 "$SKILL_DIR/scripts/practice_log.py" weak-points --child 老大 [--subject math] --threshold 70
python3 "$SKILL_DIR/scripts/practice_log.py" history --child 老大 [--subject math] --last 7
```

- **三种详细判分口径（互斥，均按每题 `points` 之和作为满分）**：
  - `--wrong-nos "2,5"`：只报做错题号（全对传 `none`），未列题号记满分、错题记 0 分。
  - `--results "1,0,1,1"`：逐题对/错（支持 `1/0`、`对/错`、`T/F`、`Y/N`），对记满分、错记 0 分。
  - `--scores "4,0,5,6,2.5"`：逐题实得分（支持小数，适合含半对步骤分的整卷）。
- `--sync-mistakes`：一次完成「记成绩 + 将所有未满分题同步入错题库」。
- `current_streak` 要求最近一次打卡在今天或昨天，断签超过 1 天自动归 0；同时统计 `longest_streak`。

### 错题库与间隔复习（`scripts/mistake_bank.py`）

按孩子隔离持久化错题，统一保存在 `~/.primary-exam/children/<id>/mistakes.json`（无论在哪个工作目录运行均写入同一位置，支持 `PRIMARY_EXAM_HOME` 覆盖）：

```bash
# 添加单道错题（--wrong-answer / --correct-answer 可留空；支持 --image 关联裁剪配图）
python3 "$SKILL_DIR/scripts/mistake_bank.py" add --child 老大 --subject math --grade 2 --term up --unit 3 \
  --stem "23 + 49 = ?" --wrong-answer "62" --correct-answer "72" --error-type "进位错" --kp math_g2_up_01 [--image q1.png]

# 从试卷 JSON 批量入库（支持 --wrong-nos / --results / --scores，与 practice_log.py 口径一致）
python3 "$SKILL_DIR/scripts/mistake_bank.py" add-from-exam --child 老大 --exam-json exam.json --wrong-nos "2,5"

# 查看今日到期复习 / 全部未掌握错题 / 错题统计
python3 "$SKILL_DIR/scripts/mistake_bank.py" due --child 老大 [--subject math] [--limit 10]
python3 "$SKILL_DIR/scripts/mistake_bank.py" list --child 老大 [--due] [--all]
python3 "$SKILL_DIR/scripts/mistake_bank.py" stats --child 老大

# 记录复习结果（通过则按 3/7/14/30 天推进；第 4 次通过后标记 mastered=true）
python3 "$SKILL_DIR/scripts/mistake_bank.py" review --child 老大 --ids m_001,m_002 --passed

# 导出可打印错题本 / 纯题重做卷 PDF（--redo 去答案/错因/状态；支持 --type/--exclude-type/--no-default-exclude）
python3 "$SKILL_DIR/scripts/mistake_bank.py" export --child 老大
python3 "$SKILL_DIR/scripts/mistake_bank.py" export --child 老大 --redo [--ids m_001,m_003] [--due] [--exclude-type 算一算,口算] [--workspace-mm 24]
# 在孩子档案中设置/清空默认排除题型：profile.py update 老大 --exclude-types "算一算,口算"（传 none 清空）
```

### 进度报告（`scripts/generate_progress_report.py`）

从练习记录直接生成含 `fig_bars` 条形图的 PDF 报告（默认输出 `~/.primary-exam/children/<id>/reports/<日期>_学习进度报告.pdf`）。

```bash
python3 "$SKILL_DIR/scripts/generate_progress_report.py" --child 老大
python3 "$SKILL_DIR/scripts/generate_progress_report.py" --child 老大 --last 14 --subject math
python3 "$SKILL_DIR/scripts/generate_progress_report.py" --child 老大 -o /path/to/report.pdf [--keep-md] [--md-only]
```

报告包含：
- **概况**：累计练习次数与总分、平均得分率、当前连续打卡与历史最长打卡、练习天数、练习科目。
- **最近练习得分率**：条形图展示最近 10 次练习的得分率趋势。
- **各单元掌握情况**：条形图展示各单元平均得分率（多学科时自动标注 `数U1`、`语U1` 前缀区分）。
- **各学科表现**：条形图对比各学科平均得分率（多科目时显示）。
- **详细记录表**：最近 20 次练习的日期/科目/类型/得分/得分率。
- 报告末尾附鼓励语，按当前连续打卡天数分级。
