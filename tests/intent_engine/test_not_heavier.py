"""Count the work of the current daily commands against the pinned FlowGuard 7.0.0 runs."""

from tests.intent_engine._cli_fixture import report_slot
import json
import os
import sys
from pathlib import Path

import pytest

from flowguard.intent import cache
from flowguard.intent.config import load_config
from tests.intent_engine.fixtures import count_runs, reference_projects


REFERENCE = json.loads((Path(__file__).parent / 'fixtures/reference_7_0.json').read_text(encoding='utf-8'))
PYTHON_MINOR = f'{sys.version_info.major}.{sys.version_info.minor}'
# The committed captures are Linux runs at 1978ef77. On an interpreter with no capture,
# use the latest recorded interpreter's bounds without adding a platform allowance.
BASELINE = REFERENCE['counts'].get(PYTHON_MINOR, REFERENCE['counts']['3.13'])


def reference_project(directory, name):
    root = directory / 'project'
    assert reference_projects.build(name, root) == REFERENCE['projects'][name]
    return root


def count(root, out, tool, *arguments):
    found, run = count_runs.count(sys.executable, root, tool, *arguments, out=out)
    assert found['exit'] == 0, (arguments, run.stdout, run.stderr)
    return found, run.stdout


def sequence(root, directory, name):
    found = count_runs.sequence(sys.executable, root, directory / 'counts', add=lambda: reference_projects.add(name, root))
    assert {step: result['exit'] for step, result in found.items() if result['exit']} == {}
    return found


def within_reference(name, step, found, **allowances):
    expected = BASELINE[name][step]
    for metric, allowance in allowances.items():
        assert found[metric] <= expected[metric] + allowance, (
            REFERENCE['commit'], name, step, metric, found[metric], expected[metric], allowance)


@pytest.fixture(scope='module')
def intent_workspace(tmp_path_factory):
    return tmp_path_factory.mktemp('count-intent')


@pytest.fixture(scope='module')
def intent_counts(intent_workspace):
    root = reference_project(intent_workspace, 'intent')
    return sequence(root, intent_workspace, 'intent')


def test_warm_check_opens_and_git_processes(intent_counts):
    step = 'check warm'
    found = intent_counts[step]
    assert found['map_loads'] > 0 and found['project_reads'] > 0 and found['git_processes'] > 0, found
    within_reference('intent', step, found, git_processes=0, project_reads=0, map_loads=0)


def test_cold_check_git_processes(intent_counts):
    step = 'check cold'
    found = intent_counts[step]
    assert found['cache_before'] == {} and found['map_files_parsed'] > 0, found
    # This fixture has no pinned records or additional commits to blame.
    within_reference('intent', step, found, git_processes=0)


def test_request_count_does_not_change_git_process_count(tmp_path):
    measured = []
    for size in (1, 50):
        directory = tmp_path / str(size)
        root = reference_project(directory, 'plain')
        count_runs.settle()
        count(root, directory / 'start.json', 'flowguard', 'new-task')
        archive = root / '.flowguard/requests'
        archive.mkdir(parents=True)
        (archive / '.gitattributes').write_bytes(reference_projects.REQUEST_GUARD.encode('utf-8'))
        for number in range(1, size + 1):
            identifier = f'R{number}'
            fields = dict(json.loads(reference_projects.REQUEST_SIDECAR), id=identifier)
            (archive / f'{identifier}.json').write_bytes((json.dumps(fields) + '\n').encode('utf-8'))
            (archive / f'{identifier}.md').write_bytes(reference_projects.REQUEST.encode('utf-8'))

        found, _ = count(root, directory / 'static.json', 'flowguard', 'check', '--static')
        receipt = report_slot(load_config(root), cache.STATIC)
        assert [line['name'] for line in receipt['lines'] if line['kind'] == 'recorded'] == sorted(
            f'recorded:request.R{number}' for number in range(1, size + 1))
        measured.append(found['git_processes'])
    assert measured[0] == measured[1] > 0, measured


def test_static_check_and_new_task_read_within_reference(intent_counts, tmp_path):
    for step in ('check --static', 'new-task'):
        within_reference('intent', step, intent_counts[step], project_reads=0)

    root = reference_project(tmp_path, 'rules')
    path = root / '.flowguard/rules.toml'
    raw = path.read_bytes()
    updated = raw.replace(b'[rule.window]\n', b'[rule.window]\nevery_task = true\n', 1)
    assert updated != raw
    path.write_bytes(updated)
    found = sequence(root, tmp_path, 'rules')
    for step in ('check --static', 'new-task'):
        within_reference('rules', step, found[step], project_reads=6)


def test_new_task_reads_a_visible_question_within_reference(tmp_path):
    root = reference_project(tmp_path, 'known')
    count_runs.settle()
    for step, tool, arguments, _, _ in count_runs.STEPS[:4]:
        found, output = count(root, tmp_path / f'{step}.json', tool, *arguments)
        if step in ('check --static', 'new-task'):
            within_reference('known', step, found, project_reads=0, map_builds=0, map_loads=0)
    assert 'known.weekend: open question for the owner:' in output and 'code changed' not in output


def test_pytest_reads_and_cache_growth_stay_within_reference(intent_counts, intent_workspace):
    cases = ('tests/test_fees.py::test_late_fee', 'tests/test_orders.py::test_accept',
             'tests/test_orders.py::test_preview_accept')
    tests = cache.saved_pytest_tests(report_slot(load_config(intent_workspace / 'project')))
    phases = dict(setup='passed', call='passed', teardown='passed')
    assert tests['selection_known'] and tests['items'] == {node: dict(selected=True, phases=phases) for node in cases}
    # Each ordinary test contributes its ID, selection, three phases and its share of the JSON field names.
    # SQLite grows in pages even when the added field fits in a few hundred bytes.
    budget = 160 * len(cases)
    assert len(json.dumps({'tests': tests}, ensure_ascii=False, sort_keys=True).encode('utf-8')) <= budget
    page_size = 4096
    allocated_budget = (budget + page_size - 1) // page_size * page_size
    for step in ('pytest warm', 'pytest cold'):
        found = intent_counts[step]
        expected = BASELINE['intent'][step]
        assert found['map_loads'] > 0 and found['receipts']['last_lines'] > 0, found
        within_reference('intent', step, found, project_reads=0, git_processes=0)
        receipt = found['receipts']['last_lines']
        before = expected['receipts']['last_lines']
        assert receipt <= before + budget, (REFERENCE['commit'], step, receipt, before, budget)
        growth = max(0, found['cache_bytes_after'] - found['cache_bytes_before'])
        reference_growth = max(0, expected['cache_bytes_after'] - expected['cache_bytes_before'])
        assert growth <= reference_growth + allocated_budget, (REFERENCE['commit'], step, growth, reference_growth, allocated_budget)


def test_capture_path_lookups_and_static_stage_reuse(intent_counts):
    for step in ('pytest warm', 'pytest cold'):
        found = intent_counts[step]
        assert 0 < found['resolved_misses'] <= found['resolved_calls']
        if os.name == 'posix':  # The parent and leaf split is valid only here.
            within_reference('intent', step, found, resolved_calls=0, resolved_misses=0)
        expected = BASELINE['intent'][step]
        # The removed-call lookup moved to explicit queries and --all. The other fourteen stages
        # must all be reused on the warm run and all computed on the cold run.
        warm = step == 'pytest warm'
        assert (expected['map_stages_loaded'], expected['map_stages_saved']) == ((15, 0) if warm else (0, 15))
        assert (found['map_stages_loaded'], found['map_stages_saved']) == ((14, 0) if warm else (0, 14))


def test_rules_catalog_without_sites_does_not_load_map(tmp_path):
    root = reference_project(tmp_path, 'rules')
    found, shown = count(root, tmp_path / 'catalog.json', 'flowguard', 'show', 'rules')
    assert 'rule.window:' in shown and 'rule.late-fee:' in shown, shown
    # 7.0 built a map during `check` and `check --static` even for this fixture. The catalog view is the route
    # that reads its rules without opening one.
    assert found['map_loads'] == found['map_builds'] == 0, found


def test_untouched_rule_sites_do_not_add_static_map_loads(tmp_path, monkeypatch):
    root = reference_project(tmp_path, 'rules')
    # U1b will read the approved saved syntax. Until then, supply sites at the reader boundary for both
    # revisions without editing either the rule or its target file. This fixture edits app/fees.py only.
    install_site = '''
from dataclasses import replace
from flowguard.intent import sources
read_catalog = sources.catalog

def catalog(cfg, revision=None):
    result = read_catalog(cfg, revision)
    if 'window' in result.rules:
        result.rules['window'] = replace(result.rules['window'], sites=('app/orders.py:missing',))
    return result

sources.catalog = catalog
resolve_sites = sources.site_resolver

def site_resolver(*args, **options):
    print('count fixture reached site resolver')
    return resolve_sites(*args, **options)

sources.site_resolver = site_resolver
'''
    entry = 'from flowguard.__main__ import main'
    assert count_runs.CHILD.count(entry) == 1
    monkeypatch.setattr(count_runs, 'CHILD', count_runs.CHILD.replace(entry, install_site + '\n' + entry, 1))
    found = sequence(root, tmp_path, 'rules')
    within_reference('rules', 'check --static', found['check --static'], map_loads=0)

    _, ordinary = count(root, tmp_path / 'ordinary.json', 'flowguard', 'check', '--static')
    assert 'count fixture reached site resolver' not in ordinary, ordinary
    assert 'site app/orders.py:missing' not in ordinary, ordinary
    _, shown = count(root, tmp_path / 'all.json', 'flowguard', 'check', '--static', '--all')
    assert 'count fixture reached site resolver' in shown and 'site app/orders.py:missing names nothing' in shown, shown


def test_check_without_intent_does_not_start_pytest(tmp_path):
    root = reference_project(tmp_path, 'plain')
    found, _ = count(root, tmp_path / 'check.json', 'flowguard', 'check')
    assert found['map_builds'] > 0, found
    expected = BASELINE['plain']['check cold']
    assert found['pytest_batches'] == expected['pytest_batches'] == 0, found
    assert found['pytest_processes'] == expected['pytest_processes'] == 0, found


def test_class_method_sites_stay_within_reference_sql_counts(tmp_path):
    root = reference_project(tmp_path, 'known')
    found = sequence(root, tmp_path, 'known')
    for step in ('check warm', 'check --static'):
        assert found[step]['sql_map'] > 0, found[step]
        within_reference('known', step, found[step], sql_statements=0, sql_map=0)


def test_adding_a_typescript_import_keeps_relinks_within_reference(tmp_path):
    root = reference_project(tmp_path, 'ts')
    found = sequence(root, tmp_path, 'ts')
    step = 'check --static after add'
    assert found[step]['map_files_parsed'] == 1 and found[step]['map_files_linked'] > 0, found[step]
    within_reference('ts', step, found[step], map_files_linked=0)
