"""Verify both R4 inventory entry points on a synthetic TOML-only tree."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


CASES = {
    "header": ('[tool.flowguard]\ncheck_lines = 20\n', {"check_lines": 1}),
    "dotted": ('tool.flowguard.check_lines = 20\n', {"check_lines": 1}),
    "quoted": ('["tool"."flowguard"]\n"check_lines" = 20\n', {"check_lines": 1}),
    "tool-table": ('[tool]\nflowguard.check_lines = 20\n', {"check_lines": 1}),
    "inline": ('tool = { flowguard = { check_lines = 20, ledger = { paths = ["app"] } } }\n',
               {"check_lines": 1, "ledger": 1}),
    "bom-crlf": ('\ufeff[tool.flowguard]\r\ncheck_lines = 20\r\n', {"check_lines": 1}),
    "ledger-header": ('[tool.flowguard.ledger]\npaths = ["app"]\nexclude = ["tests"]\n', {"ledger": 1}),
    "ledger-dotted": ('tool.flowguard.ledger.paths = ["app"]\ntool.flowguard.ledger.exclude = ["tests"]\n',
                      {"ledger": 1}),
    "ledger-subtable": ('[tool.flowguard]\nledger.paths = ["app"]\n', {"ledger": 1}),
    "ledger-empty": ('[tool.flowguard.ledger]\n', {"ledger": 1}),
    "other-surface": ('[tool.other.flowguard]\ncheck_lines = 20\nledger = {}\n', {}),
    "literal-dot": ('[tool]\n"flowguard.check_lines" = 20\n"flowguard.ledger" = {}\n', {}),
    "invalid-table-shape": ('[[tool.flowguard]]\ncheck_lines = 20\n', {"unreadable_config": 1}),
    "invalid-toml": ('[tool.flowguard\ncheck_lines = 20\n', {"unreadable_config": 1}),
}


def main():
    inventory = Path(__file__).with_name('inventory.py')
    with tempfile.TemporaryDirectory(prefix='r4-config-probe-', dir=inventory.parent) as temporary:
        root = Path(temporary)

        def git(*args):
            return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

        def count(*args):
            return json.loads(subprocess.check_output(
                [sys.executable, "-I", "-B", str(inventory), "--unit", "R4", *args], text=True))

        expected = {}
        for label, (source, signals) in CASES.items():
            package = root / "packages" / label
            package.mkdir(parents=True)
            (package / "pyproject.toml").write_bytes(source.encode('utf-8'))
            found = count("--copy", str(package))
            assert found.pop("unit") == "R4"
            assert found.pop("counted_files") == 1
            assert found.pop("unscanned_source_aliases") == 0
            assert {key: total for key, total in found.items() if total} == signals, (label, found)
            for key, value in signals.items():
                expected[key] = expected.get(key, 0) + value

        git("init", "-qb", "main")
        git("add", "--", "packages")
        git("-c", "user.name=Synthetic Probe", "-c", "user.email=probe@example.invalid",
            "commit", "-qm", "Synthetic R4 configuration forms")
        pin = git("rev-parse", "HEAD")
        by_copy = count("--copy", str(root))
        by_git = count("--repo", str(root), "--commit", pin)
        assert by_copy == by_git
        assert by_copy.pop("unit") == "R4"
        assert by_copy.pop("counted_files") == len(CASES)
        assert by_copy.pop("unscanned_source_aliases") == 0
        assert {key: total for key, total in by_copy.items() if total} == expected, by_copy
        print(json.dumps({"synthetic_variants": len(CASES), "copy_and_git_agree": True,
                          "nonzero": expected}, sort_keys=True))


if __name__ == "__main__":
    main()
