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

## 2026-11-30 ~ 2026-12-07 双机（本机 + 4090）阶段三取证与观察汇总

- **观察窗口与版本**：北京时间 `2026-11-30 00:00` – `2026-12-07 12:45`（不含客户路径或业务代码，全程只读扫描本机与 4090 `~/.pi/agent/sessions`）。两机部署一致：`pi-planner-only` `ddacf76`、Pi `1.8.0`、`pi-subagents 0.90.0`，默认 `native` + `auto` handoff。
- **总体分母与占比**：双机共 **64** 个活跃 Root 会话（本机 15 + 4090 49），**64/64 = 100% Native**（0 Lite / 0 Off）；Root 共 3,724 轮 / 387.78M token / 估算 $371.08；子代理共 401 次运行 / 546.88M token / 估算 $310.86；双机合计 934.66M token / **$681.95**，**Root 占比 41.5% token / 54.4% $**（本机 38.9% tok / 58.2% $；4090 42.9% tok / 51.5% $）。
- **六项阶段三核心指标**：
  1. `architect` 触发率与消耗：**17/64 会话**（本机 6/15、4090 11/49）调用 `architect` 共 **31 次**（8+23），总计 **$129.36**（占双机总费用 19.0%，均价 **$4.17/次**，单次最高 105 轮，含 1 次 30 分钟超时中止）；同期 `scout` 仅 **25 次**（13+12）总计 **$0.52**（均价 $0.021/次）。
  2. 跨 `handoff` 方案续用与交接结果：**28/28** 次 `handoff` 简报均带方案/spec 引用（本机 8/8、4090 20/20）；**21/28** 成功调度，**7/28** 发生 `refused_busy` 丢简报（本机 1/8、4090 6/20，7/7 均在收到 200k `planner-only-context` 预警后 1–2 步内立即触发）；`refused_unknown` 与旧上下文失效报错均为 **0 次**。
  3. `reviewer` 复核轮数与判据：共 **69 次**（36+33，合计 $36.00）；方案审查 `BLOCK` **11**（本机 4 + 4090 7）vs `PASS` **10**（6 + 4）；实现审查 `BLOCK` **12**（10 + 2）vs `PASS` **23**（12 + 11）；`git_review` 仅使用 13/69 次；4090 会话 `8329d4bf` 出现同一方案连续 3 轮复审未触发 2 轮止损。
  4. `worker` 摩擦交回：275 次 `worker`（110+165，合计 $142.77）中 **125 次**（49+76，**45.5%**）调用 `contact_supervisor` 交回 Root，抽检为接口/契约不符、验收口径冲突或停工预检失败；`INCOMPLETE` 部分交回为 **0/275**。
  5. Root 轮数与局部例外：含子代理会话 53/64（14+39），无子代理会话 11/64（1+10，其中 1–3 次 Root 编辑 1 个、≥4 次 Root 编辑 **0 个**）。
  6. 周边上下文特征：Claude Sonnet 5.5 `<5m` 满额 `cacheWrite` 重建 **121 次 / $41.77**（见 `docs/diagnosis-claude-cache-rebuild-2026-12-07.md`）；GPT 掉缓存降为 3 次；`pi-todo` 并行冲突 **0/39**。
- **12 月 1–15 日观察项中期核查（2026-12-02 ~ 12-07，post-`ddacf76`）**：
  - **独立审查漏审抽检（未触发定向诊断门槛）**：按关键词匹配并发/锁/迁移/持久化且无顶层 `reviewer` 的会话共 8 例（本机 `5becc0e5` 1 例 + 4090 `eba53d2b`、`cecf20f9`、`8b321ba4`、`5f1eb1c7`、`54e8cdac`、`dc8beb58`、`43dabe7b` 7 例）。逐例核实：`cecf20f9` 与 `8b321ba4` 实有 4 个与 16 个 `reviewer` 产物（通过并行工作流或非直接调用触发）；`5becc0e5`、`eba53d2b`、`5f1eb1c7`、`54e8cdac` 均为「不新增持久化/schema/sidecar」的否定约束或 `uv.lock`；`dc8beb58` 与 `43dabe7b` 为模型跨芯片「迁移」评估指标。**确认真实高风险并发/锁/持久化漏审数为 0 / 8**。
  - **异步委派期间重复往返**：`subagent(action=status)` 连续轮询双机合计仅 **1 次**（本机 0 + 4090 1）；但本机 3 个长会话（`040e87c3`、`5d225943`、`e5008fb3`）存在 10–17 次重复 `git diff/status` 命令，4090 Root 单周执行 1,555 次 `bash`，后续仍可观察 Root 巡检习惯。
