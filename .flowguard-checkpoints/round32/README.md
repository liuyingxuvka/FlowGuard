# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`.
The parent of this backup commit, `2782ef6c9183aa463ea21fb769b101800159691e`, holds R6 scoped literal sites and final retired reader migration before whole-repository acceptance. Its tree is `7fcd3e9efc05709e708aeccb51a4c355ffe73383`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7b519164a250a05fc1a6bdd1138006f7d5ed5a53`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7b519164a250a05fc1a6bdd1138006f7d5ed5a53 2782ef6c9183aa463ea21fb769b101800159691e | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
