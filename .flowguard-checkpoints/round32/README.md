# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `060fdf8eb98a7fc686d9a215e33d35340cf193a6`.
The parent of this backup commit, `7b87bdbc80482b69ac1d7570de0af3d3c49d8e3e`, holds static callable discovery before whole-repository acceptance. Its tree is `5b411db10ae5df49064a3a76fe322ad4e093f4ac`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `060fdf8eb98a7fc686d9a215e33d35340cf193a6`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 060fdf8eb98a7fc686d9a215e33d35340cf193a6 7b87bdbc80482b69ac1d7570de0af3d3c49d8e3e | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
