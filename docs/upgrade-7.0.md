# Moving from FlowGuard 6.3 to 7.0

7.0 makes one incompatible change: pytest and Vitest record, replay and report only agreements. An edited function without one is no longer compared before and after.

## What was removed

- The comparison of every function a change edits, or that imports a constant it alters, when no `same NAME` mark names it and it is no rule's home; also one under only a `together` or `writers` comment, whose field agreement the map checks still check. Its `changed` lines are gone, and so are `not compared: ... (changed, ran in 0 tests)` and the `ran in project tests` background group, with their counts. No setting brings them back.
- `show NAME` for such a function prints the map's facts as in 6.3 (it never printed its recorded calls or comparison lines). `show --last` and `show FILE` keep the lines a 6.3 run saved until a newer run of that kind replaces them. New runs record no calls and no `changed` lines for it.

## What stays

- Functions with a `same NAME` mark, and rule homes, are recorded and compared as in 6.3; literal rows are checked as before. `red`, `changed`, `before`, `known`, `impact`, `loosened`, the ledger and the map checks keep their meaning; `known` and `impact` still follow every edit, marked or not.
- An edited agreement that the run shows no selected test reached (its hook or recorder was in place and never entered, or no test loaded its module) is named on the `not checked in this run` line, in pytest and in Vitest. That line is not counted and never red; where the run cannot show it, the item stays `not compared` with its reason:

  ```text
  not checked in this run: GRACE (fees.py:11) not reached by any test -> run or add a test that calls it
  ```

  pytest does not see a call through a copy of the file loaded by path without `sys.modules`, or one made during collection; the line still names that agreement.

- `rules.toml`, `known.toml`, `ledger.toml`, `.flowguard/requests/`, flowguard comments and saved runs keep their meaning. `show --last` prints a 6.3 receipt's `ran in N test(s)` as it was saved. The brief and the time line count changed agreement functions for new runs, and keep an older receipt's own words.
- No configuration key, command option or environment variable was added or removed.

## What a project does

Nothing is required: commands, configuration, installation and application code keep working.

- `init` now writes a different rule 5 in the rules block. Preview with `python -m flowguard show AGENTS.md`, then rerun `python -m flowguard init`, or edit that one sentence by hand. An older block keeps working. `init` also refreshes a comment in a generated `flowguard.vitest.mjs`.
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

**Removed (a counterexample).** 6.3 also printed `changed: plain_fee (fees.py:6): (days=5) was 4, now 6; 1/1 inputs differ`. 7.0 prints nothing about `plain_fee`, and nothing about an edited unmarked function that no test calls either. If `plain_fee` must stay at 4 for five days, mark it with the copy it must match, bind a rule to it, or write an ordinary test such as `assert plain_fee(5) == 4`.
