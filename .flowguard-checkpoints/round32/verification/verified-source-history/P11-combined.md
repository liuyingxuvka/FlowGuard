# P11 evidence for U16a

PLAN-rev3 §3.2 P11 and purpose-audit P11 require a static count of real broken sources and dangling `calibrated_by` names across HEAD and history. The checked scope contains **zero confirmed breaks**. For ordered U16a, this supports the existing input-problem route and supplies no trigger for a new red path. This evidence does not activate or implement U16a.

| Scope | Verified catalog source observations | Verified static SDK citation observations | Calibration observations | Confirmed broken or dangling |
| --- | ---: | ---: | ---: | ---: |
| FlowGuard accepted HEAD `e760b39c` | 28 | 13 | 8 resolved selectors | 0 |
| FlowGuard public 7.0 release ancestry, 1,773 commits | 4,615 | 9,558 | 5,848 resolved selectors | 0 |
| Planning Tool reference HEAD selected by the handoff | 16 | 0 | 0 markers in two Python paths | 0 |
| Planning Tool reference HEAD ancestry, 769 commits | 4,139 | 0 | 0 markers in 47,566 Python path observations | 0 |

A catalog observation is one rule in one checked Git snapshot. History totals are observations, not counts of unique rules or episodes. No snapshot-to-parent reference-status transition indicated a break. The narrower public 6.3-to-7.0 subset contains 40 commits and the same zero result. The FlowGuard unresolved-runtime distinction remains: static definitions and their parameter inputs were observed, not the collected test IDs or test outcomes.

## Planning Tool coverage and custody

- The reference HEAD is the one designated `pt-head` in the published E5 matcher handoff and reused by the TypeScript rules evidence. Its full reachable ancestry includes the older import pin. The known descendant fixture is 13 commits later and was used solely as a local cache source for already vetted objects, outside the measured range.
- All 16 reference HEAD rules hold against original stored bytes (15 direct quote citations and one selected option). Across the 451 snapshots with a catalog, 4,127 direct quote observations and 12 picked-option observations hold. The 48 reserved archive paths have one observed blob version per path. No malformed catalog, missing approved object, unreadable source input, SDK declaration, or Python calibration tokenizer issue remained in the final census.
- Python calibration source coverage uses the current product’s Python comment parser boundary. No JavaScript or TypeScript source bytes were needed for that syntax. The SDK scanner examined the configured literal intent surface, which held zero SDK declaration files in this ancestry. Dynamic/generated inputs outside the committed static surface were outside this count.
- The initial metadata-only pass applied the approved practice exporter’s path checks before descending or admitting a blob. It excluded all environment paths, including templates, and would deny private areas, unsafe paths and nonregular modes. No denied P11 source role remained after path classification. No project checkout, tests, collection, installs or database connections were used.
- The copied stores initially lacked 20 catalog blobs, three config blobs and 371 Python blobs. Only the 394 required, prefiltered object IDs were requested in batches of at most 20 into a new bare store. Its alternates refer only to the disposable practice copies. Each network transfer verified that all newly received blobs were on that batch’s approved list. No runtime source, request text, private paths, names, or object IDs are in this report or the outcome logs. No original working repository was opened or mutated.
- The independent mode audit found Git trees whose valid directory mode had a leading zero. Both censuses were rerun with octal mode normalization. Planning Tool then covered another 656 Python path observations and still yielded zero calibration markers, with no extra unique blobs required. FlowGuard’s normalized history JSON was byte-for-byte identical to the initial inventory. Its one pre-feature malformed config and 11 legacy removed-adapter scan notes remain accounted for in the public report.

## Reproduce from the same approved copies

The aggregate local outputs are `mode-corrected/counts.json`, `mode-corrected/metadata-existing-copies.json`, `catalog-config-transfer.json`, and `python-transfer.json`. The product owner implementation came from the unchanged public accepted FlowGuard checkout. Each Git object read used `GIT_NO_LAZY_FETCH=1`; the only network actions were the explicit selected-object transfers. The census scripts take disposable locations and emit aggregates only.

```bash
env -u DATABASE_URL -u CENTRAL_DATABASE_URL -u FLOWGUARD_PYTHON "$WORK/venv/bin/python" -I -B "$OUT/metadata.py" "$EXPORT" "$OUT"
env -u DATABASE_URL -u CENTRAL_DATABASE_URL -u FLOWGUARD_PYTHON "$WORK/venv/bin/python" -I -B "$OUT/audit.py" "$EXPORT" "$OUT/mode-corrected" --history --extra-store "$OUT/new-metadata.git" --owners "$HEAD_PROOF/checkout"
```

The normalized offline census and both transfers exited 0. This is a static decision input and does not replace later release or integration tests.
