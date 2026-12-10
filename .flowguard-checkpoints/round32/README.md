# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `867f3a024b90c252e78b74d38e9032a9249343e9`.
The parent of this backup commit, `c817973a4aa9c7374209660d8bf1b6df9750e3cd`, holds the remaining same-name copy group changes before whole-repository acceptance. Its tree is `191650554b9253f20208d595e53a74127424103a`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `867f3a024b90c252e78b74d38e9032a9249343e9`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 867f3a024b90c252e78b74d38e9032a9249343e9 c817973a4aa9c7374209660d8bf1b6df9750e3cd | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
