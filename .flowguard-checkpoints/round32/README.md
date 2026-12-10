# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `083de21881e2b205829e2b67cad4ecadffee79b1`.
The staged source snapshot, `40a45653341848f4addcf15b6b344323311dcb1f`, holds R2 deterministic finite Flow proofs before whole-repository acceptance. Its tree is `abcdf0f45b3463819546f66406bfcbebd8ea447c`.
The files in `verification/` are synthetic measurements or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `083de21881e2b205829e2b67cad4ecadffee79b1`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 083de21881e2b205829e2b67cad4ecadffee79b1 40a45653341848f4addcf15b6b344323311dcb1f | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
