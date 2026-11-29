# 05: Native cost RPC 可选 byAgent 分角色用量

Status: done
Type: task
Blocked by: none

Source: `../spec.md` W3b。

## External precondition

已核实 `pi-subagents` 公开 `cost` v1 RPC（0.89.2 / 0.90.0，见其 `docs/extension-api.md`）在回复中已稳定返回 `data.children[]`（每项含 `agent`、`usage`）及 `unresolvedAsyncChildren`，无需等待上游另加 `byAgent` 字段即可在本仓消费。

## Scope after upstream support

- `refreshNativeCost` 改为通过 `native-role-bar.ts` 的 `parseNativeCostReply` 解析 `childTotal`、`children[]` 与 `unresolvedAsyncChildren`，单条畸形 child 不影响 `childTotal` 与其余有效条目。
- 底部 `setStatus` 状态栏维持单行紧凑不变，不加入分角色文本。
- 仅在 Native 模式下：当存在已解析子代理用量时，通过 `belowEditor` `setWidget` 展示单行自适应彩色双比例条（同时展示 `tok` 与 `$` 占比，TUI 原地刷新、RPC 传 `string[]`，无消耗或切出 Native 自动隐藏）；同步在 `/planner-only status` 通知中追加各角色调用数、token 与成本下界明细（Lite 模式保持完全不变）。

## Acceptance

- 已补齐 `native-role-bar.test.mjs`、`index.test.mjs` 与 `contract.test.mjs`（含畸形 child 隔离、零花费模型、多宽度自适应、TUI 原地更新、`lite`/`off`/关闭清空与真实 `pi-subagents` cost RPC 契约回归）。
- `README.md`、`README.zh-CN.md`、`CONTEXT.md`、`CHANGELOG.md` 与 §0 台账同步完成，`test:release:isolated` 全绿。

## Comments

- 2026-11-29：核实 `pi-subagents` `cost` v1 RPC 已有 `data.children[]`，无需等待上游改造。已直接按用户确认的「仅 Native、编辑器下方单行双比例条同时展示 token 与 cost 占比」方案完成实现并验证通过。
