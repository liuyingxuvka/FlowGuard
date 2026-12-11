# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `95c4f8b1ecb9661e5ede786347f5db20743fad23`.
The parent of this backup commit, `2537847ce05afdfba856ed41ec459da94f157049`, holds U15b recorded question history and cache before whole-repository acceptance. Its tree is `ddfdb18420065c6c1eea4337d476cc28ac128504`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `95c4f8b1ecb9661e5ede786347f5db20743fad23`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 95c4f8b1ecb9661e5ede786347f5db20743fad23 2537847ce05afdfba856ed41ec459da94f157049 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
