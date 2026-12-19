# s2_baseline_lock · S2-01 阶段 1 基线锁定

对照 [阶段 2](../../docs/standards/02-阶段2-自证正确.md) 的 S2-01：阶段 1 基线完整，能力与版本锁定；非本能力的成绩不迁入。本工具分成两层，不能混读：

1. **结构锁定**：锁定 JSON 是否写明同一能力、同一版本、具名 ruler，以及自报的 S1-01～S1-08 均为 `CLOSED`；清单是否带有主人书面闭合的正向短语，且没有未闭合、限域通过或已撤回用语。否定句、问句、历史引用、条件句、「只要」、「一旦」、「只有」、「假设」、「即使」、「即便」、「无论」、「不管」、「等到」、「可能」、「希望」、「当…时」、「预计」、「待」、「待确认」、据称/据说/传闻、建议、「计划写成」或「除非」里的闭合短语不算证据。
2. **S1 报告有效**：本工具不读取 S1 报告原件，不核 ruler 身份，也不代替主人对 S1 的书面裁定。退出码 0 只表示结构锁定字段齐全，不表示 S1 报告已经有效。

当前仓库清单 [watch/s1-ruling-checklist.md](../../watch/s1-ruling-checklist.md) 写明「S1 限域通过」且「S1-01～08 仍未闭合」。对该清单运行本工具，即使锁定文件把八项都写成 `CLOSED`，也只能得到 `BLOCKED`。

## 输入

- `--s1-checklist` 与 `--s1-checklist-sha256`：S1 裁定清单的路径和调用方信任的 SHA256。摘要不符按契约错误退出。
- `--lock`：`s2-01-lock/v1` 锁定文件。须写明 `capability`、`capability_version`、`standard_version`（必须是 `TRUST-REVIEW-1.0`），以及 `s1_report`（同一能力、同一版本、具名 ruler、S1-01～S1-08 均为 `CLOSED`）。

```bash
python3 capabilities/s2_baseline_lock/check.py \
  --lock LOCK.json \
  --s1-checklist watch/s1-ruling-checklist.md \
  --s1-checklist-sha256 "$(sha256sum watch/s1-ruling-checklist.md | awk '{print $1}')"
```

## 失败关闭

- 清单为空，或缺少正向闭合短语（`S1 八项均已由主人书面闭合` 或 `S1-01～08 已闭合`）；否定句、问句、历史引用、条件句、「只要」、「一旦」、「只有」、「假设」、「即使」、「即便」、「无论」、「不管」、「等到」、「可能」、「希望」、「当…时」、「预计」、「待」、「待确认」、据称/据说/传闻、建议、「计划写成」或「除非」里的同一短语不算闭合证据；
- 清单仍写未闭合、尚未闭合、仍开放、已撤回，或出现「限域通过」（不要求同文再写 `S1-01～08`）；匹配前先做 NFKC、去掉不可见格式字符、去掉 HTML 注释与标签、解码 HTML 实体、展开 markdown 链接与图片并去掉强调记号和方括号、去掉组合附加符号，去掉汉字之间的空白，并去掉汉字之间的顿号、逗号、斜线或间隔号，避免 `限**域**通过`、`限<span>域</span>通过`、`限&#22495;通过`、`限́域通过`、`限 域通过`、`限、域通过` 或用 markdown 链接把「限域通过」拆开这类写法漏检；
- 能力或版本未锁定，或与锁定文件内自报的 S1 报告字段不一致；
- 从其他能力迁入成绩；
- 任一门不是 `CLOSED`，或缺少具名 ruler；
- 锁定文件把 `evidence_stage` 或 `effective_stage` 写成非 null，把 `s2_unlocked` 写成 true，把 `s2_01` 写成 `PASS` 等非 `NOT_TESTED` 值，自称 `baseline`，或把 `identity_authenticated` 写成 true。

## 输出与退出码

| 退出码 | 含义 |
|---|---|
| 0 | `baseline=LOCKED`：结构锁定字段齐全，且清单含正向闭合短语。这不是 S1 报告有效，也不是 S2 通过 |
| 1 | `baseline=BLOCKED`：列出缺口 |
| 2 | 契约错误：摘要、schema、FIFO、重复 JSON 键等 |

任何退出码下：`s2_unlocked` 为 false，`evidence_stage` 与 `effective_stage` 为 null。退出码 0 时 `s2_01` 仍是 `NOT_TESTED`；退出码 1 时 `s2_01` 为 `BLOCKED`。S2-01 的书面裁定仍归人工审查者。

## 边界

- 名字只按字符串比较，不认证 ruler 身份。
- 清单用语按固定短语识别。否定前缀、问句、历史引用、条件句、「只要」、「一旦」、「只有」、「假设」、「即使」、「即便」、「无论」、「不管」、「等到」、「可能」、「希望」、「当…时」、「预计」、「待」、「待确认」、据称/据说/传闻、建议、「计划写成」、「除非」和「已撤回」按失败关闭处理；这些写法里的闭合短语不能代替当前书面闭合。
- 测试只用合成锁定文件；对真实清单的用例断言当前仍阻塞。
- 本能力不开始 S2-02～S2-08 的连胜计数。

## 验证

```bash
python3 -m unittest discover -s capabilities/s2_baseline_lock/tests -v
```
