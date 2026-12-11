# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `4ce046a2590baa45cdf3dbab33176d87e3a72189`.
The parent of this backup commit, `3540cc9dc0ef8d703722e28ee647cf8f2e43f4d1`, holds U13a owner rule drift advisory before whole-repository acceptance. Its tree is `134157facef0462dcc758aafb4021f46baab633a`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `4ce046a2590baa45cdf3dbab33176d87e3a72189`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 4ce046a2590baa45cdf3dbab33176d87e3a72189 3540cc9dc0ef8d703722e28ee647cf8f2e43f4d1 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
