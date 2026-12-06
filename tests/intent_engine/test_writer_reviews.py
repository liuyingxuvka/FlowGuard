"""A historical production writer can be reviewed only with complete binding evidence."""

import tomllib

import pytest

from tests.intent_engine.test_static_check import _commit, _flowguard, _static, _write


FIELD = 'writers:Job.status'
SCHEMA = 'model Job {\n  id Int @id\n  status String\n}\n'


def _writer(name, value):
    return (f'export function {name}(prisma: any, id: number) {{\n'
            f'  return prisma.job.update({{where: {{id}}, data: {{status: "{value}"}}}});\n}}\n')


def _review(root):
    return _flowguard(root, 'known', 'add', FIELD, '--act', 'reviewed', '--why',
                      'Separate entry points implement different job transitions.', '--evidence',
                      'Checked the status column binding and the scope of each writer.')


def _project(root, *, historical_writers=3):
    files = {'prisma/schema.prisma': SCHEMA}
    for action in ('close', 'hold', 'reopen')[:historical_writers]:
        files[f'src/{action}.ts'] = _writer(action, action)
    _commit(root, files)
    status, brief = _flowguard(root, 'new-task')
    assert status == 0, brief
    return root


def test_review_tracks_each_writer_and_the_schema_binding(tmp_path):
    root = _project(tmp_path)
    status, current = _flowguard(root, 'show', FIELD)
    assert status == 0 and f'{FIELD}: current structural finding' in current, current
    assert all(f'site src/{name}.ts:{name}' in current for name in ('close', 'hold', 'reopen')), current
    status, output = _static(root, '--all')
    assert status == 0 and FIELD in output, output
    status, ordinary = _static(root)
    assert status == 0 and '1 open structure issue (write Job.status)' in ordinary, ordinary

    status, output = _review(root)
    assert status == 0, output
    recorded = tomllib.loads((root / '.flowguard/known.toml').read_text(encoding='utf-8'))
    review, = recorded['known'].values()
    assert review['sites'] == ['prisma/schema.prisma:Job.status', 'src/close.ts:close', 'src/hold.ts:hold',
                                'src/reopen.ts:reopen']
    status, output = _static(root)
    assert status == 0 and '1 open structure issue' not in output, output
    status, output = _static(root, '--all')
    assert status == 0 and FIELD in output and 'reviewed' in output, output
    status, detail = _flowguard(root, 'show', '--last', '--full')
    assert status == 0 and 'Checked the status column binding and the scope of each writer.' in detail, detail

    opaque = ('export function dynamic(prisma: any, data: any) { return prisma.job.update({data}); }\n')
    _write(root, {'src/dynamic.ts': opaque})
    status, output = _static(root, '--all')
    assert status == 0 and FIELD in output, output
    status, ordinary = _static(root)
    assert status == 0 and '1 open structure issue' in ordinary, ordinary
    (root / 'src/dynamic.ts').unlink()

    _write(root, {'src/reopen.ts': _writer('reopen', 'restart')})
    status, output = _static(root, '--all')
    assert status == 0 and FIELD in output, output
    _write(root, {'src/reopen.ts': _writer('reopen', 'reopen'),
                  'prisma/schema.prisma': SCHEMA.replace('status String', 'status String @map("stored_status")')})
    status, output = _static(root, '--all')
    assert status == 0 and FIELD in output, output


@pytest.mark.parametrize(('path', 'contents', 'reason'), [
    ('src/unread.ts', 'export function unread( {x\n', 'not every production write can be checked'),
    ('src/dynamic.ts', 'export function dynamic(prisma: any, data: any) { return prisma.job.update({data}); }\n',
     'not every production write can be checked'),
    ('prisma/secondary.prisma', SCHEMA, 'no unique scalar binding'),
])
def test_uncovered_or_ambiguous_production_writes_cannot_be_reviewed(tmp_path, path, contents, reason):
    root = _project(tmp_path)
    _write(root, {path: contents})
    status, output = _review(root)
    assert status == 2 and reason in output, output
    assert not (root / '.flowguard/known.toml').exists()
    status, output = _static(root, '--all')
    assert status == 0 and FIELD in output, output


def test_crossing_the_writers_threshold_is_a_new_advisory_finding(tmp_path):
    root = _project(tmp_path, historical_writers=2)
    _write(root, {'src/reopen.ts': _writer('reopen', 'reopen')})
    status, output = _review(root)
    assert status == 2 and 'a member this task introduced' in output, output
    assert not (root / '.flowguard/known.toml').exists()
    status, output = _static(root, '--all')
    assert status == 0 and 'impact: no writers agreement for Job.status' in output, output
    status, ordinary = _static(root)
    assert status == 0 and 'standing backlog:' not in ordinary, ordinary
