"""SQLite map failures leave the application's ordinary pytest behavior intact."""
from contextlib import closing
import os
import re
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from flowguard.structure import store
from tests._pure_helpers import git, write
from tests.intent_engine import _cli_fixture as cli
from tests.intent_engine.test_plugin import run


DISK_FULL = """\
from pathlib import Path
import sqlite3
from flowguard.structure import store

class FullDisk(sqlite3.Connection):
    def execute(self, sql, *args):
        if sql.lstrip().startswith(FAIL_SQL):
            raise sqlite3.OperationalError('database or disk is full')
        return super().execute(sql, *args)

    def executemany(self, sql, *args):
        if sql.lstrip().startswith(FAIL_SQL):
            raise sqlite3.OperationalError('database or disk is full')
        return super().executemany(sql, *args)

original_connect = sqlite3.connect
def connect(*args, **kwargs):
    if not kwargs.get('uri') and Path(args[0]).name == FAIL_CACHE:
        kwargs['factory'] = FullDisk
    return original_connect(*args, **kwargs)
sqlite3.connect = connect
"""


def disk_full(database, statement):
    return f'FAIL_CACHE = {database!r}\nFAIL_SQL = {statement!r}\n' + DISK_FULL


def repository(root, files=1, functions=1):
    for index in range(files):
        write(root, f'app/m{index}.py', ''.join(
            f'def func_{index}_{n}(value): return value + {n}\n' for n in range(functions)))
    write(root, 'test_app.py', """\
from pathlib import Path
from app.m0 import func_0_0

def test_application_result():
    observed = func_0_0(17)
    Path('effect.txt').write_text(str(observed))
    assert observed == 17
""")
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(root, '.gitignore', '__pycache__/\n.pytest_cache/\nreport.xml\neffect.txt\n')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'initial source')
    return root / '.flowguard/cache/map.sqlite'


def edit(root):
    for path in (root / 'app').glob('*.py'):
        path.write_text(path.read_text().replace('value + ', 'value + 0 + '))


def map_contents(path):
    with closing(sqlite3.connect(path)) as con:
        return [con.execute(sql).fetchall() for sql in (
            'SELECT path, sha FROM file ORDER BY path',
            'SELECT id, fp FROM node ORDER BY id',
            'SELECT src, dst, kind, file FROM edge ORDER BY src, dst, kind, file',
            'SELECT node, last, file FROM unres ORDER BY node, last, file',
        )]


@pytest.mark.parametrize('files,functions,limit', [(4, 120, 300), (26, 1, 25)])
def test_incremental_map_batches_each_dynamic_binding(tmp_path, monkeypatch, capsys, files, functions, limit):
    path = repository(tmp_path, files, functions)
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    assert cli.main(['check', '--static'], cwd=tmp_path) == 0
    edit(tmp_path)
    real_connect = sqlite3.connect

    def limited(*args, **kwargs):
        con = real_connect(*args, **kwargs)
        con.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, limit)
        return con

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', limited)
        store.build(tmp_path, workers=1)
    expected = tmp_path / 'fresh.sqlite'
    store.build(tmp_path, expected, workers=1)
    assert map_contents(path) == map_contents(expected)
    # Set the same limit inside both command subprocesses. Check a changed map, rather
    # than a map that the direct equality check above already refreshed.
    limit_code = f"""\
import sqlite3
real_connect = sqlite3.connect
def limited(*args, **kwargs):
    con = real_connect(*args, **kwargs)
    con.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, {limit})
    return con
sqlite3.connect = limited
"""
    edit(tmp_path)
    assert cli.main(['check', '--static'], cwd=tmp_path, before_main=limit_code) == 0
    edit(tmp_path)
    write(tmp_path, 'conftest.py', limit_code)
    result = run(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr


def map_red(root, result, *, message, size, database='map.sqlite'):
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'INTERNALERROR' not in result.stdout, result.stdout + result.stderr
    title, *rows = cli.block(result)
    prefix = f'red: map checks: .flowguard/cache/{database}:'
    red, = [line for line in rows if line.startswith('red: ')]
    assert re.search(r': 1 red(?:;|,)', title) and red.startswith(prefix), (title, rows)
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    overflow = '... more: python -m flowguard show --last'
    assert red.removesuffix(overflow).endswith(' -> rerun after correction'), red
    if red.endswith(overflow):
        receipt = cli.last(root)
        assert title in receipt, receipt
        red, = [line for line in receipt.splitlines() if line.startswith('red: ')]
        assert red.startswith(prefix) and red.endswith(' -> rerun after correction'), red
    assert message in red and f'{size} bytes' in red, red
    assert re.search(r'\b\d+ bytes free on its filesystem', red), red
    return red


@pytest.mark.parametrize('broken', ['corrupt', 'first-write', 'task-start'])
def test_bad_cache_does_not_replace_the_projects_test_outcomes(tmp_path, broken):
    path = repository(tmp_path)
    database = 'task.sqlite' if broken == 'task-start' else 'map.sqlite'
    if broken == 'corrupt':
        path.parent.mkdir(parents=True)
        invalid = os.urandom(4096)
        path.write_bytes(invalid)
        message = 'file is not a database'
    else:
        write(tmp_path, 'conftest.py', disk_full(database, 'CREATE TABLE IF NOT EXISTS main.meta'))
        message = 'database or disk is full'
    one_test = run(tmp_path)
    assert '1 passed' in one_test.stdout, one_test.stdout + one_test.stderr
    map_red(tmp_path, one_test, message=message, size=4096 if broken == 'corrupt' else 0, database=database)

    write(tmp_path, 'test_secondary.py', """\
from pathlib import Path
from app.m0 import func_0_0

def test_genuine_failure():
    observed = func_0_0(23)
    Path('effect.txt').write_text(Path('effect.txt').read_text() + ' ' + str(observed))
    assert observed == 19
""")
    outcomes = []
    for plugin in (False, True):
        result = run(tmp_path, '-p', 'no:cacheprovider', '--junitxml=report.xml', plugin=plugin)
        assert result.returncode == 1 and '1 failed, 1 passed' in result.stdout, result.stdout + result.stderr
        assert 'test_secondary.py::test_genuine_failure' in result.stdout
        cases = ET.parse(tmp_path / 'report.xml').findall('.//testcase')
        outcomes.append([(case.get('classname'), case.get('name'), [child.tag for child in case])
                         for case in cases if case.get('classname') != 'flowguard'])
        assert (tmp_path / 'effect.txt').read_text() == '17 23'
    assert outcomes[0] == outcomes[1] == [
        ('test_app', 'test_application_result', []), ('test_secondary', 'test_genuine_failure', ['failure']),
    ]
    if broken == 'corrupt':
        assert path.read_bytes() == invalid


def test_new_task_names_the_corrupt_file_and_requires_manual_removal(tmp_path, capsys):
    path = repository(tmp_path)
    path.parent.mkdir(parents=True)
    invalid = os.urandom(4096)
    path.write_bytes(invalid)
    assert cli.main(['new-task'], cwd=tmp_path) == 2
    error = capsys.readouterr().err
    assert '.flowguard/cache/map.sqlite: cache format could not be read: file is not a database' in error
    assert ('delete .flowguard/cache/map.sqlite (rebuilt on the next run; the task start and last runs are in '
            'task.sqlite), then python -m flowguard new-task') in error
    assert path.read_bytes() == invalid
    path.unlink()
    assert cli.main(['new-task'], cwd=tmp_path) == 0


def test_failed_incremental_map_keeps_the_last_snapshot_and_one_diagnostic(tmp_path, capsys):
    path = repository(tmp_path)
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    store.build(tmp_path, workers=1)
    before, size = map_contents(path), path.stat().st_size
    edit(tmp_path)
    fail = disk_full('map.sqlite', 'INSERT OR REPLACE INTO node')
    assert cli.main(['check', '--static'], cwd=tmp_path, before_main=fail) == 2
    error = capsys.readouterr().err
    assert 'database or disk is full' in error and 'store app/m0.py' in error
    assert map_contents(path) == before

    write(tmp_path, 'conftest.py', fail)
    result = run(tmp_path)
    assert '1 passed' in result.stdout, result.stdout + result.stderr
    line = map_red(tmp_path, result, message='database or disk is full', size=size)
    assert 'store app/m0.py' in line
    assert 'no partial build was accepted' in cli.last(tmp_path)
    assert 'not run: same-name and rule-home comparisons, writers agreements' in cli.last(tmp_path)
    assert map_contents(path) == before
