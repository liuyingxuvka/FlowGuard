"""Last-run diagnostics distinguish observed calls from untested edits."""
import time

from flowguard.intent import cache
from flowguard.intent.config import load_config
from tests._pure_helpers import git, write
from tests.intent_engine._cli_fixture import last, main
from tests.intent_engine.test_session_finish import _pytest


def project(root, files):
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n')
    write(root, '.gitignore', '.flowguard/cache/\n__pycache__/\n')
    for name, text in files.items():
        write(root, name, text)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'previous project')


def test_uncalled_changes_are_reported_for_the_selected_tests(tmp_path):
    project(tmp_path, {
        'calc.py': 'def live(x): return x + 1\ndef uncalled(x): return x * 2\n',
        'tests/test_calc.py': '''\
from calc import live, uncalled

def test_live():
    assert live(2) == 4

def test_other():
    assert uncalled(2) == 6
''',
    })
    write(tmp_path, 'calc.py', 'def live(x): return x + 2\ndef uncalled(x): return x * 3\n')
    result = _pytest(tmp_path, '-k', 'test_live')
    assert result.returncode == 0, result.stdout + result.stderr
    block = [line for line in result.stdout.splitlines() if line.startswith('not compared:')]
    assert len(block) == 1 and '1 changed function ran in no test' in block[0]
    assert 'uncalled' not in block[0]
    saved = last(tmp_path)
    assert 'not compared: uncalled (calc.py:2)' in saved
    assert 'ran in no test of this run' in saved
    assert 'changed: live (calc.py:1)' in saved
    result = _pytest(tmp_path)
    assert result.returncode == 0
    assert 'changed function ran in no test' not in result.stdout


def test_full_last_run_lists_tests_where_a_refused_method_ran(tmp_path, capsys):
    original = '''\
class Store:
    # flowguard: same ACTIVE
    def active(self):
        return 2
'''
    project(tmp_path, {
        'jobs.py': original,
        'tests/test_jobs.py': 'from jobs import Store\ndef test_jobs(): assert Store().active() == 3\n',
    })
    write(tmp_path, 'jobs.py', original.replace('return 2', 'return 3'))
    result = _pytest(tmp_path)
    assert result.returncode == 0
    assert 'test_jobs.py::test_jobs' not in last(tmp_path)
    assert main(['show', '--last', '--full'], cwd=tmp_path) == 0
    full = capsys.readouterr().out
    assert 'ran in 1 test: tests/test_jobs.py::test_jobs' in full
    assert 'FlowGuard did not read its assertions' in full


def test_show_same_lists_current_copy_refusals_and_clears_after_comparison(tmp_path, capsys):
    ref = '# flowguard: same LABEL ref\ndef words(text):\n    return text.strip()\n'
    copy = '# flowguard: same LABEL\ndef preview(text):\n    return text.strip()\n'
    project(tmp_path, {
        'labels.py': ref + '\n' + copy,
        'tests/test_labels.py': 'from labels import words, preview\ndef test_both():\n'
                               '    assert words(" hi ") == preview(" hi ") == "hi"\n',
    })
    edited = 'def decorate(text):\n    try:\n        return text.strip()\n    except AttributeError:\n        raise\n\n'
    write(tmp_path, 'labels.py', edited + ref + '\n' + copy.replace('text.strip()', 'decorate(text)'))
    assert _pytest(tmp_path).returncode == 0
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    assert 'copies not compared in the last run:' in output
    assert 'labels.py:' in output and 'preview' in output and 'holds a try statement' in output

    cfg = load_config(tmp_path)
    with cache.task_writer(cfg) as connection:
        cache.stamp_start(connection, cache.PARTIAL, time.time(), 'pytest', ())
    saved = last(tmp_path).splitlines()
    receipts = [line for line in saved if 'did not report' in line or 'last run:' in line]
    assert len(receipts) == 2 and 'did not report' in receipts[0], saved
    assert 'last run: pytest at ' in receipts[1]
    assert any('holds a try statement' in line for line in saved)
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert capsys.readouterr().out == output

    write(tmp_path, 'labels.py', ref + '\n' + copy.replace('text.strip()', 'text.strip(" ")'))
    assert _pytest(tmp_path, '-k', 'test_both').returncode == 0
    saved = last(tmp_path)
    assert 'last run: partial pytest at ' in saved and 'did not report' not in saved
    assert 'holds a try statement' in saved
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert 'copies not compared in the last run:' not in capsys.readouterr().out

    assert _pytest(tmp_path).returncode == 0
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert 'copies not compared in the last run:' not in capsys.readouterr().out
