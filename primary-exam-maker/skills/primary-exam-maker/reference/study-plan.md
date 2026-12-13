# 3K. 学习计划：复习、预习与假期双轨计划（`scripts/study_plan.py`）

用于制定多日复习排期、本学期单元预习、**跨学期新知识预习**（如二上预习二下、二下预习三上）以及**假期双轨计划**（`--mode holiday`，先巩固本学期再预习下学期），支持每日材料批量物化（`materialize`）、与 `practice_log.py` 双向联动打卡、顺延及打印《学习计划》与《预习导学单》PDF。所有计划按孩子隔离保存在 `~/.primary-exam/children/<id>/plans/<plan_id>/`。

```bash
# 1. 复习计划（自动读取薄弱单元与未掌握/到期错题，按阶段排期）
python3 "$SKILL_DIR/scripts/study_plan.py" create --child 老二 --mode review --subjects math,chinese --days 7 [--to-current]

# 2. 跨学期预习计划（例如当前二上，自动推导下一学期二下，并生成《预习导学单》）
python3 "$SKILL_DIR/scripts/study_plan.py" create --child 老二 --mode preview --next-term --days 14 --with-guide

# 3. 假期双轨计划（同计划内切分巩固复习阶段 + 新知预习阶段，--with-guide 仅渲染预习日）
python3 "$SKILL_DIR/scripts/study_plan.py" create --child 老二 --mode holiday --review-days 7 --preview-days 7 \
  [--preview-grade 3 --preview-term up --preview-subjects math,chinese,english] --with-guide

# 4. 批量物化每日练习材料（生成口算/听写/每日练习 JSON 与 PDF 到 plans/<plan_id>/materials/day_<NN>/）
python3 "$SKILL_DIR/scripts/study_plan.py" materialize --child 老二 [--days 1-3] [--md-only]

# 5. 查看、双向打卡、顺延与单独打印导学单
python3 "$SKILL_DIR/scripts/study_plan.py" list --child 老二 [--mode holiday]
python3 "$SKILL_DIR/scripts/study_plan.py" show --child 老二 [--today | --day 1]
python3 "$SKILL_DIR/scripts/study_plan.py" checkin --child 老二 --day 1 --status done [--subject math --score 9 --total 10 --exam-id m1] --rerender
python3 "$SKILL_DIR/scripts/study_plan.py" defer --child 老二 --shift 2 --rerender
python3 "$SKILL_DIR/scripts/study_plan.py" render --child 老二 --guide [--days 1-5]
```

关键规则与边界：
- **跨学期/假期双轨不改档案**：使用 `--next-term`、`--mode holiday` 或显式 `--grade/--term` 预习新学期时，只把阶段/目标册次写入 `plan.json` 的 `target`/`stages`，**绝不覆盖**孩子档案中当前学期的 `current_unit`。
- **材料物化（`materialize`）与 `manual_tasks`**：可自动出题的每日任务会自动生成并排版到 `materials/day_<NN>/`（几何等无计算单元自动降级为本册口算热身），并在 `plan.json` 中回写 `materials` 路径；错题清零/模考/课文朗读等无纯模板任务汇总至 `manual_tasks`。
- **双向联动防环**：`practice_log.py record --plan <id> --plan-day N` 懒导入 `study_plan.record_plan_activity` 回写活动记录并自动标记 `done`；`study_plan.py checkin --subject --score --total` 反向调用 `practice_log.append_simple_record` 记分。
- **教材覆盖与英语边界**：当前支持二上、二下、三上、三下；译林版英语从三年级上册起步，指定二年级英语会提示错误原因并引导使用 `--grade 3 --term up` 或二下孩子使用 `--next-term`。
- **预习导学单内容**：语文含教材页码、朗读打卡、识字表（标注多音字）、写字表 `{{tianzige}}` 描红临写格与词语表；数学含跨册可解析的 `prereq` 前置旧知唤醒、看书重点与 `{{workspace}}` 试算疑问区；英语含 `Big Question`、`Letters/Sounds in focus`、核心词汇清单与 `{{fourline}}` 四线三格。
- **排期分阶段**：复习模式按总学习日自动切分为「基础梳理 → 错题清零与专项突破 → 模拟自测 → 考前回归」；预习模式按教材课次/知识点顺序列序排期，长周期自动插入「阶段小复盘」与「预习成果小展示」；假期模式包含 `stages` 元数据且 `render_preview_guide_markdown` 仅筛选 `stage == "preview"` 日期。
