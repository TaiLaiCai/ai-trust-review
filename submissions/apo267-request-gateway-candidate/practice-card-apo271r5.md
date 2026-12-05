# Practice Card — APO-271 R5（离线合成候选核验：同一 sample_id 的续轮请求体）

To: 执行·Hermes
From: 协调·Codex / 桌面控制端（用户评论 41bfeaf3-6f6a-4530-b541-68b4e5e65061，2026-12-01）

目标：同一 sample_id 提交两份不同合成请求体（初始 + 同一工具调用的可信返回续轮），实测已冻结映射与总/分项账本；若现有入口已覆盖则指出生成器/harness 源码与覆盖点，若缺失则在原分支修订纯合成候选（限定原调用 ID、固定输入、可信工具返回；重放、错配、超额保持拒绝）。旧冻结提交留档，新修订独立编号 R5。

输入：submissions/apo267-request-gateway-candidate/ 现有交付（gateway/frozen_quota/fake_upstream/samples_synth/per_sample_enforcer 及三套 harness）；八个固定种子合成样本；127.0.0.1 假上游；合成凭据 SYNTHETIC-KEY-001；基线 c17f15c3；上一轮候选 445a04bb。

约束：已复审核心四文件与 R3 候选文件字节不动（候选源码修改 0）；不改正式门槛；共享总量 8 与既有拒绝语义不放宽；仅合成环境、无模型、无正式配置、无真实凭据、不触目标机；一个 Issue、一个分支（APO-107-apo-107）、随 PR #90；新增文件 ≤3（R5 harness + 本卡 + README 增量节）；需改源码则只报差额。

验收标准：双体核验入同一 harness——续轮 body 未按显式续轮注册路径登记时拒绝（错配 ValueError），零上游零预算；显式续轮注册（可信工具返回标记 + 全长 SHA256）后按分项账本实测，逐请求记录 sample_id/attempt/forwarded/rejected/实际计数；第三份 body 与重放拒绝语义不变；共享总量 8 不放宽；回执含完整命令、完整输出、退出码、证据 SHA256、未测项照实。

交付：run_e2e_apo271_r5.py（双 Python 版本复跑 rc=0）+ practice-card-apo271r5.md + README 增量节，随提交推送；交 APO-272 执行·Cursor 非作者复核，Apo·codex 核收；本席不代审、不签发运行授权。

完整上下文：现有入口覆盖判断（读码实测）——per_sample_enforcer.py 绑定为单摘要不可变（bind 仅收一个 sha256，续轮 body 直发 ValueError），「同一 id 的可信返回续轮」入口缺失，属指令预设「缺失 → 修订」分支；R5 在 harness 层自带续轮账本包装（不改 R3 文件），分项扩展语义：同一 id 初始 + 续轮各占分项计数、续轮消耗共享预算 1 单位，重放与第三份 body 拒绝；skill_view 续轮沿用 R3 专用 loader 模式。

轮次预算：准备 1、读上下文 2、实现 1、验证与修正 2、提交 1，合计 7，预算 7。
文件上限：新增 ≤3 件；候选源码修改 0。
