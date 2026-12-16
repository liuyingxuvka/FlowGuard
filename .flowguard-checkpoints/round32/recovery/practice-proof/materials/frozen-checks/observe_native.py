"""Read-only pytest observer. STAMP is private, and only the comparator gates a run."""
import json
import os
import sys
from functools import wraps
from importlib.machinery import PathFinder
from importlib.util import find_spec
from pathlib import Path

import pytest

PLUGIN = "flowguard.intent.plugin"
SELF_TEST = "tests/test_flowguard_intent.py::test_flowguard_intent"
data = {}


def quiet(fn):
    @wraps(fn)
    def observe(*args, **kwargs):
        try:
            fn(*args, **kwargs)
        except Exception:
            data["errors"] = data.get("errors", 0) + 1
    return observe


def write(payload):
    with stamp.open("w", encoding="utf8") as out:
        json.dump(payload, out)


def check_modules():
    # Keep earlier violations even if Python replaces a module or removes it.
    live = {}
    for name, module in sys.modules.copy().items():
        if not name.startswith(prefixes) and name not in roots:
            continue
        package = name.partition(".")[0]
        root = roots[package]
        if root is None or module is None:
            data["bad_source"] = True
            continue
        path = getattr(module, "__file__", None)
        spec = getattr(module, "__spec__", None)
        origin = getattr(spec, "origin", None)
        key = (name, path, origin)
        if key not in checked:
            exact = root / "__init__.py" if name == package else None
            if name == PLUGIN:
                exact = root / "intent/plugin.py"
            if path and origin:
                p = Path(path).resolve()
                if p != Path(origin).resolve() or not p.is_relative_to(root) or (exact and p != exact):
                    data["bad_source"] = True
                checked.add(key)
            else:
                # Implicit namespaces must also have provable source directories.
                locations = tuple(getattr(module, "__path__", ()))
                if exact or path or origin or not locations or any(
                    not Path(d).resolve().is_relative_to(root) for d in locations
                ):
                    data["bad_source"] = True
        if name == package or name == PLUGIN:
            live[name] = str(Path(path).resolve())
    return live


def snapshot(config):
    checked.clear()
    live = check_modules()
    for name, root in roots.items():
        for spec in (find_spec(name), PathFinder.find_spec(name)):
            if root is None:
                if spec is not None:
                    data["bad_source"] = True
            elif spec is None or Path(spec.origin).resolve() != root / "__init__.py":
                data["bad_source"] = True
    registered = [p for p in config.pluginmanager.get_plugins()
                  if getattr(p, "__name__", None) == PLUGIN]
    for plugin in registered:
        if str(Path(plugin.__file__).resolve()) != live.get(PLUGIN):
            data["bad_source"] = True
    return {"live": live, "plugins": len(registered)}


@pytest.hookimpl(tryfirst=True)
@quiet
def pytest_sessionstart(session):
    global stamp, roots, prefixes, checked
    data.clear()
    stamp = Path(os.environ["STAMP"]).absolute()
    write({})
    src = Path.cwd() / "src"
    roots = {p.parent.name: p.parent.resolve() for p in src.glob("*/__init__.py")}
    fg = os.environ["EXPECTED_FG"]
    fg = Path(fg).resolve() if fg else None
    if fg and not (fg.name == "flowguard" and (fg / "__init__.py").is_file()):
        fg = (fg / "flowguard").resolve()
    roots["flowguard"] = fg
    prefixes = tuple(name + "." for name in roots)
    checked = set()
    data.update(roots={k: str(v) if v else None for k, v in roots.items()},
                bad_source=False, errors=0, raw=[], selected=[], collectors=[], reports=[], deselected=0)
    data["start"] = snapshot(session.config)


def identity(item):
    cls = type(item)
    if cls.__module__ == PLUGIN and cls.__name__ == "IntentItem":
        return "auto", item.nodeid
    return ("self" if item.nodeid == SELF_TEST else "project"), item.nodeid


@quiet
def pytest_itemcollected(item):
    data["raw"].append(identity(item))


@quiet
def pytest_deselected(items):
    data["deselected"] += len(items)


@quiet
def pytest_collectreport(report):
    data["collectors"].append((report.nodeid, report.outcome))
    check_modules()


@quiet
def pytest_collection_finish(session):
    data["selected"] = list(map(identity, session.items))
    data["collected"] = len(session.items)


@quiet
def pytest_runtest_logreport(report):
    status = report.outcome
    if hasattr(report, "wasxfail"):
        status = {"passed": "xpass", "skipped": "xfail"}.get(status, status)
    elif status == "failed" and str(report.longrepr).startswith("[XPASS(strict)]"):
        status = "strict_xpass"
    data["reports"].append((report.nodeid, report.when, status))
    check_modules()


@quiet
def pytest_sessionfinish(session):
    data["finished"] = True
    data["end"] = snapshot(session.config)


@pytest.hookimpl(tryfirst=True)
@quiet
def pytest_unconfigure(config):
    data["exit"] = int(config.pluginmanager.get_plugin("session").exitstatus)
    data["last"] = snapshot(config)
    write(data)
