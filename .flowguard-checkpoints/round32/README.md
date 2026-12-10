# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`.
The parent of this backup commit, `0a8813ce1854d5acd2e4b50f71f9f355af4ee72e`, holds R6 retired reader migration and input refusals before whole-repository acceptance. Its tree is `4c98d425b7c6e8ab80717eea162a6069c2604ba3`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7b519164a250a05fc1a6bdd1138006f7d5ed5a53 0a8813ce1854d5acd2e4b50f71f9f355af4ee72e | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
