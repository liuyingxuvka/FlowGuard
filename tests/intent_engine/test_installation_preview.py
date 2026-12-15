"""Upgrade navigation reports initialization effects without writing them."""
from hashlib import sha256

import pytest

from flowguard.intent.signals import version
from tests.intent_engine.test_static_check import _commit, _flowguard, _git, _write
from tests.intent_engine.test_session_finish import _pytest


def _snapshot(root):
    return {file.relative_to(root).as_posix(): sha256(file.read_bytes()).hexdigest()
            for file in root.rglob('*') if file.is_file() and '.git' not in file.relative_to(root).parts}


def test_plugin_without_rules_gets_a_brief_hint_only(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n',
        'tests/test_ready.py': 'def test_ready(): assert 1 + 1 == 2\n',
    })
    hint = 'no FlowGuard rules block: python -m flowguard init writes it, the sentinel and the CI step'
    _, brief = _flowguard(tmp_path, 'new-task')
    assert hint in brief
    assert "the change is this whole working tree's difference from it" in brief
    for ahead in range(1, 29):
        _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
             'commit', '--allow-empty', '-qm', 'next revision')
        if ahead in (19, 20, 28):
            result = _pytest(tmp_path)
            assert result.returncode == 0
            assert f'FlowGuard {version()} (since' in result.stdout and f'{ahead} commits before HEAD' in result.stdout
            assert hint not in result.stdout and "whole working tree" not in result.stdout
    _, brief = _flowguard(tmp_path)
    assert '28 commits before HEAD' in brief
    assert 'for this working tree, and every agent working in it shares that start' in brief
    _, last = _flowguard(tmp_path, 'show', '--last')
    assert hint in last
    assert _flowguard(tmp_path, 'init')[0] == 0
    assert hint not in _flowguard(tmp_path)[1]


@pytest.mark.parametrize('ending', [b'\n', b'\r\n'], ids=['lf', 'crlf'])
def test_preview_names_changed_rule_and_keeps_every_file_byte(tmp_path, ending):
    from flowguard import __version__

    _commit(tmp_path, {'app.py': 'def ready(): return True\n'})
    assert _flowguard(tmp_path, 'init')[0] == 0
    path = tmp_path / 'AGENTS.md'
    original = path.read_bytes().replace(b'\n', ending)
    current_rule = next(line for line in original.decode('utf-8').splitlines() if line.startswith('7. '))
    previous_rule = ("7. Store the owner's own words once with `python -m flowguard req add - --id R<n>`, never your own text; "
                     "when he picks one of options you offered, store his reply with them (`--offer FILE --picked TEXT`), "
                     "the options as your words and the pick as his. Keep `.flowguard/rules.toml` current, "
                     "each rule's source quoting those words.")
    path.write_bytes(original.replace(current_rule.encode('utf-8'), previous_rule.encode('utf-8')))
    _, brief = _flowguard(tmp_path)
    assert 'rule 7 differs' in brief

    before = _snapshot(tmp_path)
    status, view = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0
    assert f'  current: {previous_rule}' in view and f'  init: {current_rule}' in view, view
    assert 'pyproject.toml' in view and 'tests/test_flowguard_intent.py' in view and '.flowguard/ci.yml' in view
    assert f'v{__version__}' in view and f'flowguard-skill-{__version__}.zip' in view
    assert _snapshot(tmp_path) == before

    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and 'AGENTS.md contains seven instructions for the coding AI.' in output, output
    assert _snapshot(tmp_path) == before | {'AGENTS.md': sha256(original).hexdigest()}


def test_init_refresh_respects_a_manually_wired_ci(tmp_path):
    _commit(tmp_path, {'app.py': 'def ready(): return True\n'})
    assert _flowguard(tmp_path, 'init')[0] == 0
    fragment = tmp_path / '.flowguard' / 'ci.yml'
    assert fragment.is_file()
    fragment.unlink()
    _commit(tmp_path, message='keep CI wired manually')
    status, text = _flowguard(tmp_path, 'init')
    assert status == 0
    assert 'CI fragment not written: pytest already loads the plugin' in text
    assert not fragment.exists()
    assert _git(tmp_path, 'status', '--porcelain') == ''


@pytest.mark.parametrize('plugin_in_ini', [True, False], ids=['ini-loads-plugin', 'ini-shadows-pyproject'])
def test_init_preview_and_write_respect_the_effective_pytest_config(tmp_path, plugin_in_ini):
    _commit(tmp_path, {
        'AGENTS.md': '<!-- flowguard:start -->\n## FlowGuard rules for the project agent\n7. Archive.\n<!-- flowguard:end -->\n',
        'pytest.ini': '[pytest]\n' + ('addopts = -p flowguard.intent.plugin\n' if plugin_in_ini else ''),
        'pyproject.toml': '' if plugin_in_ini else '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n',
        'tests/conftest.py': 'raise RuntimeError("preview must not execute project files")\n',
    })
    before = _snapshot(tmp_path)
    status, preview = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0, preview
    assert _snapshot(tmp_path) == before
    assert ('  .flowguard/ci.yml' in preview.splitlines()) is not plugin_in_ini
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0, output
    assert (tmp_path / '.flowguard/ci.yml').is_file() is not plugin_in_ini
    assert ('CI fragment not written: pytest already loads the plugin' in output) is plugin_in_ini


@pytest.mark.parametrize('conftest,registered', [
    ('"""A note about pytest_plugins and flowguard.intent.plugin."""\n'
     '# Enable pytest_plugins with flowguard.intent.plugin later.\n'
     'PLUGIN_NAME = "flowguard.intent.plugin"\n', False),
    ('pytest_plugins = "flowguard.intent.plugin"\n', True),
    ('pytest_plugins = ["flowguard.intent.plugin"]\n', True),
    ('pytest_plugins: tuple[str, ...] = ("flowguard.intent.plugin",)\n', True),
    ('pytest_plugins = "pytester"\n'
     'pytest_plugins = ([pytest_plugins] if isinstance(pytest_plugins, str) else list(pytest_plugins)) '
     '+ ["flowguard.intent.plugin"]\n', True),
], ids=['mention', 'string', 'list', 'tuple', 'generated-append'])
def test_init_preview_recognizes_only_actual_conftest_registration(tmp_path, monkeypatch, conftest, registered):
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
    _commit(tmp_path, {
        'AGENTS.md': '<!-- flowguard:start -->\n## FlowGuard rules for the project agent\n7. Archive.\n<!-- flowguard:end -->\n',
        'pytest.ini': '[pytest]\ntestpaths = tests\n',
        'tests/conftest.py': conftest,
        'tests/test_ready.py': 'def test_ready(): assert 1 + 1 == 2\n',
    })
    native = _pytest(tmp_path, '--collect-only', '--trace-config')
    assert native.returncode == 0, native.stdout + native.stderr
    assert ("PLUGIN registered: <module 'flowguard.intent.plugin'" in native.stdout) is registered, native.stdout

    before = _snapshot(tmp_path)
    status, preview = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and _snapshot(tmp_path) == before, preview
    assert ('  .flowguard/ci.yml' in preview.splitlines()) is not registered, preview
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and (tmp_path / '.flowguard/ci.yml').is_file() is not registered, output
    former = tmp_path / 'tests/conftest.py'
    if registered:
        if former.is_file():
            held = former.read_text(encoding='utf-8')
            assert 'flowguard.intent.plugin' not in held
            assert ('pytester' in held) is ('pytester' in conftest)
        else:
            assert 'pytester' not in conftest
    else:
        assert former.read_text(encoding='utf-8') == conftest
    native = _pytest(tmp_path)
    assert native.returncode == 0 and '2 passed' in native.stdout and '0 red' in native.stdout, native.stdout + native.stderr


def test_npm_preview_lists_the_paths_used_by_actual_initialization(tmp_path):
    _commit(tmp_path, {
        'AGENTS.md': '<!-- flowguard:start -->\n## FlowGuard rules for the project agent\n7. Archive requests.\n<!-- flowguard:end -->\n',
        'web/package.json': '{"type":"module","devDependencies":{"vitest":"*"},"scripts":{"test":"vitest run tests/unit"}}\n',
        'web/tests/unit/ready.test.js': 'import { test } from "vitest";\ntest("ready", () => {});\n',
    })
    status, planned = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0, planned
    for target in ('web/package.json', 'web/flowguard.static.test.mjs', 'web/flowguard.vitest.mjs',
                   'web/vitest.config.mjs', 'pyproject.toml'):
        assert f'  {target}' in planned
    assert _git(tmp_path, 'status', '--porcelain') == ''
    assert not (tmp_path / 'pyproject.toml').exists()
    assert not (tmp_path / 'web/flowguard.static.test.mjs').exists()
    assert not (tmp_path / '.flowguard').exists()
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0, output
    assert (tmp_path / 'web/flowguard.static.test.mjs').is_file()
    assert (tmp_path / 'web/flowguard.vitest.mjs').is_file()
    assert 'flowguard.static.test.mjs' in (tmp_path / 'web/package.json').read_text(encoding='utf-8')


@pytest.mark.parametrize('auxiliary_python', [False, True], ids=['vitest', 'mixed'])
def test_init_preserves_the_existing_ci_command_and_previews_runner_changes(tmp_path, auxiliary_python):
    _commit(tmp_path, {
        'AGENTS.md': '<!-- flowguard:start -->\n7. Archive requests.\n<!-- flowguard:end -->\n',
        'web/package.json': '{"scripts":{"test":"vitest run"},"devDependencies":{"vitest":"*"}}\n',
        'web/tests/unit/ready.test.js': '// Inert unit test.\n',
    })
    if auxiliary_python:
        _write(tmp_path, {'tests/test_export.py': 'def test_export(): assert True\n'})
    path = tmp_path / '.flowguard/ci.yml'
    path.parent.mkdir()
    scoped = (
        '- run: |\r\n'
        '    base=$(git merge-base HEAD origin/trunk)\r\n'
        '    python -m flowguard check --static --base "$base"\r\n'
        '  shell: bash\r\n'
    ).encode()
    path.write_bytes(scoped)
    before = _snapshot(tmp_path)
    status, preview = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and _snapshot(tmp_path) == before, preview
    assert '  .flowguard/ci.yml' not in preview.splitlines(), preview
    assert 'Kept existing .flowguard/ci.yml' in preview, preview
    assert '-    base=$(git merge-base HEAD origin/trunk)' in preview, preview
    expected = '+- run: python -m flowguard check --all' if auxiliary_python else \
        '+    base=$(git merge-base HEAD "origin/${GITHUB_BASE_REF:-main}")'
    assert expected in preview.splitlines(), preview

    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and path.read_bytes() == scoped, output
    assert 'Kept existing .flowguard/ci.yml.' in output.splitlines(), output
    assert ('Initialized intent sentinel, pytest plugin. AGENTS.md contains seven instructions for the coding AI.'
            in output.splitlines()), output
    proposal = 'the full pytest suite' if auxiliary_python else \
        'a static check against the default branch merge base'
    assert f'A fresh CI fragment would run {proposal}.' in output, output
    assert 'Use python -m flowguard show AGENTS.md to review the command changes before editing .flowguard/ci.yml.' in output

    # A maintainer can explicitly choose their own runner or scope by editing the fragment.
    pytest_choice = b'- run: python -m flowguard check --all\r\n# Reviewed by the maintainer.\r\n'
    path.write_bytes(pytest_choice)
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and path.read_bytes() == pytest_choice, output
    assert ('A fresh CI fragment would run' in output) is not auxiliary_python, output


def test_init_previews_the_7_x_ci_command_change_and_preserves_the_reviewed_fragment(tmp_path):
    _commit(tmp_path, {'tests/test_export.py': 'def test_export(): assert True\n'})
    path = tmp_path / '.flowguard/ci.yml'
    path.parent.mkdir()
    original = b'- run: python -m flowguard check --all --deep\r\n# Reviewed by the maintainer.\r\n'
    path.write_bytes(original)
    before = _snapshot(tmp_path)
    status, preview = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and _snapshot(tmp_path) == before, preview
    assert '-- run: python -m flowguard check --all --deep' in preview.splitlines(), preview
    assert '+- run: python -m flowguard check --all' in preview.splitlines(), preview
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and path.read_bytes() == original, output
    assert 'Kept existing .flowguard/ci.yml.' in output.splitlines(), output
    assert 'A fresh CI fragment would run the full pytest suite.' in output, output


def test_first_init_names_baseline_risks_and_ledger_init_records_them(tmp_path, capsys, monkeypatch):
    from flowguard.intent import cli
    from tests.intent_engine._cli_fixture import block

    fee = """\
def calc_fee(items, rate):
    total = 0
    for amount in items:
        if amount > LIMIT:
            total += amount * rate
        else:
            total += amount
    return round(total, 2)
"""
    root = _commit(tmp_path, {
        'AGENTS.md': '# Importer\n',
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
        'billing.py': fee.replace('LIMIT', '10'),
        'preview.py': fee.replace('LIMIT', '20'),
        'load.py': '''\
            def load(text):
                try:
                    return int(text)
                except Exception:
                    return 0
        ''',
        'tests/test_importer.py': '''\
            from billing import calc_fee
            from load import load
            from preview import calc_fee as preview_fee


            def test_existing_behavior():
                assert (calc_fee([15], 2), preview_fee([15], 2)) == (30, 15)
                assert load("absent") == 0
        ''',
    })
    before = _snapshot(root)

    def unexpected_map(*args, **kwargs):
        pytest.fail('the preview and a warm task must not build the project map')

    with monkeypatch.context() as preview:
        preview.setattr(cli, 'build', unexpected_map)
        assert cli.main(['--root', str(root), 'show', 'AGENTS.md']) == 0
    shown = capsys.readouterr().out
    assert 'init paths:' in shown and 'AGENTS.md' in shown, shown
    assert _snapshot(root) == before
    assert not (root / '.flowguard/cache/map.sqlite').exists()

    code, output = _flowguard(root, 'init')
    assert code == 0 and output.startswith('Initialized intent sentinel, pytest plugin'), output
    assert 'copy calc_fee' in output and 'billing.py:calc_fee' in output and 'preview.py:calc_fee' in output, output
    assert 'load.py:4 load' in output and 'Exception' in output, output
    assert 'python -m flowguard ledger init' in output and 'do not make current tests red' in output, output
    assert (root / '.flowguard/cache/map.sqlite').is_file()
    assert not (root / '.flowguard/ledger.toml').exists()

    def baseline_risks():
        code, output = _flowguard(root, 'new-task')
        assert code == 0, output
        risks = [line for line in output.splitlines() if line.startswith('Baseline risks: ')]
        assert len(risks) == 1, output
        [risk] = risks
        assert '1 historical structure issue (copy calc_fee)' in risk, risk
        assert risk.endswith('-> recorded risks do not block tests'), risk
        return risk

    risk = baseline_risks()
    assert 'unregistered fallback example' in risk and 'load.py:4 load' in risk and 'Exception' in risk, risk
    code, output = _flowguard(root, 'ledger', 'init')
    assert code == 0, output
    assert output.splitlines()[0].startswith('FlowGuard fallback ledger created: .flowguard/ledger.toml, 1 legacy entry'), output
    assert 'load.py:4 load' in output and 'Exception' in output, output
    assert 'do not fail current tests' in output and 'New handlers' in output and 'will fail pytest' in output, output
    _commit(root, message='Record the adopted baseline')

    risk = baseline_risks()
    assert '1 unreviewed legacy fallback (load.py:load)' in risk and 'unregistered fallback' not in risk, risk
    result = _pytest(root, 'tests/test_importer.py')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    lines = block(result)
    assert ': 0 red; ' in lines[0], lines
    assert len(lines) == 2 and lines[1].startswith('before: standing backlog: '), lines
    assert '1 open structure issue' in lines[1] and '1 unreviewed legacy fallback' in lines[1], lines

    # The same pinned baseline reuses the saved inventory.
    with monkeypatch.context() as warm:
        warm.setattr(cli, 'build', unexpected_map)
        assert cli.main(['--root', str(root), 'new-task']) == 0
    assert '1 historical structure issue (copy calc_fee)' in capsys.readouterr().out

    # A previously scanned backlog refreshes on a new HEAD even without either integration marker.
    _write(root, {'preview.py': 'from billing import calc_fee\n'})
    (root / 'tests/test_flowguard_intent.py').unlink()
    (root / '.flowguard/ledger.toml').unlink()
    _commit(root, message='Repair the preview fee and remove the setup markers')
    code, output = _flowguard(root, 'new-task')
    assert code == 0 and 'new task from HEAD' in output, output
    assert 'open structure issue' not in output and 'historical structure issue' not in output, output
    assert 'unregistered fallback example load.py:4 load' in output, output

    with monkeypatch.context() as warm:
        warm.setattr(cli, 'build', unexpected_map)
        assert cli.main(['--root', str(root), 'new-task']) == 0
    shown = capsys.readouterr().out
    assert 'unregistered fallback example load.py:4 load' in shown and 'structure issue' not in shown, shown


def test_an_unavailable_optional_reader_explains_the_advisory_scan_and_preserves_installation(tmp_path, capsys, monkeypatch):
    from flowguard.intent import cli
    from flowguard.structure.extract import OptionalReaderUnavailable

    root = _commit(tmp_path, {'app.py': 'def ready(): return True\n', 'client.ts': 'export const ready = true;\n'})

    def missing_reader(*args, **kwargs):
        raise OptionalReaderUnavailable('client.ts: typescript reader unavailable: missing optional grammar')

    monkeypatch.setattr(cli, 'build', missing_reader)
    assert cli.main(['--root', str(root), 'init']) == 0
    output = capsys.readouterr().out
    assert output.startswith('Initialized intent sentinel, pytest plugin'), output
    assert 'Baseline preview unavailable: client.ts: typescript reader unavailable: missing optional grammar' in output, output
    assert (root / 'tests/test_flowguard_intent.py').is_file()
    assert (root / 'AGENTS.md').is_file()
    assert not (root / '.flowguard/cache/map.sqlite').exists()


_PREVIEW_FALLBACK = ('def load(text):\n    try:\n        return int(text)\n'
                     '    except Exception:\n        return 0\n')


@pytest.mark.parametrize('act', ['ask', 'fix', 'leave'])
def test_cold_new_task_reads_ordinary_known_entries_without_an_inventory(tmp_path, capsys, monkeypatch, act):
    from flowguard.intent import cli, owners, sources
    from flowguard.intent.config import load_config

    extra = {'ask': 'ask = "Should the limit change?"\n', 'fix': 'fix = "Adjust the limit."\n'}
    known = (f'[known.limit]\nsites = ["app.py:limit"]\nwhy = "The limit is recorded."\nact = "{act}"\n'
             + extra.get(act, ''))
    root = _commit(tmp_path, {'app.py': 'def limit(): return 3\n', '.flowguard/known.toml': known})
    cfg = load_config(root)
    reads, catalog = [], sources.catalog

    def read_catalog(cfg, revision=None):
        reads.append(revision)
        return catalog(cfg, revision)

    def unexpected_inventory(*args, **kwargs):
        pytest.fail('ordinary known entries do not request a cold structure inventory')

    def unexpected_build(*args, **kwargs):
        pytest.fail('a cold fix or leave entry does not build the source map')

    monkeypatch.setattr(sources, 'catalog', read_catalog)
    monkeypatch.setattr(owners, 'static_findings', unexpected_inventory)
    if act != 'ask':
        monkeypatch.setattr(cli, 'build', unexpected_build)
    assert cli.screen(cfg, new_task=True) == 0
    output = capsys.readouterr().out
    assert 'known.limit' in output and 'Baseline risks:' not in output, output
    assert reads == [None]


def test_new_task_reuses_clean_tree_across_distinct_commits_and_repins_the_brief(tmp_path, capsys, monkeypatch):
    from flowguard.intent import cache, cli, owners
    from flowguard.intent.config import load_config

    root = _commit(tmp_path, {'app.py': _PREVIEW_FALLBACK, 'tests/test_flowguard_intent.py': '# setup marker\n'})
    cfg = load_config(root)
    original = _git(root, 'rev-parse', 'HEAD').strip()
    tree = _git(root, 'rev-parse', 'HEAD^{tree}').strip()
    assert cli.main(['--root', str(root), 'new-task']) == 0
    first = capsys.readouterr().out
    [risk] = [line for line in first.splitlines() if line.startswith('Baseline risks: ')]
    assert 'unregistered fallback example app.py:4 load' in risk
    assert cli.main(['--root', str(root), 'check', '--static']) == 0
    capsys.readouterr()
    last_runs = cache.read_runs(cfg)

    def unexpected_map(*args, **kwargs):
        pytest.fail('verified identical trees do not build a map or run static findings')

    with monkeypatch.context() as warm:
        warm.setattr(cli, 'build', unexpected_map)
        warm.setattr(owners, 'static_findings', unexpected_map)
        assert cli.main(['--root', str(root), 'new-task']) == 0
        assert risk in capsys.readouterr().out
        # A detached commit with the same tree and unrelated history, as in a squash.
        other = _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                     'commit-tree', tree, '-m', 'Repacked tree').strip()
        assert other != original
        _git(root, 'checkout', '-q', '--detach', other)
        assert cli.main(['--root', str(root), 'new-task']) == 0
        shown = capsys.readouterr().out
        assert risk in shown and 'new task from HEAD ' + other[:12] in shown
        assert cache.task_baseline(cfg) == (other, 'task')
        assert cache.structure_baseline(cache.structure_summary(cfg)) == other
        assert cache.read_runs(cfg) == last_runs


def test_new_task_rescans_live_working_tree_and_ignored_ledger_inputs(tmp_path, capsys, monkeypatch):
    from flowguard.intent import cli, owners

    root = _commit(tmp_path, {
        'app.py': _PREVIEW_FALLBACK, 'tests/test_flowguard_intent.py': '# setup marker\n',
        '.gitignore': '.flowguard/cache/\n.flowguard/ledger.toml\n.flowguard/known.toml\n',
    })
    scans = []
    static_findings = owners.static_findings

    def observed(*args, **kwargs):
        scans.append(1)
        return static_findings(*args, **kwargs)

    monkeypatch.setattr(owners, 'static_findings', observed)

    def task():
        assert cli.main(['--root', str(root), 'new-task']) == 0
        return capsys.readouterr().out

    assert 'unregistered fallback example app.py:4 load' in task()
    assert 'unregistered fallback example app.py:4 load' in task()
    assert len(scans) == 1

    _git(root, 'update-index', '--assume-unchanged', 'app.py')
    _write(root, {'app.py': 'def load(text): return int(text)\n'})
    assert _git(root, 'status', '--porcelain') == ''
    assert 'unregistered fallback' not in task()
    assert len(scans) == 2
    _git(root, 'update-index', '--no-assume-unchanged', 'app.py')
    _write(root, {'local.py': _PREVIEW_FALLBACK})
    assert 'unregistered fallback example local.py:4 load' in task()
    assert len(scans) == 3
    dirty_status = _git(root, 'status', '--porcelain')
    assert 'unregistered fallback example local.py:4 load' in task()
    assert len(scans) == 3
    _write(root, {'local.py': 'def load(text): return int(text)\n'})
    assert _git(root, 'status', '--porcelain') == dirty_status
    assert 'unregistered fallback' not in task()
    assert len(scans) == 4

    _git(root, 'restore', 'app.py')
    (root / 'local.py').unlink()
    assert cli.main(['--root', str(root), 'ledger', 'init']) == 0
    capsys.readouterr()
    _write(root, {'.flowguard/known.toml': '[known.live]\nsites = ["app.py:load"]\nact = "ask"\n'
                  'why = "Existing fallback"\nask = "Review the fallback?"\n'})
    assert _git(root, 'status', '--porcelain') == ''
    shown = task()
    assert 'unreviewed legacy fallback (app.py:load)' in shown
    assert 'Review the fallback' in shown
    assert len(scans) == 5
    (root / '.flowguard/ledger.toml').unlink()
    (root / '.flowguard/known.toml').unlink()
    assert 'unregistered fallback example app.py:4 load' in task()
    assert len(scans) == 6  # restored source is revalidated against the last map generation


@pytest.mark.parametrize('archived_source', [False, True], ids=['local-inputs', 'unproved-original'])
def test_new_task_reuses_shallow_preview_only_with_proven_inputs(tmp_path, capsys, monkeypatch, archived_source):
    from flowguard.intent import cli, owners

    files = {'app.py': _PREVIEW_FALLBACK, 'tests/test_flowguard_intent.py': '# setup marker\n'}
    if archived_source:
        files['.flowguard/rules.toml'] = ('[rule.fixture]\ntext = "Fixture policy"\n'
                                        'source = \'R1 "Original words"\'\n')
    original = _commit(tmp_path / 'original', files)
    copied = tmp_path / 'shallow'
    _git(original, 'clone', '-q', '--depth=1', original.as_uri(), str(copied))
    assert _git(copied, 'rev-parse', '--is-shallow-repository').strip() == 'true'
    calls = []
    static_findings = owners.static_findings

    def observed(*args, **kwargs):
        calls.append(1)
        return static_findings(*args, **kwargs)

    monkeypatch.setattr(owners, 'static_findings', observed)
    for _ in range(2):
        assert cli.main(['--root', str(copied), 'new-task']) == 0
        assert 'unregistered fallback example app.py:4 load' in capsys.readouterr().out
    assert len(calls) == (2 if archived_source else 1)


def test_new_task_does_not_repin_a_dirty_preview_across_commits(tmp_path, capsys, monkeypatch):
    from flowguard.intent import cli, owners

    root = _commit(tmp_path, {'app.py': _PREVIEW_FALLBACK, 'tests/test_flowguard_intent.py': '# setup marker\n'})
    _write(root, {'app.py': _PREVIEW_FALLBACK + '\n# Local change\n'})
    static_findings = owners.static_findings
    calls = []

    def observed(*args, **kwargs):
        calls.append(1)
        return static_findings(*args, **kwargs)

    monkeypatch.setattr(owners, 'static_findings', observed)
    for _ in range(2):
        assert cli.main(['--root', str(root), 'new-task']) == 0
        assert 'unregistered fallback example app.py:4 load' in capsys.readouterr().out
    assert len(calls) == 1
    tree = _git(root, 'rev-parse', 'HEAD^{tree}').strip()
    other = _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                 'commit-tree', tree, '-m', 'Another commit').strip()
    _git(root, 'checkout', '-q', '--detach', other)
    assert cli.main(['--root', str(root), 'new-task']) == 0
    shown = capsys.readouterr().out
    assert 'new task from HEAD ' + other[:12] in shown and 'unregistered fallback example app.py:4 load' in shown
    assert len(calls) == 2


@pytest.mark.parametrize(('payload', 'problem'), [
    ('{', 'Expecting property name'),
    ('["key", {}]', 'missing or invalid preview context'),
])
def test_new_task_rebuilds_an_invalid_optional_preview_record(tmp_path, capsys, payload, problem):
    import json
    import sqlite3
    from contextlib import closing

    from flowguard.intent import cli

    root = _commit(tmp_path, {'app.py': _PREVIEW_FALLBACK, 'tests/test_flowguard_intent.py': '# setup marker\n'})
    arguments = ['--root', str(root), 'new-task']
    assert cli.main(arguments) == 0
    capsys.readouterr()
    with closing(sqlite3.connect(root / '.flowguard/cache/map.sqlite')) as con:
        with con:
            assert con.execute("UPDATE meta SET v=? WHERE k='task_backlog_preview'", (payload,)).rowcount == 1
        assert cli.main(arguments) == 0
        result = capsys.readouterr()
        assert 'unregistered fallback example app.py:4 load' in result.out
        assert 'cannot read task_backlog_preview map reuse data: ' + problem in result.err
        repaired = json.loads(con.execute("SELECT v FROM meta WHERE k='task_backlog_preview'").fetchone()[0])
        assert repaired[1]['backlog_context'][2] == _git(root, 'rev-parse', 'HEAD').strip()


def test_new_task_keeps_the_normal_preview_when_a_proof_only_read_fails(tmp_path, capsys, monkeypatch):
    from pathlib import Path

    from flowguard.intent import cli

    root = _commit(tmp_path, {
        'app.py': _PREVIEW_FALLBACK, 'tests/test_flowguard_intent.py': '# setup marker\n',
        'tox.ini': '[pytest]\npythonpath = .\n',
    })
    arguments = ['--root', str(root), 'new-task']
    assert cli.main(arguments) == 0
    capsys.readouterr()
    original = Path.read_bytes
    refused = []

    def once(path):
        if path == root / 'tox.ini' and not refused:
            refused.append(path)
            raise PermissionError('synthetic denial of the optional raw config read')
        return original(path)

    monkeypatch.setattr(Path, 'read_bytes', once)
    assert cli.main(arguments) == 0
    result = capsys.readouterr()
    assert refused == [root / 'tox.ini']
    assert 'unregistered fallback example app.py:4 load' in result.out
    assert 'cannot verify saved baseline preview: synthetic denial of the optional raw config read' in result.err
