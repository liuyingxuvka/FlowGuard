#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
v="$work/u16c-validation"
author=$(cat "$v/author.path")
finish() { printf '%s\n' "$?" > "$v/accept-when-green.exit"; }
trap finish EXIT
test ! -e "$v/accept-when-green.pid"
printf '%s\n' "$$" > "$v/accept-when-green.pid"
while test ! -s "$author/approved.exit"; do
    if ! state=$(ps -p "$(cat "$author/approved.pid")" -o stat=) || [[ "$state" == Z* ]]; then
        test -s "$author/approved.exit"
        break
    fi
    sleep 5
done
test "$(cat "$author/approved.exit")" = 0
export PATH="$work/venv/bin:$PATH" PYTHONNOUSERSITE=1
python - "$v" "$author" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys
v, author = map(Path, sys.argv[1:])
review = json.loads((v/'independent-review.json').read_text())
assert review['acceptance'] == 'independent supported-scope review accepted'
for name in ('parent', 'tree', 'sha256'):
    assert f'{name}={review[name]}' in (v/'candidate-approved.identity').read_text().splitlines()
assert hashlib.sha256((v/'candidate-approved.patch').read_bytes()).hexdigest() == review['sha256']
for item in ('approved-ledger.receipt', 'approved-scope.receipt'):
    assert {'child_exit=0', 'fully_drained=True'}.issubset((author/item).read_text().splitlines())
summary = (author/'approved-scope.log').read_text()
assert re.search(r'^FlowGuard 7\.0 .*: 0 red([,;]|$)', summary, re.M)
passed = int(re.findall(r'\b(\d+) passed\b', summary)[-1])
assert passed >= 208
result = {name: review[name] for name in ('parent', 'tree', 'sha256')}
result.update(independent='accept', author_passed=passed)
(v/'final-scoped.json').write_text(json.dumps(result, indent=2)+'\n')
PY
cp "$author/approved-scope.receipt" "$v/author-focused.receipt"
tree=$(rg -o --replace '$1' '^tree=([0-9a-f]{40})$' "$v/candidate-approved.identity")
digest=$(rg -o --replace '$1' '^sha256=([0-9a-f]{64})$' "$v/candidate-approved.identity")
bash "$work/integrate-reviewed-unit.sh" "$work" u16c "$v/candidate-approved.patch" "$digest" "$tree" \
    'Back up the independently reviewed structural proof' \
    tests/intent_engine/test_writer_reviews.py \
    tests/intent_engine/test_standing_backlog.py::test_reviewed_copies_leave_the_inventory_and_only_changed_evidence_reopens \
    tests/intent_engine/test_standing_backlog.py::test_review_requires_live_historical_evidence_and_never_waives_a_red \
    tests/intent_engine/test_owner_copies.py::test_known_entry_on_7_0_copies_name_still_matches \
    tests/structure/test_schema_readers.py > "$v/integration.log" 2>&1
bash "$v/finish-and-handoff.sh" "$work" > "$v/handoff.log" 2>&1
bash "$v/start-next.sh" "$work" > "$v/next-task.log" 2>&1
