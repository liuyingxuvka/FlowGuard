"""Selection and final verdict determine whether a pytest run replaces the full record."""
import json
import os

import pytest

from flowguard.intent import cache, cli
from flowguard.intent.config import load_config
from tests.intent_engine._cli_fixture import block, last
from tests.intent_engine.test_static_check import _commit, _flowguard, _write
from tests.intent_engine.test_last_run import _window
from tests.intent_engine.test_plugin import run


def _selection(root):
    return [(entry['scope'], entry.get('selection')) for entry in cache.read_runs(load_config(root))]


def _start(root, capsys):
    assert cli.main(['--root', str(root), 'new-task']) == 0
    capsys.readouterr()


def test_partial_run_keeps_runtime_reds_and_a_known_finding_discoverable(tmp_path, capsys):
    _window(tmp_path)
    pyproject = tmp_path / 'pyproject.toml'
    pyproject.write_text(pyproject.read_text().replace('pythonpath', 'testpaths = ["tests"]\npythonpath'), encoding='utf-8')
    base = '''
        # flowguard: same FEE ref
        def fee(amount: int) -> int:
            return amount + 1

        # flowguard: same FEE
        def preview(amount: int) -> int:
            return amount + 1
    '''
    _commit(tmp_path, {
        'src/app/fees.py': base,
        'tests/test_fees.py': 'from app.fees import fee, preview\n\ndef test_fees():\n    assert fee(10) and preview(10)\n',
    })
    _start(tmp_path, capsys)
    before, _, after = base.rpartition('amount + 1')
    _write(tmp_path, {'src/app/fees.py': before + 'amount + 2' + after})
    complete = run(tmp_path)
    compact = block(complete)
    assert complete.returncode == 1 and '2 red, 1 changed;' in compact[0], complete.stdout
    assert [line for line in compact if line.startswith('red: ')] == [
        'red: rule WINDOW: days=4: rule False, code True at orders.py:accept (1 of 6 cells disagree) (+1 more) '
        '-> orders.py:accept is unchanged since the task start; this change edits src/app/fees.py',
        'red: same FEE: on amount=10: the reference fees.py:fee returns 11, fees.py:preview returns 12 '
        '-> make fees.py:preview agree with the reference',
    ], complete.stdout
    receipt = last(tmp_path)
    assert [line for line in receipt.splitlines() if line.startswith('red: ')] == [
        'red: rule WINDOW: days=4: rule False, code True at src/app/orders.py:accept (1 of 6 cells disagree) (+1 more) '
        '-> src/app/orders.py:accept is unchanged since the task start; this change edits src/app/fees.py',
        'red: same FEE: on amount=10: the reference src/app/fees.py:fee returns 11, src/app/fees.py:preview returns 12 '
        '-> make src/app/fees.py:preview agree with the reference',
    ], receipt

    for args, reason in [(('-k', 'test_other'), '-k test_other'),
                         (('tests/test_other.py::test_other',), 'tests/test_other.py::test_other'),
                         (('tests/test_other.py',), 'tests/test_other.py')]:
        partial = run(tmp_path, *args)
        assert partial.returncode == 0, partial.stdout
        assert _selection(tmp_path) == [('partial', [reason, 'selected 0 of 3 intent items']), ('repo', [])]
        shown = last(tmp_path)
        assert f'({reason}; selected 0 of 3 intent items)' in shown
        assert 'last run: partial pytest at ' in shown and 'last run: pytest at ' in shown
        assert 'red: same FEE' in shown and 'changed: preview' in shown
    assert cli.screen(load_config(tmp_path)) == 0
    assert '1 red in the last run of pytest' in capsys.readouterr().out
    status, out = _flowguard(tmp_path, 'known', 'add', 'same:FEE', '--act', 'ask', '--why', 'Preview disagrees', '--ask', 'Which fee?')
    assert status == 0, out
    known = (tmp_path / '.flowguard/known.toml').read_text(encoding='utf-8')
    assert 'src/app/fees.py:preview' in known


def test_partial_rule_red_and_full_rule_red_without_sentinel_reach_the_brief(tmp_path, capsys):
    _window(tmp_path, days=3)
    _start(tmp_path, capsys)
    assert run(tmp_path).returncode == 0
    source = tmp_path / 'src/app/orders.py'
    source.write_text(source.read_text().replace('days <= 3', 'days <= 4'), encoding='utf-8')
    partial = run(tmp_path, 'tests/intent')
    assert partial.returncode == 1 and 'red: rule WINDOW' in partial.stdout, partial.stdout
    assert cli.screen(load_config(tmp_path)) == 0
    assert '1 red in the last run of partial pytest' in capsys.readouterr().out

    (tmp_path / 'tests/test_flowguard_intent.py').unlink()
    complete = run(tmp_path)
    assert complete.returncode == 1 and 'red: rule WINDOW' in complete.stdout, complete.stdout
    assert _selection(tmp_path) == [('repo', [])]
    assert cli.screen(load_config(tmp_path)) == 0
    assert '1 red in the last run:' in capsys.readouterr().out


@pytest.mark.parametrize(('args', 'exit_code'), [(('tests/missing.py',), 4), (('-k', 'not_a_test'), 5)])
def test_no_test_ran_states_exit_and_keeps_source_checks(tmp_path, capsys, args, exit_code):
    _window(tmp_path, days=3)
    _start(tmp_path, capsys)
    _write(tmp_path, {'docs/note.md': '<!-- flowguard: about src/app/orders.py:gone -->\n\nDescribes policy.'})
    result = run(tmp_path, *args)
    native = run(tmp_path, *args, plugin=False)
    assert result.returncode == native.returncode == exit_code, (result.stdout, result.stderr)
    title, *findings = block(result)
    assert f'no test ran (pytest exit {exit_code})' in title, result.stdout
    assert any(line.startswith('red: about') for line in findings), result.stdout
    assert not any(line.startswith(('red: rule', 'not compared:', 'changed:')) for line in findings), result.stdout
    assert _selection(tmp_path)[0][0] == 'partial'


def test_default_config_is_full_and_explicit_narrowing_is_partial(tmp_path, capsys):
    _commit(tmp_path, {
        'pyproject.toml': '''[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-m 'not slow'"
markers = ["slow: a slow test"]
''',
        'tests/test_speed.py': '''
            import pytest

            def test_fast(): pass

            @pytest.mark.slow
            def test_slow(): pass
        ''',
    })
    _start(tmp_path, capsys)
    for args in [(), ('tests',), ('.',), ('--nf',)]:
        result = run(tmp_path, *args)
        assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
        assert _selection(tmp_path) == [('repo', [])]
    result = run(tmp_path / 'tests')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert _selection(tmp_path) == [('repo', [])]
    result = run(tmp_path, '-m', 'slow')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert _selection(tmp_path) == [('partial', ['-m slow']), ('repo', [])]


def test_partial_run_states_earlier_failures_and_intent_selection(tmp_path, capsys):
    _window(tmp_path, days=3)
    _start(tmp_path, capsys)
    _write(tmp_path, {'tests/test_fail.py': 'def test_first(): assert False\ndef test_second(): assert False\n'})
    assert run(tmp_path).returncode == 1
    assert run(tmp_path, '-k', 'test_other').returncode == 0
    assert cli.screen(load_config(tmp_path)) == 0
    brief = capsys.readouterr().out
    assert '2 earlier failures not rerun; 0 of 3 intent items selected' in brief, brief
    assert 'test_fail.py::test_first' not in brief
    assert 'tests/test_fail.py::test_first' in last(tmp_path)


def test_environment_selection_and_an_early_stop_keep_the_full_run(tmp_path, capsys):
    _commit(tmp_path, {'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\n',
                       'tests/test_cases.py': 'def test_first(): pass\ndef test_second(): pass\n'})
    _start(tmp_path, capsys)
    assert run(tmp_path).returncode == 0
    result = run(tmp_path, env=dict(os.environ, PYTEST_ADDOPTS='-k "first or absent"'))
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert _selection(tmp_path) == [('partial', ['-k first or absent']), ('repo', [])]
    result = run(tmp_path, '-o', 'python_functions=test_first')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert _selection(tmp_path) == [('partial', ['-o python_functions=test_first']), ('repo', [])]
    assert run(tmp_path, '--collect-only').returncode == 0
    assert _selection(tmp_path) == [('partial', ['--collect-only']), ('repo', [])]
    _write(tmp_path, {'tests/test_cases.py': 'def test_first(): assert False\ndef test_second(): pass\n'})
    result = run(tmp_path, '-x')
    assert result.returncode == 1 and '1 failed' in result.stdout, result.stdout + result.stderr
    assert _selection(tmp_path) == [('partial', ['ended early']), ('repo', [])]
    status, out = _flowguard(tmp_path, 'check', '--all')
    assert status == 1, out
    assert _selection(tmp_path) == [('repo', None)]


def test_only_explicit_native_or_plugin_selections_affect_default_collection(tmp_path, capsys):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\n',
        'tests/test_cases.py': 'def test_first(): pass\ndef test_second(): pass\n',
        'conftest.py': '''
            def pytest_addoption(parser):
                parser.addoption('--first-only', action='store_true')

            def pytest_collection_modifyitems(config, items):
                if config.getoption('--first-only'):
                    config.hook.pytest_deselected(items=items[1:])
                    items[:] = items[:1]
        ''',
    })
    _start(tmp_path, capsys)
    assert run(tmp_path).returncode == 0
    result = run(tmp_path, '--first-only')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert _selection(tmp_path) == [('partial', ['deselected 1 test']), ('repo', [])]


def test_show_last_attributes_unverified_to_earlier_collection(tmp_path, capsys):
    cfg = load_config(tmp_path)
    known = ['tests/intent/limit.py::LIMIT[cells]']
    new = 'tests/intent/limit.py::LIMIT[rows]'
    with cache.task_writer(cfg) as con:
        cache.put_meta(con, 'intent_collection', json.dumps(dict(stamp=10, unverified=known)))
        cache.put_meta(con, 'intent_attempt', json.dumps(dict(stamp=20, unverified=[*known, new])))
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    shown = capsys.readouterr().out
    assert '2 unverified: 1 also in the complete collection at ' in shown and ', 1 new' in shown, shown


def test_incomplete_sentinel_names_intent_directory_and_missing_native_test(tmp_path, capsys):
    _window(tmp_path, days=3)
    source = tmp_path / 'src/app/orders.py'
    source.write_text(source.read_text().replace('same ACCEPT ref', 'same ACCEPT ref(days: count) -> allowed: bool '
                                                'calibrated_by=tests/test_orders.py::test_accept'), encoding='utf-8')
    _start(tmp_path, capsys)
    sentinel = run(tmp_path, 'tests/test_flowguard_intent.py')
    assert sentinel.returncode == 1, sentinel.stdout
    joined = ' '.join(sentinel.stdout.split())
    assert 'tests/intent' in joined and 'tests/test_orders.py::test_accept' in joined and 'in the same collection' in joined, joined
