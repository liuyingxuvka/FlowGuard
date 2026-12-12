"""The standing structure inventory has its own freshness and historical scope."""
from contextlib import closing
import tomllib

from flowguard.intent import anchors, cache, health, owners, sources
from flowguard.intent.config import load_config
from flowguard.structure import build, store
from tests._pure_helpers import git, write
from tests.intent_engine.test_static_check import _commit, _flowguard


DECLARATION = "from typing import Literal\nKind = Literal['open'{other}]\n"
COPY = '''\
def adjust(total, extra):
    result = total + extra
    if result < 0:
        result = -result
    if result > 10:
        return result + 1
    return result % 3
'''


def _declaration(extra=''):
    return DECLARATION.format(other=extra)


def _start(root):
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'establish the existing project')
    return load_config(root), git(root, 'rev-parse', 'HEAD').decode().strip()


def _record(cfg, baseline):
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        found = owners.static_findings(cfg, graph, anchors.collect(graph), baseline)
        with graph.con:
            cache.save_structure(graph.con, found.summary)
        return found, graph.stats['build']


def test_cached_inventory_keeps_only_historical_issues_and_refuses_a_dirty_snapshot_after_restore(tmp_path, monkeypatch):
    write(tmp_path, 'a.py', _declaration())
    write(tmp_path, 'b.py', _declaration(", 'closed'"))
    cfg, base = _start(tmp_path)
    assert cache.structure_inventory(cfg, baseline=base) is None
    with closing(build(tmp_path, roots=cfg.roots)) as graph, graph.con:
        cache.save_structure(graph.con, health.summary([], 0, 0))
    assert cache.structure_inventory(cfg, baseline=base) is None

    found, _ = _record(cfg, base)
    expected = [['declarations:Kind', 'declarations Kind']]
    assert found.summary['count'] == 0
    assert found.summary['backlog'] == expected
    def no_scan(*args, **kwargs):
        raise AssertionError('reading a valid inventory rescanned the project')
    with monkeypatch.context() as scoped:
        scoped.setattr(store, '_files', no_scan)
        assert cache.structure_inventory(cfg, baseline=base) == expected

    # An edit fixes the issue. Its inventory stays reusable for that checked map,
    # even though its working tree is different from the immutable baseline.
    write(tmp_path, 'b.py', _declaration())
    fixed, generation = _record(cfg, base)
    assert fixed.summary['backlog'] == []
    assert cache.structure_inventory(cfg, baseline=base, build=generation) == []

    # Restoring the original edit without building must not use that dirty snapshot.
    write(tmp_path, 'b.py', _declaration(", 'closed'"))
    assert cache.structure_inventory(cfg, baseline=base) is None
    restored, _ = _record(cfg, base)
    assert restored.summary['backlog'] == expected


def test_new_declarations_do_not_count_as_standing(tmp_path):
    write(tmp_path, 'a.py', _declaration())
    write(tmp_path, 'b.py', _declaration())
    cfg, base = _start(tmp_path)
    write(tmp_path, 'b.py', _declaration(", 'closed'"))
    found, generation = _record(cfg, base)
    issue, = [issue for issue in found.issues if issue.family == 'declarations']
    assert issue.fresh == frozenset({''})
    assert found.summary['backlog'] == []
    assert cache.structure_inventory(cfg, baseline=base, build=generation) == []


def _open_inventory(root):
    cfg = load_config(root)
    base = git(root, 'rev-parse', 'HEAD').decode().strip()
    found, _ = _record(cfg, base)
    return {name for name, _ in found.summary['backlog']}


def _record_declarations_review(root, finding):
    before = _open_inventory(root)
    assert finding in before and 'declarations:Mode' in before, before
    status, notice = _flowguard(root, 'new-task')
    assert status == 0, notice
    status, notice = _flowguard(root, 'known', 'add', finding, '--act', 'reviewed', '--why',
                               'The two consumers use different domain values.', '--evidence',
                               'Checked the independently declared values against their consumers.')
    assert status == 0, notice
    assert _open_inventory(root) == before - {finding}
    entries = tomllib.loads((root / '.flowguard/known.toml').read_text(encoding='utf-8'))['known']
    record, = entries.values()
    assert record['fingerprint'].startswith('structure-v2:')
    return record['sites'], before


def _mode_declarations():
    return {'a.py': _declaration().replace('Kind', 'Mode'), 'b.py': _declaration(", 'closed'").replace('Kind', 'Mode')}


def test_review_of_type_alias_declarations_tracks_the_actual_value_source(tmp_path):
    left = "import { BASE } from './base';\nexport type Kind = (typeof BASE)[number];\n"
    seed = "export const BASE = ['open', 'closed'] as const;\n"
    right = "export type Kind = 'open' | 'paused';\n"
    finding = 'declarations:Kind'
    _commit(tmp_path, {**_mode_declarations(), 'app/base.ts': seed,
                       'app/left.ts': left, 'app/right.ts': right})
    sites, opened = _record_declarations_review(tmp_path, finding)
    assert sites == ['app/base.ts:BASE', 'app/left.ts:Kind', 'app/right.ts:Kind']

    _commit(tmp_path, {'app/base.ts': '// Named separately for reuse.\n' + seed,
                       'app/right.ts': '\n' + right + "export type Other = 'p' | 'q';\n"})
    assert _open_inventory(tmp_path) == opened - {finding}
    moved = "import { DIFFERENT as BASE } from './other';\nexport type Kind = (typeof BASE)[number];\n"
    _commit(tmp_path, {'app/left.ts': moved, 'app/other.ts': "export const DIFFERENT = ['paused', 'held'] as const;\n"})
    assert _open_inventory(tmp_path) == opened
    _commit(tmp_path, {'app/left.ts': left})
    assert _open_inventory(tmp_path) == opened - {finding}
    _commit(tmp_path, {'app/base.ts': seed.replace("'closed'", "'held'")})
    assert (tmp_path / 'app/left.ts').read_text(encoding='utf-8') == left
    assert _open_inventory(tmp_path) == opened


def test_review_of_field_declarations_names_the_split_enum_and_effective_sql_check(tmp_path):
    prisma = 'enum State {\n  open\n  shut\n}\n'
    migration = 'prisma/migrations/001_initial/migration.sql'
    finding = 'declarations:Item.state'
    _commit(tmp_path, {**_mode_declarations(), 'prisma/state.prisma': prisma,
                       'prisma/item.prisma': 'model Item {\n  id Int @id\n  state State\n}\n',
                       'app/state.ts': "export type State = 'open' | 'gone';\n",
                       migration: "CREATE TABLE Item (id INT, state TEXT CHECK (state IN ('open', 'held')));\n"})
    sites, opened = _record_declarations_review(tmp_path, finding)
    assert sites == ['app/state.ts:State', 'prisma/item.prisma:Item.state', f'{migration}:Item.state',
                     'prisma/state.prisma:State']
    with closing(build(tmp_path)) as graph:
        resolve = sources.site_resolver(graph)
        for site in [*sites, 'prisma/item.prisma:Item']:
            assert not resolve(site, include_writers=False, review=True)[2], site
            pin = sources.site_pin(graph, site, review=True)
            assert pin, site
            path, _, _ = site.rpartition(':')
            module, = graph.con.execute('SELECT module FROM file WHERE path=?', (path,)).fetchone()
            assert sources.historical_site_pin(graph, 'HEAD', site, module, graph._models, review=True) == pin

    _commit(tmp_path, {'prisma/state.prisma': prisma.replace('  shut', '  shut @map("closed")')})
    assert _open_inventory(tmp_path) == opened


def test_unmarked_copies_are_counted_without_replay_and_known_edits_invalidate(tmp_path, monkeypatch):
    write(tmp_path, 'a.py', COPY)
    write(tmp_path, 'b.py', COPY.replace('result + 1', 'result + 2'))
    cfg, base = _start(tmp_path)
    def no_replay(*args, **kwargs):
        raise AssertionError('the standing inventory should use existing static copies')
    monkeypatch.setattr(owners, 'discover', no_replay)
    found, generation = _record(cfg, base)
    expected = [['copies:adjust', 'copy adjust']]
    assert found.summary['backlog'] == expected
    assert cache.structure_inventory(cfg, baseline=base) == expected
    write(tmp_path, '.flowguard/known.toml', '''\
[known.old-copy]
finding = "copies:adjust"
sites = ["a.py:adjust", "b.py:adjust"]
act = "ignore"
why = "These functions can differ because their callers have different needs."
''')
    assert cache.structure_inventory(cfg, baseline=base, build=generation) is None
    ignored, generation = _record(cfg, base)
    assert ignored.summary['count'] == 0
    assert ignored.summary['backlog'] == []
    assert cache.structure_inventory(cfg, baseline=base, build=generation) == []


def test_mixed_age_copy_group_keeps_its_historical_members_in_the_inventory(tmp_path):
    write(tmp_path, 'a.py', COPY)
    write(tmp_path, 'b.py', COPY.replace('result + 1', 'result + 2'))
    cfg, base = _start(tmp_path)
    write(tmp_path, 'c.py', COPY.replace('result + 1', 'result + 3'))
    found, _ = _record(cfg, base)
    issue, = [issue for issue in found.issues if issue.family == 'copies']
    assert issue.fresh == frozenset({'c:adjust'})
    assert found.summary['backlog'] == [['copies:adjust', 'copy adjust']]


def test_historical_writers_are_in_the_standing_inventory_and_keep_their_summary(tmp_path):
    from tests.intent_engine.test_static_check import WRITERS, _write
    _write(tmp_path, WRITERS)
    cfg, base = _start(tmp_path)
    found, generation = _record(cfg, base)
    expected = [['writers:Job.status', 'write Job.status']]
    assert found.summary['writers'] == 1
    assert found.summary['backlog'] == expected
    assert cache.structure_inventory(cfg, baseline=base, build=generation) == expected


def test_a_rebuilt_map_or_a_changed_reader_invalidates_the_cached_inventory(tmp_path, monkeypatch):
    from flowguard.structure.readers import context
    write(tmp_path, 'a.py', _declaration())
    write(tmp_path, 'b.py', _declaration(", 'closed'"))
    cfg, base = _start(tmp_path)
    _, generation = _record(cfg, base)
    with monkeypatch.context() as scoped:
        scoped.setattr(context, 'context_digest', lambda *args: 'a different set of readers')
        assert cache.structure_inventory(cfg, baseline=base, build=generation) is None
    write(tmp_path, 'b.py', _declaration())
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        assert graph.stats['build'] != generation
        assert cache.structure_inventory(cfg, baseline=base, build=graph.stats['build']) is None
