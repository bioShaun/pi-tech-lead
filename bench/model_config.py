#!/usr/bin/env python3
"""Declarative test model configuration validator and isolated settings materializer."""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
REPO_ROOT = BENCH.parent
DEFAULT_CONFIG = BENCH / 'models.test.json'
DEFAULT_PRICES = BENCH / 'prices.json'

VALID_MODES = frozenset({'direct', 'lite', 'native'})
VALID_THINKING = frozenset({'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'})
REVIEWER_EXPECTED_TOOLS = ['read', 'grep', 'find', 'ls', 'watchdog_diff', 'contact_supervisor', 'git_review']
FORBIDDEN_REVIEWER_TOOLS = frozenset({'bash', 'edit', 'write'})
SECRET_PATTERNS = (
    re.compile(r'(?i)\b(?:api[_-]?key|secret)\b'),
    re.compile(r'Bearer\s+[A-Za-z0-9._-]+'),
    re.compile(r'\bsk-[A-Za-z0-9_-]{8,}'),
)
HOME_PATH_PATTERN = re.compile(r'(?:^|[^A-Za-z0-9_])/(?:home|Users|root)/')


def load_config(path=DEFAULT_CONFIG):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _walk_strings(value, prefix=''):
    if isinstance(value, str):
        yield prefix, value
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            yield from _walk_strings(item, f'{prefix}[{idx}]')
    elif isinstance(value, dict):
        for key, item in value.items():
            next_prefix = f'{prefix}.{key}' if prefix else str(key)
            yield next_prefix, str(key)
            yield from _walk_strings(item, next_prefix)


def _valid_model_ref(value):
    if not isinstance(value, str) or '/' not in value:
        return False
    provider, model_id = value.split('/', 1)
    return bool(provider.strip()) and bool(model_id.strip()) and not any(c.isspace() for c in value)


def _available_pi_models():
    proc = subprocess.run(['pi', '--list-models'], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f'pi --list-models failed (exit {proc.returncode}): {proc.stderr.strip()}')
    available = set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] != 'provider':
            available.add(f'{parts[0]}/{parts[1]}')
    return available


def _merged_roles(cfg, profile):
    templates = cfg.get('roleTemplates') or {}
    roles = profile.get('roles') or {}
    merged = {}
    for role_name, role_cfg in roles.items():
        base = dict(templates.get(role_name) or {})
        base.update(role_cfg or {})
        merged[role_name] = base
    return merged


def validate_config(cfg, prices, profile_name=None, check_pi=False):
    errors = []
    if not isinstance(cfg, dict):
        return ['Config must be a JSON object']
    if cfg.get('schemaVersion') != 1:
        errors.append('schemaVersion must equal 1')

    for path_key, text in _walk_strings(cfg):
        for pat in SECRET_PATTERNS:
            if pat.search(text):
                errors.append(f'{path_key}: forbidden secret-like token or key field')
                break
        if HOME_PATH_PATTERN.search(text):
            errors.append(f'{path_key}: hardcoded user home path is forbidden; use $PLUGIN_DIR')

    priced_models = set((prices or {}).get('models') or {})
    profiles = cfg.get('profiles')
    if not isinstance(profiles, dict) or not profiles:
        errors.append('profiles must be a non-empty object')
        return errors

    if profile_name:
        if profile_name not in profiles:
            return [f'Unknown profile: {profile_name}']
        target_names = [profile_name]
    else:
        target_names = list(profiles.keys())

    pi_models = None
    if check_pi:
        try:
            pi_models = _available_pi_models()
        except Exception as exc:
            errors.append(str(exc))

    tiers = cfg.get('tiers')
    if tiers is not None:
        if not isinstance(tiers, dict):
            errors.append('tiers must be an object when present')
        else:
            for tier_name, tier_model in tiers.items():
                if tier_name not in ('expensive', 'cheap'):
                    errors.append(f'tiers.{tier_name}: unsupported tier name')
                    continue
                if not _valid_model_ref(tier_model):
                    errors.append(f'tiers.{tier_name} must be provider/id')
                elif tier_model not in priced_models:
                    errors.append(f'tiers.{tier_name} {tier_model} is missing from prices.json')
                elif pi_models is not None and tier_model not in pi_models:
                    errors.append(f'tiers.{tier_name} {tier_model} is not registered in pi --list-models')

    for name in target_names:
        profile = profiles.get(name)
        if not isinstance(profile, dict):
            errors.append(f'profiles.{name} must be an object')
            continue
        mode = profile.get('mode')
        if mode not in VALID_MODES:
            errors.append(f'profiles.{name}.mode must be one of {sorted(VALID_MODES)}')
        if not isinstance(profile.get('loadPlugin'), bool):
            errors.append(f'profiles.{name}.loadPlugin must be a boolean')

        root = profile.get('root') or {}
        root_model = root.get('model')
        root_thinking = root.get('thinking')
        if not _valid_model_ref(root_model):
            errors.append(f'profiles.{name}.root.model must be provider/id')
        elif root_model not in priced_models:
            errors.append(f'profiles.{name}.root.model {root_model} is missing from prices.json')
        elif pi_models is not None and root_model not in pi_models:
            errors.append(f'profiles.{name}.root.model {root_model} is not registered in pi --list-models')

        if root_thinking not in VALID_THINKING:
            errors.append(f'profiles.{name}.root.thinking invalid: {root_thinking}')

        default_model = profile.get('defaultModel')
        if not _valid_model_ref(default_model):
            errors.append(f'profiles.{name}.defaultModel must be provider/id')
        elif default_model not in priced_models:
            errors.append(f'profiles.{name}.defaultModel {default_model} is missing from prices.json')
        elif pi_models is not None and default_model not in pi_models:
            errors.append(f'profiles.{name}.defaultModel {default_model} is not registered in pi --list-models')

        merged_roles = _merged_roles(cfg, profile)
        if 'disabledAgents' in profile:
            disabled = profile['disabledAgents']
            field = f'profiles.{name}.disabledAgents'
            if (not isinstance(disabled, list)
                    or any(not isinstance(agent, str) or not agent.strip() for agent in disabled)
                    or len(set(disabled)) != len(disabled)):
                errors.append(f'{field} must be a list of unique non-empty strings')
            elif overlap := sorted(set(disabled) & merged_roles.keys()):
                errors.append(f'{field} overlaps configured roles: {", ".join(overlap)}')
        if mode == 'native' and profile.get('loadPlugin') and 'architect' not in merged_roles:
            errors.append(f'profiles.{name} (native+plugin) must define architect role')
        if mode == 'lite' and 'planner-validator' not in merged_roles:
            errors.append(f'profiles.{name} (lite) must define planner-validator role')

        for role_name, role_cfg in merged_roles.items():
            model = role_cfg.get('model')
            if not _valid_model_ref(model):
                errors.append(f'profiles.{name}.roles.{role_name}.model must be provider/id')
            elif model not in priced_models:
                errors.append(f'profiles.{name}.roles.{role_name}.model {model} is missing from prices.json')
            elif pi_models is not None and model not in pi_models:
                errors.append(f'profiles.{name}.roles.{role_name}.model {model} is not registered in pi --list-models')

            thinking = role_cfg.get('thinking')
            if thinking is not None and thinking not in VALID_THINKING:
                errors.append(f'profiles.{name}.roles.{role_name}.thinking invalid: {thinking}')

            if role_name == 'reviewer':
                tools = role_cfg.get('tools')
                if tools != REVIEWER_EXPECTED_TOOLS or any(t in FORBIDDEN_REVIEWER_TOOLS for t in (tools or [])):
                    errors.append(f'profiles.{name}.roles.reviewer.tools must equal {REVIEWER_EXPECTED_TOOLS}')
                exts = role_cfg.get('subagentOnlyExtensions') or []
                if '$PLUGIN_DIR/reviewer-git.ts' not in exts:
                    errors.append(f'profiles.{name}.roles.reviewer.subagentOnlyExtensions must include $PLUGIN_DIR/reviewer-git.ts')

            if role_name == 'architect':
                if 'tools' in role_cfg or 'subagentOnlyExtensions' in role_cfg:
                    errors.append(f'profiles.{name}.roles.architect must not override tools or subagentOnlyExtensions')

    return errors


def _inside(path, parent):
    return path == parent or parent in path.parents


def _expand_placeholders(value, plugin_dir_str):
    if isinstance(value, str):
        return value.replace('$PLUGIN_DIR', plugin_dir_str)
    if isinstance(value, list):
        return [_expand_placeholders(item, plugin_dir_str) for item in value]
    if isinstance(value, dict):
        return {k: _expand_placeholders(v, plugin_dir_str) for k, v in value.items()}
    return value


def materialize_profile(
    profile_name,
    out_dir,
    plugin_dir=REPO_ROOT,
    base_agent_dir=None,
    config_path=DEFAULT_CONFIG,
    prices_path=DEFAULT_PRICES,
):
    cfg = load_config(config_path)
    prices = json.loads(Path(prices_path).read_text(encoding='utf-8'))
    errors = validate_config(cfg, prices, profile_name=profile_name)
    if errors:
        raise ValueError('Invalid model configuration: ' + '; '.join(errors))

    out_resolved = Path(os.path.abspath(str(out_dir)))
    repo_resolved = REPO_ROOT.resolve()
    tmp_root = Path('/tmp').resolve()
    base_resolved = Path(os.path.abspath(str(base_agent_dir or (Path.home() / '.pi/agent'))))

    if _inside(out_resolved, repo_resolved):
        raise ValueError(f'Refusing to materialize inside repository: {out_resolved}')
    if _inside(out_resolved, tmp_root):
        raise ValueError(f'Refusing to materialize under /tmp: {out_resolved}')
    if out_resolved == base_resolved:
        raise ValueError(f'Refusing to overwrite base agent directory: {out_resolved}')

    plugin_resolved = Path(plugin_dir).resolve()
    if not (plugin_resolved / 'index.ts').is_file() or not (plugin_resolved / 'reviewer-git.ts').is_file():
        raise ValueError(f'Plugin directory missing index.ts or reviewer-git.ts: {plugin_resolved}')

    out_resolved.mkdir(parents=True, exist_ok=True)
    for fname in ('models.json', 'auth.json', 'models-store.json'):
        src = base_resolved / fname
        dst = out_resolved / fname
        if src.exists() and not dst.exists():
            dst.symlink_to(src)

    profile = cfg['profiles'][profile_name]
    root_provider, root_model_id = profile['root']['model'].split('/', 1)
    merged_roles = _merged_roles(cfg, profile)
    expanded_roles = _expand_placeholders(merged_roles, str(plugin_resolved))

    settings = {
        'defaultProvider': root_provider,
        'defaultModel': root_model_id,
        'defaultThinkingLevel': profile['root']['thinking'],
        'skills': ['!*'],
    }
    if profile['loadPlugin']:
        settings['packages'] = [str(plugin_resolved)]
    settings['subagents'] = {
        'defaultModel': profile['defaultModel'],
        'agentOverrides': {
            **expanded_roles,
            **{name: {'disabled': True} for name in profile.get('disabledAgents', [])},
        },
    }
    settings_file = out_resolved / 'settings.json'
    settings_file.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    return {
        'profile': profile_name,
        'mode': profile['mode'],
        'loadPlugin': profile['loadPlugin'],
        'rootModel': profile['root']['model'],
        'rootThinking': profile['root']['thinking'],
        'agentDir': str(out_resolved),
        'settingsFile': str(settings_file),
        'roles': {k: v.get('model') for k, v in expanded_roles.items()},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='Manage Stage 3 test model profiles')
    sub = parser.add_subparsers(dest='command', required=True)

    p_list = sub.add_parser('list')
    p_list.add_argument('--config', default=str(DEFAULT_CONFIG))
    p_list.add_argument('--json', action='store_true')

    p_val = sub.add_parser('validate')
    p_val.add_argument('--config', default=str(DEFAULT_CONFIG))
    p_val.add_argument('--prices', default=str(DEFAULT_PRICES))
    p_val.add_argument('--profile')
    p_val.add_argument('--check-pi', action='store_true')

    p_mat = sub.add_parser('materialize')
    p_mat.add_argument('--profile', required=True)
    p_mat.add_argument('--out-dir', required=True)
    p_mat.add_argument('--plugin-dir', default=str(REPO_ROOT))
    p_mat.add_argument('--base-agent-dir')
    p_mat.add_argument('--config', default=str(DEFAULT_CONFIG))
    p_mat.add_argument('--prices', default=str(DEFAULT_PRICES))

    args = parser.parse_args(argv)
    if args.command == 'list':
        cfg = load_config(args.config)
        if args.json:
            print(json.dumps({'tiers': cfg.get('tiers') or {}, 'profiles': cfg.get('profiles') or {}}, indent=2, ensure_ascii=False))
        else:
            tiers = cfg.get('tiers') or {}
            if tiers:
                print('tiers: ' + ', '.join(f'{k}={v}' for k, v in tiers.items()))
            for name, prof in (cfg.get('profiles') or {}).items():
                roles = ', '.join(f"{r}={v.get('model')}" for r, v in (prof.get('roles') or {}).items())
                print(f"{name}: mode={prof.get('mode')} root={prof.get('root', {}).get('model')}:{prof.get('root', {}).get('thinking')} [{roles}]")
        return 0

    if args.command == 'validate':
        cfg = load_config(args.config)
        prices = json.loads(Path(args.prices).read_text(encoding='utf-8'))
        errors = validate_config(cfg, prices, profile_name=args.profile, check_pi=args.check_pi)
        if errors:
            for err in errors:
                print(f'ERROR: {err}', file=sys.stderr)
            return 1
        print('models.test.json validation: ok')
        return 0

    if args.command == 'materialize':
        try:
            summary = materialize_profile(
                profile_name=args.profile,
                out_dir=args.out_dir,
                plugin_dir=args.plugin_dir,
                base_agent_dir=args.base_agent_dir,
                config_path=args.config,
                prices_path=args.prices,
            )
        except Exception as exc:
            print(f'ERROR: {exc}', file=sys.stderr)
            return 1
        print(json.dumps(summary, ensure_ascii=False))
        return 0

    return 2


if __name__ == '__main__':
    sys.exit(main())
