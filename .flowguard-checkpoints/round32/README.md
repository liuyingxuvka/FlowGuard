# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `ca423ddd49d7cbcd8bc2390cabf88e06b532f7ac`.
The parent of this backup commit, `cc4113d98485b3ad6c0dc32b47cf4ce493d6ec4e`, holds R4 unused report setting retirement before whole-repository acceptance. Its tree is `5eb0511db8b4b878aab13e96c00684217e02b135`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `ca423ddd49d7cbcd8bc2390cabf88e06b532f7ac`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary ca423ddd49d7cbcd8bc2390cabf88e06b532f7ac cc4113d98485b3ad6c0dc32b47cf4ce493d6ec4e | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
