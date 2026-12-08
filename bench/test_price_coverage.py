import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name('price_coverage.py')
PRICED = 'synthetic/priced'
RATES = {'in': 0, 'out': 2, 'cacheRead': 0.5, 'cacheWrite': 0}
LEGACY = 'kimi-coding/kimi-for-coding'


class PriceCoverageTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.arms = self.base / 'arms'
        self.arms.mkdir()
        self.arm = self.arms / 'sample.json'
        self.prices = self.base / 'prices.json'
        self.settings = self.base / 'settings.json'
        self.write_json(self.arm, {'rootModel': PRICED})
        self.write_json(self.prices, {'models': {PRICED: RATES}})

    def write_json(self, path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    def coverage(self, expected_rc, *, settings=False):
        args = ['--settings', str(self.settings)] if settings else ['--no-settings']
        result = subprocess.run(
            [sys.executable, '-B', str(SCRIPT), '--prices', str(self.prices), '--arms', str(self.arms), *args],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, expected_rc, (result.stdout, result.stderr))
        return result

    def test_unpriced_root_groups_arms_by_model(self):
        for arm in (self.arm, self.arms / 'alpha.json'):
            self.write_json(arm, {'rootModel': 'synthetic/unpriced'})
        result = self.coverage(1)
        self.assertEqual(result.stdout.splitlines(), [
            'MISSING root synthetic/unpriced arms=alpha,sample',
            f'UNSOURCED {PRICED}',
            'SUMMARY missing=1 legacy=0 unsourced=1 unresolved=0',
        ])

    def test_worker_override_in_both_modes_and_priced_default(self):
        self.write_json(self.settings, {'subagents': {
            'defaultModel': PRICED,
            'agentOverrides': {
                'worker': {'model': 'synthetic/child'},
                'dynamic': {'model': 'synthetic/out-of-scope'},
            },
        }})
        result = self.coverage(1, settings=True)
        self.assertEqual(result.stdout.splitlines(), [
            'MISSING child synthetic/child roles=lite:worker,native:worker',
            f'UNSOURCED {PRICED}',
            'SUMMARY missing=1 legacy=0 unsourced=1 unresolved=0',
        ])

    def test_reasoning_suffixes_and_exact_price_keys(self):
        self.write_json(self.arm, {'rootModel': f'{PRICED}:high'})
        turbo = f'{PRICED}:turbo'
        self.write_json(self.arms / 'turbo.json', {'rootModel': turbo})
        result = self.coverage(1)
        self.assertEqual([line for line in result.stdout.splitlines() if line.startswith('MISSING ')], [
            f'MISSING root {turbo} arms=turbo',
        ])
        self.write_json(self.prices, {'models': {PRICED: RATES, turbo: RATES}})
        self.assertNotIn('MISSING ', self.coverage(0).stdout)

    def test_legacy_root_is_not_a_child_exemption_or_a_price_key(self):
        self.write_json(self.arm, {'rootModel': LEGACY})
        self.assertIn(f'LEGACY-UNPRICED root {LEGACY} arms=sample', self.coverage(0).stdout)
        self.write_json(self.settings, {'subagents': {'defaultModel': PRICED, 'agentOverrides': {
            'oracle': {'model': LEGACY},
        }}})
        result = self.coverage(1, settings=True)
        self.assertIn(f'MISSING child {LEGACY} roles=native:oracle', result.stdout)
        self.assertIn('SUMMARY missing=1 legacy=1 unsourced=1 unresolved=0', result.stdout)
        self.write_json(self.prices, {'models': {PRICED: RATES, LEGACY: RATES}})
        self.coverage(2)

    def test_invalid_price_fields_return_input_error(self):
        for value in (None, -1, True, float('nan'), float('inf'), '2'):
            with self.subTest(out=value):
                self.write_json(self.prices, {'models': {PRICED: {**RATES, 'out': value}}})
                self.coverage(2)
        self.write_json(self.prices, {'models': {PRICED: {k: v for k, v in RATES.items() if k != 'cacheWrite'}}})
        self.coverage(2)

    def test_missing_settings_can_be_skipped_and_unresolved_roles_are_informational(self):
        self.coverage(2, settings=True)
        self.assertNotIn('child', self.coverage(0).stdout)
        self.write_json(self.settings, {})
        result = self.coverage(0, settings=True)
        self.assertEqual(result.stdout.splitlines(), [
            'UNRESOLVED child roles=lite:worker,lite:scout,lite:planner-validator,lite:reviewer,'
            'native:worker,native:scout,native:oracle,native:reviewer',
            f'UNSOURCED {PRICED}',
            'SUMMARY missing=0 legacy=0 unsourced=1 unresolved=8',
        ])

    def test_unrelated_settings_values_do_not_appear_on_success_or_error(self):
        self.write_json(self.settings, {'apiKey': 'SENTINEL-R02', 'subagents': {'defaultModel': PRICED}})
        result = self.coverage(0, settings=True)
        self.assertNotIn('SENTINEL-R02', result.stdout + result.stderr)
        self.settings.write_text('{"apiKey": "SENTINEL-R02",', encoding='utf-8')
        result = self.coverage(2, settings=True)
        self.assertNotIn('SENTINEL-R02', result.stdout + result.stderr)

    def test_unsourced_requires_only_the_presence_of_a_source_object(self):
        self.assertIn(f'UNSOURCED {PRICED}', self.coverage(0).stdout)
        for source, unsourced in [(None, True), ({}, False), ({'unchecked': None}, False)]:
            with self.subTest(source=source):
                self.write_json(self.prices, {'models': {PRICED: RATES}, 'sources': {PRICED: source}})
                result = self.coverage(0)
                self.assertEqual(f'UNSOURCED {PRICED}' in result.stdout.splitlines(), unsourced)
                self.assertIn(f'SUMMARY missing=0 legacy=0 unsourced={int(unsourced)} unresolved=0', result.stdout)

    def test_unreadable_or_malformed_prices_and_arms_return_input_error(self):
        for path in (self.prices, self.arm):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                path.write_text('{', encoding='utf-8')
                self.coverage(2)
                path.unlink()
                self.coverage(2)
                path.write_bytes(before)
        self.arm.unlink()
        self.arms.rmdir()
        self.coverage(2)


if __name__ == '__main__':
    unittest.main()
