"""Owners, copies and static leads (round 20, fixed examples 6, 8, 10, 11, 14 and 18).

Each project commits its baseline first; the working-tree edit is what `check` and pytest report.
The KWP copies come from `tests/fixtures/kwp_rounding` (sources and line numbers in its README).
"""
from tests.intent_engine._cli_fixture import report_slot
from pathlib import Path
import os
import re
import subprocess
import sys
import textwrap

import pytest

from tests.intent_engine import _cli_fixture
from tests.intent_engine._cli_fixture import display_text as _text

from flowguard import __version__
from flowguard.intent import anchors, signals

SOURCE = str(Path(__file__).resolve().parents[2])
KWP = Path(__file__).resolve().parents[1] / 'fixtures/kwp_rounding'
KWP_PATH = '[tool.pytest.ini_options]\npythonpath = ["Step1/src", "Step2/src", "Step2", "Step3/src", "Step6a", "."]\n'


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, text=True, timeout=20).stdout


def _project(root, files, *, pyproject='[tool.pytest.ini_options]\npythonpath=["."]\ntestpaths=["tests"]\n'):
    for name, text in {'.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\n', 'pyproject.toml': pyproject, **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip() if name.endswith('.py') else text, encoding='utf-8')
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture baseline')
    return root


def _kwp(root):
    files = {str(path.relative_to(KWP).with_suffix('')): path.read_text(encoding='utf-8') for path in KWP.rglob('*.py.txt')}
    for name, text in {'.gitignore': '.flowguard/cache/\n__pycache__/\n', 'pyproject.toml': KWP_PATH, **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')
    return root


def _commit(root, message='fixture baseline'):
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', message)


def test_static_map_memo_keeps_live_document_authority_and_rejects_stale_map(tmp_path, monkeypatch, capsys):
    from contextlib import closing
    from flowguard.intent import cache, health, owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    _project(tmp_path, {'app.py': 'def limit(): return 3\n', 'SPEC.md': 'At most three days.\n',
                        '.flowguard/rules.toml': '''[rule.limit]
text = "At most three days."
source = 'doc SPEC.md "At most three days."'
'''}, pyproject='[tool.flowguard]\nauthority_docs = ["SPEC.md"]\nexclude = ["SPEC.md"]\n')
    cfg = load_config(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    with closing(build(tmp_path, workers=1)) as graph:
        index = anchors.collect(graph)
        cold = owners.static_findings(cfg, graph, index, base, memo=False)
        assert owners.static_findings(cfg, graph, index, base) == cold
        assert cache.map_memo(graph, 'static_map_findings')['stages']
        copied, calls = health.copies, []

        def capture(*args, **kwargs):
            calls.append(1)
            return copied(*args, **kwargs)

        monkeypatch.setattr(health, 'copies', capture)
        assert owners.static_findings(cfg, graph, index, base) == cold
        assert not calls
        with graph.con:
            cache.put_meta(graph.con, 'static_map_findings', b'broken memo')
        assert owners.static_findings(cfg, graph, index, base) == cold and calls
        assert 'cannot read static_map_findings map reuse data' in capsys.readouterr().err
        calls.clear()
        (tmp_path / 'SPEC.md').write_text('At most seven days.\n', encoding='utf-8')
        current = owners.static_findings(cfg, graph, index, base)
        assert not calls
        assert current == owners.static_findings(cfg, graph, index, base, memo=False)
        assert any(issue.name == 'source:rule.limit' and issue.fresh for issue in current.issues)
        source = tmp_path / 'app.py'
        original_time = source.stat()
        source.write_text('def limit(): return 7\n')
        os.utime(source, ns=(original_time.st_atime_ns, original_time.st_mtime_ns))
        calls.clear()
        owners.static_findings(cfg, graph, index, base)
        assert calls, 'a stale map handle must not return the saved owner decisions'


def test_writer_groups_reuse_independent_fields_and_keep_two_distant_writers(tmp_path, monkeypatch):
    from contextlib import closing
    from flowguard.intent import health, owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    def writer(label):
        return (f'from model import Item\n\ndef set_value_{label}(item: Item):\n    item.value = 1\n\n'
                f'def set_reserve_{label}(item: Item):\n    item.reserve = 2\n')

    files = {'model.py': 'class Item:\n    value: int\n    reserve: int\n'}
    paths = ['outer/write.py', 'middle/write.py', 'distant/write.py']
    files.update({path: writer(label) for path, label in zip(paths, ('a', 'b', 'c'))})
    _project(tmp_path, files)
    cfg = load_config(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    with closing(build(tmp_path, workers=1)) as graph:
        initial = health.writers(owners.Change(cfg, graph, base), anchors.collect(graph), reuse=True)
    assert {issue.name for issue in initial.issues} == {'writers:Item.value', 'writers:Item.reserve'}
    group, computed = health._writer_group, []

    def capture(name, *args):
        computed.append(name)
        return group(name, *args)

    monkeypatch.setattr(health, '_writer_group', capture)
    (tmp_path / paths[0]).write_text(files[paths[0]] + '\ndef another_value(item: Item):\n    item.value = 3\n')
    with closing(build(tmp_path, workers=1)) as graph:
        index = anchors.collect(graph)
        actual = health.writers(owners.Change(cfg, graph, base), index, reuse=True)
        assert computed == ['Item.value']
        assert actual == health.writers(owners.Change(cfg, graph, base), index)
    [issue] = [issue for issue in actual.issues if issue.name == 'writers:Item.value']
    assert issue.files == set(paths) and {ident.rpartition(':')[2] for ident in issue.fresh} == {'another_value'}


def _pytest(root):
    bootstrap = ('import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; '
                 'raise SystemExit(pytest.main(sys.argv[1:]))')
    return subprocess.run([sys.executable, '-c', bootstrap, SOURCE, '-q', '-p', 'flowguard.intent.plugin'], cwd=root,
                          capture_output=True, text=True, timeout=60, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))


def _check(root, *options, before_main=''):
    result = subprocess.run([sys.executable, '-c', _cli_fixture._BOOT, SOURCE, 'unused-marker', before_main,
                             '--root', str(root), 'check', *options], cwd=root, capture_output=True, text=True,
                            timeout=120, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    return result.returncode, _text(result)


def _block(text):
    """The FlowGuard block of a check's output: its first line and the lines after it of the block's shapes (stderr's
    notices and the observed pytest command follow it)."""
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if re.match(r'FlowGuard \d+\.\d+ \(', line))
    block = [lines[start]]
    for line in lines[start + 1:]:
        if not _cli_fixture.SHAPE.match(line):
            break
        block.append(line)
    return block


def _lines(text, prefix='lead: '):
    return [line for line in text.splitlines() if line.startswith(prefix)]


def _compact_impact(text, *paths):
    [line] = _lines(text, 'impact: ')
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    summary, overflow, detail = line.rpartition('... more: ')
    assert overflow and detail == 'python -m flowguard show --last', text
    assert signals._width(line, paths) <= 200, line
    return line, summary


def _facts(text, file='policy.py'):
    import ast
    source = textwrap.dedent(text).lstrip()
    return anchors.source_facts(ast.parse(source), source, file[:-3], file)


def test_check_reuses_completed_sealed_answers_and_invalidates_transitive_sources(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = _project(tmp_path, {
        'policy.py': '''
            # flowguard: same FEE ref
            def policy(amount: int) -> int:
                return amount + 2
        ''',
        'elsewhere/__init__.py': '',
        'elsewhere/export.py': '''
            from rates.bridge import adjust
            # flowguard: same FEE
            def fees(amount: int) -> int:
                return adjust(amount)
        ''',
        'third.py': '''
            # flowguard: same FEE
            def third(amount: int) -> int:
                return amount + 2
        ''',
        'rates/__init__.py': '',
        'rates/bridge.py': 'from rates.costs import ADD\ndef adjust(x): return x + ADD\n',
        'rates/costs.py': 'ADD = 2\n',
    })
    leaf = root / 'rates/costs.py'
    leaf.write_text('ADD = 3\n', encoding='utf-8')
    track = '''
from flowguard.intent import calibration
from flowguard.intent.runtime import Runtime

native, sealed = calibration.execute_many, Runtime.evaluate_sealed
def seen_native(root, requests):
    print('observed native requests')
    return native(root, requests)
def seen_sealed(self, *args, **kwargs):
    if self.proof is not None:
        print('evaluated a sealed answer')
    return sealed(self, *args, **kwargs)
calibration.execute_many, Runtime.evaluate_sealed = seen_native, seen_sealed
'''
    code, first = _check(root, before_main=track)
    assert code == 1 and 'observed native requests' in first and 'evaluated a sealed answer' in first, first
    assert any(line.startswith('red: same FEE:') and all(site in line for site in ('policy.py:policy', 'third.py:third', 'export.py:fees'))
               for line in _block(first)), first
    cfg = load_config(root)
    stored = cache.sealed_copy_results(cfg)['FEE']
    assert {(old, path) for old, path, _ in stored['proof']['files']} >= {
        (False, 'rates/bridge.py'), (True, 'rates/bridge.py'), (False, 'rates/costs.py'), (True, 'rates/costs.py'),
    }
    code, second = _check(root, before_main=track)
    assert code == 1 and 'observed native requests' in second and 'evaluated a sealed answer' not in second, second
    assert _block(first)[1:] == _block(second)[1:], (first, second)

    # This representation-only helper edit leaves the same anchor bytes and native witness values. Its changed
    # content still invalidates the previously validated proof of the sealed answers.
    (root / 'rates/bridge.py').write_text('from rates.costs import ADD\ndef adjust(x): return ADD + x\n', encoding='utf-8')
    code, changed = _check(root, before_main=track)
    assert code == 1 and 'observed native requests' in changed and 'evaluated a sealed answer' in changed, changed
    updated = cache.sealed_copy_results(cfg)['FEE']
    assert updated['identity'] == stored['identity'] and updated['proof'] != stored['proof']
    code, full = _check(root, before_main=track + '\nfrom flowguard.intent import cache\ncache.sealed_copy_results = lambda cfg: {}\n')
    assert code == 1 and 'evaluated a sealed answer' in full and _block(changed)[1:] == _block(full)[1:], (changed, full)


# ---- comments ----------------------------------------------------------------------------------------

def test_owner_comments_name_a_reference_copy_or_a_field_with_its_writers():
    facts = _facts('''
        # flowguard: same ROUND ref
        def owner(value: float) -> int:
            return int(value)
        # flowguard: same ROUND
        def copy(value: float) -> int:
            return int(value)
        # flowguard: writers hires.reserved shop/store.py:reserve,shop/store.py:release
        # flowguard: writers hires shop/store.py:reserve
    ''')
    rows = [(row['kind'], row['name'], row['qual'], row['owner'], tuple(row['writers'])) for row in facts['anchors']]
    assert rows == [('sensor', 'ROUND', 'owner', True, ()), ('sensor', 'ROUND', 'copy', False, ()),
                    ('owner', 'hires.reserved', '', False, ('shop/store.py:reserve', 'shop/store.py:release'))]
    assert [issue['message'] for issue in facts['anchor_issues']] == [
        'writers needs Table.column (or Model.field) and its functions: writers Table.column f,path:g']
    ts = anchors.foreign_owners('// flowguard: writers Employee.organizationalUnitId transferEmployee\n',
                                'typescript/a.ts', 'a.ts')
    assert [(row['kind'], row['name'], tuple(row['writers']), row['line']) for row in ts['anchors']] == [
        ('owner', 'Employee.organizationalUnitId', ('typescript/a.ts:transferEmployee',), 1)]


def test_one_judgment_has_one_owner():
    facts = _facts('''
        # flowguard: same ROUND ref
        def first(value: float) -> int:
            return int(value)
        # flowguard: same ROUND ref
        def second(value: float) -> int:
            return int(value)
    ''')
    index = anchors._index([anchors._anchor(row) for row in facts['anchors']], [])
    assert [issue.code for issue in index.issues] == ['owner', 'owner']
    assert 'keep one reference' in index.issues[0].message and 'policy.py:1' in index.issues[0].message


def test_a_projection_is_written_without_a_colon():
    facts = _facts('''
        # flowguard: same ELIGIBLE -> result[0]
        def first(days: int):
            return days <= 3, 'why'
        # flowguard: same ELIGIBLE -> result.ok
        def second(days: int):
            return days
        # flowguard: same BAD -> result()
        def bad(days: int):
            return days
    ''')
    projections = [(row['name'], row['projection'], row['output'], row['output_type']) for row in facts['anchors']]
    assert projections == [('ELIGIBLE', 'result[0]', '', ''), ('ELIGIBLE', 'result.ok', '', '')]
    assert [issue['message'] for issue in facts['anchor_issues']] == ["invalid same anchor syntax: 'BAD -> result()'"]
    first = anchors._anchor(facts['anchors'][0])
    assert anchors.project(first, (False, 'why')) is False


def test_an_output_declaration_keeps_its_colon():
    facts = _facts('''
        # flowguard: same ELIGIBLE(days: day) -> allowed: bool
        def first(days: int) -> bool:
            return days <= 3
    ''')
    row = facts['anchors'][0]
    assert (row['output'], row['output_type'], row['projection'], tuple(row['issues'])) == ('allowed', 'bool', '', ())


def test_copies_took_their_different_parameters_at_the_task_start_by_the_baselines_facts():
    """Review of 5.1 (FT2 open 2 and 4): the finding of copies that take different parameters is old where the copies
    took these parameters at the task start, whatever else the change edits in their file, and this change's where it
    adds or changes a copy's parameters, its mark or its mapping; without a baseline none is old. Every runner reads
    it from `anchors.parameters_then`; a copy's file the change leaves alone is read as now, a touched one at the
    baseline (`then`)."""
    source = """
        # flowguard: same SCOPE
        def can_view(user, project):
            return True
        # flowguard: same SCOPE
        def visible(user, projects):
            return projects
        def third(user, projects):
            return projects
    """
    index = anchors._index([anchors._anchor(row) for row in _facts(source)['anchors']], [])
    rows = _facts(source)['anchors']
    def judged(then_source, touched=('policy.py',)):
        then = _facts(then_source).get('anchors', ())
        return anchors.parameters_then(index, set(touched), lambda file: then)
    assert judged(source, touched=()) == {'SCOPE'}                     # a file the change leaves alone
    assert judged(source + '        x = 1\n') == {'SCOPE'}            # another line of the copies' file
    assert judged(source.replace('projects):', 'items):')) == set()   # a copy took another parameter there
    assert judged(source.replace('# flowguard: same SCOPE\n        def visible', 'def visible')) == set()   # no mark
    assert judged(source.replace('# flowguard: same SCOPE\n        def visible',
                                 '# flowguard: same SCOPE(user=user, project=projects)\n        def visible')) == set()
    assert judged('') == set()                                         # a file the change adds
    assert anchors.parameters_then(index, set(), None) == set()        # no baseline
    # copies that take the same parameters have no such finding
    same = anchors._index([anchors._anchor(row) for row in rows if row['qual'] != 'can_view'], [])
    assert anchors.parameters_then(same, set(), lambda file: rows) == set()


def test_parameters_correspond_only_by_name_unless_the_copy_writes_its_mapping(tmp_path):
    source = '''
        # flowguard: same ELIGIBLE ref
        def owner(days: int) -> bool:
            return days <= 3
        # flowguard: same ELIGIBLE
        def copy(overdue_days: int) -> bool:
            return overdue_days <= 4
    '''
    index = anchors._index([anchors._anchor(row) for row in _facts(source)['anchors']], [])
    # one red for the group, which names each copy's parameters, its fact and its step apart (a rule bound to the
    # anchor states the fact with its own step); a Python copy keeps the mapping it can write
    assert [(issue.code, issue.message, issue.step) for issue in index.issues] == [
        ('parameters', 'policy.py:owner(days): bool and policy.py:copy(overdue_days): bool take different parameters',
         'check whether these are copies of one decision, then correct the code or the marks')]
    assert index.issues[0].stated == ('same anchor ELIGIBLE: policy.py:owner(days): bool and policy.py:copy(overdue_days): '
                                      'bool take different parameters')
    assert index.issues[0].detail == ('parameters correspond only by name: write # flowguard: same ELIGIBLE(days=<its '
                                      'parameter>) above policy.py:copy if it is a copy of policy.py:owner',)
    mapped = source.replace('# flowguard: same ELIGIBLE\n', '# flowguard: same ELIGIBLE(days=overdue_days)\n')
    facts = _facts(mapped)
    copy = anchors._anchor(facts['anchors'][1])
    assert [(p.name, p.alias, p.source) for p in copy.parameters] == [('days', 'overdue_days', 'overdue_days')]
    assert not anchors._index([anchors._anchor(row) for row in facts['anchors']], []).issues
    # check compares copies no test ran on their current code: copies this change touches are its own (D24)
    _project(tmp_path, {'policy.py': mapped.replace('overdue_days <= 4', 'overdue_days <= 3')})
    (tmp_path / 'policy.py').write_text(textwrap.dedent(mapped).lstrip(), encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 1 and _lines(text, 'red: same ELIGIBLE: on ') == [
        'red: same ELIGIBLE: on days=4: the reference policy.py:owner returns False, policy.py:copy returns True '
        '-> make policy.py:copy agree with the reference'], text


def test_math_is_not_grey_and_representatives_include_halves_and_non_finite_values(tmp_path):
    source = '''
        import math
        from math import floor, isfinite


        # flowguard: same ROUND ref
        def away(value: float) -> int:
            if not isfinite(value):
                raise ValueError("finite only")
            return floor(value + 0.5) if value >= 0.0 else math.ceil(value - 0.5)


        # flowguard: same ROUND
        def up(value: float) -> int:
            if not math.isfinite(value):
                raise ValueError("finite only")
            return math.floor(value + 0.5)
    '''
    # check compares copies no test ran on their current code: copies this change touches are its own (D24)
    _project(tmp_path, {'rounding.py': source.replace('return math.floor(value + 0.5)\n', 'return floor(value + 0.5) if value >= 0.0 else math.ceil(value - 0.5)\n')})
    (tmp_path / 'rounding.py').write_text(textwrap.dedent(source).lstrip(), encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 1 and _lines(text, 'red: same ROUND: on ') == [
        'red: same ROUND: on value=-0.5: the reference rounding.py:away returns -1, rounding.py:up returns 0 '
        '-> make rounding.py:up agree with the reference'], text
    assert 'not proved pure' not in text and 'import is unresolved' not in text, text
    from flowguard.intent import cells
    assert {-2.5, -0.5, 0.5, 2.5}.issubset(cells.representatives(cells.Kind('float')))
    assert any(value != value for value in cells.representatives(cells.Kind('float')))


# ---- fixed example 6 ---------------------------------------------------------------------------------

def test_fixed_6_copies_with_different_return_forms_are_compared_through_their_projections(tmp_path):
    policy = _project(tmp_path, {'policy.py': '''
        from dataclasses import dataclass


        @dataclass(frozen=True)
        class Answer:
            ok: bool
            why: str


        # flowguard: same ELIGIBLE -> result[0]
        def eligible(days: int):
            return days <= 3, 'within the window'


        # flowguard: same ELIGIBLE(days=overdue_days) -> result.ok
        def preview(overdue_days: int) -> Answer:
            return Answer(overdue_days <= 3, 'preview')
    ''', 'tests/test_case.py': '''
        from policy import eligible, preview
        def test_native():
            assert eligible(0)[0]
            assert preview(0).ok
    '''}) / 'policy.py'
    agreed = _pytest(tmp_path)
    assert agreed.returncode == 0 and not re.search(r'^red: same ', _text(agreed), re.M), _text(agreed)
    policy.write_text(policy.read_text(encoding='utf-8').replace('overdue_days <= 3', 'overdue_days <= 5'), encoding='utf-8')
    result = _pytest(tmp_path)
    text = _text(result)
    # Native pytest still passes. The tuple projection is available, while the dataclass leaves the agreement unverified.
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    line, = _cli_fixture.block(result)[1:]
    assert 'ELIGIBLE (policy.py:16)' in line and 'unverified agreements or checks' in line, text
    shown = _cli_fixture.last(tmp_path)
    assert 'its result is a dataclass (Answer), not JSON data' in shown, shown
    assert 'policy.py:16 preview uses unavailable binding Answer' in shown, shown


# ---- T5 (R99): copies no test reached say nothing unless this change edits or marks one -------------------

WEEKS_CHART = """
import datetime


def iso_week_number(day: datetime.date) -> int:
    return day.isocalendar()[1]


# flowguard: same ISO_WEEKS_IN_YEAR
def weeks_in_year(year: int) -> int:
    return iso_week_number(datetime.date(year, 12, 28))


def granularity_for_span(days: int) -> str:
    if days <= 14:
        return 'DAY'
    return 'WEEK' if days <= 90 else 'MONTH'
"""
WEEKS_CONTROLS = """
import datetime


# flowguard: same ISO_WEEKS_IN_YEAR
def iso_weeks(year: int) -> int:
    return 53 if datetime.date(year, 12, 31).isocalendar()[1] == 53 else 52
"""
WEEKS_OF = "import datetime\n\n\ndef weeks_of(year: int) -> int:\n    return datetime.date(year, 12, 28).isocalendar()[1]\n"


def test_copies_no_test_reached_say_nothing_until_this_change_edits_or_marks_one(tmp_path):
    """Planning Tool's ISO weeks in Python: no test calls the copies, so pytest has no input to compare them on. A run
    does not push that old matter on every task (R99); a change that edits a copy or writes its mark still hears it."""
    root = _project(tmp_path, {'planning/chart.py': WEEKS_CHART, 'planning/controls.py': WEEKS_CONTROLS,
                               'planning/weeks.py': WEEKS_OF, 'planning/__init__.py': '', 'tests/test_span.py': """
        from planning.chart import granularity_for_span
        def test_span():
            assert granularity_for_span(3) == 'DAY'
    """})
    chart = root / 'planning/chart.py'
    line = ('not compared: ISO_WEEKS_IN_YEAR (chart.py:9) (unverified agreements or checks) '
            '-> run their tests or check these items')
    def said():
        result = _pytest(root)
        assert result.returncode == 0 and '1 passed' in result.stdout, _text(result)
        return _cli_fixture.block(result)[1:]
    assert said() == []                                   # no change
    chart.write_text(textwrap.dedent(WEEKS_CHART).lstrip().replace('days <= 14', 'days <= 15'), encoding='utf-8')
    assert said() == []                                   # an edit beside a copy is no edit of it
    chart.write_text(textwrap.dedent(WEEKS_CHART).lstrip().replace('year, 12, 28', 'year, 12, 27 + 1'), encoding='utf-8')
    assert said() == [line]
    chart.write_text(textwrap.dedent(WEEKS_CHART).lstrip(), encoding='utf-8')
    (root / 'planning/weeks.py').write_text(WEEKS_OF.replace('def weeks_of', '# flowguard: same ISO_WEEKS_IN_YEAR\ndef weeks_of'),
                                            encoding='utf-8')
    assert said() == [line]                                # a new mark on a function the change leaves as it was


WEEK_CHART = """
import datetime


# flowguard: same ISO_WEEK_NUMBER
def iso_week_number(day: datetime.date) -> int:
    return day.isocalendar()[1]


def granularity_for_span(days: int) -> str:
    if days <= 14:
        return 'DAY'
    return 'WEEK' if days <= 90 else 'MONTH'
"""
WEEK_TOOLBAR = """
import datetime


# flowguard: same ISO_WEEK_NUMBER
def week_of(day: datetime.date) -> int:
    thursday = day + datetime.timedelta(days=3 - day.weekday())
    return (thursday - datetime.date(thursday.year, 1, 1)).days // 7 + 1
"""


def test_copies_a_test_reached_only_with_dates_say_nothing_until_this_change_edits_one(tmp_path):
    """U3's open list (R99): a test calls one ISO week copy with a `datetime.date`, which is no JSON input, so the copies
    are never compared, and pytest said `no recorded JSON inputs` on every run. It says so when this change edits a
    copy, and check --all lists it."""
    root = _project(tmp_path, {'planning/chart.py': WEEK_CHART, 'planning/toolbar.py': WEEK_TOOLBAR,
                               'planning/__init__.py': '', 'tests/test_weeks.py': """
        import datetime
        from planning.chart import granularity_for_span, iso_week_number
        def test_weeks():
            assert iso_week_number(datetime.date(2026, 1, 1)) == 1 and granularity_for_span(3) == 'DAY'
    """})
    chart, toolbar = root / 'planning/chart.py', root / 'planning/toolbar.py'
    def said():
        result = _pytest(root)
        assert result.returncode == 0 and '1 passed' in result.stdout, _text(result)
        return _cli_fixture.block(result)[1:]
    assert said() == []                                   # no change
    chart.write_text(textwrap.dedent(WEEK_CHART).lstrip().replace('days <= 14', 'days <= 15'), encoding='utf-8')
    assert said() == []                                   # an edit beside a copy
    code, text = _check(root, '--all')
    assert code == 0 and _block(text)[1:] == [
        'not compared: same ISO_WEEK_NUMBER (chart.py:5) (unverified agreements or checks) '
        '-> run the agreement tests or review these copies'], text
    chart.write_text(textwrap.dedent(WEEK_CHART).lstrip(), encoding='utf-8')
    toolbar.write_text(textwrap.dedent(WEEK_TOOLBAR).lstrip().replace('// 7 + 1', '// 7 + 2 - 1'), encoding='utf-8')
    line, = said()                                       # an edit of a copy
    assert 'ISO_WEEK_NUMBER (toolbar.py:5)' in line and 'unverified agreements or checks' in line, line
    assert 'ISO_WEEK_NUMBER (chart.py:5)' not in line, line
    shown = _cli_fixture.last(root)
    assert 'not compared: ISO_WEEK_NUMBER (planning/chart.py:5)' in shown, shown
    assert 'argument day: date is not JSON data' in shown, shown
    assert 'no recorded JSON inputs' in shown and 'ran in project tests' not in shown, shown


DELIVERY_COPIES = """
    # flowguard: same DELIVERY_WINDOW
    def due(value, passthrough=False):
        return value if passthrough else value == 'late'

    # flowguard: same DELIVERY_WINDOW
    def preview(value, passthrough=False):
        return value if passthrough else value == 'late'
"""


def test_a_copy_called_only_with_non_json_arguments_is_named_once(tmp_path):
    """Review of 7.0 (U5): this change edits `due`, and the only test calls it with an argument that is no JSON data, so
    the copies have no recorded JSON input. 7.0 named `due` twice (`DELIVERY_WINDOW (policy.py:2), DELIVERY_WINDOW
    (policy.py:2)`): its own line of the refused call and the group's `no recorded JSON inputs` line, shown at its first
    copy. Now due's own line also says the group's reason and the group's line names only the copy without one, so
    each copy is one item, its reasons its own. When both copies are called so, the group adds no line."""
    _project(tmp_path, {'policy.py': DELIVERY_COPIES, 'tests/test_policy.py': """
        from policy import due
        def test_due():
            assert due(object()) is False
    """})
    (tmp_path / 'policy.py').write_text(textwrap.dedent(DELIVERY_COPIES).lstrip().replace(
        "value == 'late'", "'late' == value", 1), encoding='utf-8')
    result = _pytest(tmp_path)
    text = _text(result)
    assert result.returncode == 0 and '1 passed' in result.stdout, text
    block = _cli_fixture.block(result)
    assert block[1:] == ['not compared: DELIVERY_WINDOW (policy.py:2), DELIVERY_WINDOW (policy.py:6) '
                         '(unverified agreements or checks) -> run their tests or check these items'], text
    assert ': 0 red, 2 not compared;' in block[0], block
    assert _cli_fixture.unchecked(tmp_path) == {
        'DELIVERY_WINDOW (policy.py:2)': ['argument value: object is not JSON data', 'no recorded JSON inputs'],
        'DELIVERY_WINDOW': ['no recorded JSON inputs']}, _cli_fixture.last(tmp_path)
    shown = _cli_fixture.last(tmp_path).splitlines()
    at = shown.index('not compared: DELIVERY_WINDOW -> not a failure')
    assert shown[at + 1:at + 3] == ['    no recorded JSON inputs', '    at policy.py:6'], shown
    assert '    1: argument value: object is not JSON data (policy.py:2)' in shown, shown

    (tmp_path / 'tests/test_policy.py').write_text(
        'from policy import due, preview\n\ndef test_due():\n    assert due(object()) is preview(object()) is False\n',
        encoding='utf-8')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, _text(result)
    assert _cli_fixture.block(result)[1:] == ['not compared: DELIVERY_WINDOW (policy.py:2), DELIVERY_WINDOW (policy.py:6) '
                                              '(unverified agreements or checks) -> run their tests or check these items']
    assert _cli_fixture.unchecked(tmp_path) == {
        f'DELIVERY_WINDOW (policy.py:{line})': ['argument value: object is not JSON data', 'no recorded JSON inputs']
        for line in (2, 6)}, _cli_fixture.last(tmp_path)


# ---- round 22 F1: a same-name red names every copy's answer and chooses none -------------------------------

def _copies(*bounds, owner=False):
    """limits.py: one LIMIT copy per bound (`days <= bound`), at lines 2, 7, 12, ...; the first is the owner."""
    names = ('chart', 'calendar', 'report')
    return '\n\n'.join(f'# flowguard: {"same LIMIT ref" if owner and not index else "same LIMIT"}\n'
                       f'def {names[index]}(days: int) -> bool:\n    return days <= {bound}\n'
                       for index, bound in enumerate(bounds))


REACHES_CHART = {'tests/test_limits.py': '''
    from limits import chart
    def test_chart():
        assert chart(1)
'''}


def _same_name_red(root, source):
    (root / 'limits.py').write_text(source, encoding='utf-8')
    result = _pytest(root)
    text = _text(result)
    assert result.returncode == 1, text
    lines = _cli_fixture.block(result)
    return [line for line in lines if line.startswith('red: same LIMIT')], lines


def test_three_same_name_copies_are_counted_by_answer_and_the_red_does_not_choose_the_right_one(tmp_path):
    # 4.2 told the AI to change the copy the test reached (`让 chart 和同名副本一致`), here one of the two that
    # agree: done as written, it copies the odd one's answer. The red counts the answers and leaves the choice.
    _project(tmp_path, {'limits.py': _copies(3, 3, 3), **REACHES_CHART})
    red, text = _same_name_red(tmp_path, _copies(3, 3, 4))
    assert red == ['red: same LIMIT: on days=4: limits.py:chart and limits.py:calendar return False, limits.py:report returns True '
                   '-> decide which copy is right, then make the others agree'], text


def test_two_same_name_copies_are_one_answer_each_and_an_owner_stays_the_reference(tmp_path):
    _project(tmp_path, {'limits.py': _copies(3, 3), **REACHES_CHART})
    red, text = _same_name_red(tmp_path, _copies(4, 3))
    # one each: no side is the larger one, and the step names no copy to change
    assert red == ['red: same LIMIT: on days=4: limits.py:chart returns True, limits.py:calendar returns False '
                   '-> decide which copy is right, then make the other agree'], text
    # The owner is the reference its copies follow: the copy changes, also when the test reaches the owner
    # (4.2 then said `让 chart 和同名副本一致`, the owner after its copy).
    red, text = _same_name_red(tmp_path, _copies(3, 4, owner=True))
    assert red == ['red: same LIMIT: on days=4: the reference limits.py:chart returns False, limits.py:calendar returns True '
                   '-> make limits.py:calendar agree with the reference'], text


def _checked_red(root, source):
    (root / 'limits.py').write_text(source, encoding='utf-8')
    code, text = _check(root)
    assert code == 1, text
    return sorted(line for line in text.splitlines() if line.startswith('red')), text


def test_check_sends_a_changed_copy_back_to_the_owner_and_counts_every_copys_answer(tmp_path):
    # Round 22 F1 review: with the owner chart among the copies left as they were, check said `→ 一起改，或改成调用
    # report`, the owner after its copy; its comparison listed chart ↔ report only, `F → T` read as the change, and
    # named no owner.
    _project(tmp_path, {'limits.py': _copies(3, 3, 3, owner=True)})
    red, text = _checked_red(tmp_path, _copies(3, 3, 4, owner=True))
    # one red per member (D30): the same-name red covers the changed copy, no changed-alone red repeats it
    assert red == ['red: same LIMIT: on days=4: the reference limits.py:chart and limits.py:calendar return False, limits.py:report returns True '
                   '-> make limits.py:report agree with the reference'], text
    # The owner changed: its copies follow it.
    red, text = _checked_red(tmp_path, _copies(4, 3, 3, owner=True))
    assert red == ['red: same LIMIT: on days=4: the reference limits.py:chart returns True, limits.py:calendar and limits.py:report return False '
                   '-> make limits.py:calendar, limits.py:report agree with the reference'], text


def test_check_names_the_owner_when_it_changed_with_a_copy_and_a_third_copy_stayed(tmp_path):
    # Round 22 F1, second review: chart (the owner) and calendar changed, report did not. The red took the first
    # anchored function, calendar, and sent both back ("让 calendar、chart 回到原来的行为"), while the same-name red of
    # the same check sent report to the owner.
    _project(tmp_path, {'limits.py': _copies(3, 3, 3, owner=True)})
    red, text = _checked_red(tmp_path, _copies(4, 4, 3, owner=True))
    assert red == ['red: same LIMIT: on days=4: the reference limits.py:chart and limits.py:calendar return True, limits.py:report returns False '
                   '-> make limits.py:report agree with the reference'], text


def test_check_leaves_the_choice_between_copies_when_none_is_the_owner(tmp_path):
    _project(tmp_path, {'limits.py': _copies(3, 3, 3)})
    red, text = _checked_red(tmp_path, _copies(3, 3, 4))
    assert red == ['red: same LIMIT: on days=4: limits.py:chart and limits.py:calendar return False, limits.py:report returns True '
                   '-> decide which copy is right, then make the others agree'], text


def test_same_value_norule_reported_by_all(tmp_path):
    # The ordinary test observes one Boolean input. The complete check must still try the other one.
    reference = '# flowguard: same QUOTE ref\ndef live_quote(enabled: bool) -> int:\n    return 1 if enabled else 0\n'
    peer = reference.replace('QUOTE ref', 'QUOTE').replace('live_quote', 'export_quote')
    test = 'from checkout import live_quote\n\ndef test_disabled():\n    assert live_quote(False) == 0\n'
    _project(tmp_path, {'checkout.py': reference, 'exporter.py': peer, 'tests/test_quote.py': test})
    agreeing = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    exporter = tmp_path / 'exporter.py'
    exporter.write_text(peer.replace('return 1', 'return 2'), encoding='utf-8')
    _git(tmp_path, 'add', 'exporter.py')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'Diverge on True')

    def disagreements(output):
        return [line for line in output.splitlines() if line.startswith(('before: same QUOTE ', 'red: same QUOTE:'))]

    result = _pytest(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout and not disagreements(result.stdout), _text(result)
    code, text = _check(tmp_path)
    assert code == 0 and not disagreements(text), text

    witness = ('on enabled=True: the reference checkout.py:live_quote returns 1, exporter.py:export_quote returns 2 '
               '-> make exporter.py:export_quote agree with the reference')
    code, text = _check(tmp_path, '--all')
    before = ['before: same QUOTE disagreed at task start ' + witness]
    assert code == 0 and 'test_disabled PASSED' in text and disagreements(text) == before, text
    shown = _cli_fixture.last(tmp_path)
    assert disagreements(shown) == before, shown

    code, text = _check(tmp_path, '--all', '--base', agreeing)
    red = ['red: same QUOTE: ' + witness]
    assert code == 1 and disagreements(text) == red, text

    # An interrupted test batch still leaves a genuine difference that only source inputs reach.
    conftest = tmp_path / 'conftest.py'
    conftest.write_text('def pytest_runtest_logreport(report):\n'
                        '    if report.nodeid.endswith("::test_disabled") and report.when == "teardown":\n'
                        '        raise RuntimeError("project teardown hook failed")\n', encoding='utf-8')
    code, text = _check(tmp_path, '--all', '--base', agreeing)
    assert code == 1 and 'run ended early (exit 3)' in text and disagreements(text) == red, text
    assert disagreements(_cli_fixture.last(tmp_path)) == red
    conftest.unlink()

    # When the project tests also observe the mismatch, report that pair only once.
    (tmp_path / 'tests/test_quote.py').write_text(test + '    assert live_quote(True) == 1\n', encoding='utf-8')
    code, text = _check(tmp_path, '--all', '--base', agreeing)
    assert code == 1 and disagreements(text) == red, text

    exporter.write_text(peer, encoding='utf-8')
    code, text = _check(tmp_path, '--all', '--base', agreeing)
    assert code == 0 and not disagreements(text), text


@pytest.mark.parametrize('broader_first', [True, False], ids=['broader-first', 'broader-last'])
def test_check_all_does_not_repeat_a_pair_inside_a_broader_same_finding(tmp_path, broader_first):
    reference = '# flowguard: same QUOTE ref\ndef live_quote(enabled: bool) -> int:\n    return 0\n'
    export = reference.replace('QUOTE ref', 'QUOTE').replace('live_quote', 'export_quote')
    preview = reference.replace('QUOTE ref', 'QUOTE').replace('live_quote', 'preview_quote')
    test = 'from checkout import live_quote\n\ndef test_enabled():\n    assert live_quote(True) == 0\n'
    _project(tmp_path, {'checkout.py': reference, 'exporter.py': export, 'preview.py': preview,
                        'tests/test_quote.py': test})
    export_value, preview_value = ('0 if enabled else 1', '1') if broader_first else ('1', '1 if enabled else 0')
    (tmp_path / 'exporter.py').write_text(export.replace('return 0', f'return {export_value}'), encoding='utf-8')
    (tmp_path / 'preview.py').write_text(preview.replace('return 0', f'return {preview_value}'), encoding='utf-8')

    code, text = _check(tmp_path, '--all')
    assert code == 1 and 'test_enabled PASSED' in text, text
    witnesses = [line for line in _block(text) if line.startswith('red: same QUOTE:')]
    assert len(witnesses) == (1 if broader_first else 2), text
    assert 'enabled=False' in witnesses[0] and 'exporter.py:export_quote' in witnesses[0], text
    assert 'preview.py:preview_quote' in witnesses[0 if broader_first else 1], text
    assert sum('exporter.py:export_quote' in line for line in witnesses) == 1, text
    assert sum('preview.py:preview_quote' in line for line in witnesses) == 1, text
    if not broader_first:
        assert 'enabled=True' in witnesses[1], text
    shown = _cli_fixture.last(tmp_path)
    assert [line for line in shown.splitlines() if line.startswith('red: same QUOTE:')] == witnesses, shown


def test_check_all_leaves_ask_open_when_same_disagreement_cannot_be_classified(tmp_path):
    reference = ('# flowguard: same QUOTE ref\ndef live_quote(enabled: bool) -> int:\n'
                 '    if enabled:\n        raise RuntimeError("quote unavailable")\n    return 0\n')
    export = reference.replace('QUOTE ref', 'QUOTE').replace('live_quote', 'export_quote')
    test = 'from checkout import live_quote\n\ndef test_disabled():\n    assert live_quote(False) == 0\n'
    known = ('[known.quote]\nsites = ["checkout.py:live_quote", "exporter.py:export_quote"]\n'
             'why = "The enabled quote needs a decision."\nact = "ask"\n'
             'ask = "Which enabled quote is right?"\nfinding = "same:QUOTE"\n')
    _project(tmp_path, {'checkout.py': reference, 'exporter.py': export, 'tests/test_quote.py': test,
                        '.flowguard/known.toml': known})
    guard = '    if enabled:\n        raise RuntimeError("quote unavailable")\n    return 0'
    (tmp_path / 'checkout.py').write_text(reference.replace(guard, '    return 1 if enabled else 0'), encoding='utf-8')
    (tmp_path / 'exporter.py').write_text(export.replace(guard, '    return 2 if enabled else 0'), encoding='utf-8')

    code, text = _check(tmp_path, '--all')
    assert code == 0 and 'test_disabled PASSED' in text, text
    block = _block(text)
    assert any(line.startswith('known: known.quote') and 'Which enabled quote is right?' in line for line in block), text
    assert not any(line.startswith(('known fixed?: known.quote', 'red: same QUOTE:')) for line in block), text
    shown = _cli_fixture.last(tmp_path)
    assert 'baseline comparison unavailable' in shown and 'current copies disagree' in shown, shown

    (tmp_path / 'tests/test_quote.py').write_text(test + '    assert live_quote(True) == 1\n', encoding='utf-8')
    code, text = _check(tmp_path, '--all')
    assert code == 0 and 'known: known.quote' in text and 'known fixed?: known.quote' not in text, text
    shown = _cli_fixture.last(tmp_path)
    assert len([line for line in _lines(shown, 'not compared: ') if 'QUOTE' in line]) == 1, shown
    assert 'baseline comparison unavailable; current copies disagree' in shown, shown


def test_check_all_retains_the_peer_pair_only_observed_by_pytest(tmp_path):
    reference = '# flowguard: same QUOTE ref\ndef live_quote(enabled: bool) -> float:\n    return 0.0\n'
    export = reference.replace('QUOTE ref', 'QUOTE').replace('live_quote', 'export_quote')
    preview = reference.replace('QUOTE ref', 'QUOTE').replace('live_quote', 'preview_quote')
    test = 'from exporter import export_quote\n\ndef test_disabled():\n    assert export_quote(False) == 0.0\n'
    _project(tmp_path, {'checkout.py': reference, 'exporter.py': export, 'preview.py': preview,
                        'tests/test_quote.py': test})
    (tmp_path / 'checkout.py').write_text(reference.replace('return 0.0', 'return 0.0 if enabled else 1e999'),
                                          encoding='utf-8')
    (tmp_path / 'exporter.py').write_text(export.replace('return 0.0', 'return 1.0 if enabled else 0.0'),
                                          encoding='utf-8')
    (tmp_path / 'preview.py').write_text(preview.replace('return 0.0', 'return 0.0 if enabled else 1.0'),
                                         encoding='utf-8')

    code, text = _check(tmp_path, '--all')
    assert code == 1 and 'test_disabled PASSED' in text, text
    witnesses = [line for line in _block(text) if line.startswith('red: same QUOTE:')]
    assert len(witnesses) == 2, text
    disabled = next((line for line in witnesses if 'enabled=False' in line), '')
    assert 'exporter.py:export_quote returns 0.0' in disabled, text
    assert 'preview.py:preview_quote returns 1.0' in disabled and 'checkout.py:live_quote' not in disabled, text
    enabled = next((line for line in witnesses if 'enabled=True' in line), '')
    assert 'checkout.py:live_quote' in enabled and 'exporter.py:export_quote returns 1.0' in enabled, text
    shown = _cli_fixture.last(tmp_path)
    assert [line for line in shown.splitlines() if line.startswith('red: same QUOTE:')] == witnesses, shown


@pytest.mark.parametrize('observed', [False, True])
def test_check_all_retains_both_ages_of_the_same_pair_in_one_comparison(tmp_path, observed):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    ref = '# flowguard: same RATE ref\ndef quote(fast: bool) -> int:\n    return 0\n'
    peer = '# flowguard: same RATE\ndef export(fast: bool) -> int:\n    return 0 if fast else 1\n'
    body = 'assert quote(True) == quote(False) == 0' if observed else 'assert 2 + 2 == 4'
    test = f'from live import quote\n\ndef test_invoice():\n    {body}\n'
    _project(tmp_path, {'live.py': ref, 'batch.py': peer, 'tests/test_invoice.py': test})
    (tmp_path / 'batch.py').write_text(peer.replace('0 if', '2 if'), encoding='utf-8')

    code, text = _check(tmp_path, '--all')
    assert code == 1 and 'test_invoice PASSED' in text, text
    expected = [('red', 'same RATE: on fast=True: the reference live.py:quote returns 0, batch.py:export returns 2'),
                ('before', 'same RATE disagreed at task start on fast=False: the reference live.py:quote returns 0, '
                 'batch.py:export returns 1')]
    assert [s.partition(' -> ')[0] for s in _block(text) if s.startswith(('red: same RATE:', 'before: same RATE '))] == [
        f'{kind}: {message}' for kind, message in expected], text
    saved = report_slot(load_config(tmp_path), cache.REPO)
    assert [(s['kind'], s['text']) for s in saved['lines'] if s['name'] == 'same:RATE'] == expected


def test_check_all_keeps_old_and_new_disagreements_of_the_same_pair(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    reference = '# flowguard: same QUOTE ref\ndef live_quote(status: str) -> int:\n    return 0\n'
    peer = (
        '# flowguard: same QUOTE\ndef export_quote(status: str) -> int:\n'
        '    if status.startswith("vip") and status.endswith("legacy"):\n        return 1\n'
        '    return 0\n'
    )
    test = ('from checkout import live_quote\n\ndef test_legacy_quote():\n'
            '    assert live_quote("vip-legacy") == 0\n')
    _project(tmp_path, {'checkout.py': reference, 'exporter.py': peer, 'tests/test_quote.py': test})
    new_branch = '    if status == "fresh":\n        return 2\n'
    (tmp_path / 'exporter.py').write_text(peer.replace('    if status.startswith', new_branch + '    if status.startswith'),
                                          encoding='utf-8')

    code, text = _check(tmp_path, '--all')
    assert code == 1 and 'test_legacy_quote PASSED' in text, text
    expected = [
        ('red', "same QUOTE: on status='fresh': the reference checkout.py:live_quote returns 0, "
                'exporter.py:export_quote returns 2'),
        ('before', "same QUOTE disagreed at task start on status='vip-legacy': the reference "
                   'checkout.py:live_quote returns 0, exporter.py:export_quote returns 1'),
    ]
    step = 'make exporter.py:export_quote agree with the reference'
    assert [line for line in _block(text) if line.startswith(('red: same QUOTE:', 'before: same QUOTE '))] == [
        f'{kind}: {line} -> {step}' for kind, line in expected], text

    receipt = report_slot(load_config(tmp_path), cache.REPO)
    lines = [line for line in receipt['lines'] if line['name'] == 'same:QUOTE']
    assert [(line['kind'], line['text']) for line in lines] == expected, receipt
    assert all(line['function'] == 'checkout.py:live_quote|exporter.py:export_quote'
               and line['step'] == step for line in lines), receipt


KNOWN_LIMIT = (
    '[known.limit]\nsites = ["limits.py:chart", "limits.py:calendar"]\nwhy = "the copies disagree at 4"\nact = "ask"\n'
    'ask = "which limit is right?"\nfinding = "same:LIMIT"\n')


def test_check_says_known_fixed_for_same_name_copies_it_compared_and_found_agreeing(tmp_path):
    # D24: check runs the same-name copies no test reached on their current code. Copies that already disagreed and
    # that this change leaves alone say nothing; once they agree, the known entry naming their disagreement may be
    # fixed, as a pytest session or a vitest run that compared every copy says it (`ran`).
    _project(tmp_path, {'limits.py': _copies(3, 4), '.flowguard/known.toml': KNOWN_LIMIT})
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [], text
    (tmp_path / 'limits.py').write_text(_copies(3, 3), encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [
        'known fixed?: known.limit: copies of LIMIT now agree -> the owner has not answered known.limit: if this change settles it, say so in your report'], text


KNOWN_LABELS = (
    '[known.labels]\nsites = ["policy.py:due", "policy.py:preview"]\nwhy = "the copies disagree on zz"\nact = "leave"\n'
    'finding = "same:LABEL"\n')


def test_copies_whose_recording_stopped_never_read_a_known_disagreement_as_fixed(tmp_path):
    """Review of the 7.0 candidate: the copies disagree on 'zz' and a known entry leaves that on purpose. A test calls
    due with 20 distinct strings, then 'zz': the hook has recorded its twenty inputs, so 'zz' is neither recorded nor
    compared. The copies agree on every compared input, and the entry read `copies of LABEL now agree` (`ran`). Now it
    stays `known`, as where 'zz' is compared; with five strings before 'zz' the two runs agree."""
    source = """
        # flowguard: same LABEL
        def due(value):
            return value

        # flowguard: same LABEL
        def preview(value):
            return 'other' if value == 'zz' else value
    """
    test = """
        from policy import due

        def test_labels():
            for index in range(COUNT):
                assert due(f'a{index}') == f'a{index}'
            assert due('zz') == 'zz'
    """
    for count in (5, 20):
        root = tmp_path / str(count)
        root.mkdir()
        _project(root, {'policy.py': source, '.flowguard/known.toml': KNOWN_LABELS,
                        'tests/test_labels.py': test.replace('COUNT', str(count))})
        policy = root / 'policy.py'
        policy.write_text(policy.read_text().replace('    return value\n', '    return (value)\n', 1), encoding='utf-8')
        result = _pytest(root)
        block = _block(_text(result))
        assert result.returncode == 0 and not [line for line in block if line.startswith('known fixed?')], block
        assert [line for line in block if line.startswith('known: known.labels')], block


# Round 22 F1, second review: chart is the owner, report already differs from it at days=3 (`days < 3`), and this
# task changes calendar only (`days <= 4`). The red named the first copy that differs and listed report with the
# owner on that input (`2 份得 F（负责人 limits.py:2 chart、limits.py:12 report）`); 4.2.0 named both.
def _split_copies(calendar):
    """`_copies(3, calendar, 3, owner=True)` with report at `days < 3`."""
    source = _copies(3, calendar, 3, owner=True)
    return source[:source.rindex('days <= 3')] + 'days < 3\n'


# report already differs at days=3; calendar newly differs at days=4. check compares the copies no test reached as
# pytest compares them, each input with the baseline too (design 4.5): the old pair is before, the new one red.
SPLIT_RED = ['red: same LIMIT: on days=4: the reference limits.py:chart and limits.py:report return False, limits.py:calendar '
             'returns True -> make limits.py:calendar agree with the reference']
SPLIT_BEFORE = ['before: same LIMIT disagreed at task start on days=3: the reference limits.py:chart and limits.py:calendar return True, '
                'limits.py:report returns False -> there at task start; yours to change if your task is about it']


def test_check_names_every_copy_that_differs_from_the_owner_on_its_own_input(tmp_path):
    _project(tmp_path, {'limits.py': _split_copies(3)})
    red, text = _checked_red(tmp_path, _split_copies(4))
    assert [line for line in red if line.startswith('red: same LIMIT: on ')] == SPLIT_RED, text
    assert [line for line in text.splitlines() if line.startswith('before: same LIMIT')] == SPLIT_BEFORE, text
    assert len(red) == 1, text          # the same-name red covers the changed calendar: no changed-alone red besides


def test_pytest_names_every_copy_that_differs_from_the_owner_on_its_own_input(tmp_path):
    _project(tmp_path, {'limits.py': _split_copies(3), **REACHES_CHART})
    red, text = _same_name_red(tmp_path, _split_copies(4))
    # report already differs at days=3; calendar newly differs at days=4. The old pair cannot hide the new one.
    assert red == ['red: same LIMIT: on days=4: the reference limits.py:chart and limits.py:report return False, limits.py:calendar '
                   'returns True -> make limits.py:calendar agree with the reference'], text
    assert [line for line in text if line.startswith('before: same LIMIT')] == [
        'before: same LIMIT disagreed at task start on days=3: the reference limits.py:chart and limits.py:calendar return True, '
        'limits.py:report returns False -> there at task start; yours to change if your task is about it'], text


# ---- fixed examples 10 and 11: the KWP rounding copies ---------------------------------------------------

def test_fixed_10_the_unchanged_kwp_look_alikes_of_a_registered_owner_get_no_line(tmp_path):
    _commit(_kwp(tmp_path))
    owner = tmp_path / 'Step1/src/kwp_step1/matlab_fallbacks.py'
    lines = owner.read_text(encoding='utf-8').splitlines(True)
    assert lines[13] == '\n' and lines[14].startswith('def matlab_round(')
    lines[13] = '# flowguard: same MATLAB_ROUND ref\n'
    owner.write_text(''.join(lines), encoding='utf-8')
    code, text = _check(tmp_path)
    # Copy discovery compares the look-alikes of the reference: copies the baseline already had, and look-alikes
    # that are no diverged copy, are no finding (only a diverged copy, or a copy this change adds, is one).
    assert code == 0 and _block(text)[1:] == [], text


def test_fixed_11_three_changed_unregistered_copies_give_only_their_not_compared_line(tmp_path):
    _kwp(tmp_path)
    fixed = {}
    for relative, floor in (('Step1/src/kwp_step1/matlab_fallbacks.py', 'floor'), ('Step3/src/kwp_step3/technology.py', 'math.floor'),
                            ('Step10/step10_baublock_progress_maps.py', 'math.floor')):
        path = tmp_path / relative
        fixed[relative] = path.read_text(encoding='utf-8')
        # The pre-1da8721 bodies are reconstructed (README): the unchanged copies' floor(x + 0.5).
        before, count = re.subn(r'(    """.*?"""\n)    number = float\(value\)\n.*?\n(?=\n|\Z)',
                                lambda match: match.group(1) + f'    return int({floor}(float(value) + 0.5))\n', fixed[relative], count=1, flags=re.S)
        assert count == 1
        path.write_text(before, encoding='utf-8')
    _commit(tmp_path, 'before 1da8721')
    for relative, text in fixed.items():
        (tmp_path / relative).write_text(text, encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 0, text
    # This check records the baseline for the changed functions without running a pytest batch.
    title, *lines = _block(text)
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    assert re.fullmatch(rf'FlowGuard \d+\.\d+ \(since {head[:7]}, recorded by this run\): '
                        r'0 red, 7 not compared; no project tests run; \d+\.\d s', title), text
    # None of the changed functions has a flowguard comment: the copy they left behind is no finding.
    assert lines == ['not compared: 7 functions (3/20 inputs not compared: non-finite JSON number) -> not a failure'], text


# ---- fixed example 18: look-alikes that share only a number ---------------------------------------------


def test_fixed_18_numbers_equal_only_at_zero_are_unrelated(tmp_path):
    _project(tmp_path, {'money.py': '''
        def margin(price: float) -> float:
            return price * 0.2


        def tax(amount: float) -> float:
            return amount * 0.19
    ''', 'tests/test_case.py': 'def test_native():\n    assert True\n'})
    money = tmp_path / 'money.py'
    money.write_text(money.read_text(encoding='utf-8').replace('def margin', '# flowguard: same MARGIN ref\ndef margin'), encoding='utf-8')
    code, text = _check(tmp_path, '--all')
    assert code == 0, text
    assert 'money.py:6' not in text and 'copies of MARGIN' not in text, text


# ---- data owners ---------------------------------------------------------------------------------------

def test_a_new_write_outside_a_data_owner_is_red_and_older_ones_are_the_old_ledger(tmp_path):
    _project(tmp_path, {'changed.py': 'def unrelated(): return 0\n', 'shop/__init__.py': '', 'shop/store.py': '''
        # flowguard: writers hires.reserved reserve
        def reserve(db, hire_id):
            db.execute("UPDATE hires SET reserved = 1 WHERE id = ?", (hire_id,))


        def legacy(db):
            db.execute("UPDATE hires SET reserved = 0")
    ''', 'tests/test_case.py': '''
        def test_native():
            assert True
    '''})
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [], text
    # Enter pytest's cached static route before --all, while leaving every real writer unchanged.
    (tmp_path / 'changed.py').write_text('def unrelated(): return 1\n', encoding='utf-8')
    code, text = _check(tmp_path, '--all')
    # `unrelated`, edited and called by no test, is no agreement: it has no line of its own
    assert code == 0 and _block(text)[1:] == [
        'before: writers hires.reserved at store.py:legacy was broken at task start -> call reserve instead',
    ], text
    (tmp_path / 'shop/api.py').write_text('def cancel(db, hire_id):\n    db.execute("UPDATE hires SET reserved = 0 WHERE id = ?", (hire_id,))\n', encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 1, text
    # the new write is red, the old one is no line; adding to the agreement is the owner's (show --last, not the step)
    assert _lines(text, 'red: ') == ['red: writers hires.reserved: api.py:cancel writes hires.reserved outside reserve -> call reserve instead'], text
    shown = _cli_fixture.last(tmp_path).splitlines()
    assert shown[shown.index('red: writers hires.reserved: shop/api.py:cancel writes hires.reserved outside reserve -> call reserve instead') + 1:][:2] == [
        '    agreement: shop/store.py:1', '    if the owner agrees that a function may write it, add it to that writers agreement'], shown
    result = _pytest(tmp_path)
    assert result.returncode == 1 and 'red: writers hires.reserved: api.py:cancel writes hires.reserved outside reserve -> call reserve instead' \
        in _cli_fixture.block(result), _text(result)


# ---- copy discovery: replay route, timeout, import errors, a new copy of an owner ---------------------------

def test_reusing_static_findings_keeps_discovered_copies_in_the_summary_and_all_listing(tmp_path):
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    _project(tmp_path, {'reference.py': '''
        # flowguard: same LIMIT ref
        def limit(value: int) -> bool:
            if value < 0: return False
            if value <= 3: return True
            return False
    ''', 'peer.py': '''
        def permitted(value: int) -> bool:
            if value < 0: return False
            if value <= 4: return True
            return False
    '''})
    cfg = load_config(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        index = anchors.collect(graph)
        static = owners.static_findings(cfg, graph, index, base, everything=True)
        found = owners.check_findings(cfg, graph, index, base, everything=True, static=static)
    assert 'copies:LIMIT' in {issue.name for issue in found.issues}
    assert found.summary['count'] == 1
    from flowguard.intent import signals          # --all lists every old finding
    listed, _ = signals.deliver(found.issues, touched_functions=(), touched_files=(), everything=True)
    assert any(line.name == 'copies:LIMIT' for line in listed), listed


def test_reusing_static_findings_returns_its_findings_and_lines_without_mutating_it(tmp_path, monkeypatch):
    from contextlib import closing
    from copy import deepcopy
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    _project(tmp_path, {'policy.py': '''
        # flowguard: writers account.status save
        # flowguard: together account.status account.changed
        def save(db):
            db.execute("UPDATE account SET status = 'ready'")
        def legacy(db):
            db.execute("UPDATE account SET status = 'ready'")
    '''})
    cfg = load_config(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        index = anchors.collect(graph)
        static = owners.static_findings(cfg, graph, index, base, everything=True)
        before = deepcopy(static)
        assert {issue.family for issue in static.issues} >= {'writer', 'pair'}
        def repeated_static(*args, **kwargs):
            raise AssertionError('the existing static facts must be reused')
        monkeypatch.setattr(owners, 'static_findings', repeated_static)
        found = owners.check_findings(cfg, graph, index, base, everything=True, static=static)
    assert static == before
    assert found is not static
    assert found.issues == static.issues
    assert all(line in found.lines for line in static.lines)
    assert found.known == static.known and static.ran <= found.ran
    assert found.summary == static.summary
    assert all(found.stats[key] == value for key, value in static.stats.items())


def test_copy_discovery_uses_sealed_source_and_a_look_alike_it_cannot_run_leaves_it_incomplete(tmp_path, monkeypatch):
    _project(tmp_path, {'rules.py': '''
        # flowguard: same HALF ref
        def half(value: float) -> float:
            return value * 0.5


        def same(amount: float) -> float:
            return amount * 0.5


        def spin(value: float) -> float:
            while value == value or value * 0.5:
                pass
            return value


        def broken(value: float) -> float:
            import json
            return json.loads(value) * 0.5
    ''', 'tests/test_case.py': 'def test_native():\n    assert True\n', 'vendor_copy.py': '''
        import not_installed_anywhere


        def copied(value: float) -> float:
            return value * 0.5
    '''})
    spy = ('from flowguard.intent import runtime as R, owners as O\n'
           'O.TIMEOUT = 0.5\n'
           '_real = R.sealed\n'
           'def _counted(source, qual, args, kwargs):\n'
           '    assert isinstance(source, str)\n'
           '    sys.__stderr__.write("SEALED " + qual + "\\n")\n'
           '    return _real(source, qual, args, kwargs)\n'
           'R.sealed = _counted\n')
    result = subprocess.run([sys.executable, '-c', _cli_fixture._BOOT, SOURCE, 'unused-marker', spy,
                             '--root', str(tmp_path), 'check', '--all'], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    text = _text(result)
    assert result.returncode == 0, text
    compared = set(re.findall(r'SEALED (\w+)', result.stderr))
    assert {'half', 'same', 'spin', 'copied'} <= compared, result.stderr
    # copies the baseline already had are no finding of this change
    assert _block(text)[1:] == [], text
    # FlowGuard runs copy discovery itself: a project that writes the 4.3 spellings gets no notice
    assert not [line for line in result.stderr.splitlines() if line.startswith('deprecated: ')], result.stderr
    # spin (rules.py:10) does not complete and broken (rules.py:16) imports: copy discovery did not judge every
    # look-alike, so it does not count as run (a known entry's `known fixed?` needs it); without them it does.
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    monkeypatch.setattr(owners, 'TIMEOUT', 0.5)
    def discovered():
        cfg = load_config(tmp_path)
        with closing(build(tmp_path, roots=cfg.roots)) as graph:
            return owners.discover(cfg, graph, anchors.collect(graph), owners.Change(cfg, graph, None), everything=True)
    assert owners.COPY_DISCOVERY not in discovered().ran
    rules = tmp_path / 'rules.py'
    rules.write_text(rules.read_text(encoding='utf-8').split('\n\n\ndef spin')[0] + '\n', encoding='utf-8')
    assert owners.COPY_DISCOVERY in discovered().ran


def test_copy_discovery_records_read_errors_and_does_not_claim_completion(tmp_path, monkeypatch):
    from contextlib import closing
    from flowguard.intent import owners, signals
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    _project(tmp_path, {'a.py': '# flowguard: same LIMIT ref\ndef owner(value: float) -> float:\n    return value * 0.5\n',
                        'b.py': 'def preview(value: float) -> float:\n    return value * 0.5\n'})
    cfg = load_config(tmp_path)
    read, replayed, replay = owners.read_source, [], owners._replay

    def record(row, inputs, names, previous=None):
        replayed.append(row['id'])
        return replay(row, inputs, names, previous)

    monkeypatch.setattr(owners, '_replay', record)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        index = anchors.collect(graph)
        change = owners.Change(cfg, graph, None)
        normal = owners.discover(cfg, graph, index, change, everything=True)
        assert owners.COPY_DISCOVERY in normal.ran and not normal.lines
        assert replayed == ['a:owner', 'b:preview']

        def inaccessible(path):
            if path == tmp_path / 'b.py':
                raise PermissionError('the indexed candidate is now unreadable')
            return read(path)

        with monkeypatch.context() as failing_candidate:
            failing_candidate.setattr(owners, 'read_source', inaccessible)
            found = owners.discover(cfg, graph, index, change, everything=True)
            assert owners.COPY_DISCOVERY not in found.ran
            [failed] = found.lines
            assert failed.kind == 'not compared' and failed.places == ('b.py',)
            assert failed.detail == ('PermissionError: the indexed candidate is now unreadable',)
            block = signals.render_block(found.lines, title='result').splitlines()
            assert 'b.py' in block[1] and 'the indexed candidate is now unreadable' in block[1]
            shown = owners.show_lines(cfg, graph, index, 'LIMIT')
            assert 'copies not searched in b.py: PermissionError: the indexed candidate is now unreadable' in shown

        def unavailable(*_):
            raise OSError('the reference expressions cannot be read')

        monkeypatch.setattr(anchors, 'decision_reading', unavailable)
        found = owners.discover(cfg, graph, index, change, everything=True)
        assert owners.COPY_DISCOVERY not in found.ran
        [failed] = found.lines
        assert failed.kind == 'not compared' and failed.places == ('a.py:2',)
        assert failed.detail == ('reference is unavailable: OSError: the reference expressions cannot be read',)
        block = signals.render_block(found.lines, title='result').splitlines()
        assert 'LIMIT' in block[1] and 'the reference expressions cannot be read' in block[1]


def test_manual_copy_discovery_does_not_execute_module_initialization_or_function_effects(tmp_path, monkeypatch):
    marker = tmp_path / 'executed.txt'
    _project(tmp_path, {'reference.py': f'''
        open({str(marker)!r}, 'w').write('module initialization')
        # flowguard: same LIMIT ref
        def limit(value: int) -> int:
            return value * 3
    ''', 'peer.py': f'''
        raise RuntimeError('module initialization must not run')
        def copy(value: int) -> int:
            return value * 3
        def effect(value: int) -> int:
            open({str(marker)!r}, 'w').write('function effect')
            return value * 3
    ''', 'tests/test_native.py': 'def test_native():\n    assert True\n'})
    code, text = _check(tmp_path, '--all')
    assert code == 0 and _block(text)[1:] == [], text
    assert not marker.exists()
    # Discovery did run: it replayed the look-alike of a module whose top level raises from source and refused the one
    # with an effect, so copy discovery is incomplete; neither ran the module nor the effect.
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    replayed, replay = [], owners._replay
    def recorded(function, rows, names, previous=None):
        outcome = replay(function, rows, names, previous)
        replayed.append((function['id'], outcome[0] is not None, outcome[1]))
        return outcome
    monkeypatch.setattr(owners, '_replay', recorded)
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        found = owners.discover(cfg, graph, anchors.collect(graph), owners.Change(cfg, graph, owners.baseline(cfg)),
                                everything=True)
    assert ('peer:copy', True, '') in replayed, replayed
    assert [(ran, reason.startswith('uses ')) for name, ran, reason in replayed if name == 'peer:effect'] == [(False, True)], replayed
    assert owners.COPY_DISCOVERY not in found.ran and not marker.exists(), (found.ran, replayed)


def test_changed_alone_compares_baseline_source_without_importing_the_project(tmp_path):
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    marker = tmp_path / 'initialized.txt'
    source = f"open({str(marker)!r}, 'w').write('initialized')\n# flowguard: same LIMIT\ndef limit(value: int):\n    return value <= 3\n"
    _project(tmp_path, {'policy.py': source, 'peer.py': 'def copy(value: int):\n    return value <= 3\n'})
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    (tmp_path / 'policy.py').write_text(source.replace('<= 3', '<= 4'), encoding='utf-8')
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        found = owners.changed_alone(cfg, graph, anchors.collect(graph), owners.Change(cfg, graph, base))
    assert not marker.exists()
    # the baseline source of limit agreed with the unregistered copy, the new one does not: limit's finding names it
    issue = next(issue for issue in found.issues if issue.name == 'changed-alone:LIMIT')
    assert [part[:3] for part in issue.parts] == [('policy:limit', 'policy.py:limit',
                                                   'changed behavior; 1 copy that answered the same is unchanged: peer.py:copy')], issue


def test_changed_alone_does_not_count_the_same_raised_exception_as_agreement(tmp_path):
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    source = 'def limit(value: int):\n    raise ValueError("same")\n'
    _project(tmp_path, {'policy.py': source, 'peer.py': source.replace('limit', 'copy')})
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    (tmp_path / 'policy.py').write_text(source + '    return value\n', encoding='utf-8')
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        found = owners.changed_alone(cfg, graph, anchors.collect(graph), owners.Change(cfg, graph, base))
    assert not found.issues
    assert any(line.kind == 'not compared' and 'same raised exception' in line.text for line in found.lines), found


def test_a_new_copy_of_a_registered_owner_is_an_impact(tmp_path):
    # 4.3: structure findings cannot be red (design 6.1, D1); a copy this change adds is impact.
    _project(tmp_path, {'rules.py': '''
        # flowguard: same HALF ref
        def half(value: float) -> float:
            return value * 0.5
    '''})
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [], text
    rules = tmp_path / 'rules.py'
    rules.write_text(rules.read_text(encoding='utf-8') + '\n\ndef again(amount: float) -> float:\n    return 0.5 * amount\n', encoding='utf-8')
    code, text = _check(tmp_path)
    impact, summary = _compact_impact(text, 'rules.py')
    assert code == 0 and _block(text)[1:] == [impact], text
    evidence = 'impact: copies of HALF: rules.py:again is a copy of the reference rules.py:half'
    resembles = 'they answer as the reference half on 11 representative values (not a proof)'
    assert summary == f'{evidence} -> {resembles}', text
    # The full step still says how the copies resemble and who decides (R101).
    receipt = _cli_fixture.last(tmp_path)
    assert (
        f'{evidence} -> {resembles}; calling half or marking each copy same HALF keeps them in agreement; whether they '
        "must stay separate is the owner's decision; if they must: python -m flowguard known add copies:HALF --act ignore --why TEXT"
    ) in receipt.splitlines(), receipt


def test_a_typescript_data_owner_turns_a_new_prisma_write_outside_its_writers_red(tmp_path):
    fixtures = Path(__file__).resolve().parents[1] / 'fixtures/planning_tool'
    for path in fixtures.rglob('*.txt'):
        target = tmp_path / path.relative_to(fixtures).with_suffix('')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    (tmp_path / 'backend/src/owners.ts').write_text(
        '// flowguard: writers Employee.organizationalUnitId transferEmployee\nexport function transferEmployee() {}\n', encoding='utf-8')
    (tmp_path / '.gitignore').write_text('.flowguard/cache/\n', encoding='utf-8')
    _commit(tmp_path)
    standing = ('before: standing backlog: 11 open structure issues '
                '(declarations OrganizationNavigationLabel, missing columns init-azure-sql.sql) '
                '-> not blocking; flowguard check --static --all')
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [standing], text
    (tmp_path / 'backend/src/services/rogue.ts').write_text(
        'export async function moveEmployee(prisma: any, id: string, unit: string) {\n'
        '  await prisma.employee.update({ where: { id }, data: { organizationalUnitId: unit } });\n}\n', encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 1 and _lines(text, 'red: ') == [
        'red: writers Employee.organizationalUnitId: rogue.ts:moveEmployee writes Employee.organizationalUnitId outside transferEmployee '
        '-> call transferEmployee instead'], text
    # show --last names the run first; the agreement is the detail under the red line, found by its text
    shown = _cli_fixture.last(tmp_path).splitlines()
    red = next(index for index, line in enumerate(shown) if line.startswith('red: writers Employee.organizationalUnitId: '))
    assert shown[0].startswith(f'FlowGuard {__version__} last run: check at ') and shown[red + 1] == '    agreement: backend/src/owners.ts:1', shown


def test_show_lists_an_owners_old_ledger(tmp_path):
    _project(tmp_path, {'shop.py': '''
        # flowguard: writers hires.reserved reserve
        def reserve(db):
            db.execute("UPDATE hires SET reserved = 1")


        def legacy(db):
            db.execute("UPDATE hires SET reserved = 0")


        # flowguard: same HALF ref
        def half(value: float) -> float:
            return value * 0.5


        def same(amount: float) -> float:
            return amount * 0.5
    '''})
    for name, wanted in (('hires.reserved', ['writers hires.reserved reserve shop.py:1',
                                              'outside writers: shop.py:7 legacy (sql:update, value 0)']),
                         ('HALF', ['same HALF ref shop.py:11; 1 unregistered look-alikes (not run here; check --all compares them)',
                                   'look-alike shop.py:15 same'])):
        result = subprocess.run([sys.executable, '-c', _cli_fixture._BOOT, SOURCE, 'unused-marker', '',
                                 '--root', str(tmp_path), 'show', name], cwd=tmp_path, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0 and all(line in _text(result.stdout).splitlines() for line in wanted), _text(result)


# ---- coordinator additions: write values, value gate, pairs, own literals, two declarations ----------------

def _copy_fixture(root, name):
    fixtures = Path(__file__).resolve().parents[1] / 'fixtures' / name
    for path in fixtures.rglob('*.txt'):
        target = root / path.relative_to(fixtures).with_suffix('')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    return root


def test_all_sixteen_kwp_status_writes_read_their_enum_values(tmp_path):
    from contextlib import closing
    from flowguard.structure import build
    _copy_fixture(tmp_path, 'kwp_orchestrator')
    with closing(build(tmp_path)) as graph:
        rows = [row for row in graph.assignments(include_unknown=True)
                if row['field'] == 'kwp_platform.orchestrator:KwpApplication.status']
        assert len(rows) == 16 and all(row.get('values') for row in rows)
        assert {value for row in rows for value in row['values']} == {
            'planned', 'canceled', 'stale', 'running', 'recovering', 'completed', 'waiting_for_data', 'partial', 'failed'}
        assert next(row for row in rows if row['line'] == 244)['values'] == ['running', 'planned']   # a if c else b


def test_write_values_read_constants_keys_and_class_defaults(tmp_path):
    from contextlib import closing
    from flowguard.structure import build
    (tmp_path / 'jobs.py').write_text(textwrap.dedent('''
        from enum import Enum
        DONE = 'done'


        class Phase(Enum):
            NEW = 'new'


        class Job:
            status = 'new'

            def finish(self):
                self.status = DONE

            def restart(self):
                self.status = Phase.NEW


        def record(row):
            row['status'] = 'archived'
    ''').lstrip(), encoding='utf-8')
    with closing(build(tmp_path)) as graph:
        rows = {(row['field'], row['line']): row.get('values') or [row['value']] for row in graph.assignments(include_unknown=True)}
        assert rows[('jobs:Job.status', 10)] == ['new'] and rows[('jobs:Job.status', 13)] == ['done']
        assert rows[('jobs:Job.status', 16)] == ['new']
        by_name = [row for row in graph.writes('status', by_name=True) if row['function'] == 'record']
        assert [(row['field'], row['how'], row['receiver'], row['value']) for row in by_name] == [('status', 'name', 'row', 'archived')]


def test_one_value_gate_checks_states_anchors_enums_and_writes_outside_the_class(tmp_path):
    from contextlib import closing
    from flowguard.structure import build
    (tmp_path / 'models.py').write_text(textwrap.dedent('''
        from enum import StrEnum


        class Phase(StrEnum):
            NEW = 'new'
            SAVED = 'saved'


        # flowguard: states Job.status = new | saved | published
        class Job:
            def save(self):
                self.status = 'saved'


        class Step:
            phase: Phase
            later: Phase | None = None
    ''').lstrip(), encoding='utf-8')
    (tmp_path / 'writers.py').write_text(textwrap.dedent('''
        from models import Job, Step, Phase


        def close(job: Job):
            job.status = 'closed'


        def jump(step: Step):
            step.phase = 'published'
            step.phase = Phase.SAVED
    ''').lstrip(), encoding='utf-8')
    with closing(build(tmp_path)) as graph:
        found = [(issue.code, issue.file, issue.line, issue.name) for issue in anchors.collect(graph).issues]
    assert found == [('states-values', 'writers.py', 5, 'Job.status'), ('states-values', 'writers.py', 9, 'Step.phase')], found
    with closing(build(tmp_path)) as graph:
        message = next(issue.message for issue in anchors.collect(graph).issues if issue.name == 'Job.status')
    assert message.startswith("code writes Job.status='closed'; allowed: 'new' | 'saved' | 'published' (writers.py:5)"), message


def test_a_registered_pair_is_red_where_a_write_leaves_its_partner_out(tmp_path):
    # 4.3: an agreement is judged against the baseline code (what it finds there was there before the change), so
    # the agreement is the baseline's and the writes that are judged are this change's.
    agreement = ("# flowguard: together hires.reserved hires.state=held "
                 "except=shop/store.py:import_rows(bulk import marks rows later)\n")
    store = '''
        def _mark(db, hire_id):
            db.execute("UPDATE hires SET state = 'held' WHERE id = ?", (hire_id,))
        def _deep(db, hire_id):
            _mark(db, hire_id)
        def reserve(db, hire_id):
            db.execute("UPDATE hires SET reserved = 1 WHERE id = ?", (hire_id,))
            _deep(db, hire_id)
        def import_rows(db):
            return None
    '''
    _project(tmp_path, {'shop/__init__.py': '', 'shop/store.py': agreement + textwrap.dedent(store).lstrip()})
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [], text
    path = tmp_path / 'shop/store.py'
    path.write_text(path.read_text(encoding='utf-8').replace('    return None\n', '    db.execute("UPDATE hires SET reserved = 0")\n')
                    + textwrap.dedent('''
        def release(db, hire_id):
            db.execute("UPDATE hires SET reserved = 0 WHERE id = ?", (hire_id,))
    ''').lstrip(), encoding='utf-8')
    code, text = _check(tmp_path)
    # Round 20 semantics change: the partner is looked for in the same operation (callers three levels up,
    # then three levels down from them), no longer in the writer's own call tree only: reserve holds it through
    # _deep and _mark; import_rows is excepted; a red line names no way to silence it.
    assert code == 1 and _lines(text, 'red: ') == [
        'red: together hires.reserved: store.py:release writes hires.reserved without hires.state=held -> also write hires.state=held in release'], text
    assert 'except=' not in '\n'.join(_block(text)), text


def test_copy_discovery_compares_on_the_codes_own_literals(tmp_path):
    _copy_fixture(tmp_path, 'kwp_normalize')
    _project(tmp_path, {}, pyproject='[tool.pytest.ini_options]\npythonpath = ["Step1/src", "Step3/src"]\n')
    technology = tmp_path / 'Step3/src/kwp_step3/technology.py'
    technology.write_text(technology.read_text(encoding='utf-8').replace('def normalize_technology_name(value: object)',
                                                          '# flowguard: same TECHNOLOGY ref\ndef normalize_technology_name(value: object)'), encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 0 and _block(text)[1:] == [], text
    # The copy in utils.py forks on a name only the copies' own tables spell: a copies finding of the reference (the
    # baseline had it, so it is no line of this change).
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        found = owners.discover(cfg, graph, anchors.collect(graph), owners.Change(cfg, graph, owners.baseline(cfg)))
    forked = next(issue for issue in found.issues if issue.name == 'copies:TECHNOLOGY')
    assert 'diverged copy 1 copies' in forked.text and 'Step1/src/kwp_step1/utils.py:' in forked.text, forked
    assert "-> 'district_heat'(reference returns 'waermenetze')" in forked.text, forked.text


def _known_ignore(root, name, why):
    """`known add NAME --act ignore`: the 5.0 record of copies meant to differ (4.3: a [structure] decision)."""
    assert _cli_fixture.main(['--root', root, 'known', 'add', name, '--act', 'ignore', '--why', why]) == 0


def test_known_add_names_check_all_which_reports_the_look_alike_of_a_reference_that_check_static_leaves_out(tmp_path):
    # known add said `check --static --all reports every finding`, but only check runs copy discovery: following
    # it could not record copies of a reference that are meant to differ (5.0's replacement of [structure] and distinct).
    from tests.intent_engine.test_static_check import _flowguard
    _project(tmp_path, {'fees.py': '''
        # flowguard: same FEE ref
        def late_fee(days: int) -> int:
            if days <= 3:
                return 0
            return (days - 3) * 2


        def preview_fee(days: int) -> int:
            if days <= 3:
                return 0
            return (days - 4) * 2
    ''', 'tests/test_native.py': 'def test_native():\n    assert True\n'})
    code, text = _check(tmp_path, '--static', '--all')
    assert code == 0 and 'FEE' not in '\n'.join(_block(text)), text
    known = ['known', 'add', 'copies:FEE', '--act', 'ignore', '--why', 'the preview charges one day less on purpose']
    code, out = _flowguard(tmp_path, *known)
    assert code == 2 and ('the last run reported no copies:FEE: python -m flowguard check --all reports every finding, '
                          'or name its sites with --site path:symbol') in out, out
    code, text = _check(tmp_path, '--all')
    assert code == 0 and any(line.startswith('before: copies of FEE at fees.py:preview_fee') for line in _block(text)), text
    code, out = _flowguard(tmp_path, *known)
    assert code == 0 and 'sites fees.py:preview_fee' in out, out


COPY_TOTAL_PYTHON = """def total(items, rate):
    subtotal = 0
    for item in items:
        if item > {limit}:
            subtotal += item * rate
        else:
            subtotal += item
    return round(subtotal, 2)
"""
COPY_TOTAL_TYPESCRIPT = """export function {name}(items: number[], rate: number): number {{
    let subtotal = 0;
    for (const item of items) {{
        if (item > {limit}) {{ subtotal += item * rate; }}
        else {{ subtotal += item; }}
    }}
    return Math.round(subtotal * 100) / 100;
}}
"""
COPY_UNRELATED_TYPESCRIPT = """export function discoveredTotal(source: Record<string, string>): string {
    const labels = Object.entries(source)
        .filter(([name, value]) => name.length && value.startsWith('item:'))
        .map(([name, value]) => ({ name, parts: value.split(':').slice(1) }));
    return labels.map(label => label.parts.join(label.name)).join('|');
}
"""


@pytest.mark.parametrize('suffix', ['py', 'ts'])
def test_similar_code_elsewhere_is_a_show_only_lead(tmp_path, suffix):
    from tests.intent_engine.test_static_check import _flowguard

    def body(name, limit):
        if suffix == 'py':
            return COPY_TOTAL_PYTHON.format(limit=limit).replace('def total(', f'def {name}(')
        return COPY_TOTAL_TYPESCRIPT.format(name=name, limit=limit)

    root = _project(tmp_path, {
        f'billing.{suffix}': body('invoiceTotal', 10) + body('localTotal', 10),
        f'export.{suffix}': body('csvTotal', 10).replace('let subtotal', '// note\n' * 40 + 'let subtotal'),
        f'preview.{suffix}': body('estimate', 15),
        f'other.{suffix}': body('invoiceTotal', 10),
        f'tests/test_copy.{suffix}': body('testCopy', 10),
        'tags.ts': COPY_UNRELATED_TYPESCRIPT,
    })
    for query in ('invoiceTotal', f'billing.{suffix}:invoiceTotal'):
        code, out = _flowguard(root, 'show', query)
        assert code == 0, out
        leads = [line for line in out.splitlines() if line.startswith('similar code elsewhere')]
        assert leads and leads[0] == (f'similar code elsewhere (structure only): csvTotal (export.{suffix}:1), '
                                      f'estimate (preview.{suffix}:1)'), out
        if suffix == 'ts' and ':' in query:
            assert 'copies not searched by decision site: the map reads no decision sites in typescript code' in out
    code, out = _flowguard(root, 'check', '--static', '--all')
    assert code == 0 and 'similar code elsewhere' not in out, out


@pytest.mark.parametrize(('declaration', 'method'), [('const desk =', 'desk.charge'), ('default', 'desk.ts:charge')])
def test_similar_code_elsewhere_excludes_object_methods_in_both_directions(tmp_path, declaration, method):
    from tests.intent_engine.test_static_check import _flowguard

    body = COPY_TOTAL_TYPESCRIPT.format(name='due', limit=10)
    root = _project(tmp_path, {
        'export.ts': body,
        'desk.ts': 'export ' + declaration + ' {\n' + body.replace('export function due', 'charge') + '};\n',
    })
    for name, place in ((method, 'desk.ts:2'), ('export.ts:due', 'export.ts:1')):
        code, out = _flowguard(root, 'show', name)
        assert code == 0 and place in out and 'similar code elsewhere' not in out, out


def test_similar_code_elsewhere_skips_short_idioms_and_already_listed_sites(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard

    body = COPY_TOTAL_PYTHON.format(limit=134679).replace('round(subtotal, 2)', 'round(subtotal, 7)')
    root = _project(tmp_path, {
        'billing.py': body + 'def normalize(value): return value.strip().lower()\n',
        'job.py': body.replace('def total', 'def computed') + 'def canonical(value): return value.strip().lower()\n',
    })
    code, out = _flowguard(root, 'show', 'billing:normalize')
    assert code == 0 and 'similar code elsewhere' not in out, out
    code, out = _flowguard(root, 'show', 'billing:total')
    assert code == 0 and 'same decision sites' in out and 'similar code elsewhere' not in out, out


def test_similar_code_elsewhere_displays_non_ascii_paths_on_a_strict_console(tmp_path):
    from contextlib import redirect_stdout
    from io import BytesIO, TextIOWrapper
    from flowguard.intent import cli
    from flowguard.intent.config import load_config

    body = COPY_TOTAL_PYTHON.format(limit=10)
    root = _project(tmp_path, {'billing.py': body, '\u7ed3\u7b97.py': body.replace('def total', 'def csvTotal')})
    with TextIOWrapper(BytesIO(), encoding='ascii', write_through=True) as stream, redirect_stdout(stream):
        assert cli.show(load_config(root), 'billing:total') == 0
        assert r'csvTotal (\u7ed3\u7b97.py:1)' in stream.buffer.getvalue().decode('ascii')


def test_similar_code_elsewhere_limits_examples_and_excludes_marked_functions(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard

    body = COPY_TOTAL_PYTHON.format(limit=100)
    root = _project(tmp_path, {
        'billing.py': body,
        'agreed.py': '# flowguard: same DUE ref\n' + body.replace('total', 'due'),
        'receipt.py': '# flowguard: same DUE\n' + body.replace('total', 'receipt'),
        **{f'job{i}.py': body.replace('def total', f'def export{i}') for i in range(4)},
    })
    for options in ((), ('--full',)):
        code, out = _flowguard(root, 'show', 'billing:total', *options)
        assert code == 0, out
        lead, = [line for line in out.splitlines() if line.startswith('similar code elsewhere')]
        assert 'agreed.py' not in lead and 'receipt.py' not in lead
        assert lead.count('export') == (4 if options else 3)
        assert ('and 1 more' in lead and '--full' in lead) == (not options)
    code, out = _flowguard(root, 'show', 'agreed.py:due')
    assert code == 0 and 'similar code elsewhere' not in out, out


# Written by v7.0.0 `known add --act reviewed` on this fixture, including its original proof.
COPY_REVIEW_7_0 = """[known.copies-retainedtotal]
sites = ["b_amounts.ts:retainedTotal", "c_amounts.ts:retainedTotal"]
why = "The two reports intentionally use different thresholds"
act = "reviewed"
finding = "copies:retainedTotal"
evidence = "Read the original two copies and checked their two thresholds"
reviewed_at = "2026-12-10T17:58:22Z"
fingerprint = "structure-v1:f77b3dbef1f24f01166bfb61ca7316366c5b4bbf1ad7216135103453ba1dbffc"
"""


def _same_files_copy_project(root, symbol='discoveredTotal', *, known=None):
    files = {
        'a_unrelated.ts': COPY_UNRELATED_TYPESCRIPT.replace('discoveredTotal', symbol),
        'b_amounts.ts': '\n'.join(COPY_TOTAL_TYPESCRIPT.format(name=name, limit=limit)
                                 for name, limit in (('retainedTotal', 10), (symbol, 30))),
        'c_amounts.ts': '\n'.join(COPY_TOTAL_TYPESCRIPT.format(name=name, limit=limit)
                                 for name, limit in (('retainedTotal', 20), (symbol, 40))),
    }
    if known is not None:
        files['.flowguard/known.toml'] = known
    return _project(root, files)


def _structural_copy_groups(root):
    from contextlib import closing
    from flowguard.intent import health, owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    cfg = load_config(root)
    with closing(build(root, roots=cfg.roots, workers=1)) as graph:
        baseline = _git(root, 'rev-parse', 'HEAD').strip()
        return health.copies(owners.Change(cfg, graph, baseline), anchors.collect(graph)).issues


def test_python_and_ts_copies_both_checked(tmp_path):
    root = _project(tmp_path, {
        'a_python.py': COPY_TOTAL_PYTHON.format(limit=10), 'b_python.py': COPY_TOTAL_PYTHON.format(limit=20),
        'c_typescript.ts': COPY_TOTAL_TYPESCRIPT.format(name='total', limit=30),
        'd_typescript.ts': COPY_TOTAL_TYPESCRIPT.format(name='total', limit=40),
    })
    previous, discovered = _structural_copy_groups(root)
    assert previous.name == 'copies:total' and previous.review_sites == ('a_python.py:total', 'b_python.py:total')
    assert discovered.name.startswith('copies:total@')
    assert discovered.review_sites == ('c_typescript.ts:total', 'd_typescript.ts:total')
    assert not previous.fresh and not discovered.fresh

    edited = root / 'c_typescript.ts'
    edited.write_text(edited.read_text(encoding='utf-8').replace('item > 30', 'item > 35'), encoding='utf-8')
    refreshed = _structural_copy_groups(root)
    assert [(issue.name, issue.review_sites) for issue in refreshed] == [
        (previous.name, previous.review_sites), (discovered.name, discovered.review_sites)]

    marked = root / 'd_typescript.ts'
    marked.write_text('// flowguard: same TOTAL\n' + marked.read_text(encoding='utf-8'), encoding='utf-8')
    [remaining] = _structural_copy_groups(root)
    assert remaining.name == previous.name and remaining.review_sites == previous.review_sites


def test_existing_group_name_unchanged_with_new_cluster_on_same_files(tmp_path):
    for symbol, label in (('discoveredTotal', 'discoveredTotal'), ('$discoveredTotal', '_discoveredTotal')):
        root = _same_files_copy_project(tmp_path / label, symbol)
        previous, discovered = _structural_copy_groups(root)
        assert previous.name == 'copies:retainedTotal'
        assert previous.review_sites == ('b_amounts.ts:retainedTotal', 'c_amounts.ts:retainedTotal')
        assert re.fullmatch(rf'copies:{label}@[0-9a-f]{{32}}', discovered.name), discovered.name
        assert discovered.review_sites == (f'b_amounts.ts:{symbol}', f'c_amounts.ts:{symbol}')
        assert previous.files == discovered.files == {'b_amounts.ts', 'c_amounts.ts'}


def test_equal_bodies_never_enter_a_second_copy_search(monkeypatch):
    from flowguard.intent import health

    shape = set(range(8))
    rows = [(f'module_{number}:total', f'module_{number}.py', 'equal-body', 1, shape) for number in range(50)]
    original = health._copy_members
    searches = []

    def count(candidates):
        searches.append(len(candidates))
        return original(candidates)

    monkeypatch.setattr(health, '_copy_members', count)
    assert health._copy_clusters(rows) == []
    assert searches == [len(rows)]


def test_known_entry_on_7_0_copies_name_still_matches(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    from tests.intent_engine.test_static_check import _flowguard

    root = _same_files_copy_project(tmp_path, known=COPY_REVIEW_7_0)
    code, output = _check(root, '--static', '--all')
    assert code == 0, output
    assert 'copies:retainedTotal [reviewed]' in output, output
    [untouched] = cache.structure_summary(load_config(root))['backlog']
    assert untouched[0].startswith('copies:discoveredTotal@'), untouched
    code, details = _flowguard(root, 'show', 'copies:retainedTotal')
    assert code == 0 and 'reviewed, kept with the same evidence' in details, details
    assert 'Read the original two copies and checked their two thresholds' in details, details
    assert (root / '.flowguard/known.toml').read_text(encoding='utf-8') == COPY_REVIEW_7_0


def test_known_add_accepts_new_cluster_name(tmp_path):
    import tomllib

    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    from tests.intent_engine.test_static_check import _flowguard

    root = _same_files_copy_project(tmp_path)
    cfg = load_config(root)
    code, output = _check(root, '--static', '--all')
    assert code == 0, output
    names = {name for name, _ in cache.structure_summary(cfg)['backlog']}
    [new] = [name for name in names if name.startswith('copies:discoveredTotal@')]
    code, output = _flowguard(root, 'known', 'add', new, '--act', 'reviewed', '--why',
                              'The two reports intentionally use different thresholds', '--evidence',
                              'Read each discovered copy and checked its threshold')
    assert code == 0 and 'review recorded for these exact members' in output, output
    [record] = tomllib.loads((root / '.flowguard/known.toml').read_text(encoding='utf-8'))['known'].values()
    assert record['finding'] == new and record['sites'] == ['b_amounts.ts:discoveredTotal', 'c_amounts.ts:discoveredTotal']
    code, output = _check(root, '--static', '--all')
    assert code == 0 and f'{new} [reviewed]' in output, output
    assert {name for name, _ in cache.structure_summary(cfg)['backlog']} == {'copies:retainedTotal'}


def test_new_cluster_on_upgrade_is_before(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = _same_files_copy_project(tmp_path)
    cfg = load_config(root)
    for edit in (False, True):
        if edit:
            path = root / 'b_amounts.ts'
            path.write_text(path.read_text(encoding='utf-8').replace('item > 30', 'item > 31'), encoding='utf-8')
        code, output = _check(root, '--static', '--all')
        assert code == 0, output
        saved = report_slot(cfg, cache.STATIC)['lines']
        [line] = [line for line in saved if line['name'].startswith('copies:discoveredTotal@')]
        assert line['kind'] == 'before' and line['places'] == ['b_amounts.ts:discoveredTotal', 'c_amounts.ts:discoveredTotal']
        assert not any(line['kind'] == 'red' for line in saved), output
        assert any(line['name'] == 'copies:retainedTotal' and line['kind'] == 'before' for line in saved), saved


def test_known_add_with_act_ignore_takes_the_copies_line_of_a_changed_copy_out(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    body = ("export function total(items: number[], rate: number): number {{\n  let sum = 0;\n"
            "  for (const item of items) {{\n    if (item > {limit}) {{ sum += item * rate; }} else {{ sum += item; }}\n  }}\n"
            "  return Math.round(sum * 100) / 100;\n}}\n")
    _project(tmp_path, {'src/a.ts': body.format(limit=10), 'src/b.ts': body.format(limit=20)})
    (tmp_path / 'src/a.ts').write_text(body.format(limit=10).replace('* 100) / 100', '* 1000) / 1000'), encoding='utf-8')
    static = lambda: _check(tmp_path, '--static')
    code, text = static()
    impact, before = _block(text)[1:]
    # U3 e): the one edited member of the copy group names its unedited peer (`health.copy_peer_impacts`)
    assert code == 0 and impact == ('impact: a.ts:total changed; same-named peers: b.ts:total '
                                     '-> check whether they need the same edit'), text
    assert before.startswith('before: standing backlog: 1 open structure issue (copy total)'), text
    cfg = load_config(tmp_path)
    original = report_slot(cfg, cache.STATIC)
    assert [(line['kind'], line['places']) for line in original['lines'] if line['name'] == 'copies:total'] == [
        ('before', ['src/a.ts:total', 'src/b.ts:total'])]
    _known_ignore(tmp_path, 'copies:total', 'the two totals round differently on purpose until the reports merge')
    code, text = static()
    assert code == 0 and _block(text)[1:] == ['loosened: known.copies-total added with act = "ignore" -> name it in your report; '
                                              "loosening an agreement is the owner's decision"], text
    current = report_slot(cfg, cache.STATIC)
    assert current['stamp'] > original['stamp'] and current['ignored'] > 0
    assert not {'copies:total', 'standing backlog'} & {line['name'] for line in current['lines']}


def test_a_copies_problem_lists_the_same_functions_after_a_file_is_mapped_again(tmp_path):
    from tests.intent_engine.test_static_check import _static_details

    # Round 25 check: the problem compared its members with whichever function the map returned first, so a comment
    # added to src/a.ts (mapped again, now last) made it list src/b.ts, src/c.ts and src/a.ts instead of a and b.
    body = ("export function save(items: number[], rate: number): number {{\n  let sum = 0;\n"
            "  for (const item of items) {{\n    if (item > {limit}) {{ sum += item * rate; }} else {{ sum += item; }}\n  }}\n"
            "  return Math.round(sum * 100) / 100;\n}}\n")
    _project(tmp_path, {'src/a.ts': body.format(limit=10), 'src/b.ts': body.format(limit=20), 'src/c.ts': body.format(limit=10)})
    listed = ['before: copies save at a.ts:save differed from b.ts:save at task start']
    code, text = _static_details(tmp_path)
    assert [line.partition(' -> ')[0] for line in _block(text)[1:]] == listed, text
    assert '    at src/a.ts:save' in _cli_fixture.last(tmp_path)
    assert '    at src/b.ts:save' in _cli_fixture.last(tmp_path)
    (tmp_path / 'src/a.ts').write_text('// rounded to cents\n' + body.format(limit=10), encoding='utf-8')
    code, text = _static_details(tmp_path)
    assert [line.partition(' -> ')[0] for line in _block(text)[1:]] == listed, text


def test_a_copies_problem_this_task_made_is_impact_and_known_add_with_act_ignore_counts_it(tmp_path):
    # Final check of r25-init: two identical save functions at the baseline are no copies problem; the task edits
    # one, and the copies problem that appears is impact. 4.3 let the owner decide it in [structure]; 5.0 records it
    # with known add --act ignore, which counts it without a line.
    body = ("export function save(items: number[], rate: number): number {{\n  let sum = 0;\n"
            "  for (const item of items) {{\n    if (item > 10) {{ sum += item * rate; }} else {{ sum += item; }}\n  }}\n"
            "  return Math.round(sum * {scale}) / {scale};\n}}\n")
    _project(tmp_path, {'src/a.ts': body.format(scale=100), 'src/b.ts': body.format(scale=100)})
    (tmp_path / 'src/a.ts').write_text(body.format(scale=1000), encoding='utf-8')
    code, text = _check(tmp_path, '--static')
    # The summary names both copies the task made differ (PTW-4.252-2).
    impact, summary = _compact_impact(text, 'a.ts', 'b.ts')
    assert code == 0 and _block(text)[1:] == [impact], text
    assert summary == 'impact: copies save: a.ts:save and b.ts:save differ -> they resemble (structural similarity 1.00)', text
    receipt = _cli_fixture.last(tmp_path)
    assert (
        'impact: copies save: src/a.ts:save and src/b.ts:save differ -> they resemble (structural similarity 1.00); '
        'keeping one implementation or marking each copy same SAVE makes them agree; whether they must stay separate is the '
        "owner's decision; if they must: python -m flowguard known add copies:save --act ignore --why TEXT"
    ) in receipt.splitlines(), receipt
    _known_ignore(tmp_path, 'copies:save', 'the two save functions round to different units on purpose')
    code, text = _check(tmp_path, '--static')
    assert code == 0 and _block(text)[1:] == ['loosened: known.copies-save added with act = "ignore" -> name it in your report; '
                                              "loosening an agreement is the owner's decision"], text
    assert 'ignored: 1 entry (2 members) (act = "ignore")' in _cli_fixture.last(tmp_path).splitlines(), _cli_fixture.last(tmp_path)


def test_two_declarations_of_one_name_with_different_members_are_a_lead(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    _project(tmp_path, {'a/contracts.py': '''
        from enum import StrEnum


        class AvailabilityStatus(StrEnum):
            READY = "ready"
            BLOCKED = "blocked"
    ''', 'b/contracts.py': '''
        from enum import StrEnum


        class AvailabilityStatus(StrEnum):
            AVAILABLE = "available"
            BLOCKED = "blocked"
    ''', 'a/kinds.py': 'from typing import Literal\nKind = Literal["member", "guest"]\n',
         'tests/test_case.py': 'def test_native():\n    assert True\n'})
    code, text = _check(tmp_path)
    standing = ('before: standing backlog: 1 open structure issue (declarations AvailabilityStatus) '
                '-> not blocking; flowguard check --static --all')
    assert code == 0 and _block(text)[1:] == [standing], text
    code, text = _check(tmp_path, '--all')
    # b/contracts.py and b/kinds.py keep the folder in the name of the a/ files (D17)
    declaration_step = "these declarations differ in their values; whether they must differ is the owner's decision; " \
        'python -m flowguard known add declarations:{} --act leave --why TEXT records that'
    assert code == 0 and _block(text)[1:] == [
        'before: declarations AvailabilityStatus at a/contracts.py:4 was broken at task start -> '
        + declaration_step.format('AvailabilityStatus')], text
    cfg = load_config(tmp_path)
    original = report_slot(cfg, cache.REPO)
    (tmp_path / 'b/kinds.py').write_text('from typing import Literal\nKind = Literal["member", "guest", "staff"]\n', encoding='utf-8')
    code, text = _check(tmp_path)
    difference = ("declarations Kind: a/kinds.py:2 declares 'guest' | 'member'; "
                  "b/kinds.py:2 declares 'guest' | 'member' | 'staff'")
    impact, summary = _compact_impact(text, 'a/kinds.py', 'b/kinds.py')
    assert code == 0 and _block(text)[1:] == [impact, standing], text
    assert summary == f'impact: {difference} -> these declarations differ in their values', text
    receipt = _cli_fixture.last(tmp_path)
    assert f'impact: {difference} -> {declaration_step.format("Kind")}' in receipt.splitlines(), receipt
    current = report_slot(cfg, cache.REPO)
    assert current['stamp'] > original['stamp']
    assert [(line['kind'], line['text'], line['step']) for line in current['lines'] if line['name'] == 'declarations:Kind'] == [
        ('impact', difference, declaration_step.format('Kind'))]


def test_two_typescript_union_declarations_with_different_members_are_a_lead(tmp_path):
    _project(tmp_path, {'backend/src/lending.ts': "export type LendingStatus = 'DRAFT' | 'ACTIVE' | 'ENDED';\n"})
    (tmp_path / 'frontend/src').mkdir(parents=True)
    (tmp_path / 'frontend/src/lending.ts').write_text("export type LendingStatus = 'DRAFT' | 'ACTIVE';\n", encoding='utf-8')
    code, text = _check(tmp_path)
    impact, summary = _compact_impact(text, 'backend/src/lending.ts', 'frontend/src/lending.ts')
    assert code == 0 and _block(text)[1:] == [impact], text
    difference = ("impact: declarations LendingStatus: backend/src/lending.ts:1 declares 'ACTIVE' | 'DRAFT' | 'ENDED'; "
                  "frontend/src/lending.ts:1 declares 'ACTIVE' | 'DRAFT'")
    assert summary == difference, text
    receipt = _cli_fixture.last(tmp_path)
    assert (
        f"{difference} -> these declarations differ in their values; whether they must differ is the owner's decision; "
        'python -m flowguard known add declarations:LendingStatus --act leave --why TEXT records that'
    ) in receipt.splitlines(), receipt


def test_a_copy_this_change_makes_diverge_from_the_reference_is_new_never_broken_at_task_start(tmp_path):
    """Copy discovery (check): two copies agreed at the task start; the change unregisters one and changes it. Its copies
    finding is this change's (impact), not a problem the task started with (before)."""
    root = _project(tmp_path, {
        'orders.py': '''
            # flowguard: same ACCEPT ref
            def accept(days: int) -> bool:
                return days <= 3

            # flowguard: same ACCEPT
            def preview_accept(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_orders.py': 'from orders import accept, preview_accept\n\n\ndef test_accept():\n    assert accept(3) and preview_accept(2)\n',
    })
    orders = root / 'orders.py'
    orders.write_text(orders.read_text().replace('# flowguard: same ACCEPT\n', '').replace(
        'def preview_accept(days: int) -> bool:\n    return days <= 3', 'def preview_accept(days: int) -> bool:\n    return days <= 4'),
        encoding='utf-8')
    code, text = _check(root)
    shown = _block(text)
    assert code == 0 and not any(line.startswith('before: ') for line in shown), text
    _, summary = _compact_impact(text, 'orders.py')
    divergence = 'impact: copies of ACCEPT: orders.py:preview_accept is a diverged copy of the reference orders.py:accept'
    resembles = 'they resemble the reference accept (structural similarity 1.00)'
    assert summary == f'{divergence} -> {resembles}', text
    receipt = _cli_fixture.last(root)
    assert (
        f'{divergence} -> {resembles}; calling accept or marking each copy same ACCEPT makes them agree; whether they must '
        "stay separate is the owner's decision; if they must: python -m flowguard known add copies:ACCEPT --act ignore --why TEXT"
    ) in receipt.splitlines(), receipt


def test_copies_meant_to_differ_are_recorded_by_known_add_with_act_ignore(tmp_path):
    """5.0 removed distinct: the copies finding's step names `known add ... --act ignore` instead, and that entry takes
    the copy out of the block (the copies family is one an automatic structure check finds)."""
    root = _project(tmp_path, {
        'orders.py': '''
            # flowguard: same ACCEPT ref
            def accept(days: int) -> bool:
                return days <= 3

            def preview_accept(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_orders.py': 'from orders import accept, preview_accept\n\n\ndef test_accept():\n    assert accept(3) and preview_accept(2)\n',
    })
    orders = root / 'orders.py'
    orders.write_text(orders.read_text().replace('def preview_accept(days: int) -> bool:\n    return days <= 3',
                                                 'def preview_accept(days: int) -> bool:\n    return days <= 4'), encoding='utf-8')
    impact = 'impact: copies of ACCEPT: orders.py:preview_accept is a diverged copy of the reference orders.py:accept'
    code, text = _check(root)
    assert code == 0 and any(line.startswith(impact) for line in _block(text)), text
    from contextlib import closing
    from flowguard.intent import owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build
    with closing(build(root)) as graph:
        found = owners.check_findings(load_config(root), graph, anchors.collect(graph))
    step = next(issue.step for issue in found.issues if issue.name == 'copies:ACCEPT')
    assert step == ('they resemble the reference accept (structural similarity 1.00); calling accept or marking each copy '
                    "same ACCEPT makes them agree; whether they must stay separate is the owner's decision; if they must: "
                    'python -m flowguard known add copies:ACCEPT --act ignore --why TEXT'), step
    assert _cli_fixture.main(['--root', root, 'known', 'add', 'copies:ACCEPT', '--act', 'ignore', '--why',
                              'the preview accepts a fourth day on purpose']) == 0
    code, text = _check(root)
    assert code == 0 and not any(line.startswith(impact) for line in _block(text)), text
    assert 'loosened: known.copies-accept added with act = "ignore"' in text, text


def test_the_python_check_names_a_typescript_rule_and_the_route_that_can_observe_it(tmp_path):
    # Planning Tool's three ISO week copies are TypeScript; a rule bound to them was red with "home gone" and a
    # ModuleNotFoundError, as if the function had been deleted.
    _project(tmp_path, {
        'src/weeks.ts': '// flowguard: same ISO_WEEKS_IN_YEAR\nexport function weeks(year: number) { return 52; }\n',
        'tests/intent/iso_weeks.py': '''
            from flowguard.intent import rule, row

            @rule("ISO_WEEKS", decides="weeks in a year", fields={"year": int}, source="assumed: test", anchor="ISO_WEEKS_IN_YEAR")
            def ISO_WEEKS(year):
                return 52
        ''',
        'tests/test_flowguard_intent.py': 'def test_flowguard_intent(request):\n'
                                          '    from flowguard.intent.plugin import sentinel\n    sentinel(request.config)\n'})
    from flowguard.intent import vitest
    from flowguard.intent.config import load_config
    for wired in (False, True):
        if wired:
            package = tmp_path / 'package.json'
            package.write_text('{"scripts":{"test":"vitest run"}}', encoding='utf-8')
            vitest.wire(load_config(tmp_path), package)
            assert vitest.adapter_registered(tmp_path)
        code, text = _check(tmp_path)
        assert code == 0 and 'home gone' not in text and 'ModuleNotFoundError' not in text, text
        assert 'is not Python' not in text and 'red: rule ISO_WEEKS' not in text
        [notice] = [line for line in _block(text) if line.startswith('not checked in this run:')]
        route = "the project's Vitest run with the FlowGuard adapter checks it" if wired else "check it by hand"
        assert notice == f'not checked in this run: rule ISO_WEEKS (weeks.ts:weeks) -> {route}', text
        standalone = _pytest(tmp_path)
        assert standalone.returncode == 0 and standalone.stdout.splitlines().count(notice) == 1, standalone.stdout
        assert _cli_fixture.last(tmp_path).count(route) == 1
    declaration = tmp_path / 'tests/intent/iso_weeks.py'
    original = declaration.read_text(encoding='utf-8')
    declaration.write_text(original.replace('assumed: test', 'bad source'), encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 1 and 'source needs' in text and route not in text, text
    assert 'FlowGuard code failed' not in text and route not in _cli_fixture.last(tmp_path), text
    declaration.write_text(original, encoding='utf-8')
    (tmp_path / 'src/weeks.ts').write_text('export function weeks(year: number) { return 52; }\n', encoding='utf-8')
    code, text = _check(tmp_path)
    assert code == 1 and 'anchor gone: ISO_WEEKS_IN_YEAR' in text, text


# ---- what a copies finding says (5.1, R101: what was found, where the copies differ, and who decides) -----------

ANCESTRY = '''
    def display_ancestry(nodes, start):
        chain, seen, current = [], set(), nodes.get(start)
        while current is not None:
            if current["id"] in seen:
                {cycle}
            seen.add(current["id"])
            chain.append(current["code"])
            current = nodes.get(current.get("parent"))
        return ".".join(reversed(chain))
'''


def _decides(name, resemble, agree):
    """The step of a copies finding, as 5.1 words it: how its copies resemble, what makes them agree, who decides."""
    return (f"{resemble}; {agree}; whether they must stay separate is the owner's decision; "
            f'if they must: python -m flowguard known add {name} --act ignore --why TEXT')


def test_two_copies_a_task_adds_apart_are_one_impact_line_whose_detail_locates_the_first_difference(tmp_path):
    # PTW-4.252-2: Planning Tool's frontend and backend each kept a parent-chain function; 5.0.1 printed one impact line
    # per copy (`app/psp.py:display_ancestry has another body than the same-named display_ancestry in web/psp.py -> fix
    # it, or say why in your report`, and the same of web/psp.py), and `show --last` added only the finding's name: where
    # they differ (a cycle breaks the loop in one, raises in the other) was left to reading both files.
    _project(tmp_path, {'app/__init__.py': '', 'web/__init__.py': '', 'app/base.py': 'x = 1\n'})
    (tmp_path / 'app/psp.py').write_text(textwrap.dedent(ANCESTRY.format(cycle='break')).lstrip(), encoding='utf-8')
    (tmp_path / 'web/psp.py').write_text(textwrap.dedent(ANCESTRY.format(cycle='raise ValueError("cycle")')).lstrip(), encoding='utf-8')
    (tmp_path / 'web/view.py').write_text('from web.psp import display_ancestry\n\n\ndef render(nodes):\n'
                                          '    return display_ancestry(nodes, "root")\n', encoding='utf-8')
    step = _decides('copies:display_ancestry', 'they resemble (structural similarity 0.87)',
                    'keeping one implementation or marking each copy same DISPLAY_ANCESTRY makes them agree')
    code, text = _check(tmp_path, '--static')
    impact, summary = _compact_impact(text, 'app/psp.py', 'web/psp.py')
    evidence = 'impact: copies display_ancestry: app/psp.py:display_ancestry and web/psp.py:display_ancestry differ'
    assert code == 0 and _block(text)[1:] == [impact], text
    assert summary == f'{evidence} -> they resemble (structural similarity 0.87)', text
    shown = _cli_fixture.last(tmp_path).splitlines()
    line = shown.index(f'{evidence} -> {step}')
    assert shown[line + 1:line + 7] == [
        '    app/psp.py:1 display_ancestry(nodes, start): called by no function through a call the map resolved',
        '    web/psp.py:1 display_ancestry(nodes, start): structural similarity 0.87 to the first copy; called by 1 function '
        'through a resolved call: render (web/view.py:4)',
        '    first difference: app/psp.py:5 break | web/psp.py:5 raise ValueError("cycle")',
        '    at app/psp.py:display_ancestry',
        '    at web/psp.py:display_ancestry',
        '    finding copies:display_ancestry'], shown


LITERAL = '''
    import ast


    def _literal(tree, name):
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(node.value)
        raise {missing}
'''


def test_a_copy_that_must_stay_separate_is_recorded_by_the_route_its_step_names_and_leaves_the_brief(tmp_path):
    # PEMEL23-15a, PEMEL23-15b: PEMEL Studio's build script must not import the app, so its `_literal` helper is a copy on
    # purpose. 5.0.1 said `before: copies _literal at ... was broken at task start` and named no route: the issue's own
    # step (`keep one implementation and call it elsewhere; ...; rename intentionally different functions`) was printed
    # nowhere, a new copy's impact line said `fix it, or say why in your report`, `known add` from a run that touched one
    # copy recorded that copy alone, and every brief said `1 open structure issues; highest severity: copy _literal`.
    from flowguard.intent.config import load_config
    from flowguard.intent.health import brief_content
    from tests.intent_engine.test_static_check import _flowguard, _static_details
    _project(tmp_path, {'src/app/__init__.py': '', 'src/app/model_source.py': LITERAL.format(missing='KeyError(name)'),
                        'packaging/build_runtime.py': LITERAL.format(missing='LookupError("missing " + name)'),
                        'tests/test_l.py': 'import ast\nfrom app.model_source import _literal\n\n\ndef test_l():\n'
                                           '    assert _literal(ast.parse("A = 1"), "A") == 1\n'},
             pyproject='[tool.pytest.ini_options]\npythonpath = ["src", "."]\n')
    step = _decides('copies:_literal', 'they resemble (structural similarity 1.00)',
                    'keeping one implementation or marking each copy same LITERAL makes them agree')
    review_step = step.replace('1.00', '0.89').replace(
        'known add copies:_literal --act ignore --why TEXT',
        'known add "copies:_literal" --act reviewed --why TEXT --evidence TEXT')
    code, text = _static_details(tmp_path)
    assert code == 0 and _block(text)[1:] == [
        'before: copies _literal at build_runtime.py:_literal differed from model_source.py:_literal at task start -> '
        + review_step], text
    brief, records = brief_content(load_config(tmp_path))
    assert not records
    assert brief == ['1 open structure issue; highest severity: copy _literal (last check; check --static --all lists each '
                     'with its next step, check --all also copies that drifted apart)'], brief
    source = tmp_path / 'src/app/model_source.py'
    source.write_text(source.read_text(encoding='utf-8').replace('raise KeyError(name)', 'raise KeyError("no " + name)'),
                      encoding='utf-8')
    code, text = _check(tmp_path, '--static')            # R99: one touched copy and the independent standing total.
    finding = ('before: copies _literal at model_source.py:_literal differed from build_runtime.py:_literal at task start '
               '-> there at task start; yours to change if your task is about it')
    headline, *block = _block(text)
    impact, before = block
    assert impact == ('impact: model_source.py:_literal changed; same-named peers: build_runtime.py:_literal '
                      '-> check whether they need the same edit'), text
    assert code == 0 and before.startswith('before: standing backlog: 1 open structure issue (copy _literal)'), text
    status, full = _flowguard(tmp_path, 'show', '--last', '--full')
    assert status == 0 and headline in full, full
    shown = full.splitlines()
    shown_line = finding.replace('model_source.py', 'src/app/model_source.py').replace('build_runtime.py', 'packaging/build_runtime.py')
    assert shown[shown.index(shown_line) + 1:][:3] == [
        '    packaging/build_runtime.py:4 _literal(tree, name): called by no function through a call the map resolved',
        '    src/app/model_source.py:4 _literal(tree, name): structural similarity 1.00 to the first copy; called by no '
        'function through a call the map resolved',
        '    first difference: packaging/build_runtime.py:10 raise LookupError("missing " + name) | '
        'src/app/model_source.py:10 raise KeyError("no " + name)'], shown
    assert f'    {step}' in shown and '    this change edits _literal' in shown and '    finding copies:_literal' in shown
    code, out = _flowguard(tmp_path, 'known', 'add', 'copies:_literal', '--act', 'ignore', '--why',
                           'the build script must not import the app')
    assert code == 0 and ('known.copies-_literal added to .flowguard/known.toml: act ignore, sites '
                          'src/app/model_source.py:_literal, packaging/build_runtime.py:_literal, finding copies:_literal') in out, out
    code, text = _check(tmp_path, '--static', '--all')
    assert code == 0 and _block(text)[1:] == ['loosened: known.copies-_literal added with act = "ignore" -> name it in your '
                                              "report; loosening an agreement is the owner's decision"], text
    assert brief_content(load_config(tmp_path)) == ([], '')


SECTION = '''
    def _section({title}, {rows}):
        {lines} = [{title}]
        for {row} in {rows}:
            {lines}.append(" {mark} " + {shown}({row}))
        return "\\n".join({lines})


    def build_{key}(rows):
        return _section("{key}", rows)
'''


def test_a_third_copy_a_task_adds_names_the_copies_it_differs_from_and_its_detail_each_copy(tmp_path):
    # PEMEL17-20: three private helpers of PEMEL Studio's reports walk the same pattern for three callers; 5.0.1 printed
    # `impact: copies _section: app/report_c.py:_section has another body than the same-named _section in
    # app/report_a.py, app/report_b.py -> fix it, or say why in your report` and the finding's name, with no
    # similarity, signature, caller or difference.
    from tests.intent_engine.test_static_check import _flowguard

    def section(key, title, rows, lines, row, mark, shown):
        return SECTION.format(key=key, title=title, rows=rows, lines=lines, row=row, mark=mark, shown=shown)
    _project(tmp_path, {'app/__init__.py': '', 'app/report_a.py': section('a', 'title', 'rows', 'lines', 'row', '-', 'str'),
                        'app/report_b.py': section('b', 'heading', 'items', 'out', 'item', '*', 'repr')})
    (tmp_path / 'app/report_c.py').write_text(textwrap.dedent(section('c', 'name', 'entries', 'parts', 'entry', '+', 'format')).lstrip(),
                                              encoding='utf-8')
    step = _decides('copies:_section', 'they resemble (structural similarity 1.00)',
                    'keeping one implementation or marking each copy same SECTION makes them agree')
    impact = f'impact: copies _section: report_c.py:_section and report_a.py:_section, report_b.py:_section differ -> {step}'
    standing = ('before: standing backlog: 1 open structure issue (copy _section) '
                '-> not blocking; flowguard check --static --all')
    code, text = _check(tmp_path, '--static')
    headline, *block = _block(text)
    [shown, backlog] = block
    assert code == 0 and backlog == standing and shown.startswith('impact: copies _section: '), text
    assert all(f'report_{name}.py:_section' in shown for name in 'abc'), shown
    status, full = _flowguard(tmp_path, 'show', '--last', '--full')
    assert status == 0 and headline in full, full
    shown = full.splitlines()
    line = shown.index(impact.replace('report_', 'app/report_'))
    assert shown[line + 1:line + 10] == [
        '    app/report_a.py:1 _section(title, rows): called by 1 function through a resolved call: build_a (app/report_a.py:8)',
        '    app/report_b.py:1 _section(heading, items): structural similarity 1.00 to the first copy; called by 1 function '
        'through a resolved call: build_b (app/report_b.py:8)',
        '    app/report_c.py:1 _section(name, entries): structural similarity 1.00 to the first copy; called by 1 function '
        'through a resolved call: build_c (app/report_c.py:8)',
        '    first difference: app/report_a.py:1 def _section(title, rows): | app/report_b.py:1 def _section(heading, items):',
        '    first difference: app/report_a.py:1 def _section(title, rows): | app/report_c.py:1 def _section(name, entries):',
        '    at app/report_c.py:_section',
        '    at app/report_a.py:_section',
        '    at app/report_b.py:_section',
        '    finding copies:_section'], shown


def test_structural_copy_group_reuses_body_differences_but_reads_distant_caller(tmp_path, monkeypatch):
    from contextlib import closing
    from flowguard.intent import health, owners
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    def section(key, mark, shown):
        return SECTION.format(key=key, title='title', rows='rows', lines='lines', row='row', mark=mark, shown=shown)

    _project(tmp_path, {'app/__init__.py': '', 'app/report_a.py': section('a', '-', 'str'),
                        'app/report_b.py': section('b', '*', 'repr'), 'app/report_c.py': section('c', '+', 'format')})
    cfg = load_config(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    with closing(build(tmp_path, workers=1)) as graph:
        initial = health.copies(owners.Change(cfg, graph, base), anchors.collect(graph), reuse=True)
    assert len(initial.issues) == 1
    difference, calls = health._difference_lines, []

    def capture(*args):
        calls.append(1)
        return difference(*args)

    monkeypatch.setattr(health, '_difference_lines', capture)
    (tmp_path / 'remote.py').write_text('from app.report_c import _section\n\ndef second_caller():\n    return _section("t", [])\n')
    with closing(build(tmp_path, workers=1)) as graph:
        index = anchors.collect(graph)
        current = health.copies(owners.Change(cfg, graph, base), index, reuse=True)
        assert not calls
        assert current == health.copies(owners.Change(cfg, graph, base), index)
    assert any('second_caller (remote.py:3)' in line for line in current.issues[0].detail)
    assert current.issues[0].files == {'app/report_a.py', 'app/report_b.py', 'app/report_c.py'}


def test_a_copies_line_names_only_the_copies_whose_body_differs_from_its_own(tmp_path):
    # 5.0.1 named every other copy: of three copies two of which have one body, `b/m.py:f has another body than the
    # same-named f in a/m.py, c/m.py`, though c/m.py holds b's body.
    body = ('def f(items, rate):\n    total = 0\n    for item in items:\n        if item > {limit}:\n'
            '            total += item * rate\n        else:\n            total += item\n    return round(total, 2)\n')
    _project(tmp_path, {'base.py': 'x = 1\n'})
    for folder, limit in (('a', 10), ('b', 20), ('c', 20)):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / 'm.py').write_text(body.format(limit=limit), encoding='utf-8')
    step = _decides('copies:f', 'they resemble (structural similarity 1.00)', 'keeping one implementation or marking each copy same F makes them agree')
    code, text = _check(tmp_path, '--static', '--all')
    assert code == 0 and _block(text)[1:] == [f'impact: copies f: {said} -> {step}' for said in (
        'a/m.py:f and b/m.py:f, c/m.py:f differ', 'b/m.py:f and a/m.py:f differ', 'c/m.py:f and a/m.py:f differ')], text


def test_copy_peer_impact_counts_edits_in_each_same_named_group(tmp_path):
    body = '''\
def {name}(items, rate):
    total = 0
    for item in items:
        if item > {limit}:
            total += item * rate
        else:
            total += item
    return round(total, 2)
'''

    def source(invoice, shipping):
        return (body.format(name='scale_invoice', limit=invoice) + '\n\n'
                + body.format(name='round_shipping', limit=shipping))

    _project(tmp_path, {'a.py': source(10, 1), 'b.py': source(20, 2), 'c.py': source(30, 3)})
    (tmp_path / 'a.py').write_text(source(40, 4), encoding='utf-8')
    (tmp_path / 'b.py').write_text(source(50, 2), encoding='utf-8')

    code, text = _check(tmp_path, '--static')
    assert code == 0 and ': 0 red' in _block(text)[0], text
    cues = [line for line in _cli_fixture.last(tmp_path).splitlines() if 'same-named peers:' in line]
    assert cues == ['impact: a.py:round_shipping changed; same-named peers: b.py:round_shipping, c.py:round_shipping '
                    '-> check whether they need the same edit'], cues


def test_copy_peer_impact_leaves_out_an_edit_that_only_respells_the_copys_own_locals(tmp_path):
    # Round 31 control K5: renaming `sum` to `subtotal` in one of two similar `bandTotal` functions changes nothing it
    # does, yet 7.0's candidate said `impact: preview-total.ts:bandTotal changed; same-named peers: ...`. A respelled
    # parameter (a Python caller may pass it by name) or a changed value still names the peers.
    ts = ("export function total(items: number[], rate: number): number {{\n  let sum = 0;\n"
          "  for (const item of items) {{\n    if (item > {limit}) {{ sum += item * rate; }} else {{ sum += item; }}\n  }}\n"
          "  try {{ sum += 0; }} catch (err) {{ console.log(err); }}\n  return Math.round(sum * 100) / 100;\n}}\n")
    py = ("def charge(items, rate):\n    total_ = 0\n    for item in items:\n"
          "        total_ += item * rate if item > {limit} else item\n    keep = lambda value: value + total_\n"
          "    return round(keep(0), 2)\n")
    _project(tmp_path, {'src/a.ts': ts.format(limit=10), 'src/b.ts': ts.format(limit=20),
                        'a.py': py.format(limit=10), 'b.py': py.format(limit=20)})

    def cues(ts_text, py_text):
        (tmp_path / 'src/a.ts').write_text(ts_text, encoding='utf-8')
        (tmp_path / 'a.py').write_text(py_text, encoding='utf-8')
        code, text = _check(tmp_path, '--static')
        assert code == 0 and ': 0 red' in _block(text)[0], text
        return [line.partition(' changed;')[0] for line in _cli_fixture.last(tmp_path).splitlines()
                if 'same-named peers:' in line]

    def respell(text, *pairs):
        for old, new in pairs:
            text = re.sub(rf'\b{old}\b', new, text)
        return text

    respelled_ts = respell(ts.format(limit=10), ('sum', 'subtotal'), ('item', 'entry'), ('err', 'error'))
    respelled_py = respell(py.format(limit=10), ('total_', 'subtotal'), ('item', 'entry'), ('value', 'v'))
    assert cues(respelled_ts, respelled_py) == []
    assert cues(respelled_ts.replace('rate', 'factor'), respelled_py.replace('rate', 'factor')) == [
        'impact: a.py:charge', 'impact: src/a.ts:total']
    assert cues(respelled_ts.replace('> 10', '> 30'), respelled_py.replace('> 10', '> 30')) == [
        'impact: a.py:charge', 'impact: src/a.ts:total']
