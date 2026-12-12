#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
patch=$(realpath "$2")
patch_sha=$3
tree=$4
validation="$work/u13a-validation"
repo="$work/FlowGuard"
remote_ref=refs/heads/round32-codex
parent=$(cat "$validation/parent.commit")
test "$parent" = 4ce046a2590baa45cdf3dbab33176d87e3a72189
case "$patch" in "$work"/*/*.patch) ;; *) exit 2 ;; esac
[[ "$patch_sha" =~ ^[0-9a-f]{64}$ && "$tree" =~ ^[0-9a-f]{40}$ ]]
test "$(sha256sum "$patch" | cut -d' ' -f1)" = "$patch_sha"
test "$(cat "$validation/start-wrapper.exit")" = 0
rg -q '^child_exit=0$' "$validation/new-task.receipt"
rg -q '^fully_drained=True$' "$validation/new-task.receipt"
for suffix in integration.exit focused.log ledger.log ordinary.exit ordinary.log exact-signoff.commit; do
    test ! -e "$validation/$suffix"
done

finish() {
    status=$?
    printf '%s\n' "$status" > "$validation/integration.exit.tmp"
    mv "$validation/integration.exit.tmp" "$validation/integration.exit"
}
trap finish EXIT
cd "$repo"
test "$(git symbolic-ref HEAD)" = "$remote_ref"
test "$(git rev-parse HEAD)" = "$parent"
test -z "$(git status --porcelain)"
test "$(git ls-remote --heads origin "$remote_ref" | cut -f1)" = "$parent"
GIT_INDEX_FILE="$validation/reconstructed.index" git read-tree "$parent"
GIT_INDEX_FILE="$validation/reconstructed.index" git apply --cached "$patch"
test "$(GIT_INDEX_FILE="$validation/reconstructed.index" git write-tree)" = "$tree"
git diff --quiet "$parent" "$tree" -- .flowguard/requests .flowguard/rules.toml
git apply --index --check "$patch"
git apply --index "$patch"
git diff --cached --check
test "$(git write-tree)" = "$tree"
git diff --quiet

export PATH="$work/venv/bin:$PATH"
export GIT_AUTHOR_NAME=Codex GIT_COMMITTER_NAME=Codex
export TMPDIR="$validation/tmp" PYTHONNOUSERSITE=1
export npm_config_cache="$work/npm-cache" PIP_CACHE_DIR="$work/pip-cache"
bash "$work/save-flowguard-checkpoint.sh" "$work" "$validation" "$tree" 'U13a owner rule drift advisory' \
    > "$validation/source-checkpoint.log" 2>&1
python "$work/baseline/reap-processes.py" --receipt "$validation/ledger.receipt" -- \
    python -m flowguard ledger check > "$validation/ledger.log" 2>&1
rg -q '0 red.*0 unverified' "$validation/ledger.log"
python "$work/baseline/reap-processes.py" --receipt "$validation/focused.receipt" -- \
    python -I -m pytest -q tests/intent_engine/test_init_rules_block.py tests/intent_engine/test_installation_preview.py \
    tests/intent_engine/test_sources_strict.py tests/intent_engine/test_last_run.py tests/test_public_docs.py \
    tests/test_readme_mirror.py tests/test_ascii_text.py > "$validation/focused.log" 2>&1
rg -q '^child_exit=0$' "$validation/focused.receipt"
rg -q '^fully_drained=True$' "$validation/focused.receipt"
bash "$work/run-unit-check.sh" "$work" "$validation" "$tree" ordinary > "$validation/ordinary.log" 2>&1
test "$(cat "$validation/ordinary.exit")" = 0
test "$(head -n1 "$validation/ordinary.log")" = "$parent $tree"
rg -q '^child_exit=0$' "$validation/ordinary.receipt"
rg -q '^fully_drained=True$' "$validation/ordinary.receipt"
rg -q '^FlowGuard 7\.0 .*: 0 red([,;]|$)' "$validation/ordinary.log"
if rg -q '^(recorded|loosened):' "$validation/ordinary.log"; then
    printf 'Review the unexpected record changes before signing off.\n' >&2
    exit 1
fi

exec 8>"$work/repository-check.lock"
flock -n 8
test "$(git symbolic-ref HEAD)" = "$remote_ref"
test "$(git rev-parse HEAD)" = "$parent"
test "$(git ls-remote --heads origin "$remote_ref" | cut -f1)" = "$parent"
test "$(git write-tree)" = "$tree"
test -z "$(git ls-files --others --exclude-standard)"
git diff --quiet
git diff --cached --check
git commit -F "$validation/commit-message.txt"
commit=$(git rev-parse HEAD)
test "$(git rev-parse HEAD^{tree})" = "$tree"
test -z "$(git status --porcelain)"
git push --porcelain origin "HEAD:$remote_ref"
test "$(git ls-remote --heads origin "$remote_ref" | cut -f1)" = "$commit"
printf '%s\n' "$commit" > "$validation/exact-signoff.commit"
