"""Synthetic controls. No subprocess, Git repository, product or project execution."""
from contextlib import ExitStack
from copy import deepcopy
import importlib.util
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


def controls(home):
    script = Path(__file__).resolve().with_name("fresh_bridge.py")
    spec = importlib.util.spec_from_file_location("fresh", script)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    first, dynamic = bridge.first, bridge.dynamic
    gate = bridge.load(script.parent.parent / "combined-gate" / "compare_gates.py")
    pin = "139a86c451daa2f6c83215e73efce21b52f6bc70"
    fake_binary = b"synthetic executable marker"
    block = b"<!-- flowguard:start -->\nsynthetic\n<!-- flowguard:end -->\n"
    brief = b"FlowGuard 7.0 brief\r\nsecond line \r\n"
    clean = b"FlowGuard 7.0 (static): 0 red; synthetic\nknown: synthetic\n"
    log = []

    def fixture(base, source):
        checkout = base / "checkout"
        for name, data in first.FIXTURE.items():
            target = checkout / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (checkout / ".git").mkdir()
        (checkout / ".git/HEAD").write_text(pin)
        outside, env = first.environment(base, source)
        return checkout, outside, env, pin

    def provenance(python, source, expected, env):
        version = "7.0.0" if expected == dynamic.REFERENCE else "8.0.0"
        return dict(flowguard_source_sha=expected, origin="flowguard/__init__.py", installed=version,
                    version=version, python="3.11.0")

    def git(env, checkout, *args):
        if args == ("rev-parse", "HEAD"):
            return (checkout / ".git/HEAD").read_bytes()
        if args == ("rev-parse", "HEAD^"):
            return pin.encode()
        assert args == bridge.CLEAN_STATUS
        return b""

    def run(argv, *, cwd, env, check, capture_output):
        assert capture_output and check is False
        log.append((cwd, argv))
        out = b"synthetic\n"
        status = 0
        if argv[-1] == "init" and "ledger" not in argv:
            for name in first.DIRECTORIES:
                (cwd / name).mkdir(parents=True, exist_ok=True)
            for name in first.SETUP | first.CACHE:
                (cwd / name).write_bytes(b"synthetic\n")
            (cwd / "AGENTS.md").write_bytes(first.FIXTURE["AGENTS.md"] + block)
            out = b"unmodified " + bytes(cwd) + b" \r\n"
        elif argv[-2:] == ["ledger", "init"]:
            (cwd / ".flowguard/ledger").write_bytes(b"synthetic")
        elif "commit" in argv:
            (cwd / ".git/HEAD").write_text("e" * 40)
        elif argv[-1] == "new-task":
            out = brief
            if cwd.parent.name == "brief_fresh" and cwd.parent.parent.name == "candidate":
                status = 5
        elif argv[-2:] == ["check", "--static"]:
            out = clean
        else:
            assert "add" in argv
        return CompletedProcess(argv, status, stdout=out, stderr=b"raw\r\n")

    def reject(call, message):
        try:
            call()
        except ValueError as error:
            assert message in str(error), error
        else:
            raise AssertionError(f"accepted {message}")

    with ExitStack() as stack:
        for name, callback in (("fixture", fixture), ("git", git), ("provenance", provenance)):
            stack.enter_context(patch.object(first, name, callback))
        stack.enter_context(patch.object(bridge.subprocess, "run", run))
        plan = dict(bridge.declare(), reference=dynamic.REFERENCE, candidate="c" * 40, candidate_version="8.0.0",
                    interpreter={"implementation": "synthetic", "platform": "synthetic", "version": "3.11.0",
                                 "ordinary_dependencies_sha256": "9" * 64, "binary_sha256": first.digest(fake_binary)})
        assert not log and all(row["fixture"]["commit"] == pin for row in plan["runs"].values())
        for field, value in (("argv", ["other"]), ("extraction", "line-span"),
                             ("allow_no_project_tests", 1), ("preparation", [])):
            changed = deepcopy(plan)
            changed["runs"]["clean_fresh"][field] = value
            reject(lambda: bridge.read_plan(bridge.encode(changed)), "declaration differs")
        print("PASS declaration and changed command, extraction, allowance type and preparation")
        declaration = home / "declaration.json"
        declaration.write_bytes(bridge.encode(plan))
        root = home / "bundle"
        root.mkdir()
        python = home / "binary"
        python.write_bytes(fake_binary)
        ref, cand = home / "ref", home / "cand"
        ref.mkdir()
        cand.mkdir()
        record = bridge.collect(declaration, root, home / "run", python, ref, python, cand)
        assert first.digest(declaration.read_bytes()) == record["declaration_sha256"]
        assert dynamic.unpack((root / "fresh/fragment.json").read_bytes()) == record
        assert len({cwd for cwd, args in log}) == 6 and len(log) == 16
        arms = record["arms"]
        for role, arm in arms.items():
            rows = arm["runs"]
            for name, row in rows.items():
                assert row["fixture"] == plan["runs"][name]["fixture"]
                assert row["argv"] == plan["runs"][name]["argv"]
                assert row["input_manifest"]["sha256"] == row["fixture"]["contents_sha256"]
                assert dynamic.raw(root, row["raw_stderr"]) == b"raw\r\n"
                for key in ("git", "outside", "checkout"):
                    dynamic.snapshot(root, row[key])
            init = rows["init"]
            assert dynamic.raw(root, init["raw_output"]) == (
                b"unmodified " + bytes(home / "run" / role / "init/checkout") + b" \r\n")
            static = SimpleNamespace(block=lambda data, name: first.block(data))
            assert gate.check_init(static, dynamic, root, arm, block, plan["runs"]["init"]["disposable_additions"])[:2] == (True, True)
            report = rows["brief_fresh"]
            assert report["exit"] == (5 if role == "candidate" else 0)
            assert dynamic.raw(root, report["raw_output"]) == brief
            checked = rows["clean_fresh"]
            assert checked["prepared_fixture"]["commit"] != pin
            assert checked["prepared_manifest"]["sha256"] == checked["prepared_fixture"]["contents_sha256"]
            assert [row["argv"] for row in checked["preparation"]] == bridge.PREPARE
            assert all(row["exit"] == 0 for row in checked["preparation"])
            measured, _ = dynamic.measure(root, plan["runs"]["clean_fresh"], checked,
                                          dict(newlines="lf", terminal_lf="include"))
            assert measured == clean and dynamic.red_count(measured) == 0
        assert dynamic.compare_init(root, plan, *(arm["runs"]["init"] for arm in arms.values()))[0]
        print("PASS six isolated cases, raw streams, nonzero exit, snapshots, block and full static output")

        def changed_input(base, source):
            result = fixture(base, source)
            (result[0] / "AGENTS.md").write_bytes(b"# importer\n")
            return result

        def changed_head(base, source):
            result = fixture(base, source)
            (result[0] / ".git/HEAD").write_text("f" * 40)
            return result

        def case(directory, name="init"):
            return bridge.collect_case(home, home / "other", directory, name, python, cand, dict(plan, **{directory: plan["candidate"]}))

        for index, changed in enumerate((changed_input, changed_head)):
            with patch.object(first, "fixture", changed):
                reject(lambda: case(f"case{index}"), "input mismatch")
        assert len(log) == 16
        print("PASS altered same-length input and changed HEAD rejected before the command")

        def fail_prepare(*args, **kwargs):
            proc = run(*args, **kwargs)
            if proc.args[-2:] == ["ledger", "init"]:
                proc.returncode = 3
            return proc

        with patch.object(bridge.subprocess, "run", fail_prepare):
            reject(lambda: case("aborted", "clean_fresh"), "preparation failed")
        assert len(log) == 18
        assert dynamic.unpack((home / "fresh/aborted/clean_fresh/prepare-2.json").read_bytes())["exit"] == 3
        print("PASS failed setup retained with actual exit and no check invoked")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    with TemporaryDirectory(dir=os.environ["TMPDIR"]) as temporary:
        controls(Path(temporary))
