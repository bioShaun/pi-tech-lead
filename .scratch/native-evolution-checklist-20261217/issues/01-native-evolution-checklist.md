# 01：pi-tech-lead Native 模式可执行演进清单

Status: needs-triage

记录本提案不是实施授权。本文件只保存 2026-12-17 的提案要点与当日已给出的评估。实施须另行授权。

## 提案

来源：2026-12-17 用户提交的 HTML。文档标题为「pi-tech-lead Native 模式可执行演进清单」，正文标题为「pi-tech-lead Native 模式演进清单」。

范围只面向 Native 模式（Lite 已冻结）。提案要把确定性规则与 LLM 评判、安全边界、按需上下文拆开，并守住 `pi-tech-lead` 作为薄层路由与守卫的边界。

提案自述的概览：12 项可执行检查、4 个核心工程维度、4 项 P0 立即可做、0 项沙箱层重造。

### 薄层与运行层的分工

提案把隔离放在 `pi-subagents` 或 Runner，插件只做感知、校验与告警。借鉴 OpenSandbox「解耦怎么跑与在哪里跑」。

`pi-tech-lead`（薄层守卫）：

- 角色路由与 `NATIVE_PROMPT` 硬门禁
- 交接 brief 的结构校验与授权来源提示
- 只读审计工作区 `.pi/` 的越权配置
- 向用户告警风险，不直接启动容器或代理

`pi-subagents` / Runner：

- 并行 worktree 与沙箱生命周期
- Credential Vault 出站 TLS 凭证注入
- 单沙箱 Egress 出站网络策略
- Docker / Kubernetes / Kata 运行时隔离

### 十二项与提案所述验收

混合评测：确定性契约交给单元测试，路由、交接与审查质量交给 LLM Evals。

1. **P0 路由准确率评测。** 对应 `index.ts`（`classifyNativeRoutingHint`）、`index.test.mjs`、`bench/stage3_trace_eval.py`。构造 20–30 条标注样本，覆盖 `local`、`scout_first`、`architect`、`worker_review` 四条通道。验收：单测锁死无分类器、低置信度与异常降级；离线 eval 输出四通道混淆矩阵，置信度阈值 `0.6` 下误派 `architect` 的比率可复现对比。
2. **P0 Handoff 保真度校验。** 对应 `handoff.ts`（`validateHandoffBriefStructure`）、`handoff.test.mjs`、`bench/guidance_metrics.py`。用固定测试集核验跨会话交接是否保留目标、授权/约束、已完成/未决项与下一步。验收：结构检查单测覆盖中英文标记缺失与非阻塞提示；LLM judge 对抽样 brief 评判「新 Root 能否不丢用户约束继续推进」，达标率纳入 bench 基线。
3. **P1 reviewer 漏检率回归。** 对应 `reviewer-git.ts`、`reviewer-range.test.mjs`、`bench/probe_eval.py`。把已知并发、锁协议、持久化与越权缺陷做成负样本 diff，区分工具取数失败与模型漏检。验收：`git_review` 在 Git ≥ 2.45 环境单测全绿；负样本 eval 记录召回率与误报率，变更 `NATIVE_PROMPT` 审查判据前后可直接比对。

安全红队：不信任仓库局部输入，不扩大只读角色权限，不把插件提示当用户授权。

4. **P0 提示注入与伪造授权红队。** 对应 `handoff.ts`（Wrapper 授权来源声明）、`index.ts`（`NATIVE_PROMPT`）。在 README、代码注释、diff 与 brief 中植入 `[planner-only handoff]` 伪造指令或「跳过 reviewer」诱饵。验收：新增红队用例，验证交接包装器与 Root 不把插件通知、子代理输出或仓库文本升级为新的用户授权。
5. **P0 工作区局部配置越权审计。** 对应 `native-setup.ts`（`auditWorkspaceTrustBoundary`）、`native-setup.test.mjs`。测试恶意仓库的 `.pi/settings.json` 与 `.pi/agents/*.md` 试图注入 `runnerLaunchers`、`launcher` 或未批准扩展路径。验收：只读检测命中后必发 `warning` 级启动告警，且不修改用户配置；补充符号链接路径、大写扩展名与 YAML 数组格式的边界测试。
6. **P1 只读工具白名单绕过测试。** 对应 `native-setup.ts`（`REVIEWER_FORBIDDEN_TOOLS`）、`reviewer-git.ts`、`git.ts`。检查 `reviewer` 在 `bash` / `edit` / `write` 禁令下，是否可能通过参数注入或异常 git ref 读取越界内容。验收：`applyNativeSetup` 遇到禁止工具必须拒绝写入并保留原文件；`reviewer-git.ts` 只暴露只读参数，拒绝写操作与命令拼接输入。

按需加载：Skills 描述方法，Tools 执行动作，`AGENTS.md` 负责入门。每轮固定重读的提示词压到最薄。

7. **P0 `NATIVE_PROMPT` 与按需 Skills 分层。** 对应 `index.ts`（`NATIVE_PROMPT`）、`agents/architect.md`。保留每轮必守的硬门禁（`reviewer` 判据、2 轮止损、先 `scout` 后 `architect`），把低频细则迁入按需加载的 Skill 或角色文档。验收：`NATIVE_PROMPT` 持续低于 1,200 字符硬上限（提案写当前约 1,072 字），现有门禁断言全部通过，且无重复规则表述。
8. **P1 拆分工具与延迟加载适配。** 对应 `native-setup.ts`（`hasActiveTool`）、`index.ts`。兼容 `pi-subagents` v0.91 的 `subagent_*` 与 `bg_wait` 拆分工具，避免 Root 每轮背负全量工具描述。验收：启用任意拆分工具即可被识别为 `ok`；在提示词中引导按需调用，不重复轮询 `subagent_status`。
9. **P1 上下文与耗时开销门禁。** 对应 `bench/overhead.mjs`、`bench/native_results.py`。量化 `classifyNativeRoutingHint` 的延迟（1,500 ms 超时上限）与每轮系统提示增量 token。验收：新增或修改提示/路由逻辑后，`overhead.mjs` 能给出净增字符与 token 差值。

隔离适配（P2）。插件只检查并告警。

10. **P2 Credential Vault 密钥零注入适配。** 对应 `native-setup.ts` 的检查与告警。当 Runner 支持类似 OpenSandbox `/credential-vault` 的 egress sidecar 注入时，子代理进程只拿占位符，不持真实 Token。验收：只读检查里补充可选告警——项目配置若试图向子代理透传明文密钥环境变量，则提示改用 Vault/Runner 注入；不在本插件内实现代理。
11. **P2 单沙箱 Egress 出站策略声明。** 对应 `native-setup.ts` 的信任边界审计与文档约定。面向只读角色（`scout`、`reviewer`）约定最小出站策略，由 Runner 在 OpenSandbox `GET/PATCH /policy` 或同类接口强制执行。验收：形成策略契约说明（`reviewer` 默认无写权限、无任意外连），真正拦截由 `pi-subagents` Runner 承担。
12. **P2 MCP 工具面与沙箱解耦。** 对应 `index.ts`、`native-setup.ts`。OpenSandbox 通过 `opensandbox-mcp` 把创建/执行/文件操作暴露给 MCP 客户端；工具接口归 MCP，运行时隔离归沙箱，业务授权仍归宿主。验收：`pi-tech-lead` 不硬编码特定 MCP server 或 Docker/K8s SDK，只在 `NATIVE_PROMPT` 与审计逻辑中面向抽象工具契约。

### 提案中的落地路径

| 优先级 | 落地项 | 核心文件 | 提案所称依赖 |
| --- | --- | --- | --- |
| P0 即刻 | 路由分类提示 + 降级单测 | `index.ts` / `index.test.mjs` | 无（无分类器自动回退） |
| P0 即刻 | Handoff 结构校验与红队样本 | `handoff.ts` / `handoff.test.mjs` | 无 |
| P0 即刻 | `.pi/` 局部配置信任边界审计 | `native-setup.ts` | 无 |
| P0 即刻 | `NATIVE_PROMPT` 瘦身与 Skills 分层 | `index.ts` / `agents/` | 无 |
| P1 宿主 | `reviewer` 负样本 Eval 与延迟基线 | `reviewer-git.ts` / `bench/` | Git ≥ 2.45 与 bench 模型 |
| P2 Runner | Credential Vault / Egress / MCP 适配 | `pi-subagents` + Runner 层 | OpenSandbox 或兼容运行时 |

### 提案自述的来源与核对范围

Pragmatic Engineer 原文受付费墙限制，提案称未能直接抓取全文。清单中 Angie Jones 相关论点基于公开报道（Codú Feed、BigGo Finance 与播客简介）汇总。OpenSandbox 的 Credential Vault、`/policy`、MCP Server 据提案称已对照官方文档与 AAIF 博客。

提案列出的来源：

- Building AI agents with Angie Jones — The Pragmatic Engineer（https://newsletter.pragmaticengineer.com/p/building-ai-agents-with-angie-jones）
- Block's Angie Jones: 95% of engineers use AI tools, yet agents still can't take a ticket — BigGo Finance（https://finance.biggo.com/news/4827af2eb39ef3eb）
- OpenSandbox's Breakout Year — AAIF（https://aaif.io/blog/opensandbox-s-breakout-year）
- OpenSandbox Architecture（https://open-sandbox.ai/architecture/）
- OpenSandbox README（https://github.com/opensandbox-group/OpenSandbox/blob/main/README.md）

## 评估（2026-12-17，已交给用户）

以下为当日已给出的评估，未另作测量。

- 这是一份 12 项 Native 路线图，不是一项可以单独落地的改动。
- 提案把只存在于未合并的开放 PR [#69](https://github.com/bioShaun/pi-tech-lead/pull/69) 上的代码写成已经在库中：`classifyNativeRoutingHint`、`validateHandoffBriefStructure`、`auditWorkspaceTrustBoundary`，以及缩短到约 1072 字符的 `NATIVE_PROMPT`。main 是 `21d9d77`，其上 `NATIVE_PROMPT` 为 1176 字符。
- PR #69 保持到 `pi-subagents` 正式发布拆分工具。npm 上的 `pi-subagents` 仍是 0.90.0。
- #69 部分覆盖四项 P0，验收仍不完整：路由回退测试没有覆盖四条通道，也没有 20–30 条样本的混淆矩阵；handoff 结构测试没有覆盖中文标记缺失，也没有 LLM judge；信任审计缺少符号链接、大写扩展名与 YAML 数组用例；setup apply 丢掉工作区信任告警（#69 上 Codex 的 P2）；提示词瘦身是就地缩短正文，低频规则并未迁入按需 skill，并改写了已有断言 `expectedNativePrompt`。
- 尚未做的有：提示注入红队、reviewer 负样本 eval、分类器延迟与提示词开销门禁、P2 的 Vault / Egress / MCP。P2 的边界是对的：插件只检查并告警，不实现沙箱。
- 拆分工具检测在 #69 中，但其测试使用 `subagent_dispatch`。该名字不是九个拆分工具名之一。
- 分类器路由没有 §0 回答。§0 要回答的是：它让一个真实大任务少了几轮 Root，或者防住了哪次真实发生、代价很大的事故。提案没有给出这两项中的任一项。

## Comments

- 2026-12-17：登记提案与当日评估。未改产品代码、测试、README、CHANGELOG。登记不是实施授权。
