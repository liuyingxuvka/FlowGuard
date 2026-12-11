# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `9024b7bdf27eb04ee84496d70427e5a187e0b57a`.
The parent of this backup commit, `74710cc707f9c3976a21fd73e13585c11f750810`, holds U12a owner wording region rendering before whole-repository acceptance. Its tree is `2056d44d228c7d6adbd58b968acfcb1aac478bba`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `9024b7bdf27eb04ee84496d70427e5a187e0b57a`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 9024b7bdf27eb04ee84496d70427e5a187e0b57a 74710cc707f9c3976a21fd73e13585c11f750810 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
