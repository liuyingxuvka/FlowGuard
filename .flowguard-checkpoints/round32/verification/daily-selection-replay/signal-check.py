"""Replay a selection notice beside missing evidence. No product edits or tests run by this script."""
import json
from dataclasses import replace
from pathlib import Path

from flowguard.intent import signals as s

case = Path(__file__).with_name("summary-input.json")
lines = [s.Line(**record) for record in json.loads(case.read_text())]
cells, rows, selected = lines
assert selected.name == s.TEST_SELECTION_ALL
fee = s.not_compared("same INVOICE_TOTAL", ["no shared test input"], needs_review=True)
rebate = s.not_compared("same DISCOUNT", ["no shared test input"], needs_review=True)
unfinished = s.unfinished_copy_comparison("same TAX", ["no project input"], "run the invoice tests")
other = s.not_compared("filtered plan", ["plan unavailable"], scope=True)


def trial(lines):
    daily = s.render_block(lines, title="").strip()
    changed = [replace(item, text="selected full test scope", step="")
               if item.name == s.TEST_SELECTION_ALL and len(lines) > 1 else item for item in lines]
    proposed = s.render_block(changed, title="").strip()
    return dict(current=daily, prototype=proposed)


output = {}
for name, group in dict(previous=[cells, rows, selected], only_scope=[selected], only_fee=[fee],
                        scope_fee=[selected, fee], reverse=[fee, selected], other_scope=[other, fee],
                        combined=[selected, fee, rebate, unfinished]).items():
    output[name] = trial(group)
for name in ("only_scope", "only_fee", "other_scope"):
    assert output[name]["current"] == output[name]["prototype"]
assert output["scope_fee"] == output["reverse"]
assert all(x not in output["previous"]["current"] and x in output["previous"]["prototype"]
           for x in [cells.text, rows.text])
assert "run their tests" in output["scope_fee"]["prototype"]
assert all(name in output["combined"]["prototype"] for name in ["INVOICE_TOTAL", "DISCOUNT", "TAX"])
print(json.dumps(output, indent=2))
