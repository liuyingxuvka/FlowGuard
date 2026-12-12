"""Offline count-only inventory of planned FlowGuard removals, never importing project code.

Use exact public Git commits or a previously approved, filtered private copy.
No source, private paths or exception payloads are printed. A structural count is
a screen for direct occurrences; review unresolved imports/dynamic calls separately.
"""
import argparse
import ast
from collections import Counter
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tomllib
import unicodedata
import warnings


OPTIONS = ("overrides", "supersedes", "total", "uses", "confirmed")
CONFIG = ("intent", "screen_lines", "check_lines", "propagate", "archives", "ledger")
C_SUFFIXES = {".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".cs"}
C_NAME = re.compile(r"[\w./\\ -]+\.(?:c|h|cpp|cc|cxx|hpp|hh|hxx|cs)(?=$|[:\s,;)'\"\]])", re.I)
SDK = {"flowguard.intent", "flowguard.intent.api"}
PRUNED = {".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache"}
PARTY = re.compile(r"customers?|clients?|kund(?:e|en)?|客户|客戶")
MEETING = re.compile(r"meetings?|meetingnotes|besprech|gespr[äa]ch|termin|会议|會議")
KEYS = {
    "R1": ("states_imports", "states_references", "unresolved_sdk_files"),
    "R2": (*OPTIONS, "dynamic_rule_calls", "unresolved_sdk_files"),
    "R4": (*CONFIG, "unreadable_config"),
    "R6": ("marked_c_files", "rule_site_entries", "known_site_entries", "other_catalog_reference_entries",
           "sdk_rule_reference_calls", "unreadable_catalog", "unresolved_sdk_files"),
}


def denied(parts):
    normalized = [re.sub(r"[^\w]+|_", "", unicodedata.normalize("NFKC", x).casefold()) for x in parts]
    if any(x.casefold() in PRUNED or x.casefold().startswith(".env") for x in parts):
        return True
    lower = [part.casefold() for part in parts]
    if ".flowguard" in lower:
        segment = lower.index(".flowguard")
        if len(parts) > segment + 1 and parts[segment + 1] not in {"rules.toml", "known.toml"}:
            return True
    return (any("11customermeetings" in part or PARTY.search(part) and MEETING.search(part) for part in normalized)
            or any(PARTY.fullmatch(part) for part in normalized) and any(MEETING.fullmatch(part) for part in normalized))


def roles(unit, name):
    parts = PurePosixPath(name).parts
    if not parts or denied(parts) or any(x in (".", "..") for x in parts) or name.startswith("/"):
        return ()
    leaf = parts[-1]
    result = []
    suffix = PurePosixPath(leaf).suffix.casefold()
    if unit in {"R1", "R2", "R6"} and suffix in {".py", ".pyi"}:
        result.append("sdk")
    if unit == "R4" and leaf == "pyproject.toml":
        result.append("config")
    if unit == "R6" and suffix in C_SUFFIXES:
        result.append("c_file")
    if unit == "R6" and parts[-2:] in [(".flowguard", "rules.toml"), (".flowguard", "known.toml")]:
        result.append("catalog")
    return result


def git(repo, *args, data=None):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1")
    for flag in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        env.pop(flag, None)
    proc = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, env=env)
    if proc.returncode:
        raise ValueError(f"Git {args[0]} returned {proc.returncode}")
    return proc.stdout


def trees(repo, commit, unit, totals):
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or git(repo, "rev-parse", "--verify", commit + "^{commit}").strip().decode() != commit:
        raise ValueError("use an exact commit SHA")
    use = {}
    for entry in git(repo, "ls-tree", "--full-tree", "-r", "-z", commit).split(b"\0"):
        if not entry:
            continue
        identity, name = entry.split(b"\t", 1)
        mode, kind, oid = identity.split()
        name = os.fsdecode(name)
        needed = roles(unit, name)
        if needed and (kind != b"blob" or mode not in {b"100644", b"100755"}):
            totals["unscanned_source_aliases"] += 1
        if needed and kind == b"blob" and mode in {b"100644", b"100755"}:
            use.setdefault(oid, []).append((name, needed))
    if not use:
        return
    objects = git(repo, "cat-file", "--batch", data=b"\n".join(use) + b"\n")
    position = 0
    for oid, paths in use.items():
        end = objects.index(b"\n", position)
        header = objects[position:end].split()
        if len(header) != 3 or header[:2] != [oid, b"blob"]:
            raise ValueError("a counted source blob is unavailable; prepare the approved snapshot")
        position = end + 1
        size = int(header[2])
        for name, needed in paths:
            yield name, needed, objects[position:position + size]
        position += size + 1
    if position != len(objects):
        raise ValueError("unexpected batch object stream")


def copied(root, unit, totals):
    def unreadable(error):
        raise error

    for folder, directories, files in os.walk(root, followlinks=False, onerror=unreadable):
        directory = Path(folder)
        relative = directory.relative_to(root).parts
        directories[:] = [name for name in directories if not denied((*relative, name))
                          and not (directory / name).is_symlink()]
        for file in files:
            path = directory / file
            name = path.relative_to(root).as_posix()
            needed = roles(unit, name)
            if needed:
                if stat.S_ISREG(path.lstat().st_mode):
                    yield name, needed, path.read_bytes()
                else:
                    totals["unscanned_source_aliases"] += 1


def sdk_names(nodes):
    modules = set()
    members = {}
    imports = 0
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module in SDK:
            for alias in node.names:
                if alias.name == "*":
                    members.update(states="states", rule="rule")
                elif alias.name == "api" and node.module == "flowguard.intent":
                    modules.add(alias.asname or alias.name)
                elif alias.name in ("rule", "states"):
                    members[alias.asname or alias.name] = alias.name
                    imports += alias.name == "states"
        elif isinstance(node, ast.ImportFrom) and node.module == "flowguard":
            modules.update(a.asname or a.name for a in node.names if a.name == "intent")
        elif isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name in SDK)
            for alias in node.names:
                if alias.name == "flowguard":
                    base = alias.asname or alias.name
                    modules.update((base + ".intent", base + ".intent.api"))

    def member(node):
        if isinstance(node, ast.Name):
            return members.get(node.id)
        if isinstance(node, ast.Attribute) and ast.unparse(node.value) in modules:
            return node.attr
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                and len(node.args) >= 2 and ast.unparse(node.args[0]) in modules
                and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
            return node.args[1].value
        return None

    for node in nodes:
        if isinstance(node, ast.Assign) and member(node.value) in ("states", "rule"):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    members[target.id] = member(node.value)
    return member, imports


def python_uses(raw, unit, totals):
    # This avoids parsing every unrelated Python module. Re-export/dynamic evidence needs the separate
    # lexical review described in the checklist, even when the direct use count is zero.
    if b"flowguard" not in raw:
        return
    try:
        # Python can print the offending source line in lexical warnings. No private source output.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(raw)
    except (SyntaxError, ValueError, RecursionError):
        totals["unresolved_sdk_files"] += 1
        return
    nodes = list(ast.walk(tree))
    member, imports = sdk_names(nodes)
    if unit == "R1":
        totals["states_imports"] += imports
        totals["states_references"] += sum(member(node) == "states" for node in nodes
                                           if not isinstance(node, ast.Name) or isinstance(node.ctx, ast.Load))
        return
    for node in nodes:
        if not isinstance(node, ast.Call) or member(node.func) != "rule":
            continue
        if unit == "R6":
            totals["sdk_rule_reference_calls"] += any(isinstance(item, ast.Constant)
                                                      and isinstance(item.value, str) and C_NAME.search(item.value)
                                                      for item in ast.walk(node))
            continue
        if any(isinstance(arg, ast.Starred) for arg in node.args):
            totals["dynamic_rule_calls"] += 1
        else:
            for key in OPTIONS[:max(0, len(node.args) - 4)]:
                totals[key] += 1
        for param in node.keywords:
            if param.arg in OPTIONS:
                totals[param.arg] += 1
            if param.arg is None:
                if isinstance(param.value, ast.Dict) and all(isinstance(key, ast.Constant) for key in param.value.keys):
                    for key in param.value.keys:
                        if key.value in OPTIONS:
                            totals[key.value] += 1
                else:
                    totals["dynamic_rule_calls"] += 1


def strings(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def read_config(name, raw, role, totals):
    try:
        parsed = tomllib.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, tomllib.TOMLDecodeError):
        totals["unreadable_" + role] += 1
        return
    if role == "config":
        tool = parsed.get("tool", {})
        settings = tool.get("flowguard", {}) if isinstance(tool, dict) else None
        if isinstance(settings, dict):
            for key in CONFIG:
                totals[key] += key in settings
        else:
            totals["unreadable_config"] += 1
        return
    key = "rule" if name.endswith("/rules.toml") else "known"
    rows = parsed.get(key, {})
    if not isinstance(rows, dict):
        totals["unreadable_catalog"] += 1
        return
    for entry in rows.values():
        if isinstance(entry, dict):
            totals[key + "_site_entries"] += any(C_NAME.search(val) is not None
                                                 for val in strings(entry.get("sites", [])))
            totals["other_catalog_reference_entries"] += any(C_NAME.search(val) is not None
                for field, value in entry.items() if field != "sites" for val in strings(value))


def marked_c(raw):
    for label in ("utf-8", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"):
        if "flowguard:".encode(label) in raw:
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unit", required=True, choices=KEYS)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--repo", type=Path)
    source.add_argument("--copy", type=Path)
    parser.add_argument("--commit")
    args = parser.parse_args()
    totals = Counter(dict.fromkeys((*KEYS[args.unit], "counted_files", "unscanned_source_aliases"), 0))
    try:
        if args.repo and not args.commit or args.copy and (args.commit or not args.copy.is_dir()):
            raise ValueError("give either repo plus a full commit or an approved materialized copy")
        selected = trees(args.repo, args.commit, args.unit, totals) if args.repo else copied(args.copy, args.unit, totals)
        for name, needed, raw in selected:
            totals["counted_files"] += 1
            for role in needed:
                if role == "sdk":
                    python_uses(raw, args.unit, totals)
                elif role == "c_file":
                    totals["marked_c_files"] += marked_c(raw)
                else:
                    read_config(name, raw, role, totals)
    except (OSError, UnicodeError, ValueError):
        print('{"status":"UNAVAILABLE","note":"verified source inputs were missing or unreadable"}')
        return 2
    print(json.dumps({"unit": args.unit, **dict(totals)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
