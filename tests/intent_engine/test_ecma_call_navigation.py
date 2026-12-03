"""Named JavaScript/TypeScript call sites stay distinct from dynamic dispatch and renders."""

from contextlib import closing

from flowguard.structure import build
from tests.intent_engine.test_static_check import _commit, _flowguard


def test_own_imported_and_lexical_this_member_calls_share_exact_bindings(tmp_path):
    root = _commit(tmp_path, {
        'src/holder.ts': '''
            export const reader = {
              loadRecord(id: string) { return id; },
              save(id: string) { return this.loadRecord(id); },
              queued(id: string) { return [id].map(value => this.loadRecord(value)); },
              rebound(id: string) { return [id].map(function(value) { return this.loadRecord(value); }); },
            };
            export function local(id: string) { return reader.loadRecord(id); }
            export function shadow(reader: any) { return reader.loadRecord('x'); }
            export function mutateShadow(reader: any) { reader = {}; return reader.loadRecord('x'); }
        ''',
        'src/caller.ts': '''
            import { reader as imported } from './holder';
            export function remote(id: string) { return imported.loadRecord(id); }
        ''',
        'src/other.ts': 'const reader = getObject();\nexport function other() { return reader.loadRecord("x"); }\n',
    })
    with closing(build(root)) as graph:
        calls = graph.resolved_calls()[1]
        found = next(callers for node, callers in calls.items() if node.endswith(':loadRecord'))
        assert any(caller.endswith(':save') for caller in found), found
        assert any(':queued.' in caller for caller in found), found
        assert any(caller.endswith(':local') for caller in found), found
        assert any(caller.endswith(':remote') for caller in found), found
        assert not any('rebound' in caller or 'shadow' in caller or 'other' in caller for caller in found), found
    code, shown = _flowguard(root, 'show', 'reader.loadRecord', '--full')
    assert code == 0 and '(through this)' in shown and 'remote' in shown and 'local' in shown, shown


def test_module_classes_prove_static_and_instance_dispatch_independently(tmp_path):
    root = _commit(tmp_path, {'src/readers.ts': '''
        export class Reader {
          static loadOption() { return 'setting'; }
          loadOption() { return 'property'; }
          acceptOption() { return this.loadOption(); }
        }
        const reader = new Reader();
        export function openInstance() { return reader.loadOption(); }
        export function openStatic() { return Reader.loadOption(); }
    '''})
    with closing(build(root)) as graph:
        down = graph.resolved_calls()[0]
        start = 'typescript/src/readers.ts:'
        assert down[start + 'openStatic'] == {start + 'Reader.loadOption'}, down
        assert down[start + 'openInstance'] == down[start + 'Reader.acceptOption'], down
        assert down[start + 'openInstance'] != down[start + 'openStatic'], down


def test_mutated_members_and_class_overrides_are_not_declared_resolved(tmp_path):
    root = _commit(tmp_path, {'src/records.ts': '''
        class Base {
          lookupRecord() { return 'base'; }
          check() { return this.lookupRecord(); }
        }
        class Child extends Base {
          lookupRecord() { return 'child'; }
        }
        let movable = { lookupRecord() { return 'first'; } };
        movable = buildReplacement();
        export function afterRebind() { return movable.lookupRecord(); }
        const changed = {
          lookupRecord() { return 'first'; },
          check() { return this.lookupRecord(); },
        };
        changed.lookupRecord = replacement;
        export function afterMutation() { return changed.lookupRecord(); }
    '''})
    with closing(build(root)) as graph:
        down = graph.resolved_calls()[0]
        for caller, targets in down.items():
            if any(word in caller for word in ('check', 'afterRebind', 'afterMutation')):
                assert not any(target.endswith('.lookupRecord') or target.endswith(':lookupRecord')
                               or ':lookupRecord@' in target for target in targets), (caller, targets)


def test_exported_object_member_points_to_the_function_its_import_resolves(tmp_path):
    root = _commit(tmp_path, {
        'src/builder.ts': 'export function makeRecord(id: string) { return { id }; }\n',
        'src/public.ts': "export { makeRecord as create } from './builder';\n",
        'src/service.ts': "import { create as builder } from './public';\nexport const service = { add: builder };\n",
        'src/use.ts': "import { service } from './service';\nexport function start() { return service.add('r'); }\n",
    })
    with closing(build(root)) as graph:
        up = graph.resolved_calls()[1]
        assert any(caller.endswith(':start') for caller in up.get('typescript/src/builder.ts:makeRecord', ())), up


def test_jsx_render_relationships_are_separate_and_respect_local_names(tmp_path):
    files = {'src/Card.tsx': 'export function Card() { return null; }\n'}
    for number in range(1, 6):
        local = 'DisplayCard' if number == 5 else 'Card'
        bound = 'Card as DisplayCard' if number == 5 else 'Card'
        files[f'src/Page{number}.tsx'] = f"import {{ {bound} }} from './Card';\nexport function Page{number}() {{ return <{local}/>; }}\n"
    files['src/local.tsx'] = '''
        function Card() { return null; }
        function Dynamic() { return null; }
        const Component = flag ? Card : Dynamic;
        export function LocalPage() { return <Card/>; }
        export function DynamicPage() { return <Component/>; }
        export function MemberPage() { return <Card.Panel/>; }
    '''
    files['src/nested.tsx'] = '''
        import { Card } from './Card';
        export function NestedPage() {
          function Card() { return null; }
          return <Card/>;
        }
    '''
    root = _commit(tmp_path, files)
    with closing(build(root)) as graph:
        renders = graph.edges('tsx/src/Card.tsx:Card', direction='in', kind='renders')
        assert len(renders) == 5 and all('Page' in row['src'] for row in renders), renders
        local = graph.edges('tsx/src/local.tsx:Card', direction='in', kind='renders')
        assert len(local) == 1 and local[0]['src'].endswith(':LocalPage'), local
        nested = graph.edges('tsx/src/nested.tsx:NestedPage.Card', direction='in', kind='renders')
        assert len(nested) == 1 and nested[0]['src'].endswith(':NestedPage'), nested
        assert not graph.resolved_calls()[1].get('tsx/src/Card.tsx:Card'), graph.resolved_calls()
        assert 'tsx/src/Card.tsx:Card' not in graph.call_tree('tsx/src/Page1.tsx:Page1')
    code, shown = _flowguard(root, 'show', 'src/Card.tsx:Card', '--full')
    assert code == 0 and 'rendered by 5 components:' in shown and 'Page5' in shown, shown


def test_module_call_sites_and_production_or_test_callers_are_counted_separately(tmp_path):
    root = _commit(tmp_path, {
        'src/guard.ts': 'export function prepareCheck(value: number) { return value; }\n',
        'src/server.ts': "import { prepareCheck } from './guard';\n"
                         + ''.join(f'router.get("/{n}", prepareCheck({n}));\n' for n in range(11)),
        'src/action.ts': "import { prepareCheck } from './guard';\nexport function action() {\n  prepareCheck(1);\n  return prepareCheck(2);\n}\n",
        'tests/guard.test.ts': "import { prepareCheck } from '../src/guard';\nfunction checks() { return prepareCheck(3); }\n",
    })
    code, shown = _flowguard(root, 'show', 'prepareCheck', '--full')
    assert code == 0 and '2 functions (1 in production, 1 in tests)' in shown, shown
    assert 'module code of src/server.ts (11 calls, lines 2-12)' in shown, shown
    assert 'calls at :3, :4' in shown and 'tests/guard.test.ts' in shown, shown


def test_name_only_queries_are_package_local_ordered_and_never_resolved_edges(tmp_path):
    root = _commit(tmp_path, {
        'package.json': '{"name":"navigation-fixture"}\n',
        'src/first.ts': 'export function fetchRecords() { return []; }\n',
        'src/second.ts': 'export function fetchRecords() { return []; }\n',
        'src/dynamic.ts': '''
            export function first(reader: any) { return reader.facts.fetchRecords(); }
            export function second(reader: any) { return getReader(reader).facts.fetchRecords(); }
            export function find(rows: string[]) { return rows[0]; }
            export function builtin(rows: string[]) { return rows.find(Boolean); }
        ''',
        'tests/dynamic.test.ts': 'function check(r: any) { return r.fetchRecords(); }\n',
        'other/package.json': '{"name":"outside-fixture"}\n',
        'other/probe.ts': 'export function outside(r: any) { return r.fetchRecords(); }\n',
    })
    with closing(build(root)) as graph:
        up = graph.resolved_calls()[1]
        assert all(not up.get(f'typescript/src/{name}.ts:fetchRecords') for name in ('first', 'second')), up
    code, shown = _flowguard(root, 'show', 'src/first.ts:fetchRecords', '--full')
    assert code == 0 and '3 calls match by name only (receiver not resolved; 2 functions of this package' in shown, shown
    assert 'getReader(reader).facts.fetchRecords' in shown and 'outside' not in shown, shown
    assert shown.index('src/dynamic.ts:1') < shown.index('src/dynamic.ts:2') < shown.index('tests/dynamic.test.ts:1'), shown
    _, builtin = _flowguard(root, 'show', 'find', '--full')
    assert 'calls match by name only (receiver not resolved)' not in builtin, builtin
