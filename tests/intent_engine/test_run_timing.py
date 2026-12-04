"""The last run's measured phases add up to the single total in its terminal block."""

from contextlib import closing
import re
import sqlite3

import pytest

from flowguard.intent import cache
from flowguard.intent.config import load_config
from tests.intent_engine import _cli_fixture
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import _commit, _flowguard, _write
from tests.intent_engine.test_vitest_adapter import (
    VITEST, _block as vitest_block, _commit as commit_vitest, _vitest,
)


def _timing(root, kind, block, labels):
    shown = _cli_fixture.last(root)
    timing_line, = [line for line in shown.splitlines() if line.startswith('time: ')]
    last, = [item for item in cache.read_runs(load_config(root)) if item['run'] == kind]
    assert last['title'] == block[0], shown
    assert not any(line.startswith(('time: ', 'slowest observations: ')) for line in block), block
    phases = last['timing']['phases']
    assert [phase['name'] for phase in phases] == labels
    assert all(phase['seconds'] >= 0 for phase in phases)
    assert sum(phase['seconds'] for phase in phases) == pytest.approx(last['seconds'], abs=1e-8)
    total = float(block[0].rsplit('; ', 1)[1].removesuffix(' s'))
    rounded = sum(float(value) for value in re.findall(r'([\d.]+) s\b', timing_line))
    assert rounded == pytest.approx(total, abs=0.05 * (len(phases) + 1))
    jobs = {phase['name']: phase['jobs'] for phase in phases if 'jobs' in phase}
    return shown, timing_line, jobs


PYTEST_PHASES = ['setup', 'map', 'map checks', 'hooks', 'recording', 'baseline runs', 'current runs', 'verification', 'report']


def test_pytest_measures_baseline_and_current_work_without_more_block_lines(tmp_path):
    root = _commit(tmp_path, {
        'app.py': '''
            BONUS = 1

            def adjust(rate):
                return rate + BONUS

            class Meter:
                # flowguard: same METER_ADJUST
                def adjust(self, rate):
                    return rate + BONUS
        ''',
        'test_app.py': '''
            from app import Meter, adjust

            def test_adjust():
                assert adjust(2) >= 3
                assert Meter().adjust(2) >= 3
        ''',
    })
    source = (root / 'app.py').read_text(encoding='utf-8')
    _write(root, {'app.py': source.replace('BONUS = 1', 'BONUS = 2')})
    # Identical fixture and selection for an empty cache and a warm cache.
    for _ in range(2):
        outcome = run(root, 'test_app.py', '--flowguard-base=HEAD')
        block = _cli_fixture.block(_cli_fixture.display_text(outcome))
        assert outcome.returncode == 0 and '1 passed' in outcome.stdout, outcome.stdout + outcome.stderr
        assert any(line.startswith('changed: adjust ') for line in block), block
        shown, time_line, jobs = _timing(root, 'pytest', block, PYTEST_PHASES)
        assert jobs == {'baseline runs': 1, 'current runs': 1}, shown
        assert 'for 2 changed functions in 1 file (1 method hooked)' in time_line, shown
        assert 'slowest observations: app:adjust' in shown or 'slowest observations: app:Meter.adjust' in shown, shown


def test_pytest_reports_zero_baseline_jobs_for_a_new_function(tmp_path):
    root = _commit(tmp_path, {'base.py': 'FLAG = True\n'})
    _write(root, {'app.py': 'def added(n):\n    return n + 1\n',
                  'test_app.py': 'from app import added\n\ndef test_added():\n    assert added(1) == 2\n'})
    outcome = run(root, '--flowguard-base=HEAD')
    assert outcome.returncode == 0, outcome.stdout + outcome.stderr
    shown, time_line, jobs = _timing(root, 'pytest', _cli_fixture.block(_cli_fixture.display_text(outcome)), PYTEST_PHASES)
    assert jobs == {'baseline runs': 0, 'current runs': 1}, shown
    assert 'baseline runs 0.0 s (0 jobs)' in time_line, shown


def test_pytest_attributes_an_old_format_rebuild_to_map_time(tmp_path):
    root = _commit(tmp_path, {
        'test_app.py': 'def test_app(): pass\n',
        'conftest.py': '''
            from pathlib import Path
            import time
            from flowguard.structure import store

            build = store.build

            def slow_old_format(*args, **kwargs):
                if store.cache_format(Path('.flowguard/cache/map.sqlite')) == 'flowguard-map-1':
                    time.sleep(0.3)
                return build(*args, **kwargs)

            store.build = slow_old_format
        ''',
    })
    cfg = load_config(root)
    cfg.cache.mkdir(parents=True)
    with closing(sqlite3.connect(cfg.cache / 'map.sqlite')) as con, con:
        con.execute('CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)')
        con.execute("INSERT INTO meta VALUES('format', 'flowguard-map-1')")
    result = run(root)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    shown, _, _ = _timing(root, 'pytest', _cli_fixture.block(_cli_fixture.display_text(result)), PYTEST_PHASES)
    assert 'map cache rebuilt:' in shown
    phases = cache.read_last(cfg)['timing']['phases']
    seconds = next(phase['seconds'] for phase in phases if phase['name'] == 'map')
    assert seconds >= 0.3, shown


def test_pytest_assigns_intent_evaluation_and_result_storage_to_verification(tmp_path):
    root = _commit(tmp_path, {
        'tests/test_flowguard_intent.py': '''
            from flowguard.intent.plugin import sentinel

            def test_flowguard_intent(request):
                sentinel(request.config)
        ''',
        'tests/intent/limit.py': '''
            from flowguard.intent import row, rule

            @rule('LIMIT', decides='limit', fields={'days': int}, source='assumed: the known boundary')
            def LIMIT(days):
                return days <= 3

            LIMIT.rows(row(days=4, expect=False, why='fourth-day regression'))
        ''',
        'conftest.py': '''
            from contextlib import contextmanager
            from types import SimpleNamespace
            import time

            from flowguard.intent import cache, deps, plugin

            clock = SimpleNamespace(now=0.0, time=time.time)
            clock.perf_counter = lambda: clock.now
            plugin.time = clock

            def charge(function, seconds):
                def call(*args, **kwargs):
                    result = function(*args, **kwargs)
                    clock.now += seconds
                    return result
                return call

            plugin._finish_collection = charge(plugin._finish_collection, 10.0)
            plugin.IntentItem.evaluate_verified = charge(plugin.IntentItem.evaluate_verified, 100.0)
            plugin.Observations.report = charge(plugin.Observations.report, 200.0)
            deps.record = charge(deps.record, 300.0)
            cache.save_dependencies = charge(cache.save_dependencies, 400.0)

            task_writer = cache.task_writer

            @contextmanager
            def open_task_cache(cfg):
                with task_writer(cfg) as con:
                    if plugin._CURRENT.finishing is not None:
                        clock.now += 500.0
                    yield con

            cache.task_writer = open_task_cache
        ''',
    })
    outcome = run(root, 'tests/test_flowguard_intent.py', 'tests/intent')
    assert outcome.returncode == 0, outcome.stdout + outcome.stderr
    shown, _, _ = _timing(root, 'pytest', _cli_fixture.block(_cli_fixture.display_text(outcome)), PYTEST_PHASES)
    last, = [item for item in cache.read_runs(load_config(root)) if item['run'] == 'pytest']
    phases = {phase['name']: phase['seconds'] for phase in last['timing']['phases']}
    assert phases['verification'] == pytest.approx(1500.0), shown
    assert phases['setup'] == pytest.approx(10.0, abs=1.0), shown
    assert phases['report'] == pytest.approx(0.0, abs=1e-8), shown


def test_vitest_measures_preparation_recording_sealed_work_and_static_checks(vitest_home):
    root = commit_vitest(vitest_home / 'timed', {
        'package.json': '{"name":"timed","type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}\n',
        'adjust.ts': 'export function adjust(n: number) { return n + 1; }\n',
        'adjust.test.ts': '''
            import { expect, test } from 'vitest';
            import { adjust } from './adjust';
            test('adjusts', () => expect(adjust(2)).toBeGreaterThanOrEqual(3));
        ''',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    commit_vitest(root, message='flowguard init')
    _write(root, {'adjust.ts': 'export function adjust(n: number) { return n + 2; }\n'})
    for _ in range(2):
        code, text = _vitest(root, vitest_home)
        assert code == 0, text
        block = vitest_block(text)
        assert any(line.startswith('changed: adjust ') for line in block), block
        shown, time_line, jobs = _timing(root, 'vitest', block,
            ['prepare', 'hooks', 'recording', 'sealed compare', 'static', 'verification', 'report'])
        assert jobs == {'sealed compare': 2}, shown
        assert 'for 1 changed function in 1 file' in time_line and 'slowest observations: adjust.ts:adjust' in shown, shown
