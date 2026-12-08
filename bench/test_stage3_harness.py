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
            env.pop('BENCH_ATTEMPT', None)
            env.pop('BENCH_MAX_ATTEMPTS', None)
            done = subprocess.run(['bash', str(root / 'bench/run-body.sh'), 'T', 'stage3-probe-fast', '1'], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(done.stdout.count(' -e '), 2, done.stdout)
            self.assertIn('--thinking medium', done.stdout)
            meta = json.loads((root / 'out/runs/T-stage3-probe-fast-1.meta.json').read_text(encoding='utf-8'))
            self.assertTrue(meta['arm'].get('loadPlugin'))
            self.assertEqual(meta['arm'].get('modelProfile'), 'stage3-probe-fast')
            self.assertEqual(meta['childOverrides']['architect']['model'], 'tcuni/gpt-6.1-terra')
            self.assertEqual(meta['attempt'], 1)
            self.assertEqual(meta['maxAttempts'], 1)

            retry_env = {**env, 'BENCH_ATTEMPT': '2', 'BENCH_MAX_ATTEMPTS': '2'}
            done = subprocess.run(['bash', str(root / 'bench/run-body.sh'), 'T', 'stage3-probe-fast', '1'], env=retry_env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            meta = json.loads((root / 'out/runs/T-stage3-probe-fast-1.meta.json').read_text(encoding='utf-8'))
            self.assertEqual(meta['attempt'], 2)
            self.assertEqual(meta['maxAttempts'], 2)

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

    def test_summarize_stage3_role_weights_and_fault_injection(self):
        from native_results import collect_bundle
        from summarize import parse_run
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            runs = Path(tmp) / 'runs'
            source_dir = Path(tmp) / 'source'
            runs.mkdir()
            source_dir.mkdir()

            def write_native_run(rid, child_specs, root_model='tcuni/gpt-6-luna'):
                (runs / f'{rid}.meta.json').write_text(json.dumps({
                    'task': {'id': rid.split('-', 1)[0]},
                    'arm': {'name': 'stage3-probe-fast', 'mode': 'native', 'rootModel': root_model},
                    'rep': 1,
                }))
                (runs / f'{rid}.exit').write_text('0\n')
                (runs / f'{rid}.wall').write_text('10\n')
                (runs / f'{rid}.eval.json').write_text(json.dumps({'pass': True, 'valid': True}))

                root_usage = {'input': 2000, 'output': 400, 'cacheRead': 10000, 'cacheWrite': 500}
                events = [
                    {'type': 'message_end', 'message': {'role': 'assistant', 'usage': root_usage, 'content': [
                        {'type': 'toolCall', 'id': cid, 'name': 'subagent', 'arguments': {'agent': agent, 'task': 'do'}}
                        for cid, agent, _, _ in child_specs
                    ]}},
                ]
                for cid, agent, model, u in child_specs:
                    provider, model_id = model.split('/', 1)
                    run_id = f'{rid}-{cid}'
                    meta_path = source_dir / f'{run_id}_{agent}_0_meta.json'
                    tr_path = source_dir / f'{run_id}_{agent}_0_transcript.jsonl'
                    meta_path.write_text(json.dumps({
                        'runId': run_id, 'index': 0, 'agent': agent, 'model': model, 'exitCode': 0, 'usage': u,
                    }))
                    tr_path.write_text(json.dumps({
                        'recordType': 'message', 'runId': run_id, 'childIndex': 0, 'agent': agent,
                        'message': {'role': 'assistant', 'provider': provider, 'model': model_id, 'stopReason': 'stop', 'usage': u},
                    }) + '\n')
                    events.append({'type': 'tool_execution_start', 'toolCallId': cid, 'toolName': 'subagent', 'args': {'agent': agent, 'task': 'do'}})
                    events.append({'type': 'tool_execution_end', 'toolCallId': cid, 'toolName': 'subagent', 'result': {'content': [], 'details': {
                        'mode': 'single', 'runId': run_id,
                        'results': [{'index': 0, 'agent': agent, 'exitCode': 0, 'model': model, 'usage': u,
                                     'artifactPaths': {'metadataPath': str(meta_path), 'transcriptPath': str(tr_path)}}],
                    }}})
                main_jsonl = runs / f'{rid}.jsonl'
                main_jsonl.write_text('\n'.join(map(json.dumps, events)) + '\n')
                bundle = runs / f'{rid}.native-evidence'
                self.assertTrue(collect_bundle(main_jsonl, source_dir, bundle))
                return bundle

            child_u = {'input': 1000, 'output': 200, 'cacheRead': 4000, 'cacheWrite': 100}
            specs = [
                ('c1', 'architect', 'tcuni/gpt-6.1-terra', child_u),
                ('c2', 'worker', 'tcuni/gpt-6-luna', child_u),
                ('c3', 'reviewer', 'tcuni/gpt-6.1-terra', child_u),
                ('c4', 'scout', 'tcuni/gpt-6-luna', child_u),
            ]
            bundle = write_native_run('P2-stage3-probe-fast-1', specs)
            sonnet_rate = lambda u: (u['input'] * 2 + u['output'] * 10 + u['cacheRead'] * 0.2 + u['cacheWrite'] * 2.5) / 1e6
            opus_rate = lambda u: (u['input'] * 5 + u['output'] * 25 + u['cacheRead'] * 0.5 + u['cacheWrite'] * 6.25) / 1e6
            root_u = {'input': 2000, 'output': 400, 'cacheRead': 10000, 'cacheWrite': 500}

            rec_actual, unk_actual = parse_run(runs, 'P2-stage3-probe-fast-1', 'actual', bundle=bundle)
            self.assertEqual(unk_actual, [])
            rec_stage3, unk_stage3 = parse_run(runs, 'P2-stage3-probe-fast-1', 'stage3', bundle=bundle)
            self.assertEqual(unk_stage3, [])
            self.assertAlmostEqual(rec_stage3['root_cost'], sonnet_rate(root_u))
            self.assertAlmostEqual(rec_stage3['by_agent']['worker']['cost'], sonnet_rate(child_u))
            self.assertAlmostEqual(rec_stage3['by_agent']['scout']['cost'], sonnet_rate(child_u))
            self.assertAlmostEqual(rec_stage3['by_agent']['architect']['cost'], opus_rate(child_u))
            self.assertAlmostEqual(rec_stage3['by_agent']['reviewer']['cost'], opus_rate(child_u))
            self.assertAlmostEqual(rec_stage3['actual_total_cost'], rec_actual['total_cost'])

            rec_opus_root, unk_opus_root = parse_run(runs, 'P2-stage3-probe-fast-1', 'opus-root', bundle=bundle)
            self.assertEqual(unk_opus_root, [])
            self.assertAlmostEqual(rec_opus_root['root_cost'], opus_rate(root_u))
            self.assertAlmostEqual(rec_opus_root['by_agent']['worker']['cost'], sonnet_rate(child_u))
            self.assertAlmostEqual(rec_opus_root['by_agent']['scout']['cost'], sonnet_rate(child_u))
            self.assertAlmostEqual(rec_opus_root['by_agent']['architect']['cost'], opus_rate(child_u))
            self.assertAlmostEqual(rec_opus_root['by_agent']['reviewer']['cost'], opus_rate(child_u))

            # Direct run pricing: stage3 uses Opus for direct solo, sonnet weight uses Sonnet
            direct_rid = 'S1-direct-terra-1'
            (runs / f'{direct_rid}.meta.json').write_text(json.dumps({
                'task': {'id': 'S1'},
                'arm': {'name': 'direct-terra', 'mode': 'direct', 'rootModel': 'tcuni/gpt-6.1-terra'},
                'rep': 1,
            }))
            (runs / f'{direct_rid}.exit').write_text('0\n')
            (runs / f'{direct_rid}.wall').write_text('5\n')
            (runs / f'{direct_rid}.eval.json').write_text(json.dumps({'pass': True, 'valid': True}))
            (runs / f'{direct_rid}.jsonl').write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': root_u}}) + '\n')
            rec_direct_stage3, _ = parse_run(runs, direct_rid, 'stage3')
            rec_direct_sonnet, _ = parse_run(runs, direct_rid, 'sonnet')
            self.assertAlmostEqual(rec_direct_stage3['root_cost'], opus_rate(root_u))
            self.assertAlmostEqual(rec_direct_sonnet['root_cost'], sonnet_rate(root_u))

            # Fault injection A: unmapped agent role must fail closed
            rogue_bundle = write_native_run('P3-stage3-probe-fast-1', [('c5', 'rogue-role', 'tcuni/gpt-6-luna', child_u)])
            rec_rogue, unk_rogue = parse_run(runs, 'P3-stage3-probe-fast-1', 'stage3', bundle=rogue_bundle)
            self.assertIn('role:rogue-role', unk_rogue)
            self.assertIsNone(rec_rogue['child_cost'])
            self.assertIsNone(rec_rogue['total_cost'])
            cli_out = runs.parent / 'summary.stage3.json'
            cli_proc = subprocess.run(
                [sys.executable, '-B', str(BENCH / 'summarize.py'), str(runs), '--weight', 'stage3', '--json', str(cli_out)],
                capture_output=True, text=True,
            )
            self.assertEqual(cli_proc.returncode, 1)
            self.assertIn('UNPRICED child model: role:rogue-role', cli_proc.stdout)

            # Fault injection B: unknown model with valid mapped role must still fail closed
            unk_rid = 'P5a-stage3-probe-fast-1'
            (runs / f'{unk_rid}.meta.json').write_text(json.dumps({
                'task': {'id': 'P5a'},
                'arm': {'name': 'stage3-probe-fast', 'mode': 'native', 'rootModel': 'tcuni/gpt-6-luna'},
                'rep': 1,
            }))
            (runs / f'{unk_rid}.exit').write_text('0\n')
            (runs / f'{unk_rid}.eval.json').write_text(json.dumps({'pass': True, 'valid': True}))
            (runs / f'{unk_rid}.jsonl').write_text(
                json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': root_u}}) + '\n' +
                json.dumps({'type': 'tool_execution_end', 'toolName': 'subagent', 'result': {'content': [], 'details': {
                    'mode': 'single', 'runId': 'unk-run',
                    'results': [{'index': 0, 'agent': 'worker', 'exitCode': 0, 'model': 'unknown/model', 'usage': child_u}],
                }}}) + '\n'
            )
            rec_unk_model, unk_model = parse_run(runs, unk_rid, 'stage3')
            self.assertEqual(unk_model, ['unknown/model'])
            self.assertIsNone(rec_unk_model['child_cost'])
            self.assertIsNone(rec_unk_model['total_cost'])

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

        fast_dry = subprocess.run(
            ['bash', str(BENCH / 'campaign.sh'), 'suite-fast-dry', '1', '@l1-fast', 'stage3-standard-medium', '--local', '--dry-run'],
            capture_output=True, text=True,
        )
        self.assertEqual(fast_dry.returncode, 0, fast_dry.stderr)
        self.assertIn('P1', fast_dry.stdout)
        self.assertIn('P5b', fast_dry.stdout)
        self.assertNotIn('P3', fast_dry.stdout)
        fast_dir = Path('/project/tmp/ppo-bench/results/suite-fast-dry')
        if fast_dir.exists():
            shutil.rmtree(fast_dir)

    def test_campaign_dry_run_records_current_retry_policy_on_resume(self):
        results = Path('/project/tmp/ppo-bench/results')
        results.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='retry-policy-', dir=results) as tmp, \
             tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as bindir:
            slot_bin = Path(bindir) / 'slot'
            slot_bin.write_text('#!/bin/sh\nexit 0\n')
            slot_bin.chmod(0o755)
            campaign = Path(tmp) / 'campaign.json'
            command = ['bash', str(BENCH / 'campaign.sh'), Path(tmp).name, '1', 'S3', 'direct-claude-sonnet']
            env = {**os.environ, 'PATH': f'{bindir}:{os.environ["PATH"]}', 'BENCH_SKIP_HEALTH': '1'}
            for key in ('BENCH_MAX_ATTEMPTS', 'BENCH_RETRY_DELAY', 'BENCH_RUN_TIMEOUT'):
                env.pop(key, None)
            done = subprocess.run(command, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(json.loads(campaign.read_text())['retryPolicy'], {
                'maxAttempts': 2, 'retryDelay': 30, 'runTimeout': 3600,
            })

            resume_env = {**env, 'BENCH_MAX_ATTEMPTS': '3', 'BENCH_RETRY_DELAY': '010', 'BENCH_RUN_TIMEOUT': '120'}
            done = subprocess.run([*command, '--resume'], env=resume_env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            retry_policy = json.loads(campaign.read_text())['retryPolicy']
            self.assertEqual(retry_policy, {
                'maxAttempts': 3, 'retryDelay': 8, 'runTimeout': 120,
            })
            self.assertIn(f'; sleep {retry_policy["retryDelay"]}\n', (Path(tmp) / 'lanes/lane-0.sh').read_text())

            dry_env = {**env, 'BENCH_MAX_ATTEMPTS': '5'}
            dry_done = subprocess.run([*command, '--resume', '--dry-run'], env=dry_env, capture_output=True, text=True)
            self.assertEqual(dry_done.returncode, 0, dry_done.stdout + dry_done.stderr)
            self.assertEqual(json.loads(campaign.read_text())['retryPolicy']['maxAttempts'], 3)

    def test_campaign_deduplicates_health_check_and_aborts_on_failure(self):
        import shutil
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp) / 'repo'
            for d in ('bench/arms', 'bench/tasks', 'bin', 'home/.pi/agent'):
                (root / d).mkdir(parents=True)
            (root / 'home/.pi/agent/settings.json').write_text(json.dumps({'subagents': {'defaultModel': 'tcuni/gpt-6-luna'}}))
            for fname in ('campaign.sh', 'worktree-dirty.py', 'models.test.json', 'prices.json', 'suites.json'):
                (root / 'bench' / fname).write_bytes((BENCH / fname).read_bytes())
            for arm_name in ('stage3-standard.json', 'stage3-standard-medium.json'):
                (root / 'bench/arms' / arm_name).write_bytes((BENCH / 'arms' / arm_name).read_bytes())
            for task_name in ('P1', 'P5a'):
                (root / 'bench/tasks' / f'{task_name}.json').write_text('{}')
            (root / 'bench/run.sh').write_text(
                '#!/usr/bin/env bash\n'
                'echo "RUN $1 $2 $3 skip=${BENCH_SKIP_HEALTH:-0}" >> "$BENCH_OUT/runs.log"\n'
            )
            (root / 'bench/run.sh').chmod(0o755)
            (root / 'bench/campaign.sh').chmod(0o755)
            health_log = Path(tmp) / 'health.log'
            (root / 'bin/git').write_text('#!/bin/sh\ncase "$3" in rev-parse) echo testsha;; show) echo \'{"files":[]}\';; esac\n')
            (root / 'bin/pi').write_text(
                '#!/usr/bin/env bash\n'
                'model=""\n'
                'while (($#)); do\n'
                '  if [[ $1 == --model ]]; then model=$2; shift 2; else shift; fi\n'
                'done\n'
                'echo "$model" >> "$TEST_HEALTH_LOG"\n'
                'if [[ -n ${FAIL_HEALTH_MODEL:-} && $model == "$FAIL_HEALTH_MODEL" ]]; then\n'
                '  echo "provider down" >&2\n'
                '  exit 9\n'
                'fi\n'
                'echo "OK"\n'
            )
            for p in ('bin/git', 'bin/pi'):
                (root / p).chmod(0o755)

            ok_name = f'test-health-ok-{os.getpid()}'
            bad_name = f'test-health-bad-{os.getpid()}'
            ok_out = Path('/project/tmp/ppo-bench/results') / ok_name
            bad_out = Path('/project/tmp/ppo-bench/results') / bad_name
            env = {
                **os.environ,
                'HOME': str(root / 'home'),
                'PATH': str(root / 'bin') + ':' + os.environ['PATH'],
                'TEST_HEALTH_LOG': str(health_log),
            }
            env.pop('BENCH_SKIP_HEALTH', None)
            env.pop('FAIL_HEALTH_MODEL', None)
            try:
                ok = subprocess.run(
                    ['bash', str(root / 'bench/campaign.sh'), ok_name, '1', 'P1,P5a', 'stage3-standard,stage3-standard-medium', '--local', '--parallel', '2'],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
                checked = health_log.read_text(encoding='utf-8').splitlines()
                self.assertEqual(checked, ['tcuni/gpt-6.1-terra', 'tcuni/gpt-6-luna'])
                runs = (ok_out / 'runs.log').read_text(encoding='utf-8').splitlines()
                self.assertEqual(len(runs), 4)
                self.assertTrue(all('skip=1' in r for r in runs), runs)

                # Fault injection: failed health check must block before any run starts
                health_log.unlink()
                bad_env = {**env, 'FAIL_HEALTH_MODEL': 'tcuni/gpt-6-luna'}
                bad = subprocess.run(
                    ['bash', str(root / 'bench/campaign.sh'), bad_name, '1', 'P1', 'stage3-standard', '--local', '--parallel', '1'],
                    env=bad_env, capture_output=True, text=True,
                )
                self.assertEqual(bad.returncode, 3, bad.stdout + bad.stderr)
                self.assertIn('BLOCKED health tcuni/gpt-6-luna', bad.stderr)
                self.assertFalse((bad_out / 'runs.log').exists())
            finally:
                for d in (ok_out, bad_out):
                    if d.exists():
                        shutil.rmtree(d)


if __name__ == '__main__':
    unittest.main()
