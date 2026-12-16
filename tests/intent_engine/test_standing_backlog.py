"""A standing backlog describes the baseline through the ordinary runner routes."""
import re
import shutil

import pytest

from tests.intent_engine._cli_fixture import block
from tests.intent_engine.test_ledger import reviewed
from tests.intent_engine.test_session_finish import _pytest
from tests.intent_engine.test_static_check import LABELS, UNITS, _commit, _flowguard, _git, _write


PREFIX = 'before: standing backlog: '
TESTS = '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\npythonpath = ["."]\n'
LEGACY = '''\
def read_amount(text):
    try:
        return int(text)
    except Exception:
        return 0


def skip_old(work):
    try:
        work()
    except ValueError:
        pass


def tell_old(work):
    try:
        work()
    except RuntimeError as error:
        print(error)
'''
NEW_FALLBACK = '''


def new_silent_default(value):
    try:
        return int(value)
    except Exception:
        return 0
'''
UNIT_TEST = '''\
from legacy import read_amount


def fixture_lookup(values, key):
    try:
        return values[key]
    except LookupError:
        return None


def test_read_amount():
    assert read_amount('3') == 3
'''


@pytest.fixture
def backlog_project(tmp_path):
    root = _commit(tmp_path, {
        'pyproject.toml': TESTS,
        'src/a.ts': LABELS % ('TYPE_LABELS', 'Area'),
        'src/b.ts': LABELS % ('KIND_LABELS', 'Areas'),
        'prisma/schema.prisma': UNITS % ('sqlserver', '\n      code String'),
        'prisma/schema.sqlite.prisma': UNITS % ('sqlite', ''),
        'legacy.py': LEGACY,
        'tests/test_amount.py': UNIT_TEST,
        'docs/archive/old.py': LEGACY,
    })
    code, output = _flowguard(root, 'ledger', 'init')
    assert code == 0 and 'FlowGuard fallback ledger created:' in output, output
    _commit(root, message='Record the existing fallback baseline')
    shutil.rmtree(root / '.flowguard/cache')
    return root


def _run(root, route):
    if route == 'pytest':
        result = _pytest(root, 'tests/test_amount.py')
        assert not result.stderr, result.stderr
        return result.returncode, result.stdout
    return _flowguard(root, 'check', *(['--static'] if route == 'static' else []))


def _standing(output, *, structure, fallbacks):
    lines = block(output)
    standing = [line for line in lines[1:] if line.startswith(PREFIX)]
    assert len(standing) == 1, output
    [summary] = standing
    assert len(summary) <= 200, summary
    assert 'not blocking; flowguard check --static --all' in summary
    if structure:
        assert re.search(rf'\b{structure} open structure issues?\b', summary), summary
    else:
        assert 'open structure issue' not in summary, summary
    if fallbacks:
        assert re.search(rf'\b{fallbacks} unreviewed legacy fallbacks?\b', summary), summary
    else:
        assert 'unreviewed legacy fallback' not in summary, summary
    return lines, summary


# flowguard: rule standing-backlog
@pytest.mark.parametrize('first', ['pytest', 'static'])
def test_fresh_and_warm_checks_count_the_same_standing_backlog(backlog_project, first):
    root = backlog_project
    routes = [first, 'static' if first == 'pytest' else 'pytest', 'check']
    for route in routes:
        code, output = _run(root, route)
        assert code == 0, output
        lines, summary = _standing(output, structure=2, fallbacks=3)
        assert re.search(r': 0 red; ', lines[0]) and lines[1:] == [summary], output
        assert 'missing columns' in summary, summary
        assert 'fixture_lookup' not in output and 'archive/old.py' not in output, output
    assert not _git(root, 'status', '--porcelain'), output


# flowguard: rule standing-backlog
@pytest.mark.parametrize('route', ['pytest', 'static'])
def test_a_new_red_and_standing_backlog_share_the_same_run(backlog_project, route):
    root = backlog_project
    _write(root, {'legacy.py': LEGACY + NEW_FALLBACK})
    code, output = _run(root, route)
    assert code == 1, output
    lines, summary = _standing(output, structure=2, fallbacks=3)
    assert ': 1 red' in lines[0] and ', 1 before' not in lines[0], output
    [red] = [line for line in lines[1:] if line.startswith('red: ')]
    assert 'new_silent_default' in red and lines.index(red) < lines.index(summary), output


def test_touched_structure_is_listed_once_and_counts_shrink_after_repair_or_review(backlog_project):
    root = backlog_project
    _write(root, {'src/b.ts': (LABELS % ('KIND_LABELS', 'Areas')).replace("{ BU", "{ /* label copy */ BU")})
    code, output = _run(root, 'static')
    assert code == 0, output
    lines, summary = _standing(output, structure=2, fallbacks=3)
    assert ': 0 red, 1 before;' in lines[0], output
    assert lines[1:] == [summary], lines
    code, saved = _flowguard(root, 'show', '--last')
    assert code == 0 and any(line.startswith('before: labels TYPE_LABELS') for line in saved.splitlines()), saved
    assert 'missing columns' in summary, summary

    _write(root, {'src/b.ts': LABELS % ('KIND_LABELS', 'Area')})
    code, output = _run(root, 'static')
    assert code == 0, output
    lines, summary = _standing(output, structure=1, fallbacks=3)
    assert 'missing columns' in summary, summary
    assert re.search(r': 0 red; ', lines[0]), output

    _write(root, {'prisma/schema.sqlite.prisma': UNITS % ('sqlite', '\n      code String')})
    code, output = _run(root, 'static')
    assert code == 0, output
    _, summary = _standing(output, structure=0, fallbacks=3)
    assert '1 broad except' in summary and '1 substitute' in summary and '1 empty' in summary, summary

    reviewed(root, 'legacy.py:read_amount:Exception',
             'The first-run importer uses zero when the optional amount field cannot be read.')
    code, output = _run(root, 'static')
    assert code == 0, output
    _, summary = _standing(output, structure=0, fallbacks=2)
    assert '1 empty' in summary and 'broad except' not in summary and 'substitute' not in summary, summary


# flowguard: rule standing-backlog
def test_backlog_stays_absent_in_a_clean_project_and_when_no_ledger_is_installed(tmp_path):
    root = _commit(tmp_path, {
        'pyproject.toml': TESTS,
        'legacy.py': LEGACY,
        'tests/test_amount.py': UNIT_TEST,
    })
    for route in ('pytest', 'static', 'check'):
        code, output = _run(root, route)
        assert code == 0 and len(lines := block(output)) == 1 and ': 0 red; ' in lines[0], output
    assert not (root / '.flowguard/ledger.toml').exists()


def test_health_lists_ledger_entries_and_exact_details_without_a_saved_run(backlog_project):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = backlog_project
    cfg = load_config(root)
    assert not cache.read_runs(cfg)
    legacy_id = 'ledger:legacy:legacy.py:read_amount:Exception'
    status, current = _flowguard(root, 'show', legacy_id)
    assert status == 0 and f'finding {legacy_id}' in current, current
    assert 'open' in current and 'substitute' in current and 'at legacy.py:4' in current, current
    assert not cache.read_runs(cfg)

    status, inspection = _flowguard(root, 'check', '--static', '--all')
    assert status == 0 and len(inspection) <= 8000, inspection
    assert 'yours to change if your task is about it' not in inspection, inspection
    assert all(f'legacy.py:{name}' in inspection for name in ('read_amount', 'skip_old', 'tell_old')), inspection
    detail_status, complete = _flowguard(root, 'show', '--last', '--full')
    assert detail_status == 0 and f'finding {legacy_id}' in complete and 'at legacy.py:4' in complete, complete
    reason = 'The first-run importer uses zero when the optional amount field cannot be read.'
    reviewed(root, 'legacy.py:read_amount:Exception', reason)
    status, current = _flowguard(root, 'show', legacy_id)
    assert status == 0 and 'reviewed' in current and reason in current, current
    assert 'open' not in current, current


@pytest.mark.parametrize('historical', [True, False], ids=['historical', 'new-member'])
def test_exact_and_grouped_copy_guidance_offer_one_action(tmp_path, historical):
    preview, export = 'src/preview-total.ts', 'src/export-total.ts'
    source = '''
        export function bandTotal(items: number[], rate: number): number {
          let sum = 0;
          for (const item of items) {
            if (item > 10) { sum += item * rate; } else { sum += item; }
          }
          return Math.round(sum * 100) / 100;
        }
    '''
    other = {export: source.replace('> 10', '> 20')}
    files = {preview: source, **other} if historical else {preview: source}
    root = _commit(tmp_path, files)
    code, output = _flowguard(root, 'new-task')
    assert code == 0, output
    if not historical:
        _commit(root, other, message='Add another copy after the task starts')

    code, grouped = _flowguard(root, 'check', '--static', '--all')
    assert code == 0 and grouped.count('python -m flowguard known add ') == 1, grouped
    code, saved = _flowguard(root, 'show', '--last', '--full')
    assert code == 0 and saved.count('python -m flowguard known add ') == 1, saved
    code, exact = _flowguard(root, 'show', 'copies:bandTotal')
    assert code == 0 and exact.count('python -m flowguard known add ') == 1, exact

    if historical:
        assert 'copies:bandTotal *' in grouped and '--act reviewed' in grouped, grouped
        for output in (exact, saved):
            assert 'known add "copies:bandTotal" --act reviewed --why TEXT --evidence TEXT' in output, output
    else:
        assert 'the finding has a member this task introduced' in exact, exact
        for output in (grouped, exact, saved):
            assert 'known add copies:bandTotal --act ignore --why TEXT' in output, output
        code, output = _flowguard(root, 'known', 'add', 'copies:bandTotal', '--act', 'reviewed',
                                  '--why', 'Preview and export use separate thresholds.',
                                  '--evidence', 'Read both members and compared their thresholds.')
        assert code == 2 and 'the finding has a member this task introduced' in output, output
        assert not (root / '.flowguard/known.toml').exists()


def test_reviewed_copies_leave_the_inventory_and_only_changed_evidence_reopens(tmp_path):
    import tomllib

    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    text = ('export function {name}(items: number[], rate: number): number {{\n  let sum = 0;\n'
            '  for (const item of items) {{\n    if (item > {limit}) {{ sum += item * rate; }} else {{ sum += item; }}\n'
            '  }}\n  return Math.round(sum * 100) / 100;\n}}\n')
    copies = {f'src/copy{number}_{side}.ts': text.format(name=f'total{number}', limit=limit)
              for number in range(5) for side, limit in (('a', 10), ('b', 20))}
    root = _commit(tmp_path, copies)
    cfg = load_config(root)
    expected = {f'copies:total{number}' for number in range(5)}

    def standing():
        code, output = _flowguard(root, 'check', '--static', '--all')
        assert code == 0 and 'loosened:' not in output, output
        return {name for name, _ in cache.structure_summary(cfg)['backlog']}

    code, output = _flowguard(root, 'new-task')
    assert code == 0, output
    assert standing() == expected
    for name in sorted(expected):
        code, output = _flowguard(root, 'known', 'add', name, '--act', 'reviewed', '--why',
                                  'The reports have intentionally different ranges', '--evidence',
                                  'Compared the two price report inputs against their documented limits')
        assert code == 0 and 'review recorded for these exact members' in output, output
    assert standing() == set()

    catalog = root / '.flowguard/known.toml'
    records = tomllib.loads(catalog.read_text(encoding='utf-8'))['known']
    row = records['copies-total2']
    assert row['sites'] == ['src/copy2_a.ts:total2', 'src/copy2_b.ts:total2']
    assert row['fingerprint'].startswith('structure-v2:')
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', row['reviewed_at'])
    code, output = _flowguard(root, 'show', 'copies:total2')
    assert code == 0 and 'reviewed, kept with the same evidence' in output, output
    assert row['why'] in output and row['evidence'] in output and row['reviewed_at'] in output, output
    assert 'python -m flowguard known add ' not in output, output

    peer = 'src/copy2_b.ts'
    _write(root, {peer: '// Shift the declaration.\n' + copies[peer]
                        + '\nexport function reportTitle() { return "Price report"; }\n'})
    assert standing() == set()
    # JavaScript inserts a semicolon after the bare return. The leaf tokens still match.
    _write(root, {peer: copies[peer].replace('return Math.round', 'return\n  Math.round')})
    assert standing() == {'copies:total2'}
    _write(root, {peer: copies[peer].replace('sum += item * rate;', 'sum += (item * rate);')})
    assert standing() == {'copies:total2'}
    for query in ('known.copies-total2', 'copies:total2'):
        code, output = _flowguard(root, 'show', query)
        assert code == 0 and 'review expired: the members or their source evidence changed' in output, output
        assert '--act ignore' not in output, output

    # A missing or unreadable member invalidates the historical review without creating a catalog red.
    (root / peer).unlink()
    assert standing() == set()
    code, output = _flowguard(root, 'show', 'copies:total2')
    assert code == 0 and 'review expired: the structural finding is absent' in output, output
    _write(root, {peer: copies[peer]})
    assert standing() == set()

    _write(root, {peer: copies[peer].replace('sum += item * rate;', 'sum += (item * rate);')})
    code, output = _flowguard(root, 'known', 'add', 'copies:total2', '--act', 'reviewed', '--why',
                              'Rechecked the reports after a source-only edit', '--evidence', 'Read both current copies')
    assert code == 0 and 'known.copies-total2' in output, output
    updated = tomllib.loads(catalog.read_text(encoding='utf-8'))['known']
    assert updated['copies-total2']['fingerprint'] != row['fingerprint']
    assert {key: value for key, value in records.items() if key != 'copies-total2'} == {
        key: value for key, value in updated.items() if key != 'copies-total2'}
    assert standing() == set()

    _commit(root, message='Preserve legitimate structural reviews')
    raw = catalog.read_text(encoding='utf-8')
    _write(root, {'.flowguard/known.toml': raw.replace('different ranges', 'separate purposes')})
    assert standing() == set()
    catalog.unlink()
    assert standing() == expected


def test_review_requires_live_historical_evidence_and_never_waives_a_red(backlog_project):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = backlog_project
    finding = 'labels:src/a.ts:TYPE_LABELS'
    review = ['known', 'add', finding, '--act', 'reviewed', '--why', 'Short labels fit a compact screen',
              '--evidence', 'Read both display-specific tables']
    code, output = _flowguard(root, *review, '--site', 'src/a.ts:TYPE_LABELS')
    assert code == 2 and 'without --site' in output, output
    code, output = _flowguard(root, *review[:2], 'same:LOCK', *review[3:])
    assert code == 2 and 'exact structural finding' in output, output
    _write(root, {'src/b.ts': LABELS % ('KIND_LABELS', 'Ui Areas')})
    code, output = _flowguard(root, *review)
    assert code == 2 and 'this task introduced' in output, output
    _write(root, {'src/b.ts': LABELS % ('KIND_LABELS', 'Areas')})
    code, output = _flowguard(root, *review)
    assert code == 0 and 'src/a.ts:TYPE_LABELS, src/b.ts:KIND_LABELS' in output, output
    code, output = _flowguard(root, *review)
    assert code == 2 and 'already has an active review' in output, output

    _write(root, {'src/b.ts': '// An unrelated comment.\n' + LABELS % ('KIND_LABELS', 'Areas')
                              + '\nexport const screenTitle = "Settings";\n'})
    code, output = _flowguard(root, 'show', finding)
    assert code == 0 and 'reviewed, kept with the same evidence' in output, output

    normal = LABELS % ('KIND_LABELS', 'Areas')
    incomplete = "const OVERRIDES = { AREA: 'Areas by region' };\n" + normal.replace(' };', ', ...OVERRIDES };')
    _write(root, {'src/b.ts': incomplete})
    code, output = _flowguard(root, 'show', finding)
    assert code == 0 and 'review expired: the current label check cannot prove every table' in output, output
    code, output = _flowguard(root, *review)
    assert code == 2 and 'the current label check cannot prove every table' in output, output
    _write(root, {'src/b.ts': normal})

    for route in ('pytest', 'static', 'check'):
        code, output = _run(root, route)
        assert code == 0 and 'loosened:' not in output, output
        assert output.count(f'recorded: reviewed {finding}') == 1, output
        _, summary = _standing(output, structure=1, fallbacks=3)
        assert 'missing columns' in summary and 'TYPE_LABELS' not in summary, output

    _commit(root, message='Record the reviewed label group')
    code, output = _flowguard(root, 'new-task')
    assert code == 0, output
    code, output = _run(root, 'check')
    assert code == 0, output
    cfg = load_config(root)
    snapshot = cache.structure_summary(cfg)
    assert snapshot['backlog_reviews'] and snapshot['backlog_clean']
    assert cache.structure_inventory(cfg, baseline=cache.structure_baseline(snapshot)) is None

    _write(root, {'legacy.py': LEGACY + NEW_FALLBACK})
    code, output = _run(root, 'static')
    assert code == 1, output
    lines, _ = _standing(output, structure=1, fallbacks=3)
    assert any(line.startswith('red: ') and 'new_silent_default' in line for line in lines), output

    _write(root, {'legacy.py': LEGACY, 'src/b.ts': LABELS % ('KIND_LABELS', 'Areas by group')})
    _commit(root, message='Change one reviewed label and retain the historical fallback')
    assert _flowguard(root, 'new-task')[0] == 0
    code, output = _flowguard(root, 'show', finding)
    assert code == 0 and 'review expired: the members or their source evidence changed' in output, output


def test_legacy_label_review_still_uses_its_original_file_proof(tmp_path):
    labels = LABELS % ('KIND_LABELS', 'Areas')
    root = _commit(tmp_path, {'src/a.ts': LABELS % ('TYPE_LABELS', 'Area'), 'src/b.ts': labels})
    assert _flowguard(root, 'new-task')[0] == 0
    # Issued by the preceding checkout's known add command for these exact two files.
    record = (
        '[known.labels-src-a-ts-type_labels]\n'
        'sites = ["src/a.ts:TYPE_LABELS", "src/b.ts:KIND_LABELS"]\n'
        'why = "The compact view uses shorter labels"\n'
        'act = "reviewed"\n'
        'finding = "labels:src/a.ts:TYPE_LABELS"\n'
        'evidence = "Compared both label tables"\n'
        'reviewed_at = "2026-12-12T06:18:06Z"\n'
        'fingerprint = "structure-v1:78b558dda60cdc23394b4befbcda31e5c3b3378f3201ddcd3179aa27b50fd691"\n'
    )
    known = root / '.flowguard/known.toml'
    known.write_bytes(record.encode('utf-8'))
    finding = 'labels:src/a.ts:TYPE_LABELS'
    code, output = _flowguard(root, 'show', finding)
    assert code == 0 and 'reviewed, kept with the same evidence' in output, output

    _write(root, {'src/b.ts': '// An unrelated comment.\n' + labels})
    code, output = _flowguard(root, 'show', finding)
    assert code == 0 and 'review expired: the members or their source evidence changed' in output, output
    assert known.read_bytes() == record.encode('utf-8')


def test_review_append_preserves_the_catalog_when_encoding_fails(backlog_project, monkeypatch, capsys):
    import tomllib

    from flowguard.intent import cli, ledger

    root = backlog_project
    name = '.flowguard/known.toml'
    _write(root, {name: '[known.keep]\nsites = ["legacy.py:read_amount"]\nwhy = "historical importer"\nact = "leave"\n'})
    path = root / name
    original = path.read_bytes()
    evidence = 'Read both display-specific tables, including the DEL marker \x7f'
    add = ['known', 'add', 'labels:src/a.ts:TYPE_LABELS', '--act', 'reviewed', '--why',
           'Short labels fit a compact screen', '--evidence', evidence, '--id', 'control-labels']

    quote = ledger._quote
    with monkeypatch.context() as context:
        context.setattr(ledger, '_quote', lambda words: '"\x7f"' if words == evidence else quote(words))
        assert cli.main(['--root', str(root), *add]) == 2
    assert 'Illegal' in capsys.readouterr().err
    assert path.read_bytes() == original

    code, output = _flowguard(root, *add)
    assert code == 0, output
    persisted = path.read_bytes()
    assert b'\\u007f' in persisted and b'\x7f' not in persisted
    known = tomllib.loads(persisted.decode('utf-8'))['known']
    assert known['keep'] == tomllib.loads(original.decode('utf-8'))['known']['keep']
    assert known['control-labels']['evidence'] == evidence


# flowguard: rule standing-backlog
def test_vitest_keeps_one_standing_backlog_when_its_static_test_runs_or_is_filtered(vitest_home):
    from flowguard.intent.signals import MAP_CHECKS_NOT_RUN
    from tests.intent_engine.test_vitest_adapter import VITEST, _vitest

    root = _commit(vitest_home / 'standing-backlog', {
        'package.json': '{"name":"standing-backlog","type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}\n',
        'src/a.ts': LABELS % ('TYPE_LABELS', 'Area'),
        'src/b.ts': LABELS % ('KIND_LABELS', 'Areas'),
        'legacy.py': LEGACY,
        'tests/ready.test.mjs': 'import { expect, it } from "vitest";\n'
                                'it("reads an amount", () => expect(Number("3")).toBe(3));\n',
    })
    for args in (('init',), ('ledger', 'init')):
        code, output = _flowguard(root, *args)
        assert code == 0, output
    _commit(root, message='Wire Vitest and record the legacy baseline')
    shutil.rmtree(root / '.flowguard/cache')

    # The filtered task has no static receipt. Its inventory must describe the baseline
    # without reporting a new static-only failure as a failure of the filtered task.
    _write(root, {'legacy.py': LEGACY + NEW_FALLBACK})
    code, output = _vitest(root, vitest_home, 'tests/ready.test.mjs')
    assert code == 0, output
    lines, _ = _standing(output, structure=1, fallbacks=3)
    assert re.search(r': 0 red, 1 not compared; ', lines[0]), output
    assert sum(MAP_CHECKS_NOT_RUN in line for line in lines[1:]) == 1, output
    assert 'new_silent_default' not in output, output

    code, output = _vitest(root, vitest_home)
    assert code == 1, output
    lines, summary = _standing(output, structure=1, fallbacks=3)
    assert ': 1 red; ' in lines[0] and MAP_CHECKS_NOT_RUN not in output, output
    [red] = [line for line in lines[1:] if line.startswith('red: ')]
    assert 'new_silent_default' in red and lines.index(red) < lines.index(summary), output

    _write(root, {'legacy.py': LEGACY})
    code, output = _flowguard(root, 'known', 'add', 'labels:src/a.ts:TYPE_LABELS', '--act', 'reviewed', '--why',
                              'The smaller view abbreviates its labels', '--evidence', 'Read both label declarations')
    assert code == 0, output
    _commit(root, message='Preserve the review and set a clean warm scope')
    for args in (('new-task',), ('check', '--static')):
        code, output = _flowguard(root, *args)
        assert code == 0, output
    code, output = _vitest(root, vitest_home, 'tests/ready.test.mjs')
    assert code == 0 and MAP_CHECKS_NOT_RUN in output, output
    _standing(output, structure=0, fallbacks=3)

    _write(root, {'src/b.ts': '// A clarification outside the label table.\n' + LABELS % ('KIND_LABELS', 'Areas')})
    code, output = _vitest(root, vitest_home, 'tests/ready.test.mjs')
    assert code == 0 and MAP_CHECKS_NOT_RUN in output, output
    _standing(output, structure=0, fallbacks=3)

    _write(root, {'src/b.ts': LABELS % ('KIND_LABELS', 'Areas by group')})
    _commit(root, message='Update a real label and keep it as historical input')
    code, output = _flowguard(root, 'new-task')
    assert code == 0 and '1 review expired' in output, output
    code, output = _vitest(root, vitest_home, 'tests/ready.test.mjs')
    assert code == 0 and MAP_CHECKS_NOT_RUN in output, output
    _standing(output, structure=1, fallbacks=3)
