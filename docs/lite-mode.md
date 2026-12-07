# Lite mode reference (maintenance-frozen)

Lite is the older guided-delegation mode. It is frozen: bugfixes only, no new features. New sessions default to Native — see [Native mode reference](native-mode.md).

Select it with `/tech-lead lite` (next fresh session), `PI_PLANNER_ONLY_MODE=lite`, or the legacy `PI_PLANNER_ONLY=1`.

## What changes from Native

| | Native | Lite |
|---|---|---|
| Child execution | `pi-subagents` owns it | This extension's `delegate` tool |
| `pi-subagents` Root tools | Stay active | Hidden |
| Routing policy | Root prompt rules | Root prompt rules + tool contract |
| Git tools for Root | `pi-subagents`' own | `git_audit`, `git_commit` |
| Usage | Observational, from the cost RPC | Per-role in-memory counters |
| Root tool blocking | Never | Optional (`PI_PLANNER_ONLY_STRICT=1`) |

## Tools

| Tool | Purpose |
|---|---|
| `delegate({role, task, cwd?, timeoutSeconds?, base?})` | Run one child synchronously; returns its text summary, host status, model and usage, and a Git change summary. |
| `git_audit({operation, base?, path?, maxEntries?, cwd?})` | Read-only `status` / `diff-stat` / `diff` / `log` with fixed argv. |
| `git_commit({message, paths?, cwd?})` | Stage and commit accepted work. Never pushes. |
| `handoff({brief, progress, cwd?})` | Hand unfinished work to a fresh Root session. Same contract as Native. |

## Roles and cwd locks

| `delegate` role | Runs as | Lock |
|---|---|---|
| `worker` | builtin `worker` | Exclusive on the cwd |
| `explorer` | builtin `scout` | Shared with other explorers |
| `validator` | packaged `planner-validator` | Exclusive on the cwd |
| `reviewer` | builtin `reviewer` | None, read-only |

A worker or validator holds its repository until it ends; an unconfirmed stop keeps the hold until the late terminal arrives. Explorers never run alongside a worker or validator. Explorer read-only posture is enforced by the task text, not by tools or the lock ([ADR 0012](adr/0012-explorer-read-only-is-prompt-enforced.md)).

## `base` and `timeoutSeconds`

- `base` is valid for `reviewer` only. It inlines a clean committed `base...HEAD` diff of up to 32 KiB into the task. Larger ranges should use `reviewer-git.ts`'s `git_review` instead (see [Native mode](native-mode.md#reviewer-gitts-and-git_review)).
- `timeoutSeconds` (`1..86400`) overrides `PI_PLANNER_ONLY_TIMEOUT_MS` for that one call. Other token and cancel limits are unchanged.

## Boundary rules

- A worker that hits a scope or interface conflict does not guess and does not revert its edits: it begins its report with `BLOCKED:` plus what is done, what is missing, and the evidence.
- Root refuses `/new`, `/resume`, forks, and tree navigation while a Lite child or an unconfirmed stop holds a cwd lock.
- Children return plain text. There is no structured report contract and no persisted task ledger; rework is a new delegation carrying the previous report.

## Environment variables

| Variable | Effect | Default |
|---|---|---|
| `PI_PLANNER_ONLY_STRICT=1` | Blocks Root's own `edit`, `write`, and `bash` by tool name. Not a security boundary against other extensions. | off |
| `PI_PLANNER_ONLY_TIMEOUT_MS` | Child wall-clock timeout in ms. | `600000` |
| `PI_PLANNER_ONLY_MAX_TOKENS` | Cumulative child input+output token cap before cancel (excludes cache reads). | `1500000` |
| `PI_PLANNER_ONLY_START_TIMEOUT_MS` | Child startup timeout in ms. | `30000` |
| `PI_PLANNER_ONLY_CANCEL_GRACE_MS` | Cancel acknowledgement grace window in ms. | `5000` |

The host enforces `timeoutMs`; this extension cancels on the reported token cap. Neither is a hard budget.

## History

The `0.2–0.8` full-audit orchestration (`TaskSpec` / `WorkerReport`, ledger, closeout, verdict tools) is preserved at tag `legacy-full-audit`. See [Orchestration evolution](orchestration-evolution.md) and the [subtraction plan and mechanism ledger](pi-planner-only-subtraction-plan.md).
