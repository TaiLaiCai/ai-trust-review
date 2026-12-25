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

只读，不执行文件、清单或日志中的命令，不联网，不修改证据/信用账本。包根是显式授权输入，不允许把不受信提交中的路径直接当作授权；本工具没有提供OS沙箱、H1/H2、持久快照或并发写隔离。检查期间应保持包静止；PASS只证明本次读到的字节。依然需要可信来源、独立验收、头提交绑定和实际平台读回。

## CI 健康窗口

[ci_window.py](ci_window.py) 读取 `ci-window/v1`。日期按 `Asia/Shanghai` 的日历日计算，不读墙上时钟。某一天至少有一次 `success`，并且没有失败、取消、超时、`action_required`、`stale` 或尚未结束的运行，这一天才算健康。缺一天，或最近一天不健康，当前连续天数就在那里断开。红色运行的 id 留在 `red_run_ids`，后来的成功不删掉它。

每条运行都带 `event` 和 `head_branch` 时，七日窗口只数门控自己的 CI：`main` 上的 `push` 和 `schedule`。`pull_request` 是候选。它的失败留在 `candidate_red_run_ids`，后面的成功不删掉这些 id，`business_pass_count` 与 `stage4_credit` 都是 0。`workflow_dispatch` 和其他分支不补门控日。没有事件字段的日志是 `denominator=unclassified`。有事件字段时连续天数只数 `main` 上的 `push` 和 `schedule`。两种日志的 `gate_window_met` 都是 `NOT_TESTED`，那个天数不声称窗口已经满足。日志里没有演练标记，`drill_observed` 为 `NOT_TESTED`。

同一测试在 14 天内通过/失败来回变了至少两次，记 `flaky`。同一提交先失败再通过，记 `rerun_does_not_erase`，失败仍留在序列里。日志里的 `success` 不是 GitHub 运行。`runs_observed` 恒为 `NOT_TESTED`，`window_met` 恒为 false，`gate_window_met` 恒为 `NOT_TESTED`。`healthy_streak_days` 仍是这份日志按日历算出的天数。可读日志的退出码是 1。`m2_granted` 与 `stage_granted` 恒为 false，`s2_judgment` 恒为 `NOT_TESTED`。日志正文不执行。日志 JSON 嵌套超过 64 层时退出 5，不授予窗口。

```bash
python3 capabilities/evidence_package/ci_window.py log.json
```

## 地图与回滚

功能地图见 [feature-map.json](feature-map.json)，覆盖契约解析、描述符边界、真实摘要核验、资源预算、只读与CLI。

本次无生产写入；回滚为撤回本PR新增能力及CI job，保留原始失败和回执。不得回滚其他Agent工作区。版本1的契约先冻结在本PR，改变格式/门槛应另开版本和独立PR。

## 当前验收状态

本地执行者复跑已完成；能力PR不修改自己的CI工作流，回归作业接入由单独控制面PR审阅。PR Checks必须区分基础契约检查与能力回归；旧提交的双作业绿灯不能继承给当前候选。独立主体复跑待完成（NOT_TESTED），不能自签验收、关闭A级闭环或计业务连胜。Linux CI与macOS本地均执行同一CLI；Windows不支持当前描述符实现。
