"""Shared observers retain dynamic entries and failure/ownership boundaries."""
import importlib
from pathlib import Path
import subprocess
import sys
import uuid
from collections import Counter
from contextvars import copy_context
from threading import Thread

import pytest

from flowguard.intent.flow import Capture
from flowguard.intent.runtime import HandlerReach, Runtime, _HUB, _PRIVATE
from flowguard.intent.tracer import Footprint
from tests.test_pure_verification_isolation import make_case


def test_footprint_discovers_module_imported_after_scope_entry(tmp_path, monkeypatch):
    name = 'late_observer_' + uuid.uuid4().hex
    source = tmp_path / (name + '.py')
    source.write_text('def late(): return 7\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    with Footprint(lambda filename: filename == str(source)) as footprint:
        try:
            assert importlib.import_module(name).late() == 7
        finally:
            sys.modules.pop(name, None)
    assert (str(source), 1, 'late') in footprint.entered


def test_nested_capture_and_footprint_share_one_observer(tmp_path):
    cfg, index, _, app = make_case(tmp_path)
    ambient = sys.gettrace()
    ambient_records, ambient_tool = tuple(_HUB.records), _HUB.tool
    with Capture(tmp_path, index, 'outer') as outer:
        owner = _HUB.tool if hasattr(sys, 'monitoring') else sys.gettrace()
        with Footprint(lambda filename: filename == app.__file__) as footprint:
            with Capture(tmp_path, index, 'inner') as inner:
                assert (_HUB.tool if hasattr(sys, 'monitoring') else sys.gettrace()) is owner
                assert app.accept(True) is True
    assert sys.gettrace() is ambient
    assert len(_HUB.records) == len(ambient_records)
    assert all(actual is expected for actual, expected in zip(_HUB.records, ambient_records))
    assert _HUB.tool is ambient_tool
    assert [(e.phase, e.result) for e in outer.events] == [('call', None), ('return', True)]
    assert [(e.phase, e.result) for e in inner.events] == [('call', None), ('return', True)]
    assert any(key[2] == 'accept' for key in footprint.entered)
    assert not outer.issues and not inner.issues


def test_private_runtime_keeps_open_real_frame_completion(tmp_path):
    token = None
    def begin():
        nonlocal token
        token = _PRIVATE.set(True)
        return 7
    runtime = Runtime(tmp_path)
    try:
        with runtime.record({begin.__code__: 'BEGIN'}) as events:
            assert begin() == 7
            assert events is runtime.events
            assert [(e['phase'], e['value']) for e in runtime.events] == [('call', None), ('return', 7)]
    finally:
        if token is not None:
            _PRIVATE.reset(token)
    assert [(e['phase'], e['value']) for e in runtime.events] == [('call', None), ('return', 7)]


def test_rejected_shared_observer_is_unknown_and_can_recover(tmp_path):
    sdk = Path(__file__).resolve().parents[2]
    script = '''import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from tests.test_pure_verification_isolation import make_case
from flowguard.intent.flow import Capture
from flowguard.intent.runtime import _HUB
_,index,_,app=make_case(Path(sys.argv[2]))
block=[True]
def deny(event,args):
    forbidden='sys.monitoring.register_callback' if hasattr(sys,'monitoring') else 'sys.settrace'
    if event==forbidden and block[0]:
        block[0]=False
        raise RuntimeError('audit refuses recorder')
sys.addaudithook(deny)
with Capture(Path(sys.argv[2]),index,'rejected') as rejected:
    assert app.accept(True) is True
assert not rejected.events and any('audit refuses recorder' in issue for issue in rejected.issues)
assert not _HUB.records and _HUB.tool is None
with Capture(Path(sys.argv[2]),index,'recovered') as recovered:
    assert app.accept(False) is False
assert [(e.phase,e.result) for e in recovered.events]==[('call',None),('return',False)]
assert not recovered.issues
'''
    result = subprocess.run([sys.executable, '-I', '-c', script, str(sdk), str(tmp_path)],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_dynamic_monitor_does_not_keep_finished_code_objects(tmp_path):
    import gc
    import weakref
    source = str(tmp_path / 'transient_observer.py')
    runtime = Runtime(tmp_path)
    refs, calls = [], []
    def record(frame, event, arg):
        calls.append((frame.f_code.co_name, event))
        return record
    with runtime.record(predicate=lambda code: code.co_filename == source, callback=record, private=True):
        for value in range(8):
            namespace = {}
            exec(compile(f'def entry(): return {value}\n', source, 'exec'), namespace)
            refs.append(weakref.ref(namespace['entry'].__code__))
            assert namespace['entry']() == value
            del namespace
            gc.collect()
        assert all(ref() is None for ref in refs)
    assert calls == [(name, phase) for _ in range(8)
                     for name in ('<module>', 'entry') for phase in ('call', 'return')]
    assert not runtime.issues


def _handler_program():
    import ast

    source = '''class DéjàVu(Exception):
    pass

def select(key):
    try:
        if key == "first":
            raise DéjàVu
        return {"ok": 7}[key]
    except DéjàVu: return 11
    except KeyError: return 13

def twin(first, second):
    try:
        first = int(first)
    except ValueError: first = 3
    try:
        second = int(second)
    except ValueError: second = 4
    return first + second
'''
    scope = {}
    exec(compile(source, 'shop.py', 'exec'), scope)
    sites = {}
    for function in ast.parse(source).body[1:]:
        sites[function.name] = [
            (handler.type.id, handler.lineno, (handler.body[0].lineno, handler.body[0].col_offset,
                                               handler.body[-1].end_lineno, handler.body[-1].end_col_offset))
            for handler in ast.walk(function) if isinstance(handler, ast.ExceptHandler)]
    return scope['select'], scope['twin'], sites


def test_only_entering_the_handler_body_counts_even_on_one_line(tmp_path):
    select, twin, sites = _handler_program()
    ambient = tuple(_HUB.records), _HUB.tool, sys.gettrace()
    with HandlerReach(Runtime(tmp_path, previous={})) as reach:
        reach.bind(select.__code__, sites['select'] + [('absent', 99, (99, 0, 99, 5))])
        reach.bind(twin.__code__, sites['twin'])
        with reach.test('test_normal'):
            assert select('ok') == 7 and twin('1', '2') == 3
        with reach.test('test_next'):
            # Both match expressions are evaluated. Only the second handler is entered.
            assert select('other') == 13 and twin('1', 'x') == 5
    assert not reach.issues
    assert reach.hits == ({('DéjàVu', 9): set(), ('KeyError', 10): {'test_next'},
                           ('ValueError', 15): set(), ('ValueError', 18): {'test_next'}}
                          if hasattr(sys, 'monitoring') else {})
    assert (tuple(_HUB.records), _HUB.tool, sys.gettrace()) == ambient


def test_two_named_tests_both_see_reach_and_non_reach_offsets_disable_once(tmp_path):
    select, _, sites = _handler_program()
    runtime = Runtime(tmp_path, previous={})
    disabled, kept = Counter(), Counter()
    mon = getattr(sys, 'monitoring', None)
    with HandlerReach(runtime) as reach:
        reach.bind(select.__code__, sites['select'])
        tool = _HUB.tool
        if mon:
            def count(code, offset):
                result = previous(code, offset)
                if code is select.__code__:
                    (disabled if result is mon.DISABLE else kept)[offset] += 1
                return result

            previous = mon.register_callback(tool, mon.events.INSTRUCTION, count)
        try:
            for name in ('test_select[1]', 'test_select[2]'):
                reach.bind(select.__code__, sites['select'])
                with reach.test(name), runtime.record({select.__code__: 'READ'}):
                    assert _HUB.tool == tool
                    assert select('first') == select('first') == 11
        finally:
            if mon:
                mon.register_callback(tool, mon.events.INSTRUCTION, previous)
    assert not reach.issues and not runtime.issues
    assert [event['phase'] for event in runtime.events] == ['call', 'return'] * 4
    if mon:
        assert reach.hits[('DéjàVu', 9)] == {'test_select[1]', 'test_select[2]'}
        assert list(kept.values()) == [4]
        assert disabled and max(disabled.values()) == 1
    else:
        assert reach.hits == {}


@pytest.mark.parametrize('scope', ['global', 'local'])
@pytest.mark.parametrize('event', ['PY_START', 'PY_RETURN', 'PY_RESUME', 'INSTRUCTION', 'LINE',
                                   'dynamic', 'late', 'temporary'])
def test_handler_reach_keeps_the_other_tools_actual_events(tmp_path, scope, event):
    select, _, sites = _handler_program()
    code = select.__code__
    runtime = Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)
    if mon is None:
        with HandlerReach(runtime) as reach, reach.test('ordinary'):
            reach.bind(code, sites['select'])
            assert select('first') == 11
        assert not reach.active and not reach.hits
        return
    outside = next(n for n in (1, 2, 0, 5) if mon.get_tool(n) is None)
    late = event in ('late', 'temporary')
    flag = mon.events.PY_START if late else mon.events.INSTRUCTION if event == 'dynamic' else getattr(mon.events, event)
    signals = []

    def watch(target, offset, *args):
        if target is code:
            signals.append(offset)
            if event == 'LINE':
                return mon.DISABLE

    def arm(mask):
        if mask and event == 'dynamic':
            mask |= mon.events.PY_RESUME
        if scope == 'global':
            mon.set_events(outside, mask)
        else:
            mon.set_local_events(outside, code, mask)

    mon.use_tool_id(outside, 'second observer')
    try:
        mon.register_callback(outside, flag, watch)
        if not late:
            arm(flag)
        assert select('first') == 11
        ordinary = signals[:]
        if event not in ('PY_RESUME', 'late', 'temporary'):
            assert ordinary
        signals.clear()
        with HandlerReach(runtime) as reach:
            reach.bind(code, sites['select'])
            with reach.test('warm'):
                assert select('first') == 11
            records = (runtime.record(predicate=lambda c: c is code, callback=lambda *args: True)
                       if event in ('PY_RESUME', 'dynamic') else runtime.record({code: 'READ'}))
            with records:
                if late:
                    arm(flag)
                for name in ('first', 'second'):
                    with reach.test(name):
                        assert select('first') == 11
                    if event == 'temporary':
                        arm(0)
        assert select('first') == 11
        if late:
            assert signals == [0] * (1 if event == 'temporary' else 3)
        else:
            assert signals == ([] if event == 'LINE' else ordinary * 4)
        if event == 'dynamic':
            assert any('another tool' in issue for issue in runtime.issues)
        if late or event in ('INSTRUCTION', 'LINE', 'dynamic'):
            assert not reach.hits and any('another tool' in issue for issue in reach.issues)
        else:
            assert not reach.issues and not runtime.issues
            assert reach.hits == {('DéjàVu', 9): {'warm', 'first', 'second'}, ('KeyError', 10): set()}
    finally:
        arm(0)
        mon.register_callback(outside, flag, None)
        mon.free_tool_id(outside)


def test_instruction_conflict_stays_local_and_preserves_disjoint_reach(tmp_path):
    select, twin, sites = _handler_program()
    runtime, other = Runtime(tmp_path, previous={}), Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)
    if mon is None:
        with runtime.record({select.__code__: 'READ'}):
            assert select('first') == 11
        assert [event['phase'] for event in runtime.events] == ['call', 'return']
        return
    first, second = [n for n in (1, 2, 0, 5) if mon.get_tool(n) is None][:2]
    seen = []
    mon.use_tool_id(first, 'instructions')
    mon.use_tool_id(second, 'boundary')
    try:
        mon.register_callback(first, mon.events.INSTRUCTION, lambda c, off: seen.append(off))
        mon.register_callback(second, mon.events.PY_START, lambda c, off: None)
        mon.set_local_events(second, twin.__code__, mon.events.PY_START)
        mon.set_local_events(first, twin.__code__, mon.events.INSTRUCTION)
        assert twin('1', 'x') == 5
        expected = seen[:]
        assert expected
        with HandlerReach(runtime) as reach, reach.test('named'):
            reach.bind(select.__code__, sites['select'])
            with runtime.record({select.__code__: 'READ'}):
                assert select('first') == 11
                with other.record({twin.__code__: 'SECOND'}):
                    assert twin('1', 'x') == 5
                assert select('first') == 11
        assert twin('1', 'x') == 5
        assert seen == expected * 3
        assert reach.hits[('DéjàVu', 9)] == {'named'} and not reach.issues and not runtime.issues
        assert any('another tool' in issue for issue in other.issues)
    finally:
        for tool, flag in ((first, mon.events.INSTRUCTION), (second, mon.events.PY_START)):
            mon.set_local_events(tool, twin.__code__, 0)
            mon.register_callback(tool, flag, None)
            mon.free_tool_id(tool)


def test_handler_reach_ignores_private_stale_thread_and_outside_calls(tmp_path):
    select, _, sites = _handler_program()
    with HandlerReach(Runtime(tmp_path, previous={})) as reach:
        reach.bind(select.__code__, sites['select'])
        assert select('first') == 11
        with reach.test('previous'):
            stale = copy_context()
        with reach.test('current'):
            assert stale.run(select, 'first') == 11
            token = _PRIVATE.set(True)
            try:
                assert select('first') == 11
            finally:
                _PRIVATE.reset(token)
            values = []
            thread = Thread(target=copy_context().run, args=(lambda: values.append(select('first')),))
            thread.start()
            thread.join()
            assert values == [11]
            assert all(not hits for hits in reach.hits.values())
            assert select('first') == 11
    assert not reach.issues
    assert reach.hits == ({('DéjàVu', 9): {'current'}, ('KeyError', 10): set()} if hasattr(sys, 'monitoring') else {})


def test_handler_exceptional_exit_preserves_the_surrounding_observer(tmp_path):
    select, _, sites = _handler_program()
    runtime = Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)
    with runtime.record({select.__code__: 'SELECT'}):
        tool, records = _HUB.tool, tuple(_HUB.records)
        if mon:
            before = mon.get_local_events(tool, select.__code__)
        with pytest.raises(LookupError, match='project failure'):
            with HandlerReach(runtime) as reach, reach.test('test_example'):
                reach.bind(select.__code__, sites['select'])
                if mon:
                    assert mon.get_local_events(tool, select.__code__) == before | mon.events.INSTRUCTION
                assert select('other') == 13
                raise LookupError('project failure')
        assert (tuple(_HUB.records), _HUB.tool) == (records, tool)
        if mon:
            assert mon.get_local_events(tool, select.__code__) == before
        assert select('ok') == 7
    assert [event['value'] for event in runtime.events if event['phase'] == 'return'] == [13, 7]
    assert not reach.issues and not runtime.issues


def test_missing_or_rejected_binding_never_counts_as_an_unreached_handler(tmp_path, monkeypatch):
    select, _, sites = _handler_program()
    runtime = Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)
    if mon is None:
        with HandlerReach(runtime) as reach:
            reach.bind(select.__code__, sites['select'])
            assert not reach.active and not reach.hits
        return
    install = mon.set_local_events

    def reject(tool, code, events):
        if code is select.__code__ and events & mon.events.INSTRUCTION:
            raise RuntimeError('binding refused')
        install(tool, code, events)

    with monkeypatch.context() as patch:
        patch.setattr(mon, 'set_local_events', reject)
        with HandlerReach(runtime) as reach:
            reach.bind(select.__code__, sites['select'])
            assert select('other') == 13
        assert not reach.hits and any('binding refused' in issue for issue in reach.issues)
    with HandlerReach(runtime) as reach:
        reach.bind(select.__code__, sites['select'])
        assert reach.hits
        installed = mon.get_local_events(_HUB.tool, select.__code__)
        install(_HUB.tool, select.__code__, installed & ~mon.events.INSTRUCTION)
    assert not reach.hits and any('removed' in issue for issue in reach.issues)


def test_failed_handler_cleanup_reports_the_failure_without_masking_project_errors(tmp_path, monkeypatch):
    select, _, sites = _handler_program()
    runtime = Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)
    ambient = tuple(_HUB.records), tuple(_HUB.reaches), _HUB.tool
    if mon:
        install = mon.set_local_events

        def reject_release(tool, code, events):
            install(tool, code, events)
            if code is select.__code__ and not events & mon.events.INSTRUCTION:
                raise RuntimeError('release refused')

        monkeypatch.setattr(mon, 'set_local_events', reject_release)
    with pytest.raises(LookupError, match='original failure'):
        with HandlerReach(runtime) as reach, reach.test('test_example'):
            reach.bind(select.__code__, sites['select'])
            tool = _HUB.tool
            assert select('other') == 13
            if mon:
                assert reach.hits[('KeyError', 10)] == {'test_example'}
            raise LookupError('original failure')
    assert not reach.bindings and not reach.active and not reach.hits
    assert (tuple(_HUB.records), tuple(_HUB.reaches), _HUB.tool) == ambient
    if mon:
        assert any('release refused' in issue for issue in reach.issues)
        if _HUB.tool is None:
            assert mon.get_tool(tool) is None
        else:
            assert not mon.get_local_events(tool, select.__code__) & mon.events.INSTRUCTION
    else:
        assert not reach.issues


def test_cleanup_handler_is_observed_on_both_normal_and_exceptional_exit(tmp_path):
    source = """def close(action, cleanup):
    try:
        action()
    finally:
        try:
            cleanup()
        except OSError:
            pass
"""
    namespace = {}
    exec(compile(source, 'cleanup.py', 'exec'), namespace)
    close = namespace['close']

    def fail():
        raise LookupError('action failed')

    def broken():
        raise OSError('cleanup failed')

    def ok():
        return None

    with HandlerReach(Runtime(tmp_path, previous={})) as reach:
        reach.bind(close.__code__, [('OSError', 7, (8, 12, 8, 16))])
        for cleanup, name in [(ok, 'clean'), (broken, 'broken')]:
            with reach.test('normal-' + name):
                close(ok, cleanup)
            with reach.test('exceptional-' + name), pytest.raises(LookupError, match='action failed'):
                close(fail, cleanup)
    assert not reach.issues
    assert reach.hits == ({('OSError', 7): {'normal-broken', 'exceptional-broken'}}
                          if hasattr(sys, 'monitoring') else {})


def test_replaced_callback_with_local_events_still_armed_invalidates_absence(tmp_path):
    # Replacing an interpreter-wide callback must not damage pytest's own evidence.
    script = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tests.intent_engine.test_shared_observer import _replace_callback, _nested_replacement, _missing_entry_callback
root = Path(sys.argv[2])
_replace_callback(root)
_nested_replacement(root)
_missing_entry_callback(root)
"""
    sdk = Path(__file__).resolve().parents[2]
    result = subprocess.run([sys.executable, '-I', '-c', script, str(sdk), str(tmp_path)],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def _replace_callback(tmp_path):
    select, _, sites = _handler_program()
    mon = getattr(sys, 'monitoring', None)
    with HandlerReach(Runtime(tmp_path, previous={})) as reach:
        reach.bind(select.__code__, sites['select'])
        if mon:
            mon.register_callback(_HUB.tool, mon.events.INSTRUCTION, lambda code, offset: None)
        with reach.test('real_test'):
            assert select('other') == 13
    assert not reach.hits
    assert bool(reach.issues) == bool(mon)
    if mon:
        assert any('callback' in issue for issue in reach.issues)


def _nested_replacement(tmp_path):
    select, _, sites = _handler_program()
    runtime = Runtime(tmp_path, previous={})
    with HandlerReach(runtime) as outer:
        outer.bind(select.__code__, sites['select'])
        with outer.test('before'):
            assert select('first') == 11
        if hasattr(sys, 'monitoring'):
            assert outer.hits[('DéjàVu', 9)] == {'before'}
        _replace_callback(tmp_path)
        # Another observer must get real evidence before the damaged outer scope exits.
        with HandlerReach(runtime) as fresh:
            fresh.bind(select.__code__, sites['select'])
            with fresh.test('fresh'):
                assert select('other') == 13
        assert not fresh.issues
        if hasattr(sys, 'monitoring'):
            assert fresh.hits[('KeyError', 10)] == {'fresh'}
    assert not outer.hits
    assert bool(outer.issues) == hasattr(sys, 'monitoring')
    assert not _HUB.reaches and _HUB.tool is None


def _missing_entry_callback(tmp_path):
    def target(value):
        return value

    def bind(reach):
        code = target.__code__
        site = code.co_qualname.replace('.<locals>.', '.'), code.co_firstlineno
        reach.bind_entries(code, code.co_filename, 'example.py', {site: 'site'})

    runtime = Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)

    def interrupt(observe=True):
        with HandlerReach(runtime) as reach, reach.test('missing callback'):
            if observe:
                bind(reach)
            if mon is None:
                assert not reach.active and not reach.entries and not reach.seen
                return
            mon.register_callback(_HUB.tool, mon.events.PY_START, None)
            assert target(42) == 42
        assert not reach.seen
        assert ('entry observation callback' in reach.edit_error) == observe

    interrupt()
    # Restore an enclosing observer even when the exiting scope has no entry bindings.
    for observe in (True, False):
        with HandlerReach(runtime) as outer, outer.test('outer'):
            bind(outer)
            interrupt(observe)
            assert not outer.seen
            with HandlerReach(runtime) as fresh, fresh.test('recovered'):
                bind(fresh)
                assert target(43) == 43
            assert not fresh.edit_error and fresh.seen == ({'site'} if mon else set())
        assert ('entry observation callback' in outer.edit_error) == bool(mon)
    assert not _HUB.reaches and _HUB.tool is None


def test_handler_observation_does_not_format_project_constants(tmp_path):
    source = 'def parse(s):\n    try: return int(s)\n    except ValueError: return 0x' + 'F' * 4000
    namespace = {}
    exec(compile(source, 'large.py', 'exec'), namespace)
    parse = namespace['parse']
    with HandlerReach(Runtime(tmp_path, previous={})) as reach:
        reach.bind(parse.__code__, [('ValueError', 3, (3, 23, 3, len(source.splitlines()[2])))])
        with reach.test('example'):
            assert parse('x').bit_length() == 16000
    assert not reach.issues
    assert reach.hits == ({('ValueError', 3): {'example'}} if hasattr(sys, 'monitoring') else {})


def test_lru_cache_wrapped_function_observed_only_on_real_calls(tmp_path):
    from functools import lru_cache

    _, index, _, app = make_case(tmp_path)
    app.accept = lru_cache(maxsize=8)(app.accept)
    with Capture(tmp_path, index, 'cached') as capture:
        assert app.accept(True) is True
        assert app.accept(True) is True
        assert app.accept(False) is False
    assert not capture.issues
    assert app.accept.cache_info().hits == 1
    assert app.accept.cache_info().misses == 2
    assert [(event.phase, event.result) for event in capture.events] == [
        ('call', None), ('return', True), ('call', None), ('return', False)]
