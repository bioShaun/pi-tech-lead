# 04: 阶段三真实会话六项指标离线取证

Status: needs-info
Type: task
Blocked by: none

Source: `../spec.md` W2b。

## Blocking input

等待 W1 落地后的真实阶段三 Native 会话积累到可统计窗口；这不是代码实现阻塞，但不能用零样本或旧阶段会话冒充取证。

## Scope

- 待 01 落地并积累阶段三真实 Native 会话后，在本机私有证据目录或 `/project/tmp` 下扩展只读扫描脚本；禁止写入 `/tmp`。
- 统计 architect 触发率、方案跨 handoff 续用率、高风险方案 reviewer 复核轮数、worker 三类摩擦交回频次、Root 轮数、Root 与子代理 token / 成本占比。
- 脱敏汇总回填 `docs/pi-planner-only-subtraction-plan.md` §0.1 第 46 至 49 行证据指针及 `CHANGELOG.md`。

## Acceptance

- 全程只读扫描本地 jsonl，零模型 API 调用。
- 入仓文本不含客户路径或业务代码片段，时间窗、分母与排除规则可复算。

## Comments

- 2026-11-28：01 已完成，流程性前置解除；但仍需等待落地后的真实阶段三 Native 会话积累到可统计窗口。当前未启动扫描，未调用模型。
- 2026-11-29：本机 ~/.pi 已完成阶段三实装（pi-planner-only 更新至最新 main，architect 配置为 tcuni-claude/claude-opus-5-5:high，默认新会话模式切为 native），阶段三真实会话观测窗口自 2026-11-29 起算。后续编写扫描脚本时须一并修正 #54 记录的两处旧口径问题：M8 race 改用词边界 `\brace\b` 避免匹配 trace，并同时扫描 Native 下的 subagent 调用而非仅扫 Lite delegate。
