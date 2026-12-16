# Upgrade to FlowGuard 8.0

8.0 is a **major release**. Keep each project's existing pin until you can migrate it and its CI
together. A skill update alone does not change the Python package an existing checkout runs.

## Start with the project you have

1. Preserve the original inputs, tests, expected values and archived requests. Run the old checks in
   a clean copy. Resolve any existing failures independently of the upgrade.
2. Find the row below that matches your pin. Retire obsolete declarations and options while you can
   still compare outcomes with the old environment. Check each saved exception against its source.
3. Change the pin in every development and CI environment **before** writing an 8.0-only form.
   Install from the project's Git tag in a separate test environment. Keep the `languages` extra
   for JS/TS. Use a separate checkout for each version when comparing results.
4. Preview `python -m flowguard show AGENTS.md`. With owner approval, run `python -m flowguard init`
   once and review the diff. Existing shared instructions can need a refresh. A held FlowGuard
   block in `CLAUDE.md` can be refreshed too. No vendor file needs to be added. Check that the AI
   actually reads the shared instructions.
5. Run `python -m flowguard ledger check`, `python -m flowguard check --all` and the project's
   regular tests. Include the project's Vitest run if using that adapter. Inspect the full report,
   including newly visible historical copies, open questions and expired reviews. Keep unrelated
   legacy cleanup separate. Do not grant a new exception just to restore a passing run.

| Starting pin | What to review first |
| --- | --- |
| `v2.1.1` | Follow the [3.x binding migration](upgrade-3.0.md), then the [4.x](upgrade-4.0.md), [5.x](upgrade-5.0.md) and [6.x](upgrade-6.0.md) guides in order. Use the matching historical environment for each step. Replace `structure_rule` and `allow` with ordinary tests or documented ledger entries where applicable. Review source anchors before leaving the old bindings behind. |
| `v6.2.0` | Review the [7.0 change](upgrade-7.0.md). Cover unmarked edited functions with ordinary tests. Keep `same` on necessary copies. Use 7.x as a bridge for the older formats below. |
| `v7.0.0` | Follow this guide. Remove the retired forms from tests, configuration and CI. Keep supported rules, documents and request bytes. Run the same project tests on each pin. |

## Make the connection explicit

Keep a short list of obligations that really apply to every task. Record a local decision once.
For example, given an archived R1 with the two quoted sentences, the catalog could contain

```toml
[rule.records]
text = "Retain receipts."
source = 'R1 "Keep receipts."'
every_task = true

[rule.period]
text = "Allow up to three days."
source = 'R1 "Loans last at most three days."'
```

Place the local pointer above the function where the decision is made.

```python
# flowguard: rule period
# flowguard: same WINDOW(days: int) -> ok: bool
def allowed(days: int) -> bool:
    return days < 4
```

- Use the Boolean `true`, never the string `"true"`. Omit `every_task` on local rules. The shared
  owner region is generated from the catalog. Editing that region by hand can leave it stale.
  Refresh it with `python -m flowguard docs` after checking the catalog.
- A pointer names an existing rule. A misspelled ID has no valid target. Use a source comment
  on each relevant function. `sites` belongs to known entries, not catalog rules. A link on a test
  helps find the test. Check that its assertions actually exercise the decision.
- A task description can help rank the brief. Translations and paraphrases can miss the relevant
  words. Before changing this function, use `python -m flowguard show loans.py:allowed` and
  `python -m flowguard show rule.period`. Follow the quotation and any explicit replacements.
  A code edit alone cannot revoke the owner's decision.
- Keep an independent expectation for a boundary. Here `assert allowed(3) and not allowed(4)`
  checks the cutoff. Two copies that both allow four days can still agree with one another.

## Reading the same project in 7.0 and 8.0

The fixture in `tests/intent_engine/test_upgrade_8_0.py` includes the loan decision, a test,
a question, a fallback, a document, a saved request and shared instructions. The table gives the
exit codes for `python -m flowguard check --static` and `python -m flowguard check`, in that order.
Each variant starts from the same inputs. Review variants add TypeScript writers, a Prisma field and duplicate
declarations. Each proof comes from the stated version's review command.

| Saved input | 7.0.0 | 8.0 |
| --- | --- | --- |
| Existing rule, question, fallback and about marker | 0 / 0 | 0 / 0 |
| Add only the pointer | 0 / 0 | 0 / 0 |
| Keep an owner region beside the pointer, omit `every_task` | 0 / 0 | 0 / 0 |
| Include `every_task = true` | 1 / 1 | 0 / 0 |
| Existing writer review with a matching 7.0 proof | 0 / 0 | 0 / 0 |
| New writer review with a `structure-v2` proof | 1 / 1 | 0 / 0 |
| Review of a declarations finding in 8.0 | 1 / 1 | 0 / 0 |

The old version can pass while ignoring a pointer or owner region. In the third variant, a
7.0 refresh kept the owner region. An 8.0 refresh cleared it because no rule requested the region.
Both added shared rules and refreshed the existing block in `CLAUDE.md`. The 7.0 errors follow.
The review lines come from the full report, which keeps the parts the short
report folds away.

```text
red: rule.records: unknown key every_task (a rule has only text and source) -> correct [rule.records] in rules.toml
red: known.writers-job-status: fingerprint needs a supported structural proof: rerun known add for the finding -> correct [known.writers-job-status] in .flowguard/known.toml
red: known.declarations-backlogcontrol: act = "reviewed" needs an exact structural finding with complete review evidence; fingerprint needs a supported structural proof: rerun known add for the finding -> correct [known.declarations-backlogcontrol] in .flowguard/known.toml
```

Keep a valid old review with its original proof. If the evidence changes, inspect the exact current
finding and record a fresh review only if still justified. Changing a fingerprint prefix by hand
cannot reproduce the review. To return to 7.0, use the original inputs with the corresponding
source revision. Preserve later owner words and decisions when planning the return.

Run `python -m flowguard show --last --full` to inspect the saved result. An old report can say
`tests not recorded by FlowGuard 7.0`. Run the tests again to collect that evidence. A partial
Vitest run can have its own entry beside the complete run. Check which package and run you read.
After a cut-off report, check for a newer run that started without reporting. A green earlier run
cannot establish what the interrupted run verified.

## What the checks can establish

- A Python run cannot exercise a JavaScript rule home. Run Vitest with the FlowGuard adapter.
  For rules it checks observed synchronous calls with JSON data, up to 20 distinct inputs per
  function. A direct `undefined` result is distinguishable from `null` and a missing observation.
  Async services and unobserved cases need project tests. A static pass alone is insufficient.
- A handler entry list depends on observable calls. Python 3.11 cannot supply this reach evidence.
  A test reaching a fallback can still assert the wrong thing. Keep explicit tests of the expected
  response, including missing values. Concurrent operations and consistency across stores need
  their own integration tests.
- Matching names can reveal separate groups of copies. Similar implementations with different names
  are leads on request. No general check finds every silent default or every reintroduced bug.
  A change near an open question can make it worth revisiting. The owner still decides.
- Only records the project keeps can be retrieved. Reading the brief, adding precise links and
  checking the final report are still the agent's work. FlowGuard cannot know if an old decision
  is still wanted, or guarantee that agents comply. Its value over well-kept notes and tests depends
  on the project and cannot be inferred from a short demonstration.

## Stability within 8.x

8.x keeps the 8.0 CLI commands and options, exit codes, skill ID, public SDK names and saved inputs.
The latter keep their meaning, including `[tool.flowguard]` keys, rules, known entries, ledger
entries, document markers, original inputs, owner archives, literal rows and agreement comments.
Output wording and disposable caches can change. A future removal gets a nonblocking notice in
an 8.x minor release and can take effect only in 9.0 with migration instructions.

## Running alongside Python tracing tools

On Python 3.12 and 3.13, another tool can suppress the first instruction of an exception handler.
When FlowGuard detects a conflict or sees the other tool change its observations, it reports
that reach could not be verified. Rerun separately to establish which tests entered the handler.

Use separate runs for tools that combine global function entry or resume events with instruction
tracing on individual functions. Python cannot list those local settings on undiscovered functions.
Enabling global discovery can silence the other tool there, even after the check ends. A tool
switched on and off between observations may also escape detection.

## Replace a Python states declaration

Look for imports or calls of `states()` in the project's intent files. Older declarations such as
`states('orders:Order.status', ['open', 'returned'], source=...)` now report
`states() was removed in 8.0 -> write an ordinary test, or a rule with rows`.

Use the existing project tests to exercise the writers that change the field, and assert their results. For
example, if `Order.open()` and `Order.return_item()` are the project's two writers, call both in tests and
assert the status each one writes. Use a rule with rows when the project already checks the underlying decision
at a recorded agreement. Keep the original source with that decision. The source comment
`# flowguard: states Order.status = open | returned` remains available for statically readable writes.

## Replace retired rule options

| Former option | Migration |
| --- | --- |
| `overrides=` | Write the approved exception in the predicates. Make the answers agree whenever both rules decide a case. |
| `supersedes=` | Keep the rule ID and its homes. Update its citation and use `row(retired=...)` with a reason for an old case that no longer applies. |
| `total=` | Exercise the required cases in an ordinary test. `show RULE` lists the classes a rule leaves undecided. |
| `uses=` | Declare real lower readings with an explicit Flow node and relation. An ordinary test can exercise behavior outside that evidence. |
| `confirmed=` | Cite the stored owner words, a recorded choice or an authorized document directly. |

A project that requires a result for every Boolean pair can give its ordinary test the four combinations. For example,
if a dispatch rule accepts only approved requests, cover these cases with the project's actual `dispatch` function:

```python
import pytest

@pytest.mark.parametrize(
    ("approved", "rush", "expected"),
    [(False, False, False), (False, True, False), (True, False, True), (True, True, True)],
)
def test_dispatch(approved, rush, expected):
    assert dispatch(approved, rush) == expected
```

For the owner's archived words, `flowguard req add --supersedes` continues to record that a newer request replaces an
older one.

## Remove the old check report setting

Delete `check_lines = ...` from `[tool.flowguard]` in `pyproject.toml`. FlowGuard used a fixed report budget even when
this setting was present. Rerun your check and use `python -m flowguard show --last --full` to see every finding.
`screen_lines` still controls the compact output of `show NAME`.

## Migrate C, C++ and C# agreements

FlowGuard 8.0 no longer maps these files. The former suffixes are `.c`, `.h`, `.cc`, `.cpp`, `.cxx`, `.hh`,
`.hpp`, `.hxx` and `.cs`, including case variants such as `.C`. A `flowguard:` comment, a `same` copy, or a
rule or known entry naming one of these files as a site gives a red input finding with this migration step.

```text
C, C++ and C# support was removed in 8.0 -> keep the agreement in a supported language, or stay on FlowGuard 7.x for that project
```

A file of these types without an explicit agreement is outside the map and produces no finding on its own.
The `languages` extra supplies JavaScript and TypeScript grammars. Projects that need the retired readers can pin
FlowGuard to 7.x. The readers can be restored later from the [7.0.0 source](https://github.com/liuyingxuvka/FlowGuard/tree/v7.0.0/flowguard/structure/readers).

## Replace deep checks with explicit regression cases

Replace `check --all --deep` in your CI steps with `python -m flowguard check --all`.
Remove `--flowguard-deep` from pytest options. Review any customized CI fragment yourself. Running
`init` preserves a customized fragment, so check the workflow that actually runs your tests.

8.0 still compares rules, recorded examples and the boundaries it can read directly. It no longer
rewrites decisions in memory to see which tests would fail. It can miss an exception in a helper.
For example, a rule rejects every late request. A helper that admits day 91 can pass the ordinary
comparison when the caller just delegates to it. The 7.x deep check found this case in the example.
Keep any such discoveries as explicit tests. For a rule named `LIMIT` whose documented limit is three
days, put this next to its existing rows, using the project's own decision as the reference.

```python
LIMIT.rows(row(days=91, expect=False, why="no exception after the limit"))
```

Alternatively, call the real entry point in an ordinary test and assert the expected rejection.
A known case checks that input only. Unknown boundaries can remain unverified. A saved `equivalent=`
declaration still parses, but there is no mutation check for it to affect.

Rules with the same `decides=` key still report conflicting answers. The old probe's question about
two different keys sharing a decision site is gone. When two rules decide the same question, give
them the same key. Run the full suite once after upgrading to replace the old collection. The task
baseline and the last run's report remain available.

## Upgrade older projects before installing 8.0

- If `AGENTS.md` still gives the 0.70 workflow or pins its installer, run `python -m flowguard init` with
  FlowGuard 7.x. Review the project diff and commit the corrected instructions before upgrading.
- If a 5.x JavaScript or TypeScript ledger groups member handlers under an enclosing function, run
  `python -m flowguard ledger check` with FlowGuard 7.x on the original sources. Check each proposed split
  against the actual handlers and their recorded reasons and reviews. Commit the corrected ledger and rerun
  that check with 8.0. Previously split entries remain readable. A new handler cannot inherit old permission.
- Replace imports of `flowguard.intent.flow_paths` (`analyze_paths`, `analyze_root_paths`, `PathReport`),
  `flow.static_check` and `check_flow(static=...)` by exercising the required routes in ordinary tests.
  A Flow checks its declared finite model and the paths observed at its anchors. Other routes stay unverified.
  `python -m flowguard check --static` remains available for source checks.
- `flowguard.testing` was removed in 4.0. Keep helpers in your own tests. Map consumers can still use
  `flowguard.structure.build` with an explicit store and roots, its node, function, test, call, import,
  assignment and handler queries, and `flowguard.structure.query.handler_outcome`. Existing plugin entry
  points and the generated intent test remain supported.

See the [consumer checks](../tests/intent_engine/test_compatibility_map.py) for the supported
map query arguments and row fields.

## Recognize a retired form

The [SDK](../tests/intent_engine/test_retired_bindings.py),
[configuration](../tests/intent_engine/test_excluded_files.py),
[former language inputs](../tests/intent_engine/test_retired_languages.py) and
[deep option](../tests/intent_engine/test_deep_mode.py) tests exercise refusals separately.
One bad option can prevent a later declaration in the same project from loading.

These are the diagnostic fragments to look for. Context such as the file, location and field name
can surround them. A static run can pass without loading Python declarations. Run the regular
check as well. The removed CLI option exits 2 and the pytest option is a pytest usage error (4).
A removed input can make a project check exit 1.

```text
states() was removed in 8.0 -> write an ordinary test, or a rule with rows
rule(..., overrides=...) was removed in 8.0 -> write the agreed exception in the predicates so overlapping rules agree
rule(..., supersedes=...) was removed in 8.0 -> keep the rule ID and its homes, update its source, and use row(retired=...) for a retired case
rule(..., total=...) was removed in 8.0 -> exercise the required cases in an ordinary test
rule(..., uses=...) was removed in 8.0 -> declare the lower reading with a Flow Node and Relation, or cover it with an ordinary test
rule(..., confirmed=...) was removed in 8.0 -> cite the recorded owner words, choice or authorized document directly
flowguard.intent.flow_paths was removed in 8.0 -> exercise the intended routes in tests and check the observed Flow
flowguard.intent.flow.static_check was removed in 8.0 -> exercise the intended routes in tests and check the observed Flow
check_flow(static=...) was removed in 8.0 -> exercise the intended routes in tests and check the observed Flow
unknown key check_lines was removed in 8.0 -> remove the key, rerun the check, then use python -m flowguard show --last --full to see all findings
check --deep was removed in 8.0 -> check --all runs every check that remains
--flowguard-deep was removed in 8.0 -> python -m flowguard check --all
C, C++ and C# support was removed in 8.0 -> keep the agreement in a supported language, or stay on FlowGuard 7.x for that project
AGENTS.md still uses the FlowGuard 0.70 workflow. Run python -m flowguard init with FlowGuard 7.x and review the changes before upgrading to 8.0.
run python -m flowguard ledger check with FlowGuard 7.x and review the split before upgrading
```
