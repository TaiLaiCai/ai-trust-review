# APO-271 R12 TaskCard · 绝对窗口整合（window_launch_entry）

To: 执行·Hermes
From: Sand/桌面控制端（评论 c3aaa468-b456-4d99-9c32-84fef05a75b6，2026-12-01，接续 f9c9a0b4 Pi 核收意见；前置：R11 b0e2000 已交付）

目标：沿既有绝对窗口契约核接入。R11 入口（launch_entry.py）唯一停止条件是相对 runtime-seconds，不能证明批准 start/deadline 贯穿入口、迟启剩余时长与重启不续窗。本轮新增绝对窗口版宿主启动入口 window_launch_entry.py（launch_entry.py 及全部既有交付字节不动），补最小差额证据：①过早（批准 start 未到）拒启；②过期（deadline 已过）拒启；③runtime 不超过 deadline 剩余（钳制）；④在途绝对到期停止（流中经真实 codex 会话）；⑤重启不续窗（同一 state 重启后新会话仍受同一 deadline 约束、耗尽即拒）。

输入：R11 交付 launch_entry.py / run_e2e_apo271_r11.py（复用其验收结构：slow_model_server、model_quota_proxy、renewal_entry、codex_skillview_mcp、FakeUpstream、旁观者/残留扫描），基线 c17f15c3，上一轮交付 b0e2000eaea16b3a5e454e7f7a08018bdeacc086。

约束：已复审核心四文件 + per_sample_enforcer.py + 全部既有交付（R1–R11）字节不动（SHA256 复核）；仅本地回环、合成数据、无真实模型/凭据；专用 CODEX_HOME；不装入目标环境；不新建权限、不改正式配置；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交代入绑定旧 SHA 的卡。

验收标准：window_launch_entry.py 独立可执行（--help 退出 0、缺参退出 2）；过早拒启 rc=2 且零 codex 子进程、过期拒启 rc=2 且零 codex 子进程；runtime 钳制：runtime-seconds > deadline 剩余时生效上限=剩余时长（报告 effective_runtime_seconds）；在途绝对到期：经入口的真实 codex 会话流中到期 rc=3、流已开（slow model 收到 POST）、后代 0 残留、旁观者存活；重启不续窗：deadline 由宿主 state 固定，重启后剩余时间不变，第二次会话在剩余时间内到期或被拒；真实退出码、双 Python 版本、子进程回收 ps 证据。

交付：window_launch_entry.py + run_e2e_apo271_r12.py + practice-card-apo271r12.md + README 增量节；回执含完整命令、退出码、双版本、SHA256 清单；交 APO-272 执行·Cursor（Pi）对精确提交非作者复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 1、实现 2、验证 2、提交 1，合计 7。
文件上限：新增 3 件（window_launch_entry.py、run_e2e_apo271_r12.py、practice-card-apo271r12.md）+ README 增量修改；既有文件字节不动。
