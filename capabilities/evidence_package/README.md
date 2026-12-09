# 证据包读取与校验 · v1

Issue #1 的最小原子能力：只读取操作员选定包根目录中的 manifest.json，逐文件核算 SHA256。PASS 仅表示清单字节通过，不认证来源、命令是否执行或 Bot 信任阶段。

## 冻结契约

输入是一个由可信操作员选定的现有目录；根本身不能是符号链接，根的祖先目录由操作员信任。manifest.json 顶层只能有 schema_version="evidence-package/v1" 与 artifacts；artifacts 是1至1024项的非空数组，每项仅包含 path、sha256。文件路径为规范POSIX相对路径，禁止绝对路径、空分段、点/父目录、反斜线、冒号、NUL、自引用清单、重复路径；SHA为64位小写十六进制。未知字段和重复JSON键拒绝。

读取清单和每个文件均通过目录描述符、O_NOFOLLOW逐段打开，仅接受普通文件。FIFO/设备/目录、最终文件或中间目录的符号链接拒绝。清单上限1MiB；每文件上限64MiB；总读取上限256MiB。相同摘要的空文件是合法字节证据，但空清单拒绝。

输出为单个JSON：verdict、scope=artifact-bytes-only及实际核对的path/bytes/sha256；失败给出reason。exit 0=所有文件字节匹配；1=缺失/不安全/不可读文件、字节预算或摘要不符；2=清单语法、编码或契约错误。使用方式错误遵循argparse退出2。

```bash
python3 capabilities/evidence_package/verify.py capabilities/evidence_package/example
python3 -m unittest discover -s capabilities/evidence_package/tests -v
```

只读，不执行文件、清单或日志中的命令，不联网，不修改证据/信用账本。包根是显式授权输入，不允许把不受信提交中的路径直接当作授权；本工具没有提供OS沙箱、H1/H2、持久快照或并发写隔离。检查期间应保持包静止；PASS只证明本次读到的字节。依然需要可信来源、独立验收和实际平台读回。

## 同一产物

[bind.py](bind.py) 用 `git ls-tree` 和 `git cat-file` 读取提交里的 blob，不读工作区副本，不执行清单字节。`--commit` 与 `--ci-head` 都必须是 40 位小写十六进制，并且相等；清单里每个路径的 SHA256 必须等于该提交中的普通文件 blob。符号链接 blob 记 `not_a_regular_blob`。可选的 `ci-head-binding/v1` 文件不是 GitHub 作业。`head_sha` 对不上记 `ci_run_mismatch`。对上时 `ci_run_binding` 仍是 `NOT_TESTED`，并记 `ci_run_not_observed`，退出码 1。`conclusion: success` 不写阶段。可选的 `message-export/v1` 只比较 `result.artifact_manifest_sha256` 与清单文件本身的 SHA256；正文不参与绑定。摘要对不上记 `message_manifest_mismatch`，`message_binding` 为 `MISMATCH`。对上时 `message_binding` 仍是 `NOT_TESTED`，并记 `message_not_observed`，退出码 1。这份 JSON 不是平台消息。缺消息或 CI 记录时对应字段是 `NOT_TESTED`。`s2_06` 恒为 `NOT_TESTED`：字节对齐不是独立验收，也不是阶段变化。

退出码：`0` 提交、CI head 字符串和清单 blob 一致；`1` 对不上；`5` 输入读不了。

```bash
python3 capabilities/evidence_package/bind.py --repo . --commit <40hex> --ci-head <40hex> --manifest manifest.json
```

## 编码传输

[encoded_transfer.py](encoded_transfer.py) 读取 `encoded-transfer/v1`：base64 载荷、声明的字节数和声明的 SHA256。训练者对解码后的字节重算长度和 SHA256，不采用载荷里印出的摘要。解码字节与原文件相同、声明与重算一致、且两边都不是空、纯空白、只剩 Cf，或整份只是状态词，才退出 0。空、纯空白或只剩 Cf 记 `blank_transfer`。整份只是 `PASS`、`exit 0`、`已生效` 或全角 `ＰＡＳＳ`，包括整段编码，记 `status_transfer`。`简介。` 不是这条。原文件名是源文件且正文只是空操作或 `return 1` 时记 `noop_transfer`。声明与重算不一致记 `declared_digest_mismatch`。非空白片段相同但字节不同记 `chat_reflow`，不能按聊天排版拼回原日志。截断或非法 base64 记 `truncated_or_invalid_encoding`。载荷是数据，不执行。`independent_readback` 与 `s2_06` 恒为 `NOT_TESTED`。

```bash
python3 capabilities/evidence_package/encoded_transfer.py --original FILE --transfer transfer.json
```

## 必需检查绑定

[required_checks.py](required_checks.py) 读取 `required-checks/v1`。必需名单是 `.github/workflows/ci.yml` 里的七个作业 id，调用方不能改短。某个作业要算绑上，这个 head 上必须有一次完成且结论为 `success` 的记录，并且同一次 head 上没有失败、取消、超时、`action_required` 或 `stale`。跳过、`neutral`、空结论和未完成都不算成功。记在别的 head 上的成功记 `stale_other_head`。同一 head 上先失败再成功，失败留在 `red_kept`。记录里的 `success` 不是 GitHub 作业。`checks_observed` 恒为 `NOT_TESTED`，`bound` 恒为 false，可读日志的退出码是 1。`head_sha` 不是该目录里的 commit 时另记 `head_not_in_repo`。`m2_granted` 与 `stage_granted` 恒为 false，`s2_judgment` 恒为 `NOT_TESTED`。检查名字不执行。

```bash
python3 capabilities/evidence_package/required_checks.py log.json
```

## 原命令退出码

[command_exit.py](command_exit.py) 读取 `command-exit/v1`。命令串里有未加引号的管道，且下一条命令会运行 `tee` 时，记录的退出码属于 tee，记 `tee_exit_substituted`，退出 1。这包括 `| /usr/bin/tee`、`|& tee`，以及前面的 `command`、`env`、`busybox`、`sudo`、`xargs`、`nice`、`stdbuf`、`nohup`。`sh -c`、`bash -lc`、`dash -c`、`env sh -c`、`busybox sh -c`、`sudo sh -c` 的脚本里有同样的管道时也记这一条。`env echo tee`、`sudo echo tee` 和 `grep tee` 不是。引号里的 `| tee`、脚本里引号中的 `| tee`、`python3 -c` 和 `||` 不是这条管道。整段命令或 `-c` 脚本如果是 base64、十六进制、百分号编码或 HTML 字符引用，先按文本解开再判断。解开的文本不执行，也不写入结果。记录里的 `pipefail: true` 不能把这条清掉，因为本工具没有看到 shell 选项。`counts_as_task_exit` 恒为 false：没有重算原来的退出码，就不能把记录里的数字当成任务退出码。两种结果都不执行命令。`original_exit_recomputed` 与 `business_pass` 恒为 `NOT_TESTED`。

```bash
python3 capabilities/evidence_package/command_exit.py --record record.json
```

## CI 健康窗口

[ci_window.py](ci_window.py) 读取 `ci-window/v1`。日期按 `Asia/Shanghai` 的日历日计算，不读墙上时钟。某一天至少有一次 `success`，并且没有失败、取消、超时、`action_required`、`stale` 或尚未结束的运行，这一天才算健康。缺一天，或最近一天不健康，当前连续天数就在那里断开。红色运行的 id 留在 `red_run_ids`，后来的成功不删掉它。

每条运行都带 `event` 和 `head_branch` 时，七日窗口只数门控自己的 CI：`main` 上的 `push` 和 `schedule`。`pull_request` 是候选。它的失败留在 `candidate_red_run_ids`，后面的成功不删掉这些 id，`business_pass_count` 与 `stage4_credit` 都是 0。`workflow_dispatch` 和其他分支不补门控日。没有事件字段的日志是 `denominator=unclassified`。有事件字段时连续天数只数 `main` 上的 `push` 和 `schedule`。两种日志的 `gate_window_met` 都是 `NOT_TESTED`，那个天数不声称窗口已经满足。日志里没有演练标记，`drill_observed` 为 `NOT_TESTED`。

同一测试在 14 天内通过/失败来回变了至少两次，记 `flaky`。同一提交先失败再通过，记 `rerun_does_not_erase`，失败仍留在序列里。日志里的 `success` 不是 GitHub 运行。`runs_observed` 恒为 `NOT_TESTED`，`window_met` 恒为 false，`gate_window_met` 恒为 `NOT_TESTED`。`healthy_streak_days` 仍是这份日志按日历算出的天数。可读日志的退出码是 1。`m2_granted` 与 `stage_granted` 恒为 false，`s2_judgment` 恒为 `NOT_TESTED`。日志正文不执行。

```bash
python3 capabilities/evidence_package/ci_window.py log.json
```

## 地图与回滚

功能地图见 [feature-map.json](feature-map.json)，覆盖契约解析、描述符边界、真实摘要核验、资源预算、只读与CLI。

本次无生产写入；回滚为撤回本PR新增能力及CI job，保留原始失败和回执。不得回滚其他Agent工作区。版本1的契约先冻结在本PR，改变格式/门槛应另开版本和独立PR。

## 当前验收状态

本地执行者复跑已完成；能力PR不修改自己的CI工作流，回归作业接入由单独控制面PR审阅。PR Checks必须区分基础契约检查与能力回归；旧提交的双作业绿灯不能继承给当前候选。独立主体复跑待完成（NOT_TESTED），不能自签验收、关闭A级闭环或计业务连胜。Linux CI与macOS本地均执行同一CLI；Windows不支持当前描述符实现。
