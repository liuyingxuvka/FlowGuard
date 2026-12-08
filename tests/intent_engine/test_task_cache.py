"""Task receipts survive rebuilding their disposable source map."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from flowguard.intent import cache
from flowguard.intent.cli import screen
from flowguard.intent.config import load_config
from flowguard.intent.signals import last_run
from flowguard.structure import store
from tests._pure_helpers import git, write
from tests.intent_engine import _cli_fixture as cli
from tests.intent_engine.test_last_run import _at, _tail, _window
from tests.intent_engine.test_map_cache_errors import disk_full, repository
from tests.intent_engine.test_plugin import run


def rows(path, sql, parameters=()):
    with closing(sqlite3.connect(path)) as con:
        return con.execute(sql, parameters).fetchall()


def set_format(path, version):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("UPDATE meta SET v=? WHERE k='format'", (version,))


def test_intent_dependency_receipts_share_payloads_without_sharing_mutable_values(tmp_path):
    cfg = load_config(tmp_path)
    dependencies = {f'node:module:f{index}': str(index) * 29 for index in range(500)}
    reasons = [f'unverified call from external module {index:04}' for index in range(2000)]
    records = {name: dict(dependencies=dependencies.copy(), reasons=reasons.copy(), own_nodes=[f'module:{name}'],
                          contracts={f'child:{name}': {'witness': name}}) for name in ('FIRST', 'SECOND', 'THIRD')}
    records['THIRD']['reasons'].append('another unverified site')
    records['DISTINCT'] = dict(dependencies={'baseline:other': 'compared'}, reasons=reasons.copy())
    with cache.task_writer(cfg) as con:
        cache.save_dependencies(con, records)
    loaded = cache.read(cfg)['deps']
    assert loaded == records
    loaded['FIRST']['dependencies'].clear()
    loaded['FIRST']['reasons'].clear()
    assert loaded['SECOND'] == records['SECOND'] and loaded['DISTINCT'] == records['DISTINCT']
    [(raw,)] = rows(cfg.cache / 'task.sqlite', "SELECT v FROM meta WHERE k='intent_dependencies'")
    assert raw.count('node:module:f499') == 1
    # The first reason occurs in the two different ordered lists, regardless of how many rules use them.
    assert raw.count('unverified call from external module 0000') == 2


def test_legacy_dependency_records_survive_a_narrow_save(tmp_path):
    cfg = load_config(tmp_path)
    shared = dict(dependencies={'node:module:item': 'unchanged'}, reasons=['external source \u96c6'])
    legacy = {key: dict(shared, own_nodes=[key]) for key in ('groups', 'UNCHANGED', 'LATEST')}
    attempt = {'sentinel': 'ok', 'stamp': 19}
    with cache.task_writer(cfg) as con:
        cache.put_meta(con, 'intent_dependencies', json.dumps(legacy))
        cache.put_meta(con, 'intent_attempt', json.dumps(attempt))
    assert cache.read(cfg)['deps'] == legacy

    replacement = {'dependencies': {'file:policy.txt': 'old', 'authority:R1': 'recorded', 'baseline:abc': 'compared'},
                   'reasons': []}
    with cache.task_writer(cfg) as con:
        cache.save_dependencies(con, {'LATEST': replacement})
    saved = cache.read(cfg)
    assert saved['deps'] == dict(legacy, LATEST=replacement)
    assert saved['attempt'] == attempt
    [(raw,)] = rows(cfg.cache / 'task.sqlite', "SELECT v FROM meta WHERE k='intent_dependencies'")
    assert raw.count('node:module:item') == 1


def test_history_is_updated_in_place_when_only_lines_move(tmp_path, capsys):
    db = repository(tmp_path)
    write(tmp_path, 'filters.py', ''.join(
        f"def classify_{n}(item):\n"
        f"    if item.level == {n}: return 'low'\n"
        f"    return 'high' if item.enabled is True else 'none'\n\n"
        for n in range(20)))
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'decision source')
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    store.build(tmp_path, workers=1)
    source = tmp_path / 'filters.py'
    for _ in range(6):
        source.write_text('# inserted before the decisions\n' + source.read_text())
        assert cli.main(['check', '--static'], cwd=tmp_path) == 0
    task = db.with_name('task.sqlite')
    assert rows(db, 'SELECT count(*) FROM site') == [(40,)]
    assert rows(task, 'SELECT count(*) FROM site_history') == [(40,)]
    assert rows(task, 'SELECT min(line) FROM site_history') == [(7,)]
    assert not rows(db, "SELECT name FROM sqlite_master WHERE name='site_history'")


def test_disposable_map_can_be_removed_without_losing_baseline_or_last_runs(tmp_path, capsys):
    db = repository(tmp_path)
    baseline = git(tmp_path, 'rev-parse', 'HEAD').decode().strip()
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    write(tmp_path, 'app/m0.py', 'def func_0_0(value): return value + 0 + 0\n')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'equivalent change')
    first = run(tmp_path)
    assert first.returncode == 0 and '1 passed' in first.stdout, first.stdout + first.stderr
    cfg = load_config(tmp_path)
    cache.keep_last(cfg, last_run([], 0, scope='vitest:.', run='vitest', stamp=1.0, baseline=baseline, kind='task',
                                  title='vitest test receipt', seconds=0.25))
    saved = cli.last(tmp_path)
    assert 'vitest test receipt' in saved
    db.unlink()
    assert cli.last(tmp_path) == saved
    second = run(tmp_path)
    assert second.returncode == 0 and f'since {baseline[:7]}, 1 commit before HEAD' in second.stdout, second.stdout
    assert 'recorded by this run' not in second.stdout
    assert rows(db.with_name('task.sqlite'), "SELECT count(*) FROM reading") == [(1,)]
    assert not rows(db, "SELECT name FROM sqlite_master WHERE name='reading'")
    assert not rows(db, "SELECT k FROM meta WHERE k LIKE 'last_lines%' OR k='task_baseline'")
    shutil.rmtree(db.parent)
    newest = git(tmp_path, 'rev-parse', 'HEAD').decode().strip()
    third = run(tmp_path)
    assert third.returncode == 0 and f'since {newest[:7]}, recorded by this run' in third.stdout, third.stdout
    assert f'task start recorded now at HEAD {newest[:7]} (none was recorded)' in cli.last(tmp_path)


def test_red_intent_brief_survives_removing_only_the_map(tmp_path, capsys):
    _window(tmp_path)
    complete = run(tmp_path)
    assert complete.returncode == 1, complete.stdout + complete.stderr
    partial = run(tmp_path, 'tests/test_other.py')
    assert partial.returncode == 0, partial.stdout + partial.stderr
    collected_at = _at(tmp_path)
    line = f'2 red in the intent results (complete collection at {collected_at}): python -m flowguard show --last'
    assert _tail(tmp_path, capsys) == [line]
    last_before = cli.last(tmp_path)

    source_map = load_config(tmp_path).cache / 'map.sqlite'
    source_map.unlink()

    assert _tail(tmp_path, capsys) == [line]
    assert cli.last(tmp_path) == last_before
    assert not source_map.exists()


def test_old_format_rebuild_explains_the_new_task_start_once(tmp_path, capsys):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    set_format(db, 'flowguard-map-1')
    with closing(sqlite3.connect(db)) as con, con:
        con.executemany('INSERT INTO meta VALUES (?,?)', [
            ('task_baseline', json.dumps({'commit': 'f' * 40})),
            ('last_lines', 'obsolete run from the old map'),
        ])
    task = db.with_name('task.sqlite')
    task.unlink(missing_ok=True)
    head = git(tmp_path, 'rev-parse', 'HEAD').decode().strip()
    first = run(tmp_path)
    assert first.returncode == 0 and '1 passed' in first.stdout, first.stdout + first.stderr
    assert f'since {head[:7]}, recorded by this run' in first.stdout
    assert 'map cache rebuilt in this run:' not in first.stdout
    last = cli.last(tmp_path)
    historical = 'previous map cache upgrade: .flowguard/cache/map.sqlite had format flowguard-map-1'
    assert historical in last
    assert f'task start recorded now at HEAD {head[:7]}' in last
    assert 'the task start, last runs and readings kept there were not read' in last
    assert 'obsolete run from the old map' not in last
    assert cli.main([], cwd=tmp_path) == 0
    brief = capsys.readouterr().out
    assert historical in brief
    assert 'task start recorded now' not in brief
    second = run(tmp_path)
    assert 'recorded by this run' not in second.stdout
    later = cli.last(tmp_path)
    assert historical in later and 'task start recorded now' not in later
    assert any(line.startswith('task started at ') and line.endswith(f'HEAD {head[:7]}')
               for line in later.splitlines()), later
    assert rows(db, "SELECT v FROM meta WHERE k='format'") == [(store.FORMAT,)]


@pytest.mark.parametrize('competing_build', [False, True])
def test_new_task_only_claims_the_map_upgrade_it_committed(tmp_path, capsys, monkeypatch, competing_build):
    git(tmp_path, 'init', '-q')
    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    write(tmp_path, 'sample.ts', 'export const value = 1;\n')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'initial source')
    cfg = load_config(tmp_path)
    db = cfg.cache / 'map.sqlite'
    store.build(tmp_path, workers=1)
    old_format = 'flowguard-map-1'
    set_format(db, old_format)
    reset_schema = store.reset_schema
    resets = []

    def record_reset(con, schema, version, database='main'):
        if version == store.FORMAT:
            resets.append(version)
        return reset_schema(con, schema, version, database)

    monkeypatch.setattr(store, 'reset_schema', record_reset)
    if competing_build:
        def finish_after_version_read(cfg):
            observed = store.cache_format(db)
            if observed == old_format:
                assert store.build(tmp_path, workers=1)['previous_format'] == old_format
            return observed

        monkeypatch.setattr(cache, '_map_version', finish_after_version_read)

    current = f'map cache rebuilt in this run: .flowguard/cache/map.sqlite had format {old_format}'
    historical = f'previous map cache upgrade: .flowguard/cache/map.sqlite had format {old_format}'
    assert screen(cfg, new_task=True) == 0
    first = capsys.readouterr().out.splitlines()
    assert (current in first, historical in first) == (not competing_build, competing_build), first
    assert resets == [store.FORMAT]
    write(tmp_path, 'sample.ts', 'export const value = 2;\n')
    git(tmp_path, 'commit', '-qam', 'next task')
    assert screen(cfg, new_task=True) == 0
    second = capsys.readouterr().out.splitlines()
    assert historical in second and current not in second, second
    assert resets == [store.FORMAT]
    last = cli.last(tmp_path).splitlines()
    assert historical in last and current not in last, last

    # Repairing an incomplete schema of the current format leaves the actual upgrade receipt intact.
    with closing(sqlite3.connect(db)) as con, con:
        con.execute('DROP TABLE part')
    assert 'previous_format' not in store.build(tmp_path, workers=1)
    assert resets == [store.FORMAT, store.FORMAT]
    assert historical in cli.last(tmp_path).splitlines()


def test_rebuild_rollback_does_not_accept_the_new_format(tmp_path):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    set_format(db, 'obsolete-fixture')
    before = rows(db, 'SELECT id, fp FROM node ORDER BY id')
    write(tmp_path, 'conftest.py', disk_full('map.sqlite', 'INSERT OR REPLACE INTO node'))
    failed = run(tmp_path)
    assert failed.returncode == 1 and '1 passed' in failed.stdout, failed.stdout + failed.stderr
    assert [line.partition(':')[0] for line in cli.block(failed) if line.startswith('red: ')] == ['red']
    assert 'database or disk is full' in failed.stdout
    assert rows(db, "SELECT v FROM meta WHERE k='format'") == [('obsolete-fixture',)]
    assert rows(db, 'SELECT id, fp FROM node ORDER BY id') == before
    (tmp_path / 'conftest.py').unlink()
    succeeded = run(tmp_path)
    assert succeeded.returncode == 0 and '1 passed' in succeeded.stdout, succeeded.stdout + succeeded.stderr
    assert rows(db, "SELECT v FROM meta WHERE k='format'") == [(store.FORMAT,)]


def test_new_task_prunes_facts_from_older_baselines(tmp_path):
    db = repository(tmp_path, files=3)
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    for cycle in range(5):
        for module in range(3):
            write(tmp_path, f'app/m{module}.py', f'def func_{module}_0(value): return value + {cycle} + 0\n')
        assert cli.main(['check', '--static'], cwd=tmp_path) == 0
        facts = rows(db, "SELECT count(*) FROM meta WHERE k LIKE 'baseline_facts:%'")
        assert facts == [(111,)]
        git(tmp_path, 'add', '.')
        git(tmp_path, 'commit', '-qm', 'next baseline')
        assert cli.main(['new-task'], cwd=tmp_path) == 0


def test_task_cache_format_refuses_old_receipts_then_records_a_new_start(tmp_path, capsys):
    db = repository(tmp_path)
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    task = db.with_name('task.sqlite')
    assert task.is_file()
    set_format(task, 'task-from-a-different-version')
    result = run(tmp_path)
    assert result.returncode == 0 and 'recorded by this run' in result.stdout, result.stdout + result.stderr
    assert 'task.sqlite has format task-from-a-different-version; its task start, last runs and readings were not read' in cli.last(tmp_path)
    cfg = load_config(tmp_path)
    assert cache.task_baseline(cfg)[1] == 'task'


def _free_pages(path):
    free, = rows(path, 'PRAGMA freelist_count')[0]
    pages, = rows(path, 'PRAGMA page_count')[0]
    return free, pages


def test_new_task_times_the_direct_rebuild_of_an_old_map(tmp_path, monkeypatch, capsys):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    set_format(db, 'an-older-map-format')
    monkeypatch.setenv('FLOWGUARD_TIMING', '1')

    code = cli.main(['new-task'], cwd=tmp_path)
    result = capsys.readouterr()
    assert code == 0, result.out + result.err
    assert 'map cache rebuilt in this run: .flowguard/cache/map.sqlite had format an-older-map-format' in result.out, result.out
    assert re.findall(r'^  map build: [\d.]+ s \((\d+) call\)$', result.err, re.MULTILINE) == ['1'], result.err
    assert store.cache_format(db) == store.FORMAT
    cfg = load_config(tmp_path)
    assert cache.session_baseline(cfg) == git(tmp_path, 'rev-parse', 'HEAD').decode().strip()


def _leave_free_pages(path, data_bytes=0):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute('CREATE TABLE reclaimable(value BLOB)')
        if data_bytes:
            con.execute('INSERT INTO reclaimable VALUES(zeroblob(?))', (data_bytes,))
        con.execute('DROP TABLE reclaimable')
    return _free_pages(path)


def test_vacuum_skips_a_healthy_map_and_reclaims_a_fragmented_map(tmp_path, monkeypatch, capsys):
    from flowguard.map.common import command_steps

    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    cfg = load_config(tmp_path)
    free, pages = _leave_free_pages(db)
    assert 0 < free * 4 <= pages
    before = db.read_bytes()
    assert cache._vacuum_map(cfg) == ''
    assert _free_pages(db) == (free, pages)
    assert db.read_bytes() == before

    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages
    source = rows(db, 'SELECT path, sha FROM file')
    monkeypatch.setenv('FLOWGUARD_TIMING', '1')
    with command_steps('new-task'):
        assert cache._vacuum_map(cfg) == ''
    timing = capsys.readouterr().err
    assert '  VACUUM: ' in timing and '  cache compaction decision: ' in timing, timing
    compacted, remaining = _free_pages(db)
    assert compacted == 0 and remaining < pages
    assert rows(db, 'SELECT path, sha FROM file') == source
    assert rows(db, 'PRAGMA quick_check') == [('ok',)]


def test_new_task_reports_short_disk_space_before_compacting(tmp_path, monkeypatch, capsys):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages
    needed = 2 * db.stat().st_size
    monkeypatch.setattr(cache.shutil, 'disk_usage', lambda location: SimpleNamespace(free=17))
    cfg = load_config(tmp_path)
    assert screen(cfg, new_task=True) == 0
    assert (f'.flowguard/cache/map.sqlite compaction skipped: needs {needed} bytes free, '
            f'17 bytes available on {db.resolve().parent}') in capsys.readouterr().err
    assert _free_pages(db) == (free, pages)
    assert cache.session_baseline(cfg) == git(tmp_path, 'rev-parse', 'HEAD').decode().strip()


def test_new_task_reports_the_original_compaction_space_error(tmp_path, monkeypatch, capsys):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages

    def unreadable(location):
        raise PermissionError('workspace volume information unavailable')

    monkeypatch.setattr(cache.shutil, 'disk_usage', unreadable)
    cfg = load_config(tmp_path)
    assert screen(cfg, new_task=True) == 0
    assert 'compaction space could not be verified: workspace volume information unavailable' in capsys.readouterr().err
    assert _free_pages(db) == (free, pages)
    assert cache.session_baseline(cfg) == git(tmp_path, 'rev-parse', 'HEAD').decode().strip()


@pytest.mark.parametrize('explicit_location', (False, True))
def test_vacuum_checks_a_separate_sqlite_temp_volume(tmp_path, monkeypatch, explicit_location):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages
    temporary = tmp_path / 'sqlite-temp'
    temporary.mkdir()
    if os.name == 'nt':
        for name in ('TMP', 'TEMP', 'USERPROFILE'):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv('TMP' if explicit_location else 'SystemRoot', str(temporary))
    else:
        monkeypatch.delenv('SQLITE_TMPDIR', raising=False)
        monkeypatch.delenv('TMPDIR', raising=False)
        if explicit_location:
            monkeypatch.setenv('SQLITE_TMPDIR', str(temporary))
        else:
            temporary = Path('/var/tmp')
            actual_access = os.access
            monkeypatch.setattr(os, 'access', lambda path, mode, **kwargs:
                                Path(path) == temporary or actual_access(path, mode, **kwargs))
    actual_stat = Path.stat

    def stat(path, **options):
        if path == temporary:
            fields = list(actual_stat(tmp_path, **options))
            fields[2] += 1  # st_dev, the volume id
            return os.stat_result(fields)
        return actual_stat(path, **options)

    checked = []

    def disk_usage(location):
        checked.append(location)
        return SimpleNamespace(free=42 if location == temporary else 2 * db.stat().st_size)

    monkeypatch.setattr(Path, 'stat', stat)
    monkeypatch.setattr(cache.shutil, 'disk_usage', disk_usage)
    assert f'42 bytes available on {temporary}' in cache._vacuum_map(load_config(tmp_path))
    assert checked == [db.resolve().parent, temporary]
    assert _free_pages(db) == (free, pages)


def test_vacuum_rechecks_free_pages_when_another_connection_reclaimed_them(tmp_path, monkeypatch):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages
    estimate = cache._vacuum_bytes
    seen = []

    def reclaimed(con):
        needed = estimate(con)
        if not seen:
            with closing(sqlite3.connect(db)) as other:
                other.execute('VACUUM')
        seen.append(needed)
        return needed

    def unexpected_space_check(location):
        raise AssertionError('The map no longer needs compaction.')

    monkeypatch.setattr(cache, '_vacuum_bytes', reclaimed)
    monkeypatch.setattr(cache.shutil, 'disk_usage', unexpected_space_check)
    assert cache._vacuum_map(load_config(tmp_path)) == ''
    assert seen == [pages * 2 * rows(db, 'PRAGMA page_size')[0][0], 0]
    assert rows(db, 'PRAGMA quick_check') == [('ok',)]


def test_show_last_full_reports_both_cache_file_sizes(tmp_path, capsys):
    db = repository(tmp_path)
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    capsys.readouterr()
    assert cli.main(['show', '--last'], cwd=tmp_path) == 0
    assert 'cache map.sqlite:' not in capsys.readouterr().out
    assert cli.main(['show', '--last', '--full'], cwd=tmp_path) == 0
    report = capsys.readouterr().out
    for path in (db, db.with_name('task.sqlite')):
        assert f'cache {path.name}: {path.stat().st_size} bytes' in report


def test_new_task_reports_failed_vacuum_after_recording_the_baseline(tmp_path, capsys):
    db = repository(tmp_path)
    store.build(tmp_path, workers=1)
    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages
    before = disk_full('map.sqlite', 'VACUUM')
    assert cli.main(['new-task'], cwd=tmp_path, before_main=before) == 0
    assert '.flowguard/cache/map.sqlite could not be compacted: database or disk is full' in capsys.readouterr().err
    cfg = load_config(tmp_path)
    assert cache.session_baseline(cfg) == git(tmp_path, 'rev-parse', 'HEAD').decode().strip()
    assert rows(db, 'PRAGMA quick_check') == [('ok',)]
    write(tmp_path, 'conftest.py', before)
    ordinary = run(tmp_path)
    assert ordinary.returncode == 0 and '1 passed' in ordinary.stdout, ordinary.stdout + ordinary.stderr
    assert 'could not be compacted' not in ordinary.stdout + ordinary.stderr


def test_directory_link_relocates_one_worktree_cache_without_git_noise(tmp_path, monkeypatch, capsys):
    import subprocess
    worktree, disk = tmp_path / 'worktree', tmp_path / 'other-filesystem'
    worktree.mkdir()
    disk.mkdir()
    db = repository(worktree)
    db.parent.parent.mkdir()
    if os.name == 'nt':
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(db.parent), str(disk)], check=True, capture_output=True)
    else:
        db.parent.symlink_to(disk, target_is_directory=True)
    exclude = Path(git(worktree, 'rev-parse', '--git-path', 'info/exclude').decode().strip())
    with (worktree / exclude).open('a', encoding='utf-8') as file:
        file.write('\n/.flowguard/cache\n')
    git(worktree, 'check-ignore', '--quiet', '--', '.flowguard/cache')
    assert cli.main(['new-task'], cwd=worktree) == 0
    assert cli.main(['check', '--static'], cwd=worktree) == 0
    assert (disk / 'map.sqlite').samefile(db)
    assert (disk / 'task.sqlite').samefile(db.with_name('task.sqlite'))
    assert git(worktree, 'status', '--short') == b''
    free, pages = _leave_free_pages(db, data_bytes=db.stat().st_size * 2)
    assert free * 4 > pages
    checked = []

    def disk_usage(location):
        checked.append(location)
        return SimpleNamespace(free=31)

    monkeypatch.setattr(cache.shutil, 'disk_usage', disk_usage)
    assert screen(load_config(worktree), new_task=True) == 0
    assert f'31 bytes available on {disk.resolve()}' in capsys.readouterr().err
    assert checked == [disk.resolve()]
    assert _free_pages(db) == (free, pages)


def test_cache_writer_keys_and_tables_have_one_owner(tmp_path):
    import ast
    from flowguard.intent import plugin, vitest

    source = repository(tmp_path)
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    assert cli.main(['check', '--static'], cwd=tmp_path) == 0
    assert run(tmp_path).returncode == 0
    dynamic_keys = {cache._last_key(scope) for scope in (cache.REPO, cache.STATIC, 'vitest:web')}
    literal_keys = set()
    for module in (cache, plugin, vitest, store):
        tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
        literal_keys.update(call.args[1].value for call in ast.walk(tree)
                            if isinstance(call, ast.Call) and len(call.args) > 1
                            and isinstance(call.func, ast.Name) and call.func.id in ('_meta', 'put_meta')
                            and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str))

    def owners(key):
        return [filename for filename, layout in cache.CACHE_LAYOUT.items()
                if key in layout['keys'] or key.startswith(layout['prefixes'])]

    for key in literal_keys | dynamic_keys:
        assert len(owners(key)) == 1, key
    files = (source, source.with_name('task.sqlite'))
    for database in files:
        assert {k for (k,) in rows(database, "SELECT k FROM meta WHERE k<>'format'")
                if owners(k) != [database.name]} == set()
        assert {n for (n,) in rows(database, "SELECT name FROM sqlite_master WHERE type='table' AND name<>'meta'")} \
            == cache.CACHE_LAYOUT[database.name]['tables']


def test_module_index_upgrades_warm_map_and_keeps_duplicate_provider_order(tmp_path):
    first, other = tmp_path / 'a/provider.py', tmp_path / 'provider.py'
    first.parent.mkdir()
    first.write_text('from left import PIN\n\ndef amount(): return PIN\n')
    other.write_text('from right import PIN\n\ndef amount(): return PIN\n')
    (tmp_path / 'left.py').write_text('PIN = 5\n')
    (tmp_path / 'right.py').write_text('PIN = 7\n')
    from flowguard.structure import build

    def graph():
        return closing(build(tmp_path, roots=['a'], workers=1))

    with graph() as current:
        assert current._module_imports('provider') == {'PIN': 'left:PIN'}
        epoch = current.stats['build']
        with current.con:
            current.con.execute('DROP INDEX file_module')
    with graph() as current:
        index = {name: unique for _, name, unique, *_ in current.con.execute("PRAGMA index_list('file')")}
        assert index['file_module'] == 0
        assert current.stats['build'] == epoch and current.stats['parsed'] == current.stats['linked'] == 0
        assert current._module_imports('provider') == {'PIN': 'left:PIN'}
        search = current.con.execute('EXPLAIN QUERY PLAN SELECT path FROM file WHERE module=? ORDER BY rowid LIMIT 1',
                                     ('provider',)).fetchall()
        assert any('USING INDEX file_module' in row[-1] for row in search), search
    first.write_text('from left import PIN\n\ndef amount(): return PIN + 1\n')
    with graph() as current:
        assert current._module_imports('provider') == {'PIN': 'right:PIN'}
    other.unlink()
    with graph() as current:
        assert current._module_imports('provider') == {'PIN': 'left:PIN'}
