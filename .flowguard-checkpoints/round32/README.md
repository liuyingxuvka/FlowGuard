# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `ec55a3ce6769051d7b38812a855d5053d79d247f`.
The parent of this backup commit, `3f3406dbc850449595c92f428dd523434b52bb67`, holds U16b expired reviews and verified copy scope before whole-repository acceptance. Its tree is `5f156bb3001130dc72303c6115be99bd1a393531`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `ec55a3ce6769051d7b38812a855d5053d79d247f`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary ec55a3ce6769051d7b38812a855d5053d79d247f 3f3406dbc850449595c92f428dd523434b52bb67 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
