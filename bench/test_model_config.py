#!/usr/bin/env python3
"""Unit, fault-injection, and offline Pi RPC tests for bench/model_config.py."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

BENCH = Path(__file__).resolve().parent
REPO_ROOT = BENCH.parent
sys.path.insert(0, str(BENCH))


class ModelConfigTest(unittest.TestCase):
    def setUp(self):
        self.prices_path = BENCH / 'prices.json'
        self.config_path = BENCH / 'models.test.json'

    def test_repo_config_validates_and_matches_pi_models(self):
        from model_config import load_config, validate_config
        cfg = load_config(self.config_path)
        prices = json.loads(self.prices_path.read_text(encoding='utf-8'))
        errors = validate_config(cfg, prices, check_pi=True)
        self.assertEqual(errors, [], f'Unexpected validation errors: {errors}')
        self.assertEqual(cfg.get('tiers'), {'expensive': 'tcuni/gpt-6.1-terra', 'cheap': 'tcuni/gpt-6-luna'})
        expected_profiles = {'stage3-probe-fast', 'stage3-standard', 'stage3-standard-medium', 'stage3-all-cheap', 'stage3-claude', 'single-worker-claude', 'lite-regression'}
        self.assertEqual(set(cfg['profiles'].keys()), expected_profiles)
        allowed_models = {'tcuni/gpt-6.1-terra', 'tcuni/gpt-6-luna', 'tcuni-claude/claude-sonnet-5-5', 'tcuni-claude/claude-opus-5-5'}
        for pname, prof in cfg['profiles'].items():
            self.assertIn(prof['root']['model'], allowed_models, pname)
            self.assertIn(prof['defaultModel'], allowed_models, pname)
            for rname, rcfg in prof['roles'].items():
                self.assertIn(rcfg['model'], allowed_models, f'{pname}.{rname}')

    def test_stage3_standard_medium_sets_medium_root_and_high_review_roles(self):
        from model_config import materialize_profile
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            tmp_path = Path(tmp)
            base_agent = tmp_path / 'base-agent'
            out_agent = tmp_path / 'out-agent'
            base_agent.mkdir()
            summary = materialize_profile(
                profile_name='stage3-standard-medium',
                out_dir=out_agent,
                plugin_dir=REPO_ROOT,
                base_agent_dir=base_agent,
                config_path=self.config_path,
                prices_path=self.prices_path,
            )
            self.assertEqual(summary['rootModel'], 'tcuni/gpt-6.1-terra')
            self.assertEqual(summary['rootThinking'], 'medium')
            settings = json.loads((out_agent / 'settings.json').read_text(encoding='utf-8'))
            self.assertEqual(settings['subagents']['agentOverrides']['architect']['thinking'], 'high')
            self.assertEqual(settings['subagents']['agentOverrides']['reviewer']['thinking'], 'high')

            claude_dir = tmp_path / 'out-claude'
            claude_summary = materialize_profile(
                profile_name='stage3-claude',
                out_dir=claude_dir,
                plugin_dir=REPO_ROOT,
                base_agent_dir=base_agent,
                config_path=self.config_path,
                prices_path=self.prices_path,
            )
            self.assertEqual(claude_summary['rootModel'], 'tcuni-claude/claude-sonnet-5-5')
            self.assertEqual(claude_summary['roles']['architect'], 'tcuni-claude/claude-opus-5-5')
            self.assertEqual(claude_summary['roles']['worker'], 'tcuni-claude/claude-sonnet-5-5')

    def test_fault_injection_rejects_secrets_and_hardcoded_home_paths(self):
        from model_config import load_config, validate_config
        base = load_config(self.config_path)
        prices = json.loads(self.prices_path.read_text(encoding='utf-8'))

        bad_home = deepcopy(base)
        bad_home['roleTemplates']['reviewer']['subagentOnlyExtensions'] = ['/home/alice/.pi/agent/reviewer-git.ts']
        errs = validate_config(bad_home, prices)
        self.assertTrue(any('/home/' in e or 'hardcoded' in e.lower() for e in errs), errs)

        bad_secret = deepcopy(base)
        bad_secret['profiles']['stage3-probe-fast']['notes'] = 'apiKey=sk-1234567890'
        errs = validate_config(bad_secret, prices)
        self.assertTrue(any('secret' in e.lower() for e in errs), errs)

    def test_fault_injection_rejects_unsafe_role_tools_and_unpriced_models(self):
        from model_config import load_config, validate_config
        base = load_config(self.config_path)
        prices = json.loads(self.prices_path.read_text(encoding='utf-8'))

        bad_reviewer = deepcopy(base)
        bad_reviewer['roleTemplates']['reviewer']['tools'] = ['read', 'bash']
        errs = validate_config(bad_reviewer, prices)
        self.assertTrue(any('reviewer' in e.lower() for e in errs), errs)

        bad_architect = deepcopy(base)
        bad_architect['profiles']['stage3-probe-fast']['roles']['architect']['tools'] = ['read', 'bash']
        errs = validate_config(bad_architect, prices)
        self.assertTrue(any('architect' in e.lower() for e in errs), errs)

        bad_price = deepcopy(base)
        bad_price['profiles']['stage3-probe-fast']['roles']['worker']['model'] = 'synthetic/unpriced-model'
        errs = validate_config(bad_price, prices)
        self.assertTrue(any('unpriced' in e.lower() or 'prices.json' in e for e in errs), errs)

        bad_tier = deepcopy(base)
        bad_tier['tiers']['expensive'] = 'synthetic/unpriced-tier'
        errs = validate_config(bad_tier, prices)
        self.assertTrue(any('tiers.expensive' in e for e in errs), errs)

    def test_fault_injection_rejects_invalid_disabled_agents(self):
        from model_config import load_config, validate_config
        cfg = load_config(self.config_path)
        prices = json.loads(self.prices_path.read_text(encoding='utf-8'))
        name = 'single-worker-claude'
        for disabled in (None, 'scout', [''], [' '], [42], ['scout', 'scout'], ['worker']):
            with self.subTest(disabled=disabled):
                cfg['profiles'][name]['disabledAgents'] = disabled
                errors = validate_config(cfg, prices, profile_name=name)
                self.assertTrue(any(e.startswith(f'profiles.{name}.disabledAgents ') for e in errors), errors)

    def test_single_worker_claude_materializes_without_plugin(self):
        from model_config import load_config, materialize_profile
        name = 'single-worker-claude'
        model = 'tcuni-claude/claude-sonnet-5-5'
        cfg = load_config(self.config_path)['profiles'][name]
        arm = json.loads((BENCH / 'arms/native-single-worker-claude.json').read_text(encoding='utf-8'))
        self.assertEqual(arm, {
            'name': 'native-single-worker-claude', 'mode': 'native', 'loadPlugin': False,
            'modelProfile': name, 'rootModel': model, 'rootThinking': 'medium', 'pluginRef': '',
            'promptPrefix': '实现与测试只委派给 worker 子代理（可按需多次顺序委派），不要使用其他子代理角色；你负责拆分、检查 git diff 与测试结果。',
        })
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp)
            summary = materialize_profile(name, root / 'agent', base_agent_dir=root / 'base')
            self.assertFalse(summary['loadPlugin'])
            self.assertEqual(summary['rootModel'], model)
            self.assertEqual(summary['rootThinking'], 'medium')
            self.assertEqual(summary['roles'], {'worker': model})
            settings = json.loads(Path(summary['settingsFile']).read_text(encoding='utf-8'))
            self.assertNotIn('packages', settings)
            self.assertEqual(settings['subagents'], {
                'defaultModel': model,
                'agentOverrides': {
                    'worker': {'model': model, 'thinking': 'medium'},
                    **{agent: {'disabled': True} for agent in cfg['disabledAgents']},
                },
            })

    def test_single_worker_claude_offline_pi_rpc_resolves_only_worker(self):
        from model_config import load_config, materialize_profile
        pi_bin = shutil.which('pi')
        real_agent = Path.home() / '.pi/agent'
        subagents_dir = real_agent / 'npm/node_modules/pi-subagents'
        if not pi_bin or not subagents_dir.exists():
            self.skipTest('pi CLI or global pi-subagents package unavailable')

        name = 'single-worker-claude'
        builtins = sorted(path.stem for path in (subagents_dir / 'agents').glob('*.md'))
        disabled = load_config(self.config_path)['profiles'][name]['disabledAgents']
        self.assertEqual(builtins, sorted(['worker', *disabled]))

        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp)
            summary = materialize_profile(name, root / 'agent', base_agent_dir=real_agent)
            probe = root / 'probe_worker.mjs'
            probe.write_text(f'''
import {{ createRequire }} from "node:module";
const req = createRequire({json.dumps(str(subagents_dir / 'package.json'))});
const {{ resolveSubagentLaunchContract }} = await import(req.resolve("pi-subagents/preflight"));
export default function (pi) {{
  pi.on("session_start", async (_ev, ctx) => {{
    const routes = {{}};
    for (const agent of {json.dumps(builtins)}) {{
      const result = await resolveSubagentLaunchContract({{
        agent, cwd: ctx.cwd, task: "probe", context: "fresh", intercomBridge: {{ mode: "off" }},
      }});
      routes[agent] = result.ok
        ? {{ source: result.contract.agent.source, model: result.contract.model }}
        : result.code;
    }}
    console.error("PROBE_ROUTES=" + JSON.stringify({{ tools: pi.getActiveTools(), routes }}));
  }});
}}
''', encoding='utf-8')
            env = {**os.environ, 'PI_CODING_AGENT_DIR': summary['agentDir'], 'PI_OFFLINE': '1'}
            for key in ('PI_SUBAGENT_CHILD', 'PI_SUBAGENTS_HERDR_BRIDGE', 'PI_PLANNER_ONLY'):
                env.pop(key, None)
            proc = subprocess.run(
                [pi_bin, '-ne', '-e', str(subagents_dir), '-e', str(probe),
                 '--model', summary['rootModel'], '--no-session', '--mode', 'rpc'],
                input='', text=True, capture_output=True, cwd=root, env=env, timeout=25,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            line = next((line for line in proc.stderr.splitlines() if line.startswith('PROBE_ROUTES=')), None)
            self.assertIsNotNone(line, proc.stderr)
            result = json.loads(line.split('=', 1)[1])
            self.assertIn('subagent', result['tools'])
            self.assertNotIn('handoff', result['tools'])
            self.assertNotIn('delegate', result['tools'])
            self.assertEqual(result['routes'], {
                'worker': {'source': 'builtin', 'model': 'tcuni-claude/claude-sonnet-5-5:medium'},
                **{agent: 'missing_agent' for agent in disabled},
            })

    def test_materialize_rejects_unsafe_target_dirs(self):
        from model_config import materialize_profile
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            base_agent = Path(tmp) / 'base-agent'
            base_agent.mkdir()
            for unsafe in (Path('/tmp/ppo-unsafe-agent'), REPO_ROOT / 'unsafe-agent', base_agent):
                with self.assertRaises(ValueError):
                    materialize_profile(
                        profile_name='stage3-probe-fast',
                        out_dir=unsafe,
                        plugin_dir=REPO_ROOT,
                        base_agent_dir=base_agent,
                        config_path=self.config_path,
                        prices_path=self.prices_path,
                    )

    def test_materialize_and_offline_pi_rpc_discovers_package_architect(self):
        from model_config import materialize_profile
        pi_bin = shutil.which('pi')
        subagents_dir = Path.home() / '.pi/agent/npm/node_modules/pi-subagents'
        if not pi_bin or not subagents_dir.exists():
            self.skipTest('pi CLI or global pi-subagents package unavailable')

        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            tmp_path = Path(tmp)
            out_agent = tmp_path / 'agent-dir'
            real_agent = Path.home() / '.pi/agent'
            summary = materialize_profile(
                profile_name='stage3-probe-fast',
                out_dir=out_agent,
                plugin_dir=REPO_ROOT,
                base_agent_dir=real_agent,
                config_path=self.config_path,
                prices_path=self.prices_path,
            )
            self.assertEqual(summary['rootModel'], 'tcuni/gpt-6-luna')
            settings = json.loads((out_agent / 'settings.json').read_text(encoding='utf-8'))
            self.assertEqual(settings['defaultProvider'], 'tcuni')
            self.assertEqual(settings['defaultModel'], 'gpt-6-luna')
            self.assertEqual(settings['packages'], [str(REPO_ROOT.resolve())])
            self.assertEqual(settings['subagents']['agentOverrides']['architect']['model'], 'tcuni/gpt-6.1-terra')
            self.assertEqual(
                settings['subagents']['agentOverrides']['reviewer']['subagentOnlyExtensions'],
                [str((REPO_ROOT / 'reviewer-git.ts').resolve())],
            )
            for fname in ('models.json', 'auth.json', 'models-store.json'):
                if (real_agent / fname).exists():
                    self.assertTrue((out_agent / fname).is_symlink())

            probe_js = tmp_path / 'probe_arch.mjs'
            probe_js.write_text(f'''
import {{ createRequire }} from "node:module";
const req = createRequire({json.dumps(str(subagents_dir / "noop.js"))});
const {{ resolveSubagentLaunchContract }} = await import(req.resolve("pi-subagents/preflight"));
export default function (pi) {{
  pi.on("session_start", async (_ev, ctx) => {{
    const tools = pi.getActiveTools();
    const arch = await resolveSubagentLaunchContract({{
      agent: "architect",
      cwd: ctx.cwd,
      task: "probe",
      context: "fresh",
      intercomBridge: {{ mode: "off" }},
    }});
    console.error("PROBE_TOOLS=" + JSON.stringify(tools));
    console.error("PROBE_ARCH=" + JSON.stringify({{ ok: arch.ok, source: arch.contract?.agent?.source, model: arch.contract?.model }}));
  }});
}}
''', encoding='utf-8')
            env = {
                **os.environ,
                'PI_CODING_AGENT_DIR': str(out_agent),
                'PI_PLANNER_ONLY': '1',
                'PI_PLANNER_ONLY_MODE': 'native',
                'PI_OFFLINE': '1',
            }
            env.pop('PI_SUBAGENT_CHILD', None)
            env.pop('PI_SUBAGENTS_HERDR_BRIDGE', None)
            proc = subprocess.run(
                [
                    pi_bin, '-ne',
                    '-e', str(subagents_dir),
                    '-e', str(REPO_ROOT / 'index.ts'),
                    '-e', str(probe_js),
                    '--model', 'tcuni/gpt-6-luna',
                    '--no-session', '--mode', 'rpc',
                ],
                input='', text=True, capture_output=True, env=env, timeout=25,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            tools_line = next((l for l in proc.stderr.splitlines() if l.startswith('PROBE_TOOLS=')), None)
            arch_line = next((l for l in proc.stderr.splitlines() if l.startswith('PROBE_ARCH=')), None)
            self.assertIsNotNone(tools_line, proc.stderr)
            self.assertIsNotNone(arch_line, proc.stderr)
            tools = json.loads(tools_line.split('=', 1)[1])
            arch = json.loads(arch_line.split('=', 1)[1])
            self.assertIn('subagent', tools)
            self.assertIn('handoff', tools)
            self.assertNotIn('delegate', tools)
            self.assertTrue(arch['ok'], arch)
            self.assertEqual(arch['source'], 'package')
            self.assertEqual(arch['model'], 'tcuni/gpt-6.1-terra:high')


if __name__ == '__main__':
    unittest.main()
