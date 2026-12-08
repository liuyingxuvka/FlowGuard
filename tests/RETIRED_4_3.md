# Tests retired with the 4.3 sealed comparison

FlowGuard 4.3 records each real call's JSON arguments and result and compares the recorded calls
after the session in a sealed, source-only environment (design section 4.5). The mechanisms below
were removed with that change. A test whose whole subject was one of them is listed here: its name,
the removed mechanism and the design section. Every assertion of such a test that still holds under
4.3 lives on in a migrated test of the same file or in a test under “Still covered by.”

- `tests/intent_engine/test_runtime_candidate.py::test_default_grid_includes_old_new_constants_actual_and_neighbours`
  - **Removed mechanism.** the default replay grid of a changed function (old/new constants, actual value and neighbours)
  - **Design.** 4.5: `changed` uses only the recorded inputs
  - **Still covered by.** `test_default_runtime_signals.py::test_fixed_6_same_name_copies_disagree_on_a_real_shared_input` (constants for copies), `test_sealed_session.py::test_the_neighbours_of_a_recorded_number_are_in_the_union` (±1 for copies), `test_copy_union.py::test_recorded_inputs_come_first_then_every_constant_then_the_neighbours` (their order under the 64-input cap)

- `tests/intent_engine/test_runtime_candidate.py::test_historical_code_keeps_current_anchor_identity_and_separate_old_line`
  - **Removed mechanism.** old code installed into the live function (`old_code` swap) and its event path
  - **Design.** 4.5 (sealed environment, no module loaded), 6.5 (no old-code rerun)
  - **Still covered by.** `test_runtime_candidate.py::test_prior_code_scope_never_swaps_the_live_module_even_after_exception`

- `tests/intent_engine/test_runtime_candidate.py::test_axis_provider_cannot_recursively_reenter_instrumented_tool_helpers`
  - **Removed mechanism.** axis providers called before each real call
  - **Design.** 4.5: record only, no in-test replay
  - **Still covered by.** `test_runtime_candidate.py::test_each_real_context_is_recorded_and_private_calls_are_not`

- `tests/intent_engine/test_runtime_candidate.py::test_explicit_partition_keeps_every_representative_and_actual_without_cross_field_constants`
  - **Removed mechanism.** explicit replay partition (axes and representatives) before each real call
  - **Design.** 4.5: `changed` uses only the recorded inputs
  - **Still covered by.** `test_anchor_differences.py::test_real_calls_at_the_union_representatives_give_the_class_report`

- `tests/intent_engine/test_partition_metadata_cache.py::test_closed_partition_reuses_static_reads_and_isolates_mutable_consumers` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_fixture_constant_override_repartitions_and_observes_new_real_outcome` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_current_source_bytes_invalidate_metadata_even_when_loaded_code_is_identical` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_equal_but_distinct_code_object_does_not_borrow_partition` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_new_baseline_identity_does_not_borrow_partition` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_inferred_actual_kind_repartitions_int_and_float` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_actual_value_and_existing_neighbours_stay_fresh_without_reducing_replay` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_same_input_and_same_database_object_are_observed_again_after_data_changes` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_unknown_numeric_range_is_never_reused_as_a_closed_proof` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_noninert_relevant_global_is_not_hashed_compared_or_cached` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_declared_role_and_units_are_part_of_the_static_partition_identity` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_metadata_cache.py::test_functions_in_one_file_share_source_trees_without_sharing_their_partition` (file removed)
  - **Removed mechanism.** the replay partition and its static metadata cache (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_read_reuse.py::test_removed_unknown_numeric_domain_is_reread_and_never_declared_complete` (file removed)
  - **Removed mechanism.** reuse of the replay partition readings (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_partition_read_reuse.py::test_closed_static_domain_reuses_both_readings_but_actual_value_is_still_appended` (file removed)
  - **Removed mechanism.** reuse of the replay partition readings (`Observations._partition`)
  - **Design.** 4.5; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests`

- `tests/intent_engine/test_comparison_reuse.py::test_an_unchanged_fingerprint_reuses_the_comparison_with_the_same_report` (file removed)
  - **Removed mechanism.** stored comparisons reused by fingerprint (`comparison` table, `Runtime._replay_rows`)
  - **Design.** 4.5: observations belong to one session; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_a_function_in_an_unchanged_file_is_not_compared_before_and_after`, `test_sealed_session.py::test_an_unchanged_lone_same_function_in_a_changed_file_is_not_due_for_a_comparison` (an unchanged function is not compared at all)

- `tests/intent_engine/test_comparison_reuse.py::test_a_changed_body_callee_or_constant_value_computes_the_comparison_again` (file removed)
  - **Removed mechanism.** stored comparisons reused by fingerprint (`comparison` table, `Runtime._replay_rows`)
  - **Design.** 4.5: observations belong to one session; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_default_runtime_signals.py::test_fixed_3_old_function_uses_old_module_constant_on_the_recorded_call` (a changed constant), `test_sealed_session.py::test_a_changed_function_or_a_name_with_two_copies_this_change_edits_is_due_and_listed_when_not_comparable` (a changed body)

- `tests/intent_engine/test_comparison_reuse.py::test_a_function_reading_a_file_is_never_reused` (file removed)
  - **Removed mechanism.** stored comparisons reused by fingerprint (`comparison` table, `Runtime._replay_rows`)
  - **Design.** 4.5: observations belong to one session; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_runtime_candidate.py::test_imported_constant_is_not_compared_and_names_the_import` (a function that reads outside its source is not compared)

- `tests/intent_engine/test_comparison_reuse.py::test_a_new_baseline_drops_the_stored_comparisons` (file removed)
  - **Removed mechanism.** stored comparisons reused by fingerprint (`comparison` table, `Runtime._replay_rows`)
  - **Design.** 4.5: observations belong to one session; stage 2 removes the `_reuse` fingerprints
  - **Still covered by.** `test_sealed_session.py::test_the_retired_comparison_table_has_neither_a_writer_nor_a_reader` (no comparison is stored)

- `tests/intent_engine/test_runtime_actual_neighbours.py::test_closed_partition_retains_actual_integer_and_both_its_neighbours`
  - **Removed mechanism.** neighbours of the actual value added to the replay grid before each real call
  - **Design.** 4.5: `changed` uses only the recorded inputs; ±1 only for same-name copies
  - **Still covered by.** `test_sealed_session.py::test_the_neighbours_of_a_recorded_number_are_in_the_union`, `test_copy_union.py::test_the_neighbours_of_recorded_numbers_and_of_constants_are_tried`

- `tests/intent_engine/test_runtime_actual_neighbours.py::test_neighbours_are_single_axis_witnesses_without_removing_the_closed_grid`
  - **Removed mechanism.** neighbours of the actual value added to the replay grid before each real call
  - **Design.** 4.5: `changed` uses only the recorded inputs; ±1 only for same-name copies
  - **Still covered by.** `test_copy_union.py::test_the_neighbours_of_recorded_numbers_and_of_constants_are_tried` (each neighbour moves one field)

- `tests/intent_engine/test_runtime_actual_neighbours.py::test_reused_database_context_is_read_again_for_actual_neighbour_witnesses`
  - **Removed mechanism.** neighbours of the actual value added to the replay grid before each real call
  - **Design.** 4.5: `changed` uses only the recorded inputs; ±1 only for same-name copies
  - **Still covered by.** `test_runtime_candidate.py::test_each_real_call_with_a_database_object_is_its_own_unrecorded_reading`

- `tests/intent_engine/test_runtime_actual_neighbours.py::test_native_date_endpoints_skip_only_the_unrepresentable_neighbour`
  - **Removed mechanism.** neighbours of the actual value added to the replay grid before each real call
  - **Design.** 4.5: `changed` uses only the recorded inputs; ±1 only for same-name copies
  - **Still covered by.** `test_copy_union.py::test_a_boolean_or_none_never_gains_arithmetic_or_constants_and_infinity_never_enters` (a value that is no JSON number never enters the union)

- `tests/intent_engine/test_runtime_actual_neighbours.py::test_finite_enum_boolean_and_none_inputs_do_not_gain_arithmetic_values`
  - **Removed mechanism.** neighbours of the actual value added to the replay grid before each real call
  - **Design.** 4.5: `changed` uses only the recorded inputs; ±1 only for same-name copies
  - **Still covered by.** `test_sealed_session.py::test_changed_uses_only_the_actual_json_input_after_tests` (before/after), `test_sealed_session.py::test_a_boolean_input_never_gains_arithmetic_or_numeric_constants` and `test_copy_union.py::test_a_boolean_or_none_never_gains_arithmetic_or_constants_and_infinity_never_enters` (copies)

- `tests/intent_engine/test_runtime_sql_boundaries.py::test_plain_integer_literal_is_a_real_read_without_table_callbacks[SELECT 6]`
  - **Removed mechanism.** replay of a plain SQLite literal read with a grid around the actual value
  - **Design.** 4.5: a connection argument is not JSON and is never replayed
  - **Still covered by.** `test_runtime_sql_boundaries.py::test_literal_integer_read_rejects_callbacks_before_any_extra_sql`

- `tests/intent_engine/test_runtime_sql_boundaries.py::test_plain_integer_literal_is_a_real_read_without_table_callbacks[SELECT -6]`
  - **Removed mechanism.** replay of a plain SQLite literal read with a grid around the actual value
  - **Design.** 4.5: a connection argument is not JSON and is never replayed
  - **Still covered by.** `test_runtime_sql_boundaries.py::test_literal_integer_read_rejects_callbacks_before_any_extra_sql`

- `tests/intent_engine/test_runtime_sql_boundaries.py::test_plain_integer_literal_is_a_real_read_without_table_callbacks[SELECT +6]`
  - **Removed mechanism.** replay of a plain SQLite literal read with a grid around the actual value
  - **Design.** 4.5: a connection argument is not JSON and is never replayed
  - **Still covered by.** `test_runtime_sql_boundaries.py::test_literal_integer_read_rejects_callbacks_before_any_extra_sql`

- `tests/intent_engine/test_runtime_sql_boundaries.py::test_plain_integer_literal_is_a_real_read_without_table_callbacks[SELECT 0;]`
  - **Removed mechanism.** replay of a plain SQLite literal read with a grid around the actual value
  - **Design.** 4.5: a connection argument is not JSON and is never replayed
  - **Still covered by.** `test_runtime_sql_boundaries.py::test_literal_integer_read_rejects_callbacks_before_any_extra_sql`

- `tests/intent_engine/test_runtime_actual_neighbours.py::test_native_neighbour_type_gate_does_not_call_a_metaclass_equality_hook`
  - **Removed mechanism.** `runtime._neighbours`, the neighbour generator of the replay grid; it had no caller left and was deleted
  - **Design.** 4.5: `changed` uses only the recorded inputs; ±1 only for same-name copies
  - **Still covered by.** `test_runtime_actual_neighbours.py::test_opaque_numeric_subclass_runs_only_its_real_operator_and_is_not_recorded`

- `tests/intent_engine/test_session_brief.py::test_interrupted_last_attempt_remains_an_unfinished_item`
  - **Removed mechanism.** the brief's intent lines: each red or unfinished intent rule with its cited quote, and `last check exit N; task verification unfinished`
  - **Design.** 4.7 brief: at most 8 lines (baseline, rules.toml rules, known.toml entries, structure count, the reds the last run left)
  - **Still covered by.** `test_session_brief.py::test_red_overflow_is_counted_and_cached_green_is_not_claimed_current` (the last check's reds as one count)

- `tests/intent_engine/test_unverified_outcome.py::test_check_all_fails_a_grey_template_flow_quoting_the_owner_and_the_brief_lists_it` (renamed; its brief assertion removed)
  - **Removed mechanism.** the brief's line for an unfinished intent item with its cited owner quote
  - **Design.** 4.7 brief: rules.toml rules, not intent items
  - **Still covered by.** `test_unverified_outcome.py::test_check_all_fails_a_grey_flow_quoting_the_owner` (check --all keeps the red and the owner quote)

- `tests/intent_engine/test_vitest_adapter.py::test_copy_baseline_colour_uses_the_whole_name_not_the_first_witness` (renamed)
  - **Removed mechanism.** one colour for all inputs of a same-name group: a pair of copies that differed on any input at the baseline made every new difference of that pair `before`
  - **Design.** 4.5: each copy's baseline is compared on the same inputs, input by input
  - **Still covered by.** `test_vitest_adapter.py::test_copy_baseline_colour_is_judged_per_input_whatever_the_first_witness` (the colour still does not depend on the first witness), `test_vitest_adapter.py::test_an_old_copy_difference_on_one_input_does_not_colour_a_new_one_on_another`

- `tests/intent_engine/test_runtime_candidate.py::test_replay_rejects_actual_active_item`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_new_collected_child_is_legal_and_finished_child_gets_fresh_fixtures`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_child_cannot_borrow_active_ancestor_builtin_fixture`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_shared_fixture_cannot_borrow_builtin_exemption_by_name`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_replay_closes_an_unrelated_inactive_collector_with_native_teardown`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_collector_teardown_error_remains_unavailable_and_does_not_run_native_body`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_replay_does_not_reset_a_shared_collector_needed_by_the_pending_real_item`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_runtime_candidate.py::test_builtin_session_fixture_lifecycle_survives_path_replay_before_next_real_test`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_calibration_paths.py::test_protocol_exception_restores_private_scope_and_reporter_registration`
  - **Removed mechanism.** `Runtime.replay`, the in-session run of a collected test again, with its fixture and collector lifecycle checks
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_calibration_recorded_calls.py::test_calibrated_points_never_run_the_named_test_body_again` (a calibrated point is read from the named test's one recorded call)

- `tests/intent_engine/test_probe_observer_boundary.py::test_probe_is_private_while_existing_ordinary_frame_completes` (6 cases)
  - **Removed mechanism.** the private replay probe inside ordinary observers: its own trace scopes, its debugger and observer-failure handling
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_probe_observer_boundary.py::test_external_debugger_is_not_removed_by_the_probe_boundary` (a scenario is read from its ordinary run and installs no observer)

- `tests/intent_engine/test_probe_observer_boundary.py::test_explicit_user_capture_models_retains_its_probe_observations`
  - **Removed mechanism.** the private replay probe inside ordinary observers: its own trace scopes, its debugger and observer-failure handling
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_probe_observer_boundary.py::test_external_debugger_is_not_removed_by_the_probe_boundary` (a scenario is read from its ordinary run and installs no observer)

- `tests/intent_engine/test_owned_trace.py::test_scenario_keeps_both_capture_scopes_on_the_real_replaced_entry` (2 cases)
  - **Removed mechanism.** the private replay probe inside ordinary observers: its own trace scopes, its debugger and observer-failure handling
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_probe_observer_boundary.py::test_external_debugger_is_not_removed_by_the_probe_boundary` (a scenario is read from its ordinary run and installs no observer)

- `tests/intent_engine/test_owned_trace.py::test_external_debugger_is_not_replaced_or_reported_as_business_refusal`
  - **Removed mechanism.** the private replay probe inside ordinary observers: its own trace scopes, its debugger and observer-failure handling
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_probe_observer_boundary.py::test_external_debugger_is_not_removed_by_the_probe_boundary` (a scenario is read from its ordinary run and installs no observer)

- `tests/intent_engine/test_owned_trace.py::test_observer_callback_failure_is_unavailable_not_a_native_value_error`
  - **Removed mechanism.** the private replay probe inside ordinary observers: its own trace scopes, its debugger and observer-failure handling
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_probe_observer_boundary.py::test_external_debugger_is_not_removed_by_the_probe_boundary` (a scenario is read from its ordinary run and installs no observer)

- `tests/intent_engine/test_runtime_calibration.py::test_calibrated_syntax_uses_one_real_collected_session`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_liveness_source_inputs.py::test_real_probe_factory_is_observed_but_equal_unregistered_code_is_not`
  - **Removed mechanism.** a code mutant or probe observed by running the calibrated or scenario test again (`--deep` survival through a test)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_super_method_mutant_keeps_the_actual_anchor_code_identity` (a mutant installed after the ordinary run is never reported from the recorded outcome)

- `tests/intent_engine/test_composition.py::test_parent_uses_only_outcomes_but_its_home_runs_lower_code`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_composition.py::test_two_equal_outcomes_expose_an_upper_dependency_on_the_refusal_words`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_composition.py::test_uses_and_witness_follow_a_two_step_supersede`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_composition.py::test_same_lower_contract_does_not_cut_the_upper_dependency_recheck`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_composition.py::test_an_undeclared_detail_can_miss_locally_but_all_recheck_catches_it`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_engine.py::test_a_zero_argument_super_closure_is_mutable`
  - **Removed mechanism.** a code mutant or probe observed by running the calibrated or scenario test again (`--deep` survival through a test)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_super_method_mutant_keeps_the_actual_anchor_code_identity` (a mutant installed after the ordinary run is never reported from the recorded outcome)

- `tests/intent_engine/test_flow_hierarchy.py::test_unobserved_child_edge_stays_grey_at_parent`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_unverified_child_declarations_cannot_export_green`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_two_invocations_cannot_supply_each_others_missing_save`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_output_cannot_borrow_an_entry_from_a_completed_other_call`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_parent_dependency_record_tracks_separate_child_declaration`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_changed_child_source_cannot_reuse_old_green_events`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_rule_contract_cannot_prove_a_deleted_child_save`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_parent_exports_the_complete_registered_child_graph`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_child_state_proof_uses_actual_native_before_after`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_real_child_entry_shapes_are_proved_not_guessed`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_hierarchy.py::test_deleted_native_save_is_red_for_each_entry_shape`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_projected_lower_outcome_matches_its_verified_contract`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_the_projected_string_refusal_is_false_with_a_real_second_witness`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_wrong_actual_projection_is_red_instead_of_using_the_expected_bool`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_unrelated_or_incomplete_lower_outputs_cannot_borrow_a_verified_contract`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_duplicate_lower_relations_stay_ambiguous`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_projected_lower_keeps_actual_native_parameter_domain_validation`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_lower_projection.py::test_old_projection_relation_uses_the_legitimate_current_lower_owner`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_model.py::test_existing_engine_lower_models_verify_real_joint_contract`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_flow_model.py::test_joint_counterexample_cannot_hide_behind_passing_actual_scenario`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_guard_regressions.py::test_selecting_the_real_member_from_the_result_is_honest`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_guard_regressions.py::test_an_honest_date_builder_remains_accepted`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_guard_regressions.py::test_a_refusal_is_the_observed_result_even_after_return_true`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_guard_regressions.py::test_a_field_named_boolean_site_cannot_disappear_from_liveness`
  - **Removed mechanism.** a code mutant or probe observed by running the calibrated or scenario test again (`--deep` survival through a test)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_super_method_mutant_keeps_the_actual_anchor_code_identity` (a mutant installed after the ordinary run is never reported from the recorded outcome)

- `tests/intent_engine/test_guard_regressions.py::test_a_callable_name_is_not_a_rule_field`
  - **Removed mechanism.** a code mutant or probe observed by running the calibrated or scenario test again (`--deep` survival through a test)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_super_method_mutant_keeps_the_actual_anchor_code_identity` (a mutant installed after the ordinary run is never reported from the recorded outcome)

- `tests/intent_engine/test_joint_composition.py::test_independent_lower_outcomes_still_work_together`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_joint_composition.py::test_joint_counterexample_reaches_the_same_pytest_and_cli_rejection`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_joint_composition.py::test_joint_detail_choices_continue_through_nested_uses`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_joint_composition.py::test_joint_detail_dependency_is_a_real_contract_failure`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_joint_composition.py::test_the_third_verified_input_is_not_discarded`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_scenario_binding_bridge.py::test_real_scenario_preserves_every_joint_witness`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_scenario_enum_joint.py::test_the_third_native_enum_scenario_witness_is_not_discarded`
  - **Removed mechanism.** a scenario rule evaluated at inputs its test did not run with, by running the scenario test again with other fixture values (rows, cells, joint witnesses and lower contracts through it)
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_scenario_execution.py::test_scenario_gets_actual_production_result_not_test_none_or_predicate` (the recorded input is observed; another input is not compared, with why)

- `tests/intent_engine/test_controlled_stop_reporting.py::test_requested_inputs_run_sealed_at_the_real_call_without_a_nested_session`
  - **Removed mechanism.** calibration points ending the named test's replay at the replaced call (`_Stop`); the test accepted the extra runs
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_controlled_stop_reporting.py::test_requested_inputs_run_sealed_from_the_recorded_call_without_running_the_test_again`

- `tests/intent_engine/test_controlled_stop_reporting.py::test_real_body_failure_keeps_original_source_and_message_for_each_traceback_style`
  - **Removed mechanism.** the replay's own failure report for each traceback style
  - **Design.** 4.5: record real calls, never re-run a test; 8: no protection for side-effect reruns
  - **Still covered by.** `test_controlled_stop_reporting.py::test_real_body_failure_is_red_with_the_original_exception_and_no_second_run`

- `tests/intent_engine/test_runtime_candidate.py::test_module_literal_container_of_another_module_is_not_compared_or_swapped` (renamed)
  - **Removed mechanism.** the sealed environment refusing every constant a function imports from a project module; a literal one is now read from that module's source
  - **Design.** 4.5 sealed environment; stage-2 decision on project constants
  - **Still covered by.** `test_runtime_candidate.py::test_module_literal_container_of_another_module_is_read_from_source_only_when_immutable`

- `tests/intent_engine/test_runtime_candidate.py::test_imported_fixture_global_override_is_not_compared_and_stays_the_fixture_value` (renamed)
  - **Removed mechanism.** the sealed environment refusing every constant a function imports from a project module; a literal one is now read from that module's source
  - **Design.** 4.5 sealed environment; stage-2 decision on project constants
  - **Still covered by.** `test_runtime_candidate.py::test_imported_fixture_global_override_is_compared_on_the_source_constants_not_the_fixture_value`

- `tests/intent_engine/test_agreement_spellings.py::test_old_spellings_keep_their_bindings_and_warn_on_every_warm_index_read` (renamed)
  - **Removed mechanism.** a deprecation notice printed again on every read of the index in one process
  - **Design.** 3.4 (one `deprecated` line when a feature is used); stage 3: once per feature per process, every use kept for `show --last`
  - **Still covered by.** `test_agreement_spellings.py::test_old_spellings_are_red_at_their_line_with_their_rewrite_on_every_index_read` (5.0 removed the notice with the spellings it announced)

- `tests/intent_engine/test_static_check.py::test_the_overflow_of_a_pytest_session_against_flowguard_base_keeps_that_base_as_base` (renamed)
  - **Removed mechanism.** the `lead: plus N entries: python -m flowguard check --static --base X --leads` overflow line of a pytest session (label-spelling leads are 5.0-deprecated and get no line; the block's overflow is `+N more: python -m flowguard show --last`)
  - **Design.** 4.7 budgets, 3.4, D6, D14
  - **Still covered by.** `test_static_check.py::test_a_pytest_session_against_flowguard_base_names_that_base`, `test_signals.py::test_the_compact_guard_keeps_one_line_per_kind_and_the_headline_counts_every_finding`

- `tests/intent_engine/test_signals.py::test_path_changes_use_named_order_and_quiet_runs_print_nothing` (renamed)
  - **Removed mechanism.** the `path` line of a test whose observed event path changed (a report's `paths`, empty in every run since stage 2 removed the event replay)
  - **Design.** 4.5 (no old-code rerun), 4.7 (the nine kinds)
  - **Still covered by.** `test_round20_samples.py::test_without_a_change_the_run_is_quiet` (the rest of it: a quiet run prints no line besides its first; the test of the comparison view that covered it until 4.3 went with the compare command in 5.0)

- `tests/intent_engine/test_signals.py::test_an_explicit_comparison_lists_changes_first_and_counts_unchanged_points_apart` (renamed)
  - **Removed mechanism.** the `compared:` lines and `compared: plus N unchanged items` of the old session view (`signals._session`)
  - **Design.** 4.7: an unchanged point is no line, `show --last` lists it
  - **Still covered by.** `test_signals.py::test_an_explicit_comparison_prints_its_changes_and_keeps_the_points_it_found_unchanged_for_show_last`, `test_last_run.py::test_show_last_prints_every_line_and_the_catalog_queries_read_the_catalog_and_leave_every_other_show_alone`

- `tests/intent_engine/test_signals.py::test_one_unverified_point_is_said_once`
  - **Removed mechanism.** the `unverified N items (not passed)` count line and its `unverified:` detail lines (`signals._session`)
  - **Design.** 4.7: one `not compared` line, its reasons in `show --last`
  - **Still covered by.** `test_signals.py::test_the_not_compared_line_names_up_to_three_items_and_the_most_common_reasons`

- `tests/intent_engine/test_signals.py::test_the_unverified_overflow_counts_lines_and_names_every_point_it_leaves_out`
  - **Removed mechanism.** the `unverified: plus N entries (names)` overflow of the old session view
  - **Design.** 4.7: one `not compared` line within the budget; `show --last` lists every item with its reasons
  - **Still covered by.** `test_signals.py::test_the_not_compared_line_names_up_to_three_items_and_the_most_common_reasons`, `test_last_run.py::test_show_last_prints_every_line_and_the_catalog_queries_read_the_catalog_and_leave_every_other_show_alone`

- `tests/intent_engine/test_signals.py::test_old_and_current_source_delimiters_keep_the_same_original_quote`
  - **Removed mechanism.** red report strings `RULE source: quote` / `RULE 出处：quote` read back by the old session view (`signals._red_entry`)
  - **Design.** 4.7: a rule's red line, the owner's words in its detail
  - **Still covered by.** `test_partial_scenario_signals.py::test_unchanged_partial_scenario_violation_reports_rule_and_original_quote`, `test_signals.py::test_a_rule_red_spells_both_results_and_its_step_names_the_copy_that_disagrees_in_a_sentence`

- `tests/intent_engine/test_unverified_outcome.py::test_the_session_report_names_an_unverified_item_and_its_reason_with_an_ascii_colon` (renamed)
  - **Removed mechanism.** the session report's `unverified` strings (`NAME: reason`), which only the old session view read
  - **Design.** 4.7: the item's `not compared` line
  - **Still covered by.** `test_unverified_outcome.py::test_the_session_names_an_unverified_item_and_its_reason_with_an_ascii_colon`

- `tests/intent_engine/test_label_tables.py::test_label_tables_that_disagree_are_listed_and_a_lead_when_this_change_edits_one` (renamed)
  - **Removed mechanism.** the `--all` structure listing (`health.section`) and a structure lead for a change (`Findings.leads`)
  - **Design.** 4.7, D1, D15: a finding new where this change made it (impact), one line per problem with `--all`
  - **Still covered by.** `test_label_tables.py::test_label_tables_that_disagree_are_findings_new_when_this_change_edits_one`

- `tests/intent_engine/test_static_check.py::test_a_structure_problem_the_owner_decided_gets_no_lead_when_a_change_adds_it` (renamed)
  - **Removed mechanism.** the structure lead a change got (`Findings.leads`)
  - **Design.** 4.7, D1: the change's impact line; a decided problem gets none and is counted
  - **Still covered by.** `test_static_check.py::test_a_structure_problem_the_owner_decided_gets_no_line_when_a_change_adds_it`

- `tests/intent_engine/test_static_classification.py::test_the_all_listing_counts_and_lists_only_the_findings_it_shows` (renamed)
  - **Removed mechanism.** the `--all` structure listing and its header count (`health.section`)
  - **Design.** D15: `--all` lists one line per problem; the brief's count (`health.summary`) is what remains of the header
  - **Still covered by.** `test_static_classification.py::test_the_structure_count_leaves_out_the_findings_only_the_lines_report`

- `tests/intent_engine/test_owner_copies.py::test_reusing_static_findings_returns_its_issues_reds_and_leads_without_mutating_it` (renamed)
  - **Removed mechanism.** the legacy `Findings.red`, `Findings.leads` and `Findings.section` strings
  - **Design.** 4.7: findings and lines only
  - **Still covered by.** `test_owner_copies.py::test_reusing_static_findings_returns_its_findings_and_lines_without_mutating_it`

- `tests/intent_engine/test_signals.py::test_every_stdout_line_of_a_pytest_block_has_one_of_the_shapes` (renamed)
  - **Removed mechanism.** none: the shape property over a pytest run alone, now over pytest, check and check --static of one change
  - **Design.** 4.7, stage-3 checklist (block shape)
  - **Still covered by.** `test_signals.py::test_every_block_line_has_one_shape_and_each_entry_point_counts_a_situation_alike`, `test_signals.py::test_a_vitest_block_has_the_shapes_and_counts_the_map_checks_as_check_and_check_static_do`
