# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `ef79433b8792e531b068879ebd98ff496b1297d3`.
The parent of this backup commit, `62f107d873b9a3d85b3213fea6b5e56b9efebeb2`, holds U10c native pytest failure causes and cross-version tests before whole-repository acceptance. Its tree is `8f6eb9f1bf73c978862d696de88808a85765f689`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `ef79433b8792e531b068879ebd98ff496b1297d3`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary ef79433b8792e531b068879ebd98ff496b1297d3 62f107d873b9a3d85b3213fea6b5e56b9efebeb2 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
