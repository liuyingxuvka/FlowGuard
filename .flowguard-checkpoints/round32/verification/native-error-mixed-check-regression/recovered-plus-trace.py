from pathlib import Path
import hashlib
import json
import os
import sqlite3
import subprocess
import sys

proof, previous, current = map(Path, sys.argv[1:4])


def run(source, root, module, args, env):
    init = ('import runpy, sys; sys.path.insert(0,sys.argv.pop(1)); '
            'runpy.run_module(sys.argv.pop(1),run_name="__main__",alter_sys=True)')
    return subprocess.run([sys.executable, '-I', '-c', init, str(source), module, *args], cwd=root,
                          env=env, capture_output=True, text=True, timeout=80)


def rows(root):
    path = root / '.flowguard/cache/task.sqlite'
    with sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True) as con:
        result = con.execute("SELECT k, v FROM meta WHERE k LIKE 'last_lines%' ORDER BY k").fetchall()
    return dict(result)


def git(root, *args):
    subprocess.run(['git', *args], cwd=root, check=True, capture_output=True, text=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME='Synthetic', GIT_AUTHOR_EMAIL='synthetic@example.invalid',
                            GIT_COMMITTER_NAME='Synthetic', GIT_COMMITTER_EMAIL='synthetic@example.invalid'))


def fixture(root):
    root.mkdir()
    (root / 'app.py').write_text('''# flowguard: same SCALE ref
def reference(value: int) -> int:
    return value * 2


# flowguard: same SCALE
def copy(value: int) -> int:
    return value * 2
''')
    (root / 'test_values.py').write_text('''from app import reference

def test_first():
    assert reference(3) == 6

def test_second():
    assert reference(4) == 8

def test_third():
    assert reference(5) == 10
''')
    (root / 'conftest.py').write_text('''import os

def pytest_runtest_logreport(report):
    if os.environ.get('FG_PARTIAL_PROBE') and report.nodeid.endswith('test_second') and report.when == 'teardown':
        raise RuntimeError('synthetic teardown hook failed')
''')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n')
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n')
    git(root, 'init', '-q')
    git(root, 'add', '--all')
    git(root, 'commit', '-qm', 'Seed synthetic fee copies and tests')


def case(source, tag):
    root = proof / tag
    fixture(root)
    args = ['-q', '-p', 'flowguard.intent.plugin']
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONNOUSERSITE='1', TMPDIR=str(proof))
    seed = run(source, root, 'pytest', args, env)
    assert seed.returncode == 0, seed.stdout + seed.stderr
    before = rows(root)
    original = (root / 'app.py').read_text()
    content = 'return value * 3'.join(original.rsplit('return value * 2', 1))
    (root / 'app.py').write_text(content)
    probe = run(source, root, 'pytest', args, dict(env, FG_PARTIAL_PROBE='1'))
    (root / 'captured.log').write_text(probe.stdout + probe.stderr)
    shown = run(source, root, 'flowguard', ['show', '--last'], env)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    (root / 'saved-report.log').write_text(shown.stdout + shown.stderr)
    lines = probe.stdout.splitlines()
    headings = [line for line in lines if line.startswith('FlowGuard ')]
    assert len(headings) == 1 and 'synthetic teardown hook failed' in probe.stdout
    after = rows(root)
    count = {
        'exit': probe.returncode,
        'native_internalerror': any(line.startswith('INTERNALERROR>') for line in lines),
        'reported_input_copy_disagreement': any(line.startswith('red: same SCALE:') for line in lines),
        'saved_report_copy_disagreement': 'red: same SCALE:' in shown.stdout,
        'saved_native_tear_down_trace': 'synthetic teardown hook failed' in shown.stdout,
        'header_has_source_baseline': '(since ' in headings[0] and '(no baseline' not in headings[0],
        'header_has_2_of_3': '2 of 3 selected tests ran' in headings[0],
        'saved_prior_raw_receipt_matches': all(after.get(key) == value for key, value in before.items()),
        'full_receipts_before': len(before),
        'more_receipts_after': len(after) > len(before),
    }
    return count


result = {'accepted': case(previous, 'accepted'), 'candidate': case(current, 'candidate')}
for record in result.values():
    assert record['native_internalerror'] and record['header_has_2_of_3'], result
assert result['accepted']['exit'] == 1
fixed = result['candidate']
assert fixed['exit'] == 3, result
assert fixed['header_has_source_baseline'], result
assert fixed['reported_input_copy_disagreement'] and fixed['saved_report_copy_disagreement'], result
assert fixed['saved_native_tear_down_trace'], result
assert fixed['saved_prior_raw_receipt_matches'] and fixed['more_receipts_after'], result
print(json.dumps(result, indent=2))
