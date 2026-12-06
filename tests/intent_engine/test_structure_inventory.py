"""The standing structure inventory has its own freshness and historical scope."""
from contextlib import closing

from flowguard.intent import anchors, cache, health, owners
from flowguard.intent.config import load_config
from flowguard.structure import build, store
from tests._pure_helpers import git, write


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
