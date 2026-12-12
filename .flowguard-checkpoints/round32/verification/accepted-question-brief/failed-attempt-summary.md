# Interrupted exact-tree check

The first check used tree f52ca8449e7319974c8360db4a5bcd82abf00ed0. The environment transition stopped its acceptance wrapper and reaper, but the native check completed as an orphan. This attempt did not produce an acceptance receipt. Its retained native output reported 4100 passed and one failed.

The failure was `test_rule_sites.py::test_site_added_is_recorded`. Its test fixture rejected the `contents` keyword already passed by the catalog reader. The final candidate forwards this keyword and uses the same rule bytes for the test fixture's sites. The original assertions and production tree are identical. The previously failing test passed on the revised candidate and the fixture change was reviewed independently.
