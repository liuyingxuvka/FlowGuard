"""Compare exact public demonstration blocks without timing them."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

work, probe = map(Path, sys.argv[1:3])
expected_tree = (work / 'r6-validation/count-repair-tree').read_text().strip()
product = work / 'FlowGuard'
reference = work / 'reference-7.0.0'
tools = [
    ('v7.0.0', reference / 'venv311/bin/python', reference / 'source/examples/fee-drift-demo/run_demo.py'),
    ('provisional-current', work / 'venv/bin/python', probe / 'candidate-demo.py'),
]
scenarios = ('Unchanged baseline with FlowGuard', 'Same tests with FlowGuard after the edit')


def checked_tree():
    result = subprocess.check_output(['git', 'write-tree'], cwd=product, text=True).strip()
    assert result == expected_tree
    subprocess.run(['git', 'diff', '--quiet'], cwd=product, check=True)


def shape(stdout, section):
    expression = r'^=== ' + re.escape(section) + r' \(exit ([0-9]+)\) ===$'
    marker = re.search(expression, stdout, re.MULTILINE)
    assert marker, section
    following = stdout[marker.end():]
    section_end = re.search(r'^=== ', following, re.MULTILINE)
    output = following[: section_end.start() if section_end else len(following)].splitlines()
    starting = next(index for index, line in enumerate(output) if line.startswith('FlowGuard '))
    block = []
    for line in output[starting:]:
        if not line.strip() or re.match(r'^=|^[0-9]+ passed', line):
            break
        block.append(line)
    kinds = [line.partition(':')[0] for line in block[1:]]
    full_block = '\n'.join(block) + '\n'
    stable_heading = re.sub(r'; [0-9.]+ s$', '', block[0])
    content = '\n'.join([stable_heading, *block[1:]]) + '\n'
    return dict(exit=int(marker[1]), lines=len(block), red_lines=kinds.count('red'), line_kinds=kinds,
                raw_bytes=len(full_block.encode('utf-8')), without_duration_field_bytes=len(content.encode('utf-8')),
                has_tests_line='tests' in kinds)


def run_demo(label, python, script):
    isolated = probe / label
    for name in ('run', 'tmp', 'home', 'cache', 'config'):
        (isolated / name).mkdir(parents=True)
    env = dict(os.environ, HOME=str(isolated / 'home'), TMPDIR=str(isolated / 'tmp'), XDG_CACHE_HOME=str(isolated / 'cache'),
               XDG_CONFIG_HOME=str(isolated / 'config'), GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
               LC_ALL='C.UTF-8', PYTHONUTF8='1')
    argv = [str(python), '-I', '-B', str(work / 'baseline/reap-processes.py'),
            '--receipt', str(isolated / 'reaper.receipt'), '--', str(python), '-I', '-B', str(script)]
    result = subprocess.run(argv, cwd=isolated / 'run', env=env, capture_output=True, text=True, check=False)
    (isolated / 'stdout.log').write_text(result.stdout, encoding='utf-8')
    (isolated / 'stderr.log').write_text(result.stderr, encoding='utf-8')
    assert result.returncode == 0, (label, result.returncode, result.stderr)
    return dict(demo_exit=result.returncode, script_sha256=hashlib.sha256(script.read_bytes()).hexdigest(),
                clean=shape(result.stdout, scenarios[0]), edited=shape(result.stdout, scenarios[1]))


checked_tree()
observed = {label: run_demo(label, py, script) for label, py, script in tools}
checked_tree()
assert observed['v7.0.0']['clean']['lines'] == observed['provisional-current']['clean']['lines'] == 1
assert observed['v7.0.0']['edited']['red_lines'] == 1
candidate = observed['provisional-current']['edited']
assert candidate['red_lines'] == 2 and candidate['lines'] == 3 and not candidate['has_tests_line']
receipt = dict(snapshot=expected_tree, frozen_candidate_gate=False,
               shape='Count the FlowGuard block; record raw bytes and bytes without the trailing duration field.',
               results=observed)
(probe / 'demo-comparison.json').write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n')
print({version: {scenario: {key: row[scenario][key] for key in ('lines', 'red_lines', 'exit')}
                 for scenario in ('clean', 'edited')} for version, row in observed.items()})
