# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `abc6acabc5dd597894d3c499d30fbcce6a16e090`.
The parent of this backup commit, `99f9c68eaa18aa3373d84a0cd48d58abc46481b9`, holds the pending report work exactly as tested.
Its tree is `288a10af08cb15ecd3fe3fc01a4b6be3b5d699bb`. The whole-repository check was still running when this recovery point was created.
The files in `verification/` are synthetic or procedural preparation for later checks. Verify their bytes with `SHA256SUMS`.

To restore the pending staged changes in a clean checkout at `abc6acabc5dd597894d3c499d30fbcce6a16e090`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary abc6acabc5dd597894d3c499d30fbcce6a16e090 99f9c68eaa18aa3373d84a0cd48d58abc46481b9 | git apply --index`. Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
