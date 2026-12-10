# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `9e154cdea49a87eb60a701072580431870b6531c`.
The parent of this backup commit, `ddb0111be0a214ceed49f484eebdeda2d37d80b1`, holds the targeted map scan changes before whole-repository acceptance. Its tree is `211fc3acf7c600f7e17430ab16e2903b49e21d34`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.
The two S6 count receipts have the same declaration and ambiguity results. The candidate receipt is from the snapshot source, while the reference comes from tag v7.0.0.

To restore the staged changes in a clean checkout at `9e154cdea49a87eb60a701072580431870b6531c`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 9e154cdea49a87eb60a701072580431870b6531c ddb0111be0a214ceed49f484eebdeda2d37d80b1 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
