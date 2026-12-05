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
    lines, summary = _standing(output, structure=1, fallbacks=3)
    assert ': 0 red, 1 before;' in lines[0], output
    assert 'labels TYPE_LABELS' in lines[1] and lines[2:] == [summary], lines
    assert 'labels TYPE_LABELS' not in summary and 'missing columns' in summary, summary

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
