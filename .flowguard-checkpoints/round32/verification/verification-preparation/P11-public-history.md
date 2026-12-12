# P11 / U16a public FlowGuard history

The binding source is PLAN-rev3 §3.2 P11 and purpose-audit P11. A real count is required at HEAD and in FlowGuard and Planning Tool history. At least one confirmed broken literal source or dangling calibration name enables U16a’s new red path. A complete count with no real breaks leaves the existing input-problem route. This check supplies public FlowGuard history, to be combined with the earlier exact accepted HEAD proof. Planning Tool has no admissible count in this artifact.

## Public range and result

| Coverage | Public v7.0.0 ancestry | Within v6.3.0..v7.0.0 |
| --- | ---: | ---: |
| Git snapshots, with merge parents included | 1,773 | 40 |
| Literal catalog source observations | 4,615 | 937 |
| Literal SDK rule/flow citation observations | 9,558 | 520 |
| Literal Python calibration observations | 5,848 | 320 |
| Confirmed broken source episodes | 0 | 0 |
| Confirmed dangling Python calibration episodes | 0 | 0 |

The published bound is `v7.0.0` at `1978ef770b86001ab427941ea8888c304fefbe3d`, a full-history local ref. It includes 1,473 first-parent commits and runs back to root `3f61e6b198261a6006c4dd88a0c2c1f1a865e091`. There were 439 snapshots with a catalog, 742 with configured SDK files, and 731 with literal Python calibration comments. Observation counts deliberately include persistence across commits, whereas episodes would count newly broken references. There are 28 distinct catalog reference identities, 13 distinct SDK reference identities, 13 calibration marker identities including syntax changes, and eight distinct calibration selectors. Every observed literal source held and every visible Python calibration pointed to a unique direct test definition. No relevant source-result or calibration-result transition was found on any parent edge.

All ten distinct selector/test-input blob combinations were separately verified with AST across the five checked public change-commit snapshots. This covered `source`, `EXACT`, `direct-1`, `unicode`, and `True-True` in the literal parameter tables (some spellings apply to multiple functions). Actual pytest node IDs stay deferred to collection. No tests or collection were imported or run.

One old pre-feature snapshot, `2f236a076`, contains unresolved merge markers in `pyproject.toml`. Direct Git path and marker checks found no catalog, default SDK files, or Python calibration declarations there. Eleven pre-migration snapshots retain eight `Rule.home()` call sites each. The current owner's scanner warns about that removed call-adapter grammar there; the literal owner-source fields in the relevant files were still read and verified. Both are documented scope distinctions, with no evidence of missing source words or test definitions. Dynamic SDK declarations, arbitrary collection or inherited test cases remain outside the static coverage.

## Inputs and reproducibility

- Catalog roots: `.flowguard/rules.toml` plus the cited request body, JSON sidecar, choice offer, and retirement/supersession record in that exact Git tree. Sidecar lengths and SHA-256s were checked before accepting a record. Documents used the historical `authority_docs` and blob bytes.
- SDK roots: the historical `[tool.flowguard].intent` directory, default `tests/intent`, plus literal source fields read without execution. The static scan used the existing `cache.scan` owner. Other checks reused the existing catalog/source grammar, request-sidecar, quote comparison and picked-option owners.
- Calibration roots: all versioned Python files. Accepted literal comment tokens were checked with the current existing selector parser and direct AST definitions in the same tree. Diagnostic candidates carry the public commit, typed scoped reference and parent witness. Missing, shadowed, custom, or unreadable selections should require separate review rather than automatic confirmation.
- The source-only reader was taken from the already available clean accepted `e760b39c53522f075b5b550797908a313f5d25fa` checkout (the new `named_test` grammar owner lives there); all **measured** history bytes were read from the public immutable v7.0.0 ancestry. Its single read-only Git object stream was closed before saving results. No new clone or worktree, project/test edits, test runs, caches, or pushes were made for this history scan.

```bash
"$WORK/venv/bin/python" -I -B "$OUT/census-history.py" "$PUBLIC_FLOWGUARD" "$HEAD_PROOF/checkout" "$OUT"
"$WORK/venv/bin/python" -I -B "$OUT/parameter-witness-history.py" "$PUBLIC_FLOWGUARD" "$OUT"
git -C "$PUBLIC_FLOWGUARD" ls-tree -r --name-only 2f236a076 -- .flowguard/rules.toml tests/intent
git -C "$PUBLIC_FLOWGUARD" grep -l -E '^[[:space:]]*#[[:space:]]*flowguard:.*calibrated_by=' 2f236a076 -- '*.py'
```

Both Python probes exited 0. The tree listing exited 0 with no relevant paths, and the marker grep exited 1 with no matches by design. The JSON files keep the exact public evidence and early scan-issue classification. See `history-inventory.json` and `parameter-witness-history.json`. The independent accepted HEAD slices were 28 catalog, 13 SDK, and eight calibration references with zero confirmed breaks each.

## Evidence still needed for the ordered P11 decision

The tracked, published Round 32 evidence manifest provides no Planning Tool P11 receipt or authorized historical snapshot/range. A single exported tree can support its own HEAD slice if authorized, but cannot prove historical break/repair episodes or recover commit-specific authority/provenance. Synthetic fixtures validate classification and cannot provide the real count. To close P11, use either a pre-authorized, read-only historical export with pinned HEAD and history bounds retaining per-snapshot trees, parent edges and cited bytes, or a sanctioned sanitized P11 receipt giving those bounds, relevant input coverage and counts, deferred limitations, and verified public-safe witnesses for any positive. The requisite snapshot paths are its rule catalog, configured SDK declarations and authority docs, requests/picks archives with sidecars and Git provenance, and calibration sources and named test definitions. No Planning Tool repo, snapshot or experiments were opened in this pass.
