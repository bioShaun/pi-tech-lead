// Local, read-only. Never print paths, prompt text, briefs or session identifiers.
import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { readdir, stat } from "node:fs/promises";
import { join } from "node:path";
import { createInterface } from "node:readline";

const [dir, from, until] = process.argv.slice(2);
const start = Date.parse(from), end = Date.parse(until);
if (!dir || !(start < end)) throw new Error("Usage: node scripts/weekly-handoff.mjs <session-dir> <from-ISO> <until-ISO-exclusive>");
const hash = text => createHash("sha256").update(text).digest("hex");
const totals = { warnings: 0, deferred: 0, idleAfterDeferred: 0, scheduled: 0, refused: 0, activityRefused: 0,
	transfers: 0, matchedBriefs: 0, matchedUserPrompts: 0, scheduledWithSource: 0, malformedLines: 0 };
const scheduled = new Map(), transfers = [];
for (const name of await readdir(dir, { recursive: true })) {
	const path = join(dir, name);
	if (!name.endsWith(".jsonl") || (await stat(path)).mtimeMs < start) continue;
	const calls = new Map(), prompts = new Set();
	let deferred = false, knownSource = false;
	for await (const line of createInterface({ input: createReadStream(path), crlfDelay: Infinity })) {
		let entry;
		try { entry = JSON.parse(line); } catch { totals.malformedLines++; continue; }
		const time = Date.parse(entry.timestamp);
		if (!(time < end)) continue;
		const m = entry.message;
		if (entry.customType === "planner-only-runtime") knownSource = /^[a-f0-9]{64}$/.test(entry.data?.source);
		if (m?.role === "assistant" && Array.isArray(m.content)) {
			for (const b of m.content) if (b.type === "toolCall" && b.name === "handoff" && typeof b.arguments?.brief === "string") calls.set(b.id, hash(b.arguments.brief));
		}
		if (time < start) continue;
		const text = typeof m?.content === "string" ? m.content : Array.isArray(m?.content) ? m.content.map(b => b.text ?? "").join("") : "";
		if (entry.customType === "planner-only-context") {
			totals.warnings++;
			if (String(entry.content).includes("do NOT call the handoff tool yet")) { deferred = true; totals.deferred++; }
			else if (deferred && String(entry.content).includes("prepare a complete handoff brief")) { deferred = false; totals.idleAfterDeferred++; }
		}
		if (m?.role === "toolResult" && m.toolName === "handoff") {
			if (text.startsWith("Handoff scheduled")) {
				totals.scheduled++;
				if (knownSource) totals.scheduledWithSource++;
				const key = calls.get(m.toolCallId);
				if (key) scheduled.set(key, (scheduled.get(key) ?? 0) + 1);
			} else if (text.startsWith("Handoff refused")) {
				totals.refused++;
				if (/Native activity is busy|Native subagent status could not be confirmed/.test(text)) totals.activityRefused++;
			}
		}
		if (entry.customType === "planner-only-handoff-transfer" && typeof entry.data?.pending?.brief === "string" && typeof entry.data.prompt === "string") {
			totals.transfers++;
			transfers.push({ key: hash(entry.data.pending.brief), prompt: hash(entry.data.prompt), prompts });
		}
		if (m?.role === "user" && text.startsWith("[planner-only handoff]")) prompts.add(hash(text));
	}
}
for (const { key, prompt, prompts } of transfers) {
	if (!scheduled.get(key)) continue;
	scheduled.set(key, scheduled.get(key) - 1);
	totals.matchedBriefs++;
	if (prompts.has(prompt)) totals.matchedUserPrompts++;
}
console.log(JSON.stringify({ from, until, ...totals }, null, 2));
