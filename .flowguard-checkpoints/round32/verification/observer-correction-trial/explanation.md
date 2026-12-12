Provisional observer correction, independent review passed. Keep outside the signed-off sequence until batch D. Replay the patch on the accepted predecessor and repeat affected tests, ledger and repository verification together with handler observation.

Two independent hazards surfaced when tracing the repository's own unverified observations.

1. The negative control test_new_foreign_trace_is_retained_and_marks_the_ordinary_scope_unknown deliberately changes the global tracer. Alone, the surrounding contracts have 20 unverified items. Running that extra test before or after them raises the count to 24. Run its full assertions in a child interpreter. In either order there are 20 unverified items, and a failing child is still a failure.
2. Reusing the last of the 20 opaque input slots inserts one extra internal frame. Before the trial the 21st and 22nd calls identified the tool itself as caller. Register just that forwarding code with the usual observer. The direct call passes in all 22 cases and the genuine helper remains unverified in all 22. Both still use 20 slots and return 7 for every call.

Base subset: python -m pytest -q tests/test_anchor_self_rules.py tests/test_request_byte_anchors.py tests/intent_engine/test_flow_lower_projection.py tests/test_sentinel_anchor_case.py tests/intent
Order controls add only tests/intent_engine/test_probe_observer_boundary.py::test_new_foreign_trace_is_retained_and_marks_the_ordinary_scope_unknown at the start or immediately before tests/intent. Combined = isolated negative control plus registered internal frame.
Final expanded subset: python -m pytest -q tests/intent_engine/test_{probe_observer_boundary,shared_observer,sealed_runtime}.py tests/test_anchor_self_rules.py tests/test_request_byte_anchors.py tests/intent_engine/test_flow_lower_projection.py tests/test_sentinel_anchor_case.py tests/intent
The two outside environments (Python 3.11 and Python 3.12) each reported 265 passed, 18 unverified. The remaining items are 16 separate comparisons at eight sites and two archive workflows with incomplete error-path evidence. No evidence was fabricated to clear these.
