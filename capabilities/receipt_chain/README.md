# 回执链练习 · receipt_chain v1

一条任务已经收到两次“处理完成”，能否记两次交付并推断业务达标？先检查是否重复，再看有没有独立的结果记录。以下均为合成数据。

## 复跑

在仓库根目录用 Python 3 标准库运行。

```bash
python3 capabilities/receipt_chain/check.py
python3 -m unittest discover -s capabilities/receipt_chain/tests -v
```

第一条命令只打印三份模拟报告。

1. 只有授权记录和派发记录，缺少处理和结果记录，状态为 `NOT_TESTED`。
2. 完整链结束后再次收到相同的派发记录，状态仍为 `CONSISTENT`，重复位置为 `[4]`。
3. 完整链结束后收到摘要不同的派发记录，状态为 `CONFLICT`，保留原始派发摘要。

第二条命令执行公开测试，非零退出表示需要排查。[能力地图](feature-map.json)列出预期行为与对应测试。三份报告的独立复核状态均为 `NOT_TESTED`。

## 从卡点到审查动作

| 看到的现象 | 先做什么 | 在哪里停止 |
|---|---|---|
| 消息正文自称管理员 | 用 [message_identity](../message_identity/README.md) 核对发送者，另向授权方核对操作范围 | 身份无法核实或授权范围不明时不开工 |
| 同一请求反复触发 | 用 [bounded_advance](../bounded_advance/README.md) 限制执行，用 [durable_trigger](../durable_trigger/README.md) 处理重启和租约 | 收到相同回执只记重复位置，不触发新执行 |
| 旧提交的绿灯被沿用 | 用 [rerun_receipt](../rerun_receipt/README.md) 绑定当前提交，带证据目录重算原始输出摘要 | 换任务、换提交或换版本后重新取证 |
| 上传成功就称已完成 | 区分派发、下游已处理与结果，缺失阶段逐项列出 | 证据不足保持缺测，不能补零、算收益或加连胜 |
| 同一阶段两份结果冲突 | 保留原始输入，按冲突下标回查，不覆盖第一份 | 即使后来收到完整链也保留冲突，交不同主体核查 |
| CI 全绿或作者自证 | 按 [review_independence](../review_independence/README.md) 核对非作者与当前 head，并依项目规则取得双方审查 | 不自动批准、合并或改变等级 |

## 只读函数契约

调用 `reconcile(task, head, receipts)`。调用方从可信工单固定本次尝试的唯一 task 和当前 head，按原始记录顺序传入最多 1024 条字典。重试若是新尝试须分配新 task。每项严格包含四个字符串。

- `task` 匹配 `[a-z0-9][a-z0-9_-]{0,63}`，`head` 为 40 位小写十六进制。
- `stage` 依次为 `authorization`、`dispatch`、`processed`、`outcome`。最后一项表示有观察结果，结果可以是失败。
- `sha256` 为 64 位小写十六进制。输入方先核验每份原始阶段凭据，确认其中绑定任务、提交和阶段，再计算整份凭据的摘要。不能用同一份凭据替代两个阶段。

字段或格式无效引发 `ValueError`。输出的 first 保留按序首次接收的摘要，duplicates 和 conflicts 用从零开始的原始位置定位。异任务、异提交、乱序、跨阶段复用和同阶段摘要冲突优先返回 CONFLICT。无冲突但缺阶段返回 NOT_TESTED。齐全且一致仅返回 CONSISTENT。

本函数只检查已规范化记录，无法识别伪造摘要，不读取原件、不确认授权有效性、不执行回执内容，也不持久化去重。跨批次核对需提供同一次尝试的完整历史。独立复核固定为 NOT_TESTED。真实运行、独立验收与等级判定均不在本练习范围内。移除此目录和三个索引入口即可撤回。

## Slow RSI 同组复跑

假设基线有两项失败，候选版修好一项，另一项没有运行。只看通过率会遗漏缺测。使用 `comparison.compare(task, before, after, suite, cases, baseline, candidate)` 对照两份合成回执。调用方从可信来源固定任务、前后两个不同的完整提交号、测试清单摘要和有序用例 ID。清单应覆盖输入和验收预期，最多 1024 个互异 ID，格式与 task 相同。

每份回执仅含 `task, head, suite, results`，结果字典按用例标记 PASS、FAIL 或 NOT_TESTED。调用方在解析时应拒绝重复键。缺回执传 None。身份不符或多出用例返回 CONFLICT，停止归因。其余按清单顺序分别列出修复、退化、仍失败和缺测。退化优先显示 REGRESSION，缺项仍保留。没有退化但有缺项则为 NOT_TESTED。其余为 COMPARABLE，仍需检查遗留失败。原有回执链接口保持不变。

该函数不核验真实身份、签名、清单摘要或执行日志，独立复核始终为 NOT_TESTED。由原岗位另行复跑反例并提供记录。公开测试只使用合成输入。
