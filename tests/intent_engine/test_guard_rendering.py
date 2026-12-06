"""The routine guard keeps every required identity without opening an extra report line."""

from flowguard.intent import signals
from flowguard.intent.signals import Line, not_compared, render_block, standing_backlog
from flowguard.intent.sources import REREAD_STEP


TITLE = 'FlowGuard test headline'
MAP_FILE = 'frontend/flowguard.static.test.mjs'


def _render(lines, **options):
    return render_block(lines, title=TITLE, **options).splitlines()


def test_guard_keeps_single_findings_and_an_independent_full_backlog():
    change = Line('changed', 'changed:total', 'fee:total', 'total (src/fee.py:2): was 4, now 6',
                  'if you meant it, say so', ('src/fee.py:2',))
    scope = not_compared(MAP_FILE, [signals.MAP_CHECKS_NOT_RUN], places=(MAP_FILE,), scope=True)
    history = standing_backlog([('copies:bill', 'copy bill')], {'total': 1, 'broad': 1, 'substitute': 1})
    backlog = ('before: standing backlog: 1 open structure issue (copy bill), '
               '1 unreviewed legacy fallback (1 broad except, 1 substitute return) -> not blocking; flowguard check --static --all')
    assert _render([]) == [TITLE]
    assert _render([history]) == [TITLE, backlog]
    assert _render([scope]) == [TITLE, 'not compared: flowguard.static.test.mjs '
                               '(map checks did not report to this vitest run) -> not a failure']
    assert _render([history, change]) == [TITLE, 'changed: total (fee.py:2): was 4, now 6 -> if you meant it, say so', backlog]
    historical_detail = Line('before', 'copies:bill', text='the copies differed', step=signals.BEFORE_STEP)
    assert _render([historical_detail, history])[-1] == backlog


def test_many_guard_items_keep_all_required_names_and_keep_tested_background_separate():
    rule_names = [f'AGREEMENT_{index}_' + 'owner_rule_path_' * 15 for index in range(8)]
    agreement = [not_compared(name, ['no result'], places=(f'policy/rules.py:{index + 2}',), needs_review=True)
                 for index, name in enumerate(rule_names)]
    ledger_files = [f'legacy/fallback_{index}.py' for index in range(5)]
    ledger = [not_compared(f'ledger {path}', ['could not parse handlers'], places=(path,), needs_review=True)
              for path in ledger_files]
    unreadable = [not_compared(f'auth_{index}', [f'R{index}: original bytes are unreadable -> '
                                               f'{REREAD_STEP.format(rid=f"R{index}")}'],
                               places=(f'tests/policy_{index}.py:3',), needs_review=True)
                  for index in range(4)]
    write_places = [f'domain{index}/actions.py:{index + 2}' for index in range(10)]
    write = [not_compared('save', ['no observed calls'], places=(where,), function=f'domain{index}/actions:save', tests=0)
             for index, where in enumerate(write_places)]
    tested = [not_compared(f'background_{index}', ['is async'], function=f'module:background_{index}', tests=2)
              for index in range(4)]
    scope = not_compared(MAP_FILE, [signals.MAP_CHECKS_NOT_RUN], places=(MAP_FILE,), scope=True)
    incomplete = not_compared(signals.VITEST_RECORDING_INCOMPLETE, ['I/O failed for output: unclosed dataset'],
                              places=('report.json',), scope=True)
    history = standing_backlog([('writers:Job.state', 'write Job.state')])
    loosened = Line('loosened', 'same:LATE_FEE', text='same LATE_FEE removed from batch.py:fee',
                    step=signals.LOOSENED_STEP, places=('batch.py:fee',))
    change = Line('changed', 'changed:fee', 'batch:fee', 'fee (batch.py:2): was 4, now 6',
                  'if you meant it, say so', ('batch.py:2',))
    lines = [*agreement, *ledger, *unreadable, *write, *tested, scope, incomplete, history, loosened, change]
    headline = signals.title(lines, baseline='a' * 40, kind='task', seconds=1.2)
    output = render_block(lines, title=headline, files=[*map(signals._path_of, write_places), 'actions.py']).splitlines()

    assert len(output) == 3 and '29 not compared' in output[0]
    activity = output[1]
    assert activity.startswith('not compared: ') and activity.endswith(' -> python -m flowguard show --last')
    assert activity.count(' -> ') == 1 and 'more (show --last)' not in activity
    assert all(name in activity for name in rule_names)
    assert all(f'ledger {path.rsplit("/", 1)[1]}' in activity for path in ledger_files)
    assert all(f'auth_{index}' in activity for index in range(4))
    assert all(f'save ({place})' in activity for place in write_places)
    assert activity.index(signals.MAP_CHECKS_NOT_RUN) < activity.index('unverified agreements or checks')
    assert 'I/O failed for output: unclosed dataset' in activity and 'report.json' in activity
    assert activity.count('run tests or inspect the named items') == 1
    assert 'changed, ran in 0 tests' in activity and '4 functions ran in project tests' in activity
    assert not any(f'background_{index}' in activity for index in range(4))
    assert 'changed: fee (batch.py:2): was 4, now 6' in activity
    assert 'LATE_FEE' in activity and "loosening an agreement is the owner's decision" in activity
    assert output[2].startswith('before: standing backlog: 1 open structure issue')
    assert signals.title(lines, baseline='a' * 40, kind='task', seconds=1.2) == headline


def test_guard_red_text_and_steps_keep_all_locations_and_long_evidence():
    files = [f'path{index}/same.py' for index in range(6)]
    places = tuple(f'{file}:answer' for file in files)
    evidence = 'changes for input ' * 45 + ', '.join(places)
    red = Line('red', 'same:ANSWER', text=evidence, step='restore ' + ', '.join(places), places=places)
    zero = not_compared('save', ['no observed calls'], places=('storage/save.py:2',), function='storage:save', tests=0)
    history = standing_backlog([('copies:factor', 'copy factor')])
    output = _render([red, zero, history], files=files)
    assert output[1] == f'red: {evidence} -> restore ' + ', '.join(places)
    assert 'save (save.py:2)' in output[2]
    assert output[3].startswith('before: standing backlog: 1 open structure issue')


def test_guard_keeps_one_long_scope_diagnostic_without_counting_ordinary_tests_as_blind_spots():
    reason = 'selector script did not finish: ' + 'exact state ' * 60
    scope = not_compared('selection could not be verified', [reason], places=('tools/select.py:45',), scope=True)
    current = not_compared('display', ['holds a UI value'], function='app:display', tests=2)
    output = _render([scope, current])
    assert len(output) == 3
    assert output[1].startswith('not compared: selection could not be verified (select.py:45)')
    assert reason in output[1]
    assert output[2] == ('not compared: 1 function ran in project tests (holds a UI value) '
                         '-> sealed comparison unavailable')


def test_grouped_loosened_decisions_show_their_ids_without_repeating_the_kind():
    first = Line('loosened', 'loosened:rule.cancellable-long-steps', text='rule.cancellable-long-steps changed',
                 step=signals.LOOSENED_STEP)
    second = Line('loosened', 'loosened:known.calibration', text='known.calibration changed', step=signals.LOOSENED_STEP)
    history = standing_backlog([('copies:old', 'old copies')])
    output = _render([history, first, second])
    assert len(output) == 3
    assert output[1].startswith('loosened: rule.cancellable-long-steps, known.calibration | '), output
    assert output[1].count('loosened:') == 1 and signals.LOOSENED_STEP in output[1], output
    assert first.name == 'loosened:rule.cancellable-long-steps' and second.name == 'loosened:known.calibration'


def test_unfinished_comparison_keeps_its_test_selector_and_other_named_gaps_within_three_lines():
    command = 'run npm test -- src/rare.test.ts flowguard.static.test.mjs'
    unfinished = signals.unfinished_copy_comparison(
        'SAMPLE_LIMIT', ['compared on 64 inputs; 1 recorded input left out'], command,
        places=('src/rare.test.ts:2', 'src/copies.ts:4'))
    gap = not_compared('OTHER', ['no result'], places=('src/copies.ts:6',), needs_review=True)
    history = standing_backlog([('copies:old', 'old copies')])
    output = _render([gap, history, unfinished])
    assert len(output) == 3
    assert 'SAMPLE_LIMIT: comparison unfinished' in output[1] and 'OTHER (copies.ts:6)' in output[1]
    assert command in output[1]
    assert output[2].startswith('before: standing backlog: ')
