"""Refusals name the real Python value and its location without retaining it."""
from pathlib import Path

from tests._pure_helpers import git, write
from tests.intent_engine._cli_fixture import calls, last, main, unchecked
from tests.intent_engine.test_session_finish import _pytest


def test_before_after_refusals_name_each_function_and_reason_once(tmp_path):
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n')
    write(tmp_path, '.gitignore', '.flowguard/cache/\n__pycache__/\n')
    before = '''\
from pathlib import Path


class Message(str):
    pass


# flowguard: same DIMENSIONS
def dimensions():
    return (5, 6)


# flowguard: same BASENAME
def basename(path):
    return path.name


# flowguard: same LABEL
def label():
    return Message("old")
'''
    write(tmp_path, 'preview.py', before)
    write(tmp_path, 'tests/test_preview.py', '''\
from pathlib import Path
import preview


def test_dimensions():
    assert preview.dimensions() == (7, 6)


def test_basename():
    assert preview.basename(Path("Example.txt")) == "example.txt"


def test_label():
    assert preview.label() == "new"


def test_current():
    assert preview.current(2) == "2"
    assert preview.current(Path("config")) == "config"
''')
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'previous preview')
    write(tmp_path, 'preview.py', before.replace('(5, 6)', '(7, 6)').replace('return path.name', 'return path.name.lower()')
          .replace('Message("old")', 'Message("new")') + '\n\n# flowguard: same CURRENT\ndef current(value):\n    return str(value)\n')
    run = _pytest(tmp_path)
    assert run.returncode == 0, run.stdout + run.stderr
    assert '0 red, 2 changed, 2 not compared' in run.stdout, run.stdout
    assert 'ran in project tests' not in run.stdout, run.stdout
    shown = last(tmp_path)
    assert ("changed: dimensions (preview.py:9): () was (5, 6), now (7, 6); 1/1 inputs differ -> if you meant it, say so"
            in shown.splitlines()), shown
    assert (f"changed: basename (preview.py:14): (path={Path('Example.txt')!r}) was 'Example.txt', now 'example.txt'; "
            "1/1 inputs differ -> if you meant it, say so") in shown.splitlines(), shown
    # One row per refused subject, with its own reason; `current` is new, so its arguments are never blamed.
    assert unchecked(tmp_path) == {
        'CURRENT (preview.py:24)': ['new since the task start'],
        'LABEL (preview.py:19)': ['returns Message (a str subclass); only exact JSON types are compared']}, shown


def test_static_all_surfaces_saved_untouched_runtime_refusals(tmp_path, capsys, monkeypatch):
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n')
    write(tmp_path, '.gitignore', '.flowguard/cache/\n__pycache__/\n')
    source = '''\
class Base:
    def offset(self):
        return 1


class Preview(Base):
    # flowguard: same WIDTH(width: int) -> result: int
    def width(self, width: int) -> int:
        return width + super().offset()
'''
    write(tmp_path, 'preview.py', source)
    write(tmp_path, 'test_preview.py', '''\
from preview import Preview


def test_width():
    assert Preview().width(2) == 3
''')
    write(tmp_path, 'notes.md', 'Old wording\n')
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'preview')
    write(tmp_path, 'notes.md', 'New wording\n')

    result = _pytest(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'not compared' not in result.stdout
    reasons = unchecked(tmp_path)
    assert any('uses super()' in reason for reason in reasons['WIDTH (preview.py:8)'])
    assert 'not touched by this change' in reasons['WIDTH (preview.py:8)']

    pytest_calls = calls(monkeypatch)

    def static(*args):
        assert main(['check', '--static', *args], cwd=tmp_path) == 0
        return capsys.readouterr().out

    assert 'WIDTH' not in static()
    complete = static('--all')
    assert 'not compared: WIDTH (preview.py:8)' in complete
    assert 'not touched by this change' in complete
    assert 'uses super()' in complete
    assert 'saved by pytest at ' in complete
    assert 'not touched by this change' in static('--all', '--base', 'HEAD')
    assert last(tmp_path).count('not compared: WIDTH (preview.py:8)') == 1

    vitest_output = tmp_path / '.flowguard/cache/vitest-static.json'
    with monkeypatch.context() as environment:
        environment.setenv('FLOWGUARD_LINES', str(vitest_output))
        assert static('--all') == ''
        assert 'not touched by this change' not in vitest_output.read_text(encoding='utf-8')
    assert not pytest_calls

    assert main(['check'], cwd=tmp_path) == 0
    assert 'not compared: WIDTH' not in capsys.readouterr().out
    assert main(['check', '--all'], cwd=tmp_path) == 0
    complete = capsys.readouterr().out
    assert '1 not compared' in complete and 'not compared: WIDTH (preview.py:8)' in complete, complete
    assert 'not touched by this change' in unchecked(tmp_path)['WIDTH (preview.py:8)']
    assert 'saved by check at ' in static('--all')

    write(tmp_path, 'preview.py', source.replace('width + super().offset()', 'width + 1'))
    assert 'not touched by this change' not in static('--all')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'next task source')
    assert main(['new-task'], cwd=tmp_path) == 0
    capsys.readouterr()
    assert 'not touched by this change' not in static('--all')
    assert len(pytest_calls) == 1


def test_import_refusals_name_nearest_effect_and_count_remaining_modules(tmp_path, monkeypatch):
    import ast
    from types import SimpleNamespace

    from flowguard.intent.anchors import _import_reasons
    from flowguard.intent.config import load_config
    from flowguard.intent.signals import not_compared, render_block

    module_names = ('one', 'two', 'three', 'four')
    text = 'import indirect\n' + ''.join(f'import {name}\n' for name in module_names) + 'def apply(number):\n    return number\n'
    write(tmp_path, 'policy.py', text)
    write(tmp_path, 'indirect.py', 'import one\n')
    for name in module_names:
        write(tmp_path, name + '.py', 'REGISTRY = {}\nREGISTRY["entry"] = True\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    anchor = SimpleNamespace(file='policy.py', module='policy', receiver=None)
    tree = ast.parse(text)
    reasons = _import_reasons(load_config(tmp_path), anchor, tree, tree.body[-1])
    assert reasons[:4] == [
        f'policy.py:{line} imports {name}, whose initialization writes an attribute or item at {name}.py:2'
        for line, name in enumerate(module_names, start=2)
    ]
    assert reasons[-1].startswith('a calibrated_by=TEST binding')
    block = render_block([not_compared('apply', reasons)], title='FlowGuard')
    assert reasons[0] in block
    assert 'and 3 more (show --last)' in block
    assert reasons[1] not in block


def test_import_refusals_keep_annotation_type_aliases_in_their_own_module(tmp_path, monkeypatch):
    import ast
    from types import SimpleNamespace

    from flowguard.intent.anchors import _import_reasons
    from flowguard.intent.config import load_config

    text = ('import dependency\nfrom typing import Optional as Maybe\n'
            'def apply(number: Maybe[int]):\n    return number\n')
    write(tmp_path, 'policy.py', text)
    write(tmp_path, 'dependency.py', 'def helper(number: Maybe[int]):\n    return number\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    anchor = SimpleNamespace(file='policy.py', module='policy', receiver=None)
    tree = ast.parse(text)
    reasons = _import_reasons(load_config(tmp_path), anchor, tree, tree.body[-1])
    assert reasons == [
        'function annotation initialization is not proved pure: helper',
        "a calibrated_by=TEST binding reads the call from that test's own run, without this proof",
    ]


def test_import_freshness_names_changed_source_files(tmp_path):
    from tests.intent_engine.test_import_freshness import python

    for name in ('example_a', 'example_b', 'example_c', 'example_d'):
        write(tmp_path, name + '.py', 'VALUE = 1\n')
    result = python(tmp_path, '''\
from pathlib import Path
from flowguard.intent.imports import observe_imports, prepare

prepare('.', host=True)
with observe_imports('.', lambda _: None):
    import example_a, example_b, example_c, example_d
    for name in ('example_a', 'example_b', 'example_c', 'example_d'):
        Path(name + '.py').write_text('VALUE = 2\\n')
    try:
        prepare('.')
    except ValueError as error:
        print(error)
    else:
        raise AssertionError('verification accepted changed source')
''')
    assert result.returncode == 0, result.stdout + result.stderr
    assert ('project source changed during pytest verification: example_a.py, example_b.py, example_c.py (+1) '
            'differ from the bytes loaded' in result.stdout)
