#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
v="$work/u16c-validation"
next="$work/u16d-validation"
product="$work/FlowGuard"
mkdir -p "$next/tmp"
finish() { printf '%s\n' "$?" > "$next/deferred-start.exit"; }
trap finish EXIT
for name in ordinary integration handoff; do test "$(cat "$v/$name.exit")" = 0; done
parent=$(cat "$v/exact-signoff.commit")
test "$(git -C "$product" symbolic-ref HEAD)" = refs/heads/round32-codex
test "$(git -C "$product" rev-parse HEAD)" = "$parent"
test "$(git -C "$product" ls-remote --heads origin refs/heads/round32-codex | cut -f1)" = "$parent"
test -z "$(git -C "$product" status --porcelain)"
test ! -e "$next/new-task.receipt"
exec 8>"$work/repository-check.lock"
flock -n 8
export PATH="$work/venv/bin:$PATH" TMPDIR="$next/tmp" PYTHONNOUSERSITE=1
cd "$product"
python "$work/baseline/reap-processes.py" --receipt "$next/new-task.receipt" -- python -m flowguard new-task > "$next/new-task.log" 2>&1
rg -q '^child_exit=0$' "$next/new-task.receipt"
rg -q '^fully_drained=True$' "$next/new-task.receipt"
test -z "$(git status --porcelain)"
printf '%s\n' "$parent" > "$next/parent.commit"
