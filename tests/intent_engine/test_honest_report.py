"""The terminal's test facts come from the session that just reported."""
from contextlib import closing
from importlib.util import find_spec
import os
from pathlib import Path
import re
from shutil import copytree, ignore_patterns
import subprocess
import sys
import xml.etree.ElementTree as ET

import flowguard
import pytest

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from flowguard.structure import build
from tests.intent_engine import _cli_fixture as cli
from tests.intent_engine.test_last_run import _window
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_pytest_run_receipts import _project
from tests.intent_engine.test_static_check import _write


TITLE = re.compile(r'^FlowGuard \d+\.\d+ \(.*\): (\d+) red[,;].*;? \d+\.\d s$')
STEP = ' -> run the full suite before reporting the tests as passed'
FLOWGUARD_FAILURE = 'FlowGuard code failed during pytest'


def _native_internal_run(root, *arguments, guarded=True, terminal=True):
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONPATH=cli.SOURCE)
    plugin = 'flowguard.intent.plugin' if guarded else 'no:flowguard.intent.plugin'
    display = ('-q',) if terminal else ('-p', 'no:terminal')
    return subprocess.run([sys.executable, '-u', '-m', 'pytest', *display, '-p', plugin, *arguments], cwd=root,
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)


@pytest.mark.parametrize(('hook', 'argument', 'phase', 'finished'), [
    ('pytest_configure', 'config', 'configuration', False),
    ('pytest_sessionstart', 'session', 'session start', False),
    ('pytest_collection_modifyitems', 'items', 'collection', True),
])
@pytest.mark.parametrize('own', [True, False], ids=['FlowGuard fault', 'project fault'])
def test_native_internal_error_keeps_its_origin_and_the_pytest_exit(tmp_path, hook, argument, phase, finished, own):
    failing_line = 'object()' if own else 'ProjectLine()'
    cfg = _project(tmp_path, {'tests/test_startup.py': 'def test_startup(): pass\n', 'conftest.py': f'''
        from pathlib import Path
        import pytest
        from flowguard.intent.signals import title

        class ProjectLine:
            @property
            def name(self):
                raise RuntimeError('project hook failure')

        @pytest.hookimpl(tryfirst=True)
        def {hook}({argument}):
            title([{failing_line}], baseline=None, kind='HEAD', seconds=0)

        def pytest_sessionfinish(session, exitstatus):
            Path('session-finished').touch()
    '''})
    marker = tmp_path / 'session-finished'
    native = _native_internal_run(tmp_path, guarded=False)
    assert marker.exists() is finished
    marker.unlink(missing_ok=True)
    guarded = _native_internal_run(tmp_path)
    assert guarded.returncode == native.returncode == 3, guarded.stdout
    assert marker.exists() is finished
    error = "AttributeError: 'object' object has no attribute 'name'" if own else 'RuntimeError: project hook failure'
    assert 'INTERNALERROR> ' + error in native.stdout and 'INTERNALERROR> ' + error in guarded.stdout
    title, tests, *findings = cli.block(guarded)
    assert guarded.stdout.index('INTERNALERROR> ' + error) < guarded.stdout.index(title)
    assert '; run ended early (exit 3); ' in title
    assert TITLE.fullmatch(title).group(1) == str(int(own))
    assert tests == 'tests: no test ran' + ('; ' + FLOWGUARD_FAILURE if own else '') + STEP
    receipt = cache.read_last(cfg, cache.PARTIAL)
    assert receipt['pytest']['exit'] == 3 and not receipt.get('started')
    diagnostic = receipt['pytest']['internal_error']
    assert diagnostic['phase'] == phase and diagnostic['item'] is None
    assert diagnostic['origin'] == ('flowguard' if own else 'pytest')
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests
    if own:
        line, = findings
        assert re.fullmatch(r'red: session: FlowGuard internal error during ' + phase + ': ' + re.escape(error)
                            + r' \(flowguard/intent/signals\.py:\d+ <genexpr>\)', line), line
        assert shown[shown.index(title) + 2] == line
    else:
        assert findings == []
        assert 'FlowGuard internal error' not in '\n'.join(shown)
        assert re.fullmatch(r'pytest internal error during ' + phase + ': RuntimeError: project hook failure'
                            r' \(conftest\.py:\d+ name\)', shown[shown.index(title) + 2])
    assert any('Traceback (most recent call last)' in row for row in shown)


def _attribute_failure():
    """The interpreter's exact diagnostic for a failed write, independently of the recorder."""
    with pytest.raises(AttributeError) as caught:
        object().unrecorded_arguments = False
    return f'AttributeError: {caught.value}'


def test_recorder_internal_error_keeps_the_current_item_and_earlier_complete_run(tmp_path):
    cfg = _project(tmp_path, {'tests/test_solo.py': '''
        def test_passed():
            pass

        def test_solo():
            pass

        def test_unrun():
            pass

        def test_filtered():
            pass
    '''})
    assert run(tmp_path).returncode == 0
    full = cache.read_last(cfg)
    _write(tmp_path, {'conftest.py': '''
        from pathlib import Path
        import pytest
        from flowguard.intent.runtime import Runtime

        @pytest.hookimpl(tryfirst=True)
        def pytest_runtest_logreport(report):
            if report.nodeid.endswith('::test_solo') and report.when == 'call':
                Runtime(Path.cwd())._record(object(), None, raised=True)
    '''})
    native = _native_internal_run(tmp_path, '-k', 'not filtered', guarded=False)
    guarded = _native_internal_run(tmp_path, '-k', 'not filtered', '--junitxml=run.xml')
    assert guarded.returncode == native.returncode == 3, guarded.stdout
    error = _attribute_failure()
    for output in (native.stdout, guarded.stdout):
        assert 'INTERNALERROR> ' + error in output.splitlines()
    title, tests, red = cli.block(guarded)
    assert tests == ('tests: 2 of 3 selected ran, 0 failed; 1 selected test did not run; '
                     '1 deselected (-k not filtered) not run; '
                     + FLOWGUARD_FAILURE + STEP)
    assert re.fullmatch(r'red: session: FlowGuard internal error in tests/test_solo\.py::test_solo: '
                        + re.escape(error) + r' \(flowguard/intent/runtime\.py:\d+ _record\)', red)
    assert guarded.stdout.index('INTERNALERROR> ' + error) < guarded.stdout.index(title)
    assert cache.read_last(cfg) == full
    partial = cache.read_last(cfg, cache.PARTIAL)
    assert partial['pytest']['internal_error'] == dict(phase='call', item='tests/test_solo.py::test_solo',
                                                      origin='flowguard')
    evidence = cache.saved_pytest_tests(partial)['items']
    assert evidence['tests/test_solo.py::test_passed']['phases'] == dict(setup='passed', call='passed', teardown='passed')
    assert evidence['tests/test_solo.py::test_solo']['phases'] == dict(setup='passed', call='passed')
    assert evidence['tests/test_solo.py::test_unrun']['phases'] == {}
    assert evidence['tests/test_solo.py::test_filtered'] == dict(selected=False, phases={})
    xml = ET.parse(tmp_path / 'run.xml')
    failures = list(xml.findall(".//testcase[@classname='flowguard'][@name='session']/failure"))
    assert len(failures) == 1 and red in failures[0].text


def _scale_project(tmp_path, *, drift):
    cfg = _project(tmp_path, {
        'app.py': '''
            # flowguard: same SCALE ref
            def reference(value: int) -> int:
                return value * 2

            # flowguard: same SCALE
            def copy(value: int) -> int:
                return value * 2
        ''',
        'tests/test_values.py': '''
            from app import reference

            def test_first():
                assert reference(3) == 6

            def test_second():
                assert reference(4) == 8

            def test_third():
                assert reference(5) == 10
        ''',
    })
    assert run(tmp_path).returncode == 0
    full = cache.read_last(cfg)
    if drift:
        app = tmp_path / 'app.py'
        app.write_text('return value * 3'.join(app.read_text(encoding='utf-8').rsplit('return value * 2', 1)),
                       encoding='utf-8')
    return cfg, full


@pytest.mark.parametrize('own', [True, False], ids=['FlowGuard fault', 'project fault'])
def test_native_internal_error_preserves_the_comparison_already_reached(tmp_path, own):
    cfg, full = _scale_project(tmp_path, drift=True)
    failure = 'Runtime(Path.cwd())._record(object(), None, raised=True)' if own else \
        'raise RuntimeError("project teardown hook failed")'
    _write(tmp_path, {'conftest.py': f'''
        from pathlib import Path
        from flowguard.intent.runtime import Runtime

        def pytest_runtest_logreport(report):
            if report.nodeid.endswith('::test_second') and report.when == 'teardown':
                {failure}
    '''})
    native = _native_internal_run(tmp_path, guarded=False)
    guarded = _native_internal_run(tmp_path)
    assert guarded.returncode == native.returncode == 3, guarded.stdout
    error = _attribute_failure() if own else \
        'RuntimeError: project teardown hook failed'
    for output in (native.stdout, guarded.stdout):
        assert 'INTERNALERROR> ' + error in output.splitlines()

    title, tests, *findings = cli.block(guarded)
    assert f'(since {full["baseline"][:7]}' in title
    assert TITLE.fullmatch(title).group(1) == str(1 + own)
    assert '; run ended early (exit 3): 2 of 3 selected tests ran, the rest not checked; ' in title
    assert tests == ('tests: 2 of 3 selected ran, 0 failed; 1 selected test did not run'
                     + ('; ' + FLOWGUARD_FAILURE if own else '') + STEP)
    copy_red, = [line for line in findings if line.startswith('red: same SCALE: ')]
    assert 'on value=3' in copy_red and 'returns 6' in copy_red and 'returns 9' in copy_red
    assert guarded.stdout.index('INTERNALERROR> ' + error) < guarded.stdout.index(title)

    assert cache.read_last(cfg) == full
    partial = cache.read_last(cfg, cache.PARTIAL)
    assert partial['baseline'] == full['baseline'] and partial['pytest']['exit'] == 3
    diagnostic = partial['pytest']['internal_error']
    assert diagnostic['phase'] == 'teardown' and diagnostic['item'] == 'tests/test_values.py::test_second'
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests and shown.count(copy_red) == 1
    if own:
        red, = [line for line in findings if line.startswith('red: session: FlowGuard internal error in ')]
        assert 'tests/test_values.py::test_second: ' + error in red and shown.count(red) == 1
        assert diagnostic['origin'] == 'flowguard'
    else:
        assert findings == [copy_red] and diagnostic['origin'] == 'pytest'
        detail, = [line for line in shown if line.startswith('pytest internal error in ')]
        assert 'tests/test_values.py::test_second: ' + error in detail and 'conftest.py:' in detail
        assert shown.index(copy_red) < shown.index(detail)


@pytest.mark.parametrize('terminal', [True, False], ids=['terminal', 'no terminal'])
def test_early_internal_error_prints_when_the_task_cache_refuses_it(tmp_path, terminal):
    cfg = _project(tmp_path, {'tests/test_startup.py': 'def test_startup(): pass\n', 'conftest.py': '''
        import errno
        import pytest
        from flowguard.intent import cache
        from flowguard.intent.signals import title

        def refuse(con, payload):
            raise OSError(errno.EACCES, 'receipt write refused')

        @pytest.hookimpl(tryfirst=True)
        def pytest_configure(config):
            cache.save_last = refuse
            title([object()], baseline=None, kind='HEAD', seconds=0)
    '''})
    guarded = _native_internal_run(tmp_path, terminal=terminal)
    assert guarded.returncode == 3, guarded.stdout
    assert 'INTERNALERROR> AttributeError:' in guarded.stdout
    assert 'FlowGuard: show --last could not keep the internal error (AttributeError):' in guarded.stdout
    assert 'receipt write refused' in guarded.stdout
    title, tests, red = cli.block(guarded)
    assert '; run ended early (exit 3); ' in title and tests.startswith('tests: no test ran')
    assert red.startswith('red: session: FlowGuard internal error during configuration:')
    assert cache.read_last(cfg, cache.PARTIAL) is None


def test_check_renders_one_block_for_an_internal_error_before_sessionfinish(tmp_path, capsys):
    cfg = _project(tmp_path, {'tests/test_startup.py': 'def test_startup(): pass\n', 'conftest.py': '''
        from flowguard.intent.signals import title

        def pytest_sessionstart(session):
            title([object()], baseline=None, kind='HEAD', seconds=0)
    '''})
    assert cli.check(cfg, everything=True) == 1
    output = capsys.readouterr().out
    title, tests, red = cli.block(output)
    assert '; run ended early (exit 3); ' in title and tests == 'tests: no test ran; ' + FLOWGUARD_FAILURE + STEP
    assert red.startswith('red: session: FlowGuard internal error during session start: AttributeError:')
    assert output.index('INTERNALERROR> AttributeError:') < output.index(title)
    assert cache.read_last(cfg, cache.PARTIAL) is None
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1:shown.index(title) + 3] == [tests, red]


@pytest.mark.parametrize('disagreement', [True, False], ids=['real copy finding', 'project error only'])
def test_check_keeps_the_native_project_traceback_with_its_saved_findings(tmp_path, capsys, disagreement):
    cfg, _ = _scale_project(tmp_path, drift=disagreement)
    _write(tmp_path, {'conftest.py': '''
        def pytest_runtest_logreport(report):
            if report.nodeid.endswith('::test_second') and report.when == 'teardown':
                raise RuntimeError('project teardown hook failed')
    '''})
    assert cli.check(cfg, everything=True) == 1
    output = capsys.readouterr().out
    title, tests, red = cli.block(output)
    assert '; run ended early (exit 3): 2 of 3 selected tests ran, the rest not checked; ' in title
    prefix = 'red: same SCALE: ' if disagreement else 'red: pytest: exit 3 '
    assert red.startswith(prefix)
    assert output.index('INTERNALERROR> RuntimeError: project teardown hook failed') < output.index(title)
    assert sum(bool(TITLE.fullmatch(row)) for row in output.splitlines()) == 1

    saved = cache.read_last(cfg)
    assert saved['run'] == 'check' and cache.read_last(cfg, cache.PARTIAL) is None
    error, = saved['pytest_internal_errors']
    assert error['phase'] == 'teardown' and error['item'] == 'tests/test_values.py::test_second'
    shown = cli.last(tmp_path).splitlines()
    start = shown.index(title)
    assert shown[start + 1:start + 3] == [tests, red]
    assert shown.count('    Traceback (most recent call last):') == 1
    detail = 'pytest internal error in tests/test_values.py::test_second: RuntimeError: project teardown hook failed'
    assert sum(row.startswith(detail) for row in shown) == 1
    assert sum(row.strip() == 'RuntimeError: project teardown hook failed' for row in shown) == 1
    assert not any('INTERNALERROR>' in row for row in shown)


@pytest.mark.parametrize('own', [True, False], ids=['FlowGuard faults', 'project faults'])
def test_check_keeps_each_actual_batch_internal_error(tmp_path, capsys, own):
    failure = 'title([object() if batch == "first" else 0], baseline=None, kind="HEAD", seconds=0)' if own else \
        'raise RuntimeError("project error in " + batch + " batch")'
    cfg = _project(tmp_path, {'tests/test_check.py': 'def test_ready(): pass\n', 'conftest.py': f'''
        import os
        from flowguard.intent.signals import title

        def pytest_sessionstart(session):
            batch = os.environ['FLOWGUARD_TEST_BATCH']
            {failure}
    '''})
    assert cli.check(cfg, everything=True, before_main='''
import os
from flowguard.intent import cli

one_batch = cli._check

def two_batches(*args, **kwargs):
    os.environ['FLOWGUARD_TEST_BATCH'] = 'first'
    one_batch(*args, **kwargs)
    os.environ['FLOWGUARD_TEST_BATCH'] = 'second'
    return one_batch(*args, **kwargs)

cli._check = two_batches
''') == 1
    output = capsys.readouterr().out
    title, tests, *reds = cli.block(output)
    assert 'across 2 pytest batches' in tests
    assert len(reds) == (2 if own else 1)
    assert sum(bool(TITLE.fullmatch(row)) for row in output.splitlines()) == 1
    saved = cache.read_last(cfg)
    assert bool(saved.get('pytest_internal_errors')) is not own
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests
    assert shown.count('    Traceback (most recent call last):') == 2
    if own:
        first, second = reds
        assert 'AttributeError: \'object\' object has no attribute \'name\'' in first
        assert 'AttributeError: \'int\' object has no attribute \'name\'' in second
        assert shown.count(first) == shown.count(second) == 1
    else:
        errors = saved['pytest_internal_errors']
        assert len(errors) == 2 and all(error['phase'] == 'session start' for error in errors)
        assert 'project error in first batch' in errors[0]['text']
        assert 'project error in second batch' in errors[1]['text']
        for batch in ('first', 'second'):
            assert sum(row.strip() == f'RuntimeError: project error in {batch} batch' for row in shown) == 1
        assert not any('INTERNALERROR>' in row for row in shown)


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


_FAILING_TITLE = '''\
from flowguard.intent.signals import title

class ProjectLine:
    @property
    def name(self):
        raise AssertionError('FlowGuard appeared in the application traceback')
'''


@pytest.mark.parametrize('phase', ['call', 'collect'])
@pytest.mark.parametrize('own_error', [True, False], ids=['product frame', 'project frame'])
def test_pytest_failure_cause_follows_the_innermost_frame(tmp_path, phase, own_error):
    argument = 'object()' if own_error else 'ProjectLine()'
    call = f'title([{argument}], baseline=None, kind="HEAD", seconds=0)'
    source = _FAILING_TITLE + (f'\ndef test_case():\n    {call}\n' if phase == 'call' else f'\n{call}\n')
    file = 'tests/test_case.py'
    cfg = _project(tmp_path, {file: source})
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', plugin=False)
    guarded = run(tmp_path)
    collection = phase == 'collect'
    assert guarded.returncode == native.returncode == (2 if collection else 1), guarded.stdout + guarded.stderr
    error = "AttributeError: 'object' object has no attribute 'name'" if own_error else \
        'AssertionError: FlowGuard appeared in the application traceback'
    assert error in native.stdout and error in guarded.stdout, guarded.stdout
    assert 'flowguard/intent/signals.py' in guarded.stdout.replace('\\', '/'), guarded.stdout

    title, line = cli.block(guarded)
    assert TITLE.fullmatch(title).group(1) == '0'
    cause = '; ' + FLOWGUARD_FAILURE if own_error else ''
    if collection:
        assert line == 'tests: no test ran; 1 collection error' + cause + STEP
        receipt = cache.read_last(cfg, cache.PARTIAL)
        tests = cache.saved_pytest_tests(receipt)
        assert tests['collection_errors'] == [file]
        assert tests.get('flowguard_collection_errors', []) == ([file] if own_error else [])
        assert 'run ended early (exit 2)' in title and receipt['pytest']['errors'] == 1
        node = file
    else:
        receipt = cache.read_last(cfg)
        node = file + '::test_case'
        entry = cache.saved_pytest_tests(receipt)['items'][node]
        assert entry['phases'] == dict(setup='passed', call='failed', teardown='passed')
        assert entry.get('flowguard_errors', []) == (['call'] if own_error else [])
        assert line == f'tests: 1 of 1 selected ran, {int(not own_error)} failed' + cause
        assert ('; 1 test failed; ' in title) == (not own_error)
        assert receipt['pytest']['failed'] == 1
    reading = cache.read(cfg)['tests'][node]
    assert reading['kind'] == ('flowguard_error' if own_error else 'code') and reading['phase'] == phase
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == line


def test_own_checkout_does_not_classify_its_test_as_a_flowguard_pytest_error(tmp_path):
    package = tmp_path / 'flowguard'
    copytree(Path(flowguard.__file__).resolve().parent, package, ignore=ignore_patterns('__pycache__'))
    cfg = _project(tmp_path, {'tests/test_case.py': '''\
        from pathlib import Path
        import flowguard
        from flowguard.intent.signals import title

        def test_case():
            assert Path(flowguard.__file__).resolve().parent == Path(__file__).resolve().parents[1] / 'flowguard'
            title([object()], baseline=None, kind='HEAD', seconds=0)
    '''})
    # Index the entire copied package during setup. The child still runs the real test and classifies its failure.
    with closing(build(cfg.root, roots=cfg.roots, workers=1)) as graph:
        assert graph.node('flowguard.intent.signals:title')['file'] == 'flowguard/intent/signals.py'
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'flowguard.intent.plugin'], cwd=tmp_path,
                            env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'), capture_output=True, text=True,
                            timeout=60)
    assert result.returncode == 1 and "AttributeError: 'object' object has no attribute 'name'" in result.stdout, result.stdout
    title, tests, *other = cli.block(result)
    assert '; 1 test failed; ' in title and tests == 'tests: 1 of 1 selected ran, 1 failed'
    assert all(FLOWGUARD_FAILURE not in line for line in other)
    assert cache.read(cfg)['tests']['tests/test_case.py::test_case']['kind'] == 'code'


def test_refused_process_exit_keeps_its_existing_cause(tmp_path):
    cfg = _project(tmp_path, {'pyproject.toml': '[tool.flowguard]\nskip_policy="forbid"\n',
                              'tests/test_case.py': 'import os\ndef test_case(): os._exit(0)\n'})
    result = run(tmp_path)
    assert result.returncode == 1 and 'would end or replace the test process' in result.stdout, result.stdout
    assert FLOWGUARD_FAILURE not in result.stdout
    assert cache.read(cfg)['tests']['tests/test_case.py::test_case']['kind'] == 'code'


def test_a_deliberate_agreement_red_does_not_report_a_failed_project_test(tmp_path):
    _window(tmp_path)
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    title, first_red, *rest = cli.block(result)
    assert int(TITLE.fullmatch(title).group(1)) > 0 and first_red.startswith('red: rule WINDOW: ')
    assert all(not row.startswith('tests: ') for row in rest)
    assert not any(row.startswith('tests: ') for row in cli.last(tmp_path).splitlines())


def test_check_counts_project_failures_separately_from_a_flowguard_exception(tmp_path, capsys):
    _window(tmp_path, days=3)
    _write(tmp_path, {'tests/test_other.py': '''\
        from flowguard.intent.signals import title

        def test_project_fails():
            assert False

        def test_flowguard_fails():
            title([object()], baseline=None, kind='HEAD', seconds=0)
    '''})
    assert cli.check(load_config(tmp_path), everything=True) == 1
    output = capsys.readouterr().out
    title, tests, first_red, *_ = cli.block(output)
    assert '2 failed' in output and '; 1 test failed; ' in title
    assert tests == 'tests: 3 of 3 selected ran, 1 failed; ' + FLOWGUARD_FAILURE
    assert first_red.startswith('red: ')
    shown = cli.last(tmp_path).splitlines()
    assert shown[shown.index(title) + 1] == tests


def _subtest_run_pair(tmp_path, terminal):
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONPATH=cli.SOURCE)
    if terminal:
        native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', plugin=False, env=env)
        guarded = run(tmp_path, env=env)
        return native, guarded
    command = [sys.executable, '-m', 'pytest', '-p', 'no:terminal', '-p']
    options = dict(cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    native = subprocess.run([*command, 'no:flowguard.intent.plugin'], **options)
    guarded = subprocess.run([*command, 'flowguard.intent.plugin'], **options)
    return native, guarded


def _check_unittest_subtest_origin(tmp_path, terminal, project_failure):
    source = '''\
import unittest
from flowguard.intent.signals import title

class Cases(unittest.TestCase):
    def test_subtests(self):
        with self.subTest('FlowGuard failure'):
            title([object()], baseline=None, kind='HEAD', seconds=0)
'''
    # Pytest 8's unittest adapter reports a subTest failure through its parent's call.
    # The separate method lets pytest observe the project exception as well.
    if project_failure == 'subtest':
        source += '\n    def test_project(self):\n        with self.subTest("project failure"):\n            assert False\n'
    elif project_failure == 'direct':
        source += '\n    def test_project(self):\n        raise AssertionError("contains 1 failed subtest")\n'
    cfg = _project(tmp_path, {'tests/test_subtests.py': source})
    native, guarded = _subtest_run_pair(tmp_path, terminal)
    assert guarded.returncode == native.returncode == 1, guarded.stdout + guarded.stderr
    failed = int(project_failure is not None)
    selected = 1 + failed
    if terminal:
        summary = f'{selected} failed'
        assert summary in native.stdout and summary in guarded.stdout
    title, tests = cli.block(guarded)
    assert ('; 1 test failed; ' in title) == bool(failed)
    assert tests == f'tests: {selected} of {selected} selected ran, {failed} failed; ' + FLOWGUARD_FAILURE
    saved = cache.saved_pytest_tests(cache.read_last(cfg))['items']
    phases = dict(setup='passed', call='failed', teardown='passed')
    assert saved['tests/test_subtests.py::Cases::test_subtests'] == dict(
        selected=True, phases=phases, flowguard_errors=['call'])
    if project_failure is not None:
        assert saved['tests/test_subtests.py::Cases::test_project'] == dict(selected=True, phases=phases)


@pytest.mark.parametrize('terminal', [True, False], ids=['terminal', 'no terminal'])
@pytest.mark.parametrize('project_failure', [None, 'subtest', 'direct'])
def test_subtests_keep_their_real_cause_and_the_native_parent_outcome(tmp_path, terminal, project_failure):
    if find_spec('_pytest.subtests') is None:
        _check_unittest_subtest_origin(tmp_path, terminal, project_failure)
        return

    source = '''\
from flowguard.intent.signals import title

def test_subtests(subtests):
    with subtests.test('FlowGuard failure'):
        title([object()], baseline=None, kind='HEAD', seconds=0)
'''
    if project_failure == 'subtest':
        source += '    with subtests.test("project failure"):\n        assert False\n'
    elif project_failure == 'direct':
        source += '    raise AssertionError("contains 1 failed subtest")\n'
    cfg = _project(tmp_path, {'tests/test_subtests.py': source})
    native, guarded = _subtest_run_pair(tmp_path, terminal)
    assert guarded.returncode == native.returncode == 1, guarded.stdout + guarded.stderr
    if terminal:
        summary = f'{2 + (project_failure == "subtest")} failed'
        assert summary in native.stdout and summary in guarded.stdout
    title, tests = cli.block(guarded)
    failed = int(project_failure is not None)
    assert ('; 1 test failed; ' in title) == bool(failed)
    assert tests == f'tests: 1 of 1 selected ran, {failed} failed; ' + FLOWGUARD_FAILURE
    saved = cache.saved_pytest_tests(cache.read_last(cfg))['items']['tests/test_subtests.py::test_subtests']
    assert saved['subtests'] == ['failed'] * (1 + (project_failure == 'subtest'))
    assert saved['flowguard_subtest_errors'] == [0]
    assert saved['phases']['call'] == ('failed' if terminal or project_failure == 'direct' else 'passed')
    assert saved.get('flowguard_errors', []) == (['call'] if terminal and project_failure is None else [])


def _check_buffered_parent_retry(tmp_path, project_attempt):
    cfg = _project(tmp_path, {
        'tests/test_cases.py': f'''
            from pathlib import Path
            from flowguard.intent.signals import title

            def test_case():
                attempted = Path('attempted')
                attempt = 'last' if attempted.exists() else 'first'
                attempted.touch()
                if attempt == {project_attempt!r}:
                    assert False
                title([object()], baseline=None, kind='HEAD', seconds=0)
        ''',
        'conftest.py': '''
            import pytest
            from _pytest.runner import runtestprotocol

            @pytest.hookimpl(tryfirst=True)
            def pytest_runtest_protocol(item, nextitem):
                first = runtestprotocol(item, nextitem=nextitem, log=False)
                assert [report.when for report in first if report.failed] == ['call']
                for report in first:
                    if report.failed:
                        report.outcome = 'rerun'
                    item.ihook.pytest_runtest_logreport(report=report)
                for report in runtestprotocol(item, nextitem=nextitem, log=False):
                    item.ihook.pytest_runtest_logreport(report=report)
                return True

            @pytest.hookimpl(tryfirst=True)
            def pytest_report_teststatus(report, config):
                if report.outcome == 'rerun':
                    return 'rerun', 'R', 'RERUN'
        ''',
    })
    native = run(tmp_path, '-p', 'no:flowguard.intent.plugin', plugin=False)
    (tmp_path / 'attempted').unlink()
    guarded = run(tmp_path)
    assert guarded.returncode == native.returncode == 1, guarded.stdout + guarded.stderr
    assert '1 failed, 1 rerun' in native.stdout and '1 failed, 1 rerun' in guarded.stdout
    title, tests = cli.block(guarded)
    project_failed = project_attempt == 'last'
    assert ('; 1 test failed; ' in title) == project_failed
    hint = '' if project_failed else '; ' + FLOWGUARD_FAILURE
    assert tests == f'tests: 1 of 1 selected ran, {int(project_failed)} failed' + hint
    saved = cache.saved_pytest_tests(cache.read_last(cfg))['items']['tests/test_cases.py::test_case']
    first = dict(phases=dict(setup='passed', call='rerun', teardown='passed'))
    last = dict(phases=dict(setup='passed', call='failed', teardown='passed'))
    if not project_failed:
        last['flowguard_errors'] = ['call']
    assert saved == dict(selected=True, executions=[first, last])


@pytest.mark.parametrize('project_attempt', [None, 'first', 'last'])
def test_buffered_subtest_retry_counts_only_the_final_attempt(tmp_path, project_attempt):
    if find_spec('_pytest.subtests') is None:
        _check_buffered_parent_retry(tmp_path, project_attempt)
        return

    cfg = _project(tmp_path, {
        'tests/test_subtests.py': f'''
            from pathlib import Path
            from flowguard.intent.signals import title

            def test_subtests(subtests):
                attempted = Path('attempted')
                attempt = 'last' if attempted.exists() else 'first'
                attempted.touch()
                with subtests.test('package failure'):
                    title([object()], baseline=None, kind='HEAD', seconds=0)
                if attempt == {project_attempt!r}:
                    with subtests.test('project failure'):
                        assert False
        ''',
        'conftest.py': '''
            import pytest
            from _pytest.runner import runtestprotocol
            from _pytest.subtests import failed_subtests_key

            @pytest.hookimpl(tryfirst=True)
            def pytest_runtest_protocol(item, nextitem):
                node = getattr(item, 'id', item.nodeid)
                failed = item.config.stash[failed_subtests_key]
                # Subtests log immediately even when these parent reports are buffered.
                first = runtestprotocol(item, nextitem=nextitem, log=False)
                assert failed[node] > 0
                for report in first:
                    if report.when == 'call':
                        report.outcome = 'rerun'
                    item.ihook.pytest_runtest_logreport(report=report)
                del failed[node]
                for report in runtestprotocol(item, nextitem=nextitem, log=False):
                    item.ihook.pytest_runtest_logreport(report=report)
                return True
        ''',
    })
    guarded = run(tmp_path)
    assert guarded.returncode == 1 and '1 rerun' in guarded.stdout, guarded.stdout + guarded.stderr
    title, tests = cli.block(guarded)
    project_failures = int(project_attempt == 'last')
    assert ('; 1 test failed; ' in title) == bool(project_failures)
    assert tests == f'tests: 1 of 1 selected ran, {project_failures} failed; ' + FLOWGUARD_FAILURE
    saved = cache.saved_pytest_tests(cache.read_last(cfg))['items']['tests/test_subtests.py::test_subtests']
    first, last = saved['executions']
    assert first == dict(phases=dict(setup='passed', call='rerun', teardown='passed'),
                         subtests=['failed'] * (1 + (project_attempt == 'first')), flowguard_subtest_errors=[0])
    assert last['phases'] == dict(setup='passed', call='failed', teardown='passed')
    assert last['subtests'] == ['failed'] * (1 + project_failures) and last['flowguard_subtest_errors'] == [0]
    assert last.get('flowguard_errors', []) == ([] if project_failures else ['call'])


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
