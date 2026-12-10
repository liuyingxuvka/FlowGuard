# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `91b76d8287b571da97d75c3af22fd6271f59132d`.
The parent of this backup commit, `a5d199f2982d02ca637bca3bc8fcac3db7a511d5`, holds the coverage and ledger report adjustments before whole-repository acceptance. Its tree is `80f15bc6138da1c80963e0885f2823befb303204`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `91b76d8287b571da97d75c3af22fd6271f59132d`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 91b76d8287b571da97d75c3af22fd6271f59132d a5d199f2982d02ca637bca3bc8fcac3db7a511d5 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
