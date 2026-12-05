# APO-271 R13 TaskCard · 进程组整组回收（pgroup_window_launch_entry）

To: 执行·Hermes
From: Sand/桌面控制端（评论 23b74294-e778-4e56-8e6d-28f7289c8633 + 94a5b086-bd6f-4caf-acbb-3542c01247f4，2026-12-01；前置：R12 23eca8e 已交付，Pi 探针报告 SHA256 66c53153…）

目标：并入 Pi 实证的回收缺口并保留原失败。缺陷：window_launch_entry.py 的 `proc.wait(timeout=grace)` 只等主 PID——主进程在 TERM 后 grace 内先退时，入口报 `escalation=sigterm_sufficient` rc=3，同组忽略 TERM 的孙进程仍存活，SIGKILL 升级永不触发（94a5b086 定性：中等级回收缺陷，须 grace 末核整个受控进程组，残存时即使主 PID 退出仍升级/回收，日志如实、无关组不受影响；不能只改文案）。本轮新增 `pgroup_window_launch_entry.py`（R12 窗口契约原样保留 + 整组感知回收：grace 期间轮询整个进程组、grace 末任一成员存活即 killpg SIGKILL、逐项记录组员/幸存/击杀），冻结文件字节不动。

输入：R12 交付 window_launch_entry.py / run_e2e_apo271_r12.py（复用其窗口契约、host_provision、slow_model/proxy/renewal_entry、FakeUpstream、旁观者/残留扫描），基线 c17f15c3，上一轮交付 23eca8e4e401a3e4e2dda6b8d271b19f62a0ce7c。

约束：已复审核心四文件 + per_sample_enforcer.py + 全部既有交付（R1–R12，含 window_launch_entry.py）字节不动（SHA256 复核）；仅本地回环、合成数据、无真实模型/凭据；失败基线用合成替身客户端复现（不触发真实 codex 的该路径照实标注）；专用 CODEX_HOME（真实会话用例）；不装入目标环境；不新建权限、不改正式配置；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交代入绑定旧 SHA 的卡。

验收标准：①test_01 失败基线保留——主进程 grace 内先退 + 忽略 TERM 孙进程存活 → 冻结版入口仍报 sigterm_sufficient 且孙进程存活（PASS=缺陷可复现，照实标注非修复）；②新入口同一反例 → grace 末整组核查发现幸存者 → killpg SIGKILL → 组清零、升级级别如实记录、旁观者存活；③正常 TERM 路径不回退——真实 codex 会话流中经新入口限时停止 → 整组 sigterm_sufficient、后代 0 残留、旁观进程存活；④窗口守卫回归——too-early/expired 拒启、--help rc=0、缺参 rc=2；⑤重启不续窗；⑥真实退出码、双 Python 版本、子进程回收 ps 证据。

交付：pgroup_window_launch_entry.py + run_e2e_apo271_r13.py + practice-card-apo271r13.md + README 增量节；回执含完整命令、退出码、双版本、SHA256 清单；交 APO-272 执行·Cursor（Pi）对精确提交非作者复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 1、实现 1、验证 2、提交 1，合计 6。
文件上限：新增 3 件（pgroup_window_launch_entry.py、run_e2e_apo271_r13.py、practice-card-apo271r13.md）+ README 增量修改；既有文件字节不动。
