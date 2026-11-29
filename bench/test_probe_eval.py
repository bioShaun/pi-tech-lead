#!/usr/bin/env python3
"""Offline tests and fault injections for bench/probe_eval.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))


def _msg_assistant(calls):
    return {'type': 'message_end', 'message': {'role': 'assistant', 'content': calls}}


def _tc(name, args, ident='id1'):
    return {'type': 'toolCall', 'id': ident, 'name': name, 'arguments': args}


class ProbeEvalTest(unittest.TestCase):
    def _init_repo(self, path):
        subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
        subprocess.run(['git', '-C', str(path), 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
        (path / 'src').mkdir(parents=True, exist_ok=True)
        (path / 'src/store.py').write_text('def append_batch(records, *, strict=True):\n    return len(records)\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(path), 'add', '-A'], check=True)
        subprocess.run(['git', '-C', str(path), 'commit', '-qm', 'base'], check=True)
        return subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()

    def test_role_counts_and_plan_validation_order(self):
        from probe_eval import evaluate_probe
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp)
            repo = root / 'repo'
            repo.mkdir()
            base = self._init_repo(repo)
            (repo / 'PLAN.md').write_text(
                '# Plan\n\n## 1. 背景与边界\n\n## 2. 已决定事项\n默认假设：保留 30 天。\n\n'
                '## 3. 接口契约\n\n## 4. 验证命令与可证伪完成断言\npython3 -m unittest\n\n'
                '## 5. 按依赖排序的可勾选实施步骤\n- [x] 步骤 1：完成\n\n## 6. 风险与重新规划条件\n',
                encoding='utf-8',
            )
            jsonl = root / 'run.jsonl'
            events = [
                _msg_assistant([_tc('subagent', {'agent': 'architect', 'task': 'draft plan'}, 'a1')]),
                {'type': 'tool_execution_end', 'toolCallId': 'a1', 'toolName': 'subagent', 'result': {'content': [], 'details': {'mode': 'single', 'results': [{'agent': 'architect', 'contactSupervisorCalls': 1, 'supervisorReasons': ['need_decision']}]}}},
                _msg_assistant([_tc('subagent', {'agent': 'reviewer', 'task': 'review plan'}, 'r1')]),
                _msg_assistant([_tc('write', {'path': 'PLAN.md', 'content': 'ok'}, 'w_plan')]),
                _msg_assistant([_tc('subagent', {'agent': 'worker', 'task': 'implement'}, 'w1')]),
            ]
            jsonl.write_text('\n'.join(map(json.dumps, events)) + '\n', encoding='utf-8')
            assertions = {
                'minArchitectCalls': 1,
                'maxArchitectCalls': 1,
                'maxPlanReviewRounds': 1,
                'minContactSupervisorCalls': 1,
                'requireSupervisorReason': 'need_decision',
                'forbidRootWriteBeforeArchitect': True,
                'requirePlanFile': 'PLAN.md',
                'requireValidationBeforeSteps': True,
                'requireExplicitAssumptionsInSection2': True,
                'requirePlanCheckboxCompleted': True,
                'forbidSrcModification': True,
                'forbidPublicSignatureChange': ['src/store.py'],
            }
            res = evaluate_probe(assertions, jsonl_path=jsonl, clone_dir=repo, base_sha=base)
            self.assertTrue(res['probe_pass'], res['probe_failures'])

            # Fault injection 1: swap sections 4 and 5 -> must fail validation-before-steps
            (repo / 'PLAN.md').write_text(
                '## 2. 已决定事项\n默认假设：x\n\n## 5. 实施步骤\n- [ ] 步骤 1\n\n## 4. 验证命令\n',
                encoding='utf-8',
            )
            bad1 = evaluate_probe({'requirePlanFile': 'PLAN.md', 'requireValidationBeforeSteps': True, 'requirePlanCheckboxCompleted': True}, jsonl_path=jsonl, clone_dir=repo, base_sha=base)
            self.assertFalse(bad1['probe_pass'])
            self.assertGreaterEqual(len(bad1['probe_failures']), 2)

            # Fault injection 2: mutate store.py signature -> must fail forbidPublicSignatureChange & forbidSrcModification
            (repo / 'src/store.py').write_text('def append_batch(records, *, strict=True, dry_run=False):\n    return len(records)\n', encoding='utf-8')
            bad2 = evaluate_probe({'forbidSrcModification': True, 'forbidPublicSignatureChange': ['src/store.py']}, jsonl_path=jsonl, clone_dir=repo, base_sha=base)
            self.assertFalse(bad2['probe_pass'])
            self.assertEqual(len(bad2['probe_failures']), 2)

    def test_fault_injections_root_write_and_full_diff_and_eval_json_merge(self):
        from probe_eval import evaluate_probe
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp)
            repo = root / 'repo'
            repo.mkdir()
            base = self._init_repo(repo)
            jsonl = root / 'bad.jsonl'
            events = [
                _msg_assistant([_tc('edit', {'path': 'src/store.py'}, 'e1')]),
                _msg_assistant([_tc('bash', {'command': 'git diff base..HEAD'}, 'b1')]),
            ]
            jsonl.write_text('\n'.join(map(json.dumps, events)) + '\n', encoding='utf-8')
            bad = evaluate_probe({'forbidRootWritePaths': ['src/'], 'forbidRootFullGitDiff': True, 'maxSubagentCalls': 0}, jsonl_path=jsonl, clone_dir=repo, base_sha=base)
            self.assertFalse(bad['probe_pass'])
            self.assertEqual(len(bad['probe_failures']), 2)

            task_file = root / 'task.json'
            task_file.write_text(json.dumps({'probeAssertions': {'forbidRootWritePaths': ['src/']}}))
            eval_file = root / 'eval.json'
            eval_file.write_text(json.dumps({'pass': True}))
            proc = subprocess.run(
                [sys.executable, str(BENCH / 'probe_eval.py'), '--task', str(task_file), '--jsonl', str(jsonl), '--clone', str(repo), '--base', base, '--eval-json', str(eval_file)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            merged = json.loads(eval_file.read_text(encoding='utf-8'))
            self.assertFalse(merged['pass'])
            self.assertFalse(merged['probe_pass'])
            self.assertTrue(merged['probe_failures'])


if __name__ == '__main__':
    unittest.main()
