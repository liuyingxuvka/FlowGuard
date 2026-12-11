# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `e760b39c53522f075b5b550797908a313f5d25fa`.
The parent of this backup commit, `1588551bdfe4a5ba7c9241c4bcec90f5a65594c2`, holds U12b V2 project instruction write guard candidate before whole-repository acceptance. Its tree is `77514310e08035efadf6199fe6773765fee600df`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `e760b39c53522f075b5b550797908a313f5d25fa`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary e760b39c53522f075b5b550797908a313f5d25fa 1588551bdfe4a5ba7c9241c4bcec90f5a65594c2 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
