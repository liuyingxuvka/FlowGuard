#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
validation="$work/u16c-validation"
author=$(cat "$validation/author.path")
parent=$(cat "$validation/parent.commit")
digest=$(rg -o --replace '$1' '^sha256=([0-9a-f]{64})$' "$validation/candidate-compat.identity")
finish() { printf '%s\n' "$?" > "$author/compat.exit"; }
trap finish EXIT
printf '%s\n' "$$" > "$author/compat.pid"
cd "$author/source"
verify() {
  test "$(git rev-parse HEAD)" = "$parent"
  test "$(git diff --binary -- | sha256sum | cut -d ' ' -f 1)" = "$digest"
  test -z "$(git ls-files --others --exclude-standard)"
  git diff --check
}
verify
export PATH="$work/venv/bin:$PATH" PYTHONPATH="$author/source" PYTHONNOUSERSITE=1 TMPDIR="$author/tmp"
export npm_config_cache="$work/npm-cache"
exec 8>"$work/repository-check.lock"
flock -n 8
python "$work/baseline/reap-processes.py" --receipt "$author/compat-ledger.receipt" -- python -m flowguard ledger check > "$author/compat-ledger.log" 2>&1
python "$work/baseline/reap-processes.py" --receipt "$author/compat-scope.receipt" -- \
  python -m pytest -q tests/intent_engine/test_writer_reviews.py tests/intent_engine/test_standing_backlog.py \
  tests/intent_engine/test_catalog.py tests/intent_engine/test_saved_keys_80.py tests/intent_engine/test_catalog_sites.py \
  tests/intent_engine/test_owner_copies.py::test_known_entry_on_7_0_copies_name_still_matches \
  tests/intent_engine/test_owner_copies.py::test_known_add_accepts_new_cluster_name \
  tests/structure/test_schema_readers.py tests/structure/test_ts_prisma_facts.py > "$author/compat-scope.log" 2>&1
verify
