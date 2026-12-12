#!/usr/bin/env bash
set -euo pipefail
work=$(cd "$1" && pwd -P)
v="$work/u16c-validation"
next="$work/u16d-validation"
temp="$work/Temp"
product="$work/FlowGuard"
relative='handoffs/2026-12-10-第32轮-FlowGuard8.0/实施报告.md'
export PATH="$work/venv/bin:$PATH" PYTHONNOUSERSITE=1
finish() { printf '%s\n' "$?" > "$v/handoff.exit"; }
trap finish EXIT
test ! -e "$v/finalized.json"
python "$v/handoff-summary.py" "$work" collect "$v"
mapfile -d '' -t counts < <(find "$v/tmp" -type f -name counts.json -path '*/pytest-of-*/*' -newer "$v/ordinary.pid" -print0 | sort -z)
for file in "${counts[@]}"; do
    part=${file#"$v/tmp/"}
    install -D -m 0644 -- "$file" "$v/generated-counts/$part"
done
printf '%s\n' "${#counts[@]}" > "$v/generated-count-count.txt"
files=(acceptance.json candidate-approved.identity final-scoped.json independent-review.json ledger.receipt focused.receipt
       ordinary.receipt author-focused.receipt legacy-writer-v1.toml mint-v1.receipt)
for pos in "${!files[@]}"; do files[$pos]="$v/${files[$pos]}"; done
bash "$work/archive-recovery-evidence.sh" "$work" 'Record exact structural review proof acceptance' accepted-structural-review-proof "${files[@]}" > "$v/accepted-checkpoint.log" 2>&1
backup=$(tail -n1 "$v/accepted-checkpoint.log")
test "$(git -C "$product" ls-remote --heads origin refs/heads/round32-codex-checkpoint | cut -f1)" = "$backup"
printf '%s\n' "$backup" > "$v/accepted-evidence.commit"
test -z "$(git -C "$temp" status --porcelain)"
python "$v/handoff-summary.py" "$work" report "$temp/$relative"
git -C "$temp" diff --check
git -C "$temp" diff -- "$relative" | sed -n '/^+[^+]/p' > "$v/temp-added.txt"
if rg -q '11_Customer_Meetings|[[:alnum:]._%+-]+@[[:alnum:].-]+\.[[:alpha:]]{2,}|/dev/shm/|BEGIN.*PRIVATE KEY' "$v/temp-added.txt"; then exit 5; fi
test "$(git -C "$temp" status --porcelain | wc -l)" = 1
git -C "$temp" add -- "$relative"
GIT_AUTHOR_NAME=Codex GIT_COMMITTER_NAME=Codex git -C "$temp" commit -m 'Record review proof compatibility and verified changes'
git -C "$temp" push --porcelain origin HEAD:refs/heads/main
report=$(git -C "$temp" rev-parse HEAD)
test "$(git -C "$temp" ls-remote --heads origin refs/heads/main | cut -f1)" = "$report"
python - "$v" "$backup" "$report" <<'PY'
import json
from pathlib import Path
import sys

folder = Path(sys.argv[1])
result = {'acceptance': json.loads((folder / 'acceptance.json').read_text()),
          'flowguard_evidence': sys.argv[2], 'temp_report': sys.argv[3]}
(folder / 'finalized.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
print((folder / 'finalized.json').read_text())
PY
