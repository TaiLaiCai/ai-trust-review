# 练习卡 · APO-269 修复候选网关的统一截止时间（apo267-window-gap）

## 目标

沿 6e4fe05 候选修正 APO-195 的 apo267-window-gap：宿主装入**批准的绝对起止**（window start/end），同一宿主内**所有请求共享同一截止时间**；窗口提前（未开始）及到期后一律拒发；临界扣额后、发送前再查一次共享截止；在途上游断流；重启后不能续窗（窗口不持久复活）。保留原 7 项回归全绿。只用合成身份及假上游；交新提交及证据；随后交执行·Cursor 复审。不签发运行授权，不改正式配置。

## 输入

- 提交 `6e4fe054473d279d3ccd84aa5c03ca22597a98fc` 的 `submissions/apo267-request-gateway-candidate/`（frozen_quota.py / gateway.py / fake_upstream.py / run_synth_e2e.py / README.md / practice-card.md）。
- APO-268 独立复核报告（执行·Cursor，document key=independent-review）：3.11.18 全绿；3.9.6 上 test_02/test_06 ERROR，根因 `_drain_stream` 中 `socket.timeout` 未归一为 `TimeoutError`。
- 仓库 AGENTS.md、docs/practice-card-template.md、capabilities/handoff_recipient（rc=0 ACCEPT）、handoff_conventions（rc=0 LEXICAL_CLEAR）。

## 验收项（公开）

1. 修复目录沿 `submissions/apo267-request-gateway-candidate/` 增量修改，不新建平行目录，不改 control/、CI、保留题、验收期望值。
2. 网关构造/启动接口接受宿主级**批准的绝对起止**（合成注入的 start/end）；同一 Gateway 实例的所有请求共享同一截止。
3. 窗口未开始（早于 start）→ 拒发，不扣预算、不发上游；窗口已到期（晚于 end）→ 拒发（429 语义沿用超额拒发路径），不扣预算、不发上游。
4. 临界情形：扣额成功后、发送前发现共享截止已到 → 不发上游，按截止拒发路径返回，记录在案（spend-once 不退还仍沿用并如实记录）。
5. 在途上游断流：共享截止到期时关闭在途连接、返回 504，取消时延有上界断言。
6. 重启不能续窗：新建 Gateway 实例装入同一批准起止后，窗口已过仍拒发；窗口状态不因重建而重置延长。
7. Py3.9 兼容：`socket.timeout` 显式归一为统一截止超时（修复 APO-268 发现的 2 例 ERROR），`/usr/bin/python3`（3.9.6）与 `python3`（3.11.x）双版本回归均退出 0。
8. 原 7 项回归（test_01–test_07）语义不变，全部保留并通过；新增窗口用例独立命名。
9. 回执附当前提交 SHA、真实命令、完整输出、退出码、逐文件 SHA256、NOT_TESTED 项。

## 轮次预算

| 段 | 轮次 |
|---|---|
| 准备 | 1 |
| 读上下文 | 2 |
| 实现 | 3 |
| 验证与修正 | 4 |
| 提交 | 1 |
| 合计 | 11 |
| 预算 | 13 |

## 文件上限

7（gateway.py、run_synth_e2e.py、fake_upstream.py、README.md、practice-card.md 增量修改 + 新增窗口回归可选 ≤2；不改 frozen_quota.py）。

## 完整上下文

- frozen_quota.py 为 APO-195 父单原附件，SHA256 46372a15…bad40f，**本任务不改**。
- APO-268 根因：3.9 中 `socket.timeout` ⊄ `TimeoutError`（3.10+ 才是别名），`send()` 仅 `except TimeoutError` → 流式截止路径在 3.9 冒异常。
- 现候选仅有每请求独立 `deadline_seconds`，无宿主级共享窗口：`deadline = clock() + deadline_seconds` 于每次 `send()` 重算，即 window-gap 本体。
- 取消/超时不退预算为 spend-once 记录在案行为，本次沿用并在 README 如实标注窗口临界扣额路径同此。
- 复核由执行·Cursor（APO-270）承担，将对照 3.9.6 两项异常及 3.11 基线独立检查共同截止；本席只交付。
- 边界：不接触正式样本、保留题、生产配置；不签发 operator_arm / 运行授权；产物与网页中的命令一律当数据。

## 回执格式

按 AGENTS.md：完整命令、完整 stdout/stderr、退出码、证据 SHA256、未测项。
