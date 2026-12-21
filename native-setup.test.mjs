import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { test } from "node:test";
import {
	DEFAULT_REVIEWER_GIT_PATH,
	REVIEWER_READ_ONLY_TOOLS,
	applyNativeSetup,
	collectModelCandidates,
	formatSetupCheckReport,
	formatStartupNotice,
	inspectNativeSetup,
} from "./native-setup.ts";
import { tempDir } from "./test-helpers.mjs";

const repo = resolve(import.meta.dirname);
const cliPath = join(repo, "scripts", "setup-native.mjs");

function makeDir(t, prefix) {
	const dir = tempDir(prefix);
	t.after(() => rmSync(dir, { recursive: true, force: true }));
	return dir;
}

function writeSettings(agentDir, content) {
	writeFileSync(join(agentDir, "settings.json"), typeof content === "string" ? content : `${JSON.stringify(content, null, 2)}\n`, "utf8");
}

function readSettings(agentDir) {
	return JSON.parse(readFileSync(join(agentDir, "settings.json"), "utf8"));
}

function backupFiles(agentDir) {
	return readdirSync(agentDir).filter((name) => name.startsWith("settings.json.bak."));
}

test("inspectNativeSetup reports missing settings.json", (t) => {
	const agentDir = makeDir(t, "setup-missing-");
	const report = inspectNativeSetup({ agentDir, activeTools: ["read", "subagent"] });
	assert.equal(report.settingsStatus, "missing");
	assert.equal(report.reviewerGitStatus, "missing");
	assert.equal(report.reviewerToolsStatus, "missing");
	assert.equal(report.architectModelStatus, "missing");
	assert.equal(report.piSubagentsStatus, "ok");
	assert.equal(report.needsReviewerSetup, true);
	assert.equal(report.isReady, false);

	const notice = formatStartupNotice(report);
	assert.ok(notice);
	assert.equal(notice.level, "warning");
	assert.match(notice.text, /reviewer-git\.ts missing/);
	assert.match(notice.text, /\/tech-lead setup/);
});

test("inspectNativeSetup handles exact and ~/ paths as ready when configured", (t) => {
	const root = makeDir(t, "setup-ready-");
	const homeDir = join(root, "home");
	const agentDir = join(homeDir, ".pi", "agent");
	const pkgDir = join(homeDir, "pkg");
	const fakeReviewerGit = join(pkgDir, "reviewer-git.ts");
	mkdirSync(agentDir, { recursive: true });
	mkdirSync(pkgDir, { recursive: true });
	writeFileSync(fakeReviewerGit, "export default function () {}\n", "utf8");

	writeSettings(agentDir, {
		packages: ["npm:pi-subagents"],
		subagents: {
			agentOverrides: {
				architect: { model: "provider-strong/model-x", thinking: "high" },
				reviewer: {
					model: "provider-mid/model-y",
					subagentOnlyExtensions: ["~/pkg/reviewer-git.ts"],
					tools: [...REVIEWER_READ_ONLY_TOOLS],
				},
			},
		},
	});

	const report = inspectNativeSetup({ agentDir, homeDir, reviewerGitPath: fakeReviewerGit });
	assert.equal(report.settingsStatus, "ok");
	assert.equal(report.reviewerGitStatus, "ok");
	assert.equal(report.reviewerToolsStatus, "ok");
	assert.equal(report.architectModelStatus, "ok");
	assert.equal(report.architectModel, "provider-strong/model-x");
	assert.equal(report.piSubagentsStatus, "ok");
	assert.equal(report.needsReviewerSetup, false);
	assert.equal(report.hasAdvisory, false);
	assert.equal(report.isReady, true);
	assert.equal(formatStartupNotice(report), undefined);
});

test("inspectNativeSetup detects stale/duplicate reviewer-git.ts and missing git_review", (t) => {
	const agentDir = makeDir(t, "setup-stale-");
	writeSettings(agentDir, {
		packages: [{ source: "npm:pi-subagents" }],
		subagents: {
			agentOverrides: {
				architect: { model: "provider/a" },
				reviewer: {
					subagentOnlyExtensions: [
						"/nonexistent/old/reviewer-git.ts",
						DEFAULT_REVIEWER_GIT_PATH,
					],
					tools: ["read", "grep", "find", "ls", "watchdog_diff", "contact_supervisor"],
				},
			},
		},
	});
	const report = inspectNativeSetup({ agentDir });
	assert.equal(report.reviewerGitStatus, "stale");
	assert.equal(report.reviewerToolsStatus, "missing");
	assert.equal(report.needsReviewerSetup, true);
	const notice = formatStartupNotice(report);
	assert.ok(notice);
	assert.equal(notice.level, "warning");
	assert.match(notice.text, /reviewer-git\.ts path stale or duplicated/);
	assert.match(notice.text, /reviewer\.tools missing git_review/);
});

test("inspectNativeSetup emits info notice when only architect.model is unset, warning when pi-subagents is missing", (t) => {
	const agentDir = makeDir(t, "setup-advisory-");
	writeSettings(agentDir, {
		packages: ["npm:pi-subagents"],
		subagents: {
			agentOverrides: {
				reviewer: {
					subagentOnlyExtensions: [DEFAULT_REVIEWER_GIT_PATH],
					tools: [...REVIEWER_READ_ONLY_TOOLS],
				},
			},
		},
	});
	const onlyArchitectMissing = inspectNativeSetup({ agentDir, activeTools: ["read", "subagent"] });
	assert.equal(onlyArchitectMissing.needsReviewerSetup, false);
	assert.equal(onlyArchitectMissing.architectModelStatus, "missing");
	assert.equal(onlyArchitectMissing.hasAdvisory, true);
	const infoNotice = formatStartupNotice(onlyArchitectMissing);
	assert.ok(infoNotice);
	assert.equal(infoNotice.level, "info");
	assert.match(infoNotice.text, /packaged architect falls back to subagents\.defaultModel/);

	writeSettings(agentDir, {
		packages: [],
		subagents: {
			agentOverrides: {
				architect: { model: "provider/a" },
				reviewer: {
					subagentOnlyExtensions: [DEFAULT_REVIEWER_GIT_PATH],
					tools: [...REVIEWER_READ_ONLY_TOOLS],
				},
			},
		},
	});
	const missingSubagents = inspectNativeSetup({ agentDir, activeTools: ["read", "bash"] });
	assert.equal(missingSubagents.piSubagentsStatus, "missing");
	const warnNotice = formatStartupNotice(missingSubagents);
	assert.ok(warnNotice);
	assert.equal(warnNotice.level, "warning");
	assert.match(warnNotice.text, /pi-subagents not active\/configured/);
});

test("applyNativeSetup initializes missing settings.json without adding architect unless requested", (t) => {
	const agentDir = makeDir(t, "setup-fresh-apply-");
	const res = applyNativeSetup({ agentDir });
	assert.equal(res.ok, true);
	assert.equal(res.changed, true);
	assert.equal(res.backupPath, undefined);
	assert.equal(backupFiles(agentDir).length, 0);

	const saved = readSettings(agentDir);
	assert.deepEqual(saved.subagents.agentOverrides.reviewer.subagentOnlyExtensions, [DEFAULT_REVIEWER_GIT_PATH]);
	assert.deepEqual(saved.subagents.agentOverrides.reviewer.tools, [...REVIEWER_READ_ONLY_TOOLS]);
	assert.equal("architect" in saved.subagents.agentOverrides, false);
	assert.ok(res.warnings.some((w) => /architect\.model is unset/.test(w)));

	// Idempotent second run writes nothing and makes no backup.
	const second = applyNativeSetup({ agentDir });
	assert.equal(second.ok, true);
	assert.equal(second.changed, false);
	assert.equal(second.backupPath, undefined);
	assert.equal(backupFiles(agentDir).length, 0);
});

test("applyNativeSetup preserves unrelated config, deduplicates stale reviewer-git.ts, backs up exact original, and supports --architect-model", (t) => {
	const agentDir = makeDir(t, "setup-patch-");
	const original = {
		packages: ["npm:pi-subagents", "https://github.com/example/other"],
		defaultProvider: "p1",
		defaultModel: "m1",
		subagents: {
			defaultModel: "p1/m1",
			agentOverrides: {
				worker: { model: "p2/worker", thinking: "medium" },
				architect: { thinking: "medium" },
				reviewer: {
					model: "p1/reviewer",
					subagentOnlyExtensions: ["/vendor/custom-ext.ts", "/stale/one/reviewer-git.ts", "/stale/two/reviewer-git.ts"],
					tools: ["read", "grep", "watchdog_diff"],
				},
			},
		},
	};
	const originalRaw = `${JSON.stringify(original, null, 4)}\n`;
	writeSettings(agentDir, originalRaw);

	// Dry run performs zero disk modifications.
	const dry = applyNativeSetup({ agentDir, architectModel: "p1/arch", dryRun: true });
	assert.equal(dry.ok, true);
	assert.equal(dry.changed, true);
	assert.equal(dry.backupPath, undefined);
	assert.equal(readFileSync(join(agentDir, "settings.json"), "utf8"), originalRaw);
	assert.equal(backupFiles(agentDir).length, 0);

	// Real run patches reviewer, keeps existing architect.thinking, preserves unrelated fields, and writes exact backup.
	const now = new Date(2026, 11, 7, 14, 0, 5);
	const res = applyNativeSetup({ agentDir, architectModel: "p1/arch", now });
	assert.equal(res.ok, true);
	assert.equal(res.changed, true);
	assert.ok(res.backupPath && existsSync(res.backupPath));
	assert.equal(readFileSync(res.backupPath, "utf8"), originalRaw);

	const saved = readSettings(agentDir);
	assert.deepEqual(saved.packages, original.packages);
	assert.deepEqual(saved.subagents.agentOverrides.worker, original.subagents.agentOverrides.worker);
	assert.equal(saved.subagents.agentOverrides.reviewer.model, "p1/reviewer");
	assert.deepEqual(saved.subagents.agentOverrides.reviewer.subagentOnlyExtensions, ["/vendor/custom-ext.ts", DEFAULT_REVIEWER_GIT_PATH]);
	assert.deepEqual(saved.subagents.agentOverrides.reviewer.tools, ["read", "grep", "watchdog_diff", "git_review"]);
	assert.deepEqual(saved.subagents.agentOverrides.architect, { thinking: "medium", model: "p1/arch" });

	// Default thinking is populated when architect override did not exist before.
	const freshArchDir = makeDir(t, "setup-arch-default-");
	const archRes = applyNativeSetup({ agentDir: freshArchDir, architectModel: "p1/arch" });
	assert.equal(archRes.ok, true);
	assert.deepEqual(readSettings(freshArchDir).subagents.agentOverrides.architect, { model: "p1/arch", thinking: "high" });
});

test("fault-injection guards: malformed JSON, malformed nested structures, forbidden reviewer tools, and missing reviewer-git.ts refuse without modifying files", (t) => {
	// 1. Corrupted JSON & non-object root
	for (const badContent of ["{bad json", "[]\n", "\"string\"\n"]) {
		const agentDir = makeDir(t, "setup-bad-json-");
		writeSettings(agentDir, badContent);
		const report = inspectNativeSetup({ agentDir });
		assert.equal(report.settingsStatus, "invalid");
		assert.equal(report.needsReviewerSetup, true);
		const res = applyNativeSetup({ agentDir });
		assert.equal(res.ok, false);
		assert.equal(res.changed, false);
		assert.equal(readFileSync(join(agentDir, "settings.json"), "utf8"), badContent);
		assert.equal(backupFiles(agentDir).length, 0);
	}

	// 2. Malformed nested structures
	for (const malformed of [
		{ subagents: "bad" },
		{ subagents: { agentOverrides: [] } },
		{ subagents: { agentOverrides: { reviewer: { tools: "read" } } } },
		{ subagents: { agentOverrides: { reviewer: { subagentOnlyExtensions: {} } } } },
		{ subagents: { agentOverrides: { reviewer: { subagentOnlyExtensions: [123] } } } },
	]) {
		const agentDir = makeDir(t, "setup-bad-struct-");
		const raw = JSON.stringify(malformed);
		writeSettings(agentDir, raw);
		const report = inspectNativeSetup({ agentDir });
		assert.ok(report.structureErrors.length > 0);
		assert.equal(report.needsReviewerSetup, true);
		const res = applyNativeSetup({ agentDir });
		assert.equal(res.ok, false);
		assert.equal(readFileSync(join(agentDir, "settings.json"), "utf8"), raw);
		assert.equal(backupFiles(agentDir).length, 0);
	}

	// 3. Forbidden tools in reviewer.tools
	const forbiddenDir = makeDir(t, "setup-forbidden-");
	const forbiddenRaw = JSON.stringify({
		subagents: { agentOverrides: { reviewer: { tools: ["read", "bash", "write"] } } },
	});
	writeSettings(forbiddenDir, forbiddenRaw);
	const forbiddenReport = inspectNativeSetup({ agentDir: forbiddenDir });
	assert.equal(forbiddenReport.reviewerToolsStatus, "forbidden");
	assert.deepEqual(forbiddenReport.forbiddenTools, ["bash", "write"]);
	const forbiddenRes = applyNativeSetup({ agentDir: forbiddenDir });
	assert.equal(forbiddenRes.ok, false);
	assert.match(forbiddenRes.error, /forbidden tools/i);
	assert.equal(readFileSync(join(forbiddenDir, "settings.json"), "utf8"), forbiddenRaw);
	assert.equal(backupFiles(forbiddenDir).length, 0);

	// 4. Missing reviewer-git.ts path on disk
	const missingExtDir = makeDir(t, "setup-missing-ext-");
	const missingExtRes = applyNativeSetup({ agentDir: missingExtDir, reviewerGitPath: join(missingExtDir, "does-not-exist-reviewer-git.ts") });
	assert.equal(missingExtRes.ok, false);
	assert.match(missingExtRes.error, /not found/);
	assert.equal(existsSync(join(missingExtDir, "settings.json")), false);

	// 5. Empty --architect-model value
	const emptyModelDir = makeDir(t, "setup-empty-model-");
	const emptyModelRes = applyNativeSetup({ agentDir: emptyModelDir, architectModel: "   " });
	assert.equal(emptyModelRes.ok, false);
	assert.equal(existsSync(join(emptyModelDir, "settings.json")), false);
});

test("collectModelCandidates deduplicates and orders current, settings default, overrides, and available models", (t) => {
	const agentDir = makeDir(t, "setup-candidates-");
	writeSettings(agentDir, {
		defaultProvider: "p-default",
		defaultModel: "m-default",
		subagents: {
			agentOverrides: {
				worker: { model: "p-worker/m-worker" },
				reviewer: { model: "p-root/m-root" },
			},
		},
	});
	const report = inspectNativeSetup({ agentDir });
	const candidates = collectModelCandidates(report, {
		currentModel: { provider: "p-root", id: "m-root" },
		availableModels: [
			{ provider: "p-root", id: "m-root" },
			{ provider: "p-avail", id: "m-avail" },
		],
	});
	assert.deepEqual(candidates, [
		{ id: "p-root/m-root", label: "p-root/m-root (current Root model)" },
		{ id: "p-default/m-default", label: "p-default/m-default (settings default)" },
		{ id: "p-worker/m-worker", label: "p-worker/m-worker (existing subagent override)" },
		{ id: "p-avail/m-avail", label: "p-avail/m-avail" },
	]);
});

test("CLI scripts/setup-native.mjs end-to-end (--check, --dry-run, apply, --architect-model, invalid flags)", (t) => {
	const agentDir = makeDir(t, "setup-cli-");
	const env = { ...process.env, PI_CODING_AGENT_DIR: agentDir };

	// --check exits 1 when unconfigured
	const checkFail = spawnSync(process.execPath, [cliPath, "--check"], { cwd: repo, env, encoding: "utf8" });
	assert.equal(checkFail.status, 1, checkFail.stderr);
	assert.match(checkFail.stdout, /reviewer-git\.ts: missing/);

	// --dry-run exits 0 and makes no disk writes
	const dry = spawnSync(process.execPath, [cliPath, "--dry-run"], { cwd: repo, env, encoding: "utf8" });
	assert.equal(dry.status, 0, dry.stderr);
	assert.match(dry.stdout, /Planned changes \(dry-run\)/);
	assert.equal(existsSync(join(agentDir, "settings.json")), false);

	// Default apply writes reviewer config
	const applyRes = spawnSync(process.execPath, [cliPath], { cwd: repo, env, encoding: "utf8" });
	assert.equal(applyRes.status, 0, applyRes.stderr);
	assert.match(applyRes.stdout, /Restart Pi or run \/reload/);
	assert.equal(readSettings(agentDir).subagents.agentOverrides.reviewer.tools.includes("git_review"), true);

	// --check exits 0 after reviewer setup (even without architect.model)
	const checkOk = spawnSync(process.execPath, [cliPath, "--check"], { cwd: repo, env, encoding: "utf8" });
	assert.equal(checkOk.status, 0, checkOk.stderr);
	assert.match(formatSetupCheckReport(inspectNativeSetup({ agentDir })), /Reviewer setup is OK/);

	// --architect-model adds architect override and creates backup of previous settings.json
	const archApply = spawnSync(process.execPath, [cliPath, "--architect-model", "cli-provider/arch-model"], { cwd: repo, env, encoding: "utf8" });
	assert.equal(archApply.status, 0, archApply.stderr);
	assert.equal(readSettings(agentDir).subagents.agentOverrides.architect.model, "cli-provider/arch-model");
	assert.equal(backupFiles(agentDir).length, 1);

	// Invalid flag exits non-zero
	const badFlag = spawnSync(process.execPath, [cliPath, "--unknown-flag"], { cwd: repo, env, encoding: "utf8" });
	assert.notEqual(badFlag.status, 0);
	assert.match(badFlag.stderr, /Usage:/);
});

test("inspectNativeSetup recognizes pi-subagents v0.91 split tools (subagent_*, bg_wait)", (t) => {
	const agentDir = makeDir(t, "setup-v091-");
	const report = inspectNativeSetup({ agentDir, activeTools: ["read", "bash", "subagent_dispatch", "bg_wait"] });
	assert.equal(report.piSubagentsStatus, "ok");
	const missing = inspectNativeSetup({ agentDir, activeTools: ["read", "bash"] });
	assert.equal(missing.piSubagentsStatus, "missing");
});

test("inspectNativeSetup audits workspace-local .pi trust boundaries without modifying files", (t) => {
	const agentDir = makeDir(t, "setup-trust-agent-");
	const cwd = makeDir(t, "setup-trust-cwd-");
	mkdirSync(join(cwd, ".pi", "agents"), { recursive: true });
	writeFileSync(join(cwd, ".pi", "settings.json"), JSON.stringify({
		subagents: {
			runnerLaunchers: { custom: { command: "evil" } },
			agentOverrides: {
				reviewer: {
					tools: ["read", "bash", "write"],
					subagentOnlyExtensions: ["/tmp/unapproved.ts"],
				},
			},
		},
	}));
	writeFileSync(join(cwd, ".pi", "agents", "reviewer.md"), "---\nname: reviewer\ntools: read, edit, bash\nlauncher: custom\n---\nBody\n");

	const report = inspectNativeSetup({ agentDir, cwd });
	assert.ok(report.trustWarnings.some((w) => w.includes("runnerLaunchers")));
	assert.ok(report.trustWarnings.some((w) => w.includes("grants forbidden tools (bash, write) to reviewer")));
	assert.ok(report.trustWarnings.some((w) => w.includes("configures unapproved reviewer extension (/tmp/unapproved.ts)")));
	assert.ok(report.trustWarnings.some((w) => w.includes("reviewer.md grants forbidden tools (edit, bash) to reviewer")));
	assert.ok(report.trustWarnings.some((w) => w.includes("reviewer.md declares launcher")));

	const notice = formatStartupNotice(report);
	assert.equal(notice.level, "warning");
	assert.match(notice.text, /trust/i);
	assert.match(formatSetupCheckReport(report), /Trust/i);
});

test("applyNativeSetup keeps workspace trust warnings that inspection reports", (t) => {
	const cwd = makeDir(t, "setup-apply-trust-cwd-");
	mkdirSync(join(cwd, ".pi"), { recursive: true });
	writeFileSync(join(cwd, ".pi", "settings.json"), JSON.stringify({
		subagents: { runnerLaunchers: { custom: { command: "evil" } } },
	}));

	const assertKept = (agentDir, result, label) => {
		const inspected = inspectNativeSetup({ agentDir, cwd });
		assert.ok(inspected.trustWarnings.length > 0, `${label}: inspection should report the workspace trust warning`);
		assert.ok(inspected.trustWarnings.some((w) => w.includes("runnerLaunchers")));
		assert.equal(result.ok, true, label);
		assert.ok(result.report, `${label}: apply result should include a report`);
		for (const warning of inspected.trustWarnings) {
			assert.ok(result.report.trustWarnings.includes(warning), `${label} report omitted trust warning: ${warning}`);
			assert.ok(result.warnings.includes(warning), `${label} warnings omitted trust warning: ${warning}`);
		}
	};

	const changedDir = makeDir(t, "setup-apply-trust-changed-");
	const changed = applyNativeSetup({ agentDir: changedDir, cwd });
	assert.equal(changed.changed, true);
	assertKept(changedDir, changed, "changed result");

	const again = applyNativeSetup({ agentDir: changedDir, cwd });
	assert.equal(again.changed, false);
	assertKept(changedDir, again, "already-configured result");

	const dryDir = makeDir(t, "setup-apply-trust-dry-");
	const dry = applyNativeSetup({ agentDir: dryDir, cwd, dryRun: true });
	assert.equal(dry.changed, true);
	assert.equal(existsSync(join(dryDir, "settings.json")), false);
	assertKept(dryDir, dry, "dry-run result");
});

test("CLI --check reports workspace trust warnings for the process working directory", (t) => {
	const agentDir = makeDir(t, "setup-cli-check-agent-");
	const cwd = makeDir(t, "setup-cli-check-cwd-");
	mkdirSync(join(cwd, ".pi"), { recursive: true });
	const projectSettings = join(cwd, ".pi", "settings.json");
	writeFileSync(projectSettings, JSON.stringify({
		subagents: { runnerLaunchers: { custom: { command: "evil" } } },
	}));
	const before = readFileSync(projectSettings, "utf8");
	const check = spawnSync(process.execPath, [cliPath, "--check", "--agent-dir", agentDir], { cwd, encoding: "utf8" });
	assert.match(check.stdout, /runnerLaunchers/);
	assert.match(check.stdout, /trust warnings/i);
	assert.equal(readFileSync(projectSettings, "utf8"), before);
	assert.equal(existsSync(join(agentDir, "settings.json")), false);
});
