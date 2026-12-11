# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `09323ff3795020b12e4023b15986a233e5fe38cd`.
The parent of this backup commit, `41ad96cf4be73a583716ef687eb0eac650e956ff`, holds U15a declaration and schema fingerprints before whole-repository acceptance. Its tree is `528c50dd441143a5e32565ff684403ac6147baa9`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `09323ff3795020b12e4023b15986a233e5fe38cd`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 09323ff3795020b12e4023b15986a233e5fe38cd 41ad96cf4be73a583716ef687eb0eac650e956ff | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
