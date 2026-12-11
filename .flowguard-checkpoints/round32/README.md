# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`.
The parent of this backup commit, `10886b25bcfb602fc44c64292fa552b127a4220a`, holds Reuse mapped source inputs for retired readers before whole-repository acceptance. Its tree is `c512a26f3e28ed2ea9fb110dd56aab72b2476713`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7b519164a250a05fc1a6bdd1138006f7d5ed5a53 10886b25bcfb602fc44c64292fa552b127a4220a | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
