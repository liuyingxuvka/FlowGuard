# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `4ce046a2590baa45cdf3dbab33176d87e3a72189`.
The parent of this backup commit, `197a8a2bad03a31b767c9fda9a4019f206958b38`, holds U13a owner rule drift advisory before whole-repository acceptance. Its tree is `34e198af57cf9aabb6c9cdc2c05f1de1822f987f`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `4ce046a2590baa45cdf3dbab33176d87e3a72189`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 4ce046a2590baa45cdf3dbab33176d87e3a72189 197a8a2bad03a31b767c9fda9a4019f206958b38 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
