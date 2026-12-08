import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BENCH = Path(__file__).resolve().parent
INHERITED = {
    'PI_PLANNER_ONLY_TIMEOUT_MS': '1',
    'PI_PLANNER_ONLY_HANDOFF': 'auto',
    'PI_PLANNER_ONLY_REQUIRE_REVIEW': '1',
    'PI_PLANNER_ONLY_X_CANARY': '1',
    'PI_PLANNER_ONLY_STRICT': '0',
}
LITE_ENV = {'PI_PLANNER_ONLY': '1', 'PI_PLANNER_ONLY_MODE': 'lite',
            'PI_PLANNER_ONLY_STRICT': '1', 'PI_PLANNER_ONLY_HANDOFF': 'off'}
CANARIES = {'BENCH_CANARY_KEY': 'sk-canary-7f3', 'HTTPS_PROXY': 'http://u:canary-proxy@h:1'}


class PluginEnvTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bench = self.root / 'bench'
        self.home = self.root / 'home'
        self.agent_dir = self.home / '.pi/agent'
        self.secrets = self.home / '.config/pi/secrets.zsh'
        self.out = self.root / 'out'
        self.marker = self.root / 'pi-environment'
        for path in ('bench/arms', 'bench/tasks', 'bin', 'home/.config/pi', 'home/.pi/agent'):
            (self.root / path).mkdir(parents=True)
        self.secrets.write_text('')
        (self.agent_dir / 'settings.json').write_text('{}')
        script = (BENCH / 'run-body.sh').read_text().replace('/project/tmp/ppo-bench', str(self.root))
        (self.bench / 'run-body.sh').write_text(script)
        (self.bench / 'tasks/T.json').write_text(json.dumps({
            'id': 'T', 'repo': 'fixture', 'target': 'a', 'parent': 'b', 'python': 'python3',
            'prompt': 'T.md', 'baseline': 'baseline.txt', 'tests': [],
        }))
        (self.bench / 'tasks/T.md').write_text('fixture task')
        (self.bench / 'worktree-dirty.py').write_text('')
        self.executable('bin/git', '#!/bin/sh\n[ "$3 $4" = "rev-parse HEAD" ] && echo fixture-sha\n')
        self.executable('bin/pi', '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
if args == ['--list-models']:
    print('test model')
elif args == ['--version']:
    print('fixture-pi')
else:
    mode = args[args.index('--mode') + 1]
    if mode not in ('json', 'rpc'):
        raise SystemExit(99)
    Path(os.environ['MARKER']).write_text(json.dumps({
        'plugin': {key: os.environ[key] for key in os.environ if key.startswith('PI_PLANNER_ONLY')},
        'canaries': {key: os.environ.get(key) for key in ('BENCH_CANARY_KEY', 'HTTPS_PROXY')},
        'offline': os.environ.get('PI_OFFLINE'), 'mode': mode,
    }))
    if mode == 'rpc':
        print('BENCH_NATIVE_TOOLS_AVAILABLE')
''')
        self.executable('bench/prepare-clone.sh', '#!/bin/bash\nmkdir -p "$2"\necho BASE=fixture\n')
        self.executable('bench/evaluate.sh', '#!/bin/bash\nprintf "{}" > "$4.eval.json"\n')
        (self.bench / 'runcheck.py').write_text('print(\'{"valid": true, "reasons": []}\')\n')

    def executable(self, path, source):
        script = self.root / path
        script.write_text(source)
        script.chmod(0o755)

    def run_body(self, mode='lite', arm_env=None, **inherited):
        env = {'HOME': str(self.home), 'PATH': f'{self.root}/bin:{os.environ["PATH"]}',
               'TMPDIR': os.environ['TMPDIR'], 'BENCH_OUT': str(self.out), 'BENCH_TEMP_RESOURCE': '{}',
               'BENCH_SKIP_HEALTH': '1', 'MARKER': str(self.marker), **inherited}
        arm = {'name': mode, 'mode': mode, 'rootModel': 'test/model',
               'pluginRef': 'WORKTREE', 'promptPrefix': '',
               'env': {'PI_PLANNER_ONLY_STRICT': '1'} if arm_env is None else arm_env}
        (self.bench / 'arms' / f'{mode}.json').write_text(json.dumps(arm))
        self.marker.unlink(missing_ok=True)
        meta = self.out / 'runs' / f'T-{mode}-1.meta.json'
        meta.unlink(missing_ok=True)
        done = subprocess.run(['bash', str(self.bench / 'run-body.sh'), 'T', mode, '1'],
                              env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(self.marker.read_text()), meta, done

    def test_B1_lite_environment_is_independent_of_inherited_plugin_variables(self):
        clean, _, _ = self.run_body()
        inherited, _, _ = self.run_body(**INHERITED)
        self.assertEqual(inherited['plugin'], clean['plugin'])
        self.assertEqual(clean['plugin'], LITE_ENV)

    def test_B2_meta_records_effective_values_and_stripped_names(self):
        _, meta, _ = self.run_body()
        clean = json.loads(meta.read_text())['pluginEnv']
        _, meta, _ = self.run_body(**INHERITED)
        inherited = json.loads(meta.read_text())['pluginEnv']
        self.assertEqual(clean['effective'], inherited['effective'])
        self.assertEqual(clean['effective'], LITE_ENV)
        self.assertEqual(clean['strippedInherited'], [])
        self.assertEqual(inherited['strippedInherited'], sorted(INHERITED))

        self.secrets.write_text('if [[ ${SOURCED_ONCE:-0} == 1 ]]; then\n'
                                '  export PI_PLANNER_ONLY_SECOND_SOURCE=1 PI_SECOND_SOURCE=fixture\n'
                                'fi\nSOURCED_ONCE=1\n')
        launch, meta, _ = self.run_body(PI_OFFLINE='fixture-offline', BENCH_RUN_TIMEOUT='38',
                                        BENCH_ATTEMPT='2', BENCH_MAX_ATTEMPTS='3')
        actual = json.loads(meta.read_text())['pluginEnv']
        self.assertEqual(launch['plugin'], LITE_ENV)
        self.assertEqual(launch['offline'], 'fixture-offline')
        self.assertEqual(actual['strippedInherited'], ['PI_PLANNER_ONLY_SECOND_SOURCE'])
        self.assertEqual(actual['otherInheritedPiNames'], ['PI_OFFLINE', 'PI_SECOND_SOURCE'])
        self.assertEqual(actual['operator'], {'runTimeout': 38, 'attempt': 2, 'maxAttempts': 3,
                                              'skipHealth': True, 'agentDir': str(self.agent_dir)})

    def test_B3_lite_required_mode_overrides_arm(self):
        launch, meta, _ = self.run_body(arm_env={'PI_PLANNER_ONLY_MODE': 'off'})
        plugin_env = json.loads(meta.read_text())['pluginEnv']
        self.assertEqual(launch['plugin']['PI_PLANNER_ONLY_MODE'], 'lite')
        self.assertEqual(plugin_env['effective']['PI_PLANNER_ONLY_MODE'], 'lite')
        self.assertEqual(plugin_env['source']['PI_PLANNER_ONLY_MODE'], 'runner')

    def test_B4_secrets_and_proxy_reach_pi_without_entering_evidence(self):
        self.secrets.write_text(f'export BENCH_CANARY_KEY={CANARIES["BENCH_CANARY_KEY"]}\n')
        launch, _, done = self.run_body(HTTPS_PROXY=CANARIES['HTTPS_PROXY'])
        self.assertEqual(launch['canaries'], CANARIES)
        for canary in (CANARIES['BENCH_CANARY_KEY'], 'canary-proxy'):
            with self.subTest(canary=canary):
                scan = subprocess.run(['grep', '-rFl', '--', canary, str(self.out)],
                                      capture_output=True, text=True)
                self.assertEqual(scan.returncode, 1, scan.stdout + scan.stderr)
                self.assertNotIn(canary, done.stdout)
                self.assertNotIn(canary, done.stderr)

    def test_B5_native_probe_strips_inherited_plugin_variables(self):
        self.secrets.write_text('export PI_PLANNER_ONLY_PROBE_SOURCE=fixture\n')
        probe, meta, _ = self.run_body('native', arm_env={}, BENCH_DRY_RUN='1',
                                      PI_OFFLINE='fixture-offline', **INHERITED)
        self.assertEqual(probe['mode'], 'rpc')
        self.assertEqual(probe['plugin'], {})
        self.assertEqual(probe['offline'], '1')
        self.assertIn('PI_OFFLINE', json.loads(meta.read_text())['pluginEnv']['otherInheritedPiNames'])

    def test_B6_lite_handoff_default_masks_persisted_preference_but_arm_can_override(self):
        handoff = self.agent_dir / 'planner-only.handoff'
        handoff.write_text(' auto\n')
        (self.agent_dir / 'planner-only.mode').write_text('native\n')
        (self.agent_dir / 'planner-only.off').touch()
        for arm_env, expected, source in (({}, 'off', 'runner'),
                                          ({'PI_PLANNER_ONLY_HANDOFF': 'confirm'}, 'confirm', 'arm')):
            with self.subTest(source=source):
                launch, meta, _ = self.run_body(arm_env=arm_env)
                plugin_env = json.loads(meta.read_text())['pluginEnv']
                self.assertEqual(launch['plugin'].get('PI_PLANNER_ONLY_HANDOFF'), expected)
                self.assertEqual(plugin_env['effective']['PI_PLANNER_ONLY_HANDOFF'], expected)
                self.assertEqual(plugin_env['source']['PI_PLANNER_ONLY_HANDOFF'], source)
                self.assertEqual(plugin_env['persisted'], {'handoffFile': 'auto', 'modeFile': 'native',
                                                          'offMarker': True})

        handoff.write_text('unexpected-' * 4)
        _, meta, _ = self.run_body()
        self.assertEqual(json.loads(meta.read_text())['pluginEnv']['persisted']['handoffFile'], 'invalid')


if __name__ == '__main__':
    unittest.main()
