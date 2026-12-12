# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `3e2c712068376212f89ca17ae8a6374d84479431`.
The parent of this backup commit, `c55ccf45f23ff366117cf2f1e8d78b15fe04e90a`, holds standing family reviews before whole-repository acceptance. Its tree is `05059dbb18993bee8a13ee5670c33112f4a61301`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `3e2c712068376212f89ca17ae8a6374d84479431`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 3e2c712068376212f89ca17ae8a6374d84479431 c55ccf45f23ff366117cf2f1e8d78b15fe04e90a | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
