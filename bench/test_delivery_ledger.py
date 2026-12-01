#!/usr/bin/env python3
"""Offline CLI regression for campaign delivery accounting."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from native_results import collect_bundle


BENCH = Path(__file__).resolve().parent
RID = 'S3n-A-1'
DID = 'S3n|A|1'
MODEL = 'tcuni-claude/claude-sonnet-5-5'
EARLY = '2026-11-29T11:00:00+00:00'
LATE = '2026-11-29T11:03:00+00:00'


def usage(tokens):
    return dict(input=tokens, output=0, cacheRead=0, cacheWrite=0)


def root(tokens):
    message = dict(role='assistant', content=[])
    if tokens is not None:
        message['usage'] = usage(tokens)
    return dict(type='message_end', message=message)


class DeliveryLedgerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.campaign = self.base / 'campaign'
        self.runs = self.campaign / 'runs'
        self.runs.mkdir(parents=True)

    def archive(self, name=f'{RID}-attempt1-20261129T110200'):
        path = self.campaign / 'void' / name
        path.mkdir(parents=True)
        return path

    def plan(self, *slots):
        (self.campaign / 'campaign.json').write_text(json.dumps(dict(name='campaign', order=[
            dict(task=task, rep=rep, arms=arms) for task, rep, arms in slots])))

    def retry(self, *messages, n=1, rid=RID):
        (self.campaign / 'RETRY').write_text(''.join(
            f'{EARLY} {rid} attempt={n}/2 {message}\n' for message in messages))

    def attempt(self, folder=None, *, rid=RID, tokens=1000000, events=None, mode='direct', model=MODEL,
                start=LATE, wall=200, exit_code=0, evaluate=True, passed=True, changed=(), **extra_meta):
        folder = folder or self.runs
        meta = dict(arm=dict(mode=mode, rootModel=model, rootThinking='medium'),
                    start=start, piVersion='1', piSubagentsVersion='1', **extra_meta)
        (folder / f'{rid}.meta.json').write_text(json.dumps(meta))
        path = folder / f'{rid}.jsonl'
        path.write_text(''.join(json.dumps(event)+'\n' for event in ([root(tokens)] if events is None else events)))
        (folder / f'{rid}.exit').write_text(str(exit_code))
        if wall is not None:
            (folder / f'{rid}.wall').write_text(str(wall))
        if evaluate:
            (folder / f'{rid}.eval.json').write_text(json.dumps({
                'pass':passed, 'target_failed':[], 'new_failures':[], 'non_target_tests_changed':list(changed)}))
        return path

    def native_attempt(self, folder=None, *, child_tokens=(100000,), run_id='shared', durations=(1000,),
                       tool_error=False, freeze=True, **kwargs):
        evidence = Path(tempfile.mkdtemp(dir=self.base))
        children = []
        for index, tokens in enumerate(child_tokens):
            stem = f'{run_id}_worker_{index}'
            meta_path, transcript = evidence / (stem+'_meta.json'), evidence / (stem+'_transcript.jsonl')
            context = dict(runId=run_id, agent='worker')
            terminal = dict(context, index=index, model=MODEL, usage=usage(tokens), exitCode=0)
            meta_path.write_text(json.dumps(terminal))
            transcript.write_text(json.dumps(dict(context, childIndex=index, recordType='message', message=dict(
                role='assistant', provider='tcuni-claude', model='claude-sonnet-5-5', stopReason='stop',
                usage=usage(tokens))))+'\n')
            progress_field = 'progressSummary' if index == 0 else 'progress'
            progress = {progress_field:dict(durationMs=durations[index])} if index < len(durations) else {}
            children.append(dict(terminal, **progress, artifactPaths=dict(metadataPath=str(meta_path),
                                                                           transcriptPath=str(transcript))))
        event = dict(type='tool_execution_end', toolName='subagent', result=dict(
            isError=tool_error, details=dict(mode='parallel', results=children, runId=run_id)))
        main = self.attempt(folder, mode='native', events=[root(kwargs.pop('tokens', 1000000)), event], **kwargs)
        if freeze:
            self.assertTrue(collect_bundle(main, None, main.with_suffix('.native-evidence')))
        return main

    def cli(self, *args, code=0):
        out = self.base / 'summary.json'
        out.unlink(missing_ok=True)
        p = subprocess.run([sys.executable, '-B', str(BENCH/'summarize.py'), *map(str, args), '--json', str(out)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stderr or p.stdout)
        return json.loads(out.read_text()) if out.exists() else None, p.stdout

    def ledger(self, weight='actual', code=0):
        data, output = self.cli('--campaign', self.campaign, '--weight', weight, code=code)
        ledger = data['delivery_ledger']
        self.check_invariants(ledger)
        return ledger, output

    def delivery(self, ledger, delivery_id=DID):
        return next(d for d in ledger['deliveries'] if d['delivery_id'] == delivery_id)

    def check_invariants(self, ledger):
        attempts = ledger['attempts']
        deliveries = ledger['deliveries']
        by_delivery = {d['delivery_id']:d for d in deliveries}
        observed = {a['delivery_id'] for a in attempts}
        if ledger['campaign']['planned_source'] == 'observed':
            planned = observed
        else:
            order = json.loads((self.campaign/'campaign.json').read_text())['order']
            planned = {f"{slot['task']}|{arm}|{slot['rep']}" for slot in order for arm in slot['arms']}
        self.assertEqual(set(by_delivery), planned | observed)  # I4
        self.assertEqual({d['delivery_id'] for d in deliveries if d['planned']}, planned)

        def valid_cost(cost):
            if cost is not None:
                self.assertEqual(cost['complete'], cost['amount'] is not None)  # I1
                self.assertEqual(cost['complete'], cost['unknown_items'] == [])
                if cost['complete']:
                    self.assertAlmostEqual(cost['amount'], cost['known_lower_bound'], delta=1e-9)

        for a in attempts:
            for cost in a['cost'].values():
                valid_cost(cost)
                if cost is None or a['ran_pi'] is True:
                    continue
                self.assertEqual(cost['known_lower_bound'], 0)  # I2
                if a['ran_pi'] is False:
                    self.assertEqual(cost['amount'], 0)
                    self.assertEqual(a['source'], 'void-retry')
                    self.assertFalse(list((self.campaign/a['attempt_id']).iterdir()))
                    self.assertEqual(a['pi_wall_seconds'], 0)
                else:
                    self.assertFalse(cost['complete'])
                    self.assertTrue(cost['unknown_items'][0].startswith('execution unproven:'))
                    self.assertIsNone(a['pi_wall_seconds'])
        self.assertEqual(ledger['pre_run_attempts'], sum(a['ran_pi'] is False for a in attempts))
        self.assertEqual(ledger['unproven_attempts'], sum(a['ran_pi'] is None for a in attempts))
        for ignored in ledger['ignored_empty_dirs']:  # I3
            self.assertFalse(list((self.campaign/ignored['path']).iterdir()))
            self.assertNotIn(ignored['path'], {a['attempt_id'] for a in attempts})
            self.assertIn(ignored['source'], ('void-resume', 'void-other'))
        self.assertCountEqual([aid for d in deliveries for aid in d['attempts']], [a['attempt_id'] for a in attempts])
        for d in deliveries:
            for cost in d['cost'].values():
                valid_cost(cost)
            walls = [a['pi_wall_seconds'] for a in attempts if a['delivery_id'] == d['delivery_id']
                     and a['duplicate_of'] is None]
            self.assertEqual(d['pi_wall_seconds_sum'] is not None, d['pi_wall_unknown_attempts'] == 0)  # I8
            self.assertEqual(d['pi_wall_unknown_attempts'], walls.count(None))
            self.assertEqual(d['pi_wall_seconds_known_lower_bound'], sum(w for w in walls if w is not None))

        groups = [(ledger['campaign_totals'], set(by_delivery))]
        groups += [(summary, {d['delivery_id'] for d in deliveries if d['arm'] == arm})
                   for arm, summary in ledger['arms'].items()]
        groups += [(summary, {d['delivery_id'] for d in deliveries if f"{d['task']}|{d['arm']}" == key})
                   for key, summary in ledger['task_arms'].items()]
        for summary, ids in groups:
            accepted = summary['accepted']
            self.assertEqual(summary['planned'] + summary['unplanned'], summary['deliveries'])  # I5
            self.assertEqual(accepted + summary['not_accepted'], summary['deliveries'])
            self.assertEqual(summary['accepted_planned'] + summary['accepted_unplanned'], accepted)
            for basis, cost in summary['cost'].items():
                if cost is None:
                    continue
                cp = summary['cost_planned'][basis]
                cu = summary['cost_unplanned'][basis]
                for item in (cost, cp, cu):
                    valid_cost(item)
                lower = sum(a['cost'][basis]['known_lower_bound'] for a in attempts
                            if a['delivery_id'] in ids and a['duplicate_of'] is None)
                self.assertAlmostEqual(cost['known_lower_bound'], lower, delta=1e-9)  # I6
                self.assertAlmostEqual(lower, cp['known_lower_bound'] + cu['known_lower_bound'], delta=1e-9)
                self.assertEqual(cost['complete'], cp['complete'] and cu['complete'])
                unit = summary['cost_per_accepted'][basis]  # I7
                if accepted:
                    self.assertAlmostEqual(unit['known_lower_bound'], lower/accepted, delta=1e-9)
                    self.assertEqual(unit['value'], lower/accepted if cost['complete'] else None)
                    self.assertEqual(unit['reason'], None if cost['complete'] else 'spend incomplete')
                else:
                    self.assertEqual(unit, dict(value=None, known_lower_bound=None, reason='no accepted deliveries'))

    def test_single_success(self):  # F1
        self.attempt()
        ledger, _ = self.ledger()
        delivery = self.delivery(ledger)
        self.assertEqual(delivery['status'], 'accepted')
        self.assertEqual(delivery['cost']['actual']['amount'], 2)
        self.assertEqual(ledger['campaign_totals']['cost_per_accepted']['actual']['value'], 2)

    def test_timeout_then_success(self):  # F2
        self.attempt(self.archive(), exit_code=124, start=EARLY)
        self.attempt()
        # Distinct traces even when Root token counts happen to match.
        trace = self.runs / f'{RID}.jsonl'
        trace.write_text(trace.read_text() + json.dumps({'type':'session_end'})+'\n')
        ledger, _ = self.ledger()
        delivery = self.delivery(ledger)
        self.assertEqual(delivery['status'], 'accepted')
        self.assertEqual(len(delivery['attempts']), 2)
        self.assertEqual(delivery['cost']['actual']['known_lower_bound'], 4)
        self.assertFalse(delivery['cost']['actual']['complete'])
        self.assertIn('pi exit nonzero or missing', delivery['cost']['actual']['unknown_items'])

    def test_failed_child_tool_then_success(self):  # F3
        self.native_attempt(self.archive(), tool_error=True, start=EARLY)
        self.attempt()
        ledger, _ = self.ledger()
        self.assertFalse(ledger['attempts'][0]['valid'])
        self.assertEqual(self.delivery(ledger)['status'], 'accepted')
        self.assertAlmostEqual(self.delivery(ledger)['cost']['actual']['amount'], 4.2)

    def test_resume_archives_and_empty_placeholders(self):  # F4
        self.attempt(self.archive(f'{RID}-20261129T110000'))
        empty = self.archive(f'{RID}-20261129T120000')
        self.archive('empty-other')
        (self.campaign/'STOP.20261129T100000').touch()
        ledger, _ = self.ledger()
        self.assertEqual(self.delivery(ledger)['resume_archives'], 1)
        self.assertEqual(len(self.delivery(ledger)['attempts']), 1)
        self.assertEqual(ledger['campaign']['stop_archives'], 1)
        self.assertEqual(ledger['attempts'][0]['source'], 'void-resume')
        self.assertIn(dict(path=str(empty.relative_to(self.campaign)), source='void-resume'), ledger['ignored_empty_dirs'])
        self.assertIn(dict(path='void/empty-other', source='void-other'), ledger['ignored_empty_dirs'])

    def test_duplicate_transcripts_and_empty_traces(self):  # F5, F6
        first = self.archive()
        self.attempt(first, start=EARLY)
        shutil.copytree(first, self.campaign/'void'/f'{RID}-attempt2-20261129T120200')
        self.attempt(self.archive(f'{RID}-attempt3-20261129T120300'), events=[])
        self.attempt(self.archive(f'{RID}-attempt4-20261129T120400'), events=[])
        ledger, _ = self.ledger()
        self.assertEqual(len(ledger['duplicates']['transcripts']), 1)
        self.assertEqual(len(ledger['attempts']), 4)
        self.assertEqual(ledger['campaign_totals']['cost']['actual']['known_lower_bound'], 2)
        empty = [a for a in ledger['attempts'] if 'no root assistant message' in a['unpriced_items']]
        self.assertEqual(len(empty), 2)
        self.assertTrue(all(a['duplicate_of'] is None for a in empty))

    def test_native_receipt_deduplication_and_conflict(self):  # F7
        self.native_attempt(self.archive(), start=EARLY)
        self.native_attempt(tokens=900000)
        ledger, _ = self.ledger(weight='opus-root')
        self.assertEqual(len(ledger['duplicates']['child_receipts']), 1)
        self.assertEqual(ledger['duplicates']['conflicts'], [])
        self.assertAlmostEqual(self.delivery(ledger)['cost']['actual']['amount'], 4)
        self.assertAlmostEqual(self.delivery(ledger)['cost']['simulated']['amount'], 9.7)
        shutil.rmtree(self.runs/f'{RID}.native-evidence')
        self.native_attempt(tokens=900000, child_tokens=(200000,))
        ledger, _ = self.ledger()
        self.assertIsNone(self.delivery(ledger)['cost']['actual']['amount'])
        self.assertIsNone(ledger['campaign_totals']['cost']['actual']['amount'])
        self.assertTrue(ledger['duplicates']['conflicts'])

    def test_conflicting_native_receipt_is_excluded_from_lower_bounds(self):  # F7
        for first, second in ((200000, 100000), (100000, 200000)):
            with self.subTest(first=first, second=second):
                shutil.rmtree(self.campaign)
                self.runs.mkdir(parents=True)
                self.native_attempt(self.archive(), start=EARLY, child_tokens=(first, 50000))
                self.native_attempt(tokens=900000, child_tokens=(second, 50000))
                self.attempt(rid='S3n-A-2', tokens=500000)
                ledger, _ = self.ledger(weight='opus-root')
                archived, current, _ = ledger['attempts']
                key = ['run-index', 'shared', 0]
                issue = f'native accounting: conflicting child receipt {key}'
                self.assertEqual(ledger['duplicates']['conflicts'], [dict(
                    reason='conflicting child receipt', key=key, attempt_id=archived['attempt_id'],
                    conflicting_attempts=[current['attempt_id']])])
                for attempt in (archived, current):
                    self.assertIn(issue, attempt['unpriced_items'])
                totals = ledger['campaign_totals']
                self.assertEqual(totals['accepted'], 2)
                for basis, expected in (('actual', (2.1, 1.8, 3.9, 4.9)),
                                        ('simulated', (5.1, 4.5, 9.6, 12.1))):
                    rows = (archived, current, self.delivery(ledger), totals)
                    for row, lower in zip(rows, expected):
                        cost = row['cost'][basis]
                        self.assertIsNone(cost['amount'])
                        self.assertIn(issue, cost['unknown_items'])
                        self.assertAlmostEqual(cost['known_lower_bound'], lower)
                    unit = totals['cost_per_accepted'][basis]
                    self.assertIsNone(unit['value'])
                    self.assertEqual(unit['reason'], 'spend incomplete')
                    self.assertAlmostEqual(unit['known_lower_bound'], expected[-1] / 2)

    def test_partial_root_usage(self):  # F8
        self.attempt(events=[root(1000000), root(None)])
        ledger, _ = self.ledger()
        cost = self.delivery(ledger)['cost']['actual']
        self.assertFalse(cost['complete'])
        self.assertEqual(cost['known_lower_bound'], 2)
        self.assertIn('root usage missing', cost['unknown_items'])

    def test_unknown_archived_root_model_and_no_accepted(self):  # F9, F10
        self.attempt(self.archive(), model='unknown/model')
        ledger, output = self.ledger(weight='stage3', code=1)
        self.assertIn('root model unpriced: unknown/model', ledger['attempts'][0]['unpriced_items'])
        self.assertIsNone(ledger['campaign_totals']['cost_per_accepted']['actual']['value'])
        self.assertEqual(ledger['campaign_totals']['cost_per_accepted']['actual']['reason'], 'no accepted deliveries')
        self.assertIn('NA (no accepted deliveries)', output)

    def test_not_started_ignores_empty_resume(self):  # F11
        self.plan(('S3n', 1, ['A']))
        before, output_before = self.ledger()
        self.archive(f'{RID}-20261129T120000')
        after, output_after = self.ledger()
        for ledger in (before, after):
            self.assertEqual(self.delivery(ledger)['status'], 'not_started')
            self.assertEqual(self.delivery(ledger)['resume_archives'], 0)
            self.assertEqual(ledger['campaign_totals']['not_accepted'], 1)
        pattern = r'LEDGER attempts=(\d+).* pre_run=(\d+) unproven=(\d+)'
        self.assertEqual(re.search(pattern, output_before).groups(), re.search(pattern, output_after).groups())

    def test_retry_zero_requires_unique_pre_run_evidence(self):  # F12a–h
        preflight = 'native tool preflight failed (exit 1)'
        cases = [
            ('preflight', [preflight], 1, 1, False, True),
            ('no RETRY', [], 1, 1, False, False),
            ('post-run failure', ['native evidence collection failed'], 1, 1, False, False),
            ('ambiguous log', [preflight, preflight], 1, 1, False, False),
            ('ambiguous archive', [preflight], 1, 2, False, False),
            ('meta only', [preflight], 1, 1, True, False),
            ('wrong ordinal', [preflight], 2, 1, False, False),
            ('health failure', ['BLOCKED health m: x'], 1, 1, False, True),
            ('materialization failure', ['model profile materialization failed'], 1, 1, False, True),
        ]
        for label, messages, ordinal, archives, meta_only, proven in cases:
            with self.subTest(label=label):
                shutil.rmtree(self.campaign)
                self.runs.mkdir(parents=True)
                self.attempt()
                for index in range(archives):
                    archive = self.archive(f'{RID}-attempt1-20261129T11020{index}')
                    if meta_only:
                        (archive/f'{RID}.meta.json').write_text('{}')
                        (self.runs/f'{RID}.jsonl').unlink()
                if messages:
                    self.retry(*messages, n=ordinal)
                ledger, output = self.ledger()
                d = self.delivery(ledger)
                self.assertEqual(ledger['pre_run_attempts'], int(proven))
                self.assertEqual(ledger['unproven_attempts'], 0 if proven else archives + int(meta_only))
                for a in ledger['attempts'][:archives+int(meta_only)]:
                    self.assertIs(a['ran_pi'], False if proven else None)
                    cost = a['cost']['actual']
                    self.assertEqual(cost['amount'], 0 if proven else None)
                    self.assertEqual(cost['known_lower_bound'], 0)
                    expected = 'meta without transcript' if meta_only else 'empty retry archive'
                    self.assertEqual(cost['unknown_items'], [] if proven else [f'execution unproven: {expected}'])
                self.assertEqual(d['cost']['actual']['complete'], proven)
                self.assertEqual(d['pi_wall_unknown_attempts'], 0 if proven else archives + int(meta_only))
                if proven:
                    self.assertEqual(d['span_seconds'], 200)  # F14: pre-run excluded from endpoints
                else:
                    self.assertIsNone(d['pi_wall_seconds_sum'])
                    self.assertRegex(output, r'CAMPAIGN: .*actual=UNKNOWN \(known lower bound')

    def test_actual_and_simulated_direct_pricing(self):  # F13
        self.attempt()
        ledger, output = self.ledger('stage3')
        self.assertEqual(self.delivery(ledger)['cost']['actual']['amount'], 2)
        self.assertEqual(self.delivery(ledger)['cost']['simulated']['amount'], 5)
        self.assertIn('actual=$2.0000 sim(stage3)=$5.0000', output)
        ledger, _ = self.ledger()
        self.assertIsNone(self.delivery(ledger)['cost']['simulated'])

    def test_pi_wall_span_and_parallel_child_runtime(self):  # F14
        archive = self.archive()
        self.attempt(archive, tokens=800000, start=EARLY, wall=100)
        self.native_attempt(child_tokens=(100000, 200000), durations=(50000, 70000))
        ledger, _ = self.ledger()
        self.assertEqual(ledger['attempts'][1]['child_runtime_seconds'], 120)
        self.assertEqual(self.delivery(ledger)['child_runtime_seconds_sum'], 120)
        self.assertEqual(self.delivery(ledger)['pi_wall_seconds_sum'], 300)
        self.assertEqual(self.delivery(ledger)['span_seconds'], 380)
        (self.runs/f'{RID}.wall').unlink()
        ledger, output = self.ledger()
        self.assertIsNone(self.delivery(ledger)['pi_wall_seconds_sum'])
        self.assertEqual(self.delivery(ledger)['pi_wall_seconds_known_lower_bound'], 100)
        self.assertIsNone(ledger['campaign_totals']['median_pi_wall_accepted'])
        self.assertIn('pi_wall=>=100 (1 unknown)', output)

    def test_legacy_summary_matches_current_runs(self):  # F15
        self.attempt()
        self.attempt(self.archive(), tokens=10000)
        regular, regular_output = self.cli(self.runs, '--weight', 'actual')
        campaign, campaign_output = self.cli('--campaign', self.campaign, '--weight', 'actual')
        self.assertNotIn('delivery_ledger', regular)
        self.assertNotIn('LEDGER', regular_output)
        self.assertTrue(campaign_output.startswith(regular_output))
        del campaign['delivery_ledger']
        self.assertEqual(regular, campaign)

    def test_argument_exclusivity(self):  # F16
        self.cli(code=2)
        self.cli(self.runs, '--campaign', self.campaign, code=2)
        self.cli('--campaign', self.campaign, '--bundle', self.base, code=2)

    def test_non_target_test_edits_prevent_acceptance(self):  # F17
        self.attempt(changed=('tests/other.py',))
        ledger, _ = self.ledger()
        d = self.delivery(ledger)
        self.assertEqual(d['status'], 'failed')
        self.assertEqual(d['defects']['non_target_tests_changed'], ['tests/other.py'])

    def test_version_mix_includes_archives(self):  # F18
        main = self.attempt(self.archive(), tokens=10000)
        path = main.with_suffix('.meta.json')
        meta = json.loads(path.read_text())
        path.write_text(json.dumps(dict(meta, piSubagentsVersion='2')))
        self.attempt()
        ledger, output = self.ledger()
        self.assertIn('piSubagentsVersion', ledger['environment']['mixed'])
        self.assertIn('MIXED piSubagentsVersion: 1 (1), 2 (1)', output)

    def test_combined_planned_and_unplanned_deliveries(self):  # F20
        self.plan(('S3n', 1, ['A']))
        self.attempt()
        self.attempt(rid='S3n-B-1', tokens=1500000)
        self.attempt(rid='S3n-A-2', tokens=500000, passed=False)
        ledger, _ = self.ledger()
        totals = ledger['campaign_totals']
        self.assertEqual([totals[a] for a in ('deliveries', 'planned', 'unplanned', 'accepted',
                                             'accepted_planned', 'accepted_unplanned', 'not_accepted')], [3,1,2,2,1,1,1])
        self.assertEqual([totals[k]['actual']['amount'] for k in ('cost','cost_planned','cost_unplanned')], [6,2,4])
        self.assertEqual(totals['cost_per_accepted']['actual']['value'], 3)
        self.assertIn('B', ledger['arms'])
        self.assertFalse(self.delivery(ledger, 'S3n|B|1')['planned'])

    def test_observed_plan_and_malformed_identity(self):  # F21
        self.attempt(rid='malformed')
        ledger, _ = self.ledger()
        self.assertEqual(ledger['campaign']['planned_source'], 'observed')
        self.assertEqual(ledger['campaign_totals']['unplanned'], 0)
        self.assertIsNone(ledger['campaign_totals']['not_started'])
        self.assertTrue(self.delivery(ledger, '?|malformed')['identity_unparseable'])
        self.plan(('S3n', 1, ['A']))
        ledger, _ = self.ledger()
        self.assertFalse(self.delivery(ledger, '?|malformed')['planned'])

    def test_native_inline_receipt_without_bundle_is_only_lower_bound(self):
        self.native_attempt(self.archive(), freeze=False)
        ledger, _ = self.ledger()
        cost = self.delivery(ledger)['cost']['actual']
        self.assertAlmostEqual(cost['known_lower_bound'], 2.2)
        self.assertIsNone(cost['amount'])
        self.assertIn('native accounting: missing frozen child evidence', cost['unknown_items'])

    def test_archived_child_with_no_model_leaves_root_lower_bound(self):
        archive = self.archive()
        child = dict(agent='worker', exitCode=0, usage=usage(100000), index=0)
        event = dict(type='tool_execution_end', toolName='subagent', result=dict(
            details=dict(mode='single', results=[child], runId='known-run')))
        self.attempt(archive, mode='native', events=[root(1000000), event])
        ledger, _ = self.ledger()
        cost = self.delivery(ledger)['cost']['actual']
        self.assertEqual(cost['known_lower_bound'], 2)
        self.assertIsNone(cost['amount'])
        self.assertIn('native accounting: child model missing', cost['unknown_items'])

    def test_damaged_campaign_meta_and_eval_are_treated_as_missing(self):
        self.attempt()
        for path in (self.campaign/'campaign.json', self.runs/f'{RID}.eval.json'):
            path.write_text('{')
        ledger, _ = self.ledger()
        self.assertEqual(ledger['campaign']['planned_source'], 'observed')
        self.assertEqual(self.delivery(ledger)['status'], 'incomplete')
        (self.runs/f'{RID}.meta.json').write_text('{')
        ledger, _ = self.ledger()
        self.assertEqual(self.delivery(ledger)['status'], 'invalid')
        self.assertIn('metadata invalid', self.delivery(ledger)['cost']['actual']['unknown_items'])

    def test_archive_with_no_transcript_or_meta_and_misplaced_rid(self):
        archive = self.archive()
        (archive/'collection.log').touch()
        wrong = self.archive('S3n-B-2-20261129T130000')
        self.attempt(wrong)
        ledger, _ = self.ledger()
        self.assertEqual(ledger['attempts'][0]['cost']['actual']['unknown_items'],
                         ['execution unproven: archive without transcript or meta'])
        self.assertEqual(ledger['attempts'][1]['delivery_id'], DID)
        self.assertEqual(ledger['duplicates']['conflicts'][0]['reason'], 'misplaced attempt')


if __name__ == '__main__':
    unittest.main()
