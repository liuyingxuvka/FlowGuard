# U8 synthetic reproductions

`reference_probe.py` builds just the two synthetic maps with one worker and inspects `health.copies()` and `signals.deliver()`. Run with the isolated reference 7.0.0 Python from this directory. The raw machine-readable record is `reference-output.json`.

| Fixture | Exact 7.0 finding | Extra pair the existing selection omitted |
| --- | --- | --- |
| `same-name-two-languages/` | `copies:total` with `a_python.py:total`, `b_python.py:total` | `c_typescript.ts:total`, `d_typescript.ts:total` |
| `same-files-two-groups/` | `copies:retainedTotal` with `b_amounts.ts:retainedTotal`, `c_amounts.ts:retainedTotal` | `b_amounts.ts:discoveredTotal`, `c_amounts.ts:discoveredTotal` |

Every pair above has shape similarity 1.0 and distinct body fingerprints. The Python and TypeScript shapes have zero overlap. In the second fixture, `a_unrelated.ts:discoveredTotal` has 19 features and similarity `5/53` to either 39-feature member of the omitted pair. Both 7.0 findings are historical and reviewable. The reference record includes each exact member list, the before line and the existing review fingerprint for comparison on the same fixtures once the candidate is ready.
