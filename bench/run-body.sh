#!/usr/bin/env bash
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TASK_ID=${1:?usage: bench/run.sh <task-id> <arm-name> <rep>}
ARM_NAME=${2:?}
REP=${3:?}
: "${BENCH_OUT:?BENCH_OUT must name the campaign output directory}"
# Retryable failures below BENCH_MAX_ATTEMPTS log to RETRY and exit 5 (caller retries).
# Default 1 attempt keeps the old fail-fast behaviour.
ATTEMPT=${BENCH_ATTEMPT:-1} MAX_ATTEMPTS=${BENCH_MAX_ATTEMPTS:-1}
[[ $ATTEMPT =~ ^[1-9][0-9]*$ && $MAX_ATTEMPTS =~ ^[1-9][0-9]*$ ]] || { echo "BENCH_ATTEMPT/BENCH_MAX_ATTEMPTS must be positive integers" >&2; exit 2; }
# Wall-clock cap for one pi run, in seconds.
RUN_TIMEOUT=${BENCH_RUN_TIMEOUT:-3600}
[[ $RUN_TIMEOUT =~ ^[1-9][0-9]*$ ]] || { echo "BENCH_RUN_TIMEOUT must be a positive integer" >&2; exit 2; }
# Record a failure: RETRY + exit 5 while attempts remain, else STOP + the given exit code.
fail_run() {
  local code=$1 msg=$2
  if (( ATTEMPT < MAX_ATTEMPTS )); then
    printf '%s %s attempt=%s/%s %s\n' "$(date -Is)" "$ID" "$ATTEMPT" "$MAX_ATTEMPTS" "$msg" >>"$BENCH_OUT/RETRY"
    exit 5
  fi
  printf '%s %s %s\n' "$(date -Is)" "$ID" "$msg" >>"$BENCH_OUT/STOP"
  exit "$code"
}
stop_run() {
  local code=$1 msg=$2
  printf '%s\n' "$msg" >&2
  printf '%s %s PRECONDITION %s\n' "$(date -Is)" "$ID" "$msg" >>"$BENCH_OUT/STOP"
  exit "$code"
}
skip_run() {
  local code=$1 msg=$2
  printf 'SKIP-ARM %s %s\n' "$ID" "$msg" >&2
  exit "$code"
}
TASK_FILE=$ROOT/bench/tasks/$TASK_ID.json
ARM_FILE=$ROOT/bench/arms/$ARM_NAME.json
[[ -f $TASK_FILE && -f $ARM_FILE ]] || { echo "missing task or arm config" >&2; exit 2; }

# Secrets are loaded for slot-launched runs that do not inherit the caller environment.
RESOURCE_TMPDIR=${TMPDIR:-}
source "$HOME/.config/pi/secrets.zsh"
export TMPDIR=$RESOURCE_TMPDIR TMP=$RESOURCE_TMPDIR TEMP=$RESOURCE_TMPDIR
readarray -t CONFIG < <(python3 - "$TASK_FILE" "$ARM_FILE" <<'PY'
import json, os, sys
T=json.load(open(sys.argv[1])); A=json.load(open(sys.argv[2]))
load_plugin = 'true' if (A['mode'] == 'lite' or A.get('loadPlugin') is True) else 'false'
model_profile = os.environ.get('BENCH_MODEL_PROFILE') or A.get('modelProfile') or ''
root_thinking = A.get('rootThinking') or ''
for value in (T['id'],T['repo'],T['target'],T['parent'],T['python'],T['prompt'],T['baseline'],json.dumps(T['tests']),A['name'],A['mode'],A['rootModel'],A['pluginRef'],A['promptPrefix'],json.dumps(A.get('env',{})),load_plugin,model_profile,root_thinking):
 print(value)
PY
)
TASK=${CONFIG[0]} REPO=${CONFIG[1]} TARGET=${CONFIG[2]} PARENT=${CONFIG[3]}
PYTHON=${CONFIG[4]} PROMPT_FILE=$ROOT/bench/tasks/${CONFIG[5]} BASELINE=$ROOT/bench/tasks/${CONFIG[6]}
TESTS_JSON=${CONFIG[7]} ARM=${CONFIG[8]} MODE=${CONFIG[9]} ROOT_MODEL=${CONFIG[10]} PLUGIN_REF=${BENCH_PLUGIN_REF:-${CONFIG[11]}} PREFIX=${CONFIG[12]}
LOAD_PLUGIN=${CONFIG[14]} MODEL_PROFILE=${CONFIG[15]} ROOT_THINKING=${CONFIG[16]}
case $MODE in direct|lite|native) ;; *) echo "unsupported arm mode: $MODE" >&2; exit 2 ;; esac
# Optional arm "env": extra environment variables for the pi process (e.g. PI_PLANNER_ONLY_STRICT).
ARM_ENV=(); mapfile -t ARM_ENV < <(python3 -c 'import json,sys; [print(f"{k}={v}") for k,v in json.loads(sys.argv[1]).items()]' "${CONFIG[13]}")
for setting in "${ARM_ENV[@]}"; do
  case ${setting%%=*} in TMPDIR|TMP|TEMP|BENCH_TEMP_RESOURCE) echo "arm cannot override temp resource" >&2; exit 2 ;; PI_SUBAGENT_CHILD|PI_SUBAGENTS_HERDR_BRIDGE|PI_CODING_AGENT_DIR) echo "arm cannot override native root isolation" >&2; exit 2 ;; esac
done
TESTS=(); mapfile -t TESTS < <(python3 -c 'import json,sys; print("\n".join(json.loads(sys.argv[1])))' "$TESTS_JSON")
ID=$TASK-$ARM-$REP
RUNS=$BENCH_OUT/runs
CLONE_ROOT=/project/tmp/ppo-bench/clones
CLONE=$CLONE_ROOT/$(basename "$BENCH_OUT")-$ID
PLUGIN_SHA= WORKTREE_DIRTY=false
PLUGIN= PLUGIN_DIR=
SUBAGENTS=$HOME/.pi/agent/npm/node_modules/pi-subagents
ROOT_ISOLATION=()
[[ $MODE == native || $MODE == lite ]] && ROOT_ISOLATION=(-u PI_SUBAGENT_CHILD -u PI_SUBAGENTS_HERDR_BRIDGE)
LITE_DEFAULT_ENV=(PI_PLANNER_ONLY_HANDOFF=off)
LITE_REQUIRED_ENV=(PI_PLANNER_ONLY=1 PI_PLANNER_ONLY_MODE=lite)

plugin_env_unset_args() {
  local name
  PLUGIN_ENV_UNSET=() STRIPPED_INHERITED=() OTHER_INHERITED_PI_NAMES=()
  while IFS= read -r name; do
    case $name in
      PI_PLANNER_ONLY*)
        PLUGIN_ENV_UNSET+=(-u "$name")
        STRIPPED_INHERITED+=("$name")
        continue ;;
      PI_SUBAGENT_CHILD|PI_SUBAGENTS_HERDR_BRIDGE)
        if (( ${#ROOT_ISOLATION[@]} )); then
          STRIPPED_INHERITED+=("$name")
          continue
        fi ;;
    esac
    [[ $name == PI_* ]] && OTHER_INHERITED_PI_NAMES+=("$name")
  done < <(compgen -e)
}

# Validate all run paths before creating them.
[[ -d $(dirname "$BENCH_OUT") || -d $BENCH_OUT ]] || { echo "BENCH_OUT parent must already exist" >&2; exit 2; }
mkdir -p "$RUNS"
mkdir -p /project/tmp/ppo-bench

if [[ $LOAD_PLUGIN == true ]]; then
  if [[ $PLUGIN_REF == WORKTREE ]]; then
    PLUGIN_SHA=$(git -C "$ROOT" rev-parse HEAD)
    dirty_status=0
    python3 "$ROOT/bench/worktree-dirty.py" "$ROOT" || dirty_status=$?
    if (( dirty_status > 1 )); then skip_run 2 "Cannot check worktree runtime changes (status $dirty_status)"; fi
    if (( dirty_status == 1 )); then WORKTREE_DIRTY=true; fi
    PLUGIN_DIR=$ROOT
    PLUGIN=$ROOT/index.ts
  else
    PLUGIN_SHA=$(git -C "$ROOT" rev-parse "$PLUGIN_REF^{commit}") || skip_run 2 "invalid plugin ref: $PLUGIN_REF"
    PLUGIN_DIR=/project/tmp/ppo-bench/plugins/$PLUGIN_SHA
    if [[ ! -f $PLUGIN_DIR/index.ts ]]; then
      [[ -d /project/tmp/ppo-bench/plugins ]] || mkdir -p /project/tmp/ppo-bench/plugins
      TMP_PLUGIN=$(mktemp -d -p /project/tmp/ppo-bench/plugins "$PLUGIN_SHA.tmp.XXXXXX") || skip_run 2 "mktemp failed for plugin ref: $PLUGIN_REF"
      git -C "$ROOT" archive "$PLUGIN_SHA" | tar -x -C "$TMP_PLUGIN" || { rm -rf "$TMP_PLUGIN"; skip_run 2 "git archive failed for plugin ref: $PLUGIN_REF"; }
      if [[ ! -e $PLUGIN_DIR ]]; then
        mv -n "$TMP_PLUGIN" "$PLUGIN_DIR" 2>/dev/null || true
      fi
      rm -rf "$TMP_PLUGIN"
    fi
    if [[ ! -e $PLUGIN_DIR/node_modules ]]; then ln -snf "$ROOT/node_modules" "$PLUGIN_DIR/node_modules" 2>/dev/null || true; fi
    PLUGIN=$PLUGIN_DIR/index.ts
  fi
fi

SETTINGS_FILE=${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/settings.json
if [[ -n $MODEL_PROFILE ]]; then
  MAT_BASE=${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}
  MAT_DIR=${RESOURCE_TMPDIR:-/project/tmp/ppo-bench}/agent-$ID
  MAT_JSON=$(python3 "$ROOT/bench/model_config.py" materialize --profile "$MODEL_PROFILE" --out-dir "$MAT_DIR" --plugin-dir "${PLUGIN_DIR:-$ROOT}" --base-agent-dir "$MAT_BASE") || { echo "BLOCKED model profile $MODEL_PROFILE" >&2; fail_run 3 "model profile materialization failed"; }
  export PI_CODING_AGENT_DIR=$MAT_DIR
  SETTINGS_FILE=$MAT_DIR/settings.json
  if [[ -z $ROOT_THINKING ]]; then
    ROOT_THINKING=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("rootThinking",""))' "$MAT_JSON")
  fi
fi

MODELS=$(pi --list-models 2>&1) || stop_run 3 "BLOCKED pi --list-models failed"
model_present() { awk -v want="$1" 'NF >= 2 && $1 "/" $2 == want {found=1} END {exit !found}' <<<"$MODELS"; }
model_present "$ROOT_MODEL" || skip_run 3 "missing root model: $ROOT_MODEL"
# Child models: whatever pi-subagents is configured to use for the roles the plugin launches.
CHILD_MODELS=
if [[ $MODE != direct ]]; then
  CHILD_MODELS=$(python3 -c 'import json,sys; s=json.load(open(sys.argv[1])).get("subagents",{}); o=s.get("agentOverrides",{}); mode=sys.argv[2]; load_p=sys.argv[3]=="true"; roles=("worker","scout","architect","reviewer") if (mode=="native" and load_p) else (("worker","scout","oracle","reviewer") if mode=="native" else ("worker","scout","planner-validator","reviewer")); print("\n".join(sorted({(o.get(a) or {}).get("model") or s.get("defaultModel","") for a in roles} - {""})))' "$SETTINGS_FILE" "$MODE" "$LOAD_PLUGIN") || stop_run 3 "BLOCKED invalid child settings"
  for m in $CHILD_MODELS; do model_present "$m" || stop_run 3 "BLOCKED child model $m"; done
fi

if [[ $MODE == native ]]; then
  if [[ ${BENCH_DRY_RUN:-0} != 1 ]]; then
    [[ -d $CLONE_ROOT ]] || mkdir -p "$CLONE_ROOT"
    rm -rf "$CLONE"
    BASE_LINE=$("$ROOT/bench/prepare-clone.sh" "$TASK" "$CLONE") || exit 2
    BASE=${BASE_LINE#BASE=}
    echo "base=$BASE clone=$CLONE"
    PROBE_CWD=$CLONE
  else
    PROBE_CWD=$ROOT
  fi
  plugin_env_unset_args
  if [[ $LOAD_PLUGIN == true ]]; then
    PROBE_OUTPUT=$(cd "$PROBE_CWD" && env "${PLUGIN_ENV_UNSET[@]}" "${ROOT_ISOLATION[@]}" "${ARM_ENV[@]}" PI_PLANNER_ONLY=1 PI_PLANNER_ONLY_MODE=native BENCH_EXPECT_NATIVE_PLUGIN=1 PI_OFFLINE=1 timeout 30 pi -ne -e "$SUBAGENTS" -e "$PLUGIN" -e "$ROOT/bench/native_tool_probe.js" --model "$ROOT_MODEL" --no-session --mode rpc </dev/null 2>&1)
  else
    PROBE_OUTPUT=$(cd "$PROBE_CWD" && env "${PLUGIN_ENV_UNSET[@]}" "${ROOT_ISOLATION[@]}" "${ARM_ENV[@]}" PI_OFFLINE=1 timeout 30 pi -ne -e "$SUBAGENTS" -e "$ROOT/bench/native_tool_probe.js" --model "$ROOT_MODEL" --no-session --mode rpc </dev/null 2>&1)
  fi
  PROBE_EXIT=$?
  if (( PROBE_EXIT != 0 )) || ! grep -Fxq 'BENCH_NATIVE_TOOLS_AVAILABLE' <<<"$PROBE_OUTPUT"; then
    printf '%s\n' "$PROBE_OUTPUT" >&2
    fail_run 3 "native tool preflight failed (exit $PROBE_EXIT)"
  fi
  echo 'native tool preflight: available'
fi

if [[ ${BENCH_SKIP_HEALTH:-0} == 1 ]]; then
  echo "health: skipped"
elif [[ ${BENCH_DRY_RUN:-0} == 1 ]]; then
  echo "health: skipped (dry-run)"
  declare -A shown_models=()
  for m in "$ROOT_MODEL" $CHILD_MODELS; do
    [[ -n ${shown_models[$m]:-} ]] && continue
    shown_models[$m]=1
    printf 'health command: timeout 120 pi -ne --no-session --model %q -p %q </dev/null\n' "$m" 'reply OK'
  done
else
  declare -A checked_models=()
  for m in "$ROOT_MODEL" $CHILD_MODELS; do
    [[ -n ${checked_models[$m]:-} ]] && continue
    checked_models[$m]=1
    health_err=$(mktemp -p /project/tmp/ppo-bench health.XXXXXX)
    # Judge stdout only: provider errors on stderr can contain "ok" (e.g. "token").
    health_out=$(timeout 120 pi -ne --no-session --model "$m" -p "reply OK" </dev/null 2>"$health_err"); health_rc=$?
    health_msg=$(tail -n 1 "$health_err"); rm -f "$health_err"
    if (( health_rc != 0 )) || ! grep -Eqiw 'ok' <<<"$health_out"; then
      last_line=$(tail -n 1 <<<"${health_msg:-$health_out}")
      line="BLOCKED health $m: ${last_line:-exit $health_rc}"
      echo "$line" >&2
      fail_run 3 "$line"
    fi
  done
fi

PI_VERSION=$(pi --version 2>&1 | head -n 1)
SUBAGENTS_VERSION=$(node -p "require('$SUBAGENTS/package.json').version" 2>/dev/null || printf unknown)
START=$(date -Is)
write_run_meta() {
  python3 - "$RUNS/$ID.meta.json" "$TASK_FILE" "$ARM_FILE" "$REP" "$PLUGIN_SHA" "$WORKTREE_DIRTY" "$PI_VERSION" "$SUBAGENTS_VERSION" "$SETTINGS_FILE" "$START" "$PLUGIN_REF" "$BENCH_TEMP_RESOURCE" \
    "$LOAD_PLUGIN" "$MODEL_PROFILE" "$ROOT_THINKING" \
    "${CONFIG[13]}" "$MODE" "${STRIPPED_INHERITED[*]}" "${OTHER_INHERITED_PI_NAMES[*]}" \
    "$RUN_TIMEOUT" "$ATTEMPT" "$MAX_ATTEMPTS" "${BENCH_SKIP_HEALTH:-0}" "${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}" \
    "${LITE_DEFAULT_ENV[@]}" "${LITE_REQUIRED_ENV[@]}" <<'PY'
import json, socket, sys
from pathlib import Path

(out,tf,af,rep,sha,dirty,pi,sub,settings,start,plugin_ref,temp_resource,
 load_plugin,model_profile,root_thinking,
 arm_env,mode,stripped,other,run_timeout,attempt,max_attempts,skip_health,agent_dir,
 lite_default,*lite_required)=sys.argv[1:]
try: child_settings=json.load(open(settings)).get('subagents',{})
except (OSError,ValueError): child_settings={}
overrides=child_settings.get('agentOverrides',{})
arm=json.load(open(af)); arm['pluginRef']=plugin_ref
arm['loadPlugin']=(load_plugin == 'true')
if model_profile: arm['modelProfile']=model_profile
if root_thinking: arm['rootThinking']=root_thinking

effective, source = {}, {}
def record(name, value, origin):
    effective[name], source[name] = value, origin

if mode == 'lite':
    record(*lite_default.split('=', 1), 'runner')
for name, value in json.loads(arm_env).items():
    if name.startswith('PI_PLANNER_ONLY'):
        record(name, str(value), 'arm')
if mode == 'lite':
    for setting in lite_required:
        record(*setting.split('=', 1), 'runner')
elif mode == 'native' and load_plugin == 'true':
    record('PI_PLANNER_ONLY', '1', 'runner')
    record('PI_PLANNER_ONLY_MODE', 'native', 'runner')

def persisted_choice(filename, allowed):
    try:
        value = (Path(agent_dir) / filename).read_text(encoding='utf-8').strip()
    except OSError:
        return None
    except UnicodeError:
        return 'invalid'
    return value if len(value) <= 32 and value in allowed else 'invalid'

plugin_env = {
    'effective': effective, 'source': source,
    'strippedInherited': sorted(stripped.split()), 'otherInheritedPiNames': sorted(other.split()),
    'operator': {'runTimeout': int(run_timeout), 'attempt': int(attempt), 'maxAttempts': int(max_attempts),
                 'skipHealth': skip_health == '1', 'agentDir': agent_dir},
    'persisted': {'handoffFile': persisted_choice('planner-only.handoff', ('off', 'confirm', 'auto')),
                  'modeFile': persisted_choice('planner-only.mode', ('off', 'native', 'lite')),
                  'offMarker': (Path(agent_dir) / 'planner-only.off').exists()},
}
json.dump({'task':json.load(open(tf)),'arm':arm,'rep':rep,'pluginSha':sha or None,'dirty':dirty=='true','piVersion':pi,'piSubagentsVersion':sub,'childOverrides':overrides,'childDefaultModel':child_settings.get('defaultModel'),'childModelScope':child_settings.get('modelScope'),'start':start,'hostname':socket.gethostname(),'tempResource':json.loads(temp_resource),'attempt':int(attempt),'maxAttempts':int(max_attempts),'pluginEnv':plugin_env},open(out,'w'),indent=2)
PY
}

BODY=$(<"$PROMPT_FILE")
RESOURCE_NOTE="Use $TMPDIR for all temporary files in this run and every delegated child. Pass this same directory to children; never write to /tmp. A kernel policy blocks /tmp writes for this process tree."
if [[ -n $PREFIX ]]; then PROMPT="$PREFIX

$RESOURCE_NOTE

$BODY"; else PROMPT="$RESOURCE_NOTE

$BODY"; fi
THINKING_ARGS=()
[[ -n $ROOT_THINKING ]] && THINKING_ARGS=(--thinking "$ROOT_THINKING")
PI_ARGS=(-ne "${THINKING_ARGS[@]}" --model "$ROOT_MODEL" --no-session --mode json -p "$PROMPT")
if [[ $MODE == lite ]] || [[ $MODE == native && $LOAD_PLUGIN == true ]]; then
  PI_ARGS=(-ne -e "$SUBAGENTS" -e "$PLUGIN" "${THINKING_ARGS[@]}" --model "$ROOT_MODEL" --no-session --mode json -p "$PROMPT")
elif [[ $MODE == native ]]; then
  PI_ARGS=(-ne -e "$SUBAGENTS" "${THINKING_ARGS[@]}" --model "$ROOT_MODEL" --no-session --mode json -p "$PROMPT")
fi
if [[ ${BENCH_DRY_RUN:-0} == 1 ]]; then
  plugin_env_unset_args
  write_run_meta
  (( ${#ARM_ENV[@]} )) && echo "arm env: ${ARM_ENV[*]}"
  python3 - "$RUN_TIMEOUT" "${PI_ARGS[@]}" "$PROMPT" <<'PY'
import sys
timeout=sys.argv[1]; args=sys.argv[2:-1]; prompt=sys.argv[-1]
for i,a in enumerate(args):
 if a==prompt: args[i]=f'<prompt {len(prompt)} chars>'
print('timeout '+timeout+' pi '+' '.join(__import__('shlex').quote(x) for x in args))
PY
  exit 0
fi

source "$HOME/.config/pi/secrets.zsh"
export TMPDIR=$RESOURCE_TMPDIR TMP=$RESOURCE_TMPDIR TEMP=$RESOURCE_TMPDIR
plugin_env_unset_args
write_run_meta
if [[ $MODE != native ]]; then
  [[ -d $CLONE_ROOT ]] || mkdir -p "$CLONE_ROOT"
  rm -rf "$CLONE"
  BASE_LINE=$("$ROOT/bench/prepare-clone.sh" "$TASK" "$CLONE") || exit 2
  BASE=${BASE_LINE#BASE=}
  echo "base=$BASE clone=$CLONE"
fi
cd "$CLONE" || exit 2
T_START=$(date +%s)
if [[ $MODE == lite ]]; then
  env "${PLUGIN_ENV_UNSET[@]}" "${ROOT_ISOLATION[@]}" "${LITE_DEFAULT_ENV[@]}" "${ARM_ENV[@]}" "${LITE_REQUIRED_ENV[@]}" timeout "$RUN_TIMEOUT" pi "${PI_ARGS[@]}" </dev/null >"$RUNS/$ID.jsonl" 2>"$RUNS/$ID.stderr"
elif [[ $MODE == native && $LOAD_PLUGIN == true ]]; then
  env "${PLUGIN_ENV_UNSET[@]}" "${ROOT_ISOLATION[@]}" "${ARM_ENV[@]}" PI_PLANNER_ONLY=1 PI_PLANNER_ONLY_MODE=native timeout "$RUN_TIMEOUT" pi "${PI_ARGS[@]}" </dev/null >"$RUNS/$ID.jsonl" 2>"$RUNS/$ID.stderr"
else
  env "${PLUGIN_ENV_UNSET[@]}" "${ROOT_ISOLATION[@]}" "${ARM_ENV[@]}" timeout "$RUN_TIMEOUT" pi "${PI_ARGS[@]}" </dev/null >"$RUNS/$ID.jsonl" 2>"$RUNS/$ID.stderr"
fi
PI_EXIT=$?
echo $(($(date +%s)-T_START)) >"$RUNS/$ID.wall"
echo "$PI_EXIT" >"$RUNS/$ID.exit"
cd "$CLONE" || exit 2
ARM="$ARM" ID="$ID" "$ROOT/bench/evaluate.sh" "$TASK" "$CLONE" "$BASE" "$RUNS/$ID" || exit 2
if [[ -f $ROOT/bench/probe_eval.py ]] && python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("probeAssertions") else 1)' "$TASK_FILE"; then
  python3 "$ROOT/bench/probe_eval.py" --task "$TASK_FILE" --jsonl "$RUNS/$ID.jsonl" --clone "$CLONE" --base "$BASE" --eval-json "$RUNS/$ID.eval.json" || exit 2
fi
NATIVE_BUNDLE=()
if [[ $MODE == native ]]; then
  NATIVE_BUNDLE_DIR="$RUNS/$ID.native-evidence"
  if ! python3 "$ROOT/bench/native_results.py" collect "$RUNS/$ID.jsonl" "$NATIVE_BUNDLE_DIR" >"$RUNS/$ID.native-collection.log" 2>&1; then
    echo "native evidence collection failed; see $RUNS/$ID.native-collection.log" >&2
    fail_run 4 "native evidence collection failed"
  fi
  [[ -d $NATIVE_BUNDLE_DIR ]] && NATIVE_BUNDLE=(--bundle "$NATIVE_BUNDLE_DIR")
fi
CHECK=$(python3 "$ROOT/bench/runcheck.py" "$RUNS/$ID.jsonl" "${NATIVE_BUNDLE[@]}")
CHECK_EXIT=$?
CHECK="$CHECK" RUNS="$RUNS" ID="$ID" python3 - <<'PY'
import json, os
p=os.path.join(os.environ['RUNS'],os.environ['ID']+'.eval.json')
ev=json.load(open(p)); result=json.loads(os.environ['CHECK'])
ev['valid']=result['valid']; ev['invalid_reasons']=result['reasons']
json.dump(ev,open(p,'w'),indent=2)
PY
if [[ ${BENCH_KEEP_CLONE:-0} != 1 ]]; then rm -rf "$CLONE"; fi
echo "run_done $ID pi_exit=$PI_EXIT"
if (( CHECK_EXIT != 0 )); then
  reasons=$(python3 -c 'import json,sys; print("; ".join(json.loads(sys.argv[1])["reasons"]))' "$CHECK")
  fail_run 4 "$reasons"
fi
