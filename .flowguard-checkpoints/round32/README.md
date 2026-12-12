# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `f5ec7302f5a2700bb920c09b541b4aa4487eb476`.
The parent of this backup commit, `bd486877fa7cdd1e4241f53cc97fc46ade953257`, holds observe test visits to individual Vitest catch blocks before whole-repository acceptance. Its tree is `cfc0223a99b8f3a686285654548629ee71fa8349`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `f5ec7302f5a2700bb920c09b541b4aa4487eb476`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary f5ec7302f5a2700bb920c09b541b4aa4487eb476 bd486877fa7cdd1e4241f53cc97fc46ade953257 | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
