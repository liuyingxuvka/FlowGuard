"""Write ownership and query granularity observed through the source map."""
from contextlib import closing
from textwrap import dedent

from flowguard.intent.owners import field_lines
from flowguard.structure import build


def source(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(text).lstrip())


def test_python_mutations_resolve_typed_attributes_and_aliases(tmp_path):
    source(tmp_path, 'state.py', '''
        from collections import deque
        from typing import List

        class View:
            def update(self, label):
                pass

        class State:
            queue: List[int]
            view: View
            def __init__(self):
                self.index = {}
                self.pending = deque()
            def insert(self, key, value):
                alias = self.queue
                alias.append(value)
                self.index[key] = value
                self.index['counter'] += value
                self.pending.appendleft(value)
            def value(self, key):
                del self.index[key]
                return self.queue.pop()

        class Controller:
            state: State

        def update(c: Controller, value):
            c.state.queue.extend(value)
            c.state.view.update('next')

        def unknown(obj, value):
            obj.queue.append(value)
    ''')
    with closing(build(tmp_path, workers=1)) as graph:
        rows = graph.writes(by_name=True)
        assert {(r['model'], r['field'], r['method'], r['function'], r['how'])
                for r in rows if r['kind'] == 'inplace'} == {
            ('State', 'queue', 'append', 'State.insert', 'attribute'),
            ('State', 'index', 'item assign', 'State.insert', 'attribute'),
            ('State', 'pending', 'appendleft', 'State.insert', 'attribute'),
            ('State', 'index', 'item delete', 'State.value', 'attribute'),
            ('State', 'queue', 'pop', 'State.value', 'attribute'),
            ('State', 'queue', 'extend', 'update', 'attribute'),
            (None, 'queue', 'append', 'unknown', 'name'),
        }
        assert len([r for r in rows if r['method'] == 'item assign']) == 2
        assert {r['function'] for r in graph.field_reads('State.queue')} == {'State.insert', 'State.value'}
        assert {'State.value'} == {r['function'] for r in graph.field_reads('State.queue') if r['line'] > 16}
        assert {r['function'] for r in graph.field_reads('State.view')} == {'update'}


def test_ecma_mutations_use_class_and_container_proofs(tmp_path):
    source(tmp_path, 'state.ts', '''
        class Service { update(v) {} }
        export class State {
          queue: string[] = [];
          index = new Map();
          entries: Record<string, string> = {};
          view: Service = new Service();
          append(v) { this.queue.push(v); }
          update(k, v) { this.index.set(k, v); this.entries[k] += v; }
          remove(k) { delete this.entries[k]; }
          rename(v) { this.view.update(v); }
        }
        function inject(state: State, v) { state.queue.push(v); }
        function unknown(state, v) { state.queue.push(v); }
        function local(state: State, v) { (() => { const state = v; state.queue.push(v); })(); }
        function loop(state: State, items) { for (const state of items) { state.queue.push(1); } }
        function replaced(state: State, v) { state = v; state.queue.push(v); }
    ''')
    source(tmp_path, 'index.ts', "export { State as Queue } from './state';")
    source(tmp_path, 'cross.ts', '''
        import { Queue } from './index';
        function transfer(from: Queue, value) { from.queue.push(value); }
    ''')
    source(tmp_path, 'cart.js', '''
        class Cart {
          constructor() { this.items = []; }
          add(value) { this.items.push(value); }
        }
    ''')
    with closing(build(tmp_path, workers=1)) as graph:
        assert {(r['function'], r['model'], r['field'], r['method'], r['how'])
                for r in graph.writes(by_name=True) if r['kind'] == 'inplace'} == {
            ('State.append', 'State', 'queue', 'push', 'attribute'),
            ('State.update', 'State', 'index', 'set', 'attribute'),
            ('State.update', 'State', 'entries', 'item assign', 'attribute'),
            ('State.remove', 'State', 'entries', 'item delete', 'attribute'),
            ('inject', 'State', 'queue', 'push', 'attribute'),
            ('unknown', None, 'queue', 'push', 'name'),
            ('local', None, 'queue', 'push', 'name'),
            ('loop', None, 'queue', 'push', 'name'),
            ('replaced', None, 'queue', 'push', 'name'),
            ('transfer', 'State', 'queue', 'push', 'attribute'),
            ('Cart.add', 'Cart', 'items', 'push', 'attribute'),
        }


def test_prisma_projections_are_local_and_unreadable_arguments_are_kept(tmp_path):
    source(tmp_path, 'prisma/schema.prisma', '''
        model Detail {
          id String @id
          label String
          records Record[]
        }
        model Record {
          id String @id
          detailId String
          detail Detail @relation(fields: [detailId], references: [id])
        }
    ''')
    source(tmp_path, 'selections.ts', 'export const LABEL = { label: true } as const;')
    source(tmp_path, 'queries.ts', '''
        import { LABEL } from './selections';
        const chosen = { label: true } as const;
        const related = { detail: { select: chosen } };
        export function list(client) { return client.record.findMany({ include: related }); }
        export function edit(client, id) { return client.record.update({
            where: { id }, data: {}, include: { detail: { select: { label: true } } } }); }
        export function labels(client) {
            const where = { id: 'key' };
            const select = { label: true };
            return client.detail.findMany({ where, select });
        }
        export function keys(client) { return client.detail.findMany({ select: { id: true } }); }
        export function opaque(client, args) { return client.detail.findMany(args); }
        export function count(client, args) { return client.detail.count(args); }
        export function knownCount(client) { return client.detail.count({ where: { id: 'key' }, select: { label: true } }); }
        export function spread(client, base) { return client.detail.findMany({ ...base }); }
        export function bad(client) { const options = 3; return client.detail.findMany(options); }
        export function missing(client) { return client.detail.findMany(options); }
        export function build(client, options) { return client.detail.findMany(make(options)); }
        export async function awaited(client, options) { return client.detail.findMany(await options); }
        export function choice(client, test, a, b) { return client.detail.findMany(test ? a : b); }
        export function indexed(client, args) { return client.detail.findMany(args[0]); }
        export function choose(client, select) { return client.detail.findMany({ select }); }
        export function member(client, args) { return client.detail.findMany({ select: args.select }); }
        export function computed(client, value) { return client.detail.findMany({ select: toSelect(value) }); }
        export function imported(client) { return client.detail.findMany({ select: LABEL }); }
        export function ignored(client, name, args) {
            client.detail.findMany({ irrelevant: 1 });
            client.detail.count(3);
            client[name].findMany(args);
        }
    ''')
    with closing(build(tmp_path, workers=1)) as graph:
        rows = {r['function']: r for r in graph.queries('Detail')}
        for function, reason in {
            'opaque': 'args is a parameter', 'count': 'args is a parameter',
            'spread': 'the argument is spread from base', 'bad': 'options is not one local object literal',
            'missing': 'options is not declared in this file', 'build': 'the argument is make(options)',
            'awaited': 'the argument is await options', 'choice': 'the argument is test ? a : b',
            'indexed': 'the argument is args[0]',
        }.items():
            assert rows[function].get('unresolved') == reason
            assert rows[function]['keys'] == rows[function]['loads'] == rows[function]['counts'] == []
        assert rows['labels']['keys'] == ['id']
        assert 'ignored' not in rows
        lines = '\n'.join(field_lines(graph, 'Detail.label', []))
        assert 'list (findMany via Record.detail)' in lines
        assert 'edit (update via Record.detail)' in lines
        assert 'reads Detail.label ' in lines and 'labels (findMany)' in lines
        assert 'keys (findMany)' not in lines and 'knownCount (count)' not in lines
        for reason in ('select is a parameter', 'select is args.select',
                       'select is the result of toSelect(value)', 'select is LABEL, imported from ./selections'):
            assert 'reads Detail (fields not resolved: ' + reason + ')' in lines
