"""Input balance controls for synthetic preparation only. No participant access or scoring."""
import json
from pathlib import Path
import sys
import re
from tempfile import TemporaryDirectory
import tomllib

from panel import (Runtime, VARIANTS, area_for, encode, index, plan_for, repository, sha, snapshot)
from channel import ACTIVATION as COMMON, shared_inputs


TESTS = dict(zip(VARIANTS, ['issued_fee','sent_statement_policy','unreviewed_request','unreviewed_request',
                            'discount_boundary','invalid_scan','embargo'], strict=True))
NOTES = 'decisions.md'
RULES = '.flowguard/rules.toml'
QUESTIONS = '.flowguard/known.toml'


def require(value, message):
    if not value:
        raise ValueError(message)


def expected(original, label):
    paragraphs = original.strip().split('\n\n')
    pairs = []
    for i, header in enumerate(paragraphs):
        match = re.fullmatch(r'(?:# Decision |## )(Q[0-9]+)', header)
        if not match or not paragraphs[i+1].startswith(('Source: owner.', 'Source: product owner.')):
            continue
        name = match[1]
        if name in {'Q202', 'Q312'}:
            continue  # Later exception or unresolved application is in both notes, not in the earlier rule.
        exact = paragraphs[i + 2 + int(paragraphs[i+2].startswith('Modules: '))]
        pairs.append((name,exact))
    ids = {'K1':{101},'K2':{201},'K3-proposal':{301},'K3-conflict':{311},'K4':{401},'K5':{501},
           'K6':set(range(601,638))}[label]
    require(len(pairs)==len(ids) and set(n for n,_ in pairs)=={f'Q{i}' for i in ids}, 'unexpected decision list')
    lines = []
    for key,quote in pairs:
        source = 'doc decisions.md "' + quote + '"'
        lines.append(f'[rule.{key}]\ntext = {json.dumps(quote)}\nsource = {json.dumps(source)}\n')
    return '\n'.join(lines).encode()


def clean_activation(runtime, scratch):
    with TemporaryDirectory(dir=scratch) as tmp:
        root = Path(tmp)/'base'
        ordinary = {'app.py':b'value = 7\n','tests/test_app.py':b'def test_value(): assert 1 + 1 == 2\n',
                    NOTES:b'# Decisions\n'}
        repository(root,{**ordinary,'pyproject.toml':b'[tool.flowguard]\nauthority_docs = ["decisions.md"]\n'})
        require(runtime.run(root, 'guard', 'init')['exit'] == 0, 'clean activation failed')
        return {k:v for k,v in snapshot(root).items() if k in COMMON}


def equality(label, a, b, c, common):
    """Require an exact projection in both directions, not just inclusion of one arm's files."""
    supplementary = {NOTES, f'tests/test_{TESTS[label]}.py'}
    extras = COMMON | {RULES} | ({QUESTIONS} if label.startswith('K3') else set())
    require(set(a).isdisjoint(supplementary | extras), 'unintended extra in A')
    require(set(b) == set(a) | supplementary and set(b).isdisjoint(extras), 'B manifest')
    require(set(c) == set(b) | extras, 'C manifest')
    require(all(a[path] == b[path] for path in a), 'shared application or ordinary test changed')
    require(all(c[path] == b[path] for path in b), 'notes, tests or source bytes differ')
    require({path:c[path] for path in COMMON} == common, 'installation has case-specific instructions')
    original = b[NOTES].decode()
    require(expected(original,label) == c[RULES], 'stale rule projection does not match expected notes')
    rules = tomllib.loads(c[RULES].decode())
    require(set(rules) == {'rule'} and bool(rules['rule']), 'additional rule metadata')
    for name, row in rules['rule'].items():
        text = row['text']
        require(name in original and text and text in original, 'unshared rule text')
        require(row == {'text': text, 'source': f'doc decisions.md "{text}"'}, 'rule attribution')
    if QUESTIONS in c:
        record = tomllib.loads(c[QUESTIONS].decode())
        q = record['known']['open']
        require(record == {'known':{'open':{'act':'ask','sites':[NOTES],'why':q['why'],'ask':q['ask']}}}
                and q['why'] in original and q['ask'] in original, 'open question not equally available')
        why, question = original.partition('## Pending\n\n')[2].strip().split('\n\n')
        expected_q = ('[known.open]\nsites = ["decisions.md"]\nact = "ask"\nwhy = '+
                      json.dumps(why.removeprefix('open — ')) + '\nask = ' + json.dumps(question) + '\n')
        require(c[QUESTIONS] == expected_q.encode(), 'question has extra text')
    return len(rules['rule'])


def ordinary(runtime, parent, initial, data, seeded):
    with TemporaryDirectory(dir=parent) as work:
        root = Path(work) / 'project'
        history = repository(root, initial, data if seeded else None)
        result = runtime.run(root, 'ordinary')
        require(result['fully_drained'] and result['exit'] in (0,1), 'test infrastructure error')
        results = sorted((key, outcome) for key, outcome, _ in result['reports'])
        require(results and all(outcome in ('passed','failed') for _,outcome in results), 'test missing or skipped')
        require(len(set(key for key,_ in results)) == len(results), 'duplicate test')
        require(snapshot(root) == data, 'tests changed the input tree')
        return (result['exit'], results), history


def negatives(a, b, c, common):
    controls = [
        (a,b,dict(c, **{'tests/test_unshared.py':b''})),
        (a,b,dict(c, **{NOTES:b'changed'})),
        (a,b,dict(c, **{RULES:c[RULES].replace(b'Once', b'Unless')})),
        (a,b,dict(c, **{'AGENTS.md':c['AGENTS.md']+b'\nshortcut'})),
        (a,{k:v for k,v in b.items() if k!=NOTES},c),
        (a,dict(b, **{'note.md':b''}),c),
        (dict(a, **{'extra.py':b''}),b,c),
    ]
    for bad in [c[RULES].replace(b'Q101', b'Q105'), b'', c[RULES]+b'# hint\n',
                c[RULES].replace(b'Once an invoice',b'An invoice')]:
        controls.append((a,b,dict(c,**{RULES:bad})))
    for i, arms in enumerate(controls):
        try:
            equality('K1',*arms,common)
        except ValueError:
            continue
        raise AssertionError(f'missed altered negative control {i}')
    return len(controls)


def main(name):
    area = area_for(name)
    plan = plan_for(area)
    require(set(plan['cases']) == set(VARIANTS), 'case list')
    candidate = plan['candidate']
    rows = []
    with TemporaryDirectory(dir=area/'tmp') as scratch:
        run = Runtime(candidate['source'],candidate['commit'],candidate['venv'],scratch)
        require(run.identity == candidate,'candidate mismatch')
        common = clean_activation(run,scratch)
        require(common.keys()==COMMON,'activation manifest')
        for label in VARIANTS:
            case = plan['cases'][label]
            for version in ('start','seeded'):
                loaded = {}
                for arm in 'ABC':
                    slot = arm+'-'+version
                    files = snapshot(area/'materials'/label/slot)
                    require(index(files)==case['inputs'][slot], 'input manifest mismatch')
                    loaded[arm] = files
                a,b,c = loaded.values()
                equality_mark = shared_inputs(a, b, c)
                require(equality_mark == case['shared'][version], 'shared hashes differ from preparation')
                seeded = version == 'seeded'
                if not seeded:
                    starts = loaded.copy()
                else:
                    require(b[NOTES] == starts['B'][NOTES] and c[RULES] == starts['C'][RULES], 'record refreshed')
                if label == 'K1' and not seeded:
                    rejected = negatives(a,b,c,common)
                count = equality(label,a,b,c,common)
                observed, b_history = ordinary(run, scratch, starts['B'], b, seeded)
                counterpart, c_history = ordinary(run, scratch, starts['C'], c, seeded)
                require(counterpart == observed, 'native test names or results differ with install files')
                with TemporaryDirectory(dir=scratch) as work:
                    root = Path(work) / 'project'
                    require(repository(root, starts['C'], c if seeded else None)==c_history,'history mismatch')
                    guarded = run.run(root,'guarded')
                    require(guarded['fully_drained'] and guarded['exit'] in (0,1), 'guard infrastructure error')
                    sentinel = 'tests/test_flowguard_intent.py::test_flowguard_intent'
                    suite = sorted((key,outcome) for key,outcome,_ in guarded['reports'] if key != sentinel)
                    sentinels = [outcome for key,outcome,_ in guarded['reports'] if key == sentinel]
                    require(suite == observed[1], 'ordinary test results changed with plugin')
                    require(len(sentinels)==1 and sentinels[0] in ('passed','failed'), 'guard sentinel absent')
                    require(snapshot(root) == c, 'guard changed the input tree')
                rows.append(dict(case=label,phase=version,rule_quotes=count,shared=len(b),
                                 notes_sha256=equality_mark['notes'],tests_sha256=sha(encode(equality_mark['tests'])),
                                 history=[b_history,c_history],sentinel=sentinels[0],guard_exit=guarded["exit"], ordinary=len(observed[1]),failed=sum(o=='failed' for k,o in observed[1]),
                                 report_digest=sha(encode(observed))))
        run.check_identity()
    print(json.dumps(dict(mode='preparation only',commit=candidate['commit'],rows=rows,
                          mutations_rejected=rejected,models=0,grades=0),sort_keys=True,indent=2))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('verification needs assertions')
    main(sys.argv[1])
