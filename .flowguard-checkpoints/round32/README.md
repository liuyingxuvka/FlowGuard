# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `aba40775d37c8d2ec987a7312fe3471d9e531671`.
The parent of this backup commit, `cd95e446d7527d3fdac437b41806e03bcca5c1fc`, holds retiring the unused Python states declaration before whole-repository acceptance. Its tree is `b85a91ccff6bb97c3c5220ac60fbb729228991fe`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `aba40775d37c8d2ec987a7312fe3471d9e531671`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary aba40775d37c8d2ec987a7312fe3471d9e531671 cd95e446d7527d3fdac437b41806e03bcca5c1fc | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
