# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `db91bf17e0986bba96d78be515a99405431ce64d`.
The parent of this backup commit, `cd756da41bdf5ded31c28e9b44f8c92618a9b5e1`, holds U16a citation and calibration input review before whole-repository acceptance. Its tree is `e36f7136426e863729f0200118f5b4062fe8410a`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `db91bf17e0986bba96d78be515a99405431ce64d`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary db91bf17e0986bba96d78be515a99405431ce64d cd756da41bdf5ded31c28e9b44f8c92618a9b5e1 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
