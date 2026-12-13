"""Synthetic independent truth check of direct paired-write statement coverage."""
from collections import Counter
from itertools import combinations, product
from flowguard.intent.owners import _held

# An outer if and a different test inside each arm. Four possible execution paths.
sites = [(), (1,), (-1,), (1, 2), (1, -2), (-1, 3), (-1, -3)]
runs = ((1, 2), (1, -2), (-1, 3), (-1, -3))
def active(site, run):
    return run[:len(site)] == site

def record(site):
    return dict(node='fees:Bill.adjust', file='fees.py', branches=list(site))

def matches(trigger, partners):
    f = 'fees:Bill.adjust'
    return _held(record(trigger), f, {f: 'direct'}, [(record(p), f) for p in partners])

totals = Counter()
for mask, trigger in product(product((False, True), repeat=7), sites):
    partners = [site for site, include in zip(sites,mask) if include]
    expected = all(any(active(p,r) for p in partners) for r in runs if active(trigger,r))
    a = matches(trigger, partners)
    b = matches(trigger, partners[::-1])
    assert a == b == (expected, None), (trigger,partners,expected,a,b)
    totals['covers' if expected else 'miss'] += 1

# Two different if statements, each of which might be related to the other.
for a, b in product((1,-1), (2,-2)):
    for prefix in [(), (3,), (3,4)]:
        trigger = (*prefix,a)
        partners = [(*prefix,b)]
        held, unsure = matches(trigger, partners)
        assert held and unsure, (trigger, partners)
        totals['unsure']+=1
        both = matches(trigger, [*partners,(*prefix,-b)])
        assert both == (True, None), (trigger,partners,both)
        totals['both']+=1
print(dict(totals), 'comparisons',sum(totals.values()))
