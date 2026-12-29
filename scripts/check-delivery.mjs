import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { sourceDigest } from "../runtime-source.ts";

const git = (...args) => execFileSync("git", args, { encoding: "utf8" }).trim();
const [receipt, loaded] = process.argv.slice(2);
if (!receipt || !loaded) throw new Error("Usage: node scripts/check-delivery.mjs <review.json> <loaded-source-sha256>");
const review = JSON.parse(readFileSync(receipt, "utf8"));
if (review.verdict !== "pass" || typeof review.reviewer !== "string" || !review.reviewer.trim() ||
	typeof review.evidence !== "string" || !review.evidence.trim()) throw new Error("Missing passing reviewer evidence");
const head = git("rev-parse", "HEAD");
if (head !== review.commit) throw new Error("Final commit differs from reviewed commit");
if (git("status", "--porcelain", "--untracked-files=all")) throw new Error("Working tree is dirty");
const source = sourceDigest(git("rev-parse", "--show-toplevel"));
if (loaded !== source) throw new Error("Loaded source differs from reviewed source");
console.log(JSON.stringify({ commit: head, source, reviewer: review.reviewer, evidence: review.evidence }));
