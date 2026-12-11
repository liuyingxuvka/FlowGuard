# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `0473f1dadaed388c334f9f08e6ee911ea5643e24`.
The parent of this backup commit, `a9aee42221ef7dbc317f5abfe4c90180e609b5b5`, holds U11b Vitest report and partial-run preservation before whole-repository acceptance. Its tree is `cc6704d6426f5977677c35f06b6f3c0006ff782e`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `0473f1dadaed388c334f9f08e6ee911ea5643e24`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 0473f1dadaed388c334f9f08e6ee911ea5643e24 a9aee42221ef7dbc317f5abfe4c90180e609b5b5 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
