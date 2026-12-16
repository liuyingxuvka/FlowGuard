"""Offline trial only. Read current observations; links are navigation, never coverage."""
from flowguard.intent.signals import _pytest_item

def hint_for_link(run, tests, rule, selector):
    if not any(line.get("rule_site") and line["name"] == rule for line in run["lines"]):
        return "unrelated"
    if (run["run"] != "pytest" or run.get("started") or not tests or not tests["selection_known"]
            or tests["collection_errors"] or run["pytest"]["exit"] not in (0, 1)):
        return "unknown"
    exact = tests["items"].get(selector)
    if exact is None:
        if any(key.startswith(selector + "[") for key in tests["items"]):
            return "check-cases"
        return "no-receipt"
    selected, ran, failed, skipped, xfailed, reported, own = _pytest_item(exact)
    if exact["selected"] is False and not reported:
        return "no-receipt"
    if failed:
        return "test-failed"
    if own or skipped or xfailed or not selected or ran != selected or reported != selected:
        return "unknown"
    return "ran"

