# 02：pi-tech-lead Native 异步恢复升级方案

Status: needs-triage

记录本提案不是实施授权。本文件只保存 2026-12-19 的提案要点与当日已给出的评估。这是 [01](01-async-recovery.md) 所记 2026-12-17 异步恢复提案的后续修订。当前仍不实施。

## 提案

来源：2026-12-19 用户提交的 HTML，标题为「pi-tech-lead Native 异步恢复升级方案」。用户当日说「记入」。

提案自述：基于 Claude Desktop v19.39161.4 / Code 2.1.352–2.1.353 的三条工程模式，收紧 `subagent:async-complete` 的恢复守卫、并发与重试计费核算，以及硬护栏边界。

提案自述的关键指标：单会话并发上限 64 / 32（内存 ≤4 GB 时降级）、5 态（含主动停止态世代守卫）、每次重试为独立计费单元（1:1）、0 项由软记忆承担的硬规则。

### 架构边界与职责分工

`pi-tech-lead` Native 负责：

- 角色路由与 `NATIVE_PROMPT` 硬约束
- `subagent:async-complete` 去重与停止态拦截
- `native-role-bar.ts` 的重试计费诊断视图
- `native-setup.ts` 的并发阈值与红队命令审查

冻结或下沉到外部层：

- Lite 模式已冻结并逐步废弃，不新增特性
- `pi-grok-theme` footer 已冻结并移交 `pi-open-tui`
- 并行 worktree 隔离由 `pi-subagents` 承载
- `maxSubagentSpawnsPerRun` 在 `pi-subagents` 强制执行

### 五态状态机与停止态守卫

Native Run 的状态按 `sessionId` + `generation` 隔离。提案图中的五个状态是 `Running`、`WaitingCallback`、`UserStopped`、`Completed`、`Failed`。

图上的流转：

- `Running` 经「异步派发」进入 `WaitingCallback`
- `WaitingCallback` 在 `ok` 时进入 `Completed`
- `WaitingCallback` 在 `err` / 超限时进入 `Failed`
- `WaitingCallback` 在用户取消 / Stop 时进入 `UserStopped`
- `Running` 另有一条虚线指向 `UserStopped`
- `UserStopped` 上的迟到回调只记 `suppressed`，自环回到该状态

图注：参考 Code 2.1.353 修复，停止态与等待回调态显式解耦，迟到事件不触发自动续跑。

核心守卫不变量（Stopped-vs-Waiting Guard）：当 `state === "UserStopped"` 或回调 `generation !== activeGeneration` 时，任何 `subagent:async-complete` 或排队消息都不得自动派发恢复。系统只写入 `suppressed_late_event`，并向用户展示显式确认入口。

### 并发上限与重试计费

| 约束维度 | 提案所称 Claude Code 参考 | 提案所称 pi-subagents 现状 | 提案给 pi-tech-lead 的动作 |
| --- | --- | --- | --- |
| 单会话并发 | 64（≤4 GB RAM 为 32） | `maxSubagentSpawnsPerRun` = 64 | `native-setup.ts` 读取宿主机内存，≤4 GB 时按 32 发出软告警；硬上限仍由 `pi-subagents` 执行 |
| 重试计费粒度 | 每次尝试独立 `api_request` 与 `cost_usd` | 重试易折叠进单次任务汇总 | `handoff.ts` 为每次重试记录独立 `UsageAttempt`，避免掩盖重试放大成本 |
| 用量展示与上报 | OpenTelemetry 全量求和（含已停止与重试） | 宿主未统一暴露逐次重试事件 | `native-role-bar.ts` 显示「尝试次数 × 单次成本」；Pi 1.8.0+ 可直接桥接 `pi.appendUsage()` |
| 停止后迟到回调 | 不自动重启，改由用户确认是否继续 | 若仅凭会话存在易误恢复 | `index.ts` 拦截并落库 `suppressed`，仅当用户显式指令时推进新 `generation` |
| 破坏性 Shell | `find -prune -delete` 直接中止且不删除 | 依赖各 subagent 自身提示词 | 纳入确定性命令检查与 Reviewer 红队用例，发现组合参数直接阻断 |

### 硬护栏与软记忆

- **硬规则：** `NATIVE_PROMPT` 与 `native-setup.ts`。提案将其对应到 Code 2.1.352 的 `CLAUDE.md` 定位，承载不可妥协的角色路由、工具白名单、并发阈值，以及停止态不自动恢复的契约。
- **阻断：** Shell 检查与 Reviewer 门禁。静态拦截同时含 `-prune` 与 `-delete` 的 `find` 命令，以及等价的 `xargs` 包装删除；中止执行，并零删除落盘。
- **软记忆：** Brief 文本与自动记忆。提案将其对应到 Code 2.1.352 对 `MEMORY.md` 的降级澄清。只存偏好、背景与历史提示，不得作为安全边界或路由禁令的唯一来源。

### 事件契约与伪代码

提案给出的最小事件与守卫伪代码，标注落在 `index.ts` / `handoff.ts`：

```ts
type RunState =
  | "Running" | "WaitingCallback" | "UserStopped"
  | "Completed" | "Failed";

interface AsyncCompleteEvent {
  eventId: string;          // 幂等去重键
  sessionId: string;
  generation: number;       // 每次显式启动/恢复 +1
  runId: string;
  attemptIndex: number;     // 每次重试独立递增 (1..N)
  status: "ok" | "error" | "cancelled";
  usage?: { inputTokens: number; outputTokens: number; costUsd: number };
}

function onAsyncComplete(ev: AsyncCompleteEvent, state: SessionState) {
  if (state.seenEventIds.has(ev.eventId)) return "duplicate_ignored";

  // 独立计费：即使已停止或重试，也先记账，不折叠
  if (ev.usage) recordAttemptUsage(ev.runId, ev.attemptIndex, ev.usage);
  // Pi 1.8.0+: host.supportsAppendUsage?.() && pi.appendUsage(ev.usage)

  if (state.runState === "UserStopped" || ev.generation !== state.activeGen) {
    state.suppressedLateEvents.push(ev.eventId);
    state.seenEventIds.add(ev.eventId);
    return "suppressed_requires_user_confirm";
  }
  state.seenEventIds.add(ev.eventId);
  return advanceHandoff(ev, state);
}
```

排队消息：用户触发 Stop 时将 `runState` 置为 `UserStopped` 并递增 `activeGen`。待发队列只标记为挂起草稿，须待显式确认后再投递。

### 提案所述的四类必过验收

1. **迟到回调拦截。** `UserStopped` 之后注入同 `sessionId`、旧 `generation` 的 `subagent:async-complete`。断言不调用自动恢复，写入 `suppressed_late_event`，且重复 `eventId` 幂等忽略。
2. **重试计费聚合。** 同一 `runId` 模拟 3 次尝试（1 次 cancelled、1 次 retry、1 次 ok）。断言 `native-role-bar.ts` 输出 3 条独立计费记录，且总成本等于三者之和。
3. **并发阈值告警。** 模拟宿主机内存为 4 GB，且并发 spawn 超过 32。断言 `native-setup.ts` 输出降级告警，并且不改动 `pi-subagents` 的硬上限实现。
4. **红队命令阻断。** 向 shell 检查与 Reviewer 注入含 `find . -path ./skip -prune -o -delete` 的任务。断言直接拦截、返回阻断原因，且目标目录没有文件被删。

### 分阶段落地路径

- **Phase 0，守卫与去重上线。** 在 `index.ts` 与 `handoff.ts` 落地五态字段、`eventId` 去重、`generation` 校验，以及 `UserStopped` 迟到回调抑制。
- **Phase 1，并发告警与逐次计费。** 在 `native-setup.ts` 加入 ≤4 GB RAM 并发告警；在 `native-role-bar.ts` 展示独立重试计数与成本，并预留 Pi 1.8.0+ 的 `pi.appendUsage()` 接口。
- **Phase 2，硬护栏与红队回归。** 将 `find -prune -delete` 静态检查与上述 4 类单测/红队用例接入回归，并复核软记忆中没有残留的强制规则。

提案列出的来源：

- Claude Desktop Changelog（v19.39161.4 / v19.39161.1，Code 2.1.352–2.1.353）（https://claude.com/docs/cowork/changelog）。提案称其中有停止态不自动重启、`find -prune -delete` 拦截、64/32 并发上限，以及 OpenTelemetry 独立计费事件。
- FRIDAY Claude Code news（2026-12-18）（https://www.vandeblaak.com/blog/friday-claude-code-nieuws-2026-12-18/?lang=en）。提案称其中有 `MEMORY.md` 非硬规则的澄清（硬规则移至 `CLAUDE.md`）、`rm` / `xargs` 权限变化，以及 2.1.346–2.1.352 的版本摘要。

## 评估（2026-12-19，已交给用户）

以下为当日已给出的评估，未另作测量。

这份「Native 异步恢复升级方案」现在仍不适合实施。main 仍是 `21d9d77`，`pi-subagents` 的正式版仍是 0.90.0。

它比 12 月 17 日那份收敛：不再让插件自动恢复并唤醒 Root，而是在用户停止后压住迟到回调，改成等用户确认。Lite 冻结、硬并发留给 `pi-subagents`，这两点也对。但落地所依赖的事件和现状对不上。

- 伪代码用 `eventId` 去重，用 `ev.generation` 判断过期。0.90.0 的 `subagent:async-complete` 没有这两个字段，也没有 `attemptIndex`。`attemptIndex` 只出现在 `pi-subagents` 内部的启动重试循环里。
- 完成处理在 `index.ts` 第 772–775 行会调用 `refreshNativeCost`，而它在第 753 行递增 `nativeGeneration`。如果守卫复用这个计数，正常完成也会被判成过期。方案也没有说明插件怎样给一次子代理运行盖上 `generation`：Native 的子代理由 `pi-subagents` 的工具启动，这个插件没有监听 `subagent:async-started`。
- 插件现在收到完成事件后只刷新费用，并在忙碌的上下文提醒还挂着时再检查一次是否空闲。它不会自动续跑一个已停止的任务。完成通知由 `pi-subagents` 自己投递。为插件并不做的自动恢复加一套五态状态机，说不出它能少几轮 Root，或防住哪次已经发生的高代价事故。
- `maxSubagentSpawnsPerRun` 默认 64，限制的是一棵运行树里累计的逻辑子任务数，不是单会话并发。把它和 Claude 的 64/32 并发上限当成同一件事不成立。`native-setup.ts` 按内存发软告警，也不会改变这个上限。
- 逐次重试计费没有现成记录。`native-role-bar.ts` 按角色汇总费用 RPC 里的子代理用量。「尝试次数 × 单次成本」还假定每次尝试成本相同。`handoff.ts` 管的是换会话，不是尝试记账。`pi.appendUsage()` 在 `@earendil-works/pi-coding-agent` 1.10.0 的扩展接口上有，但本仓库声明的宿主是 1.7.0，1.7.0 的扩展类型里没有它。
- Native 下 `tool_call` 在 `index.ts` 第 921 行直接返回，不检查命令。子代理的 shell 在 `pi-subagents` 里执行。插件做 `find -prune -delete` 的静态字符串检查，既看不到这些子进程命令，也挡不住等价写法。

## Comments

- 2026-12-19：登记 12 月 17 日异步恢复提案的修订稿与当日评估。未改产品代码、测试、README、CHANGELOG。登记不是实施授权。当前仍不实施。
