"""Offline weight comparison. Reads only the supplied evidence and preparation files."""
import argparse
from hashlib import sha256
import importlib.util
from pathlib import Path
import re
import sys

PROOF = Path(__file__).resolve().parents[2] / "proof"
STATIC = ("AGENTS.md", ".agents/skills/flowguard/SKILL.md",
          ".agents/skills/flowguard/reference.md", "pyproject.toml")


def load(file):
    spec = importlib.util.spec_from_file_location(file.stem, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def preparation(static, dynamic, candidate, plan, decl_root):
    """Bind the static files and the old reference block to the same declaration."""
    hashes = plan["static_sha256"]
    for name in STATIC:
        dynamic.need((candidate / name).resolve().is_relative_to(candidate),
                     f"static file outside snapshot {name}")
        data = static.text_file(candidate, name)
        dynamic.need(sha256(data).hexdigest() == dynamic.hexdigest(hashes[name], 64),
                     f"frozen bytes disagree with declaration for {name}")
    return {
        "reference": static.block(dynamic.raw(decl_root, plan["reference_agents"]), ""),
        "candidate": static.block(static.text_file(candidate, "AGENTS.md"), ""),
    }


def check_init(static, dynamic, root, arm, expected, disposable):
    """Supplement the existing GW4 comparator with the complete file set and GW2 bytes."""
    run = arm["runs"]["init"]
    before, after = dynamic.snapshot(root, run["checkout"])

    def read_agents(key, image):
        capture = dynamic.raw(root, run[key])
        entry = image["AGENTS.md"]
        dynamic.need(entry["kind"] == "file" and entry["bytes"] == len(capture)
                     and entry["sha256"] == sha256(capture).hexdigest(),
                     f"{key} contradicts checkout snapshot")
        return capture

    read_agents("agents_before", before)
    block = static.block(read_agents("agents_after", after), "")
    if "agents_block" in run:
        dynamic.need(dynamic.raw(root, run["agents_block"]) == block,
                     "separate block contradicts generated AGENTS.md")
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    ignored = {path for path, kind in disposable.items()
               if path not in before and after.get(path, {}).get("kind") == kind}
    setup = changed - ignored
    complete = setup == dynamic.SETUP and all(
        after.get(path, {}).get("kind") == "file" for path in dynamic.SETUP
    )
    return block == expected, complete, len(block), len(block.splitlines()), len(ignored)


def supplemental(static, dynamic, root, plan, evidence, expected):
    # The recorded 7.0 measurement for this public fixture has six disposable entries.
    # The existing comparator still requires matching reference and declared additions.
    baseline = dynamic.unpack((PROOF / "first-use-reference" / "measurements.json").read_bytes())["init"]
    known = {p: "directory" for p in baseline["added_directories"]}
    known.update({p: "file" for p in baseline["added_cache_files"]})
    disposable = plan["runs"]["init"]["disposable_additions"]
    dynamic.need(disposable.items() <= known.items(),
                 "declared disposable paths exceed observed 7.0 fixture")
    rows = {}
    for role in ("reference", "candidate"):
        arm = evidence["arms"][role]
        for key in ("workflow", "cli", "forms"):
            inventory = dynamic.unpack(dynamic.raw(root, arm[key]))
            # Do not accept a draft explicitly contradicting the enclosing review.
            dynamic.need(inventory.get("reviewed_complete", True) is True,
                         f"{role} {key} inventory explicitly unreviewed")
        rows[role] = check_init(static, dynamic, root, arm, expected[role], disposable)
    for role, (same, setup, size, lines, ignored) in rows.items():
        print("GW2/generated", role, "MATCH" if same else "MISMATCH", size, "B", lines, "lines")
        print("GW4/setup", role, "MATCH" if setup else "MISMATCH", ignored, "disposable entries")
    dynamic.need(all(rows["reference"][:2]), "reference initialization cannot establish a baseline")
    return int(not all(rows["candidate"][:2]))


def combine(*codes):
    if any(code not in (0, 1) for code in codes):
        return 2
    return int(any(codes))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("declaration", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args(argv)
    try:
        static = load(PROOF / "release-gates" / "static_preflight.py")
        dynamic = load(PROOF / "gate-preflight" / "dynamic-preflight.py")
        candidate = args.candidate.resolve(strict=True)
        declaration = args.declaration.resolve(strict=True)
        evidence = args.evidence.resolve(strict=True)
        raw_plan, raw_record = declaration.read_bytes(), evidence.read_bytes()
        plan, record = dynamic.unpack(raw_plan), dynamic.unpack(raw_record)
        expected = preparation(static, dynamic, candidate, plan, declaration.parent)
        static_status = static.main(["static_preflight.py", str(candidate)])
        dynamic_status = dynamic.main([str(declaration), str(evidence)])
        if combine(static_status, dynamic_status) == 2:
            return 2
        extra = supplemental(static, dynamic, evidence.parent, plan, record, expected)
        dynamic.need(declaration.read_bytes() == raw_plan and evidence.read_bytes() == raw_record,
                     "declaration or evidence changed during comparison")
        status = combine(static_status, dynamic_status, extra)
    except (OSError, ImportError, KeyError, TypeError, ValueError, AttributeError,
            IndexError, RuntimeError, OverflowError, re.error) as exc:
        print(f"Missing or inconsistent input ({type(exc).__name__}) {exc}", file=sys.stderr)
        return 2
    print("GW1–GW11", "FAIL" if status else "PASS", "(GW12 report only)")
    return status


if __name__ == "__main__":
    sys.exit(main())
