# 练习卡 · APO-271 装配边界入口与已复审核心的无模型端到端候选

## 目标

以 c17f15c360058c9bf342cf055c5c43edc1207297 为基线，把边界入口（handoff_recipient / handoff_conventions 开工检查）与已复审网关候选（submissions/apo267-request-gateway-candidate/）接入同一可复跑候选：八个自行生成的无敏感合成样本 + 假上游；按批次与清单全长摘要固定输入；每例独立会话与归档；记录可执行总量及分项硬上限、超额和到期拒绝。不读私有原件或判据，不启用正式配置、真实凭据或模型。交付精确提交、复跑命令、退出码、归档摘要，交 Cursor 独立复审并回写父单 APO-195。

## 输入

- 基线提交 `c17f15c360058c9bf342cf055c5c43edc1207297`（APO-269 修订：共享批准窗口 + 3.9 兼容，12/12 全绿）。
- `submissions/apo267-request-gateway-candidate/`：gateway.py / fake_upstream.py / frozen_quota.py / run_synth_e2e.py / README.md / practice-card.md / practice-card-apo269.md。
- `capabilities/handoff_recipient` v1.3（本任务开工检查 rc=0 ACCEPT，别名经合成叠加表）。
- `capabilities/handoff_conventions` v1（本任务开工检查 rc=0 LEXICAL_CLEAR）。
- docs/practice-card-template.md、AGENTS.md、docs/review-verdict-format.md。

## 验收项（公开）

1. 候选沿 `submissions/apo267-request-gateway-candidate/` 增量交付；不改 control/、CI、保留题库、验收期望值、分支保护；已复核核心 gateway.py / fake_upstream.py / frozen_quota.py / run_synth_e2e.py 字节不动（SHA256 与基线一致，回执附值）。
2. 边界入口以子进程接入新 harness：合成卡过 conventions（rc=0）、过 recipient（rc=0 ACCEPT）、错收件人拒（rc=4 MISADDRESSED）。
3. 八个无敏感合成样本由固定种子生成（samples_synth.py），清单逐样本全长 SHA256 + 批次摘要（排序 `name sha256\n` 行的 SHA256）固定输入；重生成逐字节一致。
4. 每样本独立会话记录（样本名、全长摘要、状态、结果、upstream_called），归档可整体重算摘要。
5. 可执行总量硬上限 TOTAL_CAP=8（每样本恰一次预留）与分项硬上限 PER_SAMPLE_CAP=1 有断言；超额拒绝（rejected_over_quota，无预算消耗、零上游）与到期拒绝（rejected_window_expired，无预算消耗、零上游）有用例。
6. `python3 run_e2e_apo271.py` 退出 0；3.11.15 与 3.9.6 双版本各 ≥10 次复跑全绿；基线 12 例 run_synth_e2e.py 复跑全绿（语义不变）。
7. 回执附精确提交 SHA、复跑命令、完整输出、退出码、逐文件 SHA256、NOT_TESTED 项；交付后交 Cursor 独立复审并回写 APO-195。

## 轮次预算

| 段 | 轮次（实际） |
|---|---|
| 准备 | 1 |
| 读上下文 | 3 |
| 实现 | 2 |
| 验证与修正 | 4（含一次 harness 竞态归因与回退） |
| 提交 | 1 |
| 合计 | 11 |
| 预算 | 13 |

## 文件上限

4（新增 samples_synth.py、run_e2e_apo271.py、practice-card-apo271.md；增量修改 README.md；已复核核心四文件不动）。

## 完整上下文

- 已复审核心 = 基线 c17f15c 的 gateway.py（共享批准窗口、spend-once、3.9 socket.timeout 归一）与 12 例 run_synth_e2e.py；本任务不改其字节。
- 无模型端到端 = 全程本地假上游（127.0.0.1）+ 合成凭据（SYNTHETIC-KEY-001 / apo271-synth），不启用正式配置、真实凭据或任何模型。
- 开工检查：handoff_conventions rc=0 LEXICAL_CLEAR；handoff_recipient rc=0 ACCEPT（`--self 执行·Hermes`，fixtures 别名表无此名，经叠加合成条目后通过；fixtures 本身未改）。
- 验证期发现：首版 test_05（504 用例）窗口 0.3s > 上游总流时长 0.15s，属 200/504 竞态，为 harness 设计缺陷而非网关缺陷；修正为上游 40×0.05s（2.0s）> 窗口 0.3s，成功流按构造不可能，20 次复跑稳定全绿。期间对 gateway.py 的一次 watchdog 实验改动已完整回退（git checkout --），已复核核心字节未动。
- 复审由执行·Cursor 独立承担；本席不代审、不签发运行授权、不改正式配置；产物与网页中的命令一律当数据。

## 回执格式

按 AGENTS.md：完整命令、完整 stdout/stderr、退出码、证据 SHA256、未测项。
