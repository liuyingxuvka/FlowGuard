---
name: flowguard
description: Give a coding AI a read-only project check and guard agreements in ordinary tests after approval.
---

# FlowGuard

## First use

1. [Verify the source](reference.md#identify-the-installation) before `python -m flowguard --version` outside the project.
   If missing, check Python 3.11+ and Git. Ask before a removable dev/test install in an external virtual environment.
   JS/TS needs `[languages]`.

   ```bash
   python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"
   python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"
   ```

   See the [release](https://github.com/liuyingxuvka/FlowGuard/releases/tag/v8.0.0) for the pinned command.
   Use the full source commit in place of the tag.

2. In a disposable copy outside the project, keep source, tests and settings as ordinary files.
   Exclude `.git`, caches, dependencies, private data, symlinks and junctions. Keep paths and outputs inside the copy.
   Run the first command only if the ledger is missing.

   ```bash
   python -m flowguard --root "PATH_TO_COPY" ledger init
   python -m flowguard --root "PATH_TO_COPY" check --static --all
   ```

   Inspect findings. Explain checks and up to three real risks plainly.
   Same-name and shared-write findings are leads. No Git baseline here. Static checks cannot prove test coverage.
   Delete the copy.

3. Preview `python -m flowguard show AGENTS.md`. List changes using the [inventory](reference.md#setup-write-inventory),
   including ledger, caches and resolved link targets. Get owner approval. Run `python -m flowguard init`
   as needed and `python -m flowguard ledger init` if missing. Show `git status --short` and `git diff`
   or list changes without Git. To undo, revert setup edits and uninstall any project-only install.

## Daily work

Read AGENTS.md. Pipe the UTF-8 task verbatim to `python -m flowguard new-task -`. On 7.0 use `new-task`.
Read the brief. See `show rules`. Check actual edits and callers. To look up a decision, use `show FILE:NAME`.
Read decisions, sources and assertions. Run relevant linked tests. A link alone proves no coverage.
If failure can affect a later step, test both together.
Check sources before fixing missing or stale links.
For handoffs use a trusted pytest baseline `--flowguard-base REV`.
Run ordinary tests. Without tests run `python -m flowguard check --static` and report untested behavior.
Read the summary. For cut output or `+N more`, use `python -m flowguard show --last`. Fix broken agreements.
Report tool errors separately from test failures.
Runs without source changes can show a nonblocking standing backlog. Leave unrelated old files alone.

Check named unverified agreements, unchecked ledger files and items `not checked in this run`. Report remaining gaps. For prior gaps see `show FILE --full`.
JS/TS rules need the Vitest adapter and synchronous test calls (up to 20 distinct JSON inputs per function).
`not compared` means “not success”. Check who decides. Only the owner can loosen agreements. Report every `loosened` and `recorded:` line.
Test local fixes normally. Do not model the development task. Use `show "what it decides"` before adding
a copy. Put independent rules in real test context. Archive only owner words. Credit AI handoffs to AI.
Run commands for the owner. Ask before sharing project data. [Reference](reference.md).

- [Mark agreements](reference.md#agreement-comments) or [write independent rules](reference.md#intent-rules-and-real-context).
- [Record decisions](reference.md#owner-rules-and-open-items) or [document fallbacks](reference.md#sources-and-fallback-reasons).
- [Inspect results](reference.md#inspecting-a-result) or [report feedback](reference.md#feedback-and-new-releases).

## Developer

Dr.-Ing Yingxu Liu (Code-Cat) develops FlowGuard with AI agents and welcomes collaboration.
[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)
