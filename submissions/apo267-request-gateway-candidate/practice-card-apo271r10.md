# APO-271 R10 TaskCard · 429 自动重试断言 × deadline 中途终止进程组

To: 执行·Hermes
From: Apo·codex 核收（agent 评论 21d22f0d-d5cb-437d-84d3-baa4394699f1，2026-12-01；前置：R9 ad49c6d 已由 Pi b36ec21b/3d0165c1 核收；收尾回执 27b12d1d 承接）

目标：闭合 Pi 核收列出的两项原范围差额——
1. **Codex 自身 429 自动重试**（不是跨进程手写探针）：真实 codex 会话经 model_quota_proxy（R9 入口，字节不动）收到 429 后，显式断言其自动重试行为——budget1 场景断言第 2 次生成 attempt 被拒后无新 attempt（模型端收件、入口日志均不变）；budget0 场景观察第 1 次 attempt 即 429 后 codex 的后续 attempt 数，如实验证与记录（重试与否、次数、rc），不预设立场、不造数。
2. **deadline 中途终止**：SIGKILL 不替代 deadline——新增独立 slow-streaming 合成模型服务（冻结 fake_model_server.py 不动），真实 codex 会话在生成流在途时由宿主按进程组 SIGTERM，grace 期满未退才升级 SIGKILL，如实记录实际信号级别；终止后 ps 复核 CLI / MCP server / renewal_entry / fake upstream 后代 0 残留。

输入：R9 交付 model_quota_proxy.py / run_e2e_apo271_r9.py；R7 交付 codex_skillview_mcp.py / fake_model_server.py / renewal_entry.py；冻结基元 frozen_quota / PerSampleEnforcer / FakeUpstream；基线 c17f15c3；上一轮交付 ad49c6d。

约束：已复审核心四文件 + per_sample_enforcer.py + 全部既有交付（R1–R9 harness、renewal_entry、codex_skillview_mcp、fake_model_server、model_quota_proxy）字节不动（SHA256 复核）；仅本地回环、合成数据、无真实模型/凭据、不开正式配置；专用 CODEX_HOME 隔离；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交代入绑定旧 SHA 的卡；SIGTERM 先行、SIGKILL 仅在 grace 期满后升级并如实记录（SIGKILL 不冒充 deadline 优雅终止）。

验收标准：budget1 → 429 后无新生成 attempt（模型端收件、入口日志冻结不变），budget0 → 第 1 次 attempt 即拒 + codex 后续 attempt 实测数如实记录；deadline 用例 → 进程组 SIGTERM/grace/SIGKILL 升级路径实际走通，终止后本检出范围后代进程 ps 计数 0；冻结文件 SHA256 复核；真实退出码、双 Python 版本；子进程回收有 ps 证据。

交付：slow_model_server.py（独立 slow-streaming 合成模型服务）+ run_e2e_apo271_r10.py + practice-card-apo271r10.md + README 增量节；回执含完整命令、退出码、双版本、SHA256 清单、attempt/收件对账数字、终止信号级别；交 APO-272 执行·Cursor（Pi）对精确提交非作者复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 1、实现 2、验证 2、提交 1，合计 7。
文件上限：新增 3 件（slow_model_server.py、run_e2e_apo271_r10.py、practice-card-apo271r10.md）+ README 增量修改；既有文件字节不动。
