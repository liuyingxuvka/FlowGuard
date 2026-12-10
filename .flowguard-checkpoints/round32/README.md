# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`.
The parent of this backup commit, `b9887b5ac352f1a08635570b2f761765db9b2cb1`, holds R6 encoded Python declarations across check runners before whole-repository acceptance. Its tree is `2a1f29a2c8e9f29e8a25f5acc64dbbb2eb560874`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7b519164a250a05fc1a6bdd1138006f7d5ed5a53 b9887b5ac352f1a08635570b2f761765db9b2cb1 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
