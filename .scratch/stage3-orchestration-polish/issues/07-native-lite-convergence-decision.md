# 07: Native 可选禁写护栏与 Lite 维护冻结裁决

Status: done
Type: task
Blocked by: 03, 04

Source: `../spec.md` W5。

## Scope

- 先固化触发门槛与决策树，不改动现行默认模式或 `tool_call` 行为。
- 若自然会话中中等模型 Root 越界自写大改与目标漂移极少发生，直接结案，不新增开关也不运行付费配对实验。
- 仅当观测到真实越界返工事故时，另立票按对照协议做 2 至 3 个代表性任务配对实验。
- 连续两个扫描窗口 Native 占比 ≥95% 且无因缺少 Lite 独占锁或 `git_audit` 引发的高代价事故，并且 04 证明 Native 覆盖日常场景时，向用户提交 Lite 维护冻结提案。

## Acceptance

- 评估期不切换默认模式、不新增工具层开关。
- 后续任何配对实验或默认模式切换均单独立票并获用户批准。

## Comments

- 2026-11-29（受控隔离合成试跑备忘）：6 轮隔离 Native 试跑显示，职责边界遵守度高度取决于模型档位而非工具锁缺失。GPT 系中等及以上 Root（`tcuni/gpt-6-luna` 的 `r3`/`r5`、`tcuni/gpt-6.1-terra` 的 `r6`）越界直接改文件次数均为 0，完整遵守 `8622b9a`「新写脚本不算局部」与 `architect` 首份方案契约；而轻量 `opencode-go/deepseek-v4.1-flash` 作 Root 时在 `r2`（自写新脚本跳过 `worker`）和 `r4`（自写 `PLAN.md` 跳过 `architect`）均发生越界自写。结论：在日常主力 Root 保持 `tcuni/gpt-6.2-sol` 的前提下，无需新增 Native `tool_call` 禁写开关或改动插件；仅当未来主力切换至轻量 Flash 档模型，或 `04` 自然会话窗口观测到真实越界返工事故时再按本票决策树另立对照实验。

## Lite 维护冻结提案（2026-12-07）

- **满足全部冻结判据**：
  1. **连续两个窗口 Native 占比 ≥95%**：`2026-11-16`–`11-27` 增量窗口 `127/130 = 97.7%` Native（见 `docs/pi-planner-only-subtraction-plan.md` 第 24 行）；`2026-11-30`–`12-07` 双机（本机 + 4090）窗口 **`64/64 = 100%` Native**（0 Lite / 0 Off）。
  2. **无因缺少 Lite 独占锁或 `git_audit` 引发的高代价事故**：两个窗口均未记录相关并发写冲突或 Git 审计事故。
  3. **中等/主力模型 Root 越界控制稳定**：无子代理会话中 `0/11` 例出现 `≥4` 次 Root 编辑越界大改，日常场景已由 Native（`architect` + `worker` + `reviewer` + `scout`）完全覆盖。
- **提案内容（待用户确认具体切换节奏）**：
  - 将 **Lite 模式冻结为仅修严重缺陷（bugfix-only）**，不再向 Lite 提示词、工具面或调度逻辑投入新特性，亦不新增 Native `tool_call` 禁写开关。
  - **保持现行默认模式与工具面不变**：暂不将仓库 `initialMode()` 硬编码默认值由 `lite` 切为 `native`（本机与 4090 已通过 `~/.pi/agent/planner-only.mode = native` 运行）；是否更改包级默认模式待用户另行拍板。

## 最终裁定与落地（2026-12-07）

- 用户于 `2026-12-07` 拍板：正式将 **Lite 模式冻结为仅修严重缺陷（bugfix-only）**，并将包级新会话默认模式 `initialMode()` 从 `lite` 切至 **`native`**；仍保留 `/planner-only lite`、`PI_PLANNER_ONLY_MODE=lite` 与旧版 `PI_PLANNER_ONLY=1` 显式入口，不新增 Native `tool_call` 禁写开关。
- 同步修改 `index.ts`、`index.test.mjs`、`README.md`、`README.zh-CN.md`、`CONTEXT.md`、`CHANGELOG.md` 与 `docs/pi-planner-only-subtraction-plan.md` §0.1。
