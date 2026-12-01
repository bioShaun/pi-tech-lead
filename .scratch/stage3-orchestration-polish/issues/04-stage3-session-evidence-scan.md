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

## 12 月 1–15 日日常 Native 会话观察

2026-12-15 随 #54 复盘。用本地日志核对日常交互会话，记录观察时段、样本数和脱敏的回合定位。[S2 逐轮诊断](63-s2-root-turn-diagnosis.md)和 [S3n 生产配对结果](../../../docs/stage3-s3n-paired-results-2026-12-01.md)提供批处理参照。

- **独立审查。** 按实际改动逐项识别涉及并发、锁协议或持久化状态一致性的交付。以这类交付总数为分母，对照最终 diff 和 reviewer 记录，列出经过独立实现审查、确认跳过、证据不足的项数。观察期内再确认一项真实交付漏审，就当时对该交付做定向诊断。
- **异步委派期间的重复往返。** 遇到状态查询或多次读取同一 diff，核对当时已有的信息、这一轮返回的内容和 Root 随后的动作，记录是否获得新证据或据此做出决定。若多个独立会话反复出现同一种没有推进交付的往返，就选该情形做一次小范围对照。

## Acceptance

- 全程只读扫描本地 jsonl，零模型 API 调用。
- 入仓文本不含客户路径或业务代码片段，时间窗、分母与排除规则可复算。

## Comments

- 票 63 已完成修复后两次固定 S2 standard 批处理样本的逐轮诊断。自然交互窗口和六项总体指标仍由本票跟踪，目前缺少可比自然交互对照。 [诊断报告](63-s2-root-turn-diagnosis.md) · [逐轮表](63-s2-root-turns.csv)
- 2026-11-28：01 已完成，流程性前置解除；但仍需等待落地后的真实阶段三 Native 会话积累到可统计窗口。当前未启动扫描，未调用模型。
- 2026-11-29：本机 ~/.pi 已完成阶段三实装（pi-planner-only 更新至最新 main，architect 配置为 tcuni-claude/claude-opus-5-5:high，默认新会话模式切为 native），阶段三真实会话观测窗口自 2026-11-29 起算。后续编写扫描脚本时须一并修正 #54 记录的两处旧口径问题：M8 race 改用词边界 `\brace\b` 避免匹配 trace，并同时扫描 Native 下的 subagent 调用而非仅扫 Lite delegate。
- 2026-11-29（受控隔离合成试跑备忘，非日常自然会话样本，不替代本票离线取证）：在隔离目录用 `tcuni/gpt-6.1-terra`、`tcuni/gpt-6-luna` 与 `opencode-go/deepseek-v4.1-flash` 跑完 `S1-local` / `S2-script` / `S3-contract` 共 6 轮 Native 试跑（临时目录已清理，无客户路径）。机制验证结果：(1) `architect` W1 六节验证先行模板（第 4 节 `## 验证方案` 早于第 5 节 `- [ ]` 勾选步骤）与 `contact_supervisor(need_decision)` 阻塞回问往返已在 `r5`（`Luna-Root` + `Terra-architect`）端到端跑通；(2) W3a 工具列表缓存稳定性在 6 轮真实会话均成立（`toolsRemoved=0`，第 2 轮起稳定命中 `cacheRead`）。留待自然会话窗口核对的两项观察：(a) 非交互 `pi -p` 模式下 `r5` 出现 30+ 轮 `subagent status` / `subagent_supervisor pending` 轮询（总计 57 Root 轮），后续离线扫描统计 Root 轮数时需区分交互会话与 `-p` 批处理会话；(b) `r6`（`Terra-Root` + `Terra-reviewer`）因 W1「偏批准」口径仅写在 `.scratch/native-root-dispatch/spec.md` 而未进 `NATIVE_PROMPT`（现 1,167 / 1,200 字符），方案复核被边缘假设连拦 2 轮并触发熔断停机；暂不改插件代码或提示词，待自然窗口验证是否复现且 `#54` W2a 释放字符预算后再议。
