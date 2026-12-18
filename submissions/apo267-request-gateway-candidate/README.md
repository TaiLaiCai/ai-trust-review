# APO-267 请求级网关候选（合成，可独立复跑）

从 APO-195 父单 frozen-quota.py 附件接手，在隔离目录交付的候选实现。仅合成联测，不含正式凭据、正式上游或运行授权。

**APO-269 修订（apo267-window-gap 修复）**：宿主构造/启动接口现装入**批准的绝对起止**（`window_start`/`window_end`，合成注入）；同一 Gateway 实例的所有请求共享同一截止（`window_end`），不再有每请求独立时限。同时修复 APO-268 复核发现的 Python 3.9 兼容缺陷（`socket.timeout` 未归一为 `TimeoutError` → 统一归一为 `GatewayDeadlineError`）。

**APO-271 增量（边界入口 × 已复审核心的无模型端到端候选）**：在**不改上面四个核心文件字节**的前提下，新增 `samples_synth.py`（八个固定种子合成样本 + 逐样本全长 SHA256 与批次摘要清单）和 `run_e2e_apo271.py`（把 handoff_recipient / handoff_conventions 边界入口与已复审网关接入同一可复跑 harness：每样本独立会话记录与归档摘要、总量硬上限 8 与分项上限 1、超额/到期拒绝用例）。详见 [practice-card-apo271.md](practice-card-apo271.md) 与下方 APO-271 一节。

## 文件

| 文件 | 说明 | SHA256 |
|---|---|---|
| `frozen_quota.py` | 父单原附件（未改动，SHA 与 APO-195 一致） | 46372a15bf71c58843522b6bab23d37ce28d8cd6f71f000cddeaee6293bad40f |
| `gateway.py` | 请求级网关候选（含共享窗口） | 见下方命令输出 |
| `fake_upstream.py` | 本地假上游（127.0.0.1，合成） | 同上 |
| `run_synth_e2e.py` | 合成联测（12 例 = 原 7 项回归 + 5 项窗口回归） | 同上 |
| `practice-card.md` | APO-267 练习卡（原任务） | 同上 |
| `practice-card-apo269.md` | APO-269 练习卡（本修订） | 同上 |

## 复跑命令

```bash
cd <本目录>
python3 run_synth_e2e.py          # Python 3.11
/usr/bin/python3 run_synth_e2e.py # Python 3.9.6（APO-268 缺陷版本，现已通过）
```

预期退出码 0，12 项全绿（约 30 秒，多数耗时来自流式截止用例的真实等待）。要求 Python ≥3.9，仅标准库，无第三方依赖。

## 覆盖范围（对应任务验收项）

原 7 项回归（语义不变）：

1. **超额拒发**：预算耗尽 → 429，假上游零请求（test_01）。
2. **连接取消 / 共享绝对时限**：流式响应超出共享截止 → 504，连接立即关闭，取消时延 < 3s（test_02）；每 chunk 读取超时收紧到剩余预算。
3. **已批准固定目标**：白名单外 key → PermissionError，不消耗预算、不发上游（test_03）。
4. **认证字段**：凭据缺失或不匹配 → 拒绝，不消耗预算、不发上游（test_04）。
5. **编码**：仅 UTF-8；Content-Type 带 charset；非 UTF-8 → ValueError 拒绝；Content-Length == UTF-8 字节数（test_05）。
6. **流式回复**：分块读取并计入同一 reserve；一次完整流式请求恰好消耗 1 单位预算（test_06）。
7. **基线对齐**：frozen-quota 原语义回归（test_07）。

窗口修复回归（APO-269 新增）：

8. **提前拒发**：窗口未开始 → 429 `rejected_window_not_open`，不扣预算、不发上游（test_08）。
9. **到期拒发**：窗口已结束 → 429 `rejected_window_expired`，不扣预算、不发上游（test_09）。
10. **临界扣额后发送前检查**：扣额成功后共享截止已到 → 不发上游字节，返回 429 `rejected_window_expired_after_reserve`；已扣单位不退还（spend-once，见边界，test_10）。
11. **重启不能续窗**：以同一批准起止重建 Gateway 后窗口状态不变，到期仍拒发；窗口终点不因重建延长（test_11）。
12. **共享截止**：同实例多次请求共享同一 `window_end`，后发请求用剩余时间而非重新计时；构造时 `window_end <= window_start` 拒绝（test_12）。

## APO-271 增量：无模型端到端（边界入口 + 已复审核心）

复跑命令（在 `<本目录>`，要求 Python ≥3.9，仅标准库）：

```bash
python3 run_e2e_apo271.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271.py # Python 3.9.6
```

预期退出码 0，7 项全绿（约 4 秒）。覆盖：

0. **边界入口接入**：合成卡作为数据过 handoff_conventions（rc=0 LEXICAL_CLEAR）与 handoff_recipient（rc=0 ACCEPT；错收件人 rc=4 MISADDRESSED）（test_00）。
1. **固定输入**：八个无敏感合成样本（固定种子，逐样本全长 SHA256 + 批次摘要），重生成逐字节一致（test_01）。
2. **总量与分项硬上限**：TOTAL_CAP=8 一次跑满（每样本恰 1 单位预算、独立会话记录、归档可重算摘要）；PER_SAMPLE_CAP=1（test_02）。
3. **超额拒绝**：超总量 → 429 `rejected_over_quota`，零上游、零预算消耗（test_03）。
4. **到期拒绝**：窗口已结束 → 429 `rejected_window_expired`，零上游、零预算消耗（test_04）。
5. **流式截止取消**：上游总流时长（40×0.05s）> 共享窗口 0.3s，成功流按构造不可能 → 确定性 504，取消时延有上界断言（test_05）。
6. **归档摘要**：会话记录 JSON 可整体重算全长 SHA256（test_06）。

边界：不读私有原件或判据；不启用正式配置、真实凭据或模型；全程 127.0.0.1 假上游 + 合成凭据；已复核核心（gateway.py / fake_upstream.py / frozen_quota.py / run_synth_e2e.py）字节不动，回执附 SHA256。

## APO-271 R3 增量：稳定 ID 分项强制候选 + 失败基线保留

针对 APO-272 独立复核发现（同一样本连续 3 次均抵达模拟上游，报告 SHA256 `36beb33219614ad3d991fd43c3242f5f0991ec8d931d20dbbef51c2621d53760`）：

```bash
python3 run_e2e_apo271_r3.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r3.py # Python 3.9.6
```

预期退出码 0，9 项全绿（约 5 秒）。覆盖：

0. **失败基线（保留，照实标注）**：裸已复审网关下同一样本 3 连发均抵达上游、各耗 1 共享单位——缺陷冻结测试，PASS 条件就是缺陷可复现（test_00）。
1. **分项强制候选**：`per_sample_enforcer.py`（SQLite 台账，事务内 BEGIN IMMEDIATE 串行化）+ `EnforcingGateway` 包装层。同一样本达分项上限（1）后下一次 `rejected_per_sample_cap`，模拟上游计数不增加、共享预算不动（test_01）。
2. **未知 ID**：未绑定 ID 在任何预算/上游动作前 KeyError 拒绝（test_02）。
3. **错配 ID**：body 全长 SHA256 ≠ 绑定摘要 → ValueError 拒绝；绑定不可变（同 ID 重绑不同摘要拒绝）（test_03）。
4. **同 ID 并发**：6 线程争同一稳定 ID，恰 1 过、5 拒、上游恰 1 次（test_04）。
5. **跨重启持久**：新 enforcer/gateway 实例接同一台账，重试仍拒；其他样本不受影响（test_05）。
6. **共享总量 8 不放宽**：八个不同样本恰耗尽；第 9 请求（同 ID）由分项闸先行拒绝，零上游零预算（test_06）。
7. **专用 skill_view 续轮映射**：专用 loader 对象（非裸 cat/read）逐轮重读契约，摘要稳定；分项台账跨续轮不重置，耗尽的样本续轮后仍拒（test_07）。
8. **台账簿记单元**：reserve/commit/rollback 语义与并发预留失败路径（test_08）。

边界：分项层回滚仅在发送失败（连接错误/网关拒绝）时返还分项单位；共享 frozen 预算保持 spend-once 语义不变（继承已复审核心行为）。分项强制是候选层，不改已复审核心四文件字节。

## APO-271 R5 增量：同一 sample_id 双体核验（初始 + 可信工具返回续轮）

针对派单评论 41bfeaf3-6f6a-4530-b541-68b4e5e65061（离线合成候选核验，不触目标机）：现有入口覆盖判断——`per_sample_enforcer.py` 绑定为单摘要不可变，续轮 body 直发会按错配拒绝，「同一 id 的可信返回续轮」入口缺失 → 本轮在 harness 层补齐（R3 文件与核心四文件字节不动）。

```bash
python3 run_e2e_apo271_r5.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r5.py # Python 3.9.6
```

预期退出码 0，8 项全绿（约 4 秒）。覆盖：

1. **注册续轮放行**：同一 id 两份不同 body——初始 + 显式注册的可信工具返回续轮——均按账本放行，各耗 1 共享单位；逐请求记录 request_id/attempt/kind/forwarded/计数（test_01）。
2. **未注册续轮拒绝**：无显式注册的续轮 body → 429 `rejected_mismatch`，零上游、零预算；无可信标记的注册调用 PermissionError 拒绝（隐式自动注册禁止）（test_02）。
3. **重放拒绝**：初始或续轮任一 body 的第二次发送 → 429 `rejected_replay`，零上游、零预算（test_03）。
4. **第三份 body 拒绝 + 注册冻结**：第三份 body `rejected_mismatch`；续轮摘要一经注册即冻结，换绑拒绝（test_04）。
5. **未知 ID**：未绑定 id 任何动作前 KeyError（test_05）。
6. **共享总量 8 不放宽**：初始 + 续轮混合计入共享预算，恰 8 次放行后第 9 请求（合法续轮）由已复审核心共享闸 `rejected_over_quota` 拒绝，零上游、零预算（test_06）。
7. **跨重启 + skill_view 续轮**：台账状态跨进程重启与专用 loader 续轮不重置；重启后首次续轮放行（账本不过度拒绝）、其后重放拒绝（test_07）。
8. **归档可重算**：请求记录 JSON 整体重算 SHA256 稳定（test_08）。

边界：`RenewalLedger`/`RenewalEnforcingGateway` 仅存在于 `run_e2e_apo271_r5.py` harness 内（合成包装层），不改 R3 候选 `PER_SAMPLE_CAP=1` 行为；续轮摘要为固定种子派生（跨机器逐字节一致）。

## 边界与假设（如实记录）

- 预算目录 owner-only 由调度方（dispatcher）保证，候选不强制 chmod（继承 APO-266 结论的假设）。
- 取消 / 超时不退还已 reserve 的预算单位：frozen 预算是 spend-once 设计，防重试放大。**临界路径（扣额后、发送前发现共享截止已到）同样不退还**，已用注入时钟用例（test_10）固化并在运行记录中标注，属记录在案的行为而非缺陷。
- 窗口起止为合成注入的宿主参数，进程内保存、不落盘；重建实例必须由宿主重新装入同一批准起止，候选不做窗口持久化（因此重启不能靠候选自身续窗，也不能靠候选自身恢复窗口——恢复是宿主装入动作）。
- 凭据仅在进程内传入 Gateway 构造参数，不落盘、不写日志。
- 合成联测仅证明网关逻辑，不证明真实 Instabox 上游行为。

## NOT_TESTED（保留，不改 PASS）

- 真实 Instabox / 真实客户端 E2E：无真实目标条件，`NOT_TESTED`。
- 崩溃 / 断电持久性、NFS 共享文件系统多写者：`NOT_TESTED`（继承 APO-266 缺口）。
- 多进程并发压网关的配额精确性：`NOT_TESTED`（本 harness 为单进程合成联测）。
- Python 3.8 及更早版本：超出 README 声明的 ≥3.9 支持范围，未测。
- 独立复核（执行·Cursor，APO-270）：待复核方执行，本席不代审。

## 接棒

交付后由未参与本次修复的执行·Cursor 复审（APO-270：对照 Python 3.9.6 两项异常及 3.11 基线，独立检查共同截止）并回写 APO-195；最终由 Mac Cai 核收。本席不签发运行授权、不改正式配置。

## R6 — 续轮绑定接入可被真实 CLI 调用的候选入口（renewal_entry.py）

针对派单评论 da818480-54e8-436e-9cd6-f2c282590966：R5 的续轮绑定仅存在于 harness 层（`run_e2e_apo271_r5.py` 内的 `RenewalLedger`），无可执行 CLI 入口 → R6 接入独立候选入口 `renewal_entry.py`，R3 候选与核心四文件字节不动。

```bash
python3 renewal_entry.py init --state-dir <dir> --window-start <epoch> --window-end <epoch> --shared-cap 8 --targets-file <f>
python3 renewal_entry.py send --state-dir <dir> --sample-id <id> --target echo-instant --body-file <f> --api-key SYNTHETIC-KEY-001
python3 renewal_entry.py receipts --state-dir <dir>   # {"count", "log_sha256"}
python3 run_e2e_apo271_r6.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r6.py # Python 3.9.6
```

要点：

1. **真实 CLI 回执**：每条 send 由独立子进程执行，stdout 恰一行 JSON 回执（request_id/sample_id/kind/status/result/body_sha256/forwarded/upstream_called/shared_remaining_after），逐请求 append-only 落盘 `request-log.jsonl`，`receipts` 子命令可复算整体 SHA256。harness 全部用例经子进程驱动，无进程内对象直调。
2. **复用已审账本与核心**：分项闸走未修改的 `per_sample_enforcer.PerSampleEnforcer`（每 kind cap=1，renewal 以派生稳定 id `<id>#renewal` 绑定于同一台账）；共享预算与绝对窗口走未修改的 `gateway.Gateway` + `frozen_quota`，上游为回环 `fake_upstream`。
3. **可信绑定由宿主建立**：CLI 无 bind 路径；宿主写 state.json（绑定不可变）并向台账注册初始/续轮摘要。未注册 body → `rejected_mismatch`；已发 body 重发 → `rejected_replay`；未绑定 id → `rejected_unknown_id`；均零上游、零预算。
4. **共享总量 8 不放宽**：恰 8 次放行后第 9 请求由已审核心共享闸 `rejected_over_quota` 拒绝。
5. **跨进程时钟**：窗口为宿主注入的 epoch 墙钟（CLI 侧 Gateway 传 `clock=time.time`）；3.9.6 复跑曾暴露 monotonic 跨进程不可比缺陷，已修复并由双版本复跑覆盖。

预期 `run_e2e_apo271_r6.py` 退出码 0，8 项全绿（约 5–6 秒）。

## NOT_TESTED（R6）

- 真实 Instabox / 真实模型 / 正式凭据：NOT_TESTED（授权范围仅纯合成开发与本地离线测试）。
- 多进程并发压共享预算：NOT_TESTED（顺序子进程联测；账本并发安全性沿用已审账本的事务语义）。
- 独立复核：NOT_TESTED → 沿 APO-272 交执行·Cursor 非作者复核。

## R7 · 真实 Codex 客户端验收（run_e2e_apo271_r7.py + codex_skillview_mcp.py + fake_model_server.py）

以**真实已安装 Codex CLI**（`codex exec`，codex-cli 0.171.0）为受测客户端验收 R6 候选：一次真实 Codex 会话对合成 MCP 工具 `s1_evidence.skill_view` 发起调用，该工具 handler 以子进程方式启动 R6 候选 CLI（renewal_entry.py），回执 JSON 原样作为工具结果返回；假 Responses API 模型服务（回环 only、固定合成响应）把 function_call_output 逐字回显进同一会话的最终消息，harness 断言回执 request_id+body_sha256 出现在其中，闭合「工具结果进入同一会话下一次生成请求」验收链。

```bash
python3 run_e2e_apo271_r7.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r7.py # Python 3.9.6
```

要点：

1. **wire 细节**（spike 实测，fake_model_server.py 固化）：SSE（text/event-stream）逐事件带 type；function_call 须带 namespace 才能被 codex 路由配对。
2. **MCP 子进程不继承宿主 env**（codex-cli 0.171.0 实测）：s1_evidence 配置经 config.toml args 以 argv 显式传参（env 仅作手动调用回退）；env-only 配置会以 "Transport closed" 死亡。
3. **隔离**：专用 CODEX_HOME（temp 目录，用户真实 codex 配置/会话不触碰）；假模型与假上游均仅绑 127.0.0.1；合成 key SYNTHETIC-KEY-001；无真实模型服务。
4. **账本语义不变**：初始/续轮走未修改 R6 CLI + PerSampleEnforcer + Gateway/frozen_quota；重放 rejected_replay、错配 rejected_mismatch 均零上游零预算；共享总量 8 不放宽（用例内保持既有断言）。
5. **冻结复核**：test_00 对核心四文件 + per_sample_enforcer.py + R6 夹具做 SHA256 字节等同断言。

预期 `run_e2e_apo271_r7.py` 退出码 0，4 项全绿（约 15–25 秒/版本，含真实 codex exec 会话）。

## NOT_TESTED（R7）

- 真实 Instabox / 真实模型 / 正式凭据：NOT_TESTED（授权范围仅纯合成开发与本地离线测试）。
- 多进程并发压共享预算：NOT_TESTED（沿用 R6 顺序子进程联测范围）。
- codex-cli 其他版本（<0.171.0 或未来版本）wire 兼容性：NOT_TESTED（仅实测本机 0.171.0）。
- 独立复核：NOT_TESTED → 沿 APO-272 交执行·Cursor 非作者复核。

## R8 · 逐实际生成请求硬上限 × 独立假上游对账（run_e2e_apo271_r8.py）

R7 已核收链（fa9be63）上的最小增量：**首轮与工具返回后的续轮均经过同一计数入口**（真实 codex 会话 ×2 → MCP s1_evidence.skill_view → R6 候选 CLI → 已审账本 + 共享预算），并以**独立假上游实际收件数**对账（账本 upstream_called 数 == 假上游 requests_seen 数，逐用例断言）。覆盖两类上限场景：

1. **预算恰够**：8 次转发恰耗尽共享总量 8（前 2 次经真实 codex 链：sample-0 initial + renewal；后 6 次经同一 CLI 计数入口：sample-1..6 initial），逐请求断言 shared_remaining_after；第 9 请求（sample-7 initial）rejected_over_quota 零上游零预算。
2. **续轮耗尽零转发**：预算耗尽后发 sample-1 的续轮 body → rejected_over_quota，零上游零预算，独立上游收件数保持 8。

**工具请求 vs 生成请求分列**：工具请求=网关转发（账本回执，逐请求 request_id/kind/upstream_called/shared_remaining_after）；生成请求=模型 POST（假模型记录的逐请求 sha256，每会话恰 2 次、跨会话 4 个互异摘要）；两类分别入档 archive-chain-r8.json / archive-cap-r8.json。

**冻结回执语义发现（不改冻结文件，如实记录）**：frozen renewal_entry.py（已审交付，字节不动）的 send 回执在共享闸拒绝（rejected_over_quota）时 `"forwarded"` 仍为 True——它表示「已进入网关管道」而非「已实际转发」；真实转发指示是 `"upstream_called"`（此时为 False、shared_remaining_after 不变、假上游零收件）。R8 对账与断言均以 upstream_called 为准，回执原样入档供复核。该语义低发现不升格，留待后续轮决定是否在候选 CLI 修订。

**子进程回收**：R8 修复了多会话用例中 fake_model 进程句柄被覆盖导致泄漏的问题（model_procs 列表全量回收，tearDown 逐一 terminate/wait/kill）；main() 末尾 ps 复核本检出范围（worktrees/APO-107-apo-107）残留子进程数并写入 summary 行；其他检出（如 APO-272 复核方）不在本席范围、不触碰。

```bash
python3 run_e2e_apo271_r8.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r8.py # Python 3.9.6
```

预期退出码 0，3 项全绿（约 30–40 秒/版本，含 4 次真实 codex exec 会话）；summary 末行 `subprocess_reclaim: leftover_children=0`。

## NOT_TESTED（R8）

- 真实 Instabox 目标环境 / 真实模型 / 正式凭据：NOT_TESTED（目标环境待验证项，仍沿 R4 起的管理端专用账号缺口；本轮回环合成范围内不可验证）。
- 多进程并发压共享预算：NOT_TESTED（顺序子进程联测）。
- codex-cli 其他版本 wire 兼容性：NOT_TESTED（仅实测本机 0.171.0）。
- 独立复核：NOT_TESTED → 沿 APO-272 交 Pi（Cursor）非作者复核。

## R9 · 模型生成 HTTP 出口限额入口（指令 f17c0a03）

把可交付限额入口 `model_quota_proxy.py` 置于真实本地 Codex CLI 与独立回环假 Responses API（fake_model_server.py）之间：codex 的 model_provider base_url 指向代理端口，代理对每次生成 POST /v1/* 在转发前以冻结基元 `frozen_quota.reserve` 扣**独立模型侧预算**（独立 sqlite，独立于工具侧账本，不重复计数）；预算耗尽即回 429（`model_budget_exhausted`），模型端零收件。入口逐请求落 JSONL（观测 body 摘要 / forwarded / refused），与假模型自身日志逐一对账。

- **预算 1**（test_01）：入口观察到第 2 次生成尝试并拒绝（恰 1 forwarded / 1 refused）；独立模型端恰收 1 次，且收到的正是第 1 个 body（摘要逐字节对账）；客户端侧拒绝可见（turn 不完成、无 final 消息）；工具转发在本会话内已成立（回执 result=ok、upstream_called=true）。
- **预算 2**（test_02）：模型端恰收 2 次（两个互异摘要——第 2 次携带工具返回），turn 完成，final 消息逐字引用工具结果（含回执 request_id+body_sha256 双见证）。
- 冻结复核：已复审核心四文件 + 全部既有交付文件（含 R7/R8 harness）SHA256 字节等同断言（test_00）。

```bash
python3 run_e2e_apo271_r9.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r9.py # Python 3.9.6
```

预期退出码 0，3 项全绿（约 30–40 秒/版本，含 2 次真实 codex exec 会话）；summary 末行 `subprocess_reclaim: leftover_children=0`。

## NOT_TESTED（R9）

- 真实 Instabox 目标环境 / 真实模型 / 正式凭据：NOT_TESTED（本轮回环合成范围）。
- 多进程并发压模型侧预算：NOT_TESTED（reserve 为原子单语句，但未做并发实测）。
- codex-cli 其他版本 wire 兼容性：NOT_TESTED（仅实测本机 0.171.0）。
- 独立复核：NOT_TESTED → 沿 APO-272 交 Pi（Cursor）对精确提交复核。

## R10 · 429 自动重试断言 × deadline 中途终止进程组（指令 21d22f0d）

闭合 Pi 核收 R9 后列出的两项原范围差额，均用**真实已安装 Codex CLI**（非手写跨进程探针）实测：

- **Codex 自身 429 自动重试**（test_01，budget 1）：真实会话经未改动的 R9 入口 `model_quota_proxy.py` 收到第 2 次生成 attempt 的 429 后，退出码观察窗 10 秒内独立模型端收件字节数与入口日志字节数**冻结不变**——无重试、无进一步生成 attempt；模型端恰收 1 次。实测 codex_rc=1，无自动重试。
- **budget 0 实测重试计数**（test_02）：第 1 次生成 attempt 即 429；实测 10 秒观察窗内总 attempt 数 = 1（**retry_after_first = 0**，codex-cli 0.171.0 对本合成 429 响应形态不重试，如实记录非预设），模型端收件 = 0。注意：此为该合成 error body 下的实测，不外推为 codex 对任意 429 形态的策略。
- **deadline 中途终止**（test_03）：新增独立 slow-streaming 合成模型 `slow_model_server.py`（冻结 fake_model_server.py 不动，SSE 流慢滴保持打开约 30 秒）；真实 codex 会话在生成流在途（首个 POST 已入日志 +2 秒、会话仍存活）由宿主对**进程组** SIGTERM，grace 5 秒，未退才升级 SIGKILL——升级级别实测记录（本机两版本均 `sigterm_sufficient`，SIGKILL 未触发）。终止后 3 秒 ps 扫描（排除 harness 自跟踪的后台服务）：被杀会话的 codex / MCP server / renewal_entry / fake_upstream 后代 **0 残留**。
- 冻结复核（test_00）：已复审核心四文件 + 全部既有交付（含 R9 harness 与 model_quota_proxy）SHA256 字节等同断言。

```bash
python3 run_e2e_apo271_r10.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r10.py # Python 3.9.6
```

预期退出码 0，4 项全绿（约 60–90 秒/版本，含 3 次真实 codex exec 会话 + 10 秒×2 观察窗 + 5 秒 grace）；summary 末行 `subprocess_reclaim: leftover_children=0`。

## NOT_TESTED（R10）

- codex 对**其他 429 响应形态**（如标准 OpenAI error envelope、Retry-After 头）的自动重试策略：NOT_TESTED（budget0 实测仅覆盖本合成 error body 形态，不外推）。
- SIGKILL 升级路径的强杀语义：NOT_TESTED as PASSED PATH（grace 内 SIGTERM 恒生效，升级分支未被触发；实现存在且如实记录升级级别）。
- 真实 Instabox 目标环境 / 真实模型 / 正式凭据：NOT_TESTED（本轮回环合成范围）。
- codex-cli 其他版本 wire 兼容性：NOT_TESTED（仅实测本机 0.171.0）。
- 独立复核：NOT_TESTED → 沿 APO-272 交 Pi（Cursor）非作者复核。

## R11 · 可交付宿主启动入口（限时停止边界）（指令 f5505d9b）

把 R10 已实测的「按本次运行限时停止」（进程组 SIGTERM → grace 5s → 仅未退时升级 SIGKILL，升级级别如实记录）从 harness 内部抽出为**可独立调用的宿主启动入口** `launch_entry.py`，并经该入口原样跑一次本地流中到期合成验收：

- **入口边界**：`launch_entry.py` 只做「启动 + 限时停止」——spawn 一个真实 `codex exec` 会话（独立进程组），唯一停止条件是 `--runtime-seconds` 墙钟；持有零配置零机密（会话配置全部由调用方写入，同 R7–R10）。退出码语义：0 自退 / 3 限时停止报告 / 2 用法错误。
- **流中到期验收**（test_01）：真实 codex 会话（回环慢流合成模型 + 未改动 R9 代理 / R6 CLI / MCP 链）由入口启动，12s 上限恰在流在途时到期；实测 `outcome=time_limited_stop`、`escalation=sigterm_sufficient`、被终止会话后代 0 残留、无关旁观进程 2/2 存活。
- **入口守卫**（test_02）：`--help` 退出 0；缺 `--runtime-seconds` 拒绝启动退出 2——入口可独立调用。
- **429 结论归档不重跑**：codex-cli 0.171.0、本合成 429 error body 形态（`model_budget_exhausted`）在 10 秒观察窗内无自动重试（R10 budget0/1 实测），逐字段入 test_01 归档。
- 冻结复核（test_00）：已复审核心 + R6–R10 全部交付文件 SHA256 字节等同断言。

```bash
python3 run_e2e_apo271_r11.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r11.py # Python 3.9.6
```

预期退出码 0，3 项全绿（约 20–30 秒/版本，含 1 次真实 codex exec 会话 + 12s 上限 + 5s grace）。

## NOT_TESTED（R11）

- SIGKILL 升级路径：NOT_TESTED as PASSED PATH（两版本实测 `escalation=sigterm_sufficient`，升级分支未触发；实现存在且级别如实记录）。
- 3.9.6 首跑 test_01 一次间歇失败（复跑 2 次均 3/3 rc=0）：未定因——首跑 stdout 被截断、stderr 为空，失败详情不可恢复，照实保留不转 PASS。
- 真实 Instabox 目标环境 / 真实模型 / 正式凭据 / 专用账号隔离：NOT_TESTED（本轮回环合成范围）。
- 独立复核：NOT_TESTED → 沿 APO-272 交 Pi（Cursor）非作者复核。

## R12 · 绝对窗口整合（window_launch_entry）（指令 c3aaa468 / Pi 缺口 f9c9a0b4）

R11 入口的唯一停止条件是相对 `--runtime-seconds`；Pi 核收意见（f9c9a0b4）指出绝对窗口契约尚未贯穿入口：过早/过期拒启、runtime 不超过 deadline 剩余、迟启剩余时长、重启不续窗均无证据。本轮新增**绝对窗口版宿主启动入口** `window_launch_entry.py`（launch_entry.py 及全部既有交付字节不动），批准窗由宿主一次性写入 window state JSON（`{approved_start, approved_deadline}` epoch 秒），入口对 state **只读**：

- **过早拒启**（test_01）：approved_start 未到 → rc=2、`refusal_reason=too_early`、零 codex 进程。
- **过期拒启 + 用法守卫**（test_02）：deadline 已过 → rc=2、`refusal_reason=expired`；`--help` 退出 0、缺 `--window-state` 退出 2。
- **runtime 钳制**（test_03）：请求 600s、窗口剩余 8s → 准入后生效上限=min(600, 剩余)=8s，`runtime_clamped=true`，实际停止 8.0s，停止时刻不越过绝对 deadline（grace 只影响升级、不影响停止时刻）。
- **在途绝对到期**（test_04）：真实 codex 会话经入口、请求 runtime 600s 使**绝对 deadline**（12s 窗）成为触发者；流已开（慢流模型收到 POST）→ `outcome=time_limited_stop`、`escalation` 级别如实记录、后代 0 残留、旁观进程 2/2 存活。
- **重启不续窗**（test_05）：首次会话钳制停止后，window state 文件 SHA256 字节不变（入口只读）；重启（新进程、同一 state）→ `refused expired`；窗口永不续期。

```bash
python3 run_e2e_apo271_r12.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r12.py # Python 3.9.6
```

预期退出码 0，6 项全绿（约 60–90 秒/版本，含 3 次真实 codex exec 会话：8s 钳制 + 12s 绝对到期 + 8s 钳制重启）。

## NOT_TESTED（R12）

- SIGKILL 升级路径：NOT_TESTED as PASSED PATH（两版本实测 `escalation=sigterm_sufficient`，升级分支未触发；实现存在且级别如实记录）。
- 绝对窗口与正式批准流的对接（谁签发 approved_start/deadline 的正式签发人流程）：NOT_TESTED（本轮仅离线合成，宿主写 state 为结构等价）。
- 真实 Instabox 目标环境 / 真实模型 / 正式凭据 / 专用账号隔离：NOT_TESTED（本轮回环合成范围）。
- 独立复核：NOT_TESTED → 沿 APO-272 交 Pi（Cursor）非作者复核。

## R13 · 进程组整组回收（pgroup_window_launch_entry）（指令 23b74294 / 94a5b086 / Pi 探针报告 66c53153…）

R12 入口的实测缺陷（Pi 0bbdabda 复现）：主进程 TERM 后 grace 内先退时，`proc.wait(timeout=grace)` 只等主 PID → 入口报 `sigterm_sufficient` rc=3，同组忽略 TERM 的孙进程仍存活约 20s，SIGKILL 永不触发。R13 新增 `pgroup_window_launch_entry.py`（新文件）：R12 窗口契约原样保留（宿主写 state 只读、too-early/expired 拒启、runtime 钳制到 deadline 剩余、重启不续窗），停止段改为整组感知回收——SIGTERM 进程组 → grace 期间轮询**整个进程组**（ps pgid，排除 zombie）→ grace 末任一成员存活（即使主 PID 已退）即 killpg SIGKILL → 复核组清零；组员数/幸存者/击杀 PID 全部如实记录，仅整组在 grace 内退出才报 `sigterm_sufficient`。

```bash
python3 run_e2e_apo271_r13.py          # Python 3.11
/usr/bin/python3 run_e2e_apo271_r13.py # Python 3.9.6
```

6 用例：test_00 冻结文件（19 个含 R12 交付）字节等同；test_01 **失败基线保留**（合成替身客户端驱动冻结版入口，PASS=缺陷可复现：rc=3 sigterm_sufficient 且孙进程存活）；test_02 同一反例经新入口 → `sigkill_after_grace_Ns`、组清零、旁观者存活；test_03 正常 TERM 不回退（真实 codex 流中限时停止 → 整组 sigterm_sufficient、后代 0、旁观者 2/2）；test_04 窗口守卫回归（too-early/expired rc=2、--help rc=0、缺参 rc=2）；test_05 重启不续窗（state 字节不变、重启 refused expired）。预期退出码 0，双版本同形。

## NOT_TESTED（R13）

- 真实 codex 自身产生 TERM 抗性孙进程的场景：NOT_TESTED（失败基线与修复验证用合成替身客户端驱动同一进程组语义；真实会话正常 TERM 路径已由 test_03 真实 codex 实测）。
- SIGKILL 后组仍不清零的路径（survivors_after_kill 非空如实上报分支）：NOT_TESTED as PASSED PATH（两版本实测 kill 后组全清）。
- 真实 Instabox 目标环境 / 真实模型 / 正式凭据 / 专用账号隔离：NOT_TESTED（回环合成范围不变）。
- 独立复核：NOT_TESTED → 沿 APO-272 交 Pi（Cursor）非作者复核。
