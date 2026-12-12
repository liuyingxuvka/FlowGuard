# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`.
The parent of this backup commit, `9bf50318ec68527aa3e3bbdc9e2982132de2958a`, holds explicit full check marked copies before whole-repository acceptance. Its tree is `808342f992669d70a2a65f8ce75ddef6c82c0de9`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary f73e90934cb71fd765bdb545f914ac5aa1ce46c2 9bf50318ec68527aa3e3bbdc9e2982132de2958a | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
