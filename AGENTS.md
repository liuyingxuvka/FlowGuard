# FlowGuard repository rules

FlowGuard finds existing decisions and checks necessary copies against one executable rule.
Ordinary edits do not need an intent model or a separate task record.

<!-- flowguard:owner-start -->
FlowGuard writes this list from .flowguard/rules.toml: change a rule there, not here. Each line is an AI summary of the quoted words; a quote marked owner is the owner's own words, one marked doc comes from that document.
- Communicate with the owner in Chinese. (rule.chinese-conversation; owner R58: "你用中文跟我交流，怎么刚才又给我写了一大堆英文？")
- Explain things to the owner in plain everyday Chinese they understand: short sentences, what was done, what comes next and what it means for them, without internal ids, file names, code terms or English jargon unless the owner asks for them. (rule.plain-words; owner R20261208-bc24: "能不能用我听得懂的话说？")
- Do not time FlowGuard runs. (rule.no-timing; owner R20261209-99a2: "完全别计时了")
- The goal is to keep only the main branch: merge what belongs there and remove branches no longer needed. (rule.keep-main; owner R110: "我们最终的目标是只留一下主分支一直")
<!-- flowguard:owner-end -->
<!-- flowguard:start -->
## FlowGuard rules for the project agent
1. Pipe the task verbatim to `python -m flowguard new-task -`. For a small tweak or awkward quoting, use `python -m flowguard new-task`. Read the brief before editing.
2. Run the project's tests. FlowGuard prints last; when the output was cut, read it with `python -m flowguard show --last`. `python -m flowguard show NAME` explains any name.
3. `red` means your change broke a recorded agreement: fix the code. An `except=`, a removed flowguard comment or a `.flowguard/known.toml` edit that clears it loosens the agreement, which is the owner's decision. Include every `loosened` and `recorded:` line in your report to the owner.
4. `known` and `before` were there before your task; after `->` each line says what is known and who decides. `standing backlog` is non-blocking. Work on unrelated historical files only when the owner asks for that cleanup. You choose when to raise an open question with the owner.
5. `changed` means a function with an agreement (a `flowguard: same NAME` mark or a rule's home) returned a different result for the input shown. Fix it or explain the intended change. `impact`, `not compared` and `not checked in this run` do not fail tests. Before handing over, test or inspect each agreement or ledger file the last two kinds name: nothing verified it.
6. When you find two places that must agree, mark each with `flowguard: same NAME` in the same change; record a problem only the owner can decide in `.flowguard/known.toml` with `act = "ask"` (`known add` writes one). Keep a one-place bug fix covered by an ordinary regression test, outside FlowGuard agreements.
7. Store the owner's own words once with `python -m flowguard req add - --id R<n>`, never your own text. When the owner picks from options you offered, store the reply with them (`--offer FILE --picked TEXT`), the options as your words and the pick as the owner's. Keep `.flowguard/rules.toml` current, each rule's source quoting those words.
<!-- flowguard:end -->

## Owners and layout

- `flowguard/structure/`: generated Python map, fingerprints and fixed source queries.
- `flowguard/intent/`: rules, literal rows, source anchors, small flows, pytest integration and incremental checks.
- `flowguard/map/`: shared source readers, Git boundaries and immutable owner records.
- `tests/intent/`: FlowGuard's own product rules; ordinary tests remain in `tests/`.
- `.agents/skills/flowguard/`: the single public skill. `docs/intent-guide.md` explains the API.

## Working and publishing

- Extend the existing owner. Do not add another runner, record format or workflow for the same job.
- Keep expectations independent of the implementation; bind actual calls and retain genuine regressions.
- Save only actual owner words, byte for byte. Never edit `.flowguard/requests/` or invent attribution.
- Change code and tests together. Record the actual command, result and any unfinished boundary.
- Tests never hide errors behind skips. Effective platform/version `skipif` or `xfail` markers retain their meaning.
- One route per function: when a step fails, the error reaches the caller or is reported with its text; never a quiet default, a skipped check or a second path. `.flowguard/ledger.toml` lists every exception handler that can end without raising, per function with its count, what it does and why it may stay, and the written rule it serves; ordinary pytest fails on a new, changed or vanished one.
- Source equivalence uses `flowguard/map/common.py:normalize_newlines`; binary resources keep exact bytes.
- Keep generated maps, pytest caches and execution records out of git.
- Commit in your own words. Add `Request: R<id>` for the stored words the change answers.
- Before publication freeze the source, run the full suite with a virtual environment outside this project,
  and require the complete `ci.yml` on that exact main commit. All Linux Python 3.11/3.13 and Windows
  Python 3.12 jobs must succeed. Do not replace failed or incomplete results with an older success.

Version numbers are independent for each project; use the same MAJOR.MINOR.PATCH rules:

- At 1.0 and later, incompatible changes to a supported public CLI, skill id, SDK or saved input format raise MAJOR; backward-compatible features raise MINOR; corrections within the existing contract raise PATCH. Internal code volume or a dependency's version is not a version criterion. Never skip a number.
- Before 1.0, keep the unstable status explicit: incompatible public changes raise MINOR and describe migration. Publish 1.0 when declaring a stable contract, not merely because the implementation changed.
- A format consumed by a documented command remains a contract even when generated. Distinguish it from disposable caches. A new required field or changed supported meaning needs a compatibility decision; do not silently reinterpret old material.
- For a changed public surface, retain a small existing valid example and a real counterexample. Explain a corrected old bug separately from a new requirement. Give rejected old material a rebuild path from original inputs; never invent verified results, source digests or evidence fields to make it load.
- Record the release classification and migration in the existing CHANGELOG. Preserve historical commits, tags and releases; append corrections instead of renumbering them. Changes limited to repository policy or maintenance tooling do not by themselves require a product release. Raise a maintenance dependency only for a capability actually used or an evidenced correctness fix required by that workflow, not merely because a new tag exists.

Public saved inputs include the documented intent rules, literal rows, original data and immutable owner-word archives. Generated maps, traces and test caches may be rebuilt; they do not replace those inputs or independently verify their meaning.

Changelogs use the actual date and describe user-visible changes. Installing the skill, tagging and publishing require the maintainer's explicit request.
