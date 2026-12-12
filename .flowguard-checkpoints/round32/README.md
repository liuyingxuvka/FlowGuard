# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `65759d93fc7b46b0675b8151df99a5e50d68e6de`.
The parent of this backup commit, `318549d2843c51e3e2d9b3b07d564ad9debe4d43`, holds Back up structural proof with compatible finding serialization before whole-repository acceptance. Its tree is `b86f4522fb775c0364f98d3ca4dfdfa76899f116`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `65759d93fc7b46b0675b8151df99a5e50d68e6de`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 65759d93fc7b46b0675b8151df99a5e50d68e6de 318549d2843c51e3e2d9b3b07d564ad9debe4d43 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
