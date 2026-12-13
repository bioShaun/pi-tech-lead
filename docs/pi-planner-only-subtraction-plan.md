# pi-tech-lead 删减计划（原 pi-planner-only，lite 重写）

**日期：** 2026-09-24　**基线：** main `1b5e9ef`　**状态：** 提案

## 0. 为什么删

原始目标：执行交给便宜模型，贵模型只规划和审核，**省钱**。

实测结果与这个目标相反：

- P3 对照（小任务，27/27 完成）：直接做 54.5k token；走委派 815k–847k token，**多约 15 倍**。
- 0.3 基线：Root 占总成本 60–78%。每个 Task 要 11–18 轮 Root，每轮重读 30–50k 缓存 token。

成本主要来自 **Root 轮数 × Root 上下文**，不在执行 token。现有协议的每一步都在增加 Root 轮数：委派 → 证据 → 纠正 → verdict → commit，外加报告纠正、revalidate、recovery。注入 Root 上下文的证据块和决策块，每一轮都会被重读。

这些机制大多用来兑现"对子代理零信任、全程审计"，而宿主并不执行其中关键的几项：usageBudget 不生效、停止无法确认、工具集可能被其他插件改写。插件只能靠推断和记账去补，这是反复出现 P0 的结构性原因。

**判断标准（以后每个机制都要回答）：它让一个真实大任务少了几轮 Root，或者防住了哪个真实发生过、代价很大的事故？** 答不出来的机制就不要。

### 0.1 机制台账

新机制合入 main 时在下表加一行。答不出 §0 的，回答类型写「无」，建议处置标为「暂定-待证」。表格是 §0 回答的唯一位置。日常 review 发现缺行时补行，或在跟踪 issue 留言，不再每波另开新 issue。最终处置只由用户填写；新行先写「待用户」。2026-11-16 用户按 #54 的建议填写了现有各行。

2026-11-27 增量取证（#54 到期复核）：对 4 行到期暂定机制重跑 `scan2.py`（原样复制、仅改输出名，保证与 2026-11-16 同脚本可比）并补 phase 拆分，覆盖 `~/.pi/agent/sessions` 3,217 个 jsonl / 978 个根会话，新窗口（`2026-11-16T03:23:52Z` 之后）130 个根会话、其中 native 127 个。数字与逐行结论写在各行「证据指针」；原始证据与脚本含客户路径，留在本机 `/home/tcuni-claw/pi/s0-evidence-20261127/`（`summary.md`、`findings-baseline.txt`、`findings-incr.txt`），不公开。

2026-12-01（#63–#65）：建议保留现行 Native 验收与独立审查规则。[S2 逐轮诊断](../.scratch/stage3-orchestration-polish/issues/63-s2-root-turn-diagnosis.md)定位了等待期间的查询和施工期间的重复检查。[S3n 生产配对结果](stage3-s3n-paired-results-2026-12-01.md)中，两次完整 Native 均未出现这两种触发条件，首轮还出现了一次应独立审查的改动由 Root 直接完成的流程偏离。两项精简候选的收益均待证。

2026-12-07（`#03` / `#04` / `#07` 双机取证与台账清理）：对本机（15 会话）+ 4090（49 会话）在 `2026-11-30`–`2026-12-07 12:45` CST 的 64 个活跃 Root 会话（100% Native）及 401 次子代理运行完成只读离线扫描，按用户指令对 4 行 `2026-12-15` 到期暂定项定案（撤回 `84e3519`、部分撤回 `f363b30`、保留 `8db3e6c` 与 `e44bdef`），并补录阶段三指标指针及两项新机制（忙态感知上下文提醒、`architect` 探索工具预算）。详见 [04 取证汇总](../.scratch/stage3-orchestration-polish/issues/04-stage3-session-evidence-scan.md)。

| 机制 | 提交/PR | 来源 issue | §0 回答类型 | 证据指针 | 建议处置 | 最终处置 |
|---|---|---|---|---|---|---|
| per-call `timeoutSeconds` | 0ea2671 / #32；d1ee6b3 / #33 | #35 | 无 | issue #35；`docs/adr/0008-default-execution-wall-clock-ten-minutes.md:4`；`CONTEXT.md:42-43`。ADR 0008:4 写「heavy-worker envelope not revived」并加注允许单次 `timeoutSeconds`；最长 24h 的单次时限是否等于复活 envelope，待用户裁定 | 暂定-待证 | 保留（用户 2026-11-16）；ADR 0008:4 已写明只覆盖单次 `timeoutMs`，token 与取消限制不变，不算复活 envelope |
| per-role 统计 | 0ea2671 / #32 | #35 | 无 | issue #35 | 保留-仅工程 | 保留（用户 2026-11-16） |
| 上下文警告改 steer，并扩大 handoff 建议 | 187f687 | #35 | 无 | issue #35；日志行为证据（未测轮次/成本）：警告后同会话交接 旧 18/29 → 新 135/140（#54） | 保留-仅工程 | 保留（用户 2026-11-16，依据 #54 日志取证） |
| `planner-validator` | fa03a63 / #36 | #40 | 无 | issue #40；`delegate.ts:60`；日志取证：未见劫持事故，落地后未运行；属 agent 打包，不占每轮提示词（#54） | 保留-仅工程 | 保留（用户 2026-11-16，依据 #54 日志取证） |
| Native handoff 与共享上下文警告 | 2886105 / #37 | #40 | 无 | issue #40；`.scratch/native-context-handoff/spec.md`（证据为隔离探针复现，不是真实事故） | 暂定-待证 | 保留（用户 2026-11-16）；证据弱于其它保留行，出现反例时重议 |
| Native usage 状态 | 7085aac / #38 | #40 | 无 | issue #40 | 保留-仅工程 | 保留（用户 2026-11-16） |
| reviewer `base` | 7085aac / #38 | #40 | 无 | issue #40；`delegate.ts:509`；与 `git_review` 互补（≤32 KiB 内联路径） | 保留-仅工程 | 保留（用户 2026-11-16） |
| `test:release:isolated` 与 host 1.4.0 / Node 引擎 pin | 7085aac / #38 | #40 | 无 | issue #40 | 保留-仅工程 | 保留（用户 2026-11-16） |
| Root prompt / 批处理重写 | 7085aac / #38 | #40 | 无 | issue #40；`docs/planner-optimization-plan-2026-10-26.md` | 保留-仅工程 | 保留（用户 2026-11-16：不安排 bench，由 1,500 字符上限把关） |
| handoff retention / origin | 53499d7 / #42 | #43 | 防事故（真实发生） | issue #43；`.scratch/handoff-retention-origin/spec.md`「问题」1–2（旧简报堵住新简报）；`docs/superpowers/specs/2026-10-30-native-handoff-chain-convergence-design.md:19`、`:23` | 保留-已证明 | 保留（用户 2026-11-16） |
| brief 字段扩展 | 84e3519 | #43 | 无 | issue #43；`index.ts:682`。2026-11-27 增量：33 次中 10 次含词且均非挡重走；2026-12-07 双机 11-30~12-07：28 次 handoff 仅 9 次含词（7 次仅「未验证」状态词、2 次「踩坑」，0 例挡重走） | 已撤回（从 `handoff.brief` 移除 `approaches ruled out` / `command -> result` / `unverified` / `known pitfalls`） | 已撤回（用户 2026-12-07） |
| Native local-task 例外 | 8db3e6c | #43 | 无 | issue #43。2026-11-27 增量：11 个 1–3 次编辑且零子代理；2026-12-07 双机 11-30~12-07：11 个无子代理会话中 1 个 1–3 次编辑、0 个 ≥4 次编辑越界大改 | 保留-仅工程（用法真实，零越界大改） | 保留（用户 2026-12-07） |
| auto handoff 链上限 | be287c3 | #46 | 防事故（真实发生） | issue #46；`docs/superpowers/specs/2026-10-30-native-handoff-chain-convergence-design.md:5`、`:36`（SSR 会话链：11 个 Root、9 次无用户输入的自动交接） | 保留-已证明 | 保留（用户 2026-11-16） |
| 必填 progress 与停止措辞 | c335408、f1c64d4 | #46 | 无 | issue #46；日志取证：落地后 99/99 次 handoff 带具体进度（#54） | 保留-仅工程 | 保留（用户 2026-11-16，依据 #54 日志取证） |
| Native 任务粒度 | f363b30 | #46 | 无 | issue #46。2026-11-27 增量：新窗口 0 次 INCOMPLETE；2026-12-07 双机 11-30~12-07：0 / 275 次 worker 触发 `INCOMPLETE` 部分交回 | 部分撤回（撤回零触发的「部分结果缩范围」子句，释放 75 字符；保留「一项一派」原则） | 部分撤回（用户 2026-12-07） |
| 先合并依赖性 review / 并发修复 | e44bdef | #46 | 无 | issue #46。2026-11-27 增量：0 次真实并发审查；2026-12-07 双机 12-02~12-07：8 个关键词命中且表面未审会话逐条核查为 0 确认漏审（均为否定约束/uv.lock/ML 迁移误报或工作流含审） | 保留-仅工程（全局 `AGENTS.md` 同口径，保留约束并发交付审查） | 保留（用户 2026-12-07） |
| reviewer `git_review` | 157e51fd | #49 | 防事故（真实发生） | issue #49；`.scratch/reviewer-git-tool/log.md:181`（A15：审查 116,538 字节的范围，超出 `base` 内联 32 KiB 上限） | 保留-已证明 | 保留（用户 2026-11-16） |
| explorer 共享锁 | f2fe050 | #28 | 无 | `docs/adr/0012-explorer-read-only-is-prompt-enforced.md`；`delegate.ts:54` | 保留-仅工程 | 保留（用户 2026-11-16） |
| Native 按角色分流（scout / oracle / worker） | 07f76f / #55 | 未注明（cloud backlog 2） | 无 | `index.ts` `NATIVE_PROMPT`；判断表 `.scratch/native-root-dispatch/spec.md` 第 1–3 节；2026-12-07 双机取证见 [04 取证汇总](../.scratch/stage3-orchestration-polish/issues/04-stage3-session-evidence-scan.md)（Root 占比 41.5% tok / 54.4% $，已补 `scout` 先于 `architect` 收集清单条款） | 暂定-待证 | 待用户 |
| Native 再规划条件与执行摩擦交回 Root | ef87a05 / #56 | 未注明（cloud backlog 2，基于 #55） | 无 | `index.ts` `NATIVE_PROMPT`；`.scratch/native-root-dispatch/spec.md` 第 2、4 节；2026-12-07 双机取证：`worker` `contact_supervisor` 交回 125 / 275（45.5%），抽检均为真冲突/真边界问题 | 暂定-待证 | 待用户 |
| Native oracle 访谈分工、可续用方案与规划期门闩（仅 spec 约定） | #60 | 未注明（cloud backlog 2，基于 #56） | 无 | `.scratch/native-root-dispatch/spec.md` 第 2、5–7 节；2026-12-07 双机取证：28/28 handoff 简报带方案/spec 引用，plan `reviewer` 21 次（`BLOCK` 11 / `PASS` 10）；`NATIVE_PROMPT` 现 1,176 字符 | 暂定-待证 | 待用户 |
| `architect` agent | — | — | 无 | 本包 `agents/architect.md`；2026-12-07 双机取证：31 次（17 会话）耗 $129.36（均价 $4.17，占总费 19.0%，多起 60–105 轮扫库及 1 起 30 分钟超时；同期 `scout` 25 次仅 $0.52），已加 `toolBudget`（25/35）与前置 `scout` 约束待下一窗口复核 | 暂定-待证 | 待用户 |
| Native 分角色 token/cost 占比条与状态明细 | — | `.scratch/stage3-orchestration-polish/issues/05` | 无 | 消费 `pi-subagents` 既有 `cost` v1 RPC 返回的 `children[]` 与 `unresolvedAsyncChildren`；仅在 Native 模式挂载 `belowEditor` 单行双比例条（同时展示各角色 `%tok` 与 `%$`）并在 `/tech-lead status` 输出分角色下界，`setStatus` 单行与 Lite 模式保持不变；不占用 `NATIVE_PROMPT` 字符 | 保留-仅工程 | 待用户 |
| `planner-only-context` Native 忙态感知与空闲补提醒 | 本次优化 #1 | — | 防事故（真实发生） | `index.ts`、`handoff.ts`、`native-handoff.test.mjs`；双机 11-30~12-07 共 7 / 7 次 `handoff` `refused_busy` 丢简报均在收到 200k 预警后 1–2 步内立即发生；改为忙态先止损、空闲补提醒，不放宽双重忙态锁 | 保留-已证明 | 待用户 |
| `architect` 探索工具预算（`toolBudget` 25/35）与增量修订约束 | 本次优化 #2 | — | 无（降费/防超时） | `agents/architect.md`、`index.ts` `NATIVE_PROMPT`、`contract.test.mjs`；双机 11-30~12-07 `architect` 均价 $4.17、单次高达 105 轮并出现 30 分钟超时，下窗口复核降费与超时清零效果 | 暂定-待证 | 待用户 |
| 默认新会话模式切至 Native 并冻结 Lite 维护 | 本次收口 | `#07` | 无（收敛/减维护面） | `.scratch/stage3-orchestration-polish/issues/07-native-lite-convergence-decision.md`、`04-stage3-session-evidence-scan.md`；连续两窗口 Native 占比达标（97.7% → 100%）、零 Lite 独占锁/审计缺口事故、无子代理会话 0 次 ≥4 编辑越界 | 保留-仅工程 | 保留（用户 2026-12-07 拍板，#07） |
| Native 子代理配置只读检查与 `/tech-lead setup` | 本次提交 | — | 防事故/工程收口 | `native-setup.ts`、`scripts/setup-native.mjs`、`index.ts`、`native-setup.test.mjs`；Pi `install`/`update` 传 `--ignore-scripts`，改由 Native UI `session_start` 只读检查一次并提示（不自改 `settings.json`，零 `NATIVE_PROMPT` 字符占用），由用户显式运行 `/tech-lead setup` 或独立脚本备份后幂等补齐 `reviewer-git.ts` / `git_review` 与可选 `architect.model` | 保留-仅工程 | 待用户 |

## 1. 现状规模

源码 23,241 行 TS + 998 行 Python，测试 21,568 行，ADR 10 份，spec/audit 文档 28 份，环境开关 26 个，Root 工具 7 个。`delegate.ts` 里的 `runDelegation` 单个函数就有 1,658 行，`orchestrate.ts` 的 `PlannerOrchestrator` 有 2,597 行。`task.ts` 被 9 个模块引用，`types.ts` 被 13 个模块引用。

耦合到这个程度，**逐块删比重写更贵**。建议在新分支上写 lite 版，只从旧代码里摘取少数经过验证的片段（见 §3）。

## 2. 模块处置表

### 2.1 整块删除（约 15,000 行）

| 模块 | 行数 | 在做什么 | 删除后由什么兜底 |
|---|---|---|---|
| `closeout-*` ×8 + `closeout-*.py` | 2,494 + 998 | 一次性收尾能力、journal、沙箱、快照、broker | 不需要：worker 直接返回文本 |
| `evidence.ts` | 2,094 | A_run/C_report/C_now 三点采样，Truth/scope/freshness 判定 | 委派结束时附一次 `git diff --stat <launchHEAD>` 加工作区状态，由 Root 自己看 |
| `workspace-snapshot.ts` | 280 | PASS 边界的内容哈希清单 | 同上 |
| `task.ts` | 2,236 | Task 生命周期状态机、TaskSpec 校验/修补、id 分配 | 不设 Task 概念；一次委派就是一次工具调用 |
| `ledger-store.ts` | 548 | Task 快照落盘、reload 回放 | 不跨 reload 保存状态（子代理本来就是进程内的，Root 退出它们也随之结束） |
| `review.ts` + `report.ts` | 1,098 | WorkerReport schema、ReviewResult、decideReview | worker 返回文本；需要独立审核时，就用 reviewer 角色再委派一次，返回文本 |
| `orchestrate.ts` | 3,038 | 把以上模块串起来的协调器 | 随上面各模块一起删 |
| `request-control.ts` + `request-events.ts` | 601 | 跨 reload 的 Request 额度与关闭、失败链 | 不需要 |
| `refusal-breaker.ts` | 186 | 模型反复发同样被拒参数时熔断 | 参数面缩到 2 个之后，拒绝本身就少了 |
| `floors.ts` + `execution-defaults.ts` | 362 | 会话预算、执行封套、Request 余量上限 | 宿主的 `timeoutMs` + `toolBudget`，加上按 update 事件里的 `tokens` 超限取消（几行代码） |
| `policy.ts`（Idle/live 两种模式） | 126 | 按 Task 状态推导 Root 可用的工具 | 一个开关：`strict` 模式下拦截 Root 的 edit/write/bash，否则不拦 |

同时删除以下 Root 工具：`planner_redelegate`、`planner_abort`、`planner_tasks`、`planner_verdict`。ADR 0002–0006、0009、0010 标记为 superseded。

### 2.2 重写成小模块

| 现有 | 行数 | lite 目标 | 保留什么 |
|---|---|---|---|
| `delegate.ts` | 3,120 | ~300 | 发出 request、等待 response、处理 cancel；读取 `response.usage/model/status` |
| `index.ts` | 2,362 | ~250 | 注册工具、一个 strict 开关、一段 <1,500 字符的指引注入、`message_end` 记录 Root usage |
| `usage.ts` | 1,718 | ~200 | Root 用量取自 `message_end`，子代理用量直接取自 `response.usage`；按 pricing.json 算钱，一行状态栏显示 |
| `types.ts` | 1,085 | ~100 | 只保留上述几类的类型 |
| `role-models.ts` + `delegation-model.ts` | 453 | ~80 | 一张配置表：role → agent、model、thinking、tools；响应里 `model` 与请求不一致时在结果中标一行 |
| `roles.ts` | 135 | ~60 | 角色工具档：worker、explorer（只读）、validator（能跑 shell，不能编辑） |
| `concurrency.ts` | 244 | ~40 | 内存里每个 cwd 最多一个 writer，全局 N 个并发 |
| `git-audit.ts` | 485 | ~150 | **保留加固过的只读 argv**（`--no-ext-diff`、`--no-textconv`），只留 diff/stat/log/show 几种。**需要补上**：现有代码没有 fsmonitor 防护（成熟度评审 P2 至今未修），lite 统一加 `-c core.fsmonitor=false` |

`subagent-delegation-contract.ts`（150 行）保持原样，连同"事件名与已安装包比对"的那条测试一起保留。

**lite 总量目标：约 1,500 行源码，约 1,500 行测试。**

## 3. lite 的形态

**Root 工具（3 个）**

1. `delegate({ role, task })`：同步等待子代理完成。返回内容：
   - `status`（直接透传宿主状态）
   - 子代理的文本摘要（截断到 ~2k 字符）
   - `git diff --stat` 与未跟踪文件列表（从启动时的 HEAD 算起，截断）
   - 一行用量（`model · tokens · $`），模型不符时加警告行
2. `git_audit({ op, args })`：只读 Git，沿用加固过的 argv。
3. `git_commit({ message })`：保留，strict 模式下 Root 没有 bash 时用得上。

**注入给 Root 的指引**（一次性。初稿目标 ≤300 token；3f58416 曾把上限放宽到 1,700 字符且未经收益验证（issue #25）；2026-10-01 压缩回非 strict 1,481 字符、strict 1,496 字符（约 375 token），测试上限 1,500 字符，有实测收益才放宽。下面三条是初稿，现行文本以 `index.ts` 的 `plannerPrompt` 为准）：

- 预计 ≤2 个文件、≤10 分钟的小事自己做；更大的任务委派给 worker。
- 验收要看 diff 和测试输出，不要只看 worker 的自述；需要跑测试时委派给 validator。
- 需要返工时，再调一次 `delegate`，把上一次的摘要和要改的点写进 task。

**子代理的 task 包**：任务文本 + cwd + 一句"结束时用 3–10 行写：改了什么、怎么验证的、还有什么没做"。不要求 JSON，不要求报 Git 事实。

## 4. 被删机制与接受的风险

| 风险 | 旧机制 | lite 的做法 |
|---|---|---|
| worker 谎报完成 | Truth/scope 判定 + reviewer | Root 看 diff stat，并委派 validator 跑测试。只在结束时核验一次 |
| 两个 writer 同时改一个目录 | writer lock + writer hold 持久化 | 内存锁；进程重启后锁消失，接受 |
| 子代理失控烧 token | 封套、floors、Request 余量 | 宿主 `timeoutMs`/`toolBudget`；`update.tokens` 超过上限就发 cancel |
| 停止未确认、有 shell 进程残留 | writer hold + recovery.required | 在结果里写明"停止未确认"，由人处理 |
| reload 时正有委派在跑 | ledger 回放 + recovery | 子代理随 Root 一起结束；看 git 状态即可 |
| 其他插件改写 payload | —（事故后未修） | 核对响应里的 `agent`/`model`，不一致就标出来 |
| worker 利用 Git 配置让 Root 执行命令 | 加固 argv（缺 fsmonitor 防护） | **保留**，并补上 `core.fsmonitor=false` |

## 5. 迁移步骤

1. 在当前 main 打标签 `legacy-full-audit`，留作参照，不再往上加功能。
2. 新分支 `lite`：按 §2.2 写新模块，§2.1 的文件直接删除。测试只保留：契约事件名、git argv 加固、一次端到端冒烟（真实委派一个小改动，断言 diff stat 与 usage 行存在）。
3. 按 §6 测量，结果出来再决定 main 指向哪条线。
4. 文档：README 重写成一页；CONTEXT.md 缩到 5 个词条（Root、Worker、Explorer、Validator、Delegation）；旧 spec 移到 `docs/archive/`。

## 6. 测量设计（决定这个插件还要不要做下去）

> 2026-09-24 结果：lite 通过门槛（总体 0.476 / 0.463 / sol 0.516，12/12 通过），见 `docs/lite-measurement-2026-09-24.md`。2026-09-25 起该结果仅作历史参考（Root 为 sol 按价重算、克隆早于泄漏修复），见 `docs/lite-direction-review-2026-09-25.md` §2.4。

P3 只测了小任务，按上面的指引，小任务本来就不该委派。需要补测大任务。

- **任务**：3 个真实项目里的大任务，每个预计 ≥30 分钟、改动 ≥5 个文件，并写好固定的验收命令。
- **三组对照**：direct（Root 独自完成）、lite、legacy（可选，只作参照）。每组重复 2 次。
- **数据来源**：宿主会话记录，包括子代理自己的记录（`session-X/<sess>/<uuid>/run-0/*.jsonl`）。不读插件的 usage.jsonl，也不计 `type=custom` 的镜像条目。按 pricing.json 算钱。
- **指标**：总花费、Root 占比、Root 轮数、验收命令是否通过。
- **决策规则**：
  - lite 的总花费 ≤ direct 的 70%，且通过率不降 → 继续做 lite，main 切到 lite。
  - 否则说明在这类工作上"便宜模型执行"本身不省钱。插件只保留 `delegate` 作为可选工具，不再做强制委派。
