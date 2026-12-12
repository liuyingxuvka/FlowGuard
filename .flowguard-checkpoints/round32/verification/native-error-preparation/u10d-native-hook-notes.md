# Native pytest internal-error boundary for U10d

Four off-tree native controls exercised a package-origin and project-origin exception each during collection and during session start. Every native run exited 3, retained its INTERNALERROR, and delivered the real exception to pytest_internalerror. Collection-time problems then dispatched pytest_sessionfinish. Session-start problems happened before that later hook could run.

The on-screen report for the early-start path therefore cannot depend on sessionfinish. Use the existing report ownership and avoid duplicate printing or saving in the later path. The two exception origins remain distinct. No data in this prep says any actual product code changed or a new report is already functional.
