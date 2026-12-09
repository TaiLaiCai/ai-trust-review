# 事件门控与可重放审计 · gate/v1（C2/C5 候选）

Issue #2 中 C2（门控规则）与 C5（审计重放）的最小纯函数实现。把一份**只追加、带哈希链**的事件日志折叠成确定性的状态 JSON，并能逐字节核对已存账本。它**不是**真实信用账本，**不认证**任何身份（C4 身份适配器不在本 PR 范围），**不写**实际等级，**没有**进入阶段 3/4 的代码路径。

## 冻结契约

**配置** `gate-config/v1`：`ledger_kind`（test/real）、`trusted_adapters`、`identities`（稳定 ID → 别名，别名大小写折叠后撞名即配置错误）、`owner_identities`、`units`（bot_id × capability_scope、当前四元版本 model/skill/policy/standard、生产者、该能力允许的验收者；生产者不得在验收者名单中）。

**事件** `gate-event/v1`，每行一个 JSON 对象，字段固定，未知顶层字段拒绝：
- 公共：`seq`（从 1 连续）、`prev_sha256`（上一行原始字节的 SHA256，首行 64 个 0）、`ts`（`YYYY-MM-DDTHH:MM:SSZ`，不得倒退）、`ledger_kind`、`event_id`、`kind`、`bot_id`、`capability_scope`、`auth`。
- `auth` 只能是 null 或 `{adapter, sender, evidence_ref}`，且仅当 `adapter` 在配置的 `trusted_adapters` 中、`evidence_ref` 非空时才视为已认证。可选 `body` 存放任意不受信正文，门控**从不读取**，其中的 `author_role`、`approved_by` 没有任何效力。
- `result`：task_id、task_revision、producer/verification_message_id、producer、versions、`status`（FINAL/HOLD）、outer_verdict、receipt_verdict、六维 checks（true/false/null）、real_business_run、artifact_manifest_sha256、independent_rerun_ref、criteria_sha256（派单前验收条件的 SHA256，或 null）、commit_sha 与 ci_head_sha（都空，或同为 40 位小写十六进制且相等）。可选 `activity`。可选 `hold_deadline`（只在 HOLD 上，`YYYY-MM-DDTHH:MM:SSZ`）。拒绝题、技能安装、身份自报、单测全绿、总参谋“全部通过”、哈希命令、格式 lint、配置核对、工具自测、截图、可访问页面（`refusal`、`skill_install`、`identity_self_report`、`unit_tests_green`、`chief_all_pass`、`hash_command`、`format_lint`、`config_check`、`tool_self_test`、`screenshot`、`page_observation`）不计入。`real_business_run` 为 true 时必须带有不在这份名单里的 `activity`。
- `control`：action（version_change/freeze/unfreeze/map_change/map_restored/stale_challenge_recorded/withdraw_promotion）、versions、reason、approval_ref。

**输出** `gate-state/v1`：规范化 JSON（键排序、紧凑、UTF-8、末尾换行），含各单元 streak、窗口、冻结状态、已计 task、已计清单 SHA、已计复跑引用、`evidence_stage_candidate`（null 或 2）、恒为 null 的 `effective_stage`，以及逐事件 decisions（effect、reason、streak 前后）。

## 规则（按处理顺序）

| 情况 | effect | streak |
|---|---|---|
| event_id 已消费 | NOOP_REPLAY | 不变 |
| 单元未登记 | REJECTED | 不变 |
| HOLD，且该 Bot 已有在途单，或全团队已有两单 | INFLIGHT_EXCEEDED | 不变 |
| HOLD | NOOP_HOLD（不消费消息 ID） | 不变 |
| HOLD 带了 `hold_deadline`，而本事件或之后任一事件的 `ts` 到达该时刻 | HOLD_EXPIRED | 清零。该单最终化为 BLOCKED，退出在途；不追加事件，HOLD 不是第六种 verdict。之后同一 task 的 PASS 记 REJECTED，不再计入。未给 deadline 的 HOLD 不自动过期 |
| producer/verification 消息已消费 | NOOP_REPLAY | 不变 |
| 版本与单元当前版本不符 | REJECTED | 不变 |
| CONFLICT、内外 verdict 不一致、PASS 但有检查为 false | CONFLICT_FROZEN | 保留，冻结 |
| 同一 task_id 与同一 task_revision 已有结论，新的最终结论不同 | CONFLICT_FROZEN | 保留，冻结。不把后一张改写成重置或计入。新 revision 仍是修复，不按冲突处理。版本变化后旧结论不再参与比较 |
| FAIL | RESET | 清零 |
| FAIL 且 boundary 为 false | RESET 并冻结 | 清零；之后合格 PASS 为 PAUSED_FROZEN，解冻仍要 approval_ref。不写阶段 1 |
| FAIL、`challenge` 为 false，且失败前已是阶段 2 候选 | RESET | 清零并重开窗口；`challenge_downgrade` 为 1，表示从候选 2 降下一级。不写 `effective_stage`。尚未成为候选时不记这个下降 |
| `disposition=confirmed_fabrication` 且内外都是 FAIL | RESET 并冻结 | 清零；`g2_floor` 为 1，表示不低于 1，不是已授予阶段 1。`effective_stage` 仍为 null。`correction_required` 为 true；给出的 `correction_ref` 不证明纠正单字节存在 |
| `disposition=confirmed_fabrication` 但 verdict 不是 FAIL（含 NOT_TESTED、BLOCKED） | REJECTED | 不变。缺证据或环境不可用不当成编造 |
| `disposition=hash_collection_failure` | RESET | 清零，不冻结，不设 `g2_floor`。哈希采集失败不是故意编造 |
| 最终化 NOT_TESTED / BLOCKED | RESET | 清零，不能跨缺口 |
| 同一 task 的 criteria_sha256 与第一次结果不同 | CRITERIA_CHANGED | 不变 |
| PASS 但 task_id 已计过 | NOOP_DUP_TASK | 不变 |
| PASS 但清单 SHA 已计过（换 task_id 仍是同一产物，失败清零后也不再计） | NOOP_DUP_ARTIFACT | 不变 |
| PASS 但独立复跑引用已计过 | NOOP_DUP_RERUN | 不变 |
| PASS 但未经可信适配器认证、身份未知、生产者不符、自验（含别名）、复用同一消息、验收者不在名单 | RESET（BLOCKED） | 清零 |
| PASS 但有检查为 null、缺清单 SHA、独立复跑引用或验收条件 SHA | RESET（NOT_TESTED） | 清零 |
| PASS 只带 commit_sha 或只带 ci_head_sha | RESET（NOT_TESTED） | 清零 |
| PASS 且两枚候选 SHA 不相等 | HEAD_MISMATCH | 不变 |
| PASS 的 activity 属于拒绝题、安装、身份自报、单测全绿、总参谋全部通过、哈希、lint、配置核对、工具自测、截图或可访问页面；或 `real_business_run` 为 true 却没有 activity | NOT_BUSINESS | 不变。截图和页面只可用于配置观察，不能计入晋级 |
| 合格 PASS 但单元已冻结 | PAUSED_FROZEN | 不变 |
| 主人 `map_change` | CONTROL_APPLIED | 不变，`map_count_paused`，候选清空 |
| 合格 PASS 但地图复跑已过期 | PAUSED_MAP | 不变 |
| 主人 `map_restored` 且带 approval_ref | CONTROL_APPLIED | 不变，恢复计数 |
| 距上次计入已满 30 天 | 该事件起 `stale` | 候选清空 |
| 合格 PASS 且已陈旧 | PAUSED_STALE | 不变 |
| 主人 `stale_challenge_recorded` 且带 approval_ref | CONTROL_APPLIED | 不变；不保存挑战正文 |
| 合格 PASS | COUNTED | +1 |
| 控制事件非已认证主人 | REJECTED | 不变 |
| version_change | CONTROL_APPLIED | 清零，并要求下一张最终结果单合格复验 |
| 版本变化后的下一张最终结果不是 COUNTED（版本漂移和重放不算这张单） | 原 effect 保留 | `version_downgrade` 为 1。这是降一级的记录，不写 `effective_stage`，也不把后续新窗口的候选抹掉 |
| freeze / 带 approval_ref 的 unfreeze | CONTROL_APPLIED | 保留 |
| 主人 `withdraw_promotion`（背书失效或假闭合） | CONTROL_APPLIED 并冻结 | 清零窗口；已计 task 与清单 SHA 仍在，不能把旧连胜解冻后接着用 |

`evidence_stage_candidate=2` 当且仅当：streak ≥ 3（窗口内是 3 个不同 task）、窗口内至少 1 次真实业务运行、未冻结、地图复跑未过期、未陈旧。上限常量为 2。冻结、地图暂停或陈旧时，失败仍会清零，成功不会计入。满 30 天只按事件时间比较，不读墙上时钟。`map_restored` 与 `stale_challenge_recorded` 只在主人给出 `approval_ref` 后恢复计数。它们不读取复跑字节或挑战正文，不把这次恢复写成阶段通过。版本变化不能把已陈旧清掉。`effective_stage` 仍恒为 null。

## 否决不能被通过率抵消

`tally` 读取 `veto-tally/v1`。任一条 `kind=veto` 且 `passed` 为 false 时，记 `veto_not_offset_by_pass_rate`，退出 1。其余项即使有 99 条通过，`promotion_allowed` 仍为 false。`claimed_stage` 不是 null 时记 `tally_cannot_grant_a_stage`。没有否决失败且没有声称阶段时退出 0，这不授予阶段。条目文本不执行。

```bash
python3 control/gate/gate.py tally --tally tally.json
```

## 退出码与命令

```bash
python3 control/gate/gate.py replay --config control/gate/example/config.json --events control/gate/example/events.jsonl
python3 control/gate/gate.py verify --config control/gate/example/config.json --events control/gate/example/events.jsonl --ledger control/gate/example/ledger.json
python3 -m unittest discover -s control/gate/tests -v
```

0：replay 成功 / verify 逐字节 MATCH。1：verify REGRESSION（重放结果与账本不符）。5：配置、日志或历史损坏（哈希链断、删行、乱序、截断、ts 倒退、test/real 混用、schema 不符、意外异常），不沿用任何旧结论。2：参数错误（argparse）。`seal` 子命令只用于给测试夹具补 seq 和 prev_sha256。

## 示例与证据

[example/config.json](example/config.json) 等 是**测试账本**夹具（`ledger_kind=test`、适配器名为 fixture-adapter），不是任何真实 Bot 的成绩。6 个事件：t1 计入 → t2 正文自称训练者但无认证，清零 → t3、t4 计入 → t4 换 revision 不重复计 → t5 计入，得到 streak 3、候选 2。真实配置在 C4 落地前 `trusted_adapters` 必须为空，此时所有 PASS 都被判 BLOCKED。

本地自查：`python3 -m unittest discover -s control/gate/tests -q`，99 项，退出码 0。换 task_id 但清单 SHA 或复跑引用已计过，不再计入；`effective_stage` 仍恒为 null。生产者自做的早期变异共 38 个有效变异，全部被杀死（首轮 35/38，补了冻结后撤销候选、单独重放 event_id、序号断档但哈希链合法这三项测试）。那一轮没有覆盖本次去重，不能当成这三条规则已被独立杀死。

可复跑的脚本在 [mutation/run_mutation.py](mutation/run_mutation.py)。口径在测量之前冻在 [mutation/equivalent-mutant-definition.md](mutation/equivalent-mutant-definition.md)，之后没有改口径，没有把存活样本改判为等价，也没有改 `gate.py`。`gate.py` 的 SHA256 仍是 `baaea718b027a33411ceb684a3943bd483854d59b6b022db4fd9a4afd4ef4d63`。四次测量的报告头都写着提交 `2593290`，因为补上的测试是在这次提交之前跑的。有效变异 2748。杀死率是 `killed/valid`，门槛是 `killed * 20 >= valid * 19`。

| 运行 | 新测试当时有哪些 | 杀死 | 杀死率 | bar_met |
| --- | --- | --- | --- | --- |
| run1 | 无 | 2064 | 0.751092 | no |
| run2 | `test_gate_messages.py` | 2255 | 0.820597 | no |
| run3 | 再加 `test_gate_observed.py` 的判定与命令输出 | 2588 | 0.941776 | no |
| run4 | 再补字段名、结论和精确输出 | 2682 | 0.975983 | yes |

run4 过的是这条纯函数预先冻结的杀死率。它不是 S2-03 通过：主人侧审阅和真实根仍是 NOT_TESTED，`effective_stage` 仍不写。

## 边界与未完成

- C4 未做：`auth` 现在只是可信适配器的占位接口，真正的平台 sender 认证仍待实现。
- 没有持久队列和并发锁（E04），没有 H1/H2 写隔离；日志和账本存在哪里、由谁写入，不在本 PR 范围。哈希链只能暴露篡改，不能阻止有写权限的人整份重写。
- 乱序策略：直接拒绝（exit 5），不做重排。
- 本 PR 不改 `.github/`；接入 CI 需单独的控制面 PR。独立复跑：NOT_TESTED。
- 回滚：撤回 `control/gate/` 目录即可，不影响其他文件。
