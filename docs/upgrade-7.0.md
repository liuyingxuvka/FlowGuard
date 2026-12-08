# Moving from FlowGuard 6.3 to 7.0

7.0 makes one incompatible change: pytest and Vitest record, replay and report only agreements. An edited function without one is no longer compared before and after.

## What was removed

- The comparison of every function a change edits, or that imports a constant it alters, when no `same NAME` mark names it and it is no rule's home; also one under only a `together` or `writers` comment, whose field agreement the map checks still check. Its `changed` lines are gone, and so are `not compared: ... (changed, ran in 0 tests)` and the `ran in project tests` background group, with their counts. No setting brings them back.
- `show NAME` prints the map's facts for such a function as in 6.3. `show --last` and `show FILE` keep the lines a 6.3 run saved until a newer run of that kind replaces them.

## What stays

- Functions with a `same NAME` mark, and rule homes, are recorded and compared as in 6.3; literal rows are checked as before. `red`, `changed`, `before`, `known`, `impact`, `loosened`, the ledger and the map checks keep their meaning; `known` and `impact` still follow every edit, marked or not.
- An edited agreement that a finished run shows no selected test reached is named on the `not checked in this run` line, in pytest and in Vitest, not counted and never red. Where the run cannot show it, as in a run that ended early, it stays `not compared` with its reason, and so does an edited `same` group none of whose copies a test called with JSON arguments, as in 6.3:

  ```text
  not checked in this run: GRACE (fees.py:11) not reached by any test -> run or add a test that calls it
  ```

  pytest does not see a call through a copy of the file loaded by path without `sys.modules`, or one made during collection; the line still names that agreement.

- `rules.toml`, `known.toml`, `ledger.toml`, `.flowguard/requests/`, flowguard comments and saved runs keep their meaning. `show --last` prints a 6.3 receipt's `ran in N test(s)` as it was saved. New runs' brief and time line count changed agreement functions.
- No configuration key, command option or environment variable was added or removed.

## What a project does

Nothing is required; commands, configuration, installation and code keep working.

- `init` now writes new rules 3, 5 and 6 in the rules block: report every `loosened` and `recorded:` line to the owner; `changed` concerns agreements and `not checked in this run` names what the run did not verify; keep a one-place bug fix in an ordinary regression test. Preview with `python -m flowguard show AGENTS.md`, then rerun `python -m flowguard init`, or edit those three sentences by hand. An older block keeps working. `init` also refreshes a comment in a generated `flowguard.vitest.mjs`.
- A decision the old comparison happened to catch is kept only once it is written down. Two places that must agree get `flowguard: same NAME`. An executable decision becomes a rule in `.flowguard/rules.toml` or `tests/intent/`, with literal rows where they help. A single function that must not regress gets an ordinary test.

## Example

At the task start `fees.py` holds:

```python
# flowguard: same LATE_FEE
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2


def plain_fee(days: int) -> int:
    return max(0, days - 3) * 2
```

The edit changes `* 2` to `* 3` in both functions, and a test calls `late_fee(5)` and `plain_fee(5)`.

**Kept (an old valid example).** The marked function gives the same line as in 6.3:

```text
changed: late_fee (fees.py:2): (days=5) was 4, now 6; 1/1 inputs differ -> if you meant it, say so
```

**Removed (a counterexample).** 6.3 also printed `changed: plain_fee (fees.py:6): (days=5) was 4, now 6; 1/1 inputs differ`. 7.0 prints no `changed`, `not compared` or `not checked in this run` line for `plain_fee`; only `known` and `impact` lines may name it, such as an impact line naming its `same-named peers`. If `plain_fee` must stay at 4 for five days, mark it with the copy it must match, bind a rule to it, or write an ordinary test such as `assert plain_fee(5) == 4`.

**Corrected (an old bug).** In Vitest, 6.3 observed a test-side `same NAME` mark that a rule binds only in a `__tests__` folder. 7.0 observes it in a `tests` or `test` folder too, so an edit there that breaks the rule now prints its `red` line and fails the run, as it already did in `__tests__`.
