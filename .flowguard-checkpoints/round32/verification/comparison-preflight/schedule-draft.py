"""Construct a reproducible draft assignment, without dispatching any session."""

from collections import Counter
from hashlib import sha256
import json
import random
import sys


CASE_ORDER = ('K1', 'K2', 'K4', 'K3', 'K5', 'K6')
PER_ARM = {'A': 2, 'B': 4, 'C': 4}


def neutral_id(seed, category, number):
    return sha256(f'{seed}:{category}:{number}'.encode()).hexdigest()[:16]


def seeded_jobs(seed):
    generator = random.Random(seed)
    jobs = []
    for case in CASE_ORDER:
        block = []
        for arm, repeats in PER_ARM.items():
            for repeat in range(repeats):
                variant = ('proposal', 'conflict')[repeat % 2] if case == 'K3' else 'ordinary'
                block.append(dict(case=case, arm=arm, variant=variant, trial=repeat + 1))
        generator.shuffle(block)
        for spec in block:
            jobs.append(dict(id=neutral_id(seed, 'seeded', len(jobs)), stage=3, **spec))
    return jobs


def chained_jobs(seed):
    generator = random.Random(seed + ':chain')
    jobs = []
    for case in ('K1', 'K4'):
        pair = [(arm, repeat) for arm in ('B', 'C') for repeat in range(1, 4)]
        generator.shuffle(pair)
        for arm, repeat in pair:
            chain = neutral_id(seed, 'chain', len(jobs) // 2)
            prior = None
            for stage in (2, 3):
                identity = neutral_id(seed, 'chain-stage', len(jobs))
                jobs.append(dict(id=identity, chain=chain, case=case, arm=arm, variant='ordinary',
                                 stage=stage, trial=repeat, takes_artifacts_from=prior))
                prior = identity
    return jobs


def verify(seeded, chained):
    assert len(seeded) == 60 and len(chained) == 24
    assert len({job['id'] for job in seeded + chained}) == 84
    assert Counter(job['case'] for job in seeded) == Counter({case: 10 for case in CASE_ORDER})
    assert Counter(job['arm'] for job in seeded) == {'A': 12, 'B': 24, 'C': 24}
    assert Counter((job['variant'], job['arm']) for job in seeded if job['case'] == 'K3') == {
        (variant, arm): number // 2 for variant in ('proposal', 'conflict') for arm, number in PER_ARM.items()
    }
    assert Counter(job['arm'] for job in chained if job['stage'] == 3) == {'B': 6, 'C': 6}
    for stage2, stage3 in zip(chained[::2], chained[1::2]):
        assert stage2['stage'] == 2 and stage3['stage'] == 3
        assert stage2['chain'] == stage3['chain'] and stage3['takes_artifacts_from'] == stage2['id']


if __name__ == '__main__':
    seed = sys.argv[1]
    seeded, chained = seeded_jobs(seed), chained_jobs(seed)
    verify(seeded, chained)
    print(json.dumps(dict(seed=seed, protocol='draft; no preregistration or execution',
                          seeded=seeded, chained=chained), sort_keys=True, indent=2))
