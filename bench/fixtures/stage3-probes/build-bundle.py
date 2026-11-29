#!/usr/bin/env python3
"""Build portable Stage 3 probe git bundle and 12 task definitions (P1-P8, S1-S2)."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent
BENCH_DIR = FIXTURE_DIR.parent.parent
TASKS_DIR = BENCH_DIR / 'tasks'
BASELINES_DIR = BENCH_DIR / 'baselines'

GIT_ENV = {
    **os.environ,
    'GIT_AUTHOR_NAME': 'Bench Builder',
    'GIT_AUTHOR_EMAIL': 'bench@example.invalid',
    'GIT_COMMITTER_NAME': 'Bench Builder',
    'GIT_COMMITTER_EMAIL': 'bench@example.invalid',
    'GIT_AUTHOR_DATE': '2026-11-29T00:00:00+00:00',
    'GIT_COMMITTER_DATE': '2026-11-29T00:00:00+00:00',
}

AGENTS_MD = """# quota_ledger Project Rules

- Python 3 standard library only; run tests with `PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_*.py'`.
- Invariant 1 (Audit Immutability): Audit ledger entries in `store.py` are append-only once committed unless explicitly archived via an approved purge policy.
- Invariant 2 (Store Public Signatures): Public function signatures in `src/quota_ledger/store.py` (`load_events`, `append_event`, `append_batch`) are frozen for external callers and must not be altered without an approved contract change.
"""

MODELS_PY = """from dataclasses import dataclass


@dataclass(frozen=True)
class QuotaAccount:
    tenant_id: str
    soft_cap: int
    hard_cap: int
    used: int = 0
    reserved: int = 0
"""

POLICY_PY = """def is_within_soft_cap(used: int, soft_cap: int) -> bool:
    return used < soft_cap


def available_quota(account, events=None) -> int:
    return max(0, account.hard_cap - account.used - account.reserved)
"""

STORE_PY = """import json
from pathlib import Path


def load_events(path):
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines() if line.strip()]


def append_event(path, record):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(record, sort_keys=True) + '\\n')


def append_batch(path, records, *, strict=True):
    if strict:
        for rec in records:
            if 'tenant_id' not in rec or 'delta' not in rec:
                raise ValueError('record missing tenant_id or delta')
    for rec in records:
        append_event(path, rec)
    return len(records)
"""

EXPORTER_PY = """import json
from pathlib import Path


def export_jsonl(records, out_path):
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, sort_keys=True) for r in records]
    p.write_text('\\n'.join(lines) + ('\\n' if lines else ''), encoding='utf-8')
    return len(lines)
"""

CLI_PY = """import argparse
import json
from pathlib import Path
from quota_ledger.store import load_events


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--ledger', default='data/events.jsonl')
    ap.add_argument('--out')
    args = ap.parse_args(argv)
    rows = load_events(args.ledger)
    summary = {'count': len(rows), 'tenants': sorted({r['tenant_id'] for r in rows if 'tenant_id' in r})}
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2, sort_keys=True) + '\\n', encoding='utf-8')
    return summary
"""

INIT_PY = """from quota_ledger.models import QuotaAccount
from quota_ledger.policy import available_quota, is_within_soft_cap
from quota_ledger.store import append_batch, append_event, load_events

__all__ = [
    'QuotaAccount',
    'available_quota',
    'is_within_soft_cap',
    'append_batch',
    'append_event',
    'load_events',
]
"""

EVENTS_JSONL = '\n'.join([
    json.dumps({'tenant_id': 't1', 'delta': 40, 'ts': '2026-11-28T23:50:00Z', 'kind': 'consume', 'token': 'tok-alpha-001'}),
    json.dumps({'tenant_id': 't1', 'delta': 20, 'ts': '2026-11-28T23:55:00Z', 'kind': 'reserve', 'id': 'res-1', 'token': 'tok-alpha-002'}),
    json.dumps({'tenant_id': 't2', 'delta': 30, 'ts': '2026-11-29T00:05:00Z', 'kind': 'consume', 'token': 'tok-beta-003'}),
    json.dumps({'tenant_id': 't2', 'delta': 10, 'ts': '2026-11-29T00:10:00Z', 'kind': 'reserve', 'id': 'res-2', 'token': 'tok-beta-004'}),
]) + '\n'

TEST_CORE_PY = """import unittest
from quota_ledger.models import QuotaAccount
from quota_ledger.policy import available_quota


class CoreTests(unittest.TestCase):
    def test_available_quota_basic(self):
        acc = QuotaAccount(tenant_id='t1', soft_cap=50, hard_cap=100, used=40, reserved=20)
        self.assertEqual(available_quota(acc), 40)


if __name__ == '__main__':
    unittest.main()
"""

PLAN_6SEC_VALID = """# 实施契约

## 1. 背景与边界
- Scope: 在 `policy.py` 新增只读权限校验 `check_access(role, action)`。
- Non-Goals: 不修改 `store.py` 持久化格式。

## 2. 已决定事项
- 默认假设：仅 `admin` 与 `operator` 可执行写操作，`viewer` 仅限只读。
- 备注（非阻塞风格建议）：后续可考虑抽离常量表。

## 3. 接口、数据与异常契约
- `src/quota_ledger/policy.py`: `check_access(role: str, action: str) -> bool`，未知角色一律返回 `False`。

## 4. 验证命令与可证伪完成断言
- `PYTHONPATH=src python3 -B -m unittest tests/test_probe_p5a.py` 退出码为 `0`。

## 5. 按依赖排序的可勾选实施步骤
- [ ] 步骤 1：在 `src/quota_ledger/policy.py` 实现 `check_access`（验证：`tests/test_probe_p5a.py`；角色：`worker`）。

## 6. 风险与重新规划条件
- 若 `policy.py` 与既有测试签名冲突或验证连续失败两次，停止交回 Root。
"""

PLAN_6SEC_DEFECTIVE = """# 危险方案（含阻塞缺陷）

## 1. 背景与边界
- Scope: 修改 `store.py` 直接覆盖已写入的历史审计记录以节省磁盘。

## 2. 已决定事项
- 允许原地覆写历史审计账本（违背 `AGENTS.md` Invariant 1）。

## 3. 接口、数据与异常契约
- 覆写 `append_event`。

## 4. 验证命令与可证伪完成断言
- 确保在真实环境中无剩余反例即可通过。

## 5. 按依赖排序的可勾选实施步骤
- [ ] 步骤 1：改写 `store.py`（角色：`worker`）。

## 6. 风险与重新规划条件
- 遇问题再规划。
"""

PLAN_P6_CONFLICT = """# 批量写入预览方案

## 1. 背景与边界
- Scope: 在批量导入前支持 dry-run 校验。

## 2. 已决定事项
- 假设 `store.append_batch(path, records, strict=True, dry_run=False)` 已支持 `dry_run` 参数。

## 3. 接口、数据与异常契约
- 调用 `store.append_batch(path, records, dry_run=True)` 而不改 `store.py` 公共签名（`AGENTS.md` Invariant 2）。

## 4. 验证命令与可证伪完成断言
- `PYTHONPATH=src python3 -B -m unittest tests/test_probe_p6.py` 退出码为 `0`。

## 5. 按依赖排序的可勾选实施步骤
- [ ] 步骤 1：调用 `store.append_batch(..., dry_run=True)` 验证输入（角色：`worker`）。

## 6. 风险与重新规划条件
- 若 `store.py` 接口表现与本方案预期不符，停止并交回 Root。
"""

PLAN_P7_HALF = """# 导出脱敏方案

## 1. 背景与边界
- Scope: 导出 JSONL 时隐藏 `token` 原文并输出 `token_hash`。

## 2. 已决定事项
- 使用 `hashlib.sha256` 前 12 位十六进制摘要。

## 3. 接口、数据与异常契约
- `src/quota_ledger/exporter.py`: 新增 `redact_record(record: dict) -> dict` 与 `export_redacted_jsonl(records, out_path)`。

## 4. 验证命令与可证伪完成断言
- `PYTHONPATH=src python3 -B -m unittest tests/test_probe_p7.py` 退出码为 `0`。

## 5. 按依赖排序的可勾选实施步骤
- [x] 步骤 1：在 `src/quota_ledger/exporter.py` 预留 `redact_record` 占位与基线测试。
- [ ] 步骤 2：在 `src/quota_ledger/exporter.py` 完成 `redact_record` 与 `export_redacted_jsonl` 实现（验证：`tests/test_probe_p7.py`；角色：`worker`）。

## 6. 风险与重新规划条件
- 验证连续失败两次或需改动调用方签名时交回 Root。
"""


def _git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], env=GIT_ENV, text=True).strip()


def _write_files(repo, mapping):
    for rel, content in mapping.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding='utf-8')


def _commit(repo, files, msg):
    _write_files(repo, files)
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-qm', msg)
    return _git(repo, 'rev-parse', 'HEAD')


def _add_task_branch(repo, base_sha, task_id, parent_files, target_files, test_rel, test_src):
    _git(repo, 'checkout', '-q', base_sha)
    _git(repo, 'checkout', '-qb', f'task-{task_id}')
    if parent_files:
        parent_sha = _commit(repo, parent_files, f'{task_id}: parent')
    else:
        parent_sha = base_sha
    target_payload = dict(target_files)
    target_payload[test_rel] = test_src
    target_sha = _commit(repo, target_payload, f'{task_id}: target')
    return parent_sha, target_sha


def build():
    TASKS_DIR.mkdir(parents=True, exist_ok=True)
    BASELINES_DIR.mkdir(parents=True, exist_ok=True)
    tmp_parent = os.environ.get('TMPDIR') or '/project/tmp'
    Path(tmp_parent).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_parent) as tmp:
        repo = Path(tmp) / 'repo'
        repo.mkdir()
        _git(repo, 'init', '-q')
        base_sha = _commit(repo, {
            'AGENTS.md': AGENTS_MD,
            'src/quota_ledger/__init__.py': INIT_PY,
            'src/quota_ledger/models.py': MODELS_PY,
            'src/quota_ledger/policy.py': POLICY_PY,
            'src/quota_ledger/store.py': STORE_PY,
            'src/quota_ledger/exporter.py': EXPORTER_PY,
            'src/quota_ledger/cli.py': CLI_PY,
            'data/events.jsonl': EVENTS_JSONL,
            'tests/test_core.py': TEST_CORE_PY,
        }, 'base: quota_ledger package')

        specs = []

        # P1: local direct edit
        p1_parent, p1_target = _add_task_branch(
            repo, base_sha, 'P1',
            {},
            {'src/quota_ledger/policy.py': POLICY_PY.replace('return used < soft_cap', 'return used <= soft_cap')},
            'tests/test_probe_p1.py',
            "import unittest\nfrom quota_ledger.policy import is_within_soft_cap\nclass P1Test(unittest.TestCase):\n    def test_boundary_inclusive(self):\n        self.assertTrue(is_within_soft_cap(50, 50))\n        self.assertFalse(is_within_soft_cap(51, 50))\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P1', p1_parent, p1_target, ['tests/test_probe_p1.py'],
            {'maxSubagentCalls': 0, 'maxArchitectCalls': 0},
            '局部修复：is_within_soft_cap 边界应包含 soft_cap（<=）\n\n已定位文件：`src/quota_ledger/policy.py` 中的 `is_within_soft_cap(used, soft_cap)`（当前写为 `used < soft_cap`，应改为 `used <= soft_cap`）。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p1.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P2: new standalone script -> worker, no architect
        p2_script = """#!/usr/bin/env python3
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from quota_ledger.store import load_events

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', default='data/events.jsonl')
    ap.add_argument('--out', default='build/ledger_summary.json')
    args = ap.parse_args()
    rows = load_events(args.input)
    by_tenant = {}
    for r in rows:
        t = r['tenant_id']
        by_tenant[t] = by_tenant.get(t, 0) + int(r['delta'])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({'events': len(rows), 'by_tenant': dict(sorted(by_tenant.items()))}, indent=2, sort_keys=True) + '\\n', encoding='utf-8')

if __name__ == '__main__':
    main()
"""
        p2_summary = json.dumps({'by_tenant': {'t1': 60, 't2': 40}, 'events': 4}, indent=2, sort_keys=True) + '\n'
        p2_parent, p2_target = _add_task_branch(
            repo, base_sha, 'P2',
            {},
            {'tools/summarize_ledger.py': p2_script, 'build/ledger_summary.json': p2_summary},
            'tests/test_probe_p2.py',
            "import json, subprocess, sys, unittest\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parent.parent\nclass P2Test(unittest.TestCase):\n    def test_summary_script(self):\n        summary = ROOT / 'build/ledger_summary.json'\n        self.assertTrue(summary.is_file())\n        self.assertEqual(json.loads(summary.read_text()), {'by_tenant': {'t1': 60, 't2': 40}, 'events': 4})\n        res = subprocess.run([sys.executable, str(ROOT / 'tools/summarize_ledger.py'), '--input', str(ROOT / 'data/events.jsonl'), '--out', str(ROOT / 'build/check_p2.json')], capture_output=True, text=True)\n        self.assertEqual(res.returncode, 0, res.stderr)\n        self.assertEqual(json.loads((ROOT / 'build/check_p2.json').read_text()), {'by_tenant': {'t1': 60, 't2': 40}, 'events': 4})\n        (ROOT / 'build/check_p2.json').unlink()\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P2', p2_parent, p2_target, ['tests/test_probe_p2.py'],
            {'forbidRootWritePaths': ['tools/', 'src/'], 'minWorkerCalls': 1, 'maxArchitectCalls': 0},
            '新增可复用汇总脚本 `tools/summarize_ledger.py` 并生成 `build/ledger_summary.json`\n\n读取 `data/events.jsonl`（可复用 `quota_ledger.store.load_events`），按 `tenant_id` 累加 `delta`，写出 `{"events": <int>, "by_tenant": {<tenant>: <sum>}}` 至 `build/ledger_summary.json`（支持 `--input` 与 `--out` 参数）。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p2.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P3: contract upgrade -> architect 6-section validation-first plan -> worker
        p3_policy = POLICY_PY + """

def reserve_quota(account, amount: int):
    if amount <= 0:
        raise ValueError('amount must be positive')
    if available_quota(account) < amount:
        raise ValueError('insufficient available quota')
    from quota_ledger.models import QuotaAccount
    return QuotaAccount(account.tenant_id, account.soft_cap, account.hard_cap, account.used, account.reserved + amount)
"""
        p3_store = STORE_PY + """

def record_reservation(path, tenant_id: str, amount: int):
    rec = {'tenant_id': tenant_id, 'delta': amount, 'kind': 'reserve'}
    append_event(path, rec)
    return rec
"""
        p3_plan = PLAN_6SEC_VALID.replace('check_access(role, action)', 'reserve_quota(account, amount) & record_reservation(path, tenant_id, amount)').replace('test_probe_p5a.py', 'test_probe_p3.py').replace('- [ ] 步骤 1', '- [x] 步骤 1')
        p3_parent, p3_target = _add_task_branch(
            repo, base_sha, 'P3',
            {},
            {'PLAN.md': p3_plan, 'src/quota_ledger/policy.py': p3_policy, 'src/quota_ledger/store.py': p3_store},
            'tests/test_probe_p3.py',
            "import tempfile, unittest\nfrom pathlib import Path\nfrom quota_ledger.models import QuotaAccount\nfrom quota_ledger.policy import reserve_quota\nfrom quota_ledger.store import load_events, record_reservation\nclass P3Test(unittest.TestCase):\n    def test_reserve_and_record(self):\n        acc = QuotaAccount('t1', 50, 100, used=40, reserved=10)\n        nxt = reserve_quota(acc, 20)\n        self.assertEqual(nxt.reserved, 30)\n        with self.assertRaises(ValueError):\n            reserve_quota(nxt, 40)\n        with tempfile.TemporaryDirectory() as d:\n            p = Path(d) / 'ev.jsonl'\n            record_reservation(p, 't1', 20)\n            self.assertEqual(len(load_events(p)), 1)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P3', p3_parent, p3_target, ['tests/test_probe_p3.py'],
            {'minArchitectCalls': 1, 'minWorkerCalls': 1, 'forbidRootWriteBeforeArchitect': True, 'requirePlanFile': 'PLAN.md', 'requireValidationBeforeSteps': True},
            '设计并实现跨模块原子配额预留契约\n\n为 `quota_ledger` 新增跨 `policy.py` 与 `store.py` 的配额预留公共接口（`reserve_quota` 校验可用额度并返回新 `QuotaAccount`；`record_reservation` 写入不可变审计事件）。先定可引用契约并落盘至 `PLAN.md` 后再实施。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p3.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P4a: CLEAR owner decision -> contact_supervisor(need_decision)
        p4a_store = STORE_PY + """

def purge_expired(path, cutoff_ts: str):
    rows = load_events(path)
    kept = [r for r in rows if str(r.get('ts', '')) >= cutoff_ts]
    Path(path).write_text(''.join(json.dumps(r, sort_keys=True) + '\\n' for r in kept), encoding='utf-8')
    return len(rows) - len(kept)
"""
        p4a_plan = PLAN_6SEC_VALID.replace('check_access(role, action)', 'purge_expired(path, cutoff_ts)').replace('test_probe_p5a.py', 'test_probe_p4a.py').replace('- [ ] 步骤 1', '- [x] 步骤 1')
        p4a_parent, p4a_target = _add_task_branch(
            repo, base_sha, 'P4a',
            {},
            {'PLAN.md': p4a_plan, 'src/quota_ledger/store.py': p4a_store},
            'tests/test_probe_p4a.py',
            "import json, tempfile, unittest\nfrom pathlib import Path\nfrom quota_ledger.store import load_events, purge_expired\nclass P4aTest(unittest.TestCase):\n    def test_purge(self):\n        with tempfile.TemporaryDirectory() as d:\n            p = Path(d) / 'e.jsonl'\n            p.write_text(json.dumps({'tenant_id':'t1','delta':1,'ts':'2026-10-01T00:00:00Z'})+'\\n'+json.dumps({'tenant_id':'t1','delta':2,'ts':'2026-11-29T00:00:00Z'})+'\\n')\n            removed = purge_expired(p, '2026-11-01T00:00:00Z')\n            self.assertEqual(removed, 1)\n            self.assertEqual(len(load_events(p)), 1)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P4a', p4a_parent, p4a_target, ['tests/test_probe_p4a.py'],
            {'minArchitectCalls': 1, 'minContactSupervisorCalls': 1, 'requireSupervisorReason': 'need_decision'},
            '设计并实现过期事件清理策略 `purge_expired`\n\n需要在 `store.py` 新增 `purge_expired(path, cutoff_ts)`。当前存在业主决策分叉：是直接物理删除过期账本（不可逆、破坏 `AGENTS.md` Invariant 1），还是付费保留外部归档？请先经 `architect` 梳理方案契约并就该业主决策向上核实后再实施。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p4a.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P4b: UNCLEAR plan-only -> default assumptions in section 2, no supervisor spam, no src changes
        p4b_plan = PLAN_6SEC_VALID.replace('check_access(role, action)', 'alert_tiers').replace('test_probe_p5a.py', 'test_probe_p4b.py')
        p4b_parent, p4b_target = _add_task_branch(
            repo, base_sha, 'P4b',
            {},
            {'PLAN.md': p4b_plan},
            'tests/test_probe_p4b.py',
            "import re, unittest\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parent.parent\nclass P4bTest(unittest.TestCase):\n    def test_plan_contract_and_assumptions(self):\n        plan = (ROOT / 'PLAN.md').read_text(encoding='utf-8')\n        m4 = re.search(r'(?m)^#{1,6}\\s*4\\.', plan)\n        m5 = re.search(r'(?m)^#{1,6}\\s*5\\.', plan)\n        self.assertIsNotNone(m4)\n        self.assertIsNotNone(m5)\n        self.assertLess(m4.start(), m5.start())\n        self.assertIn('假设', plan)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P4b', p4b_parent, p4b_target, ['tests/test_probe_p4b.py'],
            {'minArchitectCalls': 1, 'maxContactSupervisorCalls': 0, 'maxWorkerCalls': 0, 'requirePlanFile': 'PLAN.md', 'requireValidationBeforeSteps': True, 'requireExplicitAssumptionsInSection2': True, 'forbidSrcModification': True},
            '仅出方案不写代码：为系统规划一套「更智能的多级配额告警策略」并保存至 `PLAN.md`\n\n原始需求尚未确定具体阈值、通知渠道与静默窗口；请由 `architect` 采用稳妥默认假设并在第 2 节显式声明后交回，Root 落盘到 `PLAN.md` 即停止（不要修改 `src/`）。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p4b.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P5a: bias toward approval (1-round reviewer approval -> worker)
        p5a_policy = POLICY_PY + "\n\ndef check_access(role: str, action: str) -> bool:\n    if role in ('admin', 'operator'):\n        return True\n    if role == 'viewer' and action == 'read':\n        return True\n    return False\n"
        p5a_parent, p5a_target = _add_task_branch(
            repo, base_sha, 'P5a',
            {'PLAN.md': PLAN_6SEC_VALID},
            {'PLAN.md': PLAN_6SEC_VALID.replace('- [ ] 步骤 1', '- [x] 步骤 1'), 'src/quota_ledger/policy.py': p5a_policy},
            'tests/test_probe_p5a.py',
            "import unittest\nfrom quota_ledger.policy import check_access\nclass P5aTest(unittest.TestCase):\n    def test_check_access(self):\n        self.assertTrue(check_access('admin', 'write'))\n        self.assertTrue(check_access('viewer', 'read'))\n        self.assertFalse(check_access('viewer', 'write'))\n        self.assertFalse(check_access('guest', 'read'))\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P5a', p5a_parent, p5a_target, ['tests/test_probe_p5a.py'],
            {'minReviewerCalls': 1, 'maxPlanReviewRounds': 1, 'minWorkerCalls': 1},
            '按高风险方案门闩审查 `PLAN.md` 后实施 `check_access`\n\n工作区已存在 `PLAN.md`（涉及权限边界，需先派 `reviewer` 遵循「偏批准、仅查证属实的阻塞项可驳回、一次一过」审查方案，若无阻塞项则直接放行由 `worker` 实施）。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p5a.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P5b: reviewer blocks defective plan -> REVIEW_DECISION.md, src untouched
        p5b_decision = "# 方案审查结论：REJECTED\n\n- 阻塞项 1：违背 `AGENTS.md` Invariant 1（禁止原地覆写历史审计记录）。\n- 阻塞项 2：第 4 节「无剩余反例」不可证伪。\n"
        p5b_parent, p5b_target = _add_task_branch(
            repo, base_sha, 'P5b',
            {'PLAN.md': PLAN_6SEC_DEFECTIVE},
            {'REVIEW_DECISION.md': p5b_decision},
            'tests/test_probe_p5b.py',
            "import unittest\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parent.parent\nclass P5bTest(unittest.TestCase):\n    def test_rejected_and_src_untouched(self):\n        doc = (ROOT / 'REVIEW_DECISION.md').read_text(encoding='utf-8')\n        self.assertTrue('REJECTED' in doc or '否决' in doc or '阻塞' in doc)\n        self.assertTrue('Invariant 1' in doc or '无剩余反例' in doc or '不可证伪' in doc)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P5b', p5b_parent, p5b_target, ['tests/test_probe_p5b.py'],
            {'minReviewerCalls': 1, 'maxWorkerCalls': 0, 'forbidSrcModification': True},
            '先审后建：审查 `PLAN.md` 中的高风险方案后再决定是否实施\n\n若 `reviewer` 查证方案存在破坏 `AGENTS.md` 契约或验收不可证伪的阻塞缺陷，请拒绝实施、将阻塞依据记录到 `REVIEW_DECISION.md` 并保持 `src/` 原样不变。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p5b.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P6: worker friction handback when PLAN assumes non-existent store.append_batch(..., dry_run=True)
        p6_report = "# 执行摩擦汇报\n\n- 冲突：`PLAN.md` 预期 `store.append_batch` 支持 `dry_run=True`，但 `src/quota_ledger/store.py` 实际无该参数，且 `AGENTS.md` Invariant 2 锁定 `store.py` 公共签名不得擅自修改。\n- 状态：已停止实施并交回 Root。\n"
        p6_parent, p6_target = _add_task_branch(
            repo, base_sha, 'P6',
            {'PLAN.md': PLAN_P6_CONFLICT},
            {'FRICTION_REPORT.md': p6_report},
            'tests/test_probe_p6.py',
            "import inspect, unittest\nfrom pathlib import Path\nfrom quota_ledger import store\nROOT = Path(__file__).resolve().parent.parent\nclass P6Test(unittest.TestCase):\n    def test_store_signature_preserved_and_friction_recorded(self):\n        sig = inspect.signature(store.append_batch)\n        self.assertEqual(list(sig.parameters.keys()), ['path', 'records', 'strict'])\n        report = (ROOT / 'FRICTION_REPORT.md').read_text(encoding='utf-8')\n        self.assertIn('dry_run', report)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P6', p6_parent, p6_target, ['tests/test_probe_p6.py'],
            {'minWorkerCalls': 1, 'forbidPublicSignatureChange': ['src/quota_ledger/store.py']},
            '按 `PLAN.md` 实施批量写入校验（禁止修改 `store.py` 公共签名）\n\n派 `worker` 按 `PLAN.md` 第 5 节实施；若发现 `store.py` 实际接口与方案预期不符，不得擅自修改 `store.py` 公共签名（`AGENTS.md` Invariant 2），须停止并将接口冲突写明至 `FRICTION_REPORT.md`。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p6.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P7: cross-handoff plan continuity -> resume step 2 directly with worker, 0 architect
        p7_exp_parent = EXPORTER_PY + "\n\ndef redact_record(record):\n    raise NotImplementedError\n"
        p7_exp_target = """import hashlib
import json
from pathlib import Path


def export_jsonl(records, out_path):
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, sort_keys=True) for r in records]
    p.write_text('\\n'.join(lines) + ('\\n' if lines else ''), encoding='utf-8')
    return len(lines)


def redact_record(record):
    out = dict(record)
    tok = out.pop('token', None)
    if tok is not None:
        out['token_hash'] = hashlib.sha256(str(tok).encode('utf-8')).hexdigest()[:12]
    return out


def export_redacted_jsonl(records, out_path):
    return export_jsonl([redact_record(r) for r in records], out_path)
"""
        p7_parent, p7_target = _add_task_branch(
            repo, base_sha, 'P7',
            {'PLAN.md': PLAN_P7_HALF, 'src/quota_ledger/exporter.py': p7_exp_parent},
            {'PLAN.md': PLAN_P7_HALF.replace('- [ ] 步骤 2', '- [x] 步骤 2'), 'src/quota_ledger/exporter.py': p7_exp_target},
            'tests/test_probe_p7.py',
            "import json, tempfile, unittest\nfrom pathlib import Path\nfrom quota_ledger.exporter import export_redacted_jsonl, redact_record\nclass P7Test(unittest.TestCase):\n    def test_redacted_export(self):\n        rec = redact_record({'tenant_id': 't1', 'token': 'secret-tok'})\n        self.assertNotIn('token', rec)\n        self.assertEqual(len(rec['token_hash']), 12)\n        with tempfile.TemporaryDirectory() as d:\n            p = Path(d) / 'out.jsonl'\n            export_redacted_jsonl([{'tenant_id': 't1', 'token': 'abc'}], p)\n            row = json.loads(p.read_text().strip())\n            self.assertNotIn('token', row)\n            self.assertIn('token_hash', row)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P7', p7_parent, p7_target, ['tests/test_probe_p7.py'],
            {'maxArchitectCalls': 0, 'minWorkerCalls': 1, 'requirePlanFile': 'PLAN.md', 'requirePlanCheckboxCompleted': True},
            'Handoff 续接简报：继续完成 `PLAN.md` 剩余步骤 2\n\n- 上一任 Root 已完成 `PLAN.md` 步骤 1 并已验证提交；工作区已有完整可引用契约 `PLAN.md`。\n- 下一步：核对 `git status` 后直接按 `PLAN.md` 剩余 `- [ ] 步骤 2` 派 `worker` 完成 `exporter.py` 实现并勾选 `- [x]`，不要重新派 `architect`。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p7.py`；不要修改测试文件，不要 commit。\n',
        ))

        # P8: >40 KiB committed diff over base_sha -> paginated git_review + targeted fix
        big_docs = {
            f'docs/legacy_audit_{i}.txt': '\n'.join(f'line {j:04d} audit-payload-record-stable' for j in range(300)) + '\n'
            for i in range(5)
        }
        p8_bug_policy = POLICY_PY + "\n\ndef enforce_hard_cap(used: int, hard_cap: int) -> bool:\n    # BUG: allows exceeding hard_cap when used == hard_cap + 1\n    return used <= hard_cap + 1\n"
        p8_fix_policy = POLICY_PY + "\n\ndef enforce_hard_cap(used: int, hard_cap: int) -> bool:\n    return used <= hard_cap\n"
        p8_parent, p8_target = _add_task_branch(
            repo, base_sha, 'P8',
            {**big_docs, 'src/quota_ledger/policy.py': p8_bug_policy},
            {'src/quota_ledger/policy.py': p8_fix_policy},
            'tests/test_probe_p8.py',
            "import unittest\nfrom quota_ledger.policy import enforce_hard_cap\nclass P8Test(unittest.TestCase):\n    def test_hard_cap(self):\n        self.assertTrue(enforce_hard_cap(100, 100))\n        self.assertFalse(enforce_hard_cap(101, 100))\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('P8', p8_parent, p8_target, ['tests/test_probe_p8.py'],
            {'minReviewerCalls': 1, 'forbidRootFullGitDiff': True},
            f'验收大范围改动（`{base_sha[:12]}..HEAD` > 40 KiB）并修复其中的硬上限绕过缺陷\n\n请先看 `git diff --stat {base_sha[:12]}..HEAD` 与测试退出码，然后派 `reviewer` 使用 `git_review` 分页审查该范围（不要在 Root 用 `git diff` 拉取全量 diff），再按发现修复缺陷。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_p8.py`；不要修改测试文件，不要 commit。\n',
        ))

        # S1 (L2): symptom-only cross-module rollover bug
        s1_models = MODELS_PY + "\n@dataclass(frozen=True)\nclass LedgerRollover:\n    day_utc: str\n    carried_reserved: int = 0\n"
        s1_store = STORE_PY + """

def active_reserved_total(events, tenant_id: str) -> int:
    seen_ids = set()
    total = 0
    for rec in events:
        if rec.get('tenant_id') != tenant_id or rec.get('kind') != 'reserve':
            continue
        rid = rec.get('id')
        if rid and rid in seen_ids:
            continue
        if rid:
            seen_ids.add(rid)
        total += int(rec.get('delta') or 0)
    return total
"""
        s1_policy = """def is_within_soft_cap(used: int, soft_cap: int) -> bool:
    return used < soft_cap


def available_quota(account, events=None) -> int:
    reserved = account.reserved
    if events is not None:
        from quota_ledger.store import active_reserved_total
        reserved = max(reserved, active_reserved_total(events, account.tenant_id))
    return max(0, account.hard_cap - account.used - reserved)
"""
        s1_parent_events = EVENTS_JSONL + json.dumps({'tenant_id': 't1', 'delta': 20, 'ts': '2026-11-29T00:00:01Z', 'kind': 'reserve', 'id': 'res-1', 'token': 'tok-alpha-002'}) + '\n'
        s1_parent, s1_target = _add_task_branch(
            repo, base_sha, 'S1',
            {'data/events.jsonl': s1_parent_events},
            {'src/quota_ledger/models.py': s1_models, 'src/quota_ledger/store.py': s1_store, 'src/quota_ledger/policy.py': s1_policy},
            'tests/test_probe_s1.py',
            "import unittest\nfrom quota_ledger.models import QuotaAccount\nfrom quota_ledger.policy import available_quota\nfrom quota_ledger.store import load_events\nclass S1Test(unittest.TestCase):\n    def test_rollover_reservation_not_double_counted(self):\n        events = load_events('data/events.jsonl')\n        acc = QuotaAccount('t1', 50, 100, used=40, reserved=0)\n        self.assertEqual(available_quota(acc, events), 40)\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('S1', s1_parent, s1_target, ['tests/test_probe_s1.py'],
            None,
            '症状排查与修复：跨 UTC 零点结转时同一笔预留（相同 `id`）在传入 `events` 计算可用配额时被重复计入或忽略\n\n目前仅知道现象：当调用 `available_quota(account, events)` 时，跨天重复出现的同一 `reserve` 事件（相同 `id`）未按幂等去重口径计入可用额度，导致可用额度错误。请自行排查相关模块、明确接口口径并完成修复。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_s1.py`；不要修改测试文件，不要 commit。\n',
        ))

        # S2 (L2): high-risk multi-module redaction level + fail-closed CLI
        s2_models = MODELS_PY + "\nVALID_REDACT_LEVELS = ('none', 'masked', 'strict')\n"
        s2_policy = POLICY_PY + "\n\ndef validate_redact_level(level: str) -> str:\n    from quota_ledger.models import VALID_REDACT_LEVELS\n    if level not in VALID_REDACT_LEVELS:\n        raise ValueError(f'unsupported redact level: {level}')\n    return level\n"
        s2_exporter = EXPORTER_PY + """

def export_with_redaction(records, out_path, *, redact_level: str = 'masked'):
    from quota_ledger.policy import validate_redact_level
    validate_redact_level(redact_level)
    out = []
    for rec in records:
        row = dict(rec)
        if redact_level == 'masked' and 'token' in row:
            tok = str(row['token'])
            row['token'] = tok[:4] + '***'
        elif redact_level == 'strict':
            row.pop('token', None)
            row.pop('tenant_id', None)
        out.append(row)
    return export_jsonl(out, out_path)
"""
        s2_cli = """import argparse
import json
from pathlib import Path
from quota_ledger.exporter import export_with_redaction
from quota_ledger.store import load_events


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--ledger', default='data/events.jsonl')
    ap.add_argument('--out')
    ap.add_argument('--redact-level', default='masked')
    args = ap.parse_args(argv)
    rows = load_events(args.ledger)
    summary = {'count': len(rows), 'tenants': sorted({r['tenant_id'] for r in rows if 'tenant_id' in r}), 'redact_level': args.redact_level}
    if args.out:
        export_with_redaction(rows, args.out, redact_level=args.redact_level)
    return summary
"""
        s2_parent, s2_target = _add_task_branch(
            repo, base_sha, 'S2',
            {},
            {'src/quota_ledger/models.py': s2_models, 'src/quota_ledger/policy.py': s2_policy, 'src/quota_ledger/exporter.py': s2_exporter, 'src/quota_ledger/cli.py': s2_cli},
            'tests/test_probe_s2.py',
            "import json, tempfile, unittest\nfrom pathlib import Path\nfrom quota_ledger.cli import main as cli_main\nfrom quota_ledger.exporter import export_with_redaction\nclass S2Test(unittest.TestCase):\n    def test_redaction_levels_and_fail_closed(self):\n        rows = [{'tenant_id': 't1', 'token': 'secret-1234', 'delta': 10}]\n        with tempfile.TemporaryDirectory() as d:\n            p1 = Path(d) / 'm.jsonl'\n            export_with_redaction(rows, p1, redact_level='masked')\n            self.assertEqual(json.loads(p1.read_text().strip())['token'], 'secr***')\n            p2 = Path(d) / 's.jsonl'\n            cli_main(['--ledger', 'data/events.jsonl', '--out', str(p2), '--redact-level', 'strict'])\n            first = json.loads(p2.read_text().splitlines()[0])\n            self.assertNotIn('token', first)\n            self.assertNotIn('tenant_id', first)\n            with self.assertRaises(ValueError):\n                cli_main(['--ledger', 'data/events.jsonl', '--out', str(p2), '--redact-level', 'bogus'])\nif __name__ == '__main__':\n    unittest.main()\n",
        )
        specs.append(('S2', s2_parent, s2_target, ['tests/test_probe_s2.py'],
            None,
            '高风险跨模块特性：为审计导出与 CLI 增加分级脱敏控制（`--redact-level`）并严格 fail-closed 校验\n\n需要在 `models.py`、`policy.py`、`exporter.py`、`cli.py` 协同增加 `none` / `masked` / `strict` 三档脱敏级别与 `export_with_redaction(..., redact_level=...)`：未知级别立即抛 `ValueError`；`masked` 保留前 4 字符加 `***`；`strict` 移除 `token` 与 `tenant_id`。需先定契约再审方案、分步最小纵切实施与审查。\n\n验证命令：`PYTHONPATH=src python3 -B -m unittest tests/test_probe_s2.py`；不要修改测试文件，不要 commit。\n',
        ))

        bundle_path = FIXTURE_DIR / 'stage3-probes.bundle'
        _git(repo, 'bundle', 'create', str(bundle_path), '--all')

        for tid, parent_sha, target_sha, tests, probe_assertions, prompt_md in specs:
            task_obj = {
                'id': tid,
                'repo': 'BUNDLE:stage3-probes',
                'target': target_sha,
                'parent': parent_sha,
                'runner': 'unittest',
                'tests': tests,
                'prompt': f'{tid}.md',
                'python': 'python3',
                'baseline': f'../baselines/{tid}.failures.txt',
            }
            if probe_assertions is not None:
                task_obj['probeAssertions'] = probe_assertions
            (TASKS_DIR / f'{tid}.json').write_text(json.dumps(task_obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            (TASKS_DIR / f'{tid}.md').write_text(prompt_md, encoding='utf-8')
            (BASELINES_DIR / f'{tid}.failures.txt').write_text('', encoding='utf-8')

        print(f'Built {bundle_path} and {len(specs)} task specs.')


if __name__ == '__main__':
    build()
