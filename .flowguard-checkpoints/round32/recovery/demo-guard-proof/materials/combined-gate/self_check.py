"""Synthetic controls for the supplement and exit codes. No full comparison."""
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory


def controls(root):
    spec = importlib.util.spec_from_file_location("gate", Path(__file__).with_name("compare_gates.py"))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    static = gate.load(gate.PROOF / "release-gates" / "static_preflight.py")
    dynamic = gate.load(gate.PROOF / "gate-preflight" / "dynamic-preflight.py")

    def digest(data):
        return {"kind": "file", "bytes": len(data), "sha256": sha256(data).hexdigest()}

    def artifact(path, value):
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        (root / path).write_bytes(data)
        return {"path": path, "sha256": digest(data)["sha256"]}

    def unchanged(name):
        image = {"HEAD": digest(b"fixture")}
        return artifact(name, {"before": image, "after": image})

    a = b"# Heading\n"
    b = b"<!-- flowguard:start -->\ntest\n<!-- flowguard:end -->\n"
    before = {"AGENTS.md": digest(a), "pyproject.toml": digest(b"initial")}
    after = {p: digest(b"written") for p in dynamic.SETUP}
    after["AGENTS.md"] = digest(a + b)
    run = dict(agents_before=artifact("before", a), agents_after=artifact("after", a + b),
               git=unchanged("git"), outside=unchanged("outside"),
               raw_output=artifact("stdout", b"initialized"), exit=0)
    fixture = {"before": before, "after": after}
    old = dict(run, checkout=artifact("old", fixture))
    new = dict(run, checkout=artifact("new", fixture))
    inventory = artifact("review", {"reviewed_complete": True})

    def arm(init):
        return dict(runs={"init": init}, workflow=inventory, cli=inventory, forms=inventory)

    record = {"arms": {"reference": arm(old), "candidate": arm(new)}}
    plan = {"runs": {"init": {"disposable_additions": {}}}}
    expected = {"reference": b, "candidate": b}

    def supplement():
        with redirect_stdout(StringIO()):
            return gate.supplemental(static, dynamic, root, plan, record, expected)

    assert supplement() == 0
    del after["conftest.py"]
    new["checkout"] = artifact("new", fixture)
    assert dynamic.compare_init(root, plan, old, new)[0] and supplement() == 1
    print("candidate missing one setup file -> 1")
    after["conftest.py"] = digest(b"written")
    after["CLAUDE.md"] = digest(b"extra")
    new["checkout"] = artifact("new", fixture)
    assert supplement() == 1
    print("candidate extra vendor file -> 1")
    del after["CLAUDE.md"]
    new["checkout"] = artifact("new", fixture)
    expected["candidate"] = b.replace(b"test", b"else")
    assert supplement() == 1
    print("candidate generated block differs -> 1")
    expected["candidate"] = b
    expected["reference"] = b.replace(b"test", b"else")
    try:
        supplement()
    except ValueError as exc:
        assert "reference initialization" in str(exc)
    else:
        raise AssertionError("accepted invalid reference block")
    print("reference block mismatch rejected")
    expected["reference"] = b
    new["agents_after"] = artifact("changed", a + b.replace(b"test", b"else"))
    try:
        supplement()
    except ValueError as exc:
        assert "contradicts checkout snapshot" in str(exc)
    else:
        raise AssertionError("accepted capture contradicting snapshot")
    print("capture and snapshot mismatch rejected")
    artifact("declaration.json", plan)
    artifact("evidence.json", record)
    with redirect_stderr(StringIO()) as error:
        assert gate.main([str(root), str(root / "declaration.json"), str(root / "evidence.json")]) == 2
        assert "static_sha256" in error.getvalue()
    print("missing frozen file manifest -> 2")
    assert gate.combine(1, 0, 0) == gate.combine(0, 1, 0) == gate.combine(0, 0, 1) == 1
    assert gate.combine(1, 2) == gate.combine(2, 1) == 2 and gate.combine(0, 0, 0) == 0
    print("status precedence 2 > 1 > 0")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions to run controls")
    with TemporaryDirectory(dir=os.environ["TMPDIR"]) as scratch:
        controls(Path(scratch))
