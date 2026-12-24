# APO-271 R11 TaskCard · 宿主启动入口（launch = 按本次运行限时停止）

To: 执行·Hermes
From: Sand/桌面控制端（评论 f5505d9b-531d-47a6-aa0a-8a527ea8ffde，2026-12-01；前置：R10 50d673d 已交付、Pi e6a0f7b0 已核收）

目标：核对该检出现有宿主启动器后，把 R10 已实测的「按本次运行限时停止」（进程组 SIGTERM → grace 5s → 仅在未退时升级 SIGKILL，升级级别如实记录）从 harness 内部抽出为可独立调用的宿主启动入口；用该入口**原样**跑一次本地流中到期合成验收（不新建验收逻辑），断言：流关闭、被终止会话后代 0 残留、无关进程存活。429 结论按具体版本与响应条件归档（不重跑、不为制造重试重复运行）。

输入：R10 交付 run_e2e_apo271_r10.py（deadline 逻辑源头，字节不动）、slow_model_server.py、model_quota_proxy.py；冻结基元 frozen_quota / PerSampleEnforcer / FakeUpstream；基线 c17f15c3；上一轮交付 50d673da76b80e0bdcc8e9f63800129ea9ec58f7；R10 deadline 实测参数（KILL_AFTER_FIRST_POST=2.0s、TERM_GRACE_SECONDS=5.0s、escalation=sigterm_sufficient）。

约束：已复审核心四文件 + per_sample_enforcer.py + 全部既有交付（R1–R10）字节不动（SHA256 复核）；仅本地回环、合成数据、无真实模型/凭据；专用 CODEX_HOME；不装入目标环境；不新建权限、不改正式配置；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；不将新提交代入绑定旧 SHA 的卡。

验收标准：launch_entry.py 以 --runtime-seconds 为唯一停止条件的进程组限时停止可独立执行（--help 退出 0、缺 --runtime-seconds 拒绝启动退出 2）；用该入口原样跑的流中到期验收 → 流在途时信号确实由入口发出（runtime_exceeded=true）、实际信号级别记录、被终止会话后代 ps 计数 0、无关进程存活（存活≥2、结束态=alive）；冻结文件 SHA256 复核；真实退出码、双 Python 版本；子进程回收有 ps 证据。

交付：launch_entry.py（宿主启动入口）+ run_e2e_apo271_r11.py（仅调用该入口的验收 harness）+ practice-card-apo271r11.md + README 增量节；回执含完整命令、退出码、双版本、SHA256 清单、终止事件（时间/流状态/升级级别）、429 归档（版本+响应条件）；交 APO-272 执行·Cursor（Pi）对精确提交非作者复核，Apo·codex 核收。

轮次预算：准备 1、读上下文 1、实现 2、验证 2、提交 1，合计 7。
文件上限：新增 3 件（launch_entry.py、run_e2e_apo271_r11.py、practice-card-apo271r11.md）+ README 增量修改；既有文件字节不动。
