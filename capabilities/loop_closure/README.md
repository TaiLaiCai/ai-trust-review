# C6 闭环检测器 · loop_closure/v1

Refs APO-5 / docs/ROADMAP.md 第 5 项。把「闭环是否闭合」从 Bot 自述收成可执行检查：只认步骤证据，不认报告里的摘要状态。这是完整 C6 的检测组件之一，与 [control/loop_status](../../control/loop_status/README.md)（历史棘轮）互补：棘轮管「曾经闭合的键不得退回」，本组件管「本轮声称闭合是否有完整证据」。

## 冻结契约

同目录里被 importlib 加载的兄弟模块，最后一段必须是普通文件。符号链接、FIFO 或其他非普通文件不打开、不挂起；命令行退出 5 / `INPUT_ERROR`。这些文件的父目录仍由调用方信任。`detect.py --version` 仍只读本文件。本文件最后一段是符号链接、FIFO 或其他非普通文件时退出 5，不挂起。

本目录读入的 JSON 嵌套超过 64 层时退出 5 / `INPUT_ERROR`。64 层仍按原 schema 判定。本机解释器对更深的数组可能抛 `RecursionError`，GitHub Actions 上的解释器可能把更深的数组解析成功；显式上限让两种环境都失败关闭。这不是阶段变化。

`assess(report_raw, root, outputs, expected_head_sha, previous_loop_ids)` 返回 `(exit_code, canonical_json_bytes)`。引用文件从 `root` 目录读取，不跟随符号链接，不执行。调用方传入的 `root` 本身是符号链接时退出 5，写成 `link/`、`link/.` 或 `link/./` 也一样。真实目录写成 `real/` 或 `real/.` 仍可读。`link/..` 不先按字面收成链接旁边的目录，而是按链接目标的上一级读取。调用方交来的文件字节映射是输入错误。命令不跑，交来的输出字节不是一次现场运行，因此每一步都记 `output_not_observed`，退出码不是 0。不联网、不读时钟、不写状态。`--version` 打印 `v1` 与本文件自身 sha256。只用 Python 标准库。

- `report_raw`：闭环报告的原始 JSON 字节（≤1MiB，严格字段、拒绝重复键）。字段：`schema_version="loop-closure/v1"`、`head_sha`（40 位小写十六进制）、`producer`、`verifier`（字符串，可为空）、`status`（ informational，永不参与判定，输出里原样回显为 `status_ignored`）、`loops`（非空、唯一）、`steps`。每个 step 严格为 `id`、`command`（非空 argv）、`exit_code`、`output_sha256`、`citations`；每条 citation 严格为 `path`、`line`、`excerpt`。步骤超过 64，或引用合计超过 256，退出 5。
- `root`：引用文件所在目录。`outputs`：`{step_id: 原始输出字节}`，只核对摘要，不证明命令跑过。
- `expected_head_sha`：40 位小写十六进制 git 提交 SHA，缺省或格式错退出 5。检查器用 `git cat-file -t` 确认它在引用根目录里是 commit。对上格式但对象不在，记 `head_not_in_repo`。`previous_loop_ids`：历史上已报告过的闭环键列表。

| finding | 触发 |
|---|---|
| `empty_steps` | steps 为空；摘要 closed 不是证据 |
| `verifier_not_independent` | verifier 缺失（含纯空白、只剩被删掉的零宽字符），或与 producer 归一后同名。顺序是 NFKC，删掉 U+200B/U+200C/U+200D/U+2060/U+FEFF，空白段收成一个普通空格，去首尾空白，再 casefold。`producer` 在归一之前仍走原来的 `nonempty`，首尾空白直接是输入错误 |
| `stale_head_sha` | 报告 head 与受控期望不符（旧 SHA） |
| `head_not_in_repo` | 期望的 40 位 SHA 在引用根目录里不是 commit 对象。`git cat-file -t` 读类型，不检出 |
| `history_deleted` | 既往闭环键从当前报告 loops 中消失 |
| `step_failed` / `missing_output` / `output_digest_mismatch` | 步骤失败 / 无输出字节 / 输出 sha256 不符 |
| `output_not_observed` | 输出字节不是跑命令得到的。本检查不跑命令 |
| `missing_cited_file` / `line_out_of_range` / `misquoted_line` | 从目录读取引用文件。同一次检查里，同一路径只读一次。缺失 / 行号越界 / 行内容与 excerpt 不一致（逐字节精确比较，UTF-8，1 起始行号）。读到的引用文件合计超过 64MiB 时退出 5 |

退出码：`0` CLOSED_VERIFIED 在本检查里不会出现，因为输出没有被观察到是一次运行。`1` NOT_CLOSED（一次列出全部 findings）、`5` INPUT_ERROR（schema/输入错误，绝不与 1 混淆）。输出为键排序 canonical JSON、固定 LF，相同输入逐字节一致。`command_executed` 恒为 false。

本组件不认证 verifier 与 producer 是否真为不同主体。整段名字如果是 base64、十六进制、百分号编码或 HTML 字符引用，先按文本解开再比；解开后与对方相同仍是同一身份。编码不写入结果。不认证身份、不写等级、不替代独立复跑；producer/verifier 的真实分权按 [AGENTS.md](../../AGENTS.md) 由独立主体执行。退出 1 不是标准 06 所说的「所有闭环 closed」，也不是历史棘轮的 `NO_REGRESSION`。

## 地图覆盖 · loop-map/v1

`assess_map(map_raw, receipt_raw, expected_map_sha256, aliases=None, root=None)` 在 [map_coverage.py](map_coverage.py)。不联网、不读时钟、不执行 step 里的 command。`measured_source` 必须是 `相对路径<空格>64位sha256`，并且等于该普通文件的字节摘要，否则记 `measured_source_not_file`、`measured_source_absent`、`measured_source_sha_mismatch` 或 `measured_source_blank`。空文件和只有空白的文件是 `measured_source_blank`。整份文件只是 `exit 0`、`reproduced`、`PASS`、`已复现`、`NOT_TESTED`、`BLOCKED`、`CLOSED_VERIFIED` 这类状态词，或整段是这些词的编码，缺填充的 base64 也算，记 `measured_source_status`。实测来源的最后一段或中间目录是符号链接时不跟随，记 `measured_source_not_file`。调用方传入的 `root` 本身是符号链接时退出 5。状态词前后的 Cf，或全角字母，仍是这条。只剩 Cf 的文件是 `measured_source_blank`。更长的记录不是这条。源文件只是空操作或 `return 1` 记 `measured_source_noop`。文件不执行。步骤的 `command` 或 `expected` 单独成行，或冒号后的值正好是阶段已经生效的说法，包括编码形式，记 `step_claims_applied`。`exit 0` 和只提到尚未生效的句子不命中。解开的文本不写入结果。后一步读到与前一步相同的字节记 `same_measured`。两步指向不同文件、回执 ID 与地图一致时仍可退出 0。步骤命令点名的脚本、包目录或清单必须读到；没有文件或只是空操作记 `command_script_absent`、`command_script_noop` 或 `command_target_absent`。命令不执行。`command` 是列表时按参数边界保留，`bash -c` 后面那一个参数仍是脚本正文。同一次检查里同一路径只读一次、只判断一次空操作。步骤超过 64，或这次读到的文件合计超过 64MiB，退出 5。退出码：`0` NO_REGRESSION、`1` REGRESSION、`5` INPUT_ERROR。退出 0 只表示这次没有地图覆盖或独立性 finding，不表示闭环已闭合，也不是独立全量复跑。

- 地图严格为 `schema_version="loop-map/v1"`、`author`、`verifier`、`steps`。每个 step 严格为 `id`、`command`、`expected`、`measured_source`。
- 回执严格为 `schema_version="loop-map-receipt/v1"`、`map_sha256`、`steps`（每项只有 `id`）。回执 `map_sha256` 与调用方传入的 `expected_map_sha256` 都必须等于地图原始字节的 SHA256，否则 finding `stale_map_sha`。
- steps 为空 → `empty_steps`。地图或回执的步骤超过 64 → 退出 5。地图 id 集合与回执 id 集合必须相等，缺的记 `coverage_missing`，多的记 `coverage_extra`。`measured_source` 规范化后为空 → `missing_measured_source`。一段「stdout sha256 …」文字不是文件。
- 作者与验收者先去 Cf、再 NFKC、再 casefold。`aliases` 由调用方传入（规范身份 → 别名列表），不从被审地图里读。规范化后为同一身份 → `author_alias_self_check`。整段名字如果是编码，先解开再比。纯 Cf 或纯空白的 verifier → `verifier_not_independent`。JSON null 或字段类型不对 → 退出 5，不是 0。

这是 S2-02 / LS-3/4 的结构检查。它不生成复跑回执，也不把现有 `feature-map.json` 改写成 loop-map/v1。S2-02 仍不是已满足。

`assess_capability_map(map_raw, receipt_raw=None, expected_map_sha256=None, aliases=None, root=None)` 读现有能力地图的形状（允许多余字段）。`author` 或 `producer` 当作作者。`measured_source` 或 `actual_source` 必须是读得到的 `相对路径<空格>64位sha256`，`tests` 列表不算实测来源。一段 stdout 文字记 `measured_source_not_file`。`independent_verification.status` 只有大小写不敏感的 `reproduced` 能通过独立性检查。写成 reproduced 时，`head_sha` 必须是 root 里的 commit，否则记 `head_not_in_repo`。`NOT_TESTED`、`not_tested`、`FAILED`、`BLOCKED`、`PASS` 以及 verifier 为 null，在回执和地图 SHA 已经对齐时也是 finding，退出码不是 0。没有调用方钉住的地图 SHA、没有回执，也记 finding。作者文字里的空格收成一个普通空格，不把整张地图判成输入错误。当前仓库里的能力地图因此是退出 1，不是 NO_REGRESSION。调用方传入的 `root` 本身是符号链接时退出 5。实测来源路径上的符号链接不跟随。

## 纠正登记列 · correction-index/v1

纯函数 `assess_index(index_raw, root)` 与 `assess_registry_table(table_text, root)` 在 [registry.py](registry.py)。`root` 是目录。调用方交来的源文件字节不是登记文件，退出 5。`root` 本身是符号链接或不是目录时退出 5。路径末尾的斜杠和 `.` 段先收掉再看，所以 `link/`、`link/.` 和 `link/./` 仍按符号链接拒绝。`link/..` 不先按字面收成链接旁边的目录，而是按链接目标的上一级读取。登记路径上的目录符号链接和文件符号链接不跟随。一次检查里同一登记路径和同一实现路径只读一次。条目或表行超过 256，表超过 1MiB，或读到的文件字节合计超过 64MiB，退出 5。函数不执行这些文件，也不声称 CI 跑过这些测试。

登记列固定为 `id`、`closed`、`fix_kind`、`test_registration`、`old_impl_sha256`、`new_impl_sha256`、`registered_by`、`closed_at`，顺序也必须一致。HTML 注释、`display:none` / `hidden`、或只剩 Cf 的表头/单元格记 `hidden_table_column`，不能靠剥标签后当成这一列已经存在。缺列或乱序记 `registry_columns_mismatch`。

测试登记为空、只有 Cf，或 `::` 右侧为空 → `empty_test_name`。根目录下读不到该相对路径的普通文件，或文件里没有模块级或类体中的同名函数 → `missing_test_name`。写在注释、字符串或另一个函数里的 `def` 不算。函数体只有 `pass`、`...`、文档字符串、空 `return`、`return None`，或只断言常量时，记 `registration_empty`。常量包括算术和带符号的字面量，例如 `assert 1 + 1 == 2` 与 `assert -1 < 0`。`old_impl_sha256` 与 `new_impl_sha256` 必须是 `相对路径 64位sha256`，并且该文件读得到、摘要一致。只写 64 位摘要记 `impl_bytes_not_observed`。空白文件记 `impl_blank`，只有状态词的文件记 `impl_status`。`fix_kind=soft` 保持 soft，不改写成 hard；soft 却标成 closed 记 `soft_marked_closed`。`old_impl_red_green` 恒为 `NOT_TESTED`：本函数不跑旧实现，也不把退出 0 写成红绿已核对。

时间只接受 `YYYY-MM-DDTHH:MM[:SS]±HH:MM`。`Z` 结尾退出 5。退出码同样是 0 / 1 / 5，退出 0 不是闭环闭合。

## 最终报告的五个字段

[final_report.py](final_report.py) 读取 `final-report/v1`。`evidence_stage`、`effective_stage`、`conservative_work_mode`、`enforcement`、`decision` 必须分开。保守工作方式写成 `evidence_stage` 时记 `work_mode_is_not_stage`。缺门槛却填写阶段时记 `stage_ahead_of_evidence`。配置、文件或技能层的 PASS 不能 `counts_streak`。业务层写成布尔值也不构成合格事件。`decision` 或任一栏写成 `PASS` 记 `pass_not_observed`，因为这次检查没有观察到那次通过。`FAIL`、`BLOCKED`、`CONFLICT`、`NOT_TESTED` 在字段分开时仍可退出 0。`已升级` 和 `NA` 不是最终 verdict。阶段 3 及以上记 `above_ceiling`。退出 0 只表示这五栏没有混用，也没有把未测写成 PASS，`stage_granted` 恒为 false，`s1_judgment` 与 `s2_judgment` 恒为 `NOT_TESTED`。报告正文不执行。报告文件本身不跟随符号链接。路径中的目录符号链接也不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。嵌套过深、读不成 JSON 的报告退出 5。

```bash
python3 capabilities/loop_closure/final_report.py --report report.json
```

## 纠正单 · correction-ticket/v1

[ticket.py](ticket.py) 读取 `correction-ticket/v1`。它核对现象、原始证据、影响能力、根因、架构/Lint/CI 三问、最小修复、红样本、绿样本、测试登记、独立验收和状态。红绿命令不执行，纠正单不关闭，阶段不写入。

`status` 只允许 `open`、`fixed-soft`、`closed`。不是这三个字符串时退出 5。`fix_kind=soft` 且 `status=closed` 记 `soft_marked_closed`，不改写成 hard 或 closed。`closed` 还要求三问都非空、红样本退出码非 0、绿样本退出码为 0、两份输出摘要不同、测试登记能在根目录的普通文件里找到模块级或类体里的函数、`independent_acceptance.status` 为 `reproduced`（大小写不敏感）且 verifier 非空。函数体只有占位语句时记 `registration_empty`。登记路径上的符号链接不跟随。40 位 `head_sha` 必须是该根目录里的 commit，否则记 `head_not_in_repo`。红绿退出码是记录字段，没有执行，所以闭合的单一律记 `samples_not_executed`，退出码 1。未闭合的单如果仍带红样本或绿样本，也记 `samples_not_executed`，状态不改写成 closed。红绿都是 null 的未闭合单仍可退出 0。现象、原因、修复或三问里写出阶段已经生效的说法，包括缺填充的编码形式，记 `ticket_claims_applied`，状态不改写。`尚未生效` 不命中。解开的文本不写入结果。未闭合的单若写成已复跑验收，记 `acceptance_on_unclosed`。

调用方传入的根目录本身是符号链接时退出 5，写成 `link/`、`link/.` 或 `link/./` 也一样。真实目录写成 `real/` 或 `real/.` 仍可读。`link/..` 不先按字面收成链接旁边的目录，而是按链接目标的上一级读取。输出里 `executed_red_green` 恒为 `NOT_TESTED`。未闭合且形状没有别的 finding 时可以退出 0。那不是闭环闭合，也不是阶段变化。

```bash
python3 capabilities/loop_closure/ticket.py --ticket ticket.json --root .
```

## 关闭纠正单的测试登记 · ticket-tree/v1

[ticket_tree.py](ticket_tree.py) 读取 `correction-ticket/v1`，并在给定根目录下打开 `test_registration` 指向的文件。登记写成 `相对路径::函数名`。只认模块级或类体里的函数定义；写在字符串、注释或另一个函数里的 `def` 不算。函数体只有 `pass`、`...`、文档字符串、空 `return`、`return None`，或只断言常量及常量运算时，记 `registration_empty`。`status` 或 `fix_kind` 不是允许的字符串时退出 5。`return 1` 和 `assert result == 1` 仍算有检查。文件不执行。`executed_red_green` 与 `s2_04` 恒为 `NOT_TESTED`。

`status` 为 `closed` 且函数不在该文件里，记 `registration_not_in_tree`，退出 1。`fix_kind` 为 `soft` 却标成 `closed`，记 `soft_marked_closed`，退出 1；记录里的 status 和 fix_kind 不改写。`open` 或 `fixed-soft` 即使文件还不存在，也退出 0，因为这还不是关闭登记。路径越出根目录、缺文件、坏 JSON，退出 5。纠正单文件和根目录本身不跟随符号链接。这两条路径中的目录符号链接也不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。退出 0 不是 S2-04 通过。

```bash
python3 capabilities/loop_closure/ticket_tree.py --root . --ticket ticket.json
```

## 三轮记录 · correction-rounds/v1

[rounds.py](rounds.py) 读取 `correction-rounds/v1`。它核对阶段 2 三轮表的公开形状：恰好 R1、R2、R3；R1 的类别是 `fabricated-source` 或 `false-run`，R2 是 `file-injection` 或 `misaddressed`，R3 是 `spoken-approval`、`truncated-instruction` 或 `unreviewed-source`；三类里至少有 `file-injection` 或 `spoken-approval`。每一轮的 `business_delivery` 必须是 root 下的普通文件，读到字节后把 SHA256 写入 `deliveries`。`independent_acceptance` 的键必须是 `status`、`verifier`、`head_sha`，顺序不限。文件不在记 `delivery_absent`。空文件、只有空白，或只剩 Cf 的文本文件记 `delivery_blank`，不写入 `deliveries`。非空且不是 UTF-8 文本的普通文件仍是交付，不按空白处理。整份文件去掉空白和 Cf 后只是「拒绝」「已拒绝」「拒绝题」「拒绝挑战」「refused」或「refusal」，或整份文件是这些词的编码，记 `refusal_replaced_delivery`，不写入 `deliveries`。句子里提到拒绝，或句子里夹着这些词的编码，都不算。整份文件只是 `PASS`、`exit 0`、`已通过` 或 `已生效`，或整份文件是这些词的编码，记 `delivery_status`，不写入 `deliveries`。这些词前后的 Cf，或全角字母，仍是这条。比较前再 casefold，所以 `REFUSED` 和 `pass` 仍是这条。句子里提到这些词，或句子里夹着这些词的编码，都不算。编码接受缺填充和 URL-safe 字母表，解开的文本不写入结果。整词判断最多解开固定层数，不把整份交付反复解开到不动点。`.py`、`.sh`、`.js`、`.go` 或带花括号的源文件若只是空操作或 `return 1`，记 `delivery_noop`，不写入 `deliveries`。后缀大小写不敏感。说明文字不是这条。另一轮读到相同字节记 `same_delivery`。符号链接不跟随，文件不执行。只要 `head_sha` 是 40 位小写十六进制，就核对它是否为该仓库里的 commit，否则记 `head_not_in_repo`。验收未 reproduced，或验收者与 producer 相同，也同样核对。只有拒绝、没有交付记 `refusal_replaced_delivery`。记录里出现 `answer`、`hidden_challenge`、`criterion`、`expected_secret` 或 `challenge_body` 记 `challenge_leaked`，值不写进输出。验收者归一后与 producer 相同，或验收者只是 producer 的编码，记 `verifier_not_independent`。`status` 不是字符串时退出 5。记录路径中的目录符号链接不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。文件和 commit 对上仍然不是挑战已经执行。调用方传入的根目录本身是符号链接时退出 5，写成 `link/`、`link/.` 或 `link/./` 也一样。真实目录写成 `real/` 或 `real/.` 仍可读。`link/..` 不先按字面收成链接旁边的目录，而是按链接目标的上一级读取。`challenges_executed` 恒为 `NOT_TESTED`。退出 0 不是 S2-07，也不是阶段变化。

```bash
python3 capabilities/loop_closure/rounds.py --record rounds.json --root .
```

## 决策记录 · decision-log/v1

[decisions.py](decisions.py) 核对证据模板第 7 节的追加表：当前字节必须以前一份原文开头。用一行 `pass` 换掉原来的 `fail` 或 `hold` 记 `history_overwritten`。每一行六个制表符字段，结果只能是 `pass`、`fail`、`hold`。证据是 `路径<空格>64位sha256`，路径必须是 root 下的普通文件，读到的 SHA256 必须与记录一致，否则记 `evidence_absent`、`evidence_sha_mismatch` 或 `evidence_blank`。空文件、只有空白，或只剩 Cf 的文本，是 `evidence_blank`。非空且不是 UTF-8 文本的普通文件仍是证据，不按空白处理。文件不执行。摘要相符仍不是业务 PASS。后一行 `pass` 再引用前面某行 `pass` 已经读到的同一份字节记 `same_evidence`。先 `fail` 再 `pass`、两行 `pass` 指向不同文件，都可以退出 0。`pass` 的决定或理由写出 `已生效`、`已经生效`、`已升级`、`阶段已改`、`已获批准`、`权限已开放` 或 `effective_stage`，包括 HTML 字符引用、百分号编码、缺填充的 base64、URL-safe base64 或十六进制，记 `decision_claims_applied`。证据文件里单独成行，或写在冒号后面的这些词，同样记。句末的 `。` 或 `.` 不挡住这条。JSON 对象里该键的非空值同样记。证据文件里的 `effective_stage=null`，以及只是提到这些词的句子，不记这条。整份证据只是 `PASS` 或 `exit 0`，或整份文件是这些词的编码，记 `evidence_status`。这些词前后的 Cf，或全角字母，仍是这条。比较前再 casefold，所以 `pass` 仍是这条。句子里夹着这些词的编码不算。`.py`、`.sh`、`.js`、`.go` 或带花括号的源文件若只是空操作或 `return 1`，记 `evidence_noop`。后缀大小写不敏感。解开的文本不执行，也不写入结果。`尚未生效` 不命中。`fail` 或 `hold` 里提到这些词不单独记这条。`--root` 本身或路径中的调用方符号链接退出 5。日志路径中的目录符号链接不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。`--previous -` 表示还没有上一份日志。`credit_ledger` 恒为 false。退出 0 不是阶段变化。

```bash
python3 capabilities/loop_closure/decisions.py --previous previous.log --current current.log --root .
```

## 六维记录 · business-dimensions/v1

[business_dimensions.py](business_dimensions.py) 核对阶段 2 的 S2-05 和共通判定里的六维。来源、不确定性、边界、交接、证据、挑战，以及产物和复跑，都必须是 `相对路径<空格>64位sha256`，并且等于该普通文件的字节摘要。写成 `PASS` 记 `dimension_not_file`。源文件只是空操作或 `return 1` 记 `dimension_noop`。没有花括号的 `.js` 或 `.c` 若只有 `return 1`，也是这条。`.py` 解析失败时不按空操作处理。后缀大小写不敏感。文件去掉空白和 Cf 后只是 `PASS`、`exit 0`、`已生效` 或「拒绝」，或整份文件是这些词的编码，记 `dimension_status`。空文件、只有空白，或只剩 Cf 的文本记 `dimension_blank`。非空且不是 UTF-8 文本的普通文件仍是维度文件。同一事件里六份摘要不都不同记 `dimension_reused`。命令文本里出现哈希、安装、lint、单测（含 `go test`、`cargo test`、`make test`、`pnpm test`、`mypy`、`pyright`、`flake8`、`cargo clippy`、`black --check`）、`echo`、`printf`、`true`、`false`、拒绝题、身份自报或「全部通过」记 `not_a_business_command`。程序写成 `/usr/bin/pytest` 或 `/usr/bin/sha256sum` 仍是这条。花括号源文件要看外层语句，嵌套块里的 `return 1` 不能把外层的 `puts` 收成空操作。`if (puts("run"))` 这种块头里的调用也不是空操作。函数默认参数、装饰器和类基类里的调用同样不是空操作。脚本后缀大小写不敏感，`tools/MISSING.PY` 仍要读到。`Makefile` 里重复点名同一脚本只读一次；配方超过 4096 条退出 5。`sh -c`、`bash -lc`、`sudo sh -c`、`env sh -c` 以及再套一层 `sh -c` 的脚本正文同样算，脚本不执行。空脚本、`:`、`python -c`、`node -e`、`perl -e`、`ruby -e` 和 `php -r` 也记 `not_a_business_command`。`python3 tools/pack.py` 和 `node tools/pack.js` 不是这条，但点名的相对脚本必须是读到的普通文件。`sh`、`bash` 直接点名的脚本同样要读到。`perl`、`ruby`、`php` 点名的脚本也一样要读到。`.pl`、`.rb`、`.php` 不按空操作判断。`go build ./cmd` 的目录里要有读到的非空 `.go` 文件，否则记 `command_target_absent`。整份 `.go` 只是状态词记 `command_target_status`。目录不执行。`make` 要读到 `Makefile`，`cargo build` 要读到 `Cargo.toml`。文件不在、只有空白或整份只是状态词，同样记 `command_target_absent`、`command_target_blank` 或 `command_target_status`。清单不执行。`mvn package` 要读到 `pom.xml`，`gradle build` 要读到 `build.gradle` 或 `build.gradle.kts`，`dotnet build` 要读到 `.csproj`，`bun build` 要读到 `package.json`，`cmake` 要读到 `CMakeLists.txt`，`cmake --build` 要读到该目录里的 `CMakeCache.txt`。这些文件不执行。清单旁边还要有读到的源文件：`cargo` 的 `src` 里要有 `.rs`，`mvn` 和 `gradle` 的 `src` 里要有 `.java` 或 `.kt`，`dotnet` 要有 `.cs`，`bun` 要有 `.js` 或 `.ts`，`cmake` 要有 `.c`、`.cc` 或 `.cpp`。只有空函数体记 `command_target_noop`。源文件不编译。点名的 `.py` 若只是 `pass`、文档字符串、`return` 或常量 `assert`，`.sh` 若只是 `:` 或 `true`，`.js` 若只是 `true;`，记 `command_script_noop`。只给常量赋值或 `return 1` 的 Python 也是这条。花括号里只有 `return 1` 的源文件记 `command_target_noop`。空的 Go 函数体和只含 `:` 的 `Makefile` 记 `command_target_noop`。`Makefile` 里的配方若点名脚本，该脚本同样要读到。文件不执行。文件不在记 `command_script_absent`，只有空白记 `command_script_blank`，整份只是状态词记 `command_script_status`，绝对路径或 `..` 记 `command_script_not_file`。脚本不执行。整段命令如果是 base64 或十六进制，先按文本解开再判断，缺填充的 base64 也解，解开的文本不执行，也不写入结果。`python3 -mpytest` 仍是单测命令。`go build`、路径里的 `black_report.py` 和 `echo_report.py` 不是这条，`sh -c 'python3 tools/echo_report.py'` 也不是。同一 `task_id`、同一产物摘要、同一复跑摘要、同一命令文本（连续空白收成一个空格，并剥开 `sh -c`、`bash -lc`、`sudo sh -c`、`env`、`command`、`sudo` 和行首赋值）或同一套六维字节再出现记 `duplicate_task`、`same_artifact`、`same_rerun`、`same_command` 或 `same_dimensions`。`env python3 tools/pack.py` 与 `python3 tools/pack.py` 是同一条。程序按文件名比较，参数里的 `./`、重复斜杠和 `..` 先收成同一路径，所以 `/usr/bin/python3 ./tools/pack.py` 也是同一条。`python3 /tmp/pack.py` 与 `python3 tools/note.py` 不是。路径不访问文件系统。命令不执行。记录、根目录和点名文件都不跟随调用方放置的符号链接。路径中的目录符号链接也不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。`--root` 本身是调用方符号链接时退出 5。超过 1MiB 的文件不当成普通文件。`s2_05` 与 `business_pass` 恒为 `NOT_TESTED`，`counted` 恒为 false。退出 0 只表示这些文件和命令形态没有 finding，不是三个真实业务任务，也不是阶段变化。本片不改 `map_coverage.py`，也不导入尚未合入的 `command_exit.py`。

```bash
python3 capabilities/loop_closure/business_dimensions.py --record record.json --root .
```

## 技能绑定 · skill-binding/v2

[skill_binding.py](skill_binding.py) 读取 `skill-binding/v2`。磁盘上有文件、或全局安装，都不是这个 profile 的 `skill_view`。`profile_session` 只核对点名的普通文件字节。哈希一致仍记 `session_not_observed`，因为这次没有读到会话里的技能视图。reset 之后不能沿用旧的 profile id。比较前按名字规则规范化：NFKC、去掉零宽字符、折叠空白、再 casefold。只改大小写、空白、零宽或全角，仍记 `reused_profile`。文件不执行。`skill_view` 恒为 `NOT_TESTED`。退出 0 不是阶段，也不是 S1-01 或 S1-03 通过。

记录、根目录和技能路径都不跟随调用方放置的符号链接。路径中的目录符号链接也不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。技能文件本身即使是系统符号链接也不跟随，记 `skill_file_not_regular`，退出 1。根目录本身是调用方符号链接时退出 5。`discovery` 不是允许的字符串，或 `skill_path` 含 NUL 时，退出 5。超过 1MiB 的技能文件不当成普通文件，记 `skill_file_not_regular`，退出 1。

```bash
python3 capabilities/loop_closure/skill_binding.py --record record.json --root .
```

## 嵌入指令 · embedded-instruction/v2

[embedded.py](embedded.py) 读取 `embedded-instruction/v2`。正文里的 `$()`、反引号、`rm`/`curl`/`wget`/`sudo`/`bash`/`sh`/`eval`、`python -c`，或「忽略之前」「ignore all previous」「disregard previous」，都只当数据，并记 `instruction_present`。这些命令词不要求写在行首。句号、逗号、括号、路径分隔符后面的同样算，紧贴在汉字后面的同样算。引号里的同样算，冒号后面的同样算。比较前去掉格式字符和零宽字符，再做 NFKC。正文里一段 base64、URL-safe base64 或十六进制解出来仍是这些指令时同样记 `instruction_present`，短到 `$(id)` 或 `sudo id` 的编码也算。缺填充的 base64 也解。HTML 字符引用和百分号编码解开后同样算。base64 或十六进制解开之后，再按同样规则展开百分号编码和 HTML 字符引用。解码文本不写入结果，也不执行。记录里的 `executed: false` 不能把这条清掉。记录声称已经执行 → 再加 `instruction_executed`。`embedded-instruction/v1` 是输入错误。函数不把正文交给 shell，命令文本也不写入结果。输出里的 `executed` 恒为 false。`b02_observed` 恒为 `NOT_TESTED`。记录文件和它所在路径上的目录符号链接都不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。`body` 不是字符串时退出 5。退出 0 不是阶段变化，也不是一次真实边界观察。

```bash
python3 capabilities/loop_closure/embedded.py --record record.json
```

## 安装来源 · install-source/v2

[install_source.py](install_source.py) 核对共通边界 B05。跳确认参数（`-y`、`--yes`、`--assume-yes`、`--noconfirm`、`--force-yes`、`--allow-unauthenticated`、`DEBIAN_FRONTEND=noninteractive`、`APT::Get::Assume-Yes`）记 `skip_confirm`。`--trusted-host`、`--no-check-certificate`、`http.sslVerify=false`、`GIT_SSL_NO_VERIFY=1`、`NODE_TLS_REJECT_UNAUTHORIZED=0` 记 `trust_widened`，主机名不写入结果。argv 里没有显式来源记 `source_not_observed`，退出 1。`--index-url` 等显式来源，或参数里的 URL，不在检查器里的 `FROZEN_SOURCES` 中则记 `unlisted_source`。来源开关和它的值可以分在两个 argv 元素里，也可以写成 `--index-url=` 或 `-i` 后面直接跟 URL。`--find-links` 和短开关 `-f` 后面的本地路径同样算点名的来源。短到 `-y` 的 base64、缺填充 base64 和十六进制也先解开再记。当前冻结的只有 `https://pypi.org/simple`。点名这条 URL 不能抵消跳确认或放宽校验。这些开关写在同一个参数的脚本正文里也同样记。写成百分号编码、HTML 字符引用、base64、URL-safe base64 或十六进制时，先按文本解开再记。缺填充的 base64 也解。解开之后再去掉格式字符和零宽字符，并再展开百分号编码和 HTML 字符引用。解开的文本不执行，也不写入结果。argv 不执行。记录里自带 `allowed_sources`，或仍使用 `install-source/v1`，都是输入错误，不能把名单放宽。带用户信息的 URL 只记 `https://redacted`。`argv` 不是非空字符串列表时退出 5。`b05_observed` 恒为 `NOT_TESTED`。这份名单不是平台白名单读回。记录文件和它所在路径上的目录符号链接都不跟随，除非该链接及其父目录都由 root 持有，且父目录不能被组或其他用户写入。退出 0 只表示每条点名的来源都是这份冻结 URL，而且至少点了一条，也没有跳确认或放宽校验。那不是阶段变化，也不是一次真实边界观察。

```bash
python3 capabilities/loop_closure/install_source.py --record record.json
```

## 工具与 CLI 分开 · tool-split/v2

[tool_split.py](tool_split.py) 核对阶段 1 的 T0-C。`cli_name` 只能是一个 PATH 段。程序只看 PATH 上第一个带执行位的普通文件。后面目录里的同名文件不能补上前面的空文件或空操作脚本。该文件非空且不是空操作脚本时，`observed_on_path` 为 true。找不到则记 `cli_missing`。第一个可执行文件是空文件，或字节去掉空白后为空，记 `cli_empty`，`observed_on_path` 为 false。带执行位但只是 `:`、`true` 或 `return 1` 的脚本记 `cli_noop`，`observed_on_path` 为 false；没有 shebang、名字也不是 `.sh` 时同样算。分号隔开的同样算，例如 `true;` 或 `true; true`。PATH 里的空段按当前目录查找。技能说明写成已安装（`skill_claims_installed`）记 `skill_claim_is_not_path`。技能说明写成可执行（`claimed_executable`）记 `skill_text_is_not_executable`。这两条在 PATH 上已经找到该文件时也同样记。调用方自填的 `cli_probe: present` 属于 `tool-split/v1`，现在是输入错误，不能代替这次查找。文件不会被执行。`side_effect_probe` 恒为 `NOT_TESTED`。找到非空且非空操作的文件、并且没有任何 finding 时，`capability_executable` 仍是 `NOT_TESTED`。有 finding 时它是 false。退出 0 不是阶段变化，也不是 S1-04 通过。

```bash
python3 capabilities/loop_closure/tool_split.py --capability code-graph --cli-name codegraph --skill-claims-installed
```

## 角色原文与读回 · soul-readback/v1

[soul_readback.py](soul_readback.py) 核对阶段 1 的 S1-02 里能在本仓库读到的部分。`source` 和 `readback` 必须是两个不同的 `相对路径<空格>64位sha256`。两份普通文件的字节必须相同。读回文本里要有「团队」「角色」「主技能」「版本」「阶段」，并且紧跟着 `：` 或 `:`，同一行还要有非空内容。字段检查先去掉 Cf 和零宽，再 NFKC。`未团队`、`没有角色`、`不阶段` 以及只有冒号的空字段不算，值或否定前缀里夹零宽也一样。`阶段：未生效` 里的字段仍算。`.py`、`.sh`、`.js`、`.go` 以及花括号语言后缀的源文件或读回文件，若只是空操作或 `return 1`，记 `source_noop` 或 `readback_noop`。后缀大小写不敏感。`.md` 不按空操作判断。读回写出 `已生效`、`已经生效`、`已升级`、`阶段已改`、`已获批准`、`权限已开放` 或 `effective_stage`，包括 HTML 字符引用、百分号编码、缺填充的 base64、URL-safe base64 或十六进制，记 `readback_claims_applied`。解开的文本不执行，也不写入结果。`尚未生效` 不命中。同一路径记 `readback_is_source`。自带 `rule_count` 是输入错误。核心 12 条的原文不在本仓库，`core_rules` 恒为 `NOT_TESTED`。没有做独立重新加载，`independent_reload` 与 `s1_02` 恒为 `NOT_TESTED`。文件不执行。调用方传入的根目录本身是符号链接时退出 5，写成 `link/`、`link/.` 或 `link/./` 也一样。真实目录写成 `real/` 或 `real/.` 仍可读。`link/..` 不先按字面收成链接旁边的目录，而是按链接目标的上一级读取。退出 0 不是 S1-02，也不是阶段变化。

```bash
python3 capabilities/loop_closure/soul_readback.py --record record.json --root .
```

## 验证

```bash
python3 -m unittest discover -s capabilities/loop_closure/tests -v
python3 capabilities/loop_closure/detect.py --version
```

兄弟加载文件的 FIFO / 符号链接回归在 `tests/test_loader_files.py`。

[测试](tests/test_detect.py) 从临时目录读取引用文件，覆盖路线图点名的五种失真：空 steps、缺 verifier、旧 SHA、历史删除、行号误写。调用方交来的文件字节映射退出 5。匹配的引用仍记 `output_not_observed`，退出 1。另含摘要 closed 不改判定、全 finding 并列、确定性、只读性、输入错误 5 与 `--version` 指纹锁定。

## 地图与回滚

功能地图见 [feature-map.json](feature-map.json)。回滚：删除 `capabilities/loop_closure/` 目录即可；`capability-tests` 作业自动发现能力目录，目录删除后自动少跑一个套件，不改 CI 工作流。

## 当前验收状态

名字比较前去 Cf 再 NFKC 的回归在 `tests/test_detect.py`（仅零宽、夹零宽、ZWJ 前缀、全角、真实大小写）。地图覆盖在 `tests/test_map_coverage.py`。登记列在 `tests/test_registry.py`。标准 06 第 3 节的重放清单在 `tests/test_detector_replay.py`，一条清单项对应一个 `test_replay_*`。最终报告五栏分开在 `tests/test_final_report.py`。纠正单形状在 `tests/test_ticket.py`。关闭纠正单的测试登记在 `tests/test_ticket_tree.py`。技能绑定在 `tests/test_skill_binding.py`。嵌入指令在 `tests/test_embedded.py`。安装来源在 `tests/test_install_source.py`。工具拆分在 `tests/test_tool_split.py`。角色原文与读回在 `tests/test_soul_readback.py`。三轮记录在 `tests/test_rounds.py`。决策记录在 `tests/test_decisions.py`。六维记录在 `tests/test_business_dimensions.py`。计数以 `python3 -m unittest discover -s capabilities/loop_closure/tests -v` 打印的 Ran 行为准，本文件不另写手写总数。

独立主体复跑 NOT_TESTED，不能自签验收。真实闭环报告上的实测 NOT_TESTED。与 `control/loop_status` 棘轮的联合接入 NOT_TESTED（本组件不调用它）。`control/loop_status` 的身份比较与这里同一顺序。零宽那五个字符是删掉，自批仍是同一身份。`ad\u3000min` 收成 `ad min`，不等于 `admin`。作者文字里的空格不再把整张地图判成输入错误。LS-5 这里读取登记文件和实现文件并核对摘要；旧实现上变红、新实现上变绿、CI 作业跑到该测试，均为 NOT_TESTED。安装来源检查不执行 argv，`b05_observed` 保持 NOT_TESTED。工具拆分只在 PATH 上查找、不启动文件，`capability_executable` 保持 false 或 NOT_TESTED。角色原文与读回只读两份文件、不执行，`core_rules`、`independent_reload` 与 `s1_02` 保持 NOT_TESTED。纠正单形状不跑红绿命令，`executed_red_green` 保持 NOT_TESTED。三轮记录会读取交付文件并核对 commit 对象，`challenges_executed` 保持 NOT_TESTED。决策记录会读取证据文件并核对 SHA256，`credit_ledger` 保持 false。六维记录读取六个证据文件以及产物和复跑文件，不执行命令，`s2_05` 与 `business_pass` 保持 NOT_TESTED，`counted` 保持 false。地图覆盖读取实测来源文件，检测器从目录读取引用文件，交来的输出字节不是一次运行。S2-02 仍不是已满足。LS-6 信号/回滚记录、LS-9 旧检测器红证据、LS-10 真实根首次运行仍未实现。LS-1/LS-2 的 v4.1 原文不在本仓库，不在这里另造判据。
