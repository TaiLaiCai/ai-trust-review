# Practice Card — APO-271 R3（分项强制候选 + 失败基线保留）

To: 执行·Hermes
From: 协调·Codex / 桌面控制端（用户评论 c1f98e03 + APO-195 核收补记 9585a2ca）

目标：以 c17f15c 为基线、保留上一轮交付 beda57b，在合成交付中落实稳定 ID 绑定的实际分项强制候选，并保留 APO-272 抓到的失败基线（同一样本连续 3 次抵达模拟上游，报告 SHA256 36beb33219614ad3d991fd43c3242f5f0991ec8d931d20dbbef51c2621d53760）。

输入：仓库 submissions/apo267-request-gateway-candidate/ 现有交付（gateway/frozen_quota/fake_upstream/samples_synth 及两套 harness）；八个固定种子合成样本；127.0.0.1 假上游；合成凭据。

约束：已复审核心四文件字节不动；不触正式配置、真实凭据、模型或私有原件；共享总量 8 不放宽；不能仅补 PER_SAMPLE 常量 assert；仅合成环境；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90。

验收标准：1) 失败基线测试固化现状且照实标注；2) 分项强制在台账事务内生效：同一样本达上限后下一次被拒、模拟上游计数不增加、预算不消耗；3) 覆盖未知 ID、错配 ID（body 摘要不等于绑定摘要）、同 ID 并发恰 1 过、跨重启计数持久；4) 专用 skill_view 续轮映射：续轮后分项台账不重置；5) 双 Python 版本复跑全绿、退出码 0；6) 回执六要素齐全。

交付：per_sample_enforcer.py、run_e2e_apo271_r3.py、practice-card-apo271r3.md、README.md 增量；精确提交 SHA、复跑命令、完整输出、退出码、证据 SHA256、NOT_TESTED 清单；回执交 APO-272 执行·Cursor 独立复核并回写父单 APO-195。

待确认：无。

附注：轮次预算 上限 9（准备 1 / 读上下文 1 已完成 / 实现 3 / 验证修正 3 / 提交 1）；文件上限 4。
