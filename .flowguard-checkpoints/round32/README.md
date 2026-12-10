# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `91b76d8287b571da97d75c3af22fd6271f59132d`.
The parent of this backup commit, `3f64379440975e221863bbbccd62b2c0c4eb067a`, holds the report changes with normalized cited document paths before whole-repository acceptance. Its tree is `9c6ad4bcec269bcd689988fa38ef8bc4f71ac740`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `91b76d8287b571da97d75c3af22fd6271f59132d`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 91b76d8287b571da97d75c3af22fd6271f59132d 3f64379440975e221863bbbccd62b2c0c4eb067a | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
