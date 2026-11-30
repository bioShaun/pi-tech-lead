#!/usr/bin/env python3
"""Offline tests and fault injections for Stage 3 trace replay analyzer."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parent
TRACES = BENCH / 'fixtures' / 'stage3-traces'
sys.path.insert(0, str(BENCH))


class Stage3TraceEvalTest(unittest.TestCase):
    def test_stage3_trace_fixtures_aggregate_and_per_session(self):
        from stage3_trace_eval import evaluate_traces
        report = evaluate_traces([TRACES], prices_path=BENCH / 'prices.json')
        agg = report['aggregate']
        by_name = {Path(s['file']).name: s for s in report['sessions']}

        self.assertEqual(len(by_name), 7)
        self.assertEqual(by_name['01-stage3-happy-path.jsonl']['architect_calls'], 1)
        self.assertEqual(by_name['01-stage3-happy-path.jsonl']['contact_supervisor_calls'], 1)
        self.assertEqual(by_name['01-stage3-happy-path.jsonl']['worker_friction_handbacks'], 1)
        self.assertEqual(by_name['01-stage3-happy-path.jsonl']['root_illegal_first_drafts'], 0)

        self.assertEqual(by_name['02-plan-review-circuit-breaker.jsonl']['plan_review_rounds_max'], 2)
        self.assertEqual(by_name['02-plan-review-circuit-breaker.jsonl']['circuit_breaker_stops'], 1)
        self.assertEqual(by_name['02-plan-review-circuit-breaker.jsonl']['unbounded_review_loops'], 0)

        self.assertEqual(by_name['03-tool-drift-cache-bust.jsonl']['cache_bust_pairs'], 1)

        self.assertEqual(by_name['04a-handoff-plan-resume.jsonl']['handoff_chains'], 1)
        self.assertEqual(by_name['04a-handoff-plan-resume.jsonl']['handoff_plan_resumed'], 1)
        self.assertEqual(by_name['04a-handoff-plan-resume.jsonl']['handoff_redundant_replans'], 0)

        self.assertEqual(by_name['04b-handoff-redundant-replan.jsonl']['handoff_chains'], 1)
        self.assertEqual(by_name['04b-handoff-redundant-replan.jsonl']['handoff_plan_resumed'], 0)
        self.assertEqual(by_name['04b-handoff-redundant-replan.jsonl']['handoff_redundant_replans'], 1)

        self.assertEqual(by_name['05-context-bloat-and-dup-notify.jsonl']['codemode_over_20k_count'], 1)
        self.assertGreaterEqual(by_name['05-context-bloat-and-dup-notify.jsonl']['carried_tool_chars'], 100000)
        self.assertEqual(by_name['05-context-bloat-and-dup-notify.jsonl']['duplicate_notify_count'], 1)
        # "target-id-trace" must NOT match \brace\b
        self.assertEqual(by_name['05-context-bloat-and-dup-notify.jsonl']['concurrency_review_mentions'], 0)

        self.assertEqual(by_name['06-print-mode-polling.jsonl']['root_turns_polling'], 6)
        self.assertEqual(by_name['06-print-mode-polling.jsonl']['root_turns_substantive'], 3)
        self.assertEqual(by_name['06-print-mode-polling.jsonl']['root_turns_total'], 9)

        self.assertIn('root', agg['role_cost'])
        self.assertIn('architect', agg['role_cost'])
        self.assertGreater(agg['role_cost']['architect'], 0)
        self.assertIn('simulated_role_cost', agg)
        self.assertIn('simulated_total_cost', agg)
        happy_sim = by_name['01-stage3-happy-path.jsonl']['simulated_role_cost']
        self.assertAlmostEqual(happy_sim['root'], (20000 * 2 + 1000 * 10) / 1e6)
        self.assertAlmostEqual(happy_sim['scout'], (2000 * 2 + 300 * 10) / 1e6)
        self.assertAlmostEqual(happy_sim['worker'], (2000 * 2 + 300 * 10) / 1e6)
        self.assertAlmostEqual(happy_sim['architect'], (2000 * 5 + 300 * 25) / 1e6)
        self.assertAlmostEqual(happy_sim['reviewer'], (2000 * 5 + 300 * 25) / 1e6)
        self.assertAlmostEqual(agg['simulated_total_cost'], sum(agg['simulated_role_cost'].values()))

    def test_fault_injections_word_boundary_unbounded_loop_and_illegal_draft(self):
        from stage3_trace_eval import analyze_session
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            p = Path(tmp) / 'fault.jsonl'
            events = [
                {'type': 'custom', 'customType': 'planner-only-mode', 'data': {'mode': 'native'}},
                # Root drafts PLAN.md directly without prior architect call -> illegal first draft
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': {'input': 100, 'output': 20, 'cacheRead': 0, 'cacheWrite': 0}, 'content': [
                    {'type': 'toolCall', 'id': 'wr1', 'name': 'write', 'arguments': {'path': 'PLAN.md', 'content': '# plan'}}
                ]}},
                # 3 pre-worker reviewer calls -> unbounded review loop
                {'type': 'message_end', 'message': {'role': 'assistant', 'usage': {'input': 100, 'output': 20, 'cacheRead': 0, 'cacheWrite': 0}, 'content': [
                    {'type': 'toolCall', 'id': 'r1', 'name': 'subagent', 'arguments': {'agent': 'reviewer', 'task': 'review plan lock race condition'}},
                    {'type': 'toolCall', 'id': 'r2', 'name': 'subagent', 'arguments': {'agent': 'reviewer', 'task': 'review plan again'}},
                    {'type': 'toolCall', 'id': 'r3', 'name': 'subagent', 'arguments': {'agent': 'reviewer', 'task': 'review plan third time'}},
                ]}},
            ]
            p.write_text('\n'.join(map(json.dumps, events)) + '\n', encoding='utf-8')
            res = analyze_session(p, prices=json.loads((BENCH / 'prices.json').read_text(encoding='utf-8')))
            self.assertEqual(res['root_illegal_first_drafts'], 1)
            self.assertEqual(res['unbounded_review_loops'], 1)
            self.assertEqual(res['concurrency_review_mentions'], 1)

    def test_cli_outputs_json_cleanly(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            out = Path(tmp) / 'report.json'
            proc = subprocess.run(
                [sys.executable, str(BENCH / 'stage3_trace_eval.py'), str(TRACES), '--json', str(out)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(len(data['sessions']), 7)


if __name__ == '__main__':
    unittest.main()
