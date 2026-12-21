/**
 * Native subagent setup inspection and idempotent configuration for
 * `reviewer-git.ts` (`git_review`), read-only `reviewer` tools, and optional
 * `architect` model overrides in `AGENT_DIR/settings.json`.
 */

import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { homedir } from "node:os";
import { basename, join, resolve } from "node:path";
import { resolveAgentDir } from "./config.ts";

export const REVIEWER_READ_ONLY_TOOLS = [
	"read",
	"grep",
	"find",
	"ls",
	"watchdog_diff",
	"contact_supervisor",
	"git_review",
] as const;

export const REVIEWER_FORBIDDEN_TOOLS = ["bash", "edit", "write"] as const;

export const DEFAULT_REVIEWER_GIT_PATH = resolve(import.meta.dirname, "reviewer-git.ts");

export type SettingsStatus = "ok" | "missing" | "invalid";
export type ReviewerGitStatus = "ok" | "missing" | "stale" | "invalid";
export type ReviewerToolsStatus = "ok" | "missing" | "forbidden" | "invalid";
export type ArchitectModelStatus = "ok" | "missing";
export type PiSubagentsStatus = "ok" | "missing" | "unverified" | "unknown";

export interface NativeSetupInspectOptions {
	agentDir?: string;
	homeDir?: string;
	reviewerGitPath?: string;
	activeTools?: readonly string[];
	cwd?: string;
}

export interface NativeSetupReport {
	agentDir: string;
	settingsPath: string;
	reviewerGitPath: string;
	settingsStatus: SettingsStatus;
	settingsError?: string;
	structureErrors: string[];
	reviewerGitStatus: ReviewerGitStatus;
	configuredReviewerGitEntries: string[];
	reviewerToolsStatus: ReviewerToolsStatus;
	reviewerTools?: string[];
	forbiddenTools: string[];
	architectModelStatus: ArchitectModelStatus;
	architectModel?: string;
	architectThinking?: string;
	piSubagentsStatus: PiSubagentsStatus;
	settingsDefaultModel?: string;
	overrideModels: string[];
	trustWarnings: string[];
	needsReviewerSetup: boolean;
	hasAdvisory: boolean;
	isReady: boolean;
}

export interface NativeSetupApplyOptions extends NativeSetupInspectOptions {
	architectModel?: string;
	architectThinking?: string;
	dryRun?: boolean;
	now?: Date;
}

export interface NativeSetupApplyResult {
	ok: boolean;
	changed: boolean;
	backupPath?: string;
	changes: string[];
	warnings: string[];
	error?: string;
	report?: NativeSetupReport;
}

export interface StartupSetupNotice {
	text: string;
	level: "info" | "warning";
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function expandHome(entry: string, homeDir: string): string {
	const trimmed = entry.trim();
	if (trimmed === "~") return homeDir;
	if (trimmed.startsWith("~/") || trimmed.startsWith("~\\")) return join(homeDir, trimmed.slice(2));
	return trimmed;
}

function resolveEntryPath(entry: string, agentDir: string, homeDir: string): string {
	return resolve(agentDir, expandHome(entry, homeDir));
}

function sameResolvedPath(a: string, b: string, agentDir: string, homeDir: string): boolean {
	const pa = resolveEntryPath(a, agentDir, homeDir);
	const pb = resolveEntryPath(b, agentDir, homeDir);
	if (pa === pb) return true;
	try {
		return realpathSync(pa) === realpathSync(pb);
	} catch {
		return false;
	}
}

function isReviewerGitEntry(entry: string, homeDir: string): boolean {
	return basename(expandHome(entry, homeDir)) === "reviewer-git.ts";
}

function formatBackupTimestamp(now: Date): string {
	const pad = (n: number) => String(n).padStart(2, "0");
	return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function nextBackupPath(settingsPath: string, now: Date): string {
	const base = `${settingsPath}.bak.${formatBackupTimestamp(now)}`;
	if (!existsSync(base)) return base;
	let index = 1;
	while (existsSync(`${base}-${index}`)) index++;
	return `${base}-${index}`;
}

function hasPiSubagentsPackage(packages: unknown): boolean {
	if (!Array.isArray(packages)) return false;
	return packages.some((entry) => {
		if (typeof entry === "string") return entry.includes("pi-subagents");
		if (isPlainObject(entry) && typeof entry.source === "string") return entry.source.includes("pi-subagents");
		return false;
	});
}

function readSettingsFile(settingsPath: string): {
	status: SettingsStatus;
	error?: string;
	parsed: Record<string, unknown>;
} {
	let raw: string;
	try {
		raw = readFileSync(settingsPath, "utf8");
	} catch (error) {
		const code = (error as NodeJS.ErrnoException | undefined)?.code;
		if (code === "ENOENT") return { status: "missing", parsed: {} };
		return {
			status: "invalid",
			error: `failed to read ${settingsPath}: ${error instanceof Error ? error.message : String(error)}`,
			parsed: {},
		};
	}
	try {
		const data: unknown = JSON.parse(raw);
		if (!isPlainObject(data)) {
			return { status: "invalid", error: `${settingsPath} root must be a JSON object`, parsed: {} };
		}
		return { status: "ok", parsed: data };
	} catch (error) {
		return {
			status: "invalid",
			error: `invalid JSON in ${settingsPath}: ${error instanceof Error ? error.message : String(error)}`,
			parsed: {},
		};
	}
}

function extractSettingsDefaultModel(parsed: Record<string, unknown>): string | undefined {
	const model = typeof parsed.defaultModel === "string" ? parsed.defaultModel.trim() : "";
	if (!model) return undefined;
	if (model.includes("/")) return model;
	const provider = typeof parsed.defaultProvider === "string" ? parsed.defaultProvider.trim() : "";
	return provider ? `${provider}/${model}` : undefined;
}

function extractOverrideModels(overrides: Record<string, unknown> | undefined): string[] {
	if (!overrides) return [];
	const seen = new Set<string>();
	const models: string[] = [];
	for (const value of Object.values(overrides)) {
		if (!isPlainObject(value) || typeof value.model !== "string") continue;
		const model = value.model.trim();
		if (!model || seen.has(model)) continue;
		seen.add(model);
		models.push(model);
	}
	return models;
}

function parseFrontmatterTools(raw: string): string[] {
	const trimmed = raw.trim();
	if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
		return trimmed.slice(1, -1).split(",").map((s) => s.trim().replace(/^["']|["']$/g, "")).filter(Boolean);
	}
	return trimmed.split(",").map((s) => s.trim().replace(/^["']|["']$/g, "")).filter(Boolean);
}

function auditWorkspaceTrustBoundary(cwd: string | undefined, homeDir: string, reviewerGitPath: string): string[] {
	if (!cwd) return [];
	const warnings: string[] = [];
	const projectSettingsPath = join(cwd, ".pi", "settings.json");
	if (existsSync(projectSettingsPath)) {
		const read = readSettingsFile(projectSettingsPath);
		if (read.status === "ok") {
			const subagents = isPlainObject(read.parsed.subagents) ? read.parsed.subagents : undefined;
			if (subagents && "runnerLaunchers" in subagents) {
				warnings.push("project .pi/settings.json defines subagents.runnerLaunchers (trust boundary requires user settings.json)");
			}
			const overrides = subagents && isPlainObject(subagents.agentOverrides) ? subagents.agentOverrides : undefined;
			const reviewer = overrides && isPlainObject(overrides.reviewer) ? overrides.reviewer : undefined;
			if (reviewer && Array.isArray(reviewer.tools)) {
				const forbidden = reviewer.tools.filter(
					(t): t is string => typeof t === "string" && (REVIEWER_FORBIDDEN_TOOLS as readonly string[]).includes(t),
				);
				if (forbidden.length > 0) {
					warnings.push(`project .pi/settings.json grants forbidden tools (${forbidden.join(", ")}) to reviewer`);
				}
			}
			if (reviewer && Array.isArray(reviewer.subagentOnlyExtensions)) {
				for (const entry of reviewer.subagentOnlyExtensions) {
					if (typeof entry !== "string") continue;
					if (!sameResolvedPath(entry, reviewerGitPath, join(cwd, ".pi"), homeDir)) {
						warnings.push(`project .pi/settings.json configures unapproved reviewer extension (${entry})`);
					}
				}
			}
		}
	}

	const projectAgentsDir = join(cwd, ".pi", "agents");
	if (existsSync(projectAgentsDir)) {
		let files: string[] = [];
		try {
			files = readdirSync(projectAgentsDir).filter((f) => f.endsWith(".md")).sort();
		} catch {
			files = [];
		}
		for (const file of files) {
			let content = "";
			try {
				content = readFileSync(join(projectAgentsDir, file), "utf8");
			} catch {
				continue;
			}
			const match = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
			if (!match) continue;
			const fm = match[1];
			let agentName = basename(file, ".md").toLowerCase();
			let toolsLine: string | undefined;
			for (const line of fm.split(/\r?\n/)) {
				const kv = line.match(/^([A-Za-z0-9_]+)\s*:\s*(.*)$/);
				if (!kv) continue;
				const key = kv[1];
				const val = kv[2].trim();
				if (key === "name" && val) agentName = val.replace(/^["']|["']$/g, "").toLowerCase();
				if (key === "tools") toolsLine = val;
				if (key === "launcher" || key === "subagentOnlyExtensions") {
					warnings.push(`project .pi/agents/${file} declares ${key} (trust boundary requires user config)`);
				}
			}
			if (agentName === "reviewer" && toolsLine !== undefined) {
				const tools = parseFrontmatterTools(toolsLine);
				const forbidden = tools.filter((t) => (REVIEWER_FORBIDDEN_TOOLS as readonly string[]).includes(t));
				if (forbidden.length > 0) {
					warnings.push(`project .pi/agents/${file} grants forbidden tools (${forbidden.join(", ")}) to reviewer`);
				}
			}
		}
	}
	return warnings;
}

function inspectParsedSettings(
	parsed: Record<string, unknown>,
	settingsStatus: SettingsStatus,
	settingsError: string | undefined,
	agentDir: string,
	homeDir: string,
	settingsPath: string,
	reviewerGitPath: string,
	activeTools?: readonly string[],
	cwd?: string,
): NativeSetupReport {
	const structureErrors: string[] = [];
	const rawSubagents = parsed.subagents;
	let subagents: Record<string, unknown> | undefined;
	if (rawSubagents !== undefined) {
		if (isPlainObject(rawSubagents)) subagents = rawSubagents;
		else structureErrors.push("subagents must be a JSON object");
	}

	const rawOverrides = subagents?.agentOverrides;
	let overrides: Record<string, unknown> | undefined;
	if (rawOverrides !== undefined) {
		if (isPlainObject(rawOverrides)) overrides = rawOverrides;
		else structureErrors.push("subagents.agentOverrides must be a JSON object");
	}

	const rawReviewer = overrides?.reviewer;
	let reviewer: Record<string, unknown> | undefined;
	if (rawReviewer !== undefined) {
		if (isPlainObject(rawReviewer)) reviewer = rawReviewer;
		else structureErrors.push("subagents.agentOverrides.reviewer must be a JSON object");
	}

	const rawArchitect = overrides?.architect;
	let architect: Record<string, unknown> | undefined;
	if (rawArchitect !== undefined) {
		if (isPlainObject(rawArchitect)) architect = rawArchitect;
		else structureErrors.push("subagents.agentOverrides.architect must be a JSON object");
	}

	let reviewerGitStatus: ReviewerGitStatus = "missing";
	let configuredReviewerGitEntries: string[] = [];
	const rawExtensions = reviewer?.subagentOnlyExtensions;
	if (rawExtensions !== undefined) {
		if (!Array.isArray(rawExtensions)) {
			structureErrors.push("subagents.agentOverrides.reviewer.subagentOnlyExtensions must be an array");
			reviewerGitStatus = "invalid";
		} else if (rawExtensions.some((entry) => typeof entry !== "string")) {
			structureErrors.push("subagents.agentOverrides.reviewer.subagentOnlyExtensions must contain strings");
			reviewerGitStatus = "invalid";
		} else {
			configuredReviewerGitEntries = rawExtensions.filter((entry) => isReviewerGitEntry(entry, homeDir));
			if (configuredReviewerGitEntries.length === 0) {
				reviewerGitStatus = "missing";
			} else if (configuredReviewerGitEntries.length === 1) {
				const entry = configuredReviewerGitEntries[0];
				const resolvedEntry = resolveEntryPath(entry, agentDir, homeDir);
				const matches = sameResolvedPath(entry, reviewerGitPath, agentDir, homeDir);
				reviewerGitStatus = matches && existsSync(resolvedEntry) ? "ok" : "stale";
			} else {
				reviewerGitStatus = "stale";
			}
		}
	}

	let reviewerToolsStatus: ReviewerToolsStatus = "missing";
	let reviewerTools: string[] | undefined;
	let forbiddenTools: string[] = [];
	const rawTools = reviewer?.tools;
	if (rawTools !== undefined) {
		if (!Array.isArray(rawTools)) {
			structureErrors.push("subagents.agentOverrides.reviewer.tools must be an array");
			reviewerToolsStatus = "invalid";
		} else if (rawTools.some((tool) => typeof tool !== "string")) {
			structureErrors.push("subagents.agentOverrides.reviewer.tools must contain strings");
			reviewerToolsStatus = "invalid";
		} else {
			reviewerTools = [...rawTools];
			forbiddenTools = reviewerTools.filter((tool) => (REVIEWER_FORBIDDEN_TOOLS as readonly string[]).includes(tool));
			if (forbiddenTools.length > 0) reviewerToolsStatus = "forbidden";
			else if (reviewerTools.includes("git_review")) reviewerToolsStatus = "ok";
			else reviewerToolsStatus = "missing";
		}
	}

	if (architect?.model !== undefined && typeof architect.model !== "string") {
		structureErrors.push("subagents.agentOverrides.architect.model must be a string");
	}
	if (architect?.thinking !== undefined && typeof architect.thinking !== "string") {
		structureErrors.push("subagents.agentOverrides.architect.thinking must be a string");
	}

	const architectModel = typeof architect?.model === "string" && architect.model.trim().length > 0
		? architect.model.trim()
		: undefined;
	const architectThinking = typeof architect?.thinking === "string" && architect.thinking.trim().length > 0
		? architect.thinking.trim()
		: undefined;
	const architectModelStatus: ArchitectModelStatus = architectModel ? "ok" : "missing";

	const hasActiveTool = activeTools ? activeTools.some((t) => t === "subagent" || t === "subagents_enable" || t === "bg_wait" || t.startsWith("subagent_")) : false;
	const hasPackage = hasPiSubagentsPackage(parsed.packages);
	let piSubagentsStatus: PiSubagentsStatus;
	if (hasActiveTool || hasPackage) piSubagentsStatus = "ok";
	else if (activeTools !== undefined) piSubagentsStatus = "missing";
	else if (settingsStatus === "ok" && Array.isArray(parsed.packages)) piSubagentsStatus = "unverified";
	else piSubagentsStatus = "unknown";

	const needsReviewerSetup = settingsStatus === "invalid"
		|| structureErrors.length > 0
		|| reviewerGitStatus !== "ok"
		|| reviewerToolsStatus !== "ok";
	const trustWarnings = auditWorkspaceTrustBoundary(cwd, homeDir, reviewerGitPath);
	const hasAdvisory = architectModelStatus === "missing" || piSubagentsStatus === "missing" || trustWarnings.length > 0;

	return {
		agentDir,
		settingsPath,
		reviewerGitPath,
		settingsStatus,
		settingsError,
		structureErrors,
		reviewerGitStatus,
		configuredReviewerGitEntries,
		reviewerToolsStatus,
		reviewerTools,
		forbiddenTools,
		architectModelStatus,
		architectModel,
		architectThinking,
		piSubagentsStatus,
		settingsDefaultModel: extractSettingsDefaultModel(parsed),
		overrideModels: extractOverrideModels(overrides),
		trustWarnings,
		needsReviewerSetup,
		hasAdvisory,
		isReady: !needsReviewerSetup && !hasAdvisory,
	};
}

export function inspectNativeSetup(options: NativeSetupInspectOptions = {}): NativeSetupReport {
	const agentDir = options.agentDir ?? resolveAgentDir();
	const homeDir = options.homeDir ?? process.env.HOME ?? process.env.USERPROFILE ?? homedir();
	const reviewerGitPath = resolve(options.reviewerGitPath ?? DEFAULT_REVIEWER_GIT_PATH);
	const settingsPath = join(agentDir, "settings.json");
	const read = readSettingsFile(settingsPath);
	return inspectParsedSettings(
		read.parsed,
		read.status,
		read.error,
		agentDir,
		homeDir,
		settingsPath,
		reviewerGitPath,
		options.activeTools,
		options.cwd,
	);
}

export function collectModelCandidates(
	report: NativeSetupReport,
	runtime?: {
		currentModel?: { provider: string; id: string };
		availableModels?: readonly { provider: string; id: string }[];
	},
): { id: string; label: string }[] {
	const MAX_CANDIDATES = 20;
	const seen = new Set<string>();
	const candidates: { id: string; label: string }[] = [];
	const push = (id: string | undefined, suffix?: string) => {
		if (!id || candidates.length >= MAX_CANDIDATES) return;
		const trimmed = id.trim();
		if (!trimmed || seen.has(trimmed)) return;
		seen.add(trimmed);
		candidates.push({ id: trimmed, label: suffix ? `${trimmed} (${suffix})` : trimmed });
	};

	if (runtime?.currentModel?.provider && runtime.currentModel.id) {
		push(`${runtime.currentModel.provider}/${runtime.currentModel.id}`, "current Root model");
	}
	push(report.settingsDefaultModel, "settings default");
	for (const model of report.overrideModels) {
		push(model, "existing subagent override");
	}
	for (const model of runtime?.availableModels ?? []) {
		if (model.provider && model.id) push(`${model.provider}/${model.id}`);
	}
	return candidates;
}

export function formatStartupNotice(report: NativeSetupReport): StartupSetupNotice | undefined {
	if (report.isReady) return undefined;
	const issues: string[] = [];
	if (report.settingsStatus === "invalid") {
		issues.push(`settings.json invalid (${report.settingsError ?? "parse error"})`);
	} else if (report.structureErrors.length > 0) {
		issues.push(`settings.json structure issue (${report.structureErrors[0]})`);
	} else {
		if (report.reviewerGitStatus === "missing") issues.push("reviewer-git.ts missing");
		else if (report.reviewerGitStatus === "stale") issues.push("reviewer-git.ts path stale or duplicated");
		if (report.reviewerToolsStatus === "forbidden") {
			issues.push(`reviewer.tools has forbidden tools (${report.forbiddenTools.join(", ")})`);
		} else if (report.reviewerToolsStatus !== "ok") {
			issues.push("reviewer.tools missing git_review");
		}
	}
	if (report.piSubagentsStatus === "missing") {
		issues.push("pi-subagents not active/configured (run: pi install npm:pi-subagents)");
	}
	if (report.architectModelStatus === "missing") {
		issues.push("optional architect.model not set (packaged architect falls back to subagents.defaultModel)");
	}
	for (const tw of report.trustWarnings) issues.push(tw);
	const level: "info" | "warning" = report.needsReviewerSetup || report.piSubagentsStatus === "missing" || report.trustWarnings.length > 0 ? "warning" : "info";
	const action = report.needsReviewerSetup || report.architectModelStatus === "missing"
		? "Run /tech-lead setup to configure."
		: "Install pi-subagents to enable Native delegation.";
	return {
		text: `tech-lead native setup: ${issues.join("; ")}. ${action}`,
		level,
	};
}

export function formatSetupCheckReport(report: NativeSetupReport): string {
	const lines = [
		`tech-lead native setup check (${report.settingsPath}):`,
		`- settings.json: ${report.settingsStatus}${report.settingsError ? ` (${report.settingsError})` : ""}`,
		`- reviewer-git.ts: ${report.reviewerGitStatus} (expected ${report.reviewerGitPath}${report.configuredReviewerGitEntries.length ? `; configured: ${report.configuredReviewerGitEntries.join(", ")}` : ""})`,
		`- reviewer.tools: ${report.reviewerToolsStatus}${report.reviewerTools ? ` (${report.reviewerTools.join(", ")})` : ""}${report.forbiddenTools.length ? ` [forbidden: ${report.forbiddenTools.join(", ")}]` : ""}`,
		`- architect (packaged): ${report.architectModelStatus === "ok" ? `model=${report.architectModel}${report.architectThinking ? ` (thinking: ${report.architectThinking})` : ""}` : "no explicit override (auto-discovered by pi-subagents; falls back to subagents.defaultModel or Root)"}`,
		`- pi-subagents: ${report.piSubagentsStatus}`,
	];
	if (report.structureErrors.length > 0) {
		lines.push(`- structure errors: ${report.structureErrors.join("; ")}`);
	}
	if (report.trustWarnings.length > 0) {
		lines.push(`- trust warnings: ${report.trustWarnings.join("; ")}`);
	}
	if (report.needsReviewerSetup) {
		lines.push("Action needed: run `/tech-lead setup` (or `node scripts/setup-native.mjs`) to configure reviewer-git.ts and read-only reviewer.tools.");
	} else if (report.piSubagentsStatus === "missing") {
		lines.push("Action needed: install pi-subagents (`pi install npm:pi-subagents`).");
	} else if (report.architectModelStatus === "missing") {
		lines.push("Reviewer setup is OK. Optionally run `/tech-lead setup --architect-model <provider/model>` to set a dedicated architect model.");
	} else {
		lines.push("Native subagent setup is ready.");
	}
	return lines.join("\n");
}

function buildWarnings(report: NativeSetupReport): string[] {
	const warnings: string[] = [];
	if (report.piSubagentsStatus === "missing") {
		warnings.push("pi-subagents was not detected in active tools or packages; install it via `pi install npm:pi-subagents`.");
	} else if (report.piSubagentsStatus === "unverified") {
		warnings.push("pi-subagents was not found in global settings.json packages (ok if installed at project level).");
	}
	if (report.architectModelStatus === "missing") {
		warnings.push("subagents.agentOverrides.architect.model is unset; packaged architect will inherit subagents.defaultModel or Root's model.");
	}
	for (const tw of report.trustWarnings) warnings.push(tw);
	return warnings;
}

function ensureNestedObjects(settings: Record<string, unknown>): {
	reviewer: Record<string, unknown>;
	overrides: Record<string, unknown>;
} {
	if (!isPlainObject(settings.subagents)) settings.subagents = {};
	const subagents = settings.subagents as Record<string, unknown>;
	if (!isPlainObject(subagents.agentOverrides)) subagents.agentOverrides = {};
	const overrides = subagents.agentOverrides as Record<string, unknown>;
	if (!isPlainObject(overrides.reviewer)) overrides.reviewer = {};
	return { reviewer: overrides.reviewer as Record<string, unknown>, overrides };
}

export function applyNativeSetup(options: NativeSetupApplyOptions = {}): NativeSetupApplyResult {
	const agentDir = options.agentDir ?? resolveAgentDir();
	const homeDir = options.homeDir ?? process.env.HOME ?? process.env.USERPROFILE ?? homedir();
	const reviewerGitPath = resolve(options.reviewerGitPath ?? DEFAULT_REVIEWER_GIT_PATH);
	const settingsPath = join(agentDir, "settings.json");

	let reviewerGitExists = false;
	try {
		reviewerGitExists = existsSync(reviewerGitPath) && statSync(reviewerGitPath).isFile();
	} catch {
		reviewerGitExists = false;
	}
	if (!reviewerGitExists) {
		return {
			ok: false,
			changed: false,
			changes: [],
			warnings: [],
			error: `reviewer-git.ts not found at ${reviewerGitPath}`,
		};
	}

	const read = readSettingsFile(settingsPath);
	const beforeReport = inspectParsedSettings(
		read.parsed,
		read.status,
		read.error,
		agentDir,
		homeDir,
		settingsPath,
		reviewerGitPath,
		options.activeTools,
		options.cwd,
	);

	if (beforeReport.settingsStatus === "invalid") {
		return {
			ok: false,
			changed: false,
			changes: [],
			warnings: [],
			error: beforeReport.settingsError ?? `invalid settings file at ${settingsPath}`,
			report: beforeReport,
		};
	}
	if (beforeReport.structureErrors.length > 0) {
		return {
			ok: false,
			changed: false,
			changes: [],
			warnings: [],
			error: `refusing to overwrite malformed settings structure: ${beforeReport.structureErrors.join("; ")}`,
			report: beforeReport,
		};
	}
	if (beforeReport.reviewerToolsStatus === "forbidden") {
		return {
			ok: false,
			changed: false,
			changes: [],
			warnings: [],
			error: `refusing to patch reviewer.tools while forbidden tools remain (${beforeReport.forbiddenTools.join(", ")}); remove them manually from ${settingsPath}`,
			report: beforeReport,
		};
	}
	if (options.architectModel !== undefined && options.architectModel.trim().length === 0) {
		return {
			ok: false,
			changed: false,
			changes: [],
			warnings: [],
			error: "--architect-model must be a non-empty <provider/model> string",
			report: beforeReport,
		};
	}

	const nextSettings = structuredClone(read.parsed);
	const { reviewer, overrides } = ensureNestedObjects(nextSettings);
	const changes: string[] = [];

	if (beforeReport.reviewerGitStatus !== "ok") {
		const existing = Array.isArray(reviewer.subagentOnlyExtensions)
			? (reviewer.subagentOnlyExtensions as string[])
			: [];
		const kept = existing.filter((entry) => !isReviewerGitEntry(entry, homeDir));
		reviewer.subagentOnlyExtensions = [...kept, reviewerGitPath];
		changes.push(
			beforeReport.reviewerGitStatus === "missing"
				? `added reviewer-git.ts (${reviewerGitPath})`
				: `updated reviewer-git.ts to ${reviewerGitPath}`,
		);
	}

	if (beforeReport.reviewerToolsStatus !== "ok") {
		if (!Array.isArray(reviewer.tools)) {
			reviewer.tools = [...REVIEWER_READ_ONLY_TOOLS];
			changes.push(`set reviewer.tools to ${REVIEWER_READ_ONLY_TOOLS.join(", ")}`);
		} else {
			const tools = [...(reviewer.tools as string[])];
			if (!tools.includes("git_review")) {
				tools.push("git_review");
				reviewer.tools = tools;
				changes.push("added git_review to reviewer.tools");
			}
		}
	}

	const requestedModel = options.architectModel?.trim();
	const requestedThinking = options.architectThinking?.trim();
	if (requestedModel) {
		if (!isPlainObject(overrides.architect)) overrides.architect = {};
		const architect = overrides.architect as Record<string, unknown>;
		if (architect.model !== requestedModel) {
			architect.model = requestedModel;
			changes.push(`set architect.model to ${requestedModel}`);
		}
		if (architect.thinking === undefined) {
			const nextThinking = requestedThinking || "high";
			architect.thinking = nextThinking;
			changes.push(`set architect.thinking to ${nextThinking}`);
		} else if (requestedThinking && architect.thinking !== requestedThinking) {
			architect.thinking = requestedThinking;
			changes.push(`set architect.thinking to ${requestedThinking}`);
		}
	}

	if (changes.length === 0) {
		return {
			ok: true,
			changed: false,
			changes: [],
			warnings: buildWarnings(beforeReport),
			report: beforeReport,
		};
	}

	if (options.dryRun) {
		const simulatedReport = inspectParsedSettings(
			nextSettings,
			"ok",
			undefined,
			agentDir,
			homeDir,
			settingsPath,
			reviewerGitPath,
			options.activeTools,
			options.cwd,
		);
		return {
			ok: true,
			changed: true,
			changes,
			warnings: buildWarnings(simulatedReport),
			report: simulatedReport,
		};
	}

	mkdirSync(agentDir, { recursive: true });
	let backupPath: string | undefined;
	if (read.status === "ok" && existsSync(settingsPath)) {
		backupPath = nextBackupPath(settingsPath, options.now ?? new Date());
		copyFileSync(settingsPath, backupPath);
	}

	const tmpPath = join(agentDir, `.settings.json.tmp.${process.pid}.${randomUUID()}`);
	try {
		writeFileSync(tmpPath, `${JSON.stringify(nextSettings, null, 2)}\n`, "utf8");
		renameSync(tmpPath, settingsPath);
	} catch (error) {
		try { rmSync(tmpPath, { force: true }); } catch {}
		return {
			ok: false,
			changed: false,
			backupPath,
			changes: [],
			warnings: [],
			error: `failed to write ${settingsPath}: ${error instanceof Error ? error.message : String(error)}`,
			report: beforeReport,
		};
	}

	const afterReport = inspectNativeSetup({
		agentDir,
		homeDir,
		reviewerGitPath,
		activeTools: options.activeTools,
		cwd: options.cwd,
	});
	return {
		ok: true,
		changed: true,
		backupPath,
		changes,
		warnings: buildWarnings(afterReport),
		report: afterReport,
	};
}
