# Moving from FlowGuard 5.1 to 6.0

The ledger now identifies TypeScript and JavaScript handlers in object property function values and class fields by their member names. A saved 5.x entry at an affected site needs a key migration even when application code is unchanged. An older fallback check also treated some handlers that always throw through a helper as fallbacks. Remove the entries the new check identifies for those handlers.

## Upgrade between tasks

1. Finish or commit the current task. Install the release from GitHub with `python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.0.0"`. Projects that read TypeScript, JavaScript, Prisma or SQL add `[languages]` after `flowguard`.
2. If the project has generated files that changed in this version, run `python -m flowguard show AGENTS.md` to preview the files `init` will touch, then `python -m flowguard init`. Refresh the generated static test in npm projects. An existing pytest registration lets a project leave out the generated CI fragment if its own CI already runs FlowGuard.
3. Run `python -m flowguard new-task` to record the current Git commit as the task start. Any outstanding uncommitted changes are measured against that start, and problems introduced in the previous task's already committed changes may now be `before`.
4. Run the project's ordinary tests and `python -m flowguard check --static --all`. Use `python -m flowguard show --last` for the whole ledger diagnostic and its template.

## Update the ledger entries the check names

For an object member such as the arrow function `load` in `export const reader = { load: () => { … } }`, the key now uses `reader.load`. A function-valued class field such as `load = () => { … }` inside `Reader` uses `Reader.load`. FlowGuard 5.1 used `<module>` for the object arrow and `Reader` for the class arrow. With a named function expression such as `function original() { … }` in either member, 5.1 used `original` for the object and `Reader.original` for the class.
Apply the replacement template to each affected entry. Use the count printed for each replacement key and preserve the reviewed reason, source and any legacy status. A single old key can split across several keys, each with its own count. An uncorrected old key keeps reporting red. Preserve the ledger and its review history throughout the migration.

A handler such as `catch (error) { return null }` still has a fallback and keeps its entry. When `failWith503(id)` in the same file throws on every path, `catch (error) { failWith503(id); }` leaves by throwing too. Its entry yields `Code disappeared: <key>: its handler always raises through failWith503 -> remove the entry`. Remove that entry. A helper with a path that returns normally leaves the handler in the ledger.
The same check applies to Python helpers and TypeScript `return` or `return await` calls.

The initial ledger written by `ledger init` is the reference for permitted legacy entries. A recorded entry at its original key keeps that status. A broad handler moved under a new key gets a red line naming both keys and R106. A manually added legacy entry still gets a `before` finding after committing and running `new-task`, with `Only ledger init may record legacy entries`.
Use a specific exception type with a recorded reason, restore the previously allowed site, or allow the error to propagate.

## Comments and source bindings

| Binding | Accepted example | Example outside the binding |
| --- | --- | --- |
| Literal constant | Put `# flowguard: same MAX_RETRIES` above module-level `MAX_RETRIES = 3`. | `MAX_RETRIES = read_setting()` is a nonliteral assignment and gets a comment diagnostic. |
| Arrow member | Put `// flowguard: same LABEL` immediately before `label: (value) => String(value)` inside `const service = { … }`. | The same marker inside `export default { … }` gets a comment diagnostic. |
| Document source | From a project subdirectory, a relative source path can reach a document elsewhere in the same Git working tree. | A document that resolves outside that Git working tree is rejected. |
| Line-end pragma | `# flowguard: same CITATION  # noqa: E501` binds `CITATION`. | A `# noqa` sequence inside quotation marks is left intact. An unsupported trailing comment still gets a syntax diagnostic. |
| In-place modification | An allowed `Box.add` method can write `self.items` by calling `self.items.append(value)`. Existing writes are reported as `before` where applicable. | `x.items.append(value)` with an untyped receiver, and `c.project.update(name)` with an ordinary application receiver, are outside this binding. |
| Augmented assignment and deletion | `box.total += amount` and `del box.total` are writes. A new write outside the writers agreement is red, and `self.count += 1` can satisfy a together agreement. | `amount = box.total + 1` is a read. |

## Caches and saved runs

The map stays in `.flowguard/cache/map.sqlite`. The task start, recorded readings and saved runs move to `.flowguard/cache/task.sqlite`. The first run rebuilds a map whose format differs. The 5.1 task start, saved runs and readings are not migrated from the map. The brief names the old format when it reports the rebuild. If that run records the task start at HEAD, its header says `recorded by this run`.

The map can be rebuilt from source. Removing it in 6.0 leaves the task cache in place. Removing the whole cache also deletes the initial ledger receipt. A legacy entry whose initial ledger has not been committed then stays unverified. When FlowGuard 5.1.0 reads the 6.0 map, its static command reports a format mismatch. Its pytest plugin can fail during collection with that mismatch.

Standalone static checks and partial pytest runs retain their own last results. A full pytest result remains visible until another full pytest or `check` replaces it. The brief states that the baseline covers the whole working tree. `show --last` lists a pytest run that started and did not report, along with the prior recorded result.

## Behavior to check after upgrading

- Ordinary pytest tests in the intent directory can now run. Resolve newly exposed application failures as ordinary test failures.
- Tuple and `PurePath` results, calls with imported project helpers, eligible object methods, Date arguments and thrown results add cases the runtime can compare. Read each new `changed` in the context of its actual inputs.
- The map distinguishes typed writes, module-scoped writes and local dictionary or object edits. Static facts that only match a function name remain visible with their resolution limits.
- The task brief includes installation state and run size when available. The run that records a new task start adds `recorded by this run` to its header. The saved task start appears in the usual header afterwards.

## Known limits

- Shorthand methods retain their short names. Two same-named shorthand methods in one file share a ledger key.
- Prisma calls behind a factory or an injected client can establish a model-level read at the adapter. They do not prove a specific field read on the client.
- A filtered Vitest run still replaces its package's saved result. Prepared plans have 24-hour leases, and the earlier overlapping run can display the later run's wait notice.
- Recording adds a frame to an error's stack. The isolated Vitest process inherits the reporting process's time zone. Changes to `process.env.TZ` made inside a test are not carried to it.
- Python function values used as call arguments appear as calls. Other value references use their own graph edge.
