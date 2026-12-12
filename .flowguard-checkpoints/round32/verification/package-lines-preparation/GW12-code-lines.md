# GW12 package code lines through accepted U13a

Provisional release-report evidence for exact commits `1978ef770b86001ab427941ea8888c304fefbe3d` (published `v7.0.0`) and `879a3d5aed0846ee94b0476556e34d9588b58187` (accepted U13a). PLAN-rev3 §9.1 gives the historical totals and §3.2 P9 makes GW12 report-only. The handoff does not retain the original line-count command. Counting LF bytes in each tracked regular `.py` and `.mjs` file under `flowguard/` reproduces both published package totals exactly. Counting `.py` only under `tests/` also reproduces both published test totals. All package lines count equally, including blank lines, comments, docstrings and the co-located `flowguard/adapters/vitest/session.test.mjs`. Package Markdown and material outside that directory are excluded from the matched headline.

| Exact scope | v6.2.0 control | v7.0.0 baseline | Accepted U13a | Delta from v7.0.0 |
| --- | ---: | ---: | ---: | ---: |
| Package `.py` + `.mjs` (GW12 matched scope) | 49,364 | 54,744 | 56,481 | +1,737 (+3.17%) |
| Package Python alone | 48,762 | 54,000 | 55,581 | +1,581 |
| Package `.mjs` alone | 602 | 744 | 900 | +156 |
| All regular package files, including Markdown | 49,532 | 54,913 | 56,629 | +1,716 |
| `tests/` Python control | 66,790 | 74,039 | 80,835 | +6,796 |

## Python changes by accepted integration commit

The table is the product Python diff to each first parent. Twelve of the 38 first-parent commits have no product Python change, including U8b's test-only commit. The full CSV records those rows and their summaries. Two additional commits entered through the merge and have zero package Python changes. Their IDs and zero counts appear in a separate section of `sizes.json` and are excluded from the first-parent sum.

| Commit | Unit | Added | Removed | Net |
| --- | --- | ---: | ---: | ---: |
| `09c86773` | U1 (every_task part) | 14 | 6 | +8 |
| `b050c11e` | U2a | 186 | 65 | +121 |
| `e4a628e5` | U2a follow-up | 57 | 24 | +33 |
| `1d220b7f` | U2b | 85 | 5 | +80 |
| `e67c6a51` | U2b follow-up | 62 | 49 | +13 |
| `0a1697ff` | U3a | 217 | 42 | +175 |
| `74c8f879` | U3b | 68 | 14 | +54 |
| `abc6acab` | U4 | 128 | 88 | +40 |
| `9e154cde` | U5 | 82 | 35 | +47 |
| `91b76d82` | U6a/S6 | 124 | 46 | +78 |
| `867f3a02` | U7 | 122 | 56 | +66 |
| `561c41b4` | U8a | 53 | 16 | +37 |
| `72bda82d` | U8b | 0 | 0 | +0 |
| `aba40775` | U9 | 11 | 12 | -1 |
| `083de218` | R1 | 104 | 91 | +13 |
| `ca423ddd` | R2 | 320 | 413 | -93 |
| `7b519164` | R4 | 32 | 11 | +21 |
| `69b8dec4` | R6 | 347 | 862 | -515 |
| `85345c20` | U10a | 184 | 9 | +175 |
| `ef79433b` | U10b | 230 | 56 | +174 |
| `7824d73f` | U10c | 111 | 19 | +92 |
| `0f63a00a` | U10d | 201 | 40 | +161 |
| `0473f1da` | U11a | 57 | 14 | +43 |
| `9024b7bd` | U11b | 237 | 48 | +189 |
| `e760b39c` | U12a | 81 | 5 | +76 |
| `4ce046a2` | U12b | 344 | 93 | +251 |
| `879a3d5a` | U13a | 283 | 40 | +243 |
| First-parent sum | All accepted-range starts to U13a | 3,740 | 2,159 | +1,581 |
| Direct v7.0.0 → U13a comparison | Endpoint trees | 3,534 | 1,953 | +1,581 |

U13a's +283/−40/+243 reproduces the unit acceptance report. The line count measures size and accumulated edit churn. It does not indicate behavior, complexity, or correctness.

## Reproduce

```bash
env GIT_NO_LAZY_FETCH=1 "$WORK/venv/bin/python" -I -B "$OUT/measure.py" "$PUBLIC_FLOWGUARD" "$OUT"
```

The script reads immutable Git data with `ls-tree -r -z` and `cat-file --batch` using no working-tree bytes. For each committed comparison it runs `git diff --numstat -z --no-renames --no-ext-diff --no-textconv --diff-algorithm=myers PARENT COMMIT -- flowguard` and counts only paths ending in `.py`. Renames count their removed and added paths independently. The script verifies both Python diff nets against each other and the endpoint code-line difference. Each tracked target language file at the measured endpoints has a terminal LF, so LF and Git text-line counts agree. Durable numeric outputs are `sizes.json` and `python-first-parent.csv`. The counting command exited 0. Product tests and distribution bytes remain outside this provisional measurement.
