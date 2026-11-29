/**
 * Native subagent per-role token & cost share bar widget and status breakdown.
 *
 * Uses structural host-theme and width helpers only (no runtime import from
 * `@earendil-works/pi-tui`, mirroring `status-color.ts`).
 */
import { formatTokens } from "./format.ts";

export const ROLE_WIDGET_KEY = "planner-only:subagent-roles";

export interface NativeRoleUsage {
	agent: string;
	runs: number;
	tokens: number;
	cost: number;
	turns: number;
}

export interface NativeChildSnapshot {
	tokens: number;
	cost: number;
	roles: NativeRoleUsage[];
	unresolved: number;
}

export type RoleBarColor =
	| "accent"
	| "success"
	| "warning"
	| "mdLink"
	| "thinkingHigh"
	| "syntaxFunction"
	| "syntaxType"
	| "muted"
	| "dim"
	| "text";

export interface RoleBarTheme {
	fg(color: RoleBarColor, text: string): string;
}

const isRecord = (v: unknown): v is Record<string, unknown> => Boolean(v) && typeof v === "object" && !Array.isArray(v);
const isNonNegFinite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
const isNonNegSafeInt = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;

function sanitizeAgentName(raw: unknown): string {
	if (typeof raw !== "string") return "unknown";
	const cleaned = raw.replace(/[\x00-\x1f\x7f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 48);
	return cleaned || "unknown";
}

function readUsage(raw: unknown): { tokens: number; cost: number; turns: number } | undefined {
	if (!isRecord(raw)) return undefined;
	const { input, output, cacheRead, cacheWrite, cost, turns } = raw;
	if (!isNonNegFinite(input) || !isNonNegFinite(output) || !isNonNegFinite(cacheRead) || !isNonNegFinite(cacheWrite) || !isNonNegFinite(cost)) {
		return undefined;
	}
	return {
		tokens: input + output + cacheRead + cacheWrite,
		cost,
		turns: isNonNegSafeInt(turns) ? turns : 0,
	};
}

/**
 * Parse a `subagents:rpc:v1:request` (`method: "cost"`) reply envelope.
 * Rejects malformed envelopes or invalid `childTotal` while skipping individual
 * malformed `children[]` rows without losing valid siblings or `childTotal`.
 */
export function parseNativeCostReply(raw: unknown, expectedRequestId: string): NativeChildSnapshot | undefined {
	if (!isRecord(raw)) return undefined;
	if (raw.version !== 1 || raw.requestId !== expectedRequestId || raw.success !== true) return undefined;
	const data = raw.data;
	if (!isRecord(data) || data.version !== 1) return undefined;
	const childTotal = readUsage(data.childTotal);
	if (!childTotal) return undefined;

	const unresolved = isNonNegSafeInt(data.unresolvedAsyncChildren) ? data.unresolvedAsyncChildren : 0;
	const byAgent = new Map<string, NativeRoleUsage>();
	if (Array.isArray(data.children)) {
		for (const child of data.children) {
			if (!isRecord(child)) continue;
			const usage = readUsage(child.usage);
			if (!usage) continue;
			if (usage.tokens === 0 && usage.cost === 0 && usage.turns === 0) continue;
			const agent = sanitizeAgentName(child.agent);
			const existing = byAgent.get(agent);
			if (existing) {
				existing.runs += 1;
				existing.tokens += usage.tokens;
				existing.cost += usage.cost;
				existing.turns += usage.turns;
			} else {
				byAgent.set(agent, { agent, runs: 1, tokens: usage.tokens, cost: usage.cost, turns: usage.turns });
			}
		}
	}

	const roles = Array.from(byAgent.values()).sort((a, b) => {
		if (Math.abs(b.cost - a.cost) > 1e-12) return b.cost - a.cost;
		if (b.tokens !== a.tokens) return b.tokens - a.tokens;
		if (b.runs !== a.runs) return b.runs - a.runs;
		return a.agent.localeCompare(b.agent);
	});

	return { tokens: childTotal.tokens, cost: childTotal.cost, roles, unresolved };
}

/** Hamilton largest-remainder apportionment of non-negative values into integers summing to `targetTotal`. */
export function apportion(values: readonly number[], targetTotal: number): number[] {
	if (values.length === 0) return [];
	if (!Number.isSafeInteger(targetTotal) || targetTotal <= 0) return values.map(() => 0);
	const clean = values.map((v) => (isNonNegFinite(v) ? v : 0));
	const total = clean.reduce((sum, v) => sum + v, 0);
	if (total <= 0) return values.map(() => 0);

	const floors = new Array<number>(clean.length);
	const remainders: Array<{ index: number; rem: number; value: number }> = [];
	let allocated = 0;
	for (let i = 0; i < clean.length; i++) {
		const exact = (clean[i] / total) * targetTotal;
		const floor = Math.floor(exact);
		floors[i] = floor;
		allocated += floor;
		remainders.push({ index: i, rem: exact - floor, value: clean[i] });
	}
	remainders.sort((a, b) => {
		if (Math.abs(b.rem - a.rem) > 1e-12) return b.rem - a.rem;
		if (Math.abs(b.value - a.value) > 1e-12) return b.value - a.value;
		return a.index - b.index;
	});
	const needed = targetTotal - allocated;
	for (let i = 0; i < needed; i++) {
		floors[remainders[i].index] += 1;
	}
	return floors;
}

const SGR_REGEX = /\x1b\[[0-9;]*m/g;
const ANSI_RESET = "\x1b[0m";

function charColumns(cp: number): number {
	if (cp <= 0x1f || (cp >= 0x7f && cp <= 0x9f)) return 0;
	if ((cp >= 0x0300 && cp <= 0x036f) || (cp >= 0xfe00 && cp <= 0xfe0f) || cp === 0x200d) return 0;
	if (
		(cp >= 0x1100 && cp <= 0x115f) ||
		cp === 0x2329 || cp === 0x232a ||
		(cp >= 0x2e80 && cp <= 0x303e) ||
		(cp >= 0x3041 && cp <= 0x33ff) ||
		(cp >= 0x3400 && cp <= 0x4dbf) ||
		(cp >= 0x4e00 && cp <= 0x9fff) ||
		(cp >= 0xa000 && cp <= 0xa4cf) ||
		(cp >= 0xa960 && cp <= 0xa97f) ||
		(cp >= 0xac00 && cp <= 0xd7ff) ||
		(cp >= 0xf900 && cp <= 0xfaff) ||
		(cp >= 0xfe10 && cp <= 0xfe19) ||
		(cp >= 0xfe30 && cp <= 0xfe6f) ||
		(cp >= 0xff01 && cp <= 0xff60) ||
		(cp >= 0xffe0 && cp <= 0xffe6) ||
		(cp >= 0x1b000 && cp <= 0x1b0ff) ||
		(cp >= 0x1f300 && cp <= 0x1f9ff) ||
		(cp >= 0x20000 && cp <= 0x2fffd) ||
		(cp >= 0x30000 && cp <= 0x3fffd)
	) {
		return 2;
	}
	return 1;
}

/** Terminal cell width of text after stripping ANSI SGR sequences. */
export function visibleWidth(text: string): number {
	const plain = text.replace(SGR_REGEX, "");
	let width = 0;
	for (const ch of plain) {
		const cp = ch.codePointAt(0);
		if (cp !== undefined) width += charColumns(cp);
	}
	return width;
}

/** Truncate text with ANSI SGR sequences to fit within `maxWidth` terminal cells cleanly. */
export function truncateAnsi(text: string, maxWidth: number): string {
	if (maxWidth <= 0) return "";
	if (visibleWidth(text) <= maxWidth) return text;
	if (maxWidth === 1) return "…";

	const limit = maxWidth - 1;
	let out = "";
	let width = 0;
	let sawSgr = false;
	let i = 0;
	while (i < text.length) {
		if (text[i] === "\x1b" && text[i + 1] === "[") {
			const end = text.indexOf("m", i + 2);
			if (end !== -1 && /^[0-9;]*$/.test(text.slice(i + 2, end))) {
				out += text.slice(i, end + 1);
				sawSgr = true;
				i = end + 1;
				continue;
			}
		}
		const cp = text.codePointAt(i)!;
		const charLen = cp > 0xffff ? 2 : 1;
		const cw = charColumns(cp);
		if (width + cw > limit) break;
		out += text.slice(i, i + charLen);
		width += cw;
		i += charLen;
	}
	return sawSgr ? `${out}${ANSI_RESET}…` : `${out}…`;
}

const KNOWN_ROLE_COLORS: Record<string, RoleBarColor> = {
	architect: "accent",
	worker: "success",
	reviewer: "warning",
	scout: "mdLink",
	explorer: "mdLink",
	oracle: "thinkingHigh",
	unknown: "muted",
};
const CUSTOM_ROLE_PALETTE: readonly RoleBarColor[] = ["syntaxFunction", "syntaxType", "thinkingHigh", "muted"];

function roleColor(agent: string, customIndex: number): RoleBarColor {
	if (agent.startsWith("+")) return "muted";
	return KNOWN_ROLE_COLORS[agent] ?? CUSTOM_ROLE_PALETTE[customIndex % CUSTOM_ROLE_PALETTE.length];
}

const SHORT_NAMES: Record<string, string> = {
	architect: "arch",
	worker: "work",
	reviewer: "rev",
	scout: "scout",
	explorer: "expl",
	"planner-validator": "val",
	validator: "val",
	oracle: "ora",
};

function shortRoleName(agent: string): string {
	return SHORT_NAMES[agent] ?? (agent.length > 6 ? `${agent.slice(0, 5)}…` : agent);
}

function formatShare(value: number, total: number, pct: number, zeroLabel: string): string {
	if (total <= 0) return zeroLabel;
	if (value > 0 && pct === 0) return "<1%";
	return `${pct}%`;
}

function buildBar(values: readonly number[], total: number, colors: readonly RoleBarColor[], theme: RoleBarTheme, width: number): string {
	if (total <= 0) return theme.fg("dim", "─".repeat(width));
	const cells = apportion(values, width);
	return cells
		.map((count, i) => (count > 0 ? theme.fg(colors[i], "━".repeat(count)) : ""))
		.join("");
}

function collapseRoles(roles: readonly NativeRoleUsage[]): NativeRoleUsage[] {
	if (roles.length <= 4) return [...roles];
	const head = roles.slice(0, 3);
	const tail = roles.slice(3);
	return [
		...head,
		{
			agent: `+${tail.length}`,
			runs: tail.reduce((s, r) => s + r.runs, 0),
			tokens: tail.reduce((s, r) => s + r.tokens, 0),
			cost: tail.reduce((s, r) => s + r.cost, 0),
			turns: tail.reduce((s, r) => s + r.turns, 0),
		},
	];
}

/**
 * Render a single-line dual stacked bar (`tok` + `$`) and per-role `%` shares for `belowEditor`.
 * Returns `""` when no resolved subagent usage exists or `width <= 0`.
 */
export function renderNativeRoleWidgetLine(snapshot: NativeChildSnapshot, theme: RoleBarTheme, width: number): string {
	if (snapshot.roles.length === 0 || width <= 0) return "";
	const groups = collapseRoles(snapshot.roles);
	const tokens = groups.map((g) => g.tokens);
	const costs = groups.map((g) => g.cost);
	const totalTokens = tokens.reduce((s, v) => s + v, 0);
	const totalCost = costs.reduce((s, v) => s + v, 0);
	const tokPcts = apportion(tokens, 100);
	const costPcts = apportion(costs, 100);
	let customIdx = 0;
	const colors = groups.map((g) => {
		const isCustom = !g.agent.startsWith("+") && !(g.agent in KNOWN_ROLE_COLORS);
		return roleColor(g.agent, isCustom ? customIdx++ : 0);
	});
	const sep = theme.fg("dim", " · ");
	const asyncTag = snapshot.unresolved > 0 ? `${sep}${theme.fg("dim", `+${snapshot.unresolved} async`)}` : "";

	const renderTier = (prefix: string, tokLabel: string, costLabel: string, barWidth: number, short: boolean, showRuns: boolean, compactStats: boolean): string => {
		const tokBar = buildBar(tokens, totalTokens, colors, theme, barWidth);
		const costBar = buildBar(costs, totalCost, colors, theme, barWidth);
		const legend = groups.map((g, i) => {
			const name = short ? shortRoleName(g.agent) : g.agent;
			const nameWithRuns = showRuns ? `${name}(${g.runs})` : name;
			const tShare = formatShare(g.tokens, totalTokens, tokPcts[i], "0%");
			const cShare = formatShare(g.cost, totalCost, costPcts[i], "$0");
			const stats = compactStats
				? `${tShare}t/${cShare === "$0" ? "$0" : `${cShare}$`}`
				: showRuns
					? `${tShare}tok ${cShare === "$0" ? "$0" : `${cShare}$`}`
					: `${tShare}t ${cShare === "$0" ? "$0" : `${cShare}$`}`;
			return `${theme.fg(colors[i], "●")} ${theme.fg("text", nameWithRuns)} ${theme.fg("muted", stats)}`;
		}).join(sep);
		const bars = `${theme.fg("dim", tokLabel)}${tokBar} ${theme.fg("dim", costLabel)}${costBar}`;
		return `${prefix}${bars}  ${legend}${asyncTag}`;
	};

	const prefixFull = `${theme.fg("muted", "subagents")}  `;
	const prefixShort = `${theme.fg("muted", "sub")} `;
	const candidates = [
		renderTier(prefixFull, "tok ", " $ ", 10, false, true, false),
		renderTier(prefixFull, "tok ", " $ ", 8, false, false, false),
		renderTier(prefixShort, "tok ", " $ ", 6, true, false, true),
		renderTier(prefixShort, "t", "$", 4, true, false, true),
	];
	for (const candidate of candidates) {
		if (visibleWidth(candidate) <= width) return candidate;
	}
	return truncateAnsi(candidates.at(-1)!, width);
}

/** Multiline per-role breakdown appended to `/planner-only status` in Native mode. */
export function formatNativeRoleStatusBlock(snapshot: NativeChildSnapshot | undefined): string {
	if (!snapshot) return "";
	if (snapshot.roles.length === 0) {
		return snapshot.unresolved > 0 ? `\nUnresolved async child runs: ${snapshot.unresolved}.` : "";
	}
	const tokens = snapshot.roles.map((r) => r.tokens);
	const costs = snapshot.roles.map((r) => r.cost);
	const totalTokens = tokens.reduce((s, v) => s + v, 0);
	const totalCost = costs.reduce((s, v) => s + v, 0);
	const tokPcts = apportion(tokens, 100);
	const costPcts = apportion(costs, 100);
	const lines = snapshot.roles.map((r, i) => {
		const tPct = formatShare(r.tokens, totalTokens, tokPcts[i], "0%");
		const cPct = formatShare(r.cost, totalCost, costPcts[i], "0%");
		return `  ${r.agent}: ${r.runs} run${r.runs === 1 ? "" : "s"} · ≥${formatTokens(r.tokens)} tok (${tPct}) · ≥$${r.cost.toFixed(3)} (${cPct})`;
	});
	if (snapshot.unresolved > 0) {
		lines.push(`  unresolved async runs: ${snapshot.unresolved}`);
	}
	return `\nSubagent roles (recorded lower bound; shares of child usage):\n${lines.join("\n")}`;
}
