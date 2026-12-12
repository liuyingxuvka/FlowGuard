# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `52a61e7731d3c5a06b4280426178a64cd472fb7d`.
The parent of this backup commit, `da59c0da23170aa1263ca73b95c84b05bce6766f`, holds Python handler observation before whole-repository acceptance. Its tree is `bc34a6693ee8cd0a1d6549f78ff73519ea2264b7`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `52a61e7731d3c5a06b4280426178a64cd472fb7d`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 52a61e7731d3c5a06b4280426178a64cd472fb7d da59c0da23170aa1263ca73b95c84b05bce6766f | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
