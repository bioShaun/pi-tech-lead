import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BENCH = Path(__file__).resolve().parent


class FailurePolicyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bench = self.root / 'bench'
        self.out = self.root / 'out'
        for path in ('bench/arms', 'bench/tasks', 'bin', 'home/.config/pi', 'home/.pi/agent'):
            (self.root / path).mkdir(parents=True)
        (self.root / 'home/.config/pi/secrets.zsh').write_text('')
        (self.bench / 'tasks/T.json').write_text(json.dumps({
            'id': 'T', 'repo': 'fixture', 'target': 'a', 'parent': 'b', 'python': 'python3',
            'prompt': 'T.md', 'baseline': 'baseline.txt', 'tests': [],
        }))
        (self.bench / 'tasks/T.md').write_text('fixture task')
        self.write_arm('lite')
        self.settings = self.root / 'home/.pi/agent/settings.json'
        self.settings.write_text('{}')
        (self.bench / 'worktree-dirty.py').write_text('')
        for name in ('run-body.sh', 'campaign.sh'):
            script = (BENCH / name).read_text().replace('/project/tmp/ppo-bench', str(self.root))
            (self.bench / name).write_text(script)

        self.pi_calls = self.root / 'pi-calls'
        self.pi_calls.touch()
        self.run_calls = self.root / 'run-calls'
        self.env = {
            'HOME': str(self.root / 'home'), 'PATH': f'{self.root}/bin:{os.environ["PATH"]}',
            'TMPDIR': str(self.root), 'BENCH_OUT': str(self.out), 'BENCH_TEMP_RESOURCE': '{}',
            'BENCH_ATTEMPT': '1', 'BENCH_MAX_ATTEMPTS': '2', 'BENCH_RETRY_DELAY': '0',
            'PI_CALLS': str(self.pi_calls), 'RUN_CALLS': str(self.run_calls),
        }
        self.executable('bin/git', '''#!/bin/sh
case "$3 $4" in
  'rev-parse HEAD'|'rev-parse fixed^{commit}') echo fixture-sha;;
  *) exit 1;;
esac
''')
        self.executable('bin/pi', '''#!/bin/bash
printf '%s\\n' "$*" >> "$PI_CALLS"
case "$1" in
  --list-models) [[ ${LIST_MODELS_FAIL:-0} == 0 ]] || exit 1; echo 'test model';;
  --version) echo fixture-pi;;
  *)
    [[ " $* " == *" -p reply OK "* ]] || exit 99
    [[ ${HEALTH_FAIL:-0} == 0 ]] || { echo 'fixture health failure' >&2; exit 1; }
    echo OK;;
esac
''')
        self.executable('bin/slot', '#!/bin/sh\necho fixture-slot\n')

    def executable(self, path, source):
        script = self.root / path
        script.write_text(source)
        script.chmod(0o755)

    def write_arm(self, name, **overrides):
        arm = {'name': name, 'mode': 'lite', 'rootModel': 'test/model',
               'pluginRef': 'WORKTREE', 'promptPrefix': '', **overrides}
        (self.bench / 'arms' / f'{name}.json').write_text(json.dumps(arm))

    def run_script(self, path, *args, **env):
        return subprocess.run(['bash', str(path), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=10)

    def run_body(self, **env):
        return self.run_script(self.bench / 'run-body.sh', 'T', 'lite', '1', **env)

    def run_campaign(self, name, arms, *args, **env):
        return self.run_script(self.bench / 'campaign.sh', name, '1', 'T', arms,
                               '--parallel', '1', *args, **env)

    def run_lane(self, campaign, **env):
        done = self.run_script(campaign / 'lanes/lane-0.sh', **env)
        log = (campaign / 'lanes/lane-0.log').read_text()
        self.assertEqual(done.returncode, 0, log + done.stdout + done.stderr)
        return log

    def assert_shared_precondition(self, done, message):
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertTrue((self.out / 'STOP').is_file(), 'shared failure did not write STOP')
        line, = (self.out / 'STOP').read_text().splitlines()
        self.assertIn(f' T-lite-1 PRECONDITION {message}', line)
        self.assertFalse((self.out / 'RETRY').exists())

    def assert_arm_skipped(self, done, code, message):
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.assertIn(f'SKIP-ARM T-lite-1 {message}', done.stderr)
        self.assertFalse((self.out / 'STOP').exists())
        self.assertFalse((self.out / 'RETRY').exists())

    def test_A1_list_models_failure_stops_without_retry(self):
        self.assert_shared_precondition(self.run_body(LIST_MODELS_FAIL='1'),
                                        'BLOCKED pi --list-models failed')

    def test_A2_missing_root_model_skips_arm(self):
        self.write_arm('lite', rootModel='missing/model')
        self.assert_arm_skipped(self.run_body(), 3, 'missing root model: missing/model')

    def test_A3_invalid_child_settings_stop_without_retry(self):
        self.settings.write_text('{invalid')
        self.assert_shared_precondition(self.run_body(), 'BLOCKED invalid child settings')

    def test_A4_missing_child_model_stops_without_retry(self):
        self.settings.write_text(json.dumps({'subagents': {'defaultModel': 'missing/child'}}))
        self.assert_shared_precondition(self.run_body(), 'BLOCKED child model missing/child')

    def test_A5_plugin_preflight_failure_skips_before_paid_health(self):
        for ref, message in (
            ('missing-ref', 'invalid plugin ref: missing-ref'),
            ('fixed', 'git archive failed for plugin ref: fixed'),
            ('WORKTREE', 'Cannot check worktree runtime changes (status 2)'),
        ):
            with self.subTest(ref=ref):
                self.pi_calls.write_text('')
                self.write_arm('lite', pluginRef=ref)
                (self.bench / 'worktree-dirty.py').write_text('raise SystemExit(2)\n')
                self.assert_arm_skipped(self.run_body(), 2, message)
                self.assertNotIn('-p reply OK', self.pi_calls.read_text())

    def test_A6_health_failure_retries_then_stops(self):
        first = self.run_body(HEALTH_FAIL='1')
        self.assertEqual(first.returncode, 5, first.stdout + first.stderr)
        retry, = (self.out / 'RETRY').read_text().splitlines()
        self.assertIn('T-lite-1 attempt=1/2 BLOCKED health test/model:', retry)
        self.assertFalse((self.out / 'STOP').exists())

        last = self.run_body(HEALTH_FAIL='1', BENCH_ATTEMPT='2')
        self.assertEqual(last.returncode, 3, last.stdout + last.stderr)
        stop, = (self.out / 'STOP').read_text().splitlines()
        self.assertIn('T-lite-1 BLOCKED health test/model:', stop)
        self.assertEqual((self.out / 'RETRY').read_text().splitlines(), [retry])

    def test_A7_lane_stops_before_next_id_on_stop_file(self):
        self.write_arm('other', mode='direct', pluginRef='')
        self.executable('bench/run.sh', '''#!/bin/bash
printf '%s-%s-%s\\n' "$1" "$2" "$3" >> "$RUN_CALLS"
echo 'fixture shared failure' > "$BENCH_OUT/STOP"
exit 3
''')
        self.write_arm('lite', pluginRef='fixed')
        done = self.run_campaign('stop', 'lite,other')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        log = self.run_lane(self.root / 'results/stop')
        calls = self.run_calls.read_text().splitlines()
        self.assertEqual(len(calls), 1, log)
        self.assertIn(f'lane 0: {calls[0]} exit 3', log)

    def test_A8_campaign_warns_but_does_not_abort_above_retry_thresholds(self):
        self.write_arm('direct', mode='direct', pluginRef='')
        for name, value, threshold in (('BENCH_MAX_ATTEMPTS', '6', 5),
                                       ('BENCH_RETRY_DELAY', '1801', 1800)):
            with self.subTest(variable=name):
                done = self.run_campaign('warn', 'direct', '--dry-run', **{name: value})
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn(f'WARN {name}={value} exceeds {threshold}', done.stderr)
                self.assertIn('lane 0: T-direct-1', done.stdout)
                self.assertFalse((self.root / 'results/warn').exists())

    def test_A9_lane_retries_exit_5_and_archives_failed_attempt(self):
        self.write_arm('direct', mode='direct', pluginRef='')
        self.executable('bench/run.sh', '''#!/bin/bash
echo "$BENCH_ATTEMPT" >> "$RUN_CALLS"
if [[ $BENCH_ATTEMPT == 1 ]]; then
  echo 'failed attempt' > "$BENCH_OUT/runs/$1-$2-$3.stderr"
  exit 5
fi
''')
        done = self.run_campaign('retry', 'direct')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        campaign = self.root / 'results/retry'
        log = self.run_lane(campaign)
        self.assertEqual(self.run_calls.read_text().splitlines(), ['1', '2'], log)
        archived, = (campaign / 'void').glob('T-direct-1-attempt1-*/T-direct-1.stderr')
        self.assertEqual(archived.read_text(), 'failed attempt\n')
        self.assertFalse((campaign / 'runs/T-direct-1.stderr').exists())
        self.assertIn('lane 0: T-direct-1 exit 0', log)
        self.assertNotIn('exit 5', log)

    def test_A10_lane_runs_other_arm_after_local_precondition_failure(self):
        self.executable('bench/run.sh', '''#!/bin/bash
printf '%s\\n' "$2" >> "$RUN_CALLS"
exec bash "$(dirname "$0")/run-body.sh" "$@"
''')
        for code, overrides in ((3, {'rootModel': 'missing/model'}),
                                (2, {'pluginRef': 'missing-ref'})):
            with self.subTest(skip_exit=code):
                self.run_calls.write_text('')
                for arm in ('lite', 'other'):
                    self.write_arm(arm, pluginRef='fixed')
                name = f'skip-{code}'
                done = self.run_campaign(name, 'lite,other')
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                campaign = self.root / 'results' / name
                first, second = json.loads((campaign / 'campaign.json').read_text())['order'][0]['arms']
                self.write_arm(first, **overrides)
                self.write_arm(second, mode='direct', pluginRef='')
                log = self.run_lane(campaign, BENCH_DRY_RUN='1')
                self.assertEqual(self.run_calls.read_text().splitlines(), [first, second], log)
                self.assertIn(f'SKIP-ARM T-{first}-1 ', log)
                self.assertIn(f'lane 0: T-{first}-1 exit {code}', log)
                self.assertIn(f'lane 0: T-{second}-1 exit 0', log)
                self.assertFalse((campaign / 'STOP').exists())
