"""Human-readable views preserve uncertainty, locations and bounded output."""
from contextlib import closing

import pytest

from flowguard.intent import differences as D, signals
from flowguard.structure import build
from tests.intent_engine.test_anchor_differences import compare, original_flag, unintended_flag


def available(stock, reserved):
    return stock > reserved


def too_available(stock, reserved):
    return stock >= reserved


def test_multifield_bounds_form_readable_intervals_and_keep_boolean_identity():
    _, report = compare(original_flag, unintended_flag, {'days': int, 'active': bool})
    regions = {row['region'] for row in report['changes']}
    assert 'days=4..7, active=F' in regions
    assert any('active=T' in label for label in regions)
    assert not any('not (' in label for label in regions)


def test_relational_boundary_stays_a_relation_between_inputs():
    _, report = compare(available, too_available, {'stock': int, 'reserved': int})
    assert report['changed'] == 1
    assert report['changes'][0]['region'] in ('stock=reserved', 'reserved=stock')


def test_same_name_lines_name_each_copy_where_it_first_differs_and_keep_it_apart_from_the_owner():
    # Round 22 F1, second review: only the first input where a copy differed was reported.
    inputs = [('days=3', [('a', True), ('b', True), ('c', False)]),
              ('days=4', [('a', False), ('b', True), ('c', False)]),
              ('days=5', [('a', False), ('b', True), ('c', False)]),
              ('days=6', [('b', True), ('c', True)])]                 # the owner has no answer here
    lines = signals.copy_lines(inputs, lambda x, y: x == y, str, owner='a', total=3)
    assert [(where, text, step) for where, text, step, _ in lines] == [
        ('days=3', '3 copies: 1 copies return True (reference a), 1 copies return False (c), plus 1 copies differ from the reference on other inputs: b (days=4)', 'make c agree with the reference'),
        ('days=4', '3 copies: 1 copies return False (reference a), 1 copies return True (b), plus 1 copies differ from the reference on other inputs: c (days=3)', 'make b agree with the reference')]
    # The red line of the first input, in the words of the 4.3 block: no way out besides the fix (4.7).
    words = signals.copy_lines(inputs, lambda x, y: x == y, str, owner='a', total=3, words=signals.copy_says)
    [red], _ = signals.deliver([signals.copies_issue('LIMIT', words[:1], [], places=['a', 'b', 'c'])], touched_functions=(),
                               touched_files=())
    assert (red.kind, red.text, red.step) == (
        'red', 'same LIMIT: on days=3: the reference a returns True, c returns False; b differs from the reference on days=4',
        'make c agree with the reference')
    # Without an owner no copy is the reference: a line is kept where it first shows two copies that differ.
    lines = signals.copy_lines(inputs, lambda x, y: x == y, str, total=3)
    assert [(where, text, step) for where, text, step, _ in lines] == [
        ('days=3', '3 copies: 2 copies return True (a, b), 1 copies return False (c)', 'first decide which copy is correct, then make the remaining copies agree with it'),
        ('days=4', '3 copies: 2 copies return False (a, c), 1 copies return True (b)', 'first decide which copy is correct, then make the remaining copies agree with it')]
    assert lines[1][3] == {frozenset('ab'), frozenset('bc')}
    assert signals.copy_lines(inputs[2:3], lambda x, y: x == y, str, owner='a', total=3)[0][1] == \
        '3 copies: 2 copies return False (reference a, c), 1 copies return True (b)'


def test_readable_labels_do_not_mutate_the_source_constant_environment():
    import ast
    from flowguard.intent import cells as C
    env = {'GRACE': 7}
    kinds = {'days': C.kind_of(int)}
    assert signals.class_label([('days <= GRACE', None, env)], [True], kinds, {'days': 4}) == 'days<=7'
    assert env == {'GRACE': 7}


def test_an_explicit_comparison_prints_its_changes_and_keeps_the_points_it_found_unchanged_for_show_last(tmp_path):
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    from tests.intent_engine._cli_fixture import block, last
    policy = _project(tmp_path, '''
        # flowguard: same LATE_FEE
        def late_fee(days: int) -> int:
            return days * 2
        # flowguard: same GRACE
        def grace(days: int) -> int:
            return days * 3
    ''', '''
        from policy import late_fee, grace
        def test_fee():
            assert late_fee(2) in (4, 6) and grace(1) == 3
    ''')
    policy.write_text(policy.read_text().replace('return days * 3', 'return 3 * days').replace('return days * 2', 'return days * 3'))
    result = _run(tmp_path, '--flowguard-base', 'HEAD')
    lines = block(result)
    assert result.returncode == 0 and _re.fullmatch(rf'FlowGuard {_re.escape(VERSION)} \(since --flowguard-base [0-9a-f]{{7}}\): 0 red, '
                                                    r'1 changed; \d+\.\d s', lines[0]), lines
    # the change is a line; the point that answers as before is no line, show --last names it
    assert lines[1:] == ['changed: late_fee (policy.py:2): (days=2) was 4, now 6; 1/1 inputs differ -> if you meant it, say so'], lines
    shown = last(tmp_path).splitlines()
    assert shown[shown.index('compared, unchanged:') + 1] == '    GRACE (policy.py:5): 1 inputs compared, none differs', shown


# ---- the 4.3 block: one first line, the eight kinds, budgets (design 4.7) -----------------------------------------

import re as _re

from flowguard import __version__
from flowguard.intent.signals import Line

SHAPE = _re.compile(r'^(FlowGuard \d+\.\d+ \(|(tests|red|before|known|known fixed\?|resolved|changed|impact|loosened|recorded|not checked in this run|not compared): |\+\d+ more: )')
VERSION = '.'.join(__version__.split('.')[:2])


def _line(kind, number, *, places=None, function='m:f', text=None, step='do it', detail=()):
    place = f'src/pkg{number}/file{number}.py:f{number}'
    return Line(kind, f'{kind}:{number}', f'{function}{number}', text or f'subject {number}: {place} broke', step,
                (place,) if places is None else places, detail)


def _block(lines, **options):
    heading = signals.title(lines, baseline='a' * 40, kind='task', seconds=1.25, everything=options.get('everything', False))
    return signals.render_block(lines, title=heading, **options).splitlines()


def test_the_first_line_counts_every_kind_before_the_budget_and_always_red():
    lines = [_line('impact', number) for number in range(5)] + [_line('known', 9), _line('not compared', 7), _line('changed', 8)]
    assert signals.title(lines, baseline='0123456789' * 4, kind='task', seconds=3.44) == \
        f'FlowGuard {VERSION} (since 0123456): 0 red, 1 known, 1 changed, 5 impact, 1 not compared; 3.4 s'
    assert signals.title([], baseline=None, kind=None, seconds=0) == f'FlowGuard {VERSION} (no baseline: nothing compared): 0 red; 0.0 s'
    assert signals.title([], baseline='b' * 40, kind='HEAD', seconds=0.04) == f'FlowGuard {VERSION} (since HEAD bbbbbbb): 0 red; 0.0 s'


def test_the_first_line_names_the_baseline_each_way_a_run_can_have_one():
    head = 'c' * 40
    assert [signals.baseline_label(head, kind, ahead, option) for kind, ahead, option in (
        ('task', 0, '--flowguard-base'), ('task', 1, '--flowguard-base'), ('task', 2, '--flowguard-base'),
        ('task', None, '--flowguard-base'), ('HEAD', 0, '--flowguard-base'), ('base', None, '--flowguard-base'),
        ('base', None, '--base'), ('missing', None, '--base'))] == [
        'since ccccccc', 'since ccccccc, 1 commit before HEAD', 'since ccccccc, 2 commits before HEAD', 'since ccccccc',
        'since HEAD ccccccc', 'since --flowguard-base ccccccc', 'since --base ccccccc',
        'since ccccccc, not in this repository: nothing compared; run python -m flowguard new-task']
    assert signals.baseline_label(None, 'HEAD') == 'no baseline: nothing compared'


def test_the_first_line_shortens_a_commit_id_and_names_a_ref_as_it_was_given():
    """Only a full commit id is cut to seven characters: a branch, a tag, HEAD~1 or an abbreviated id is the name the
    option was given (`since --base release/task-start`, never `since --base release`)."""
    assert [signals.baseline_label(given, 'base', None, '--base') for given in (
        'release/task-start', 'origin/main', 'HEAD~1', 'v4.2.1', '6e18a86f', 'c' * 40, 'd' * 64)] == [
        'since --base release/task-start', 'since --base origin/main', 'since --base HEAD~1', 'since --base v4.2.1',
        'since --base 6e18a86f', 'since --base ccccccc', 'since --base ddddddd']


def test_the_guard_counts_every_finding_and_folds_only_the_compact_kinds():
    lines = ([_line('red', number) for number in range(15)] + [_line('loosened', number) for number in range(4)]
             + [_line('known fixed?', number) for number in range(3)] + [_line('changed', number) for number in range(5)]
             + [_line('before', number) for number in range(4)] + [_line('known', number) for number in range(2)]
             + [_line('impact', number) for number in range(6)] + [_line('not compared', number) for number in range(9)])
    block = _block(lines)
    assert block[0] == f'FlowGuard {VERSION} (since aaaaaaa): 15 red, 4 before, 2 known, 3 known fixed?, 5 changed, 6 impact, 4 loosened, 9 not compared; 1.2 s'
    assert [line.partition(': ')[0] for line in block[1:]] == [
        *(['red'] * 6), 'changed', *(['loosened'] * 4), 'known', 'known fixed?', 'impact', 'not compared', 'before']
    assert block[1:6] == [f'red: subject {n}: file{n}.py:f{n} broke -> do it' for n in range(5)]
    assert block[6] == f'red: +10 more (10 other) -> {signals.MORE}'
    for line in block[1:]:
        if not line.startswith(('red: ', 'loosened: ')):
            assert signals._width(line, [f'file{number}.py:f{number}' for number in range(15)]) <= 200, line
    complete = _block(lines, everything=True)
    assert len(complete) == len(lines) + 1 and complete[1:16] == [
        f'red: subject {number}: file{number}.py:f{number} broke -> do it' for number in range(15)]
    expected = [f'loosened: subject {number}: file{number}.py:f{number} broke -> do it' for number in range(4)]
    for view in (block, complete):
        assert [line for line in view if line.startswith('loosened: ')] == expected

    ordinary = _block([_line('before', 0)] + [_line('known', number) for number in range(4)])
    assert len(ordinary) == 3 and '1 before, 4 known' in ordinary[0]
    assert all(f'subject {number}: file{number}.py:f{number} broke' in ordinary[1] for number in range(4))
    assert ordinary[2] == 'before: subject 0: file0.py:f0 broke -> do it'

    ordinary = _block([_line('before', number) for number in range(3)]
                      + [_line('known', 9, step='an open question for the owner, not asked yet')])
    assert len(ordinary) == 3 and '3 before, 1 known' in ordinary[0]
    assert ordinary[1] == ('known: subject 9: file9.py:f9 broke'
                           ' -> an open question for the owner, not asked yet')
    assert ordinary[2].startswith('before: ')


def test_clean_run_is_title_only():
    assert _block([]) == [f'FlowGuard {VERSION} (since aaaaaaa): 0 red; 1.2 s']


def test_clean_run_with_backlog_is_two_lines_and_keeps_both_counts():
    backlog = signals.standing_backlog([('labels:Order', 'labels Order')], {'total': 4, 'broad': 2})
    assert _block([backlog]) == [
        f'FlowGuard {VERSION} (since aaaaaaa): 0 red; 1.2 s',
        'before: standing backlog: 1 open structure issue (labels Order), '
        '4 unreviewed legacy fallbacks (2 broad except) -> not blocking; flowguard check --static --all',
    ]


def test_red_budget_reserves_each_family_before_stable_remainders():
    names = ('ledger:first', 'ledger:second', 'ledger:third', 'same:first', 'same:second', 'rule:limit', 'input:path')
    reds = [Line('red', name, text=f'{name} failed', step=f'fix {name}') for name in names]
    daily = _block(reds)
    assert '7 red' in daily[0]
    assert daily[1:] == [
        *(f'red: {name} failed -> fix {name}' for name in ('ledger:first', 'same:first', 'rule:limit', 'input:path',
                                                        'ledger:second')),
        f'red: +2 more (1 ledger, 1 same) -> {signals.MORE}',
    ]
    expected = [f'red: {name} failed -> fix {name}' for name in names]
    assert _block(reds, everything=True)[1:] == expected
    assert signals.render_health_block(reds, title='result').splitlines() == ['result', *expected]


def test_loosened_reports_complete_items_in_every_view():
    clauses = [f'exception {n} now returns without an error: ' + 'original rationale ' * 18 for n in range(8)]
    steps = [f'ask the owner before allowing exception {n}' for n in range(8)]
    lines = [Line('loosened', f'loosened:ledger:{n}', text=text, step=step)
             for n, (text, step) in enumerate(zip(clauses, steps))]
    lines += [Line('recorded', f'recorded:r{n}', text=f'agreement {n} stored') for n in range(3)]
    expected = [f'loosened: {text} -> {step}' for text, step in zip(clauses, steps)]
    recorded = f'recorded: agreement 0 stored | agreement 1 stored +1 more: {signals.MORE}'
    assert _block(lines)[1:] == expected + [recorded]
    assert _block(lines, everything=True)[1:] == expected + [recorded]
    assert signals.render_health_block(lines, title='result').splitlines() == ['result', *expected, recorded]
    assert list(signals.render_record_changes(lines)) == expected + [recorded]


def test_run_full_suite_printed_exactly_once():
    full_suite = 'run the full suite before reporting the tests as passed'
    status = f'tests: 2 selected tests ran (-k fee) -> {full_suite}'
    lines = [
        Line('red', 'same:FEE', text='fee copies disagree', step='make the copies agree'),
        Line(signals.NOT_CHECKED, 'same:FEE', text='FEE not reached by the selected tests', step=signals.RUN_FULL_SUITE),
        Line(signals.NOT_CHECKED, 'ledger:fee', text='ledger fee test did not run', step=signals.RUN_FULL_SUITE),
    ]
    unchecked = 'not checked in this run: FEE not reached by the selected tests | ledger fee test did not run'
    for everything in (False, True):
        assert _block(lines, tests_line=status, everything=everything)[1:] == [
            status, 'red: fee copies disagree -> make the copies agree', unchecked]
        assert _block(lines, everything=everything)[-1] == f'{unchecked} -> {full_suite}'
    unrelated = 'tests: selected test failed -> fix the test'
    assert _block(lines, tests_line=unrelated)[-1] == f'{unchecked} -> {full_suite}'
    # A complete run's other route remains visible even beside a partial-run item.
    lines.append(Line(signals.NOT_CHECKED, 'same:DISCOUNT', text='discount not reached', step=signals.UNREACHED_STEP))
    assert _block(lines, tests_line=status)[-1] == f'{unchecked} | discount not reached [run or add a test]'
    assert _block(lines)[-1] == f'{unchecked} | discount not reached [run or add a test] -> {full_suite}'


# flowguard: rule standing-backlog
def test_standing_backlog_counts_the_same_inventory_when_findings_are_shown():
    given = [('declarations:Seen', 'declarations Seen'), ('labels:Seen', 'label Seen'),
             ('columns:Hidden', 'missing columns Order')]
    backlog = signals.standing_backlog(given, {'total': 4, 'broad': 1, 'substitute': 2, 'empty': 1})
    shown_before = Line('before', 'declarations:Seen', text='an old declaration')
    shown_known = Line('known', 'known.acknowledged', text='an old catalogued issue', detail=('finding: labels:Seen',))
    red = Line('red', 'same:LATE_FEE', text='the preview drifted')
    title, complaint, activity, standing = _block([red, shown_before, shown_known, backlog])
    assert title == f'FlowGuard {VERSION} (since aaaaaaa): 1 red, 1 before, 1 known; 1.2 s'
    assert complaint == 'red: the preview drifted'
    assert activity == 'known: an old catalogued issue'
    assert standing.startswith('before: standing backlog: 3 open structure issues')
    assert '4 unreviewed legacy fallbacks' in standing
    assert ' -> not blocking; flowguard check --static --all' in standing
    assert len(standing) <= 200
    assert signals.standing_backlog((), {'total': 0}) is None
    complete = _block([red, shown_before, shown_known, backlog], everything=True)
    assert any(line.startswith('before: standing backlog: 1 open structure issue (missing columns Order)')
               and '1 broad except' in line for line in complete)


def test_standing_backlog_and_current_changes_each_stay_on_their_own_line_when_busy():
    fixed = Line('known', 'known.seen', text='shown catalog entry', detail=('finding: labels:Known',))
    shown = Line('before', 'columns:Seen', text='shown before issue')
    hidden = Line('before', 'columns:Hidden', text='hidden before issue')
    backlog = signals.standing_backlog([('labels:Known', 'label Known'), ('columns:Seen', 'missing columns Seen'),
                                       ('columns:Hidden', 'missing columns Hidden'),
                                       ('declarations:Long', 'declarations ' + 'X' * 200)],
                                       {'total': 999, 'empty': 999})
    saturated = [*(_line('changed', number) for number in range(5)), *(_line('impact', number) for number in range(3)),
                 _line('not compared', 6)]
    displayed = _block([fixed, shown, hidden, backlog, *saturated])
    assert all(SHAPE.match(line) for line in displayed)
    assert [line.partition(': ')[0] for line in displayed[1:]] == [
        'changed', 'known', 'impact', 'not compared', 'before']
    assert 'changed: subject 0: file0.py:f0 broke' in displayed[1]
    assert displayed[2] == 'known: shown catalog entry'
    standing = displayed[-1]
    assert standing.startswith('before: standing backlog: 4 open structure issues')
    assert '999 unreviewed legacy fallbacks' in standing
    assert ' -> not blocking; flowguard check --static --all' in standing
    assert len(standing) <= 200 and 'more: python -m flowguard show --last' in standing
    all_lines = _block([fixed, shown, hidden, backlog], everything=True)
    assert 'before: hidden before issue' in all_lines
    assert any(line.startswith('before: standing backlog: 1 open structure issue') for line in all_lines)


def test_standing_backlog_shares_only_the_before_line_with_other_findings():
    fixed = Line('known', 'known.seen', text='shown catalog entry', detail=('finding: labels:Known',))
    hidden = Line('before', 'columns:Hidden', text='hidden before issue')
    backlog = signals.standing_backlog([('labels:Known', 'label Known'), ('columns:Hidden', 'missing columns Hidden'),
                                       ('delete:Old', 'delete Old')])
    saturated = [*(_line('changed', number) for number in range(4)), *(_line('impact', number) for number in range(2)),
                 _line('not compared', 6), _line('not compared', 7, detail=(signals.NOT_COMPARED_REVIEW,))]
    original = _block([fixed, hidden, *saturated])
    with_backlog = _block([fixed, hidden, backlog, *saturated])
    assert with_backlog[:-1] == original[:-1]
    assert all(SHAPE.match(line) for line in with_backlog)
    assert 'subject 7: file7.py:f7 broke' in with_backlog[-2]
    assert 'unverified agreements or checks' in with_backlog[-2]
    assert with_backlog[-1].startswith('before: standing backlog: 3 open structure issues')
    assert ' -> not blocking; flowguard check --static --all' in with_backlog[-1]


def test_standing_backlog_keeps_named_comparison_groups_and_scope_under_the_routine_budget():
    changed = [_line('changed', number) for number in range(4)]
    impacts = [_line('impact', number) for number in range(2)]
    # a named unverified agreement and a refusal with its reason; an edited agreement no test reached is its own line
    compared = [_line('not compared', number, detail=(reason,)) for number, reason in enumerate((
        signals.NOT_COMPARED_REVIEW, 'async'))]
    unreached = signals.unreached('same:LIMIT', 'm:limit', 'LIMIT', 'src/pkg1/limits.py:3')
    said = 'not checked in this run: LIMIT (limits.py:3) not reached by any test -> run or add a test that calls it'
    backlog = signals.standing_backlog([('columns:Old', 'missing columns Order')])
    original = _block([*changed, *impacts, *compared, unreached])
    displayed = _block([*changed, *impacts, *compared, unreached, backlog])
    assert len(original) == 5 and displayed[:-1] == original
    assert displayed[-1].startswith('before: standing backlog: 1 open structure issue (missing columns Order)')
    for name in ('subject 0: file0.py:f0 broke', 'unverified agreements or checks', 'subject 1: file1.py:f1 broke'):
        assert name in displayed[-3], displayed
    assert displayed[-2] == said, displayed
    assert 'changed: subject 0: file0.py:f0 broke' in displayed[1]

    before = Line('before', 'columns:Old', text='an old column issue')
    known = Line('known', 'known.attested', text='an unrelated known issue')
    two_issues = signals.standing_backlog([('columns:Old', 'missing columns Order'), ('delete:Old', 'delete Report')])
    displayed = _block([*changed, *impacts, *compared, unreached, before, known, two_issues])
    assert len(displayed) == 7 and all(SHAPE.match(line) for line in displayed)
    assert 'known: an unrelated known issue' in displayed[2]
    assert displayed[-2] == said, displayed
    assert displayed[-1].startswith('before: standing backlog: 2 open structure issues')

    scope = signals.not_compared('filtered plan', ['plan unavailable'], places=('checks/plan.mjs',), scope=True)
    displayed = _block([*changed[:3], *impacts, *compared, unreached, scope, backlog])
    assert len(displayed) == 6 and all(SHAPE.match(line) for line in displayed)
    assert displayed[-3].startswith('not compared: filtered plan (plan.mjs) (plan unavailable)')
    assert displayed[-3].index('plan unavailable') < displayed[-3].index('unverified agreements or checks')
    assert displayed[-2] == said, displayed


def test_everything_lists_every_line_uncut_and_one_line_per_item_not_compared():
    lines = [_line('changed', number) for number in range(5)] + [_line('not compared', number, detail=('async',)) for number in range(4)]
    lines.append(_line('red', 9, text='subject 9: src/pkg9/file9.py:f9 ' + 'x' * 300))
    block = _block(lines, everything=True)
    assert len(block) == 1 + 10 and block[1].startswith('red: subject 9: file9.py:f9 ' + 'x' * 300), block
    assert block[-1] == 'not compared: subject 3: file3.py:f3 broke -> do it', block


def test_untouched_refusal_marker_never_hides_a_red_line():
    detail = ('not touched by this change',)
    red = _line('red', 0, detail=detail)
    unchecked = _line('not compared', 1, detail=detail)
    assert _block([red, unchecked]) == [
        f'FlowGuard {VERSION} (since aaaaaaa): 1 red; 1.2 s',
        'red: subject 0: file0.py:f0 broke -> do it',
    ]
    assert _block([red, unchecked], everything=True) == [
        f'FlowGuard {VERSION} (since aaaaaaa): 1 red, 1 not compared; 1.2 s',
        'red: subject 0: file0.py:f0 broke -> do it',
        'not compared: subject 1: file1.py:f1 broke -> do it',
    ]


def test_compact_findings_shorten_text_and_the_full_report_keeps_the_evidence():
    from dataclasses import replace

    deep = 'src/' + '/'.join(f'level{number}' for number in range(30)) + '/policy.py'
    line = Line('impact', 'rule:R', 'm:f', f'rule R: {"a" * 150} at {deep}:standing and {"b" * 150}', 'change the code',
                (f'{deep}:standing',))
    said, = _block([line])[1:]
    assert said.startswith('impact: rule R: a') and ' -> change the code' in said and 'policy.py:standing' in said, said
    # one finding cut to fit: it ends with `...` and the pointer, never a count (a cut finding read `+1 more`)
    assert said.endswith('... more: ' + signals.MORE), said
    assert '...' in said and deep not in said and len(said) - len('policy.py:standing') <= 200, said
    red = replace(line, kind='red')
    expected = [f'red: rule R: {"a" * 150} at policy.py:standing and {"b" * 150} -> change the code']
    assert _block([red])[1:] == _block([red], everything=True)[1:] == expected
    # Project text on several lines stays on one line of the block.
    broken = Line('red', 'rule:S', '', 'rule S: "first\nsecond"\r\nthird', 'x')
    assert _block([broken])[1:] == ['red: rule S: "first second" third -> x']


def test_more_counts_only_the_findings_a_line_does_not_show_and_a_cut_finding_ends_with_dots():
    """U11 bounds each line; the finding cut to fit its line was counted in `+N more` (U5 review, round 2): one impact
    read `... (structural similarity 1.00) +1 more: python -m flowguard show --last`, as if a second finding followed.
    `+N more` counts only the findings the line does not show at all. A line's only finding cut to fit ends with `...`
    and the pointer, one shortened to its name and short reason with the pointer; neither has a count."""
    step = ("they resemble (structural similarity 1.00); keeping one implementation or marking each copy same PLAIN_FEE "
            "makes them agree; whether they must stay separate is the owner's decision; if they must: python -m flowguard "
            'known add copies:plain_fee --act ignore --why TEXT')
    copies = Line('impact', 'copies:plain_fee', 'app/fees:plain_fee',
                  'copies plain_fee: app/fees.py:plain_fee and web/fees.py:plain_fee differ', step,
                  ('app/fees.py:plain_fee', 'web/fees.py:plain_fee'))
    files = ['app/fees.py', 'web/fees.py']
    writes = [Line('impact', f'impact:{number}', f'm:f{number}', f'f{number} now writes M.x{number}', 'check them',
                   (f'm.py:f{number}',)) for number in range(2)]
    cut = ('impact: copies plain_fee: app/fees.py:plain_fee and web/fees.py:plain_fee differ -> they resemble '
           '(structural similarity 1.00)')
    assert _block([copies], files=files)[1:] == [f'{cut}... more: {signals.MORE}']
    # cut first, the two left out counted, not the cut one
    assert _block([copies, *writes], files=files)[1:] == [f'{cut} +2 more: {signals.MORE}']
    # the whole findings that fit, then the one left out, counted
    assert _block([*writes, copies], files=files)[1:] == [
        f'impact: f0 now writes M.x0 | f1 now writes M.x1 -> check them +1 more: {signals.MORE}']
    # an unverified agreement too long for the group's words is named with its short reason, and counts nothing else
    subject = 'GRACE_' + 'x' * 110 + ' (fees.py:9)'
    unverified = signals.not_compared(subject, ['its calls were not observable in this run'], places=('fees.py:9',),
                                      needs_review=True)
    assert _block([unverified])[1:] == [f'not compared: {subject} (unverified) more: {signals.MORE}']
    other = signals.not_compared('B (b.py:1)', ['no comparable JSON result'], places=('b.py:1',), needs_review=True)
    assert _block([unverified, other])[1:] == [f'not compared: {subject} (unverified) +1 more: {signals.MORE}']


def test_changed_shortens_a_long_input_first_and_red_keeps_both_complete_answers():
    """A changed line keeps both answers through its width budget; a red comparison prints the full witness."""
    text = 'abcd' + 'efgh' * 73 + 'hijx'                 # 300 characters
    def changed(old, new):
        line = signals.changed_line('longOne', 'src/m:longOne', 'src/m.ts', 25, [({'text': text}, old, new)], 1)
        said, = _block([line])[1:]
        assert len(said) - len('m.ts:25') <= 200, said
        return said
    assert "was True, now False; 1/1 inputs differ -> if you meant it, say so" in changed(True, False)
    shown = changed(text, text + 'x')
    assert "(text='" in shown and '... ' not in shown.partition(') was ')[0], shown
    assert "(m.ts:25)" in shown and "was '" in shown and ", now '" in shown and '1/1 inputs differ' in shown, shown
    # one finding cut to fit: it ends with `...` and the pointer, never a count (a cut finding read `+1 more`)
    assert shown.endswith('... more: ' + signals.MORE), shown
    same = Line('red', 'same:N', 'a|b', f'same N: on (text={text!r}): a.py:f returns 1, b.py:g returns 2',
                'decide which copy is right, then make the other agree', ('a.py:f', 'b.py:g'))
    assert _block([same])[1] == _block([same], everything=True)[1] == (
        f'red: same N: on (text={text!r}): a.py:f returns 1, b.py:g returns 2 '
        '-> decide which copy is right, then make the other agree')


def test_the_comment_a_step_tells_the_user_to_write_keeps_its_whole_paths():
    # Review of 5.0: the block shortened the path inside the except= of the rewrite it printed, and `except=fees.py:move`
    # names no function: the comment a step says to write keeps its paths whole; the rest of the line is shortened.
    step = ('write # flowguard: together B.unit B.staff except=pkg/fees.py:move(r),pkg/fees.py:hold(s) and, on its own '
            'line, # flowguard: writers B.unit reserve,pkg/fees.py:move')
    line = Line('red', 'comment:pkg/fees.py:6:removed', '', 'comment pkg/fees.py:6: owner writers= and alone= were removed',
                step, ('pkg/fees.py:6',))
    assert _block([line])[1] == 'red: comment fees.py:6: owner writers= and alone= were removed -> ' + step
    other = Line('red', 'rule:R', '', 'rule R: x at pkg/fees.py:move', 'change pkg/fees.py:move or write // flowguard: same R '
                 'above pkg/fees.py:move', ('pkg/fees.py:move',))
    assert _block([other])[1] == 'red: rule R: x at fees.py:move -> change fees.py:move or write // flowguard: same R above pkg/fees.py:move'


def test_a_conflict_step_says_who_decides_and_both_routes_of_storing_his_decision():
    """R101, R105: 5.0.1's conflict step said `choose one by asking the owner`, and stored their decision only as typed
    words (`store the exact owner words with python -m flowguard req add`), while rule 7 of the rules block also names
    their pick among options the agent offered, which a plain request under its id would close."""
    said = ['conflict THREE vs FOUR at days=4: F vs T (1 of 6 shared cells) (owner R1, R2) -> the owner\'s words of the '
            'two rules disagree; only the owner can settle which holds']
    assert signals.rule_steps('FOUR', ['FOUR binding'], 'tests/intent/days.py:9', said) == [
        'rules THREE and FOUR conflict; only the owner can choose which holds; ',
        'when the owner decides, first store their typed words with python -m flowguard req add - --id R<n>, or their pick '
        'among options you offered with python -m flowguard req add REPLY --id R<n> --offer FILE --picked "TEXT", then '
        'update rule tests/intent/days.py:9']


@pytest.mark.parametrize('said, first', [
    (['days=4 -> rule False, code True'], 'change the code so app.py:accept follows rule FOUR; '),
    (['self: rule FOUR gives False on its own row L6 (expected True)'],
     'correct regression rows or rule tests/intent/days.py:9 so the rule and its regression rows agree; '),
    (['unknown problem'], 'inspect rule tests/intent/days.py:9 and correct its source, binding or regression rows; '),
])
def test_every_rule_step_that_stores_the_owners_decision_names_both_routes(said, first):
    """R105: after the conflict step named both routes of rule 7 of the rules block, every other rule step still said
    `if requirements changed, first store the new owner words with python -m flowguard req add, then update rule ...`,
    the route that stores an answer to options the agent offered as a plain request and closes its id to the choice."""
    assert signals.rule_steps('FOUR', ['app.py:accept'], 'tests/intent/days.py:9', said) == [
        first,
        "if requirements changed, first store the owner's new typed words with python -m flowguard req add - --id R<n>, "
        'or their pick among options you offered with python -m flowguard req add REPLY --id R<n> --offer FILE --picked '
        '"TEXT", then update rule tests/intent/days.py:9']


def test_compact_findings_keep_the_shortest_unique_paths_that_fit():
    places = tuple(f'src/a{number}.py:f' for number in range(5))
    line = Line('known', 'known.k', '', 'known.k at ' + ', '.join(places), 'an open question for the owner, not asked yet', places)
    assert _block([line])[1] == 'known: known.k at a0.py:f, a1.py:f, a2.py:f, a3.py:f, a4.py:f -> an open question for the owner, not asked yet'
    # A red step lists all its locations, even when the evidence already names one.
    homes = [f'src/a{number}.py:f' for number in range(5)]
    step = signals.rule_steps('R', homes, 'tests/intent/r.py:3', ['days=4 -> rule False, code True'])[0].rstrip('; ')
    assert step == 'change the code so src/a0.py:f, src/a1.py:f, src/a2.py:f, src/a3.py:f and src/a4.py:f follow rule R', step
    line = Line('red', 'rule:R', '', 'rule R: days=4: rule False, code True at src/a0.py:f', step, tuple(homes))
    assert _block([line])[1] == ('red: rule R: days=4: rule False, code True at a0.py:f -> change the code so a0.py:f, '
                                 'a1.py:f, a2.py:f, a3.py:f and a4.py:f follow rule R')
    code = ['days=4 -> rule False, code True']
    one = Line('red', 'rule:R', '', 'rule R: x', signals.rule_steps('R', homes[:4], 'r.py:3', code)[0].rstrip('; '), tuple(homes[:4]))
    assert _block([one])[1] == 'red: rule R: x -> change the code so a0.py:f, a1.py:f, a2.py:f and a3.py:f follow rule R'
    assert signals.rule_steps('R', homes[:1], 'r.py:3', code)[0] == 'change the code so src/a0.py:f follows rule R; '
    clash = [Line('red', 'x', 'f', 'same X: on n=1: web/api/util.ts:f returns 1, app/api/util.ts:f returns 2', 'decide',
                  ('web/api/util.ts:f', 'app/api/util.ts:f')),
             Line('before', 'y', 'g', 'together A at lib/util.ts:g was broken at task start', 'leave', ('lib/util.ts:g',))]
    assert _block(clash)[1:] == ['red: same X: on n=1: web/api/util.ts:f returns 1, app/api/util.ts:f returns 2 -> decide',
                                 'before: together A at lib/util.ts:g was broken at task start -> leave']
    assert signals._short_paths(['a/b/c.py', 'x/b/c.py', 'd.py', 'e/d2.py']) == {
        'a/b/c.py': 'a/b/c.py', 'x/b/c.py': 'x/b/c.py', 'd.py': 'd.py', 'e/d2.py': 'd2.py'}
    assert signals._short_paths(['a/b/c.py', 'x/y/c.py']) == {'a/b/c.py': 'b/c.py', 'x/y/c.py': 'y/c.py'}


def test_a_path_never_shortens_to_an_end_another_file_of_the_repository_is_or_shares():
    """D17 over the repository's file list: `util.py` is the whole path of another file and `lib/util.py` ends the same
    way, so neither name may stand for `src/util.py`; without the list only the block's own paths count."""
    files = ['util.py', 'src/util.py', 'src/a/util.py', 'lib/a/util.py', 'pkg/only.py', 'x/b/c.py']
    assert signals._short_paths(['src/util.py', 'src/a/util.py', 'pkg/only.py'], files) == {
        'src/util.py': 'src/util.py', 'src/a/util.py': 'src/a/util.py', 'pkg/only.py': 'only.py'}
    assert signals._short_paths(['a/b/c.py'], files) == {'a/b/c.py': 'a/b/c.py'}
    assert signals._short_paths(['src/util.py']) == {'src/util.py': 'util.py'}
    line = Line('changed', 'changed:m:f', 'm:f', 'f (src/util.py:3): (n=1) was 1, now 2; 1/1 inputs differ', 'if you meant it, say so',
                ('src/util.py:3',))
    assert signals.render_block([line], title='T', files=files).splitlines()[1] == \
        'changed: f (src/util.py:3): (n=1) was 1, now 2; 1/1 inputs differ -> if you meant it, say so'
    assert signals.render_block([line], title='T').splitlines()[1].startswith('changed: f (util.py:3)')


def test_a_pytest_block_names_a_file_by_an_end_no_other_file_of_the_repository_has(tmp_path):
    from tests.intent_engine.test_default_runtime_signals import _git, _run
    from tests.intent_engine._cli_fixture import block
    files = {'policy.py': 'def late_fee(days: int) -> int:\n    return days\n', 'pkg/__init__.py': '',
             'pkg/policy.py': '# flowguard: same LATE_FEE\ndef late_fee(days: int) -> int:\n    return days * 2\n',
             'tests/test_fee.py': 'from pkg.policy import late_fee\ndef test_fee():\n    assert late_fee(2) in (4, 6)\n',
             '.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\n',
             'pyproject.toml': '[tool.pytest.ini_options]\npythonpath=["."]\ntestpaths=["tests"]\n'}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding='utf-8')
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'two policies')
    (tmp_path / 'pkg/policy.py').write_text(files['pkg/policy.py'].replace('days * 2', 'days * 3'), encoding='utf-8')
    result = _run(tmp_path)
    assert result.returncode == 0 and block(result)[1:] == [
        'changed: late_fee (pkg/policy.py:2): (days=2) was 4, now 6; 1/1 inputs differ -> if you meant it, say so'], result.stdout


@pytest.mark.parametrize('group', [{'needs_review': True}, {}, {'scope': True}])
@pytest.mark.parametrize('everything', [False, True])
def test_sealed_execution_reason_stays_short_in_the_end_block(group, everything):
    reasons = ['baseline: sealed execution failed: detail whose initialization writes -> secret\nnext',
               'sealed execution timed out (100 ms limit)']
    line = signals.not_compared('FEE', reasons, places=('billing/cost.ts:3',), **group)
    [notice] = [row for row in _block([line], everything=everything) if row.startswith('not compared:')]
    assert 'failed' in notice and 'timed out' in notice and 'FEE' in notice, notice
    assert 'detail' not in notice and 'secret' not in notice and 'next' not in notice
    assert signals.not_compared_details(line.detail)[2] == tuple(reasons)


def test_sealed_execution_verdict_once_when_compact_and_other_refusals_survive():
    reason = 'baseline: sealed execution failed: internal detail'
    first = signals.not_compared('BILL', [reason], needs_review=True)
    others = [signals.not_compared('COST' + str(i), ['not reached'], needs_review=True) for i in range(23)]
    notice = _block([first, *others])[1]
    assert 'BILL' in notice and notice.count('failed') == 1 and '23 more' in notice, notice
    assert 'baseline' in notice and 'internal' not in notice, notice
    other = signals.not_compared('PLAN', [reason, 'missing import'], scope=True)
    assert 'missing import' in _block([other])[1]


def test_the_not_compared_line_names_up_to_three_items_and_the_most_common_reasons():
    # A function's line names the function, not the agreement it is marked with (5.1, Planning Tool: `2 functions:
    # PROJECT_SCOPE (scope.py:2) and PROJECT_SCOPE (scope.py:6)`); `show --last` keeps the line's own text.
    one = [signals.not_compared('STANDING (src/policy.py:2)', ['uses attribute close'], function='m:standing', places=('src/policy.py:2',))]
    assert _block(one)[1] == 'not compared: standing (policy.py:2) (uses attribute close) -> not a failure'
    three = [signals.not_compared(name, [reason]) for name, reason in (('A', 'async'), ('B', 'async'), ('C[rules]', 'not compared: uses getConfig'))]
    assert _block(three)[1] == 'not compared: 3 items: A, B and C[rules] (async, or uses getConfig) -> not a failure'
    many = [signals.not_compared(f'N{number}', [f'reason {number % 4}'], function=f'm:n{number}') for number in range(6)]
    assert _block(many)[1] == 'not compared: 6 functions (reason 0, reason 1, or 2 other reasons) -> not a failure'
    # Only the step follows ' -> ': a reason's own next step reads after a colon (its detail keeps it as it is).
    sourced = [signals.not_compared('A', ['assumed -> confirm against actual owner words']),
               signals.not_compared('B', ['R9 missing -> req add the actual owner words']),
               signals.not_compared('C -> D', ['uses getConfig'])]
    said = _block(sourced)[1]
    assert said == ('not compared: 3 items: A, B and C: D (assumed: confirm against actual owner words, R9 missing: req add the '
                    'actual owner words, or 1 other reason) -> not a failure'), said
    assert said.count('->') == 1 and sourced[0].detail == ('assumed -> confirm against actual owner words',)


def test_the_not_compared_line_says_each_reason_the_sealed_comparison_gives_once_and_whole():
    """5.0 gate (GB-3): every reason ended `, which the sealed comparison does not run`, so the line of Planning Tool's
    TimeRangeSelector, loadPlanning and PlanningGrid repeated that clause for each reason and cut through the first one
    (`(holds a JSX element, which the sealed comparison do... is async, which the sealed comparison does not run)`). A
    reason names the construct in a few words, as the TS and Python sealed readers give it; the line keeps whole
    reasons and cuts at item boundaries."""
    from flowguard.intent.runtime import sealed
    from flowguard.intent.vitest import sealed_source
    jsx = sealed_source(b'export function TimeRangeSelector() { return <div role="group" />; }\n', 'src/T.tsx', 'TimeRangeSelector')[1]
    late = sealed_source(b'export async function loadPlanning(month: string) { return month; }\n', 'src/p.ts', 'loadPlanning')[1]
    held = sealed('def total(path):\n    with open(path) as handle:\n        return 1\n', 'total', ['x'], {})['reason']
    assert (jsx, late, held) == ('holds a JSX element', 'is async', 'holds a with statement')
    places = ('frontend/src/components/timeline/TimeRangeSelector.tsx:39', 'frontend/src/services/api/planning.api.ts:12',
              'frontend/src/components/planning/PlanningGrid.tsx:88', 'backend/reports/total.py:3')
    items = [signals.not_compared(f'{name} ({place})', [reason], function=f'm:{name}', places=(place,))
             for name, place, reason in zip(('TimeRangeSelector', 'loadPlanning', 'PlanningGrid', 'total'), places,
                                            (jsx, late, jsx, held))]
    assert _block(items[:1])[1] == 'not compared: TimeRangeSelector (TimeRangeSelector.tsx:39) (holds a JSX element) -> not a failure'
    assert _block(items[:3])[1] == (
        'not compared: 3 functions: TimeRangeSelector (TimeRangeSelector.tsx:39), loadPlanning (planning.api.ts:12) and '
        'PlanningGrid (PlanningGrid.tsx:88) (holds a JSX element, or is async) -> not a failure')
    assert _block(items)[1] == 'not compared: 4 functions (holds a JSX element, is async, or 1 other reason) -> not a failure'


def test_the_not_compared_line_never_cuts_through_an_item():
    """Planning Tool (5.0 review, pt:F17): a vitest run after two `same ISO_WEEK_NUMBER` marks said `not compared: 3 items:
    ISO_WEEK_NUMBER (AbsenceCalendarCard.tsx:134), ISO_WEEK_NUMBER (UtilizationTool...mjs (not reached ...)`: its paths
    counted toward the 200 characters and the cut fell inside the second item. Paths do not count; when the line is still
    too long the reasons give way in their middle, and items that leave them no room are counted."""
    calendar = 'frontend/src/components/employee-utilization/absence-calendar/AbsenceCalendarCard.tsx:134'
    toolbar = 'frontend/src/components/employee-utilization/utilization-toolbar/UtilizationToolbar.tsx:84'
    # 5.1: the third item was the static test that did not report, which the block now prints on a line of its own
    # (test_the_map_checks_that_did_not_report_to_a_vitest_run_stay_named); a file of the same length
    # that cannot be parsed keeps the three items' shape
    legacy = 'frontend/src/legacy/weeksTable.mjs'
    lines = [signals.not_compared(f'ISO_WEEK_NUMBER ({calendar})', ['not reached by any test'],
                                  function='tsx/AbsenceCalendarCard:getIsoWeek', places=(calendar,)),
             signals.not_compared(f'ISO_WEEK_NUMBER ({toolbar})', ['not reached by any test'],
                                  function='tsx/UtilizationToolbar:getIsoWeekNumber', places=(toolbar,)),
             signals.not_compared(legacy, ['cannot be parsed: an unexpected token'], places=(legacy,))]
    # the two copies of ISO_WEEK_NUMBER by their own names (5.1), the file by its path
    assert _block(lines)[1] == (
        'not compared: 3 items: getIsoWeek (AbsenceCalendarCard.tsx:134), getIsoWeekNumber (UtilizationToolbar.tsx:84) '
        'and weeksTable.mjs (not reached by any test, or cannot be parsed: an unexpected token) -> not a failure')
    # Longer reasons give way in their middle; the items stay whole.
    long = [signals.not_compared(line.text, [reason * 3], function=line.function, places=line.places)
            for line, reason in zip(lines, ('uses imported or mutable binding getIsoWeek ', 'unsupported generator ',
                                            'cannot be parsed: an unexpected token '))]
    said = _block(long)[1]
    assert said.startswith('not compared: 3 items: getIsoWeek (AbsenceCalendarCard.tsx:134), getIsoWeekNumber '
                           '(UtilizationToolbar.tsx:84) and weeksTable.mjs (') and '...' in said, said
    assert signals._width(said, ('AbsenceCalendarCard.tsx', 'UtilizationToolbar.tsx', 'weeksTable.mjs')) == signals.WIDTH, said
    # Items too long to leave the reasons their room are counted.
    named = [signals.not_compared(f'{"ISO_WEEK_NUMBER_OF_THE_CALENDAR_YEAR_" * 2}{index} ({place})', ['not reached by any test'],
                                  places=(place,)) for index, place in enumerate((calendar, toolbar, legacy))]
    assert _block(named)[1] == 'not compared: 3 items (not reached by any test) -> not a failure'


def test_the_map_checks_that_did_not_report_to_a_vitest_run_stay_named():
    """Planning Tool (V1-27, PTWF-3e): a filtered vitest run whose static test did not run printed `not compared: 4 items
    (only JSON data arguments and results are recorded, uses imported or mutable binding counter, or 1 other reason)`;
    that the map checks (every agreement, known entry and ledger entry) did not run was the `1 other reason`. Their item
    stays named first in the compact comparison line, before the other comparison gaps."""
    static, reason = 'frontend/flowguard.static.test.mjs', 'map checks did not report to this vitest run'
    alone = signals.not_compared(static, [reason], places=(static,))
    others = [signals.not_compared(f'{name} (frontend/src/more.ts:{line})', [reason], function=f'ts/more:{name}',
                                   places=(f'frontend/src/more.ts:{line}',))
              for name, line, reason in (('next', 4, 'uses imported or mutable binding counter'),
                                         ('asMap', 5, 'only JSON data arguments and results are recorded'),
                                         ('fnResult', 6, 'only JSON data arguments and results are recorded'),
                                         ('later', 7, 'is async'), ('wait', 8, 'holds an await'))]
    said = f'not compared: flowguard.static.test.mjs ({reason}) -> not a failure'
    shown = _block([*others, alone])
    assert shown[0].endswith(': 0 red, 6 not compared; 1.2 s') and len(shown) == 2, shown
    assert shown[1].startswith(said.removesuffix(' -> not a failure')), shown
    assert '5 functions' in shown[1] or signals.MORE in shown[1], shown
    shown = _block([alone, *others[:3]])
    assert len(shown) == 2 and shown[1].startswith(said.removesuffix(' -> not a failure')), shown
    assert 'next (more.ts:4)' in shown[1] or signals.MORE in shown[1], shown
    assert _block([alone])[1:] == [said]
    # a run whose static test reported has no such line
    assert not [line for line in _block(others) if reason in line]
    assert signals.MAP_CHECKS_NOT_RUN == reason         # the reason the vitest report gives this item


def test_the_first_line_of_a_run_that_ended_early_says_what_it_did_not_cover():
    """PEMEL Studio (2026-11-23, PEMEL23-1c): a session pytest ended with INTERNALERROR after 2 of 3 tests printed
    `FlowGuard 5.0 (since 3e4ecdc): 0 red; 0.1 s`. Its note comes before the time; a finished run has none."""
    lines = [_line('not compared', 1)]
    assert signals.title(lines, baseline='a' * 40, kind='task', seconds=0.14,
                         note='run ended early (exit 3): 2 of 3 selected tests ran, the rest not checked') == (
        f'FlowGuard {VERSION} (since aaaaaaa): 0 red, 1 not compared; run ended early (exit 3): 2 of 3 selected tests '
        'ran, the rest not checked; 0.1 s')
    assert signals.title(lines, baseline='a' * 40, kind='task', seconds=0.14) == \
        f'FlowGuard {VERSION} (since aaaaaaa): 0 red, 1 not compared; 0.1 s'


def _moved_said(text, field, *places):
    """The structured writer compaction before the ordinary block reserves space for its detail link."""
    step = f'check them for this change only (python -m flowguard show {field})'
    line = Line('impact', 'impact:m:f', 'm:f', text, step, ('src/m.py:f', *places), ())
    shown = signals._said(line, {'src/m.py': 'm.py'})
    return shown, len(shown.replace('m.py:12', '').replace('m.py:7', ''))


def test_an_impact_line_of_moved_writes_keeps_what_moved_where_and_its_other_words_give_way_first():
    """PTWF-V125, PEMEL17-18 (5.1 review): the block cut a moved-writes line in its middle, `set_default_model's
    wri...model, which it calls (model_preferences.py:10); other callers of _ap...yped reads not counted)`: what moved
    where was gone. The first fix kept that clause but cut the rest in its middle, and turned every other clause of
    the line into `...`, a dropped field, a new write and a delete too (5.1 review, FM open 0 and 1). Now only the
    other callers and the counts give way, the callers to a count first (`other callers of g: 9`); then the field lists
    are counted, the moved one last, and the list holding the step's field keeps it."""
    step = 'check them for this change only (python -m flowguard show {})'
    # the callers list becomes a count, and the counts stay where that fits
    assert _moved_said("f's writes of P.a moved to g, which it calls (src/m.py:7); other callers of g: import_default, "
                       'load_settings, reset_all and 6 more; 1 other writer, 3 readers of P', 'P.a', 'src/m.py:7') == (
        "impact: f's writes of P.a moved to g, which it calls (m.py:7); other callers of g: 9; 1 other writer, 3 readers "
        f'of P -> {step.format("P.a")}', 176)
    # then the counts go, and `...` says that something went
    assert _moved_said("f's writes of P.a, P.b moved to g, which it calls (src/m.py:7); other callers of g: import_default, "
                       'load_settings, reset_all and 6 more; 12 other writers (no writers agreement), 31 readers of P',
                       'P.a', 'src/m.py:7') == (
        "impact: f's writes of P.a, P.b moved to g, which it calls (m.py:7); other callers of g: 9; ... -> "
        f'{step.format("P.a")}', 154)
    # then the callers count
    assert _moved_said("f's writes of P.a moved to _apply_the_default_model_of_the_preferences_pane, which it calls "
                       '(src/m.py:7); other callers of _apply_the_default_model_of_the_preferences_pane: load; 1 other '
                       'writer, 3 readers of P', 'P.a', 'src/m.py:7') == (
        "impact: f's writes of P.a moved to _apply_the_default_model_of_the_preferences_pane, which it calls (m.py:7); "
        f'... -> {step.format("P.a")}', 173)
    # then the other change clauses are counted, the longest first; the one holding the step's field keeps it, and
    # the moved one keeps its names while the line fits
    assert _moved_said('f now writes P.theme, P.accent_colour, P.border_colour; its writes of P.a moved to g, which it '
                       'calls (src/m.py:7); no longer writes P.revision_note, P.revision_author; 1 other writer, 3 '
                       'readers of P', 'P.theme', 'src/m.py:7') == (
        "impact: f now writes P.theme and 2 more; its writes of P.a moved to g, which it calls (m.py:7); no longer writes "
        f'2 fields; ... -> {step.format("P.theme")}', 190)
    # where even counting every list leaves the line longer than WIDTH, nothing is counted for nothing (FM2 open 1):
    # the names and the callers count stay, only the counts go, a delete whole with its place, and the line is longer
    shown, width = _moved_said('f now writes P.theme; its writes of P.a, P.b, P.c, P.d, P.e, P.f, P.g, P.h, P.i, P.j, P.k '
                               'moved to g, which it calls (src/m.py:7); other callers of g: load; writes Q.? where it '
                               'wrote x, y, z (fields not visible: data is a parameter); no longer writes P.revision_note, '
                               'P.revision_author; now deletes P (src/m.py:12); 1 other writer, 3 readers of P', 'P.theme',
                               'src/m.py:7', 'src/m.py:12')
    assert shown == ("impact: f now writes P.theme; its writes of P.a, P.b, P.c, P.d, P.e, P.f, P.g, P.h, P.i, P.j, P.k "
                     'moved to g, which it calls (m.py:7); other callers of g: 1; writes Q.? where it wrote x, y, z (fields '
                     'not visible: data is a parameter); no longer writes P.revision_note, P.revision_author; now deletes P '
                     f'(m.py:12); ... -> {step.format("P.theme")}') and width > signals.WIDTH, shown
    # An ordinary write summary counts the remaining whole names once the ancillary text has given way.
    fields = ', '.join(f'P.field_{number}' for number in range(20))
    change = Line('impact', 'impact:m:f', 'm:f', f'f now writes {fields}; 0 other writers, 1 reader (untyped reads not counted)',
                  step.format('P.field_19'), ('src/m.py:f',), ())
    shown = _block([change])[1]
    # one finding cut to fit: it ends with `...` and the pointer, never a count (a cut finding read `+1 more`)
    assert 'P.field_19 and 19 more' in shown and shown.endswith('... more: ' + signals.MORE), shown
    assert len(shown) <= signals.WIDTH and fields in _block([change], everything=True)[1], shown


def test_the_moved_line_of_the_reporting_projects_keeps_a_dropped_field_a_new_write_and_a_delete():
    """The short report names the writer, the move and the other changes. The full report keeps every field."""
    for text, field, places, movement, deletion in (
            ("set_default_model now writes ModelPreferences.last_changed; its writes of ModelPreferences.default_model, "
             'ModelPreferences.default_source moved to _apply_default_model, which it calls '
             '(src/pemel_service/library/model_preferences.py:11); other callers of _apply_default_model: '
             'import_default_model; no longer writes ModelPreferences.revision_note; now deletes model_preferences '
             '(src/pemel_service/library/model_preferences.py:19); 0 other writers, 1 reader (untyped reads not counted)',
             'ModelPreferences.last_changed', ('src/pemel_service/library/model_preferences.py:set_default_model',
                                               'src/pemel_service/library/model_preferences.py:11',
                                               'src/pemel_service/library/model_preferences.py:19'),
             '_apply_default_model (model_preferences.py:11)', 'model_preferences (model_preferences.py:19)'),
            ("assignProjectManager now writes ProjectMember.role; its writes of ProjectMember.projectId, "
             'ProjectMember.userId moved to reactivateOrCreateMember, which it calls (src/member-helpers.ts:1); other '
             'callers of reactivateOrCreateMember: inviteMember; no longer writes ProjectMember.active; now deletes '
             'ProjectMember (src/members.ts:6); 0 other writers, 1 reader of ProjectMember', 'ProjectMember.role',
             ('src/members.ts:assignProjectManager', 'src/member-helpers.ts:1', 'src/members.ts:6'),
             'reactivateOrCreateMember (member-helpers.ts:1)', 'ProjectMember (members.ts:6)')):
        step = f'check them for this change only (python -m flowguard show {field})'
        line = Line('impact', 'impact:f', 'f', text, step, places, ())
        shown = _block([line])[1]
        paths = tuple(place.partition(':')[0] for place in places)
        basenames = tuple(path.rpartition('/')[2] for path in paths)
        assert signals._width(shown, basenames) <= signals.WIDTH, shown
        caller = text.split('; ', 1)[0]
        # one finding cut to fit: it ends with `...` and the pointer, never a count (it read `+1 more`)
        assert shown == (f'impact: {caller}; writes moved to {movement}; drops 1 write; deletes {deletion}... '
                         f'more: {signals.MORE}'), shown
        detail = _block([line], everything=True, files=[f'other/{path}' for path in paths])[1]
        assert detail == f'impact: {text} -> {step}', detail


def test_a_moved_line_takes_its_least_shortened_form_that_fits_and_gets_back_what_counting_freed():
    """5.1 review (FM2 open 0, 2, 5): the second fix let the callers and the counts give way before it counted a
    field list, and never put them back when the count freed the room: `f's writes of P.alpha and 10 more moved to g,
    which it calls (prefs.py:19); ... -> ...` ended 54 characters within WIDTH without `other callers of g: 1`. Now
    what went comes back after counting where it fits, the callers count first, then the counts, then the callers'
    names (FM3 open 2: the third fix left `other callers of g: 1` where `h` fits as well); a line with two moved
    clauses keeps both whole; a line naming a helper the path queries did not see write the fields, or be called,
    every time gives way by the same rule."""
    step = 'check them for this change only (python -m flowguard show {})'
    fields = ', '.join(f'P.{name}' for name in ('alpha', 'beta', 'delta', 'epsilon', 'eta', 'gamma', 'iota', 'kappa',
                                                'lambda_', 'theta', 'zeta'))
    # the callers come back, by name where their names fit; the counts do not fit
    assert _moved_said(f"f's writes of {fields} moved to g, which it calls (src/m.py:7); other callers of g: h; 0 other "
                       'writers, 1 reader (untyped reads not counted)', 'P.alpha', 'src/m.py:7') == (
        "impact: f's writes of P.alpha and 10 more moved to g, which it calls (m.py:7); other callers of g: h; ... -> "
        f'{step.format("P.alpha")}', 169)
    # the counts come back too where they fit
    assert _moved_said(f"f's writes of {fields} moved to g, which it calls (src/m.py:7); other callers of g: h; 0 other "
                       'writers, 3 readers of P', 'P.alpha', 'src/m.py:7') == (
        "impact: f's writes of P.alpha and 10 more moved to g, which it calls (m.py:7); other callers of g: h; 0 other "
        f'writers, 3 readers of P -> {step.format("P.alpha")}', 197)
    # a long `no longer writes` list is counted, and the callers come back by name
    assert _moved_said("f's writes of P.a moved to g, which it calls (src/m.py:7); other callers of g: h, i, j; no longer "
                       f'writes {fields}; 0 other writers, 3 readers of P', 'P.a', 'src/m.py:7') == (
        "impact: f's writes of P.a moved to g, which it calls (m.py:7); other callers of g: h, i, j; no longer writes 11 "
        f'fields; ... -> {step.format("P.a")}', 183)
    # two helpers: both moved clauses stay whole, as do their names where no count brings the line within WIDTH
    shown, width = _moved_said('f now writes Prefs.theme; its writes of Prefs.model moved to _apply, which it calls '
                               '(src/m.py:7); its writes of Prefs.source moved to _apply_the_source_of_the_default_model, '
                               'which it calls (src/m.py:12); other callers of _apply: import_default; 3 other writers, 31 '
                               'readers of Prefs', 'Prefs.theme', 'src/m.py:7', 'src/m.py:12')
    assert shown == ("impact: f now writes Prefs.theme; its writes of Prefs.model moved to _apply, which it calls "
                     '(m.py:7); its writes of Prefs.source moved to _apply_the_source_of_the_default_model, which it '
                     f'calls (m.py:12); other callers of _apply: 1; ... -> {step.format("Prefs.theme")}') \
        and width > signals.WIDTH, shown
    assert _moved_said("f's writes of P.a moved to g, which it calls (src/m.py:7); its writes of P.b moved to h, which it "
                       'calls (src/m.py:12); other callers of g: load, save; other callers of h: reset; 1 other writer, 3 '
                       'readers of P', 'P.a', 'src/m.py:7', 'src/m.py:12') == (
        "impact: f's writes of P.a moved to g, which it calls (m.py:7); its writes of P.b moved to h, which it calls "
        f'(m.py:12); other callers of h: 1; ... -> {step.format("P.a")}', 198)
    # a helper the path queries did not see write the fields (or be called) every time is named whole with what it
    # writes (`them`, or the one field it names), while the function's own list is counted, keeping the step's field
    unseen = ' where FlowGuard did not see the {} run every time'
    assert _moved_said(f'f no longer writes P.a, P.b; it calls g (src/m.py:7), which writes them{unseen.format("writes")}; '
                       '1 other writer, 3 readers of P', 'P.a', 'src/m.py:7') == (
        f'impact: f no longer writes P.a, P.b; it calls g (m.py:7), which writes them{unseen.format("writes")}; ... -> '
        f'{step.format("P.a")}', 194)
    assert _moved_said('f no longer writes P.a, P.b, P.c, P.d, P.e, P.f, P.g, P.h, P.i; it calls g (src/m.py:7), which '
                       f'writes P.b{unseen.format("write")}; 1 other writer, 3 readers of P', 'P.b', 'src/m.py:7') == (
        f'impact: f no longer writes P.b and 8 more; it calls g (m.py:7), which writes P.b{unseen.format("write")}; ... '
        f'-> {step.format("P.b")}', 198)
    assert _moved_said(f'f no longer writes P.a, P.b; g (src/m.py:7), which it calls{unseen.format("call")}, writes them; '
                       '1 other writer, 3 readers of P', 'P.a', 'src/m.py:7') == (
        f'impact: f no longer writes P.a, P.b; g (m.py:7), which it calls{unseen.format("call")}, writes them; ... -> '
        f'{step.format("P.a")}', 193)
    shown, width = _moved_said('set_default_model no longer writes ModelPreferences.default_model, '
                               'ModelPreferences.default_source; _apply_default_model (src/m.py:7), which it calls'
                               f'{unseen.format("call")}, writes them; 1 other writer, 1 reader (untyped reads not '
                               'counted)', 'ModelPreferences.default_model', 'src/m.py:7')
    assert shown == ('impact: set_default_model no longer writes ModelPreferences.default_model, '
                     'ModelPreferences.default_source; _apply_default_model (m.py:7), which it calls'
                     f'{unseen.format("call")}, writes them; ... -> {step.format("ModelPreferences.default_model")}') \
        and width > signals.WIDTH, shown


def test_a_line_of_copies_that_take_different_parameters_never_cuts_inside_a_signature_or_a_return_type():
    """A compact advisory preserves whole types and signatures; red and full views keep every word."""
    service = 'backend/src/services/org-unit.service.ts:orgUnitService.canViewOrgUnit'
    registry = 'backend/src/services/org-unit-reference-registry.ts:listVisibleOrgUnitReferences'
    planning = 'frontend/src/components/planning/ProjectPlanningContent.tsx:visibleOrgUnits'
    shown = {service: 'org-unit.service.ts:orgUnitService.canViewOrgUnit',
             registry: 'org-unit-reference-registry.ts:listVisibleOrgUnitReferences',
             planning: 'ProjectPlanningContent.tsx:visibleOrgUnits'}

    def said(signatures, kind='red'):
        text, step = signals.copies_parameters(signatures)
        subject = 'same ORG_UNIT_SCOPE disagreed at task start: ' if kind == 'before' else 'same ORG_UNIT_SCOPE: '
        line = Line(kind, 'same:ORG_UNIT_SCOPE', signals.PARAMETERS, subject + text,
                    signals.BEFORE_STEP if kind == 'before' else step, tuple(place for place, _ in signatures))
        whole = _block([line], everything=True)[1]
        assert whole == f'{kind}: {line.text} -> {line.step}'.replace(service, shown[service]).replace(
            registry, shown[registry]).replace(planning, shown[planning])
        compact = _block([line])[1]
        if kind == 'red':
            assert compact == whole
        else:
            paths = tuple(value.partition(':')[0] for value in shown.values())
            assert signals._width(compact, paths) <= signals.WIDTH, compact
            # One advisory cut to fit ends with the pointer and no omitted-item count.
            assert 'take different parameters' in compact and compact.endswith('... more: ' + signals.MORE), compact
        names = {path.partition(':')[0]: place.partition(':')[0] for path, place in shown.items()}
        return signals._said(line, names, cap=True)
    tail = 'take different parameters -> ' + signals.PARAMETERS_STEP
    # the longest return type gives way whole; the other stays
    assert said([(service, '(user, orgUnit): boolean'), (registry, '(user, orgUnits): OrgUnitReference[]')]) == (
        'red: same ORG_UNIT_SCOPE: org-unit.service.ts:orgUnitService.canViewOrgUnit(user, orgUnit): boolean and '
        f'org-unit-reference-registry.ts:listVisibleOrgUnitReferences(user, orgUnits) {tail}')
    # The longer factual before step still leaves the shorter type and both parameter lists intact.
    assert said([(service, '(user, orgUnit): boolean'), (registry, '(user, orgUnits): OrgUnitReference[]')], 'before') == (
        'before: same ORG_UNIT_SCOPE disagreed at task start: org-unit.service.ts:orgUnitService.canViewOrgUnit(user, '
        'orgUnit): boolean and org-unit-reference-registry.ts:listVisibleOrgUnitReferences(user, orgUnits) '
        'take different parameters -> there at task start; yours to change if your task is about it')
    # a return type that holds the words between the copies (`, `, ` and `) gives way whole too, and the next one
    # where the line is still too long
    assert said([(service, '(user, orgUnit): Promise<boolean>'),
                 (registry, "(user, orgUnits, options): Promise<Map<'view and edit', OrgUnitReference[]>>")]) == (
        'red: same ORG_UNIT_SCOPE: org-unit.service.ts:orgUnitService.canViewOrgUnit(user, orgUnit) and '
        f'org-unit-reference-registry.ts:listVisibleOrgUnitReferences(user, orgUnits, options) {tail}')
    # then the parameter lists, all of them; the copies' names stay
    long = [(service, '(authenticatedUser, orgUnitWithMembers): Promise<boolean>'),
            (registry, '(authenticatedUser, orgUnitsWithMembers, includeArchived): Promise<OrgUnitReference[]>')]
    assert said(long) == ('red: same ORG_UNIT_SCOPE: org-unit.service.ts:orgUnitService.canViewOrgUnit and '
                          f'org-unit-reference-registry.ts:listVisibleOrgUnitReferences {tail}')
    # A rule bound to their anchor also keeps both signatures in its red evidence.
    text, _ = signals.copies_parameters(long)
    rule = Line('red', 'rule:SCOPE', 'SCOPE', 'rule SCOPE: same anchor ORG_UNIT_SCOPE: ' + text,
                'inspect rule tests/intent/scope_rule.py:3 and correct its source, binding or regression rows',
                ('tests/intent/scope_rule.py:3', service, registry))
    assert _block([rule], everything=True)[1] == (
        'red: rule SCOPE: same anchor ORG_UNIT_SCOPE: '
        f'org-unit.service.ts:orgUnitService.canViewOrgUnit{long[0][1]} and '
        f'org-unit-reference-registry.ts:listVisibleOrgUnitReferences{long[1][1]} take different parameters '
        '-> inspect rule scope_rule.py:3 and correct its source, binding or regression rows')
    # Review of 5.1 (FT2 open 1): a parenthesis inside a quoted default (a Python copy's parameters as a comparison
    # spells them) closes no parameter list; the line was cut in its middle, inside the signature and into `take`
    for default in ("label=')'", "label='it\\'s )'", 'label="("'):
        assert said([(service, f'(user, {default}, orgUnit): Promise<boolean>'),
                     (registry, '(user, orgUnits): Promise<OrgUnitReference[]>')]) == (
            f'red: same ORG_UNIT_SCOPE: org-unit.service.ts:orgUnitService.canViewOrgUnit(user, {default}, orgUnit) and '
            f'org-unit-reference-registry.ts:listVisibleOrgUnitReferences(user, orgUnits) {tail}')
    # of more than three copies three are named, the others counted, as before
    assert said([(service, '(user, orgUnit): boolean'), (registry, '(user, orgUnits): OrgUnitReference[]'),
                 (planning, '(orgUnits, user): OrgUnit[]'), ('x/a.ts:f', '(a)'), ('x/b.ts:g', '(b)')], 'before') == (
        'before: same ORG_UNIT_SCOPE disagreed at task start: org-unit.service.ts:orgUnitService.canViewOrgUnit, '
        'org-unit-reference-registry.ts:listVisibleOrgUnitReferences, '
        'ProjectPlanningContent.tsx:visibleOrgUnits and 2 other copies take different parameters -> '
        'there at task start; yours to change if your task is about it')


def test_a_single_not_compared_item_keeps_its_name_and_place_and_its_reasons_give_way_first():
    """H4-3: one not compared item whose own text besides its paths and places was longer than about 125 characters
    lost its name and place (`not compared: 1 function (not reached by any test) -> not a failure`). Its reasons give
    way first, then its text before its place, in the middle; the place stays whole and the line keeps WIDTH."""
    calendar = 'frontend/src/components/calendars/AbsenceCalendarCard.tsx:134'
    def line(subject, reason):      # the function is named `subject` (the block names a function by its own name)
        said = _block([signals.not_compared(f'{subject} ({calendar})', [reason], function=f'tsx/AbsenceCalendarCard:{subject}',
                                            places=(calendar,))])[1]
        assert len(said.replace('AbsenceCalendarCard.tsx', '')) <= signals.WIDTH, said
        return said
    said = line('Q' * 230, 'not reached by any test')
    assert said.startswith('not compared: QQQ') and '...' in said and said.endswith(
        'QQQ (AbsenceCalendarCard.tsx:134) (not reached by any test) -> not a failure') \
        and len(said.replace('AbsenceCalendarCard.tsx', '')) == signals.WIDTH, said
    # A long reason gives way before the name, down to REASONS_KEPT characters; then the name gives way too.
    name = 'ISO_WEEK_NUMBER_OF_THE_CONFIGURED_CALENDAR_YEAR_' * 2
    said = line(name, 'uses imported or mutable binding ' + 'x' * 150)
    assert said.startswith(f'not compared: {name} (AbsenceCalendarCard.tsx:134) (uses imported or mutable bind') \
        and said.endswith('x...) -> not a failure') and len(said.replace('AbsenceCalendarCard.tsx', '')) == signals.WIDTH, said
    said = line(name * 2, 'uses imported or mutable binding ' + 'x' * 150)
    reason = said.rpartition(' (')[2].removesuffix(') -> not a failure')
    assert said.startswith('not compared: ISO_WEEK') and '...' in said.partition(' (Absence')[0] \
        and ' (AbsenceCalendarCard.tsx:134) (' in said and len(reason) == signals.REASONS_KEPT \
        and len(said.replace('AbsenceCalendarCard.tsx', '')) == signals.WIDTH, said
    assert line('ISO_WEEK_NUMBER', 'not reached by any test') == (
        'not compared: ISO_WEEK_NUMBER (AbsenceCalendarCard.tsx:134) (not reached by any test) -> not a failure')


def test_every_line_of_a_block_has_one_of_the_shapes_and_flowguard_text_is_ascii():
    import random
    generator = random.Random(43)
    for _ in range(60):
        lines = []
        for number in range(generator.randrange(0, 40)):
            kind = generator.choice(signals.KINDS)
            places = tuple(f'src/{generator.choice("ab")}/f{generator.randrange(4)}.py:fn' for _ in range(generator.randrange(0, 6)))
            text = generator.choice(['subject: x', 'rule R: ' + 'y' * generator.randrange(0, 400), 'a\nb', 'café 会员'])
            lines.append(Line(kind, f'n{number}', generator.choice(['', 'm:f']), text + ' ' + ' '.join(places),
                              generator.choice(['', 'step']), places, ('why',)))
        for everything in (False, True):
            block = _block(lines, everything=everything)
            assert all(SHAPE.match(line) for line in block), block
            frame = [line for line in block if 'caf' not in line and '会' not in line]
            assert all(line.isascii() for line in frame), frame


def test_same_name_copies_are_worded_for_the_43_lines_without_choosing_a_copy():
    same = lambda left, right: left == right
    assert signals.copy_says([('a.py:f', 52), ('b.py:g', 53)], same, signals.value_text) == (
        'a.py:f returns 52, b.py:g returns 53', 'decide which copy is right, then make the other agree')
    assert signals.copy_says([('a.py:f', True), ('b.py:g', True), ('c.py:h', False)], same, signals.value_text, total=4) == (
        'a.py:f and b.py:g return True, c.py:h returns False; 1 other copy has no result for this input',
        'decide which copy is right, then make the others agree')
    assert signals.copy_says([('c.py:h', 'x'), ('a.py:f', 'y')], same, signals.value_text, owner='a.py:f',
                             apart=[('b.py:g', 'n=2')]) == (
        "the reference a.py:f returns 'y', c.py:h returns 'x'; b.py:g differs from the reference on n=2",
        'make c.py:h agree with the reference')
    issue = signals.copies_issue('WEEKS', [('year=2026', 'a.py:f returns 52, b.py:g returns 53', 'decide', {frozenset(('a.py:f', 'b.py:g'))})],
                                 [('year=2025', 'b.py:g returns 52, a.py:f returns 53', 'decide', {frozenset(('a.py:f', 'b.py:g'))})],
                                 places=['a.py:f', 'b.py:g'], files={'a.py', 'b.py'})
    assert issue.parts[0] == ('a.py:f|b.py:g', ('a.py:f', 'b.py:g'), 'on year=2026: a.py:f returns 52, b.py:g returns 53', 'decide')
    assert issue.parts[1][1] == ('b.py:g', 'a.py:f') and issue.fresh == frozenset({'a.py:f|b.py:g'})
    lines, _ = signals.deliver([issue], touched_functions={'a.py:f|b.py:g'}, touched_files=())
    assert [(line.kind, line.text) for line in lines] == [
        ('red', 'same WEEKS: on year=2026: a.py:f returns 52, b.py:g returns 53')]
    old = signals.copies_issue('WEEKS', [], [('year=2025', 'b.py:g returns 52, a.py:f returns 53', 'decide', {frozenset(('a.py:f', 'b.py:g'))})],
                               places=['a.py:f', 'b.py:g'])
    lines, _ = signals.deliver([old], touched_functions={'a.py:f|b.py:g'}, touched_files=())
    assert [(line.kind, line.text, line.step) for line in lines] == [
        ('before', 'same WEEKS disagreed at task start on year=2025: b.py:g returns 52, a.py:f returns 53',
         'there at task start; yours to change if your task is about it')]


def test_an_old_rule_finding_is_before_with_the_before_step_and_its_own_step_in_its_detail_where_its_files_are_touched():
    """Review of 5.1 (FT3 open 0): a rule's red that is its anchor's copies taking the different parameters they took at
    the task start is old (`Engine.anchor_errors`): its line is before, reads on after a colon as the copies' before line
    does, and is touched where the rule's file or a copy's file is.
    Review of 5.1 (FT4 nit 0, R99, R101): its line ended with the rule's own step, `-> inspect rule scope_rule.py:3 and
    correct its source, ...`, beside `-> there at task start; yours to change if your task is about it` on the copies' line: one old fact with
    two steps, one of which asks the agent to correct a rule for a fact his task did not touch. It ends with
    BEFORE_STEP as every before line does; the rule's step stays first in its detail, as a copies line keeps its own."""
    what = ('same anchor PROJECT_SCOPE: scope.py:can_view(user, project) and scope.py:visible_projects(user, projects) '
            'take different parameters')
    step = 'inspect rule scope_rule.py:3 and correct its source, binding or regression rows'
    issue = signals.finding('rule', 'rule:SCOPE', 'rule SCOPE', [what], step, places=('scope_rule.py:3', 'scope.py:can_view'),
                            files=('tests/intent/scope_rule.py', 'scope.py'), detail=[step], fresh=False)
    lines, _ = signals.deliver([issue], touched_functions=(), touched_files={'scope.py'})
    assert [(line.kind, line.text, line.step, line.detail) for line in lines] == [
        ('before', f'rule SCOPE was broken at task start: {what}', 'there at task start; yours to change if your task is about it', (step,))], lines
    assert signals.deliver([issue], touched_functions=(), touched_files={'other.py'})[0] == []
    assert [line.kind for line in signals.deliver([issue], touched_functions=(), touched_files=(), everything=True)[0]] == [
        'before']
    # this change's: red, as every rule's red
    fresh = signals.finding('rule', 'rule:SCOPE', 'rule SCOPE', [what], step, places=('scope_rule.py:3',))
    assert [(line.kind, line.text, line.step) for line in signals.deliver([fresh], touched_functions=(), touched_files=())[0]] == [
        ('red', f'rule SCOPE: {what}', step)]


def test_four_or_more_same_name_copies_name_three_and_count_the_others_where_they_belong():
    """A line names at most three places: of four or more copies the others are counted in the group of their answer,
    never cut out of a `who returns what` clause (that left another copy's answer pinned on a place); every copy is
    in the finding's detail."""
    same = lambda left, right: left == right
    four = [(f'limits.py:{name}', value) for name, value in (('chart', 1), ('calendar', 2), ('report', 3), ('export', 4))]
    five = [(f'limits.py:{name}', value) for name, value in
            (('chart', 1), ('calendar', 1), ('report', 2), ('export', 2), ('summary', 3))]
    assert signals.copy_says(four, same, signals.value_text) == (
        'limits.py:chart returns 1, limits.py:calendar returns 2, limits.py:report returns 3, 1 other copy returns 4',
        'decide which copy is right, then make the others agree')
    assert signals.copy_says(five, same, signals.value_text)[0] == (
        'limits.py:chart and limits.py:calendar return 1, limits.py:report and 1 other copy return 2, 1 other copy returns 3')
    assert signals.copy_says(five, same, signals.value_text, limit=None)[0] == (
        'limits.py:chart and limits.py:calendar return 1, limits.py:report and limits.py:export return 2, limits.py:summary returns 3')
    # the reference first; the step names the copies the text names and counts the rest
    assert signals.copy_says(five, same, signals.value_text, owner='limits.py:report', apart=[('limits.py:export', 'days=2')]) == (
        'the reference limits.py:report returns 2, limits.py:chart and limits.py:calendar return 1, 1 other copy returns 3; '
        '1 other copy differs from the reference on other inputs',
        'make limits.py:chart, limits.py:calendar and 1 other copy agree with the reference')
    places = [place for place, _ in five]
    lines = signals.copy_lines([('days=1', five)], same, signals.value_text, total=5, words=signals.copy_says)
    issue = signals.copies_issue('LIMIT', lines, [], places=places, files={'limits.py'})
    found, _ = signals.deliver([issue], touched_functions=(), touched_files=())
    assert _block(found)[1:] == [
        'red: same LIMIT: on days=1: limits.py:chart and limits.py:calendar return 1, limits.py:report and 1 other copy return 2, '
        '1 other copy returns 3 -> decide which copy is right, then make the others agree'], found
    assert found[0].detail == ('copies: ' + ', '.join(places),), found


def test_a_changed_line_shows_the_smallest_changed_input_and_how_many_differ():
    line = signals.changed_line('STANDING', 'policy:standing', 'shop/policy.py', 3,
                                [({'days': 9}, False, True), ({'days': 5}, False, True), ({'days': 7}, 'x', {'raises': 'ValueError: no'})], 12)
    assert (line.kind, line.name, line.function, line.text, line.step, line.places) == (
        'changed', 'changed:policy:standing', 'policy:standing',
        'STANDING (shop/policy.py:3): (days=5) was False, now True; 3/12 inputs differ; 1 of them returned before and raises now',
        'if you meant it, say so', ('shop/policy.py:3',))
    # the detail holds the other inputs: the one the line shows is not printed twice (5.0.1 listed every input there)
    assert line.detail == ('(days=9) was False, now True', "(days=7) was 'x', now raises ValueError: no")
    assert signals.changed_line('late', 'm:late', 'm.py', 0, [({}, 1, 2)], 1, why='its code changed').detail == \
        ('no flowguard comment: compared because its code changed',)
    assert signals.changed_line('late', 'm:late', 'm.py', 0, [({}, 1, 2)], 1).detail == ()    # a comment


def test_a_changed_line_takes_list_and_dict_inputs():
    """A recorded input is any JSON value: lists and dicts are compared by their JSON (equal JSON is one value),
    never hashed."""
    rows = [({'items': [5], 'order': {'b': 1, 'a': 2}}, 5, 6), ({'items': [1, 2], 'order': {'a': 2, 'b': 1}}, 3, 4),
            ({'items': [1, 2], 'order': {'a': 1}}, 3, 5)]
    line = signals.changed_line('TOTAL', 'calc:total', 'calc.py', 2, rows, 3)
    assert line.text == 'TOTAL (calc.py:2): (items=[1, 2], order={"a": 1}) was 3, now 5; 3/3 inputs differ', line
    assert line.detail[0] == '(items=[5], order={"a": 2, "b": 1}) was 5, now 6', line


SNAPSHOTS = [   # Planning Tool's G54: parseSnapshotConfig gained one key, the others kept their values
    ({'text': '{"baseline":"b1","reportVersion":2,"version":3}'}, {'baseline': 'b1', 'reportVersion': 2, 'version': 3},
     {'baseline': 'b1', 'demandPeriodConvention': 'legacy-half-open', 'reportVersion': 2, 'version': 3}),
    ({'text': '{"version":4}'}, {'baseline': 'none', 'reportVersion': 1, 'version': 4},
     {'baseline': 'none', 'demandPeriodConvention': 'legacy-half-open', 'reportVersion': 1, 'version': 4}),
    ({'text': '{"version":5,"inclusive":true}'}, {'baseline': 'none', 'reportVersion': 1, 'version': 5},
     {'baseline': 'none', 'demandPeriodConvention': 'inclusive', 'reportVersion': 1, 'version': 5})]


def test_a_changed_dict_result_names_the_keys_that_changed_and_keeps_its_full_values_in_the_detail():
    # PTW-G54-2: 5.0.1 printed both results as whole JSON, and the block cut their middles to the same text:
    # `... was {"baseline": "b1...2, "version": 3}, now {"baseline": "b1...2, "version": 3}; 3/3 inputs differ`.
    line = signals.changed_line('parseSnapshotConfig', 'src/snapshot:parseSnapshotConfig', 'src/snapshot.ts', 1, SNAPSHOTS, 3,
                                why='its code changed')
    assert line.text == ("parseSnapshotConfig (src/snapshot.ts:1): (text='{\"baseline\":\"b1\",\"reportVersion\":2,\"version\":3}') "
                         "now adds demandPeriodConvention='legacy-half-open' (3 other keys equal); 3/3 inputs differ"), line
    [compact] = _block([line])[1:]
    assert "demandPeriodConvention='legacy-half-open'" in compact and '3/3 inputs differ' in compact, compact
    assert signals._width(compact, ('snapshot.ts',)) <= signals.WIDTH, compact
    # one finding cut to fit: it ends with `...` and the pointer, never a count (a cut finding read `+1 more`)
    assert compact.endswith('... more: ' + signals.MORE), compact
    # each input's full values once: the shown input's without its inputs, every other one with its own keys
    assert line.detail == (
        'in full: was {"baseline": "b1", "reportVersion": 2, "version": 3}, now {"baseline": "b1", "demandPeriodConvention": '
        '"legacy-half-open", "reportVersion": 2, "version": 3}',
        "(text='{\"version\":4}') now adds demandPeriodConvention='legacy-half-open' (3 other keys equal); in full: was "
        '{"baseline": "none", "reportVersion": 1, "version": 4}, now {"baseline": "none", "demandPeriodConvention": '
        '"legacy-half-open", "reportVersion": 1, "version": 4}',
        "(text='{\"version\":5,\"inclusive\":true}') now adds demandPeriodConvention='inclusive' (3 other keys equal); in "
        'full: was {"baseline": "none", "reportVersion": 1, "version": 5}, now {"baseline": "none", "demandPeriodConvention": '
        '"inclusive", "reportVersion": 1, "version": 5}',
        'no flowguard comment: compared because its code changed'), line.detail


def test_the_keys_of_a_changed_result_are_named_by_their_path_and_compared_by_their_json():
    def said(old, new):
        return signals.changed_line('f', 'm:f', 'm.py', 1, [({'x': 1}, old, new)], 1).text.removeprefix('f (m.py:1): (x=1) ')
    # a key removed, one changed, nested keys as dotted paths and list items by index; key order is no difference
    assert said({'legacy': True, 'reportVersion': 1, 'version': 3}, {'version': 3, 'reportVersion': 2}) == \
        'now removes legacy, changes reportVersion from 1 to 2 (1 other key equal); 1/1 inputs differ'
    assert said({'summary': {'total': 3, 'days': [1, 2]}, 'rows': [{'b': 'x'}, {'b': 'y'}]},
                {'rows': [{'b': 'x'}, {'b': 'z'}], 'summary': {'days': [1, 2], 'total': 4}}) == \
        "now changes rows[1].b from 'y' to 'z' and summary.total from 3 to 4 (2 other keys equal); 1/1 inputs differ"
    # a list of dicts as long as before, item by item; at most three keys named, the others counted
    assert said([{'id': 'a', 'value': 4}], [{'id': 'a', 'value': 6}]) == \
        'now changes [0].value from 4 to 6 (1 other key equal); 1/1 inputs differ'
    assert said({'a': 1, 'b': 1, 'c': 1, 'd': 1, 'e': 1}, {'a': 2, 'b': 2, 'c': 2, 'd': 2, 'e': 1, 'f': None}) == \
        'now adds f=None, changes a from 1 to 2 and b from 1 to 2 (2 more keys differ, 1 other key equal); 1/1 inputs differ'
    # JSON tells 1 from 1.0 and from True, and NaN equals NaN, as the whole values were compared; a key that is no
    # name is quoted, and a ` -> ` keeps the line's one step
    assert said({'n': 1, 'm': 1, 'nan': float('nan')}, {'n': 1.0, 'm': True, 'nan': float('nan')}) == \
        'now changes m from 1 to True and n from 1 to 1.0 (1 other key equal); 1/1 inputs differ'
    assert said({'a b': 'x -> y'}, {'a b': 'x'}) == "now changes [\"a b\"] from 'x -\\u003e y' to 'x'; 1/1 inputs differ"
    # any other pair keeps its whole values: a scalar, a raised exception, lists of other lengths or of other values,
    # and two dicts that differ only where they are spelled alike (vitest's undefined and null are both None)
    for old, new in ((1, 2), ([{'a': 1}], [{'a': 1}, {'a': 2}]), ([1, 2], [1, 3]),
                     ({'a': None}, {'a': None}), ({'a': 1}, [{'a': 1}])):
        assert said(old, new) == f'was {signals.value_text(old)}, now {signals.value_text(new)}; 1/1 inputs differ', (old, new)
    assert said({'a': 1}, {'raises': 'ValueError: no'}) == (
        'was {"a": 1}, now raises ValueError: no; 1/1 inputs differ; 1 of them returned before and raises now')


def test_a_pytest_run_whose_changed_function_takes_a_list_prints_and_keeps_its_changed_line(tmp_path):
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    from tests.intent_engine._cli_fixture import block, last
    policy = _project(tmp_path, '''
        # flowguard: same TOTAL
        def total(items: list) -> int:
            return sum(items)
    ''', '''
        from policy import total
        def test_total():
            assert total([1, 2]) >= 3 and total([5]) >= 5
    ''')
    policy.write_text(policy.read_text().replace('sum(items)', 'sum(items) + 1'))
    result = _run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    changed = 'changed: total (policy.py:2): (items=[1, 2]) was 3, now 4; 2/2 inputs differ -> if you meant it, say so'
    assert block(result)[1:] == [changed], result.stdout
    assert changed in last(tmp_path).splitlines()


def test_a_pytest_run_whose_changed_function_returns_a_list_of_dicts_names_the_keys_that_changed(tmp_path):
    # PTW-G54-2 in Python: the rows a function returns gain a key; the line names it item by item, `show --last` keeps
    # each input's full values once.
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    from tests.intent_engine._cli_fixture import block, last
    policy = _project(tmp_path, '''
        # flowguard: same HOURS
        def hours(days: list) -> list:
            return [{'day': day, 'hours': 8} for day in days]
    ''', '''
        from policy import hours
        def test_hours():
            assert len(hours(['mon', 'tue'])) == 2 and hours(['sun'])[0]['day'] == 'sun'
    ''')
    policy.write_text(policy.read_text().replace("'hours': 8}", "'hours': 8, 'unit': 'h'}"))
    result = _run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    changed = ('changed: hours (policy.py:2): (days=["mon", "tue"]) now adds [0].unit=\'h\' and [1].unit=\'h\' '
               '(4 other keys equal); 2/2 inputs differ -> if you meant it, say so')
    assert block(result)[1:] == [changed], result.stdout
    shown = last(tmp_path).splitlines()
    assert shown[shown.index(changed) + 1:][:3] == [
        '    in full: was [{"day": "mon", "hours": 8}, {"day": "tue", "hours": 8}], now [{"day": "mon", "hours": 8, "unit": "h"}, '
        '{"day": "tue", "hours": 8, "unit": "h"}]',
        '    (days=["sun"]) now adds [0].unit=\'h\' (2 other keys equal); in full: was [{"day": "sun", "hours": 8}], now '
        '[{"day": "sun", "hours": 8, "unit": "h"}]',
        '    at policy.py:2'], shown


def _entry_point(root, *arguments, vitest=None):
    """(exit code, stdout, stderr) of one real run in `root`: pytest (no arguments), `python -m flowguard ARGUMENTS`
    (check, check --static) or, with `vitest` (the vitest home folder), `vitest run`; escapes decoded, and the
    colours vitest writes where it detects CI removed."""
    import os
    import subprocess
    import sys
    from tests.intent_engine import _cli_fixture
    from tests.intent_engine.test_default_runtime_signals import _run
    from tests.intent_engine.test_vitest_adapter import ANSI, _environment, _tool
    if vitest is not None:
        result = subprocess.run([_tool('node'), str(vitest / 'node_modules/vitest/vitest.mjs'), 'run'], cwd=root,
                                capture_output=True, encoding='utf-8', timeout=600, env=_environment())
    elif arguments:
        result = subprocess.run([sys.executable, '-c', _cli_fixture._BOOT, _cli_fixture.SOURCE, 'unused-marker', '', '--root',
                                 str(root), *arguments], cwd=root, capture_output=True, encoding='utf-8', timeout=300,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8'))
    else:
        result = _run(root)
    clean = lambda text: _cli_fixture.display_text(ANSI.sub('', text))
    return result.returncode, clean(result.stdout), clean(result.stderr)


def _shaped(stdout, stderr):
    """The block a run printed last on stdout, after asserting design 4.7's shapes over a real run: every line is the
    first line, one of the kinds or `+N more:`, with at most one ` -> ` (before its step); nothing follows it on
    stdout; no `deprecated:` notice is said (5.0 removed what 4.3 announced: a removed spelling is a red line)."""
    lines = stdout.splitlines()
    start = max(index for index, line in enumerate(lines) if _re.match(r'FlowGuard \d+\.\d+ \(', line))
    block = lines[start:]
    assert all(SHAPE.match(line) and line.count(' -> ') <= 1 for line in block), block
    assert not any('deprecated' in line for line in lines), lines
    assert not any(line.startswith('deprecated: ') for line in stderr.splitlines()), stderr
    return block


def _counted(root, block):
    """{(kind, finding name): lines} of the run `show --last` keeps (the newest slot: pytest's, check's and check
    --static's, or the vitest package's), whose first line counts findings before the budget."""
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    from collections import Counter
    last = cache.read_runs(load_config(root))[0]
    assert last['title'] == block[0], (last['title'], block)
    from flowguard.intent.signals import NOT_CHECKED
    # the `not checked in this run` line says what the run did not judge; the first line counts findings only
    kinds = Counter(line['kind'] for line in last['lines'] if line['kind'] != NOT_CHECKED)
    counts = block[0].partition('): ')[2].partition('; ')[0]          # Finding counts precede the note and seconds.
    said = {kind: int(number) for number, kind in _re.findall(r'(\d+) (known fixed\?|not compared|[a-z]+)', counts)}
    assert said == {kind: kinds[kind] for kind in [*kinds, 'red'] if kinds[kind] or kind == 'red'}, (said, kinds)
    return Counter((line['kind'], line['name']) for line in last['lines'])


def _alike(seen, situations):
    """Each situation (a finding name) has the same kinds and counts in every entry point that can see it, and is
    there: `situations` {name: the entry points that see it}."""
    for name, runs in situations.items():
        found = {run: sorted((kind, number) for (kind, other), number in seen[run].items() if other == name) for run in runs}
        assert len(set(map(tuple, found.values()))) == 1 and all(found.values()), (name, found)


def test_every_block_line_has_one_shape_and_each_entry_point_counts_a_situation_alike(tmp_path):
    """Design 4.7 over real runs of one change through pytest, check and check --static: every line of each block
    has one of the shapes and at most one ` -> `; the block is the last thing on stdout and no `deprecated:` notice
    is said; the first line counts each kind of the run's lines; and a situation each of them can see (a pair this
    change broke, the field impact of that write, a 4.2 spelling 5.0 removed: all three; copies this change made
    disagree and a function whose recorded call now answers otherwise: the two that run the tests) is the same kind,
    as often, in each."""
    from tests.intent_engine._cli_fixture import last
    from tests.intent_engine.test_default_runtime_signals import _project
    root = tmp_path / 'copies'
    policy = _project(root, """
        import sqlite3
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= 3
        # flowguard: same LATE_FEE
        def late_fee(days: int) -> int:
            return days * 2
        # flowguard: sensor AVAILABLE
        def available(db: sqlite3.Connection, stock: int) -> bool:
            return stock > 0
        # flowguard: together account.status account.changed
        def close(db):
            db.execute("UPDATE account SET status = 'closed', changed = 1")
    """, """
        import sqlite3
        from policy import standing, preview, late_fee, available
        def test_native():
            assert standing(0) and preview(0) and late_fee(2) in (4, 6)
            with sqlite3.connect(':memory:') as db:
                assert available(db, 1)
    """, rule="""
        from flowguard.intent import rule, row
        @rule('STANDING_RULE', decides='standing', fields={'days': int}, anchor='STANDING',
              source='doc policy.txt "At most three days."')
        def STANDING_RULE(days):
            return days <= 3
        STANDING_RULE.rows(row(days=4, expect=False, why='the fourth day must remain refused'))
    """)
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 7', 1).replace('days * 2', 'days * 3')
                      .replace('stock > 0', 'stock >= 0').replace(', changed = 1', ''))
    seen = {}
    for run in ('pytest', 'check', 'check --static'):
        code, stdout, stderr = _entry_point(root, *([] if run == 'pytest' else run.split()))
        block = _shaped(stdout, stderr)
        assert code == 1, (run, stdout, stderr)
        # the 4.2 spelling the project uses (`sensor`) is red at its line with its rewrite, in each entry point
        comment = 'red: comment policy.py:11: sensor was removed in 5.0 -> write # flowguard: same AVAILABLE'
        assert comment in block and comment in last(root), (run, block)
        seen[run] = _counted(root, block)
    assert {'red', 'changed', 'impact', 'not compared'} <= {kind for kind, _ in seen['pytest']}, seen
    every, tests = ('pytest', 'check', 'check --static'), ('pytest', 'check')
    _alike(seen, {'pair:account.status>account.changed': every, 'impact:policy:close': every,
                  'comment:policy.py:11:removed': every, 'same:STANDING': tests, 'changed:policy:late_fee': tests})


def test_a_vitest_block_has_the_shapes_and_counts_the_map_checks_as_check_and_check_static_do(vitest_home):
    """The same over a TypeScript change through check --static, check and a real vitest run, whose block joins the
    map checks of its static test: two declarations this change made differ (all three), copies it made disagree
    and a changed function's recorded call (vitest alone runs the TypeScript)."""
    from tests.intent_engine.test_vitest_adapter import VITEST, _commit, _flowguard
    root = vitest_home / 'shapes'
    _commit(root, {
        'package.json': '{"name":"shapes","private":true,"type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': "export type Kind = 'a' | 'b';\n// flowguard: same LIMIT\nexport function over(x: number): boolean {\n  return x > 3;\n}\n",
        'src/b.ts': "export type Kind = 'a' | 'b';\n// flowguard: same LIMIT\nexport const enough = (x: number): boolean => x > 3;\n",
        'tests/app.test.ts': ("import { it, expect } from 'vitest';\nimport { over } from '../src/a';\nimport { enough } from '../src/b';\n"
                              "it('real', () => { expect(over(4)).toBe(true); expect(typeof enough(4)).toBe('boolean'); });\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    other = root / 'src/b.ts'
    other.write_text(other.read_text(encoding='utf-8').replace("'a' | 'b';", "'a' | 'b' | 'c';").replace('x > 3', 'x > 4'),
                     encoding='utf-8', newline='\n')
    seen = {}
    for run in ('check --static', 'check', 'vitest'):
        code, stdout, stderr = (_entry_point(root, vitest=vitest_home) if run == 'vitest' else _entry_point(root, *run.split()))
        assert code == (run == 'vitest'), (run, stdout, stderr)
        seen[run] = _counted(root, _shaped(stdout, stderr))
    _alike(seen, {'declarations:Kind': ('check --static', 'check', 'vitest'), 'same:LIMIT': ('vitest',),
                  'changed:typescript/src/b.ts:enough': ('vitest',)})


def test_the_block_follows_pytests_summary_with_every_reporter_option_and_after_an_interrupt(tmp_path):
    """Design 4.7 (D25): the block prints after pytest's own summary line, also with --no-summary, without the
    terminal reporter (-p no:terminal, which prints nothing else) and when a test interrupts the run."""
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    changed = 'changed: late_fee (policy.py:2): (days=2) was 4, now 6; 1/1 inputs differ -> if you meant it, say so'
    policy = _project(tmp_path / 'p', '# flowguard: same LATE_FEE\ndef late_fee(days: int) -> int:\n    return days * 2\n', '''
        from policy import late_fee
        def test_fee():
            assert late_fee(2) in (4, 6)
    ''')
    policy.write_text(policy.read_text().replace('days * 2', 'days * 3'))
    import subprocess
    import sys
    from tests.intent_engine._cli_fixture import SOURCE
    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))'
    for options in ((), ('--no-summary',), ('-p', 'no:terminal')):
        result = _run(tmp_path / 'p', *options) if 'no:terminal' not in options else subprocess.run(   # -q needs the reporter
            [sys.executable, '-c', bootstrap, SOURCE, '-p', 'flowguard.intent.plugin', *options], cwd=tmp_path / 'p',
            capture_output=True, text=True, timeout=60)
        lines = result.stdout.splitlines()
        start = next(index for index, line in enumerate(lines) if line.startswith('FlowGuard '))
        recorded = ', recorded by this run' if not options else ''
        heading = rf'FlowGuard {_re.escape(VERSION)} \(since [0-9a-f]{{7}}{recorded}\): 0 red, 1 changed; \d+\.\d s'
        assert result.returncode == 0 and _re.fullmatch(heading, lines[start]) and lines[start + 1:] == [changed], (options, lines)
        if 'no:terminal' in options:
            assert lines == lines[start:start + 2], lines            # nothing else prints
        else:
            assert _re.match(r'1 passed in ', lines[start - 1]), lines  # right after pytest's summary line
    (tmp_path / 'p/tests/test_stop.py').write_text('def test_stop():\n    raise KeyboardInterrupt\n', encoding='utf-8')
    result = _run(tmp_path / 'p')
    lines = result.stdout.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith('FlowGuard '))
    assert result.returncode == 2 and lines[start + 1:] == [
        'tests: 1 of 2 selected ran, 0 failed -> run the full suite before reporting the tests as passed', changed], lines
    assert any('KeyboardInterrupt' in line for line in lines[:start]) and _re.search(r'\d+ passed in ', lines[start - 1]), lines


def _pemel_mod(root):
    """PEMEL Studio's shape (2026-11-23): app/mod.py edited after the task start, three tests of it in tests/test_a.py, and
    a conftest whose hook or test stops the session as MODE says."""
    from tests.intent_engine.test_static_check import _commit
    from tests.intent_engine.test_default_runtime_signals import _git
    _commit(root, {
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
        'app/__init__.py': '',
        'app/mod.py': 'def head():\n    return 1\n\n\n# flowguard: same AREA\ndef area(w, h):\n    return w * h\n\n\n'
                      'def tail(x):\n    return x + 1\n',
        'conftest.py': """
            import os


            def pytest_runtest_logreport(report):
                if os.environ.get('MODE') == 'internal' and report.nodeid.endswith('test_two') and report.when == 'teardown':
                    raise RuntimeError('a plugin hook failed')
        """,
        'tests/test_a.py': """
            import os
            from app.mod import area


            def test_one():
                assert os.environ.get('MODE') != 'fail'
                assert area(2, 3) == 6


            def test_two():
                if os.environ.get('MODE') == 'interrupt':
                    raise KeyboardInterrupt
                assert area(2, 2) == 4


            def test_three():
                assert area(1, 1) == 1
        """})
    mod = root / 'app/mod.py'
    mod.write_text(mod.read_text(encoding='utf-8').replace('w * h', 'h * w'), encoding='utf-8')
    return _git(root, 'rev-parse', 'HEAD').strip()[:7]


def test_the_first_line_of_a_pytest_session_that_ended_early_counts_the_tests_that_ran(tmp_path):
    """PEMEL23-1c: a session pytest ended early (INTERNALERROR after 2 of 3 tests, exit 3) printed a plain
    `FlowGuard 5.0 (since 3e4ecdc): 0 red; 0.1 s`: nothing said that the run stopped or that a selected test never ran.
    An internal error, an interrupt and -x each say so in the first line, with the exit the shell sees and how many of
    the selected tests ran; show --last keeps that line. Neither completion nor collection says it ended early.
    Collection records its own mode and that no test ran."""
    import os
    from tests.intent_engine.test_plugin import run
    from tests.intent_engine._cli_fixture import block, last
    head = _pemel_mod(tmp_path)
    untimed = lambda line: line.rpartition('; ')[0]
    first = f'FlowGuard {VERSION} (since {head}): 0 red'
    # the agreement AREA, edited and imported, that the one test -x ran never reached: test_two and test_three, which
    # call it, never ran, so that run is no evidence that no test reaches it (U5 review). It stays counted not compared,
    # its calls not observable in this run, and no run says it is not reached by any test.
    unobserved = 'not compared: area (mod.py:6) (its calls were not observable in this run) -> not a failure'
    uncalled = 'not checked in this run: AREA (mod.py:6) not reached by any test -> run or add a test that calls it'
    for mode, options, code, ran, heading in (
        ('internal', (), 3, 2, f'FlowGuard {VERSION} (since {head}, recorded by this run): 0 red'),
        ('interrupt', (), 2, 1, first),
        ('fail', ('-x',), 1, 1, first + ', 1 not compared'),
    ):
        result = run(tmp_path, '-p', 'no:randomly', *options, env=dict(os.environ, MODE=mode))
        shown = block(result)
        assert result.returncode == code and untimed(shown[0]) == (
            f'{heading}; run ended early (exit {code}): {ran} of 3 selected tests ran, the rest not checked'), (mode, result.stdout)
        assert shown[1].startswith(f'tests: {ran} of 3 selected ran, '), shown
        assert (unobserved in shown[1:]) == (mode == 'fail') and uncalled not in shown[1:], (mode, result.stdout)
        assert untimed(last(tmp_path).splitlines()[2]) == untimed(shown[0]), mode
    environment = {name: value for name, value in os.environ.items() if name != 'MODE'}
    for options in ((), ('--collect-only',)):
        result = run(tmp_path, *options, env=environment)
        shown = block(result)
        assert result.returncode == 0 and untimed(shown[0]) == first and shown[1:] == [], (options, result.stdout)
    assert 'pytest --collect-only: exit 0, no test ran' in last(tmp_path).splitlines()


def test_the_early_end_and_the_completion_policy_count_the_same_tests(tmp_path):
    """skip_policy = "forbid" (and --flowguard-record-tests) fails a session that pytest.exit(returncode=0) ended,
    naming the selected tests that never ran; the first line counts the same tests, and the exit the policy set.

    The edited agreement AREA, which only the tests that never ran call, stays counted not compared, its calls not
    observable in this run (U5 review, round 2). The policy records each test that never ran as failed before the
    report judges the run; the report took those failed readings for tests that ran, so the same block said `run ended
    early (exit 1): 0 of 4 selected tests ran` and `not checked in this run: AREA (mod.py:6) not reached by any test`.
    Whether the run finished is now the first line's own judgement."""
    from tests.intent_engine.test_plugin import run
    head = _pemel_mod(tmp_path)
    (tmp_path / 'tests/test_0.py').write_text('import pytest\n\n\ndef test_exit():\n    pytest.exit("enough", returncode=0)\n',
                                              encoding='utf-8')
    unobserved = 'not compared: area (mod.py:6) (its calls were not observable in this run) -> not a failure'
    for policy, options, guidance, recorded in (     # the first run records the task start
        ('forbid', (), 'this suite allows no skip, expected failure or early exit', ', recorded by this run'),
        ('platform', ('--flowguard-record-tests',), 'selected tests did not finish; do not report this check as passed', ''),
    ):
        (tmp_path / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n[tool.flowguard]\n'
                                                 f'skip_policy = "{policy}"\n', encoding='utf-8')
        result = run(tmp_path, '-p', 'no:randomly', *options, 'tests/test_0.py', 'tests/test_a.py')
        assert result.returncode == 1 and '; 4 selected test(s) never ran (' in result.stderr \
            and guidance in result.stderr, (policy, result.stderr)
        # pytest's own `!!! _pytest.outcomes.Exit: enough !!!` follows the block here
        lines = result.stdout.splitlines()
        start = next(index for index, line in enumerate(lines) if line.startswith(f'FlowGuard {VERSION} ('))
        assert [lines[start].rpartition('; ')[0], *lines[start + 1:-1]] == [
            f'FlowGuard {VERSION} (since {head}{recorded}): 0 red, 1 not compared; '
            'run ended early (exit 1): 0 of 4 selected tests ran, the rest not checked',
            'tests: 0 of 4 selected ran, 0 failed; 3 selected tests did not run -> run the full suite before reporting the tests as passed',
            unobserved,
        ] and lines[-1].startswith('!!!') and 'Exit: enough' in lines[-1], (policy, result.stdout)


def test_a_known_entry_naming_an_old_same_name_disagreement_is_its_known_line_in_pytest(tmp_path):
    """The PT frontend case (design 6.1): copies that already disagreed, a known.toml entry naming them and a change
    touching their file give the entry's line with its step, never red or before, and the run passes."""
    from tests.intent_engine.test_default_runtime_signals import _git, _project, _run
    from tests.intent_engine._cli_fixture import block, last
    root = tmp_path / 'weeks'
    policy = _project(root, '''
        # flowguard: same WEEKS
        def weeks(year: int) -> int:
            return 52
        # flowguard: same WEEKS
        def iso_weeks(year: int) -> int:
            return 53 if year == 2025 else 52
    ''', '''
        from policy import weeks, iso_weeks
        def test_weeks():
            assert weeks(2024) == iso_weeks(2024) == 52
    ''')
    (root / '.flowguard').mkdir()
    (root / '.flowguard/known.toml').write_text(
        '[known.iso-weeks]\nsites = ["policy.py:weeks", "policy.py:iso_weeks"]\n'
        'why = "the two copies disagree on 2025; the owner has not said which is right"\nact = "ask"\n'
        'ask = "Has 2025 52 or 53 ISO weeks?"\nfinding = "same:WEEKS"\n', encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'known disagreement')
    untouched = _run(root)
    assert untouched.returncode == 0 and block(untouched)[1:] == [], untouched.stdout     # nothing touches the copies
    # A comment below the copies touches their file, not the entry's sites (D31): neither known nor before.
    policy.write_text(policy.read_text() + '# a documentation-only edit\n')
    commented = _run(root)
    assert commented.returncode == 0 and block(commented)[1:] == [], commented.stdout
    policy.write_text(policy.read_text().replace('    return 52\n', '    return 50 + 2\n', 1))     # one site, same answers
    result = _run(root)
    assert result.returncode == 0, result.stdout + result.stderr
    # code-1: the line names the finding's place this change touched, with the count of its places
    assert block(result)[1:] == ['known: known.iso-weeks at policy.py:weeks (1 of 2 places): Has 2025 52 or 53 ISO weeks? '
                                 '-> an open question for the owner, not asked yet'], result.stdout
    shown = last(root).splitlines()
    assert '    ask: Has 2025 52 or 53 ISO weeks?' in shown, shown
    # Without the entry the same disagreement is before, with the input it is about.
    (root / '.flowguard/known.toml').unlink()
    result = _run(root)
    assert result.returncode == 0 and block(result)[1:] == [
        "loosened: known.iso-weeks removed from known.toml -> name it in your report; loosening an agreement is the owner's decision",
        'before: same WEEKS disagreed at task start on year=2025: policy.py:weeks returns 52, policy.py:iso_weeks returns 53 '
        '-> there at task start; yours to change if your task is about it',
    ], result.stdout



def test_a_known_entry_whose_same_name_copies_now_agree_in_the_pytest_session_is_known_fixed(tmp_path):
    """Design 4.7's own example: the session compared the copies sealed and they agree now, so the entry naming their
    disagreement asks whether it is fixed; a session that could not compare every copy does not ask."""
    from tests.intent_engine.test_default_runtime_signals import _git, _project, _run
    from tests.intent_engine._cli_fixture import block
    root = tmp_path / 'weeks'
    policy = _project(root, '''
        # flowguard: same WEEKS
        def weeks(year: int) -> int:
            return 52
        # flowguard: same WEEKS
        def iso_weeks(year: int) -> int:
            return 53 if year == 2025 else 52
    ''', '''
        from policy import weeks, iso_weeks
        def test_weeks():
            assert weeks(2024) == iso_weeks(2024) == 52
    ''')
    (root / '.flowguard').mkdir()
    (root / '.flowguard/known.toml').write_text(
        '[known.iso-weeks]\nsites = ["policy.py:weeks", "policy.py:iso_weeks"]\n'
        'why = "the two copies disagree on 2025; the owner has not said which is right"\nact = "leave"\n'
        'finding = "same:WEEKS"\n', encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'known disagreement')
    policy.write_text(policy.read_text().replace('return 53 if year == 2025 else 52', 'return 52'))
    result = _run(root)
    assert result.returncode == 0, result.stdout + result.stderr
    assert block(result)[1:] == ['known fixed?: known.iso-weeks: copies of WEEKS now agree -> it was left on purpose: '
                                 'if you meant to fix it, remove known.iso-weeks and say so in your report'], result.stdout
    # One copy that cannot run sealed: the copies were not all compared, so nothing is said to be fixed.
    policy.write_text(policy.read_text().replace('def iso_weeks(year: int) -> int:\n    return 52',
                                                 'def iso_weeks(year: int) -> int:\n    return len(open(__file__).read()) * 0 + 52'))
    result = _run(root)
    shown = block(result)
    assert result.returncode == 0 and not any(line.startswith('known fixed?') for line in shown), result.stdout
    assert any(line.startswith('not compared: ') and 'WEEKS' in line for line in shown), result.stdout


def test_a_known_entry_naming_a_rule_whose_items_all_pass_in_the_session_is_known_fixed(tmp_path):
    from tests.intent_engine.test_default_runtime_signals import _git, _project, _run
    from tests.intent_engine._cli_fixture import block
    root = tmp_path / 'days'
    policy = _project(root, '# flowguard: same STANDING\ndef standing(days: int) -> bool:\n    return days <= 3\n',
                      'from policy import standing\ndef test_native():\n    assert standing(0) is True\n', rule='''
        from flowguard.intent import rule, row
        @rule('STANDING_RULE', decides='standing', fields={'days': int}, anchor='STANDING',
              source='doc policy.txt "At most three days."')
        def STANDING_RULE(days):
            return days <= 3
        STANDING_RULE.rows(row(days=4, expect=False, why='the fourth day must remain refused'))
    ''')
    (root / '.flowguard').mkdir()
    (root / '.flowguard/known.toml').write_text('[known.days]\nsites = ["policy.py:standing"]\nwhy = "deferred"\nact = "leave"\n'
                                                'finding = "rule:STANDING_RULE"\n', encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'known rule finding')
    policy.write_text(policy.read_text().replace('days <= 3', '3 >= days'))
    result = _run(root)
    assert result.returncode == 0 and block(result)[1:] == [
        'known fixed?: known.days: rule:STANDING_RULE no longer found -> it was left on purpose: if you meant to fix it, remove known.days and say so in your report'
    ], result.stdout
    # The rule's items not run (another test selected): nothing says it is fixed; the touched site is known.
    result = _run(root, 'tests/test_case.py')
    assert result.returncode == 0 and block(result)[1:] == [
        'known: known.days at policy.py:standing -> left as it is on purpose; yours to change only if your task is about it'], result.stdout


def test_an_intent_item_failing_only_on_a_source_broken_at_task_start_passes_and_is_before_where_touched(tmp_path):
    """Design 6.1: the exit code follows red only. A quote already gone from its document at the baseline makes no
    verdict red; it is a before line where the change touches the file declaring the rule, else nothing."""
    from tests.intent_engine.test_default_runtime_signals import _git, _project, _run
    from tests.intent_engine._cli_fixture import block
    root = tmp_path / 'gone'
    _project(root, '# flowguard: same STANDING\ndef standing(days: int) -> bool:\n    return days <= 3\n',
             'from policy import standing\ndef test_native():\n    assert standing(0) is True\n', rule='''
        from flowguard.intent import rule, row
        @rule('STANDING_RULE', decides='standing', fields={'days': int}, anchor='STANDING',
              source='doc policy.txt "At most three days."')
        def STANDING_RULE(days):
            return days <= 3
        STANDING_RULE.rows(row(days=4, expect=False, why='the fourth day must remain refused'))
    ''')
    (root / 'policy.txt').write_text('At most four days.\n', encoding='utf-8')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qam', 'the quote is gone')
    untouched = _run(root)
    assert untouched.returncode == 0 and '5 passed' in untouched.stdout, untouched.stdout + untouched.stderr
    assert not any(line.startswith(('red: ', 'before: ')) for line in block(untouched)), untouched.stdout
    intent = root / 'tests/intent/decisions.py'
    intent.write_text(intent.read_text() + '# a comment beside the rule\n', encoding='utf-8')
    touched = _run(root)
    assert touched.returncode == 0 and '5 passed' in touched.stdout, touched.stdout + touched.stderr
    assert [line for line in block(touched) if line.startswith(('red: ', 'before: '))] == [
        'before: source STANDING_RULE at decisions.py:2 was broken at task start -> there at task start; yours to change if your task is about it'
    ], touched.stdout


def test_a_rule_whose_source_does_not_parse_is_a_red_input_line_of_the_session_never_a_crash(tmp_path):
    """D4: a source that is no source form (a bare sentence) is an input problem: the loader's red `load` line names
    the declaration and the parser's words, and the session judges nothing of the refused rule (it crashed doing so)
    while it still prints, keeps and judges everything else; an item of the rule that ran keeps its own red."""
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    from tests.intent_engine._cli_fixture import block, last
    policy = _project(tmp_path, '# flowguard: same STANDING\ndef standing(days: int) -> bool:\n    return days <= 3\n',
                      'from policy import standing\ndef test_native():\n    assert standing(4) in (True, False)\n', rule='''
        from flowguard.intent import rule
        @rule('STANDING_RULE', decides='standing', fields={'days': int}, anchor='STANDING', source='At most three days.')
        def STANDING_RULE(days):
            return days <= 3
    ''')
    policy.write_text(policy.read_text().replace('days <= 3', 'days <= 5'))
    load = ('red: load tests/intent/decisions.py:2: STANDING_RULE: source needs rule.<id> (a rule of .flowguard/rules.toml), '
            'R<id> "exact words", R<id> picked "exact words", owner R-id, doc PATH "quoted words", assumed: or lesson: '
            '-> correct this declaration; until then none of its file is checked')
    for options, rule in (((), ['red: rule STANDING_RULE: days=4: rule False, code True at policy.py:standing']),
                          (('tests/test_case.py',), [])):          # with and without the rule's own items
        result = _run(tmp_path, *options)
        assert result.returncode == 1 and 'Traceback' not in result.stderr, result.stdout + result.stderr
        daily = [line for line in block(result) if line.startswith('red: ')]
        assert len(daily) == 1 + len(rule) and any(line.startswith('red: load ') for line in daily), result.stdout
        [latest, *_] = cache.read_runs(load_config(tmp_path))
        reds = [line['text'] for line in latest['lines'] if line['kind'] == 'red']
        assert ['red: ' + line.partition(' (')[0] for line in reds if line.startswith('rule ')] == rule, reds
        assert [line.partition(': source needs')[0] for line in reds if line.startswith('load ')] == [
            'load tests/intent/decisions.py:2: STANDING_RULE'], reds
        assert load in last(tmp_path).splitlines(), last(tmp_path)
        assert 'changed: standing (policy.py:2)' in '\n'.join(block(result)), result.stdout


def test_a_rule_red_spells_both_results_and_its_step_names_the_copy_that_disagrees_in_a_sentence(tmp_path):
    """Two homes of one rule, one of them changed: the rule's result is spelled as the code's (`rule False, code True`,
    never `rule F`) and the step names where the code disagrees (`so orders.py:preview_accept follows rule WINDOW`),
    in pytest and in check alike."""
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest
    from tests.intent_engine._cli_fixture import block, last
    root = _project(tmp_path / 'p', {
        'policy.txt': 'At most three days.\n',
        'orders.py': '''
            # flowguard: same ACCEPT ref(days: day) -> allowed: bool
            def accept(days: int) -> bool:
                return days <= 3

            # flowguard: same ACCEPT(days: day) -> allowed: bool
            def preview_accept(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_orders.py': '''
            from orders import accept, preview_accept

            def test_accept():
                assert accept(3) and not accept(5)
                assert preview_accept(2)
        ''',
        'tests/intent/window.py': '''
            from flowguard.intent import rule, row

            @rule("WINDOW", decides="acceptance window", fields={"days": int},
                  source='assumed: at most three days', anchor="ACCEPT")
            def WINDOW(days):
                return days <= 3

            WINDOW.rows(row(days=4, expect=False, why="the fourth day was accepted"))
        ''',
    })
    path = root / 'orders.py'
    path.write_text(path.read_text(encoding='utf-8').replace(
        'def preview_accept(days: int) -> bool:\n    return days <= 3', 'def preview_accept(days: int) -> bool:\n    return days <= 4'),
        encoding='utf-8')
    red = ('red: rule WINDOW: days=4: rule False, code True at orders.py:preview_accept (1 of 6 cells disagree) (+1 more) '
           '-> change the code so orders.py:preview_accept follows rule WINDOW')
    for run in ('pytest', 'check'):
        result, _ = _pytest(root, '-q') if run == 'pytest' else _cli(root, 'check')
        assert result.returncode == 1 and red in block(result), (run, result.stdout)
        assert red in last(root).splitlines(), (run, last(root))


def test_every_line_has_one_arrow_before_its_step_whatever_the_project_spells(tmp_path):
    """` -> ` separates a line from its step, once per line: a recorded value that holds ` -> ` is written so that it
    holds none (the same value in Python and JSON), a comment's own `->` stays out of the separator, and a rule red
    reads `days=4: rule False, code True`."""
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest
    root = _project(tmp_path / 'p', {
        'route.py': '''
            # flowguard: same ROUTE ref
            def route(a: int) -> str:
                return f'{a} -> hub'

            # flowguard: same ROUTE
            def route_copy(a: int) -> str:
                return f'{a} -> hub'
        ''',
        'orders.py': '''
            # flowguard: same ACCEPT(days: day) -> allowed: bool -> extra
            def preview_accept(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_route.py': '''
            from route import route, route_copy

            def test_route():
                assert route(1) and route_copy(1)
        ''',
    })
    path = root / 'route.py'
    path.write_text(path.read_text(encoding='utf-8').replace("    return f'{a} -> hub'\n", "    return f'{a} -> cafe'\n", 2)
                    .replace("    return f'{a} -> cafe'\n", "    return f'{a} -> hub'\n", 1), encoding='utf-8')
    for run in ('pytest', 'check', 'check --static'):
        result, _ = _pytest(root, '-q') if run == 'pytest' else _cli(root, *run.split())
        lines = result.stdout.splitlines()          # as printed: `block` would undo the escape of a display
        shown = lines[next(number for number, line in enumerate(lines) if line.startswith('FlowGuard ')):]
        assert result.returncode == 1 and all(line.count(' -> ') <= 1 for line in shown[1:]), (run, shown)
        [red] = [line for line in shown[1:] if line.startswith('red: comment ')]
        assert 'anchor return type bool->extra != source bool' in red, (run, shown)
        if run == 'pytest':
            receipt, _ = _cli(root, 'show', '--last')
            proof = [line for line in receipt.stdout.splitlines() if line.startswith('red: same ROUTE:')]
            assert any("route.py:route returns '" in line and "-\\u003e hub" in line
                       and "route.py:route_copy returns '" in line and "-\\u003e cafe" in line for line in proof), proof


def test_a_long_copy_impact_keeps_its_evidence_and_routes_to_the_full_decision():
    places = ('orders.py:preview_accept', 'orders.py:accept')
    text = 'copies of ACCEPT: orders.py:preview_accept is a diverged copy of the reference orders.py:accept'
    step = ('they resemble the reference accept (structural similarity 1.00); calling accept or marking each copy same ACCEPT '
            "makes them agree; whether they must stay separate is the owner's decision; if they must: python -m flowguard "
            'known add copies:ACCEPT --act ignore --why TEXT')
    line = signals.Line('impact', 'copies:ACCEPT', 'orders:preview_accept', text, step, places)
    said = _block([line])[1]
    # one finding cut to fit: it ends with `...` and the pointer, never a count (a cut finding read `+1 more`)
    assert said == (f'impact: {text} -> they resemble the reference accept (structural similarity 1.00)... '
                    f'more: {signals.MORE}'), said
    assert signals._width(said, ('orders.py',)) <= signals.WIDTH
    assert _block([line], everything=True)[1] == f'impact: {text} -> {step}'


def test_unchecked_receipt_details_keep_known_test_counts_separate_from_legacy_unknowns():
    """7.0 writes no test count on a not compared line. A receipt written before 7.0, by the comparison of every
    changed function, holds one as `flowguard:not-compared:tests=N`, or `ran in no test of this run` for none: it is
    still read exactly, a missing, invalid or conflicting count is unknown, not zero, and the scope and review markers
    decide the group whatever count such a receipt holds."""
    import json

    line = signals.not_compared('fee (fees.py:2)', ['is async'], function='fees:fee', places=('fees.py:2',))
    receipt = json.loads(json.dumps(signals.line_data(line)))
    assert set(receipt) == {'kind', 'name', 'function', 'text', 'step', 'places', 'detail'}
    assert receipt['detail'] == ['is async']
    assert signals.not_compared_details(receipt['detail']) == ('unknown', None, ('is async',))
    # the details of receipts written before 7.0, as they were saved
    assert signals.not_compared_details(['is async', 'flowguard:not-compared:tests=2']) == ('unknown', 2, ('is async',))
    assert signals.not_compared_details(['ran in no test of this run']) == ('unknown', 0, ('ran in no test of this run',))
    assert signals.not_compared_details([signals.MAP_CHECKS_NOT_RUN]) == ('scope', None, (signals.MAP_CHECKS_NOT_RUN,))
    assert signals.not_compared_details(['a reason', 'flowguard:not-compared:tests=bad']) == ('unknown', None, ('a reason',))
    assert signals.not_compared_details(['is async', 'flowguard:not-compared:tests=2', 'flowguard:not-compared:tests=1']) == (
        'unknown', None, ('is async',))
    for tests in (0, 3):
        review = signals.not_compared('same FEE', ['some inputs unavailable'], needs_review=True)
        assert signals.not_compared_details([*review.detail, f'flowguard:not-compared:tests={tests}']) == (
            'needs_review', tests, ('some inputs unavailable',))
        scope = signals.not_compared('filtered plan', ['plan unavailable'], scope=True)
        assert signals.not_compared_details([*scope.detail, f'flowguard:not-compared:tests={tests}']) == (
            'scope', tests, ('plan unavailable',))


def test_not_compared_groups_name_real_gaps_and_keep_unchecked_agreements_out_of_the_headline():
    """The not compared line names the scope gap first, then the unverified agreements and checks, then what else was
    refused with its reason; an edited agreement no test reached is a `not checked in this run` line of its own, outside
    the first line's counts, and so is a refusal of a comparison this change does not touch."""
    from dataclasses import replace

    scope = signals.not_compared('filtered plan', ['plan unavailable'], places=('checks/plan.mjs',), scope=True)
    review = signals.not_compared('same FEE', ['no comparable inputs'], places=('policy/fees.py:2',), needs_review=True)
    ledger = signals.not_compared('ledger', ['cannot parse source'], places=('engine/guard.py:14',), needs_review=True)
    ledger = replace(ledger, step='review exceptional paths in this file')
    old = signals.not_compared('legacy', ['no archived result'])
    untouched = signals.not_compared('unchanged', [signals.UNTOUCHED_COMPARISON])
    unreached = signals.unreached('same:LIMIT', 'billing:orphan_edit', 'LIMIT', 'app/billing.py:42')
    said = 'not checked in this run: LIMIT (billing.py:42) not reached by any test -> run or add a test that calls it'
    block = _block([old, unreached, untouched, review, scope, ledger])
    assert block[0].endswith('0 red, 4 not compared; 1.2 s'), block
    [activity, unchecked] = block[1:]
    expected = ('filtered plan (plan.mjs) (plan unavailable)',
                'same FEE (fees.py:2), ledger (guard.py:14) (unverified agreements or checks)',
                'legacy (no archived result)')
    assert all(phrase in activity for phrase in expected), activity
    assert [activity.index(phrase) for phrase in expected] == sorted(activity.index(phrase) for phrase in expected)
    assert 'unchanged' not in activity and 'more:' not in activity, activity
    # the width of a line leaves out its paths, full or as the block shortens them (`signals._compact_kind`)
    assert signals._width(activity, ('checks/plan.mjs', 'policy/fees.py', 'engine/guard.py', 'plan.mjs', 'fees.py',
                                     'guard.py')) <= signals.WIDTH
    assert unchecked == said
    alone = _block([unreached])
    assert alone[0].endswith('0 red; 1.2 s') and alone[1:] == [said]
    every = _block([ledger, old, unreached], everything=True)
    assert every[1:] == [
        said, 'not compared: ledger (guard.py:14) (unverified agreements or checks) -> review exceptional paths in this file',
        'not compared: legacy -> not a failure']


def test_terminal_unreached_agreements_keep_names_and_unique_locations():
    """Five edited agreements in files of one name that no test reached: the block names whole items within its width,
    each by a place that tells the files apart, and counts the rest; the run's receipt, which `show --last` prints,
    keeps every one with its place."""
    from flowguard.intent import run_report

    lines = [signals.unreached(f'same:FN{index}', f'module{index}/actions:fn{index}', f'FN{index}',
                               f'module{index}/actions.py:{index + 1}') for index in range(5)]
    shown = _block(lines)
    assert shown[1:] == [
        'not checked in this run: FN0 (module0/actions.py:1) not reached by any test | FN1 (module1/actions.py:2) not '
        'reached by any test -> run or add a test that calls it +3 more: python -m flowguard show --last']
    assert signals._width(shown[1], tuple(f'module{index}/actions.py' for index in range(5))) <= signals.WIDTH
    assert _block(lines, everything=True)[1:] == shown[1:]
    title = signals.title(lines, baseline='a' * 40, kind='task', seconds=1.25)
    from tests.intent_engine._cli_fixture import single_test_outcome
    payload = signals.last_run(lines, 0, scope='repo', run='pytest', stamp=1.0, baseline='a' * 40, kind='task',
                               title=title, seconds=1.25, tests=single_test_outcome())
    for full in (False, True):
        saved = run_report._run_lines(payload, full=full)
        for index in range(5):
            at = saved.index(f'not checked in this run: FN{index} (module{index}/actions.py:{index + 1}) not reached by '
                             'any test -> run or add a test that calls it')
            assert saved[at + 1:at + 3] == [f'    at module{index}/actions.py:{index + 1}', f'    finding same:FN{index}']
        assert not any('ran in' in line for line in saved), saved


def test_an_agreement_no_test_reached_is_named_once_beside_the_map_checks_and_says_its_own_route():
    """An edited agreement the run's tests did not reach has one `not checked in this run` line, which names the rules
    whose home it is: the map checks' line of the same agreement, or of such a rule, at that function is not added
    again; another member of the group, or another agreement, keeps its own. Beside an item the plugin compares, each
    item of the line says who checks it."""
    from dataclasses import replace

    unreached = signals.unreached('same:LIMIT', 'app:limit', 'LIMIT', 'app.py:3', ('CAP',))
    assert (unreached.kind, unreached.text, unreached.step, unreached.places, unreached.detail) == (
        'not checked in this run', 'LIMIT (app.py:3) not reached by any test', 'run or add a test that calls it',
        ('app.py:3',), ('the home of rule CAP',))
    candidates = [Line(signals.NOT_CHECKED, 'same:LIMIT', 'app:limit', 'same LIMIT (app.py:3)', places=('app.py:3',)),
                  Line(signals.NOT_CHECKED, 'rule:CAP', 'app:limit', 'rule CAP (app.py:3)', places=('app.py:3', 'rules.toml:1')),
                  Line(signals.NOT_CHECKED, 'same:LIMIT', 'other:limit', 'same LIMIT (other.py:5)', places=('other.py:5',)),
                  Line(signals.NOT_CHECKED, 'same:RATE', 'app:rate', 'same RATE (app.py:9)', places=('app.py:9',))]
    kept = signals.unchecked_agreements(candidates, [unreached])
    assert [(line.name, line.function) for line in kept] == [('same:LIMIT', 'other:limit'), ('same:RATE', 'app:rate')]
    assert signals.unchecked_agreements(candidates, []) == candidates
    compared = replace(kept[1], step=signals.AGREEMENT_PLUGIN_STEP)
    assert _block([unreached, compared])[1:] == [
        'not checked in this run: LIMIT (app.py:3) not reached by any test [run or add a test] | '
        'same RATE (app.py:9) [project tests]']


def test_an_exact_unjudged_delete_does_not_close_a_known_entry_or_its_removal():
    from flowguard.intent.sources import Known

    uncertain = 'delete:src/shelf.ts:remove:Shelf'
    absent = 'delete:src/room.ts:remove:Room'
    entry = Known('shelf', ('src/shelf.ts:remove',), 'reply pending', 'ask', finding=uncertain)
    other = Known('room', ('src/room.ts:remove',), 'reply pending', 'ask', finding=absent)
    gap = signals.not_compared('Shelf guard coverage', ['registry dispatch unresolved'], finding=uncertain, needs_review=True)
    removal = signals.KnownRemoval('loosened', 'loosened:known.removed', finding=uncertain)
    lines, _ = signals.deliver([], touched_functions=(), touched_files=(), known=[entry, other], ran={'delete'}, everything=True,
                               extra=[gap, removal])
    assert {(line.kind, line.name) for line in lines} == {
        ('known', 'known.shelf'), ('known fixed?', 'known.room'), ('loosened', 'loosened:known.removed'), ('not compared', uncertain),
    }


def test_crowded_block_end_to_end(tmp_path):
    """One selected test exercises two copies, refuses a non-JSON argument and fails its own assertion."""
    from flowguard.map.requests import store_request
    from tests.intent_engine._cli_fixture import block, last
    from tests.intent_engine.test_static_check import _commit, _write
    from tests.intent_engine.test_structure_inventory import COPY
    from tests.intent_engine.test_unverified_outcome import _project, _pytest

    policy = """\
        # flowguard: same FEE ref
        def fee(value): return value == 'late'

        # flowguard: rule charge
        # flowguard: same FEE
        def preview(value): return value == 'late'

        # flowguard: same LIMIT
        def limit(days): return days <= 3
    """
    old = [f'OLD_BILLING_RECONCILIATION_EXPORT_{n}' for n in range(6)]
    new = ['NEW_' + 'SHIPPING_' * 16 + 'LIMIT', *(f'NEW{n}' for n in range(1, 6))]
    marks = ''.join(f'# flowguard: same {name}\ndef old{n}(): return {n}\n' for n, name in enumerate(old))
    root = _project(tmp_path / 'shop', {
        'policy.py': policy,
        'old.py': marks,
        'a.py': COPY,
        'b.py': COPY.replace('result + 1', 'result + 2'),
        'guide.md': '<!-- flowguard: about policy.py:preview -->\nOnly charge late fees.\n',
        '.flowguard/known.toml': '[known.fee]\nsites = ["policy.py:preview"]\nact = "leave"\nwhy = "Keep the old preview."\n',
        'tests/test_fees.py': """
            from policy import fee, limit, preview

            def test_charge():
                assert preview(object()) is False
                assert fee('early') == preview('early')

            def test_shape():
                assert type(fee('early')) is type(preview('early'))

            def test_limit():
                assert not limit(4)
        """,
    })
    store_request(root, b'Only charge late fees.', identifier='R1')
    _commit(root, {'.flowguard/rules.toml': '[rule.charge]\ntext = "Check fees."\nsource = \'R1 "Only charge late fees."\'\n'})
    _write(root, {
        'policy.py': policy.replace("preview(value): return value == 'late'", "preview(value): return value in ('late', 'early')")
                           .replace('days <= 3', 'days <= 4'),
        'old.py': marks.replace('# flowguard: same', '# previous: same'),
        'a.py': COPY.replace('result + 1', 'result + 3'),
        'moved.py': ''.join(f'# flowguard: sensor {name}\ndef new{n}(): return {n}\n' for n, name in enumerate(new)),
    })
    for n in range(2, 5):
        store_request(root, f'Keep condition {n}.'.encode(), identifier=f'R{n}')
    result, text = _pytest(root, '-q', '-k', 'test_charge')
    assert result.returncode == 1, text
    title, *lines = block(result)
    assert title.partition('): ')[2].rpartition('; ')[0] == (
        '7 red, 1 before, 1 known, 1 changed, 3 impact, 6 loosened, 3 recorded, 1 not compared; 1 test failed')
    comments = [f'red: comment moved.py:{2*n+1}: sensor was removed in 5.0 -> write # flowguard: same {name}'
                for n, name in enumerate(new)]
    copies = ("red: same FEE: on value='early': the reference policy.py:fee returns False, policy.py:preview returns True "
              "-> make policy.py:preview agree with the reference")
    reds = [comments[0], copies, *comments[1:4], 'red: +2 more (2 input) -> python -m flowguard show --last']
    loosened = [f'loosened: same {name} removed from old.py:old{n}; same {name} still marks 0 functions '
                "-> name it in your report; loosening an agreement is the owner's decision" for n, name in enumerate(old)]
    assert len(comments[0]) > 200 and all(len(row) > 200 for row in loosened)
    assert lines == [
        'tests: 1 of 1 selected ran, 1 failed; 2 deselected (-k test_charge) not run '
        '-> run the full suite before reporting the tests as passed',
        *reds,
        "changed: preview (policy.py:6): (value='early') was False, now True; 1/1 inputs differ -> if you meant it, say so",
        *loosened,
        'recorded: request archive entry R2 added | request archive entry R3 added +1 more: python -m flowguard show --last',
        'known: known.fee at policy.py:preview -> left as it is on purpose; yours to change only if your task is about it',
        'impact: rule.charge at policy.py:preview: owner R1: "Only charge late fees." -> keep to these words; '
        'if the code departs from them on purpose, ask the owner before changing either +2 more',
        'not compared: preview (policy.py:6) (argument value: object is not JSON data) -> not a failure',
        'not checked in this run: LIMIT (policy.py:9) not reached by the selected tests -> run or add a test that calls it',
        'before: standing backlog: 1 open structure issue (copy adjust) -> not blocking; flowguard check --static --all '
        '+1 more: python -m flowguard show --last',
    ]
    assert all(len(row) <= 200 for row in lines if not row.startswith(('red: ', 'loosened: ')))
    saved = last(root).splitlines()
    assert [row for row in saved if row.startswith('red: ')] == [*comments, copies]
    assert [row for row in saved if row.startswith('loosened: ')] == loosened
    assert [row for row in saved if row.startswith('recorded: ')] == [
        f'recorded: request archive entry R{n} added' for n in range(2, 5)]
    assert 'impact: a.py:adjust changed; same-named peers: b.py:adjust -> check whether they need the same edit' in saved
    assert ('impact: guide.md:1 describes policy.py:preview, which this change edits '
            '-> reread that text and correct it if it no longer holds') in saved

    # A passing project test leaves the same seven guard findings, with no project failure line.
    passed, text = _pytest(root, '-q', '-k', 'test_shape')
    assert passed.returncode == 1 and '1 passed' in text, text
    assert block(passed)[1:7] == reds
