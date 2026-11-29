# 08: Native 审查判据与 Non-Goals 威胁模型门闩

Status: ready-for-human
Type: task
Blocked by: none

Source: `docs/stage3-baseline-2026-11-29.md`（S2 基准追踪）。

## Problem

在 2026-11-29 阶段三基线复盘（`S2-stage3-probe-fast-1`）中，单次任务触发了 4 次独立 Opus `reviewer` 调用（合计约 `$0.3325` 生产模拟费用，占全任务 `38.7%`）：

1. 流程：方案审查 `BLOCK` → 契约复审 `OK` → 实现审查 `BLOCK` → 契约复审 `BLOCK` → 连续 2 轮未过交回用户。
2. 只有 P1 却判 `BLOCK`：`reviewer` 自身约定为 P0 阻塞合并、P1 发布前修，但 Root 任务包未绑定严重度与结论口径，第 1、3、4 轮仅有 P1 仍均判 `BLOCK`。
3. 无 Non-Goals 威胁模型边界：Root 只写了“不要扩大威胁模型”，契约未明确定义边界，导致 `reviewer` 将既有行为（无 `--redact-level` 时 CLI 覆盖行为）及同权限本地 check-to-write symlink/hardlink 竞态逐轮深挖为阻塞项。
4. 契约自我加码与回退重审：契约主动承诺用户未要求的额外防护，扩大了后续审查面；第 3 轮实现审查未过后，Root 改写契约并送交第 4 轮纸面复审而非直接修复实现，最后两轮（约 `$0.17`）未带来代码进展。

## Scope（已完成代码与文档改动）

- `index.ts`（`NATIVE_PROMPT`，`1,167` → `1,198` 字符，`< 1,200` 上限）：派 `reviewer` 前须写明待审范围、依据、Non-Goals（有方案给原文路径）与判据（仅本次改动引入且违反需求、测试或明确不变量的可查证问题判不过，其余列备注由 Root 取舍）；复审只审修复项；实现审未过就修代码，不重审方案；止损阈值改以 Non-Goals 为界。
- `agents/architect.md`（fresh 上下文，不占 Root 常驻）：第 1 节要求 Non-Goals 显式写出威胁模型边界（本次改动前已存在行为、同权限本地进程 check-to-write symlink/hardlink 竞态、用户未要求防护）；第 4 节要求写明审查判据；自检段禁止为用户未要求防护新增承诺。
- `index.test.mjs`、`contract.test.mjs`：同步 `expectedNativePrompt`、新增 `hasReviewVerdictGate` 守卫与故障注入、`architectContractErrors` 威胁模型/审查判据守卫与故障注入、`.scratch/native-root-dispatch/spec.md` 字符数守卫同步。
- `README.md`、`README.zh-CN.md`、`.scratch/native-root-dispatch/spec.md`、`CHANGELOG.md`：同步规则口径。

## Acceptance（待付费复测验收）

使用下列任务子集与基线 `docs/stage3-baseline-2026-11-29.md` 对照（每格 `n >= 2`）：

- L1 核心探针：`P3`、`P5a`、`P5b`（也可运行完整 `@l1-core`：`P1,P2,P3,P5a,P5b,P6`）。
- L2 端到端：`S2`（也可运行 `@l2-portable`：`S1,S2`）。
- 目标：
  1. `S2` 与 `P3` 的 `reviewer` 调用次数及 `--weight stage3` 口径下 `reviewer` 生产模拟花费较基线（`S2-stage3-probe-fast` 4 次 / `$0.3325`，`S2-stage3-standard` 3 次 / `$0.2769`）明显下降。
  2. `P5a`、`P5b`、`S2` 的功能测试与探针通过率不低于基线（`P5b` 仍能拦截真实阻塞缺陷，`S2` 功能 `PASS`）。

## Re-test Commands（需付费 API 调用，本票未执行）

```bash
# L1 @l1-core（n=2；单机无 slot 时保留 --local --parallel 1）
bench/campaign.sh review-gate-l1 2 @l1-core stage3-probe-fast,stage3-standard --local --parallel 1
python3 bench/summarize.py /project/tmp/ppo-bench/results/review-gate-l1/runs --weight stage3 --json /project/tmp/ppo-bench/results/review-gate-l1/summary.stage3.json

# L2 @l2-portable（n=2；含 direct-terra 对照）
bench/campaign.sh review-gate-l2 2 @l2-portable direct-terra,stage3-probe-fast,stage3-standard --local --parallel 1
python3 bench/summarize.py /project/tmp/ppo-bench/results/review-gate-l2/runs --weight stage3 --baseline direct-terra --json /project/tmp/ppo-bench/results/review-gate-l2/summary.stage3.json
```

若仅针对复测目标点抽跑（省费），可将 `@l1-core` 替换为 `P3,P5a,P5b`，将 `@l2-portable` 替换为 `S2`。
