# What did a green CI run actually check?

[中文](README.zh-CN.md) · [Run the example](run_demo.py)

A new project can use FlowGuard to flag risks in existing code, such as broad exception
handlers that may hide errors. Your team identifies the business decisions that matter.
Record a decision once and the next developer or AI assistant can check it without the original chat.

## One change, two test selections

For example, the team marks two independent calculations with `same LATE_FEE`.
Both must charge the same amount. Someone changes only the offline rate.
The first two runs below use **identical code**. Only the selected tests change.

| | Unrelated test | Fee tests |
| --- | --- | --- |
| Ordinary pytest results | 1 passed | 2 passed |
| Did FlowGuard compare the two calculations? | No. No fee inputs were recorded. | Yes. At five days the results were 4 and 6. |
| CI test step | **Pass** · exit 0 | **Fail** · exit 1 |
| What should the AI do? | Run the linked tests before claiming coverage. | Check the decision and repair the drift. |

For the third run we restore the rate and add a direct test that **each** result must be 4.
Two implementations can agree and still both be wrong.

## Reproduce it

From this checkout, in a separate Python 3.11+ environment with Git available, run

```bash
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

The [script](run_demo.py) works in a temporary repository. Its first example also shows an
exception handler. The following comparison isolates just the rate change. These are the
demo's summary lines for the three real pytest runs.

```text
LATE_FEE | unrelated test | not compared (no inputs) | exit 0
LATE_FEE | fee tests      | mismatch (4 vs 6)        | exit 1
LATE_FEE | after repair   | confirmed (4 vs 4)       | exit 0
```

The demo expects the middle run to fail. It exits successfully only if it reproduces the
expected results. The last row has a test for this specific invoice. It says nothing
about untested inputs or other business rules.

## In your own CI

For a project with FlowGuard enabled, use a GitHub Actions `pull_request` job.
Set `fetch-depth: 0` on its checkout step so the base commit is available.
After installing project and test dependencies, run these steps in the same directory.
The demo simulates test selection locally and uses the commit before the edit as its base.

```yaml
- name: Run project tests
  run: python -m pytest -q --flowguard-base "${{ github.event.pull_request.base.sha }}"
- name: Show the FlowGuard report even if tests failed
  if: ${{ !cancelled() }}
  run: python -m flowguard show --last --full
```

Keep the test step's exit status. Check that the report belongs to this run.
`not compared` or `not checked in this run` identifies missing evidence.
Inspect those gaps even on green runs. A skipped pytest test and a missing comparison
are different things. The report does not measure a percentage of all business rules.
