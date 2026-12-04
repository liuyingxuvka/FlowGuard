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


def test_preview_names_changed_rule_and_keeps_every_file_byte(tmp_path):
    from flowguard import __version__

    _commit(tmp_path, {'app.py': 'def ready(): return True\n'})
    assert _flowguard(tmp_path, 'init')[0] == 0
    path = tmp_path / 'AGENTS.md'
    original = path.read_text(encoding='utf-8')
    path.write_text(original.replace('7. Store', '7. Archive'), encoding='utf-8')
    _, brief = _flowguard(tmp_path)
    assert 'rule 7 differs' in brief

    before = _snapshot(tmp_path)
    status, view = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0
    assert '7. Archive' in view and '7. Store' in view
    assert 'pyproject.toml' in view and 'tests/test_flowguard_intent.py' in view and '.flowguard/ci.yml' in view
    assert f'v{__version__}' in view and f'flowguard-skill-{__version__}.zip' in view
    assert _snapshot(tmp_path) == before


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
    if registered:
        assert (tmp_path / 'tests/conftest.py').read_text(encoding='utf-8') == conftest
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
    expected = '+- run: python -m flowguard check --all --deep' if auxiliary_python else \
        '+    base=$(git merge-base HEAD "origin/${GITHUB_BASE_REF:-main}")'
    assert expected in preview, preview

    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and path.read_bytes() == scoped, output
    assert 'Kept existing .flowguard/ci.yml.' in output.splitlines(), output
    assert 'Initialized intent sentinel, pytest plugin and seven project rules.' in output.splitlines(), output
    proposal = 'the full pytest suite with deep checks' if auxiliary_python else \
        'a static check against the default branch merge base'
    assert f'A fresh CI fragment would run {proposal}.' in output, output
    assert 'Use python -m flowguard show AGENTS.md to review the command changes before editing .flowguard/ci.yml.' in output

    # A maintainer can explicitly choose their own runner or scope by editing the fragment.
    pytest_choice = b'- run: python -m flowguard check --all --deep\r\n# Reviewed by the maintainer.\r\n'
    path.write_bytes(pytest_choice)
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and path.read_bytes() == pytest_choice, output
    assert ('A fresh CI fragment would run' in output) is not auxiliary_python, output
