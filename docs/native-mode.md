# Native mode reference

Native is the default mode and the mode to maintain. Lite is frozen and will be removed in 1.0. Child execution and lifecycle stay with `pi-subagents`; this extension adds a routing rule set, a packaged `architect`, an optional read-only `git_review` extension for `reviewer`, usage visibility, and handoff.

## Routing rules

Root follows these rules; they are the whole behavioural surface of the extension.

**Do it yourself** only when all of these hold: you already have the context, the remaining change is explicit and local, and no further investigation, test design, or independent review is needed. Writing a new script or changing decision criteria does **not** count as local.

**Otherwise route by role — on demand, not as a fixed pipeline:**

- `scout` first when source locations are unknown. Its output is context only and must not widen scope. Run it before `architect` so the planner never scans the repository.
- `architect` only when later work needs a citable plan contract: locking a public interface, data/permission or module boundaries, a design fork that changes those or how they are verified, or a long task that needs recorded steps and acceptance criteria. Root does not write the first draft of that plan. A plan is context, not scope.
- `worker` for implementation. Root writes a short Approach in the task package; this is the default path, not the exception.
- `reviewer` before implementing a high-risk plan (public interfaces, data/billing/permissions, deleting code or tests), and after any change to concurrency behaviour, lock protocols, or persistent-state consistency. Self-review and passing tests do not substitute.

**Stop-loss.** Two consecutive failed review rounds on the same plan or implementation, or a fix that needs unplanned persistence, a new protocol, or hardening outside the Non-Goals, stops the loop and goes to the user.

**Verdict criteria.** A reviewer pass requires a verifiable problem introduced by this change that violates a requirement, a test, or an explicit invariant. Everything else is a note for Root to accept or defer.

**Worker friction.** A worker that fails verification twice in a row, hits an interface mismatch, or meets an unsettled design choice hands back to Root in plain text and stops. It does not change the criteria itself.

**Progress.** While a worker runs on a long task, it reports progress against the plan to Root. Progress does not go to `architect` and does not trigger planning.

## Packaged agents

`pi-subagents` auto-discovers `./agents/architect.md` and `./agents/planner-validator.md`.

`architect` is read-only: no file edits, no shell. It carries a `toolBudget` guardrail of `soft: 25, hard: 35`, explores within scope rather than scanning the repository, and revises incrementally (R1/R2) instead of rewriting a plan from scratch.

Without an explicit model override, `architect` falls back to `subagents.defaultModel`, then to Root's model.

## `reviewer-git.ts` and `git_review`

`reviewer-git.ts` is deliberately **not** mounted globally through `pi.extensions`. `/tech-lead setup` writes it into `subagents.agentOverrides.reviewer.subagentOnlyExtensions` together with a read-only tool list:

```text
read, grep, find, ls, watchdog_diff, contact_supervisor, git_review
```

That lets `reviewer` page through `log` / `diff` / `show` read-only over large committed ranges. Setup refuses to touch `reviewer.tools` if `bash`, `edit`, or `write` are already present, backs up `settings.json` first, and writes atomically.

It is not a sandbox: it trusts local Git configuration and only hardens the `git_review` execution path.

`scripts/check-reviewer-config.mjs` verifies the merged launch contract when `pi-subagents` is installed globally.

## Usage accounting

The status line shows:

```text
root <tok> $<cost> · child ≥<tok> ≥$<cost> · ctx <tok>
```

Child figures are a recorded **lower bound** taken from `pi-subagents`' cost v1 RPC; when the RPC is unavailable the field shows `unavailable`. Missing or incomplete workflow receipts can omit usage.

When resolved child usage exists, a single-line `belowEditor` widget renders two colour-coded bars (`%tok` and `%$`) with per-role shares. `/tech-lead status` prints the per-role lower bounds as text.

## Context warnings and handoff

When Root's context crosses `PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS` (default `150000`), the extension warns Root to delegate or hand off.

In `confirm` and `auto` handoff modes the warning is busy-aware: if subagents are still active it tells Root **not** to call `handoff` yet, and emits one idle reminder once the running children finish.

`handoff({brief, progress, mainline?, cwd?})` requires a `progress` field of 1–600 characters covering user-visible results, remaining work, and whether the next step still advances the original goal. The brief must be self-contained and at least 200 characters.

**Task mainline.** When the branch has no mainline (including older sessions), supply `mainline: { goal: "Preserve the user's objective across session changes", document: ".scratch/handoff/README.md" }`. Use a one-line goal (1–600 characters); omit `document` for short tasks. For longer work, reference the existing task Markdown file. The plugin carries the path verbatim. The next Root should read it before continuing, report an unavailable file and avoid guessing acceptance criteria. The summary grants no additional authorization.

Later calls can omit `mainline`. Native rejects changes through the tool. Ordinary messages, the auto limit, and `handoff drop` leave the branch's goal intact. `/tech-lead status` and `/tech-lead mainline` show it. While idle with no pending delivery, use `/tech-lead mainline set <goal> [--doc <path.md>]` to replace both fields or `/tech-lead mainline clear` before starting a different task. Changing the goal invalidates a refused call's retry reference. `/tech-lead handoff [goal]` supplies next-step guidance only.

Handoff modes:

| Mode | Behaviour |
|---|---|
| `off` | Root only hands off when the user asks |
| `confirm` | Root prepares a brief into the editor for the user to submit |
| `auto` | The brief is submitted automatically, up to `PI_PLANNER_ONLY_HANDOFF_AUTO_LIMIT` consecutive Root-initiated handoffs (default `3`) |

A scheduling refusal leaves no queued brief. After a Native busy or unknown refusal, `/tech-lead handoff-retry` looks up the original tool call on the active branch using an in-memory reference. Check that the old brief is still current first: this explicit user command rechecks activity and submits automatically, including in confirm mode. A new user message, reset, reload, drop or replacement invalidates the reference. Failed, uncertain, or cancelled delivery keeps the brief and its progress for manual retry (`handoff`), discard (`handoff drop`), or replacement by a new brief.

The source mode, model, and known thinking level are carried into the new session. Native handoff checks `pi-subagents` status at scheduling and again immediately before session replacement — best effort, not an atomic barrier. A user-initiated `/new` is unaffected.

## Root prompt cache while waiting for children

While Root waits asynchronously for children, its prompt cache can expire. In local measurements, every Anthropic Claude Root turn awakened by a child notification after at least 5 minutes was a cold start that rewrote the whole prefix. Models on an OpenAI responses-type provider mostly kept cache hits after 5–60 minutes. The Claude sample was small.

`PI_CACHE_RETENTION=long` is a pi process environment variable, not a setting of this extension. It extends Anthropic retention to 1 hour (24 hours for direct OpenAI), but Anthropic cache writes rise from 1.25x to 2x the base price. Children launched from that environment usually inherit it.

It may pay off when Root runs on Claude and often waits more than 5 minutes for children. When turns are consecutive and closely spaced it raises total cache cost. It is not enabled by default.

From a checkout, `python3 bench/root_cache.py <sessions-dir>` reports cache hit rates and cold starts by provider for your own sessions (`bench/` is not part of the installed package).

## Startup check

Once per extension load on a Native UI session start, the extension reads `~/.pi/agent/settings.json` **read-only** and notifies if `reviewer-git.ts`, `git_review`, `pi-subagents`, or an optional `architect.model` needs attention. It never modifies settings on a normal start.

Child processes (`PI_SUBAGENT_CHILD=1`) never load this extension.

## Environment variables

`PI_PLANNER_ONLY_MODE=lite` and legacy `PI_PLANNER_ONLY=1` still select Lite for a fresh session. Lite is frozen and will be removed in 1.0; it is not a mode to maintain or extend.

| Variable | Effect |
|---|---|
| `PI_PLANNER_ONLY_MODE=off\|native\|lite` | Highest-priority mode selector for fresh sessions; an unknown non-empty value fails closed to `off`. `lite` is frozen and will be removed in 1.0. |
| `PI_PLANNER_ONLY=1` / `0` | Legacy live Lite/off override when `PI_PLANNER_ONLY_MODE` is unset. `1` selects frozen Lite, which will be removed in 1.0. |
| `PI_PLANNER_ONLY_HANDOFF=off\|confirm\|auto` | Overrides the persisted handoff mode |
| `PI_PLANNER_ONLY_HANDOFF_AUTO_LIMIT` | Consecutive Root-initiated auto handoffs before pausing in the editor (default `3`) |
| `PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS` | Root context threshold for status heat and the delegation/handoff warning (default `150000`) |

Fresh-session mode priority:

1. Non-empty `PI_PLANNER_ONLY_MODE`
2. Legacy `PI_PLANNER_ONLY`
3. Saved `~/.pi/agent/planner-only.mode`
4. Legacy `~/.pi/agent/planner-only.off` marker
5. Default: `native`

The selected mode is stored in the session branch: `/reload` and `/resume` preserve it, `/new` re-evaluates the list above. Mode selection never switches models.

## Command surface

`/tech-lead lite` and `/tech-lead on` still select Lite. Lite is frozen and will be removed in 1.0.

| Command | Effect |
|---|---|
| `/tech-lead native` / `lite` | Save the preference for the **next fresh session**; does not switch the active session. `lite` is frozen and will be removed in 1.0. |
| `/tech-lead on` / `off` | Legacy immediate Lite/off switch; refused while a Lite child or cwd lock is active. `on` selects frozen Lite, which will be removed in 1.0. |
| `/tech-lead status` | Effective mode, next fresh-session mode, saved preference, handoff mode and chain length, session totals, per-role shares |
| `/tech-lead setup [--check \| --architect-model <provider/model>]` | Inspect, or back up and idempotently configure `reviewer` and `architect` |
| `/tech-lead handoff [goal]` | Ask Root to write a brief and hand off (auto-submits even in `confirm` mode) |
| `/tech-lead handoff drop` | Discard a retained brief |
| `/tech-lead handoff-status` | Query Native subagent activity (`idle` / `busy` / `unknown`) without submitting a brief |
| `/tech-lead handoff-mode [off\|confirm\|auto]` | View or persist the handoff mode |

The standalone CLI mirrors setup:

```bash
node <installed-dir>/scripts/setup-native.mjs --check
node <installed-dir>/scripts/setup-native.mjs --dry-run [--architect-model <provider/model>]
node <installed-dir>/scripts/setup-native.mjs [--architect-model <provider/model>] [--agent-dir <path>]
```

## Compatibility surface

These identifiers keep the `planner-only` name so existing sessions and installs keep working:

- environment variables `PI_PLANNER_ONLY_*`
- preference files `~/.pi/agent/planner-only.mode`, `planner-only.off`, `planner-only.handoff`
- session entry types `planner-only-mode`, `planner-only-context`, `planner-only-handoff`, `planner-only-handoff-chain`
- the `[planner-only handoff]` message prefix used to detect an inherited handoff
