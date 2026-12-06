"""A project owns its ordinary pytest outcomes whether FlowGuard is present or not."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from flowguard.intent.cli import init
from flowguard.intent.config import load_config


ROOT = Path(__file__).resolve().parents[2]
PLUGIN = 'flowguard.intent.plugin'
LAUNCH = '''import sys
from importlib.util import find_spec
site, source, *arguments = sys.argv[1:]
sys.path.insert(0, site)
if source:
    sys.path.insert(0, source)
else:
    assert find_spec('flowguard') is None
from pytest import main
raise SystemExit(main(arguments))
'''


@pytest.fixture(scope='module')
def pytest_site(tmp_path_factory):
    # Keep the actual pytest and its dependencies, with neither FlowGuard nor
    # a site's .pth files. This does not depend on PyPI access in a test run.
    site = tmp_path_factory.mktemp('pytest-without-flowguard')
    for package in ('pytest', '_pytest', 'py', 'pluggy', 'iniconfig', 'packaging', 'pygments', 'colorama'):
        spec = importlib.util.find_spec(package)
        if spec is not None:
            path = Path(spec.origin)
            if spec.submodule_search_locations is None:
                shutil.copyfile(path, site / path.name)
            else:
                shutil.copytree(path.parent, site / package)
    return site


def _pytest(root, site, *args, installed=False, autoload=False):
    environment = {key: value for key, value in os.environ.items() if not key.startswith('PYTEST_')}
    if not autoload:
        environment['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
    return subprocess.run([sys.executable, '-IS', '-c', LAUNCH, str(site), str(ROOT) if installed else '', '-q', *args],
                          cwd=root, env=environment, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('healthy', [True, False])
def test_optional_checks_preserve_native_status_and_test_counts(tmp_path, pytest_site, healthy):
    tests = tmp_path / 'tests'
    tests.mkdir()
    test = tests / 'test_application.py'
    test.write_text(f'def test_application(): assert 1 + 1 == {2 if healthy else 3}\n')
    (tmp_path / 'pyproject.toml').write_text('[tool.flowguard]\nintent = "tests"\n')
    native = _pytest(tmp_path, pytest_site)
    assert native.returncode == (0 if healthy else 1), native.stdout + native.stderr
    assert init(load_config(tmp_path)) == 0
    # The migration must bypass a pure intent file which used a native pytest
    # filename, while preserving the native file inside cfg.intent above.
    (tests / 'test_guard.py').write_text('''from flowguard.intent import rule

@rule('READY', decides='synthetic readiness', fields={'ready': bool}, source='assumed: ready is required')
def READY(ready):
    return ready
''')
    for installed, options, reason in ((False, [], 'is unavailable'),
                                       (True, ['-p', 'no:' + PLUGIN], 'was disabled')):
        result = _pytest(tmp_path, pytest_site, *options, installed=installed)
        assert result.returncode == native.returncode, result.stdout + result.stderr
        assert ('1 passed' if healthy else '1 failed') in result.stdout, result.stdout
        assert result.stdout.count('FlowGuard checks did not run:') == 1, result.stdout
        assert result.stdout.strip().endswith(f'FlowGuard checks did not run: the pytest plugin {reason}.'), result.stdout
        assert 'test_flowguard_intent' not in result.stdout and ' skipped' not in result.stdout, result.stdout
        for selection in ('tests/test_flowguard_intent.py', 'tests/test_flowguard_intent.py::test_flowguard_intent'):
            target = _pytest(tmp_path, pytest_site, *options, selection, installed=installed)
            assert target.returncode == 5 and 'no tests ran' in target.stdout, target.stdout + target.stderr


def test_an_explicitly_disabled_plugin_keeps_mixed_intent_module_tests(tmp_path, pytest_site):
    intent = tmp_path / 'tests/intent'
    intent.mkdir(parents=True)
    assert init(load_config(tmp_path)) == 0
    (intent / 'test_mixed.py').write_text('''from flowguard.intent import rule

@rule('READY', decides='synthetic readiness', fields={'ready': bool}, source='assumed: ready is required')
def READY(ready):
    return ready

def test_native_failure():
    assert False
''')
    result = _pytest(tmp_path, pytest_site, '-p', 'no:' + PLUGIN, installed=True)
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'test_mixed.py::test_native_failure' in result.stdout and '1 failed' in result.stdout, result.stdout
    bare = _pytest(tmp_path, pytest_site)
    assert bare.returncode == 2 and 'ModuleNotFoundError' in bare.stdout, bare.stdout + bare.stderr


def test_optional_collection_keeps_the_original_syntax_error(tmp_path, pytest_site):
    intent = tmp_path / 'tests/intent'
    intent.mkdir(parents=True)
    (intent / 'test_invalid.py').write_text('from flowguard.intent import rule\n\ndef broken(:\n')
    native = _pytest(tmp_path, pytest_site)
    assert init(load_config(tmp_path)) == 0
    result = _pytest(tmp_path, pytest_site)
    assert result.returncode == native.returncode == 2, result.stdout + result.stderr
    assert 'test_invalid.py' in result.stdout and 'SyntaxError: invalid syntax' in result.stdout, result.stdout
    assert 'INTERNALERROR' not in result.stdout + result.stderr


def test_optional_entrypoint_preserves_early_setup_and_ignores_uninitialized_projects(tmp_path, pytest_site):
    import tomllib

    site = tmp_path / 'installed-metadata'
    shutil.copytree(pytest_site, site)
    metadata = site / 'flowguard_fixture-1.dist-info'
    metadata.mkdir()
    distribution = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    plugins = distribution['project']['entry-points']['pytest11']
    (metadata / 'entry_points.txt').write_text('[pytest11]\n' + '\n'.join(f'{name} = {module}' for name, module in plugins.items()))
    (metadata / 'METADATA').write_text('Name: flowguard-fixture\nVersion: 1\n')
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'app.py').write_text('VALUE = 3\n')
    (project / 'test_host.py').write_text('def test_host(): assert True\n')
    native = _pytest(project, site, installed=True, autoload=True)
    assert native.returncode == 0 and '1 passed' in native.stdout and 'FlowGuard' not in native.stdout, native.stdout + native.stderr
    assert not (project / '.flowguard').exists()

    (project / 'conftest.py').write_text('''import sys
assert any(type(hook).__module__ == 'flowguard.intent.imports' for hook in sys.meta_path)
''')
    assert init(load_config(project)) == 0
    result = _pytest(project, site, installed=True, autoload=True)
    assert result.returncode == 0 and '2 passed' in result.stdout and '0 red' in result.stdout, result.stdout + result.stderr
