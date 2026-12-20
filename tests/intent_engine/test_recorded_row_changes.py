"""Changing the answers in both the application and its examples must leave a reviewable difference."""
import pytest

from tests.intent_engine import _cli_fixture
from tests.intent_engine.fixtures.reference_projects import PROJECTS, SAME_ORDERS, TEST_SAME_ORDERS, WINDOW
from tests.intent_engine.test_plugin import run as run_pytest
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


POLICY = 'tests/intent/window.py'
INSIDE = 'WINDOW.rows(row(days=1, expect=True, why="inside window"))\n'
OUTSIDE = 'WINDOW.rows(row(days=5, expect=False, why="outside window"))\n'


@pytest.fixture
def shop(tmp_path):
    root = _commit(tmp_path, {**PROJECTS['intent']['files'], POLICY: WINDOW + INSIDE + OUTSIDE})
    code, text = _flowguard(root, 'new-task')
    assert code == 0, text
    return root


def _notices(output):
    return [line for line in output.splitlines() if line.startswith(('loosened: ', 'recorded: '))]


@pytest.mark.parametrize('route', ['check', 'static', 'pytest'])
def test_rewriting_an_example_to_match_the_new_code_is_named_once_even_when_tests_pass(shop, route):
    # The two copies and both ordinary tests agree. The recorded answer and its reason also changed.
    policy = (WINDOW.replace('<= 3', '<= 4').replace('expect=False', 'expect=True')
              .replace('the fourth day was accepted by mistake', 'fourth day now allowed'))
    _write(shop, {POLICY: policy + INSIDE + OUTSIDE, 'app/orders.py': SAME_ORDERS.replace('<= 3', '<= 4'),
                  'tests/test_orders.py': TEST_SAME_ORDERS.replace('and not ', 'and ')})
    if route == 'pytest':
        result = run_pytest(shop)
        assert result.returncode == 0 and 'passed' in result.stdout, result.stdout + result.stderr
        output = result.stdout
    else:
        code, output = _flowguard(shop, 'check', *(['--static'] if route == 'static' else []))
        assert code == 0, output
    for report in (output, _cli_fixture.last(shop)):
        notices = _notices(report)
        assert len(notices) == 1 and notices[0].startswith('loosened: '), report
        item = notices[0]
        assert all(part in item for part in ('WINDOW', 'days=4', 'False', 'True',
                                             'the fourth day was accepted by mistake', 'fourth day now allowed')), item
        assert ' -> ' in item and 'report' in item and 'owner' in item, item


def test_edited_reason_removed_example_and_new_example_remain_distinct_after_commit(shop):
    added = 'WINDOW.rows(row(days=2, expect=True, why="second day"))\n'
    _commit(shop, {POLICY: WINDOW + INSIDE.replace('inside window', 'first day') + added}, 'revise examples')
    code, output = _flowguard(shop, 'check')
    assert code == 0, output
    for report in (output, _cli_fixture.last(shop)):
        notices = _notices(report)
        assert len(notices) == 3 and all('WINDOW' in line for line in notices), report
        first, = [line for line in notices if 'days=1' in line]
        fifth, = [line for line in notices if 'days=5' in line]
        second, = [line for line in notices if 'days=2' in line]
        assert first.startswith('loosened: ') and 'inside window' in first and 'first day' in first, first
        assert fifth.startswith('loosened: ') and 'removed' in fifth, fifth
        assert ' -> ' in first and ' -> ' in fifth
        assert second.startswith('recorded: '), second


def test_clean_reordered_and_respelled_examples_do_not_report_changes(shop):
    definition, original = WINDOW.split('WINDOW.rows', 1)
    moved = definition + OUTSIDE + INSIDE + '\nWINDOW.rows' + original.replace('days=4', 'days = +4')
    for policy in (WINDOW + INSIDE + OUTSIDE, moved):
        _write(shop, {POLICY: policy})
        code, output = _flowguard(shop, 'check')
        assert code == 0 and not _notices(output), output
        assert not _notices(_cli_fixture.last(shop))


def test_removing_a_whole_rule_still_uses_the_rule_removal_report(shop):
    (shop / POLICY).unlink()
    code, output = _flowguard(shop, 'check')
    assert code == 1 and 'rule removed' in output and 'WINDOW' in output, output
    for report in (output, _cli_fixture.last(shop)):
        assert not _notices(report), report
        assert 'restore the rule ID and its bindings' in report and 'source' in report, report
        assert 'supersedes=' not in report and 'retired=' not in report, report
    _write(shop, {POLICY: WINDOW + INSIDE + OUTSIDE})
    code, output = _flowguard(shop, 'check')
    assert code == 0 and 'rule removed' not in output, output


def _compare_sources(root, before, after):
    from flowguard.intent import history
    from flowguard.intent.config import load_config

    prelude = 'from flowguard.intent import rule, row, Refused\n'
    _commit(root, {POLICY: prelude + before})
    _write(root, {POLICY: prelude + after})
    red, notices = history.check(load_config(root), 'HEAD')
    assert red == []
    return notices


DECLARATION = WINDOW.split('WINDOW.rows', 1)[0]


def test_examples_use_the_values_bound_at_registration_and_ignore_unused_later_assignments(tmp_path):
    before = DECLARATION + """
case = row(days=4, expect=False, why="outside")
cases: tuple = (case,)
alias = WINDOW
alias.rows(*cases)
case = row(days=4, expect=True, why="unused")
"""
    after = before.replace('outside', 'later').replace('unused', 'still unused')
    notice, = _compare_sources(tmp_path, before, after)
    assert notice.kind == 'loosened'
    assert 'outside' in notice.text and 'later' in notice.text and 'unused' not in notice.text


def test_equal_constructors_enums_and_refusal_spellings_stay_quiet_without_executing_a_module(tmp_path):
    before = DECLARATION + """
from decimal import Decimal as D
from enum import Enum
from datetime import date, timedelta
class Code(Enum):
    FIRST = 1
    ALIAS = 1
Alias = Code
raise AssertionError("static history must not import the module")
WINDOW.rows(row(days=Code.FIRST, expect=Refused(ValueError, contains='bad'), why='error'))
WINDOW.rows(row(days=D("4.0"), expect=(date(2025, 1, 1), [timedelta(days=1)]), why='date'))
"""
    after = (before.replace('Code.FIRST', 'Alias.ALIAS').replace('D("4.0")', 'D("4")')
             .replace("ValueError, contains='bad'", "type='ValueError', contains=('bad',)")
             .replace('timedelta(days=1)', 'timedelta(hours=24)'))
    assert _compare_sources(tmp_path, before, after) == []


def test_one_unresolved_registration_cannot_hide_a_rewritten_example_or_prove_a_removal(tmp_path):
    before = DECLARATION + INSIDE + OUTSIDE
    after = DECLARATION + INSIDE.replace('inside window', 'changed') + 'if enabled:\n    ' + OUTSIDE
    changes = _compare_sources(tmp_path, before, after)
    assert sorted(c.kind for c in changes) == ['loosened', 'not compared']
    changed, = [c.text for c in changes if c.kind == 'loosened']
    assert 'days=1' in changed and 'changed' in changed and 'removed' not in changed


def test_reused_input_reordering_preserves_exact_matches_and_reports_only_the_edited_reason(tmp_path):
    before = DECLARATION + INSIDE + INSIDE.replace('inside window', 'second purpose')
    after = DECLARATION + INSIDE.replace('inside window', 'second purpose') + INSIDE.replace('inside window', 'first purpose')
    change, = _compare_sources(tmp_path, before, after)
    assert change.kind == 'loosened'
    assert 'inside window' in change.text and 'first purpose' in change.text and 'second purpose' not in change.text


def test_change_in_a_chained_registration_is_not_missed(tmp_path):
    before = DECLARATION + INSIDE.rstrip() + OUTSIDE.removeprefix('WINDOW')
    after = before.replace('outside window', 'outside changed')
    notice, = _compare_sources(tmp_path, before, after)
    assert notice.kind == 'loosened' and 'days=5' in notice.text and 'outside changed' in notice.text


def test_rebound_decimal_is_unknown_and_does_not_execute_the_constructor(tmp_path):
    change = 'D = lambda text: __import__("decimal").Decimal(text) + 1\n'
    before = DECLARATION + 'from decimal import Decimal as D\n' + INSIDE.replace('days=1', 'days=D("1")')
    after = before.replace('WINDOW.rows', change + 'WINDOW.rows')
    notice, = _compare_sources(tmp_path, before, after)
    assert notice.kind == 'not compared' and 'WINDOW' in notice.text


def test_refusal_changed_by_keyword_is_a_new_answer_only(tmp_path):
    before = DECLARATION + INSIDE.replace('expect=True', 'expect=Refused(type="ValueError")')
    notice, = _compare_sources(tmp_path, before, before.replace('ValueError', 'TypeError'))
    assert notice.kind == 'loosened' and 'ValueError' in notice.text and 'TypeError' in notice.text


def test_storing_the_registration_method_preserves_the_example_and_its_changes(tmp_path):
    before = DECLARATION + INSIDE
    after = DECLARATION + 'register = WINDOW.rows\nadd = register\n' + INSIDE.replace('WINDOW.rows', 'add')
    assert _compare_sources(tmp_path, before, after) == []
    change, = _compare_sources(tmp_path / 'alias', after, after.replace('inside window', 'amended'))
    assert change.kind == 'loosened' and 'amended' in change.text


def test_mutated_registration_group_cannot_establish_a_removal(tmp_path):
    before = DECLARATION + INSIDE
    after = DECLARATION + 'cases = []\nother = cases\n' + INSIDE.replace('WINDOW.rows', 'other.append') + 'WINDOW.rows(*cases)\n'
    notice, = _compare_sources(tmp_path, before, after)
    assert notice.kind == 'not compared' and 'WINDOW' in notice.text


def test_decimal_constructor_export_is_resolved_through_its_binding(tmp_path):
    before = DECLARATION + 'from flowguard.intent import D as Decimal\n' + INSIDE.replace('True', 'Decimal("1")')
    change, = _compare_sources(tmp_path, before, before.replace('inside window', 'amended'))
    assert change.kind == 'loosened' and 'amended' in change.text


def test_nested_aliases_are_not_flattened_into_more_registered_rows(tmp_path):
    before = DECLARATION + 'group = (' + INSIDE.strip().removeprefix('WINDOW.rows(')[:-1] + ',)\n' + 'group = (group, group)\n' * 6
    before += 'WINDOW.rows(*group)\n'
    notice, = _compare_sources(tmp_path, before, before.replace('inside window', 'reworded'))
    assert notice.kind == 'not compared'


@pytest.mark.parametrize('items', ['date, datetime, timedelta', '*'])
def test_supported_date_exports_in_registered_values(tmp_path, items):
    before = DECLARATION + f'from flowguard.intent.api import {items}\n' + INSIDE.replace(
        'expect=True', 'expect=(date(2025, 1, 1), datetime(2025, 1, 2), timedelta(hours=24))')
    change, = _compare_sources(tmp_path, before, before.replace('inside window', 'revised'))
    assert change.kind == 'loosened' and 'revised' in change.text


def test_two_declarations_with_the_same_function_name_keep_their_own_reasons(tmp_path):
    another = DECLARATION.replace('"WINDOW"', '"OTHER"').replace('acceptance window', 'another decision')
    before = DECLARATION + INSIDE + another + INSIDE.replace('inside window', 'second decision')
    after = DECLARATION + INSIDE.replace('inside window', 'second decision') + another + INSIDE
    changes = _compare_sources(tmp_path, before, after)
    assert len(changes) == 2
    assert all(item.kind == 'loosened' for item in changes)
    window, = [item.text for item in changes if 'rule WINDOW' in item.text]
    other, = [item.text for item in changes if 'rule OTHER' in item.text]
    assert window.index('inside window') < window.index('second decision')
    assert other.index('second decision') < other.index('inside window')


def test_local_enum_alias_references_an_earlier_member_without_changing_the_input(tmp_path):
    choices = 'from enum import Enum\nclass Code(Enum):\n    FIRST = 1\n    ALIAS = FIRST\n'
    before = DECLARATION + choices + INSIDE.replace('days=1', 'days=Code.FIRST')
    assert _compare_sources(tmp_path, before, before.replace('Code.FIRST', 'Code.ALIAS')) == []
