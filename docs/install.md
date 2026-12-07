# Installing and Configuring `pi-tech-lead`

This document gives AI coding agents and human operators step-by-step instructions to install and configure `pi-tech-lead` for **Pi Native mode**.

Raw URL for agent consumption:

```text
https://raw.githubusercontent.com/bioShaun/pi-tech-lead/main/docs/install.md
```

---

## Prerequisites

- **Pi host**: `1.7.0`
- **Node.js**: `>=22.19.0`
- **Upstream package**: `pi-subagents >=0.70 <1`

---

## Instructions for AI Agents

Follow these steps in order when the user asks you to install or configure `pi-tech-lead`:

### 1. Check Node.js and `pi-subagents`

- Verify `node -v` is `>=22.19.0`.
- Inspect `~/.pi/agent/settings.json` (and project `.pi/settings.json` if working in a project install) under `packages` to see if `pi-subagents` is already installed.
- If `pi-subagents` is missing, install it first:

```bash
pi install npm:pi-subagents
```

### 2. Install or Update `pi-tech-lead`

- For a standard user-level install (or to update an existing install):

```bash
pi install https://github.com/bioShaun/pi-tech-lead
```

- Only pass `-l` (`pi install https://github.com/bioShaun/pi-tech-lead -l`) if the user explicitly asks for a project-local installation, or pass a local checkout path if they are developing locally.
- Note: Pi runs `pi install` and `pi update` with `--ignore-scripts`, so configuration must be checked and applied explicitly in the steps below.

### 3. Locate the Installed Package and Run `--check`

- Find the installed `pi-tech-lead` directory:
  - User-level git installs live at `~/.pi/agent/git/github.com/bioShaun/pi-tech-lead`.
  - If installed from a custom path or project `-l` install, resolve the matching entry from `~/.pi/agent/settings.json` or `.pi/settings.json` (`packages`).
- Run the read-only configuration check first:

```bash
node <installed-dir>/scripts/setup-native.mjs --check
```

Note what is already configured vs missing (`reviewer-git.ts`, read-only `reviewer.tools`, `architect` override, `pi-subagents`). Note that `architect` and `planner-validator` are already auto-discovered by `pi-subagents` via the package's `./agents` directory, so `architect` still runs without a `subagents.agentOverrides.architect` entry (falling back to `subagents.defaultModel` or Root's model), whereas `reviewer-git.ts` and `git_review` require explicit entries in `~/.pi/agent/settings.json`.

### 4. Inspect Available Models and Ask the User Before Setting Overrides

- Read `~/.pi/agent/settings.json` (e.g., `defaultProvider`, `defaultModel`, `subagents.defaultModel`, existing `subagents.agentOverrides`) and `~/.pi/agent/models.json` if present to list **actually configured `provider/model` IDs**.
- **Never invent or guess model IDs.** Only suggest models actually present in the user's configuration.
- Explain the Native role split and propose suitable mappings from their available models, asking the user to confirm before writing any model overrides:
  - **Root** (session default model): mid-tier orchestrator (splits tasks, dispatches children, inspects diffs and check results).
  - **`architect`** (packaged read-only planner, `./agents/architect.md`): strongest reasoning/planning model for design contracts on demand (`thinking: "high"` recommended).
  - **`worker`** (builtin implementer): cheap or mid-tier coding model (`thinking: "medium"`).
  - **`scout`** (builtin explorer): fast/cheap search and read model (`thinking: "low"`; optionally `"output": false` if context files are not wanted).
  - **`reviewer`** (builtin read-only verifier): mid-to-strong review model (`thinking: "high"`).

### 5. Apply Safe, Backed-Up Configuration

Run the idempotent setup script using the installed directory path (not a stale dev path):

- If the user confirmed an `architect` model:

```bash
node <installed-dir>/scripts/setup-native.mjs --architect-model <provider/model>
```

- If the user wants `architect` to use `subagents.defaultModel` / Root's fallback instead:

```bash
node <installed-dir>/scripts/setup-native.mjs
```

What `setup-native.mjs` does safely:
- Refuses to edit if `settings.json` has invalid JSON, malformed `subagents` structure, or forbidden write/shell tools (`bash`, `edit`, `write`) already inside `subagents.agentOverrides.reviewer.tools`.
- Creates a timestamped backup (`settings.json.bak.YYYYMMDD-HHMMSS`) when updating an existing `settings.json`, then atomically writes changes.
- Deduplicates/sets `<installed-dir>/reviewer-git.ts` in `subagents.agentOverrides.reviewer.subagentOnlyExtensions` and ensures read-only `reviewer.tools` includes `git_review` (`read, grep, find, ls, watchdog_diff, contact_supervisor, git_review`, or appends `git_review` to an existing read-only list). Never adds `bash`, `edit`, or `write` to `reviewer`.
- Optionally sets `subagents.agentOverrides.architect.model` (and `thinking: "high"` if unset).

After running `setup-native.mjs`, if the user approved models for `worker`, `scout`, `reviewer`, or other overrides in Step 4, update those specific fields under `subagents.agentOverrides` in `~/.pi/agent/settings.json` cleanly while preserving unrelated settings and keeping `reviewer` strictly read-only.

### 6. Re-Verify and Instruct Reload

Re-run the read-only check to confirm everything resolves cleanly:

```bash
node <installed-dir>/scripts/setup-native.mjs --check
```

Confirm exit code `0` (also optionally run `node <installed-dir>/scripts/check-reviewer-config.mjs` if `pi-subagents` is installed globally to verify the merged launch contract). Report:
1. The backup file path (if created).
2. The configured `reviewer-git.ts` path, `reviewer.tools`, and active `subagents.agentOverrides` models.
3. Ask the user to restart Pi or run `/reload` so `pi-subagents` and `pi-tech-lead` pick up the updated `settings.json`.

---

## Interactive Slash Command and CLI Reference

Inside an active Pi session in Native mode, the extension performs a read-only startup check once per session load and notifies if `reviewer-git.ts`, `git_review`, `pi-subagents`, or optional `architect.model` is missing or stale.

You can manage setup directly inside Pi:

- `/tech-lead setup --check` — Read-only status check.
- `/tech-lead setup` — Interactive guided setup (lets you pick or skip `architect.model` from registered models, backs up `settings.json`, and configures `reviewer`).
- `/tech-lead setup --architect-model <provider/model>` — Non-interactive setup with explicit `architect` model.

Or via the standalone CLI:

```bash
node <installed-dir>/scripts/setup-native.mjs --check
node <installed-dir>/scripts/setup-native.mjs --dry-run [--architect-model <provider/model>]
node <installed-dir>/scripts/setup-native.mjs [--architect-model <provider/model>] [--agent-dir <path>]
```
