"""Compare private decoded receipts. Return or raise with anonymous counts only."""
from collections import Counter, defaultdict
if not __debug__:raise RuntimeError('Refusing unchecked evidence')
from pathlib import Path

PLUGIN = "flowguard.intent.plugin"
PHASES = ("setup", "call", "teardown")
PASS = tuple((phase, "passed") for phase in PHASES)
STATES = ("failed", "strict_xpass", "xpass", "xfail", "skipped", "passed")


def _inspect(r, enabled):
    if any(type(r[k]) is not int for k in ("exit", "errors", "deselected", "collected")):
        raise ValueError
    if type(r["last"]["plugins"]) is not int or not r["collectors"]:
        raise ValueError
    roots = r["roots"].copy()
    fg = roots.pop("flowguard")
    source = bool(roots) and bool(fg) == enabled and r["bad_source"] is False
    for stage in ("start", "end", "last"):
        snap = r[stage]
        live = snap["live"].copy()
        source &= snap["plugins"] == int(enabled)
        if enabled:
            source &= live.pop("flowguard", None) == str(Path(fg) / "__init__.py")
            source &= live.pop(PLUGIN, None) == str(Path(fg) / "intent/plugin.py")
        source &= all(p in roots and loc == str(Path(roots[p]) / "__init__.py")
                      for p, loc in live.items())
        source &= bool(live) or stage == "start"

    counts = Counter(exit=r["exit"], source_errors=int(not source), errors=r["errors"],
                     plugins=r["last"]["plugins"], collected=r["collected"],
                     deselected=r["deselected"], incomplete=0)
    groups = {"project": {}, "self": {}, "auto": {}, "collect": Counter()}
    for node, state in r["collectors"]:
        if state not in ("passed", "skipped", "failed"):
            raise ValueError
        if state != "passed":
            groups["collect"][node, state] += 1
    for state in ("failed", "skipped"):
        counts["collection_" + state] = sum(n for (_, s), n in groups["collect"].items() if s == state)

    logs = defaultdict(list)
    for node, phase, state in r["reports"]:
        logs[node].append((phase, state))
    for kind, node in r["selected"]:
        log = tuple(logs.pop(node, ()))
        groups[kind][node] = log
        expected = PHASES if log and log[0][1] == "passed" else ("setup", "teardown")
        if tuple(p for p, _ in log) != expected or any(s not in STATES for _, s in log):
            counts["incomplete"] += 1
        outcome = next((s for s in STATES if any(v == s for _, v in log)), "missing")
        counts[kind + "_" + outcome] += 1
    counts["incomplete"] += len(logs) + abs(len(r["selected"]) - r["collected"])
    raw = Counter(n for k, n in r["raw"] if k == "project")
    selected = Counter(n for k, n in r["selected"] if k == "project")
    counts["dropped"] = sum((raw - selected).values())
    counts["incomplete"] += sum((selected - raw).values())
    for k in ("project", "self", "auto"):
        counts[k] = len(groups[k])
        for s in STATES:
            counts[k + "_" + s] += 0
    checks = list(groups["auto"].values()) + list(groups["self"].values())
    if enabled:
        intent_ok = (set(groups['self'])=={'tests/test_flowguard_intent.py::test_flowguard_intent'}
                     and all(log == PASS for log in checks))
    else:
        intent_ok = not groups["auto"] and all(
            log == PASS or any(state == "skipped" for _, state in log) for log in checks
        )
    failed = sum(counts[k + "_" + s] for k in ("project", "self", "auto")
                 for s in ("failed", "strict_xpass"))
    counts["failed"] = failed + counts["collection_failed"]
    counts["invalid"] = int(not (r["finished"] is True and counts["project"] and intent_ok and source)
                            or any(counts[k] for k in ("exit", "errors", "incomplete", "deselected",
                                                       "dropped", "failed")))
    return counts, groups, set(roots), fg


def compare(bare, reference, candidate):
    counts, all_groups, packages, origins = {}, {}, [], []
    try:
        for name, receipt in (("bare", bare), ("reference", reference), ("candidate", candidate)):
            stats, groups, roots, fg = _inspect(receipt, name != "bare")
            counts.update({name + "_" + key: value for key, value in stats.items()})
            all_groups[name] = groups
            packages.append(roots)
            origins.append(fg)
        counts["source_mismatch"] = int(not (packages[0] == packages[1] == packages[2])
                                       or origins[1] == origins[2])
        invalid = counts["source_mismatch"] + sum(counts[g + "_invalid"] for g in all_groups)
        for a, b in (("bare", "reference"), ("bare", "candidate"), ("reference", "candidate")):
            for kind in all_groups[a]:
                x, y = all_groups[a][kind], all_groups[b][kind]
                diff = sum(x.get(n) != y.get(n) for n in x.keys() | y.keys())
                counts[f"{a}_{b}_{kind}_diff"] = diff
                if a != "bare" or kind in ("project", "collect"):
                    invalid += diff
    except Exception:
        counts["invalid_receipt"] = 1
        raise ValueError(counts) from None
    if invalid:
        raise ValueError(counts)
    return counts
