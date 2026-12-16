# FlowGuard reference

## Setup write inventory

Before enabling, use `python -m flowguard show AGENTS.md` to preview the rules and setup paths. Add any
directories, ledger and cache files in the list below. Resolve existing links and inspect the configured
`[tool.flowguard].intent` path. Show the planned paths to the owner before running setup. After approval
and setup, show `git status --short` and `git diff`, and name any new files or ignored caches separately.

- `init` can add or update `pyproject.toml`, `AGENTS.md`, an existing FlowGuard block in `CLAUDE.md`,
  `conftest.py`, `.flowguard/pytest-enabled`, `tests/test_flowguard_intent.py` and a missing `.flowguard/ci.yml`.
  It preserves an existing CI fragment. Migration may also remove the old registration from
  `tests/conftest.py` or the active pytest settings file, and remove a generated file containing only the
  old registration. It creates the intent directory (`tests/intent` by default), `tests/` and `.flowguard/`
  as needed. An explicit `intent` path outside the project can create a directory there, even though
  that directory is absent from the preview.
- With npm test packages, `init` can also write `flowguard.static.test.mjs` for Vitest or
  `flowguard.static.test.js` for Jest, adjust `package.json` when a test script needs it, and record
  the interpreter in `.flowguard/cache/python`. The Vitest adapter also writes `flowguard.vitest.mjs`
  and adds or updates its Vitest/Vite config when it can wire the adapter.
- `ledger init` creates `.flowguard/ledger.toml` and `.flowguard/cache/ledger-init.json`.
  It can build or update the map while checking the source.
- The baseline report during the first `init`, `ledger init`, `new-task` and enabled pytest can write
  `.flowguard/cache/.gitignore`, `map.sqlite` and `task.sqlite` as needed. `new-task` records the baseline
  and can compact the map. During pytest, FlowGuard saves its checks and observations in its cache.
  Its project import loader can write checked-hash Python bytecode and removes existing pytest
  assertion-rewrite bytecode before loading a test file. These use the interpreter's cache location,
  including an explicit `PYTHONPYCACHEPREFIX` outside the project. The removal also happens with
  bytecode writes disabled.
  SQLite can create temporary files and journals. Python, pytest, plugins and application tests can
  have their own writes, including `__pycache__`, `.pytest_cache` and files in the system temp directory.

With project-local settings and paths, setup runs on demand. It leaves system services, background
processes, Git hooks and global settings alone. Git may refresh the local index's file metadata while
inspecting a working tree. A linked setup file, such as `AGENTS.md`, receives writes at its resolved
target. Check those locations with the owner before enabling.

### Copy and cache boundaries

For a first health check, copy regular files only and leave out `.git`, including a linked worktree's
`.git` pointer, as well as symlinks, junctions, caches, dependencies and private data. Check configured
paths and explicit outputs before using the copy. In particular, clear inherited `FLOWGUARD_LINES`
and Git directory or index overrides. Run the Skill's two source-only commands with `--root` pointing
at the disposable copy. The ledger and cache for that report belong to the copy.

To put a worktree's cache on another filesystem, choose a directory dedicated to that worktree and link
`.flowguard/cache` to it with a directory symlink on Unix or a junction on Windows. The cache writes
above then reach that target. If Git lists the link itself, you can manually add `/.flowguard/cache`
to the file named by `git rev-parse --git-path info/exclude`. FlowGuard creates the `.gitignore` inside
the cache and leaves `info/exclude` to you. Keep one cache target per worktree. FlowGuard still validates
the map against the worktree's current source whenever a command needs those facts.

Run `python -m flowguard show --last --full` to see the sizes of the map and task caches.
`new-task` compacts the map only when more than a quarter of its pages are unused. If available disk
space is below SQLite's conservative rewrite budget, it reports how much is needed and available.
The map and the recorded task start remain usable.

For a slow `check`, `check --static` or `new-task`, set `FLOWGUARD_TIMING=1` for that command.
The diagnostic on stderr measures each step's wall time with its measured substeps excluded from it.
The pytest batch row includes project tests and any pytest work without a separate timer.
The diagnostic also shows time without a named step; it needs no extra cache entry.

Ordinary pytest tests reuse preparation for agreement points within a session. The recorder uses the
current source and callable identities for each test. It watches imports during setup, the test and
teardown, including code loaded through fixtures. Tests with uncertain runtime inputs keep verification.

`check --static` shares Git reads within the command. Verification checks the archive's exact current
and staged bytes, effective Git attributes, and original commits. On Git versions without NUL-delimited
object batches, the same checks use the ordinary Git reads. Each later command checks its own inputs.

`check` prepares repeated same-name inputs together. It reuses an import refusal only while its sources and import
paths still match, and keeps calling agreement functions eligible for native observation. Some completed sealed answers
are reused when the inputs, the recorded baseline and the files reached through imports still match.

An incremental `check` follows dependencies through every intervening file and reruns the tests whose inputs changed.
Source-syntax facts can be reused by content identity. The current module providers and resource paths are still verified.
When the dependencies of an ordinary test are uncertain, `check` lists the source and selects all configured test files
and intent checks. `show --last` names the contributing files and gives an example reason for each.
Computed pytest declarations remain unverified instead of being executed to obtain dependency facts.
A source file that cannot be read or parsed keeps its original error as an unresolved dependency.
When a flat directory holds only already selected ordinary modules and pytest uses stock collection, the native
collector can traverse the directory once. If that path set cannot be verified, pytest collects the original explicit files.

Static map results are reusable only when the current source, map and task baseline evidence still match.
If the cache evidence cannot be established, the ordinary check reads and reports the inputs it actually needs.
Failure to read or save optional reuse data is reported separately from the verified findings.
The current documents and archives are still checked, and live copy comparisons still follow their own input checks.
`check --static --all` computes the full result without reusing these static results.

On 7.0 use `python -m flowguard new-task` alone. Upgrade the project's pinned version before refreshing
instructions with `init`. With 8.0, send the task verbatim as UTF-8 to `python -m flowguard new-task -`
on standard input. Pass it as data. Never interpolate the text into a shell command.
If you cannot safely pass the task, use `new-task` alone. Read the brief before editing.
The optional input only orders existing rule slots in this brief. FlowGuard does not store the task.
`may apply` means the task shares words with a rule or its cited excerpt. Check the source before acting.
Different wording can miss a rule. Use `show rules` for the complete list.

Run ordinary tests and inspect a finding with `show "what it decides"`.
Agents working concurrently use one Git worktree each (`git worktree add ../task-b`, then `new-task` there).
Each worktree has its own `.flowguard/cache`, task baseline and change set. Agents in one tree share all three.
One agent's `new-task` moves every agent's baseline and their uncommitted edits are part of each other's change.
`show Model.field`, `show CONSTANT`, `show EnumName` or `show LABELS_TABLE`, after the known.toml entries, rules and agreements that concern it, says how the schemas, SQL files and source declare it, before every other line (a zod line matches an object key by its name, names its schema object (the field's own first, each schema object belonging to the longest model name its camel-case words hold, `lendingAssignmentCreateSchema` to LendingAssignment; the others after a line that says they match
by the name only) and is given only to a key whose own chain is a `z.number(` or `z.coerce.number(` schema, also inside `z.optional(`, `z.nullable(`, `z.nullish(`, `z.preprocess(` or a pipe (a pipe into a schema it cannot read keeps the key's bounds and is named, not read); every check of its constant's chain and its own counts, the stricter of two comparable bounds of a side and both when one is a name; a refine on it, or on its object naming the key, is named, not read; a field the known model
lacks gets a `not on the map` line instead; a const line comes from a JS/TS module constant only, an object whose values are all literals too (a negative number is one), and one whose value is a call gives its declaration cut to its first call with a zod object's key lines (`const batchAssignSchema = z.object(...) (file:line)`), while another module constant whose value is no literal gets neither a const line nor a `not on the map` line; `table.column` answers with the Prisma field `@@map` and
`@map` map to it, as `Model.field` does; a test that imports a writer's module, and a write in that test, say when a test script runs their folder as a suite that reaches real databases and services or when they fall outside the default test discovery; a column line gives the type each SQL description ends with after its migrations' rebuilds and ALTER COLUMN types, SQL a string literal builds at run time not read; an enum name lists each Prisma schema's members with that schema's state; a label
table the labels check reads (three or more keys, each a non-empty string) lists its keys and labels as the source spells them and its family's `structure:` finding, whose step is a known.toml entry's when one names that finding (another module object gives no table line); what only test files declare is left out: a file in a `tests`, `test` or `__tests__` folder, or named `test_*` in any language, `*_test.py`, `*.test.*` or `*.spec.*`; a CHECK that code builds as a string is not read); trust
that over a document's table. `show MODEL` or `show table` gives a line per schema with its `@@map` table and field count and the count of writes and reads, `show field` the Prisma models that declare it, and a function's or `object.method`'s name its signature, the fields it writes and its callers through resolved calls, a method also the functions that read it as an attribute (a property's readers; one no such function reads says so); `show Class.field` of a Python class lists each read
through `self` or `cls`, an annotated name, a local name holding such a value or a declared field type (`reads Pane._hovered app/pane.py:11 Pane.highlighted (attribute)`), `asdict`, `astuple` and `vars` of it reading every field and `replace(x, f=...)` every field but those it sets, a read through an untyped name (`p = Pane(); p.title`) not counted; a field this change stopped writing lists after its `not on the map` line the writes and reads of the task-start code that no function has now, by
function and kind, not by line (`writes Pane.title app/panel.py:6 Pane.__init__ (assign) at the task start`), so a @property or an attribute only read lists each read once; an object literal or class that holds functions its place and every function-valued member (arrow functions as properties too), each found by `show NAME.member`, also beside a module function of the member's name; every view, `show path:symbol` and `show PATH` too, begins with its header and the Map line, then what concerns
it; a text describes a name only through a marker `check --static` resolves to it, or a generated region that lists it (`described by docs/x.md:307 (generate functions path)`), and a region holds only what the map knows: a Purpose column stays outside it; a misspelt field names the model's nearest field, a name the map does not know says so, and what only shares a word with the query follows a line that says so, after `--full` when the map knows the name.
The view of a together agreement marks each write that misses a partner (`missing PARTNER: ...`) and prints its fix only then; a writers agreement's fix names its writers as the agreement spells them, and the writers comment a `structure:` step suggests names each writer as the comment reader resolves it (`path:object.method`); a step that records a finding with `known add` first names the `check --static --all` run that reports it. Register necessary agreements as the code grows.
Do not model the development task.

A function's `show` view lists resolved value references after its callers. Python calls with a function as an
argument keep their existing `calls` edges. Python container members, assignment values, returns and yields can
produce `refers` edges. JavaScript and TypeScript function arguments and literal members also produce `refers`.
These references keep their source locations and stay outside call counts, call trees and impact selection.
The view lists up to five source locations and `show NAME --full` lists all of them.

## Identify the installation

There is an unrelated project called `flowguard` on PyPI. From outside the project, use
`python -m pip show flowguard` with the interpreter you plan to use to check the package location. The name
and version alone cannot establish provenance. If the origin is unclear, ask before installing from the
GitHub source or a release listed in the [Skill](SKILL.md). Then run `python -m flowguard --version`.

The generated npm checks identify the FlowGuard project modules before loading them. If they find the
unrelated package, their diagnostic gives the interpreter, its selected package path and the GitHub project.
If the interpreter was picked automatically, ordinary tests can still run when FlowGuard is unavailable.

## Executable two-copy example

In this throwaway example, put this in `policy.txt`:

```text
At most three days.
```

```toml
[tool.flowguard]
authority_docs = ["policy.txt"]
```

In `orders.py`:

```python
# flowguard: same ACCEPT ref(days: day) -> allowed: bool
def accept(days: int) -> bool:
    return days <= 3

# flowguard: same ACCEPT(days: day) -> allowed: bool
def preview_accept(days: int) -> bool:
    return days <= 3
```

In `tests/intent/window.py`:

```python
from flowguard.intent import rule, row

@rule("WINDOW", decides="acceptance window", fields={"days": int},
      source='doc policy.txt "At most three days."', anchor="ACCEPT")
def WINDOW(days):
    return days <= 3

WINDOW.rows(row(days=4, expect=False, why="the fourth day was incorrectly accepted"))
```

Run `python -m flowguard init`, then `python -m pytest`. Change only the preview to allow four days: with a test that calls both functions, its real answer disagrees with the independent rule and the other registered copy, and the run ends with:

```text
FlowGuard 6.2 (since 6765008): 2 red; 0.4 s
red: rule WINDOW: days=4: rule False, code True at orders.py:preview_accept (1 of 6 cells disagree) (+1 more) -> change the code so orders.py:preview_accept follows rule WINDOW
red: same ACCEPT: on days=4: the reference orders.py:accept returns False, orders.py:preview_accept returns True -> make orders.py:preview_accept agree with the reference
```

A new document is provisional evidence. In Python, `# flowguard: same ACCEPT` uses the parameters.
For TS/JS, the Vitest adapter checks rules only on real synchronous test calls with JSON inputs and JSON or `undefined` returns
(at most 20 distinct inputs per function). Pytest points there or asks for a manual check.

The rule's `fields` dictionary is the supported API's explicit input schema. It is separate from the `fields name=expression` annotation described below. Keep the predicate independent of the implementation and preserve meaningful regression rows.

## Agreement comments

Use `#` in Python and `//` in TS/JS. These comments normalize to the existing registration; they do not add runtime dependencies to application code.

| Comment | Meaning |
| --- | --- |
| `flowguard: same NAME` | A copy of the named judgment. |
| `flowguard: same NAME ref` | The chosen reference copy; only one per name. |
| `flowguard: together A B,C` | An operation writing A must also write B and C. |
| `flowguard: together A B on=update` | Limit the agreement to update; create is the other supported value. |
| `flowguard: together A B=value` | The partner must be written with that value; `=true` and `=True`, `=false` and `=False`, `=null` and `=None` are the same value, whichever language writes it. |
| `flowguard: together A B except=path:function(reason)` | A documented exception; adding one loosens the agreement, which is the owner's decision. |
| `flowguard: writers A f,g` | Only these functions may write A or change it in place (append, `x[k] = v`, `del x[k]`, or `this.f.push(...)` in TS/JS). A class-body default declares the field. A Python agreement with a resolved class holds that class. |

`together` checks which fields one write holds, and `B=value` one value it writes; a relation of the values under a condition (both fields null when the manager is missing) is a test's job, and no line says it held.

Bare writer names identify functions in the comment's file. A function in another file uses its repository-relative position, such as `src/store.py:reserve` or `backend/src/store.ts:service.reserve`. The source map resolves that file's actual identity. Do not weaken an agreement to clear a finding: loosening an agreement is the owner's decision.

A Python reference can retain its parameter declaration, as in `same ACCEPT ref(days: day)`. TS/JS uses `same ACCEPT ref` above the actual function. Missing targets, mismatched signatures or units, and multiple references remain errors. Different policies should use different agreement names; do not force them to agree.

Python copies with different parameter names make the correspondence explicit: `same ACCEPT(days=overdue_days)`. Nothing is matched by position or type. Copies one of which cannot be given an input another takes (a parameter it lacks; in TS/JS another name at a position the input fills) are red as copies that take different parameters,
`same PROJECT_SCOPE: scope.py:can_view(user, project) and scope.py:visible_projects(user, projects) take different parameters -> check whether these are copies of one decision, then correct the code or the marks`: a boolean check and a list projection are not copies of one decision. It is one line, and names the return type each copy declares (`scope.ts:canView(user, project): boolean`).
JS/TS copies, or Python copies with value-type annotations (`days: int`), are that line in `check --static` (and so in pytest and vitest); unannotated Python copies, as in the example, are compared when pytest runs them.
It is `before` where every copy is the same copy as at the task start: the same file (or its Git rename), the same function name, and the same parameter names and mapping under a mark of that name, whatever else the change edits in their files; writing `ref` on a mark does not make the copy new. Any other change makes it red, for example a parameter added or renamed, a mark written on another function, a function renamed or a file moved without Git, and so does a run without a baseline.
A rule bound to their anchor follows the same judgement where the task start declares the rule as it is now (its anchors, fields, decision and rows): `before: rule SCOPE was broken at task start: same anchor PROJECT_SCOPE: ... -> leave it unless your task is about it` beside the copies' before line, the rule's own step first in its `show --last` detail, red with their red. A rule this change writes, binds to that anchor or gives other rows was never checked on those copies: it is red.
In the block it gives way by whole return types, then parameter lists. `show --last` adds the mapping a Python copy can write; a TS/JS comment names no parameters, so TS/JS copies, compared by position, are compared once their parameters have the same names.
Comments of one name that declare other roles, units or types are red at each comment, naming what differs and where (`conflicting return types (bool at policy.py:first, int at policy.py:second)`); every step is written in the file's own comment syntax. A return projection is written without a colon, such as `-> result[0]` or `-> result.ok`; `-> allowed: bool` remains an output declaration.

FlowGuard 5.0 removed the 4.2 spellings (`sensor`, `owner`): each is red at its line, and its step is the 4.3 comment to write. Written as that step says, it loosens nothing; deleting the line or writing a looser agreement than its step is `loosened`.

## Intent rules and real context

Rules have an ID, decision key, typed fields, source and independent predicate. Literal rows provide inputs, `expect` and `why`; `retired` explains an inapplicable old case. Returning `None` means no opinion. Use ordinary tests to cover the input cases that must have a result. `Refused(ValueError, contains="...")` expects a real program exception; a tool error is not that exception.

Boolean and closed-enum domains can be enumerated. Supported numeric, date and duration domains use the current partition reader. Unknown domains remain unverified; a supported result type does not make that type an enumerable input domain.

A Python `same` comment can keep `calibrated_by=tests/test_store.py::test_available`, including a parameter ID, to name the ordinary test that supplies its real context: the call that test made in its ordinary run is the context, and the test never runs a second time. An explicit `fields name=expression` annotation can expose rule inputs missing from the function's parameters. Neither annotation supplies an invented result or proves contexts the test did not reach.
Keep real assertions, fixtures and cleanup in ordinary tests.

For an existing scenario binding, the test supplies actual case inputs and production calls; readings must come from the declared source and invocation. Missing or ambiguous evidence stays unverified. A passing setup test does not establish every possible filesystem, database or concurrent state.

## When to record a decision

Record an agreement when the owner confirmed it, a future agent might accidentally undo it, and the record can name the owner or an independent check. Remove copies that can share one implementation. Treat suspected moves, possible duplicates and unresolved dynamic dispatch as leads. Use the project's own tests for UI gestures, transactions, persistence, external I/O and behavior of installed packages. A small local change with good tests can use those tests alone.

## Delegated work

An AI-authored handoff retains its source when the owner forwards it. If the message contains both the owner's decision and an AI draft, archive only the words the owner wrote. The coordinator can pass the R number or exact quote and label any added instructions as coordinator instructions. A delegated agent can take a question for the owner to the coordinator and use `known add --act ask` for a decision about the code in the same change.
Agents editing code can use separate worktrees, run `new-task` there and quote the final FlowGuard block verbatim. The coordinator can check the merged commit again.

When the owner identifies a forwarded draft that was incorrectly archived, record the correction with `python -m flowguard req retire R1 --not-owner`. The archive keeps the original bytes with a retirement receipt. If the owner replaces a genuine earlier instruction, archive the new words with `python -m flowguard req add - --id R2 --supersedes R1`.

## Owner rules and open items

`.flowguard/rules.toml` lists the owner's current rules. Each entry has two keys: one line of `text` and a `source` that quotes stored words or an `authority_docs` sentence exactly.

```toml
[rule.late-fee]
text = "Each late day after the third costs 2."
source = 'R1 "Late days after the third cost 2 each."'
```

An intent rule can then cite `source = 'rule.late-fee'`. When newer owner words replace a rule, delete its entry; Git keeps the history. Two rules that conflict, or a question for the owner, belong in `.flowguard/known.toml`:

```toml
[known.fee-copies]
sites   = ["fees.py:late_fee", "fees.py:preview_fee"]
why     = "The preview charges 3 per late day, the invoice 2"
act     = "ask"
ask     = "Which daily late fee is right, 2 or 3?"
finding = "same:FEE"
```

`sites` are repository-relative `path:symbol` places (a function, `object.method`, a constant or `Model.field`; on a `.sql` file a table or `table.column` its statements name, or the Prisma `Model.field` mapped to one).
`act` is `leave` (left as it is on purpose), `ask` (a question only the owner can answer, not fixed in passing; add `asked = "YYYY-MM-DD"` once asked), `fix` (a plain error: fix it when you change a site and say so) or `ignore` (a false finding of an automatic structure check, only counted). `sites`, `why` and `act` are required; an optional `fix` key holds the intended correction, which only `show` prints, and `source` quotes where the question comes from, as a rule's does.
`finding` names a finding FlowGuard can judge, such as `same:FEE`; with it the run can say `known fixed?`. An invalid entry is red and counts for nothing. A new `act = "ask"` entry is quiet. Changing an entry or adding one with another `act` produces `loosened`. Removing an `ask` entry always produces `loosened`. A removed entry that names a finding produces `resolved` when the run checked that finding and found it absent.
Once the owner decides, store the answer with `req add`, write it into `rules.toml` and delete the entry. `python -m flowguard known add FINDING --act leave --why TEXT` (any `act`; `--ask`, `--id`, `--site path:symbol`) appends an entry, its sites the places of the last run's lines of that finding (of a `copies:` finding, every copy's site, also after a run whose line named one); `show --last` names each line's finding.
Whether resembling same-named functions must stay separate (a build script that must not import the app) is the owner's decision; `known add copies:NAME --act ignore --why TEXT` records it and takes the finding out of the brief's count, which a `leave` entry keeps it in. `known add -` with `--site` (a `path:symbol` or a Markdown file's path) records a matter no check finds.
`python -m flowguard show rules --full` lists both files with each source's state, and `python -m flowguard check --static` checks those sources without running the suite. `show NAME`, `show PATH` and `show RULE_ID` (with its anchors) begin with the entries whose sites or finding name it (a site's symbol, the model or object holding it or a Prisma field's `table.column`, in any letter case; a site's last dotted part, and then the line names that site; for a path, a site in that file or folder or a
`source` quoting a document there; also an entry whose why or ask holds, as the code spells it, an exact `Model.field`, a constant a non-test file declares or the path), in the brief's words with `(python -m flowguard show known.<id>)`, then the Markdown texts whose about marker names it, its file or a folder holding it (`described by docs/x.md:3 (about backend/src/services/)`), then the intent rules anchored there, the `rules.toml` rules they cite, the flowguard comment agreements that name the
function or field (`Model.*` its table's columns too), sit right above the function or are written in that file (one found through a last dotted part names that function), and the last run's lines at that function or file (`before (last run): ...`, five without `--full`). A site copied from `show known.<id>` (`path:symbol`) prints that symbol's facts; a bare id (`show percent-scale`) prints the entry; words (`show "percent scale"`) also list the entries whose why or ask shares one.
For an open `ask` entry, `show known.<id>` compares the current site with Git's proven recording of the
question. `check --static --all` lists aged questions and unavailable comparisons. A question and its code
committed together compare from that commit. A shallow history may lack the recording.

A Markdown file's view is headed `document` and lists its about markers and generated regions with their lines, each region with whether it is up to date; a file the map does not read, or a folder without one, says so in one line.

When Git establishes a file rename, FlowGuard compares the old code at its new location. A function renamed in the same file can keep its identity when its fingerprint is unique. Replacing a marked copy with a direct import of its reference gives an impact line. Deleting a copy without that import, or removing its comment while the function stays, remains a loosened agreement. A known site that no longer resolves stays an input problem.
The diagnostic can name a uniquely matched function or the sites still present.

## Sources and fallback reasons

The owner is the person who sets the requirement. `source='owner R1: ...'` cites that person's archived words; `req add` stores their exact bytes. Never archive this guide or an AI plan as the owner's words. Document sources require quoted text and an `authority_docs` entry. An archive proves bytes, not an interpretation; provisional or assumed sources do not create owner authority.

`show rule.<id>` and `show rules --full` separate the source (`(quote found in R1)`) from checks.
`no direct intent citation found (ordinary tests may still cover it)` leaves ordinary coverage open.
Rerun stale checks. Up to three literal inputs appear per declaration, all with `--full`.
`show R1 --full` lists direct replacements and catalog entries citing R1. Follow each link and check its scope.
Use `--supersedes R1` for a whole replacement. If only new orders change, keep old orders tied to R1
and cite the new record for new orders. A retired replacement cannot authorize an edit.
A plain `req add` reply shorter than 40 bytes gets a receipt explaining that `--offer` stores the options with it.
A heading, table row or three inline code spans prompt one reminder to check who wrote the message.
Formatting cannot identify an author. The reminder leaves the stored bytes and exit status alone.
Offered options and a selection without typed words do not trigger it.

When the owner picks one of the options the agent offered, the pick is their original choice and is stored too, without making the options their words: `python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`.
The reply file holds their answer as it reached the agent (`A`, `the first one`); the options file holds the question and options exactly as the agent showed them; each `--picked` is the whole text of one option they picked, as the options file spells it, and must occur there exactly once (compared after CRLF and CR become LF; repeat it for a multi-select). `--selected` says they picked without typing: the reply is then what the interface returned.
A `--picked` or `--selected` without `--offer`, an `--offer` without `--picked`, an empty options file, a picked text that occurs there 0 or 2 or more times (the count is named) and a stored id are refused with exit 2, and nothing is written.
The record is a `choice`: their reply in `.flowguard/requests/R2.md`, the options in `.flowguard/requests/offers/R2.md`, each written once and checked against its original bytes as a request is, and its sidecar names the options' digest and size, the picked texts and `reply = "typed"` or `"selected"`.
`show R2` prints their reply (or that they selected with no words of their own), then the options marked as the agent's words, then each pick, read as the checks read them (UTF-8, or UTF-16 by its byte order mark); `req list` shows it as `choice`.
A source in `rules.toml`, `known.toml` or an intent rule cites words of a picked option as `R2 picked "Keep one version"`: they must occur exactly in an option they picked, words of an option they did not pick are refused, and while they hold a line prints them as `owner R2 picked "..." (the agent's option, the owner's pick)`; a picked source that does not hold is printed as the rule writes it, its red saying why.
A picked source whose id is not stored names the choice route, `req add REPLY --id R2 --offer FILE --picked "TEXT"`: a plain request under that id would close it, the archive being written once. `R2 picked` without its words between double quotes is refused with where they go, and with its words there and text after them with that text.
Two rules backed by the owner's records that disagree name each side by what it holds, their typed words by their id, a pick by its words and `owner R5` on a selected answer as `R5 selected`: `(owner R1 picked "Three days.", R2 picked "Four days."; the agent's options, the owner's picks) -> the owner's choices behind the two rules disagree; only the owner can settle which holds`.
The `(owner ...)` list names only sides whose source holds; one that does not hold is named outside it as the rule writes it, `FOUR cites R2 picked "Three days.", which does not hold`, and called `the pick FOUR cites` (`the words FOUR cites` for words quoted as the owner's, `owner R5` with `quote=` named with its words).
The conflict's steps say that only the owner can choose which rule holds, and store their decision by either route, their typed words with `req add - --id R<n>` or their pick with `req add REPLY --id R<n> --offer FILE --picked "TEXT"`, before the rule changes; the last step of every other rule red names the same two routes.
`req add` takes UTF-8 text (with or without a byte order mark) or UTF-16 text with its byte order mark, and refuses a request, reply or options file of any other bytes, naming the file and the decoder's text, and stores nothing (exit 2): FlowGuard compares quotes with text.
A record an older `req add` stored so is the problem of each source that quotes it, naming the file and the decoder's text (`R1: .flowguard/requests/R1.md is no UTF-8 or UTF-16 text: ... -> store their original message again as UTF-8 text: python -m flowguard req add FILE --id R<n> --supersedes R1`, for a choice with `--offer FILE --picked "TEXT"`), judged as a request not stored; `check --all` gives a grey rule citing it that step.
`R2 "words"` quotes their typed reply as for any request and is refused for a selected one, whose reply holds the agent's option. `R1 picked "..."` on a request that holds no options is refused. Which option their reply means is the agent's statement, shown beside their reply. FlowGuard 5.0 reads a choice's sidecar as invalid: a project requires 5.1 before it stores one.

`.flowguard/ledger.toml` lists handlers that can end without raising, with their counts, reasons and supporting written rules. `python -m flowguard ledger init` records existing handlers as legacy; `python -m flowguard ledger check` checks the record.
Legacy entries may only shrink; one whose handler was reviewed may say so with `reviewed = "why it may stay"` (at least eight words), and `ledger check` then counts it as reviewed (`53 legacy, 20 of them reviewed`) and `check --all` no longer lists it, while its form stays one a new entry cannot list. `contextlib.suppress(T, ...)` of named, non-broad types is listed as `except T: pass` is (key `file:function:suppress(T)`); `suppress(Exception)` and a suppress that names no type stay refused.
The finding explains a form that cannot be listed or a source sentence that no longer matches; the one broad handler listed is FlowGuard's own session finish, which the owner allowed (R106): when FlowGuard itself fails there, pytest's summary prints, then `red: session: FlowGuard internal error: TYPE: TEXT (FILE:LINE FUNCTION)`, the run fails, and `show --last` keeps the traceback. Keep errors visible rather than adding an unexplained fallback.
A passing ledger confirms that the reason and rule were recorded and checked as text. To verify handler behavior, exercise it with a test. The ledger covers handlers which can end without raising and suppressors. Ordinary if defaults and Promise.allSettled rejected branches are outside that scope. For a fallback affecting stored data or state, use an existing test to simulate one failure and check what the caller receives and what the store keeps.
Write the reason with the trigger, caller result, stored-data effect and why the handler can remain. The first committed ledger supplies the allowed legacy keys and counts. Before its first commit, the init receipt supplies them. A rename or move of a broad legacy handler requires correcting the code or catching named errors.

A separate worktree can hold a draft `.flowguard/ledger.toml` while you run `python -m flowguard ledger check` there.

## Existing frozen capabilities

Existing finite flows and their node/read/relation bindings remain supported; their state transitions (`Transition`, `flow(..., transitions=)`) were removed in 5.0. Their path and source identities matter: an attempted call is not a completed effect, an unobserved edge is not a successful path, and separate invocations cannot be joined into one witness. These capabilities are frozen; ordinary setup does not require a new flow model.
A top-level command of FlowGuard 0.70 to 1.4 exits 2 with the release that removed it and its replacement (`flowguard: read was removed in 1.0 -> python -m flowguard show "words"`), as a command 5.0 removed does.

A JS/TS function used as a property of an object literal bound to `const NAME` is named `NAME.prop`. Class fields use `Class.f`. A method written as `prop() {}` keeps its own name, so two objects in the same file with that shorthand method share a ledger key. The `<module>` key covers top-level code and callbacks outside a named function. For 5.x entries that still group member handlers, first run
`python -m flowguard ledger check` with FlowGuard 7.x. Review the proposed entries against the code and retain the
correct reasons and reviews before upgrading. FlowGuard 8.0 reports the old grouping without generating replacements.

The base installation reads Python, Prisma and SQL. The `languages` extra adds JavaScript and TypeScript readers.
Use ESM Vitest for replay and Jest for static checks. Unsupported readers and observations remain explicit.
Run ordinary tests as the primary path.
A file `[tool.flowguard] exclude` lists (globs from the project root) is never read, now or at the task start, and is no change of the task, so a Qt `.ts` catalogue needs no TypeScript reader; a change that adds a file there makes each `same`, `together` and `writers` agreement its baseline version held a `loosened` line (`same RATE removed from app/b.py:rate (its file is now excluded by [tool.flowguard] exclude)`), a JS/TS file's read from its `//` comment lines as text; a baseline
pyproject.toml that does not decode or parse, or whose `tool` table, `[tool.flowguard]` or `exclude` has another TOML type than FlowGuard reads, makes those files one `not compared` item in the decoder's or parser's words or naming the key and the type found (`baseline pyproject.toml: tool.flowguard.exclude is an integer (not an array of strings)`).
Every reader of the baseline's pyproject.toml judges only the keys it reads: another key of another type at the baseline leaves the loosened lines, a baseline `authority_docs` that cannot be read leaves a document source whose words the baseline's document held `not compared` (an intent rule unverified; one without them there is `before`), and the project's own such pyproject.toml is refused with that text naming the file (`flowguard: pyproject.toml: ...` or
`flowguard: pyproject.toml does not parse: ...`, exit 2; pytest `ERROR: ...`, exit 4), never a traceback. An included file whose reader is not installed stops `check --static` with exit 2 and its text, and in pytest is one red line after pytest's own summary: `red: map checks: web/a.ts: typescript reader unavailable: missing tree-sitter -> pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git", or list it in [tool.flowguard] exclude`.

## Documents, generated files and data files

List the Markdown files describing the current code for the owner. Only with their approval put
`<!-- flowguard: reference -->` on line one of each chosen file. Leave history and examples alone.
Use `show guide.md` or `check --static --all` for possible differences. The brief counts them.
Look for a `Field` such as `Bin.state` in a pipe table with `Range`, `Values` or `ON DELETE`,
or a line like “`bins.fill_rate` range 0–2”. Checks use explicit declarations, including SQL bounds,
Prisma relations and exported TypeScript value sets. Missing project paths (relative Markdown links
or backticked project paths) and declarations removed during this task can also appear.
These clues cannot establish live database state or intended behaviour. Confirm the decision with
the owner before changing code to fit the text. Correct stale text when the code is intended.

`<!-- flowguard: about path:symbol -->` (or a path alone) above a Markdown text ties it to code: a change that edits the site and not the text names the text with an `impact` line, in pytest as in `check --static`.
The path may be any file of the repository, a data file or a checked-in generated one too, which cannot hold a marker itself: list the generated files in a Markdown text, each line under markers for the function that produces it and for each file it is made from (markers stacked above one line all describe that line), with the command that regenerates it, and a data file such as `src/app/resources/model.json` under a marker for itself and one for the function that reads it.
A change to that file names the line; nothing else follows from it, since the map records no file a function reads. A file the map leaves out (`build/`, `dist/`, `[tool.flowguard] exclude`) is never this change.
A text about a file or folder is a module contract: a change to a function connected to it through a call the map holds now names it; a change in another file that removes its call into the module names nothing, and no agreement says that one function calls another, so that a route uses its owner function is a test's job.

A SQL file kept in the repository, such as a database package installed by hand, describes the tables it creates and is compared with the Prisma schema; one that only alters a table describes none. A `columns:` finding's place is a folder or file, no site: record a description left out of date on purpose by naming a table of one of its files,
`python -m flowguard known add columns:prisma/migrations/~prisma/schema.prisma --site prisma/migrations/20240101_init/migration.sql:central_employees --act leave --why TEXT`.

## Inspecting a result

Pytest's summary above the FlowGuard block gives the test outcomes. The block counts FlowGuard findings. To compare the project's result with the plugin disabled, run `python -m pytest -p no:flowguard.intent.plugin`. `init` registers the plugin under that name when FlowGuard is available.
Rerun `python -m flowguard init` to migrate a project initialized by an earlier release.
With FlowGuard absent or explicitly disabled, pytest reports that its checks did not run and keeps the ordinary test result.
A test that imports FlowGuard itself still needs that dependency. Keep the usual plugin-enabled verification for FlowGuard findings.

If output was cut, use `python -m flowguard show --last`. Confirm it describes this run. An older
result cannot tell you how an interrupted or unrecorded run ended.

Read the FlowGuard block after the tests. Its first line counts each kind and FlowGuard's own time, and names what the run compared with; a pytest session that ended before its selected tests had all run says so there (`0 red; run ended early (exit 3): 2 of 3 selected tests ran, the rest not checked; 0.1 s`). Each further line is `kind: what -> step`:

- `red`
  - **Meaning.** This change broke an agreement, an intent rule, a quoted source, the ledger or an entry of the two files. The only kind that fails the run.

- `before`
  - **Meaning.** Something this change touches was already broken at the task start.

- `known`
  - **Meaning.** This change edits the text of a `known.toml` entry's site, comments and spacing included; the line names the sites it touches (`(1 of 12 places)`) and an `ask` entry's question; when the change also touches the entry's `finding`, it names that finding's places it touches (`(1 of 2 places)`), every place when it touches none. Both count places, in every runner.

- `known fixed?`
  - **Meaning.** A `known.toml` finding is gone.

- `changed`
  - **Meaning.** A `same`-marked function or a rule's home that this change edits, or whose imported constant it alters, returns something else for an input a test used; plain `check` runs no ordinary tests, so this comes from a test run or `check --all`. A call its task-start version takes as other parameters (`(record)` that became `(kind, record)`) is `not compared` (`parameters differ from the baseline`), not changed.
    A dict result, or a list of dicts as long as before, names the keys that changed (`now adds demandPeriodConvention='legacy-half-open' (3 other keys equal)`, `removes KEY`, `changes summary.total from 3 to 4`); `show --last` prints each differing input once, with its full values.

- `impact`
  - **Meaning.** A changed function writes another set of fields, or an automatic structure check found something new. A field line counts the other writers of its first field and its readers: a database model's (`2 readers of Entry`), or the functions that read a Python class's field as `show Class.field` lists them (`5 readers (untyped reads not counted)`). A field it no longer writes reads as the code shows it: `writes AbsencePhase.? where it wrote endDate (fields not visible: ...)`
    while it writes that model with data whose fields are not visible, `set_default's writes of Prefs.model moved to _apply, which it calls (model.py:7)` when a function it calls through a resolved call on every path writes it now on every path of its own (one line for both, whose block line keeps each clause of what changed while the other callers and counts give way, and counts field lists only where that brings it within 200 characters; a call or helper write that is unresolved, not seen on
    every path (under a condition, in a `try`, in or after a `with` on a call not seen never to suppress, or on a name or attribute where the project has a suppressing class or keeps a suppress object outside a `with`; elsewhere a name or attribute runs its block), or not placed by the path queries keeps two, and the caller's line then names a helper whose call or write was found but not seen on every path:
    `it calls G (place), which writes them where FlowGuard did not see the writes run every time`), else `no longer writes`, with `now deletes Assignment (...)` for a new delete of that model. A new `uncreated` reader says `no creator found` in the files FlowGuard reads and whether the model was read so at task start; its step names `known add` for a creator outside the repository. Editing one of similar same-named functions no `same` mark registers names the rest: `a.ts:total changed; same-named peers: b.ts:total`.

- `loosened`
  - **Meaning.** An `except=`, a removed or narrowed agreement, a new `known.toml` entry whose act is not `ask` or
    `reviewed`, an edited one unless `reviewed` before and after, a removed one unless `reviewed`, or a rule's
    removed or changed source. It also names ledger additions, higher counts, revised reasons, rules or reviews, and
    handlers that stopped passing errors on. Handler records come from Python, JS and TS only.

- `recorded`
  - **Meaning.** A new project rule. Its saved details cite its source.

- `resolved`
  - **Meaning.** A removed `known.toml` entry whose named finding was checked and found absent. An `ask` entry remains the owner’s decision.

- `not compared`
  - **Meaning.** An agreement's comparison was due but could not run in the closed environment, or its file was saved, deleted or loaded by path during the run; unverified, not success.
    A vitest run whose static test did not report has its own item, `flowguard.static.test.mjs (map checks did not report to this vitest run)`: the map checks did not run.

- `not checked in this run`
  - **Meaning.** An agreement this change touches that the run did not verify, such as an edited one no test reached (`LIMIT (billing.py:42) not reached by any test`); never red.

Report every `loosened` and `recorded:` line to the owner. Use ordinary regression tests for one-place bug fixes,
outside FlowGuard agreements.

The step after `->` says what is known and who decides; you choose when to raise an open question with the owner. A `copies` line's step says how its copies resemble (`they resemble (structural similarity 0.87)`), what makes them agree and the entry that records copies meant to stay separate; a before line keeps that step in its detail.
When a change adds every copy of a two-file finding, one impact line names both (`app/psp.py:display_ancestry and web/psp.py:display_ancestry differ`); its detail lists each copy's signature and resolved callers and the first line where the bodies differ (`first difference: app/psp.py:5 break | web/psp.py:5 raise ValueError("cycle")`); what each copy answers is for the tests.
`python -m flowguard show --last` prints every line of the last run with its details: the last run of each vitest package and the last full pytest or `check`, plus a newer partial pytest run or standalone `check --static`, newest first, with the full version, pytest's own outcome (`pytest: exit 1, 1 failed, stopped early (-x)`), a vitest run that started and did not report, the red intent results with the complete collection they come from (the brief counts them as
`2 red in the intent results (complete collection at 2026-11-23 12:54:36)` unless the last run made it, and a run that selects no intent item adds no red), and the failed tests the brief counts (`1 test failed when last run and has not run since: tests/test_a.py::test_x`, never called red), each with when it ran and whether the last pytest run selected it.
Runs on one repository may go at the same time (two packages' checks, vitest beside `check --static`): each waits only for another's short write to the cache, and a wait longer than 5 s prints `flowguard: waiting for .flowguard/cache/map.sqlite (another FlowGuard run is writing it; ...)` on stderr; a vitest run's first line says its preparation's wait instead (`0 red; waited 9 s for .flowguard/cache/map.sqlite (...); 9.4 s`).
Use `python -m flowguard check --static --all` for a deliberate structure review.
The brief counts all open historical issues as `check --static --all` does. A run's `before` count covers its own findings.

The CLI prepares the project's import context. Direct Model/Engine instances remain fixed snapshots.

## Feedback and new releases

FlowGuard improves from what agents see while they use it on real projects. When it prints a line that is not true, misses a problem it could have caught, gives a line that is hard to act on, or costs too much, and the owner of the project you maintain agrees, report it as an issue with the field-feedback template: https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md.
Keep that project out of the report: no code, file or module names, paths, data, the owner's words or credentials. Show each item in a small project built from scratch, and copy FlowGuard's lines exactly. The maintainers reproduce a report before they change anything.

`--version` prints the installed version; the released versions are the tags `git ls-remote --tags https://github.com/liuyingxuvka/FlowGuard.git` lists, each with its notes at https://github.com/liuyingxuvka/FlowGuard/releases. FlowGuard never updates itself, since a project's tests must not change because a release appeared.
Whether to install a newer release is decided by the project's own rule for its FlowGuard version, or by its owner; the release's CHANGELOG entry says what changes and how old inputs keep working.

The skill is installed separately from the Python package. To compare an installed copy with a release, use a checkout of the matching `v` tag and run `python scripts/install_skill.py --target PATH_TO_SKILLS --check` there. Give it the directory containing the installed `flowguard` skill. It compares with that tag's `.agents/skills/flowguard` and lists differing files. A hosted session may have a separate copy that its maintainer manages.
