"""Actual external inputs must never be licensed by absent project candidates."""
from contextlib import closing
from pathlib import Path
import uuid
import json

import pytest

from tests.intent_engine import _cli_fixture as cli_fixture

from flowguard.intent import cli, deps
from flowguard.structure import build
from test_cli import project
from test_cli_incremental import calls


def external_project(tmp_path, *, style='direct', source=None):
    root, cfg = project(tmp_path)
    outside = tmp_path / ('provider_' + uuid.uuid4().hex)
    outside.mkdir()
    name = outside.name
    body = source or 'import os\ndef read(): return os.getenv("FG_N1_VALUE", "alpha")\n'
    (outside / (name + '.py')).write_text(body)
    config = root / 'pyproject.toml'
    config.write_text(config.read_text() + '\n[tool.pytest.ini_options]\ntestpaths=["tests"]\npythonpath=[' + json.dumps(str(outside)) + ']\n')
    if style == 'alias':
        imports, expression = f'from {name} import read as fetch', 'fetch()'
    elif style == 'reexport':
        (root / 'bridge.py').write_text(f'from {name} import read\n')
        imports, expression = 'from bridge import read', 'read()'
    elif style == 'package':
        (outside / (name + '.py')).unlink()
        package = outside / name
        package.mkdir()
        (package / 'inner.py').write_text(body)
        (package / '__init__.py').write_text('from .inner import read\n')
        imports, expression = f'from {name} import read', 'read()'
    else:
        imports, expression = f'from {name} import read', 'read()'
    (root / 'tests/test_external.py').write_text(imports + '\ndef test_external(): assert ' + expression + ' == "alpha"\n')
    cli.init(cfg)
    return root, cfg, outside / (name + '.py')


def dependency(cfg):
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        return deps.test_dependencies(cfg, graph)['tests/test_external.py']


@pytest.mark.parametrize('style', ['direct', 'alias', 'reexport', 'package'])
def test_external_environment_change_is_executed_and_matches_full(tmp_path, monkeypatch, style):
    root, cfg, _ = external_project(tmp_path, style=style)
    monkeypatch.setenv('FG_N1_VALUE', 'alpha')
    assert cli_fixture.check(cfg, everything=True) == 0
    assert '<unresolved>' in dependency(cfg)
    selected = calls(monkeypatch)
    monkeypatch.setenv('FG_N1_VALUE', 'beta')
    assert cli_fixture.check(cfg) == 1
    assert selected and any('tests/test_external.py' in command for command in selected)
    assert cli_fixture.check(cfg, everything=True) == 1
    assert 'test_external' in (cfg.cache / 'check-output.txt').read_text()


@pytest.mark.parametrize('style', ['package', 'namespace', 'pytest.ini', 'quoted'])
def test_an_external_provider_cannot_borrow_a_same_named_project_file(tmp_path, monkeypatch, style):
    root, cfg = project(tmp_path)
    local_package = style == 'package'
    outside = tmp_path / ('outside dir' if style == 'quoted' else 'outside')
    package = 'provider_' + uuid.uuid4().hex
    for folder in (root, outside):
        (folder / package).mkdir(parents=True)
        if folder == outside or local_package:
            (folder / package / '__init__.py').write_text('')
    (root / package / 'helper.py').write_text('def read(): return "local"\n')
    actual = outside / package / 'helper.py'
    actual.write_text('def read(): return "external"\n')
    (root / 'tests/test_flowguard_intent.py').write_text(cli.SENTINEL)
    (root / 'tests/test_external.py').write_text(
        f'from {package}.helper import read\ndef test_external(): assert read() == "external"\n')
    paths = [str(outside), '.'] if local_package else ['.', str(outside)]
    config = root / 'pyproject.toml'
    if style == 'pytest.ini':
        config.write_text(config.read_text() + '[tool.pytest.ini_options]\npython_files = ["ignored_*.py"]\n')
        (root / 'pytest.ini').write_text('[pytest]\npythonpath = . ../outside\npython_files = "test_*.py"\n')
    else:
        value = json.dumps('. "../outside dir"') if style == 'quoted' else json.dumps(paths)
        config.write_text(config.read_text() + '[tool.pytest.ini_options]\npythonpath = ' + value + '\n')
    assert cli_fixture.check(cfg, everything=True) == 0
    actual.write_text('def read(): return "changed outside"\n')
    selected = calls(monkeypatch)
    incremental = cli_fixture.check(cfg)
    assert incremental == cli_fixture.check(cfg, everything=True) == 1
    assert any('tests/test_external.py' in command for command in selected)
    saved = dependency(cfg)
    assert f'{package}/helper.py' in saved and any(package in reason for reason in saved['<unresolved>'])


@pytest.mark.parametrize('name, options', [
    ('.pytest.ini', '[pytest]\npythonpath = "../outside dir" .\n'),
    ('tox.ini', '[pytest]\npythonpath =\n    .\n    "../outside dir"\n'),
    ('setup.cfg', '[tool:pytest]\npythonpath = . "../outside dir"\n'),
    ('pytest.toml', '[pytest]\npythonpath = [".", "../outside dir"]\n'),
    ('.pytest.toml', '[pytest]\npythonpath = [".", "../outside dir"]\n'),
    ('pyproject.toml', '[tool.pytest]\npythonpath = [".", "../outside dir"]\n'),
], ids=['hidden-ini', 'tox', 'setup', 'toml', 'hidden-toml', 'native-pyproject'])
def test_only_pythonpath_from_the_active_pytest_file_can_supply_a_provider(tmp_path, name, options):
    root, cfg = project(tmp_path)
    outside = tmp_path / 'outside dir'
    outside.mkdir()
    (outside / 'helper.py').write_text('raise AssertionError("never import")\n')
    (root / 'helper.py').write_text('VALUE = 3\n')
    (root / 'tests/test_external.py').write_text('from helper import VALUE\ndef test_external(): assert VALUE == 3\n')
    assert '<unresolved>' not in dependency(cfg)
    path = root / name
    path.write_text(options)
    native = name.endswith('.toml')
    active = not native or pytest.version_tuple >= (9,)
    assert ('<unresolved>' in dependency(cfg)) == active
    # A dedicated configuration without pythonpath wins over the file above.
    preferred = 'pytest.toml' if native and pytest.version_tuple >= (9,) else 'pytest.ini'
    (root / preferred).write_text('[pytest]\n')
    assert '<unresolved>' not in dependency(cfg)


@pytest.mark.parametrize('name', ['pytest.ini', '.pytest.ini'])
def test_an_empty_ini_can_shadow_the_pyproject_pythonpath(tmp_path, name):
    root, cfg = project(tmp_path)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (root / 'helper.py').write_text('VALUE = 3\n')
    (root / 'tests/test_external.py').write_text('from helper import VALUE\ndef test_external(): assert VALUE == 3\n')
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["../outside"]\n')
    (root / name).write_text('')
    before = dependency(cfg)
    assert '<unresolved>' not in before
    (outside / 'helper.py').write_text('raise AssertionError("never import")\n')
    after = dependency(cfg)
    if name == '.pytest.ini' and pytest.version_tuple < (9,):
        assert '<unresolved>' in after
    else:
        assert after == before


def test_shadowed_pythonpath_cannot_be_installed_by_the_intent_loader(tmp_path, monkeypatch):
    root, cfg = project(tmp_path)
    package = 'provider_' + uuid.uuid4().hex
    local = root / package
    local.mkdir()
    (local / 'helper.py').write_text('VALUE = 3\n')
    outside = tmp_path / 'outside' / package
    outside.mkdir(parents=True)
    (outside / '__init__.py').write_text('')
    (outside / 'helper.py').write_text('VALUE = 4\n')
    (root / 'tests/test_flowguard_intent.py').write_text(cli.SENTINEL)
    (root / 'tests/test_external.py').write_text(
        f'from {package}.helper import VALUE\ndef test_external(): assert VALUE == 3\n')
    config = root / 'pyproject.toml'
    config.write_text(config.read_text() + '[tool.pytest.ini_options]\npythonpath = ["../outside"]\n')
    (root / 'pytest.ini').write_text('[pytest]\npythonpath = .\n')
    assert cli_fixture.check(cfg, everything=True) == 0
    selected = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0 and not selected


def test_invalid_pytest_configuration_reports_the_parse_error(tmp_path, capsys):
    root, cfg = project(tmp_path)
    (root / 'tests/test_flowguard_intent.py').write_text(cli.SENTINEL)
    (root / 'pytest.ini').write_text('[pytest]\n[pytest]\n')
    assert cli_fixture.check(cfg, everything=True) == 2
    error = capsys.readouterr().err
    assert 'pytest.ini' in error and "section 'pytest' already exists" in error and 'Traceback' not in error


def test_new_same_named_external_module_invalidates_saved_inputs_without_importing_it(tmp_path):
    from flowguard.intent.config import load_config
    root, outside = tmp_path / 'project', tmp_path / 'outside'
    (root / 'tests').mkdir(parents=True)
    outside.mkdir()
    (outside / 'unrelated.py').write_text('raise AssertionError("never import")\n')
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["../outside"]\n')
    (root / 'helper.py').write_text('VALUE = 3\n')
    (root / 'tests/test_external.py').write_text('from helper import VALUE\ndef test_external(): assert VALUE == 3\n')
    cfg = load_config(root)
    before = dependency(cfg)
    assert '<unresolved>' not in before
    (outside / 'helper.py').write_text('raise AssertionError("never import")\n')
    with closing(build(root)) as graph:
        saved = dict(dependencies=deps.standard_keys(before))
        assert 'listing:' in deps.stale(saved, deps.Now(cfg, graph))
    assert any('helper' in reason for reason in dependency(cfg)['<unresolved>'])


@pytest.mark.parametrize('subpath', ['late', 'late.zip', 'late.zip/modules'])
def test_late_external_path_cannot_reuse_a_missing_importer(tmp_path, subpath):
    import sys
    from zipfile import ZipFile
    from flowguard.intent.config import load_config
    root, outside = tmp_path / 'project', tmp_path / subpath
    (root / 'tests').mkdir(parents=True)
    (root / 'pyproject.toml').write_text(f'[tool.pytest.ini_options]\npythonpath = ["../{subpath}"]\n')
    (root / 'helper.py').write_text('VALUE = 3\n')
    (root / 'tests/test_external.py').write_text('from helper import VALUE\ndef test_external(): assert VALUE == 3\n')
    cfg = load_config(root)
    before = dependency(cfg)
    assert '<unresolved>' not in before
    if subpath == 'late':
        outside.mkdir()
        (outside / 'helper.py').write_text('raise AssertionError("never import")\n')
    else:
        with ZipFile(tmp_path / 'late.zip', 'w') as archive:
            name = 'helper.py' if subpath == 'late.zip' else 'modules/helper/__init__.py'
            archive.writestr(name, 'raise AssertionError("never import")\n')
    assert any('helper' in reason for reason in dependency(cfg)['<unresolved>'])
    assert str(outside.resolve()) not in sys.path_importer_cache


def test_external_source_change_is_not_hidden_by_unchanged_distribution_identity(tmp_path, monkeypatch):
    root, cfg, module = external_project(tmp_path, source='def read(): return "alpha"\n')
    assert cli_fixture.check(cfg, everything=True) == 0
    selected = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0 and selected  # Correct opaque executions are usable.
    module.write_text('def read(): return "beta"\n')
    assert cli_fixture.check(cfg) == 1
    assert cli_fixture.check(cfg, everything=True) == 1


def test_external_initializer_input_is_not_assumed_pure(tmp_path, monkeypatch):
    root, cfg, _ = external_project(tmp_path, source='import os\nVALUE=os.getenv("FG_N1_VALUE", "alpha")\ndef read(): return VALUE\n')
    monkeypatch.setenv('FG_N1_VALUE', 'alpha')
    assert cli_fixture.check(cfg, everything=True) == 0
    monkeypatch.setenv('FG_N1_VALUE', 'beta')
    assert cli_fixture.check(cfg) == cli_fixture.check(cfg, everything=True) == 1


def test_unmodeled_stdlib_call_is_not_pure_merely_because_it_is_stdlib(tmp_path):
    root, cfg = project(tmp_path)
    test = root / 'tests/test_version.py'
    test.write_text('import tomllib\ndef test_version(): assert tomllib.loads("version=1")["version"] == 1\n')
    with closing(build(root)) as graph:
        record = deps.test_dependencies(cfg, graph)['tests/test_version.py']
    assert any('unverified external call tomllib.loads' in r for r in record['<unresolved>'])


def test_lookalike_path_api_cannot_borrow_the_stdlib_path_model(tmp_path):
    root, cfg, _ = external_project(tmp_path, source='class Path:\n    def __init__(self, value): pass\n    def read_text(self): return "alpha"\ndef read(): return Path("data.txt").read_text()\n')
    assert '<unresolved>' in dependency(cfg)


def test_a_dependency_environment_inside_the_project_is_still_external(tmp_path, monkeypatch):
    root, cfg = project(tmp_path)
    environment = root / '.venv'
    package = environment / 'lib/python/site-packages'
    package.mkdir(parents=True)
    (environment / 'pyvenv.cfg').write_text('home = interpreter\n')
    (package / 'hidden_provider.py').write_text('import os\ndef read(): return os.getenv("FG_N1_VALUE", "alpha")\n')
    config = root / 'pyproject.toml'
    config.write_text(config.read_text() + '\n[tool.pytest.ini_options]\ntestpaths=["tests"]\npythonpath=[' + json.dumps(str(package)) + ']\n')
    (root / 'tests/test_external.py').write_text('from hidden_provider import read\ndef test_external(): assert read()=="alpha"\n')
    cli.init(cfg)
    monkeypatch.setenv('FG_N1_VALUE', 'alpha')
    assert '<unresolved>' in dependency(cfg)
    assert cli_fixture.check(cfg, everything=True) == 0
    monkeypatch.setenv('FG_N1_VALUE', 'beta')
    assert cli_fixture.check(cfg) == cli_fixture.check(cfg, everything=True) == 1


@pytest.mark.parametrize('external', [False, True], ids=['project', 'external'])
@pytest.mark.parametrize('namespace', [False, True], ids=['regular-child', 'namespace-child'])
def test_origin_lookup_never_imports_an_uninitialized_parent(tmp_path, external, namespace):
    """Nested namespace specs require a loaded parent; discovery must stay read-only."""
    import sys

    root, cfg = project(tmp_path)
    search = tmp_path / 'outside' if external else root
    name = 'provider_' + uuid.uuid4().hex
    parent = search / name
    child = parent / 'nested'
    child.mkdir(parents=True)
    (parent / '__init__.py').write_text('raise AssertionError("origin discovery executed parent")\n')
    if not namespace:
        (child / '__init__.py').write_text('raise AssertionError("origin discovery executed child")\n')
    leaf = child / 'provider.py'
    leaf.write_text('import os\ndef read(): return os.getenv("FG_N1_VALUE", "alpha")\n')
    if external:
        config = root / 'pyproject.toml'
        config.write_text(config.read_text() + '\n[tool.pytest.ini_options]\npythonpath=[' + json.dumps(str(search)) + ']\n')
        from flowguard.intent.config import load_config
        cfg = load_config(root)
    module = name + '.nested.provider'
    parents = [name, name + '.nested', module]
    assert not any(part in sys.modules for part in parents)
    (root / 'tests/test_origin.py').write_text('from ' + module + ' import read\ndef test_origin(): assert callable(read)\n')
    with closing(build(root)) as graph:
        observed = deps.test_dependencies(cfg, graph)['tests/test_origin.py']
        assert '<unresolved>' in observed
        if external:
            assert any(name in reason for reason in observed['<unresolved>'])
        else:
            assert leaf.relative_to(root).as_posix() in observed
    assert not any(part in sys.modules for part in parents)


def test_discovery_reads_a_project_byte_order_mark_without_changing_the_file(tmp_path):
    from flowguard.intent.config import pytest_args, pytest_configuration

    # During init pyproject text can still be in memory. A separate INI file wins
    # when present, even if both inputs came from a Windows editor.
    pending = '\ufeff[tool.pytest.ini_options]\npythonpath = ["../pending build"]\n'
    name, options = pytest_configuration(tmp_path, pending)
    assert name is None
    assert pytest_args(options, 'pythonpath', []) == ['../pending build']

    ini = tmp_path / 'pytest.ini'
    data = '[pytest]\npythonpath = "../active build"\n'.encode('utf-8-sig')
    ini.write_bytes(data)
    name, options = pytest_configuration(tmp_path, pending)
    assert name == 'pytest.ini'
    assert pytest_args(options, 'pythonpath', []) == ['../active build']
    assert ini.read_bytes() == data
