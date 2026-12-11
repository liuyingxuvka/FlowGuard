"""Draft static weight preflight on a frozen public source snapshot.

It checks five static gates only. Missing or malformed input exits 2.
It is independent of the unpublished original comparator and runs no product code.
"""
from pathlib import Path
import re
import sys
import tomllib


def text_file(root, relative):
    data = (root / relative).read_bytes()
    if b"\r" in data:
        raise ValueError(f"{relative} must be captured with committed LF bytes")
    data.decode("utf-8")
    return data


def block(data, label):
    start = f"<!-- flowguard:{label}start -->\n".encode()
    end = f"<!-- flowguard:{label}end -->\n".encode()
    rows = data.splitlines(keepends=True)
    if rows.count(start) != 1 or rows.count(end) != 1:
        raise ValueError(f"AGENTS.md requires one {label or 'rules'} block")
    at, stop = rows.index(start), rows.index(end)
    if at >= stop:
        raise ValueError(f"AGENTS.md has misordered {label or 'rules'} delimiters")
    return b"".join(rows[at : stop + 1])


def packages(raw):
    if not isinstance(raw, list):
        raise ValueError("dependencies must be lists of distribution requirements")
    names = []
    for requirement in raw:
        match = re.match(r"[a-z0-9][a-z0-9._-]*", requirement, re.I)
        if match is None:
            raise ValueError("invalid requirement name")
        names.append(re.sub(r"[-_.]+", "-", match[0]).lower())
    return names


def check(root):
    skill = text_file(root, ".agents/skills/flowguard/SKILL.md")
    agents = text_file(root, "AGENTS.md")
    reference = text_file(root, ".agents/skills/flowguard/reference.md")
    rules = block(agents, "")
    owner = block(agents, "owner-")
    project = tomllib.loads(text_file(root, "pyproject.toml").decode("utf-8"))["project"]
    base = packages(project["dependencies"])
    languages = packages(project["optional-dependencies"]["languages"])
    expected = ["tree-sitter", "tree-sitter-javascript", "tree-sitter-typescript"]

    records = []
    for gate, text, bytes_cap, lines_cap in (
        ("GW1", skill, 4058, 67),
        ("GW2", rules, 2042, 10),
        ("GW2b", owner, 1045, 7),
    ):
        size, lines = len(text), len(text.splitlines())
        records.append((gate, size <= bytes_cap and lines <= lines_cap,
                        f"{size}/{bytes_cap} B, {lines}/{lines_cap} lines"))
    records.extend((
        ("GW9", sorted(languages) == expected and len(base) <= 6,
         f"base={len(base)}/6, languages={', '.join(languages)}"),
        ("GW11", len(reference) < 50795, f"{len(reference)} B < 50795 B"),
    ))
    for gate, passed, details in records:
        print(f"{gate} {'PASS' if passed else 'FAIL'} {details}")
    print("Static preflight only. Other release gates require separate evidence.")
    return int(any(not passed for _, passed, _ in records))


def main(argv):
    if len(argv) != 2:
        print("usage: static_preflight.py FROZEN_PUBLIC_SNAPSHOT", file=sys.stderr)
        return 2
    try:
        return check(Path(argv[1]))
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f"missing or invalid static input: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
