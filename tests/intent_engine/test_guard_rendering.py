"""The compact guard keeps one line for each kind and full findings in the receipt."""

from flowguard.intent import signals
from flowguard.intent.signals import Line, not_compared, render_block, standing_backlog, unreached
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
    [_, combined] = _render([historical_detail, history])
    assert combined.startswith("before: standing backlog: 1 open structure issue")
    assert combined.count("before:") == 1 and "1 unreviewed legacy fallback" in combined
    assert "the copies differed" in combined or signals.MORE in combined


def test_compact_comparison_keeps_one_action_for_named_unverified_agreements():
    scope = not_compared(MAP_FILE, [signals.MAP_CHECKS_NOT_RUN], places=(MAP_FILE,), scope=True)
    agreements = [not_compared(name, ['no result'], places=(f'policy/rules.py:{index + 2}',), needs_review=True)
                  for index, name in enumerate(('FEE', 'TAX'))]

    _, compact = _render([scope, *agreements])
    assert compact.count('not compared:') == 1
    assert signals.MAP_CHECKS_NOT_RUN in compact
    assert 'FEE (rules.py:2)' in compact and 'TAX (rules.py:3)' in compact
    assert compact.endswith(' -> run their tests or check these items')
    assert signals._width(compact, ('flowguard.static.test.mjs', 'rules.py')) <= signals.WIDTH

    _, map_row, fee, tax = _render([scope, *agreements], everything=True)
    assert map_row.endswith(' -> not a failure')
    assert fee.endswith(' -> run their tests or check these items')
    assert tax.endswith(' -> run their tests or check these items')


def test_many_guard_items_keep_all_required_names_and_keep_unreached_agreements_separate():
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
    # ten copies of an agreement this change edits that no test reached, in files of one name
    write_places = [f'domain{index}/actions.py:{index + 2}' for index in range(10)]
    write = [unreached('same:SAVE', f'domain{index}/actions:save', 'SAVE', where) for index, where in enumerate(write_places)]
    scope = not_compared(MAP_FILE, [signals.MAP_CHECKS_NOT_RUN], places=(MAP_FILE,), scope=True)
    incomplete = not_compared(signals.VITEST_RECORDING_INCOMPLETE, ['I/O failed for output: unclosed dataset'],
                              places=('report.json',), scope=True)
    history = standing_backlog([('writers:Job.state', 'write Job.state')])
    loosened = Line('loosened', 'same:LATE_FEE', text='same LATE_FEE removed from batch.py:fee',
                    step=signals.LOOSENED_STEP, places=('batch.py:fee',))
    change = Line('changed', 'changed:fee', 'batch:fee', 'fee (batch.py:2): was 4, now 6',
                  'if you meant it, say so', ('batch.py:2',))
    lines = [*agreement, *ledger, *unreadable, *write, scope, incomplete, history, loosened, change]
    headline = signals.title(lines, baseline='a' * 40, kind='task', seconds=1.2)
    output = render_block(lines, title=headline, files=[*map(signals._path_of, write_places), 'actions.py']).splitlines()

    assert len(output) == 6 and '0 red, 1 changed, 1 loosened, 19 not compared; ' in output[0], output[0]
    assert output[1] == 'changed: fee (batch.py:2): was 4, now 6 -> if you meant it, say so'
    assert output[2].startswith('loosened: same LATE_FEE removed')
    activity = output[3]
    assert activity.startswith('not compared: flowguard.static.test.mjs')
    assert signals.MAP_CHECKS_NOT_RUN in activity and activity.endswith(signals.MORE), activity
    assert '+19 more:' not in activity and 'SAVE' not in activity
    unchecked = output[4]
    assert unchecked.startswith('not checked in this run: SAVE (domain0/actions.py:2) not reached by any test'), unchecked
    assert unchecked.endswith(signals.MORE) and signals._width(unchecked, write_places) <= signals.WIDTH, unchecked
    assert output[5].startswith('before: standing backlog: 1 open structure issue')
    assert signals.title(lines, baseline='a' * 40, kind='task', seconds=1.2) == headline

    complete = _render(lines, everything=True)
    assert all(any(name in line for line in complete) for name in rule_names)
    assert all(any(f'auth_{index}' in line for line in complete) for index in range(4))
    # the run's receipt, which show --last prints, names every copy no test reached at its place
    from flowguard.intent import run_report
    saved = run_report._run_lines(signals.last_run(lines, 0, scope='repo', run='pytest', stamp=1.0, baseline='a' * 40,
                                                   kind='task', title=headline, seconds=1.2), full=True)
    assert all(f'    at {place}' in saved for place in write_places), saved


def test_guard_caps_long_red_text_but_full_report_keeps_every_location_and_step():
    files = [f'path{index}/same.py' for index in range(6)]
    places = tuple(f'{file}:answer' for file in files)
    evidence = 'changes for input ' * 45 + ', '.join(places)
    red = Line('red', 'same:ANSWER', text=evidence, step='restore ' + ', '.join(places), places=places)
    uncalled = unreached('same:SAVE', 'storage:save', 'SAVE', 'storage/save.py:2')
    history = standing_backlog([('copies:factor', 'copy factor')])
    output = _render([red, uncalled, history], files=files)
    assert signals._width(output[1], files) <= 200 and output[1].startswith("red: changes for input")
    assert all(place in output[1] for place in places), output[1]
    # the one red, cut to fit: it ends with `...` and the pointer, never a count (it read `+1 more`)
    assert output[1].endswith("answer... more: " + signals.MORE), output[1]
    assert _render([red], files=files, everything=True)[1] == f'red: {evidence} -> restore ' + ', '.join(places)
    assert output[2] == 'not checked in this run: SAVE (save.py:2) not reached by any test -> run or add a test that calls it'
    assert output[3].startswith('before: standing backlog: 1 open structure issue')


def test_guard_keeps_one_long_scope_diagnostic_without_counting_untouched_refusals_as_blind_spots():
    reason = 'selector script did not finish: ' + 'exact state ' * 60
    scope = not_compared('selection could not be verified', [reason], places=('tools/select.py:45',), scope=True)
    # an agreement this change leaves as it was whose comparison its tests' calls could not give: the receipt keeps it
    current = not_compared('DISPLAY (app.py:3)', ['holds a UI value', signals.UNTOUCHED_COMPARISON], function='app:display',
                           places=('app.py:3',))
    output = _render([scope, current])
    assert signals.title([scope, current], baseline='a' * 40, kind='task', seconds=1.2).endswith(
        '0 red, 1 not compared; 1.2 s')
    assert len(output) == 2 and 'DISPLAY' not in output[1]
    assert output[1].startswith("not compared: selection could not be verified (select.py:45)")
    assert "selector script did not finish" in output[1]
    assert signals._width(output[1], ("select.py",)) <= 200 and output[1].endswith(signals.MORE)


def test_grouped_loosened_decisions_show_their_ids_without_repeating_the_kind():
    first = Line('loosened', 'loosened:rule.cancellable-long-steps', text='rule.cancellable-long-steps changed',
                 step=signals.LOOSENED_STEP)
    second = Line('loosened', 'loosened:known.calibration', text='known.calibration changed', step=signals.LOOSENED_STEP)
    history = standing_backlog([('copies:old', 'old copies')])
    output = _render([history, first, second])
    assert len(output) == 3
    assert output[1].startswith('loosened: rule.cancellable-long-steps changed'), output
    assert 'known.calibration changed' in output[1], output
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


def test_copy_impact_keeps_four_existing_locations_under_the_compact_width():
    places = tuple(f'src/module{index}/copy{index}.ts:calculate' for index in range(4))
    body = 'copies calculate: ' + ', '.join(places) + ' differ'
    action = ('they resemble (structural similarity 1.00); ' + 'why they may need to stay separate ' * 8)
    copy = Line('impact', 'copies:calculate', text=body, step=action, places=places)
    document = Line('impact', 'docs:neighbour:policy', text='policy documentation can be reviewed')
    [_, impact] = _render([copy, document])
    assert impact.count('impact: ') == 1 and impact.endswith(signals.MORE)
    assert all(f'copy{index}.ts:calculate' in impact for index in range(4)), impact
    assert signals._width(impact, [f'copy{index}.ts' for index in range(4)]) <= signals.WIDTH, impact
    [_, full_copy, full_document] = _render([copy, document], everything=True)
    assert full_copy.endswith(action) and full_document.endswith(document.text)


def test_compact_writer_impact_keeps_the_caller_and_fields_of_a_conditional_write():
    path = 'backend/src/utils/project-membership.ts'
    first = 'assignProjectManager no longer writes ProjectMember.projectId, ProjectMember.userId'
    helper = (f'it calls reactivateOrCreateMember ({path}:3), which writes them where FlowGuard '
              'did not see the writes run every time')
    details = ('ProjectMember.projectId: 1 other writer, 2 readers of ProjectMember; '
               'ProjectMember.userId: 1 other writer, 2 readers of ProjectMember')
    step = 'check them for this change only (python -m flowguard show ProjectMember.projectId)'
    finding = Line('impact', 'writer:assignProjectManager', text='; '.join((first, helper, details)),
                   step=step, places=(f'{path}:3',))

    _, compact = _render([finding])
    assert compact.startswith(f'impact: {first}')
    assert compact.endswith(signals.MORE)
    assert signals._width(compact, (path, 'project-membership.ts')) <= signals.WIDTH

    _, full = _render([finding], everything=True)
    assert first in full and 'reactivateOrCreateMember' in full and details in full
    assert full.endswith(f' -> {step}')


def test_compact_writer_impact_keeps_the_caller_for_a_dependent_move():
    helper = 'src/member-helpers.ts'
    first = 'assignProjectManager now writes ProjectMember.role'
    move = ('its writes of ProjectMember.projectId, ProjectMember.userId moved to reactivateOrCreateMember, '
            f'which it calls ({helper}:1)')
    details = ('other callers of reactivateOrCreateMember: inviteMember; no longer writes ProjectMember.active; '
               'now deletes ProjectMember (src/members.ts:6); ProjectMember.role: 0 other writers, '
               '1 reader of ProjectMember; ProjectMember.projectId: 0 other writers, 1 reader of ProjectMember; '
               'ProjectMember.userId: 0 other writers, 1 reader of ProjectMember; '
               'ProjectMember.active: 0 other writers, 1 reader of ProjectMember')
    step = 'check them for this change only (python -m flowguard show ProjectMember.role)'
    finding = Line('impact', 'writer:assignProjectManager', text='; '.join((first, move, details)),
                   step=step, places=(f'{helper}:1', 'src/members.ts:6'))

    _, compact = _render([finding])
    assert compact.startswith(f'impact: {first}')
    assert compact.endswith(signals.MORE)
    assert signals._width(compact, (helper, 'member-helpers.ts', 'src/members.ts', 'members.ts')) <= signals.WIDTH

    _, full = _render([finding], everything=True)
    assert first in full and 'reactivateOrCreateMember' in full
    assert 'now deletes ProjectMember' in full and full.endswith(f' -> {step}')
