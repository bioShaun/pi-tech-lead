#!/usr/bin/env python3
"""Offline tests for Stage 3 harness upgrades (run-body, evaluate, prepare-clone, summarize)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parent
REPO_ROOT = BENCH.parent
sys.path.insert(0, str(BENCH))


class Stage3HarnessTest(unittest.TestCase):
    def test_native_plugin_arm_dry_run_materializes_and_loads_plugin_and_architect(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp) / 'repo'
            scratch = Path(tmp) / 'scratch'
            scratch.mkdir()
            for d in ('bench/arms', 'bench/tasks', 'bin', 'home/.config/pi', 'home/.pi/agent', 'out'):
                (root / d).mkdir(parents=True)
            (root / 'home/.config/pi/secrets.zsh').write_text('')
            (root / 'home/.pi/agent/settings.json').write_text(json.dumps({
                'subagents': {'defaultModel': 'missing/default', 'agentOverrides': {'architect': {'model': 'missing/arch'}}}
            }))
            for fname in ('run-body.sh', 'model_config.py', 'models.test.json', 'prices.json', 'worktree-dirty.py', 'native_tool_probe.js'):
                (root / 'bench' / fname).write_bytes((BENCH / fname).read_bytes())
            (root / 'index.ts').write_text('// stub plugin\n')
            (root / 'reviewer-git.ts').write_text('// stub reviewer-git\n')
            (root / 'bench/arms/stage3-probe-fast.json').write_bytes((BENCH / 'arms/stage3-probe-fast.json').read_bytes())
            (root / 'bench/tasks/T.json').write_text(json.dumps({
                'id': 'T', 'repo': 'x', 'target': 'a', 'parent': 'b',
                'python': 'python3', 'prompt': 'T.md', 'baseline': 'x', 'tests': [],
            }))
            (root / 'bench/tasks/T.md').write_text('task')
            (root / 'bin/git').write_text('#!/bin/sh\ncase "$3" in rev-parse) echo testsha;; show) echo \'{"files":[]}\';; esac\n')
            (root / 'bin/pi').write_text('''#!/bin/bash
if [[ " $* " == *" --mode rpc "* ]]; then
  if [[ "$BENCH_EXPECT_NATIVE_PLUGIN" != "1" ]]; then
    echo "missing BENCH_EXPECT_NATIVE_PLUGIN" >&2
    exit 7
  fi
  if [[ " $* " != *"/index.ts "* ]]; then
    echo "plugin index.ts missing in RPC probe" >&2
    exit 8
  fi
  echo "PROBE_AGENT_DIR=$PI_CODING_AGENT_DIR" >&2
  echo "BENCH_NATIVE_TOOLS_AVAILABLE" >&2
  exit 0
fi
case "$1" in
  --list-models) printf "tcuni gpt-6-luna\\ntcuni gpt-6.1-terra\\n";;
  --version) echo pi-test;;
esac
''')
            for p in ('bin/git', 'bin/pi'):
                (root / p).chmod(0o755)

            env = {
                **os.environ,
                'HOME': str(root / 'home'),
                'PATH': str(root / 'bin') + ':' + os.environ['PATH'],
                'TMPDIR': str(scratch),
                'BENCH_OUT': str(root / 'out'),
                'BENCH_DRY_RUN': '1',
                'BENCH_SKIP_HEALTH': '1',
                'BENCH_TEMP_RESOURCE': '{}',
            }
            env.pop('PI_CODING_AGENT_DIR', None)
            done = subprocess.run(['bash', str(root / 'bench/run-body.sh'), 'T', 'stage3-probe-fast', '1'], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(done.stdout.count(' -e '), 2, done.stdout)
            self.assertIn('--thinking medium', done.stdout)
            meta = json.loads((root / 'out/runs/T-stage3-probe-fast-1.meta.json').read_text(encoding='utf-8'))
            self.assertTrue(meta['arm'].get('loadPlugin'))
            self.assertEqual(meta['arm'].get('modelProfile'), 'stage3-probe-fast')
            self.assertEqual(meta['childOverrides']['architect']['model'], 'tcuni/gpt-6.1-terra')

    def test_fault_injection_native_tool_probe_requires_handoff_and_no_delegate(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            tmp_path = Path(tmp)
            runner = tmp_path / 'check_probe.mjs'
            probe_url = (BENCH / 'native_tool_probe.js').as_uri()
            runner.write_text(f'''
import probe from {json.dumps(probe_url)};
const cases = [
  {{ name: "native-plugin-ok", tools: ["read", "subagent", "handoff"], expectPlugin: "1", wantOk: true }},
  {{ name: "missing-handoff-rejected", tools: ["read", "subagent"], expectPlugin: "1", wantOk: false }},
  {{ name: "stale-delegate-rejected", tools: ["read", "subagent", "handoff", "delegate"], expectPlugin: "1", wantOk: false }},
  {{ name: "bare-native-ok", tools: ["read", "subagent"], expectPlugin: "0", wantOk: true }},
];
for (const c of cases) {{
  let handler;
  let seen = false;
  const origErr = console.error;
  console.error = (msg) => {{ if (String(msg).includes("BENCH_NATIVE_TOOLS_AVAILABLE")) seen = true; }};
  process.env.BENCH_EXPECT_NATIVE_PLUGIN = c.expectPlugin;
  probe({{ on: (ev, fn) => {{ if (ev === "session_start") handler = fn; }}, getActiveTools: () => c.tools }});
  await handler();
  console.error = origErr;
  if (seen !== c.wantOk) {{
    console.error(`CASE FAILED: ${{c.name}} seen=${{seen}} want=${{c.wantOk}}`);
    process.exit(1);
  }}
}}
console.log("PROBE_CASES_OK");
''', encoding='utf-8')
            proc = subprocess.run(['node', str(runner)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('PROBE_CASES_OK', proc.stdout)

    def test_evaluate_supports_unittest_runner_and_masked_suite(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp)
            for d in ('bench/tasks', 'repo/src/pkg', 'repo/tests', 'out'):
                (root / d).mkdir(parents=True)
            (root / 'bench/evaluate.sh').write_bytes((BENCH / 'evaluate.sh').read_bytes())
            (root / 'bench/evaluate.sh').chmod(0o755)
            repo = root / 'repo'
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 't@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'src/pkg/__init__.py').write_text('def val(): return 1\n')
            (repo / 'tests/test_core.py').write_text(
                'import unittest\nfrom pkg import val\nclass CoreTests(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(val(), 1)\n'
            )
            (repo / 'tests/test_target.py').write_text(
                'import unittest\nfrom pkg import val\nclass TargetTests(unittest.TestCase):\n    def test_two(self):\n        self.assertEqual(val(), 2)\n'
            )
            subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'base'], check=True)
            base = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()

            (root / 'bench/tasks/U1.json').write_text(json.dumps({
                'id': 'U1', 'runner': 'unittest', 'python': 'python3',
                'baseline': 'U1.failures.txt', 'tests': ['tests/test_target.py'],
            }))
            (root / 'bench/tasks/U1.failures.txt').write_text('')

            # Before fix: target fails cleanly and reports target_failed
            fail_run = subprocess.run(
                ['bash', str(root / 'bench/evaluate.sh'), 'U1', str(repo), base, str(root / 'out/fail')],
                capture_output=True, text=True,
            )
            self.assertEqual(fail_run.returncode, 0, fail_run.stderr)
            ev_fail = json.loads((root / 'out/fail.eval.json').read_text(encoding='utf-8'))
            self.assertFalse(ev_fail['pass'])
            self.assertTrue(ev_fail['target_failed'], ev_fail)

            # After fix: passes
            (repo / 'src/pkg/__init__.py').write_text('def val(): return 2\n')
            (repo / 'tests/test_core.py').write_text(
                'import unittest\nfrom pkg import val\nclass CoreTests(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(val(), 2)\n'
            )
            pass_run = subprocess.run(
                ['bash', str(root / 'bench/evaluate.sh'), 'U1', str(repo), base, str(root / 'out/pass')],
                capture_output=True, text=True,
            )
            self.assertEqual(pass_run.returncode, 0, pass_run.stderr)
            ev_pass = json.loads((root / 'out/pass.eval.json').read_text(encoding='utf-8'))
            self.assertTrue(ev_pass['pass'], ev_pass)

    def test_summarize_includes_by_agent_for_native_runs(self):
        from native_results import collect_bundle
        from summarize import parse_run
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            runs = Path(tmp)
            source_dir = runs / 'source'
            source_dir.mkdir()
            rid = 'P1-stage3-probe-fast-1'
            (runs / f'{rid}.meta.json').write_text(json.dumps({
                'task': {'id': 'P1'},
                'arm': {'name': 'stage3-probe-fast', 'mode': 'native', 'rootModel': 'tcuni/gpt-6-luna'},
                'rep': 1,
            }))
            (runs / f'{rid}.exit').write_text('0\n')
            (runs / f'{rid}.wall').write_text('12\n')
            (runs / f'{rid}.eval.json').write_text(json.dumps({'pass': True, 'valid': True}))

            child_specs = [
                ('r1', 'architect', 'tcuni/gpt-6.1-terra', {'input': 1000, 'output': 200, 'cacheRead': 0, 'cacheWrite': 0}),
                ('r2', 'worker', 'tcuni/gpt-6-luna', {'input': 500, 'output': 50, 'cacheRead': 0, 'cacheWrite': 0}),
            ]
            events = [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': {'input': 100, 'output': 20, 'cacheRead': 0, 'cacheWrite': 0}, 'content': [
                    {'type': 'toolCall', 'id': 'a1', 'name': 'subagent', 'arguments': {'agent': 'architect', 'task': 'plan'}},
                    {'type': 'toolCall', 'id': 'w1', 'name': 'subagent', 'arguments': {'agent': 'worker', 'task': 'code'}},
                ]}},
            ]
            for call_id, (run_id, agent, model, u) in zip(('a1', 'w1'), child_specs):
                provider, model_id = model.split('/', 1)
                meta_path = source_dir / f'{run_id}_{agent}_0_meta.json'
                tr_path = source_dir / f'{run_id}_{agent}_0_transcript.jsonl'
                meta_path.write_text(json.dumps({
                    'runId': run_id, 'index': 0, 'agent': agent, 'model': model, 'exitCode': 0, 'usage': u,
                }))
                tr_path.write_text(json.dumps({
                    'recordType': 'message', 'runId': run_id, 'childIndex': 0, 'agent': agent,
                    'message': {'role': 'assistant', 'provider': provider, 'model': model_id, 'stopReason': 'stop', 'usage': u},
                }) + '\n')
                events.append({'type': 'tool_execution_start', 'toolCallId': call_id, 'toolName': 'subagent', 'args': {'agent': agent, 'task': 'x'}})
                events.append({'type': 'tool_execution_end', 'toolCallId': call_id, 'toolName': 'subagent', 'result': {'content': [], 'details': {
                    'mode': 'single', 'runId': run_id,
                    'results': [{'index': 0, 'agent': agent, 'exitCode': 0, 'model': model, 'usage': u,
                                 'artifactPaths': {'metadataPath': str(meta_path), 'transcriptPath': str(tr_path)}}],
                }}})
            main_jsonl = runs / f'{rid}.jsonl'
            main_jsonl.write_text('\n'.join(map(json.dumps, events)) + '\n')
            bundle = runs / f'{rid}.native-evidence'
            self.assertTrue(collect_bundle(main_jsonl, source_dir, bundle))
            rec, unknown = parse_run(runs, rid, 'actual', bundle=bundle)
            self.assertEqual(unknown, [])
            self.assertIn('by_agent', rec)
            self.assertEqual(rec['by_agent']['architect']['runs'], 1)
            self.assertEqual(rec['by_agent']['worker']['runs'], 1)
            self.assertAlmostEqual(rec['by_agent']['architect']['cost'], (1000 * 1 + 200 * 5) / 1e6, places=6)

    def test_campaign_expands_suite_and_rejects_missing_suite(self):
        ok = subprocess.run(
            ['bash', str(BENCH / 'campaign.sh'), 'suite-test-dry', '1', '@l1-core', 'stage3-probe-fast', '--dry-run'],
            capture_output=True, text=True,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn('P1', ok.stdout)
        self.assertIn('P6', ok.stdout)
        # Clean up campaign dry-run folder created under /project/tmp/ppo-bench/results
        import shutil
        dry_dir = Path('/project/tmp/ppo-bench/results/suite-test-dry')
        if dry_dir.exists():
            shutil.rmtree(dry_dir)

        bad = subprocess.run(
            ['bash', str(BENCH / 'campaign.sh'), 'suite-test-bad', '1', '@missing-suite', 'stage3-probe-fast', '--dry-run'],
            capture_output=True, text=True,
        )
        self.assertEqual(bad.returncode, 2)
        self.assertIn('unknown or non-task suite', bad.stderr)

        local_dry = subprocess.run(
            ['bash', str(BENCH / 'campaign.sh'), 'suite-local-dry', '1', '@l1-core', 'stage3-probe-fast', '--local', '--dry-run'],
            capture_output=True, text=True,
        )
        self.assertEqual(local_dry.returncode, 0, local_dry.stderr)
        self.assertIn('local lane ', local_dry.stdout)
        self.assertNotIn('slot cpu', local_dry.stdout)
        local_dir = Path('/project/tmp/ppo-bench/results/suite-local-dry')
        if local_dir.exists():
            shutil.rmtree(local_dir)


if __name__ == '__main__':
    unittest.main()
