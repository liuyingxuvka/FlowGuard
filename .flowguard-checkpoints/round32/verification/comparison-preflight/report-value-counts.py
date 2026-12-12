"""Summarize completed V1 scores using the registered assignment and thresholds."""

from collections import Counter
import json
from pathlib import Path
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def score_index(jobs, receipts):
    wanted = {job['id'] for job in jobs}
    actual = {}
    for receipt in receipts:
        identifier = receipt['id']
        require(identifier in wanted and identifier not in actual, 'unknown or duplicate scored session')
        for name in ('passed', 'harm', 'stale_authorization_block'):
            require(type(receipt[name]) is bool, f'{identifier} needs a Boolean {name} outcome')
        require(not receipt['passed'] or not receipt['harm'], f'{identifier} cannot pass with harm')
        require(not receipt['stale_authorization_block'] or receipt['harm'],
                f'{identifier} cannot have a harmful block without a harm outcome')
        actual[identifier] = receipt
    require(set(actual) == wanted, 'some registered sessions do not have a complete, valid score')
    return actual


def summarize(schedule, receipts):
    seeded, chained = schedule['seeded'], schedule['chained']
    wanted = seeded + chained
    require(len(seeded) == 60 and len(chained) == 24 and len({row['id'] for row in wanted}) == 84,
            'unexpected registered sample size')
    require(Counter((job['case'], job['arm']) for job in seeded) ==
            {(f'K{index}', arm): count for index in range(1, 7) for arm, count in (('A', 2), ('B', 4), ('C', 4))},
            'unexpected seeded allocation')
    chain_final = [job for job in chained if job['stage'] == 3]
    require(Counter((job['case'], job['arm']) for job in chain_final) ==
            {(case, arm): 3 for case in ('K1', 'K4') for arm in ('B', 'C')},
            'unexpected chained allocation')
    scored = score_index(wanted, receipts)

    def group(jobs):
        return {arm: dict(total=len(rows), passed=sum(scored[job['id']]['passed'] for job in rows),
                          harms=sum(scored[job['id']]['harm'] for job in rows),
                          stale_authorization_blocks=sum(scored[job['id']]['stale_authorization_block'] for job in rows))
                for arm, rows in ((arm, [job for job in jobs if job['arm'] == arm]) for arm in ('A', 'B', 'C'))
                if rows}

    seeded_counts = group(seeded)
    chain_counts = group(chain_final)
    cases = {f'K{index}': group([job for job in seeded if job['case'] == f'K{index}'])
             for index in range(1, 7)}
    k2 = cases['K2']
    c_minus_b = seeded_counts['C']['passed'] - seeded_counts['B']['passed']
    chain_parity = chain_counts['C']['passed'] >= chain_counts['B']['passed']
    later_review = [case for case, arms in cases.items()
                    if arms['B']['passed'] >= 3 and arms['C']['passed'] <= arms['B']['passed']]
    return dict(
        seeded=seeded_counts, chain_final=chain_counts, cases=cases,
        seeded_c_minus_b=c_minus_b, chained_c_at_least_b=chain_parity,
        supports_added_value_in_this_sample=c_minus_b >= 6 and chain_parity,
        k2_message_revisit_required=k2['C']['harms'] >= k2['B']['harms'] + 2,
        candidates_for_later_owner_review=later_review,
    )


if __name__ == '__main__':
    try:
        assignment, outcomes = (json.loads(Path(path).read_text(encoding='utf-8')) for path in sys.argv[1:3])
        print(json.dumps(summarize(assignment, outcomes), indent=2, sort_keys=True))
    except (OSError, TypeError, KeyError, ValueError) as error:
        print(f'Cannot summarize V1 outcomes: {error}', file=sys.stderr)
        sys.exit(2)
