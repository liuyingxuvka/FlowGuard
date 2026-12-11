# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `69b8dec41080247f04e248317122eb778565728f`.
The parent of this backup commit, `9ab0ce9362a3dcb0436c71ba01be1b6284f376b2`, holds Preserve native pytest evidence before repository validation before whole-repository acceptance. Its tree is `4297012a84eb4b358718f7601bb60adff9da43ba`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `69b8dec41080247f04e248317122eb778565728f`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 69b8dec41080247f04e248317122eb778565728f 9ab0ce9362a3dcb0436c71ba01be1b6284f376b2 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
