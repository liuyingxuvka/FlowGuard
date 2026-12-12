"""Capture only native pytest item identities, outcomes and selection on synthetic tests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


CONFTEST = """
import json
import os
from pathlib import Path

selected, deselected, collection, reports = [], [], [], {}


def pytest_collection_finish(session):
    selected[:] = [item.nodeid for item in session.items]


def pytest_deselected(items):
    deselected.extend(item.nodeid for item in items)


def pytest_collectreport(report):
    if report.failed:
        collection.append(report.nodeid)


def pytest_runtest_logreport(report):
    phase = {'outcome': report.outcome}
    if hasattr(report, 'wasxfail'):
        phase['expected_failure'] = True
    reports.setdefault(report.nodeid, {})[report.when] = phase


def pytest_sessionfinish(session, exitstatus):
    result = dict(exit=int(exitstatus), selected=selected, deselected=deselected,
                  collection_errors=collection, reports=reports)
    Path(os.environ['FG32_NATIVE_OUTCOMES']).write_text(json.dumps(result, sort_keys=True))
"""

TESTS = """
import pytest


def test_01_ok():
    pass


def test_02_failure():
    assert False


@pytest.fixture
def broken_teardown():
    yield
    pytest.fail('teardown failed')


def test_03_double_failure(broken_teardown):
    assert False


@pytest.fixture
def broken_setup():
    pytest.fail('setup failed')


def test_04_setup_only_failure(broken_setup):
    assert False


@pytest.mark.skip(reason='fixture intentionally does not run')
def test_05_skip():
    assert False


@pytest.mark.xfail(reason='fixture expects failure')
def test_06_xfail():
    assert False


@pytest.mark.xfail(reason='fixture expects failure')
def test_07_xpass():
    pass


@pytest.mark.xfail(reason='fixture expects failure', strict=True)
def test_08_strict_xpass():
    pass


@pytest.mark.parametrize('quantity', [pytest.param(1, id='trial-one')])
def test_09_named_parameter(quantity):
    assert quantity == 1
"""

CASES = {
    'full': (1, ('test_reports.py',)),
    'subset': (0, ('-k', 'named_parameter', 'test_reports.py')),
    'collect': (0, ('--collect-only', 'test_reports.py')),
    'setup-only': (1, ('--setup-only', 'test_reports.py')),
    'first-failure': (1, ('-x', 'test_reports.py')),
    'collection-aborts': (2, ()),
    'collection-continues': (1, ('--continue-on-collection-errors', '-k', 'named_parameter')),
    'no-selection': (5, ('-k', 'never_matches', 'test_reports.py')),
}

output = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='native-outcome-') as location:
    root = Path(location)
    (root / 'conftest.py').write_text(CONFTEST, encoding='utf-8')
    (root / 'test_reports.py').write_text(TESTS, encoding='utf-8')
    (root / 'test_broken.py').write_text("raise RuntimeError('synthetic collection failure')\n", encoding='utf-8')
    observed = {}
    for label, (expected, options) in CASES.items():
        result = root / (label + '.json')
        env = {key: value for key, value in os.environ.items() if key not in {'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'}}
        env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONNOUSERSITE='1', FG32_NATIVE_OUTCOMES=str(result))
        run = subprocess.run([sys.executable, '-I', '-m', 'pytest', '-q', *options], cwd=root,
                             env=env, capture_output=True, text=True, check=False)
        assert run.returncode == expected, (label, run.returncode, run.stdout, run.stderr)
        observed[label] = json.loads(result.read_text(encoding='utf-8'))

full = observed['full']['reports']
assert 'call' not in full['test_reports.py::test_04_setup_only_failure']
assert full['test_reports.py::test_03_double_failure']['call']['outcome'] == 'failed'
assert full['test_reports.py::test_03_double_failure']['teardown']['outcome'] == 'failed'
assert full['test_reports.py::test_06_xfail']['call'] == {'outcome': 'skipped', 'expected_failure': True}
assert full['test_reports.py::test_07_xpass']['call'] == {'outcome': 'passed', 'expected_failure': True}
assert full['test_reports.py::test_08_strict_xpass']['call'] == {'outcome': 'failed'}
assert len(observed['first-failure']['selected']) == 9
assert len(observed['first-failure']['reports']) == 2
assert observed['collection-aborts']['collection_errors'] == ['test_broken.py']
assert observed['collection-aborts']['reports'] == {}
assert observed['collection-continues']['collection_errors'] == ['test_broken.py']
assert observed['collection-continues']['reports']['test_reports.py::test_09_named_parameter[trial-one]']['call'] == {'outcome': 'passed'}
assert observed['collect']['reports'] == {}
assert not any('call' in phases for phases in observed['setup-only']['reports'].values())
output.write_text(json.dumps(observed, sort_keys=True, indent=2) + '\n', encoding='utf-8')
print(f'{len(observed)} native pytest controls verified')
