---
name: flowguard
description: Help anyone hand a project to an AI for a read-only first check, then guard agreed behavior in ordinary tests when the owner opts in.
---

# FlowGuard

## First use

1. Check the project's development interpreter from a neutral directory. Verify that any installed `flowguard` came from the `liuyingxuvka/FlowGuard` repository or its releases, then run `python -m flowguard --version`. If FlowGuard is missing, check Python 3.11+ and Git. Look for JavaScript/TypeScript (use `[languages]`) and Prisma/SQL (readers already included). Say, “I'll install this in your development and test environment. It stays out of your live app and can be uninstalled.” Ask before installing or changing a version. For the first check, put any new installation in a local virtual environment outside the project. Use the base command or the one with language support.

   ```bash
   python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
   python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
   ```

2. For a first or read-only report, keep the original project as it is, even if FlowGuard is already enabled. Copy the current source, tests and relevant configuration to a disposable directory outside the project. Leave out Git internals, caches, installed dependencies and private data. Copy regular files and keep links from pointing back to live files. The check writes local caches, so point `--root` at the copy. If the copy has no ledger, create a temporary one there to surface existing fallbacks, then inspect the static findings and the copy's ledger. These commands inspect the source only.

   ```bash
   python -m flowguard --root "PATH_TO_COPY" ledger init
   python -m flowguard --root "PATH_TO_COPY" check --static --all
   ```

   A copy without Git history has no task baseline. Treat its findings as a static inventory and leave any setup or commit suggested by the output for the owner's decision. Check them against the actual source and test definitions. Look for hidden errors, rules that must match across different places, and important behavior that tests may miss. Name two or three real locations when available and explain what can go wrong there. Treat static leads as places to investigate. Runtime coverage needs evidence from test runs. Say what you checked if there are fewer examples. Remove the temporary copy when done.

3. Ask the owner whether to enable ongoing checks. After approval, run `python -m flowguard init` in the real project if setup is needed and set the fallback baseline with `python -m flowguard ledger init` if it has no ledger. Run `python -m flowguard new-task` before the project's ordinary tests. Explain the development files that setup adds or changes. To undo setup, revert those changes and, if installed for this project alone, uninstall the package from its environment.

## Work on an enabled project

Handle `new-task`, `same` / `together` / `writers`, `ledger.toml`, `req add`, and `known.toml` yourself. Report the behavior you checked or fixed, the evidence you still need, and any decision the owner must make. Translate `red` as a broken agreement to fix, `before` or `standing backlog` as an older issue that leaves today's work running, `not compared` as something still to verify, and `loosened` as a change to an agreement that needs the owner's approval.

1. Start with `python -m flowguard new-task` and read its brief: the owner's current rules and the open items. It records the task's baseline.
2. Run the project's ordinary tests and read the FlowGuard block at the end; its first line counts each kind. `red` means your change broke a recorded agreement: fix the code. `before` and `known` were there before your task: after `->` each says what is known and who decides; you choose when to raise an open question with the owner. `changed` means a function returns something else for the input shown: say so if you meant it. `impact` and `not compared` are not failures; `not compared` is unverified, not success. `python -m flowguard show --last` prints every line with its details.
3. Use `python -m flowguard show "what it decides"` before changing another copy. Reuse an existing agreement rather than writing a second policy.

Before handing over, follow up on each named unverified agreement, unchecked ledger file, and changed function that `ran in 0 tests`. Run its relevant tests or inspect the code, using `python -m flowguard show --last` for the full list. Functions marked `ran in project tests` were exercised by ordinary tests and were ineligible for sealed replay. Treat that count as background and report any actual test failures.

`before: standing backlog` counts existing structure issues and unreviewed production legacy fallbacks without failing the task. Leave unrelated historical files for a cleanup the owner asks for. Setup and the task brief give representative examples. Run `python -m flowguard check --static --all` for a deliberate review of the backlog.

Mark necessary same-name copies with `flowguard: same NAME`; `same NAME ref` marks a chosen reference. Use `together A B,C` for fields written together and `writers A f,g` for allowed writers. Bare writers refer to the comment's file; other files use repository-relative `path:function`. An `except=`, a removed comment or a `.flowguard/known.toml` edit that clears a finding loosens an agreement, which is the owner's decision. Use `#` in Python and `//` in TS/JS.

An independent rule belongs in `tests/intent/` and cites the owner's words or an exact document sentence. Its anchor is a Python function (TS/JS copies use `same`). Store actual words once with `python -m flowguard req add <file|-> --id R1`, or a pick with `--offer FILE --picked TEXT`. Words written by another AI stay its words even when delivered as a user message. Keep `.flowguard/rules.toml` current, each rule's source quoting those words. For a problem only the owner can decide, `known add --act ask` writes an entry in `.flowguard/known.toml`. Put `<!-- flowguard: about path:symbol -->` above Markdown that describes code so a change to that code names the text. A text about a file or `folder/` is that module's contract and also appears on changes to resolved callers and callees. `python -m flowguard show PATH` lists a module's contracts and connections. For a list the code holds, `python -m flowguard docs` writes between `<!-- flowguard: generate fields Model -->` (or `values`, `functions`, `constants`) and `<!-- flowguard: end -->`. Keep other context in real tests.

Record an agreement in the change that finds it. A new fallback needs a `.flowguard/ledger.toml` entry with its behavior, reason and written rule. The ledger cannot list forms a finding refuses. `check --all` lists open structure findings.

An AI-authored handoff keeps its authorship when the owner forwards it. In a mixed message, use `req add` for the owner's own decision only. If the owner disowns an incorrect attribution, run `python -m flowguard req retire R1 --not-owner`. When the owner replaces a genuine earlier instruction, store the new original with `req add` and `--supersedes R1`.

Whether anything about a project may leave it is its owner's decision; where it may, report what FlowGuard gets wrong or could do as an issue, without the project's code, names or data. FlowGuard never updates itself (reference: Feedback and new releases).

Do not model the development task. Runs without source changes can show a nonblocking standing backlog. The [local reference](reference.md) covers examples, when to record a decision and delegated work.

## Developer

Dr.-Ing Yingxu Liu (Code-Cat) leads FlowGuard and develops it with AI agents. Work and collaboration inquiries are welcome. [GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)
