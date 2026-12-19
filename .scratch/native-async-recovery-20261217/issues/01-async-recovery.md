# 01：pi-tech-lead 事件驱动异步恢复集成方案

Status: needs-triage

记录本提案不是实施授权。本文件只保存 2026-12-17 的提案要点与当日已给出的评估。当前不实施自动恢复。

## 提案

来源：2026-12-17 用户提交的 HTML。文档标题为「pi-tech-lead 事件驱动异步恢复集成方案」，正文标题为「事件驱动异步恢复：Native 模式集成方案」。

范围只面向 Native 模式（Lite 已冻结）。提案参考 Claude Code MCP Events 的「订阅推送、告别轮询」，要把 `subagent:async-complete` 升级为带幂等与护栏的薄层恢复机制。

提案自述的约束：5 种规范化事件类型、1 个统一事件消费入口、2 轮自动恢复上限、0 个主动轮询循环。

### 从 MCP Events 借鉴的部分

Claude Code v2.1.345+（2026-12-15 Beta，通过 `CLAUDE_CODE_EXPERIMENTAL_MCP_EVENTS=1` 启用）允许会话订阅 MCP Server 推送的异步事件。例如构建完成时自动唤醒并继续响应，模型不再反复轮询状态。

MCP Events（外部服务）：订阅 MCP Server 异步推送；外部构建或任务结束时唤醒会话；聚焦减少轮询、由事件触发响应。

`pi-tech-lead`（薄层本地）：订阅 `pi-subagents` 的子代理生命周期事件；完成、阻塞、失败、check-in 触发受控恢复；不自建调度器，只做契约校验与防环。

推送回调不替代人工裁决，也不赋予新权限。`RootHandoff` 遇到 `busy` 时，可以登记「待空闲触发」的只读提醒，Root 不必反复调用 `subagent_status`。

### 提案对现有 Native 能力的盘点

| 位置 | 提案所称已有机制 | 提案所称缺口 |
| --- | --- | --- |
| `index.ts:772` | 监听 `host.events.on("subagent:async-complete")` | 只刷新费用并清理忙碌提示，未区分完成 / 阻塞 / 失败 / check-in |
| `index.ts:770` | 发送 `subagents:rpc:v1:request`（`method: "cost"`） | 单次拉取费用快照，与 `native-role-bar.ts` 耦合 |
| `handoff.ts:362` | `#nativeActivity()` 发送 `method: "status"` RPC | 3 秒超时的请求-应答；遇到 `busy` 只能拒绝并让模型稍后重试 |
| `index.ts:34` | `NATIVE_PROMPT` 禁止重复调用 `subagent_status` 轮询 | 仍缺结构化回调，接不住「不轮询之后怎么恢复」 |

### 薄层事件契约

提案称 `pi-subagents` v0.91 已提供 9 个拆分工具：后台完成会唤醒父代理；交互会话没有 `timeoutMs` 时以 check-in 替代 30 分钟硬杀。`pi-tech-lead` 在消费侧定义最小规范化结构，避免绑定底层实现细节：

```ts
type NativeAsyncEventKind =
  | "completed"
  | "blocked"
  | "failed"
  | "check_in"
  | "timeout";

interface NativeAsyncEvent {
  version: 1;
  eventId: string;           // 幂等去重键
  sessionId: string;         // 归属 Root 会话
  runId: string;             // 子代理运行 ID
  agent: string;             // worker | scout | architect | reviewer
  kind: NativeAsyncEventKind;
  blockedKind?: "design_choice" | "interface_mismatch" | "two_failures" | "approval";
  occurredAt: number;
  summaryRef?: string;       // 产物路径或摘要指针（不含长日志）
}
```

### 护栏

1. **去重与幂等消费。** 以 `eventId` 为键；缺省时回退 `` `${runId}:${kind}:${Math.floor(occurredAt/1000)}` ``。维护有界 LRU（提案举例为最近 128 条）。同一终态重复送达只刷新一次费用与状态，不二次唤醒 Root。
2. **过期会话守卫。** 消费前同时校验 `event.sessionId === activeSessionId`、`nativeGeneration` 未递进、以及 handoff 的 `#revision` 未变更。切会话、reload 或关闭之后的晚到事件直接丢弃。
3. **自动恢复防环上限。** 复用 `HANDOFF_AUTO_LIMIT` 的思路：同一 `runId`，或连续没有真实用户输入的自动恢复，默认上限为 2 轮。遇到 `blocked`，或连续 2 次 `failed`，立即停止自动续派，交回 Root 或用户裁决。
4. **授权与上下文边界。** 异步事件通知统一标记为插件事实通知，不升级为新的用户授权。不把完整子代理日志塞进通知正文，只传 `runId`、`kind`、`blockedKind` 与 `summaryRef`。

### 分期与提案所称依赖

| 阶段 | 文件 | 改动要点 | 提案所称依赖 |
| --- | --- | --- | --- |
| P1 立即可做 | `index.ts` | 扩展 `subagent:async-complete` 处理函数：解析最小 Schema，加 LRU 去重与 `nativeGeneration` 守卫，向 Root 发送简洁的非阻塞状态摘要 | 无（基于现有总线） |
| P1 立即可做 | `handoff.ts` | 新增 `onAsyncTerminalEvent()`：此前因 `busy` 拒接交接时，事件到达且确认 `idle` 后发一次「可重新调用 handoff」提醒，不自动越权发起切换 | 无 |
| P1 立即可做 | `native-setup.ts` | 检查 `pi-subagents` 版本与工具集，只读输出是否具备事件推送能力 | 无 |
| P1 立即可做 | `handoff.test.mjs` / `index.test.mjs` | 补单测：重复 `eventId` 幂等、跨会话晚到事件丢弃、`blockedKind` 原样透传、连续 2 轮触发止损 | 无 |
| P2 上游协同 | `pi-subagents` + Pi core | 请求上游在 `subagent:async-complete`（或新的 `v2` 事件）中携带 `runId` / `kind` / `blockedKind` / `check_in`，并与 Pi 1.10+ `ToolPark`（`sleep` / `wait`）语义对齐 | 上游版本升级 |

边界：`pi-tech-lead` 不在插件内实现定时轮询器、持久化任务队列或外部 MCP 订阅守护进程。长任务运行、`check_in` 计时与后台进程托管继续由 `pi-subagents` 与宿主（Pi core）负责。

提案列出的来源：

- MCP events are now in beta in Claude Code — Claude Changelog（https://claude.com/changelog/mcp-event-subscriptions-in-claude-code）
- pi-subagents（v0.91 九工具拆分与后台 check-in）（https://github.com/nicobailon/pi-subagents）
- pi-subagents-hub（Pi 1.10.0 ToolPark 基线）（https://pi.dev/packages/pi-subagents-hub）

## 评估（2026-12-17，已交给用户）

以下为当日已给出的评估，未另作测量。当前不实施自动恢复。

- main 上 `index.ts` 第 772 行监听 `subagent:async-complete`。当前处理只刷新费用，并复查一条忙碌上下文警告能否清除。
- 提案中的规范化字段 `eventId`、`kind`、`blockedKind`、`check_in` 不在已发布的 `pi-subagents` 0.90.0 事件上。该事件包含 `runId`、`sessionId`、`state`、`success`、`triggerTurn`。把 P1 称为「无依赖、现有总线」不准确。v0.91 尚未发布。
- `pi-subagents` 已经投递完成通知，并且可能设置 `triggerTurn`。插件再发一条恢复摘要，可能把 Root 唤醒两次。
- 完成处理函数调用 `refreshNativeCost`，该调用会递增 `nativeGeneration`。要求 `nativeGeneration` 不得递进的过期事件守卫，会把一次正常完成当成过期事件。
- Native handoff 在忙碌时拒绝，并不保留简报。之后可以提醒再调用 handoff，但简报已经不在。
- 提案写 `HANDOFF_AUTO_LIMIT` 默认 2。现有配置键是 `handoffAutoLimit`，默认 3。
- main 的 `NATIVE_PROMPT` 没有禁止轮询 `subagent_status` 的句子。那句话只在 PR [#69](https://github.com/bioShaun/pi-tech-lead/pull/69) 改写后的提示词里。

## Comments

- 2026-12-17：登记提案与当日评估。未改产品代码、测试、README、CHANGELOG。登记不是实施授权。当前不实施自动恢复。
- 2026-12-19：后续修订另记在 [02](02-async-recovery-upgrade.md)。本票正文未改。登记不是实施授权。
