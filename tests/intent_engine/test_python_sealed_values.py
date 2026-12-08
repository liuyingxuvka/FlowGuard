"""Typed inert values and project helpers in Python's source-only comparison."""

from pathlib import Path, PurePosixPath, PureWindowsPath
import ast
import sys

import pytest

from flowguard.intent.anchors import _literal_globals
from flowguard.intent.runtime import Runtime, _encoded_equal, sealed
from tests.intent_engine import _cli_fixture
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


def test_tuples_paths_and_tag_shaped_dicts_are_distinct_values():
    source = 'def echo(value): return value\n'
    assert sealed(source, 'echo', [(1,)], {}) == {'status': 'ok', 'value': {'__tuple__': [1]}}
    assert sealed(source, 'echo', [[1]], {}) == {'status': 'ok', 'value': [1]}
    assert sealed(source, 'echo', [{'__tuple__': [1], '__name': 7}], {}) == {
        'status': 'ok', 'value': {'___tuple__': [1], '___name': 7},
    }
    for path in (PurePosixPath('app/record.txt'), PureWindowsPath('app/record.txt'), Path('app/record.txt')):
        assert sealed('def answer(path): return path.as_posix()\n', 'answer', [path], {}) == {
            'status': 'ok', 'value': 'app/record.txt',
        }
    windows = sealed(source, 'echo', [PureWindowsPath('App/record.txt')], {})['value']
    assert _encoded_equal(windows, sealed(source, 'echo', [PureWindowsPath('app/RECORD.txt')], {})['value'])
    assert not _encoded_equal(windows, sealed(source, 'echo', [PurePosixPath('App/record.txt')], {})['value'])


def test_folded_tuple_and_closed_math_survive_inert_source_analysis():
    source = ('import math\nFIT = "Fit"\nPAIR = (FIT, "Other")\nFROZEN = frozenset(PAIR)\n'
              'class Plan:\n    pass\nDEFAULT = Plan()\n'
              'def shown(label): return label in tuple(FROZEN)\n'
              'def count(size): return math.ceil(size)\n')
    assert sealed(source, 'shown', ['Fit'], {}) == {'status': 'ok', 'value': True}
    assert _literal_globals(ast.parse(source))['PAIR'] == ('Fit', 'Other')
    assert _literal_globals(ast.parse(source))['FROZEN'] == frozenset({'Fit', 'Other'})
    assert sealed(source, 'count', [2.4], {}) == {'status': 'ok', 'value': 3}
    blocked = source.replace('DEFAULT = Plan()', 'math = Plan()')
    assert sealed(blocked, 'count', [2.4], {}) == {
        'status': 'unavailable', 'reason': 'uses math, which top-level code at line 7 may change',
    }


@pytest.mark.parametrize('import_text, call', [
    ('from app.helpers import tidy', 'tidy(value)'),
    ('import app.helpers as helpers', 'helpers.tidy(value)'),
    ('from app import helpers', 'helpers.tidy(value)'),
    ('import app.helpers', 'app.helpers.tidy(value)'),
])
def test_source_only_imported_helpers_read_their_own_source(tmp_path, import_text, call):
    marker = tmp_path / 'marker'
    _write(tmp_path, {'app/__init__.py': '', 'app/helpers.py': f'''
        open({str(marker)!r}, 'w').close()
        PREFIX = 'theme-'
        def lower(value):
            return value.lower()
        def tidy(value):
            return PREFIX + lower(value)
    '''})
    source = f'{import_text}\ndef render(value):\n    return {call}\n'
    runtime = Runtime(tmp_path, previous={})
    imports = runtime.imports('app/view.py', 'app.view')
    assert sealed(source, 'render', ['DARK'], {}, imports) == {'status': 'ok', 'value': 'theme-dark'}
    assert not marker.exists() and 'app.helpers' not in sys.modules


def test_imported_helpers_refuse_source_operations_and_cycles(tmp_path):
    marker = tmp_path / 'marker'
    _write(tmp_path, {
        'app/__init__.py': '',
        'app/a.py': 'from app.b import second\ndef first(n): return second(n)\n',
        'app/b.py': 'from app.a import first\ndef second(n): return first(n)\n',
        'app/helpers.py': f'''
            open({str(marker)!r}, 'w').close()
            def unsafe(value):
                return open(value)
            def guarded(value):
                try:
                    return value
                finally:
                    pass
        ''',
    })
    runtime = Runtime(tmp_path, previous={})
    imports = runtime.imports('app/view.py', 'app.view')
    for name, why in [('unsafe', 'uses open'), ('guarded', 'holds a try statement')]:
        source = f'from app.helpers import {name}\ndef render(value): return {name}(value)\n'
        assert sealed(source, 'render', [str(marker)], {}, imports) == {
            'status': 'unavailable', 'reason': f'uses {name} (app/helpers.py): {why}',
        }
    source = (tmp_path / 'app/a.py').read_text(encoding='utf-8')
    cycle = sealed(source, 'first', [1], {}, runtime.imports('app/a.py', 'app.a'))
    assert cycle['status'] == 'unavailable' and 'uses first (app/a.py): a cycle of imported functions' in cycle['reason'], cycle
    assert not marker.exists() and 'app.helpers' not in sys.modules


def test_imported_functions_are_fresh_each_time_and_do_not_replay_rebound_aliases(tmp_path):
    _write(tmp_path, {'app/__init__.py': '', 'app/helpers.py': '''
        STATE = {'count': 0}

        def bump():
            STATE['count'] += 1
            return STATE['count']

        class Panel:
            pass
    ''', 'app/guarded.py': '''
        def identity(fn):
            return fn

        @identity
        def decorated(value):
            return value
    '''})
    runtime = Runtime(tmp_path, previous={'app/__init__.py': ''})
    imports = runtime.imports('app/view.py', 'app.view')
    source = 'from app.helpers import bump\nimport app.helpers as helpers\ndef answer(): return (bump(), helpers.bump())\n'
    for _ in range(2):
        assert sealed(source, 'answer', [], {}, imports) == {'status': 'ok', 'value': {'__tuple__': [1, 2]}}
    for bad_source, reason in (
            ('from app.helpers import bump\nbump = wrap(bump)\ndef answer(): return bump()\n', 'uses unavailable binding bump'),
            ('from app.helpers import bump\nfrom app.helpers import bump\ndef answer(): return bump()\n', 'uses unavailable binding bump'),
            ('from app.helpers import Panel\ndef answer(): return Panel()\n', 'uses unavailable binding Panel'),
            ('from app.guarded import decorated\ndef answer(): return decorated(0)\n',
             'uses decorated (app/guarded.py): decorator, async or type parameters'),
            ('from json import dumps\ndef answer(): return dumps(0)\n', 'uses unavailable binding dumps'),
    ):
        assert sealed(bad_source, 'answer', [], {}, imports) == {'status': 'unavailable', 'reason': reason}
    old = runtime.imports('app/view.py', 'app.view', old=True)
    assert sealed(source, 'answer', [], {}, old) == {
        'status': 'unavailable', 'reason': 'uses bump: app/helpers.py has no baseline version',
    }


def test_pytest_reports_tuple_tag_collision_and_imported_helpers(tmp_path):
    source = '''
        from app.helpers import clean

        # flowguard: same SIZE
        def size():
            return (773, 480)

        # flowguard: same PAIR
        def pair():
            return [1, 2]

        # flowguard: same TAGGED
        def tagged():
            return {"__tuple__": [1]}

        # flowguard: same RENDER
        def render(text):
            return clean(text) + " v1"

        def unchanged(text):
            return clean(text) + " stable"
    '''
    root = _commit(tmp_path, {
        'app/__init__.py': '',
        'app/helpers.py': 'PREFIX = "theme-"\ndef clean(value): return PREFIX + value.lower()\n',
        'app/styles.py': source,
        'test_styles.py': '''
            from app.styles import pair, render, size, tagged, unchanged

            def test_style():
                assert size()[0] > 0
                assert tuple(pair()) == (1, 2)
                assert tagged()
                assert 'dark' in render('Dark')
                assert unchanged('Dark').endswith(' stable')
        ''',
    })
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'app/styles.py': source.replace('(773, 480)', '(658, 278)').replace('[1, 2]', '(1, 2)')
                  .replace('{"__tuple__": [1]}', '(1,)').replace(' v1', ' v2'),
                  'app/helpers.py': 'PREFIX = "t-"\ndef clean(value): return PREFIX + value.lower()\n'})
    outcome = run(root)
    shown = _cli_fixture.last(root)
    assert outcome.returncode == 0 and '1 passed' in outcome.stdout, outcome.stdout + outcome.stderr
    for detail in ('was (773, 480), now (658, 278)', 'was [1, 2], now (1, 2)',
                   'was {"__tuple__": [1]}, now (1,)', "was 'theme-dark v1', now 't-dark v2'"):
        assert detail in shown, shown
    assert 'changed: unchanged' not in shown, shown


def test_pytest_compares_path_calls_and_explains_opaque_values(tmp_path):
    source = '''
        from dataclasses import dataclass

        @dataclass
        class Fit:
            width: int

        # flowguard: same PATH_VALUE
        def path_value(path):
            return path

        # flowguard: same SUBCLASS_VALUE
        def subclass_value(path):
            return 1

        # flowguard: same FIT_VALUE
        def fit_value():
            return Fit(40)
    '''
    root = _commit(tmp_path, {'values.py': source, 'test_values.py': '''
        from pathlib import Path, PurePosixPath
        from values import path_value, subclass_value, fit_value

        class ProjectPath(type(Path())):
            pass

        def test_values():
            assert str(path_value(PurePosixPath('app/x.json'))) == 'app/x.json'
            assert subclass_value(ProjectPath('app/x.json')) > 0
            assert fit_value().width >= 40
    '''})
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'values.py': source.replace('return path', 'return path.as_posix()').replace('return 1', 'return 2')
                  .replace('Fit(40)', 'Fit(41)')})
    outcome = run(root)
    shown = _cli_fixture.last(root)
    assert outcome.returncode == 0 and '1 passed' in outcome.stdout, outcome.stdout + outcome.stderr
    assert "(path=PosixPath('app/x.json')) was PosixPath('app/x.json'), now 'app/x.json'" in shown, shown
    assert 'argument path: a Path subclass (ProjectPath) is not JSON data' in shown, shown
    assert 'its result is a dataclass (Fit), not JSON data' in shown, shown
