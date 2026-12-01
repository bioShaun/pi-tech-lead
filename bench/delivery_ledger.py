"""Read existing campaign artifacts and aggregate delivery costs offline."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import median


RUN_ID = re.compile(r'^([A-Z]\d+[a-z]?)-(.+)-(\d+)$')
VOID_NAME = re.compile(r'^(?P<rid>.+?)-(?:attempt(?P<n>\d+)-)?(?P<ts>\d{8}T\d{6})$')
RETRY_LINE = re.compile(r'^\S+ (?P<rid>\S+) attempt=(?P<n>\d+)/\d+ (?P<msg>.*)$')
PRICING_BASES = ('actual', 'simulated')
SCOPE = {
    'attempts': 'current runs and archived void attempts in this campaign',
    'quality': 'current runs only',
    'unmetered': ['campaign health preflight', 'run health checks', 'offline RPC probes', 'evaluate tests'],
    'manual_intervention': 'nonempty resume archives and STOP archives only; other actions are unrecorded',
}


def read_object(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def timestamp(value):
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _retry_messages(path):
    messages = defaultdict(list)
    try:
        for line in path.read_text().splitlines():
            match = RETRY_LINE.fullmatch(line)
            if match:
                messages[match['rid'], match['n']].append(match['msg'])
    except (OSError, ValueError):
        pass
    return messages


def _pre_run_message(message):
    return message == 'model profile materialization failed' or message.startswith(
        ('native tool preflight failed (exit ', 'BLOCKED health '))


def _artifacts(directory):
    rids = defaultdict(dict)
    for suffix, kind in (('.jsonl', 'transcript'), ('.meta.json', 'meta_path')):
        for path in sorted(directory.glob('*' + suffix)):
            if path.is_file():
                rids[path.name[:-len(suffix)]][kind] = path
    return rids


def discover_attempts(campaign_dir):
    attempts, ignored, conflicts = [], [], []

    def add(directory, rid, paths, source, archive=None, proven_pre_run=False):
        transcript, meta_path = paths.get('transcript'), paths.get('meta_path')
        meta = (read_object(meta_path) or {}) if meta_path else {}
        if 'attempt' in meta and type(meta['attempt']) is int:
            attempt_no = meta['attempt']
        else:
            attempt_no = int(archive['n']) if archive and archive['n'] is not None else None
        if transcript:
            attempt_path = transcript
        elif source == 'runs':
            attempt_path = meta_path
        else:
            attempt_path = directory
        attempt_id = str(attempt_path.relative_to(campaign_dir))
        if archive and archive['rid'] != rid:
            conflicts.append(dict(reason='misplaced attempt', attempt_id=attempt_id,
                                  archive_rid=archive['rid'], rid=rid))
        unproven = None
        if not transcript and not proven_pre_run:
            if meta_path:
                unproven = 'execution unproven: meta without transcript'
            elif source == 'void-retry' and not any(directory.iterdir()):
                unproven = 'execution unproven: empty retry archive'
            else:
                unproven = 'execution unproven: archive without transcript or meta'
        attempts.append(dict(attempt_id=attempt_id, directory=directory, rid=rid, source=source,
                             attempt_no=attempt_no,
                             transcript_sha256=hashlib.sha256(transcript.read_bytes()).hexdigest() if transcript else None,
                             meta=meta,
                             eval=read_object(directory / (rid + '.eval.json')),
                             archive_time=archive['ts'] if archive else '',
                             ran_pi=True if transcript else False if proven_pre_run else None,
                             unproven=unproven))

    for rid, paths in _artifacts(campaign_dir / 'runs').items():
        add(campaign_dir / 'runs', rid, paths, 'runs')
    archives = [(directory, VOID_NAME.fullmatch(directory.name))
                for directory in sorted((campaign_dir / 'void').glob('*')) if directory.is_dir()]
    counts = Counter((match['rid'], match['n']) for _, match in archives if match and match['n'])
    retry_messages = _retry_messages(campaign_dir / 'RETRY')
    for directory, match in archives:
        source = ('void-retry' if match['n'] else 'void-resume') if match else 'void-other'
        empty = not any(directory.iterdir())
        if empty and source != 'void-retry':
            ignored.append(dict(path=str(directory.relative_to(campaign_dir)), source=source))
            continue
        if empty:
            key = match['rid'], match['n']
            messages = retry_messages[key]
            proven = counts[key] == len(messages) == 1 and _pre_run_message(messages[0])
        else:
            proven = False
        for rid, paths in (_artifacts(directory) or {match['rid'] if match else directory.name: {}}).items():
            add(directory, rid, paths, source, match, proven)

    def sort_key(attempt):
        start = timestamp(attempt['meta'].get('start'))
        archive_start = timestamp(attempt['archive_time'])
        return (attempt['source'] == 'runs', start if start is not None else
                archive_start if archive_start is not None else float('inf'),
                attempt['archive_time'], attempt['attempt_id'])

    return sorted(attempts, key=sort_key), ignored, conflicts


def _delivery_identity(rid):
    match = RUN_ID.fullmatch(rid)
    if not match:
        return f'?|{rid}', (None, None, None)
    task, arm, rep = match[1], match[2], int(match[3])
    return f'{task}|{arm}|{rep}', (task, arm, rep)


def _plan(meta):
    order = (meta or {}).get('order')
    if not isinstance(order, list):
        return None
    planned = {}
    for slot in order:
        if not isinstance(slot, dict):
            return None
        task, arms, rep = slot.get('task'), slot.get('arms'), slot.get('rep')
        if (not isinstance(task, str) or not task or type(rep) is not int or rep < 1
                or not isinstance(arms, list) or not all(isinstance(arm, str) and arm for arm in arms)):
            return None
        planned.update((f'{task}|{arm}|{rep}', (task, arm, rep)) for arm in arms)
    return planned


def _cost(lower_bound=0, unknown=()):
    return dict(complete=not unknown, amount=None if unknown else lower_bound,
                known_lower_bound=lower_bound, unknown_items=list(unknown))


def _combine(rows, simulated):
    rows = list(rows)
    costs = {}
    for basis in PRICING_BASES:
        if basis == 'simulated' and not simulated:
            costs[basis] = None
            continue
        selected = [row['cost'][basis] for row in rows]
        costs[basis] = _cost(sum(c['known_lower_bound'] for c in selected),
                             [item for c in selected for item in c['unknown_items']])
    return costs


def _per_accepted(cost, accepted):
    if cost is None:
        return None
    if not accepted:
        return dict(value=None, known_lower_bound=None, reason='no accepted deliveries')
    lower = cost['known_lower_bound'] / accepted
    return dict(value=lower if cost['complete'] else None, known_lower_bound=lower,
                reason=None if cost['complete'] else 'spend incomplete')


def _summarize(deliveries, simulated, observed):
    planned = [d for d in deliveries if d['planned']]
    unplanned = [d for d in deliveries if not d['planned']]
    accepted = [d for d in deliveries if d['status'] == 'accepted']
    cost = _combine(deliveries, simulated)

    def accepted_median(field):
        values = [d[field] for d in accepted]
        return median(values) if values and None not in values else None

    return dict(deliveries=len(deliveries), planned=len(planned), unplanned=len(unplanned),
                accepted=len(accepted), accepted_planned=sum(d['planned'] for d in accepted),
                accepted_unplanned=sum(not d['planned'] for d in accepted),
                not_accepted=len(deliveries)-len(accepted),
                not_started=None if observed else sum(d['status'] == 'not_started' for d in deliveries),
                attempts=sum(len(d['attempts']) for d in deliveries), cost=cost,
                cost_planned=_combine(planned, simulated), cost_unplanned=_combine(unplanned, simulated),
                cost_per_accepted={basis: _per_accepted(c, len(accepted)) for basis, c in cost.items()},
                median_pi_wall_accepted=accepted_median('pi_wall_seconds_sum'),
                median_span_accepted=accepted_median('span_seconds'))


def _integer_run_field(record, field):
    value = record.get(field)
    return value if type(value) is int else None


def _attempt_cost(record, unproven, receipts, receipt_conflicts, simulated):
    costs = {}
    for basis, prefix, total in (('actual', 'actual', 'actual_total_cost'), ('simulated', 'sim', 'total_cost')):
        if basis == 'simulated' and not simulated:
            costs[basis] = None
        elif not record:
            costs[basis] = _cost(unknown=[unproven] if unproven else [])
        else:
            items = record['unpriced_items']
            if basis == 'simulated':
                items = [item for item in items if not item.startswith('root model unpriced:')]
            elif record[total] is not None:
                items = [item for item in items if not item.startswith('role unpriced:')]
            lower = record[prefix + '_root_known_cost'] + sum(
                c[prefix + '_cost'] for c in receipts if c[prefix + '_cost'] is not None)
            costs[basis] = _cost(lower, items + receipt_conflicts)
    return costs


def _environment(attempts):
    environment = {'piVersion': Counter(), 'piSubagentsVersion': Counter(),
                   'pluginSha_by_arm': defaultdict(Counter), 'rootThinking_by_arm': defaultdict(Counter)}
    for attempt in attempts:
        meta = attempt['meta']
        arm = meta.get('arm') if isinstance(meta.get('arm'), dict) else {}
        for field in ('piVersion', 'piSubagentsVersion'):
            if isinstance(meta.get(field), str):
                environment[field][meta[field]] += 1
        name = _delivery_identity(attempt['rid'])[1][1]
        if name is not None:
            for field, value in (('pluginSha', meta.get('pluginSha')), ('rootThinking', arm.get('rootThinking'))):
                if isinstance(value, str):
                    environment[field + '_by_arm'][name][value] += 1
    environment['mixed'] = [field for field, counts in environment.items()
                            if (any(len(group) > 1 for group in counts.values())
                                if field.endswith('_by_arm') else len(counts) > 1)]
    return environment


def _delivery(delivery_id, identity, planned, entries, simulated):
    attempts = [attempt for attempt, _ in entries]
    unique = [attempt for attempt in attempts if attempt['duplicate_of'] is None]
    current = next(((attempt, ev) for attempt, ev in reversed(entries) if attempt['source'] == 'runs'), None)
    defects = ('target_failed', 'new_failures', 'non_target_tests_changed')
    ev = {}
    if current:
        final, frozen_eval = current
        ev = frozen_eval or {}
        if not final['valid'] or ev.get('valid') is False:
            status = 'invalid'
        elif not final['evaluated']:
            status = 'incomplete'
        elif final['passed'] is True and ev.get('non_target_tests_changed') == []:
            status = 'accepted'
        else:
            status = 'failed'
    else:
        status = 'abandoned' if attempts else 'not_started'
    walls = [a['pi_wall_seconds'] for a in unique]
    unknown_walls = walls.count(None)
    known_wall = sum(wall for wall in walls if wall is not None)
    timed = [a for a in unique if a['ran_pi'] is not False]
    starts = [timestamp(a['start']) for a in timed]
    span = None
    if starts and None not in starts and timed[-1]['pi_wall_seconds'] is not None:
        span = starts[-1] + timed[-1]['pi_wall_seconds'] - starts[0]
    child_times = [a['child_runtime_seconds'] for a in unique]
    task, arm, rep = identity
    roles = Counter(role for a in unique for role in a['roles'])
    return dict(delivery_id=delivery_id, task=task, arm=arm, rep=rep, planned=planned,
                identity_unparseable=task is None, status=status, attempts=[a['attempt_id'] for a in attempts],
                resume_archives=len({a['attempt_id'].split('/')[1] for a in attempts if a['source'] == 'void-resume'}),
                cost=_combine(unique, simulated), pi_wall_seconds_sum=None if unknown_walls else known_wall,
                pi_wall_seconds_known_lower_bound=known_wall, pi_wall_unknown_attempts=unknown_walls,
                span_seconds=span, child_runtime_seconds_sum=None if None in child_times else sum(child_times),
                defects={field: ev.get(field) for field in defects}, roles=dict(roles))


def build_ledger(attempt_records, ignored, conflicts, campaign_meta, weight, name, stop_archives, role_weight):
    simulated = weight != 'actual'
    planned = _plan(campaign_meta)
    observed = planned is None
    identities = {} if observed else dict(planned)
    attempts, transcripts, receipt_duplicates = [], [], []
    conflicts = list(conflicts)
    by_delivery = defaultdict(list)
    transcript_owner, receipts_by_key = {}, defaultdict(list)
    attempt_cost_inputs = []
    for source in attempt_records:
        record = source.get('record', {})
        attempt_id = source['attempt_id']
        delivery_id, identity = _delivery_identity(source['rid'])
        identities[delivery_id] = identity
        digest = source['transcript_sha256']
        duplicate_of = None
        if record.get('root_turns') and digest:
            duplicate_of = transcript_owner.get(digest)
            transcript_owner.setdefault(digest, attempt_id)
        ran_pi = source['ran_pi']
        evaluated = source['eval'] is not None
        attempt = dict(attempt_id=attempt_id, delivery_id=delivery_id, source=source['source'],
                       attempt_no=source['attempt_no'], start=source['meta'].get('start'),
                       transcript_sha256=digest, duplicate_of=duplicate_of, ran_pi=ran_pi,
                       valid=source.get('validity', {}).get('valid', False), evaluated=evaluated,
                       passed=source['eval'].get('pass') if evaluated else None,
                       exit=_integer_run_field(record, 'exit'),
                       pi_wall_seconds=0 if ran_pi is False else _integer_run_field(record, 'wall'))
        attempts.append(attempt)
        by_delivery[delivery_id].append((attempt, source['eval']))
        receipts = []
        if duplicate_of:
            transcripts.append(dict(attempt_id=attempt_id, duplicate_of=duplicate_of))
        else:
            for child in record.get('child_receipts', []):
                key = child['key']
                if key and key[0] in ('run-index', 'session'):
                    group = receipts_by_key[tuple(key)]
                    if group:
                        receipt_duplicates.append(dict(key=key, attempt_id=attempt_id,
                                                       duplicate_of=group[0][0]['attempt_id']))
                    else:
                        receipts.append(child)
                    group.append((attempt, child))
                else:
                    receipts.append(child)
        attempt_cost_inputs.append((attempt, record, source['unproven'], receipts))

    conflicting_keys = set()
    receipt_conflicts = defaultdict(list)
    for key, group in receipts_by_key.items():
        first_attempt, first = group[0]
        disagreements = [attempt['attempt_id'] for attempt, child in group[1:]
                         if (child['model'], child['usage']) != (first['model'], first['usage'])]
        if disagreements:
            conflicting_keys.add(key)
            conflicts.append(dict(reason='conflicting child receipt', key=list(key),
                                  attempt_id=first_attempt['attempt_id'], conflicting_attempts=disagreements))
            issue = f'native accounting: conflicting child receipt {list(key)}'
            for attempt, _ in group:
                receipt_conflicts[attempt['attempt_id']].append(issue)

    for attempt, record, unproven, receipts in attempt_cost_inputs:
        priced_receipts = [child for child in receipts if tuple(child['key'] or ()) not in conflicting_keys]
        attempt['cost'] = _attempt_cost({} if attempt['duplicate_of'] else record, unproven, priced_receipts,
                                        receipt_conflicts[attempt['attempt_id']], simulated)
        attempt['unpriced_items'] = list(dict.fromkeys(
            item for cost in attempt['cost'].values() if cost is not None for item in cost['unknown_items']))
        attempt['roles'] = [c['agent'] for c in receipts]
        durations = [c['duration_ms'] for c in receipts]
        unaccounted_child = record.get('delegates', 0) and not record['child_receipts']
        attempt['child_runtime_seconds'] = (None if attempt['ran_pi'] is None or None in durations or unaccounted_child
                                            else sum(durations) / 1000)

    deliveries = [_delivery(did, identity, observed or did in planned, by_delivery[did], simulated)
                  for did, identity in sorted(identities.items())]
    for attempt in attempts:
        del attempt['roles']
    arms, task_arms = defaultdict(list), defaultdict(list)
    for delivery in deliveries:
        if delivery['arm'] is not None:
            arms[delivery['arm']].append(delivery)
            task_arms[f"{delivery['task']}|{delivery['arm']}"].append(delivery)
    meta = campaign_meta or {}
    method = role_weight['description'] if role_weight else 'Root repriced; children at executed-model prices'
    return dict(scope=SCOPE, campaign=dict(name=meta.get('name') or name,
                planned_source='observed' if observed else 'campaign.json.order', retry_policy=meta.get('retryPolicy'),
                stop_archives=stop_archives), pricing=dict(actual='prices.json models[executed model]',
                simulated=dict(weight=weight, method=method) if simulated else None),
                attempts=attempts, deliveries=deliveries,
                arms={group: _summarize(rows, simulated, observed) for group, rows in sorted(arms.items())},
                task_arms={group: _summarize(rows, simulated, observed) for group, rows in sorted(task_arms.items())},
                campaign_totals=_summarize(deliveries, simulated, observed),
                duplicates=dict(transcripts=transcripts, child_receipts=receipt_duplicates, conflicts=conflicts),
                pre_run_attempts=sum(a['ran_pi'] is False for a in attempts),
                unproven_attempts=sum(a['ran_pi'] is None for a in attempts), ignored_empty_dirs=ignored,
                environment=_environment(attempt_records))


def _display_cost(cost):
    if cost['complete']:
        return f"${cost['amount']:.4f}"
    return f"UNKNOWN (known lower bound ${cost['known_lower_bound']:.4f}; {len(cost['unknown_items'])} unknown items)"


def _display_unit(unit):
    if unit['value'] is not None:
        return f"${unit['value']:.4f}"
    if unit['known_lower_bound'] is None:
        return 'NA (no accepted deliveries)'
    return f"UNKNOWN (known lower bound ${unit['known_lower_bound']:.4f} per accepted)"


def _display_seconds(value):
    return 'NA' if value is None else f'{value:g}'


def print_ledger(ledger):
    count = len(ledger['attempts'])
    duplicates = len(ledger['duplicates']['transcripts'])
    print(f"LEDGER attempts={count} unique={count-duplicates} duplicate_transcripts={duplicates} "
          f"pre_run={ledger['pre_run_attempts']} unproven={ledger['unproven_attempts']} "
          f"ignored_empty_dirs={len(ledger['ignored_empty_dirs'])}")
    for d in ledger['deliveries']:
        actual, sim = d['cost']['actual'], d['cost']['simulated']
        simulated = f" sim({ledger['pricing']['simulated']['weight']})={_display_cost(sim)}" if sim else ''
        wall = _display_seconds(d['pi_wall_seconds_sum'])
        unknown = d['pi_wall_unknown_attempts']
        if unknown and any(a['delivery_id'] == d['delivery_id'] and a['duplicate_of'] is None
                           and a['pi_wall_seconds'] is not None for a in ledger['attempts']):
            wall = f">={d['pi_wall_seconds_known_lower_bound']:g} ({unknown} unknown)"
        print(f"DELIVERY {d['task']} {d['arm']} {d['rep']}: status={d['status']} planned={'yes' if d['planned'] else 'no'} "
              f"attempts={len(d['attempts'])} actual={_display_cost(actual)}{simulated} pi_wall={wall} "
              f"span={_display_seconds(d['span_seconds'])} child_runtime={_display_seconds(d['child_runtime_seconds_sum'])}")
    for label, summary in [(f'ARM {arm}', rows) for arm, rows in ledger['arms'].items()] + [('CAMPAIGN', ledger['campaign_totals'])]:
        print(f"{label}: deliveries={summary['deliveries']} planned={summary['planned']} unplanned={summary['unplanned']} "
              f"accepted={summary['accepted']} (planned {summary['accepted_planned']}, unplanned {summary['accepted_unplanned']}) "
              f"not_accepted={summary['not_accepted']} not_started={_display_seconds(summary['not_started'])} "
              f"actual={_display_cost(summary['cost']['actual'])} planned_actual={_display_cost(summary['cost_planned']['actual'])} "
              f"unplanned_actual={_display_cost(summary['cost_unplanned']['actual'])} "
              f"per_accepted={_display_unit(summary['cost_per_accepted']['actual'])}")
    environment = ledger['environment']
    for field in environment['mixed']:
        groups = environment[field] if field.endswith('_by_arm') else {'': environment[field]}
        for arm, counts in sorted(groups.items()):
            if len(counts) > 1:
                detail = ', '.join(f'{value} ({count})' for value, count in sorted(counts.items()))
                print(f"MIXED {field}{' ' + arm if arm else ''}: {detail}")
