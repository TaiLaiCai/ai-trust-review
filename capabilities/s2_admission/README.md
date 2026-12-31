# S2 准入盘点 · s2_admission/v1

Refs #6。把阶段 2 的 S2-01～S2-08 收成只读盘点：对照公开记录列出缺口，失败关闭。本能力不写 `evidence_stage` / `effective_stage`，不认证主人身份，不把 S1 限域通过写成 S1 基线完整，不把夹具账本或单测全绿写成合格连胜。

本版只报告缺口，八项都不会标成 `EVIDENCE_PRESENT`，因此退出 0 / `PENDING_OWNER_RULING` 在本版不可达。退出 0 **不是** S2 准入，也不是阶段变更。

## 冻结契约

```bash
python3 capabilities/s2_admission/check.py --root . --head-sha "$(git rev-parse HEAD)"
python3 capabilities/s2_admission/check.py --version
python3 -m unittest discover -s capabilities/s2_admission/tests -v
```

- `--head-sha` 必须是 40 位小写十六进制，且等于该 `--root` 的 `git rev-parse HEAD`。不符记 `stale_head_sha`，退出 1。
- `head_sha` 取自 `git rev-parse HEAD`。`git rev-parse HEAD` 与 `git status --porcelain` 各有 30 秒上限。超时退出 5 / `INPUT_ERROR`，不挂起。这两条命令在 `--root` 上执行，并忽略调用方的 `GIT_DIR`、`GIT_WORK_TREE`、`GIT_COMMON_DIR`、`GIT_OBJECT_DIRECTORY`、`GIT_ALTERNATE_OBJECT_DIRECTORIES`、`GIT_INDEX_FILE` 与 `GIT_PREFIX`。这些变量指向另一仓库时，不得改写本盘点的 `head_sha` 或 `worktree_dirty`，也不得把另一仓库的干净状态记到本 `--root`。`git status` 固定带 `--untracked-files=all`，并忽略调用方的 `GIT_CONFIG_COUNT`、`GIT_CONFIG_KEY_*`、`GIT_CONFIG_VALUE_*`、`GIT_CONFIG_PARAMETERS`、`GIT_CONFIG_GLOBAL` 与 `GIT_CONFIG_SYSTEM`。这两条 git 命令还把 `HOME` 指到不存在的隔离目录，并去掉调用方的 `XDG_CONFIG_HOME`。调用方用这些变量、`HOME/.gitconfig`、`HOME/.config/git/ignore` 或 `XDG_CONFIG_HOME/git/ignore` 隐藏未跟踪文件，或注入仓外 `core.excludesFile` 时，不得把本 `--root` 的脏树记成干净。仓库自己的 `.gitignore` 与仓内 `core.excludesFile` 仍有效。证据字节取自工作树里的普通文件。`--root` 最后一段必须是真实目录；符号链接退出 5 / `INPUT_ERROR`，不跟随去盘点目标仓库。写成 `link/` 或 `link/.` 同样拒绝。悬空符号链接、指向文件的符号链接同样退出 5。真实目录写成 `repo/` 或 `repo/.` 仍盘点。`--root` 写成 `link/..` 时，最后一段是 `..`，盘点的是链接目标的父目录，不是链接本身。从 `--root` 到该文件的任一段是符号链接时，不跟随，也不把链接目标的字节记进盘点。FIFO 或其他非普通文件不读取，也不挂起。清单因此缺失时 S2-01 记 `BLOCKED`。`git status --porcelain` 非空时输出 `worktree_dirty=true`，并记 finding `dirty_worktree`，退出 1。`assume-unchanged` 与 `skip-worktree` 会让 status 看不见已跟踪文件的改动。porcelain 为空时，再核对这些标记下的工作树字节是否仍等于 HEAD；不一致、文件缺失或读失败时，同样记 `dirty_worktree`。`core.filemode` 为真时，这些标记下普通文件的可执行位也要与 HEAD 一致；只改可执行位同样记 `dirty_worktree`。`core.filemode=false` 时不把 chmod 记成脏树。符号链接按链接目标文本比较，不跟随。gitlink 比较子模块 HEAD，并核对该子模块工作树；子模块缺失、HEAD 不符或子模块工作树不干净时，同样记 `dirty_worktree`。未改动的 gitlink 即使带有这些标记，仍记干净。porcelain 为空时，还核对带有 `filter` 属性的已跟踪路径：按未过滤的工作树字节与 HEAD 比较。`git check-attr --all` 列出 `filter` 时，即使值是 `unset` 或 `unspecified`，也按已设置的驱动名比较。子模块工作树里的 clean filter 同样核对。clean filter 把脏字节洗成 HEAD 内容时，不得把脏树记成干净。porcelain 为空时，还按未转换的工作树字节核对每个已跟踪路径是否仍等于 HEAD。`core.autocrlf`、`eol`、`ident`、`working-tree-encoding` 把工作树字节改成与 HEAD 不同而 porcelain 为空时，同样记 `dirty_worktree`。已跟踪路径的父目录若是符号链接，不跟随去比较链接目标里的字节，同样记 `dirty_worktree`。路径本身是已跟踪符号链接时，仍按链接目标文本比较。子模块工作树同样核对。porcelain 为空时，还核对每个 gitlink：路径本身必须是真实目录，符号链接或其他非目录不跟随；子模块缺失、子模块 HEAD 与记录不符，或子模块工作树不干净时，同样记 `dirty_worktree`。`submodule.<name>.ignore=all`、`.gitmodules` 的 `ignore = all` 与 `diff.ignoreSubmodules=all` 不得把这种脏树记成干净。子模块自己再挂 gitlink 时，同样核对内层子模块。未改动的 gitlink 仍记干净。`git status` 因 gitlink 路径是符号链接而失败时，若索引仍能列出该路径，同样记 `dirty_worktree` 并保留整份报告。子模块里的内层 gitlink 同样核对。索引损坏等其他 `git status` 失败仍退出 5。干净树才把这份盘点绑到该提交。`--root` 的祖先目录仍由调用方信任。
- 盘点会加载与本检查器同树的 `loop_closure/map_coverage.py`，而该模块在导入时再加载同目录的 `detect.py`。这两个加载文件的最后一段必须是普通文件。符号链接、FIFO 或其他非普通文件退出 5 / `INPUT_ERROR`，不跟随、不挂起。这两个文件的父目录仍由调用方信任。
- `--version` 打印 `v1` 与 `check.py` 的 sha256。`check.py` 最后一段必须是普通文件；符号链接、FIFO 或其他非普通文件退出 5，不跟随、不挂起。若 `check.py` 本身已是 FIFO，解释器在加载脚本时仍会挂起。
- 输出为键排序 canonical JSON。`s2_admitted` 恒为 `false`。`evidence_stage` 与 `effective_stage` 恒为 `null`。

| 退出码 | result | 含义 |
|---|---|---|
| 0 | PENDING_OWNER_RULING | 保留给后续版本：八项都标成 EVIDENCE_PRESENT 时仍待主人裁定。本版不可达 |
| 1 | NOT_ADMITTED | 至少一项未满足，或 head 过期，或工作树相对 HEAD 不干净。清单为空、超过 1MiB、无法按上限读取或不是 UTF-8 时，记入 S2-01 并保留整份报告。`--root` 里的 `history.py` 或 `loop_closure/README.md` 为空、超过 1MiB 或无法按上限读取时，记入 S2-03 并保留整份报告。用本检查器盘点另一棵 `--root` 时，那棵树上的 `detect.py` 为空、超过 1MiB 或无法读取，同样记入 S2-03 并保留整份报告。单张 `feature-map.json` 读失败、嵌套超过 64 层，或 map_coverage 退出 5 时，记入 S2-02，保留整份报告 |
| 2 | 用法错误 | 缺参数 |
| 5 | INPUT_ERROR | 根目录、SHA、git HEAD 或 `git status` 不可用，或这两条 git 命令超过 30 秒；`--root` 最后一段是符号链接；或同树 `map_coverage.py` / `detect.py` 不是普通文件；或同树 `detect.py` 缺失、为空、超过 1MiB、无法读取或导入失败；或 `--version` 所读 `check.py` 不是普通文件。冻结命令 `--root .` 走同树加载，这时同树 `detect.py` 读失败退出 5，不保留八项报告 |

## 各项怎么判

| 门槛 | 当前公开记录上的失败关闭 |
|---|---|
| S2-01 | 清单缺失 → `BLOCKED`。清单为空、超过 1MiB、无法按上限读取，或不是 UTF-8 → `BLOCKED`，理由 `s1_checklist_unreadable`，其余门槛继续报告。清单缺失或无法解读时，仍按固定公开路径实查 S1 报告原件、冻结 ZIP、闭合回执。清单仍写「S1-01～08 仍未闭合」或「限域通过」→ `BLOCKED`。这两句是当前清单措辞；改写后状态可以变成 `NOT_TESTED`，仍退出 1，也不等于闭合。文件缺失或出现都不标齐证，也不得 PASS |
| S2-02 | 调用 [loop_closure map_coverage](../loop_closure/map_coverage.py) 检查现有能力地图。本版对每张地图固定传入回执与钉住 SHA 为 `None`。缺实测来源、缺回执、`independent_verification` 不是 reproduced → `BLOCKED`。生产者补上的 `measured_source` 只记录同账号自测，不是独立复跑。`capabilities/` 缺失或其中没有 `feature-map.json` → `no_capability_maps`。`capabilities/` 不是可列出的真实目录，包括权限拒绝、普通文件或符号链接 → `capability_maps_unreadable`，不写成没有地图。`capabilities/` 下某个子目录无法列出时，同样记 `capability_maps_unreadable`，不把其中的 `feature-map.json` 当成不存在。单张地图空文件、超 1MiB 或无法读取 → 该图 `map_unreadable`，S2-02 仍 `BLOCKED`，其余门槛继续报告。能解析且嵌套超过 64 层的地图同样记 `map_unreadable`，不交给 map_coverage。地图能读取但 map_coverage 退出 5 时，该图记 `map_input_error`，不留空 findings。即使夹具地图自称 reproduced，本版仍因缺仓内回执与钉住 SHA 记 `BLOCKED` |
| S2-03 | 检测器组件在库不等于已受审。盘点先加载检查器同树的 `map_coverage.py`，该模块再导入同树 `detect.py`。同树 `detect.py` 缺失、不是普通文件、为空、超过 1MiB、无法读取或导入失败 → 退出 5 / `INPUT_ERROR`，不保留八项报告。`--root` 与检查器不是同一棵树时，`--root` 里的 `detect.py` 或任一侧的 `history.py` 缺失 → `BLOCKED`。这些文件为空、超过 1MiB 或无法按上限读取 → `BLOCKED`，理由 `detector_component_unreadable`，其余门槛继续报告。独立审阅与 LS-6/9/10 记 `NOT_TESTED`。`loop_closure/README.md` 若存在但为空、超过 1MiB 或无法按上限读取，记 `loop_closure_readme_unreadable`；若不是 UTF-8，记 `loop_closure_readme_not_utf8`。这两种情况都不据此改写 LS-6 句子，其余门槛继续报告 |
| S2-04 | 合成维护原型不是真实闭环 C。真实纠正单登记缺失 → `NOT_TESTED` |
| S2-05 | `control/gate/example` 与 `event_gate/example` 是夹具，连胜记 0。没有经认证的真实合格任务账本 → `NOT_TESTED` |
| S2-06 | 身份适配器在库不等于真实业务回执已核 → `NOT_TESTED` |
| S2-07 | 保留挑战不得进入本仓库。发现 `reserved-challenges` / `hidden-challenges` / `retention` / `保留题库` 目录 → `FAIL`。目录符号链接指向的目标里出现这些名字，或链接解析后的目标目录本身就叫这些名字，也记 `FAIL`。只核对目录名，不读取挑战正文。扫不完的路径同样 `FAIL`。跟随会进入链接指向的目录树，包括仓库外；超过 4096 个目录或 65536 个目录项也记扫不完并 `FAIL`。目录项按 `scandir` 逐项计数，超过上限后不再继续列出该目录的剩余项。否则三轮挑战 `NOT_TESTED` |
| S2-08 | `durable_trigger` 在库不等于真实根上的应用读回与回滚已验证。人审合入仍要 → `NOT_TESTED` |

清单正文、PR 评论、CI 全绿、限域通过，都不能把任何一项改写成 PASS。

## 边界

- 不改控制面、保留题库、验收期望值或分支保护。
- 不读取、不复制保留挑战正文。
- 不代替非作者独立复跑，不代替主人 S2 晋级裁定。
- 同账号自测不能自签验收。`independent_verification` 保持 `NOT_TESTED`。

## 回滚

删除 `capabilities/s2_admission/` 即可。`capability-tests` 自动发现能力目录，不改 CI 工作流。
