"""Run a self-contained 5-second FlowGuard demo in a temporary Git repository.

Shows how ordinary pytest passes while FlowGuard catches a drifted copy, a silent
broad exception fallback, and edited functions that ran in zero tests.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile


INITIAL_FEES = """\
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2


# flowguard: same LATE_FEE
def preview_fee(days: int) -> int:
    return max(0, days - 3) * 2
"""

DRIFTED_FEES = """\
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2


# flowguard: same LATE_FEE
def preview_fee(days: int) -> int:
    return max(0, days - 3) * 3


def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:
        return 0
"""

TEST_FEES = """\
from fees import late_fee


def test_late_fee_positive():
    assert late_fee(5) > 0
"""


def main() -> int:
    py = sys.executable
    # Git hooks can pass the caller's repository through the environment.
    git_local_vars = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).splitlines()
    excluded = set(git_local_vars) | {"PYTEST_ADDOPTS", "PYTEST_PLUGINS"}
    env = {name: value for name, value in os.environ.items() if name not in excluded}
    with tempfile.TemporaryDirectory(prefix="flowguard-demo-") as folder:
        root = Path(folder)

        def run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
            return subprocess.run(args, cwd=root, env=env, text=True, capture_output=True, check=check)

        (root / "fees.py").write_text(INITIAL_FEES, encoding="utf-8")
        (root / "test_fees.py").write_text(TEST_FEES, encoding="utf-8")
        (root / ".gitignore").write_text(".flowguard/cache/\n__pycache__/\n.pytest_cache/\n", encoding="utf-8")

        run("git", "init", "-q", "-b", "main")
        run("git", "config", "user.name", "FlowGuard Demo")
        run("git", "config", "user.email", "demo@example.invalid")
        run("git", "add", ".")
        run("git", "commit", "-qm", "initial fees")

        run(py, "-m", "flowguard", "init")
        run(py, "-m", "flowguard", "ledger", "init")
        run("git", "add", ".")
        run("git", "commit", "-qm", "wire flowguard")
        run(py, "-m", "flowguard", "new-task")

        (root / "fees.py").write_text(DRIFTED_FEES, encoding="utf-8")

        native = run(py, "-m", "pytest", "-q", "-p", "no:flowguard.intent.plugin", "test_fees.py", check=False)
        guarded = run(py, "-m", "pytest", "-q", "test_fees.py", check=False)

        print("=== 1. Native pytest without FlowGuard (exit", native.returncode, ") ===")
        print(native.stdout.strip())
        print()
        print("=== 2. Same pytest command with FlowGuard (exit", guarded.returncode, ") ===")
        print(guarded.stdout.strip())
        expected = ("1 passed", "red: ledger:", "red: same LATE_FEE:", "ran in 0 tests")
        if (native.returncode == 0 and "1 passed" in native.stdout and guarded.returncode == 1
                and all(part in guarded.stdout for part in expected)):
            return 0
        print(native.stderr + guarded.stderr, end="", file=sys.stderr)
        print("The demo did not reproduce the expected test results and FlowGuard findings.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
