"""Verify a finished pair and preserve evidence for the D3 finding review."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
from pathlib import Path


PIN = '1978ef770b86001ab427941ea8888c304fefbe3d'
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
STATUS = re.compile(
    r'^(?P<node>[^\n]+?)\s+(?P<state>PASSED|FAILED|SKIPPED|XFAIL|XPASS|ERROR)'
    r'(?:\s+\[[ \d]+%\]|\s+\(|\s*$)'
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_checkout(root):
    def git(*parts):
        return subprocess.check_output(['git', '-C', str(root), *parts], text=True).strip()

    require(git('rev-parse', 'HEAD') == PIN, f'{root}: wrong checkout')
    require(git('rev-parse', '--is-shallow-repository') == 'false', f'{root}: shallow checkout')
    require(not git('status', '--porcelain'), f'{root}: unclean checkout')


def read_receipts(path):
    require(path.is_file(), f'{path}: missing completed database')
    wal = path.with_name(path.name + '-wal')
    require(not wal.exists() or wal.stat().st_size == 0, f'{path}: database still has an active WAL')
    with sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True) as connection:
        meta = dict(connection.execute(
            'SELECT k, v FROM meta WHERE k IN (?, ?, ?)',
            ('last_lines', 'intent_attempt', 'intent_collection'),
        ))
        result = {
            item: dict(rule=rule, verdict=verdict, payload=json.loads(payload))
            for item, rule, verdict, payload in connection.execute(
                'SELECT item, rule, verdict, payload FROM result ORDER BY item'
            )
        }
        readings = list(connection.execute(
            'SELECT test, outcome, kind, reason, phase FROM reading ORDER BY test'
        ))
    require(set(meta) == {'last_lines', 'intent_attempt', 'intent_collection'}, f'{path}: missing receipts')
    return {key: json.loads(value) for key, value in meta.items()}, result, readings


def outer_results(lines, ordinary):
    """Rejoin only identified split outer pytest lines in the two nested CLI controls."""
    fragmented={
        'tests/intent_engine/test_cli_incremental.py::test_changed_dependency_rechecks_the_parent_in_one_real_pytest_session',
        'tests/intent_engine/test_cli_incremental.py::test_the_scenario_test_body_runs_once_while_sealed_points_complete_its_flow',
    } & ordinary
    open_item=None
    for raw in lines:
        line=ANSI.sub('', raw)
        visible=next((name for name in fragmented if line.startswith(name+' Initialized intent sentinel, pytest plugin, CI fragment.')),None)
        closing=re.fullmatch(r'(?:PASSED|FAILED|SKIPPED|XFAIL|XPASS|ERROR)\s+\[ *[0-9]+%\]\s*',line)
        other=STATUS.match(line)
        if visible is not None:
            require(open_item is None,'overlapping outer item')
            open_item=visible
        elif closing is not None:
            require(open_item is not None,'unpaired verdict')
            yield open_item+' '+line
            open_item=None
        elif other is not None and other['node'] in ordinary:
            require(open_item is None,'missing previous verdict')
            yield line
        else:
            yield line
    require(open_item is None,'missing split verdict')


def read_native(path, complete, readings):
    ordinary = {
        item for item in complete
        if not item.startswith('tests/intent/') and item != 'tests/test_flowguard_intent.py::test_flowguard_intent'
    }
    require(ordinary, f'{path}: no ordinary items in the completed collection')
    recorded = {test: (outcome, phase) for test, outcome, _, _, phase in readings}
    require(set(recorded) == ordinary, f'{path}: final outer native records do not match the collection')
    outcomes = {}
    for line in outer_results(path.read_text(encoding='utf-8').splitlines(),ordinary):
        match = STATUS.match(ANSI.sub('', line))
        if match is None or (item := match['node']) not in ordinary:
            continue
        state = match['state']
        require(item not in outcomes or outcomes[item] == state, f'{path}: conflicting verdicts for {item}')
        outcomes[item] = state
    require(ordinary == set(outcomes), f'{path}: native outcomes missing for {sorted(ordinary - set(outcomes))[:10]}')
    for item, state in outcomes.items():
        reported_outcome, phase = recorded[item]
        expected = {
            'PASSED': ('passed', 'call'),
            'FAILED': ('failed', 'call'),
            'ERROR': ('failed', phase),
            'SKIPPED': ('skipped', phase),
            'XFAIL': ('skipped', phase),
            'XPASS': ('passed', 'call'),
        }[state]
        require((reported_outcome, phase) == expected, f'{path}: native status differs from outer report for {item}')
    return dict(sorted(outcomes.items()))


def canonical(value, root):
    if isinstance(value, dict):
        return {key: canonical(member, root) for key, member in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(member, root) for member in value]
    if isinstance(value, str):
        return value.replace(str(root), '{checkout}').replace('\r\n', '\n')
    return value


def load_arm(root, exit_status, deep):
    verify_checkout(root)
    require(exit_status in (0, 1), f'{root}: no interpretable completed command exit')
    cache = root / '.flowguard/cache'
    meta, results, readings = read_receipts(cache / 'task.sqlite')
    attempt = meta['intent_attempt']
    require(attempt == meta['intent_collection'], f'{root}: no completed current collection')
    require(attempt['deep'] is deep, f'{root}: receipt does not match mode')
    require(attempt['exit'] in (0, 1), f'{root}: native run ended abnormally')
    require(attempt['sentinel'] == 'ok' and not (attempt['missing'] or attempt['errors'] or attempt['deferred']),
            f'{root}: collection incomplete')
    require(attempt['declared'] == attempt['collected'] == attempt['selected'] == len(results) > 0,
            f'{root}: declaration counts do not match')
    complete = attempt['complete_collection']
    require(complete['collected_nodeids'] == complete['completed_nodeids'], f'{root}: not every item reached an outcome')
    last = meta['last_lines']
    baseline = last.get('baseline', '')
    require(last['scope'] == 'repo' and last['run'] == 'check' and last['version'] == '7.0.0'
            and isinstance(baseline, str) and len(baseline) >= 7 and PIN.startswith(baseline),
            f'{root}: wrong report source')
    require(exit_status == int(any(line['kind'] == 'red' for line in last['lines'])),
            f'{root}: command exit does not match the final report')
    live = {item: row for item, row in results.items() if row['payload'].get('kind') == 'live'}
    require(bool(live) is deep, f'{root}: live checks absent or in wrong mode')
    if deep:
        require(any(row['payload'].get('mutants', 0) for row in live.values()),
                f'{root}: no recorded mutations')
    attempt = {key: value for key, value in attempt.items() if key != 'stamp'}
    for row in results.values():
        row['payload'].pop('seconds', None)
    output = {
        'command_exit': exit_status,
        'attempt': attempt,
        'native': read_native(cache / 'check-output.txt', complete['collected_nodeids'], readings),
        'lines': last['lines'],
        'ignored_entries': last.get('ignored_entries', []),
        'compared': last['compared'],
        'results': results,
        'readings': readings,
        'live': sorted(live),
    }
    return canonical(output, root)


def pair(default, deep):
    require(default['native'] == deep['native'], 'ordinary test outcomes differ')
    defaults = default['results']
    both = deep['results']
    require(set(both) - set(deep['live']) == set(defaults), 'ordinary intent records differ in identity')
    return {
        'native_items': len(default['native']),
        'intent_items': [len(defaults), len(both)],
        'deep_probed_items': len(deep['live']),
        'changed_common_results': [item for item in defaults if defaults[item] != both[item]],
        'ordinary': default,
        'deep': deep,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ordinary', type=Path)
    parser.add_argument('ordinary_exit', type=int)
    parser.add_argument('deep', type=Path)
    parser.add_argument('deep_exit', type=int)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    ordinary = load_arm(args.ordinary.resolve(), args.ordinary_exit, False)
    deep = load_arm(args.deep.resolve(), args.deep_exit, True)
    output = pair(ordinary, deep)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: output[key] for key in
                      ('native_items', 'intent_items', 'deep_probed_items', 'changed_common_results')},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
