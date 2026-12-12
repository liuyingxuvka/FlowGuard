# Importer

<!-- flowguard:start -->
## FlowGuard rules for the project agent
1. Start each task with `python -m flowguard new-task`; read its brief (owner rules, open items) before you change code.
2. Run the project's tests. FlowGuard prints last; its first line counts each kind. `python -m flowguard show NAME` explains any name.
3. `red` means your change broke a recorded agreement: fix the code. An `except=`, a removed flowguard comment or a `.flowguard/known.toml` edit that clears it loosens the agreement, which is the owner's decision. Include every `loosened` and `recorded:` line in your report to the owner.
4. `known` and `before` were there before your task; after `->` each line says what is known and who decides. `standing backlog` is non-blocking. Work on unrelated historical files only when the owner asks for that cleanup. You choose when to raise an open question with the owner.
5. `changed` means a function with an agreement (a `flowguard: same NAME` mark or a rule's home) returned a different result for the input shown. Fix it or explain the intended change. `impact`, `not compared` and `not checked in this run` do not fail tests. Before handing over, run the relevant tests or inspect the code for each named unverified agreement, unchecked ledger file, and agreement a `not checked in this run` line names: nothing verified it in this run.
6. When you find two places that must agree, mark each with `flowguard: same NAME` in the same change; record a problem only the owner can decide in `.flowguard/known.toml` with `act = "ask"` (`known add` writes one). Keep a one-place bug fix covered by an ordinary regression test, outside FlowGuard agreements.
7. Store the owner's own words once with `python -m flowguard req add - --id R<n>`, never your own text. When the owner picks from options you offered, store the reply with them (`--offer FILE --picked TEXT`), the options as your words and the pick as the owner's. Keep `.flowguard/rules.toml` current, each rule's source quoting those words.
<!-- flowguard:end -->
