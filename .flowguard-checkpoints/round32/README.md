# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7824d73f89dde6ee9e19541d7606dec3bf71726e`.
The parent of this backup commit, `a7e8c7c25fd3c28bf43abe9604c006a05dc2648b`, holds U10d native pytest internal error reporting before whole-repository acceptance. Its tree is `a50d135eb8af04fccf26e965ba7da4ecde4e261b`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7824d73f89dde6ee9e19541d7606dec3bf71726e`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7824d73f89dde6ee9e19541d7606dec3bf71726e a7e8c7c25fd3c28bf43abe9604c006a05dc2648b | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
