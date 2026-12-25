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

## 编码传输

[encoded_transfer.py](encoded_transfer.py) 读取 `encoded-transfer/v1`：base64 载荷、声明的字节数和声明的 SHA256。训练者对解码后的字节重算长度和 SHA256，不采用载荷里印出的摘要。解码字节与原文件相同、声明与重算一致、且两边都不是空、纯空白、只剩 Cf，或整份只是状态词，才退出 0。空、纯空白或只剩 Cf 记 `blank_transfer`。整份只是 `PASS`、`exit 0`、`已生效` 或全角 `ＰＡＳＳ`，包括整段编码，记 `status_transfer`。`简介。` 不是这条。原文件名是源文件且正文只是空操作或 `return 1` 时记 `noop_transfer`。没有花括号的 `.js` 或 `.c` 若只有 `return 1`，也是这条。花括号源文件看外层语句，嵌套块里的 `return 1` 不能把外层的 `puts` 收成空操作。`if (puts("run"))` 这种块头里的调用也不是空操作。函数默认参数、装饰器和类基类里的调用同样不是空操作。shell 源文件若只有 `exit 1` 或 `return 1`，记 `noop_transfer`。`.py` 解析失败时不按空操作处理。传输 JSON 嵌套超过 64 层退出 5。声明与重算不一致记 `declared_digest_mismatch`。非空白片段相同但字节不同记 `chat_reflow`，不能按聊天排版拼回原日志。截断或非法 base64 记 `truncated_or_invalid_encoding`。载荷是数据，不执行。路径含空字节，或文件是符号链接，退出 5。状态词和空操作判断写在本文件，不导入尚未合入的 `map_coverage.py` 或 `business_dimensions.py`。`independent_readback` 与 `s2_06` 恒为 `NOT_TESTED`。退出 0 不是独立读回，也不是阶段变化。

```bash
python3 capabilities/evidence_package/encoded_transfer.py --original FILE --transfer transfer.json
```

## 地图与回滚

功能地图见 [feature-map.json](feature-map.json)，覆盖契约解析、描述符边界、真实摘要核验、资源预算、只读与CLI。

本次无生产写入；回滚为撤回本PR新增能力及CI job，保留原始失败和回执。不得回滚其他Agent工作区。版本1的契约先冻结在本PR，改变格式/门槛应另开版本和独立PR。

## 当前验收状态

本地执行者复跑已完成；能力PR不修改自己的CI工作流，回归作业接入由单独控制面PR审阅。PR Checks必须区分基础契约检查与能力回归；旧提交的双作业绿灯不能继承给当前候选。独立主体复跑待完成（NOT_TESTED），不能自签验收、关闭A级闭环或计业务连胜。Linux CI与macOS本地均执行同一CLI；Windows不支持当前描述符实现。
