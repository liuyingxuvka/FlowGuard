# Public command and saved-form inventory for 7.0.0

Source pin `1978ef770b86001ab427941ea8888c304fefbe3d`. The two JSON files beside this note are read-only source reconstructions for GW8 and GW10. Their `.draft.json` suffix records that the original comparator and forms manifests are unavailable. The binding limits come from PLAN-rev3 P9 and the handoff's purpose audit. The source reports a self-check of 7.0 against itself that failed only GW9 and GW11. That gives context for the original conventions without identifying which names they counted.

## Command counting

`cli_70.draft.json` records explicit option scopes and source lines from the 7.0 argument parser. Source inspection also covers manual argument processing and the generated plugin paths.

| Counter | Measured from the pinned source |
| --- | ---: |
| Top-level commands | 8 |
| Command-scoped operations | 6 |
| Unique visible options declared with argparse, excluding built-in help | 19 |
| Visible argparse options counted once at each scope, excluding built-in help | 20 |
| Unique public options including manual `--root`, excluding built-in help | 20 |
| Public options counted once at each scope including `--root`, excluding built-in help | 21 |
| Unique public and hidden accepted compatibility spellings, excluding built-in help | 21 |

`--id` is the only repeated public option. `--root` is recognized by pre-processing before building the parser and is documented for the public copy inspection. The installed `flowguard` and `python -m flowguard` reach the same parser. The bare invocation prints the brief. The hidden `req add --kind request` remains accepted as a compatibility no-op. Its other historical values, `glossary` and `adoption`, are explicitly refused. Utility help, option refusals, top-level command refusals, the native pytest adapter and the private Vitest protocol have their own entries in the JSON.

For the strictest useful public-cap comparison, include documented `--root` and count each spelling once. Report the argparse-only and compatibility totals alongside it. R3's retirement of `--deep`, if its independent gate passes, would bring that particular public-spelling total to 19 if nothing else changes. Recompute from the frozen candidate. Preserve the hidden acceptance and migration checks independently of the count.

## Saved-form counting

`forms_70.draft.json` records each normalized form's semantic ID, example syntax, writer path or parser owner, evidence path, and purpose. The base convention counts each standalone writable declaration or an independently interpreted variant of its own, such as a known action, a citation grammar, a named generated region kind, a stable configuration key or a source marker selecting the reference copy. A list's items, spelling alternatives and field combinations share one ID. Optional controls that refine a form have a separate list. Required parameters and members of one compound constructor are documented inside their form. The same criterion applies to old options. The five retired rule options remain individually traceable under `within_form_controls`; their removals are visible even though their declaration retains its base ID.

| Reconstructed inventory category | 7.0 forms |
| --- | ---: |
| Project configuration | 11 |
| Source comments | 7 |
| Markdown linkage and generated region declarations | 5 |
| Python intent declarations and values | 8 |
| Citation grammars | 7 |
| Rule catalog and known action records | 6 |
| Ledger entries and legacy reviews | 2 |
| Archive creation and authority-changing commands | 5 |
| Total normalized forms | 51 |

The draft lists 24 separately addressable controls, for a secondary displayed sum of 75. That sum illustrates the sensitivity to the counting unit. It is not a count of every nested scalar argument. Keep a visible crosswalk for the configurations and frozen features that will be retired. The accepted inert `check_lines` is included on the baseline, the Python `states()` registration and the source `states` comment have separate IDs, and the archive's `--supersedes` remains distinct from the rule declaration's `supersedes=`. Legacy review wording belongs to the editable ledger. Legacy seeds come from the existing tool route, and their historical alias is still readable. New owner records are curatable through the sanctioned command with actual owner input, and their existing body and receipts are preserved byte-for-byte. The current generated setup outputs, proof fingerprints, local caches and ordinary language/test inputs are tracked outside the editable inventory.

Before claiming GW10, review this convention independently and apply it unchanged to both trees. Every baseline form or recorded control needs a corresponding candidate row, an explicit changed-form mapping, or a refusal and recovery path. Account for any candidate-only schema and source marker. Directly inspect compatibility paths such as historical fields, archive metadata, immutable original contents and generated receipts even if outside the count. Compare with the original `forms_70.json`, `forms_80.json` and comparator when they are available. If the original convention remains unrecoverable, retain the independent review and both reported totals. The unreviewed baseline reconstruction alone cannot sign off the ceiling.

## Checks performed for this draft

The official source pin was checked. Python AST and the source readers identified the command entries, options, manual `--root`, refused names and configuration keys. The draft was checked for duplicate IDs and missing source and evidence paths. Parser status claims are from source inspection. A frozen round still needs actual execution receipts for accepted and removed paths. No repository suite ran for this audit.
