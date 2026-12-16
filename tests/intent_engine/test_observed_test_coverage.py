"""Last-run diagnostics distinguish observed calls from untested edits.

Only agreements are compared or named in the block. In the last-run detail a separate receipt
lists missed entries of ordinary edited functions, never their arguments, results or callers.
"""
from tests.intent_engine._cli_fixture import report_slot
import re
import sys
import time

import pytest

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from tests._pure_helpers import git, write
from tests.intent_engine._cli_fixture import block, last, main
from tests.intent_engine.test_session_finish import _pytest


def project(root, files):
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n')
    write(root, '.gitignore', '.flowguard/cache/\n__pycache__/\n')
    for name, text in files.items():
        write(root, name, text)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'previous project')


def test_uncalled_changes_are_reported_for_the_selected_tests(tmp_path):
    """`-k test_live` selects no test of the edited agreement HALF: the not-checked line names it, once, with its
    place; `live` (called) and `uncalled` (not selected) are no agreements and stay out of the block. The full selection
    reaches HALF and compares it, and the line is gone."""
    project(tmp_path, {
        'calc.py': 'def live(x): return x + 1\ndef uncalled(x): return x * 2\n# flowguard: same HALF\ndef half(x): return x // 2\n',
        'tests/test_calc.py': '''\
from calc import half, live, uncalled

def test_live():
    assert live(2) == 4

def test_other():
    assert uncalled(2) == 6
    assert half(4) == 1
''',
    })
    write(tmp_path, 'calc.py', 'def live(x): return x + 2\ndef uncalled(x): return x * 3\n# flowguard: same HALF\n'
                               'def half(x): return x // 4\n')
    result = _pytest(tmp_path, '-k', 'test_live')
    assert result.returncode == 0 and '1 passed, 1 deselected' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['not checked in this run: HALF (calc.py:4) not reached by the selected tests '
                                 '-> run or add a test that calls it'], result.stdout
    saved = last(tmp_path)
    assert 'not checked in this run: HALF (calc.py:4) not reached by the selected tests' in saved
    body = '\n'.join(text for text in saved.splitlines() if '-k test_live' not in text)    # the run's own command
    if hasattr(sys, 'monitoring'):
        detail = '1 edited function ran in no test of this run\n    calc.py:2 uncalled'
        assert body.count(detail) == 1
        body = body.replace(detail, '')
    for absent in (r'\blive\b', r'\buncalled\b', 'ran in 0 tests', 'ran in no test', 'not compared'):
        assert not re.search(absent, body), (absent, saved)
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['changed: half (calc.py:4): (x=4) was 2, now 1; 1/1 inputs differ -> if you meant it, say so']
    saved = report_slot(load_config(tmp_path))
    assert saved['function_tests'] == {'calc:half': ['tests/test_calc.py::test_other']}, saved


def test_real_pytest_separates_changed_coverage_from_unverified_agreement_and_unobserved_code(tmp_path):
    """The edited functions without a flowguard comment (awaited, only_created, opaque_result, opaque_argument,
    buffered, native_binding, orphan_edit, unloaded.unseen) are never compared. Only missed entries appear in the detail.
    Their marked twins keep their reasons: AWAITED (async) and OPAQUE (a non-JSON argument) are not compared, the FEE
    copies are unverified, and ORPHAN, which no test calls, is the one agreement not reached by any test."""
    source = '''\
class Opaque:
    def __init__(self, value):
        self.value = value

async def awaited(value):
    return value + 1

async def only_created():
    return 1

def opaque_result(value):
    return Opaque(value + 1)

def opaque_argument(handle):
    return handle.value + 1

def buffered(value):
    return bytes([value + 1])

def native_binding(value):
    with open(__file__, encoding='utf-8') as source:
        return value + 1 if source.readline() else 0

# flowguard: same FEE ref
def reference(value):
    return value + 1

# flowguard: same FEE
def preview(value):
    return value + 1

def orphan_edit(value):
    return value + 1

# flowguard: same AWAITED
async def marked_awaited(value):
    return value + 1

# flowguard: same OPAQUE
def marked_opaque(handle):
    return handle.value + 1

# flowguard: same ORPHAN
def marked_orphan(value):
    return value + 1
'''
    project(tmp_path, {
        'policy.py': source,
        'unloaded.py': 'def unseen(): return 1\n',
        'tests/test_policy.py': '''\
import asyncio
import policy

def test_native():
    assert asyncio.run(policy.awaited(2)) == 4
    assert policy.opaque_result(2).value == 4
    assert policy.opaque_argument(policy.Opaque(2)) == 4
    assert policy.buffered(2) == bytes([4])
    assert policy.native_binding(2) == 4
    policy.only_created().close()
    assert asyncio.run(policy.marked_awaited(2)) == 4
    assert policy.marked_opaque(policy.Opaque(2)) == 4

def test_repeat():
    assert asyncio.run(policy.awaited(2)) == 4
    assert policy.opaque_result(2).value == 4
''',
    })
    write(tmp_path, 'policy.py', source.replace('+ 1', '+ 2').replace('return 1\n', 'return 2\n'))
    write(tmp_path, 'unloaded.py', 'def unseen(): return 2\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    activity, = [line for line in result.stdout.splitlines() if line.startswith('not compared: ')]
    sections = activity.split(' | ')
    review, = [section for section in sections if section.endswith('(unverified agreements or checks)')]
    assert 'FEE' in review and 'policy.py:' in review
    assert sections.index(review) == 0 and 'is async' in activity and 'Opaque is not JSON data' in activity, activity
    assert signals._width(activity, ('policy.py',)) <= signals.WIDTH, activity
    unreached = [line for line in result.stdout.splitlines() if line.startswith('not checked in this run: ')]
    assert unreached == ['not checked in this run: ORPHAN (policy.py:44) not reached by any test '
                         '-> run or add a test that calls it'], result.stdout
    ordinary = ('awaited', 'only_created', 'opaque_result', 'opaque_argument', 'buffered', 'native_binding',
                'orphan_edit', 'unseen')
    saved = report_slot(load_config(tmp_path))
    named = {line['function'] for line in saved['lines'] if line['function']}
    assert named == {'policy:marked_awaited', 'policy:marked_opaque', 'policy:marked_orphan'}, saved['lines']
    assert set(saved['function_tests']) == {'policy:marked_opaque'}, saved['function_tests']
    shown = last(tmp_path)
    assert 'ran in 0 tests' not in shown and 'ran in project tests' not in shown, shown
    missed = ['policy.py:8 only_created', 'policy.py:32 orphan_edit'] if hasattr(sys, 'monitoring') else []
    if missed:
        assert saved['untested_edits'] == {'missed': missed, 'unobserved': ['unloaded.py']}
        assert '2 edited functions ran in no test of this run' in shown
        assert 'not counted in unloaded.py' in shown
    for symbol in ordinary:
        count = sum(label.endswith(' ' + symbol) for label in missed)
        assert len(re.findall(rf'\b{symbol}\b', shown)) == count, (symbol, shown)
    refused = {line['function']: signals.not_compared_details(line['detail']) for line in saved['lines']
               if line['kind'] == 'not compared' and line['function']}
    assert refused['policy:marked_awaited'] == ('unknown', None, ('is async; its calls are not recorded',)), refused
    assert refused['policy:marked_opaque'] == ('unknown', None, ('argument handle: Opaque is not JSON data',)), refused


def test_comparison_sample_cap_is_not_exact_ordinary_test_coverage(tmp_path):
    """CALL's hook comes off after twenty distinct inputs, so test_after_sample_cap's call is not recorded: the
    agreement keeps its real reason (a bytes result is no JSON data) and is never said to be reached by no test."""
    project(tmp_path, {
        'policy.py': '# flowguard: same CALL\ndef call(value): return bytes([value])\n',
        'tests/test_policy.py': '''\
from policy import call

def test_first():
    for value in range(20):
        assert call(value) == bytes([value + 1])

def test_after_sample_cap():
    assert call(20) == bytes([21])
''',
    })
    write(tmp_path, 'policy.py', '# flowguard: same CALL\ndef call(value): return bytes([value + 1])\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert 'ran in project tests' not in result.stdout and 'ran in 0 tests' not in result.stdout
    assert 'not reached by any test' not in result.stdout and 'not checked in this run' not in result.stdout, result.stdout
    saved = report_slot(load_config(tmp_path))
    line, = [line for line in saved['lines'] if line['function'] == 'policy:call']
    assert line['kind'] == 'not compared' and signals.not_compared_details(line['detail'])[:2] == ('unknown', None), line
    assert 'tests/test_policy.py::test_first' in saved['function_tests']['policy:call'], saved['function_tests']


def test_calling_a_rebound_function_does_not_cover_the_original_edit(tmp_path):
    """`original = replacement` rebinds the edited function's name and the test calls only the replacement. The
    ordinary `original` has no identifiable code left: the receipt must withhold a count. The marked variant ORIGINAL keeps 6.3.0's line
    (its hook sits on the replacement the name now holds, whose bytes result is refused) and is never claimed reached by
    no test."""
    original = 'def original(value): return bytes([value])\n'
    alias = 'def replacement(value): return bytes([value + 2])\noriginal = replacement\n'
    tests = {'tests/test_policy.py': 'from policy import replacement\n'
                                     'def test_actual(): assert replacement(2) == bytes([4])\n'}
    plain, marked = tmp_path / 'plain', tmp_path / 'marked'
    project(plain, {'policy.py': original + alias, **tests})
    write(plain, 'policy.py', original.replace('[value]', '[value + 1]') + alias)
    result = _pytest(plain)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == [], result.stdout
    saved = report_slot(load_config(plain))
    assert saved['lines'] == [] and saved.get('function_tests', {}) == {}, saved
    if hasattr(sys, 'monitoring'):
        assert 'edited functions: not counted (cannot identify edited functions in policy.py)' in last(plain)
    for absent in ('original', 'ran in', 'not reached by any test', 'not compared'):
        assert absent not in last(plain), (absent, last(plain))

    project(marked, {'policy.py': '# flowguard: same ORIGINAL\n' + original + alias, **tests})
    write(marked, 'policy.py', '# flowguard: same ORIGINAL\n' + original.replace('[value]', '[value + 1]') + alias)
    result = _pytest(marked)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['not compared: original (policy.py:2) (result: bytes is not JSON data) -> not a failure'], \
        result.stdout
    assert 'not reached by any test' not in result.stdout and 'ran in project tests' not in result.stdout
    saved = report_slot(load_config(marked))
    line, = saved['lines']
    assert (line['kind'], line['function']) == ('not compared', 'policy:original'), line
    assert signals.not_compared_details(line['detail']) == ('unknown', None, ('result: bytes is not JSON data',))


@pytest.mark.parametrize('edit', ('declaration', 'binding'))
def test_real_rule_grey_is_reviewed_when_touched_and_kept_when_untouched(tmp_path, edit):
    original = 'from config import DAYS\n# flowguard: same LIMIT\ndef limit(days): return days <= DAYS\n'
    project(tmp_path, {
        'config.py': 'DAYS = 3\n',
        'policy.py': original,
        'tests/test_plain.py': 'def test_plain(): assert 1 + 1 == 2\n',
        'tests/test_flowguard_intent.py': 'def test_flowguard_intent(request):\n'
                                          '    from flowguard.intent.plugin import sentinel\n'
                                          '    sentinel(request.config)\n',
        'tests/intent/limit.py': '''\
from flowguard.intent import rule, row

@rule('LIMIT_RULE', decides='limit', fields={'days': int}, anchor='LIMIT', source='assumed: a sample threshold')
def LIMIT_RULE(days):
    return days <= 3

LIMIT_RULE.rows(row(days=4, expect=False, why='the next day is refused'))
''',
    })

    def run(*options):
        result = _pytest(tmp_path, *options)
        assert result.returncode == 0, result.stdout + result.stderr
        return [line for line in result.stdout.splitlines()
                if '(unverified agreements or checks)' in line and 'LIMIT_RULE' in line]

    assert not run()
    saved = last(tmp_path)
    assert 'not compared: LIMIT_RULE[rules]' in saved and 'confirm against actual owner words' in saved, saved
    assert not run('-k', 'LIMIT_RULE')
    if edit == 'declaration':
        write(tmp_path, 'policy.py', original.replace('<= DAYS', '< DAYS + 1'))
    else:
        write(tmp_path, 'config.py', 'DAYS = 4\n')
    touched, = run('-k', 'LIMIT_RULE')
    assert 'limit.py:' in touched


def test_full_last_run_lists_tests_where_a_refused_method_ran(tmp_path, capsys):
    original = '''\
class Store:
    # flowguard: same ACTIVE
    def active(self):
        return 2
'''
    project(tmp_path, {
        'jobs.py': original,
        'tests/test_jobs.py': 'from jobs import Store\ndef test_jobs(): assert Store().active() == 3\n',
    })
    write(tmp_path, 'jobs.py', original.replace('return 2', 'return 3'))
    result = _pytest(tmp_path)
    assert result.returncode == 0
    assert 'test_jobs.py::test_jobs' not in last(tmp_path)
    assert main(['show', '--last', '--full'], cwd=tmp_path) == 0
    full = capsys.readouterr().out
    assert 'ran in 1 test: tests/test_jobs.py::test_jobs' in full
    assert 'FlowGuard did not read its assertions' in full
    assert main(['show', 'jobs.py:Store.active', '--full'], cwd=tmp_path) == 0
    place = capsys.readouterr().out
    assert 'saved gap (pytest' in place and 'at jobs.py:3' in place, place
    assert 'ran in 1 test: tests/test_jobs.py::test_jobs' in place and 'did not read its assertions' in place


def test_only_asking_for_a_copy_group_explains_which_boundaries_to_supply(tmp_path, capsys):
    project(tmp_path, {
        'names.py': '# flowguard: same LABEL ref\ndef label(data): return len(data["tag"]) <= 8\n'
                    '# flowguard: same LABEL\ndef other(data): return len(data["tag"]) <= 8\n'
                    '# flowguard: same SOLO\ndef solo(text): return text\n'
                    '# flowguard: same CROSS\ndef read(n): return n\n'
                    '# flowguard: same EXT\ndef keep(n): return n\n',
        'other.PY': '# flowguard: same EXT\ndef peer(n): return n\n',
        'tests/test_names.py': '# flowguard: same SOLO\ndef sample(text): return text\n',
        'edges.py': '# flowguard: same SIZE ref\ndef apply(n: int) -> bool: return n < 8\n'
                    '# flowguard: same SIZE\ndef peer(n: int) -> bool: return n < 8\n',
        'tests/intent/size.py': 'from flowguard.intent import rule\n'
                                '@rule("SIZE", decides="fits", fields={"n": int}, anchor="SIZE", source="assumed: test")\n'
                                'def SIZE(n): return n < 8\n'
                                '@rule("FITS", decides="capacity", fields={"n": int}, anchor="SIZE", source="assumed: test")\n'
                                'def FITS(n): return n < 8\n',
        'client/app.ts': '// flowguard: same VIEW ref\nexport function view(s: string) { return s.length < 8; }\n'
                         '// flowguard: same CROSS\nexport function read(n: number) { return n; }\n',
        'export/app.js': '// flowguard: same VIEW\nexport function copy(s) { return s.length < 8; }\n',
    })
    for name in ('LABEL', 'VIEW', 'SIZE', 'FITS', 'SOLO', 'CROSS', 'EXT', 'names.py:label'):
        assert main(['show', name], cwd=tmp_path) == 0
        output = capsys.readouterr().out
        notice = 'comparison does not vary string lengths or nested numbers'
        if name in ('SIZE', 'FITS'):
            assert f'RULE {name}:' in output and f'same SIZE: {notice}' in output, output
        if name in ('LABEL', 'VIEW', 'SIZE', 'FITS'):
            assert output.count(notice) == 1 and 'below, at and above' in output, output
            line, = [row for row in output.splitlines() if notice in row]
            group = 'SIZE' if name == 'FITS' else name
            assert line.startswith(f'Input limits for same {group}: '), line
        else:
            assert notice not in output, output


def test_show_same_lists_current_copy_refusals_and_clears_after_comparison(tmp_path, capsys):
    ref = '# flowguard: same LABEL ref\ndef words(text):\n    return text.strip()\n'
    copy = '# flowguard: same LABEL\ndef preview(text):\n    return text.strip()\n'
    project(tmp_path, {
        'labels.py': ref + '\n' + copy,
        'tests/test_labels.py': 'from labels import words, preview\ndef test_both():\n'
                               '    assert words(" hi ") == preview(" hi ") == "hi"\n',
    })
    edited = 'def decorate(text):\n    try:\n        return text.strip()\n    except AttributeError:\n        raise\n\n'
    write(tmp_path, 'labels.py', edited + ref + '\n' + copy.replace('text.strip()', 'decorate(text)'))
    assert _pytest(tmp_path).returncode == 0
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    assert 'copies not compared in the last run:' in output
    assert 'labels.py:' in output and 'preview' in output and 'holds a try statement' in output

    cfg = load_config(tmp_path)
    with cache.task_writer(cfg) as connection:
        cache.stamp_start(connection, cache.PARTIAL, time.time(), 'pytest', ())
    saved = last(tmp_path).splitlines()
    receipts = [line for line in saved if 'did not report' in line or 'last run:' in line]
    assert not any('comparison does not vary string lengths or nested numbers' in line for line in saved)
    assert len(receipts) == 2 and 'did not report' in receipts[0], saved
    assert 'last run: pytest at ' in receipts[1]
    assert any('holds a try statement' in line for line in saved)
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert capsys.readouterr().out == output

    write(tmp_path, 'labels.py', ref + '\n' + copy.replace('text.strip()', 'text.strip(" ")'))
    assert _pytest(tmp_path, '-k', 'test_both').returncode == 0
    saved = last(tmp_path)
    assert 'last run: partial pytest at ' in saved and 'did not report' not in saved
    assert 'holds a try statement' in saved
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert 'copies not compared in the last run:' not in capsys.readouterr().out

    assert _pytest(tmp_path).returncode == 0
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert 'copies not compared in the last run:' not in capsys.readouterr().out


def test_registered_d2_d3_d4_only_an_agreement_is_compared_or_named_in_the_block(tmp_path):
    """Pre-registered D2-D4 on one fixture. D2: late_fee, which no agreement names, now answers its test's call
    differently: nothing is said. D3: GRACE, a `same` agreement, answers its test's call differently: the same changed
    line as 6.3.0. D4: unused_fee, no agreement, edited and run by no test: only in the separate receipt."""
    original = '''\
def late_fee(days):
    return max(0, days - 3)

# flowguard: same GRACE
def grace(days):
    return days <= 3

def unused_fee(days):
    return days * 2
'''
    project(tmp_path, {'fees.py': original, 'tests/test_fees.py': '''\
from fees import grace, late_fee

def test_fees():
    assert late_fee(5) in (1, 2)
    assert grace(4) in (True, False)
'''})
    write(tmp_path, 'fees.py', original.replace('days - 3', 'days - 4').replace('days <= 3', 'days <= 4')
          .replace('days * 2', 'days * 3'))
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['changed: grace (fees.py:5): (days=4) was False, now True; 1/1 inputs differ '
                                 '-> if you meant it, say so'], result.stdout
    shown = last(tmp_path)
    if hasattr(sys, 'monitoring'):
        detail = '1 edited function ran in no test of this run\n    fees.py:8 unused_fee'
        assert shown.count(detail) == 1
        shown = shown.replace(detail, '')
    for absent in ('late_fee', 'unused_fee', 'ran in 0 tests', 'not reached by any test', 'not compared'):
        assert absent not in shown, (absent, shown)
    saved = report_slot(load_config(tmp_path))
    assert saved['function_tests'] == {'fees:grace': ['tests/test_fees.py::test_fees']}, saved
    assert saved['timing']['changed'] == 1 and saved['timing']['files'] == 1, saved['timing']


def test_an_edited_agreement_no_test_reaches_is_named_once_as_not_checked(tmp_path, capsys):
    """GRACE is the only agreement and this change edits it; the test imports its module (its hook is in place) but
    calls only late_fee. The block names GRACE with its place in the not-checked line, never `ran in 0 tests`; check,
    which reads the pytest batch's delivery, says the same. A test that calls it clears the line."""
    original = '''\
def late_fee(days):
    return max(0, days - 3)

# flowguard: same GRACE
def grace(days):
    return days <= 3
'''
    test = 'from fees import late_fee\n\ndef test_late_fee():\n    assert late_fee(5) in (1, 2)\n'
    project(tmp_path, {'fees.py': original, 'tests/test_fees.py': test})
    write(tmp_path, 'fees.py', original.replace('days - 3', 'days - 4').replace('days <= 3', 'days <= 4'))
    line = 'not checked in this run: GRACE (fees.py:5) not reached by any test -> run or add a test that calls it'
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == [line], result.stdout
    assert 'ran in 0 tests' not in result.stdout and 'not compared' not in result.stdout
    shown = last(tmp_path).splitlines()
    at = shown.index(line)
    assert shown[at + 1:at + 3] == ['    at fees.py:5', '    finding same:GRACE'], shown
    saved = report_slot(load_config(tmp_path))
    unchecked, = [line for line in saved['lines'] if line['kind'] == signals.NOT_CHECKED]
    assert (unchecked['name'], unchecked['function'], unchecked['places']) == ('same:GRACE', 'fees:grace', ['fees.py:5'])
    assert main(['check', '--all'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == line, output
    # check's receipt counts what its pytest batch observed: GRACE, not late_fee, which this change also edits
    timing = report_slot(load_config(tmp_path))['timing']
    assert (timing['changed'], timing['files'], timing['counted']) == (1, 1, 'agreements'), timing
    write(tmp_path, 'tests/test_fees.py', test.replace('import late_fee', 'import grace, late_fee')
          + '\ndef test_grace():\n    assert grace(4) in (True, False)\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['changed: grace (fees.py:5): (days=4) was False, now True; 1/1 inputs differ '
                                 '-> if you meant it, say so'], result.stdout


def test_an_edited_event_is_no_changed_agreement_function_in_the_run_s_size(tmp_path, capsys):
    """Review of 7.0 (U5): STEP is an event, no agreement; this change edits it and a test calls it. A run's size counts
    the changed agreement functions it observed: none, in the pytest receipt and in check's, which its pytest batch
    gives (`SignalReports.changed_points`)."""
    event = '# flowguard: event STEP(x: int)\ndef step(x):\n    return x + 1\n'
    project(tmp_path, {'steps.py': event,
                       'tests/test_steps.py': 'from steps import step\n\ndef test_step():\n    assert step(1) in (2, 3)\n'})
    write(tmp_path, 'steps.py', event.replace('x + 1', 'x + 2'))
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    timing = report_slot(load_config(tmp_path))['timing']
    assert (timing['changed'], timing['files'], timing['counted']) == (0, 0, 'agreements'), timing
    assert ' for 0 changed agreement functions in 0 files ' in last(tmp_path), last(tmp_path)
    assert main(['check', '--all'], cwd=tmp_path) == 0
    capsys.readouterr()
    timing = report_slot(load_config(tmp_path))['timing']
    assert (timing['changed'], timing['files'], timing['counted']) == (0, 0, 'agreements'), timing


def test_an_edited_agreement_whose_module_no_test_imports_is_not_reached_once_every_selected_test_ran(tmp_path):
    """Review of 7.0 (U5): no selected test imports fees.py, whose GRACE this change edits. Once every selected test
    ran, that run is the evidence that no test reached it: the one not-checked line, as for a module a test imported,
    not counted. A run that ended before its selected tests had all run (-x after a failure) is no such evidence:
    GRACE stays not compared, its calls not observable, and the first line says the run ended early."""
    original = '# flowguard: same GRACE\ndef late_fee(days):\n    return max(0, days - 3) * 2\n'
    project(tmp_path, {'fees.py': original, 'other.py': 'def other(x):\n    return x\n',
                       'tests/test_other.py': 'from other import other\n\ndef test_other():\n    assert other(1) == 1\n'})
    write(tmp_path, 'fees.py', original.replace('* 2', '* 3'))
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    first, *rest = block(result)
    assert re.search(r'\): 0 red; [0-9.]+ s$', first) and rest == [
        'not checked in this run: GRACE (fees.py:2) not reached by any test -> run or add a test that calls it'], result.stdout
    write(tmp_path, 'tests/test_other.py', 'from other import other\n\ndef test_a():\n    assert other(1) == 2\n\n'
                                           'def test_b():\n    import fees\n    assert fees.late_fee(5) > 0\n')
    result = _pytest(tmp_path, '-x')
    assert result.returncode == 1 and '1 failed' in result.stdout, result.stdout + result.stderr
    first, *rest = block(result)
    assert ': 0 red, 1 not compared; run ended early (exit 1): 1 of 2 selected tests ran, the rest not checked;' in first, first
    assert rest == ['tests: 1 of 2 selected ran, 1 failed; 1 selected test did not run -> run the full suite before reporting the tests as passed',
                    'not compared: late_fee (fees.py:2) (its calls were not observable in this run) -> not a failure'], \
        result.stdout


LIMIT_RULE_FILES = {
    'pyproject.toml': '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n\n'
                      '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
    'policy.txt': 'More than three.\n',
    'tests/intent/limit.py': '''\
from flowguard.intent import rule


@rule('OVER_LIMIT', decides='more than three', fields={'x': int}, anchor='LIMIT',
      source='doc policy.txt "More than three."')
def OVER_LIMIT(x):
    return x > 3
'''}


@pytest.mark.parametrize('home, edit, files, said', [
    ('def other(x):\n    return x\n\n# flowguard: same GRACE\ndef grace(days):\n    return days <= 3\n',
     ('days <= 3', 'days <= 4'), {}, ['grace (home.py:5)']),
    ('def other(x: int) -> int:\n    return x\n\n\n# flowguard: same LIMIT\ndef over(x: int) -> bool:\n    return x > 3\n',
     ('x > 3', '3 < x'), LIMIT_RULE_FILES,
     ['over (home.py:6)', 'not checked in this run: rule OVER_LIMIT (home.py:6) '
                          '-> the project tests with the FlowGuard plugin compare them'])], ids=['same mark', 'rule home'])
def test_an_edited_agreement_whose_calling_test_never_ran_stays_not_compared(tmp_path, home, edit, files, said):
    """Review of 7.0 (U5): both tests import home.py at their top, so the edited agreement's hook is in place; test_a
    fails and -x ends the run before test_b, the one test that calls it. That run is no evidence that no test reaches
    it: a same mark (GRACE) and a rule's home (LIMIT, the home of OVER_LIMIT) stay counted not compared, their calls
    not observable in this run, never `not reached by any test`; the rule's own line says it was not checked in this
    run, as where no test imported the home's module. The run that reaches test_b compares it."""
    test = ('from home import *\n\ndef test_a():\n    assert other(1) == 2\n\n'
            f'def test_b():\n    assert {"grace(2)" if "grace" in home else "over(5)"} is True\n')
    project(tmp_path, {**files, 'home.py': home, 'tests/test_home.py': test})
    write(tmp_path, 'home.py', home.replace(*edit))
    result = _pytest(tmp_path, '-x')
    assert result.returncode == 1 and '1 failed' in result.stdout and not re.search(r'\d+ passed', result.stdout), \
        result.stdout + result.stderr
    first, *rest = block(result)
    assert ': 0 red, 1 not compared; run ended early (exit 1): 1 of 2 selected tests ran, the rest not checked;' in first, first
    assert rest == ['tests: 1 of 2 selected ran, 1 failed; 1 selected test did not run -> run the full suite before reporting the tests as passed',
                    f'not compared: {said[0]} (its calls were not observable in this run) -> not a failure', *said[1:]], \
        result.stdout
    assert 'not reached by any test' not in result.stdout and 'not reached by any test' not in last(tmp_path), \
        last(tmp_path)
    saved = report_slot(load_config(tmp_path), cache.PARTIAL)     # the run ended early
    line, *_ = [line for line in saved['lines'] if line['function'] == 'home:' + said[0].partition(' ')[0]]
    assert (line['kind'], line['detail']) == ('not compared', ['its calls were not observable in this run']), line
    result = _pytest(tmp_path)        # the rule's intent items pass beside test_b
    assert result.returncode == 1 and '1 failed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['tests: 2 of 2 selected ran, 1 failed'], result.stdout


def test_an_agreement_a_test_also_loads_by_path_is_not_said_to_be_unreached(tmp_path):
    """Review of 7.0 (U5): test_a imports app.py and never calls GRACE; test_b loads the same file by path (the Python
    docs' recipe: spec_from_file_location, sys.modules[name] = module, exec_module) and calls that copy's grace. A
    call through that copy is not observed, so no test of the run is shown to have left GRACE unreached: its calls
    were not observable in this run, and no not-checked line names it."""
    app = 'def other(x):\n    return x\n\n# flowguard: same GRACE\ndef grace(days):\n    return days <= 3\n'
    project(tmp_path, {
        'app.py': app,
        'tests/test_a.py': 'import app\n\ndef test_a():\n    assert app.other(1) == 1\n',
        'tests/test_b.py': '''\
import importlib.util
import pathlib
import sys

spec = importlib.util.spec_from_file_location('app_copy', pathlib.Path(__file__).parents[1] / 'app.py')
copy = importlib.util.module_from_spec(spec)
sys.modules['app_copy'] = copy
spec.loader.exec_module(copy)


def test_b():
    assert copy.grace(4) in (True, False)
'''})
    write(tmp_path, 'app.py', app.replace('days <= 3', 'days <= 4'))
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert block(result)[1:] == ['not compared: grace (app.py:5) (its calls were not observable in this run) -> not a failure'], \
        result.stdout
    assert 'not reached by any test' not in last(tmp_path), last(tmp_path)


HOME_CONFTEST = '''\
from flowguard.intent import anchors, plugin
from flowguard.intent.anchor_syntax import Anchor

_load = plugin.load


def _with_test_side_home(cfg, **options):
    # Internal route: the loader receives a resolved index whose only anchor is test-side, so rule INCREMENT's home
    # home.py:moved carries no production flowguard comment (home.py has none).
    line = next(number for number, text in enumerate(open(cfg.root / 'home.py', encoding='utf-8'), 1)
                if text.startswith('def moved'))
    index = anchors.Index((Anchor('sensor', 'TEST_SIDE', 'home.py', 'home', 'moved', line, line, source_role='test'),))
    return _load(cfg, anchor_index=index, **options)


plugin.load = _with_test_side_home
'''


def _rule_home(root, home, test):
    """A project whose rule INCREMENT (more than three) is bound to home.py:moved, which no flowguard comment names,
    and an ordinary function no agreement names; `test` is its one test file."""
    project(root, {
        'pyproject.toml': '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n\n'
                          '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
        'policy.txt': 'More than three.\n', 'conftest.py': HOME_CONFTEST, 'home.py': home,
        'ordinary.py': 'def ordinary(x: int) -> int:\n    return x + 1\n', 'tests/test_real.py': test,
        'tests/intent/increment.py': '''\
from flowguard.intent import rule


@rule('INCREMENT', decides='more than three', fields={'x': int}, anchor='TEST_SIDE',
      source='doc policy.txt "More than three."')
def INCREMENT(x):
    return x > 3
'''})
    write(root, 'ordinary.py', 'def ordinary(x: int) -> int:\n    return x + 3\n')


@pytest.mark.parametrize('home, edit, line, why', [
    ('def moved(x: int) -> bool:\n    return x > 3\n', ('x > 3', 'x > 5'), 1, 'its code changed'),
    ('LIMIT = 3\n\n\ndef moved(x: int) -> bool:\n    return x > LIMIT\n', ('LIMIT = 3', 'LIMIT = 5'), 4,
     'a constant it reads changed: LIMIT')])
def test_a_rule_home_no_flowguard_comment_names_keeps_its_6_3_lines(tmp_path, home, edit, line, why):
    """The old valid example: rule INCREMENT's home home.py:moved has no production flowguard comment. Its edit (its
    code, or a constant it reads) is still observed on the test's real call and gives 6.3.0's red and changed lines,
    with why it was compared; `ordinary`, edited and called by the same test, is no agreement and is never named.
    When no test calls the home, its not-checked line names it, by the rule."""
    test = 'from home import moved\nfrom ordinary import ordinary\n\n\ndef test_real():\n' \
           '    assert moved(5) in (True, False)\n    assert ordinary(5) in (6, 8)\n'
    _rule_home(tmp_path, home, test)
    write(tmp_path, 'home.py', home.replace(*edit))
    result = _pytest(tmp_path, 'tests/test_real.py')
    assert result.returncode == 1 and '1 passed' in result.stdout, result.stdout + result.stderr
    changed = f'changed: moved (home.py:{line}): (x=5) was True, now False; 1/1 inputs differ -> if you meant it, say so'
    assert block(result)[1:] == [
        'red: rule INCREMENT: x=5: rule True, code False at home.py:moved -> change the code so home.py:moved follows '
        'rule INCREMENT', changed], result.stdout
    shown = last(tmp_path).splitlines()
    assert shown[shown.index(changed) + 1] == f'    no flowguard comment: compared because {why}', shown
    assert not [text for text in shown if 'ordinary' in text], shown
    saved = report_slot(load_config(tmp_path), cache.PARTIAL)
    assert saved['function_tests'] == {'home:moved': ['tests/test_real.py::test_real']}, saved

    write(tmp_path, 'tests/test_real.py', test.replace('    assert moved(5) in (True, False)\n', ''))
    result = _pytest(tmp_path, 'tests/test_real.py')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    unreached = (f'not checked in this run: moved (home.py:{line}) not reached by the selected tests '
                 '-> run or add a test that calls it')
    assert block(result)[1:] == [unreached], result.stdout
    shown = last(tmp_path).splitlines()
    at = shown.index(unreached)
    assert shown[at + 1:at + 4] == ['    the home of rule INCREMENT', f'    at home.py:{line}', '    finding rule:INCREMENT'], shown


def test_an_edited_marked_rule_home_no_selected_test_reaches_is_named_once(tmp_path):
    """LIMIT is a lone `same` agreement and the home of rule OVER_LIMIT. The selected test imports its module but
    never calls it, and the rule's own intent items are not selected: one not-checked line names it by its agreement,
    with its rule in the detail; the map's coverage of the rule's home adds no second line for the same function."""
    home = 'def other(x: int) -> int:\n    return x\n\n\n# flowguard: same LIMIT\ndef over(x: int) -> bool:\n    return x > 3\n'
    project(tmp_path, {
        'pyproject.toml': '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n\n'
                          '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
        'policy.txt': 'More than three.\n', 'home.py': home,
        'tests/test_real.py': 'from home import other\n\n\ndef test_real():\n    assert other(5) == 5\n',
        'tests/intent/limit.py': '''\
from flowguard.intent import rule


@rule('OVER_LIMIT', decides='more than three', fields={'x': int}, anchor='LIMIT',
      source='doc policy.txt "More than three."')
def OVER_LIMIT(x):
    return x > 3
'''})
    write(tmp_path, 'home.py', home.replace('x > 3', '3 < x'))
    result = _pytest(tmp_path, 'tests/test_real.py')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    line = 'not checked in this run: LIMIT (home.py:6) not reached by the selected tests -> run or add a test that calls it'
    assert block(result)[1:] == [line], result.stdout
    shown = last(tmp_path).splitlines()
    at = shown.index(line)
    assert shown[at + 1:at + 4] == ['    the home of rule OVER_LIMIT', '    at home.py:6', '    finding same:LIMIT'], shown
    assert not [text for text in shown if text.startswith('not checked in this run: ') and text != line], shown
