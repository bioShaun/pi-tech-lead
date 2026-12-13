# 01：逐条归因 worker 追加决策

Status: ready-for-agent
Type: research
Blocked by: none

按[执行说明](../spec.md)写 `results/01.md`。

1. 从 Root 的 `subagent_supervisor_request` 筛选 worker `need_decision`，按 requestId 去重并关联 reply，按主机、runId、childIndex 分组，排除进度更新。复算 83 条、60 组，其中 14 组多次回问。
2. 逐条对照首次派单、前次答复及新证据。23 次追加各列一行：短码/轮次、前答是否已覆盖、新事实、分类、判据。分类为已有明确答案、派单遗漏已有决定、范围或事实变化、必须由用户裁决、证据不足。
3. 仅前两类计可避免，说明派单时已有何种证据。列出至少两个独立会话出现的同类问题及反例；同一交接链只算一次。未达门槛则建议不改。核对已配对和未配对回复数。

## Comments

- 2026-12-12：双机复算 83 条、60 组、14 组多次回问、23 次追加。确认 1 次可避免，尚无第二个独立同类样本。建议暂不改派单，继续观察。[取证报告](../results/01.md)
