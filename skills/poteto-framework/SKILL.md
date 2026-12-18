---
name: poteto-framework
description: >-
  写、改、审查或合并代码（含 agent 自动合成的 PR）时使用：按 poteto/pstack 框架做工程决定——先深后快、合并前独立检查、CI
  绿不是判决、作者不等于 verifier。
---
# poteto 编程框架

本技能是 Lauren Tan（@poteto）公开的 pstack 工程决定框架：先建立可验证信任，再谈吞吐。它不是 pstack 插件的替代。若已安装 pstack，先加载 `poteto-mode`（由它路由 playbook），需要时再加载 `setup-pstack`、验证与形式化相关技能；不要手排一长串技能清单。

## 1. 开工前

- 把目标和验收条件写进第一条指令或任务说明，写到可判定「完成 / 未完成」。
- 没有可验证的信任（根因清楚、检查可复现、真实产物能跑），不要并行扩 agent。先做深，再求快。
- 目标是最大影响、最少代码，不是最大改动量。不要默认下「最小 / 最快改」指令：那会让坏模式被后续 agent 复制；该做更侵入的正确修复时就做。

## 2. 交付形态

- 按可验证的小单元交付：小 PR、每次有检查的结尾、自底向上合并。
- 用 git `patch-id`（或等同补丁指纹）判断旧的验证判决是否仍覆盖当前补丁；补丁变了就要重验变化部分。
- 同一类错误第二次出现：写成 lint、类型、测试或形式化规格，而不是再加一段散文指令。
- 面向 agent 的无结构长文是负债。可执行检查加盲测仍有用的散文才保留。

## 3. 证明，不要自评

- **Prove It Works**：对着真实产物跑——真命令、真 UI、真回放。「编译通过」或「CI 绿」不是证据，更不是合并许可。
- 写代码的作者 agent 的自评不算判决。合并前必须由**未写过该补丁**的独立 verifier 在真实表面上跑通（需要时再加形式化检查）。
- 把 token 花在 empirical + formal 上。对抗式空转审查优先不做。

## 4. 开 PR 到合并

1. **开 PR**：小而有序的 commit，描述里放证据；尽早开，让检查与评论并行。
2. **看护**：顺序处理冲突 → review 线程 → CI。不要 rebase，不要 force-push。默认停在 merge-ready，除非当前任务明确要求合并。
3. **落地**：每个 PR 用独立 verifier。只合并自底向上、连续已判决的段。自动合成时：一 PR 一 owner，在 code-ready head 上做 live 证明。**仅 CI 绿或 bot 点赞，绝不授权合并。**

关于「不用 CI」：侧项目可以完全不用传统 CI，改由 agent 在合并前跑检查。pstack 正式 Shipping / Autopilot 仍会看 CI，但 CI 只是输入，不是判决。工作流主干是「合成前独立检查」，不是「永远关掉 CI」。不要把「直合 main」当成默认团队规范。

## 5. 相关技能（有则加载）

- 认真任务：`poteto-mode`（高阶路由）；首次配置：`setup-pstack`
- 实证：`create-verification-skill`、`principle-prove-it-works`；形式化：`create-formal-verification-skill`、`statechart`
- 重复出错：`correct`；砍无效散文：`no-prose`；从自己的实践长出个人 mode：`automate-me`

没有可用的实证（以及必要时的形式化）验证技能时，不要启用自动合并。
