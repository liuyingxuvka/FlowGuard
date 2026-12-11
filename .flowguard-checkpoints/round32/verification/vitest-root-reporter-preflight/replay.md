# Synthetic Vitest reporter verification

The two disposable projects use Vitest 4.1.11 and Node 24. The fixture installs the reporter through the resolved reporter configuration during `configureVitest`. One selected test and one unmatched filename both dispatch one root terminal event and preserve the native JSON output. The unmatched filename skips global setup and teardown. Both native exits and event counts are in `receipts.json`.

Extract the archive into a disposable directory. Make the existing pinned Vitest installation visible under `fixture/node_modules`, create a sibling `tmp` directory, and run `python -I probe.py` from the extraction root. The probe recreates the event receipts. The direct insertion and internal observer in the fixture are comparisons used to verify the declared hook route.
