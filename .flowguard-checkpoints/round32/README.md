# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `85345c20003f3ce540ca91017ab946549bdbd7b0`.
The parent of this backup commit, `aeb7f6103647e7d5b344150d650825b8bb5a28be`, holds U10b reviewed test reporting before whole-repository acceptance. Its tree is `827fd1106d82c3778131ad9562eb8459b1fed411`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `85345c20003f3ce540ca91017ab946549bdbd7b0`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 85345c20003f3ce540ca91017ab946549bdbd7b0 aeb7f6103647e7d5b344150d650825b8bb5a28be | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
