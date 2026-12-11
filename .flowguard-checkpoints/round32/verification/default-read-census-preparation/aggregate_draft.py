"""Draft gate math only. This file does not discover or read any project occurrence."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json

LIMIT = 100
SAMPLE = 30
TARGET = 15
PROTOCOL = "P10|required-reads|sample-v1"
PROJECTS = ("PT", "PEMEL")
STATES = ("required-bound", "outside-required-scope", "unproven")
JUDGMENTS = ("masks-missing", "benign", "uncertain")


@dataclass(frozen=True)
class Occurrence:
    project: str
    location: str
    binding: str


def rank(occurrence):
    """Stable order for one frozen, predeclared pool. Locations stay in the private evidence."""
    key = (PROTOCOL, occurrence.project, occurrence.location)
    encoded = json.dumps(key, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256(encoded).digest(), occurrence.project, occurrence.location


def select(rows):
    identities = {(row.project, row.location) for row in rows}
    if len(identities) != len(rows) or any(row.project not in PROJECTS or row.binding not in STATES for row in rows):
        raise ValueError("classify one row per occurrence and use the preregistered project and binding labels")
    return sorted((row for row in rows if row.binding == "required-bound"), key=rank)[:SAMPLE]


def aggregate(rows, labels, *, complete_census):
    """Return counts and status only. Never return paths, sources, per-read labels or sample IDs."""
    sample = select(rows)
    sampled = Counter(labels.get((row.project, row.location), "not-reviewed") for row in sample)
    if set(sampled).difference((*JUDGMENTS, "not-reviewed")):
        raise ValueError("unknown reviewer label")
    projects = {project: {state: 0 for state in STATES} for project in PROJECTS}
    for row in rows:
        projects[row.project][row.binding] += 1
    eligible = sum(counts["required-bound"] for counts in projects.values())
    if eligible > LIMIT:
        verdict = "over-volume-limit"
    elif not complete_census or len(sample) != SAMPLE or sampled["not-reviewed"]:
        verdict = "incomplete-evidence"
    elif sampled["masks-missing"] < TARGET:
        verdict = "below-precision-floor"
    else:
        verdict = "passes-measurement-gate"
    return {
        "counts_by_project": projects,
        "required_bound_total": eligible,
        "sample_size": len(sample),
        "sample_judgments": {label: sampled[label] for label in (*JUDGMENTS, "not-reviewed")},
        "complete_census": bool(complete_census),
        "gate_decision": verdict,
    }


def controls():
    rows = [Occurrence(PROJECTS[index % 2], f"synthetic:{index}", "required-bound") for index in range(101)]
    first = rows[:100]
    sample = select(first)
    assert sample == select(list(reversed(first)))

    def labels_with(positive):
        return {(row.project, row.location): "masks-missing" if index < positive else "uncertain"
                for index, row in enumerate(sample)}

    assert aggregate(first, labels_with(15), complete_census=True)["gate_decision"] == "passes-measurement-gate"
    assert aggregate(first, labels_with(14), complete_census=True)["gate_decision"] == "below-precision-floor"
    assert aggregate(rows, {}, complete_census=True)["gate_decision"] == "over-volume-limit"
    assert aggregate(rows[:29], {}, complete_census=True)["gate_decision"] == "incomplete-evidence"
    assert aggregate(first, labels_with(15), complete_census=False)["gate_decision"] == "incomplete-evidence"
    print(json.dumps({"kind": "synthetic-gate-math", "edge_controls_passed": 6, "actual_census_performed": False}))


if __name__ == "__main__":
    controls()
