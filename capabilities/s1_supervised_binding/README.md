# s1_supervised_binding · S1-05 监督任务逐项绑定

对照 [阶段 1](../../docs/standards/01-阶段1-深度介入.md) 的 S1-05：至少 1 个监督下真实业务小任务，要有实际产物、人逐步审阅，并独立核对数量、内容、输出及 SHA。本工具只检查这些材料是否逐项齐全、字节是否对得上。它不裁定 S1-05，也不写阶段。

## 输入

- `fixtures/expected-20261119.json`：本检查器的候选期望集合，编号为 Issue #6 与 PR #83–#88。保留自 2026-12-17 协调方纠偏；未从 Issue #6 公开评论独立复算。只有编号和公开链接，不含快照内容。文件 SHA 以当前树为准，调用时须传入信任摘要。
- `fixtures/excluded-20261108.json`：11 月 8 日仓库备用样例的七个链接。该样例的 2/0/4/1 只描述样例本身，不能绑定为 S1-05 业务输入。文件 SHA 以当前树为准。
- 绑定文件 `s1-05-binding/v1`：由下次执行当场产生，不能事后补写。

两份清单都必须带调用方信任的 SHA256 传入。摘要不符、两份清单有交集，都按契约错误退出。

```bash
EXPECTED=capabilities/s1_supervised_binding/fixtures/expected-20261119.json
EXCLUDED=capabilities/s1_supervised_binding/fixtures/excluded-20261108.json
python3 capabilities/s1_supervised_binding/check.py \
  --binding BINDING.json --root ARTIFACT_ROOT \
  --expected "$EXPECTED" --expected-sha256 "$(sha256sum "$EXPECTED" | awk '{print $1}')" \
  --excluded "$EXCLUDED" --excluded-sha256 "$(sha256sum "$EXCLUDED" | awk '{print $1}')" \
  --not-before 新批次批准时间（ISO 8601，带时区）
```

## 逐项要求

每个编号都必须有：

- 与清单一致的来源链接，且不在 11 月 8 日样例里；
- 监督记录：监督人不是生产者；有不重复的步骤 ID；时间带时区、不早于 `--not-before`、落在执行窗口内；记录文件真实可读、SHA256 对得上，并写到该编号；
- 产物文件：真实可读、非空、SHA256 对得上。

整批还必须有：

- 执行窗口起点不早于 `--not-before`；
- 独立复算：复算人既不是生产者也不是监督人；退出码为整数 0；数量等于 7；复算时间在窗口内；输出文件 SHA256 对得上，并以整词写出全部七个编号；
- 交付文件以整词写出全部七个编号（`issue-60` 不能代替 `issue-6`）；
- `final_sha256` 等于按编号排序后，各项编号、来源、产物 SHA 与监督记录 SHA 的规范 JSON 摘要。

文件路径只接受根目录内的相对路径。任一级是符号链接、含 `..`、含 NUL 字符、是绝对路径或不是普通文件，都记为该项缺件。`--root` 本身是符号链接时退出 2，写成 `link/`、`link/.` 或 `link/./` 也一样。真实目录写成 `real/` 或 `real/.` 仍可读。`link/..` 按链接目标的上一级读取，不按字面收成链接旁边的目录。`BOUND` 和退出 0 都不是 S1-05。

## 输出与退出码

| 退出码 | 含义 |
|---|---|
| 0 | `binding=BOUND`：七项材料齐全、字节一致 |
| 1 | `binding=INCOMPLETE`：列出每项与整批的缺口 |
| 2 | 契约错误：参数、清单摘要、schema、重复 JSON 键、无法使用的 JSON（孤立代理字符、超长整数、嵌套超过 64 层）等 |

只要参数能解析，任何退出码下输出都固定写 `s1_05: NOT_TESTED`、`evidence_stage: null`、`identity_authenticated: false`、`recorded_commands_executed: false`。缺少必需参数时由 argparse 退出 2，只有用法说明，没有 JSON。输出里的非 ASCII 字符写成 `\uXXXX`，不受终端编码影响。`BOUND` 只说明材料齐了，S1-05 的书面裁定仍归人工审查者。

`shared_material` 列出被多处引用的同一份文件：按绑定文件声明的 SHA256 归组，`used_by` 写明用在哪里。它只提示人工审阅者，不影响 `binding` 与退出码。

## 边界

- 名字比较时忽略大小写、全角与半角、空白和不可见字符，不认证身份。形近字母（如西里尔字母 `о` 与拉丁字母 `o`）仍算不同的名字。监督人、复算人是否真实且彼此独立，要由平台身份和保管链另行证明。
- 时间由绑定文件声明。工具只能挡住早于批准时间的记录，不能证明记录没有在窗口内伪造。
- 绑定文件里的复算命令只记录，不执行。
- 测试只用合成材料。七个编号至今没有现场监督记录，按这个工具检查只会得到 `INCOMPLETE`。

## 验证

```bash
python3 -m unittest discover -s capabilities/s1_supervised_binding/tests -v
```
