"""Frozen public-style fixture comparison. Run from the audit directory using env.sh's Python."""
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from flowguard.structure import store

ROOT = Path(__file__).resolve().parent
assert Path(store.__file__).resolve().is_relative_to(ROOT / "flowguard")
NOISE = {"idle.ts": "export const idle = 7;", "idle.js": "export const silent = 0;"}
LEAF = "export function thing() { return 1 }"
OTHER = "export const other = 1;"
A = "typescript/leaf.ts"
B = "typescript/leaf/index.ts"
C = "javascript/leaf.js"
T = "tsx/leaf.tsx"
AMB = None


def use(spelling):
    return (f'import {{ thing }} from "{spelling}";\n'
            'export function read() { return thing() }\n'
            'export const api = { thing };\n')


def config(*paths):
    return json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": list(paths)}}})


def rowset(con, query):
    def clean(cell):
        return cell.hex() if isinstance(cell, bytes) else cell
    return Counter(tuple(clean(cell) for cell in row) for row in con.execute(query))


def state(db):
    with closing(sqlite3.connect(f'{db.as_uri()}?mode=ro', uri=True)) as con:
        failed = con.execute("SELECT path,parse_error FROM file WHERE parse_error != ''").fetchall()
        assert not failed, failed
        result = {key: rowset(con, f'SELECT * FROM {key}') for key in ("edge", "key", "site", "unres", "root")}
        result["post"] = rowset(con, "SELECT node.id,tok.tok,tok.kind FROM post JOIN node USING(nid) JOIN tok USING(tid)")
        for table in ("node", "file", "part", "import_declaration"):
            fields = [row[1] for row in con.execute(f'PRAGMA table_info({table})') if row[1] not in ('nid', 'build')]
            records = Counter()
            for row in con.execute(f"SELECT {','.join(fields)} FROM {table}"):
                def norm(field, value):
                    if field == 'data' and table == 'import_declaration':
                        value = json.loads(value)
                    elif field in ('data', 'raw') and value is not None:
                        value = store.unpack(value)
                    elif isinstance(value, bytes):
                        return value.hex()
                    else:
                        return value
                    return json.dumps(value, sort_keys=True)
                records[tuple(norm(k, v) for k, v in zip(fields, row))] += 1
            result[table] = records
        result['reader'] = rowset(con, "SELECT k,v FROM meta WHERE k IN ('reader_digest','reader_parts')")
        return result


def diffs(inc, cold):
    report = {}
    for k in inc:
        if inc[k] != cold[k]:
            report[k] = {}
            for name, d in [('incremental', inc[k] - cold[k]), ('fresh', cold[k] - inc[k])]:
                rows = list(d.elements())
                if k == 'part':
                    rows = sorted(set(r[:2] for r in rows))
                elif k in ('file', 'import_declaration'):
                    rows = sorted(set(r[0] for r in rows))
                report[k][name] = rows
    return report


def relink(project, db):
    seen = []
    def observe(frame, event, arg):
        if event == 'call' and frame.f_code is store._link_file.__code__:
            seen.append(frame.f_locals['f'])
    before = sys.getprofile()
    sys.setprofile(observe)
    try:
        stats = store.build(project, db, workers=1)
    finally:
        sys.setprofile(before)
    assert len(set(seen)) == len(seen) == stats['linked']
    return seen, stats['parsed'], stats['files']


def run(name, initial, changes, *, watch='main.ts', import_kind='imports-import'):
    with TemporaryDirectory(dir=ROOT) as tmp:
        base = Path(tmp)
        project = base / 'fixture'
        db = base / 'incremental.sqlite'
        for n, (label, files, module, owner) in enumerate([('initial', {**NOISE, **initial[0]}, *initial[1:]), *changes]):
            for path, body in files.items():
                p = project / path
                if body is None:
                    p.unlink()
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(body + '\n', encoding='utf8')
            seen, parsed, total = relink(project, db)
            freshdb = base / f'fresh-{n}.sqlite'
            fresh_stats = store.build(project, freshdb, workers=1)
            assert total == fresh_stats['linked'] == fresh_stats['files']
            inc, fresh = state(db), state(freshdb)
            diff = diffs(inc, fresh)
            def edges(file, kind):
                return [(r[1], r[3]) for r in fresh['edge'].elements() if r[4] == file and r[2] == kind]
            imports = edges(watch, import_kind)
            calls = edges('main.ts', 'calls')
            if module:
                assert imports == [(module, 'resolved')], (name, label, imports)
            else:
                assert len(imports) == 1 and imports[0][1] == 'unknown', (name, label, imports)
            if owner:
                assert calls == [(owner + ':thing', 'resolved')], (name, label, calls)
            else:
                assert len(calls) == 1 and calls[0][1] == 'unknown', (name, label, calls)
            report = dict(case=name, step=label, linked=len(seen), parsed=parsed, total=total, files=seen,
                          cold_import=imports, cold_call=calls, mismatch=diff)
            if name == 'index' and label == 'add_file':
                # Corrupt a copy of exactly one edge by forcing a direct .ts win over /index.ts.
                wrong = fresh['edge'].copy()
                old, = [r for r in wrong if r[4] == 'main.ts' and r[2] == 'imports-import']
                del wrong[old]
                wrong[(old[0], A, old[2], 'resolved', old[4], old[5])] += 1
                bad = diffs({**fresh, 'edge': wrong}, fresh)
                assert list(bad) == ['edge']
                report['wrong_priority_detected'] = bad['edge']
            yield report


def cases():
    yield from run('direct', ({'main.ts': use('./leaf'),
                               'external.js': 'import x from "external"; import(getName());',
                               'extra.ts': 'import { thing as a, thing as b } from "./leaf";'}, None, None), [
        ('add', {'leaf.ts': LEAF}, A, A),
        ('body', {'leaf.ts': LEAF.replace('1', '2')}, A, A),
        ('delete', {'leaf.ts': None}, None, None),
        ('restore', {'leaf.ts': LEAF}, A, A),
        ('unrelated_add', {'another.ts': OTHER}, A, A),
        ('unrelated_delete', {'another.ts': None}, A, A),
        ('unchanged', {}, A, A)])
    yield from run('index', ({'main.ts': use('./leaf'), 'leaf/index.ts': LEAF}, B, B), [
        ('add_file', {'leaf.ts': LEAF}, AMB, None),
        ('delete_file', {'leaf.ts': None}, B, B),
        ('replace_index', {'leaf/index.ts': None, 'leaf.ts': LEAF}, A, A),
        ('revert', {'leaf/index.ts': LEAF, 'leaf.ts': None}, B, B)])
    yield from run('extension', ({'main.ts': use('./leaf.js'), 'leaf.ts': LEAF}, A, A), [
        ('exact_js', {'leaf.js': LEAF}, AMB, None),
        ('tsx_also', {'leaf.tsx': LEAF}, AMB, None),
        ('remove_ts', {'leaf.ts': None}, AMB, None),
        ('js_only', {'leaf.tsx': None}, C, C),
        ('tsx_only', {'leaf.tsx': LEAF, 'leaf.js': None}, T, T),
        ('revert', {'leaf.tsx': None, 'leaf.ts': LEAF}, A, A)])
    alias = config('one/*', 'two/*')
    one, two = 'typescript/one/leaf.ts', 'javascript/two/leaf.js'
    yield from run('alias', ({'main.ts': use('@lib/leaf'), 'tsconfig.json': alias,
                               'one/idle.ts': OTHER, 'two/idle.js': OTHER}, None, None), [
        ('add_second', {'two/leaf.js': LEAF}, two, two),
        ('add_first', {'one/leaf.ts': LEAF}, AMB, None),
        ('remove_second', {'two/leaf.js': None}, one, one),
        ('config_retarget', {'tsconfig.json': config('two/*')}, None, None),
        ('config_restore', {'tsconfig.json': alias}, one, one),
        ('add_configured_dir', {'new/place.ts': OTHER}, one, one),
        ('remove_dir', {'new/place.ts': None}, one, one)])
    reexports = {'main.ts': use('./bridge'), 'bridge.ts': 'export * from "./mid";',
                 'mid.ts': 'export { thing } from "./leaf";',
                 'ns.js': 'import * as lib from "./bridge"; export function invoke() { return lib.thing() }'}
    yield from run('chain', (reexports, None, None), [
        ('add', {'leaf.ts': LEAF}, A, A),
        ('ambiguous', {'leaf.js': LEAF}, AMB, None),
        ('delete', {'leaf.ts': None}, C, C),
        ('remove_last', {'leaf.js': None}, None, None),
        ('restore', {'leaf.ts': LEAF}, A, A)], watch='mid.ts', import_kind='imports-reexport')
    yield from run('content', ({'main.ts': use('./mid'), 'mid.ts': 'export * from "./leaf";',
                                'leaf.ts': OTHER}, A, None), [
        ('new_export', {'leaf.ts': LEAF}, A, A),
        ('revert', {'leaf.ts': OTHER}, A, None)], watch='mid.ts', import_kind='imports-reexport')
    yield from run('chain_content', ({**reexports, 'leaf.ts': OTHER}, A, None), [
        ('new_export', {'leaf.ts': LEAF}, A, A),
        ('revert', {'leaf.ts': OTHER}, A, None)], watch='mid.ts', import_kind='imports-reexport')
    yield from run('alias_export', ({'main.ts': use('./mid'),
                                    'mid.ts': 'import { thing as useIt } from "./leaf"; export { useIt as thing };',
                                    'leaf.ts': OTHER}, A, None), [
        ('new_export', {'leaf.ts': LEAF}, A, A),
        ('revert', {'leaf.ts': OTHER}, A, None)], watch='mid.ts')
    yield from run('cycle', ({'main.ts': use('./mid'), 'mid.ts': 'export * from "./bridge";',
                              'bridge.ts': 'export * from "./mid"; export * from "./leaf";'}, 'typescript/mid.ts', None), [
        ('add', {'leaf.ts': LEAF}, 'typescript/mid.ts', A),
        ('delete', {'leaf.ts': None}, 'typescript/mid.ts', None)], watch='main.ts')
    yield from run('declaration', ({'main.ts': use('./mid'), 'mid.ts': 'export * from "./leaf";',
                                    'leaf.ts': LEAF, 'unused.ts': 'import { thing } from "./mid";'}, A, A), [
        ('lose_export', {'leaf.ts': OTHER}, A, None),
        ('restore', {'leaf.ts': LEAF}, A, A)], watch='mid.ts', import_kind='imports-reexport')
    yield from run('alias_nearest', ({'main.ts': use('./sub/bridge'), 'sub/bridge.ts': 'export * from "@lib/leaf";',
                                      'tsconfig.json': config('one/*', 'one/*'),
                                      'one/leaf.ts': LEAF, 'two/leaf.js': LEAF}, one, one), [
        ('nearer', {'sub/jsconfig.json': config('../two/*')}, two, two),
        ('extends', {'sub/tsconfig.json': '{"extends": "../tsconfig.json"}'}, None, None),
        ('restore', {'sub/tsconfig.json': None, 'sub/jsconfig.json': None}, one, one)],
        watch='sub/bridge.ts', import_kind='imports-reexport')


if __name__ == '__main__':
    out = []
    for row in cases():
        print(row['case'], row['step'], f"{row['linked']}/{row['total']}", 'parsed', row['parsed'],
              'diff', sorted(row['mismatch']), flush=True)
        out.append(row)
    (ROOT / 'results.json').write_text(json.dumps(out, indent=2) + '\n')
