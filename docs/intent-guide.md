# Intent guide

Use [the local skill reference](../.agents/skills/flowguard/reference.md) for installation, the write inventory
and the executable two-copy example. The skill installer copies that example alongside SKILL.md.

Use this guide to interpret results and the limits of the evidence.

- [Start a task](#start-a-task) and [read the closing block](#read-the-closing-block).
- [Look up code and decisions](#look-up-code-and-decisions) or
  [review historical findings](#review-historical-findings).
- [Record a decision](#when-to-record-a-decision), [supply real inputs](#where-rule-fields-come-from) and
  [check fallbacks](#fallback-ledger).
- [Compare copies and writes](#owners-and-copies), [check documentation](#documents-tied-to-code) or
  [inspect source without tests](#map-checks-without-tests-and-structure-problems).
- [Run pytest](#running-and-splitting-pytest), [use Vitest](#vitest-execution),
  [query the map](#generated-source-queries) or
  [connect existing Flow models](#use-hierarchy-only-when-it-removes-repetition).

## Start a task

Send the UTF-8 task verbatim on standard input to `python -m flowguard new-task -`. Never interpolate it into a
shell command. For a small tweak, awkward quoting or 7.0, use `python -m flowguard new-task` instead.
Either way, read the brief before editing. Upgrade a 7.0 pin before refreshing project instructions.

The task words order existing rule slots in this brief only. FlowGuard does not archive the task. A rule marked
`may apply` shares words with the task or the cited excerpt. A paraphrase can miss it. Look up the exact
decision with `show rules` or `show path:symbol` before making a consequential edit.

Run ordinary tests and read the final block. If a pipeline truncates output, use
`python -m flowguard show --last` and check the run identity.
A pipeline consumer that closes standard output can stop the CLI quietly. Internal pipe failures still need reporting.
If there are no tests, run `python -m flowguard check --static` and report the untested
behaviour. Only the owner can loosen an agreement. Include every `loosened` and `recorded:` item in the handoff.

<a id="historical-backlog"></a>

## Review historical findings

In pytest, Vitest, `check` and `check --static`, `before: standing backlog` counts open historical structure issues
and unreviewed production legacy fallbacks. This includes a historically unowned field with several writers.
The count covers the current inventory, including old findings named elsewhere in the block. The backlog does not
contribute to the headline counts or the exit status. A clean project has no backlog line. Leave unrelated findings
for a cleanup the owner requests.

The ordinary closing block shows up to five failures in full and prints every loosening.
Other finding kinds keep a compact line, generally up to 200 characters apart from paths.
It names verification gaps, including unverified agreements, unchecked ledger files and the agreements
`not checked in this run`. Open `python -m flowguard show --last` for the full findings, including every red.

Use `python -m flowguard check --static --all` for the grouped health checklist. It puts the fields with the
most writer files first and groups legacy handlers by how they handle errors. The checklist names each finding
once and keeps all source locations and reasons in `python -m flowguard show --last --full`.
`python -m flowguard show ID` reads the current evidence for a structural or legacy checklist ID such as
`writers:Job.status` or `ledger:legacy:src/importer.py:read_amount:ValueError`, even before a run is saved.
Reviewing a legacy handler still uses its `reviewed` field in `.flowguard/ledger.toml` and `ledger check`.

The first `init` previews existing structure and high-risk exception sites. If an optional reader is missing,
setup prints why the baseline preview is unavailable. `ledger init` records existing fallback handlers and shows
representative production sites. `new-task` includes historical examples and the unreviewed ledger count in its
brief. Old findings recorded at the baseline are nonblocking. New violations still fail.

For a historical structure finding you have checked and decided to keep,
record the reason and the evidence you inspected.

```bash
python -m flowguard known add copies:total --act reviewed --why "Two price ranges" --evidence "Checked both exports against the published prices"
python -m flowguard show copies:total
```

FlowGuard verifies the complete group against the task baseline and stores the
review, timestamp, and proof in `.flowguard/known.toml`. While that proof still
matches, the finding leaves the open count without a `loosened` line. If its
members or their source change, the still-present finding returns to the count.
Inspect the current evidence and repeat `known add` to refresh an expired review.
This applies where the static check can prove every member. New violations and
the existing `ask`, `fix`, `ignore`, and `leave` decisions retain their behavior.

The static map records literal values only where their source syntax and numeric representation can be read reliably.
An unsupported value can still supply its source location.

## Read the closing block

Look at the runner's own summary first. **A project test can fail with zero red agreements.** Pytest with the
plugin prints one block after its summary, including with `-q` and `--no-summary`. The headline identifies the
[baseline](#baselines-and-worktrees), counts findings and includes FlowGuard's own seconds. An early stop can
identify an interrupt, collection error, `-x`, `--maxfail`, `pytest.exit` or an internal error. Check how many
selected tests ran and the process exit code.

- The optional `tests:` line comes before findings. Look here for failures, collection errors, early
  termination, a run without ordinary test bodies or a FlowGuard error. Counts can distinguish selected,
  deselected, skipped and never-run tests. An agreement failure alone can leave this line out. A successful
  subset cannot establish the result of an unselected test.
- For `check`, a headline saying `no project tests run` is possible. The incremental selection can reuse results
  or have no intent items to run. `check --all` requests a full pytest run. Running a static check alone
  supplies no runtime evidence.
- When FlowGuard fails while finishing the session, pytest still prints its summary. A `red: session:`
  diagnostic names the error and location and the run fails. `show --last` retains the traceback when it could
  be saved. For native pytest internal errors, check the original traceback and exit status. A failing project
  hook is a separate cause.
- If the source disappears, no longer parses or changes after import, a live comparison may be unavailable.
  Check `not compared` for the exact reason. A module executed by path through
  `importlib.util.spec_from_file_location` and registered in `sys.modules` can be detected but has no normal
  import hook. A normal import of the same file observes its own calls only. An unregistered path load or a call
  during test collection can escape the observer completely.

### Finding order and detail

Each further line is `kind: what -> step`. The ordinary block (pytest, Vitest, `check`, `check --static`)
shows up to five complete `red` lines. It picks the first finding from each family, then fills the remaining
places in the original order. If more remain, `red: +N more (N ledger, N same) -> python -m flowguard show --last`
counts the omitted findings by family. Each `loosened` item keeps its own full line and step.

The remaining lines follow the same order across runs.

1. `red`, `changed` and `loosened` identify broken agreements, changed results and decisions that reduce
   protection.
2. `recorded` names at most two new records. `known` revisits a previous decision. For an `ask` entry it
   includes the question. `known fixed?` and `resolved` identify findings that may have gone away. Check why
   before retiring a record.
3. `impact` points to code, tests or documents worth reading alongside the change.
4. `not compared` includes unverified agreements and unchecked ledger files. If Vitest lacks a map result, this
   line names that scope first. `not checked in this run` tells you which checks were outside this run.
5. `before` starts with the standing backlog, then lists relevant findings already present at the baseline.

A compact line joins whole items with ` | ` within 200 characters apart from paths. Look for
`+N more: python -m flowguard show --last` for omitted items or `... more: python -m flowguard show --last` for
one shortened item. An unverified agreement can shorten to `NAME (place) (unverified)`.

Read `known.fee-copies at fees.py:preview_fee (1 of 2 places)` as a count of touched sites out of all sites. For
an entry, the line lists its changed sites. When the change also touches the underlying finding, the list and
count come from the finding's own places. If none of the relevant places changed, the line lists all of them.

`check --all` expands each `red`, `before`, `known`, `known fixed?`, `resolved`, `changed`, `impact` and
`loosened` finding in full on its own line. It includes known entries even if no site changed. It keeps compact
`recorded` and `not checked in this run` lines and gives the `not compared` items.

### Unchecked agreements and incomplete observations

For a recurring warning, `python -m flowguard show FILE --full` shows saved gaps at that file.
Each reason and recorded test name belongs to the report shown. A location recorded by line number alone
does not identify a current function. Check each relevant input and assertion again if the code,
agreement, tests or evidence changed or you cannot establish what was checked.
A matching message says nothing about earlier manual review. Each scope keeps only its latest report.


- `not checked in this run` names an edited agreement that selected tests did not verify, including one they
  never reached. It adds nothing to the headline counts and cannot itself fail a run. In pytest, a completed run
  can identify an uncalled function if the hook was present whenever tests imported its module or if no test
  imported it. Vitest needs sufficient worker reports.
- A run that ends early, or has an unavailable recording hook, can leave calls unobservable. Read `not compared`
  and its reason. The skip policy can record failures for tests that never ran. This gives no evidence about the
  code those tests would have reached.
- If a project has its own Python `sys.settrace` callback at call entry, the marked body runs in
  the caller's direct frame. FlowGuard reports those calls as `not compared` and leaves tracing alone.
  Hooks replace a function's code temporarily. Projects that identify frames by a saved code object
  or depend on exact bytecode offsets should keep that function outside the hook.
- An edited `same` group with no recorded JSON inputs stays a counted `not compared` item. A copy with only
  unsupported calls can have its own item, leaving the remaining members on the group line. `show --last` gives
  each reason.
- `check --static` and partial runs name unverified agreements and the runner that can check them. A missing
  plugin or adapter can require manual verification. Test or inspect each named agreement and unchecked ledger
  file before handing over.
- Outside agreements, ordinary tests guard the result. An edit to a similar same-named function can still
  identify peers in `impact`. Renaming only local variables does not trigger that reminder. Look in `show NAME`
  and `--all` for impacts on calls. Reader, rule, document and ledger findings can still appear in the daily
  report.

### Saved results and selected tests

`python -m flowguard show --last` lists runs newest first with their full FlowGuard versions, selections,
findings, source text, steps, copy answers and counts of ignored findings. Check the runner, package, baseline
and whether a newer run started without reporting. An earlier result cannot verify an interrupted run.

- Full pytest and `check` share one record. A narrower pytest run and standalone `check --static` can remain
  beside it until the next full run. Full pytest covers configured `testpaths` or the root, usual `addopts`,
  every intent item and no early stop. Look for partial reasons such as `-k labels`.
- Pytest's outcome appears under its run header. Interpret collection, setup, call and teardown separately. A
  failed test stays visible until that test runs again successfully. A subset that omits it cannot clear it. The
  brief distinguishes prior failures, red items in the last complete intent collection and load errors found
  now. A complete collection drops obsolete items such as an earlier failed load or a previous binding.
- Vitest keeps records by package. A passing package cannot clear another's findings. A partial result can
  remain visible until its package's full run. A package without a current Vite or Vitest configuration is left
  out. The static test reports into that run. A start note without a report identifies an interrupted run above
  the earlier result.
- `show --last` keeps each finding, reason and location. With more than three reasons, the separate index
  shows only those shared across locations. Use `show --last --full` for the complete index.
- Use `show --last --full` for available test IDs, origins of unverified calls, handler reach and cache sizes. A
  7.0 receipt lacking test identities leaves them unknown. The record can identify tests that reached an
  agreement. Inspect their assertions before relying on a call.
- For edited functions outside agreements, Python 3.12+ and Vitest can list the functions that ran in no
  observed test. This information stays in the saved report. A missing count, unobserved module or child process
  cannot establish zero calls. A Python count belongs to the observing process.
- The receipt's `time:` line labels phases and the change size observed. An edited `event` is separate from a
  changed agreement function. A red verdict can fail the process while leaving individual tests' results intact.
  The project's `skip_policy` can turn skips or expected failures into failures. Pytest workers under
  pytest-xdist are refused.

### Field impacts and helper calls

For a function whose set of written fields changed, `impact` counts the other writers of the first field and
readers of that field or model. Trace what happened to each field the function used to write.

- `writes Job.? where it wrote status` means the function still writes the model, but the field list is hidden.
  A spread, a parameter or SQL without named columns may contain the field.
- `set_default's writes of Prefs.model moved to _apply, which it calls (model.py:7)` ties both sides of the edit
  to a resolved call. The line also names other resolved callers, for example
  `other callers of _apply: load, reset`. Inspect those callers for an unintended change in behaviour.
- `no longer writes` means the reader cannot establish that the field moved. Look for a helper named on that
  line or other changes such as `now deletes Job (jobs.ts:9)`. Deletion appears here when the function did not
  delete rows of that model at the baseline.

#### When two findings can share a line

The map must resolve the call through an import, a lexical binding or a link in the Python store. A matching
short name alone cannot establish the link. Both functions keep their lines if the call cannot be resolved.

The helper's own `now writes` line disappears only when the caller previously wrote every one of the helper's
new fields and the transfer accounts for the relevant writes the caller lost. `show --last` retains the full
detail, including the helper's change, the call and other callers. For TS/JS it includes the call's line. For
Python the map keeps the calling function.

The source must show that the caller reaches the call and the helper reaches the write on every path that the
reader recognizes. The reader checks the current function by name and line, at the assignment in Python or the
Prisma call in TS/JS. It leaves findings separate if it cannot place a site, including other languages and
unrecognized forms of writes.

- **Python** treats `if`, `elif`, `else`, `for`, `while`, `try`, `match`, `assert`, conditional expressions, the
  second operand of `and` or `or`, later operands of chained comparisons, comprehensions, lambdas and nested
  functions as possible gaps. A preceding statement that can return is another gap. A guard that raises does not
  by itself count as a possible return.
- **TS/JS** has similar gaps, including `switch`, ternaries, `&&`, `||`, `??`, optional calls or access, named
  inner functions, defaults in parameters or destructuring, and unfamiliar node kinds. A preceding return, break
  or continue in the block or a labelled block that breaks to its label can interrupt the path. An anonymous
  callback such as `prisma.$transaction(async (tx) => ...)` counts as reached only when the old write was inside
  at least as many callbacks.

A helper can still be useful when its call or write may be conditional. Read
`which it calls where FlowGuard did not see the call run every time` as uncertainty about the call. Read
`which writes them where FlowGuard did not see the writes run every time` as uncertainty about the writes.
`in a callback` flags increased callback depth. `them` means all fields on that line. A partial match names the
fields it concerns. An opaque spread alone identifies no field.

#### Python context managers

A `with` block can suppress an exception. This affects the path check both inside and after the block. Treat a
possible gap here as a prompt to read the context manager and the surrounding error handling.

- Possible suppression includes `contextlib.suppress` under any binding, a class whose `__exit__` may return
  true, a function with an exception handler that can finish without raising, and `contextlib.ExitStack()`.
- The reader is also cautious with library calls, attribute calls like `x.open(...)`, a project function that
  returns a context manager, or a call sharing only a name with a project definition.
- It trusts bare `open(...)` where the module has no alternative binding or star import. It can trust a resolved
  project class whose own `__exit__` never returns true or a project `@contextmanager` with no suppressing
  handler. The call's first name must have one module binding, and every production definition of that name must
  qualify.
- If the project has a suppressing class or holds a suppress object outside a `with`, a manager stored under a
  name can also make the path uncertain.

There are limits. Where no such class or object is visible, a name or attribute can hide a suppressing library
manager. An assignment such as `self.scope = ...` can replace a resolved project definition at runtime. The
reader assumes a decorator named `contextmanager` has the standard meaning.

#### How a long impact line shortens

When the line names a helper, the block tries to keep each clause within 200 characters in total. A move, the
helper clause, `now writes`, `no longer writes` and `writes M.? where` keep at least field counts.
`now deletes M (place)` stays whole.

1. Other callers shrink to a count and can then disappear along with the reader and writer counts. `...` signals
   missing detail.
2. Field lists shrink to counts, with the moved fields and helper's fields shortened last. The field in the next
   step keeps its name, as in `writes of Job.status and 1 more moved to _apply`.
3. If space permits, the line restores the callers count, other counts and finally callers' names. If no form
   fits, the line keeps the names and callers count, drops other counts and may exceed 200 characters.
   `show --last` keeps every name.

### Grey results, strict checks and CI

Grey is not a pass. A grey intent item has its own pytest outcome (`U` with `-q`, `UNVERIFIED` with `-v` and
`N unverified` in the summary). The exit status does not change by default. A direct TS/JS rule binding appears
under `not checked in this run` with the route to check it. Other grey items and comparisons that could not run
in isolation share one `not compared` line. See `show --last` for the reasons, such as a new external write, a
non-serializable result or an asynchronous call.

`check --all` fails a grey rule or Flow that quotes the owner's words. The step is
`restore observability so the rule is checked again` or the source's own step when a cited record is unreadable.
A TS/JS transfer is nonblocking only when every Python item passed, including the source, and each remaining
item identifies its exact web function. This does not establish that Vitest ran.

A Flow item (`NAME[flow]`) runs after the ordinary tests and other intent items. It uses their anchor events and
the contracts of its lower rules. A green Flow passes, a red one fails and unwalked declared edges keep it
unverified.

- With `--junitxml`, a grey item carries the testcase property `flowguard_outcome=unverified`. A red finding
  that belongs to no single test, such as an inconsistent copy, broken pair, source or ledger, appears as the
  failed testcase `flowguard::session`. Its message includes the headline and findings.
- Session verdicts need every test in one pytest process. With pytest-xdist workers (`-n 2`, `--dist` with
  `--tx`), the plugin stops with a usage error before tests run. The controller cannot read a worker's session
  findings. Run without `-n` or with `-n 0`.

`check --all` runs all intent items and ordinary tests in CI with live pytest output.

Use the full collection to verify all items. Keep selected tests and their anchors together. There is no
separate observation session or shard aggregator.

## Recorded calls and isolated Python replay

Use `# flowguard: same NAME` above each copy. Full comments can also specify units and result types.
[Agreement syntax](../.agents/skills/flowguard/reference.md#agreement-comments) gives the supported forms. An
obsolete spelling provides no binding. Follow its migration step. Deleting an agreement or replacing it with a
weaker one produces `loosened`.

### Recording limits

During the tests FlowGuard records, of every agreement function (one a `same NAME` mark names, and a rule's home
this change edits), the JSON arguments and result of its real calls: the first 20 distinct inputs per function
and process, after which the function is unwrapped and its later calls are neither recorded nor counted.
A call whose arguments are not JSON data is no distinct input: it never counts toward the 20 and never unwraps
the function, so a later JSON call is still recorded, and each such call is counted. When same-name copies agree
on every recorded input and their other calls only had such arguments, those calls get no `not compared` item,
and `show --last` counts them exactly under `compared, unchanged:`
(`DELIVERY_WINDOW: compared on 2 inputs: agree; 40 calls not recorded (non-JSON arguments)`). Where a copy's
recording stopped at 20 inputs, a later call the copies answer apart goes unseen: nothing says the copies agree
or reads a `known` entry for their disagreement as fixed, and their calls without JSON arguments keep their
`not compared` items (`argument value: object is not JSON data`).

An agreement function can change through its own body, a top-level binding it reads, a same-file helper it calls
at any depth or an imported constant. Tests keep their own fixtures, doubles and coverage. Replay runs after the
tests. The recorder rechecks the source and callable identities for each test. Observation can follow
`__wrapped__` links, including `lru_cache`. Observing an entry cannot by itself establish that its source
supports isolated replay.

### Source and bindings

When the file no longer holds the bytes FlowGuard's import finder loaded (another agent or a test saved it
during the run), or the text at the line where the function's code starts (its first decorator's) no longer
defines that function, the function keeps its own code in that test and is `not compared`
(`not compared: area (source of app/mod.py changed on disk after import) -> not a failure`; for a module another
loader read, `source of app/mod.py no longer holds area at line 5`).
After the tests the session compiles the function's source, with the source of the module-level Python helpers
it calls, under the file name `<flowguard-sealed>` into globals that hold only
`abs all any bool dict divmod enumerate filter float frozenset int isinstance len list map max min range repr reversed round set sorted str sum tuple zip`,
the built-in exceptions, `math`, `decimal.Decimal` and `datetime`'s `date`,
`datetime` and `timedelta`, whose `now`, `today` and `utcnow` refuse. A name it lacks makes the function
`not compared` with the name (`uses unavailable binding RATE`). Other top-level code (a class, an `if` block, a
constant computed by a call) takes away only the names it binds and the values it could change in place, a list,
dict, set or module: beside `@dataclass class Row: n: int = 0` every function keeps `int`, and beside
`PUBLIC = frozenset({FIT, "Other"})` it keeps `FIT`.
Code of the module itself that runs while it loads (a call of one of its functions or classes, one of its
decorators, a class made from one of its classes) takes away every such value: `REG = []` beside an appending
`@register` is `uses unavailable binding REG`, never `len([])`. A `__main__` block never runs on import.
Module-level constants are read from the source, never run: literals, arithmetic on literals and earlier
constants (`FACTOR = 10 ** DECIMALS`), and a literal constant imported from another module of the project
(`from X import NAME`, or `import X` and `X.NAME`, X found by the importing file's own import root, never an
installed package) when nothing in X's top level can change it.
The same source reader follows eligible module-level helpers imported from project files, using the baseline
file for baseline calls. It compiles each helper in fresh sealed globals for that replay. Project module
initialization and installed packages stay outside that boundary. The reason for an unavailable helper names its
source file. Cross-module cycles and rebound import names leave the call unavailable. The audit hook and the
watchdog stay around each sealed run.

### Baseline arguments and answers

The baseline uses its own source and, after a recognized move, the original path. Each argument goes to a
parameter of the same name. An extra parameter can be left out when it still has its constant default. For
example, changing `over(x)` to `over(x, strict=False)` still allows comparison on `over(3)`. Every required
baseline parameter needs a value.

Any other call is `not compared`
(`not compared: person_label (labels.py:1) (parameters differ from the baseline) -> not a failure`, and
`show --last` adds `was person_label(record), now person_label(kind, record)`), never a `changed` line of the
`TypeError` the old version raised for an input it was not written for; a parameter only renamed counts as
another one.
A difference on a recorded input is a `changed` line with the first differing input, the old and the new value
and how many inputs differ
(`changed: label (fees.py:15): (days=3) was 'on time', now 'late'; 1/2 inputs differ -> if you meant it, say so`).
A dict result, or a list of dicts as long as before, says which keys changed instead of its whole JSON, whose
middle the block's 200 characters would cut away:
`changed: labels (labels.py:1): (n=4) now adds status='open' (3 other keys equal); 3/3 inputs differ`,
with `removes KEY` and `changes KEY from 1 to 2`, nested keys as paths (`summary.total`, `rows[1].b`,
`[0].value` of a list), at most three keys named and the others counted
(`2 more keys differ`); keys are compared by their JSON, as the whole values are. `show --last` prints each
differing input once: the line's input on the line, with its full values under it
(`in full: was {...}, now {...}`), and every other input in the detail, with its keys and full values. The same
exception in both versions is `not compared`, never unchanged. Exact tuples and pathlib paths can be recorded
with JSON values. Tuples keep their type at replay and display.

Paths retain their flavour. A path and a pure path of the same flavour compare by Python's path equality. Lists
and tuples remain distinct. Observation of a decorated function does not guarantee replay of its decorator.
Methods, asynchronous functions, generators, non-literal defaults, dataclasses and subclasses of recorded types
may prevent comparison.

### Tests supplying actual context

A comparison is due only for a changed agreement function and for a name with two or more copies (a project in a
subfolder of its Git repository is compared like one at the top), so a lone unchanged `same` function whose
calls are not JSON is never listed. A `calibrated_by=tests/test_file.py::test_name` binding names one real
ordinary test, including a parameter ID when relevant: the call that test made in its ordinary run is the
context, the requested inputs are put in place and the source runs sealed.
A named test that did not run, or whose call is not JSON, leaves the item not compared; one that did not pass is
red. A `fields` rule can also compare calls observed in other tests. The mismatch details name the test that
made each call and identify whether it was the calibrated test. For example, a rule with
`fields={"category": str}` can return its required shipping label for `category == "shipping"` and return `None`
for other categories.
Those other calls do not have a rule result, so give a regression row a category where the rule decides. A
scenario is read from the anchor events of its test's one run, so only the input it ran with is compared.

## Look up code and decisions

Start with `python -m flowguard show NAME`. For a precise answer, copy a `path:symbol` from a previous finding.
For exploration, try `show "percent scale"`. Use `show NAME --full` to include omitted details.

### Which query to use

- **A decision.** Use `show rule.late-fee` for the owner's rule, `show known.fee-copies` for an open item and
  `show rules --full` for both catalogs with source status. Bare IDs work when unambiguous. A request ID like
  `R1` opens the record first. Use `show rule.R1` for a rule sharing that ID.
- **An executable rule or Flow.** `show RULE_ID` includes relevant entries for its anchors, the places a rule
  checks and the observed evidence. A Flow lists node and edge counts, missing paths and invalid paths. A rule's
  own line is omitted from related matches.
- **A function or class.** Use `show module:qual`, `show app/fees.py:late_fee` or `show object.method`. The last
  form ranks that object's method first. An exact name that identifies up to three functions, methods or classes
  opens their individual views. For a common name, use the file and full qualified symbol.
- **A field.** Try `show Job.state` or `show jobs.state` for declarations, agreements, reads and writes.
  `show state` also lists matching Prisma models. Use the qualified name to separate fields with the same
  spelling.
- **A path.** `show ./app/`, `show app/` and `show fees.py` address a folder or file relative to the project
  root. A module view connects callers, callees and their contracts. A Markdown path opens the text's markers
  and generated regions. A folder with no mapped source reports its Markdown count. A file outside both
  categories says so.
- **A test.** Follow an exact test link, including its parameter ID, to find relevant declarations. A named test
  link is a navigation aid. Read the run's evidence to establish that the test ran, then inspect its assertions
  to learn what it checked.
  When a Python test has no exact link, looking up its full test path without the parameter ID
  can list cases named in source comments. Follow the exact spelling shown for each case. This list
  does not establish that pytest collected the case or that other inputs have the same agreement.
  A link on the test function applies to its name. Check the assertion for the particular input separately.

### How to read the first lines

After the header and map notice, a code view puts decisions and their sources before details of the
implementation. Check the scope of each match.

1. **Known entries.** One line per matching entry uses the brief's order and wording. Even a shortened line
   keeps the lookup command. Ignored entries come last. A match can come from a site, the mapped symbol, its
   containing model or object, its map ID, its Prisma `table.column` spelling, or a named finding such as
   `same:FEE`. Site names match regardless of case. A match through a generic last component like `status` names
   the full site.
2. **Mentioned places.** A path can match a site or quoted document in the named file or folder. After direct
   matches, `why` or `ask` can identify a field by its model or mapped column, a constant declared outside tests
   or the exact path. These text matches use whole words with the case the source uses. A passing mention of
   `rate` cannot establish a reference to `RATE`.
3. **Documentation.** A `described by` line points to an `about` marker for the site, file or enclosing folder.
   A marker for a symbol must resolve exactly as it would in `check --static`. For instance,
   `fees.ts:service.calculate` can describe the method while `fees.ts:calculate` may name nothing. A generated
   `functions` or `constants` list describes names in its own rows. A `fields` region describes the model and
   its fields. Ambiguous names matching more than three functions, methods or constants may omit this context.
4. **Rules.** Look for the governing `rules.toml` entry, intent rules whose anchors or homes identify the code
   and the decisions they cite. Follow the quotation before editing. A file or function can also show catalog
   sites a single resolved call away, in both directions. Read `calls` and `called by` as navigation. Neither
   extends a rule to another function.
5. **Agreements.** Each relevant comment gives its place. A writer, a named `except=` function, the declaration
   under a mark, its file or folder, a trigger field and each partner can bring up an agreement. `Model.*`
   includes its mapped columns. A function matched by its last dotted part names its site. The agreement's own
   view avoids repeating the declaration. An already registered pair in either order drops out of partner
   suggestions.
6. **Last run.** Function and file views include up to five placed findings with their kinds. Use `--full` for
   more. The catalog already supplies the known entries and folder views omit these run lines. Fresh source
   facts and historical observations can disagree after an edit. Rerun the relevant tests.

A qualified site restricts function lookup to that file. `show src/a.ts:create` cannot silently substitute
`src/b.ts:create` when the first file only declares `service.create`. For a declared field or constant, a site
opens its ordinary symbol facts under the related entries.

A single missing name gives `not on the map`. A multiword search can still find relevant words in functions,
rules and known entries. Word-only matches follow a separate heading. For a recognized name these generally wait
for `--full`. `[tool.flowguard] screen_lines` controls compact output. The last line counts omitted lines,
including the word-match heading, without counting a visible last-run summary's hidden lines twice.

### Functions, methods and callers

- Read the ID and source location, signature, documentation when available and fields written here or in nested
  functions. Counts usually show three examples. `--full` reveals the rest.
- For a JS/TS object literal or class, the method list includes shorthand methods, arrow functions and function
  expressions in properties or class fields. `show service.label` opens one. A class expression
  `const Svc = class Store {}` uses `Store`.
- Resolved callers appear in groups for production code, test callers and module code. A module entry counts
  sites and gives their line range. `--full` lists each caller and its call lines. JS/TS resolves unique members
  of known objects, classes, imports and lexical `this`. The view marks `this` sites. A receiver with only a
  matching short method name, such as `rows.find(...)`, cannot supply a resolved call.
- A `matched by name only` line can show unresolved dotted calls, their spellings, locations and counts of
  possible namesakes. Its examples add no graph edges. Recognized JSX components appear under `rendered by` and
  stay outside call trees and operation checks.
- For Python methods the view distinguishes calling the method from reading it as an attribute. A property can
  have readers even when no function calls it. Properties with no recognized readers say which receiver types
  the search covered.
- A resolved value reference retains its source location. Python calls passing a function as an argument retain
  `calls` edges. Container members, assignments, returns and yields can produce `refers`. JS/TS function
  arguments and literal members can also produce `refers`. These references stay outside call counts, call trees
  and impact selection. Up to five locations appear before `--full`.

### Copy candidates and anchor evidence

- A function or anchor can end with decision-site candidates or a reason the search could not run. Decision
  sites are read in Python. A function with none may need the actual decision function bound. For an existing
  anchor the diagnostic omits that suggestion. A group in several unsupported languages names those languages
  together.
- `similar code elsewhere (structure only)` is a separate, on-demand lookup. For an unmarked production module
  function with enough distinct structural features it can point to another file's differently named function.
  It excludes tests, methods, registered copies and candidates already found by decision sites. It uses the map
  without executing either function. Decide from the requirement and tests whether these places should agree.
- An anchor view includes its parameters, relevant declarations and result distributions. A writers or together
  mark names its location because it marks no individual function. For marked fields, the view adds field facts,
  omitting writes the agreement already listed.
- A writers view distinguishes unauthorized writes, fixture writes and uncertain writes. Constructing a data
  object then passing it to an update counts as one recognized operation. A `fix:` line appears only for
  out-of-agreement writes and names the declared writers.
- The together view labels a violation `missing PARTNER` and gives the applicable `on=` limit in the fix. A
  creation outside an `on=update` contract is an ordinary write. An undecidable partner relationship cannot
  establish a miss.
- Historical results require observations. The `rules:` line identifies citing rules. A standalone `same`,
  `writers` or `together` agreement needs no model. Other anchors may say `not referenced by a current model`.

### Models, tables and fields

`show Job` or `show jobs` lists each Prisma schema that declares the model by name or mapped table, with the
table and field count. Each SQL description gives the table and column count. The summary counts write calls and
reads and the functions making them. Follow it with `show Job.state`.

1. **Names.** Prisma `@@map` and `@map` let `table.column` lead to the same facts as `Model.field`. A bare field
   or mapped column lists its declaring models. An unknown model can still suggest models that have the field. A
   misspelt field can suggest the nearest Prisma field, mapped name or SQL column by case-folded similarity of
   at least 0.75.
2. **Declarations.** Look for each distinct `declared` type and `column` type with its source locations. The map
   reads each SQL description as a file or a Prisma migrations folder. It follows CREATE, ADD, DROP, RENAME
   COLUMN, ALTER COLUMN and SQLite rebuilds such as `ALTER TABLE new_jobs RENAME TO jobs`. The final declaration
   wins. An upgrade script can supply the location of an added column even if another file created the table.
   Archived descriptions are left out.
3. **Bounds and values.** The view shows numeric SQL CHECK ranges, recognized Zod constraints and value sets.
   Enums from unused Prisma schemas are marked separately after sets that participate in checking writes. Ranges
   and CHECK sets come from `.sql` files, excluding comments. SQL built inside a runtime string such as
   `EXEC(N'ALTER TABLE ...')` does not supply these declarations. Check the actual database when its state
   matters.
4. **Structure.** A `structure:` line can count places and files writing a field without an agreement. Its
   suggested writers comment includes qualified functions such as `src/jobs.ts:service.update`. Review the list
   before adopting it. A finding with a known decision gives that entry's step. To record a historical finding,
   run `python -m flowguard check --static --all` first because `known add` reads the last report.
5. **Partners.** A `together candidate` line identifies writers missing a frequent partner. Later suggestions
   can refer back to an already listed group of writers. These are clues for choosing an agreement. They impose
   no requirement.

### Reading writes, readers and tests

- Writes are ordered by file and line, with unclear ones last. A test write can name the package script that
  runs its folder against real databases or services. Check scope before running an integration suite.
- Database reads include explicit Prisma selections, unresolved selections and SQL reads of the table. A Prisma
  selection passed in a parameter, spread, call result, factory or injected client can leave fields unresolved.
  The view lists the call once. Follow callers to work out which fields each selects.
- Python field reads follow `self`, `cls`, annotations, local names holding a typed value and fields with
  declared types. For example, `controller.settings.theme` can resolve to `Settings.theme` when the controller
  declares `settings: Settings`. An untyped `p = Pane()` followed by `p.title` can go unseen. Same-named fields
  on different classes remain distinct.
- `asdict(x)`, `astuple(x)` and `vars(x)` read the class's declared fields. `replace(x, f=...)` reads the fields
  it leaves alone. A method called through `self` counts as a call. Field impacts count recognized readers of
  Python fields, while database impacts can count readers of the whole model.
- If nothing writes the field now, compare the lines marked `at the task start`. The view adds lost writes and
  Python reads by function and kind, ignoring simple line moves. Current property reads appear once.
- Follow `caller of`, `test ... reaches a writer` and import lines. Direct test imports precede indirect ones.
  Check for exclusions by Vitest `test.include` or `test.exclude`, or pytest `testpaths`, `python_files` and
  `norecursedirs`. An import establishes a dependency. Read the test body for evidence of the asserted result.

### Reading Zod bounds

- `zod key` names the nearest enclosing schema object declared by `const NAME = z.object(...)`, a named property
  or a named `.extend(...)` result. Otherwise the view uses the containing declaration or an unnamed object.
  Identical bounds within an object appear once.
- Matching starts with the field name. Objects whose camel-case words contain the model's name as consecutive
  words appear first. The longest matching model wins without regard to case. For example,
  `bulkOrderCreateSchema` belongs to `BulkOrder` before `Order`. A separate heading labels other same-name keys.
  These can belong to unrelated models.
- Missing models and known missing fields get no numeric key lines. The check considers Prisma, mapped SQL and
  TS declarations. A TS type extending another type or lacking a closed object declaration can leave membership
  open.
- The key's own chain must resolve to `z.number(...)` or `z.coerce.number(...)`. Recognized wrappers include
  `z.optional`, `z.nullable`, `z.nullish` and `z.preprocess`. Nested numbers cannot turn an array, object or
  string into a numeric key.
- The reader follows same-file constants, including local `const` or `let` declarations in scope. A nearer
  parameter, loop binding or catch parameter can hide the binding. For `X.pipe(Y)`, a numeric chain on both
  sides supplies both sets of checks. A string piped to a number cannot establish a numeric base. An unreadable
  second stage preserves the first stage's bounds and names the uncertainty.
- Checks on the reused chain and the key both apply. For `const share = z.number().min(0).max(2)`,
  `share.max(3)` keeps the upper limit 2 and `share.max(1)` narrows it to 1. Incomparable bounds remain side by
  side, as in `0 <= share <= 2 and <= MAX_IMPORTED_SHARE`. Readable numeric constants retain their spelling,
  including negatives, parentheses and `as const`.
- A chain's `refine`, `superRefine` or `transform` is named without executing it. An enclosing object's `refine`
  or `superRefine` is also named when it destructures the key or identifies it by path. Such checks may reject
  additional values.

### Constants, enums and labels

1. `show CONSTANT` can display JS/TS module literals, literal arrays and objects with only number, string,
   Boolean or null values. A label table or value set has its own view instead. A string `as const` array is a
   value set. Python constants get no such `const` line.
2. A JS/TS module constant initialized by a call can show its declaration up to the first call, such as
   `const orderSchema = z.object(...)`, then numeric Zod keys including nested ones. A computed object or
   template string can have a known name without a printable value.
3. `show Status` can list JS/TS unions, enums and `as const` sets alongside each Prisma enum of that name. Check
   which schemas are in use before relying on the list.
4. `show STATUS_LABELS` can list keys and labels in source spelling from module-level objects or option lists
   with at least three keys and nonempty string labels. A structural finding identifies differing labels or
   missing keys.
5. Declarations found only in test files supply no `const`, `values`, table or Zod lines. Test files include
   those under `tests`, `test` or `__tests__`, files starting with `test_` in any language, Python `*_test.py`
   and names containing `.test.` or `.spec.`.

## Baselines and worktrees

### Read the short brief

`python -m flowguard` displays the brief. Its eight-line budget preserves warnings and at least one rule line if
rules exist. Use the links it supplies for detail.

- **Task start.** The brief names the baseline and distance from HEAD. On a branch, it records HEAD when there
  is no baseline or the recorded one is absent or no longer an ancestor. A detached HEAD leaves the existing
  baseline alone. Explicit `new-task` always starts a new comparison at HEAD when available.
- **Decisions.** Undelivered rules applying to every task and broken owner citations have priority. A task match
  can fill an ordinary slot. The last rule line counts omitted or invalid entries. An up-to-date owner region in
  `AGENTS.md` already delivers its matching every-task rules.
- **Open questions.** `known.toml` items appear in priority order. An unanswered question may include
  `code changed`. Inspect `show known.ID` before relying on the old description.
- **Inventory.** `Baseline risks` draws on the same historical structure inventory as `check --static --all`.
  The brief can count unreviewed production fallbacks, expired reviews, possible reference discrepancies, and
  generated lists left out of date or unwritable at the last check.
- **Verification.** Keep recent run findings apart from saved red intent results, current load errors and
  earlier test failures. Missing test evidence cannot establish success.
- **Instructions.** A stale shared block, unreadable document or missing owner region can displace
  lower-priority entries. Preview `python -m flowguard show AGENTS.md` before enabling or refreshing
  instructions. `init` writes the shared rules and the generated owner region in root `AGENTS.md`. It can update
  a FlowGuard block already present in a regular root `CLAUDE.md`. It neither creates that file nor adds a new
  block to it. If vendor instructions bypass shared rules, check the import of `@AGENTS.md`. FlowGuard does not
  write that import.

Instruction files and quoted documents use UTF-8, or UTF-8 or UTF-16 selected by a byte order mark. An
unreadable instruction file can occupy the advisory line with the decoder error. Resolve it before setup. Review
the [write inventory](../.agents/skills/flowguard/reference.md#setup-write-inventory), including cache locations
and links. An agent receives instructions only if it reads the file.

### What the comparison includes

Every pytest session with the plugin, `check` and `check --static` record HEAD only when no baseline is recorded
and HEAD is a branch, so a project that runs only `init` and pytest records one at its first run on its branch
(a fresh clone in CI compares that first run with its HEAD, as before).
A session that only collects tests (`--collect-only`, IDE discovery) and a run on a detached HEAD (a tag or an
older commit checked out, a bisect step, a CI checkout) record nothing: they compare with HEAD. They never move
a recorded one, not even when HEAD does not descend from it: a run on an older commit, another branch or a
bisect step compares with the task start, and back on the task's branch its commits are still reported. Only the
brief and `new-task` move it, and they say why.
A run without a Git commit records nothing, nor does a run with `--flowguard-base` or `--base`, which name their
own. `python -m flowguard new-task` starts the next task: HEAD becomes the baseline, also on a detached HEAD,
then it prints the brief; when the start it replaces lies commits before HEAD, it says those commits are no
longer compared and how to compare them once (`python -m pytest --flowguard-base OLD`; in a project whose tests
npm runs and pytest finds none of its own besides
FlowGuard's sentinel, `python -m flowguard check --static --base OLD`). The baseline, the change set (every file
of the working tree that differs from the baseline) and the last runs belong to one working tree, in its
`.flowguard/cache`: agents in one tree share them, so one agent's `new-task` moves every agent's baseline and
each agent's uncommitted edits are part of the others' change, and FlowGuard cannot tell whose an edit is.

Use one Git worktree per concurrent editor. For example, create `git worktree add ../task-b` and start the task
there with the supplied text. Each worktree keeps its own cache, baseline and change set. Linked worktrees can
still share [first-write receipts](#working-in-parallel).

For pytest projects the generated CI fragment runs `check --all` in place of a full pytest step. To keep the
existing pytest step, consider adding `python -m flowguard check --static`. Where npm owns the tests and pytest
has no ordinary tests, the static fragment compares against the merge base with `origin/main`. Adjust the branch
name when needed. Detached CI may otherwise start at HEAD.

Use `check --base COMMIT` or pytest's `--flowguard-base COMMIT` for a one-run override. An empty revision, for
instance from a failed merge-base command, is refused with CLI exit 2 or pytest usage exit 4.

The first line of pytest, `check`, `check --static` and vitest says `since a1b2c3d` for a recorded baseline,
with its distance once HEAD lies commits after it (`since a1b2c3d, 2 commits before HEAD`: until `new-task`
runs, the commits of earlier tasks count as this task's change), and `since HEAD a1b2c3d` where HEAD stands in
because none is recorded (a detached HEAD included).
A recorded commit the repository lacks (a shallow clone, history rewritten and collected, a cache copied from
another clone) compares nothing: pytest, `check` and `check --static` print a first line that names it with the
next step (`since a1b2c3d, not in this repository: nothing compared; run python -m flowguard new-task`), even
with no source change, and `ledger check` prints the same line first; the brief on a branch or `new-task`
records HEAD (on a detached HEAD the brief records nothing and
says so). The vitest side records nothing, so its runs before the task's first `check --static` (which
`flowguard.static.test.mjs` runs), pytest or brief compare with HEAD and say `since HEAD`; its first line gives
a recorded start's distance from HEAD as pytest's does, and with a recorded commit the repository lacks it names
that commit in its first line and compares its same-name copies as pytest does without a baseline.

## Running and splitting pytest

For a comparison with the native result, run `python -m pytest -p no:flowguard.intent.plugin`. `init` registers
the plugin under that name when FlowGuard is available.

For a supported project upgrade, read the [migration guide](upgrade-8.0.md), review the setup preview and
refresh the integration with `python -m flowguard init` after approval.

With FlowGuard absent or explicitly disabled, pytest reports that its checks did not run and keeps the ordinary
test result.
A test that imports FlowGuard itself still needs that dependency. Keep the normal plugin-enabled run for
checking FlowGuard agreements. The pytest summary above the FlowGuard block gives the test outcomes. The block
counts findings from FlowGuard.

Ordinary pytest-collectable tests inside `tests/intent/` keep pytest's import mode, assertion rewriting and
collection settings. They use the same modules as the intent declarations. Other intent files contribute
declarations only unless explicitly selected on the command line.

In a run with the plugin, ordinary tests run first, followed by intent rules, flows and the sentinel.
`--collect-only` lists collected items without promising their execution order. To run a shard, use a command
such as `pytest tests/test_*.py tests/intent` where the shell expands the file glob, or pass the concrete file
names. Include the `tests/intent` declarations and every exact ordinary test ID named by their `calibrated_by`
bindings in the same collection, including parameter IDs.
Include the sentinel file when the shard is also meant to check the sentinel. When the evidence lives in several
files, list those files in the same command.

## When to record a decision

Record an agreement when the owner has confirmed it, a future agent might undo it without realizing, and the
record can point to the owner or an independent check. Remove a duplicate if one implementation can serve both
places. A suspected move, a possible copy and an unresolved dynamic dispatch are leads to investigate. A small
local change with good tests can use those tests alone.
UI gestures, transactions, persistence, external I/O and the behavior of installed packages belong in the
project's tests.

When a quote leaves its starting point or unit open, `known add - --act ask` records the question with a reason,
a question for the owner and a relevant site. Write the rule once the owner settles what the quote leaves open.
For a byte-frozen Python file, a rule in `tests/intent/` can bind its function as a home while leaving the
file's bytes intact.

When the observed behaviour appears wrong and the intended result is unresolved, use `act = "ask"` in
`.flowguard/known.toml`. Avoid encoding a suspected bug as an expected result. Once the owner settles the
question, store the answer, update the rule and test the real case. Source checks cannot prove concurrency,
transactional consistency across stores or the absence of silent defaults.

### Give a rule a place

Use `.flowguard/rules.toml` for continuing decisions. The required `text` is a one-line statement. `source`
quotes exact words from an archived owner request, an option the owner picked or an authorized document. For
example, given a real record R1 with the quoted wording, a rule might have this form.

```toml
[rule.late-fee]
text = "Charge two per late day after day three."
source = 'R1 "Late days after the third cost 2 each."'
```

- Leave ordinary functions and routine fixes unmarked. Use `same` for copies that must agree.
  Reserve rule pointers for a key owner decision someone could easily undo by mistake.
  Put `# flowguard: rule late-fee` or `// flowguard: rule late-fee` directly above the smallest governed
  production functions. Cover new functions when they take on the decision. Place the pointer above decorators.
  Multiple rule pointers can describe one declaration. A new unknown ID, ambiguous target or detached pointer
  can fail the check. A file name or broad module does not automatically cover later implementations.
- The pointer gives a place to read the decision. A pointer on a recognized ordinary test gives only a test
  link. It cannot replace a production location or establish test success. For executable protection, use a real
  test or an intent rule that cites `source='rule.late-fee'` and checks an actual binding. In TS/JS use a `same`
  function reached by the Vitest adapter.
- `show late-fee` and `show rule.late-fee` open the decision. An edit in governed code can show the affected
  sites and the full quotation or a lookup command when space is short. Confirm any intentional departure with
  the owner before changing either side. A quote that no longer holds must be checked before use. Exact wording
  alone cannot establish present intent.
- `every_task = true` is optional. Omit the key for narrower rules. Only use it when the requirement applies to
  every task. In a shared repository only the owner can make a personal preference binding on
  everyone. Review who can read the archive and the quoted words in shared instructions. Upgrade the project
  and CI before adding new forms.
- `init` places the owner region before the shared rules when absent and preserves a valid region's existing
  position. `python -m flowguard docs` regenerates it in an existing `AGENTS.md`, including the summaries and
  source quotations between `<!-- flowguard:owner-start -->` and `<!-- flowguard:owner-end -->`. Removing the
  final every-task rule clears the region on refresh. Correct overlapping, duplicate or incomplete markers
  before writing. Review other generated lists the same command updates.
- A difference between the owner region and the catalog is advisory. A change to either can produce `impact`.
  Older drift appears with `--all` and can prompt the brief. The generated list depends on the catalog, so edit
  the decision there. The rule-addition step gives the region size for a universal rule and placement guidance
  for an unlocated one.

### Track changed decisions and unresolved questions

A new rule, request, production location or extension to every task can produce `recorded`. Dropping a location,
withdrawing universal scope, removing a rule or changing its source produces `loosened`. A wording change that
keeps the same source and scope gives `impact`. Read each source and include all changes to agreements in your
report.

FlowGuard compares intent rows by rule ID and evaluated literal input values. Changing `expect` or `why` or
dropping a row produces a separate `loosened` item even if tests pass. A new row gives `recorded`. Formatting,
equivalent literal spellings and reordering alone are quiet. An unsupported expression may leave comparison
incomplete. Removing the entire intent rule still follows the rule-removal check. Preserve the original expected
answer until the owner's newer decision justifies a change. Use `row(retired=...)` to explain an inapplicable
regression case.

Use `sites` only in known entries, alongside `why` and `act`. An `ask` entry needs an explicit question. Add
`asked = "YYYY-MM-DD"` after raising it. Other actions include `fix` when the next site edit should correct an
error, `leave` for an intentional difference, `ignore` for an automatic false alarm and `reviewed` for a
verified historical structure group. The
[skill reference](../.agents/skills/flowguard/reference.md#owner-rules-and-open-items) gives a complete example.

For an unanswered question, `show known.ID` compares the current site with Git's established recording of that
question. A question and code committed together compare from that commit. An uncommitted question, a shallow
history boundary or a missing comparable site can leave the result unknown. `check --static --all` lists aged
questions and unavailable comparisons. Age alone never fails a check. Read the current requirement before
editing.

## Delegated work

Words written by another AI remain its words even when delivered as a user message. The coordinator archives the
owner's actual words and can pass the stored R number or exact quote to delegated agents. Any added directions
carry a coordinator instructions label. Delegated agents leave those directions out of `req add`.

A delegated agent can take a question for the owner to the coordinator. For a code decision, record the question
with `known add --act ask` in that change. Each agent editing code can use its own worktree, start with
`new-task` there and quote its final FlowGuard block in its report. The coordinator can verify the tests again
on the merged commit.

## Where rule fields come from

`show rules --full` and `show rule.<id>` separate wording, scope and citation.
Look for `(quote found in R1)`, `(quote found in the option R2 picked)`,
or `(sentence found in SPEC.md)`. Each citing intent test shows its file, line and last result or a warning
to recheck stale evidence. An unreadable declaration makes this list incomplete.
`no direct intent citation found (ordinary tests may still cover it)` leaves ordinary coverage open.

`show R1 --full` lists direct replacements and catalog entries citing R1. Check each replacement's source and
scope.
A copy without evidence of the original shows `STORED`. A retired successor cannot authorize a change.
Use `--supersedes` only for a whole replacement. If new orders change, retain the earlier citation for old orders.
A declaration's view and the catalog entry show up to three literal row inputs per declaration. `--full` lists
them all. For a plain `req add` reply shorter than 40 bytes, the receipt identifies `--offer` as the way to keep
the options with the reply.

For a TS/JS `same` function, the Vitest adapter checks a rule only against calls the project's tests make
to that function. It checks synchronous calls with JSON inputs and JSON or `undefined` returns.
It records at most 20 distinct inputs per function.
Inputs replayed for a copy comparison do not count. Pytest names the function and where to check it.
Without the adapter, check it by hand.

A rule bound to a Python anchor (`anchor="NAME"`) reads its fields in this order:

1. The anchor's input parameters: the rule's own items run the anchor on each case class of the rule
   (`NAME[module.function:cells]`) and on its literal rows (`NAME[module.function:rows]`); no scenario test is
   needed.
2. Values hidden in the context, read on the anchor with one `fields` clause:
   `# flowguard: same FEE fields days=(today - hire.due).days member=customer.is_member`. Each `name=expression`
   is a Python expression over the function's own parameters and its module's names; it runs to the next
   top-level `name=`, so spaces, calls, strings and `==` stay inside it.
   On every call a test reaches, the expressions are evaluated in the closed environment of the comparison with
   that call's recorded arguments, never in the test: the environment has no connection and reads no attribute
   of a record, so a field read from a database or a record leaves the rule's item unverified with the first
   field it could not read, and an explicit write in a field is refused before it runs.
   The rule is then computed on parameters and fields together and compared with that call's outcome. The rule's
   `cells` item checks every such call, its `rows` item each literal row a call reached; a row no call reached,
   or a field that cannot be read, is grey (unverified) with the field's name and error; a disagreement is red
   with the rule's source sentence. A partial run without the rule's items still reports a red call at the end.
   `fields` combines with the parameter list, the `;` context separator and `calibrated_by=` in either order:
   `# flowguard: same FEE(today; db, hire) calibrated_by=tests/test_fees.py::test_fee fields days=(today - hire.due).days`;
   with `calibrated_by` only that test's calls count, and the test is not rerun. A field may not repeat a
   parameter's name; event and data-owner anchors take no `fields`; a malformed clause is red at its line with
   the way to write it.
3. When neither is possible (the outcome appears after the function returns, or the function writes), keep a
   scenario test and a small flow: an event anchor's `calibrated_by=` names the scenario test and a `Relation`
   connects its readings to the rule.

`show RULE` lists undecided classes, including cases where none of the rules sharing a decision gives an answer.
Cover every required case with an ordinary test.

### Store the right source

`req add` ends with the reminder that continuing rules go into `.flowguard/rules.toml` as a `[rule.<id>]` entry.

Use `python -m flowguard req add - --id R1` for the owner's original words. Cite only the relevant passage.
Store original bytes once. When formatting resembles a forwarded draft, a reminder asks you to verify
authorship. A heading, table row or multiple code spans can prompt it. This has no effect on the stored bytes or
exit status. Formatting cannot establish authorship.

For a choice, supply the exact reply, the question and options as shown with `--offer FILE` and the complete
text of each selected option with `--picked TEXT`. Every pick must occur exactly once in the offer after
normalizing line endings. Repeat `--picked` for multiple selections. Add `--selected` for a pick made without
typing. In that case the reply file holds the response returned by the interface. Keep the offer attributed to
the agent. See the
[executable choice command](../.agents/skills/flowguard/reference.md#sources-and-fallback-reasons).

- For R2 the archive holds the answer in `R2.md`, the offer in `offers/R2.md`, and the picks, response mode and
  integrity information in the JSON record. Use `show R2` to check the reply beside the chosen option. The link
  between the reply and that option is the agent's interpretation.
- `R2 picked "Keep one version"` cites words in a chosen option. Text from another option cannot support the
  decision. `R2 "A"` needs a typed reply containing those words. A selected answer alone supplies no typed
  quotation. A plain request without an offer cannot support a picked citation.
- Baseline checks use that commit's reply, offer and sidecar. Conflicting rules identify supported words and
  choices separately from failed sources. Only the owner can choose which conflicting decision holds. Store the
  decision by the appropriate route before updating the rule.
- Requests, replies and offers must decode as UTF-8 with or without a byte order mark or UTF-16 with a mark. An
  undecodable input is refused with its path, the decoder error and exit 2 before storage. For an older
  unreadable record, `show --last` keeps the details. Obtain the original message and store a readable
  replacement under a fresh ID with `--supersedes`. Preserve the offer and selections for a choice.
- `req retire R1 --not-owner` records a correction to an incorrect attribution while preserving the original
  archive. A retired successor cannot supply a binding decision.

### Working in parallel

Linked Git worktrees share first-write receipts. `req add` checks those receipts and local and remote-tracking
branches before it reserves an ID. Retired IDs stay reserved. Automatic IDs retain their date and digest and use
a longer digest if a shorter one is occupied. `req list` and the task brief identify requests present in another
checkout. When a citation names one of them, bring the original record into the current checkout through Git
with its existing ID.

## Fallback ledger

The legacy keys and counts come from the ledger's first committed version. Before the first commit,
the local init receipt is the reference. A task baseline can identify an existing problem without
authorizing a broader catch. A moved or changed key must be reviewed in the ledger. A same-file
helper that always raises can make an old catch entry obsolete. The reported helper names where the
error leaves, and the obsolete key can be removed.

### When a handler needs a record

The ledger covers Python, JS and TS handlers that can finish without raising on at least one branch. It does not
cover ordinary conditional defaults or rejected branches of `Promise.allSettled`. Use the suggested
`file:function:caught` key. `<module>` denotes top-level code and `BARE` a bare Python catch.

- Set `count` to the number of handlers in the code. Write a `reason` of at least eight words covering the
  trigger, what the caller receives, the effect on stored data and why the handler may stay. In
  `rule = { file = "...", text = "..." }` give a sentence that still occurs in the named file.
- New or vanished handlers, wrong counts and missing source sentences can fail ordinary pytest. Check the
  sentinel and the closing report for the affected entry. If a handler body changes, review its reason against
  the new behaviour. Look for `loosened` when a handler stops passing an error on or the record broadens.
- Named `contextlib.suppress(T, ...)` under any alias counts like `except T: pass` when none of its types are
  broad. Use the `file:function:suppress(T, ...)` key.
- A new bare catch, `Exception` or `BaseException` fallback, broad or untyped suppressor, warning filter,
  `return`, `break` or `continue` in `finally`, or potentially truthy `__exit__` cannot normally be registered.
  The specific exception for FlowGuard's pytest session finish requires the recorded owner choice supporting
  that one handler. It supplies no permission to another handler.

### Review existing handlers

`python -m flowguard ledger init` records current handlers with `rule = "legacy"`. Existing `rule = "旧账"` entries
keep the same meaning. A legacy count cannot exceed the first committed ledger (or the init receipt
until the first commit) or the count at task start. Each limit applies when its evidence is available.

After review add `reviewed = "why it may stay"` to a legacy entry, giving a real reason in at least eight words.
It stays legacy. A newly added handler of the same prohibited form remains prohibited. `ledger check` counts
reviewed legacy entries and `check --all` lists the outstanding ones.

`reviewed` on an entry with a written rule is red: its reason and rule are its review. `check --all` and
`check --static --all` list the legacy entries of production code (outside tests and archives) whose handlers do
not hand the error on, by how the body ends: it returns or assigns a substitute value, only logs, or is empty
(not listed: a handler that raises on some path, or that ends in other work without returning or assigning a
value, such as `res.status(500).json(...)` or
`show_error(message)`; in JS/TS a returned answer counts as that work too when it is method calls made one on
another directly on a parameter named `res`, `reply`, `response` or `ctx` of an enclosing function, the last of
them `json`, `jsonp`, `send`, `sendStatus`, `sendFile`, `download`, `end`, `redirect`, `render`, `text` or
`html`, with an argument somewhere unless it ends in `end()` or `send()`, also under `await` or `void`:
`return res.status(500).json(...)`,
`return void res.status(500).json(...)`, `return reply.code(500).send(...)`, `return res.end()`; every other
returned or assigned value is a substitute, a response value included: `return res.text()`,
`return res.headers.get(name)`, `return ctx.get('user')`, `return res.status(500)`, a call on a local such as
`const res = await db.query(...)`, `return new Response(...)`, `return Response.json(...)`,
`return NextResponse.json(...)`, Koa's `ctx.body = ...`, a Hono context under its usual name `c`,
and in Python every `return` with a value, `return JSONResponse(...)` included); review them one by one. It
refuses when the project already keeps its own handler-list test: keep one of the two.
`python -m flowguard ledger check` lists every difference without running tests. The scan covers every mapped
source file; `[tool.flowguard.ledger] paths` and `exclude` narrow it. Files whose reader supplies no handler
facts, or that do not parse, are listed as not checked.

For JS/TS, a function property on an object literal bound to `const NAME` uses `NAME.prop`. Class fields use
`Class.f`. A shorthand method `prop() {}` retains its short name, so two objects in one file can share a key.
Callbacks outside named functions use `<module>`. For older ledgers grouping member handlers, follow the
[upgrade instructions](upgrade-8.0.md) before changing the keys.

### Verify handler behaviour

Passing the ledger verifies text and counts. Exercise the failure in a real test and assert both the caller's
result and the saved state. In particular, a handler reached during setup can still leave its effect untested.

`python -m flowguard ledger check` summarizes observations. Use `show --last` for individual handlers and
up to three test names per handler. Use `show --last --full` to see every name recorded for each handler.

- **Reached** means that at least one observed test entered the handler. **Not reached** means none of the
  observed tests entered it. **Unobserved** leaves the answer unknown. A missing source or changed ledger can
  invalidate prior evidence.
- Python needs a complete observation on 3.12 or later. Python 3.11 cannot supply that observation. A later
  partial suite can leave an earlier complete observation available. Inspect its commit and source exclusions.
  Run the complete suite after a ledger change.
- Vitest reports by package for matching sources. Check skipped or excluded tests, unobserved files and worker
  reporting. Run the package's full tests if the current selection left a gap.
- Only the active test thread is observed. Subprocesses are outside this count. Another Python tracing tool can
  suppress the first instruction of a handler. Rerun separately if monitoring conflicts, and see the
  [tracing limits](upgrade-8.0.md#running-alongside-python-tracing-tools).

## Owners and copies

### What marked copies compare

Put `# flowguard: same NAME` above each necessary Python copy, or `// flowguard: same NAME` in TS/JS. Choose at
most one `same NAME ref` when there is an authoritative reference. Without one, FlowGuard can name the answers
and leave the choice to the requirement. If the functions answer different policy questions, give them different
names. A Boolean eligibility check and a list projection usually need different tests.

1. **Actual inputs.** The recorder keeps at most 20 distinct inputs per function in its process. Tests still
   make later calls. Those calls may escape comparison. Unsupported arguments do not use a slot. Inspect the
   [recording limits](#recording-limits) before treating a count as coverage.
2. **Numeric variations.** Each group can compare up to 64 distinct inputs drawn from recordings and variations.
   For the first recorded row with a top-level number, the sampler can reserve up to half the budget for zero
   and numbers read from the copies. It interleaves those with retained recorded calls, varies numeric arguments
   across recorded rows and tries neighbours one unit below and above the recorded and substituted values while
   space remains.
3. **What counts as a number.** Boolean and null values are excluded. Non-finite values stay out. Integer and
   float values stay distinct. JavaScript input identity preserves observable object key order. Python looks for
   numbers in the function, same-file helpers and literal constants they read. A same-file tuple or mapping can
   contribute literals. In Python, a limit imported from another module is not varied merely because it is
   available during replay.
4. **What remains untested.** `show NAME` gives an input-limits notice for eligible groups. The sampler never
   resizes strings or varies numbers inside nested records. A derived threshold may not be visible. Include
   explicit ordinary tests just below, at and above the relevant limits. Use real tests for non-JSON arguments
   and effects that require external services. Check `not compared` for omitted recorded inputs or numbers that
   the budget left out.
5. **How differences are judged.** Compare current and task-start answers separately for each input and pair. A
   pair that agreed then and differs now is red. A new copy can also give a red disagreement. A difference
   present then is `before` or subject to a matching `known.toml` entry for `same:NAME`. If the historical
   answer could not be established, inspect `not compared`. With a reference, look for which copy disagrees with
   it. An old disagreement on one input cannot excuse a new disagreement on another.

Both copies can be wrong in the same way. Retain an independent test or rule. A passing sample says nothing
about untried inputs or the callers that will reach them. Python `check` can additionally use examples derived
directly from a decision's source.

### Signatures, projections and baseline identity

- Python parameters correspond by name. A copy with another spelling can declare
  `# flowguard: same NAME(days=overdue_days)`. Matching cannot infer a mapping from position or type. The TS/JS
  comment accepts no parameter list. The adapter passes arguments by position and expects matching parameter
  names at the filled positions.
- An input missing a required parameter or supplying one the other function lacks cannot establish an answer. A
  signature mismatch can appear in `check --static` when TS/JS names or Python type annotations expose it.
  Pytest, `check` and Vitest use that finding once. An unannotated Python mismatch can emerge during execution.
  Read `show --last` for the mapping or correction to make.
- A parameter mismatch can be historical if every file or Git rename, function name, mark, parameter name and
  mapping identifies the same copies as at task start. Adding `ref` by itself preserves identity. Other edits in
  those files can bring up `before`. With `--all` old mismatches remain visible even without a file edit. A new
  parameter, mark on another function, renamed function, move without Git or shifted line-qualified name can
  make the mismatch red. Without a baseline there is no historical exemption for it.
- A rule with the same anchors, direct bindings, fields, decision and literal rows can inherit this old
  signature problem. Line moves alone do not change the rows. A newly written rule, new binding or new rows
  cannot claim that historical result. Other rule failures, such as a missing source, still apply. The saved
  report includes the rule's own step and any skipped comparison.
- Conflicting roles, units, return types and multiple references require correcting the marked declarations. Use
  `-> result[0]` or `-> result.ok` to compare a projection. `-> name: type` declares an output.

### Discover unregistered copies

The static map looks for same-named production module functions in different files with distinct bodies, at
least eight distinct structural features and similarity of at least 0.8. It can find a second cluster even when
the first file is dissimilar. Existing groups retain their names. Additional groups can carry a suffix such as
`copies:total@...`. Copy the complete finding ID from the report when recording a decision. The on-demand
`similar code elsewhere` search requires at least 16 distinct features for differently named candidates and also
uses a similarity threshold of 0.8.

`check` also runs the unregistered look-alikes of each reference (same number of simple parameters, and a
similar 3-gram body shape or a shared nontrivial number that few functions use) on the reference's classes, in
the closed environment.
A look-alike with a similar structure that answers as the reference on at least half of them, but not on all, is
a diverged copy: a `copies:NAME` finding, never red (`impact` when this change adds or edits the copy, `before`
when it touches one the task started with, every one with `--all`). A new function that copies a reference
registered at the baseline commit is an `impact` line, since automatic structure checks are never red.

A changed `same NAME` function can give `changed-alone:NAME` when its old version agreed on every representative
with unchanged candidates and the new version differs. This red finding relies on a registered function and
comparable answers.

`# flowguard: same NAME` can also mark a module-level assignment of a literal to one name. The map compares
these values without running the module. Tuples, lists, sets and frozensets of different types compare by their
member sets. Two tuples or two lists retain order and repeated members. Dictionaries compare by key. A new
difference is red, an older difference is before, and removal of the mark is loosened. `show NAME` lists the
marked declarations and their literals.

For review, `check --static --all` lists production function pairs with at least five strong shared decision
sites and at least 80% overlap in both directions. A function's exact name in `show` leads to the same
candidates and their source locations. A constant view can point to the same collection or long string in
another production file. `check` also points from a new function with an identical decision body to an existing
differently named implementation.
These pointers never cause a red result.

### Writer ownership

A field's writers are listed with `# flowguard: writers hires.reserved shop/store.py:reserve`
(`// flowguard: writers Employee.organizationalUnitId transferEmployee` in TS/JS). Writes come from the map:
Python attribute assignments (bound to the class an annotation names, an import under a top-level
`if TYPE_CHECKING:` included, and matched by name when no class binds them, through a name annotated `Any` or
`object` too; each element of a tuple or list target, nested ones too, a starred element
and a `for` or `with ... as` target is a write of its own, which takes the value at its place only from a right
side of the same length: `self.state, self.code = 'stop', 0` writes `state` with `'stop'` and `code` with `0`,
`self.a, self.b = pair()` and a loop target write no value), SQL `INSERT`/`UPDATE`/`DELETE` in Python string
literals and TS/JS raw SQL, and Prisma client writes; a write row carries the literal value it writes when the
source spells one.
A write outside the writers that this change adds is red in pytest and `check`; older ones are the old ledger,
listed by `check --all` and `show NAME`. A writer's own callbacks (the arrow function it passes to
`$transaction`) write for it, and a test's own write is a fixture, not held to the agreement, as it is not to a
pair.
A class-body default (`dirty: bool = False`, `dirty: bool = field(default=False)`) declares the field and writes
no instance's: no agreement holds it, and `show` lists it as
`declares Project.dirty app/domain.py:8 Project (default False)`; a method that writes the field,
`__post_init__` included, is held.
An agreement written in a Python file holds only the writes of the class its field names there, the class of
that name its module declares or imports (a package's re-export followed to the class's own module): another
module's class of the same name is not held, and `show` marks its writes
`(another class, tools.build:Project: not held)`, while a write matched by its field name alone, one of a class
the map does not hold and a write in another language are held.
A write that was there at task start under an agreement this change adds is
`before: writers Project.dirty at domain.py:Project.save already wrote Project.dirty outside this agreement at task start; this change added the agreement`;
under an agreement the task start had, `was broken at task start`. Without a baseline commit nothing counts as
new.

Writers and together agreements also hold changes to a field in place. Python `x.f[k] = v`, `x.f[k] += v` and
`del x.f[k]` change the entries of `f`. `x.f += v` and `del x.f` write the attribute itself. Collection method
calls count when a declaration or initial value shows that the field is a built-in list, dict, set, deque,
OrderedDict, defaultdict or Counter.
The map recognizes list methods `append`, `extend`, `insert`, `remove`, `pop`, `clear`, `sort` and `reverse`,
dict methods `update`, `setdefault` and `popitem`, set methods `add`, `discard`, `difference_update`,
`intersection_update` and `symmetric_difference_update`, and deque methods `appendleft`, `extendleft`, `popleft`
and `rotate` alongside shared methods.
TS/JS recognizes indexed changes and the appropriate built-in array, map and set methods (`push`, `pop`,
`shift`, `unshift`, `splice`, `sort`, `reverse`, `fill`, `copyWithin`, `set`, `delete`, `clear` and `add`).

In-place operations count toward an agreement only when the receiver resolves to its class. `show` can list
`matched by field name only (not held)` candidates separately. A call like `self.view.update()` on a declared
project view stays an ordinary call. Historical violations are `before` when touched or reviewed with `--all`.
New violations are red.

### Partner fields and branches

A field's pairs are written
`# flowguard: together Employee.orgUnitId CentralEmployee.orgUnitId[=value] except=src/import.ts:import_rows(reason)`.
Each write of the field must also write each partner (with that value, when given: a string or number as
spelled, a bool or null in either language's spelling, so `=true` and `=True` hold a TS `true`, a Python `True`
and a SQL `TRUE` alike, as `=null` and `=None` hold a `null` or `None`) in the same operation: the writing
function's callers three
levels up, then everything they call three levels down (a caller that writes one field through one helper and
its partner through another is one operation; JS/TS calls are resolved by name inside the caller's package, the
folder of its nearest `package.json`; from production code the way up does not enter test files); a function
listed in `except=` may write it alone, with its reason (adding one is a `loosened` line, and loosening an
agreement is the owner's decision), and a test's own fixture
write is not held to the pair. A Prisma field given `undefined` or `void 0` (also `{ set: undefined }` and
`{ increment: undefined }`, likewise `decrement`, `multiply`, `divide`, or `data.field = undefined` on a local
data object) is no write, since Prisma leaves it as it is, so it neither holds a pair nor counts anywhere else;
`null` is a write. A name that holds `undefined` (`const level = undefined; { level }`) still counts as a write.

Use `on=update` for changes to existing rows, including `update`, `updateMany`, upsert updates, SQL UPDATE and
attribute assignments. Use `on=create` for `create`, `createMany`, nested creation, upsert creation and SQL
INSERT. A reported violation indicates the limit.

- The current agreement is checked against the task-start code. Adding a write or removing a partner, including
  through a helper or removed call, can give a red violation. A pre-existing gap is `before` even for a newly
  registered pair. Without baseline evidence the pair check cannot establish a new miss.
- In the same function, a partner must refer to the same record. The reader recognizes the same call, a call
  without `where` or equivalent `where` text on the same model. A module-level callback such as a route handler
  has its own operation.
- Python statement branches and TS/JS `if` arms can expose an unpaired write even when the other arm writes both
  fields. Check instance writes on the class named in the agreement. A static class field cannot stand in for a
  write to an instance. Conditional spreads can supply a partner only under the applicable condition.
- For two independently guarded statements the reader may be unable to determine whether the conditions overlap.
  Such a case can say `not checked in this run`. Inspect the branches and test the actual operation.
- The check covers partner presence and an explicit `=value`. Test conditional relationships between values
  yourself, such as both columns becoming null when a manager is absent.

`show Model.field` names the fields at least half of the field's writing functions also write, with the writers
that leave each out, as partner candidates to copy if they must change together (a reference, never a red).
Write rows read the value an enum member, a module constant or each branch of `a if c else b` folds to (in TS/JS
also each branch of `c ? a : b`
and the fallback of `x ?? 'v'`, which the value gate judges); `row['status'] = ...` is a write of the key
`status`, and a class-body default belongs to its class, which it declares: it neither triggers nor holds a pair
and is none of the functions a partner candidate counts.
One value gate checks every readable write of a declared field against its set, wherever the write is: a
`# flowguard: states Class.field = a | b` comment or an enum annotation (`status: RunStatus`, plus `None` when
the annotation allows it). Copy discovery also runs the strings and numbers the compared functions' own code
spells (an alias table's keys too), so two copies with different tables fork.
Copies are grouped by their first difference in a fixed order; they agree on the values compared, which says
nothing of whether callers reach them.

Two declarations of one name (an enum, `X = Literal[...]`, a TS union alias) with different members are an
automatic structure check: `impact` when this change makes them differ, `before` when it touches an old
difference.

## Documents tied to code

### Reference checks for current documentation

List the documents describing today's code for the owner. With approval, place `<!-- flowguard: reference -->`
on the first line of each chosen Markdown file. Leave examples, plans and history alone. This declares the
document's role. It does not turn its text into an owner decision.

- Open `python -m flowguard show guide.md` or `python -m flowguard check --static --all`. The brief can count
  discrepancies. These reference checks never fail a run and their individual lines stay out of the daily
  report.
- Use a pipe table with a `Field` column and `Range`, `Values` or `ON DELETE`. Qualify the field, for instance
  `Bin.state`, or name its table separately. An inline declaration like “`bins.fill_rate` range 0–2” can also
  work.
- The reader uses explicit declarations, including SQL bounds, mapped fields, Prisma relations and exported
  TypeScript sets. Absent, ambiguous or unsupported declarations may leave a claim undecided. Fenced examples,
  block quotations, generated listings and comments do not provide ordinary reference claims.
- Missing relative Markdown links, backticked project paths and backticked declarations removed since task start
  can prompt inspection. Paths are checked against the project inventory. Live databases, computed constraints
  and intent remain beyond this check.
- Confirm the intended behaviour with the owner before changing code to match a passage. Correct the text when
  the current code is intended.

### Reuse

Before adding another way to do something, trace one real input from its source to its users.
Find who writes the value, who reads it and what connects the two. Check the actual data store
if relevant and authorized. A screen or a local record alone cannot establish a shared source.
Use `python -m flowguard show FILE:NAME` on the shared part to find callers. If you see a `same` mark,
look up its group with `show NAME`. Follow test helpers to the actual calls. Check the scope,
units and results. A test that checks an item ID can miss a wrong quantity.

Share the calculation where possible. Use `same` for copies whose results must agree for the same inputs.
Python can [compare a field](#signatures-projections-and-baseline-identity) if that field must agree.
When the formats differ, test each against an independent expectation. For example, `available` returns a
number and the label shows it as text. Check both in `tests/test_stock.py`.

```python
from picking import label
from stock import available


def test_reserved():
    assert available(3, 3) == 0
    assert label(3, 3) == "0"
    assert available(10, 3) == 7
    assert label(10, 3) == "7"
```

If an existing decision governs both functions, link each to that rule. Their return types can differ.
If a lookup comes up empty, inspect the call sites and tests before deciding anything is missing.

When an important connection is easy to miss, link the relevant passage of an existing note.
For instance, in `docs/stock.md`:

```markdown
<!-- flowguard: about stock.py:available -->
<!-- flowguard: about picking.py:label -->
<!-- flowguard: about tests/test_stock.py -->
### Picking labels
AI note. The picking label shows available stock. See `test_reserved` for a fully reserved item.
```

Even without a file name, `show "Picking labels"` can find the marked heading. It does not search
the body of the note. Use `show docs/stock.md` for the list. Look up a marked function or test file to
find the note. The marker links the test file. Open it to find the named case.
Inspect the assertions and run the tests to verify behavior.
An AI note records what exists. Only an approved source can establish what must stay true.

Add links when a second use, a past incident or a difficult handoff warrants it. Skip routine details.
Keep the [markers](#tie-handwritten-text-to-code) current if a name changes.

### Tie handwritten text to code

<!-- flowguard: about flowguard/intent/plugin.py:finish_verified -->
#### A decision in this repository

If FlowGuard fails while closing a pytest session, preserve the project's test summary, then
report the tool error and fail the run. In a FlowGuard checkout, follow the function to the
owner's choice and the linked test.

```bash
python -m flowguard show flowguard/intent/plugin.py:finish_verified
python -m flowguard show rule.session-finish-error
python -m flowguard show R106 --full
python -m pytest tests/intent_engine/test_session_finish.py
```

Check both cases. Even when all project tests pass, a tool error must remain visible.
When a project test also fails, its failure must survive. See the [change history](2026-12-20-roadmap.md#handoff).

#### Linking a passage

Put `<!-- flowguard: about src/fees.ts:service.charge -->` above the relevant passage. Use a function, method,
constant or `Model.field` identified by the file. A SQL file can identify a table or `table.column`, including a
mapped Prisma field. A repository path alone can identify a file, even data or a checked-in generated file. A
Markdown path can also be a site in `known.toml`.

- A marker covers text to the next marker or heading. If a heading immediately follows it, it covers that
  heading's section. Stacked markers, each on its own line with optional blank lines between them, describe the
  same text.
- A site edit including comments can produce `impact` when the linked passage stays unchanged. Editing both
  together leaves no such line. A new marker without a target is red. An older marker whose site vanishes
  prompts review. `check --all` lists all such unresolved markers.
- When an existing rule changes text or source and its current citation holds, an unchanged passage about
  the governed function gets an `impact` reminder per matching marker. Editing that function too adds no
  duplicate. A whole-file marker alone does not establish that link. Check whether the words still apply.
  Keep dated history separate from current guidance.
- Markdown uses UTF-8 or a byte order mark indicating UTF-8 or UTF-16. An unreadable changed document reports
  the decoding error. `docs` preserves encoding and line endings.

### Generated files and data inputs

Checked-in generated files and the data files a function reads are tied the same way. A ZIP, JSON or HTML file
holds no marker, so a Markdown list names each generated file under markers for the function that produces it
and for each file it is made from, with the command that regenerates it, and a data file under a marker for
itself and one for the function that reads it:

```markdown
<!-- flowguard: about src/app/build_model_source.py:support_documents -->
<!-- flowguard: about docs/manual.txt -->
- `examples/model_source.zip` holds `EQUATIONS.md`, rendered by `support_documents` from `docs/manual.txt`: regenerate it with `python -m app.build_model_source`.

<!-- flowguard: about src/app/engine.py:supplied_model -->
<!-- flowguard: about src/app/resources/model.json -->
- `src/app/resources/model.json` is the model `supplied_model` reads; `tests/test_engine.py` pins its revision.
```

A change to `support_documents` or `docs/manual.txt` points to the first passage. A change to `model.json`
points to the second. The map has no runtime file-read record and isolated replay does not read these data
files. A data edit alone supplies no `changed` result. Ordinary pytest checks mapped file edits, including
Markdown and data. A marker can name an excluded file but changes under `build/`, `dist/`, `node_modules/` or
configured exclusions do not trigger it.

### Follow module connections

A marker naming a file or folder, such as `<!-- flowguard: about app/services/ -->`, describes the module's
contract. A folder needs mapped files. An edit to the module, a function it calls or one calling it can name the
unchanged contract once. Consult the full details for all connections.

- The map needs a current resolved call. Removing the last call into a module from another file can leave no
  connection to report. Test the actual route and assert the decision to verify its use.
- Python relies on map links. JS/TS follows lexical bindings and imports, including callbacks and an imported
  object whose defining module supplies the method. Supported forms include class or object methods, listed
  functions such as `{ create, update }`, properties holding functions and a module instance created with
  `new C()`.
- A method name alone, a local value, an unresolved receiver or a destructured dynamic import cannot establish
  the link. Parameters, destructuring, local declarations and loop or catch bindings can hide an import. Calls
  after the loop or in a following `finally` can still refer to that import.

`python -m flowguard show PATH` lists related contracts and generated function or constant regions, then the
module's own summary, connections and call counts. A file already described by a generated list needs no extra
reminder. For example, an unmarked module might give these lines.

```text
show app/a.ts
Map: typescript 2/2 parsed; static facts, foreign native-home execution not verified.
module app/a.ts: 1 file, 2 functions
no registered contract (no about marker names app/a.ts)
put <!-- flowguard: about app/a.ts --> above the Markdown text that is its contract
called by app/b.ts (1 call; described by docs/billing.md:3)
```

### Generate inventories from source

Place `<!-- flowguard: generate KIND ARG -->` and `<!-- flowguard: end -->` on separate lines.
`python -m flowguard docs` rewrites their contents and the owner region of an existing `AGENTS.md`. Review the
full diff. Keep handwritten notes, purpose columns and examples outside these markers. The generated rows
contain map facts and omit source line numbers.

- `fields Model` gives Prisma fields, columns and types. Conflicting types are shown by schema. A relation field
  identifies the relation in place of a column.
- `values NAME` uses the active Prisma enum in its declared order when available. An exported JS/TS mirror does
  not become a second enum. The declarations check can identify missing or additional members. Otherwise the
  list uses JS/TS sets. Equivalent sets differing only in order use the first order. Conflicting sets or a name
  present only in an unused schema can prevent generation. Test-only sets are excluded.
- `functions path` lists functions and methods with qualified names as resolved in `show` and full signatures.
  Nested closures, callbacks and methods held inside a function are omitted.
- `constants path` lists JS/TS module-level literal constants and values. Python module constants give no rows.

A stale list can produce `impact` when this change touches the marker, contents or relevant source. For file
listings the source is the named file. For fields and values the change must alter relevant declaration facts,
such as a Prisma type or column, TS member type or alias set, SQL CHECK set or enum. An unrelated comment or
adjacent table cannot change those facts.

A newly written region that cannot be generated is red. Examples include an unknown kind, missing declaration or
absent end marker. Older stale or unwritable regions appear with `--all`. The brief reflects the last check or
`docs` run. Later edits are counted at the next check. `show PATH` on the document locates its markers and
reports each region's status.

The writer skips vendor instruction files and protects the shared `AGENTS.md` path. Ordinary Markdown links can
update checked regular targets within the project. Inspect destinations and real paths before writing.

## Map checks without tests and structure problems

A run that checks a finding and finds it absent can report `known fixed?`. When the change touches none of the
entry’s sites, the line says so. Removing a `known.toml` entry for an absent finding produces `resolved` only
when the run checked that finding. Removing an `ask` entry always produces `loosened`. `show --last` keeps the
details of changed entries and `except=` clauses, including the writers still held to an agreement.
Editing a rule’s wording while keeping its source emits `impact`. Removing a rule or changing its source emits
`loosened`.

`python -m flowguard check --static` runs the map checks alone, without pytest, and prints them as an ordinary
test run ends: the fallback ledger, writes outside a data owner, registered pairs, values outside a declared
set, deletes that leave restricting children, columns one description of a table lacks and declarations of one
name that differ.
It reports what this change adds against the task baseline (or `--base`) and exits 1 on red; `--all` also lists
the old ledger, after what this change adds. Its lines share the block's budget, and
`python -m flowguard show --last` prints them all.

These checks also inspect the sources in `rules.toml` and `known.toml`. A new missing quotation or an
unauthorized document can be red. Historical problems may appear under `before`.
`python -m flowguard show rules` shows current source status. Pytest with the plugin can check mapped Python,
JS/TS, Prisma, SQL, Markdown and data edits.

A SQL file containing CREATE TABLE describes its tables even if it is a stand-alone deployment script. An
ALTER-only file cannot close a missing table in a migrations folder. For a deliberate discrepancy name an actual
table with `--site`, because a file or folder finding may lack a symbol. For example, use
`python -m flowguard known add columns:prisma/migrations/~prisma/schema.prisma --site prisma/migrations/20240101_init/migration.sql:jobs --act leave --why TEXT`.

### Which declarations govern a write

To check a TS/JS write, start with the type of the destination. Prisma `data` values use the database's declared
sets. A TypeScript object can instead have its own closed set. Identical names in two files need not identify
the same type.

#### Find the active Prisma schemas

- Look for `schema.prisma`, a file or folder named by `"prisma": {"schema": ...}` in `package.json`, a script's
  `--schema`, or `schema:` in a neighbouring `prisma.config.ts`. FlowGuard reads each `package.json` from the
  nearest package up to the repository root. It ignores comments in the config and understands quoted keys,
  literal paths and `path.join` or `path.resolve` of string literals following `__dirname`. A variable cannot
  identify the path here.
- Several Prisma files in one folder can form a single schema. They must share at most one datasource and have
  no repeated model or enum. When one is in use, the reader joins their models, enums and datasource. Files with
  independent datasources remain separate even if they sit together.
- A provider template like `schema.sqlite.prisma` can describe a field without being active. If the package has
  Prisma files but no active schema, the reader can fall back to individual descriptions for a model that no
  active schema defines. This also applies to writes in packages whose Prisma files lack that model. Each
  distinct enum supplies its own set and the finding identifies this fallback.
- Prisma and SQL files under a `docs` folder are archived. The reader leaves them out of active and fallback
  selection.

#### Choose the database set

1. Start at the nearest package defining the model. Use its active schema that types the field with an enum.
   Another schema missing the field or a clientless template using plain text (`role String`) does not block the
   enum. When the package defines the model but no active schema there types the field with an enum, no active
   enum applies there.
2. If the package lacks a schema for the model, the first active schema in path order that gives the field an
   enum can supply it.
3. A type imported from a specific generated client selects its own schema. If its field lacks an enum, that
   client supplies no enum. With conflicting enums in active schemas of one package, or another active schema
   that generates its own client and types the field as text, generic writes like `prisma.x.create` and types
   from `@prisma/client` cannot select a set.
4. A SQL `CHECK (col IN (...))` supplies a further set. Use the latest in a migrations folder. Where both Prisma
   and SQL govern a field, check both.

#### Resolve a TypeScript type

A closed string union on an interface, class or object type can define a set. So can `(typeof X)[number]` or
`(typeof X)[keyof typeof X]` referring to an `as const` array or object. Look at `Name.KEY` values, class field
initializers, `this.f = ...` and objects typed using `const x: T = {...}`, `satisfies T` or `as T`.

- For a typed object, use the top-level interface, class or type alias declared in that file. Otherwise follow a
  relative import to the declaring module. Each component's `interface Props` governs its own objects. A
  declaration of `variant: string` leaves the values open. Where neither binding identifies a declaration, the
  reader can use a member's set only if the candidate declarations agree.
- A TypeScript type takes its namesake Prisma model's set only when the import establishes that connection.
  Supported examples include `import type { Item } from '@prisma/client'`, `{ Item as Row }`, `P.Item` via
  `import * as P` and `Prisma.Item` via `import { Prisma }`. The reader does not follow project re-exports of
  client types.
- A relative import can point into the folder named in the schema's `generator` block by `output = "..."`. For
  an output like `../../node_modules/.prisma/central-client`, imports from beneath the directory holding that
  `node_modules` can use the package name `.prisma/central-client`.
- An explicit output directory wins over the generic `@prisma/client`, `.prisma/client` and `generated/prisma`
  spellings. An active schema takes priority over a provider template with the same generator. A failure
  identifies the model field.

The separate “two declarations differ” check also reads exported `new Set([...])` and other named sets. For one
database field, it compares each Prisma schema's enum (including templates, excluding archives), each SQL
description's CHECK and an exported JS/TS declaration named like the enum.

### Delete checks

- A delete can leave NoAction or Restrict children behind. Missing `onDelete` defaults to Restrict unless all
  key fields are optional. The reader checks for deleting, nulling or counting children within the operation,
  including conditions under `OR`. It follows the deleting function's callers up three levels and their callees
  down three levels. JS/TS uses names for this traversal.
- Cascade and SetNull relations and tables whose rows the code never creates or updates are omitted. Optional
  self-relations such as tree parents are normally excluded, including those with a required tenant key. A
  single-row delete outside a loop can still be reported if the code creates rows with that reference set.

### Test scripts in npm packages

If `package.json` names neither Vitest nor Jest in its dependencies or scripts, `init` adds no npm test.
Otherwise, look for the generated static check and the printed command that will run it.

- Vitest uses `flowguard.static.test.mjs`.
- Jest uses `flowguard.static.test.js`. A `"type": "module"` package gets an ES module when its scripts run Jest
  under Node's `--experimental-vm-modules` or have no Jest invocation. Otherwise the test uses CommonJS because
  Jest without that flag loads tests as CommonJS.

The test looks for Python through `FLOWGUARD_PYTHON`, then the interpreter that ran `init` here (recorded in the
ignored `.flowguard/cache/python`), then `python3`, `python` or `py -3`. No machine path goes into the committed
test. The test prints the report and fails on red.

An explicit `FLOWGUARD_PYTHON` that cannot import FlowGuard fails the test and lists the attempts. When
automatic discovery finds no usable installation, the test skips with the name
`FlowGuard check --static (FlowGuard is not installed here: its map checks did not run)`. Other tests continue.

#### Which script gets the test

A script such as `"test:unit": "vitest run tests/unit"` would skip a root test file. If a test script already
names the generated file, including with `./`, there is no need to append it. Otherwise `init` can add the file
to one suitable suite script. Priority goes to `test`, then `test:unit` (including `test-unit`, `test_unit` and
`unit`), then other unit names, shorter names and finally file order.

The following scripts are left alone.

- Watch scripts include a `watch` name part, `--watch` or `--watchAll` unless set to `false`, `vitest watch` and
  Vitest's `-w`.
- Debug scripts include a `debug` name part or a call that waits for a debugger, such as `--inspect-brk` or
  `--inspect-wait`.
- A suite can reach databases or services. Look for a script-name part split on `:`, `_` or `-`, or a whole path
  component split on `/`, that starts with `integration` or equals `int`, `it`, `e2e`, `db`, `database`,
  `smoke`, `acceptance`, `perf`, `performance`, `load`, `bench` or `benchmark`. For example, `src/db` qualifies
  and `src/lazy-load` does not.

#### Which arguments count as paths

FlowGuard must be able to tell which files a call runs. It recognizes options that leave file selection alone,
including `--reporter`, `--maxWorkers`, timeouts, `--coverage`, `--ci`, Jest's `-w`, `--reporters`,
`--coverageReporters` and `--no-watchman`, and Vitest's `--no-color`. Node invocations like
`node node_modules/vitest/vitest.mjs` and `node --experimental-vm-modules node_modules/jest/bin/jest.js` can
also identify a runner.

A separate root, folder, config, project, test name, shard, changed-file filter, ignore pattern or unknown
option can alter selection. FlowGuard leaves that call untouched and does not count it as running the file. It
can suggest an explicit edit like appending `&& vitest run flowguard.static.test.mjs` when the script is `test`,
runs named paths or there is no other route to the file.

An option value is never counted as a file path. These cases matter when reviewing the edit.

- A valued option takes its next word (`--reporter dot`). A prefixed option (`--coverage.include src`) or
  Vitest's `-u` or `--update` takes the next word if it is not another option. Thus
  `vitest run --coverage.include src` already runs every file.
- Vitest's `--silent` takes only `true`, `yes`, `false`, `no` or `passed-only`. Vitest 3.1 and later reject
  other words there. Earlier releases read `--silent tests/unit` as a flag and path.
- A flag can take `true` or `false`. This includes prefixed Vitest booleans like `--coverage.enabled` and
  `--sequence.shuffle`.
- For options whose parsing varies across Vitest versions, FlowGuard can also accept `yes` or `no`. Another word
  makes the call ambiguous. For example, Vitest 3 runs `--coverage.all tests/unit` on that folder while Vitest 4
  runs every file. This affects `--coverage.all` and boolean `--poolOptions` flags dropped in 4,
  `--coverage.thresholds.autoUpdate` (valued from 4), `--coverage.thresholds.perFile` (valued from 5) and the
  Vitest 5 options `--coverage.excludeAfterRemap` and `--coverage.autoAttachSubprocess`.
- Jest's `--reporters` and `--coverageReporters` take every word up to the next option, even after
  `--reporters=default`. Other `--option=value` forms take no further word.

#### Review the suggested command

The new path normally goes last. When a trailing option could consume it, the path goes immediately after the
last existing path, as in `vitest run tests/unit flowguard.static.test.mjs -u` or
`jest tests/unit flowguard.static.test.js --reporters=default`. The same precaution applies to `--silent`. If a
script cannot be edited without changing other text, `init` prints a replacement and tries the next script.

A suggestion for a specific script uses its runner invocation. Other suggestions normally start with
`vitest run` or `jest`. For a Jest ES module test, a call without `--experimental-vm-modules` cannot load it and
does not count. FlowGuard uses the first script with that flag, retaining only `cross-env`, `NODE_OPTIONS`
restricted to that flag, Node with the flag and the runner. It drops other settings such as database URLs and
debugger flags. The fallback is `node --experimental-vm-modules node_modules/jest/bin/jest.js`. The standalone
command uses `npx` only where the shell needs it.

Look for `npm test` only when the eligible `test` script runs every file or names this one. Otherwise use the
printed `npm run <script>`. If no eligible script runs the file, `init` identifies the gap, names the untouched
suites and gives the manual edit.

### Existing pytest setup

`init` accepts a recognized `tests/test_flowguard_intent.py` by its syntax tree, including the docstring.
Formatting alone can preserve the match. A file containing other code gives
`an existing test needs merging with the intent sentinel`. Review that test before merging. `init` writes
optional registration at the repository root and can remove earlier hard registrations. Review the instructions
and owner region in `AGENTS.md`.

The installed pytest entry point prepares verification before project conftest imports.
When entry-point autoloading is disabled, the generated root conftest still loads FlowGuard before descendant
conftests.
If the root conftest itself imports application code in that mode, use
`python -m pytest -p flowguard.intent.plugin` for early verification. `init` lists test folders that still
import removed modules.
Keep project helpers such as the former `flowguard.testing` helpers in your own tests. Update obsolete imports
and continue to exercise the affected behavior.
For an old 0.70 workflow or pinned installation, run `python -m flowguard init` with FlowGuard 7.x first and
review the changes to `AGENTS.md`. FlowGuard 8.0 refuses the obsolete workflow before writing project files.
Historical notes and minimum versions can stay. After updating the rules block, `init` also lists remaining
old commands by line number. Review the context before editing a warning or prohibition.

Untouched functions are quiet in the ordinary block. A standalone `check --static --all` lists their saved
Python runtime refusals for the same baseline and source sites, with `not touched by this change` and the run
that reported them. `show --last` keeps the reasons with that runtime record.

<a id="the-vitest-execution-side-minimal"></a>

## Vitest execution

### Configuration

For an ESM Vitest project, `init` writes `flowguard.vitest.mjs` and can add two marked lines to
`vitest.config.*` or `vite.config.*`. One imports FlowGuard and one places `flowguard()` first among the
plugins. If neither config exists it can generate `vitest.config.mjs`. A CommonJS config is left alone with
manual instructions. Remove the inserted lines or generated config to undo this wiring. Jest uses the static
test only.

The generated plugin activates for a Vitest run on Vitest's own servers. Outside Vitest or in a worker
identified by `VITEST_WORKER_ID`, the generated module returns no plugin and starts no Python. Builds and
servers launched by a worker can inherit its environment. Normal Vite builds, previews and servers need no
FlowGuard installation.

When no automatically discovered Python can import FlowGuard the adapter prints a notice and lets ordinary tests
run. An explicit `FLOWGUARD_PYTHON` that cannot load it stops the run with the attempted interpreters. Review
the generated files after an upgrade.

### Recording and package isolation

When Vitest loads its config, the generated plugin asks `flowguard.intent.vitest` to prepare a plan. A run that
has nothing to wrap still prints the headline.

- A production `// flowguard: same NAME` mark selects a copy on every run. The recorder supports module-level
  functions such as `function f` and `const f = (...) =>`, as well as functions held in a module-level `const`
  object literal.
- A test-side mark can identify a rule's home. The plan includes it when this change edits its code or a
  constant it reads. This includes constants in the same file or imported by name directly from the declaring
  file, as in `import { STEP } from './limits.mjs'`. A re-export through another file breaks the link.
- The report retains that test-side comparison only when a rule actually binds the home. This applies in
  `__tests__`, `tests` and `test` folders too. Look at the end of the `changed` detail in `show --last` for the
  reason, such as `the home of rule INCREMENT: compared because a constant it reads changed: STEP`.

#### Overlapping runs

FlowGuard caches the plan by baseline commit, whether that commit is a recorded task start or the HEAD fallback,
and changed files. The start note identifies the plan for a report. Each preparation leases its plan. Each
report releases one lease. A later preparation can remove unused plans when no start note or live lease protects
them. A lease expires after 24 hours.

Each package shows the last run to report. Two concurrent runs in one package share the latest preparation's
wait information, so the earlier run can display the later waits. If the plan disappears after lease expiry or
manual deletion, the report says
`not compared: the calls this vitest run recorded (its plan was removed after its preparation) -> not a failure`.
The ordinary test result determines the exit code in that case.

Outside Git, before the first commit or with a missing recorded task commit, same-name copies can still be
compared to each other. `no baseline: nothing compared` refers to the historical comparison.

#### What a worker records

For a hoisted function the plugin attaches the recorder before the first module statement. For a `const`
function or object member it attaches after the declaration. It records the test supplying each of up to 20
distinct inputs per function. Later calls still execute. They add neither recordings nor counts.

- A direct `undefined` return, including falling off the end, differs from `null`, the string `'undefined'` and
  a missing observation. A missing observation stays unverified.
- Supported arguments and other results include `null`, booleans, strings, finite numbers, supported Dates and
  arrays and plain objects of these values. For each argument and the result, allow at most 200 arrays and
  objects, nested at most seven deep counting the value itself. Primitives do not count.
- Only property descriptors are read. Getters, proxies, class instances, `toJSON`, symbol keys, holes,
  `undefined` arguments or nested values, `-0` and keys beginning with `$` prevent data recording. The recorder
  does not run project code to classify a value or run the function again.
- Unsupported arguments consume none of the 20 slots. With a supported result, these calls can be counted once
  per call, for example `compared on 5 inputs: agree; 3 calls not recorded (non-JSON arguments)`. When recording
  stops at 20, no such count is given. Look for `not compared` and
  `only JSON data arguments and results are recorded`.
- When the function throws, the recorder keeps supported arguments and forwards the original exception. The
  isolated replay supplies the exception class, name and message. FlowGuard reads the baseline and copy
  functions from source for that replay.

### Replay and verification

After the tests, FlowGuard's Vitest project (Vitest 3.2 or later) runs the `FlowGuard execution side` case.
Python reads the current and baseline function source and eligible helpers. It removes types, `as`, `satisfies`,
non-null assertions and type arguments. A separate Node process runs each replay in a fresh `vm` context with a
timeout.

- Only supported JavaScript built-ins are available. `console`, `process`, `require`, `fetch` and timers are
  unavailable. `Date` without arguments, `Date.now()` and `Math.random()` are refused.
- Literal `const` declarations, supported arithmetic and named imports of a relative file's literal constants
  can be read directly. Relative declaration-only modules and their declaration-only dependencies can supply
  functions or classes, including error types.
- Unsupported results, enums, namespaces, decorators, JSX, parameter properties and unavailable bindings can
  prevent replay. Check the diagnostic for the actual reason, such as a use of `this` or `await`.
- The compact reason distinguishes `sealed execution timed out` from `sealed execution failed`. `show --last`
  includes the limit or failure text. A thrown error with its own `ERR_SCRIPT_EXECUTION_TIMEOUT` code can look
  like a timeout.

### Interpreting Vitest results

- `changed` compares edited agreement functions on inputs that still fit the baseline. If a supplied position
  has a different parameter name, the input is `not compared`. An unused trailing parameter can remain
  compatible. Compare the old and new values and explain intended changes.
- `same` uses [the group sample](#what-marked-copies-compare) and judges each pair and input separately. An
  existing disagreement can be `before` or carry its known decision. A newly broken agreement is red.
- An intent rule on a TS/JS function uses only actual synchronous calls captured at that function. Replay cannot
  manufacture examples for the rule. Source checks and load errors still apply. A function whose imported
  dependencies prevent replay may still provide a real result. Inspect the finding for that specific input.
- When an agreement function, its mark or a relevant binding changes, the adapter can name it as
  `not checked in this run` if the worker reports establish no test reached it. It needs a complete recording
  with a working recorder in a test worker, or evidence that reporting workers never loaded the module.
  Incomplete observations can give `not compared` with the actual reason.
- `flowguard.static.test.mjs` supplies map findings to this run. Each appears once. If this test is filtered out
  or fails to report, the report names the missing map check separately under `not compared`. Check ledger and
  agreement coverage before relying on a zero-red result. The closing block follows Vitest's summary and moves
  to stderr when a JSON, JUnit or TAP reporter owns stdout.

A supported Date has finite native time and only constructor keys on the instance and any subclass prototypes.
This includes the Date created by Vitest fake timers. Reports spell it as `Date(2026-01-31T00:00:00.000Z)`.
Sealed replay uses the reporting process's time zone for local time methods. A time zone set inside a test
worker applies only there.

The generated static test prints a preview of its reds while other Vitest tests continue. The run's closing
block is the result. Run `python -m flowguard init` to refresh an earlier generated static test.

If the Vitest recorder cannot save a call or its summary, the application call keeps its original return value
or exception.
The closing block names the storage error under `not compared: vitest recording incomplete` and keeps any reds
it could still verify.

Matching exceptions from synthetic inputs produce no finding. Matching exceptions from recorded inputs remain
visible as `not compared`.

A module-level const object can hold a comparable synchronous method, arrow function or function expression. For
example, `export const service = { label(active) { return active ? "On" : "Off"; } }` supplies `service.label`
when a `// flowguard: same NAME` line above the member marks it. The key must be a plain name, present once in
its literal and protected from later spreads. Getters, setters, class members and objects created by a call such
as `Object.freeze({...})` are outside it: a `same` mark on one is reported with the reason it is unavailable.
Vitest filters the recorder frame out of printed stacks before invoking the project filter. Raw `error.stack`
and reporter `failureMessages` retain the recorder frame, which can count toward `Error.stackTraceLimit`. The
built-in `util.types.isProxy` sees the Proxy and `Function.prototype.toString.call` gives its native
representation.

The test case then fails with one line, `FlowGuard: 1 red, see the FlowGuard block at the end`, so the red is
also in vitest's results (JSON `failureMessages`, junit) and in the exit status.
When filters leave that case out, or Vitest schedules an isolated single-worker group last, teardown judges the
run.
The red then appears in the closing block and exit status. Vitest writes its JSON and junit results before
teardown.

Jest, CommonJS, class methods, default exports and promise results stay outside this runtime observation.

## Review structural findings

Use `python -m flowguard check --static --all` for source-only review, including same-name structure findings.
Use `python -m flowguard check --all` for the pytest route and additional executable copy discovery. A
structural warning can appear as `impact` for something new, `before` for existing problems or `known` when a
record applies. A failed explicit agreement or a write outside a declared value set can separately be red.

### Declared sets and finding identity

- A `values:NAME` finding identifies the first set for a field. Sources are considered by kind and declaration
  location. An active Prisma enum takes precedence over a guessed one. The remaining sources include SQL CHECKs
  and TS member types.
- Additional sets include a location in the identifier. Examples include
  `values:Account.status:prisma/migrations/` for one migration history and `values:Props.variant:src/Button.tsx`
  for the first TS file declaring the member, even when it imports an alias. A schema folder uses its directory
  name. A repeated migration for the same set need not change its ID.
- Recheck decisions after introducing an earlier declaration or a higher-priority source. The new first set can
  take the existing unqualified ID and its known entry. The old set can reappear with a qualified ID. Review the
  stored scope before recording the decision under a new name.

### Schema and relation differences

1. **Columns.** Each SQL description and Prisma schema counts once. A schema folder counts as one schema. The
   map compares related descriptions and follows SQLite table rebuilds. SQL generated as a string at runtime
   supplies no static declaration. A separate client schema containing only columns and tables present in the
   database it reads can be a projection. SQL and Prisma copies under `docs/` are archived by default. The
   `archives` array in `[tool.flowguard]` replaces that default.
2. **When an old finding reappears.** In a SQL file, editing a CREATE TABLE, ALTER TABLE or DROP TABLE statement
   can bring up problems on that table. This includes edits to a CHECK or an internal comment. A change confined
   to another table does not trigger an old column or declaration problem here.
3. **Delete rules.** The `ondelete:A~B` finding uses path order. A schema directory has a trailing slash and the
   root uses `./`. Compare mapped table names, foreign-key columns and parent tables. Renaming models while
   preserving `@@map` and `@map` can keep the same relationship. Differing key lists can still match by tables
   and a shared column.
4. **Missing foreign keys.** A relation can be absent when the tables and key columns are present but a matching
   `@relation` is missing. An absent table or column belongs to the columns check. A second client or a copy
   with the same provider and datasource URL may omit a relation in the schema it reads. Compare available
   relation actions and inspect column differences independently.
5. **Datasource identity.** If a schema omits an inline URL, the lookup can use `datasource: { url }` in the
   `prisma.config.*` that names it or the containing package's schema. With no explicit path the lookup
   considers the configured folder's `prisma/schema.prisma`. It recognizes `env('NAME')`, `process.env.NAME` or
   a string. Dynamic expressions leave identity uncertain.
6. **Defaults.** NoAction and Restrict count as one. A relation without `onDelete` defaults to SetNull when all
   key fields are optional, otherwise Restrict. A provider template that cascades where another schema restricts
   can prompt review. An edit to either schema touches the finding. New differences can be listed separately
   from existing ones.

### Missing owners, creators and labels

- Three or more files writing a field without a registered writer agreement can prompt inspection. In Python,
  FlowGuard counts each defining class separately. Unresolved writes form their own group.
  `show Model.field` still lists all matching locations, including those with the same spelling.
  A missing partner on a registered `together` agreement has its own check.
- A model that production code reads or deletes can lack a visible creator in the mapped code, migrations and
  seeds. The notice identifies earlier readers where known. Prisma views and tables only updated are different
  cases. Check external data sources before adding any creation code. Record an intentional external creator
  with `python -m flowguard known add uncreated:Job --act leave --why TEXT`.
- The labels check follows production JS/TS object tables and `[{ value, label }]` lists. Tables sharing at
  least three keys and one label can disagree on another label. A missing key in a table, including one holding
  codes, can also appear. A change to the table or its keys and labels can produce `impact`. Historical
  disagreement surfaces on edits to its declaration lines. Unrelated edits in the same file stay quiet.

### Record what a review established

Run the relevant full review first. Use `python -m flowguard known add NAME --act leave --why TEXT` for an
intentional difference and supply `--site path:symbol` if a line has no usable location. `leave` keeps the issue
open in the brief. `ignore` applies only to automatic structure false alarms. Its matching members remain
counted separately and leave the brief's open count. It cannot excuse an out-of-set value. A verified historical
group can use [a review with evidence](#review-historical-findings).

### Read copy differences

The `copies:` step states how strongly the functions resemble one another. Use a single implementation when
possible. Mark separate copies that must agree. A decision to keep independent behaviour belongs to the owner.
If an automatic match is a false alarm, use the exact finding name in
`python -m flowguard known add copies:NAME --act ignore --why TEXT`.

- A changed member can name copies whose bodies differ. A newly added two-file group can appear in one impact
  line even though each member counts separately. A prior difference can be `before`. Open its detail for the
  proposed step.
- `show --last` includes locations, signatures, similarity to the first copy, resolved callers and the first
  visible body difference. The comparison uses up to 400 lines from each body with line endings normalized and
  runs of whitespace folded. It locates a textual difference. Tests establish the actual answers.
- `known add` records the full group's sites even when the short report named only the touched member. Inspect
  each place before recording a decision.

<a id="removed-in-50"></a>

## Upgrade older projects

Read the [8.0 upgrade guide](upgrade-8.0.md) before changing a version pin or recording new input forms. The
[7.0 guide](upgrade-7.0.md) explains which edits still receive comparisons. The [5.0 notes](upgrade-5.0.md) list
earlier removals, example inputs and exact replacements. Obsolete CLI forms can exit 2 before project files are
read. Two useful messages for recognizing an older skill are

- `flowguard: read was removed in 1.0 -> python -m flowguard show "words"`
- `flowguard: try was removed in 5.0 -> python -m flowguard new-task, check or show NAME`

Removed source forms can produce red input findings at the declaration. Follow the specific replacement before
relying on any other declaration in a file that failed to load. Update the skill separately from the package.

Across 8.x the compatibility promise covers CLI commands and options, exit codes, the skill ID, public SDK names
and the meaning of 8.0 saved inputs, including `[tool.flowguard]` keys. Output wording and caches may change. An
8.x minor gives a nonblocking notice before any removal in 9.0.

## Generated source queries

The base installation maps Python, Prisma and SQL. Install the `languages` extra to map JavaScript, JSX, TypeScript
and TSX. The map loads each optional grammar on demand and reports an unavailable grammar.
`[tool.flowguard] exclude = ["translations/*.ts", ...]` lists files the map never reads, beside its own defaults
(`.flowguard/`, `.git/`, `__pycache__`, `node_modules/`, `dist/`, `build/`, `.venv/`, minified JS); the patterns
are paths from the project root, `**` crossing folders and `*` one folder name.
One decision (`store.mapped`) picks what the map reads, what changed against the task baseline and what is read
at that baseline, so a listed file is never parsed, also when it differs from the baseline, and its reader need
not be installed (Qt Linguist `.ts` catalogues are XML, not TypeScript); a source inside an interpreter or
dependency environment (a folder with `pyvenv.cfg`, `site-packages`) is left out the same way. A change of
pyproject.toml runs the map checks in pytest too.
When it takes files out of the map, each `same`, `together` and `writers` agreement their baseline versions held
is a `loosened` line:
`loosened: same RATE removed from app/b.py:rate (its file is now excluded by [tool.flowguard] exclude) -> name it in your report; loosening an agreement is the owner's decision`.
A baseline pyproject.toml that is no UTF-8 text or no TOML (a conflict marker, Latin-1 bytes), which the change
may repair, leaves those files unknown: one
`not compared: the files this change takes out of the map (baseline pyproject.toml does not parse: Invalid statement) -> not a failure`,
in the parser's or decoder's words (`show --last` gives them whole), never red, and the other map checks run.
Each `[tool.flowguard]` key has its TOML type. `roots`, `exclude`, `authority_docs`, `propagate` and `archives`
are arrays of strings. `intent` and `skip_policy` are strings, `screen_lines` is an integer and `ledger` is a table.
Each reader uses `store.project_config` to check the `tool` table, `[tool.flowguard]` and the keys it reads.
The import roots reader reads `roots`. A reader of a baseline file judges only the keys it requests.
At the baseline that is `exclude` for the files a change takes out of the map, which is unreadable the same way
when it has another type, its line naming the key and the type found
(`baseline pyproject.toml: tool.flowguard.exclude is an integer`, detail `(not an array of strings)`; an array's
item by its place, `exclude[1] is an integer (not a string)`), while another key of another type there
(`screen_lines = "40"`) is not read and the loosened lines stay.
It is `authority_docs` for a document source judged at the baseline, read only when the baseline's document
holds the source's words: a document gone there, no text there or without the words there failed at the task
start whatever `authority_docs` held, so that source is `before`, as with a readable file.
When the words were there and `authority_docs` cannot be read, whether the change broke the source is not known,
so a rules.toml entry is
`not compared: source rule.exact-add (baseline pyproject.toml: tool.flowguard.authority_docs is an integer) -> not a failure`
and an intent rule is unverified with that reason, `show --last` adding what is wrong now, and a rule whose
commit before it holds such a file is provisional.
The project's own file is read for every key and refused as one that does not parse, its text naming the file:
`flowguard: pyproject.toml: tool.flowguard.exclude is an integer (not an array of strings)` or
`flowguard: pyproject.toml does not parse: Invalid statement (at line 4, column 1)`, exit 2, from every command
and a vitest run's preparation, and `ERROR: ...` with exit 4 from pytest, never a traceback.
A Python file's agreements are its baseline facts; a JS/TS file's are read from its `//` comment lines as text,
without its grammar, so a `same` there is named by its line (`same RATE removed from web/b.ts:2`) and a comment
after code on its line is not read.

An included file with an unavailable reader stops `check --static` with exit 2 and an explanation naming the
file and reader. Install the appropriate extra from the project's trusted pin or exclude files the map should
not read.

In pytest the same error, and any other that stops the map checks (Git, the cache), is one red line after
pytest's own summary, `red: map checks: web/a.ts: typescript reader unavailable: ...` with that step, in JUnit
XML the `flowguard::session` case; the tests' own outcome stays and the run exits 1.
`show --last` adds that the map checks did not run, and, when the map could not be built as the session began,
that the homes of rules that no flowguard comment names, and the functions a flowguard comment names that import
a constant this change alters, were not compared; an intent rule bound to a flowguard comment is then not
compared (`not run: the map could not be built`).
A `pyproject.toml` whose packaging or pytest tables the map's import roots cannot read (a package's own below
the root, a template, a conflict marker) declares no import roots to FlowGuard, as an unreadable `setup.cfg`;
its package root stays. Python has the full executable behavior anchors; TS/JS has the minimal vitest execution
side described above. Foreign syntax supports navigation and explicit source checks; it does not execute the
application or replace a compiler.
The map joins a TypeScript overload group to its implementation and lists the signatures in `show`; the resolved
call names that body. Dynamic calls, overload dispatch requiring type resolution and external bindings remain
unknown with reasons.

### Map API and coverage

`flowguard.structure.build(root, store_path=store, roots=['src'])` can use an explicit store and source roots.
Close the handle when finished. Supported queries include `nodes(file=...)`, `functions()`, `tests()`,
`calls(include_reads=True)`, `imports(declarations=True)`, `assignments(include_unknown=True)` and `handlers()`.
The query keywords and returned row keys are part of the public integration.
`flowguard.structure.query.handler_outcome` inspects a handler's statement list. The pytest entry point and
generated intent sentinel remain supported.

- `graph.capabilities()` gives actual languages, files, parser errors, available grammars and supported queries.
  Use `graph.query_coverage()` for the scopes this handle actually served and any unavailable or failed sources.
  Direct library callers can use `reset_query_coverage()` between queries.
- `functions()` tracks node coverage. Assignments and keys are tracked. `calls(include_reads=True)` also
  requests symbol reads. Explicit file and language filters such as `language="python"` can scope an intended
  query.
- JS/TS supplies handler and literal facts. Fixed queries for full symbol reads, test discovery and literal sets
  remain unsupported there. Scope each claim to the facts actually returned. A source map cannot replace
  compilation and execution.

### Shared caches and concurrent runs

The shared cache is invalidated by source changes, reader/grammar versions and project parser configuration such
as `tsconfig.json`. Unsupported configuration, dependencies outside mapped roots and unresolved bindings stay
unknown; cached syntax is not evidence of successful compilation or execution. Several FlowGuard runs may use
one cache at once (the checks of two packages, a vitest run beside `check --static`).
A build reads the files and plans against the map in one read transaction, parses the files that changed with no
transaction open, and takes the write lock only to plan once more against the map as it then is and write what
still differs: a file another run wrote with the same bytes meanwhile is left as it is, a file saved again since
the parse is parsed again under the lock, and a map that already holds the files takes no write lock. So one run
waits for another's write, never for its parse.
Every connection, reader or writer, waits up to 30 s for another run's lock; a write that has waited 5 s says so
once on stderr,
`flowguard: waiting for .flowguard/cache/map.sqlite (another FlowGuard run is writing it; 5 s so far, at most 30 s)`,
and a wait that runs out stops with sqlite's error and its text.

Vitest preparation can record lock waits in that package's start note. The run reports them in its headline
because preparation stderr may be hidden. Two overlapping preparations in the same package can share the latest
wait information.

Fingerprints help find changed code and possible moves. They do not establish cross-language equivalence or
prove behavior merely because names or shapes match.

## Use hierarchy only when it removes repetition

Declare a lower reading with a Flow node and relate that reading to the upper rule. The scenario relation
connects actual lower and upper readings. The engine derives the logical input binding and supplies verified
joint witnesses, including those from explicit child Flows. Lower sources and anchors must pass. Closed Boolean
and enum domains can have complete finite coverage. For open domains, the report states the bounds of the
supported partition.

Keep behavior decomposition in those actual Flow relations. Existing ordinary tests keep the application's
assertions, setup and cleanup.

Use source anchors for the nodes, edges and reading relations of a complex flow. See the
[3.0 guide](upgrade-3.0.md) for legacy input migration and the [4.0 guide](upgrade-4.0.md) for the execution
boundary.

A `Node(..., model="CHILD_FLOW", phase="return")` can consume a registered child Flow's output. The child
exports one existing Rule through an explicit `Relation(..., actual=Read("end"), on="end")` at a terminal
return/raise node; the parent names that same source anchor and phase. Its Rule contract and joint witnesses
still apply, and the child graph's finite and runtime checks must also pass on the same observed invocation
batch.
Deleting an internal save cannot leave that parent green merely because the exported boolean stayed unchanged. A
test-entry Flow can supply the existing ordinary-test scenario binding separately from the production graph.

Each exported event needs one declared production start call in the child graph. Its matching return can be the
export; nested check/save calls remain steps inside that start. Different invocations retain separate event
scopes and share only coverage accounting. Missing or multiple exports, unregistered Flow objects, cycles,
unavailable source identities and unobserved model edges remain grey.
There is no fixed ten-layer depth cap; keep each layer near ten meaningful nodes so it is understandable. A
flow's finite model is its graph, each node one state, and it is fully explored without a default fixed state
cap; an invariant over a state field stays unverified. A same-named Rule or saved green metadata does not verify
a child graph.

A Flow checks the declared finite model and observed anchor paths. Other source routes remain unverified.
Exercise each required route in the tests.

### Diagnosing unavailable readings and moved functions

For a Python function with no comparable reading, the report counts its location once. Inspect `show --last` for
every recorded reason, such as a non-JSON argument, a dataclass result or a function first defined during this
task. A calibrated test names the exact pytest ID including its parameter ID and gives its count of calls
reaching the anchor.

Git renames can connect historical code to the new path. A unique fingerprint can preserve the identity of a
same-file function rename. Replacing a marked copy with a direct import of its reference gives `impact`.
Deleting it without that import or leaving the function and removing its mark loosens the agreement. A missing
known site stays an input problem. Use any suggested function or surviving sites to check the intended scope.
