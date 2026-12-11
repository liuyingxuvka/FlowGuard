"""The first language readers share actual stored/queryable facts, not just suffixes."""
from contextlib import closing

from flowguard.structure import build
from flowguard.structure import store


def test_one_map_keeps_supported_languages_and_same_names_separate(tmp_path):
    files={
        'same.py':'def same(n): return n+1\ndef run(): return same(1)\n',
        'same.js':'function same(n){return n+1;} function run(row){row.active=true;return same(1);}\n',
        'same.ts':'export function same(n:number){return n+1;} function run(row:any){row.active=true;return same(1);}\n',
        'view.tsx':'function same(n:number){return n+1;} function Card(){return <button/>;} function run(){same(1);return <Card/>;}\n',
        'main.c':'struct Row {int active;}; int same(int n){return n+1;} int run(struct Row *row){row->active=2;return same(1);}\n',
        'main.cpp':'namespace App {struct Row {int active;}; int same(int n){return n+1;} int run(Row *row){row->active=2;return same(1);}}\n',
        'Main.cs':'namespace App; class C {int active; static int Same(int n)=>n+1; int Run(){this.active=2;return Same(1);}}\n',
        'CMakeLists.txt': 'project(Example)\n',
        'Main.csproj': '<Project />\n',
        'tsconfig.json': '{"compilerOptions": {}}\n',
    }
    for name,source in files.items():
        (tmp_path/name).write_text(source,encoding='utf-8')
    with closing(build(tmp_path,tmp_path/'map.sqlite',workers=1)) as graph:
        caps=graph.capabilities()['languages']
        assert set(caps)=={'python','javascript','typescript','tsx'}
        assert graph.capabilities()['parser_inputs'] == ['tsconfig.json']
        assert graph.capabilities()['unsupported_files'] == []
        assert {row[0] for row in graph.con.execute('SELECT path FROM file')} == {'same.py', 'same.js', 'same.ts', 'view.tsx'}
        assert all(row['files']==1 and row['errors']==0 for row in caps.values())
        assert caps['python']['native_home'] is True
        assert all(row['native_home'] is False for lang,row in caps.items() if lang!='python')
        ids={'same:same', 'javascript/same.js:same', 'typescript/same.ts:same', 'tsx/view.tsx:same'}
        assert ids <= set(graph.functions())
        calls=graph.calls()
        assert {row['resolved'] for row in calls if row['file']!='same.py' and row['text'] in ('same','Same')}==ids-{'same:same'}
        assert any(row['dst']=='same:same' and row['prov']=='resolved' for row in graph.edges('same:run'))
        component=next(row for row in calls if row.get('kind')=='jsx-element')
        assert component['text']=='Card' and component['resolved'] == 'tsx/view.tsx:Card' and not component['reason']
        for language in ('javascript', 'typescript'):
            writes=graph.assignments(language=language)
            assert any(row['field']=='active' and row['literal'] for row in writes)
            assert any(row['value']=='active' for row in graph.keys(language=language))
        for ident in ids:
            node=graph.node(ident)
            assert node['fp'] and node['line']==1 and node['column']>=1
        assert graph.query_coverage()['complete']
    with closing(build(tmp_path,tmp_path/'map.sqlite',workers=1)) as graph:
        assert graph.stats['parsed']==0 and graph.stats['changed'] is False
        assert set(graph.capabilities()['languages'])==set(caps)


def test_saved_move_and_delta_rows_of_a_retired_file_do_not_pollute_current_results(tmp_path):
    (tmp_path / 'main.py').write_text('def ready(): return True\n', encoding='utf-8')
    legacy = 'cpp/legacy.C:ready'
    with closing(build(tmp_path, workers=1)) as graph:
        # Use the same body and name to ensure the stale row would propose a move without the retirement filter.
        graph.con.execute('INSERT INTO gone SELECT ?, fp, kind, shape, ?, sig, build, ? FROM node WHERE id=?',
                          (legacy, 'legacy.C', '[]', 'main:ready'))
        graph.con.execute('INSERT INTO delta SELECT build, ?, ?, fp, NULL, sig, NULL, ? FROM node WHERE id=?',
                          (legacy, 'removed', 'legacy.C', 'main:ready'))
        assert graph.moved() == []
        assert graph.moved([legacy]) == []
        assert graph.impact()['files'] == ['main.py']
        assert graph.impact(['legacy.C'])['removed'] == []
        assert graph.impact(['main.py'])['dirty'] == ['main', 'main:ready']
        assert graph.con.execute('SELECT id FROM gone').fetchall() == [(legacy,)]


def test_refresh_uses_the_new_inventory_even_when_no_map_rows_change(tmp_path, monkeypatch):
    (tmp_path / 'app.py').write_text('def allowed(): return True\n', encoding='utf-8')
    disk_listing = store.list_files
    listed = []

    def list_once(root):
        listed.append(root)
        return disk_listing(root)

    monkeypatch.setattr(store, 'list_files', list_once)
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph._retired_paths == ()
        listed.clear()
        retired = tmp_path / 'legacy.C'
        retired.write_text('// flowguard: same LEGACY\n', encoding='utf-8')
        assert graph.refresh()['changed'] is False
        assert graph._retired_paths == ('legacy.C',)
        assert listed == [tmp_path]
        assert graph.con.execute('SELECT path FROM file ORDER BY path').fetchall() == [('app.py',)]
        retired.unlink()
        assert graph.refresh()['changed'] is False
        assert graph._retired_paths == ()
        assert listed == [tmp_path, tmp_path]


def test_build_supplies_only_requested_bytes_from_the_accepted_snapshot(tmp_path, monkeypatch):
    source = tmp_path / 'app.py'
    original = b'def before(): return False\n'
    source.write_bytes(original)
    (tmp_path / 'empty.py').write_bytes(b'')
    retired = tmp_path / 'early.C'
    retired.write_text('int old_value() { return 1; }\n', encoding='utf-8')
    requested = {'app.py': None, 'empty.py': None, 'early.C': None, 'missing.py': None}
    with closing(build(tmp_path, workers=1, _source_bytes=requested)) as graph:
        assert requested == {'app.py': original, 'empty.py': b'', 'early.C': None, 'missing.py': None}
        assert graph._retired_paths == ('early.C',)
        assert 'source_bytes' not in graph.stats and 'retired_paths' not in graph.stats

    source.write_bytes(b'def provisional(): return False\n')
    accepted = b'def accepted(): return True\n'
    parse = store._parse

    def change_after_read(*args):
        parsed = parse(*args)
        if source.read_bytes() != accepted:
            source.write_bytes(accepted)
            retired.unlink()
            (tmp_path / 'final.cpp').write_text('int new_value() { return 2; }\n', encoding='utf-8')
        return parsed

    monkeypatch.setattr(store, '_parse', change_after_read)
    with closing(build(tmp_path, workers=1, _source_bytes=requested)) as graph:
        assert requested == {'app.py': accepted, 'empty.py': b'', 'early.C': None, 'missing.py': None}
        assert graph._retired_paths == ('final.cpp',)
        assert graph.node('app:accepted') is not None
        assert graph.node('app:provisional') is None

    requested = dict.fromkeys(requested)
    with closing(build(tmp_path, workers=1, _source_bytes=requested)) as graph:
        assert graph.stats['changed'] is False
        assert requested == {'app.py': accepted, 'empty.py': b'', 'early.C': None, 'missing.py': None}
