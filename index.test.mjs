import assert from "node:assert/strict";
import { test } from "node:test";
import { Check } from "typebox/value";
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { SUBAGENT_DELEGATION_REQUEST_EVENT, SUBAGENT_DELEGATION_RESPONSE_EVENT, SUBAGENT_DELEGATION_STARTED_EVENT } from "./subagent-delegation-contract.ts";
import { fakeBus, tempDir, usage } from "./test-helpers.mjs";

const agentDir = tempDir("ppo-agent-");
process.env.PI_CODING_AGENT_DIR = agentDir;
delete process.env.PI_PLANNER_ONLY;
delete process.env.PI_PLANNER_ONLY_MODE;
delete process.env.PI_PLANNER_ONLY_STRICT;
delete process.env.PI_SUBAGENT_CHILD;
const { default: plannerOnly, MAX_COMMIT_MESSAGE_CHARS, OFF_MARKER, MODE_PREFERENCE, HANDOFF_PREFERENCE, NATIVE_PROMPT, PlannerSession, formatTotals, plannerPrompt, rootUsageOf, initialMode, handoffMode } = await import("./index.ts");
const { HANDOFF_CHAIN_ENTRY, HANDOFF_TRANSFER_ENTRY, MODE_ENTRY } = await import("./handoff.ts");
const { ROLE_WIDGET_KEY } = await import("./native-role-bar.ts");
const { DEFAULT_REVIEWER_GIT_PATH, REVIEWER_READ_ONLY_TOOLS } = await import("./native-setup.ts");

// The heat stops the fake theme serves (grok-open colors); the expectations below are fixed points of the ramp.
const HEAT_COOL = { kind: "rgb", r: 122, g: 162, b: 247 };
const HEAT_MID = { kind: "rgb", r: 224, g: 175, b: 104 };
const HEAT_HOT = { kind: "rgb", r: 247, g: 118, b: 142 };
const statusRgb = (color) => `${color.r},${color.g},${color.b}`;
const progress = "Completed: parser tests.\nRemaining: migration.\nNext: finish migration.";

function nativeIdle(h) {
	h.events.on("subagents:rpc:v1:request", request => {
		if (request.method !== "status") return;
		h.events.emit(`subagents:rpc:v1:reply:${request.requestId}`, { version: 1, requestId: request.requestId, success: true, data: { fleet: { version: 1, entries: [], totalActive: 0, omitted: 0 }, asyncSnapshot: { kind: "pi-subagents.async-status-snapshot", version: 1, generatedAt: 1, caps: { maxRuns: 20, maxChildrenPerNode: 8, maxDepth: 3, maxStringLength: 160, maxSerializedBytes: 32768 }, runs: [], omitted: { runs: 0, children: 0, byteLimitExceeded: false } } } });
	});
}

function fakePi(initialActive = ["read", "bash", "edit", "write"], exec = async () => ({ stdout: "", stderr: "not a repo", code: 128 }), options = {}) {
	const tools = new Map();
	const handlers = new Map();
	const commands = new Map();
	const events = fakeBus();
	let active = initialActive;
	const activeToolWrites = [];
	let branch = [];
	let sessionId = "session-1";
	let activeModel = options.sourceModel === undefined ? { provider: "provider-a", id: "model-a" } : options.sourceModel;
	let activeThinking = options.unknownSourceThinking ? undefined : options.sourceThinking === undefined ? "high" : options.sourceThinking;
	let pi;
	const actionInstances = [];
	let setModelThrown = false;
	let withSessionError;
	let replacementCtx;
	const appended = [];
	let staleContext = false;
	const staleSourceAccesses = [];
	const staleSource = (name) => {
		staleSourceAccesses.push(name);
		throw new Error("This extension ctx is stale");
	};
	const notes = [];
	const statuses = [];
	const statusColors = [];
	const widgets = [];
	const sentMessages = [];
	const sentUserMessages = [];
	const queuedSteers = [];
	const queuedNextTurn = [];
	const modelRequests = [];
	const sessionCalls = [];
	const registry = options.registry ?? [{ provider: "provider-a", id: "model-a" }, { provider: "provider-b", id: "model-b" }];
	const replaced = { sent: [], editor: [], notes: [], modelRegistry: { find: (provider, id) => registry.some((m) => m.provider === provider && m.id === id) ? { provider, id } : undefined }, get model() { return activeModel; }, get thinkingLevel() { return activeThinking; }, ui: { notify: (m) => { if (options.replacementWarningThrows && /settings could not be restored/.test(m)) throw new Error("stale extension ctx after session replacement"); replaced.notes.push(m); }, setEditorText: (m) => replaced.editor.push(m) }, sendMessage: async (m) => sentMessages.push([m]), sendUserMessage: async (m) => {
		const input = await handlers.get("input")({ type: "input", text: m, source: "extension" }, replacementCtx);
		if (input?.action === "handled") return;
		replaced.sent.push(m);
		if (options.rejectAfterInput) throw new Error("send interrupted after input");
		await handlers.get("message_end")({ message: { role: "user", content: [{ type: "text", text: m }] } }, replacementCtx);
	} };
	const registrations = {
		events,
		registerTool: (t) => tools.set(t.name, t),
		registerCommand: (n, c) => commands.set(n, c),
		on: (event, h) => handlers.set(event, h),
		getActiveTools: () => active,
		setActiveTools: (next) => { activeToolWrites.push([...next]); active = next; },
		get model() { return activeModel; },
		get thinkingLevel() { return activeThinking; },
	};
	function makePi() {
		const actions = { stale: false, modelCalls: 0, appendEntryCalls: 0, lastSetModel: undefined,
			appendEntry: (customType, data) => {
				actions.appendEntryCalls++;
				const entry = { type: "custom", customType, data };
				appended.push(entry);
				branch.push(entry);
			},
			setModel: async (model) => { if (actions.stale) throw new Error("This extension ctx is stale"); actions.lastSetModel = model; actions.modelCalls++; await options.onSetModel?.(); if (options.setModelThrowOnce && !setModelThrown) { setModelThrown = true; throw new Error("setModel boom"); } if (options.setModelResult === false) return false; if (!options.setModelLies) activeModel = model; return true; },
			setThinkingLevel: (level) => { if (actions.stale) throw new Error("This extension ctx is stale"); if (!options.setThinkingLies) activeThinking = level; },
			exec, sendMessage: (...args) => { sentMessages.push(args); (args[1]?.deliverAs === "nextTurn" ? queuedNextTurn : queuedSteers).push(args[0]); }, sendUserMessage: (...args) => sentUserMessages.push(args) };
		actionInstances.push(actions);
		const api = Object.assign(Object.create(registrations), actions);
		if (!options.invalidateSource) return api;
		return new Proxy(api, { get(target, key, receiver) {
			const value = Reflect.get(target, key, receiver);
			if (typeof value !== "function") return value;
			return (...args) => {
				if (actions.stale) {
					if (key === "setModel") actions.modelCalls++;
					if (key === "appendEntry") actions.appendEntryCalls++;
					staleSource(`pi.${String(key)}`);
				}
				return value.apply(receiver, args);
			};
		} });
	}
	pi = makePi();
	plannerOnly(pi);
	const ctx = {
		cwd: "/w",
		hasUI: true,
		...(options.uiMode ? { mode: options.uiMode } : {}),
		isIdle: () => true,
		sessionManager: { getSessionId: () => sessionId, getSessionFile: () => "/sessions/previous.jsonl", getBranch: () => branch },
		newSession: async (opts) => {
			sessionCalls.push(opts);
			activeModel = options.replacementModel ?? { provider: "provider-b", id: "model-b" };
			activeThinking = options.replacementThinking ?? "medium";
			actionInstances.at(-1).stale = true;
			if (options.invalidateSource) staleContext = true;
			if (options.startReplacement) branch = [];
			pi = makePi();
			plannerOnly(pi);
			replaced.sessionManager = ctx.sessionManager;
			// Host order: setup writes the branch before session_start and withSession.
			await opts.setup?.({ ...ctx.sessionManager, appendCustomEntry: (customType, data) => {
				if (options.setupThrows) throw new Error("appendCustomEntry boom");
				branch.push({ type: "custom", customType, data });
			} });
			// Both replacement contexts use the new runner's UI, including its notifications.
			const ui = Object.assign(replaced.ui, { setStatus: ctx.ui.setStatus, theme: ctx.ui.theme });
			replacementCtx = Object.assign(Object.create(ctx), { modelRegistry: replaced.modelRegistry, ui });
			await handlers.get("session_start")({ reason: "new" }, replacementCtx);
			// Simulate commands arriving between session_start and withSession, as in the Native failMode harness.
			if (options.afterSessionStart) await options.afterSessionStart(handlers, commands, replacementCtx);
			staleContext = Boolean(options.invalidateSource || options.throwAfterReplacement);
			try { await opts.withSession(replaced); } catch (error) { withSessionError = error; throw error; }
			if (options.throwAfterReplacement) throw new Error("post-replacement boom");
			return {};
		},
		get model() { return activeModel; },
		get thinkingLevel() { return activeThinking; },
		ui: { ...(options.withWidget ? { setWidget: (k, content, opts) => widgets.push({ key: k, content, options: opts }) } : {}), setStatus: (k, v) => statuses.push(v), notify: (m) => { if (staleContext) { if (options.invalidateSource) staleSource("ctx.ui.notify"); staleContext = false; throw new Error("This extension ctx is stale"); } notes.push(m); }, theme: options.legacyTheme ? { fg: (c, s) => { statusColors.push(c); return s; } } : { fg: (c, s) => { statusColors.push(c); return s; }, style: (s, opts) => { statusColors.push(opts.fg); return s; }, colors: { accent: HEAT_COOL, warning: HEAT_MID, error: HEAT_HOT } } },
	};
	// The host's replacement context uses its own live access to the shared mock state.
	const sourceCtx = options.invalidateSource ? new Proxy(ctx, { get(target, key, receiver) {
		if (staleContext) staleSource(`ctx.${String(key)}`);
		return Reflect.get(target, key, receiver);
	} }) : ctx;
	return { get pi() { return pi; }, get withSessionError() { return withSessionError; }, get replacementCtx() { return replacementCtx; }, tools, handlers, commands, events, ctx: sourceCtx, notes, statuses, statusColors, widgets, sentMessages, sentUserMessages, sessionCalls, replaced, queuedSteers, queuedNextTurn, modelRequests, toolBoundary: () => { modelRequests.push(...queuedSteers.splice(0)); }, userRun: () => { modelRequests.push(...queuedNextTurn.splice(0)); }, active: () => active, activeToolWrites, appended, activeModel: () => activeModel, activeThinking: () => activeThinking, lastSetModel: () => actionInstances.at(-1).lastSetModel, oldModelCalls: () => actionInstances[0].modelCalls, oldAppendEntryCalls: () => actionInstances[0].appendEntryCalls, modelCalls: () => actionInstances.at(-1).modelCalls, staleSourceAccesses, setSource: (model, thinking = activeThinking) => { activeModel = model; activeThinking = thinking; }, branch: (entries) => { branch = entries; }, sessionId: (id) => { sessionId = id; } };
}

function assertStableToolRounds(rounds) {
	assert.ok(rounds.length >= 3, "tool stability checks need at least three rounds");
	for (let index = 1; index < rounds.length; index++) {
		try {
			assert.deepEqual(rounds[index], rounds[0]);
		} catch {
			throw new Error(`tool round ${index + 1} drifted`);
		}
	}
}

try {
	// Child processes load nothing.
	process.env.PI_SUBAGENT_CHILD = "1";
	assert.equal(fakePi().tools.size, 0);
	delete process.env.PI_SUBAGENT_CHILD;

	// Default fresh-session mode is native when no override, preference, or off marker exists.
	assert.equal(initialMode(), "native");
	const defaultNative = fakePi(["read", "bash", "subagents_enable", "subagent"]);
	await defaultNative.handlers.get("session_start")({ reason: "new" }, defaultNative.ctx);
	assert.deepEqual(defaultNative.appended.at(-1), { type: "custom", customType: "planner-only-mode", data: { mode: "native" } });
	assert.ok(defaultNative.active().includes("handoff"));
	assert.ok(defaultNative.active().includes("subagents_enable"));
	for (const toolName of ["delegate", "git_audit", "git_commit"]) {
		assert.ok(!defaultNative.active().includes(toolName), `default native mode must exclude ${toolName}`);
	}
	assert.deepEqual(await defaultNative.handlers.get("before_agent_start")({ systemPrompt: "BASE" }, defaultNative.ctx), { systemPrompt: `BASE\n\n${NATIVE_PROMPT}` });

	mkdirSync(dirname(OFF_MARKER), { recursive: true });
	writeFileSync(OFF_MARKER, "");
	assert.equal(initialMode(), "off");
	rmSync(OFF_MARKER, { force: true });
	assert.equal(initialMode(), "native");

	process.env.PI_PLANNER_ONLY = "1";
	assert.equal(initialMode(), "lite");
	delete process.env.PI_PLANNER_ONLY;
	assert.equal(initialMode(), "native");

	// Select Lite explicitly so the Lite-mode suite below tests Lite behavior unchanged.
	await defaultNative.commands.get("tech-lead").handler("lite", defaultNative.ctx);
	assert.equal(initialMode(), "lite");

	const h = fakePi();
	assert.deepEqual([...h.tools.keys()], ["delegate", "git_audit", "git_commit", "handoff"]);
	for (const event of ["session_before_switch", "session_before_fork", "session_before_tree"]) {
		assert.equal(await h.handlers.get(event)({}, h.ctx), undefined, `${event} permits idle session`);
	}
	// om09 run4: a 540-char message was rejected at the old 500 cap.
	assert.equal(MAX_COMMIT_MESSAGE_CHARS, 2_000);
	assert.equal(h.tools.get("git_commit").parameters.properties.message.maxLength, MAX_COMMIT_MESSAGE_CHARS);
	const briefDescription = h.tools.get("handoff").parameters.properties.brief.description;
	const handoffSchema = h.tools.get("handoff").parameters;
	assert.ok(handoffSchema.required.includes("progress"));
	assert.match(handoffSchema.properties.progress.description, /three lines/i);
	assert.match(handoffSchema.properties.progress.description, /user-visible.*remaining.*next step/i);
	for (const [value, valid] of [[undefined, false], ["", false], ["x".repeat(600), true], ["x".repeat(601), false]]) {
		assert.equal(Check(handoffSchema, { brief: "x".repeat(200), ...(value === undefined ? {} : { progress: value }) }), valid);
	}
	assert.match(briefDescription, /goal/);
	assert.match(briefDescription, /Separate user authorization \(goal, scope, acceptance criteria/);
	assert.match(briefDescription, /each with its source: a user message or a document path/);
	assert.match(briefDescription, /mark it as a Root decision/);
	assert.match(briefDescription, /exact next step/);
	assert.match(briefDescription, /Plugin-generated notices \(context warnings, subagent completion notices, and handoff wrappers\) do not themselves grant new user authorization/);
	assert.match(briefDescription, /Attribute authorization they repeat to the original user request or a user-specified document/);
	assert.match(briefDescription, /Do not dismiss content actually submitted, modified, or confirmed by the user solely because it has a \[planner-only prefix/);
	assert.ok(h.commands.has("tech-lead"));
	for (const [value, enabled] of [[undefined, undefined], ["", undefined], [" \t ", undefined], ["bogus", undefined],
		["1", true], ["true", true], [" On ", true], ["0", false], ["false", false], [" OFF ", false]]) {
		if (value === undefined) delete process.env.PI_PLANNER_ONLY;
		else process.env.PI_PLANNER_ONLY = value;
		await h.commands.get("tech-lead").handler("status", h.ctx);
		assert.equal(h.notes.at(-1).includes("overrides the marker"), enabled !== undefined, `status must reflect parsed legacy flag ${JSON.stringify(value)}`);
		assert.match(h.notes.at(-1), enabled === false ? /^tech-lead off/ : /^tech-lead on/);
	}
	process.env.PI_PLANNER_ONLY = "1";
	for (const value of ["native", "off", "bogus"]) {
		process.env.PI_PLANNER_ONLY_MODE = value;
		await h.commands.get("tech-lead").handler("status", h.ctx);
		assert.ok(h.notes.at(-1).includes(`PI_PLANNER_ONLY_MODE=${value} selects new sessions`));
		assert.doesNotMatch(h.notes.at(-1), /overrides the marker/);
	}
	process.env.PI_PLANNER_ONLY_MODE = " \t ";
	await h.commands.get("tech-lead").handler("status", h.ctx);
	assert.match(h.notes.at(-1), /PI_PLANNER_ONLY=1 overrides the marker/);
	delete process.env.PI_PLANNER_ONLY;
	delete process.env.PI_PLANNER_ONLY_MODE;
	assert.match(h.commands.get("tech-lead").description, /\bhandoff drop\b/);
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	rmSync(HANDOFF_PREFERENCE, { force: true, recursive: true });
	assert.equal(handoffMode(), "off");
	await h.commands.get("tech-lead").handler("handoff-mode", h.ctx);
	assert.match(h.notes.at(-1), /handoff mode: off \(source: default\)/);
	await h.commands.get("tech-lead").handler("handoff-mode auto", h.ctx);
	assert.equal(readFileSync(HANDOFF_PREFERENCE, "utf8"), "auto\n");
	assert.equal(handoffMode(), "auto");
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	assert.equal(handoffMode(), "confirm");
	process.env.PI_PLANNER_ONLY_HANDOFF = "off";
	assert.equal(handoffMode(), "off");
	process.env.PI_PLANNER_ONLY_HANDOFF = "Confirm";
	assert.equal(handoffMode(), "confirm");
	process.env.PI_PLANNER_ONLY_HANDOFF = "Auto";
	assert.equal(handoffMode(), "auto");
	process.env.PI_PLANNER_ONLY_HANDOFF = "CONFIRM";
	assert.equal(handoffMode(), "confirm");
	process.env.PI_PLANNER_ONLY_HANDOFF = "AUTO";
	assert.equal(handoffMode(), "auto");
	process.env.PI_PLANNER_ONLY_HANDOFF = " Confirm ";
	assert.equal(handoffMode(), "confirm");
	await h.commands.get("tech-lead").handler("handoff-mode", h.ctx);
	assert.match(h.notes.at(-1), /handoff mode: confirm \(source: env\)/);
	process.env.PI_PLANNER_ONLY_HANDOFF = "Bogus";
	assert.equal(handoffMode(), "off");
	await h.commands.get("tech-lead").handler("handoff-mode", h.ctx);
	assert.match(h.notes.at(-1), /handoff mode: off \(source: env\)/);
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	await h.commands.get("tech-lead").handler("handoff-mode invalid", h.ctx);
	assert.equal(readFileSync(HANDOFF_PREFERENCE, "utf8"), "auto\n");
	assert.match(h.notes.at(-1), /Usage: \/tech-lead handoff-mode/);
	await h.commands.get("tech-lead").handler("handoff-mode", h.ctx);
	assert.match(h.notes.at(-1), /handoff mode: auto \(source: persisted\)/);
	await h.commands.get("tech-lead").handler("status", h.ctx);
	assert.match(h.notes.at(-1), /handoff: auto \(source: persisted\)/);
	for (const [value, mode, source] of [[undefined, "auto", "persisted"], ["", "auto", "persisted"], [" \t ", "auto", "persisted"],
		[" OFF ", "off", "env"], [" Confirm ", "confirm", "env"], [" AUTO ", "auto", "env"], ["bogus", "off", "env"]]) {
		if (value === undefined) delete process.env.PI_PLANNER_ONLY_HANDOFF;
		else process.env.PI_PLANNER_ONLY_HANDOFF = value;
		assert.equal(handoffMode(), mode);
		await h.commands.get("tech-lead").handler("handoff-mode", h.ctx);
		assert.ok(h.notes.at(-1).includes(`handoff mode: ${mode} (source: ${source})`));
	}
	delete process.env.PI_PLANNER_ONLY_HANDOFF;

	// Chain status and input wiring: only input that is not extension-injected resets the chain.
	const chainEntry = (count) => ({ type: "custom", customType: "planner-only-handoff-chain", data: { version: 1, count } });
	const chainWrites = (h) => h.appended.filter((e) => e.customType === "planner-only-handoff-chain");
	h.branch([chainEntry(1)]);
	await h.commands.get("tech-lead").handler("status", h.ctx);
	assert.match(h.notes.at(-1), /chain 1\/3/);
	h.branch([{ type: "custom", customType: "planner-only-handoff-chain", data: { version: 9, count: 1 } }]);
	await h.commands.get("tech-lead").handler("status", h.ctx);
	assert.match(h.notes.at(-1), /chain \?\/3/);
	h.branch([chainEntry(2)]);
	await h.handlers.get("input")({ type: "input", text: "continue", source: "extension" }, h.ctx);
	assert.equal(chainWrites(h).length, 0, "extension input does not reset the chain");
	await h.handlers.get("input")({ type: "input", text: "continue", source: "interactive" }, h.ctx);
	assert.deepEqual(chainWrites(h).at(-1), chainEntry(0));
	h.branch([]);
	process.env.PI_PLANNER_ONLY_MODE = "off";
	const offMode = fakePi();
	await offMode.handlers.get("session_start")({ reason: "new" }, offMode.ctx);
	offMode.branch([chainEntry(2)]);
	await offMode.handlers.get("input")({ type: "input", text: "continue", source: "interactive" }, offMode.ctx);
	assert.equal(chainWrites(offMode).length, 0, "off mode writes no chain entry");
	delete process.env.PI_PLANNER_ONLY_MODE;

	rmSync(HANDOFF_PREFERENCE, { force: true });
	mkdirSync(HANDOFF_PREFERENCE, { recursive: true });
	assert.doesNotThrow(() => handoffMode());
	assert.equal(handoffMode(), "off");
	rmSync(HANDOFF_PREFERENCE, { force: true, recursive: true });

	// Prompt: appended when enabled, short, strict variant differs.
	const expectedNativePrompt = "实现和跑测试优先交给子代理（用 subagent/subagent_workflow 派单步或并行任务，勿重复调 subagent_status 轮询），自己负责拆分、检查 git diff 与测试结果。若你已掌握上下文，剩余改动与验证明确局部，且无需调查、设计测试或独立复核，可直接修改验证；新写脚本或改判定口径不算局部，否则继续委派。每次委派只交付一项可单独验收的成果，如新模块连同测试；同成果共用昂贵读取或验收的步骤合并，互不依赖的成果分开委派。按审查意见修复时，共维同一状态一致性或锁协议的项优先合并；需等新事实或用户决定的项后派。改变并发、锁协议或持久化状态一致性的交付及修复，先经独立 reviewer 审查通过后再开展后续工作；自查与测试不能代替该审查。派 reviewer 前写明待审范围、依据、Non-Goals（有方案给原文路径）和判据：仅本次改动引入且违反需求、测试或明确不变量的可查证问题判不过，其余列备注由你取舍；工具取不到的 diff 先导出给路径。复审只审修复项；实现审未过就修代码，不重审方案。拆分优先推进端到端最小纵切，未接入主链路前不过度打磨叶子。同一方案或实现连续 2 轮审查未过，或修复需计划外持久化、新协议或超 Non-Goals 加固时，停止自转交用户裁决；超 Non-Goals 建议可拒或后置。按角色分流，勿一律先规划：找位置或补上下文派 scout（产出只作上下文，不扩范围）；派 architect 前缺源码定位先派 scout 收集清单，避免让 architect 扫库；需可引用方案契约（锁定公共接口、数据/权限或模块边界，或设计分叉会改这些及验证，或长任务需留步骤与验收标准）才派 architect 写方案，首份方案不由你自写，实施另派 worker 并写明范围；其余实现派 worker，由 Root 写短 Approach。跨模块指重划边界或写契约，非改动文件数大于 2。实现路径差异由 Root 决定。勿因新任务、目标变化或既有方案卡住自动规划。高风险方案（公共接口、数据/计费/权限、删代码或测试）先经 reviewer 审方案再实施。worker 遇验证连败两次、接口不符或未敲定设计选择时纯文本交回 Root 并停止，不得自改口径或直接交用户；由 Root 决定是否派 architect 修计划，仅 Root 判不了时交用户。长任务或用户在 worker 工作时再发言，向 Root 汇报相对计划的进度，由 Root 决定结案、继续或规划；进度不交 architect。";
	await h.handlers.get("session_start")({}, h.ctx);
	assert.deepEqual(h.active(), ["read", "bash", "edit", "write", "delegate", "git_audit", "git_commit", "handoff"]);
	const injected = await h.handlers.get("before_agent_start")({ systemPrompt: "BASE" }, h.ctx);
	assert.ok(injected.systemPrompt.startsWith("BASE\n\n[PLANNER-ONLY]"));
	assert.ok(!injected.systemPrompt.includes(expectedNativePrompt));
	for (const strict of [false, true]) assert.ok(plannerPrompt(strict).length < 1_500, "prompt should stay short (cap 1,500 chars; raise only with measured benefit, issue #25)");
	// In Native mode `before_agent_start` builds Root's system prompt from
	// NATIVE_PROMPT on every turn, so the whole text is re-read each turn:
	// #55/#56 grew it from 565 to 1,125 characters; review-gate rewrite hit 1,198; #03/#07 cleanup + scout->architect gate sits at 1,176.
	const NATIVE_PROMPT_CHAR_CAP = 1_200;
	const withinNativeCap = (text) => text.length < NATIVE_PROMPT_CHAR_CAP;
	assert.ok(withinNativeCap(NATIVE_PROMPT), `native prompt should stay under ${NATIVE_PROMPT_CHAR_CAP} chars (currently ${NATIVE_PROMPT.length}; raise only with measured benefit, issue #25)`);
	// Fault injection: the same predicate must reject a prompt at the exclusive cap.
	assert.equal(withinNativeCap("x".repeat(NATIVE_PROMPT_CHAR_CAP)), false, "native prompt cap must reject a prompt at the exclusive cap");
	const usesNativeArchitect = (text) => /\barchitect\b/.test(text) && !/\boracle\b/.test(text);
	assert.ok(usesNativeArchitect(NATIVE_PROMPT), "Native prompt must name architect and omit oracle");
	assert.equal(usesNativeArchitect("architect oracle"), false, "Native role guard must reject a stray oracle reference");
	assert.equal(usesNativeArchitect("worker"), false, "Native role guard must require architect");
	const hasReviewVerdictGate = (text) => ["Non-Goals（有方案给原文路径）", "仅本次改动引入且违反需求、测试或明确不变量的可查证问题判不过", "复审只审修复项", "实现审未过就修代码，不重审方案"].every((s) => text.includes(s));
	assert.ok(hasReviewVerdictGate(NATIVE_PROMPT), "Native prompt must carry the reviewer verdict gate");
	assert.equal(hasReviewVerdictGate(NATIVE_PROMPT.replace("复审只审修复项", "")), false, "review verdict guard must catch a dropped re-review scope rule");
	const hasArchitectScoutGate = (text) => ["派 architect 前缺源码定位先派 scout 收集清单，避免让 architect 扫库", "同一方案或实现连续 2 轮审查未过"].every((s) => text.includes(s));
	assert.ok(hasArchitectScoutGate(NATIVE_PROMPT), "Native prompt must require scout before architect and stop after 2 plan/impl review failures");
	assert.equal(hasArchitectScoutGate(NATIVE_PROMPT.replace("派 architect 前缺源码定位先派 scout 收集清单，避免让 architect 扫库", "")), false, "architect-scout guard must catch a dropped scout-first rule");
	assert.equal(hasArchitectScoutGate(NATIVE_PROMPT.replace("同一方案或实现连续 2 轮审查未过", "")), false, "architect-scout guard must catch a dropped 2-round plan/impl stop rule");
	// The decision rules are user-facing documentation: the README section that states them must keep
	// the local-work exception and the first-draft rule in both languages.
	const readmeSection = (file, heading) => {
		const lines = readFileSync(new URL(file, import.meta.url), "utf8").split("\n");
		const start = lines.findIndex((line) => line.trim() === heading);
		if (start < 0) return "";
		const end = lines.findIndex((line, i) => i > start && line.startsWith("## "));
		return lines.slice(start, end < 0 ? undefined : end).join("\n");
	};
	const statesDecisionRule = (section, phrases) => phrases.every((phrase) => section.includes(phrase));
	const EN_DECISION_RULE = ["writing a new script or changing decision criteria does not count as local", "Root does not write the first draft of that plan itself"];
	const ZH_DECISION_RULE = ["新写脚本或改判定口径不算局部", "此时首份方案不由你自写"];
	const enDecisionSection = readmeSection("./README.md", "## How Root decides");
	const zhDecisionSection = readmeSection("./README.zh-CN.md", "## Root 如何分流");
	assert.ok(statesDecisionRule(enDecisionSection, EN_DECISION_RULE), "README must state the local-work exception and the first-draft rule");
	assert.ok(statesDecisionRule(zhDecisionSection, ZH_DECISION_RULE), "README.zh-CN must state the local-work exception and the first-draft rule");
	assert.equal(statesDecisionRule(enDecisionSection.replace(EN_DECISION_RULE[1], ""), EN_DECISION_RULE), false, "decision-rule guard must catch a dropped first-draft rule");
	assert.equal(statesDecisionRule(zhDecisionSection.replace(ZH_DECISION_RULE[1], ""), ZH_DECISION_RULE), false, "decision-rule guard must catch a dropped first-draft rule");
	assert.match(plannerPrompt(false), /"validator" runs checks and writes nothing/);
	assert.match(plannerPrompt(true), /"validator" runs checks and writes nothing/);
	assert.match(plannerPrompt(true), /Strict mode/);
	const { loadLimits } = await import("./delegate.ts");
	assert.match(plannerPrompt(false), /A child has 10 minutes\. Do not delegate work that needs longer/);
	assert.match(plannerPrompt(false, loadLimits({ PI_PLANNER_ONLY_TIMEOUT_MS: "300000" })), /A child has 5 minutes\./);
	assert.match(plannerPrompt(false, loadLimits({ PI_PLANNER_ONLY_TIMEOUT_MS: "1234" })), /A child has 1\.234 seconds\./);
	assert.match(plannerPrompt(false), /pass `cwd` to delegate, git_audit, and git_commit/);
	assert.match(plannerPrompt(false), /report or last tool results \(a timed-out child returns them\)/);
	assert.match(plannerPrompt(false), /Before reverting or reporting a child's change, check it against your task/);
	assert.match(plannerPrompt(false), /commit with git_commit: pass paths when the work tree has unrelated changes/);
	assert.match(plannerPrompt(false), /explorer.*reading-heavy.*logs\/transcripts.*findings only/);
	assert.match(plannerPrompt(false), /"reviewer" has no shell; review uncommitted changes before git_commit\./);
	assert.match(plannerPrompt(false), /You plan and review; children do most work via `delegate`\./);
	assert.match(plannerPrompt(false), /role combinations are in the delegate description/);
	assert.match(plannerPrompt(false), /fails, times out, or reports BLOCKED.*delegate a corrected task.*last tool results.*before doing the work yourself/);
	assert.match(plannerPrompt(false), /Children see only `task` and cannot ask mid-run/);
	assert.match(plannerPrompt(false), /Children see only `task` and cannot ask mid-run.*Decide scope, public interfaces, cross-module approach, and data flow first.*explorer first only when unknown facts could change those decisions or the split.*local search, adjacent code, and tests stay with the executor/);
	assert.match(plannerPrompt(false), /One delegation = one deliverable checkable on its own; fold setup in; merge edits sharing a check/);
	assert.match(plannerPrompt(false), /reports BLOCKED, first decide why, then delegate a corrected task/);
	assert.match(plannerPrompt(false), /add context, settle the interface, split only if too big/);
	assert.match(plannerPrompt(true), /Decide scope, public interfaces, cross-module approach/);
	assert.match(plannerPrompt(true), /reports BLOCKED, first decide why/);
	assert.match(plannerPrompt(true), /add context, settle the interface, split only if too big/);
	assert.match(h.tools.get("delegate").parameters.properties.role.description, /logs, or transcripts and return findings/);
	assert.match(h.tools.get("delegate").parameters.properties.task.description, /goal as an observable result.*what must not change.*decisions already made \(public interfaces, implementation approach, existing code to reuse; pseudocode only where a key algorithm is still ambiguous\).*acceptance with key edge cases.*exact check command and expected result/);
	assert.match(h.tools.get("delegate").parameters.properties.task.description, /Ask only for checks that finish well within the child's time limit; keep long jobs \(full pipelines, large data processing\) out of the task and run them outside delegation/);
	assert.match(h.tools.get("delegate").parameters.properties.role.description, /no shell, sees files and uncommitted changes \(review before committing\)/);
	assert.match(h.tools.get("delegate").parameters.properties.role.description, /subagentOnlyExtensions.*git_review.*full SHA.*overview.*every file.*all pages.*INCOMPLETE/);
	assert.match(h.tools.get("delegate").description, /Worth it for multi-file work or long reading; outside strict mode, do small tasks \(about ≤2 files\) yourself\./);
	assert.match(h.tools.get("delegate").description, /Batch calls in one message only when independent and lock-compatible.*independent explorers may run together.*still-needed validator may join a reviewer only if the reviewer needs no check result.*checks change no source.*do not batch worker and validator in one repository, where the second is refused and counted/);
	assert.match(h.tools.get("delegate").description, /Deliverables that require writing files \(scripts, reports, output files\) go to worker/);
	assert.match(h.tools.get("delegate").description, /start the run as a background job that returns immediately with the job id, output path, and completion condition/);
	assert.match(h.tools.get("delegate").description, /after the run finishes, delegate acceptance separately/);
	assert.match(h.tools.get("delegate").description, /one bounded status check per job at a time; do not repeat identical wait commands/);
	assert.match(h.tools.get("delegate").description, /"completed" result only means the child run ended; in your reply distinguish implementation done, checks passed, and real run passed/);
	assert.match(h.tools.get("delegate").parameters.properties.role.description, /validator: run existing checks only, writes no files/);
	assert.match(h.tools.get("delegate").parameters.properties.role.description, /for committed changes use base to supply the complete range diff/);
	assert.equal(h.tools.get("delegate").parameters.properties.base.type, "string");
	assert.match(h.tools.get("delegate").parameters.properties.cwd.description, /the diff summary uses it, and the lock covers its whole repository\./);
	assert.match(plannerPrompt(false), /Do small things yourself \(about ≤2 files/);
	process.env.PI_PLANNER_ONLY_TIMEOUT_MS = "300000";
	assert.match((await h.handlers.get("before_agent_start")({ systemPrompt: "BASE" }, h.ctx)).systemPrompt, /A child has 5 minutes\./);
	delete process.env.PI_PLANNER_ONLY_TIMEOUT_MS;

	// Strict mode blocks only edit/write/bash, and only when enabled.
	const toolCall = h.handlers.get("tool_call");
	assert.equal(await toolCall({ toolName: "bash" }, h.ctx), undefined);
	process.env.PI_PLANNER_ONLY_STRICT = "1";
	for (const toolName of ["edit", "write", "bash"]) assert.equal((await toolCall({ toolName }, h.ctx)).block, true);
	assert.equal(await toolCall({ toolName: "read" }, h.ctx), undefined);
	assert.equal(await toolCall({ toolName: "delegate" }, h.ctx), undefined);

	// Env off wins over strict; tools are hidden and no prompt is added.
	process.env.PI_PLANNER_ONLY = "0";
	assert.equal(await toolCall({ toolName: "bash" }, h.ctx), undefined);
	assert.equal(await h.handlers.get("before_agent_start")({ systemPrompt: "BASE" }, h.ctx), undefined);
	assert.deepEqual(h.active(), ["read", "bash", "edit", "write"]);
	delete process.env.PI_PLANNER_ONLY;
	delete process.env.PI_PLANNER_ONLY_STRICT;

	// /tech-lead off|on toggles the marker file.
	await h.commands.get("tech-lead").handler("off", h.ctx);
	assert.ok(existsSync(OFF_MARKER));
	assert.match(h.notes.at(-1), /^tech-lead off/);
	assert.ok(!h.active().includes("delegate"));
	await h.commands.get("tech-lead").handler("on", h.ctx);
	assert.ok(!existsSync(OFF_MARKER));
	assert.ok(h.active().includes("delegate"));

	const brief = "Continue the parser migration in this repository. Goal: finish the streaming parser. Decisions: preserve the public API and avoid dependencies. Constraints: TypeScript, existing tests, no commits. Relevant files: index.ts and index.test.mjs. Done: analysis and initial implementation. Open: validate edge cases and update tests. Exact next step: inspect parser tests, implement missing cases, then run npm run test:release.";
	for (const value of [undefined, "", "x".repeat(601), 42]) {
		for (const pending of [false, true]) {
			const check = fakePi();
			const tool = check.tools.get("handoff");
			await check.commands.get("tech-lead").handler("handoff", check.ctx);
			if (pending) assert.equal((await tool.execute("existing", { brief, progress }, undefined, undefined, check.ctx)).details.ok, true);
			const refused = await tool.execute("invalid-progress", { brief, ...(value === undefined ? {} : { progress: value }) }, undefined, undefined, check.ctx);
			assert.equal(refused.details.ok, false, `invalid progress ${String(value)} must be refused`);
			assert.match(refused.content[0].text, /^Handoff refused: .*progress/i);
			await check.handlers.get("agent_settled")({}, check.ctx);
			assert.equal(check.sentUserMessages.filter(([message]) => message === "/tech-lead handoff").length, pending ? 1 : 0);
			if (pending) {
				await check.commands.get("tech-lead").handler("handoff", check.ctx);
				assert.ok(check.replaced.sent[0].includes(progress));
			}
		}
	}
	{
		const check = fakePi();
		await check.commands.get("tech-lead").handler("handoff", check.ctx);
		assert.equal((await check.tools.get("handoff").execute("max-progress", { brief, progress: "x".repeat(600) }, undefined, undefined, check.ctx)).details.ok, true);
	}
	const gate = fakePi();
	const gateTool = gate.tools.get("handoff");
	const unrequestedRefusal = await gateTool.execute("small-unrequested", { brief, progress }, undefined, undefined, gate.ctx);
	assert.equal(unrequestedRefusal.details.ok, false);
	assert.match(unrequestedRefusal.content[0].text, /user did not request a handoff and self-initiated handoff is off/);
	await gate.commands.get("tech-lead").handler("handoff", gate.ctx);
	assert.equal((await gateTool.execute("manual-request", { brief, progress }, undefined, undefined, gate.ctx)).details.ok, true);
	await gate.commands.get("tech-lead").handler("handoff", gate.ctx);
	await gate.handlers.get("session_start")({}, gate.ctx);
	const secondSmallCall = await gateTool.execute("after-handoff", { brief, progress }, undefined, undefined, gate.ctx);
	assert.equal(secondSmallCall.details.ok, false);
	// Default (off): high context alone does not let Root self-initiate.
	const highOff = fakePi();
	await highOff.handlers.get("session_start")({}, highOff.ctx);
	await highOff.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200_000, output: 0, cacheRead: 0, cacheWrite: 0 } } }, highOff.ctx);
	const highOffRefusal = await highOff.tools.get("handoff").execute("high-off", { brief, progress }, undefined, undefined, highOff.ctx);
	assert.equal(highOffRefusal.details.ok, false);
	assert.match(highOffRefusal.content[0].text, /self-initiated handoff is off/);
	process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
	const lowAuto = fakePi();
	const lowAutoRefusal = await lowAuto.tools.get("handoff").execute("low-auto", { brief, progress }, undefined, undefined, lowAuto.ctx);
	assert.match(lowAutoRefusal.content[0].text, /below the 150k threshold, and the user did not request a handoff/);
	const high = fakePi();
	await high.handlers.get("session_start")({}, high.ctx);
	await high.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200_000, output: 0, cacheRead: 0, cacheWrite: 0 } } }, high.ctx);
	assert.equal((await high.tools.get("handoff").execute("high-context", { brief, progress }, undefined, undefined, high.ctx)).details.ok, true);
	assert.match(high.sentMessages[0][0].content, /prepare a complete handoff brief with the handoff tool/);
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	const handoffTool = h.tools.get("handoff");
	assert.equal((await handoffTool.execute("short", { brief: "too short", progress }, undefined, undefined, h.ctx)).details.ok, false);
	assert.deepStrictEqual(await handoffTool.execute("no-ui", { brief, progress }, undefined, undefined, { ...h.ctx, hasUI: false }), {
		content: [{ type: "text", text: "Handoff refused: a UI session is required." }],
		details: { ok: false },
	});
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal((await handoffTool.execute("handoff-1", { brief, progress, cwd: "repo" }, undefined, undefined, h.ctx)).details.ok, true);
	assert.equal((await handoffTool.execute("handoff-2", { brief, progress }, undefined, undefined, h.ctx)).details.ok, false);
	await h.handlers.get("agent_settled")({}, h.ctx);
	assert.deepEqual(h.sentUserMessages.at(-1), ["/tech-lead handoff", { expandPromptTemplates: true }]);
	await h.commands.get("tech-lead").handler("handoff", h.ctx);
	assert.equal(h.sessionCalls.at(-1).parentSession, "/sessions/previous.jsonl");
	assert.ok(h.replaced.sent.at(-1).startsWith("[planner-only handoff] You are the new Root session."));
	assert.match(h.replaced.sent.at(-1), /## Brief/);
	assert.match(h.replaced.sent.at(-1), /Facts from the previous session/);
	assert.match(h.replaced.sent.at(-1), /Not inside a git work tree/);
	assert.match(h.replaced.sent.at(-1), /Continue the parser migration/);
	assert.deepEqual(h.ctx.model, { provider: "provider-a", id: "model-a" }, "replacement brief must use the source model, not its configured default");
	assert.equal(h.oldModelCalls(), 0, "restoration must use the fresh Pi instance");
	const gitFacts = fakePi(undefined, async (_cmd, args) => {
		if (args[0] === "--version") return { stdout: "git version 2.43.0", stderr: "", code: 0 };
		if (args.includes("--is-inside-work-tree")) return { stdout: "true", stderr: "", code: 0 };
		if (args.includes("status")) return { stdout: " M index.ts\n?? new.ts\n", stderr: "", code: 0 };
		if (args.includes("log")) return { stdout: "abc123 latest change\n", stderr: "", code: 0 };
		return { stdout: "", stderr: "", code: 0 };
	});
	await gitFacts.commands.get("tech-lead").handler("handoff", gitFacts.ctx);
	await gitFacts.tools.get("handoff").execute("facts", { brief, progress, cwd: "repo" }, undefined, undefined, gitFacts.ctx);
	await gitFacts.commands.get("tech-lead").handler("handoff", gitFacts.ctx);
	assert.match(gitFacts.replaced.sent[0], /M index.ts/);
	assert.match(gitFacts.replaced.sent[0], /abc123 latest change/);
	assert.match(gitFacts.replaced.sent[0], /Repository \(git facts below\): \/w\/repo/);
	// Handoff facts truncate a long status: first 30 lines plus "… N more"; empty stays "(clean)".
	const longStatus = Array.from({ length: 40 }, (_, i) => ` M file${i}.ts`).join("\n") + "\n";
	const truncFacts = fakePi(undefined, async (_cmd, args) => {
		if (args[0] === "--version") return { stdout: "git version 2.43.0", stderr: "", code: 0 };
		if (args.includes("--is-inside-work-tree")) return { stdout: "true", stderr: "", code: 0 };
		if (args.includes("status")) return { stdout: longStatus, stderr: "", code: 0 };
		if (args.includes("log")) return { stdout: "abc123 latest change\n", stderr: "", code: 0 };
		return { stdout: "", stderr: "", code: 0 };
	});
	await truncFacts.commands.get("tech-lead").handler("handoff", truncFacts.ctx);
	await truncFacts.tools.get("handoff").execute("facts-trunc", { brief, progress, cwd: "repo" }, undefined, undefined, truncFacts.ctx);
	await truncFacts.commands.get("tech-lead").handler("handoff", truncFacts.ctx);
	assert.match(truncFacts.replaced.sent[0], / M file0\.ts/);
	assert.match(truncFacts.replaced.sent[0], / M file29\.ts/);
	assert.match(truncFacts.replaced.sent[0], /… 10 more/);
	assert.doesNotMatch(truncFacts.replaced.sent[0], / M file30\.ts/);
	const cleanFacts = fakePi(undefined, async (_cmd, args) => {
		if (args[0] === "--version") return { stdout: "git version 2.43.0", stderr: "", code: 0 };
		if (args.includes("--is-inside-work-tree")) return { stdout: "true", stderr: "", code: 0 };
		if (args.includes("status")) return { stdout: "", stderr: "", code: 0 };
		if (args.includes("log")) return { stdout: "abc123 latest change\n", stderr: "", code: 0 };
		return { stdout: "", stderr: "", code: 0 };
	});
	await cleanFacts.commands.get("tech-lead").handler("handoff", cleanFacts.ctx);
	await cleanFacts.tools.get("handoff").execute("facts-clean", { brief, progress, cwd: "repo" }, undefined, undefined, cleanFacts.ctx);
	await cleanFacts.commands.get("tech-lead").handler("handoff", cleanFacts.ctx);
	assert.match(cleanFacts.replaced.sent[0], /\(clean\)/);
	const cancelled = fakePi();
	let cancelSession = true;
	const hostNewSession = cancelled.ctx.newSession;
	// Host: setup → new instance session_start → withSession.
	cancelled.ctx.newSession = async (opts) => { if (cancelSession) { cancelled.sessionCalls.push(opts); return { cancelled: true }; } return hostNewSession(opts); };
	await cancelled.commands.get("tech-lead").handler("handoff", cancelled.ctx);
	await cancelled.tools.get("handoff").execute("cancel", { brief, progress }, undefined, undefined, cancelled.ctx);
	await cancelled.commands.get("tech-lead").handler("handoff", cancelled.ctx);
	assert.match(cancelled.notes.at(-1), /handoff cancelled/);
	await cancelled.handlers.get("agent_settled")({}, cancelled.ctx);
	assert.equal(cancelled.sentUserMessages.length, 1);
	cancelSession = false;
	await cancelled.commands.get("tech-lead").handler("handoff", cancelled.ctx);
	assert.equal(cancelled.sessionCalls.length, 2);
	assert.match(cancelled.replaced.sent.at(-1), /Continue the parser migration/);
	await cancelled.tools.get("handoff").execute("drop", { brief, progress }, undefined, undefined, cancelled.ctx);
	await cancelled.commands.get("tech-lead").handler("handoff drop", cancelled.ctx);
	assert.match(cancelled.notes.at(-1), /handoff dropped/);
	const thrown = fakePi();
	thrown.ctx.newSession = async () => { throw new Error("new session boom"); };
	await thrown.commands.get("tech-lead").handler("handoff", thrown.ctx);
	await thrown.tools.get("handoff").execute("throw", { brief, progress }, undefined, undefined, thrown.ctx);
	await assert.doesNotReject(thrown.commands.get("tech-lead").handler("handoff", thrown.ctx));
	assert.match(thrown.notes.at(-1), /handoff failed/);
	await thrown.handlers.get("agent_settled")({}, thrown.ctx);
	assert.equal(thrown.sentUserMessages.length, 1);
	const postReplacementThrow = fakePi(undefined, undefined, { throwAfterReplacement: true });
	await postReplacementThrow.commands.get("tech-lead").handler("handoff", postReplacementThrow.ctx);
	await postReplacementThrow.tools.get("handoff").execute("post-replacement", { brief, progress }, undefined, undefined, postReplacementThrow.ctx);
	await postReplacementThrow.commands.get("tech-lead").handler("handoff", postReplacementThrow.ctx);
	const afterPostThrow = postReplacementThrow.sessionCalls.length;
	assert.equal(postReplacementThrow.replaced.sent.length, 1, "the brief was delivered before the host threw");
	assert.match(postReplacementThrow.replaced.sent[0], /Continue the parser migration/);
	await postReplacementThrow.handlers.get("agent_settled")({}, postReplacementThrow.ctx);
	assert.equal(postReplacementThrow.sessionCalls.length, afterPostThrow, "successful delivery must not be retried automatically");
	await postReplacementThrow.commands.get("tech-lead").handler("handoff", postReplacementThrow.ctx);
	assert.equal(postReplacementThrow.replaced.sent.length, 1, "post-delivery host errors must not make the original brief resendable");
	assert.equal(postReplacementThrow.sessionCalls.length, afterPostThrow, "the next command requests a fresh brief");
	const postRootThrow = fakePi(undefined, undefined, { throwAfterReplacement: true });
	process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
	postRootThrow.branch([chainEntry(1)]);
	await postRootThrow.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, postRootThrow.ctx);
	await postRootThrow.tools.get("handoff").execute("post-root", { brief, progress }, undefined, undefined, postRootThrow.ctx);
	await postRootThrow.commands.get("tech-lead").handler("handoff", postRootThrow.ctx);
	assert.equal(postRootThrow.replaced.sent.length, 1);
	assert.equal(chainWrites(postRootThrow).at(-1).data.count, 2, "a post-delivery host error must not roll back the chain");
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	const uncertain = fakePi();
	uncertain.replaced.sendUserMessage = async message => { uncertain.replaced.sent.push(message); throw new Error("send interrupted"); };
	await uncertain.commands.get("tech-lead").handler("handoff", uncertain.ctx);
	await uncertain.tools.get("handoff").execute("uncertain", { brief, progress }, undefined, undefined, uncertain.ctx);
	await uncertain.commands.get("tech-lead").handler("handoff", uncertain.ctx);
	assert.equal(uncertain.replaced.sent.length, 1);
	assert.ok(uncertain.replaced.notes.some(note => /delivery could not be confirmed.*check the session.*duplicate/i.test(note)));
	assert.ok(!uncertain.replaced.notes.some(note => /brief was not sent/.test(note)));
	const modelStarted = Promise.withResolvers(), releaseModel = Promise.withResolvers();
	const lateHandoff = fakePi(undefined, undefined, { onSetModel: async () => { modelStarted.resolve(); await releaseModel.promise; throw new Error("late failure"); } });
	await lateHandoff.commands.get("tech-lead").handler("handoff", lateHandoff.ctx);
	await lateHandoff.tools.get("handoff").execute("late", { brief, progress }, undefined, undefined, lateHandoff.ctx);
	const lateDispatch = lateHandoff.commands.get("tech-lead").handler("handoff", lateHandoff.ctx);
	await modelStarted.promise;
	const newer = fakePi();
	newer.branch([chainEntry(7)]);
	releaseModel.resolve();
	await lateDispatch;
	await newer.commands.get("tech-lead").handler("status", newer.ctx);
	assert.match(newer.notes.at(-1), /chain 7\/3/, "late failure cannot alter the newer session chain");
	await newer.commands.get("tech-lead").handler("handoff", newer.ctx);
	assert.equal(newer.sessionCalls.length, 0, "a late failure cannot transfer an old brief to the newer owner");
	assert.match(newer.sentUserMessages.at(-1)[0], /Call the handoff tool/);
	const cancelStarted = Promise.withResolvers(), releaseCancel = Promise.withResolvers();
	const cancelledReplacement = fakePi(undefined, undefined, { onSetModel: async () => { cancelStarted.resolve(); await releaseCancel.promise; } });
	await cancelledReplacement.commands.get("tech-lead").handler("handoff", cancelledReplacement.ctx);
	await cancelledReplacement.tools.get("handoff").execute("cancel-replacement", { brief, progress }, undefined, undefined, cancelledReplacement.ctx);
	const cancelledDispatch = cancelledReplacement.commands.get("tech-lead").handler("handoff", cancelledReplacement.ctx);
	await cancelStarted.promise;
	await cancelledReplacement.commands.get("tech-lead").handler("handoff drop", cancelledReplacement.ctx);
	releaseCancel.resolve();
	await cancelledDispatch;
	assert.equal(cancelledReplacement.replaced.sent.length, 0, "a cancelled replacement cannot send after model restoration finishes");
	for (const outcome of ["resolve", "reject"]) {
		const started = Promise.withResolvers(), release = Promise.withResolvers();
		process.env.PI_PLANNER_ONLY_MODE = "native";
		const check = fakePi(undefined, undefined, { startReplacement: true, onSetModel: async () => { started.resolve(); await release.promise; if (outcome === "reject") throw new Error("late model failure"); } });
		nativeIdle(check);
		process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
		check.branch([chainEntry(2)]);
		await check.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, check.ctx);
		assert.equal((await check.tools.get("handoff").execute(`root-${outcome}`, { brief, progress }, undefined, undefined, check.ctx)).details.ok, true);
		const dispatch = check.commands.get("tech-lead").handler("handoff", check.ctx);
		await started.promise;
		assert.deepEqual(chainWrites(check).map(entry => entry.data.count), [2], "session_start inherits the source chain before delivery");
		await check.commands.get("tech-lead").handler("handoff drop", check.ctx);
		release.resolve();
		await dispatch;
		assert.equal(check.replaced.sent.length, 0);
		assert.equal(chainWrites(check).at(-1).data.count, 2, `cancelled Root ${outcome} must not advance the chain`);
		const beforeRetry = check.sessionCalls.length;
		await check.commands.get("tech-lead").handler("handoff", check.ctx);
		assert.equal(check.sessionCalls.length, beforeRetry, "cancelled brief must not be retried");
		assert.match(check.sentUserMessages.at(-1)[0], /Call the handoff tool/);
		delete process.env.PI_PLANNER_ONLY_HANDOFF;
		delete process.env.PI_PLANNER_ONLY_MODE;
	}
	for (const outcome of ["resolve", "reject"]) {
		const started = Promise.withResolvers(), release = Promise.withResolvers();
		process.env.PI_PLANNER_ONLY_MODE = "native";
		const check = fakePi(undefined, undefined, { startReplacement: true, onSetModel: async () => { started.resolve(); await release.promise; if (outcome === "reject") throw new Error("late model failure"); } });
		nativeIdle(check);
		process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
		check.branch([chainEntry(2)]);
		await check.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, check.ctx);
		await check.tools.get("handoff").execute(`user-input-${outcome}`, { brief, progress }, undefined, undefined, check.ctx);
		const dispatch = check.commands.get("tech-lead").handler("handoff", check.ctx);
		await started.promise;
		await check.handlers.get("input")({ type: "input", text: "new user input", source: "interactive" }, check.ctx);
		release.resolve();
		await dispatch;
		assert.equal(chainWrites(check).at(-1).data.count, 0, `late ${outcome} must preserve a user chain reset`);
		assert.equal(check.replaced.sent.length, 0);
		const beforeRetry = check.sessionCalls.length;
		await check.commands.get("tech-lead").handler("handoff", check.ctx);
		assert.equal(check.sessionCalls.length, beforeRetry, "old brief must not be retryable after a user turn");
		delete process.env.PI_PLANNER_ONLY_HANDOFF;
		delete process.env.PI_PLANNER_ONLY_MODE;
	}
	const newPendingStarted = Promise.withResolvers(), releaseNewPending = Promise.withResolvers();
	let modelAttempts = 0;
	process.env.PI_PLANNER_ONLY_MODE = "native";
	const newPending = fakePi(undefined, undefined, { startReplacement: true, onSetModel: async () => { if (modelAttempts++ === 0) { newPendingStarted.resolve(); await releaseNewPending.promise; throw new Error("late old failure"); } } });
	nativeIdle(newPending);
	process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
	newPending.branch([chainEntry(2)]);
	await newPending.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, newPending.ctx);
	await newPending.tools.get("handoff").execute("old-root", { brief, progress }, undefined, undefined, newPending.ctx);
	const oldDispatch = newPending.commands.get("tech-lead").handler("handoff", newPending.ctx);
	await newPendingStarted.promise;
	await newPending.commands.get("tech-lead").handler("handoff drop", newPending.ctx);
	await newPending.handlers.get("input")({ type: "input", text: "new instruction", source: "interactive" }, newPending.ctx);
	await newPending.commands.get("tech-lead").handler("handoff", newPending.ctx);
	const newerBrief = "New pending work, not the earlier brief. ".repeat(8);
	assert.equal((await newPending.tools.get("handoff").execute("new-pending", { brief: newerBrief, progress }, undefined, undefined, newPending.ctx)).details.ok, true);
	releaseNewPending.resolve();
	await oldDispatch;
	assert.equal(chainWrites(newPending).at(-1).data.count, 0, "late failure must not undo the user's chain reset");
	assert.equal(newPending.replaced.sent.length, 0);
	await newPending.commands.get("tech-lead").handler("handoff", newPending.ctx);
	assert.equal(newPending.replaced.sent.length, 1);
	assert.ok(newPending.replaced.sent[0].includes(newerBrief), "late failure must not replace the new pending brief");
	assert.ok(!newPending.replaced.sent[0].includes(brief));
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	delete process.env.PI_PLANNER_ONLY_MODE;
	const gitFailure = fakePi(undefined, async () => { throw new Error("git unavailable"); });
	await gitFailure.commands.get("tech-lead").handler("handoff", gitFailure.ctx);
	await gitFailure.tools.get("handoff").execute("git-failure", { brief, progress }, undefined, undefined, gitFailure.ctx);
	await gitFailure.commands.get("tech-lead").handler("handoff", gitFailure.ctx);
	assert.match(gitFailure.replaced.sent[0], /git facts unavailable: git unavailable/);
	const disabledHandoff = fakePi();
	await disabledHandoff.commands.get("tech-lead").handler("handoff", disabledHandoff.ctx);
	await disabledHandoff.tools.get("handoff").execute("off-handoff", { brief, progress }, undefined, undefined, disabledHandoff.ctx);
	await disabledHandoff.commands.get("tech-lead").handler("off", disabledHandoff.ctx);
	await disabledHandoff.handlers.get("agent_settled")({}, disabledHandoff.ctx);
	await disabledHandoff.commands.get("tech-lead").handler("on", disabledHandoff.ctx);
	await disabledHandoff.handlers.get("agent_settled")({}, disabledHandoff.ctx);
	assert.equal(disabledHandoff.sentUserMessages.length, 1);
	const confirm = fakePi();
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	await confirm.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, confirm.ctx);
	await confirm.tools.get("handoff").execute("confirm", { brief, progress }, undefined, undefined, confirm.ctx);
	await confirm.commands.get("tech-lead").handler("handoff", confirm.ctx);
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	assert.equal(confirm.replaced.editor.length, 1);
	assert.equal(confirm.replaced.sent.length, 0);
	assert.deepEqual(confirm.activeModel(), { provider: "provider-a", id: "model-a" });
	const editorThrow = fakePi(undefined, undefined, { throwAfterReplacement: true });
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	await editorThrow.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, editorThrow.ctx);
	await editorThrow.tools.get("handoff").execute("editor-throw", { brief, progress }, undefined, undefined, editorThrow.ctx);
	await editorThrow.commands.get("tech-lead").handler("handoff", editorThrow.ctx);
	assert.equal(editorThrow.replaced.editor.length, 1);
	assert.equal(editorThrow.replaced.sent.length, 0, "editor text is not a user message");
	await editorThrow.commands.get("tech-lead").handler("handoff", editorThrow.ctx);
	assert.equal(editorThrow.replaced.editor.length, 1, "post-editor host error must not create a retry");
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	const providerCollision = fakePi(undefined, undefined, { sourceModel: { provider: "provider-b", id: "model-a" }, registry: [{ provider: "provider-a", id: "model-a" }, { provider: "provider-b", id: "model-a" }] });
	await providerCollision.commands.get("tech-lead").handler("handoff", providerCollision.ctx);
	await providerCollision.tools.get("handoff").execute("collision", { brief, progress }, undefined, undefined, providerCollision.ctx);
	await providerCollision.commands.get("tech-lead").handler("handoff", providerCollision.ctx);
	assert.deepEqual(providerCollision.replaced.sent.length, 1);
	assert.deepEqual(providerCollision.activeModel(), { provider: "provider-b", id: "model-a" });
	const unknownAuto = fakePi(undefined, undefined, { unknownSourceThinking: true });
	await unknownAuto.commands.get("tech-lead").handler("handoff", unknownAuto.ctx);
	await unknownAuto.tools.get("handoff").execute("unknown-auto", { brief, progress }, undefined, undefined, unknownAuto.ctx);
	await unknownAuto.commands.get("tech-lead").handler("handoff", unknownAuto.ctx);
	assert.equal(unknownAuto.replaced.sent.length, 1);
	assert.equal(unknownAuto.pi.setThinkingLevel ? unknownAuto.activeThinking() : "", "medium");
	assert.ok(unknownAuto.replaced.notes.some((n) => /thinking level was not carried over/i.test(n)));
	const unknownConfirm = fakePi(undefined, undefined, { unknownSourceThinking: true });
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	await unknownConfirm.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200000, output: 0 } } }, unknownConfirm.ctx);
	await unknownConfirm.tools.get("handoff").execute("unknown-confirm", { brief, progress }, undefined, undefined, unknownConfirm.ctx);
	await unknownConfirm.commands.get("tech-lead").handler("handoff", unknownConfirm.ctx);
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	assert.equal(unknownConfirm.replaced.sent.length, 0);
	assert.equal(unknownConfirm.replaced.editor.length, 1);
	assert.ok(unknownConfirm.replaced.notes.some((n) => /thinking level was not carried over/i.test(n)));
	for (const [name, options, reason] of [
		["absent", { registry: [{ provider: "provider-b", id: "model-b" }] }, /unavailable/],
		["false", { setModelResult: false }, /refused/],
		["throw", { setModelThrowOnce: true }, /setModel boom/],
		["lying-model", { setModelLies: true }, /active model did not match/],
		["thinking-mismatch", { setThinkingLies: true }, /thinking level did not match/],
	]) {
		const failed = fakePi(undefined, undefined, options);
		await failed.commands.get("tech-lead").handler("handoff", failed.ctx);
		await failed.tools.get("handoff").execute(name, { brief, progress }, undefined, undefined, failed.ctx);
		await failed.commands.get("tech-lead").handler("handoff", failed.ctx);
		assert.equal(failed.replaced.sent.length, 0, name);
		assert.equal(failed.replaced.editor.length, 0, name);
		assert.ok(failed.replaced.notes.some((n) => reason.test(n)), name);
		assert.ok(failed.replaced.notes.some((n) => /\/tech-lead handoff.*retry.*\/tech-lead handoff drop.*discard/i.test(n)), `${name} should explain retry/drop`);
	}
	const staleRecoveryNotice = fakePi(undefined, undefined, { setModelThrowOnce: true, replacementWarningThrows: true });
	await staleRecoveryNotice.commands.get("tech-lead").handler("handoff", staleRecoveryNotice.ctx);
	await staleRecoveryNotice.tools.get("handoff").execute("stale-recovery-notice", { brief, progress }, undefined, undefined, staleRecoveryNotice.ctx);
	await assert.doesNotReject(staleRecoveryNotice.commands.get("tech-lead").handler("handoff", staleRecoveryNotice.ctx));
	assert.equal(staleRecoveryNotice.withSessionError, undefined, "withSession must not throw when its recovery notice fails");
	assert.ok(staleRecoveryNotice.sentMessages.some(([message]) => /settings could not be restored \(setModel boom\)/.test(message.content)), "host notification retains the original failure");
	assert.equal(staleRecoveryNotice.replaced.sent.length, 0);
	const staleRecoveryCalls = staleRecoveryNotice.sessionCalls.length;
	const staleRecoveryMessages = staleRecoveryNotice.sentUserMessages.length;
	await staleRecoveryNotice.handlers.get("agent_settled")({}, staleRecoveryNotice.ctx);
	assert.equal(staleRecoveryNotice.sessionCalls.length, staleRecoveryCalls, "failed handoff remains manual-only");
	assert.equal(staleRecoveryNotice.sentUserMessages.length, staleRecoveryMessages, "failed handoff does not schedule an automatic retry command");
	await staleRecoveryNotice.commands.get("tech-lead").handler("handoff", staleRecoveryNotice.ctx);
	assert.match(staleRecoveryNotice.replaced.sent.at(-1), /Continue the parser migration/);
	const retrySelection = fakePi(undefined, undefined, { setModelThrowOnce: true, registry: [{ provider: "provider-a", id: "model-a" }, { provider: "provider-b", id: "model-b" }, { provider: "provider-c", id: "model-c" }] });
	await retrySelection.commands.get("tech-lead").handler("handoff", retrySelection.ctx);
	await retrySelection.tools.get("handoff").execute("retry-selection", { brief, progress }, undefined, undefined, retrySelection.ctx);
	await retrySelection.commands.get("tech-lead").handler("handoff", retrySelection.ctx);
	assert.ok(retrySelection.replaced.notes.some((n) => /settings could not be restored.*retry.*drop/i.test(n)));
	const failedCalls = retrySelection.sessionCalls.length;
	await retrySelection.handlers.get("agent_settled")({}, retrySelection.ctx);
	assert.equal(retrySelection.sessionCalls.length, failedCalls, "failed handoff must be manual-only in the replacement instance");
	retrySelection.setSource({ provider: "provider-c", id: "model-c" });
	await retrySelection.commands.get("tech-lead").handler("handoff", retrySelection.ctx);
	assert.equal(retrySelection.replaced.sent.length, 1);
	assert.deepEqual(retrySelection.lastSetModel(), { provider: "provider-a", id: "model-a" });
	const dropSelection = fakePi(undefined, undefined, { setModelThrowOnce: true, registry: [{ provider: "provider-a", id: "model-a" }, { provider: "provider-b", id: "model-b" }, { provider: "provider-c", id: "model-c" }] });
	await dropSelection.commands.get("tech-lead").handler("handoff", dropSelection.ctx);
	await dropSelection.tools.get("handoff").execute("drop-selection", { brief, progress }, undefined, undefined, dropSelection.ctx);
	await dropSelection.commands.get("tech-lead").handler("handoff", dropSelection.ctx);
	await dropSelection.commands.get("tech-lead").handler("handoff drop", dropSelection.ctx);
	const droppedCalls = dropSelection.sessionCalls.length;
	await dropSelection.commands.get("tech-lead").handler("handoff", dropSelection.ctx);
	assert.equal(dropSelection.sessionCalls.length, droppedCalls);
	assert.ok(dropSelection.sentUserMessages.some(([m]) => /Call the handoff tool/.test(m)));
	dropSelection.setSource({ provider: "provider-c", id: "model-c" });
	await dropSelection.commands.get("tech-lead").handler("handoff", dropSelection.ctx);
	await dropSelection.tools.get("handoff").execute("fresh-after-drop", { brief, progress }, undefined, undefined, dropSelection.ctx);
	await dropSelection.commands.get("tech-lead").handler("handoff", dropSelection.ctx);
	assert.deepEqual(dropSelection.lastSetModel(), { provider: "provider-c", id: "model-c" });
	const consecutive = fakePi(undefined, undefined, { registry: [{ provider: "provider-a", id: "model-a" }, { provider: "provider-b", id: "model-b" }, { provider: "provider-c", id: "model-c" }] });
	await consecutive.commands.get("tech-lead").handler("handoff", consecutive.ctx);
	await consecutive.tools.get("handoff").execute("first-consecutive", { brief, progress }, undefined, undefined, consecutive.ctx);
	await consecutive.commands.get("tech-lead").handler("handoff", consecutive.ctx);
	assert.deepEqual(consecutive.lastSetModel(), { provider: "provider-a", id: "model-a" });
	consecutive.setSource({ provider: "provider-c", id: "model-c" });
	await consecutive.commands.get("tech-lead").handler("handoff", consecutive.ctx);
	await consecutive.tools.get("handoff").execute("second-consecutive", { brief, progress }, undefined, undefined, consecutive.ctx);
	await consecutive.commands.get("tech-lead").handler("handoff", consecutive.ctx);
	assert.deepEqual(consecutive.lastSetModel(), { provider: "provider-c", id: "model-c" });
	const unidentified = fakePi(undefined, undefined, { sourceModel: null });
	await unidentified.commands.get("tech-lead").handler("handoff", unidentified.ctx);
	await unidentified.tools.get("handoff").execute("unknown-model", { brief, progress }, undefined, undefined, unidentified.ctx);
	const beforeUnidentified = unidentified.sessionCalls.length;
	await unidentified.commands.get("tech-lead").handler("handoff", unidentified.ctx);
	assert.equal(unidentified.sessionCalls.length, beforeUnidentified);
	assert.ok(unidentified.notes.some((n) => /current model cannot be identified/.test(n)));
	const manual = fakePi();
	await manual.commands.get("tech-lead").handler("handoff-mode auto", manual.ctx);
	assert.equal(manual.sentUserMessages.length, 0, "setting handoff mode does not schedule a handoff");
	rmSync(HANDOFF_PREFERENCE, { force: true });
	await manual.commands.get("tech-lead").handler("handoff next goal", manual.ctx);
	assert.match(manual.sentUserMessages[0][0], /Call the handoff tool/);
	assert.match(manual.sentUserMessages[0][0], /next goal/);

	const inflight = fakePi();
	let finishReviewer;
	inflight.events.on(SUBAGENT_DELEGATION_REQUEST_EVENT, (req) => { finishReviewer = () => inflight.events.emit(SUBAGENT_DELEGATION_RESPONSE_EVENT, { requestId: req.requestId, nodeId: req.nodeId, agent: req.agent, status: "completed", result: { kind: "text", text: "reviewed" }, usage: usage() }); });
	const reviewerPromise = inflight.tools.get("delegate").execute("review-inflight", { role: "reviewer", task: "review" }, undefined, undefined, inflight.ctx);
	await new Promise((resolve) => setTimeout(resolve, 0));
	await inflight.commands.get("tech-lead").handler("handoff", inflight.ctx);
	const inflightRefusal = await inflight.tools.get("handoff").execute("inflight-refusal", { brief, progress }, undefined, undefined, inflight.ctx);
	assert.match(inflightRefusal.content[0].text, /a delegated child is still running/);
	finishReviewer();
	await reviewerPromise;

	// delegate end to end over pi.events; child and Root usage are both counted.
	let reply = { status: "completed", result: { kind: "text", text: "done" }, usage: usage({ cost: 0.01 }) };
	h.events.on(SUBAGENT_DELEGATION_REQUEST_EVENT, (req) => {
		assert.equal(req.ownerRunId, "session-1");
		assert.equal(req.cwd, "/w/sub");
		h.events.emit(SUBAGENT_DELEGATION_RESPONSE_EVENT, { requestId: req.requestId, nodeId: req.nodeId, agent: req.agent, ...reply });
	});
	const result = await h.tools.get("delegate").execute("call-1", { role: "worker", task: "t", cwd: "sub" }, undefined, undefined, h.ctx);
	assert.match(result.content[0].text, /Child report:\ndone/);
	assert.equal(result.details.status, "completed");
	const hc = fakePi();
	await hc.handlers.get("session_start")({}, hc.ctx);
	assert.equal(rootUsageOf({ role: "assistant", usage: { input: 5, output: "x", cacheRead: 7, cacheWrite: 3 } }).context, 15);
	const largeContext = { message: { role: "assistant", usage: { input: 0, output: 0, cacheRead: 200_000, cacheWrite: 0, cost: { total: 0 } } } };
	await hc.handlers.get("message_end")(largeContext, hc.ctx);
	assert.equal(hc.sentMessages.length, 1);
	assert.equal(hc.sentMessages[0][0].customType, "planner-only-context");
	assert.equal(hc.sentMessages[0][1].deliverAs, "steer");
	assert.match(hc.sentMessages[0][0].content, /about 200k tokens/);
	assert.match(hc.sentMessages[0][0].content, /^\[tech-lead extension notice, not a user message\]/);
	assert.match(hc.sentMessages[0][0].content, /\/compact/);
	assert.match(hc.sentMessages[0][0].content, /suggest the user run \/tech-lead handoff/);
	assert.doesNotMatch(hc.sentMessages[0][0].content, /call the handoff tool/);
	hc.toolBoundary();
	assert.equal(hc.modelRequests.length, 1, "steer reaches the next model request in the same run");
	assert.equal(hc.queuedNextTurn.length, 0);
	assert.equal(hc.modelRequests[0].content, hc.sentMessages[0][0].content);
	assert.equal(hc.sentUserMessages.length, 0, "warning does not start another run while idle");
	assert.equal(hc.modelRequests.length, 1, "a warning does not continue the model by itself");
	const { AgentSession } = await import("@earendil-works/pi-coding-agent");
	const makeHostSession = (isStreaming) => {
		const host = Object.create(AgentSession.prototype);
		let starts = 0, appends = 0, steers = 0, followUps = 0;
		Object.defineProperty(host, "isStreaming", { value: isStreaming });
		host._pendingNextTurnMessages = [];
		host.agent = { steer: () => { steers++; }, followUp: () => { followUps++; } };
		host._appendCustomMessage = () => { appends++; };
		host._startRun = () => { starts++; };
		host._runAgentPrompt = () => { starts++; };
		return { host, counts: () => ({ starts, appends, steers, followUps }) };
	};
	const idleHost = makeHostSession(false);
	await AgentSession.prototype.sendCustomMessage.call(idleHost.host, ...hc.sentMessages[0]);
	assert.deepEqual(idleHost.counts(), { starts: 0, appends: 1, steers: 0, followUps: 0 });
	const startControl = makeHostSession(false);
	await AgentSession.prototype.sendCustomMessage.call(startControl.host, hc.sentMessages[0][0], { ...hc.sentMessages[0][1], triggerTurn: true });
	assert.equal(startControl.counts().starts, 1, "triggerTurn control proves the run spy catches a started run");
	const streamingHost = makeHostSession(true);
	await AgentSession.prototype.sendCustomMessage.call(streamingHost.host, hc.sentMessages[0][0], { deliverAs: "nextTurn" });
	assert.equal(streamingHost.host._pendingNextTurnMessages.length, 1, "old delivery waits for a new run");
	assert.deepEqual(streamingHost.counts(), { starts: 0, appends: 0, steers: 0, followUps: 0 });
	await AgentSession.prototype.sendCustomMessage.call(streamingHost.host, ...hc.sentMessages[0]);
	assert.deepEqual(streamingHost.counts(), { starts: 0, appends: 0, steers: 1, followUps: 0 });
	const enabledWarning = fakePi();
	await enabledWarning.commands.get("tech-lead").handler("handoff-mode auto", enabledWarning.ctx);
	await enabledWarning.handlers.get("session_start")({}, enabledWarning.ctx);
	await enabledWarning.handlers.get("message_end")(largeContext, enabledWarning.ctx);
	assert.match(enabledWarning.sentMessages[0][0].content, /finish the current bounded operation.*auto mode submits it.*automatically/i);
	assert.match(enabledWarning.sentMessages[0][0].content, /handoff tool/);
	assert.doesNotMatch(enabledWarning.sentMessages[0][0].content, /ask the user to \/compact/i);
	const confirmWarning = fakePi();
	await confirmWarning.commands.get("tech-lead").handler("handoff-mode confirm", confirmWarning.ctx);
	await confirmWarning.handlers.get("session_start")({}, confirmWarning.ctx);
	await confirmWarning.handlers.get("message_end")(largeContext, confirmWarning.ctx);
	assert.match(confirmWarning.sentMessages[0][0].content, /finish the current bounded operation.*brief in the editor for the user to submit/i);
	for (const warning of [enabledWarning, confirmWarning]) {
		const content = warning.sentMessages[0][0].content;
		assert.match(content, /^\[tech-lead extension notice, not a user message\]/);
		assert.doesNotMatch(content, /even when continuing/i);
		assert.match(content, /Report progress against the user's goal and stop only if all work requested by the user is complete, the user explicitly asked to pause, or continuing genuinely requires a user decision/);
		assert.match(content, /Otherwise hand off authorized work that still advances the goal, including necessary prerequisites/);
		assert.match(content, /If infrastructure work dominates, say so honestly in progress; that alone is not a reason to stop/);
	}
	await hc.handlers.get("message_end")(largeContext, hc.ctx);
	assert.equal(hc.sentMessages.length, 1);
	await hc.commands.get("tech-lead").handler("status", hc.ctx);
	assert.match(hc.notes.at(-1), /ctx 200k/);
	assert.equal(statusRgb(hc.statusColors.at(-1)), "247,118,142", "above the threshold the status is the theme's error color");
	assert.doesNotMatch((await hc.handlers.get("before_agent_start")({ systemPrompt: "BASE" }, hc.ctx)).systemPrompt, /Root context is about/);
	await hc.handlers.get("session_compact")({}, hc.ctx);
	await hc.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 10_000, output: 0, cacheRead: 0, cacheWrite: 0 } } }, hc.ctx);
	await hc.handlers.get("message_end")(largeContext, hc.ctx);
	assert.equal(hc.sentMessages.length, 2);
	// Status heat: cool at an empty context, the warning color at half the threshold, red at it.
	const heat = fakePi();
	await heat.handlers.get("session_start")({}, heat.ctx);
	assert.equal(statusRgb(heat.statusColors.at(-1)), "122,162,247", "an empty context shows the cool accent");
	await heat.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 0, output: 0, cacheRead: 20_000, cacheWrite: 0 } } }, heat.ctx);
	assert.equal(statusRgb(heat.statusColors.at(-1)), "29,189,217", "20k of the 150k threshold is still cool");
	await heat.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 0, output: 0, cacheRead: 75_000, cacheWrite: 0 } } }, heat.ctx);
	assert.equal(statusRgb(heat.statusColors.at(-1)), "224,175,104", "half the threshold shows the warning color");
	assert.equal(heat.sentMessages.length, 0, "no warning below the threshold");
	await heat.handlers.get("message_end")(largeContext, heat.ctx);
	assert.equal(statusRgb(heat.statusColors.at(-1)), "247,118,142", "the threshold turns the status red");
	assert.equal(heat.sentMessages.length, 1);
	// Hosts before pi 0.99 have no theme.style/colors: the status keeps the plain warning/error tokens.
	const legacy = fakePi(undefined, undefined, { legacyTheme: true });
	await legacy.handlers.get("session_start")({}, legacy.ctx);
	assert.equal(legacy.statusColors.at(-1), "warning");
	await legacy.handlers.get("message_end")(largeContext, legacy.ctx);
	assert.equal(legacy.statusColors.at(-1), "error");
	const preferred = fakePi();
	await preferred.handlers.get("session_start")({}, preferred.ctx);
	preferred.ctx.getContextUsage = () => ({ tokens: 180_000 });
	await preferred.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 10_000, output: 0, cacheRead: 0, cacheWrite: 0 } } }, preferred.ctx);
	await preferred.commands.get("tech-lead").handler("status", preferred.ctx);
	assert.match(preferred.notes.at(-1), /ctx 180k/);
	assert.equal(preferred.sentMessages.length, 1);
	const threshold = fakePi();
	await threshold.handlers.get("session_start")({}, threshold.ctx);
	process.env.PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS = "300000";
	await threshold.handlers.get("message_end")(largeContext, threshold.ctx);
	assert.equal(threshold.sentMessages.length, 0);
	delete process.env.PI_PLANNER_ONLY_CONTEXT_WARN_TOKENS;
	process.env.PI_PLANNER_ONLY = "0";
	const disabled = fakePi();
	await disabled.handlers.get("session_start")({}, disabled.ctx);
	await disabled.handlers.get("message_end")(largeContext, disabled.ctx);
	assert.equal(disabled.sentMessages.length, 0);
	delete process.env.PI_PLANNER_ONLY;
	await h.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 10_000, output: 2_000, cacheRead: 0, cacheWrite: 0, cost: { total: 0.03 } } } }, h.ctx);
	await h.handlers.get("message_end")({ message: { role: "user", content: "hi" } }, h.ctx);
	await h.commands.get("tech-lead").handler("status", h.ctx);
	assert.match(h.notes.at(-1), /root 12k \$0\.030 · children\(1\) 3\.5k \$0\.010 · root share 77% tok · 75% \$/);

	// A child that did not complete counts as failed even without usage; a refusal launched nothing and is not counted.
	reply = { status: "timed_out", error: "Subagent timed out after 600000ms." };
	const timedOut = await h.tools.get("delegate").execute("call-1b", { role: "worker", task: "t", cwd: "sub" }, undefined, undefined, h.ctx);
	assert.equal(timedOut.details.status, "timed_out");
	const refused = await h.tools.get("delegate").execute("call-1c", { role: "worker", task: "   ", cwd: "sub" }, undefined, undefined, h.ctx);
	assert.equal(refused.details.status, "refused");
	await h.commands.get("tech-lead").handler("status", h.ctx);
	assert.match(h.notes.at(-1), /children\(2, 1 failed\) 3\.5k \$0\.010/);

	// git_audit refusals come back as text, not exceptions.
	const audit = await h.tools.get("git_audit").execute("call-2", { operation: "diff", base: "--output=x" }, undefined, undefined, h.ctx);
	assert.match(audit.content[0].text, /refused/);
	// An empty optional path (common from models) means "no filter", not a refusal.
	const emptyPath = await h.tools.get("git_audit").execute("call-2b", { operation: "status", path: "" }, undefined, undefined, h.ctx);
	assert.doesNotMatch(emptyPath.content[0].text, /path must be non-empty/);

	// git_audit/git_commit: cwd resolves against ctx.cwd; non-repos get a clear hint.
	const notRepo = await h.tools.get("git_audit").execute("call-3", { operation: "status", cwd: "elsewhere" }, undefined, undefined, h.ctx);
	assert.equal(notRepo.content[0].text, "/w/elsewhere is not inside a git work tree; pass cwd=<repo>");
	assert.equal(notRepo.details.ok, false);
	const notRepoCommit = await h.tools.get("git_commit").execute("call-4", { message: "m" }, undefined, undefined, h.ctx);
	assert.equal(notRepoCommit.content[0].text, "/w is not inside a git work tree; pass cwd=<repo>");
	assert.equal(notRepoCommit.details.ok, false);
	{
		const seen = [];
		const hg = fakePi(undefined, async (cmd, args, opts) => {
			assert.equal(cmd, "git");
			seen.push([args.filter((a) => !a.startsWith("-") && a !== "core.fsmonitor=false")[0], opts.cwd]);
			return { stdout: args[0] === "--version" ? "git version 2.43.0" : "ok", stderr: "", code: 0 };
		});
		const cwdOf = (op) => seen.filter(([o]) => o === op).map(([, c]) => c);
		assert.equal((await hg.tools.get("git_audit").execute("a", { operation: "log", cwd: "../repo" }, undefined, undefined, hg.ctx)).details.ok, true);
		assert.deepEqual(cwdOf("log"), ["/repo"]);
		await hg.tools.get("git_audit").execute("b", { operation: "diff" }, undefined, undefined, hg.ctx);
		assert.deepEqual(cwdOf("diff"), ["/w"]);
		assert.equal((await hg.tools.get("git_commit").execute("c", { message: "m", paths: ["a.ts"], cwd: "/abs/repo" }, undefined, undefined, hg.ctx)).details.ok, true);
		assert.deepEqual(cwdOf("commit"), ["/abs/repo"]);
		await hg.tools.get("git_commit").execute("d", { message: "m" }, undefined, undefined, hg.ctx);
		assert.deepEqual(cwdOf("commit"), ["/abs/repo", "/w"]);
	}

	assert.equal(rootUsageOf({ role: "assistant", usage: { input: 5, output: "x" } }).tokens, 5);
	assert.equal(rootUsageOf({ role: "assistant", usage: { input: 5, output: "x" } }).context, 5);
	assert.equal(rootUsageOf(undefined), undefined);

	// HIDDEN_HOST_TOOLS: while enabled, subagents_enable/subagent are stripped.
	const h2 = fakePi(["read", "bash", "subagents_enable", "subagent"]);
	await h2.handlers.get("session_start")({}, h2.ctx);
	assert.deepEqual(h2.active(), ["read", "bash", "delegate", "git_audit", "git_commit", "handoff"]);
	// pi-subagents re-adds the loader on its own hooks; before_agent_start strips again.
	h2.pi.setActiveTools([...h2.active(), "subagents_enable", "subagent"]);
	await h2.handlers.get("before_agent_start")({ systemPrompt: "B" }, h2.ctx);
	assert.deepEqual(h2.active(), ["read", "bash", "delegate", "git_audit", "git_commit", "handoff"]);

	// off: subagents_enable comes back, subagent does not; on: stripped again.
	await h2.commands.get("tech-lead").handler("off", h2.ctx);
	assert.ok(h2.active().includes("subagents_enable"));
	assert.ok(!h2.active().includes("subagent"));
	assert.ok(!h2.active().includes("delegate"));
	await h2.commands.get("tech-lead").handler("on", h2.ctx);
	assert.ok(!h2.active().includes("subagents_enable"));
	assert.ok(!h2.active().includes("subagent"));
	assert.ok(h2.active().includes("delegate"));

	// before_agent_start scrubs systemPromptOptions.selectedTools when enabled.
	const evSel = { systemPrompt: "B", systemPromptOptions: { selectedTools: ["read", "subagents_enable", "subagent", "bash"] } };
	await h2.handlers.get("before_agent_start")(evSel, h2.ctx);
	assert.deepEqual(evSel.systemPromptOptions.selectedTools, ["read", "bash", "delegate", "git_audit", "git_commit", "handoff"]);

	// tool_call: hidden tools are blocked even without strict; ordinary tools are not.
	const callTool = (toolName) => h2.handlers.get("tool_call")({ toolName }, h2.ctx);
	assert.equal((await callTool("subagents_enable")).block, true);
	assert.match((await callTool("subagent")).reason, /use the delegate tool instead of subagent\./);
	assert.equal(await callTool("read"), undefined);
	assert.equal(await callTool("bash"), undefined);

	// Disabled: selectedTools left untouched, hidden tools not blocked.
	await h2.commands.get("tech-lead").handler("off", h2.ctx);
	const evSelOff = { systemPrompt: "B", systemPromptOptions: { selectedTools: ["read", "subagents_enable", "subagent"] } };
	assert.equal(await h2.handlers.get("before_agent_start")(evSelOff, h2.ctx), undefined);
	assert.deepEqual(evSelOff.systemPromptOptions.selectedTools, ["read", "subagents_enable", "subagent"]);
	assert.equal(await callTool("subagents_enable"), undefined);
	assert.equal(await callTool("subagent"), undefined);

	// New MODE wins over legacy flag; unknown values fail closed and empty values are unset.
	process.env.PI_PLANNER_ONLY_MODE = "native";
	process.env.PI_PLANNER_ONLY = "0";
	assert.equal(initialMode(), "native");
	process.env.PI_PLANNER_ONLY_MODE = "typo";
	assert.equal(initialMode(), "off");
	process.env.PI_PLANNER_ONLY_MODE = "";
	assert.equal(initialMode(), "off");
	delete process.env.PI_PLANNER_ONLY;
	delete process.env.PI_PLANNER_ONLY_MODE;
	await h2.commands.get("tech-lead").handler("native", h2.ctx);
	assert.equal(readFileSync(MODE_PREFERENCE, "utf8"), "native\n");
	assert.equal(initialMode(), "native");
	assert.equal(h2.active().includes("subagents_enable"), true, "preference does not switch the current session");
	assert.equal((await h2.handlers.get("before_agent_start")({ systemPrompt: "B" }, h2.ctx)), undefined);
	// A fresh session binds the preference, while reload and resume retain its own entry.
	h2.branch([]);
	await h2.handlers.get("session_start")({ reason: "new" }, h2.ctx);
	assert.deepEqual(h2.appended.at(-1), { type: "custom", customType: "planner-only-mode", data: { mode: "native" } });
	assert.ok(!h2.active().includes("delegate"));
	assert.ok(h2.active().includes("subagents_enable"));
	const nativeEvent = { systemPrompt: "B", systemPromptOptions: { selectedTools: ["read", "subagents_enable", "subagent", "delegate", "bash"] } };
	assert.deepEqual(await h2.handlers.get("before_agent_start")(nativeEvent, h2.ctx), { systemPrompt: `B\n\n${NATIVE_PROMPT}` });
	assert.deepEqual(await h2.handlers.get("before_agent_start")(nativeEvent, h2.ctx), { systemPrompt: `B\n\n${expectedNativePrompt}` });
	assert.deepEqual(nativeEvent.systemPromptOptions.selectedTools, ["read", "subagents_enable", "subagent", "bash", "handoff"]);

	for (const mode of ["native", "lite", "off"]) {
		const initial = mode === "lite"
			? ["read", "bash", "edit", "write"]
			: ["read", "handoff", "bash", "delegate", "edit", "git_audit", "write", "git_commit"];
		const stable = fakePi(initial);
		stable.branch([{ type: "custom", customType: "planner-only-mode", data: { mode } }]);
		await stable.handlers.get("session_start")({ reason: "resume" }, stable.ctx);
		if (mode === "native") assert.deepEqual(stable.active(), ["read", "handoff", "bash", "edit", "write"]);
		if (mode === "lite") assert.deepEqual(stable.active(), ["read", "bash", "edit", "write", "delegate", "git_audit", "git_commit", "handoff"]);
		if (mode === "off") assert.deepEqual(stable.active(), ["read", "bash", "edit", "write"]);
		const selectedInput = ["read", "handoff", "subagents_enable", "delegate", "subagent", "bash", "git_audit", "edit", "git_commit", "write"];
		const expectedSelected = mode === "native"
			? ["read", "handoff", "subagents_enable", "subagent", "bash", "edit", "write"]
			: mode === "lite"
				? ["read", "handoff", "delegate", "bash", "git_audit", "edit", "git_commit", "write"]
				: ["read", "subagents_enable", "subagent", "bash", "edit", "write"];
		const selectedRounds = [];
		const activeRounds = [];
		const writesAfterSessionStart = stable.activeToolWrites.length;
		for (let round = 0; round < 3; round++) {
			const event = { systemPrompt: "B", systemPromptOptions: { selectedTools: [...selectedInput] } };
			await stable.handlers.get("before_agent_start")(event, stable.ctx);
			assert.deepEqual(event.systemPromptOptions.selectedTools, expectedSelected, `${mode} selectedTools round ${round + 1}`);
			selectedRounds.push([...event.systemPromptOptions.selectedTools]);
			activeRounds.push([...stable.active()]);
			assert.equal(stable.activeToolWrites.length, writesAfterSessionStart, `${mode} must not rewrite active tools after session_start`);
		}
		assertStableToolRounds(selectedRounds);
		assertStableToolRounds(activeRounds);
		if (mode === "native") {
			const drifted = [...selectedRounds[0]];
			drifted.push(drifted.shift());
			assert.throws(() => assertStableToolRounds([selectedRounds[0], drifted, selectedRounds[0]]), /tool round 2 drifted/, "fault injection: reordered tools must trip the stability guard");
			stable.pi.setActiveTools([...stable.active()]);
			assert.notEqual(stable.activeToolWrites.length, writesAfterSessionStart, "fault injection: an extra setActiveTools write on any round must advance activeToolWrites");
		}
	}
	process.env.PI_PLANNER_ONLY_STRICT = "1";
	process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
	assert.equal(await callTool("bash"), undefined);
	assert.equal(await callTool("subagent"), undefined);
	await h2.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200_000, output: 5, cost: { total: 1 } } } }, h2.ctx);
	assert.equal(h2.sentMessages.length, 1);
	assert.equal(h2.sentMessages[0][0].customType, "planner-only-context");
	assert.match(h2.statuses.at(-1), /native.*root.*\$1\.000.*child.*unavailable/);
	assert.equal(statusRgb(h2.statusColors.at(-1)), "247,118,142");
	assert.doesNotMatch(h2.statuses.at(-1), /children\(/);
	await h2.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200_000, output: 5 } } }, h2.ctx);
	assert.equal(h2.sentMessages.length, 1, "Native context warning is deduplicated");
	const requests = [];
	h2.events.on("subagents:rpc:v1:request", (request) => { if (request.method === "cost") requests.push(request); });
	await h2.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 5, output: 0, cost: { total: 0 } } } }, h2.ctx);
	const old = requests.at(-1);
	await h2.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 5, output: 0, cost: { total: 0 } } } }, h2.ctx);
	const latest = requests.at(-1);
	assert.notEqual(old.requestId, latest.requestId);
	const replyCost = (request, cost) => h2.events.emit(`subagents:rpc:v1:reply:${request.requestId}`, { version: 1, requestId: request.requestId, success: true, data: { version: 1, childTotal: { input: 100, output: 10, cacheRead: 0, cacheWrite: 0, cost, turns: 1 }, children: [], unresolvedAsyncChildren: 0 } });
	replyCost(latest, 0.25);
	replyCost(old, 9);
	assert.match(h2.statuses.at(-1), /child.*≥\$0\.250/);
	await h2.commands.get("tech-lead").handler("status", h2.ctx);
	assert.match(h2.notes.at(-1), /(missing|incomplete).*workflow/i);
	const beforeForeign = requests.length;
	h2.events.emit("subagent:async-complete", { sessionId: "old-session", runId: "foreign" });
	assert.equal(requests.length, beforeForeign);
	h2.events.emit("subagent:async-complete", { sessionId: "session-1", runId: "workflow-child", awaitedByWorkflow: true });
	const completion = requests.at(-1);
	replyCost(completion, 0.25);
	h2.events.emit("subagent:async-complete", { sessionId: "session-1", runId: "workflow-child", awaitedByWorkflow: true });
	replyCost(requests.at(-1), 0.25);
	assert.match(h2.statuses.at(-1), /child.*≥\$0\.250/);
	h2.events.emit("subagent:async-complete", { sessionId: "session-1", runId: "failed" });
	const failed = requests.at(-1);
	h2.events.emit(`subagents:rpc:v1:reply:${failed.requestId}`, { version: 1, requestId: failed.requestId, success: false });
	assert.match(h2.statuses.at(-1), /child unavailable/);
	h2.events.emit("subagent:async-complete", { sessionId: "session-1", runId: "pending" });
	const staleSessionRequest = requests.at(-1);
	h2.sessionId("session-2");
	await h2.handlers.get("session_start")({ reason: "reload" }, h2.ctx);
	assert.equal(h2.events.listeners(`subagents:rpc:v1:reply:${staleSessionRequest.requestId}`), 0, "reload releases the old request listener");
	replyCost(staleSessionRequest, 9);
	assert.doesNotMatch(h2.statuses.at(-1), /\$9\.000/);
	h2.sessionId("session-1");
	{
		const lifecycle = fakePi();
		await lifecycle.handlers.get("session_start")({ reason: "new" }, lifecycle.ctx);
		const costRequests = [];
		lifecycle.events.on("subagents:rpc:v1:request", (req) => costRequests.push(req));
		await lifecycle.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 1 } } }, lifecycle.ctx);
		const pending = costRequests.at(-1);
		assert.equal(lifecycle.events.listeners(`subagents:rpc:v1:reply:${pending.requestId}`), 1);
		assert.equal(typeof lifecycle.handlers.get("session_shutdown"), "function", "shutdown handler releases RPC resources");
		await lifecycle.handlers.get("session_shutdown")({}, lifecycle.ctx);
		assert.equal(lifecycle.events.listeners(`subagents:rpc:v1:reply:${pending.requestId}`), 0, "shutdown releases pending RPC listener");
		assert.equal(lifecycle.events.listeners("subagent:async-complete"), 0, "shutdown releases completion listener");
	}
	{
		const originalSetTimeout = globalThis.setTimeout, originalClearTimeout = globalThis.clearTimeout;
		const timers = [];
		globalThis.setTimeout = (fn) => { const timer = { fn, unref() {} }; timers.push(timer); return timer; };
		globalThis.clearTimeout = () => {};
		try {
			const guarded = fakePi();
			await guarded.handlers.get("session_start")({ reason: "new" }, guarded.ctx);
			const rpc = [];
			guarded.events.on("subagents:rpc:v1:request", (request) => rpc.push(request));
			const start = async () => { await guarded.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 1 } } }, guarded.ctx); return rpc.at(-1); };
			const respond = (req, patch = {}, total = { input: 1, output: 2, cacheRead: 3, cacheWrite: 4, cost: 0.5 }) => guarded.events.emit(`subagents:rpc:v1:reply:${req.requestId}`, { version: 1, requestId: req.requestId, success: true, data: { version: 1, childTotal: total }, ...patch });
			for (const total of [null, { input: NaN, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0 }, { input: 0, output: -1, cacheRead: 0, cacheWrite: 0, cost: 0 }, { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: Infinity }]) {
				respond(await start(), {}, total);
				assert.match(guarded.statuses.at(-1), /child unavailable/);
			}
			for (const patch of [{ version: 2 }, { requestId: "foreign" }, { data: { version: 2, childTotal: {} } }]) {
				respond(await start(), patch);
				assert.match(guarded.statuses.at(-1), /child unavailable/);
			}
			await start();
			const oldTimer = timers.at(-1);
			respond(await start());
			oldTimer.fn();
			assert.match(guarded.statuses.at(-1), /child.*≥\$0\.500/, "stale timeout cannot erase newer snapshot");
			await start();
			timers.at(-1).fn();
			assert.match(guarded.statuses.at(-1), /child unavailable/, "timeout is unavailable");
			await guarded.handlers.get("session_shutdown")({}, guarded.ctx);
		} finally { globalThis.setTimeout = originalSetTimeout; globalThis.clearTimeout = originalClearTimeout; }
	}
	const nativeTools = [
		["delegate", { role: "worker", task: "task" }],
		["git_audit", { operation: "status" }],
		["git_commit", { message: "do not write" }],
	];
	for (const [name, params] of nativeTools) {
		assert.equal((await h2.tools.get(name).execute("id", params, undefined, undefined, h2.ctx)).details.ok, false, `${name} direct execute refused`);
	}
	assert.equal(h2.sessionCalls.length, 0);
	await h2.commands.get("tech-lead").handler("lite", h2.ctx);
	assert.equal(h2.active().includes("delegate"), false);
	await h2.handlers.get("session_start")({ reason: "reload" }, h2.ctx);
	assert.equal(h2.active().includes("delegate"), false);
	await h2.handlers.get("session_start")({ reason: "resume" }, h2.ctx);
	assert.equal(h2.active().includes("delegate"), false);
	h2.branch([]);
	await h2.handlers.get("session_start")({ reason: "new" }, h2.ctx);
	assert.ok(h2.active().includes("delegate"));
	assert.ok(!h2.active().includes("subagents_enable"));
	delete process.env.PI_PLANNER_ONLY_STRICT;
	delete process.env.PI_PLANNER_ONLY_HANDOFF;
	// Native never forces a host tool that Lite did not actually hide.
	const noNative = fakePi(["read", "bash"]);
	await noNative.handlers.get("session_start")({ reason: "new" }, noNative.ctx);
	assert.ok(!noNative.active().includes("subagent"));
	assert.ok(!noNative.active().includes("subagents_enable"));
	// Legacy immediate commands update the bound branch, including resume into a new extension instance.
	await h2.commands.get("tech-lead").handler("off", h2.ctx);
	assert.equal(h2.appended.at(-1).data.mode, "off");
	for (const [name, params] of nativeTools) {
		assert.equal((await h2.tools.get(name).execute("id", params, undefined, undefined, h2.ctx)).details.ok, false, `${name} direct execute refused while off`);
	}
	assert.equal((await h2.tools.get("handoff").execute("off", { brief: "x".repeat(200), progress }, undefined, undefined, h2.ctx)).details.ok, false);
	await h2.commands.get("tech-lead").handler("on", h2.ctx);
	assert.equal(h2.appended.at(-1).data.mode, "lite");
	const resumed = fakePi(["read", "bash", "subagents_enable"]);
	resumed.branch(h2.appended);
	await resumed.handlers.get("session_start")({ reason: "resume" }, resumed.ctx);
	assert.ok(resumed.active().includes("delegate"));
	const startup = fakePi(["read", "bash"]);
	startup.branch([]);
	await startup.commands.get("tech-lead").handler("native", startup.ctx);
	await startup.handlers.get("session_start")({ reason: "startup" }, startup.ctx);
	assert.equal(startup.appended.at(-1).data.mode, "native");
	const reloaded = fakePi(["read", "bash"]);
	reloaded.branch(startup.appended);
	await reloaded.handlers.get("session_start")({ reason: "reload" }, reloaded.ctx);
	assert.equal((await reloaded.handlers.get("before_agent_start")({ systemPrompt: "B" }, reloaded.ctx)).systemPrompt, `B\n\n${NATIVE_PROMPT}`);
	assert.equal((await reloaded.handlers.get("before_agent_start")({ systemPrompt: "B" }, reloaded.ctx)).systemPrompt, `B\n\n${expectedNativePrompt}`);
	reloaded.branch([...startup.appended, { type: "custom", customType: "planner-only-mode", data: { mode: "invalid" } }]);
	await reloaded.handlers.get("session_start")({ reason: "resume" }, reloaded.ctx);
	assert.equal((await reloaded.handlers.get("before_agent_start")({ systemPrompt: "B" }, reloaded.ctx)).systemPrompt, `B\n\n${NATIVE_PROMPT}`);
	assert.equal((await reloaded.handlers.get("before_agent_start")({ systemPrompt: "B" }, reloaded.ctx)).systemPrompt, `B\n\n${expectedNativePrompt}`);
	await startup.commands.get("tech-lead").handler("lite", startup.ctx);
	reloaded.branch([]);
	reloaded.sessionId("session-2");
	await reloaded.handlers.get("session_start")({}, reloaded.ctx);
	assert.equal(reloaded.appended.at(-1).data.mode, "lite", "older hosts without reason still bind a fresh session");
	// Actual in-flight child holds the Lite boundary; direct bypass cannot change mode.
	const running = fakePi();
	await running.handlers.get("session_start")({ reason: "new" }, running.ctx);
	const child = running.tools.get("delegate").execute("id", { role: "worker", task: "wait" }, undefined, undefined, running.ctx);
	for (let i = 0; i < 100 && !running.events.emitted.some(([name]) => name === SUBAGENT_DELEGATION_REQUEST_EVENT); i++) await new Promise((resolve) => setImmediate(resolve));
	const request = running.events.emitted.find(([name]) => name === SUBAGENT_DELEGATION_REQUEST_EVENT)?.[1];
	assert.ok(request, "fault injection reached in-flight child");
	for (const event of ["session_before_switch", "session_before_fork", "session_before_tree"]) {
		assert.deepEqual(await running.handlers.get(event)({}, running.ctx), { cancel: true }, `${event} cancels teardown while child runs`);
	}
	await running.commands.get("tech-lead").handler("off", running.ctx);
	assert.match(running.notes.at(-1), /mode change refused/);
	assert.ok(running.active().includes("delegate"));
	process.env.PI_PLANNER_ONLY_MODE = "native";
	running.branch([]);
	await running.handlers.get("session_start")({ reason: "new" }, running.ctx);
	assert.ok(running.active().includes("delegate"));
	assert.equal(running.appended.at(-1).data.mode, "lite");
	delete process.env.PI_PLANNER_ONLY_MODE;
	running.events.emit(SUBAGENT_DELEGATION_RESPONSE_EVENT, { requestId: request.requestId, nodeId: request.nodeId, status: "completed", agent: request.agent, result: { kind: "text", text: "done" }, usage: usage() });
	await child;
	assert.equal(await running.handlers.get("session_before_switch")({}, running.ctx), undefined);
	process.env.PI_PLANNER_ONLY_CANCEL_GRACE_MS = "1";
	const late = fakePi();
	await late.handlers.get("session_start")({ reason: "new" }, late.ctx);
	const abort = new AbortController();
	const stopping = late.tools.get("delegate").execute("id", { role: "worker", task: "wait for late terminal" }, abort.signal, undefined, late.ctx);
	for (let i = 0; i < 100 && !late.events.emitted.some(([name]) => name === SUBAGENT_DELEGATION_REQUEST_EVENT); i++) await new Promise((resolve) => setImmediate(resolve));
	const lateRequest = late.events.emitted.find(([name]) => name === SUBAGENT_DELEGATION_REQUEST_EVENT)?.[1];
	assert.ok(lateRequest);
	late.events.emit(SUBAGENT_DELEGATION_STARTED_EVENT, { requestId: lateRequest.requestId, nodeId: lateRequest.nodeId });
	abort.abort();
	assert.equal((await stopping).details.status, "stop_unconfirmed");
	for (const event of ["session_before_switch", "session_before_fork", "session_before_tree"]) {
		assert.deepEqual(await late.handlers.get(event)({}, late.ctx), { cancel: true }, `${event} cancels teardown on late cwd lock`);
	}
	await late.commands.get("tech-lead").handler("off", late.ctx);
	assert.match(late.notes.at(-1), /mode change refused/);
	assert.ok(late.active().includes("delegate"));
	late.events.emit(SUBAGENT_DELEGATION_RESPONSE_EVENT, { requestId: lateRequest.requestId, nodeId: lateRequest.nodeId, status: "cancelled", agent: lateRequest.agent });
	assert.equal(await late.handlers.get("session_before_switch")({}, late.ctx), undefined);
	await late.commands.get("tech-lead").handler("off", late.ctx);
	assert.ok(!late.active().includes("delegate"));
	delete process.env.PI_PLANNER_ONLY_CANCEL_GRACE_MS;
} finally {
	rmSync(agentDir, { recursive: true, force: true });
}

// PlannerSession: transitions are testable without the pi event loop.
{
	const s = new PlannerSession();
	assert.equal(s.recordChildRun("refused", undefined), false);
	assert.equal(s.recordChildRun("timed_out", usage()), true);
	assert.deepEqual([s.totals.children, s.totals.failed, s.totals.childTokens], [1, 1, 3_500]);
	// Handoff admission, request consumption, manual retry and reset invariants
	// now run through RootHandoff in handoff.test.mjs, without plugin hooks.
	s.recordRootTurn({ tokens: 10, cost: 0.1 }, 200_000);
	assert.equal(s.claimContextWarning(), true);
	assert.equal(s.claimContextWarning(), false);
	s.recordRootTurn({ tokens: 10, cost: 0.1 }, 100_000);
	s.recordRootTurn({ tokens: 10, cost: 0.1 }, 200_000);
	assert.equal(s.claimContextWarning(), true, "re-arms after dropping below the threshold");
	s.noteCompacted();
	assert.deepEqual([s.rootContext, s.contextWarned], [undefined, false]);
	s.delegationsInFlight = 1;
	s.hidLoader = true;
	s.reset();
	assert.equal(s.totals.rootTokens, 0); // Root handoff reset is covered in handoff.test.mjs.
	assert.deepEqual([s.delegationsInFlight, s.hidLoader], [1, true], "process-scoped fields survive session_start");
	let inFlight;
	await s.trackDelegation(async () => { inFlight = s.delegationsInFlight; });
	assert.deepEqual([inFlight, s.delegationsInFlight], [2, 1]);
}

// timeoutSeconds tool schema registration
{
	const h = fakePi();
	const delegateTool = h.tools.get("delegate");
	const timeoutProp = delegateTool.parameters.properties.timeoutSeconds;
	assert.ok(timeoutProp, "timeoutSeconds parameter should be registered on delegate tool");
	assert.equal(timeoutProp.type, "integer");
	assert.equal(timeoutProp.minimum, 1);
	assert.equal(timeoutProp.maximum, 86400);
	assert.match(timeoutProp.description, /PI_PLANNER_ONLY_TIMEOUT_MS value in milliseconds \(default 600000 = 10 minutes\)/);
}

// PlannerSession per-role lightweight in-memory statistics, reset, and executeDelegate recording
{
	const s = new PlannerSession();
	assert.ok(s.roleStats, "session should have roleStats");
	for (const role of ["worker", "explorer", "validator", "reviewer"]) {
		assert.deepEqual(s.roleStats[role], {
			calls: 0,
			completed: 0,
			timed_out: 0,
			otherFailed: 0,
			refused: 0,
			durationMs: 0,
			durationMissing: 0,
		});
	}

	// Direct recording onto PlannerSession
	s.recordRoleDelegation("worker", "completed", 12_000);
	s.recordRoleDelegation("worker", "timed_out", 60_000);
	s.recordRoleDelegation("explorer", "completed", undefined); // missing duration
	s.recordRoleDelegation("validator", "refused", 5_000); // refused: duration ignored
	s.recordRoleDelegation("reviewer", "failed", 8_000); // otherFailed

	assert.deepEqual(s.roleStats.worker, {
		calls: 2,
		completed: 1,
		timed_out: 1,
		otherFailed: 0,
		refused: 0,
		durationMs: 72_000,
		durationMissing: 0,
	});
	assert.deepEqual(s.roleStats.explorer, {
		calls: 1,
		completed: 1,
		timed_out: 0,
		otherFailed: 0,
		refused: 0,
		durationMs: 0,
		durationMissing: 1,
	});
	assert.deepEqual(s.roleStats.validator, {
		calls: 1,
		completed: 0,
		timed_out: 0,
		otherFailed: 0,
		refused: 1,
		durationMs: 0,
		durationMissing: 0,
	});
	assert.deepEqual(s.roleStats.reviewer, {
		calls: 1,
		completed: 0,
		timed_out: 0,
		otherFailed: 1,
		refused: 0,
		durationMs: 8_000,
		durationMissing: 0,
	});

	// Reset clears all role statistics
	s.reset();
	for (const role of ["worker", "explorer", "validator", "reviewer"]) {
		assert.deepEqual(s.roleStats[role], {
			calls: 0,
			completed: 0,
			timed_out: 0,
			otherFailed: 0,
			refused: 0,
			durationMs: 0,
			durationMissing: 0,
		});
	}

	// Integration via fakePi and executeDelegate (Lite mode):
	process.env.PI_PLANNER_ONLY_MODE = "lite";
	try {
	const h = fakePi();
	await h.handlers.get("session_start")({}, h.ctx);

	let reply = { status: "completed", result: { kind: "text", text: "ok" }, usage: { ...usage(), durationMs: 15_000 } };
	h.events.on(SUBAGENT_DELEGATION_REQUEST_EVENT, (req) => {
		h.events.emit(SUBAGENT_DELEGATION_RESPONSE_EVENT, { requestId: req.requestId, nodeId: req.nodeId, agent: req.agent, ...reply });
	});

	// 1. Worker completed with known duration
	await h.tools.get("delegate").execute("w1", { role: "worker", task: "work 1", timeoutSeconds: 120 }, undefined, undefined, h.ctx);

	// 2. Worker timed out with known duration
	reply = { status: "timed_out", error: "timeout", usage: { ...usage(), durationMs: 45_000 } };
	await h.tools.get("delegate").execute("w2", { role: "worker", task: "work 2" }, undefined, undefined, h.ctx);

	// 3. Explorer completed with missing duration
	reply = { status: "completed", result: { kind: "text", text: "scouted" }, usage: undefined };
	await h.tools.get("delegate").execute("e1", { role: "explorer", task: "explore 1" }, undefined, undefined, h.ctx);

	// 4. Validator refused (illegal timeout)
	const refResult = await h.tools.get("delegate").execute("v1", { role: "validator", task: "val 1", timeoutSeconds: 0 }, undefined, undefined, h.ctx);
	assert.equal(refResult.details.status, "refused");

	// 5. Reviewer completed with known duration = 0
	reply = { status: "completed", result: { kind: "text", text: "looked good" }, usage: { ...usage(), durationMs: 0 } };
	await h.tools.get("delegate").execute("r1", { role: "reviewer", task: "review 1" }, undefined, undefined, h.ctx);

	// 6. Worker failed: non-completed statuses other than timed_out and refused count as incomplete
	reply = { status: "failed", error: "boom" };
	await h.tools.get("delegate").execute("w3", { role: "worker", task: "work 3" }, undefined, undefined, h.ctx);

	// Status command output includes role stats for roles with calls > 0
	await h.commands.get("tech-lead").handler("status", h.ctx);
	const statusMsg = h.notes.at(-1);
	assert.match(statusMsg, /worker: 3 calls/);
	assert.match(statusMsg, /1 completed/);
	assert.match(statusMsg, /1 timed_out/);
	assert.match(statusMsg, /1 incomplete/);
	assert.match(statusMsg, /cumulative duration 1m00s/);
	assert.match(statusMsg, /explorer: 1 call/);
	assert.match(statusMsg, /cumulative duration missing \(1\)/);
	assert.match(statusMsg, /validator: 1 call.*1 refused/);
	assert.match(statusMsg, /reviewer: 1 call.*cumulative duration 0s/);
	assert.match(statusMsg, /concurrent/);

	// Status bar text does NOT contain role breakdown (existing fee/tokens text intact)
	const statusBar = h.statuses.at(-1);
	assert.doesNotMatch(statusBar, /Role stats|calls|runs/);
	assert.equal(h.widgets.length, 0);
	} finally {
		delete process.env.PI_PLANNER_ONLY_MODE;
	}
}

// Native per-role token & cost share belowEditor widget and status breakdown (Native only).
{
	process.env.PI_PLANNER_ONLY_MODE = "native";
	try {
		const tuiUi = fakePi(undefined, undefined, { withWidget: true, uiMode: "tui" });
		await tuiUi.handlers.get("session_start")({ reason: "new" }, tuiUi.ctx);
		assert.equal(tuiUi.widgets.length, 0, "hidden before child usage arrives");

		const costRequests = [];
		tuiUi.events.on("subagents:rpc:v1:request", (req) => { if (req.method === "cost") costRequests.push(req); });
		await tuiUi.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 100, output: 20, cost: { total: 0.01 } } } }, tuiUi.ctx);
		const req1 = costRequests.at(-1);
		tuiUi.events.emit(`subagents:rpc:v1:reply:${req1.requestId}`, {
			version: 1,
			requestId: req1.requestId,
			success: true,
			data: {
				version: 1,
				childTotal: { input: 50_000, output: 10_000, cacheRead: 240_000, cacheWrite: 0, cost: 0.05, turns: 6 },
				unresolvedAsyncChildren: 1,
				children: [
					{ label: "Child 1", agent: "architect", usage: { input: 20_000, output: 5_000, cacheRead: 75_000, cacheWrite: 0, cost: 0.04, turns: 3 } },
					{ label: "Child 2", agent: "worker", usage: { input: 30_000, output: 5_000, cacheRead: 165_000, cacheWrite: 0, cost: 0.01, turns: 3 } },
				],
			},
		});
		assert.equal(tuiUi.widgets.length, 1);
		const mounted = tuiUi.widgets[0];
		assert.equal(mounted.key, ROLE_WIDGET_KEY);
		assert.equal(mounted.options?.placement, "belowEditor");
		assert.equal(typeof mounted.content, "function");

		let renderRequests = 0;
		const component = mounted.content({ requestRender: () => { renderRequests++; } }, tuiUi.ctx.ui.theme);
		const wideLines = component.render(140);
		assert.equal(wideLines.length, 1);
		assert.match(wideLines[0], /architect\(1\).*33%tok 80%\$/);
		assert.match(wideLines[0], /worker\(1\).*67%tok 20%\$/);
		assert.match(wideLines[0], /\+1 async/);
		const narrowLines = component.render(70);
		assert.equal(narrowLines.length, 1);
		assert.match(narrowLines[0], /arch/);

		// Second RPC snapshot updates mounted component in place via requestRender without remounting setWidget.
		await tuiUi.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 100, output: 20, cost: { total: 0.01 } } } }, tuiUi.ctx);
		const req2 = costRequests.at(-1);
		tuiUi.events.emit(`subagents:rpc:v1:reply:${req2.requestId}`, {
			version: 1,
			requestId: req2.requestId,
			success: true,
			data: {
				version: 1,
				childTotal: { input: 60_000, output: 20_000, cacheRead: 320_000, cacheWrite: 0, cost: 0.08, turns: 8 },
				unresolvedAsyncChildren: 0,
				children: [
					{ label: "Child 1", agent: "architect", usage: { input: 20_000, output: 5_000, cacheRead: 75_000, cacheWrite: 0, cost: 0.04, turns: 3 } },
					{ label: "Child 2", agent: "worker", usage: { input: 40_000, output: 15_000, cacheRead: 245_000, cacheWrite: 0, cost: 0.04, turns: 5 } },
				],
			},
		});
		assert.equal(tuiUi.widgets.length, 1, "in-place TUI refresh must not re-call setWidget");
		assert.equal(renderRequests, 1);
		assert.match(component.render(140)[0], /architect\(1\).*25%tok 50%\$/);
		assert.match(component.render(140)[0], /worker\(1\).*75%tok 50%\$/);

		// /tech-lead status includes per-role breakdown while keeping single-line setStatus free of role shares.
		await tuiUi.commands.get("tech-lead").handler("status", tuiUi.ctx);
		assert.match(tuiUi.notes.at(-1), /Subagent roles \(recorded lower bound; shares of child usage\):/);
		assert.match(tuiUi.notes.at(-1), /architect: 1 run · ≥100k tok \(25%\) · ≥\$0\.040 \(50%\)/);
		assert.match(tuiUi.notes.at(-1), /missing or incomplete workflow receipts/i);
		assert.doesNotMatch(tuiUi.statuses.at(-1), /architect|worker|Subagent roles/);

		// RPC failure clears the mounted widget.
		await tuiUi.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 100 } } }, tuiUi.ctx);
		const failReq = costRequests.at(-1);
		tuiUi.events.emit(`subagents:rpc:v1:reply:${failReq.requestId}`, { version: 1, requestId: failReq.requestId, success: false });
		assert.equal(tuiUi.widgets.at(-1).key, ROLE_WIDGET_KEY);
		assert.equal(tuiUi.widgets.at(-1).content, undefined);
		await tuiUi.handlers.get("session_shutdown")({}, tuiUi.ctx);

		// RPC mode passes string[] lines (never a factory function) and clears on off / live Lite switch.
		const rpcUi = fakePi(undefined, undefined, { withWidget: true, uiMode: "rpc" });
		await rpcUi.handlers.get("session_start")({ reason: "new" }, rpcUi.ctx);
		const rpcReqs = [];
		rpcUi.events.on("subagents:rpc:v1:request", (req) => { if (req.method === "cost") rpcReqs.push(req); });
		await rpcUi.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 10 } } }, rpcUi.ctx);
		const rReq = rpcReqs.at(-1);
		rpcUi.events.emit(`subagents:rpc:v1:reply:${rReq.requestId}`, {
			version: 1,
			requestId: rReq.requestId,
			success: true,
			data: {
				version: 1,
				childTotal: { input: 50, output: 50, cacheRead: 0, cacheWrite: 0, cost: 0.02, turns: 2 },
				children: [
					{ label: "Child 1", agent: "scout", usage: { input: 50, output: 50, cacheRead: 0, cacheWrite: 0, cost: 0.02, turns: 2 } },
				],
			},
		});
		const rpcEntry = rpcUi.widgets.at(-1);
		assert.equal(rpcEntry.key, ROLE_WIDGET_KEY);
		assert.equal(rpcEntry.options?.placement, "belowEditor");
		assert.ok(Array.isArray(rpcEntry.content) && rpcEntry.content.length === 1);
		assert.match(rpcEntry.content[0], /scout\(1\) 100%tok 100%\$/);

		// Switching mode via legacy command or live PI_PLANNER_ONLY clears the widget; Lite never mounts it.
		await rpcUi.commands.get("tech-lead").handler("off", rpcUi.ctx);
		assert.equal(rpcUi.widgets.at(-1).content, undefined);
		await rpcUi.commands.get("tech-lead").handler("lite", rpcUi.ctx);
		rpcUi.branch([]);
		await rpcUi.handlers.get("session_start")({ reason: "new" }, rpcUi.ctx);
		const liteBefore = rpcUi.widgets.length;
		await rpcUi.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 10 } } }, rpcUi.ctx);
		assert.equal(rpcUi.widgets.length, liteBefore, "Lite mode never mounts Native role widget");
		await rpcUi.handlers.get("session_shutdown")({}, rpcUi.ctx);
	} finally {
		delete process.env.PI_PLANNER_ONLY_MODE;
	}
}

console.log("index.test: ok");

// Status line: k/M/B units, root share by tokens and by cost, non-completed children counted.
{
	const line = formatTotals({ rootTokens: 4_166_000, rootCost: 3.854, childTokens: 2_822_000, childCost: 0.103, children: 3, failed: 1 });
	assert.equal(line, "root 4.17M $3.854 · children(3, 1 failed) 2.82M $0.103 · root share 60% tok · 97% $");
	assert.equal(formatTotals({ rootTokens: 12_000, rootCost: 0.05, childTokens: 0, childCost: 0, children: 0, failed: 0 }), "root 12k $0.050 · children(0) 0 $0.000");
	assert.equal(formatTotals({ rootTokens: 0, rootCost: 0, childTokens: 500, childCost: 0, children: 1, failed: 0 }), "root 0 $0.000 · children(1) 500 $0.000 · root share 0% tok");
}

// Regression: updateStatus follows effective modeOf(runtime) and session_start guards ctx.hasUI when busy.
{
	process.env.PI_PLANNER_ONLY_MODE = "off";
	const live = fakePi();
	try {
		await live.handlers.get("session_start")({ reason: "new" }, live.ctx);
		assert.match(live.statuses.at(-1), /^tech-lead: off$/);
		delete process.env.PI_PLANNER_ONLY_MODE;
		process.env.PI_PLANNER_ONLY = "1";
		await live.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 1_000, output: 200, cost: { total: 0.01 } } } }, live.ctx);
		assert.match(live.statuses.at(-1), /^tech-lead · root /);
	} finally {
		delete process.env.PI_PLANNER_ONLY_MODE;
		delete process.env.PI_PLANNER_ONLY;
	}

	process.env.PI_PLANNER_ONLY_MODE = "lite";
	const headless = fakePi();
	await headless.handlers.get("session_start")({ reason: "new" }, headless.ctx);
	const reqReady = Promise.withResolvers();
	let pendingReq;
	headless.events.on(SUBAGENT_DELEGATION_REQUEST_EVENT, (req) => { pendingReq = req; reqReady.resolve(); });
	const inFlight = headless.tools.get("delegate").execute("busy-headless", { role: "worker", task: "wait" }, undefined, undefined, headless.ctx);
	await reqReady.promise;
	let notified = 0;
	const headlessCtx = { ...headless.ctx, hasUI: false, ui: { ...headless.ctx.ui, notify: () => { notified++; throw new Error("notify called without UI"); } } };
	process.env.PI_PLANNER_ONLY_MODE = "native";
	try {
		await assert.doesNotReject(headless.handlers.get("session_start")({ reason: "new" }, headlessCtx));
		assert.equal(notified, 0);
	} finally {
		delete process.env.PI_PLANNER_ONLY_MODE;
		headless.events.emit(SUBAGENT_DELEGATION_RESPONSE_EVENT, { requestId: pendingReq.requestId, nodeId: pendingReq.nodeId, status: "completed", agent: pendingReq.agent, result: { kind: "text", text: "ok" }, usage: usage() });
		await inFlight;
	}
}

// Native subagent startup check and /tech-lead setup command integration tests.
{
	const cleanSetupFiles = () => {
		rmSync(join(agentDir, "settings.json"), { force: true });
		if (existsSync(agentDir)) {
			for (const entry of readdirSync(agentDir)) {
				if (entry.startsWith("settings.json.bak.")) rmSync(join(agentDir, entry), { force: true });
			}
		}
	};
	const savedMode = process.env.PI_PLANNER_ONLY_MODE;
	try {
		cleanSetupFiles();
		process.env.PI_PLANNER_ONLY_MODE = "native";

		// 1. Native session_start emits one read-only startup notice without writing settings.json.
		const unconfigured = fakePi(["read", "bash", "subagent"]);
		await unconfigured.handlers.get("session_start")({ reason: "new" }, unconfigured.ctx);
		const firstNotices = unconfigured.notes.filter((m) => /tech-lead native setup:/.test(m));
		assert.equal(firstNotices.length, 1);
		assert.match(firstNotices[0], /\/tech-lead setup/);
		assert.equal(existsSync(join(agentDir, "settings.json")), false);

		// A second session_start on the same extension instance does not duplicate the notice.
		await unconfigured.handlers.get("session_start")({ reason: "new" }, unconfigured.ctx);
		assert.equal(unconfigured.notes.filter((m) => /tech-lead native setup:/.test(m)).length, 1);

		// hasUI: false emits no notice.
		const noUi = fakePi(["read", "subagent"]);
		await noUi.handlers.get("session_start")({ reason: "new" }, { ...noUi.ctx, hasUI: false });
		assert.equal(noUi.notes.length, 0);

		// Lite and off modes emit no native setup notice.
		for (const mode of ["lite", "off"]) {
			process.env.PI_PLANNER_ONLY_MODE = mode;
			const nonNative = fakePi(["read", "subagent"]);
			await nonNative.handlers.get("session_start")({ reason: "new" }, nonNative.ctx);
			assert.equal(nonNative.notes.some((m) => /tech-lead native setup:/.test(m)), false, `${mode} should not emit native setup notice`);
		}

		// 2. /tech-lead setup --check notifies report without writing settings.json.
		process.env.PI_PLANNER_ONLY_MODE = "native";
		const checkHost = fakePi(["read", "subagent"]);
		await checkHost.commands.get("tech-lead").handler("setup --check", checkHost.ctx);
		assert.match(checkHost.notes.at(-1), /reviewer-git\.ts: missing/);
		assert.equal(existsSync(join(agentDir, "settings.json")), false);

		// 3. /tech-lead setup invalid-arg prints usage and does not write.
		await checkHost.commands.get("tech-lead").handler("setup invalid-arg", checkHost.ctx);
		assert.match(checkHost.notes.at(-1), /^Usage: \/tech-lead setup/);
		assert.equal(existsSync(join(agentDir, "settings.json")), false);

		// 4. /tech-lead setup --architect-model writes reviewer-git.ts, git_review, and architect; notifies /reload.
		await checkHost.commands.get("tech-lead").handler("setup --architect-model provider-a/model-a", checkHost.ctx);
		assert.match(checkHost.notes.at(-1), /Run \/reload to apply/);
		const written = JSON.parse(readFileSync(join(agentDir, "settings.json"), "utf8"));
		assert.deepEqual(written.subagents.agentOverrides.reviewer.subagentOnlyExtensions, [DEFAULT_REVIEWER_GIT_PATH]);
		assert.deepEqual(written.subagents.agentOverrides.reviewer.tools, [...REVIEWER_READ_ONLY_TOOLS]);
		assert.deepEqual(written.subagents.agentOverrides.architect, { model: "provider-a/model-a", thinking: "high" });

		// When fully configured, Native session_start emits no notice.
		const configured = fakePi(["read", "subagent"]);
		await configured.handlers.get("session_start")({ reason: "new" }, configured.ctx);
		assert.equal(configured.notes.some((m) => /tech-lead native setup:/.test(m)), false);

		// 5. Interactive UI picker cases: Esc cancels without writing; Skip writes reviewer only; selecting a model writes both.
		const selectCtx = (host, pick) => ({
			...host.ctx,
			modelRegistry: { getAvailable: () => [{ provider: "provider-b", id: "model-b" }] },
			ui: { ...host.ctx.ui, select: async (_title, options) => pick(options) },
		});

		cleanSetupFiles();
		const escHost = fakePi(["read", "subagent"]);
		await escHost.commands.get("tech-lead").handler("setup", selectCtx(escHost, () => undefined));
		assert.match(escHost.notes.at(-1), /cancelled; settings\.json unchanged/);
		assert.equal(existsSync(join(agentDir, "settings.json")), false);

		const skipHost = fakePi(["read", "subagent"]);
		await skipHost.commands.get("tech-lead").handler("setup", selectCtx(skipHost, (options) => options.find((o) => o.startsWith("Skip"))));
		assert.match(skipHost.notes.at(-1), /Run \/reload to apply/);
		const afterSkip = JSON.parse(readFileSync(join(agentDir, "settings.json"), "utf8"));
		assert.equal("architect" in afterSkip.subagents.agentOverrides, false);
		assert.ok(afterSkip.subagents.agentOverrides.reviewer.tools.includes("git_review"));

		cleanSetupFiles();
		const pickHost = fakePi(["read", "subagent"]);
		await pickHost.commands.get("tech-lead").handler("setup", selectCtx(pickHost, (options) => options.find((o) => o.startsWith("provider-b/model-b"))));
		assert.match(pickHost.notes.at(-1), /Run \/reload to apply/);
		const afterPick = JSON.parse(readFileSync(join(agentDir, "settings.json"), "utf8"));
		assert.deepEqual(afterPick.subagents.agentOverrides.architect, { model: "provider-b/model-b", thinking: "high" });
	} finally {
		cleanSetupFiles();
		if (savedMode === undefined) delete process.env.PI_PLANNER_ONLY_MODE;
		else process.env.PI_PLANNER_ONLY_MODE = savedMode;
	}
}

const confirmBrief = "Continue the original parser migration and validate the edge cases. ".repeat(5);

async function scheduleConfirmBrief(check, id, brief = confirmBrief, ctx = check.ctx) {
	await check.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200_000, output: 0 } } }, ctx);
	const result = await check.tools.get("handoff").execute(id, { brief, progress }, undefined, undefined, ctx);
	assert.equal(result.details.ok, true, result.content[0].text);
}

function confirmHandoffFixture(t, options) {
	process.env.PI_PLANNER_ONLY_HANDOFF = "confirm";
	process.env.PI_PLANNER_ONLY_MODE = "lite";
	t.after(() => {
		delete process.env.PI_PLANNER_ONLY_HANDOFF;
		delete process.env.PI_PLANNER_ONLY_MODE;
	});
	return fakePi(undefined, undefined, { startReplacement: true, ...options });
}

const faultBrief = "Continue the parser migration with the previously agreed validation steps. ".repeat(5);
const handoffCommand = (check, command = "handoff", ctx = check.replacementCtx) => check.commands.get("tech-lead").handler(command, ctx);
const faultChain = check => check.appended.filter(entry => entry.customType === HANDOFF_CHAIN_ENTRY).map(entry => entry.data.count);
const faultModes = check => check.appended.filter(entry => entry.customType === MODE_ENTRY).map(entry => entry.data.mode);
const adoptedTransfer = check => check.replacementCtx.sessionManager.getBranch().find(entry => entry.customType === HANDOFF_TRANSFER_ENTRY).data;

function autoHandoffFixture(t, options = { startReplacement: true }) {
	process.env.PI_PLANNER_ONLY_HANDOFF = "auto";
	process.env.PI_PLANNER_ONLY_MODE = "lite";
	t.after(() => {
		delete process.env.PI_PLANNER_ONLY_HANDOFF;
		delete process.env.PI_PLANNER_ONLY_MODE;
		rmSync(agentDir, { recursive: true, force: true });
	});
	return fakePi(undefined, undefined, options);
}

async function scheduleFaultBrief(check, { user = false } = {}) {
	if (user) await handoffCommand(check, "handoff", check.ctx);
	else await check.handlers.get("message_end")({ message: { role: "assistant", usage: { input: 200_000, output: 0 } } }, check.ctx);
	const result = await check.tools.get("handoff").execute("fault-brief", { brief: faultBrief, progress }, undefined, undefined, check.ctx);
	assert.equal(result.details.ok, true, result.content[0].text);
}

async function assertNoAutomaticHandoff(check) {
	const calls = check.sessionCalls.length, queued = check.sentUserMessages.length;
	await check.handlers.get("agent_settled")({}, check.replacementCtx);
	assert.equal(check.sessionCalls.length, calls, "agent_settled must not replace the session");
	assert.equal(check.sentUserMessages.length, queued, "agent_settled must not queue the manual-only brief");
}

test("FI-1: appendCustomEntry failure puts the prompt in the editor without recording delivery", async t => {
	const check = autoHandoffFixture(t, { startReplacement: true, setupThrows: true });
	await check.handlers.get("session_start")({ reason: "new" }, check.ctx);
	await scheduleFaultBrief(check, { user: true });
	process.env.PI_PLANNER_ONLY_MODE = "off";
	const newSession = check.ctx.newSession;
	let replacement, prompt;
	check.ctx.newSession = opts => (replacement = newSession({ ...opts, setup: sm => opts.setup({ ...sm, appendCustomEntry: (type, data) => {
		prompt = data.prompt;
		return sm.appendCustomEntry(type, data);
	} }) }));
	await assert.doesNotReject(handoffCommand(check, "handoff", check.ctx));
	assert.equal(check.sessionCalls.length, 1);
	await assert.doesNotReject(replacement);
	assert.equal(check.withSessionError, undefined);
	assert.ok(prompt?.includes(faultBrief));
	assert.equal(check.replaced.editor.at(-1), prompt);
	assert.match(check.replaced.notes.join("\n"), /appendCustomEntry boom.*brief was not sent.*tech-lead mode lite was not carried over \(now off\).*handoff chain count was not carried over/);
	assert.equal(check.replaced.sent.length, 0);
	assert.deepEqual(faultChain(check), []);
});

test("FI-2: a refused setModel leaves one manual retry and no automatic resend", async t => {
	const options = { startReplacement: true, setModelResult: false };
	const check = autoHandoffFixture(t, options);
	await scheduleFaultBrief(check);
	await handoffCommand(check, "handoff", check.ctx);
	assert.match(check.replaced.notes.join("\n"), /settings could not be restored \(host refused model provider-a\/model-a\)/);
	assert.equal(check.replaced.sent.length, 0);
	options.setModelResult = true;
	await assertNoAutomaticHandoff(check);
	await handoffCommand(check);
	assert.equal(check.sessionCalls.length, 2);
	assert.deepEqual(check.replaced.sent, [adoptedTransfer(check).prompt]);
	assert.ok(check.replaced.sent[0].includes(faultBrief));
});

test("FI-3: rejectAfterInput preserves the recorded count and only allows manual retry", async t => {
	const check = autoHandoffFixture(t, { startReplacement: true, rejectAfterInput: true });
	await scheduleFaultBrief(check);
	await handoffCommand(check, "handoff", check.ctx);
	const transfer = adoptedTransfer(check);
	assert.notEqual(transfer.chain.recorded, transfer.chain.base, "acceptance must advance the Root count");
	assert.deepEqual(faultChain(check), [transfer.chain.base, transfer.chain.recorded]);
	assert.match(check.replaced.notes.join("\n"), /could not be confirmed \(send interrupted after input\)/);
	await assertNoAutomaticHandoff(check);
	assert.deepEqual(await check.handlers.get("input")({ type: "input", text: transfer.prompt, source: "extension" }, check.replacementCtx), { action: "handled" });
	// Observe the manual retry request without starting another delivery of an uncertain turn.
	let manualRetries = 0;
	check.replacementCtx.newSession = async () => { manualRetries++; return { cancelled: true }; };
	await handoffCommand(check);
	assert.equal(manualRetries, 1, "the uncertain brief must remain available for manual retry");
	assert.deepEqual(check.replaced.sent, [transfer.prompt]);
	assert.equal(faultChain(check).at(-1), transfer.chain.recorded);
});

test("FI-5: replacement delivers without any old pi or ctx access", async t => {
	const check = autoHandoffFixture(t, { startReplacement: true, invalidateSource: true });
	await scheduleFaultBrief(check);
	await handoffCommand(check, "handoff", check.ctx);
	const transfer = adoptedTransfer(check);
	assert.deepEqual(check.replaced.sent, [transfer.prompt]);
	assert.deepEqual(faultChain(check), [transfer.chain.base, transfer.chain.recorded]);
	assert.equal(check.oldModelCalls(), 0, "old pi.setModel must not be called");
	assert.equal(check.oldAppendEntryCalls(), 0, "old pi.appendEntry must not be called");
	assert.deepEqual(check.staleSourceAccesses, [], "old pi/ctx must not be used, even from a swallowed error path");
});

test("FI-6c: off while adopt is suspended suppresses late input and discards the brief", { timeout: 5000 }, async t => {
	const started = Promise.withResolvers(), release = Promise.withResolvers();
	const check = autoHandoffFixture(t, { startReplacement: true, onSetModel: async () => {
		started.resolve();
		await release.promise;
	} });
	await scheduleFaultBrief(check);
	const dispatch = handoffCommand(check, "handoff", check.ctx);
	try {
		await Promise.race([started.promise, dispatch.then(() => assert.fail("handoff finished without suspending model restore"))]);
		await handoffCommand(check, "off");
	} finally {
		release.resolve();
		await dispatch;
	}
	const transfer = adoptedTransfer(check);
	assert.notEqual(transfer.chain.recorded, transfer.chain.base);
	// off fails withSession's mode check. Inject the late delivery separately to exercise input suppression.
	assert.deepEqual(await check.handlers.get("input")({ type: "input", text: transfer.prompt, source: "extension" }, check.replacementCtx), { action: "handled" });
	assert.match(check.replaced.notes.join("\n"), /stale handoff delivery suppressed/);
	assert.equal(check.replaced.sent.length, 0);
	assert.deepEqual(faultChain(check), [transfer.chain.base]);
	await handoffCommand(check);
	assert.equal(check.sessionCalls.length, 1, "off during adopt must discard the retryable brief");
	assert.equal(check.replaced.sent.length, 0);
});

for (const [outcome, setModelThrowOnce] of [["successful", false], ["failed", true]]) {
	test(`FI-6d: off after ${outcome} adopt keeps the brief for one manual retry`, async t => {
		let starts = 0;
		const check = autoHandoffFixture(t, { startReplacement: true, setModelThrowOnce,
			afterSessionStart: async (_handlers, commands, ctx) => {
				if (starts++ === 0) await commands.get("tech-lead").handler("off", ctx);
			},
		});
		await scheduleFaultBrief(check);
		await handoffCommand(check, "handoff", check.ctx);
		const transfer = adoptedTransfer(check);
		assert.equal(faultModes(check).at(-1), "off");
		if (setModelThrowOnce) assert.match(check.replaced.notes.join("\n"), /settings could not be restored \(setModel boom\)/);
		else assert.deepEqual(check.activeModel(), { provider: transfer.selection.provider, id: transfer.selection.id });
		assert.equal(check.replaced.sent.length, 0);
		await assertNoAutomaticHandoff(check);
		const calls = check.sessionCalls.length;
		await handoffCommand(check);
		assert.equal(check.sessionCalls.length, calls + 1, "off after adopt must preserve the pending brief");
		assert.deepEqual(check.replaced.sent, [adoptedTransfer(check).prompt]);
		assert.ok(check.replaced.sent[0].includes(faultBrief));
		assert.equal(faultModes(check).at(-1), transfer.mode);
	});
}

test("FI-7: takeTransfer adopts a transfer only once on repeated new session_start", async t => {
	const check = autoHandoffFixture(t);
	await check.handlers.get("session_start")({ reason: "new" }, check.ctx);
	await scheduleFaultBrief(check);
	process.env.PI_PLANNER_ONLY_MODE = "off";
	await handoffCommand(check, "handoff", check.ctx);
	assert.equal(faultModes(check).at(-1), adoptedTransfer(check).mode);
	assert.notEqual(initialMode(), adoptedTransfer(check).mode);
	const chain = faultChain(check), calls = check.modelCalls(), modes = faultModes(check);
	assert.equal(calls, 1, "the first session_start must restore the source model");
	const start = check.handlers.get("session_start");
	await start({ reason: "new" }, check.replacementCtx);
	assert.deepEqual(faultChain(check), chain, "the second session_start must not rewrite the base count");
	assert.deepEqual(faultModes(check), [...modes, initialMode()]);
	assert.equal(check.modelCalls(), calls);
});

test("FI-8a: confirm handoff keeps a failed model restore available for manual editor retry", async t => {
	const check = confirmHandoffFixture(t, { setModelThrowOnce: true });
	await scheduleConfirmBrief(check, "confirm-restore-failure");
	await check.commands.get("tech-lead").handler("handoff", check.ctx);
	assert.equal(check.replaced.editor.length, 0);
	assert.equal(check.replaced.sent.length, 0);
	assert.ok(check.replaced.notes.some(note => /\/tech-lead handoff.*retry.*drop/i.test(note)));
	const calls = check.sessionCalls.length;
	const messages = check.sentUserMessages.length;
	await check.handlers.get("agent_settled")({}, check.replacementCtx);
	assert.equal(check.sessionCalls.length, calls);
	assert.equal(check.sentUserMessages.length, messages, "failed restore must not queue a retry");
	await check.commands.get("tech-lead").handler("handoff", check.replacementCtx);
	assert.equal(check.replaced.editor.length, 1);
	assert.ok(check.replaced.editor[0].includes(confirmBrief));
	assert.equal(check.replaced.sent.length, 0);
});

test("FI-8b: confirm handoff falls back to the editor when writing the transfer fails", async t => {
	const check = confirmHandoffFixture(t, { setupThrows: true });
	await scheduleConfirmBrief(check, "confirm-setup-failure");
	await check.commands.get("tech-lead").handler("handoff", check.ctx);
	assert.equal(check.replaced.editor.length, 1);
	assert.ok(check.replaced.editor[0].includes(confirmBrief));
	assert.match(check.replaced.notes.join("\n"), /brief was not sent and was placed in the editor/);
	await check.commands.get("tech-lead").handler("handoff", check.replacementCtx);
	assert.equal(check.replaced.editor.length, 1);
	assert.match(check.sentUserMessages.at(-1)?.[0], /Call the handoff tool/);
});

test("FI-8c: a late confirm model restore failure does not replace a fresh Root brief", { timeout: 5000 }, async t => {
	const started = Promise.withResolvers(), release = Promise.withResolvers();
	let modelAttempts = 0;
	const check = confirmHandoffFixture(t, { onSetModel: async () => {
		if (modelAttempts++ !== 0) return;
		started.resolve();
		await release.promise;
		throw new Error("late old model failure");
	} });
	await scheduleConfirmBrief(check, "confirm-old-root");
	const dispatch = check.commands.get("tech-lead").handler("handoff", check.ctx);
	const freshBrief = "Fresh Root work: validate the replacement parser, not the original migration. ".repeat(5);
	try {
		await Promise.race([started.promise, dispatch.then(() => assert.fail("handoff finished without suspending model restore"))]);
		// Re-raise context in the new instance; do not request a user handoff, which would send instead of editing.
		await scheduleConfirmBrief(check, "confirm-fresh-root", freshBrief, check.replacementCtx);
	} finally {
		release.resolve();
		await dispatch;
	}
	await check.commands.get("tech-lead").handler("handoff", check.replacementCtx);
	assert.ok(check.replaced.editor.at(-1)?.includes(freshBrief), "the editor must contain the fresh brief");
	assert.ok(!check.replaced.editor.at(-1).includes(confirmBrief), "the late failure must not restore the old brief");
});

test("native mode before_agent_start appends optional classifier routing hint and falls back safely", async () => {
	const h = fakePi(["read", "bash", "subagent_dispatch"]);
	await h.commands.get("tech-lead").handler("native", h.ctx);
	await h.handlers.get("session_start")({ reason: "startup" }, h.ctx);

	// 1. No classifier available -> unchanged NATIVE_PROMPT
	h.ctx.modelRegistry = { getAvailableOfType: () => [] };
	const noCls = await h.handlers.get("before_agent_start")({ systemPrompt: "BASE", prompt: "fix bug" }, h.ctx);
	assert.equal(noCls.systemPrompt, `BASE\n\n${NATIVE_PROMPT}`);

	// 2. Classifier returns high-confidence choice -> routing hint appended
	let capturedContext;
	h.ctx.modelRegistry = {
		getAvailableOfType: (type) => (type === "classifier" ? [{ provider: "p", id: "cls" }] : []),
		classify: async (_model, context) => {
			capturedContext = context;
			return { answers: { route: { type: "choice", choice: "scout_first", confidence: 0.88, probabilities: { scout_first: 0.88 } } } };
		},
	};
	const withHint = await h.handlers.get("before_agent_start")({ systemPrompt: "BASE", prompt: "where is auth handled?" }, h.ctx);
	assert.equal(capturedContext.state.prompt, "where is auth handled?");
	assert.ok(withHint.systemPrompt.startsWith(`BASE\n\n${NATIVE_PROMPT}\n[routing-hint:`));
	assert.match(withHint.systemPrompt, /scout/);

	// 3. Low confidence -> no hint
	h.ctx.modelRegistry.classify = async () => ({ answers: { route: { type: "choice", choice: "local", confidence: 0.4, probabilities: { local: 0.4 } } } });
	const lowConf = await h.handlers.get("before_agent_start")({ systemPrompt: "BASE", prompt: "typo" }, h.ctx);
	assert.equal(lowConf.systemPrompt, `BASE\n\n${NATIVE_PROMPT}`);

	// 4. Classifier throws -> safe fallback
	h.ctx.modelRegistry.classify = async () => { throw new Error("classifier unavailable"); };
	const failed = await h.handlers.get("before_agent_start")({ systemPrompt: "BASE", prompt: "anything" }, h.ctx);
	assert.equal(failed.systemPrompt, `BASE\n\n${NATIVE_PROMPT}`);
});
