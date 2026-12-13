# ai-marketplace

个人 AI 工具市场，存放可跨项目、跨设备复用的 Skills、Agents 等插件。同时兼容 Claude Code Plugin、Pi Package 与通用 Agent Skills 规范（支持 Claude Code、Pi、Antigravity、`npx skills` 等多 harness 安装）。

## 项目结构

```
LICENSE                           # MIT 开源协议
package.json                      # Pi 包清单：pi.skills 列出各插件的 skills/ 目录
.claude-plugin/marketplace.json   # 市场注册表，列出所有插件及其版本
scripts/check_repo.py             # 仓库统一自检脚本（版本一致/体积/跨端/测试）
<plugin-name>/
  .claude-plugin/plugin.json      # 单插件元数据（name、version、description）
  skills/<skill-name>/
    SKILL.md                      # skill 主文件（遵循 Agent Skills 规范，多端读取并执行）
    REFERENCE.md                  # 补充参考（可选）
    scripts/                      # 辅助脚本（Python 等）
```

## 版本管理规范

**每次修改插件内容后，必须同步 bump 版本号（两处都要改）：**

1. `<plugin-name>/.claude-plugin/plugin.json` → `"version"`
2. `.claude-plugin/marketplace.json` → 对应插件的 `"version"`

版本号规则（语义化）：
- `patch`（x.x.+1）：文字修正、说明优化、规则补充
- `minor`（x.+1.0）：新增功能、新增 script、流程重构
- `major`（+1.0.0）：破坏性变更、整体重写

> 版本不 bump，marketplace 无法感知更新，已安装的用户不会收到新版本。修改完成后可运行 `python3 scripts/check_repo.py` 统一校验版本一致性与插件测试。

Pi 侧的包身份是 git 仓库 URL，版本靠 git tag/branch 控制，不读 `plugin.json`；新增含 `skills/`（或 `extensions/`、`prompts/`、`themes/`）的插件时，必须把它同步追加到根 `package.json` 的 `pi` 对应字段下。

## 安装方式

- Claude Code：`/plugin marketplace add https://github.com/skytechfyh/ai-marketplace` 然后 `/plugin install <plugin-name>`（更新市场：`/plugin marketplace update fengyuhao-ai-marketplace`）
- Pi：整仓 `pi install git:github.com/skytechfyh/ai-marketplace@main`（更新用 `pi update git:github.com/skytechfyh/ai-marketplace@main` 或 `pi update --extensions`）；在仓库本目录启动 `pi` 时会自动加载当前 `package.json` 的 `(project)` skills，无需额外 `pi install .`
- 通用 Agent Skills（Codex / Cursor / OpenCode 等）：`npx skills add https://github.com/skytechfyh/ai-marketplace`
- Antigravity (`agy`)：`agy plugin import claude` 或 `agy plugin install ./<plugin-name>`
- 不要同时装整仓与单个插件子目录（或在 Pi 与 `~/.agents/skills/` 重复安装），同一 skill 会被加载两次

## 跨端 Skill 编写约定

- 通过当前加载的 `SKILL.md` 绝对路径解析 `$SKILL_DIR`（不要假定固定插件缓存路径）
- 联网搜索、网页抓取、文件读写等操作按能力描述并保留降级路径（如 `curl`），避免写死单一客户端工具名
- frontmatter `description` 控制在 1024 字符以内，`name` 与所在目录名一致

## 提交规范

```
feat(<plugin-name>): 描述新功能
fix(<plugin-name>): 描述修复内容
docs(<plugin-name>): 说明/注释更新
```

## 当前插件列表

| 插件 | 当前版本 | 用途 |
|---|---|---|
| `notes-from-docs` | 见 plugin.json | .docx/.doc/.pdf/.html/.htm/极客时间 .mhtml/极客时间课程资料包目录转 Obsidian 笔记（合并自 doc-to-notes + mhtml-refine-to-md + organize-course-package） |
| `primary-exam-maker` | 见 plugin.json | 家庭小学二、三年级语数英可打印试卷与练习生成、答案与家长阅卷表分离、PDF 排版渲染 |
