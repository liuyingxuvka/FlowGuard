# Upgrade to FlowGuard 8.0

## Replace a Python states declaration

Look for imports or calls of `states()` in the project's intent files. Older declarations such as
`states('orders:Order.status', ['open', 'returned'], source=...)` now report
`states() was removed in 8.0 -> write an ordinary test, or a rule with rows`.

Use the existing project tests to exercise the writers that change the field, and assert their results. For
example, if `Order.open()` and `Order.return_item()` are the project's two writers, call both in tests and
assert the status each one writes. Use a rule with rows when the project already checks the underlying decision
at a recorded agreement. Keep the original source with that decision. The source comment
`# flowguard: states Order.status = open | returned` remains available for statically readable writes.
