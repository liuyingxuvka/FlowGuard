#!/usr/bin/env bash
set -euo pipefail

fg_work=$(cd "$1" && pwd -P)
fg_results=$(cd "$2" && pwd -P)
fg_pin=1978ef770b86001ab427941ea8888c304fefbe3d
fg_reference="$fg_work/reference-7.0.0/source"
case "$fg_results" in
    "$fg_work"/d3-validation.*) ;;
    *) printf 'Use a new outside D3 results directory under the round workspace.\n' >&2; exit 2 ;;
esac
test -z "$(ls -A -- "$fg_results")"
export PATH="$fg_work/reference-7.0.0/venv311/bin:$PATH"
export PYTHONNOUSERSITE=1
export NO_COLOR=1
unset PYTEST_ADDOPTS PYTEST_PLUGINS PYTHONPATH PYTHONSTARTUP FLOWGUARD_BASE FLOWGUARD_PYTHON FLOWGUARD_TIMING

exec 8>"$fg_work/repository-check.lock"
flock -n 8
finish() {
    result=$?
    printf '%s\n' "$result" > "$fg_results/exit.tmp"
    mv "$fg_results/exit.tmp" "$fg_results/exit"
}
trap finish EXIT
printf '%s\n' "$$" > "$fg_results/pid"
test "$(git -C "$fg_reference" rev-parse HEAD)" = "$fg_pin"
test "$(git -C "$fg_reference" rev-parse --is-shallow-repository)" = false
python -m pip list --format=json > "$fg_results/python-dependencies.json"
python -VV > "$fg_results/python-version.txt"

for arm in ordinary deep; do
    fg_clone="$fg_results/$arm"
    git -c core.autocrlf=false clone --no-local --no-checkout -q -- "$fg_reference" "$fg_clone"
    git -C "$fg_clone" -c core.autocrlf=false switch -q --detach "$fg_pin"
    git -C "$fg_clone" config core.autocrlf false
    (
        cd "$fg_clone"
        test -z "$(git status --porcelain)"
        test "$(git rev-parse HEAD)" = "$fg_pin"
        test "$(git rev-parse --is-shallow-repository)" = false
        test ! -e .flowguard/cache
        python -c 'import pathlib,flowguard; assert pathlib.Path(flowguard.__file__).resolve().is_relative_to(pathlib.Path.cwd()); assert flowguard.__version__ == "7.0.0"'
        export TMPDIR="$fg_results/$arm-tmp"
        export PIP_CACHE_DIR="$fg_results/$arm-pip"
        export npm_config_cache="$fg_results/$arm-npm"
        mkdir -p "$TMPDIR"
        args=(python -m flowguard check --all --base "$fg_pin")
        if [[ "$arm" == deep ]]; then
            args+=(--deep)
        fi
        printf '%q ' "${args[@]}"
        printf '\n'
        code=0
        python "$fg_work/baseline/reap-processes.py" --receipt "$fg_results/$arm.receipt" -- "${args[@]}" || code=$?
        printf '%s\n' "$code" > "$fg_results/$arm.exit"
        test "$code" = 0 || test "$code" = 1
        rg -q "^child_exit=$code$" "$fg_results/$arm.receipt"
        rg -q '^fully_drained=True$' "$fg_results/$arm.receipt"
        test -z "$(git status --porcelain)"
        python -m flowguard show --last --full > "$fg_results/$arm.show-last.log"
    ) > "$fg_results/$arm.log" 2>&1
done

python -I -B "$fg_work/gw-prep/d3-pair-receipts.py" \
    "$fg_results/ordinary" "$(cat "$fg_results/ordinary.exit")" \
    "$fg_results/deep" "$(cat "$fg_results/deep.exit")" "$fg_results/pair.json"
