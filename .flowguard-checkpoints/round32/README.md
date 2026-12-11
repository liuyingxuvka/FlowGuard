# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `ef79433b8792e531b068879ebd98ff496b1297d3`.
The parent of this backup commit, `1eef61c77b131d8085540121d7724830f44588ae`, holds U10c reviewed failure provenance and native retry handling before whole-repository acceptance. Its tree is `9bd1fafd5097330c7813c961b6aa25c29e2f418a`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `ef79433b8792e531b068879ebd98ff496b1297d3`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary ef79433b8792e531b068879ebd98ff496b1297d3 1eef61c77b131d8085540121d7724830f44588ae | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
