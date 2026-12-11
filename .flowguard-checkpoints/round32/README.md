# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `e760b39c53522f075b5b550797908a313f5d25fa`.
The parent of this backup commit, `4f8e2d561a18657f037b83d404fea1a5cbb5954f`, holds U12b V3 verified project instruction write guards before whole-repository acceptance. Its tree is `0becf8001af4527892dce3bf9d6d11654389b5fc`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `e760b39c53522f075b5b550797908a313f5d25fa`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary e760b39c53522f075b5b550797908a313f5d25fa 4f8e2d561a18657f037b83d404fea1a5cbb5954f | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
