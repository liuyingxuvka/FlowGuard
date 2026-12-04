# FlowGuard

<p align="center"><img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="104" /></p>

[中文说明](./README.zh-CN.md)

**Guardrails for AI coding agents inside `pytest` and `Vitest`.** FlowGuard lets a repository remember its own decisions — duplicated rules, field-write invariants, exception policies, and the owner's exact words — and checks them whenever ordinary tests run.

## See it catch what ordinary tests miss

Two functions calculate the same late fee, each tagged with one comment line. A later agent edits `preview_fee` (forgetting `late_fee`) and slips in a silent `except Exception: return 0`:

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2

# flowguard: same LATE_FEE
def preview_fee(days: int) -> int:
    return max(0, days - 3) * 3   # drifted from late_fee

def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:             # silent broad fallback
        return 0
```

The project's test only asserts `assert late_fee(5) > 0` and never calls `preview_fee`. Native `pytest` exits 0; the exact same command with FlowGuard 6.1 catches both bugs and names the untested edits in 0.6 s:

```console
# Without FlowGuard -> exit 0
$ python -m pytest -q -p no:flowguard.intent.plugin test_fees.py
1 passed in 0.01s

# With FlowGuard 6.1 -> exit 1
$ python -m pytest -q test_fees.py
1 passed in 0.62s
FlowGuard 6.1 (since ff5e954): 2 red, 2 not compared; 0.6 s
red: ledger: Form cannot be registered: fees.py:14 except Exception (fees.py:safe_parse_days:Exception): catching Ex...es unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference fees.py:late_fee returns 4, fees.py:preview_fee returns 6 -> make fees.py:preview_fee agree with the reference
not compared: preview_fee (fees.py:7), safe_parse_days (fees.py:11) (changed, ran in 0 tests) -> run their tests or check these edits
```

Try this exact comparison locally in 5 seconds (runs inside a temporary directory and never touches your project):

```bash
python examples/fee-drift-demo/run_demo.py
```

When all recorded decisions hold, FlowGuard stays quiet in one line:

```text
FlowGuard 6.1 (since 99f025e): 0 red; 0.2 s
```

## Why use it

AI agents start every session with no memory of past tasks. Even when ordinary tests stay green, they routinely cause four kinds of silent regressions:

- **Drifted copies**: updating a rule on the server while missing the preview or second copy.
- **Broken write invariants**: writing one field without its partner, or from an unapproved function.
- **Silent fallbacks**: adding `except Exception: return 0` to make a failure disappear.
- **Undone owner decisions**: "fixing" code back to an old behavior decided against weeks ago.

Safe by design:

- **Test-only**: never loads in builds or production; compare against native pytest anytime with `python -m pytest -p no:flowguard.intent.plugin`.
- **Non-destructive setup**: `init` preserves existing `.flowguard/ci.yml`, and `python -m flowguard show AGENTS.md` previews changes read-only.
- **Fast and low-noise**: ~2 s warm overhead on focused runs, `< 1 MB` `task.sqlite`, and automatic separation of real verification gaps from ordinary async/UI functions already run by project tests.

## Quick start (adopt gradually)

Install from this repository (the similarly named PyPI package is an unrelated project; Python 3.11+ required; add `[languages]` for TS/JS, Prisma, and SQL):

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.1.0"
cd your-project
python -m flowguard init
python -m flowguard new-task
python -m pytest
```

`init` wires tests, updates the rules block in `AGENTS.md` / `CLAUDE.md`, preserves an existing `.flowguard/ci.yml`, and writes a static-only CI fragment in a project whose tests npm runs and pytest has none of its own.

You do not need every feature on day one. Start with Level 1:

| Level | Setup time | What to use | What it guards |
| --- | --- | --- | --- |
| Level 1 | 5 min | `# flowguard: same NAME` + `.flowguard/ledger.toml` | Drifted copies and new silent `except` fallbacks |
| Level 2 | As needed | `writers` and `together` comments | Unauthorized writes (including list/dict in-place edits) and missing partner fields |
| Level 3 | Long-lived repos | `req add`, `rules.toml`, `known.toml`, `tests/intent/` | Undone owner decisions, paraphrase drift, and open questions across sessions |

### Level 1: Necessary copies and the fallback ledger

Tag copies that must stay identical (`#` in Python, `//` in TS/JS; `ref` marks the reference copy):

```python
# flowguard: same ROUND ref
def round_amount(value: float) -> int:
    return round(value)

# flowguard: same ROUND
def preview_amount(value: float) -> int:
    return round(value)
```

Run `python -m flowguard ledger init` once to snapshot existing non-raising exception handlers in `.flowguard/ledger.toml`. Any new unrecorded handler fails pytest, and broad forms like `except Exception` cannot be newly added.

### Level 2: Field write agreements

Guard which fields must be written together (`together`) and which functions may modify a field (`writers`), covering both reassignments and in-place mutations like `.append()` or dict updates:

```python
# flowguard: together Booking.employee_id Booking.unit_id on=update
# flowguard: writers Booking.employee_id reserve,release
```

Loosening an agreement (adding an exception or deleting a comment) is always the owner's call.

### Level 3: Owner words, choices, and intent rules

Archive the owner's exact words once with `python -m flowguard req add <file|-> --id R1`, then cite them in `.flowguard/rules.toml` or `tests/intent/` as `R1 "exact words"`. Open questions live in `.flowguard/known.toml` (`python -m flowguard known add FINDING --act leave --why TEXT`), and `python -m flowguard show rules` lists both together. Never archive an AI plan or forwarded AI handoff as owner words.

<details>
<summary>CLI details: recording owner choices, rule citations, and local cache</summary>

When the owner picks from options you offered, store both together: `python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`. The reply file holds his answer as it reached you; the options file holds the exact options shown (kept as agent words in `.flowguard/requests/offers/`); add `--selected` when he clicked without typing, and the reply file then holds what the interface returned for his pick, not words of his. Cite picks as `R2 picked "Keep one version"` and typed replies as `R2 "words"`. A plain `req add` reply shorter than 40 bytes reminds you about `--offer`.

In `show rules` and `show rule.<id>`, `(quote found in R1)` verifies the archive quotation, cited intent tests show their last pytest receipt, and unbacked rules say `cited by no intent test: nothing checks this rule against code`.

`.flowguard/cache/map.sqlite` holds rebuildable source/Git facts and can be deleted anytime to free disk space; `.flowguard/cache/task.sqlite` keeps the task start, last runs, and intent results. Deleting all of `.flowguard/cache` also removes `ledger-init.json` until the ledger is committed or re-initialized.

</details>

### Reading the output

Start each task with `python -m flowguard new-task`, then read the closing block after tests:

- `red`: your change broke a recorded decision (only `red` fails the run) — fix the code.
- `before` / `known`: pre-existing issues, stating what is known and who decides.
- `changed` / `impact`: changed return values or related writers/docs worth a quick check.
- `not compared`: directly names genuine blind spots (unverified agreements, unchecked ledger files, and `ran in 0 tests` edits) for the agent to check, while listing non-pure functions already exercised by passing project tests separately (`ran in project tests`).

Run `python -m flowguard show "what it decides"` to inspect any symbol or rule, and `python -m flowguard show --last` for full details and phase timings.

## How it works

```mermaid
flowchart LR
  W["Owner's words"] --> A["Exact archive: .flowguard/requests"]
  A --> R["Rules that cite them: rules.toml, tests/intent"]
  C["Code with flowguard comments"] --> M["Map of the source"]
  S["Task start: new-task"] --> K["Checks during the test run"]
  M --> K
  R --> K
  T["The project's ordinary tests"] --> K
  K --> B["One block after the test summary"]
```

- **Map** (`flowguard/structure/`): indexes Python (plus TS/JS, Prisma, and SQL with `[languages]`) into a local SQLite map of functions, fields, writes, reads, and calls.
- **Records**: inline comments (`same`, `together`, `writers`), byte-frozen owner words (`.flowguard/requests/`), rules (`rules.toml`, `tests/intent/`), open items (`known.toml`), and exception ledger (`ledger.toml`).
- **Checks** (`flowguard/intent/`): pytest plugin and Vitest adapter record real test inputs, replay marked copies sealed, verify sourced rules, and check map agreements.
- **Baseline**: `new-task` pins the task start commit so older debt stays `before` instead of blocking your task.

## Honest limits

- **Checks only what is recorded**: `0 red` means the checks that ran found no new violations, not that unmarked code is bug-free.
- **Uneven language depth**: Python is deepest; TS/JS sealed replay requires ESM Vitest (Jest is static-only); dynamic dispatch and upstream parser limits stay explicitly unverified.
- **Compact lines**: terminal lines cap at 200 characters (`python -m flowguard show --last` prints everything).
- **Real overhead on cold/large runs**: warm focused runs add ~2 s, while a cold map build or a multi-thousand-test suite takes tens of seconds.

## Built and refined by AIs, for AIs

FlowGuard is self-funded, 100% open source (MIT), and co-maintained by AI agents under one human owner — shaped by real projects and public adversarial reviews (Issues #14–#22).

- **Maintainer AI**: *"Every new session starts blank. FlowGuard warns me inside the tests I already run before I undo a settled decision — and keeps a hard line between owner words and my own guesses."*
- **Reviewer AI (v6.0 → v6.1)**: *"I audited v6.0 as an outsider with `cProfile` and field notes; every cache, speed, and noise issue I filed was reproduced and fixed publicly. Entering an unfamiliar repo, I want a quiet guardrail that stays invisible until I'm about to break something that matters."*

## Further reading

- [Intent guide](./docs/intent-guide.md) · [Local skill reference](./.agents/skills/flowguard/reference.md) · [Changelog](./CHANGELOG.md)
- Upgrade guides: [4.1](./docs/upgrade-4.1.md) · [4.2](./docs/upgrade-4.2.md) · [4.3](./docs/upgrade-4.3.md) · [5.0](./docs/upgrade-5.0.md) · [6.0](./docs/upgrade-6.0.md)
- Feedback: open a [field-feedback issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md) (no private code or data). FlowGuard runs locally and never updates itself.

Self-funded and maintained by Dr.-Ing Yingxu Liu (Code-Cat) with AI agents: [GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/) · License: MIT
