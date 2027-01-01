# 配图生成、重绘与裁剪分层规范（L1 / L2 / L3）

小学试卷与错题重做单的配图遵循**三级分层路由（L1 → L2 → L3）**，兼顾 A4 黑白打印清晰度、数量/几何准确性与原图比例保真，彻底避免直接粘贴模糊截图或因原图被涂改而漏题。

## 分层决策表

| 题图类型 | 推荐层级 | 工具 / 方式 | 核心原则 |
|---|---|---|---|
| 几何图形、钟表、统计图、直尺、角、方格纸、分数、数射线/跳格、立体方块、计数器、射击靶盘、规律图形串、规则点阵 | **L1 矢量 SVG** | `directives.py`（`{{fig_*}}` 或 JSON `figure` 字段） / 独立 `figures/*.svg` | 代码计算几何坐标，100% 精确，无限缩放无锯齿 |
| 动物/交通工具/水果/生活场景/看图写话等具象插画（含模糊或被涂改的原图） | **L2 AI 黑白线稿（+ `compose`）** | 宿主原生生图工具 + `generate_figure.py prompt`，或可选 API `generate_figure.py generate` | **涉及精确个数/重复序列时必须 `preset=icon` 生成单个元素，再用 `compose` 精准拼排** |
| 比例敏感估算图（如豆贴画、网格估量）、无法重绘的复杂原卷印刷图 | **L3 保比例重绘 / 增强裁剪** | `generate_figure.py prompt --preset preserve-ratio` 或 `crop_image.py --rotate --auto-trim --adaptive-clean` | 严禁改变长宽比与缺口占比；原卷含印刷红元素时**禁用** `--remove-red` |

**涂改恢复原则**：原卷配图若因手写涂改、铅笔演算或折痕污损导致无法直接摘录，**不得直接跳过丢弃**。应依据题意或原图可见结构优先走 L1 矢量重绘，其次走 L2 清洁重绘恢复清晰无涂改配图（如被划乱的「推算 6×7」点阵改用 `{{fig_dotarray rows=6 cols=7 split_col=5}}`）。

---

## L1：矢量 SVG（首选）

### 1. 内置 15 个 `fig_*` 指令

所有指令均可在 Markdown 中写成 `{{指令 参数=值}}`，也可在试卷 JSON 的 `item.figure` 字段中写成 `{"type": "<去掉 fig_ 后的名称>", ...}`。

| 指令 | JSON `type` | 主要参数 | 用途与说明 |
|---|---|---|---|
| `fig_rect` | `rect` | `w`, `h`, `unit="厘米"` | 长方形几何图（`w`/`h` 可传 `?` 隐藏标注） |
| `fig_clock` | `clock` | `h`, `m` | 精确指针时钟 |
| `fig_bars` | `bars` | `data="苹果:5,香蕉:8"`, `title`, `ymax`, `step=1` | 黑白条形统计图 |
| `fig_ruler` | `ruler` | `a`, `b`, `length`, `show="no"` | 直尺量物（精确到 0.1 cm，尺长 ≤20 cm） |
| `fig_angle` | `angle` | `deg`, `show="no"`, `label=""` | 角（1–359°，90° 自动画直角符号） |
| `fig_grid` | `grid` | `rows`, `cols`, `cell=5`, `shade=""`, `axis=""`, `haxis=""` | 方格纸（对称/平移/面积，`shade='r,c;r,c'`） |
| `fig_fraction` | `fraction` | `n`, `d`, `shape="circle"`, `show="no"` | 分数图（`circle` 或 `rect`，`d` 1–12） |
| `fig_numline` | `numline` | `min`, `max`, `step=1`, `marks=""`, `labels="all"`, `hide=""`, `jumps=""`, `subticks="1"` | 数射线/数轴。`subticks`（1–10）画细分刻度（主×细分 ≤120）；`jumps` 支持 `"0-7,7-14"` 或简写 `"0:7:4"`（起点:步长:跳数，反向/除法可用负步长如 `"56:-8:7"`）画跳格箭头弧线。**看图列式/填算式场景必须填写 `jumps`/`marks`/`hide`，严禁输出无语义的空刻度尺** |
| `fig_cubes` | `cubes` | `layout="2,1;1,3"`, `size=5` | 等轴测立体正方体（≤4 行×5 列，每摞 ≤5 层） |
| `fig_counter` | `counter` | `places="百位,十位,个位"`, `beads=""`, `label=""` | 计数器（2–5 个数位；`beads` 留空画空计数器，每柱 0–9 颗珠） |
| `fig_target` | `target` | `rings="100,10,1"`, `hits=""`, `title=""`, `group=""` | 射击靶盘（2–5 环；单靶 `hits='100:2,10:3,1:1'`；多靶对比 `group='丽丽@100:2,10:3|萌萌@100:3,1:4'`，1–3 个靶，弹孔自动避开 12 点钟数字） |
| `fig_pattern` | `pattern` | `seq`, `size=8`, `gap=2.5`, `blank=0` | 规律图形串。`seq` 支持 `smile`/`circle`/`square`/`tri`/`star` × `_w`/`_g`/`_b` 及 `blank`（可用 `*N` 重复，如 `smile_w*3,smile_g*2`，总长 1–24）；`blank` 在末尾追加虚线空位 |
| `fig_dotarray` | `dotarray` | `rows`, `cols`, `split_row=""`, `split_col=""`, `dot_r=1.4`, `gap=5.5` | 规则点阵图（1–12 行 × 1–15 列）；可选 `split_row` / `split_col` 画虚线拆分参考线 |
| `fig_vertical` | `vertical` | `top`, `op`, `bottom`, `result=""`, `rows=""`, `box=""`, `arrow=""` | 算理竖式图（纯黑白 SVG）；支持多行部分积（`rows="72,24 ,312"`）、方框高亮（`box="12"` 或 `box="2:24"`）与指示箭头（`arrow="2:说明"`） |
| `fig_bubble` | `bubble` | `text`, `speaker=""`, `width=78` | 信息型对话气泡条件卡（纯黑白 SVG）；把原卷人物气泡里的隐藏条件独立呈现，不揉进正文 |

### 2. 独立 SVG 文件与物化导出（`figures/<name>.svg`）

内置指令无法覆盖的简单**抽象**线条图（如折线示意图、线段图、简单拼接图形），可直接编写独立 SVG 文件存入与 Markdown 同级的 `figures/` 目录，并在题干中用标准图片语法引用：`![图题](figures/example.svg)`。

- **导出 `{{fig_*}}` 以便 Markdown 编辑器直接预览**：普通编辑器不解析 `{{fig_*}}` 指令，可用 `directives.py` 一键物化为标准 `![](figures/*.svg)` 图片引用（`build_redo_md.py` 也支持 `--materialize-figs`）：
  ```bash
  python3 "$SKILL_DIR/scripts/directives.py" render fig_vertical top=43 op=× bottom=3 result=129 box=12 -o figures/v1.svg
  python3 "$SKILL_DIR/scripts/directives.py" materialize 错题重做单.md --in-place
  ```
- **严禁手写 SVG 画具象实物（负面清单）**：羽毛球、汉堡/食物、动物、人物/卡通头像、文具、交通工具、植物、生活场景等具象物品**严禁手写 SVG 拼接**；原图清晰或可清理的必须走 L3 清洁裁剪，模糊或被涂改的走 L2 AI 黑白线稿（精确个数配合 `compose`）。
- **信息型人物对话框保真规则**：原卷中以人物/动物气泡承载的关键条件（如“妈妈：中途在高速公路服务区休息了 1 小时。”），**严禁揉进正文题干**；应保持原题干不变，优先用 L3 清洁裁剪原图气泡插图，次选 `fig_bubble` 条件卡或 L2 线稿重绘，保留小学生“读图找条件”的能力训练。
- **独立 SVG 嵌入前视觉回检清单**：
  - [ ] 必须包含 `<svg ...>` 与 `viewBox` 及明确的宽高比例；
  - [ ] 统一使用纯白背景（`#fff`）与纯黑/灰阶描边（`#000`），避免彩色和复杂渐变（`validate_redo_md.py` 会对彩色 SVG 发 WARN）；
  - [ ] 渲染为 PDF/PNG 后目视核对轮廓、圆弧方向、标注位置与尺寸线两端对齐（禁止盲目嵌入）；
- `render_pdf.py` 会自动将本地 `.svg` 内联为 `data:image/svg+xml;base64,`（`--strict-images` 同样校验其存在且非空）；
- `validate_exam.py` 已支持在 `stem` 中识别 `![...](...)` 内联配图。

---

## L2：AI 黑白线稿生成与单元素精准拼排

### 1. 跨端生图路径

`scripts/generate_figure.py` 支持三条子命令，不绑定单一客户端：

1. **宿主原生生图工具（推荐，零额外 API 配置）**：
   先运行 `prompt` 子命令获取规范化小学黑白线稿提示词与回检清单，再交给当前宿主自带的生图能力（如 `image-generator`）：
   ```bash
   python3 "$SKILL_DIR/scripts/generate_figure.py" prompt --desc "一只正面朝前蹲坐的小青蛙" --preset icon --json
   ```
2. **可选环境变量 API 生图（脚本直出 PNG）**：
   配置 `GEMINI_API_KEY`（或 `GOOGLE_API_KEY`，默认 `gemini-2.5-flash-image`）或 `OPENAI_API_KEY`（默认 `gpt-image-1`）后调用 `generate`（`--provider auto` 优先 Gemini → OpenAI；未配置时返回退出码 `2` 并给出提示）：
   ```bash
   python3 "$SKILL_DIR/scripts/generate_figure.py" generate --desc "公交车、动车、飞机" --preset lineart --aspect 16:9 --post-clean -o figures/che.png
   python3 "$SKILL_DIR/scripts/generate_figure.py" generate --desc "清洁重绘原图中的小青蛙" --preset redraw --ref crops/raw_frog.png --post-clean -o figures/frog.png
   python3 "$SKILL_DIR/scripts/generate_figure.py" generate --desc "..." --preset lineart --dry-run -o figures/test.png
   ```
   可用模型覆盖环境变量：`GEMINI_IMAGE_MODEL`、`OPENAI_IMAGE_MODEL`、`OPENAI_BASE_URL`。

### 2. 五种提示词预设（`--preset`）

| 预设 | 适用场景 | 关键约束 |
|---|---|---|
| `lineart` | 通用黑白线稿插图 | 纯白背景、黑线均匀、无灰影/手写/无关文字 |
| `icon` | **单元素图标（供 `compose` 拼排）** | 画面中**恰好 1 个**主体、居中留白、无数字/外框 |
| `redraw` | 参考原图清洁重绘（`--ref`） | 去模糊/折痕/涂改/红笔，保持物种与相对布局 |
| `preserve-ratio` | 保结构比例重绘（估算题专用，`--ref`） | 严禁改变外框长宽比、空白缺口占比与颗粒密度 |
| `scene` | 生活情境图 / 看图写话 | 人物数量/动作/道具与题意严格对应，无乱码 |

### 3. 单元素精准拼排规则（`compose`，防 AI 数错）

AI 直接生成“6 只青蛙”“3 辆动车 + 2 辆公交”极易数错个数或混入多余元素。凡涉及**精确数量、规律排列或编号选项图**，必须先用 `preset=icon` 生成每个独立元素的单个线稿，再用 `compose` 拼排（需 Pillow）：

```bash
python3 "$SKILL_DIR/scripts/generate_figure.py" compose \
  --item frog=figures/icon_frog.png \
  --seq "frog*6" \
  --cell-height 160 --gap 24 --trim --clean-bg \
  -o figures/frogs6.png

python3 "$SKILL_DIR/scripts/generate_figure.py" compose \
  --item a=figures/bus.png --item b=figures/train.png \
  --seq "a*2,b*3" --labels "①,②,③,④,⑤" --frame --ellipsis --trim --clean-bg \
  -o figures/pattern_vehicles.png
```

常用参数：`--cols N`（每行最多元素数）、`--labels`（逗号分隔底部标签）、`--frame`（黑框）、`--ellipsis`（末尾黑色省略号）、`--trim`（裁白边）、`--clean-bg`（拉纯白底 `>=240`）、`--gap`、`--pad`。`--seq` 单次展开上限 30 个。

### 4. AI 配图嵌入前视觉回检清单

每张 AI 生成或拼排的配图，**在嵌入试卷/重做单前必须逐项检查**（对照 `prompt` 输出的 `verify_checklist`）：
- [ ] 纯白背景，线条清晰锐利，缩小到打印尺寸不糊；
- [ ] 无手写笔记、铅笔涂改、红笔痕迹、无关文字、乱码或水印；
- [ ] 物体形态正确、方向端正（未侧翻/倒置/切边）；
- [ ] **数量与顺序**与题干及答案严格一致（尤其是靶孔、珠子、动物、周期图案）；
- [ ] 估算类图形的外框比例、缺口大小与密度未改变。

---

## L3：保比例重绘与增强裁剪（`scripts/crop_image.py`）

用于需要保留原图精确比例的估算图，或暂不适合重绘的复杂原卷插图。

### 常用命令

```bash
# 1. 先叠加 0.1–0.9 坐标网格预览定位（需 Pillow）
python3 "$SKILL_DIR/scripts/crop_image.py" photo.jpg --grid -o photo_grid.png

# 2. 单图裁剪 + 扶正 + 自动裁黑/白边 + 自适应去阴影
python3 "$SKILL_DIR/scripts/crop_image.py" photo.jpg --box 0.1,0.2,0.5,0.45 --pad 0.01 \
  --rotate 90 --auto-trim --adaptive-clean -o crops/q1.png

# 3. 跨多图批量裁剪（manifest 内每项支持 rotate/auto_trim/adaptive_clean/remove_red/print_clean）
python3 "$SKILL_DIR/scripts/crop_image.py" --manifest crops.json -o crops/
```

### 处理管线顺序

`crop` → `rotate`（顺时针 `0/90/180/270`）→ `auto_trim`（裁除单边最多 20% 的深色黑边与 `>=248` 多余近白边，保留 6px 安全边距）→ `remove_red` → `adaptive_clean`（局部背景估计归一化去阴影与纸皱，优先于 `print_clean`）→ `print_clean`。

> **重要警告（`--remove-red`）**：若原卷题目**本身印有红色元素**（如靶盘上的红色弹着点、红色虚线、红色高亮图形），**严禁开启 `--remove-red`**，否则会把题目关键条件一并擦除！脚本在检测到被移除红色像素占比超过 `2.0%` 时会向 `stderr` 输出告警，看到告警应立即人工核对或改用 L1 矢量重绘。

---

## 配图打印尺寸与视觉权重（防手机裁图放大成“强提示”）

手机拍摄的高分辨率原卷（如 3000×4000 px）裁出的小气泡图，按浏览器 96 DPI 换算往往宽达 200–300 mm；若不限制打印宽度，会被拉伸成占满整行的巨幅横幅，字号比正文题干（11.5pt）大近一倍，变成过度显眼的“强提醒”。

### 1. 标准 Markdown 图片 `title` 排版提示

`render_pdf.py` 支持在标准 Markdown 图片语法 `![](path "提示词")` 中通过 `title` 传递打印排版角色（零 HTML 侵入；若 `title` 含普通中文图题如 `"图1 示意图"` 则原样保留，不会被误解析）：

| `title` 提示词 | 渲染效果与适用场景 |
|---|---|
| `"aside"` | **左题干 + 右小图并排**（flex 两栏，右图 `max-width: 64mm; max-height: 28mm;` 无边框）——**人物对话气泡首选**，1:1 还原练习册排版 |
| `"bubble"` / `"callout"` | 题干下方**右对齐小图**（`max-width: 62mm; max-height: 24mm;` 无边框） |
| `"sm"` / `"md"` / `"lg"` | 通用尺寸档：`sm`（≤58×36mm）、`md`（≤105×55mm）、`lg`（≤85%×75mm，默认） |
| `"w=64mm"` / `"h=28mm"` | 精确限幅（支持 `mm`/`cm`/`%`/`px`），可与对齐/边框词空格组合，如 `"w=64mm noborder right"` |
| `"left"` / `"center"` / `"right"` | 水平对齐 |
| `"noborder"` / `"border"` | 边框开关（默认已去掉生硬的矩形灰框，避免对话气泡产生“双重方框”） |

### 2. 视觉权重铁律与自动防放大兜底

- **对话气泡缩放铁律**：人物/动物对话气泡与补充条件小图**必须**使用 `"aside"` 或 `"bubble"`（或 `crop_image.py` 推荐的 `"w=XXmm"`），保证气泡内文字**不大于正文题干（11.5pt）**、无外层灰框。
- **`crop_image.py` 自动宽度估算**：按 `--box`/`--crop`/`--manifest` 裁剪时，脚本根据原卷宽度占比自动估算 A4 物理宽度并输出 `print_width_mm` 与 `suggested_md_hint`（如 `0.37 × 175mm ≈ 64mm` 且宽高比 ≥ 2.4 时直接推荐 `"aside"`），落盘 Markdown 时应优先采用该提示。
- **宽矮条图默认限幅**：即使未写 `title`，`render_pdf.py` 检测到本地图片（PNG/SVG/Pillow 支持的位图）宽高比 `≥ 3.2` 时，自动套用 `img-strip`（`max-width: 105mm; max-height: 30mm;`），防止窄高条图被盲目撑满版宽。
