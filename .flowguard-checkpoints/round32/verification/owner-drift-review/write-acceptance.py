"""Capture the exact committed U13a gate from its saved receipts."""
import json
from pathlib import Path
import re
import subprocess
import sys

work = Path(sys.argv[1]).resolve(strict=True)
expected_tree = sys.argv[2]
v = work / 'u13a-validation'
repo = work / 'FlowGuard'
parent = (v / 'parent.commit').read_text().strip()
commit = (v / 'exact-signoff.commit').read_text().strip()


def git(*args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def receipt(name):
    rows = dict(row.split('=', 1) for row in (v / f'{name}.receipt').read_text().splitlines())
    assert rows['child_exit'] == '0' and rows['fully_drained'] == 'True'
    return int(rows['reaped_descendants'])


assert all((v / f'{name}.exit').read_text().strip() == '0' for name in ('start-wrapper', 'ordinary', 'integration'))
assert git('rev-parse', 'HEAD') == commit
assert git('rev-parse', 'HEAD^') == parent
assert git('rev-parse', 'HEAD^{tree}') == expected_tree
assert not git('status', '--porcelain')
refs = dict(row.split('\t')[::-1] for row in git('ls-remote', '--heads', 'origin', 'refs/heads/round32-codex',
                                                'refs/heads/main').splitlines())
assert refs['refs/heads/round32-codex'] == commit
assert refs['refs/heads/main'] == '1978ef770b86001ab427941ea8888c304fefbe3d'
log = (v / 'ordinary.log').read_text()
assert log.splitlines()[0] == f'{parent} {expected_tree}'
flow = re.findall(r'^FlowGuard 7\.0 .*: (0 red[^;\n]*);(?: partial run \((\d+) tests selected\))?', log, re.M)
assert flow
native = (v / 'ordinary.check-output').read_text()
summary = [line for line in native.splitlines() if re.search(r'\b[1-9]\d{3,} passed\b', line)][-1]
native_counts = dict((name, int(count)) for count, name in re.findall(
    r'(\d+) (skipped|deselected|warnings?|subtests passed|unverified|passed)\b', summary))
focused = re.findall(r'\b(\d+) passed\b', (v / 'focused.log').read_text())
assert focused
scoped = json.loads((v / 'final-scoped.json').read_text())
assert scoped['tree'] == expected_tree
assert scoped['independent'] == 'accept'
assert scoped['author_passed'] > 0
record = {
    'accepted_commit': commit,
    'parent': parent,
    'tree': expected_tree,
    'command': ['python', '-m', 'flowguard', 'check'],
    'exit': 0,
    'flowguard_result': flow[-1][0],
    'selected': int(flow[-1][1]) if flow[-1][1] else None,
    'native_counts': native_counts,
    'root_focused_passed': int(focused[-1]),
    'focused_processes_drained': receipt('focused'),
    'whole_processes_drained': receipt('ordinary'),
    'ledger_processes_drained': receipt('ledger'),
    'scoped': scoped,
    'remote_verified': refs,
}
(v / 'acceptance.json').write_text(json.dumps(record, indent=2, ensure_ascii=False) + '\n')
