# FB22 practice-project call-neighbor census

Preliminary, before U1b's actual governed-code pointer reader. A fresh pinned-source census and the real candidate selector must be used again after the frozen source is available. These counts choose the two-way branch at this stage because even the unfiltered confirmed-edge upper bound is at most one. The synthetic product tests still own nonzero rule-site coverage and zero ordinary end-block output.

## Procedure

1. Start with the two previously approved practice exports. Check archive digest, tree metadata, path and link restrictions before opening project files. Find the unique catalog-backed project root. The electrical project has its configured code project nested below the archive root. Confirm every project file against the archived bytes, then confirm all of those bytes are unchanged after the query.
2. Take the tracked package from the exact FlowGuard source revision, load the existing configuration and catalog, and build the existing map into an outside scratch-only database. This reads confirmed links from the static source map using its own Python and TS/JS readers. There are no project tests, project dependencies, services or database connections to an application. The project source directories remain in the audited copies.
3. As a separate process, apply the exact candidate source-only patch to a package snapshot, use the same verified external map with a read-only SQLite handle, and run the candidate's `site_navigation` and `site_neighbors`. Count distinct records for each concrete mapped file. An entry adjacent through several sites or several links still counts once. The conservative lane ignores existing direct/visible entries. The remaining lane excludes known raw sites naming the queried file and existing known path matches, as well as direct governing rule sites.
4. Keep private raw diagnostics and maps in local scratch only. Share only the schema-fixed JSON aggregates. The raw maps, copy and project path list must not be added to either repository. Any refused archive, failed map, or checkout mismatch gives an incomplete outcome and cannot be counted as zero.

## Exact commands

Set `work` to the designated external work directory and `probe="$work/fb22-census"`. Run one arm at a time. Set the temporary directory to an existing directory under `$probe` and clear both application database variables and `FLOWGUARD_PYTHON` before each command.

```bash
"$work/venv/bin/python" -I -B "$probe/census.py" pt efdc3c0e "$probe/pt-prelim" > "$probe/pt-prelim.json"
"$work/venv/bin/python" -I -B "$probe/candidate-census.py" pt "$probe/pt-draft" "$probe/pt-prelim.json" "$probe/current-author-source.patch" > "$probe/pt-draft.json"
"$work/venv/bin/python" -I -B "$probe/census.py" pemel efdc3c0e "$probe/pemel-prelim" > "$probe/pemel-prelim.json"
"$work/venv/bin/python" -I -B "$probe/candidate-census.py" pemel "$probe/pemel-draft" "$probe/pemel-prelim.json" "$probe/current-author-source.patch" > "$probe/pemel-draft.json"
"$work/venv/bin/python" -I -B "$probe/candidate-census.py" pemel "$probe/pemel-v3" "$probe/pemel-prelim.json" "$probe/v3-source.patch" > "$probe/pemel-v3.json"
```

Current receipts are success status 0. The immutable source pins, archive digests, exact FlowGuard parent, candidate-package digest, histograms, per-file maximum and excess counts are in the JSON. Scratch map and temporary copy space may be reclaimed after the JSON is written and checked. Rerun each command with unused stage paths. For a different stage naming convention, keep the actual base lane location available to the candidate script as the adjacent `LANE-prelim` directory.

## What the receipts show

| Practice arm | Source files mapped | Confirmed direct edges | Files with one remaining two-way entry | Files with one remaining caller-only entry | Conservative maximum | Files over five |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PT, exact source and author-draft selector | 1,983 | 40,269 | 20 | 11 | 1 | 0 |
| Electrical project, exact source and V3 selector | 709 | 6,319 | 6 | 6 | 1 | 0 |

The fixed approved snapshots carry 16 and 105 catalog rules respectively, with zero authored governed-code pointers before U1b. PT has 3 Known entries with 6 distinct callable bindings. The electrical project has 2 Known entries with 2 distinct callable bindings; a third valid Known declaration does not provide a callable site. The latter map had 31 files with existing parse diagnostics. The scope is the confirmed edge data the product can use. Both project file trees had identical file contents before and after.

The V3 tree is `70743fa21ad17df90a0883f03e6239d710a62021`. The public author-draft patch used for both projects is `0f5ee83c13234a32f6165740b8cccee999df650205576781082aab988cdbb508`. For the electrical project, this draft and the V3 source patch had identical counts and histograms. V3 source-only patch SHA-256 is `02d7020d87476bba270afe742f84ee104b5e46ad4b4733621ce44b4061799485`. V3 removes a Known entry from navigation when any saved site fails to resolve, so the PT draft count safely bounds V3 without building the same large map again. Full V3 electrical-project observation is `pemel-v3.json`. Consolidation and decision appear in `aggregate.json`. The only consumable evidence files beyond the scripts are those normalized aggregate JSON files and this note.

After U1b, run the frozen candidate's actual governed-site loader as used in `show` before the same call-neighbor count. At this stage the site counts show no reason to limit the feature to callers alone.
