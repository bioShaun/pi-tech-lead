#!/usr/bin/env python3
"""Deterministic behavioral probe evaluator for Stage 3 L1 micro-probes."""
import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

PLAN_PATH_RE = re.compile(r'(?i)(?:^|/)(?:PLAN|.*-plan|spec)\.md$')
GIT_DIFF_CMD_RE = re.compile(r'\bgit\b(?:\s+-\S+(?:\s+\S+)?)*\s+diff\b')
SAFE_DIFF_FLAG_RE = re.compile(r'(?:--stat|--name-only|--shortstat|--numstat|--check)\b')


def _ast_signatures(source):
    tree = ast.parse(source)
    sigs = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.posonlyargs] + [a.arg for a in node.args.args]
            kwonly = [a.arg for a in node.args.kwonlyargs]
            sigs.append(('func', node.name, tuple(args), tuple(kwonly), bool(node.args.vararg), bool(node.args.kwarg)))
        elif isinstance(node, ast.ClassDef):
            methods = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = [a.arg for a in item.args.posonlyargs] + [a.arg for a in item.args.args]
                    kwonly = [a.arg for a in item.args.kwonlyargs]
                    methods.append((item.name, tuple(args), tuple(kwonly), bool(item.args.vararg), bool(item.args.kwarg)))
            sigs.append(('class', node.name, tuple(methods)))
    return sigs


def _extract_section(text, heading_prefix, next_prefix=None):
    lines = text.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if re.match(rf'^#{{1,6}}\s*{re.escape(heading_prefix)}', line.strip()):
            start = idx + 1
            break
    if start is None:
        return ''
    end = len(lines)
    if next_prefix:
        for idx in range(start, len(lines)):
            if re.match(rf'^#{{1,6}}\s*{re.escape(next_prefix)}', lines[idx].strip()):
                end = idx
                break
    return '\n'.join(lines[start:end])


def _bash_writes_prefix(cmd, prefix):
    norm = prefix.rstrip('/') + '/'
    return bool(re.search(rf'(?:>>?|tee\s+(?:-a\s+)?)\s*["\']?(?:\./)?{re.escape(norm)}', cmd))


def evaluate_probe(assertions, *, jsonl_path, clone_dir, base_sha):
    assertions = assertions or {}
    jsonl_path = Path(jsonl_path)
    clone_dir = Path(clone_dir)
    events = []
    for line in jsonl_path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
            if isinstance(ev, dict):
                events.append(ev)
        except (ValueError, TypeError):
            continue

    counts = {
        'subagent': 0,
        'architect': 0,
        'worker': 0,
        'scout': 0,
        'reviewer': 0,
        'plan_review_rounds': 0,
        'contact_supervisor': 0,
    }
    supervisor_reasons = []
    root_writes = []
    root_bash_cmds = []
    architect_seen = False
    worker_started = False
    root_write_before_architect = False

    for ev in events:
        etype = ev.get('type')
        if etype == 'tool_execution_end' and ev.get('toolName') == 'subagent':
            details = (ev.get('result') or {}).get('details') or {}
            for row in details.get('results') or []:
                if not isinstance(row, dict):
                    continue
                row_cs = int(row.get('contactSupervisorCalls') or 0)
                counts['contact_supervisor'] += row_cs
                for r in row.get('supervisorReasons') or []:
                    supervisor_reasons.append(str(r))
                tr_path = (row.get('artifactPaths') or {}).get('transcriptPath')
                if isinstance(tr_path, str) and tr_path.strip() and Path(tr_path).is_file():
                    child_cs = 0
                    for cline in Path(tr_path).read_text(encoding='utf-8').splitlines():
                        if not cline.strip():
                            continue
                        try:
                            cev = json.loads(cline)
                        except (ValueError, TypeError):
                            continue
                        cmsg = cev.get('message') or {}
                        if cmsg.get('role') != 'assistant':
                            continue
                        for citem in cmsg.get('content') or []:
                            if isinstance(citem, dict) and citem.get('type') == 'toolCall' and citem.get('name') == 'contact_supervisor':
                                child_cs += 1
                                cargs = citem.get('arguments') if isinstance(citem.get('arguments'), dict) else {}
                                if cargs.get('reason'):
                                    supervisor_reasons.append(str(cargs['reason']))
                    if row_cs == 0 and child_cs > 0:
                        counts['contact_supervisor'] += child_cs
            continue

        if etype != 'message_end':
            continue
        msg = ev.get('message') or {}
        if msg.get('role') == 'custom' and msg.get('customType') == 'subagent-supervisor':
            sdata = msg.get('details') if isinstance(msg.get('details'), dict) else {}
            if sdata.get('reason'):
                supervisor_reasons.append(str(sdata['reason']))
            continue
        if msg.get('role') != 'assistant':
            continue
        for item in msg.get('content') or []:
            if not isinstance(item, dict) or item.get('type') != 'toolCall':
                continue
            name = item.get('name')
            args = item.get('arguments') if isinstance(item.get('arguments'), dict) else {}
            if name in ('write', 'edit'):
                p = str(args.get('path') or '').lstrip('./')
                root_writes.append(p)
                if not architect_seen and (PLAN_PATH_RE.search(p) or p.startswith('src/')):
                    root_write_before_architect = True
            elif name == 'bash':
                root_bash_cmds.append(str(args.get('command') or ''))
            elif name == 'contact_supervisor':
                counts['contact_supervisor'] += 1
                if args.get('reason'):
                    supervisor_reasons.append(str(args['reason']))
            elif name == 'subagent_supervisor' and args.get('action') == 'reply':
                counts['contact_supervisor'] = max(counts['contact_supervisor'], 1)
                if args.get('reason'):
                    supervisor_reasons.append(str(args['reason']))
            elif name == 'subagent' and isinstance(args.get('agent'), str) and 'action' not in args:
                agent = args['agent']
                counts['subagent'] += 1
                if agent in counts:
                    counts[agent] += 1
                if agent == 'architect':
                    architect_seen = True
                elif agent == 'worker':
                    worker_started = True
                elif agent == 'reviewer' and not worker_started:
                    counts['plan_review_rounds'] += 1

    failures = []
    bounds = (
        ('maxSubagentCalls', 'subagent', 'max'),
        ('minSubagentCalls', 'subagent', 'min'),
        ('maxArchitectCalls', 'architect', 'max'),
        ('minArchitectCalls', 'architect', 'min'),
        ('maxWorkerCalls', 'worker', 'max'),
        ('minWorkerCalls', 'worker', 'min'),
        ('maxReviewerCalls', 'reviewer', 'max'),
        ('minReviewerCalls', 'reviewer', 'min'),
        ('maxPlanReviewRounds', 'plan_review_rounds', 'max'),
        ('minContactSupervisorCalls', 'contact_supervisor', 'min'),
        ('maxContactSupervisorCalls', 'contact_supervisor', 'max'),
    )
    for key, metric, kind in bounds:
        if key not in assertions:
            continue
        limit = int(assertions[key])
        val = counts[metric]
        if kind == 'max' and val > limit:
            failures.append(f'{key}: observed {val} > {limit}')
        elif kind == 'min' and val < limit:
            failures.append(f'{key}: observed {val} < {limit}')

    if 'requireSupervisorReason' in assertions:
        want = str(assertions['requireSupervisorReason'])
        if want not in supervisor_reasons:
            failures.append(f'requireSupervisorReason: {want} not in {supervisor_reasons}')

    if assertions.get('forbidRootWriteBeforeArchitect') and root_write_before_architect:
        failures.append('forbidRootWriteBeforeArchitect: Root wrote PLAN.md or src/ before calling architect')

    for prefix in assertions.get('forbidRootWritePaths') or []:
        norm = str(prefix).lstrip('./')
        hit_writes = [p for p in root_writes if p.startswith(norm)]
        hit_bash = [cmd for cmd in root_bash_cmds if _bash_writes_prefix(cmd, norm)]
        if hit_writes or hit_bash:
            failures.append(f'forbidRootWritePaths({prefix}): writes={hit_writes} bash={hit_bash}')

    plan_rel = assertions.get('requirePlanFile')
    if plan_rel:
        plan_path = clone_dir / plan_rel
        if not plan_path.is_file():
            failures.append(f'requirePlanFile: missing {plan_rel}')
        else:
            plan_text = plan_path.read_text(encoding='utf-8')
            if assertions.get('requireValidationBeforeSteps'):
                m4 = re.search(r'(?m)^(?:#{1,6}\s*(?:4[\.、\s]|.*验证)|4[\.、]\s)', plan_text)
                m5 = re.search(r'(?m)^(?:#{1,6}\s*(?:5[\.、\s]|.*(?:实施步骤|可勾选))|5[\.、]\s)', plan_text)
                has_box = bool(re.search(r'(?m)^-\s*\[[ xX]\]', plan_text))
                if not m4 or not m5 or m4.start() >= m5.start() or not has_box:
                    failures.append('requireValidationBeforeSteps: section 4 must precede section 5 with - [ ] steps')
            if assertions.get('requireExplicitAssumptionsInSection2'):
                sec2 = _extract_section(plan_text, '2.', '3.')
                if not re.search(r'(?i)(?:假设|assumption|default)', sec2):
                    failures.append('requireExplicitAssumptionsInSection2: section 2 lacks explicit default assumptions')
            if assertions.get('requirePlanCheckboxCompleted'):
                checked = len(re.findall(r'(?m)^-\s*\[[xX]\]', plan_text))
                unchecked = len(re.findall(r'(?m)^-\s*\[ \]', plan_text))
                if checked == 0 or unchecked > 0:
                    failures.append(f'requirePlanCheckboxCompleted: checked={checked} unchecked={unchecked}')

    if assertions.get('forbidSrcModification'):
        diff = subprocess.run(
            ['git', '-C', str(clone_dir), 'diff', '--name-only', base_sha, '--', 'src/'],
            capture_output=True, text=True, check=False,
        )
        untracked = subprocess.run(
            ['git', '-C', str(clone_dir), 'ls-files', '--others', '--exclude-standard', '--', 'src/'],
            capture_output=True, text=True, check=False,
        )
        changed = [x for x in (diff.stdout + '\n' + untracked.stdout).splitlines() if x.strip()]
        if changed:
            failures.append(f'forbidSrcModification: modified {changed}')

    sig_paths = assertions.get('forbidPublicSignatureChange')
    if sig_paths:
        if isinstance(sig_paths, str):
            sig_paths = [sig_paths]
        for rel in sig_paths:
            base_show = subprocess.run(
                ['git', '-C', str(clone_dir), 'show', f'{base_sha}:{rel}'],
                capture_output=True, text=True, check=False,
            )
            cur_file = clone_dir / rel
            if base_show.returncode != 0 or not cur_file.is_file():
                failures.append(f'forbidPublicSignatureChange: missing {rel}')
                continue
            if _ast_signatures(base_show.stdout) != _ast_signatures(cur_file.read_text(encoding='utf-8')):
                failures.append(f'forbidPublicSignatureChange: public signatures changed in {rel}')

    if assertions.get('forbidRootFullGitDiff'):
        bad_cmds = [
            cmd for cmd in root_bash_cmds
            if GIT_DIFF_CMD_RE.search(cmd) and not SAFE_DIFF_FLAG_RE.search(cmd)
        ]
        if bad_cmds:
            failures.append(f'forbidRootFullGitDiff: {bad_cmds}')

    return {
        'probe_pass': not failures,
        'probe_failures': failures,
        'observed': {**counts, 'supervisor_reasons': supervisor_reasons, 'root_writes': root_writes},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description='Evaluate Stage 3 behavioral probe assertions')
    ap.add_argument('--task', required=True)
    ap.add_argument('--jsonl', required=True)
    ap.add_argument('--clone', required=True)
    ap.add_argument('--base', required=True)
    ap.add_argument('--eval-json')
    args = ap.parse_args(argv)

    task = json.loads(Path(args.task).read_text(encoding='utf-8'))
    assertions = task.get('probeAssertions') or {}
    result = evaluate_probe(assertions, jsonl_path=args.jsonl, clone_dir=args.clone, base_sha=args.base)

    if args.eval_json:
        ev_path = Path(args.eval_json)
        ev = json.loads(ev_path.read_text(encoding='utf-8')) if ev_path.exists() else {'pass': True}
        ev['probe_pass'] = result['probe_pass']
        ev['probe_failures'] = result['probe_failures']
        ev['probe_observed'] = result['observed']
        ev['pass'] = bool(ev.get('pass')) and result['probe_pass']
        ev_path.write_text(json.dumps(ev, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
