#!/usr/bin/env bash
set -euo pipefail
WORK=$(cat /workspace/scratch/fg32/work.path)
expected_base=$1
expected_tree=$2
test "$(git -C "$WORK/FlowGuard" rev-parse HEAD)" = "$expected_base"
test "$(git -C "$WORK/FlowGuard" write-tree)" = "$expected_tree"
git -C "$WORK/FlowGuard" diff --quiet

cd "$WORK/b-removal-prep/r2-witness" || exit 1
reference_python="$WORK/reference-7.0.0/venv311/bin/python"
pre_r2_python="$WORK/venv/bin/python"
candidate_python="$WORK/venv/bin/python"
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

# The obsolete flag must produce its explicit R2 refusal.
fixture_arm removed "$candidate_python" || exit 1
edit_case "$candidate_python" total || exit 1
git add -- tests/intent/dispatch_policy.py && git commit -qm 'Use the old coverage option' || exit 1
record removed-check "$candidate_python" -m flowguard check --all
record removed-detail "$candidate_python" -m flowguard show --last --full

# Remove the flag. Keep the two partial declarations and mutate only the previously unchecked business input.
fixture_arm candidate-missing "$candidate_python" || exit 1
edit_case "$candidate_python" mutate || exit 1
git add -- app.py && git commit -qm 'Accept the unapproved rush request by mistake' || exit 1
record candidate-missing-native "$candidate_python" -m pytest -q -p no:flowguard.intent.plugin tests/test_dispatch.py
record candidate-missing-static "$candidate_python" -m flowguard check --static --all
record candidate-missing-check "$candidate_python" -m flowguard check --all
record candidate-missing-detail "$candidate_python" -m flowguard show --last --full
# --deep still exists at the planned R2 point. Record separately so an unexpected finding can be investigated.
record candidate-missing-deep "$candidate_python" -m flowguard check --all --deep
record candidate-missing-deep-detail "$candidate_python" -m flowguard show --last --full

# Migration to a normal, independent finite table test. Prove a safe parent passes before introducing the same mistake.
fixture_arm migrated "$candidate_python" || exit 1
cp "$witness_root/migration/test_dispatch_exhaustive.py" tests/test_dispatch_exhaustive.py || exit 1
git add -- tests/test_dispatch_exhaustive.py && git commit -qm 'Check all four dispatch cases using ordinary tests' || exit 1
record migrated-valid-native "$candidate_python" -m pytest -q -p no:flowguard.intent.plugin tests/test_dispatch_exhaustive.py
record migrated-valid-check "$candidate_python" -m flowguard check --all
edit_case "$candidate_python" mutate || exit 1
git add -- app.py && git commit -qm 'Accept the unapproved rush request by mistake' || exit 1
record migrated-mutated-native "$candidate_python" -m pytest -q -p no:flowguard.intent.plugin tests/test_dispatch_exhaustive.py
record migrated-mutated-check "$candidate_python" -m flowguard check --all

test "$(git -C "$WORK/FlowGuard" rev-parse HEAD)" = "$expected_base"
test "$(git -C "$WORK/FlowGuard" write-tree)" = "$expected_tree"
git -C "$WORK/FlowGuard" diff --quiet
printf 'Synthetic candidate witness receipts: %s\n' "$run_root"
