# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `91b76d8287b571da97d75c3af22fd6271f59132d`.
The parent of this backup commit, `a2424e9e32cf27dbcc3e75226d6216a92c44e038`, holds the report changes with refreshed regression expectations before whole-repository acceptance. Its tree is `d20dc0091ae5b6007c83fe9b9c008bfcae6805af`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `91b76d8287b571da97d75c3af22fd6271f59132d`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 91b76d8287b571da97d75c3af22fd6271f59132d a2424e9e32cf27dbcc3e75226d6216a92c44e038 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
