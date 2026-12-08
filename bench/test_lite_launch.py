import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

BENCH = Path(__file__).resolve().parent


class LiteLaunchTest(unittest.TestCase):
    def test_lite_root_environment(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            for path in ('bench/arms', 'bench/tasks', 'bin', 'home/.config/pi', 'home/.pi/agent', 'out'):
                (root / path).mkdir(parents=True)
            (root / 'home/.config/pi/secrets.zsh').write_text('')
            (root / 'home/.pi/agent/settings.json').write_text('{}')
            (root / 'bench/run-body.sh').write_bytes((BENCH / 'run-body.sh').read_bytes())
            (root / 'bench/tasks/T.json').write_text(json.dumps({'id': 'T', 'repo': 'x', 'target': 'a', 'parent': 'b', 'python': 'python3', 'prompt': 'T.md', 'baseline': 'x', 'tests': []}))
            (root / 'bench/tasks/T.md').write_text('task')
            arm = {'name': 'lite', 'mode': 'lite', 'rootModel': 'test/model', 'pluginRef': 'WORKTREE', 'promptPrefix': ''}
            (root / 'bench/worktree-dirty.py').write_text('')
            (root / 'bin/git').write_text('#!/bin/sh\necho testsha\n')
            (root / 'bin/pi').write_text('''#!/bin/bash
case "$1" in
  --list-models) echo 'test model';;
  --version) echo test;;
  *) printf '%s\\n' "${PI_PLANNER_ONLY_MODE-unset}" "${PI_SUBAGENT_CHILD-unset}" "${PI_PLANNER_ONLY-unset}" "${PI_PLANNER_ONLY_STRICT-unset}" "${PI_SUBAGENTS_HERDR_BRIDGE-unset}" > "$MARKER";;
esac
''')
            (root / 'bench/prepare-clone.sh').write_text('#!/bin/bash\nmkdir -p "$2"\necho BASE=test\n')
            (root / 'bench/evaluate.sh').write_text('#!/bin/bash\nprintf "{}" > "$4.eval.json"\n')
            (root / 'bench/runcheck.py').write_text('print(\'{"valid": true, "reasons": []}\')\n')
            for path in ('bin/git', 'bin/pi', 'bench/prepare-clone.sh', 'bench/evaluate.sh'):
                (root / path).chmod(0o755)
            marker = root / 'environment'
            env = {**os.environ, 'HOME': str(root / 'home'), 'PATH': str(root / 'bin') + ':' + os.environ['PATH'],
                   'TMPDIR': '/project/tmp', 'BENCH_OUT': str(root / 'out'), 'BENCH_SKIP_HEALTH': '1',
                   'BENCH_TEMP_RESOURCE': '{}', 'MARKER': str(marker), 'PI_SUBAGENT_CHILD': '1',
                   'PI_SUBAGENTS_HERDR_BRIDGE': '1'}
            env.pop('PI_CODING_AGENT_DIR', None)
            env.pop('BENCH_DRY_RUN', None)
            env.pop('BENCH_KEEP_CLONE', None)
            env.pop('BENCH_PLUGIN_REF', None)
            # Unique output basename also isolates the runner's clone path.
            out = root / ('out-' + uuid.uuid4().hex)
            out.mkdir()
            env['BENCH_OUT'] = str(out)
            for mode, arm_mode in [('native', None), ('off', None), ('native', 'off')]:
                with self.subTest(inherited_mode=mode, arm_mode=arm_mode):
                    arm['env'] = {'PI_PLANNER_ONLY_STRICT': '1'}
                    if arm_mode:
                        arm['env']['PI_PLANNER_ONLY_MODE'] = arm_mode
                    (root / 'bench/arms/lite.json').write_text(json.dumps(arm))
                    done = subprocess.run(['bash', str(root / 'bench/run-body.sh'), 'T', 'lite', '1'],
                                          env={**env, 'PI_PLANNER_ONLY_MODE': mode}, capture_output=True, text=True)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    values = marker.read_text().splitlines()
                    self.assertEqual(values[:4], ['lite', 'unset', '1', '1'])
                    self.assertEqual(values[4], 'unset', 'Lite root inherited bridge value')

    def test_lite_validates_planner_validator_not_oracle(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            for path in ('bench/arms', 'bench/tasks', 'bin', 'home/.config/pi', 'home/.pi/agent', 'out'):
                (root / path).mkdir(parents=True)
            (root / 'home/.config/pi/secrets.zsh').write_text('')
            (root / 'bench/run-body.sh').write_bytes((BENCH / 'run-body.sh').read_bytes())
            (root / 'bench/tasks/T.json').write_text(json.dumps({'id': 'T', 'repo': 'x', 'target': 'a', 'parent': 'b', 'python': 'python3', 'prompt': 'T.md', 'baseline': 'x', 'tests': []}))
            (root / 'bench/tasks/T.md').write_text('task')
            (root / 'bench/arms/lite.json').write_text(json.dumps({'name': 'lite', 'mode': 'lite', 'rootModel': 'test/model', 'pluginRef': 'WORKTREE', 'promptPrefix': ''}))
            (root / 'bench/worktree-dirty.py').write_text('')
            (root / 'bin/git').write_text('#!/bin/sh\necho testsha\n')
            (root / 'bin/pi').write_text('#!/bin/bash\ncase "$1" in --list-models) printf "test model\\ntest validator\\n";; --version) echo test;; esac\n')
            (root / 'bin/pi').chmod(0o755)
            (root / 'bin/git').chmod(0o755)
            env = {**os.environ, 'HOME': str(root / 'home'), 'PATH': str(root / 'bin') + ':' + os.environ['PATH'],
                   'TMPDIR': '/project/tmp', 'BENCH_OUT': str(root / 'out'), 'BENCH_DRY_RUN': '1', 'BENCH_SKIP_HEALTH': '1',
                   'BENCH_TEMP_RESOURCE': '{}'}
            env.pop('PI_CODING_AGENT_DIR', None)
            (root / 'home/.pi/agent/settings.json').write_text(json.dumps({'subagents': {'agentOverrides': {
                'planner-validator': {'model': 'test/validator'},
                'oracle': {'model': 'missing/oracle'},
            }}}))
            ok = subprocess.run(['bash', str(root / 'bench/run-body.sh'), 'T', 'lite', '1'], env=env, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            (root / 'home/.pi/agent/settings.json').write_text(json.dumps({'subagents': {'agentOverrides': {
                'planner-validator': {'model': 'missing/validator'},
            }}}))
            bad = subprocess.run(['bash', str(root / 'bench/run-body.sh'), 'T', 'lite', '1'], env=env, capture_output=True, text=True)
            self.assertEqual(bad.returncode, 3, bad.stdout + bad.stderr)
            self.assertIn('BLOCKED child model missing/validator', bad.stdout + bad.stderr)


class CampaignTest(unittest.TestCase):
    def test_dry_run_preserves_campaign_and_checks_inputs(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            for path in ('bench/arms', 'bench/tasks', 'bin'):
                (root / path).mkdir(parents=True)
            results = root / 'results'
            script = (BENCH / 'campaign.sh').read_text().replace('/project/tmp/ppo-bench/results', str(results))
            (root / 'bench/campaign.sh').write_text(script)
            (root / 'bench/tasks/T.json').write_text('{}')
            (root / 'bench/arms/fixed.json').write_text(json.dumps({'mode': 'lite', 'pluginRef': 'abc'}))
            (root / 'bench/arms/direct.json').write_text(json.dumps({'mode': 'direct', 'pluginRef': 'WORKTREE'}))
            (root / 'bench/worktree-dirty.py').write_text('raise SystemExit(1)\n')
            (root / 'bin/git').write_text('#!/bin/sh\necho fixture-sha\n')
            (root / 'bin/git').chmod(0o755)
            env = {**os.environ, 'PATH': str(root / 'bin') + ':' + os.environ['PATH']}

            def run(name='audit', tasks='T', arms='fixed', resume=False, dry=True):
                return subprocess.run(['bash', str(root / 'bench/campaign.sh'), name, '3', tasks, arms,
                                       *(['--dry-run'] if dry else []), '--parallel', '2', *(['--resume'] if resume else [])],
                                      env=env, capture_output=True, text=True)

            fresh = run()
            self.assertEqual(fresh.returncode, 0, fresh.stdout + fresh.stderr)
            self.assertFalse(results.exists(), 'dry-run created campaign state')
            campaign = results / 'audit'
            (campaign / 'runs').mkdir(parents=True)
            (campaign / 'lanes').mkdir()
            for path, value in {'campaign.json': '{"worktreeSha":"frozen"}', 'campaign.log': 'keep log',
                                'lanes/lane-0.sh': 'keep live script', 'runs/T-fixed-1.jsonl': 'keep transcript',
                                'runs/T-fixed-1.eval.json': '{"valid":true}'}.items():
                (campaign / path).write_text(value)
            for resume in (False, True):
                if resume:
                    (campaign / 'STOP').write_text('keep stop')
                before = {str(p.relative_to(campaign)): (p.read_bytes(), p.stat().st_mtime_ns)
                          for p in campaign.rglob('*') if p.is_file()}
                preview = run(resume=resume)
                self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
                self.assertIn('lane 0:', preview.stdout)
                after = {str(p.relative_to(campaign)): (p.read_bytes(), p.stat().st_mtime_ns)
                         for p in campaign.rglob('*') if p.is_file()}
                self.assertEqual(after, before)
            direct = run(name='direct', arms='direct')
            self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
            self.assertFalse((results / 'direct').exists())
            for tasks, arms in (('missing', 'fixed'), ('T', 'missing')):
                invalid = run(name='invalid', tasks=tasks, arms=arms)
                self.assertNotEqual(invalid.returncode, 0)
                self.assertIn('missing', invalid.stderr)
                self.assertFalse((results / 'invalid').exists())
            (root / 'bin/slot').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$SLOT_CALLS"\necho fixture-slot\n')
            (root / 'bin/slot').chmod(0o755)
            env['SLOT_CALLS'] = str(root / 'slot-calls')
            actual = run(name='normal', dry=False)
            self.assertEqual(actual.returncode, 0, actual.stdout + actual.stderr)
            normal = results / 'normal'
            self.assertTrue((normal / 'campaign.json').is_file())
            self.assertIn('submission=', (normal / 'campaign.log').read_text())
            calls = (root / 'slot-calls').read_text().splitlines()
            self.assertEqual(calls[:2], ['audit', 'status'])
            self.assertEqual(sum(line.startswith('cpu -b -- bash ') for line in calls), 2)
            for lane in (normal / 'lanes').glob('*.sh'):
                subprocess.run(['bash', '-n', str(lane)], check=True)
                self.assertIn(f'OUT={normal}', lane.read_text())


class EvaluationTest(unittest.TestCase):
    def test_evaluation_requires_executed_tests_and_valid_exits(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            (root / 'bench/tasks').mkdir(parents=True)
            clone = root / 'clone'
            (clone / 'tests').mkdir(parents=True)
            (root / 'bench/evaluate.sh').write_bytes((BENCH / 'evaluate.sh').read_bytes())
            target = clone / 'tests/test_target.py'
            suite = clone / 'tests/test_suite.py'
            target.write_text('def test_target():\n    assert True\n')
            subprocess.run(['git', 'init', '-q', str(clone)], check=True)
            subprocess.run(['git', '-C', str(clone), 'add', 'tests'], check=True)
            subprocess.run(['git', '-C', str(clone), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                            'commit', '-qm', 'fixture'], check=True)
            base = subprocess.check_output(['git', '-C', str(clone), 'rev-parse', 'HEAD'], text=True).strip()
            baseline = root / 'bench/tasks/baseline.txt'
            task = {'python': sys.executable, 'baseline': 'baseline.txt', 'tests': ['tests/test_target.py']}
            cases = (
                ('passing', sys.executable, '', '', False, False, True),
                ('baseline-failure', sys.executable, '', 'tests/test_suite.py::test_suite\n', True, False, True),
                ('new-failure', sys.executable, '', '', True, False, False),
                ('hidden-failure', sys.executable, '-rN', '', True, False, False),
                ('hidden-baseline', sys.executable, '-rN', 'tests/test_suite.py::test_suite\n', True, False, True),
                ('no-tests', sys.executable, '-k no_such_test', '', False, False, False),
                ('target-failure', sys.executable, '', '', False, False, False),
                ('collect-only', sys.executable, '--collect-only', '', False, False, False),
                ('missing-python', str(root / 'missing-python'), '', '', False, False, False),
                ('broken-conftest', sys.executable, '', '', False, True, False),
            )
            for name, python, addopts, known, fails, broken, expected in cases:
                with self.subTest(case=name):
                    task['python'] = python
                    (root / 'bench/tasks/T.json').write_text(json.dumps(task))
                    baseline.write_text(known)
                    suite.write_text(f'def test_suite():\n    assert {not fails}\n')
                    (clone / 'pytest.ini').write_text(f'[pytest]\naddopts = {addopts}\n')
                    conftest = 'raise ImportError("injected")\n' if broken else ''
                    if name == 'target-failure':
                        conftest = 'import pytest\n@pytest.fixture(autouse=True)\ndef fail_target(request):\n    assert request.node.name != "test_target"\n'
                    (clone / 'conftest.py').write_text(conftest)
                    prefix = root / name
                    result = subprocess.run(['bash', str(root / 'bench/evaluate.sh'), 'T', str(clone), base, str(prefix)],
                                            env={**os.environ, 'PYTEST_ADDOPTS': ''}, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    data = json.loads(prefix.with_suffix('.eval.json').read_text())
                    self.assertEqual(data['pass'], expected, data)


if __name__ == '__main__':
    unittest.main()
