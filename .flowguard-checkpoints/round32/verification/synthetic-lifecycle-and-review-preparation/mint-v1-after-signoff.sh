#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
validation="$work/u16c-validation"
test ! -e "$validation/mint-v1.pid"
printf '%s\n' "$$" > "$validation/mint-v1.pid"
finish() { printf '%s\n' "$?" > "$validation/mint-v1.exit"; }
trap finish EXIT
while test ! -s "$validation/deferred-start.exit"; do
    if test -s "$work/u16b-validation/cold-retry.exit"; then
        test "$(cat "$work/u16b-validation/cold-retry.exit")" = 0
        test -s "$validation/deferred-start.exit"
        break
    fi
    if ! state=$(ps -p "$(cat "$work/u16b-validation/cold-retry.pid")" -o stat=) || [[ "$state" == Z* ]]; then
        test -s "$validation/deferred-start.exit"
        break
    fi
    sleep 5
done
test "$(cat "$validation/deferred-start.exit")" = 0
exec 8>"$work/repository-check.lock"
flock 8
export PATH="$work/venv/bin:$PATH" PYTHONNOUSERSITE=1
export PYTHONPATH="$work/FlowGuard"
cd "$work/FlowGuard"
python "$work/baseline/reap-processes.py" --receipt "$validation/mint-v1.receipt" -- \
    python -B "$validation/mint-legacy-review.py" "$validation"
rg -q '^child_exit=0$' "$validation/mint-v1.receipt"
rg -q '^fully_drained=True$' "$validation/mint-v1.receipt"
