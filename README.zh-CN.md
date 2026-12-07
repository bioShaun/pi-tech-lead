# pi-tech-lead

[English](README.md) · 中文

给 [pi-subagents](https://github.com/nicobailon/pi-subagents) 加一层角色分流规则。它让 Root 会话保持为便宜的编排者：Root 负责拆任务、派子代理、看 diff 与测试输出；每个专家角色只在值得时才被派发。

![pi-tech-lead 角色协作流程（Native 模式）](docs/role-collaboration.zh.svg)

## 安装

```bash
pi install npm:pi-subagents                        # 还没装的话
pi install https://github.com/bioShaun/pi-tech-lead
```

重启 Pi 或执行 `/reload`，然后运行 `/tech-lead setup`。它会先备份 `~/.pi/agent/settings.json`，再幂等地补齐 `reviewer-git.ts`、`reviewer` 的只读工具列表，以及可选的 `architect` 模型。最后再 `/reload` 一次。

需要 Pi **1.7.0**、Node **>=22.19.0**、`pi-subagents >=0.70 <1`。

想让 AI Agent 帮你装？把这一行发给 Pi 或其他 coding agent：

```text
安装并配置 pi-tech-lead：https://raw.githubusercontent.com/bioShaun/pi-tech-lead/main/docs/install.md
```

## 先试这个

不用再配任何东西。在新会话里用自然语言说：

```text
用 scout 找一下 session token 在哪里刷新。
```

```text
让 architect 出一份方案，把它拆成 reader 和 writer。
```

```text
让 worker 实现，然后对 diff 跑 reviewer。
```

什么时候自己做、什么时候派发，由 Root 提示词决定。整套规则很短，见 [Native 模式](docs/native-mode.md#routing-rules)。

## 它加了什么

| 加了什么 | 为什么需要 |
|---|---|
| 角色分流 Root 提示（< 1,200 字符） | 避免中等模型 Root 自己干贵活，也避免把「先规划」变成固定流水线。 |
| 随包 `architect` 角色 | 只读、带 `toolBudget` 护栏的规划角色，最强的模型只出方案、不碰文件。 |
| 给 `reviewer` 的 `git_review` | 在大范围提交历史上分页只读 `log` / `diff` / `show`，不需要 `bash`。 |
| 分角色用量条 | 用 `pi-subagents` 的 cost RPC 展示哪个角色烧掉了 token。 |
| 忙态感知上下文提醒与 `handoff` | 在上下文耗尽前提醒 Root 委派或交接，并先等在途子代理跑完。 |
| 只读启动检查 | 发现 `reviewer-git.ts`、`git_review` 或 `pi-subagents` 需要处理时提示你；普通启动绝不改配置。 |

## 角色

| 角色 | 来源 | 写权限 | 什么时候用 |
|---|---|---|---|
| **Root** | 你的会话 | 只做小而明确的局部修改 | 已有上下文，且不需要再调查、设计测试或独立复核。 |
| `scout` | `pi-subagents` | 提示词约束只读 | 还不知道代码在哪。派 `architect` 之前必须先派它。 |
| `architect` | 随包分发 | 只读 | 后续工作需要可被引用的方案契约：公共接口、数据或权限边界、设计分叉。 |
| `worker` | `pi-subagents` | 读 / 写 / Shell | 实现。由 Root 写一段短 Approach；这是默认路径，不是例外。 |
| `reviewer` | `pi-subagents` + `reviewer-git.ts` | 只读 | 高风险方案，以及任何涉及并发、锁协议或持久化状态的改动。 |

四个专家不是固定流水线，多数任务只会用到其中一两个。

## 命令

| 命令 | 作用 |
|---|---|
| `/tech-lead status` | 当前生效模式、下个新会话的模式、handoff 模式与链长、会话用量合计、分角色占比。 |
| `/tech-lead setup [--check \| --architect-model <provider/model>]` | 只读检查（`--check`），或备份后配置 `reviewer` 与 `architect`。也可在终端运行 `node <installed-dir>/scripts/setup-native.mjs`。 |
| `/tech-lead handoff [目标]` | 让 Root 写简报并在新会话继续。`handoff drop` 丢弃暂存的简报。 |
| `/tech-lead handoff-status` | 当前子代理是 `idle`、`busy` 还是 `unknown`。 |
| `/tech-lead handoff-mode [off\|confirm\|auto]` | 查看或保存 handoff 模式。 |
| `/tech-lead native` / `lite` | 保存**下一个新会话**的模式。 |
| `/tech-lead on` / `off` | 旧版即时切换 Lite / 关闭。 |

## 模型

子代理模型由你的 `pi-subagents` 配置决定，本扩展不覆盖。在 `~/.pi/agent/settings.json` 里配置：

```json
{
  "subagents": {
    "agentOverrides": {
      "architect": { "model": "provider/strong-model", "thinking": "high" },
      "worker":    { "model": "provider/cheap-model",  "thinking": "medium" },
      "scout":     { "model": "provider/cheap-model",  "thinking": "low" },
      "reviewer":  { "model": "provider/mid-model",    "thinking": "high" }
    }
  }
}
```

没给 `architect` 配模型时，它依次回退到 `subagents.defaultModel`、Root 的模型。Root 用中等编排模型时，建议给 `architect` 单独指定强模型。`oracle` 的配置只作用于 `oracle` 咨询，不会影响 `architect`。

## 模式

| 模式 | 行为 |
|---|---|
| `native`（默认） | 子代理由 `pi-subagents` 执行；本扩展叠加分流规则、`architect`、`git_review`、用量条与 handoff。Root 只在已掌握上下文、且无需进一步调查、设计测试或独立复核时直做（新写脚本或改判定口径不算局部）；需要可被后续引用的方案契约时派 `architect`，此时首份方案不由你自写。 |
| `lite` | 维护冻结的旧版模式，自带 `delegate`、`git_audit`、`git_commit`。见 [Lite 模式](docs/lite-mode.md)。 |
| `off` | 本扩展不工作，`pi-subagents` 自行管理。 |

新会话模式优先级：`PI_PLANNER_ONLY_MODE` → 旧版 `PI_PLANNER_ONLY` → 已保存的 `~/.pi/agent/planner-only.mode` → 旧版 `planner-only.off` 标记 → `native`。`/reload` 与 `/resume` 保持当前会话模式，`/new` 重新按优先级选择。切换模式不会更换模型。

## 环境变量

| 变量 | 作用 |
|---|---|
| `PI_PLANNER_ONLY_MODE=off\|native\|lite` | 新会话模式；未知非空值安全回落为 `off`。 |
| `PI_PLANNER_ONLY_HANDOFF=off\|confirm\|auto` | 覆盖持久化的 handoff 模式。 |
| `PI_PLANNER_ONLY_HANDOFF_AUTO_LIMIT` | `auto` 模式下允许 Root 连续自动交接的次数上限（默认 `3`）。 |
| `PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS` | Root 上下文触发委派 / 交接提醒的阈值（默认 `150000`）。 |

环境变量与偏好文件沿用 `planner-only` 旧名，以保证存量安装继续可用，见[兼容面](docs/native-mode.md#compatibility-surface)。Lite 另有自己的限额，见 [Lite 环境变量](docs/lite-mode.md#environment-variables)。

## 出问题怎么办

```text
/tech-lead status
```

```text
/tech-lead setup --check
```

- 子代理用量显示 `unavailable`：`pi-subagents` 的 cost RPC 没有响应。已记录的数字只是下限，可能不完整。
- `reviewer.tools` 里已有 `bash`、`edit` 或 `write` 时，`/tech-lead setup` 会拒绝修改。想要只读列表，请自己先删掉它们。
- reviewer 通过的前提是本次改动引入了可查证的问题。同一方案或实现连续 2 轮未过会停止循环，交由你裁决。

## 文档

| 文档 | 内容 |
|---|---|
| [Native 模式](docs/native-mode.md) | 分流规则、随包角色、`git_review`、用量统计、handoff 模式、提示缓存说明、全部环境变量、兼容面。 |
| [Lite 模式](docs/lite-mode.md) | 冻结的旧版工具、角色锁、`BLOCKED:` 约定、Lite 限额。 |
| [给 Agent 的安装指南](docs/install.md) | 自包含的安装与配置流程。 |
| [编排演进](docs/orchestration-evolution.md) | 从 Lite 到 Native、再到把规划从 Root 拆出去的设计过程。 |
| [减法计划](docs/pi-planner-only-subtraction-plan.md) | Lite 重写与机制台账。 |
| [CHANGELOG](CHANGELOG.md) | 已发布的变更。 |

## 开发

```bash
npm ci
npm run typecheck
TMPDIR=/仓库外的目录 npm test
```

`contract.test.mjs` 通过已安装 `pi-subagents` 的公开导出核对事件名、agent 解析、artifact 路径、请求结构和 cost RPC 记账（可用 `PI_SUBAGENTS_DIR` 覆盖位置）；未安装 `pi-subagents` 时跳过。

`TMPDIR=/仓库外的目录 npm run test:release:isolated` 会在全新临时目录中安装锁定的 registry fixture（`pi-subagents` `0.90.0`、`pi-ai` `1.7.0`、`pi-coding-agent` `1.7.0`），校验导出面，运行 `test:release`，并在结束后清理临时目录。
