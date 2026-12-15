"""A historical structural review closes its finding until its evidence changes."""

from tests.intent_engine._cli_fixture import report_slot
import json
import tomllib

import pytest

from flowguard.intent import cache
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import _commit, _flowguard, _rooms, _static, _write
from tests.intent_engine.test_writer_reviews import _project as _writer_project


LEGACY = '''\
def import_number(raw):
    try:
        return int(raw)
    except ValueError:
        return 0
'''
UNRELATED = {
    'left.py': 'from typing import Literal\nBacklogControl = Literal["short"]\n',
    'right.py': 'from typing import Literal\nBacklogControl = Literal["short", "long"]\n',
}
UNRELATED_NAME = 'declarations:BacklogControl'

VALUE_NAME = 'values:Project.sourceType'
VALUE_CHECK = 'prisma/migrations/001/migration.sql'
CHECK_SQL = "CREATE TABLE projects (id TEXT, sourceType TEXT CHECK (sourceType IN ('MANUAL', 'IMPORT')));\n"
VALUES = {
    'prisma/schema.prisma': '''\
        model Project {
          id         String @id
          sourceType String
          @@map("projects")
        }
    ''',
    VALUE_CHECK: CHECK_SQL,
    'src/projects.ts': '''\
        export function importProject(prisma: any, id: string) {
          return prisma.project.create({data: {id, sourceType: 'CSV_IMPORT'}});
        }
    ''',
}

PAIR_NAME = 'pair:Employee.sapRef>Opportunity.responsibleNo'
PAIR_WRITER = '''\
    export function fixNumber(prisma: any, id: string) {
      return prisma.employee.update({where: {id}, data: {sapRef: 17}});
    }
'''
PAIRS = {
    'src/owners.ts': '// flowguard: together Employee.sapRef Opportunity.responsibleNo on=update\n'
                     'export const ownerScope = "employee number";\n',
    'prisma/schema.prisma': '''\
        model Employee {
          id     String @id
          sapRef Int
        }
        model Opportunity {
          id            String @id
          responsibleNo Int
        }
    ''',
    'src/employees.ts': PAIR_WRITER,
}

DELETE_NAME = 'delete:src/remove.ts:removeUnit:Unit'
DELETES = {
    'prisma/schema.prisma': _rooms('sqlite', [('Room', 'NoAction')]),
    'src/create.ts': '''\
        export function addUnit(prisma: any) {
          return prisma.unit.create({data: {id: 'unit'}});
        }
        export function addRoom(prisma: any) {
          return prisma.room.create({data: {id: 'room', unitId: 'unit'}});
        }
    ''',
    'src/remove.ts': '''\
        export function removeUnit(prisma: any, id: string) {
          return prisma.unit.delete({where: {id}});
        }
    ''',
}

UNCREATED_NAME = 'uncreated:Deputy'
UNCREATED = {
    'prisma/schema.prisma': '''\
        model Deputy {
          id String @id
        }
    ''',
    'src/deputies.ts': '''\
        export function deputiesOf(prisma: any, id: string) {
          return prisma.deputy.findMany({where: {id}});
        }
    ''',
}


def _start(root):
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output


def _review(root, finding, evidence):
    status, output = _flowguard(root, 'known', 'add', finding, '--act', 'reviewed', '--why',
                                'Keep this audited historical condition while the old workflow is still in use.',
                                '--evidence', evidence)
    assert status == 0 and 'review recorded for these exact members' in output, output


def _show_review(root, finding, expected):
    status, output = _flowguard(root, 'show', finding)
    assert status == 0 and f'{finding}: {expected}' in output, output


def _assert_daily_expiry(root, finding, site, *, expected_status=0):
    status, output = _static(root)
    notice = f'review expired: {finding}'
    assert status == expected_status and output.count(notice) == 1, output
    report = report_slot(load_config(root), cache.STATIC)
    [line] = [line for line in report['lines'] if line['kind'] == 'before' and line['name'] == finding
              and line['text'].startswith(notice)]
    assert site in line['places'], line


def _snapshot(root):
    status, output = _static(root)
    assert status == 0, output
    result = report_slot(load_config(root), cache.STATIC)
    [line] = [line for line in result['lines'] if line['name'] == 'standing backlog']
    structure, fallback = json.loads(line['detail'][0])
    return {name for name, _ in structure}, fallback


@pytest.mark.parametrize(('finding', 'files', 'update', 'member', 'evidence'), [
    pytest.param(VALUE_NAME, VALUES, {VALUE_CHECK: CHECK_SQL.replace("'IMPORT'", "'MIGRATION'")},
                 'src/projects.ts:importProject', 'Checked the importer value and the database CHECK.', id='values'),
    pytest.param(VALUE_NAME, {**VALUES, VALUE_CHECK: CHECK_SQL.replace('TABLE projects', 'TABLE dbo.projects')},
                 {VALUE_CHECK: CHECK_SQL.replace('TABLE projects', 'TABLE audit.projects')}, 'src/projects.ts:importProject',
                 'Checked the importer and the separately named database schema.', id='values-namespace'),
    pytest.param(PAIR_NAME, PAIRS, {'src/employees.ts': PAIR_WRITER.replace('where: {id}', "where: {id: 'old'}")},
                 'src/employees.ts:fixNumber', 'Checked the update-only agreement and the unpaired update.', id='pair'),
    pytest.param(DELETE_NAME, DELETES,
                 {'prisma/schema.prisma': DELETES['prisma/schema.prisma'].replace('NoAction', 'Restrict')},
                 'src/remove.ts:removeUnit', 'Checked the deletion and the restricting child relation.', id='delete'),
    pytest.param(UNCREATED_NAME, UNCREATED, {'src/audit.ts': '''\
        export function auditDeputy(prisma: any, id: string) {
          return prisma.deputy.findUnique({where: {id}});
        }
    '''}, 'src/deputies.ts:deputiesOf', 'The containing application reads rows supplied by a separate import.',
                 id='uncreated'),
])
def test_review_removes_only_its_historical_finding(tmp_path, finding, files, update, member, evidence):
    root = _commit(tmp_path, {**files, **UNRELATED, 'legacy.py': LEGACY})
    status, output = _flowguard(root, 'ledger', 'init')
    assert status == 0, output
    _commit(root, message='Record the fallback independently of the structural review')
    _start(root)

    before, fallback = _snapshot(root)
    assert before == {finding, UNRELATED_NAME} and fallback['total'] == 1, (before, fallback)

    _review(root, finding, evidence)
    _show_review(root, finding, 'reviewed, kept with the same evidence')
    catalog = tomllib.loads((root / '.flowguard/known.toml').read_text(encoding='utf-8'))
    [review] = catalog['known'].values()
    assert review['fingerprint'].startswith('structure-v2:') and member in review['sites'], review
    assert _snapshot(root) == (before - {finding}, fallback)

    _write(root, update)
    _commit(root, message='Change a defining fact while retaining the historical issue')
    _start(root)
    _show_review(root, finding, 'review expired:')
    assert _snapshot(root) == (before, fallback)


def test_old_value_review_does_not_waive_a_new_invalid_write(tmp_path):
    root = _commit(tmp_path, VALUES)
    _start(root)
    _review(root, VALUE_NAME, 'Checked the importer value and the database CHECK.')
    _show_review(root, VALUE_NAME, 'reviewed, kept with the same evidence')
    _write(root, {'src/repair.ts': '''\
        export function repairProject(prisma: any, id: string) {
          return prisma.project.update({where: {id}, data: {sourceType: 'UNDECLARED'}});
        }
    '''})
    status, output = _static(root)
    assert status == 1, output
    [red] = [line for line in output.splitlines() if line.startswith('red: values Project.sourceType')]
    assert 'repairProject' in red and 'UNDECLARED' in red, output


@pytest.mark.parametrize('other_function', [False, True], ids=['same-function', 'other-function'])
def test_value_review_no_longer_covers_a_second_call_on_the_same_line(tmp_path, other_function):
    root = _commit(tmp_path, VALUES)
    _start(root)
    _review(root, VALUE_NAME, 'Checked the single importer call.')
    _show_review(root, VALUE_NAME, 'reviewed, kept with the same evidence')
    source = VALUES['src/projects.ts']
    old = "return prisma.project.create({data: {id, sourceType: 'CSV_IMPORT'}});"
    if other_function:
        first = ' '.join(source.split())
        second = first.replace('importProject', 'repairProject').replace('CSV_IMPORT', 'UNDECLARED')
        edited = first + ' ' + second + '\n'
    else:
        edited = source.replace(old, old.removeprefix('return ') + ' ' + old.replace('CSV_IMPORT', 'UNDECLARED'))
    _write(root, {'src/projects.ts': edited})
    status, output = _static(root)
    assert status == 1 and 'red: values Project.sourceType' in output and 'UNDECLARED' in output, output
    _commit(root, message='Preserve both same-line calls in the next baseline')
    _start(root)
    _show_review(root, VALUE_NAME, 'review expired:')


def test_delete_review_expires_when_the_selector_import_changes(tmp_path):
    remove = "import { TARGET } from './target';\n" + DELETES['src/remove.ts'].replace('where: {id}', 'where: {id: TARGET}')
    root = _commit(tmp_path, {**DELETES, 'src/remove.ts': remove,
                              'src/target.ts': "export const TARGET = 'one';\n"})
    _start(root)
    _review(root, DELETE_NAME, 'Checked the explicitly selected row and the restricting child relation.')
    _show_review(root, DELETE_NAME, 'reviewed, kept with the same evidence')
    _commit(root, message='Keep the exact selector review at task start')
    _start(root)
    _write(root, {'src/target.ts': "export const TARGET = 'another';\n"})
    _assert_daily_expiry(root, DELETE_NAME, 'src/target.ts:TARGET')
    _commit(root, message='Select a different row')
    _start(root)
    _show_review(root, DELETE_NAME, 'review expired:')


def test_review_can_name_a_typescript_interface(tmp_path):
    source = '''\
        interface Event { severity: 'low' | 'high' }
        export function make(): Event {
          const event: Event = { severity: 'unknown' };
          return event;
        }
    '''
    root = _commit(tmp_path, {'src/events.ts': source})
    _start(root)
    finding = 'values:Event.severity'
    _review(root, finding, 'Checked the typed assignment and the separate interface declaration.')
    _show_review(root, finding, 'reviewed, kept with the same evidence')
    _commit(root, message='Keep the exact type review at task start')
    _start(root)
    _write(root, {'src/events.ts': source.replace("'high'", "'medium'")})
    _assert_daily_expiry(root, finding, 'src/events.ts:Event')


def test_pair_review_can_name_a_python_class(tmp_path):
    root = _commit(tmp_path, {'sample.py': '''\
        # flowguard: together PairRow.first PairRow.second
        class PairRow:
            def update(self):
                self.first = 'changed'
    '''})
    _start(root)
    finding = 'pair:PairRow.first>PairRow.second'
    _review(root, finding, 'Checked the class binding and the unpaired assignment.')
    _show_review(root, finding, 'reviewed, kept with the same evidence')


@pytest.mark.parametrize('duplicate', [False, True], ids=['changed-agreement', 'duplicate-agreement'])
def test_pair_review_expiry_names_a_separately_edited_registration(tmp_path, duplicate):
    root = _commit(tmp_path, PAIRS)
    _start(root)
    _review(root, PAIR_NAME, 'Checked the update-only registration and its historical writer.')
    _commit(root, message='Keep the exact pair review at task start')
    _start(root)
    source = PAIRS['src/owners.ts']
    edited = source.splitlines()[0] + '\n' + source if duplicate else source.replace(' on=update', '')
    _write(root, {'src/owners.ts': edited})
    _assert_daily_expiry(root, PAIR_NAME, 'src/owners.ts', expected_status=1 if duplicate else 0)


def test_new_review_family_does_not_accept_the_legacy_proof_version(tmp_path):
    root = _commit(tmp_path, VALUES)
    _start(root)
    _write(root, {'.flowguard/known.toml': f'''\
        [known.source-type]
        sites = ["src/projects.ts:importProject"]
        why = "The old workflow is still used."
        act = "reviewed"
        finding = "{VALUE_NAME}"
        evidence = "Checked the stored input."
        reviewed_at = "2026-12-12T00:00:00Z"
        fingerprint = "structure-v1:{'a' * 64}"
    '''})
    status, output = _static(root)
    assert status == 1 and 'needs an exact structural finding with complete review evidence' in output, output


def test_no_backlog_line_when_only_reviewed(tmp_path):
    root = _writer_project(tmp_path)
    finding = 'writers:Job.status'
    status, output = _static(root)
    assert status == 0 and '1 open structure issue' in output, output
    _review(root, finding, 'Checked the shared field and each historical writer.')
    _show_review(root, finding, 'reviewed, kept with the same evidence')
    notice = f'recorded: reviewed {finding}'

    for arguments in (('check', '--static'), ('check',)):
        status, output = _flowguard(root, *arguments)
        assert status == 0 and output.splitlines().count(notice) == 1, output
        assert 'standing backlog:' not in output and '[reviewed]' not in output and 'loosened:' not in output, output
    status, output = _static(root, '--all')
    assert status == 0 and f'{finding} 3 [reviewed]' in output, output

    _commit(root, message='Keep the reviewed writer decision in the next baseline')
    _start(root)
    known = root / '.flowguard/known.toml'
    raw = known.read_text(encoding='utf-8')
    known.write_text(raw.replace('while the old workflow is still in use', 'while the separate workers are in use'),
                     encoding='utf-8')
    status, output = _static(root)
    assert status == 0 and notice not in output and 'standing backlog:' not in output, output
