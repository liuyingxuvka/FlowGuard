# R2 witness for `total=True`

This draft is synthetic. No command in the protocol has been run. It was designed from the release `v7.0.0` (`1978ef77`) and the accepted source at `72bda82d`. The old engine's `check_key` determines gaps on the union of active predicates under one `decides` key. `run_rules` makes the gap red for the rule declaring `total=True`. `_cases_of` includes only cells with a usable effective answer in the rule-to-code comparison. The finite-domain helper treats booleans as exhaustive. See `flowguard/intent/engine.py` (`check_key`, `run_rules`, `_cases_of`), `flowguard/intent/cells.py` (`read_predicate`) and the `test_a_total_key_cannot_hide_a_gap` and `test_a_violated_rule_has_the_next_step_of_its_kind_in_pytest_and_every_check` examples in the reference tag.

## Independent truth table for the fixture

Both active rules use `decides='dispatch'`, fields `approved` and `rush` and the same typed production home. They borrow no production value and have separate literal document sources and agreeing rows. The single intended hole is **unapproved rush**, where neither predicate returns a decision. Two rules never give contradictory answers. The production function deliberately implements the whole behavior correctly before the mutation. The existing native suite exercises the other three combinations.

| Approved | Rush | `APPROVED` | `ROUTINE` | Expected project answer |
| --- | --- | --- | --- | --- |
| False | False | abstain | False | False |
| False | True | abstain | abstain | False |
| True | False | True | abstain | True |
| True | True | True | abstain | True |

## Commands to run when R2 opens

Set `pre_r2_python` to the external venv pointing at the exact accepted R2 base and `candidate_python` to a separate installed candidate. The scripts below are run from this fixture's parent. Every arm starts with its own clean Git repository at the base that has no obsolete keyword. This ensures activating the gap is a task change and prevents receipt reuse between arms or versions.

```bash
cd "$WORK/b-removal-prep/r2-witness" || exit 1
reference_python="$WORK/reference-7.0.0/venv311/bin/python"
pre_r2_python="$WORK/venv/bin/python"
# Set this only after installing the R2 candidate in its own external venv.
candidate_python="$WORK/R2_CANDIDATE_VENV/bin/python"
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

# Activate the gap in the release and the exact pre-R2 source separately.
for label in release active; do
    if [[ $label == release ]]; then test_python=$reference_python; else test_python=$pre_r2_python; fi
    fixture_arm "$label" "$test_python" || exit 1
    edit_case "$test_python" total || exit 1
    git add -- tests/intent/dispatch_policy.py && git commit -qm 'Require a decision on every Boolean pair' || exit 1
    record "$label-native" "$test_python" -m pytest -q -p no:flowguard.intent.plugin tests/test_dispatch.py
    record "$label-check" "$test_python" -m flowguard check --all
    record "$label-detail" "$test_python" -m flowguard show --last --full
    record "$label-rule" "$test_python" -m flowguard show --full APPROVED
done

# Negative control for the flag itself: same gap and same production behavior, without total=True.
fixture_arm partial "$pre_r2_python" || exit 1
record partial-check "$pre_r2_python" -m flowguard check --all
record partial-detail "$pre_r2_python" -m flowguard show --last --full
record partial-rule "$pre_r2_python" -m flowguard show --full APPROVED

# Positive control for complete coverage: the second predicate closes the only gap.
fixture_arm complete "$pre_r2_python" || exit 1
edit_case "$pre_r2_python" total && edit_case "$pre_r2_python" cover || exit 1
git add -- tests/intent/dispatch_policy.py && git commit -qm 'Give the last case a refusal' || exit 1
record complete-check "$pre_r2_python" -m flowguard check --all
record complete-detail "$pre_r2_python" -m flowguard show --last --full
record complete-rule "$pre_r2_python" -m flowguard show --full APPROVED
```

Once an R2 candidate exists, in the same shell run:

```bash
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
```

### Expected observations to verify

- Both activation arms should show one uncovered cell, `approved=F rush=T`, with `gap in dispatch (total=True): no rule decides 1 cells` in `show --last --full`. `show --full APPROVED` can name two classes where that single rule abstains and just one where the union abstains. The native run should pass all three previously covered cases. Check that the gap is the only red, the sources load, the sentinel completes and the outcomes have no unrelated mismatch.
- The partial arm should leave the same uncovered combination informational and have no red. The complete arm should leave no shared gap and pass with `total=True` still supplied. If an arm differs, inspect and state its actual outcome instead of counting this draft as evidence.
- The removed-key arm should fail explicitly with the accepted R2 `rule(..., total=...) was removed in 8.0 -> ...` explanation. The candidate's missing-case arm should leave the mutation undetected by its remaining checks. Preserve the `--deep` outcome and inspect any failure, including whether it actually verifies the missing pair.
- The ordinary migration test should pass all four cases on intact code. With the identical mutation it should fail only the named `unapproved-rush` test. This gives a concrete finite ordinary-test replacement, independent of the removed rule-set completeness check.
- The witness establishes a synthetic capability difference. A documented real project requirement or external use is a separate finding. The seven-repository exact-base census and the plan's wait/stop rule still decide that disposition.
