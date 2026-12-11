"""Real source facts that a record can pin without making comments look like edits."""
from contextlib import closing

from _pure_helpers import git, write
from flowguard.intent.sources import site_pin, site_resolver
from flowguard.structure import build


PYTHON = '''\
LIMIT = 4
lower = int('4')
REPEATED = 1
REPEATED = 2

def fee(days):
    return max(0, days - LIMIT)

class Invoice:
    cents = 200

    def total(self):
        return self.cents * 2
'''

TYPESCRIPT = '''\
import {fee as initial} from './other';
export const MAX = 8;
export class Invoice {
    total() { return MAX * initial(2); }
}
export const holder = {total: (value: number) => value * MAX};
export function fee(days: number) { return days + MAX; }
'''

PRISMA = '''\
model Invoice {
  id String @id
  overdue Int @map("days") @default(3)
  customer String
  @@map("invoices")
}
'''

SQL = '''\
CREATE TABLE invoices (
  days INT,
  customer TEXT,
  CHECK (days >= 0 AND days <= 7)
);
ALTER TABLE invoices ADD discount INT;
CREATE TABLE archived (days INT);
'''


def _map(tmp_path, label, files):
    root = tmp_path / label
    for path, content in files.items():
        write(root, path, content)
    git(root, 'init', '-q')
    return closing(build(root, store_path=tmp_path / f'{label}.sqlite', workers=1))


def _pins(tmp_path, label, files, sites):
    with _map(tmp_path, label, files) as graph:
        return {site: site_pin(graph, site) for site in sites}


def test_pin_uses_its_declaration_and_map_fingerprint(tmp_path):
    files = {'fees.py': PYTHON, 'fees.ts': TYPESCRIPT, 'other.ts': 'export function fee(n: number) { return n; }\n'}
    with _map(tmp_path, 'code', files) as graph:
        for file, names in {'fees.py': ('fee', 'Invoice', 'Invoice.total', 'LIMIT'),
                            'fees.ts': ('fee', 'Invoice', 'Invoice.total', 'MAX', 'holder.total')}.items():
            mapped = {row['qual']: row['fp'] for row in graph.nodes(file=file)}
            for name in names:
                assert mapped[name] and site_pin(graph, f'{file}:{name}') == mapped[name]
        assert site_pin(graph, 'fees.py:lower')
        assert site_pin(graph, 'fees.py:REPEATED') is None
        assert site_pin(graph, 'fees.py:absent') is None
        assert site_pin(graph, 'other.ts:Invoice.total') is None
        assert site_pin(graph, 'missing.py:fee') is None
        # Reading a private class pin does not create a new public kind of agreement location.
        assert site_resolver(graph)('fees.py:Invoice')[2]


def test_code_pins_ignore_comments_and_file_inventory_order(tmp_path):
    files = {'fees.py': PYTHON, 'fees.ts': TYPESCRIPT, 'other.ts': 'export function fee(n: number) { return n; }\n'}
    sites = ('fees.py', 'fees.py:fee', 'fees.py:Invoice', 'fees.py:Invoice.total', 'fees.py:lower',
             'fees.ts', 'fees.ts:fee', 'fees.ts:Invoice', 'fees.ts:holder.total')
    original = _pins(tmp_path, 'original', files, sites)
    assert all(original.values())
    python_comment = '# module comment\n' + PYTHON.replace('    return max', '    # body comment\n    return max')
    python_comment = python_comment.replace('LIMIT = 4\nlower = int(\'4\')', "lower = int('4')\nLIMIT = 4")
    ts_comment = '// module comment\n' + TYPESCRIPT.replace('return days', '/* body comment */ return days')
    assert _pins(tmp_path, 'comments', files | {'fees.py': python_comment, 'fees.ts': ts_comment}, sites) == original

    python_edit = PYTHON.replace("lower = int('4')", "lower = int('6')").replace('self.cents * 2', 'self.cents * 3')
    ts_edit = TYPESCRIPT.replace('return days + MAX', 'return days * MAX')
    edited = _pins(tmp_path, 'edits', files | {'fees.py': python_edit, 'fees.ts': ts_edit}, sites)
    assert {site for site in sites if edited[site] != original[site]} == {
        'fees.py', 'fees.py:Invoice.total', 'fees.py:lower', 'fees.ts', 'fees.ts:fee',
    }
    changed_class = _pins(tmp_path, 'changed-class', files | {'fees.py': PYTHON.replace('cents = 200', 'cents = 300')},
                          ('fees.py:Invoice',))
    assert changed_class['fees.py:Invoice'] != original['fees.py:Invoice']


def test_file_pin_counts_getter_and_setter_without_their_line_suffix(tmp_path):
    source = '''\
export class Box {
    private stored = 0;
    get value() { return this.stored; }
    set value(n: number) {
        function local(x: number) { return x; }
        this.stored = local(n);
    }
}
'''
    moved = source.replace('    set value', '    // setter\n    set value')
    with _map(tmp_path, 'original', {'box.ts': source}) as graph, _map(tmp_path, 'comment', {'box.ts': moved}) as after:
        before_methods = {row['qual']: row['fp'] for row in graph.nodes(file='box.ts', kind='method')}
        after_methods = {row['qual']: row['fp'] for row in after.nodes(file='box.ts', kind='method')}
        assert len(before_methods) == len(after_methods) == 3
        assert before_methods.keys() != after_methods.keys() and sorted(before_methods.values()) == sorted(after_methods.values())
        [before_nested] = [name for name in before_methods if name.endswith('.local')]
        [after_nested] = [name for name in after_methods if name.endswith('.local')]
        assert before_nested != after_nested and before_methods[before_nested] == after_methods[after_nested]
        before = site_pin(graph, 'box.ts')
        assert before and site_pin(after, 'box.ts') == before
        assert site_pin(after, 'box.ts:Box.value') is None
    changed = moved.replace('return x;', 'return x + 1;')
    assert _pins(tmp_path, 'changed', {'box.ts': changed}, ('box.ts',))['box.ts'] != before


def test_file_pin_ignores_callback_positions_but_keeps_callback_code(tmp_path):
    source = '''\
export function price(values: number[]) {
    return values.map(value => {
        function scale(x: number) { return x + 1; }
        return scale(value);
    });
}
'''
    moved = source.replace('    return values.map', '    // calculation\n    return values.map')
    with _map(tmp_path, 'original', {'calc.ts': source}) as graph, _map(tmp_path, 'comment', {'calc.ts': moved}) as after:
        original = {row['qual']: row['fp'] for row in graph.nodes(file='calc.ts', kind='function')}
        commented = {row['qual']: row['fp'] for row in after.nodes(file='calc.ts', kind='function')}
        assert len(original) == len(commented) == 3 and any('<anonymous@' in name for name in original)
        assert original.keys() != commented.keys() and sorted(original.values()) == sorted(commented.values())
        before = site_pin(graph, 'calc.ts')
        assert before and site_pin(after, 'calc.ts') == before
    changed = moved.replace('return x + 1;', 'return x + 2;')
    assert _pins(tmp_path, 'changed', {'calc.ts': changed}, ('calc.ts',))['calc.ts'] != before


def test_schema_pins_keep_selected_facts_and_ignore_positions(tmp_path):
    files = {'schema.prisma': PRISMA, 'migration.sql': SQL}
    sites = ('schema.prisma', 'schema.prisma:Invoice.overdue', 'migration.sql', 'migration.sql:invoices',
             'migration.sql:invoices.days', 'migration.sql:Invoice.overdue', 'migration.sql:invoices.discount')
    original = _pins(tmp_path, 'original', files, sites)
    assert all(original.values())
    assert original['migration.sql:invoices.days'] == original['migration.sql:Invoice.overdue']
    prisma_comment = '// header\n' + PRISMA.replace('@default(3)', '@default(3) // note')
    sql_comment = '-- header\n' + SQL.replace('  customer TEXT,', '  -- other column\n  customer TEXT,')
    assert _pins(tmp_path, 'comments', {'schema.prisma': prisma_comment, 'migration.sql': sql_comment}, sites) == original

    prisma_sibling = PRISMA.replace('customer String', 'customer String?')
    sql_sibling = SQL.replace('customer TEXT', 'customer VARCHAR(40)').replace('archived (days INT)', 'archived (days BIGINT)')
    sibling = _pins(tmp_path, 'sibling', {'schema.prisma': prisma_sibling, 'migration.sql': sql_sibling}, sites)
    assert {site for site in sites if sibling[site] != original[site]} == {'schema.prisma', 'migration.sql', 'migration.sql:invoices'}

    prisma_edit = PRISMA.replace('@default(3)', '@default(5)')
    sql_edit = SQL.replace('days <= 7', 'days <= 8').replace('discount INT', 'discount BIGINT')
    selected = _pins(tmp_path, 'selected', {'schema.prisma': prisma_edit, 'migration.sql': sql_edit}, sites)
    assert all(selected[site] != original[site] for site in sites)
    mapped = _pins(tmp_path, 'mapped', files | {'schema.prisma': PRISMA.replace('@@map("invoices")', '@@map("queue")')},
                  ('schema.prisma:Invoice.overdue', 'migration.sql:invoices.days', 'migration.sql:Invoice.overdue'))
    assert mapped['schema.prisma:Invoice.overdue'] != original['schema.prisma:Invoice.overdue']
    assert mapped['migration.sql:invoices.days'] == original['migration.sql:invoices.days']
    assert mapped['migration.sql:Invoice.overdue'] is None


def test_sql_pin_keeps_order_of_same_line_schema_actions(tmp_path):
    drop = 'DROP TABLE IF EXISTS invoices;'
    create = 'CREATE TABLE invoices (days INT);'
    sites = ('migration.sql', 'migration.sql:invoices', 'migration.sql:invoices.days')
    before = _pins(tmp_path, 'original', {'migration.sql': drop + ' ' + create + '\n'}, sites)
    comment = _pins(tmp_path, 'comment', {'migration.sql': drop + '\n-- keep the recreation together\n' + create}, sites)
    reversed_order = _pins(tmp_path, 'reordered', {'migration.sql': create + ' ' + drop + '\n'}, sites)
    assert all(before.values()) and comment == before
    assert all(reversed_order[site] != before[site] for site in sites)


def test_sql_column_pin_orders_actions_before_filtering_other_columns(tmp_path):
    alter_other = 'ALTER TABLE invoices ADD fee INT;'
    create = 'CREATE TABLE invoices (days INT);'
    alter_days = 'ALTER TABLE invoices ALTER COLUMN days TYPE BIGINT;'
    sites = ('migration.sql:invoices.days',)
    before = _pins(tmp_path, 'original', {'migration.sql': f'{alter_other} {create} {alter_days}\n'}, sites)
    split = _pins(tmp_path, 'split', {'migration.sql': f'{alter_other}\n-- comment\n{create}\n{alter_days}\n'}, sites)
    assert before[sites[0]] and split == before


def test_sql_pin_requires_same_line_actions_to_match_map_evidence(tmp_path):
    text = 'DROP TABLE invoices; CREATE TABLE invoices (days INT);\n'
    with _map(tmp_path, 'original', {'migration.sql': text}) as graph:
        assert site_pin(graph, 'migration.sql:invoices')
        write(graph.root, 'migration.sql', 'CREATE TABLE invoices (days BIGINT); DROP TABLE invoices;\n')
        assert site_pin(graph, 'migration.sql:invoices') is None
        write(graph.root, 'migration.sql', text.replace('\n', ' DROP TABLE invoices;\n'))
        assert site_pin(graph, 'migration.sql:invoices') is None


def test_mapless_pin_requires_source_to_match_map_evidence(tmp_path):
    with _map(tmp_path, 'original', {'fees.py': PYTHON}) as graph:
        method = site_pin(graph, 'fees.py:Invoice.total')
        assert method and site_pin(graph, 'fees.py:lower')
        write(graph.root, 'fees.py', PYTHON.replace("lower = int('4')", "lower = int('8')"))
        assert site_pin(graph, 'fees.py:lower') is None
        assert site_pin(graph, 'fees.py:Invoice.total') == method


def test_sql_pins_keep_boundaries_of_quoted_table_and_column_names(tmp_path):
    prisma = '''\
model QuotedRate {
  charge Int
  zone String @map("zone.label")
  @@map("historic.rates")
}
model AlternateRate {
  charge Int @map("rates.charge")
  @@map("historic")
}
'''
    original_table = 'CREATE TABLE "historic.rates" (charge INT, "zone.label" TEXT);\n'
    colliding_table = 'CREATE TABLE historic ("rates.charge" BIGINT);\n'
    sites = ('rates.sql:historic.rates.charge', 'rates.sql:QuotedRate.charge', 'rates.sql:QuotedRate.zone',
             'rates.sql:QuotedRate', 'rates.sql:AlternateRate.charge')
    single = _pins(tmp_path, 'single', {'rates.sql': original_table, 'schema.prisma': prisma}, sites)
    assert all(single[site] for site in sites[:-1]) and single[sites[-1]] is None
    files = {'rates.sql': original_table + colliding_table, 'schema.prisma': prisma}
    with _map(tmp_path, 'two-tables', files) as graph:
        assert all(not site_resolver(graph)(site)[2] for site in sites)
        both = {site: site_pin(graph, site) for site in sites}
    assert both[sites[0]] == both[sites[1]] and both[sites[-1]] and both[sites[-1]] != both[sites[0]]
    assert all(both[site] == single[site] for site in sites[:-1])
    unrelated = _pins(tmp_path, 'changed-other-table', files | {'rates.sql': files['rates.sql'].replace('BIGINT', 'TEXT')}, sites)
    assert unrelated[sites[-1]] != both[sites[-1]]
    assert all(unrelated[site] == both[site] for site in sites[:-1])
    changed_zone = _pins(tmp_path, 'changed-dotted-column',
                         files | {'rates.sql': files['rates.sql'].replace('"zone.label" TEXT', '"zone.label" INT')}, sites)
    assert changed_zone[sites[2]] != both[sites[2]] and changed_zone[sites[3]] != both[sites[3]]
    assert all(changed_zone[site] == both[site] for site in (sites[0], sites[1], sites[-1]))


def test_pin_does_not_turn_missing_or_uncertain_source_into_evidence(tmp_path):
    files = {'broken.py': 'def fee(\n', 'actual.py': 'def fee(n):\n    return n\n',
             'closed.prisma': PRISMA, 'broken.prisma': PRISMA.rstrip().removesuffix('}'),
             'ambiguous.sql': 'CREATE TABLE east.invoices (days INT);\nCREATE TABLE west.invoices (days INT);\n',
             'dynamic.sql': "SELECT 'CREATE TABLE invoices (days INT)';\n",
             'notes.md': '# A file without source facts\n'}
    absent = ('broken.py', 'broken.py:fee', 'closed.prisma:Invoice.missing', 'broken.prisma:Invoice.overdue',
              'ambiguous.sql:invoices', 'ambiguous.sql:invoices.days', 'dynamic.sql:invoices.days', 'notes.md')
    assert all(pin is None for pin in _pins(tmp_path, 'unavailable', files, absent).values())
