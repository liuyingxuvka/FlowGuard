# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `72bda82d40bc06d48c669de466ed98d2edd28be7`.
The parent of this backup commit, `fbb960785fcc6e73df57e9c259ec6c28578c0d95`, holds the Vitest preparation and no-harm updates before whole-repository acceptance. Its tree is `00f5112f0c90049e373fa4758806dd989000ac24`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `72bda82d40bc06d48c669de466ed98d2edd28be7`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 72bda82d40bc06d48c669de466ed98d2edd28be7 fbb960785fcc6e73df57e9c259ec6c28578c0d95 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
