"""A failure of the named contract or an explicit refusal, never another contract's failure."""
import pytest

from tests.intent_engine import _cli_fixture as cli
from tests.intent_engine.test_last_run import _window
from tests.intent_engine.test_static_check import _commit, _flowguard, _pytest, _write
from tests.intent_engine.test_vitest_adapter import VITEST, _block, _vitest


RUNNERS = ('static', 'pytest', 'check', 'vitest')
MISSED = 'not checked in this run: '


def _run(root, runner, capsys):
    if runner == 'vitest':
        package = root / 'web' if (root / 'web/package.json').exists() else root
        code, text = _vitest(package, root.parent, '--maxWorkers=1')
        return code, _block(text)
    if runner in ('pytest', 'partial'):
        code, text = _pytest(root, *(['tests/test_calc.py'] if runner == 'partial' else []))
    else:
        code = cli.main(['check', *(['--static'] if runner == 'static' else [])], cwd=root)
        text = capsys.readouterr().out
    return code, cli.block(text)


def _expect(outcome, *, errors=(), unchecked=()):
    code, lines = outcome
    assert code == int(bool(errors)), lines
    red = [line for line in lines if line.startswith('red: ')]
    assert len(red) == len(errors), lines
    for label in errors:
        assert sum(label in line for line in red) == 1, lines
    notices = [line for line in lines if line.startswith(MISSED)]
    assert bool(notices) == bool(unchecked), lines
    for label in unchecked:
        assert label in notices[0], lines
    return lines


def test_only_the_source_of_an_unrelated_handler_changes_after_a_warm_check(tmp_path, capsys, monkeypatch):
    _window(tmp_path, days=3)
    file = 'src/app/other.py'
    source = 'def parse(x):\n    return int(x)\n'
    _commit(tmp_path, {'.flowguard/ledger.toml': '', file: source})
    batches = cli.calls(monkeypatch)
    _expect(_run(tmp_path, 'check', capsys))
    assert len(batches) == 1
    _write(tmp_path, {file: 'def parse(x):\n    try:\n        return int(x)\n    except ValueError:\n        return 0\n'})
    _expect(_run(tmp_path, 'check', capsys), errors=('other.py:4 except ValueError',))
    _write(tmp_path, {file: source})
    _expect(_run(tmp_path, 'check', capsys))
    assert len(batches) == 1  # no rerun of unrelated tests to obtain these verdicts


def _project(root, files, *, package=''):
    _commit(root, {
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
        'policy.txt': 'More than three. Store before shipping.\n',
        'tests/test_calc.py': 'def test_plain(): assert True\n',
        package + 'package.json': '{"type":"module","name":"matrix","private":true,"scripts":{"test":"vitest run"},'
                                  '"devDependencies":{"vitest":"' + VITEST + '"}}',
        package + 'tests/web.test.ts': 'import {it, expect} from "vitest"; it("plain",()=>expect(1).toBe(1));\n',
        **files,
    })
    for args in (['init'], ['ledger', 'init']):
        code, text = _flowguard(root, *args)
        assert code == 0, text
    _commit(root)
    code, text = _flowguard(root, 'new-task')
    assert code == 0, text


ACCOUNT = '''
    # flowguard: states Account.phase = open | closed
    # flowguard: writers Account.state Account.mark
    class Account:
        phase = 'open'
        state = 'new'
        def mark(self):
            self.state = 'saved'
'''
SALE = '''// flowguard: together Sale.amount Sale.reason
export class Sale {
    amount = 0;
    reason = '';
    apply(a, b) { this.amount = 2; this.reason = 'sale'; }
}
'''
OPS = '# flowguard: same OPS\nCODES = ("a", "b")\n# flowguard: same OPS\nCOPY = ("a", "b")\n'
TAX = '''const STEP = 2;
// flowguard: same TAX ref
export function tax(x: number) { return x * 2; }

// flowguard: same TAX
export function preview(x: number) { return x * STEP; }
'''


@pytest.mark.parametrize('runner', RUNNERS)
def test_cross_file_contracts_with_no_intent_module(request, tmp_path, runner, capsys):
    root = request.getfixturevalue('vitest_home') / tmp_path.name if runner == 'vitest' else tmp_path
    write = 'from account import Account\ndef save(item: Account):\n    item.phase = "closed"\n'
    _project(root, {'account.py': ACCOUNT, 'save.py': write, 'order.ts': SALE, 'ops.py': OPS, 'web.ts': TAX,
                    'tests/web.test.ts': '''import {it, expect} from "vitest";
                        import {preview} from "../web";
                        it("works", () => expect(preview(4, 0)).toBe(8));
                    '''})
    _expect(_run(root, runner, capsys))
    _write(root, {'save.py': write.replace('closed', 'bad') + '    item.state = "saved"\n',
                  'order.ts': SALE.replace("this.reason = 'sale';", ''),
                  'ops.py': OPS.replace('COPY = ("a"', 'COPY = ("c"'),
                  'web.ts': TAX.replace('preview(x: number)', 'preview(x: number, tax: number)')})
    lines = _expect(_run(root, runner, capsys), errors=('code writes Account.phase', 'writers Account.state:',
                                                       'together Sale.amount:', 'same OPS:', 'same TAX:'))
    assert any('same TAX:' in line and 'take different parameters' in line for line in lines)
    _write(root, {'account.py': ACCOUNT.split('        def mark')[0], 'save.py': write, 'ops.py': OPS, 'order.ts': SALE,
                  'web.ts': TAX.replace('same TAX\n', 'same TAX ref\n')})
    _expect(_run(root, runner, capsys), errors=('Account.mark to one declared function', 'web.ts:2:', 'web.ts:5:'))


@pytest.mark.parametrize('folder', ['', 'web/'])
def test_static_pair_uncertainty_keeps_its_step_even_outside_the_vitest_package(vitest_home, tmp_path, capsys, folder):
    root = vitest_home / tmp_path.name
    _project(root, {'order.ts': SALE}, package=folder)
    _write(root, {'order.ts': SALE.replace('this.amount', 'if (a) this.amount').replace('this.reason', 'if (b) this.reason')})
    for mode in ('static', 'vitest'):
        _expect(_run(root, mode, capsys), unchecked=('together Sale.amount and Sale.reason',
                                                   'check whether both writes run together'))


FEE = '''RATE = 2
# flowguard: same FEE ref
def amount(days: int) -> int:
    return days * 2

# flowguard: same FEE
def export(days: int) -> int:
    return days * RATE
'''


@pytest.mark.parametrize('runner', RUNNERS)
def test_runtime_copy_disagreement_including_changes_to_the_factor_only(request, tmp_path, capsys, runner):
    root = request.getfixturevalue('vitest_home') / tmp_path.name if runner == 'vitest' else tmp_path
    _project(root, {
        'calc.py': FEE, 'web.ts': TAX,
        'tests/test_calc.py': 'from calc import amount\ndef test_fee(): assert amount(4) == 8\n',
        'tests/web.test.ts': '''import {it, expect} from "vitest";
            import {tax} from "../web";
            it("tax", () => expect(tax(4)).toBe(8));
        ''',
    })
    _expect(_run(root, runner, capsys))
    for left, right in [('days * RATE', 'x * STEP'), ('RATE = 2', 'STEP = 2')]:
        _write(root, {'calc.py': FEE.replace(left, left.rsplit(' ', 1)[0] + ' 3'),
                      'web.ts': TAX.replace(right, right.rsplit(' ', 1)[0] + ' 3')})
        errors, unchecked = {
            'static': ((), ('same FEE', 'same TAX')),
            'pytest': (('same FEE:',), ('same TAX',)),
            'check': (('same FEE:',), ('same TAX',)),
            'vitest': (('same TAX:',), ('same FEE',)),
        }[runner]
        lines = _expect(_run(root, runner, capsys), errors=errors, unchecked=unchecked)
        for name in errors:
            assert any(name in line and 'returns 8' in line and 'returns 12' in line
                       or name in line and 'days=-1' in line and 'returns -2' in line and 'returns -3' in line
                       for line in lines)
            assert not any(line.startswith(MISSED) and name[:-1] in line for line in lines)


RULE = """
    from flowguard.intent import rule

    @rule('OVER_LIMIT', decides='more than three', fields={'x': int}, anchor='LIMIT',
          source='doc policy.txt "More than three."')
    def OVER_LIMIT(x):
        return x > 3
"""
FLOW = """
    from flowguard.intent import flow, Node
    ORDER = flow("STORE_THEN_SHIP", source='doc policy.txt "Store before shipping."',
                 nodes=[Node("stored", "STORED", start=True), Node("shipped", "SHIPPED", end=True)],
                 edges=[("stored", "shipped")])
"""
EVENTS = '''
    class Doc:
        def __init__(self):
            self.state = "draft"

    # flowguard: event STORED
    def store(doc: Doc):
        doc.state = "stored"

    # flowguard: event SHIPPED
    def ship(doc: Doc):
        doc.state = "shipped"
'''


@pytest.mark.parametrize('runner', (*RUNNERS, 'partial'))
def test_edited_declarations_and_rebound_flow_events(request, tmp_path, runner, capsys):
    root = request.getfixturevalue('vitest_home') / tmp_path.name if runner == 'vitest' else tmp_path
    declarations = 'tests/intent/limits.py'
    _project(root, {declarations: RULE + FLOW, 'docs_mod.py': EVENTS,
                    'calc.py': '# flowguard: same LIMIT\ndef over(x: int) -> bool:\n    return x > 3\n',
                    'tests/test_docs.py': '''
                        from docs_mod import Doc, store, ship

                        def test_cycle():
                            doc = Doc()
                            store(doc)
                            ship(doc)
                            assert doc.state
                    '''})
    _expect(_run(root, runner, capsys))
    reversed_flow = (FLOW.replace('"STORED", start', '"STORED", end').replace('"SHIPPED", end', '"SHIPPED", start')
                     .replace('[("stored", "shipped")]', '[("shipped", "stored")]'))
    reversed_events = EVENTS.replace('event STORED', 'event TEMP').replace(
        'event SHIPPED', 'event STORED').replace('event TEMP', 'event SHIPPED')
    for source, events, names in [
        (RULE.replace('x > 3', 'x > 4') + reversed_flow, EVENTS, ('rule OVER_LIMIT', 'flow STORE_THEN_SHIP')),
        (RULE + FLOW, reversed_events, ('flow STORE_THEN_SHIP',)),
        (RULE + FLOW, EVENTS.replace('# flowguard: event', '# removed'), ('flow STORE_THEN_SHIP',)),
    ]:
        _write(root, {declarations: source, 'docs_mod.py': events})
        if runner in ('pytest', 'check'):
            lines = _expect(_run(root, runner, capsys), errors=names)
            assert any('flow STORE_THEN_SHIP' in line and
                       ('outside declared entries' in line or 'anchor gone' in line) for line in lines)
            if 'rule OVER_LIMIT' in names:
                assert any('rule OVER_LIMIT: x=4: rule False, code True' in line for line in lines)
        else:
            lines = _expect(_run(root, runner, capsys), unchecked=names)
            if events == reversed_events:
                assert not any('OVER_LIMIT' in line for line in lines)


def test_static_ignores_unrelated_bindings_and_declaration_layout_without_importing(tmp_path, capsys):
    # A new binding and a reference inside a string belong to neither copy's calculation.
    text = TAX.replace('return x * STEP;', 'const STEP = 2; return x * STEP;')
    other = FEE.replace('days * RATE', 'days * 2  # uses no RATE')
    intent = 'tests/intent/example.py'
    source = 'raise RuntimeError("do not import this file")\n'
    _commit(tmp_path, {'calc.py': other, 'web.ts': text, 'docs_mod.py': EVENTS, intent: RULE})
    _write(tmp_path, {'calc.py': other.replace('RATE = 2', 'RATE = 3'), 'web.ts': text.replace('STEP = 2', 'STEP = 3', 1),
                      'docs_mod.py': EVENTS.replace('event STORED', 'event NEW_NAME'),
                      intent: source + '\n' + RULE.replace('\n    ', '\n')})
    _expect(_run(tmp_path, 'static', capsys))
    _write(tmp_path, {intent: source + '\n' + RULE.replace('\n    ', '\n').replace('x > 3', 'x > 4')})
    _expect(_run(tmp_path, 'static', capsys), unchecked=('rule OVER_LIMIT', 'check this rule by hand'))


def test_static_follows_marked_functions_reading_an_imported_constant(tmp_path, capsys):
    _commit(tmp_path, {
        'rates.py': 'RATE = 2\n', 'calc.py': FEE.replace('RATE = 2', 'from rates import RATE'),
        'rates.ts': 'export const RATE = 2;\n', 'web.ts': TAX.replace('const STEP = 2;', "import {RATE as STEP} from './rates';"),
    })
    _write(tmp_path, {'rates.py': 'RATE = 3\n', 'rates.ts': 'export const RATE = 3;\n'})
    _expect(_run(tmp_path, 'static', capsys), unchecked=('same FEE (calc.py:7)', 'same TAX (web.ts:6)'))


@pytest.mark.parametrize('heading, reader', [
    ('BASE = 2\nRATE = BASE + 0', 'days * RATE'),
    ('RATE = 2', 'days * RATE + sum(RATE for RATE in (0,))'),
    ('RATE = 2\ndef scale(days): return RATE * days', 'scale(days)'),
    ('from rates import RATE as R', 'days * R'),
    ('import rates as r', 'days * r.RATE'),
])
def test_static_follows_python_bindings_through_the_calculation(tmp_path, capsys, heading, reader):
    def files(rate):
        return {'rates.py': f'RATE = {rate}\n',
                'calc.py': FEE.replace('RATE = 2', heading.replace('= 2', f'= {rate}')).replace('days * RATE', reader)}
    _commit(tmp_path, files(2))
    _write(tmp_path, files(3))
    _expect(_run(tmp_path, 'static', capsys), unchecked=('same FEE',))


@pytest.mark.parametrize('body, notice', [
    ('if (x < 0) { const STEP = 2; return x * STEP; } return x * STEP;', True),
    ('return [x].map(y => y * STEP)[0];', True),
    ('return [2].map(STEP => x * STEP)[0];', False),
    ('return {STEP: 2}.STEP * x;', False),
    ('return "STEP".length - 2;', False),
    ('try { return x * 2; } catch(STEP) { return x * STEP; }', False),
])
def test_static_only_follows_reads_from_the_outer_scope(tmp_path, capsys, body, notice):
    text = TAX.replace('return x * STEP;', body)
    _commit(tmp_path, {'web.ts': text})
    _write(tmp_path, {'web.ts': text.replace('STEP = 2', 'STEP = 3', 1)})
    _expect(_run(tmp_path, 'static', capsys), unchecked=('same TAX',) if notice else ())


def test_a_comprehension_binding_is_not_a_module_read(tmp_path, capsys):
    text = FEE.replace('days * RATE', 'days * sum(RATE for RATE in (2,))')
    _commit(tmp_path, {'calc.py': text})
    _write(tmp_path, {'calc.py': text.replace('RATE = 2', 'RATE = 3')})
    _expect(_run(tmp_path, 'static', capsys))


def test_selecting_only_the_rule_or_its_empty_rows_does_not_check_its_edit(tmp_path, capsys):
    intent = 'tests/intent/example.py'
    _project(tmp_path, {intent: RULE, 'calc.py': '# flowguard: same LIMIT\ndef over(x: int) -> bool:\n    return x > 3\n'})
    _write(tmp_path, {intent: RULE.replace('x > 3', 'x > 4')})
    for part in ('rules', 'calc.over:rows'):
        code, text = _pytest(tmp_path, f'{intent}::OVER_LIMIT[{part}]')
        assert '1 passed' in text
        _expect((code, cli.block(text)), unchecked=('rule OVER_LIMIT',))
    _expect(_run(tmp_path, 'pytest', capsys), errors=('rule OVER_LIMIT',))


@pytest.mark.parametrize('annotated', [False, True])
def test_static_follows_named_values_in_the_declarations_but_no_unrelated_constant(tmp_path, capsys, annotated):
    path = 'tests/intent/declarations.py'
    rule = RULE.replace('from flowguard.intent', 'LEVEL = 3\n    from flowguard.intent').replace('x > 3', 'x > LEVEL')
    nodes = '[Node("stored", "STORED", start=True), Node("shipped", "SHIPPED", end=True)]'
    flow = FLOW.replace(nodes, 'NODES').replace('ORDER =', f'NODES = {nodes}\n    ORDER =')
    original = rule + flow + '\n    OTHER = 3\n'
    level = 'LEVEL: int' if annotated else 'LEVEL'
    if annotated:
        original = original.replace('LEVEL =', level + ' =').replace('NODES =', 'NODES: list =')
    _commit(tmp_path, {path: original, 'events.py': EVENTS})
    _write(tmp_path, {path: original.replace('OTHER = 3', 'OTHER = 4')})
    _expect(_run(tmp_path, 'static', capsys))
    _write(tmp_path, {path: original.replace(f'{level} = 3', f'{level} = 4')})
    _expect(_run(tmp_path, 'static', capsys), unchecked=('rule OVER_LIMIT',))
    _write(tmp_path, {path: original.replace('start=True', 'start=False')})
    _expect(_run(tmp_path, 'static', capsys), unchecked=('flow STORE_THEN_SHIP',))
    _write(tmp_path, {path: original, 'events.py': EVENTS.replace('# flowguard: event', '# removed')})
    _expect(_run(tmp_path, 'static', capsys), unchecked=('flow STORE_THEN_SHIP',))


@pytest.mark.parametrize('body', ['def export(RATE: int) -> int:\n    return RATE * 2',
                                  'def export(RATE: int) -> int:\n    RATE = 2\n    return RATE * 2'])
def test_module_value_is_not_a_local_with_the_same_name(tmp_path, capsys, body):
    text = FEE.split('def export')[0].replace('days', 'RATE') + body + '\n'
    _commit(tmp_path, {'calc.py': text})
    _write(tmp_path, {'calc.py': text.replace('RATE = 2', 'RATE = 3', 1)})
    _expect(_run(tmp_path, 'static', capsys))
