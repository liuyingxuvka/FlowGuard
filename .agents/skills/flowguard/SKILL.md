---
name: flowguard
description: Give a coding AI a read-only project check and guard agreements in ordinary tests after approval.
---

# FlowGuard

## First use

1. [Verify the installation](reference.md#identify-the-installation) comes from this repository or its releases.
   Run `python -m flowguard --version`
   outside the project. If missing, check Python 3.11+ and Git. Ask before a removable install in a virtual
   environment outside the project for development and tests. The base install reads Python, Prisma and SQL.
   Use `[languages]` for TS/JS or C, C++ and C#. The C, C++ and C# readers still await real-project validation.

   ```bash
   python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.3.0"
   python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.3.0"
   ```

   To pin the source, see the [release notes](https://github.com/liuyingxuvka/FlowGuard/releases/latest).
   Use its pinned command or the full source commit in place of the tag.

2. Make a disposable copy outside the project. Copy source, tests and relevant settings as ordinary files.
   Exclude `.git`, caches, dependencies, private data, symlinks and junctions. Keep settings and output paths
   inside the copy. Run the first command only if there is no ledger.

   ```bash
   python -m flowguard --root "PATH_TO_COPY" ledger init
   python -m flowguard --root "PATH_TO_COPY" check --static --all
   ```

   Check named locations in the source as soon as either command finds one. Explain up to three verified
   risks in plain language, or what you checked if there are fewer. Same-name and shared-write findings are leads. The copy has
   no Git baseline. Static checks cannot prove test coverage. Delete the copy afterward.

3. Before enabling, preview `python -m flowguard show AGENTS.md` and use the
   [write inventory](reference.md#setup-write-inventory) to list changes, including ledger, caches and resolved
   link targets. Get owner approval. Run `python -m flowguard init` as needed and `python -m flowguard ledger init`
   if missing. Show `git status --short` and `git diff`, or list changes without Git. To undo, revert the setup changes
   and uninstall FlowGuard if installed for this project.

## Daily work

Start with `python -m flowguard new-task`. Read owner rules and open items. Run ordinary tests.
Without tests, run `python -m flowguard check --static` and explain that runtime behavior remains untested.
Use `python -m flowguard show --last`. Fix new broken agreements, explain intended changes and say who decides.
Runs without source changes can show a nonblocking standing backlog. Leave unrelated old files alone.

Follow up on named unverified agreements, unchecked ledger files and changed functions that ran in zero tests.
Run the relevant tests or inspect that code. `ran in project tests` means the project exercised the function.
`not compared` means “not success”. Only the owner can loosen an agreement.
Report every `loosened` and `recorded:` line to the owner.
Cover one-place bug fixes with ordinary regression tests outside agreements.

Handle commands for the owner. Do not model the development task. Use `show "what it decides"` before adding
a copy. Put independent rules in real test context. Archive only actual owner words. AI handoffs keep their authorship.
Ask before sharing project material. See the [reference](reference.md).

- [Mark agreements](reference.md#agreement-comments) or [write independent rules](reference.md#intent-rules-and-real-context).
- [Record decisions](reference.md#owner-rules-and-open-items) or [document fallbacks](reference.md#sources-and-fallback-reasons).
- [Inspect an outcome](reference.md#inspecting-a-result) or [report feedback](reference.md#feedback-and-new-releases).

## Developer

Dr.-Ing Yingxu Liu (Code-Cat) develops FlowGuard with AI agents and welcomes collaboration.
[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)
