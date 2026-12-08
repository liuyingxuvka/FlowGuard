"""Imports during a test share the process's installed call hooks."""
import contextvars
import textwrap
import xml.etree.ElementTree as ET

import pytest

from flowguard.intent import sites
from tests._pure_helpers import git, write
from tests.intent_engine.test_session_finish import _pytest


@pytest.mark.parametrize('context', ['thread', 'asyncio'])
def test_first_import_preserves_pytest_results_and_real_side_effects(tmp_path, context):
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n')
    write(tmp_path, '.gitignore', '.flowguard/cache/\n__pycache__/\n*.xml\nresults.txt\n')
    write(tmp_path, 'app/__init__.py', '')
    write(tmp_path, 'app/shortcuts.py', '# flowguard: same SHORTCUT_COUNT\ndef shortcut_count(names):\n    return len(names) + 1\n')
    invoke = {
        'thread': 'with ThreadPoolExecutor(max_workers=1) as pool:\n        assert pool.submit(count).result() == 4',
        'asyncio': 'assert asyncio.run(count_async()) == 4',
    }[context]
    write(tmp_path, 'tests/test_shortcuts.py', textwrap.dedent(f'''\
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path


        def count():
            from app.shortcuts import shortcut_count

            result = shortcut_count(['a', 'b'])
            with Path('results.txt').open('a', encoding='utf-8') as output:
                output.write(f"{{result}}\\n")
            return result


        async def count_async():
            return count()


        def test_first_import():
            {invoke.replace(chr(10), chr(10) + '        ')}


        def test_passes():
            assert 1 + 1 == 2


        def test_fails():
            assert 1 + 1 == 3
        '''))
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'baseline')
    write(tmp_path, 'app/shortcuts.py', '# flowguard: same SHORTCUT_COUNT\ndef shortcut_count(names):\n    return len(names) + 2\n')
    plain = _pytest(tmp_path, '-o', 'addopts=', '--junitxml=plain.xml')
    effects = tmp_path / 'results.txt'
    assert effects.read_text() == '4\n'
    effects.unlink()
    watched = _pytest(tmp_path, '--junitxml=watched.xml')

    for run in (plain, watched):
        assert run.returncode == 1, run.stdout + run.stderr
        assert '1 failed, 2 passed' in run.stdout
        assert 'INTERNALERROR' not in run.stdout + run.stderr
    def cases(name):
        return [(case.get('classname'), case.get('name'), [child.tag for child in case])
                for case in ET.parse(tmp_path / name).iter('testcase')]
    assert cases('plain.xml') == cases('watched.xml') == [
        ('tests.test_shortcuts', 'test_first_import', []),
        ('tests.test_shortcuts', 'test_passes', []),
        ('tests.test_shortcuts', 'test_fails', ['failure']),
    ]
    assert effects.read_text() == '4\n'
    assert 'changed: shortcut_count (shortcuts.py:2): (names=["a", "b"]) was 3, now 4' in watched.stdout, watched.stdout


def sample(value):
    return value + 1


def test_interceptor_entered_and_closed_in_different_contexts():
    original = sample.__code__
    calls = []

    def callback(function, bound):
        calls.append(bound.args)
        return function(*bound.args)

    scope = sites.intercepted(sample, callback)
    start, finish = contextvars.Context(), contextvars.Context()
    start.run(scope.__enter__)
    replacement = sample.__code__
    try:
        assert finish.run(sites.is_transport, replacement)
        assert finish.run(sites.installed_origin, sample) is original
        assert finish.run(sites.installed_replacement, replacement)
        assert finish.run(sample, 2) == 3
    finally:
        finish.run(scope.__exit__, None, None, None)
    assert sample.__code__ is original
    for context in (start, finish):
        assert not context.run(sites.is_transport, replacement)
        assert not context.run(sites.installed_replacement, replacement)
        assert context.run(sites.installed_origin, sample) is None
        assert context.run(sample, 3) == 4
    assert calls == [(2,)]


def test_sampling_limit_keeps_an_outer_shim_callable_inside_a_nested_hook():
    def forward(function, bound):
        return function(*bound.args, **bound.kwargs)

    native = sample.__code__
    ambient = set(sample.__globals__)
    with sites.intercepted(sample, forward, keep=lambda: False):
        shim = sample.__code__
        with sites.intercepted(sample, forward, keep=lambda: False):
            assert sample(3) == 4
            assert sample.__code__ is shim
            assert sample(4) == 5
            assert sample.__code__ is native
        assert sample.__code__ is native
        assert set(sample.__globals__) == ambient
    assert sample(5) == 6
