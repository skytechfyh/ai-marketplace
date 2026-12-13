# ai-marketplace

个人 AI 工具市场 —— 存放可跨项目、跨电脑复用的 **Plugins**，每个 Plugin 可包含 Skills、Agents、Commands、Hooks、MCP 配置。

以 Claude Code 官方 Plugin 规范为主体，通过根目录 `package.json` 的 `pi` manifest 兼容 **Pi Packages**，同时遵循 **Agent Skills (`SKILL.md`)** 开放规范——一套仓库可被 Claude Code、Pi、Antigravity (`agy`) 及 `npx skills`（Codex / Cursor / OpenCode / Windsurf 等）通用安装。

---

## 目录结构

```
ai-marketplace/
├── LICENSE                             # MIT 开源协议
├── package.json                        # Pi 包清单（pi.skills 指向各插件 skills/，Claude 侧不读它）
├── .claude-plugin/
│   └── marketplace.json                # 私有市场索引（Claude Code 专用）
├── .github/
│   └── workflows/
│       └── check-repo.yml              # GitHub Actions CI（Python 3.9/3.12 自检）
├── scripts/
│   └── check_repo.py                   # 仓库统一自检脚本（版本同步/体积预算/跨端/全量测试）
├── notes-from-docs/                    # Plugin：学习/培训资料转 Obsidian 笔记
│   ├── .claude-plugin/
│   │   └── plugin.json
│   └── skills/
│       └── notes-from-docs/
│           ├── SKILL.md                # 编排骨架：格式检测路由、全局硬规则
│           ├── reference/              # 按格式/主题分文件的详细规则
│           │   ├── extract-docx-pdf.md # .docx/.doc/.pdf/.html/.htm 共用主流程
│           │   ├── extract-docx-pdf-reference.md # 参数、Schema、代码转换与超 5MB 拆分规范
│           │   ├── extract-html.md     # html 专属提取细节（复用上面主流程）
│           │   ├── extract-mhtml.md    # 极客时间专栏 .mhtml
│           │   ├── extract-mhtml-checklist.md # 极客时间 12 项自检清单与输出格式
│           │   ├── organize-course-package.md # 极客时间课程资料包目录
│           │   ├── visualization.md    # Mermaid/HTML卡片可视化规则（共享）
│           │   ├── verification.md     # 核查脚本用法（共享）
│           │   ├── math-latex.md       # 数学公式规范
│           │   └── freshness-check.md  # 时效性复查流程
│           └── scripts/                # 提取/上传/核验脚本
│               ├── extract_docx.py
│               ├── extract_html.py
│               ├── extract_batch.py
│               ├── extract_mhtml_images.py
│               ├── organize.py
│               ├── upload_oss.py
│               ├── ocr_image.py
│               ├── suggest_diagrams.py
│               ├── verify_content.py
│               ├── check_mermaid.py
│               ├── check_env.py
│               ├── check_links.py
│               └── extract_note_claims.py
│   └── tests/                          # 单元测试与冒烟测试
└── primary-exam-maker/                 # Plugin：小学二/三年级可打印试卷与练习生成
    ├── .claude-plugin/
    │   └── plugin.json
    ├── skills/
    │   └── primary-exam-maker/
    │       ├── SKILL.md                # 主流程与出卷规范
    │       ├── REFERENCE.md            # 数据Schema、脚本与题型参考
    │       ├── data/                   # 教材字词/知识点目录/试卷模板
    │       ├── scripts/                # 规划/出题/校验/渲染/错题本脚本
    │       └── assets/                 # 打印样式等资源
    ├── tools/                          # 开发者离线教材预处理工具
    └── tests/                          # 回归测试与黄金样例
```

---

## Plugin 规范（Claude Code）

每个 Plugin 遵循以下约定：

```
<plugin-name>/
├── .claude-plugin/
│   └── plugin.json     # 唯一必需文件（身份证）
├── commands/           # 斜杠命令（可选）
├── agents/             # 子代理（可选）
├── skills/             # Skills（可选）
│   └── <skill-name>/
│       └── SKILL.md
├── hooks/              # Hooks 配置（可选）
│   └── hooks.json
├── .mcp.json           # MCP 服务器配置（可选）
└── README.md
```

---

## 安装

各客户端按各自入口发现资源、互不干扰：Claude Code 读 `.claude-plugin/marketplace.json`，Pi 读根目录 `package.json` 的 `pi` manifest，通用 CLI 按 Agent Skills (`SKILL.md`) 目录规范扫描。

### Claude Code

```bash
/plugin marketplace add https://github.com/skytechfyh/ai-marketplace
/plugin install notes-from-docs
/plugin install primary-exam-maker
```

更新：

```bash
/plugin marketplace update fengyuhao-ai-marketplace
/plugin update notes-from-docs
```

### Pi

整仓一次装全部插件（推荐，跨设备同样一条命令，后续也方便直接通过 `pi update` 拉取远端更新）：

```bash
pi install git:github.com/skytechfyh/ai-marketplace@main
```

只装某一个插件（本地子目录，无需 package.json 也能被发现）：

```bash
pi install ./notes-from-docs
pi install ./primary-exam-maker
```

常用管理命令：

```bash
pi list                                                   # 已配置的包
pi remove <source>                                        # 卸载
pi update git:github.com/skytechfyh/ai-marketplace@main   # 仅更新本仓库包
pi update --extensions                                    # 更新全部已安装包（单独 pi update 只更新 pi 本体）
pi config                                                 # 勾选包内哪些 skills/extensions 生效
pi -e ./notes-from-docs                                   # 临时试用一次，不写 settings
```

> ⚠️ 不要同时装「整仓」「单插件子目录」或「本地目录 `.`」：两处 identity 不同，同一个 skill 会被重复加载。

> ℹ️ 若已全局安装 `git:github.com/skytechfyh/ai-marketplace@main`，在 `ai-marketplace` 仓库目录下启动 `pi` 时，Pi 会自动把当前目录 `package.json` 中的 `pi.skills` 加载为 `(project)` 并覆盖全局远端版，从而出现 `[Skill warnings] ... collision`（跳过全局版）。这属于正常无害提示，方便在仓库内本地调试；切到其他任意项目目录启动 `pi` 即可消除并正常使用远端版，无需执行 `pi install .`。

> Pi 侧版本靠 git ref（tag/branch）或 npm 版本控制，`plugin.json` 里的 version 对它无效；要固定版本可先创建对应的 git tag（例如 `git tag v1.5.1`），再用 `pi install git:github.com/skytechfyh/ai-marketplace@<git-tag>`（如 `@v1.5.1`）安装。

### 通用 Agent Skills（Codex / Cursor / OpenCode / Windsurf 等）

通过 Vercel `skills` CLI 发现并安装仓库中的 `SKILL.md` 到 `~/.agents/skills/` 或指定客户端目录：

```bash
npx skills add https://github.com/skytechfyh/ai-marketplace
# 或仅安装单个 skill
npx skills add https://github.com/skytechfyh/ai-marketplace --skill notes-from-docs
```

> ⚠️ 如同时使用 Pi 与通用 `~/.agents/skills/`，请勿把同一个 skill 同时安装到两处，否则会被重复加载。

### Antigravity (`agy`)

`agy plugin install` 与 `agy plugin import claude` 支持自动转换 Claude Code 插件格式并安装到 `~/.gemini/config/plugins/`：

```bash
agy plugin import claude
# 或从本地插件目录安装
agy plugin install ./notes-from-docs
agy plugin install ./primary-exam-maker
```

> 注：`agy plugin validate` 校验的是 Antigravity 原生插件 schema，对 `.claude-plugin/marketplace.json` 报错属正常现象，不影响 `import` / `install` 自动转换使用。

---

## 当前 Plugins

| Plugin | 描述 | 包含组件 |
|--------|------|---------|
| `notes-from-docs` | .docx/.doc/.pdf/.html/.htm 培训文档、极客时间 .mhtml 专栏、极客时间课程资料包目录 → Obsidian 笔记（合并自原 doc-to-notes + mhtml-refine-to-md + organize-course-package） | Skills + Scripts |
| `primary-exam-maker` | 小学二/三年级语文、数学、英语可打印试卷与练习生成，答案与家长阅卷表分离，PDF 排版渲染 | Skills + Scripts |

## 仓库统一自检

修改任何插件后，可运行以下脚本一次性校验版本一致性、Skill 体积预算、跨端可移植性及各插件测试套件：

```bash
python3 scripts/check_repo.py           # 完整自检（含 PDF 渲染）
python3 scripts/check_repo.py --no-pdf  # 快速自检（跳过 PDF 渲染）
```

---

## 扩展新 Plugin

1. 在根目录创建 `<plugin-name>/` 文件夹
2. 添加 `.claude-plugin/plugin.json`（参考已有示例）
3. 按需添加 `commands/`、`agents/`、`skills/`、`hooks/`、`.mcp.json`
4. 在 `marketplace.json` 中追加一条记录
5. 若新插件含 `skills/`（或 Pi 支持的 `extensions/`、`prompts/`、`themes/`），同步在根目录 `package.json` 的 `pi` 字段下声明（例如把 `./<plugin-name>/skills` 追加到 `pi.skills`，否则 Pi 侧装不到）
6. `SKILL.md` 遵循 Agent Skills 规范：`description` 控制在 1024 字符以内，运行时通过当前加载的 `SKILL.md` 绝对路径解析脚本目录，且不硬编码单一客户端内置工具名
7. `git commit + git tag vX.Y.Z`
