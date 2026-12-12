# R4 check_lines acceptance preparation

The seven-source census must run again at R4's actual starting commit. The separate r4-census-probe.py ran only on synthetic TOML files, using both copy and exact Git paths. Both found 6 check_lines configurations, 5 ledger configurations and 2 unreadable inputs across 14 cases. These were configuration-presence counts, with no external use conclusions. Nominal types, unrecognized containers and unreadable inputs still require source disposition before a removal verdict.

## Where a refusal must reach

- The single shared parser is structure/store.py::project_config. A live full config read is used by intent/config.py::load_config, directly by the map's ignored/build path, and by the archive/ECMA readers. Merely deleting the type-table member means the map can ignore the option and the intent loader issues only a generic unknown-key message. The removed-key diagnostic needs the exact key and a usable migration step, such as removing the key and using show --last --full for complete findings. Prepare cases with an old valid check_lines = 20, and a different positive value to show that the refusal does not depend on its old value.
- A deliberately selected current key should not leak a lookup error after its type registry entry is gone. Verify the one parser's complete current read and current keys=("check_lines",) read. Retain independent current packing/pytest sections and selective historical reads of exclude or authority_docs. A valid historical file carrying check_lines must still supply those named historical values. Do not newly interpret unrelated nested-project config or build test fixtures when checking an outer project's legal roots. In the census each nested pyproject is counted separately, as the root config it could become.
- The ordinary CLI and static CLI call load_config before analysis. A raw existing ValueError gives exit 2 before dispatch. Native pytest wraps the same error as UsageError and exits 4 before collection. Vitest prepare/report each perform their own load_config and handle ValueError as exit 2. Existing status tests for genuinely invalid TOML or retained types should retain their meaning. The R4 plan separately requires a named red saved-input finding on check paths, so test its representation there rather than mistaking generic usage errors for a report. Make a positive same-key-without-retired-option control at each exercised path. No tracebacks, no successful active check treating the old key as a setting.

## Commands to run only after implementing R4

Run from the established external local venv. Use a disposable directory populated with one simple Python file and one ordinary pytest test, plus a valid pyproject.toml. Initialize and commit that control before adding the previously valid old option to the fixture's [tool.flowguard] table. Then exercise the actual entry points below on the same synthetic source. Observe exact status, stderr/stdout and any saved static/combined receipt. Do not assert on elapsed values. Compare refused and accepted fixture separately.

```bash
r4_work=$(cat /workspace/scratch/fg32/work.path)
r4_python="$r4_work/venv/bin/python"
# Set r4_fixture to the new disposable project and add the selected TOML shape
# after its baseline commit, leaving its ordinary pytest test unchanged.
"$r4_python" -m flowguard --root "$r4_fixture" check --static
"$r4_python" -m flowguard --root "$r4_fixture" check
"$r4_python" -m flowguard --root "$r4_fixture" ledger check
"$r4_python" -m flowguard --root "$r4_fixture" show example
"$r4_python" -m flowguard --root "$r4_fixture" init
(cd "$r4_fixture" && "$r4_python" -m pytest -q -p flowguard.intent.plugin)
"$r4_python" -m flowguard.intent.vitest prepare --root "$r4_fixture"
mkdir -p "$r4_fixture/observations"
FLOWGUARD_VITEST_PREPARE_SECONDS=0 "$r4_python" -m flowguard.intent.vitest report \
  --root "$r4_fixture" --plan "$r4_fixture/missing-plan.json" \
  --observations "$r4_fixture/observations"
```

The direct map probe is `flowguard.structure.build(Path(root), store_path=outside_map, workers=1)` via the same interpreter. A removed current saved key must be named with the same replacement when building the map on its own. The Vitest report command has a valid environment and absent previous report/plan so it reaches config before returning any missing-plan diagnostic. An actual Vitest acceptance can use the existing generated test/adapter fixture if the static-verdict route needs checking.

## Focused test owners

- Extend tests/intent_engine/test_excluded_files.py using the established current-config subprocess pattern in test_the_projects_own_pyproject_of_another_type_is_refused_with_its_text_as_a_toml_error_is and parser coverage in test_project_config_names_the_file_the_key_and_the_type_found_at_a_baseline_and_in_the_project. Test removed forms independently of genuinely malformed TOML. Preserve that test's retained-key type coverage with a retained key if needed. Keep the named `test_a_reader_of_some_keys_judges_and_returns_only_those` and existing baseline-loosening fixture coverage.
- tests/structure/test_reading.py reaches the shared parser, package-level factory shapes and map import roots. Exercise direct map build in a separate fixture and a nested project both as its own root and as packaging metadata of an unrelated outer root. Preserve solely historical selective reading and the original no-harm fixture.
- tests/intent_engine/test_catalog_compat_421.py::test_flowguard_43_adds_no_configuration_key_that_421_refuses compares accepted keys with the old source. Keep its independently observed 4.2.1 set intact; assert precisely the allowed current difference and the new refusal.
- Leave the render budget in the signals owner and retain test_signals.py::test_red_budget_reserves_each_family_before_stable_remainders and ::test_everything_lists_every_line_uncut_and_one_line_per_item_not_compared. The fixed five red findings plus overflow and complete saved detail are independent of the retired config. Optionally compare filtered before/after block contents with the old no-op values 1/20 in an exact baseline and the candidate's default config. The new removal test separately uses still-valid former TOML forms, then the same source with the retired setting removed.
