"""Run checkout and offline export in a temporary Git repository.

Ordinary pytest passes while FlowGuard catches their drifted fee agreement
and the silent fallback the edit adds. The helper carries no agreement, so
FlowGuard compares none of its calls: only the ledger names it.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile


CHECKOUT = """\
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2


def invoice_total(subtotal: int, days: int) -> int:
    return subtotal + late_fee(days)
"""

BATCH_EXPORT = """\
# flowguard: same LATE_FEE
def export_fee(days: int) -> int:
    return max(0, days - 3) * 2


def invoice_row(invoice: str, days: int) -> str:
    return f"{invoice},{export_fee(days)}"
"""

REPRICED_EXPORT = BATCH_EXPORT.replace("days - 3) * 2", "days - 3) * 3")
DRIFTED_EXPORT = REPRICED_EXPORT + """

def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:
        return 0
"""

TEST_FEES = """\
from batch.fees import invoice_row
from checkout.fees import invoice_total


def test_checkout_adds_the_fee_to_the_subtotal():
    assert invoice_total(100, days=5) == 104


def test_export_respects_the_grace_period():
    assert invoice_row("INV-42", days=3) == "INV-42,0"
"""


def compare_ci_runs(root: Path, run) -> None:
    """Vary only test selection, then repair the edit and assert the actual amounts."""
    py = sys.executable
    base = run("git", "rev-parse", "HEAD").stdout.strip()
    export = root / "batch" / "fees.py"
    export.write_text(REPRICED_EXPORT, encoding="utf-8")
    (root / "test_runtime.py").write_text(
        "import sys\n\ndef test_supported_python():\n    assert sys.version_info >= (3, 11)\n", encoding="utf-8"
    )

    run("git", "add", "batch/fees.py", "test_runtime.py")
    run("git", "commit", "-qm", "Change just one rate and add an unrelated runtime test")

    def check(selection, expected_exit, passed, evidence):
        result = run(py, "-m", "pytest", "-q", "--color=no", "--flowguard-base", base, selection, check=False)
        details = run(py, "-m", "flowguard", "show", "--last", "--full").stdout
        if (result.returncode != expected_exit or f"{passed} passed" not in result.stdout
                or not all(item in details for item in evidence)):
            raise RuntimeError(result.stdout + result.stderr + details)
        return details

    print("\n=== One agreement under different CI test selections ===")
    check("test_runtime.py", 0, 1, ("not compared: LATE_FEE", "no recorded JSON inputs"))
    print("LATE_FEE | unrelated test | not compared (no inputs) | exit 0")
    check("test_fees.py", 1, 2, ("red: same LATE_FEE: on days=5:",
                                 "checkout/fees.py:late_fee returns 4", "batch/fees.py:export_fee returns 6"))
    print("LATE_FEE | fee tests      | mismatch (4 vs 6)        | exit 1")

    export.write_text(BATCH_EXPORT, encoding="utf-8")
    # A green exit alone says nothing about the amount. Check both public results explicitly.
    (root / "test_fees.py").write_text(TEST_FEES + """

def test_both_amounts_on_day_five():
    assert invoice_total(100, days=5) - 100 == 4
    assert invoice_row("INV-42", days=5) == "INV-42,4"
""", encoding="utf-8")
    run("git", "add", "batch/fees.py", "test_fees.py")
    run("git", "commit", "-qm", "Restore the rate and pin both results for day five")
    details = check("test_fees.py", 0, 3, ("0 red",))
    if "not compared: LATE_FEE" in details or "not checked in this run:" in details:
        raise RuntimeError(details)
    print("LATE_FEE | after repair   | confirmed (4 vs 4)       | exit 0")


def main() -> int:
    py = sys.executable
    # Git hooks can pass the caller's repository through the environment.
    git_local_vars = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).splitlines()
    excluded = set(git_local_vars) | {"PYTEST_ADDOPTS", "PYTEST_PLUGINS"}
    env = {name: value for name, value in os.environ.items() if name not in excluded}
    env["PYTHONDONTWRITEBYTECODE"] = "1"  # Each run must see the current single-digit edit.
    with tempfile.TemporaryDirectory(prefix="flowguard-demo-") as folder:
        root = Path(folder)

        def run(*args: str, cwd: Path = root, check: bool = True) -> subprocess.CompletedProcess[str]:
            return subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, check=check)

        for folder, source in (("checkout", CHECKOUT), ("batch", BATCH_EXPORT)):
            runtime = root / folder
            runtime.mkdir()
            (runtime / "__init__.py").write_text("", encoding="utf-8")
            (runtime / "fees.py").write_text(source, encoding="utf-8")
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
        baseline = run(py, "-m", "pytest", "-q", "test_fees.py", check=False)

        (root / "batch" / "fees.py").write_text(DRIFTED_EXPORT, encoding="utf-8")
        checkout = run(py, "-c", "from fees import invoice_total; print(invoice_total(100, days=5))",
                       cwd=root / "checkout")
        batch = run(py, "-c", 'from fees import invoice_row; print(invoice_row("INV-42", days=5))',
                    cwd=root / "batch")

        native = run(py, "-m", "pytest", "-q", "-p", "no:flowguard.intent.plugin", "test_fees.py", check=False)
        guarded = run(py, "-m", "pytest", "-q", "test_fees.py", check=False)
        receipt = run(py, "-m", "flowguard", "show", "--last", check=False)

        print("Checkout total for a subtotal of 100 at 5 days:", checkout.stdout.strip())
        print("Offline CSV row for the same invoice:", batch.stdout.strip())
        for label, result in (("Unchanged baseline with FlowGuard", baseline),
                              ("Native pytest after the edit", native),
                              ("Same tests with FlowGuard after the edit", guarded),
                              ("Full FlowGuard receipt after the edit", receipt)):
            print(f"\n=== {label} (exit {result.returncode}) ===")
            print(result.stdout.strip())
        compact = ("2 passed", "red: ledger:", "(batch/fees.py:safe_parse_days:Exception)",
                   "more: python -m flowguard show --last")
        # 7.0 compares only agreements: nothing about the unmarked helper's calls, and every agreement was checked.
        absent = ("changed:", "not compared:", "not checked in this run:")
        full = ("red: ledger:", "red: same LATE_FEE: on days=5:",
                "checkout/fees.py:late_fee returns 4", "batch/fees.py:export_fee returns 6")
        if (checkout.stdout.strip() == "104" and batch.stdout.strip() == "INV-42,6"
                and baseline.returncode == 0 and "2 passed" in baseline.stdout and "0 red" in baseline.stdout
                and native.returncode == 0 and "2 passed" in native.stdout and guarded.returncode == 1
                and all(part in guarded.stdout for part in compact)
                and not any(part in guarded.stdout + receipt.stdout for part in absent)
                and receipt.returncode == 0 and all(part in receipt.stdout for part in full)):
            compare_ci_runs(root, run)
            return 0
        print(baseline.stderr + native.stderr + guarded.stderr + receipt.stderr, end="", file=sys.stderr)
        print("The demo did not reproduce the expected test results and FlowGuard findings.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
