# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `efdc3c0e4c40dbf023a11f984457076ecab2dfdd`.
The parent of this backup commit, `1a1537fea64f5470d2abc51ac4552e661f9b2cd9`, holds U14b showing and accounting for rule sites before whole-repository acceptance. Its tree is `ba6e7942ed92ab339618fba90b8cd88dadde0404`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `efdc3c0e4c40dbf023a11f984457076ecab2dfdd`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary efdc3c0e4c40dbf023a11f984457076ecab2dfdd 1a1537fea64f5470d2abc51ac4552e661f9b2cd9 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
