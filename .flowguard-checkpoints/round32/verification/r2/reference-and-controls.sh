#!/usr/bin/env bash
set -euo pipefail
WORK=$(cat /workspace/scratch/fg32/work.path)
expected_base=$1
test "$(git -C "$WORK/FlowGuard" rev-parse HEAD)" = "$expected_base"
test -z "$(git -C "$WORK/FlowGuard" status --porcelain)"
test "$(git -C "$WORK/reference-7.0.0/source" rev-parse HEAD)" = 1978ef770b86001ab427941ea8888c304fefbe3d

cd "$WORK/b-removal-prep/r2-witness" || exit 1
reference_python="$WORK/reference-7.0.0/venv311/bin/python"
pre_r2_python="$WORK/venv/bin/python"
witness_root=$PWD
run_root=$(mktemp -d "$witness_root/runs.XXXXXXXX") || exit 1
unset PYTHONPATH PYTEST_ADDOPTS
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1

record() {
    local label=$1 result=0
    shift
    "$@" > "$run_root/$label.out" 2>&1 || result=$?
    printf '%s\n' "$result" > "$run_root/$label.rc"
}

fixture_arm() {
    local label=$1 interpreter=$2
    mkdir "$run_root/$label" || return
    cp -R "$witness_root/fixture/." "$run_root/$label/" || return
    cd "$run_root/$label" || return
    git init -q -b main || return
    git config user.name 'Synthetic R2 fixture' || return
    git config user.email 'fixture@example.invalid' || return
    git add -- .gitignore pyproject.toml policy.txt app.py tests || return
    git commit -qm 'Synthetic dispatch baseline' || return
    record "$label-init-task" "$interpreter" -m flowguard new-task
    test "$(cat "$run_root/$label-init-task.rc")" = 0
}

edit_case() {
    "$1" - "$2" <<'PY'
from pathlib import Path
import sys

mode = sys.argv[1]
filename, before, after = {
    'total': ('tests/intent/dispatch_policy.py', "anchor='DISPATCH',\n      source='doc policy.txt \"An approved request is accepted.\"')",
              "anchor='DISPATCH', total=True,\n      source='doc policy.txt \"An approved request is accepted.\"')"),
    'cover': ('tests/intent/dispatch_policy.py', 'return False if not approved and not rush else None',
              'return False if not approved else None'),
    'mutate': ('app.py', 'return approved\n', 'return approved or rush\n'),
}[mode]
path = Path(filename)
raw = path.read_bytes()
assert raw.count(before.encode()) == 1, (mode, filename)
path.write_bytes(raw.replace(before.encode(), after.encode(), 1))
PY
}

# Activate the gap in the release and the exact pre-R2 source separately.
for label in release active; do
    if [[ $label == release ]]; then test_python=$reference_python; else test_python=$pre_r2_python; fi
    fixture_arm "$label" "$test_python" || exit 1
    edit_case "$test_python" total || exit 1
    git add -- tests/intent/dispatch_policy.py && git commit -qm 'Require a decision on every Boolean pair' || exit 1
    record "$label-native" "$test_python" -m pytest -q -p no:flowguard.intent.plugin tests/test_dispatch.py
    record "$label-check" "$test_python" -m flowguard check --all
    record "$label-detail" "$test_python" -m flowguard show --last --full
    record "$label-rule" "$test_python" -m flowguard show --full APPROVED
done

# Negative control for the flag itself: same gap and same production behavior, without total=True.
fixture_arm partial "$pre_r2_python" || exit 1
record partial-check "$pre_r2_python" -m flowguard check --all
record partial-detail "$pre_r2_python" -m flowguard show --last --full
record partial-rule "$pre_r2_python" -m flowguard show --full APPROVED

# Positive control for complete coverage: the second predicate closes the only gap.
fixture_arm complete "$pre_r2_python" || exit 1
edit_case "$pre_r2_python" total && edit_case "$pre_r2_python" cover || exit 1
git add -- tests/intent/dispatch_policy.py && git commit -qm 'Give the last case a refusal' || exit 1
record complete-check "$pre_r2_python" -m flowguard check --all
record complete-detail "$pre_r2_python" -m flowguard show --last --full
record complete-rule "$pre_r2_python" -m flowguard show --full APPROVED

printf 'Synthetic witness receipts: %s\n' "$run_root"
