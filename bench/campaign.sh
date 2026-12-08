#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
NAME=${1:?usage: campaign.sh <campaign-name> <reps> <tasks-csv> <arms-csv> [--resume] [--dry-run] [--local] [--parallel N]}
REPS=${2:?}; TASKS_CSV=${3:?}; ARMS_CSV=${4:?}; shift 4
RESUME=0; DRY=0; LOCAL=0; PARALLEL=4
while (($#)); do
  case $1 in
    --resume) RESUME=1; shift ;;
    --dry-run) DRY=1; shift ;;
    --local) LOCAL=1; shift ;;
    --parallel) (($# >= 2)) || { echo '--parallel requires N' >&2; exit 2; }; PARALLEL=$2; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[[ $REPS =~ ^[1-9][0-9]*$ && $PARALLEL =~ ^[1-9][0-9]*$ ]] || { echo 'reps and parallel must be positive integers' >&2; exit 2; }
# Each run gets up to MAX_ATTEMPTS tries; attempts requesting retry go to void/.
MAX_ATTEMPTS=${BENCH_MAX_ATTEMPTS:-2}; RETRY_DELAY=${BENCH_RETRY_DELAY:-30}; RUN_TIMEOUT=${BENCH_RUN_TIMEOUT:-3600}
[[ $RUN_TIMEOUT =~ ^[1-9][0-9]*$ ]] || { echo 'BENCH_RUN_TIMEOUT must be a positive integer' >&2; exit 2; }
[[ $MAX_ATTEMPTS =~ ^[1-9][0-9]*$ && $RETRY_DELAY =~ ^[0-9]+$ ]] || { echo 'BENCH_MAX_ATTEMPTS must be a positive integer and BENCH_RETRY_DELAY a non-negative integer' >&2; exit 2; }
if (( MAX_ATTEMPTS > 5 )); then echo "WARN BENCH_MAX_ATTEMPTS=$MAX_ATTEMPTS exceeds 5" >&2; fi
if (( 10#$RETRY_DELAY > 1800 )); then echo "WARN BENCH_RETRY_DELAY=$RETRY_DELAY exceeds 1800" >&2; fi
if [[ $TASKS_CSV == @* ]]; then
  SUITE_NAME=${TASKS_CSV#@}
  TASKS_CSV=$(python3 - "$ROOT/bench/suites.json" "$SUITE_NAME" <<'PY'
import json, sys
suites = json.load(open(sys.argv[1], encoding='utf-8'))
suite = suites.get(sys.argv[2])
if not isinstance(suite, dict) or not isinstance(suite.get('tasks'), list) or not suite['tasks']:
    sys.stderr.write(f'unknown or non-task suite: @{sys.argv[2]}\n')
    sys.exit(2)
print(','.join(str(t) for t in suite['tasks']))
PY
  ) || exit 2
fi
IFS=, read -r -a TASKS <<< "$TASKS_CSV"; IFS=, read -r -a ARMS <<< "$ARMS_CSV"
for task in "${TASKS[@]}"; do
  [[ -f $ROOT/bench/tasks/$task.json ]] || { echo "missing task: $task" >&2; exit 2; }
done
for arm in "${ARMS[@]}"; do
  [[ -f $ROOT/bench/arms/$arm.json ]] || { echo "missing arm: $arm" >&2; exit 2; }
done
OUT=/project/tmp/ppo-bench/results/$NAME
LOG=$OUT/campaign.log; CAMPAIGN_FILE=$OUT/campaign.json; GENERATED_LANES=$OUT/lanes
if (( DRY )); then
  LOG=/dev/null; CAMPAIGN_FILE=/dev/null
  GENERATED_LANES=$(mktemp -d "${TMPDIR:-/tmp}/ppo-campaign-preview.XXXXXX")
  trap 'rm -rf -- "$GENERATED_LANES"' EXIT
else
  mkdir -p "$OUT"
fi
HAS_WORKTREE=$(python3 - "$ROOT" "${ARMS[@]}" <<'PY'
import json, pathlib, sys
root=pathlib.Path(sys.argv[1])
for name in sys.argv[2:]:
    try: arm=json.loads((root/'bench'/'arms'/f'{name}.json').read_text())
    except (OSError,ValueError): continue
    if (arm.get('mode', 'lite') == 'lite' or arm.get('loadPlugin') is True) and arm.get('pluginRef') == 'WORKTREE': print('yes'); break
else: print('no')
PY
)
sha=$(git -C "$ROOT" rev-parse HEAD)
worktree_sha=
if (( RESUME )); then
  if [[ -f $OUT/campaign.json ]]; then
    worktree_sha=$(python3 - "$OUT/campaign.json" <<'PY'
import json,sys
try: print(json.load(open(sys.argv[1])).get('worktreeSha') or '')
except (OSError,ValueError): print('')
PY
)
  fi
  if [[ $HAS_WORKTREE == yes && -z $worktree_sha ]]; then
    echo 'WARNING: resumed campaign has no worktreeSha; WORKTREE arms will use legacy behavior' | tee -a "$LOG"
  fi
elif [[ $HAS_WORKTREE == yes ]]; then
  dirty_status=0
  python3 "$ROOT/bench/worktree-dirty.py" "$ROOT" || dirty_status=$?
  if (( dirty_status > 1 )); then echo "Cannot check worktree runtime changes (status $dirty_status)" >&2; exit 2; fi
  if (( dirty_status == 1 )); then
    echo 'REFUSED: plugin source changes are present; commit or discard them before creating a WORKTREE campaign' | tee -a "$LOG" >&2
    exit 2
  fi
  worktree_sha=$sha
fi
if (( RESUME )); then
  if [[ -f $OUT/STOP && $DRY == 0 ]]; then mv "$OUT/STOP" "$OUT/STOP.$(date +%Y%m%dT%H%M%S)"; echo "renamed STOP for resume" | tee -a "$LOG"; fi
elif [[ -f $OUT/STOP ]]; then echo "STOP exists at $OUT/STOP (use --resume)" >&2; exit 2
fi
if [[ -d $OUT/runs ]] && compgen -G "$OUT/runs/*" >/dev/null && (( ! RESUME && ! DRY )); then echo "runs already exist at $OUT/runs (use --resume)" >&2; exit 2; fi
if (( ! DRY )); then mkdir -p "$OUT/runs" "$OUT/lanes"; fi
ORDER=$(python3 - "$NAME" "$REPS" "$TASKS_CSV" "$ARMS_CSV" <<'PY'
import hashlib,random,sys
name,reps,tasks,arms=sys.argv[1:]; tasks=tasks.split(','); arms=arms.split(',')
for rep in range(1,int(reps)+1):
 for task in tasks:
  seed=int.from_bytes(hashlib.sha256(f'{name}+{rep}+{task}'.encode()).digest()[:8],'big')
  order=arms[:]; random.Random(seed).shuffle(order)
  print(f'{rep}\t{task}\t{seed}\t'+','.join(order))
PY
)
# Record the effective retry delay using the same Bash conversion as the lane's sleep.
printf -v effective_retry_delay '%d' "$RETRY_DELAY" 2>/dev/null || effective_retry_delay=$RETRY_DELAY
python3 - "$CAMPAIGN_FILE" "$NAME" "$REPS" "$TASKS_CSV" "$ARMS_CSV" "$sha" "$ORDER" "$PARALLEL" "$worktree_sha" "$MAX_ATTEMPTS" "$effective_retry_delay" "$RUN_TIMEOUT" <<'PY'
import json,sys,datetime
p,n,reps,tasks,arms,sha,order,parallel,worktree_sha,max_attempts,retry_delay,run_timeout=sys.argv[1:]
data={'name':n,'reps':int(reps),'tasks':tasks.split(','),'arms':arms.split(','),'repo_head':sha,'parallel':int(parallel),'created':datetime.datetime.now().astimezone().isoformat(),'order':[{'rep':int(x.split('\t')[0]),'task':x.split('\t')[1],'seed':int(x.split('\t')[2]),'arms':x.split('\t')[3].split(',')} for x in order.splitlines()]}
if worktree_sha: data['worktreeSha']=worktree_sha
data['retryPolicy']={'maxAttempts':int(max_attempts),'retryDelay':int(retry_delay),'runTimeout':int(run_timeout)}
open(p,'w').write(json.dumps(data,indent=2)+'\n')
PY
printf 'Order:\n%s\n' "$ORDER" | tee -a "$LOG"
ids=(); declare -A skip=() taskof=() armof=() repof=()
while IFS=$'\t' read -r rep task seed arms_order; do
  IFS=, read -r -a ordered <<< "$arms_order"
  for arm in "${ordered[@]}"; do
    id=$task-$arm-$rep; ids+=("$id"); taskof[$id]=$task; armof[$id]=$arm; repof[$id]=$rep
    if (( RESUME )) && [[ -f $OUT/runs/$id.eval.json ]]; then
      valid=$(python3 - "$OUT/runs/$id.eval.json" "$OUT/runs/$id.jsonl" "$ROOT/bench" <<'PY'
import json,sys
try: e=json.load(open(sys.argv[1]))
except (OSError,ValueError): e={}
if 'valid' in e: print('true' if e['valid'] else 'false')
else:
 sys.path.insert(0,sys.argv[3])
 from runcheck import check
 print('true' if check(sys.argv[2])['valid'] else 'false')
PY
)
      if [[ $valid == true ]]; then skip[$id]=1; fi
    fi
  done
done <<< "$ORDER"
lanes=${#ids[@]}; (( lanes > PARALLEL )) && lanes=$PARALLEL
if (( DRY )); then LANE_SKIP_HEALTH=${BENCH_SKIP_HEALTH:-0}; else LANE_SKIP_HEALTH=1; fi
for ((k=0;k<lanes;k++)); do
  lane=$GENERATED_LANES/lane-$k.sh
  # No set -e: a failed run must not end the lane; provider errors stop lanes via $OUT/STOP.
  { printf '#!/usr/bin/env bash\nset -uo pipefail\nexec >>%q 2>&1\nOUT=%q\n' "$OUT/lanes/lane-$k.log" "$OUT";
    for ((i=k;i<${#ids[@]};i+=lanes)); do
      id=${ids[i]}; [[ ${skip[$id]:-0} == 1 ]] && continue
      printf '[[ -f "$OUT/STOP" ]] && { echo %q; exit 0; }\n' "lane $k: STOP present, exiting before $id"
      if (( RESUME )); then
        void="$OUT/void/$id-$(date +%Y%m%dT%H%M%S)"
        printf 'mkdir -p %q\n' "$void"
        printf 'shopt -s nullglob; files=("$OUT/runs/%s."*); if ((${#files[@]})); then mv "${files[@]}" %q/; fi\n' "$id" "$void"
      fi
      # run.sh exit 5 = failed attempt with attempts left: archive it, wait, retry unless STOP appeared meanwhile.
      printf 'for attempt in $(seq 1 %d); do\n' "$MAX_ATTEMPTS"
      if [[ ${armof[$id]} != '' && $HAS_WORKTREE == yes ]]; then
        arm_ref=$(python3 - "$ROOT/bench/arms/${armof[$id]}.json" <<'PY'
import json,sys
print(json.load(open(sys.argv[1])).get('pluginRef',''))
PY
)
      else arm_ref=; fi
      if [[ $arm_ref == WORKTREE && -n $worktree_sha ]]; then
        printf '  env BENCH_OUT=%q BENCH_PLUGIN_REF=%q BENCH_SKIP_HEALTH=%q BENCH_ATTEMPT="$attempt" BENCH_MAX_ATTEMPTS=%d BENCH_RUN_TIMEOUT=%d %q %q %q %q; rc=$?\n' "$OUT" "$worktree_sha" "${LANE_SKIP_HEALTH:-1}" "$MAX_ATTEMPTS" "$RUN_TIMEOUT" "$ROOT/bench/run.sh" "${taskof[$id]}" "${armof[$id]}" "${repof[$id]}"
      else
        printf '  env BENCH_OUT=%q BENCH_SKIP_HEALTH=%q BENCH_ATTEMPT="$attempt" BENCH_MAX_ATTEMPTS=%d BENCH_RUN_TIMEOUT=%d %q %q %q %q; rc=$?\n' "$OUT" "${LANE_SKIP_HEALTH:-1}" "$MAX_ATTEMPTS" "$RUN_TIMEOUT" "$ROOT/bench/run.sh" "${taskof[$id]}" "${armof[$id]}" "${repof[$id]}"
      fi
      printf '  if (( rc != 5 )); then echo %q"$rc"; break; fi\n' "lane $k: $id exit "
      printf '  d="$OUT/void/%s-attempt$attempt-$(date +%%Y%%m%%dT%%H%%M%%S)"; mkdir -p "$d"; shopt -s nullglob; files=("$OUT/runs/%s."*); if ((${#files[@]})); then mv "${files[@]}" "$d"/; fi\n' "$id" "$id"
      printf '  echo %q; sleep %d\n' "lane $k: $id attempt failed, retrying" "$RETRY_DELAY"
      printf '  [[ -f "$OUT/STOP" ]] && { echo %q; exit 0; }\n' "lane $k: STOP present, abandoning retry of $id"
      printf 'done\n'
    done
  } > "$lane"
  chmod +x "$lane"
  lane_ids=(); for ((i=k;i<${#ids[@]};i+=lanes)); do [[ ${skip[${ids[i]}]:-0} == 1 ]] || lane_ids+=("${ids[i]}"); done
  printf -v lane_list '%s ' "${lane_ids[@]}"
  if (( DRY )); then
    if (( LOCAL )); then
      { echo "lane $k: ${lane_list% }"; grep 'env BENCH_OUT=' "$lane" || true; echo "local lane $k: bash $OUT/lanes/lane-$k.sh"; } | tee -a "$LOG"
    else
      { echo "lane $k: ${lane_list% }"; grep 'env BENCH_OUT=' "$lane" || true; echo "slot cpu -b -- bash $OUT/lanes/lane-$k.sh"; } | tee -a "$LOG"
    fi
  fi
done
if (( DRY )); then exit 0; fi
if [[ ${BENCH_SKIP_HEALTH:-0} == 1 ]]; then
  echo "campaign health preflight: skipped" | tee -a "$OUT/campaign.log"
else
  PREFLIGHT_MODELS=$(python3 - "$ROOT" "${ARMS[@]}" <<'PY'
import json, os, pathlib, sys
root = pathlib.Path(sys.argv[1])
arms = sys.argv[2:]
try:
    cfg = json.loads((root / 'bench' / 'models.test.json').read_text(encoding='utf-8'))
except (OSError, ValueError):
    cfg = {}
base_dir = pathlib.Path(os.environ.get('PI_CODING_AGENT_DIR') or (pathlib.Path.home() / '.pi' / 'agent'))
try:
    base_settings = json.loads((base_dir / 'settings.json').read_text(encoding='utf-8')).get('subagents', {})
except (OSError, ValueError):
    base_settings = {}
models = []
seen = set()
def add(m):
    if isinstance(m, str) and m and m not in seen:
        seen.add(m)
        models.append(m)
for name in arms:
    try:
        arm = json.loads((root / 'bench' / 'arms' / f'{name}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        continue
    add(arm.get('rootModel'))
    mode = arm.get('mode', '')
    if mode == 'direct':
        continue
    load_p = bool(arm.get('loadPlugin', False))
    roles = ('worker', 'scout', 'architect', 'reviewer') if (mode == 'native' and load_p) else (('worker', 'scout', 'oracle', 'reviewer') if mode == 'native' else ('worker', 'scout', 'planner-validator', 'reviewer'))
    prof_name = arm.get('modelProfile') or ''
    if prof_name and prof_name in (cfg.get('profiles') or {}):
        prof = cfg['profiles'][prof_name]
        prof_roles = prof.get('roles') or {}
        default_m = prof.get('defaultModel', '')
        for r in roles:
            add((prof_roles.get(r) or {}).get('model') or default_m)
    else:
        overrides = base_settings.get('agentOverrides') or {}
        default_m = base_settings.get('defaultModel', '')
        for r in roles:
            add((overrides.get(r) or {}).get('model') or default_m)
print('\n'.join(models))
PY
)
  health_count=0
  for m in $PREFLIGHT_MODELS; do
    health_count=$((health_count + 1))
    health_err=$(mktemp -p "$OUT" health.XXXXXX)
    health_out=$(timeout 120 pi -ne --no-session --model "$m" -p "reply OK" </dev/null 2>"$health_err") && health_rc=0 || health_rc=$?
    health_msg=$(tail -n 1 "$health_err"); rm -f "$health_err"
    if (( health_rc != 0 )) || ! grep -Eqiw 'ok' <<<"$health_out"; then
      last_line=$(tail -n 1 <<<"${health_msg:-$health_out}")
      line="BLOCKED health $m: ${last_line:-exit $health_rc}"
      echo "$line" | tee -a "$OUT/campaign.log" >&2
      exit 3
    fi
  done
  echo "campaign health preflight: ok ($health_count unique models)" | tee -a "$OUT/campaign.log"
fi
if (( LOCAL )); then
  echo "local preflight: --local mode active (lanes=$lanes, log=$OUT/campaign.log)" | tee -a "$OUT/campaign.log"
  pids=()
  for ((k=0;k<lanes;k++)); do
    lane=$OUT/lanes/lane-$k.sh
    [[ -s $lane ]] || continue
    bash "$lane" &
    pids+=($!)
    printf '%s lane=%s submission=%s local_pid=%s\n' "$(date -Is)" "$k" "$lane" "${pids[-1]}" | tee -a "$OUT/campaign.log"
  done
  lane_rc=0
  for pid in "${pids[@]}"; do
    wait "$pid" || lane_rc=1
  done
  if [[ -f $OUT/STOP ]]; then
    echo "local campaign stopped with $OUT/STOP" | tee -a "$OUT/campaign.log" >&2
    exit 1
  fi
  exit "$lane_rc"
fi
# Preflight: full audit/status go to campaign.log only; stdout gets a short summary
# (ticket 10: the full output bloated Root's context). A bypassing heavy process
# stops the launch unless BENCH_ALLOW_SLOT_CONFLICT=1; never kill it.
audit_out=$(slot audit 2>&1) || true
status_out=$(slot status 2>&1) || true
printf '%s preflight\n$ slot audit\n%s\n$ slot status\n%s\n' "$(date -Is)" "$audit_out" "$status_out" >> "$OUT/campaign.log"
conflicts=$(grep -F '绕过了 slot' <<<"$audit_out" || true)
usage=$(grep -m1 -F '内存' <<<"$status_out" | sed 's/^ *//' || true)
pools=$(awk '/^=== 池 /{if(p!="")printf "%s run=%d queued=%d; ",p,r,q; p=$3; sub(/（.*/,"",p); r=q=0; next} $2=="running"{r++} $2=="queued"{q++} END{if(p!="")printf "%s run=%d queued=%d",p,r,q}' <<<"$status_out")
if [[ -n $conflicts ]]; then
  echo "slot preflight: $(wc -l <<<"$conflicts") heavy process(es) bypass slot (full output in $OUT/campaign.log):"
  printf '%s\n' "$conflicts"
  if [[ ${BENCH_ALLOW_SLOT_CONFLICT:-0} != 1 ]]; then
    echo 'Not launching: wait, lower concurrency, or report the conflict; BENCH_ALLOW_SLOT_CONFLICT=1 overrides.' | tee -a "$OUT/campaign.log"
    exit 6
  fi
else
  echo "slot preflight: audit clean; ${usage:-heavy.slice usage unknown}; ${pools:-pool status unknown} (full output in $OUT/campaign.log)"
fi
for ((k=0;k<lanes;k++)); do
  lane=$GENERATED_LANES/lane-$k.sh
  [[ -s $lane ]] || continue
  output=$(slot cpu -b -- bash "$lane" 2>&1) || { printf '%s\n' "$output" | tee -a "$LOG"; exit 1; }
  printf '%s lane=%s submission=%s slot_job=%s\n' "$(date -Is)" "$k" "$lane" "$output" | tee -a "$LOG"
done
