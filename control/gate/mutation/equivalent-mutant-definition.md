# 等价变异定义（运行前冻结）

本文件是 `control/gate/gate.py` 的变异口径。它在任何杀死或存活测量之前写入。测量开始之后，不得改写本文件来把难杀样本改判为等价或无效，不得改 `FREEZE` 行，不得往 [gate.py](../gate.py) 加 `# pragma: no mutate`，不得为了抬高杀死率修改 [gate.py](../gate.py) 的生产逻辑。

独立复核要核对：本文件所在提交早于 `mutation/runs/` 下任何报告提交，且报告提交没有改动本文件。本文件不构成独立复核，也不把 S2-03 写成通过。

## 为什么变异这个文件

[00-入口与统一判定](../../../docs/standards/00-入口与统一判定.md) 要求有效变异至少 20、杀死率至少 95%。[06-Dune与CI上线门禁](../../../docs/standards/06-Dune与CI上线门禁.md) 第 5 节把同一条写成测试本身的门禁：杀死率 = 被测试杀死的有效变异数 / 有效变异总数。无效变异和等价变异只能按预先固定的定义、并经独立审阅后排除，不能由被测方删掉难杀样本。

[control/gate/gate.py](../gate.py) 是 C2/C5 事件门控。此前 README 写明生产者自述的变异脚本没有入库。本文件把脚本和口径冻在测量之前。`loop_status` 的变异口径仍然只覆盖 `history.py`，两份口径互不改写。

## 为什么不用 `mutmut run` 子命令

变异算子使用 mutmut 3.3.1 的 `mutmut.file_mutation.create_mutations` 与 `deep_replace`。不调用 `mutmut run`。测试用 `importlib` 按路径加载 `gate.py`。`mutmut run` 会丢掉函数外的模块级节点，也会把未覆盖函数从分母里拿掉。本运行对返回的每一个变异都跑一次 `control/gate/tests`，不按覆盖率筛。

没有等价变异模式。语法错误、应用失败、以及替换后字节与原文相同，记为无效。超时记入分母，不算杀死。

## FREEZE

```
FREEZE TARGET=control/gate/gate.py
FREEZE HISTORY_SHA256=baaea718b027a33411ceb684a3943bd483854d59b6b022db4fd9a4afd4ef4d63
FREEZE RUN1_TESTS_SHA256=dece520674675345cb4075ce88aa70f36198ba1b3b4e61866855173426d59750
FREEZE TOOL=mutmut
FREEZE TOOL_VERSION=3.3.1
FREEZE LIBCST_VERSION=1.7.0
FREEZE REQUIREMENTS_SHA256=af6157e30de28872ffe52a35b64a45a7ae236c475bb6030b5962bc8876ff8e46
FREEZE TIMEOUT_SECONDS=10
FREEZE EQUIVALENT_PATTERNS=none
FREEZE KILL_RATE=killed/(killed+survived+timeout)
```

`requirements.txt` 与 `loop_status` 使用同一份锁定清单。运行器在开跑前核对已安装的 `mutmut` 与 `libcst` 版本、`requirements.txt` 的 SHA256，以及 `gate.py` 的 SHA256。任一项不符就退出，不产生报告。

S2-03 的主人侧代码审阅、旧检测器红证据和真实根重跑仍是 `NOT_TESTED`。`bar_met` 只表示这次分母和杀死率是否达到上面的算术门槛，不是阶段变化。
