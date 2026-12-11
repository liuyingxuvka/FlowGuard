# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `879a3d5aed0846ee94b0476556e34d9588b58187`.
The parent of this backup commit, `7761e830fc142954da12bb5ac0c67fa1e23bb141`, holds U13b vendor instruction advisory before whole-repository acceptance. Its tree is `23b274caa5b1fcfc3c9ea5348a33fa8a9a297648`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `879a3d5aed0846ee94b0476556e34d9588b58187`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 879a3d5aed0846ee94b0476556e34d9588b58187 7761e830fc142954da12bb5ac0c67fa1e23bb141 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
