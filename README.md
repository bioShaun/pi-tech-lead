# pi-tech-lead

[中文](README.zh-CN.md) · English

A role-routing layer for [pi-subagents](https://github.com/nicobailon/pi-subagents). It keeps your Root session a cheap orchestrator: Root splits work, dispatches children, and checks diffs and test output, while each specialist is dispatched only when it earns its cost.

![Role collaboration in pi-tech-lead (Native mode)](docs/role-collaboration.en.svg)

## Install

```bash
pi install npm:pi-subagents                        # if you don't have it yet
pi install https://github.com/bioShaun/pi-tech-lead
```

Restart Pi or run `/reload`, then run `/tech-lead setup`. It backs up `~/.pi/agent/settings.json` and idempotently registers `reviewer-git.ts` and a read-only tool list for `reviewer`, plus an optional `architect` model. Run `/reload` again.

Requires Pi **1.7.0**, Node **>=22.19.0**, and `pi-subagents >=0.70 <1`.

Rather have an agent do it? Paste this into Pi or any coding agent:

```text
Install and configure pi-tech-lead: https://raw.githubusercontent.com/bioShaun/pi-tech-lead/main/docs/install.md
```

## Try this first

Nothing else to configure. In a fresh session, ask in plain language:

```text
Use scout to find where session tokens are refreshed.
```

```text
Have architect draft a plan for splitting that into a reader and a writer.
```

```text
Have worker implement it, then run reviewer on the diff.
```

The Root prompt decides when to do the work itself and when to route. The whole rule set is short and lives in [Native mode](docs/native-mode.md#routing-rules).

## What it adds

| Adds | Why |
|---|---|
| Role-routed Root prompt (<1,200 chars) | Stops a mid-tier Root from doing expensive work itself, and stops planning from becoming a fixed pipeline. |
| Packaged `architect` agent | A read-only planner with a `toolBudget` guardrail, so the strongest model plans without touching your files. |
| `git_review` for `reviewer` | Paginated read-only `log` / `diff` / `show` over large committed ranges, with no `bash`. |
| Per-role usage bars | Shows which role burned the tokens, from `pi-subagents`' cost RPC. |
| Busy-aware context warning and `handoff` | Tells Root to delegate or hand off before context runs out, and waits for running children first. |
| Read-only startup check | Tells you when `reviewer-git.ts`, `git_review`, or `pi-subagents` needs attention. It never edits settings on a normal start. |

## Roles

| Role | Source | Write posture | Use it when... |
|---|---|---|---|
| **Root** | Your session | Small local fixes only | You already have the context and no investigation, test design, or independent review is needed. |
| `scout` | `pi-subagents` | Read-only by prompt | You don't know where the code lives. Always before `architect`. |
| `architect` | Packaged | Read-only | Later work needs a citable plan contract: a public interface, a data or permission boundary, or a design fork. |
| `worker` | `pi-subagents` | Read/write/shell | Implementation. Root writes a short Approach; this is the default path, not the exception. |
| `reviewer` | `pi-subagents` + `reviewer-git.ts` | Read-only | High-risk plans, and any change to concurrency, lock protocols, or persistent state. |

The four specialists are not a pipeline. Most tasks use one or two of them.

## Commands

| Command | Effect |
|---|---|
| `/tech-lead status` | Effective mode, next fresh-session mode, handoff mode and chain length, session totals, per-role shares. |
| `/tech-lead setup [--check \| --architect-model <provider/model>]` | Inspect (`--check`), or back up and configure `reviewer` and `architect`. Also `node <installed-dir>/scripts/setup-native.mjs`. |
| `/tech-lead handoff [goal]` | Ask Root to write a brief and continue in a fresh session. `handoff drop` discards a retained brief. |
| `/tech-lead handoff-status` | Are subagents `idle`, `busy`, or `unknown`? |
| `/tech-lead handoff-mode [off\|confirm\|auto]` | View or persist the handoff mode. |
| `/tech-lead native` / `lite` | Save the mode for the **next fresh session**. |
| `/tech-lead on` / `off` | Legacy immediate Lite/off switch. |

## Models

Child models come from your `pi-subagents` settings; this extension never overrides them. Set them in `~/.pi/agent/settings.json`:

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

Without an `architect` override it inherits `subagents.defaultModel`, then Root's model. When Root runs on a mid-tier orchestrator, pin `architect` explicitly. An `oracle` override applies to `oracle` consultations only and never to `architect`.

## Modes

| Mode | Behavior |
|---|---|
| `native` (default) | `pi-subagents` runs the children; this extension adds routing, `architect`, `git_review`, usage bars, and handoff. Root works directly only when it already has the context and no investigation, test design, or independent review is needed (writing a new script or changing decision criteria does not count as local); citable plan contracts go to `architect`, and Root does not write the first draft of that plan itself. |
| `lite` | Maintenance-frozen legacy mode with its own `delegate`, `git_audit`, and `git_commit` tools. See [Lite mode](docs/lite-mode.md). |
| `off` | The extension does nothing; `pi-subagents` stays under its own control. |

Fresh-session priority: `PI_PLANNER_ONLY_MODE` → legacy `PI_PLANNER_ONLY` → saved `~/.pi/agent/planner-only.mode` → legacy `planner-only.off` marker → `native`. `/reload` and `/resume` keep the current session's mode, `/new` re-evaluates. Switching modes never switches models.

## Environment variables

| Variable | Effect |
|---|---|
| `PI_PLANNER_ONLY_MODE=off\|native\|lite` | Mode for fresh sessions. An unknown non-empty value fails closed to `off`. |
| `PI_PLANNER_ONLY_HANDOFF=off\|confirm\|auto` | Overrides the persisted handoff mode. |
| `PI_PLANNER_ONLY_HANDOFF_AUTO_LIMIT` | Consecutive Root-initiated auto handoffs before pausing in the editor (default `3`). |
| `PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS` | Root context threshold for the delegation and handoff warning (default `150000`). |

Environment variables and preference files keep their `planner-only` names so existing installs keep working — see the [compatibility surface](docs/native-mode.md#compatibility-surface). Lite has its own limits: [Lite environment variables](docs/lite-mode.md#environment-variables).

## If something feels off

```text
/tech-lead status
```

```text
/tech-lead setup --check
```

- Child usage shows `unavailable`: `pi-subagents`' cost RPC did not answer. Recorded figures are a lower bound and may be missing.
- `/tech-lead setup` refuses to touch `reviewer.tools` when `bash`, `edit`, or `write` are already there. Remove them yourself if you want the read-only list.
- A reviewer pass needs a verifiable problem introduced by the change. Two consecutive failed rounds stop the loop and hand the decision to you.

## Documentation

| Doc | What's in it |
|---|---|
| [Native mode](docs/native-mode.md) | Routing rules, packaged agents, `git_review`, usage accounting, handoff modes, prompt-cache notes, every environment variable, compatibility surface. |
| [Lite mode](docs/lite-mode.md) | The frozen legacy tools, role locks, `BLOCKED:` convention, Lite limits. |
| [Install guide for agents](docs/install.md) | A self-contained install and configuration procedure. |
| [Orchestration evolution](docs/orchestration-evolution.md) | How the design went from Lite, to Native, to planning split out of Root. |
| [Subtraction plan](docs/pi-planner-only-subtraction-plan.md) | The Lite rewrite and the mechanism ledger. |
| [CHANGELOG](CHANGELOG.md) | Released changes. |

## Development

```bash
npm ci
npm run typecheck
TMPDIR=/path/outside/repo npm test
```

`contract.test.mjs` checks event names, agent resolution, artifact paths, the request shape, and cost-RPC accounting through the installed `pi-subagents`' public exports (`PI_SUBAGENTS_DIR` overrides the location); it skips when `pi-subagents` is absent.

`TMPDIR=/path/outside/repo npm run test:release:isolated` installs the locked registry fixture (`pi-subagents` `0.90.0`, `pi-ai` `1.7.0`, `pi-coding-agent` `1.7.0`) in a fresh temporary directory, checks its export surface, runs `test:release`, and removes the directory afterwards.
