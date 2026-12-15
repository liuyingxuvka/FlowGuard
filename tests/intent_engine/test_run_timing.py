"""The last run's measured phases add up to the single total in its terminal block."""

from tests.intent_engine._cli_fixture import report_slot
from contextlib import closing
import os
import json
import re
import shutil
import sqlite3
import subprocess
import sys

import pytest

from flowguard.intent import cache, health, ledger, signals
from flowguard.intent.config import load_config
from tests.intent_engine import _cli_fixture
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import SOURCE, _commit, _flowguard, _write
from tests.intent_engine.test_vitest_adapter import (
    VITEST, _block as vitest_block, _commit as commit_vitest, _prepare, _report, _vitest,
)


def _phase_names(phases):
    names = [phase['name'] for phase in phases]
    assert len(names) == len(set(names))
    map_details = {health.COPY_PEER_PHASE, signals.RECORD_CHANGES, signals.FALLBACK_ROUTING}
    return [name for name in names if name not in map_details]


def _timing(root, kind, block, labels):
    shown = _cli_fixture.last(root)
    timing_line, = [line for line in shown.splitlines() if line.startswith('time: ')]
    last, = [item for item in cache.read_runs(load_config(root)) if item['run'] == kind]
    assert last['title'] == block[0], shown
    assert not any(line.startswith(('time: ', 'slowest observations: ')) for line in block), block
    phases = last['timing']['phases']
    assert _phase_names(phases) == labels
    assert all(phase['seconds'] >= 0 for phase in phases)
    assert sum(phase['seconds'] for phase in phases) == pytest.approx(last['seconds'], abs=1e-8)
    total = float(block[0].rsplit('; ', 1)[1].removesuffix(' s'))
    rounded = sum(float(value) for value in re.findall(r'([\d.]+) s\b', timing_line))
    assert rounded == pytest.approx(total, abs=0.05 * (len(phases) + 1))
    jobs = {phase['name']: phase['jobs'] for phase in phases if 'jobs' in phase}
    return shown, timing_line, jobs


PYTEST_PHASES = ['setup', 'map', 'map checks', 'hooks', 'recording', 'baseline runs', 'current runs', 'verification',
                 cache.BASELINE_METADATA_PHASE, 'agreement coverage', 'report']


def _command_steps(stderr, command):
    wall, measured, unassigned = re.search(
        r'^FlowGuard steps \(' + re.escape(command) + r'\): wall ([\d.]+) s, measured ([\d.]+) s, unassigned ([\d.]+) s$',
        stderr, re.MULTILINE,
    ).groups()
    steps = {name: (float(seconds), int(calls)) for name, seconds, calls in
             re.findall(r'^  (.+): ([\d.]+) s \((\d+) calls?\)$', stderr, re.MULTILINE)}
    assert sum(seconds for seconds, _ in steps.values()) == pytest.approx(float(measured), abs=len(steps) * 1e-6)
    assert float(measured) + float(unassigned) == pytest.approx(float(wall), abs=2e-6)
    return steps


def test_command_step_timing_excludes_children_and_is_opt_in(monkeypatch, capsys):
    from flowguard.map import common

    clock = iter([0, 1, 2, 4, 5, 6, 7, 8, 9])
    monkeypatch.setattr(common, 'perf_counter', lambda: next(clock))
    monkeypatch.setenv('FLOWGUARD_TIMING', '1')
    with common.command_steps('check'), common.timed_step('outer'):
        with common.timed_step('inner'):
            assert common.steps_active()
    recorded = capsys.readouterr()
    assert not recorded.out
    assert _command_steps(recorded.err, 'check') == {'inner': (2.0, 1), 'outer': (2.0, 1)}

    with pytest.raises(RuntimeError, match='original failure'):
        with common.command_steps('new-task'), common.timed_step('interrupted'):
            raise RuntimeError('original failure')
    assert not common.steps_active() and not capsys.readouterr().err
    monkeypatch.delenv('FLOWGUARD_TIMING')
    with common.command_steps('check'), common.timed_step('disabled'):
        assert not common.steps_active()
    assert not capsys.readouterr().err


def test_full_command_steps_leave_real_check_results_and_receipt_unchanged(tmp_path, monkeypatch):
    from flowguard.map.requests import store_request

    monkeypatch.delenv('FLOWGUARD_TIMING', raising=False)
    root = _commit(tmp_path / 'project', {
        'policy.py': '''
            # flowguard: same LIMIT ref
            def limit(days: int) -> bool:
                return days <= 3
        ''',
        'export_limit.py': '''
            # flowguard: same LIMIT
            def export_limit(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_policy.py': '''
            from policy import limit
            from export_limit import export_limit

            def test_before_limit():
                assert limit(2) is export_limit(2) is True
        ''',
        'tests/intent/limit.py': '''
            from flowguard.intent import rule, row

            @rule('LIMIT_RULE', decides='limit', fields={'days': int}, source='owner R1', anchor='LIMIT')
            def LIMIT_RULE(days):
                return days <= 3

            LIMIT_RULE.rows(row(days=4, expect=False, why='the fourth day stays refused'))
        ''',
    })
    store_request(root, b'The limit is three days.\n', identifier='R1')
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    code, text = _flowguard(root, 'ledger', 'init')
    assert code == 0, text
    _commit(root, message='wire check and record the agreement')

    def command(*args, timing=True):
        env = dict(os.environ, PYTHONPATH=SOURCE, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
        if timing:
            env['FLOWGUARD_TIMING'] = '1'
        return subprocess.run([sys.executable, '-m', 'flowguard', *args], cwd=root, env=env,
                              capture_output=True, encoding='utf-8', timeout=60)

    task = command('new-task')
    assert task.returncode == 0 and 'FlowGuard steps' not in task.stdout, task.stdout + task.stderr
    assert {'task baseline', 'task brief', 'cache compaction decision'} <= _command_steps(task.stderr, 'new-task').keys()
    assert 'VACUUM' not in _command_steps(task.stderr, 'new-task')

    static = command('check', '--static')
    assert static.returncode == 0 and 'FlowGuard steps' not in static.stdout, static.stdout + static.stderr
    steps = _command_steps(static.stderr, 'check --static')
    assert {'map build', 'map copies', 'map owner writes', 'map owner pairs', 'map labels', 'ledger'} <= steps.keys()
    assert 'pytest batch and project tests' not in steps

    cfg = load_config(root)
    seed = tmp_path / 'seed-cache'
    shutil.copytree(cfg.cache, seed)
    for edited in (False, True):
        if edited:
            path = root / 'export_limit.py'
            path.write_text(path.read_text(encoding='utf-8').replace('days <= 3', 'days <= 4'), encoding='utf-8')
        results, receipts = [], []
        for enabled in (False, True):
            shutil.rmtree(cfg.cache)
            shutil.copytree(seed, cfg.cache)
            result = command('check', timing=enabled)
            assert result.returncode == int(edited), result.stdout + result.stderr
            assert 'FlowGuard steps' not in result.stdout, result.stdout
            results.append(re.sub(r'; [\d.]+ s\b', '; <seconds>', result.stdout))
            receipt, = (run for run in cache.read_runs(cfg) if run['run'] == 'check')
            phases = receipt['timing']['phases']
            assert _phase_names(phases) == ['agreement coverage', 'check']
            assert sum(phase['seconds'] for phase in phases) == pytest.approx(receipt['seconds'])
            receipts.append((receipt['lines'], receipt['baseline'], receipt['baseline_kind']))
            if enabled:
                steps = _command_steps(result.stderr, 'check')
                assert {'map build', 'ledger', 'test selection', 'test dependencies', 'same-name copies',
                        'request integrity', 'pytest hooks', 'pytest batch and project tests'} <= steps.keys(), result.stderr
            else:
                assert 'FlowGuard steps' not in result.stderr, result.stderr
        assert results[0] == results[1]
        assert receipts[0] == receipts[1]
        if edited:
            assert 'red:' in results[0] and 'LIMIT' in results[0], results[0]


def test_managed_task_baseline_metadata_is_timed_only_when_used(tmp_path):
    root = _commit(tmp_path, {'test_only.py': 'def test_one(): assert 1 + 1 == 2\n'})
    cfg = load_config(root)
    for expected_kind in ('recorded', 'task'):
        code, text = _flowguard(root, 'check', '--static')
        assert code == 0, text
        shown, timing, _ = _timing(root, 'check --static', _cli_fixture.block(text),
                                  ['agreement coverage', cache.BASELINE_METADATA_PHASE, 'static'])
        receipt = report_slot(cfg, cache.STATIC)
        assert receipt['baseline_kind'] == expected_kind
        metadata, = [phase['seconds'] for phase in receipt['timing']['phases']
                     if phase['name'] == cache.BASELINE_METADATA_PHASE]
        assert metadata > 0 and cache.BASELINE_METADATA_PHASE in timing, shown

    for args, expected_kind in [((), 'task'), (('--flowguard-base=HEAD',), 'base')]:
        result = run(root, *args)
        assert result.returncode == 0, result.stdout + result.stderr
        shown, timing, _ = _timing(root, 'pytest', _cli_fixture.block(_cli_fixture.display_text(result)), PYTEST_PHASES)
        receipt = report_slot(cfg)
        assert receipt['baseline_kind'] == expected_kind
        metadata, = [phase['seconds'] for phase in receipt['timing']['phases']
                     if phase['name'] == cache.BASELINE_METADATA_PHASE]
        assert (metadata > 0) == (expected_kind == 'task') and cache.BASELINE_METADATA_PHASE in timing, shown


def test_prepare_phase_is_env_value(tmp_path):
    from pathlib import Path

    root = commit_vitest(tmp_path / 'project', {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return x > 3; }\n',
    })
    static_path = tmp_path / 'static.json'
    code, text = _flowguard(root, 'check', '--static', env={'FLOWGUARD_LINES': str(static_path)})
    assert code == 0 and not text, text
    static = json.loads(static_path.read_text(encoding='utf-8'))
    static_phases = {phase['name']: phase['seconds'] for phase in static['timing']['phases']}

    plan = _prepare(root)['plan']
    data = json.loads(Path(plan).read_text(encoding='utf-8'))
    assert 'prepare_baseline_metadata_seconds' not in data
    # A legacy subdivision, even when its total matches this run, does not own any part of prepare.
    data.update(prepare_seconds=0.5, prepare_baseline_metadata_seconds=0.25)
    Path(plan).write_text(json.dumps(data), encoding='utf-8')

    code, text = _report(root, plan, static=static, prepare_seconds=0.5)
    assert code == 0, text
    shown, timing, _ = _timing(root, 'vitest', _cli_fixture.block(text),
                              ['prepare', 'hooks', 'recording', 'sealed compare', 'static', 'verification',
                               'agreement coverage', cache.BASELINE_METADATA_PHASE, 'report'])
    receipt, = [item for item in cache.read_runs(load_config(root)) if item['run'] == 'vitest']
    phases = {phase['name']: phase['seconds'] for phase in receipt['timing']['phases']}
    assert phases['prepare'] == 0.5, shown
    assert phases['static'] == pytest.approx(static_phases['static']), shown
    assert phases[cache.BASELINE_METADATA_PHASE] > static_phases[cache.BASELINE_METADATA_PHASE], shown
    assert cache.BASELINE_METADATA_PHASE in timing, shown

    code, text = _report(root, plan, static=static, prepare_seconds=0.75)
    assert code == 0, text
    receipt, = [item for item in cache.read_runs(load_config(root)) if item['run'] == 'vitest']
    phases = {phase['name']: phase['seconds'] for phase in receipt['timing']['phases']}
    assert phases['prepare'] == 0.75, phases


def test_missing_prepare_env_raises_with_its_text(tmp_path, monkeypatch, capsys):
    from flowguard.intent.vitest import _report_once, main

    root = commit_vitest(tmp_path / 'project', {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return x > 3; }\n',
    })
    plan = _prepare(root)['plan']
    variable = 'FLOWGUARD_VITEST_PREPARE_SECONDS'
    monkeypatch.delenv(variable, raising=False)

    with pytest.raises(ValueError, match=variable):
        _report_once(root, plan, tmp_path, None)

    args = ['report', '--root', str(root), '--plan', plan, '--observations', str(tmp_path)]
    for value in (None, '', 'not-a-number', 'nan', 'inf', '-1'):
        if value is not None:
            monkeypatch.setenv(variable, value)
        assert main(args) == 2, value
        shown = capsys.readouterr()
        assert shown.err == f'flowguard: {variable} must be set to a finite nonnegative number\n', shown
        assert not shown.out, shown


def test_pytest_measures_baseline_and_current_work_without_more_block_lines(tmp_path):
    root = _commit(tmp_path, {
        'app.py': '''
            BONUS = 1

            # flowguard: same ADJUST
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
        assert 'for 2 changed agreement functions in 1 file (1 method hooked)' in time_line, shown
        assert 'slowest observations: app:adjust' in shown or 'slowest observations: app:Meter.adjust' in shown, shown


def test_pytest_reports_zero_baseline_jobs_for_a_new_function(tmp_path):
    root = _commit(tmp_path, {'base.py': 'FLAG = True\n'})
    _write(root, {'app.py': '# flowguard: same ADDED\ndef added(n):\n    return n + 1\n',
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
    assert 'previous map cache upgrade:' in shown
    phases = report_slot(cfg)['timing']['phases']
    seconds = next(phase['seconds'] for phase in phases if phase['name'] == 'map')
    assert seconds >= 0.3, shown


def test_pytest_assigns_intent_evaluation_and_result_storage_to_verification(tmp_path):
    root = _commit(tmp_path, {
        '.flowguard/ledger.toml': ledger.HEADER,
        '.flowguard/rules.toml': '',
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

            from flowguard.intent import cache, deps, ledger, owners, plugin, sources

            clock = SimpleNamespace(now=0.0, time=time.time)
            clock.perf_counter = lambda: clock.now
            plugin.time = clock
            owners.time = clock
            ledger.perf_counter = clock.perf_counter
            sources.perf_counter = clock.perf_counter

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
    assert phases[health.COPY_PEER_PHASE] == 0.0, shown
    assert phases[signals.RECORD_CHANGES] == phases[signals.FALLBACK_ROUTING] == 0.0, shown
    assert phases['verification'] == pytest.approx(1500.0), shown
    assert phases['setup'] == pytest.approx(10.0, abs=1.0), shown
    assert phases['report'] == pytest.approx(0.0, abs=1e-8), shown


def test_vitest_measures_preparation_recording_sealed_work_and_static_checks(vitest_home):
    root = commit_vitest(vitest_home / 'timed', {
        'package.json': '{"name":"timed","type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}\n',
        'adjust.ts': '// flowguard: same ADJUST\nexport function adjust(n: number) { return n + 1; }\n',
        'adjust.test.ts': '''
            import { expect, test } from 'vitest';
            import { adjust } from './adjust';
            test('adjusts', () => expect(adjust(2)).toBeGreaterThanOrEqual(3));
        ''',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    commit_vitest(root, message='flowguard init')
    _write(root, {'adjust.ts': '// flowguard: same ADJUST\nexport function adjust(n: number) { return n + 2; }\n'})
    for expected_jobs in (2, 0):
        code, text = _vitest(root, vitest_home)
        assert code == 0, text
        block = vitest_block(text)
        assert any(line.startswith('changed: adjust ') for line in block), block
        shown, time_line, jobs = _timing(root, 'vitest', block,
            ['prepare', 'hooks', 'recording', 'sealed compare', 'static', 'verification', 'agreement coverage',
             cache.BASELINE_METADATA_PHASE, 'report'])
        assert jobs == {'sealed compare': expected_jobs}, shown
        assert 'for 1 changed agreement function in 1 file' in time_line and 'slowest observations: adjust.ts:adjust' in shown, shown
