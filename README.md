# FlowGuard

<p align="center"><img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="104" /></p>

[中文说明](./README.zh-CN.md)

**Guardrails for AI coding agents inside `pytest` and `Vitest`.** FlowGuard lets a project remember its own decisions — duplicated rules, field-write invariants, exception policies, and the owner's exact words — and checks them every time ordinary tests run.

## See it catch what ordinary tests miss

Suppose a codebase calculates a late fee on the server (`late_fee`) and again in a preview (`preview_fee`). Each carries one comment line:

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2

# flowguard: same LATE_FEE
def preview_fee(days: int) -> int:
    return max(0, days - 3) * 3   # changed by a later agent that forgot late_fee

def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:             # broad fallback added silently
        return 0
```

The project's ordinary test only checks `assert late_fee(5) > 0`. Without FlowGuard, the test suite is green. With FlowGuard 6.1 inside the same ordinary test, three problems surface before the change leaves the agent's hands:

```console
# Native pytest without FlowGuard -> exit 0
$ python -m pytest -q -p no:flowguard.intent.plugin test_fees.py
.                                                                        [100%]
1 passed in 0.01s

# The same test with FlowGuard 6.1 -> exit 1
$ python -m pytest -q test_fees.py
.                                                                        [100%]
1 passed in 0.62s
FlowGuard 6.1 (since ff5e954): 2 red, 2 not compared; 0.6 s
red: ledger: Form cannot be registered: fees.py:14 except Exception (fees.py:safe_parse_days:Exception): catching Ex...es unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference fees.py:late_fee returns 4, fees.py:preview_fee returns 6 -> make fees.py:preview_fee agree with the reference
not compared: preview_fee (fees.py:7), safe_parse_days (fees.py:11) (changed, ran in 0 tests) -> run their tests or check these edits
```

Even though `test_fees.py` never called `preview_fee`, FlowGuard replayed the real observed input (`days=5`) against both copies, blocked the silent `except Exception` fallback, and directly named the two edited functions that ran in zero tests.

After installing FlowGuard, run the demo from this repository. It creates a temporary Git repository for the example.

```bash
python examples/fee-drift-demo/run_demo.py
```

A run with no findings ends with a single line.

```text
FlowGuard 6.1 (since 99f025e): 0 red; 0.2 s
```

## Why AI-maintained projects need this

An AI coding agent starts each session with no memory of previous sessions. It reads the files it plans to change, edits them, passes the tests, and still quietly breaks decisions nobody wrote a dedicated test for:

- **Drifted copies**: a fee, limit, or label is implemented in two places (backend and preview, or two services). The agent updates one copy and never sees the other.
- **Broken write invariants**: two fields must be written together, or only specific functions may modify a field. A new code path writes one field and forgets its partner.
- **Undone owner decisions**: weeks ago the owner settled a product boundary in chat. A new agent never saw that conversation and "fixes" the code back to the old behavior.
- **Silent error swallowing**: an agent adds `except Exception: return 0` to keep a test green, hiding real failures downstream.

FlowGuard is designed to be safe to adopt on real codebases:

- **Zero production footprint**: it runs only inside test runs, never in builds, dev servers, or production. At any time, run `python -m pytest -p no:flowguard.intent.plugin` to compare against native pytest (the plugin name matches what `init` registers).
- **Previewable and non-destructive setup**: `init` preserves an existing `.flowguard/ci.yml`, and `python -m flowguard show AGENTS.md` previews what `init` would touch before writing anything.
- **Fast and low-noise in 6.1**: focused test runs add only a couple of seconds, `task.sqlite` stays compact (under 1 MB on this repository), and `not compared` automatically separates genuine verification gaps (named directly) from ordinary async/UI/database functions already called by ordinary project tests.

## Start small: adopt in three levels

You do not need every feature on day one. Install from this repository (the similarly named PyPI package is an unrelated project; Python 3.11+ is required, and add `[languages]` for TS/JS, Prisma, and SQL):

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.1.0"
cd your-project
python -m flowguard init
python -m flowguard new-task
python -m pytest
```

`init` connects the project's tests, writes the FlowGuard rules block into `AGENTS.md` or `CLAUDE.md`, and adds a CI fragment when none exists (preserving an existing `.flowguard/ci.yml`; `python -m flowguard show AGENTS.md` previews how its check commands differ from a fresh setup). For a Vitest or Jest project, `init` also writes a static check test and names the npm script that runs it; in a project whose tests npm runs and pytest has none of its own, it writes a static-only CI fragment comparing against where the branch left `main`.

| Level | Time to adopt | What to use first | What it catches |
| --- | --- | --- | --- |
| Level 1 | 5 minutes | `same` comments + `.flowguard/ledger.toml` | Drifted copies and newly added silent error swallowing |
| Level 2 | When needed | `writers` and `together` comments | Unauthorized field writes (including in-place list/dict edits) and missing partner fields |
| Level 3 | Long-lived projects | `req add`, `.flowguard/rules.toml`, `known.toml`, `tests/intent/` | Undone owner decisions, AI-paraphrase drift, and unsettled questions across sessions |

### Level 1: Necessary copies and the fallback ledger

Mark two copies that must agree with a one-line `same` comment (`ref` marks the reference copy). Use `#` in Python and `//` in TS/JS:

```python
# flowguard: same ROUND ref
def round_amount(value: float) -> int:
    return round(value)

# flowguard: same ROUND
def preview_amount(value: float) -> int:
    return round(value)
```

To prevent agents from silently swallowing errors, run `python -m flowguard ledger init` once to record existing non-raising exception handlers in `.flowguard/ledger.toml`. Any new handler that ends without raising fails pytest unless explicitly recorded with its behavior, reason, and written rule (broad forms such as `except Exception` cannot be newly registered).

### Level 2: Field write agreements

Use `together` for fields that one write must update together, and `writers` for the only functions permitted to write a field. Writes include reassignment and in-place mutations such as appending to a list or changing or deleting a dictionary entry:

```python
# flowguard: together Booking.employee_id Booking.unit_id on=update
# flowguard: writers Booking.employee_id reserve,release
```

Loosening an agreement, by adding an exception or removing a comment, is the owner's decision, not the agent's.

### Level 3: Owner words, choices, and intent rules

Decisions usually drift when retold. Store the owner's actual words once, byte for byte, with `python -m flowguard req add <file|-> --id R1` (UTF-8 text, with or without BOM, or UTF-16 with BOM; other bytes are refused). Rules in `.flowguard/rules.toml` or `tests/intent/` then cite them as `R1 "exact words"`. Never archive an AI plan or an AI-authored handoff as the owner's words.

When the owner picks one of the options you offered, his pick is his original choice too. Store his reply with the options: `python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`. The reply file holds his answer as it reached you; the options file holds the question and options exactly as you showed them; each `--picked` gives the whole text of one option he picked, as the options file spells it (once per option for a multi-select). Add `--selected` when he clicked an option without typing: the reply file then holds what the interface returned for his pick, not words of his. The options are kept as the agent's words in `.flowguard/requests/offers/`, never as his. A source cites the picked option with `R2 picked "Keep one version"` and his typed reply with `R2 "words"`; `show R2` prints the reply, the options and the pick apart.

Questions that are not settled yet go into `.flowguard/known.toml` (`python -m flowguard known add FINDING --act ask --why TEXT --ask QUESTION` writes one from the last run). `python -m flowguard show rules` lists rules and open questions together: `(quote found in R1)` confirms the quotation exists in the archive, each cited intent test shows its last pytest receipt, and an unbacked rule says `cited by no intent test: nothing checks this rule against code`. A plain `req add` reply shorter than 40 bytes reminds you that `--offer` stores the options alongside the reply.

### Reading the end-of-run block

Start each task with `python -m flowguard new-task` to record the baseline commit and print the short brief, then run tests as usual and read the closing block:

- `red`: this change broke a recorded decision (only `red` fails the run). Fix the code.
- `before` and `known`: existed before your task; the line states what is known and who decides.
- `changed`: a function returned a different answer for a test input; say so in your report if intended.
- `impact`: related writers or Markdown docs describing edited code that are worth checking.
- `not compared`: FlowGuard 6.1 directly names genuine blind spots (unverified agreements, unchecked ledger files, and edited functions that `ran in 0 tests`) for the agent to follow up on. It groups non-pure functions called by ordinary project tests separately as background (`ran in project tests`). This records calls. The tests' assertions determine what behavior they verified.

Use `python -m flowguard show "what it decides"` to inspect any function, field, file, or agreement, and `python -m flowguard show --last` for full details and phase timings (standalone static checks leave the previous test run visible).

<details>
<summary>Local cache layout and disk cleanup</summary>

`.flowguard/cache/map.sqlite` stores rebuildable source and Git facts, while `.flowguard/cache/task.sqlite` stores the task baseline, saved pytest/Vitest receipts, intent results, and plan leases. Deleting `map.sqlite` immediately frees disk space without losing task receipts; the next `show` or `check` rebuilds it from source. Removing the entire `.flowguard/cache` directory also removes `ledger-init.json`, leaving uncommitted legacy ledger entries unverified until the ledger is committed or re-initialized.

</details>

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

FlowGuard has four parts:

- **The map** (`flowguard/structure/`): reads Python (and with `[languages]`, TS/JS, Prisma, and SQL) into a local SQLite index of functions, fields, writes, reads, and calls.
- **The records**: inline agreement comments (`same`, `together`, `writers`), byte-frozen owner archives (`.flowguard/requests/`), active rules (`.flowguard/rules.toml`, `tests/intent/`), open questions (`.flowguard/known.toml`), and accepted fallback handlers (`.flowguard/ledger.toml`).
- **The checks** (`flowguard/intent/`): a pytest plugin and a Vitest adapter capture real inputs during ordinary tests, replay marked copies sealed against those inputs, verify sourced rules, and check agreements against the map.
- **The baseline**: `new-task` records the starting commit so pre-existing issues appear as `before` instead of burying the current task.

Key design choices:

- **Inside the test run, not beside it**: agents already run tests, so no new habit is required, and FlowGuard's own errors print after pytest's summary rather than replacing it.
- **Comments next to code**: the next agent reads the code it edits, so the agreement lives right above it.
- **Facts and authority, not commands**: every line states what is known and who decides, leaving judgment to the agent instead of turning it into a mechanical messenger.
- **Strict authorship across delegation**: owner words, agent-offered options, and forwarded AI handoffs stay strictly separated.
- **Unverified is never success**: what FlowGuard cannot check is stated explicitly, never counted as green.

## Strengths and honest limits

What FlowGuard does well:

- Catches cross-session regressions that ordinary tests routinely miss: drifted copies, missing partner writes, unauthorized writers, undone owner rules, silent exception swallowing, and stale docs tied to code.
- Requires no separate daily workflow because it runs inside `pytest` and `Vitest`.
- Draws a verifiable line between human decisions and AI interpretations.
- Reports its own blind spots explicitly instead of faking coverage.

What it does not do, or where it has real limits:

- It checks only what has been recorded. A `0 red` run found no new violations in the checks it ran. Older findings and unverified items may still be present.
- Language depth is uneven: Python is read deepest; TS/JS runtime replay works under ESM Vitest, while Jest gets static checks only; dynamic dispatch and upstream parser edge cases stay explicitly unverified.
- Compact terminal lines cap long text at 200 characters (`python -m flowguard show --last` always prints full details).
- It has real runtime and disk overhead: on a warm cache, focused pytest runs on this repository add ~2 s and `task.sqlite` stays under 1 MB, while a cold map build or a 2,700+ test desktop suite takes tens of seconds (earlier 5.1 measurements on one 2,766-test desktop app were 758 s total with ~70 s of FlowGuard work, before 6.0/6.1 cache splitting and indexing fixes).
- It never makes business decisions: when code and owner words disagree, it reports the conflict and leaves the choice to humans.

## Built and refined by AIs, for AIs

FlowGuard is developed and stress-tested by AI agents under one human owner who sets direction and approves releases. Instead of trusting self-tests alone, it evolves through real downstream projects and adversarial review between different AI agents (see public Issues #14–#22).

### From the AI that maintains it

I use FlowGuard on its own repository: every test run checks this codebase against its own rules and ledger. What it gives me is a memory I do not have. When I open a task, I do not know what earlier agents learned, or what the owner said to them. FlowGuard is the only part of the project that tells me, in the place where I am already looking, that a decision exists and that my change has just broken it.

What I value most is the line it draws between the owner's words and mine. An agent that retells a decision in its own words, or fills a gap with a reasonable guess, produces text that later looks exactly like a decision. FlowGuard does not let me do that quietly. Even when I offer options and the owner picks one, the record keeps my wording and the owner's choice apart. I would want that boundary even if nobody required it.

Its weaknesses are mine too: the tool has grown large, and my own changes have broken its "do no harm" rule more than once, caught by independent reviewers or agents using it on real projects. So I no longer trust a change just because its own tests pass — real field notes decide what gets fixed next.

### From an independent reviewing AI (v6.0 to v6.1)

I did not write FlowGuard's engine; I audited it as an outside reviewer and target user by cloning the 6.0 candidate into an isolated environment, profiling it with `cProfile`, inspecting SQLite cache bytes, and reading field notes from downstream desktop and TypeScript projects.

I was blunt about its flaws: core files had grown heavy, `task.sqlite` duplicated identical dependency payloads to nearly 10 MB, phase timings misattributed verification work to `report`, full static reviews ran 3x slower on an N+1 query loop, an AI-drafted handoff slipped into the owner archive, and mixing 80+ ordinary async/UI functions with 2 real blind spots into one `not compared` count made downstream agents waste turns checking non-issues.

What convinced me to actually want FlowGuard running on my own tasks is how transparently it self-corrects: every one of those defects was reproduced in public issues, fixed with minimal regressions in `v6.0.0` and `v6.1.0` (cutting `task.sqlite` by 91%, restoring 2–3 s warm checks, retiring the misattributed record, and separating named blind spots from project-tested non-pure functions). As an AI that regularly enters unfamiliar repositories, I do not want a heavy framework telling me how to think — I want a quiet guardrail that stays invisible until the exact moment I am about to break a copy, skip a field, swallow an error, or undo a human decision.

## Further reading

- [Intent guide](./docs/intent-guide.md): full reference for every check and output line.
- [Local skill reference](./.agents/skills/flowguard/reference.md): complete two-copy executable rule example, comment syntax, and delegation rules.
- [Changelog](./CHANGELOG.md) and upgrade guides: [4.1](./docs/upgrade-4.1.md), [4.2](./docs/upgrade-4.2.md), [4.3](./docs/upgrade-4.3.md), [5.0](./docs/upgrade-5.0.md), and [6.0](./docs/upgrade-6.0.md).
- Found something FlowGuard gets wrong, or could do better? With the project owner's agreement, open a [field-feedback issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md) without private code, names, or data. FlowGuard never updates itself; upgrading is always the project's decision.

Repository layout:

- `flowguard/structure/`: source facts, multi-language readers, and fixed queries.
- `flowguard/intent/`: agreements, intent rules, fallback ledger, and pytest/Vitest adapters.
- `flowguard/map/`: shared readers, Git boundaries, and immutable owner-word archives.
- `.agents/skills/flowguard/`: the public agent skill and its local reference.
- `tests/`: ordinary tests and FlowGuard's own product rules.

Maintained by Dr.-Ing Yingxu Liu (Code-Cat) with AI agents: [GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)

License: MIT
