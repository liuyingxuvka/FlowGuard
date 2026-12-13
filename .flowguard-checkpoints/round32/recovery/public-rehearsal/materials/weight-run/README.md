# Comparing clean and edited public samples

This rehearsal uses two fixed checkouts of FlowGuard, not a frozen candidate.
Run the install helper from the external working directory with env.sh and tools/reap-processes.py.
The proof directory is the unchanged verification export. No product code or private project is required beyond the public FlowGuard checkouts.

    bash audit/weight-run/install sample7 v7.0.0
    bash audit/weight-run/install sampleD b1435b68
    python -I -B audit/weight-run/measure_public.py sample7 capture
    python -I -B audit/weight-run/measure_public.py sampleD capture
    cd audit/weight-run
    python -I -B pair_public.py sample7/capture sampleD/capture
    python -I -B demo_scope.py
    python -I -B demo_discovery.py

The exact demo baseline and checkout snapshots are in separate roots. The sample arms agree on the
interpreter, ordinary pytest dependencies and the input digests. The off switch is explicit in the native section.
For line extraction the block starts at its own versioned heading. Earlier native failures are not extra end-block lines.
All file growth includes actual blank lines inserted. The two script probes temporarily remove the three test path
selectors, leaving the checked inputs alone. The first intentionally retains the old script expectations. The second
asserts that full discovery also runs the guard's sentinel and that a failed test belongs to that sentinel.
The latter reports whole-script exit separately from test exit. Both are provisional design checks.
The final run must use the actual committed demo and its independent contract tests, including the four fee cases.
