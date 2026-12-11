# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `c793fd4bc4ff04a8798b81a096d6ef3835bfa205`.
The parent of this backup commit, `cc237d238d5a3f4943d0ff18d82eba7f7b27dd6b`, holds U14a messages for touched rule sites before whole-repository acceptance. Its tree is `2b3edc69d24f1ce4f92f82dd85797535b8350e1c`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `c793fd4bc4ff04a8798b81a096d6ef3835bfa205`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary c793fd4bc4ff04a8798b81a096d6ef3835bfa205 cc237d238d5a3f4943d0ff18d82eba7f7b27dd6b | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
