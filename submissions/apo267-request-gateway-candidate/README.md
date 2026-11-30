# APO-267 请求级网关候选（合成，可独立复跑）

从 APO-195 父单 frozen-quota.py 附件接手，在隔离目录交付的候选实现。仅合成联测，不含正式凭据、正式上游或运行授权。

**APO-269 修订（apo267-window-gap 修复）**：宿主构造/启动接口现装入**批准的绝对起止**（`window_start`/`window_end`，合成注入）；同一 Gateway 实例的所有请求共享同一截止（`window_end`），不再有每请求独立时限。同时修复 APO-268 复核发现的 Python 3.9 兼容缺陷（`socket.timeout` 未归一为 `TimeoutError` → 统一归一为 `GatewayDeadlineError`）。

## 文件

| 文件 | 说明 | SHA256 |
|---|---|---|
| `frozen_quota.py` | 父单原附件（未改动，SHA 与 APO-195 一致） | 46372a15bf71c58843522b6bab23d37ce28d8cd6f71f000cddeaee6293bad40f |
| `gateway.py` | 请求级网关候选（含共享窗口） | 见下方命令输出 |
| `fake_upstream.py` | 本地假上游（127.0.0.1，合成） | 同上 |
| `run_synth_e2e.py` | 合成联测（12 例 = 原 7 项回归 + 5 项窗口回归） | 同上 |
| `practice-card.md` | APO-267 练习卡（原任务） | 同上 |
| `practice-card-apo269.md` | APO-269 练习卡（本修订） | 同上 |

## 复跑命令

```bash
cd <本目录>
python3 run_synth_e2e.py          # Python 3.11
/usr/bin/python3 run_synth_e2e.py # Python 3.9.6（APO-268 缺陷版本，现已通过）
```

预期退出码 0，12 项全绿（约 30 秒，多数耗时来自流式截止用例的真实等待）。要求 Python ≥3.9，仅标准库，无第三方依赖。

## 覆盖范围（对应任务验收项）

原 7 项回归（语义不变）：

1. **超额拒发**：预算耗尽 → 429，假上游零请求（test_01）。
2. **连接取消 / 共享绝对时限**：流式响应超出共享截止 → 504，连接立即关闭，取消时延 < 3s（test_02）；每 chunk 读取超时收紧到剩余预算。
3. **已批准固定目标**：白名单外 key → PermissionError，不消耗预算、不发上游（test_03）。
4. **认证字段**：凭据缺失或不匹配 → 拒绝，不消耗预算、不发上游（test_04）。
5. **编码**：仅 UTF-8；Content-Type 带 charset；非 UTF-8 → ValueError 拒绝；Content-Length == UTF-8 字节数（test_05）。
6. **流式回复**：分块读取并计入同一 reserve；一次完整流式请求恰好消耗 1 单位预算（test_06）。
7. **基线对齐**：frozen-quota 原语义回归（test_07）。

窗口修复回归（APO-269 新增）：

8. **提前拒发**：窗口未开始 → 429 `rejected_window_not_open`，不扣预算、不发上游（test_08）。
9. **到期拒发**：窗口已结束 → 429 `rejected_window_expired`，不扣预算、不发上游（test_09）。
10. **临界扣额后发送前检查**：扣额成功后共享截止已到 → 不发上游字节，返回 429 `rejected_window_expired_after_reserve`；已扣单位不退还（spend-once，见边界，test_10）。
11. **重启不能续窗**：以同一批准起止重建 Gateway 后窗口状态不变，到期仍拒发；窗口终点不因重建延长（test_11）。
12. **共享截止**：同实例多次请求共享同一 `window_end`，后发请求用剩余时间而非重新计时；构造时 `window_end <= window_start` 拒绝（test_12）。

## 边界与假设（如实记录）

- 预算目录 owner-only 由调度方（dispatcher）保证，候选不强制 chmod（继承 APO-266 结论的假设）。
- 取消 / 超时不退还已 reserve 的预算单位：frozen 预算是 spend-once 设计，防重试放大。**临界路径（扣额后、发送前发现共享截止已到）同样不退还**，已用注入时钟用例（test_10）固化并在运行记录中标注，属记录在案的行为而非缺陷。
- 窗口起止为合成注入的宿主参数，进程内保存、不落盘；重建实例必须由宿主重新装入同一批准起止，候选不做窗口持久化（因此重启不能靠候选自身续窗，也不能靠候选自身恢复窗口——恢复是宿主装入动作）。
- 凭据仅在进程内传入 Gateway 构造参数，不落盘、不写日志。
- 合成联测仅证明网关逻辑，不证明真实 Instabox 上游行为。

## NOT_TESTED（保留，不改 PASS）

- 真实 Instabox / 真实客户端 E2E：无真实目标条件，`NOT_TESTED`。
- 崩溃 / 断电持久性、NFS 共享文件系统多写者：`NOT_TESTED`（继承 APO-266 缺口）。
- 多进程并发压网关的配额精确性：`NOT_TESTED`（本 harness 为单进程合成联测）。
- Python 3.8 及更早版本：超出 README 声明的 ≥3.9 支持范围，未测。
- 独立复核（执行·Cursor，APO-270）：待复核方执行，本席不代审。

## 接棒

交付后由未参与本次修复的执行·Cursor 复审（APO-270：对照 Python 3.9.6 两项异常及 3.11 基线，独立检查共同截止）并回写 APO-195；最终由 Mac Cai 核收。本席不签发运行授权、不改正式配置。
