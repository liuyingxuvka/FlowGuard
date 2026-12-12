#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
prior="$work/u13a-validation"
next="$work/u13b-validation"
repo="$work/FlowGuard"
parent=$(cat "$prior/exact-signoff.commit")
for phase in ordinary integration; do
    test "$(cat "$prior/$phase.exit")" = 0
done
test "$(git -C "$repo" rev-parse HEAD)" = "$parent"
test "$(git -C "$repo" rev-parse HEAD^{tree})" = "$2"
test "$(git -C "$repo" ls-remote --heads origin refs/heads/round32-codex | cut -f 1)" = "$parent"
test -z "$(git -C "$repo" status --porcelain)"
test ! -e "$next/new-task.receipt"
export PATH="$work/venv/bin:$PATH"
export TMPDIR="$next/tmp" PYTHONNOUSERSITE=1
cd "$repo"
python "$work/baseline/reap-processes.py" --receipt "$next/new-task.receipt" -- \
    python -m flowguard new-task > "$next/new-task.log" 2>&1
rg -q '^child_exit=0$' "$next/new-task.receipt"
rg -q '^fully_drained=True$' "$next/new-task.receipt"
test -z "$(git status --porcelain)"
printf '%s\n' "$parent" > "$next/parent.commit"
