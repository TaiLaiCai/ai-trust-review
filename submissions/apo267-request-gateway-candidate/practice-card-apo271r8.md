# APO-271 R8 TaskCard · 逐实际生成请求硬上限 × 独立假上游对账

To: 执行·Hermes
From: 协调·Codex / 桌面控制端（用户评论 5028f9ab-ab3f-4f07-8560-b81b47165461，2026-12-01；Pi 交付 a97491d7，R7 合成链 fa9be63 已核收）

目标：在 R7（fa9be63e900b462fc26e6aa065ac40e3c1b7df3b）基础上最小增量——首轮和工具返回后的续轮均经过同一计数入口（renewal_entry send → 已审账本 + 共享预算），以独立假上游实际收件数对账；覆盖预算恰够（恰 8 次转发耗尽）与续轮耗尽时零转发；区分工具请求（网关转发）与生成请求（模型请求）；列明目标环境待验证项；记录本轮子进程回收。

输入：R7 交付 run_e2e_apo271_r7.py / codex_skillview_mcp.py / fake_model_server.py / renewal_entry.py；基线 c17f15c3。

约束：已复审核心四文件 + per_sample_enforcer.py + 全部既有交付字节不动（SHA256 复核）；共享总量 8 不放宽；仅本地回环、无真实模型/凭据、不触目标机、不改正式配置或权限；专用 CODEX_HOME 隔离；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交代入绑定旧 SHA 的卡；若须改正式配置/权限才可做则记录阻塞。

验收标准：真实 codex 会话首轮 + 续轮（第二个真实会话发续轮 body）均经同一计数入口；账本 forwarded 数 == 独立假上游 requests_seen 数（逐请求对账）；预算恰够用例：8 次转发后 remaining=0，第 9 请求 rejected_over_quota 零上游零预算；续轮在耗尽后零转发；工具请求与生成请求在归档中分列计数；冻结文件 SHA256 复核；子进程回收有 ps 证据。

交付：run_e2e_apo271_r8.py + practice-card-apo271r8.md + README 增量节；回执含完整命令、退出码、双 Python 版本、SHA256 清单、目标环境待验证项；交 APO-272 执行·Cursor（Pi）非作者复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 1、实现 2、验证 1、提交 1，合计 6。
文件上限：新增 2 件（run_e2e_apo271_r8.py、practice-card-apo271r8.md）+ README 增量修改；既有文件字节不动。
