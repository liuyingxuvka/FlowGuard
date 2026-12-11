# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `0473f1dadaed388c334f9f08e6ee911ea5643e24`.
The parent of this backup commit, `257741cfd99e6ff5fe39ba05433103535303a2ed`, holds U11b first report candidate held for all-skipped agreement failure before whole-repository acceptance. Its tree is `7d43154cddef7af5d96ba701c2fd85467da1d99b`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `0473f1dadaed388c334f9f08e6ee911ea5643e24`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 0473f1dadaed388c334f9f08e6ee911ea5643e24 257741cfd99e6ff5fe39ba05433103535303a2ed | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
