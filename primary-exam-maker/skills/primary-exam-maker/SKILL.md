---
name: primary-exam-maker
description: Generate printable primary school practice sheets, unit/midterm/final exams, oral math cards, dictations, photo mistake extraction into answer-free redo sheets, review/preview study plans (including cross-term ahead-of-schedule preview guides), and separated parent answer keys with grading tables in Chinese, Math, and English (Grades 2-3). Use when the user asks to create exams, oral math sheets, dictations, extract wrong questions from photos, mistake-targeted practice, knowledge-point drills, review/preview study plans, or manage child study profiles.
metadata:
  surface-gui: supported
  surface-cli: supported
  trigger-hints: 出试卷, 出题, 单元测验, 期中卷, 期末卷, 口算卡, 听写单, 错题专项, 错题摘录, 拍照摘错题, 错题重做卷, 纯错题文档, 知识点专项, 打印练习卷, 孩子档案, 复习计划, 预习计划, 学习计划, 寒暑假计划, 下册预习, 新知识预习, 预习导学单, primary exam, printable worksheet, dictation sheet, extract mistakes, study plan, review plan, preview plan
  preferred-tools: bash, readLocalFile, writeLocalFile, glob, grep, read_document, visionInspect
---

# Primary Exam Maker

为家庭日常出可打印的小学练习卷与测试卷（语文统编版、数学苏教版、英语译林版，优先覆盖二、三年级），孩子试卷与家长答案/阅卷表严格分离。

## 路径约定（先读这一条）

本 skill 的所有脚本与数据都在**本 SKILL.md 所在目录**下。执行任何命令前，先把该目录解析成绝对路径，后续命令一律用它，不要用相对路径（工作目录不一定是 skill 目录）：

```bash
SKILL_DIR="$(cd "$(dirname "<本 SKILL.md 的绝对路径>")" && pwd)"
```

- 优先直接使用运行时提供的 `SKILL.md` 绝对路径或 skill 目录（Pi、Antigravity、Perch、Codex、OpenCode、`~/.agents/skills/` 等 harness 均会直接给出）。
- 仅当运行时未直接提供绝对路径时（如部分 Claude Code 场景），再从插件安装目录（如 `~/.claude/plugins/cache/<marketplace>/primary-exam-maker/<version>/skills/primary-exam-maker`）用 `ls` 确认版本目录后拼出绝对路径。
- 下文所有 `$SKILL_DIR/scripts/...` 都指这个绝对路径。

## 工作流程

### 1. 识别孩子与检查数据时效
- 运行 `python3 "$SKILL_DIR/scripts/profile.py" get <称呼>` 解析孩子档案与当前推算年级/学期。
- 若 `~/.primary-exam/profiles.json` 尚无该孩子档案，先向家长确认**昵称**和**小学入学年份**，再用 `profile.py add` 建档（不猜年份）。
- 运行 `python3 "$SKILL_DIR/scripts/profile.py" check-freshness`；若有教材数据校对超过 180 天，先提醒家长。

### 2. 确认出卷参数与组卷规划（缺项主动追问）
确认：**孩子 / 学科 / 卷种**（单元测验、期中、期末、口算卡、听写单、题型专项、知识点专项、错题专项）**/ 范围（单元） / 难度等级**（`basic` 基础卷、`standard` 标准卷默认、`advanced` 提高卷）。
- **整卷（单元/期中/期末）**：运行 `python3 "$SKILL_DIR/scripts/plan_exam.py" --subject <math|chinese|english> --grade <2|3> --term <up|down> --kind <unit|midterm|final> [--units 1,2] [--difficulty basic|standard|advanced]`，按输出的大题结构、分值、可用知识点与字词范围出题；不要凭记忆编模板。
- **专项练习（题型 / 知识点 / 错题）必须先向家长确认题数**，不要替家长决定。
- **知识点专项**：先运行 `python3 "$SKILL_DIR/scripts/plan_kp_drill.py" --subject ... --grade ... --term ... --kp <知识点ID> --count <题数>`，按输出的“理解→基础练→变式→综合”梯度与错因出题。
- **拍照错题原题摘录（纯题重做文档，无需答案、不出变式）**：家长只要把照片里的错题原样摘出放到新文档、不要照片里的答案/批改也不需要变式题时走此分支。**严格分离「孩子重做单」与「家长整理汇报」**：
  1. 读图识别错题（依据红叉/圈画/订正痕迹或指定题号），**彻底剥离**手写答案、红笔批改、分数及姓名/班级/学校。**独立可作答与反绕过**：孩子拿重做单看不到原卷，每题必须独立读懂并算出唯一答案；仅错大题某子问（如 `(2)`/`(3)`）时，**必须主动回溯原照片**补全公共题干、价目/路线表或 `(1)` 前提（JSON 填 `context` 字段自动前置），补全后仅剩 1 问则去掉多余 `(1)/(2)` 前缀；共享同一情境/图表的多个错问必须**合并为同一题下的 `(1)(2)(3)`**，严禁拆散。**严禁静默删改「右边的/下图/运用你的发现」等指代词或残缺子问来规避门禁**；**模糊、裁切或补不全上下文/配图的存疑题目一律不放入孩子重做单**（标 `"status": "doubt"`），统一在对话汇报中列出（较多时另建独立的 `<名称>_家长核对清单.md`），经家长确认后再补入。支持按大题/题型过滤（若档案配置了 `mistake_exclude_types` 则自动遵循），跳过的题数与位置**只在对话汇报中说明**，严禁写入孩子重做单。
  2. **配图零丢失与保真（L1 → L2 → L3 分层路由）**：纯文字/算式直接转录；简单表格转 Markdown 表格；几何/钟表/统计图/数射线（含跳格/细分）/计数器/靶盘/规律图形串/点阵/算理竖式（`fig_vertical`）/条件气泡卡（`fig_bubble`）优先用 L1 矢量 `{{fig_...}}` 或独立 `figures/*.svg`（**用于看图列式/填算式的 `{{fig_numline}}` 必须填写 `jumps=`、`marks=` 或 `hide=`，严禁空刻度尺**）；**严禁手写 SVG 画具象实物（羽毛球/食物/动物/人物等）**——模糊、涂改或具象插画走 L2 AI 黑白线稿（配合 `generate_figure.py prompt`/`generate`，精确数量须 `preset=icon` + `compose`），清晰或比例敏感原图走 L3 `crop_image.py`（先 `--grid` 定位，再用 `--rotate --auto-trim --adaptive-clean`；原卷含印刷红元素禁用 `--remove-red`）。**信息型人物对话框里的隐藏条件不得揉进正文题干**，应保留原题干并配对话插图（L3 裁剪 / `fig_bubble` / L2），且必须按 `crop_image.py` 输出的 `suggested_md_hint` 加标准 Markdown `title`（对话气泡首选 `"aside"` 图文并排，或 `"bubble"` / `"w=XXmm"`），保证气泡内字号不大于正文题干（11.5pt）、无双重外框。**原图被涂改时按题意重绘恢复，严禁丢弃或写「图见原卷 pXX」**。详见 [reference/figures.md](reference/figures.md)。
  3. **孩子重做单排版（100% 纯标准 Markdown）**：顶部只留 `# 标题` + 简短学生信息栏（`姓名 / 日期 / 用时`），**禁止写入**来源路径、整理口径、跳过统计、照片页码（如 `p66`）、原卷名、原大题/小题号、批改/裁切说明及文末统计表。**必须按标准题型分组**（数学默认：`一、填空题` → `二、选择题` → `三、判断题` → `四、看图列式` → `五、操作与作图` → `六、解决问题` → `七、拓展提优`，只保留有题大题、中文序号连续；**`看图列式` 大题下必须有真实配图/矢量图，纯文字题归入选择题/填空题/解决问题**），组内从 `### 1.` 起连续编号，顶格段落配 `![原题配图](crops/xxx.png)`；`render_pdf.py` 会自动将裸题号 `### 1.` 与首段题干同行排版（悬挂缩进）、为单换行分隔的 `①/②/③` 或 `A./B./C.` 选项保留换行，并保护短题干与答题框同页。禁写 `{{blank}}`、`{{workspace}}`、`<div class="meta">`、4 空格缩进、整行或行内反引号包裹题干/算式；**严禁只填原卷题号（如 `二、7`/`五、1`）或残留定位前缀（`一、1 中的`/`一、直接写出得数`/`判断题。`）、严禁行尾孤立 `—`、严禁开头省略号与未定义序号、严禁用 `〔西瓜图〕` 或「总答案框」「左半部分…右半部分…」等口述文字替图、严禁题干首行保留原卷小题号、Markdown 表格前后必须空行**。
     - 行内空位支持**原卷方框风**（`□ ○ □ ＝ □（　　）`）和**通用宽横线风**（`＿＿＿ ○ ＿＿＿ ＝ ＿＿＿（　　）`）。
     - **应用题/拓展提优/操作题与竖式/脱式/验算题必须留答题空档**：用标准引用块（`> 解：` / `> 　` / `> 答：＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿＿`，画图题用 `> 画一画：`，竖式/脱式/验算题用 `> 竖式：` / `> 竖式计算：` / `> 脱式计算：`），`render_pdf.py` 会自动美化为虚线答题框并防止跨页撕裂（计算框按算式数量与验算要求自动扩高，一般 1–2 题 `45mm`、3–4 题 `78mm`、5–6 题 `112mm`）。
     - **填空表格**：用标准 Markdown 表格留空单元格（如 `| | | |` 或 `（　）`），`render_pdf.py` 会自动放大字号并撑开 `14mm` 高的书写格（单表建议 `≤ 6` 列，确保每格横向也够小学生书写）。
     - **图文/题头防拆页**：按 `### N.` 编排的编号小题若紧跟配图或表格，`render_pdf.py` 会将题头与首图/首表保持同页，同时允许长题在子问或答题框处自然分页，避免出现大片空白。
  4. **大批量合并、强制门禁与出 PDF**：**≥10 张照片或需分批续跑时，严禁手写临时正则脚本批量清洗 Markdown**；必须分批追加写入结构化 JSON/JSONL（含 `page`/`orig_no`/`status`/`qtype`/`context`/`stem`/`image`/`doubt_reason`），再用 `python3 "$SKILL_DIR/scripts/build_redo_md.py" <batches...> --title "..." --materialize-figs -o <重做单.md> --parent-checklist <家长核对清单.md>` 确定性清洗、导出独立 SVG（便于 MD 直接预览）、前置 `context`、去重、分组并拦截空壳题。落盘 `.md` 后**必须先跑** `python3 "$SKILL_DIR/scripts/validate_redo_md.py" <重做单.md> --strict`（有 ERROR 先修正；可选 `--crops-dir` 检查孤立配图），再运行 `python3 "$SKILL_DIR/scripts/render_pdf.py" <重做单.md> --strict-images` 输出无答案 A4 PDF（自动内联本地配图且缺图即阻断；**不走 `validate_exam.py`，不强制建档，不强制填答案，不生成答案卷**）。交付前对照原卷完成「视觉对账 6 项必查」（见 REFERENCE.md §3E）；**家长已手动删改过的重做单，后续修改必须就地编辑，严禁从 `batches/` 覆盖重建**。
  5. 可选持久化：若家长想长期跟踪，顺手用 `mistake_bank.py add` 入库（`--wrong-answer`/`--correct-answer` 可留空，配图传 `--image`，题型传 `--qtype`），后续用 `mistake_bank.py export --child <称呼> --redo [--group-by type|none] [--workspace-mm 40] [--ids ...] [--type ...|--exclude-type ...|--no-default-exclude]` 随时重导按题型分组的纯净无答案重做卷。
- **错题定向专项（出变式巩固卷）**：收到文字或图片错题且家长需要同构/迁移变式巩固时，先列出“题干 / 孩子错答 / 正确答案 / 错因”，**等家长确认后再出题**；确认后顺手用 `mistake_bank.py add` 写入该孩子的错题库（`~/.primary-exam/children/<id>/mistakes.json`）。
- **错题复习 / 错题本抽题**：先运行 `python3 "$SKILL_DIR/scripts/mistake_bank.py" due --child <称呼>` 查看到期错题再出变式。

### 3. 加载教材范围与结构模板
- 读取 `$SKILL_DIR/data/curriculum/<subject>/<subject>_g<grade>_<up|down>.json`（及语文字表 `*_tables.json`、英语词表 `*_wordlist.json`）确定合法字词与单元边界。
- 整卷（单元/期中/期末）对照 `$SKILL_DIR/data/templates/exam_templates.json` 的大题结构与 100 分分配（不设卷面分）。
- 知识点目录 `$SKILL_DIR/data/knowledge/<subject>/<subject>_g<grade>_<up|down>.json` 十册已全部建好，按知识点 ID 与能力层级选题。

### 4. 生成 JSON → 校验核验 → 渲染分离 PDF
1. 将题目落为结构化中间格式 JSON（含 `answer`、`scoring_rules`、`hint`、`tier`、`ability` 与必需的 `figure`/`layout`）。
   - **题干换行与判断/填空括号提示**：判断题若有情境铺垫或引导语/作答说明（如 `下面的说法对吗？（对的画“√”，错的画“×”）`），待判断的具体说法必须用 `\n` 单独换行（`render_exam.py` 会自动保留单换行），严禁粘在同一行；凡括号/横线不是填写带单位的纯数字，必须在**对应括号后直接**注明填写要求，禁止放在句末并用“第 1 空填…”指代：判断题写明 `对的画“√”，错的画“×”`（混合大题如“判断与填空”不可省略）；定性/枚举填空紧跟对应括号写明备选词（如 `一共（　　）（填“赚”或“亏”）了（　　）元`、`（　　）（填“够”或“不够”）`）；单位/符号仅在全大题所有空规则完全一致时才可统一写在 `instructions`，单题单空仍紧跟在对应括号后（如 `18（　　）（填“厘米”或“米”）`、`填“>”“<”或“=”`）。
2. 执行 `python3 -I "$SKILL_DIR/scripts/validate_exam.py" <exam.json>` 与 `python3 -I "$SKILL_DIR/scripts/verify_exam.py" <exam.json>` 检查结构、去重与学科内容；有 FAIL 必须修正，若出现近重复题干、同源错题重复、跨大题算式撞车、口算得数扎堆或判断/填空括号缺少填写提示 warning，应先改题完善。
3. 执行渲染（内置再次执行 `validate_exam` + `verify_exam`，默认直接输出 PDF、不落盘 `.md`，并按当次出卷建独立子目录、归档 `exam.json`）：
   ```bash
   python3 "$SKILL_DIR/scripts/render_exam.py" <exam.json> --child <称呼>
   ```
   （也可传 `-o <自定义根目录>`；同名目录已存在时自动追加 `-2`、`-3` 防覆盖；仅在需手工修改 Markdown 时加 `--keep-md`）。
   输出目录 `~/.primary-exam/children/<id>/exams/<exam_id>/` 内含：
   - `exam.json`（结构化源，供后续记成绩、错题入库或重渲）
   - `<exam_id>_试卷.pdf`（给孩子，无任何答案、提示与知识点编号）
   - `<exam_id>_答案与评分.pdf`（给家长，含答案、评分细则、讲评话术与可打印阅卷表）
4. 若家长手工修改了保留的 `.md` 文件，可用 `python3 "$SKILL_DIR/scripts/render_pdf.py" <file.md>` 重新打印 PDF。

### 5. 口算卡与听写单（代码生成，答案绝对正确）
- **口算卡（F6）**：先向家长确认年级/学期、题数与范围（单元或主题），再运行
  `python3 "$SKILL_DIR/scripts/generate_oral_math.py" --grade <2|3> --term <up|down> [--units 1,2] [--topics mul,div,rem,add100,add1000,mul_1digit,div_1digit,mul_2digit,fraction,mix] --count <题数> [--seed 42] -o <exam.json>`；
  随后 `render_exam.py <exam.json> --child <称呼>`。题目与答案由代码生成，必须用脚本而不是手写。
- **听写单（F7）**：确认学科、年级/学期、单元范围与词数（语文可选 `--mode words|writing|literacy|mixed`），运行
  `python3 "$SKILL_DIR/scripts/generate_dictation.py" --subject <chinese|english> --grade <2|3> --term <up|down> [--units 1-2] [--count 20] [--mode words] [--include-noncore] [--audio <输出.m4a>] -o <exam.json>`；
  中英文均支持 `--audio` 用 macOS `say` 生成每词两遍音频（推荐 `.m4a` 便于手机播放，也支持 `.aiff`；语文 Ting-Ting、英语 Samantha，结尾鼓励语按语种自动匹配）。渲染后可将音频放在同一试卷子目录下。

### 6. 游戏化识字（语文专项）
- **游戏化识字练习**：四种趣味题型——找朋友、连线、猜字谜、看图选字，从本册字表/词语表抽取内容，`kind = "topic"`，走标准校验渲染链路。
  `python3 "$SKILL_DIR/scripts/generate_gamified_chinese.py" --grade <2|3> --term <up|down> [--units 1,2] --type <zhaopengyou|lianxian|caizimi|tupian_xuanzi|mixed> [--count 4] [--seed 42] -o <exam.json>`
  - `zhaopengyou`（找朋友）基于本册词语表反推真实二字词，**可全自动生成真实组词答案与干扰字**；
  - `lianxian`（连线）、`caizimi`（猜字谜）、`tupian_xuanzi`（看图选字）脚本只生成框架，**出卷前须由模型补全真实配对/谜面/图意与答案后再渲染**。
  - 四种指令也可在手写 JSON 的 stem 中直接使用（见 REFERENCE.md §3F）。

### 7. 故事化应用题与语音鼓励
- **故事化应用题**：出数学应用题时，先运行 `python3 "$SKILL_DIR/scripts/story_themes.py" sample <主题> [--seed N] [--template 乘法_行列|加减_合并|除法_平分]` 获取情境参数，把经典题干里的通用词（树/棵/行）替换为主题词（恐龙蛋/枚/窝），填入具体数值后写入 `stem`。可用主题：`恐龙`、`太空`、`海洋`、`农场`、`糖果`、`运动会`。
- **语音鼓励**：生成听写单音频时加 `--audio-score <得分> --audio-total <满分>`，音频结尾按学科语种与得分率自动朗读鼓励语（见 REFERENCE.md §3J）。

### 8. 每日练习卡、成绩记录、错题本与进度报告
- **每日练习卡**：根据孩子当前年级/学期/单元，自动生成小型混合练习（当日新学 60% + 螺旋复习 40%），默认 10 题、5-15 分钟完成。
  `python3 "$SKILL_DIR/scripts/generate_daily_practice.py" --subject <math|chinese|english> --grade <2|3> --term <up|down> --current-unit <N> [--count 10] [--mode words] [--seed 42] [--child-id <id> --child-nickname <称呼>] -o <exam.json>`；
  随后 `render_exam.py <exam.json> --child <称呼>`。
- **一步记成绩 + 同步错题入库**（推荐）：支持三种判分口径——`--wrong-nos`（只报做错题号，最省事）、`--results`（逐题对错 1/0）、`--scores`（逐题实得分，支持小数如 `2.5`），加 `--sync-mistakes` 同步将错题写入错题库：
  - 按错题题号：`python3 "$SKILL_DIR/scripts/practice_log.py" record --child <称呼> --exam-json <子目录/exam.json> --wrong-nos "2,5" --sync-mistakes`
  - 按逐题对错：`python3 "$SKILL_DIR/scripts/practice_log.py" record --child <称呼> --exam-json <子目录/exam.json> --results "1,0,1,1,0" --sync-mistakes`
  - 按逐题实得分：`python3 "$SKILL_DIR/scripts/practice_log.py" record --child <称呼> --exam-json <子目录/exam.json> --scores "4,0,5,6,2.5" --sync-mistakes`
  - 简单记录（只记总分）：`python3 "$SKILL_DIR/scripts/practice_log.py" record --child <称呼> --subject math --total 100 --score 92.5 [--plan <plan_id> --plan-day 1]`
- **错题本与间隔复习**（统一保存在 `~/.primary-exam/children/<id>/mistakes.json`）：
  - 单题入库（同题自动合并计数）：`python3 "$SKILL_DIR/scripts/mistake_bank.py" add --child <称呼> --subject math --stem "..." --wrong-answer "..." --correct-answer "..." --error-type "..." [--qtype "解决问题"]`
  - 单独从试卷批量入库：`python3 "$SKILL_DIR/scripts/mistake_bank.py" add-from-exam --child <称呼> --exam-json <exam.json> --wrong-nos "2,5"`（自动带入题型 `question_type`，也支持 `--results` / `--scores`）
  - 查看今日到期错题：`python3 "$SKILL_DIR/scripts/mistake_bank.py" due --child <称呼> [--type ...|--exclude-type ...]`
  - 记录复习结果（3/7/14/30 天间隔）：`python3 "$SKILL_DIR/scripts/mistake_bank.py" review --child <称呼> --ids m_001 --passed`（或 `--failed`）
  - 导出可打印错题本 / 纯题重做卷 PDF：`python3 "$SKILL_DIR/scripts/mistake_bank.py" export --child <称呼>`（默认输出 `reports/<日期>_错题本.pdf`）；加 `--redo [--ids m_001,m_003] [--due] [--type ...|--exclude-type 算一算,口算|--no-default-exclude] [--workspace-mm 24]` 输出**无答案/无错因/带作答留白**的纯题重做卷（`reports/<日期>_错题重做卷.pdf`；可用 `profile.py update <称呼> --exclude-types "算一算,口算"` 设默认排除）。
- **查看学情**：`practice_log.py stats --child <称呼> [--subject math]`、`weak-points --child <称呼> [--subject math]`（按学科隔离单元，不跨科混淆）、`mistake_bank.py stats --child <称呼>`。
- **进度报告 PDF**：`python3 "$SKILL_DIR/scripts/generate_progress_report.py" --child <称呼> [--last 14] [--subject math]`，默认直接渲染含条形图的 PDF 到 `~/.primary-exam/children/<id>/reports/<日期>_学习进度报告.pdf`。

### 9. 复习计划、预习计划与假期双轨计划（`scripts/study_plan.py`）
支持生成结构化、可打卡、可打印 A4 PDF 的多日学习计划（自动隔离保存在 `~/.primary-exam/children/<id>/plans/<plan_id>/`）：
- **先确认关键参数**：**孩子 / 模式**（复习 `review`、预习 `preview` 或假期双轨 `holiday`）**/ 目标册次**（本学期或跨学期，如二上预习二下、二下预习三上）**/ 学科 / 总天数与每日时长 / 休息日**。
- **复习计划（`--mode review`）**：自动读取该孩子的薄弱单元（`practice_log.py`）与到期/未掌握错题（`mistake_bank.py`），按「基础梳理（跨科均衡配对）→ 错题清零与专项突破 → 模拟自测（标注 45–60 分钟）→ 考前回归与《考前急救锦囊》」分阶段排期：
  `python3 "$SKILL_DIR/scripts/study_plan.py" create --child <称呼> --mode review --subjects math,chinese --days 14 [--to-current] --with-guide`
- **高质量复习合订本工作流（严禁用纯口算/空白默写替代复习练习单）**：
  1. 导出每日出题规格：`python3 "$SKILL_DIR/scripts/study_plan.py" export-specs --child <称呼> [--plan <plan_id>]`（生成 `materials/specs_index.json` 与每天的 `day_<NN>/spec.json`）。
  2. 按 `spec.json` 由模型生成每天的 `review_sheet` / 模拟卷 JSON（**数学必含 1–2 道贴合本单元的解决问题应用题**，非口算单元严禁混入旧单元口算；**语文必含 `{{pinyin_tianzige}}` 看拼音写词语 + `passage` 微阅读短文与 2–3 小题**；清错日按 `target_mistakes` 做 1:1 同构与迁移变式；收官日配 5 分钟轻热身单）。出题后务必逐题自检答案（句序排列、竖式、拼音声调等），确保 `validate_exam.py` + `verify_exam.py` 全过。
  3. 严格分册打包输出：`python3 "$SKILL_DIR/scripts/study_plan.py" bundle --child <称呼> [--plan <plan_id>]`，先强校验所有每日 JSON，再输出严格分离的《孩子版复习练习册》与《家长版复习答案与指导册》（日常单自动用 `--compact` 紧凑答案，不再混印 CLI 命令与冗长阅卷大表）。
- **跨学期新知识预习（`--mode preview` + `--next-term` 或显式 `--grade/--term`）**：
  - 如孩子当前在二上、想预习二下新知识（**不改动孩子档案的当前学期进度**）：
    `python3 "$SKILL_DIR/scripts/study_plan.py" create --child <称呼> --mode preview --next-term --days 14 --with-guide`
  - 也可显式指定目标册次（如二下孩子提前预习三上含英语启蒙）：
    `python3 "$SKILL_DIR/scripts/study_plan.py" create --child <称呼> --mode preview --grade 3 --term up --subjects math,chinese,english --days 14 --with-guide`
  - **高质量预习导学与热身工作流**：同样走 `export-specs` → 按单课/单块编写 `kind="preview_sheet"` 轻热身单（低门槛重理解，全部 `tier="基础"`：**数学**为旧知唤醒+看书例题仿练+1 道生活入门小问，非计算单元禁塞未学口算；**语文**严格限本课 `vocab_scope` 做注音/多音字辨认+词语理解+初读小问，严禁对未学新课出空白默写；**英语**为字母/语音认读+词义配对+20–40 词极简微对话，不考盲拼）→ `bundle` 分册输出《预习导学与热身册（孩子版）》（内嵌每日《预习导学单》）与《预习指导与参考答案（家长版）》。
- **假期双轨计划（`--mode holiday`，一份计划无缝衔接「本学期巩固复习 + 下一学期新知预习」）**：
  - `python3 "$SKILL_DIR/scripts/study_plan.py" create --child <称呼> --mode holiday --review-days 7 --preview-days 7 [--preview-grade 3 --preview-term up --preview-subjects math,chinese,english] --with-guide`
  - 在 `plan.json` 中生成 `stages`（复习与预习两段独立边界），每日标记 `stage: "review" | "preview"`，**绝不修改**孩子档案中的 `current_unit`。配合 `export-specs` + `bundle` 时，前半段自动按 `review_sheet` 并嵌《复习导学卡》，后半段自动按 `preview_sheet` 并嵌《预习导学单》，输出《假期双轨学习册（孩子版）》与《假期双轨指导与答案册（家长版）》。
- **每日练习快速物化与双向打卡联动**：
  - 轻量口算快速物化（仅适合复习/预习中的纯计算单元补充）：`python3 "$SKILL_DIR/scripts/study_plan.py" materialize --child <称呼> [--days 1-3] [--md-only]`。复习数学单元启用 `--strict-unit`；预习阶段自动拦截非计算数学单元（禁止降级成整册超纲口算）及未学语文/英语空白听写，明确转入 `manual_tasks` 走 `export-specs` 链路。
  - 双向记分打卡：`study_plan.py checkin --day 1 --subject math --score 9 --total 10` 会同步写入 `practice_log.json`；反之 `practice_log.py record --plan <plan_id> --plan-day 1` 会自动回写计划 `activities` 并打卡 `done`。
- **日常操作**：`study_plan.py show --child <称呼> --today` 查看当日任务；`study_plan.py defer --child <称呼> --shift 1 --rerender` 顺延；`study_plan.py render --child <称呼> --guide [--days 1-5]` 重渲《复习导学卡》/《预习导学单》。

## 关键约束
- 个人数据与产物统一按孩子隔离存放在 `~/.primary-exam/children/<id>/`（**绝不写入插件仓库**）：
  - `exams/<exam_id>/`：每次出卷独立子目录（`exam.json` + `<exam_id>_试卷.pdf` + `<exam_id>_答案与评分.pdf`，听写音频同放此处）
  - `plans/<plan_id>/`：每次学习计划独立子目录（`plan.json` + `<plan_id>_学习计划.pdf`，导学卡/单，以及按模式严格分离的孩子版与家长版合订本 PDF：`复习练习册/复习答案与指导册`、`预习导学与热身册/预习指导与参考答案`、`假期双轨学习册/假期双轨指导与答案册`）
  - `reports/`：错题本 PDF 与学习进度报告 PDF
  - `practice_log.json`、`mistakes.json`：学情与错题持久化记录
- 所有几何/钟表/统计图等规则图形必须通过 `figure` 字段、`{{fig_...}}` 指令或独立 `figures/*.svg` 由代码生成；具象插画或被涂改配图走 `generate_figure.py`（配合 `compose` 保数量）或 `crop_image.py` 增强裁剪，禁止手写不准确描述替代配图。详细分层规范见 [reference/figures.md](reference/figures.md)。
- 仅使用真实存在于 `scripts/` 和 `data/` 的脚本与数据；不要虚构命令。口算卡、听写单、每日练习卡、找朋友有代码生成脚本；其余专项由模型按 JSON → 校验核验 → 渲染链路出题。
- 运行环境：脚本兼容 `Python >= 3.9`；渲染 PDF 需安装 Python `markdown` 包及本地 Chrome / Chromium / Edge（无 Chrome 时可用 `--md-only`）。
- 详细 JSON schema、指令语法与脚本参数见同目录 [REFERENCE.md](REFERENCE.md)。

## 自检（改完脚本或数据后跑）
```bash
python3 -I "$SKILL_DIR/scripts/validate_knowledge.py"
python3 -I "$SKILL_DIR/scripts/validate_templates.py"
python3 -I "$SKILL_DIR/scripts/normalize_english_wordlist.py" --check
python3 "$SKILL_DIR/scripts/run_golden.py"
python3 "$SKILL_DIR/scripts/check_portability.py"
```
