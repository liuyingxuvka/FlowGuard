# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7824d73f89dde6ee9e19541d7606dec3bf71726e`.
The parent of this backup commit, `1a5c44f4c9311631e54da9151723099f779aae6e`, holds U10d observed evidence draft for recovery, awaiting check receipt correction before whole-repository acceptance. Its tree is `83d640270ef285412cd4999940a7410ef0fbe683`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7824d73f89dde6ee9e19541d7606dec3bf71726e`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7824d73f89dde6ee9e19541d7606dec3bf71726e 1a5c44f4c9311631e54da9151723099f779aae6e | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
