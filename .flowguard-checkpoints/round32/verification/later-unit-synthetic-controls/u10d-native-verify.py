"""Exercise native pytest hooks in synthetic projects outside FlowGuard."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import textwrap


@dataclass(frozen=True)
class Case:
    phase: str
    origin: str
    application_failure: bool = False

    @property
    def name(self):
        suffix = "-application-fails" if self.application_failure else ""
        return f"{self.phase}-{self.origin}{suffix}"


CASES = [
    Case(phase, origin)
    for phase in ("configure", "start", "collection", "current", "after-items")
    for origin in ("package", "project")
] + [
    Case("collection", "project-via-package"),
    Case("r106", "package"),
    Case("r106", "package", application_failure=True),
]

COMMON = """\
import json
import os
from pathlib import Path
import traceback

import flowguard
import pytest

CONFIG = None
PHASE = {phase!r}
ORIGIN = {origin!r}
PACKAGE = Path(flowguard.__file__).resolve().parent


def append(**entry):
    with Path("events.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\\n")


def fail_hook():
    if ORIGIN == "project":
        raise RuntimeError("synthetic project hook error")
    if ORIGIN == "project-via-package":
        from flowguard.intent.signals import title

        class ProjectInput:
            @property
            def name(self):
                raise RuntimeError("synthetic project hook error")

        title([ProjectInput()], baseline=None, kind="HEAD", seconds=0)
    if PHASE == "current":
        from flowguard.intent.runtime import Runtime
        Runtime._record(None, None, None, raised=True)
    from flowguard.intent.signals import title
    title([object()], baseline=None, kind="HEAD", seconds=0)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    global CONFIG
    CONFIG = config
    config.add_cleanup(lambda: append(event="config-cleanup"))
    if os.environ.get("U10D_FAULT") == "1":
        if PHASE == "configure":
            fail_hook()
        if PHASE == "r106" and os.environ.get("U10D_GUARDED") == "1":
            from flowguard.intent.plugin import Observations

            def broken_report(self, *, finished):
                fail_hook()

            Observations.report = broken_report


def pytest_internalerror(excrepr, excinfo):
    frame = traceback.extract_tb(excinfo.value.__traceback__)[-1]
    append(event="internalerror", origin="package" if Path(frame.filename).resolve().is_relative_to(PACKAGE) else "project",
           exception=type(excinfo.value).__name__, function=frame.name, file=Path(frame.filename).name,
           existing_tool_state=hasattr(CONFIG, "_flowguard_intent"))


def pytest_sessionfinish(session, exitstatus):
    append(event="sessionfinish", exit=int(exitstatus))
"""

TRIGGERS = {
    "start": """\
@pytest.hookimpl(trylast=True)
def pytest_sessionstart(session):
    if os.environ.get("U10D_FAULT") == "1":
        fail_hook()
""",
    "collection": """\
@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    if os.environ.get("U10D_FAULT") == "1":
        assert len(items) == 2
        fail_hook()
""",
    "current": """\
@pytest.hookimpl(tryfirst=True)
def pytest_runtest_makereport(item, call):
    if (os.environ.get("U10D_FAULT") == "1" and call.when == "call"
            and item.nodeid == "tests/test_solo.py::test_solo"):
        append(event="current-report", node=item.nodeid)
        fail_hook()
""",
    "after-items": """\
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtestloop(session):
    result = yield
    if os.environ.get("U10D_FAULT") == "1":
        append(event="finished-items")
        fail_hook()
    return result
""",
}

APP = """\
import json
import os
from pathlib import Path


def body(node):
    with Path("events.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(dict(event="body", node=node)) + "\\n")


def test_solo():
    body("tests/test_solo.py::test_solo")


def test_later():
    body("tests/test_solo.py::test_later")
    assert not ({failure!r} and os.environ.get("U10D_FAULT") == "1")
"""

# Check cleanup after pytest has returned, after all registered callbacks ran.
DRIVER = """\
import json
import os
from pathlib import Path
import sys

import pytest

process_exit = os._exit
result = pytest.main(sys.argv[1:])
plugin = sys.modules.get("flowguard.intent.plugin")
restored = os._exit is process_exit
released = plugin is None or plugin._CURRENT is None
with Path("events.jsonl").open("a", encoding="utf-8") as file:
    file.write(json.dumps(dict(event="returned", process_restored=restored,
                               state_released=released)) + "\\n")
assert restored and released
raise SystemExit(result)
"""


def run(command, project, env):
    return subprocess.run(command, cwd=project, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, check=False)


def write_project(project, case):
    (project / "tests").mkdir(parents=True)
    config = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n[tool.flowguard]\nskip_policy = "forbid"\n'
    (project / "pyproject.toml").write_text(config, encoding="utf-8")
    (project / "tests/test_solo.py").write_text(APP.format(failure=case.application_failure), encoding="utf-8")
    conftest = COMMON.format(phase=case.phase, origin=case.origin)
    conftest += "\n\n" + TRIGGERS.get(case.phase, "")
    (project / "conftest.py").write_text(conftest, encoding="utf-8")
    (project / ".gitignore").write_text(".flowguard/cache/\n__pycache__/\nevents.jsonl\n", encoding="utf-8")


def initialize(project, env):
    commands = [
        ["git", "init", "-qb", "main"],
        ["git", "add", "-A"],
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
         "commit", "-qm", "synthetic baseline"],
        [sys.executable, "-m", "flowguard", "new-task"],
    ]
    for command in commands:
        result = run(command, project, env)
        assert result.returncode == 0, (command, result.stdout)


def receipt(project, key):
    path = project / ".flowguard/cache/task.sqlite"
    if not path.is_file():
        return None
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as database:
        row = database.execute("SELECT v FROM meta WHERE k = ?", (key,)).fetchone()
    return row[0] if row else None


def events(project):
    return [json.loads(line) for line in (project / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def command(guarded, terminal):
    args = [sys.executable, "-u", "-c", DRIVER, "-p", "no:cacheprovider"]
    if terminal:
        args.append("-q")
    if guarded:
        args += ["-p", "flowguard.intent.plugin"]
    if not terminal:
        args += ["-p", "no:terminal"]
    return args


def check_lifecycle(case, run_events, guarded, result):
    actions = [event["event"] for event in run_events]
    cleanup = actions.index("config-cleanup")
    assert actions.count("config-cleanup") == 1 and cleanup == len(actions) - 2, run_events
    assert run_events[-1] == dict(event="returned", process_restored=True, state_released=True), run_events
    if case.phase == "r106":
        assert actions.count("sessionfinish") == 1 and "internalerror" not in actions, run_events
        assert "INTERNALERROR>" not in result.stdout, result.stdout
        assert result.returncode == (1 if guarded or case.application_failure else 0), result.stdout
        return
    assert result.returncode == 3 and "INTERNALERROR>" in result.stdout, result.stdout
    assert actions.count("internalerror") == 1, run_events
    native_error = run_events[actions.index("internalerror")]
    expected_function = "_record" if case.origin == "package" and case.phase == "current" else None
    origin = "package" if case.origin == "package" else "project"
    assert native_error["origin"] == origin and native_error["existing_tool_state"] == guarded, run_events
    if expected_function:
        assert native_error["function"] == expected_function, native_error
    before_finish = case.phase in ("configure", "start")
    assert actions.count("sessionfinish") == int(not before_finish), run_events
    if not before_finish:
        assert actions.index("internalerror") < actions.index("sessionfinish") < cleanup, run_events
    bodies = [event["node"] for event in run_events if event["event"] == "body"]
    if case.phase == "current":
        assert bodies == ["tests/test_solo.py::test_solo"], run_events
        assert actions.index("body") < actions.index("current-report") < actions.index("internalerror"), run_events
    elif case.phase == "after-items":
        assert bodies == ["tests/test_solo.py::test_solo", "tests/test_solo.py::test_later"], run_events
        assert actions.index("finished-items") < actions.index("internalerror"), run_events
    else:
        assert not bodies, run_events


def check_candidate(case, project, result, before, shown, terminal):
    output = result.stdout
    titles = [line for line in output.splitlines() if re.match(r"^FlowGuard \d+\.\d+ \(", line)]
    red = [line for line in output.splitlines() if line.startswith("red: session: ")]
    assert len(titles) == len(red) == 1, output
    assert output.index(titles[0]) < output.index(red[0]), output
    assert red[0] in shown, shown
    assert sum(line.strip() == red[0] for line in shown.splitlines()) == 1, shown

    if case.phase == "r106":
        expected = "1 failed, 1 passed" if case.application_failure else "2 passed"
        if terminal:
            assert expected in output and output.index(expected) < output.index(titles[0]), output
        assert "FlowGuard internal error" in red[0]
        assert "FlowGuard failed while recording its verdict" in output
        assert "Traceback (most recent call last)" in shown
        return

    assert output.rindex("INTERNALERROR>") < output.index(titles[0]), output
    package_error = "FlowGuard internal error" in red[0]
    assert package_error == (case.origin == "package"), red[0]
    assert "Traceback (most recent call last)" in shown, shown
    marker = "AttributeError" if case.origin == "package" else "synthetic project hook error"
    assert marker in shown, shown
    if case.phase == "current" and case.origin == "package":
        assert "in tests/test_solo.py::test_solo" in red[0], red[0]
        assert re.search(r"flowguard/intent/runtime\.py:\d+ _record", red[0]), red[0]
    elif case.phase != "current":
        assert "tests/test_solo.py::" not in red[0], red[0]
    if case.origin != "package":
        function = "name" if case.origin == "project-via-package" else "fail_hook"
        assert "conftest.py" in red[0] and function in red[0], red[0]

    assert receipt(project, "last_lines") == before, "prior complete receipt changed"
    partial = receipt(project, "last_lines:partial")
    assert partial, "current INTERNALERROR has no partial receipt"
    payload = json.loads(partial)
    assert payload["stamp"] is not None and payload["pytest"]["exit"] == 3, payload
    assert titles[0] == payload["title"] and f"red: {payload['lines'][0]['text']}" == red[0], payload
    assert "did not report" not in shown, shown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--mode", choices=("observe", "candidate"), required=True)
    parser.add_argument("--case", action="append", choices=[case.name for case in CASES])
    parser.add_argument("--cold", action="store_true")
    parser.add_argument("--no-terminal", action="store_true")
    args = parser.parse_args()
    source, work = args.source.resolve(), args.work.resolve()
    if work.is_relative_to(source) or not (source / "flowguard/intent/plugin.py").is_file():
        parser.error("use a source checkout and a fixture directory outside it")
    work.mkdir()
    env = dict(os.environ, PYTHONPATH=str(source), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTEST_ADDOPTS="", U10D_FAULT="0")
    summary = {}
    for case in CASES:
        if args.case and case.name not in args.case:
            continue
        pair = {}
        for guarded in (False, True):
            label = "guarded" if guarded else "native"
            project = work / case.name / label
            write_project(project, case)
            child_env = dict(env, U10D_GUARDED="1" if guarded else "0")
            before = None
            if guarded and not args.cold:
                initialize(project, child_env)
                seed = run(command(True, not args.no_terminal), project, child_env)
                (project / "seed.log").write_text(seed.stdout, encoding="utf-8")
                assert seed.returncode == 0, seed.stdout
                before = receipt(project, "last_lines")
                assert before, "seed run did not record a complete result"
                (project / "before-complete.json").write_text(before, encoding="utf-8")
                (project / "events.jsonl").unlink()
            result = run(command(guarded, not args.no_terminal), project, dict(child_env, U10D_FAULT="1"))
            (project / "run.log").write_text(result.stdout, encoding="utf-8")
            run_events = events(project)
            check_lifecycle(case, run_events, guarded, result)
            pair[label] = dict(exit=result.returncode, events=run_events)
            if guarded and args.mode == "candidate":
                shown = run([sys.executable, "-m", "flowguard", "show", "--last"], project, child_env)
                (project / "show-last.log").write_text(shown.stdout, encoding="utf-8")
                assert shown.returncode == 0, shown.stdout
                check_candidate(case, project, result, before, shown.stdout, not args.no_terminal)
                if before is not None and case.phase != "r106":
                    pair[label]["prior_complete_sha256"] = hashlib.sha256(before.encode()).hexdigest()
            summary[case.name] = pair
            (work / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(case.name, f"native exit {pair['native']['exit']}, guarded exit {pair['guarded']['exit']}", flush=True)


if __name__ == "__main__":
    main()
