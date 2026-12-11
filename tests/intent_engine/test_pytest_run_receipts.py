"""Pytest records what it collected, what it ran, and a start with no verdict."""
from importlib.util import find_spec
import os
import subprocess
import sys
import time

import pytest

from flowguard import __version__
from flowguard.intent import cache, cli
from flowguard.intent.config import load_config
from tests.intent_engine._cli_fixture import SOURCE, block, last
from tests.intent_engine.test_last_run import _slot, _window
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


def _project(root, files):
    _commit(root, {'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\n', **files})
    assert _flowguard(root, 'new-task')[0] == 0
    return load_config(root)


def test_test_store_holds_the_reported_ordinary_phases(tmp_path):
    cfg = _project(tmp_path, {'tests/test_phases.py': '''
        import pytest

        @pytest.mark.parametrize('value', [1], ids=['case:one'])
        def test_pass(value):
            assert value == 1

        @pytest.fixture
        def bad_setup():
            raise RuntimeError('separate setup failure')

        def test_setup(bad_setup):
            pass

        @pytest.fixture
        def bad_teardown():
            yield
            raise RuntimeError('separate teardown failure')

        def test_both(bad_teardown):
            assert False

        @pytest.mark.skipif(True, reason='fixture uses the supported platform skip')
        def test_skipped():
            assert False

        @pytest.mark.xfail(reason='fixture expects failure')
        def test_xfail():
            assert False

        @pytest.mark.xfail(reason='fixture expects failure', strict=False)
        def test_xpass():
            pass

        @pytest.mark.xfail(reason='fixture expects failure', strict=True)
        def test_strict_xpass():
            pass
    '''})
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', plugin=False)
    guarded = run(tmp_path)
    assert guarded.returncode == native.returncode == 1, guarded.stdout + guarded.stderr
    for count in ('2 failed', '1 passed', '1 skipped', '1 xfailed', '1 xpassed', '2 errors'):
        assert count in native.stdout and count in guarded.stdout, (count, native.stdout, guarded.stdout)
    receipt = cache.read_last(cfg)
    assert receipt['pytest'] == dict(errors=2, exit=1, failed=2, stopped='')
    passed = dict(setup='passed', call='passed', teardown='passed')
    outcomes = {'test_pass[case:one]': passed,
                'test_setup': dict(setup='failed', teardown='passed'),
                'test_both': dict(passed, call='failed', teardown='failed'),
                'test_skipped': dict(setup='skipped', teardown='passed'),
                'test_xfail': dict(passed, call='xfailed'), 'test_xpass': dict(passed, call='xpassed'),
                'test_strict_xpass': dict(passed, call='failed')}
    items = {'tests/test_phases.py::' + name: dict(selected=True, phases=phases) for name, phases in outcomes.items()}
    assert cache.saved_pytest_tests(receipt) == dict(selection_known=True, collection_errors=[], items=items)
    assert 'tests not recorded by FlowGuard 7.0' not in last(tmp_path)


def test_test_store_distinguishes_deselection_and_ending_before_a_selected_test(tmp_path):
    cfg = _project(tmp_path, {'tests/test_cases.py': '''
        def test_first(): assert False
        def test_never_started(): pass
        def test_excluded(): pass
    '''})
    result = run(tmp_path, '-k', 'not excluded', '-x')
    assert result.returncode == 1 and '1 failed, 1 deselected' in result.stdout, result.stdout + result.stderr
    first, unrun, excluded = ('tests/test_cases.py::test_' + name for name in ('first', 'never_started', 'excluded'))
    tests = cache.saved_pytest_tests(cache.read_last(cfg, cache.PARTIAL))
    assert tests == dict(selection_known=True, collection_errors=[], items={
        first: dict(selected=True, phases=dict(setup='passed', call='failed', teardown='passed')),
        unrun: dict(selected=True, phases={}), excluded: dict(selected=False, phases={}),
    })
    result = run(tmp_path, '-k', 'no_item_matches')
    assert result.returncode == 5, result.stdout + result.stderr
    assert cache.saved_pytest_tests(cache.read_last(cfg, cache.PARTIAL)) == dict(
        selection_known=True, collection_errors=[],
        items={node: dict(selected=False, phases={}) for node in (first, unrun, excluded)})


def test_only_the_generated_sentinel_is_excluded_from_test_evidence(tmp_path):
    cfg = _project(tmp_path, {'tests/test_business.py': 'def test_flowguard_intent(): pass\n'})
    code, output = _flowguard(tmp_path, 'init')
    assert code == 0, output
    business = 'tests/test_business.py::test_flowguard_intent'
    sentinel = 'tests/test_flowguard_intent.py::test_flowguard_intent'

    result = run(tmp_path, '-vv')
    assert result.returncode == 0, result.stdout + result.stderr
    assert business + ' PASSED' in result.stdout and sentinel + ' PASSED' in result.stdout, result.stdout
    complete = cache.read_last(cfg)
    assert cache.saved_pytest_tests(complete)['items'] == {business: dict(
        selected=True, phases=dict(setup='passed', call='passed', teardown='passed'))}

    result = run(tmp_path, '-vv', '-k', 'not test_business')
    assert result.returncode == 0 and '1 deselected' in result.stdout, result.stdout + result.stderr
    assert business + ' PASSED' not in result.stdout and sentinel + ' PASSED' in result.stdout, result.stdout
    assert cache.saved_pytest_tests(cache.read_last(cfg, cache.PARTIAL))['items'] == {
        business: dict(selected=False, phases={})}
    assert cache.read_last(cfg) == complete


def test_an_ordinary_test_in_the_reserved_sentinel_path_is_still_recorded(tmp_path):
    cfg = _project(tmp_path, {
        'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\naddopts="-p flowguard.intent.plugin"\n',
        'tests/test_flowguard_intent.py': 'def test_flowguard_intent():\n    assert 2 + 2 == 4\n',
    })
    result = run(tmp_path, plugin=False)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    receipt = cache.saved_pytest_tests(cache.read_last(cfg))
    assert receipt['items'] == {'tests/test_flowguard_intent.py::test_flowguard_intent': dict(
        selected=True, phases=dict(setup='passed', call='passed', teardown='passed'))}


def test_generated_sentinel_stays_excluded_through_an_aliased_root(tmp_path):
    root, alias = tmp_path / 'project', tmp_path / 'alias'
    cfg = _project(root, {'tests/test_business.py': 'def test_flowguard_intent(): pass\n'})
    code, output = _flowguard(root, 'init')
    assert code == 0, output
    if os.name == 'nt':
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(root)], check=True, capture_output=True, timeout=20)
    else:
        alias.symlink_to(root, target_is_directory=True)

    result = run(alias, '-vv', '--rootdir', str(alias), '-c', str(alias / 'pyproject.toml'), str(alias / 'tests'))
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert 'test_flowguard_intent.py::test_flowguard_intent PASSED' in result.stdout, result.stdout
    receipt = cache.saved_pytest_tests(cache.read_last(cfg))
    assert receipt['items'] == {'tests/test_business.py::test_flowguard_intent': dict(
        selected=True, phases=dict(setup='passed', call='passed', teardown='passed'))}


def test_early_stop_before_a_same_name_test_keeps_the_prior_full_receipt(tmp_path):
    cfg = _project(tmp_path, {
        'tests/test_a.py': '''
            import os

            def test_first():
                assert not os.environ.get('FLOWGUARD_FIXTURE_STOP_EARLY')
        ''',
        'tests/test_business.py': 'def test_flowguard_intent(): pass\n',
    })
    assert run(tmp_path).returncode == 0
    complete = cache.read_last(cfg)
    result = run(tmp_path, '-x', env=dict(os.environ, FLOWGUARD_FIXTURE_STOP_EARLY='1'))
    assert result.returncode == 1 and '1 failed' in result.stdout and '1 passed' not in result.stdout, result.stdout
    partial = cache.read_last(cfg, cache.PARTIAL)
    assert partial is not None and partial['selection'] == ['ended early']
    assert cache.read_last(cfg) == complete
    assert cache.saved_pytest_tests(partial)['items'] == {
        'tests/test_a.py::test_first': dict(selected=True, phases=dict(setup='passed', call='failed', teardown='passed')),
        'tests/test_business.py::test_flowguard_intent': dict(selected=True, phases={}),
    }


def test_store_keeps_repeated_native_invocations_separate(tmp_path):
    cfg = _project(tmp_path, {'tests/test_repeat.py': '''
        from pathlib import Path

        def test_repeat():
            stamp = Path('first-execution')
            first = not stamp.exists()
            stamp.touch()
            assert not first
    '''})
    stamp = tmp_path / 'first-execution'
    stamp.touch()
    assert run(tmp_path).returncode == 0
    complete = cache.read_last(cfg)
    stamp.unlink()

    arguments = ('--keep-duplicates', 'tests/test_repeat.py', 'tests/test_repeat.py')
    result = run(tmp_path, *arguments)
    assert result.returncode == 1 and '1 failed, 1 passed' in result.stdout, result.stdout + result.stderr
    node = 'tests/test_repeat.py::test_repeat'
    failed = dict(setup='passed', call='failed', teardown='passed')
    passed = dict(failed, call='passed')
    tests = cache.saved_pytest_tests(cache.read_last(cfg, cache.PARTIAL))
    assert tests['items'] == {node: dict(selected=True, selected_count=2, reported_count=2,
                                        executions=[dict(phases=failed), dict(phases=passed)])}

    stamp.unlink()
    early = run(tmp_path, '-x', '--keep-duplicates', 'tests', 'tests')
    assert early.returncode == 1 and '1 failed' in early.stdout and '1 passed' not in early.stdout, early.stdout
    title, tests = block(early)
    assert 'run ended early (exit 1): 1 of 2 selected tests ran, the rest not checked;' in title, title
    assert tests == ('tests: 1 of 2 selected ran, 1 failed; 1 selected test did not run '
                     '-> run the full suite before reporting the tests as passed'), tests
    partial = cache.read_last(cfg, cache.PARTIAL)
    assert partial['selection'] == ['ended early'] and cache.read_last(cfg) == complete
    tests = cache.saved_pytest_tests(partial)
    assert tests['items'] == {node: dict(selected=True, selected_count=2, reported_count=1, phases=failed)}


def test_native_rerun_is_readable_and_does_not_count_as_a_second_selected_item(tmp_path):
    cfg = _project(tmp_path, {
        'tests/test_attempt.py': '''
            from pathlib import Path

            def test_attempt():
                attempted = Path('attempted')
                was_attempted = attempted.exists()
                attempted.touch()
                assert was_attempted and not Path('keep-failing').exists()
        ''',
        'conftest.py': '''
            import pytest
            from _pytest.runner import runtestprotocol

            @pytest.hookimpl(tryfirst=True)
            def pytest_runtest_protocol(item, nextitem):
                reports = runtestprotocol(item, nextitem=nextitem, log=False)
                failed = any(report.failed for report in reports)
                for report in reports:
                    if report.failed:
                        report.outcome = 'rerun'
                    item.ihook.pytest_runtest_logreport(report=report)
                if failed:
                    runtestprotocol(item, nextitem=nextitem)
                return True

            @pytest.hookimpl(tryfirst=True)
            def pytest_report_teststatus(report, config):
                if report.outcome == 'rerun':
                    return 'rerun', 'R', 'RERUN'
        ''',
    })
    result = run(tmp_path)
    assert result.returncode == 0 and '1 passed, 1 rerun' in result.stdout, result.stdout + result.stderr
    complete = cache.read_last(cfg)
    node = 'tests/test_attempt.py::test_attempt'
    first = dict(setup='passed', call='rerun', teardown='passed')
    passed, failed = dict(first, call='passed'), dict(first, call='failed')
    assert cache.saved_pytest_tests(complete)['items'] == {node: dict(
        selected=True, executions=[dict(phases=first), dict(phases=passed)])}
    assert 'last run: pytest' in last(tmp_path)

    (tmp_path / 'keep-failing').touch()
    result = run(tmp_path, '-x', '--keep-duplicates', 'tests', 'tests')
    assert result.returncode == 1 and '1 failed, 1 rerun' in result.stdout, result.stdout + result.stderr
    partial = cache.read_last(cfg, cache.PARTIAL)
    assert partial['selection'] == ['ended early'] and cache.read_last(cfg) == complete
    assert cache.saved_pytest_tests(partial)['items'] == {node: dict(
        selected=True, selected_count=2, reported_count=1, executions=[dict(phases=first), dict(phases=failed)])}


def test_store_reads_the_final_report_after_outer_pytest_wrappers(tmp_path):
    cfg = _project(tmp_path, {
        'tests/test_result.py': 'def test_result(): pass\n',
        'conftest.py': '''
            import pytest

            @pytest.hookimpl(wrapper=True, tryfirst=True)
            def pytest_runtest_makereport(item, call):
                report = yield
                if report.when == 'call':
                    report.outcome = 'failed'
                    report.longrepr = 'Native final call failed'
                return report
        ''',
    })
    result = run(tmp_path)
    assert result.returncode == 1 and 'Native final call failed' in result.stdout, result.stdout + result.stderr
    tests = cache.saved_pytest_tests(cache.read_last(cfg))
    assert tests['items'] == {'tests/test_result.py::test_result': dict(
        selected=True, phases=dict(setup='passed', call='failed', teardown='passed'))}


@pytest.mark.parametrize('terminal', [True, False])
def test_subtest_reports_stay_separate_from_ordinary_test_invocations(tmp_path, terminal):
    native_subtests = find_spec('_pytest.subtests') is not None
    if native_subtests:
        source = '''
            def test_subtests(subtests):
                with subtests.test('first check'):
                    assert False
                with subtests.test('second check'):
                    assert True
        '''
        node = 'tests/test_subtests.py::test_subtests'
    else:
        source = '''
            import unittest

            class Cases(unittest.TestCase):
                def test_subtests(self):
                    with self.subTest('first check'):
                        self.assertTrue(False)
                    with self.subTest('second check'):
                        self.assertTrue(True)
        '''
        node = 'tests/test_subtests.py::Cases::test_subtests'
    cfg = _project(tmp_path, {'tests/test_subtests.py': source})
    environment = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
                       PYTHONPATH=SOURCE + os.pathsep + os.environ.get('PYTHONPATH', ''))
    if terminal:
        result = run(tmp_path, env=environment)
    else:
        result = subprocess.run([sys.executable, '-m', 'pytest', '-p', 'no:terminal', '-p', 'flowguard.intent.plugin'],
                                cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=60)
    assert result.returncode == 1, result.stdout + result.stderr
    tests = cache.saved_pytest_tests(cache.read_last(cfg))
    call = 'passed' if native_subtests and not terminal else 'failed'
    item = dict(selected=True, phases=dict(setup='passed', call=call, teardown='passed'))
    if native_subtests:
        item['subtests'] = ['failed', 'passed']
    assert tests['items'] == {node: item}


@pytest.mark.parametrize('mode', ['--collect-only', '--setup-only', '--setup-plan'])
def test_non_running_pytest_modes_keep_the_previous_full_result(tmp_path, mode):
    cfg = _project(tmp_path, {'tests/test_value.py': '''
        import pytest
        from pathlib import Path

        @pytest.fixture
        def observed_setup():
            Path('setup-ran').touch()

        def test_value(observed_setup):
            Path('call-ran').touch()
            assert False
    '''})
    assert run(tmp_path).returncode == 1
    (tmp_path / 'call-ran').unlink()
    (tmp_path / 'setup-ran').unlink()
    complete = cache.read_last(cfg)

    collected = run(tmp_path, mode)
    assert collected.returncode == 0 and not (tmp_path / 'call-ran').exists(), collected.stdout + collected.stderr
    assert (tmp_path / 'setup-ran').exists() == (mode == '--setup-only')
    shown = last(tmp_path).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: partial pytest at '), shown
    assert shown[0].endswith(f' ({mode})'), shown
    assert shown[1] == f'pytest {mode}: exit 0, no test ran', shown
    assert 'pytest: exit 1, 1 failed' in shown and 'did not report' not in '\n'.join(shown), shown
    assert cache.read_last(cfg) == complete
    partial = cache.read_last(cfg, cache.PARTIAL)
    assert 'started' not in partial
    test = 'tests/test_value.py::test_value'
    tests = cache.saved_pytest_tests(partial)
    phases = dict(setup='passed', teardown='passed') if mode == '--setup-only' else {}
    assert tests == dict(selection_known=True, collection_errors=[], items={test: dict(selected=True, phases=phases)})


def test_killed_pytest_leaves_one_start_note_above_the_full_result(tmp_path):
    cfg = _project(tmp_path, {'tests/test_value.py': '''
        import os
        from pathlib import Path
        import time

        def test_fast():
            pass

        def test_wait():
            if os.environ.get('FLOWGUARD_FIXTURE_WAIT'):
                Path('fixture-waiting').touch()
                time.sleep(120)
    '''})
    assert run(tmp_path, '-k', 'test_fast').returncode == 0
    assert run(tmp_path).returncode == 0
    complete = cache.read_last(cfg)
    assert cache.read_last(cfg, cache.PARTIAL) is None
    brief = _flowguard(tmp_path)[1]
    environment = dict(os.environ, FLOWGUARD_FIXTURE_WAIT='1',
                       PYTHONPATH=SOURCE + os.pathsep + os.environ.get('PYTHONPATH', ''))
    with subprocess.Popen([sys.executable, '-m', 'pytest', '-q', '-p', 'flowguard.intent.plugin'], cwd=tmp_path,
                          env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        deadline = time.monotonic() + 30
        ready = tmp_path / 'fixture-waiting'
        pending = None
        while proc.poll() is None and time.monotonic() < deadline:
            pending = cache.read_last(cfg, cache.PARTIAL)
            if pending is not None and pending.get('started') is not None and ready.is_file():
                break
            time.sleep(0.02)
        if proc.poll() is None:
            proc.kill()
        output, _ = proc.communicate(timeout=30)
    assert ready.is_file() and proc.returncode != 0, output.decode(errors='replace')
    assert pending is not None and pending['started'] > complete['stamp'], (pending, complete)
    assert pending['stamp'] is None and not pending['lines'], pending
    at = cli._when(pending['started'])
    shown = last(tmp_path).splitlines()
    assert shown[0] == f'FlowGuard {__version__}: a pytest run started at {at} did not report', shown
    assert shown[1].startswith(f'FlowGuard {__version__} last run: pytest at '), shown
    assert shown[2] == 'pytest: exit 0, 0 failed', shown
    fact = (f'the last pytest run (started {at}) gave no result: killed or crashed before '
            "FlowGuard's verdict -> rerun it; python -m flowguard show --last")
    current = _flowguard(tmp_path)[1]
    assert current.splitlines().count(fact) == 1
    assert current.replace(fact + '\n', '') == brief
    assert cache.read_last(cfg) == complete

    assert run(tmp_path).returncode == 0
    assert 'did not report' not in last(tmp_path)
    assert cache.read_last(cfg, cache.PARTIAL) is None
    assert _flowguard(tmp_path)[1] == brief


def test_older_reports_preserve_a_newer_pytest_start_without_stale_lines(tmp_path):
    cfg = load_config(tmp_path)
    cache.keep_last(cfg, _slot(cache.REPO, 10.0, run='pytest'))
    cache.keep_last(cfg, _slot(cache.PARTIAL, 20.0, run='pytest'))
    cache.keep_last(cfg, started=(cache.PARTIAL, 30.0, 'pytest', 0))
    cache.keep_last(cfg, started=(cache.PARTIAL, 40.0, 'pytest', 0))
    cache.keep_last(cfg, _slot(cache.PARTIAL, 30.0, run='pytest'))
    pending = cache.read_last(cfg, cache.PARTIAL)
    assert (pending['started'], pending['stamp']) == (40.0, 30.0)

    cache.keep_last(cfg, _slot(cache.REPO, 35.0, run='pytest'))
    pending = cache.read_last(cfg, cache.PARTIAL)
    assert (pending['started'], pending['stamp']) == (40.0, None)
    cache.keep_last(cfg, _slot(cache.REPO, 40.0, run='pytest'))
    assert cache.read_last(cfg, cache.PARTIAL) is None


def test_setup_only_does_not_evaluate_the_intent_items(tmp_path):
    _window(tmp_path, days=3)
    _write(tmp_path, {'conftest.py': '''
        from pathlib import Path
        from flowguard.intent.plugin import IntentItem

        evaluate = IntentItem.evaluate_verified

        def mark_evaluation(self):
            Path('intent-ran').touch()
            return evaluate(self)

        IntentItem.evaluate_verified = mark_evaluation
    '''})
    assert _flowguard(tmp_path, 'new-task')[0] == 0
    result = run(tmp_path, '--setup-only')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / 'intent-ran').exists()
    assert 'pytest --setup-only: exit 0, no test ran' in last(tmp_path)


def test_mixed_file_and_node_selection_updates_only_the_complete_file(tmp_path):
    cfg = _project(tmp_path, {
        'tests/test_a.py': 'def test_old(): assert False\n',
        'tests/test_b.py': 'def test_x(): pass\ndef test_y(): assert False\n',
    })
    assert run(tmp_path).returncode == 1
    earlier = cache.read(cfg)['test_collection']
    _write(tmp_path, {'tests/test_a.py': 'def test_new(): pass\n'})
    no_match = run(tmp_path, 'tests/test_a.py::missing')
    assert no_match.returncode == 4 and 'ERROR: not found:' in no_match.stderr, no_match.stdout + no_match.stderr
    assert cache.read(cfg)['test_collection'] == earlier
    assert run(tmp_path, '-k', 'test_new').returncode == 0
    assert cache.read(cfg)['test_collection'] == earlier
    assert 'no longer collected' not in last(tmp_path)

    assert run(tmp_path, 'tests/test_a.py', 'tests/test_b.py::test_x').returncode == 0
    data = cache.read(cfg)
    assert data['test_collection']['tests/test_b.py'] == earlier['tests/test_b.py']
    replacement = data['test_collection']['tests/test_a.py']
    assert replacement['tests'] == ['tests/test_a.py::test_new']
    assert 'tests/test_b.py::test_y' in data['tests'] and 'tests/test_a.py::test_old' not in data['tests']
    shown = last(tmp_path)
    at = cli._when(replacement['stamp'])
    assert f'tests/test_a.py::test_old: no longer collected (file collected at {at})' in shown, shown
    assert 'tests/test_b.py::test_y: failed' in shown, shown
    assert '1 earlier failure not rerun' in _flowguard(tmp_path)[1]


def test_unfiltered_collection_retires_renamed_parameter_ids(tmp_path):
    def tests(suffix, expected):
        return (f'import pytest\n@pytest.mark.parametrize("value", [1, 2], ids=["one-{suffix}", "two-{suffix}"])\n'
                f'def test_value(value): assert value > {expected}\n')

    cfg = _project(tmp_path, {'tests/test_ids.py': tests('old', 2)})
    assert run(tmp_path).returncode == 1
    previous = cache.read(cfg)['test_collection']
    _write(tmp_path, {'tests/test_ids.py': tests('new', 0)})
    assert run(tmp_path, 'tests/test_ids.py::test_value[one-new]').returncode == 0
    for selected in (('-k', 'one-new'), ('-m', 'not slow'), ('--deselect', 'tests/test_ids.py::test_value[two-new]')):
        assert run(tmp_path, '--collect-only', *selected).returncode == 0
        assert cache.read(cfg)['test_collection'] == previous
    assert '2 earlier failures not rerun' in _flowguard(tmp_path)[1]

    assert run(tmp_path, '--collect-only').returncode == 0
    assert 'not rerun' not in _flowguard(tmp_path)[1]
    shown = last(tmp_path)
    assert 'tests/test_ids.py::test_value[one-old]: no longer collected' in shown, shown
    assert 'tests/test_ids.py::test_value[two-old]: no longer collected' in shown, shown
    assert cache.read(cfg)['test_collection']['tests/test_ids.py']['tests'] == [
        'tests/test_ids.py::test_value[one-new]', 'tests/test_ids.py::test_value[two-new]']


def test_collection_error_does_not_replace_a_complete_file_receipt(tmp_path):
    cfg = _project(tmp_path, {
        'tests/test_a.py': 'def test_old(): assert False\n',
        'tests/test_b.py': 'def test_b(): pass\n',
    })
    assert run(tmp_path).returncode == 1
    previous = cache.read(cfg)['test_collection']
    _write(tmp_path, {'tests/test_a.py': 'def test_new(): pass\n',
                      'tests/test_b.py': 'raise ImportError("fixture collection failed")\n'})
    result = run(tmp_path, '--collect-only', '--continue-on-collection-errors')
    assert result.returncode == 1 and 'fixture collection failed' in result.stdout, result.stdout + result.stderr
    assert cache.read(cfg)['test_collection'] == previous


@pytest.mark.parametrize('final_wrapper', [False, True])
def test_collection_error_saves_partial_even_when_every_collected_test_runs(tmp_path, final_wrapper):
    cfg = _project(tmp_path, {'tests/test_a.py': 'def test_first(): pass\n',
                             'tests/test_b.py': 'def test_second(): pass\n',
                             'tests/test_flowguard_intent.py': cli.SENTINEL})
    assert run(tmp_path).returncode == 0
    complete = cache.read_last(cfg)
    earlier_files = cache.read(cfg)['test_collection']
    if final_wrapper:
        _write(tmp_path, {'conftest.py': '''
            import pytest

            @pytest.hookimpl(wrapper=True, tryfirst=True)
            def pytest_make_collect_report(collector):
                report = yield
                if collector.nodeid == 'tests/test_b.py':
                    report.outcome = 'failed'
                    report.longrepr = 'fixture collection failed'
                return report
        '''})
    else:
        _write(tmp_path, {'tests/test_b.py': 'raise ImportError("fixture collection failed")\n'})
    result = run(tmp_path, '--continue-on-collection-errors')
    assert result.returncode == 1 and 'fixture collection failed' in result.stdout, result.stdout + result.stderr
    assert '2 passed, 1 error' in result.stdout, result.stdout
    partial = cache.read_last(cfg, cache.PARTIAL)
    test = 'tests/test_a.py::test_first'
    assert partial['selection'] == ['collection failed']
    assert partial['pytest']['exit'] == 1
    if not final_wrapper:
        assert partial['pytest'] == dict(errors=1, exit=1, failed=0, stopped='')
    assert cache.saved_pytest_tests(partial) == dict(selection_known=True, collection_errors=['tests/test_b.py'],
        items={test: dict(selected=True, phases=dict(setup='passed', call='passed', teardown='passed'))})
    assert 'started' not in partial and partial['stamp'] > complete['stamp']
    assert cache.read_last(cfg) == complete and cache.read(cfg)['test_collection'] == earlier_files


def test_unfiltered_empty_collection_can_retire_the_only_test(tmp_path):
    cfg = _project(tmp_path, {'tests/test_value.py': 'def test_old(): assert False\n'})
    assert run(tmp_path).returncode == 1
    _write(tmp_path, {'tests/test_value.py': '"""The unsupported case was removed."""\n'})
    result = run(tmp_path, '--collect-only')
    assert result.returncode == 5, result.stdout + result.stderr
    assert cache.read(cfg)['test_collection']['tests/test_value.py']['tests'] == []
    assert 'pytest --collect-only: exit 5, no test ran' in last(tmp_path)
    assert 'tests/test_value.py::test_old: no longer collected' in last(tmp_path)
