"""Post-session comparison uses source, never a second live project call."""
import json
from pathlib import Path
import re
import sqlite3
import sys
import textwrap

import pytest

from tests.intent_engine._cli_fixture import block, last
from tests.intent_engine.test_default_runtime_signals import _git, _project, _run, _text


def _report(root):
    with sqlite3.connect(root / '.flowguard/cache/task.sqlite') as con:
        return json.loads(con.execute("SELECT v FROM meta WHERE k='runtime_observations'").fetchone()[0])['items']


def _lines(root, kind):
    """The last run's lines of one kind (`red`, `before`), as `show --last` prints them."""
    return [line for line in last(root).splitlines() if line.startswith(kind + ': ')]


def _newest(root):
    shown = last(root).splitlines()
    starts = [index for index, line in enumerate(shown) if line.startswith('FlowGuard ') and ' last run: ' in line]
    return shown[starts[0]:starts[1] if len(starts) > 1 else len(shown)]


def _check_unbound_edit(root, output, file, run, *, observed=True):
    """The helper has no agreement. Only the current run's missed-edit list may name it."""
    assert not re.search(r'\bhelper\b|edited function', _text(output)), _text(output)
    shown = _newest(root)
    assert f' last run: {run} at ' in shown[0], shown
    matches = [i for i, line in enumerate(shown) if re.search(r'\bhelper\b', line)]
    if not observed or sys.version_info < (3, 12):
        assert not matches and not any('ran in no test of this run' in line for line in shown), shown
        if observed:
            assert 'edited functions: not counted (requires Python 3.12 or newer)' in shown
        else:
            assert not any('edited functions:' in line for line in shown)
    else:
        [i] = matches
        assert shown[i - 1:i + 1] == ['In this Python process, 1 edited function ran in no test of this run',
                                      f'    {file}:10 helper']


def _show_findings(root, output, *, kinds=('red', 'before')):
    """Check terminal counts and return the complete findings from the newest saved run."""
    headline, *compact = block(output)
    counts = headline.rsplit('): ', 1)[1].partition(';')[0].split(', ')
    receipt = _newest(root)
    for kind in kinds:
        prefix = kind + ': '
        total = sum(line.startswith(prefix) and not line.startswith('before: standing backlog: ') for line in receipt)
        assert (f'{total} {kind}' in counts) == (kind == 'red' or bool(total)), (headline, receipt)
        displayed = min(total, 5) + int(total > 5) if kind == 'red' else int(any(line.startswith(prefix) for line in receipt))
        assert sum(line.startswith(prefix) for line in compact) == displayed, compact
    return [line for line in receipt if line.partition(': ')[0] in kinds]


def test_changed_uses_only_the_actual_json_input_after_tests(tmp_path):
    path = _project(tmp_path, '# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n', '''
        from policy import answer
        def test_answer():
            assert answer(2) in (3, 4)
    ''')
    path.write_text(path.read_text().replace('n + 1', 'n + 2'))
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    item = next(item for item in _report(tmp_path)['items'] if item['name'] == 'ANSWER')
    assert item['total'] == 1 and item['changed'] == [[{'n': 2}, 3, 4]], item


def test_same_copies_are_compared_without_importing_the_other_module(tmp_path):
    path = _project(tmp_path, '# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n', '''
        from policy import answer
        def test_answer():
            assert answer(2) == 3
    ''')
    other = tmp_path / 'other.py'
    other.write_text('from pathlib import Path\nPath("unwanted").write_text("imported")\n'
                     '# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n')
    _git(tmp_path, 'add', 'other.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'equal copies')
    other.write_text(other.read_text().replace('n + 1', 'n + 2'))
    result = _run(tmp_path)
    assert result.returncode == 1, _text(result)
    assert not (tmp_path / 'unwanted').exists()
    report = _report(tmp_path)
    assert any('ANSWER' in line for line in _lines(tmp_path, 'red')), report
    assert not _lines(tmp_path, 'before'), report


def test_preexisting_copy_difference_is_before_and_not_a_test_failure(tmp_path):
    path = _project(tmp_path, '# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n', '''
        from policy import answer
        def test_answer():
            assert answer(2) == 3
    ''')
    other = tmp_path / 'other.py'
    other.write_text('# flowguard: same ANSWER\ndef answer(n):\n    return n + 2\n')
    _git(tmp_path, 'add', 'other.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'existing disagreement')
    path.write_text(path.read_text() + '\n# documentation-only edit\n')
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    report = _report(tmp_path)
    assert not _lines(tmp_path, 'red') and any('ANSWER' in line for line in _lines(tmp_path, 'before')), report
    assert 'before: ' in _text(result)
    shown = last(tmp_path)
    assert '    this change touches a file in this agreement' in shown, shown
    assert '    finding same:ANSWER' in shown and 'policy.py:answer' in shown and 'other.py:answer' in shown, shown
    assert 'answer|' not in shown, shown


def test_equal_exceptions_are_not_reported_as_unchanged(tmp_path):
    path = _project(tmp_path, '# flowguard: same ANSWER\ndef answer(n):\n    raise ValueError("no result")\n', '''
        import pytest
        from policy import answer
        def test_answer():
            with pytest.raises(ValueError, match='no result'):
                answer(2)
    ''')
    path.write_text(path.read_text().replace('raise ValueError', 'n += 0\n    raise ValueError'))
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    item = next(item for item in _report(tmp_path)['items'] if item['name'] == 'ANSWER')
    assert item['status'] == 'grey' and not item['changed'] and not item['rows'], item
    assert 'same exception' in ' '.join(item['reasons'])


def test_nested_calls_keep_their_own_recorded_identity(tmp_path):
    path = _project(tmp_path, '# flowguard: same INNER\ndef inner(n):\n    return n + 1\n\n'
                              '# flowguard: same OUTER\ndef outer(n):\n    return inner(n) * 2\n', '''
        from policy import outer
        def test_outer():
            assert outer(2) in (6, 8)
    ''')
    path.write_text(path.read_text().replace('n + 1', 'n + 2').replace('inner(n) * 2', '2 * inner(n)'))
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    items = {item['name']: item for item in _report(tmp_path)['items'] if item.get('file') == 'policy.py'}
    assert items['INNER']['changed'] == [[{'n': 2}, 3, 4]], items
    assert items['OUTER']['changed'] == [[{'n': 2}, 6, 8]], items


def test_same_copies_also_try_the_numbers_their_sealed_helpers_and_constants_use(tmp_path):
    # The boundary 7 is neither a recorded call, its neighbour, nor a literal inside `standing`: it is the
    # module constant its same-file helper reads. The copies agreed at the baseline (both 3) and now
    # disagree from 4 to 7, so the union must reach 7 (design 4.5: the function's numeric constants).
    path = _project(tmp_path, 'GRACE = 3\n\ndef within(days):\n    return days <= GRACE\n\n'
                    '# flowguard: same STANDING\ndef standing(days: int) -> bool:\n    return within(days)\n\n'
                    '# flowguard: same STANDING\ndef preview(days: int) -> bool:\n    return days <= 3\n', '''
        from policy import preview, standing
        def test_copies():
            assert standing(0) and preview(0)
            assert not standing(9) and not preview(9)
    ''')
    path.write_text(path.read_text().replace('GRACE = 3', 'GRACE = 7'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1 and '1 passed' in result.stdout, text
    report = _report(tmp_path)
    red, = [line for line in _lines(tmp_path, 'red') if 'STANDING' in line]
    assert 'days=7' in red and not _lines(tmp_path, 'before'), report


def test_a_copy_that_cannot_run_sealed_does_not_hide_a_disagreement_between_the_others(tmp_path):
    path = _project(tmp_path, '# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n', '''
        from other import answer as other
        from policy import answer
        from third import answer as third
        def test_answer():
            assert answer(2) == other(2) == third(2) == 3
    ''')
    # A computed project constant is not read sealed (only a literal one is): this copy cannot run.
    (tmp_path / 'settings.py').write_text('STEP = len("x")\n')
    (tmp_path / 'other.py').write_text('from settings import STEP\n# flowguard: same ANSWER\ndef answer(n):\n    return n + STEP\n')
    (tmp_path / 'third.py').write_text('# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n')
    _git(tmp_path, 'add', 'settings.py', 'other.py', 'third.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'three copies')
    path.write_text(path.read_text().replace('n + 1', 'n + 1 if n != 3 else 0'))
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1 and '1 passed' in result.stdout, text
    report = _report(tmp_path)
    red, = [line for line in _lines(tmp_path, 'red') if 'ANSWER' in line]
    assert 'n=3' in red and '1 other copy has no result for this input' in red, red
    assert any('ANSWER: other.py:3 answer uses unavailable binding STEP' in reason
               for item in report['items'] for reason in item.get('reasons', ())), [item.get('reasons') for item in report['items']]


def _copies(tmp_path, source, test, change):
    """Two or more same-name copies in policy.py, committed, then `change` (old, new) applied once."""
    path = _project(tmp_path, source, test)
    path.write_text(path.read_text().replace(*change, 1))
    result = _run(tmp_path)
    return result, _text(result), _report(tmp_path)


def _named(lines, name):
    return [line for line in lines if name in line]


def _reasons(report):
    return [reason for item in report['items'] for reason in item.get('reasons', ())]


# ---- design 4.5: the union of recorded calls, each recorded number +-1 and the copies' constants -----------

def test_a_negative_constant_of_a_copy_is_in_the_union(tmp_path):
    # Both copies refused below -5 at the baseline; one now refuses below -3. -5 is the literal `-5`, not 5.
    result, text, report = _copies(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days >= -5
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days >= -5
    ''', '''
        from policy import standing, preview
        def test_native():
            assert standing(0) and preview(0)
    ''', ('return days >= -5', 'return days >= -3'))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=-5' in red and not _lines(tmp_path, 'before'), text


def test_the_numbers_of_a_tuple_constant_a_copy_reads_are_in_the_union(tmp_path):
    # The copies now differ at 7 only, the second number of the tuple constant the changed copy reads.
    result, text, report = _copies(tmp_path, '''
        BOUNDS = (3, 7)
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= BOUNDS[0]
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import standing, preview
        def test_native():
            assert standing(0) and preview(0)
    ''', ('return days <= BOUNDS[0]', 'return days <= BOUNDS[0] or days == BOUNDS[1]'))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=7' in red and not _lines(tmp_path, 'before'), text


def test_every_constant_is_compared_even_after_many_recorded_calls(tmp_path):
    # 20 distinct far calls per copy fill 40 of the 64 inputs, and their neighbours would fill the rest:
    # the constants 3 and 7 still come before any neighbour.
    result, text, report = _copies(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import standing, preview
        def test_native():
            for days in range(100, 300, 10):
                assert not standing(days)
            for days in range(1000, 1200, 10):
                assert not preview(days)
    ''', ('return days <= 3', 'return days <= 7'))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=7' in red and not _lines(tmp_path, 'before'), text


def test_recorded_inputs_alone_over_the_cap_still_leave_every_constant_a_place(tmp_path):
    # Four copies, 20 distinct far calls each: 80 recorded inputs, more than the 64 compared. Zero and the
    # constants 3 and 7 keep their places before the recorded inputs are cut, and the cut is named.
    copies = ''.join(f'''
        # flowguard: same STANDING
        def copy{number}(days: int) -> bool:
            return days <= 3
    ''' for number in range(4))
    test = 'from policy import copy0, copy1, copy2, copy3\ndef test_native():\n' + ''.join(
        f'    for days in range({1000 * (number + 1)}, {1000 * (number + 1) + 200}, 10):\n        assert not copy{number}(days)\n'
        for number in range(4))
    result, text, report = _copies(tmp_path, copies, test, ('return days <= 3', 'return days <= 7'))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=7' in red and not _lines(tmp_path, 'before'), text
    assert any('STANDING: compared on 64 inputs; 19 recorded inputs left out' in line
               for line in text.splitlines() + _reasons(report)), text


def test_the_neighbours_of_a_recorded_number_are_in_the_union(tmp_path):
    # No numeric literal: the copies now differ at 4 only, the neighbour of the recorded 3.
    result, text, report = _copies(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= len('abc')
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= len('abc')
    ''', '''
        from policy import standing, preview
        def test_native():
            assert standing(3) and preview(3)
    ''', ("return days <= len('abc')", "return days <= len('abcd')"))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=4' in red and not _lines(tmp_path, 'before'), text


def test_a_boolean_input_never_gains_arithmetic_or_numeric_constants(tmp_path):
    # The copies agree on every boolean; they would differ on flag=2 (True + 1) or flag=3 (a constant).
    result, text, report = _copies(tmp_path, '''
        # flowguard: same SHOWN
        def shown(flag: bool, days: int) -> str:
            return 'open' if flag is True and days <= 3 else 'closed'
        # flowguard: same SHOWN
        def visible(flag: bool, days: int) -> str:
            return 'open' if flag and days <= 3 else 'closed'
    ''', '''
        from policy import shown, visible
        def test_native():
            assert shown(True, 2) == visible(True, 2) == 'open'
            assert shown(False, 2) == visible(False, 2) == 'closed'
    ''', ("flag is True and days <= 3", "flag is True and days <= 4"))
    red, = _named(_lines(tmp_path, 'red'), 'SHOWN')
    assert result.returncode == 1 and 'days=4' in red and 'flag=True' in red, text
    assert not _lines(tmp_path, 'before') and 'flag=2' not in text and 'flag=3' not in text, text


# ---- design 4.5: each input is judged on its own against the copies' versions at the baseline -------------

def test_an_input_where_the_old_copies_both_raise_does_not_hide_a_new_break_on_another(tmp_path):
    # Both copies raise for a negative day (the neighbour -1 of the recorded 0); at 7 they agreed at the
    # baseline and differ now.
    result, text, report = _copies(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            if days < 0:
                raise ValueError('negative')
            return days <= 3
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            if days < 0:
                raise ValueError('negative')
            return days <= 3
    ''', '''
        from policy import standing, preview
        def test_native():
            assert standing(0) and preview(0)
    ''', ('return days <= 3', 'return days <= 7'))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=7' in red and not _lines(tmp_path, 'before'), text
    assert 'baseline comparison unavailable' not in text, text


def test_an_old_disagreement_on_one_input_does_not_hide_a_new_one_on_another(tmp_path):
    # The copies already differ at 91 (before); the change breaks 4..7, where they agreed: red there.
    result, text, report = _copies(tmp_path, '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= 3 or days == 91
    ''', '''
        from policy import standing, preview
        def test_native():
            assert standing(0) and preview(0)
    ''', ('return days <= 3\n', 'return days <= 7\n'))
    red, = _named(_lines(tmp_path, 'red'), 'STANDING')
    assert result.returncode == 1 and 'days=7' in red and 'days=91' not in red, text
    # At 7 both old copies returned F: the old disagreement at 91 is the same pair's, whose one red line speaks for
    # it (D30: one line per member), never a before line naming 7. Each input judged on its own:
    # test_copy_union.py::test_each_input_is_judged_against_the_baseline_of_the_same_input.
    assert not _named(_lines(tmp_path, 'before'), 'STANDING'), text


def _three_copies(tmp_path, other_now, policy_change, step='len("x")'):
    """policy, other and third answer n + 1; at the baseline other read STEP = `step` from another module (a
    computed constant by default, which it cannot run sealed with; a literal one is read from source), now it
    is `other_now`."""
    path = _project(tmp_path, '# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n', '''
        from other import answer as other
        from policy import answer
        from third import answer as third
        def test_answer():
            assert answer(2) == other(2) == third(2) == 3
    ''')
    (tmp_path / 'settings.py').write_text('STEP = ' + step + '\n')
    (tmp_path / 'other.py').write_text('from settings import STEP\n# flowguard: same ANSWER\ndef answer(n):\n    return n + STEP\n')
    (tmp_path / 'third.py').write_text('# flowguard: same ANSWER\ndef answer(n):\n    return n + 1\n')
    _git(tmp_path, 'add', 'settings.py', 'other.py', 'third.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'three copies')
    (tmp_path / 'other.py').write_text('# flowguard: same ANSWER\ndef answer(n):\n    return ' + other_now + '\n')
    if policy_change:
        path.write_text(path.read_text().replace('n + 1', policy_change))
    result = _run(tmp_path)
    return result, _text(result), _report(tmp_path)


def test_a_copy_whose_baseline_cannot_run_sealed_does_not_hide_a_new_break_between_the_others(tmp_path):
    # policy and third agreed at the baseline and differ now at n=3: red. Only the pairs with other, whose
    # baseline did not run, are not compared there.
    result, text, report = _three_copies(tmp_path, 'n + 1', 'n + 1 if n != 3 else 0')
    red, = _named(_lines(tmp_path, 'red'), 'ANSWER')
    assert result.returncode == 1 and 'n=3' in red and 'third.py:answer' in red, text
    assert any('ANSWER: baseline comparison unavailable' in reason and 'n=3' in reason for reason in _reasons(report)), text


def test_a_new_disagreement_where_a_baseline_could_not_run_is_not_compared_rather_than_red(tmp_path):
    # Only other now differs (at n=3), and its baseline could not run sealed: whether the copies agreed
    # there before is unknown, so the disagreement is not compared, neither red nor before.
    result, text, report = _three_copies(tmp_path, 'n + 1 if n != 3 else 0', None)
    assert result.returncode == 0 and not _named(_lines(tmp_path, 'red'), 'ANSWER') and not _lines(tmp_path, 'before'), text
    assert any('ANSWER: baseline comparison unavailable' in reason and 'n=3' in reason for reason in _reasons(report)), text


def test_a_copy_whose_baseline_reads_an_imported_literal_is_compared_at_the_baseline(tmp_path):
    # At the baseline other read STEP = 1 from settings, a literal the sealed run reads from its source: the
    # three copies agreed at n=3 before, so other's new answer there is red, not "baseline comparison unavailable".
    result, text, report = _three_copies(tmp_path, 'n + 1 if n != 3 else 0', None, step='1')
    red, = _named(_lines(tmp_path, 'red'), 'ANSWER')
    assert result.returncode == 1 and 'n=3' in red and 'other.py:answer returns 0' in red, text
    assert not _lines(tmp_path, 'before') and not any('ANSWER: baseline comparison unavailable' in reason
                                            for reason in _reasons(report)), text


# ---- comparison due: the function itself changed (before/after), or its name has two or more copies -------

_NOT_COMPARABLE = '''
    import json
    # flowguard: same OPAQUE
    def opaque(db, days: int) -> bool:
        return days <= 3
    # flowguard: same READS
    def reads(days: int) -> bool:
        return days <= json.loads("3")
    def changed(days: int) -> bool:
        return days <= 3
'''


def test_an_unchanged_lone_same_function_in_a_changed_file_is_not_due_for_a_comparison(tmp_path):
    result, text, report = _copies(tmp_path, _NOT_COMPARABLE, '''
        from policy import opaque, reads, changed
        def test_calls():
            assert opaque(object(), 2) and reads(2) and changed(2)
    ''', ('def changed(days: int) -> bool:\n    return days <= 3', 'def changed(days: int) -> bool:\n    return days < 4'))
    assert result.returncode == 0, text
    assert not [line for line in text.splitlines() + _reasons(report) if 'OPAQUE' in line or 'READS' in line], text


def test_a_function_in_an_unchanged_file_is_not_compared_before_and_after(tmp_path):
    path = _project(tmp_path, _NOT_COMPARABLE, '''
        from policy import opaque, reads, changed
        from other import later
        def test_calls():
            assert opaque(object(), 2) and reads(2) and changed(2) and later(2)
    ''')
    (tmp_path / 'other.py').write_text('def later(days):\n    return days <= 3\n')
    _git(tmp_path, 'add', 'other.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'other file')
    (tmp_path / 'other.py').write_text('def later(days):\n    return days < 4\n')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and path.read_text() == textwrap.dedent(_NOT_COMPARABLE).lstrip(), text
    lines = text.splitlines() + _reasons(_report(tmp_path))
    assert not [line for line in lines if 'OPAQUE' in line or 'READS' in line], text


def test_a_changed_function_or_a_name_with_two_copies_this_change_edits_is_due_and_listed_when_not_comparable(tmp_path):
    result, text, report = _copies(tmp_path, _NOT_COMPARABLE + '''
    # flowguard: same TWIN
    def twin(db, days: int) -> bool:
        return days <= 3
    # flowguard: same TWIN
    def double(db, days: int) -> bool:
        return days <= 3
    ''', '''
        from policy import opaque, reads, twin, double
        def test_calls():
            assert opaque(object(), 2) and reads(2) and twin(object(), 2) and double(object(), 2)
    ''', ('return days <= json.loads("3")', 'return days < json.loads("4")'))
    assert result.returncode == 0, text
    assert any(item.get('name') == 'READS' and 'uses attribute loads' in item['reasons']
               for item in report['items']), report['items']                                      # changed itself
    # R99: two copies as they were at the baseline, called with no JSON input, are an old matter, not this change's
    assert not any('TWIN' in reason for reason in _reasons(report)), report['items']
    assert not any('OPAQUE' in line for line in text.splitlines() + _reasons(report)), text       # neither
    path = tmp_path / 'policy.py'
    path.write_text(path.read_text().replace('def double(db, days: int) -> bool:\n    return days <= 3',
                                             'def double(db, days: int) -> bool:\n    return days < 4'))
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    assert any(reason.startswith('TWIN (policy.py:') and 'argument db:' in reason
               for reason in _reasons(_report(tmp_path))), _report(tmp_path)    # a copy this change edits


@pytest.mark.parametrize('helper, call', [
    ("from decimal import Decimal\ndef _fee(amount):\n    return 5 if amount < Decimal('100') else 0\n", 'Decimal(total)'),
    ('def _fee(pair):\n    return 5 if pair[0] < 100 else 0\n', '(total, 1)'),
], ids=['decimal', 'tuple'])
def test_a_function_whose_same_file_helper_changed_is_compared_before_and_after(tmp_path, helper, call):
    # fee itself is unchanged, but its sealed run executes _fee, whose bound moved from 100 to 50 (design 4.5:
    # the def and the same-file functions it uses). A recorded helper input does not replace fee's own comparison.
    path = _project(tmp_path, helper + f'# flowguard: same FEE\ndef fee(total: int) -> int:\n    return _fee({call})\n', '''
        from policy import fee
        def test_fee():
            assert fee(60) >= 0
    ''')
    path.write_text(path.read_text().replace('100', '50'))
    result = _run(tmp_path)
    text = _text(result)
    item = next((item for item in _report(tmp_path)['items'] if item.get('name') == 'FEE'), None)
    assert result.returncode == 0 and item is not None and item['changed'] == [[{'total': 60}, 5, 0]], (text, item)
    compact, = [line for line in block(result)[1:] if line.startswith('changed: ')]
    assert '(total=60) was 5, now 0' in compact, text
    assert any(line.startswith('changed: fee (') and '(total=60) was 5, now 0' in line
               for line in _lines(tmp_path, 'changed')), last(tmp_path)


# ---- a moved copy is compared with its own version at the baseline (git rename detection) ------------------

def test_moving_a_copy_keeps_its_old_difference_before(tmp_path):
    _project(tmp_path, '# flowguard: same STANDING\ndef standing(days: int) -> bool:\n    return days <= 3\n', '''
        from policy import standing
        from other import preview
        def test_native():
            assert standing(0) and preview(0)
    ''')
    (tmp_path / 'other.py').write_text('# flowguard: same STANDING\ndef preview(days: int) -> bool:\n    return days <= 3 or days == 91\n')
    _git(tmp_path, 'add', 'other.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'two copies')
    _git(tmp_path, 'mv', 'other.py', 'moved.py')
    test = tmp_path / 'tests/test_case.py'
    test.write_text(test.read_text().replace('from other import', 'from moved import'))
    result = _run(tmp_path)
    text, report = _text(result), _report(tmp_path)
    before, = _named(_lines(tmp_path, 'before'), 'STANDING')
    assert result.returncode == 0 and not _lines(tmp_path, 'red') and 'days=91' in before and 'moved.py' in before, text
    # the moved file's own function is unchanged: no before/after is due for it
    assert not [item for item in report['items'] if item.get('file') == 'moved.py'], report['items']


def test_a_function_moved_to_another_package_reads_its_relative_imports_from_its_old_place(tmp_path):
    # a/fees.py moves to b/fees.py and changes. At the baseline its `.const` was a/const.py (GRACE = 3), now it
    # is b/const.py (GRACE = 7): the baseline run reads a's literal, so fee(5) changed from false to true.
    _project(tmp_path, 'X = 1\n', '''
        from b.fees import fee
        def test_fee():
            assert fee(5)
    ''')
    for package, grace in (('a', 3), ('b', 7)):
        (tmp_path / package).mkdir()
        (tmp_path / package / '__init__.py').write_text('')
        (tmp_path / package / 'const.py').write_text(f'GRACE = {grace}\n')
    (tmp_path / 'a/fees.py').write_text('from .const import GRACE\n# flowguard: same FEE\ndef fee(days: int) -> bool:\n'
                                        '    return days <= GRACE\n')
    _git(tmp_path, 'add', 'a', 'b')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'two packages')
    _git(tmp_path, 'mv', 'a/fees.py', 'b/fees.py')
    (tmp_path / 'b/fees.py').write_text('from .const import GRACE\n# flowguard: same FEE\ndef fee(days: int) -> bool:\n'
                                        '    return days <= GRACE or days == 100\n')
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    item, = [item for item in _report(tmp_path)['items'] if item['name'] == 'FEE']
    assert item['changed'] == [[{'days': 5}, False, True]] and item['total'] == 1, item


@pytest.mark.parametrize('path,file,module,expected', [
    ('a/fees.py', 'b/fees.py', 'b.fees', 'a.fees'),
    ('src/a/__init__.py', 'src/b/__init__.py', 'b', 'a'),
    ('fees.py', 'shop/fees.py', 'shop.fees', 'fees'),
    ('other/fees.py', 'src/shop/fees.py', 'shop.fees', ''),      # outside the import root src/: nothing resolves
    ('a/fees.py', 'b/fees.py', '', ''),
])
def test_a_moved_file_has_its_old_module_name_under_the_same_import_root(path, file, module, expected):
    from flowguard.intent.runtime import _module_at
    assert _module_at(path, file, module) == expected


def test_the_retired_comparison_table_has_neither_a_writer_nor_a_reader(tmp_path):
    from flowguard.intent import cache, plugin
    assert not {'COMPARISONS', 'comparisons', 'save_comparisons'} & set(vars(cache)), 'retired with 4.3 (tests/RETIRED_4_3.md)'
    path = _project(tmp_path, 'def answer(n):\n    return n + 1\n', '''
        from policy import answer
        def test_answer():
            assert answer(2) in (3, 4)
    ''')
    path.write_text(path.read_text().replace('n + 1', 'n + 2'))
    result = _run(tmp_path)
    assert result.returncode == 0, _text(result)
    with sqlite3.connect(tmp_path / '.flowguard/cache/task.sqlite') as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='comparison'").fetchone()
    assert 'save_comparisons' not in Path(plugin.__file__).read_text(encoding='utf-8')


# ---- a baseline version that does not parse: not compared, in the parser's words, never a crash ------------

def _unparsed(root, expected):
    """The not compared line `expected` of the last run, its reason the parser's words for the baseline version."""
    shown = last(root).splitlines()
    line = shown.index(expected)
    return shown[line + 1].strip()


def test_a_changed_function_whose_baseline_file_does_not_parse_is_not_compared_in_the_parsers_words(tmp_path):
    # The baseline commit held a syntax error the change fixes: 4.3 stopped with INTERNALERROR in Observations.__init__.
    path = _project(tmp_path, '# flowguard: same LATE_FEE\ndef late_fee(days: int) -> int:\n    return days * 2\n\n'
                              'def broken(:\n', '''
        from policy import late_fee
        def test_fee():
            assert late_fee(2) in (4, 6)
    ''')
    path.write_text('# flowguard: same LATE_FEE\ndef late_fee(days: int) -> int:\n    return days * 3\n')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout and 'INTERNALERROR' not in text, text
    said = [line for line in block(result)[1:]]
    assert len(said) == 1 and said[0].startswith('not compared: late_fee (policy.py:2) (policy.py does not parse at the baseline: '), said
    assert _unparsed(tmp_path, 'not compared: LATE_FEE (policy.py:2) -> not a failure').startswith(
        'policy.py does not parse at the baseline: ') and '(line 5)' in last(tmp_path), last(tmp_path)


def test_a_function_reading_a_constant_of_a_module_whose_baseline_does_not_parse_is_not_compared(tmp_path):
    # The round-2 change parses the baseline of a constants-only module another file imports, here limits.py.
    _project(tmp_path, 'from limits import LIMIT\n\n# flowguard: same STANDING\ndef standing(days: int) -> bool:\n'
                       '    return days <= LIMIT\n', '''
        from policy import standing
        def test_standing():
            assert standing(2)
    ''')
    (tmp_path / 'limits.py').write_text('LIMIT = = 3\n')
    _git(tmp_path, 'add', 'limits.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'a constant that does not parse')
    (tmp_path / 'limits.py').write_text('LIMIT = 3\n')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout and 'INTERNALERROR' not in text, text
    assert _unparsed(tmp_path, 'not compared: STANDING (policy.py:4) -> not a failure').startswith(
        'uses LIMIT: limits.py does not parse at the baseline: '), last(tmp_path)


def test_same_name_copies_whose_baseline_does_not_parse_are_not_compared_in_pytest_and_check_alike(tmp_path):
    _project(tmp_path, '# flowguard: same STANDING\ndef standing(days: int) -> bool:\n    return days <= 3\n', '''
        from policy import standing
        from other import preview
        def test_copies():
            assert standing(2) and preview(2)
    ''')
    (tmp_path / 'other.py').write_text('# flowguard: same STANDING\ndef preview(days: int) -> bool:\n    return days <= 3\n\ndef broken(:\n')
    _git(tmp_path, 'add', 'other.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'a copy that does not parse')
    (tmp_path / 'other.py').write_text('# flowguard: same STANDING\ndef preview(days: int) -> bool:\n    return days <= 4\n')
    result = _run(tmp_path)
    text = _text(result)
    # whether the copies agreed at the baseline is unknown: not compared, neither red nor before
    assert result.returncode == 0 and 'INTERNALERROR' not in text and not _lines(tmp_path, 'red'), text
    reason = _unparsed(tmp_path, 'not compared: STANDING -> not a failure')
    assert reason.startswith('baseline comparison unavailable (other.py:2 preview: other.py does not parse at the baseline: '), reason
    # check compares the copies its pytest batch did not: the same words
    from tests.intent_engine._cli_fixture import main
    (tmp_path / 'tests/test_case.py').write_text('def test_nothing():\n    assert True\n')
    assert main(['--root', str(tmp_path), 'check'], cwd=tmp_path) == 0
    named = 'not compared: same STANDING -> run the agreement tests or review these copies'
    assert _unparsed(tmp_path, named).startswith(
        'baseline comparison unavailable (other.py:2 preview: other.py does not parse at the baseline: '), last(tmp_path)


# ---- 5.1: a recorded call is replayed at the baseline only where it is a call of the same input --------------------
# Planning Tool G80 (PTWF-4c): `person_label(record)` became `person_label(kind, record)`. The baseline replay passed
# the new call's arguments by position to the old function and printed `changed: ... was raises {'type': 'TypeError',
# 'message': 'person_label() takes 1 positional argument but 2 were given'}`: a false changed, not a change.

LABELS = '''
# flowguard: same PERSON_LABEL
def person_label(record):
    return f"{record.get('name')} [{record.get('dept') or 'directory unavailable'}]"

# flowguard: same OVER
def over(x):
    return x > 3

# flowguard: same RATIO
def ratio(x):
    return x * 2
'''


def test_a_call_its_baseline_takes_as_other_parameters_is_not_compared_and_a_trailing_default_keeps_it(tmp_path):
    path = _project(tmp_path, LABELS, '''
        from policy import person_label, over, ratio
        def test_label():
            assert person_label('person', {'name': 'Ann', 'dept': 'HR'}) == 'Ann [HR]'
            assert over(3) and ratio(2) == 6
    ''')
    path.write_text(textwrap.dedent('''
        # flowguard: same PERSON_LABEL
        def person_label(kind, record):
            return f"{record.get('name')} [{record.get('dept') or 'directory unavailable'}]"

        # flowguard: same OVER
        def over(x, strict=False):
            return x > 3 if strict else x >= 3

        # flowguard: same RATIO
        def ratio(x):
            return x * 3
    ''').lstrip(), encoding='utf-8')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and 'TypeError' not in text, text
    # The green terminal block keeps the named gap and both comparisons under one changed line.
    brief = block(result)
    assert len(brief) == 3 and '2 changed, 1 not compared' in brief[0], text
    assert brief[1].startswith('changed: over (policy.py:6): (x=3, strict=False) was False, now True'), text
    assert 'ratio (policy.py:10): (x=2) was 4, now 6' in brief[1], text
    assert brief[2] == 'not compared: person_label (policy.py:2) (parameters differ from the baseline) -> not a failure', text
    receipt = last(tmp_path)
    assert [line for line in receipt.splitlines() if line.startswith('changed: ')] == [
        'changed: over (policy.py:6): (x=3, strict=False) was False, now True; 1/1 inputs differ -> if you meant it, say so',
        'changed: ratio (policy.py:10): (x=2) was 4, now 6; 1/1 inputs differ -> if you meant it, say so'], receipt
    assert ('not compared: PERSON_LABEL (policy.py:2) -> not a failure\n    parameters differ from the baseline (was '
            'person_label(record), now person_label(kind, record))') in receipt, receipt


def test_a_call_that_gives_a_new_parameter_a_value_of_its_own_is_not_compared(tmp_path):
    # over(3, True) is no call the baseline over(x) could take; its replay without the True would be another input
    path = _project(tmp_path, '# flowguard: same OVER\ndef over(x):\n    return x > 3\n', '''
        from policy import over
        def test_over():
            assert over(3, True)
    ''')
    path.write_text('# flowguard: same OVER\ndef over(x, strict=False):\n    return x >= 3 if strict else x > 3\n',
                    encoding='utf-8')
    result = _run(tmp_path)
    assert result.returncode == 0 and block(result)[1:] == [
        'not compared: over (policy.py:2) (parameters differ from the baseline) -> not a failure'], _text(result)
    assert '(was over(x), now over(x, strict=False))' in last(tmp_path), last(tmp_path)


SCOPE = '''
# flowguard: same PROJECT_SCOPE
def can_view(user, project):
    return project['org'] == user['org']

# flowguard: same PROJECT_SCOPE
def visible_projects(user, projects):
    return [p for p in projects if p['org'] == user['org']]
'''
SCOPE_TEST = '''
from scope import can_view, visible_projects
def test_scope():
    u = {'org': 1}
    assert can_view(u, {'org': 1})
    assert visible_projects(u, [{'org': 1}, {'org': 2}]) == [{'org': 1}]
'''
SCOPE_RED = ('red: same PROJECT_SCOPE: scope.py:can_view(user, project) and scope.py:visible_projects(user, projects) take '
             'different parameters -> check whether these are copies of one decision, then correct the code or the marks')


def test_same_name_copies_that_take_different_parameters_are_named_as_such(tmp_path):
    # Planning Tool (PTWF-4a): `same` on a boolean check of a project and a list projection of projects. The red was
    # right, but read `visible_projects returns raises {'type': 'TypeError', ... unexpected keyword argument 'project'}
    # -> decide which copy is right, then make the other agree`, and the not compared line named the agreement twice.
    _project(tmp_path, 'def other():\n    return 1\n', 'def test_nothing():\n    assert True\n')
    (tmp_path / 'scope.py').write_text(SCOPE.lstrip(), encoding='utf-8')
    (tmp_path / 'tests/test_scope.py').write_text(SCOPE_TEST.lstrip(), encoding='utf-8')
    result = _run(tmp_path)
    text = _text(result)
    assert result.returncode == 1 and 'TypeError' not in text, text
    assert block(result)[1:] == [SCOPE_RED, 'not compared: 2 functions: can_view (scope.py:2) and visible_projects '
                                 '(scope.py:6) (no baseline source) -> not a failure'], text
    # check without a pytest batch says it in the same words
    from tests.intent_engine._cli_fixture import main
    assert main(['--root', str(tmp_path), 'check'], cwd=tmp_path) == 1
    assert [line for line in last(tmp_path).splitlines() if line.startswith('red: ')] == [SCOPE_RED], last(tmp_path)
    # copies that took these parameters at the baseline already: an old matter, read on after a colon
    root = tmp_path / 'committed'
    _project(root, SCOPE, SCOPE_TEST.replace('from scope', 'from policy'))
    (root / 'policy.py').write_text(SCOPE.lstrip().replace("user['org']\n\n", "user['org']  # one org\n\n"), encoding='utf-8')
    result = _run(root)
    before = ('before: same PROJECT_SCOPE disagreed at task start: policy.py:can_view(user, project) and '
              'policy.py:visible_projects(user, projects) take different parameters')
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    assert result.returncode == 0 and block(result)[1:] == [
        before + '... more: python -m flowguard show --last'], _text(result)
    assert _lines(root, 'before') == [before + ' -> there at task start; yours to change if your task is about it']


def test_unannotated_copies_that_take_different_parameters_are_judged_by_their_task_start_facts_in_pytest_and_check(
        tmp_path, capsys):
    # Review of 5.1 (FT2 open 2): unannotated copies the task start already held, in a file this change edits elsewhere,
    # were `before` in pytest (its comparison read the task-start signatures) and red in check (its own finding judged
    # by the touched files): `red: same PROJECT_SCOPE: policy.py:can_view(user, project) and ... take different
    # parameters`. Both read the baseline's facts now; a mark this change writes makes the group this change's in both,
    # where pytest said `before` because every copy's signature was the same at the task start.
    from tests.intent_engine._cli_fixture import main
    _project(tmp_path, SCOPE + '\n\ndef third(user, projects):\n    return projects\n',
             SCOPE_TEST.replace('from scope', 'from policy'))
    policy = tmp_path / 'policy.py'
    before = ('before: same PROJECT_SCOPE disagreed at task start: policy.py:can_view(user, project) and '
              'policy.py:visible_projects(user, projects) take different parameters -> there at task start; yours to change if your task is about it')

    def runs():
        """The red and before lines of pytest and check, with their exits."""
        result = _run(tmp_path)
        pytest_findings = _show_findings(tmp_path, result)
        code = main(['--root', str(tmp_path), 'check'], cwd=tmp_path)
        return [(result.returncode, pytest_findings), (code, _show_findings(tmp_path, capsys.readouterr().out))]
    policy.write_text(policy.read_text(encoding='utf-8') + '\n\ndef helper():\n    return 1\n', encoding='utf-8')
    assert runs() == [(0, [before])] * 2
    policy.write_text(policy.read_text(encoding='utf-8').replace('def third', '# flowguard: same PROJECT_SCOPE\ndef third'),
                      encoding='utf-8')
    red = ('red: same PROJECT_SCOPE: policy.py:can_view(user, project), policy.py:visible_projects(user, projects) and '
           'policy.py:third(user, projects) take different parameters -> check whether these are copies of one decision, '
           'then correct the code or the marks')
    assert [(code, [line for line in lines if line.startswith('red: ')]) for code, lines in runs()] == [(1, [red])] * 2


TYPED_SCOPE = SCOPE.replace('def can_view(user, project):', 'def can_view(user: dict, project: dict) -> bool:').replace(
    'def visible_projects(user, projects):', 'def visible_projects(user: dict, projects: list) -> list:')
TYPED_RED = ('red: same PROJECT_SCOPE: scope.py:can_view(user, project): bool and scope.py:visible_projects(user, projects): '
             'list take different parameters -> check whether these are copies of one decision, then correct the code or '
             'the marks')


def test_copies_whose_comments_show_other_parameters_are_one_red_in_check_static_pytest_and_check(tmp_path):
    # Review of 5.1 (U5-PTWF-4a): with annotations the flowguard comments' index saw the copies differ too. pytest and
    # check printed 3 reds for one problem, two of them `red: comment scope.py:1: same anchor PROJECT_SCOPE has
    # conflicting roles, units or signature -> correct this flowguard comment`, which named no function, signature or
    # difference; check --static printed those two.
    from tests.intent_engine._cli_fixture import main
    _project(tmp_path, 'def other():\n    return 1\n', 'def test_nothing():\n    assert True\n')
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip(), encoding='utf-8')
    (tmp_path / 'tests/test_scope.py').write_text(SCOPE_TEST.lstrip(), encoding='utf-8')
    assert main(['--root', str(tmp_path), 'check', '--static'], cwd=tmp_path) == 1
    assert [line for line in last(tmp_path).splitlines() if line.startswith('red: ')] == [TYPED_RED], last(tmp_path)
    result = _run(tmp_path)
    assert result.returncode == 1 and _show_findings(tmp_path, result, kinds=('red',)) == [TYPED_RED], _text(result)
    assert [line for line in block(result)[1:] if line.startswith('red: ')] == [TYPED_RED], _text(result)
    assert main(['--root', str(tmp_path), 'check'], cwd=tmp_path) == 1
    assert [line for line in last(tmp_path).splitlines() if line.startswith('red: ')] == [TYPED_RED], last(tmp_path)
    # a Python copy keeps the mapping it can write, in the detail; no line offers a `//` comment
    detail = last(tmp_path).splitlines()
    assert '    parameters correspond only by name: write # flowguard: same PROJECT_SCOPE(user=<its parameter>, project=<its ' \
           'parameter>) above scope.py:visible_projects if it is a copy of scope.py:can_view' in detail, last(tmp_path)
    assert '//' not in last(tmp_path)


def test_the_comments_red_of_copies_that_take_different_parameters_is_judged_against_the_task_start(tmp_path, capsys):
    # Review of 5.1 (FT open 0): the comments' finding of copies that take different parameters is a `same:` finding,
    # which new-task's brief counted as before once its files were clean, while check --static, pytest and check
    # printed it red in every run and the next brief said `1 red in the last run`; a known entry naming it was
    # accepted and covered nothing. It is judged against the task start as every same-name finding is, by the
    # baseline's facts of the copies' files: red where this change adds or changes a copy's parameters or its mark,
    # before (no line in a run that touches none of their files) where the copies already took these parameters at the
    # task start, and red without a baseline.
    from tests.intent_engine._cli_fixture import main

    def flowguard(root, *arguments):
        code = main(['--root', str(root), *arguments], cwd=root)
        return code, capsys.readouterr().out.splitlines()

    def said(lines):
        return [line for line in lines if line.startswith(('red: ', 'before: ', 'known: '))]

    def runs(root, *, compact_hint=None, unbound=False):
        """(exit, red, before and known lines) of check --static, pytest and check, in that order."""
        result = _run(root)
        if compact_hint:
            assert any(compact_hint in line for line in block(result)[1:]), _text(result)
        if unbound:
            _check_unbound_edit(root, result, 'scope.py', 'pytest')
        kinds = ('red', 'before', 'known')
        pytest_findings = _show_findings(root, result, kinds=kinds)
        static_code, terminal = flowguard(root, 'check', '--static')
        if unbound:
            _check_unbound_edit(root, '\n'.join(terminal), 'scope.py', 'check --static', observed=False)
        static_findings = _show_findings(root, '\n'.join(terminal), kinds=kinds)
        code, terminal = flowguard(root, 'check')
        if unbound:
            assert any('no project tests run' in line for line in terminal)
            _check_unbound_edit(root, '\n'.join(terminal), 'scope.py', 'check', observed=False)
        return [(static_code, static_findings), (result.returncode, pytest_findings),
                (code, _show_findings(root, '\n'.join(terminal), kinds=kinds))]
    _project(tmp_path, 'def other():\n    return 1\n', 'def test_nothing():\n    assert True\n')
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip(), encoding='utf-8')
    (tmp_path / 'tests/test_scope.py').write_text(SCOPE_TEST.lstrip(), encoding='utf-8')
    # this change writes the copies: one red in every run
    assert runs(tmp_path) == [(1, [TYPED_RED])] * 3
    # the next task starts after them and an unrelated commit: the brief's count and the next runs agree
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'the copies')
    (tmp_path / 'policy.py').write_text('def other():\n    return 2\n', encoding='utf-8')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qam', 'unrelated')
    code, brief = flowguard(tmp_path, 'new-task')
    assert code == 0 and '1 red from the previous task are now before' in brief, brief
    (tmp_path / 'policy.py').write_text('def other():\n    return 3\n', encoding='utf-8')
    assert runs(tmp_path) == [(0, [])] * 3
    code, brief = flowguard(tmp_path, 'new-task')
    assert code == 0 and not [line for line in brief if ' red ' in f' {line} '], brief
    # --all lists the old finding with its own step, even when neither copy was touched.
    before = ('before: same PROJECT_SCOPE disagreed at task start: scope.py:can_view(user, project): bool and '
              'scope.py:visible_projects(user, projects): list take different parameters')
    inspect = 'check whether these are copies of one decision, then correct the code or the marks'
    assert said(flowguard(tmp_path, 'check', '--static', '--all')[1]) == [f'{before} -> {inspect}']
    # Review of 5.1 (FT2 open 2 and 4): a change that edits another line of a copy's file leaves the copies as they
    # were: their finding is before in every run, where it was red in check --static and pytest and in check (whose
    # own comparison judged by the touched files too, beside pytest's before for unannotated copies)
    helper = '\n\ndef helper():\n    return 1\n'
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip() + helper, encoding='utf-8')
    expected = f'{before} -> there at task start; yours to change if your task is about it'
    assert runs(tmp_path, unbound=True) == [(0, [expected])] * 3
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip(), encoding='utf-8')
    # a known entry naming it is honoured: --all lists the entry, a run that touches none of the copies says nothing
    assert flowguard(tmp_path, 'known', 'add', 'same:PROJECT_SCOPE', '--act', 'leave', '--why', 'two decisions')[0] == 0
    assert said(flowguard(tmp_path, 'check', '--static', '--all')[1]) == [
        'known: known.same-project_scope at scope.py:can_view, scope.py:visible_projects '
        '-> use the full report to review the recorded context']
    assert 'left as it is on purpose; yours to change only if your task is about it' in last(tmp_path)
    assert runs(tmp_path) == [(0, [])] * 3
    code, brief = flowguard(tmp_path, 'new-task')
    assert 'known.same-project_scope: left as it is: two decisions' in brief and not [
        line for line in brief if ' red ' in f' {line} '], brief
    # the entry speaks for it where the change edits a copy and leaves its parameters: its line names that copy, and
    # show --last its detail (5.1's second round said `this change added it, so it stays red` and printed it red)
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip() + helper, encoding='utf-8')
    assert runs(tmp_path) == [(0, [])] * 3
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip().replace("user['org']\n\n", "user['org']  # one org\n\n"),
                                       encoding='utf-8')
    known = ('known: known.same-project_scope at scope.py:can_view (1 of 2 places) -> left as it is on purpose; yours to '
             'change only if your task is about it')
    assert runs(tmp_path, compact_hint=known.partition(' -> ')[0]) == [(0, [known])] * 3
    shown = last(tmp_path).splitlines()
    assert '    why: two decisions' in shown and not [line for line in shown if 'stays red' in line], shown
    # a change that alters a copy's parameters makes it this change's: red, the entry in its detail
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip().replace('projects: list', 'items: list').replace(
        'in projects', 'in items'), encoding='utf-8')
    assert runs(tmp_path) == [(1, [TYPED_RED.replace('(user, projects)', '(user, items)')])] * 3
    assert '    known.same-project_scope names this finding; this change added it, so it stays red' in \
        last(tmp_path).splitlines(), last(tmp_path)
    # so does a mark this change writes on a third copy
    third = '\n\n# flowguard: same PROJECT_SCOPE\ndef third(user: dict, projects: list) -> list:\n    return projects\n'
    (tmp_path / 'scope.py').write_text(TYPED_SCOPE.lstrip() + third, encoding='utf-8')
    code, terminal = flowguard(tmp_path, 'check', '--static')
    assert code == 1 and _show_findings(tmp_path, '\n'.join(terminal)) == [
        'red: same PROJECT_SCOPE: scope.py:can_view(user, project): bool, scope.py:visible_projects(user, projects): list '
        'and scope.py:third(user, projects): list take different parameters -> check whether these are copies of one decision, '
        'then correct the code or the marks'], terminal
    # without a baseline (no commit yet) it is red
    root = tmp_path / 'uncommitted'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    (root / 'scope.py').write_text(TYPED_SCOPE.lstrip(), encoding='utf-8')
    code, terminal = flowguard(root, 'check', '--static')
    assert code == 1 and _show_findings(root, '\n'.join(terminal)) == [TYPED_RED]


def test_a_known_line_counts_places_in_check_static_pytest_and_check(tmp_path, capsys):
    # Review of 5.1 (FT3 open 3): an edit of an unannotated copy's body that keeps its parameters gave check --static the
    # entry's own known line, `known: known.same-project_scope at scope.py:can_view (1 of 2 sites) -> ...`, while pytest
    # and check, whose comparison gives the entry's finding, said `(1 of 2 places)`: one line in two words.
    from tests.intent_engine._cli_fixture import main

    def flowguard(*arguments):
        code = main(['--root', str(tmp_path), *arguments], cwd=tmp_path)
        return code, [line for line in capsys.readouterr().out.splitlines() if line.startswith(('red: ', 'known: '))]
    policy = _project(tmp_path, SCOPE, SCOPE_TEST.replace('from scope', 'from policy'))
    assert flowguard('check', '--all')[0] == 0
    assert flowguard('known', 'add', 'same:PROJECT_SCOPE', '--act', 'leave', '--why', 'two decisions')[0] == 0
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'known')
    assert flowguard('new-task')[0] == 0
    policy.write_text(policy.read_text(encoding='utf-8').replace("return project['org'] == user['org']",
                                                                 "return user['org'] == project['org']"), encoding='utf-8')
    known = ('known: known.same-project_scope at policy.py:can_view (1 of 2 places) -> left as it is on purpose; yours to '
             'change only if your task is about it')
    result = _run(tmp_path)
    assert [flowguard('check', '--static'), (result.returncode, [line for line in block(result) if line.startswith(
        ('red: ', 'known: '))]), flowguard('check')] == [(0, [known])] * 3


SCOPE_RULE = '''
    from flowguard.intent import rule, row
    @rule('SCOPE', decides='who sees a project', fields={'user': int, 'project': int}, anchor='PROJECT_SCOPE',
          source='doc policy.txt "At most three days."')
    def SCOPE(user, project):
        return project == user
'''


def test_a_rule_bound_to_copies_that_take_different_parameters_follows_their_task_start_judgement(tmp_path, capsys):
    # Review of 5.1 (FT open 1): the comments' issue carried its step in its message, which the rule bound to the
    # anchor used as its red: `red: rule SCOPE: scope.py:can_view(...) ... take different parameters -> check whether
    # these are copies of one decision, then correct the code or the marks`, the `same` line's words with neither the
    # anchor nor the rule's own step and detail. 5.0.1 said `same anchor PROJECT_SCOPE has conflicting roles, units or
    # signature -> inspect rule ...`.
    # Review of 5.1 (FT3 open 0, R99): with the copies and the rule at the task start, a change that appends a helper to
    # their file printed `red: rule SCOPE: same anchor PROJECT_SCOPE: ...` beside `before: same PROJECT_SCOPE disagreed
    # at task start: ...`, and the rule's four intent items failed: one fact red and before in one run. The rule's line
    # takes the comments' finding's freshness: before there, red where this change adds a parameter, in check --static,
    # pytest and check alike.
    # Review of 5.1 (FT4 nit 0, R99, R101): that before line ended with the rule's red step, `-> inspect rule
    # decisions.py:2 and correct its source, binding or regression rows`, beside the copies' `-> leave it unless your
    # task is about it`: an old fact with a step that asks the agent to correct the rule. It ends as every before line
    # does; the rule's step stays first in show --last's detail and appears in --all.
    from tests.intent_engine._cli_fixture import main

    def historical_gaps(output):
        gap, = [line for line in block(output)[1:] if line.startswith('not compared: ')]
        assert 'SCOPE[policy.can_view:cells] (decisions.py:2)' in gap, gap
        _check_unbound_edit(tmp_path, output, 'policy.py', 'check' if isinstance(output, str) else 'pytest')

    def flowguard(*arguments, with_gaps=False):
        code = main(['--root', str(tmp_path), *arguments], cwd=tmp_path)
        stdout = capsys.readouterr().out
        if '--all' in arguments:
            _check_unbound_edit(tmp_path, stdout, 'policy.py', 'check')
            return code, sorted(line for line in stdout.splitlines() if line.startswith(('red: ', 'before: ')))
        if with_gaps:
            historical_gaps(stdout)
        return code, sorted(_show_findings(tmp_path, stdout))

    def runs(*, with_gaps=False):
        """(exit, red and before lines in their order of kind and name) of check --static, pytest and check, with
        pytest's own summary line."""
        result = _run(tmp_path)
        summary = [line.partition(' in ')[0] for line in _text(result).splitlines() if ' passed' in line]
        if with_gaps:
            historical_gaps(result)
        pytest_findings = sorted(_show_findings(tmp_path, result))
        return [flowguard('check', '--static'), (result.returncode, pytest_findings),
                flowguard('check', with_gaps=with_gaps)], summary[-1:]
    policy = _project(tmp_path, TYPED_SCOPE, SCOPE_TEST.replace('from scope', 'from policy'), rule=SCOPE_RULE)
    copies = ('same anchor PROJECT_SCOPE: policy.py:can_view(user, project): bool and policy.py:visible_projects(user, '
              'projects): list take different parameters')
    step = 'inspect rule decisions.py:2 and correct its source, binding or regression rows'
    leave = 'there at task start; yours to change if your task is about it'
    rule_before = f'before: rule SCOPE was broken at task start: {copies}'
    historical_rule = f'{rule_before} -> {leave}'
    same_before = ('before: same PROJECT_SCOPE disagreed at task start: policy.py:can_view(user, project): bool and '
                   'policy.py:visible_projects(user, projects): list take different parameters')
    same_block = f'{same_before} -> {leave}'
    detail = ("    if requirements changed, first store the owner's new typed words with python -m flowguard req add - --id "
              'R<n>, or their pick among options you offered with python -m flowguard req add REPLY --id R<n> --offer FILE '
              '--picked "TEXT", then update rule tests/intent/decisions.py:2')
    # nothing touched: no line, and no intent item fails
    assert runs() == ([(0, [])] * 3, ['3 passed, 4 unverified'])
    # a helper appended to the copies' file leaves them as they were: before in every run, the rule's own step in its
    # detail
    policy.write_text(policy.read_text(encoding='utf-8') + '\n\ndef helper():\n    return 1\n', encoding='utf-8')
    historical = [historical_rule, same_block]
    assert runs(with_gaps=True) == ([(0, [same_block]), (0, historical), (0, historical)], ['3 passed, 4 unverified'])
    shown = last(tmp_path).splitlines()
    at = shown.index(f'{rule_before} -> {leave}')
    assert shown[at + 1:at + 3] == ['    ' + step.replace('rule decisions.py', 'rule tests/intent/decisions.py'), detail], shown
    # --all states both signatures in full with the findings' own steps.
    full_step = f'{same_before} -> check whether these are copies of one decision, then correct the code or the marks'
    assert same_block in shown and full_step not in shown
    assert flowguard('check', '--all') == (0, [f'{rule_before} -> {step}', full_step])
    assert full_step in _newest(tmp_path)  # the previous incremental check used a different step
    # an edit of the rule's file alone touches the rule's line, not the copies'
    policy.write_text(textwrap.dedent(TYPED_SCOPE).lstrip(), encoding='utf-8')
    rule_file = tmp_path / 'tests/intent/decisions.py'
    rule_file.write_text(rule_file.read_text(encoding='utf-8') + '# a note\n', encoding='utf-8')
    assert runs()[0][1:] == [(0, [historical_rule])] * 2
    # a rule red for another reason that leaves its declaration as it was (a source this change edits) states that
    # alone, never also the copies' fact as before
    rule_file.write_text(textwrap.dedent(SCOPE_RULE).lstrip().replace('three days', 'four days'), encoding='utf-8')
    assert runs()[0][1:] == [(1, ['red: rule SCOPE: doc quote gone: policy.txt -> update the rule from the original'])] * 2
    # Review of 5.1 (FT4 open): a row this change adds was never checked on those copies, so the anchor's fact is the
    # rule's red too, after the row's own red (5.1's fourth round counted only the row's red, and said the rule was
    # broken at task start where the row agreed with the rule)
    rule_file.write_text(textwrap.dedent(SCOPE_RULE).lstrip() + "SCOPE.rows(row(user=1, project=1, expect=False, "
                         "why='one org'))\n", encoding='utf-8')
    assert runs()[0][1:] == [(1, ['red: rule SCOPE: self: SCOPE says T on its own row L6 "one org" (row expects F) '
                                  '(+1 more) -> correct regression rows or rule tests/intent/decisions.py:2 so the rule and its '
                                  'regression rows agree'])] * 2
    rule_file.write_text(textwrap.dedent(SCOPE_RULE).lstrip(), encoding='utf-8')
    # a change that adds a parameter makes the copies this change's: red in every run, the rule with its own step
    policy.write_text(policy.read_text(encoding='utf-8').replace('projects: list)', 'projects: list, strict: bool = False)'),
                      encoding='utf-8')
    red = f'red: rule SCOPE: {copies.replace("(user, projects)", "(user, projects, strict)")} -> {step}'
    saved_red = red.replace('rule decisions.py:2', 'rule tests/intent/decisions.py:2')
    same_red = TYPED_RED.replace('scope.py', 'policy.py').replace('(user, projects)', '(user, projects, strict)')
    assert runs() == ([(1, [same_red]), (1, [saved_red, same_red]), (1, [saved_red, same_red])], ['4 failed, 3 passed'])
    assert detail in last(tmp_path).splitlines(), last(tmp_path)
    # show --last names the rule's file by its whole path
    assert [line for line in last(tmp_path).splitlines() if line.startswith('red: rule')] == [saved_red], last(tmp_path)


@pytest.mark.parametrize('shape', ['newrule', 'rebind', 'newrow'])
def test_a_rule_this_change_writes_rebinds_or_gives_rows_on_copies_that_took_different_parameters_is_red(
        tmp_path, capsys, shape):
    # Review of 5.1 (FT4 open, worse than 5.0.1): with the copies committed at the task start, a rule this change writes
    # on their anchor, rebinds to it from another anchor, or gives a regression row, was `before: rule SCOPE was broken
    # at task start: same anchor PROJECT_SCOPE: ...` in pytest and check, its items unverified, exit 0: a rule that was
    # never checked on those copies said to be broken at the task start. The copies being old is not enough: the rule is
    # old only where the baseline declares it as now (its anchors, fields, decision and rows), else red, as in 5.0.1.
    from tests.intent_engine._cli_fixture import main

    def flowguard(*arguments):
        code = main(['--root', str(tmp_path), *arguments], cwd=tmp_path)
        stdout = capsys.readouterr().out
        return (code, []) if arguments == ('new-task',) else (code, _show_findings(tmp_path, stdout))

    def runs():
        """(exit, red and before lines) of pytest and check, with pytest's own summary line."""
        result = _run(tmp_path)
        summary = [line.partition(' in ')[0] for line in _text(result).splitlines() if ' passed' in line]
        return [(result.returncode, _show_findings(tmp_path, result)), flowguard('check')], summary[-1:]
    one = '\n# flowguard: same ONE\ndef one(user: int, project: int) -> bool:\n    return project == user\n'
    _project(tmp_path, TYPED_SCOPE + one, SCOPE_TEST.replace('from scope', 'from policy'),
             rule=SCOPE_RULE.replace("anchor='PROJECT_SCOPE'", "anchor='ONE'") if shape == 'rebind' else SCOPE_RULE)
    rule_file = tmp_path / 'tests/intent/decisions.py'
    written = rule_file.read_text(encoding='utf-8')
    if shape == 'newrule':          # no rule at the task start
        _git(tmp_path, 'rm', '-q', 'tests/intent/decisions.py')
        _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'no rule')
    assert flowguard('new-task')[0] == 0
    assert flowguard('check', '--static') == (0, [])
    if shape == 'newrule':
        rule_file.parent.mkdir(exist_ok=True)
        rule_file.write_text(written, encoding='utf-8')
    elif shape == 'rebind':
        rule_file.write_text(written.replace("anchor='ONE'", "anchor='PROJECT_SCOPE'"), encoding='utf-8')
    else:                           # a row the rule and the code would both satisfy
        rule_file.write_text(written + "SCOPE.rows(row(user=1, project=1, expect=True, why='same org'))\n", encoding='utf-8')
    red = ('red: rule SCOPE: same anchor PROJECT_SCOPE: policy.py:can_view(user, project): bool and '
           'policy.py:visible_projects(user, projects): list take different parameters -> inspect rule '
           'tests/intent/decisions.py:2 and correct its source, binding or regression rows')
    assert runs() == ([(1, [red])] * 2, ['4 failed, 3 passed']), shape
    assert flowguard('check', '--static') == (0, [])
    # committed, the next task starts with the rule as it is: before, as the rule the task start held is
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'the rule')
    assert flowguard('new-task')[0] == 0
    assert runs() == ([(0, [])] * 2, ['3 passed, 4 unverified']), shape
    rule_file.write_text(rule_file.read_text(encoding='utf-8') + '# a note\n', encoding='utf-8')
    before = ('before: rule SCOPE was broken at task start: same anchor PROJECT_SCOPE: policy.py:can_view(user, '
              'project): bool and policy.py:visible_projects(user, projects): list take different parameters '
              '-> there at task start; yours to change if your task is about it')
    assert runs()[0] == [(0, [before])] * 2, shape
    assert _lines(tmp_path, 'before') == [before], shape


def test_copies_that_declare_other_types_keep_a_line_at_each_comment_that_names_the_difference(tmp_path):
    # the same parameters, other return types: no copies that take different parameters, a conflict of the comments
    from tests.intent_engine._cli_fixture import main
    _project(tmp_path, """
        # flowguard: same DAYS
        def first(days: int) -> bool:
            return days > 3

        # flowguard: same DAYS
        def second(days: int) -> int:
            return days - 3
    """, 'def test_nothing():\n    assert True\n')
    assert main(['--root', str(tmp_path), 'check', '--static'], cwd=tmp_path) == 1
    assert [line for line in last(tmp_path).splitlines() if line.startswith('red: ')] == [
        f'red: comment policy.py:{line}: same anchor DAYS has conflicting return types (bool at policy.py:first, int at '
        'policy.py:second) -> correct this flowguard comment' for line in (1, 5)], last(tmp_path)


@pytest.mark.parametrize('top', ['', 'from dataclasses import dataclass\n\n\n@dataclass\nclass Row:\n    n: int = 0\n\n\n',
                                 'PUBLIC_LABELS = frozenset({FIT_ACCURACY_LABEL, "Other"})\n\n\n'])
def test_a_dataclass_or_a_computed_constant_beside_a_copy_leaves_its_builtins_and_texts_compared(tmp_path, top):
    # PEMELPM-13 and 14: beside a dataclass or a frozenset of labels, 5.0.1 said `0 red, 1 changed, 1 not compared:
    # CUSTOMER_FIT_LABEL (... customer_fit_label uses unavailable binding int)`; the plain module gave the red.
    _project(tmp_path, 'FIT_ACCURACY_LABEL = "Fit"\n' + top + '# flowguard: same CUSTOMER_FIT_LABEL ref\n'
             'def customer_fit_label(accuracy):\n    return FIT_ACCURACY_LABEL if accuracy >= 0.9 else str(int(accuracy * 100)) + "%"\n', '''
        from policy import customer_fit_label
        from presentation import fit_label
        def test_labels():
            assert customer_fit_label(0.95) == "Fit"
            assert fit_label(0.5) == "50%"
            assert fit_label(0.85) in ("Fit", "85%")
    ''')
    presentation = tmp_path / 'presentation.py'
    presentation.write_text('# flowguard: same CUSTOMER_FIT_LABEL\ndef fit_label(accuracy):\n'
                            '    return "Fit" if accuracy >= 0.9 else str(int(accuracy * 100)) + "%"\n')
    _git(tmp_path, 'add', 'presentation.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'equal copies')
    presentation.write_text(presentation.read_text().replace('>= 0.9', '>= 0.8'))
    result = _run(tmp_path)
    assert result.returncode == 1, _text(result)
    lines = block(result)
    assert ': 1 red, 1 changed;' in lines[0] and not any('not compared' in line for line in lines), lines
    assert any('CUSTOMER_FIT_LABEL' in line for line in _lines(tmp_path, 'red')), last(tmp_path)
