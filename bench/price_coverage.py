#!/usr/bin/env python3
"""Report price coverage for bench arms and the launcher’s fixed child roles."""
import argparse
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path

BENCH = Path(__file__).resolve().parent
LITE_ROLES = ('worker', 'scout', 'planner-validator', 'reviewer')
NATIVE_ROLES = ('worker', 'scout', 'oracle', 'reviewer')
LEGACY_UNPRICED_ROOT_MODELS = frozenset({
    'kimi-coding/kimi-for-coding', 'tcuni-ds/xiaomi/mimo-v2.6-flash',
})
# Mirror native_results without importing it: it reads the default prices at import time.
REASONING_SUFFIXES = {'low', 'medium', 'high', 'minimal', 'none'}
PRICE_FIELDS = ('in', 'out', 'cacheRead', 'cacheWrite')


def read_object(path, label):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        raise ValueError(f'{label}: cannot read JSON') from None
    if not isinstance(value, dict):
        raise ValueError(f'{label}: expected a JSON object')
    return value


def valid_rate(value):
    return (type(value) is int and value >= 0
            or type(value) is float and math.isfinite(value) and value >= 0)


def load_prices(path):
    prices = read_object(path, 'prices')
    models = prices.get('models')
    if not isinstance(models, dict):
        raise ValueError('prices: expected a models object')
    if LEGACY_UNPRICED_ROOT_MODELS.intersection(models):
        raise ValueError('prices: legacy unpriced Root model present in models')
    for rates in models.values():
        if not isinstance(rates, dict) or not all(valid_rate(rates.get(key)) for key in PRICE_FIELDS):
            raise ValueError('prices: each model requires finite nonnegative in, out, cacheRead and cacheWrite')
    sources = prices.get('sources')
    return models, sources if isinstance(sources, dict) else {}


def priced(model, models):
    if model in models:
        return True
    base, separator, suffix = model.rpartition(':')
    return bool(separator and suffix in REASONING_SUFFIXES and base in models)


def root_models(directory):
    try:
        arms = sorted(path for path in directory.iterdir() if path.name.endswith('.json'))
    except OSError:
        raise ValueError('arms: cannot read directory') from None
    if not arms:
        raise ValueError('arms: no *.json files')
    roots = defaultdict(list)
    for path in arms:
        model = read_object(path, f'arm {path.name}').get('rootModel')
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f'arm {path.name}: expected a rootModel string')
        roots[model].append(path.name.removesuffix('.json'))
    return roots


def child_models(path):
    subagents = read_object(path, 'settings').get('subagents', {})
    if not isinstance(subagents, dict):
        raise ValueError('settings: expected a subagents object')
    default = subagents.get('defaultModel')
    overrides = subagents.get('agentOverrides', {})
    if not isinstance(overrides, dict):
        raise ValueError('settings: expected an agentOverrides object')
    children = defaultdict(list)
    unresolved = []
    for mode, roles in (('lite', LITE_ROLES), ('native', NATIVE_ROLES)):
        for role in roles:
            override = overrides.get(role) or {}
            if not isinstance(override, dict):
                raise ValueError('settings: expected an override object')
            model = override.get('model') or default
            label = f'{mode}:{role}'
            if model is None or model == '':
                unresolved.append(label)
            elif not isinstance(model, str):
                raise ValueError('settings: expected a model string')
            else:
                children[model].append(label)
    return children, unresolved


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prices', type=Path, default=BENCH / 'prices.json')
    parser.add_argument('--arms', type=Path, default=BENCH / 'arms')
    settings = parser.add_mutually_exclusive_group()
    settings.add_argument('--settings', type=Path)
    settings.add_argument('--no-settings', action='store_true')
    args = parser.parse_args(argv)

    try:
        models, sources = load_prices(args.prices)
        roots = root_models(args.arms)
        children, unresolved = {}, []
        if not args.no_settings:
            path = args.settings
            if path is None:
                agent_dir = os.environ.get('PI_CODING_AGENT_DIR') or Path.home() / '.pi' / 'agent'
                path = Path(agent_dir) / 'settings.json'
            children, unresolved = child_models(path)
    except (ValueError, RuntimeError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 2

    missing = legacy = unsourced = 0
    for model, arms in sorted(roots.items()):
        if priced(model, models):
            continue
        if model in LEGACY_UNPRICED_ROOT_MODELS:
            print(f'LEGACY-UNPRICED root {model} arms={",".join(arms)}')
            legacy += 1
        else:
            print(f'MISSING root {model} arms={",".join(arms)}')
            missing += 1
    for model, roles in sorted(children.items()):
        if not priced(model, models):
            print(f'MISSING child {model} roles={",".join(roles)}')
            missing += 1
    if unresolved:
        print(f'UNRESOLVED child roles={",".join(unresolved)}')
    for model in sorted(models):
        # Presence of a source object is enough; its fields are not validated.
        if not isinstance(sources.get(model), dict):
            print(f'UNSOURCED {model}')
            unsourced += 1
    print(f'SUMMARY missing={missing} legacy={legacy} unsourced={unsourced} unresolved={len(unresolved)}')
    return int(missing > 0)


if __name__ == '__main__':
    sys.exit(main())
