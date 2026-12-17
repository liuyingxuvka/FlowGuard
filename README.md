# FlowGuard

<p align="center">
  <img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="96" />
</p>

<p align="center">
  <strong>Give your coding AI a record of what you agreed.</strong><br />
  A free AI skill that links decisions to code and checks agreements in your tests.<br />
  <sub>Local checks · MIT Open Source</sub>
</p>

<p align="center">

[中文说明](./README.zh-CN.md)

</p>

An AI can change one copy of a rule and miss another while tests stay green. FlowGuard helps the next AI find the decision, see where it applies and check the change. Your AI handles setup and commands.

## Paste this to your coding AI

Use an assistant that can read files and run commands, such as Claude Code, Codex, Cursor or Antigravity. You can also share the [skill folder](./.agents/skills/flowguard).

```
Read .agents/skills/flowguard/SKILL.md from https://github.com/liuyingxuvka/FlowGuard
and run a read-only FlowGuard health check on this project. Ask before installing anything,
keep my project files untouched, and explain the top 2–3 real risks in plain language.
```

1. **Check a temporary copy.** FlowGuard scans source and can write a ledger and cache in the copy. Your AI leaves the original project files alone.
2. **Verify the findings.** Your AI checks the leads against your source, explains up to three real risks it can verify, and tells you what it checked if it finds fewer.
3. **Choose whether to enable ongoing checks.** Your AI shows what it would change in your development and test setup before asking for approval.

FlowGuard checks run in your development environment. Your AI reads project files under the AI service's data policy. Installing dependencies and running your own tests can involve network use.
Source checks work without tests. A clean report covers only the checks that ran.

## Four risks ordinary tests can miss

| Risk | Example | What FlowGuard checks |
| --- | --- | --- |
| **Copies drift apart** | Checkout and the offline bill export apply different late fees | Compares marked copies on inputs supplied by tests when both can be replayed safely. |
| **Errors are swallowed** | `except Exception: return 0` hides an error | After the fallback ledger is initialized, flags new handlers it recognizes that are unregistered or cannot be registered. |
| **Field write rules are bypassed** | A shortcut changes a protected field or leaves its partner stale | Checks recorded write permissions and paired writes that the source reader can identify. |
| **A decision is reversed** | A new chat undoes last week's agreement | Keeps the exact words. Code links surface them. Tests check the behavior. |

## A reproducible example: passing tests and a FlowGuard finding

Both live checkout (`checkout/fees.py`) and an offline CSV job (`batch/fees.py`) must apply the same late fee.
The demo marks both copies with `same LATE_FEE` and runs `ledger init` before the edit. The edit changes the offline rate from `2` to `3` and adds an `except Exception: return 0` fallback.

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

**Both ordinary tests pass** (`2 passed`, exit `0`). One tests checkout on day 5 and the other tests export on day 3, inside the grace period.
With FlowGuard enabled, both ordinary tests still pass. Its additional check fails (exit `1`). The report shows the fee mismatch and the broad fallback.

```console
red: ledger: Form cannot be registered: batch/fees.py:13 except Exception (batch/fees.py:safe_parse_days:Exception): catching Exception hides unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference checkout/fees.py:late_fee returns 4, batch/fees.py:export_fee returns 6 -> make batch/fees.py:export_fee agree with the reference
```

[CI example](./examples/fee-drift-demo/README.md) · [中文说明](./examples/fee-drift-demo/README.zh-CN.md)

Four variants test only the grace period and positive fees.
Both copies can charge 6 and violate a separate rule requiring 4. Change the rule to 6 and both checks pass.

> **An example of how your AI could explain it**
> *“The two tests passed. For a bill five days overdue, checkout adds 4 and the CSV job adds 6. The new helper can hide an error by returning 0.”*

<details>
<summary>Want to run this exact demo yourself? (uses a temporary folder, never touches your code)</summary>

The script creates a throwaway Git repo in a temp directory and compares native `pytest` against FlowGuard side by side.

```bash
git clone --depth 1 --branch v8.0.0 https://github.com/liuyingxuvka/FlowGuard.git
cd FlowGuard
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

</details>

## How it fits with the tools you already use

| Tool category | What it does well | What FlowGuard adds |
| --- | --- | --- |
| **Prompts & memory** (`CLAUDE.md`, `.cursorrules`, Memory MCP) | Reminds your AI of decisions and context. | Preserves exact wording. Agreements that have marks or tests get checked during runs. |
| **Linters** (Ruff, ESLint, Semgrep) | Checks code patterns, including some swallowed errors and custom rules. | Can compare marked copies on real test inputs, check recognizable writes against marked agreements, and require written reasons for new fallbacks. |
| **Specs & multi-agent frameworks** | Helps plan features or coordinate agents. | Adds checks to your existing development and test setup. It uses source comments, configuration and saved records. |

## Reference for your AI and advanced users

Your AI runs the commands and maintains the annotations below. Read on if you want to configure or audit the setup yourself.

<details>
<summary>Install, enable checks, and read the results</summary>

Use Python 3.11+ and Git in a test environment. Install `v8.0.0` from this repository. PyPI has an unrelated namesake. Choose the second line for TS/JS. Both include Prisma and SQL.

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"
python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"
```

To pin a commit, use the command in the [release notes](https://github.com/liuyingxuvka/FlowGuard/releases/tag/v8.0.0) or the full source commit in place of the tag.

Before enabling, your AI uses the [skill](./.agents/skills/flowguard/SKILL.md) to show you what will change.
The list covers development instructions (`AGENTS.md`, an existing FlowGuard block in `CLAUDE.md`), test setup
and CI files, any npm test settings it needs to update, the fallback ledger and the local cache. If a custom
setting or link points outside the project, your AI includes its actual destination. See the
[setup write inventory](./.agents/skills/flowguard/reference.md#setup-write-inventory) for exact paths.
After you approve, your AI enables checks, shows `git status --short` and `git diff`, then runs your usual tests.
First-time FlowGuard setup for pytest

```bash
cd your-project
python -m flowguard init
python -m flowguard ledger init
python -m flowguard new-task
python -m pytest
```

`init` preserves an existing `.flowguard/ci.yml`. It can write a static-only CI fragment in a project whose tests npm runs and pytest has none of its own.
Run `ledger init` only for a missing ledger, before edits. Without tests use `python -m flowguard check --static`. Runtime behavior stays untested.

Start with the checks that match your project.

| Level | What to use | What it guards |
| --- | --- | --- |
| Level 1 | `# flowguard: same NAME` + `.flowguard/ledger.toml` | Marked copies and recognizable new exception fallbacks |
| Level 2 | `writers` and `together` comments | Recognizable unauthorized writes and missing partner fields |
| Level 3 | `req add`, `rules.toml`, `known.toml`, `tests/intent/` | Owner wording, tested decisions, and open questions across sessions |

### Level 1: Necessary copies and the fallback ledger

Tag copies that must agree (`#` in Python, `//` in TS/JS). Use `ref` to name the reference copy.

```python
# flowguard: same ROUND ref
def round_amount(value: float) -> int:
    return round(value)

# flowguard: same ROUND
def preview_amount(value: float) -> int:
    return round(value)
```

Test-driven `same` replay needs an observed call. Static checks can compare some literal differences, and `check` can derive inputs for some Python copies. Logging and other side effects can prevent safe replay. A marked agreement may then be reported as `not compared`.

`python -m flowguard ledger init` records existing non-raising exception handlers in `.flowguard/ledger.toml`. The enabled ledger checks recognized new fallbacks.
Python's bare `except` and literal `except Exception` cannot be registered as new fallbacks. A Python alias such as `except E` or a TS/JS `catch` can be registered with a written reason and a rule citation.
FlowGuard checks the entry and the cited text. Approval still comes from you.

### Level 2: Field write agreements

Use `together` for fields that must be written as a pair and `writers` for the allowed functions.
The map can recognize direct assignments and some in-place edits such as `.append()` or dict updates on typed receivers. Dynamic writes such as `setattr` and `__dict__` updates can escape enforcement.

```python
# flowguard: together Booking.employee_id Booking.unit_id on=update
# flowguard: writers Booking.employee_id reserve,release
```

FlowGuard can report `loosened` when someone adds an exception or removes an agreement comment. The warning itself leaves the exit code unchanged. Your AI needs your approval before loosening an agreement.

### Level 3: Owner words, choices, and intent rules

Save the owner's exact words once with `python -m flowguard req add <file|-> --id R1`. Cite `R1 "exact words"` in `.flowguard/rules.toml` or `tests/intent/`. Verify authorship yourself. Exclude forwarded AI drafts.
Use `known add - --act ask` with `--site`, `--why` and `--ask` for owner questions. `python -m flowguard show rules` lists the catalog and open items.

For a local rule such as `rule.period`, put `# flowguard: rule period` above the smallest Python function it governs. Cite its source and give the test an independent expected result. Reserve `every_task = true` for instructions that apply to every task.

<details>
<summary>CLI details: recording owner choices, rule citations, and local cache</summary>

When the owner picks an offered option, store both: `python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`. The reply file holds their answer as it reached you. Store the exact options as agent words in `.flowguard/requests/offers/`. If they picked without typing, add `--selected`. The reply file then holds the response the interface returned for their pick.
Cite picks as `R2 picked "Keep one version"` and typed replies as `R2 "words"`. A plain `req add` reply shorter than 40 bytes reminds you about `--offer`.

Use `show rule.<id>` or `show rules --full` to see the source and the tests that cite the rule.
`(quote found in R1)` verifies the quotation. A stale test result needs a fresh run.
`no direct intent citation found (ordinary tests may still cover it)` leaves ordinary coverage open.
`show R1 --full` lists direct replacements and the entries that cite R1.

`.flowguard/cache/map.sqlite` holds rebuildable source/Git facts and successful Vitest replay results. Keep this cache private. It can contain returned test inputs. Delete it to free space.
The file `.flowguard/cache/task.sqlite` keeps the task start, last runs, and intent results. Deleting all of `.flowguard/cache` also removes `ledger-init.json` until the ledger is committed or re-initialized.

</details>

### Reading the output

Pipe the UTF-8 task verbatim to `python -m flowguard new-task -`. The brief offers hints. Check actual edits and callers.
To look up a decision, use `show FILE:NAME` and follow its source and test links. Check assertions. Run relevant linked tests. A link alone proves no coverage.
If failure can affect a later step, test both together.
Check sources before fixing missing or stale links.

- Fix each `red` finding. Ordinary tests can fail independently. Report tool errors separately from test failures.
  If FlowGuard cannot save its evidence, pytest can fail despite passing tests. Fix storage and rerun.
- `before` and `known` describe existing issues and who decides. `before: standing backlog` counts historical structure issues and unreviewed production fallbacks. Leave unrelated cleanup to the owner.
- Only the owner can approve a `loosened` agreement. Report each such warning and each `recorded` addition.
- `changed` means a new result for a tested input. `impact` flags related code or decisions.
- Inspect `not compared` and `not checked in this run`. Even on a passing run, test or inspect each gap. Say what you verified and what remains open.
  For earlier gaps, use `show FILE --full`. Recheck affected behavior even if the message looks familiar.

Use `python -m flowguard show "what it decides"` for lookup. For cut output or `+N more`, use `python -m flowguard show --last` and verify the run.

Historical example of a clean closing line from 6.3

```text
FlowGuard 6.3 (since 99f025e): 0 red; 0.2 s
```

**Updating pytest.** With approval, rerun `python -m flowguard init` after upgrading.
With this setup, ordinary tests still run and report their own results if FlowGuard is absent or explicitly disabled. Pytest also reports that FlowGuard's checks did not run.

Projects still using the setup generated by `v6.2.0` can stop before collecting tests if FlowGuard is missing.
If you run `python -m pytest -p no:flowguard.intent.plugin` with that older setup, its sentinel fails when collected. The project's ordinary tests can still pass.

To remove the integration, have your AI revert its setup changes first. Then uninstall FlowGuard if the environment's install was dedicated to this project.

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
- **Checks** (`flowguard/intent/`): pytest and Vitest can record real inputs and replay marked copies when the operations can run safely. Map checks and sourced intent tests verify other recorded agreements.
- **Baseline**: `new-task` pins the task start commit so older debt stays `before` instead of blocking your task.

</details>

## Honest limits

- **Effect on your software.** FlowGuard guards test runs. Each test keeps its own result unless its pytest `skip_policy` turns a skip or expected failure into a failure. FlowGuard refuses pytest-xdist with workers before tests run. Builds, the dev server and production keep their existing behavior.
- **Coverage.** A clean result covers the checks that ran. Source checks can surface unmarked risks for review. Replay uses a bounded set of inputs.
- **Language depth.** Python has the deepest support. TS/JS runtime replay uses ESM Vitest. Use static checks for Jest. Parser and dynamic-language limits can leave evidence unverified.
- **Review.** The end block shows up to five `red` findings and every `loosened` item. Use `python -m flowguard check --static --all` for all static findings and `python -m flowguard show --last --full` for saved detail.

## Stability

8.x preserves 8.0 CLI commands, options, exit codes, skill ID, public SDK names and saved inputs including `[tool.flowguard]` keys and their meanings. Wording and caches can change. Removals require a nonblocking notice in an 8.x minor and wait for 9.0. See the [8.0 upgrade guide](./docs/upgrade-8.0.md) before changing a project's pin.

## Further reading

- [Intent guide](./docs/intent-guide.md) · [Local skill reference](./.agents/skills/flowguard/reference.md) · [Changelog](./CHANGELOG.md)
- Upgrade guides: [4.1](./docs/upgrade-4.1.md) · [4.2](./docs/upgrade-4.2.md) · [4.3](./docs/upgrade-4.3.md) · [5.0](./docs/upgrade-5.0.md) · [6.0](./docs/upgrade-6.0.md) · [7.0](./docs/upgrade-7.0.md)
- Feedback: open a [field-feedback issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md) (no private code or data). FlowGuard runs locally. Install updates explicitly.

Self-funded and maintained by Dr.-Ing Yingxu Liu (Code-Cat) with AI agents: [GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/) · License: MIT
