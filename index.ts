/**
 * pi-tech-lead: Native (default) adds a neutral delegation instruction; Lite
 * (maintenance-frozen) supplies four tools, a short prompt, optional strict mode,
 * and a cost line. Mode preferences and session selection persist; delegated
 * tasks have no ledger.
 */
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { randomUUID } from "node:crypto";
import { runtimeSource } from "./runtime-source.ts";
import { Type } from "typebox";
import type { ExtensionAPI, ExtensionCommandContext, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { AGENT_DIR, DEFAULT_LIMITS, loadConfig } from "./config.ts";
import type { DelegationLimits, PlannerMode } from "./config.ts";
import { ROLES, createCwdLocks, formatTimeoutLimit, runDelegation } from "./delegate.ts";
import type { DelegationParams, Role } from "./delegate.ts";
import { formatSeconds, formatTokens } from "./format.ts";
import { createHostAdapter, rootUsageOf } from "./host.ts";
import type { HostAdapter } from "./host.ts";
import { heatColor } from "./status-color.ts";
import type { HostColor } from "./status-color.ts";
import { ROLE_WIDGET_KEY, formatNativeRoleStatusBlock, parseNativeCostReply, renderNativeRoleWidgetLine } from "./native-role-bar.ts";
import type { NativeChildSnapshot } from "./native-role-bar.ts";
export { rootUsageOf } from "./host.ts";
import { GIT_AUDIT_OPERATIONS, gitCommit, runGitAudit } from "./git.ts";
import type { GitAuditRequest, GitRunner } from "./git.ts";
import { loadArtifactDir } from "./subagent-artifacts.ts";
import { applyNativeSetup, collectModelCandidates, formatSetupCheckReport, formatStartupNotice, inspectNativeSetup } from "./native-setup.ts";
import { HANDOFF_CHAIN_ENTRY, MODE_ENTRY, RootHandoff, handoffMode, handoffModeSetting } from "./handoff.ts";
import type { NativeActivity, TaskMainline } from "./handoff.ts";
export { HANDOFF_PREFERENCE, handoffMode, formatStatusLines } from "./handoff.ts";

export const OFF_MARKER = join(AGENT_DIR, "planner-only.off");
export const MODE_PREFERENCE = join(AGENT_DIR, "planner-only.mode");
export const NATIVE_PROMPT = "实现和跑测试优先交给子代理，自己负责拆分、检查 git diff 与测试结果。若你已掌握相关上下文，剩余修改与必要验证都明确、局部，且无需进一步调查、设计测试或独立复核，可直接完成修改与验证；新写脚本或改判定口径不算局部，否则继续委派。每次委派只交付一项可单独验收的成果，例如一个新模块或命令连同其测试；同一成果中共用一次验收或昂贵读取的步骤合并，互不依赖且可分别验收的成果分开委派。按审查意见修复时，需共同维护同一状态一致性或锁协议的修复优先合并；需等新事实或用户决定的项后派。改变并发行为、锁协议或持久化状态一致性的交付及其修复，检查 diff 与测试后先经独立 reviewer 审查，通过后再开展依赖这些改动的后续工作；自查与测试不能代替该审查。派 reviewer 前写明待审范围、依据、Non-Goals（有方案给原文路径）和判据：仅本次改动引入且违反需求、测试或明确不变量的可查证问题判不过，其余列备注由你取舍；工具取不到的 diff 或依据先导出给路径。复审只审修复项；实现审未过就修代码，不重审方案。拆分优先推进端到端用户可见的最小纵切，未接入主链路前不过度打磨叶子或外围加固。同一方案或实现连续 2 轮审查未过，或修复需计划外持久化、新协议或超出 Non-Goals 的加固时，停止自转交用户裁决；超出 Non-Goals 的建议可拒绝或后置。不能直做时按角色分流，不要一律先规划：找位置或补上下文派 scout（产出只作上下文，不扩大范围）；派 architect 前缺源码定位先派 scout 收集清单，避免让 architect 扫库；需要可被后续引用的方案契约（锁定公共接口、数据/权限或模块边界，或设计分叉会改这些及验证方式，或长任务/多轮交接需留下步骤与验收标准）才派 architect 写方案，此时首份方案不由你自写，方案只作上下文、不扩大范围，实施须另派 worker 并写明范围；其余实现派 worker，由 Root 在任务包写短 Approach，这是标配。跨模块指要重新划边界或写契约，非改动文件数大于 2。实现路径差异由 Root 决定，不必派 architect。不要因新任务、目标变化或既有方案卡住就自动进入规划。高风险方案（公共接口、数据/计费/权限、删除代码或测试）先经 reviewer 审方案再实施。worker 遇到验证连续失败两次、接口与预期不符、或计划未敲定的设计选择时，用纯文本交回 Root 并停止，不得自行改口径或直接交用户；由 Root 决定是否派 architect 修计划，仅在 Root 也判不了时交用户。长任务或用户在 worker 工作时再发言，向 Root 汇报相对计划的进度，由 Root 决定结案、继续或触发规划；进度不交 architect，也不因此自动规划。";
const STATUS_KEY = "planner-only";
const GIT_TIMEOUT_MS = 30_000;
export const MAX_COMMIT_MESSAGE_CHARS = 2_000;
const PLUGIN_TOOLS = ["delegate", "git_audit", "git_commit", "handoff"] as const;
const STRICT_BLOCKED_TOOLS = new Set(["edit", "write", "bash"]);
/** pi-subagents' own Root-facing tools; hidden while tech-lead is enabled. */
export const HIDDEN_HOST_TOOLS = ["subagents_enable", "subagent"] as const;
const HIDDEN_HOST_TOOL_SET = new Set<string>(HIDDEN_HOST_TOOLS);

const REPO_CWD_DESCRIPTION = "Repository to run in (absolute or relative to the session cwd). Defaults to the session cwd.";
const resolveCwd = (ctx: { cwd: string }, cwd: string | undefined) => (cwd ? resolve(ctx.cwd, cwd) : ctx.cwd);

function preference(): PlannerMode | undefined {
	try {
		const value = readFileSync(MODE_PREFERENCE, "utf8").trim();
		return value === "off" || value === "native" || value === "lite" ? value : undefined;
	} catch { return undefined; }
}

/** Explicit mode, legacy flag, persisted preference, legacy marker, default ("native"). */
export function initialMode(env: NodeJS.ProcessEnv = process.env): PlannerMode {
	const config = loadConfig(env);
	return config.mode ?? (config.enabled === undefined ? undefined : config.enabled ? "lite" : "off")
		?? preference() ?? (existsSync(OFF_MARKER) ? "off" : "native");
}

function isStrict(env: NodeJS.ProcessEnv = process.env): boolean {
	return loadConfig(env).strict;
}

export function plannerPrompt(strict: boolean, limits: DelegationLimits = DEFAULT_LIMITS): string {
	return [
		"[PLANNER-ONLY]",
		"You plan and review; children do most work via `delegate`.",
		strict
			? "- Strict mode: no edit, write, or bash; delegate implementation to \"worker\", checks to \"validator\"."
			: "- Do small things yourself (about ≤2 files or ≤10 minutes); send larger implementation straight to \"worker\".",
		"- Roles: \"explorer\" for reading-heavy logs/transcripts, findings only; \"validator\" runs checks and writes nothing; \"reviewer\" has no shell; review uncommitted changes before git_commit.",
		"- Children see only `task` and cannot ask mid-run. Decide scope, public interfaces, cross-module approach, and data flow first. Send an explorer first only when unknown facts could change those decisions or the split; local search, adjacent code, and tests stay with the executor.",
		"- Batch independent, lock-compatible tasks; role combinations are in the delegate description.",
		"- One delegation = one deliverable checkable on its own; fold setup in; merge edits sharing a check.",
		`- A child has ${formatTimeoutLimit(limits.timeoutMs)}. Do not delegate work that needs longer; split it.`,
		"- For another repository, pass `cwd` to delegate, git_audit, and git_commit.",
		"- Check diffs and output before accepting. Before reverting or reporting a child's change, check it against your task: yours or its own?",
		"- If a child fails, times out, or reports BLOCKED, first decide why, then delegate a corrected task (add context, settle the interface, split only if too big) with its report or last tool results (a timed-out child returns them) before doing the work yourself.",
		"- After accepting, commit with git_commit: pass paths when the work tree has unrelated changes.",
	].join("\n");
}

export interface RoleStats {
	calls: number;
	completed: number;
	timed_out: number;
	otherFailed: number;
	refused: number;
	durationMs: number;
	durationMissing: number;
}

const emptyRoleStats = (): Record<Role, RoleStats> => ({
	worker: { calls: 0, completed: 0, timed_out: 0, otherFailed: 0, refused: 0, durationMs: 0, durationMissing: 0 },
	explorer: { calls: 0, completed: 0, timed_out: 0, otherFailed: 0, refused: 0, durationMs: 0, durationMissing: 0 },
	validator: { calls: 0, completed: 0, timed_out: 0, otherFailed: 0, refused: 0, durationMs: 0, durationMissing: 0 },
	reviewer: { calls: 0, completed: 0, timed_out: 0, otherFailed: 0, refused: 0, durationMs: 0, durationMissing: 0 },
});

interface CostTotals {
	rootTokens: number;
	rootCost: number;
	childTokens: number;
	childCost: number;
	children: number;
	/** children whose run did not complete (timed out, failed, stopped). */
	failed: number;
}

const emptyTotals = (): CostTotals => ({ rootTokens: 0, rootCost: 0, childTokens: 0, childCost: 0, children: 0, failed: 0 });

/**
 * `root 4.17M $3.854 · children(3, 1 failed) 2.82M $0.103 · root share 60% tok · 97% $`
 * Tokens include cache reads on both sides, so the two shares are comparable.
 */
export function formatTotals(t: CostTotals): string {
	const pct = (part: number, whole: number) => `${Math.round((part / whole) * 100)}%`;
	const tokenTotal = t.rootTokens + t.childTokens;
	const costTotal = t.rootCost + t.childCost;
	const shares = [
		tokenTotal > 0 ? `${pct(t.rootTokens, tokenTotal)} tok` : "",
		costTotal > 0 ? `${pct(t.rootCost, costTotal)} $` : "",
	].filter(Boolean);
	const share = t.children > 0 && shares.length ? ` · root share ${shares.join(" · ")}` : "";
	const kids = t.failed > 0 ? `children(${t.children}, ${t.failed} failed)` : `children(${t.children})`;
	return `root ${formatTokens(t.rootTokens)} $${t.rootCost.toFixed(3)} · ${kids} ${formatTokens(t.childTokens)} $${t.childCost.toFixed(3)}${share}`;
}

export type ChildRunStatus = "completed" | "refused" | (string & {});

export interface ChildRunUsage {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
	cost: number;
}

function contextWarnThreshold(env: NodeJS.ProcessEnv = process.env): number {
	return loadConfig(env).contextWarnTokens;
}

/**
 * Root accounting, Mode and Delegation state. Conversation-scoped fields are cleared by `reset()`
 * on session start; the process-scoped ones (`locks`, `delegationsInFlight`,
 * `hidLoader`) outlive a session because they track children and host tools
 * that do too.
 */
export class PlannerSession {
	/** Per-cwd child locks: worker/validator exclusive, explorers shared (owned by the delegation engine). */
	readonly locks = createCwdLocks();
	delegationsInFlight = 0;
	/** Whether we hid pi-subagents' loader tool and must restore it on `off`. */
	hidLoader = false;
	/** Native restores only the host tools that Lite actually hid. */
	hiddenNativeTools = new Set<string>();
	mode: PlannerMode = initialMode();
	modeBound = false;
	modeSessionId: string | undefined;
	totals: CostTotals = emptyTotals();
	roleStats: Record<Role, RoleStats> = emptyRoleStats();
	rootContext: number | undefined;
	contextWarned = false;
	contextWarnedBusy = false;
	/** Token of the probe that currently owns the context-warning claim. */
	contextWarningOwner: object | undefined;
	contextBusyCheckInFlight = false;
	nativeChild: NativeChildSnapshot | undefined;
	nativeGeneration = 0;

	reset(): void {
		this.totals = emptyTotals();
		this.roleStats = emptyRoleStats();
		this.rootContext = undefined;
		this.contextWarned = false;
		this.contextWarnedBusy = false;
		this.contextWarningOwner = undefined;
		this.contextBusyCheckInFlight = false;
		this.nativeChild = undefined;
		this.nativeGeneration++;
	}

	async trackDelegation<T>(run: () => Promise<T>): Promise<T> {
		this.delegationsInFlight += 1;
		try {
			return await run();
		} finally {
			this.delegationsInFlight -= 1;
		}
	}

	recordRoleDelegation(role: Role, status: string, durationMs?: number): void {
		const stats = this.roleStats[role];
		if (!stats) return;
		stats.calls += 1;
		if (status === "refused") {
			stats.refused += 1;
			return;
		}
		if (status === "completed") {
			stats.completed += 1;
		} else if (status === "timed_out") {
			stats.timed_out += 1;
		} else {
			stats.otherFailed += 1;
		}
		if (typeof durationMs === "number" && Number.isFinite(durationMs) && durationMs >= 0) {
			stats.durationMs += durationMs;
		} else {
			stats.durationMissing += 1;
		}
	}

	/** Refusals never launched a child; everything else counts, with or without usage. */
	recordChildRun(status: ChildRunStatus, usage: ChildRunUsage | undefined): boolean {
		if (status === "refused") return false;
		this.totals.children += 1;
		if (status !== "completed") this.totals.failed += 1;
		if (usage) {
			this.totals.childTokens += usage.input + usage.output + usage.cacheRead + usage.cacheWrite;
			this.totals.childCost += usage.cost;
		}
		return true;
	}

	recordRootTurn(usage: { tokens: number; cost: number }, context: number): void {
		this.rootContext = context;
		if (context <= contextWarnThreshold()) {
			this.contextWarned = false;
			this.contextWarnedBusy = false;
			this.contextWarningOwner = undefined;
		}
		this.totals.rootTokens += usage.tokens;
		this.totals.rootCost += usage.cost;
	}

	/** True once per threshold crossing: the caller owns sending the warning (token in contextWarningOwner). */
	claimContextWarning(): boolean {
		if (this.contextWarned || !this.highContext) return false;
		this.contextWarned = true;
		this.contextWarningOwner = {};
		return true;
	}

	/** Release an abandoned claim so a later high-context turn can warn; a no-op if the claim was reset or re-claimed since. */
	releaseContextWarning(owner: object): void {
		if (this.contextWarningOwner !== owner) return;
		this.contextWarned = false;
		this.contextWarningOwner = undefined;
	}

	noteCompacted(): void {
		this.rootContext = undefined;
		this.contextWarned = false;
		this.contextWarnedBusy = false;
		this.contextWarningOwner = undefined;
		this.contextBusyCheckInFlight = false;
	}

	get highContext(): boolean {
		return this.rootContext !== undefined && this.rootContext > contextWarnThreshold();
	}
}

interface PlannerRuntime {
	pi: ExtensionAPI;
	git: GitRunner;
	host: HostAdapter;
	session: PlannerSession;
	handoff: RootHandoff;
	syncRoleWidget?: (ctx: ExtensionContext, mode: PlannerMode) => void;
}

function modeOf({ session }: Pick<PlannerRuntime, "session">): PlannerMode {
	// Preserve the old live PI_PLANNER_ONLY flag behavior; explicit MODE selects new sessions.
	const config = loadConfig();
	return config.mode === undefined && config.enabled !== undefined ? config.enabled ? "lite" : "off" : session.mode;
}

function busy(session: PlannerSession): boolean {
	return session.delegationsInFlight > 0 || session.locks.size > 0;
}

const BUSY_MODE_MESSAGE = "mode change refused: Lite delegation is still running or its cwd remains held";

function guardSessionBoundary(runtime: PlannerRuntime, ctx: ExtensionContext): { cancel: true } | undefined {
	if (!busy(runtime.session)) return;
	if (ctx.hasUI) ctx.ui.notify(BUSY_MODE_MESSAGE, "warning");
	return { cancel: true };
}

function sessionEntry(ctx: ExtensionContext): PlannerMode | undefined {
	const entries = ctx.sessionManager?.getBranch?.() ?? [];
	for (let i = entries.length - 1; i >= 0; i--) {
		const entry = entries[i];
		if (entry.type === "custom" && entry.customType === MODE_ENTRY) {
			const mode = (entry.data as { mode?: unknown } | undefined)?.mode;
			if (mode === "off" || mode === "native" || mode === "lite") return mode;
		}
	}
	return undefined;
}

function bindMode(runtime: PlannerRuntime, reason: string | undefined, ctx: ExtensionContext, transferMode?: PlannerMode): boolean {
	const { session, pi } = runtime;
	const recorded = sessionEntry(ctx);
	const sessionId = ctx.sessionManager?.getSessionId?.();
	const fresh = reason === "new" || (!recorded && (!session.modeBound || (!!sessionId && session.modeSessionId !== sessionId)));
	const selected = fresh ? transferMode ?? initialMode() : recorded ?? session.mode;
	if (selected !== modeOf(runtime) && busy(session)) return false;
	session.mode = selected;
	session.modeBound = true;
	session.modeSessionId = sessionId;
	if (selected === "native" && reason !== "tree") {
		pi.appendEntry?.("planner-only-runtime", { version: 1, source: runtimeSource });
	}
	if (fresh && typeof pi.appendEntry === "function") pi.appendEntry(MODE_ENTRY, { mode: selected });
	return true;
}

const textResult = <T>(text: string, details: T) => ({ content: [{ type: "text" as const, text }], details });
const refusal = (text: string) => textResult(text, { ok: false });

function statusTotals(session: PlannerSession): string {
	const ctx = session.rootContext && session.rootContext > 0 ? ` · ctx ${formatTokens(session.rootContext)}` : "";
	return `${formatTotals(session.totals)}${ctx}`;
}

function nativeTotals(session: PlannerSession): string {
	const child = session.nativeChild;
	const context = session.rootContext ? ` · ctx ${formatTokens(session.rootContext)}` : "";
	return `root ${formatTokens(session.totals.rootTokens)} $${session.totals.rootCost.toFixed(3)} · child ${child ? `≥${formatTokens(child.tokens)} ≥$${child.cost.toFixed(3)}` : "unavailable"}${context}`;
}

/** The theme surface the status line needs; `style` and `colors` exist only on pi >= 0.99. */
interface StatusTheme {
	fg: ExtensionContext["ui"]["theme"]["fg"];
	style?: unknown;
	colors?: unknown;
}

/** 0 at an empty context, 0.5 at half the warning threshold, 1 at the threshold and beyond. */
function contextHeat(session: PlannerSession): number {
	const threshold = contextWarnThreshold();
	if (!session.rootContext || session.rootContext <= 0 || threshold <= 0) return 0;
	return Math.min(session.rootContext / threshold, 1);
}

/**
 * Cool-to-hot status text: the theme accent at an empty context, the warning
 * color at half the threshold, the error color at the threshold. Hosts before
 * pi 0.99 have no theme `style`/`colors` and keep the plain warning/error tokens.
 */
function statusText(theme: StatusTheme, session: PlannerSession, mode: PlannerMode, label: string): string {
	if (mode === "off") return theme.fg("muted", label);
	const colors = theme.colors as Partial<Record<"accent" | "warning" | "error", HostColor>> | undefined;
	const style = theme.style;
	if (typeof style === "function" && colors?.accent && colors.warning && colors.error) {
		const fg = heatColor(contextHeat(session), colors.accent, colors.warning, colors.error);
		return (style as (text: string, options: { fg: HostColor }) => string).call(theme, label, { fg });
	}
	return theme.fg(session.highContext ? "error" : "warning", label);
}

function updateStatus(session: PlannerSession, ctx: ExtensionContext, mode: PlannerMode): void {
	if (!ctx.hasUI) return;
	const label = mode === "lite" ? `tech-lead${isStrict() ? " (strict)" : ""} · ${statusTotals(session)}` : mode === "native" ? `tech-lead: native · ${nativeTotals(session)}` : `tech-lead: ${mode}`;
	ctx.ui.setStatus(STATUS_KEY, statusText(ctx.ui.theme, session, mode, label));
}

/** Adds our tools and hides pi-subagents' loader while enabled; restores both when off. */
function syncTools(runtime: PlannerRuntime): void {
	const { pi, session } = runtime;
	const mode = modeOf(runtime);
	const active = pi.getActiveTools();
	const ours = new Set<string>(PLUGIN_TOOLS);
	let next: string[];
	if (mode === "lite") {
		for (const tool of HIDDEN_HOST_TOOLS) if (active.includes(tool)) session.hiddenNativeTools.add(tool);
		session.hidLoader ||= active.includes("subagents_enable");
		next = [...active, ...PLUGIN_TOOLS.filter((t) => !active.includes(t))]
			.filter((t) => !HIDDEN_HOST_TOOL_SET.has(t));
	} else {
		next = active.filter((t) => !ours.has(t) || (mode === "native" && t === "handoff"));
		if (mode === "native" && !next.includes("handoff")) next.push("handoff");
		const restore = mode === "native" ? session.hiddenNativeTools : session.hidLoader ? new Set(["subagents_enable"]) : new Set<string>();
		for (const tool of restore) if (!next.includes(tool)) next.push(tool);
		session.hidLoader = false;
		if (mode === "native") session.hiddenNativeTools.clear();
	}
	if (next.length !== active.length || next.some((t, i) => t !== active[i])) pi.setActiveTools(next);
}

function sendContextWarning(runtime: PlannerRuntime, ctx: ExtensionContext, tokens: number, activity: "idle" | "busy"): void {
	const { host } = runtime;
	const task = modeOf(runtime) === "native" ? `\n${runtime.handoff.mainlineStatus(ctx)} (continuity only; grants no authorization)` : "";
	const mode = handoffMode();
	const continuation = "Finish the current bounded operation. Report progress against the user's goal and stop only if all work requested by the user is complete, the user explicitly asked to pause, or continuing genuinely requires a user decision. Otherwise hand off authorized work that still advances the goal, including necessary prerequisites: prepare a complete handoff brief with the handoff tool. If infrastructure work dominates, say so honestly in progress; that alone is not a reason to stop.";
	const advice = mode === "off"
		? "At a task boundary, suggest the user run /tech-lead handoff for a fresh session from a brief, or use /compact with what to keep if the context is mostly stale exploration. This is advisory; do not initiate a handoff."
		: activity === "busy"
			? "Background activity has not been confirmed idle — do NOT call the handoff tool yet. Wait for subagents to finish and inspect their results, then hand off authorized remaining work with the handoff tool."
			: mode === "confirm"
				? `${continuation} The fresh session opens with the brief in the editor for the user to submit. Do not fabricate a brief or force a session replacement.`
				: `${continuation} Auto mode submits it in a fresh session automatically. Do not fabricate a brief or force a session replacement.`;
	host.sendMessage({
		customType: "planner-only-context",
		content: `[tech-lead extension notice, not a user message] Root context is about ${formatTokens(tokens)} tokens (warning threshold ${formatTokens(contextWarnThreshold())}); every turn re-reads it. From now on delegate reading-heavy and multi-file work. ${advice}${task}`,
		display: true,
	}, { deliverAs: "steer" });
}

async function checkNativeBusyContextCleared(runtime: PlannerRuntime, ctx: ExtensionContext): Promise<void> {
	const { session } = runtime;
	if (modeOf(runtime) !== "native" || handoffMode() === "off" || !session.contextWarnedBusy || !session.highContext || session.contextBusyCheckInFlight) return;
	const generation = session.nativeGeneration;
	const sessionId = ctx.sessionManager?.getSessionId?.();
	session.contextBusyCheckInFlight = true;
	let activity: NativeActivity;
	try {
		activity = await runtime.handoff.nativeActivity(100);
	} finally {
		if (session.nativeGeneration === generation) session.contextBusyCheckInFlight = false;
	}
	if (
		modeOf(runtime) !== "native" ||
		handoffMode() === "off" ||
		session.nativeGeneration !== generation ||
		ctx.sessionManager?.getSessionId?.() !== sessionId ||
		!session.contextWarnedBusy ||
		!session.highContext
	) return;
	if (activity === "idle") {
		session.contextWarnedBusy = false;
		sendContextWarning(runtime, ctx, session.rootContext ?? contextWarnThreshold(), "idle");
	}
}

async function executeDelegate(
	runtime: PlannerRuntime,
	params: DelegationParams,
	signal: AbortSignal | undefined,
	onUpdate: ((text: string) => void) | undefined,
	ctx: ExtensionContext,
) {
	if (modeOf(runtime) !== "lite") return refusal("Delegate unavailable: tech-lead Lite mode is inactive.");
	const { git, session, host } = runtime;
	const outcome = await session.trackDelegation(() => runDelegation(
		{
			events: host.events,
			git,
			ownerRunId: host.sessionId(ctx),
			limits: loadConfig().limits,
			locks: session.locks,
			sessionFile: host.sessionFile(ctx),
			artifactDir: loadArtifactDir(),
		},
		{ ...params, cwd: resolveCwd(ctx, params.cwd) },
		signal,
		(text) => onUpdate?.(text),
	));
	const { usage, status, role } = outcome.details;
	session.recordRoleDelegation(role, status, usage?.durationMs);
	if (session.recordChildRun(status, usage)) updateStatus(session, ctx, modeOf(runtime));
	return textResult(outcome.text, outcome.details);
}

async function executeGitAudit(runtime: PlannerRuntime, params: GitAuditRequest & { cwd?: string }, ctx: ExtensionContext) {
	if (modeOf(runtime) !== "lite") return refusal("Git audit unavailable: tech-lead Lite mode is inactive.");
	const { git } = runtime;
	const { cwd, ...request } = params;
	// Models often send optional fields as ""; treat an empty path as "no path filter".
	if (request.path === "") delete request.path;
	const outcome = await runGitAudit(git, request, resolveCwd(ctx, cwd));
	return textResult(outcome.text, { ok: outcome.ok });
}

async function executeGitCommit(runtime: PlannerRuntime, params: { message: string; paths?: string[]; cwd?: string }, ctx: ExtensionContext) {
	if (modeOf(runtime) !== "lite") return refusal("Git commit unavailable: tech-lead Lite mode is inactive.");
	const { git } = runtime;
	const outcome = await gitCommit(git, resolveCwd(ctx, params.cwd), params.message, params.paths);
	return textResult(outcome.text, { ok: outcome.ok });
}

function setEnabled(runtime: PlannerRuntime, enabled: boolean): void {
	if (busy(runtime.session) && modeOf(runtime) !== (enabled ? "lite" : "off")) return;
	if (enabled) rmSync(OFF_MARKER, { force: true });
	else {
		runtime.handoff.deactivate();
		mkdirSync(dirname(OFF_MARKER), { recursive: true });
		writeFileSync(OFF_MARKER, "");
	}
	mkdirSync(dirname(MODE_PREFERENCE), { recursive: true });
	writeFileSync(MODE_PREFERENCE, enabled ? "lite\n" : "off\n");
	runtime.session.mode = enabled ? "lite" : "off";
	runtime.session.modeBound = true;
	runtime.pi.appendEntry?.(MODE_ENTRY, { mode: runtime.session.mode });
	syncTools(runtime);
}

function formatRoleSummary(stats: RoleStats): string {
	const parts = [
		`${stats.completed} completed`,
		stats.timed_out ? `${stats.timed_out} timed_out` : "",
		stats.otherFailed ? `${stats.otherFailed} incomplete` : "",
		stats.refused ? `${stats.refused} refused` : "",
	].filter(Boolean).join(", ");
	const counts = parts ? `(${parts})` : "(0 completed)";
	const knownRuns = (stats.completed + stats.timed_out + stats.otherFailed) - stats.durationMissing;
	let dur = "";
	if (knownRuns > 0 && stats.durationMissing > 0) {
		dur = ` · cumulative duration ${formatSeconds(stats.durationMs)} (+${stats.durationMissing} missing)`;
	} else if (knownRuns > 0) {
		dur = ` · cumulative duration ${formatSeconds(stats.durationMs)}`;
	} else if (stats.durationMissing > 0) {
		dur = ` · cumulative duration missing (${stats.durationMissing})`;
	}
	return `${stats.calls} call${stats.calls === 1 ? "" : "s"} ${counts}${dur}`;
}

function notifyStatus(runtime: PlannerRuntime, ctx: ExtensionContext): void {
	const { session } = runtime;
	const mode = modeOf(runtime);
	const handoff = handoffModeSetting(process.env);
	const chain = runtime.handoff.chain(ctx);
	const chainText = ` · chain ${chain.count === "unknown" ? "?" : chain.count}/${chain.limit}`;
	updateStatus(session, ctx, mode);
	runtime.syncRoleWidget?.(ctx, mode);
	const config = loadConfig();
	const env = config.mode !== undefined ? ` (PI_PLANNER_ONLY_MODE=${process.env.PI_PLANNER_ONLY_MODE} selects new sessions)`
		: config.enabled !== undefined ? ` (PI_PLANNER_ONLY=${process.env.PI_PLANNER_ONLY} overrides the marker)` : "";
	const roleLines = (ROLES as readonly Role[])
		.filter((r) => session.roleStats[r]?.calls > 0)
		.map((r) => `  ${r}: ${formatRoleSummary(session.roleStats[r])}`);
	const roleBlock = roleLines.length ? `\nRole stats (current session; completed = runtime terminal; cumulative duration includes concurrent child time, not total wall time):\n${roleLines.join("\n")}` : "";
	const savedPreference = preference();
	ctx.ui.notify(`tech-lead ${mode === "lite" ? "on" : mode}${mode === "lite" && isStrict() ? ", strict" : ""}${env}; next fresh session: ${initialMode()}${savedPreference ? ` (preference: ${savedPreference})` : ""}; handoff: ${handoff.mode} (source: ${handoff.source})${chainText}${mode === "native" ? `\n${runtime.handoff.mainlineStatus(ctx)}\n${nativeTotals(session)}${formatNativeRoleStatusBlock(session.nativeChild)}\nChild usage is a recorded lower bound; missing or incomplete workflow receipts may omit usage.` : mode === "lite" ? `\n${statusTotals(session)}${roleBlock}` : ""}`, "info");
}

const SETUP_USAGE = "Usage: /tech-lead setup [--check | --architect-model <provider/model>]";
const SETUP_SKIP_OPTION = "Skip (leave architect model unset / use fallback)";

function parseSetupArgs(rawArgs: string): { kind: "apply" } | { kind: "check" } | { kind: "apply"; architectModel: string } | { kind: "usage" } {
	const trimmed = rawArgs.trim();
	if (!trimmed) return { kind: "apply" };
	if (trimmed === "--check" || trimmed === "check") return { kind: "check" };
	const tokens = trimmed.split(/\s+/);
	if (tokens.length === 2 && tokens[0] === "--architect-model" && tokens[1]) {
		return { kind: "apply", architectModel: tokens[1] };
	}
	if (tokens.length === 1 && tokens[0].startsWith("--architect-model=")) {
		const value = tokens[0].slice("--architect-model=".length).trim();
		if (value) return { kind: "apply", architectModel: value };
	}
	return { kind: "usage" };
}

async function handleSetupCommand(rawArgs: string, pi: ExtensionAPI, ctx: ExtensionCommandContext): Promise<void> {
	const parsed = parseSetupArgs(rawArgs);
	if (parsed.kind === "usage") {
		ctx.ui.notify(SETUP_USAGE, "warning");
		return;
	}
	const activeTools = pi.getActiveTools();
	if (parsed.kind === "check") {
		const report = inspectNativeSetup({ agentDir: AGENT_DIR, activeTools });
		ctx.ui.notify(formatSetupCheckReport(report), report.needsReviewerSetup || report.piSubagentsStatus === "missing" ? "warning" : "info");
		return;
	}

	let architectModel = "architectModel" in parsed ? parsed.architectModel : undefined;
	const report = inspectNativeSetup({ agentDir: AGENT_DIR, activeTools });
	if (report.settingsStatus === "invalid") {
		ctx.ui.notify(`tech-lead setup failed: ${report.settingsError ?? "invalid settings.json"}`, "warning");
		return;
	}
	if (report.structureErrors.length > 0) {
		ctx.ui.notify(`tech-lead setup aborted: ${report.structureErrors.join("; ")}`, "warning");
		return;
	}
	if (report.reviewerToolsStatus === "forbidden") {
		ctx.ui.notify(`tech-lead setup aborted: reviewer.tools has forbidden tools (${report.forbiddenTools.join(", ")}); remove them manually from ${report.settingsPath}.`, "warning");
		return;
	}

	if (architectModel === undefined && report.architectModelStatus === "missing" && ctx.hasUI && typeof ctx.ui.select === "function") {
		let availableModels: readonly { provider: string; id: string }[] | undefined;
		try {
			availableModels = ctx.modelRegistry?.getAvailable?.();
		} catch {}
		const candidates = collectModelCandidates(report, { currentModel: ctx.model, availableModels });
		if (candidates.length > 0) {
			const choice = await ctx.ui.select(
				"Select model for architect subagent (optional; already packaged with fallback)",
				[...candidates.map((c) => c.label), SETUP_SKIP_OPTION],
			);
			if (choice === undefined) {
				ctx.ui.notify("tech-lead setup cancelled; settings.json unchanged.", "info");
				return;
			}
			if (choice !== SETUP_SKIP_OPTION) {
				architectModel = candidates.find((c) => c.label === choice)?.id;
			}
		}
	}

	const result = applyNativeSetup({ agentDir: AGENT_DIR, activeTools, architectModel });
	if (!result.ok) {
		ctx.ui.notify(`tech-lead setup failed: ${result.error ?? "unknown error"}`, "warning");
		return;
	}
	if (!result.changed) {
		const lines = ["tech-lead setup: already configured; no changes made.", ...result.warnings.map((w) => `Note: ${w}`)];
		ctx.ui.notify(lines.join("\n"), "info");
		return;
	}
	const lines = [
		`tech-lead setup updated ${report.settingsPath}:`,
		...result.changes.map((c) => `- ${c}`),
		...(result.backupPath ? [`Backup: ${result.backupPath}`] : []),
		...result.warnings.map((w) => `Note: ${w}`),
		"Run /reload to apply the updated settings.",
	];
	ctx.ui.notify(lines.join("\n"), "info");
}

async function plannerCommand(runtime: PlannerRuntime, args: string, ctx: ExtensionCommandContext): Promise<void> {
	const raw = args.trim();
	const cmd = raw.toLowerCase();
	if (cmd === "version") {
		ctx.ui.notify(`tech-lead source at load: ${runtimeSource}`, "info");
		return;
	}
	if (/^setup(?:\s|$)/.test(cmd)) {
		await handleSetupCommand(raw.slice(5).trim(), runtime.pi, ctx);
		return;
	}
	if (await runtime.handoff.command(raw, ctx)) return;
	if (cmd === "native" || cmd === "lite") {
		mkdirSync(dirname(MODE_PREFERENCE), { recursive: true });
		writeFileSync(MODE_PREFERENCE, `${cmd}\n`);
	} else if (cmd === "on" || cmd === "off") {
		if (busy(runtime.session) && modeOf(runtime) !== (cmd === "on" ? "lite" : "off")) {
			ctx.ui.notify(BUSY_MODE_MESSAGE, "warning");
			return;
		}
		setEnabled(runtime, cmd === "on");
	}
	notifyStatus(runtime, ctx);
}

function launchesAsyncSubagent(message: Parameters<typeof rootUsageOf>[0]): boolean {
	if (message?.role !== "assistant" || !Array.isArray(message.content)) return false;
	for (const block of message.content) {
		if (!block || typeof block !== "object" || block.type !== "toolCall") continue;
		const call = block as { name?: unknown; arguments?: unknown };
		const name = call.name;
		const rec = call.arguments && typeof call.arguments === "object" && !Array.isArray(call.arguments)
			? call.arguments as Record<string, unknown>
			: undefined;
		if (name === "subagent_resume") return true;
		if (name === "subagent_workflow" && rec?.validate !== true && rec?.async !== false) return true;
		if (name === "subagent") {
			const action = typeof rec?.action === "string" ? rec.action : undefined;
			if (action === "resume" || (!action && rec?.async !== false)) return true;
		}
	}
	return false;
}

async function onMessageEnd(runtime: PlannerRuntime, message: Parameters<typeof rootUsageOf>[0], ctx: ExtensionContext): Promise<void> {
	const mode = modeOf(runtime);
	if (mode === "off") return;
	const { host, session } = runtime;
	const usage = rootUsageOf(message);
	if (!usage) return;
	const context = host.contextTokens(ctx) ?? usage.context;
	session.recordRootTurn(usage, context);
	updateStatus(session, ctx, mode);
	const launchesAsync = launchesAsyncSubagent(message);
	if (session.claimContextWarning()) {
		if (mode === "native" && handoffMode() !== "off") {
			if (launchesAsync) {
				session.contextWarnedBusy = true;
				sendContextWarning(runtime, ctx, context, "busy");
				return;
			}
			const warningClaim = session.contextWarningOwner;
			const generation = session.nativeGeneration;
			const sessionId = ctx.sessionManager?.getSessionId?.();
			const activity = await runtime.handoff.nativeActivity(100);
			if (
				modeOf(runtime) !== "native" ||
				session.nativeGeneration !== generation ||
				ctx.sessionManager?.getSessionId?.() !== sessionId ||
				!session.highContext
			) {
				// session_tree / cost refresh bump nativeGeneration without resetting the claim; give it back
				// so a later high-context turn warns. Only the still-owning probe, same session, still high.
				if (
					session.nativeGeneration !== generation &&
					ctx.sessionManager?.getSessionId?.() === sessionId &&
					session.highContext
				) {
					if (warningClaim) session.releaseContextWarning(warningClaim);
				}
				return;
			}
			// handoff refuses every non-idle activity (busy or unknown) and drops the brief, so unknown warns as busy.
			if (activity !== "idle") {
				session.contextWarnedBusy = true;
				sendContextWarning(runtime, ctx, context, "busy");
			} else {
				session.contextWarnedBusy = false;
				sendContextWarning(runtime, ctx, context, "idle");
			}
			return;
		}
		sendContextWarning(runtime, ctx, context, "idle");
	} else if (mode === "native" && session.contextWarnedBusy && session.highContext && !launchesAsync) {
		await checkNativeBusyContextCleared(runtime, ctx);
	}
}

export default function plannerOnly(pi: ExtensionAPI, hostAdapter?: HostAdapter): void {
	if (process.env.PI_SUBAGENT_CHILD === "1") return;

	const git: GitRunner = async (args, cwd) => {
		const result = await pi.exec("git", [...args], { cwd, timeout: GIT_TIMEOUT_MS });
		return { stdout: result.stdout ?? "", stderr: result.stderr ?? "", code: result.code };
	};
	const session = new PlannerSession();
	const host = hostAdapter ?? createHostAdapter(pi);
	const handoff = new RootHandoff({ pi, git, host, activity: session, mode: () => modeOf({ session }) });
	const runtime: PlannerRuntime = { pi, git, host, session, handoff };
	let nativeContext: ExtensionContext | undefined;
	let cancelNativeRequest: (() => void) | undefined;
	let widgetMountedCtx: ExtensionContext | undefined;
	let widgetHandle: { tui: { requestRender(): void }; theme: ExtensionContext["ui"]["theme"]; snapshot: NativeChildSnapshot } | undefined;
	let rpcWidgetVisible = false;
	let setupNoticeShown = false;
	const clearRoleWidget = (ctx?: ExtensionContext): void => {
		const target = ctx ?? widgetMountedCtx ?? nativeContext;
		if (target?.hasUI && typeof target.ui?.setWidget === "function" && (widgetHandle || rpcWidgetVisible)) {
			target.ui.setWidget(ROLE_WIDGET_KEY, undefined, { placement: "belowEditor" });
		}
		widgetHandle = undefined;
		rpcWidgetVisible = false;
		widgetMountedCtx = undefined;
	};
	const syncRoleWidget = (ctx: ExtensionContext, mode: PlannerMode = modeOf(runtime)): void => {
		if (!ctx.hasUI || typeof ctx.ui?.setWidget !== "function") return;
		const snap = session.nativeChild;
		if (mode !== "native" || !snap || snap.roles.length === 0) {
			clearRoleWidget(ctx);
			return;
		}
		if (ctx.mode === "tui") {
			if (widgetHandle && widgetMountedCtx === ctx) {
				widgetHandle.snapshot = snap;
				widgetHandle.tui.requestRender();
				return;
			}
			rpcWidgetVisible = false;
			widgetMountedCtx = ctx;
			ctx.ui.setWidget(ROLE_WIDGET_KEY, (tui, theme) => {
				const handle = { tui, theme, snapshot: snap };
				widgetHandle = handle;
				let cachedWidth = -1;
				let cachedSnapshot: NativeChildSnapshot | undefined;
				let cachedLines: string[] = [];
				return {
					render(width: number): string[] {
						if (cachedWidth === width && cachedSnapshot === handle.snapshot) return cachedLines;
						cachedWidth = width;
						cachedSnapshot = handle.snapshot;
						const line = renderNativeRoleWidgetLine(handle.snapshot, handle.theme, width);
						cachedLines = line ? [line] : [];
						return cachedLines;
					},
					invalidate(): void {
						cachedWidth = -1;
						cachedSnapshot = undefined;
					},
					dispose(): void {
						if (widgetHandle === handle) widgetHandle = undefined;
					},
				};
			}, { placement: "belowEditor" });
			return;
		}
		widgetHandle = undefined;
		widgetMountedCtx = ctx;
		const line = renderNativeRoleWidgetLine(snap, ctx.ui.theme, 110);
		if (!line) {
			clearRoleWidget(ctx);
			return;
		}
		rpcWidgetVisible = true;
		ctx.ui.setWidget(ROLE_WIDGET_KEY, [line], { placement: "belowEditor" });
	};
	const refreshStatusUI = (ctx: ExtensionContext, mode: PlannerMode = modeOf(runtime)): void => {
		updateStatus(session, ctx, mode);
		syncRoleWidget(ctx, mode);
	};
	runtime.syncRoleWidget = syncRoleWidget;
	const refreshNativeCost = (ctx: ExtensionContext): void => {
		if (modeOf(runtime) !== "native") return;
		const sessionId = ctx.sessionManager.getSessionId();
		if (!sessionId) return;
		cancelNativeRequest?.();
		const generation = ++session.nativeGeneration;
		const requestId = randomUUID();
		const replyEvent = `subagents:rpc:v1:reply:${requestId}`;
		const current = () => modeOf(runtime) === "native" && session.nativeGeneration === generation && ctx.sessionManager.getSessionId() === sessionId;
		const timer = setTimeout(() => {
			if (cancelNativeRequest === cancel) cancel();
			if (current()) { session.nativeChild = undefined; refreshStatusUI(ctx, modeOf(runtime)); }
		}, 5000);
		timer.unref();
		const unsubscribe = host.events.on(replyEvent, (raw: unknown) => {
			if (cancelNativeRequest === cancel) cancel();
			if (!current()) return;
			session.nativeChild = parseNativeCostReply(raw, requestId);
			refreshStatusUI(ctx, modeOf(runtime));
		});
		const cancel = () => { clearTimeout(timer); unsubscribe(); cancelNativeRequest = undefined; };
		cancelNativeRequest = cancel;
		host.events.emit("subagents:rpc:v1:request", { version: 1, requestId, method: "cost" });
	};
	const unsubscribeNativeComplete = host.events.on("subagent:async-complete", (raw: unknown) => {
		const event = raw as { sessionId?: unknown } | undefined;
		if (nativeContext && event?.sessionId === nativeContext.sessionManager.getSessionId()) {
			refreshNativeCost(nativeContext);
			void checkNativeBusyContextCleared(runtime, nativeContext);
		}
	});

	pi.registerTool({
		name: "delegate",
		label: "Delegate",
		description: "Run one child agent on a self-contained task and wait for it. Returns the child's report, host status and usage, and a git summary of what changed. Worth it for multi-file work or long reading; outside strict mode, do small tasks (about ≤2 files) yourself. Batch calls in one message only when independent and lock-compatible: independent explorers may run together; a reviewer or another repository may run alongside; after implementation, a still-needed validator may join a reviewer only if the reviewer needs no check result and the checks change no source; do not batch worker and validator in one repository, where the second is refused and counted. Deliverables that require writing files (scripts, reports, output files) go to worker, not validator or reviewer. Runs that outlast the child time limit take two delegations: first implement the change and start the run as a background job that returns immediately with the job id, output path, and completion condition (an output file, exit code, or log marker); after the run finishes, delegate acceptance separately. While a background job runs, send only one bounded status check per job at a time; do not repeat identical wait commands in one turn. A \"completed\" result only means the child run ended; in your reply distinguish implementation done, checks passed, and real run passed.",
		promptSnippet: "delegate: hand a self-contained task to a cheaper child agent (worker, explorer, validator, reviewer)",
		parameters: Type.Object({
			role: Type.Union(ROLES.map((r) => Type.Literal(r)), {
				description: "worker: implement, including any deliverable that is a written file; explorer: search/read code, logs, or transcripts and return findings; validator: run existing checks only, writes no files; reviewer: independent read-only review; no shell, sees files and uncommitted changes (review before committing); for committed changes use base to supply the complete range diff. When reviewer has subagentOnlyExtensions mounting git_review (not available in every installation), give large committed ranges as full SHA values in the task; ask reviewer to read the overview and every file, all pages, or report INCOMPLETE.",
			}),
			task: Type.String({
				minLength: 1,
				description: "Self-contained task: goal as an observable result; scope (files/functions, what must not change); decisions already made (public interfaces, implementation approach, existing code to reuse; pseudocode only where a key algorithm is still ambiguous); acceptance with key edge cases; the exact check command and expected result. Ask only for checks that finish well within the child's time limit; keep long jobs (full pipelines, large data processing) out of the task and run them outside delegation (yourself, or hand them to the user). The child does not see this conversation.",
			}),
			cwd: Type.Optional(Type.String({
				description: "The repository or directory the child works in. Set it when the target is not the session cwd; the diff summary uses it, and the lock covers its whole repository.",
			})),
			base: Type.Optional(Type.String({ description: "Reviewer only: committed range base (HEAD, HEAD~N, named ref, or full commit ID). Requires a clean worktree, changed blobs at most 1 MiB each, and a nonempty text diff up to 32 KiB." })),
			timeoutSeconds: Type.Optional(Type.Integer({
				minimum: 1,
				maximum: 86400,
				description: "Per-delegation wall-clock timeout in seconds (1..86400). Defaults to the PI_PLANNER_ONLY_TIMEOUT_MS value in milliseconds (default 600000 = 10 minutes). Overrides only this run.",
			})),
		}),
		execute: (_toolCallId, params: DelegationParams, signal, onUpdate, ctx) =>
			executeDelegate(runtime, params, signal, (text) => onUpdate?.(textResult(text, {})), ctx),
	});

	pi.registerTool({
		name: "git_audit",
		label: "Git Audit",
		description: `Read-only git inspection. Operations: ${GIT_AUDIT_OPERATIONS.join(", ")}. Optional base (commit sha or HEAD~N) for diff/diff-stat, optional path filter.`,
		promptSnippet: "git_audit: read-only git status/diff/log for reviewing child work",
		parameters: Type.Object({
			operation: Type.Union(GIT_AUDIT_OPERATIONS.map((o) => Type.Literal(o))),
			base: Type.Optional(Type.String({ description: "Commit sha (7-40 hex) or HEAD / HEAD~N to diff against." })),
			path: Type.Optional(Type.String({ description: "Limit to one path." })),
			maxEntries: Type.Optional(Type.Integer({ minimum: 1, maximum: 50, description: "log only: number of commits." })),
			cwd: Type.Optional(Type.String({ description: REPO_CWD_DESCRIPTION })),
		}),
		execute: (_toolCallId, params: GitAuditRequest & { cwd?: string }, _signal, _onUpdate, ctx) => executeGitAudit(runtime, params, ctx),
	});

	pi.registerTool({
		name: "git_commit",
		label: "Git Commit",
		description: "Stage and commit accepted changes. Without paths, stages everything (git add -A). Never pushes.",
		promptSnippet: "git_commit: commit accepted changes (optionally only the given paths)",
		parameters: Type.Object({
			message: Type.String({ minLength: 1, maxLength: MAX_COMMIT_MESSAGE_CHARS, description: "Subject line, optionally a blank line and a few short bullets." }),
			paths: Type.Optional(Type.Array(Type.String({ minLength: 1 }), { description: "Only stage these paths (relative to cwd)." })),
			cwd: Type.Optional(Type.String({ description: REPO_CWD_DESCRIPTION })),
		}),
		execute: (_toolCallId, params: { message: string; paths?: string[]; cwd?: string }, _signal, _onUpdate, ctx) => executeGitCommit(runtime, params, ctx),
	});

	pi.registerTool({
		name: "handoff",
		label: "Handoff",
		description: "Start a fresh Root session from a complete, self-contained brief when the user asks or the context warning says to.",
		promptSnippet: "handoff: continue in a fresh session from a brief when the user asks",
		parameters: Type.Object({
			mainline: Type.Optional(Type.Object({
				goal: Type.String({ minLength: 1, maxLength: 600 }),
				document: Type.Optional(Type.String({ minLength: 1, maxLength: 2048 })),
			}, { description: "Native: required when no task mainline exists. Give the original user goal in one line and the existing main task .md path for long tasks. Omit to inherit unchanged on later handoffs. Never substitute the current subtask." })),
			brief: Type.String({ minLength: 200, description: "Self-contained brief for the next Root session: goal, decisions made, constraints, relevant files/specs, what is done, open items, and the exact next step. Separate user authorization (goal, scope, acceptance criteria, each with its source: a user message or a document path) from Root's own decisions (for example child model overrides, task splits, or scope changes); give each Root decision its reason and mark it as a Root decision. Plugin-generated notices (context warnings, subagent completion notices, and handoff wrappers) do not themselves grant new user authorization. Attribute authorization they repeat to the original user request or a user-specified document. Do not dismiss content actually submitted, modified, or confirmed by the user solely because it has a [planner-only prefix." }),
			progress: Type.String({ minLength: 1, maxLength: 600, description: "Three lines for the user: user-visible results in this session (if none, say so honestly, for example: no new user-visible results; necessary prerequisites completed); remaining work against the original user goal; whether the next step still directly advances that goal." }),
			cwd: Type.Optional(Type.String({ description: REPO_CWD_DESCRIPTION })),
		}),
		execute: async (_toolCallId, params: { brief: string; progress: string; cwd?: string; mainline?: TaskMainline }, _signal, _onUpdate, ctx) => {
			if (typeof params.progress !== "string" || params.progress.length < 1 || params.progress.length > 600) {
				return { content: [{ type: "text" as const, text: "Handoff refused: progress must be a string of 1-600 characters." }], details: { ok: false } };
			}
			return handoff.schedule(params, ctx, _toolCallId);
		},
	});

	pi.registerCommand("tech-lead", {
		description: "tech-lead on | off | native | lite | status | version | setup [--check | --architect-model <provider/model>] | mainline [set <goal> [--doc <path.md>] | clear] | handoff-status | handoff-retry | handoff-mode [off|confirm|auto] | handoff [goal] | handoff drop",
		handler: (args, ctx) => plannerCommand(runtime, args, ctx),
	});

	pi.on("session_start", async (event, ctx) => {
		const transfer = event.reason === "new" ? handoff.takeTransfer(ctx.sessionManager?.getBranch?.() ?? []) : undefined;
		if (transfer) pi.appendEntry(HANDOFF_CHAIN_ENTRY, { version: 1, count: transfer.chain.base });
		if (!bindMode(runtime, event.reason, ctx, transfer?.mode)) {
			if (ctx.hasUI) ctx.ui.notify(BUSY_MODE_MESSAGE, "warning");
			return;
		}
		cancelNativeRequest?.();
		session.reset();
		nativeContext = ctx;
		handoff.reset();
		if (transfer) await handoff.adopt(transfer, ctx);
		syncTools(runtime);
		refreshStatusUI(ctx, modeOf(runtime));
		if (!setupNoticeShown && modeOf(runtime) === "native" && ctx.hasUI && transfer === undefined) {
			setupNoticeShown = true;
			const report = inspectNativeSetup({ agentDir: AGENT_DIR, activeTools: pi.getActiveTools() });
			const notice = formatStartupNotice(report);
			if (notice) {
				try { ctx.ui.notify(notice.text, notice.level); } catch {}
			}
		}
	});
	pi.on("session_before_switch", async (_event, ctx) => guardSessionBoundary(runtime, ctx));
	pi.on("session_before_fork", async (_event, ctx) => guardSessionBoundary(runtime, ctx));
	pi.on("session_before_tree", async (_event, ctx) => guardSessionBoundary(runtime, ctx));
	pi.on("session_tree", async (_event, ctx) => {
		cancelNativeRequest?.();
		if (bindMode(runtime, "tree", ctx)) syncTools(runtime);
		nativeContext = ctx;
		session.nativeChild = undefined;
		session.nativeGeneration++;
		refreshStatusUI(ctx, modeOf(runtime));
		refreshNativeCost(ctx);
	});

	pi.on("agent_settled", async () => { handoff.settled(); if (nativeContext) refreshNativeCost(nativeContext); });
	pi.on("session_shutdown", async () => { handoff.deactivate(); cancelNativeRequest?.(); unsubscribeNativeComplete(); session.nativeChild = undefined; clearRoleWidget(nativeContext); nativeContext = undefined; session.nativeGeneration++; });

	pi.on("before_agent_start", async (event) => {
		const mode = modeOf(runtime);
		if (mode === "lite") {
			const sel = event.systemPromptOptions?.selectedTools;
			if (sel) {
				const kept = sel.filter((t) => !HIDDEN_HOST_TOOL_SET.has(t));
				event.systemPromptOptions.selectedTools = [...kept, ...PLUGIN_TOOLS.filter((t) => !kept.includes(t))];
			}
		}
		else {
			const sel = event.systemPromptOptions?.selectedTools;
			if (sel) {
				const kept = sel.filter((t) => !PLUGIN_TOOLS.includes(t as typeof PLUGIN_TOOLS[number]) || (mode === "native" && t === "handoff"));
				if (mode === "native" && !kept.includes("handoff")) kept.push("handoff");
				event.systemPromptOptions.selectedTools = kept;
			}
		}
		syncTools(runtime);
		if (mode === "native") return { systemPrompt: `${event.systemPrompt}\n\n${NATIVE_PROMPT}` };
		if (mode !== "lite") return;
		return { systemPrompt: `${event.systemPrompt}\n\n${plannerPrompt(isStrict(), loadConfig().limits)}` };
	});

	pi.on("tool_call", async (event, ctx) => {
		if (modeOf(runtime) !== "lite") return;
		if (HIDDEN_HOST_TOOL_SET.has(event.toolName)) {
			return { block: true, reason: `tech-lead: use the delegate tool instead of ${event.toolName}.` };
		}
		if (!isStrict() || !STRICT_BLOCKED_TOOLS.has(event.toolName)) return;
		if (ctx.hasUI) ctx.ui.notify(`tech-lead strict: blocked ${event.toolName}`, "warning");
		return { block: true, reason: `tech-lead strict mode: Root may not use ${event.toolName}. Delegate it (role "worker" to change files, "validator" to run commands).` };
	});

	pi.on("session_compact", async (_event, ctx) => {
		session.noteCompacted();
		refreshStatusUI(ctx, modeOf(runtime));
	});

	pi.on("input", async (event, ctx) => {
		const delivery = handoff.deliveryInput(event, ctx);
		if (delivery) return delivery;
		if (modeOf(runtime) === "off") return;
		if (event.source === "extension") return;
		runtime.handoff.userInput(ctx);
	});

	pi.on("message_end", async (event, ctx) => {
		handoff.messageEnd(event.message);
		await onMessageEnd(runtime, event.message, ctx);
		const mode = modeOf(runtime);
		if (mode !== "native") {
			clearRoleWidget(ctx);
			return;
		}
		if (event.message.role === "assistant") refreshNativeCost(ctx);
	});
}
