# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `db1528e6bf4fb13c9811818abde3f5de096ca13c`.
The parent of this backup commit, `821f11b83c72928a18f4664026b87a12fa0623fc`, holds recorded example comparison before whole-repository acceptance. Its tree is `894b341db6e0fef61ae9da1fdf22551b6e7d9a42`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `db1528e6bf4fb13c9811818abde3f5de096ca13c`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary db1528e6bf4fb13c9811818abde3f5de096ca13c 821f11b83c72928a18f4664026b87a12fa0623fc | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
