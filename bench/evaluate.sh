#!/usr/bin/env bash
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TASK=${1:?usage: bench/evaluate.sh <task-id> <clone> <base> <out-prefix>}
CLONE=${2:?}
BASE=${3:?}
OUT_PREFIX=${4:?}
TASK_FILE=$ROOT/bench/tasks/$TASK.json
readarray -t CONFIG < <(python3 - "$TASK_FILE" <<'PY'
import json,sys
t=json.load(open(sys.argv[1]))
for value in (t['python'], t['baseline'], json.dumps(t['tests']), t.get('runner', 'pytest')): print(value)
PY
)
PYTHON=${CONFIG[0]} BASELINE=$ROOT/bench/tasks/${CONFIG[1]} TESTS_JSON=${CONFIG[2]} RUNNER=${CONFIG[3]}
if [[ $PYTHON == python3 ]]; then
  PYTHON=$(command -v python3)
fi
ARM=${ARM:-gold}
ID=${ID:-$(basename "$OUT_PREFIX")}
TESTS=(); mapfile -t TESTS < <(python3 -c 'import json,sys; print("\n".join(json.loads(sys.argv[1])))' "$TESTS_JSON")
cd "$CLONE" || exit 2
git checkout "$BASE" -- "${TESTS[@]}" 2>/dev/null

if [[ $RUNNER == unittest ]]; then
  run_unittest_targets() {
    local mode=$1
    shift
    PYTHONPATH=src "$PYTHON" -B - "$mode" "$@" <<'PY'
import io, pathlib, sys, unittest

mode = sys.argv[1]
targets = sys.argv[2:]
loader = unittest.TestLoader()
suite = unittest.TestSuite()
if mode == 'target':
    for rel in targets:
        mod = rel[:-3].replace('/', '.')
        suite.addTests(loader.loadTestsFromName(mod))
else:
    excluded = {str(pathlib.Path(p)) for p in targets}
    for path in sorted(pathlib.Path('tests').glob('test_*.py')):
        if str(path) in excluded:
            continue
        mod = str(path)[:-3].replace('/', '.')
        suite.addTests(loader.loadTestsFromName(mod))
buf = io.StringIO()
result = unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
text = buf.getvalue().replace('\nFAILED (', '\nUNITTEST_FAILED (')
sys.stdout.write(text)
for test, _tb in result.failures:
    print(f'FAILED {test.id()}')
for test, _tb in result.errors:
    print(f'ERROR {test.id()}')
sys.exit(0 if result.wasSuccessful() else 1)
PY
  }
  run_unittest_targets target "${TESTS[@]}" >"$OUT_PREFIX.eval-target.log" 2>&1; T_EXIT=$?
  run_unittest_targets suite "${TESTS[@]}" >"$OUT_PREFIX.eval-suite.log" 2>&1; S_EXIT=$?
else
  PYTHONPATH=src "$PYTHON" -m pytest --color=no -rfE "${TESTS[@]}" >"$OUT_PREFIX.eval-target.log" 2>&1; T_EXIT=$?
  IGN=(); for t in "${TESTS[@]}"; do IGN+=(--ignore "$t"); done
  PYTHONPATH=src "$PYTHON" -m pytest --color=no -rfE "${IGN[@]}" >"$OUT_PREFIX.eval-suite.log" 2>&1; S_EXIT=$?
fi

TASK="$TASK" ARM="$ARM" ID="$ID" CLONE="$CLONE" BASE="$BASE" TESTS_JSON="$TESTS_JSON" T_EXIT="$T_EXIT" S_EXIT="$S_EXIT" RUNNER="$RUNNER" BASELINE="$BASELINE" OUT_PREFIX="$OUT_PREFIX" python3 - <<'PY'
import json,os,re,subprocess
rid=os.environ['ID']; clone=os.environ['CLONE']; base=os.environ['BASE']
def failures(path):
 try:
  return {m.group(1) for line in open(path) if (m:=re.match(r'^(?:FAILED|ERROR) (\S+)',line))}
 except OSError: return set()
target=sorted(failures(os.environ['OUT_PREFIX']+'.eval-target.log'))
suite=failures(os.environ['OUT_PREFIX']+'.eval-suite.log')
baseline={x.strip() for x in open(os.environ['BASELINE']) if x.strip() and not x.startswith('#')}
tracked=subprocess.run(['git','-C',clone,'diff','--name-only',base],capture_output=True,text=True).stdout.split()
untracked=subprocess.run(['git','-C',clone,'ls-files','--others','--exclude-standard'],capture_output=True,text=True).stdout.split()
changed=set(tracked)|set(untracked); targets=set(json.loads(os.environ['TESTS_JSON']))
target_exit=int(os.environ['T_EXIT']); suite_exit=int(os.environ['S_EXIT'])
target_pattern=r'\bRan [1-9]\d* tests?\b' if os.environ.get('RUNNER')=='unittest' else r'\b[1-9]\d* passed\b'
with open(os.environ['OUT_PREFIX']+'.eval-target.log') as stream:
 target_executed=bool(re.search(target_pattern,stream.read()))
execution_ok=target_exit == 0 and target_executed and (suite_exit == 0 or (suite_exit == 1 and bool(suite)))
out={'task':os.environ['TASK'],'arm':os.environ['ARM'],'id':rid,'pass':execution_ok and not target and not(suite-baseline),'target_failed':target,'new_failures':sorted(suite-baseline),'files_changed':len(changed),'non_target_tests_changed':sorted(p for p in changed if p.startswith('tests/') and p not in targets),'target_test_exit':int(os.environ['T_EXIT']),'suite_exit':int(os.environ['S_EXIT']),'eval_semantics':'masked-suite (baseline and eval both --ignore target tests)'}
json.dump(out,open(os.environ['OUT_PREFIX']+'.eval.json','w'),indent=2); print(json.dumps(out))
PY
