<!-- 来源：architect 方案（只设计，未获实施授权）。Root 原样存档，未改写。lite 冻结，实施需负责人另行授权。 -->

# 方案：Native 首条高上下文提醒区分“确认空闲”与“状态未知”

> 只做设计，未获实施授权。lite 已冻结。本方案只用于缺陷立项，状态标 `ready-for-human`，实施要等负责人另行授权。
> 依据：`.scratch/native-delivery-20261212/results/07-busy-refusal-diagnosis.md`，以及 `7203e80` 提交版的 `index.ts`、`handoff.ts`、`index.test.mjs`、`native-handoff.test.mjs` 和复现夹具。提交版内容取自 `/project/tmp/native-delivery-20261212/ticket07/7203e80/` 下用 `git archive` 导出的副本。未以工作区文件为依据。
> 未核实的一项：CONTEXT.md 里的 Native 提示长度契约原文，本次没有读到，没有覆盖。第 3、4、6 节把它列为实施前必须先核对的条件，不当作已确认的事实。

---

## 1. 背景与边界

**背景**
- Native 模式下，handoff 未关闭、上下文刚越过阈值时，`index.ts` 的 `onMessageEnd` 会调一次 `runtime.handoff.nativeActivity(100)`。
  - 只有 `"busy"` 走忙提醒。
  - `"idle"` 和全部 `"unknown (…)"` 都走普通提醒，文案是 “prepare a complete handoff brief with the handoff tool”。
- handoff 工具在 `handoff.ts` 的 `RootHandoff.#scheduleNative` 里另查一次，最多等 3000 ms，只有 `"idle"` 才接受。`busy` 和 `unknown` 都会清掉 pending，并回执 “the brief was not kept”。
- 夹具已复现两种情况：回包要 150 ms 的持续运行 run，以及失败回包。两种都是“普通提醒 → 调度端拒绝 → 简报丢失”。

**本次改动范围（Scope）**
1. `index.ts` 的 `onMessageEnd` 首条提醒分支：状态未知时不再发建议 handoff 的普通提醒，改发“暂缓”提醒，并进入复查。
2. `index.ts` 的 `sendContextWarning`：新增 `"unknown"` 分支的提醒文案，长度受第 3 节约束。
3. `index.ts` 的 `checkNativeBusyContextCleared`：维持现状，靠 `contextWarnedBusy` 的语义扩展覆盖 unknown 后的复查。只需确认无需改动，不改逻辑。
4. 在 `native-handoff.test.mjs` 增加回归用例和故障注入用例。

**明确不做（Non-Goals）**
- 不改 `handoff.ts`：`#scheduleNative`、`#nativeActivity`、`nativeStatusActivity` 不动，忙拒和 unknown 两条回执文案不动，“简报不保留”的语义不动，也不引入任何简报持久化或可恢复重试。忙拒时的简报能否恢复，另行评审，只作备注。
- 不改调度端的 3000 ms 超时和真正换会话前的二次查询。
- 不改提醒端探测超时（100 ms），不加缓存，不加新鲜度阈值，也不跨请求复用状态。
- 不承诺消除“首次探测 idle、调用时已 queued/running”这类时序竞态。这一情形只靠调度端的独立忙保护处理。
- 不改 `NATIVE_PROMPT`、handoff 工具的 description 和 promptSnippet、`handoffMode()==="off"` 的仅建议提醒、Lite 路径。
- 不把修复移植到现装的 `fa0de7e`（pi-tech-lead 安装目录），由负责人另定。
- 威胁模型边界：
  - 以下都不阻断交付：改动前已有的行为；提醒 RPC 与调度 RPC 之间活动状态的真实变化；同权限本地进程在两次检查之间的竞态，包括伪造或抢先发出 `subagents:rpc:v1:reply:*` 事件，或在检查与写入之间把文件换成符号链接、硬链接；用户没要求的额外防护。
  - 例外是本次改动让上述情形新增可达。
  - 已有行为也不阻断交付：首条探测等待期间 `nativeGeneration` 变化会直接 return、本轮越阈值不再提醒。本次只承诺不新增此类丢提醒路径。

## 2. 已决定事项

**负责人已锁定**
1. 修复方向是区分“确认空闲（`"idle"`）”与“状态未知（所有 `"unknown (…)"`）”。
2. 保留调度端独立忙保护（`#scheduleNative` 只接受 `"idle"`），不放宽。
3. 暂不实施。本方案只用于立项。

**设计默认（a）：unknown 时的提醒内容与行为，选“暂缓并复查”**
- 首条探测结果不是 `"idle"` 也不是 `"busy"` 时，判为 unknown。行为如下：
  - 发一条“暂缓”提醒：`customType: "planner-only-context"`，同样以 `deliverAs: "steer"` 投递。提醒明确告诉 Root 暂不调用 handoff 工具，且不含 “prepare a complete handoff brief with the handoff tool”。
  - 置 `session.contextWarnedBusy = true`。这个字段的语义从“已发忙提醒”扩展为“已发不可推进 handoff 的提醒，待确认空闲”。字段不改名，在声明处补注释说明。
- 与“每次越阈值只提醒一次”的关系：`claimContextWarning()` 不变，每次越阈值仍只认领一次。最终语义和现有 busy 路径一致：每次越阈值最多一条暂缓或忙提醒，加最多一条建议 handoff 的普通提醒。
- 与 `contextWarnedBusy` 的关系：
  - unknown 和 busy 共用这个标志。
  - 清零路径不变：`recordRootTurn` 回落到阈值以下、`noteCompacted`、`reset`。
- 与 `checkNativeBusyContextCleared` 的关系：逻辑不改。其中“结果不是 idle 时什么都不做、标志保持”正好满足 unknown 后反复复查。
- 已否决的方案：
  - **unknown 时不提醒。** 否决原因：`index.test.mjs` 的 h2 段（Native、auto、没有 status 响应方，因此是 100 ms 超时的 unknown）断言 `h2.sentMessages.length === 1` 且 `customType === "planner-only-context"`。按 AGENTS.md，不得削弱现有断言。
  - **unknown 时直接复用 busy 文案。** 否决原因：文案写着 “Background subagents are still running”，在 unknown 下是不实陈述。
  - **把首条探测超时提到 3000 ms。** 否决原因：每次越阈值的 `message_end` 最多要阻塞 3 s，而且仍然覆盖不了失败回包和无效回包。
  - **让调度端在 busy/unknown 时保留简报。** 否决原因：属于新的持久化和协议，在 Non-Goals 内。

**设计默认（b）：unknown 后恢复为可触发的复查，是**
- 复查靠现有触发点：
  - 后续高上下文 `message_end` 的 `else if (mode === "native" && session.contextWarnedBusy && session.highContext)` 分支；
  - 同会话 `subagent:async-complete` 监听里的 `void checkNativeBusyContextCleared(...)`。
- 复查得到 `"idle"` 时发一次普通提醒并清掉标志；仍是 busy 或 unknown 时保持静默，等下次触发。
- 已知代价：status 持续不可用时，每个高上下文 assistant `message_end` 都会多等最多 100 ms。现有 busy 路径已经是这样，本次不加上限，见第 6 节风险。

**设计默认（c）：不改忙拒回执里“简报未保留”的文案，也不在本缺陷范围内**
- `handoff.ts` 零改动，仅作备注：被拒简报是否可恢复，另立评审。

**设计默认（d）：文案长度**
- 新增的 unknown 提醒文案（advice 段）字符数必须 ≤ 现有 busy advice 字符数。
- 提醒前缀（`[planner-only extension notice, not a user message] Root context is about …`）不变。
- 在 CONTEXT.md 的 Native 提示长度契约里，如果提醒消息另有预算，以该预算为准。实施前须先核对，见第 6 节。

**涉及的冻结范围（供负责人决定解冻多大范围）**

| 冻结项 | 是否改变 | 说明 |
| --- | --- | --- |
| 上下文提醒文案（steer 消息） | **是** | 新增一条 unknown advice，现有 idle、busy、off 三条文案逐字不变 |
| 交接策略（何时建议 Root 调 handoff） | **是** | unknown 从“建议 handoff”改为“暂缓，确认 idle 后再建议” |
| `NATIVE_PROMPT` 和系统提示 | 否 | |
| handoff 工具 description 和 promptSnippet | 否 | |
| 调度端准入和回执文案（`handoff.ts`） | 否 | |
| 简报持久化和协议 | 否 | |

## 3. 接口、数据与异常契约

**`index.ts` · `sendContextWarning(host, tokens, activity)`**
- `activity` 的类型从 `"idle" | "busy"` 扩为 `"idle" | "busy" | "unknown"`，默认值仍是 `"idle"`。
- `handoffMode()==="off"` 时，三种 activity 都输出现有的仅建议文案，不变。
- `"unknown"` 的 advice 草案（英文，与现有文案一致，最终措辞由实施者在约束内定稿）：
  > `Subagent status could not be confirmed — do NOT call the handoff tool yet (it may be refused and the brief discarded). Finish or wait for running subagents; a follow-up notice will say when to hand off. If none arrives, tell the user.`
- 约束：
  - 必须匹配 `/do NOT call the handoff tool yet/`。
  - 不得匹配 `/prepare a complete handoff brief/`。
  - 不得匹配 `/still running/`，避免把未知说成已知。
  - 字符数 ≤ busy advice 字符数。

**`index.ts` · `onMessageEnd` 首条分支（`claimContextWarning()` 为真，且 Native、handoff 未关闭）**
- 探测和事后校验不变：`nativeActivity(100)`，然后校验 `modeOf`、`nativeGeneration`、会话 ID、`highContext`；任一不符直接 return，不发提醒、不改标志。
- 分支改为三路：
  - `"busy"`：`contextWarnedBusy = true`，然后 `sendContextWarning(…, "busy")`，不变。
  - `"idle"`：`contextWarnedBusy = false`，然后 `sendContextWarning(…, "idle")`，不变。
  - 其余（以 `"unknown"` 开头的所有 `NativeActivity` 值）：`contextWarnedBusy = true`，然后 `sendContextWarning(…, "unknown")`。
- 判定写成“非 idle 且非 busy 即 unknown”，避免日后新增 unknown 标签时漏判回普通提醒。

**`index.ts` · `checkNativeBusyContextCleared`**
- 逻辑不变：
  - `contextBusyCheckInFlight` 去重；
  - generation、会话、模式和 `highContext` 事后校验；
  - 只有 `"idle"` 才清标志并发普通提醒。
- 不变量：每次越阈值，普通（建议 handoff）提醒最多一条，并且只在某次探测明确返回 `"idle"` 之后才发。

**`index.ts` · `PlannerSession`**
- 不新增字段，只给 `contextWarnedBusy` 加注释，说明它同时覆盖 busy 和 unknown。
- `reset`、`noteCompacted`、`recordRootTurn` 的清零逻辑不变。

**`handoff.ts`**
- 零改动。`NativeActivity` 类型、`nativeActivity(timeoutMs)` 签名和两条回执都保持 `7203e80` 原样。

**异常与并发边界**
- `nativeActivity` 本身不会 reject：timeout、transport error、failure reply、invalid response 都 resolve 成 unknown 字符串。因此不需要新增 try/catch。
- 首条探测在途时，`contextWarnedBusy` 仍为 false，所以 `async-complete` 不会触发复查，不会重入。
- 标志只在事后校验通过后才置位。session_start 或 reset、shutdown、会话切换之后迟到的回包，仍然沿用现有 return，不发提醒、不置位。现有 `pending context busy probe ignores late reply after ${action}` 测试继续覆盖这一点。

## 4. 验证命令与可证伪完成断言（在实施步骤之前冻结）

约定：`TMPDIR` 一律指向仓库外，例如 `TMPDIR=/tmp/pi-tl-07`，先 `mkdir -p`。单文件运行方式沿用诊断夹具的 `node --test <file>`。如果 `package.json` 的 `test` 脚本对该文件另加了 flag，用脚本里的原样 flag。

**V1 发布门禁**
- 命令：`TMPDIR=/tmp/pi-tl-07 npm run test:release`，预期退出码 0。
- 若报 `Cannot find package '@earendil-works/pi-ai'`，改跑 `TMPDIR=/tmp/pi-tl-07 npm run test:release:isolated`，预期退出码 0，并在报告里注明改跑的原因。
- 现有断言一条都不得删除或削弱。特别是以下三处必须原样通过：
  - `index.test.mjs` 的 h2 段：`sentMessages.length === 1` 和 `"Native context warning is deduplicated"`。新设计下，第二次 `message_end` 会触发一次 100 ms 复查，结果仍是 unknown，不发消息，数量保持 1。
  - `native-handoff.test.mjs` 的 `"Native context warning is busy-aware and emits one idle notice once subagents finish"`。
  - `native-handoff.test.mjs` 的 `busy context warning state clears on ${clearedBy}`。

**V2 新回归用例**
- 命令：`TMPDIR=/tmp/pi-tl-07 PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS=200000 node --test native-handoff.test.mjs`，预期退出码 0。
- 新增用例以 `busy-refusal-audit.test.mjs` 的五个用例为原型，移植到 `native-handoff.test.mjs`，复用其中的 `harness`、`data`、`status`、`schedule`、`heldReply`。修复后的判据如下：

| # | 注入情形 | 修复后应观察到 |
| --- | --- | --- |
| R1 | 同一 `running` run，两次立即回包 | 与现状一致：1 条提醒，匹配 `/do NOT call the handoff tool yet/` 和 busy 文案；`schedule` 返回 `ok:false`，文本匹配 `/Native activity is busy.*brief was not kept/` |
| R2 | 首次 `idle`，第二次 `queued` | 与现状一致（特征测试）：1 条普通提醒，匹配 `/prepare a complete handoff brief/`；`schedule` 忙拒且简报未保留。提醒层面不承诺消除，断言注释写明“仅由调度端忙保护处理” |
| R3 | 同一 `running` run，两次都在 150 ms 后回包（真实计时器） | ① `planner-only-context` 恰好 1 条，匹配 `/do NOT call the handoff tool yet/`，**不**匹配 `/prepare a complete handoff brief/`<br>② 若仍调 `schedule`：`ok:false`，忙拒，两次请求的 requestId 不同<br>③ 把响应改为立即回包的 `complete` 后，`schedule` 返回 `ok:true`<br>④ 复查分支：立即回包 `complete` 并 emit `subagent:async-complete`（`sessionId:"source"`），`await setImmediate` 后普通提醒总数为 2，第 2 条匹配 `/prepare a complete handoff brief/`<br>⑤ 结束时清掉所有 150 ms 计时器 |
| R4 | 两次匹配 ID 的失败回包（`{version:1, success:false}`） | ① 1 条暂缓提醒，**不**匹配 `/prepare a complete handoff brief/`<br>② `schedule` 回执与现状一致，匹配 `/status could not be confirmed: unknown \(failure reply\).*brief was not kept/`<br>③ 再来一次高上下文 `message_end`，响应仍为失败：提醒数仍为 1<br>④ 响应改为 `data({})`（idle）后再来一次高上下文 `message_end`：提醒数变为 2，第 2 条匹配 `/prepare a complete handoff brief/`<br>⑤ 再来一次 `message_end`：仍为 2 |
| R5 | 两次都是 `complete`，不发完成通知 | 与现状一致：1 条普通提醒，`schedule` 返回 `ok:true` |

**V3 故障注入（新增 guard 的强制要求）**
- 也放进 V2 的文件里。
- 对 4 种 unknown 来源各跑一次首条提醒：
  - timeout：`setResponse(null)`，没有回包；
  - failure reply；
  - invalid response：`withState("bogus")`；
  - transport error：`setResponse("throw")`。若该假总线下 emit 抛错未被归为 transport error，改用 handler 内同步 throw 的等价注入。
- 每种情形都断言：恰好 1 条 `planner-only-context`；匹配 `/do NOT call the handoff tool yet/`；不匹配 `/prepare a complete handoff brief/`；不匹配 `/still running/`。
- 长度断言：从 `sendContextWarning` 的实际产物中截取 advice 段（去掉固定前缀后的部分），断言 unknown advice 长度 ≤ busy advice 长度。比较的是 busy 与 unknown 两条提醒消息 `content` 的长度差，前缀相同，所以等价。

**V4 守卫有效性（变异检查，不提交）**
- 实施者临时把 `onMessageEnd` 的 unknown 分支改回 `sendContextWarning(…, "idle")` 且不置 `contextWarnedBusy`。
- 运行 V2 命令，预期退出码 ≠ 0，并且至少 R3①、R4① 和 V3 的 4 个用例失败。
- 还原后再跑 V2，退出码 0。报告里贴出失败用例名。

**V5 原夹具对照（仓库外，可选但推荐）**
- 把修复后的 `index.ts` 放进 `/project/tmp/native-delivery-20261212/ticket07/` 下的新副本目录（基于 `7203e80/`），然后运行：
  `TMPDIR=/project/tmp/native-delivery-20261212/ticket07/tmp PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS=200000 node --test busy-refusal-audit.test.mjs`
- 预期：3 通过、2 失败。失败的恰好是 “same active run with 150 ms replies…” 和 “same failure reply…”，失败点在 `warn()` 的普通提醒正则。
- 这证明行为变化只落在这两个 unknown 情形上。

**V6 改动面**
- 改动提交相对其基线做 `git diff --stat <base> HEAD`：只出现 `index.ts`、`native-handoff.test.mjs`，以及文档同步时的 CHANGELOG 或 CONTEXT.md。
- `git diff <base> HEAD -- handoff.ts` 输出为空。

**审查判据**
- 判不过：仅限本次改动引入的、可查证的问题，且违反以下任一项：
  - 第 2 节的已锁定决定；
  - 第 4 节的 V1–V6 断言；
  - 第 3 节的不变量：普通提醒只在明确 idle 之后发；每次越阈值最多一条普通提醒；`handoff.ts` 零改动；现有断言未被削弱。
- 其余（风格、措辞偏好、第 1 节 Non-Goals 内的已有行为）记为备注，不阻断。

## 5. 按依赖排序的实施步骤

> **未获实施授权，仅设计。** 以下步骤供负责人授权后由 Root 委派。

- [ ] 步骤 0：确认前置条件。
  - 核实实施基线：`7203e80` 还是负责人指定的其他提交。
  - 核实工作区那 16 项未提交改动是否涉及 `index.ts` 或 `native-handoff.test.mjs`。
  - 核对 CONTEXT.md 中 Native 提示长度契约是否覆盖上下文提醒。
  - 验证：只读核对，输出结论。
  - 建议角色：`scout`。
- [ ] 步骤 1：在 `native-handoff.test.mjs` 写入 R1–R5 和 V3 用例。先在未修复代码上运行 V2，预期 R3、R4 和 V3 失败，R1、R2、R5 通过，以此证明这些用例能抓住缺陷。
  - 验证：V2（预期失败的清单与上述一致）。
  - 建议角色：`worker`。
- [ ] 步骤 2：修改 `index.ts`：
  - `sendContextWarning` 增加 `"unknown"` 分支和文案；
  - `onMessageEnd` 首条分支改为三路；
  - 给 `contextWarnedBusy` 加注释。
  - 不碰 `handoff.ts`。
  - 验证：V2 退出码 0，V3 通过。
  - 建议角色：`worker`。
- [ ] 步骤 3：做 V4 变异检查并还原；可选做 V5 原夹具对照。
  - 验证：V4、V5。
  - 建议角色：`worker`。
- [ ] 步骤 4：跑发布门禁。
  - 验证：V1（必要时改跑 isolated 并注明）、V6。
  - 建议角色：`worker`。
- [ ] 步骤 5：独立审查 diff，按第 4 节审查判据给出判定。
  - 验证：V1–V6 的产物，加第 3 节不变量。
  - 建议角色：`reviewer`。

## 6. 风险与重新规划条件

出现以下任一可观察信号即停工，交回 Root：
1. 步骤 0 发现工作区未提交改动已经修改了 `index.ts` 的 `onMessageEnd`、`sendContextWarning`、`checkNativeBusyContextCleared` 或 `PlannerSession` 的提醒字段，或修改了 `native-handoff.test.mjs`，导致无法在不动这些改动的前提下落地。
2. CONTEXT.md 的长度契约覆盖上下文提醒消息，而且 unknown advice 在保持第 3 节三条正则约束的同时放不进预算。
3. 实际代码里 `nativeActivity` 的返回类型、`checkNativeBusyContextCleared` 的触发点（`message_end` 的 else 分支和 `subagent:async-complete` 监听）或 `contextWarnedBusy` 的清零路径，与第 3 节描述不符。
4. 为了让 V1 通过，需要删除或放宽任何现有断言。例如 h2 段的 `sentMessages.length` 断言因复查而出现额外消息。
5. 按第 4 节验证连续失败两次，并且原因不在本次改动的范围内。
6. 修复需要改 `handoff.ts`、引入简报持久化或可恢复重试、新增 RPC 方法或事件，或改 `NATIVE_PROMPT` 和工具 description。这些都是计划外的持久化、新协议或新的冻结范围。
7. V4 变异后 V2 仍然全部通过，说明新用例抓不住缺陷，需要重新设计用例。

**已知风险（不阻断，记为备注）**
- status 持续不可用时，每个高上下文 assistant `message_end` 多等最多 100 ms，并且 Root 永远收不到建议 handoff 的提醒，只能靠文案里的 “tell the user” 和用户手动 `/tech-lead handoff`。这与现有 busy 路径的代价同类，不在本次范围内加上限。
- 时序竞态（R2）仍会产生“普通提醒 → 忙拒 → 简报丢失”，由调度端忙保护兜底。是否保留被拒简报另立评审。
- 修复只落在源码仓库的提交线上，不会自动进入现装的 `fa0de7e`（pi-tech-lead）。线上效果要等负责人决定是否移植或升级安装。