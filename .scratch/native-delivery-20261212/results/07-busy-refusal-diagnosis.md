# 07｜普通上下文提醒后 Native handoff 忙拒

## 结论

**活动来源和 `busy` 判定相同，首条提醒与调度的判定口径不一致（高置信度）。** `7203e80` 和 `fa0de7e` 都用同一个 Native `status` RPC 和解析器。首条提醒等 100 ms，仅在明确 `busy` 时要求等待，`idle` 和所有 `unknown` 都会发普通提醒。handoff 工具独立查询，等最多 3 s，仅在明确 `idle` 时接受。两个时点之间的活动变化也能产生同样的表象。

**两次实录的忙拒都发生在一个已启动、尚未退出的异步 worker 执行期间（高置信度）。** 4090 `01a24f8e` 对应 `3a84db01`，`01a240b6` 对应 `9df1649e`。两条异步启动回执均早于各自的普通提醒，两个 worker 均在调用前已有 transcript、在忙拒后才到终态。提醒到调用之间无新的派单、结束、完成通知或可见 status 事件。两次回执都明确简报未保留。工具忙拒的直接原因与源码吻合，历史提醒为何走普通分支仍无法判定。没有当时的提醒 RPC 回包或加载版本。两条记录均不足以把该分支归因于 `fa0de7e`。

## 两端如何读取活动状态

| 环节 | `7203e80` 位置 | `fa0de7e` 位置 | 行为 |
| --- | --- | --- | --- |
| 普通或忙提醒 | `index.ts:225–250,380–395,631–664` | `index.ts:224–249,379–394,631–664` | assistant `message_end` 更新上下文，按 `claimContextWarning()` 每次越过阈值提醒一次。高上下文要求严格大于 `contextWarnTokens`，默认 150k，可由 `PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS` 覆盖，两例日志显示 200k。Native 且自发 handoff 未关闭时调用 `nativeActivity(100)`，再次校验当前模式、会话、generation 和高上下文。只有 `busy` 发忙提醒，其他返回值都走普通提醒。`handoffMode=off` 走仅建议的提醒。 |
| 忙提醒后的解除 | `index.ts:397–421,661–662,772–778` | `index.ts:396–420,661–662,772–778` | 后续 `message_end` 或同会话 `subagent:async-complete` 触发 `checkNativeBusyContextCleared()`。仅在仍处于高上下文、已发忙提醒且无同类在途检查时重新请求 100 ms 状态。明确 `idle` 才发普通提醒。首次 `unknown` 会清掉 `contextWarnedBusy`，无法借这条机制补查首条普通提醒。 |
| 工具接收简报 | `index.ts:835–850`，`handoff.ts:201–238,337–350` | `index.ts:835–850`，`handoff.ts:307–344,447–460` | 工具走 `schedule()`、`#refusal()` 和 `#scheduleNative()`。活动查询之前另查本地 Lite 锁及在途委派、重复 pending、显式请求或同一上下文阈值等条件。本案回执来自后面的 Native 查询，默认 3000 ms。等待期间校验简报所有权、版本号、模式和会话。`busy` 与 `unknown` 都清掉这次 pending 并恢复显式请求标志，分别返回不同文本。只有 `idle` 返回已调度。 |
| 真正换会话前 | `handoff.ts:352–386` | `handoff.ts:462–496` | 收集 Git 信息后再独立查询一次，默认 3000 ms。此处非 `idle` 则转为仅手动重试并保留简报。本案两条回执发生在工具接收简报阶段。 |

`RootHandoff.nativeActivity()` 包装 `#nativeActivity()`，每次生成新 request ID，在事件总线上发 `subagents:rpc:v1:request`（`method: "status"`），只消费对应的 v1 reply，超时或完成后取消订阅。`nativeStatusActivity()` 校验 fleet 与 async snapshot，`fleet.totalActive > 0` 或 snapshot 中任一 run 为 `queued`/`running` 即 `busy`。`complete`、`failed`、`partial`、`paused`、`stopped`、`rejected` 这六种状态本身不算活动。失败回包、传输异常、缺失或不合规快照及超时返回 `unknown`。没有基于 `generatedAt` 的新鲜度阈值，没有 31–49 秒活动窗口，也没有跨请求复用状态。`contextWarnedBusy` 是提醒标志，Native cost 缓存也不参与判定。位置为 `7203e80 handoff.ts:99–102,125–146,240–266` 和 `fa0de7e handoff.ts:121–124,147–168,346–372`。

两机现装 pi-subagents `0.90.0` 的实现文件哈希一致。其 `src/extension/rpc.js:73–142,604–631` 优先按当前会话读取内存 fleet，包含前台控制记录和归属会话的活动异步 job。需要时先走 status executor，再构建同样的 fleet 和 snapshot。`src/runs/background/async-status-snapshot.js:6–23` 按会话归属合并 `asyncJobs` 和 `fleetJobs`，按异步 ID 去重。刚结束的任务在来源已更新到终态时，单凭尚未消费完成通知不会造成 `busy`。来源仍报告活动或前台控制记录尚在时，读取仍可能为忙。历史两次 RPC 的实际 fleet 和 run 字段无存档可核对。

## 4090 原始事件对照

按根会话 JSONL 文件顺序给 assistant 编 R，使用外层事件时间并换算为北京时间。使用 `toolCallId` 配对两次 handoff 回执，按启动回执的异步 ID、`parentSessionId`、run ID、对应的 transcript 和 `_meta.json` 验证任务归属与终态。下表仅保留事件分类和时间，回执为扩展固定文本。

| 根会话 | 提醒前与提醒 | 提醒至拒绝 | 后续终态与恢复 |
| --- | --- | --- | --- |
| `01a24f8e` R79→R80（早期组） | 12/07 17:45:44.986 R78 发异步 worker 调用，17:45:45.051 回执关联 `3a84db01`，同轮还有普通 shell 调用。worker transcript 起于 17:45:45.520。17:45:52.054 R79 普通提醒（约 206k，阈值 200k）。 | 17:46:23.746 R80 发 handoff，间隔 **31.692 s**。17:46:23.757 回执 `ok=false`。提醒和调用之间无子任务启动、结束、status、完成通知，亦无其他 JSONL 条目。 | R81、R86 对同一 run 等待。17:48:14.781 R89 status 仍显示进程终态为 `pending`。17:53:00.875 transcript 末条，17:53:00.890 同 run 元数据记录退出码 0，R90 获完成结果，17:53:04.755 R91 落完成通知。首次调用没有配对接收。 |
| `01a240b6` R92→R93（窗前启动） | 12/11 17:54:23.569 R92 发 worker 调用，17:54:23.739 异步回执关联 `9df1649e`。17:54:23.742 同轮普通提醒（显示约 200k，阈值 200k，数值经格式化）。worker transcript 起于 **17:54:24.959**，晚于提醒约 1.217 s。 | 17:55:12.379 R93 发 handoff，间隔 **48.637 s**。17:55:12.401 回执 `ok=false`。区间内除该已派单 worker 的 transcript 开始外，无另一子任务启动、结束、status 或完成通知。根 JSONL 提醒后下一条即该调用。 | 18:05:07.476 transcript 末条，18:05:07.507 同 run 元数据记录退出码 0，18:05:07.720 R94 完成通知。18:05:45.298 R95 改写简报后获调度。18:05:49.397 在 `01a26490` 的 transfer 证实接收的是 R95 简报，且 R93 与 R95 的简报不同。 |

两条工具回执均为 `Handoff refused: Native activity is busy; subagents are still running; the brief was not kept. Wait for them to finish, then call handoff again with the full brief.`

`3a84db01` 在提醒前已有 transcript，且拒绝后仍有非终态证据。`9df1649e` 在提醒前已获异步启动回执，随后才出现首条 transcript，调用时已实际执行数十秒。提醒时该 run 在 status 来源里究竟已可见为 `queued`/`running`，或还未被投影到快照，日志无法判定。两例都可排除“对应 worker 已退出，仅完成通知未消费”作为忙拒解释。两份元数据均由 `parentSessionId` 核实归属，关联的其他同父元数据分别为 12 份和 3 份，未发现另一份有区间内活动证据的同父 run。回执未提供触发 `busy` 的 run ID 或来源字段，无法直接核实是 fleet 还是 snapshot 命中，也无法排除未持久化的其他活动。普通提醒与紧邻的根事件相隔约 1 ms 和 3 ms。仅凭落盘时间无法证明探测耗时，实录没有直接证据支持 100 ms 超时归因。

## 源码与安装版本

- **源码 `7203e80`。** 以 `git show` 和 `git archive` 读取提交版本。通过离线夹具证实首条提醒会把查询超时或失败当成可建议 handoff，而调度端有独立的保守准入。
- **现用安装 `fa0de7e`。** 本机和 4090 当前 settings 均选择改名后的 `pi-tech-lead`。两机 `pi-tech-lead` Git 安装目录 HEAD 均为 `fa0de7e`，其提交版 `handoff.ts` 与 `index.ts` 文件哈希跨机一致，工作区中这两个文件与各自 HEAD 的 diff 为空。旧名 `pi-planner-only` 目录本机 HEAD 为 `ba14bbc`，4090 为 `fa0de7e`，未用旧名目录代替现用安装。
- 源码对象库不含 `fa0de7e`，因此分别从两个对象库用 `git archive` 导出后 `diff -u`。状态解析器、Native `#scheduleNative()`、公共和私有活动查询、首次提醒、忙后复查和完成监听的对应代码块逐字节一致。差异主要涉及接收 transfer、重试与交付所有权、模式恢复，以及 `handoffModeSetting` 读取环境值的实现。没有改变这两个活动检查的超时或结果分支。两个导出版本均通过同一离线夹具。
- **历史运行版本未知。** 4090 现用目录的 clone reflog 为 12/08 21:03:35，旧名目录当前 `fa0de7e` 的 reflog 记录为 12/08 16:55:03。前一会话 `01a24f8e` 12/07 16:10:37 开始，后一会话 `01a240b6` 12/04 19:00:57 开始。两条日志都未记录进程实际加载的提交。安装历史中 `34542ea` 引入忙感知提醒，其父提交 `index.ts:368–380,499–508` 直接发普通提醒、不查 Native 状态，同时其 `handoff.ts:235,240` 已有相同忙拒回执及状态查询。这个历史实现能解释同样的表象，证据不足以确认两场运行加载了该实现。

## 离线复现

临时目录 `/project/tmp/native-delivery-20261212/ticket07/` 保留两份提交归档、原文件差异和夹具。夹具复用源码 `native-handoff.test.mjs` 的假 host 和假事件总线，驱动实际的 `session_start`、`message_end` 与注册的 `handoff` 工具。以模拟高上下文越过 200k 阈值，在相应的请求 ID 上回包。两次探测之间以切换快照模拟时间经过，无需实际等待 31–49 s。150 ms 试验使用真实计时器。没有加载正式会话、发模型请求或重放业务任务。

在 `7203e80/` 与 `fa0de7e/` 各运行一次：

```sh
TMPDIR=/project/tmp/native-delivery-20261212/ticket07/tmp \
PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS=200000 \
node --test busy-refusal-audit.test.mjs
```

| 注入情形 | 两版本实测结果 |
| --- | --- |
| 同一 `running` run，两次迅速回包 | 忙提醒 → 忙拒且未保留。 |
| 首次 `idle`，下一次 `queued` | 普通提醒 → 忙拒且未保留。复现快照间状态变化。 |
| 同一 `running` run，两次均在 150 ms 回包 | 普通提醒 → 忙拒且未保留。复现首个探测超时而第二个成功。确认使用两个不同 request ID，终态后再次提交获调度。 |
| 两次都是匹配 ID 的失败回包 | 普通提醒 → `unknown (failure reply)` 拒绝且未保留。 |
| 两次都是 `complete`，没有发送完成通知 | 普通提醒 → 允许调度。 |

两版本各 **5/5 通过**。复现了现行代码可产生同样的忙拒序列。没有复现历史两次 RPC 的实际时序或确认其触发分支。

## 缺陷记录

- **缺陷与复现证据。** Native 首条高上下文提醒在 `unknown` 时仍发可推进 handoff 的普通建议。两版本在持续运行且回包需 150 ms 的夹具中均复现普通提醒、忙拒、pending 清空。忙拒本身阻止在途任务被交接打断，风险来自提醒误导以及被拒简报需重写。
- **影响范围。** Native、handoff 已启用、越过上下文阈值时，提醒查询超时、失败或解析无效可触发。及时收到 `idle` 后状态变化也可导致相同回执，这是独立的时序情形。实录有两次症状，其中主窗早期组一次，窗前会话一次。现装版本发生率未知。
- **严重程度：中。** 交接未执行，原会话和子任务仍在，等待后可用完整简报重试。有一例确认重写并成功接收。原提交简报未被 handoff 保存，会造成重复生成及连续性中断，且额外消耗发生在高上下文时。
- **建议修复方向。** 区分首条提醒的确认空闲与状态未知。未知时提示暂缓或复查，明确空闲后再建议提交。保留工具调用时的独立忙保护。用迟到回包和持续运行的离线夹具验收。另行评审是否要让忙拒简报支持可恢复的手动重试。
- **仍待证。** 两个历史进程实际加载的扩展版本、两次提醒当时 RPC 是否发出及其耗时和判定、`9df1649e` 在提醒时的快照可见性、两条调用的 fleet/snapshot 实际命中。现有日志无法区分历史无感知提醒、现行 `unknown` 分支或当时的快照时序。确认现装版本线上影响需要可核对加载提交的运行记录及脱敏的两次状态查询结果。

## 工作区核对

`git status --short | wc -l` 起止均为 `16`，完整短状态一致。`git diff --stat` 起止逐字节一致，`git diff HEAD --binary` 与 `git diff --cached --binary` 的 SHA-256 起止分别一致。已有 staged 项 `docs/lite-mode.md` 保持不动，本次新增 staged 项为零。仓库内仅新增本报告。
