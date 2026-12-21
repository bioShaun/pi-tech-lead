#!/usr/bin/env node
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { resolveAgentDir } from "../config.ts";
import { applyNativeSetup, formatSetupCheckReport, inspectNativeSetup } from "../native-setup.ts";

const USAGE = [
	"Usage: node scripts/setup-native.mjs [options]",
	"",
	"Options:",
	"  --check                       Read-only inspection of AGENT_DIR/settings.json",
	"  --dry-run                     Preview changes without writing settings.json",
	"  --architect-model <p/m>       Set subagents.agentOverrides.architect.model",
	"  --agent-dir <path>            Override PI_CODING_AGENT_DIR / ~/.pi/agent",
	"  -h, --help                    Show this help message",
].join("\n");

function parseArgs(argv) {
	const parsed = { check: false, dryRun: false, help: false, architectModel: undefined, agentDir: undefined };
	for (let i = 0; i < argv.length; i++) {
		const arg = argv[i];
		if (arg === "-h" || arg === "--help") {
			parsed.help = true;
		} else if (arg === "--check") {
			parsed.check = true;
		} else if (arg === "--dry-run") {
			parsed.dryRun = true;
		} else if (arg === "--architect-model") {
			if (i + 1 >= argv.length || argv[i + 1].startsWith("-")) {
				throw new Error("missing value for --architect-model");
			}
			parsed.architectModel = argv[++i];
		} else if (arg.startsWith("--architect-model=")) {
			parsed.architectModel = arg.slice("--architect-model=".length);
		} else if (arg === "--agent-dir") {
			if (i + 1 >= argv.length || argv[i + 1].startsWith("-")) {
				throw new Error("missing value for --agent-dir");
			}
			parsed.agentDir = resolve(argv[++i]);
		} else if (arg.startsWith("--agent-dir=")) {
			const value = arg.slice("--agent-dir=".length);
			if (!value) throw new Error("missing value for --agent-dir");
			parsed.agentDir = resolve(value);
		} else {
			throw new Error(`unknown argument: ${arg}`);
		}
	}
	if (parsed.check && parsed.dryRun) {
		throw new Error("--check cannot be combined with --dry-run");
	}
	return parsed;
}

export function runSetupCli(argv = process.argv.slice(2)) {
	const args = parseArgs(argv);
	if (args.help) {
		console.log(USAGE);
		return 0;
	}
	const agentDir = args.agentDir ?? resolveAgentDir();
	if (args.check) {
		const report = inspectNativeSetup({ agentDir, cwd: process.cwd() });
		console.log(formatSetupCheckReport(report));
		return report.needsReviewerSetup ? 1 : 0;
	}

	const result = applyNativeSetup({
		agentDir,
		architectModel: args.architectModel,
		dryRun: args.dryRun,
		cwd: process.cwd(),
	});
	if (!result.ok) {
		console.error(`Error: ${result.error ?? "setup failed"}`);
		return 1;
	}
	if (!result.changed) {
		console.log(`Native subagent setup is already configured (${result.report?.settingsPath ?? agentDir}).`);
		for (const warning of result.warnings) console.log(`Note: ${warning}`);
		return 0;
	}

	const prefix = args.dryRun ? "Planned changes (dry-run)" : "Updated settings";
	console.log(`${prefix} (${result.report?.settingsPath ?? agentDir}):`);
	for (const change of result.changes) console.log(`- ${change}`);
	if (result.backupPath) console.log(`Backup: ${result.backupPath}`);
	for (const warning of result.warnings) console.log(`Note: ${warning}`);
	if (!args.dryRun) console.log("Restart Pi or run /reload to apply the updated settings.");
	return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
	try {
		process.exitCode = runSetupCli();
	} catch (error) {
		console.error(`${error instanceof Error ? error.message : String(error)}\n\n${USAGE}`);
		process.exitCode = 1;
	}
}
