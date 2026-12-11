# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `0f63a00a760e07046b152819a3c046c7e9909680`.
The parent of this backup commit, `bd948fab384f06b912f68dd5e5f6e90349ea94cc`, holds U11a native Vitest outcome transport before whole-repository acceptance. Its tree is `eac2bc9c2b9a5be70d8b588cec835c5150237583`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `0f63a00a760e07046b152819a3c046c7e9909680`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 0f63a00a760e07046b152819a3c046c7e9909680 bd948fab384f06b912f68dd5e5f6e90349ea94cc | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
