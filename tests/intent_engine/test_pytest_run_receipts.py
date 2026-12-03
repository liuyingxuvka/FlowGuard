"""Pytest records what it collected, what it ran, and a start with no verdict."""
import os
import subprocess
import sys
import time

import pytest

from flowguard import __version__
from flowguard.intent import cache, cli
from flowguard.intent.config import load_config
from tests.intent_engine._cli_fixture import SOURCE, last
from tests.intent_engine.test_last_run import _slot, _window
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


def _project(root, files):
    _commit(root, {'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\n', **files})
    assert _flowguard(root, 'new-task')[0] == 0
    return load_config(root)


@pytest.mark.parametrize('mode', ['--collect-only', '--setup-only', '--setup-plan'])
def test_non_running_pytest_modes_keep_the_previous_full_result(tmp_path, mode):
    cfg = _project(tmp_path, {'tests/test_value.py': '''
        from pathlib import Path

        def test_value():
            Path('call-ran').touch()
            assert False
    '''})
    assert run(tmp_path).returncode == 1
    (tmp_path / 'call-ran').unlink()
    complete = cache.read_last(cfg)

    collected = run(tmp_path, mode)
    assert collected.returncode == 0 and not (tmp_path / 'call-ran').exists(), collected.stdout + collected.stderr
    shown = last(tmp_path).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: partial pytest at '), shown
    assert shown[0].endswith(f' ({mode})'), shown
    assert shown[1] == f'pytest {mode}: exit 0, no test ran', shown
    assert 'pytest: exit 1, 1 failed' in shown and 'did not report' not in '\n'.join(shown), shown
    assert cache.read_last(cfg) == complete
    assert 'started' not in cache.read_last(cfg, cache.PARTIAL)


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
    assert cache.read_last(cfg) == complete and _flowguard(tmp_path)[1] == brief

    assert run(tmp_path).returncode == 0
    assert 'did not report' not in last(tmp_path)
    assert cache.read_last(cfg, cache.PARTIAL) is None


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


def test_unfiltered_empty_collection_can_retire_the_only_test(tmp_path):
    cfg = _project(tmp_path, {'tests/test_value.py': 'def test_old(): assert False\n'})
    assert run(tmp_path).returncode == 1
    _write(tmp_path, {'tests/test_value.py': '"""The unsupported case was removed."""\n'})
    result = run(tmp_path, '--collect-only')
    assert result.returncode == 5, result.stdout + result.stderr
    assert cache.read(cfg)['test_collection']['tests/test_value.py']['tests'] == []
    assert 'pytest --collect-only: exit 5, no test ran' in last(tmp_path)
    assert 'tests/test_value.py::test_old: no longer collected' in last(tmp_path)
