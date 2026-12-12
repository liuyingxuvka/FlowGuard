"""`signals.deliver`: one policy turns findings, what a change touches and known.toml entries into the eight kinds.

Every case is a synthetic `health.Issue` or `sources.Known`; deliver reads no map, no Git and no file.
"""
from dataclasses import replace

import pytest

from flowguard.intent import signals
from flowguard.intent.health import Issue
from flowguard.intent.signals import Line, deliver
from flowguard.intent.sources import Known


def issue(name, family, *members, fresh=(), files=(), detail=()):
    """A finding whose members are (function, place); each says `writes A` and has the step `fix FUNCTION`."""
    return Issue(name, 2, 'short', 'text', 'step', files=frozenset(files), family=family, subject=f'subject {name}',
                 parts=tuple((function, place, 'writes A', f'fix {function or "the file"}') for function, place in members),
                 fresh=frozenset(fresh), detail=detail)


def entry(identifier, act, finding='', *, nodes=(), files=(), asked='', sites=('src/a.py:f',)):
    return Known(identifier, tuple(sites), f'why {identifier}', act, ask='which one?' if act == 'ask' else '',
                 asked=asked, finding=finding, nodes=frozenset(nodes), files=frozenset(files))


def kinds(lines):
    return [(line.kind, line.name, line.function) for line in lines]


PAIR = issue('pair:A>B', 'pair', ('m:f', 'src/a.py:f'), ('m:g', 'src/b.py:g'), fresh=['m:f'])


def test_untouched_not_compared_leaves_view_and_title():
    held = signals.not_compared('untouched rule', ['reader did not verify it'], finding='rule:held',
                                places=('old.py:3',), needs_review=True)
    unfinished = signals.unfinished_copy_comparison('DEFERRED', ['needs one more input'], 'review its tests',
                                                    places=('deferred.py:8',))
    saved = replace(held, name='not compared:saved', function='app:old', text='saved runtime refusal',
                    places=('edited.py:1',), detail=(*held.detail, signals.UNTOUCHED_COMPARISON))
    binding = replace(signals.not_compared('affected binding', ['binding changed'], function='app:reads',
                                           places=('bindings.py:2',), needs_review=True), coverage_affected=True)
    assert 'coverage_affected' not in signals.line_data(binding)
    changed_place = signals.not_compared('touched file', ['reader did not verify it'], places=('edited.py:7',),
                                         needs_review=True)
    changed_fn = signals.not_compared('touched function', ['no execution evidence'], function='app:modified',
                                      needs_review=True)
    scope = signals.not_compared('this run', [signals.MAP_CHECKS_NOT_RUN], scope=True)
    unknown = signals.not_compared('no known site', ['reader unavailable'], needs_review=True)
    rows = (held, unfinished, saved, binding, changed_place, changed_fn, scope, unknown)
    change = dict(touched_functions={'app:modified'}, touched_files={'edited.py'})
    known = [entry('held', 'leave', held.name)]

    lines, _ = deliver([], **change, known=known, ran={'rule'}, extra=rows)
    assert {line.name for line in lines if signals.UNTOUCHED_COMPARISON in line.detail} == {held.name, unfinished.name, saved.name}
    assert not [line for line in lines if line.kind == 'known fixed?']
    heading = signals.title(lines, baseline=None, kind='task', seconds=0)
    assert '5 not compared' in heading
    block = signals.render_block(lines, title=heading)
    assert 'untouched rule' not in block and 'DEFERRED' not in block
    assert all(text in block for text in ('touched file', 'touched function', 'map checks did not report', 'no known site', 'affected binding'))
    assert next(line for line in lines if line.name == held.name).detail[0] == held.detail[0]

    full, _ = deliver([], **change, everything=True, known=known, ran={'rule'}, extra=rows)
    assert {line.name for line in full if signals.UNTOUCHED_COMPARISON in line.detail} == {saved.name}
    heading = signals.title(full, baseline=None, kind='task', seconds=0, everything=True)
    assert '8 not compared' in heading
    block = signals.render_block(full, title=heading, everything=True)
    assert 'untouched rule (old.py:3)' in block and 'DEFERRED: comparison unfinished' in block


def test_a_fresh_member_of_a_family_that_can_be_red_is_red_with_its_subject_place_and_step():
    lines, ignored = deliver([PAIR], touched_functions=(), touched_files=())
    assert lines == [Line('red', 'pair:A>B', 'm:f', 'subject pair:A>B: src/a.py:f writes A', 'fix m:f', ('src/a.py:f',))]
    assert ignored == 0


def test_daily_red_budget_uses_the_finding_family_when_the_name_differs():
    members = (('m:f', 'src/a.py:f'),)
    pairs = [('known-entry:known.limit', 'input'), ('comment:policy.py:1', 'input'), ('docs:policy.md:1', 'input'),
             ('unverified:OWNER_RULE', 'rule'), ('same:FEE', 'same'), ('rule:ANOTHER_RULE', 'rule'), ('ledger:new', 'ledger')]
    issues = [issue(name, family, *members, fresh=['m:f']) for name, family in pairs]
    lines, _ = deliver(issues, touched_functions=(), touched_files=())
    assert all('family' not in signals.line_data(line) for line in lines)
    saved = [signals.line_data(line, include_family=True) for line in lines]
    assert saved[0]['family'] == 'input' and saved[3]['family'] == 'rule' and 'family' not in saved[4]
    headline, *daily = signals.render_block([Line(**data) for data in saved], title='result').splitlines()
    assert headline == 'result'
    assert daily == [
        *(f'red: subject {pairs[index][0]}: a.py:f writes A -> fix m:f' for index in (0, 3, 4, 6, 1)),
        f'red: +2 more (1 input, 1 rule) -> {signals.MORE}',
    ]


def test_an_old_member_is_before_only_when_the_change_touches_its_function_or_with_everything():
    assert kinds(deliver([PAIR], touched_functions={'m:g'}, touched_files=())[0]) == [
        ('red', 'pair:A>B', 'm:f'), ('before', 'pair:A>B', 'm:g')]
    before = deliver([PAIR], touched_functions={'m:g'}, touched_files=())[0][1]
    assert (before.text, before.step) == ('subject pair:A>B at src/b.py:g was broken at task start',
                                          'there at task start; yours to change if your task is about it')
    assert before.detail == ('writes A', 'this change edits g')
    # The file of an old function-level member is no touch: only its function is.
    assert kinds(deliver([PAIR], touched_functions={'m:other'}, touched_files={'src/b.py'})[0]) == [('red', 'pair:A>B', 'm:f')]
    assert kinds(deliver([PAIR], touched_functions=(), touched_files=(), everything=True)[0]) == [
        ('red', 'pair:A>B', 'm:f'), ('before', 'pair:A>B', 'm:g')]
    assert deliver([PAIR], touched_functions=(), touched_files=(), everything=True)[0][1].step == 'fix m:g'


def test_expiry_replaces_the_static_detail_and_keeps_an_independent_replay_finding():
    name = 'copies:total'
    sites = ('src/a.ts:total', 'src/b.ts:total')
    static = replace(issue(name, 'copies', ('a:total', sites[0]), ('b:total', sites[1])), review_sites=sites)
    replay = issue(name, 'copies', ('other:replay', 'other.py:replay'))
    expiry = Line('before', name, '', 'review expired: copies:total (known.total, 2026-12-09): the source has changed')
    lines, _ = deliver([static, replay], touched_functions=(), touched_files=(), everything=True, extra=[expiry])
    assert kinds(lines) == [('before', name, 'other:replay'), ('before', name, '')]
    assert lines[1] == expiry


@pytest.mark.parametrize('act', ['leave', 'ask', 'fix', 'ignore'])
def test_a_known_entry_never_silences_a_fresh_red_and_is_named_in_its_detail(act):
    # D29: also an entry whose sites the change touches gets no line of its own beside that red.
    known = [entry('k', act, 'pair:A>B', nodes={'m:f'})]
    lines, ignored = deliver([PAIR], touched_functions={'m:f'}, touched_files=(), known=known)
    assert kinds(lines) == [('red', 'pair:A>B', 'm:f')] and ignored == 0
    assert any('known.k' in text for text in lines[0].detail), lines[0].detail


@pytest.mark.parametrize('name', ['rule.fee', 'rules:rule.fee', 'rule-site:rule.fee:fees.py:charge'])
def test_crowded_impact_owner_rule_first(name):
    rule = Line('impact', name, text='rule.fee governs settlement', step='review the owner rule')
    copy = Line('impact', 'copy-peers:charge', text='the export has a separate fee copy', step='check the copy')
    doc = Line('impact', 'doc:fees', text='fee document has an example: ' + 'context ' * 25)
    reader = Line('impact', 'reader:fees', text='the export reads the rate')
    known = Line('impact', 'known.fee', text='an older fee question may apply')
    kinds = [doc, copy, reader, known, rule]
    output = signals.render_block(kinds, title='result').splitlines()
    assert output == [
        'result',
        'impact: rule.fee governs settlement | the export has a separate fee copy -> review the owner rule; '
        f'check the copy +3 more: {signals.MORE}',
    ]
    assert signals.render_block(kinds, title='result', everything=True).splitlines()[1:] == [
        f'impact: {line.text}' + (f' -> {line.step}' if line.step else '') for line in (rule, copy, doc, reader, known)]


def test_a_fresh_member_of_a_structure_family_is_impact_and_keeps_the_finding_detail():
    delete = issue('delete:src/a.py:f:Order', 'delete', ('m:f', 'src/a.py:f'), fresh=['m:f'], detail=('Order has children',))
    lines, ignored = deliver([delete], touched_functions=(), touched_files=())
    assert lines == [Line('impact', 'delete:src/a.py:f:Order', 'm:f', 'subject delete:src/a.py:f:Order: src/a.py:f writes A',
                          'fix it, or say why in your report', ('src/a.py:f',), ('Order has children',))]
    assert ignored == 0


def test_an_ignore_entry_counts_the_members_of_a_family_that_may_be_ignored_and_shows_none():
    delete = issue('delete:x', 'delete', ('m:f', 'src/a.py:f'), ('m:g', 'src/b.py:g'), ('m:h', 'src/c.py:h'), fresh=['m:f'])
    lines, ignored = deliver([delete], touched_functions={'m:g'}, touched_files=(), known=[entry('k', 'ignore', 'delete:x')])
    assert lines == [] and ignored == 3            # fresh, old touched and old untouched members alike
    # Beside an entry of another act the members stay shown: the touched old one as that entry's, once its sites
    # are touched too.
    both = [entry('k', 'ignore', 'delete:x'), entry('l', 'leave', 'delete:x', nodes={'m:g'})]
    lines, ignored = deliver([delete], touched_functions={'m:g'}, touched_files=(), known=both)
    assert kinds(lines) == [('known', 'known.l', 'm:g'), ('impact', 'delete:x', 'm:f')] and ignored == 0
    away = [entry('k', 'ignore', 'delete:x'), entry('l', 'leave', 'delete:x', nodes={'m:other'})]
    lines, ignored = deliver([delete], touched_functions={'m:g'}, touched_files=(), known=away)
    assert kinds(lines) == [('impact', 'delete:x', 'm:f')] and ignored == 0


def test_ignore_holds_only_for_families_that_may_be_ignored():
    for family, ignorable in signals.FAMILIES.items():
        assert ignorable[2] == (family in ('delete', 'columns', 'ondelete', 'labels', 'uncreated', 'copies',
                                           'declarations', 'writers')), family
    # D10: an ignore entry on a pair is no entry at all: the fresh member stays red, the touched old one before.
    lines, ignored = deliver([PAIR], touched_functions={'m:g'}, touched_files=(), known=[entry('k', 'ignore', 'pair:A>B')])
    assert kinds(lines) == [('red', 'pair:A>B', 'm:f'), ('before', 'pair:A>B', 'm:g')] and ignored == 0


def test_ignored_members_are_counted_once_each():
    delete = issue('delete:x', 'delete', ('m:f', 'src/a.py:f'))
    assert deliver([delete, delete], touched_functions=(), touched_files=(), known=[entry('k', 'ignore', 'delete:x')]) == ([], 1)


@pytest.mark.parametrize('act, asked, step', [
    ('leave', '', 'left as it is on purpose; yours to change only if your task is about it'),
    ('ask', '', 'an open question for the owner, not asked yet'),
    ('ask', '2026-11-12', 'asked the owner on 2026-11-12; no answer yet'),
    ('fix', '', 'marked to fix when its code changes, as this change does'),
])
def test_a_touched_old_member_named_by_a_known_entry_is_a_known_line_with_the_step_of_its_act(act, asked, step):
    known = [entry('k', act, 'pair:A>B', asked=asked, nodes={'m:g'})]
    lines, _ = deliver([PAIR], touched_functions={'m:g'}, touched_files=(), known=known)
    assert kinds(lines) == [('red', 'pair:A>B', 'm:f'), ('known', 'known.k', 'm:g')]
    # An ask entry's line gives its question after the place.
    said = 'known.k at src/b.py:g' + (': which one?' if act == 'ask' else '')
    assert (lines[1].text, lines[1].step, lines[1].places) == (said, step, ('src/b.py:g',))
    assert 'why: why k' in lines[1].detail
    # A site of the entry in a file the change touches counts as well.
    by_file = [entry('k', act, 'pair:A>B', asked=asked, files={'src/b.py'})]
    assert kinds(deliver([PAIR], touched_functions={'m:g'}, touched_files={'src/b.py'}, known=by_file)[0]) == [
        ('red', 'pair:A>B', 'm:f'), ('known', 'known.k', 'm:g')]
    # Untouched, the old member says nothing; with everything it is listed.
    assert kinds(deliver([PAIR], touched_functions=(), touched_files=(), known=known)[0]) == [('red', 'pair:A>B', 'm:f')]
    assert kinds(deliver([PAIR], touched_functions=(), touched_files=(), known=known, everything=True)[0]) == [
        ('red', 'pair:A>B', 'm:f'), ('known', 'known.k', 'm:g')]


def test_a_touched_old_member_named_by_a_known_entry_whose_sites_are_untouched_says_nothing():
    # 4.7: `known` needs the entry's sites touched, `before` needs no entry naming the finding.
    for sites in (dict(), dict(nodes={'m:other'}), dict(files={'src/other.py'})):
        known = [entry('k', 'leave', 'pair:A>B', **sites)]
        assert kinds(deliver([PAIR], touched_functions={'m:g'}, touched_files={'src/b.py'}, known=known)[0]) == [
            ('red', 'pair:A>B', 'm:f')], sites
        assert kinds(deliver([PAIR], touched_functions={'m:g'}, touched_files=(), known=known, everything=True)[0]) == [
            ('red', 'pair:A>B', 'm:f'), ('known', 'known.k', 'm:g')], sites
    # The entry's sites touched and the member not: the entry's own line (beside no red, which would name it).
    old = issue('pair:A>B', 'pair', ('m:g', 'src/b.py:g'))
    known = [entry('k', 'leave', 'pair:A>B', nodes={'m:other'})]
    assert kinds(deliver([old], touched_functions={'m:other'}, touched_files=(), known=known)[0]) == [('known', 'known.k', '')]
    assert kinds(deliver([old], touched_functions={'m:other', 'm:g'}, touched_files=(), known=known)[0]) == [
        ('known', 'known.k', 'm:g')]


def test_writers_findings_have_lines_of_their_own_only_with_everything():
    writers = issue('writers:Order.status', 'writers', ('m:f', 'src/a.py:f'), ('m:g', 'src/b.py:g'), fresh=['m:f'])
    assert deliver([writers], touched_functions={'m:f', 'm:g'}, touched_files=()) == ([], 0)
    assert deliver([writers], touched_functions={'m:g'}, touched_files=(), known=[entry('k', 'leave', 'writers:Order.status')]) == ([], 0)
    assert kinds(deliver([writers], touched_functions=(), touched_files=(), everything=True)[0]) == [
        ('before', 'writers:Order.status', 'm:g'), ('impact', 'writers:Order.status', 'm:f')]
    assert deliver([writers], touched_functions=(), touched_files=(), known=[entry('k', 'ignore', 'writers:Order.status')]) == ([], 2)
    # pt-smoke-3: a field without a writers agreement broke none; its before line states what held at task start.
    held = replace(writers, held='Order.status has no writers agreement and 2 files write it')
    assert [line.text for line in deliver([held], touched_functions=(), touched_files=(), everything=True)[0]
            if line.kind == 'before'] == ['Order.status has no writers agreement and 2 files write it (src/b.py); so at task start']


@pytest.mark.parametrize('act, step', [
    ('leave', 'it was left on purpose: if you meant to fix it, remove known.k and say so in your report'),
    ('ask', 'the owner has not answered known.k: if this change settles it, say so in your report'),
    ('fix', 'if you fixed it, remove known.k and say so in your report'),
    ('ignore', 'if it is fixed, remove known.k and say so in your report'),
])
def test_known_fixed_needs_a_finding_whose_family_ran_and_that_is_gone(act, step):
    known = [entry('k', act, 'same:ISO_WEEKS', nodes={'m:f'})]
    lines, _ = deliver([], touched_functions={'m:f'}, touched_files=(), known=known, ran={'same'})
    assert lines == [Line('known fixed?', 'known.k', '', 'known.k: copies of ISO_WEEKS now agree', step, (), lines[0].detail)]
    # A run that compared only some names (a pytest session's sealed copies) names them: only those ran.
    assert deliver([], touched_functions={'m:f'}, touched_files=(), known=known, ran={'same:ISO_WEEKS'})[0] == lines
    assert deliver([], touched_functions=(), touched_files=(), known=known, ran={'same:OTHER'}) == ([], 0)
    untouched = deliver([], touched_functions=(), touched_files=(), known=known, ran={'same'})[0][0]
    assert untouched.text == 'known.k: same:ISO_WEEKS no longer found; this change touches none of its sites'
    assert untouched.step == (step if act == 'ask' else 'whether it still applies is yours to judge; known.k can then be removed')
    older_entry = entry('default-flag-from-an-earlier-version-of-the-project', act, 'same:ISO_WEEKS', nodes={'m:f'})
    [receipt], _ = deliver([], touched_functions=(), touched_files=(), known=[older_entry], ran={'same'})
    evidence = f'known fixed?: {receipt.text}'
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    assert signals.render_block([receipt], title='check result').splitlines() == [
        'check result', evidence + '... more: python -m flowguard show --last']
    assert signals.render_block([receipt], title='check result', everything=True).splitlines()[1] == (
        f'{evidence} -> {receipt.step}')
    rule = [entry('r', act, 'rule:GRACE')]
    assert [(line.kind, line.text) for line in deliver([], touched_functions=(), touched_files=(), known=rule, ran={'rule:GRACE'})[0]] == [
        ('known fixed?', 'known.r: rule:GRACE no longer found; this change touches none of its sites')]
    # The family did not run: nothing is said to be fixed (a touched site still gives the known line).
    assert deliver([], touched_functions=(), touched_files=(), known=known, ran={'pair'}) == ([], 0)
    touched = deliver([], touched_functions={'m:f'}, touched_files=(), known=known, ran=frozenset())[0]
    assert kinds(touched) == ([] if act == 'ignore' else [('known', 'known.k', '')])
    # The finding is still there: not fixed.
    same = issue('same:ISO_WEEKS', 'same', ('a.ts|b.ts', 'src/a.ts:weeks'))
    assert 'known fixed?' not in [line.kind for line in deliver([same], touched_functions=(), touched_files=(), known=known, ran={'same'})[0]]
    # An entry without a finding is never fixed.
    assert deliver([], touched_functions=(), touched_files=(), known=[entry('n', act)], ran=set(signals.FAMILIES)) == ([], 0)


def test_an_entry_whose_sites_the_change_touches_is_known_once_and_never_for_ignore():
    known = [entry('fn', 'ask', nodes={'m:f'}, sites=('src/a.py:f', 'src/b.py:g')),
             entry('file', 'leave', files={'prisma/schema.prisma'}, sites=('prisma/schema.prisma:Order.status',)),
             entry('quiet', 'ignore', nodes={'m:f'}), entry('away', 'fix', nodes={'m:x'})]
    lines, ignored = deliver([], touched_functions={'m:f'}, touched_files={'prisma/schema.prisma'}, known=known)
    assert kinds(lines) == [('known', 'known.fn', ''), ('known', 'known.file', '')] and ignored == 0
    assert (lines[0].text, lines[0].step, lines[0].places) == ('known.fn at src/a.py:f, src/b.py:g: which one?',
                                                               'an open question for the owner, not asked yet',
                                                               ('src/a.py:f', 'src/b.py:g'))
    assert 'ask: which one?' in lines[0].detail
    # With everything, every entry but the ignore one is listed.
    assert kinds(deliver([], touched_functions=(), touched_files=(), known=known, everything=True)[0]) == [
        ('known', 'known.fn', ''), ('known', 'known.file', ''), ('known', 'known.away', '')]
    # An entry that already has a line for one of its finding's members gets no second one.
    named = [entry('k', 'leave', 'pair:A>B', nodes={'m:g'})]
    assert kinds(deliver([PAIR], touched_functions={'m:g'}, touched_files=(), known=named)[0]) == [
        ('red', 'pair:A>B', 'm:f'), ('known', 'known.k', 'm:g')]


# Planning Tool's percent-scale entry, its twelve sites in known.toml's order.
PERCENT_SITES = ('backend/src/api/schemas/personnel-mvp.schemas.ts:MAX_CAPACITY_PERCENT',
                 'backend/src/utils/capacity-conversion.ts:convertPercentToHours',
                 'backend/src/services/report.service.ts:toDailyHours',
                 'backend/src/services/migration.service.ts:getCapacityHoursForEntry',
                 'backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry',
                 'backend/src/services/capacity.service.ts:capacityService.getHolidayOverlap',
                 'backend/src/services/employee-utilization.service.ts:buildResourceLimitationRows',
                 'backend/src/services/org-unit-summary.service.ts:orgUnitSummaryService.computeFteUtilization',
                 'backend/src/services/absence.service.ts:computeAbsenceDays',
                 'frontend/src/utils/planning-period-edit.ts:buildLimitationPeriodEdit',
                 'frontend/src/components/employee-utilization/AbsenceSyncDialog.tsx:buildSyncEntries',
                 'frontend/src/components/employee-utilization/AbsenceSyncDialog.tsx:computeEndDate')


def test_a_known_line_names_the_sites_this_change_touches_and_an_ask_entry_s_question():
    # On Planning Tool a change to capacityService.updateCalendarEntry, the fifth site, gave `known.percent-scale at
    # personnel-mvp.schemas.ts:MAX_CAPACITY_PERCENT, capacity-conversion.ts:convertPercentToHours, report.service.ts:
    # toDailyHours (+9 places) -> asked the owner on 2026-11-15; no answer yet`: neither the touched site nor the question.
    resolved = tuple((frozenset({f'node{number}'}), frozenset()) for number in range(len(PERCENT_SITES)))
    percent = Known('percent-scale', PERCENT_SITES, 'why', 'ask', ask='Which scale does the database store for PERCENT rows, '
                    '0..1 or 0..100?', asked='2026-11-15', nodes=frozenset(node for nodes, _ in resolved for node in nodes),
                    resolved=resolved)
    lines, _ = deliver([], touched_functions={'node4'}, touched_files=(), known=[percent])
    assert (lines[0].text, lines[0].places) == (
        'known.percent-scale at backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry (1 of 12 places): '
        'Which scale does the database store for PERCENT rows, 0..1 or 0..100?', (PERCENT_SITES[4],))
    question = ('known: known.percent-scale at capacity.service.ts:capacityService.updateCalendarEntry (1 of 12 places): '
                'Which scale does the database store for PERCENT rows, 0..1 or 0..100?')
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    assert signals.render_block(lines, title='FlowGuard').splitlines() == [
        'FlowGuard', question + '... more: python -m flowguard show --last']
    assert signals.render_block(lines, title='FlowGuard', everything=True).splitlines()[1] == (
        question + ' -> asked the owner on 2026-11-15; no answer yet')
    # A site whose file the change touches (a Model.field's schema), two touched sites, and --all, which touches none.
    field = Known('scale', ('prisma/schema.prisma:Entry.value', 'src/a.ts:read', 'src/b.ts:write'), 'why', 'leave',
                  nodes=frozenset({'a', 'b'}), files=frozenset({'prisma/schema.prisma'}),
                  resolved=((frozenset(), frozenset({'prisma/schema.prisma'})), (frozenset({'a'}), frozenset()),
                            (frozenset({'b'}), frozenset())))
    assert deliver([], touched_functions={'b'}, touched_files={'prisma/schema.prisma'}, known=[field])[0][0].text == \
        'known.scale at prisma/schema.prisma:Entry.value, src/b.ts:write (2 of 3 places)'
    assert deliver([], touched_functions=(), touched_files=(), known=[field], everything=True)[0][0].text == \
        'known.scale at prisma/schema.prisma:Entry.value, src/a.ts:read, src/b.ts:write'


def test_a_known_line_of_an_entry_s_finding_names_the_finding_s_places_this_change_touches_and_counts_them():
    """code-1 (5.0 docs review): `known.fee-copies`, whose finding `same:FEE` names fees.py:late_fee and
    fees.py:preview_fee, said `known.fee-copies at fees.py:late_fee, fees.py:preview_fee` also for an edit of
    preview_fee alone: the finding's places, never which of them the change touched, and no count. It now names the
    places this change touches among the finding's places, a place being an entry site this change touches, with
    their count as an entry's own sites are named; when it touches none of them (only the entry's site
    fees.py:close), every place."""
    places = ('fees.py:late_fee', 'fees.py:preview_fee')
    copies = Issue('same:FEE', 2, 'short', 'text', 'step', files=frozenset({'fees.py'}), family='same', subject='same FEE',
                   parts=(('|'.join(places), places, 'on (days=5): late_fee returns 4, preview_fee returns 6', 'decide'),))
    sites = (*places, 'fees.py:close')
    resolved = tuple((frozenset({'fees:' + site.partition(':')[2]}), frozenset()) for site in sites)
    fees = Known('fee-copies', sites, 'The preview charges 3 per late day, the invoice 2', 'ask',
                 ask='Which daily late fee is right, 2 or 3?', finding='same:FEE',
                 nodes=frozenset(node for nodes, _ in resolved for node in nodes), resolved=resolved)

    def known(*touched):
        lines, _ = deliver([copies], touched_functions={'|'.join(places), *touched}, touched_files={'fees.py'}, known=[fees])
        assert kinds(lines) == [('known', 'known.fee-copies', '|'.join(places))], lines
        return lines[0].text, lines[0].places
    assert known('fees:preview_fee') == ('known.fee-copies at fees.py:preview_fee (1 of 2 places): Which daily late fee is '
                                         'right, 2 or 3?', ('fees.py:preview_fee',))
    assert known('fees:late_fee', 'fees:preview_fee')[0] == ('known.fee-copies at fees.py:late_fee, fees.py:preview_fee: '
                                                             'Which daily late fee is right, 2 or 3?')
    assert known('fees:close') == ('known.fee-copies at fees.py:late_fee, fees.py:preview_fee: Which daily late fee is '
                                   'right, 2 or 3?', places)


def test_a_file_level_member_is_touched_through_the_findings_files():
    columns = issue('columns:db.sql~schema.prisma', 'columns', ('', 'db.sql:3'), files={'db.sql', 'schema.prisma'})
    assert deliver([columns], touched_functions={'m:f'}, touched_files=()) == ([], 0)
    lines, _ = deliver([columns], touched_functions=(), touched_files={'schema.prisma'})
    assert kinds(lines) == [('before', 'columns:db.sql~schema.prisma', '')] and lines[0].places == ('db.sql:3',)
    fresh = issue('input:known.x', 'input', ('', '.flowguard/known.toml:3'), fresh=[''])
    assert kinds(deliver([fresh], touched_functions=(), touched_files=())[0]) == [('red', 'input:known.x', '')]


def test_lines_are_unique_by_kind_name_and_function_and_follow_the_order_of_kinds():
    extra = [Line('not compared', 'not compared', '', '2 functions (async) '), Line('loosened', 'loosened:except', '', 'x'),
             Line('changed', 'changed:m:f', 'm:f', 'a'), Line('impact', 'impact:m:f', 'm:f', 'b'),
             Line('changed', 'changed:m:f', 'm:f', 'second copy is dropped'), Line('red', 'pair:A>B', 'm:f', 'merged red')]
    lines, _ = deliver([PAIR, PAIR], touched_functions={'m:g'}, touched_files=(), known=[entry('k', 'fix', 'gone:x')],
                       ran={'pair'}, extra=extra)
    assert kinds(lines) == [('red', 'pair:A>B', 'm:f'), ('before', 'pair:A>B', 'm:g'), ('changed', 'changed:m:f', 'm:f'),
                            ('impact', 'impact:m:f', 'm:f'), ('loosened', 'loosened:except', ''), ('not compared', 'not compared', '')]
    assert lines[0].text == 'subject pair:A>B: src/a.py:f writes A' and lines[2].text == 'a'
    assert [line.kind for line in lines] == sorted((line.kind for line in lines), key=signals.KINDS.index)
    # 'gone:x' names no family, so its entry is never called fixed.
    assert signals.family_of('gone:x') == '' and signals.family_of('pair:A>B') == 'pair'


def test_a_finding_without_family_subject_or_parts_and_an_unknown_kind_or_act_are_refused():
    with pytest.raises(ValueError, match='family'):
        deliver([Issue('pair:A>B', 2, 's', 't', 'st')], touched_functions=(), touched_files=())
    with pytest.raises(ValueError, match='subject'):
        deliver([Issue('pair:A>B', 2, 's', 't', 'st', family='pair', subject='together A')], touched_functions=(), touched_files=())
    with pytest.raises(ValueError, match='fresh'):
        deliver([issue('pair:A>B', 'pair', ('m:f', 'a.py:f'), fresh=['m:g'])], touched_functions=(), touched_files=())
    with pytest.raises(ValueError, match='kind'):
        deliver([], touched_functions=(), touched_files=(), extra=[Line('lead', 'x')])
    with pytest.raises(ValueError, match='act'):
        deliver([], touched_functions=(), touched_files=(), known=[entry('k', 'later')])
