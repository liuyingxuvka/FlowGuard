#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
v="$work/u16c-validation"
author=$(cat "$v/author.path")
repo="$work/FlowGuard"
parent=$(cat "$v/parent.commit")
finish() { printf '%s\n' "$?" > "$v/compat-retry.exit"; }
trap finish EXIT
printf '%s\n' "$$" > "$v/compat-retry.pid"
while test ! -s "$v/accept-when-green.exit"; do
    if ! mode=$(ps -p "$(cat "$v/accept-when-green.pid")" -o stat=) || [[ "$mode" == Z* ]]; then
        test -s "$v/accept-when-green.exit"
        break
    fi
    sleep 5
done
export PATH="$work/venv/bin:$PATH" PYTHONNOUSERSITE=1
exec 8>"$work/repository-check.lock"
flock -n 8
cd "$repo"
test "$(git rev-parse HEAD)" = "$parent"
test "$(git symbolic-ref HEAD)" = refs/heads/round32-codex
test "$(git ls-remote --heads origin refs/heads/round32-codex | cut -f1)" = "$parent"
test "$(git write-tree)" = c1adbf26f27e52b017c84f43a4a32ed7d55e3d0d
git diff --quiet
test -z "$(git ls-files --others --exclude-standard)"
git apply --reverse --index --check "$v/candidate-approved.patch"
python "$v/recover-initial-failure.py" "$work"
git apply --reverse --index "$v/candidate-approved.patch"
test -z "$(git status --porcelain)"
flock -u 8
bash "$v/run-author-compat.sh" "$work" > "$author/compat-launch.log" 2>&1
rg -q '^child_exit=0$' "$author/compat-scope.receipt"
rg -q '^fully_drained=True$' "$author/compat-scope.receipt"
python - "$v" "$author" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys
v, author = map(Path, sys.argv[1:])
review = json.loads((v/'compat-review.json').read_text())
assert review['acceptance'] == 'independent supported-scope review accepted'
assert hashlib.sha256((v/'candidate-compat.patch').read_bytes()).hexdigest() == review['sha256']
for name in ('parent', 'tree', 'sha256'):
    assert f'{name}={review[name]}' in (v/'candidate-compat.identity').read_text().splitlines()
for item in ('compat-ledger.receipt','compat-scope.receipt'):
    assert {'child_exit=0','fully_drained=True'}.issubset((author/item).read_text().splitlines())
summary = (author/'compat-scope.log').read_text()
assert re.search(r'^FlowGuard 7\.0 .*: 0 red([,;]|$)', summary, re.M)
passed = int(re.findall(r'\b(\d+) passed\b', summary)[-1])
assert passed >= 209
result = {name: review[name] for name in ('parent','tree','sha256')}
result.update(independent='accept', author_passed=passed)
(v/'final-scoped.json').write_text(json.dumps(result,indent=2)+'\n')
PY
cp "$author/compat-scope.receipt" "$v/author-focused.receipt"
cp "$v/compat-review.json" "$v/independent-review.json"
cp "$v/candidate-compat.identity" "$v/candidate-approved.identity"
tree=$(rg -o --replace '$1' '^tree=([0-9a-f]{40})$' "$v/candidate-compat.identity")
digest=$(rg -o --replace '$1' '^sha256=([0-9a-f]{64})$' "$v/candidate-compat.identity")
bash "$work/integrate-reviewed-unit.sh" "$work" u16c "$v/candidate-compat.patch" "$digest" "$tree" \
    'Back up structural proof with compatible finding serialization' \
    tests/intent_engine/test_writer_reviews.py \
    tests/intent_engine/test_catalog_sites.py::test_known_site_findings_unchanged_from_7_0 \
    tests/intent_engine/test_standing_backlog.py::test_legacy_label_review_still_uses_its_original_file_proof \
    tests/intent_engine/test_standing_backlog.py::test_reviewed_copies_leave_the_inventory_and_only_changed_evidence_reopens \
    tests/intent_engine/test_standing_backlog.py::test_review_requires_live_historical_evidence_and_never_waives_a_red \
    tests/intent_engine/test_owner_copies.py::test_known_entry_on_7_0_copies_name_still_matches \
    tests/structure/test_schema_readers.py > "$v/integration.log" 2>&1
bash "$v/finish-and-handoff.sh" "$work" > "$v/handoff.log" 2>&1
bash "$v/start-next.sh" "$work" > "$v/next-task.log" 2>&1
