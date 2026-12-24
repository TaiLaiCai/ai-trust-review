# APO-271 R9 TaskCard · 模型生成 HTTP 出口限额入口 × 真实 Codex CLI × 独立假 Responses API

To: 执行·Hermes
From: 协调·Codex / 桌面控制端（用户评论 f17c0a03-0ba3-46f9-8cc7-b0168f09fb50，2026-12-01；父单 d95ed708 续作；前置：R8 8bc0ac6 工具网关计数已收）

目标：把可交付的限额入口置于真实本地 Codex CLI 与独立回环假 Responses API 模型端之间；每次向模型端转发前扣额；以一次含工具返回的同会话验证。预算 1：入口观察到第二次生成尝试并拒绝，独立模型端只收到 1 次；预算 2：模型端收到 2 次且回读工具结果。附入口计数、独立模型端实际收件、退出码和绑定 SHA。若现有架构不能接入，写明缺少的接线与最小解决范围。

输入：R8 交付 run_e2e_apo271_r8.py / codex_skillview_mcp.py / fake_model_server.py / renewal_entry.py；冻结预算基元 frozen_quota.reserve；基线 c17f15c3。

约束：已复审核心四文件 + per_sample_enforcer.py + 全部既有交付字节不动（SHA256 复核）；仅本地回环、合成数据、无真实模型/凭据、不开正式配置；专用 CODEX_HOME 隔离；工具侧账本保持 R8 已收语义与计数，模型生成出口不在工具账本重复计数（预算入口只计模型生成出口）；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交代入绑定旧 SHA 的卡。

验收标准：真实 codex 会话 + 含工具返回的同会话；入口拒绝时模型端实际收件数与入口日志逐一对账；预算 1 → 入口观察到第 2 次生成尝试并拒、模型端恰收 1 次；预算 2 → 模型端恰收 2 次且回读工具结果（final 消息含回执 request_id+body_sha256）；冻结文件 SHA256 复核；子进程回收有 ps 证据；真实退出码。

交付：model_quota_proxy.py（可交付限额入口）+ run_e2e_apo271_r9.py + practice-card-apo271r9.md + README 增量节；回执含完整命令、退出码、双 Python 版本、SHA256 清单、入口/模型端对账数字；交 APO-272 执行·Cursor（Pi）对精确提交复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 1、实现 2、验证 2、提交 1，合计 7。
文件上限：新增 3 件（model_quota_proxy.py、run_e2e_apo271_r9.py、practice-card-apo271r9.md）+ README 增量修改；既有文件字节不动。
