# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `4bf1f90f7668268d5659125baebb2b0198b15477`.
The parent of this backup commit, `07a8f1b50797ec9233efc6b24add4fb69373f688`, holds U15d brief reminders for changed question sites before whole-repository acceptance. Its tree is `f52ca8449e7319974c8360db4a5bcd82abf00ed0`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `4bf1f90f7668268d5659125baebb2b0198b15477`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 4bf1f90f7668268d5659125baebb2b0198b15477 07a8f1b50797ec9233efc6b24add4fb69373f688 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
