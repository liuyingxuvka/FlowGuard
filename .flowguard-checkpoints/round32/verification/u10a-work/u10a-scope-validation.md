# U10a known sentinel and incomplete-selection follow-up

- Original detached base `69b8dec41080247f04e248317122eb778565728f`.
- Final isolated patch `u10a-candidate.scope-final.patch`, SHA256 `3371308ef2dde4c3a2e308ce132f47588a3df785bf580d8a7bbebca54d50bbfa`.
- Independently applying it to the base index produces tree `75b6509085e59b0db63780b8893473287f621bbc`.
- `git diff --check` and `sha256sum -c ../u10a-candidate.scope-final.patch.sha256` returned 0.

Ordinary test evidence recognizes the generated module-level sentinel by its known name, location under either pytest's configured root or FlowGuard's normalized project root, and its already loaded executable function body. Comparing against the existing generated template requires no project source opens. Source coordinates are ignored to accommodate layout changes. An ordinary test with the same name or even at the reserved path remains in the evidence. The existing runtime's handling of those names is unchanged. On an actual native early stop, the new ordinary selection and outer protocol counts can mark the saved report partial when a selected case was never run. The old native recap, calibration and non-running mode behavior remain unchanged.

## Before and after controls

The two original identity regressions are in `u10a-sentinel-validation.md`. On intermediate tree `87a6cb2a`, the next command reproduced a leaked real sentinel when the root was reached through an alias and a prior full result replaced after pytest stopped early before a selected same-name ordinary test. These were two failed assertions with native outcomes working. See `sentinel-boundary-repro.log` and `sentinel-boundary-repro.exit`.

```bash
../venv/bin/python -m pytest -q tests/intent_engine/test_pytest_run_receipts.py \
  -k 'aliased_root or early_stop_before_a_same_name'
```

The candidate product code passed the combined corrections and neighbor controls with exit 0, nine passed, 14 deselected by the explicit filter and no FlowGuard reds. The alias control uses a normal Linux symlink and the existing Windows directory junction technique without a skip. The directory alias ran successfully on this Linux environment. See `sentinel-boundary-fixed.exit`, `sentinel-boundary-fixed.log` and the exported temporary database evidence `u10a-scope-receipts.json`.

```bash
../venv/bin/python -m pytest -q tests/intent_engine/test_pytest_run_receipts.py \
  -k 'sentinel or early_stop_before_a_same_name or native_rerun or repeated_native or non_running'
```

The first eight-file rerun on tree `2377ec67` exposed two collection-error tests with a stub `pass` body at the reserved sentinel path, incorrectly described by the fixture as the generated sentinel. The candidate correctly recorded that ordinary function. The final candidate changes only that fixture to use the real `init` template, and keeps all assertions and product code byte-identical.

The final tree then passed 11 targeted cases with exit 0, 12 deselected by the explicit filter, and zero FlowGuard reds. In both collection-error cases the native terminal still reported `2 passed, 1 error`, the receipt recorded the ordinary passed test but omitted the real sentinel, and the preceding full result stayed intact. The command extends the previous selector with `or collection_error_saves_partial`. See `sentinel-collection-fixed.exit`, `sentinel-collection-fixed.log` and `u10a-scope-collection-receipts.json`.

## Full isolated focused group

These commands use the sibling virtual environment, isolated external `TMPDIR` and isolated npm cache. The count listener records the existing fixture's values without changing its measured subprocesses.

```bash
../venv/bin/python -m pytest -q -p u10a_audit \
  tests/intent_engine/test_pytest_run_receipts.py \
  tests/intent_engine/test_last_run.py \
  tests/intent_engine/test_private_collection.py \
  tests/intent_engine/test_calibration_recorded_calls.py \
  tests/intent_engine/test_partial_run_slot.py \
  tests/intent_engine/test_not_heavier.py \
  tests/intent_engine/test_7_0_fixtures.py \
  tests/intent_engine/test_session_finish.py
```

The exact final tree completed with shell exit 0, `124 passed, 1 deselected` and zero FlowGuard reds on Linux Python 3.11.18 and pytest 9.2.0. The original status is saved in `target-j.exit`, the captured output is in `target-j.log`, and the audit counters are in `pinned-counts-j.json`. Windows and the repository-wide validation are outside this isolated run.

| Case | Project reads before → after | Git processes before → after | Map opens before → after | Cache-file growth before → after | Actual SQLite `last_lines` before → after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Warm | 123 → 123 | 49 → 49 | 5 → 5 | 4096 → 4096 B | 1818 → 2282 B (+464 B) |
| Cold | 139 → 139 | 59 → 59 | 6 → 6 | 282626 → 282626 B | 1845 → 2312 B (+467 B) |

The comparison uses the committed Python 3.11 reference from 7.0 at `1978ef77`. The new encoded evidence alone was 464 B for the three pinned ordinary cases. Both actual saved receipt deltas met the 480 B per-fixture limit. The separate cache-file growth budget permits one SQLite page, and neither run used that allowance. All project-read and Git counts met the original zero-allowance limits.
