import assert from "node:assert/strict";
import { rmSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { after, test } from "node:test";
import { fakeBus, tempDir } from "./test-helpers.mjs";

const agentDir = tempDir("native-handoff-");
after(() => rmSync(agentDir, { recursive: true, force: true }));
process.env.PI_CODING_AGENT_DIR = agentDir;
process.env.PI_PLANNER_ONLY_MODE = "native";
process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
delete process.env.PI_SUBAGENT_CHILD;
const { default: plannerOnly } = await import("./index.ts");
const brief = "Preserve the source session work and next action. ".repeat(8);
const mainline = { goal: "Complete the original user task", document: ".scratch/task/README.md" };
const progress = "Completed: setup.\nRemaining: work.\nNext: continue work.";
const status = { text: "", details: {}, fleet: { version: 1, entries: [], totalActive: 0, omitted: 0 }, asyncSnapshot: { kind: "pi-subagents.async-status-snapshot", version: 1, generatedAt: 1, caps: { maxRuns: 20, maxChildrenPerNode: 8, maxDepth: 3, maxStringLength: 160, maxSerializedBytes: 32768 }, runs: [], omitted: { runs: 0, children: 0, byteLimitExceeded: false } } };

function harness() {
	const handlers = new Map(), commands = new Map(), tools = new Map(), events = fakeBus();
	const notices = [], sent = [], queued = [], editor = [];
	let active = ["read", "bash", "subagent", "subagents_enable"], branch = [], calls = 0, sessionId = "source";
	let model = { provider: "source", id: "one" }, thinking = "high", failMode = false, onGit;
	let response = { version: 1, success: true, data: status };
	const ctx = {
		cwd: "/work", hasUI: true, isIdle: () => true,
		sessionManager: { getSessionId: () => sessionId, getSessionFile: () => "/sessions/source", getBranch: () => branch },
		get model() { return model; }, get thinkingLevel() { return thinking; },
		modelRegistry: { find: (provider, id) => ({ provider, id }) },
		ui: { notify: message => notices.push(message), setStatus() {}, setEditorText: message => editor.push(message), theme: { fg: (_c, s) => s } },
		// The host dispatches extension input before accepting a user message.
		sendUserMessage: async message => {
			const input = await handlers.get("input")({ type: "input", text: message, source: "extension" }, ctx);
			if (input?.action === "handled") return;
			sent.push(message);
			await handlers.get("message_end")({ message: { role: "user", content: [{ type: "text", text: message }] } }, ctx);
		},
		newSession: async ({ setup, withSession }) => {
			calls++;
			branch = [];
			model = { provider: "default", id: "two" }; thinking = "medium";
			// Host: setup → new instance session_start → withSession.
			await setup?.({ ...ctx.sessionManager, appendCustomEntry: (customType, data) => branch.push({ type: "custom", customType, data }) });
			const next = makePi();
			plannerOnly(next);
			await handlers.get("session_start")({ reason: "new" }, ctx);
			if (failMode) await commands.get("tech-lead").handler("off", ctx);
			await withSession(ctx);
			return {};
		},
	};
	function makePi() {
		return { events, registerTool: tool => tools.set(tool.name, tool), registerCommand: (name, cmd) => commands.set(name, cmd), on: (name, fn) => handlers.set(name, fn), getActiveTools: () => active, setActiveTools: value => { active = value; }, appendEntry: (customType, data) => branch.push({ type: "custom", customType, data }), exec: async () => { await onGit?.(); return { code: 128, stdout: "", stderr: "not a repo" }; }, sendMessage: msg => notices.push(msg), sendUserMessage: msg => queued.push(msg), setModel: async next => { model = next; return true; }, setThinkingLevel: value => { thinking = value; } };
	}
	plannerOnly(makePi());
	events.on("subagents:rpc:v1:request", request => {
		if (request.method !== "status") return;
		if (typeof response === "function") return response(request);
		if (response === "throw") throw new Error("injected status error");
		if (response) events.emit(`subagents:rpc:v1:reply:${request.requestId}`, { ...response, requestId: response.requestId ?? request.requestId });
	});
	return { ctx, handlers, commands, tools, events, notices, sent, editor, queued, active: () => active, calls: () => calls, setResponse: value => { response = value; }, onGit: fn => { onGit = fn; }, failMode: value => { failMode = value; }, branch: () => branch, sessionId: value => { sessionId = value; } };
}

async function ready() {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	return h;
}
const schedule = h => h.tools.get("handoff").execute("native", { brief, progress, mainline }, undefined, undefined, h.ctx);
const submit = (h, task) => h.tools.get("handoff").execute("task", { brief, progress, mainline: task }, undefined, undefined, h.ctx);
const command = (h, text) => h.commands.get("tech-lead").handler(text, h.ctx);

test("first Native handoff validates the mainline before consuming the request", async () => {
	const h = await ready();
	for (const task of [undefined, null, {}, { goal: "  " }, { goal: "a\nb" }, { goal: "x".repeat(601) }, { goal: "ok", document: "bad.txt" }]) {
		assert.match((await submit(h, task)).content[0].text, /refused: supply mainline/);
	}
	assert.equal((await submit(h, { goal: "短任务" })).details.ok, true);
	await command(h, "mainline clear");
	assert.match(h.notices.at(-1), /pending handoff/);
	await command(h, "handoff");
	assert.match(h.sent[0], /Mainline: 短任务/);
});

test("ten replacements preserve the exact goal and document despite user turns", async () => {
	const h = await ready();
	for (let i = 0; i < 10; i++) {
		if (i) {
			await h.handlers.get("input")({ source: "interactive", text: "继续" }, h.ctx);
			await command(h, "handoff");
			for (const changed of [{ ...mainline, goal: "side task" }, { goal: mainline.goal }]) {
				assert.match((await submit(h, changed)).content[0].text, /inherit it unchanged/);
			}
		}
		assert.equal((await submit(h, i === 0 ? mainline : undefined)).details.ok, true);
		await command(h, "handoff");
		const transfer = h.branch().find(e => e.customType === "planner-only-handoff-transfer");
		assert.deepEqual(transfer.data.pending.mainline, mainline);
		assert.ok(h.sent[i].includes(`Mainline: ${mainline.goal}\nDocument: ${mainline.document}`));
		assert.ok(h.sent[i].indexOf(mainline.goal) < h.sent[i].indexOf(progress));
	}
});

test("explicit mainline changes follow the active branch, clear survives resume and old transfers need a goal", async () => {
	const h = await ready();
	await schedule(h);
	await command(h, "handoff");
	const length = h.branch().length;
	await command(h, "mainline set New objective --doc docs/long goal.md");
	await command(h, "status");
	assert.match(h.notices.at(-1), /Mainline: New objective\nDocument: docs\/long goal.md/);
	await command(h, "mainline clear");
	await h.handlers.get("session_start")({ reason: "resume" }, h.ctx);
	await command(h, "mainline");
	assert.equal(h.notices.at(-1), "Mainline: unset");
	h.branch().splice(length);
	await command(h, "mainline");
	assert.ok(h.notices.at(-1).includes(mainline.goal));
	const transfer = h.branch().find(e => e.customType === "planner-only-handoff-transfer").data;
	const { transferOf } = await import("./handoff.ts");
	transfer.pending.mainline = { goal: " " };
	assert.equal(transferOf(transfer), undefined);
	delete transfer.pending.mainline;
	assert.equal(transferOf(transfer).pending.brief, brief);
	await command(h, "handoff");
	assert.equal((await submit(h)).details.ok, false);
	await command(h, "mainline set Updated goal");
	assert.equal((await submit(h)).details.ok, true);
	await command(h, "handoff");
	assert.match(h.sent.at(-1), /Mainline: Updated goal/);
	const independent = await ready();
	assert.equal((await submit(independent)).details.ok, false);
});
const data = patch => ({ version: 1, success: true, data: { ...status, ...patch } });

test("weekly report bounds dates, matches each scheduled brief once and excludes private text", () => {
	const dir = tempDir("weekly-");
	try {
		const prompt = `[planner-only handoff] ${brief}`;
		const transfer = { customType: "planner-only-handoff-transfer", data: { pending: { brief }, prompt } };
		const rows = [
			{ customType: "planner-only-context", content: "do NOT call the handoff tool yet" },
			{ customType: "planner-only-context", content: "prepare a complete handoff brief" },
			{ message: { role: "assistant", content: [{ type: "toolCall", id: "x", name: "handoff", arguments: { brief } }] } },
			{ message: { role: "toolResult", toolName: "handoff", toolCallId: "x", content: "Handoff scheduled" } },
			transfer, transfer, { message: { role: "user", content: prompt } },
			{ timestamp: "2026-01-02T00:00:00Z", customType: "planner-only-context" },
		];
		writeFileSync(`${dir}/sample.jsonl`, rows.map(row => JSON.stringify({ timestamp: "2026-01-01T00:00:00Z", ...row })).join("\n"));
		const output = execFileSync(process.execPath, [fileURLToPath(new URL("./scripts/weekly-handoff.mjs", import.meta.url)), dir, "2026-01-01", "2026-01-02"], { encoding: "utf8" });
		assert.ok(!output.includes(brief));
		const report = JSON.parse(output);
		assert.deepEqual([report.warnings, report.idleAfterDeferred, report.transfers, report.matchedBriefs, report.matchedUserPrompts], [2, 1, 2, 1, 1]);
	} finally { rmSync(dir, { recursive: true, force: true }); }
});

test("Native records the load-time source digest and exposes it to the operator", async () => {
	const h = await ready();
	const digest = h.branch().find(e => e.customType === "planner-only-runtime").data.source;
	assert.match(digest, /^[a-f0-9]{64}$/);
	await h.commands.get("tech-lead").handler("version", h.ctx);
	assert.ok(h.notices.at(-1).endsWith(digest));
});

async function refusedCall(response) {
	const h = await ready();
	h.branch().push({ type: "message", message: { role: "assistant", content: [
		{ type: "toolCall", name: "handoff", id: "native", arguments: { brief, progress, mainline } },
	] } });
	h.setResponse(response);
	assert.match((await schedule(h)).content[0].text, /handoff-retry/);
	await h.handlers.get("agent_settled")({}, h.ctx);
	assert.equal(h.queued.length, 1);
	return h;
}

test("explicit recovery rechecks activity and preserves the source brief and progress", async () => {
	const h = await refusedCall(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	await h.commands.get("tech-lead").handler("handoff-retry", h.ctx);
	assert.equal(h.calls(), 0);
	h.setResponse(data({}));
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.calls(), 1);
	const transfer = h.branch().find(e => e.customType === "planner-only-handoff-transfer");
	assert.equal(transfer.data.pending.brief, brief);
	assert.equal(transfer.data.pending.progress, progress);
	assert.deepEqual(transfer.data.pending.mainline, mainline);
});

for (const action of ["drop", "user", "session", "branch", "wrong-id", "clear", "set", "idle"]) test(`unknown status recovery: ${action}`, async () => {
	const h = await refusedCall({ version: 1, success: false });
	if (action === "clear") await command(h, "mainline clear");
	if (action === "set") await command(h, "mainline set New task");
	if (action === "drop") await h.commands.get("tech-lead").handler("handoff drop", h.ctx);
	if (action === "user") await h.handlers.get("input")({ source: "interactive", text: "new goal" }, h.ctx);
	if (action === "session") h.sessionId("other");
	if (action === "branch") h.branch().pop();
	if (action === "wrong-id") h.branch().at(-1).message.content[0].id = "other";
	h.setResponse(data({}));
	await h.commands.get("tech-lead").handler("handoff-retry", h.ctx);
	assert.equal(h.calls(), action === "idle" ? 1 : 0);
});

test("Native tools and context warning", async () => {
	const h = await ready();
	assert.ok(h.active().includes("handoff"));
	assert.ok(!["delegate", "git_audit", "git_commit"].some(name => h.active().includes(name)));
	const event = { systemPrompt: "base", systemPromptOptions: { selectedTools: ["read", "subagent", "delegate", "git_audit", "git_commit"] } };
	await h.handlers.get("before_agent_start")(event, h.ctx);
	assert.deepEqual(event.systemPromptOptions.selectedTools, ["read", "subagent", "handoff"]);
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	assert.equal(h.notices.filter(x => x.customType === "planner-only-context").length, 1);
});

const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
const heldReply = h => {
	const request = deferred();
	h.setResponse(value => request.resolve(value));
	return async reply => {
		const value = await request.promise;
		h.events.emit(`subagents:rpc:v1:reply:${value.requestId}`, { ...reply, requestId: value.requestId });
	};
};

test("handoff cannot dispatch while schedule status is pending", async () => {
	const h = await ready();
	const reply = heldReply(h);
	const scheduled = schedule(h);
	assert.match((await schedule(h)).content[0].text, /already pending/);
	const queued = h.queued.length;
	await h.handlers.get("agent_settled")({}, h.ctx);
	assert.equal(h.queued.length, queued);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.calls(), 0);
	await reply(data({}));
	assert.equal((await scheduled).details.ok, true);
});

for (const action of ["drop", "reset", "off", "shutdown", "session-change"]) test(`late schedule reply cannot undo ${action}`, async () => {
	const h = await ready();
	const reply = heldReply(h);
	const pending = schedule(h);
	if (action === "shutdown") await h.handlers.get("session_shutdown")({}, h.ctx);
	else if (action === "session-change") h.sessionId("other");
	else if (action === "reset") await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	else await h.commands.get("tech-lead").handler(action === "drop" ? "handoff drop" : "off", h.ctx);
	await reply(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	assert.equal((await pending).details.ok, false);
	const count = h.queued.length;
	await h.handlers.get("agent_settled")({}, h.ctx);
	assert.equal(h.queued.length, count);
	h.setResponse(data({}));
	if (action !== "session-change") {
		await h.commands.get("tech-lead").handler("handoff", h.ctx);
		assert.equal(h.calls(), 0);
	}
});

for (const action of ["drop", "reset", "off"]) for (const stage of ["git", "status"]) test(`late dispatch ${stage} cannot undo ${action}`, async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	let release;
	if (stage === "git") { const gate = deferred(); h.onGit(() => gate.promise); release = () => gate.resolve(); }
	else { const reply = heldReply(h); release = () => reply(data({})); }
	const dispatch = h.commands.get("tech-lead").handler("handoff", h.ctx);
	await new Promise(resolve => setImmediate(resolve));
	if (action === "reset") await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	else await h.commands.get("tech-lead").handler(action === "drop" ? "handoff drop" : "off", h.ctx);
	await release();
	await dispatch;
	assert.equal(h.calls(), 0);
});

test("concurrent manual handoffs create only one session", async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	const gate = deferred();
	h.onGit(() => gate.promise);
	const first = h.commands.get("tech-lead").handler("handoff", h.ctx);
	const second = h.commands.get("tech-lead").handler("handoff", h.ctx);
	gate.resolve();
	await Promise.all([first, second]);
	assert.equal(h.calls(), 1);
});

for (const kind of ["success", "failure", "throw", "timeout"]) test(`status ${kind} releases listener and timer`, async () => {
	const h = await ready();
	const originalSet = globalThis.setTimeout, originalClear = globalThis.clearTimeout;
	const timers = [];
	globalThis.setTimeout = fn => { const timer = { fn, cleared: false }; timers.push(timer); return timer; };
	globalThis.clearTimeout = timer => { timer.cleared = true; };
	try {
		h.setResponse(kind === "timeout" ? undefined : kind === "throw" ? "throw" : kind === "failure" ? { version: 1, success: false } : data({}));
		const call = schedule(h);
		const request = h.events.emitted.filter(([name, value]) => name === "subagents:rpc:v1:request" && value.method === "status").at(-1)[1];
		if (kind === "timeout") timers.at(-1).fn();
		await call;
		assert.equal(h.events.listeners(`subagents:rpc:v1:reply:${request.requestId}`), 0);
		assert.equal(timers.at(-1).cleared, true);
	} finally { globalThis.setTimeout = originalSet; globalThis.clearTimeout = originalClear; }
});

test("drop discards a blocked brief without automatic dispatch", async () => {
	const h = await ready();
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	assert.equal((await schedule(h)).details.ok, false);
	await h.commands.get("tech-lead").handler("handoff drop", h.ctx);
	h.setResponse(data({}));
	const count = h.queued.length;
	await h.handlers.get("agent_settled")({}, h.ctx);
	assert.equal(h.queued.length, count);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.calls(), 0);
	assert.match(h.queued.at(-1), /Call the handoff tool/);
});

for (const [name, response] of [
	["active fleet", data({ fleet: { ...status.fleet, totalActive: 1 } })],
	["active snapshot", data({ asyncSnapshot: { ...status.asyncSnapshot, runs: [{ id: "one", kind: "subagent", label: "worker", state: "running" }] } })],
	["unknown state", data({ asyncSnapshot: { ...status.asyncSnapshot, runs: [{ id: "one", kind: "subagent", label: "worker", state: "unknown" }] } })],
	["missing snapshot", data({ asyncSnapshot: undefined })],
	["missing fleet", data({ fleet: undefined })],
	["bad version", { version: 2, success: true, data: status }],
	["foreign request", { version: 1, requestId: "foreign", success: true, data: status }],
	["failed response", { version: 1, success: false }],
	["transport throws", "throw"],
	["timeout", undefined],
]) test(`Native ${name} refuses without retaining brief`, async () => {
	const h = await ready();
	h.setResponse(response);
	const result = await schedule(h);
	assert.equal(result.details.ok, false);
	assert.match(result.content[0].text, /not kept/);
	assert.match(result.content[0].text, name.startsWith("active") ? /still running/ : /could not be confirmed/);
	await h.handlers.get("agent_settled")({}, h.ctx);
	assert.equal(h.calls(), 0);
	h.setResponse(data({}));
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.calls(), 0);
	assert.match(h.queued.at(-1), /Call the handoff tool/);
});

for (const state of ["complete", "failed", "partial", "paused", "stopped", "rejected"]) test(`Native terminal ${state} allows handoff`, async () => {
	const h = await ready();
	h.setResponse(data({ asyncSnapshot: { ...status.asyncSnapshot, runs: [{ id: "one", kind: "subagent", label: "worker", state }] } }));
	assert.equal((await schedule(h)).details.ok, true);
});

for (const response of [data({ fleet: { ...status.fleet, totalActive: 1 } }), { version: 1, success: false }]) test("Native dispatch rechecks activity", async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	h.onGit(() => h.setResponse(response));
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.calls(), 0);
	assert.ok(h.notices.some(value => typeof value === "string" && /next handoff call.*replace/i.test(value)));
	h.onGit(undefined);
	h.setResponse(data({}));
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.calls(), 1);
});

test("Native busy preserves explicit request for resubmission in off mode", async () => {
	process.env.PI_PLANNER_ONLY_HANDOFF = "off";
	try {
		const h = await ready();
		h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
		assert.equal((await schedule(h)).details.ok, false);
		h.setResponse(data({}));
		assert.equal((await schedule(h)).details.ok, true);
	} finally { process.env.PI_PLANNER_ONLY_HANDOFF = "auto"; }
});

test("Native failed dispatch brief is replaced by a new brief", async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	h.setResponse(data({}));
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	const fresh = "New work and next steps. ".repeat(12);
	const replacement = await h.tools.get("handoff").execute("new", { brief: fresh, progress }, undefined, undefined, h.ctx);
	assert.equal(replacement.details.ok, true);
	assert.match(replacement.content[0].text, /replaces/);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.ok(h.sent.at(-1).includes(fresh));
	assert.ok(!h.sent.at(-1).includes(brief));
});

test("Native confirm shows the branch goal in the context warning, notice and editor", async () => {
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	try {
		const h = harness();
		await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
		await command(h, "mainline set Original goal");
		await highContextTurn(h);
		assert.ok(h.notices.some(n => n.customType === "planner-only-context" && n.content.includes("Mainline: Original goal")));
		assert.equal((await submit(h)).details.ok, true);
		await command(h, "handoff");
		assert.match(h.editor[0], /Mainline: Original goal/);
		assert.ok(h.notices.some(n => typeof n === "string" && n.includes("Handoff ready") && n.includes("Original goal")));
	} finally { process.env.PI_PLANNER_ONLY_HANDOFF = "auto"; }
});

test("Native refuses stale mainlines during admission and dispatch", async () => {
	for (const stage of ["admission", "dispatch"]) {
		const h = await ready();
		await command(h, "mainline set Source task");
		const invalidate = () => h.branch().push({ type: "custom", customType: "planner-only-mainline", data: { version: 1, mainline: null } });
		const scheduled = submit(h);
		if (stage === "admission") invalidate();
		assert.equal((await scheduled).details.ok, stage === "dispatch");
		if (stage === "dispatch") {
			h.onGit(invalidate);
			await command(h, "handoff");
		}
		assert.equal(h.calls(), 0);
		await command(h, "mainline");
		assert.equal(h.notices.at(-1), "Mainline: unset");
	}
});

test("Native user initiated confirm sends automatically", async () => {
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	try {
		const h = await ready();
		assert.equal((await schedule(h)).details.ok, true);
		await h.commands.get("tech-lead").handler("handoff", h.ctx);
		assert.equal(h.sent.length, 1);
		assert.equal(h.editor.length, 0);
	} finally { process.env.PI_PLANNER_ONLY_HANDOFF = "auto"; }
});

test("Native handoff preserves source mode, model and thinking", async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	process.env.PI_PLANNER_ONLY_MODE = "off";
	try {
		await h.commands.get("tech-lead").handler("handoff", h.ctx);
		assert.deepEqual(h.ctx.model, { provider: "source", id: "one" });
		assert.equal(h.ctx.thinkingLevel, "high");
		assert.equal(h.branch().at(-1).data.mode, "native");
		assert.ok(h.sent.some(message => message.includes(brief)));
		assert.ok(h.sent.at(-1).includes(`## Progress against the user's goal (previous Root's account)\n${progress}`));
		assert.doesNotMatch(h.sent.at(-1), /Continue as Root under planner-only/);
		await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
		assert.equal(h.branch().at(-1).data.mode, "off", "handoff mode is consumed only once");
	} finally { process.env.PI_PLANNER_ONLY_MODE = "native"; }
});

test("mode restore failure does not send brief", async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	h.failMode(true);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.sent.length, 0);
	assert.ok(h.notices.some(value => typeof value === "string" && /retry|drop/i.test(value)));
	h.failMode(false);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.ok(h.sent.some(message => message.includes(brief)), "failed restore retains brief for retry");
});

for (const [name, response, reason] of [
	["busy", data({ fleet: { ...status.fleet, totalActive: 1 } }), /busy/],
	["failure", { version: 1, success: false, error: "SECRET" }, /unknown \(failure reply\)/],
	["transport", "throw", /unknown \(transport error\)/],
	["invalid", { version: 2, success: true, data: status }, /unknown \(invalid response\)/],
	["timeout", undefined, /unknown \(timeout after 3s\)/],
]) test(`activity diagnostics ${name} at admission, status and dispatch`, async () => {
	const h = await ready();
	const originalSet = globalThis.setTimeout, originalClear = globalThis.clearTimeout;
	if (name === "timeout") {
		globalThis.setTimeout = (fn, ms) => { assert.equal(ms, 3000); queueMicrotask(fn); return {}; };
		globalThis.clearTimeout = () => {};
	}
	try {
		h.setResponse(response);
		const admission = await schedule(h);
		assert.equal(admission.details.ok, false);
		assert.match(admission.content[0].text, reason);
		assert.doesNotMatch(admission.content[0].text, /SECRET|injected status error/);
		const before = h.events.emitted.filter(([event]) => event === "subagents:rpc:v1:request").length;
		await h.commands.get("tech-lead").handler("handoff-status", h.ctx);
		assert.match(h.notices.at(-1), reason);
		assert.equal(h.events.emitted.filter(([event]) => event === "subagents:rpc:v1:request").length, before + 1);
		h.setResponse(data({}));
		assert.equal((await schedule(h)).details.ok, true);
		h.setResponse(response);
		await h.commands.get("tech-lead").handler("handoff", h.ctx);
		assert.equal(h.calls(), 0);
		assert.match(h.notices.at(-1), reason);
		h.setResponse(data({}));
		await h.commands.get("tech-lead").handler("handoff-status", h.ctx);
		assert.match(h.notices.at(-1), /idle/);
		assert.equal(h.calls(), 0);
		await h.commands.get("tech-lead").handler("handoff", h.ctx);
		assert.equal(h.calls(), 1);
		assert.ok(h.sent.at(-1).includes(brief));
	} finally { globalThis.setTimeout = originalSet; globalThis.clearTimeout = originalClear; }
});

test("handoff-status is read-only and exact; stale notifications are harmless", async () => {
	const h = await ready();
	assert.equal((await schedule(h)).details.ok, true);
	const queued = h.queued.length, branch = [...h.branch()];
	const reply = heldReply(h);
	const pending = h.commands.get("tech-lead").handler("handoff-status", h.ctx);
	h.sessionId("changed");
	let staleNotices = 0;
	h.ctx.ui.notify = () => { staleNotices++; throw new Error("stale context"); };
	await reply(data({}));
	await pending;
	assert.equal(staleNotices, 0, "a stale result must not use the replaced session's UI");
	assert.equal(h.calls(), 0);
	assert.equal(h.queued.length, queued);
	assert.deepEqual(h.branch(), branch);
	h.ctx.ui.notify = message => h.notices.push(message);
	h.setResponse(data({}));
	const before = h.events.emitted.length;
	await h.commands.get("tech-lead").handler("handoff-status extra", h.ctx);
	assert.ok(!h.events.emitted.slice(before).some(([event]) => event === "subagents:rpc:v1:request"));
	assert.equal(h.calls(), 0);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.ok(h.sent.at(-1).includes(brief));
});

test("status is Native only and does not authorize a later admission", async () => {
	const h = await ready();
	await h.commands.get("tech-lead").handler("handoff-status", h.ctx);
	assert.match(h.notices.at(-1), /idle/);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	assert.equal((await schedule(h)).details.ok, false);
	await h.commands.get("tech-lead").handler("off", h.ctx);
	const before = h.events.emitted.filter(([event]) => event === "subagents:rpc:v1:request").length;
	await h.commands.get("tech-lead").handler("handoff-status", h.ctx);
	assert.match(h.notices.at(-1), /requires.*Native/);
	assert.equal(h.events.emitted.filter(([event]) => event === "subagents:rpc:v1:request").length, before);
});

test("malformed reply throwing during inspection fails closed and releases listener", async () => {
	const h = await ready();
	h.setResponse(request => h.events.emit(`subagents:rpc:v1:reply:${request.requestId}`, { version: 1, requestId: request.requestId, success: true, get data() { throw new Error("SECRET"); } }));
	const result = await schedule(h);
	assert.equal(result.details.ok, false);
	assert.match(result.content[0].text, /unknown \(invalid response\)/);
	assert.doesNotMatch(result.content[0].text, /SECRET/);
	const request = h.events.emitted.filter(([event]) => event === "subagents:rpc:v1:request").at(-1)[1];
	assert.equal(h.events.listeners(`subagents:rpc:v1:reply:${request.requestId}`), 0);
});

test("status notification failure after reply does not reject the command", async () => {
	const h = await ready();
	const reply = heldReply(h);
	const pending = h.commands.get("tech-lead").handler("handoff-status", h.ctx);
	h.ctx.ui.notify = () => { throw new Error("stale context"); };
	await reply(data({}));
	await assert.doesNotReject(pending);
});

test("Native context warning is busy-aware and emits one idle notice once subagents finish", async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	let warnings = h.notices.filter(x => x.customType === "planner-only-context");
	assert.equal(warnings.length, 1);
	assert.match(warnings[0].content, /do NOT call the handoff tool yet/);
	assert.doesNotMatch(warnings[0].content, /prepare a complete handoff brief/);
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	assert.equal(h.notices.filter(x => x.customType === "planner-only-context").length, 1, "repeated busy message_end must not duplicate warning");

	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 0 } }));
	h.events.emit("subagent:async-complete", { sessionId: "source", runId: "child-1" });
	await new Promise(resolve => setImmediate(resolve));
	warnings = h.notices.filter(x => x.customType === "planner-only-context");
	assert.equal(warnings.length, 2);
	assert.match(warnings[1].content, /prepare a complete handoff brief/);

	h.events.emit("subagent:async-complete", { sessionId: "source", runId: "child-2" });
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	await new Promise(resolve => setImmediate(resolve));
	assert.equal(h.notices.filter(x => x.customType === "planner-only-context").length, 2, "idle warning must not repeat after busy clears");
});

for (const action of ["reset", "shutdown", "session-change"]) test(`pending context busy probe ignores late reply after ${action}`, async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	const reply = heldReply(h);
	const pending = h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	await new Promise(resolve => setImmediate(resolve));
	if (action === "shutdown") await h.handlers.get("session_shutdown")({}, h.ctx);
	else if (action === "session-change") h.sessionId("other");
	else await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	await reply(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	await pending;
	assert.equal(h.notices.filter(x => x.customType === "planner-only-context").length, 0);
});

for (const clearedBy of ["below-threshold", "compact"]) test(`busy context warning state clears on ${clearedBy}`, async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 } } }, h.ctx);
	assert.equal(h.notices.filter(x => x.customType === "planner-only-context").length, 1);
	if (clearedBy === "compact") await h.handlers.get("session_compact")({}, h.ctx);
	else await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 50000, output: 1 } } }, h.ctx);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 0 } }));
	h.events.emit("subagent:async-complete", { sessionId: "source", runId: "child-1" });
	await new Promise(resolve => setImmediate(resolve));
	assert.equal(h.notices.filter(x => x.customType === "planner-only-context").length, 1, "cleared busy state must not emit a stale idle warning");
});

const contextWarnings = h => h.notices.filter(x => x.customType === "planner-only-context");
const highContextTurn = (h, content) => h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 1 }, ...(content ? { content } : {}) } }, h.ctx);
const tick = () => new Promise(resolve => setImmediate(resolve));

for (const probe of ["no-response", "slow-busy-reply"]) test(`unknown context busy probe (${probe}) warns as busy and keeps the idle follow-up`, async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	let reply;
	if (probe === "no-response") h.setResponse(undefined);
	else reply = heldReply(h);
	const pending = highContextTurn(h);
	if (reply) {
		await new Promise(resolve => setTimeout(resolve, 150));
		await reply(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	}
	await pending;
	let warnings = contextWarnings(h);
	assert.equal(warnings.length, 1);
	assert.match(warnings[0].content, /do NOT call the handoff tool yet/);
	assert.doesNotMatch(warnings[0].content, /prepare a complete handoff brief/);

	await highContextTurn(h);
	assert.equal(contextWarnings(h).length, 1, "repeated unknown probe must not duplicate the busy warning");

	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 0 } }));
	h.events.emit("subagent:async-complete", { sessionId: "source", runId: "child-1" });
	await tick();
	warnings = contextWarnings(h);
	assert.equal(warnings.length, 2, "confirmed idle after an unknown probe must emit the idle reminder");
	assert.match(warnings[1].content, /prepare a complete handoff brief/);
});

test("session_tree during the context warning probe does not lose the warning", async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	const reply = heldReply(h);
	const pending = highContextTurn(h);
	await tick();
	await h.handlers.get("session_tree")({}, h.ctx);
	await reply(data({}));
	await pending;
	assert.equal(contextWarnings(h).length, 0, "the stale probe itself must not send");
	await highContextTurn(h);
	assert.equal(contextWarnings(h).length, 1, "a later high-context turn must emit the warning abandoned by session_tree");
	await highContextTurn(h);
	assert.equal(contextWarnings(h).length, 1, "the re-issued warning must still be deduplicated");
});

test("late context warning probe after reset does not release a newer claim", async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	const oldReply = heldReply(h);
	const oldPending = highContextTurn(h);
	await tick();
	await h.handlers.get("session_start")({ reason: "reset" }, h.ctx);
	// The newer claim is sent without a probe (handoff off), so it stays claimed while the old probe is still pending.
	await h.commands.get("tech-lead").handler("handoff-mode off", h.ctx);
	h.setResponse(data({}));
	await highContextTurn(h);
	assert.equal(contextWarnings(h).length, 1, "the newer claim sends exactly once");
	await oldReply(data({}));
	await oldPending;
	assert.equal(contextWarnings(h).length, 1, "the stale old probe must not send");
	await h.commands.get("tech-lead").handler("handoff-mode auto", h.ctx);
	await highContextTurn(h);
	assert.equal(contextWarnings(h).length, 1, "the late old probe must not release the newer claim");
});

for (const { label, toolCall } of [
	{ label: "subagent launch", toolCall: { type: "toolCall", name: "subagent", arguments: { agent: "reviewer", task: "x" } } },
	{ label: "subagent action resume", toolCall: { type: "toolCall", name: "subagent", arguments: { action: "resume", id: "r1", message: "go" } } },
	{ label: "subagent_resume", toolCall: { type: "toolCall", name: "subagent_resume", arguments: { id: "r1", message: "go" } } },
	{ label: "subagent_workflow", toolCall: { type: "toolCall", name: "subagent_workflow", arguments: { script: "return 1" } } },
]) test(`same-turn ${label} warns as busy even when status RPC replies idle`, async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 0 } }));
	const rpcBefore = h.events.emitted.filter(([event, payload]) => event === "subagents:rpc:v1:request" && payload?.method === "status").length;
	await highContextTurn(h, [toolCall]);
	const rpcAfter = h.events.emitted.filter(([event, payload]) => event === "subagents:rpc:v1:request" && payload?.method === "status").length;
	assert.equal(rpcAfter, rpcBefore, "must not trust a pre-execution status RPC probe on a launching turn");
	let warnings = contextWarnings(h);
	assert.equal(warnings.length, 1);
	assert.match(warnings[0].content, /do NOT call the handoff tool yet/);
	assert.doesNotMatch(warnings[0].content, /prepare a complete handoff brief/);

	h.events.emit("subagent:async-complete", { sessionId: "source", runId: "child-1" });
	await tick();
	warnings = contextWarnings(h);
	assert.equal(warnings.length, 2, "idle reminder must follow once async completion confirms idle");
	assert.match(warnings[1].content, /prepare a complete handoff brief/);
});

test("already-busy context warning is not cleared on a turn launching another async subagent", async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 1 } }));
	await highContextTurn(h);
	assert.equal(contextWarnings(h).length, 1);
	assert.match(contextWarnings(h)[0].content, /do NOT call the handoff tool yet/);

	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 0 } }));
	await highContextTurn(h, [{ type: "toolCall", name: "subagent", arguments: { agent: "worker", task: "more work" } }]);
	await tick();
	assert.equal(contextWarnings(h).length, 1, "launching another async subagent must keep busy state");

	h.events.emit("subagent:async-complete", { sessionId: "source", runId: "child-2" });
	await tick();
	assert.equal(contextWarnings(h).length, 2);
	assert.match(contextWarnings(h)[1].content, /prepare a complete handoff brief/);
});

for (const { label, toolCall } of [
	{ label: "subagent status", toolCall: { type: "toolCall", name: "subagent", arguments: { action: "status" } } },
	{ label: "subagent foreground async:false", toolCall: { type: "toolCall", name: "subagent", arguments: { agent: "scout", task: "x", async: false } } },
	{ label: "subagent_workflow validate:true", toolCall: { type: "toolCall", name: "subagent_workflow", arguments: { validate: true } } },
]) test(`non-launching ${label} still probes status and warns as idle when idle`, async () => {
	const h = harness();
	await h.handlers.get("session_start")({ reason: "new" }, h.ctx);
	h.setResponse(data({ fleet: { ...status.fleet, totalActive: 0 } }));
	const rpcBefore = h.events.emitted.filter(([event, payload]) => event === "subagents:rpc:v1:request" && payload?.method === "status").length;
	await highContextTurn(h, [toolCall]);
	const rpcAfter = h.events.emitted.filter(([event, payload]) => event === "subagents:rpc:v1:request" && payload?.method === "status").length;
	assert.equal(rpcAfter, rpcBefore + 1, "non-launching call must still probe status RPC");
	const warnings = contextWarnings(h);
	assert.equal(warnings.length, 1);
	assert.match(warnings[0].content, /prepare a complete handoff brief/);
});
