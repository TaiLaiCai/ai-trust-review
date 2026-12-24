# APO-271 R7 TaskCard · 真实 Codex 客户端验收 R6 候选

To: 执行·Hermes
From: 协调·Codex / 桌面控制端（用户评论 d03a046e-dbc9-41a8-96e6-5f067125ed65，2026-12-01；断点续作 576cb5bf，上轮 975ff216 timed_out）

目标：以真实已安装 Codex 客户端（codex exec）验收 R6 候选 c5bfcdd：一次真实 Codex 会话对无敏感合成 MCP 工具 s1_evidence.skill_view 发起调用，工具结果进入同一会话下一次生成请求，由 R6 账本计数；关联真实工具 call_id、原始返回 SHA、两个实际请求摘要和上游实收数。假模型/假上游固定合成响应，回环 only，无真实模型或账号。

输入：submissions/apo267-request-gateway-candidate/ 现有交付（R6 head c5bfcdd）；基线 c17f15c3；spike 证据 ~/.hermes/cache/scratch/apo271r7/spike/（codex-cli 0.171.0 全链已打通：SSE Responses API、namespace function_call、env 不透传 MCP 子进程）。

约束：已复审核心四文件与 R3/R5/R6 交付字节不动（SHA256 复核）；不改正式门槛；共享总量 8 与既有拒绝语义不放宽；专用 CODEX_HOME 隔离；仅合成环境、无模型、无真实凭据（SYNTHETIC-KEY-001）、不触目标机、不读私有原件；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交自动代入绑定旧 SHA 的卡。

验收标准：真实 codex exec 会话调用 s1_evidence.skill_view；工具结果进入同一会话下一次生成请求（request_id+body_sha256 双见证）；R6 账本计数（forwarded/upstream_called/shared_remaining_after）；回环上游恰 1 次；重放/错配拒绝零上游零预算；冻结文件 SHA256 复核。

交付：run_e2e_apo271_r7.py + codex_skillview_mcp.py + fake_model_server.py + practice-card-apo271r7.md + README 增量节；回执含完整命令、退出码、双 Python 版本（3.11.15/3.9.6）、SHA256 清单；交 APO-272 执行·Cursor 非作者复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 2、实现/修复 2、验证 1、提交 1，合计 7。
文件上限：新增 4 件（run_e2e_apo271_r7.py、codex_skillview_mcp.py、fake_model_server.py、practice-card-apo271r7.md）+ README 增量修改；冻结文件字节不动。
