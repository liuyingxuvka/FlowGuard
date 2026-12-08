"""Round-19 fixed examples, exercised through ordinary project pytest runs.

Each fixture commits the original source before editing it. The project's own
assertions keep passing; observations must reveal the independent difference.
"""
from pathlib import Path
import json
import sqlite3
import re
import subprocess
import sys
import textwrap

import pytest

from tests.intent_engine._cli_fixture import block as _block, display_text as _text, last as _last, main as _flowguard


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True,
                          capture_output=True, text=True, timeout=10).stdout


def _project(root, source, test, *, rule=None):
    (root / 'tests').mkdir(parents=True)
    (root / 'policy.py').write_text(textwrap.dedent(source).lstrip(), encoding='utf-8')
    (root / 'tests/test_case.py').write_text(textwrap.dedent(test).lstrip(), encoding='utf-8')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n.pytest_cache/\n')
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath=["."]\ntestpaths=["tests"]\n'
                                       + ('[tool.flowguard]\nauthority_docs=["policy.txt"]\n' if rule else ''))
    if rule:
        (root / 'policy.txt').write_text('At most three days.\n', encoding='utf-8')
        (root / 'tests/intent').mkdir()
        (root / 'tests/intent/decisions.py').write_text(textwrap.dedent(rule).lstrip(), encoding='utf-8')
        (root / 'tests/test_flowguard_intent.py').write_text(
            'def test_flowguard_intent(request):\n'
            '    from flowguard.intent.plugin import sentinel\n'
            '    sentinel(request.config)\n')
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture baseline')
    return root / 'policy.py'


def _run(root, *options):
    source = str(Path(__file__).resolve().parents[2])
    bootstrap = ('import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; '
                 'raise SystemExit(pytest.main(sys.argv[1:]))')
    return subprocess.run([sys.executable, '-c', bootstrap, source, '-q', '-p', 'flowguard.intent.plugin', *options],
                          cwd=root, capture_output=True, text=True, timeout=30)


def _observations(root):
    with sqlite3.connect(root / '.flowguard/cache/task.sqlite') as connection:
        row = connection.execute("SELECT v FROM meta WHERE k='runtime_observations'").fetchone()
    assert row is not None
    return json.loads(row[0])['items']


def _has_change(text):
    return bool(re.search(r'→|->|(?:change|变)', text, re.I))


def test_fixed_1_a_database_call_is_not_compared_and_never_claims_a_complete_green(tmp_path, capsys):
    policy = _project(tmp_path, '''
        import sqlite3
        # flowguard: same AVAILABLE(stock: count, reserved: count; db, item_id) -> allowed: bool
        def can_hire(db: sqlite3.Connection, item_id: int, stock: int, reserved: int) -> bool:
            db.execute('SELECT id FROM inventory WHERE id=?', (item_id,)).fetchone()
            return stock > reserved
    ''', '''
        import sqlite3
        from policy import can_hire
        def test_native():
            with sqlite3.connect(':memory:') as db:
                db.execute('CREATE TABLE inventory(id INTEGER)')
                db.execute('INSERT INTO inventory VALUES (7)')
                assert can_hire(db, 7, 4, 2) is True
    ''')
    original = policy.read_text()
    policy.write_text(original.replace('stock > reserved', 'stock >= reserved'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    # The connection argument is not JSON: the call is not compared, and says why (4.5, 6.4).
    assert 'not compared: can_hire (policy.py:3) (argument db: Connection is not JSON data) -> not a failure' in text.splitlines(), text
    assert not re.search(r'changed:.*AVAILABLE|AVAILABLE.*classes', text), text
    assert not [item for item in _observations(tmp_path)['items'] if item.get('name') == 'AVAILABLE'], text
    policy.write_text(original)
    reverted = _run(tmp_path)
    assert reverted.returncode == 0, _text(reverted)
    assert 'AVAILABLE' not in _text(reverted), _text(reverted)
    assert _observations(tmp_path)['source_changed'] is False
    assert not _observations(tmp_path)['items']
    compared = _run(tmp_path, '--flowguard-base', 'HEAD')
    compared_text = _text(compared)
    assert compared.returncode == 0, compared_text
    # Nothing changed against HEAD, so nothing is due for a comparison and nothing claims one.
    assert 'AVAILABLE' not in compared_text and not re.search(r'classes，changed', compared_text), compared_text
    report = _observations(tmp_path)
    assert report['source_changed'] is False and report['comparison_requested'] is True
    assert not [item for item in report['items'] if item.get('name') == 'AVAILABLE'], report
    from tests.intent_engine._cli_fixture import main as cli_main
    capsys.readouterr()
    assert cli_main(['--root', str(tmp_path), 'check', '--all', '--base', 'HEAD'], cwd=tmp_path) == 0
    cli_text = _text(capsys.readouterr().out)
    assert not re.search(r'AVAILABLE[^\n]*classes|classes，changed', cli_text), cli_text
    cli_report = _observations(tmp_path)
    assert cli_report['comparison_requested'] and cli_report['source_changed'] is False
    assert not [item for item in cli_report['items'] if item.get('name') == 'AVAILABLE'], cli_report


def test_fixed_2_database_writes_stay_grey_without_replaying_the_effect(tmp_path):
    policy = _project(tmp_path, '''
        import sqlite3
        # flowguard: same COUNTED
        def hire_count(db: sqlite3.Connection, stock: int, reserved: int) -> int:
            db.execute('UPDATE calls SET n=n+1')
            return db.execute('SELECT n FROM calls').fetchone()[0]
    ''', '''
        import sqlite3
        from policy import hire_count
        def test_native():
            with sqlite3.connect(':memory:') as db:
                db.execute('CREATE TABLE calls(n INTEGER)')
                db.execute('INSERT INTO calls VALUES (0)')
                assert hire_count(db, 2, 1) == 1
                assert db.execute('SELECT n FROM calls').fetchone()[0] == 1
    ''')
    policy.write_text(policy.read_text().replace("fetchone()[0]", "fetchone()[0] + 0"))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0, text
    assert 'not compared: hire_count (policy.py:3) (argument db: Connection is not JSON data) -> not a failure' in text.splitlines(), text


def test_fixed_3_old_function_uses_old_module_constant_on_the_recorded_call(tmp_path):
    policy = _project(tmp_path, '''
        GRACE_DAYS = 3
        # flowguard: same STANDING
        def standing(days: int, suspended: bool, owed: int) -> bool:
            return days <= GRACE_DAYS and not suspended and owed <= 20
    ''', '''
        from policy import standing
        def test_native():
            assert standing(0, False, 0) is True
            assert standing(5, False, 0) in (True, False)
    ''')
    policy.write_text(policy.read_text().replace('GRACE_DAYS = 3', 'GRACE_DAYS = 7'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0, text
    # The baseline runs with its own GRACE_DAYS = 3, the current source with 7: only days=5 differs.
    assert ('changed: standing (policy.py:3): (days=5, suspended=False, owed=0) was False, now True; 1/2 inputs differ '
            '-> if you meant it, say so') in text.splitlines(), text
    item = next(item for item in _observations(tmp_path)['items'] if item.get('name') == 'STANDING')
    assert item['changed'] == [[{'days': 5, 'suspended': False, 'owed': 0}, False, True]], item


def test_a_changed_module_with_a_bare_annotation_is_compared(tmp_path):
    # `LIMIT: int` alone binds nothing (Python only notes the annotation): it is no binding a function reads, and
    # reading the module's bindings once crashed the whole session on it (an INTERNALERROR, exit code 3). Since 7.0
    # only an agreement is compared: `over` carries its flowguard comment.
    policy = _project(tmp_path, '''
        LIMIT: int
        LIMIT = 3

        # flowguard: same OVER
        def over(x: int) -> bool:
            return x > LIMIT
    ''', '''
        from policy import over
        def test_native():
            assert over(3) in (True, False)
    ''')
    policy.write_text(policy.read_text().replace('x > LIMIT', 'x >= LIMIT'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0, text
    assert ('changed: over (policy.py:5): (x=3) was False, now True; 1/1 inputs differ '
            '-> if you meant it, say so') in text.splitlines(), text


@pytest.mark.parametrize('edit', [('BASE = 10', 'BASE = 9'), ('LIMIT = BASE * 2', 'LIMIT = BASE * 2 - 2')])
def test_a_function_reading_a_constant_derived_from_a_changed_one_is_changed(tmp_path, edit):
    # BASE changed and LIMIT = BASE * 2 did not: over reads LIMIT, whose value changed with BASE, as the vitest side
    # says (test_vitest_adapter.test_a_function_reading_a_constant_derived_from_a_changed_one_is_changed). `over` is an
    # agreement (its flowguard comment); `same`, which reads none of them, is none and is never observed.
    policy = _project(tmp_path, '''
        BASE = 10
        LIMIT = BASE * 2
        AFTER = LIMIT + 1

        # flowguard: same OVER
        def over(x: int) -> bool:
            return x > LIMIT

        def same(x: int) -> int:
            return x
    ''', '''
        from policy import over, same
        def test_native():
            assert over(20) in (True, False)
            assert same(20) == 20
    ''')
    policy.write_text(policy.read_text().replace(*edit))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0, text
    assert _block(result)[1:] == [
        'changed: over (policy.py:6): (x=20) was False, now True; 1/1 inputs differ -> if you meant it, say so'], text
    # over's own code is the same: its sealed runs read LIMIT at each version, and only over was recorded
    report = _observations(tmp_path)
    assert [(item['name'], item['changed']) for item in report['items']] == [('OVER', [[{'x': 20}, False, True]])], report
    assert set(report['function_tests']) == {'policy:over'}, report


def test_a_project_below_the_repository_top_folder_compares_its_changed_function(tmp_path):
    """The project is a folder of a larger repository (a monorepo's app/): Git names the changed files relative to the
    project's root (`--relative`), so its changed function is compared as at the top folder, never silently not at
    all (vitest's side: test_vitest_adapter.test_a_package_below_the_repository_top_folder_plans_its_changed_function)."""
    app = tmp_path / 'app'
    (app / 'tests').mkdir(parents=True)
    (app / 'policy.py').write_text('# flowguard: same OVER\ndef over(x: int) -> bool:\n    return x > 3\n', encoding='utf-8')
    (app / 'tests/test_case.py').write_text('from policy import over\n\n\ndef test_native():\n'
                                            '    assert over(3) in (True, False)\n', encoding='utf-8')
    (app / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath=["."]\ntestpaths=["tests"]\n', encoding='utf-8')
    (tmp_path / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n.pytest_cache/\n', encoding='utf-8')
    (tmp_path / 'README.md').write_text('The repository holds more than the project.\n', encoding='utf-8')
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture baseline')
    policy = app / 'policy.py'
    policy.write_text(policy.read_text().replace('x > 3', 'x >= 3'))
    result = _run(app)
    assert result.returncode == 0, _text(result)
    assert _block(result)[1:] == [
        'changed: over (policy.py:2): (x=3) was False, now True; 1/1 inputs differ -> if you meant it, say so'], _text(result)


IMPORTED = {'limits.py': 'LIMIT = 20\n', 'tests/test_case.py': (
    'from use import over, same\n\n\ndef test_native():\n    assert over(19) in (True, False)\n    assert same(19) == 19\n')}
IMPORTED_CHANGED = 'changed: over (use.py:5): (x=19) was False, now True; 1/1 inputs differ -> if you meant it, say so'


def _imported(root, files, edit=('LIMIT = 20', 'LIMIT = 18')):
    """A project whose use.py reads a constant of limits.py; then limits.py alone is edited."""
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n.pytest_cache/\n')
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath=["."]\ntestpaths=["tests"]\n')
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture baseline')
    limits = root / 'limits.py'
    limits.write_text(limits.read_text(encoding='utf-8').replace(*edit), encoding='utf-8')
    result = _run(root)
    assert result.returncode == 0, _text(result)
    return _block(result)[1:]


@pytest.mark.parametrize('binding, read', [('from limits import LIMIT', 'LIMIT'), ('from limits import LIMIT as MAX', 'MAX'),
                                           ('import limits', 'limits.LIMIT'), ('import limits as lim', 'lim.LIMIT')])
def test_a_function_reading_a_changed_constant_of_another_module_through_its_import_is_changed(tmp_path, binding, read):
    """use.py is the same; the constant its function reads through an import changed in limits.py: the function
    changed, as one reading a changed constant of its own file, by name or as the module's attribute (vitest's side,
    with the same edit: test_vitest_adapter.test_a_function_reading_an_imported_changed_constant_is_changed_in_an_unchanged_file)."""
    use = (f'{binding}\n\n\n# flowguard: same OVER\ndef over(x: int) -> bool:\n    return x > {read}\n\n\n'
           'def same(x: int) -> int:\n    return x\n')
    assert _imported(tmp_path, {**IMPORTED, 'use.py': use}) == [IMPORTED_CHANGED]
    # its file is the same: the constant it reads through the import made the agreement due; `same` is none
    report = _observations(tmp_path)
    assert [(item['name'], item['changed']) for item in report['items']] == [('OVER', [[{'x': 19}, False, True]])], report
    assert set(report['function_tests']) == {'use:over'}, report


@pytest.mark.parametrize('binding, cap, said', [
    ('from limits import LIMIT', 'LIMIT + 1',
     'changed: over (use.py:7): (x=20) was False, now True; 1/1 inputs differ -> if you meant it, say so'),
    # the sealed run reads no module attribute in a constant: it says so instead of nothing
    ('import limits', 'limits.LIMIT + 1', 'not compared: over (use.py:7) (uses unavailable binding CAP) -> not a failure')])
def test_constants_derived_on_either_side_of_an_import_change_with_the_imported_one(tmp_path, binding, cap, said):
    """LIMIT = BASE * 2 changes with BASE in limits.py, and use.py's own CAP = LIMIT + 1 with LIMIT: the function of
    use.py reading CAP changed; the one reading nothing of them did not."""
    files = {'limits.py': 'BASE = 10\nLIMIT = BASE * 2\n', 'use.py': (
        f'{binding}\n\nCAP = {cap}\n\n\n# flowguard: same OVER\ndef over(x: int) -> bool:\n    return x > CAP\n\n\n'
        'def same(x: int) -> int:\n    return x\n'),
        'tests/test_case.py': 'from use import over, same\n\n\ndef test_native():\n    assert over(20) in (True, False)\n'
                              '    assert same(20) == 20\n'}
    assert _imported(tmp_path, files, ('BASE = 10', 'BASE = 9')) == [said]


def test_imports_bind_another_module_s_changed_constants_by_name_by_star_and_through_module_names():
    """What `_imported_changes` reads of a module's imports, as Python binds them: relative imports from the
    importer's package, a star import's public names, a later binding replacing an import, and the module names an
    attribute chain reads through (`_reads_changed`)."""
    import ast
    from flowguard.intent.runtime import _absolute, _imported_changes, _reads_changed, changed_reads
    changed = {'shop.limits': {'LIMIT', 'BASE', '_HIDDEN'}, 'shop': set()}
    tree = ast.parse(textwrap.dedent('''
        from .limits import LIMIT as MAX
        from . import limits
        import shop.limits
        from .limits import *
        import shop.limits as lim
        from .limits import LIMIT
        LIMIT = 3
        CAP = lim.LIMIT + 1
        GRACE = lim.OTHER
    '''))
    names, aliases, constants = _imported_changes(tree, 'shop', changed)
    assert names == {'MAX', 'BASE'} and constants == {'MAX', 'BASE', 'CAP'}, (names, constants)
    # a name bound by `from M import X` may be a submodule too; LIMIT, CAP and GRACE are bound again below their imports
    assert aliases == {'MAX': 'shop.limits.LIMIT', 'limits': 'shop.limits', 'shop': 'shop', 'lim': 'shop.limits'}, aliases
    def reads(expression):
        return _reads_changed(ast.parse(expression, mode='eval'), names, aliases, changed)
    assert [reads(text) for text in ('limits.LIMIT', 'shop.limits.LIMIT', 'lim.BASE', 'MAX', 'lim.OTHER', 'shop.LIMIT',
                                     'LIMIT', 'limits._HIDDEN')] == [True, True, True, True, False, False, False, True]
    # what a function reads of them, spelled as its source does, once each, in source order, down to the constant
    assert changed_reads(ast.parse('lim.BASE + MAX + shop.limits.LIMIT.real + lim.BASE + lim.OTHER', mode='eval'), names,
                         aliases, changed) == ['lim.BASE', 'MAX', 'shop.limits.LIMIT']
    assert [_absolute(*case) for case in ((0, 'a.b', 'x'), (1, 'b', 'a.c'), (2, 'b', 'a.c'), (1, None, 'a'), (2, 'b', 'a'),
                                          (1, 'b', ''))] == ['a.b', 'a.c.b', 'a.b', 'a', None, None]


def test_a_module_s_binding_facts_have_one_owner(tmp_path):
    """`runtime._binding_facts` reads a module's top-level bindings for every caller (the session's changed functions,
    `_changed_constants`); the Runtime keeps no second, uncalled copy of it, nor that copy's cache."""
    import ast
    from flowguard.intent import runtime
    assert '_binding_facts' not in vars(runtime.Runtime)
    assert not hasattr(runtime.Runtime(tmp_path, previous={}), '_bindings')
    assert runtime._binding_facts(ast.parse('LIMIT = 3\ndef f():\n    return LIMIT\n')) == {
        'LIMIT': ('value', ast.dump(ast.Constant(3), include_attributes=False)), 'f': ('function', 'f')}


def test_bindings_kept_as_nodes_compare_as_their_dumped_facts_do():
    """`_binding_facts(nodes=True)` keeps nodes where the facts hold their dumps; `_same_binding` compares two entries
    as the dumped facts compare, and `_changed_constants` gives the same names with the caller's facts and dumps as
    without, also after the same `dumps` served another pair of trees."""
    import ast
    from flowguard.intent.runtime import _binding_facts, _changed_constants, _same_binding
    versions = [ast.parse(textwrap.dedent(text)) for text in (
        'import os\nBASE = 10\nLIMIT = BASE * 2\nclass Box:\n    size = 1\ndef f():\n    return LIMIT\n',
        'import os\nBASE = 9\nLIMIT = BASE * 2\nclass Box:\n    size = 2\ndef f():\n    return LIMIT\n',
        'from os import path as os\nBASE = 10\nLIMIT: int = BASE * 2\nBox = 3\nf = 1\ndel BASE\n',
        'BASE = LIMIT = 10\nclass LIMIT:\n    pass\nfor BASE in range(2):\n    pass\n', '')]
    dumps = {}
    for old_tree in versions:
        for tree in versions:
            old, new = _binding_facts(old_tree), _binding_facts(tree)
            lazy = _binding_facts(old_tree, nodes=True), _binding_facts(tree, nodes=True)
            assert lazy[0].keys() == old.keys() and lazy[1].keys() == new.keys()
            for name in old.keys() | new.keys() | {'unbound'}:
                assert _same_binding(lazy[0].get(name), lazy[1].get(name), dumps) == (old.get(name) == new.get(name)), name
            for extra in ((), ('os',)):
                assert _changed_constants(old_tree, tree, extra, facts=lazy, dumps=dumps) \
                    == _changed_constants(old_tree, tree, extra)
    assert _changed_constants(versions[0], versions[1]) == {'BASE', 'LIMIT'}


def test_the_trees_are_built_without_cyclic_collection_and_the_collector_is_left_as_it_was():
    """`_uncollected`, around Observations, keeps the cyclic collector off while the block runs and leaves it as it
    was, on or off, also when the block raises."""
    import gc
    from flowguard.intent.plugin import _uncollected
    was = gc.isenabled()
    try:
        for start in (True, False):
            (gc.enable if start else gc.disable)()
            with _uncollected():
                assert not gc.isenabled()
            assert gc.isenabled() is start
            with pytest.raises(RuntimeError, match='stop'):
                with _uncollected():
                    raise RuntimeError('stop')
            assert gc.isenabled() is start
    finally:
        (gc.enable if was else gc.disable)()


def test_fixed_4_a_changed_function_with_no_agreement_is_left_to_its_tests(tmp_path):
    """Fixed 4 until 6.3 compared late_fee, which no flowguard comment names and no rule binds, because its code
    changed. 7.0 compares only agreements (D2): the project's own test runs late_fee and its answer changes, yet no
    hook, recording, comparison or line of FlowGuard concerns it. `grace` beside it, a `same` agreement this change edits
    and the same test calls, is still compared as before (D3), so the session did observe that test."""
    policy = _project(tmp_path, '''
        def late_fee(days: int, member: bool) -> int:
            return max(0, days - 3) if member else days
        # flowguard: same GRACE
        def grace(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import grace, late_fee
        def test_native():
            assert late_fee(0, False) == 0
            assert late_fee(5, True) in (2, 3)
            assert grace(0) is True
            assert grace(4) in (True, False)
    ''')
    policy.write_text(policy.read_text().replace('days - 3', 'days - 2').replace('days <= 3', 'days <= 4'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    assert _block(result)[1:] == ['changed: grace (policy.py:4): (days=4) was False, now True; 1/2 inputs differ '
                                  '-> if you meant it, say so'], text
    assert 'late_fee' not in _last(tmp_path), _last(tmp_path)
    report = _observations(tmp_path)
    assert report['source_changed'] is True
    assert [(item['name'], item['changed']) for item in report['items']] == [('GRACE', [[{'days': 4}, False, True]])], report
    assert set(report['function_tests']) == {'policy:grace'}, report
    assert ' for 1 changed agreement function in 1 file ' in _last(tmp_path), _last(tmp_path)


def test_fixed_5_passing_release_test_reports_the_changed_decision_and_records_its_real_path(tmp_path):
    policy = _project(tmp_path, '''
        # flowguard: same NEEDS_SAVE
        def needs_save(payload: str) -> bool:
            return bool(payload)
        # flowguard: event SAVED
        def save(payload: str) -> None:
            pass
        # flowguard: event PUBLISHED
        def publish(payload: str) -> bool:
            return True
        # flowguard: event ENTER
        def release(payload: str) -> bool:
            if needs_save(payload):
                save(payload)
            return publish(payload)
    ''', '''
        from policy import release
        def test_release():
            assert release('document') is True
    ''')
    policy.write_text(policy.read_text().replace('return bool(payload)', 'return False'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0, text
    assert ("changed: needs_save (policy.py:2): (payload='document') was True, now False; 1/1 inputs differ "
            '-> if you meant it, say so') in text.splitlines(), text
    # The test is not run again with the old code (6.5): no old path, only the real current one.
    assert 'became' not in text, text
    with sqlite3.connect(tmp_path / '.flowguard/cache/task.sqlite') as connection:
        payload = json.loads(connection.execute("SELECT v FROM meta WHERE k='runtime_observations'").fetchone()[0])
    calls = [event['anchor'] for event in payload['events']
             if event['case'] == 'tests/test_case.py::test_release' and event['phase'] == 'call']
    assert calls == ['ENTER', 'NEEDS_SAVE', 'PUBLISHED'], payload['events']


def test_fixed_6_same_name_copies_disagree_on_a_real_shared_input(tmp_path):
    policy = _project(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import standing, preview
        def test_native():
            assert standing(0) is True
            assert preview(0) is True
    ''')
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 7', 1))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1, text
    assert '1 passed' in result.stdout, text
    # The witness comes from the union of the recorded call (0), its neighbours and the copies' constants.
    assert [line for line in text.splitlines() if line.startswith('red: ')] == [
        'red: same STANDING: on days=7: policy.py:standing returns True, policy.py:preview returns False '
        '-> decide which copy is right, then make the other agree'], text


def _argument_refusal_project(root, test, *, new_expression="'late' == value"):
    policy = _project(root, '''
        # flowguard: same DELIVERY_WINDOW
        def due(value, passthrough=False):
            return value if passthrough else value == 'late'

        # flowguard: same DELIVERY_WINDOW
        def preview(value, passthrough=False):
            return value if passthrough else value == 'late'
    ''', test)
    policy.write_text(policy.read_text(encoding='utf-8').replace("value == 'late'", new_expression, 1),
                      encoding='utf-8')


def test_compared_copies_keep_a_mixed_arguments_and_result_refusal_visible(tmp_path):
    _argument_refusal_project(tmp_path, '''
        from policy import due, preview

        def test_delivery_window():
            assert due('late') is preview('late') is True
            opaque = object()
            assert due(opaque) is False
            assert due(opaque, True) is opaque
    ''')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    assert 'not compared: due (policy.py:2)' in text, text
    saved = _last(tmp_path)
    assert 'argument value: object is not JSON data' in saved, saved
    assert 'result: object is not JSON data' in saved, saved
    assert 'DELIVERY_WINDOW: compared on' not in saved, saved


def test_compared_copies_with_a_drift_keep_the_red_and_arguments_refusal(tmp_path):
    _argument_refusal_project(tmp_path, '''
        from policy import due, preview

        def test_delivery_window():
            assert due('late') is False
            assert preview('late') is True
            assert due(object()) is False
    ''', new_expression="value == 'other'")
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1 and '1 passed' in result.stdout, text
    assert 'red: same DELIVERY_WINDOW:' in text, text
    assert 'not compared: due (policy.py:2)' in text, text
    assert 'DELIVERY_WINDOW: compared on' not in _last(tmp_path)


FORTY_REFUSED = '''
    from policy import due, preview

    def test_delivery_window():
        assert due('late') is True
        assert preview('late') is True
        for _ in range(40):
            assert due(object()) is False

    def test_more():
        due('early')
'''


@pytest.mark.parametrize('expression', ["'late' == value", "value in ('late', 'early')"])
def test_refused_calls_leave_later_calls_recorded_and_are_counted_exactly(tmp_path, expression):
    """Review of 7.0 (U5): forty calls whose argument is no JSON data, then test_more's JSON call. A refused call is no
    distinct input and never uses up the twenty recorded ones, so test_more's call is compared too. Where the copies
    agree on it, the one line counts all forty calls (6.3 gave each refused call its own slot: 19 counted and
    test_more's call neither compared nor counted); where the edit makes them disagree on it, the red says so and no
    line claims they agree."""
    _argument_refusal_project(tmp_path, FORTY_REFUSED, new_expression=expression)
    result = _run(tmp_path)
    text = _text(result)
    saved = _last(tmp_path)
    if expression == "'late' == value":
        assert result.returncode == 0 and '2 passed' in result.stdout, text
        assert _block(result)[1:] == [], text
        assert 'DELIVERY_WINDOW: compared on 2 inputs: agree; 40 calls not recorded (non-JSON arguments)' in saved, saved
        return
    assert result.returncode == 1 and '2 passed' in result.stdout, text
    assert _block(result)[1:] == [
        "red: same DELIVERY_WINDOW: on value='early', passthrough=False: policy.py:due returns True, policy.py:preview "
        "returns False -> decide which copy is right, then make the other agree",
        "changed: due (policy.py:2): (value='early', passthrough=False) was False, now True; 1/2 inputs differ "
        "-> if you meant it, say so",
        'not compared: due (policy.py:2) (argument value: object is not JSON data) -> not a failure'], text
    assert 'compared on' not in saved, saved


def test_copies_are_not_said_to_agree_once_a_copy_s_recording_stopped_at_twenty_inputs(tmp_path):
    """Review of 7.0 (U5): three refused calls, then twenty distinct JSON inputs take due's hook off, so
    test_after_cap's call is neither recorded nor counted. No line says the copies agree on calls the run did not
    record: the refused calls keep their counted not compared line, as in 6.3."""
    _argument_refusal_project(tmp_path, '''
        from policy import due, preview

        def test_many():
            for _ in range(3):
                assert due(object()) is False
            assert due('late') is preview('late') is True
            for day in range(19):
                assert due(f'day {day}') is False

        def test_after_cap():
            assert due('early') in (True, False)
    ''', new_expression="value in ('late', 'early')")
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '2 passed' in result.stdout, text
    assert _block(result)[1:] == [
        'not compared: due (policy.py:2) (argument value: object is not JSON data) -> not a failure'], text
    assert 'compared on' not in _last(tmp_path), _last(tmp_path)


def test_same_name_copies_try_zero_and_keep_the_existing_baseline_partition(tmp_path):
    source = '''
        # flowguard: same IS_ROOT
        def is_root(parent_id):
            return parent_id is None
    '''
    test = '''
        import policy
        import view

        def test_tree():
            assert policy.is_root(None) is view.is_root(None) is True
            assert policy.is_root(5) is view.is_root(5) is False
    '''
    policy = _project(tmp_path, source, test)
    view = tmp_path / 'view.py'
    view.write_text(policy.read_text(encoding='utf-8'), encoding='utf-8')
    _git(tmp_path, 'add', 'view.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'second copy')
    test_file = tmp_path / 'tests/test_case.py'
    test_file.write_text(test_file.read_text(encoding='utf-8') + '\n# Test-only edit.\n', encoding='utf-8')
    result = _run(tmp_path)
    assert result.returncode == 0 and not [line for line in _text(result).splitlines() if 'same IS_ROOT' in line], _text(result)
    view.write_text(view.read_text(encoding='utf-8').replace('parent_id is None', 'not parent_id'), encoding='utf-8')
    result = _run(tmp_path)
    red = ('red: same IS_ROOT: on parent_id=0: policy.py:is_root returns False, view.py:is_root returns True '
           '-> decide which copy is right, then make the other agree')
    assert result.returncode == 1 and red in _text(result), _text(result)
    _git(tmp_path, 'add', 'view.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'copies differ at zero')
    assert _flowguard(['--root', str(tmp_path), 'new-task'], cwd=tmp_path) == 0
    result = _run(tmp_path)
    assert result.returncode == 0 and not [line for line in _text(result).splitlines() if 'same IS_ROOT' in line], _text(result)
    view.write_text(view.read_text(encoding='utf-8') + '\n# Copy comment.\n', encoding='utf-8')
    result = _run(tmp_path)
    assert result.returncode == 0 and ('before: same IS_ROOT disagreed at task start on parent_id=0: '
                                       'policy.py:is_root returns False, view.py:is_root returns True') in _text(result), _text(result)


def test_same_name_copies_ignore_matching_synthetic_errors_but_keep_the_recorded_error(tmp_path):
    _project(tmp_path, '''
        # flowguard: same RATE
        def current(x):
            return 10 / x

        # flowguard: same RATE
        def later(x):
            return 10 / x
    ''', '''
        from policy import current, later

        def test_rate():
            for x in (1, 5):
                assert current(x) == later(x) == 10 / x
    ''')
    result = _run(tmp_path)
    assert result.returncode == 0 and 'copies raise exceptions' not in _text(result), _text(result)
    test_file = tmp_path / 'tests/test_case.py'
    test_file.write_text(test_file.read_text(encoding='utf-8') + textwrap.dedent('''
        def test_zero_rate():
            import pytest
            for rate in (current, later):
                with pytest.raises(ZeroDivisionError):
                    rate(0)
    '''), encoding='utf-8')
    result = _run(tmp_path)
    assert result.returncode == 0 and 'not compared: RATE (copies raise exceptions)' in _text(result), _text(result)


def test_fixed_7_rule_failure_preserves_its_independent_source_sentence(tmp_path):
    policy = _project(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import standing
        def test_native():
            assert standing(0) is True
    ''', rule='''
        from flowguard.intent import rule, row
        @rule('STANDING_RULE', decides='standing', fields={'days': int}, anchor='STANDING',
              source='doc policy.txt "At most three days."')
        def STANDING_RULE(days):
            return days <= 3
        STANDING_RULE.rows(row(days=4, expect=False, why='the fourth day must remain refused'))
    ''')
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 4'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1, text
    assert [line for line in text.splitlines() if line.startswith('red: ')] == [
        'red: rule STANDING_RULE: days=4: rule False, code True at policy.py:standing (1 of 6 cells disagree) (+1 more) '
        '-> change the code so policy.py:standing follows rule STANDING_RULE'], text
    # The owner's sentence is the red's detail, which show --last prints under it.
    assert '    STANDING_RULE source: At most three days.' in _last(tmp_path).splitlines()


def test_a_red_rule_whose_source_is_a_picked_option_names_it_as_the_agents_option_and_the_owners_pick(tmp_path):
    """R105: words of an option the owner picked are the agent's text: the red's detail prints them as the agent's
    option and the owner's pick, never as their words alone."""
    from flowguard.map.requests import store_choice
    store_choice(tmp_path, b'A', b'How many days?\nA. At most three days.\nB. At most four days.\n',
                 ['A. At most three days.'], identifier='R106')
    policy = _project(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import standing
        def test_native():
            assert standing(0) is True
    ''', rule='''
        from flowguard.intent import rule, row
        @rule('STANDING_RULE', decides='standing', fields={'days': int}, anchor='STANDING',
              source='R106 picked "At most three days."')
        def STANDING_RULE(days):
            return days <= 3
    ''')
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 4'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1 and 'red: rule STANDING_RULE: ' in text, text
    assert ("    STANDING_RULE source: owner R106 picked \"At most three days.\" (the agent's option, the owner's pick)"
            in _last(tmp_path).splitlines()), _last(tmp_path)


@pytest.mark.parametrize('source', ['R106 picked "At most four days."',     # an option offered, not picked
                                    'R106 picked "At most five days."',     # words in no option
                                    'R104 picked "At most three days."'])   # a plain request: their words, no options
def test_a_red_rule_whose_picked_source_does_not_hold_prints_it_as_written_never_as_his_pick(tmp_path, source):
    """R105-2: the red's detail printed `owner R106 picked "At most four days." (the agent's option, the owner's pick)`
    for an option the owner did not pick, beside the red saying so. A picked source that does not hold is printed as
    the rule writes it."""
    from flowguard.map.requests import store_choice, store_request
    store_choice(tmp_path, b'A', b'How many days?\nA. At most three days.\nB. At most four days.\n',
                 ['A. At most three days.'], identifier='R106')
    store_request(tmp_path, b'At most three days.\n', identifier='R104')
    policy = _project(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import standing
        def test_native():
            assert standing(0) is True
    ''', rule=f'''
        from flowguard.intent import rule, row
        @rule('STANDING_RULE', decides='standing', fields={{'days': int}}, anchor='STANDING', source={source!r})
        def STANDING_RULE(days):
            return days <= 3
    ''')
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 4'))
    from tests.intent_engine import _cli_fixture
    result = _run(tmp_path)
    assert result.returncode == 1 and 'red: rule STANDING_RULE: ' in _text(result), _text(result)
    # pytest's red (plugin) and check's, which reads the results it ran (`cli._rule_finding`), print it alike.
    for run in ('pytest', 'check'):
        if run == 'check':
            assert _cli_fixture.main(['--root', str(tmp_path), 'check'], cwd=tmp_path) == 1
        shown = _last(tmp_path)
        assert f'    STANDING_RULE source: {source}' in shown.splitlines(), (run, shown)
        assert "the owner's pick" not in shown, (run, shown)


def test_fixed_9_reused_connection_calls_run_once_each_and_are_not_compared(tmp_path):
    policy = _project(tmp_path, '''
        import sqlite3
        GRACE_DAYS = 3
        # flowguard: same STANDING
        def standing(db: sqlite3.Connection, days: int) -> bool:
            debt = db.execute('SELECT amount FROM obligations').fetchone()
            if debt is None:
                return True
            return days <= GRACE_DAYS
    ''', '''
        import sqlite3
        from policy import standing
        def test_native():
            with sqlite3.connect(':memory:') as db:
                db.execute('CREATE TABLE obligations(amount INTEGER)')
                assert standing(db, 0) is True
                db.execute('INSERT INTO obligations VALUES (1)')
                assert standing(db, 0) is True
                assert db.execute('SELECT count(*) FROM obligations').fetchone()[0] == 1
    ''')
    policy.write_text(policy.read_text().replace('GRACE_DAYS = 3', 'GRACE_DAYS = 7'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text   # the project's own row count holds
    assert 'not compared: standing (policy.py:4) (argument db: Connection is not JSON data) -> not a failure' in text.splitlines(), text
    assert not re.search(r'changed:.*STANDING|STANDING[^\n]*classes', text), text
    report = _observations(tmp_path)
    assert not [item for item in report['items'] if item.get('name') == 'STANDING'], report


def test_late_imported_sensor_is_observed_without_eagerly_importing_its_module(tmp_path):
    policy = _project(tmp_path, '''
        GRACE_DAYS = 3
        # flowguard: same LATE_STANDING
        def standing(days: int) -> bool:
            return days <= GRACE_DAYS
    ''', '''
        import sys
        def test_native():
            assert 'policy' not in sys.modules
            from policy import standing
            assert standing(0) is True
            assert standing(5) is True
    ''')
    policy.write_text(policy.read_text().replace('GRACE_DAYS = 3', 'GRACE_DAYS = 7'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    assert ('changed: standing (policy.py:3): (days=5) was False, now True; 1/2 inputs differ '
            '-> if you meant it, say so') in text.splitlines(), text


def test_same_name_database_copies_are_compared_in_the_same_real_context(tmp_path):
    policy = _project(tmp_path, '''
        import sqlite3
        GRACE_DAYS = 3
        # flowguard: same STANDING
        def standing(db: sqlite3.Connection, days: int) -> bool:
            debt = db.execute('SELECT amount FROM obligations').fetchone()
            return debt is None or days <= GRACE_DAYS
        # flowguard: same STANDING
        def preview(db: sqlite3.Connection, days: int) -> bool:
            debt = db.execute('SELECT amount FROM obligations').fetchone()
            return debt is None or days <= GRACE_DAYS
    ''', '''
        import sqlite3
        from policy import standing, preview
        def test_native():
            with sqlite3.connect(':memory:') as clear, sqlite3.connect(':memory:') as owing:
                clear.execute('CREATE TABLE obligations(amount INTEGER)')
                owing.execute('CREATE TABLE obligations(amount INTEGER)')
                owing.execute('INSERT INTO obligations VALUES (1)')
                assert standing(clear, 9) is True
                assert preview(owing, 9) is False
    ''')
    policy.write_text(policy.read_text().replace('GRACE_DAYS = 3', 'GRACE_DAYS = 7'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    assert 'STANDING' in text, text
    assert not re.search(r'^red: |STANDING[^\n]*(?:disagree|inconsistent)', text, re.I | re.M), text


def test_same_name_copy_union_finds_a_baseline_disagreement_and_reports_it_as_before(tmp_path):
    policy = _project(tmp_path, '''
        # flowguard: same STANDING
        def owner(days: int) -> bool:
            return False
        # flowguard: same STANDING
        def peer(days: int) -> bool:
            return days == 91
    ''', '''
        from policy import owner, peer
        def test_native():
            assert owner(0) is False
            assert peer(0) is False
    ''')
    result = _run(tmp_path)
    text = _text(result)
    # 91, a constant of one copy, is in the compared union; the copies already disagreed there at the
    # baseline, so it is `before`, not red (4.5), and the run passes. A before line needs the change to touch a
    # copy's file (4.7): untouched, the old disagreement says nothing.
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    assert not any(line.startswith(('red: ', 'before: ')) for line in text.splitlines()), text
    policy.write_text(policy.read_text() + '# a documentation-only edit\n')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    assert [line for line in text.splitlines() if line.startswith(('red: ', 'before: '))] == [
        'before: same STANDING disagreed at task start on days=91: policy.py:owner returns False, policy.py:peer returns True '
        '-> there at task start; yours to change if your task is about it'], text


def test_fixture_constant_override_never_enters_the_sealed_comparison(tmp_path):
    policy = _project(tmp_path, '''
        LIMIT = 3
        # flowguard: same LIMIT_BOUNDARY
        def allowed(days: int) -> bool:
            return days > LIMIT
    ''', '''
        import policy
        def test_native(monkeypatch):
            monkeypatch.setattr(policy, 'LIMIT', 100)
            assert policy.allowed(0) is False
            assert policy.allowed(5) is False
            assert policy.LIMIT == 100
    ''')
    policy.write_text(policy.read_text().replace('LIMIT = 3', 'LIMIT = 7')
                      .replace('days > LIMIT', 'days >= LIMIT'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    # Each version runs on its own source constant (3, then 7), never the fixture's live 100:
    # days=5 was allowed by the baseline and is refused now, though the real call (LIMIT 100) refused it.
    assert ('changed: allowed (policy.py:3): (days=5) was True, now False; 1/2 inputs differ '
            '-> if you meant it, say so') in text.splitlines(), text
    assert not re.search(r'days\s*[=:]\s*100', text), text
    item = next(item for item in _observations(tmp_path)['items'] if item.get('name') == 'LIMIT_BOUNDARY')
    assert item['changed'] == [[{'days': 5}, True, False]] and item['total'] == 2, item
