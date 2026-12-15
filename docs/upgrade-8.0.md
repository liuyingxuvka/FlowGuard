# Upgrade to FlowGuard 8.0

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

Replace `python -m flowguard check --all --deep` in your CI steps with `python -m flowguard check --all`.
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
