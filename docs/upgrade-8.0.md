# Upgrade to FlowGuard 8.0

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
