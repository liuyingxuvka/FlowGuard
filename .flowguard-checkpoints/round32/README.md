# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `e760b39c53522f075b5b550797908a313f5d25fa`.
The parent of this backup commit, `4f58f8b5922d1a9dbccab119298cff0a4b2cd977`, holds U12b V4 verified instruction writes and inert owner quotations before whole-repository acceptance. Its tree is `c1f6292de4bd6e4524a92281b5a95543448fefe2`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `e760b39c53522f075b5b550797908a313f5d25fa`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary e760b39c53522f075b5b550797908a313f5d25fa 4f58f8b5922d1a9dbccab119298cff0a4b2cd977 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
