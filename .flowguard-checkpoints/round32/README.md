# FlowGuard 8.0 recovery point

The accepted work branch is `round32-codex` at `34e47e295b74fbe1fa75a5ae929a81ca247f3cf5`.
The parent of this backup commit, `07961050918ee315dbced1f5644a2be5a0c995cb`, holds show which exception paths tests actually entered before whole-repository acceptance. Its tree is `ccc026daf8cc71861b6ebe258cc3b839c1f2445a`.
The files in `verification/` are synthetic or procedural preparation. Verify their bytes with `SHA256SUMS`.

To restore the staged changes in a clean checkout at `34e47e295b74fbe1fa75a5ae929a81ca247f3cf5`, fetch `round32-codex-checkpoint` from the FlowGuard remote and run `git diff --binary 34e47e295b74fbe1fa75a5ae929a81ca247f3cf5 07961050918ee315dbced1f5644a2be5a0c995cb | git apply --index`.
Check `git write-tree` against the recorded tree. Keep the project's normal acceptance and commit steps before merging release work.
