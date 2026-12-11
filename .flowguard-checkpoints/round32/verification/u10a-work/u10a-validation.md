# U10a isolated implementation and validation

- Applied to detached base `69b8dec41080247f04e248317122eb778565728f`.
- Candidate patch `u10a-candidate.final.patch` SHA256 `97a72acb1a949a22c1f8a996a2c50a7ebc9d4dfd47847fdaa6590c1a8fa4bb81`.
- Applying it to a separately populated index gives tree `4297012a84eb4b358718f7601bb60adff9da43ba`.
- `git diff --check` exited 0. Source scope is four intent modules and five focused test modules. The primary checkout and remotes were untouched.

The ordinary pytest receipt adds one `tests` field. It records final native setup, call and teardown reports, known selection, genuine deselection, selected tests with no reports, and failed collection. Complete and partial slots remain independent. Repeated invocations preserve their actual phase sets. When actual selected node IDs repeat, the evidence distinguishes how many pytest selected from how many separate pytest protocols delivered reports. A retry belongs to its original selected item even though it delivers multiple attempts. Subtest reports are stored separately from parent phases and ordinary repeats. Failed collection and an early stop with an unrun duplicate update the partial slot without replacing the last full one. The existing native pytest recap and calibration outcomes keep their previous logic. The persisted task format, original receipt keys and 7.0 fixtures are unchanged. Older completed 7.0 pytest receipts clearly show that test evidence was unavailable. A corrupt outcome field affects the view that consumes it, while unrelated cache readers remain independent.

## Commands

All use the prepared sibling virtual environment and test artifacts under this isolated directory. `TMPDIR` and `npm_config_cache` were set to directories here. The count audit is an out-of-tree pytest listener and records the count fixture's final captured values without changing measured subprocesses.

```bash
../venv/bin/python -m pytest -q tests/intent_engine/test_pytest_run_receipts.py \
  -k 'native_rerun or repeated_native'
```

Exit 0. Two passed and 17 deselected by this explicit filter. FlowGuard reported zero reds. Raw log `target-f.log`. Covered native exit-0 retry followed by a pass, separate outcomes for both attempts, a retry followed by failure before the same node ID's second selected occurrence, red native early-stop exit, and protection of the preceding full receipt.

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

Exit 0 from the actual shell is in `target-g.exit`. On Linux with Python 3.11.18 and pytest 9.2.0, 120 passed and 1 was deselected by the focused suite's existing fixture. FlowGuard reported zero reds and reported the expected internal Session field-write impact. The fixture verifies legacy 7.0 receipts, partial-slot preservation, private probes, named-test calibration, and independent per-phase native outcomes. Raw log `target-g.log`. Windows and repository-wide validation are outside this isolated test run.

## Pinned count evidence

The baseline is the committed 7.0 capture at `1978ef77` in `tests/intent_engine/fixtures/reference_7_0.json` for Python 3.11. Candidate observations are in `pinned-counts-g.json`. Cache growth is the change in the sum of the cache files' reported sizes. The receipt size is the actual SQLite BLOB length of `last_lines` stored by the existing writer.

| Case | Project reads before → after | Git processes before → after | Map opens before → after | Cache-file growth before → after | `last_lines` before → after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Warm | 123 → 123 | 49 → 49 | 5 → 5 | 4096 → 4096 B | 1818 → 2280 B (+462 B) |
| Cold | 139 → 139 | 59 → 59 | 6 → 6 | 282626 → 282626 B | 1845 → 2307 B (+462 B) |

The added field alone was 464 B for the three expected ordinary cases. The test bounds it and the serialized receipt delta at 480 B (160 B per case), and separately permits one 4096 B page when testing cache-file growth. This capture used none of that page allowance. Reads and Git process assertions retain zero allowance. Native proof for the retry and duplicate early-stop cases was read from the actual temporary SQLite databases and exported without timestamps as `u10a-native-receipts.json`.
