"""A change to a local import must update all of its users, including previously failed lookups."""
from collections import Counter
from contextlib import closing
import json

from flowguard.structure import build, store
from tests._pure_helpers import write


def _snapshot(graph):
    # Preserve duplicate edges and the binding of an imported name even when it is never called.
    return (
        Counter(graph.con.execute("SELECT * FROM edge")),
        Counter(graph.con.execute("SELECT * FROM import_declaration")),
        {path: store.unpack(data) for path, data in graph.con.execute("SELECT path,data FROM file")},
        {(path, kind): store.unpack(data) for path, kind, data in graph.con.execute("SELECT path,kind,data FROM part")},
    )


def _compare(root, expected, linked=None):
    with closing(build(root, root.parent / 'incremental/map.sqlite', workers=1)) as graph, \
            closing(build(root, root.parent / 'complete/map.sqlite', force=True, workers=1)) as fresh:
        assert _snapshot(graph) == _snapshot(fresh)
        if linked is not None:
            assert graph.stats['linked'] == linked
        [call] = [row for row in graph.calls() if row['file'] == 'main.ts']
        assert call['resolved'] == expected
        return [row['dst'] for row in graph.edges('typescript/main.ts') if row['kind'].startswith('imports-')]


def test_add_delete_restore_and_ambiguity_revisit_only_relevant_local_imports(tmp_path):
    root = tmp_path / 'shop'
    write(root, 'main.ts', 'import {fee} from "./code"; export function sale(){ return fee() }')
    write(root, 'other.js', 'import external from "outside"; export const other = 1;')
    write(root, 'display.ts', 'export const title = "Invoice";')
    missing = _compare(root, None, 3)
    assert len(missing) == 1 and missing[0].startswith('missing:')
    write(root, 'unrelated.ts', 'export const tax = 4;')
    _compare(root, None, 1)
    (root / 'unrelated.ts').unlink()
    _compare(root, None, 0)
    write(root, 'code/index.ts', 'export function fee(){return 2}')
    _compare(root, 'typescript/code/index.ts:fee', 2)
    write(root, 'code.js', 'export function fee(){return 3}')
    [ambiguous] = _compare(root, None, 2)
    assert ambiguous.startswith('unknown-import:')
    (root / 'code/index.ts').unlink()
    _compare(root, 'javascript/code.js:fee', 1)
    (root / 'code.js').unlink()
    assert _compare(root, None, 1) == missing


def test_reexports_keep_failed_and_unused_imports_in_the_invalidation_set(tmp_path):
    root = tmp_path / 'shop'
    write(root, 'main.ts', 'import {fee} from "./public"; export function sale(){ return fee() }')
    write(root, 'unused.ts', 'import {fee} from "./public";')
    write(root, 'public.ts', 'export {fee} from "./middle";')
    write(root, 'middle.ts', 'export * from "./public"; export * from "./rates";')
    write(root, 'rates.ts', 'export const tax = 2;')
    write(root, 'other.ts', 'export const title = "Invoice";')
    _compare(root, None)
    write(root, 'rates.ts', 'export function fee(){return 3}')
    _compare(root, 'typescript/rates.ts:fee', 5)
    write(root, 'rates.ts', 'export function fee(){return 4}')
    _compare(root, 'typescript/rates.ts:fee', 1)
    write(root, 'rates.ts', 'export const tax = 2;')
    _compare(root, None, 5)
    _compare(root, None, 0)


def test_alias_targets_share_one_config_and_js_specifiers_also_read_ts(tmp_path):
    root = tmp_path / 'shop'
    write(root, 'tsconfig.json', json.dumps({'compilerOptions': {
        'paths': {'@shop/*': ['shared/*', 'other/*', 'shared/*']}}}))
    write(root, 'main.ts', 'import {fee} from "@shop/price.js";export function sale(){return fee()}')
    write(root, 'idle.ts', 'import {tax} from "@shop/tax.js";')
    write(root, 'cents.js', 'export const cents = 100;')
    _compare(root, None)
    write(root, 'other/price.ts', 'export function fee(){return 2}')
    _compare(root, 'typescript/other/price.ts:fee', 2)
    write(root, 'shared/price.js', 'export function fee(){return 3}')
    _compare(root, None, 2)
    (root / 'other/price.ts').unlink()
    _compare(root, 'javascript/shared/price.js:fee', 1)
    write(root, 'tsconfig.json', '{"compilerOptions":{"paths":{"@shop/*":["other/*"]}}}')
    _compare(root, None)


def test_root_candidates_relink_by_the_same_spelling_used_for_resolution(tmp_path):
    root = tmp_path / 'shop'
    write(root, 'main.ts', 'import {fee} from "."; export function sale(){ return fee() }')
    write(root, 'idle.ts', 'export const tax = 1;')
    _compare(root, None, 2)
    write(root, '..ts', 'export function fee(){return 2}')
    _compare(root, 'typescript/..ts:fee', 2)
    (root / '..ts').unlink()
    write(root, 'index.ts', 'export function fee(){return 3}')
    _compare(root, 'typescript/index.ts:fee', 2)


def test_lookup_index_upgrades_without_discarding_unchanged_files(tmp_path):
    root, db = tmp_path / 'shop', tmp_path / 'map.sqlite'
    write(root, 'main.ts', 'import {fee} from "./code"; export function sale(){ return fee() }')
    with closing(build(root, db, workers=1)) as graph:
        epoch = graph.stats['build']
        [edge] = [row for row in graph.edges('typescript/main.ts') if row['kind'] == 'imports-import']
        node = graph.node(edge['dst'])
        assert node is not None and node['kind'] == 'missing'
        with graph.con:
            graph.con.execute('DROP INDEX part_path')
    with closing(build(root, db, workers=1)) as graph:
        assert graph.stats['build'] == epoch and graph.stats['linked'] == graph.stats['parsed'] == 0
        plan = graph.con.execute('EXPLAIN QUERY PLAN DELETE FROM part WHERE path=?', ('main.ts',)).fetchall()
        assert any('SEARCH' in row[-1] and 'part_path' in row[-1] for row in plan)
    write(root, 'code.ts', 'export function fee(){return 2}')
    with closing(build(root, db, workers=1)) as graph:
        assert graph.node(edge['dst']) is None


def test_python_only_maps_do_not_allocate_the_foreign_lookup_index(tmp_path):
    root, db = tmp_path / 'shop', tmp_path / 'map.sqlite'
    write(root, 'fees.py', 'RATE = 2\n')
    with closing(build(root, db, workers=1)) as graph:
        assert not graph.con.execute("SELECT 1 FROM sqlite_master WHERE name='part_path'").fetchone()
    write(root, 'main.ts', 'import {fee} from "./code";')
    with closing(build(root, db, workers=1)) as graph:
        assert graph.con.execute("SELECT 1 FROM sqlite_master WHERE name='part_path'").fetchone()


def test_outside_alias_targets_stay_unknown_and_out_of_the_local_index(tmp_path):
    root = tmp_path / 'shop'
    write(root, 'src/tsconfig.json', json.dumps({'compilerOptions': {'paths': {
        'external': ['/elsewhere/pkg'], 'drive': ['D:/elsewhere/pkg'], 'network': [r'\\host\share\pkg'],
        'above': ['../../elsewhere/pkg']}}}))
    write(root, 'src/main.ts', 'import "external"; import "drive"; import "network"; import "above";')
    with closing(build(root, tmp_path / 'map.sqlite', workers=1)) as graph:
        edges = graph.edges('typescript/src/main.ts')
        assert len(edges) == 4 and all(row['dst'].startswith('unknown-import:') for row in edges)
        assert not graph.nodes(kind='missing')
        assert not graph.con.execute("SELECT 1 FROM part WHERE kind GLOB 'missing:*'").fetchone()
