# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `4bf1f90f7668268d5659125baebb2b0198b15477`.
The parent of this backup commit, `169867493f81e32ced18ae9cc8b6cdaee452de6f`, holds U15d verified product and compatible catalog-site fixture before whole-repository acceptance. Its tree is `52f4ca43c7ede0bf7b6a50653bc8f7b816069854`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `4bf1f90f7668268d5659125baebb2b0198b15477`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 4bf1f90f7668268d5659125baebb2b0198b15477 169867493f81e32ced18ae9cc8b6cdaee452de6f | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
