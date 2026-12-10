# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `561c41b412105ba4af4ce492f12ba2469b38b993`.
The parent of this backup commit, `08a93eda2aad75587b19d890048ee1cb89c38068`, holds the copy review upgrade checks before whole-repository acceptance. Its tree is `3b3ba564902df3efbeeadf47f6158b8feba762e0`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `561c41b412105ba4af4ce492f12ba2469b38b993`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 561c41b412105ba4af4ce492f12ba2469b38b993 08a93eda2aad75587b19d890048ee1cb89c38068 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
