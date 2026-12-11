# P7 history feasibility, read-only

The binding conditions in PLAN-rev3 §3.2 and purpose-audit P7 require at least 8 of the 11 fixed Planning Tool firings and at least half of the original fg31 firings to be useful before any implementation. Usefulness means a real code change deliberately replaced by the named earlier commit. It excludes formatting, generated text, lockfiles and edits that only move code within the same change. Repairs and owner-directed corrections remain eligible. The reviewed handoff has five accepted useful Planning Tool cases and six still to judge. The threshold therefore requires at least three additional useful cases from that exact cohort.

## What the approved copies support

| Scope | Trigger and single direct parent uniquely reachable | Distinct approved direct-change blob versions | Already local | Missing |
| --- | ---: | ---: | ---: | ---: |
| All fixed cases | 11 of 11 | 5,605 | 1,852 | 3,753 |
| Still unjudged | 6 of 6 | 1,802 | 124 | 1,678 |

The reachability check used the authorized 769-commit reference copy. The published small non-firing control is reachable too. With Git object no-lazy-fetch enabled, the practice exporter's path and regular-mode policy filtered the two trees in each trigger-parent pair. The probe compared their permitted path-to-object identities and queried local object-type metadata across the authorized stores. The six unjudged pairs have 1,112 permitted changed-path observations. None has all of its permitted direct-change bytes available locally. Case IDs, private paths, descriptions and object IDs are absent from the result. No blob contents were opened, no network transfers were made, and no project checkout, test, database, product edit or push took place.

These are metadata availability counts for all permitted direct changes, not P7 source/hunk totals. The object's presence in a tree identifies bytes a narrow authorized retrieval could supply. It cannot identify which old hunks the original matcher chose or prove deliberate replacement. The direct parent of a firing also need not be the old commit that replaced the put-back code.

## What would allow the original judgement

The inspected published bench prep has the fixed triggers, rules and accepted labels. It has no original matching program or witness manifest giving the earlier replacing commits and matched hunks for the six unjudged cases. The PT count of 614 source commits is already published, but its exact revision range/path set and diff/matching choices are absent. The public 7.0 archive supplies Git history, but no documented original fg31 range/path list, firing identities or denominator. Neither the 769 available PT ancestors nor the 40 public release-range commits can substitute for those denominators.

A privacy-reviewed witness bundle for each of the six fixed triggers could name the earlier replacing revision and the relevant old/new hunks, with enough context on both sides for an independent code-versus-exclusion judgement. Only those exact, policy-vetted blob IDs would then need targeted retrieval if absent. The other sufficient route is the original frozen matching and scoping record with a reproducible per-trigger witness inventory. It needs the exact history bounds, included source paths, parent and rename treatment, diff and hunk extraction rules, whitespace normalization and duplicate counting. The registered public fg31 cohort or equivalent original frozen replay, followed by independent judgement of every firing, is also required.

**Current status: unevaluated.** The five accepted useful cases remain accepted, the six pending cases retain their original status, and the available Git graph does not establish the PT or fg31 usefulness gates. This preflight supplies no implementation trigger and does not change the cited exact-match recall limit.

The run is recorded in aggregate-only `feasibility.json`. The local replay is `feasibility.py` and reuses the earlier approved P11 metadata-only Git reader. It does not call a text diff or define a new matcher.
