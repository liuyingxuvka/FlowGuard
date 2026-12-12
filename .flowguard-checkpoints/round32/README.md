# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `65759d93fc7b46b0675b8151df99a5e50d68e6de`.
The parent of this backup commit, `ea520e4451eefa65f86d567a370f97beb2a9b45b`, holds Back up the independently reviewed structural proof before whole-repository acceptance. Its tree is `c1adbf26f27e52b017c84f43a4a32ed7d55e3d0d`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `65759d93fc7b46b0675b8151df99a5e50d68e6de`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 65759d93fc7b46b0675b8151df99a5e50d68e6de ea520e4451eefa65f86d567a370f97beb2a9b45b | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
