# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `ec55a3ce6769051d7b38812a855d5053d79d247f`.
The parent of this backup commit, `ec4dc212b1926ef336b70a42f2cbd680e6a489e0`, holds U16b review expiry with compatible cold startup before whole-repository acceptance. Its tree is `e67825c959e476155456eaebdc2270b9a7e445a5`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `ec55a3ce6769051d7b38812a855d5053d79d247f`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary ec55a3ce6769051d7b38812a855d5053d79d247f ec4dc212b1926ef336b70a42f2cbd680e6a489e0 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
