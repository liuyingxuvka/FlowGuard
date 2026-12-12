# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`.
The parent of this backup commit, `aa98f30d30a9c035a7cf845509edda835de66427`, holds explicit full check marked copies before whole-repository acceptance. Its tree is `f0bad6da3adcaf17f64cf86a053c11eabe62af51`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `f73e90934cb71fd765bdb545f914ac5aa1ce46c2`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary f73e90934cb71fd765bdb545f914ac5aa1ce46c2 aa98f30d30a9c035a7cf845509edda835de66427 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
