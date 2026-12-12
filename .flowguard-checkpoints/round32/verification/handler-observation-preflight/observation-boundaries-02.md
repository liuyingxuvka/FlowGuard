Trial against 52a61e7731d3c5a06b4280426178a64cd472fb7d. Apply handler-review-02.patch alone. This is a recovery copy and has no acceptance status.

- CPython 3.12 failed both the exceptional cleanup and temporary source controls with the first draft. The corrected run of test_shared_observer.py and test_observation_cost.py passed 23 tests.
- CPython 3.13 reproduced 4 further defects before the second correction. A replaced observer or a test with no reports could look like zero hits. The same was true when every user test was skipped. Formatting constants during observation could raise on a valid large literal.
- Revision 02 includes the new controls and corrections. Targeted checks and independent review remain necessary.
