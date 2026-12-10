# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `083de21881e2b205829e2b67cad4ecadffee79b1`.
The parent of this backup commit, `2e3e2e0d269ef2a846418dd69732f2a8ae0f5429`, holds retiring five unused rule arguments before whole-repository acceptance. Its tree is `05c3cc0bdb236d5a9fc8251a232a359e30baf951`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `083de21881e2b205829e2b67cad4ecadffee79b1`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 083de21881e2b205829e2b67cad4ecadffee79b1 2e3e2e0d269ef2a846418dd69732f2a8ae0f5429 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
