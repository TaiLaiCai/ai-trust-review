# S2 准入盘点（#6）

**状态**：S2 未准入。`s2_admitted=false`。`evidence_stage` 与 `effective_stage` 保持 `null`。
**盘点工具**：`capabilities/s2_admission/check.py`。退出 1 / `NOT_ADMITTED` 是当前公开记录的预期结果，不是阶段变更。
**S1 口径**：沿用 [s1-ruling-checklist.md](s1-ruling-checklist.md)。S1 限域通过不是 S1 基线完整。S1-01～08 仍未闭合。

本页只记录公开仓库能核对的缺口。不把 `NOT_TESTED` 改写成 PASS，不主张 S2 晋级，不伪造冻结 ZIP 复跑，不把夹具账本计成连胜。

## 怎么复跑

```bash
python3 capabilities/s2_admission/check.py --root . --head-sha "$(git rev-parse HEAD)"
```

回执必须绑定**当前** head，且工作树相对该 head 干净。`worktree_dirty=true` 的输出不能当作该提交的盘点。旧 main `7e9a9245a8917079f5a42fc1fc6b5ea9a0bbc555` 上的工作树盘点不能自动迁移到新提交。

## 当前门槛

| 门槛 | 状态 | 公开依据 |
|---|---|---|
| S2-01 | BLOCKED | 清单仍写 S1-01～08 未闭合、限域通过；S1 报告原件与冻结 ZIP 复跑不在本仓库 |
| S2-02 | BLOCKED | 能力地图已补作者、非空步骤和生产者实测来源；`assess_capability_map` 仍全部退出 1：缺独立复跑回执、缺钉住的地图 SHA、独立验收不是 reproduced |
| S2-03 | NOT_TESTED | 检测器组件在库；独立审阅与 LS-6/9/10 未完成 |
| S2-04 | NOT_TESTED | 合成维护原型不是真实闭环 C；真实纠正单登记缺失。在途 PR #90 / #100 未合入，不计 closed |
| S2-05 | NOT_TESTED | 合格真实任务连胜 0。`control/gate/example` 与 `event_gate/example` 是夹具 |
| S2-06 | NOT_TESTED | 身份适配器在库，真实业务回执未核 |
| S2-07 | NOT_TESTED | 保留挑战不在本仓库；三轮挑战未测 |
| S2-08 | NOT_TESTED | `durable_trigger` 在库；真实根应用读回与回滚未验证；合入仍须人审 |

## 主人侧仍须亲自办的闸

1. 提供冻结 ZIP / binding，并点名非作者按当前 head 复跑。
2. S1-01～08 书面闭合。限域通过不能解锁 S2-01。
3. 非作者独立审阅本盘点与相关在途 PR。
4. S2 晋级另裁。本页、CI 绿、PR 合入都不能代替。

## 明确不做

- 不把本盘点写成 S2 准入。
- 不改控制面、保留题库、验收期望值或分支保护。
- 不在无冻结包时执行八步并填写回执。
- 不把在途 PR #106 的短语黑名单继续加长当作 S2-01 闭合。
