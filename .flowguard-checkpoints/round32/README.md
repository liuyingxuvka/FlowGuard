# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `85345c20003f3ce540ca91017ab946549bdbd7b0`.
The parent of this backup commit, `9146252d44f45b6f0cb1083f32686845979aabf0`, holds U10b with independently verified title expectations before whole-repository acceptance. Its tree is `4a59f4f7aac129ed756ea5fc4b6023fb38db5cfb`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `85345c20003f3ce540ca91017ab946549bdbd7b0`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 85345c20003f3ce540ca91017ab946549bdbd7b0 9146252d44f45b6f0cb1083f32686845979aabf0 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
