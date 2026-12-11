# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `7824d73f89dde6ee9e19541d7606dec3bf71726e`.
The parent of this backup commit, `ed41cc98f51138123c91714da2a0eb40de8dcd33`, holds U10d native pytest internal error reporting before whole-repository acceptance. Its tree is `56d5057e53869a8162b9e8090343cc405bed93cc`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `7824d73f89dde6ee9e19541d7606dec3bf71726e`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 7824d73f89dde6ee9e19541d7606dec3bf71726e ed41cc98f51138123c91714da2a0eb40de8dcd33 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
