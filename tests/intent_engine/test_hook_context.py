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


@pytest.mark.parametrize('calibration', ['', '(mode: str) -> ok: bool calibrated_by=tests/test_model.py::test_limit'])
def test_a_project_trace_sees_one_call_from_the_native_caller(tmp_path, calibration, capsys):
    """An extra caller can break provenance and hide a failed check, even if the value is right (#42)."""
    from tests.intent_engine.test_plugin import run
    from tests.intent_engine._cli_fixture import last, main

    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(tmp_path, 'model.py', f'''\
# flowguard: same PERMITTED{calibration}
def permitted(mode: str) -> bool:
    return mode == "bounded"


def evaluate():
    return permitted("bounded")
''')
    write(tmp_path, 'tests/test_model.py', '''\
import sys
import importlib
import model
from model import evaluate, permitted


def test_limit():
    assert permitted("bounded")


def test_provenance():
    seen = []
    def watch(frame, event, arg):
        if event == "call" and frame.f_code.co_name == "permitted":
            seen.append(frame.f_back.f_code.co_name)
        return watch

    previous = sys.gettrace()
    sys.settrace(watch)
    try:
        assert evaluate()
        assert sys.gettrace() is watch
    finally:
        sys.settrace(previous)
    # A spurious caller makes the dependency unknown. A missing unrelated input
    # would then cause this comparison to be skipped instead of reporting the mismatch.
    required = {"reading"} if seen == ["evaluate"] else {"reading", "unrelated"}
    inputs = {"reading": 4}
    assert required <= inputs.keys()
    audit_pass = all(inputs[key] == 1 for key in required if key in inputs)
    assert audit_pass is False
    assert seen == ["evaluate"]
    importlib.reload(model)


def test_after_reload():
    assert callable(model.permitted)
''')
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'native check')
    plain = run(tmp_path, plugin=False)
    assert plain.returncode == 0 and '3 passed' in plain.stdout, plain.stdout + plain.stderr
    watched = run(tmp_path)
    assert watched.returncode == 0 and '3 passed' in watched.stdout, watched.stdout + watched.stderr
    for output in (watched.stdout, last(tmp_path)):
        assert 'not compared: PERMITTED' in output and 'project trace' in output, output
        assert 'not reached' not in output, output
    assert main(['show', '--last', '--full'], cwd=tmp_path) == 0
    detail = capsys.readouterr().out
    assert 'ran in 2 tests:' in detail and 'test_provenance' in detail, detail
    # No project tracer on this run. Do not carry the earlier gap over to a genuine observation.
    alone = run(tmp_path, 'tests/test_model.py::test_limit')
    assert alone.returncode == 0 and 'project trace' not in alone.stdout, alone.stdout + alone.stderr
    if calibration:
        # Normal tests still exercise the allowed mode. The independent rule must catch the other one.
        write(tmp_path, 'tests/intent/policy.py', """\
from flowguard.intent import rule, row

@rule('PERMITTED', decides='explicit permission', fields={'mode': ('bounded', 'unknown')},
      anchor='PERMITTED', source='assumed: only bounded is allowed')
def PERMITTED(mode):
    return mode == 'bounded'

PERMITTED.rows(row(mode='unknown', expect=False, why='unknown modes must be rejected'))
""")
        path = tmp_path / 'model.py'
        path.write_text(path.read_text().replace('return mode == "bounded"', 'return True'))
        broken = run(tmp_path)
        assert broken.returncode == 1 and 'red: rule PERMITTED' in broken.stdout, broken.stdout + broken.stderr
        assert 'unknown' in broken.stdout and 'project trace' in broken.stdout, broken.stdout


def test_trace_sees_native_lines_nested_names_and_shared_constants(tmp_path):
    import sys
    from flowguard.intent.runtime import Runtime
    from tests.intent_engine.test_hook_source import load

    path = tmp_path / 'native.py'
    write(tmp_path, 'native.py', '''\
from math import sqrt
OPTIONS = ("bounded", "open")


class Validator:
    def allowed(self, mode, *, amount=4):
        """Only the branch actually taken should appear in a project trace."""
        if mode != "bounded":
            return False
        choices = ("bounded", "open")
        def check():
            return sqrt(amount)
        return choices is OPTIONS, check.__qualname__, check()


def result(x):
    try:
        return 12 // x
    except ZeroDivisionError:
        return 0
''')
    module = load(path)

    def traced(fn, *args):
        events = []
        def watch(frame, event, arg):
            if frame.f_code.co_filename == str(path):
                events.append((event, frame.f_code.co_qualname, frame.f_lineno))
            return watch
        previous = sys.gettrace()
        sys.settrace(watch)
        try:
            return fn(*args), events
        finally:
            sys.settrace(previous)

    for fn, args in [(module.Validator().allowed, ('bounded',)), (module.result, (0,)), (module.result, (3,))]:
        expected = traced(fn, *args)
        runtime = Runtime(tmp_path, previous={})
        with runtime.hook(fn):
            assert traced(fn, *args) == expected
        assert not runtime.readings
    # A program can replace live code after import. Never substitute the old text.
    function = module.result
    function.__code__ = function.__code__.replace(co_exceptiontable=b'')
    with pytest.raises(sites.NotMutable, match='differs from its source'):
        with runtime.hook(function):
            pytest.fail('must refuse to replace a modified function body')
    with pytest.raises(ZeroDivisionError):
        function(0)


@pytest.mark.parametrize('edited', [True, False])
def test_project_that_keeps_a_reference_to_its_code_keeps_the_same_identity(tmp_path, edited):
    from tests.intent_engine.test_plugin import run
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(tmp_path, 'model.py', '''\
# flowguard: same POSITIVE
def positive(x):
    return x > 0

EXPECTED = positive.__code__
''')
    write(tmp_path, 'tests/test_identity.py', '''\
import sys
import model

def test_direct_caller():
    seen = []
    def trace(frame, event, arg):
        if event == 'call' and frame.f_code is model.EXPECTED:
            seen.append(frame.f_back.f_code.co_name)
        return trace
    previous = sys.gettrace()
    try:
        sys.settrace(trace)
        assert model.positive(2)
    finally:
        sys.settrace(previous)
    assert seen == ['test_direct_caller']
''')
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'record original function')
    if edited:
        write(tmp_path, 'model.py', (tmp_path / 'model.py').read_text().replace('x > 0', 'x >= 1'))
    result = run(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert 'not compared:' in result.stdout and 'code object' in result.stdout, result.stdout


def test_method_recording_preserves_literal_whitespace_and_source_columns(tmp_path):
    import sys
    from flowguard.intent.runtime import Runtime
    from tests.intent_engine.test_hook_source import load

    path = tmp_path / 'stock.py'
    write(tmp_path, 'stock.py', '''\
class Stock:
    @staticmethod
    def allowed(n):
        """Maximum size.

        Keep batches small.
        """
        return n <= 8

    @staticmethod
    def label(n):
        return """Order
        quantity: """ + str(n)

    @staticmethod
    def receipt(n):
        return """Receipt
No: """ + str(n)
''')
    stock = load(path).Stock
    for fn, expected in [(stock.allowed, False), (stock.label, 'Order\n        quantity: 9'),
                         (stock.receipt, 'Receipt\nNo: 9')]:
        runtime = Runtime(tmp_path, previous={})
        original = fn.__code__

        def observed():
            events = []

            def watch(frame, event, arg):
                if frame.f_code.co_filename == str(path):
                    events.append((event, frame.f_lineno, arg))
                return watch

            previous = sys.gettrace()
            sys.settrace(watch)
            try:
                assert fn(9) == expected
            finally:
                sys.settrace(previous)
            return events

        native = observed()
        assert native[-1][0] == 'return' and native[-1][2] == expected
        with runtime.hook(fn, name='ORDER'):
            assert fn(9) == expected
            actual = observed()
            assert actual == native, (actual, native)
        assert fn.__code__ is original
        assert len(runtime.readings) == 1


def test_recording_takes_the_function_body_without_rerunning_type_parameters(tmp_path):
    import sys
    from flowguard.intent.runtime import Runtime
    from tests.intent_engine.test_hook_source import load

    signature = 'pick[T](v: T) -> T' if sys.version_info >= (3, 12) else 'pick(v: int) -> int'
    box = 'Box[T]' if sys.version_info >= (3, 12) else 'Box'
    write(tmp_path, 'choose.py', f"""\
def {signature}:
    return v

class {box}:
    @staticmethod
    def size(v: int) -> int:
        return v
""")
    module = load(tmp_path / 'choose.py')
    for fn in (module.pick, module.Box.size):
        original = fn.__code__
        runtime = Runtime(tmp_path, previous={})
        with runtime.hook(fn, name='PICK'):
            assert fn.__code__.co_flags == original.co_flags
            assert fn(5) == 5
        assert len(runtime.readings) == 1 and fn.__code__ is original


def test_blank_line_in_a_multiline_string_cannot_hide_a_real_disagreement(tmp_path):
    from tests.intent_engine.test_plugin import run
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(tmp_path, 'stock.py', '# flowguard: same LIMIT\ndef allowed(n):\n'
          '    caption = """First line\n   \nLast line"""\n'
          '    return n <= 8\n')
    write(tmp_path, 'delivery.py', '# flowguard: same LIMIT\ndef allowed(n):\n    return n <= 9\n')
    write(tmp_path, 'tests/test_stock.py', 'from stock import allowed\ndef test_limit(): assert not allowed(9)\n')
    native = run(tmp_path, plugin=False)
    assert native.returncode == 0 and '1 passed' in native.stdout
    watched = run(tmp_path)
    assert watched.returncode == 1 and 'red: same LIMIT' in watched.stdout, watched.stdout + watched.stderr
    assert 'n=9' in watched.stdout and 'stock.py' in watched.stdout and 'delivery.py' in watched.stdout


def test_recording_a_local_function_with_no_closure_keeps_its_nested_flag(tmp_path):
    from flowguard.intent.runtime import Runtime
    from tests.intent_engine.test_hook_source import load

    write(tmp_path, 'rate.py', '''\
def factory():
    def charge(x):
        return x + 1
    return charge
''')
    fn = load(tmp_path / 'rate.py').factory()
    original = fn.__code__
    runtime = Runtime(tmp_path, previous={})
    with runtime.hook(fn, name='RATE'):
        assert fn.__code__.co_flags == original.co_flags
        assert fn(5) == 6
    assert len(runtime.readings) == 1 and fn.__code__ is original


def test_a_folded_branch_cannot_hide_a_live_disagreement(tmp_path):
    from tests.intent_engine.test_plugin import run

    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(tmp_path, 'pickup.py', '''\
# flowguard: same LIMIT
def allowed(n):
    """No limit during the trial."""
    if False:
        return n <= 8
    return True
''')
    write(tmp_path, 'delivery.py', '# flowguard: same LIMIT\ndef allowed(n):\n    return n <= 9\n')
    write(tmp_path, 'tests/test_order.py', 'from pickup import allowed\ndef test_order(): assert allowed(10)\n')
    native = run(tmp_path, plugin=False)
    assert native.returncode == 0 and '1 passed' in native.stdout
    watched = run(tmp_path)
    assert watched.returncode == 1 and 'red: same LIMIT' in watched.stdout, watched.stdout + watched.stderr
    assert 'n=10' in watched.stdout and 'pickup.py' in watched.stdout and 'delivery.py' in watched.stdout


def test_a_cached_hook_yields_to_a_project_that_later_keeps_the_code(tmp_path):
    from tests.intent_engine.test_plugin import run

    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(tmp_path, 'model.py', '# flowguard: same LIMIT\ndef allowed(n):\n    return n <= 8\n')
    write(tmp_path, 'conftest.py', '''\
import pytest

@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    if item.name == 'test_traced':
        import model
        model.expected = model.allowed.__code__
    return (yield)
''')
    write(tmp_path, 'tests/test_trace.py', '''\
import sys
import model

def test_plain():
    assert model.allowed(2)

def test_traced():
    seen = []
    def watch(frame, event, arg):
        if event == 'call' and frame.f_code is model.expected:
            seen.append(frame.f_locals['n'])
        return watch
    previous = sys.gettrace()
    sys.settrace(watch)
    try:
        assert model.allowed(4)
    finally:
        sys.settrace(previous)
    assert seen == [4]
''')
    for plugin in (False, True):
        result = run(tmp_path, plugin=plugin)
        assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert 'not compared: LIMIT' in result.stdout and 'code object' in result.stdout, result.stdout
