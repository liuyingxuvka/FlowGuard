# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `91b76d8287b571da97d75c3af22fd6271f59132d`.
The parent of this backup commit, `face48b761eed7dd119fa00431f0931ed246eb74`, holds the report changes with verified document and test dependencies before whole-repository acceptance. Its tree is `db2c942c0845056a7aea88309c41c3e39d84046b`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `91b76d8287b571da97d75c3af22fd6271f59132d`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 91b76d8287b571da97d75c3af22fd6271f59132d face48b761eed7dd119fa00431f0931ed246eb74 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
