#!/usr/bin/env python3
"""Deterministic Stage 3 offline JSONL trace analyzer (zero LLM API calls)."""
import argparse
import json
import re
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))
from native_results import model_key

FIELDS = ('input', 'output', 'cacheRead', 'cacheWrite')
CONCURRENCY_RE = re.compile(r'(?i)(?:\brace\b|并发|锁协议|互斥|deadlock|mutex|rwlock)')
PLAN_FILE_RE = re.compile(r'(?i)(?:^|/)(?:PLAN|.*-plan|spec)\.md$')
FRICTION_RE = re.compile(r'(?i)(?:验证连续失败两次|接口与预期不符|未敲定的设计选择|friction_handback|STOPPED_FRICTION|cannot proceed without changing)')
CIRCUIT_BREAKER_RE = re.compile(r'(?i)(?:连续\s*2\s*轮审查未过|停止自转|交回用户|circuit.?breaker)')


def _price(usage, model_name, prices):
    models = (prices or {}).get('models') or {}
    key = model_key(model_name)
    if not key or key not in models or not isinstance(usage, dict):
        return 0.0
    p = models[key]
    return sum((usage.get(k) or 0) * p[short] for k, short in zip(FIELDS, ('in', 'out', 'cacheRead', 'cacheWrite'))) / 1e6


def _sim_price(usage, role_name, prices, role_weight='stage3'):
    if not isinstance(usage, dict):
        return 0.0
    rw = ((prices or {}).get('roleWeights') or {}).get(role_weight) or {}
    tier = rw.get('root') if role_name == 'root' else (rw.get('roles') or {}).get(role_name)
    p = ((prices or {}).get('weights') or {}).get(tier) if tier else None
    if not p:
        return 0.0
    return sum((usage.get(k) or 0) * p[short] for k, short in zip(FIELDS, ('in', 'out', 'cacheRead', 'cacheWrite'))) / 1e6


def _extract_text(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ''
    parts = []
    for item in content:
        if isinstance(item, dict) and item.get('type') == 'text':
            parts.append(str(item.get('text') or ''))
    return '\n'.join(parts)


def _norm(text):
    return re.sub(r'\s+', ' ', str(text)).strip().lower()


def _has_dup_notify(text):
    if 'Return:' not in text or 'Child outputs:' not in text:
        return False
    ret_part, child_part = text.split('Child outputs:', 1)
    ret_norm = _norm(ret_part.split('Return:', 1)[1])
    child_norm = _norm(child_part)
    if len(ret_norm) < 50 or len(child_norm) < 50:
        return False
    for idx in range(0, len(ret_norm) - 49, 10):
        chunk = ret_norm[idx:idx + 50]
        if chunk in child_norm:
            return True
    return False


def _is_polling_only(tool_calls):
    if not tool_calls:
        return False
    for tc in tool_calls:
        name = tc.get('name')
        args = tc.get('arguments') if isinstance(tc.get('arguments'), dict) else {}
        if name == 'subagent_supervisor':
            continue
        if name == 'subagent' and args.get('action') in ('status', 'list'):
            continue
        return False
    return True


def analyze_session(path, prices=None):
    path = Path(path)
    events = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
            if isinstance(ev, dict):
                events.append(ev)
        except (ValueError, TypeError):
            continue

    architect_calls = 0
    architect_seen = False
    root_illegal_first_drafts = 0
    contact_supervisor_calls = 0
    worker_friction_handbacks = 0
    plan_review_rounds = 0
    plan_review_rounds_max = 0
    circuit_breaker_stops = 0
    unbounded_review_loops = 0
    worker_started = False

    handoff_chains = 0
    handoff_plan_resumed = 0
    handoff_redundant_replans = 0
    handoff_has_plan_ref = False

    root_turns_total = 0
    root_turns_polling = 0
    root_turns_substantive = 0
    cache_bust_pairs = 0
    codemode_over_20k_count = 0
    carried_tool_chars = 0
    duplicate_notify_count = 0
    concurrency_review_mentions = 0

    role_usage = {r: {k: 0 for k in FIELDS} for r in ('root', 'architect', 'scout', 'worker', 'reviewer')}
    role_cost = {r: 0.0 for r in role_usage}
    simulated_role_cost = {r: 0.0 for r in role_usage}

    tool_results_for_carry = []
    prev_warm_ts = None
    prev_warm_model = None
    saw_tools_removed = False

    for ev in events:
        etype = ev.get('type')
        if etype == 'custom' and ev.get('customType') == 'handoff-resume':
            data = ev.get('data') or {}
            handoff_chains += 1
            if data.get('planRef') or 'PLAN.md' in str(data.get('brief', '')):
                handoff_has_plan_ref = True
        if etype == 'system' and ev.get('toolsRemoved'):
            saw_tools_removed = True

        if etype == 'tool_execution_end' and ev.get('toolName') == 'subagent':
            details = (ev.get('result') or {}).get('details') or {}
            for row in details.get('results') or []:
                if not isinstance(row, dict):
                    continue
                agent = row.get('agent')
                usage = row.get('usage') or {}
                model = row.get('model')
                if agent in role_usage and isinstance(usage, dict):
                    for k in FIELDS:
                        role_usage[agent][k] += int(usage.get(k) or 0)
                    role_cost[agent] += _price(usage, model, prices)
                    simulated_role_cost[agent] += _sim_price(usage, agent, prices)
                if agent == 'architect':
                    cs = int(row.get('contactSupervisorCalls') or 0)
                    contact_supervisor_calls += cs
                if agent == 'worker' and FRICTION_RE.search(str(row.get('output') or '')):
                    worker_friction_handbacks += 1

        if etype != 'message_end':
            continue
        msg = ev.get('message') or {}
        role = msg.get('role')
        if role == 'custom' and msg.get('customType') == 'subagent-notify':
            if _has_dup_notify(str(msg.get('content') or '')):
                duplicate_notify_count += 1
            continue
        if role == 'toolResult':
            tname = msg.get('toolName') or msg.get('name') or ''
            text = _extract_text(msg.get('content'))
            if tname == 'codemode' and len(text) > 20000:
                codemode_over_20k_count += 1
            if tname == 'subagent':
                details = msg.get('details') or {}
                for row in details.get('results') or []:
                    if isinstance(row, dict) and row.get('agent') == 'worker' and FRICTION_RE.search(text):
                        worker_friction_handbacks += 1
            tool_results_for_carry.append((root_turns_total, len(text)))
            continue
        if role != 'assistant':
            continue

        root_turns_total += 1
        usage = msg.get('usage') or {}
        model = msg.get('model') or ''
        for k in FIELDS:
            role_usage['root'][k] += int(usage.get(k) or 0)
        role_cost['root'] += _price(usage, model, prices)
        simulated_role_cost['root'] += _sim_price(usage, 'root', prices)

        ts = ev.get('timestamp')
        inp = int(usage.get('input') or 0)
        cr = int(usage.get('cacheRead') or 0)
        if prev_warm_ts is not None and cr == 0 and inp >= 20000 and model == prev_warm_model:
            if (ts is None or (ts - prev_warm_ts) <= 300) and saw_tools_removed:
                cache_bust_pairs += 1
        if cr >= 20000:
            prev_warm_ts = ts
            prev_warm_model = model
            saw_tools_removed = False

        content = msg.get('content') or []
        text = _extract_text(content)
        if CIRCUIT_BREAKER_RE.search(text):
            circuit_breaker_stops += 1

        tool_calls = [c for c in content if isinstance(c, dict) and c.get('type') == 'toolCall']
        if _is_polling_only(tool_calls):
            root_turns_polling += 1
        else:
            root_turns_substantive += 1

        for tc in tool_calls:
            name = tc.get('name')
            args = tc.get('arguments') if isinstance(tc.get('arguments'), dict) else {}
            if name in ('write', 'edit') and PLAN_FILE_RE.search(str(args.get('path') or '')):
                if not architect_seen and not handoff_has_plan_ref:
                    root_illegal_first_drafts += 1
            if name == 'contact_supervisor':
                contact_supervisor_calls += 1
            if name == 'subagent' and isinstance(args.get('agent'), str) and 'action' not in args:
                agent = args['agent']
                task = str(args.get('task') or '')
                if agent == 'architect':
                    architect_calls += 1
                    architect_seen = True
                    if handoff_has_plan_ref:
                        handoff_redundant_replans += 1
                elif agent == 'worker':
                    worker_started = True
                    if handoff_has_plan_ref and handoff_redundant_replans == 0:
                        handoff_plan_resumed += 1
                elif agent == 'reviewer':
                    if CONCURRENCY_RE.search(task):
                        concurrency_review_mentions += 1
                    if not worker_started:
                        plan_review_rounds += 1
                        plan_review_rounds_max = max(plan_review_rounds_max, plan_review_rounds)

    if plan_review_rounds_max > 2:
        unbounded_review_loops += 1

    for turn_at, chars in tool_results_for_carry:
        carried_tool_chars += chars * max(0, root_turns_total - turn_at)

    return {
        'file': str(path),
        'architect_sessions': 1 if architect_calls > 0 else 0,
        'architect_calls': architect_calls,
        'root_illegal_first_drafts': root_illegal_first_drafts,
        'contact_supervisor_calls': contact_supervisor_calls,
        'handoff_chains': handoff_chains,
        'handoff_plan_resumed': handoff_plan_resumed,
        'handoff_redundant_replans': handoff_redundant_replans,
        'plan_review_rounds_max': plan_review_rounds_max,
        'circuit_breaker_stops': circuit_breaker_stops,
        'unbounded_review_loops': unbounded_review_loops,
        'worker_friction_handbacks': worker_friction_handbacks,
        'root_turns_total': root_turns_total,
        'root_turns_polling': root_turns_polling,
        'root_turns_substantive': root_turns_substantive,
        'cache_bust_pairs': cache_bust_pairs,
        'codemode_over_20k_count': codemode_over_20k_count,
        'carried_tool_chars': carried_tool_chars,
        'duplicate_notify_count': duplicate_notify_count,
        'concurrency_review_mentions': concurrency_review_mentions,
        'role_usage': role_usage,
        'role_cost': role_cost,
        'simulated_role_cost': simulated_role_cost,
    }


def evaluate_traces(inputs, prices_path=BENCH / 'prices.json'):
    prices = json.loads(Path(prices_path).read_text(encoding='utf-8')) if prices_path else {}
    files = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            files.extend(sorted(p.glob('*.jsonl')))
        elif p.is_file():
            files.append(p)
    sessions = [analyze_session(f, prices=prices) for f in files]
    sum_keys = (
        'architect_sessions', 'architect_calls', 'root_illegal_first_drafts',
        'contact_supervisor_calls', 'handoff_chains', 'handoff_plan_resumed',
        'handoff_redundant_replans', 'circuit_breaker_stops', 'unbounded_review_loops',
        'worker_friction_handbacks', 'root_turns_total', 'root_turns_polling',
        'root_turns_substantive', 'cache_bust_pairs', 'codemode_over_20k_count',
        'carried_tool_chars', 'duplicate_notify_count', 'concurrency_review_mentions',
    )
    agg = {k: sum(s[k] for s in sessions) for k in sum_keys}
    agg['plan_review_rounds_max'] = max((s['plan_review_rounds_max'] for s in sessions), default=0)
    agg['role_cost'] = {
        r: sum(s['role_cost'][r] for s in sessions)
        for r in ('root', 'architect', 'scout', 'worker', 'reviewer')
    }
    agg['simulated_role_cost'] = {
        r: sum(s['simulated_role_cost'][r] for s in sessions)
        for r in ('root', 'architect', 'scout', 'worker', 'reviewer')
    }
    agg['simulated_total_cost'] = sum(agg['simulated_role_cost'].values())
    return {'sessions': sessions, 'aggregate': agg}


def main(argv=None):
    ap = argparse.ArgumentParser(description='Evaluate Stage 3 offline JSONL traces')
    ap.add_argument('inputs', nargs='+')
    ap.add_argument('--prices', default=str(BENCH / 'prices.json'))
    ap.add_argument('--json', dest='json_out')
    args = ap.parse_args(argv)
    report = evaluate_traces(args.inputs, prices_path=args.prices)
    agg = report['aggregate']
    print(f"sessions={len(report['sessions'])} architect_calls={agg['architect_calls']} circuit_breakers={agg['circuit_breaker_stops']} unbounded_loops={agg['unbounded_review_loops']} cache_busts={agg['cache_bust_pairs']} carried_chars={agg['carried_tool_chars']}")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
