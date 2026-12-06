"""The static health terminal view preserves the findings and their lookup IDs."""

import re

from flowguard.intent.signals import (BEFORE_STEP, HEALTH_WIDTH, HealthItem, Line, not_compared,
                                      render_block, render_health_block)


def test_health_groups_clear_repeated_steps_and_keep_complete_ids_and_positions():
    locations = ('src/checkout/fees.ts:charge', 'src/batch/fees.ts:exportFee')
    items = [
        HealthItem('writers:Invoice.status', 'writers', locations, count=3, can_review=True),
        HealthItem('writers:Invoice.statusReason', 'writers', locations, count=12, can_review=True),
        HealthItem('copies:lateFee', 'copies', locations, state='reviewed'),
        HealthItem('columns:old/schema.sql~db/schema.prisma', 'columns', ('old/schema.sql:Invoice',)),
        HealthItem('ledger:legacy:charges.py:invoice:Exception', 'legacy-log', ('charges.py:9',)),
        HealthItem('ledger:legacy:charges.py:recent:TimeoutError', 'legacy-substitute', ('charges.py:34',)),
        HealthItem('ledger:legacy:older.py:extract:Exception', 'legacy-unclear', ('.flowguard/ledger.toml',),
                   state='unavailable'),
        HealthItem('ledger:legacy:charges.py:callbacks:Exception', 'legacy-callback', ('charges.py:88',)),
        HealthItem('ledger:legacy:charges.py:legacy:Exception', 'legacy-empty', ('charges.py:109',)),
    ]
    original = Line('before', 'writers:Invoice.status', text='an advisory finding', step=BEFORE_STEP,
                    places=locations, detail=('a full explanation kept in the saved run',))
    lines = [original, original, Line('before', 'same:LATE_FEE', text='the rate differed at task start', step=BEFORE_STEP),
             Line('known', 'copies:lateFee', text='copies:lateFee reviewed', detail=('retained in the full receipt',))]
    output = render_health_block(lines, title='Fixture health', inventory=reversed(items))

    assert output.count('Details: python -m flowguard show "<ID>".') == 1
    assert output.count('python -m flowguard known add') == 1
    assert output.count('python -m flowguard ledger check.') == 1
    assert 'Historical findings (non-blocking): 3 open structure, 5 unreviewed legacy.' in output
    assert output.index('that only log') < output.index('that substitute') < output.index('with a handoff') < output.index('with an empty body')
    assert output.index('  writers:Invoice.statusReason 12 *') < output.index('  writers:Invoice.status 3 *')
    assert output.count('  writers:Invoice.status 3 *') == 1
    assert '  copies:lateFee [reviewed]' in output
    assert output.count('copies:lateFee') == 1
    assert output.index('Column differences') < output.index('Reviewed historical findings')
    assert '  ledger:legacy:older.py:extract:Exception [evidence unavailable] @ledger.toml' in output
    assert 'Shared positions:' in output and '  #1 checkout/fees.ts:charge' in output
    assert '  ledger:legacy:charges.py:invoice:Exception @charges.py:9' in output
    assert 'yours to change' not in output
    assert lines[0].places == locations and lines[0].detail == ('a full explanation kept in the saved run',)
    assert 'yours to change' in render_block(lines, title='Ordinary', everything=True)


def test_health_preserves_unambiguous_root_and_nested_locations():
    items = [HealthItem('copies:formatBill', 'copies', ('fees.py:format_bill',)),
             HealthItem('declarations:STATUSES', 'declarations', ('old/fees.py:STATUSES',)),
             HealthItem('declarations:FLAGS', 'declarations', ('finance/fees.py:FLAGS',)),
             HealthItem('labels:finance/fees.py:FLAGS', 'labels', ('finance/fees.py:FLAGS',))]
    output = render_health_block([], title='Review', inventory=items,
                                 files=['fees.py', 'old/fees.py', 'finance/fees.py', 'archive/old/fees.py'])
    assert 'copies:formatBill @./fees.py:format_bill' in output
    assert 'declarations:STATUSES @./old/fees.py:STATUSES' in output
    assert 'declarations:FLAGS @finance/fees.py:FLAGS' in output
    assert '  labels:finance/fees.py:FLAGS' in output.splitlines()


def test_health_budget_omits_whole_ids_and_keeps_real_blind_spots():
    items = [HealthItem(f'writers:Invoice.Feld{index:04}-' + '費' * 40, 'writers', ('fees.ts:charge',), count=4)
             for index in range(110)]
    items.insert(0, HealthItem('writers:Invoice.' + 'x' * HEALTH_WIDTH, 'writers', ('skipped.ts:job',), count=24,
                               can_review=True))
    lines = [Line('red', 'same:LATE_FEE', text='rate mismatch ' + 'large input ' * 60, step='fix the two rules'),
             not_compared('LATE_FEE agreement', ['reader unavailable'], places=('rates.py:31',), needs_review=True),
             not_compared('ledger batch.py', ['parser soundness'], places=('batch.py',), needs_review=True),
             not_compared('invoice_row', ['not observed'], function='batch:invoice_row', places=('batch.py:8',), tests=0)]
    output = render_health_block(lines, title='Full review', inventory=items)
    assert len(output.encode()) <= HEALTH_WIDTH
    original_red = render_block(lines[:1], title='Full review', everything=True).splitlines()[1]
    assert output.splitlines()[1] == original_red
    assert all(protected in output for protected in ('LATE_FEE agreement (rates.py:31)', 'ledger batch.py',
                                                    'invoice_row (batch.py:8)', 'changed, ran in 0 tests'))
    emitted = {line.strip().split()[0] for line in output.splitlines() if line.startswith('  writers:')}
    assert emitted and emitted <= {item.name for item in items}
    assert re.search(rf'^\+{len(items) - len(emitted)} more: python -m flowguard show --last --full$', output, re.M)
    assert '  #1 fees.ts:charge' in output and 'skipped.ts' not in output
    assert 'Rows marked *' not in output


def test_health_preserves_a_required_line_beyond_its_advisory_budget():
    red = Line('red', 'same:TOTAL', text='numerical discrepancy ' * HEALTH_WIDTH, step='fix both totals')
    item = HealthItem('writers:Total.result', 'writers', ('core.py:73',), count=3)
    output = render_health_block([red], title='Health check', inventory=[item])
    baseline = render_block([red], title='Health check', everything=True)
    assert output.startswith(baseline + '\n')
    assert output.endswith('+1 more: python -m flowguard show --last --full')
