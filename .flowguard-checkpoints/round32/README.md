# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `3e2c712068376212f89ca17ae8a6374d84479431`.
The parent of this backup commit, `fe964ff95006a678f888e8bc06ed57d7270c2cd3`, holds standing family reviews with callable scope guard before whole-repository acceptance. Its tree is `ddcae7abe31a35cc10e3056e3bbc534be8549fd9`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `3e2c712068376212f89ca17ae8a6374d84479431`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 3e2c712068376212f89ca17ae8a6374d84479431 fe964ff95006a678f888e8bc06ed57d7270c2cd3 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
