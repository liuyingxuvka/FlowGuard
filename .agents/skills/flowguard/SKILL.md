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
   python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.1"
   python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.1"
   ```

   See the [release](https://github.com/liuyingxuvka/FlowGuard/releases/tag/v8.0.1) for the pinned command.
   Use the full source commit in place of the tag.

2. In a disposable copy outside the project, keep source, tests and settings as ordinary files.
   Exclude `.git`, caches, dependencies, private data, symlinks and junctions. Keep paths and outputs inside the copy.
   Run the first command only if the ledger is missing.

   ```bash
   python -m flowguard --root "PATH_TO_COPY" ledger init
   python -m flowguard --root "PATH_TO_COPY" check --static --all
   ```

   Delete the copy. Explain up to three verified risks plainly. Same-name and shared-write findings are leads.
   No Git baseline or coverage proof here. Stop at the report unless the owner wants setup.

3. Preview `python -m flowguard show AGENTS.md`. List changes using the [inventory](reference.md#setup-write-inventory),
   including ledger, caches and resolved link targets. Get owner approval. Run `python -m flowguard init`
   as needed and `python -m flowguard ledger init` if missing. Show `git status --short` and `git diff`
   or list changes without Git. To undo, revert setup edits and uninstall any project-only install.

## Daily work

1. **Read AGENTS.md and the brief.** Pipe the UTF-8 task verbatim to `python -m flowguard new-task -`.
   For a small tweak, awkward quoting or 7.0, use `python -m flowguard new-task` instead.
2. **Code your way.** Leave ordinary functions and routine fixes unmarked. Do not model the development task.
   Mark only copies that must agree (`same`) or a key owner decision easy to reverse by mistake (`rule`).
3. **Run ordinary tests.** Read the closing block. Fix `red` failures and check named unverified items.
   Only the owner can loosen agreements. Report every `loosened` and `recorded:` line.

## When needed

- To look up a decision, use `show FILE:NAME`. Use `show rules` for the whole catalog
  or `show "what it decides"` for leads. Check actual edits and callers. [Check reuse](reference.md#reuse).
- A link alone proves no coverage. Read assertions. Run relevant linked tests.
  If failure can affect a later step, test both together. Check sources before fixing missing or stale links.
- For cut output or `+N more`, use `python -m flowguard show --last`. Verify the run.
  Add `--full` for omitted test names. Report tool errors separately from test failures.
  `not compared` is not success. With no tests use `python -m flowguard check --static` and report gaps.
  Runs without source changes can show a nonblocking standing backlog. Check who decides.
- For handoffs use a trusted `--flowguard-base REV`. Archive only owner words. Credit AI drafts to AI. Ask before sharing data.

[Reference](reference.md) · [Independent rules in context](reference.md#intent-rules-and-real-context) ·
[Mark agreements](reference.md#agreement-comments) · [Decisions](reference.md#owner-rules-and-open-items) ·
[Results](reference.md#inspecting-a-result) · [Feedback](reference.md#feedback-and-new-releases).

## Developer

Dr.-Ing Yingxu Liu (Code-Cat) develops FlowGuard with AI agents and welcomes collaboration.
[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)
