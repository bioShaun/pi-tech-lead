# 03：核验 architect 方案和 handoff 交接质量

Status: ready-for-agent
Type: research
Blocked by: none

按[执行说明](../spec.md)写 `results/03.md`，分别交付两张表。

- 方案：从 10 份 architect 记录中核对 8 份有 25–27 条工具结果的方案。逐份关联后续 worker、复审及返工；区分关键遗漏、需求变更与证据不足。工具结果条数不等于预算强制截断，单列实际截断证据。
- 交接：从复盘列出的短码和接收端 transfer 双向查找。按链标识、来源和时间核对忙提醒、空闲提醒、工具回执、接收首条简报、后续动作和方案续用。区分拒绝、中止、仅调度、已恢复、无法配对。按版本分层，单列普通提醒后忙拒的时间线。

交付时列明真实忙提醒距 10 次还差多少；缺样本先交中期表。确认丢简报立即报告触发条件。给出维持预算或定向诊断建议。

## Comments

- 2026-12-12：双机中期取证核对 8 份软预算方案，未见硬拦截。主窗 6 次调度中 5 次核实恢复，真实忙提醒 2/10，尚差 8 次。确认两次普通提醒后子任务仍运行时调用 handoff 丢简报，含 1 个窗前启动的来源。建议维持 25/35 预算并定向诊断提醒与调度的活动状态读取。[中期报告](../results/03.md)
- 2026-12-12：忙拒已独立立项为缺陷 [busy-refusal-unknown-state-20261212/01](../../busy-refusal-unknown-state-20261212/issues/01-unknown-state-reminder.md)（ready-for-human，未实施）。诊断见 [07](../results/07-busy-refusal-diagnosis.md)；补采见 [08](../results/08-supplement.md)，真实忙提醒仍 2/10。12/16 补采见 [票 07](07-final-supplement-1216.md)。
