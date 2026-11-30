# APO-267 请求级网关候选（合成，可独立复跑）

从 APO-195 父单 frozen-quota.py 附件接手，在隔离目录交付的候选实现。仅合成联测，不含正式凭据、正式上游或运行授权。

## 文件

| 文件 | 说明 | SHA256 |
|---|---|---|
| `frozen_quota.py` | 父单原附件（未改动，SHA 与 APO-195 一致） | 46372a15bf71c58843522b6bab23d37ce28d8cd6f71f000cddeaee6293bad40f |
| `gateway.py` | 请求级网关候选 | 见下方命令输出 |
| `fake_upstream.py` | 本地假上游（127.0.0.1，合成） | 同上 |
| `run_synth_e2e.py` | 合成联测（7 例） | 同上 |
| `practice-card.md` | 本任务练习卡 | 同上 |

## 复跑命令

```bash
cd <本目录>
python3 run_synth_e2e.py
```

预期退出码 0，7 项全绿（约 25 秒，多数耗时来自流式截止用例的真实等待）。要求 Python ≥3.9，仅标准库，无第三方依赖。

## 覆盖范围（对应任务验收项）

1. **超额拒发**：预算耗尽 → 429，假上游零请求（test_01）。
2. **连接取消 / 绝对时限**：流式响应超出 deadline → 504，连接立即关闭，取消时延 < 3s（test_02）；每 chunk 读取超时收紧到剩余预算。
3. **已批准固定目标**：白名单外 key → PermissionError，不消耗预算、不发上游（test_03）。
4. **认证字段**：凭据缺失或不匹配 → 拒绝，不消耗预算、不发上游（test_04）。
5. **编码**：仅 UTF-8；Content-Type 带 charset；非 UTF-8 → ValueError 拒绝；Content-Length == UTF-8 字节数（test_05）。
6. **流式回复**：分块读取并计入同一 reserve；一次完整流式请求恰好消耗 1 单位预算（test_06）。
7. **基线对齐**：frozen-quota 原语义回归（test_07）。

## 边界与假设（如实记录）

- 预算目录 owner-only 由调度方（dispatcher）保证，候选不强制 chmod（继承 APO-266 结论的假设）。
- 取消 / 超时不退还已 reserve 的预算单位：frozen 预算是 spend-once 设计，防重试放大，属记录在案的行为而非缺陷。
- 凭据仅在进程内传入 Gateway 构造参数，不落盘、不写日志。
- 合成联测仅证明网关逻辑，不证明真实 Instabox 上游行为。

## NOT_TESTED（保留，不改 PASS）

- 真实 Instabox / 真实客户端 E2E：无真实目标条件，`NOT_TESTED`。
- 崩溃 / 断电持久性、NFS 共享文件系统多写者：`NOT_TESTED`（继承 APO-266 缺口）。
- 多进程并发压网关的配额精确性：`NOT_TESTED`（本 harness 为单进程合成联测）。
- 独立复核（执行·Cursor）：待复核方执行，本席不代审。

## 接棒

交付后由未参与本次编写的执行·Cursor 复核并回写 APO-195；最终由 Mac Cai 核收。本席不签发运行授权、不改正式配置。
