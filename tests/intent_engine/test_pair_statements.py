"""Statement branches in paired writes, including the same code on the baseline side."""
import pytest

from flowguard.intent.signals import NOT_CHECKED
from tests.intent_engine.test_pair_holes import _pairs
from tests.intent_engine.test_static_check import _commit, _write


def _cases(language, clean=False):
    trigger, partner = 'self.amount = 2', 'self.reason = "sale"'
    py = language == 'python'
    if language == 'class':
        trigger, partner = 'this.amount = 2;', 'this.reason = "sale";'
    if language == 'database':
        update = 'await db.bill.update({where: {id}, data: {%s}});'
        trigger, partner = update % 'amount: 2', update % 'reason: "sale"'
    cases = {
        'partial': ('A\nif a:\n    B', 'A if (a) B'),
        'opposite': ('if a:\n    A\nelse:\n    B', 'if (a) A else B'),
        'nested': ('if a:\n    A\n    if b:\n        B', 'if (a) { A if (b) B }'),
        'covered': ('A\nif a:\n    B\nelif b:\n    B\nelse:\n    B', 'A if (a) B else if (b) B else B'),
        'outside': ('if a:\n    A\nB', 'if (a) A B'),
        'inside': ('if a:\n    A\n    B', 'if (a) { A B }'),
        'separate': ('if a:\n    A\nif b:\n    B', 'if (a) A if (b) B'),
    }
    mark = 'flowguard: together Bill.amount Bill.reason\n'
    files = {}
    if py:
        source = '# ' + mark + 'class Bill:\n    amount = 0\n    reason = ""\n'
    elif language == 'class':
        source = '// ' + mark + 'export class Bill {\n    amount = 0; reason = "";\n'
    else:
        files['schema.prisma'] = 'model Bill {\n  id Int @id\n  amount Int\n  reason String\n}\n'
        source = '// ' + mark
    for name, variants in cases.items():
        body = ('A\nB' if clean else variants[0 if py else 1]).replace('A', trigger).replace('B', partner)
        if py:
            source += f'    def {name}(self, a, b):\n        ' + body.replace('\n', '\n        ') + '\n'
        elif language == 'class':
            source += f'    {name}(a, b) {{ {body} }}\n'
        else:
            source += f'export async function {name}(db, id, a, b) {{ {body} }}\n'
    files['bill.py' if py else 'bill.ts'] = source + ('}\n' if language == 'class' else '')
    return files


@pytest.mark.parametrize('language', ['python', 'class', 'database'])
@pytest.mark.parametrize('added', [True, False])
def test_paired_writes_follow_statement_arms(tmp_path, language, added):
    _commit(tmp_path, {path: text.replace('2', '1') for path, text in _cases(language, clean=added).items()})
    _write(tmp_path, _cases(language))
    _, lines, found = _pairs(tmp_path)
    assert {(line.kind, line.function.split(':')[-1].split('.')[-1]) for line in lines} == {
        ('red' if added else 'before', name) for name in ('partial', 'opposite', 'nested')}
    [unsure] = found.lines
    assert unsure.kind == NOT_CHECKED and unsure.function.endswith('separate')
    assert 'Bill.amount' in unsure.text and 'Bill.reason' in unsure.text


def test_only_instance_assignments_of_the_registered_class_count(tmp_path):
    _commit(tmp_path)
    _write(tmp_path, {'bill.ts': """
        // flowguard: together Bill.amount Bill.ready=true
        export class Bill {
          amount = 0;
          ready = false;
          save() { this.amount = 5; this.ready = true; }
          wrong() { this.amount = 6; this.ready = false; }
          missing() { this.amount++; }
          static other() { this.amount = 8; }
          local() { const f = function() { this.amount = 9; }; }
        }
        const other = { save() { this.amount = 1; } };
    """, 'other.ts': 'export class Bill { save() { this.amount = 2; } }\n'})
    _, lines, found = _pairs(tmp_path)
    assert {(line.kind, line.function) for line in lines} == {
        ('red', 'typescript/bill.ts:Bill.wrong'), ('red', 'typescript/bill.ts:Bill.missing')}
    assert not found.lines


def test_each_arm_must_supply_the_right_record_even_on_one_line(tmp_path):
    _commit(tmp_path)
    _write(tmp_path, {'schema.prisma': _cases('database')['schema.prisma'], 'db.ts': """
        // flowguard: together Bill.amount Bill.reason
        export function other(db, id, ok) {
          db.bill.update({where:{id},data:{amount:3}}); if(ok) db.bill.update({where:{id:9},data:{reason:'y'}}); else
            db.bill.update({where:{id},data:{reason:'x'}});
        }
        export function opaque(db, id, ok, where) {
          db.bill.update({where: {id}, data:{amount: 3}});
          if (ok) db.bill.update({where, data:{reason:'x'}});
        }
        export function partial(db, id, ok) {
          const data = {amount: 3};
          if (ok) data.reason = 'x';
          db.bill.update({where: {id}, data});
        }
        export function both(db, id, ok) {
          const data = {amount: 3};
          if (ok) data.reason = 'x'; else data.reason = 'y';
          db.bill.update({where: {id}, data});
        }
    """})
    _, lines, found = _pairs(tmp_path)
    assert {(line.kind, line.function) for line in lines} == {
        ('red', 'typescript/db.ts:' + name) for name in ('other', 'opaque', 'partial')}
    assert not found.lines


def test_separate_conditions_inside_a_branch_are_not_proof_of_a_miss(tmp_path):
    from contextlib import closing

    from flowguard.intent import anchors, owners, signals
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    _commit(tmp_path)
    _write(tmp_path, {'bill.py': """
        # flowguard: together Bill.amount Bill.reason
        class Bill:
            def sale(self, a, b):
                self.amount = 2
                if a:
                    if b:
                        self.reason = 'x'
                    if not b:
                        self.reason = 'y'
                else:
                    self.reason = 'z'
    """})
    issues, lines, found = _pairs(tmp_path)
    assert not issues and not lines
    [notice] = found.lines
    assert notice.kind == NOT_CHECKED
    candidate = signals.Line(NOT_CHECKED, 'same:SALE', 'bill:Bill.sale', 'same SALE')
    assert signals.unchecked_agreements([candidate], [notice]) == [candidate]
    with closing(build(tmp_path)) as graph:
        text = owners.show_lines(load_config(tmp_path), graph, anchors.collect(graph), 'Bill.amount')
    assert not any(line.startswith(('fix:', 'missing ')) for line in text)


def test_sql_inside_a_branch_is_not_an_unconditional_partner(tmp_path):
    _commit(tmp_path)
    _write(tmp_path, {'schema.sql': 'CREATE TABLE bills (amount INTEGER, reason TEXT);\n',
                      'bill.py': """
        # flowguard: together bills.amount bills.reason
        def sale(db, ok):
            db.execute("UPDATE bills SET amount = 2")
            if ok:
                db.execute("UPDATE bills SET reason = 'x'")
    """, 'bill.ts': """
        export function adjust(db, ok) {
          db.$executeRaw("UPDATE bills SET amount = 3");
          if (ok) db.$executeRaw("UPDATE bills SET reason = 'y'");
        }
    """})
    _, lines, found = _pairs(tmp_path)
    assert {(line.kind, line.function) for line in lines} == {
        ('red', 'bill:sale'), ('red', 'typescript/bill.ts:adjust')}
    assert not found.lines


def test_javascript_static_field_arrow_is_not_a_write_to_an_instance(tmp_path):
    _commit(tmp_path)
    _write(tmp_path, {'box.js': """
        // flowguard: together Box.total Box.code=-1
        export class Box {
          static set = () => { this.total = 2; };
          set() { this.total = 3; this.code = (-1); }
          edit() { (this).total = 4; }
        }
    """})
    _, lines, found = _pairs(tmp_path)
    assert [(line.kind, line.function) for line in lines] == [('red', 'javascript/box.js:Box.edit')]
    assert not found.lines


def test_independent_conditions_stay_quiet_on_unrelated_edits(tmp_path):
    _commit(tmp_path, {'bill.py': """
        # flowguard: together Bill.amount Bill.reason
        class Bill:
            def edit(self, a, b):
                if a:
                    self.amount = 2
                if b:
                    self.reason = 'sale'
    """})
    path = tmp_path / 'bill.py'
    path.write_text(path.read_text() + '\nTAX = 4\n')
    issues, lines, found = _pairs(tmp_path)
    assert not issues and not lines and not found.lines


def test_writes_to_data_follow_the_final_use_and_its_own_guard(tmp_path):
    _commit(tmp_path)
    _write(tmp_path, {'schema.prisma': _cases('database')['schema.prisma'], 'records.ts': """
        // flowguard: together Bill.amount Bill.reason
        export function alias(db, id) {
          const data = {amount: 2};
          const item = data;
          data.reason = 'sale';
          db.bill.update({where: {id}, data: item});
        }
        export function separate(db, id, ready) {
          const data = {amount: 2};
          if (ready) data.reason = 'sale';
          if (ready) db.bill.update({where: {id}, data});
        }
        export function late(db, id) {
          const data = {amount: 2};
          db.bill.update({where: {id}, data});
          data.reason = 'sale';
        }
    """})
    _, lines, found = _pairs(tmp_path)
    assert [(line.kind, line.function) for line in lines] == [('red', 'typescript/records.ts:late')]
    assert [(line.kind, line.function) for line in found.lines] == [(NOT_CHECKED, 'typescript/records.ts:separate')]
