#!/usr/bin/env python3
"""Offline fault injection for native benchmark routing and accounting."""
import gzip
import json
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from native_results import children, children_with_keys
from runcheck import check
from summarize import parse_run

BENCH = Path(__file__).resolve().parent
# Archived T2b native attempt, committed as a gz fixture so the detached-terminal
# replay runs from the repo instead of a machine-local campaign archive.
FIXTURE = BENCH / 'fixtures' / 'native-detached-replay'
FIXTURE_MAIN = 'T2b-native-opus-calibration-1.jsonl'
FIXTURE_MAIN_SHA256 = '542c4ea51b620fa73ce2ad83855e25900fa1550abf15a46fa1b4f266a98bb0e4'
MODEL = 'tcuni/gpt-6-luna'
ROOT_MODEL = 'cline/cline-pass/deepseek-v4.1-flash'
ROOT_USAGE = {'input': 10, 'output': 2, 'cacheRead': 0, 'cacheWrite': 0}


def tool(mode, rows, **options):
    return {'type': 'tool_execution_end', 'toolName': options.pop('toolName', 'subagent'),
            'result': {'content': [], 'details': {'mode': mode, 'results': rows, **options}}}


def child(**changes):
    return {'index': 0, 'agent': 'worker', 'exitCode': 0, 'model': MODEL,
            'usage': {'input': 100, 'output': 10, 'cacheRead': 0, 'cacheWrite': 0}, **changes}


def materialize_fixture(root):
    """Expand the gz fixture under `root` and rebind the declared child artifact paths.

    Returns (main jsonl, child-evidence directory, sha256 of the transcript before the
    rebind), so the caller can pin the archived bytes separately from the relocation.
    """
    root = Path(root)
    for path in sorted(FIXTURE.rglob('*')):
        if not path.is_file() or path.suffix == '.md':
            continue
        target = root / path.relative_to(FIXTURE)
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == '.gz':
            target = target.with_suffix('')
            target.write_bytes(gzip.decompress(path.read_bytes()))
        else:
            shutil.copyfile(path, target)
    main = root / 'runs' / FIXTURE_MAIN
    archived_sha = hashlib.sha256(main.read_bytes()).hexdigest()
    evidence = root / 'child-evidence'
    # The committed transcript still names the machine that produced it. Point every
    # declared artifact at the expanded copy so collection works from the repo alone.
    events = [json.loads(line) for line in main.read_text().splitlines()]
    for event in events:
        if event.get('type') != 'tool_execution_end' or event.get('toolName') != 'subagent':
            continue
        for row in ((event.get('result') or {}).get('details') or {}).get('results') or []:
            declared = row.get('artifactPaths')
            if not isinstance(declared, dict):
                continue
            for field in ('metadataPath', 'transcriptPath'):
                if isinstance(declared.get(field), str):
                    declared[field] = str(evidence / Path(declared[field]).name)
    main.write_text('\n'.join(json.dumps(event) for event in events) + '\n')
    return main, evidence, archived_sha


class NativeBenchTest(unittest.TestCase):
    def test_native_async_status_observation_is_not_launch(self):
        from native_results import collect_bundle
        fixture = BENCH / 'fixtures/native-async-status'
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            main = fixture / 'main.jsonl'
            bundle = Path(directory) / 'bundle'
            self.assertTrue(collect_bundle(main, fixture, bundle))
            events = [json.loads(line) for line in main.read_text().splitlines()]
            rows, problems, launches, _ = children(events, main=main, bundle=bundle)
            keyed, keyed_problems, keyed_launches, rejected = children_with_keys(events, main=main, bundle=bundle)
            self.assertEqual(children(events, main=main, bundle=bundle),
                             ([child for _, child in keyed], keyed_problems, keyed_launches, rejected))
            self.assertTrue(all(key[0] == 'run-index' for key, _ in keyed))
            self.assertEqual(problems, [])
            self.assertEqual(launches, 1)
            self.assertEqual(len(rows), 1)
            status_index = next(i for i, e in enumerate(events) if e.get('type') == 'tool_execution_start')
            for label, change, expected in (('unknown', {'action': 'unknown'}, 'unsupported subagent action'), ('resume', {'action': 'resume'}, 'unsupported subagent action'), ('wrong-id', {'action': 'status', 'id': 'wrong'}, 'conflicting status observation')):
                altered = deepcopy(events)
                altered[status_index]['args'].update(change)
                _, faults, _, _ = children(altered)
                self.assertIn(expected, faults, label)
            altered = deepcopy(events)
            altered[status_index]['toolCallId'] = 'wrong-call'
            _, faults, _, _ = children(altered)
            self.assertIn('tool call has no terminal result', faults)
            altered = deepcopy(events)
            status_end = next(e for e in altered if e.get('type') == 'tool_execution_end' and (e.get('result') or {}).get('details', {}).get('lifecycleStatus'))
            status_end['result']['details']['toolCallId'] = 'wrong-launch-call'
            _, faults, _, _ = children(altered)
            self.assertIn('conflicting status observation', faults)
            _, faults, _, _ = children(events)
            self.assertIn('nonterminal/asynchronous subagent result', faults)

    def test_native_async_notification_terminal_artifacts(self):
        from native_results import collect_bundle
        fixture = BENCH / 'fixtures/native-async-notify'
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            bundle = Path(directory) / 'bundle'
            main = fixture / 'main.jsonl'
            self.assertTrue(collect_bundle(main, fixture, bundle))
            rows, problems, launches, _ = children([json.loads(line) for line in main.read_text().splitlines()], main=main, bundle=bundle)
            self.assertEqual(problems, [])
            self.assertEqual(launches, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['model'], 'tcuni/gpt-6.1-terra:high')

    def test_native_async_notification_faults_fail_closed(self):
        from native_results import collect_bundle
        fixture = BENCH / 'fixtures/native-async-notify'
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            source = root / 'source'
            shutil.copytree(fixture, source)
            events = [json.loads(line) for line in (source / 'main.jsonl').read_text().splitlines()]
            def main(name, rows):
                path = root / (name + '.jsonl')
                path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
                return path
            bad = deepcopy(events)
            bad[1]['message']['details']['runs'][0]['runId'] = 'wrong-run'
            with self.assertRaises(ValueError):
                collect_bundle(main('wrong', bad), source, root / 'wrong-bundle')
            bad = deepcopy(events)
            bad[1]['message']['details']['runs'][0]['status'] = 'running'
            with self.assertRaises(ValueError):
                collect_bundle(main('unfinished', bad), source, root / 'unfinished-bundle')
            duplicate = events + [deepcopy(events[1])]
            duplicate_main = main('duplicate', duplicate)
            bundle = root / 'duplicate-bundle'
            self.assertTrue(collect_bundle(duplicate_main, source, bundle))
            rows, problems, _, _ = children(duplicate, main=duplicate_main, bundle=bundle)
            self.assertEqual(problems, [])
            self.assertEqual(len(rows), 1)
            status = next(bundle.glob('*_status.json'))
            status.write_text(status.read_text() + ' ')
            _, problems, _, _ = children(duplicate, main=duplicate_main, bundle=bundle)
            self.assertTrue(any('invalid native terminal evidence' in p for p in problems))
            (source / 'status.json').unlink()
            with self.assertRaises(OSError):
                collect_bundle(main('no-status', events), source, root / 'no-status-bundle')
            status_data = json.loads((fixture / 'status.json').read_text())
            status_data['steps'][0]['model'] = 'tcuni/gpt-6-luna'
            (source / 'status.json').write_text(json.dumps(status_data))
            with self.assertRaisesRegex(ValueError, 'model mismatch'):
                collect_bundle(main('bad-model', events), source, root / 'bad-model-bundle')
            status_data['steps'][0]['model'] = 'tcuni/gpt-6.1-terra'
            status_data['steps'][0]['exitCode'] = 1
            (source / 'status.json').write_text(json.dumps(status_data))
            with self.assertRaisesRegex(ValueError, 'conflicting async notification status'):
                collect_bundle(main('bad-exit', events), source, root / 'bad-exit-bundle')

    def test_native_async_wait_terminal_artifacts(self):
        from native_results import collect_bundle
        fixture = BENCH / 'fixtures/native-async-wait'
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            bundle = Path(directory) / 'bundle'
            main = fixture / 'main.jsonl'
            self.assertTrue(collect_bundle(main, fixture, bundle))
            rows, problems, launches, _ = children([json.loads(line) for line in main.read_text().splitlines()], main=main, bundle=bundle)
            self.assertEqual(problems, [])
            self.assertEqual(launches, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['usage']['cacheRead'], 52480)
            self.assertEqual(rows[0]['model'], 'tcuni/gpt-6.1-terra:high')

    def test_native_async_wait_faults_fail_closed(self):
        from native_results import collect_bundle
        fixture = BENCH / 'fixtures/native-async-wait'
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            events = [json.loads(line) for line in (fixture / 'main.jsonl').read_text().splitlines()]
            def write_events(name, rows):
                path = root / (name + '.jsonl')
                path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
                return path
            wrong = deepcopy(events)
            wrong[-1]['result']['details']['completions'][0]['runId'] = 'wrong-run'
            with self.assertRaises(ValueError):
                collect_bundle(write_events('wrong', wrong), fixture, root / 'wrong-bundle')
            empty = deepcopy(events)
            empty[-1]['result']['details']['completions'][0]['results'] = []
            with self.assertRaises(ValueError):
                collect_bundle(write_events('empty', empty), fixture, root / 'empty-bundle')
            duplicate = events + [deepcopy(events[0])]
            dup_main = write_events('duplicate', duplicate)
            with self.assertRaises(ValueError):
                collect_bundle(dup_main, fixture, root / 'duplicate-bundle')
            no_terminal = write_events('missing', events[:1])
            self.assertFalse(collect_bundle(no_terminal, fixture, root / 'missing-bundle'))
            _, problems, _, _ = children(events[:1], main=no_terminal)
            self.assertIn('nonterminal/asynchronous subagent result', problems)
            for flag, value in (('exitCode', 1), ('detached', True), ('interrupted', True)):
                conflicting = deepcopy(events)
                conflicting[-1]['result']['details']['completions'][0]['results'][0][flag] = value
                conflict_main = write_events('conflict-' + flag, conflicting)
                conflict_bundle = root / ('conflict-' + flag + '-bundle')
                self.assertTrue(collect_bundle(conflict_main, fixture, conflict_bundle))
                _, problems, _, _ = children(conflicting, main=conflict_main, bundle=conflict_bundle)
                self.assertIn('failed child result', problems)
            main = write_events('good', events)
            bundle = root / 'good-bundle'
            self.assertTrue(collect_bundle(main, fixture, bundle))
            artifact = next(bundle.glob('*_transcript.jsonl'))
            original = artifact.read_text()
            artifact.write_text(original + '{}\n')
            _, problems, _, _ = children(events, main=main, bundle=bundle)
            self.assertTrue(any('invalid native terminal evidence' in p for p in problems))
            artifact.write_text(original[:-10])
            _, problems, _, _ = children(events, main=main, bundle=bundle)
            self.assertTrue(any('invalid native terminal evidence' in p for p in problems))

    def test_archived_detached_terminal_replay(self):
        self.assertTrue((FIXTURE / 'runs' / (FIXTURE_MAIN + '.gz')).is_file(), 'native replay fixture missing')
        from native_results import collect_bundle
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            archived, evidence, archived_sha = materialize_fixture(Path(directory) / 'fixture')
            self.assertEqual(archived_sha, FIXTURE_MAIN_SHA256, 'native replay fixture transcript changed')
            bundle = Path(directory) / 'bundle'
            collect_bundle(archived, evidence, bundle)
            self.assertTrue(check(archived, bundle=bundle)['valid'])
            rec, unknown = parse_run(archived.parent, archived.stem, 'actual', bundle=bundle)
            self.assertEqual(unknown, [])
            self.assertAlmostEqual(rec['total_cost'], 1.88898237, places=8)

            manifest_path = bundle / 'manifest.json'
            original = manifest_path.read_text()
            manifest = json.loads(original)
            self.assertEqual(len(manifest['children']), 2)
            detached = next(row for row in manifest['children'] if row['runId'].startswith('0669'))
            metadata_path = bundle / detached['files']['meta']['name']
            transcript_path = bundle / detached['files']['transcript']['name']
            original_meta = metadata_path.read_text()
            original_transcript = transcript_path.read_text()

            def seal(path, kind):
                detached['files'][kind]['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
                manifest_path.write_text(json.dumps(manifest))

            def rejected():
                self.assertFalse(check(archived, bundle=bundle)['valid'])
                self.assertIsNone(parse_run(archived.parent, archived.stem, 'actual', bundle=bundle)[0]['total_cost'])

            for label, mutate in (
                ('runId', lambda m: m.update(runId='wrong')),
                ('index', lambda m: m.update(index=1)),
                ('failed', lambda m: m.update(exitCode=1)),
                ('unknown model', lambda m: m.update(model='invalid/unknown')),
                ('invalid usage', lambda m: m['usage'].update(output=-1)),
                ('unfinished', lambda m: m.update(detached=True)),
                ('nested', lambda m: m.update(children=[{'usage': {}}])),
            ):
                with self.subTest(case=label):
                    metadata_path.write_text(original_meta)
                    manifest = json.loads(original)
                    detached = next(row for row in manifest['children'] if row['runId'].startswith('0669'))
                    meta = json.loads(original_meta)
                    mutate(meta)
                    metadata_path.write_text(json.dumps(meta))
                    seal(metadata_path, 'meta')
                    rejected()
            metadata_path.write_text(original_meta)
            manifest_path.write_text(original)
            with self.subTest(case='missing artifact'):
                metadata_path.rename(bundle / 'held-meta')
                rejected()
                (bundle / 'held-meta').rename(metadata_path)
            with self.subTest(case='tampered artifact'):
                metadata_path.write_text(original_meta + ' ')
                rejected()
                metadata_path.write_text(original_meta)
            with self.subTest(case='duplicate terminal'):
                manifest['children'].append(deepcopy(detached))
                manifest_path.write_text(json.dumps(manifest))
                rejected()
                manifest_path.write_text(original)
            with self.subTest(case='nested transcript'):
                transcript_path.write_text(original_transcript + json.dumps({'recordType': 'tool_start', 'runId': detached['runId'], 'childIndex': 0, 'toolName': 'subagent'}) + '\n')
                seal(transcript_path, 'transcript')
                rejected()
                transcript_path.write_text(original_transcript)
                manifest_path.write_text(original)

            with self.subTest(case='collection missing source'):
                source = Path(directory) / 'source'
                source.mkdir()
                with self.assertRaisesRegex(ValueError, 'missing child artifact'):
                    collect_bundle(archived, source, Path(directory) / 'missing-bundle')

            with self.subTest(case='CLI collection from declared paths'):
                process = subprocess.run([sys.executable, str(BENCH / 'native_results.py'), 'collect', str(archived), str(Path(directory) / 'cli-bundle')], capture_output=True, text=True)
                self.assertEqual(process.returncode, 0, process.stderr)

    def test_parallel_same_run_distinct_indices(self):
        from unittest.mock import patch
        terminals = {('parallel-run', n): child(index=n, runId='parallel-run') for n in (0, 1)}
        with patch('native_results._bundle', return_value=terminals):
            rows, problems, _, _ = children([tool('parallel', [child(index=0), child(index=1)], runId='parallel-run')], main='unused', bundle='unused')
        self.assertEqual((len(rows), problems), (2, []))

    def test_collector_rejects_unbound_child_identity_and_artifacts(self):
        from native_results import collect_bundle
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            path = root / 'T3-native-pds-1.jsonl'
            cases = [
                ('missing runId', {}, child()),
                ('empty runId', {'runId': ''}, child()),
                ('nonstring runId', {'runId': 12}, child()),
                ('whitespace runId', {'runId': '  '}, child()),
                ('conflicting runId', {'runId': 'parent'}, child(runId='different')),
                ('missing artifact refs', {'runId': 'parent'}, child()),
                ('empty artifact refs', {'runId': 'parent'}, child(artifactPaths={})),
                ('malformed artifact refs', {'runId': 'parent'}, child(artifactPaths={'metadataPath': 123, 'transcriptPath': []})),
            ]
            for label, options, row in cases:
                with self.subTest(case=label):
                    path.write_text(json.dumps(tool('single', [row], **options)) + '\n')
                    with self.assertRaises(ValueError):
                        collect_bundle(path, root, root / label.replace(' ', '-'))
            path.write_text('\n'.join(map(json.dumps, [{'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}, tool('single', [child()])])) + '\n')
            path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            path.with_suffix('.exit').write_text('0\n')
            self.assertTrue(check(path)['valid'])
            failed_cli = subprocess.run([sys.executable, str(BENCH / 'native_results.py'), 'collect', str(path), str(root / 'rejected-cli')], capture_output=True, text=True)
            self.assertEqual(failed_cli.returncode, 1)
            self.assertIn('runId', failed_cli.stderr)
            path.write_text(json.dumps(tool('single', [child(runId='child-only')])) + '\n')
            with self.assertRaisesRegex(ValueError, 'artifact'):
                collect_bundle(path, root, root / 'child-only')

    def test_model_key_gate_and_pricing_agree_on_suffix(self):
        from summarize import model_key
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            path = root / 'T3-native-pds-1.jsonl'
            path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            path.with_suffix('.exit').write_text('0\n')
            for model, accepted in ((MODEL, True), (MODEL + ':medium', True), (MODEL + ':bogus', False), ('invalid/unknown:medium', False)):
                with self.subTest(model=model):
                    path.write_text('\n'.join(map(json.dumps, [{'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}, tool('single', [child(model=model)], runId='parent')])) + '\n')
                    self.assertEqual(check(path)['valid'], accepted)
                    record, unknown = parse_run(root, path.stem, 'actual')
                    self.assertEqual(record['total_cost'] is not None, accepted)
                    self.assertEqual(bool(unknown), not accepted)
                    self.assertEqual(model_key(model) is not None, accepted)

    def test_nonworker_declared_artifacts_collect(self):
        from native_results import collect_bundle
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            run_id = 'scout-run'
            prefix = f'{run_id}_scout_0'
            meta = {'runId': run_id, 'agent': 'scout', 'exitCode': 0, 'model': MODEL, 'usage': child()['usage']}
            (source / (prefix + '_meta.json')).write_text(json.dumps(meta))
            transcript = {'recordType': 'message', 'runId': run_id, 'childIndex': 0, 'agent': 'scout', 'message': {'role': 'assistant', 'provider': 'tcuni', 'model': 'gpt-6-luna', 'stopReason': 'stop', 'usage': child()['usage']}}
            (source / (prefix + '_transcript.jsonl')).write_text(json.dumps(transcript) + '\n')
            row = child(agent='scout', exitCode=-2, detached=True, usage={'input': 50, 'output': 5, 'cacheRead': 0, 'cacheWrite': 0}, artifactPaths={'metadataPath': str(source / (prefix + '_meta.json')), 'transcriptPath': str(source / (prefix + '_transcript.jsonl'))})
            path = root / 'T3-native-pds-1.jsonl'
            path.write_text('\n'.join(map(json.dumps, [{'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}, tool('single', [row], runId=run_id), {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE, 'content': [{'type': 'text', 'text': 'supervisor reply'}]}}, tool('management', [], toolName='bg_wait')])) + '\n')
            path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            path.with_suffix('.exit').write_text('0\n')
            bundle = root / 'evidence'
            self.assertTrue(collect_bundle(path, source, bundle))
            self.assertTrue(check(path, bundle=bundle)['valid'])
            record, unknown = parse_run(root, path.stem, 'actual', bundle=bundle)
            self.assertEqual(unknown, [])
            self.assertEqual(record['children'], 1)
            self.assertAlmostEqual(record['child_cost'], (100 * .1 + 10 * .5) / 1e6)
            self.assertFalse(check(path)['valid'])
            with self.subTest(case='parent agent differs from artifacts'):
                original_main = path.read_text()
                lines = [json.loads(line) for line in original_main.splitlines()]
                lines[1]['result']['details']['results'][0]['agent'] = 'worker'
                path.write_text('\n'.join(map(json.dumps, lines)) + '\n')
                with self.assertRaisesRegex(ValueError, 'agent'):
                    collect_bundle(path, source, root / 'wrong-parent-agent')
                path.write_text(original_main)
            with self.subTest(case='artifact filename agent differs from parent'):
                lines = [json.loads(line) for line in path.read_text().splitlines()]
                lines[1]['result']['details']['results'][0]['artifactPaths']['metadataPath'] = str(source / (run_id + '_worker_0_meta.json'))
                path.write_text('\n'.join(map(json.dumps, lines)) + '\n')
                with self.assertRaisesRegex(ValueError, 'agent|unbound'):
                    collect_bundle(path, source, root / 'wrong-filename-agent')
                path.write_text(original_main)
            with self.subTest(case='metadata agent differs from parent'):
                path.write_text(original_main)
                (source / (prefix + '_meta.json')).write_text(json.dumps({**meta, 'agent': 'worker'}))
                (source / (prefix + '_transcript.jsonl')).write_text(json.dumps({**transcript, 'agent': 'worker'}) + '\n')
                with self.assertRaisesRegex(ValueError, 'agent'):
                    collect_bundle(path, source, root / 'wrong-metadata-agent')
                (source / (prefix + '_meta.json')).write_text(json.dumps(meta))
                (source / (prefix + '_transcript.jsonl')).write_text(json.dumps(transcript) + '\n')
            with self.subTest(case='transcript agent differs from parent'):
                path.write_text(original_main)
                (source / (prefix + '_transcript.jsonl')).write_text(json.dumps({**transcript, 'agent': 'worker'}) + '\n')
                with self.assertRaisesRegex(ValueError, 'agent'):
                    collect_bundle(path, source, root / 'wrong-transcript-agent')
                (source / (prefix + '_transcript.jsonl')).write_text(json.dumps(transcript) + '\n')
            with self.subTest(case='child level runId without parent runId'):
                path.write_text(original_main)
                lines = [json.loads(line) for line in path.read_text().splitlines()]
                lines[1]['result']['details'].pop('runId')
                lines[1]['result']['details']['results'][0]['runId'] = run_id
                path.write_text('\n'.join(map(json.dumps, lines)) + '\n')
                child_bundle = root / 'child-run-evidence'
                self.assertTrue(collect_bundle(path, source, child_bundle))
                self.assertTrue(check(path, bundle=child_bundle)['valid'])
                self.assertAlmostEqual(parse_run(root, path.stem, 'actual', bundle=child_bundle)[0]['child_cost'], (100 * .1 + 10 * .5) / 1e6)
            with self.subTest(case='assistant nested toolCall'):
                transcript['message']['content'] = [{'type': 'toolCall', 'name': 'subagent'}]
                (source / (prefix + '_transcript.jsonl')).write_text(json.dumps(transcript) + '\n')
                with self.assertRaisesRegex(ValueError, 'nested child usage'):
                    collect_bundle(path, source, root / 'nested-evidence')

    def test_terminal_does_not_erase_failed_nested_or_invalid_partial(self):
        from unittest.mock import patch
        terminal = {('run', 0): child(runId='run', index=0)}
        for changes, expected in (
            ({'agent': 'other'}, 'conflicting child agent'),
            ({'exitCode': 1}, 'failed child result'),
            ({'children': [{'id': 'nested'}]}, 'nested child usage cannot be fully priced'),
            ({'usage': {}}, 'child usage missing or malformed'),
        ):
            with self.subTest(changes=changes), patch('native_results._bundle', return_value=terminal):
                _, problems, _, _ = children([tool('single', [child(**changes)], runId='run')], main='unused', bundle='unused')
                self.assertIn(expected, problems)

    def test_child_pricing_and_dedup_in_single_parallel_chain(self):
        events = [tool('single', [child()], runId='one'),
                  tool('parallel', [child(index=0), child(index=1)], runId='two'),
                  tool('chain', [child(index=0)], runId='three')]
        rows, problems, launches, rejected = children(events)
        self.assertEqual((len(rows), problems, launches, rejected), (4, [], 3, 0))
        events.append(tool('single', [child()], runId='one'))
        self.assertEqual(len(children(events)[0]), 4)

        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            (runs / (rid + '.jsonl')).write_text(''.join(json.dumps(e) + '\n' for e in [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}, *events]))
            (runs / (rid + '.eval.json')).write_text(json.dumps({'pass': True}))
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            self.assertTrue(check(runs / (rid + '.jsonl'))['valid'])
            rec, unpriced = parse_run(runs, rid, 'actual')
            self.assertEqual((rec['delegates'], rec['children'], unpriced), (4, 4, []))
            self.assertAlmostEqual(rec['child_cost'], 4 * (100 * .1 + 10 * .5) / 1e6)

    def test_resume_same_session_is_new_spend_repeated_run_is_not(self):
        first = child(sessionFile='/same/session.jsonl')
        second = child(sessionFile='/same/session.jsonl', usage={**first['usage'], 'output': 30})
        events = [tool('single', [first], runId='initial'),
                  tool('single', [second], runId='resume'),
                  tool('single', [first], runId='initial')]
        rows, problems, launches, rejected = children(events)
        self.assertEqual((len(rows), problems, launches, rejected), (2, [], 3, 0))
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            (runs / (rid + '.jsonl')).write_text('\n'.join(json.dumps(e) for e in [{'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}, *events]) + '\n')
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            rec, unknown = parse_run(runs, rid, 'actual')
            self.assertEqual(unknown, [])
            self.assertEqual(rec['children'], 2)
            self.assertAlmostEqual(rec['child_cost'], (200 * .1 + 40 * .5) / 1e6)

    def test_nested_spend_requires_proof_even_with_parent_usage(self):
        nested_result = {'role': 'toolResult', 'toolName': 'subagent', 'details': {'mode': 'single', 'results': [child(model=MODEL)]}}
        nested_call = {'role': 'assistant', 'content': [{'type': 'toolCall', 'name': 'subagent'}]}
        cases = [child(children=[{'id': 'nested', 'totalCost': {'costUsd': 0.001}}]),
                 child(children=[{'id': 'nested'}]),
                 child(messages=[nested_result]), child(messages=[nested_call])]
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            for nested in cases:
                (runs / (rid + '.jsonl')).write_text('\n'.join(json.dumps(e) for e in [
                    {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}},
                    tool('single', [nested], runId='parent')]) + '\n')
                self.assertIn('nested child usage cannot be fully priced', ' '.join(check(runs / (rid + '.jsonl'))['reasons']))
                rec, _ = parse_run(runs, rid, 'actual')
                self.assertIsNone(rec['child_cost'])
                self.assertIsNone(rec['total_cost'])

            (runs / (rid + '.jsonl')).write_text('\n'.join(json.dumps(e) for e in [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}},
                tool('single', [child(usage={**child()['usage'], 'cost': 0.0001})], runId='parent', totalCost={'costUsd': 0.001})]) + '\n')
            self.assertIn('nested child usage cannot be fully priced', ' '.join(check(runs / (rid + '.jsonl'))['reasons']))
            self.assertIsNone(parse_run(runs, rid, 'actual')[0]['total_cost'])

    def test_missing_model_usage_errors_and_async_are_invalid(self):
        cases = [(tool('single', [child(model=None)]), 'child model missing'),
                 (tool('parallel', [child(usage={})]), 'child usage missing or malformed'),
                 (tool('single', [child(exitCode=1, error='API error (503)')]), 'failed child result'),
                 (tool('single', [], asyncId='pending'), 'nonterminal/asynchronous subagent result'),
                 (tool('single', [], isError=True), 'subagent tool returned isError'),
                 (tool('chain', [child()], isError=True), 'subagent tool returned isError'),
                 (tool('single', [child()], toolName='bg_wait', completions=[{'runId': 'pending', 'state': 'running'}]), 'failed or nonterminal async completion'),
                 (tool('single', []), 'launched subagent has no terminal child results'),
                 (tool('parallel', []), 'launched subagent has no terminal child results'),
                 (tool('chain', []), 'launched subagent has no terminal child results')]
        # Pi puts isError beside details, not inside it.
        for event, _ in cases:
            if 'isError' in event['result']['details']:
                event['result']['isError'] = event['result']['details'].pop('isError')
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            for number, (event, expected) in enumerate(cases):
                path = Path(directory) / f'case{number}.jsonl'
                path.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n' + json.dumps(event) + '\n')
                path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native'}}))
                path.with_suffix('.exit').write_text('0\n')
                self.assertIn(expected, ' '.join(check(path)['reasons']), event)
            pending = Path(directory) / 'pending.jsonl'
            pending.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n' + json.dumps({'type': 'tool_execution_start', 'toolName': 'subagent', 'toolCallId': 'call-1'}) + '\n')
            pending.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native'}}))
            pending.with_suffix('.exit').write_text('0\n')
            self.assertIn('tool call has no terminal result', ' '.join(check(pending)['reasons']))
            (pending.with_suffix('.meta.json')).write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            rec, _ = parse_run(Path(directory), 'pending', 'actual')
            self.assertIsNone(rec['child_cost'])
            self.assertIsNone(rec['total_cost'])
            bad_root = Path(directory) / 'bad-root.jsonl'
            bad_root.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': {}}}) + '\n')
            bad_root.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native'}}))
            bad_root.with_suffix('.exit').write_text('0\n')
            self.assertIn('missing Root usage', ' '.join(check(bad_root)['reasons']))

    def test_rejected_duplicate_call_is_counted_not_a_billing_gap(self):
        rejected = {'type': 'tool_execution_end', 'toolName': 'subagent', 'toolCallId': 'call-rejected',
                    'isError': True,
                    'result': {'content': [{'type': 'text', 'text': 'Rejected: a subagent call is already in progress. Issue exactly ONE subagent call per turn.'}],
                               'details': {}}}
        lookalike = {'type': 'tool_execution_end', 'toolName': 'subagent', 'toolCallId': 'call-lookalike',
                     'result': {'content': [], 'details': {'mode': 'single', 'results': []}}}
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            (runs / (rid + '.jsonl')).write_text('\n'.join(json.dumps(e) for e in [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}},
                tool('single', [child()], runId='real'), rejected]) + '\n')
            (runs / (rid + '.eval.json')).write_text(json.dumps({'pass': True}))
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            self.assertTrue(check(runs / (rid + '.jsonl'))['valid'])
            rows, problems, launches, rejected_duplicates = children(
                [json.loads(line) for line in (runs / (rid + '.jsonl')).read_text().splitlines()
                 if json.loads(line).get('type') == 'tool_execution_end'])
            self.assertEqual((problems, launches, rejected_duplicates), ([], 1, 1))
            rec, unknown = parse_run(runs, rid, 'actual')
            self.assertEqual(unknown, [])
            self.assertIsNotNone(rec['total_cost'])
            self.assertEqual(rec['rejected_duplicates'], 1)
            self.assertEqual((rec['delegates'], rec['children']), (1, 1))
            expected_child = (100 * .1 + 10 * .5) / 1e6
            for weight, expected_root in [('actual', (10 * .3 + 2 * 1.2) / 1e6),
                                          ('opus', (10 * 5 + 2 * 25) / 1e6)]:
                with self.subTest(weight=weight):
                    priced, unpriced = parse_run(runs, rid, weight)
                    self.assertEqual(unpriced, [])
                    self.assertAlmostEqual(priced['root_cost'], expected_root)
                    self.assertAlmostEqual(priced['child_cost'], expected_child)
                    self.assertAlmostEqual(priced['total_cost'], expected_root + expected_child)
            (runs / (rid + '.jsonl')).write_text('\n'.join(json.dumps(e) for e in [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}, lookalike]) + '\n')
            self.assertIn('launched subagent has no terminal child results',
                          ' '.join(check(runs / (rid + '.jsonl'))['reasons']))

    def test_duplicate_rejection_requires_exact_transport_evidence(self):
        rejected = {'type': 'tool_execution_end', 'toolName': 'subagent',
                    'isError': True,
                    'result': {'content': [{'type': 'text', 'text':
                        'Rejected: a subagent call is already in progress. Issue exactly ONE subagent call per turn.'}],
                               'details': {}}}
        healthy = tool('single', [child()], runId='real')
        self.assertEqual(children([healthy, rejected]), ([child()], [], 1, 1))
        self.assertEqual(children([healthy, tool('management', [])]), ([child()], [], 1, 0))
        cases = []
        for value in (None, False, 1):
            event = deepcopy(rejected)
            event['isError'] = value
            cases.append((f'isError={value!r}', event))
        event = deepcopy(rejected)
        del event['isError']
        event['result']['isError'] = True
        cases.append(('result-level error only', event))
        event = deepcopy(rejected)
        event['result']['content'] = [{'type': 'text', 'text': 'unrelated failure'}]
        cases.append(('missing marker', event))
        for key, values in [('runId', ('started', '', None)),
                            ('results', ({}, None, False, 0, '', [])),
                            ('asyncId', ('pending', '', None, False))]:
            for value in values:
                event = deepcopy(rejected)
                event['result']['details'][key] = value
                cases.append((f'{key}={value!r}', event))
        for value in (None, False, [], '', ['invalid'], 'invalid', 42):
            event = deepcopy(rejected)
            event['result']['details'] = value
            cases.append((f'details={value!r}', event))
        event = deepcopy(rejected)
        del event['result']['details']
        cases.append(('missing details', event))
        for error in (True, False, None):
            for mode in (None, '', 'unknown', 'single'):
                event = deepcopy(rejected)
                event['isError'] = error
                event['result']['details'] = {'results': []}
                if mode is not None:
                    event['result']['details']['mode'] = mode
                cases.append((f'empty results error={error!r} mode={mode!r}', event))
        event = deepcopy(rejected)
        del event['isError']
        event['result']['details'] = {'results': []}
        cases.append(('empty results missing error and mode', event))
        for name, event in cases:
            with self.subTest(name=name):
                rows, problems, launches, rejected_count = children([healthy, event])
                self.assertEqual(rows, [child()])
                details = event['result'].get('details')
                expected = ('launched subagent has no terminal child results'
                            if isinstance(details, dict) and details.get('results') == []
                            else 'subagent result has no child results array')
                self.assertIn(expected, problems)
                self.assertEqual((launches, rejected_count), (1, 0))

    def test_unpriced_child_never_gets_partial_total(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            (runs / (rid + '.jsonl')).write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n' + json.dumps(tool('single', [child(model='unknown/model')], runId='bad')) + '\n')
            (runs / (rid + '.eval.json')).write_text(json.dumps({'pass': False}))
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            rec, unknown = parse_run(runs, rid, 'actual')
            self.assertEqual(unknown, ['unknown/model'])
            self.assertIsNone(rec['child_cost'])
            self.assertIsNone(rec['total_cost'])
            (runs / (rid + '.jsonl')).write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n' + json.dumps(tool('single', [child(usage={'input': 3})], runId='bad')) + '\n')
            rec, unknown = parse_run(runs, rid, 'actual')
            self.assertEqual(unknown, [])
            self.assertIsNone(rec['child_cost'])
            self.assertIsNone(rec['total_cost'])
            (runs / (rid + '.jsonl')).write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': {**ROOT_USAGE, 'output': 'bad'}}}) + '\n')
            rec, _ = parse_run(runs, rid, 'actual')
            self.assertIsNone(rec['root_cost'])
            self.assertIsNone(rec['total_cost'])

    def test_cli_attempt_spend_includes_invalid_and_excludes_unknown_totals(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory) / 'runs'
            runs.mkdir()

            def put(rep, mode, root_usage, event, evaluated=True):
                rid = f'T3-{mode}-pds-{rep}'
                (runs / (rid + '.jsonl')).write_text('\n'.join(json.dumps(x) for x in [
                    {'type': 'message_end', 'message': {'role': 'assistant', 'usage': root_usage}}, event]) + '\n')
                (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': mode, 'rootModel': ROOT_MODEL}}))
                (runs / (rid + '.exit')).write_text('0\n')
                if evaluated:
                    (runs / (rid + '.eval.json')).write_text(json.dumps({'pass': True}))
                return rid

            good = put(1, 'native', ROOT_USAGE, tool('single', [child()], runId='good'))
            invalid = put(2, 'native', ROOT_USAGE, tool('single', [child(exitCode=1)], runId='failed'))
            output = runs.parent / 'summary.json'

            def summary():
                proc = subprocess.run([sys.executable, '-B', str(BENCH / 'summarize.py'), str(runs), '--weight', 'actual', '--json', str(output)], capture_output=True, text=True)
                return proc, json.loads(output.read_text())

            proc, data = summary()
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual([x['id'] for x in data['runs']], [good])
            self.assertIsNone(data['aggregates']['native-pds']['mechanism']['refused'])
            self.assertIn('refused=NA', proc.stdout)
            self.assertEqual(data['invalid'][0]['id'], invalid)
            self.assertEqual(len(data['attempt_spend']), 2)
            self.assertAlmostEqual(data['attempt_spend_total'], sum(x['cost'] for x in data['attempt_spend']))

            missing = put(3, 'native', ROOT_USAGE, tool('single', [child()], runId='missing'), evaluated=False)
            proc, data = summary()
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(missing, data['incomplete'])
            self.assertIsNone(data['attempt_spend_total'])

            unknown = put(4, 'native', ROOT_USAGE, tool('single', [child(model='unknown/model')], runId='unknown'))
            proc, data = summary()
            self.assertEqual(proc.returncode, 1)
            self.assertIn('UNPRICED child model', proc.stdout)
            self.assertIsNone(data['attempt_spend_total'])
            self.assertIsNone(next(x['cost'] for x in data['attempt_spend'] if x['id'] == unknown))

            bad_root = put(5, 'native', {**ROOT_USAGE, 'input': 'bad'}, tool('single', [child()], runId='bad-root'))
            proc, data = summary()
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIsNone(next(x['cost'] for x in data['attempt_spend'] if x['id'] == bad_root))

    def test_lite_child_missing_or_unknown_usage_never_claims_complete_spend(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-lite-pds-1'
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'lite', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            (runs / (rid + '.eval.json')).write_text(json.dumps({'pass': True}))
            for details, unknown_model in [({'model': MODEL, 'status': 'completed'}, False),
                                           ({'model': MODEL, 'status': 'completed', 'usage': {'input': 'bad', 'output': 1, 'cacheRead': 0, 'cacheWrite': 0}}, False),
                                           ({'model': 'unknown/model', 'status': 'completed', 'usage': ROOT_USAGE}, True)]:
                event = {'type': 'tool_execution_end', 'toolName': 'delegate', 'result': {'content': [], 'details': details}}
                (runs / (rid + '.jsonl')).write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n' + json.dumps(event) + '\n')
                rec, unknown = parse_run(runs, rid, 'actual')
                self.assertIsNone(rec['child_cost'])
                self.assertIsNone(rec['total_cost'])
                self.assertEqual(bool(unknown), unknown_model)

    def test_root_usage_missing_in_any_mode_never_claims_complete_cost(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-direct-pds-1'
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'direct', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            for messages in ([], [{'type': 'message_end', 'message': {'role': 'assistant', 'usage': {}}}]):
                (runs / (rid + '.jsonl')).write_text(''.join(json.dumps(message) + '\n' for message in messages))
                rec, _ = parse_run(runs, rid, 'actual')
                self.assertIsNone(rec['root_cost'])
                self.assertIsNone(rec['total_cost'])
            rid = 'T3-lite-pds-1'
            (runs / (rid + '.meta.json')).write_text(json.dumps({'arm': {'mode': 'lite', 'rootModel': ROOT_MODEL}}))
            (runs / (rid + '.exit')).write_text('0\n')
            (runs / (rid + '.jsonl')).write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': {'input': 3}}}) + '\n')
            self.assertIsNone(parse_run(runs, rid, 'actual')[0]['total_cost'])

    def test_missing_or_invalid_metadata_cannot_hide_native_spend(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            path = runs / (rid + '.jsonl')
            path.write_text('\n'.join(json.dumps(e) for e in [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}},
                tool('single', [child()], runId='metadata-check')]) + '\n')
            path.with_suffix('.eval.json').write_text(json.dumps({'pass': True}))
            meta = path.with_suffix('.meta.json')
            meta.write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            path.with_suffix('.exit').write_text('0\n')
            self.assertTrue(check(path)['valid'])
            self.assertIsNotNone(parse_run(runs, rid, 'opus')[0]['total_cost'])
            for broken in (None, '{', '[]', '{}', '{"arm": []}', '{"arm": {"mode": "native"}}', '{"arm": {"mode": "native", "rootModel": []}}'):
                if broken is None:
                    meta.unlink()
                else:
                    meta.write_text(broken)
                self.assertIn('missing or invalid arm metadata', ' '.join(check(path)['reasons']))
                rec, _ = parse_run(runs, rid, 'opus')
                self.assertIsNone(rec['child_cost'])
                self.assertIsNone(rec['total_cost'])
                self.assertIsNone(parse_run(runs, rid, 'actual')[0]['total_cost'])

    def test_runcheck_rejects_non_utf8_transcript_with_reason(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            path = Path(directory) / 'T3-native-pds-1.jsonl'
            path.write_bytes(b'\xff\n')
            path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            path.with_suffix('.exit').write_text('0\n')
            result = check(path)
            self.assertFalse(result['valid'])
            self.assertIn('file unreadable', ' '.join(result['reasons']))
            self.assertIn('utf-8', ' '.join(result['reasons']))
            done = subprocess.run([sys.executable, '-B', str(BENCH / 'runcheck.py'), str(path)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertEqual(json.loads(done.stdout), result)

    def test_unreadable_transcript_never_claims_complete_cost(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            for mode in ('direct', 'lite', 'native'):
                path = runs / f'T3-{mode}-pds-1.jsonl'
                path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': mode, 'rootModel': ROOT_MODEL}}))
                path.with_suffix('.exit').write_text('0\n')
                path.with_suffix('.eval.json').write_text(json.dumps({'pass': True}))
                for fault in ('non-UTF8', 'unreadable'):
                    with self.subTest(mode=mode, fault=fault):
                        if fault == 'non-UTF8':
                            path.write_bytes(b'\xff\n')
                        else:
                            path.unlink()
                            path.mkdir()
                        rec, unknown = parse_run(runs, path.stem, 'actual')
                        self.assertEqual(unknown, [])
                        self.assertIsNone(rec['total_cost'])
                        self.assertIsNone(rec['root_cost'])
                        self.assertEqual(rec['known_cost_lower_bound'], 0)

    def test_invalid_eval_does_not_invent_pass_or_zero_cost(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            path = runs / 'T3-native-pds-1.jsonl'
            path.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n')
            path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            path.with_suffix('.exit').write_text('0\n')
            evaluation = path.with_suffix('.eval.json')
            for body in (None, b'{', b'\xff', b'[]', b'null', b'"text"', b'1', b'true'):
                with self.subTest(eval=body):
                    if body is not None:
                        evaluation.write_bytes(body)
                    rec, unknown = parse_run(runs, path.stem, 'actual')
                    self.assertEqual(unknown, [])
                    self.assertIsNone(rec['passed'])
                    self.assertAlmostEqual(rec['total_cost'], 0.0000054)
                    self.assertAlmostEqual(rec['known_cost_lower_bound'], 0.0000054)
            evaluation.unlink()
            evaluation.mkdir()
            rec, unknown = parse_run(runs, path.stem, 'actual')
            self.assertIsNone(rec['passed'])
            self.assertAlmostEqual(rec['total_cost'], 0.0000054)

    def test_cli_mixed_corrupt_evidence_still_writes_summary(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)

            def put(rep, evaluation):
                path = runs / f'T3-{mode_name}-pds-{rep}.jsonl' if False else runs / f'T3-native-pds-{rep}.jsonl'
                path.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n')
                path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
                path.with_suffix('.exit').write_text('0\n')
                if evaluation is not None:
                    path.with_suffix('.eval.json').write_bytes(evaluation)
                return path

            bad_evals = [put(i, body) for i, body in enumerate((b'{', b'\xff', b'[]', b'null', b'"text"', b'1', b'true'), 1)]
            unreadable = put(8, None)
            unreadable.with_suffix('.eval.json').mkdir()
            bad_evals.append(unreadable)
            bad_transcript = put(97, b'{"pass": true}')
            bad_transcript.write_bytes(b'\xff\n')
            missing = put(98, None)
            good = put(99, b'{"pass": true}')
            output = runs / 'summary.json'
            done = subprocess.run([sys.executable, '-B', str(BENCH / 'summarize.py'), str(runs), '--weight', 'actual', '--json', str(output)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            data = json.loads(output.read_text())
            self.assertEqual([r['id'] for r in data['runs']], [good.stem])
            self.assertEqual(data['aggregates']['native-pds']['pass'], 1)
            self.assertEqual(data['aggregates']['native-pds']['runs'], 1)
            self.assertEqual(data['incomplete'], [missing.stem])
            self.assertIn(f'{missing.stem}: INCOMPLETE', done.stdout)
            invalid = {r['id']: r['reasons'] for r in data['invalid']}
            self.assertEqual(set(invalid), {p.stem for p in bad_evals} | {bad_transcript.stem})
            spend = {r['id']: r for r in data['attempt_spend']}
            for path in bad_evals:
                self.assertIn('invalid eval evidence', ' '.join(invalid[path.stem]))
                self.assertIn(f'{path.stem}: INVALID', done.stdout)
                self.assertFalse(spend[path.stem]['valid'])
                self.assertAlmostEqual(spend[path.stem]['cost'], 0.0000054)
                self.assertAlmostEqual(spend[path.stem]['known_cost_lower_bound'], 0.0000054)
            self.assertIn('utf-8', ' '.join(invalid[bad_transcript.stem]))
            self.assertIsNone(spend[bad_transcript.stem]['cost'])
            self.assertEqual(spend[bad_transcript.stem]['known_cost_lower_bound'], 0)
            self.assertIsNone(data['attempt_spend_total'])

    def test_frozen_summary_preserves_historical_invalid_eval(self):
        from native_results import collect_bundle
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            main, evidence, _ = materialize_fixture(Path(directory) / 'fixture')
            bundle = main.with_suffix('.native-evidence')
            self.assertTrue(collect_bundle(main, evidence, bundle))
            self.assertTrue(check(main, bundle=bundle)['valid'])
            evaluation = main.with_suffix('.eval.json')
            output = Path(directory) / 'summary.json'
            cases = [(b'{"pass": true, "valid": true}', None),
                     (b'{"pass": true, "valid": false}', 'historical eval.valid=false'),
                     (b'{', 'invalid eval evidence'),
                     (b'[]', 'expected JSON object'),
                     (b'\xff', 'utf-8')]
            for body, reason in cases:
                with self.subTest(eval=body):
                    evaluation.write_bytes(body)
                    done = subprocess.run([sys.executable, '-B', str(BENCH / 'summarize.py'), str(main.parent), '--weight', 'actual', '--json', str(output)], capture_output=True, text=True)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    data = json.loads(output.read_text())
                    if reason is None:
                        self.assertEqual([r['id'] for r in data['runs']], [main.stem])
                        self.assertEqual(data['invalid'], [])
                    else:
                        self.assertEqual(data['runs'], [])
                        self.assertEqual(data['invalid'][0]['id'], main.stem)
                        self.assertIn(reason, ' '.join(data['invalid'][0]['reasons']))
                        self.assertFalse(data['attempt_spend'][0]['valid'])
                    self.assertAlmostEqual(data['attempt_spend'][0]['cost'], 1.88898237, places=8)

    def test_truncation_and_nonzero_exit_leave_only_cost_lower_bound(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            for mode in ('direct', 'lite', 'native'):
                rid = f'T3-{mode}-pds-1'
                path = runs / (rid + '.jsonl')
                good = json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n'
                path.write_text(good)
                path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': mode, 'rootModel': ROOT_MODEL}}))
                path.with_suffix('.exit').write_text('0\n')
                path.with_suffix('.eval.json').write_text(json.dumps({'pass': True}))
                self.assertTrue(check(path)['valid'])
                full_cost = parse_run(runs, rid, 'opus')[0]['total_cost']
                self.assertGreater(full_cost, 0)
                for tail in ('{"type":"message_end","message":', '[]\n'):
                    path.write_text(good + tail)
                    self.assertIn('incomplete transcript', ' '.join(check(path)['reasons']))
                    rec, _ = parse_run(runs, rid, 'opus')
                    self.assertIsNone(rec['total_cost'])
                    self.assertEqual(rec['known_cost_lower_bound'], full_cost)
                path.write_text(good)
                path.with_suffix('.exit').write_text('124\n')
                self.assertIn('nonzero Pi exit', ' '.join(check(path)['reasons']))
                rec, _ = parse_run(runs, rid, 'opus')
                self.assertIsNone(rec['total_cost'])
                self.assertEqual(rec['known_cost_lower_bound'], full_cost)
            output = runs / 'summary.json'
            done = subprocess.run([sys.executable, '-B', str(BENCH / 'summarize.py'), str(runs), '--json', str(output)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            data = json.loads(output.read_text())
            self.assertIsNone(data['attempt_spend_total'])
            self.assertEqual(len(data['invalid']), 3)
            self.assertTrue(all(x['cost'] is None and x['known_cost_lower_bound'] > 0 for x in data['attempt_spend']))

    def test_missing_exit_cannot_certify_completed_cost(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            for mode in ('direct', 'lite', 'native'):
                rid = f'T3-{mode}-pds-1'
                path = runs / (rid + '.jsonl')
                path.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}}) + '\n')
                path.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': mode, 'rootModel': ROOT_MODEL}}))
                path.with_suffix('.eval.json').write_text(json.dumps({'pass': True}))
                path.with_suffix('.exit').write_text('0\n')
                self.assertTrue(check(path)['valid'])
                cost = parse_run(runs, rid, 'opus')[0]['total_cost']
                self.assertGreater(cost, 0)
                path.with_suffix('.exit').unlink()
                self.assertIn('missing Pi exit evidence', ' '.join(check(path)['reasons']))
                rec, _ = parse_run(runs, rid, 'opus')
                self.assertIsNone(rec['total_cost'])
                self.assertEqual(rec['known_cost_lower_bound'], cost)
            output = runs / 'summary.json'
            done = subprocess.run([sys.executable, '-B', str(BENCH / 'summarize.py'), str(runs), '--json', str(output)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            data = json.loads(output.read_text())
            self.assertEqual(data['runs'], [])
            self.assertIsNone(data['attempt_spend_total'])
            self.assertEqual(len(data['invalid']), 3)

    def test_launch_routes_and_rejects_unknown_mode(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            (root / 'bench/arms').mkdir(parents=True)
            (root / 'bench/tasks').mkdir()
            (root / 'bin').mkdir()
            home = root / 'home'
            (home / '.config/pi').mkdir(parents=True)
            (home / '.pi/agent').mkdir(parents=True)
            (home / '.config/pi/secrets.zsh').write_text('')
            (home / '.pi/agent/settings.json').write_text(json.dumps({'subagents': {'defaultModel': MODEL}}))
            (root / 'bench/run.sh').write_bytes((BENCH / 'run.sh').read_bytes())
            (root / 'bench/worktree-dirty.py').write_bytes((BENCH / 'worktree-dirty.py').read_bytes())
            (root / 'bench/temp_guard.py').write_bytes((BENCH / 'temp_guard.py').read_bytes())
            if (BENCH / 'native_tool_probe.js').exists():
                (root / 'bench/native_tool_probe.js').write_bytes((BENCH / 'native_tool_probe.js').read_bytes())
            isolated_script = (BENCH / 'run-body.sh').read_text().replace('$HOME/.config/pi/secrets.zsh', str(home / '.config/pi/secrets.zsh')).replace('$HOME/.pi/agent/settings.json', str(home / '.pi/agent/settings.json'))
            (root / 'bench/run-body.sh').write_text(isolated_script)
            (root / 'bench/tasks/T3.json').write_text(json.dumps({'id': 'T3', 'repo': 'x', 'target': 'a', 'parent': 'b', 'python': 'python3', 'prompt': 'T3.md', 'baseline': 'T3.json', 'tests': []}))
            (root / 'bench/tasks/T3.md').write_text('task')
            (root / 'bin/pi').write_text('#!/bin/sh\nif [ -n "${PI_MARKER:-}" ]; then printf called > "$PI_MARKER"; fi\ncase " $* " in *" --mode rpc "*) echo BENCH_NATIVE_TOOLS_AVAILABLE >&2; exit 0;; esac\ncase "$1" in --list-models) printf "cline/cline-pass deepseek-v4.1-flash\\ntcuni gpt-6-luna\\n";; --version) echo pi-test;; esac\n')
            (root / 'bin/pi').chmod(0o755)
            (root / 'bin/git').write_text('#!/bin/sh\ncase "$3" in rev-parse) echo testsha;; show) echo \'{"files":[]}\';; esac\n')
            (root / 'bin/git').chmod(0o755)
            (root / 'index.ts').write_text('')
            env = {**os.environ, 'PATH': str(root / 'bin') + ':' + os.environ['PATH'], 'TMPDIR': '/project/tmp',
                   'BENCH_OUT': str(root / 'out'), 'BENCH_DRY_RUN': '1', 'BENCH_SKIP_HEALTH': '1',
                   'PI_CODING_AGENT_DIR': str(home / '.pi/agent')}
            (root / 'out').mkdir()
            for arm in ('native-pds', 'lite-pds-head', 'direct-pds'):
                (root / f'bench/arms/{arm}.json').write_bytes((BENCH / f'arms/{arm}.json').read_bytes())
            for arm, expected in [('native-pds', 1), ('lite-pds-head', 2), ('direct-pds', 0)]:
                done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', arm, '1'], env=env, capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.count(' -e '), expected, done.stdout)
                self.assertIn('temp guard: ', done.stderr)
                self.assertIn('tempResource', (root / f'out/runs/T3-{arm}-1.meta.json').read_text())
            isolated = root / 'isolated-agent'
            isolated.mkdir()
            overrides = {'worker': {'model': 'tcuni/gpt-6-luna'}}
            scope = {'enforce': True, 'strict': True, 'allow': ['tcuni/gpt-6-luna']}
            (isolated / 'settings.json').write_text(json.dumps({'subagents': {'agentOverrides': overrides, 'defaultModel': 'tcuni/gpt-6-luna', 'modelScope': scope}}))
            isolated_env = {**env, 'PI_CODING_AGENT_DIR': str(isolated)}
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'native-pds', '2'], env=isolated_env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            meta = json.loads((root / 'out/runs/T3-native-pds-2.meta.json').read_text())
            self.assertEqual(meta['childOverrides'], overrides)
            self.assertEqual(meta['childDefaultModel'], 'tcuni/gpt-6-luna')
            self.assertEqual(meta['childModelScope'], scope)
            (isolated / 'models.json').write_text(json.dumps({
                'providers': {
                    'cline': {
                        'baseUrl': 'https://offline.invalid/v1',
                        'apiKey': 'offline-test-key',
                        'api': 'openai-completions',
                        'models': [{'id': 'cline-pass/deepseek-v4.1-flash'}],
                    }
                }
            }))
            marker = root / 'probe-environment.json'
            real_pi = shutil.which('pi')
            (root / 'bin/pi').write_text('#!/bin/bash\n'
                'if [[ " $* " == *" --mode rpc "* ]]; then\n'
                '  printf "{\\"child\\":\\"%s\\",\\"bridge\\":\\"%s\\",\\"agent\\":\\"%s\\",\\"tmp\\":\\"%s\\"}" "${PI_SUBAGENT_CHILD-unset}" "${PI_SUBAGENTS_HERDR_BRIDGE-unset}" "$PI_CODING_AGENT_DIR" "$TMPDIR" > "$PROBE_MARKER"\n'
                f'  exec {real_pi} "$@"\n'
                'fi\n'
                'case "$1" in --list-models) printf "cline/cline-pass deepseek-v4.1-flash\\ntcuni gpt-6-luna\\n";; --version) echo pi-test;; esac\n')
            injected = {**isolated_env, 'PI_SUBAGENT_CHILD': '1', 'PI_SUBAGENTS_HERDR_BRIDGE': '1', 'PROBE_MARKER': str(marker)}
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'native-pds', '4'], env=injected, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(marker.exists(), 'native tool preflight was not executed')
            observed = json.loads(marker.read_text())
            self.assertEqual(observed['child'], 'unset')
            self.assertEqual(observed['bridge'], 'unset')
            self.assertEqual(observed['agent'], str(isolated))
            self.assertTrue(Path(observed['tmp']).is_relative_to('/project/tmp'))
            self.assertIn('native tool preflight: available', done.stdout)
            (root / 'bench/prepare-clone.sh').write_text('#!/bin/bash\nmkdir -p "$2"\nprintf "BASE=test\\n"\n')
            (root / 'bench/prepare-clone.sh').chmod(0o755)
            (root / 'bin/pi').write_text('#!/bin/bash\n'
                'case " $* " in *" --mode rpc "*) '
                'case "$PROBE_FAULT" in missing) exit 0;; error) exit 9;; timeout) exit 124;; esac;; esac\n'
                'case "$1" in --list-models) printf "cline/cline-pass deepseek-v4.1-flash\\ntcuni gpt-6-luna\\n";; '
                '*) printf paid > "$PAID_MARKER";; esac\n')
            paid = root / 'paid-called'
            for fault in ('missing', 'error', 'timeout'):
                fault_env = {**injected, 'BENCH_DRY_RUN': '0', 'BENCH_SKIP_HEALTH': '0',
                             'PROBE_FAULT': fault, 'PAID_MARKER': str(paid)}
                done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'native-pds', '5'], env=fault_env, capture_output=True, text=True)
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertIn('native tool preflight failed', (root / 'out/STOP').read_text())
                self.assertFalse(paid.exists(), fault)
            bad_native = json.loads((root / 'bench/arms/native-pds.json').read_text())
            bad_native['env'] = {'PI_SUBAGENT_CHILD': '1'}
            (root / 'bench/arms/bad-native.json').write_text(json.dumps(bad_native))
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'bad-native', '1'], env=injected, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2)
            self.assertIn('arm cannot override native root isolation', done.stderr)
            bad_native['env'] = {'PI_CODING_AGENT_DIR': '/project/tmp/another-agent'}
            (root / 'bench/arms/bad-native.json').write_text(json.dumps(bad_native))
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'bad-native', '1'], env=injected, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2)
            self.assertIn('arm cannot override native root isolation', done.stderr)
            (isolated / 'settings.json').write_text('{invalid')
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'native-pds', '3'], env=isolated_env, capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)
            self.assertFalse((root / 'out/runs/T3-native-pds-3.meta.json').exists())
            (root / 'bench/arms/bad.json').write_text(json.dumps({'name': 'bad', 'mode': 'not-supported', 'rootModel': ROOT_MODEL, 'pluginRef': '', 'promptPrefix': ''}))
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'bad', '1'], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2)
            self.assertIn('unsupported arm mode', done.stderr)
            bad_env = json.loads((root / 'bench/arms/direct-pds.json').read_text())
            bad_env['env'] = {'TMPDIR': '/tmp'}
            (root / 'bench/arms/bad-env.json').write_text(json.dumps(bad_env))
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'bad-env', '1'], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2)
            self.assertIn('arm cannot override temp resource', done.stderr)
            unsafe = {**env, 'BENCH_OUT': '/tmp/ppo-guard-invalid-output', 'PI_MARKER': str(root / 'pi-called')}
            done = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'direct-pds', '1'],
                                  env=unsafe, capture_output=True, text=True)
            self.assertEqual(done.returncode, 3, done.stderr)
            self.assertIn('BLOCKED temp guard', done.stderr)
            self.assertFalse((root / 'pi-called').exists())

    def test_temp_guard_denies_tmp_and_child_writes_but_allows_external_temp(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            (root / 'bench').mkdir()
            (root / 'bench/run.sh').write_bytes((BENCH / 'run.sh').read_bytes())
            (root / 'bench/temp_guard.py').write_bytes((BENCH / 'temp_guard.py').read_bytes())
            (root / 'tmp-alias').symlink_to('/tmp', target_is_directory=True)
            (root / 'bench/run-body.sh').write_text('''#!/bin/bash
python3 -B - "$1" <<'PY'
import errno, json, os, pathlib, subprocess, sys
allowed = pathlib.Path(sys.argv[1]) / 'child-allowed'
allowed.write_text('ok')
assert allowed.read_text() == 'ok'
allowed.unlink()
probe = pathlib.Path('/tmp/ppo-denied-child-' + str(os.getpid()))
assert not probe.exists()
alias_probe = pathlib.Path(sys.argv[1]) / 'tmp-alias' / probe.name
try:
    alias_probe.write_text('forbidden')
except OSError as exc:
    assert exc.errno == errno.EACCES, exc
else:
    raise AssertionError('alias /tmp write succeeded')
assert not probe.exists()
try:
    probe.write_text('forbidden')
except OSError as exc:
    assert exc.errno == errno.EACCES, exc
else:
    raise AssertionError('/tmp child write succeeded')
assert not probe.exists()
for cmd in ([ 'python3', '-B', '-c', 'import pathlib,sys; pathlib.Path(sys.argv[1]).write_text("x")', str(probe) ],
            [ 'bash', '-c', 'echo x > "$1"', 'bash', str(probe) ]):
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode != 0 and not probe.exists(), result
    assert 'Permission denied' in result.stderr or 'PermissionError' in result.stderr, result
print(json.dumps({'resource': json.loads(os.environ['BENCH_TEMP_RESOURCE']), 'temp': os.environ['TMPDIR']}))
PY
''')
            env = {**os.environ, 'TMPDIR': '/project/tmp'}
            # An inherited marker must have no power to bypass policy setup.
            env['BENCH_TEMP_GUARD_READY'] = '1'
            result = subprocess.run(['bash', str(root / 'bench/run.sh'), str(root)], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            info = json.loads(result.stdout)
            self.assertEqual(info['resource']['backend'], 'landlock')
            self.assertGreaterEqual(info['resource']['abi'], 3)
            self.assertEqual(info['temp'], '/project/tmp')

    def test_failed_guard_blocks_before_pi_and_records_stop_not_retry(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            (root / 'bench').mkdir()
            (root / 'bench/run.sh').write_bytes((BENCH / 'run.sh').read_bytes())
            # Deliberately unavailable syscall, so no denied probe can be reached.
            broken = (BENCH / 'temp_guard.py').read_text().replace('SYS_CREATE, SYS_ADD, SYS_RESTRICT = 444, 445, 446',
                                                                   'SYS_CREATE, SYS_ADD, SYS_RESTRICT = 999999, 445, 446')
            (root / 'bench/temp_guard.py').write_text(broken)
            (root / 'bench/run-body.sh').write_text('#!/bin/bash\necho pi-would-run > "$BENCH_OUT/pi-called"\n')
            output = root / 'out'
            output.mkdir()
            env = {**os.environ, 'TMPDIR': '/project/tmp', 'BENCH_OUT': str(output), 'BENCH_MAX_ATTEMPTS': '3', 'BENCH_ATTEMPT': '1'}
            result = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'native-pds', '1'],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn('BLOCKED temp guard', result.stderr)
            self.assertIn('BLOCKED temp guard', (output / 'STOP').read_text())
            self.assertFalse((output / 'RETRY').exists())
            self.assertFalse((output / 'pi-called').exists())

    def test_public_guard_rejects_long_runtime_socket_path_before_body(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            (root / 'bench').mkdir()
            (root / 'bench/tasks').mkdir()
            runtime = Path('/public/scripts/tc-probe-design-v2/.venv/bin/python')
            if not runtime.is_file():
                self.skipTest('configured T1 Python runtime unavailable')
            (root / 'bench/tasks/T3.json').write_text(json.dumps({'python': str(runtime)}))
            (root / 'bench/run.sh').write_bytes((BENCH / 'run.sh').read_bytes())
            (root / 'bench/temp_guard.py').write_bytes((BENCH / 'temp_guard.py').read_bytes())
            (root / 'bench/run-body.sh').write_text('''#!/bin/bash
set -e
"$TEST_RUNTIME_PYTHON" -B - "$BENCH_OUT" <<'PY'
import errno, os, pathlib, sys
from multiprocessing import Manager
(pathlib.Path(sys.argv[1]) / 'body-entered').write_text('entered')
with Manager() as manager:
    assert manager.list([42])[0] == 42
denied = pathlib.Path('/tmp') / ('ppo-runtime-denied-' + str(os.getpid()))
try:
    denied.mkdir()
except OSError as error:
    assert error.errno == errno.EACCES, error
else:
    denied.rmdir()
    raise AssertionError('/tmp write was allowed')
(pathlib.Path(sys.argv[1]) / 'body-called').write_text('real socket and /tmp denial verified')
PY
''')
            prefix = 'ls-long-' + 'x' * (83 - len('/project/tmp/') - len('ls-long-') - 8)
            with tempfile.TemporaryDirectory(prefix=prefix, dir='/project/tmp') as long_temp:
                self.assertEqual(len(long_temp.encode()), 83)
                for label, temp, expected_exit in (('long', long_temp, 3), ('short', os.environ['TMPDIR'], 0)):
                    with self.subTest(label=label):
                        output = root / ('out-' + label)
                        output.mkdir()
                        env = {**os.environ, 'TMPDIR': temp, 'TMP': temp, 'TEMP': temp,
                               'PYTHONDONTWRITEBYTECODE': '1', 'BENCH_OUT': str(output),
                               'BENCH_MAX_ATTEMPTS': '3', 'BENCH_ATTEMPT': '1',
                               'TEST_RUNTIME_PYTHON': str(runtime)}
                        result = subprocess.run(['bash', str(root / 'bench/run.sh'), 'T3', 'native-pds', '1'],
                                                env=env, capture_output=True, text=True, timeout=10)
                        self.assertEqual(result.returncode, expected_exit,
                                         f'stderr={result.stderr} stdout={result.stdout} marker={(output / "body-called").exists()}')
                        self.assertEqual((output / 'body-entered').exists(), label == 'short')
                        self.assertEqual((output / 'body-called').exists(), label == 'short')
                        self.assertFalse((output / 'RETRY').exists())
                        if label == 'long':
                            self.assertIn('AF_UNIX', result.stderr)
                            self.assertIn('BLOCKED temp guard', (output / 'STOP').read_text())
                        else:
                            self.assertFalse((output / 'STOP').exists())

    def test_temp_guard_rejects_repo_local_and_tmp_alias_layout(self):
        from temp_guard import grant_directories, select_temp
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            with patch.dict(os.environ, {'TMPDIR': str(BENCH.parent / '.scratch')}):
                with self.assertRaises(ValueError):
                    select_temp()
            with patch.dict(os.environ, {'TMPDIR': '/tmp'}):
                with self.assertRaises(ValueError):
                    select_temp()
            alias = Path(directory) / 'alias'
            alias.symlink_to('/tmp', target_is_directory=True)
            with patch.dict(os.environ, {'TMPDIR': str(alias)}):
                with self.assertRaises(ValueError):
                    select_temp()
            with patch('temp_guard.Path.iterdir', return_value=iter([Path('/'), Path('/project')])):
                with self.assertRaises(ValueError):
                    grant_directories()
            real_samefile = os.path.samefile
            def root_bind_alias(left, right):
                if str(left) == '/project' and str(right) == '/':
                    return True
                return real_samefile(left, right)
            with patch('temp_guard.Path.iterdir', return_value=iter([Path('/project')])), \
                 patch('temp_guard.os.path.samefile', side_effect=root_bind_alias):
                with self.assertRaisesRegex(ValueError, 'unsafe bind alias'):
                    grant_directories()

    def test_temp_guard_rejects_bind_device_before_temp_creation(self):
        from temp_guard import select_temp
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory) / 'external'
            root.mkdir()
            parent = root / 'ppo-bench'
            parent.mkdir()
            selected = root / 'selected'
            selected.mkdir()
            forbidden_device = os.makedev(0, 63999)
            actual_device = root.stat().st_dev
            self.assertNotEqual(forbidden_device, actual_device)
            mountinfo = f'1 0 0:63999 / /tmp rw - tmpfs tmpfs rw\n'

            for fake_alias, requested in ((root, ''), (parent, ''), (selected, str(selected))):
                def device(path):
                    return forbidden_device if path == fake_alias or path == Path('/tmp') else path.stat().st_dev
                with self.subTest(alias=fake_alias), \
                     patch('temp_guard.TMP_ROOT', root), \
                     patch('temp_guard.Path.read_text', return_value=mountinfo), \
                     patch('temp_guard.filesystem_device', side_effect=device), \
                     patch('temp_guard.tempfile.mkdtemp') as create, \
                     patch.dict(os.environ, {'TMPDIR': requested}):
                    with self.assertRaisesRegex(ValueError, 'shares /tmp filesystem'):
                        select_temp()
                    create.assert_not_called()
            self.assertEqual(list(parent.iterdir()), [])

    def test_guard_mountinfo_collects_nested_tmp_devices_and_rejects_outside_alias(self):
        from temp_guard import forbidden_devices, parse_mountinfo
        from unittest.mock import patch
        dev = os.makedev(0, 63999)
        nested = os.makedev(0, 63001)
        text = (f'1 0 {os.major(dev)}:{os.minor(dev)} / /tmp rw - tmpfs tmpfs rw\n'
                '2 1 0:63001 / /tmp/nested\\040mount rw - tmpfs tmpfs rw\n')
        self.assertIn((Path('/tmp/nested mount'), nested), parse_mountinfo(text))
        with patch('temp_guard.Path.read_text', return_value=text), \
             patch('temp_guard.filesystem_device', side_effect=lambda p: dev if p == Path('/tmp') else p.stat().st_dev):
            self.assertEqual(forbidden_devices(reject_outside_aliases=True), {dev, nested})
        with patch('temp_guard.Path.read_text', return_value=text +
                   '3 0 0:63001 /nested /external-alias rw - tmpfs tmpfs rw\n'), \
             patch('temp_guard.filesystem_device', side_effect=lambda p: dev if p == Path('/tmp') else p.stat().st_dev):
            self.assertEqual(forbidden_devices(), {dev, nested})
            with self.assertRaisesRegex(ValueError, 'exposed outside /tmp'):
                forbidden_devices(reject_outside_aliases=True)

    def test_single_partition_unmounted_tmp_allows_root_and_blocks_bind_aliases(self):
        from temp_guard import forbidden_devices
        from unittest.mock import patch
        dev = Path('/').stat().st_dev
        maj_min = f'{os.major(dev)}:{os.minor(dev)}'
        clean = f'1 0 {maj_min} / / rw - ext4 /dev/root rw\n'
        with patch('temp_guard.Path.read_text', return_value=clean), \
             patch('temp_guard.filesystem_device', return_value=dev):
            self.assertEqual(forbidden_devices(reject_outside_aliases=True), set())
        for bind in (
            f'2 1 {maj_min} /tmp /outside-tmp rw - ext4 /dev/root rw\n',
            f'2 1 {maj_min} / /mnt/root-mirror rw - ext4 /dev/root rw\n',
        ):
            with patch('temp_guard.Path.read_text', return_value=clean + bind), \
                 patch('temp_guard.filesystem_device', return_value=dev):
                with self.assertRaisesRegex(ValueError, 'exposed outside /tmp'):
                    forbidden_devices(reject_outside_aliases=True)

    def test_guard_rejects_root_grant_on_nested_tmp_mount_device(self):
        from temp_guard import grant_directories
        from unittest.mock import patch
        dev = Path('/tmp').stat().st_dev
        text = (f'1 0 {os.major(dev)}:{os.minor(dev)} / /tmp rw - tmpfs tmpfs rw\n'
                '2 1 0:63001 / /tmp/nested rw - tmpfs tmpfs rw\n')
        def device(path):
            return os.makedev(0, 63001) if path == Path('/project') else path.stat().st_dev
        with patch('temp_guard.Path.read_text', return_value=text), \
             patch('temp_guard.Path.iterdir', return_value=iter([Path('/project')])), \
             patch('temp_guard.filesystem_device', side_effect=device):
            with self.assertRaisesRegex(ValueError, '/tmp filesystem root alias'):
                grant_directories()

    def test_guard_outside_alias_blocks_startup_but_records_safe_stop(self):
        from temp_guard import main
        from unittest.mock import patch
        dev = os.makedev(0, 63998)
        text = (f'1 0 {os.major(dev)}:{os.minor(dev)} / /tmp rw - tmpfs tmpfs rw\n'
                '2 1 0:63001 / /tmp/nested rw - tmpfs tmpfs rw\n'
                '3 0 0:63001 /nested /outside-alias rw - tmpfs tmpfs rw\n')
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            output = Path(directory) / 'out'
            with patch('temp_guard.Path.read_text', return_value=text), \
                 patch('temp_guard.filesystem_device', side_effect=lambda p: dev if p == Path('/tmp') else p.stat().st_dev), \
                 patch('temp_guard.tempfile.mkdtemp') as create, \
                 patch('temp_guard.install') as install, \
                 patch.dict(os.environ, {'BENCH_OUT': str(output)}):
                self.assertEqual(main(['T3', 'native-pds', '1']), 3)
                create.assert_not_called()
                install.assert_not_called()
            self.assertIn('/tmp filesystem exposed outside /tmp', (output / 'STOP').read_text())

    def test_guard_malformed_mountinfo_blocks_before_policy_or_output(self):
        from temp_guard import forbidden_devices, main
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            output = Path(directory) / 'out'
            for malformed in ('not mountinfo\n', '1 0 0:45 / /tmp\\099 rw - tmpfs tmpfs rw\n', ''):
                with self.subTest(mountinfo=malformed), \
                     patch('temp_guard.Path.read_text', return_value=malformed), \
                     patch('temp_guard.install') as install, \
                     patch.dict(os.environ, {'BENCH_OUT': str(output)}):
                    with self.assertRaises(ValueError):
                        forbidden_devices(reject_outside_aliases=True)
                    self.assertEqual(main(['T3', 'native-pds', '1']), 3)
                    install.assert_not_called()
                    self.assertFalse(output.exists())

    def test_temp_guard_rejects_temp_inside_runner_repo(self):
        from temp_guard import select_temp
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            repo = Path(directory)
            helper = repo / 'bench/temp_guard.py'
            helper.parent.mkdir()
            helper.write_text('# fixture\n')
            requested = repo / 'owned-temp'
            requested.mkdir()
            with patch('temp_guard.__file__', str(helper)), \
                 patch.dict(os.environ, {'TMPDIR': str(requested)}):
                with self.assertRaisesRegex(ValueError, 'outside the source repo'):
                    select_temp()

    def test_guard_stop_refuses_symlink_without_touching_target(self):
        from temp_guard import record_block
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            sentinel = root / 'sentinel'
            sentinel.write_text('unchanged')
            output = root / 'out'
            output.mkdir()
            (output / 'STOP').symlink_to(sentinel)
            with patch.dict(os.environ, {'BENCH_OUT': str(output)}):
                record_block('simulated unavailable backend', ['T3', 'native-pds', '1'])
            self.assertEqual(sentinel.read_text(), 'unchanged')
            self.assertTrue((output / 'STOP').is_symlink())

    def test_guard_stop_refuses_forbidden_parent_device_before_mkdir(self):
        from temp_guard import record_block
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            output = root / 'out'
            forbidden_device = os.makedev(0, 63999)
            self.assertNotEqual(root.stat().st_dev, forbidden_device)
            def device(path):
                return forbidden_device if path == root or path == Path('/tmp') else path.stat().st_dev
            with patch.dict(os.environ, {'BENCH_OUT': str(output)}), \
                 patch('temp_guard.forbidden_devices', return_value={forbidden_device}), \
                 patch('temp_guard.filesystem_device', side_effect=device):
                record_block('unavailable backend', ['T3', 'native-pds', '1'])
            self.assertFalse(output.exists())

    def test_guard_rejects_output_on_forbidden_device_before_exec(self):
        from temp_guard import safe_output_path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            output = root / 'out'
            output.mkdir()
            forbidden_device = os.makedev(0, 63999)
            for simulated_alias in (root, output):
                def device(path):
                    return forbidden_device if path == simulated_alias or path == Path('/tmp') else path.stat().st_dev
                with self.subTest(alias=simulated_alias), \
                     patch('temp_guard.filesystem_device', side_effect=device):
                    with self.assertRaisesRegex(ValueError, 'unsafe .*BENCH_OUT'):
                        safe_output_path(str(output), devices={forbidden_device})
            self.assertEqual(list(output.iterdir()), [])

    def test_guard_stop_refuses_forbidden_existing_dir_or_file_device(self):
        from temp_guard import record_block
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            output = root / 'out'
            output.mkdir()
            sentinel = output / 'STOP'
            sentinel.write_text('unchanged')
            forbidden_device = os.makedev(0, 63999)
            real_stat, real_fstat, real_open = os.stat, os.fstat, os.open
            def stat_entry(path, *args, **kwargs):
                if path == 'out' and kwargs.get('dir_fd') is not None:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_dev=forbidden_device)
                return real_stat(path, *args, **kwargs)
            with patch.dict(os.environ, {'BENCH_OUT': str(output)}), \
                 patch('temp_guard.forbidden_devices', return_value={forbidden_device}), \
                 patch('temp_guard.os.stat', side_effect=stat_entry):
                record_block('unavailable backend', ['T3', 'native-pds', '1'])
            self.assertEqual(sentinel.read_text(), 'unchanged')

            def stat_stop(path, *args, **kwargs):
                if path == 'STOP' and kwargs.get('dir_fd') is not None:
                    return SimpleNamespace(st_mode=stat.S_IFREG, st_dev=forbidden_device)
                return real_stat(path, *args, **kwargs)
            with patch.dict(os.environ, {'BENCH_OUT': str(output)}), \
                 patch('temp_guard.forbidden_devices', return_value={forbidden_device}), \
                 patch('temp_guard.os.stat', side_effect=stat_stop), \
                 patch('temp_guard.os.open', wraps=real_open) as opened:
                record_block('unavailable backend', ['T3', 'native-pds', '1'])
                self.assertFalse(any(call.args[0] == 'STOP' for call in opened.call_args_list))
            self.assertEqual(sentinel.read_text(), 'unchanged')

            for forbidden_path in (root, output, sentinel):
                def fstat_entry(fd):
                    actual = real_fstat(fd)
                    if Path(os.readlink(f'/proc/self/fd/{fd}')) == forbidden_path:
                        return SimpleNamespace(st_mode=actual.st_mode, st_dev=forbidden_device)
                    return actual
                with self.subTest(opened=forbidden_path), \
                     patch.dict(os.environ, {'BENCH_OUT': str(output)}), \
                     patch('temp_guard.forbidden_devices', return_value={forbidden_device}), \
                     patch('temp_guard.os.fstat', side_effect=fstat_entry):
                    record_block('unavailable backend', ['T3', 'native-pds', '1'])
                self.assertEqual(sentinel.read_text(), 'unchanged')

    def test_guard_rejects_wrong_reason_child_exit(self):
        from temp_guard import verify
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            denied = OSError(13, 'Permission denied')
            wrong = subprocess.CompletedProcess([], 1, '', 'command not found')
            with patch('temp_guard.Path.mkdir', side_effect=denied), \
                 patch('temp_guard.subprocess.run', return_value=wrong) as child_run:
                with self.assertRaisesRegex(RuntimeError, 'Python child /tmp denial unverified'):
                    verify(Path(directory))
            self.assertEqual(child_run.call_count, 1)

    def test_guard_rejects_wrong_reason_bash_exit(self):
        from temp_guard import verify
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            denied = OSError(13, 'Permission denied')
            python_denied = subprocess.CompletedProcess([], 0, 'DENIED:EACCES\n', '')
            wrong = subprocess.CompletedProcess([], 1, '', 'mkdir: read-only file system')
            with patch('temp_guard.Path.mkdir', side_effect=denied), \
                 patch('temp_guard.subprocess.run', side_effect=[python_denied, wrong]) as child_run:
                with self.assertRaisesRegex(RuntimeError, 'Bash child /tmp denial unverified'):
                    verify(Path(directory))
            self.assertEqual(child_run.call_count, 2)

    def test_arm_root_models_are_priced_or_explicit_legacy_unpriced(self):
        """Ensure every bench arm rootModel is priced or explicitly allowlisted as unpriced legacy."""
        allowlist = frozenset({'kimi-coding/kimi-for-coding', 'tcuni-ds/xiaomi/mimo-v2.6-flash'})
        priced_models = set(json.loads((BENCH / 'prices.json').read_text())['models'])

        def find_unpriced(arm_models):
            return sorted({model for model in arm_models if model and model not in priced_models and model not in allowlist})

        arm_models = [json.loads(path.read_text()).get('rootModel') for path in sorted((BENCH / 'arms').glob('*.json'))]
        self.assertTrue(arm_models)
        self.assertEqual(find_unpriced(arm_models), [])
        self.assertTrue(allowlist.isdisjoint(priced_models), 'Remove allowlisted legacy model once priced in prices.json')
        self.assertEqual(find_unpriced(['synthetic/unpriced-model']), ['synthetic/unpriced-model'])

    def test_bg_wait_five_key_artifacts_match_async_notify_and_rejects_mismatched_path(self):
        from native_results import collect_bundle
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            run_id = 'bg-wait-run'
            prefix = f'{run_id}_reviewer'
            usage = child()['usage']
            (source / (prefix + '_meta.json')).write_text(json.dumps({
                'runId': run_id, 'index': 0, 'agent': 'reviewer', 'model': MODEL, 'exitCode': 0, 'usage': usage,
            }))
            (source / (prefix + '_transcript.jsonl')).write_text(json.dumps({
                'recordType': 'message', 'runId': run_id, 'childIndex': 0, 'agent': 'reviewer',
                'message': {'role': 'assistant', 'provider': 'tcuni', 'model': 'gpt-6-luna', 'stopReason': 'stop', 'usage': usage},
            }) + '\n')
            session_file = str(source / 'session.jsonl')
            (source / 'status.json').write_text(json.dumps({
                'runId': run_id, 'toolCallId': 'call-launch', 'state': 'complete',
                'processTerminal': {'runId': run_id, 'state': 'observed', 'instances': [{'exitCode': 0, 'signal': None}]},
                'steps': [{'agent': 'reviewer', 'status': 'complete', 'exitCode': 0, 'model': MODEL,
                           'sessionFile': session_file, 'transcriptPath': str(source / (prefix + '_transcript.jsonl'))}],
            }))
            five_key_paths = {
                'inputPath': str(source / (prefix + '_input.md')),
                'outputPath': str(source / (prefix + '_output.md')),
                'jsonlPath': str(source / (prefix + '.jsonl')),
                'transcriptPath': str(source / (prefix + '_transcript.jsonl')),
                'metadataPath': str(source / (prefix + '_meta.json')),
            }
            events = [
                {'type': 'tool_execution_end', 'toolCallId': 'call-launch', 'toolName': 'subagent', 'result': {'content': [], 'details': {
                    'mode': 'single', 'runId': run_id, 'asyncId': run_id, 'asyncDir': str(source), 'results': [],
                }}},
                {'type': 'tool_execution_end', 'toolCallId': 'call-wait', 'toolName': 'bg_wait', 'result': {'content': [], 'details': {
                    'mode': 'management', 'results': [],
                    'completions': [{'runId': run_id, 'state': 'complete', 'success': True, 'mode': 'single',
                                     'results': [{'index': 0, 'agent': 'reviewer', 'exitCode': 0, 'model': MODEL, 'usage': usage,
                                                  'artifactPaths': five_key_paths}]}],
                }}},
                {'type': 'message_end', 'message': {'role': 'custom', 'customType': 'subagent-notify', 'details': {
                    'runs': [{'runId': run_id, 'asyncDir': str(source), 'status': 'completed', 'agent': 'reviewer', 'sessionValue': session_file}],
                }}},
            ]
            main = root / 'main.jsonl'
            main.write_text('\n'.join(map(json.dumps, events)) + '\n')
            self.assertTrue(collect_bundle(main, source, root / 'bundle-ok'))

            # Fault injection: tamper transcriptPath in bg_wait completion -> must still raise conflict
            bad_events = deepcopy(events)
            bad_events[1]['result']['details']['completions'][0]['results'][0]['artifactPaths']['transcriptPath'] = str(source / 'other_transcript.jsonl')
            bad_main = root / 'bad.jsonl'
            bad_main.write_text('\n'.join(map(json.dumps, bad_events)) + '\n')
            with self.assertRaisesRegex(ValueError, 'conflicting child artifact references'):
                collect_bundle(bad_main, source, root / 'bundle-bad')

    def test_rejected_steering_on_pending_supervisor_ask_is_valid_and_fault_injected(self):
        run_id = 'steer-run'
        launch = {'type': 'tool_execution_end', 'toolCallId': 'l1', 'toolName': 'subagent',
                  'result': {'content': [], 'details': {'mode': 'single', 'runId': run_id, 'asyncId': run_id, 'results': []}}}
        steer_start = {'type': 'tool_execution_start', 'toolCallId': 'st1', 'toolName': 'subagent',
                       'args': {'action': 'steer', 'id': run_id, 'message': 'stop'}}
        steer_rejected = {'type': 'tool_execution_end', 'toolCallId': 'st1', 'toolName': 'subagent', 'isError': True,
                          'result': {'content': [{'type': 'text', 'text': 'Steering not delivered or queued: async run blocked on a pending supervisor ask.'}],
                                     'details': {}}}
        _, problems, launches, _ = children([launch, steer_start, steer_rejected])
        self.assertEqual(launches, 1)
        self.assertIn('nonterminal/asynchronous subagent result', problems)
        self.assertNotIn('conflicting subagent steering', problems)

        # Fault injections: wrong runId or unexpected runId inside details must still fail
        bad_id = deepcopy(steer_start)
        bad_id['args']['id'] = 'unknown-run'
        _, bad_probs, _, _ = children([launch, bad_id, steer_rejected])
        self.assertIn('conflicting subagent steering', bad_probs)

        bad_details = deepcopy(steer_rejected)
        bad_details['result']['details'] = {'runId': run_id}
        _, bad_probs2, _, _ = children([launch, steer_start, bad_details])
        self.assertIn('conflicting subagent steering', bad_probs2)

    def test_bg_wait_window_elapsed_valid_when_active_runs_complete_and_fault_injected(self):
        from native_results import collect_bundle
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            run_id = 'wait-window-run'
            prefix = f'{run_id}_worker_0'
            usage = child()['usage']
            (source / (prefix + '_meta.json')).write_text(json.dumps({
                'runId': run_id, 'index': 0, 'agent': 'worker', 'model': MODEL, 'exitCode': 0, 'usage': usage,
            }))
            (source / (prefix + '_transcript.jsonl')).write_text(json.dumps({
                'recordType': 'message', 'runId': run_id, 'childIndex': 0, 'agent': 'worker',
                'message': {'role': 'assistant', 'provider': 'tcuni', 'model': 'gpt-6-luna', 'stopReason': 'stop', 'usage': usage},
            }) + '\n')
            session_file = str(source / 'session.jsonl')
            (source / 'status.json').write_text(json.dumps({
                'runId': run_id, 'toolCallId': 'call-launch', 'state': 'complete',
                'processTerminal': {'runId': run_id, 'state': 'observed', 'instances': [{'exitCode': 0, 'signal': None}]},
                'steps': [{'agent': 'worker', 'status': 'complete', 'exitCode': 0, 'model': MODEL,
                           'sessionFile': session_file, 'transcriptPath': str(source / (prefix + '_transcript.jsonl'))}],
            }))
            five_key_paths = {
                'inputPath': str(source / (prefix + '_input.md')),
                'outputPath': str(source / (prefix + '_output.md')),
                'jsonlPath': str(source / (prefix + '.jsonl')),
                'transcriptPath': str(source / (prefix + '_transcript.jsonl')),
                'metadataPath': str(source / (prefix + '_meta.json')),
            }
            events = [
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}},
                {'type': 'tool_execution_end', 'toolCallId': 'call-launch', 'toolName': 'subagent', 'result': {'content': [], 'details': {
                    'mode': 'single', 'runId': run_id, 'asyncId': run_id, 'asyncDir': str(source), 'results': [],
                }}},
                {'type': 'tool_execution_end', 'toolCallId': 'call-wait-1', 'toolName': 'bg_wait', 'result': {'content': [], 'details': {
                    'mode': 'management', 'results': [],
                    'wait': {'reason': 'window_elapsed', 'timedOut': True, 'activeRunIds': [run_id], 'activeProviderItems': []},
                }}},
                {'type': 'tool_execution_end', 'toolCallId': 'call-wait-2', 'toolName': 'bg_wait', 'result': {'content': [], 'details': {
                    'mode': 'management', 'results': [],
                    'completions': [{'runId': run_id, 'state': 'complete', 'success': True, 'mode': 'single',
                                     'results': [{'index': 0, 'agent': 'worker', 'exitCode': 0, 'model': MODEL, 'usage': usage,
                                                  'artifactPaths': five_key_paths}]}],
                }}},
                {'type': 'message_end', 'message': {'role': 'custom', 'customType': 'subagent-notify', 'details': {
                    'runs': [{'runId': run_id, 'asyncDir': str(source), 'status': 'completed', 'agent': 'worker', 'sessionValue': session_file}],
                }}},
            ]
            main = root / 'main.jsonl'
            main.write_text('\n'.join(map(json.dumps, events)) + '\n')
            main.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            main.with_suffix('.exit').write_text('0\n')
            bundle = root / 'bundle'
            self.assertTrue(collect_bundle(main, source, bundle))
            self.assertEqual(check(main, bundle=bundle), {'valid': True, 'reasons': []})

            bad_events = deepcopy(events)
            bad_events[2]['result']['details']['wait']['activeRunIds'].append('unfinished-run')
            bad_main = root / 'bad.jsonl'
            bad_main.write_text('\n'.join(map(json.dumps, bad_events)) + '\n')
            bad_main.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            bad_main.with_suffix('.exit').write_text('0\n')
            bad_res = check(bad_main, bundle=bundle)
            self.assertFalse(bad_res['valid'])
            self.assertTrue(any('nonterminal/asynchronous subagent result' in r for r in bad_res['reasons']))

            bad_events2 = deepcopy(events)
            bad_events2[2]['result']['details']['wait']['activeProviderItems'] = ['prov-1']
            bad_main2 = root / 'bad2.jsonl'
            bad_main2.write_text('\n'.join(map(json.dumps, bad_events2)) + '\n')
            bad_main2.with_suffix('.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': ROOT_MODEL}}))
            bad_main2.with_suffix('.exit').write_text('0\n')
            bad_res2 = check(bad_main2, bundle=bundle)
            self.assertFalse(bad_res2['valid'])
            self.assertTrue(any('nonterminal/asynchronous subagent result' in r for r in bad_res2['reasons']))

    def put_native_cost_run(self, runs, rid, *, cost_null=False):
        root_model = 'kimi-coding/kimi-for-coding' if cost_null else ROOT_MODEL
        (runs / f'{rid}.jsonl').write_text('\n'.join(json.dumps(event) for event in [
            {'type': 'message_end', 'message': {'role': 'assistant', 'usage': ROOT_USAGE}},
            tool('single', [child()], runId=rid),
        ]) + '\n')
        (runs / f'{rid}.meta.json').write_text(json.dumps({'arm': {'mode': 'native', 'rootModel': root_model}}))
        (runs / f'{rid}.exit').write_text('0\n')
        (runs / f'{rid}.eval.json').write_text(json.dumps({'pass': True}))

    def summarize_native_cost_runs(self, runs, *, weight, options=()):
        output = runs / 'summary.json'
        proc = subprocess.run([sys.executable, '-B', str(BENCH / 'summarize.py'), str(runs),
                               '--weight', weight, '--json', str(output), *options], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return json.loads(output.read_text()), proc.stdout

    def assert_native_cost_runs(self, data, *, priced=(), cost_null=()):
        records = {run['id']: run for run in data['runs']}
        self.assertEqual(set(records), set(priced) | set(cost_null))
        for rid in priced:
            self.assertIs(records[rid]['passed'], True)
            self.assertIsNotNone(records[rid]['total_cost'])
        for rid in cost_null:
            self.assertIs(records[rid]['passed'], True)
            self.assertIsNone(records[rid]['total_cost'])
            self.assertGreater(records[rid]['known_cost_lower_bound'], 0)
        return records

    def assert_v3a(self, data, priced_total):
        agg = data['aggregates']['native-pds']
        self.assertEqual(agg['median_cost'], priced_total)
        self.assertEqual(agg['mean_cost'], priced_total)
        self.assertEqual(agg['cost_n'], 1)
        self.assertEqual(agg['cost_null_n'], 1)
        cost_null = next(run for run in data['runs'] if run['id'] == 'T3-native-pds-2')
        self.assertEqual(agg['cost_null_known_cost_lower_bound'], cost_null['known_cost_lower_bound'])
        self.assertNotEqual(agg['cost_null_known_cost_lower_bound'], agg['median_cost'])
        self.assertEqual(agg['pass'], 2)

    def test_cost_null_passing_runs_are_counted_not_ranked(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            priced, cost_null = 'T3-native-pds-1', 'T3-native-pds-2'
            self.put_native_cost_run(runs, priced)
            self.put_native_cost_run(runs, cost_null, cost_null=True)
            data, stdout = self.summarize_native_cost_runs(runs, weight='actual')
            records = self.assert_native_cost_runs(data, priced=[priced], cost_null=[cost_null])
            self.assert_v3a(data, records[priced]['total_cost'])
            self.assertIn('COST COVERAGE native-pds: cost_n=1 cost_null_n=1', stdout)

    def test_all_cost_null_arm_reports_lower_bound_only(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            rid = 'T3-native-pds-1'
            self.put_native_cost_run(runs, rid, cost_null=True)
            data, stdout = self.summarize_native_cost_runs(runs, weight='actual')
            records = self.assert_native_cost_runs(data, cost_null=[rid])
            agg = data['aggregates']['native-pds']
            self.assertIsNone(agg['median_cost'])
            self.assertIsNone(agg['mean_cost'])
            self.assertEqual(agg['cost_n'], 0)
            self.assertEqual(agg['cost_null_n'], 1)
            lower_bound = records[rid]['known_cost_lower_bound']
            self.assertEqual(agg['cost_null_known_cost_lower_bound'], lower_bound)
            self.assertIn('cost=NA', stdout)
            self.assertIn(f'cost_null_known_cost_lower_bound=${lower_bound:.4f} (incomplete, not a total)', stdout)
            self.assertIsNone(data['attempt_spend_total'])
            self.assertEqual(data['attempt_spend_known_lower_bound'], sum(x['known_cost_lower_bound'] for x in data['attempt_spend']))
            self.assertIn(f'ATTEMPT SPEND KNOWN LOWER BOUND (incomplete, not a total): ${lower_bound:.4f}', stdout)

    def test_baseline_comparison_counts_cost_null_tasks(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            arm, base = 'native-pds', 'native-base'
            priced = [f'T3-{arm}-1', f'T3-{base}-1', f'T4-{base}-1', f'T5-{arm}-1']
            # T3 remains a pair even though the arm also has a cost-null replicate.
            cost_null = [f'T3-{arm}-2', f'T4-{arm}-1', f'T5-{base}-1']
            for rid in priced:
                self.put_native_cost_run(runs, rid)
            for rid in cost_null:
                self.put_native_cost_run(runs, rid, cost_null=True)
            options = ('--baseline', base)
            data, stdout = self.summarize_native_cost_runs(runs, weight='actual', options=options)
            self.assert_native_cost_runs(data, priced=priced, cost_null=cost_null)
            compared = data['comparisons']['arms'][arm]
            self.assertEqual(compared['passing_task_ratios'], {'T3': 1.0})
            self.assertEqual(compared['cost_null_arm'], 1)
            self.assertEqual(compared['cost_null_base'], 1)
            self.assertIn(f'{arm}/{base} cost_null_tasks arm=1 base=1', stdout)

            data, stdout = self.summarize_native_cost_runs(runs, weight='actual', options=(*options, '--metric', 'root_turns'))
            self.assert_native_cost_runs(data, priced=priced, cost_null=cost_null)
            compared = data['comparisons']['arms'][arm]
            self.assertEqual(set(compared['passing_task_ratios']), {'T3', 'T4', 'T5'})
            self.assertNotIn('cost_null_arm', compared)
            self.assertNotIn('cost_null_base', compared)
            self.assertNotIn('cost_null_tasks', stdout)
            self.assertEqual(data['aggregates'][arm]['cost_null_n'], 2)

    def test_cost_basis_is_labeled_estimate_not_billed(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            priced, cost_null = 'T3-native-pds-1', 'T3-native-pds-2'
            self.put_native_cost_run(runs, priced)
            self.put_native_cost_run(runs, cost_null, cost_null=True)
            estimate = 'estimate: prices.json (sources unverified)'
            for weight, root_basis in [('opus', 'weight:opus'), ('actual', estimate)]:
                with self.subTest(weight=weight):
                    data, stdout = self.summarize_native_cost_runs(runs, weight=weight)
                    if weight == 'actual':
                        self.assert_native_cost_runs(data, priced=[priced], cost_null=[cost_null])
                    else:
                        self.assert_native_cost_runs(data, priced=[priced, cost_null])
                        self.assertIsNone(data['aggregates']['native-pds']['cost_null_known_cost_lower_bound'])
                    self.assertEqual(data['cost_basis'], {'root': root_basis, 'child': estimate, 'billed': False})
                    self.assertIn(f'COST BASIS: root={root_basis} child={estimate} billed=false', stdout)

    def test_lower_bound_leak_fault_injection_is_detected(self):
        import contextlib
        import io
        from unittest import mock
        import summarize

        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as directory:
            runs = Path(directory)
            out = runs / 'summary.json'
            priced, cost_null = 'T3-native-pds-1', 'T3-native-pds-2'
            self.put_native_cost_run(runs, priced)
            self.put_native_cost_run(runs, cost_null, cost_null=True)
            orig = summarize.parse_run

            def leak(*args, **kwargs):
                rec, unknown = orig(*args, **kwargs)
                if rec['total_cost'] is None:
                    rec['total_cost'] = rec['known_cost_lower_bound']
                return rec, unknown

            with mock.patch.object(sys, 'argv', ['summarize.py', str(runs), '--weight', 'actual', '--json', str(out)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(summarize.main(), 0)
                data = json.loads(out.read_text())
                records = self.assert_native_cost_runs(data, priced=[priced], cost_null=[cost_null])
                priced_total = records[priced]['total_cost']
                self.assert_v3a(data, priced_total)

                with mock.patch.object(summarize, 'parse_run', leak):
                    self.assertEqual(summarize.main(), 0)
                data_injected = json.loads(out.read_text())
                with self.assertRaises(AssertionError):
                    self.assert_v3a(data_injected, priced_total)
                agg = data_injected['aggregates']['native-pds']
                self.assertNotEqual(agg['median_cost'], priced_total)
                self.assertEqual(agg['cost_null_n'], 0)


if __name__ == '__main__':
    unittest.main()
