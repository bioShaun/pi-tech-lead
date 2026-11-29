#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TASK_ID=${1:?usage: bench/prepare-clone.sh <task-id> <dest>}
DEST=${2:?usage: bench/prepare-clone.sh <task-id> <dest>}
TASK_FILE=$ROOT/bench/tasks/$TASK_ID.json
[[ -f $TASK_FILE ]] || { echo "missing task: $TASK_ID" >&2; exit 2; }
readarray -t CONFIG < <(python3 - "$TASK_FILE" <<'PY'
import json, sys
task = json.load(open(sys.argv[1]))
for value in (task['repo'], task['target'], task['parent'], *task['tests']):
    print(value)
print(json.dumps(task.get('testRefs', {})))
PY
)
REPO=${CONFIG[0]} TARGET=${CONFIG[1]} PARENT=${CONFIG[2]}
TESTS=("${CONFIG[@]:3:${#CONFIG[@]}-4}")
TEST_REFS=${CONFIG[-1]}

if [[ $REPO == BUNDLE:* ]]; then
  BUNDLE_NAME=${REPO#BUNDLE:}
  BUNDLE_FILE=$ROOT/bench/fixtures/$BUNDLE_NAME/$BUNDLE_NAME.bundle
  [[ -f $BUNDLE_FILE ]] || { echo "missing fixture bundle: $BUNDLE_FILE" >&2; exit 2; }
  REPO_CACHE=${TMPDIR:-/project/tmp}/ppo-fixture-repos/$BUNDLE_NAME
  mkdir -p "$(dirname "$REPO_CACHE")"
  if [[ ! -d $REPO_CACHE/.git ]] || ! git -C "$REPO_CACHE" cat-file -e "$TARGET^{commit}" 2>/dev/null || ! git -C "$REPO_CACHE" cat-file -e "$PARENT^{commit}" 2>/dev/null; then
    rm -rf "$REPO_CACHE"
    git clone -q "$BUNDLE_FILE" "$REPO_CACHE"
  fi
  REPO=$REPO_CACHE
fi

rm -rf "$DEST"
git init -q "$DEST"
git -C "$DEST" fetch -q --no-tags "file://$REPO" "$PARENT"
git -C "$DEST" checkout -q --detach FETCH_HEAD
git -C "$DEST" config user.email bench@example.com
git -C "$DEST" config user.name bench
for path in "${TESTS[@]}"; do
  ref=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get(sys.argv[2], sys.argv[3]))' "$TEST_REFS" "$path" "$TARGET")
  mkdir -p "$DEST/$(dirname "$path")"
  git -C "$REPO" show "$ref:$path" >"$DEST/$path"
done
git -C "$DEST" add -A
git -C "$DEST" commit -qm 'bench: target tests'
printf 'BASE=%s\n' "$(git -C "$DEST" rev-parse HEAD)"
