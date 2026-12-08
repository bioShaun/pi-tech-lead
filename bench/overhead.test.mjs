import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { test } from "node:test";

function staticOutput(mode) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    key !== "PI_PLANNER_ONLY" && !key.startsWith("PI_PLANNER_ONLY_") && key !== "PI_SUBAGENT_CHILD"));
  env.PI_PLANNER_ONLY_MODE = mode;
  const child = spawnSync(process.execPath, ["--experimental-strip-types", "bench/overhead.mjs", "static"], { env, encoding: "utf8" });
  assert.equal(child.status, 0, child.stderr);
  return child.stdout;
}

test("static measures Lite prompts regardless of operator mode", () => {
  const baseline = staticOutput("lite");
  assert.match(baseline, /non-strict: appended prompt [1-9]\d* chars/);
  assert.match(baseline, /strict: appended prompt [1-9]\d* chars/);
  for (const mode of ["native", "off"]) {
    assert.equal(staticOutput(mode), baseline, `operator mode ${mode} must measure Lite`);
  }
});

test("static exits nonzero for a bad ref and preserves the JSON error report", () => {
  const dir = mkdtempSync(join(tmpdir(), "overhead-bad-ref-"));
  try {
    const ref = join(dir, "missing-ref");
    const out = join(dir, "static.json");
    const child = spawnSync(process.execPath, ["--experimental-strip-types", resolve(import.meta.dirname, "overhead.mjs"), "static", "--ref", ref, "--json", out], { encoding: "utf8" });
    const results = JSON.parse(readFileSync(out, "utf8"));
    assert.equal(results.length, 2);
    assert.equal(results[0].ref, ref);
    assert.match(results[0].error, /cannot resolve ref/);
    assert.equal(results[1].ref, "WORKTREE");
    assert.deepEqual(results[1].modes.map(mode => mode.strict), [false, true]);
    assert.match(child.stdout, /ERROR.*cannot resolve ref/);
    assert.equal(child.status, 1, child.stdout + child.stderr);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("two-ref static measurements isolate delayed imports from Native and Off modes", () => {
  const dir = mkdtempSync(join(tmpdir(), "overhead-test-"));
  try {
    mkdirSync(join(dir, "bench"));
    mkdirSync(join(dir, "node_modules"));
    const script = readFileSync(resolve("bench/overhead.mjs"), "utf8")
      .replace('const SCRATCH = "/project/tmp/ppo-bench";', `const SCRATCH = ${JSON.stringify(join(dir, "cache"))};`);
    writeFileSync(join(dir, "bench/overhead.mjs"), script);
    const git = (...args) => {
      const result = spawnSync("git", args, { cwd: dir, encoding: "utf8" });
      assert.equal(result.status, 0, result.stderr);
      return result.stdout.trim();
    };
    git("init", "-q");
    git("config", "user.name", "Overhead Test");
    git("config", "user.email", "overhead@example.invalid");
    const refs = [];
    for (const delay of [20, 100]) {
      writeFileSync(join(dir, "index.ts"), `
        await new Promise(resolve => setTimeout(resolve, ${delay}));
        if (process.env.PI_PLANNER_ONLY !== "1" || process.env.PI_PLANNER_ONLY_MODE !== "lite" || process.env.PI_SUBAGENT_CHILD !== undefined) throw new Error("import did not see Lite environment");
        export default function(pi) {
          pi.on("before_agent_start", async event => ({ systemPrompt: event.systemPrompt + " fixture" }));
        }
      `);
      git("add", "index.ts");
      git("commit", "-qm", `fixture ${delay}`);
      refs.push(git("rev-parse", "HEAD"));
    }
    for (const mode of ["native", "off"]) {
      const output = join(dir, `${mode}.json`);
      const child = spawnSync(process.execPath, ["--experimental-strip-types", join(dir, "bench/overhead.mjs"), "static", "--ref", refs[0], "--ref", refs[1], "--json", output], {
        cwd: dir, encoding: "utf8", env: { ...process.env, PI_PLANNER_ONLY: "0", PI_PLANNER_ONLY_MODE: mode, PI_SUBAGENT_CHILD: "1" },
      });
      assert.equal(child.status, 0, child.stderr);
      const results = JSON.parse(readFileSync(output, "utf8"));
      assert.deepEqual(results.map(result => result.error ?? null), [null, null], `${mode}: ${child.stdout}`);
      assert.deepEqual(results.map(result => result.ref), refs);
      for (const result of results) assert.deepEqual(result.modes.map(mode => mode.strict), [false, true]);
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

for (const [args, option] of [
  [["static", "--json"], "--json"],
  [["static", "--ref"], "--ref"],
  [["static", "--json", "--ref"], "--json"],
  [["static", "--ref", "--json", "report.json"], "--ref"],
  [["static", "--json", ""], "--json"],
  [["static", "--ref", ""], "--ref"],
  [["corpus", "--json"], "--json"],
  [["corpus", "--json", "report.json", "--json"], "--json"],
]) {
  test(`CLI rejects a missing option value: ${JSON.stringify(args)}`, () => {
    const dir = mkdtempSync(join(tmpdir(), "overhead-usage-"));
    try {
      const child = spawnSync(process.execPath, ["--experimental-strip-types", resolve(import.meta.dirname, "overhead.mjs"), ...args], { cwd: dir, encoding: "utf8" });
      assert.equal(child.status, 2, child.stdout + child.stderr);
      assert.match(child.stderr, /usage/i);
      assert.ok(child.stderr.includes(`${option} requires a value`), child.stderr);
      assert.equal(child.stdout, "", "usage errors must not run measurements");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
}

for (const mixed of [false, true]) {
  test(`corpus rejects a missing path${mixed ? " even alongside a valid session" : ""}`, () => {
    const dir = mkdtempSync(join(tmpdir(), "overhead-missing-corpus-"));
    try {
      const missing = join(dir, "missing");
      const valid = join(dir, "valid.jsonl");
      writeFileSync(valid, JSON.stringify({ type: "message_end", message: { role: "assistant" } }) + "\n");
      const inputs = mixed ? [valid, missing] : [missing];
      const child = spawnSync(process.execPath, ["--experimental-strip-types", resolve(import.meta.dirname, "overhead.mjs"), "corpus", ...inputs], { encoding: "utf8" });
      assert.equal(child.status, 1, child.stdout + child.stderr);
      assert.match(child.stderr, /corpus: ERROR.*ENOENT/);
      assert.ok(child.stderr.includes(missing), child.stderr);
      assert.equal(child.stdout, "", "invalid inputs must not produce a success summary");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
}

for (const scenario of ["no inputs", "empty directory", "no JSONL", "no analyzable sessions"]) {
  test(`corpus rejects ${scenario}`, () => {
    const dir = mkdtempSync(join(tmpdir(), "overhead-empty-corpus-"));
    try {
      if (scenario === "no JSONL") writeFileSync(join(dir, "notes.txt"), "not a session\n");
      if (scenario === "no analyzable sessions") writeFileSync(join(dir, "run.jsonl"), 'not json\n{}\n{"type":"session"}\n');
      const inputs = scenario === "no inputs" ? [] : [dir];
      const child = spawnSync(process.execPath, ["--experimental-strip-types", resolve(import.meta.dirname, "overhead.mjs"), "corpus", ...inputs], { encoding: "utf8" });
      assert.equal(child.status, 1, child.stdout + child.stderr);
      assert.match(child.stderr, scenario === "no analyzable sessions" ? /corpus: ERROR.*no analyzable sessions/i : /corpus: ERROR.*no JSONL files/i);
      assert.equal(child.stdout, "", "empty corpus must not produce a success summary");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
}

for (const operation of ["statSync", "readdirSync", "readFileSync"]) {
  test(`corpus reports unreadable paths when ${operation} fails alongside valid input`, () => {
    const dir = mkdtempSync(join(tmpdir(), "overhead-unreadable-corpus-"));
    try {
      const valid = join(dir, "valid.jsonl");
      const blocked = join(dir, operation === "readFileSync" ? "blocked.jsonl" : "blocked");
      const session = JSON.stringify({ type: "message_end", message: { role: "assistant" } }) + "\n";
      writeFileSync(valid, session);
      if (operation === "readFileSync") writeFileSync(blocked, session);
      else mkdirSync(blocked);
      // Inject filesystem denial so this also exercises failures under privileged users.
      const preload = `
        import fs from "node:fs";
        import { syncBuiltinESMExports } from "node:module";
        const original = fs[${JSON.stringify(operation)}];
        fs[${JSON.stringify(operation)}] = function(path, ...args) {
          if (path === ${JSON.stringify(blocked)}) throw Object.assign(new Error("EACCES: permission denied: " + path), { code: "EACCES" });
          return original.call(this, path, ...args);
        };
        syncBuiltinESMExports();
      `;
      const child = spawnSync(process.execPath, ["--experimental-strip-types", "--import", `data:text/javascript,${encodeURIComponent(preload)}`, resolve(import.meta.dirname, "overhead.mjs"), "corpus", valid, blocked], { encoding: "utf8" });
      assert.equal(child.status, 1, child.stdout + child.stderr);
      assert.match(child.stderr, /corpus: ERROR.*EACCES/);
      assert.ok(child.stderr.includes(blocked), child.stderr);
      assert.equal(child.stdout, "", "unreadable inputs must not produce a success summary");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
}

test("corpus counts CJK characters in tool results identically to approxTokens", () => {
  const dir = mkdtempSync(join(tmpdir(), "overhead-corpus-"));
  try {
    const jsonl = join(dir, "run.jsonl");
    const out = join(dir, "corpus.json");
    const cjkText = "中文测试字符十个汉字abcdefgh"; // 10 CJK + 8 ASCII = 18 chars, approxTokens = ceil(10 + 8/4) = 12
    writeFileSync(jsonl, [
      JSON.stringify({ type: "message_end", message: { role: "assistant" } }),
      JSON.stringify({ type: "message_end", message: { role: "toolResult", toolName: "delegate", content: [{ type: "text", text: cjkText }] } }),
    ].join("\n") + "\n");
    const child = spawnSync(process.execPath, ["--experimental-strip-types", "bench/overhead.mjs", "corpus", jsonl, "--json", out], {
      encoding: "utf8",
    });
    assert.equal(child.status, 0, child.stderr);
    const data = JSON.parse(readFileSync(out, "utf8"));
    assert.equal(data.aggregate.length, 1);
    assert.equal(data.aggregate[0].chars, 18);
    assert.equal(data.aggregate[0].cjk, 10);
    assert.equal(data.aggregate[0].approxTokens, 12);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("static --include-native measures Native prompt and architect definition without altering default output", () => {
  const dir = mkdtempSync(join(tmpdir(), "overhead-native-"));
  try {
    const out = join(dir, "static-native.json");
    const child = spawnSync(process.execPath, ["--experimental-strip-types", "bench/overhead.mjs", "static", "--include-native", "--json", out], {
      encoding: "utf8",
    });
    assert.equal(child.status, 0, child.stderr);
    assert.match(child.stdout, /native: appended prompt [1-9]\d* chars/);
    assert.match(child.stdout, /architect\.md body [1-9]\d* chars/);
    const data = JSON.parse(readFileSync(out, "utf8"));
    assert.equal(data.length, 1);
    assert.ok(data[0].native, "native section must exist when --include-native is passed");
    assert.ok(data[0].native.prompt.chars > 0 && data[0].native.prompt.chars < 1200);
    assert.ok(data[0].native.architectChars > 0);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
