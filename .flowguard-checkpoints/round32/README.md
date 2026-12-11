# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `69b8dec41080247f04e248317122eb778565728f`.
The parent of this backup commit, `6fbad55215dfcd7a0fc161bda2498b502658f6a6`, holds Preserve the corrected pytest evidence snapshot before whole-repository acceptance. Its tree is `75b6509085e59b0db63780b8893473287f621bbc`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `69b8dec41080247f04e248317122eb778565728f`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 69b8dec41080247f04e248317122eb778565728f 6fbad55215dfcd7a0fc161bda2498b502658f6a6 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
