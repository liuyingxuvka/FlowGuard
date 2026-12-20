"""The observation and replay costs follow changed source, with fresh test contexts."""

from collections import Counter
import dis
import json
import os
import sys
import tomllib

import pytest

from flowguard.intent.cache import handler_reach
from flowguard.intent.config import load_config
from flowguard.intent.runtime import Runtime
from tests._pure_helpers import write
from tests.intent_engine.test_hook_source import _git
from tests.intent_engine.test_ledger import init as init_ledger
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import _commit, _git as git_output


def project(root, source, tests):
    (root / 'app').mkdir()
    (root / 'app/__init__.py').touch()
    (root / 'app/model.py').write_text(source)
    (root / 'test_model.py').write_text('from app import model\n\n' + tests)
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath=["."]\n')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n')
    (root / 'conftest.py').write_text('''import ast
import json
from pathlib import Path
from flowguard.intent import runtime, sites

counts = {"compiles": [], "hooks": [], "model_scopes": 0}
compile_hook, intercept, scope = sites._recompile, sites.intercepted, runtime._scope

def traced_compile(function, *args, **kwargs):
    if function.__module__ == "app.model":
        counts["compiles"].append(function.__qualname__)
    return compile_hook(function, *args, **kwargs)

def traced_intercept(function, *args, **kwargs):
    if function.__module__ == "app.model":
        counts["hooks"].append(function.__qualname__)
    return intercept(function, *args, **kwargs)

def traced_scope(tree, *args, **kwargs):
    if any(isinstance(node, ast.FunctionDef) and node.name == "f0" for node in tree.body):
        counts["model_scopes"] += 1
    return scope(tree, *args, **kwargs)

sites._recompile, sites.intercepted, runtime._scope = traced_compile, traced_intercept, traced_scope

def pytest_sessionfinish(session):
    Path("counts.json").write_text(json.dumps(counts))
''')
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'baseline')
    return root / 'app/model.py'


@pytest.mark.parametrize('changed_answers', [0, 10])
def test_observation_compiles_each_point_and_seals_each_source_version_once(tmp_path, changed_answers):
    # Each function is an agreement of its own (`same F<i>`): 7.0 observes and compares agreements only.
    functions, tests = 24, 12
    baseline = ''.join(f'# flowguard: same F{i}\ndef f{i}(x):\n    return x + {i}\n' for i in range(functions))
    suite = 'import pytest\n\n@pytest.mark.parametrize("x", range(%d))\ndef test_values(x):\n' % tests
    suite += ''.join(f'    assert model.f{i}(x) == x + {i + (i < changed_answers)}\n' for i in range(functions))
    path = project(tmp_path, baseline, suite)
    path.write_text(''.join(f'# flowguard: same F{i}\ndef f{i}(x):\n    return x + {i} + {int(i < changed_answers)}\n'
                            for i in range(functions)))
    result = run(tmp_path)
    assert result.returncode == 0 and f'{tests} passed' in result.stdout, result.stdout + result.stderr
    block = next(line for line in result.stdout.splitlines() if line.startswith('FlowGuard '))
    assert (f'{changed_answers} changed' in block) == bool(changed_answers), result.stdout
    counts = json.loads((tmp_path / 'counts.json').read_text())
    assert sorted(counts['compiles']) == sorted(f'f{i}' for i in range(functions)), counts
    assert counts['model_scopes'] == 2, counts


def test_only_anchored_methods_are_hooked(tmp_path):
    baseline = 'class Container:\n' + ''.join(f'    def m{i}(self): return {i}\n' for i in range(20))
    baseline += '    # flowguard: same MEASURE\n    def measure(self, x): return x + 1\n'
    suite = 'def test_values():\n    assert model.Container().m0() == 0\n    assert model.Container().measure(0) == 1\n'
    path = project(tmp_path, baseline, suite)
    path.write_text(baseline.replace('return ', 'return 0 + '))
    result = run(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    counts = json.loads((tmp_path / 'counts.json').read_text())
    assert counts['hooks'] == ['Container.measure'], counts
    # The marked method keeps its own refusal; the twenty edited methods without an agreement are no points (7.0):
    # no `a method or nested function` line, nothing named.
    block = result.stdout.splitlines()
    block = block[next(at for at, line in enumerate(block) if line.startswith('FlowGuard ')) + 1:]
    assert block == ['not compared: Container.measure (model.py:23) (a method: its receiver is not JSON data) '
                     '-> not a failure'], result.stdout
    assert 'a method or nested function' not in result.stdout, result.stdout


def test_repeated_replays_get_fresh_literals_and_distinguish_source_versions(tmp_path):
    runtime = Runtime(tmp_path, previous={})
    file, module = 'app/model.py', 'app.model'
    source = '''VALUES = [0]
def count():
    VALUES[0] += 1
    return VALUES[0]
'''
    for text, value in [(source, 1), (source.replace('[0]\ndef', '[5]\ndef'), 6), (source, 1)]:
        for historical in (True, False):
            assert runtime.evaluate_sealed(file, module, text, 'count', [], {}, historical=historical) == \
                {'status': 'ok', 'value': value}


SOURCE = '''class DéjàVu(Exception):
    pass

def read(key):
    try:
        if key == "fallback":
            raise DéjàVu
        return {"ok": 1}[key]
    except DéjàVu: return 2
    except KeyError: return 3

def twice(first, second):
    try:
        first = int(first)
    except ValueError: first = 4
    try:
        second = int(second)
    except ValueError: second = 5
    return first + second

def unseen(x):
    try:
        return int(x)
    except TypeError:
        return 0

def ordinary(x):
    return x + 1
'''

TESTS = '''import pytest
from shop import read, twice, ordinary

def test_normal():
    assert read("ok") == 1 and twice("1", "2") == 3
    assert ordinary(1) == 2

def test_next_handler():
    assert read("other") == 3
    assert twice("1", "x") == 6

@pytest.mark.parametrize("number", [1, 2])
def test_repeat(number):
    assert read("fallback") == 2
    assert read("fallback") == 2
    assert twice("x", "2") == 6
'''

# No tool ID is allocated here and no extra events are enabled. Record exactly which
# instructions the real callback disables and which it keeps active across test IDs.
SPY = '''import json, os, sys
from pathlib import Path

calls = []
mon = getattr(sys, "monitoring", None)
if mon is not None:
    from flowguard.intent.runtime import _HUB
    callback = _HUB._instruction

    def counted(code, offset):
        result = callback(code, offset)
        if Path(code.co_filename).name == "shop.py":
            node = os.environ.get("PYTEST_CURRENT_TEST", "").partition(" (")[0]
            calls.append((node, code.co_name, offset, result is mon.DISABLE))
        return result

    _HUB._instruction = counted

def pytest_unconfigure(config):
    Path("observed.json").write_text(json.dumps(calls))
'''


@pytest.fixture
def reach_project(tmp_path):
    unloaded = 'def missing(x):\n    try: return int(x)\n    except TypeError: return 0\n'
    write(tmp_path, 'offline.py', unloaded)
    write(tmp_path, 'shop.py', SOURCE)
    write(tmp_path, 'test_shop.py', TESTS)
    write(tmp_path, 'conftest.py', SPY)
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    init_ledger(tmp_path)
    data = tomllib.loads((tmp_path / '.flowguard/ledger.toml').read_text(encoding='utf-8'))
    assert data['shop.py:twice:ValueError']['count'] == 2
    assert data['offline.py:missing:TypeError']['count'] == 1
    return _commit(tmp_path, {'.gitignore': 'observed.json\n.flowguard/cache/\n__pycache__/\n.pytest_cache/\n'})


def _calls(root, *args, no_columns=False):
    path = root / 'observed.json'
    path.unlink(missing_ok=True)
    env = dict(os.environ, PYTHONNODEBUGRANGES='1') if no_columns else None
    result = run(root, *args, env=env)
    assert result.returncode == 0 and 'passed' in result.stdout, result.stdout + result.stderr
    return json.loads(path.read_text())


def _first_instruction(function, statement):
    line, text = next((i, s) for i, s in enumerate(SOURCE.splitlines(), 1) if s.endswith(': ' + statement))
    start = len(text.removesuffix(statement).encode('utf-8'))
    code = next(c for c in compile(SOURCE, 'shop.py', 'exec').co_consts if getattr(c, 'co_name', '') == function)
    return next(i.offset for i in dis.get_instructions(code)
                if i.positions.lineno == line and i.positions.col_offset is not None and i.positions.col_offset >= start)


def test_two_parameterized_tests_both_see_handler_reach(reach_project):
    calls = _calls(reach_project)
    receipt = handler_reach(load_config(reach_project))
    if not hasattr(sys, 'monitoring'):
        assert calls == [] and receipt is None
        return
    reached = Counter((test, name, offset) for test, name, offset, disabled in calls if not disabled)
    expected = Counter()
    other = 'test_shop.py::test_next_handler'
    # The first handler's match expression ran too. Its body did not.
    expected[other, 'read', _first_instruction('read', 'return 3')] = 1
    expected[other, 'twice', _first_instruction('twice', 'second = 5')] = 1
    for number in (1, 2):
        test = f'test_shop.py::test_repeat[{number}]'
        expected[test, 'read', _first_instruction('read', 'return 2')] = 2
        expected[test, 'twice', _first_instruction('twice', 'first = 4')] = 1
    assert reached == expected
    repeat = [f'test_shop.py::test_repeat[{n}]' for n in (1, 2)]
    def line(text):
        return next(i for i, row in enumerate(SOURCE.splitlines(), 1) if text in row)
    assert receipt['commit'] == git_output(reach_project, 'rev-parse', 'HEAD').strip()
    assert {(key, at): tests for key, at, tests in receipt['sites']} == {
        ('shop.py:read:DéjàVu', line('except DéjàVu')): repeat,
        ('shop.py:read:KeyError', line('except KeyError')): [other],
        ('shop.py:twice:ValueError', line('first = 4')): repeat,
        ('shop.py:twice:ValueError', line('second = 5')): [other],
        ('shop.py:unseen:TypeError', line('except TypeError')): [],
        ('offline.py:missing:TypeError', 3): None,
    }
    disabled = Counter((name, offset) for _, name, offset, off in calls if off)
    assert disabled and max(disabled.values()) == 1
    assert all(name != 'ordinary' for _, name, _, _ in calls)


def test_unchanged_ledger_does_not_arm_instructions_again(reach_project):
    first = _calls(reach_project)
    assert any(not off for _, _, _, off in first) == hasattr(sys, 'monitoring')
    assert _calls(reach_project) == []
    path = reach_project / '.flowguard/ledger.toml'
    text = path.read_text(encoding='utf-8')
    path.write_text(text + '\nreviewed = "This existing fallback keeps the shop response stable."\n', encoding='utf-8')
    assert any(not off for _, _, _, off in _calls(reach_project)) == hasattr(sys, 'monitoring')
    assert _calls(reach_project) == []


def test_filtered_or_unobservable_run_does_not_consume_the_first_complete_observation(reach_project):
    assert _calls(reach_project, '-k', 'test_normal') == []
    assert not any(not disabled for _, _, _, disabled in _calls(reach_project, no_columns=True))
    assert any(not off for _, _, _, off in _calls(reach_project)) == hasattr(sys, 'monitoring')


def test_partial_run_and_changed_ledger_cannot_replace_complete_handler_evidence(reach_project):
    cfg = load_config(reach_project)
    _calls(reach_project)
    complete = handler_reach(cfg)
    assert (complete is not None) == hasattr(sys, 'monitoring')
    ledger = reach_project / '.flowguard' / 'ledger.toml'
    ledger.write_bytes(ledger.read_bytes() + b'\n')
    assert _calls(reach_project, '-k', 'test_normal') == []
    assert handler_reach(cfg) == complete
    suite = reach_project / 'test_shop.py'
    suite.write_text(TESTS + '''
def test_last():
    from pathlib import Path
    ledger = Path('.flowguard/ledger.toml')
    ledger.write_bytes(ledger.read_bytes() + b'\\n')
''')
    _calls(reach_project)
    assert handler_reach(cfg) == complete


def test_observing_a_handler_never_inspects_unrelated_project_proxies(reach_project):
    source = SOURCE + '''
class Proxy:
    @property
    def __class__(self):
        from pathlib import Path
        Path('proxy-access').touch()
        raise RuntimeError('this project did not access its lazy object')

untouched = Proxy()
'''
    write(reach_project, 'shop.py', source)
    _calls(reach_project)
    assert not (reach_project / 'proxy-access').exists()


def test_user_test_named_like_the_sentinel_owns_its_own_observation(reach_project):
    suite = TESTS + '''
def test_flowguard_intent():
    from shop import unseen
    assert unseen(None) == 0
'''
    write(reach_project, 'test_shop.py', suite)
    _calls(reach_project)
    receipt = handler_reach(load_config(reach_project))
    if not hasattr(sys, 'monitoring'):
        assert receipt is None
        return
    calls, = [tests for key, _, tests in receipt['sites'] if key == 'shop.py:unseen:TypeError']
    assert calls == ['test_shop.py::test_flowguard_intent']


def test_temporary_version_imported_during_test_cannot_prove_original_handler_reach(reach_project):
    write(reach_project, 'test_shop.py', TESTS + '''
def test_late_import():
    from pathlib import Path
    path = Path('offline.py')
    saved = path.read_bytes()
    try:
        path.write_bytes(saved.replace(b'int(x)', b'int(None)'))
        import offline
        assert offline.missing(1) == 0
    finally:
        path.write_bytes(saved)
''')
    _calls(reach_project)
    assert handler_reach(load_config(reach_project)) is None


def test_swallowed_user_test_protocol_cannot_consume_a_complete_run(reach_project):
    write(reach_project, 'test_shop.py', TESTS + '''
def test_flowguard_intent():
    from shop import unseen
    assert unseen(None) == 0
''')
    write(reach_project, 'conftest.py', SPY + '''
def pytest_runtest_protocol(item, nextitem):
    if item.name == 'test_flowguard_intent':
        return True
''')
    _calls(reach_project)
    assert handler_reach(load_config(reach_project)) is None


def test_no_test_body_ran_does_not_replace_handler_evidence(reach_project):
    write(reach_project, 'test_shop.py', TESTS + '''
pytestmark = pytest.mark.skipif(True, reason="unavailable on this platform")
''')
    result = run(reach_project)
    assert result.returncode == 0 and '4 skipped' in result.stdout, result.stdout + result.stderr
    assert handler_reach(load_config(reach_project)) is None
    write(reach_project, 'test_shop.py', TESTS)
    assert any(not off for _, _, _, off in _calls(reach_project)) == hasattr(sys, 'monitoring')


def test_fetching_code_without_importing_does_not_arm_ledger_sites(reach_project):
    write(reach_project, 'test_shop.py', TESTS + """
def test_fetch():
    import importlib.util
    import sys
    code = importlib.util.find_spec('offline').loader.get_code('offline')
    assert code.co_name == '<module>' and 'offline' not in sys.modules
""")
    _calls(reach_project)
    receipt = handler_reach(load_config(reach_project))
    if hasattr(sys, 'monitoring'):
        assert [tests for key, _, tests in receipt['sites'] if key == 'offline.py:missing:TypeError'] == [None]
    else:
        assert receipt is None


def test_first_import_can_itself_reach_an_exception_handler(reach_project):
    write(reach_project, 'offline.py', '''def missing(x):
    try: return int(x)
    except TypeError: return 0

answer = missing(None)
''')
    write(reach_project, 'test_shop.py', TESTS + '''
def test_import():
    import offline
    assert offline.answer == 0
''')
    # Exercise both freshly compiled code and the loader's checked bytecode.
    for _ in range(2):
        _calls(reach_project)
        receipt = handler_reach(load_config(reach_project))
        if hasattr(sys, 'monitoring'):
            calls, = [tests for key, _, tests in receipt['sites'] if key == 'offline.py:missing:TypeError']
            assert calls == ['test_shop.py::test_import']
        else:
            assert receipt is None
        ledger = reach_project / '.flowguard/ledger.toml'
        ledger.write_bytes(ledger.read_bytes() + b'\n')


def test_unrelated_wrapped_objects_need_no_hash_or_dynamic_lookup(reach_project):
    write(reach_project, 'shop.py', SOURCE + '''
from functools import wraps

class Callable:
    __hash__ = None

    def __call__(self):
        return 1

@wraps(Callable())
def wrapper():
    return 2
''')
    _calls(reach_project)
    assert (handler_reach(load_config(reach_project)) is not None) == hasattr(sys, 'monitoring')


def test_legitimate_platform_exclusions_keep_the_other_test_evidence(reach_project):
    write(reach_project, 'test_shop.py', TESTS + '''
@pytest.mark.xfail(run=False, reason="known failure")
def test_known():
    raise AssertionError("not run")

@pytest.mark.skipif(True, reason="other platform")
def test_elsewhere():
    raise AssertionError("not run")
''')
    assert any(not off for _, _, _, off in _calls(reach_project)) == hasattr(sys, 'monitoring')
    assert not _calls(reach_project)


def test_an_already_loaded_cache_wrapper_keeps_the_original_handler(reach_project):
    source = 'from functools import lru_cache\n' + SOURCE.replace('def read(key):', '@lru_cache()\ndef read(key):')
    write(reach_project, 'shop.py', source)
    _calls(reach_project)
    receipt = handler_reach(load_config(reach_project))
    if not hasattr(sys, 'monitoring'):
        assert receipt is None
        return
    calls, = [tests for key, _, tests in receipt['sites'] if key == 'shop.py:read:DéjàVu']
    assert calls == ['test_shop.py::test_repeat[1]']


def _reach_views(cfg, capsys):
    from flowguard.intent import cli
    capsys.readouterr()
    assert cli.ledger(cfg, 'check') == 0
    summary = capsys.readouterr().out
    assert cli.show_last(cfg) == 0
    details = capsys.readouterr().out
    return summary, details


def test_handler_report_counts_only_observed_sites_and_keeps_the_complete_run(reach_project, capsys):
    cfg = load_config(reach_project)
    head = git_output(reach_project, 'rev-parse', 'HEAD').strip()
    _calls(reach_project)
    summary, details = _reach_views(cfg, capsys)
    if not hasattr(sys, 'monitoring'):
        assert handler_reach(cfg) is None
        assert 'Python handler reach: unknown' in summary and 'Python 3.12' in summary
        assert 'not reached:' not in details
        return
    counts = [line for line in summary.splitlines() if line.startswith('Python handler reach:')]
    assert len(counts) == 1
    assert all(text in counts[0] for text in ('4 reached', '1 not reached', '1 unobserved', 'subprocess', head[:12],
                                               'show --last')), counts
    assert 'shop.py:unseen' not in summary and 'test_repeat' not in summary
    assert counts[0].partition(' -> ')[0] in details
    assert 'not reached: shop.py:24' in details and 'unseen' in details
    assert 'unobserved: offline.py:3' in details and 'not reached: offline' not in details
    for line, test in ((15, 'test_repeat[2]'), (18, 'test_next_handler')):
        row, = [s for s in details.splitlines() if s.startswith(f'reached: shop.py:{line} ')]
        assert 'twice' in row and 'test_shop.py::' + test in row
    _calls(reach_project, '-k', 'test_normal')
    after, partial = _reach_views(cfg, capsys)
    assert counts[0] in after and 'not reached: shop.py:24' in partial
    assert 'reached: shop.py:15 ' in partial and partial.count('Python handler reach:') == 1


@pytest.mark.parametrize('count', [3, 4, 600])
def test_many_handler_test_names_expand_on_request_without_hiding_sites(reach_project, count, capsys):
    from flowguard.intent import cli
    tests = [f'tests/test_import.py::test_read[input-{i}]' for i in range(count)]
    def change(data):
        data['sites'].extend([['shop.py:read:ValueError', 8, tests], ['shop.py:save:OSError', 12, None]])
    cfg = _saved_site(reach_project, edit=change)
    short = _reach_views(cfg, capsys)[1]
    assert cli.show_last(cfg, full=True) == 0
    full = capsys.readouterr().out
    for text in (short, full):
        assert '1 reached, 1 not reached, 1 unobserved' in text
        assert 'not reached: shop.py:24 unseen:TypeError' in text
        assert 'unobserved: shop.py:12 save:OSError' in text
    start = 'reached: shop.py:8 read:ValueError by '
    assert start + ', '.join(tests) + '\n' in full
    assert start + ', '.join(tests[:3]) in short
    if count == 3:
        assert start + ', '.join(tests) + '\n' in short
    else:
        assert tests[3] not in short and tests[-1] not in short
        assert f'(+{count - 3} more; show --last --full)' in short
    assert cli.show_last(cfg) == 0
    assert capsys.readouterr().out == short


def _saved_site(root, *, edit=None):
    from flowguard.intent import cache, ledger
    from flowguard.map.common import content_digest
    cfg = load_config(root)
    evidence = dict(ledger=ledger.reach_digest(cfg), commit=None,
                    sources={'shop.py': content_digest(root / 'shop.py')},
                    sites=[['shop.py:unseen:TypeError', 24, []]])
    if edit:
        edit(evidence)
    with cache.task_writer(cfg) as con:
        cache.put_meta(con, 'python_handler_reach', json.dumps(evidence))
    return cfg


@pytest.mark.parametrize('changed', ['ledger', 'source', 'removed', 'older', 'invalid', 'escape', 'empty', 'encoding'])
def test_handler_report_never_calls_old_unknown_or_corrupt_evidence_untested(reach_project, changed, capsys):
    from flowguard.intent import cache
    def change(data):
        if changed == 'invalid':
            data['sites'][0][-1] = False
        elif changed == 'empty':
            data['sites'][0][0] = 'shop.py::'
        elif changed == 'encoding':
            data['sources'] = {'\ud800.py': data['sources']['shop.py']}
            data['sites'][0][0] = '\ud800.py:unseen:TypeError'
        elif changed == 'escape':
            data['sources'] = {'../shop.py': data['sources']['shop.py']}
            data['sites'][0][0] = '../shop.py:unseen:TypeError'
    cfg = _saved_site(reach_project, edit=change)
    if changed == 'older':
        with cache.task_writer(cfg) as con:
            con.execute("DELETE FROM meta WHERE k='python_handler_reach'")
            cache.save_last(con, dict(scope='repo', version='7.0.0', stamp=1.0, run='pytest', baseline='a' * 40,
                                      baseline_kind='task', title='Earlier tests', seconds=0.0, pytest=None,
                                      lines=[], ignored=0, compared=[]))
    elif changed == 'ledger':
        record = reach_project / '.flowguard/ledger.toml'
        record.write_bytes(record.read_bytes() + b'\n')
    elif changed == 'source':
        source = reach_project / 'shop.py'
        source.write_bytes(b'# newer source\n' + source.read_bytes())
    elif changed == 'removed':
        (reach_project / 'shop.py').unlink()
    from flowguard.intent import cli
    capsys.readouterr()
    code = cli.ledger(cfg, 'check')
    assert code == (1 if changed == 'removed' else 0)
    summary = capsys.readouterr().out
    assert cli.show_last(cfg) == 0
    details = capsys.readouterr().out
    if changed in ('source', 'removed'):
        [count] = [s for s in summary.splitlines() if s.startswith('Python handler reach:')]
        assert '1 changed file excluded' in count and 'shop.py' not in count and 'show --last' in count
        assert 'unknown: shop.py (source changed since observation)' in details
    for view in (summary, details):
        assert 'Python handler reach: unknown' in view, view
        assert 'not reached:' not in view and '0 reached' not in view, view
        if changed == 'older':
            assert '7.0.0' in view and 'Python 3.12' in view
        if changed in ('invalid', 'escape', 'empty', 'encoding'):
            assert 'invalid handler observation' in view


@pytest.mark.parametrize('slot, raw', [('last_lines:partial', '{'), ('last_lines', '{}'), ('last_lines', '[')])
def test_unrelated_or_broken_run_cannot_block_ledger_check(reach_project, capsys, slot, raw):
    from flowguard.intent import cache, cli
    cfg = load_config(reach_project)
    with cache.task_writer(cfg) as con:
        cache.put_meta(con, slot, raw)
    capsys.readouterr()
    assert cli.ledger(cfg, 'check') == 0
    summary = capsys.readouterr().out
    assert '0 red, 0 unverified' in summary
    assert ('Python handler reach: unknown' in summary) == (slot == 'last_lines')


def test_changed_source_does_not_erase_other_files_observed_by_the_same_run(reach_project, capsys):
    from flowguard.map.common import content_digest

    def pair(data):
        data['sources']['offline.py'] = content_digest(reach_project / 'offline.py')
        data['sites'].append(['offline.py:missing:TypeError', 3, ['test_import.py::test_offline']])

    cfg = _saved_site(reach_project, edit=pair)
    source = reach_project / 'shop.py'
    source.write_bytes(b'# moved\n' + source.read_bytes())
    summary, details = _reach_views(cfg, capsys)
    assert '1 reached, 0 not reached' in summary and '1 changed file' in summary
    assert 'reached: offline.py:3 missing:TypeError by test_import.py::test_offline' in details
    assert 'shop.py:24' not in details and 'shop.py' in details and 'source changed' in details
