"""The first language readers share actual stored/queryable facts, not just suffixes."""
from contextlib import closing

from flowguard.structure import build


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
