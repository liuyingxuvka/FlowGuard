U29 working draft after cumulative independent review. The draft is not signed off. Its base is the staged source snapshot 9241f695, whose identical tree must first pass repository verification. See review.json for hashes. Apply draft3.patch to the approved predecessor only.

Commands, from the isolated checkout with the outside virtual environment:
- python -m flowguard new-task
- python -m pytest -q tests/intent_engine/test_recorded_row_changes.py (initial six scenarios, five failures on the original snapshot)
- python -m flowguard ledger check (224 entries, zero red, zero unverified)
- python -m pytest -q tests/intent_engine/test_{recorded_row_changes,incremental,not_heavier,step_texts,task_cache}.py (Bash expansion, 98 passed after all review corrections)

A new ledger entry covers invalid inert data. It reports why comparison is incomplete and cannot establish a removal from that lack of evidence. No execution of project code to infer old values.
Loosened notice: ledger: history.py:_cases:(ValueError, TypeError, ArithmeticError) entry added.
Still required on the signed-off predecessor: identical source and review identity, fresh task, focused tests and ledger checks, unchanged-project controls, whole-repository check, then the batch suite.
