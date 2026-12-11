# P7 history gate preflight

Bound sources are PLAN-rev3 §3.2 P7 (315–318), ordered Batch D (173–174), and purpose-audit.json plan_changes[6] on Temp 34d8f4fdd06a308fc2df65ecc5216b5d1746377e. Public FlowGuard checkout was 4ce046a2. This was a read-only evidence review. No detector, trial, or product change.

## Fixed requirement

A change puts code back when it re-adds at least five exact hunks (20 or more characters after stripping whitespace), or hunks from at least two earlier commits that replaced them. Judge every historical firing in PT and fg31 against the same rubric before building. Useful means real code deliberately replaced by the named earlier commit. Formatting, generated text, lockfiles and code moved within the change are not useful. A repair of an earlier put-back or an owner-directed correction can be useful. Keep those outcomes in the accepted rubric. A trigger is separate from a useful human-facing notice.

At least 8 of 11 PT firings must be useful, and at least half of fg31 firings. If the gate passes, one never-red impact line names the earlier commits and uses the registered step, “name them in your report; if an owner decision is undone, ask the owner before changing either.” Purpose-audit fixes one Git log call per run that removes lines (counted by U6a), a single not-checked line when history cannot be read for those files, and a short-history disclosure in show --last. If the gate fails, state the limit. The rule cannot prove semantic reversals or catch every small one.

## What the tracked evidence establishes

| Historical measure | Sanctioned result |
|---|---|
| PT cohort | 11 firings across 614 source commits. All 11 abbreviated firing IDs are specified. |
| Judged useful (5) | Owner-directed import 12a2faae, repairs c130e6bd, 52cbb7eb, 257f50e2, and owner-directed correction 6878c4b9. |
| Still unjudged (6) | c510f9f1, f265bde8, 9fbf6f46, 7d1ce708, bf5f39d5, 37300ce4. At least 3 must be useful. Currently supported numerator is 5, not 8. |
| Anchor case and recall limit | 12a2faae restored 1,361 hunks from 76 commits. The audit records 25 later partial re-reverts. This does not turn all 25 into separately registered firings. Known case 15b19f4e has 4 hunks from 1 commit and did not fire; 1 of 2 known cases detected. |
| fg31 gate | No tracked P7 firing census, denominator or per-firing judgement. The public 7.0 reference 1978ef770b86001ab427941ea8888c304fefbe3d is locally present with full history; it is an available reference for a future replay once the P7 scope is fixed. P7 itself does not pin its explicit range/path list. |

Only the tracked purpose audit carries the six PT IDs. The four experiment receipts under 证据/ do not carry P7 observations. There are no sanctioned handoff rows with per-firing matched/replacing diff context, frozen scanner/events manifest, PT range/parent/path rules or fg31 P7 judgments. The handoff explicitly excludes searching for original experimental records. The aggregate excerpt specifies the trigger and human rubric, not the original hunk-splitting, merge-parent or source-path policy. Do not substitute guessed scope, a new algorithm, or a public anecdote for the documented cohort.

The sanitized implementation report at lines 252–258 records three independent PT practice snapshots with identity and archive hashes. Even the 1,890-file snapshot at 12a2faae identifies one scorable current tree, not the earlier replacement patches or any of the six outstanding case pairs. The report explicitly sends historical gates back to commit history. Its lines 260–269 report U16a's 769 PT and 1,773 public FlowGuard ancestors, which count cited words and test anchors. Those are not the P7 614-source-commit denominator or a P7 firing census. No practice archive or PT history was opened during this preflight.

## Minimum missing evidence

To run the existing gate, obtain an authorized, privacy-reviewed P7 packet for the original six unjudged PT cases. Each needs a confirmed triggering diff, the replacing commit and enough independent context to judge deliberate code replacement versus excluded cases. Keep the cohort fixed and report counts only. A validated historical replay with the original scope, trigger and resulting case identities can supply that packet if the private owner permits the review in isolation. On the public side, the range/path policy and all fg31 firing IDs must be recovered or explicitly fixed and grounded in the registered detector before independently judging every firing. A zero or unspecified denominator cannot establish the required half. At present the gate is unevaluated, and there is no basis to start implementation or declare it failed.
