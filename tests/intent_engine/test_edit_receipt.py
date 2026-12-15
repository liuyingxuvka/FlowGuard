"""An edited function can have no observed test entry without being a comparison target."""
from tests.intent_engine._cli_fixture import report_slot
import sys
from threading import Thread

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from flowguard.intent.runtime import HandlerReach, Runtime, _HUB, _PRIVATE
from tests._pure_helpers import write
from tests.intent_engine._cli_fixture import block, last, main
from tests.intent_engine.test_observed_test_coverage import project
from tests.intent_engine.test_session_finish import _pytest


def test_selected_edits_are_listed_only_in_the_current_run_details(tmp_path):
    before = 'def called(): return 1\ndef missed(): return 1\ndef untouched(): return 1\n'
    project(tmp_path, {
        'calc.py': before,
        'test_calc.py': '''from calc import called, missed
def test_called(): assert called() == 2
def test_missed(): assert missed() == 2
''',
    })
    write(tmp_path, 'calc.py', before.replace('return 1', 'return 2', 2))
    result = _pytest(tmp_path, '-k', 'test_called')
    assert result.returncode == 0 and '1 passed, 1 deselected' in result.stdout
    assert len(block(result)) == 1
    detail = last(tmp_path)
    if sys.version_info >= (3, 12):
        assert '1 edited function ran in no test of this run\n    calc.py:2 missed' in detail
        assert 'calc.py:1 called' not in detail and 'calc.py:3 untouched' not in detail
    else:
        assert 'edited functions: not counted (requires Python 3.12 or newer)' in detail
        assert 'ran in no test of this run' not in detail
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout
    assert len(block(result)) == 1
    full = report_slot(load_config(tmp_path))
    assert not full.get('function_tests') and not full['compared']
    if sys.version_info >= (3, 12):
        assert not full.get('untested_edits')


def test_check_counts_direct_edits_not_constant_readers_or_tests(tmp_path, capsys):
    original = '''LIMIT = 1
def read_limit(): return LIMIT
class Fees:
    @staticmethod
    def called(): return 1
    @staticmethod
    def missed(): return 1
'''
    project(tmp_path, {'fees.py': original, 'test_fees.py': 'def test_plain(): pass\n'})
    write(tmp_path, 'fees.py', original.replace('1', '2'))
    write(tmp_path, 'test_fees.py', 'def test_lazy():\n    from fees import Fees\n    assert Fees.called() == 2\n')
    assert main(['check', '--all'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    assert 'edited function' not in output and 'Fees.missed' not in output
    saved = report_slot(load_config(tmp_path))
    assert saved['run'] == 'check'
    expected = ({'missed': ['fees.py:7 Fees.missed']} if hasattr(sys, 'monitoring')
                else {'unavailable': 'requires Python 3.12 or newer'})
    assert saved['untested_edits'] == expected
    assert main(['check', '--static', '--all'], cwd=tmp_path) == 0
    static = report_slot(load_config(tmp_path), cache.STATIC)
    assert static['run'] == 'check --static' and 'untested_edits' not in static
    assert report_slot(load_config(tmp_path)) == saved


def test_no_claim_about_a_file_replaced_during_tests(tmp_path):
    project(tmp_path, {
        'fees.py': 'def fee(): return 1\n',
        'test_fees.py': '''from pathlib import Path
def test_write():
    Path(__file__).with_name('fees.py').write_text('def fee(): return 3')
''',
    })
    write(tmp_path, 'fees.py', 'def fee(): return 2\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout
    detail = last(tmp_path)
    assert 'ran in no test' not in detail and 'edited functions: not counted' in detail
    if hasattr(sys, 'monitoring'):
        assert 'fees.py changed during the run' in detail


def test_bypassing_the_import_observer_does_not_prove_a_test_missed_the_edit(tmp_path):
    project(tmp_path, {
        'fees.py': 'def fee(): return 1\n',
        'test_fees.py': """import fees
import importlib.util
import sys

def test_copy():
    spec = importlib.util.spec_from_file_location('alias', 'fees.py')
    copy = importlib.util.module_from_spec(spec)
    sys.modules['alias'] = copy
    spec.loader.exec_module(copy)
    assert copy.fee() == 2
""",
    })
    write(tmp_path, 'fees.py', 'def fee(): return 2\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout
    detail = last(tmp_path)
    assert 'ran in no test' not in detail and 'edited functions: not counted' in detail
    assert 'edited function' not in result.stdout


def test_empty_selection_cannot_establish_missed_entries(tmp_path):
    project(tmp_path, {'fees.py': 'def fee(): return 1\n', 'test_fees.py': 'def test_plain(): pass\n'})
    write(tmp_path, 'fees.py', 'def fee(): return 2\n')
    result = _pytest(tmp_path, '-k', 'test_missing')
    assert result.returncode == 5
    assert 'ran in no test' not in last(tmp_path)


def test_only_ordinary_local_entries_count_without_collecting_arguments_or_results(tmp_path, monkeypatch):
    def target(value):
        return value

    def unrelated():
        return target(None)

    def bind(label):
        code = target.__code__
        site = code.co_qualname.replace('.<locals>.', '.'), code.co_firstlineno
        reach.bind_entries(code, code.co_filename, 'example.py', {site: label})

    runtime = Runtime(tmp_path, previous={})
    mon = getattr(sys, 'monitoring', None)
    with HandlerReach(runtime) as reach:
        bind('site')
        if mon is None:
            assert not reach.active and not reach.entries and not reach.seen
            return
        tool = _HUB.tool
        assert mon.get_local_events(tool, target.__code__) == mon.events.PY_START
        assert mon.get_local_events(tool, unrelated.__code__) == 0
        assert mon.get_events(tool) & (mon.events.PY_START | mon.events.PY_RESUME) == 0
        assert unrelated() is None
        with reach.test('example'):
            token = _PRIVATE.set(True)
            try:
                target(None)
            finally:
                _PRIVATE.reset(token)
            assert not reach.seen
            marker = object()
            assert target(marker) is marker
            assert reach.seen == {'site'} and not reach.events and not reach.frames
    assert not reach.entries and not reach.issues and not reach.edit_error
    if mon.get_tool(tool) is not None:
        assert mon.get_local_events(tool, target.__code__) == 0

    with HandlerReach(runtime) as reach, reach.test('other'):
        bind('worker')
        worker = Thread(target=unrelated)
        worker.start()
        worker.join()
    assert not reach.seen and 'cannot attribute worker' in reach.edit_error

    with HandlerReach(runtime) as reach, reach.test('missing callback'):
        bind('site')
        mon.register_callback(_HUB.tool, mon.events.PY_START, None)
        assert target(42) == 42
    assert 'entry observation callback' in reach.edit_error and not reach.seen

    original = mon.set_local_events

    def refused(tool, code, events):
        if code is target.__code__ and events & mon.events.PY_START:
            raise RuntimeError('entry refused')
        original(tool, code, events)

    monkeypatch.setattr(mon, 'set_local_events', refused)
    with HandlerReach(runtime) as reach, reach.test('refusal'):
        bind('site')
        assert target(42) == 42
    assert not reach.seen and 'entry refused' in reach.edit_error


def test_combined_check_cannot_claim_an_edit_that_ran_in_another_batch_was_missed():
    left = {'missed': ['a', 'b']}
    right = {'missed': ['b', 'c']}
    failed = {'unavailable': 'entry refused'}
    assert signals.untested_edits([left, right]) == {'missed': ['b']}
    assert signals.untested_edits([left, None]) is None
    assert signals.untested_edits([None, failed]) == failed
    assert signals.untested_edits([]) is None


def test_runpy_nested_and_property_entries_have_independent_identities(tmp_path):
    before = '''def outer():
    def untouched(): return 1
    def inner(): return 2
    return 1

class Ticket:
    @property
    def level(self): return 2
    @level.setter
    def level(self, value): self.saved = value

if True:
    def other(): return 2
'''
    project(tmp_path, {
        'fees.py': before,
        'test_fees.py': """import fees
import runpy

def test_copy():
    copy = runpy.run_module('fees')
    assert copy['outer']() == 1
    ticket = fees.Ticket()
    ticket.level = 3
    assert ticket.saved == 3
""",
    })
    write(tmp_path, 'fees.py', before.replace('return 2', 'return 3'))
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout
    summary = report_slot(load_config(tmp_path))['untested_edits']
    if hasattr(sys, 'monitoring'):
        assert summary == {'missed': ['fees.py:3 outer.inner', 'fees.py:8 Ticket.level', 'fees.py:13 other']}
    else:
        assert summary == {'unavailable': 'requires Python 3.12 or newer'}


def test_a_project_audit_hook_cannot_turn_optional_observation_into_test_failure(tmp_path):
    before = '''import sys
def called(): return 1
def unrelated(): return 3
def watch(event, args):
    if event == "object.__getattr__" and args[1] == "__code__":
        if args[0] is unrelated:
            raise RuntimeError("unrelated function inspected")
        if args[0] is called:
            raise RuntimeError("entry access refused")
sys.addaudithook(watch)
'''
    project(tmp_path, {'fees.py': before, 'test_fees.py': '''from fees import called
def test_example(): assert called() == 2
'''})
    write(tmp_path, 'fees.py', before.replace('return 1', 'return 2'))
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout
    assert 'entry access refused' not in result.stdout
    if hasattr(sys, 'monitoring'):
        assert 'entry access refused' in last(tmp_path)


def test_a_newline_only_rewrite_does_not_invalidate_edit_evidence(tmp_path):
    """The plan, the imported file and the end-of-run file can have different line endings."""
    project(tmp_path, {
        'fees.py': 'def fee(): return 1\ndef spare(): return 1\n',
        'test_fees.py': r'''from pathlib import Path
def test_fee():
    path = Path('fees.py')
    source = path.read_bytes().replace(b'\r\n', b'\n')
    path.write_bytes(source.replace(b'\n', b'\r\n'))
    import fees
    assert fees.fee() == 2
''',
    })
    (tmp_path / 'fees.py').write_bytes(b'def fee(): return 2\ndef spare(): return 2\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout
    detail = report_slot(load_config(tmp_path))['untested_edits']
    if hasattr(sys, 'monitoring'):
        assert detail == {'missed': ['fees.py:2 spare']}, detail
    else:
        assert detail == {'unavailable': 'requires Python 3.12 or newer'}
