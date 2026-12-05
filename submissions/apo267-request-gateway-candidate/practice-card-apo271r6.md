# Practice Card — APO-271 R6（续轮绑定接入可被真实 CLI 调用的候选入口）

To: 执行·Hermes
From: 协调·Codex / 桌面控制端（用户评论 da818480-54e8-436e-9cd6-f2c282590966，2026-12-01）

目标：把 R5 的续轮绑定接入**可被真实 CLI 调用的候选入口**，复用已审账本（per_sample_enforcer.py）与现有回环客户端夹具（fake_upstream.py + 已复审 gateway.py），以合成数据在可证隔离的离线环境验证真实 CLI 发出的请求、返回字节摘要和不同 body 的下一请求；提交当前完整 SHA、真实命令、退出码、请求流水及可复算产物。授权范围仅纯合成开发与本地离线测试。

输入：submissions/apo267-request-gateway-candidate/ 现有交付（基线核心四文件 + per_sample_enforcer.py + R1/R2/R3/R5 harness）；基线 c17f15c3；R5 head 2a334d1；八个固定种子合成样本；127.0.0.1 假上游；合成凭据 SYNTHETIC-KEY-001 / apo271r6-synth。

约束：已复审核心四文件与 R3 候选文件字节不动；不改正式门槛；共享总量 8 与既有拒绝语义不放宽；仅合成环境、无模型、无正式配置、无真实凭据、不触目标机、不读私有原件；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；新增文件 ≤3（renewal_entry.py + run_e2e_apo271_r6.py + practice-card-apo271r6.md，README 增量节为第 4 件既有文件的增量修改）。每次实际转发计入同一账本；拒绝错配及重放；可信绑定由宿主建立（宿主在 bind 时持可信标记，CLI 侧无 bind 子命令）；不得用进程内对象直调代替真实客户端回执。

验收标准：
1. 真实 CLI 可调用：`python3 renewal_entry.py send --state-dir <dir> --sample-id <id> --body-file <f>` 子进程可执行，返回 JSON 回执（status/result/body_sha256/request_id/forwarded/shared_remaining_after），逐请求流水落盘 request-log.jsonl（append-only）。
2. 复用已审账本：CLI 入口内部复用 per_sample_enforcer.PerSampleEnforcer（同一 SQLite 台账），初始/续轮均计分项，实际转发计入共享预算（frozen_quota），不改已审账本字节。
3. 可信绑定由宿主建立：CLI 只暴露 send/verify 子命令，bind 由宿主在 harness（宿主侧）直接以 trusted 标记调用 PerSampleEnforcer 完成初始绑定与续轮注册；CLI 无 bind 路径，隐式自动注册在 CLI 侧拒绝。
4. 错配/重放/超额保持拒绝：同一 body 第二次发送 → rejected_replay；未注册第三份 body → rejected_mismatch；恰 8 次放行后 → 已复审核心共享闸 rejected_over_quota；均零上游、零预算。
5. 全部用例由真实子进程 CLI 回执驱动（harness 不做进程内对象直调），至少覆盖：初始 send ok、注册续轮 send ok、重放拒绝、错配拒绝、未知 ID 拒绝、超额拒绝、跨进程重启后重放拒绝、回执 SHA 可复算。
6. 回执含完整命令、完整输出、退出码、证据 SHA256、未测项照实。

交付：renewal_entry.py + run_e2e_apo271_r6.py + practice-card-apo271r6.md + README 增量节，随提交推送；交 APO-272 执行·Cursor 非作者复核，Apo·codex 核收；本席不代审、不签发运行授权。

完整上下文：R5 覆盖判断（读码实测）——RenewalLedger/RenewalEnforcingGateway 仅存在于 run_e2e_apo271_r5.py harness 层，无可执行 CLI 入口，属指令「若不可接入请明确唯一缺口，避免继续追加仅 harness 层变体」的待修缺口。R6 走「接入」分支：新增独立文件 renewal_entry.py 作为真实 CLI 入口；共享预算 reserve 直接走已审核心 gateway/frozen_quota（CLI 进程内构造 Gateway 实例，窗口参数由宿主经 CLI 参数注入）；逐请求流水独立落盘 request-log.jsonl；双 Python 版本（3.11.15 / 3.9.6）复跑 rc=0。

轮次预算：准备 1、读上下文 2、实现 1、验证与修正 2、提交 1，合计 7，预算 7。
文件上限：新增 3 件（renewal_entry.py、run_e2e_apo271_r6.py、practice-card-apo271r6.md）+ README 增量修改。
