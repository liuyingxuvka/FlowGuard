# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `9024b7bdf27eb04ee84496d70427e5a187e0b57a`.
The parent of this backup commit, `0e9829cd1eba805ad9a11aaa203b375c7feb138b`, holds U12a owner wording region rendering before whole-repository acceptance. Its tree is `defe826ba0d310949388f920872f476cee1227d0`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `9024b7bdf27eb04ee84496d70427e5a187e0b57a`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 9024b7bdf27eb04ee84496d70427e5a187e0b57a 0e9829cd1eba805ad9a11aaa203b375c7feb138b | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
