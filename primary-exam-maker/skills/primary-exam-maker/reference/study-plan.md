# 3K. 学习计划：复习、预习与假期双轨计划（`scripts/study_plan.py`）

用于制定多日复习排期、本学期单元预习、**跨学期新知识预习**（如二上预习二下、二下预习三上）以及**假期双轨计划**（`--mode holiday`，先巩固本学期再预习下学期），支持每日出题规格导出（`export-specs`）、孩子/家长分册打包（`bundle`）、轻量材料批量物化（`materialize`）、与 `practice_log.py` 双向联动打卡、顺延及打印《学习计划》《复习导学卡》《预习导学单》PDF。所有计划按孩子隔离保存在 `~/.primary-exam/children/<id>/plans/<plan_id>/`。

```bash
# 1. 复习计划（自动读取薄弱单元与未掌握/到期错题，跨学科均衡排期，--with-guide 同步出《复习导学卡》）
python3 "$SKILL_DIR/scripts/study_plan.py" create --child 老二 --mode review --subjects math,chinese --days 14 [--to-current] --with-guide

# 2. 导出每日出题规格 -> 模型编写 review_sheet/mock JSON -> 严格分册打包孩子版/家长版 PDF
python3 "$SKILL_DIR/scripts/study_plan.py" export-specs --child 老二 [--plan <id>] [--days 1-5]
python3 "$SKILL_DIR/scripts/study_plan.py" bundle --child 老二 [--plan <id>] [--no-include-guide] [--md-only]

# 3. 跨学期预习计划（例如当前二上，自动推导下一学期二下，并生成《预习导学单》）
python3 "$SKILL_DIR/scripts/study_plan.py" create --child 老二 --mode preview --next-term --days 14 --with-guide

# 4. 假期双轨计划（同计划内切分巩固复习阶段 + 新知预习阶段，--with-guide 仅渲染预习日）
python3 "$SKILL_DIR/scripts/study_plan.py" create --child 老二 --mode holiday --review-days 7 --preview-days 7 \
  [--preview-grade 3 --preview-term up --preview-subjects math,chinese,english] --with-guide

# 5. 轻量每日材料物化（数学单元默认 --strict-unit；非口算单元转入 manual_tasks 走 export-specs）
python3 "$SKILL_DIR/scripts/study_plan.py" materialize --child 老二 [--days 1-3] [--md-only]

# 6. 查看、双向打卡、顺延与单独打印导学卡/导学单（家长计划默认隐藏配套 CLI，需展示时加 --dev-hints）
python3 "$SKILL_DIR/scripts/study_plan.py" list --child 老二 [--mode holiday]
python3 "$SKILL_DIR/scripts/study_plan.py" show --child 老二 [--today | --day 1]
python3 "$SKILL_DIR/scripts/study_plan.py" checkin --child 老二 --day 1 --status done [--subject math --score 9 --total 10 --exam-id m1] --rerender
python3 "$SKILL_DIR/scripts/study_plan.py" defer --child 老二 --shift 2 --rerender
python3 "$SKILL_DIR/scripts/study_plan.py" render --child 老二 --guide [--days 1-5]
```

关键规则与边界：
- **复习每日出题标准（`export-specs` + `kind="review_sheet"`）**：`review_sheet` 不强制 100 分，但强制包含以下核心题型——数学每日单必须含 1–2 道紧扣本单元的解决问题（应用题，`layout: lines`），非口算/几何/数感单元禁止混入旧单元口算；语文每日单必须含 `{{pinyin_tianzige}}` 看拼音写词语 + `section.passage`（80–160 字短文微阅读 + 2–3 小题）；清错日按 `target_mistakes` 为每道错题配 1 道同构变式 + 1 道迁移变式（标注 `source_mistake`）；收官日配 5 分钟轻热身单与《考前急救锦囊》。
- **预习每日出题标准（`export-specs` + `kind="preview_sheet"`）**：`export-specs` 对预习任务自动保留单课/单块精确粒度（语文 `vocab_scope.scope_level="lesson"`、数学单块知识点与 `prereqs`、英语单段词表），`target_mistakes` 为空，同日多课自动追加 `_2`/`_3` 后缀防重名。`preview_sheet` 全部以 `tier="基础"` 为主：数学为「旧知唤醒热身 + 看书例题仿练 + 1 道生活入门小问」，非计算单元禁塞未学口算；语文为「生字注音与多音字初认 + 新词理解与句式仿说 + 初读课文小问答」，严禁对未学新课出空白默写；英语为「字母/语音与核心词初认 + 20–40 词情景微对话」，不考盲拼。
- **孩子版/家长版严格分离与三模式自适应打包（`bundle` + `--compact`）**：`bundle` 先强制跑 `validate_exam.py` + `verify_exam.py`（任一失败拒绝打包），随后按模式输出严格分离的孩子版与家长版 PDF——`review` 输出《复习练习册》/《复习答案与指导册》（嵌《复习导学卡》）；`preview` 输出《预习导学与热身册》/《预习指导与参考答案》（嵌《预习导学单》与预习定位总览）；`holiday` 输出《假期双轨学习册》/《假期双轨指导与答案册》（前半段嵌《复习导学卡》、后半段嵌《预习导学单》）。非整卷（`kind` 不在 `unit/midterm/final`）自动使用 `--compact` 紧凑答案，避免单页大表膨胀。
- **跨学期/假期双轨不改档案**：使用 `--next-term`、`--mode holiday` 或显式 `--grade/--term` 预习新学期时，只把阶段/目标册次写入 `plan.json` 的 `target`/`stages`，**绝不覆盖**孩子档案中当前学期的 `current_unit`。
- **材料物化（`materialize`）严格单元与预习边界**：数学复习任务调用 `generate_daily_practice.py --strict-unit`，遇到概念/几何单元不再静默降级为无关口算；预习阶段同时禁止对非计算数学单元回退为整册混杂口算，也禁止对未学语文/英语新课直接生成空白听写单，均明确转入 `manual_tasks` 交由 `export-specs` 链路生成 `preview_sheet`。
- **双向联动防环**：`practice_log.py record --plan <id> --plan-day N` 懒导入 `study_plan.record_plan_activity` 回写活动记录并自动标记 `done`；`study_plan.py checkin --subject --score --total` 反向调用 `practice_log.append_simple_record` 记分。
- **教材覆盖与英语边界**：当前支持二上、二下、三上、三下；译林版英语从三年级上册起步，指定二年级英语会提示错误原因并引导使用 `--grade 3 --term up` 或二下孩子使用 `--next-term`。
- **复习导学卡与预习导学单内容**：`review` 模式《复习导学卡》展示每单元页码、`page_span`、知识点、语文会写字/高频词、本单元未掌握错题及最后一天的《考前急救锦囊》；`preview`/`holiday` 模式《预习导学单》展示课文初读提示、识字注音指引、田字格描红、数学前置旧知与易混留意点、英语核心词汇网格。
- **排期分阶段**：复习模式阶段一按学科队列交错+最少同科均衡配对，自动切分为「基础梳理 → 错题清零与专项突破 → 模拟自测（标记建议预留 50 分钟）→ 考前回归与《考前急救锦囊》」。
