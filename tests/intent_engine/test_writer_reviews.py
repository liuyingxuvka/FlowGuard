"""Historical writer reviews require complete binding evidence and expire when that evidence changes."""

import json
import shutil
import tomllib

import pytest

from tests.intent_engine.test_static_check import _commit, _flowguard, _static, _write


FIELD = 'writers:Job.status'
SCHEMA = 'model Job {\n  id Int @id\n  status String\n}\n'
REVIEW_REASON = 'the members or their source evidence changed'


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


@pytest.fixture
def recorded_writer_review(tmp_path):
    root = _project(tmp_path)
    sibling = '\nexport function helpText(): string {\n  return "Job";\n}\n'
    _write(root, {
        'src/close.ts': _writer('close', 'close') + sibling,
        'legacy.py': '''\
            def read_amount(text):
                try:
                    return int(text)
                except ValueError:
                    return 0
        ''',
    })
    status, output = _flowguard(root, 'ledger', 'init')
    assert status == 0, output
    _commit(root, message='Record the existing writer and fallback inputs')
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output
    status, output = _static(root)
    assert status == 0 and '1 open structure issue (write Job.status)' in output, output
    assert '1 unreviewed legacy fallback' in output, output

    status, output = _review(root)
    assert status == 0, output
    catalog = root / '.flowguard/known.toml'
    raw = catalog.read_text(encoding='utf-8')
    (identifier, review), = tomllib.loads(raw)['known'].items()
    assert review['fingerprint'].startswith('structure-v1:')
    catalog.write_text(raw + '\n[known.import-hint]\n'
                       'sites = ["legacy.py:read_amount"]\n'
                       'why = "The input may omit amounts."\n'
                       'act = "leave"\n', encoding='utf-8')
    _commit(root, message='Record the active writer review and an independent matter')
    status, output = _flowguard(root, 'new-task')
    assert status == 0 and 'review expired' not in output, output
    return root, identifier, review


def _expiry_details(output):
    return [line for line in output.splitlines() if FIELD in line and 'review expired' in line]


def test_cold_new_task_previews_a_committed_expired_review(tmp_path):
    root = _project(tmp_path)
    status, output = _review(root)
    assert status == 0, output
    _commit(root, message='Record a valid review of the historical writers')
    _write(root, {'src/reopen.ts': _writer('reopen', 'restart')})
    _commit(root, message='Keep the revised writer at the next task baseline')

    flowguard = root / '.flowguard'
    assert not (flowguard / 'ledger.toml').exists()
    assert not (root / 'tests/test_flowguard_intent.py').exists()
    shutil.rmtree(flowguard / 'cache')
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output
    assert any(line.startswith('records: 1 review expired') for line in output.splitlines()), output
    assert '1 historical structure issue' in output, output


def test_expired_review_counted_once(recorded_writer_review):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root, identifier, review = recorded_writer_review
    cfg = load_config(root)

    def standing():
        receipt = cache.read_last(cfg, cache.STATIC)
        [snapshot] = [line for line in receipt['lines'] if line['name'] == 'standing backlog']
        return json.loads(snapshot['detail'][0])

    status, output = _static(root)
    assert status == 0 and 'open structure issue' not in output, output
    structure, legacy = standing()
    assert structure == [] and legacy['total'] == 1, (structure, legacy)

    _write(root, {'src/reopen.ts': _writer('reopen', 'restart')})
    for _ in range(2):
        status, output = _static(root)
        assert status == 0 and output.count('1 open structure issue (1 review expired)') == 1, output
        assert '1 unreviewed legacy fallback' in output, output
        assert len(_expiry_details(output)) == 1, output
        structure, current_legacy = standing()
        assert [name for name, _ in structure] == [FIELD] and current_legacy == legacy, (structure, current_legacy)

    status, saved = _flowguard(root, 'show', '--last', '--full')
    assert status == 0 and len(_expiry_details(saved)) == 1, saved
    assert REVIEW_REASON in saved and review['reviewed_at'][:10] in saved, saved
    for query in (FIELD, f'known.{identifier}'):
        status, exact = _flowguard(root, 'show', query)
        assert status == 0 and f'review expired: {REVIEW_REASON}' in exact, exact
        assert review['reviewed_at'] in exact and review['evidence'] in exact, exact

    status, brief = _flowguard(root, 'new-task')
    assert status == 0 and any(line.startswith('records: ') and '1 review expired' in line
                               for line in brief.splitlines()), brief

    _write(root, {'src/reopen.ts': _writer('reopen', 'reopen')})
    status, output = _static(root)
    assert status == 0 and 'review expired' not in output, output
    assert standing() == [[], legacy]

    (root / 'src/reopen.ts').unlink()
    status, output = _static(root)
    assert status == 0 and 'review expired' not in output, output
    assert standing() == [[], legacy]
    status, exact = _flowguard(root, 'show', FIELD)
    assert status == 0 and 'the structural finding is absent' in exact, exact


def test_review_expired_line_only_when_touched_or_all(recorded_writer_review):
    root, _, review = recorded_writer_review
    path = root / 'src/close.ts'
    path.write_text(path.read_text(encoding='utf-8').replace('return "Job";', 'return "Order";'), encoding='utf-8')
    status, daily = _static(root)
    assert status == 0 and '1 open structure issue (1 review expired)' in daily, daily
    assert not _expiry_details(daily), daily

    status, full = _static(root, '--all')
    assert status == 0 and len(_expiry_details(full)) == 1, full
    assert REVIEW_REASON in full and review['reviewed_at'][:10] in full, full
    assert not [line for line in full.splitlines() if line.strip().startswith(FIELD) and 'review expired' not in line], full

    _commit(root, message='Keep the sibling edit at the task baseline')
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output
    catalog = root / '.flowguard/known.toml'
    raw = catalog.read_text(encoding='utf-8')
    catalog.write_text(raw.replace('The input may omit amounts.', 'The import may omit amounts.'), encoding='utf-8')
    status, daily = _static(root)
    assert status == 0 and not _expiry_details(daily), daily

    catalog.write_text(raw.replace(review['why'], 'The separate entry points still handle different transitions.'),
                       encoding='utf-8')
    status, daily = _static(root)
    assert status == 0 and len(_expiry_details(daily)) == 1, daily


def test_deleted_review_member_in_an_edited_file_is_a_daily_touch(tmp_path):
    root = _project(tmp_path)
    _write(root, {'src/pause.ts': _writer('pause', 'pause')})
    _commit(root, message='Record a fourth historical writer')
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output
    status, output = _review(root)
    assert status == 0, output
    _commit(root, message='Record the review of all four writers')
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output

    _write(root, {'src/pause.ts': 'export function helper() { return 42; }\n'})
    status, daily = _static(root)
    assert status == 0 and len(_expiry_details(daily)) == 1, daily
    assert '1 open structure issue (1 review expired)' in daily, daily
    status, saved = _flowguard(root, 'show', '--last', '--full')
    assert status == 0 and 'src/pause.ts:pause' in saved, saved
