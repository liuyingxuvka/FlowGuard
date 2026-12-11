"""The terminal's test facts come from the session that just reported."""
import re

import pytest

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from tests.intent_engine import _cli_fixture as cli
from tests.intent_engine.test_last_run import _window
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_pytest_run_receipts import _project
from tests.intent_engine.test_static_check import _write


TITLE = re.compile(r'^FlowGuard \d+\.\d+ \(.*\): (\d+) red[,;].*;? \d+\.\d s$')
STEP = ' -> run the full suite before reporting the tests as passed'


@pytest.mark.parametrize(('arguments', 'failure', 'status', 'note', 'line'), [
    ((), False, 0, '', ''),
    (('-k', 'fee'), False, 0, 'partial run (2 of 6 tests selected)', ''),
    ((), True, 1, '1 test failed', 'tests: 6 of 6 selected ran, 1 failed'),
    (('-k', 'fee'), True, 1, '1 test failed', 'tests: 2 of 2 selected ran, 1 failed; 4 deselected (-k fee) not run' + STEP),
    (('-x', '-k', 'fee'), True, 1, 'run ended early (exit 1): 1 of 2 selected tests ran, the rest not checked',
     'tests: 1 of 2 selected ran, 1 failed; 1 selected test did not run; 4 deselected (-k fee) not run' + STEP),
    (('-k', 'missing'), False, 5, 'no test ran (pytest exit 5)', 'tests: no test ran; 6 deselected (-k missing) not run' + STEP),
    (('tests/test_cases.py::test_missing',), False, 4, 'no test ran (pytest exit 4)', 'tests: no test ran' + STEP),
    (('--setup-only',), False, 0, 'no test body ran (--setup-only)', 'tests: no test body ran (--setup-only)' + STEP),
], ids=['full', 'successful subset', 'ordinary failure', 'failure in subset', 'early stop', 'no match',
        'missing node', 'setup only'])
def test_completed_native_report(tmp_path, arguments, failure, status, note, line):
    cases = f'def test_fee_a(): assert {not failure}\ndef test_fee_b(): pass\n'
    cases += '\n'.join(f'def test_other_{index}(): pass' for index in range(4))
    _project(tmp_path, {'tests/test_cases.py': cases})
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', *arguments, plugin=False)
    guarded = run(tmp_path, *arguments)
    assert guarded.returncode == native.returncode == status, guarded.stdout + guarded.stderr
    title, *rows = cli.block(guarded)
    assert TITLE.fullmatch(title).group(1) == '0', title
    assert title.partition(': ')[2].rpartition('; ')[0] == '0 red' + (f'; {note}' if note else ''), title
    assert rows == ([line] if line else []), guarded.stdout
    shown = cli.last(tmp_path).splitlines()
    assert [row for row in shown if row.startswith('tests: ')] == rows, shown
    assert shown[shown.index(title) + 1:shown.index(title) + 1 + len(rows)] == rows, shown


def test_collection_failure_does_not_make_up_selection_for_a_broken_file(tmp_path):
    cfg = _project(tmp_path, {'tests/test_good.py': 'def test_good(): pass\n',
                              'tests/test_broken.py': 'raise RuntimeError("collection interrupted")\n'})
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', plugin=False)
    guarded = run(tmp_path)
    assert guarded.returncode == native.returncode == 2, guarded.stdout + guarded.stderr
    title, line = cli.block(guarded)
    assert '; run ended early (exit 2); ' in title, title
    assert line == 'tests: no test ran; 1 collection error; 1 selected test did not run' + STEP
    receipt = cache.read_last(cfg, cache.PARTIAL)
    assert cache.saved_pytest_tests(receipt) == dict(selection_known=True, collection_errors=['tests/test_broken.py'],
                                                  items={'tests/test_good.py::test_good': dict(selected=True, phases={})})
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == line


def test_tests_line_precedes_every_red_after_a_project_test_failed(tmp_path):
    _window(tmp_path, days=3)
    _write(tmp_path, {'tests/test_other.py': 'def test_other(): assert False\n',
                      'src/app/orders.py': '# flowguard: same ACCEPT ref\ndef accept(days: int) -> bool:\n'
                                           '    return days <= 4\n'})
    guarded = run(tmp_path)
    assert guarded.returncode == 1, guarded.stdout + guarded.stderr
    title, tests, first_red, *rest = cli.block(guarded)
    assert int(TITLE.fullmatch(title).group(1)) > 0 and '; 1 test failed; ' in title, title
    assert tests == 'tests: 2 of 2 selected ran, 1 failed' and first_red.startswith('red: rule WINDOW: ')
    assert all(not line.startswith('tests: ') for line in rest)
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests and shown[shown.index(title) + 2].startswith('red: rule WINDOW: ')


def test_early_agreement_red_leaves_ordinary_cases_unrun_without_calling_them_failed(tmp_path):
    _window(tmp_path)
    _write(tmp_path, {'conftest.py': '''
        import pytest
        from flowguard.intent.plugin import IntentItem

        @pytest.hookimpl(wrapper=True)
        def pytest_collection_finish(session):
            result = yield
            session.items.sort(key=lambda item: not isinstance(item, IntentItem))
            return result
    '''})
    guarded = run(tmp_path, '-x')
    assert guarded.returncode == 1 and '1 failed' in guarded.stdout, guarded.stdout + guarded.stderr
    title, first_red, *rest = cli.block(guarded)
    assert '; run ended early (exit 1): 0 of 2 selected tests ran, the rest not checked; ' in title
    assert first_red.startswith('red: rule WINDOW: ')
    assert not any(row.startswith('tests: ') for row in rest)
    shown = cli.last(tmp_path).splitlines()
    assert title in shown and 'pytest: exit 1, 1 failed, stopped early (-x)' in shown
    assert not any(row.startswith('tests: ') for row in shown)


def test_setup_only_failure_describes_the_setup_and_does_not_claim_the_body_ran(tmp_path):
    _project(tmp_path, {'tests/test_cases.py': '''
        import pytest

        @pytest.fixture
        def blocked():
            raise RuntimeError('setup failed first')

        def test_cases(blocked):
            assert False, 'body was called'
    '''})
    guarded = run(tmp_path, '--setup-only')
    assert guarded.returncode == 1 and '1 error' in guarded.stdout, guarded.stdout + guarded.stderr
    assert 'body was called' not in guarded.stdout
    _, line = cli.block(guarded)
    assert line == 'tests: no test body ran (--setup-only); 1 failed during setup or teardown' + STEP


@pytest.mark.parametrize('case', ['duplicates', 'failed setup'])
def test_early_title_and_tests_line_count_the_same_native_execution(tmp_path, case):
    cases = 'def test_first(): assert False\ndef test_later(): pass\n'
    if case == 'failed setup':
        cases = '''
            import pytest

            @pytest.fixture
            def blocked():
                raise RuntimeError('setup failed first')

            def test_first(blocked):
                assert False

            def test_later():
                pass
        '''
        args, ran, selected, summary = ('-x',), 0, 2, '1 error'
    else:
        args = ('-x', '--keep-duplicates', 'tests/test_cases.py', 'tests/test_cases.py')
        ran, selected, summary = 1, 4, '1 failed'
    _project(tmp_path, {'tests/test_cases.py': cases})
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', *args, plugin=False)
    guarded = run(tmp_path, *args)
    assert guarded.returncode == native.returncode == 1 and summary in native.stdout and summary in guarded.stdout
    title, tests = cli.block(guarded)
    assert f'run ended early (exit 1): {ran} of {selected} selected tests ran, the rest not checked;' in title, title
    unrun = selected - 1
    assert tests == (f'tests: {ran} of {selected} selected ran, 1 failed; '
                     f'{unrun} selected test{"s" * (unrun != 1)} did not run' + STEP), tests
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests, shown


@pytest.mark.parametrize('mixed', [False, True], ids=['only xfailed', 'passed and skipped too'])
def test_xfail_without_a_body_keeps_the_native_expected_failure_status(tmp_path, mixed):
    cases = '''
        import pytest

        @pytest.mark.xfail(run=False, reason='fixture marks a known expected failure')
        def test_expected():
            assert False
    '''
    if mixed:
        cases += '''
        def test_ready():
            pass

        @pytest.mark.skipif(True, reason='fixture uses a supported platform skip')
        def test_skipped():
            assert False
        '''
    _project(tmp_path, {'tests/test_cases.py': cases})
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', plugin=False)
    guarded = run(tmp_path)
    assert guarded.returncode == native.returncode == 0 and '1 xfailed' in native.stdout and '1 xfailed' in guarded.stdout
    title, *rows = cli.block(guarded)
    if mixed:
        assert '1 passed, 1 skipped, 1 xfailed' in native.stdout and '1 passed, 1 skipped, 1 xfailed' in guarded.stdout
        assert title.partition(': ')[2].rpartition('; ')[0] == '0 red' and rows == [], guarded.stdout
    else:
        assert '; no test body ran; ' in title, title
        assert rows == ['tests: 0 of 1 selected ran, 0 failed; 1 xfailed' + STEP], guarded.stdout


def test_check_without_intent_rules_is_one_line(tmp_path, monkeypatch, capsys):
    cfg = _project(tmp_path, {'tests/test_present.py': 'def test_present(): pass\n'})
    assert run(tmp_path).returncode == 0
    earlier = cache.read_last(cfg)
    assert cache.saved_pytest_tests(earlier)['items']
    calls = cli.calls(monkeypatch)
    assert cli.check(cfg) == 0
    title, = cli.block(capsys.readouterr().out)
    assert not calls and '; no project tests run; ' in title
    assert not any(row.startswith('tests: ') for row in cli.last(tmp_path).splitlines())


def test_check_uses_the_current_batch_and_does_not_replay_the_last_result(tmp_path, monkeypatch, capsys):
    _window(tmp_path, days=3)
    cfg = load_config(tmp_path)
    calls = cli.calls(monkeypatch)
    assert cli.check(cfg) == 0
    title, = cli.block(capsys.readouterr().out)
    assert len(calls) == 1 and '; no project tests run; ' not in title
    calls.clear()

    assert cli.check(cfg) == 0
    title, = cli.block(capsys.readouterr().out)
    assert not calls and '; no project tests run; ' in title

    _write(tmp_path, {'tests/test_other.py': 'def test_other(): assert False\n'})
    assert cli.check(cfg, everything=True) == 1
    title, tests, first_red, *_ = cli.block(capsys.readouterr().out)
    assert len(calls) == 1 and '; 1 test failed; ' in title and first_red.startswith('red: ')
    assert tests == 'tests: 2 of 2 selected ran, 1 failed'
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests


def test_current_batches_keep_an_earlier_failure_and_count_a_shared_test_once():
    first = signals.PytestBatch({'exit': 1}, dict(selection_known=True, collection_errors=[], items={
        'test_fee.py::test_fee': dict(selected=True, phases=dict(call='failed')),
        'test_fee.py::test_later': dict(selected=True, phases={}),
    }), ('ended early',))
    second = signals.PytestBatch({'exit': 0}, dict(selection_known=True, collection_errors=[], items={
        'test_fee.py::test_fee': dict(selected=True, phases=dict(call='passed')),
        'test_fee.py::test_extra': dict(selected=True, phases=dict(call='passed')),
    }))
    assert signals.pytest_test_report([first, second], check=True) == (
        '1 test failed', 'tests: 2 of 3 selected ran, 1 failed; 1 selected test did not run; across 2 pytest batches' + STEP)
