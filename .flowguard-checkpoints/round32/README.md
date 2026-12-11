# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `9024b7bdf27eb04ee84496d70427e5a187e0b57a`.
The parent of this backup commit, `a5bfc6de7b6b46438ed40adaa5781cc1256cc485`, holds U12a first owner region candidate held for actual code sample before whole-repository acceptance. Its tree is `17340f07a60bf372443334ae04274f23cb932b83`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `9024b7bdf27eb04ee84496d70427e5a187e0b57a`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 9024b7bdf27eb04ee84496d70427e5a187e0b57a a5bfc6de7b6b46438ed40adaa5781cc1256cc485 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
