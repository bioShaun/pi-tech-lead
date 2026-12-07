# Claude Sonnet 5.5 短间隔满额缓存重建诊断（2026-11-30 ~ 2026-12-07）

窗口：北京时间 `2026-11-30 00:00` 至 `2026-12-07 12:45`。数据源为本机与 4090（`tcuni-claw`）的 `~/.pi/agent/sessions/*/*.jsonl`，只读离线扫描，零模型 API 调用，不含任何客户路径或业务正文。两机版本一致：Pi `1.8.0`、`pi-subagents 0.90.0`、`pi-planner-only` `ddacf76`。

## 1. 现象与规模

沿用 [docs/native-week-2026-11-18.md](native-week-2026-11-18.md) 的短间隔对照口径：同一分支、同一 provider/model、非 error 助手回合、相邻两轮间隔 `< 5 分钟`（`0 <= gap < 300s`）、前后两轮提示词总量（`input + cacheRead + cacheWrite`）均 `≥ 20,000` tokens，且前一轮命中过缓存（`cacheRead > 0`），统计后一轮出现 **`cacheRead === 0`（满额 `cacheWrite` 重建）** 的次数：

| 机器 | `<5m` 合格请求对 | 全部模型 `cacheRead === 0` | `tcuni-claude/claude-sonnet-5-5` 归零数 / 估算费用 | 其他模型归零数 |
|---|---:|---:|---:|---|
| 本机 | 931 | 47（5.05%） | **45** 次 / **$16.95** | `gpt-6.2-astra` 2 次 |
| 4090 | 1,923 | 79（4.11%） | **76** 次 / **$24.82** | `gpt-6.2-astra` 1 次、`deepseek-v4.1-flash` 2 次 |
| **双机合计** | **2,854** | **126（4.41%）** | **121** 次 / **$41.77** | `gpt-6.2-astra` 共 3 次、`deepseek-v4.1-flash` 2 次 |

对比可见，`slim-tools` 修复后 `gpt-6.2-astra` 在 `<5m` 内的掉缓存已降至双机仅 **3 次**；而 `tcuni-claude/claude-sonnet-5-5` 单周发生 **121 次**满额冷重建，按日志估算单价合计 **$41.77**（约占双机总费用 `$681.95` 的 **6.1%**）。

## 2. 两类可观测诱因

对本机 47 次与 4090 79 次 `cacheRead === 0` 相邻事件做事件签名归因，呈现两类明显模式：

### 2.1 上游多账号池无会话粘性切换（约 38% 样本无提示词缩水）

- 在 126 次全模型归零中，有 **48 次**未伴随提示词长度缩水（含 **9 次**前后两轮之间没有任何 `custom_message`、`user` 消息或系统变更的 `NO_VISIBLE_EVENT`：本机 1 次、4090 8 次）。
- **脱敏轨迹 `5becc0e5`（本机）**：
  - `L126`：`cr=173,363, cw=149`
  - `L129`：插入 `custom_message: pi-todo-context`
  - `L130`：`cr=8,036, cw=170,070`（几乎全量重建）
  - `L131`：短 `user` 消息（38 字符）
  - `L132`：`cr=173,512, cw=2,010`（立刻重新命中原 173k 缓存前缀，说明旧账号侧缓存并未过期，仅 `L130` 被路由到了不同缓存实例）
  - `L142`（03:38:21）：`cr=0, cw=185,663` → 两次正常 `bash` `toolResult` → `L145`（03:38:32，间隔仅 **11 秒**、无任何 `custom_message` 或 `user` 插入）：仍为 `cr=0, cw=189,978` → `L147`（03:38:40）：恢复 `cr=189,978, cw=5,553`。
- 同期双机日志出现大量上游账户池报错：`503 {"error":{"message":"No available accounts: no available accounts"}}` 与 `429 {"error":{"message":"api key 7天限额已用完"}}`（Root 端本机 13 次、4090 23 次，并导致 4090 `architect` 20 次、`reviewer` 13 次失败）。这高度指向 `tcuni-claude` 网关在多账号/多实例间调度时缺乏稳定的会话或前缀粘性。

### 2.2 工具循环中被 `user` / `custom_message` 打断伴随提示词缩水（78 / 126 = 61.9%）

- 126 次归零中有 **78 次**（本机 31/47、4090 47/79）在 `cacheRead === 0` 的同时出现 **`PROMPT_SHRANK`**（总提示词 token 反而比上一轮减少约 1k–9k），且上一轮与本轮之间几乎全部插入了 `custom_message`（`subagent-notify`、`subagent_supervisor_request`、`pi-todo-context`、`planner-only-context`）或 `user` 消息。
- **脱敏轨迹**：
  - `5becc0e5` `L136`（`cr=177,180, cw=3,822`，总提示 `181,004`，含 `1,609` 字符 `thinking` 块）→ `L139`（`custom_message: pi-todo-context`）→ `L140`（间隔 31 秒：`cr=0, cw=172,644, in=4`，总提示缩至 `172,648`，单轮 `$0.467`）。
  - `5becc0e5` `L155`（`cr=199,082, cw=1,268`，总提示 `200,352`）→ `L158`（`pi-todo-context`）+ `L159`（`planner-only-context`）→ `L160`（间隔 20 秒：`cr=0, cw=191,287, in=4`，单轮 `$0.498`）。
  - `e5008fb3` `L57`（`cr=54,427, cw=8,458`，总提示 `62,887`）→ `L58`（`subagent_supervisor_request`）→ `L59`（间隔 27 秒：`cr=0, cw=61,812, in=4`）。
- **宿主代码核查（Pi `1.8.0`）**：查看本机 `@earendil-works/pi-ai/dist/api/anthropic-messages.js`（第 1318–1340 行），`convertMessages` 仅在最后一个 `user` 或 `system` 消息上挂载 **1 个**对话级 `cache_control` 断点（`params[params.length - 1]`）。当工具循环中途插入 `user` 消息或 `custom_message`（在对话投影中作为 `user`-role 消息发送）后，服务端/转换层不再为先前历史保留独立的中间断点，叠加历史 `thinking` 块被剥离或签名/内容变化导致的数千 token 缩水，造成前缀无法命中先前缓存而整段重新 `cacheWrite`。

## 3. 归属边界与优化建议

`pi-planner-only` 本身不控制模型路由或 Anthropic 消息序列化；不在本插件内增加绕过性的缓存黑魔法。建议按实际归属分两路跟进：

1. **路由/运维侧（`tcuni-claude`）**：
   - 在代理池对 Anthropic 请求启用基于会话 ID 或系统提示+首段消息哈希的**粘性路由（session/prefix affinity）**，避免正常轮次或短暂 429/503 后把同一长上下文切到无缓存账号。
2. **宿主/扩展协同侧（Pi `pi-ai` 与注入类扩展）**：
   - 评估在 `anthropic-messages.js` 为长会话增设第二个对话级 `cache_control` 断点（例如固定在最近一次完整用户轮次或工具循环起点之前，而非仅挂在 `params[params.length - 1]`），使末尾插入的 `custom_message` 仅导致尾部小增量未命中而非整段 170k–190k 重写。
   - 评估 `pi-todo-context` 等非紧急状态快照（`triggerTurn: false`）在工具循环内部是否可延迟到回合结束再写入，避免打断当前轮次的 `thinking` 与工具缓存前缀。
