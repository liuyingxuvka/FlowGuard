"""A post-edit map may reuse a stage only if the fresh report would be identical."""
from contextlib import closing, contextmanager
import json

import pytest

from flowguard.intent import anchors, cache, health, owners, signals
from flowguard.intent.config import load_config
from flowguard.structure import build

from tests.intent_engine.test_owner_copies import _git, _project


def _sample(root):
    files = {
        'data.py': '# flowguard: writers Item.locked lock\nclass Item:\n    value: int\n    locked: bool\n'
                   '\ndef lock(item: Item):\n    item.locked = True\n',
        'bridge.py': 'from data import Item\n',
        'other.py': 'class Item:\n    locked: bool\n',
        'outsider.py': 'from bridge import Item\n\ndef edit(item: Item):\n    item.locked = False\n',
        'noise.py': 'def rounded(n):\n    return n + 1\n',
        'fees.py': 'isolated = 1\n',
        'tags.py': 'from typing import Literal\nTag = Literal["one", "two"]\n',
        'other_tags.py': 'from typing import Literal\nTag = Literal["two", "three"]\n',
    }
    for i in range(5):
        files[f'write{i}.py'] = f'from data import Item\n\ndef put(item: Item):\n    item.value = {i}\n'
    _project(root, files)
    return files


def _report(found):
    lines, _ = signals.deliver(found.issues, touched_functions=found.touched_functions,
                               touched_files=found.touched_files, known=found.known, rules=found.rules,
                               ran=found.ran, extra=found.lines, copy_entry_coverage=found.copy_entry_coverage)
    return json.dumps([signals.line_data(line, include_family=True) for line in lines],
                      sort_keys=True, ensure_ascii=False).encode()


@contextmanager
def _probe(root, monkeypatch):
    calls = []
    with monkeypatch.context() as patch:
        def watch(module, name):
            original = getattr(module, name)

            def record(*args, **kw):
                calls.append(name)
                return original(*args, **kw)

            patch.setattr(module, name, record)

        for method in ['owner_writes', 'field_impact', 'declarations_differ']:
            watch(owners, method)
        watch(health, 'writers')
        base = _git(root, 'rev-parse', 'HEAD').strip()

        def check(*, reviewing='', baseline=base):
            cfg = load_config(root)
            calls.clear()
            with closing(build(root, workers=1)) as graph:
                found = owners.static_findings(cfg, graph, anchors.collect(graph), baseline, reviewing=reviewing)
                stages = set(calls)
                assert len(stages) == len(calls)
                saved = cache.map_memo(graph, 'static_map_findings')
                assert saved and set(saved['stages']) == {
                    'columns', 'copies', 'declarations', 'delete rules', 'deletes', 'field impact', 'labels',
                    'literals', 'loosened', 'owner pairs', 'owner writes', 'uncreated', 'values', 'writers',
                }
            # Use an independent map with the same edit sequence so that its
            # generation number in the standing inventory is comparable too.
            with closing(build(root, workers=1, store_path=root.parent / 'oracle.sqlite')) as graph:
                calls.clear()
                fresh = owners.static_findings(cfg, graph, anchors.collect(graph), baseline, memo=False, reviewing=reviewing)
                assert sorted(calls) == ['declarations_differ', 'field_impact', 'owner_writes', 'writers']
                assert fresh == found
                assert _report(found) == _report(fresh)
            return {issue.name for issue in found.issues}, stages
        yield check


def test_independent_edits_keep_proved_stage_results(tmp_path, monkeypatch):
    root = tmp_path / 'fixture'
    root.mkdir()
    f = _sample(root)
    with _probe(root, monkeypatch) as check:
        names, calls = check()
        assert {'writer:Item.locked', 'writers:Item.value', 'declarations:Tag'} <= names
        assert len(calls) == 4
        assert check() == (names, set())
        for path in ['fees.py', 'noise.py']:
            (root / path).write_text(f[path].replace('1', '2'))
            assert check() == (names, set())
        (root / 'write0.py').write_text('\n' + f['write0.py'])
        _, calls = check()
        assert 'writers' in calls and 'declarations_differ' not in calls
        (root / 'other_tags.py').write_text(f['tags.py'])
        names, calls = check()
        assert 'declarations:Tag' not in names and 'declarations_differ' in calls
        assert 'writers' not in calls and 'owner_writes' not in calls
        (root / 'bridge.py').write_text('from other import Item\n')
        assert 'writer:Item.locked' not in check()[0]
        (root / 'write5.py').write_text(f['write0.py'])
        check()
        (root / 'write5.py').unlink()
        check()
        for path, text in f.items():
            (root / path).write_text(text)
        assert 'writer:Item.locked' in check()[0]
        check(reviewing='declarations:Tag')
        check()


def test_aliases_follow_a_reexport_even_when_the_bridge_declares_no_values(tmp_path, monkeypatch):
    root = tmp_path / 'fixture'
    root.mkdir()
    files = {
        'a.ts': "export const SET = ['red', 'tan'] as const;\n",
        'b.ts': "export const SET = ['blue', 'tan'] as const;\n",
        'bridge.ts': "import { SET } from './a'; export { SET };\n",
        'local.ts': "import { SET } from './bridge'; export type Tag = (typeof SET)[number];\n",
        'other.ts': "export type Tag = 'red' | 'tan';\n",
    }
    _project(root, files)
    with _probe(root, monkeypatch) as check:
        assert 'declarations:Tag' not in check()[0]
        (root / 'bridge.ts').write_text(files['bridge.ts'].replace('./a', './b'))
        assert 'declarations:Tag' in check()[0]
        (root / 'bridge.ts').write_text(files['bridge.ts'])
        assert 'declarations:Tag' not in check()[0]


def test_revealing_a_removed_writer_without_editing_any_bytes_changes_the_baseline(tmp_path, monkeypatch):
    root = tmp_path / 'fixture'
    root.mkdir()
    f = _sample(root)
    _git(root, 'update-index', '--assume-unchanged', 'write0.py')
    (root / 'write0.py').write_text(f['write0.py'].replace('item.value = 0', 'pass'))
    with _probe(root, monkeypatch) as check:
        check()
        _git(root, 'update-index', '--no-assume-unchanged', 'write0.py')
        names, calls = check()
        assert 'writers:Item.value' in names and 'writers' in calls


@pytest.mark.parametrize('replace_commit, reopen', [(False, False), (True, False), (True, True)])
def test_replacing_a_baseline_cannot_reuse_old_members_or_poison_the_original(tmp_path, replace_commit, reopen):
    root = tmp_path / 'fixture'
    root.mkdir()
    f = _sample(root)
    path = root / 'write0.py'
    edited = f['write0.py'].replace('item.value = 0', 'pass')
    path.write_text(edited + '# no field write\n')
    _git(root, 'add', 'write0.py')
    if replace_commit:
        original = _git(root, 'rev-parse', 'HEAD').strip()
        tree = _git(root, 'write-tree').strip()
        new = _git(root, '-c', 'user.name=Test', '-c', 'user.email=test.invalid',
                   'commit-tree', tree, '-m', 'alternate fixture').strip()
    else:
        original = _git(root, 'rev-parse', 'HEAD:write0.py').strip()
        new = _git(root, 'rev-parse', ':write0.py').strip()
    path.write_text(edited)
    cfg = load_config(root)

    def check(graph, label, expected):
        with closing(build(root, workers=1, store_path=tmp_path / (label + '.sqlite'))) as clean:
            fresh = owners.static_findings(cfg, clean, anchors.collect(clean), 'HEAD', memo=False)
        assert len(next(i.held_files for i in fresh.issues if i.name == 'writers:Item.value')) == expected
        for reuse in (True, False):
            assert owners.static_findings(cfg, graph, anchors.collect(graph), 'HEAD', memo=reuse) == fresh

    if reopen:
        with closing(build(root, workers=1)) as first:
            check(first, 'initial', 5)
    with closing(build(root, workers=1)) as graph:
        if reopen:
            graph.impact(since=_git(root, 'rev-parse', 'HEAD').strip())
        else:
            check(graph, 'initial', 5)
        _git(root, 'replace', original, new)
        check(graph, 'replaced', 4)
        _git(root, 'replace', '-d', original)
        check(graph, 'restored', 5)


def test_quoted_paths_retain_the_sql_statement_touched_by_the_change(tmp_path, monkeypatch):
    root = tmp_path / 'fixture'
    root.mkdir()
    table = "CREATE TABLE items (id TEXT, kind TEXT CHECK (kind IN ('A', 'B')));\n"
    _project(root, {
        'schema.prisma': 'enum Kind {\n  A\n  B\n  C\n}\nmodel Item {\n  id String @id\n  kind Kind\n  @@map("items")\n}\n',
        '列.sql': table,
    })
    (root / '列.sql').write_text(table.replace("'B'", "'F'"), encoding='utf-8')
    cfg = load_config(root)
    with _probe(root, monkeypatch) as check:
        for enabled in ('true', 'false'):
            _git(root, 'config', 'core.quotePath', enabled)
            assert 'declarations:Item.kind' in check()[0]
            with closing(build(root, workers=1)) as graph:
                assert '列.sql' in owners.Change(cfg, graph, 'HEAD').files


def test_revealing_a_wildcard_reexport_restores_the_previous_receiver_type(tmp_path, monkeypatch):
    root = tmp_path / 'fixture'
    root.mkdir()
    files = {
        'a.ts': 'export class State { queue: string[] = []; }\n',
        'b.ts': "export class State { queue: string = ''; }\n",
        'bridge.ts': "export * from './b';\n",
    }
    for i in range(4):
        files[f'w{i}.ts'] = ("import { State } from './bridge';\n"
                             f'function put{i}(from: State, value) {{ from.queue.push(value); }}\n')
    _project(root, files)
    _git(root, 'update-index', '--assume-unchanged', 'bridge.ts')
    (root / 'bridge.ts').write_text("export * from './a';\n")
    with _probe(root, monkeypatch) as check:
        check()
        _git(root, 'update-index', '--no-assume-unchanged', 'bridge.ts')
        names, calls = check()
        assert 'writers:State.queue' in names and 'writers' in calls


def test_archive_scope_cannot_stick_to_a_live_handle_or_the_next_open(tmp_path):
    root = tmp_path / 'fixture'
    root.mkdir()
    _project(root, {
        'schema.prisma': 'enum Kind {\n  A\n  B\n  C\n}\nmodel Item {\n  id String @id\n  kind Kind\n  @@map("items")\n}\n',
        'docs/t.sql': "CREATE TABLE items (id TEXT, kind TEXT CHECK (kind IN ('A', 'B')));\n",
    }, pyproject='[tool.flowguard]\n\n')
    with closing(build(root, workers=1)) as graph:
        for i, settings in enumerate(('', 'archives = []', '')):
            (root / 'pyproject.toml').write_text('[tool.flowguard]\n' + settings + '\n')
            cfg = load_config(root)
            with closing(build(root, workers=1, store_path=tmp_path / f'fresh{i}.sqlite')) as clean:
                fresh = owners.static_findings(cfg, clean, anchors.collect(clean), 'HEAD', memo=False)
                assert ('declarations:Item.kind' in {issue.name for issue in fresh.issues}) == bool(settings)
            for reuse in (True, False):
                assert owners.static_findings(cfg, graph, anchors.collect(graph), 'HEAD', memo=reuse) == fresh
            with closing(build(root, workers=1)) as reopened:
                assert owners.static_findings(cfg, reopened, anchors.collect(reopened), 'HEAD') == fresh
