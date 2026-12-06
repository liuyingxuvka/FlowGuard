"""Incremental relinking follows dependencies and agrees with a full build."""
from contextlib import closing
import re

from flowguard.structure import build
from tests._pure_helpers import _INJECTED_CLI, _INJECTED_SERVICE, _INJECTED_STORE, git, write
from tests.intent_engine import _cli_fixture as cli
from tests.intent_engine.test_plugin import run


def test_a_class_in_each_module_does_not_make_every_module_a_relink_owner(tmp_path):
    root, database = tmp_path / 'project', tmp_path / 'map.sqlite'
    for index in range(30):
        methods = ''.join(f'def report_{n}(item): return item.label == "ready"\n' for n in range(5))
        write(root, f'panel_{index}.py', f'class Panel{index}:\n    def __init__(self, value):\n        self.label = value\n\n' + methods)
    with closing(build(root, database, workers=1)) as graph:
        assert graph.stats['linked'] == 30
    edited = root / 'panel_0.py'
    edited.write_text(edited.read_text().replace('== "ready"', '!= "ready"', 1))
    with closing(build(root, database, workers=1)) as graph:
        assert graph.stats['parsed'] == 1
        assert graph.stats['linked'] == 1
    from tests.intent_engine.test_task_cache import rows
    assert rows(database.with_name('task.sqlite'), 'SELECT file, count(*) FROM site_history GROUP BY file') == [('panel_0.py', 5)]


def _facts(graph):
    return {table: set(graph.con.execute(f'SELECT * FROM {table}')) for table in ('edge', 'unres', 'site')}


def test_injected_edits_and_reexports_relink_the_same_facts_as_a_clean_build(tmp_path):
    root = tmp_path / 'project'
    incremental = tmp_path / 'incremental.sqlite'
    complete = tmp_path / 'complete.sqlite'
    store, service, entry = 'notes/store.py', 'notes/service.py', 'notes/entry.py'
    other, facade = 'notes/other.py', 'notes/__init__.py'
    other_code = _INJECTED_STORE.replace('NoteStore', 'OtherStore')
    write(root, store, _INJECTED_STORE)
    write(root, service, _INJECTED_SERVICE)
    write(root, entry, _INJECTED_CLI)
    write(root, other, other_code)
    write(root, facade, 'from .service import NoteService as OpenService\n')
    write(root, 'launch.py', 'from notes.entry import main\ndef launch(): return main()\n')
    with closing(build(root, incremental, workers=1)):
        pass
    with closing(build(root, complete, workers=1)):
        pass

    build_other = _INJECTED_CLI.replace('notes.store', 'notes.other').replace('NoteStore', 'OtherStore')
    facing = ('from notes import OpenService\nfrom notes.other import OtherStore\n\n'
              'def main():\n    service = OpenService(OtherStore("notes.json"))\n    service.submit("one", "entry")\n')
    phases = [
        ('other store', entry, build_other),
        ('provider method renamed', other, other_code.replace('def save(', 'def persist(')),
        ('provider method restored', other, other_code),
        ('original store restored', entry, _INJECTED_CLI),
        ('unknown store', entry, _INJECTED_CLI.replace('def main():', 'def main(store):').replace('NoteStore("notes.json")', 'store')),
        ('service method renamed', service, _INJECTED_SERVICE.replace('def add(', 'def submit(')),
        ('constructor through package alias', entry, facing),
        ('no constructor', entry, 'def main(): return None\n'),
        ('new alias construction', entry, facing.replace('OpenService', 'OpenService as BeginService', 1).replace('= OpenService(', '= BeginService(')),
        ('constructor source removed', entry, None),
    ]
    for name, path, source in phases:
        if source is None:
            (root / path).unlink()
        else:
            write(root, path, source)
        with closing(build(root, incremental, workers=1)) as changed, closing(build(root, complete, force=True, workers=1)) as full:
            actual, expected = _facts(changed), _facts(full)
            for table, rows in expected.items():
                assert actual[table] == rows, (name, table, sorted(rows - actual[table]), sorted(actual[table] - rows))


def test_module_view_caps_the_callers_and_full_lists_every_member(tmp_path, capsys):
    write(tmp_path, 'shared.py', 'def common(value): return value\n')
    for index in range(60):
        write(tmp_path, f'user_{index:02}.py', 'from shared import common\ndef invoke(): return common(1)\n')
    write(tmp_path, 'pyproject.toml', '[tool.flowguard]\nscreen_lines = 12\n')
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'modular fixture')
    assert cli.main(['show', 'shared.py'], cwd=tmp_path) == 0
    limited = capsys.readouterr().out.splitlines()
    assert len(limited) <= 12, limited
    assert limited[-1].endswith('python -m flowguard show shared.py --full lists them all')
    assert cli.main(['show', 'shared.py', '--full'], cwd=tmp_path) == 0
    full = capsys.readouterr().out.splitlines()
    assert sum(line.startswith('called by user_') for line in full) == 60


def test_reexport_importers_still_all_relink_when_the_package_changes(tmp_path):
    root, database = tmp_path / 'project', tmp_path / 'map.sqlite'
    write(root, 'settings/__init__.py', 'LIMIT = 1\n')
    for index in range(10):
        write(root, f'app_{index}.py', 'from settings import LIMIT\ndef read(): return LIMIT\n')
    with closing(build(root, database, workers=1)) as graph:
        assert graph.stats['linked'] == 11
    write(root, 'settings/__init__.py', 'LIMIT = 2\n')
    with closing(build(root, database, workers=1)) as graph:
        assert graph.stats['parsed'] == 1
        assert graph.stats['linked'] == 11


def test_last_run_timing_reports_the_map_builds_actual_work(tmp_path):
    root = tmp_path / 'project'
    write(root, 'shared.py', 'def common(value): return value + 1\n')
    write(root, 'caller.py', 'from shared import common\ndef invoke(): return common(1)\n')
    write(root, 'test_app.py', 'from caller import invoke\ndef test_app(): assert invoke() == 3\n')
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath=["."]\n')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'modular fixture')
    assert cli.main(['new-task'], cwd=root) == 0
    independent = tmp_path / 'independent.sqlite'
    for database in (None, independent):
        with closing(build(root, database, workers=1)):
            pass
    write(root, 'shared.py', 'def common(value): return value + 2\n')
    with closing(build(root, independent, workers=1)) as graph, closing(
            build(root, tmp_path / 'complete.sqlite', force=True, workers=1)) as full:
        assert graph.stats['parsed'] == 1 and graph.stats['linked'] == 1, graph.stats
        assert _facts(graph) == _facts(full)
        counts = graph.stats['parsed'], graph.stats['linked']
    result = run(root)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    last = cli.last(root)
    assert re.search(rf'time: .*\bmap [0-9.]+ s \({counts[0]} parsed, {counts[1]} linked\)', last), last


def test_a_body_edit_that_changes_an_environment_wrapper_relinks_its_callers(tmp_path):
    root, database = tmp_path / 'project', tmp_path / 'incremental.sqlite'
    wrapper = 'import os\n\ndef option(name):\n    return os.getenv(name)\n'
    write(root, 'options.py', wrapper)
    write(root, 'app.py', 'from options import option\n\ndef read():\n    return option("APP_OPTION")\n')
    with closing(build(root, database, workers=1)) as graph:
        before = graph.con.execute('SELECT tok FROM post JOIN tok USING(tid) JOIN node USING(nid) WHERE id=?',
                                   ('app:read',)).fetchall()
        assert ('env:APP_OPTION',) in before
    write(root, 'options.py', wrapper.replace('os.getenv(name)', 'os.getenv("DEFAULT_OPTION")'))
    with closing(build(root, database, workers=1)) as graph, closing(
            build(root, tmp_path / 'complete.sqlite', force=True, workers=1)) as full:
        assert (graph.stats['parsed'], graph.stats['linked']) == (1, 2)
        assert _facts(graph) == _facts(full)
        query = 'SELECT tok FROM post JOIN tok USING(tid) JOIN node USING(nid) WHERE id=?'
        actual = graph.con.execute(query, ('app:read',)).fetchall()
        assert ('env:APP_OPTION',) not in actual
        assert set(actual) == set(full.con.execute(query, ('app:read',)))


def test_a_constant_reordered_before_its_input_relinks_the_consuming_sites(tmp_path):
    root, database = tmp_path / 'project', tmp_path / 'incremental.sqlite'
    write(root, 'limits.py', 'LIMIT = 7\nALLOWED = LIMIT\n')
    write(root, 'app.py', 'from limits import ALLOWED\n\ndef accept(value):\n    return value < ALLOWED\n')
    with closing(build(root, database, workers=1)) as graph:
        before = _facts(graph)['site']
        assert before
    write(root, 'limits.py', 'ALLOWED = LIMIT\nLIMIT = 7\n')
    with closing(build(root, database, workers=1)) as graph, closing(
            build(root, tmp_path / 'complete.sqlite', force=True, workers=1)) as full:
        assert (graph.stats['parsed'], graph.stats['linked']) == (1, 2)
        facts = _facts(graph)
        assert facts == _facts(full)
        assert facts['site'] != before
