# Moving from FlowGuard 6.3 to 7.0

7.0 makes one incompatible change: pytest and Vitest record, replay and report only agreements. An edited function without one is no longer compared before and after.

## What was removed

- The comparison of every function a change edits, or that imports a constant it alters, when no `same NAME` mark names it and it is no rule's home; also one under only a `together` or `writers` comment, whose fields the map checks still check. Its `changed` lines, the `not compared: ... (changed, ran in 0 tests)` lines and the `ran in project tests` background group are gone, with their counts. No setting brings them back.
- `show NAME` prints the map's facts for such a function as in 6.3. `show --last` and `show FILE` keep a 6.3 run's saved lines until a newer run of that kind replaces them.

## What stays

- `same NAME` functions and rule homes are recorded and compared as in 6.3; literal rows are checked as before. `red`, `changed`, `before`, `known`, `impact`, `loosened`, the ledger and the map checks keep their meaning; `known` and `impact` still follow every edit, marked or not.
- An edited agreement that no selected test reached in a finished run is named on the `not checked in this run` line, in pytest and Vitest, never counted or red. If the run cannot tell, as when it ended early, it stays `not compared` with its reason, as does an edited `same` group no test called with JSON arguments, as in 6.3:

  ```text
  not checked in this run: GRACE (fees.py:11) not reached by any test -> run or add a test that calls it
  ```

  pytest does not see a call through a file copy loaded by path outside `sys.modules`, or one made during collection; the line still names that agreement.

- `rules.toml`, `known.toml`, `ledger.toml`, `.flowguard/requests/`, flowguard comments and saved runs keep their meaning. `show --last` prints a 6.3 receipt's `ran in N test(s)` as saved. New briefs and time lines count changed agreements only.
- No configuration key, command option or environment variable was added or removed.

## What a project does

Nothing is required; commands, configuration, installation and code keep working.

- `init` now writes new rules 3, 5 and 6: report every `loosened` and `recorded:` line to the owner; `changed` concerns agreements and `not checked in this run` names what the run did not verify; keep a one-place bug fix in an ordinary regression test. Preview with `python -m flowguard show AGENTS.md`; rerun `python -m flowguard init` or edit the three sentences by hand. An older block keeps working. `init` also refreshes a comment in a generated `flowguard.vitest.mjs`.
- A decision the old comparison caught by chance is kept only once written down: two places that must agree get `flowguard: same NAME`; an executable decision becomes a rule in `.flowguard/rules.toml` or `tests/intent/`, with literal rows where they help; a single function that must not regress gets an ordinary test.

## Example

At the task start `fees.py` holds:

```python
# flowguard: same LATE_FEE
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2


def plain_fee(days: int) -> int:
    return max(0, days - 3) * 2
```

The edit changes `* 2` to `* 3` in both; a test calls `late_fee(5)` and `plain_fee(5)`.

**Kept (an old valid example).** The marked function gives the same line as in 6.3:

```text
changed: late_fee (fees.py:2): (days=5) was 4, now 6; 1/1 inputs differ -> if you meant it, say so
```

**Removed (a counterexample).** 6.3 also printed `changed: plain_fee (fees.py:6): (days=5) was 4, now 6; 1/1 inputs differ`. 7.0 prints no `changed`, `not compared` or `not checked in this run` line for `plain_fee`; only `known` and `impact` lines may name it. If `plain_fee(5)` must stay 4, mark it with the copy it must match, bind a rule to it, or test it: `assert plain_fee(5) == 4`.

**Corrected (an old bug).** 6.3's Vitest saw a rule-bound test-side `same NAME` mark only in `__tests__`; 7.0 also sees it in `tests` and `test`, so breaking the rule there prints `red` and fails the run.
