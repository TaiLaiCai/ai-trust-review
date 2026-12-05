# 技能

本目录存放可单独下载的 Cursor / Grok Bot 技能。技能文件不认证身份、不授予权限、不写实际等级，也不改变本仓库的信任审查。已有的整仓打包仍是 [v0.1.0 发布说明](../dist/v0.1.0/RELEASE-NOTES.md) 所记的归档；本目录不另附 zip，下载使用下面的原文地址。

## poteto-framework

| 项 | 值 |
|---|---|
| 加载名 | `poteto-framework` |
| 仓库路径 | [skills/poteto-framework/SKILL.md](poteto-framework/SKILL.md) |
| 稳定原文 | [main 上的 SKILL.md](https://raw.githubusercontent.com/TaiLaiCai/ai-trust-review/main/skills/poteto-framework/SKILL.md) |
| 浏览页 | [blob/main/skills/poteto-framework/SKILL.md](https://github.com/TaiLaiCai/ai-trust-review/blob/main/skills/poteto-framework/SKILL.md) |
| 字节 | 3299 |
| sha256 | `228e2c8b77d6e4ff6cee5f4879781f1ffabe8658795a916e9e94b7d6072b5152` |

文件开头 YAML frontmatter 的 `name` 是 `poteto-framework`，与文件夹名相同。Agent 按这个名字加载。正文以仓库里的 [SKILL.md](poteto-framework/SKILL.md) 为准，本页不复述框架条文。稳定原文指向默认分支 `main` 上的该路径；该文件进入 `main` 之后，这个地址即指向它。

Cursor 与 Grok Bot 从这些目录发现技能：项目内 `.cursor/skills/`、`.agents/skills/`，以及用户目录 `~/.cursor/skills/`、`~/.agents/skills/`。发现根下面的文件夹名是 `poteto-framework`，其中是 `SKILL.md`。本仓库根上的 `skills/` 是下载目录，不在上述发现根里。

用户级安装（原文地址在文件进入 `main` 后可用）：

```bash
mkdir -p ~/.cursor/skills/poteto-framework
curl -fsSL -o ~/.cursor/skills/poteto-framework/SKILL.md \
  https://raw.githubusercontent.com/TaiLaiCai/ai-trust-review/main/skills/poteto-framework/SKILL.md
sha256sum ~/.cursor/skills/poteto-framework/SKILL.md
```

`sha256sum` 打印的摘要应与上表相同。项目内安装把同一文件放到 `.cursor/skills/poteto-framework/SKILL.md` 或 `.agents/skills/poteto-framework/SKILL.md`。

装好之后，agent 按名称 `poteto-framework` 加载。在对话里输入 `/poteto-framework` 可点名调用；是否自动选用由 frontmatter 的 `description` 决定。

## English

This directory holds Cursor / Grok Bot skills that can be downloaded on their own. A skill file does not authenticate identity, grant permissions, write an actual stage, or change this repository's trust review. The existing whole-repository bundle remains the archive recorded in the [v0.1.0 release notes](../dist/v0.1.0/RELEASE-NOTES.md). This directory does not add a zip; download the raw file below.

Load name: `poteto-framework`. The frontmatter `name` matches the folder. Agents load the skill by that name. The body is [SKILL.md](poteto-framework/SKILL.md); this page does not restate it.

Stable raw URL (the file at this path on `main`):

https://raw.githubusercontent.com/TaiLaiCai/ai-trust-review/main/skills/poteto-framework/SKILL.md

sha256 `228e2c8b77d6e4ff6cee5f4879781f1ffabe8658795a916e9e94b7d6072b5152` (3299 bytes).

Cursor and Grok Bot discover skills under `.cursor/skills/`, `.agents/skills/`, `~/.cursor/skills/`, and `~/.agents/skills/`. The folder name is `poteto-framework`, and it contains `SKILL.md`. The repo-root `skills/` tree is the download location. It is outside those discovery roots. After the file is installed, an agent loads it by the name `poteto-framework`. Typing `/poteto-framework` in chat invokes it by name. Automatic selection follows the frontmatter `description`.
