"""Read the existing map cache and declaration facts without importing project code."""
from __future__ import annotations

import ast
from collections import Counter
from contextlib import ExitStack, closing, contextmanager, nullcontext
from contextvars import ContextVar
import json
import os
import re
from pathlib import Path
import shutil
import sqlite3
import sys
import time
import zlib

from .config import intent_files
from .loader import api_aliases, api_call_name, is_literal, literal_problems, sdk_statement_aliases
from flowguard.map.common import CACHE_TIMEOUT, MapError, begin_write, cache_dir, content_digest, git_common_directory, git_head, \
    literal_value as _literal, timed_step


TASK_FORMAT = 'flowguard-task-1'
BASELINE_METADATA_PHASE = 'task baseline metadata'
_BASELINE_METADATA_TIMER = ContextVar('baseline_metadata_timer', default=nullcontext)
LEASES = 'vitest_leases'
LEASE_SECONDS = 24 * 60 * 60
SEALED_COPIES = 'sealed_copy_results'
SEALED_COPY_LIMIT = 256 * 1024
# Persisted records are owned by one cache. The format marker and meta container belong to each file's schema.
CACHE_LAYOUT = {
    'map.sqlite': dict(keys={'brief_counts', 'task_backlog_preview', 'build', 'built_at', 'reader_digest', 'reader_parts',
                            'static_map_findings', 'sealed_jobs',
                            'ledger_handler_facts', 'ledger_evaluation', 'label_groups', 'copy_groups', 'writer_groups'},
                        prefixes=('baseline_facts:', 'known_pin_record:', 'known_pin_sites:'),
                       tables={'root', 'file', 'node', 'edge', 'site', 'key', 'tok', 'post', 'unres', 'gone', 'delta', 'part',
                               'import_declaration'}),
    'task.sqlite': dict(keys={'task_baseline', 'last_lines', 'intent_attempt', 'intent_collection', 'intent_dependencies',
                             'ordinary_collection', 'ordinary_input_snapshot', 'ordinary_syntax_facts',
                             'runtime_observations', 'python_handler_reach', LEASES, 'task_start_notice',
                             'previous_task_format', 'map_rebuild_notice', 'site_history_build', SEALED_COPIES},
                        prefixes=('last_lines:',),
                        tables={'reading', 'result', 'test_dependency', 'site_history'}),
}
TASK_SCHEMA = '''
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS reading(test TEXT PRIMARY KEY, outcome TEXT, kind TEXT, reason TEXT,
  phase TEXT, seconds REAL, stamp REAL);
CREATE TABLE IF NOT EXISTS result(item TEXT PRIMARY KEY, rule TEXT, verdict TEXT, payload TEXT, stamp REAL);
CREATE TABLE IF NOT EXISTS test_dependency(file TEXT PRIMARY KEY, group_id TEXT, unknown INT);
CREATE TABLE IF NOT EXISTS site_history(node TEXT, line INT, field TEXT, op TEXT, const TEXT, value TEXT,
  vkind TEXT, identity TEXT, leads TEXT, neg INT, pred TEXT, file TEXT, sigs TEXT, build INT);
CREATE INDEX IF NOT EXISTS site_history_node ON site_history(node);
'''


def task_path(map_path):
    """The task cache that belongs to this map, also for an isolated map built at an explicit path."""
    return map_path.with_name('task.sqlite') if map_path.name == 'map.sqlite' else map_path.with_suffix('.task.sqlite')


def ready_task(con, database='main'):
    """Read or install the current schema within the writer's transaction."""
    from ..structure import store
    before = store.format_of(con, database)
    if before == TASK_FORMAT:
        return
    store.reset_schema(con, TASK_SCHEMA, TASK_FORMAT, database)
    if before is not None:
        put_meta(con, 'previous_task_format', before, database=database)
    # A missing field or literal is distinct from an empty string in historical source.
    con.execute(f"CREATE UNIQUE INDEX {database}.site_history_key ON site_history("
                "node, COALESCE(field, x''), COALESCE(op, x''), COALESCE(const, x''), COALESCE(value, x''), "
                "COALESCE(identity, x''), file, COALESCE(sigs, x''))")


@contextmanager
def task_writer(cfg):
    """Open one task cache transaction, rollback and close on failure."""
    from ..structure.store import MapCacheError
    path = cfg.cache / 'task.sqlite'
    try:
        cache_dir(cfg.root)
        with closing(sqlite3.connect(path, timeout=CACHE_TIMEOUT)) as con, con:
            begin_write(con)
            ready_task(con)
            yield con
    except (sqlite3.DatabaseError, OSError) as error:
        raise MapCacheError(path, 'task cache could not be written', error) from error


@contextmanager
def task_reader(path):
    """An existing task cache of this format, or None, with no writes."""
    from ..structure.store import MapCacheError, format_of
    if not path.is_file():
        yield None
        return
    try:
        with _read_only(path) as con:
            yield con if format_of(con) == TASK_FORMAT else None
    except sqlite3.DatabaseError as error:
        raise MapCacheError(path, 'task cache could not be read', error) from error


def _read_only(path):
    """A read-only connection to the map cache at `path`, closed when its `with` block ends. It waits for another
    run's commit as long as a writer waits for the lock (`CACHE_TIMEOUT`), not sqlite's 5 s, so reading the cache
    while another FlowGuard run writes it waits instead of failing (R85)."""
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=CACHE_TIMEOUT))


# flowguard: writers meta.k put_meta
# flowguard: writers meta.v put_meta
def put_meta(con, name, text, *, database='main'):
    """The one writer of the test cache's keys in the map's SQLite meta table (the map writes its own keys). Outside a
    transaction it takes the write lock first (`begin_write`), so a run that waits for another run's write says so."""
    _write_transaction(con)
    con.execute(f'INSERT OR REPLACE INTO {database}.meta(k,v) VALUES(?,?)', (name, text))


def base_commit(value):
    """`check --base` and pytest's `--flowguard-base`: a commit. An empty one (a failed `$(git merge-base ...)`) is
    refused, never read as no base."""
    import argparse
    if not value.strip():
        raise argparse.ArgumentTypeError('needs a commit; it is empty (did the command that gives it fail?)')
    return value


def _recover_base(cfg):
    """Local ways to obtain the old object, selected without fetching or moving the task start."""
    from flowguard.map.common import git_run
    if git_run(cfg.root, 'rev-parse', '--is-shallow-repository').stdout.strip() == b'true':
        return 'fetch more history (e.g. git fetch --deepen 1) or fetch the branch containing it'
    return 'fetch the branch containing it'


def base_problem(cfg, base):
    """An explicit baseline must resolve to a commit. Keep Git's error and offer recovery for a missing ref."""
    from flowguard.map.common import git_run
    revision = base + '^{commit}'
    found = git_run(cfg.root, 'rev-parse', '--verify', '--end-of-options', revision, allowed=(0, 128))
    if not found.returncode:
        return ''
    reason = os.fsdecode(found.stderr).strip() or f'exit status {found.returncode}'
    problem = f'cannot resolve baseline {base!r}: git rev-parse failed in {cfg.root}: {reason}'
    # Quiet verification returns 1 for an unavailable revision, 128 for an unusable work tree or Git failure.
    missing = git_run(cfg.root, 'rev-parse', '-q', '--verify', '--end-of-options', revision, allowed=(0, 1, 128))
    if missing.returncode == 1 and not missing.stderr:
        problem += f'; check the commit or ref name, or {_recover_base(cfg)}'
    return problem


def baseline_context(cfg, kind, ahead):
    """Explain a missing or off-branch stored baseline without resolving Git again on normal checks."""
    if kind == 'missing':
        return f'{_recover_base(cfg)} to keep this comparison, or run python -m flowguard new-task to start at HEAD'
    if kind == 'task' and ahead is None:
        return 'available HEAD history does not contain the task start; its saved commit remains the baseline'
    return ''


def session_baseline(cfg, *, remember=False):
    """The comparison commit: `task_baseline`'s, recording nothing; None where nothing can be compared: outside
    Git, before the first commit, and for a recorded commit this repository lacks (kind 'missing', which pytest,
    `check` and `check --static` name in their title with the next step). `remember` is the brief's call
    (`remember_baseline`), which keeps a task's baseline while HEAD descends from it."""
    if remember:
        return remember_baseline(cfg)[0]
    commit, kind = task_baseline(cfg)
    return None if kind == 'missing' else commit


def task_baseline(cfg, *, record=False):
    """(commit, kind) of `task_start`, without the distance from HEAD."""
    return task_start(cfg, record=record)[:2]


@contextmanager
def baseline_metadata_timing(timer=None):
    """Measure this run's saved baseline metadata, using its exclusive timer when it has one."""
    seconds = Counter({BASELINE_METADATA_PHASE: 0.0})

    @contextmanager
    def measured():
        started = time.perf_counter()
        try:
            yield
        finally:
            seconds[BASELINE_METADATA_PHASE] += time.perf_counter() - started

    token = _BASELINE_METADATA_TIMER.set(measured if timer is None else timer)
    try:
        yield seconds
    finally:
        _BASELINE_METADATA_TIMER.reset(token)


def task_start(cfg, *, record=False, map_timer=nullcontext):
    """(commit, kind, ahead) of the task-start commit in the existing SQLite meta: kind 'task' for a recorded one,
    `ahead` the number of commits HEAD lies after it (None when HEAD does not descend from it); 'missing' for a
    recorded commit this repository does not have (a shallow clone, history rewritten and collected, a cache from
    another clone), which compares nothing until the brief or new-task records HEAD; 'HEAD' when nothing is
    recorded and HEAD stands in; (None, None, None) outside Git or before the first commit. A recorded commit
    costs one git call (`_position`). `record` is the call of pytest with the plugin and of `check` and
    `check --static` without an explicit baseline: when nothing is recorded it records HEAD, so a task that never
    runs the brief gets its baseline at its first run. It never moves a recorded baseline, not even one HEAD does
    not descend from (a run on another branch, an older commit, a bisect step, IDE test discovery after a branch
    switch) or one that is missing: only the brief and new-task move it (`remember_baseline`), and they say why, so
    a run elsewhere neither hides what the task committed nor blames an older commit's changes on it. A detached
    HEAD (a tag or an older commit checked out, a bisect step, a CI checkout) records nothing either: a test run
    there would otherwise fix the next task's start on that commit. Other readers (vitest, `ledger check`,
    `debug watch`) record nothing. `map_timer` times a stale map rebuild when the caller reports run phases."""
    if git_common_directory(cfg.root) is None:
        return None, None, None
    version = _map_version(cfg) if record else None
    recorded = _recorded_baseline(cfg)
    if record:
        _replace_stale_map(cfg, version, map_timer=map_timer)
    if recorded is not None:
        known, ahead = _position(cfg, recorded)
        return (recorded, 'task', ahead) if known else (recorded, 'missing', None)
    head = git_head(cfg.root)
    if head is None:
        return None, None, None
    if record and _on_branch(cfg):
        recorded, created = _record_baseline(cfg, head, version, replace=False)
        if created:
            return head, 'recorded', 0
        known, ahead = _position(cfg, recorded)
        return (recorded, 'task', ahead) if known else (recorded, 'missing', None)
    return head, 'HEAD', 0


def _position(cfg, recorded):
    """(known, ahead) of a recorded commit in one git call: `known` is False when this repository lacks it;
    `ahead` is the number of commits HEAD lies after it when HEAD descends from it, else None."""
    from flowguard.map.common import git_run
    found = git_run(cfg.root, 'rev-list', '--left-right', '--count', f'{recorded}...HEAD', allowed=(0, 128))
    if not found.returncode:
        behind, ahead = (int(number) for number in found.stdout.split())
        return True, None if behind else ahead
    # Git refuses the range for a commit it lacks, and for a HEAD without a commit (an orphan branch).
    if git_run(cfg.root, 'rev-parse', '-q', '--verify', recorded + '^{commit}', allowed=(0, 1)).returncode:
        return False, None
    if git_head(cfg.root) is None:
        return True, None
    raise MapError(f'git rev-list failed in {cfg.root}: '
                   + (found.stderr.decode(errors='replace').strip() or f'exit status {found.returncode}'))


def _on_branch(cfg):
    """Is HEAD a branch (not detached)?"""
    from flowguard.map.common import git_symbolic_head
    return git_symbolic_head(cfg.root)


def _recorded_baseline(cfg):
    """The recorded task-start commit, or None when nothing is recorded; an unreadable record raises."""
    from ..structure.store import MapCacheError
    path = cfg.cache / 'task.sqlite'
    try:
        with task_reader(path) as con:
            row = con.execute("SELECT v FROM meta WHERE k='task_baseline'").fetchone() if con is not None else None
            if row:
                with _BASELINE_METADATA_TIMER.get()():
                    return _baseline_entry(row[0])['commit']
            return None
    except (sqlite3.DatabaseError, ValueError, TypeError) as error:
        raise MapCacheError(path, 'task baseline could not be read', error) from error


def _baseline_entry(raw):
    data = json.loads(raw)
    commit = data.get('commit') if isinstance(data, dict) else None
    if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('task_baseline needs a full 40-character commit')
    return data


def _map_version(cfg):
    from ..structure.store import cache_format
    return cache_format(cfg.cache / 'map.sqlite')


def _replace_stale_map(cfg, version, *, map_timer=nullcontext):
    from ..structure import store
    if version is not None and version != store.FORMAT:
        with map_timer():
            return store.build(cfg.root, roots=cfg.roots).get('previous_format')


def _record_baseline(cfg, commit, map_version=None, *, replace=True, notice=None):
    """Keep the one start and prune other baseline facts in the same SQLite transaction."""
    from ..structure import store
    path = cfg.cache / 'map.sqlite'
    recorded_now = ''
    try:
        with closing(store.connect(path)) as con, con:
            con.execute('ATTACH DATABASE ? AS task', (str(task_path(path)),))
            begin_write(con)
            ready_task(con, 'task')
            old = con.execute("SELECT v FROM task.meta WHERE k='task_baseline'").fetchone()
            with _BASELINE_METADATA_TIMER.get()():
                previous = _baseline_entry(old[0])['commit'] if old else None
                if old and not replace:
                    return previous, False
                if not old:
                    origins = dict(con.execute(
                        "SELECT k,v FROM task.meta WHERE k IN ('previous_task_format','map_rebuild_notice')"))
                    ignored_task = origins.get('previous_task_format')
                    ignored_map = map_version if map_version != store.FORMAT else None
                    ignored_map = ignored_map or origins.get('map_rebuild_notice')
                    if ignored_task:
                        reason = (f'.flowguard/cache/task.sqlite has format {ignored_task}; '
                                  'its task start, last runs and readings were not read')
                    elif ignored_map:
                        reason = (f'.flowguard/cache/map.sqlite had format {ignored_map}; '
                                  'the task start, last runs and readings kept there were not read')
                    else:
                        reason = 'none was recorded'
                    recorded_now = f'task start recorded now at HEAD {commit[:7]} ({reason})'
                    put_meta(con, 'task_start_notice', recorded_now, database='task')
                elif previous != commit:
                    con.execute("DELETE FROM task.meta WHERE k='task_start_notice'")
            if store.format_of(con) == store.FORMAT:
                con.execute("DELETE FROM meta WHERE k GLOB 'baseline_facts:*' AND k NOT GLOB ?",
                            (f'baseline_facts:{commit}:*',))
            if previous != commit:
                with _BASELINE_METADATA_TIMER.get()():
                    started = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
                    put_meta(con, 'task_baseline', json.dumps({'commit': commit, 'started': started}), database='task')
    except sqlite3.DatabaseError as error:
        raise store.MapCacheError(task_path(path), 'task baseline could not be written', error) from error
    if notice is not None and recorded_now:
        notice.append(recorded_now)
    return commit, True


def _vacuum_bytes(con):
    """Free space for a VACUUM when more than a quarter of the map is unused."""
    pages, = con.execute('PRAGMA page_count').fetchone()
    free, = con.execute('PRAGMA freelist_count').fetchone()
    if free * 4 <= pages:
        return 0
    page_size, = con.execute('PRAGMA page_size').fetchone()
    # SQLite may need a temporary database and a rollback journal during the rewrite.
    return 2 * pages * page_size


def _vacuum_locations(path):
    """The actual map directory and the SQLite temp volume if separate."""
    target = path.resolve().parent
    if os.name == 'nt':
        names = ('TMP', 'TEMP', 'USERPROFILE', 'SystemRoot')
        temporary = next((Path(folder) for name in names if (folder := os.environ.get(name))), None)
    else:
        folders = (os.environ.get('SQLITE_TMPDIR'), os.environ.get('TMPDIR'), '/var/tmp', '/usr/tmp', '/tmp', '.')
        temporary = next((Path(folder) for folder in folders
                          if folder and Path(folder).is_dir() and os.access(folder, os.W_OK | os.X_OK)), None)
    if temporary is not None and temporary.stat().st_dev != target.stat().st_dev:
        return target, temporary.resolve()
    return (target,)


@timed_step('cache compaction decision')
def _vacuum_map(cfg):
    """Reclaim disposable pages at explicit new-task when the map and disk make it worthwhile."""
    path = cfg.cache / 'map.sqlite'
    try:
        with closing(sqlite3.connect(path, timeout=CACHE_TIMEOUT)) as con:
            if not _vacuum_bytes(con):
                return ''
            # A second new-task may have compacted this map while this one waited. SQLite
            # keeps the exclusive lock after this transaction until the connection closes.
            con.execute('PRAGMA locking_mode=EXCLUSIVE')
            with con:
                con.execute('BEGIN EXCLUSIVE')
                needed = _vacuum_bytes(con)
            if not needed:
                return ''
            for location in _vacuum_locations(path):
                available = shutil.disk_usage(location).free
                if available < needed:
                    return (f'.flowguard/cache/map.sqlite compaction skipped: needs {needed} bytes free, '
                            f'{available} bytes available on {location}')
            with timed_step('VACUUM'):
                con.execute('VACUUM')
    except sqlite3.OperationalError as error:
        return f'.flowguard/cache/map.sqlite could not be compacted: {error}'
    except OSError as error:
        return f'.flowguard/cache/map.sqlite compaction space could not be verified: {error}'
    return ''


def cache_notices(cfg, *, upgraded_from=None, runs=None):
    """Cache upgrade notes, and the task start when rendering the last receipts."""
    with task_reader(cfg.cache / 'task.sqlite') as con:
        if con is None:
            return []
        notices = dict(con.execute(
            "SELECT k,v FROM meta WHERE k IN ('map_rebuild_notice','task_start_notice','task_baseline')"))
    lines = []
    if upgraded_from is not None:
        lines.append('map cache rebuilt in this run: .flowguard/cache/map.sqlite had format ' + upgraded_from)
    elif previous := notices.get('map_rebuild_notice'):
        lines.append('previous map cache upgrade: .flowguard/cache/map.sqlite had format ' + previous)
    if runs is not None and (raw := notices.get('task_baseline')):
        task = _baseline_entry(raw)
        commit, started = task['commit'], task.get('started')
        last = runs[0] if runs else None
        if (last and last['stamp'] is not None and not last.get('started')
                and last.get('baseline_kind') == 'recorded' and last.get('baseline') == commit
                and 'task_start_notice' in notices):
            lines.append(notices['task_start_notice'])
        elif started:
            lines.append(f'task started at {started}, HEAD {commit[:7]}')
        else:
            lines.append(f'task start at HEAD {commit[:7]} (time was not recorded)')
    return lines


def _commits(number):
    return f'{number} commit{"s" * (number != 1)}'


def remember_baseline(cfg, *, new_task=False, map_upgrade=None, notice=None):
    """(commit, note) of the brief. The task baseline is recorded at HEAD only when none is recorded, when
    the recorded commit is not an ancestor of HEAD (another branch, rewritten history) or this repository lacks
    it, or when `new_task` starts the next task (`python -m flowguard new-task`). Commits made during a task keep
    its baseline, so what the task changed stays reported. On a detached HEAD (a tag or an older commit checked
    out, a bisect step) the brief neither moves nor records it, as test runs do not: back on the branch the task's
    commits are still reported; new-task records HEAD there too. `note` says why the baseline is where it is, ''
    when it was recorded at HEAD with nothing recorded before. When new-task replaces a start HEAD descends from,
    the note says those commits are no longer compared and how to compare them once (pytest, or `check --static` in
    a project whose tests npm runs, `deps.static_only`). Test runs only record a
    baseline when none is recorded (`task_start(record=True)`); moving one is this call's alone, as it says why.
    `map_upgrade` and `notice` receive events only if this call commits that upgrade or first baseline."""
    if git_common_directory(cfg.root) is None:
        return None, ''
    head = git_head(cfg.root)
    if head is None:
        return None, ''
    version = _map_version(cfg)
    recorded = _recorded_baseline(cfg)
    upgraded_from = _replace_stale_map(cfg, version)
    if upgraded_from is not None and map_upgrade is not None:
        map_upgrade.append(upgraded_from)
    known, ahead = _position(cfg, recorded) if recorded is not None else (False, None)
    if new_task:
        if recorded is None or recorded == head:
            _record_baseline(cfg, head, version, notice=notice)
            return head, f'baseline: new task from HEAD {head[:12]}'
        from .deps import static_only       # a TS/JS project has no pytest run to compare with: its map checks do
        compare = recorded if not known or ahead is None else recorded[:12]
        once = (f'python -m flowguard check --static --base {compare}' if static_only(cfg)
                else f'python -m pytest --flowguard-base {compare}')
        recovery = _recover_base(cfg) if not known else ''
        _record_baseline(cfg, head, version, notice=notice)
        if not known:
            return head, (f'baseline: new task from HEAD {head[:12]} (was {recorded[:12]}, not in this repository: '
                          f'{recovery} and compare once with {once})')
        if ahead is None:
            return head, (f'baseline: new task from HEAD {head[:12]} (was {recorded[:12]}, outside the available history of HEAD: '
                          f'compare the old start once with {once})')
        return head, (f'baseline: new task from HEAD {head[:12]} (was {recorded[:12]}, {_commits(ahead)} before HEAD: those changes '
                      f'are no longer compared; compare them once with {once})')
    if not _on_branch(cfg):
        state = ('HEAD stands in' if recorded is None else
                 f'the recorded {recorded[:12]} is not in this repository, so nothing is compared' if not known else
                 f'the task baseline stays at {recorded[:12]}, which HEAD does not descend from' if ahead is None else
                 f'the task baseline stays at {recorded[:12]}' + (f', {_commits(ahead)} before HEAD' if ahead else ''))
        return recorded or head, f'baseline: HEAD is detached, so the brief records nothing ({state}); python -m flowguard new-task starts a task here'
    if known and ahead is not None:
        return recorded, (f'baseline: task start, {_commits(ahead)} before HEAD; python -m flowguard new-task starts the next '
                          'task at HEAD for this working tree, and every agent working in it shares that start') if ahead else ''
    _record_baseline(cfg, head, version, notice=notice)
    if recorded is not None:
        return head, f'baseline: recorded {recorded[:12]} is ' + ('not an ancestor of HEAD' if known else 'not in this repository') + '; the task starts at HEAD'
    return head, ''


def row_binding(node, aliases, bindings, imports=None, seen=()):
    """Bind a single example or a flat literal sequence. Nested groups are not rows."""
    unknown = (None, imports, aliases)
    if isinstance(node, ast.Name) and node.id in bindings and node.id not in seen:
        held = bindings[node.id]
        if isinstance(held, ast.AST):
            return row_binding(held, aliases, bindings, imports, (*seen, node.id))
        return held
    if isinstance(node, ast.Call) and api_call_name(node, aliases) == 'row':
        return node, imports, aliases
    if isinstance(node, (ast.List, ast.Tuple)):
        return [entry for arg in node.elts for entry in row_arguments(arg, aliases, bindings, imports, seen)]
    return unknown


def row_arguments(node, aliases, bindings, imports=None, seen=()):
    spread = isinstance(node, ast.Starred)
    value = row_binding(node.value if spread else node, aliases, bindings, imports, seen)
    if isinstance(value, list) == spread:
        return value if spread else [value]
    return [(None, imports, aliases)]


def _definition(node, bindings):
    """For comparison only. Ignore layout, include referenced values, never execute a declaration."""
    used, pending = {}, [node]
    while pending:
        for part in ast.walk(pending.pop()):
            if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load) and part.id in bindings and part.id not in used:
                used[part.id] = ast.dump(bindings[part.id])
                pending.append(bindings[part.id])
    return ast.dump(node), used


def scan(cfg, texts=None, *, literal_sites=False, registrations=None, definitions=False):
    """Static screen/history facts from text or bytes, or just direct SDK sites with literal bindings."""
    texts = texts if texts is not None else {cfg.rel(p): p.read_bytes() for p in intent_files(cfg)}
    rules, errors, lines = {}, [], 0
    identifiers, flow_calls = {}, []
    def expanded(node, bindings, seen=()):
        if isinstance(node, ast.Name) and node.id in bindings and node.id not in seen:
            return expanded(bindings[node.id], bindings, (*seen, node.id))
        return node
    def items(node, bindings, seen=()):
        if isinstance(node, ast.Name) and node.id in bindings:
            return [node] if node.id in seen else items(bindings[node.id], bindings, (*seen, node.id))
        node = expanded(node, bindings)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [child for value in node.elts for child in
                    (items(value.value, bindings, seen) if isinstance(value, ast.Starred) else [expanded(value, bindings)])]
        return [node] if node is not None else []
    def anchor_names(node, bindings):
        return [_literal(value) if isinstance(_literal(value), str) else 'unresolved:' + ast.unparse(value)
                for value in items(node, bindings)]
    for relative, text in sorted(texts.items()):
        lines += len(text.splitlines())
        try:
            tree = ast.parse(text, relative)
        except SyntaxError as error:
            errors.append(dict(file=relative, line=error.lineno or 0, msg=str(error)))
            continue
        if not literal_sites:
            errors.extend(literal_problems(tree, relative))
        aliases = api_aliases(tree)
        scopes = dict(sdk_statement_aliases(tree)) if literal_sites else {}
        bindings = {} if literal_sites and not definitions else {
            target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)}
        if definitions:
            bindings.update({node.target.id: node.value for node in tree.body if isinstance(node, ast.AnnAssign)
                             and isinstance(node.target, ast.Name) and node.value is not None})
        names, declarations = {}, {}
        imported = {}
        module = '.'.join(Path(relative).with_suffix('').parts)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                prefix = module.split('.')[:-node.level] if node.level else []
                origin = '.'.join([*prefix, node.module or '']).strip('.')
                imported.update({a.asname or a.name: origin + '.' + a.name for a in node.names})
        for function in (n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
            for decorator in function.decorator_list:
                if not isinstance(decorator, ast.Call) or api_call_name(decorator, scopes.get(function, aliases)) != 'rule':
                    continue
                arguments = {}
                for key, value in zip(('id', 'decides', 'source', 'fields'), decorator.args):
                    if isinstance(value, ast.Starred):
                        break  # Later positions depend on how many arguments this expands to.
                    arguments[key] = value
                arguments.update((k.arg, k.value) for k in decorator.keywords)
                identifier = _literal(arguments.get('id'))
                if not isinstance(identifier, str):
                    continue
                values = {key: _literal(arguments[key]) for key in ('decides', 'source', 'quote') if key in arguments}
                if identifier in rules:
                    errors.append(dict(file=relative, line=function.lineno, msg=f'duplicate declaration {identifier}'))
                names[function.name] = declarations[function] = identifier
                identifiers[module + '.' + function.name] = identifier
                rules[identifier] = dict(id=identifier, decides=values.get('decides', ''), source=values.get('source', ''),
                    kind='rule', file=relative, line=function.lineno, quote=values.get('quote'),
                    doc=ast.get_docstring(function) or '', rows=0, retired=0, homes=[], row_records=[],
                    anchors=anchor_names(arguments.get('anchor'), bindings))
                field_node = arguments.get('fields')
                rules[identifier]['fields'] = {_literal(key): ast.unparse(value) for key, value in zip(field_node.keys, field_node.values)} if isinstance(field_node, ast.Dict) else {}
                rules[identifier]['direct_anchors'] = list(rules[identifier]['anchors'])
                if definitions:
                    rules[identifier]['definition'] = _definition(function, bindings)
        if registrations is not None and declarations:
            registrations(tree, declarations, module)
        calls = ((node, aliases) for node in ast.walk(tree) if isinstance(node, ast.Call))
        if literal_sites:
            calls = ((node.value, names) for node, names in scopes.items()
                     if isinstance(node, (ast.Expr, ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Call))
        for call, call_aliases in calls:
            if api_call_name(call, call_aliases) == 'flow':
                keywords = {key.arg: key.value for key in call.keywords}
                identifier = _literal(call.args[0] if call.args else keywords.get('identifier'))
                if not isinstance(identifier, str):
                    errors.append(dict(file=relative, line=call.lineno, msg='flow id must be a literal'))
                    continue
                if identifier in rules:
                    errors.append(dict(file=relative, line=call.lineno, msg=f'duplicate declaration {identifier}'))
                rules[identifier] = dict(id=identifier, decides='flow', source=_literal(keywords.get('source'), ''),
                    kind='flow', file=relative, line=call.lineno, doc='', rows=0, retired=0,
                    homes=[], anchors=[], fields={}, row_records=[])
                if definitions:
                    rules[identifier]['definition'] = _definition(call, bindings)
                flow_calls.append((identifier, names, imported, keywords, bindings, call_aliases))
            if literal_sites:
                continue
            if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
                continue
            item = rules.get(names.get(call.func.value.id))
            if item is None:
                continue
            if call.func.attr != 'rows':
                continue
            for argument in call.args:
                for row, _, _ in row_arguments(argument, aliases, bindings):
                    if row is None:
                        errors.append(dict(file=relative, line=call.lineno,
                                           msg='row registration unresolved by AST: ' + ast.unparse(argument)))
                        continue
                    inputs = {k.arg: k.value for k in row.keywords if k.arg is not None and k.arg not in {'expect', 'why', 'retired'}}
                    fields = {name: ast.dump(value, include_attributes=False) for name, value in inputs.items()}
                    values = {k.arg: _literal(k.value) for k in row.keywords}
                    retired = values.get('retired')
                    expect = next((ast.dump(k.value, include_attributes=False) for k in row.keywords if k.arg == 'expect'), '')
                    literal_inputs = all(k.arg is not None for k in row.keywords) and all(map(is_literal, inputs.values()))
                    shown = ' '.join(f'{name}={ast.unparse(value)}' for name, value in sorted(inputs.items())) if literal_inputs else ''
                    item['row_records'].append(dict(fields=fields, expect=expect, line=row.lineno, retired=retired,
                                                    why=values.get('why', ''), inputs=shown))
                    item['retired' if retired else 'rows'] += 1
    def refs(node, names, imported):
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else []
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [value for child in node.elts for value in refs(child, names, imported)]
        if isinstance(node, ast.Name):
            return [names.get(node.id) or identifiers.get(imported.get(node.id)) or 'unresolved:' + node.id]
        return ['unresolved:' + ast.unparse(node)] if node is not None else []
    for identifier, names, imported, keywords, bindings, aliases in flow_calls:
        item = rules[identifier]
        nodes = {}
        lower_models = []
        unknown = []
        for value in items(keywords.get('nodes'), bindings):
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                nodes[value.value] = value.value
            elif isinstance(value, ast.Call) and api_call_name(value, aliases) == 'Node':
                arguments = {k.arg: expanded(k.value, bindings) for k in value.keywords}
                local = _literal(expanded(value.args[0] if value.args else arguments.get('name'), bindings))
                anchor = arguments.get('anchor') or (value.args[1] if len(value.args) > 1 else None)
                target = _literal(expanded(anchor, bindings), False if definitions and anchor is not None else None)
                if target is None or target == '':
                    target = local
                if isinstance(local, str) and isinstance(target, str):
                    nodes[local] = target
                    lower_models.extend(refs(arguments.get('model'), names, imported))
                else:
                    unknown.append('node reference: ' + ast.unparse(value))
            else:
                unknown.append('node reference: ' + ast.unparse(value))
        item['nodes'] = nodes
        item['models'] = list(dict.fromkeys(lower_models))
        unknown.extend('lower model reference: ' + name for name in item['models'] if name not in rules)
        item['anchors'] = list(dict.fromkeys(nodes.values()))
        for value in items(keywords.get('relations'), bindings):
            if not isinstance(value, ast.Call) or api_call_name(value, aliases) != 'Relation':
                unknown.append('relation reference: ' + ast.unparse(value));continue
            arguments = {key.arg: expanded(key.value, bindings) for key in value.keywords}
            target = value.args[0] if value.args else arguments.get('rule')
            identifiers_ = refs(expanded(target, bindings), names, imported)
            inputs = expanded(value.args[1] if len(value.args) > 1 else arguments.get('inputs'), bindings)
            actual = expanded(value.args[2] if len(value.args) > 2 else arguments.get('actual'), bindings)
            trigger = _literal(expanded(value.args[3] if len(value.args) > 3 else arguments.get('on'), bindings))
            readings = list(inputs.values) if isinstance(inputs, ast.Dict) else []
            if inputs is not None and not isinstance(inputs, ast.Dict):
                unknown.append('input mapping: ' + ast.unparse(inputs))
            readings += [actual] if actual is not None and not (isinstance(actual, ast.Constant) and actual.value is None) else []
            node_names = [trigger] if isinstance(trigger, str) and trigger else []
            state_refs = []
            for read in readings:
                read = expanded(read, bindings)
                if isinstance(read, ast.Call) and api_call_name(read, aliases) == 'Read':
                    args = {k.arg:k.value for k in read.keywords}
                    name = _literal(expanded(read.args[0] if read.args else args.get('node'), bindings))
                    field = _literal(expanded(read.args[1] if len(read.args)>1 else args.get('field'), bindings))
                    if name == '$state':
                        if isinstance(field, str):state_refs.append(field)
                    elif isinstance(name, str):node_names.append(name)
                    if isinstance(field, str) and field.startswith('state.'):
                        state_refs.append(field.removeprefix('state.'))
                else:unknown.append('reading reference: ' + ast.unparse(read))
            anchors = list(dict.fromkeys([nodes[name] for name in node_names if name in nodes] + state_refs))
            item['anchors'] = list(dict.fromkeys(item['anchors'] + state_refs))
            unknown.extend('reading node: ' + name for name in node_names if name not in nodes)
            for rule_id in identifiers_:
                if rule_id not in rules:
                    unknown.append('relation rule: ' + rule_id);continue
                rule = rules[rule_id]
                rule['anchors'] = list(dict.fromkeys(rule.get('anchors', []) + anchors))
                rule.setdefault('flows', []).append(identifier)
        item['navigation_unknown'] = list(dict.fromkeys(unknown))
    return dict(rules=rules, errors=errors, files=sorted(texts), intent_lines=lines)


def retired_declaration_paths(cfg):
    """The declaration paths to check alongside the current map, if one is built."""
    return dict.fromkeys(cfg.rel(path) for path in intent_files(cfg) if path.is_file())


def retired_declaration_inputs(cfg, source_bytes=None):
    """Report literal retired code sites without importing project declarations."""
    from .signals import finding, load_finding_name, load_step
    from .sources import _retired_site_problem

    if source_bytes is None:
        source_bytes = retired_declaration_paths(cfg)
    texts = {}
    for relative, raw in source_bytes.items():
        if raw is None:
            path = cfg.root / relative
            if not path.is_file():
                continue
            raw = path.read_bytes()
        if b'flowguard' in raw:
            texts[relative] = raw
    if not texts:
        return []
    findings = []
    for entry in scan(cfg, texts, literal_sites=True)['rules'].values():
        references = entry.get('direct_anchors', entry.get('nodes', {}).values())
        file, place = entry['file'], f'{entry["file"]}:{entry["line"]}'
        for reference in references:
            if reference.startswith('unresolved:'):
                continue
            problem = _retired_site_problem(reference, reference.rpartition(':')[0])
            if problem:
                what, step = load_step(f'{entry["id"]}: {problem}')
                findings.append(finding('input', load_finding_name(place, what), f'load {place}', [what], step,
                                        places=(place,), files=(file,)))
    return findings


def declaration_names(cfg, summary):
    """Known failure-diagnostic items, without executing intent or application code.

    Scenario bindings require the loader's argument plan. Report that boundary
    instead of implementing a second binding resolver for a missing plugin.
    """
    from contextlib import closing
    from .anchors import collect
    from .loader import item_names
    from ..structure import build
    rules = summary['rules']
    index = None
    if any(rule.get('direct_anchors') for rule in rules.values()):
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            index = collect(graph)
    declared, unresolved = [], []
    for identifier, rule in rules.items():
        targets = list(rule.get('homes', ()))
        for name in rule.get('direct_anchors', ()):
            found = index.named(name, 'sensor') if index is not None else ()
            targets.extend(anchor.target for anchor in found)
            if not found:
                targets.append(name)
        declared.extend(item_names(identifier, dict.fromkeys(targets), kind=rule['kind']))
        if rule.get('flows'):
            unresolved.append(identifier)
    return declared, unresolved


# flowguard: event CHECK_RESULTS(cfg: Config)
def observations(cfg):
    """Read the last historical observation view only when explicitly requested."""
    path = cfg.cache / 'task.sqlite'
    with task_reader(path) as con:
        if con is None:
            return {}
        row = con.execute("SELECT v FROM meta WHERE k='runtime_observations'").fetchone()
    if row is None:
        return {}
    try:
        value = json.loads(row[0])
        if not isinstance(value, dict):
            raise ValueError('expected an observation object')
        return value
    except (ValueError, TypeError) as error:
        from flowguard.map.common import MapError
        raise MapError('historical observations could not be read; run tests to rebuild them') from error


def previous_pytest(cfg):
    """Read only the repo slot. A damaged partial report has no bearing on the ledger check."""
    from ..structure.store import MapCacheError
    path = cfg.cache / 'task.sqlite'
    with task_reader(path) as con:
        if con is None:
            return None
        try:
            run = _stored_run(con, REPO)
            if run is not None and (not isinstance(run, dict) or 'stamp' not in run or 'run' not in run):
                raise ValueError('invalid repository report')
            return run
        except (ValueError, TypeError) as error:
            raise MapCacheError(path, 'repository report could not be read', error) from error


def handler_reach(cfg):
    """The most recent complete observation survives partial runs and ordinary report replacement."""
    from ..structure.store import MapCacheError
    path = cfg.cache / 'task.sqlite'
    with task_reader(path) as con:
        if con is None:
            return None
        row = con.execute("SELECT v FROM meta WHERE k='python_handler_reach'").fetchone()
        if not row:
            return None
        try:
            evidence = json.loads(row[0])
            if not isinstance(evidence, dict) or not isinstance(evidence.get('sites'), list):
                raise ValueError('invalid handler observation')
            return evidence
        except (TypeError, ValueError) as error:
            raise MapCacheError(path, 'handler observation could not be read', error) from error


def _retired_collection(receipt):
    # A 7.x partial recheck could keep results from a probe even when it last wrote deep=False.
    return 'deep' in (receipt or {})


def reusable_items(cfg):
    """Read names and their collection together before deferring any intent checks."""
    with task_reader(cfg.cache / 'task.sqlite') as con:
        if con is None:
            return set()
        con.execute('BEGIN')
        row = con.execute("SELECT v FROM meta WHERE k='intent_collection'").fetchone()
        receipt = json.loads(row[0]) if row else None
        if not isinstance(receipt, dict) or receipt.get('sentinel') != 'ok' or _retired_collection(receipt):
            return set()
        return {item for item, in con.execute('SELECT item FROM result')}


def read(cfg: Config, *, test_inputs=False):
    """One SQLite source; a latest failed attempt stays separate from the last full collection."""
    from ..structure.store import unpack
    summary = scan(cfg)
    output = dict(summary=summary, results={}, deps={}, attempt=None, collection=None, tests={}, retired_tests={},
                  test_deps={}, traces={}, test_collection={})
    if test_inputs:
        output.update(test_inputs=None, test_syntax=None)
    path = cfg.cache / 'task.sqlite'
    with task_reader(path) as con:
        if con is None:
            return output
        con.execute('BEGIN')
        names = {'attempt': 'intent_attempt', 'collection': 'intent_collection', 'deps': 'intent_dependencies',
                 'test_collection': 'ordinary_collection'}
        if test_inputs:
            names.update(test_inputs='ordinary_input_snapshot', test_syntax='ordinary_syntax_facts')
        placeholders = ','.join('?' for _ in names)
        metadata = dict(con.execute(f'SELECT k,v FROM meta WHERE k IN ({placeholders})', tuple(names.values())))
        for key, name in names.items():
            if name in metadata:
                decode = _dependency_records if key == 'deps' else unpack if key in {'test_inputs', 'test_syntax'} else json.loads
                output[key] = decode(metadata[name])
        output['test_deps'] = {file: dict(group=group, unknown=bool(unknown))
                               for file, group, unknown in con.execute('SELECT * FROM test_dependency')}
        if _retired_collection(output['collection']):
            # A pre-8.0 probe collection has a different set of items and evidence.
            # Keep the task baseline, ordinary test readings and historical report.
            output.update(collection=None, deps={})
        else:
            for nodeid, rid, verdict, payload, stamp in con.execute('SELECT item,rule,verdict,payload,stamp FROM result'):
                output['results'].setdefault(rid, {'items': {}})['items'][nodeid] = dict(json.loads(payload), stamp=stamp)
        output['tests'] = {r[0]: dict(zip(('outcome', 'kind', 'reason', 'phase', 'seconds', 'stamp'), r[1:]))
                           for r in con.execute('SELECT * FROM reading')}
        # Keep raw readings for audit, but an obsolete function/parameter from a
        # completed file collection is not a current failure. A newer partial
        # run remains visible even when its node was not in that older snapshot.
        readings = output['tests']
        def current(test):
            saved = output['test_collection'].get(test.partition('::')[0])
            return (not saved or test in saved['tests']
                    or readings[test]['stamp'] >= saved['stamp'])
        output['tests'] = {}
        for test, reading in readings.items():
            if current(test):
                output['tests'][test] = reading
            elif reading['outcome'] == 'failed':
                output['retired_tests'][test] = reading
    return output


def _write_transaction(con):
    if not con.in_transaction:
        begin_write(con)


def save_test_collection(con, files, stamp):
    """Merge only actually completed ordinary file collections into this SQLite."""
    if not files:
        return
    _write_transaction(con)
    row = con.execute("SELECT v FROM meta WHERE k='ordinary_collection'").fetchone()
    current = json.loads(row[0]) if row else {}
    current.update({file: dict(tests=sorted(tests), stamp=stamp) for file, tests in files.items()
                    if file not in current or current[file]['stamp'] <= stamp})
    put_meta(con, 'ordinary_collection', json.dumps(current, sort_keys=True))


STRUCTURE = 'brief_counts'     # 4.x saved `structure_issues` and 5.0 development builds `structure_brief`, without
                               # the counts of regions: neither is read


def save_structure(con, summary):
    """The open structure problems' count and heaviest names, the count of generated regions out of date and how many
    of them cannot be written (`health.summary`), for the session brief."""
    put_meta(con, STRUCTURE, json.dumps(summary, ensure_ascii=False))


def save_task_preview(con, summary, evidence):
    """The last certified new-task preview, independent of the last pytest or map check's brief counts."""
    payload = json.dumps([evidence, summary], ensure_ascii=False)
    if len(payload.encode('utf-8')) <= 256 * 1024:
        _write_transaction(con)
        if con.execute("SELECT v FROM meta WHERE k='build'").fetchone() == (summary['backlog_context'][3],):
            put_meta(con, 'task_backlog_preview', payload)


def _read_task_preview(raw):
    """Decode optional reuse data, leaving the ordinary preview available after a bad record."""
    try:
        evidence, summary = json.loads(raw)
        if not isinstance(evidence, str) or not isinstance(summary, dict):
            raise ValueError('expected a preview identity and summary')
        context, inventory = summary.get('backlog_context'), summary.get('backlog')
        if not isinstance(context, list) or len(context) < 4 or not isinstance(context[3], str):
            raise ValueError('missing or invalid preview context')
        if not isinstance(inventory, list) or any(
                not isinstance(item, list) or len(item) != 2 or not all(isinstance(part, str) for part in item)
                for item in inventory):
            raise ValueError('missing or invalid preview inventory')
        if (any(type(summary.get(key)) is not int for key in ('count', 'writers', 'regions', 'unwritable'))
                or any(not isinstance(summary.get(key), list) or not all(isinstance(item, str) for item in summary[key])
                       for key in ('top', 'writer_fields'))):
            raise ValueError('missing or invalid brief counts')
        return evidence, summary
    except (ValueError, TypeError) as error:
        print(f'FlowGuard cannot read task_backlog_preview map reuse data: {error}', file=sys.stderr)
        return None


def reuse_task_preview(cfg, baseline, prove, scope):
    """Keep the proved map snapshot in scope, retagging the preview for a new commit of the same tree."""
    from ..structure import store
    path = cfg.cache / 'map.sqlite'
    if not path.is_file():
        return None
    with ExitStack() as opened:
        con = opened.enter_context(_read_only(path))
        opened.enter_context(con)
        con.execute('BEGIN')
        if not store._ready(con):
            return None
        rows = dict(con.execute("SELECT k,v FROM meta WHERE k IN (?, 'build', 'task_backlog_preview')", (STRUCTURE,)))
        if 'task_backlog_preview' not in rows:
            return None
        record = _read_task_preview(rows['task_backlog_preview'])
        if record is None:
            return None
        evidence, summary = record
        context = summary['backlog_context']
        if rows.get('build') != context[3] or prove(con) != evidence:
            return None
        latest = json.loads(rows[STRUCTURE]) if STRUCTURE in rows else {}
        context[2] = baseline
        if latest.get('backlog_context') != context or latest.get('references') != summary.get('references'):
            opened.close()
            con = opened.enter_context(closing(store.connect(path)))
            with con:
                begin_write(con)
                current = dict(con.execute("SELECT k,v FROM meta WHERE k IN (?, 'build', 'task_backlog_preview')", (STRUCTURE,)))
                if current != rows:
                    return None
                version = con.execute('PRAGMA data_version').fetchone()
                save_structure(con, summary)
                save_task_preview(con, summary, evidence)
            opened.enter_context(con)
            con.execute('BEGIN')
            generation = con.execute("SELECT v FROM meta WHERE k='build'").fetchone()
            if generation != (context[3],) or con.execute('PRAGMA data_version').fetchone() != version:
                return None
        scope.enter_context(opened.pop_all())
        return summary, con


def map_generation(graph):
    """One local generation of the map and its readers, or None for a stale handle."""
    meta = dict(graph.con.execute("SELECT k,v FROM meta WHERE k IN ('format','build','reader_digest')"))
    if len(meta) != 3 or meta['build'] != str(graph.stats.get('build')):
        return None
    return [meta['format'], meta['build'], meta['reader_digest']]


def map_memo(graph, name):
    """Read one bounded, versioned derivation from the same SQLite map as its primary facts."""
    from ..structure.store import unpack
    row = graph.con.execute('SELECT v FROM meta WHERE k=?', (name,)).fetchone()
    if row:
        try:
            return unpack(row[0])
        except (ValueError, TypeError, zlib.error) as error:
            print(f'FlowGuard cannot read {name} map reuse data: {error}', file=sys.stderr)
    return None


def _save_map_memo(graph, generation, version, name, record):
    from ..structure.store import pack
    if graph.con.in_transaction:
        return
    raw = pack(record)
    if len(raw) > 4 * 1024 * 1024:
        return
    try:
        with graph.con:
            begin_write(graph.con)
            if map_generation(graph) == generation and graph.con.execute('PRAGMA data_version').fetchone()[0] == version:
                put_meta(graph.con, name, raw)
    except sqlite3.OperationalError as error:
        print(f'FlowGuard cannot save {name} map reuse data: {error}', file=sys.stderr)


@contextmanager
def sealed_job_memo(cfg):
    """Reuse only the last batch in an existing map. No map build or transaction while Node runs."""
    from ..structure import store
    from ..structure.api import MapHandle

    if cfg is None or not (path := cfg.cache / 'map.sqlite').is_file():
        yield {}
        return
    with closing(MapHandle(cfg.root, path, {})) as graph:
        if store.format_of(graph.con) != store.FORMAT:
            yield {}
            return
        version = graph.con.execute('PRAGMA data_version').fetchone()[0]
        graph.stats.update(graph.con.execute("SELECT k,v FROM meta WHERE k='build'"))
        generation = map_generation(graph)
        if not generation:
            yield {}
            return
        saved = map_memo(graph, 'sealed_jobs')
        batch = dict(saved) if isinstance(saved, dict) else {}
        yield batch
        if batch != (saved or {}):
            _save_map_memo(graph, generation, version, 'sealed_jobs', batch)


def save_static_map_findings(graph, proof, stages, historical, dependencies):
    _save_map_memo(graph, proof['generation'], proof['version'], 'static_map_findings',
                   dict(evidence=proof['key'], context=proof['context'], stages=stages,
                        historical=historical, dependencies=dependencies))


def save_ledger_handler_facts(graph, generation, version, evidence, data):
    _save_map_memo(graph, generation, version, 'ledger_handler_facts', dict(evidence=evidence, data=data))


def save_ledger_evaluation(graph, generation, version, evidence, result, rules):
    _save_map_memo(graph, generation, version, 'ledger_evaluation', dict(evidence=evidence, result=result, rules=rules))


def save_label_groups(graph, generation, version, groups):
    _save_map_memo(graph, generation, version, 'label_groups', groups)


def save_health_groups(graph, generation, version, name, groups):
    _save_map_memo(graph, generation, version, name, groups)


def _structure_summary(cfg):
    """The last summary and current map build number from the same existing cache."""
    from ..structure.store import MapCacheError

    path = cfg.cache / 'map.sqlite'
    if not path.is_file():
        return None, None
    try:
        with _read_only(path) as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
                return None, None
            rows = dict(con.execute("SELECT k,v FROM meta WHERE k IN (?, 'build')", (STRUCTURE,)))
        return json.loads(rows[STRUCTURE]) if STRUCTURE in rows else None, rows.get('build')
    except (sqlite3.DatabaseError, OSError, ValueError) as error:
        raise MapCacheError(path, 'saved structure summary could not be read', error) from error


def structure_summary(cfg):
    """The last saved structure summary, read without building the map; None when no check saved one (a summary
    an older FlowGuard saved, under another key and without the counts of regions, is none)."""
    return _structure_summary(cfg)[0]


def structure_baseline(summary):
    """The pinned commit in a saved standing inventory's context, or None with no recorded commit."""
    context = summary.get('backlog_context', ())
    return context[2] if len(context) > 2 else None


def structure_context(cfg, *, baseline, build):
    """The sources of a standing inventory besides mapped facts, and the map generation used to read those facts."""
    from sys import version as python_version
    from flowguard import __version__
    from ..map.common import sha256_bytes
    from ..structure.readers.context import context_digest
    from .sources import KNOWN, _bytes_at
    inputs = [_bytes_at(cfg, None, name) for name in (KNOWN, 'pyproject.toml')]
    # An empty path list reads the parser versions without walking the project or reading source files.
    readers = context_digest(cfg.root, ())
    return [__version__, python_version, baseline, str(build), readers, 'standing-v2',
            *(sha256_bytes(raw) if raw is not None else None for raw in inputs)]


def structure_inventory(cfg, *, baseline, build=None, with_expiry=False):
    """A reusable standing inventory, or None when one must be derived. With no build, call only when the working tree
    was found unchanged against the pinned baseline. A snapshot of edited code must not survive restoring that code;
    only use it with a just-checked map generation. Old brief summaries remain readable without an inventory.
    `with_expiry` also supplies the identities of its expired reviews."""
    data, generation = _structure_summary(cfg)
    if data is None or generation is None or 'backlog_context' not in data:
        return None
    if build is None:
        if not baseline or baseline == ':' or not data.get('backlog_clean') or data.get('backlog_reviews'):
            return None
    elif str(build) != generation:
        return None
    if data['backlog_context'] != structure_context(cfg, baseline=baseline, build=generation):
        return None
    if with_expiry:
        if data.get('backlog_reviews') and 'backlog_expired' not in data:
            return None
        return data['backlog'], data.get('backlog_expired', ())
    return data['backlog']


LAST = 'last_lines'        # the `repo` slot's key, as 5.0 kept its one last run; other slots add a suffix
REPO = 'repo'               # the slot of pytest and check
STATIC = 'static'           # a standalone check --static
PARTIAL = 'partial'         # a pytest session that did not cover the full selection
NARROW_RUNS = frozenset({STATIC, PARTIAL})
VITEST = 'vitest:'
VITEST_PARTIAL = 'vitest-partial:'


def vitest_scope(cfg, package, *, partial=False):
    """The slot of a vitest run of the package in folder `package` (the repository's top folder when None):
    `vitest:web`, `vitest-partial:web` for a partial run, `vitest:.` for a complete run of the top folder."""
    return (VITEST_PARTIAL if partial else VITEST) + cfg.rel(Path(package) if package else cfg.root)


def _vitest_full_scope(scope):
    return VITEST + scope.removeprefix(VITEST_PARTIAL) if scope.startswith(VITEST_PARTIAL) else scope


def _last_key(scope):
    return LAST if scope == REPO else f'{LAST}:{scope}'


def _stored_run(con, scope):
    row = con.execute('SELECT v FROM meta WHERE k = ?', (_last_key(scope),)).fetchone()
    return json.loads(row[0]) if row else None


def _sealed_copy_results(con):
    row = con.execute('SELECT v FROM meta WHERE k = ?', (SEALED_COPIES,)).fetchone()
    if not row:
        return {}
    try:
        saved = json.loads(row[0])
    except json.JSONDecodeError:
        return {}       # This optional cache can always be rebuilt by the same comparison.
    return saved if isinstance(saved, dict) else {}


def sealed_copy_results(cfg):
    with task_reader(cfg.cache / 'task.sqlite') as con:
        return _sealed_copy_results(con) if con is not None else {}


def _save_sealed_copy_results(con, updates):
    saved = _sealed_copy_results(con)
    for group, memo in updates.items():
        saved.pop(group, None)
        saved[group] = memo
    keys, size = [], 2
    for group in reversed(saved):
        weight = len(json.dumps({group: saved[group]}, separators=(',', ':')))
        if size + weight <= SEALED_COPY_LIMIT:
            size += weight
            keys.append(group)
    saved = {group: saved[group] for group in reversed(keys)}
    put_meta(con, SEALED_COPIES, json.dumps(saved, separators=(',', ':')))


def save_last(con, payload):
    """The last run's lines for `show --last` and the brief, in the slot `payload['scope']` names (a disposable key: the
    next run of that slot replaces it, the other slots stay): a JSON object with the run's scope, FlowGuard's full
    version, stamp, kind ('pytest', 'check', 'check --static', 'vitest'), baseline, title, seconds, every line as a
    dict of `signals.Line`, the number of ignored members, the unchanged points it compared and, for pytest, its own
    outcome (`signals.last_run`)."""
    _write_transaction(con)
    scope = payload['scope']
    pending = (_stored_run(con, PARTIAL) or {}) if scope in (REPO, PARTIAL) else {}
    started = pending.get('started')
    if scope == PARTIAL and started is not None and started > payload['stamp']:
        full = _stored_run(con, REPO)
        if full and payload['stamp'] <= full['stamp']:
            return
        payload = dict(payload, started=started, waits=pending['waits'])
    put_meta(con, _last_key(scope), json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')))
    if scope == REPO and started is not None:
        if payload['run'] == 'pytest' and started == payload['stamp']:
            con.execute('DELETE FROM meta WHERE k = ?', (_last_key(PARTIAL),))
        elif pending['stamp'] is not None and pending['stamp'] <= payload['stamp']:
            stamp_start(con, PARTIAL, started, 'pytest', pending['waits'])


def stamp_start(con, scope, stamp, run, waits):
    """Record a start before a verdict exists. A note can preserve a slot's earlier lines while the run is active.
    Pytest starts in the partial slot and keeps no partial lines already covered by a full run. Vitest also keeps
    the (path, seconds) preparation waits that passed CACHE_NOTICE for its report."""
    from flowguard import __version__
    _write_transaction(con)
    earlier = _stored_run(con, scope)
    if (scope == PARTIAL or scope.startswith(VITEST)) and earlier is not None and (earlier.get('started') or 0) > stamp:
        return
    if scope == PARTIAL and earlier is not None:
        full = _stored_run(con, REPO)
        if full and (earlier['stamp'] is None or earlier['stamp'] <= full['stamp']):
            earlier = None
    if earlier is None:
        earlier = dict(scope=scope, version=__version__, run=run, stamp=None, baseline=None, baseline_kind=None,
                       title=None, seconds=None, lines=[], ignored=0, compared=[], pytest=None)
    put_meta(con, _last_key(scope), json.dumps(dict(earlier, started=stamp, waits=[list(wait) for wait in waits]),
                                               ensure_ascii=False, sort_keys=True))


def _plan_leases(con):
    """Each unreturned lease as [repository-relative plan path, start time]."""
    row = con.execute('SELECT v FROM meta WHERE k = ?', (LEASES,)).fetchone()
    return json.loads(row[0]) if row else []


def _save_vitest_report(con, payload, started, *, legacy):
    """A partial report can clear its preparation from the package's full slot while keeping established lines."""
    scope = payload['scope']
    full_scope = _vitest_full_scope(scope)
    earlier = _stored_run(con, full_scope) or {}
    pending = earlier.get('started')
    if pending is not None:
        if scope == full_scope:
            if pending != started and not legacy:
                payload = dict(payload, started=pending, waits=earlier['waits'])
        elif pending == started:
            if earlier['stamp'] is None:
                con.execute('DELETE FROM meta WHERE k = ?', (_last_key(full_scope),))
            else:
                del earlier['started'], earlier['waits']
                save_last(con, earlier)
    if scope == full_scope and 'handler_reach' in earlier:
        saved = earlier['handler_reach']
        if 'handler_reach' not in payload or (isinstance(saved, dict) and
                isinstance(saved.get('started'), (int, float)) and saved['started'] > (started or 0)):
            payload = dict(payload, handler_reach=saved)
    save_last(con, payload)


def keep_last(cfg, payload=None, *, started=None, plan=None, release=None, release_started=None, sealed_copies=None):
    """Save a run or its start note under the task-cache write lock. `started` holds (scope, stamp, run, since), where
    `since` selects the waits this preparation records for its package. An active preparation adds one lease for
    `plan`. A preparation removes expired leases and other plans its leases leave unreferenced. A report releases
    its lease for `release` in the same transaction that saves the report. Older wrappers with no `release_started`
    return the oldest lease for their plan."""
    from flowguard.map import common
    with task_writer(cfg) as con:
        leases, returned, identified = [], None, release_started
        if release is not None:
            leases = _plan_leases(con)
            name = cfg.rel(Path(release))
            matching = [i for i, (path, _) in enumerate(leases) if path == name]
            if release_started is None:
                returned = min(matching, key=lambda i: leases[i][1], default=None)
                if len(matching) == 1:
                    identified = leases[returned][1]
            else:
                returned = next((i for i in matching if leases[i][1] == release_started), None)
        if started is not None:
            scope, stamp, run, since = started
            stamp_start(con, scope, stamp, run, [(cfg.rel(path), seconds) for path, seconds in common.LOCK_WAITS[since:]])
        elif payload is not None:
            if release is not None and payload['scope'].startswith((VITEST, VITEST_PARTIAL)):
                _save_vitest_report(con, payload, identified, legacy=release_started is None)
            else:
                save_last(con, payload)
        if sealed_copies:
            _save_sealed_copy_results(con, sealed_copies)
        if returned is not None:
            del leases[returned]
            put_meta(con, LEASES, json.dumps(leases, ensure_ascii=False))
        if plan is not None:
            plan = Path(plan)
            cutoff = time.time() - LEASE_SECONDS
            leases = [lease for lease in _plan_leases(con) if lease[1] >= cutoff]
            if started is not None:
                leases.append([cfg.rel(plan), stamp])
            put_meta(con, LEASES, json.dumps(leases, ensure_ascii=False))
            in_use = {path for path, _ in leases}
            for old in plan.parent.glob('plan-*.json'):
                if old != plan and cfg.rel(old) not in in_use:
                    old.unlink(missing_ok=True)


def start_waits(cfg, scope, *, started=None):
    """The waits for the map cache's write lock that the start note of slot `scope` keeps (`stamp_start`): its run's
    preparation's, as (path, seconds) pairs, read without building the map. () when the slot holds no start note (a
    record of a finished run has no waits): a report whose package names another slot than its preparation's (a
    config whose `root` is another folder) finds none of its own there. A report with its preparation's stamp
    can use only the waits of that same start."""
    with task_reader(cfg.cache / 'task.sqlite') as con:
        note = (_stored_run(con, scope) or {}) if con is not None else {}
    return tuple(tuple(wait) for wait in note.get('waits', ())) if started is None or started == note.get('started') else ()


def _package_present(cfg, scope):
    """Does the folder of a vitest slot still hold a vitest (or vite) config? A slot whose package is gone is not read; the
    repository's top folder (`vitest:.`) is always there."""
    from .vitest import CONFIGS
    folder = scope.partition(':')[2]
    return folder == '.' or any((cfg.root / folder / name).is_file() for name in CONFIGS)


def vitest_observations(cfg):
    """Only complete package slots can carry handler evidence. Ignore unrelated (including partial) reports."""
    path = cfg.cache / 'task.sqlite'
    with task_reader(path) as con:
        if con is None:
            return {}
        prefix = _last_key(VITEST)
        rows = con.execute("SELECT substr(k, ?), v FROM meta WHERE substr(k, 1, ?) = ? AND instr(v, 'handler_reach')",
                           (len(LAST) + 2, len(prefix), prefix))
        try:
            return {scope: run['handler_reach'] for scope, raw in rows
                    if _package_present(cfg, scope) and isinstance(run := json.loads(raw), dict) and 'handler_reach' in run}
        except (TypeError, ValueError) as error:
            raise MapError(f'cannot read Vitest handler observation: {error}') from error


def read_runs(cfg):
    """Every slot's last run as `save_last` (or `stamp_start`) stored it, with its `scope`, newest first (by its stamp or
    a later start), read without building the map: `repo` (full pytest, check), `static` (standalone check --static)
    and `partial` (pytest with a narrower selection) when newer than the completed repo run. `vitest:FOLDER`
    and `vitest-partial:FOLDER` are kept for packages with a config, with a partial shown only when newer than its full run.
    [] when no run stored any."""
    path = cfg.cache / 'task.sqlite'
    with task_reader(path) as con:
        if con is None:
            return []
        rows = con.execute('SELECT k, v FROM meta WHERE k = ? OR substr(k, 1, ?) = ?',
                           (LAST, len(LAST) + 1, LAST + ':')).fetchall()
    runs = []
    for key, value in rows:
        payload = json.loads(value)
        scope = key[len(LAST) + 1:] if key != LAST else REPO
        if scope.startswith((VITEST, VITEST_PARTIAL)) and not _package_present(cfg, scope):
            continue
        runs.append(dict(payload, scope=scope))
    def recency(run):
        return max(run['stamp'] or 0, run.get('started') or 0)
    stamps = {run['scope']: run['stamp'] for run in runs}

    def visible(run):
        scope = run['scope']
        if scope in NARROW_RUNS:
            full = REPO
        elif scope.startswith(VITEST_PARTIAL):
            full = _vitest_full_scope(scope)
        else:
            return True
        return stamps.get(full) is None or recency(run) > stamps[full]

    return sorted(filter(visible, runs), key=recency, reverse=True)


def saved_line_locations(cfg, runs):
    """The last mapped definition of the functions whose saved lines supplied no positions."""
    from ..structure.store import MapCacheError
    functions = {line['function'] for run in runs for line in run.get('lines', ())
                 if line['function'] and not line['places']}
    if not functions:
        return {}
    path = cfg.cache / 'map.sqlite'
    locations = {}
    try:
        if not path.is_file():
            return locations
        with _read_only(path) as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='node'").fetchone():
                return locations
            for function in sorted(functions):
                row = con.execute('SELECT file, line, qual FROM node WHERE id = ?', (function,)).fetchone()
                if row and row[0] and row[1]:
                    locations[function] = f'{row[0]}:{row[1]} {row[2]}'
    except (sqlite3.DatabaseError, OSError) as error:
        raise MapCacheError(path, 'saved report locations could not be read', error) from error
    return locations


def read_last(cfg, scope=REPO):
    """The last run of one slot (`read_runs`), None when that slot holds none."""
    return next((run for run in read_runs(cfg) if run['scope'] == scope), None)


_PYTEST_STATUSES = ('passed', 'failed', 'skipped', 'xfailed', 'xpassed', 'rerun')


def _pytest_execution(execution):
    if not isinstance(execution, dict) or not isinstance(phases := execution.get('phases'), dict):
        return False
    subtests = execution.get('subtests', ())
    own_errors = execution.get('flowguard_errors', ())
    own_subtests = execution.get('flowguard_subtest_errors', ())
    return (isinstance(subtests, (list, tuple)) and all(status in _PYTEST_STATUSES for status in subtests)
            and isinstance(own_errors, (list, tuple))
            and all(isinstance(phase, str) and phases.get(phase) == 'failed' for phase in own_errors)
            and isinstance(own_subtests, (list, tuple))
            and all(type(index) is int and 0 <= index < len(subtests) and subtests[index] == 'failed' for index in own_subtests)
            and all(phase in ('setup', 'call', 'teardown') and status in _PYTEST_STATUSES for phase, status in phases.items()))


def _pytest_test_entry(entry):
    if not isinstance(entry, dict) or 'selected' not in entry:
        return False
    selected = entry['selected']
    if selected is not None and type(selected) is not bool:
        return False
    if 'selected_count' in entry or 'reported_count' in entry:
        count, reported = entry.get('selected_count'), entry.get('reported_count')
        if selected is not True or type(count) is not int or count < 2 or type(reported) is not int or reported < 0:
            return False
    if 'executions' not in entry:
        return _pytest_execution(entry)
    executions = entry['executions']
    return (not {'phases', 'subtests', 'flowguard_errors', 'flowguard_subtest_errors'} & entry.keys()
            and isinstance(executions, list) and len(executions) > 1
            and all(_pytest_execution(execution) for execution in executions))


def saved_pytest_tests(run):
    """Read ordinary test evidence for a finished pytest verdict, if the writer recorded it."""
    if run['run'] != 'pytest' or run['stamp'] is None:
        return None
    if 'tests' not in run:
        version = run.get('version')
        match = re.match(r'^(\d+)\.(\d+)(?:\.|$)', version) if isinstance(version, str) else None
        if match and tuple(map(int, match.groups())) > (7, 0):
            raise ValueError(f'saved pytest run by FlowGuard {version} is missing its test outcomes. Run pytest again.')
        return None
    tests = run['tests']
    if isinstance(tests, dict) and {'selection_known', 'items', 'collection_errors'} <= tests.keys():
        items, errors = tests['items'], tests['collection_errors']
        own_errors = tests.get('flowguard_collection_errors', ())
        if (type(tests['selection_known']) is bool and isinstance(errors, list)
                and all(node is None or (isinstance(node, str) and node) for node in errors)
                and isinstance(own_errors, (list, tuple)) and all(node in errors for node in own_errors)
                and isinstance(items, dict)
                and all(isinstance(node, str) and node and _pytest_test_entry(entry) for node, entry in items.items())):
            return tests
    raise ValueError('saved pytest run has invalid test outcomes. Run pytest again.')


def _dependency_records(encoded):
    """Read flat receipts or the compact array of shared values and per-rule records."""
    stored = json.loads(encoded)
    if isinstance(stored, dict):
        return stored
    groups, records = stored
    for record in records.values():
        for field in ('dependencies', 'reasons'):
            if field in record:
                value = groups[record[field]]
                # Fingerprints and reasons are strings. Each rule still has its own mutable containers.
                record[field] = value.copy()
    return records


def save_dependencies(con, records):
    _write_transaction(con)
    row = con.execute("SELECT v FROM meta WHERE k='intent_dependencies'").fetchone()
    existing = _dependency_records(row[0]) if row else {}
    existing.update(records)
    groups, indices, encoded = [], {}, {}
    for identifier, record in sorted(existing.items()):
        entry = encoded[identifier] = record.copy()
        for field in ('dependencies', 'reasons'):
            if field in record:
                value = record[field]
                key = json.dumps(value, sort_keys=True, separators=(',', ':'))
                if key not in indices:
                    indices[key] = len(groups)
                    groups.append(value)
                entry[field] = indices[key]
    put_meta(con, 'intent_dependencies', json.dumps([groups, encoded], sort_keys=True, separators=(',', ':')))


def standard_dependencies(record):
    from .deps import standard_keys
    return standard_keys(record)


def _group_identity(dependencies):
    encoded = json.dumps(sorted(dependencies.items()), separators=(',', ':'), ensure_ascii=False).encode()
    return content_digest(Path('dependency-group'), data=encoded)


def test_signature(record):
    return dict(group=_group_identity(standard_dependencies(record)), unknown='<unresolved>' in record)


def save_test_dependencies(con, records, *, inputs=None, syntax=None):
    """Store the existing file digest directly, without per-test trace ledgers."""
    from ..structure.store import pack
    _write_transaction(con)
    con.executemany('INSERT OR REPLACE INTO test_dependency VALUES(?,?,?)',
                    [(file, test_signature(record)['group'], '<unresolved>' in record)
                     for file, record in records.items()])
    if inputs is not None:
        put_meta(con, 'ordinary_input_snapshot', pack(inputs))
    if syntax is not None:
        put_meta(con, 'ordinary_syntax_facts', pack(syntax))


def save_proven(con, rule, proofs):
    """Attach old-code evidence to an already checked rule, using the existing result payload."""
    _write_transaction(con)
    from .history import current_row_signature
    rows = con.execute('SELECT item,payload FROM result WHERE rule=? ORDER BY item', (rule.id,)).fetchall()
    if not rows:
        return False
    chosen = next(((item, payload) for item, payload in rows if json.loads(payload).get('kind') == 'rules'), rows[0])
    item, encoded = chosen
    payload = json.loads(encoded)
    signatures = {current_row_signature(rule, row) for row in rule.live_rows}
    valid = {proof['signature']: proof for proof in payload.get('proven_rows', []) + list(proofs)
             if proof.get('status') == 'proven' and proof.get('signature') in signatures}
    payload['proven_rows'] = list(valid.values())
    con.execute('UPDATE result SET payload=? WHERE item=?', (json.dumps(payload, sort_keys=True), item))
    return True
