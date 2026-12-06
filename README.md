# FlowGuard

<p align="center">
  <img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="96" />
</p>

<p align="center">
  <strong>Give your coding AI a safety rail it cannot forget.</strong><br />
  A free, local AI skill that catches silent regressions even when your normal tests pass.<br />
  <sub>100% Local · MIT Open Source · Claude Code / Codex / Cursor / Antigravity · Python, TS/JS, Prisma &amp; SQL</sub>
</p>

<p align="center">

[中文说明](./README.zh-CN.md)

</p>

Every new AI chat starts blank. Even when ordinary tests stay green, an AI can quietly drift a duplicated rule, slip in `except Exception: return 0` to silence an error, or undo a decision you settled last week.

**You don't need to learn pytest, memorize CLI commands, or write special comments.** Hand FlowGuard to your coding AI and let *it* install, scan, guard, and explain everything in plain language.

## Try it in 30 seconds — paste this to your AI

Works in **Claude Code, Codex, Cursor, Antigravity**, or any AI that can read files and run commands. You can also drop the [skill folder](./.agents/skills/flowguard) straight into your assistant.

```
Read .agents/skills/flowguard/SKILL.md from https://github.com/liuyingxuvka/FlowGuard
and run a read-only FlowGuard health check on this project. Ask before installing anything,
keep my project files untouched, and explain the top 2–3 real risks in plain language.
```

What happens next:

1. **Zero-touch local scan** — Your AI checks a temporary copy on your machine. Your original repo is untouched and your code never leaves your computer.
2. **Plain-language findings** — No tool jargon. Your AI shows 2–3 real spots in *your* codebase that could silently break.
3. **You stay in control** — Stop at the report if you want. Only when you say yes will your AI enable ongoing checks in your dev/test environment (and it can undo the setup cleanly anytime).

## 4 silent ways AI breaks a working project

| What AI quietly does | Everyday example | How FlowGuard catches it |
| --- | --- | --- |
| **Drifts a copy** | Updates the late-fee rate in live checkout, forgets the separate CSV billing job | Replays real test inputs against both copies and fails the moment outputs disagree |
| **Swallows errors** | Adds `except Exception: return 0` to make an error disappear instead of fixing it | Blocks any new broad or unrecorded error-swallowing fallback automatically |
| **Bypasses write rules** | Mutates a critical field from a shortcut path or forgets to update its partner field | Enforces which functions may write a field and which fields must change together |
| **Undoes settled decisions** | Reverts a product rule you explicitly decided last week in a fresh chat | Archives your exact words byte-for-byte and checks recorded rules against real code |

## See a real catch: passing tests vs. FlowGuard

Imagine two separate places that must apply the same late-fee formula: a live checkout service (`checkout/fees.py`) and an offline CSV export job (`batch/fees.py`). During a routine edit, an AI changes the offline rate from `2` to `3` and sneaks in a silent `except Exception: return 0` helper:

**`checkout/fees.py`** (live server):

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2
```

**`batch/fees.py`** (separate offline CSV job, after the AI's edit):

```python
# flowguard: same LATE_FEE
def export_fee(days: int) -> int:
    return max(0, days - 3) * 3


def invoice_row(invoice: str, days: int) -> str:
    return f"{invoice},{export_fee(days)}"


def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:
        return 0
```

Now the same 5-day overdue invoice produces **two different numbers**:

```console
Checkout total for a subtotal of 100 at 5 days: 104
Offline CSV row for the same invoice: INV-42,6
```

Yet **both ordinary unit tests still pass** (`2 passed`, exit `0`) — one tests checkout on day 5, and the other only tests export inside the grace period (day 3). Running the **exact same test command with FlowGuard 6.2** exits `1` and flags all three problems immediately:

```console
red: ledger: Form cannot be registered: batch/fees.py:13 except Exception (batch/fees.py:safe_parse_days:Exception): catching Exception hides unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference checkout/fees.py:late_fee returns 4, batch/fees.py:export_fee returns 6 -> make batch/fees.py:export_fee agree with the reference
not compared: safe_parse_days (batch/fees.py:10) (changed, ran in 0 tests) -> run their tests or check these edits
```

> **What you actually hear from your AI (you never have to read the raw log):**
> *"Hold on — the normal tests passed, but FlowGuard stopped me before finishing: (1) for 5 overdue days, `checkout/fees.py` charges 4 while `batch/fees.py` now charges 6; (2) I added a broad `except Exception: return 0` in `safe_parse_days` that hides real errors and isn't covered by any test. I'll fix both now."*

<details>
<summary>Want to run this exact demo yourself? (uses a temporary folder, never touches your code)</summary>

The script creates a throwaway Git repo in a temp directory and compares native `pytest` against FlowGuard side by side.

```bash
git clone --depth 1 https://github.com/liuyingxuvka/FlowGuard.git
cd FlowGuard
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

</details>

## How it fits with the tools you already use

| Tool category | What it does well | What FlowGuard adds |
| --- | --- | --- |
| **Prompts & memory** (`CLAUDE.md`, `.cursorrules`, Memory MCP) | Reminds the AI of preferences and context. | Keeps your exact words byte-for-byte and enforces recorded decisions deterministically inside tests. |
| **Linters** (Ruff, ESLint, Semgrep) | Catches generic syntax and style smells. | Checks project-specific business agreements (like matching fees across modules) and baselines old debt so legacy warnings don't block today's task. |
| **Specs & multi-agent frameworks** | Helps plan features or orchestrate agents. | Adds zero production code or heavy orchestration — just one quiet guardrail inside the `pytest` or `Vitest` runs you already have. |

## Reference for your AI and advanced users

Your AI runs the commands and maintains the annotations below. Read on if you want to configure or audit the setup yourself.

<details>
<summary>Install, enable checks, and read the results</summary>

Use Python 3.11+ and Git in a development or test environment. Install the released `v6.2.0` from this repository. The PyPI project with the same name is unrelated. For TS/JS, use the second line in place of the first. Prisma and SQL readers come with the base installation.

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
```

Before enabling, your AI uses the [skill](./.agents/skills/flowguard/SKILL.md) to show you what will change.
The list covers development instructions (`AGENTS.md`, an existing FlowGuard block in `CLAUDE.md`), test setup
and CI files, any npm test settings it needs to update, the fallback ledger and the local cache. If a custom
setting or link points outside the project, your AI includes its actual destination. See the
[setup write inventory](./.agents/skills/flowguard/reference.md#setup-write-inventory) for exact paths.
After you approve, your AI enables checks, shows `git status --short` and `git diff`, then runs your usual tests.
These are the equivalent steps for a pytest project.

```bash
cd your-project
python -m flowguard init
python -m flowguard new-task
python -m pytest
```

`init` wires tests, writes the `AGENTS.md` rules block and updates an existing FlowGuard block in `CLAUDE.md`, preserves an existing `.flowguard/ci.yml`, and writes a static-only CI fragment in a project whose tests npm runs and pytest has none of its own.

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

When the owner picks from options you offered, store both together: `python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`. The reply file holds his answer as it reached you; the options file holds the exact options shown (kept as agent words in `.flowguard/requests/offers/`); add `--selected` when he clicked without typing, and the reply file then holds what the interface returned for his pick, not words of his.
Cite picks as `R2 picked "Keep one version"` and typed replies as `R2 "words"`. A plain `req add` reply shorter than 40 bytes reminds you about `--offer`.

In `show rules` and `show rule.<id>`, `(quote found in R1)` verifies the archive quotation, cited intent tests show their last pytest receipt, and unbacked rules say `cited by no intent test: nothing checks this rule against code`.

`.flowguard/cache/map.sqlite` holds rebuildable source/Git facts and can be deleted anytime to free disk space; `.flowguard/cache/task.sqlite` keeps the task start, last runs, and intent results. Deleting all of `.flowguard/cache` also removes `ledger-init.json` until the ledger is committed or re-initialized.

</details>

### Reading the output

Start each task with `python -m flowguard new-task`, then read the closing block after tests:

- `red`: your change broke a recorded decision (only `red` fails the run) — fix the code.
- `before` / `known`: pre-existing issues, stating what is known and who decides.
- `before: standing backlog`: a nonblocking count of remaining historical structure issues and unreviewed production legacy fallbacks. Setup and the task brief show examples. Review unrelated old code when the owner asks for a cleanup.
- `loosened`: an agreement would become weaker. Only the owner can approve it.
- `changed` / `impact`: changed return values or related writers/docs worth a quick check.
- `not compared`: directly names genuine blind spots (unverified agreements, unchecked ledger files, and `ran in 0 tests` edits) for the agent to check, while listing non-pure functions already exercised by passing project tests separately (`ran in project tests`).

Run `python -m flowguard show "what it decides"` to inspect any symbol or rule, and `python -m flowguard show --last` for full details and phase timings.

On FlowGuard 6.2, a run with no findings or standing backlog prints a single line like this.

```text
FlowGuard 6.2 (since 99f025e): 0 red; 0.2 s
```

For a project initialized by an earlier release, rerun `python -m flowguard init` to make its pytest checks optional.
To compare with native pytest, use `python -m pytest -p no:flowguard.intent.plugin`. To remove the integration, have your AI revert the setup changes and uninstall FlowGuard from that environment if it installed it for this project.

</details>

<details>
<summary>How the checks work</summary>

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

- **Map** (`flowguard/structure/`): indexes Python, Prisma, and SQL (plus TS/JS with `[languages]`) into a local SQLite map of functions, fields, writes, reads, and calls.
- **Records**: inline comments (`same`, `together`, `writers`), byte-frozen owner words (`.flowguard/requests/`), rules (`rules.toml`, `tests/intent/`), open items (`known.toml`), and exception ledger (`ledger.toml`).
- **Checks** (`flowguard/intent/`): pytest plugin and Vitest adapter record real test inputs, replay marked copies sealed, verify sourced rules, and check map agreements.
- **Baseline**: `new-task` pins the task start commit so older debt stays `before` instead of blocking your task.

</details>

## Honest limits

- **Checks only what is recorded**: `0 red` means the checks that ran found no new violations, not that unmarked code is bug-free.
- **Uneven language depth**: Python is deepest; TS/JS sealed replay requires ESM Vitest (Jest is static-only); dynamic dispatch and upstream parser limits stay explicitly unverified.
- **Compact lines**: terminal lines cap at 200 characters (`python -m flowguard show --last` prints everything).
- **Real overhead on cold/large runs**: the cost depends on the project and rises for a cold map or a large suite.

## Built and refined by AIs, for AIs

FlowGuard is self-funded, 100% open source (MIT), and co-maintained by AI agents under one human owner — shaped by real projects and public adversarial reviews (Issues #14–#22).

- **Maintainer AI**: *"Every new session starts blank. FlowGuard warns me inside the tests I already run before I undo a settled decision — and keeps a hard line between owner words and my own guesses."*
- **Reviewer AI (v6.0 → v6.1)**: *"I audited v6.0 as an outsider with `cProfile` and field notes; every cache, speed, and noise issue I filed was reproduced and fixed publicly. Entering an unfamiliar repo, I want a quiet guardrail that stays invisible until I'm about to break something that matters."*

## Further reading

- [Intent guide](./docs/intent-guide.md) · [Local skill reference](./.agents/skills/flowguard/reference.md) · [Changelog](./CHANGELOG.md)
- Upgrade guides: [4.1](./docs/upgrade-4.1.md) · [4.2](./docs/upgrade-4.2.md) · [4.3](./docs/upgrade-4.3.md) · [5.0](./docs/upgrade-5.0.md) · [6.0](./docs/upgrade-6.0.md)
- Feedback: open a [field-feedback issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md) (no private code or data). FlowGuard runs locally and never updates itself.

Self-funded and maintained by Dr.-Ing Yingxu Liu (Code-Cat) with AI agents: [GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/) · License: MIT
