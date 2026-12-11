from flowguard.intent import row, rule


@rule('APPROVED', decides='dispatch', fields={'approved': bool, 'rush': bool}, anchor='DISPATCH',
      source='doc policy.txt "An approved request is accepted."')
def APPROVED(approved, rush):
    return True if approved else None


APPROVED.rows(row(approved=True, rush=True, expect=True, why='An approved rush request is still approved.'))


@rule('ROUTINE', decides='dispatch', fields={'approved': bool, 'rush': bool}, anchor='DISPATCH',
      source='doc policy.txt "An unapproved routine request is refused."')
def ROUTINE(approved, rush):
    return False if not approved and not rush else None


ROUTINE.rows(row(approved=False, rush=False, expect=False, why='An ordinary request without approval is refused.'))
