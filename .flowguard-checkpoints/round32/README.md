# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `e760b39c53522f075b5b550797908a313f5d25fa`.
The parent of this backup commit, `53273558e6a47e49e2ae87cb871311ee3d4ab339`, holds U12b V5 native write guards with conflict refusal before whole-repository acceptance. Its tree is `3e602eccb94a019c71620d4a61a00ed4b292aa83`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `e760b39c53522f075b5b550797908a313f5d25fa`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary e760b39c53522f075b5b550797908a313f5d25fa 53273558e6a47e49e2ae87cb871311ee3d4ab339 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
