# Planner-only

In Lite, Root spends the expensive tokens on planning and review; children do the bulk of the work on cheaper models. Children run **in-process** through pi-subagents structured delegation, so a cancelled or crashed Root ends them too (shell commands a child already spawned may still orphan). No task ledger is persisted between delegations; mode selection is session metadata.

Orchestration history (Lite → Native → planning split out of Root): `docs/orchestration-evolution.md`.

## Language

**Mode**:
One Root session's choice of Off, Native, or Lite delegation behavior.

**Off**:
The extension contributes no delegation instructions or active execution tools.

**Native**:
The default mode for fresh sessions: the role-routed instruction, with delegation and child lifecycle owned by pi-subagents, observational usage accounting (including a Native-only `belowEditor` per-role token and cost share widget plus `/tech-lead status` breakdown from pi-subagents' cost RPC), and shared context warnings and Root handoff. Plan contracts go to the packaged `architect` agent; no Lite delegation or Git tools or strict control behavior.

**Lite**:
Maintenance-frozen (bugfix-only) legacy mode, selectable via `/tech-lead lite`, `PI_PLANNER_ONLY_MODE=lite`, or legacy `PI_PLANNER_ONLY=1`: the extension's guided delegation interface, change summaries, optional strict behavior, and acceptance by Root. The Root/child/role contract below applies here.

**Root**:
The parent session. It plans, delegates, inspects the actual changes, and commits. It may do small tasks itself unless strict mode is on.
_Avoid_: orchestrator, planner service

**Root handoff**:
The transfer of unfinished work to a fresh Root session through a self-contained brief. The handoff tool also requires a short three-line progress account of user-visible results, remaining work and whether the next step advances the original goal; editor checkpoints show it in the notice. The source mode, model and known thinking level are preserved. A brief refused at scheduling is not retained; failed, uncertain or cancelled delivery retains it and its progress for manual retry, discard or replacement by a new brief and progress. User-initiated handoffs are submitted automatically even in confirm mode. In auto mode consecutive Root-initiated handoffs are capped (default 3, `PI_PLANNER_ONLY_HANDOFF_AUTO_LIMIT`): the delivery that would exceed the cap waits in the editor with a notice instead of submitting, and real user input or a user-initiated handoff resets the count. The brief separates user authorization from Root decisions; plugin-generated notices and wrappers grant no authorization, while user-submitted or confirmed content is not dismissed solely by its prefix. Authorization is attributed to the original request or user-specified document. In confirm and auto handoff modes, after a context warning, authorized work that advances the goal, including necessary prerequisites, is handed off unless all requested work is complete, the user explicitly asks to pause, or continuing genuinely needs a user decision; in Native mode, if subagents are still active when the threshold crosses, the context warning defers handoff until active children finish and emits one idle handoff reminder once idle. The next Root treats the brief as a continuity record with its uncertainties and verification boundaries, not as authority for Root decisions.

**Worker**:
A child that implements a task and ends with a short text report. Runs as the builtin `worker` agent.
_Avoid_: subagent (the launch mechanism, not the role)

**Explorer**:
A child that searches and reads code and returns compact findings. Runs as the builtin `scout` agent.

**Validator**:
A child that runs checks and reports each command with its exit code. Runs as the package `planner-validator` agent.

**Reviewer**:
A read-only child that inspects changes with no shell and no cwd lock, ending with a verdict. Runs as the builtin `reviewer` agent. Optional `base` inlines a clean committed `base...HEAD` diff (up to 32 KiB); larger committed ranges can use the optional `reviewer-git.ts` `git_review` extension when mounted via `subagentOnlyExtensions` (configurable via `/tech-lead setup` or `node scripts/setup-native.mjs`).

**Architect**:
A read-only child in Native mode that explores in fresh context and drafts or revises a citable plan contract without editing files or running shell commands. Runs as the package `architect` agent (`agents/architect.md`, with a `toolBudget` guardrail of `soft: 25, hard: 35`, scoped exploration rather than repo-wide scanning, and incremental R1/R2 revisions); the builtin `oracle` agent remains available separately as a fork-context decision-consistency advisor.

**Delegation**:
One `delegate` call: one request, one terminal (or a stop Root could not confirm). Root judges it by the Git summary and check output, not by the child's own claims. Rework is a new delegation carrying the previous report and the fixes.
_Avoid_: task, execution (legacy ledger terms)

## Decisions

- In Lite, children return plain text; there is no structured report contract (legacy ADR-0001–0007, 0009 and 0010 are superseded; 0008 keeps only its ten-minute default; the legacy heavy-worker envelope is not revived).
- The default wall-clock limit is ten minutes (`PI_PLANNER_ONLY_TIMEOUT_MS`), but individual delegations can supply an optional `timeoutSeconds` (1..86400, e.g. 120s for short tasks, 900s for complex implementations) overriding `timeoutMs` for that single run without changing the global default or subsequent calls; other token and cancel limits remain intact; the host enforces `timeoutMs`, while the plugin cancels on the token cap.
- Per-role in-memory diagnostics in `PlannerSession` track delegation calls, completed runtime terminals, timed_out runs, incomplete runs, refused calls, and known cumulative `durationMs` (including concurrent overlapping child time, not total wall time) for the current session only; reset on new sessions and not persisted across reload.
- worker and validator hold their repository exclusively until they end; explorers share a repository (any number of them) but never run alongside a worker or validator; reviewer holds no cwd lock; an unconfirmed stop keeps the hold until the late terminal.
- Explorers' read-only posture is enforced by their task text, not by tools or the lock; see ADR 0012.
- The host enforces the wall-clock limit (`timeoutMs`); the plugin cancels on the reported token cap. Neither is a hard budget.
- Child models are operator configuration (`subagents.agentOverrides`), never tool parameters.
- Children run with the intercom bridge off and cannot ask Root mid-run, so each task must be self-contained.
