"""Historical schema reviews bind the defining evidence of both descriptions."""

import tomllib

from flowguard.intent import cache
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import UNITS, _commit, _flowguard, _rooms, _static, _write


PRISMA = 'prisma/schema.prisma'
SQLITE = 'prisma/schema.sqlite.prisma'
COLUMNS = f'columns:{SQLITE}~{PRISMA}'
ON_DELETE = f'ondelete:{PRISMA}~{SQLITE}'


def _start(root):
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output


def _standing(root, expected):
    status, output = _static(root, '--all')
    assert status == 0, output
    backlog = cache.structure_summary(load_config(root))['backlog']
    assert {name for name, _ in backlog} == expected, output
    return output


def _record(root, finding):
    _start(root)
    _standing(root, {finding})
    status, output = _flowguard(root, 'known', 'add', finding, '--act', 'reviewed', '--why',
                              'The descriptions serve separately verified environments.',
                              '--evidence', 'Compared the specific schema members in both environments.')
    assert status == 0 and 'review recorded for these exact members' in output, output
    known = tomllib.loads((root / '.flowguard/known.toml').read_text(encoding='utf-8'))
    [entry] = known['known'].values()
    assert entry['fingerprint'].startswith('structure-v2:')
    assert 'Reviewed historical findings (1)' in _standing(root, set())
    _commit(root, message='Keep the verified schema review')
    _start(root)
    return entry


def _status(root, finding, state):
    status, output = _flowguard(root, 'show', finding)
    assert status == 0 and f'{finding}: {state}' in output, output


def test_prisma_columns_review_tracks_affected_columns_without_pinning_the_file(tmp_path):
    current = UNITS % ('sqlserver', '\n      code String')
    _commit(tmp_path, {PRISMA: current, SQLITE: UNITS % ('sqlite', '')})
    entry = _record(tmp_path, COLUMNS)
    assert entry['sites'] == [f'{PRISMA}:Unit.code']

    _write(tmp_path, {PRISMA: '// Column positions may change.\n' + current})
    _status(tmp_path, COLUMNS, 'reviewed, kept with the same evidence')
    _standing(tmp_path, set())

    _write(tmp_path, {PRISMA: current.replace('code String', 'code Int')})
    _status(tmp_path, COLUMNS, 'review expired: the members or their source evidence changed')
    _standing(tmp_path, {COLUMNS})


def test_migration_columns_review_records_only_real_sites_for_an_absent_table(tmp_path):
    finding = f'columns:prisma/migrations/~{PRISMA}'
    start = 'prisma/migrations/01_create/migration.sql'
    extend = 'prisma/migrations/02_names/migration.sql'
    schema = '''
        model Unit {
          id String @id
          code String
          @@map("units")
        }

        model Scope {
          id String @id
          @@map("scopes")
        }
    '''
    _commit(tmp_path, {PRISMA: schema,
                       start: 'CREATE TABLE units (id TEXT PRIMARY KEY);\n',
                       extend: 'ALTER TABLE units ADD COLUMN nickname TEXT;\n'})
    entry = _record(tmp_path, finding)
    assert set(entry['sites']) == {f'{PRISMA}:Unit.code', f'{PRISMA}:Scope.id', f'{extend}:units.nickname'}

    _write(tmp_path, {extend: '-- A comment outside the table.\nALTER TABLE units ADD COLUMN nickname TEXT;\n'})
    _status(tmp_path, finding, 'reviewed, kept with the same evidence')
    _standing(tmp_path, set())

    _write(tmp_path, {extend: 'ALTER TABLE units ADD COLUMN nickname INTEGER;\n'})
    _status(tmp_path, finding, 'review expired: the members or their source evidence changed')
    _standing(tmp_path, {finding})

    _write(tmp_path, {extend: "ALTER TABLE units ADD COLUMN nickname TEXT;\nEXEC(N'CREATE TABLE future_table (id INT)');\n"})
    _status(tmp_path, finding, 'review expired: the current structural check cannot prove every member')
    _standing(tmp_path, {finding})


def test_ondelete_review_expires_when_the_reference_changes_without_renaming_the_finding(tmp_path):
    main = _rooms('sqlserver', [('Room', 'NoAction')]).replace('id    String @id', 'id    String @id\n  code  String @unique')
    other = _rooms('sqlite', [('Room', 'Cascade')]).replace('id    String @id', 'id    String @id\n  code  String @unique')
    _commit(tmp_path, {PRISMA: main, SQLITE: other})
    entry = _record(tmp_path, ON_DELETE)
    assert set(entry['sites']) == {f'{PRISMA}:Room.unit', f'{SQLITE}:Room.unit'}

    _write(tmp_path, {SQLITE: '// Leave the relationship itself unchanged.\n' + other})
    _status(tmp_path, ON_DELETE, 'reviewed, kept with the same evidence')
    _standing(tmp_path, set())

    _write(tmp_path, {SQLITE: other.replace('references: [id]', 'references: [code]')})
    _status(tmp_path, ON_DELETE, 'review expired: the members or their source evidence changed')
    _standing(tmp_path, {ON_DELETE})


def test_ondelete_review_uses_a_real_key_site_when_the_other_schema_has_no_foreign_key(tmp_path):
    main = _rooms('sqlserver', [('Room', 'NoAction')])
    other = _rooms('sqlite', [('Room', 'Cascade')])
    without_key = '\n'.join(line for line in other.splitlines() if 'rooms Room[]' not in line and '@relation' not in line) + '\n'
    _commit(tmp_path, {PRISMA: main, SQLITE: without_key})
    entry = _record(tmp_path, ON_DELETE)
    assert set(entry['sites']) == {f'{PRISMA}:Room.unit', f'{SQLITE}:Room.unitId'}

    _commit(tmp_path, {SQLITE: other}, message='Add a different relationship to the second schema')
    _start(tmp_path)
    _status(tmp_path, ON_DELETE, 'review expired: the members or their source evidence changed')
    _standing(tmp_path, {ON_DELETE})
