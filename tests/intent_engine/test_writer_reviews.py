"""Historical writer reviews require complete binding evidence and expire when that evidence changes."""

from tests.intent_engine._cli_fixture import report_slot
from contextlib import closing
import json
import shutil
import tomllib

import pytest

from tests.intent_engine.test_static_check import _commit, _flowguard, _static, _write


FIELD = 'writers:Job.status'
SCHEMA = 'model Job {\n  id Int @id\n  status String\n}\n'
REVIEW_REASON = 'the members or their source evidence changed'

# Minted with the original `known add --act reviewed` for the fixture below.
LEGACY_REVIEW = '''\
[known.writers-job-status]
sites = ["prisma/schema.prisma:Job.status", "src/close.ts:close", "src/hold.ts:hold", "src/reopen.ts:reopen"]
why = "Separate entry points implement different job transitions."
act = "reviewed"
finding = "writers:Job.status"
evidence = "Checked the status column binding and the scope of each writer."
reviewed_at = "2026-12-12T05:41:45Z"
fingerprint = "structure-v1:f860a10c1dae94b31597f6ec9362630fd8a2b1477898353fd7ddf0351eae5d10"
'''


def _writer(name, value):
    return (f'export function {name}(prisma: any, id: number) {{\n'
            f'  return prisma.job.update({{where: {{id}}, data: {{status: "{value}"}}}});\n}}\n')


def _review(root):
    return _flowguard(root, 'known', 'add', FIELD, '--act', 'reviewed', '--why',
                      'Separate entry points implement different job transitions.', '--evidence',
                      'Checked the status column binding and the scope of each writer.')


def _project(root, *, historical_writers=3, sources=()):
    files = {'prisma/schema.prisma': SCHEMA}
    for action in ('close', 'hold', 'reopen')[:historical_writers]:
        files[f'src/{action}.ts'] = _writer(action, action)
    files.update(sources)
    _commit(root, files)
    status, brief = _flowguard(root, 'new-task')
    assert status == 0, brief
    return root


def _assert_review_status(root, expected):
    status, output = _flowguard(root, 'show', FIELD)
    assert status == 0 and f'{FIELD}: {expected}' in output, output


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
    assert review['fingerprint'].startswith('structure-v2:')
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
    assert status == 0 and _expiry_details(output), output
    _write(root, {'src/reopen.ts': _writer('reopen', 'reopen'),
                  'prisma/schema.prisma': SCHEMA.replace('status String', 'status String @map("stored_status")')})
    status, output = _static(root, '--all')
    assert status == 0 and _expiry_details(output), output


def test_v1_review_still_matches(legacy_writer_review):
    root, _, _ = legacy_writer_review
    catalog = root / '.flowguard/known.toml'
    original = catalog.read_bytes()
    assert original.startswith(LEGACY_REVIEW.encode('utf-8'))
    _assert_review_status(root, 'reviewed, kept with the same evidence')
    assert catalog.read_bytes() == original


def test_v2_review_expires_on_new_writer_not_unrelated_edit(recorded_writer_review):
    root, _, _ = recorded_writer_review
    close = (root / 'src/close.ts').read_text(encoding='utf-8')
    _write(root, {
        'src/close.ts': ('// Display and writer declarations start on new lines.\n'
                         + close.replace('return "Job";', 'return "Order";')),
        'prisma/schema.prisma': SCHEMA.replace('  status String', '  title String?\n  status String'),
    })
    for _ in range(2):
        status, output = _static(root, '--all')
        assert status == 0 and f'{FIELD} 3 [reviewed]' in output and not _expiry_details(output), output

    _write(root, {'src/pause.ts': _writer('pause', 'pause')})
    status, output = _static(root, '--all')
    assert status == 0 and len(_expiry_details(output)) == 1, output


def test_v2_review_tracks_resolved_value_of_second_write_on_the_same_line(tmp_path):
    states = "export const JobState = { HELD: 'held' } as const;\nexport const TARGET = 7;\n"
    imports = "import { JobState, TARGET } from './states';\n"
    hold = (
        'export async function hold(prisma: any, id: number) {\n'
        "  await prisma.job.update({where: {id: TARGET}, data: {status: 'pending'}}); "
        'await prisma.job.update({where: {id}, data: {status: JobState.HELD}});\n}\n'
    )
    resume = _writer('resume', 'resume')
    root = _project(tmp_path, sources={'src/states.ts': states, 'src/hold.ts': imports + hold + resume})
    status, output = _review(root)
    assert status == 0, output
    _assert_review_status(root, 'reviewed, kept with the same evidence')

    _write(root, {'src/hold.ts': imports + resume + hold})
    _assert_review_status(root, 'reviewed, kept with the same evidence')

    for before, after in (("'held'", "'paused'"), ('TARGET = 7', 'TARGET = 8')):
        _write(root, {'src/states.ts': states.replace(before, after)})
        _assert_review_status(root, f'review expired: {REVIEW_REASON}')
        _write(root, {'src/states.ts': states})
        _assert_review_status(root, 'reviewed, kept with the same evidence')

    rebound = states.replace('const JobState =', 'let JobState: { readonly HELD: string } =')
    _write(root, {'src/states.ts': rebound + "JobState = { HELD: 'paused' };\n"})
    _assert_review_status(root, 'review expired: src/hold.ts:hold has a written value the map cannot prove')

    escaped = states + "Object.assign(JobState, { HELD: 'paused' });\n"
    _write(root, {'src/states.ts': escaped})
    _assert_review_status(root, 'review expired: src/hold.ts:hold has a written value the map cannot prove')

    _write(root, {'src/states.ts': states,
                  'src/start.ts': "import { JobState as States } from './states';\n"
                                  "Object.assign(States, { HELD: 'paused' });\n"})
    _assert_review_status(root, 'review expired: src/hold.ts:hold has a written value the map cannot prove')
    (root / 'src/start.ts').unlink()

    mutable_selector = states.replace('const TARGET =', 'let TARGET =') + '({TARGET} = {TARGET: 8});\n'
    _write(root, {'src/states.ts': mutable_selector})
    _assert_review_status(root, 'review expired: src/hold.ts:hold has a selector the map cannot prove')


@pytest.mark.parametrize(('prelude', 'operation', 'selector'), [
    ('const local = id + 1; ', 'update', '{id: local}'),
    ('', 'updateMany', "{AND: [{id}, {status: 'active'}]}"),
])
def test_v2_writer_review_refuses_unproved_selector(tmp_path, prelude, operation, selector):
    source = (f'export function hold(prisma: any, id: number) {{ {prelude}'
              f'return prisma.job.{operation}({{where: {selector}, data: {{status: "hold"}}}}); }}\n')
    root = _project(tmp_path, sources={'src/hold.ts': source})
    status, output = _review(root)
    assert status == 2 and 'src/hold.ts:hold has a selector the map cannot prove' in output, output
    assert not (root / '.flowguard/known.toml').exists()


def test_v2_review_tracks_database_enum_spelling_and_model_schema(tmp_path):
    schema = '''\
        enum Status {
          close
          hold
          reopen
          HELD @map("on  hold")
        }
        model Job {
          id Int @id
          status Status
          @@schema("jobs")
        }
    '''
    root = _project(tmp_path, sources={'prisma/schema.prisma': schema})
    status, output = _review(root)
    assert status == 0, output
    _assert_review_status(root, 'reviewed, kept with the same evidence')

    for before, after in (('"on  hold"', '"on hold"'), ('@@schema("jobs")', '@@schema("archive")')):
        _write(root, {'prisma/schema.prisma': schema.replace(before, after)})
        _assert_review_status(root, f'review expired: {REVIEW_REASON}')
        _write(root, {'prisma/schema.prisma': schema})
        _assert_review_status(root, 'reviewed, kept with the same evidence')


def test_v2_review_refuses_enum_outside_the_bound_schema(tmp_path):
    root = _project(tmp_path, sources={
        'prisma/schema.prisma': SCHEMA.replace('status String', 'status Status'),
        'prisma/unbound/status.prisma': 'enum Status {\n  close\n  hold\n  reopen\n}\n',
    })
    status, output = _review(root)
    assert status == 2 and 'the data field has no unique mapped enum definition' in output, output
    assert not (root / '.flowguard/known.toml').exists()


def test_cannot_issue_review_from_stale_writer_inventory(tmp_path):
    from flowguard.intent import sources
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    original_config = '[tool.flowguard]\nroots = ["src", "extra-imports"]\n'
    root = _project(tmp_path, sources={'pyproject.toml': original_config, 'extra-imports/.keep': ''})
    catalog = root / '.flowguard/known.toml'
    original = b'[known.display]\nsites = ["src/close.ts:close"]\nwhy = "Keep the display as it is."\nact = "leave"\n'
    catalog.write_bytes(original)
    cfg = load_config(root)
    with closing(build(root, roots=cfg.roots)) as graph:
        _write(root, {'pyproject.toml': '[tool.flowguard]\nroots = ["src"]\n'})
        with pytest.raises(ValueError, match='the import roots changed since the structural check read them'):
            sources.add_known(cfg, graph, FIELD, act='reviewed', why='Separate job transitions.',
                              evidence='Checked the field and the writers already in the source map.')
        assert catalog.read_bytes() == original
        _write(root, {'pyproject.toml': original_config})
        _write(root, {'src/pause.ts': _writer('pause', 'pause')})
        assert graph.con.execute('SELECT path FROM file WHERE path = ?', ('src/pause.ts',)).fetchone() is None
        with pytest.raises(ValueError, match=r'cannot review writers:Job\.status'):
            sources.add_known(cfg, graph, FIELD, act='reviewed', why='Separate job transitions.',
                              evidence='Checked the field and the writers already in the source map.')
    assert catalog.read_bytes() == original

    _commit(root, message='Record the additional writer before reviewing the current group')
    status, output = _flowguard(root, 'new-task')
    assert status == 0, output
    status, output = _review(root)
    assert status == 0, output
    recorded = tomllib.loads(catalog.read_text(encoding='utf-8'))['known']
    assert recorded['display'] == tomllib.loads(original.decode('utf-8'))['known']['display']
    assert 'src/pause.ts:pause' in recorded['writers-job-status']['sites']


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


def _recorded_writer_review(tmp_path, *, legacy=False):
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

    catalog = root / '.flowguard/known.toml'
    if legacy:
        catalog.write_bytes(LEGACY_REVIEW.encode('utf-8'))
    else:
        status, output = _review(root)
        assert status == 0, output
    raw = catalog.read_text(encoding='utf-8')
    (identifier, review), = tomllib.loads(raw)['known'].items()
    assert review['fingerprint'].startswith('structure-v1:' if legacy else 'structure-v2:')
    catalog.write_bytes((raw + '\n[known.import-hint]\n'
                         'sites = ["legacy.py:read_amount"]\n'
                         'why = "The input may omit amounts."\n'
                         'act = "leave"\n').encode('utf-8'))
    _commit(root, message='Record the active writer review and an independent matter')
    status, output = _flowguard(root, 'new-task')
    assert status == 0 and 'review expired' not in output, output
    return root, identifier, review


@pytest.fixture
def recorded_writer_review(tmp_path):
    return _recorded_writer_review(tmp_path)


@pytest.fixture
def legacy_writer_review(tmp_path):
    return _recorded_writer_review(tmp_path, legacy=True)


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
        receipt = report_slot(cfg, cache.STATIC)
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


def test_review_expired_line_only_when_touched_or_all(legacy_writer_review):
    root, _, review = legacy_writer_review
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
