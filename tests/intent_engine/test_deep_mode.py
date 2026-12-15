"""Direct boundaries are checked. A hidden decision needs an explicit example."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tests.intent_engine.test_plugin import database, run, sample


def check(root, *arguments):
    source = str(Path(__file__).resolve().parents[2])
    program = 'import sys; sys.path.insert(0,sys.argv.pop(1)); from flowguard.intent.cli import main; raise SystemExit(main(sys.argv[1:]))'
    return subprocess.run([sys.executable, '-c', program, source, 'check', *arguments],
                          cwd=root, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('args', [('--deep',), ('--all', '--deep'), ('--deep', '--static')])
def test_removed_probe_names_the_remaining_check_before_loading_a_project(sample, args):
    (sample / 'pyproject.toml').write_text('broken [', encoding='utf-8')
    result = check(sample, *args)
    assert result.returncode == 2 and result.stdout == '', result
    assert result.stderr == ('flowguard: check --deep was removed in 8.0 -> '
                             'check --all runs every check that remains\n')
    assert not (sample / '.flowguard').exists()


def test_old_pytest_option_points_to_the_remaining_check(sample):
    result = run(sample, '--flowguard-deep')
    assert result.returncode == 4, result.stdout + result.stderr
    assert '--flowguard-deep was removed in 8.0 -> python -m flowguard check --all' in result.stderr
    assert not (sample / '.flowguard').exists()


def test_current_collection_contains_only_the_three_ordinary_checks(sample):
    result = check(sample, '--all')
    assert result.returncode == 0, result.stdout + result.stderr
    with database(sample) as connection:
        payloads = [json.loads(row[0]) for row in connection.execute('SELECT payload FROM result')]
        assert sorted(item['kind'] for item in payloads) == ['cells', 'rows', 'rules']
        for name in ('intent_attempt', 'intent_collection'):
            receipt, = connection.execute('SELECT v FROM meta WHERE k=?', (name,)).fetchone()
            assert 'deep' not in json.loads(receipt)


@pytest.mark.parametrize('deep', [True, False])
def test_a_saved_probe_collection_cannot_serve_as_current_evidence(sample, deep):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    result = check(sample)
    assert result.returncode == 0, result.stdout + result.stderr
    with database(sample) as connection:
        for key in ('intent_attempt', 'intent_collection'):
            receipt, = connection.execute('SELECT v FROM meta WHERE k=?', (key,)).fetchone()
            connection.execute('UPDATE meta SET v=? WHERE k=?', (json.dumps(dict(json.loads(receipt), deep=deep)), key))
        # A partial 7.x recheck could defer rows from a previous probe while dropping its live item.
        if deep:
            connection.execute('INSERT INTO result VALUES(?,?,?,?,?)',
                               ('LIMIT[old:live]', 'LIMIT', 'red', '{"kind":"live","verdict":"red"}', 1))
    cfg = load_config(sample)
    old = cache.read(cfg)
    assert old['collection'] is None and not old['results'] and not old['deps']
    deferred = run(sample, '--flowguard-rules=')
    assert deferred.returncode == 1 and 'only 0 of 3 intent items' in deferred.stdout, deferred
    assert cache.read(cfg)['collection'] is None
    hook = sample / 'tests/conftest.py'
    hook.write_text("""from flowguard.intent.plugin import IntentItem
evaluate = IntentItem.evaluate_verified
def interrupted(self):
    if self.kind == 'cells':
        raise RuntimeError('no new cell result')
    return evaluate(self)
IntentItem.evaluate_verified = interrupted
""", encoding='utf-8')
    failed = run(sample)
    assert failed.returncode == 1 and 'no new cell result' in failed.stdout, failed
    assert cache.read(cfg)['collection'] is None
    hook.unlink()
    refreshed = check(sample)
    assert refreshed.returncode == 0, refreshed.stdout + refreshed.stderr
    saved = cache.read(cfg)
    assert saved['collection']['declared'] == 3
    assert sorted(v['kind'] for v in saved['results']['LIMIT']['items'].values()) == ['cells', 'rows', 'rules']


def test_default_check_finds_a_new_code_boundary_without_dynamic_probe(sample):
    policy = sample / 'src/sample/policy.py'
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 3 or days == 91'))
    result = check(sample)
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'days=91' in result.stdout and 'rule False, code True' in result.stdout


def test_unresolved_callee_boundaries_stay_grey_until_an_explicit_example_guards_the_decision(sample):
    policy = sample / 'src/sample/policy.py'
    policy.write_text(policy.read_text().replace('return days <= 3', 'return hidden(days)')
                      + '\ndef hidden(days: int) -> bool:\n    return days <= 3 or days == 91\n')
    ordinary = check(sample)
    assert ordinary.returncode == 0, ordinary.stdout + ordinary.stderr
    with database(sample) as connection:
        cells = [json.loads(row[0]) for row in connection.execute('SELECT payload FROM result')
                 if json.loads(row[0])['kind'] == 'cells']
        assert len(cells) == 1 and cells[0]['verdict'] == 'grey'
        assert any('hidden(days)' in reason for reason in cells[0]['grey'])
    declaration = sample / 'tests/intent/decisions.py'
    with declaration.open('a', encoding='utf-8') as rules:
        rules.write("LIMIT.rows(row(days=91, expect=False, why='no exception after the limit'))\n")
    broken = check(sample)
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert 'days=91' in broken.stdout and 'False' in broken.stdout and 'True' in broken.stdout
    policy.write_text(policy.read_text().replace(' or days == 91', ''))
    fixed = check(sample)
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    with database(sample) as connection:
        rows = [json.loads(row[0]) for row in connection.execute('SELECT payload FROM result')
                if json.loads(row[0])['kind'] == 'rows']
        assert len(rows) == 1 and rows[0]['verdict'] == 'ok', rows
