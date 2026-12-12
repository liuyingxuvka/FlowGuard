# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`.
The parent of this backup commit, `89b2e922d9ea23e9fbd27401aed96ab6ecb42990`, holds explicit full check marked copies before whole-repository acceptance. Its tree is `42c94e2e78945fd7f71ad019334c63db155e84e8`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary f73e90934cb71fd765bdb545f914ac5aa1ce46c2 89b2e922d9ea23e9fbd27401aed96ab6ecb42990 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
