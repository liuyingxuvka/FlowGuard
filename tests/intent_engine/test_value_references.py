"""Source-bound value references stay out of call and change graphs."""

from contextlib import closing

from flowguard.structure import build
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


def test_python_module_holder_and_lexical_value_references(tmp_path):
    root = _commit(tmp_path, {
        'app.py': '''
            # Dispatch choices.
            from providers import imported
            def load():
                return None

            def calibrate():
                return None

            RULES = {'load': load, 'calibrate': calibrate, 'remote': imported}


            def availability(name):
                return RULES[name]()

            def dynamic(name):
                return globals()['lo' + name]()

            def shadow(load):
                return load

            def local():
                result = [load]
                load = None
                return result
        ''',
        'providers/__init__.py': 'from .core import imported\n',
        'providers/core.py': 'def imported():\n    return None\n',
    })
    for name in ('load', 'calibrate', 'imported'):
        code, shown = _flowguard(root, 'show', name)
        assert code == 0
        assert 'called by no function through a call the map resolved' in shown
        assert ('referenced as a value (no call resolved): RULES (app.py:9), '
                'read by availability (app.py:12)') in shown, shown
    with closing(build(root)) as graph:
        assert graph.references('app:load') == graph.edges('app:load', direction='in', kind='refers')
        assert len(graph.references('app:load')) == 1
        assert graph.references('app:load')[0]['src'] == 'app:RULES'


def test_python_value_positions_do_not_duplicate_calls(tmp_path):
    root = _commit(tmp_path, {'app.py': '''
        from threading import Thread

        def on_a(): pass
        def on_b(): pass
        def on_c(): pass
        def dynamic_only(): pass
        def refresh(): pass
        def called(): pass

        def dispatch():
            table = {'a': on_a, on_c: None}
            [on_b]
            yield (on_c,)
            return {on_c}

        def ordinary():
            return called()

        def uses_any(value):
            return value.on_a

        def dynamic():
            return globals()['dynamic_' + 'only']

        class Signal:
            def connect(self, slot): pass

        class Window:
            def __init__(self):
                self.clicked = Signal()
                self.clicked.connect(self.on_save)
                Thread(target=refresh)

            def on_save(self): pass

            def bind(self):
                return self.on_save

            def comprehension(self, candidates):
                [(self.on_save,) for self in candidates]
                return self.on_save

            def first_iterable(self):
                return [fn for self in ((self.on_save,),) for fn in self]

            def field_target(self, candidates):
                return [(self.on_save,) for self.slot in candidates]

            def lambda_reference(self):
                return lambda self=(self.on_save,): (
                    self.on_save,)
    '''})
    with closing(build(root)) as graph:
        for name, count in (('on_a', 1), ('on_b', 1), ('on_c', 2)):
            assert [r['src'] for r in graph.references(f'app:{name}')] == ['app:dispatch'] * count
        assert graph.references('app:dynamic_only') == []
        assert graph.references('app:refresh') == []
        assert graph.references('app:called') == []
        references = graph.references('app:Window.on_save')
        assert [r['src'] for r in references] == [
            'app:Window.bind', 'app:Window.comprehension', 'app:Window.first_iterable',
            'app:Window.field_target', 'app:Window.lambda_reference',
        ]
        source_lines = (root / 'app.py').read_text(encoding='utf-8').splitlines()
        assert [source_lines[ref['line'] - 1].strip() for ref in references] == [
            'return self.on_save', 'return self.on_save',
            'return [fn for self in ((self.on_save,),) for fn in self]',
            'return [(self.on_save,) for self.slot in candidates]', 'return lambda self=(self.on_save,): (',
        ]
        callers = graph.resolved_calls()[1]
        assert callers['app:refresh'] == callers['app:Window.on_save'] == {'app:Window.__init__'}
        assert callers['app:called'] == {'app:ordinary'}
        assert 'app:on_a' not in callers
    _, shown = _flowguard(root, 'show', 'on_c')
    assert 'referenced as a value by: dispatch (app.py:' in shown


def test_python_enclosing_value_scope_preserves_legacy_calls(tmp_path):
    root = _commit(tmp_path, {'app.py': '''
        class Result:
            def values(self):
                return [1]

        class Owner:
            def make(self) -> Result:
                return Result()

            def first_iterable(self):
                return [self for self in self.make().values()]

            def lambda_default(self):
                return lambda self=self.make().values(): self

            def attribute_target(self):
                return [self.make().values() for self.slot in (1,)]
    '''})
    sites = [
        ('app:Owner.attribute_target', 'app.py', 16, False),
        ('app:Owner.first_iterable', 'app.py', 10, False),
        ('app:Owner.lambda_default', 'app.py', 13, False),
    ]
    with closing(build(root)) as graph:
        facts = graph.calls()
        callees, _ = graph.resolved_calls()
        for caller, _, _, _ in sites:
            assert {row['call_spelling']: (row.get('receiver'), row.get('member'))
                    for row in facts if row['node'] == caller} == {
                'self.make': (None, None),
                'self.make.values': (['self:make()', []], 'values'),
            }
            assert callees[caller] == {'app:Owner.make'}
        assert sorted(graph.call_sites('app:Owner.make')) == sites
        assert graph.call_sites('app:Result.values') == []


def test_typescript_passed_and_held_values_keep_callers_distinct(tmp_path):
    root = _commit(tmp_path, {
        'src/sources.ts': '''
            export function loadSource() { return 'source'; }
            export function srcA() { return 'a'; }
            export function srcB() { return 'b'; }
            export function mapper(name: string) { return name; }
            export function runPreflightCommand(args: string[], hooks: unknown) { return args; }
        ''',
        'src/main.ts': '''
            // Entrypoint.
            import {loadSource, runPreflightCommand} from './sources';
            export function main(args: string[]) {
                return runPreflightCommand(args, { loadSource });
            }
        ''',
        'src/extra.ts': '''
            // Further holders.
            import {srcA, srcB, mapper, runPreflightCommand} from './sources';
            export const TABLE = { a: srcA };
            function extra(args: string[]) { return runPreflightCommand(args, { loadSource: srcB }); }
            function names(xs: string[]) { return xs.map(mapper); }
            function shadow(mapper: unknown) { return [mapper]; }
            function local() { const srcA = 1; return [srcA]; }
        ''',
    })
    for name, label in (
        ('loadSource', 'passed as a value by: main (src/main.ts:3)'),
        ('srcA', 'referenced as a value (no call resolved): TABLE (src/extra.ts:3)'),
        ('srcB', 'passed as a value by: extra (src/extra.ts:4)'),
        ('mapper', 'passed as a value by: names (src/extra.ts:5)'),
    ):
        code, shown = _flowguard(root, 'show', name)
        assert code == 0 and label in shown, shown
    _, shown = _flowguard(root, 'show', 'runPreflightCommand')
    assert 'called by 2 functions through resolved calls' in shown
    with closing(build(root)) as graph:
        for target in ('loadSource', 'srcA', 'srcB', 'mapper'):
            ident = f'typescript/src/sources.ts:{target}'
            assert len(graph.references(ident)) == 1
            assert ident not in graph.resolved_calls()[1]
    _, module = _flowguard(root, 'show', 'src/main.ts')
    assert '(1 call)' in module
    _write(root, {'src/sources.ts': 'export function renamed() {}\n'})
    with closing(build(root)) as graph:
        assert graph.references('typescript/src/sources.ts:loadSource') == []
        assert graph.references('typescript/src/sources.ts:mapper') == []
        impact = graph.impact(changed_files=['src/sources.ts'])
        assert all('typescript/src/extra.ts:names' not in readers
                   for readers in impact['removed_readers'].values())


def test_reference_sites_are_capped_and_tests_are_counted_separately(tmp_path):
    root = _commit(tmp_path, {
        'owner.py': 'def handler(): pass\n' + '\n'.join(f'def use{n}(): return handler' for n in range(7)),
        'tests/test_handler.py': 'from owner import handler\ndef test_reference():\n    return handler\n',
    })
    _, shown = _flowguard(root, 'show', 'handler')
    assert '(+3 more; python -m flowguard show owner:handler --full lists them all)' in shown
    assert '7 in production, 1 in tests' in shown
    assert shown.count('(owner.py:') == 5
    _, full = _flowguard(root, 'show', 'handler', '--full')
    assert all(f'use{n} (owner.py:{n + 2})' in full for n in range(7)), full
    assert 'test_reference (tests/test_handler.py:2) at :3' in full
