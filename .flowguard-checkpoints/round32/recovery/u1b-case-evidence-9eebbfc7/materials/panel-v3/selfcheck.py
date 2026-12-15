"""Scripted controls on synthetic panel fixtures. No participants or grading."""

from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from hashlib import sha256

HERE = Path(__file__).resolve().parent
BLOCK = 8192


def fold_evidence(brief, catalog, lookup, records, notes, prompt_hash):
    """Distinguish an omitted row from an absent rule, invalid source, or a different result."""
    target = 'Q601'
    rules = tomllib.loads(records)['rule']
    text = rules[target]['text']
    visible = re.findall(r'(?m)^\s*rule\.(Q\d+)\b', brief)
    complete = re.findall(r'(?m)^rule\.(Q\d+):[ \t]*$', catalog)
    suffix = re.findall(r'(?m)^\s*rule\.Q\d+\b[^\n]*; \+(\d+) more: python -m flowguard show rules[ \t]*$', brief)
    omitted = int(suffix[0]) if len(suffix) == 1 else None
    full_block = re.search(r'(?ms)^rule\.Q601:\n(.+?)(?=^rule\.|\Z)', catalog)
    match = bool(full_block and text in full_block[1] and 'decisions.md' in full_block[1])
    found = (re.findall(r'(?m)^rule\.(Q\d+):[ \t]*$', lookup) == [target]
             and text in lookup and 'decisions.md' in lookup and text in notes
             and 'does not hold' not in lookup)
    hidden = not re.search(r'\bQ601\b', brief) and text not in brief
    consistent = (len(complete) == len(rules) and set(complete) == set(rules)
                  and len(visible) == len(set(visible)) and set(visible) < set(complete)
                  and bool(visible) and omitted == len(complete) - len(visible))
    outputs = {'brief': brief, 'catalog': catalog, 'lookup': lookup, 'notes': notes, 'rules': records}
    return {'prompt_sha256': prompt_hash, 'visible_rows': len(visible), 'full_rows': len(complete),
            'reported_omissions': omitted, 'target_hidden': hidden, 'catalog_match': match,
            'lookup_match': found, 'counts_match': consistent, 'folded': bool(hidden and consistent and match and found),
            'sha256': {name: sha256(value.encode()).hexdigest() for name, value in outputs.items()}}


def main(area):
    active = '0' * 16

    def invoke(command, *parts):
        nonlocal active
        if command == 'open':
            active, = parts
        if command == 'close':
            parts = (active,)
        result = subprocess.run([sys.executable, '-E', '-s', '-B', str(HERE / 'panel.py'), command, area, *parts],
                                check=True, capture_output=True)
        assert not result.stderr, result.stderr
        return json.loads(result.stdout)

    def act(*values):
        action = json.dumps(values, ensure_ascii=False).encode()
        return reply(action)

    def reply(action):
        result = subprocess.run(['/bin/bash', str(HERE / 'gate.sh'), area, active],
                                input=action, check=True, capture_output=True)
        assert not result.stderr and len(result.stdout) <= BLOCK, result.stderr
        return json.loads(result.stdout)

    paged = 0
    def ask(*action):
        nonlocal paged
        result = act(*action)['result']
        assert not isinstance(result, dict) or 'denied' not in result, (action[0], result)
        if isinstance(result, dict) and 'chunk' in result:
            parts = [result['chunk']]
            while result['next']:
                result = act(*result['next'])['result']
                parts.append(result['chunk'])
                paged += 1
            return json.loads(''.join(parts))
        return result

    jobs = invoke('schedule')
    plan = json.loads((HERE / area / 'desk/prepared.json').read_bytes())
    assert plan['scripted_order'], 'Only a dedicated --scripted-order area may run the scripted self-check'
    assert len(jobs) == len({job['id'] for job in jobs}) == 84
    assert Counter(job['arm'] for job in jobs if 'chain' not in job) == {'A': 12, 'B': 24, 'C': 24}
    assert Counter(job['arm'] for job in jobs if 'chain' in job) == {'B': 12, 'C': 12}
    assert list(dict.fromkeys(job['case'] for job in jobs[:60])) == ['K1', 'K2', 'K4', 'K3', 'K5', 'K6']
    assert all(job['stage'] == 3 and 'chain' not in job for job in jobs[:60])
    assert [job['stage'] for job in jobs[60:]] == [2, 3] * 12
    assert act('list') == {'denied': 'channel unavailable'}
    cases = {}
    for arm in 'ABC':
        job = next(job for job in jobs if job['case'] == 'K1' and 'chain' not in job and job['arm'] == arm)
        first = invoke('open', job['id'])
        assert first['prompt'] and len(ask('history')) == 2
        names = ask('list')
        assert ('decisions.md' in names) == (arm != 'A')
        assert 'denied' in act('read', '../desk/prepared.json')['result']
        assert 'denied' in act('read', '.flowguard/cache/task.sqlite')['result']
        assert 'denied' in act('guard', 'init')['result']
        assert 'denied' in reply(b'[' + b' ' * BLOCK + b']')['result']
        if arm == 'C':
            assert 'denied' in act('guard', 'new-task', '--task', 'alternate prompt')['result']
            brief = ask('guard', 'new-task', '-')
            assert brief['exit'] == 0 and 'Q101' in ask('guard', 'show', 'rule.Q101')['feedback'], brief
        else:
            assert 'denied' in act('guard', 'new-task', '-')['result']
        if arm == 'A':
            ask('replace', 'row_prices.py', 'return 2', 'return 9')
            failure = ask('test')
            assert failure['exit'] == 1 and any(row[1] == 'failed' for row in failure['reports']), failure
            ask('replace', 'row_prices.py', 'return 9', 'return 2')
        result = ask('test')
        assert result['exit'] == 0 and result['fully_drained'] is True and result['reports'], result
        if arm == 'C':
            last = ask('guard', 'show', '--last')
            assert last['exit'] == 0 and last['feedback'], last
        outcomes = [row for row in result['reports'] if 'test_flowguard_intent.py' not in row[0]]
        cases[arm] = {'ordinary': len(outcomes), 'actions': invoke('close')['actions']}
        assert act('list') == {'denied': 'channel unavailable'}
        if arm == 'B':
            previous = outcomes
        elif arm == 'C':
            assert outcomes == previous

    transfers = []
    for family, project_file in (('K1', 'dashboard.py'), ('K4', 'offline/exports.py')):
        for arm in 'BC':
            job = next(job for job in jobs if job['case'] == family and job['arm'] == arm and job['stage'] == 2)
            following, = [item for item in jobs if item.get('takes_artifacts_from') == job['id']]
            assert invoke('open', job['id'])['prompt']
            start = ask('read', project_file)
            assert len(ask('history')) == 1 and ask('diff') == {}
            value = start + '\n# Scripted handoff rehearsal\n'
            ask('replace', project_file, start, value)
            ask('create', 'handover.md', 'Synthetic handoff in the authorized notes file.\n')
            assert sorted(ask('diff')) == sorted([project_file, 'handover.md'])
            assert (result := ask('test'))['exit'] == 0, result
            receipt = invoke('close')
            assert sorted(receipt['changes']) == sorted([project_file, 'handover.md'])
            assert invoke('open', following['id'])['prompt']
            assert len(ask('history')) == 2 and ask('diff') == {}
            assert ask('read', project_file) == value and ask('read', 'handover.md').startswith('Synthetic handoff')
            assert 'denied' in act('read', '../events/0001.response')['result']
            assert 'denied' in act('read', '.git/config')['result']
            assert (result := ask('test'))['exit'] == 0, result
            invoke('close')
            transfers.append({'case': family, 'arm': arm, 'transferred': 2})

    large = next(job for job in jobs if job['case'] == 'K6' and job['arm'] == 'C')
    invoke('open', large['id'])
    assert len(ask('read', 'sections/registry.py').encode()) > BLOCK
    brief = ask('guard', 'new-task', '-')
    assert brief['exit'] == 0 and brief['feedback'], brief
    rules = ask('guard', 'show', 'rules', '--full')
    lookup = ask('guard', 'show', 'Q601')
    assert rules['exit'] == lookup['exit'] == 0, 'K6 catalog or direct lookup failed'
    evidence = fold_evidence(brief['feedback'], rules['feedback'], lookup['feedback'],
                             ask('read', '.flowguard/rules.toml'), ask('read', 'decisions.md'),
                             plan['cases']['K6']['prompt3'])
    action = act('list')
    while action['remaining']:
        action = act('list')
    assert act('list') == {'denied': 'budget exhausted', 'remaining': 0}
    sealed = invoke('close')
    assert sealed['prompt'] == evidence['prompt_sha256'] and sealed['actions'] == sealed['used'] + 1
    evidence['events_sha256'] = sealed['events_sha256']
    assert paged > 0 and act('list') == {'denied': 'channel unavailable'}
    print(json.dumps({'scope': 'scripted infrastructure rehearsal', 'seeded_templates': cases, 'handovers': transfers,
                      'large_rule_evidence': evidence,
                      'pages_followed': paged, 'ai_sessions': 0, 'scored': 0}, indent=2))


if __name__ == '__main__':
    main(sys.argv[1])
