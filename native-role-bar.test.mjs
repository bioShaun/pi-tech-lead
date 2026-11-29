import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
	ROLE_WIDGET_KEY,
	apportion,
	formatNativeRoleStatusBlock,
	parseNativeCostReply,
	renderNativeRoleWidgetLine,
	truncateAnsi,
	visibleWidth,
} from "./native-role-bar.ts";

const ansiTheme = {
	fg(color, text) {
		return `\x1b[38;5;${color.length}m${text}\x1b[0m`;
	},
};

const plainTheme = {
	fg: (_color, text) => text,
};

test("apportion distributes integers exactly via Hamilton largest-remainder", () => {
	assert.deepEqual(apportion([1, 1, 1], 100), [34, 33, 33]);
	assert.deepEqual(apportion([0, 0, 0], 100), [0, 0, 0]);
	assert.deepEqual(apportion([999, 1], 100), [100, 0]);
	assert.deepEqual(apportion([10, 20, 70], 10), [1, 2, 7]);
	assert.deepEqual(apportion([1, 2], 0), [0, 0]);
});

test("parseNativeCostReply aggregates children by agent and isolates corrupt child rows", () => {
	const raw = {
		version: 1,
		requestId: "req-1",
		success: true,
		data: {
			version: 1,
			childTotal: { input: 100, output: 50, cacheRead: 200, cacheWrite: 10, cost: 0.125, turns: 6 },
			unresolvedAsyncChildren: 2,
			children: [
				{ label: "Child 1", agent: "worker", usage: { input: 20, output: 10, cacheRead: 100, cacheWrite: 0, cost: 0.015, turns: 2 } },
				{ label: "Child 2", agent: "architect\n\x1b[31m", usage: { input: 60, output: 30, cacheRead: 100, cacheWrite: 10, cost: 0.1, turns: 3 } },
				{ label: "Child 3", agent: "worker", usage: { input: 20, output: 10, cacheRead: 0, cacheWrite: 0, cost: 0.01, turns: 1 } },
				// Fault injection: corrupt child row must be skipped without discarding valid siblings or childTotal.
				{ label: "Bad", agent: "scout", usage: { input: -5, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0.1 } },
				{ label: "BadNaN", agent: "reviewer", usage: { input: 1, output: 1, cacheRead: 0, cacheWrite: 0, cost: Number.NaN } },
				// Zero-usage row is ignored.
				{ label: "Zero", agent: "scout", usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0, turns: 0 } },
			],
		},
	};
	const parsed = parseNativeCostReply(raw, "req-1");
	assert.ok(parsed);
	assert.equal(parsed.tokens, 360);
	assert.equal(parsed.cost, 0.125);
	assert.equal(parsed.unresolved, 2);
	assert.equal(parsed.roles.length, 2);
	// Sorted by descending cost then tokens: architect ($0.10) before worker ($0.025).
	assert.deepEqual(parsed.roles[0], { agent: "architect [31m", runs: 1, tokens: 200, cost: 0.1, turns: 3 });
	assert.deepEqual(parsed.roles[1], { agent: "worker", runs: 2, tokens: 160, cost: 0.025, turns: 3 });

	// Envelope/childTotal fault injection returns undefined.
	assert.equal(parseNativeCostReply(raw, "wrong-id"), undefined);
	assert.equal(parseNativeCostReply({ ...raw, data: { ...raw.data, childTotal: { input: 1, output: 0, cacheRead: 0, cacheWrite: 0, cost: -1 } } }, "req-1"), undefined);
});

test("renderNativeRoleWidgetLine displays dual tok/$ bars and shares cleanly across widths", () => {
	const snap = {
		tokens: 300_000,
		cost: 0.05,
		unresolved: 1,
		roles: [
			{ agent: "architect", runs: 1, tokens: 100_000, cost: 0.04, turns: 4 },
			{ agent: "worker", runs: 2, tokens: 200_000, cost: 0.01, turns: 8 },
		],
	};
	const wide = renderNativeRoleWidgetLine(snap, plainTheme, 140);
	assert.match(wide, /tok ━{10}\s+\$ ━{10}/);
	assert.match(wide, /architect\(1\) 33%tok 80%\$/);
	assert.match(wide, /worker\(2\) 67%tok 20%\$/);
	assert.match(wide, /\+1 async/);

	// Tiny non-zero share shows <1% in legend without overflowing bar width.
	const tinySnap = {
		tokens: 1_000,
		cost: 10,
		unresolved: 0,
		roles: [
			{ agent: "architect", runs: 1, tokens: 999, cost: 9.99, turns: 1 },
			{ agent: "scout", runs: 1, tokens: 1, cost: 0.01, turns: 1 },
		],
	};
	const tinyLine = renderNativeRoleWidgetLine(tinySnap, plainTheme, 140);
	assert.match(tinyLine, /scout\(1\) <1%tok <1%\$/);

	// Zero-cost free models keep active tok bar and dim $ bar with $0 label.
	const freeSnap = {
		tokens: 10_000,
		cost: 0,
		unresolved: 0,
		roles: [
			{ agent: "worker", runs: 1, tokens: 6_000, cost: 0, turns: 2 },
			{ agent: "scout", runs: 1, tokens: 4_000, cost: 0, turns: 1 },
		],
	};
	const freeLine = renderNativeRoleWidgetLine(freeSnap, plainTheme, 140);
	assert.match(freeLine, /\$ ─{10}/);
	assert.match(freeLine, /worker\(1\) 60%tok \$0/);

	// >4 roles collapse into +N tail bucket.
	const manySnap = {
		tokens: 100,
		cost: 1,
		unresolved: 0,
		roles: [
			{ agent: "architect", runs: 1, tokens: 40, cost: 0.5, turns: 1 },
			{ agent: "worker", runs: 1, tokens: 30, cost: 0.2, turns: 1 },
			{ agent: "reviewer", runs: 1, tokens: 20, cost: 0.15, turns: 1 },
			{ agent: "scout", runs: 1, tokens: 5, cost: 0.1, turns: 1 },
			{ agent: "custom-a", runs: 1, tokens: 5, cost: 0.05, turns: 1 },
		],
	};
	const collapsed = renderNativeRoleWidgetLine(manySnap, plainTheme, 160);
	assert.match(collapsed, /\+2\(2\) 10%tok 15%\$/);

	// Width property check across narrow to wide terminals + ANSI width stripping.
	for (let width = 16; width <= 160; width++) {
		const rendered = renderNativeRoleWidgetLine(snap, ansiTheme, width);
		assert.ok(!rendered.includes("\n"), `width ${width} must be single line`);
		assert.ok(visibleWidth(rendered) <= width, `width ${width} exceeded: ${visibleWidth(rendered)}`);
	}
	assert.equal(renderNativeRoleWidgetLine({ tokens: 0, cost: 0, roles: [], unresolved: 0 }, ansiTheme, 120), "");
});

test("visibleWidth strips ANSI SGR and truncateAnsi closes open styles", () => {
	const colored = ansiTheme.fg("accent", "architect") + " 123";
	assert.equal(visibleWidth(colored), 13);
	const plainTruncated = visibleWidth(truncateAnsi(colored, 8));
	assert.equal(plainTruncated, 8);
	// Fault injection: verify visibleWidth is strictly smaller than raw ANSI length.
	assert.ok(colored.length > visibleWidth(colored));
});

test("formatNativeRoleStatusBlock formats multiline breakdown and unresolved fallback", () => {
	const block = formatNativeRoleStatusBlock({
		tokens: 292_200,
		cost: 0.048,
		unresolved: 1,
		roles: [
			{ agent: "architect", runs: 1, tokens: 95_200, cost: 0.035, turns: 4 },
			{ agent: "worker", runs: 2, tokens: 197_000, cost: 0.013, turns: 7 },
		],
	});
	assert.match(block, /Subagent roles \(recorded lower bound; shares of child usage\):/);
	assert.match(block, /architect: 1 run · ≥95\.2k tok \(33%\) · ≥\$0\.035 \(73%\)/);
	assert.match(block, /worker: 2 runs · ≥197k tok \(67%\) · ≥\$0\.013 \(27%\)/);
	assert.match(block, /unresolved async runs: 1/);

	assert.match(
		formatNativeRoleStatusBlock({ tokens: 0, cost: 0, roles: [], unresolved: 2 }),
		/Unresolved async child runs: 2\./,
	);
	assert.equal(formatNativeRoleStatusBlock({ tokens: 0, cost: 0, roles: [], unresolved: 0 }), "");
});

test("package manifest ships native-role-bar.ts", () => {
	const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8"));
	assert.ok(pkg.files.includes("native-role-bar.ts"));
	assert.equal(ROLE_WIDGET_KEY, "planner-only:subagent-roles");
});
