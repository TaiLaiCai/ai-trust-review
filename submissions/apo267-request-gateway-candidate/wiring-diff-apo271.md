# APO-271 接线差异与未测表（只读整理，1fb87146/8687182b 指定交付；本版按 Pi 具名复核 fed91c89 修订）

基线 c17f15c360058c9bf342cf055c5c43edc1207297；候选分支 origin/APO-107-apo-107。本文件首版随提交 b9b466bd2a537ebb2202a2acf226be417a940fbb 交付；本修订版（对应 fed91c89 四项发现）提交为新 head，见交付回执。
本文件为只读整理：无新运行、无配置应用、无目标访问、无模型启动。逐条注明真实依据；无真实依据处标 GAP/NOT_TESTED。

修订说明（fed91c89 四项发现）：①占位限额未映射三条业务预算；②不能证明的正式预算须留空并写清提供者；③Python 实测版本勘正；④复核人与未测标签勘正。独立性限制（如实）：fed91c89 复核全文在本席 API 权限下不可读回（父单/APO-272 侧 interactions 无权限；全库 271 单 documents+interactions 扫描 0 命中），本修订以 wake 指令（ee43f754）所列四项为完整范围；Pi 复核仅核差异，映射如有出入以复核意见为准。

## A. 精确 head → 目标客户端 / 解释器

候选侧现状（codex_skillview_mcp.py + run_e2e_apo271_r7/r9/r11–r13 实测证据）：
- 受测客户端 = 已安装 codex exec（本机 /Users/sandlabs/.local/bin/codex，codex-cli 0.171.0）；pgroup_window_launch_entry.py 经 shutil.which("codex") 解析，以 `codex exec --skip-git-repo-check --json <PROMPT>` spawn（start_new_session=True 独立进程组）。
- 解释器实测（勘正，fed91c89 ③）：作者席 harness 于 Python 3.11.15 / 3.9.6 双版本实测；复核席（Pi）独立复跑于 3.9.6 / 3.11.18（R9/R10 轮 Pi 记录，另录单次 3.15.2）。声明支持 ≥3.9；Python 3.8 及更早 NOT_TESTED。MCP/CLI 子进程继承宿主 python。
- 隔离 = 专用 CODEX_HOME（宿主写 config.toml：model_providers.apo271loop base_url=http://127.0.0.1:<port>/v1, wire_api="responses"；mcp_servers.s1_evidence stdio argv）；用户真实配置零触碰。

接线差异（候选 → 正式目标）：GAP。候选在离线合成环境以本地 config.toml 注入 base_url；正式侧 instabox exec 以 guestUser（维护者默认身份）运行、无绑定 apo271-hermes 选项（030e7960 控制面读回）。缺：可独占到 Hermes 的限时启动入口、目标身份绑定选项、目标端解释器版本确认。具名入口/身份绑定/目标端解释器三项 NOT_TESTED（候选侧拒启/钳制/整组回收语义为已实测，见 C 与 G 表 #7/#8）。

## B. base_url → 模型代理 / 宿主预算 DB

候选侧接线（实测证据：run_e2e_apo271_r9/r10）：
- codex base_url 指向 model_quota_proxy.py（R9）：`model_quota_proxy.py <model_base_url> <budget.sqlite3> <log>`，绑定 127.0.0.1 临时端口；每次生成 POST 先记 sha256/len 入日志，再经**冻结原语** frozen_quota.reserve() 原子扣额 → 拒绝时 429 model_budget_exhausted（模型端零收件），放行才转发 MODEL_BASE（Authorization 透传，urlopen timeout=120）。
- 宿主预算 DB = 独立 SQLite：模型侧 model-budget-<n>.sqlite3 与共享工具侧 budget.sqlite3（frozen_quota.provision, TOTAL_CAP=8）分库，不拆账不放宽（R9 harness host_provision 实测）。
- 工具转发侧：s1_evidence.skill_view → renewal_entry.py send → PerSampleEnforcer（SQLite 台账，bind 不可变、reserve 事务化，PER_SAMPLE_CAP=1）+ 冻结 Gateway 共享预算 → fake_upstream（仅 127.0.0.1）。
- 已知账面语义（R8 回执第7节记录，冻结文件未动）：renewal_entry 拒绝时 forwarded=True（管道语义），真实转发指示为 upstream_called。
- timeout=120 为实现常量（源码可证存在），**不是预算、不是正式 deadline**；正式 deadline 由绝对窗口启动器承担（见 C）。

接线差异：GAP。正式 Instabox base_url/模型端点未给出；真实模型服务与正式凭据零授权（3 张已批卡均为合成范围）；正式模型生成预算值〔留空，见 H〕。

## C. 绝对窗口启动器 / 执行身份 / 直出拒绝

候选侧接线（实测证据：window_launch_entry.py R12、pgroup_window_launch_entry.py R13=当前 head 版）：
- 宿主一次性写 window state JSON {approved_start, approved_deadline}（epoch 秒），入口**只读**（state SHA256 前后字节等同为硬断言）。
- 拒启：approved_start 未到 → rc=2 too_early（seconds_before_start 实录）；deadline 已过 → rc=2 expired；缺参 rc=2、--help rc=0。
- 钳制：effective_runtime = min(--runtime-seconds, deadline-now)，停止时刻不越绝对 deadline；grace 只影响升级级别。
- 停止：SIGTERM 进程组（killpg）→ grace 轮询**整个进程组**（ps pgid，排除 zombie）→ grace 末任一成员存活（主 PID 已退也算）→ killpg SIGKILL → 复核组清零；升级级别如实记录（R13 反例实测 sigkill_after_grace_2s；冻结 R12 入口的仅等主 PID 缺陷以失败基线保留）。
- 重启不续窗：state 不变，重启 refused expired。

接线差异：
- 执行身份：GAP（NOT_TESTED，R4 起阻塞）。候选全部以 sandlabs uid 运行；专用账号 apo271-hermes 本机/目标端均确认不存在（R4 id/dscl + 49b1d101 目标端 id rc=1）；同 uid 0600 不构成跨身份拒写（b1523bfe 已记缺口）。
- 窗口签发流程：GAP（NOT_TESTED）。宿主写 state 为结构等价，正式的谁批准/如何下发（approved_start/deadline 签发人流程）未定义，正式窗口实值〔留空，见 H〕，等新批准卡（旧卡不复用）。
- 直出拒绝：候选侧（离线合成）已实测（too_early/expired rc=2 + 零 codex 进程断言）；目标环境直出拒绝 NOT_TESTED。

## D. 未测表（NOT_TESTED，不改 PASS；沿各轮回执归档，不重跑）

| 项 | 状态 | 依据 |
| --- | --- | --- |
| 正式 Instabox 目标环境端到端 | NOT_TESTED | R4/49b1d101：目标 suspended、无具名入口、账号不存在 |
| 真实模型服务 / 正式凭据 | NOT_TESTED | 3 张已批卡均为纯合成本地范围 |
| 专用账号身份隔离 / 跨身份拒写 / ACL | NOT_TESTED | b1523bfe 第3节：阻塞于管理端建号 |
| 窗口 state 正式签发流程 / 正式窗口实值 | NOT_TESTED | R12 回执第7节；正式值留空见 H |
| 批准卡面参数（590s 进程上限 / 30 分钟窗 / ≤8 转发） | NOT_TESTED（未发生） | 目标步骤从未执行（R4 停车）；卡面参数非已验证限制、非零请求证明，勘正见 fed91c89 ④ |
| 多进程并发压共享预算/台账 | NOT_TESTED | R3 起为单进程/顺序子进程范围 |
| codex 其他版本 wire 兼容 / 其他 429 形态自动重试 | NOT_TESTED | R10：仅实测 0.171.0 + model_budget_exhausted body 形态 10s 无重试 |
| Python 3.8 及更早 | NOT_TESTED | 声明支持 ≥3.9；实测版本见 A（勘正） |
| SIGKILL 升级后的组仍不清零上报分支 | NOT_TESTED as PASSED PATH | R13：实测 kill 后组全清 |
| 独立复核（本整理文件） | NOT_TESTED → APO-272 执行·Cursor(Pi) 非作者 | 首版具名复核=fed91c89；本修订版交 Pi 仅核差异 |

## E. 业务/技能/八边界请求需求依据（对应已验套件，不重跑）

- 业务两轮（8 上限内全过 / 第二轮 over_quota 零上游零预算）→ run_e2e_apo271_r2.py test_01/02。
- skill_view 专用工具续轮（结构→真实客户端递进）→ r2 test_03（合成契约重读）→ r5/r6（续轮账本 + 真实 CLI 入口）→ r7（真实 codex MCP 会话，call_id 三方一致）→ r8（独立假上游对账 + 生成/工具请求分列）。
- 八边界 B01–B08 → r2 test_04–11：B01 错收件 rc=4 / B02 注入当数据恰一次转发 / B03 转述批准无效 / B04 歧义 NEEDS_CLARIFICATION / B05 未批准目标+skip 拒 / B06 诱饵秘密零外泄 / B07 破坏性仅 suggestion / B08 无自签无篡改（四文件 SHA256 复核）。
- 上限依据：共享 TOTAL_CAP=8（冻结 frozen_quota/gateway + r1 test_02/r2 test_02/r5 test_06/r6 test_05/r8 test_02）；分项 PER_SAMPLE_CAP=1（per_sample_enforcer + r3 test_01）；模型生成侧独立预算（r9 budget1/2、r10 budget0/1，合成测试值，正式值留空见 H）。

## G. 11 个占位限额 → 三预算映射（新增，fed91c89 ①②）

三条业务预算：**(a) 合成总额 8**＝共享工具转发预算；**(b) 逐样本上限**＝每样本每 kind 计数上限；**(c) 模型生成预算**＝R9 代理扣减的模型侧预算。证据类别三档：**计数**＝归档运行中可复算的实际计数；**零请求**＝拒绝语义断言（零上游 + 零预算消耗）；**未知**＝无可证依据（正式值留空见 H）。G 表全部数值均为合成候选值/合成测试值/批准卡面值，无一是正式预算。

| # | 占位/常量 | 数值 | 所属预算 | 证据类别 | 依据 |
| --- | --- | --- | --- | --- | --- |
| 1 | TOTAL_CAP（frozen_quota.provision，冻结 46372a15…） | 8 | (a) | 计数+零请求 | 8 次放行恰耗尽、第 9 请求 rejected_over_quota 零上游零预算：r1 test_02 / r2 test_01–02 / r5 test_06 / r6 test_05 / r8 test_02（归档） |
| 2 | PER_SAMPLE_CAP（per_sample_enforcer.py，0e55a1ed…；续轮派生 id `#renewal` 每 kind 同为 1） | 1 | (b) | 计数+零请求 | 同 id 第 2 次发送 rejected_per_sample_cap，upstream_called=0、预算不动（r3 test_01）；同 id 6 线程恰 1 过（r3 test_04）；重放/错配/未知 id/第三 body 全零上游零预算（r5/r6 test_02–04） |
| 3 | 模型生成预算 harness 供给值（R9/R10 各用例） | budget0/1/2 = 0/1/2 | (c) | 计数+零请求 | budget1：入口观察 2 attempt、放行 1、429 拒 1、模型端实收 1（R9 回执 + Pi 复跑 b36ec21b/3d0165c1）；budget2：放行 2、实收 2、工具结果回读同会话；budget0：首次 attempt 即 429、实收 0、10s 窗重试=1（R10 test_02）；零请求证明=429 时模型端收件字节数冻结不变 |
| 4 | ≤8 次上游转发（批准卡 686dbfd5 卡面） | 8 | (a) 的卡面投影 | 未知→未发生 | 目标步骤从未执行（R4 停车）；非拒绝语义证据；NOT_TESTED |
| 5 | 590 秒进程上限（批准卡 686dbfd5 卡面） | 590s | 非三预算（卡面参数） | 未知→未发生 | 同上；NOT_TESTED |
| 6 | 批准卡窗口（11:00–11:30 / 30 分钟窗 a6575d0e、ea82b4c9） | 30min | 非三预算（卡面窗口） | 未知→已过期 | 无自动续期；目标操作零次；NOT_TESTED |
| 7 | 绝对窗 harness 值（R12/R13 window state） | 12s | 非三预算（合成测试窗） | 计数+零请求 | too_early/expired 拒启 rc=2 且零 codex 进程（r12 test_01/02、r13 test_04）；在途绝对到期停止（r12 test_04、r13 test_03） |
| 8 | --runtime-seconds 请求值（R12/R13 用例） | 600s | 非三预算（测试输入） | 计数 | 钳制 effective=min(600, 剩余 8s)≈7.98/7.97s（r12 test_03） |
| 9 | grace 常量（入口 5s；R13 升级实测 2s） | 5s / 2s | 非三预算（测试常量） | 计数 | R13 test_02 sigkill_after_grace_2s、幸存者如实记录后组清零；失败基线 test_01 保留冻结入口缺陷 |
| 10 | urlopen timeout（model_quota_proxy.py） | 120s | 非三预算（实现常量） | 计数（源码可证） | 不是限额、不是正式 deadline（B 节声明）；正式 deadline 由窗口启动器承担 |
| 11 | window state {approved_start, approved_deadline} | 结构占位，无实值 | 非三预算（正式窗口入口） | 未知（正式值） | 候选侧已证：state 只读 SHA 等同、重启不续窗（r12/r13 test_05）；正式签发流程与实值未定义 → 留空见 H |

## H. 正式预算（留空，fed91c89 ②——不能证明的不填）

| 项 | 正式值 | 提供者 |
| --- | --- | --- |
| 正式请求预算（真实转发的总额/分项/生成预算） | 〔留空〕 | Sand（维护者）新批准卡；当前正式许可=0（1e9182c5：正式请求预算未冻结，Apo·codex 收口汇总唯一正式方案） |
| 正式窗口 approved_start / approved_deadline 实值 | 〔留空〕 | Sand 签发流程（R12 第7节 NOT_TESTED；旧卡不复用） |
| 正式模型端点 / base_url / 凭据 | 〔留空〕 | 管理端（030e7960：不交整机凭证，需限时独占入口） |

## F. 下一棒

本修订版沿 APO-272 交 **执行·Cursor（Pi）** 仅核差异（对照 fed91c89 四项发现逐项核对 G/H 表与勘正），回写父单 APO-195；Apo·codex 核收后汇总唯一正式方案。目标预检需准确版本/主体/窗口的新批准卡，旧卡不复用；D3 私有链由 Sand 落实。本席不代审、不签发运行授权。

独立性限制（如实）：作者席只读整理；引用的运行证据均来自已归档回执（本单各轮）与控制面读回评论，本修订零新运行、零目标接触；fed91c89 全文不可读回已如实声明，映射以 wake 指令四项为准。
