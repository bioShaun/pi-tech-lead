# handoff 创建会话时报 stale ctx：本机诊断

日期：2026-12-04。

目标项目：`/data_0/panel_design/projects/TC-GZAAS-Coix-50K-20261106`。

范围：定位原因、离线复现、给出处理建议；不修改仓库业务代码、安装扩展、用户配置或真实会话，不调用真实模型。本文件不是修复已完成的报告。

## 1. 结论

这不是 handoff 工具入参失败，也不是简单地“忘记使用 `withSession`”。代码已经使用 `withSession(rctx)`，但其中恢复模型、写入交接计数时，仍通过模块级 `activeHandoff` 查找实例，再使用该实例持有的 `pi`。

**已确认的直接故障**：现场最终异常来自 handoff 的错误恢复分支：`#writeChain → pi.appendEntry` 使用了已经被宿主置为失效的扩展 API。该二次异常逃出 `withSession`，被 Pi TUI 当作创建会话失败处理，并进入致命错误退出路径。

**已稳定复现的机制**：扩展模块缓存失效后，新会话重新求值 `handoff.ts`，新旧模块各自持有一份 `activeHandoff`。旧回调读到的仍是旧模块中的实例，而不是新会话实例；新 `rctx` 有效，并不能让旧实例的 `pi` 重新有效。一次无关资源加载器的正常重复 `reload()` 就足以在离线宿主中触发同一崩溃栈。

**尚未确认的现场细节**：日志没有记录模块缓存代次，无法证明此次是哪一次资源重载、缓存失效或模块重新求值导致了引用失配。不能把“子代理可能触发缓存重置”写成已经查实的现场事件。

另外，崩溃记录中的实际宿主是 **Pi 1.6.1**，不是调查时启动器指向的 1.8.0；但相同故障条件在 **1.7.0、1.8.0 也复现**，因此只升级或重启不是已验证的根治方案。

## 2. 现场证据

### 2.1 会话与崩溃时间线

原始会话文件位于本机：

```text
~/.pi/agent/sessions/--data_0-panel_design-projects-TC-GZAAS-Coix-50K-20261106--/
2026-11-27T12-52-23-582Z_01a21d10-659e-72f2-86e3-931ada6bfdbf.jsonl
```

文件名记录的是创建时间，不是最后运行时间；该会话在 12 月 4 日仍有追加。

| 时间（UTC） | 证据 | 含义 |
| --- | --- | --- |
| 2026-11-27 12:52:23 | 原会话第 5 行，`planner-only-mode=native` | 来源会话为 Native |
| 2026-12-04 09:39:53.037 | 第 238 行，调用 `handoff` | 入参包含 `brief` 和 `progress`；长度分别为 10,551、530 字符 |
| 2026-12-04 09:39:53.050 | 第 239 行，工具结果 `ok=true`、`Handoff scheduled` | 工具已接受简报，但尚不等于成功创建和投递新会话 |
| 2026-12-04 09:39:58.026 | 第 240 行，assistant 回合结束 | 随后的交接进入命令与会话替换阶段 |
| 2026-12-04 09:39:58.440 | `~/.pi/agent/crashes.json` 中唯一匹配该项目与错误的记录 | `version=1.6.1`，`kind=fatal_error` |

崩溃记录指向的新会话文件名为：

```text
2026-12-04T09-39-58-102Z_01a2406c-be16-72f2-86e3-93205b645153.jsonl
```

检查时该新文件不存在。不能据此宣称简报已经在新会话持久化，也不能据此宣称原会话丢失：原文件仍在，且第 238 行保存了交接入参。恢复工作应以已存在的源会话为依据，不应只尝试崩溃记录中的新路径。

此次只提取了事件时间、模式、参数结构/长度和匹配的异常栈，没有把业务简报正文、工具输出或密钥复制到报告。

### 2.2 与用户报错一致的实际栈

以下保留关键帧，省略宿主压缩 bundle 的长路径：

```text
This extension ctx is stale after session replacement or reload.
  at Object.assertActive          [Pi 1.6.1]
  at assertActive                [Pi 1.6.1]
  at Object.appendEntry          [Pi 1.6.1]
  at #writeChain                 [安装副本]/handoff.ts:198:22
  at withSession                 [安装副本]/handoff.ts:431:58
  at AgentSessionRuntime.finishSessionReplacement
  at AgentSessionRuntime.newSession
  at ExtensionRunner.newSession
  at #dispatch                   [安装副本]/handoff.ts:390:22
  at RootHandoff.command          [安装副本]/handoff.ts:310:12
```

`[安装副本]` 是 `~/.pi/agent/git/github.com/bioShaun/pi-planner-only`，不是当前开发工作目录。调查时该独立 clone 的 HEAD 为 `ddacf76`，工作树干净；开发仓库 HEAD 为 `ff477a2`，含前轮尚未提交的修复。

两份仓库的已提交 `handoff.ts` 在上述两个提交间没有差异。开发工作树本轮前的 handoff 修改仅复用环境值解析器，不涉及出错的生命周期代码；开发工作树也能复现同一故障。安装目录的 HEAD 只说明当前磁盘状态，不能单凭它断言长驻进程加载时的全部源码版本。

## 3. 为什么新的 `rctx` 仍会配上旧的 `pi`

下表行号指当前开发仓库；安装副本在这些 handoff 位置多一行。

| 位置 | 行为 |
| --- | --- |
| `handoff.ts:83`–`:85` | 模块级保存 `activeHandoff`、`nextHandoffMode`、`nextHandoffChain` |
| `handoff.ts:156`–`:159` | 每次构造 `RootHandoff` 时，更新所在模块的 `activeHandoff` |
| `handoff.ts:389`–`:405` | `withSession` 从闭包所属模块读取 `activeHandoff`，再通过 `owner.#runtime.pi.setModel` 恢复模型 |
| `handoff.ts:395` | `ownsReplacement()` 比较同一模块里的对象、revision 等，未证明对象属于新宿主会话 |
| `handoff.ts:426`–`:434` | 捕获恢复异常后，仍使用同一 `owner` 保存待重试状态、调用 `#writeChain` |
| `handoff.ts:196`–`:198` | `#writeChain` 直接调用所持有的 `pi.appendEntry` |

最小故障过程：

1. 源会话加载模块 A，A 的 `activeHandoff` 指向源实例。
2. 模块缓存失效；源回调仍作为 JavaScript 闭包存活。
3. `newSession` 使旧宿主 API 失效，并加载模块 B。B 的 `activeHandoff` 指向新实例，但不会改写 A 的变量。
4. 宿主把有效的新 `rctx` 交给原来的 `withSession` 回调。
5. 回调仍从 A 取 `owner`。`ownsReplacement()` 在 A 内自洽，因此不能识别这个宿主代次错误。
6. 使用旧 `pi` 的恢复操作失败；catch 中再次使用旧 `pi.appendEntry`，产生现场记录到的二次异常。

现场栈保留的是最后这个异常，没有保留被它覆盖的第一个异常，因此不把现场最初失败一定发生在 `setModel` 写成已证实事实。

同一设计风险还影响模式和连续交接计数：`nextHandoffMode` 与 `nextHandoffChain` 也是模块变量。新模块可能读不到旧模块写入的值。仅包住 `appendEntry` 不会修好交接状态传递、模型恢复或简报投递。

### 宿主依据

以调查中临时安装的 Pi 1.6.1 包源码为准：

- `dist/core/agent-session-runtime.js:121`–`:144`：先关闭旧会话并 `dispose()`，再重新绑定新会话，最后调用 `withSession`。
- `dist/core/extensions/loader.js:91`–`:105`：扩展工厂缓存可以被清空，工作目录切换也会使缓存失效。
- `dist/core/extensions/loader.js:487`–`:513`：缓存未命中时，使用 `moduleCache: false` 重新加载模块。
- `dist/core/resource-loader.js:372`–`:375`：已加载过的资源加载器再次 `reload()` 时清空扩展缓存。
- `dist/modes/interactive/interactive-mode.js:1624`–`:1630`：`newSession` 失败进入 `handleFatalRuntimeError("Failed to create session", error)`。
- 同文件 `:1762`–`:1776`：致命错误路径最终调用 `process.exit(1)`。所以插件在 `await ctx.newSession()` 外围的 catch 不能被当作可靠的 TUI 兜底。

调查时安装的 `pi-subagents` 为 0.90.0，其 `src/runs/shared/child-session.js:136`–`:149`、`:500`–`:503` 明确存在为隔离子会话模块状态而重置资源加载器缓存的路径。但 bundled CLI 与 SDK 可能使用不同模块副本；此次没有跟踪它是否改变了现场 Root 所用的那份缓存，也未追溯事故时子代理包的精确加载版本。这是后续核对线索，不是已认定的责任归属。

## 4. 离线复现与对照

### 4.1 方法

使用实际宿主的 `AgentSessionRuntime`、扩展加载器、会话替换和实际安装的 planner 扩展。只替换模型输出为固定的内存流，子代理状态返回受控的 idle；不加载真实子代理、不使用用户认证、不执行项目任务。

诊断驱动位于明确的临时目录：

```text
/project/tmp/ppo-stale-161.3vy9IC/repro.mjs
```

Pi 1.6.1 的原安装目录已不在磁盘上，故仅在该临时目录安装精确版本供重现，安装时禁用 lifecycle scripts；没有回退、升级或覆盖用户的全局 Pi。除下载公开 npm 包外，复现本身没有网络调用，驱动记录 `networkCalls=0`。

驱动的成功条件是简报恰好送达新会话一次且无扩展异常；同类失败退出码为 1，并输出原始 stale-context 异常及关键栈。不是只断言“有某个错误”。

### 4.2 已执行的稳定复现命令

在上述临时诊断目录仍保留时：

```bash
D=/project/tmp/ppo-stale-161.3vy9IC
env -i PATH="$PATH" HOME="$D" TMPDIR="$D" PI_OFFLINE=1 \
  node "$D/repro.mjs" \
  "$D/node_modules/@earendil-works/pi-coding-agent" \
  ~/.pi/agent/git/github.com/bioShaun/pi-planner-only/index.ts \
  --intervening-loader --probe-context
```

关键输出：

```text
PROBE replacement context is live and points to the new session
hostVersion=1.6.1; createdSessions=2; deliveries=0; networkCalls=0
Failed to create session: This extension ctx is stale after session replacement or reload. ...
  at Object.appendEntry
  at #writeChain (.../handoff.ts:198:22)
  at withSession (.../handoff.ts:431:58)
exit=1
```

`--intervening-loader` 在源会话建立后，让另一个不加载 planner 的资源加载器正常 `reload()` 两次；没有修改生产源码，也没有伪造一个 stale 异常。`--probe-context` 检查新上下文的 session ID 与当前 runtime 一致，且可读取模型和使用 UI，再进入原 handoff 回调。

另一个更直接的故障注入开关 `--fresh-modules` 在替换前调用宿主缓存清理接口，得到相同失败。去掉缓存失效条件，普通 handoff 能完成。这一最小复现不依赖业务简报、长上下文、真实模型、真实子代理并发或用户密钥。

该驱动和临时依赖不是版本库测试资产，可能随临时目录清理失效；后续实施时应把该场景纳入正式回归，而不是依赖本机临时路径。

### 4.3 结果矩阵

| 场景 | 结果 |
| --- | --- |
| 工作树已有 `native-handoff-runtime.test.mjs`，Pi 1.7.0 | 单次、三次嵌套交接均通过，2/2 |
| 同一已有测试，切换为 Pi 1.8.0 | 2/2 通过 |
| 实际安装扩展 + Pi 1.8.0，普通单次/嵌套交接 | 2/2 通过 |
| 独立驱动，安装扩展 + Pi 1.6.1，无缓存失效 | 简报送达 1 次，退出 0 |
| 独立驱动，安装扩展 + Pi 1.8.0，无缓存失效 | 简报送达 1 次，退出 0 |
| 安装扩展 + Pi 1.6.1，直接清缓存 | 同一 `appendEntry/#writeChain` stale 栈，退出 1 |
| 安装扩展 + Pi 1.8.0，直接清缓存 | 同一栈，退出 1 |
| 安装扩展 + Pi 1.6.1，无关资源加载器重载 | 连续独立复现 3/3；新 `rctx` 有效，简报送达 0 次 |
| 安装扩展 + Pi 1.7.0，无关资源加载器重载 | 同一栈，退出 1 |
| 安装扩展 + Pi 1.8.0，无关资源加载器重载 | 同一栈，退出 1 |
| 当前开发工作树 + Pi 1.7.0，无关资源加载器重载 | 同一栈，退出 1 |

这是实际 SDK 会话替换路径的离线集成复现，不是操纵用户 TUI 做事故重放。TUI 的提示与退出行为由现场 crash record 和对应宿主代码交叉确认。

### 4.4 假设检验结论

| 假设 | 可证伪预测 | 结果 |
| --- | --- | --- |
| 模块重载导致旧回调取到旧 owner/API | 缓存失效会使正常交接转为同栈失败，而新 `rctx` 仍有效 | 支持，稳定复现 |
| 只是 Pi 1.6.1 的旧版本兼容问题 | 相同条件在 1.7.0/1.8.0 不再失败 | 不支持，两版本仍失败 |
| `withSession` 给出的新上下文已过期 | 进入插件回调前，读取新 session ID/模型或 UI 应失败 | 不支持，这些操作成功 |

## 5. 为什么之前的测试没有发现

`native-handoff-runtime.test.mjs:42`–`:46` 每次创建新资源加载器，但未插入会清缓存的独立加载过程；同一工作目录下可以继续命中扩展工厂缓存。因此它验证了普通替换和嵌套投递，却没有覆盖“源回调存活期间，扩展模块重新求值”的边界。

较浅的 `handoff.test.mjs:26`–`:31`、`native-handoff.test.mjs:30`–`:38` 用同一个模拟上下文并重新 attach 实例，也不会自然产生两份模块级变量和真正失效的宿主 API。

这些测试通过是真实结果，但不能推出跨模块代次交接安全。此次没有删除、放宽或改动任何现有断言。

## 6. 建议怎么处理

### 6.1 立即恢复工作：先绕开自动交接，不动证据

- 保留原会话与 crash record；原会话已经保存 handoff 入参，可作为人工恢复依据。不要清理或覆盖它们。
- 如需继续工作，优先恢复原会话；需要新会话时，可人工建立并核对转交简报。暂时避免把同一个自动 handoff 反复当作恢复按钮。
- 重启可以让进程使用当前安装版本，并清除旧进程内存状态，但不是对此缺陷的根治。1.8.0 已在相同条件下复现。
- 是否关闭自动交接、丢弃待处理简报或调整用户配置，需要另行授权，本次未执行。`confirm` 与 `auto` 共用模型/计数恢复阶段，不能未经验证就把切换为 confirm 当作修复。

### 6.2 后续修复优先级

**第一步：先增加真正能失败的回归场景。**

在真实宿主测试中加入“源会话建立 → 独立资源加载器导致工厂缓存失效 → handoff → 新模块实例”场景，检查模式、模型、thinking level、计数和简报送达次数。保留原单次、嵌套、取消、投递不确定与重试测试。

**第二步：消除对同一模块副本的依赖。**

跨会话应传递普通数据和明确身份，而不是假定模块变量就是进程级、宿主级的共享注册表。模式、计数、来源与恢复状态应走宿主支持的会话初始化数据或受会话身份约束的交接通道；需要扩展 API 的工作交给新会话真正注册的实例。

`withSession` 提供的新上下文可用于它实际支持的操作，但其类型没有 `setModel`、`appendEntry`。因此不能只做机械的 `pi → rctx` 替换，也不建议用未声明的强制类型转换绕过这个边界。新的传递机制应与现有 handoff 恢复语义一并设计后再实施。

**第三步：让失败恢复本身不再使用已失效的资源。**

保留首个错误；恢复通知和计数回退不得依赖未确认归属的新旧 owner。避免 catch 内再次抛出失效 API 异常，导致宿主直接退出。仅吞掉异常不算修复：必须同时说明简报是否已投递、保存在何处、是否可以安全重试。

**不建议的做法**：关闭宿主 stale 检查；仅忽略 `appendEntry` 错误；简单把 `activeHandoff` 搬到无会话隔离的全局变量；删除失败断言；以“升级到 1.8.0”代替边界修复。

### 6.3 验收标准

1. 模块工厂缓存命中与失效两种路径都能正确交接，且不会误用旧 API。
2. 新会话继承正确的 mode、model、thinking level 与交接计数。
3. 简报恰好投递一次；编辑器确认路径不提前记作已投递。
4. 恢复失败时没有致命异常，不丢失可恢复简报；投递不确定时不自动重复发送。
5. 新用户输入、取消、mode 改变和嵌套 handoff 不会把旧恢复状态写进无关会话。
6. 在声明支持的 Pi 1.7.0 上纳入发布回归；若宣称支持 1.8.0，另验证完整兼容性，而不是只凭此次几个场景通过。

## 7. 本次未做与剩余不确定性

- 未修复代码，故障目前仍可复现；没有声称回归已转绿。
- 未变更真实项目、用户配置、安装扩展或会话文件；仓库仅新增本诊断文档。前轮未提交修改保持原状。
- 未启动真实模型或付费实验；诊断驱动与精确版本依赖仅在 `/project/tmp/ppo-stale-161.3vy9IC/`。
- 未读取用户认证或密钥文件，也未把业务简报写入文档。
- 尚未确认现场具体的缓存失效触发者，以及被二次异常覆盖的第一个错误。现有证据足以锁定直接失效调用和可重现的结构性机制，但不支持把某个第三方扩展认定为此次事故的唯一触发方。

## 8. 后续处置状态（2026-12-08）

- 代码修复已通过 `cf0e31d`（`fix(handoff): recover transfer state in the replacement session via transfer entry`）合入 `bioShaun/pi-tech-lead` `main`（基于公开历史脱敏重写后的基线 `a1ba568`）；
- 按 6.1 建议保留原会话、`crashes.json` 记录及待处理简报不作清理；
- `main` 已推送并同步至本地运行安装副本（`~/.pi/agent/git/github.com/bioShaun/pi-planner-only`），用户重启 Pi 前不建议依赖自动交接。
