# FlowGuard reference

[Daily work](#daily-work) · [Results](#inspecting-a-result) · [Skill](SKILL.md) ·
[Setup](#setup-write-inventory) · [Example](#executable-two-copy-example)

## Daily work

1. First pipe the verbatim UTF-8 task to `python -m flowguard new-task -`. Never interpolate it into a shell
   command. Read the brief. If unsafe, run `new-task` without the text. On 7.0 use `python -m flowguard new-task` and
   upgrade the pin before refreshing instructions.
2. To look up a decision, use `python -m flowguard show FILE:NAME`. Read linked rules, open
   questions and assertions. Run relevant linked tests. If failure can affect a later step,
   test both together. Check sources before fixing missing or stale links.
   Find by name, path or `show "what it decides"`.
   Check quotes. `may apply` can miss paraphrases.
   Task text only ranks hints and is never stored. `show rules` lists all rules.
   Check actual edits and callers.
3. Run ordinary tests. Read their summary and FlowGuard's last block. For cut output, `+N more` or details,
   use `python -m flowguard show --last`. Verify the saved run is current. Report tool errors separately from test failures.
   A `red: session: FlowGuard internal error` identifies a tool failure. Check that before editing the project.
   A failed evidence write can fail pytest even if all project tests pass. Fix storage and rerun.
   Without tests, run `python -m flowguard check --static` and report gaps.
4. Fix broken agreements. Test or inspect each unverified agreement, unchecked ledger file and item
   `not checked in this run`. For earlier gaps use `show FILE --full`. Recheck affected work. Report what you verified and any gaps. Explain intended changes. Report every `loosened` and `recorded:` line,
   including folded details. After `->` see what is known and who decides. Only the owner can loosen an
   agreement. You choose when to raise an open question.

`new-task` records the current Git commit. Later commits and uncommitted edits count toward this task until
the next start. Outside Git there is no historical comparison. A passing run there cannot establish what
predated the task. When continuing changes already committed, use a trusted starting
revision with `python -m pytest --flowguard-base REV` or `python -m flowguard check --static --base REV`.
Without a reliable start, say which earlier changes you could not compare.

## Identify the installation

Use Python 3.11+ and Git. Outside the project run `python -m pip show flowguard`. Check its location
and origin. PyPI has an unrelated namesake. After approval use the [skill](SKILL.md) to install in
an external virtual environment if needed. Then run `python -m flowguard --version`.

The base installation reads Python, Prisma and SQL. The `languages` extra adds JavaScript and TypeScript.
A missing required reader stops `check --static` with exit 2 and gives a map error in pytest. Choose the
appropriate install or explicitly exclude files that the project never intended to check.

Unsupported readers and observations remain explicit.

## Setup write inventory

Run `python -m flowguard show AGENTS.md` to preview instruction changes and setup paths. Include the
directories, ledger, caches and resolved link targets below in the plan. Inspect `[tool.flowguard]` in
`pyproject.toml`, especially `intent`. Review any external destinations. After approval, run
`python -m flowguard init` as needed, and `python -m flowguard ledger init` only if missing. Show
`git status --short` and `git diff`, listing new files and ignored caches separately. Without Git, list the
changes. To undo setup, revert its changes and remove a dedicated install.

| Operation | Files and effects |
| --- | --- |
| `init` instructions | Writes the shared rules block in root `AGENTS.md` and generates the [owner region](#owner-rules-and-open-items) there. Updates an existing FlowGuard rules block in a regular root `CLAUDE.md`. Never creates that file or adds a block to it. |
| `init` Python tests | Can write `pyproject.toml`, `conftest.py`, `.flowguard/pytest-enabled`, `tests/test_flowguard_intent.py` and a missing `.flowguard/ci.yml`. Creates `.flowguard/`, `tests/` and the intent folder (default `tests/intent`) as needed. Keeps existing CI fragments. A migration may remove an old registration from `tests/conftest.py` or active pytest settings and delete a generated file containing only that registration. |
| `init` npm tests | Can write `flowguard.static.test.mjs` for Vitest or `flowguard.static.test.js` for Jest, change a test script in `package.json` and record the interpreter in `.flowguard/cache/python`. For Vitest it can write `flowguard.vitest.mjs`, update a Vitest/Vite config or add `vitest.config.mjs`. Review printed manual steps for unsupported configs. |
| `ledger init` | Writes `.flowguard/ledger.toml` and `.flowguard/cache/ledger-init.json`. It can build the map. Run before editing the code. Commit the ledger. A project with its own equivalent handler list should keep one list. |
| `docs` | Rewrites [generated Markdown regions](#documents-generated-files-and-data-files) and refreshes or removes the owner region in an existing `AGENTS.md`. Check the whole diff. It can update several documents. |
| Setup reports and checks | The initial baseline report, ledger, task start, lookups and test runs can create or update `.flowguard/cache/`, its `.gitignore`, `map.sqlite`, `task.sqlite` and SQLite journals or temporary files. The cache also holds records of checks, observations and `check-output.txt` for pytest batches. |

`init` refuses setup writes through links or outside the project, including creation of an external intent
folder. Keep the cache local for setup. `docs` protects `AGENTS.md` and skips vendor instruction files.
It can write the in-project target of an ordinary Markdown file link after checking the path. Inspect
other commands' configured destinations separately.

An agent must read `AGENTS.md` to receive its instructions. If `CLAUDE.md`, `.claude/CLAUDE.md` or
`CLAUDE.local.md` exists, look for an advisory about importing the shared file. Check the project's import
of `@AGENTS.md` before relying on it. FlowGuard does not add the import.

### Copy and cache boundaries

For a first assessment, use the [skill](SKILL.md) commands on a disposable copy outside the project.
Copy regular source, settings and test files. Omit private data, dependencies, caches, links, junctions and
`.git`, including worktree pointers. Clear inherited `FLOWGUARD_LINES` and Git directory or index overrides.
Keep configured paths and outputs inside the copy. Run `ledger init` there only if missing, then
`check --static --all`. Inspect the findings and delete the copy.

Setup needs no service, background process, hook or global setting. Git may refresh index metadata.
The pytest loader can write checked-hash bytecode and remove old pytest assertion-rewrite bytecode
even when bytecode writes are disabled. Check `PYTHONPYCACHEPREFIX`, interpreter and test cache paths.
Python, plugins and tests can write data or temporary files independently.

Use one cache per worktree. Ordinary cache writes may follow an existing link. FlowGuard manages its
`.gitignore` and leaves Git's `info/exclude` alone. `python -m flowguard show --last --full` lists
cache sizes. `new-task` may compact the map when over a quarter of its pages are unused.

`[tool.flowguard] exclude` takes globs from the project root. Excluded files stay out of the map and change
set. Newly excluding a file can remove a `same`, `together` or `writers` agreement from the baseline and
produce `loosened`. A baseline setting that cannot be read can leave its comparison unverified. Invalid
current settings report the file and cause. `screen_lines` controls compact `show` output.

## When to record a decision

Keep a one-place fix covered by an ordinary regression test. Do not model the development task.
When observed behaviour looks wrong and the expected answer is uncertain, record the question in
`.flowguard/known.toml` with `act = "ask"`. Avoid a test that locks in a suspected bug.

- For a continuing requirement, [store its source](#sources-and-fallback-reasons) and
  [link the rule](#owner-rules-and-open-items) where it applies.
- Consolidate copies that can share one implementation. For copies that must remain separate and agree,
  mark each with the [same name](#agreement-comments) in the same change.
- For an independently known answer, write a test or an [executable rule](#intent-rules-and-real-context).
  A test should exercise the actual UI, data store, transaction, I/O or installed package when it matters.
  A source map or a finite rule cannot establish concurrency or consistency between stores.

## Executable two-copy example

In a disposable Python project, put this sentence in `policy.txt`.

```text
At most three days.
```

Declare the document in `pyproject.toml`. A new document supplies provisional evidence.

```toml
[tool.flowguard]
authority_docs = ["policy.txt"]
```

In `orders.py`, mark both functions with one name. The `ref` mark identifies the reference copy.

```python
# flowguard: same ACCEPT ref(days: day) -> allowed: bool
def accept(days: int) -> bool:
    return days <= 3

# flowguard: same ACCEPT(days: day) -> allowed: bool
def preview_accept(days: int) -> bool:
    return days <= 3
```

In `tests/intent/window.py`, express the requirement independently. The rule never calls either copy.

```python
from flowguard.intent import rule, row

@rule("WINDOW", decides="acceptance window", fields={"days": int},
      source='doc policy.txt "At most three days."', anchor="ACCEPT")
def WINDOW(days):
    return days <= 3

WINDOW.rows(row(days=4, expect=False, why="the fourth day was incorrectly accepted"))
```

Run `python -m flowguard init`, then `python -m flowguard check`. Change only `preview_accept` to
`return days <= 4` and repeat the check. `WINDOW` now catches the fourth day. If both copies accepted four
days, they would agree on the wrong answer. Keep an independent expected value even when one copy is `ref`.
Use `python -m flowguard show WINDOW` for the rule and `python -m flowguard show ACCEPT` for the group.

## Agreement comments

Place a comment above the declaration. Use `#` in Python and `//` in TS/JS. These are source comments.
The application needs no FlowGuard import.

| Comment | What it says |
| --- | --- |
| `flowguard: same NAME` | Compare copies of one decision. You can also mark a single module-level name assigned a literal. |
| `flowguard: same NAME ref` | Compare against this reference. Use at most one per name. |
| `flowguard: rule ID` | This function follows a decision in `.flowguard/rules.toml`. [Read the source](#owner-rules-and-open-items) before changing it. |
| `flowguard: writers A f,g` | Only these functions may write A, including recognized changes in place. |
| `flowguard: together A B,C` | An operation that writes A must also write B and C. |
| `flowguard: together A B on=update` | Limit the check to updates. `on=create` limits it to creation. |
| `flowguard: together A B=value` | Require a particular partner value. Boolean and null spellings can use either language. |
| `flowguard: together A B except=path:function(reason)` | Document an owner-approved exception. Adding it loosens the agreement. |
| `flowguard: states Order.status = open \| returned` | Check statically readable writes against this set. |

Bare writer names refer to this file. Use `src/store.py:reserve` or `src/store.ts:service.reserve`
for another file. Changes in place include indexed updates, deletions and recognized collection calls
such as `append` and `push`. A class-body default declares a field. Check the resolved receiver,
especially if classes share a field name.

`together` is directional. A partner written only in one branch can leave another branch without it.
FlowGuard follows recognizable conditions and class writes in Python and TS/JS. Unrelated conditions
can leave the pair `not checked in this run`. `show Model.field` identifies missing partners.
Test conditional relations such as whether two columns both become null when an account closes.

### What copy comparisons cover

Give different policies different names. A Boolean check and a list projection answer different questions.
A Python mark can infer parameters or declare them as in the example. Map different local names explicitly
with `same ACCEPT(days=overdue_days)`. Python matches by name. TS/JS uses `same ACCEPT ref` or `same ACCEPT`
without parameters on the comment. Argument positions must have matching names. Use `-> result[0]` or
`-> result.ok` to compare a projection. `-> allowed: bool` declares an output.

- A missing target, conflicting roles, types or units, or two references need correction. Static checks can
  catch incompatible declarations. An unannotated Python mismatch can surface on execution. A mismatch
  present at task start can be `before` if files (including Git renames), functions, parameter names and
  mappings still identify the copies. A newly bound rule cannot rely on that history.
- Static checks compare readable marked literals. For functions, ordinary tests supply real inputs.
  The recorder keeps up to **20 distinct inputs per function** in its process. Calls after that limit still
  run in the application but may escape comparison. Unsupported arguments do not use a slot.
- FlowGuard replays eligible source in an isolated environment. For one group it samples up to **64 inputs**
  from recorded calls and variations on top-level numeric arguments. It tries zero, numeric literals it can
  read from the copies and neighbours one unit away, within that budget. It can reserve up to half the
  sample for numbers. Check `show --last` for omitted inputs. Python `check` can also use examples derived
  from the copies' own decision boundaries.
- This sampler leaves string lengths and nested numbers unchanged. In Python,
  a limit imported from another module is not varied just because replay can read it. A computed threshold can go
  unseen. Test just below, at and above each meaningful limit. `show NAME` gives the input limits for a group.
- Non-JSON arguments such as application objects can leave calls unrecorded. In some groups the receipt
  counts those calls under `compared, unchanged` for the supported sample. That count leaves the other
  calls unverified. Test non-JSON data, external state and asynchronous effects directly.
- For each comparable input, a new disagreement is red. A pair already differing at task start can be
  `before`. An unavailable baseline answer can leave the pair `not compared`. Without a reference, use
  the requirement to decide which result is right. Agreement says nothing about an untried input.

An unmarked function with a similar body and the same name can trigger a structural `copies:NAME` finding.
Inspect the first difference, signatures and callers. `show NAME` can also list `similar code elsewhere`
when names differ. Structural similarity alone proves neither shared intent nor a result. Mark the copies
that must agree.

## Intent rules and real context

A rule has an ID, a `decides` key, typed `fields`, a source and an independent predicate. Use the same key
for rules that answer the same question. Overlapping answers must agree. Returning `None` leaves a case
undecided. `show RULE` lists undecided classes. Cover required cases in ordinary tests.

- Use literal `row` inputs with `expect` and `why`. Preserve genuine regressions. `retired=` explains why
  an old case no longer applies. `Refused(ValueError, contains="...")` expects the program itself to raise.
  A tool error cannot satisfy it.
- Rows are compared by rule ID and input values. Reformatting or reordering rows is quiet. An added row
  is `recorded`. Removing a row or changing its `expect` or `why` produces `loosened` even if tests pass.
  Preserve the owner's decision unless newer words replace it. An unreadable comparison can be unverified.
- For a Python `anchor="NAME"`, FlowGuard can run the function on rule rows and representative cases.
  It can enumerate booleans and closed enums, and partition supported numeric, date and duration inputs.
  Unknown domains stay unverified.
- The decorator's `fields` dictionary defines the schema. A separate source comment clause such as
  `fields days=order["days"]` exposes a missing input from a recorded call. Expressions run in the closed
  environment. A value that needs a live database may be unavailable.
- `calibrated_by=tests/test_store.py::test_available` on a Python `same` comment names an ordinary test,
  including its parameter ID where needed. FlowGuard uses the context of the real call without rerunning
  that test. A missing or ambiguous link needs inspection. Keep assertions, fixtures and cleanup in the test.
  With no exact link, `show path.py::test_name` lists declared cases. Names prove no outcome. Check each full ID and its assertions.

### TypeScript and JavaScript

The **Vitest adapter** checks a rule bound to a TS/JS `same` function only on real synchronous calls from
the project's tests, up to 20 distinct inputs per function. It needs JSON inputs and JSON or `undefined`
returns. A direct `undefined` return, including falling off the end, differs from `null`, the string
`"undefined"` and a missing observation. An `undefined` argument or nested value remains unsupported.
Copy replay cannot supply a rule with a missing real call. Include each important boundary in the tests.

Use ESM Vitest with the adapter for supported module functions and members of module-level `const`
objects. Jest provides static checks. Class methods, promise results and calls the tests never made need
separate verification. Pytest names the TS/JS binding under `not checked in this run` and points to
Vitest or a manual check. Run the package tests and read their own report.

<a id="existing-frozen-capabilities"></a>

### Existing flows

Use `flow`, `Node`, `Read` and `Relation` for a small finite model when an existing scenario needs several
real observations. Bind each event to its source and invocation. An attempted call cannot prove a completed
effect. Keep separate invocations separate. A Flow checks its declared model and observed paths. An
unobserved edge or ambiguous reading remains unverified. Use ordinary tests for the routes you need.

## Owner rules and open items

### Put a decision where it applies

Each `.flowguard/rules.toml` entry needs one line of `text` and a `source` quoting archived words, a
selected option or an authorized document exactly. Keep summaries distinct from the quotation.
For example, given an existing R1 containing these words, write the following entry.

```toml
[rule.late-fee]
text = "Each late day after the third costs 2."
source = 'R1 "Late days after the third cost 2 each."'
```

- **For code**, place `# flowguard: rule late-fee` or `// flowguard: rule late-fee` directly above each
  smallest function carrying the decision. Add a pointer when a new function takes on the decision.
  A production pointer links code to words. A test pointer gives a name to look up. Neither executes a rule.
  Only known entries take a `sites` key. An intent rule can cite `source='rule.late-fee'`.
- **For every task**, add `every_task = true` only when everyone must follow the rule on every task.
  Otherwise omit the key. `init` generates an owner region in `AGENTS.md` between
  `<!-- flowguard:owner-start -->` and `<!-- flowguard:owner-end -->`, initially before the shared rules.
  Edit the catalog and run `python -m flowguard docs` to refresh it. Removing the last such rule clears
  the region on refresh. Drift appears in the brief, as `impact` on a relevant edit or `before` in a full review.
- In a shared repository, only mark a personal preference `every_task` if the owner approves it for
  everyone. Check who can read the quotations. Upgrade the project and CI before using 8.0 inputs.

Open `python -m flowguard show late-fee` or `python -m flowguard show rule.late-fee`. Use the qualified
form for a name collision. `python -m flowguard show rules --full` lists the catalog and open items.
`(quote found in R1)` establishes a text match. `no direct intent citation found (ordinary tests may still cover it)`
leaves ordinary test coverage open. Check the citing tests' latest results and rerun stale checks.

A new rule without a location prompts you to place it. `recorded` names new locations and extensions
to every task. Removing a location, changing the source or narrowing the scope produces `loosened`.
A new pointer to a missing rule is red. A governed edit can show `impact` with the quote or a lookup.
`1 of 2 places` counts affected sites. A broken source needs checking. For an intentional departure,
confirm the decision with the owner before changing either code or rule. A verified quote cannot establish
whether the owner still wants it or whether an agent followed it.

### Keep open questions visible

Record an unresolved conflict in `.flowguard/known.toml`.

```toml
[known.fee-copies]
sites   = ["fees.py:late_fee", "fees.py:preview_fee"]
why     = "The preview charges 3 per late day, the invoice 2"
act     = "ask"
ask     = "Which daily late fee is right, 2 or 3?"
finding = "same:FEE"
```

`sites`, `why` and `act` are required. Use repository-relative `path:symbol` for a function,
`object.method`, constant, `Model.field`, SQL table or column, or a Markdown path alone.
Optional `source` follows the catalog quotation rules. `fix` can describe the correction for `show`.
An optional `finding` identifies what FlowGuard can recheck.

| `act` | When to use it |
| --- | --- |
| `ask` | Only the owner can decide. Write the question in `ask`. Add `asked = "YYYY-MM-DD"` once asked. |
| `fix` | A known error to fix when a site changes. Report that fix. |
| `leave` | The difference is intentional. It stays visible. |
| `ignore` | An automatic structure finding is a false alarm. A matching finding leaves the open count. |
| `reviewed` | A specific historical structure finding was reviewed against its full set of members. Record evidence with `known add`. |

Use `python -m flowguard check --static --all` and inspect the finding in `show --last`.
`python -m flowguard known add FINDING --act leave --why TEXT` can gather locations for the same
finding from several saved runs. Review the locations or specify `--site path:symbol`. For a matter with no finding use
`known add - --act ask` with `--site`, `--why` and `--ask`.
For a supported historical group use `--act reviewed --why TEXT --evidence TEXT`. FlowGuard records
the timestamp and fingerprint. When membership or source changes, a review can expire. Inspect the
current group and repeat the command only after reviewing it again.

`show known.fee-copies` compares the code with the Git commit that recorded the question. If both were
committed together, that commit is the starting point. A changed site can make the question stale.
Shallow history or an uncommitted entry can prevent comparison. The brief can flag a change.
`check --static --all` includes aged questions and unavailable comparisons. Age alone never fails a run.

Adding an `ask` entry is quiet. Changing only the asked date is quiet too.
Removing an `ask` entry always produces `loosened`. A removed non-question entry naming a finding
can produce `resolved` if the run checked the finding and found it absent. Once the owner decides,
store the answer, update the continuing rule and remove the open item.

## Sources and fallback reasons

### Preserve the words and the choice

Store the owner's own message once, byte for byte, with `python -m flowguard req add - --id R1` or
`python -m flowguard req add FILE --id R1`. Use UTF-8 (with or without a byte order mark)
or UTF-16 with a byte order mark. Check authorship before writing. Headings, table rows or several code spans can
prompt a reminder. Formatting cannot identify the author. A short reply may need its options recorded.

When the owner chooses from options you offered, keep both parts in one record. For example, with a typed
answer of `A` and the exact offer in `options.md`, run
`python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`.

- The reply file holds the answer as it reached you. For a selection made without typing, add `--selected`
  and store the response the interface returned for the pick.
- The offer file holds the exact question and options as shown. Repeat `--picked` for multiple selections.
  Each whole option must occur exactly once after line-ending normalization. Reused IDs, invalid text
  and incomplete choices are refused.
- `.flowguard/requests/R2.md` holds the reply. `.flowguard/requests/offers/R2.md` holds the offer.
  The JSON record identifies the pick and whether the reply was typed or selected. Never edit the archive.
  Inspect `python -m flowguard show R2` before citing it.
- Cite `R2 picked "Keep one version"` for words in the chosen option. The owner chose it and the agent
  wrote it. `R2 "A"` requires a typed reply containing those words. FlowGuard checks the quotation.
  You remain responsible for interpreting the answer.
- Use `show R1 --full` for direct replacements and citations. Use
  `python -m flowguard req add - --id R3 --supersedes R1` with a fresh ID for a whole replacement only.
  If the new terms affect future orders, preserve the earlier citation for existing orders.
  A retired replacement cannot authorize an edit. Only the owner can settle conflicting decisions.

### Fallback ledger

`.flowguard/ledger.toml` lists Python, JS and TS handlers that can end without raising on at least
one branch. `python -m flowguard ledger check` checks the records.
A passing ledger confirms the documented reasons and source text. To verify handler behavior, exercise it with a test.
Ordinary if defaults and Promise.allSettled rejected branches are outside that scope.
Simulate a failure and assert both the caller's result and the stored state.

- For a new allowed handler, use the suggested `file:function:caught` entry. Match `count` to the code.
  Give a `reason` of at least eight words naming the trigger, caller result, stored-data effect and why the
  fallback may stay. In `rule = { file = "...", text = "..." }` quote the supporting sentence exactly.
  A new, missing or vanished handler or changed count can fail the run.
- Named `contextlib.suppress(T)` counts like a silent `except T`. Broad catches or suppressors cannot
  normally be registered. Preserve visible errors and catch specific types. `<module>` covers top-level code.
  JS/TS uses `NAME.prop` for a function property of a module-level `const` object and `Class.f` for a field.
  Shorthand methods can share a key when their short names match.
- Legacy counts cannot exceed either available limit. Check the initial committed ledger (the init
  receipt before that commit) and the task baseline. Dropping from three to one does not allow two later.
  A legacy review adds `reviewed` with at least eight words explaining why it may stay. It remains legacy.
  A moved broad handler may require a narrower catch.
- `ledger check` summarizes handler reach. `show --last` lists `reached`, `not reached` and `unobserved`
  separately. Python needs a complete observation on 3.12 or later. On 3.11 it cannot collect this evidence.
  Vitest reports observed tests by package. Check excluded tests, changed files and the observation's commit.
  Only the active test thread counts. Subprocesses are outside the observation. A partial run can leave
  an earlier observation in place. Rerun the full suite after a ledger change. Run conflicting tracing
  tools separately. Entering a handler cannot establish that the test checked its effect.

## Delegated work

An AI handoff keeps its author even when forwarded by the owner. Archive only the owner's own contribution.
Pass the record ID or exact quotation to delegates and label added instructions separately. If the owner
identifies an archived passage as someone else's words, `python -m flowguard req retire R1 --not-owner`
preserves the original bytes and adds a retirement record.

Use one Git worktree per editing agent. For example, run `git worktree add ../task-b` and start the task
there. Agents sharing a tree share the baseline, cache and uncommitted changes. Each agent should pass
the actual closing block and any open question to the coordinator. Check the combined change again.

## Documents, generated files and data files

Choose the form that fits the text.

- **Current reference.** List candidate files for the owner. With approval put `<!-- flowguard: reference -->`
  on line one of each selected file. Leave history and examples alone. A pipe table can pair `Field` with
  `Range`, `Values` or `ON DELETE`. A line like “`bins.fill_rate` range 0–2” also works. Checks compare
  explicit declarations, including SQL bounds, Prisma relations and exported TypeScript values. Broken
  relative links, missing project paths or declarations removed this task can also appear. The brief
  counts clues. Read them in `show guide.md` or `check --static --all`. These checks never turn red
  or print daily findings. Confirm the decision with the owner before changing code to fit a document.
  Correct stale text when the code is intended. Check live data separately.
- **Handwritten text.** Put `<!-- flowguard: about path:symbol -->` above it. A file or folder also works.
  Stack markers for one passage. It runs to the next marker or heading, or covers a heading's section
  when the heading follows immediately. A site edit alone can produce `impact`, including through a
  current resolved call to a module. A new marker naming nothing is red. A lost target prompts review.
- **Generated list.** Put `<!-- flowguard: generate functions orders.py -->` above the list and
  `<!-- flowguard: end -->` below it. Other forms are `constants path` for JS/TS module literals,
  `fields Model` for Prisma fields and `values NAME` for declared sets. Run `python -m flowguard docs`.
  Keep hand notes outside. Stale lists give `impact`. New regions that cannot be generated are red.
- **Data and generated files.** Stack `about` markers in Markdown for a file and its reader or generator.
  Include source files and regeneration instructions. The map cannot infer runtime file access.
  Files outside the map trigger no such review.

## Inspecting a result

Read the test runner's own summary first. **Zero red findings can accompany a failed test or an incomplete
run.** The FlowGuard headline names the baseline and counts findings. When present, `tests:` follows the
headline. Check it for project failures, collection errors, a run ending early, no test body running or
FlowGuard's own failure. A run failing solely on an agreement can omit this line.

The ordinary block shows up to five complete `red` findings, taking the first of each family first.
A further `red: +N more` line counts omitted failures by family. Each `loosened` item keeps its own
full line and next step. Other kinds can be compact. `python -m flowguard show --last` restores details.

| Kind | How to respond |
| --- | --- |
| `red` | Correct a new violation, invalid input or failed check. Read the source before changing the code. For an internal error, inspect the traceback. |
| `changed` | A marked function or a rule's home gave a different answer on the shown input. Check the old and new values. Explain an intended change. |
| `loosened` | Review each exception, removed or narrowed agreement, revised rule source, changed row or known entry, and weaker handler or ledger protection. Report each one, even on a passing run. |
| `recorded` | Check new rules, locations, archived requests, rows and reviews against their sources. Report all items. |
| `known` | Read the existing decision or open question at the affected places. |
| `known fixed?` or `resolved` | Verify that the recorded finding is gone. A question still belongs to the owner. |
| `impact` | Inspect the related rule, field, reader, similar copy, handler or text. A changed set of writes can affect other callers. |
| `not compared` | Check incomplete evidence, missing readers, unsupported inputs, unchecked ledger files or edits during tests. |
| `not checked in this run` | Run the named tests or inspect the agreement. A subset may omit a rule or never call its edited target. |
| `before` | This issue predates the task. Leave unrelated historical code alone. |

`before: standing backlog` counts open historical structure issues and unreviewed legacy fallbacks in
production. It is nonblocking and can appear without source changes. It adds nothing to the headline
counts. Use `python -m flowguard check --static --all` for the grouped inventory, `show ID` for current
evidence and `show --last --full` for locations, reasons and test IDs.

### Pick the right run

- `python -m pytest` runs the configured suite with FlowGuard when enabled. For a comparison without
  the plugin use `python -m pytest -p no:flowguard.intent.plugin`. Tests importing FlowGuard still need
  it. `skip_policy` can turn skips or expected failures into failures. Run in one process, without
  pytest-xdist workers. Grey intent items appear as `U` or `UNVERIFIED`. Inspect each one.
- `python -m flowguard check` can select affected tests and intent items and reuse matching results.
  It can select no tests or expand the set. Inspect `show --last` for files and reasons.
  Computed pytest declarations remain unverified instead of being executed to obtain dependency facts.
  A source file that cannot be read or parsed keeps its original error as an unresolved dependency.
  Grouping a flat directory requires stock pytest and an exact match to the selected files.
  If that path set cannot be verified, pytest collects the original explicit files.
  Reuse requires matching evidence.
  If the cache evidence cannot be established, the ordinary check reads and reports the inputs it actually needs.
  Failure to read or save optional reuse data is reported separately from the verified findings.
- `python -m flowguard check --all` runs the full pytest route and lists all red findings. An unverified
  owner-backed rule or Flow can fail this check. A TS/JS handoff remains nonblocking when all Python
  checks including the source passed and every remaining item identifies its exact web function.
  This gives no evidence of a Vitest run.
- `check --static` checks source without running tests. `check --static --all` includes historical
  findings and recomputes static results. Use each project's own tests to verify runtime behaviour.
  A Vitest report missing its static result leaves map checks unverified.

### Read saved evidence

`show --last` orders records newest first. Check the version, baseline and selection. Full pytest
and `check` share a record. A newer partial pytest run or standalone static check has its own.
Vitest keeps separate package results. A start without a report can leave an earlier result on screen.
A 7.0 report without recorded test details cannot establish which tests ran.

The receipt distinguishes failed tests from red intent findings in the last complete collection.
A later subset can leave a failed test unselected. `show --last --full` includes available test names.
Inspect the assertions before relying on an observed call.
On Python 3.12+ and Vitest, look here for edited functions no observed test entered. Unobserved files or
unavailable counts cannot establish zero calls. Only agreements receive result comparisons.

For a changed mapping or list of mappings, inspect the differing keys and full values. A call that no
longer fits the baseline parameters is `not compared`. In Vitest, inspect `show --last` for isolated
execution errors. A timeout is reported separately from a failure. Code throwing an error with its own
`ERR_SCRIPT_EXECUTION_TIMEOUT` code can look like a timeout.

### Find code and its decisions

`show NAME`, `show PATH` and `show path:symbol` bring together the relevant known entries, documents,
rules, agreements and recent findings. A site copied from `show known.ID` opens its symbol. Add `--full`
for omitted items. A shared word alone is a search lead.
Before editing a cited file, use `show PATH --full` for the ledger passages and handlers that name it.
A citation can outlive the words. Run `ledger check` after editing.

- A function view lists its signature, writes and resolved callers. A file or function can also show rules
  and known sites one resolved call away in either direction. Look in `show` and `--all` for changes
  to calls. Other impacts, including reader changes, can appear in the ordinary block.
- `show Model.field` and `show table.column` follow Prisma mappings. Review declarations, SQL column
  changes, readers, writers and possible partners. A SQL file creating a table can describe it even
  outside a migration folder. SQL assembled at runtime can escape the reader.
- `show Class.field` follows recognizable Python receivers such as `self`, `cls` and typed names.
  Untyped access can go unseen. A field no longer written can still list task-start reads and writes.
  A helper gets credit for a moved write only when the relevant call and write paths can be established.
- `show CONSTANT`, `show EnumName` and `show LABELS_TABLE` expose recognized literal declarations, enum
  members and label tables. Numeric schema bounds and name-only matches can be useful leads. Inspect
  custom refinements, computed constants and dynamic dispatch in the source.
- A Markdown path shows its markers and generated regions. A path outside the map can have no facts.

A function's `show` view lists resolved value references after its callers. Python calls with a function as an
argument keep their existing `calls` edges. Python container members, assignment values, returns and yields can
produce `refers` edges. JavaScript and TypeScript function arguments and literal members also produce `refers`.
These references keep their source locations and stay outside call counts, call trees and impact selection.
The view lists up to five source locations and `show NAME --full` lists all of them.

## Feedback and new releases

FlowGuard never updates itself. Follow the project's version policy or the owner's decision. Read the
[release notes](https://github.com/liuyingxuvka/FlowGuard/releases), the matching CHANGELOG entry and
`docs/upgrade-8.0.md` in the source checkout. Install the skill separately. From the matching tag, run `python scripts/install_skill.py --target PATH_TO_SKILLS --check`. Use the parent of the installed `flowguard` skill. A hosted copy may have a separate maintainer.

**8.x preserves CLI commands and options, exit codes, the skill ID, public SDK names and the meaning of 8.0 saved inputs including `[tool.flowguard]` keys.** Wording and caches may change. A nonblocking notice in an 8.x minor precedes any removal in 9.0.

Covered inputs include rule and known catalogs, ledger entries, intent declarations and rows, original data,
owner archives, agreement comments and document markers. Public integrations include
`flowguard.structure.build` with `roots` and `store_path`, `MapHandle` queries (`nodes`, `functions`, `tests`,
`calls`, `imports`, `assignments` and `handlers` with their keywords and row keys),
`flowguard.structure.query.handler_outcome`, the pytest plugin entry and the generated intent test.

With the project owner's permission, report a misleading finding, missed problem or other difficulty
using the [feedback template](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md).
Reproduce it in a small project built from scratch and copy the resulting lines exactly. Omit private code,
names, paths, project data, owner words and credentials.
