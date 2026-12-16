"""Release yardstick exercised by ordinary project runners.

A checks that a crowded task brief still accounts for all owner decisions.
B covers marked and unmarked copies that may otherwise be left unchecked.
C makes fallback relaxations visible without failing ordinary project tests.
"""
from contextlib import closing
import re
import tomllib

import pytest

from flowguard.intent import cache, cli, ledger
from flowguard.structure import build
from tests._pure_helpers import git, write
from tests.intent_engine import _cli_fixture
from tests.intent_engine import test_default_runtime_signals as python_runs
from tests.intent_engine import test_ledger as fallback_runs
from tests.intent_engine import test_owner_copies as copy_runs
from tests.intent_engine import test_session_brief as brief
from tests.intent_engine import test_static_check as static_runs
from tests.intent_engine import test_vitest_adapter as vitest_runs
from tests.intent_engine.test_ledger import shop


# A. Keep every owner decision in view.


def test_stale_block_notice_kept_in_full_brief(tmp_path, capsys):
    root, cfg = brief.project(tmp_path, rules=0)
    start = cache.session_baseline(cfg, remember=True)
    brief.rules_toml(root, [
        (f'r{number:02d}', f'Rule number {number}.', 'doc SPEC.txt "The fourth day stays refused."')
        for number in range(15)
    ])
    rule_file = root / '.flowguard/rules.toml'
    with rule_file.open('a', encoding='utf-8') as file:
        file.write('[rule.incomplete]\ntext = "No source yet."\n')
    brief._known(root, [(f'k{n:02d}', 'ask', f'question {n}', '') for n in range(20)])
    (root / 'AGENTS.md').write_text(brief.RULES_43, encoding='utf-8')
    tests = root / 'tests/test_values.py'
    tests.write_text(''.join(f'def test_value_{n}():\n    assert False\n\n' for n in range(3)), encoding='utf-8')
    with cache.task_writer(cfg) as con:
        con.executemany('INSERT INTO reading VALUES(?,?,?,?,?,?,?)',
                        [(f'tests/test_values.py::test_value_{n}', 'failed', 'test', 'assert False', 'call', 0.0, 1.0)
                         for n in range(3)])
    brief._last_run(cfg, start, [
        ('red', f'values:Order.field{number}', 'app:eligible',
         f'values Order.field{number} disagree', 'use the expected value', ('app.py:eligible',))
        for number in range(5)
    ])
    brief.git(root, 'add', '.')
    brief.git(root, 'commit', '--quiet', '-m', 'Finish the previous task')
    # Older saved map summaries can contain these three advisory lines without the unified inventory.
    with closing(build(root, workers=1)) as graph, graph.con:
        cache.save_structure(graph.con, dict(count=1, top=['labels STATUS'], writers=1, writer_fields=['Order.field'],
                                             regions=1, unwritable=0))
    expected = tomllib.loads(rule_file.read_text(encoding='utf-8'))['rule']
    assert len(expected) == 16
    assert cli.main(['--root', str(root), 'new-task']) == 0
    lines = capsys.readouterr().out.splitlines()
    rules = [line for line in lines if line.startswith('rule.')]
    extra = re.search(r'\+(\d+) more: python -m flowguard show rules', rules[-1]) if rules else None
    assert len(rules) + (int(extra[1]) if extra else 0) == len(expected), lines
    assert rules[0].startswith(f'rule.{next(iter(expected))} (AI summary):') and '(1 invalid)' in rules[-1], lines
    assert len(lines) == 8, lines
    assert lines[-1] == (
        f'AGENTS.md holds a FlowGuard rules block that differs ({brief.VERSION}, rules 1,2,3,4,5,6,7): '
        'python -m flowguard init rewrites it'), lines
    assert any('5 red from the previous task are now before; 3 tests failed' in line for line in lines), lines
    assert cli.show_catalog(cfg, 'rules') == 1
    catalog = capsys.readouterr().out
    assert all(f'rule.{identifier}:' in catalog for identifier in expected if identifier != 'incomplete'), catalog
    assert 'input rules-entry:rule.incomplete:' in catalog, catalog


# B. Say which copies remain unchecked.


def test_static_routes_each_unchecked_agreement_to_its_own_language_adapter(tmp_path):
    original_py = '# flowguard: same PY_LIMIT\ndef limit(n: int) -> bool:\n    return n > 3\n'
    original_ts = '// flowguard: same TS_LIMIT\nexport function limit(n: number) { return n > 3; }\n'
    root = static_runs._commit(tmp_path, {
        'a.py': original_py, 'b.py': original_py,
        'a.ts': original_ts, 'b.ts': original_ts,
        'pytest.ini': '[pytest]\naddopts = -p flowguard.intent.plugin\n',
    })
    static_runs._write(root, {
        'b.py': original_py.replace('n > 3', 'n >= 3'),
        'b.ts': original_ts.replace('n > 3', 'n >= 3'),
    })
    code, text = static_runs._static(root)
    rows = static_runs._lines(text, 'not checked in this run:')
    assert code == 0 and len(rows) == 1, text
    line, = rows
    assert 'same PY_LIMIT (b.py:2) [project tests]' in line, text
    assert 'same TS_LIMIT (b.ts:2) [check by hand]' in line, text
    receipt = _cli_fixture.last(root)
    assert 'same PY_LIMIT (b.py:2) -> the project tests with the FlowGuard plugin compare them' in receipt
    assert 'same TS_LIMIT (b.ts:2) -> check the other copies by hand' in receipt


@pytest.mark.parametrize('entry', ('pytest', 'check'))
def test_compared_copies_keep_argument_only_refusals_in_show_last(tmp_path, capsys, entry):
    python_runs._argument_refusal_project(tmp_path, '''
        from policy import due, preview

        def test_delivery_window():
            assert due('late') is preview('late') is True
            assert due('early') is preview('early') is False
            opaque = object()
            assert due(opaque) is False
            assert due(opaque) is False
            assert preview(object()) is False
    ''')
    if entry == 'pytest':
        result = python_runs._run(tmp_path)
        text = python_runs._text(result)
        assert result.returncode == 0 and '1 passed' in result.stdout, text
    else:
        status = python_runs._flowguard(['check', '--all'], cwd=tmp_path)
        text = python_runs._text(capsys.readouterr().out)
        assert status == 0, text
    assert python_runs._flowguard(['show', '--last', '--full'], cwd=tmp_path) == 0
    saved = python_runs._text(capsys.readouterr().out)
    assert saved.count('DELIVERY_WINDOW: compared on 2 inputs: agree; 3 calls not recorded (non-JSON arguments)') == 1, saved
    assert 'argument value: object is not JSON data' not in saved, saved
    assert 'not compared: due (policy.py:2)' not in text, text
    assert 'not compared: DELIVERY_WINDOW' not in text, text
    assert 'compared on 2 inputs' not in text, text


def test_vitest_reports_compared_copy_inputs_and_counts_argument_only_refusals(vitest_home):
    root = vitest_home / 'argument-refusals'
    source = """
        // flowguard: same FORMATTED
        export function label(value: unknown) {
          if (typeof value !== 'string') return null;
          return value.toLowerCase();
        }
    """
    right_test = """
        import { expect, it } from 'vitest';
        import { label } from '../right/label';
        it('formats the second label', () => {
          expect(label('B')).toBe('b');
          expect(label(undefined)).toBe(null);
        });
    """
    vitest_runs._commit(root, {
        'package.json': '{"name":"argument-refusals","private":true,"type":"module","devDependencies":{"vitest":"' + vitest_runs.VITEST + '"}}',
        'left/label.ts': source,
        'right/label.ts': source,
        'tests/left.test.ts': """
            import { expect, it } from 'vitest';
            import { label } from '../left/label';
            it('formats the first label', () => {
              expect(label('A')).toBe('a');
              expect(label(undefined)).toBe(null);
              expect(label(undefined)).toBe(null);
            });
        """,
        'tests/right.test.ts': right_test,
    })
    assert vitest_runs._flowguard(root, 'init')[0] == 0
    vitest_runs._commit(root, message='wired')
    changed = source.replace('value.toLowerCase()', 'value.trim().toLowerCase()')
    vitest_runs._write(root, {'right/label.ts': changed})
    code, text = vitest_runs._vitest(root, vitest_home, '--pool=forks', '--maxWorkers=2')
    assert code == 0, text
    shown = _cli_fixture.last(root)
    summary = 'FORMATTED: compared on 2 inputs: agree; 3 calls not recorded (non-JSON arguments)'
    assert shown.count(summary) == 1, shown
    block = vitest_runs._block(text)
    assert '0 red' in block[0], text
    assert not any(line.startswith('not compared:') and 'FORMATTED' in line for line in block), text
    assert not any(subject.startswith('FORMATTED') for subject in _cli_fixture.unchecked(root)), shown

    # The top-level result is supported now. The input remains unsupported, so the same three
    # calls must stay out of the comparison even though the copies return different values there.
    vitest_runs._write(root, {
        'right/label.ts': changed.replace('return null;', 'return undefined;'),
        'tests/right.test.ts': right_test.replace('toBe(null)', 'toBeUndefined()'),
    })
    code, text = vitest_runs._vitest(root, vitest_home, '--pool=forks', '--maxWorkers=2')
    assert code == 0 and '0 red' in vitest_runs._block(text)[0], text
    shown = _cli_fixture.last(root)
    assert shown.count(summary) == 1, shown
    assert not any(subject.startswith('FORMATTED') for subject in _cli_fixture.unchecked(root)), shown

    # A call with an unsupported input and unsupported result still needs its original diagnostic.
    vitest_runs._write(root, {
        'right/label.ts': changed.replace('return null;', 'return [undefined];'),
        'tests/right.test.ts': right_test.replace('toBe(null)', 'toEqual([undefined])'),
    })
    code, text = vitest_runs._vitest(root, vitest_home, '--pool=forks', '--maxWorkers=2')
    assert code == 0, text
    shown = _cli_fixture.last(root)
    assert 'FORMATTED: compared on' not in shown, shown
    assert _cli_fixture.unchecked(root)['FORMATTED (right/label.ts:2)'] == [
        'only JSON data arguments and results are recorded']

    # Both ordinary tests still pass when only the other copy disagrees on the first label.
    vitest_runs._write(root, {
        'right/label.ts': changed.replace('return value', "if (value === 'A') return 'other';\n  return value"),
        'tests/right.test.ts': right_test,
    })
    code, text = vitest_runs._vitest(root, vitest_home, '--pool=forks', '--maxWorkers=2')
    assert code == 1 and any(line.startswith('red: same FORMATTED:') for line in vitest_runs._block(text)), text
    shown = _cli_fixture.last(root)
    assert 'FORMATTED: compared on' not in shown, shown


def test_one_edited_unmarked_copy_names_even_a_peer_with_the_same_body(tmp_path):
    date_helper = '''\
function getMondayOfWeek(date: Date): Date {
  const d = new Date(date);
  const day = d.getDay();
  const diff = day === 0 ? %s : 1 - day;
  d.setDate(d.getDate() + diff);
  return d;
}
'''
    files = {'api-calendar.ts': -8, 'chart-card.ts': -6, 'time-controls.ts': -5, 'toolbar.ts': -7}
    copy_runs._project(tmp_path, {file: date_helper % offset for file, offset in files.items()})
    (tmp_path / 'chart-card.ts').write_text(date_helper % -5, encoding='utf-8')

    impact = ('impact: chart-card.ts:getMondayOfWeek changed; same-named peers: api-calendar.ts:getMondayOfWeek, '
              'time-controls.ts:getMondayOfWeek, toolbar.ts:getMondayOfWeek -> check whether they need the same edit')
    for _ in range(2):
        code, text = copy_runs._check(tmp_path, '--static')
        block = copy_runs._block(text)
        assert code == 0 and ': 0 red' in block[0] and block[1:2] == [impact], text
    shown = _cli_fixture.last(tmp_path)
    assert impact in shown and 'differed from api-calendar.ts:getMondayOfWeek at task start' in shown, shown

    # A file touch does not count as a function edit, and simultaneous edits are not a one-sided change.
    (tmp_path / 'time-controls.ts').write_text(date_helper % -4, encoding='utf-8')
    code, text = copy_runs._check(tmp_path, '--static')
    assert code == 0 and 'same-named peers:' not in text, text

    (tmp_path / 'chart-card.ts').write_text(date_helper % -6 + '\nexport const unrelated = 2;\n', encoding='utf-8')
    (tmp_path / 'time-controls.ts').write_text(date_helper % -5, encoding='utf-8')
    code, text = copy_runs._check(tmp_path, '--static')
    assert code == 0 and 'same-named peers:' not in text, text

    (tmp_path / 'chart-card.ts').write_text('// flowguard: same WEEK_START ref\n' + date_helper % -5, encoding='utf-8')
    code, text = copy_runs._check(tmp_path, '--static')
    assert code == 0 and 'same-named peers:' not in text, text


# C. Name newly recorded and widened fallbacks.


def _one_loosening(text):
    rows = [row for row in text.splitlines() if row.startswith('loosened: ')]
    assert len(rows) == 1, text
    return rows[0]


def test_ledger_weakening_names_only_the_affected_handler(shop):
    key = 'src/shop/stock.py:read_stock:KeyError'
    short_key = 'stock.py:read_stock:KeyError'
    source = fallback_runs.LEGACY_CODE + """

def read_stock(first, second, strict, escalate_other):
    try:
        first_amount = first['amount']
    except KeyError:
        if strict:
            raise
        first_amount = 0
    try:
        second_amount = second['amount']
    except KeyError:
        if escalate_other:
            raise
        second_amount = 0
    return first_amount + second_amount
"""
    write(shop, 'src/shop/stock.py', source)
    fallback_runs.add_entry(shop, fallback_runs.entry(key, count=2))
    git(shop, 'add', '-A')
    git(shop, 'commit', '-qm', 'two separately guarded fallbacks')
    assert fallback_runs.cli(shop, 'new-task').returncode == 0

    path = shop / 'src/shop/stock.py'
    changed_text = source.replace('        second_amount = 0', '        second_amount = 2')
    path.write_text(changed_text, encoding='utf-8')
    checked = fallback_runs.cli(shop, 'check', '--static')
    assert checked.returncode == 0 and 'loosened: ' not in checked.stdout, checked.stdout + checked.stderr
    assert 'handler body changed since task start' in _cli_fixture.last(shop)

    line = max(number for number, text in enumerate(source.splitlines(), 1) if text == '    except KeyError:')
    path.write_text(source.replace('        if escalate_other:\n            raise\n', ''), encoding='utf-8')
    for run in (lambda: fallback_runs.cli(shop, 'check', '--static'),
                lambda: fallback_runs.cli(shop, 'check'),
                lambda: fallback_runs.pytest_run(shop),
                lambda: fallback_runs.cli(shop, 'ledger', 'check')):
        checked = run()
        text = checked.stdout + checked.stderr
        assert checked.returncode == 0 and 'red: ledger:' not in text, text
        advisory = _one_loosening(text)
        assert f'{short_key} handler no longer passes on the error at' in advisory
        assert f'stock.py:{line}' in advisory and f'stock.py:{line - 6}' not in advisory
    full = _cli_fixture.last(shop)
    assert f'{key} handler body changed since task start' in full
    assert f'src/shop/stock.py:{line}' in full
    assert 'ledger fallback routing ' in full

    # A caller who documents the change receives the record-change advisory, not two advisories for the same choice.
    updated_reason = 'when a source does not contain an amount the unchanged display treats the missing amount as zero'
    ledger_file = shop / ledger.LEDGER
    entries = ledger_file.read_text(encoding='utf-8')
    ledger_file.write_text(entries.replace(fallback_runs.REASON, updated_reason), encoding='utf-8')
    checked = fallback_runs.cli(shop, 'check', '--static')
    assert checked.returncode == 0, checked.stdout + checked.stderr
    advisory = _one_loosening(checked.stdout)
    assert f'{short_key} entry changed (reason changed)' in advisory and 'no longer passes' not in advisory
    full = _cli_fixture.last(shop)
    assert f'previous reason: {fallback_runs.REASON}' in full and f'current reason: {updated_reason}' in full


def test_ledger_change_uses_its_saved_baseline_without_a_changed_source_file(shop):
    key = 'src/shop/stock.py:lookup:KeyError'
    alternate_rule = 'If a configuration item is absent, the preview displays that item as missing.'
    new_reason = 'missing values are a supported result and are printed as missing in the preview panel'
    write(shop, 'AGENTS.md', '# Rules\n\n' + fallback_runs.RULE + '\n\n' + alternate_rule + '\n')
    fallback_runs.append(shop, fallback_runs.LOOKUP)
    fallback_runs.add_entry(shop, fallback_runs.entry(key))
    git(shop, 'add', '-A')
    git(shop, 'commit', '-qm', 'a described fallback')
    assert fallback_runs.cli(shop, 'new-task').returncode == 0
    path = shop / ledger.LEDGER
    original = path.read_text(encoding='utf-8')
    reason_only = fallback_runs.entry(key, reason=new_reason)
    path.write_text(original.replace(fallback_runs.entry(key), reason_only), encoding='utf-8')
    assert git(shop, 'diff', '--name-only').decode().splitlines() == [ledger.LEDGER]
    checked = fallback_runs.cli(shop, 'check', '--static')
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert 'stock.py:lookup:KeyError entry changed (reason changed)' in _one_loosening(checked.stdout)

    changed = fallback_runs.entry(key, reason=new_reason, rule=dict(file='AGENTS.md', text=alternate_rule))
    path.write_text(original.replace(fallback_runs.entry(key), changed), encoding='utf-8')
    # The first run builds its ledger evidence and the following runs reuse it.
    for argv in (('ledger', 'check'), ('check', '--static'), ('check', '--static')):
        checked = fallback_runs.cli(shop, *argv)
        assert checked.returncode == 0, checked.stdout + checked.stderr
        advisory = _one_loosening(checked.stdout)
        assert 'stock.py:lookup:KeyError entry changed (reason changed, rule changed)' in advisory
    full = _cli_fixture.last(shop)
    assert f'previous rule: AGENTS.md: {fallback_runs.RULE}' in full
    assert f'current rule: AGENTS.md: {alternate_rule}' in full

    code = (shop / 'src/shop/stock.py').read_text(encoding='utf-8')
    write(shop, 'src/shop/stock.py', code.replace(fallback_runs.LOOKUP, '''

def lookup(values, key, strict):
    try:
        return values[key]
    except KeyError:
        if strict:
            raise
    try:
        return values[key.casefold()]
    except KeyError:
        return None


def preview(values):
    try:
        return values['display']
    except KeyError:
        return None
'''))
    new_key = 'src/shop/stock.py:preview:KeyError'
    path.write_text(original.replace(fallback_runs.entry(key), fallback_runs.entry(key, count=2))
                    + fallback_runs.entry(new_key), encoding='utf-8')
    checked = fallback_runs.cli(shop, 'check', '--static')
    assert checked.returncode == 0 and 'red: ledger:' not in checked.stdout, checked.stdout + checked.stderr
    advisories = [row for row in checked.stdout.splitlines() if row.startswith('loosened: ')]
    step = "name it in your report; loosening an agreement is the owner's decision"
    assert advisories == [
        f'loosened: ledger: stock.py:lookup:KeyError entry changed (count +1) -> {step}',
        f'loosened: ledger: stock.py:preview:KeyError entry added -> {step}',
    ], checked.stdout
    full = _cli_fixture.last(shop)
    assert f'{new_key} entry added' in full and 'count: 1 to 2' in full


def test_a_new_registered_fallback_is_named_without_becoming_red(shop):
    fallback_runs.append(shop, fallback_runs.LOOKUP)
    key = 'src/shop/stock.py:lookup:KeyError'
    fallback_runs.add_entry(shop, fallback_runs.entry(key))
    checked = fallback_runs.cli(shop, 'check', '--static')
    text = checked.stdout + checked.stderr
    assert checked.returncode == 0 and 'red: ledger:' not in text, text
    advisory = _one_loosening(text)
    assert 'stock.py:lookup:KeyError entry added' in advisory, advisory
    assert f'{key} entry added' in _cli_fixture.last(shop)
