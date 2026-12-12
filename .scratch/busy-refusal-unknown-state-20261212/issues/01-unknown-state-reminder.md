# 01：状态未知时首条上下文提醒仍建议 handoff，随后忙拒并丢弃简报

Status: ready-for-human
Type: bug
Blocked by: 负责人另行授权实施（lite 冻结，见下“冻结与授权”）

来源：[07 诊断](../../native-delivery-20261212/results/07-busy-refusal-diagnosis.md)。修复设计见 [spec.md](../spec.md)（architect 方案，6 节，含可证伪验收条件）。批准记录：负责人 2026-12-12 认可“区分确认空闲与状态未知”的修复方向，仅完成缺陷记录、修复设计与回归验收条件，暂不实施。

## 缺陷记录

- **现象：** Native 模式 handoff 已启用、上下文刚越过阈值时，首条提醒探测（`nativeActivity(100)`）仅在返回 `busy` 时发忙提醒；`idle` 与所有 `unknown (…)`（超时、失败回包、无效回包、传输异常）都发“可以准备简报并调用 handoff”的普通提醒。随后 handoff 工具在调度端独立探测（最长 3000 ms），只接受 `idle`，`busy`/`unknown` 都拒绝并**清掉 pending，简报不保留**。
- **复现证据：** 源码 `7203e80` 与安装版 `fa0de7e` 的离线夹具各 5/5 通过（`/project/tmp/native-delivery-20261212/ticket07/busy-refusal-audit.test.mjs`）。其中“同一 running run、两次回包均 150 ms”与“两次匹配 ID 的失败回包”复现“普通提醒 → 忙拒 → 简报未保留”。“首次 idle、下次 queued”同样复现，但属独立的时序情形（见设计 Non-Goals）。
- **线上症状：** 4090 `01a24f8e` R79→R80（普通提醒后 31.7 s 忙拒）、`01a240b6` R92→R93（普通提醒后 48.6 s 忙拒，回执明确“简报未保留”，Root 在子任务结束后重写简报并成功恢复）。两次调用时均有一个异步 worker 在运行。
- **影响范围：** Native + handoff 启用 + 越过上下文阈值。状态查询超时/失败/无效，或提醒与调用之间活动状态变化。交接未执行，原会话与子任务不受影响，简报需重写；额外消耗发生在高上下文时。
- **严重程度：中。** 判据：无数据损坏、无子任务被打断，等待后可用完整简报重试（有 1 例确认恢复）；但提醒误导导致简报被丢弃、需重复生成，且发生在高上下文末段。
- **未证实部分：** 两次历史实录当时进程实际加载的版本、提醒时的 RPC 回包与耗时、普通提醒走的是 `idle` 还是 `unknown` 分支、`01a240b6` 提醒时 run 在 status 来源中的可见性，均无记录，**不能归因于 `fa0de7e`**，现装版本线上发生率未知。
- **发生计数：** 主窗 2 例（早期组 1、窗前会话 1）。12/12 17:25 之前补采无新增（[08](../../native-delivery-20261212/results/08-supplement.md)）。12/16 补采会追加（[票 07](../../native-delivery-20261212/issues/07-final-supplement-1216.md)）。

## 修复方向（已认可）与设计要点

详见 [spec.md](../spec.md)。摘要：

- 仅改 `index.ts` 首条提醒分支与 `sendContextWarning`：unknown 时发“暂缓”提醒（明确不要现在调用 handoff，不含“prepare a complete handoff brief”，不说 still running），置 `contextWarnedBusy`，由现有复查触发点（后续高上下文 `message_end`、`subagent:async-complete`）在确认 `idle` 后发一次普通提醒。
- `handoff.ts` 零改动：调度端独立忙保护、3000 ms、回执文案、“简报不保留”语义均不变；不引入简报持久化或可恢复重试（另行评审）。
- 不承诺消除“首次 idle、调用时已 queued/running”的时序竞态，由调度端保护兜底。
- 文案长度 ≤ 现有 busy advice；实施前须核对 CONTEXT.md 的 Native 提示长度契约。

## 回归验收条件（摘自 spec.md §4，实施时以其为准）

1. V1：`TMPDIR=<仓库外> npm run test:release` 退出 0（缺包则改 `test:release:isolated` 并注明）；现有断言一条不删不弱，尤其 `index.test.mjs` h2 段 `sentMessages.length === 1`。
2. V2：`native-handoff.test.mjs` 新增 R1–R5：unknown（150 ms、失败回包）不再发普通提醒；`complete` 仍可调度；复查在确认 idle 后发恰好一条普通提醒；首次 idle 下次 queued 为特征测试。
3. V3 故障注入：timeout、failure reply、invalid response、transport error 四类 unknown 各恰好 1 条暂缓提醒，匹配 `/do NOT call the handoff tool yet/`，不匹配 `/prepare a complete handoff brief/` 与 `/still running/`；长度 ≤ busy 文案。
4. V4 变异检查：把 unknown 分支临时改回普通提醒，V2 必须失败（至少 R3①、R4① 与 V3 四例），还原后通过。
5. V5（可选）：在仓库外副本上对原夹具，预期 3 通过、2 失败（恰为 150 ms 与失败回包两例）。
6. V6：`git diff <base> HEAD -- handoff.ts` 为空；改动面仅 `index.ts`、`native-handoff.test.mjs` 与必要文档。
7. 审查判据：仅本次改动引入、违反已锁定决定/V1–V6/不变量的可查证问题判不过，其余为备注。

## 冻结与授权

设计会改变两个已冻结范围：**上下文提醒文案**（新增 unknown 一条，idle/busy/off 逐字不变）与**交接策略**（unknown 从“建议 handoff”改为“暂缓，确认 idle 后再建议”）。`NATIVE_PROMPT`、handoff 工具描述、调度端准入与回执文案、简报持久化均不改。**登记缺陷不等于解冻授权：** 实施前需负责人明确授权，并决定是否移植到现装 `fa0de7e`。

## 待负责人决定

1. 是否授权实施（及解冻范围限于上表两项）。**当前：暂不授权，等 12/16 补采结果后再定。**
2. “忙拒时是否保留被拒简报”：**待决策事项，暂不另立评审**（设计中列为 Non-Goals，不引入简报持久化或可恢复重试）。
3. 修复是否移植到现装 `fa0de7e`：**暂不移植。**

## Comments

- 2026-12-12：立项。依据 07 诊断与 architect 设计；未实施，未改任何代码。
- 2026-12-12 负责人决定：(1) 暂不授权实施，等 12/16 补采；票保持 `ready-for-human`，暂不修改提醒文案与交接策略。(2) 保留被拒简报只作本票待决策事项，不另立评审。(3) 暂不移植至 `fa0de7e`。lite 继续冻结，不提交工作区改动。12/16 补采需额外记录独立 Root 数、实际交付影响、重复工作、人工恢复成本、现装版本发生情况，见[票 07](../../native-delivery-20261212/issues/07-final-supplement-1216.md)；期间发现明确任务丢失或交付完整性风险则提前报告，单独决策。
