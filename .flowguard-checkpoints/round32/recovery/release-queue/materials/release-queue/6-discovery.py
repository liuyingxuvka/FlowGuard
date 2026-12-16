"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = '726066134a47f8ccb0e064d0964f8fd7d5b97eeb'
TREE = '82d49db7aaa20ddc5f7a7c2bc5358e5b81786275'
EDITS = {'README.md': (False, [(86, 87, 'With FlowGuard enabled, both ordinary tests still pass. Its additional check fails (exit `1`). The report shows the fee mismatch and the broad fallback.\n')]), 'README.zh-CN.md': (False, [(86, 87, '开启 FlowGuard 后，两个普通测试依然通过。新增的检查失败了（退出码 `1`）。报告指出费率不一致和异常捕获过宽。\n')]), 'examples/fee-drift-demo/run_demo.py': (False, [(87, 89, '        ordinary = run(py, "-m", "pytest", "-q", "--color=no", "-p", "no:flowguard.intent.plugin", tests.name)\n        guarded = run(py, "-m", "pytest", "-q", "--color=no", tests.name, check=False)\n'), (141, 142, '        baseline = run(py, "-m", "pytest", "-q", "--color=no", check=False)\n'), (149, 151, '        native = run(py, "-m", "pytest", "-q", "--color=no", "-p", "no:flowguard.intent.plugin", check=False)\n        guarded = run(py, "-m", "pytest", "-q", "--color=no", check=False)\n'), (161, 161, '        # The failing guard test also prints a traceback. Count only the closing report.\n        _, heading, report = guarded.stdout.rpartition("\\nFlowGuard ")\n'), (166, 167, '                and baseline.returncode == 0 and "3 passed" in baseline.stdout and "0 red" in baseline.stdout\n'), (168, 170, '                and "1 failed, 2 passed" in guarded.stdout\n                and "FAILED tests/test_flowguard_intent.py::test_flowguard_intent" in guarded.stdout\n                and "partial run" not in baseline.stdout + guarded.stdout\n                and heading and "2 red" in report.partition("\\n")[0] and all(part in report for part in findings)\n                and sum(line.startswith("red: ") for line in report.splitlines()) == 2\n')]), 'tests/test_public_docs.py': (False, [(254, 255, '                            env=dict(os.environ, PYTHONPATH=str(ROOT), PY_COLORS="1", COLUMNS="45"),\n                            capture_output=True, text=True)\n'), (257, 257, '    baseline, rest = shown.split("=== Native pytest after the edit (exit 0) ===", 1)\n    native, guarded = rest.split("=== Same tests with FlowGuard after the edit (exit 1) ===", 1)\n    assert "=== Unchanged baseline with FlowGuard (exit 0) ===" in baseline\n    assert \'3 passed\' in baseline and \'2 passed\' in native\n    assert \'1 failed, 2 passed\' in guarded\n    assert \'FAILED tests/test_flowguard_intent.py::test_flowguard_intent\' in guarded\n    for section, count in ((baseline, 0), (guarded, 2)):\n        lines = section.strip().splitlines()\n        start, = [i for i, text in enumerate(lines) if text.startswith(\'FlowGuard \') and \'(since \' in text]\n        assert len(lines[start:]) == count + 1\n        assert \'partial run\' not in lines[start] and f\'{count} red\' in lines[start]\n        assert all(line.startswith(\'red: \') for line in lines[start + 1:])\n')])}


def git(*args, data=None):
    return subprocess.check_output(['git', *args], input=data, env=env)


with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'))
    git('read-tree', BASE)
    for path, (create, parts) in EDITS.items():
        if parts is None:
            git('update-index', '--force-remove', '--', path)
            continue
        lines = [] if create else git('show', BASE + ':' + path).decode('utf-8').splitlines(keepends=True)
        for start, end, replacement in reversed(parts):
            lines[start:end] = [replacement]
        blob = git('hash-object', '-w', '--stdin', data=''.join(lines).encode('utf-8')).decode().strip()
        git('update-index', '--add', '--cacheinfo', '100644', blob, path)
    got = git('write-tree').decode().strip()
    if got != TREE:
        raise SystemExit('Tree mismatch')
    print(got)
