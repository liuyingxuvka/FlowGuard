# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`.
The parent of this backup commit, `9241f6952f515eca73eaf56c9c8283dd7bfebb45`, holds explicit full check marked copies before whole-repository acceptance. Its tree is `6b9e41604c0649869cbe3da53656cdf6023e64b0`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary f73e90934cb71fd765bdb545f914ac5aa1ce46c2 9241f6952f515eca73eaf56c9c8283dd7bfebb45 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
