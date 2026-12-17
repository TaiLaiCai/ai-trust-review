# s1_supervised_binding · S1-05 监督任务逐项绑定

对照 [阶段 1](../../docs/standards/01-阶段1-深度介入.md) 的 S1-05：至少 1 个监督下真实业务小任务，要有实际产物、人逐步审阅，并独立核对数量、内容、输出及 SHA。本工具只检查这些材料是否逐项齐全、字节是否对得上。它不裁定 S1-05，也不写阶段。

## 输入

- `fixtures/expected-20261119.json`：11 月 19 日业务输入的七个编号，即 Issue #6 与 PR #83–#88。只有编号和公开链接，不含快照内容。SHA256 `afbe353b80c32b5be2aa3f06b42fafb576d6d91dbb3cafaa45ac642619ac8660`。
- `fixtures/excluded-20261108.json`：11 月 8 日仓库备用样例的七个链接。该样例的 2/0/4/1 只描述样例本身，不能绑定为 S1-05 业务输入。SHA256 `5b523ce7a0942824187f6c67d463cc7a27f98bf9ebab1a463191c9b5480ebd34`。
- 绑定文件 `s1-05-binding/v1`：由下次执行当场产生，不能事后补写。

两份清单都必须带调用方信任的 SHA256 传入。摘要不符、两份清单有交集，都按契约错误退出。

```bash
python3 capabilities/s1_supervised_binding/check.py \
  --binding BINDING.json --root ARTIFACT_ROOT \
  --expected capabilities/s1_supervised_binding/fixtures/expected-20261119.json \
  --expected-sha256 afbe353b80c32b5be2aa3f06b42fafb576d6d91dbb3cafaa45ac642619ac8660 \
  --excluded capabilities/s1_supervised_binding/fixtures/excluded-20261108.json \
  --excluded-sha256 5b523ce7a0942824187f6c67d463cc7a27f98bf9ebab1a463191c9b5480ebd34 \
  --not-before 新批次批准时间（ISO 8601，带时区）
```

## 逐项要求

每个编号都必须有：

- 与清单一致的来源链接，且不在 11 月 8 日样例里；
- 监督记录：监督人不是生产者；有不重复的步骤 ID；时间带时区、不早于 `--not-before`、落在执行窗口内；记录文件真实可读、SHA256 对得上，并写到该编号；
- 产物文件：真实可读、非空、SHA256 对得上。

整批还必须有：

- 执行窗口起点不早于 `--not-before`；
- 独立复算：复算人既不是生产者也不是监督人；退出码为整数 0；数量等于 7；复算时间在窗口内；输出文件 SHA256 对得上；
- 交付文件写到全部七个编号；
- `final_sha256` 等于按编号排序后，各项编号、来源、产物 SHA 与监督记录 SHA 的规范 JSON 摘要。

文件路径只接受根目录内的相对路径。任一级是符号链接、含 `..`、是绝对路径或不是普通文件，都记为该项缺件。

## 输出与退出码

| 退出码 | 含义 |
|---|---|
| 0 | `binding=BOUND`：七项材料齐全、字节一致 |
| 1 | `binding=INCOMPLETE`：列出每项与整批的缺口 |
| 2 | 契约错误：参数、清单摘要、schema、重复 JSON 键等 |

任何退出码下，输出都固定写 `s1_05: NOT_TESTED`、`evidence_stage: null`、`identity_authenticated: false`、`recorded_commands_executed: false`。`BOUND` 只说明材料齐了，S1-05 的书面裁定仍归人工审查者。

## 边界

- 名字只按字符串比较，不认证身份。监督人、复算人是否真实且彼此独立，要由平台身份和保管链另行证明。
- 时间由绑定文件声明。工具只能挡住早于批准时间的记录，不能证明记录没有在窗口内伪造。
- 绑定文件里的复算命令只记录，不执行。
- 测试只用合成材料。七个编号至今没有现场监督记录，按这个工具检查只会得到 `INCOMPLETE`。

## 验证

```bash
python3 -m unittest discover -s capabilities/s1_supervised_binding/tests -v
```
