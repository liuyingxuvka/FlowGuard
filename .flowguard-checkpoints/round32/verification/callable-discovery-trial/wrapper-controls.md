Synthetic trial against 060fdf8eb98a7fc686d9a215e33d35340cf193a6. Apply wrapped-02.patch to that commit in an independent, disposable checkout. Not signed off.

Three initial controls failed to see an already loaded wrapper or the true number of calls. Expanded counterexamples found dynamic class access and a missing reference held only by a closure. The focused follow-up exercised nine tests with no failures. A full independent review and regression validation are still required.
