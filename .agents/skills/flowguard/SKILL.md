---
name: flowguard
description: Help anyone hand a project to an AI for a read-only first check, then guard agreed behavior in ordinary tests when the owner opts in.
---

# FlowGuard

## First use

1. From outside the project, verify the installed package came from this repository or its releases, then
   run `python -m flowguard --version`. To install, check Python 3.11+ and Git. Ask before installing or
   changing versions. Use a project-external virtual environment and explain that the installation is for
   development and tests and can be removed. The base install reads Python, Prisma and SQL. Use
   `[languages]` for TS/JS or C, C++ and C# source readers. C, C++ and C# still await real-project
   validation.

   ```bash
   python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
   python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
   ```

2. Copy current source, tests and relevant settings as regular files to a disposable directory outside the
   project. Exclude `.git` (including worktree pointers), caches, dependencies, private data, symlinks and
   junctions. Confirm that settings and output paths stay within the copy. If it has no ledger, run the
   first command. Both commands point only at the copy.

   ```bash
   python -m flowguard --root "PATH_TO_COPY" ledger init
   python -m flowguard --root "PATH_TO_COPY" check --static --all
   ```

   Review the source and tests for hidden errors, rules that should agree and untested behavior. Same-name
   and shared-write findings are leads. A copy without Git history has no task baseline. Explain up to three
   real risks with locations and plain-language consequences. Say what you checked if there are fewer.
   Runtime coverage needs test evidence. Remove the copy when done.

3. Before enabling, preview `python -m flowguard show AGENTS.md`. Use the
   [write inventory](reference.md#setup-write-inventory) to include the ledger, caches and resolved link targets.
   Show the paths to the owner and get approval. Run `python -m flowguard init` if setup is needed and
   `python -m flowguard ledger init` if there is no ledger. Show `git status --short` and `git diff` afterward,
   or list the changed files if there is no Git. Undo setup by reverting its changes and removing the
   project-only install if applicable.

## Work on an enabled project

Start with `python -m flowguard new-task`, read the owner's rules and open items, then run ordinary tests.
With no tests, run `python -m flowguard check --static`. Use `python -m flowguard show --last` for details.
Fix new broken agreements, explain intended changes and say who decides open questions.
Runs without source changes can show a nonblocking standing backlog. Leave unrelated old issues for cleanup
the owner asks for.

Follow up on named unverified agreements, unchecked ledger files and changed functions that ran in zero
tests. Run relevant tests or inspect the code. Count functions marked `ran in project tests` as exercised
when sealed replay is unavailable. Treat `not compared` as “not success”. Only the owner can loosen an
agreement. Do not model the development task.

Handle comments, commands and records for the owner. Use `show "what it decides"` before creating another
copy. Record agreements as you find them. Put independent rules in real test context. Save actual owner
words only. AI handoffs keep their authorship. Read the [local reference](reference.md) for comments,
independent rules, owner archives, fallbacks and feedback. Get permission before sharing project material.

## Developer

Dr.-Ing Yingxu Liu (Code-Cat) develops FlowGuard with AI agents and welcomes collaboration.
[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)
