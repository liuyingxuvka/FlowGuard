"""The vitest execution side: ecma facts it shares with check --static, the plan, init wiring, and real vitest runs.

The real runs need node and npm (GitHub runners have both): a session installs vitest into a temporary folder.
If either is missing or the install fails, the test fails with the reason; nothing is skipped.
"""
from tests.intent_engine._cli_fixture import report_slot
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest

from flowguard import __version__
from flowguard.intent import signals
from flowguard.map.requests import store_request
from tests.intent_engine import _cli_fixture
from tests.intent_engine._cli_fixture import SOURCE, display_text

VITEST = '4.1.11'
# why a run observes nothing (`vitest.prepare`), as a reader reads it
OFF = 'no edited functions, agreement calls or ledger catches to observe in this package'


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, text=True, timeout=30).stdout


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')


def _commit(root, files=(), message='fixture baseline'):
    _write(root, {'.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\nnode_modules/\naudit.log\n', **dict(files)})
    if not (root / '.git').exists():
        _git(root, 'init', '-q', '-b', 'main')
        _git(root, 'config', 'core.autocrlf', 'false')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', message)
    return root


def _flowguard(root, *arguments):
    result = subprocess.run([sys.executable, '-c', _cli_fixture._BOOT, SOURCE, 'unused-marker', '', '--root', str(root), *arguments],
                            cwd=root, capture_output=True, encoding='utf-8', timeout=180,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8'))
    return result.returncode, display_text(result)


def _environment():
    return dict(os.environ, FLOWGUARD_PYTHON=sys.executable, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
                PYTHONPATH=SOURCE + os.pathsep + os.environ.get('PYTHONPATH', ''))


def _prepare(root):
    run = subprocess.run([sys.executable, '-m', 'flowguard.intent.vitest', 'prepare', '--root', str(root)], cwd=root,
                         capture_output=True, encoding='utf-8', timeout=180, env=_environment())
    assert run.returncode == 0, run.stdout + run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


FEES = {
    'src/fees/limits.ts': '''
        export const FREE_DAYS = 3;
        export const BASE_CHARGE = 5;
    ''',
    'src/fees/late-fee.ts': '''
        const BASE_CHARGE = 5, FREE_DAYS = 3;

        export function lateFee(days: number, member: boolean): number {
          if (days > FREE_DAYS) {
            return BASE_CHARGE + (days - FREE_DAYS) * (member ? 1 : 2);
          }
          return 0;
        }
    ''',
    'src/preview/fee-preview.ts': '''
        // The checkout preview's own copy of the same judgment.
        export const lateFee = (days: number, member: boolean): number =>
          days > 3 ? 5 + (days - 3) * 2 : 0;
    ''',
    'src/effects/audited.ts': '''
        import { appendFileSync } from 'node:fs';

        export function auditedFee(days: number): number {
          appendFileSync(new URL('../../audit.log', import.meta.url), `fee ${days}\\n`);
          return days > 3 ? days * 2 : 0;
        }

        const prisma = { employee: { count: (limit: number) => Math.min(limit, 7) } };

        export function activeCount(limit: number): number {
          return limit > 0 ? prisma.employee.count(limit) : 0;
        }
    ''',
    'tests/fees.test.ts': '''
        import { expect, it } from 'vitest';
        import { lateFee } from '../src/fees/late-fee';
        import { lateFee as previewFee } from '../src/preview/fee-preview';
        import { activeCount, auditedFee } from '../src/effects/audited';

        it('charges a base fee after the free days', () => {
          expect(lateFee(5, false)).toBe(9);
          expect(lateFee(2, true)).toBe(0);
          expect(previewFee(6, false)).toBe(11);
        });

        it('audits a fee and counts', () => {
          expect(auditedFee(4)).toBe(8);
          expect(activeCount(3)).toBe(3);
        });
    ''',
    'tests/intent/fee_rules.py': '''
        from flowguard.intent import rule


        @rule("FEE_WINDOW", decides="late fee", fields={"days": int, "member": bool},
              source="assumed: three free days, then 5 plus 1 a day for members and 2 a day for others",
              anchor="LATE_FEE")
        def FEE_WINDOW(days, member):
            if days <= 3:
                return 0
            return 5 + (days - 3) * (1 if member else 2)
    ''',
}


def _sensor(root, file, before, name):
    path = root / file
    text = path.read_text(encoding='utf-8')
    path.write_text(text.replace(before, f'// flowguard: same {name}\n' + before, 1), encoding='utf-8', newline='\n')


# ---- ecma facts shared by check --static and the execution side --------------------------------------

def test_comparisons_with_constant_names_and_table_lookups_fold_through_imports(tmp_path):
    from contextlib import closing
    from flowguard.intent.anchors import collect
    from flowguard.structure import build
    _write(tmp_path, {
        'src/limits.ts': '''
            export const FREE_DAYS = 3;
            export const LABELS = { ACTIVE: 'Active', RETIRED: 'Retired' } as const;
        ''',
        'src/fee.ts': '''
            import { FREE_DAYS, LABELS } from './limits';
            const MAX = 10;
            const Kind = { A: 'a', B: 'b' };

            // flowguard: same FEE
            export function fee(days: number, kind: string): number {
              if (days > FREE_DAYS && days <= MAX) return 1;
              if (kind === Kind.A) return 2;
              return 0;
            }

            // flowguard: same LABEL
            export const label = (status: string) => LABELS[status] ?? 'x';

            // flowguard: same
            export function broken() {}
        ''',
    })
    with closing(build(tmp_path)) as graph:
        numbers = {(row['function'], row['value'], row.get('name')) for row in graph.numbers()}
        strings = {(row['function'], row['value'], row.get('name')) for row in graph.literals(contexts={'compare'})}
        keys = [(row['function'], row['name'], row['keys']) for row in graph.lookup_keys()]
        index = collect(graph)
    assert {('fee', 3, 'FREE_DAYS'), ('fee', 10, 'MAX')} <= numbers, numbers
    assert ('fee', 'a', 'Kind.A') in strings, strings
    assert keys == [('label', 'LABELS', ['ACTIVE', 'RETIRED'])], keys
    sensors = [(a.name, a.qual, a.line, a.target_line, [p.name for p in a.parameters]) for a in index.entries if a.kind == 'sensor']
    assert sensors == [('FEE', 'fee', 5, 6, ['days', 'kind']), ('LABEL', 'label', 12, 13, ['status'])], sensors
    assert [issue.message for issue in index.issues] == ['src/fee.ts:15: same needs one NAME: // flowguard: same NAME']


# ---- the plan ----------------------------------------------------------------------------------------

def test_prepare_is_off_without_a_ts_change_and_compares_only_marked_functions(tmp_path):
    """The edit of tint needs an entry observation only, even when its neighbours have agreement recorders."""
    _commit(tmp_path, {
        **{name: text for name, text in FEES.items() if name.startswith('src/')},
        'src/colors.ts': '''
            export const LOW = 30;
            export const FULL = 100;
            const LABELS: Record<string, string> = { TEAM: 'Team', AREA: 'Area' };

            export function band(percent: number): string {
              if (percent > FULL) return 'over';
              return percent > LOW ? 'ok' : 'low';
            }

            export function typeLabel(type: string): string {
              return LABELS[type] ?? type;
            }

            export function tint(percent: number): string {
              return percent > FULL ? 'red' : 'grey';
            }

            export class Grid {
              cell(value: number) { return value > LOW; }
            }
        ''',
    })
    off = OFF
    answer = _prepare(tmp_path)
    assert answer['status'] == 'off' and answer['reason'] == off, answer
    assert answer['seconds'] >= 0
    colors = tmp_path / 'src/colors.ts'
    colors.write_text(colors.read_text(encoding='utf-8').replace("'grey'", "'gray'"), encoding='utf-8')
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    first = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    entry, = first['files'].values()
    assert not entry['points'] and [s['label'] for s in entry['edits']['sites']] == ['src/colors.ts:14 tint']
    _sensor(tmp_path, 'src/fees/late-fee.ts', 'export function lateFee', 'LATE_FEE')
    _sensor(tmp_path, 'src/preview/fee-preview.ts', 'export const lateFee', 'LATE_FEE')
    _sensor(tmp_path, 'src/colors.ts', '  cell(value', 'CELL')
    _sensor(tmp_path, 'src/colors.ts', 'export function band', 'BAND')
    _sensor(tmp_path, 'src/colors.ts', 'export function typeLabel', 'TYPE_LABEL')
    colors.write_text(colors.read_text(encoding='utf-8').replace("'low'", "'under'").replace("?? type", "?? '-'"), encoding='utf-8')
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on' and answer['adapter'].endswith('flowguard/adapters/vitest/index.mjs'), answer
    plan = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    assert [s['label'] for s in plan['files'][colors.as_posix()]['edits']['sites']] == ['src/colors.ts:16 tint']
    points = {point['id']: point for entry in plan['files'].values() for point in entry['points']}
    assert set(points) == {'typescript/src/fees/late-fee.ts:lateFee', 'typescript/src/preview/fee-preview.ts:lateFee',
                           'typescript/src/colors.ts:band', 'typescript/src/colors.ts:typeLabel'}, points  # never tint
    band, label = points['typescript/src/colors.ts:band'], points['typescript/src/colors.ts:typeLabel']
    assert band['anchored'] and band['name'] == 'BAND' and band['bounds'] == [30, 100], band
    assert band['changed'] and band['marked'] and label['changed'] and label['name'] == 'TYPE_LABEL', (band, label)
    assert band['numbers'] == [30, 100]  # neighbours are made only from calls recorded by the tests
    assert 'const LOW = 30' in band['source'] and 'const FULL = 100' in band['source']
    assert label['strings'] == ['AREA', 'TEAM', '<other>'], label
    fee, preview = points['typescript/src/fees/late-fee.ts:lateFee'], points['typescript/src/preview/fee-preview.ts:lateFee']
    assert fee['anchored'] and fee['params'] == ['days', 'member'] and fee['form'] == 'function', fee
    assert preview['form'] == 'const' and preview['line'] == 3 and [copy['id'] for copy in preview['copies']] == [fee['id']], preview
    assert fee['numbers'] == [0, 1, 2, 3, 5]  # JSON numbers and source constants, no synthetic NaN/grid
    assert 'const FREE_DAYS = 3' in fee['source'] and not fee['skip']
    assert [item['name'] for item in plan['unplanned']] == ['CELL'], plan['unplanned']
    assert 'old_source' in band and 'old_source' in label
    assert 'baselines' not in plan and 'copy_files' not in plan  # no executable project-module imports
    frozen = json.loads(Path(answer['plan']).read_text())
    frozen.pop('prepare_seconds')
    again = _prepare(tmp_path)
    current = json.loads(Path(answer['plan']).read_text())
    assert again['plan'] == answer['plan'] and again['seconds'] == current.pop('prepare_seconds')
    assert current == frozen  # source plan is cached; timing belongs to this invocation


def test_an_unwired_package_still_reports_the_known_entry_an_edit_of_an_unmarked_function_touches(tmp_path):
    """In a package without the static test a known entry is reported only for an edit that touches its site."""
    fee = 'export function fee(days: number): number {{\n  return days * {};\n}}\n'
    entry = '[known.fee]\nsites = ["src/fee.ts:fee"]\nwhy = "the rate may change"\nact = "leave"\n'
    other = 'export function other(x: number): number {{\n  return x{};\n}}\n'
    _commit(tmp_path, {'src/fee.ts': fee.format(2), 'src/other.ts': other.format(''), '.flowguard/known.toml': entry})
    (tmp_path / 'src/other.ts').write_text(other.format(' + 0'), encoding='utf-8', newline='\n')
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    code, out = _report(tmp_path, answer['plan'])
    assert code == 0 and not any(line.startswith('known: ') for line in _cli_fixture.block(out)), out
    (tmp_path / 'src/other.ts').write_text(other.format(''), encoding='utf-8', newline='\n')
    (tmp_path / 'src/fee.ts').write_text(fee.format(3), encoding='utf-8', newline='\n')
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    plan = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    assert [point for entry in plan['files'].values() for point in entry['points']] == [] and plan['unplanned'] == [], plan
    code, out = _report(tmp_path, answer['plan'])
    block = _cli_fixture.block(out)
    assert code == 0 and [line for line in block[1:] if line.startswith('known: ')] == [
        'known: known.fee at fee.ts:fee -> left as it is on purpose; yours to change only if your task is about it'], out
    assert 'fee (' not in '\n'.join(line for line in block if not line.startswith('known: ')), out
    (tmp_path / '.flowguard/known.toml').write_text(entry.replace('act = "leave"', 'act = "ask"'), encoding='utf-8', newline='\n')
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    code, out = _report(tmp_path, answer['plan'])
    assert code == 1 and [line for line in _cli_fixture.block(out) if line.startswith('red: ')] == [
        'red: known.fee: act = "ask" needs ask: the question for the owner -> correct [known.fee] in known.toml'], out


RULE_HOMES = """
    import {{ STEP }} from '../src/step.mjs';
    const LOCAL = {local};
    // flowguard: same TEST_SIDE
    export function moved(x) {{ return x + STEP; }}
    // flowguard: same LOCAL_SIDE
    export function local(x) {{ return x + LOCAL; }}
"""


@pytest.mark.parametrize('folder', ['__tests__', 'tests'])
@pytest.mark.parametrize('edit', ['imported', 'same file'])
def test_a_test_side_rule_home_reading_a_changed_constant_is_observed_as_in_pytest(tmp_path, edit, folder):
    """Review of 7.0 (U5): moved and local, in __tests__/helper.mjs or tests/helper.mjs, carry only test-side `same`
    marks that rules INCREMENT and LOCALINC bind as their homes. This change alters only a constant one of them reads,
    imported (STEP) or of its own file (LOCAL): that home is planned with why, the run is on, and the rule's red and
    the changed line are 6.3.0's, as pytest observes such a home (test_observed_test_coverage.
    test_a_rule_home_no_flowguard_comment_names_keeps_its_6_3_lines); its detail names the rule whose home it is and
    why it was compared. The other home reads no changed constant and is not planned. Before the edit the run is off,
    and its reason does not say that no mark exists. Review of the U5 merge (V0): a home in a tests/ folder was never
    planned, and the run said nothing."""
    _commit(tmp_path, {
        'package.json': '{"name":"homes","private":true,"type":"module"}\n',
        'src/step.mjs': 'export const STEP = 1;\n',
        f'{folder}/helper.mjs': RULE_HOMES.format(local=1),
        'tests/intent/increment.py': '''
            from flowguard.intent import rule
            @rule('INCREMENT', decides='the next number', fields={'x': int}, anchor='TEST_SIDE', source='assumed: one more')
            def expected(x):
                return x + 1
            @rule('LOCALINC', decides='the next number', fields={'x': int}, anchor='LOCAL_SIDE', source='assumed: one more')
            def expected_local(x):
                return x + 1
        ''',
    })
    answer = _prepare(tmp_path)
    assert answer['status'] == 'off' and answer['reason'] == OFF, answer
    if edit == 'imported':
        _write(tmp_path, {'src/step.mjs': 'export const STEP = 2;\n'})
        fn, rule, name, line = 'moved', 'INCREMENT', 'STEP', 4
    else:
        _write(tmp_path, {f'{folder}/helper.mjs': RULE_HOMES.format(local=2)})
        fn, rule, name, line = 'local', 'LOCALINC', 'LOCAL', 6
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    plan = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    assert [(point['fn'], point['anchored'], point['why'], point['changed']) for entry in plan['files'].values()
            for point in entry['points']] == [(fn, False, f'a constant it reads changed: {name}', True)], plan['files']
    code, text = _report(tmp_path, answer['plan'], records=[dict(id=f'javascript/{folder}/helper.mjs:{fn}', args=[5], result=7)])
    assert code == 1 and _cli_fixture.block(text)[1:] == [
        f'red: rule {rule}: x=5: rule 6, code 7 at helper.mjs:{fn} -> change the code so helper.mjs:{fn} follows rule {rule}',
        f'changed: {fn} (helper.mjs:{line}): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'], text
    shown = _cli_fixture.last(tmp_path).splitlines()
    changed = f'changed: {fn} ({folder}/helper.mjs:{line}): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'
    assert shown[shown.index(changed) + 1] == f'    the home of rule {rule}: compared because a constant it reads changed: {name}', shown
    assert 'no flowguard comment' not in '\n'.join(shown), shown


@pytest.mark.parametrize('folder', ['__tests__', 'tests', 'test'])
def test_a_test_side_rule_home_reading_a_constant_of_an_unmarked_test_helper_is_observed(tmp_path, folder):
    """Review of the U5 merge (B1): moved, in helper.mjs of the project's test code, carries only a test-side `same
    TEST_SIDE` mark that the rule INCREMENT binds as its home, and reads STEP imported from limits.mjs, an unmarked
    helper beside it. This change edits only limits.mjs: the home is planned because a constant it reads changed, the
    run is on and the rule is red on its recorded call, wherever the helpers lie (__tests__/, tests/ or test/). An edit
    of other.mjs, a test-side file no home imports from, leaves the run off: no other test file is read. Before the
    fix a test-side file that held no home was never read in a tests/ or test/ folder, so the run was off there."""
    _commit(tmp_path, {
        'package.json': '{"name":"homes","private":true,"type":"module"}\n',
        f'{folder}/limits.mjs': 'export const STEP = 1;\n',
        f'{folder}/other.mjs': 'export const OTHER = 1;\n',
        f'{folder}/helper.mjs': "import { STEP } from './limits.mjs';\n// flowguard: same TEST_SIDE\n"
                                'export function moved(x) { return x + STEP; }\n',
        'tests/intent/increment.py': '''
            from flowguard.intent import rule
            @rule('INCREMENT', decides='the next number', fields={'x': int}, anchor='TEST_SIDE', source='assumed: one more')
            def expected(x):
                return x + 1
        ''',
    })
    _write(tmp_path, {f'{folder}/other.mjs': 'export const OTHER = 2;\n'})
    answer = _prepare(tmp_path)
    assert answer['status'] == 'off' and answer['reason'] == OFF, answer
    _write(tmp_path, {f'{folder}/other.mjs': 'export const OTHER = 1;\n', f'{folder}/limits.mjs': 'export const STEP = 2;\n'})
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    plan = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    assert [(point['id'], point['anchored'], point['why'], point['changed']) for entry in plan['files'].values()
            for point in entry['points']] == [(f'javascript/{folder}/helper.mjs:moved', False,
                                               'a constant it reads changed: STEP', True)], plan['files']
    code, text = _report(tmp_path, answer['plan'], records=[dict(id=f'javascript/{folder}/helper.mjs:moved', args=[5], result=7)])
    assert code == 1 and _cli_fixture.block(text)[1:] == [
        'red: rule INCREMENT: x=5: rule 6, code 7 at helper.mjs:moved -> change the code so helper.mjs:moved follows rule INCREMENT',
        'changed: moved (helper.mjs:3): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'], text
    shown = _cli_fixture.last(tmp_path).splitlines()
    changed = f'changed: moved ({folder}/helper.mjs:3): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'
    assert shown[shown.index(changed) + 1] == '    the home of rule INCREMENT: compared because a constant it reads changed: STEP', shown


@pytest.mark.parametrize('folder', ['__tests__', 'tests', 'test'])
def test_an_edited_test_side_rule_home_is_observed_in_every_test_folder(tmp_path, folder):
    """Review of the U5 merge (V0, V1): moved, in a helper of the project's test code, carries only a test-side
    `same TEST_SIDE` mark that the rule INCREMENT binds as its home. This change edits its code: it is planned with
    why wherever the helper lies (a tests/ or test/ folder as well as __tests__/), the run is on, the rule is red on
    its recorded call and its changed line is said, as pytest observes a rule's home. The changed line's detail names
    the rule whose home it is and why it was compared; the home has a flowguard comment, so it never says it has
    none. Before the edit the run is off."""
    helper = '// flowguard: same TEST_SIDE\nexport function moved(x) {{ return x + {}; }}\n'
    _commit(tmp_path, {
        'package.json': '{"name":"homes","private":true,"type":"module"}\n',
        f'{folder}/helper.mjs': helper.format(1),
        'tests/intent/increment.py': '''
            from flowguard.intent import rule
            @rule('INCREMENT', decides='the next number', fields={'x': int}, anchor='TEST_SIDE', source='assumed: one more')
            def expected(x):
                return x + 1
        ''',
    })
    answer = _prepare(tmp_path)
    assert answer['status'] == 'off' and answer['reason'] == OFF, answer
    _write(tmp_path, {f'{folder}/helper.mjs': helper.format(2)})
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    plan = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    assert [(point['id'], point['anchored'], point['why'], point['changed']) for entry in plan['files'].values()
            for point in entry['points']] == [(f'javascript/{folder}/helper.mjs:moved', False, 'its code changed', True)], plan
    code, text = _report(tmp_path, answer['plan'], records=[dict(id=f'javascript/{folder}/helper.mjs:moved', args=[5], result=7)])
    assert code == 1 and _cli_fixture.block(text)[1:] == [
        'red: rule INCREMENT: x=5: rule 6, code 7 at helper.mjs:moved -> change the code so helper.mjs:moved follows rule INCREMENT',
        'changed: moved (helper.mjs:2): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'], text
    shown = _cli_fixture.last(tmp_path).splitlines()
    changed = f'changed: moved ({folder}/helper.mjs:2): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'
    assert shown[shown.index(changed) + 1:shown.index(changed) + 3] == [
        '    the home of rule INCREMENT: compared because its code changed', f'    at {folder}/helper.mjs:2'], shown
    assert 'no flowguard comment' not in '\n'.join(shown), shown


def test_an_unwired_package_reports_an_intent_file_that_does_not_load(tmp_path):
    """An edit of an ordinary function enables entry observation. Only the broken intent file makes the run red."""
    load = re.compile(r"red: load broken\.py:2: .* -> correct this declaration; until then none of its file is checked")
    _commit(tmp_path, {
        'package.json': '{"name":"broken","private":true,"type":"module"}\n',
        'src/fee.mjs': 'export function fee(x) { return x + 1; }\n',
        'tests/intent/broken.py': '''
            from flowguard.intent import rule
            @rule('BROKEN', decides='x', fields={'x': int}, anchor='NOWHERE', source='assumed: x')
            def expected(x):
                return x + 1
        ''',
    })
    _write(tmp_path, {'src/fee.mjs': 'export function fee(x) { return x + 2; }\n'})
    answer = _prepare(tmp_path)
    assert answer['status'] == 'on', answer
    code, text = _report(tmp_path, answer['plan'])
    assert code == 0 and not load.search(text), text
    _write(tmp_path, {'tests/intent/broken.py': 'from flowguard.intent import rule\nrule(\n'})
    for fee in ('x + 2', 'x + 1'):          # with the unmarked edit, then the intent file's edit alone
        _write(tmp_path, {'src/fee.mjs': f'export function fee(x) {{ return {fee}; }}\n'})
        answer = _prepare(tmp_path)
        assert answer['status'] == 'on', (fee, answer)
        code, text = _report(tmp_path, answer['plan'])
        block = _cli_fixture.block(text)
        assert code == 1 and re.search(r': 1 red; [0-9.]+ s$', block[0]) and len(block) == 2 and load.fullmatch(block[1]), (fee, text)


def test_the_plan_says_head_until_a_task_baseline_is_recorded(tmp_path):
    limit = '// flowguard: same LIMIT\nexport function limit(days: number) {{ return days <= {}; }}\n'
    _commit(tmp_path, {'src/limits.ts': limit.format(3)})
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    (tmp_path / 'src/limits.ts').write_text(limit.format(4), encoding='utf-8')
    answer = _prepare(tmp_path)
    plan = json.loads(Path(answer['plan']).read_text(encoding='utf-8'))
    assert (plan['baseline'], plan['baseline_kind']) == (head, 'HEAD'), plan     # nothing recorded: HEAD stands in
    code, text = _flowguard(tmp_path, 'check', '--static')       # what flowguard.static.test.mjs runs records the task start
    assert code == 0, text
    again = _prepare(tmp_path)
    plan = json.loads(Path(again['plan']).read_text(encoding='utf-8'))
    assert again['plan'] != answer['plan'] and (plan['baseline'], plan['baseline_kind']) == (head, 'task'), plan


def _report(root, plan, *, package=None, records=(), static=None, in_test=False, prepare_seconds=1):
    """What the vitest plugin prints after the tests, here for a run whose tests made `records` (by default none) and
    whose static test saved `static` (a `signals.last_run` payload) or nothing. `in_test`: the session test's report,
    which saves the block, its status and its own reds for the teardown; then (code, that saved report)."""
    observations = root / '.observations'
    if observations.exists():
        shutil.rmtree(observations)
    observations.mkdir()
    (observations / 'obs-1-1.jsonl').write_text(''.join(json.dumps(record) + '\n' for record in records), encoding='utf-8')
    if static is not None:
        (observations / 'static.json').write_text(json.dumps(static), encoding='utf-8')
    run = subprocess.run([sys.executable, '-m', 'flowguard.intent.vitest', 'report', '--root', str(root), '--plan', plan,
                          '--observations', str(observations), *(['--package', str(root / package)] if package else []),
                          *(['--in-test'] if in_test else [])], cwd=root, capture_output=True, encoding='utf-8',
                         timeout=180, env=dict(_environment(), FLOWGUARD_VITEST_PREPARE_SECONDS=str(prepare_seconds)))
    if in_test:
        assert not run.stdout, run.stdout           # the teardown prints the block
        return run.returncode, json.loads((observations / 'report.json').read_text(encoding='utf-8'))
    return run.returncode, display_text(run)


def test_filtered_report_compares_archive_entries_to_the_plan_commit(tmp_path):
    limit = '// flowguard: same LIMIT\nexport function limit(days: number) {{ return days <= {}; }}\n'
    root = _commit(tmp_path, {'src/limits.ts': limit.format(3)})
    planned_from = _git(root, 'rev-parse', 'HEAD').strip()
    _write(root, {'src/limits.ts': limit.format(4)})
    plan = _prepare(root)['plan']
    assert json.loads(Path(plan).read_text(encoding='utf-8'))['baseline'] == planned_from
    store_request(root, b'The grace period is four days.', identifier='R1')
    _commit(root, message='record the revised grace period')

    status, output = _report(root, plan)
    assert status == 0 and 'recorded: request archive entry R1 added' in output.splitlines(), output


def test_the_report_merges_the_map_checks_the_static_test_saved_and_fails_only_on_its_own_reds(tmp_path):
    """Design 4.7: in a TS project the map checks reach the end block through the vitest run (the static test saves them
    in the observations folder, the report prints them), each line once; the session test fails on the reds the
    static test did not already fail on. A wired static test that did not run in this run is not compared (D19)."""
    from flowguard.intent.config import INIT_MARK
    from flowguard.intent.signals import Ignored, Line, last_run
    _commit(tmp_path, {
        'web/src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number) { return x > 3; }\n',
        'web/src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'web/flowguard.static.test.mjs': INIT_MARK + ": FlowGuard's map checks inside `npm test`.\n",
        'web/vitest.config.mjs': 'export default {};\n',        # the package's config: show --last reads its slot
        '.flowguard/known.toml': '[known.gone]\nsites = ["web/src/a.ts:missing"]\nwhy = "a site that names nothing"\nact = "leave"\n',
    })
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    other = tmp_path / 'web/src/b.ts'
    other.write_text(other.read_text().replace('x > 3', 'x >= 3'))
    plan = _prepare(tmp_path)['plan']
    records = [dict(id='typescript/web/src/a.ts:over', args=[4], result=True)]
    red = 'red: same LIMIT: on x=3: a.ts:over returns false, b.ts:enough returns true -> decide which copy is right, then make the other agree'
    full_red = red.replace('a.ts:over', 'web/src/a.ts:over').replace('b.ts:enough', 'web/src/b.ts:enough')
    entry = 'red: known.gone: site web/src/a.ts:missing names nothing in web/src/a.ts: '
    code, text = _report(tmp_path, plan, package='web', records=records)
    block = _cli_fixture.block(text)
    assert code == 1 and ': 2 red,' in block[0], text
    shown = _cli_fixture.last(tmp_path).splitlines()
    assert full_red in shown, shown
    [entry_red] = [line for line in shown if line.startswith(entry)]
    daily_entry = entry_red.replace('.flowguard/known.toml', 'known.toml')
    assert block[1:] == [red, daily_entry,
                         'not compared: flowguard.static.test.mjs (map checks did not report to this vitest run) -> not a failure'], text
    # the static test's map checks: a red of their own, and the input red of known.toml this run found too
    static = last_run([Line('red', 'known-entry:known.gone', '', 'known.gone: the map checks found it too', 'correct it'),
                       Line('red', 'pair:Order.total>Order.tax', 'shop/orders.ts:save',
                            'together Order.total: shop/orders.ts:save writes Order.total without Order.tax',
                            'also write Order.tax in save', ('shop/orders.ts:save',)),
                       Line('not compared', 'not compared:shop/legacy.ts', '', 'shop/legacy.ts', 'not a failure', ('shop/legacy.ts',),
                            ('cannot be parsed: line 3',))],
                      Ignored(2, ('reviewed-copies',)), scope='repo', run='check --static', stamp=0, baseline=head,
                      kind='HEAD', title='FlowGuard', seconds=2.5)
    code, saved = _report(tmp_path, plan, package='web', records=records, static=static, in_test=True)
    block = _cli_fixture.block(saved['text'])
    assert code == 1 and (saved['status'], saved['red']) == (1, 1), saved       # the static test failed on its reds itself
    assert sorted(saved) == ['red', 'status', 'text'], saved          # what the teardown reads
    title = re.fullmatch(rf'FlowGuard {re.escape(signals.version())} \(since HEAD {head[:7]}\): 3 red, 1 not compared; ([0-9.]+) s', block[0])
    assert title and float(title[1]) >= 2.5, block                               # the static test's time counts
    pair_red = ('red: together Order.total: shop/orders.ts:save writes Order.total without Order.tax '
                '-> also write Order.tax in save')
    assert block[1:] == [red, daily_entry, pair_red.replace('shop/', ''),
                         'not compared: legacy.ts (cannot be parsed: line 3) -> not a failure'], block
    shown = _cli_fixture.last(tmp_path)
    assert all(line in shown.splitlines() for line in (full_red, entry_red, pair_red)), shown
    # the package's own slot, with the full version (5.0: `FlowGuard last run: vitest at`)
    assert shown.splitlines()[0].startswith(f'FlowGuard {__version__} last run: vitest web/ at ') and shown.splitlines()[1] == block[0], shown
    assert 'ignored: 1 entry (2 members) (act = "ignore")' in shown, shown


def test_a_known_entry_this_run_speaks_for_keeps_its_own_line_beside_the_map_checks():
    from flowguard.intent.signals import Line
    from flowguard.intent.vitest import merged
    own = [Line('known', 'known.limit', 'a.ts:f|b.ts:g', 'known.limit at a.ts:f, b.ts:g', 'an open question for the owner, not asked yet')]
    static = [Line('known', 'known.limit', '', 'known.limit at a.ts:f, b.ts:g', 'an open question for the owner, not asked yet'),
              Line('known', 'known.other', '', 'known.other at c.ts:h', 'left as it is on purpose; yours to change only if your task is about it'),
              Line('before', 'pair:X>Y', 'c.ts:h', 'together X at c.ts:h was broken at task start', 'there at task start; yours to change if your task is about it')]
    assert merged(own, static, {'known.limit'}) == [static[2], own[0], static[1]]
    assert merged(own, static, set()) == [static[2], own[0], static[0], static[1]]
    # the map checks found the entry's finding gone: their known fixed? is listed (D8) instead of this run's known line
    fixed = Line('known fixed?', 'known.limit', '', 'known.limit: declarations:Limit no longer found',
                 'the owner has not answered known.limit: if this change settles it, say so in your report')
    assert merged(own, [fixed, static[1]], {'known.limit'}) == [static[1], fixed]
    # Review of 5.1 (FT2 open 5a): an entry whose finding the map checks give as this change's red speaks in that red's
    # detail alone; this run's own line for the entry's touched sites said `known` beside it
    red = Line('red', 'same:LIMIT', 'parameters', 'same LIMIT: a.ts:f(x) and b.ts:g(xs) take different parameters',
               'check whether these are copies of one decision, then correct the code or the marks', ('a.ts:f', 'b.ts:g'),
               ('known.limit names this finding; this change added it, so it stays red',))
    assert merged(own, [red, static[1]], set(), frozenset({'known.limit'})) == [red, static[1]]


def test_the_report_title_says_how_far_head_lies_after_the_task_start_as_pytest_does(tmp_path):
    """An agent that never runs new-task: in a vitest project the execution side's block can be FlowGuard's only
    output, so it too names the commits since the task start and the next step."""
    limit = '// flowguard: same LIMIT\nexport function limit(days: number) {{ return days <= {}; }}\n'
    _commit(tmp_path, {'src/limits.ts': limit.format(3)})
    start = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    assert _flowguard(tmp_path, 'check', '--static')[0] == 0      # records the task start
    for days in (4, 5):
        _commit(tmp_path, {'src/limits.ts': limit.format(days)}, message=f'task {days}')
    code, text = _report(tmp_path, _prepare(tmp_path)['plan'])
    block = _cli_fixture.block(text)
    version = re.escape(signals.version())
    assert code == 0 and re.fullmatch(rf'FlowGuard {version} \(since {start[:7]}, 2 commits before HEAD\): 0 red, 1 not compared; '
                                      r'[0-9]+\.[0-9] s', block[0]), text
    assert block[1:] == [
        'not compared: LIMIT (limits.ts:2) (unverified agreements or checks) -> run their tests or check these items'], text
    shown = _cli_fixture.last(tmp_path).splitlines()      # show --last reads this run
    assert shown[0].startswith(f'FlowGuard {__version__} last run: vitest at ') and shown[1] == block[0], shown
    assert any('not reached by any test' in line for line in shown), shown
    assert _flowguard(tmp_path, 'new-task')[0] == 0
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    (tmp_path / 'src/limits.ts').write_text(limit.format(6), encoding='utf-8')
    code, text = _report(tmp_path, _prepare(tmp_path)['plan'])
    assert code == 0 and re.fullmatch(rf'FlowGuard {version} \(since {head[:7]}\): 0 red, 1 not compared; [0-9]+\.[0-9] s',
                                      _cli_fixture.block(text)[0]), text


def test_the_report_names_a_file_by_an_end_no_other_file_of_the_repository_has(tmp_path):
    # As in pytest's block (D17): src/limits.ts never prints as limits.ts in a repository that also has a limits.ts,
    # though no line of the block names that other file.
    limit = '// flowguard: same LIMIT\nexport function limit(days: number) {{ return days <= {}; }}\n'
    _commit(tmp_path, {'src/limits.ts': limit.format(3), 'limits.ts': 'export const LIMIT = 3;\n'})
    (tmp_path / 'src/limits.ts').write_text(limit.format(4), encoding='utf-8')
    code, text = _report(tmp_path, _prepare(tmp_path)['plan'])
    assert code == 0 and _cli_fixture.block(text)[1:] == [
        'not compared: LIMIT (src/limits.ts:2) (unverified agreements or checks) -> run their tests or check these items'], text


# Planning Tool's ISO weeks (T5, R99): two non-exported copies in frontend components and one in the backend package.
PT_WEEK_NUMBER = """/**
 * ISO 8601 week number of a date.
 */
function getIsoWeekNumber(date: Date): number {
  const d = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()));
  const dayNum = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(d.getUTCFullYear(), 0, 1));
  return Math.ceil(((d.getTime() - yearStart.getTime()) / 86400000 + 1) / 7);
}
"""
PT_CHART = PT_WEEK_NUMBER + """
// flowguard: same ISO_WEEKS_IN_YEAR
function getIsoWeeksInYear(year: number): number {
  const dec28 = new Date(Date.UTC(year, 11, 28));
  return getIsoWeekNumber(dec28);
}

export function granularityForSpan(days: number): string {
  if (days <= 14) return 'DAY';
  if (days <= 90) return 'WEEK';
  return 'MONTH';
}

export function weekOptions(year: number): number[] {
  return Array.from({ length: getIsoWeeksInYear(year) }, (_, index) => index + 1);
}
"""
PT_CONTROLS = PT_WEEK_NUMBER + """
/**
 * Get the number of ISO weeks in a given year.
 */
// flowguard: same ISO_WEEKS_IN_YEAR
function getIsoWeeksInYear(year: number): number {
  const dec28 = new Date(year, 11, 28);
  return getIsoWeekNumber(dec28);
}

export function lastWeek(year: number): number {
  return getIsoWeeksInYear(year);
}
"""
PT_WEEKS = """export function isoWeeksOf(year: number): number {
  return new Date(Date.UTC(year, 11, 28)).getUTCDay() === 4 ? 53 : 52;
}
"""


def test_an_unchanged_copy_no_test_reached_says_nothing_and_a_changed_or_newly_marked_one_does(tmp_path):
    """R99: a run does not push old problems on every task. A same-name function no test of the run reached is not
    compared, and the block says so only for one this change edits or marks; the backend copy is another package's."""
    chart, controls = 'frontend/src/components/shared/ChartControlCard.tsx', 'frontend/src/components/shared/PlanningTimeControls.tsx'
    _commit(tmp_path, {'frontend/package.json': '{"name": "frontend", "private": true, "type": "module"}\n', chart: PT_CHART,
                       controls: PT_CONTROLS, 'frontend/src/utils/weeks.ts': PT_WEEKS,
                       'backend/package.json': '{"name": "backend", "private": true, "type": "module"}\n',
                       'backend/src/utils/calendar-iso.ts': PT_WEEK_NUMBER + '\n// flowguard: same ISO_WEEKS_IN_YEAR\n'
                       'export function getIsoWeekCountInYear(year: number): number {\n'
                       '  return getIsoWeekNumber(new Date(Date.UTC(year, 11, 28)));\n}\n'})
    line = PT_CONTROLS.splitlines().index('function getIsoWeeksInYear(year: number): number {') + 1
    def said():
        code, text = _report(tmp_path, _prepare(tmp_path)['plan'], package='frontend')
        assert code == 0, text
        return _cli_fixture.block(text)[1:]
    assert said() == []                                   # no change: both frontend copies as they were
    (tmp_path / chart).write_text(PT_CHART.replace('days <= 14', 'days <= 15'), encoding='utf-8')
    assert said() == []                                   # an edit beside a copy is no edit of it
    (tmp_path / chart).write_text(PT_CHART, encoding='utf-8')
    (tmp_path / controls).write_text(PT_CONTROLS.replace('year, 11, 28', 'year, 11, 27 + 1'), encoding='utf-8')
    assert said() == [f'not compared: ISO_WEEKS_IN_YEAR (PlanningTimeControls.tsx:{line}) '
                      '(unverified agreements or checks) -> run their tests or check these items']
    (tmp_path / controls).write_text(PT_CONTROLS, encoding='utf-8')
    (tmp_path / 'frontend/src/utils/weeks.ts').write_text('// flowguard: same ISO_WEEKS_IN_YEAR\n' + PT_WEEKS, encoding='utf-8')
    assert said() == ['not compared: ISO_WEEKS_IN_YEAR (weeks.ts:2) '
                      '(unverified agreements or checks) -> run their tests or check these items']


PT_LOCALE_CONTROLS = PT_WEEK_NUMBER + """
let firstWeekDay = 4;

/**
 * Get the number of ISO weeks in a given year.
 */
// flowguard: same ISO_WEEKS_IN_YEAR
function getIsoWeeksInYear(year: number): number {
  const dec28 = new Date(year, 11, 24 + firstWeekDay);
  return getIsoWeekNumber(dec28);
}

export function lastWeek(year: number): number {
  return getIsoWeeksInYear(year);
}

export function setFirstWeekDay(day: number): void {
  firstWeekDay = day;
}
"""


def test_an_unchanged_copy_no_test_reached_says_nothing_even_when_its_source_cannot_be_sealed(tmp_path):
    """U3's open list (R99): an unreached copy whose source cannot be sealed (it reads a module-level `let`) printed its
    reason on every run. As one that can be sealed, it says so only when this change edits it, which the map's
    fingerprint of its code tells when no sealed source can: an edit beside it says nothing."""
    chart, controls = 'frontend/src/components/shared/ChartControlCard.tsx', 'frontend/src/components/shared/PlanningTimeControls.tsx'
    _commit(tmp_path, {'frontend/package.json': '{"name": "frontend", "private": true, "type": "module"}\n', chart: PT_CHART,
                       controls: PT_LOCALE_CONTROLS})
    line = PT_LOCALE_CONTROLS.splitlines().index('function getIsoWeeksInYear(year: number): number {') + 1
    def said():
        code, text = _report(tmp_path, _prepare(tmp_path)['plan'], package='frontend')
        assert code == 0, text
        return _cli_fixture.block(text)[1:]
    assert said() == []                                   # no change
    (tmp_path / controls).write_text(PT_LOCALE_CONTROLS.replace('Get the number of', 'Count the') + '\nexport function '
                                     "weekLabel(week: number): string {\n  return 'W' + week;\n}\n", encoding='utf-8')
    assert said() == []                                   # edits beside the copy: its comment, a new function
    (tmp_path / controls).write_text(PT_LOCALE_CONTROLS.replace('24 + firstWeekDay', '23 + firstWeekDay + 1'), encoding='utf-8')
    assert said() == [f'not compared: ISO_WEEKS_IN_YEAR (PlanningTimeControls.tsx:{line}) '
                      '(unverified agreements or checks) -> run their tests or check these items']
    _, lines = _judged(tmp_path, [], tmp_path / 'frontend')
    assert _reasons(lines)[f'ISO_WEEKS_IN_YEAR ({controls}:{line})'] == ('uses imported or mutable binding firstWeekDay',)



PT_LOCALE = "export let firstWeekDay = 4;\n\nexport function setLocaleWeekDay(day: number): void {\n  firstWeekDay = day;\n}\n"


def test_an_unreached_copy_is_this_changes_when_it_edits_the_binding_its_reason_names(tmp_path):
    """H4-2: an unreached copy that cannot be sealed because it reads a module-level `let` said nothing when the change
    edited that `let` (`let firstWeekDay = 4` to 5), although the copy's result changes and its own reason names the
    binding. An edit of the binding, its declaration or an assignment of it, in the copy's file or in the project file
    it is imported from, brings the reason back; a comment on it does not."""
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    chart, controls, locale = ('frontend/src/components/shared/ChartControlCard.tsx',
                               'frontend/src/components/shared/PlanningTimeControls.tsx', 'frontend/src/utils/locale.ts')
    imported = PT_LOCALE_CONTROLS.replace('let firstWeekDay = 4;\n', "import { firstWeekDay } from '../../utils/locale';\n") \
        .replace('export function setFirstWeekDay(day: number): void {\n  firstWeekDay = day;\n}\n', '')
    other = 'frontend/src/components/shared/WeekPicker.tsx'
    _commit(tmp_path, {'frontend/package.json': '{"name": "frontend", "private": true, "type": "module"}\n', chart: PT_CHART,
                       controls: PT_LOCALE_CONTROLS, other: imported, locale: PT_LOCALE})
    line = PT_LOCALE_CONTROLS.splitlines().index('function getIsoWeeksInYear(year: number): number {') + 1
    action = ' -> run their tests or check these items'
    said_line = f'not compared: ISO_WEEKS_IN_YEAR (PlanningTimeControls.tsx:{line}) (unverified agreements or checks){action}'
    other_line = said_line.replace(f'PlanningTimeControls.tsx:{line}', f'WeekPicker.tsx:{imported.splitlines().index("function getIsoWeeksInYear(year: number): number {") + 1}')
    def said(path, text, count=0):
        (tmp_path / path).write_text(text, encoding='utf-8')
        code, out = _report(tmp_path, _prepare(tmp_path)['plan'], package='frontend')
        (tmp_path / path).write_text({controls: PT_LOCALE_CONTROLS, locale: PT_LOCALE}[path], encoding='utf-8')
        assert code == 0, out
        heading, *rows = _cli_fixture.block(out)
        counts = f', {count} not compared' if count else ''
        assert f': 0 red{counts};' in heading, out
        return rows
    assert said(controls, PT_LOCALE_CONTROLS.replace('let firstWeekDay = 4;', 'let firstWeekDay = 4; // Thursday')) == []
    assert said(controls, PT_LOCALE_CONTROLS.replace('let firstWeekDay = 4;', 'let firstWeekDay = 5;'), 1) == [said_line]
    # an edit of an assignment of the binding: the copy keeps its reason; the edited setter, which no flowguard
    # comment names, is no line of its own (7.0, U5)
    assert said(controls, PT_LOCALE_CONTROLS.replace('  firstWeekDay = day;', '  firstWeekDay = day % 7;'), 1) == [said_line]
    # This package only has package.json, so show --last does not list its scope. Examine its one saved finding.
    cfg = load_config(tmp_path)
    with cache.task_reader(cfg.cache / 'task.sqlite') as con:
        saved = cache._stored_run(con, cache.vitest_scope(cfg, tmp_path / 'frontend'))
    assert [(row['kind'], row['text'], row['step'], signals.not_compared_details(row['detail'])) for row in saved['lines']] == [
        ('not compared', f'ISO_WEEKS_IN_YEAR ({controls}:{line})', 'not a failure',
         ('needs_review', None, ('uses imported or mutable binding firstWeekDay',))),
    ]
    # The binding a copy imports from a project file is that file's.
    assert said(locale, PT_LOCALE.replace('= 4;', '= 4; // Thursday')) == []
    assert said(locale, PT_LOCALE.replace('= 4;', '= 5;'), 1) == [other_line]

def test_a_marked_function_reading_a_changed_constant_or_table_is_changed(tmp_path):
    """7.0 (U5): over and label are marked, same is not and is never planned. A marked function in an unchanged file
    is changed when a constant or table it reads changed in the file it imports it from, by the name its import binds."""
    _commit(tmp_path, {
        'src/limits.ts': "export const LIMIT = 3;\nexport const LABELS = { TEAM: 'Team', AREA: 'Area' };\n",
        'src/use.ts': "import { LIMIT as MAX, LABELS } from './limits';\n\n// flowguard: same OVER\n"
                      "export function over(days: number): boolean {\n  return days > MAX;\n}\n\n// flowguard: same LABEL\n"
                      "export const label = (type: string) => LABELS[type] ?? type;\n\n"
                      "export function same(days: number): number {\n  return days;\n}\n",
    })
    def planned():
        plan = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))
        return {point['fn']: point for entry in plan['files'].values() for point in entry['points']}
    limits = tmp_path / 'src/limits.ts'
    limits.write_text(limits.read_text(encoding='utf-8').replace("AREA: 'Area'", "AREA: 'Areas'"), encoding='utf-8')
    points = planned()
    assert {fn: point['changed'] for fn, point in points.items()} == {'over': False, 'label': True}, points
    assert "AREA: 'Areas'" in points['label']['source'] and "AREA: 'Area'" in points['label']['old_source'], points['label']
    limits.write_text("export const LIMIT = 4;\nexport const LABELS = { TEAM: 'Team', AREA: 'Area' };\n", encoding='utf-8')
    points = planned()
    # label's sealed source holds the module it reads its table from, LIMIT too: its text changed, the table did not
    assert {fn: point['changed'] for fn, point in points.items()} == {'over': True, 'label': True}, points
    label = points['label']
    assert label['source'].replace('LIMIT = 4', 'LIMIT = 3') == label['old_source'], label
    over = points['over']
    assert over['bounds'] == [4], over     # the folded value of the changed constant
    assert 'MAX = 4' in over['source'] and 'MAX = 3' in over['old_source'], over    # by the name its import binds


DERIVED = ('const BASE = 10;\nconst LIMIT = BASE * 2;\n\n// flowguard: same OVER\nexport function over(x: number): boolean {\n'
           '  return x > LIMIT;\n}\n\nexport function same(x: number): number {\n  return x;\n}\n')


@pytest.mark.parametrize('edit', [('BASE = 10', 'BASE = 9'), ('LIMIT = BASE * 2', 'LIMIT = BASE * 2 - 2')])
def test_a_function_reading_a_constant_derived_from_a_changed_one_is_changed(tmp_path, edit):
    # BASE changed and LIMIT = BASE * 2 did not: over, marked, reads LIMIT, whose value changed with BASE, as the
    # pytest side says (test_default_runtime_signals.test_a_function_reading_a_constant_derived_from_a_changed_one_is_changed).
    # A derived constant's own right side edited is a changed constant too. same, unmarked, is not planned.
    _commit(tmp_path, {'src/limits.ts': DERIVED})
    limits = tmp_path / 'src/limits.ts'
    limits.write_text(DERIVED.replace(*edit), encoding='utf-8', newline='\n')
    plan = _prepare(tmp_path)['plan']
    points = [point for entry in json.loads(Path(plan).read_text(encoding='utf-8'))['files'].values() for point in entry['points']]
    assert [(point['fn'], point['changed']) for point in points] == [('over', True)], points
    code, text = _report(tmp_path, plan, records=[dict(id='typescript/src/limits.ts:over', args=[20], result=False),
                                                   dict(id='typescript/src/limits.ts:same', args=[20], result=20)])
    assert code == 0 and _cli_fixture.block(text)[1:] == [
        'changed: over (limits.ts:5): (x=20) was false, now true; 1/1 inputs differ -> if you meant it, say so'], text


def test_a_package_below_the_repository_top_folder_plans_its_changed_function(tmp_path):
    """The package is a folder of a larger repository (a monorepo's app/): Git names the changed files relative to the
    package's root (`--relative`), so its changed function is planned and compared, never silently not at all, as
    pytest's side compares it (test_default_runtime_signals.test_a_project_below_the_repository_top_folder_compares_its_changed_function)."""
    _commit(tmp_path, {'app/src/limits.ts': '// flowguard: same OVER\nexport function over(x: number): boolean {\n  return x > 3;\n}\n',
                       'README.md': 'The repository holds more than the package.\n'})
    app = tmp_path / 'app'
    limits = app / 'src/limits.ts'
    limits.write_text(limits.read_text(encoding='utf-8').replace('x > 3', 'x >= 3'), encoding='utf-8', newline='\n')
    answer = _prepare(app)
    assert answer['status'] == 'on', answer
    points = [point for entry in json.loads(Path(answer['plan']).read_text(encoding='utf-8'))['files'].values()
              for point in entry['points']]
    assert [(point['rel'], point['fn'], point['changed']) for point in points] == [('src/limits.ts', 'over', True)], points
    code, text = _report(app, answer['plan'], records=[dict(id='typescript/src/limits.ts:over', args=[3], result=True)])
    assert code == 0 and _cli_fixture.block(text)[1:] == [
        'changed: over (limits.ts:2): (x=3) was false, now true; 1/1 inputs differ -> if you meant it, say so'], text


def test_a_function_reading_an_imported_changed_constant_is_changed_in_an_unchanged_file(tmp_path):
    """use.ts is the same; the constant its function imports changed in limits.ts: the function is compared and
    changed, as pytest says of the same edit
    (test_default_runtime_signals.test_a_function_reading_a_changed_constant_of_another_module_through_its_import_is_changed)."""
    _commit(tmp_path, {'limits.ts': 'export const LIMIT = 20;\n', 'use.ts': (
        "import { LIMIT } from './limits';\n\n// flowguard: same OVER\nexport function over(x: number): boolean {\n"
        '  return x > LIMIT;\n}\n\n\nexport function same(x: number): number {\n  return x;\n}\n')})
    limits = tmp_path / 'limits.ts'
    limits.write_text(limits.read_text(encoding='utf-8').replace('LIMIT = 20', 'LIMIT = 18'), encoding='utf-8', newline='\n')
    plan = _prepare(tmp_path)['plan']
    code, text = _report(tmp_path, plan, records=[dict(id='typescript/use.ts:over', args=[19], result=True),
                                                   dict(id='typescript/use.ts:same', args=[19], result=19)])
    assert code == 0 and _cli_fixture.block(text)[1:] == [
        'changed: over (use.ts:4): (x=19) was false, now true; 1/1 inputs differ -> if you meant it, say so'], text
    shown = _cli_fixture.last(tmp_path)
    assert 'no flowguard comment' not in shown and 'same (use.ts' not in shown, shown      # same is not planned


@pytest.mark.parametrize('edit', [('BASE = 10', 'BASE = 9'), ('LIMIT = BASE * 2', 'LIMIT = BASE * 2 - 2')])
def test_a_constant_derived_from_an_imported_changed_one_marks_its_readers_in_both_files(tmp_path, edit):
    # limits.ts: BASE changed and LIMIT = BASE * 2 did not, or LIMIT's own right side changed; use.ts imports LIMIT,
    # and its own CAP = MAX + 1 reads it. Only capped, marked, is planned (same is not); the imported LIMIT is no
    # literal, so capped's source is not sealed and the report names that reason where a test calls it.
    _commit(tmp_path, {
        'src/limits.ts': 'export const BASE = 10;\nexport const LIMIT = BASE * 2;\n',
        'src/use.ts': "import { LIMIT as MAX } from './limits';\n\nconst CAP = MAX + 1;\n\n"
                      '// flowguard: same CAPPED\nexport function capped(x: number): boolean {\n  return x > CAP;\n}\n\n'
                      'export function same(x: number): number {\n  return x;\n}\n',
    })
    limits = tmp_path / 'src/limits.ts'
    limits.write_text(limits.read_text(encoding='utf-8').replace(*edit), encoding='utf-8', newline='\n')
    plan = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))
    assert sorted(point['fn'] for entry in plan['files'].values() for point in entry['points']) == ['capped'], plan['files']
    [capped] = [point for entry in plan['files'].values() for point in entry['points']]
    assert (capped['skip'], capped['old_skip']) == (('uses CAP: MAX is not a number or text constant before it',) * 2), capped


def test_a_function_that_names_a_database_client_is_not_executed_in_a_project_module(tmp_path):
    _commit(tmp_path, {'src/effects/audited.ts': FEES['src/effects/audited.ts']})
    _sensor(tmp_path, 'src/effects/audited.ts', 'export function activeCount', 'ACTIVE_COUNT')
    plan = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))
    [point] = [point for entry in plan['files'].values() for point in entry['points']]
    assert point['skip'] == 'uses nonliteral constant prisma' and point['source'] == '', point


# ---- init ---------------------------------------------------------------------------------------------

def test_init_wires_the_vitest_config_readably_and_says_jest_is_static_only(tmp_path):
    vitest = '{"name": "web", "type": "module", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n'
    _commit(tmp_path, {
        'web/package.json': vitest,
        'web/vitest.config.ts': "import react from '@vitejs/plugin-react';\nimport { defineConfig } from 'vitest/config';\n\n"
                                "export default defineConfig({\n  plugins: [react()],\n  test: { environment: 'jsdom' },\n});\n",
        'api/package.json': vitest.replace('web', 'api'),
        'api/vitest.config.ts': "import { defineConfig } from 'vitest/config';\n\nexport default defineConfig({\n  test: {},\n});\n",
        'cjs/package.json': vitest.replace('web', 'cjs'),
        'cjs/vitest.config.cjs': "module.exports = { test: {} };\n",
        'job/package.json': '{"name": "job", "scripts": {"test": "jest"}, "devDependencies": {"jest": "29.7.0"}}\n',
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    web = (tmp_path / 'web/vitest.config.ts').read_text(encoding='utf-8')
    assert "import flowguard from './flowguard.vitest.mjs'; // flowguard: vitest" in web, web
    assert 'plugins: [flowguard() /* flowguard: vitest */, react()]' in web, web
    api = (tmp_path / 'api/vitest.config.ts').read_text(encoding='utf-8')
    assert 'export default defineConfig({\n  plugins: [flowguard()], // flowguard: vitest\n  test: {},' in api, api
    assert "Wired FlowGuard's execution side into web/vitest.config.ts through web/flowguard.vitest.mjs" in text, text
    assert 'cjs/vitest.config.cjs is CommonJS and the execution side supports ESM configs only' in text, text
    assert (tmp_path / 'cjs/vitest.config.cjs').read_text(encoding='utf-8') == "module.exports = { test: {} };\n"
    assert 'The execution side supports vitest only: this jest project runs check --static alone.' in text, text
    assert not (tmp_path / 'job/flowguard.vitest.mjs').exists()
    generated = (tmp_path / 'web/flowguard.vitest.mjs').read_text(encoding='utf-8')
    # No machine path in a committed file: the interpreter that ran init is read from the git-ignored cache.
    assert "'-c', PACKAGE_PROBE, 'flowguard.intent.vitest', 'prepare'" in generated and sys.executable not in generated
    assert '".flowguard/cache/python"' in generated and sys.executable not in (tmp_path / 'web/flowguard.static.test.mjs').read_text(encoding='utf-8')
    assert (tmp_path / '.flowguard/cache/python').read_text(encoding='utf-8') == sys.executable
    code, again = _flowguard(tmp_path, 'init')
    assert code == 0 and 'web/vitest.config.ts already lists flowguard().' in again, again
    assert (tmp_path / 'web/vitest.config.ts').read_text(encoding='utf-8') == web          # run twice, wired once
    undone = '\n'.join(line for line in web.splitlines() if 'flowguard: vitest' not in line or 'plugins' in line)
    assert undone.replace('flowguard() /* flowguard: vitest */, ', '') + '\n' == \
        "import react from '@vitejs/plugin-react';\nimport { defineConfig } from 'vitest/config';\n\n" \
        "export default defineConfig({\n  plugins: [react()],\n  test: { environment: 'jsdom' },\n});\n"


def test_init_wires_a_one_line_vitest_config_without_swallowing_its_code(tmp_path):
    # Round 29: `defineConfig({ test: {...} });` on one line became `plugins: [flowguard()], // flowguard: vitest test:
    # {...} });`: the line comment swallowed the rest of the line and vitest failed to parse the config.
    vitest = '{"name": "%s", "type": "module", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n'
    head = "import { defineConfig } from 'vitest/config';\n\n"
    configs = {
        'line': "export default defineConfig({ test: { setupFiles: ['./setup.ts'] } });\n",
        'lines': "export default defineConfig({\n  test: { setupFiles: ['./setup.ts'] },\n});\n",
        'empty': 'export default defineConfig({});\n',
        'plugins': "export default defineConfig({ plugins: [], test: { environment: 'node' } });\n",
    }
    _commit(tmp_path, {name: text for folder, config in configs.items()
                       for name, text in ((f'{folder}/package.json', vitest % folder), (f'{folder}/vitest.config.mjs', head + config))})
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    wired = {folder: (tmp_path / folder / 'vitest.config.mjs').read_text(encoding='utf-8').partition('// flowguard: vitest (python')[2]
             .partition('\n')[2] for folder in configs}
    plugin = '  plugins: [flowguard()], // flowguard: vitest\n'
    assert wired == {
        'line': "\nexport default defineConfig({\n" + plugin + "  test: { setupFiles: ['./setup.ts'] } });\n",
        'lines': "\nexport default defineConfig({\n" + plugin + "  test: { setupFiles: ['./setup.ts'] },\n});\n",
        'empty': '\nexport default defineConfig({\n' + plugin + '});\n',
        'plugins': "\nexport default defineConfig({ plugins: [flowguard() /* flowguard: vitest */, ], test: { environment: 'node' } });\n",
    }, wired
    for folder in configs:             # each wired config is still a module node can read
        run = subprocess.run([_tool('node'), '--check', str(tmp_path / folder / 'vitest.config.mjs')], capture_output=True,
                             encoding='utf-8', timeout=60)
        assert run.returncode == 0, (folder, run.stdout + run.stderr)
    # deleting the marked lines undoes it, and no code of the project's goes with them
    undone = '\n'.join(line for line in (tmp_path / 'line/vitest.config.mjs').read_text(encoding='utf-8').splitlines()
                       if 'flowguard: vitest' not in line)
    assert undone == head + "export default defineConfig({\n  test: { setupFiles: ['./setup.ts'] } });", undone


def test_init_adds_its_test_to_suite_scripts_on_named_folders_and_skips_a_package_without_a_runner(tmp_path):
    package = ('{\n  "name": "api",\n  "type": "module",\n  "scripts": {\n    "test": "vitest run",\n'
               '    "test:unit": "prisma generate && vitest run tests/unit --reporter=dot",\n'
               '    "test:one": "vitest run tests/unit/a.test.ts",\n    "check:schema": "vitest run tests/unit"\n  },\n'
               '  "devDependencies": {\n    "vitest": "4.1.11"\n  }\n}\n')
    _commit(tmp_path, {'api/package.json': package, 'api/tests/unit/a.test.ts': "import { it } from 'vitest';\nit('a', () => {});\n",
                       'lib/package.json': '{"name": "lib", "scripts": {"build": "tsc"}, "devDependencies": {"typescript": "5.6.0"}}\n'})
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    after = package.replace('vitest run tests/unit --reporter=dot', 'vitest run tests/unit --reporter=dot flowguard.static.test.mjs')
    assert (tmp_path / 'api/package.json').read_text(encoding='utf-8') == after       # its own formatting kept
    assert ('api/package.json script "test:unit" runs vitest on named paths only; init added flowguard.static.test.mjs: '
            'prisma generate && vitest run tests/unit --reporter=dot flowguard.static.test.mjs') in text, text
    assert not (tmp_path / 'lib/flowguard.static.test.mjs').exists()
    assert 'lib/package.json names no test runner (vitest or jest in its dependencies or scripts): no FlowGuard test' in text, text
    code, again = _flowguard(tmp_path, 'init')
    assert code == 0 and (tmp_path / 'api/package.json').read_text(encoding='utf-8') == after and 'init added' not in again, again


def test_init_wires_one_unit_suite_script_and_never_an_integration_suite(tmp_path):
    # Planning Tool 0.6.28 (round 22): test:unit already ran the static test, and init added it to
    # test:integration too, the suite that writes real databases and no agent may run.
    scripts = ('"test": "vitest run", "test:integration": "vitest run tests/integration", '
               '"test:e2e": "vitest run tests/e2e", "test:api": "vitest run tests/api", "test:unit": "vitest run tests/unit"')
    package = '{"name": "api", "scripts": {' + scripts + '}, "devDependencies": {"vitest": "4.1.11"}}\n'
    files = {'api/package.json': package}
    files.update({f'api/tests/{folder}/a.test.ts': "import { it } from 'vitest';\nit('a', () => {});\n"
                  for folder in ('unit', 'integration', 'e2e', 'api')})
    _commit(tmp_path, files)
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and text.count('init added') == 1, text
    after = package.replace('"vitest run tests/unit"', '"vitest run tests/unit flowguard.static.test.mjs"')
    assert (tmp_path / 'api/package.json').read_text(encoding='utf-8') == after, text       # the unit suite, once
    # the static test already in one suite: init adds it nowhere else, also with only integration suites left
    wired = package.replace('"vitest run tests/integration"', '"vitest run tests/integration flowguard.static.test.mjs"')
    for start in (wired.replace(', "test:unit": "vitest run tests/unit"', '').replace(', "test:api": "vitest run tests/api"', ''),
                  package.replace(', "test:unit": "vitest run tests/unit"', '').replace(', "test:api": "vitest run tests/api"', '')):
        (tmp_path / 'api/package.json').write_text(start, encoding='utf-8')
        code, text = _flowguard(tmp_path, 'init')
        assert code == 0 and 'init added' not in text and (tmp_path / 'api/package.json').read_text(encoding='utf-8') == start, text
        assert _says(text, 'api', None) is None, text
        assert 'api/package.json script "test" may discover separate suites' in text, text
        assert 'npm test runs python -m flowguard check --static' not in text, text


TEST_FILE = "import { it } from 'vitest';\nit('a', () => {});\n"


def _script_packages(root, packages):
    """Commit one package.json per folder, its scripts given, with a test file in each folder named after it."""
    files = {}
    for folder, (scripts, folders) in packages.items():
        files[f'{folder}/package.json'] = scripts if isinstance(scripts, str) else \
            json.dumps({'name': folder, 'scripts': scripts, 'devDependencies': {'vitest': VITEST}}) + '\n'
        files.update({f'{folder}/{inner}/a.test.ts': TEST_FILE for inner in folders})
    _commit(root, files)
    return {folder: files[f'{folder}/package.json'] for folder in packages}


def _scripts(root, folder):
    return json.loads((root / folder / 'package.json').read_text(encoding='utf-8'))['scripts']


def test_init_wires_a_filtered_test_script_first_and_names_the_script_that_runs_the_static_test(tmp_path):
    # Round 23: "test": "vitest run src" beside test:unit got the static test in test:unit only, so npm test did not
    # run it, and init still printed that npm test runs the check; so it did with only integration suites or no script.
    start = _script_packages(tmp_path, {
        'filtered': ({'test': 'vitest run src', 'test:unit': 'vitest run tests/unit'}, ['src', 'tests/unit']),
        'unitonly': ({'test:unit': 'vitest run tests/unit'}, ['tests/unit']),
        'suites': ({'test:integration': 'vitest run tests/integration', 'test:e2e': 'vitest run tests/e2e'},
                   ['tests/integration', 'tests/e2e']),
        'bare': ('{"name": "bare", "devDependencies": {"vitest": "4.1.11"}}\n', []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    assert _scripts(tmp_path, 'filtered') == {'test': 'vitest run src flowguard.static.test.mjs', 'test:unit': 'vitest run tests/unit'}
    assert ('filtered/package.json script "test" runs vitest on named paths only; init added flowguard.static.test.mjs: '
            'vitest run src flowguard.static.test.mjs') in text, text
    assert _scripts(tmp_path, 'unitonly') == {'test:unit': 'vitest run tests/unit flowguard.static.test.mjs'}
    for folder in ('suites', 'bare'):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], text
    assert text.count('init added') == 2 and text.count('npm test runs') == 1, text
    for again in (text, _flowguard(tmp_path, 'init')[1]):
        assert 'Generated filtered/flowguard.static.test.mjs (vitest): npm test runs python -m flowguard check --static' in again
        assert 'Generated unitonly/flowguard.static.test.mjs (vitest): npm run test:unit runs python -m flowguard check --static' \
            in again, again
        assert ('suites/package.json scripts "test:integration", "test:e2e" run vitest on integration, end-to-end or other '
                'suites that reach real databases and services: init leaves them alone; to run the check with one of them, '
                'add "&& vitest run flowguard.static.test.mjs" to it yourself') in again, again
        for folder in ('suites', 'bare'):
            assert (f'Generated {folder}/flowguard.static.test.mjs (vitest), but init finds no script in {folder}/package.json '
                    'that runs it: add "&& vitest run flowguard.static.test.mjs" to the script you run your tests with, so it '
                    'runs python -m flowguard check --static and fails on red (npx vitest run flowguard.static.test.mjs runs '
                    'it alone).') in again, again
    assert 'init added' not in again and _scripts(tmp_path, 'filtered')['test'] == 'vitest run src flowguard.static.test.mjs', again


def test_init_tries_the_next_script_after_one_it_cannot_wire(tmp_path):
    # Round 23: a unit script that names its own root, or that init cannot edit safely, ended the search.
    _script_packages(tmp_path, {
        'rooted': ({'test:unit': 'vitest run tests/unit --root .', 'test:api': 'vitest run tests/api'}, ['tests/unit', 'tests/api']),
        'names': ({'test:unit': 'vitest run tests/unit -t fast', 'test:api': 'vitest run tests/api'}, ['tests/unit', 'tests/api']),
        # the file spells the slash as \/ : the command JSON reads is not spelled as json.dumps writes it
        'escaped': ('{"name": "escaped", "scripts": {"test:unit": "vitest run tests\\/unit", "test:api": "vitest run tests/api"}, '
                    '"devDependencies": {"vitest": "4.1.11"}}\n', ['tests/unit', 'tests/api']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and text.count('init added') == 3, text
    for folder, command in (('rooted', 'vitest run tests/unit --root .'), ('names', 'vitest run tests/unit -t fast'),
                            ('escaped', 'vitest run tests/unit')):
        assert _scripts(tmp_path, folder) == {'test:unit': command, 'test:api': 'vitest run tests/api flowguard.static.test.mjs'}
        assert f'Generated {folder}/flowguard.static.test.mjs (vitest): npm run test:api runs python -m flowguard check' in text, text
    for folder, option, command in (('rooted', '--root', 'vitest run tests/unit --root .'),
                                    ('names', '-t', 'vitest run tests/unit -t fast')):
        assert (f'{folder}/package.json script "test:unit" runs vitest with {option}, which init does not read ({command}): '
                'init cannot tell whether it runs flowguard.static.test.mjs; if it does not, add "&& vitest run flowguard.static.test.mjs" '
                'to it yourself') in text, text
    assert ('escaped/package.json script "test:unit" runs vitest on named paths only: change it to vitest run tests/unit '
            'flowguard.static.test.mjs so it runs flowguard.static.test.mjs too') in text, text
    assert '"test:unit": "vitest run tests\\/unit"' in (tmp_path / 'escaped/package.json').read_text(encoding='utf-8')


def test_init_wires_the_unit_script_and_leaves_other_suites_and_watch_scripts_alone(tmp_path):
    # Round 23: the other-suite test was a word match on the name (test:int, test:db and a test:all that runs
    # tests/integration got the static test), and among unit scripts the file order picked a watch variant.
    _script_packages(tmp_path, {
        'suites': ({'test:int': 'vitest run tests/int', 'test:integrations': 'vitest run tests/integrations',
                    'test:db': 'vitest run tests/db', 'test:it': 'vitest run tests/it',
                    'test:acceptance': 'vitest run tests/acceptance', 'test:all': 'vitest run tests/core tests/integration',
                    'test': 'vitest run tests/integration', 'test:core': 'vitest run tests/core'},
                   ['tests/int', 'tests/integrations', 'tests/db', 'tests/it', 'tests/acceptance', 'tests/integration',
                    'tests/core']),
        'ranked': ({'test:unit:watch': 'vitest watch tests/unit', 'test:quick': 'vitest --watch tests/unit',
                    'test:unit-ci': 'vitest run tests/unit --reporter=junit', 'test:unit': 'vitest run tests/unit --reporter=dot'},
                   ['tests/unit']),
        'lengths': ({'test:units-all': 'vitest run tests/u', 'test:api': 'vitest run tests/api', 'test:units': 'vitest run tests/u'},
                    ['tests/u', 'tests/api']),
        'plain': ({'unit': 'vitest run tests/unit', 'test:smoke': 'vitest run tests/smoke'}, ['tests/unit', 'tests/smoke']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and text.count('init added') == 4, text
    for folder, script in (('suites', 'test:core'), ('ranked', 'test:unit'), ('lengths', 'test:units'), ('plain', 'unit')):
        added = [name for name, command in _scripts(tmp_path, folder).items() if 'flowguard.static.test.mjs' in command]
        assert added == [script], (folder, added, text)
        assert f'Generated {folder}/flowguard.static.test.mjs (vitest): npm run {script} runs python -m flowguard check' in text, text
    assert 'leaves them alone' not in text, text


def test_init_finds_the_static_test_in_every_call_of_every_test_script(tmp_path):
    # Round 23: only a bare word in a script's first runner call counted, so ./flowguard.static.test.mjs, a later
    # && call or a run of the whole folder (.) got the static test a second time.
    start = _script_packages(tmp_path, {
        'dotted': ({'test:unit': 'vitest run tests/unit ./flowguard.static.test.mjs', 'test:api': 'vitest run tests/api'},
                   ['tests/unit', 'tests/api']),
        'later': ({'test:unit': 'vitest run tests/unit && vitest run tests/api flowguard.static.test.mjs'}, ['tests/unit', 'tests/api']),
        'whole': ({'test': 'vitest run ./'}, []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and 'init added' not in text, text
    for folder, script in (('dotted', 'npm run test:unit'), ('later', 'npm run test:unit'), ('whole', 'npm test')):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], text
        assert f'Generated {folder}/flowguard.static.test.mjs (vitest): {script} runs python -m flowguard check' in text, text


def _says(text, folder, runs):
    """The line init printed for the static test of `folder`: which script runs it, or None for 'no script'."""
    line = next(line for line in text.splitlines() if line.startswith(f'Generated {folder}/flowguard.static.test.'))
    if ' runs python -m flowguard check --static and fails on red.' in line and '), but ' not in line:
        return line.split('): ', 1)[1].split(' runs python', 1)[0]
    assert runs is None, line
    return None


def test_init_reads_only_calls_whose_options_it_knows_and_never_turns_the_static_test_into_an_option_value(tmp_path):
    # Round 23 final check of r23-init: jest's --testPathIgnorePatterns made the wired file an ignore pattern; an
    # option init does not know made a test script "run nothing"; -t with the file named still counted as running
    # it; vitest's -w (watch) was wired; jest's -w (workers) is harmless.
    jest = lambda scripts: json.dumps({'name': 'j', 'scripts': scripts, 'devDependencies': {'jest': '29.7.0'}}) + '\n'
    start = _script_packages(tmp_path, {
        'ignore': (jest({'test': 'jest', 'test:unit': 'jest tests/unit --testPathIgnorePatterns fixtures'}), ['tests/unit']),
        'workers': (jest({'test:unit': 'jest tests/unit -w 2 --ci'}), ['tests/unit']),
        'unknown': ({'test': 'vitest run --typecheck'}, []),
        'named': ({'test': 'vitest run flowguard.static.test.mjs -t fast'}, []),
        'watch': ({'test:unit': 'vitest -w tests/unit'}, ['tests/unit']),
        'known': ({'test:unit': 'vitest run tests/unit --reporter dot --coverage --maxWorkers=2'}, ['tests/unit']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    for folder in ('ignore', 'unknown', 'named', 'watch'):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], (folder, text)
    assert _scripts(tmp_path, 'workers') == {'test:unit': 'jest tests/unit -w 2 --ci flowguard.static.test.js'}, text
    assert _scripts(tmp_path, 'known') == {
        'test:unit': 'vitest run tests/unit --reporter dot --coverage --maxWorkers=2 flowguard.static.test.mjs'}, text
    for folder, runs in (('ignore', 'npm test'), ('workers', 'npm run test:unit'), ('unknown', None), ('named', None),
                         ('watch', None), ('known', 'npm run test:unit')):
        assert _says(text, folder, runs) == runs, (folder, text)
    assert ('ignore/package.json script "test:unit" runs jest with --testPathIgnorePatterns, which init does not read '
            '(jest tests/unit --testPathIgnorePatterns fixtures)') in text, text
    assert ('unknown/package.json script "test" runs vitest with --typecheck, which init does not read (vitest run --typecheck): '
            'init cannot tell whether it runs flowguard.static.test.mjs') in text, text
    assert 'named/package.json script "test" runs vitest with -t, which init does not read' in text, text


def test_init_never_counts_a_call_that_picks_its_files_elsewhere_as_running_the_static_test(tmp_path):
    # Round 23 check: -c, --project, --shard and --changed counted as running every file, so init printed "npm test runs"
    # for a test script that runs one config's files only; --dir without paths got no line and advice that broke it.
    start = _script_packages(tmp_path, {
        'config': ({'test': 'vitest run -c vitest.unit.config.ts', 'test:e2e': 'vitest run tests/e2e'}, ['tests/e2e', 'tests/unit']),
        'project': ({'test': 'vitest run --project unit', 'test:unit': 'vitest run tests/unit'}, ['tests/unit']),
        'folder': ({'test': 'vitest run --dir src'}, ['src']),
        'shard': ({'test': 'vitest run --shard=1/2'}, []),
        'covered': ({'test': 'vitest run', 'test:changed': 'vitest run --changed'}, []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and text.count('init added') == 1, text
    assert _scripts(tmp_path, 'project') == {'test': 'vitest run --project unit',
                                             'test:unit': 'vitest run tests/unit flowguard.static.test.mjs'}, text
    for folder in ('config', 'folder', 'shard', 'covered'):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], text
    for folder, runs in (('config', None), ('project', 'npm run test:unit'), ('folder', None), ('shard', None),
                         ('covered', 'npm test')):
        assert _says(text, folder, runs) == runs, text
    for folder, option, command in (('config', '-c', 'vitest run -c vitest.unit.config.ts'),
                                    ('project', '--project', 'vitest run --project unit'),
                                    ('folder', '--dir', 'vitest run --dir src'), ('shard', '--shard', 'vitest run --shard=1/2')):
        assert (f'{folder}/package.json script "test" runs vitest with {option}, which init does not read ({command}): '
                'init cannot tell whether it runs flowguard.static.test.mjs; if it does not, add "&& vitest run flowguard.static.test.mjs" '
                'to it yourself') in text, text
    assert ('config/package.json script "test:e2e" runs vitest on an integration, end-to-end or other suite that reaches '
            'real databases and services: init leaves it alone') in text, text
    # npm test already runs every file: a script with no path that picks its own files is not worth a line
    assert 'test:changed' not in text, text


def test_init_never_names_a_watch_script_or_another_suite_as_the_script_that_runs_the_static_test(tmp_path):
    # Round 23 check: with nothing wired, init named the first script of the file that ran the static test, also a
    # database suite or a watch script, and named a suite with its own config that does not run it at all.
    start = _script_packages(tmp_path, {
        'configs': ({'test:integration': 'vitest run -c vitest.integration.config.ts', 'test:unit': 'vitest run -c vitest.unit.config.ts'},
                    []),
        'watching': ({'test:watch': 'vitest watch', 'test:ci': 'vitest run --coverage'}, []),
        'database': ({'test:integration': 'DATABASE_URL=x vitest run'}, []),
        'both': ({'test:watch': 'vitest watch', 'test:integration': 'vitest run'}, []),
        # a watch script that already names the static test: nothing is added a second time
        'named': ({'test:watch': 'vitest watch tests/unit flowguard.static.test.mjs', 'test:unit': 'vitest run tests/unit'},
                  ['tests/unit']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and 'init added' not in text, text
    for folder in start:
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], text
    for folder, runs in (('configs', None), ('watching', 'npm run test:ci'), ('database', None), ('both', None), ('named', None)):
        assert _says(text, folder, runs) == runs, text
    edit = ('add "&& vitest run flowguard.static.test.mjs" to the script you run your tests with, so it runs python -m '
            'flowguard check --static and fails on red')
    assert f'Generated configs/flowguard.static.test.mjs (vitest), but init finds no script in configs/package.json that runs it: {edit}' \
        in text, text
    assert ('configs/package.json script "test:integration" runs vitest on an integration, end-to-end or other suite') in text, text
    assert 'configs/package.json script "test:unit" runs vitest with -c, which init does not read (vitest run -c vitest.unit.config.ts)' in text, text
    for folder, left in (('database', '"test:integration" runs'), ('both', '"test:watch", "test:integration" run'),
                         ('named', '"test:watch" runs')):
        assert (f'Generated {folder}/flowguard.static.test.mjs (vitest), but in {folder}/package.json only {left} it, and init '
                f'names no watch or debug script, nor a suite that reaches real databases and services: {edit}') in text, text


def test_init_reads_only_whole_folders_as_other_suites(tmp_path):
    # Round 23 check: folders were also split on - and _, so src/lazy-load (load) or packages/it-utils (it) made a
    # unit script, or the test script itself, another suite; npm test then did not run the static test.
    _script_packages(tmp_path, {
        'lazy': ({'test': 'vitest run src/lazy-load src/core', 'test:unit': 'vitest run src/core'}, ['src/lazy-load', 'src/core']),
        'utils': ({'test:unit': 'vitest run packages/it-utils'}, ['packages/it-utils']),
        'perf': ({'test:unit': 'vitest run src/perf_utils'}, ['src/perf_utils']),
        'whole': ({'test:unit': 'vitest run src/db', 'test:api': 'vitest run tests/load/api'}, ['src/db', 'tests/load/api']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and text.count('init added') == 3, text
    assert _scripts(tmp_path, 'lazy') == {'test': 'vitest run src/lazy-load src/core flowguard.static.test.mjs',
                                          'test:unit': 'vitest run src/core'}, text
    for folder, path in (('utils', 'packages/it-utils'), ('perf', 'src/perf_utils')):
        assert _scripts(tmp_path, folder) == {'test:unit': f'vitest run {path} flowguard.static.test.mjs'}, text
    for folder, runs in (('lazy', 'npm test'), ('utils', 'npm run test:unit'), ('perf', 'npm run test:unit'), ('whole', None)):
        assert _says(text, folder, runs) == runs, text
    # a whole folder named db or load is another suite
    assert ('whole/package.json scripts "test:unit", "test:api" run vitest on integration, end-to-end or other suites that '
            'reach real databases and services: init leaves them alone') in text, text


def test_init_reads_watch_turned_off_as_no_watch(tmp_path):
    # Round 23 check: --watchAll=false (Jest's way to turn watching off) and --watch=false counted as watching, so the
    # unit script was skipped without a word; a script that does watch is still never the one.
    jest = '{"name": "%s", "scripts": {"test:unit": "jest %s tests/unit"}, "devDependencies": {"jest": "29.7.0"}}\n'
    _script_packages(tmp_path, {
        'off': ({'test:unit-dev': 'vitest --watch tests/unit', 'test:unit': 'vitest --watch=false tests/unit'}, ['tests/unit']),
        'apart': ({'test:unit': 'vitest --watch false tests/unit'}, ['tests/unit']),
        'jest': (jest % ('jest', '--watchAll=false'), ['tests/unit']),
        'jestapart': (jest % ('jestapart', '--watchAll false'), ['tests/unit']),
        'on': ({'test:unit': 'vitest --watch=true tests/unit'}, ['tests/unit']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and text.count('init added') == 4, text
    assert _scripts(tmp_path, 'off') == {'test:unit-dev': 'vitest --watch tests/unit',
                                         'test:unit': 'vitest --watch=false tests/unit flowguard.static.test.mjs'}, text
    assert _scripts(tmp_path, 'apart') == {'test:unit': 'vitest --watch false tests/unit flowguard.static.test.mjs'}, text
    assert _scripts(tmp_path, 'jest') == {'test:unit': 'jest --watchAll=false tests/unit flowguard.static.test.js'}, text
    assert _scripts(tmp_path, 'jestapart') == {'test:unit': 'jest --watchAll false tests/unit flowguard.static.test.js'}, text
    assert _scripts(tmp_path, 'on') == {'test:unit': 'vitest --watch=true tests/unit'}, text
    for folder, runs in (('off', 'npm run test:unit'), ('apart', 'npm run test:unit'), ('jest', 'npm run test:unit'),
                         ('jestapart', 'npm run test:unit'), ('on', None)):
        assert _says(text, folder, runs) == runs, text


def _jest(folder, scripts, **fields):
    return json.dumps({'name': folder, **fields, 'scripts': scripts, 'devDependencies': {'jest': '29.7.0'}}) + '\n'


def test_init_never_reads_an_option_value_as_a_path_nor_adds_its_test_where_an_option_would_take_it(tmp_path):
    # Round 24 review: the value of --coverage.include or of vitest's -u / --update read as a folder, so init added
    # the static test to a script that runs every file, and vitest then ran that file alone (vitest 4 reads
    # "vitest run -u tests" as update "tests" and no filter); added after a trailing -u or --silent, the file
    # became that option's value (vitest refuses "--silent flowguard.static.test.mjs").
    start = _script_packages(tmp_path, {
        'included': ({'test': 'vitest run --coverage --coverage.include src'}, ['src']),
        'update': ({'test': 'vitest run', 'test:update': 'vitest run -u tests'}, ['tests']),
        'spelled': ({'test': 'vitest run --update tests --coverage.reporter text'}, ['tests', 'text']),
        'trailing': ({'test:unit': 'vitest run tests/unit -u'}, ['tests/unit']),
        'silent': ({'test:unit': 'vitest run tests/unit --silent'}, ['tests/unit']),
        'given': ({'test:unit': 'vitest run tests/unit --update=new'}, ['tests/unit']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    for folder in ('included', 'update', 'spelled'):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], (folder, text)
        assert _says(text, folder, 'npm test') == 'npm test', (folder, text)
    for folder, command in (('trailing', 'vitest run tests/unit flowguard.static.test.mjs -u'),
                            ('silent', 'vitest run tests/unit flowguard.static.test.mjs --silent'),
                            ('given', 'vitest run tests/unit --update=new flowguard.static.test.mjs')):
        assert _scripts(tmp_path, folder) == {'test:unit': command}, (folder, text)
        assert (f'{folder}/package.json script "test:unit" runs vitest on named paths only; init added '
                f'flowguard.static.test.mjs: {command}') in text, text
        assert _says(text, folder, 'npm run test:unit') == 'npm run test:unit', (folder, text)


def test_init_reads_the_reporting_options_and_boolean_values_of_plain_test_scripts(tmp_path):
    # Round 24 review: jest's --reporters, --coverageReporters and --no-watchman and vitest's --no-color made a
    # plain test script one init cannot read, and --coverage.enabled true or --silent passed-only read the value
    # as a path, so a script that runs every file counted as running nothing. jest's arrays take every word after
    # them up to the next option, so the static test goes before a trailing --reporters.
    start = _script_packages(tmp_path, {
        'reporters': (_jest('reporters', {'test': 'jest --ci --reporters=default --reporters=jest-junit'}), []),
        'summary': (_jest('summary', {'test': 'jest --coverage --coverageReporters=text-summary --coverageDirectory out'}),
                    []),
        'watchman': (_jest('watchman', {'test:unit': 'jest --runInBand --no-watchman tests/unit'}), ['tests/unit']),
        'arrays': (_jest('arrays', {'test:unit': 'jest tests/unit --coverageReporters text lcov'}), ['tests/unit']),
        'color': ({'test:unit': 'vitest run --no-color tests/unit'}, ['tests/unit']),
        'enabled': ({'test': 'vitest run --coverage.enabled true'}, []),
        'shuffled': ({'test:unit': 'vitest run --sequence.shuffle tests/unit'}, ['tests/unit']),
        'passed': ({'test': 'vitest run --silent passed-only'}, []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and 'which init does not read' not in text, text
    for folder in ('reporters', 'summary', 'enabled', 'passed'):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], (folder, text)
        assert _says(text, folder, 'npm test') == 'npm test', (folder, text)
    for folder, command in (('watchman', 'jest --runInBand --no-watchman tests/unit flowguard.static.test.js'),
                            ('arrays', 'jest tests/unit flowguard.static.test.js --coverageReporters text lcov'),
                            ('color', 'vitest run --no-color tests/unit flowguard.static.test.mjs'),
                            ('shuffled', 'vitest run --sequence.shuffle tests/unit flowguard.static.test.mjs')):
        assert _scripts(tmp_path, folder) == {'test:unit': command}, (folder, text)
        assert _says(text, folder, 'npm run test:unit') == 'npm run test:unit', (folder, text)


def test_init_reads_a_vitest_option_that_takes_only_a_few_words_by_those_words(tmp_path):
    # Round 25 check: --silent took any word, so vitest 2's "vitest run --silent tests/unit" (a flag and a folder; vitest
    # 3.1 on take only true, yes, false, no or passed-only and refuse a path) counted as running every file and was
    # left without the static test. vitest 3 reads --coverage.all, --coverage.thresholds.autoUpdate and the poolOptions
    # booleans as flags, vitest 4 the word after them as their value (all: "tests/unit", and every file runs): a call
    # that gives one another word than true, yes, false or no is one init cannot read; before, init either left it
    # as running every file or added the static test, which vitest 4 then ran alone.
    vitest = lambda folder, scripts, version: json.dumps({'name': folder, 'scripts': scripts,
                                                          'devDependencies': {'vitest': version}}) + '\n'
    start = _script_packages(tmp_path, {
        'silent': (vitest('silent', {'test': 'vitest run --silent tests/unit'}, '^2.1.9'), ['tests/unit']),
        'yes': ({'test': 'vitest run --silent yes'}, []),
        'all': (vitest('all', {'test': 'vitest run --coverage --coverage.all tests/unit'}, '^3.2.4'), ['tests/unit']),
        'auto': (vitest('auto', {'test:unit': 'vitest run --coverage.thresholds.autoUpdate tests/unit'}, '^3.2.4'),
                 ['tests/unit']),
        'pool': ({'test:unit': 'vitest run --poolOptions.forks.singleFork tests/unit'}, ['tests/unit']),
        'alltrue': ({'test:unit': 'vitest run --coverage.all true tests/unit'}, ['tests/unit']),
        'autolast': ({'test:unit': 'vitest run tests/unit --coverage.thresholds.autoUpdate'}, ['tests/unit']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    for folder, script, command in (
            ('silent', 'test', 'vitest run --silent tests/unit flowguard.static.test.mjs'),
            ('alltrue', 'test:unit', 'vitest run --coverage.all true tests/unit flowguard.static.test.mjs'),
            ('autolast', 'test:unit', 'vitest run tests/unit flowguard.static.test.mjs --coverage.thresholds.autoUpdate')):
        assert _scripts(tmp_path, folder) == {script: command}, (folder, text)
        runs = 'npm test' if script == 'test' else 'npm run ' + script
        assert _says(text, folder, runs) == runs, (folder, text)
    assert (tmp_path / 'yes/package.json').read_text(encoding='utf-8') == start['yes'], text
    assert _says(text, 'yes', 'npm test') == 'npm test', text
    for folder, script, option in (('all', 'test', '--coverage.all'), ('auto', 'test:unit', '--coverage.thresholds.autoUpdate'),
                                   ('pool', 'test:unit', '--poolOptions.forks.singleFork')):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], (folder, text)
        assert _says(text, folder, None) is None, (folder, text)
        assert (f'{folder}/package.json script "{script}" runs vitest with {option}, which init does not read '
                f'({json.loads(start[folder])["scripts"][script]}): init cannot tell whether it runs '
                'flowguard.static.test.mjs; if it does not, add "&& vitest run flowguard.static.test.mjs" to it yourself'
                ) in text, (folder, text)

def test_init_reads_a_runner_started_through_node_and_spells_each_edit_the_way_jest_runs_an_es_module(tmp_path):
    # Round 24 review: "node --experimental-vm-modules node_modules/jest/bin/jest.js", jest's own way to run ES
    # module tests, was no call of jest, and the advice "&& jest flowguard.static.test.js" fails to parse the
    # generated ES module test (jest runs it only under --experimental-vm-modules).
    node = 'node --experimental-vm-modules node_modules/jest/bin/jest.js'
    start = _script_packages(tmp_path, {
        'whole': (_jest('whole', {'test': node}, type='module'), []),
        'unit': (_jest('unit', {'test': f'{node} tests/unit'}, type='module'), ['tests/unit']),
        'started': ({'test:unit': 'node node_modules/vitest/vitest.mjs run tests/unit'}, ['tests/unit']),
        'named': (_jest('named', {'test': f'{node} --testNamePattern=fast'}, type='module'), []),
        'options': (_jest('options', {'test': 'NODE_OPTIONS=--experimental-vm-modules jest -t fast'}, type='module'), []),
        'none': (_jest('none', {'test': 'echo none'}, type='module'), []),
        'commonjs': (_jest('commonjs', {'test': 'echo none'}), []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    assert (tmp_path / 'whole/package.json').read_text(encoding='utf-8') == start['whole'], text
    assert _says(text, 'whole', 'npm test') == 'npm test', text
    assert _scripts(tmp_path, 'unit') == {'test': f'{node} tests/unit flowguard.static.test.js'}, text
    assert _scripts(tmp_path, 'started') == {'test:unit': 'node node_modules/vitest/vitest.mjs run tests/unit '
                                                          'flowguard.static.test.mjs'}, text
    for folder, call, alone in (('named', f'{node} flowguard.static.test.js', f'{node} flowguard.static.test.js'),
                                ('options', 'NODE_OPTIONS=--experimental-vm-modules jest flowguard.static.test.js',
                                 'NODE_OPTIONS=--experimental-vm-modules npx jest flowguard.static.test.js'),
                                ('none', f'{node} flowguard.static.test.js', f'{node} flowguard.static.test.js'),
                                ('commonjs', 'jest flowguard.static.test.js', 'npx jest flowguard.static.test.js')):
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], (folder, text)
        assert (f'Generated {folder}/flowguard.static.test.js (jest), but init finds no script in {folder}/package.json '
                f'that runs it: add "&& {call}" to the script you run your tests with, so it runs python -m flowguard '
                f'check --static and fails on red ({alone} runs it alone).') in text, (folder, text)
    for folder, option, call in (('named', '--testNamePattern', f'{node} flowguard.static.test.js'),
                                 ('options', '-t', 'NODE_OPTIONS=--experimental-vm-modules jest flowguard.static.test.js')):
        assert (f'{folder}/package.json script "test" runs jest with {option}, which init does not read '
                f'({json.loads(start[folder])["scripts"]["test"]}): init cannot tell whether it runs '
                f'flowguard.static.test.js; if it does not, add "&& {call}" to it yourself') in text, (folder, text)


def test_an_es_module_jest_package_whose_script_sets_the_vm_flag_outside_jests_own_call_gets_an_es_module_test(tmp_path):
    # Final check of r25-init: `export NODE_OPTIONS=--experimental-vm-modules && jest`, Windows' `set NODE_OPTIONS=... &&
    # npx jest` and a script that runs jest through `npm run` under the flag got the CommonJS test, which jest under
    # the flag loads as an ES module of a "type": "module" package and fails (`require is not defined`).
    _script_packages(tmp_path, {
        'export': (_jest('export', {'test': 'export NODE_OPTIONS=--experimental-vm-modules && jest'}, type='module'), []),
        'winset': (_jest('winset', {'test': 'set NODE_OPTIONS=--experimental-vm-modules && npx jest'}, type='module'), []),
        'chain': (_jest('chain', {'test': 'NODE_OPTIONS=--experimental-vm-modules npm run test:jest', 'test:jest': 'jest'},
                        type='module'), []),
        'plain': (_jest('plain', {'test': 'jest'}, type='module'), []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    for folder in ('export', 'winset', 'chain'):
        generated = (tmp_path / folder / 'flowguard.static.test.js').read_text(encoding='utf-8')
        assert "from 'node:" in generated and 'require(' not in generated, (folder, generated)
    generated = (tmp_path / 'plain/flowguard.static.test.js').read_text(encoding='utf-8')
    assert "require('node:child_process')" in generated, generated       # jest without the flag loads CommonJS


def test_init_starts_jest_for_an_es_module_package_without_another_script_s_settings_or_debugger(tmp_path):
    # Round 25 check: the advice for other scripts copied the whole start of any call with --experimental-vm-modules,
    # a debugger that waits (--inspect-brk) or an integration suite's database URL with its password included; and
    # jest's documented debug script counted as the suite that runs the check.
    node = 'node --experimental-vm-modules node_modules/jest/bin/jest.js'
    start = _script_packages(tmp_path, {
        'debugname': (_jest('debugname', {'debug': f'node --inspect-brk --experimental-vm-modules node_modules/jest/bin/jest.js '
                                                   '--runInBand', 'test': 'echo no tests yet'}, type='module'), []),
        'debugonly': (_jest('debugonly', {'test:debug': 'node --inspect-brk --experimental-vm-modules '
                                                        'node_modules/jest/bin/jest.js --runInBand', 'test': 'echo none'},
                            type='module'), []),
        'envfirst': (_jest('envfirst', {'test:integration': 'DATABASE_URL=postgres://u:secret@localhost/t '
                                                            'NODE_OPTIONS=--experimental-vm-modules jest tests/integration',
                                        'test': 'echo none'}, type='module'), ['tests/integration']),
        'heap': (_jest('heap', {'test': 'node --max-old-space-size=4096 --experimental-vm-modules node_modules/.bin/jest -t fast'},
                       type='module'), []),
        'crossenv': (_jest('crossenv', {'test': 'cross-env NODE_OPTIONS="--experimental-vm-modules --no-warnings" jest -t a'},
                           type='module'), []),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and 'secret' not in text and '--inspect-brk' not in text.replace(start['debugname'], ''), text
    for folder in start:
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == start[folder], (folder, text)
        assert _says(text, folder, None) is None, (folder, text)
    advice = lambda folder, call, alone, found=None: (
        f'Generated {folder}/flowguard.static.test.js (jest), but {found or f"init finds no script in {folder}/package.json that runs it"}: '
        f'add "&& {call} flowguard.static.test.js" to the script you run your tests with, so it runs python -m flowguard '
        f'check --static and fails on red ({alone} flowguard.static.test.js runs it alone).')
    vm = 'NODE_OPTIONS=--experimental-vm-modules jest'
    for line in (advice('debugname', node, node),
                 advice('debugonly', node, node, 'in debugonly/package.json only "test:debug" runs it, and init names no '
                                                 'watch or debug script, nor a suite that reaches real databases and services'),
                 advice('envfirst', vm, 'NODE_OPTIONS=--experimental-vm-modules npx jest'),
                 'envfirst/package.json script "test:integration" runs jest on an integration, end-to-end or other suite that '
                 f'reaches real databases and services: init leaves it alone; to run the check with it, add "&& {vm} '
                 'flowguard.static.test.js" to it yourself',
                 advice('heap', 'node --experimental-vm-modules node_modules/.bin/jest',
                        'node --experimental-vm-modules node_modules/.bin/jest'),
                 # the edit named for a script still starts jest the way that script does
                 'heap/package.json script "test" runs jest with -t, which init does not read (node --max-old-space-size=4096 '
                 '--experimental-vm-modules node_modules/.bin/jest -t fast): init cannot tell whether it runs '
                 'flowguard.static.test.js; if it does not, add "&& node --max-old-space-size=4096 --experimental-vm-modules '
                 'node_modules/.bin/jest flowguard.static.test.js" to it yourself',
                 advice('crossenv', f'cross-env {vm}', f'npx cross-env {vm}')):
        assert line in text, (line, text)


def test_init_writes_a_commonjs_test_for_an_es_module_package_whose_scripts_run_plain_jest(tmp_path):
    # Round 25 check: a "type": "module" package whose scripts run jest without --experimental-vm-modules loads every
    # test as CommonJS, so the generated ES module test failed ("Cannot use import statement outside a module") in the
    # script init had added it to, and the advice spelled two different calls in one output.
    start = _script_packages(tmp_path, {
        'plain': (_jest('plain', {'test': 'jest --ci -t one', 'test:unit': 'jest tests/unit'}, type='module'), ['tests/unit']),
        'bare': (_jest('bare', {'test': 'jest -t fast'}, type='module'), []),
        'mixed': (_jest('mixed', {'test:legacy': 'jest tests/legacy', 'test': 'NODE_OPTIONS=--experimental-vm-modules jest -t a'},
                        type='module'), ['tests/legacy']),
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    for folder in ('plain', 'bare'):
        generated = (tmp_path / folder / 'flowguard.static.test.js').read_text(encoding='utf-8')
        assert "require('node:child_process')" in generated and "from 'node:" not in generated, (folder, generated)
    assert _scripts(tmp_path, 'plain') == {'test': 'jest --ci -t one', 'test:unit': 'jest tests/unit flowguard.static.test.js'}
    assert _says(text, 'plain', 'npm run test:unit') == 'npm run test:unit', text
    assert ('plain/package.json script "test" runs jest with -t, which init does not read (jest --ci -t one): init cannot tell '
            'whether it runs flowguard.static.test.js; if it does not, add "&& jest flowguard.static.test.js" to it yourself'
            ) in text, text
    assert ('Generated bare/flowguard.static.test.js (jest), but init finds no script in bare/package.json that runs it: add '
            '"&& jest flowguard.static.test.js" to the script you run your tests with') in text, text
    assert '"&& jest flowguard.static.test.js" to it yourself' in text.partition('bare/package.json script "test"')[2], text
    # a package that runs jest under --experimental-vm-modules keeps the ES module test, and a call without the flag
    # cannot load it: init neither adds it there nor names that call's way of starting jest
    generated = (tmp_path / 'mixed/flowguard.static.test.js').read_text(encoding='utf-8')
    assert "import { spawnSync } from 'node:child_process';" in generated, generated
    assert (tmp_path / 'mixed/package.json').read_text(encoding='utf-8') == start['mixed'], text
    assert _says(text, 'mixed', None) is None, text
    assert ('Generated mixed/flowguard.static.test.js (jest), but init finds no script in mixed/package.json that runs it: add '
            '"&& NODE_OPTIONS=--experimental-vm-modules jest flowguard.static.test.js"') in text, text
    assert '&& jest flowguard.static.test.js' not in text.partition('Generated mixed/')[2].partition('Generated ')[0], text

# ---- real vitest -----------------------------------------------------------------------------------

def _tool(name):
    found = shutil.which(name)
    assert found, f'{name} is required for the vitest adapter tests (GitHub runners and this machine have it)'
    return found


# `vitest_home` (tests/conftest.py): a folder with vitest VITEST installed, once a session for every module that
# runs vitest.


def _vitest(project, home, *arguments):
    run = subprocess.run([_tool('node'), str(home / 'node_modules/vitest/vitest.mjs'), 'run', *arguments], cwd=project,
                         capture_output=True, encoding='utf-8', timeout=600, env=_environment())
    # vitest colours its output where it detects CI; a failed case's message then ends with a colour reset (`\x1b[39m`)
    # that splits one red into two lines that differ. The tests read the text a reader sees, without the colours: its
    # stderr (vitest's failures) first, then its stdout, which ends with the summary and the FlowGuard block.
    return run.returncode, display_text(ANSI.sub('', run.stderr + run.stdout))


ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
TITLE = re.compile(r'^FlowGuard \d+\.\d+ \(', re.M)


def _block(text):
    """The FlowGuard block a vitest run printed last, after its summary: its first line and the lines after it, each
    of one of the block's shapes (`_cli_fixture.block`)."""
    starts = [match.start() for match in TITLE.finditer(text)]
    assert starts, text
    assert 'Test Files' in text[:starts[-1]] and 'Test Files' not in text[starts[-1]:], text       # after the summary
    return _cli_fixture.block(text[starts[-1]:].rstrip())


def _assert_vitest_test_status(block, *, note='', row=''):
    suffix = re.escape(f'; {note}') if note else ''
    assert re.fullmatch(r'FlowGuard \d+\.\d+ \(.*\): [^;]+' + suffix + r'; \d+\.\d s', block[0]), block
    assert [line for line in block[1:] if line.startswith('tests: ')] == ([f'tests: {row}'] if row else []), block
    if row:
        assert block[1] == f'tests: {row}', block


def _fees_project(home, name):
    root = home / name
    _commit(root, {'package.json': '{"name": "fees", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                                   '"devDependencies": {"vitest": "' + VITEST + '"}}\n', **FEES})
    code, text = _flowguard(root, 'init')
    assert code == 0 and 'Generated flowguard.vitest.mjs and vitest.config.mjs' in text, text
    _commit(root, message='flowguard init')
    return root


def _vitest_project_outcomes(root, home, *arguments, plain=False):
    results = root / '.flowguard/cache/fixture-results.json'
    args = ['--reporter=default', '--reporter=json', f'--outputFile.json={results}']
    if plain:
        args += ['--config', 'vitest.plain.mjs']
    if results.exists():
        results.unlink()
    code, text = _vitest(root, home, *args, *arguments)
    if not results.is_file():
        return code, text, {}
    report = json.loads(results.read_text(encoding='utf-8'))
    tests = {case['fullName']: (case['status'], case['failureMessages'])
             for suite in report['testResults'] if suite['name'].endswith('.test.ts')
             for case in suite['assertionResults']}
    return code, text, tests


@pytest.fixture()
def worker_evidence(vitest_home, tmp_path, monkeypatch):
    """Observe the Python stdin without replacing Vitest's execution or FlowGuard's verdict."""
    root = vitest_home / tmp_path.name
    _commit(root, {
        'package.json': '{"name":"evidence","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'vitest.config.mjs': '''
            import { appendFileSync } from 'node:fs';
            import { defineConfig } from 'vitest/config';
            const discovery = {
              name: 'observe-discovery',
              configureVitest({ project }) {
                const glob = project.globTestFiles;
                let nativeCalled = false;
                function observed(...filters) {
                  appendFileSync('audit.log', filters.length ? 'native glob\\n' : 'adapter glob\\n');
                  if (filters.length) nativeCalled = true;
                  return glob.apply(this, filters);
                }
                Object.defineProperty(project, 'globTestFiles', { get() {
                  return nativeCalled && process.env.FLOWGUARD_TEST_HIDE_GLOB ? undefined : observed;
                } });
              },
            };
            export default defineConfig({
              plugins: [discovery],
              test: { globalSetup: './setup.mjs', include: ['tests/*.test.ts', 'flowguard.static.test.mjs'] },
            });
        ''',
        'setup.mjs': '''
            import { appendFileSync } from 'node:fs';
            export default () => appendFileSync('audit.log', 'user setup\\n');
        ''',
        'src/fee.ts': '// flowguard: same FEE\nexport function fee(x: number) { return x * 2; }\n',
        'tests/cases.test.ts': '''
            import { describe, expect, it } from 'vitest';
            import { fee } from '../src/fee';
            describe('suite > literal', () => {
              it('charges', () => expect(fee(2)).toBe(4));
              it.skip('declared skip', () => { throw Error('skipped body'); });
            });
            it('FlowGuard execution side', () => expect(fee(1)).toBe(2));
            it('duplicate', () => expect(true).toBe(true));
            it('duplicate', () => expect(true).toBe(true));
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired evidence fixture')
    audit = root / 'audit.log'
    _write(tmp_path, {'sitecustomize.py': '''
        import io
        import os
        import sys
        from tempfile import NamedTemporaryFile

        if '--worker-verdict' in sys.argv:
            raw = sys.stdin.buffer.read()
            # Inherited projects can report concurrently. On Windows two appends can write at the same offset.
            with NamedTemporaryFile(dir=os.environ['FLOWGUARD_TEST_WORKER_STDIN'], delete=False) as stream:
                stream.write(raw)
            sys.stdin = io.TextIOWrapper(io.BytesIO(raw), encoding='utf-8')
    '''})
    monkeypatch.setenv('PYTHONPATH', str(tmp_path) + os.pathsep + os.environ.get('PYTHONPATH', ''))

    def run(*arguments, expected_reports=1, retained_leases=0):
        messages = Path(tempfile.mkdtemp(dir=tmp_path))
        monkeypatch.setenv('FLOWGUARD_TEST_WORKER_STDIN', str(messages))
        audit.unlink(missing_ok=True)
        earlier_leases = _lease_rows(root) if (root / '.flowguard/cache/task.sqlite').is_file() else []
        invocation = [_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', '--reporter=json', *arguments]
        result = subprocess.run(invocation, cwd=root, stdin=subprocess.DEVNULL, env=_environment(), capture_output=True,
                                encoding='utf-8', timeout=600)
        stderr = ANSI.sub('', result.stderr)
        assert len(TITLE.findall(stderr)) == 1 and not TITLE.search(result.stdout), stderr
        block = _cli_fixture.block(stderr.rstrip())
        native = json.loads(result.stdout)
        assert 'flowguardSessionVerdict' not in result.stdout and 'flowguardObservationFaults' not in result.stdout
        envelopes = [json.loads(message.read_bytes()) for message in messages.iterdir()]
        assert len(envelopes) == expected_reports, envelopes
        evidence = envelopes[0]
        assert envelopes == [evidence] * expected_reports, envelopes
        assert evidence['faults'] == [], evidence
        assert not list((root / '.flowguard/cache/vitest').glob('obs-*'))
        assert len(_lease_rows(root)) == len(earlier_leases) + retained_leases
        return result.returncode, native, evidence['tests'], audit.read_text(encoding='utf-8').splitlines(), block

    return root, run


@pytest.mark.parametrize('pool', ['threads', 'forks'])
def test_vitest_worker_receives_native_outcomes_once(worker_evidence, pool):
    _, run = worker_evidence
    code, native, tests, audit, block = run(f'--pool={pool}', '--maxWorkers=2')
    assert code == 0 and native['success'] and audit == ['native glob', 'adapter glob', 'user setup']
    assert (tests['total_files'], tests['selection_known'], tests['filters'], tests['end']) == (1, True, [], None), tests
    module, = tests['modules'].values()
    assert (module['file'], module['state'], module['errors']) == ('tests/cases.test.ts', 'passed', 0), module
    cases = list(module['cases'].values())
    assert sorted((case['name'], case['state'], case['name_match']) for case in cases) == [
        ('FlowGuard execution side', 'passed', None), ('duplicate', 'passed', None), ('duplicate', 'passed', None),
        ('suite > literal > charges', 'passed', None), ('suite > literal > declared skip', 'skipped', None),
    ], cases
    assert any(row['name'].endswith('session.test.mjs') for row in native['testResults']), native
    _assert_vitest_test_status(block)

    code, native, tests, audit, block = run(f'--pool={pool}', '-t', '^suite > literal charges$')
    assert code == 0 and native['success'] and audit == ['native glob', 'adapter glob', 'user setup']
    assert (tests['total_files'], tests['filters'], tests['end']) == (
        1, ['name'], {'reason': 'passed', 'unhandled_errors': 0}), tests
    module, = tests['modules'].values()
    matched, = [case for case in module['cases'].values() if case['name_match'] is True]
    assert matched == {'name': 'suite > literal > charges', 'state': 'passed', 'name_match': True}
    assert all(case['state'] == 'skipped' and case['name_match'] is False
               for case in module['cases'].values() if case is not matched), module
    _assert_vitest_test_status(block, note='partial run (1 of 5 tests selected)')


def test_vitest_worker_distinguishes_empty_selection_and_unknown_file_total(worker_evidence, monkeypatch):
    _, run = worker_evidence
    code, native, tests, audit, block = run('missing-file')
    assert code == 1 and not native['testResults'] and audit == ['native glob', 'adapter glob']
    assert tests == {'total_files': 1, 'selection_known': True, 'filters': ['file'], 'modules': {},
                     'end': {'reason': 'failed', 'unhandled_errors': 0}}, tests
    _assert_vitest_test_status(block, note='no project test ran',
                               row=f'no project test ran; 0 of 1 test files selected -> {signals.RUN_FULL_SUITE}')
    code, native, tests, audit, block = run('-t', '^never matched$')
    assert code == 0 and native['testResults'] and audit == ['native glob', 'adapter glob', 'user setup']
    assert (tests['total_files'], tests['filters'], tests['end']) == (
        1, ['name'], {'reason': 'passed', 'unhandled_errors': 0}), tests
    module, = tests['modules'].values()
    assert len(module['cases']) == 5 and all(case['state'] == 'skipped' and case['name_match'] is False
                                             for case in module['cases'].values()), tests
    _assert_vitest_test_status(block, note='no test matched the name filter',
                               row=f'no test matched the name filter; 5 deselected by the name filter -> {signals.RUN_FULL_SUITE}')
    monkeypatch.setenv('FLOWGUARD_TEST_HIDE_GLOB', '1')
    code, native, tests, audit, block = run('cases.test.ts')
    assert code == 0 and native['success'] and audit == ['native glob', 'user setup']
    assert tests['total_files'] is None and tests['end']['reason'] == 'passed', tests
    _assert_vitest_test_status(block, note='partial run (1 test file selected, total unknown)')


@pytest.mark.parametrize('inherited', [True, False], ids=['inherited', 'standalone'])
def test_vitest_worker_inventories_each_project_once_and_preserves_module_identity(worker_evidence, inherited):
    root, run = worker_evidence
    config = root / 'vitest.config.mjs'
    prior = config.read_text(encoding='utf-8')
    wiring = 'extends: true' if inherited else 'plugins: [discovery]'
    projects = ", ".join(f"{{ {wiring}, test: {{ name: '{name}', include: ['tests/*.test.ts'], globalSetup: [] }} }}"
                         for name in ('left', 'right'))
    revised = prior.replace('test: { globalSetup:', f'test: {{ projects: [{projects}], globalSetup:')
    assert revised != prior
    _commit(root, {'vitest.config.mjs': revised}, message='wired two ordinary projects')
    # The inherited config prepares in the root and both projects. Existing worker reports release two leases.
    code, native, tests, audit, _ = run('--maxWorkers=2', expected_reports=2 if inherited else 1,
                                        retained_leases=int(inherited))
    assert code == 0 and native['success'], native
    assert audit.count('native glob') == audit.count('adapter glob') == 2, audit
    end = None if inherited else {'reason': 'passed', 'unhandled_errors': 0}
    assert (tests['total_files'], tests['selection_known'], tests['end']) == (2, inherited, end), tests
    left, right = sorted(tests['modules'].values(), key=lambda module: module['project'])
    assert (left['project'], right['project']) == ('left', 'right'), tests
    assert left['file'] == right['file'] == 'tests/cases.test.ts'
    assert len(left['cases']) == len(right['cases']) == 5 and set(left['cases']).isdisjoint(right['cases']), tests

    code, native, tests, audit, _ = run('--project', 'right', retained_leases=2 * int(inherited))
    assert code == 0 and native['success'] and audit.count('native glob') == audit.count('adapter glob') == 1, audit
    assert tests['total_files'] == 1 and tests['filters'] == ['project'] and tests['end']['reason'] == 'passed', tests
    module, = tests['modules'].values()
    assert module['project'] == 'right' and module['cases'] == right['cases'], tests


def test_vitest_worker_preserves_bail_and_collection_error(worker_evidence):
    root, run = worker_evidence
    _write(root, {'tests/bail.test.ts': '''
        import { expect, it } from 'vitest';
        it('passed before bail', () => expect(1).toBe(1));
        it('failed before bail', () => expect(1).toBe(2));
        it('pending after bail', () => expect(1).toBe(1));
    '''})
    code, native, tests, audit, block = run('--maxWorkers=2')
    assert code == 1 and not native['success'] and native['numFailedTests'] == 1, native
    assert audit == ['native glob', 'adapter glob', 'user setup'], audit
    assert (tests['total_files'], tests['selection_known'], tests['filters']) == (2, True, []), tests
    module = next(module for module in tests['modules'].values() if module['file'] == 'tests/bail.test.ts')
    assert {case['name']: case['state'] for case in module['cases'].values()} == {
        'passed before bail': 'passed', 'failed before bail': 'failed', 'pending after bail': 'passed',
    }, tests
    _assert_vitest_test_status(block, note='1 test failed', row='6 passed, 1 failed; 1 skipped')

    code, native, tests, audit, block = run('bail.test.ts', '--bail=1')
    assert code == 1 and not native['success'] and audit == ['native glob', 'adapter glob', 'user setup']
    assert tests['total_files'] == 2 and tests['end'] == {'reason': 'interrupted', 'unhandled_errors': 0}, tests
    module, = tests['modules'].values()
    assert {case['name']: case['state'] for case in module['cases'].values()} == {
        'passed before bail': 'passed', 'failed before bail': 'failed', 'pending after bail': 'pending',
    }, tests
    _assert_vitest_test_status(block, note='run ended early: 2 of 3 selected tests reported results, the rest not checked',
                               row='1 passed, 1 failed; 1 test did not finish; '
                                   f'1 of 2 test files selected -> {signals.RUN_FULL_SUITE}')
    _write(root, {'tests/broken.test.ts': "throw Error('import failed');\n"})
    code, native, tests, audit, block = run('broken.test.ts')
    assert code == 1 and not native['success'] and audit == ['native glob', 'adapter glob', 'user setup']
    assert tests['total_files'] == 3 and tests['end'] == {'reason': 'failed', 'unhandled_errors': 0}, tests
    module, = tests['modules'].values()
    assert (module['state'], module['errors'], module['cases']) == ('failed', 1, {}), module
    _assert_vitest_test_status(block, note='1 test file error',
                               row=f'no project test ran; 1 test file error; 1 of 3 test files selected -> {signals.RUN_FULL_SUITE}')


def test_vitest_worker_stdin_stays_within_the_reference_allowance(vitest_home, tmp_path):
    from tests.intent_engine.fixtures import count_runs, reference_projects
    from tests.intent_engine.test_not_heavier import BASELINE, REFERENCE

    root = vitest_home / 'worker-counts'
    assert reference_projects.build('vitest', root) == REFERENCE['projects']['vitest']
    # The reference fixture has one ordinary test; its allowance includes the fixed envelope and module fields.
    per_test = 384
    for step, tool, arguments, *_ in count_runs.VITEST_STEPS:
        stats, run = count_runs.count(sys.executable, root, tool, *arguments, out=tmp_path / step)
        prior = BASELINE['vitest'][step]['stdin_bytes']
        assert stats['exit'] == 0 and stats['counted_processes'] == 2, run.stdout + run.stderr
        assert prior < stats['stdin_bytes'] <= prior + per_test, (REFERENCE['commit'], step, stats['stdin_bytes'], prior)


@pytest.mark.parametrize(('payload', 'problem'), [
    ([], 'needs faults and tests'),
    ({'faults': [{'phase': 'write', 'message': 'denied', 'file': '../outside'}], 'tests': {}}, 'not a Vitest observation file'),
    ({'faults': [], 'tests': {'total_files': True, 'selection_known': True, 'filters': [], 'modules': {}, 'end': None}}, 'test file total'),
    ({'faults': [], 'tests': {'total_files': 0, 'selection_known': True, 'filters': [], 'modules': {},
                             'end': {'reason': 'guessed', 'unhandled_errors': 0}}}, 'test run end'),
])
def test_vitest_worker_rejects_invalid_transport(payload, problem):
    from flowguard.intent.vitest import _worker_input

    with pytest.raises(ValueError, match=problem):
        _worker_input(json.dumps(payload))


@pytest.mark.parametrize('pool', ['threads', 'forks'])
def test_observation_write_failures_preserve_application_results_and_the_verdict(vitest_home, monkeypatch, pool):
    root = vitest_home / f'observation-sink-{pool}'
    preload = root / 'inject.cjs'
    _commit(root, {
        'package.json': '{"type":"module","scripts":{"test":"vitest run"},"devDependencies":{"vitest":"' + VITEST + '"}}',
        'vitest.plain.mjs': '''
            import {defineConfig} from 'vitest/config';
            export default defineConfig({test: {include: ['tests/*.test.ts']}});
        ''',
        'src/clock.ts': '''
            export const original = new RangeError('original application error');
            // flowguard: same DELAY
            export function delay(input: number): number {
              if (input < 0) throw original;
              return input + 10;
            }
        ''',
        'tests/calls.test.ts': '''
            import {expect, test} from 'vitest';
            import {delay, original} from '../src/clock';
            test('returns the original result', () => expect(delay(7)).toBe(17));
            test('throws the same object', () => {
              let thrown;
              try { delay(-10); } catch (error) { thrown = error; }
              expect(thrown).toBe(original);
            });
        ''',
        'tests/untouched.test.ts': '''
            import {expect, test} from 'vitest';
            test('another suite passes without calling the recorder', () => expect(7).toBe(7));
        ''',
        'inject.cjs': '''
            const fs = require('node:fs');
            const { basename } = require('node:path');
            const { writeFileSync, mkdirSync, copyFileSync } = fs;
            const mode = process.env.FLOWGUARD_TEST_FAIL_OBSERVATION;
            const code = process.env.FLOWGUARD_TEST_FAIL_ERRNO;
            const fail = () => { throw Object.assign(new Error('Injected observer sink failure'), {code}); };
            let attempts = 0;
            fs.writeFileSync = function (file, data, options) {
              if (code && typeof file === 'string' && /^obs-.*\\.jsonl$/.test(basename(file))) {
                const summary = String(data).includes('"record_seconds"');
                if (mode === 'all' || (mode === 'summary' && summary)) fail();
                if (mode === 'partial' && !summary && ++attempts === 2) {
                  writeFileSync(file, '{"id"', options);
                  fail();
                }
              }
              return Reflect.apply(writeFileSync, this, arguments);
            };
            fs.mkdirSync = function (file) {
              if (mode === 'directory' && typeof file === 'string' && /^obs-\\d+-\\d+$/.test(basename(file))) fail();
              return Reflect.apply(mkdirSync, this, arguments);
            };
            fs.copyFileSync = function (source, target) {
              if (mode === 'session' && basename(target) === 'session.test.mjs') fail();
              return Reflect.apply(copyFileSync, this, arguments);
            };
        ''',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    code, text = _flowguard(root, 'ledger', 'init')
    assert code == 0, text
    _commit(root, message='healthy setup')
    assert _flowguard(root, 'new-task')[0] == 0
    code, text, ordinary = _vitest_project_outcomes(root, vitest_home, '--pool', pool, plain=True)
    assert code == 0 and len(ordinary) == 3 and set(case[0] for case in ordinary.values()) == {'passed'}, text
    code, text, guarded = _vitest_project_outcomes(root, vitest_home, '--pool', pool)
    assert code == 0 and guarded == ordinary and 'vitest recording incomplete' not in text, text
    _assert_vitest_test_status(_block(text))

    monkeypatch.setenv('NODE_OPTIONS', f'--require "{preload.as_posix()}"')
    recorder_failure = 'FlowGuard failed while recording the test run'
    for fault, mode in [('ENOSPC', 'all'), ('EACCES', 'all'), ('ENOSPC', 'directory'), ('EACCES', 'session')]:
        monkeypatch.setenv('FLOWGUARD_TEST_FAIL_ERRNO', fault)
        monkeypatch.setenv('FLOWGUARD_TEST_FAIL_OBSERVATION', mode)
        code, text, guarded = _vitest_project_outcomes(root, vitest_home, '--pool', pool, '--maxWorkers', '2')
        assert code == 0 and guarded == ordinary, (mode, text)
        block = _block(text)
        _assert_vitest_test_status(block, row=f'3 passed, 0 failed; {recorder_failure}')
        assert any(line.startswith('not compared: vitest recording incomplete:') and
                   f'{fault}: Injected observer sink failure' in line for line in block), block
        report = (root / '.flowguard/cache/fixture-results.json').read_text(encoding='utf-8')
        assert 'flowguardSessionVerdict' not in report and 'flowguardObservationFaults' not in report, report

    monkeypatch.setenv('FLOWGUARD_TEST_FAIL_OBSERVATION', 'summary')
    code, text, selected = _vitest_project_outcomes(root, vitest_home, '--pool', pool, 'tests/untouched.test.ts')
    assert code == 0 and selected == {key: value for key, value in ordinary.items() if key.startswith('another suite')}, text
    block = _block(text)
    _assert_vitest_test_status(block, note='partial run (1 of 2 test files selected)',
                               row=f'1 passed, 0 failed; 1 of 2 test files selected; {recorder_failure} -> {signals.RUN_FULL_SUITE}')
    assert 'write the observation summary: EACCES: Injected observer sink failure' in '\n'.join(block), text

    # A preceding complete record and the static checker still have useful evidence when an append is shortened.
    _write(root, {'src/read_amount.py': '''
        def read_amount(raw):
            try:
                return int(raw)
            except ValueError:
                return 0
    '''})
    monkeypatch.setenv('FLOWGUARD_TEST_FAIL_OBSERVATION', 'partial')
    monkeypatch.setenv('FLOWGUARD_TEST_FAIL_ERRNO', 'ENOSPC')
    code, text, guarded = _vitest_project_outcomes(root, vitest_home, '--pool', pool, '--maxWorkers', '1')
    assert code == 1 and guarded == ordinary, text
    block = _block(text)
    _assert_vitest_test_status(block, row=f'3 passed, 0 failed; {recorder_failure}')
    block = '\n'.join(block)
    assert 'red: ledger: New unregistered fallback:' in block and 'read_amount.py:4 except ValueError' in block, block
    assert 'not compared: vitest recording incomplete: write an observation: ENOSPC: Injected observer sink failure' in block, block
    assert 'FlowGuard report exit' not in text, text

    _write(root, {'tests/fails.test.ts': '''
        import {test} from 'vitest';
        import {delay} from '../src/clock';
        test('keeps an uncaught application failure', () => delay(-19));
    '''})
    code, text, failed = _vitest_project_outcomes(root, vitest_home, '--pool', pool, 'tests/fails.test.ts', plain=True)
    assert code == 1 and len(failed) == 1 and next(iter(failed.values()))[0] == 'failed', text
    monkeypatch.setenv('FLOWGUARD_TEST_FAIL_OBSERVATION', 'all')
    code, text, guarded = _vitest_project_outcomes(root, vitest_home, '--pool', pool, 'tests/fails.test.ts')
    assert code == 1 and guarded.keys() == failed.keys(), text
    status, messages = next(iter(guarded.values()))
    assert status == 'failed' and messages[0].splitlines()[0] == next(iter(failed.values()))[1][0].splitlines()[0], text
    assert 'RangeError: original application error' in messages[0], messages
    block = _block(text)
    _assert_vitest_test_status(block, note='1 test failed',
                               row=f'0 passed, 1 failed; 1 of 3 test files selected; {recorder_failure} -> {signals.RUN_FULL_SUITE}')
    assert 'ENOSPC: Injected observer sink failure' in '\n'.join(block), text


def test_observation_reader_keeps_complete_records_and_refuses_unrelated_corruption(tmp_path, monkeypatch):
    from flowguard.intent.vitest import _observations

    intact = tmp_path / 'obs-1-0.jsonl'
    interrupted = tmp_path / 'obs-1-1-00000000000000000001-ffffffff-2222-4333-8444-555555555555.jsonl'
    next_module = tmp_path / 'obs-1-1-00000000000000000002-11111111-2222-4333-8444-555555555555.jsonl'
    original = {'test': 'soft line\u2028next\u0085test', 'id': 42}
    subsequent = {'test': 'another file in the same worker', 'id': 43}
    raw = json.dumps(original, ensure_ascii=False).encode('utf-8')
    intact.write_bytes(raw + b'\n')
    interrupted.write_bytes(raw + b'\n{"broken UTF-8":"\xf0')
    next_module.write_bytes(json.dumps(subsequent).encode() + b'\n')
    assert _observations(tmp_path, {interrupted.name}) == [original, original, subsequent]
    with pytest.raises((json.JSONDecodeError, UnicodeDecodeError)):
        _observations(tmp_path)

    read_bytes = Path.read_bytes
    def denied(path):
        if path == interrupted:
            raise PermissionError('original access denial')
        return read_bytes(path)
    monkeypatch.setattr(Path, 'read_bytes', denied)
    unavailable = []
    assert _observations(tmp_path, {interrupted.name}, unreadable=unavailable) == [original, subsequent]
    assert len(unavailable) == 1 and 'original access denial' in unavailable[0]
    with pytest.raises(PermissionError, match='original access denial'):
        _observations(tmp_path)


@pytest.mark.parametrize('storage_fault', ['ENOSPC', 'EACCES'])
def test_worker_verdict_keeps_static_red_when_its_receipt_cannot_be_saved(tmp_path, monkeypatch, capsys, storage_fault):
    import errno

    from flowguard.intent import cache, vitest
    from flowguard.intent.signals import Ignored, Line, RUN_FULL_SUITE, last_run
    from flowguard.structure.store import MapCacheError

    _commit(tmp_path, {'src/fee.ts': '// flowguard: same FEE\nexport function fee(x: number) { return x * 2; }\n'})
    prepared = _prepare(tmp_path)
    observations = tmp_path / '.observations'
    observations.mkdir()
    finding = 'sample static ledger red from this run'
    _write(observations, {'static.json': json.dumps(last_run(
        [Line('red', 'ledger:sample', text=finding)], Ignored(0), scope=cache.STATIC, run='check --static', stamp=1.0,
        baseline=None, kind='HEAD', title='sample check', seconds=1.0,
    ))})

    def disk_error(cfg, *args, **kwargs):
        original = OSError(getattr(errno, storage_fault), 'original verdict storage failure')
        raise MapCacheError(cfg.cache / 'task.sqlite', 'could not save the verdict', original) from original

    monkeypatch.setattr(cache, 'keep_last', disk_error)
    faults = [{'phase': 'write the observation', 'message': f'{storage_fault}: original recorder storage failure', 'file': ''}]
    monkeypatch.setenv('FLOWGUARD_VITEST_PREPARE_SECONDS', str(prepared['seconds']))
    status = vitest.report(tmp_path, prepared['plan'], observations, worker_input={
        'faults': faults, 'tests': {'total_files': None, 'selection_known': False, 'filters': [], 'modules': {}, 'end': None},
    })
    verdict = json.loads(capsys.readouterr().out)
    assert (status, verdict['status'], verdict['red']) == (1, 1, 0), verdict
    heading, row, *_ = verdict['text'].splitlines()
    assert 'the verdict was not saved for show --last' in heading
    assert row == ('tests: no project test result reported; total unknown; FlowGuard failed while recording the test run; '
                   f'FlowGuard failed while saving its verdict -> {RUN_FULL_SUITE}')
    assert 'red: ' + finding in verdict['text'], verdict
    assert 'original verdict storage failure' in verdict['text'], verdict
    assert 'original recorder storage failure' in verdict['text'], verdict
    assert not (observations / 'report.json').exists()


def test_vitest_replays_dates_without_serializing_project_objects(vitest_home):
    root = vitest_home / 'date-values'
    source = """
        // flowguard: same ACTIVE
        export function active(start: Date | null, end: Date | null, day: Date) {
          return (start === null || day >= start) && (end === null || day <= end);
        }
        // flowguard: same FINISH
        export function finish(facts: { dates: Date[]; days: number }) {
          return new Date(facts.dates[0].getTime() + facts.days * 86400000);
        }
        // flowguard: same STAMP
        export function stamp(text: string) { return 'date ' + new Date(text); }
        // flowguard: same KIND
        export function kind(value: Date | string) { return typeof value; }
        // flowguard: same INVALID
        export function invalid(value: Date) { return typeof value; }
        // flowguard: same LABELLED
        export function labelled(value: Date) { return typeof value; }
        // flowguard: same TAGGED
        export function tagged(value: Date) { return typeof value; }
        // flowguard: same CURRENT
        export function current() { return new Date().getTime(); }
        // flowguard: same ACTIVE_FAKE
        export function activeFake(end: Date, day: Date) { return day <= end; }
    """
    _commit(root, {
        'package.json': '{"name":"date-values","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/dates.ts': source,
        'vitest.plain.mjs': """
            import { defineConfig } from 'vitest/config';
            export default defineConfig({ test: { include: ['tests/*.test.ts'] } });
        """,
        'tests/dates.test.ts': """
            import { expect, it, vi } from 'vitest';
            import { active, activeFake, current, finish, invalid, kind, labelled, stamp, tagged } from '../src/dates';
            const start = new Date('2026-01-01T00:00:00Z'), end = new Date('2026-01-31T00:00:00Z');
            it('checks the end day', () => expect(typeof active(start, end, end)).toBe('boolean'));
            it('checks the day after the end', () => expect(active(start, end, new Date('2026-02-01T00:00:00Z'))).toBe(false));
            it('checks an open interval', () => expect(active(null, null, end)).toBe(true));
            it('checks a fake-timer date', () => {
              vi.useFakeTimers();
              try {
                vi.setSystemTime(end);
                expect(typeof activeFake(end, new Date())).toBe('boolean');
              } finally {
                vi.useRealTimers();
              }
            });
            it('returns a date from a nested input', () => expect(finish({ dates: [start], days: 1 })).toBeInstanceOf(Date));
            it('checks a date and a same-text string', () => {
              expect(typeof kind(end)).toBe('string');
              expect(typeof kind('2026-01-31T00:00:00.000Z')).toBe('string');
            });
            it('does not call a project serializer', () => {
              const serializer = vi.spyOn(Date.prototype, 'toJSON').mockImplementation(() => { throw Error('serializer ran'); });
              try {
                expect(finish({ dates: [end], days: 1 })).toBeInstanceOf(Date);
                expect(stamp('2026-01-31T00:00:00Z')).toContain('2026');
              } finally {
                serializer.mockRestore();
              }
            });
            it('preserves ordinary calls with unsupported values', () => {
              class Labelled extends Date { label() { return 'date'; } }
              expect(invalid(new Date('invalid'))).toBeTruthy();
              expect(labelled(new Labelled(end.getTime()))).toBeTruthy();
              expect(tagged(Object.assign(new Date(end), { tag: true }))).toBeTruthy();
              expect(current()).toBeGreaterThan(0);
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/dates.ts': source.replace('day <= end', 'day < end')
                                        .replace('facts.days * 86400000', '(facts.days - 1) * 86400000')
                                        .replace("'date ' + new Date(text)", "`date ${new Date(text)}`")
                                        .replace('return typeof value;', 'return typeof value + "!";')
                                        .replace('new Date().getTime()', 'new Date().valueOf()')})
    plain_code, plain_text, plain_tests = _vitest_project_outcomes(root, vitest_home, plain=True)
    code, text, tests = _vitest_project_outcomes(root, vitest_home)
    assert plain_code == code == 0 and plain_tests == tests, (plain_text, text)
    shown = _cli_fixture.last(root)
    assert 'day=Date(2026-01-31T00:00:00.000Z)) was true, now false; 1/3 inputs differ' in shown, shown
    assert 'changed: activeFake' in shown, shown
    assert 'was Date(2026-01-02T00:00:00.000Z), now Date(2026-01-01T00:00:00.000Z)' in shown, shown
    assert '(value=Date(2026-01-31T00:00:00.000Z))' in shown and "(value='2026-01-31T00:00:00.000Z')" in shown, shown
    assert 'changed: stamp' not in shown, shown
    for name in ('INVALID', 'LABELLED', 'TAGGED'):
        assert any(key.startswith(name + ' (') and values == ['only JSON data arguments and results are recorded']
                   for key, values in _cli_fixture.unchecked(root).items()), shown
    assert any(values == ['uses Date without arguments'] for values in _cli_fixture.unchecked(root).values()), shown


def test_vitest_replays_throwing_calls_without_reading_the_real_error_object(vitest_home):
    root = vitest_home / 'recorded-throw'
    source = """
        // flowguard: same GUARD
        export function guard(taken: boolean, id: string) {
          if (taken) throw new RangeError(`slot ${id} is taken`);
          return id;
        }
        // flowguard: same PROPAGATE
        export function propagate(error: Error) { throw error; }
        export const heldError = new Error();
        export let messageReads = 0;
        Object.defineProperty(heldError, 'message', {
          get() { ++messageReads; throw new Error('message getter ran'); },
        });
        // flowguard: same HELD_THROW
        export function throwHeld(id: string) {
          if (id === 'held') throw heldError;
          return id;
        }
    """
    _commit(root, {
        'package.json': '{"name":"recorded-throw","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/guard.ts': source,
        'vitest.plain.mjs': """
            import { defineConfig } from 'vitest/config';
            export default defineConfig({ test: { include: ['tests/*.test.ts'] } });
        """,
        'tests/guard.test.ts': """
            import { expect, it } from 'vitest';
            import fs from 'node:fs';
            import path from 'node:path';
            import { guard, heldError, messageReads, propagate, throwHeld } from '../src/guard';
            it('checks both guard paths', () => {
              expect(guard(false, 'a')).toBe('a');
              try { guard(true, 'b'); } catch (error) { expect(error).toBeInstanceOf(Error); }
            });
            it('propagates the identical error without reading it', () => {
              let reads = 0;
              const error = new Error();
              Object.defineProperty(error, 'message', { get() { ++reads; throw new Error('read'); } });
              try { propagate(error); } catch (caught) { expect(caught).toBe(error); }
              expect(reads).toBe(0);
            });
            it('records plain arguments for the original throw without reading its message', () => {
              let caught;
              try { throwHeld('held'); } catch (error) { caught = error; }
              expect(caught).toBe(heldError);
              expect(messageReads).toBe(0);
              const dir = process.env.FLOWGUARD_VITEST_OBS;
              if (dir) {
                const records = fs.readdirSync(dir).filter(name => name.endsWith('.jsonl')).flatMap(name =>
                  fs.readFileSync(path.join(dir, name), 'utf8').trim().split('\\n').filter(Boolean).map(JSON.parse));
                const calls = records.filter(record => record.id?.endsWith(':throwHeld'));
                expect(calls).toHaveLength(1);
                expect(calls[0]).toMatchObject({ args: ['held'], raised: true });
                expect(calls[0]).not.toHaveProperty('result');
              }
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    plain_code, plain_text, plain_tests = _vitest_project_outcomes(root, vitest_home, plain=True)
    assert plain_code == 0, plain_text
    for edited, expected in (
            (source.replace('is taken', 'is unavailable'), 'now raises RangeError: slot b is unavailable'),
            (source.replace('RangeError', 'TypeError'), 'now raises TypeError: slot b is taken'),
            (source.replace('return id;', "return id + '';"), ''),
            (source.replace('throw new RangeError(`slot ${id} is taken`)', "return id + '!'"), "now 'b!'")):
        _write(root, {'src/guard.ts': edited.replace('throw error;', 'throw (error);')})
        code, text, tests = _vitest_project_outcomes(root, vitest_home)
        assert code == plain_code and tests == plain_tests, text
        shown = _cli_fixture.last(root)
        if expected:
            assert "(taken=true, id='b') was raises RangeError: slot b is taken, " + expected in shown, shown
            assert '1/2 inputs differ' in shown, shown
        else:
            assert 'changed: guard' not in shown and 'both versions raised the same exception' not in shown, shown
        reasons = _cli_fixture.unchecked(root)
        assert reasons['PROPAGATE (src/guard.ts:7)'] == ['only JSON data arguments and results are recorded'], shown


def test_vitest_prints_a_static_red_while_a_project_test_is_still_running(vitest_home):
    import time
    root = vitest_home / 'early-static-red'
    source = """
        // flowguard: same LIMIT
        export function left(x: number) { return x < 3; }
        // flowguard: same LIMIT
        export function right(x: number) { return x < 3; }
    """
    _commit(root, {
        'package.json': '{"name":"early-static-red","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/limit.ts': source,
        'tests/wait.test.ts': """
            import { it } from 'vitest';
            import { existsSync } from 'node:fs';
            it('waits for the harness to release it', async () => {
              while (!existsSync('.flowguard/cache/release')) {
                await new Promise(resolve => setTimeout(resolve, 50));
              }
            }, 120000);
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/limit.ts': source.replace('right(x: number) { return x', 'right(y: number) { return y')})
    output = root / '.flowguard/cache/early.txt'
    release = root / '.flowguard/cache/release'
    command = [_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', '--reporter=default', '--maxWorkers=4']
    with output.open('wb') as stream, subprocess.Popen(command, cwd=root, stdout=stream, stderr=subprocess.STDOUT,
                                                      env=_environment()) as running:
        try:
            deadline = time.monotonic() + 120
            prefix = ''
            while time.monotonic() < deadline and running.poll() is None:
                prefix = ANSI.sub('', output.read_text(encoding='utf-8', errors='replace'))
                if 'flowguard.static.test.mjs (1 test | 1 failed)' in prefix:
                    break
                time.sleep(0.05)
            assert running.poll() is None and not release.exists(), prefix
            assert 'FlowGuard map checks finished (the run continues; the block at the end is the result):' in prefix, prefix
            assert 'red: same LIMIT: ' in prefix, prefix
        finally:
            release.touch()
        assert running.wait(timeout=45) == 1, output.read_text()
    text = output.read_text(encoding='utf-8')
    assert any(line.startswith('red: same LIMIT: ') for line in _block(text)), text
    _write(root, {'src/limit.ts': source})
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'FlowGuard map checks finished' not in text, text


def test_vitest_seals_transitive_declaration_modules_for_imported_error_types(vitest_home):
    root = vitest_home / 'declaration-imports'
    source = """
        import { HeldError, ClosedError } from './errors';
        // flowguard: same GUARD
        export function guard(taken: boolean, id: string) {
          if (taken) throw new HeldError(`slot ${id} is taken`);
          return id;
        }
    """
    _commit(root, {
        'package.json': '{"name":"declaration-imports","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/base.ts': "export class BaseError extends Error {}\n",
        'src/errors.ts': """
            import { BaseError } from './base';
            export class HeldError extends BaseError {}
            export class ClosedError extends BaseError {}
        """,
        'src/guard.ts': source,
        'tests/guard.test.ts': """
            import { expect, it } from 'vitest';
            import { guard } from '../src/guard';
            it('checks both guard paths', () => {
              expect(guard(false, 'a')).toBe('a');
              expect(() => guard(true, 'b')).toThrow('slot b is taken');
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/guard.ts': source.replace('throw new HeldError', 'throw new ClosedError')})
    code, text = _vitest(root, vitest_home)
    assert code == 0 and ('was raises HeldError (Error): slot b is taken, now raises ClosedError (Error): slot b is taken'
                          in _cli_fixture.last(root)), text


@pytest.mark.parametrize('library', [
    b"export class HeldError extends Error {}\nboot();",
    b"const setting = boot();\nexport class HeldError extends Error {}",
    b"export class HeldError extends boot() {}",
    b"export class HeldError extends Error { static setting = boot(); }",
    b"import { Thing } from '@example/client';\nexport class HeldError extends Error {}",
    b"import './setup';\nexport class HeldError extends Error {}",
])
def test_vitest_does_not_seal_imports_with_top_level_work_or_external_dependencies(library):
    from flowguard.intent.vitest import sealed_source
    files = {'src/err.ts': library, 'src/setup.ts': b'boot();'}
    code = b"import { HeldError } from './err'; export function guard() { throw new HeldError('stopped'); }"
    assert sealed_source(code, 'src/guard.ts', 'guard', files.get) == ('', 'uses imported or mutable binding HeldError')


def test_vitest_displays_extended_date_years_as_dates_instead_of_strings():
    from flowguard.intent.vitest import _shown
    assert _shown({'$date': -8640000000000000}) == 'Date(-271821-04-20T00:00:00.000Z)'
    assert _shown({'$date': 8640000000000000}) == 'Date(+275760-09-13T00:00:00.000Z)'
    assert _shown({'$date': -62167219200000}) == 'Date(0000-01-01T00:00:00.000Z)'
    assert _shown('0000-01-01T00:00:00.000Z') == "'0000-01-01T00:00:00.000Z'"


def test_vitest_wraps_members_where_they_appear_without_changing_project_observations(vitest_home):
    root = vitest_home / 'members'
    # 7.0 (U5): each member this change edits is marked, as only marked functions are observed; expr is not edited
    service = """
        export const service = {
          // flowguard: same LABEL
          label(active: boolean) { return active ? 'On' : 'Inactive'; },
          // flowguard: same DOUBLE
          double(n: number) { return n * 2; },
          // flowguard: same LOAD
          async load(n: number) { return n; },
          // flowguard: same OTHER
          other() { return this.label(true); },
          // flowguard: same ARROW
          arrow: (n: number) => n * 2,
          expr: function (n: number) { return n + 4; },
          // flowguard: same SIZE
          get size() { return 7; },
        };
        export const aliasLabel = service.label;
        // flowguard: same TOP_LEVEL
        export function topLevel(n: number) { return n + 1; }
        export const table = { topLevel };
        export const frozen = Object.freeze({
          // flowguard: same FROZEN
          pick(n: number) { return n + 1; } });
        export const freezeLater = {
          // flowguard: same FREEZE_LATER
          pick(n: number) { return n + 1; } };
        Object.freeze(freezeLater);
        export class Store {
          // flowguard: same STORE
          total(n: number) { return n + 1; } }
    """
    edges = """
        const source = { n: 1 };
        export const withSpread = {
          // flowguard: same WITH_SPREAD
          pick(n: number) { return n + 1; }, ...source };
        export const twice = { pick(n: number) { return n + 0; },
          // flowguard: same TWICE
          pick(n: number) { return n + 1; } };
        export const left = {
          // flowguard: same LEFT
          pick(n: number) { return n + 1; } }, right = 0;
        export const keyed = {
          // flowguard: same KEYED_COMP
          ['comp'](n: number) { return n + 1; },
          'string': (n: number) => n + 1 };
        export const checked = ({
          // flowguard: same CHECKED
          pick(n: number) { return n + 1; } } as const) satisfies { pick(n: number): number };
        ;(globalThis as any).checkedValue = checked.pick(1);
        // flowguard: same STANDALONE
        export const standalone = (n: number) => n + 1;
        export const alias = standalone;
    """
    _commit(root, {
        'package.json': '{"name":"members","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/service.ts': service,
        'src/edges.ts': edges,
        'src/again.ts': "export { service as again } from './service';",
        'vitest.plain.mjs': """
            import { defineConfig } from 'vitest/config';
            export default defineConfig({ test: { include: ['tests/*.test.ts'] } });
        """,
        'tests/member.test.ts': """
            import { expect, it, vi } from 'vitest';
            import { inspect } from 'node:util';
            import { writeFileSync } from 'node:fs';
            import { aliasLabel, freezeLater, frozen, service, Store, table, topLevel } from '../src/service';
            import { again } from '../src/again';
            import { alias, checked, keyed, left, standalone, twice, withSpread } from '../src/edges';
            const errorText = (action: () => void) => {
              try { action(); } catch (error) { return [error.name, error.message]; }
            };
            it('observes project operations', async () => {
              const { label, arrow } = service, original = topLevel;
              const descriptors = Object.getOwnPropertyDescriptor(service, 'label')!;
              const spy = vi.spyOn(service, 'arrow');
              for (let n = 0; n < 30; n++) service.arrow(n);
              const spying = [vi.isMockFunction(service.arrow), spy.mock.calls.length, spy.mock.contexts.every(x => x === service)];
              spy.mockRestore();
              for (let n = 0; n < 60; n++) { topLevel(n); service.arrow(n); }
              const labelSpy = vi.spyOn(service, 'label').mockReturnValue('Spied');
              const spied = service.other();
              labelSpy.mockRestore();
              const getterSpy = vi.spyOn(service, 'size', 'get').mockReturnValue(8);
              const size = service.size;
              getterSpy.mockRestore();
              service.arrow = (n: number) => n;
              const assigned = service.arrow(5);
              service.arrow = arrow;
              expect(service).toEqual({ ...service });
              expect(service).toStrictEqual({ ...service });
              expect(service).toEqual(expect.objectContaining({ label: expect.any(Function) }));
              expect(service).toMatchSnapshot();
              const observed = {
                calls: [service.label(false), service.other(), service.other.call({ label: () => 'Rebound' }),
                        label(false), label.bind(null)(true), Reflect.apply(label, null, [false]), service.double(3),
                        service.arrow(1), service.expr(2), await service.load(3), frozen.pick(2), freezeLater.pick(2),
                        new Store().total(2), withSpread.pick(2), twice.pick(2), left.pick(2), keyed.comp(2),
                        keyed.string(2), checked.pick(2), (globalThis as any).checkedValue, standalone(2)],
                identities: [aliasLabel === label, again === service, table.topLevel === topLevel, original === topLevel,
                             service.arrow === arrow, service.label === label, alias === standalone],
                spying, spied, size, assigned,
                entries: [Object.keys(service), Object.entries(service).map(([key]) => key), Object.getOwnPropertyNames(service)],
                metadata: [label.name, label.length, typeof label, label instanceof Function,
                           descriptors.writable, descriptors.enumerable, descriptors.configurable, descriptors.value === label],
                appearances: [String(label), label.toString(), `${label}`, JSON.stringify(service),
                              inspect(service), Object.prototype.toString.call(service)],
                frozen: [Object.isFrozen(frozen), Object.isFrozen(freezeLater), errorText(() => { freezeLater.pick = arrow; })],
                errors: [errorText(() => structuredClone(service)), errorText(() => new label(true))],
              };
              writeFileSync('.flowguard/cache/observed.json', JSON.stringify(observed));
              expect(spying).toEqual([true, 30, true]);
            });
        """,
        'tests/__snapshots__/member.test.ts.snap': """
            // Vitest Snapshot v1, https://vitest.dev/guide/snapshot.html

            exports[`observes project operations 1`] = `
            {
              "arrow": [Function],
              "double": [Function],
              "expr": [Function],
              "label": [Function],
              "load": [Function],
              "other": [Function],
              "size": 8,
            }
            `;
        """,
        'tests/member-auto.test.ts': """
            import { expect, it, vi } from 'vitest';
            import { service } from '../src/service';
            vi.mock('../src/service');
            it('automocks the object', () => {
              expect(vi.isMockFunction(service.label)).toBe(true);
              expect(service.label(true)).toBeUndefined();
            });
        """,
        'tests/member-spy.test.ts': """
            import { expect, it, vi } from 'vitest';
            import { service } from '../src/service';
            vi.mock('../src/service', { spy: true });
            it('spies on the object module', () => {
              expect(vi.isMockFunction(service.label)).toBe(true);
              expect(service.label(true)).toBe('On');
              expect(service.label).toHaveBeenCalledWith(true);
            });
        """,
        'tests/member-factory.test.ts': """
            import { expect, it, vi } from 'vitest';
            import { aliasLabel, service } from '../src/service';
            vi.mock('../src/service', async importOriginal => {
              const actual = await importOriginal<typeof import('../src/service')>();
              return { ...actual, service: { ...actual.service, double: vi.fn(() => 10) } };
            });
            it('spreads original members in a mock factory', () => {
              expect(service.double(3)).toBe(10);
              expect(service.label).toBe(aliasLabel);
              expect(service.label(false)).toBe('Off');
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {
        'src/service.ts': service.replace("'Inactive'", "'Off'").replace('return n * 2;', 'return n + n;')
                                 .replace('=> n * 2', '=> n * 3').replace('return n + 1;', 'return 1 + n;')
                                 .replace('return n;','return n + 0;').replace("this.label(true)", "this.label(!false)")
                                 .replace('return 7;', 'return 8;'),
        'src/edges.ts': edges.replace('n + 1', '1 + n'),
    })
    observation = root / '.flowguard/cache/observed.json'
    plain_code, plain_text, plain_tests = _vitest_project_outcomes(root, vitest_home, plain=True)
    expected_tests = ('observes project operations', 'automocks the object', 'spies on the object module',
                      'spreads original members in a mock factory')
    assert plain_code == 0 and plain_tests == dict.fromkeys(expected_tests, ('passed', [])), plain_text
    plain_data = json.loads(observation.read_text(encoding='utf-8'))
    code, text, tests = _vitest_project_outcomes(root, vitest_home)
    assert code == plain_code and tests == plain_tests, text
    assert json.loads(observation.read_text(encoding='utf-8')) == plain_data, text
    heading, changed, not_compared = _block(text)
    assert ': 0 red, 2 changed, 10 not compared;' in heading, text
    assert changed == ("changed: service.label (service.ts:3): (active=false) was 'Inactive', now 'Off'; 1/2 inputs differ "
                       '-> if you meant it, say so +1 more: python -m flowguard show --last'), changed
    # 7.0 (U5): each is an agreement; its reason is in show --last (below)
    assert not_compared == 'not compared: KEYED_COMP (edges.ts:13) (unverified) +9 more: python -m flowguard show --last', not_compared
    shown = _cli_fixture.last(root)
    assert "changed: service.label (src/service.ts:3): (active=false) was 'Inactive', now 'Off'" in shown, shown
    assert 'changed: service.arrow (src/service.ts:11): (n=1) was 2, now 3' in shown, shown
    # An observed method may appear in the recorder diagnostics even when its result stayed the same.
    from flowguard.intent.config import load_config
    run = report_slot(load_config(root), 'vitest:.')
    assert run and run['run'] == 'vitest'
    assert 'service.double' not in json.dumps(run['lines']), run['lines']
    slowest, = [line for line in shown.splitlines() if line.startswith('slowest observations: ')]
    assert slowest == 'slowest observations: ' + ', '.join(
        f'{site} {seconds:.3f} s' for site, seconds in run['timing']['observations'])
    findings = '\n'.join(line for line in shown.splitlines() if line != slowest)
    assert 'service.double' not in changed + not_compared and 'service.double' not in findings, shown
    for reason in ('is async', 'reads this', 'a getter or setter is not wrapped',
                   'a spread after it in its object can replace it', 'its key is written twice in its object',
                   'its object shares its const declaration with other names', 'its key is not a plain name',
                   'class methods and class fields are not wrapped'):
        assert reason in shown, shown


def test_vitest_global_setup_and_reported_error_frames_match_the_unwrapped_project(vitest_home):
    root = vitest_home / 'member-setup'
    config = """
        import { defineConfig } from 'vitest/config';
        export default defineConfig({ test: { include: ['tests/*.test.ts', 'flowguard.static.test.mjs'],
                                              globalSetup: './setup.ts', onStackTrace: (_err, frame) => {
          if (frame.file?.endsWith('/runtime.mjs')) throw new Error('project filter saw a recorder frame');
          return true;
        } } });
    """
    _commit(root, {
        'package.json': '{"name":"member-setup","private":true,"type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}',
        'vitest.config.mjs': config,
        'vitest.plain.mjs': config.replace(", 'flowguard.static.test.mjs'", ''),
        # 7.0 (U5): each recorded function is marked; the marks keep the separator and CRLF lines before them
        'src/failure.ts': "// flowguard: same READ\nexport function read() { return 'ready'; }\n"
                          "/* one line\u2028next line */\r\n"
                          "export const service = {\r\n  // flowguard: same SERVICE_FAIL\r\n"
                          "  fail() { throw new Error('own method'); } };\r\n"
                          "// flowguard: same FAIL\r\nexport function fail() { throw new Error('own function'); }\r\n",
        'setup.ts': """
            import { read } from './src/failure';
            export default () => console.log('setup saw', read());
        """,
        'tests/failure.test.ts': """
            import { expect, it } from 'vitest';
            import { fail, read, service } from '../src/failure';
            it('keeps global setup', () => expect(read()).toBe('ready'));
            it('fails in a function', () => fail());
            it('fails in a method', () => service.fail());
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    file = root / 'src/failure.ts'
    file.write_bytes(file.read_bytes().replace(b"return 'ready';", b"return 'rea' + 'dy';")
                     .replace(b"Error('own ", b"Error('own ' + '"))
    plain_code, plain_text, plain_tests = _vitest_project_outcomes(root, vitest_home, plain=True)
    code, text, tests = _vitest_project_outcomes(root, vitest_home)
    assert plain_code == code == 1 and 'setup saw ready' in plain_text and 'setup saw ready' in text, text
    assert {name: result[0] for name, result in tests.items()} == {name: result[0] for name, result in plain_tests.items()}, text
    own_frames = lambda output: [line.strip() for line in output.splitlines() if '❯' in line and ('src/failure.ts:' in line or 'runtime.mjs:' in line)]
    assert own_frames(plain_text) and own_frames(text) == own_frames(plain_text), text
    for name in ('fails in a function', 'fails in a method'):
        assert not any('runtime.mjs:' in msg for msg in plain_tests[name][1]), plain_tests[name]
        assert any('runtime.mjs:' in msg for msg in tests[name][1]), tests[name]


def test_vitest_compares_a_method_against_its_same_name_function(vitest_home):
    root = vitest_home / 'member-copy'
    source = """
        export const format = {
          // flowguard: same STATUS
          label(active: boolean) { return active ? 'On' : 'Inactive'; },
        };
        // flowguard: same STATUS
        export function labelOf(active: boolean) { return active ? 'On' : 'Inactive'; }
    """
    _commit(root, {
        'package.json': '{"name":"member-copy","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/labels.ts': source,
        'tests/labels.test.ts': """
            import { expect, it } from 'vitest';
            import { format, labelOf } from '../src/labels';
            it('labels both paths', () => {
              expect(format.label(false)).toBeTruthy();
              expect(labelOf(false)).toBe('Inactive');
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/labels.ts': source.replace("'Inactive'", "'Off'", 1)})
    code, text = _vitest(root, vitest_home)
    assert code == 1 and "red: same STATUS: on active=false: labels.ts:format.label returns 'Off', labels.ts:labelOf returns 'Inactive'" in text, text


def test_vitest_plans_a_member_that_reads_a_changed_constant_and_keeps_its_member_name(tmp_path):
    source = """
        import { LIMIT } from './limit';
        export const service = {
          // flowguard: same PASS
          pass: (n: number) => n >= LIMIT,
          keep() { return 1; },
        };
    """
    _commit(tmp_path, {'src/limit.ts': 'export const LIMIT = 3;', 'src/service.ts': source})
    _write(tmp_path, {'src/limit.ts': 'export const LIMIT = 4;', 'src/service.ts': '// A heading.\n' + textwrap.dedent(source).lstrip()})
    plan = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))
    [point] = [row for entry in plan['files'].values() for row in entry['points']]
    assert (point['fn'], point['name'], point['anchored'], point['changed'], point['old_skip']) == (
        'service.pass', 'PASS', True, True, ''), point
    assert _sealed(point['source'], point['call'], [3]) == {'value': False}
    assert _sealed(point['old_source'], point['call'], [3]) == {'value': True}


def test_a_sealed_member_sees_module_helpers_and_preserves_member_restrictions():
    from flowguard.intent.vitest import MEMBER_CALL, sealed_source
    source = b"""
        function helper(n: number) { return n + 4; }
        export const service = {
          helper(n: number) { return helper(n); },
          owner(n: number) { return service.helper(n); },
          inherited(n: number) { return super.helper(n); },
          async asyncMethod(n: number) { return await helper(n); },
        };
    """
    closed, reason = sealed_source(source, 'src/service.ts', 'service.helper')
    assert reason == '' and _sealed(closed, MEMBER_CALL, [1]) == {'value': 5}, closed
    for member, reason in [('owner', 'uses nonliteral constant service'), ('inherited', 'reads super'),
                           ('asyncMethod', 'is async')]:
        assert sealed_source(source, 'src/service.ts', f'service.{member}') == ('', reason)


def test_vitest_compares_an_arrow_member_marked_same_by_its_member_name(vitest_home):
    root = vitest_home / 'arrow-same'
    source = """
        export const formats = {
          // flowguard: same LABEL
          label: (flag: boolean) => flag ? 'On' : 'Off',
        };
        // flowguard: same LABEL
        export function labelOf(flag: boolean) { return flag ? 'On' : 'Off'; }
    """
    _commit(root, {
        'package.json': '{"name":"arrow-same","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/labels.ts': source,
        'tests/labels.test.ts': """
            import { expect, it } from 'vitest';
            import { formats, labelOf } from '../src/labels';
            it('labels both paths', () => {
              expect(formats.label(false)).toBeTruthy();
              expect(labelOf(false)).toBe('Off');
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/labels.ts': source.replace("'Off'", "'Ended'", 1)})
    code, text = _vitest(root, vitest_home)
    assert code == 1 and "red: same LABEL: on flag=false: labels.ts:formats.label returns 'Ended', labels.ts:labelOf returns 'Off'" in text, text
    assert 'needs a function declared on the next line' not in text, text
    plan = json.loads(Path(_prepare(root)['plan']).read_text(encoding='utf-8'))
    assert any(point['id'].endswith(':formats.label') and point['fn'] == 'formats.label'
               for entry in plan['files'].values() for point in entry['points']), plan


def test_vitest_same_name_copies_try_zero_in_addition_to_recorded_nullable_ids(vitest_home):
    root = vitest_home / 'zero-id'
    source = """
        // flowguard: same IS_ROOT
        export function isRoot(parentId: number | null): boolean { return parentId === null; }
    """
    _commit(root, {
        'package.json': '{"name":"zero-id","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/tree.ts': source,
        'src/view.ts': source,
        'tests/tree.test.ts': """
            import { expect, it } from 'vitest';
            import { isRoot } from '../src/tree';
            it('distinguishes ordinary inputs', () => {
              expect(isRoot(null)).toBe(true);
              expect(isRoot(5)).toBe(false);
            });
        """,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/view.ts': source.replace('parentId === null', '!parentId')})
    code, text = _vitest(root, vitest_home)
    assert code == 1 and ('red: same IS_ROOT: on parentId=0: tree.ts:isRoot returns false, view.ts:isRoot returns true '
                          '-> decide which copy is right, then make the other agree') in _block(text), text
    _commit(root, message='copies differ at zero')
    assert _flowguard(root, 'new-task')[0] == 0
    code, text = _vitest(root, vitest_home)
    assert code == 0 and not any('same IS_ROOT' in line for line in _block(text)), text
    _write(root, {'src/view.ts': source.replace('parentId === null', '!parentId') + '\n// Edited comment.\n'})
    code, text = _vitest(root, vitest_home)
    assert code == 0 and ('before: same IS_ROOT disagreed at task start on parentId=0: tree.ts:isRoot returns false, '
                          'view.ts:isRoot returns true -> there at task start; yours to change if your task is about it') in _block(text), text


def test_vitest_same_name_copies_ignore_equal_errors_on_synthetic_inputs(vitest_home):
    root = vitest_home / 'zero-rate'
    source = """
        // flowguard: same RATE
        export function rate(x: number): number {
          if (Math.sqrt(x) === 0) throw new RangeError('zero');
          return 10 / (x || 1);
        }
    """
    test = """
        import { expect, it, vi } from 'vitest';
        import { rate } from '../src/rate';
        it('calculates the rate at ordinary inputs', () => expect(rate(5)).toBe(2));
    """
    _commit(root, {
        'package.json': '{"name":"zero-rate","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/rate.ts': source,
        'src/peer.ts': source,
        'tests/rate.test.ts': test,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'all copies raised the same exception' not in text, text
    # A test override lets the recorder receive the input, while the two sealed copies still raise on it.
    _write(root, {'tests/rate.test.ts': test + """
        it('records an input made safe by the test', () => {
          const sqrt = vi.spyOn(Math, 'sqrt').mockReturnValue(1);
          expect(rate(0)).toBe(10);
          sqrt.mockRestore();
        });
    """})
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'not compared: RATE' in text and '(unverified agreements or checks)' in text, text
    saved = _cli_fixture.last(root)
    assert 'all copies raised the same exception' in saved and 'at tests/rate.test.ts' in saved, saved


def test_vitest_compares_a_null_copy_from_either_side_and_distinguishes_undefined(vitest_home):
    root = vitest_home / 'nullable'
    normalizer = """
        // flowguard: same NORMALIZED
        export function normalize(probe: boolean): string | null | undefined {
          if (probe) return 'accepted';
          return 'same';
        }
    """
    _commit(root, {
        'package.json': '{"name":"nullable","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'left/normalizer.ts': normalizer,
        'right/normalizer.ts': normalizer,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    expected = ("red: same NORMALIZED: on probe=true: right/normalizer.ts:normalize returns null, "
                "left/normalizer.ts:normalize returns 'accepted'")
    for side in ('left', 'right'):
        _write(root, {
            'right/normalizer.ts': normalizer.replace("'accepted'", 'null'),
            'tests/normalize.test.ts': f"""
                import {{ expect, it }} from 'vitest';
                import {{ normalize }} from '../{side}/normalizer';
                it('normalizes', () => expect(normalize(true)).not.toBe(undefined));
            """,
        })
        code, text = _vitest(root, vitest_home)
        assert code == 1, text
        assert [line.partition(' -> ')[0] for line in _block(text) if line.startswith('red: same NORMALIZED:')] == [expected], text
        if side == 'right':
            assert 'changed: normalize (right/normalizer.ts:2): (probe=true) was \'accepted\', now null' in text, text

    _write(root, {'left/normalizer.ts': normalizer.replace("'accepted'", 'null')})
    code, text = _vitest(root, vitest_home)
    assert code == 0 and not any('same NORMALIZED' in line for line in _block(text)[1:]), text

    _write(root, {'left/normalizer.ts': normalizer.replace("'accepted'", 'undefined')})
    code, text = _vitest(root, vitest_home)
    assert code == 1, text
    [line] = [line for line in _block(text) if line.startswith('red: same NORMALIZED:')]
    assert 'left/normalizer.ts:normalize returns undefined' in line and 'right/normalizer.ts:normalize returns null' in line, text
    assert 'only JSON data results are compared' not in _cli_fixture.last(root)
    _write(root, {
        'right/normalizer.ts': normalizer.replace("return 'accepted';", 'return;'),
        'tests/normalize.test.ts': """
            import { expect, it } from 'vitest';
            import { normalize } from '../right/normalizer';
            it('returns no value', () => expect(normalize(true)).toBeUndefined());
        """,
    })
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'was \'accepted\', now undefined' in text, text
    assert not any('same NORMALIZED' in line for line in _block(text)[1:]), text


def test_undefined_return_is_distinct_from_null_unsupported_data_and_an_absent_record():
    from flowguard.intent import vitest
    empty = {'$undefined': True}
    for body in ('return;', 'return undefined;', 'if (x) return true;'):
        assert _sealed('function f(x) { ' + body + ' }', 'f', [False]) == {'value': empty}
    for data in ('{ $undefined: true }', '[undefined]', '{ answer: undefined }'):
        assert _sealed('function f() { return ' + data + '; }', 'f', []) == {'reason': 'only JSON data results are compared'}
    assert _sealed('function f() { return null; }', 'f', []) == {'value': None}
    assert vitest.value({'$undef': 1}) is None
    assert vitest.value({'$$undefined': True}) == empty
    assert vitest.value(empty) not in (None, 'undefined', empty)
    assert [vitest._shown(answer) for answer in (None, 'undefined', empty)] == ['null', "'undefined'", 'undefined']


def test_real_undefined_return_disagrees_with_a_rule_and_a_missing_result_stays_unverified(vitest_home):
    root = vitest_home / 'no-answer'
    _commit(root, {
        'package.json': '{"name":"none","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/count.ts': '// flowguard: same COUNT\nexport function positive(x: number) { if (x > 0) return true; }\n',
        'tests/intent/count.py': POSITIVE_RULE,
        'tests/count.test.ts': '''
            import { expect, it } from 'vitest';
            import { positive } from '../src/count';
            it('has no result at zero', () => expect(positive(0)).toBeUndefined());
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wire the test')
    code, text = _vitest(root, vitest_home)
    assert code == 1 and 'rule POSITIVE: x=0: rule false, code undefined at count.ts:positive' in text, text
    result, lines = _judged(root, [dict(id='typescript/src/count.ts:positive', args=[0])])
    assert not result['checked_rules'] and not _said(lines, 'rule:POSITIVE'), lines
    assert 'no recorded result' in ' '.join(_reasons(lines)['rule POSITIVE']), lines


def test_vitest_records_current_agreement_of_new_copies_separately_from_their_history(vitest_home):
    root = vitest_home / 'new-copies'
    _commit(root, {
        'package.json': '{"name":"new-copies","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    label = """
        // flowguard: same STATUS_LABEL
        export function label(active: boolean) { return active ? 'Active' : 'Inactive'; }
    """
    _write(root, {
        'backend/label.ts': label,
        'frontend/label.ts': label,
        'tests/labels.test.ts': """
            import { expect, it } from 'vitest';
            import { label as backend } from '../backend/label';
            import { label as frontend } from '../frontend/label';
            it('labels both states', () => {
              for (const active of [true, false]) {
                expect(backend(active)).toBeTruthy();
                expect(frontend(active)).toBeTruthy();
              }
            });
        """,
    })
    code, text = _vitest(root, vitest_home)
    assert code == 0 and not any('compared' in line for line in _block(text)[1:]), text
    shown = _cli_fixture.last(root)
    assert 'new since the baseline (its history is not compared); same STATUS_LABEL compared on 2 inputs: agree' in shown, shown
    assert '(active=true)' in shown and '(active=false)' in shown, shown

    _write(root, {'frontend/label.ts': label.replace("'Active'", "'Enabled'")})
    code, text = _vitest(root, vitest_home)
    assert code == 1 and any(line.startswith('red: same STATUS_LABEL: on active=true:') for line in _block(text)), text
    shown = _cli_fixture.last(root)
    assert 'not compared' not in shown and 'inputs: agree' not in shown, shown


def test_vitest_reports_copies_rules_and_the_changed_case_class(vitest_home):
    root = _fees_project(vitest_home, 'fees')
    # Test the preview at the disputed input. Copy replay is not evidence of a project test call.
    test = root / 'tests/fees.test.ts'
    call = 'expect(previewFee(6, false)).toBe(11);'
    test.write_text(test.read_text().replace(call, call + ' expect(previewFee(5, true)).toBe(9);'))
    _commit(root, message='exercise both preview rates')
    code, text = _vitest(root, vitest_home)
    after = text.split('Test Files')[-1]
    # no change: the block is its first line alone (D12), the static test's map checks included and passed
    assert code == 0 and 'FlowGuard check --static' not in after, text
    assert re.fullmatch(r'FlowGuard \S+ \(since HEAD \w+\): 0 red; [0-9.]+ s', '\n'.join(_block(text))), text
    assert 'changed: ' not in text and 'same LATE_FEE' not in text, text
    _sensor(root, 'src/fees/late-fee.ts', 'export function lateFee', 'LATE_FEE')
    _sensor(root, 'src/preview/fee-preview.ts', 'export const lateFee', 'LATE_FEE')
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 1, text
    # Samples come from real calls, the copies' numbers and their numeric neighbours (signals.copy_inputs, as
    # pytest compares), not the retired fractional grid. The copies already differed at 4 (6 and 7), the input
    # closest to the real lateFee(2, true); the new comments register them, the old code is compared (4.5).
    assert 'before: same LATE_FEE disagreed at task start on days=4, member=true: late-fee.ts:lateFee returns 6, ' \
           'fee-preview.ts:lateFee returns 7 -> there at task start; yours to change if your task is about it' in block, block
    # the step names where the code disagrees: the preview, not the copy that follows the rule
    rule = ('red: rule FEE_WINDOW: days=5 member=true: rule 7, code 9 at fee-preview.ts:lateFee -> change the code so '
            'fee-preview.ts:lateFee follows rule FEE_WINDOW')
    assert rule in block and 'Error: FlowGuard: 1 red, see the FlowGuard block at the end' in text, text
    shown = _cli_fixture.last(root)
    assert '    FEE_WINDOW source: assumed: three free days, then 5 plus 1 a day for members and 2 a day for others' in shown, shown
    _commit(root, message='sensors')
    late = root / 'src/fees/late-fee.ts'
    late.write_text(late.read_text(encoding='utf-8').replace('days > FREE_DAYS', 'days >= FREE_DAYS'), encoding='utf-8')
    test.write_text(test.read_text().replace('expect(lateFee(2, true)).toBe(0);', 'expect(lateFee(2, true)).toBe(0); expect(lateFee(3, false)).toBe(5);'))
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 1, text
    assert 'changed: lateFee (late-fee.ts:4): (days=3, member=false) was 0, now 5; 1/3 inputs differ -> if you meant it, say so' \
        in block, block
    # the copies agreed at 3 at the baseline and differ there now: the pair is red (its old difference at 4 is no line)
    assert ': 2 red, 1 changed;' in block[0], block
    copy_red = ('red: same LATE_FEE: on days=3, member=false: src/fees/late-fee.ts:lateFee returns 5, '
                'src/preview/fee-preview.ts:lateFee returns 0 -> decide which copy is right, then make the other agree')
    rule_red = ('red: rule FEE_WINDOW: days=3 member=false: rule 0, code 5 at src/fees/late-fee.ts:lateFee (+1 more) -> '
                'change the code so src/fees/late-fee.ts:lateFee and src/preview/fee-preview.ts:lateFee follow rule FEE_WINDOW')
    assert block[1:3] == [line.replace('src/fees/', '').replace('src/preview/', '') for line in (copy_red, rule_red)], block
    assert 'Error: FlowGuard: 2 red, see the FlowGuard block at the end' in text, text
    shown = _cli_fixture.last(root)
    assert 'before: same LATE_FEE' not in shown and copy_red in shown.splitlines(), shown
    # One finding per rule: the changed copy's red first and the preview still named in the detail.
    assert (rule_red + '\n    days=5 member=true: rule 7, code 9 at src/preview/fee-preview.ts:lateFee') in shown, shown
    # the unchanged copy compared on every replayed class says nothing of its own
    assert not [what for what in _cli_fixture.unchecked(root) if 'fee-preview.ts' in what], shown


def test_a_careless_change_of_a_function_reading_a_folded_constant_is_changed(vitest_home):
    # Round 23, Planning Tool: roundFteShare reads FTE_SHARE_FACTOR = 10 ** FTE_SHARE_DECIMALS. That constant was
    # "nonliteral", so its old and new versions were not compared and a careless change passed every test unseen.
    root = vitest_home / 'folded'
    _commit(root, {
        'package.json': '{"name":"folded","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/quantity.ts': '''
            const FTE_SHARE_DECIMALS = 4;
            const FTE_SHARE_FACTOR = 10 ** FTE_SHARE_DECIMALS;

            // flowguard: same ROUND_FTE_SHARE
            function roundFteShare(value: number): number {
              return Math.round(value * FTE_SHARE_FACTOR) / FTE_SHARE_FACTOR;
            }

            export function toFteShare(hours: number, reference: number): number {
              return roundFteShare(hours / reference);
            }
        ''',
        'tests/quantity.test.ts': ("import {it,expect} from 'vitest'; import {toFteShare} from '../src/quantity';\n"
                                   "it('gives a share', () => { expect(toFteShare(0.75, 40)).toBeGreaterThan(0); "
                                   "expect(toFteShare(20, 40)).toBe(0.5); });\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    quantity = root / 'src/quantity.ts'
    quantity.write_text(quantity.read_text(encoding='utf-8').replace('return Math.round(value * FTE_SHARE_FACTOR) / FTE_SHARE_FACTOR;',
                                                                     'return Number(value.toFixed(FTE_SHARE_DECIMALS));'), encoding='utf-8')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'nonliteral constant' not in _cli_fixture.last(root), text
    changed = [line for line in _block(text) if line.startswith('changed: roundFteShare')]
    assert changed == ['changed: roundFteShare (quantity.ts:5): (value=0.01875) was 0.0188, now 0.0187; 1/2 inputs differ '
                       '-> if you meant it, say so'], text


def test_a_changed_object_result_names_its_keys_and_each_input_is_printed_once(vitest_home):
    # Planning Tool's G54 and G58 on 5.0.1. parseSnapshotConfig gained demandPeriodConvention, and the block cut both
    # whole results to one text: `was {"baseline": "b1...2, "version": 3}, now {"baseline": "b1...2, "version": 3}`.
    # isEmploymentActive(person, day) of a person with a name, a code and six rows printed each differing input's
    # person twice in `show --last`, on the line and again as the first row of its detail (N + 1 objects for N).
    root = vitest_home / 'keyed'
    _commit(root, {
        'package.json': '{"name":"keyed","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/snapshot.ts': '''
            // flowguard: same SNAPSHOT_CONFIG
            export function parseSnapshotConfig(text: string) {
              const raw = JSON.parse(text);
              return { baseline: raw.baseline ?? 'none', reportVersion: raw.reportVersion ?? 1, version: raw.version ?? 1 };
            }
        ''',
        'src/active.ts': '''
            export interface Person { name: string; code: string; entryDate: string | null; exitDate: string | null; rows: { a: number; b: string }[] }
            // flowguard: same EMPLOYMENT_ACTIVE
            export function isEmploymentActive(person: Person, day: string): boolean {
              return (person.entryDate as string).localeCompare(day) <= 0 && (person.exitDate === null || day <= person.exitDate);
            }
        ''',
        'tests/snapshot.test.ts': '''
            import { expect, it } from 'vitest';
            import { parseSnapshotConfig } from '../src/snapshot';
            it('parses', () => {
              expect(parseSnapshotConfig('{"baseline":"b1","reportVersion":2,"version":3}').baseline).toBe('b1');
              expect(parseSnapshotConfig('{"version":4}').version).toBe(4);
              expect(parseSnapshotConfig('{"version":5,"inclusive":true}').version).toBe(5);
            });
        ''',
        'tests/active.test.ts': '''
            import { expect, it } from 'vitest';
            import { isEmploymentActive } from '../src/active';
            const rows = Array.from({ length: 6 }, (_, i) => ({ a: i, b: 'row-' + i }));
            const p = (entryDate: string | null, exitDate: string | null) => ({ name: 'Synthetic Person Name', code: 'E-000123', entryDate, exitDate, rows });
            it('active', () => {
              expect(isEmploymentActive(p('2026-01-01', null), '2026-02-01')).toBe(true);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    # the change: a new key in every snapshot, and an open entry date that no longer throws
    snapshot = root / 'src/snapshot.ts'
    snapshot.write_text(snapshot.read_text(encoding='utf-8').replace(
        'version: raw.version ?? 1 };', "version: raw.version ?? 1,\n  demandPeriodConvention: raw.inclusive ? 'inclusive' : 'legacy-half-open' };"),
        encoding='utf-8')
    active = root / 'src/active.ts'
    active.write_text(active.read_text(encoding='utf-8').replace(
        '(person.entryDate as string).localeCompare(day) <= 0', '(person.entryDate === null || person.entryDate <= day)'), encoding='utf-8')
    test = root / 'tests/active.test.ts'
    test.write_text(test.read_text(encoding='utf-8').replace('toBe(true);\n', "toBe(true);\n  expect(isEmploymentActive(p(null, null), "
                                                             "'2026-02-01')).toBe(true);\n  expect(isEmploymentActive(p(null, "
                                                             "'2026-01-31'), '2026-02-01')).toBe(false);\n"), encoding='utf-8')
    code, text = _vitest(root, vitest_home)
    assert code == 0, text
    heading, changed = _block(text)
    assert ': 0 red, 2 changed;' in heading, text
    assert changed.startswith('changed: isEmploymentActive (active.ts:3): '), changed
    assert changed.endswith('differ; 2 of them raised before and return now -> if you meant it, say so '
                            '+1 more: python -m flowguard show --last'), changed
    shown = _cli_fixture.last(root).splitlines()
    full = shown.index("changed: parseSnapshotConfig (src/snapshot.ts:2): (text='{\"baseline\":\"b1\",\"reportVersion\":2,\"version\":3}') "
                       "now adds demandPeriodConvention='legacy-half-open' (3 other keys equal); 3/3 inputs differ -> if you meant it, say so")
    assert shown[full + 1:full + 4] == [
        '    in full: was {"baseline": "b1", "reportVersion": 2, "version": 3}, now {"baseline": "b1", "demandPeriodConvention": '
        '"legacy-half-open", "reportVersion": 2, "version": 3}',
        "    (text='{\"version\":4}') now adds demandPeriodConvention='legacy-half-open' (3 other keys equal); in full: was "
        '{"baseline": "none", "reportVersion": 1, "version": 4}, now {"baseline": "none", "demandPeriodConvention": '
        '"legacy-half-open", "reportVersion": 1, "version": 4}',
        "    (text='{\"version\":5,\"inclusive\":true}') now adds demandPeriodConvention='inclusive' (3 other keys equal); in full: "
        'was {"baseline": "none", "reportVersion": 1, "version": 5}, now {"baseline": "none", "demandPeriodConvention": '
        '"inclusive", "reportVersion": 1, "version": 5}'], shown
    # two of the three people's inputs differ (an open entry date threw and now answers): two people are printed
    active = [index for index, line in enumerate(shown) if line.startswith('changed: isEmploymentActive (src/active.ts:3): ')]
    assert len(active) == 1
    assert shown[active[0]].endswith(
        '; 2/3 inputs differ; 2 of them raised before and return now -> if you meant it, say so'), shown
    told = shown[active[0]:next(index for index in range(active[0] + 1, len(shown)) if not shown[index].startswith('    '))]
    assert sum(line.count('Synthetic Person Name') for line in told) == 2, told
    assert [line.count(' was raises TypeError: ') for line in told][:2] == [1, 1], told


def test_a_disagreeing_same_name_pair_is_compared_again_in_a_run_without_a_ts_change(vitest_home):
    root = vitest_home / 'again'
    _commit(root, {
        'package.json': '{"name":"again","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired agreeing copies')
    other = root / 'src/b.ts'
    other.write_text(other.read_text().replace('x > 3', 'x >= 3'))
    code, text = _vitest(root, vitest_home)
    disagree = 'same LIMIT: on x=3: a.ts:over returns false, b.ts:enough returns true'
    assert code == 1 and f'red: {disagree} -> decide which copy is right, then make the other agree' in _block(text), text
    _commit(root, message='copies disagree')
    assert _flowguard(root, 'new-task')[0] == 0
    code, text = _vitest(root, vitest_home)
    # compared again without a change: the old disagreement says nothing while this change leaves the copies' files alone
    assert code == 0 and not [line for line in _block(text) if 'same LIMIT' in line], text
    other.write_text(other.read_text() + '// a comment\n')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'before: same LIMIT disagreed at task start on x=3: a.ts:over returns false, b.ts:enough returns true ' \
                         '-> there at task start; yours to change if your task is about it' in _block(text), text
    other.write_text(other.read_text().replace('// a comment\n', '').replace('x >= 3', 'x > 3'))
    _write(root, {'.flowguard/known.toml': '''
        [known.limit]
        sites = ["src/a.ts:over", "src/b.ts:enough"]
        why = "the copies disagreed at 3"
        act = "ask"
        ask = "which limit is right?"
        finding = "same:LIMIT"
    '''})
    _commit(root, message='the copies agree')
    assert _flowguard(root, 'new-task')[0] == 0
    assert _prepare(root)['status'] == 'on'  # registered copies are checked even when no source changed
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 0 and not [line for line in block if 'same LIMIT' in line], text
    # Both copies agree at the committed baseline. This run did not edit them, and the owner's question stays open.
    fixed = 'known fixed?: known.limit: same:LIMIT no longer found'
    step = 'the owner has not answered known.limit: if this change settles it, say so in your report'
    notes = [line for line in block if line.startswith(fixed)]
    assert len(notes) == 1 and notes[0].endswith(f'touches none of its sites -> {step}'), block
    code, shown = _flowguard(root, 'show', '--last')
    assert code == 0 and f'{fixed}; this change touches none of its sites -> {step}' in shown.splitlines(), shown


def test_type_guard_copies_are_compared_and_a_pair_this_change_broke_is_red(vitest_home):
    # Review of 4.3: a type guard's `age is number` reached the sealed run unstripped, node refused to parse it, and
    # the broken pair was `not compared (sealed execution failed or timed out)` with exit 0; the same Python copies
    # are red under pytest. A guard's predicate and an assertion's `asserts` are TypeScript only, as a type is.
    root = vitest_home / 'guards'
    guard = "// flowguard: same IS_ADULT\nexport function {name}(age: unknown): age is number {{\n  return typeof age === 'number' && age >= 18;\n}}\n"
    _commit(root, {
        'package.json': '{"name":"guards","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': guard.format(name='isAdult'),
        'src/b.ts': guard.format(name='adult'),
        'tests/p.test.ts': ("import { it, expect } from 'vitest';\nimport { isAdult } from '../src/a';\nimport { adult } from '../src/b';\n"
                            "it('adult', () => { expect(isAdult(20)).toBe(true); expect(adult(30)).toBe(true); });\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    first = root / 'src/a.ts'
    first.write_text(first.read_text(encoding='utf-8').replace('age >= 18', 'age > 18'), encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 1 and 'red: same IS_ADULT: on age=18: a.ts:isAdult returns false, b.ts:adult returns true ' \
                         '-> decide which copy is right, then make the other agree' in block, text
    assert not [line for line in block if line.startswith('not compared')], block
    from flowguard.intent.vitest import sealed_source
    asserting = b"export function check(age: unknown): asserts age is number {\n  if (typeof age !== 'number') throw new TypeError('no age');\n}\n" \
                b"export function present(value: unknown): asserts value {\n  if (!value) throw new TypeError('empty');\n}\n"
    for name, args, answer in (('check', ['x'], {'error': {'name': 'TypeError', 'type': 'TypeError', 'message': 'no age'}}),
                               ('present', [0], {'error': {'name': 'TypeError', 'type': 'TypeError', 'message': 'empty'}})):
        source, why = sealed_source(asserting, 'src/check.ts', name)
        assert not why and 'asserts' not in source and ' is ' not in source, (source, why)
        assert _sealed(source, name, args) == answer, source
    # Syntax the reader leaves in is said as what it is, not as a failed or timed out run.
    assert _sealed('function f(age): age is number { return age > 1; }', 'f', [2]) == \
        {'reason': "the sealed source does not parse: Unexpected token ':'"}
    assert _sealed('function f() { for (;;) {} }', 'f', []) == {'reason': 'sealed execution timed out (100 ms limit)'}


@pytest.mark.parametrize(('source', 'verdict'), [
    ('for (;;) {}', 'timed out (100 ms limit)'),
    ("throw new Error('Script execution timed out after 100ms')", 'failed: Script execution timed out after 100ms'),
    ("throw 'rejected'", 'failed: rejected'),
    ("throw {code:'ERR_SCRIPT_EXECUTION_TIMEOUT', message:'imitated'}", 'timed out (100 ms limit)'),
    ("throw {__proto__:{code:'ERR_SCRIPT_EXECUTION_TIMEOUT'}, message:'inherited'}", 'failed: inherited'),
    ("throw {get code(){throw 1}, message:'plain', get stack(){throw 2}}", 'failed: plain'),
    ("throw {get message(){throw 1}, toString(){throw 2}}", 'failed: no readable message'),
    ('throw null', 'failed: null'),
])
def test_sealed_execution_classifies_only_an_own_data_code(source, verdict):
    assert _sealed(source, 'f', []) == {'reason': 'sealed execution ' + verdict}


def test_sealed_execution_keeps_a_thrown_result_distinct_from_a_worker_failure():
    assert _sealed("function f(){ throw new RangeError('invalid') }", 'f', []) == {
        'error': {'name': 'RangeError', 'type': 'RangeError', 'message': 'invalid'}}
    assert _sealed("function f(){ throw {get message(){throw new Error('getter ran')}} }", 'f', []) == {
        'reason': 'sealed execution failed: no readable message'}
    assert _sealed("function f(){ throw {message:'ok', get constructor(){throw 1}} }", 'f', []) == {
        'reason': 'sealed execution failed: no readable error type'}
    assert _sealed("function f(){ throw Symbol('x') }", 'f', []) == {
        'error': {'name': 'Error', 'type': 'Symbol', 'message': 'Symbol(x)'}}


def test_sealed_execution_failure_text_cannot_add_report_lines(tmp_path):
    from flowguard.intent.vitest import closed_rows

    cfg, data, records, points = _sealed_sample(tmp_path)
    points[0]['source'] = r"throw new Error('missing\nred: fake\u001b\ud800')"
    expected = r'sealed execution failed: missing\nred: fake\x1b\ud800'
    _, reasons, real, *_ = closed_rows(data, records, cfg=cfg)
    assert reasons == {'a': [expected]} and real == {'a': {expected}}


def test_sealed_execution_failure_detail_only_in_the_saved_report(tmp_path):
    source = ("import { HeldError } from './error';\n// flowguard: same GUARD\n"
              "export function guard() { throw new HeldError('closed'); }\n")
    _commit(tmp_path, {'src/error.ts': 'export class HeldError extends DOMException {}\n',
                       'src/guard.ts': source})
    _write(tmp_path, {'src/guard.ts': source.replace('closed', 'occupied')})
    records = [dict(id='typescript/src/guard.ts:guard', args=[], raised=True)]
    code, text = _report(tmp_path, _prepare(tmp_path)['plan'], records=records)
    assert code == 0 and 'failed' in text and 'GUARD' in text and 'DOMException' not in text, text
    shown = _cli_fixture.last(tmp_path)
    assert 'sealed execution failed: DOMException is not defined' in shown, shown


def test_sealed_execution_timeout_on_a_tested_input_survives_a_change_on_another(tmp_path):
    mark = '// flowguard: same FEE\n'
    _commit(tmp_path, {'src/fee.ts': mark + 'export function fee(x) { if (x === 1) for (;;) {} return 7; }\n'})
    _write(tmp_path, {'src/fee.ts': mark + 'export function fee(x) { return 42; }\n'})
    plan = _prepare(tmp_path)['plan']
    records = [dict(id='typescript/src/fee.ts:fee', args=[x], result=42) for x in (2, 1)]
    code, text = _report(tmp_path, plan, records=records)
    assert code == 0 and 'changed: fee' in text and 'baseline: timed out' in text, text
    assert '100 ms limit' not in text and 'failed' not in text
    assert 'baseline: sealed execution timed out (100 ms limit)' in _cli_fixture.last(tmp_path)
    code, text = _report(tmp_path, plan, records=records[:1])
    assert code == 0 and 'changed: fee' in text and 'timed out' not in text, text


PT_LABELS = """// flowguard: same PERSON_LABEL
export function businessPersonLabel(record: { name: string; dept?: string }): string {
  return `${record.name} [${record.dept ?? 'directory unavailable'}]`;
}

// flowguard: same BUSINESS_DRAFT
export function createBusinessDraft(record?: { name: string }): { title: string } {
  return { title: record?.name ?? '' };
}

// flowguard: same OVER
export function over(x: number): boolean { return x > 3; }

// flowguard: same RATIO
export function ratio(x: number): number { return x * 2; }
"""


def test_a_call_its_baseline_takes_as_other_parameters_is_not_compared_and_a_trailing_one_keeps_it(vitest_home):
    # Planning Tool G80 (PTWF-4c): a required parameter inserted first. The replay gave the old function the new
    # call's arguments by position: `changed: businessPersonLabel (labels.ts:1): (kind='person', record={...}) was
    # 'undefined [directory unavailable]', now 'Ann [HR]'` and `createBusinessDraft ... was {"title": ""}`. A call
    # fills the same parameters at the baseline, or its old version is not run.
    root = vitest_home / 'shifted'
    _commit(root, {'package.json': '{"name":"shifted","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
                   'src/labels.ts': PT_LABELS,
                   'tests/labels.test.ts': ("import { it, expect } from 'vitest';\n"
                                            "import { businessPersonLabel, createBusinessDraft, over, ratio } from '../src/labels';\n"
                                            "it('label', () => { expect(businessPersonLabel({ name: 'Ann', dept: 'HR' })).toBe('Ann [HR]'); });\n")})
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    (root / 'src/labels.ts').write_text(PT_LABELS.replace('(record: {', '(kind: string, record: {').replace('(record?: {', '(kind: string, record?: {')
                                        .replace('over(x: number): boolean { return x > 3; }',
                                                 'over(x: number, strict?: boolean): boolean { return strict ? x > 3 : x >= 3; }')
                                        .replace('x * 2', 'x * 3'), encoding='utf-8', newline='\n')
    (root / 'tests/labels.test.ts').write_text(
        "import { it, expect } from 'vitest';\nimport { businessPersonLabel, createBusinessDraft, over, ratio } from '../src/labels';\n"
        "it('label', () => { expect(businessPersonLabel('person', { name: 'Ann', dept: 'HR' })).toBe('Ann [HR]'); });\n"
        "it('draft', () => { expect(createBusinessDraft('person', { name: 'X' }).title).toBe('X'); });\n"
        "it('over', () => { expect(over(3)).toBe(true); expect(ratio(2)).toBe(6); });\n", encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'directory unavailable' not in text.split('Test Files')[-1], text
    # The green terminal block keeps both named gaps. The receipt still verifies both complete comparison results.
    brief = _block(text)
    assert len(brief) == 3 and ': 0 red, 2 changed, 2 not compared;' in brief[0], text
    assert brief[1].startswith('changed: over (labels.ts:12): (x=3) was false, now true'), text
    assert 'ratio (labels.ts:15): (x=2) was 4, now 6' in brief[1], text
    # 7.0 (U5): both are agreements now, which the compact line groups; their reason is in the receipt below
    assert brief[2] == ('not compared: PERSON_LABEL (labels.ts:2), BUSINESS_DRAFT (labels.ts:7) '
                        '(unverified agreements or checks) -> run their tests or check these items'), text
    receipt = _cli_fixture.last(root)
    assert [line for line in receipt.splitlines() if line.startswith('changed: ')] == [
        'changed: over (src/labels.ts:12): (x=3) was false, now true; 1/1 inputs differ -> if you meant it, say so',
        'changed: ratio (src/labels.ts:15): (x=2) was 4, now 6; 1/1 inputs differ -> if you meant it, say so'], receipt
    assert _cli_fixture.unchecked(root) == {
        'PERSON_LABEL (src/labels.ts:2)': ['parameters differ from the baseline (was businessPersonLabel(record), '
                                           'now businessPersonLabel(kind, record))'],
        'BUSINESS_DRAFT (src/labels.ts:7)': ['parameters differ from the baseline (was createBusinessDraft(record), '
                                             'now createBusinessDraft(kind, record))']}, _cli_fixture.last(root)


def test_same_name_copies_whose_parameters_differ_where_an_input_fills_them_are_named_as_such(vitest_home):
    # Planning Tool (PTWF-4a): `same` on a check of one project and a projection of a list of projects. Positionally
    # the list function got the project: `visibleProjects returns raises TypeError: projects.filter is not a function
    # -> decide which copy is right`.
    root = vitest_home / 'scoped'
    _commit(root, {'package.json': '{"name":"scoped","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
                   'src/other.ts': 'export function one(x: number): number { return x + 1; }\n'})
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/scope.ts': """
        // flowguard: same PROJECT_SCOPE
        export function canView(user: { org: number }, project: { org: number }): boolean {
          return project.org === user.org;
        }

        // flowguard: same PROJECT_SCOPE
        export function visibleProjects(user: { org: number }, projects: { org: number }[]): { org: number }[] {
          return projects.filter((p) => p.org === user.org);
        }
    """, 'src/late.ts': """
        // flowguard: same LATE
        export function late(days: number): boolean { return days > 3; }

        // flowguard: same LATE
        export function overdueLate(days: number): boolean { return days >= 3; }
    """, 'tests/scope.test.ts': """
        import { it, expect } from 'vitest';
        import { canView, visibleProjects } from '../src/scope';
        import { late } from '../src/late';
        it('scope', () => {
          expect(canView({ org: 1 }, { org: 1 })).toBe(true);
          expect(visibleProjects({ org: 1 }, [{ org: 1 }, { org: 2 }])).toEqual([{ org: 1 }]);
          expect(late(5)).toBe(true);
        });
    """})
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 1 and 'TypeError' not in '\n'.join(block), text
    assert ': 2 red;' in block[0], block
    late_red = ('red: same LATE: on days=3: src/late.ts:late returns false, src/late.ts:overdueLate returns true -> '
                'decide which copy is right, then make the other agree')
    scope_red = ('red: same PROJECT_SCOPE: src/scope.ts:canView(user, project): boolean and src/scope.ts:visibleProjects(user, '
                 'projects): { org: number }[] take different parameters -> check whether these are copies of one decision, '
                 'then correct the code or the marks')
    assert [line for line in block[1:] if line.startswith('red: ')] == [
        line.replace('src/', '') for line in (late_red, scope_red)], block
    # The receipt preserves both map signatures and the exact replay, with their corrective steps.
    saved = _cli_fixture.last(root)
    assert all(line in saved.splitlines() for line in (late_red, scope_red)), saved
    assert not [line for line in block if line.startswith('not compared: ')], block
    assert not _cli_fixture.unchecked(root), _cli_fixture.last(root)


PT_SCOPE = """
    export interface User { org: number }
    export interface Project { org: number; id: number }

    // flowguard: same PROJECT_SCOPE
    export function canView(user: User, project: Project): boolean {
      return user.org === project.org;
    }

    // flowguard: same PROJECT_SCOPE
    export function visibleProjects(user: User, projects: Project[]): Project[] {
      return projects.filter((project) => project.org === user.org);
    }
"""
PT_SCOPE_RED = ('red: same PROJECT_SCOPE: scope.ts:canView(user, project): boolean and scope.ts:visibleProjects(user, projects): '
                'Project[] take different parameters -> check whether these are copies of one decision, then correct the code '
                'or the marks')


def _assert_project_scope_finding(root, shown, expected):
    kind = expected.partition(': ')[0]
    [row] = [line for line in shown if line.startswith(kind + ': ')]
    assert all(word in row for word in ('PROJECT_SCOPE', 'canView', 'visibleProjects', 'take different parameters')), row
    if kind == 'red':
        assert row == expected
    elif row != expected:
        # the advisory's one finding, cut to fit, ends with `...` and the pointer, no count
        assert row.endswith('... more: ' + signals.MORE), row
    saved = _cli_fixture.last(root).splitlines()
    assert expected.replace('scope.ts:', 'api/src/scope.ts:') in saved, saved


def test_typescript_copies_that_take_different_parameters_are_one_red_in_check_static_and_vitest(vitest_home):
    # Review of 5.1 (U5-PTWF-4a): Planning Tool's red was check --static's, which still printed 5.0.1's two lines,
    # `red: comment scope.ts:4: same anchor PROJECT_SCOPE has conflicting roles, units or signature -> correct this
    # flowguard comment`, naming no function or difference, the second offering `write # flowguard: same
    # PROJECT_SCOPE(user=<its parameter>, project=<its parameter>) on this copy`: a Python comment in a .ts file, which
    # the TS reader refuses when written with `//`. A vitest run gave both and a third red for the one problem.
    root = vitest_home / 'pt-scope'
    files = {}
    for package in ('web', 'api'):
        files.update({
            f'{package}/package.json': '{"name": "' + package + '", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                                       '"devDependencies": {"vitest": "' + VITEST + '"}}\n',
            f'{package}/src/limit.ts': 'export function over(x: number): boolean {\n  return x > 3;\n}\n',
            f'{package}/tests/limit.test.ts': "import { expect, it } from 'vitest';\nimport { over } from '../src/limit';\n"
                                             "it('over', () => { expect(over(4)).toBe(true); });\n"})
    _commit(root, files)
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='flowguard init')
    _write(root, {'api/src/scope.ts': PT_SCOPE, 'api/tests/scope.test.ts': """
        import { it, expect } from 'vitest';
        import { canView, visibleProjects } from '../src/scope';
        it('scope', () => {
          const u = { org: 1 };
          expect(canView(u, { org: 1, id: 1 })).toBe(true);
          expect(visibleProjects(u, [{ org: 1, id: 1 }, { org: 2, id: 2 }])).toEqual([{ org: 1, id: 1 }]);
        });
    """})
    code, text = _flowguard(root, 'check', '--static')
    assert code == 1 and re.search(r': 1 red[,;]', text), text
    _assert_project_scope_finding(root, text.splitlines(), PT_SCOPE_RED)
    shown = _cli_fixture.last(root)
    # what is true of JS/TS copies, and no `#` comment for a .ts file
    assert '    ' + signals.FOREIGN_PARAMETERS in shown.splitlines() and '# flowguard' not in shown, shown
    code, text = _vitest(root / 'api', vitest_home)
    block = _block(text)
    assert code == 1 and re.search(r': 1 red[,;]', block[0]), text
    _assert_project_scope_finding(root, block, PT_SCOPE_RED)
    # the parameter mapping a Python copy writes is no JS/TS comment: the reader refuses it, as before
    (root / 'api/src/scope.ts').write_text(textwrap.dedent(PT_SCOPE).lstrip().replace(
        '// flowguard: same PROJECT_SCOPE\nexport function visibleProjects',
        '// flowguard: same PROJECT_SCOPE(user=user, project=projects)\nexport function visibleProjects'), encoding='utf-8')
    code, text = _flowguard(root, 'check', '--static')
    assert code == 1 and [line for line in text.splitlines() if line.startswith('red: ')] == [
        "red: comment scope.ts:9: scope.ts:9: same needs one NAME, cannot read 'PROJECT_SCOPE(user=user, project=projects)': "
        "// flowguard: same NAME -> correct this flowguard comment"], text
    # two references of one name: the step is written in the file's own comment syntax
    (root / 'api/src/scope.ts').write_text(textwrap.dedent(PT_SCOPE).lstrip().replace(
        'same PROJECT_SCOPE\n', 'same PROJECT_SCOPE ref\n').replace('projects: Project[]): Project[]', 'project: Project): boolean')
        .replace('return projects.filter((project) => project.org === user.org);', 'return project.org === user.org;'),
        encoding='utf-8')
    code, text = _flowguard(root, 'check', '--static')
    assert code == 1 and ': 2 red;' in text, text
    references = [
        f'red: comment api/src/scope.ts:{line}: PROJECT_SCOPE has 2 references '
        '(api/src/scope.ts:4, api/src/scope.ts:9): keep one reference; mark the copies '
        '// flowguard: same PROJECT_SCOPE -> correct this flowguard comment' for line in (4, 9)
    ]
    assert [line for line in text.splitlines() if line.startswith('red: ')] == [
        line.replace('api/src/', '') for line in references], text
    saved = _cli_fixture.last(root).splitlines()
    assert [line for line in saved if line.startswith('red: comment ')] == references, saved


def test_typescript_copies_that_take_different_parameters_are_judged_against_the_task_start(vitest_home):
    # Review of 5.1 (FT open 0): after the comments' red and a commit, new-task said `1 red from the previous task are
    # now before`, while check --static and every vitest run after an unrelated edit still printed the red, and the
    # next brief said `1 red in the last run of api/`. Its red is this change's where the change alters a copy's
    # parameters or marks, by the baseline's facts of the copies' files.
    root = vitest_home / 'pt-scope-start'
    files = {}
    for package in ('web', 'api'):
        files.update({
            f'{package}/package.json': '{"name": "' + package + '", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                                       '"devDependencies": {"vitest": "' + VITEST + '"}}\n',
            f'{package}/src/limit.ts': 'export function over(x: number): boolean {\n  return x > 3;\n}\n',
            f'{package}/tests/limit.test.ts': "import { expect, it } from 'vitest';\nimport { over } from '../src/limit';\n"
                                             "it('over', () => { expect(over(4)).toBe(true); });\n"})
    _commit(root, files)
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='flowguard init')
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'api/src/scope.ts': PT_SCOPE, 'api/tests/scope.test.ts': """
        import { it, expect } from 'vitest';
        import { canView, visibleProjects } from '../src/scope';
        it('scope', () => {
          const u = { org: 1 };
          expect(canView(u, { org: 1, id: 1 })).toBe(true);
          expect(visibleProjects(u, [{ org: 1, id: 1 }, { org: 2, id: 2 }])).toEqual([{ org: 1, id: 1 }]);
        });
    """})
    code, text = _vitest(root / 'api', vitest_home)
    assert code == 1 and re.search(r': 1 red[,;]', _block(text)[0]), text
    _assert_project_scope_finding(root, _block(text), PT_SCOPE_RED)
    # Review of 5.1 (FT2 open 5a): a known entry naming the new copies is in the red's detail; the vitest run printed
    # its own `known: known.same-project_scope at scope.ts:canView, scope.ts:visibleProjects -> left as it is ...`
    # beside it, where check --static gave the red alone
    assert _flowguard(root, 'known', 'add', 'same:PROJECT_SCOPE', '--act', 'leave', '--why', 'two decisions')[0] == 0
    code, text = _vitest(root / 'api', vitest_home)
    assert code == 1 and re.search(r': 1 red[,;]', _block(text)[0]), text
    assert not any(line.startswith('known: ') for line in _block(text)), text
    _assert_project_scope_finding(root, _block(text), PT_SCOPE_RED)
    code, text = _flowguard(root, 'show', '--last')
    assert '    known.same-project_scope names this finding; this change added it, so it stays red' in text.splitlines(), text
    (root / '.flowguard/known.toml').unlink()
    _commit(root, message='the copies')
    _commit(root, {'web/src/limit.ts': 'export function over(x: number): boolean {\n  return x > 4;\n}\n'}, message='unrelated')
    code, brief = _flowguard(root, 'new-task')
    assert code == 0 and '1 red from the previous task are now before' in brief and 'red in the last run' not in brief, brief
    (root / 'api/src/limit.ts').write_text('export function over(x: number): boolean {\n  return x >= 4;\n}\n',
                                           encoding='utf-8')
    code, text = _vitest(root / 'api', vitest_home)
    assert code == 0 and not [line for line in _block(text) if 'PROJECT_SCOPE' in line], text
    code, text = _flowguard(root, 'check', '--static')
    assert code == 0 and 'PROJECT_SCOPE' not in text, text
    code, brief = _flowguard(root, 'new-task')
    assert code == 0 and ' red ' not in brief, brief
    # Review of 5.1 (FT2 open 4): an edit of a copy's file that leaves the copies' parameters keeps them old, in a run
    # whose static test reports as in one filtered to the copies' test, where it alone said `before` and the full run red
    (root / 'api/src/scope.ts').write_text(textwrap.dedent(PT_SCOPE).lstrip() + '\n// a note\n', encoding='utf-8')
    before = PT_SCOPE_RED.replace('red: same PROJECT_SCOPE: ', 'before: same PROJECT_SCOPE disagreed at task start: ').replace(
        'check whether these are copies of one decision, then correct the code or the marks', 'there at task start; yours to change if your task is about it')
    for filtered in ((), ('tests/scope.test.ts',)):
        code, text = _vitest(root / 'api', vitest_home, *filtered)
        assert code == 0 and re.search(r': 0 red, 1 before[,;]', _block(text)[0]), text
        _assert_project_scope_finding(root, _block(text), before)
    code, text = _flowguard(root, 'check', '--static')
    assert code == 0 and re.search(r': 0 red, 1 before[,;]', text), text
    _assert_project_scope_finding(root, text.splitlines(), before)
    # a parameter this change renames makes it this change's
    (root / 'api/src/scope.ts').write_text(textwrap.dedent(PT_SCOPE).lstrip().replace('projects: Project[]', 'items: Project[]')
                                           .replace('return projects.filter', 'return items.filter'), encoding='utf-8')
    code, text = _vitest(root / 'api', vitest_home)
    assert code == 1 and re.search(r': 1 red[,;]', _block(text)[0]), text
    expected = PT_SCOPE_RED.replace('visibleProjects(user, projects)', 'visibleProjects(user, items)')
    _assert_project_scope_finding(root, _block(text), expected)


def test_a_known_fixed_of_the_map_checks_is_listed_in_a_vitest_run_that_touches_the_entrys_sites(vitest_home):
    # Review of 4.3: check --static says `known fixed?` for an entry whose finding is gone, but the vitest run of the
    # same tree said `known ... -> leave it`, the opposite step, because this run's own line for the touched sites
    # replaced the map checks' line. known fixed? is listed in full (D8), in the block and in show --last.
    root = vitest_home / 'declared'
    _commit(root, {
        'package.json': '{"name":"declared","private":true,"type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': "export type Status = 'open' | 'closed';\nexport function isOpen(s: string): boolean {\n  return s === 'open';\n}\n",
        'src/b.ts': "export type Status = 'open' | 'done';\nexport function label(s: string): string {\n  return s.toUpperCase();\n}\n",
        'tests/app.test.ts': ("import { it, expect } from 'vitest';\nimport { isOpen } from '../src/a';\nimport { label } from '../src/b';\n"
                              "it('real', () => { expect(isOpen('open')).toBe(true); expect(label('x')).toBe('X'); });\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, {'.flowguard/known.toml': '''
        [known.status]
        sites = ["src/a.ts:isOpen", "src/b.ts:label"]
        why = "two Status declarations differ"
        act = "leave"
        finding = "declarations:Status"
    '''}, message='wired, with the known difference')
    other = root / 'src/b.ts'
    other.write_text(other.read_text(encoding='utf-8').replace("'open' | 'done'", "'open' | 'closed'")
                     .replace('s.toUpperCase()', 's.trim().toUpperCase()'), encoding='utf-8', newline='\n')
    fixed = ('known fixed?: known.status: declarations:Status no longer found -> it was left on purpose: if you meant to fix '
             'it, remove known.status and say so in your report')
    code, text = _flowguard(root, 'check', '--static')
    assert code == 0 and fixed in text.splitlines(), text
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 0 and fixed in block and not [line for line in block if line.startswith('known: ')], text
    assert re.fullmatch(r'FlowGuard \S+ \(since \w+\): 0 red, 1 known fixed\?; [0-9.]+ s', block[0]), block
    assert fixed in _cli_fixture.last(root) and 'known: known.status' not in _cli_fixture.last(root), _cli_fixture.last(root)


def test_a_run_with_nothing_to_observe_still_prints_the_map_checks_and_a_run_without_a_baseline_compares_copies(vitest_home):
    # Review of 4.3: when the plugin turned itself off (no function to observe, no baseline commit) the run printed no
    # block: a loosened line or a red of known.toml the static test found was hidden with the passing tests' output, a
    # failure pointed at "the FlowGuard block at the end" that never came, and copies that disagree were silent where
    # pytest is red. The first line always prints (D12), the map checks join the vitest block (4.7), and without a
    # baseline the copies are compared as pytest compares them, the title saying nothing was compared with one (D13).
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    root = vitest_home / 'quiet'
    _commit(root, {
        'package.json': '{"name":"quiet","private":true,"type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': 'export function over(x: number): boolean {\n  return x > 3;\n}\n',
        'tests/app.test.ts': "import { it, expect } from 'vitest';\nimport { over } from '../src/a';\nit('real', () => { expect(over(4)).toBe(true); });\n",
    })
    assert _flowguard(root, 'init')[0] == 0 and (root / 'flowguard.static.test.mjs').is_file()
    entry = '[known.limit]\nsites = ["src/a.ts:over"]\nwhy = "the limit may be off by one"\nact = "ask"\nask = "is 3 included?"\n'
    _commit(root, {'.flowguard/known.toml': entry}, message='wired, with a known entry')
    (root / '.flowguard/known.toml').write_text(entry.replace('act = "ask"', 'act = "leave"'), encoding='utf-8', newline='\n')
    loosened = "loosened: known.limit changed (act) -> name it in your report; loosening an agreement is the owner's decision"
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 0 and block[1:] == [loosened] and re.fullmatch(r'FlowGuard \S+ \(since HEAD \w+\): 0 red, 1 loosened; [0-9.]+ s', block[0]), text
    (root / '.flowguard/known.toml').write_text(entry.replace('ask = "is 3 included?"\n', ''), encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 1 and 'Error: FlowGuard: 1 red, see the FlowGuard block at the end' in text, text
    assert [line for line in block if line.startswith('red: ')] == [
        'red: known.limit: act = "ask" needs ask: the question for the owner -> correct [known.limit] in known.toml'], block
    # copies that disagree, compared with a recorded task start this repository lacks, and outside Git
    copies = vitest_home / 'unborn'
    _commit(copies, {
        'package.json': '{"name":"unborn","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number): boolean {\n  return x > 3;\n}\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport const enough = (x: number): boolean => x >= 3;\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
    })
    assert _flowguard(copies, 'init')[0] == 0
    (copies / 'flowguard.static.test.mjs').unlink()         # copies alone: the baseline turns the plugin on
    _commit(copies, message='wired')
    cache._record_baseline(load_config(copies), 'b' * 40)
    red = 'red: same LIMIT: on x=3: a.ts:over returns false, b.ts:enough returns true -> decide which copy is right, then make the other agree'
    code, text = _vitest(copies, vitest_home)
    block = _block(text)
    assert code == 1 and block[1:] == [red], text
    assert block[0].startswith(f'FlowGuard {signals.version()} (since bbbbbbb, not in this repository: nothing compared; '
                               'run python -m flowguard new-task): 1 red; '), block
    for path in (copies / '.git').rglob('*'):      # Git writes its objects read-only, which Windows will not delete
        path.chmod(path.stat().st_mode | stat.S_IWRITE)
    shutil.rmtree(copies / '.git')
    shutil.rmtree(copies / '.flowguard/cache')
    code, text = _vitest(copies, vitest_home)
    block = _block(text)
    assert code == 1 and block[1:] == [red] and block[0].startswith(f'FlowGuard {signals.version()} (no baseline: nothing compared): 1 red; '), text
    (copies / 'src/b.ts').write_text((copies / 'src/b.ts').read_text().replace('x >= 3', 'x > 3'), encoding='utf-8', newline='\n')
    code, text = _vitest(copies, vitest_home)        # no stale plan: the copies agree now
    assert code == 0 and _block(text)[1:] == [], text


def test_the_block_leaves_a_machine_readable_report_on_stdout_whole(vitest_home):
    # Review of 4.3: `vitest run --reporter=json > report.json` got the block after the JSON, which then no longer
    # parsed ("Extra data"); junit and tap the same. A reporter that writes its document to stdout sends the block
    # to stderr; with its document in a file, or another reporter, the block stays on stdout after the summary.
    import xml.etree.ElementTree as ElementTree
    root = vitest_home / 'machine'
    _commit(root, {
        'package.json': '{"name":"machine","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    def run(*arguments):
        done = subprocess.run([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', *arguments], cwd=root,
                              capture_output=True, encoding='utf-8', timeout=600, env=_environment())
        return done.returncode, ANSI.sub('', done.stdout), ANSI.sub('', done.stderr)
    for reporter, read in (('json', json.loads), ('junit', ElementTree.fromstring)):
        code, out, err = run(f'--reporter={reporter}')
        assert code == 0 and not TITLE.search(out) and TITLE.search(err), (reporter, out, err)
        read(out.strip())                                  # the whole of stdout is the reporter's document
    for arguments in (['--reporter=tap'], ['--reporter=tap-flat', '--outputFile=ignored.txt']):     # tap has no output file
        code, out, err = run(*arguments)
        assert code == 0 and out.lstrip().startswith('TAP version') and not TITLE.search(out) and TITLE.search(err), (arguments, out, err)
    # its document in a file, or a reporter for people: the block follows the summary on stdout
    code, out, err = run('--reporter=json', '--outputFile.json=report.json')
    assert code == 0 and TITLE.search(out) and not TITLE.search(err), (out, err)
    assert json.loads((root / 'report.json').read_text(encoding='utf-8'))['success'] is True
    code, out, err = run('--reporter=default')
    assert code == 0 and TITLE.search(out) and not TITLE.search(err) and _block(out), (out, err)


def test_a_run_that_filters_out_the_session_test_fails_with_its_red_in_the_block(vitest_home):
    # Review of 4.3: path filters, -t and --project also leave FlowGuard's session test out. The global setup's
    # teardown then judges the run: exit 1 and the red in the block. vitest writes its JSON and junit results before
    # any teardown and has no supported way to keep a test in a filtered run, so those results do not carry the red:
    # a limit documented in docs/intent-guide.md and index.mjs.
    root = vitest_home / 'filtered'
    _commit(root, {
        'package.json': '{"name":"filtered","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    config = root / 'vitest.config.mjs'
    config.write_text(config.read_text(encoding='utf-8').replace('plugins: [flowguard()] }', "plugins: [flowguard()], test: { name: 'app' } }"),
                      encoding='utf-8', newline='\n')
    _commit(root, message='wired')
    other = root / 'src/b.ts'
    other.write_text(other.read_text().replace('x > 3', 'x >= 3'))
    red = 'red: same LIMIT: on x=3: a.ts:over returns false, b.ts:enough returns true -> decide which copy is right, then make the other agree'
    for arguments in (['tests/app.test.ts'], ['-t', 'real'], ['--project', 'app']):
        code, text = _vitest(root, vitest_home, *arguments, '--reporter=default', '--reporter=json', '--outputFile.json=results.json')
        block = _block(text)
        assert code == 1 and red in block and not any(line.startswith('tests: ') for line in block), (arguments, text)
        results = json.loads((root / 'results.json').read_text(encoding='utf-8'))
        ran = {case['title']: case['status'] for result in results['testResults'] for case in result['assertionResults']}
        assert ran['real'] == 'passed' and ran.get('FlowGuard execution side') in (None, 'skipped'), (arguments, ran)


def test_vitest_bail_from_a_static_agreement_red_keeps_the_early_title_without_a_tests_row(vitest_home):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = vitest_home / 'static-agreement-bail'
    _commit(root, {
        'package.json': json.dumps(dict(name='static-agreement-bail', private=True, type='module',
                                         scripts={'test': 'vitest run'}, devDependencies={'vitest': VITEST})),
        'vitest.config.mjs': '''
            import { defineConfig } from 'vitest/config';
            import { BaseSequencer } from 'vitest/node';
            class StaticFirst extends BaseSequencer {
              async sort(files) {
                const order = (file) => Number(!file.moduleId.endsWith('flowguard.static.test.mjs'));
                return (await super.sort(files)).sort((left, right) => order(left) - order(right));
              }
            }
            export default defineConfig({ test: {
              fileParallelism: false, sequence: { sequencer: StaticFirst },
            } });
        ''',
        'src/sample.ts': '// flowguard: same LIMIT\nexport function limit(x: number) { return x > 3; }\n',
        'tests/app.test.ts': "import { it } from 'vitest';\nit('ordinary case', () => {});\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired static-first fixture')
    _write(root, {'src/sample.ts': '// flowguard: sensor LIMIT\nexport function limit(x: number) { return x > 3; }\n'})
    report = root / 'native.json'
    code, text = _vitest(root, vitest_home, '--bail=1', '--maxWorkers=1', '--reporter=default', '--reporter=json',
                         f'--outputFile.json={report}')
    native = json.loads(report.read_text(encoding='utf-8'))
    cases = [case for file in native['testResults'] for case in file['assertionResults']]
    failed, = [case for case in cases if case['status'] == 'failed']
    assert code == 1 and failed['title'] == 'FlowGuard check --static', text
    assert not any(case['title'] == 'ordinary case' and case['status'] in ('passed', 'failed') for case in cases), native
    block = _block(text)
    assert '; run ended early; ' in block[0] and not any(line.startswith('tests: ') for line in block), block
    assert any(line.startswith('red: comment ') and 'sensor was removed in 5.0' in line for line in block), block
    cfg = load_config(root)
    saved = report_slot(cfg, cache.vitest_scope(cfg, root, partial=True))
    assert saved['tests']['end'] == {'reason': 'interrupted', 'unhandled_errors': 0}, saved
    assert saved['tests']['agreement_failure'] is True
    assert saved['title'] == block[0] and 'tests_line' not in saved


def test_vitest_worker_skips_the_tests_row_when_only_the_static_agreement_fails(vitest_home):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = vitest_home / 'static-red-with-skips'
    skipped = ("import { it } from 'vitest';\n"
               "it.skip('first ordinary skip', () => {});\n"
               "it.skip('second ordinary skip', () => {});\n")
    _commit(root, {
        'package.json': json.dumps(dict(name='static-red-with-skips', private=True, type='module',
                                         scripts={'test': 'vitest run'}, devDependencies={'vitest': VITEST})),
        'src/sample.ts': '// flowguard: same LIMIT\nexport function limit(x: number) { return x > 3; }\n',
        'tests/app.test.ts': skipped,
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired static checks and ordinary skips')
    cfg = load_config(root)
    report = root / 'native.json'

    for agreement_red, project_failure in ((False, False), (True, False), (True, True)):
        if agreement_red:
            _write(root, {'src/sample.ts': '// flowguard: sensor LIMIT\nexport function limit(x: number) { return x > 3; }\n'})
        if project_failure:
            _write(root, {'tests/app.test.ts': skipped + "it('ordinary failure', () => { throw Error('ordinary'); });\n"})
        code, text = _vitest(root, vitest_home, '--maxWorkers=2', '--reporter=default', '--reporter=json',
                             f'--outputFile.json={report}')
        native = json.loads(report.read_text(encoding='utf-8'))
        cases = {case['title']: case['status'] for file in native['testResults'] for case in file['assertionResults']}
        assert code == int(agreement_red or project_failure), text
        assert cases['first ordinary skip'] == cases['second ordinary skip'] == 'skipped', cases
        assert cases['FlowGuard check --static'] == ('failed' if agreement_red else 'passed'), cases
        assert cases['FlowGuard execution side'] == 'passed', cases
        assert cases.get('ordinary failure') == ('failed' if project_failure else None), cases

        block = _block(text)
        if project_failure:
            _assert_vitest_test_status(block, note='1 test failed', row='0 passed, 1 failed; 2 skipped')
        elif agreement_red:
            _assert_vitest_test_status(block, note='all selected tests were skipped')
        else:
            _assert_vitest_test_status(block, note='all selected tests were skipped',
                                       row=f'0 passed, 0 failed; 2 skipped -> {signals.RUN_FULL_SUITE}')
        saved = report_slot(cfg, cache.vitest_scope(cfg, root, partial=not project_failure))
        assert saved['tests']['end'] is None, saved
        assert saved['tests'].get('agreement_failure') is (True if agreement_red else None), saved
        assert saved['title'] == block[0]
        assert [line for line in block if line.startswith('tests: ')] == ([saved['tests_line']] if 'tests_line' in saved else [])


def test_a_vitest_run_says_each_removed_spelling_red_at_its_line_with_its_rewrite(vitest_home):
    # Review of 4.3: the session test discarded its report's stderr, so a deprecated spelling was said nowhere but in show
    # --last; 4.3 then said each notice once, after the block, also in a filtered run. 5.0 removed the 4.2 spellings
    # (`// flowguard: sensor`, `owner NAME`) and the notices: each spelling is a red line of the block at its comment,
    # its step the 4.3 comment, from the map checks of the static test; a filtered run without the static test says
    # that the map checks did not report, as for any red of a comment.
    from flowguard import __version__

    root = vitest_home / 'removed'
    _commit(root, {
        'package.json': '{"name":"removed","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number): boolean {\n  return x > 3;\n}\n',
        'src/b.ts': '// flowguard: sensor LIMIT\nexport const enough = (x: number): boolean => x > 3;\n',
        'tests/app.test.ts': "import { it, expect } from 'vitest';\nimport { over } from '../src/a';\nit('real', () => { expect(over(4)).toBe(true); });\n",
        'src/grace.ts': '// flowguard: owner GRACE\nexport function grace(days: number): boolean {\n  return days <= 5;\n}\n',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    reds = ['red: comment b.ts:1: sensor was removed in 5.0 -> write // flowguard: same LIMIT',
            'red: comment grace.ts:1: owner NAME above a function was removed in 5.0 -> write // flowguard: same GRACE ref']
    for arguments, code, wanted in (([], 1, reds), (['tests/app.test.ts'], 0, [])):   # the session test's report, the teardown's
        done = subprocess.run([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', *arguments], cwd=root,
                              capture_output=True, encoding='utf-8', timeout=600, env=_environment())
        out, err = ANSI.sub('', done.stdout), ANSI.sub('', done.stderr)
        block = _block(out)
        red_rows = [line for line in block[1:] if line.startswith('red: ')]
        assert done.returncode == code and f': {len(wanted)} red' in block[0], (arguments, out, err)
        assert red_rows == wanted, block
        saved = _cli_fixture.last(root)
        assert [line for line in saved.splitlines() if line.startswith('red: comment ')] == [
            line.replace('red: comment ', 'red: comment src/') for line in reds], saved
        scopes = [line.partition(' at ')[0] for line in saved.splitlines() if ' last run: ' in line]
        expected = [f'FlowGuard {__version__} last run: vitest']
        if arguments:
            expected.insert(0, f'FlowGuard {__version__} last run: partial vitest')
        assert scopes == expected, saved
        assert 'deprecated: ' not in out + err, (arguments, out, err)
    assert _block(out)[-1] == 'not compared: flowguard.static.test.mjs (map checks did not report to this vitest run) -> not a failure', out


@pytest.mark.parametrize('wired', [False, True], ids=['unwired', 'wired'])
def test_vitest_rechecks_retired_language_inputs_without_a_typescript_change(vitest_home, wired):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    root = vitest_home / f'retired-reader-{wired}'
    relative = 'retired/legacy.C'
    source = 'int allowance() { return 5; }\n'
    _commit(root, {
        'package.json': '{"name":"retired-reader","private":true,"type":"module",'
                        '"scripts":{"test":"vitest run"},"devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/allowance.ts': 'export function allowance() { return 5; }\n',
        'tests/app.test.ts': "import { it, expect } from 'vitest';\nimport { allowance } from '../src/allowance';\n"
                             "it('checks the allowance', () => expect(allowance()).toBe(5));\n",
        relative: source,
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    static = root / 'flowguard.static.test.mjs'
    assert static.is_file()
    if not wired:
        static.unlink()
    _commit(root, message='Vitest fixture with the final test configuration')

    reason = 'C, C++ and C# support was removed in 8.0'
    step = 'keep the agreement in a supported language, or stay on FlowGuard 7.x for that project'
    red = f'red: comment legacy.C:2: {reason} -> {step}'
    expected = {'checks the allowance': ('passed', [])}
    literal = source + 'const char *guide = "// flowguard: same DEMO";\n'
    marked = source + '// flowguard: same DEMO\n'
    for edit, status in ((source, 0), (literal, 0), (marked, 1), (literal, 0)):
        _write(root, {relative: edit})
        code, text, outcomes = _vitest_project_outcomes(root, vitest_home, 'tests/app.test.ts')
        assert (code, outcomes) == (status, expected), text
        if status:
            block = _block(text)
            assert ': 1 red' in block[0] and [line for line in block if line.startswith('red: ')] == [red], text
            saved = _cli_fixture.last(root)
            assert [line for line in saved.splitlines() if line.startswith('red: ')] == [
                red.replace('legacy.C', relative)], saved
            if wired:
                # The static test and the execution side both found the same comment in the same run.
                code, text, outcomes = _vitest_project_outcomes(root, vitest_home)
                assert (code, outcomes) == (1, expected), text
                block = _block(text)
                assert ': 1 red' in block[0] and [line for line in block if line.startswith('red: ')] == [red], text
        else:
            assert reason not in text and bool(TITLE.search(text)) == wired, text

    if not wired:
        # A saved site must also turn the execution side on by itself.
        _write(root, {'.flowguard/known.toml': f'''[known.retired]
            sites = ["{relative}:allowance"]
            why = "remember the exported allowance"
            act = "leave"
        '''})
        code, text, outcomes = _vitest_project_outcomes(root, vitest_home, 'tests/app.test.ts')
        assert (code, outcomes) == (1, expected), text
        block = _block(text)
        assert ': 1 red' in block[0], text
        [line] = [line for line in block if line.startswith('red: ')]
        assert line.startswith('red: known.retired: ') and line.endswith(f'{reason} -> {step}'), line
        (root / '.flowguard/known.toml').unlink()

    # The explicit SDK home was already present at the start of the task. No runnable copy or TS edit can enable the report.
    declaration = 'tests/intent/retired_home.py'
    _write(root, {declaration: f'''
        from flowguard.intent import rule

        @rule('ALLOWANCE', decides='allowance', fields={{'days': int}},
              source='assumed: remember the exported allowance', anchor='{relative}:allowance')
        def allowance(days):
            return 5 if days >= 0 else 0
    '''})
    policy = root / declaration
    policy.write_bytes(('# coding: latin-1\n# Exemple: café\n' + policy.read_text(encoding='utf-8')).encode('latin-1'))
    _commit(root, message='fixture with an unchanged retired-language rule home')
    baseline = _git(root, 'rev-parse', 'HEAD').strip()
    cache._record_baseline(load_config(root), baseline)
    assert _git(root, 'status', '--porcelain') == ''
    assert cache.task_baseline(load_config(root)) == (baseline, 'task')
    selections = [('tests/app.test.ts',)]
    if wired:
        selections.append(())
    for arguments in selections:
        code, text, outcomes = _vitest_project_outcomes(root, vitest_home, *arguments)
        assert (code, outcomes) == (1, expected), text
        block = _block(text)
        assert ': 1 red' in block[0], text
        [line] = [line for line in block if line.startswith('red: ')]
        assert line.startswith('red: load retired_home.py:') and f'site {relative}:allowance: {reason} -> {step}' in line, line
        if not arguments:
            assert 'FlowGuard map checks finished' in text, text


def test_a_filtered_vitest_run_keeps_the_missing_map_check_visible_alongside_tested_functions(vitest_home):
    """Planning Tool (V1-27, PTWF-3e): `vitest run tests/more.test.ts` after an edit of four functions printed
    `not compared: 4 items (only JSON data arguments and results are recorded, uses imported or mutable binding counter,
    or 1 other reason)`, the other reason being that the map checks did not report, which only show --last listed.
    The combined compact row names the missing map report before the three functions the project tests exercised.
    A full run still lists the exercised functions and has no map warning."""
    root = vitest_home / 'more-filtered'
    # 7.0 (U5): the three not compared functions are agreements; withTax, edited and called without a mark, says nothing
    more = ("import { tax } from './rates';\nlet counter = 0;\nexport function withTax(x: number): number { return x * tax; }\n"
            "// flowguard: same NEXT\nexport function next(): number { counter += 1; return counter; }\n"
            "// flowguard: same AS_MAP\nexport function asMap(x: number): Map<number, number> { return new Map([[x, x]]); }\n"
            "// flowguard: same FN_RESULT\nexport function fnResult(x: number) { return () => x; }\n")
    _commit(root, {
        'package.json': '{"name":"more-filtered","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/rates.ts': 'export const tax = 2;\n',
        'src/more.ts': more,
        'src/labels.ts': 'export function over(x: number): boolean { return x > 3; }\n',
        'tests/more.test.ts': "import { it, expect } from 'vitest';\nimport { withTax, next, asMap, fnResult } from '../src/more';\n"
                              "it('more', () => { expect(withTax(2)).toBe(4); expect(next()).toBe(1); "
                              "expect(asMap(1).get(1)).toBe(1); expect(fnResult(1)()).toBe(1); });\n",
        'tests/labels.test.ts': "import { it, expect } from 'vitest';\nimport { over } from '../src/labels';\n"
                                "it('over', () => { expect(over(4)).toBe(true); });\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    store_request(root, b'Keep the displayed fee rounded.', identifier='R1')
    (root / 'src/more.ts').write_text(more.replace('x * tax', 'x * tax + 0').replace('counter += 1', 'counter += 1 + 0')
                                      .replace('[[x, x]]', '[[x, x + 0]]').replace('() => x', '() => x + 0'),
                                      encoding='utf-8', newline='\n')
    functions = ('AS_MAP (more.ts:7), FN_RESULT (more.ts:9), NEXT (more.ts:5) (unverified agreements or checks) '
                 '-> run their tests or check these items')
    code, text = _vitest(root, vitest_home, 'tests/more.test.ts')
    shown = _block(text)
    scope = 'not compared: flowguard.static.test.mjs (map checks did not report to this vitest run)'
    recorded = 'recorded: request archive entry R1 added'
    assert code == 0 and ': 0 red, 1 recorded, 4 not compared; ' in shown[0], text
    assert shown[1:] == [recorded, f'{scope} | {functions}'], text
    saved = _cli_fixture.last(root)
    assert saved.splitlines().count(recorded) == 1, saved
    assert 'not compared: flowguard.static.test.mjs -> not a failure' in saved.splitlines()
    assert f'    {signals.MAP_CHECKS_NOT_RUN}' in saved.splitlines()
    assert saved.count('    only JSON data arguments and results are recorded') == 2
    assert '    uses imported or mutable binding counter' in saved.splitlines()
    assert 'withTax' not in saved, saved
    code, text = _vitest(root, vitest_home)
    shown = _block(text)
    assert code == 0 and ': 0 red, 1 recorded, 3 not compared; ' in shown[0], text
    assert shown[1:] == [recorded, f'not compared: {functions}'], text
    assert 'withTax' not in _cli_fixture.last(root), _cli_fixture.last(root)


def test_vitest_counts_test_identities_for_marked_functions_and_names_unreached_edits(vitest_home):
    """7.0 (U5): the tests that entered a marked function are counted by identity (SAMPLED: three tests, two of one
    name). A marked function this change edits, in a module the tests loaded, that no test entered is one `not checked
    in this run` line (ORPHAN); so is one in a module no test loaded, as the workers that ran the tests reported them
    (UNLOADED, review of U5). The async FEE copies, whose calls are not recorded, stay not compared. The edited
    async functions without a mark (active, nested) run without wrappers. Neither has a recorded test list."""
    root = vitest_home / 'test-identity'
    source = '''
        export const held = new Error('original rejection');
        export async function active(value: number) {
            await Promise.resolve();
            if (value < 0) throw held;
            return value + 1;
        }
        export async function nested(value: number) { return value + 1; }
        // flowguard: same SAMPLED
        export function sampled(value: number) { return value + 1; }
        // flowguard: same ORPHAN
        export function orphan_edit(value: number) { return value + 1; }
        export function unchanged(value: number) { return value - 1; }
        // flowguard: same FEE
        export async function copyFee(value: number) { return value + 1; }
    '''
    _commit(root, {
        'package.json': '{"name":"test-identity","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/amount.ts': source,
        'src/unloaded.ts': '// flowguard: same UNLOADED\nexport function uninstrumented(value: number) { return value + 1; }\n',
        'src/preview.ts': '// flowguard: same FEE\nexport async function preview(value: number) { return value + 1; }\n',
        'tests/together.test.ts': '''
            import { it, expect } from 'vitest';
            import { types } from 'node:util';
            import { active, held, nested, sampled } from '../src/amount';
            it.concurrent('duplicate name', async ({ expect }) => {
                expect(types.isAsyncFunction(active)).toBe(true);
                expect(Object.getPrototypeOf(active)).toBe(Object.getPrototypeOf(async () => {}));
                for (let index = 0; index < 21; index++) expect(sampled(index)).toBe(index + 1);
                expect(await active(1)).toBe(2);
                expect(await active(1)).toBe(2);
                await expect(active(-1)).rejects.toBe(held);
                expect(await nested(1)).toBe(2);
            });
            it.concurrent('duplicate name', async ({ expect }) => {
                expect(sampled(1)).toBe(2);
                expect(await active(1)).toBe(2);
            });
        ''',
        'tests/other.test.ts': '''
            import { it, expect } from 'vitest';
            import { active, sampled } from '../src/amount';
            it('duplicate name', async () => {
                expect(sampled(1)).toBe(2);
                expect(await active(1)).toBe(2);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {
        'src/amount.ts': source.replace('value + 1', '1 + value'),
        'src/unloaded.ts': '// flowguard: same UNLOADED\nexport function uninstrumented(value: number) { return 1 + value; }\n',
    })
    orphan = textwrap.dedent(source).lstrip().splitlines().index('export function orphan_edit(value: number) { return value + 1; }') + 1
    data = root / 'results.json'
    code, text = _vitest(root, vitest_home, 'tests/', '--reporter=default', '--reporter=json', f'--outputFile.json={data}')
    assert code == 0, text
    assert json.loads(data.read_text(encoding='utf-8'))['numPassedTests'] == 3
    live = _block(text)
    assert '; partial run (2 of 2 test files selected); ' in live[0]
    assert not any(line.startswith('tests: ') for line in live)
    block = '\n'.join(live)
    assert 'map checks did not report to this vitest run' in block, block
    assert f'ORPHAN (amount.ts:{orphan}) not reached by the selected tests' in block and 'ran in' not in block, block
    assert 'UNLOADED (unloaded.ts:2) not reached by the selected tests' in block and 'UNLOADED (unloaded.ts:2) (' not in block, block
    assert re.search(r'not compared: .*FEE', block), block
    assert 'unchanged' not in block and 'active' not in block and 'nested' not in block, block
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    cfg = load_config(root)
    run = report_slot(cfg, cache.vitest_scope(cfg, root, partial=True))
    observed = {function.rpartition(':')[2]: tests for function, tests in run['function_tests'].items()}
    assert len(set(observed['sampled'])) == 3 and observed['orphan_edit'] == [], observed
    assert not {'active', 'nested', 'unchanged', 'uninstrumented'} & set(observed), observed
    assert 'untested_edits' not in run, run
    saved = _cli_fixture.last(root)
    assert f'{signals.NOT_CHECKED}: ORPHAN (src/amount.ts:{orphan}) not reached by the selected tests -> {signals.UNREACHED_STEP}' \
        in saved.splitlines(), saved
    assert 'not compared: FEE' in saved and 'not compared: ORPHAN' not in saved and 'ran in' not in saved, saved
    assert f'{signals.NOT_CHECKED}: UNLOADED (src/unloaded.ts:2) not reached by the selected tests -> {signals.UNREACHED_STEP}' \
        in saved.splitlines(), saved
    assert 'not compared: UNLOADED' not in saved, saved


def test_vitest_test_evidence_stays_in_the_selected_package(tmp_path):
    """An agreement this change edits whose recorder was installed in a worker of this run, which no test entered, is
    one `not checked in this run` line (7.0, U5), in the package of the run only; so is one whose module no worker
    that reported its tests loaded (review of U5). Without that evidence (no entry and no worker that reported its
    tests, or a worker whose recording was lost) it stays the not compared item it was."""
    from flowguard.intent.config import load_config
    from flowguard.intent.vitest import delivered, judge
    files = {'web/app.ts': 'WEB_EDIT', 'other/app.ts': 'OTHER_EDIT'}
    function = '// flowguard: same {}\nexport function edit(value: number) {{ return {}; }}\n'
    _commit(tmp_path, {file: function.format(name, 'value + 1') for file, name in files.items()})
    _write(tmp_path, {file: function.format(name, '1 + value') for file, name in files.items()})
    plan = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))
    points = {point['rel']: point['id'] for entry in plan['files'].values() for point in entry['points']}
    cfg = load_config(tmp_path)
    result = judge(cfg, plan, [], tmp_path / 'web', function_tests={ident: [] for ident in points.values()})
    assert result['function_tests'] == {points['web/app.ts']: []}
    unreached = [(signals.NOT_CHECKED, 'same:WEB_EDIT', 'WEB_EDIT (web/app.ts:2) not reached by any test', ('web/app.ts:2',))]
    lines, _, _ = delivered(result)
    assert [(line.kind, line.name, line.text, line.places) for line in lines if line.kind in (signals.NOT_CHECKED, 'not compared')] == \
        unreached, lines
    assert not [line for line in lines if 'ran in' in line.text + ''.join(line.detail)], lines
    # no worker that reported its tests loaded the module (no entry at all): the same one line
    lines, _, _ = delivered(judge(cfg, plan, [], tmp_path / 'web', function_tests={}, tests_ran=True))
    assert [(line.kind, line.name, line.text, line.places) for line in lines if line.kind in (signals.NOT_CHECKED, 'not compared')] == \
        unreached, lines
    # no evidence that no test reached it: the recorder's entry is missing and no worker reported its tests, or a
    # worker's recording was incomplete
    for function_tests, complete, ran in (({}, True, False), ({ident: [] for ident in points.values()}, False, True),
                                          ({}, False, True)):
        lines, _, _ = delivered(judge(cfg, plan, [], tmp_path / 'web', function_tests=function_tests, recording_complete=complete,
                                      tests_ran=ran))
        assert [(line.kind, line.text, signals.not_compared_details(line.detail)) for line in lines
                if line.kind in (signals.NOT_CHECKED, 'not compared')] == [
            ('not compared', 'WEB_EDIT (web/app.ts:2)', ('needs_review', None, ('not reached by any test',)))], lines


HELPER = ('// flowguard: same TEST_SIDE\nexport function moved(x) {{ return x + {}; }}\n'
          '// flowguard: same SPARE\nexport function spare(x) {{ return x + {}; }}\n')


@pytest.mark.parametrize('folder', ['__tests__', 'tests'])
def test_vitest_observes_agreements_only_and_a_rule_home_without_a_production_comment_as_before(vitest_home, folder):
    """7.0 (U5), D2-D4 and the old valid example of a rule's home. plain (no mark, its result changed, a test calls it)
    and idle (no mark, changed, never called) are never compared. Only idle appears in the detail. kept, the only
    function of its same group, keeps its changed line (D3). moved has no flowguard comment in the production code:
    its only mark is a test-side `same TEST_SIDE` that the rule INCREMENT binds as its home; this change edits it and
    a test calls it, and the rule is red on it as in 6.3.0, with the changed line of its edit, whose detail names the
    rule whose home it is. spare, another test-side mark no rule binds, edited and called, says nothing. Review of the
    U5 merge (V0): the same in a helper under tests/, which was never planned and said nothing."""
    root = vitest_home / f'agreements-only-{folder}'
    _commit(root, {
        'package.json': '{"name":"agreements-only","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/kept.ts': '// flowguard: same KEPT\nexport function kept(x: number): number { return x + 1; }\n',
        'src/plain.ts': 'export function plain(x: number): number { return x * 2; }\n'
                        'export function idle(x: number): number { return x - 1; }\n',
        f'{folder}/helper.mjs': HELPER.format(1, 1),
        'tests/app.test.ts': ("import { expect, it } from 'vitest';\nimport { kept } from '../src/kept';\n"
                              f"import {{ plain }} from '../src/plain';\nimport {{ moved, spare }} from '../{folder}/helper.mjs';\n"
                              "it('calls them', () => { expect(kept(2)).toBeGreaterThan(0); expect(plain(3)).toBeGreaterThan(0); "
                              "expect(moved(5)).toBeGreaterThan(0); expect(spare(5)).toBeGreaterThan(0); });\n"),
        'tests/intent/increment.py': '''
            from flowguard.intent import rule
            @rule('INCREMENT', decides='the next number', fields={'x': int}, anchor='TEST_SIDE', source='assumed: one more')
            def expected(x):
                return x + 1
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/kept.ts': '// flowguard: same KEPT\nexport function kept(x: number): number { return x + 2; }\n',
                  'src/plain.ts': 'export function plain(x: number): number { return x * 3; }\n'
                                  'export function idle(x: number): number { return x - 2; }\n',
                  f'{folder}/helper.mjs': HELPER.format(2, 3)})
    plan = json.loads(Path(_prepare(root)['plan']).read_text(encoding='utf-8'))
    planned = {point['fn']: (point['anchored'], point['why']) for entry in plan['files'].values() for point in entry['points']}
    # the test-side marks are possible homes; the report keeps the one a rule binds
    assert planned == {'kept': (True, ''), 'moved': (False, 'its code changed'), 'spare': (False, 'its code changed')}, planned
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 1 and re.search(r': 1 red, 2 changed; [0-9.]+ s$', block[0]), text
    assert 'red: rule INCREMENT: x=5: rule 6, code 7 at helper.mjs:moved -> change the code so helper.mjs:moved ' \
           'follows rule INCREMENT' in block, block
    shown = _cli_fixture.last(root)
    lines = shown.splitlines()
    assert 'changed: kept (src/kept.ts:2): (x=2) was 3, now 4; 1/1 inputs differ -> if you meant it, say so' in lines, shown
    changed = f'changed: moved ({folder}/helper.mjs:2): (x=5) was 6, now 7; 1/1 inputs differ -> if you meant it, say so'
    assert lines[lines.index(changed) + 1] == '    the home of rule INCREMENT: compared because its code changed', shown
    assert 'no flowguard comment' not in shown, shown
    # spare was recorded (only the report loads the rules), so its recording time is listed, and nothing else
    [slowest] = [line for line in lines if line.startswith('slowest observations: ')]
    assert f'{folder}/helper.mjs:spare ' in slowest, slowest
    said = '\n'.join(line for line in lines if line != slowest)
    receipt = '1 edited function ran in no test of this run\n    src/plain.ts:2 idle'
    assert said.count(receipt) == 1 and 'idle' not in text and 'ran in no test' not in text
    said = said.replace(receipt, '')
    assert 'plain' not in said and 'idle' not in said and 'spare' not in said and 'ran in' not in said, shown


def test_vitest_names_an_edited_agreement_no_test_reached_in_one_not_checked_line(vitest_home):
    """7.0 (U5): CAP, the one function of its same group, is edited; a test loads its module and calls another
    function of it, never capped. The run proves no test entered it: one `not checked in this run` line names it, not
    a failure and not in the counts, never `ran in 0 tests`, and no not compared line beside it."""
    root = vitest_home / 'agreement-unreached'
    source = ('// flowguard: same CAP\nexport function capped(x: number): number {{ return Math.min(x, {}); }}\n'
              'export function other(x: number): number {{ return x; }}\n')
    _commit(root, {
        'package.json': '{"name":"agreement-unreached","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/cap.ts': source.format(10),
        'tests/cap.test.ts': ("import { expect, it } from 'vitest';\nimport { other } from '../src/cap';\n"
                              "it('calls the other function', () => { expect(other(1)).toBe(1); });\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'src/cap.ts': source.format(12)})
    code, text = _vitest(root, vitest_home)
    block = _block(text)
    assert code == 0 and re.search(r'\): 0 red; [0-9.]+ s$', block[0]), text
    said = f'{signals.NOT_CHECKED}: CAP (cap.ts:2) not reached by any test -> {signals.UNREACHED_STEP}'
    assert block[1:] == [said], text
    assert 'ran in 0 tests' not in text and 'not compared' not in '\n'.join(block), text
    shown = _cli_fixture.last(root)
    assert shown.count('not reached by any test') == 1 and 'not compared: CAP' not in shown, shown

def test_a_known_site_is_touched_by_an_edit_of_its_text_and_not_by_an_edit_beside_it_as_in_pytest(vitest_home):
    # Review of 4.3: vitest counted a change of a function's sealed text as touching its site, and pytest only a
    # change of its code; both now read D31 alike: a site is touched when the change edits its text (a comment or its
    # spacing too) or its code, and an edit beside the sites touches none (test_catalog's pytest and check case).
    root = vitest_home / 'spacing'
    _commit(root, {
        'package.json': '{"name":"spacing","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number): boolean {\n  return x > 3;\n}\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport const enough = (x: number): boolean => x >= 3;\n',
        'src/fee.ts': 'export function fee(days: number): number {\n  return days * 2;\n}\n',
        'tests/app.test.ts': "import { it, expect } from 'vitest';\nimport { over } from '../src/a';\nimport { fee } from '../src/fee';\n"
                             "it('real', () => { expect(over(4)).toBe(true); expect(fee(1)).toBe(2); });\n",
        '.flowguard/known.toml': '''
            [known.limit]
            sites = ["src/a.ts:over", "src/b.ts:enough"]
            why = "the copies disagree at 3"
            act = "ask"
            ask = "which limit is right?"
            finding = "same:LIMIT"

            [known.fee]
            sites = ["src/fee.ts:fee"]
            why = "the fee has no cap yet"
            act = "leave"
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    assert _flowguard(root, 'new-task')[0] == 0
    # an entry naming no finding is said when its site is touched: an edit of the site's spacing alone touches it
    fee = root / 'src/fee.ts'
    fee.write_text('export function fee(days: number): number {\n  return days  *  2;\n}\n', encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and [line for line in _block(text) if 'known.' in line] == [
        'known: known.fee at fee.ts:fee -> left as it is on purpose; yours to change only if your task is about it'], text
    fee.write_text('export function fee(days: number): number {\n  return days * 2;\n}\n// no cap yet\n', encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)       # beside it: nothing
    assert code == 0 and not [line for line in _block(text) if 'known.' in line], text
    fee.write_text('export function fee(days: number): number {\n  return days * 2;\n}\n', encoding='utf-8', newline='\n')
    # The edited site of the two, then the entry's question; once the copies are compared, the finding the entry
    # names gives the line: of its two copies the one this change edited, with their count (code-1). Both count places
    # (review of 5.1, FT3 open 3: the entry's own line said `(1 of 2 sites)`, the finding's `(1 of 2 places)`).
    known = ('known: known.limit at a.ts:over (1 of 2 places): which limit is right? -> an open question for the owner, '
             'not asked yet')
    compared = known
    first = root / 'src/a.ts'
    original = first.read_text(encoding='utf-8')
    first.write_text(original + '\n// a note beside the copies\n', encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)       # beside the sites: nothing
    assert code == 0 and not [line for line in _block(text) if 'known.limit' in line], text
    first.write_text(original.replace('return x > 3;', 'return x  >  3; '), encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)       # its spacing: the site's text is edited
    assert code == 0 and known in _block(text), text
    first.write_text(original.replace('return x > 3;', 'return 3 < x;'), encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)       # its code
    assert code == 0 and compared in _block(text), text


def test_init_says_npm_test_runs_the_static_test_only_when_the_vitest_config_includes_it(vitest_home):
    # Review of 4.3: with `include: ['tests/**/*.test.ts']` init said "npm test runs python -m flowguard check
    # --static", but vitest never ran the file and every run said only that the map checks did not run. init reads
    # test.include (and test.exclude) when they are literals; otherwise it says it cannot confirm the claim.
    configs = {
        'left-out': "export default defineConfig({\n  plugins: [],\n  test: { include: ['tests/**/*.test.ts'] },\n});\n",
        'taken': "export default defineConfig({\n  plugins: [],\n  test: { include: ['tests/**/*.test.ts', 'flowguard.static.test.mjs'] },\n});\n",
        'unread': "const include = ['tests/**/*.test.ts'];\nexport default defineConfig({\n  plugins: [],\n  test: { include },\n});\n",
    }
    said = {
        'left-out': ('Generated flowguard.static.test.mjs (vitest), but test.include in vitest.config.ts (tests/**/*.test.ts) '
                     'leaves it out: add "flowguard.static.test.mjs" to test.include there, so npm test runs python -m '
                     'flowguard check --static and fails on red.'),
        'taken': 'Generated flowguard.static.test.mjs (vitest): npm test runs python -m flowguard check --static and fails on red.',
        'unread': ('Generated flowguard.static.test.mjs (vitest): init cannot read test.include in vitest.config.ts, so it cannot '
                   'confirm that npm test runs python -m flowguard check --static: test.include must take flowguard.static.test.mjs.'),
    }
    for label, config in configs.items():
        root = vitest_home / f'include-{label}'
        _commit(root, {
            'package.json': '{"name":"include","private":true,"type":"module","scripts":{"test":"vitest run"},'
                            '"devDependencies":{"vitest":"' + VITEST + '"}}',
            'vitest.config.ts': "import { defineConfig } from 'vitest/config';\n" + config,
            'src/a.ts': 'export function over(x: number) { return x > 3; }\n',
            'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
        })
        code, text = _flowguard(root, 'init')
        assert code == 0 and said[label] in text.splitlines(), (label, text)
        _commit(root, message='wired')
        code, text = _vitest(root, vitest_home)     # what vitest does with the file: only the claim made holds
        ran = not [line for line in _block(text) if 'map checks did not report' in line]
        assert code == 0 and ran == (label == 'taken'), (label, text)


def test_the_session_test_has_one_name_in_every_project_and_on_every_machine(vitest_home):
    # Review of 4.3: vitest names a test file in its results by its path from the vitest root, so FlowGuard's junit
    # testsuite and classname were a path into the Python install (../../../wt/flowguard/adapters/vitest/...), which
    # differs on every machine. The session test runs from node_modules/.cache/flowguard of the vitest root.
    import xml.etree.ElementTree as ElementTree
    root = vitest_home / 'named'
    _commit(root, {
        'package.json': '{"name":"named","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    other = root / 'src/b.ts'
    other.write_text(other.read_text().replace('x > 3', 'x >= 3'))
    code, text = _vitest(root, vitest_home, '--reporter=default', '--reporter=junit', '--outputFile.junit=junit.xml')
    assert code == 1, text
    suites = ElementTree.parse(root / 'junit.xml').getroot().findall('testsuite')
    [own] = [suite for suite in suites if suite.find('testcase').get('name') == 'FlowGuard execution side']
    name = 'node_modules/.cache/flowguard/session.test.mjs'
    assert own.get('name') == name and own.find('testcase').get('classname') == name, ElementTree.tostring(own)
    assert own.find('testcase/failure').get('message') == 'FlowGuard: 1 red, see the FlowGuard block at the end'


def test_a_recorded_function_keeps_its_stack_positions_after_a_line_or_paragraph_separator(vitest_home):
    # JavaScript ends a line at U+2028 and U+2029 too: the recorder's source map counts lines the same way,
    # so a stack position inside a recorded function is the one vitest gives without FlowGuard (line 8, column 13).
    root = vitest_home / 'separators'
    _commit(root, {
        'package.json': '{"name":"separators","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/grade.ts': ("/* a note\u2028with a line separator */\nexport const NOTE = 'x\u2029y';\n"
                         "export const seen: string[] = [];\n// flowguard: same GRADE\nexport function grade(n: number): string {\n"
                         "  seen.push(new Error('in').stack!.split('\\n')[1].trim());\n"
                         "  return n >= 5 ? 'pass' : 'fail';\n}\n"),
        'tests/grade.test.ts': ("import { expect, it } from 'vitest';\nimport { grade, seen } from '../src/grade';\n"
                                "it('grades', () => { expect(grade(5)).toBe('pass'); expect(seen[0]).toMatch(/grade\\.ts:8:13\\)$/); });\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    grade = root / 'src/grade.ts'
    grade.write_text(grade.read_text(encoding='utf-8').replace("n >= 5 ?", "!(n < 5) ?"), encoding='utf-8', newline='\n')
    plan = json.loads(Path(_prepare(root)['plan']).read_text(encoding='utf-8'))
    assert [point['fn'] for entry in plan['files'].values() for point in entry['points']] == ['grade'], plan
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'Tests  3 passed (3)' in text, text

@pytest.mark.parametrize('pool', ['forks', 'threads'])
def test_the_observations_folder_reaches_every_worker_and_its_map_checks_join_the_block(vitest_home, pool):
    # globalSetup sets FLOWGUARD_VITEST_OBS before vitest starts a worker of either pool; a test there (here one that
    # stands in for the static test) writes into that folder, and the block after the summary prints what it saved.
    from flowguard.intent.signals import Line, last_run
    root = vitest_home / f'observed-{pool}'
    saved = last_run([Line('red', 'pair:Order.total>Order.tax', 'shop/orders.ts:save',
                           'together Order.total: shop/orders.ts:save writes Order.total without Order.tax',
                           'also write Order.tax in save', ('shop/orders.ts:save',))],
                     0, scope='repo', run='check --static', stamp=0, baseline='0' * 40, kind='task', title='FlowGuard',
                     seconds=0.5)
    _commit(root, {
        'package.json': '{"name":"observed","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/a.ts': '// flowguard: same LIMIT\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {over} from '../src/a'; it('real',()=>expect(over(4)).toBe(true));\n",
        'tests/static.test.ts': '''
            import { expect, it } from 'vitest';
            import fs from 'node:fs';
            import path from 'node:path';
            it('saves its map checks where the report reads them', () => {
              const folder = process.env.FLOWGUARD_VITEST_OBS;
              expect(fs.statSync(folder).isDirectory()).toBe(true);
              fs.writeFileSync(path.join(folder, 'static.json'), @SAVED@);
            });
        '''.replace('@SAVED@', json.dumps(json.dumps(saved))),
    })
    assert _flowguard(root, 'init')[0] == 0
    (root / 'flowguard.static.test.mjs').unlink()       # tests/static.test.ts saves the map checks instead
    _commit(root, message='wired')
    other = root / 'src/b.ts'
    other.write_text(other.read_text().replace('x > 3', 'x >= 3'))
    code, text = _vitest(root, vitest_home, f'--pool={pool}')
    assert code == 1 and re.search(r'Tests +1 failed \| 2 passed \(3\)', text), text      # only the session test fails
    headline, *reds = _block(text)
    assert ': 2 red;' in headline, text
    copy_red = ('red: same LIMIT: on x=3: src/a.ts:over returns false, src/b.ts:enough returns true -> '
                'decide which copy is right, then make the other agree')
    pair_red = ('red: together Order.total: shop/orders.ts:save writes Order.total without Order.tax '
                '-> also write Order.tax in save')
    assert reds == [copy_red.replace('src/', ''), pair_red.replace('shop/', '')], text
    shown = _cli_fixture.last(root)
    assert all(line in shown.splitlines() for line in (copy_red, pair_red)), shown
    assert 'Error: FlowGuard: 1 red, see the FlowGuard block at the end' in text, text


def test_a_build_and_the_dev_server_never_load_flowguard_only_a_vitest_run_does(vitest_home):
    # R85: FlowGuard never changes the maintained software. The vite config that vitest reads is also the one
    # `vite build` and the dev server read: outside vitest no plugin applies, no Python starts and the code served
    # or bundled is the project's own, also with no FlowGuard installed and with a flowguard.vitest.mjs of an
    # older init (no VITEST check of its own). Review of 4.3: VITEST alone does not say that: a build or server that
    # a test or a global setup starts inside a vitest run, and a `vite build` child that inherits VITEST, read the
    # same config, and got the plugin (`globalThis.__flowguard_vitest_runtime__.wrap(...)` in their bundle). Only
    # vitest's own servers apply it, and the generated wrapper starts no Python in a vitest worker.
    root = vitest_home / 'built'
    _commit(root, {
        'package.json': '{"name":"built","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'vite.config.mjs': ("import { defineConfig } from 'vite';\n\nexport default defineConfig({\n  plugins: [],\n"
                            "  build: { lib: { entry: 'src/grade.ts', formats: ['es'], fileName: 'grade' } },\n"
                            "  test: { globalSetup: ['./tests/serve.setup.mjs'] },\n});\n"),
        'src/grade.ts': '// flowguard: same PASS_MARK\nexport function grade(n: number): string {\n  return n >= 5 ? "pass" : "fail";\n}\n',
        'src/mark.ts': '// flowguard: same PASS_MARK\nexport function passed(n: number): boolean {\n  return n >= 5;\n}\n',
        'tests/grade.test.ts': ("import { expect, it } from 'vitest';\nimport { grade } from '../src/grade';\n"
                                "it('grades', () => expect(grade(5)).toBe('pass'));\n"),
        # a dev server a global setup starts in vitest's own process (VITEST set, no worker)
        'tests/serve.setup.mjs': '''
            import fs from 'node:fs';
            import { createServer } from 'vite';
            export async function setup() {
              const server = await createServer({ root: process.cwd(), logLevel: 'silent', server: { middlewareMode: true, hmr: false, ws: false } });
              const served = await server.transformRequest('/src/grade.ts');
              await server.close();
              fs.writeFileSync('served-by-setup.js', served.code);
            }
        ''',
        # a build and a server a test starts in its worker, a `vite build` it starts as a child, and the wrapper there
        'tests/inside.test.ts': '''
            import { expect, it } from 'vitest';
            import { spawnSync } from 'node:child_process';
            import fs from 'node:fs';
            import { createRequire } from 'node:module';
            import path from 'node:path';
            import { build, createServer } from 'vite';

            const root = process.cwd();
            it('builds the project as it is', async () => {
              const result: any = await build({ root, logLevel: 'silent', build: { write: false } });
              const code = [result].flat().flatMap((item: any) => item.output).map((chunk: any) => chunk.code ?? '').join('\\n');
              expect(code).toContain('pass');
              expect(code).not.toContain('__flowguard');
            });
            it('serves the project as it is', async () => {
              const server = await createServer({ root, logLevel: 'silent', server: { middlewareMode: true, hmr: false, ws: false } });
              const served = await server.transformRequest('/src/grade.ts');
              await server.close();
              expect(served!.code).toContain('function grade');
              expect(served!.code).not.toContain('__flowguard');
            });
            it('a vite build it starts bundles the project as it is', () => {
              const vite = path.join(path.dirname(createRequire(import.meta.url).resolve('vite/package.json')), 'bin/vite.js');
              const run = spawnSync(process.execPath, [vite, 'build', '--outDir', 'dist-child', '--logLevel', 'silent'], { cwd: root, encoding: 'utf8' });
              expect(run.status, run.stdout + run.stderr).toBe(0);
              const files = fs.readdirSync(path.join(root, 'dist-child'), { recursive: true }).map(String).filter((name) => /\\.m?js$/.test(name));
              const bundle = files.map((name) => fs.readFileSync(path.join(root, 'dist-child', name), 'utf8')).join('');
              expect(bundle).toContain('pass');
              expect(bundle).not.toContain('__flowguard');
            });
            it('the generated wrapper starts nothing in a worker', async () => {
              const { default: flowguard } = await import('../flowguard.vitest.mjs');
              expect(await flowguard()).toBe(null);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    grade = root / 'src/grade.ts'
    grade.write_text(grade.read_text(encoding='utf-8').replace('n >= 5 ?', '!(n < 5) ?'), encoding='utf-8', newline='\n')
    assert _prepare(root)['status'] == 'on'  # a vitest run would record grade
    vite = vitest_home / 'node_modules/vite/bin/vite.js'
    assert vite.is_file(), 'vite comes with vitest'
    dev = ("const { createServer } = await import('vite');"
           "const server = await createServer({ root: process.cwd(), logLevel: 'silent', server: { middlewareMode: true } });"
           "const result = await server.transformRequest('/src/grade.ts'); await server.close();"
           "process.stdout.write(result.code);")
    wrapper = root / 'flowguard.vitest.mjs'
    current = wrapper.read_text(encoding='utf-8')
    older = current.replace('  if (!process.env.VITEST || process.env.VITEST_WORKER_ID) return null;\n', '')
    assert older != current
    plain = {key: item for key, item in _environment().items() if key not in ('VITEST', 'TEST', 'VITEST_WORKER_ID', 'VITEST_POOL_ID')}
    vitest_env, worker_env = dict(VITEST='true', TEST='true'), dict(VITEST='true', TEST='true', VITEST_WORKER_ID='1', VITEST_POOL_ID='1')
    for index, (label, text, python, extra) in enumerate((
            ('current', current, sys.executable, {}), ('current, no FlowGuard', current, str(root / 'no-python'), {}),
            ('older init', older, sys.executable, {}),
            # a child process of vitest, which inherits VITEST, and of one of its workers
            ('current, VITEST set', current, sys.executable, vitest_env), ('older init, VITEST set', older, sys.executable, vitest_env),
            ("current, a worker's child", current, sys.executable, worker_env))):
        wrapper.write_text(text, encoding='utf-8', newline='\n')
        env = dict(plain, FLOWGUARD_PYTHON=python, **extra)
        built = subprocess.run([_tool('node'), str(vite), 'build', '--outDir', f'dist-{index}'], cwd=root,
                               capture_output=True, encoding='utf-8', timeout=600, env=env)
        assert built.returncode == 0, (label, built.stdout + built.stderr)
        bundle = ''.join(path.read_text(encoding='utf-8') for path in (root / f'dist-{index}').rglob('*.*js'))
        assert '"pass"' in bundle and '__flowguard' not in bundle and '__fg_rt' not in bundle, (label, bundle)
        served = subprocess.run([_tool('node'), '--input-type=module', '-e', dev], cwd=root, capture_output=True,
                                encoding='utf-8', timeout=600, env=env)
        assert served.returncode == 0, (label, served.stdout + served.stderr)
        assert 'function grade' in served.stdout and '__flowguard' not in served.stdout, (label, served.stdout)
    wrapper.write_text(current, encoding='utf-8', newline='\n')
    code, text = _vitest(root, vitest_home)  # the same config in a vitest run: FlowGuard records and reports
    assert code == 0 and re.search(r'Tests +7 passed \(7\)', text) and _block(text)[0].startswith('FlowGuard '), text
    served = (root / 'served-by-setup.js').read_text(encoding='utf-8')
    assert 'function grade' in served and '__flowguard' not in served, served


def test_a_project_where_flowguard_is_not_installed_runs_its_tests_as_without_it(vitest_home):
    # R85: Planning Tool's tests did not start on a machine without FlowGuard: the vitest config's wiring threw, and the
    # static test failed. There, the run gets no plugin and one notice, the static test is skipped with the reason,
    # and the project's own tests give the results they give without FlowGuard. With FLOWGUARD_PYTHON set, that
    # interpreter must import flowguard (the R85 build test above runs that case).
    root = vitest_home / 'not-installed'
    _commit(root, {
        'package.json': '{"name":"not-installed","private":true,"type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/grade.ts': "// flowguard: same GRADE\nexport function grade(n: number) { return n >= 5 ? 'pass' : 'fail'; }\n",
        'tests/grade.test.ts': "import {it,expect} from 'vitest'; import {grade} from '../src/grade';\n"
                               "it('grades', () => expect(grade(6)).toBe('pass'));\n",
    })
    assert _flowguard(root, 'init')[0] == 0
    assert (root / 'flowguard.static.test.mjs').is_file()
    _commit(root, message='wired')
    (root / '.flowguard/cache/python').unlink(missing_ok=True)
    bare = root.parent / 'not-installed-bin'
    bare.mkdir(exist_ok=True)
    for name in ('python3', 'python'):
        (bare / name).write_text('#!/bin/sh\necho "ModuleNotFoundError: No module named \'flowguard\'" >&2\nexit 1\n')
        (bare / name).chmod(0o755)
    env = {key: item for key, item in _environment().items() if key not in ('FLOWGUARD_PYTHON', 'PYTHONPATH')}
    env['PATH'] = str(bare) + os.pathsep + os.path.dirname(_tool('node'))
    run = subprocess.run([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run'], cwd=root,
                         capture_output=True, encoding='utf-8', timeout=600, env=env)
    text = display_text(ANSI.sub('', run.stderr + run.stdout))
    assert run.returncode == 0 and re.search(r'Tests +1 passed \| 1 skipped \(2\)', text), text
    assert 'FlowGuard is not installed here, so this vitest run has no FlowGuard checks' in text, text
    assert not TITLE.search(text), text


def test_vitest_names_an_unrelated_flowguard_package_without_running_it(vitest_home):
    root = _commit(vitest_home / 'unrelated-package', {
        'package.json': '{"name":"origin-fixture","private":true,"type":"module","scripts":{"test":"vitest run"},'
                        '"devDependencies":{"vitest":"' + VITEST + '"}}',
        'tests/ordinary.test.ts': "import {it,expect} from 'vitest'; it('ordinary', () => expect(2 + 2).toBe(4));\n",
        'static-only.config.mjs': 'export default {};\n',
    })
    assert _flowguard(root, 'init')[0] == 0
    assert (root / 'flowguard.static.test.mjs').is_file() and (root / 'flowguard.vitest.mjs').is_file()
    _commit(root, message='enable project checks')
    foreign = root.parent / 'unrelated-package-python'
    marker = foreign / 'foreign-imported'
    _write(foreign, {
        'flowguard/__init__.py': '''
            from pathlib import Path
            from os import environ
            Path(environ['FG_LOOKUP_TEST_MARKER']).write_text('the unrelated module ran')
            __version__ = '6.2.0'
        ''',
        'flowguard/__main__.py': 'print("6.2.0")\n',
    })
    base = _environment()
    env = dict(base, PYTHONPATH=os.pathsep.join((str(foreign), base['PYTHONPATH'])), FG_LOOKUP_TEST_MARKER=str(marker))
    command = [_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run']

    def run(arguments, environment):
        result = subprocess.run([*command, *arguments], cwd=root, capture_output=True, encoding='utf-8',
                                timeout=180, env=environment)
        text = display_text(ANSI.sub('', result.stderr + result.stdout))
        assert not marker.exists(), text
        return result.returncode, text

    def wrong_package(text):
        assert 'a different package named flowguard was found' in text, text
        assert 'unrelated-package-python' in text and 'https://github.com/liuyingxuvka/FlowGuard' in text, text

    code, text = run([], env)
    assert code == 1 and 'FLOWGUARD_PYTHON cannot import flowguard' in text, text
    wrong_package(text)
    code, text = run(['--config', 'static-only.config.mjs'], env)
    assert code == 1 and re.search(r'Tests +1 failed \| 1 passed', text), text
    wrong_package(text)

    env.pop('FLOWGUARD_PYTHON')
    code, text = run([], env)
    assert code == 0 and re.search(r'Tests +1 passed \| 1 skipped \(2\)', text), text
    assert not TITLE.search(text), text
    wrong_package(text)

    code, text = run(['--reporter', 'verbose'], base)
    assert code == 0 and re.search(r'Tests +\d+ passed', text) and TITLE.search(text), text
    assert 'ordinary' in text and 'FlowGuard check --static' in text and 'skipped' not in text, text


ISO_WEEK = '''
    function isoWeek(date: Date): number {
      const day = date.getUTCDay() || 7;
      const thursday = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() + 4 - day));
      const start = Date.UTC(thursday.getUTCFullYear(), 0, 1);
      return Math.ceil(((thursday.getTime() - start) / 86400000 + 1) / 7);
    }
'''


def test_a_same_name_red_names_an_input_next_to_the_one_the_test_used_and_fails_a_test_case(vitest_home):
    root = vitest_home / 'weeks'
    _commit(root, {
        'package.json': '{"name": "weeks", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                        '"devDependencies": {"vitest": "' + VITEST + '"}}\n',
        'src/chart.ts': ISO_WEEK + '''
            // flowguard: same ISO_WEEKS_IN_YEAR
            export function weeksInYear(year: number): number {
              return isoWeek(new Date(Date.UTC(year, 11, 28)));
            }
        ''',
        'src/calendar.ts': ISO_WEEK + '''
            // flowguard: same ISO_WEEKS_IN_YEAR
            export function weekCount(year: number): number {
              return isoWeek(new Date(Date.UTC(year, 11, 28)));
            }
        ''',
        'tests/chart.test.ts': '''
            import { expect, it } from 'vitest';
            import { weeksInYear } from '../src/chart';

            it('counts the weeks of this year', () => {
              expect(weeksInYear(2026)).toBe(53);
            });
        ''',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    calendar = root / 'src/calendar.ts'
    calendar.write_text(calendar.read_text().replace('year, 11, 28', 'year, 11, 31'))
    run = subprocess.run([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', '--reporter=default',
                          '--reporter=json', '--outputFile.json=results.json'], cwd=root, capture_output=True, encoding='utf-8',
                         timeout=600, env=_environment())
    text = display_text(ANSI.sub('', run.stderr + run.stdout))
    # 2025 is next to the 2026 the test used (2026 itself agrees: both count 53); year=0 would be read as 1900
    red = ('red: same ISO_WEEKS_IN_YEAR: on year=2025: chart.ts:weeksInYear returns 52, calendar.ts:weekCount returns 1 '
           '-> decide which copy is right, then make the other agree')
    failed = 'FlowGuard: 1 red, see the FlowGuard block at the end'
    assert run.returncode == 1 and red in _block(text), text     # the block follows the summary
    assert f'Error: {failed}\n' in text and 'session.test.mjs:' not in text, text      # one line, no code frame of FlowGuard's
    results = json.loads((root / 'results.json').read_text(encoding='utf-8'))
    cases = {case['title']: case for result in results['testResults'] for case in result['assertionResults']}
    assert cases['counts the weeks of this year']['status'] == 'passed', cases
    session = cases['FlowGuard execution side']             # the red is a failed test case in vitest's own results
    assert session['status'] == 'failed' and session['failureMessages'] == [failed], session
    run = subprocess.run([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', '--maxWorkers=1',
                          '--reporter=default', '--reporter=json', '--outputFile.json=serial.json'], cwd=root,
                         capture_output=True, encoding='utf-8', timeout=600, env=_environment())
    text = display_text(ANSI.sub('', run.stderr + run.stdout))
    assert run.returncode == 1 and red in _block(text), text
    results = json.loads((root / 'serial.json').read_text(encoding='utf-8'))
    cases = {case['title']: case['status'] for result in results['testResults'] for case in result['assertionResults']}
    assert cases['counts the weeks of this year'] == 'passed' and 'FlowGuard execution side' not in cases, cases
    run = subprocess.run([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', 'tests'], cwd=root,
                         capture_output=True, encoding='utf-8', timeout=600, env=_environment())
    text = display_text(ANSI.sub('', run.stderr + run.stdout))     # a path filter leaves the session test out:
    assert run.returncode == 1 and red in _block(text) and 'FlowGuard execution side' not in text, text   # the teardown judges
    # ... and the static test: its map checks are not part of this run's block (D19)
    assert _cli_fixture.unchecked(root)['flowguard.static.test.mjs'] == ['map checks did not report to this vitest run'], text


def test_three_same_name_copies_are_counted_by_answer_and_the_red_leaves_the_choice(vitest_home):
    # Round 22 F1 (the Planning Tool's ISO weeks): two copies count 52 weeks in 2025, one counts 1. 4.2 told the
    # AI to change the copy the test reached, one of the two that agree, and to write a `distinct` TS cannot write.
    root = vitest_home / 'three-weeks'
    copy = '''
        // flowguard: same ISO_WEEKS_IN_YEAR
        export function %s(year: number): number {
          return isoWeek(new Date(Date.UTC(year, 11, %d)));
        }
    '''
    _commit(root, {
        'package.json': '{"name": "three-weeks", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                        '"devDependencies": {"vitest": "' + VITEST + '"}}\n',
        'src/chart.ts': ISO_WEEK + copy % ('weeksInYear', 28),
        'src/planner.ts': ISO_WEEK + copy % ('isoWeeks', 28),
        'src/calendar.ts': ISO_WEEK + copy % ('weekCount', 28),
        'tests/chart.test.ts': '''
            import { expect, it } from 'vitest';
            import { weeksInYear } from '../src/chart';

            it('counts the weeks of this year', () => {
              expect(weeksInYear(2026)).toBe(53);
            });
        ''',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    calendar = root / 'src/calendar.ts'
    calendar.write_text(calendar.read_text().replace('year, 11, 28', 'year, 11, 31'))
    code, text = _vitest(root, vitest_home)
    red = [line for line in _block(text) if line.startswith('red: ')]
    assert code == 1 and red == [
        'red: same ISO_WEEKS_IN_YEAR: on year=2025: chart.ts:weeksInYear and planner.ts:isoWeeks return 52, '
        'calendar.ts:weekCount returns 1 -> decide which copy is right, then make the others agree'], text


def test_a_run_lists_only_its_own_packages_unreached_points_one_per_place(vitest_home):
    """The web run lists the edited B_LIMIT copies no web test loaded, one per place, and never api's API_LIMIT. Since
    the review of 7.0 (U5) a module no worker that reported its tests loaded is the run's evidence that no test reached
    its function: the copies are on the uncounted `not checked in this run` line, as an edited agreement in a loaded
    module that no test entered is, no longer a not compared item."""
    root = vitest_home / 'mono'
    _commit(root, {
        'web/package.json': '{"name": "web", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                            '"devDependencies": {"vitest": "' + VITEST + '"}}\n',
        'web/src/a.ts': '// flowguard: same A_LIMIT\nexport function over(x: number): boolean {\n  return x > 3;\n}\n',
        'web/src/b.ts': '// flowguard: same B_LIMIT\nexport function under(x: number): boolean {\n  return x < 3;\n}\n',
        'web/src/c.ts': '// flowguard: same B_LIMIT\nexport function below(x: number): boolean {\n  return x < 3;\n}\n',
        'web/tests/a.test.ts': "import { expect, it } from 'vitest';\nimport { over } from '../src/a';\n\n"
                               "it('over', () => { expect(over(4)).toBe(true); });\n",
        'api/package.json': '{"name": "api", "private": true, "type": "module", "scripts": {"build": "tsc"}}\n',
        'api/src/d.ts': '// flowguard: same API_LIMIT\nexport function limit(x: number): boolean {\n  return x > 9;\n}\n',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    (root / 'web/flowguard.static.test.mjs').unlink()       # the execution side alone: the static test's lines are tested apart
    _commit(root, message='execution side only')
    code, text = _vitest(root / 'web', vitest_home)
    # R99: copies no test reaches that are as they were at the task start are an old matter, not this run's
    assert code == 0 and _block(text)[1:] == [], text
    for name in ('web/src/b.ts', 'web/src/c.ts', 'api/src/d.ts'):       # a change to each copy
        (root / name).write_text((root / name).read_text(encoding='utf-8').replace(' 3;', ' 4;').replace(' 9;', ' 8;'),
                                 encoding='utf-8')
    code, text = _vitest(root / 'web', vitest_home)
    assert code == 0, text
    assert _block(text)[1:] == [f'{signals.NOT_CHECKED}: B_LIMIT (b.ts:2) not reached by any test | B_LIMIT (c.ts:2) '
                                f'not reached by any test -> {signals.UNREACHED_STEP}'], text
    assert _cli_fixture.unchecked(root) == {}, text
    saved = [line for line in _cli_fixture.last(root).splitlines() if line.startswith(f'{signals.NOT_CHECKED}: ')]
    assert saved == [f'{signals.NOT_CHECKED}: B_LIMIT (web/src/{name}.ts:2) not reached by any test -> {signals.UNREACHED_STEP}'
                     for name in 'bc'], text
    assert 'API_LIMIT' not in text and 'api/src' not in text, text      # no web test can reach the api package


def test_each_package_keeps_its_last_run_and_a_run_killed_before_it_reports_says_so(vitest_home):
    """PTWF-3b, PTW-V2-2: Planning Tool checks web/ and api/ apart. 5.0 kept one last run: api/'s pass covered web/'s red,
    the brief said nothing of it and `show --last` named no package. A run that an outer timeout killed left the lines of
    the static test from inside it as a finished `check --static` with 0 red. Each package now has its own slot, the
    static test inside vitest keeps nothing of its own, and a run that started and never reported says so above the
    package's earlier lines."""
    import time
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    root = vitest_home / 'packages'
    files = {}
    for package in ('web', 'api'):
        files.update({
            f'{package}/package.json': '{"name": "' + package + '", "private": true, "type": "module", "scripts": {"test": "vitest run"}, '
                                       '"devDependencies": {"vitest": "' + VITEST + '"}}\n',
            f'{package}/src/a.ts': f'// flowguard: same {package.upper()}_LIMIT\nexport function over(x: number): boolean {{\n  return x > 3;\n}}\n',
            f'{package}/src/b.ts': f'// flowguard: same {package.upper()}_LIMIT\nexport function enough(x: number): boolean {{\n  return x > 3;\n}}\n',
            f'{package}/tests/a.test.ts': "import { expect, it } from 'vitest';\nimport { over } from '../src/a';\n"
                                         "import { enough } from '../src/b';\n\nit('limits', () => { expect(over(4) && enough(4)).toBe(true); });\n",
        })
    _commit(root, files)
    code, text = _flowguard(root, 'init')
    assert code == 0 and 'Generated web/flowguard.static.test.mjs' in text and 'Generated api/flowguard.static.test.mjs' in text, text
    _commit(root, message='flowguard init')
    other = root / 'web/src/b.ts'
    other.write_text(other.read_text(encoding='utf-8').replace('x > 3', 'x >= 3'), encoding='utf-8', newline='\n')
    red = ('red: same WEB_LIMIT: on x=3: web/src/a.ts:over returns false, web/src/b.ts:enough returns true -> decide which copy '
           'is right, then make the other agree')
    code, text = _vitest(root / 'web', vitest_home)
    assert code == 1 and _block(text)[1:] == [red], text
    code, text = _vitest(root / 'api', vitest_home)
    assert code == 0 and _block(text)[1:] == [], text
    code, text = _flowguard(root)
    assert text.splitlines()[-1] == '1 red in the last run of web/: python -m flowguard show --last', text
    shown = _cli_fixture.last(root).splitlines()
    heads = [line for line in shown if ' last run: ' in line]
    assert [head.rpartition(' at ')[0] for head in heads] == [f'FlowGuard {__version__} last run: vitest api/',
                                                              f'FlowGuard {__version__} last run: vitest web/'], shown
    assert red in shown and 'check --static' not in '\n'.join(shown), shown
    # a run killed while its slow test runs, after the static test inside it has saved its map checks, never reports
    _write(root, {'web/tests/slow.test.ts': "import { it } from 'vitest';\n\n"
                                            "it('slow', async () => { await new Promise((done) => setTimeout(done, 30000)); }, 60000);\n"})
    cfg = load_config(root)
    reported = report_slot(cfg, 'vitest:web')['stamp']
    # its own process group: the kill reaches vitest's workers too, as an outer timeout ends the whole run
    killed = subprocess.Popen([_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', '--maxWorkers=4'],
                              cwd=root / 'web', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_environment(),
                              **({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}))
    try:
        deadline = time.monotonic() + 120
        while not list((cfg.cache / 'vitest').glob('obs-*/static.json')) and killed.poll() is None and time.monotonic() < deadline:
            time.sleep(0.2)
        assert killed.poll() is None and list((cfg.cache / 'vitest').glob('obs-*/static.json')), 'the static test did not save'
    finally:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(killed.pid)], capture_output=True, timeout=60)
        else:
            import signal
            os.killpg(killed.pid, signal.SIGKILL)
        killed.wait(timeout=60)
    shown = _cli_fixture.last(root).splitlines()
    at = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(reported))
    web = shown.index(f'FlowGuard {__version__} last run: vitest web/ at {at}')
    assert re.fullmatch(rf'a vitest run of web/ started at [0-9: -]+ did not report; the lines below are from the run at {at}',
                        shown[web + 1]) and shown[web + 3] == red, shown
    assert 'check --static' not in '\n'.join(shown), shown          # 5.0: `FlowGuard last run: check --static at ...`, 0 red
    code, text = _flowguard(root)
    assert text.splitlines()[-1] == '1 red in the last run of web/: python -m flowguard show --last', text


def test_sealed_comparison_does_not_run_writes_or_database_clients_and_the_real_call_still_runs(vitest_home):
    root = _fees_project(vitest_home, 'effects')
    _sensor(root, 'src/effects/audited.ts', 'export function auditedFee', 'AUDITED_FEE')
    _sensor(root, 'src/effects/audited.ts', 'export function activeCount', 'ACTIVE_COUNT')
    (root / 'flowguard.static.test.mjs').unlink()       # the execution side alone: the static test's lines are tested apart
    code, text = _vitest(root, vitest_home)
    assert code == 0, text
    assert (root / 'audit.log').read_text(encoding='utf-8') == 'fee 4\n'         # only the test's own call wrote
    assert _cli_fixture.unchecked(root) == {
        'AUDITED_FEE (src/effects/audited.ts:4)': ['uses imported or mutable binding appendFileSync'],
        'ACTIVE_COUNT (src/effects/audited.ts:12)': ['uses nonliteral constant prisma']}, _cli_fixture.last(root)
    assert any(line.startswith('not compared: ') and all(name in line for name in ('AUDITED_FEE', 'ACTIVE_COUNT')) and
               '(unverified agreements or checks)' in line for line in _block(text)), text


def test_the_adapter_spells_windows_and_vite_ids_as_one_file(tmp_path):
    adapter = Path(SOURCE) / 'flowguard/adapters/vitest/index.mjs'
    script = ("import { normalize } from " + json.dumps(adapter.as_uri()) + ";\n"
              "console.log(JSON.stringify([normalize('C:\\\\Users\\\\Ann\\\\src\\\\a.ts', true), normalize('/C:/Users/Ann/src/a.ts?v=1', true),"
              " normalize('/@fs/C:/Users/Ann/src/a.ts', true), normalize('c:/users/ann/src/a.ts', true),"
              " normalize('/home/ann/src/a.ts?flowguard-baseline', false)]));\n")
    (tmp_path / 'probe.mjs').write_text(script, encoding='utf-8')
    run = subprocess.run([_tool('node'), str(tmp_path / 'probe.mjs')], capture_output=True, encoding='utf-8', timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(run.stdout) == ['c:/users/ann/src/a.ts'] * 4 + ['/home/ann/src/a.ts'], run.stdout


def test_source_only_comparison_strips_types_keeps_defaults_and_same_file_helpers(tmp_path):
    from flowguard.intent.vitest import ADAPTER, sealed_source
    source, why = sealed_source(b'''
        import './must-not-be-imported';
        const SCALE = { value: 3 } as const;
        function identity<T>(x: T): T { return x!; }
        export const fee = (x: number = 2): number =>
          (identity<number>(x) as number) * SCALE.value satisfies number;
    ''', 'src/fee.ts', 'fee')
    assert not why and 'import ' not in source, (source, why)
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')],
                         input=json.dumps([dict(source=source, fn='fee', args=[])]),
                         text=True, capture_output=True, check=True, timeout=30)
    assert json.loads(run.stdout) == [{'value': 6}], run.stdout + run.stderr


def _sealed(source, fn, args):
    from flowguard.intent.vitest import ADAPTER
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')], input=json.dumps([dict(source=source, fn=fn, args=args)]),
                         text=True, capture_output=True, check=True, timeout=30)
    [result] = json.loads(run.stdout)
    return result


# Design 4.5: a constant whose right side is built from number and string literals, signs, + - * / % ** and
# constants of the same file above it is folded with JavaScript's numbers by walking its syntax; nothing runs.
# Round 23: Planning Tool's `FTE_SHARE_FACTOR = 10 ** FTE_SHARE_DECIMALS` was "nonliteral", so roundFteShare
# was never compared and a careless change of it went unseen.
ROUND_SHARE = '\nfunction roundShare(value: number): number {\n  return Math.round(value * FTE_SHARE_FACTOR) / FTE_SHARE_FACTOR;\n}\n'


@pytest.mark.parametrize('constants', [
    'const FTE_SHARE_DECIMALS = 4;\nconst FTE_SHARE_FACTOR = 10 ** FTE_SHARE_DECIMALS;',
    'const BASE = 10;\nexport const DECIMALS = BASE - 6;\nconst FTE_SHARE_FACTOR = BASE ** (DECIMALS as number);',    # three
    'const FTE_SHARE_FACTOR = ((7 % 3) + 3) * 5000 / 2 - -0 + +0;',
    'const SECOND = 1000, DAY = 24 * 60 * 60 * SECOND;\nconst FTE_SHARE_FACTOR = DAY /* a day */ / 8640;',
])
def test_a_constant_built_from_literals_and_constants_above_it_is_folded_for_the_sealed_run(constants):
    from flowguard.intent.vitest import sealed_source
    source, why = sealed_source((constants + ROUND_SHARE).encode(), 'src/share.ts', 'roundShare')
    assert not why and 'const FTE_SHARE_FACTOR = 10000;' in source, (source, why)
    assert _sealed(source, 'roundShare', [0.01875]) == {'value': 0.0188}


def test_a_folded_constant_has_the_value_javascript_gives_it():
    from flowguard.intent.vitest import sealed_source
    source, why = sealed_source(b"const R = -7 % 3;\nconst P = 'FTE' + \"-\" + 'share\\t';\nexport function f() { return P + R; }",
                                'src/f.ts', 'f')
    assert not why and 'const R = -1;' in source, (source, why)       # Python's -7 % 3 is 2
    assert _sealed(source, 'f', []) == {'value': 'FTE-share\t-1'}


DOUBLED = "const S0 = '0123456789';\n" + ''.join(f'const S{n + 1} = S{n} + S{n};\n' for n in range(10))


@pytest.mark.parametrize('constants, reason', [
    ('const A = B + 1;\nconst B = A + 1;', 'uses A: B is not a number or text constant before it'),           # a cycle
    ('const A = 2 ** 300;', 'uses A: exponent 300 is above 64'),
    ('const A = 2 ** 64 * 2 ** 64 * 2 ** 64 * 2 ** 64 * 2;', 'uses A: result is above 2**256'),
    ('const A = 10 ** -4;', 'uses A: 10 ** -4 is not exact in floating point'),
    ('const A = 2 ** 0.5;', 'uses A: exponent 0.5 is not a whole number'),
    (DOUBLED + 'const A = S10;', 'uses A: uses S10: text is longer than 10000 characters'),
    ('const HUGE = 2 ** 300;\nconst A = HUGE / 2;', 'uses A: uses HUGE: exponent 300 is above 64'),
    ('const A = 1 / 0;', 'uses A: divides by zero'),
    ("const A = 'a' + 1;", 'uses A: cannot fold string + number'),
    ("const A = '6' * 2;", 'uses A: cannot fold string * number'),
    ('const A = 10n ** 2n;', 'uses A: cannot fold 10n'),
    ('let D = 4;\nconst A = 10 ** D;', 'uses A: D is not a number or text constant before it'),
    ('const A = 10 ** Number("4");', 'uses nonliteral constant A'),                           # a call is never run
])
def test_a_constant_that_does_not_fold_stays_not_compared_with_why(constants, reason):
    from flowguard.intent.vitest import sealed_source
    found = sealed_source((constants + '\nexport function f(x: number) { return x + A; }').encode(), 'src/f.ts', 'f')
    assert found == ('', reason), found


@pytest.mark.parametrize('body,reason', [
    ('return Date.now();', 'uses Date.now'),
    ('return new Date().getTime();', 'uses Date without arguments'),
    ('return Math.random();', 'uses Math.random'),
    ('return require("node:fs");', 'require is not defined'),
    ('return process.cwd();', 'process is not defined'),
    ('return fetch("https://example.invalid");', 'fetch is not defined'),
])
def test_source_only_comparison_has_no_modules_or_implicit_clock(body, reason):
    from flowguard.intent.vitest import ADAPTER
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')],
                         input=json.dumps([dict(source='function f() {' + body + '}', fn='f', args=[])]),
                         text=True, capture_output=True, check=True, timeout=30)
    [result] = json.loads(run.stdout)
    assert result['error']['name'] == 'ReferenceError' and reason in result['error']['message'], result


def test_records_twenty_distinct_primitive_calls_without_removing_its_wrapper(vitest_home):
    root = vitest_home / 'record-limit'
    _commit(root, {
        'package.json': '{"name":"record-limit","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            let calls = 0;
            // flowguard: same SAMPLE
            export function sample(n: number) { calls++; return n + 1; }
            export function callCount() { return calls; }
        ''',
        'tests/app.test.ts': '''
            import {it,expect} from 'vitest';
            import fs from 'node:fs';
            import path from 'node:path';
            import * as app from '../src/sample';
            it('records actual calls only, with the stated cap', () => {
              const before = app.sample;
              for (let i=0; i<25; i++) expect(app.sample(0)).toBe(1);
              for (let i=0; i<21; i++) expect(app.sample(i)).toBe(i+1);
              expect(app.sample).toBe(before);
              expect(before(30)).toBe(31);
              expect(app.callCount()).toBe(47);
              const dir = process.env.FLOWGUARD_VITEST_OBS;
              const records = fs.readdirSync(dir).filter(n=>n.endsWith('.jsonl')).flatMap(n=>
                fs.readFileSync(path.join(dir,n),'utf8').trim().split('\\n').filter(Boolean).map(JSON.parse));
              const calls = records.filter(r=>r.id?.endsWith(':sample') && 'args' in r);
              expect(calls).toHaveLength(20);
              expect(calls.map(r=>r.args[0])).toEqual(Array.from({length:20},(_,i)=>i));
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='recording fixture')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and _cli_fixture.unchecked(root)['SAMPLE (src/sample.ts:3)'] == [
        'uses imported or mutable binding calls', signals.UNTOUCHED_COMPARISON], text


def test_copies_whose_recording_stopped_at_twenty_inputs_are_never_summarised_as_agreeing(vitest_home):
    """Review of the U5 merge (B2), as pytest's `Runtime.full`: the FORMATTED copies agree on every input but 'zz',
    where the edited right copy answers otherwise. Below the cap the summary counts every call whose arguments are no
    JSON data (two of the left copy, one of the right). Such a call takes none of a function's twenty distinct inputs:
    after twenty-five of them a disagreeing input is still recorded, and red. Once twenty distinct inputs of the left
    copy are recorded, its later calls are neither recorded nor counted: the copies were summarised as agreeing on 21
    inputs with 3 calls not recorded, while six had been and the copies disagreed on 'zz', called after the cap. Now
    nothing says they agree, and each copy keeps its not compared item."""
    root = vitest_home / 'recording-stopped'
    source = """
        // flowguard: same FORMATTED
        export function label(value: unknown) {
          if (typeof value !== 'string') return null;
          return value.toLowerCase();
        }
    """
    left = lambda body: ("import { it } from 'vitest';\nimport { label } from '../left/label';\n"
                         "it('formats the first labels', () => {\n" + body + "});\n")
    refused = lambda count: '  label(undefined);\n' * count
    strings = lambda count: ''.join(f"  label('a{index}');\n" for index in range(count))
    _commit(root, {
        'package.json': '{"name":"recording-stopped","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'left/label.ts': source,
        'right/label.ts': source,
        'tests/left.test.ts': left(refused(2) + strings(4)),
        'tests/right.test.ts': ("import { expect, it } from 'vitest';\nimport { label } from '../right/label';\n"
                                "it('formats the second label', () => {\n  expect(label('B')).toBe('b');\n"
                                "  expect(label(undefined)).toBe(null);\n});\n"),
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    _write(root, {'right/label.ts': source.replace('return value.toLowerCase();',
                                                   "if (value === 'zz') return 'other';\n  return value.toLowerCase();")})
    code, text = _vitest(root, vitest_home)
    shown = _cli_fixture.last(root)
    assert code == 0 and shown.count('FORMATTED: compared on 5 inputs: agree; 3 calls not recorded (non-JSON arguments)') == 1, shown
    assert not any(subject.startswith('FORMATTED') for subject in _cli_fixture.unchecked(root)), shown

    _write(root, {'tests/left.test.ts': left(refused(25) + strings(4) + "  label('zz');\n")})
    code, text = _vitest(root, vitest_home)
    assert code == 1 and "red: same FORMATTED: on value='zz': left/label.ts:label returns 'zz', right/label.ts:label " \
                         "returns 'other' -> decide which copy is right, then make the other agree" in _block(text), text

    _write(root, {'tests/left.test.ts': left(refused(2) + strings(20) + refused(3) + "  label('zz');\n")})
    code, text = _vitest(root, vitest_home)
    shown = _cli_fixture.last(root)
    assert code == 0 and 'FORMATTED: compared on' not in shown, shown
    unchecked = _cli_fixture.unchecked(root)
    reason = 'only JSON data arguments and results are recorded'
    assert unchecked['FORMATTED (left/label.ts:2)'] == [reason, signals.UNTOUCHED_COMPARISON], shown
    assert unchecked['FORMATTED (right/label.ts:2)'] == [reason], shown


def test_a_recursive_copy_whose_outer_call_returns_after_twenty_inputs_is_not_said_to_agree(vitest_home):
    """Review of the 7.0 candidate: the recorder wraps a copy's own recursive calls too. depth(25) enters every level
    while fewer than twenty inputs are recorded; on the way back inputs 0 to 19 are recorded and the outer calls, the
    test's own among them, returned after the cap and were dropped without a word. The new copies, which answer
    apart only at 25 (written 5 * 5, so no number of theirs is compared there), were said to agree on every
    compared input. Now those calls stop the recording as a call made
    after the cap does, and the comparison note gives no agreement."""
    root = vitest_home / 'recursive-cap'
    _commit(root, {
        'package.json': '{"name":"recursive-cap","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'README.md': 'fixture\n',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    left = "// flowguard: same DEPTH\nexport function depth(n: number): number {\n  return n <= 0 ? 0 : 1 + depth(n - 1);\n}\n"
    _write(root, {
        'left/depth.ts': left,
        'right/depth.ts': left.replace('1 + depth', '(n === 5 * 5 ? 2 : 1) + depth'),
        'tests/depth.test.ts': ("import { it } from 'vitest';\nimport { depth as left } from '../left/depth';\n"
                                "import { depth as right } from '../right/depth';\n"
                                "it('measures the depth', () => {\n  left(25);\n  right(25);\n});\n"),
    })
    code, text = _vitest(root, vitest_home)
    shown = _cli_fixture.last(root)
    notes = [line for line in shown.splitlines() if 'same DEPTH compared on' in line]
    assert code == 0 and len(notes) == 1, text + shown
    note, = notes
    assert note.endswith("a copy's recording stopped at 20 inputs, its later calls not compared"), shown
    assert 'agree' not in note, shown


def test_nonprimitive_arguments_are_untouched_and_the_real_value_is_returned(vitest_home):
    root = vitest_home / 'primitive-only'
    _commit(root, {
        'package.json': '{"name":"primitive-only","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            // flowguard: same IDENTITY
            export function identity(value: unknown) { return value; }
        ''',
        'tests/app.test.ts': '''
            import {it,expect} from 'vitest';
            import {identity} from '../src/sample';
            it('does not inspect an object or proxy', () => {
              let touches = 0;
              const object = { get value() { touches++; return 2; }, toJSON() { touches++; return 2; } };
              const proxy = new Proxy(object, { get() { touches++; throw new Error('read proxy'); },
                ownKeys() { touches++; throw new Error('reflect proxy'); },
                getPrototypeOf() { touches++; throw new Error('read prototype'); } });
              expect(identity(proxy)).toBe(proxy);
              expect(identity(object)).toBe(object);
              expect(touches).toBe(0);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='nonprimitive recording fixture')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and _cli_fixture.unchecked(root)['IDENTITY (src/sample.ts:2)'] == [
        'only JSON data arguments and results are recorded', signals.UNTOUCHED_COMPARISON], text


def test_a_recorded_function_keeps_its_properties_prototype_constructor_and_source_text(vitest_home):
    # R85, review of 4.3: the recorder copied only name and length, so a property set with Object.assign(f, ...) or
    # `(f as any).x = ...` (which the mutable-binding guard does not see) was gone in the project's own tests, which
    # failed only with FlowGuard. The recorded function is the project's function in every respect but its calls.
    root = vitest_home / 'properties'
    _commit(root, {
        'package.json': '{"name":"properties","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/greet.ts': '''
            // flowguard: same GREET
            export function greet(name: string): string {
              return 'hi ' + name;
            }
            Object.assign(greet, { prefix: 'hi' });

            // flowguard: same SHOUT
            export function shout(name: string): string {
              return name.toUpperCase();
            }
            (shout as any).level = 2;

            // flowguard: same POINT
            export function Point(this: any, x: number) {
              this.x = x;
            }
            Object.assign(Point.prototype, { double(this: any) { return this.x * 2; } });
        ''',
        'tests/greet.test.ts': '''
            import { it, expect } from 'vitest';
            import { greet, shout, Point } from '../src/greet';
            it('keeps properties', () => {
              expect(greet('a')).toBe('hi a');
              expect((greet as any).prefix).toBe('hi');
              expect(shout('a')).toBe('A');
              shout('a ');
              expect((shout as any).level).toBe(2);
              (greet as any).later = 3;
              expect((greet as any).later).toBe(3);
              expect([greet.name, greet.length]).toEqual(['greet', 1]);
            });
            it('keeps the prototype and new', () => {
              const point = new (Point as any)(2);
              expect(point.double()).toBe(4);
              expect(point instanceof (Point as any)).toBe(true);
              expect(Object.getPrototypeOf(point)).toBe((Point as any).prototype);
            });
            it('keeps the source text', () => {
              for (const text of [greet.toString(), String(greet), `${greet}`]) expect(text.startsWith('function greet(')).toBe(true);
              expect(greet.toString.call(shout).startsWith('function shout(')).toBe(true);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    greet = root / 'src/greet.ts'
    greet.write_text(greet.read_text(encoding='utf-8').replace("'hi ' + name;", "'hi ' + name.trim();")
                     .replace('name.toUpperCase();', 'name.trim().toUpperCase();').replace('this.x = x;', 'this.x = x + 0;'),
                     encoding='utf-8', newline='\n')
    plan = json.loads(Path(_prepare(root)['plan']).read_text(encoding='utf-8'))
    assert sorted(point['fn'] for entry in plan['files'].values() for point in entry['points'] if point['recordable']) == \
        ['Point', 'greet', 'shout'], plan
    code, text = _vitest(root, vitest_home)
    assert code == 0 and re.search(r'Tests +5 passed \(5\)', text), text      # three of the project's, two of FlowGuard
    # the calls were recorded through the same functions
    assert "changed: shout (greet.ts:8): (name='a ') was 'A ', now 'A'; 1/2 inputs differ -> if you meant it, say so" in _block(text), text


def _judged(root, records, package=None, **options):
    """(result, lines) of one vitest run in `root` judged on `records` (`vitest.judge`): every line it gives the block
    (`vitest.delivered`), before the budget."""
    from flowguard.intent.config import load_config
    from flowguard.intent.vitest import delivered, judge
    data = json.loads(Path(_prepare(root)['plan']).read_text())
    result = judge(load_config(root), data, records, package, **options)
    return result, delivered(result)[0]


def _copies(result):
    """The same-name findings of a judged run."""
    return [issue for issue in result['delivery']['issues'] if issue.family == 'same']


def _said(lines, name):
    """(kind, text) of the lines of one finding."""
    return [(line.kind, line.text) for line in lines if line.name == name]


def _reasons(lines):
    """{what: reasons} of the not compared lines."""
    return {line.text: signals.not_compared_details(line.detail)[2] for line in lines if line.kind == 'not compared'}


POSITIVE_RULE = '''
    from flowguard.intent import rule
    @rule('POSITIVE', decides='positive count', fields={'x': int}, anchor='COUNT', source='assumed: positive counts')
    def positive(x):
        return x > 0 if x >= 0 else None
'''


def test_one_web_binding_gets_one_judgement_across_pytest_and_vitest(vitest_home):
    root = vitest_home / 'both'
    _commit(root, {
        'package.json': '{"name":"both","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/count.ts': '// flowguard: same COUNT\nexport function positive(x: number) { return x >= 0; }\n',
        'tests/intent/count.py': POSITIVE_RULE,
        'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\n',
        'tests/count.test.ts': '''
            import { expect, it } from 'vitest';
            import { positive } from '../src/count';
            it('checks the return type', () => expect(typeof positive(0)).toBe('boolean'));
        ''',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0 and 'Generated flowguard.vitest.mjs' in text, text
    assert 'sentinel(request.config)' in (root / 'tests/test_flowguard_intent.py').read_text(encoding='utf-8')
    _commit(root, message='wire both runners')
    code, text = _flowguard(root, 'check', '--all')
    assert code == 0 and text.count("the project's Vitest run with the FlowGuard adapter checks it") == 1, text
    assert 'rule POSITIVE (count.ts:positive)' in text and 'is not Python' not in text, text
    code, text = _vitest(root, vitest_home)
    assert code == 1, text
    red = [line for line in _block(text) if line.startswith('red:')]
    assert len(red) == 1 and 'rule POSITIVE: x=0: rule false, code true at count.ts:positive' in red[0], text
    _write(root, {'src/count.ts': '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n'})
    code, text = _vitest(root, vitest_home)
    assert code == 0 and not any(line.startswith('red:') for line in _block(text)), text


def test_vitest_rule_checks_only_calls_recorded_at_its_own_function(tmp_path):
    source = '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n'
    _commit(tmp_path, {'web/a.ts': source, 'api/b.ts': source, 'tests/intent/count.py': POSITIVE_RULE})
    _write(tmp_path, {'api/b.ts': source.replace('x > 0', 'x >= 0')})
    a, b = 'typescript/web/a.ts:positive', 'typescript/api/b.ts:positive'
    first = dict(id=a, args=[0], result=False)
    # A test of a supplies zero to the copy comparison. No test called b.
    result, lines = _judged(tmp_path, [first], function_tests={b: []})
    assert _copies(result)[0].fresh and not _said(lines, 'rule:POSITIVE'), lines
    assert result['checked_rules'] == {('rule:POSITIVE', a)}
    missed, = [line for line in lines if line.kind == signals.NOT_CHECKED]
    assert missed.function == b and 'the home of rule POSITIVE' in missed.detail, lines
    result, lines = _judged(tmp_path, [first], tmp_path / 'web', tests_ran=True)
    assert result['checked_rules'] == {('rule:POSITIVE', a)}
    assert not any(line.kind == signals.NOT_CHECKED for line in lines) and not _said(lines, 'rule:POSITIVE'), lines
    # Both functions were called, but only a was called at zero.
    result, lines = _judged(tmp_path, [first, dict(id=b, args=[1], result=True)])
    assert not _said(lines, 'rule:POSITIVE') and result['checked_rules'] == {('rule:POSITIVE', a), ('rule:POSITIVE', b)}
    _, lines = _judged(tmp_path, [first, dict(id=b, args=[0], result=True)])
    assert _said(lines, 'rule:POSITIVE') == [('red', 'rule POSITIVE: x=0: rule false, code true at api/b.ts:positive')], lines


def test_vitest_rule_never_borrows_a_return_value_from_replay(tmp_path):
    _commit(tmp_path, {'src/count.ts': '// flowguard: same COUNT\nexport function positive(x: number) { return x >= 0; }\n',
                       'tests/intent/count.py': POSITIVE_RULE})
    target = 'typescript/src/count.ts:positive'
    # The recorded answer at zero differs from a sealed call. The other calls left no usable answer.
    records = [dict(id=target, args=[0], result=False), dict(id=target, args=[1], raised=True),
               dict(id=target, args=[2]), dict(id=target, args=['3'], result=True)]
    _, lines = _judged(tmp_path, records)
    assert not _said(lines, 'rule:POSITIVE'), lines
    reasons = ' '.join(_reasons(lines)['rule POSITIVE'])
    assert 'raised' in reasons and 'no recorded result' in reasons and 'inputs' in reasons, lines
    result, lines = _judged(tmp_path, [dict(id=target, args=[0], raised=True)])
    assert not result['checked_rules'] and not _said(lines, 'rule:POSITIVE'), lines
    assert 'raised' in ' '.join(_reasons(lines)['rule POSITIVE']), lines
    # Null is an actual return value.
    _, lines = _judged(tmp_path, [dict(id=target, args=[1], result=None)])
    assert _said(lines, 'rule:POSITIVE') == [('red', 'rule POSITIVE: x=1: rule true, code null at src/count.ts:positive')], lines


def test_vitest_rule_needs_a_call_in_its_domain_and_a_recordable_function(tmp_path):
    source = '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n'
    _commit(tmp_path, {'src/count.ts': source, 'tests/intent/count.py': POSITIVE_RULE})
    target = 'typescript/src/count.ts:positive'
    result, lines = _judged(tmp_path, [dict(id=target, args=[-1], result=False)])
    assert not result['checked_rules'] and 'rule POSITIVE' in _reasons(lines), lines
    _write(tmp_path, {'src/count.ts': source.replace('x > 0', 'x >= 0')})
    result, lines = _judged(tmp_path, [], tests_ran=True, function_tests={target: ['tests/count.test.ts::calls it']})
    assert not result['checked_rules'] and not any(line.kind == signals.NOT_CHECKED for line in lines), lines
    assert 'no recorded result' in ' '.join(_reasons(lines)['rule POSITIVE']), lines
    assert not any(signals.UNREACHED in reasons for reasons in _reasons(lines).values()), lines
    _write(tmp_path, {'src/count.ts': source.replace('function', 'async function')})
    result, lines = _judged(tmp_path, [], tests_ran=True)
    assert not result['checked_rules'] and not any(line.kind == signals.NOT_CHECKED for line in lines), lines
    assert 'is async' in _reasons(lines)['COUNT (src/count.ts:2)'], lines


def test_vitest_rule_requires_the_inputs_of_every_rule_for_the_decision(tmp_path):
    source = '// flowguard: same COUNT\nexport function positive(x: number, flag: boolean) { return x > 0; }\n'
    rules = POSITIVE_RULE + '''
    @rule('NEGATIVE', decides='positive count', fields={'x': int, 'flag': bool}, source='assumed: flag for negatives')
    def negative(x, flag):
        return flag if x < 0 else None
    '''
    _commit(tmp_path, {'src/count.ts': source, 'tests/intent/count.py': rules})
    target = 'typescript/src/count.ts:positive'
    # Neither call exposes a boolean flag. Judging the first predicate alone would give a false red.
    result, lines = _judged(tmp_path, [dict(id=target, args=[1], result=False), dict(id=target, args=[1, 1], result=False)])
    assert not result['checked_rules'] and not _said(lines, 'rule:POSITIVE'), lines
    assert 'flag' in ' '.join(_reasons(lines)['rule POSITIVE']), lines
    # Only the other predicate decides this input.
    _, lines = _judged(tmp_path, [dict(id=target, args=[-1, True], result=False)])
    assert _said(lines, 'rule:POSITIVE') == [
        ('red', 'rule POSITIVE: flag=true x=-1: rule true, code false at src/count.ts:positive')], lines


def test_vitest_rule_without_calls_tracks_declaration_changes_in_its_package(tmp_path):
    source = '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n'
    _commit(tmp_path, {'web/a.ts': source, 'api/b.ts': source})
    rule = 'tests/intent/count.py'
    package = tmp_path / 'web'
    _write(tmp_path, {rule: POSITIVE_RULE})
    result, lines = _judged(tmp_path, [], package, tests_ran=True)
    assert not result['checked_rules'] and not any(line.kind == signals.NOT_CHECKED for line in lines), lines
    assert _reasons(lines)['rule POSITIVE'] == ('no comparable observation of COUNT (web/a.ts:positive)',), lines
    _commit(tmp_path, message='declare positive')
    _, lines = _judged(tmp_path, [], package, tests_ran=True)
    assert not lines, lines
    _write(tmp_path, {rule: POSITIVE_RULE + '    # Layout only.\n'})
    _, lines = _judged(tmp_path, [], package, tests_ran=True)
    assert not lines, lines
    _write(tmp_path, {rule: POSITIVE_RULE.replace('x > 0', 'x > 1')})
    _, lines = _judged(tmp_path, [], package, tests_ran=True)
    assert _reasons(lines)['rule POSITIVE'] == ('no comparable observation of COUNT (web/a.ts:positive)',), lines


def test_vitest_rule_with_invalid_source_reports_the_load_error(tmp_path):
    source = '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n'
    _commit(tmp_path, {'src/count.ts': source,
                       'tests/intent/count.py': POSITIVE_RULE.replace('assumed: positive counts', 'bad source')})
    result, lines = _judged(tmp_path, [dict(id='typescript/src/count.ts:positive', args=[0], result=True)])
    assert not result['checked_rules'] and not _said(lines, 'rule:POSITIVE'), lines
    error, = [line for line in lines if line.kind == 'red']
    assert error.text.startswith('load tests/intent/count.py:2: POSITIVE: source needs'), lines


def test_vitest_replaces_only_static_rule_notices_for_its_planned_homes(tmp_path):
    rule = 'tests/intent/count.py'
    source = '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n'
    other = POSITIVE_RULE.replace('POSITIVE', 'OTHER').replace('COUNT', 'PYTHON').replace('positive', 'other')
    _commit(tmp_path, {'web/a.ts': source, 'app.py': '# flowguard: same PYTHON\ndef other(x: int):\n    return x > 0\n',
                       rule: POSITIVE_RULE, 'tests/intent/other.py': other})
    plan = _prepare(tmp_path)['plan']
    _write(tmp_path, {rule: POSITIVE_RULE.replace('x > 0', 'x > 1'), 'tests/intent/other.py': other.replace('x > 0', 'x > 1')})
    notices = [signals.Line(signals.NOT_CHECKED, f'rule:{name}', text=f'rule {name} ({file}:3)', places=(f'{file}:3',))
               for name, file in [('POSITIVE', rule), ('OTHER', 'tests/intent/other.py')]]
    static = signals.last_run(notices, signals.Ignored(0, ()), scope='repo', run='check --static', stamp=0,
                              baseline=_git(tmp_path, 'rev-parse', 'HEAD').strip(), kind='HEAD', title='FlowGuard', seconds=0)
    code, text = _report(tmp_path, plan, package='web', static=static,
                         records=[dict(id='typescript/web/a.ts:positive', args=[2], result=True)])
    assert code == 0 and 'not checked in this run: rule OTHER' in text, text
    assert 'not checked in this run: rule POSITIVE' not in text, text
    mixed = POSITIVE_RULE.replace("anchor='COUNT'", "anchor=('COUNT', 'PYTHON')")
    _write(tmp_path, {rule: mixed})
    for records in ([], [dict(id='typescript/web/a.ts:positive', args=[2], result=True)]):
        code, text = _report(tmp_path, plan, package='web', static=static, records=records)
        assert code == 0 and 'rule POSITIVE (count.py:3)' in text and 'rule OTHER' in text, text


def test_vitest_cannot_treat_a_scenario_as_a_direct_function_call(tmp_path):
    from flowguard.intent.loader import load
    _commit(tmp_path, {
        'src/count.ts': '// flowguard: same COUNT\nexport function positive(x: number) { return x > 0; }\n',
        'tests/test_events.py': '''
            # flowguard: event CASE(x: int) calibrated_by=test_events.py::test_native
            def test_native(x: int):
                assert x > 0
        ''',
        'tests/intent/limit.py': '''
            from flowguard.intent import rule, flow, Node, Read, Relation
            @rule('LIMIT', decides='count', fields={'x': int}, source='assumed: positive counts')
            def LIMIT(x):
                return x > 0
            flow('IO', source='assumed: native observation', edges=[('case', 'answer')],
                 nodes=[Node('case', 'CASE', start=True), Node('answer', 'COUNT', phase='return', caller='case', end=True)],
                 relations=[Relation('LIMIT', {'x': Read('case', 'arg.x')}, Read('answer'), on='answer')])
        ''',
    })
    model = load(root=tmp_path)
    assert not model.errors and hasattr(model.rules['LIMIT'].homes[0], 'scenario'), model.errors
    result, lines = _judged(tmp_path, [dict(id='typescript/src/count.ts:positive', args=[1], result=False)])
    assert not result['checked_rules'] and not _said(lines, 'rule:LIMIT'), lines


def test_an_incomplete_observation_summary_keeps_the_argument_refusal(tmp_path):
    source = '// flowguard: same LABEL\nexport function label(value: string) { return value; }\n'
    _commit(tmp_path, {'src/a.ts': source, 'src/b.ts': source})
    target = 'typescript/src/a.ts:label'
    result, lines = _judged(tmp_path, [dict(id=target, args=['ok'], result='ok')],
                            argument_refusals={target: 2}, recording_complete=False)
    assert result['agreed'] == {'LABEL'} and not result['comparisons'], result
    assert _reasons(lines) == {'LABEL (src/a.ts:2)': ('only JSON data arguments and results are recorded',
                                                        signals.UNTOUCHED_COMPARISON)}, lines


def test_a_stopped_recording_keeps_the_argument_refusal(tmp_path):
    """Review of the U5 merge (B2): the copies agree on every recorded input and one has two calls whose arguments are
    no JSON data, which the summary counts. When the other copy's recorder says its recording stopped at twenty
    distinct inputs, a later call of it was neither compared nor counted: nothing says the copies agree, and the
    refusals keep their not compared item."""
    source = '// flowguard: same LABEL\nexport function label(value: string) { return value; }\n'
    _commit(tmp_path, {'src/a.ts': source, 'src/b.ts': source})
    target, other = 'typescript/src/a.ts:label', 'typescript/src/b.ts:label'
    records = [dict(id=target, args=['ok'], result='ok')]
    result, lines = _judged(tmp_path, records, argument_refusals={target: 2})
    assert result['comparisons'] == ['LABEL: compared on 1 input: agree; 2 calls not recorded (non-JSON arguments)'], result
    assert not _reasons(lines), lines
    result, lines = _judged(tmp_path, records, argument_refusals={target: 2}, recording_stopped={other})
    assert result['agreed'] == {'LABEL'} and not result['comparisons'], result
    assert _reasons(lines) == {'LABEL (src/a.ts:2)': ('only JSON data arguments and results are recorded',
                                                        signals.UNTOUCHED_COMPARISON)}, lines


def test_new_copies_whose_recording_stopped_are_not_said_to_agree(tmp_path):
    """Review of the U5 fix round (B2): copies new since the baseline agree on every recorded input. Where a copy's
    recording stopped at twenty distinct inputs, its later calls were not compared, so the comparison note names the
    inputs compared and says why no agreement is given; it read `compared on 1 input: agree`."""
    source = '// flowguard: same LABEL\nexport function label(value: string) { return value; }\n'
    _commit(tmp_path, {'README.md': 'fixture\n'})
    _write(tmp_path, {'src/a.ts': source, 'src/b.ts': source})
    target, other = 'typescript/src/a.ts:label', 'typescript/src/b.ts:label'
    records = [dict(id=target, args=['ok'], result='ok'), dict(id=other, args=['ok'], result='ok')]
    new = 'new since the baseline (its history is not compared); '
    result, _ = _judged(tmp_path, records)
    assert result['comparisons'] == [new + 'same LABEL compared on 1 input: agree', "    (value='ok')"], result
    result, _ = _judged(tmp_path, records, recording_stopped={other})
    assert result['comparisons'] == [new + "same LABEL compared on 1 input: a copy's recording stopped at 20 inputs, "
                                           "its later calls not compared", "    (value='ok')"], result


def test_copies_whose_recording_stopped_never_read_a_known_disagreement_as_fixed_in_vitest(tmp_path):
    """Review of the 7.0 candidate, as in pytest: the copies disagree on 'zz' and a known entry leaves that on
    purpose. With 'zz' recorded the entry stays `known`. Where twenty other inputs were recorded first and the
    recorder says the copy's recording stopped, 'zz' was never compared: the entry read `copies of LABEL now agree`;
    now it stays `known`, though the group still counts as checked."""
    a = '// flowguard: same LABEL\nexport function label(value: string) { return value; }\n'
    b = "// flowguard: same LABEL\nexport function label(value: string) { return value === 'zz' ? 'other' : value; }\n"
    known = ('[known.labels]\nsites = ["src/a.ts:label", "src/b.ts:label"]\nwhy = "the copies disagree on zz"\n'
             'act = "leave"\nfinding = "same:LABEL"\n')
    _commit(tmp_path, {'src/a.ts': a, 'src/b.ts': b, '.flowguard/known.toml': known})
    _write(tmp_path, {'src/a.ts': a.replace('return value;', 'return (value);')})
    target = 'typescript/src/a.ts:label'
    records = [dict(id=target, args=[f'a{index}'], result=f'a{index}') for index in range(20)]
    result, lines = _judged(tmp_path, [*records[:19], dict(id=target, args=['zz'], result='zz')])
    assert [line.kind for line in lines if line.name == 'known.labels'] == ['known'], lines
    result, lines = _judged(tmp_path, records, recording_stopped={target})
    assert result['agreed'] == {'LABEL'} and 'same:LABEL' not in result['delivery']['ran'], result
    assert [line.kind for line in lines if line.name == 'known.labels'] == ['known'], lines


def test_a_returned_call_whose_sealed_versions_both_raise_is_not_compared(tmp_path):
    source = "// flowguard: same GUARD\nexport function guard(x: number) { if (Math.sqrt(x) === 0) throw new RangeError('zero'); return x; }\n"
    _commit(tmp_path, {'src/guard.ts': source})
    _write(tmp_path, {'src/guard.ts': source.replace('return x;', 'return x + 0;')})
    call = dict(id='typescript/src/guard.ts:guard', args=[0])
    # A test can override Math.sqrt while both sealed versions use the native function.
    _, lines = _judged(tmp_path, [dict(call, result=0)])
    assert {line.kind for line in lines} == {'not compared'}, lines
    assert _reasons(lines) == {'GUARD (src/guard.ts:2)': ('both versions raised the same exception',)}, lines
    _, lines = _judged(tmp_path, [dict(call, raised=True)])
    assert not lines, lines


def test_a_function_that_takes_and_returns_json_data_is_compared_sealed(tmp_path):
    # 4.3 compared only primitive results; a function that builds an object from a row is compared now.
    _commit(tmp_path, {'src/edit.ts': '// flowguard: same EDIT\n'
                                      'export function edit(row: { id: string; n: number }) { return { id: row.id, value: row.n * 2 }; }\n'})
    path = tmp_path / 'src/edit.ts'
    path.write_text(path.read_text().replace('row.n * 2', 'row.n * 3'))
    records = [dict(id='typescript/src/edit.ts:edit', args=[{'id': 'a', 'n': 2}], result={'id': 'a', 'value': 6})]
    _, lines = _judged(tmp_path, records)
    changed = [line for line in lines if line.kind == 'changed']
    # the line names the key that changed, its detail the full values (5.1; 5.0.1 printed them on the line)
    assert len(changed) == 1 and changed[0].text.endswith("(row={\"id\": \"a\", \"n\": 2}) now changes value from 4 to 6 "
                                                          "(1 other key equal); 1/1 inputs differ"), lines
    assert changed[0].detail[0] == 'in full: was {"id": "a", "value": 4}, now {"id": "a", "value": 6}', changed[0].detail


def test_an_unchanged_copy_compared_on_some_inputs_is_not_called_not_compared(tmp_path):
    # Planning Tool's ISO week copies return NaN on 86400000 + 1 taken as a year (a number of their source) and a
    # week count on every other input: they were compared, so no not compared line may say otherwise. A copy that no
    # input could run still is one.
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same ROOT\nexport function f(x: number) { return Math.sqrt(x - 5); }\n',
        'src/b.ts': '// flowguard: same ROOT\nexport function g(x: number) { return Math.sqrt(x - 5); }\n',
        'src/c.ts': '// flowguard: same NONE\nexport function h(x: number) { return Math.sqrt(-1 - x * x); }\n'
                    '// flowguard: same NONE\nexport function k(x: number) { return Math.sqrt(-2 - x * x); }\n',
    })
    records = [dict(id='typescript/src/a.ts:f', args=[9], result=2), dict(id='typescript/src/c.ts:h', args=[9], result=None)]
    result, lines = _judged(tmp_path, records)
    assert not _copies(result), result
    said = _reasons(lines)
    assert not [text for text in said if 'ROOT' in text], said
    assert [text for text in said if 'NONE' in text], said


def test_an_intent_name_5_0_removed_is_a_red_load_line_whose_step_is_its_replacement_in_the_vitest_report(tmp_path):
    # The vitest report gave every refused intent file the generic 'correct this declaration' step, so the replacement
    # stood only in the words; pytest and check gave it as the step. A name the file reaches only when it runs
    # (`api.distinct`, refused as `IntentError: ...`) reads as the same line as one the loader refuses before it runs.
    from flowguard.intent.api import removed
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same NEXT\nexport function f(x: number) { return x + 1; }\n',
        'tests/intent/order.py': "from flowguard.intent import precedes\nprecedes('SAVED', 'PUBLISHED', source='assumed: x')\n",
        'tests/intent/rules.py': "from flowguard.intent import api\napi.distinct('A', 'B')\n",
    })
    (tmp_path / 'src/a.ts').write_text('// flowguard: same NEXT\nexport function f(x: number) { return x + 2; }\n')
    _, lines = _judged(tmp_path, [dict(id='typescript/src/a.ts:f', args=[1], result=3)])
    shown = sorted(f'{line.text} -> {line.step}' for line in lines if line.kind == 'red')
    assert shown == [f'load tests/intent/order.py:1: {removed("precedes")}; until then none of its file is checked',
                     f'load tests/intent/rules.py:2: {removed("distinct")}; until then none of its file is checked'], lines


@pytest.mark.parametrize('first', [0, 1])
def test_copy_baseline_colour_is_judged_per_input_whatever_the_first_witness(tmp_path, first):
    # Off x=0 the copies already differed at the baseline (before); at x=0 they agreed and differ now (red).
    # Which input the test called first changes neither colour (design 4.5: each input against the baseline).
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return x === 0 ? 0 : 1; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function g(x: number) { return x === 0 ? 0 : 2; }\n',
    })
    path = tmp_path / 'src/a.ts'
    path.write_text(path.read_text().replace('? 0 : 1', '? 3 : 1'))
    records = [dict(id='typescript/src/a.ts:f', args=[first], result=3 if first == 0 else 1)]
    result, lines = _judged(tmp_path, records)
    [copies] = _copies(result)
    pair = 'src/a.ts:f|src/b.ts:g'
    assert [part[0] for part in copies.parts] == [pair, pair] and copies.fresh == {pair}, copies
    assert copies.parts[0][2].startswith('on x=0: ') and 'x=1' not in copies.parts[0][2], copies     # new: red
    assert copies.parts[1][2].startswith('on x=') and 'x=0' not in copies.parts[1][2], copies        # old: before
    # One pair is one member (D30): broken now on x=0, its line is red; the old difference is not a line of its own.
    assert _said(lines, 'same:LIMIT') == [('red', 'same LIMIT: on x=0: src/a.ts:f returns 3, src/b.ts:g returns 0')], lines


def test_an_old_copy_difference_on_one_input_does_not_colour_a_new_one_on_another(tmp_path):
    # The copies already differed at 91; the change breaks 4..7, where both old copies returned false. The red
    # names the broken input closest to the real call (0): 4, the neighbour of the constant 3.
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(days: number) { return days <= 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function g(days: number) { return days <= 3 || days === 91; }\n',
    })
    path = tmp_path / 'src/a.ts'
    path.write_text(path.read_text().replace('<= 3', '<= 7'))
    result, lines = _judged(tmp_path, [dict(id='typescript/src/a.ts:f', args=[0], result=True)])
    [copies] = _copies(result)
    assert len(copies.parts) == 2 and copies.parts[0][2].startswith('on days=4: ') and 'days=91' not in copies.parts[0][2], copies
    assert 'days=91' in copies.parts[1][2] and not re.search(r'days=[4-7]:', copies.parts[1][2]), copies
    assert _said(lines, 'same:LIMIT') == [('red', 'same LIMIT: on days=4: src/a.ts:f returns true, src/b.ts:g returns false')], lines


def test_a_copy_whose_baseline_cannot_be_sealed_does_not_hide_a_new_break_between_the_others(tmp_path):
    # f's baseline read an unknown setting; g and h agreed at the baseline and differ now at x=3.
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return getSetting(x); }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function g(x: number) { return x + 1; }\n',
        'src/c.ts': '// flowguard: same LIMIT\nexport function h(x: number) { return x + 1; }\n',
    })
    (tmp_path / 'src/a.ts').write_text((tmp_path / 'src/a.ts').read_text().replace('getSetting(x)', 'x + 1'))
    (tmp_path / 'src/b.ts').write_text((tmp_path / 'src/b.ts').read_text().replace('x + 1', 'x === 3 ? 0 : x + 1'))
    result, lines = _judged(tmp_path, [dict(id='typescript/src/b.ts:g', args=[2], result=3)])
    [red] = [line for line in lines if line.kind == 'red']
    assert (red.name, red.function) == ('same:LIMIT', 'src/b.ts:g|src/c.ts:h') and red.text.startswith('same LIMIT: on x=3: '), red
    assert not [line for line in lines if line.kind == 'before'], lines
    reasons = _reasons(lines)['LIMIT']
    assert any(reason.startswith('the baseline of a copy could not run; now on x=3: ') for reason in reasons), reasons


@pytest.mark.parametrize('reference', [False, True])
def test_an_old_copy_difference_does_not_hide_a_newly_broken_pair(tmp_path, reference):
    _commit(tmp_path, {
        'src/chart.ts': '// flowguard: same LIMIT' + (' ref' if reference else '')
                        + '\nexport function chart(days: number) { return days <= 3; }\n',
        'src/calendar.ts': '// flowguard: same LIMIT\nexport function calendar(days: number) { return days <= 3; }\n',
        'src/report.ts': '// flowguard: same LIMIT\nexport function report(days: number) { return days < 3; }\n',
    })
    path = tmp_path / 'src/calendar.ts'
    path.write_text(path.read_text().replace('<= 3', '<= 4'))
    data = json.loads(Path(_prepare(tmp_path)['plan']).read_text())
    points = [point for entry in data['files'].values() for point in entry['points']]
    assert [point['fn'] for point in points if point['owner']] == (['chart'] if reference else [])
    result, lines = _judged(tmp_path, [dict(id='typescript/src/chart.ts:chart', args=[4], result=False)])
    [red], [before] = ([(line.text, line.step) for line in lines if line.name == 'same:LIMIT' and line.kind == kind] for kind in ('red', 'before'))
    if reference:
        assert red == ('same LIMIT: on days=4: the reference src/chart.ts:chart and src/report.ts:report return false, '
                       'src/calendar.ts:calendar returns true', 'make src/calendar.ts:calendar agree with the reference'), red
        assert before == ('same LIMIT disagreed at task start on days=3: the reference src/chart.ts:chart and src/calendar.ts:calendar '
                          'return true, src/report.ts:report returns false', 'there at task start; yours to change if your task is about it'), before
    else:
        assert 'on days=4: ' in red[0] and 'src/calendar.ts:calendar returns true' in red[0] and 'reference' not in red[0], red
        assert 'on days=3: ' in before[0] and 'src/report.ts:report returns false' in before[0] and 'reference' not in before[0], before
    assert 'distinct' not in red[1] and 'except' not in red[1], red


def test_copy_baseline_that_cannot_be_sealed_is_not_called_unchanged(tmp_path):
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return getSetting(x); }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function g(x: number) { return x + 1; }\n',
    })
    path = tmp_path / 'src/a.ts'
    path.write_text(path.read_text().replace('getSetting(x)', 'x + 2'))
    result, lines = _judged(tmp_path, [dict(id='typescript/src/a.ts:f', args=[2], result=4)])
    assert not [line for line in lines if line.kind in ('red', 'before')], lines
    assert any(reason.startswith('the baseline of a copy could not run; now on x=') for reason in _reasons(lines)['LIMIT']), lines
    assert 'LIMIT' not in result['agreed'], result


def test_a_new_copy_is_absent_at_baseline_rather_than_an_unavailable_old_function(tmp_path):
    _commit(tmp_path, {'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return x + 1; }\n'})
    _write(tmp_path, {'src/b.ts': '// flowguard: same LIMIT\nexport function g(x: number) { return x + 2; }\n'})
    result, lines = _judged(tmp_path, [dict(id='typescript/src/a.ts:f', args=[2], result=3)])
    assert [(line.kind, line.name) for line in lines if line.kind in ('red', 'before')] == [('red', 'same:LIMIT')], lines


def test_a_moved_copy_is_compared_with_its_version_at_the_old_path(tmp_path):
    # g already differed at 91; after `git mv` it is the same function at a new path, not a new copy.
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(days: number) { return days <= 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function g(days: number) { return days <= 3 || days === 91; }\n',
    })
    _git(tmp_path, 'mv', 'src/b.ts', 'src/moved.ts')
    data = json.loads(Path(_prepare(tmp_path)['plan']).read_text())
    moved, = [point for entry in data['files'].values() for point in entry['points'] if point['fn'] == 'g']
    assert moved['rel'] == 'src/moved.ts' and not moved['old_skip'] and not moved['changed'], moved
    result, lines = _judged(tmp_path, [dict(id='typescript/src/a.ts:f', args=[0], result=True)])
    # the move touches the copy's file: the old difference is before
    assert _said(lines, 'same:LIMIT') == [('before', 'same LIMIT disagreed at task start on days=91: src/a.ts:f returns false, '
                                                     'src/moved.ts:g returns true')], lines


def test_a_known_entry_naming_same_name_copies_speaks_for_their_old_difference_and_never_for_a_new_one(tmp_path):
    # Design 4.5: copies that already differed are known where known.toml names them, and an entry never silences a
    # pair this change broke (D29); an invalid entry is red in the vitest run too (D4).
    known = '''
        [known.limit]
        sites = ["src/a.ts:f", "src/b.ts:g"]
        why = "the copies differ at 91"
        act = "ask"
        ask = "which limit is right?"
        finding = "same:LIMIT"
    '''
    _commit(tmp_path, {
        'src/a.ts': '// flowguard: same LIMIT\nexport function f(days: number) { return days <= 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function g(days: number) { return days <= 3 || days === 91; }\n',
        '.flowguard/known.toml': known,
    })
    records = [dict(id='typescript/src/a.ts:f', args=[0], result=True)]
    result, lines = _judged(tmp_path, records)
    assert not [line for line in lines if line.kind != 'not compared'], lines       # untouched: nothing to say
    other = tmp_path / 'src/b.ts'
    other.write_text(other.read_text().replace('days <= 3 || days === 91', 'days === 91 || days <= 3'))   # g's code, not its answers
    result, lines = _judged(tmp_path, records)
    assert [(line.kind, line.name, line.text, line.step) for line in lines if line.kind != 'not compared'] == [
        ('known', 'known.limit', 'known.limit at src/b.ts:g (1 of 2 places): which limit is right?',
         'an open question for the owner, not asked yet')], lines        # the copy this change edited (code-1)
    path = tmp_path / 'src/a.ts'
    path.write_text(path.read_text().replace('<= 3', '<= 4'))
    result, lines = _judged(tmp_path, records)
    [red] = [line for line in lines if line.kind != 'not compared']
    assert (red.kind, red.name, red.text) == ('red', 'same:LIMIT', 'same LIMIT: on days=4: src/a.ts:f returns true, src/b.ts:g returns false'), lines
    assert red.detail == ('known.limit names this finding; this change added it, so it stays red',), red
    _write(tmp_path, {'.flowguard/known.toml': known + '''
        [known.gone]
        sites = ["src/a.ts:missing"]
        why = "a site that names nothing"
        act = "leave"
    '''})
    result, lines = _judged(tmp_path, records)
    assert [(line.kind, line.name) for line in lines if line.kind == 'red'] == [('red', 'same:LIMIT'), ('red', 'known-entry:known.gone')], lines


FEE = '''import { GRACE } from "./limits";
// A fee is due once the grace days have passed.
// flowguard: same FEE_DUE
export function fee(days: number) {
  const late = days > GRACE;
  return !late;
}
'''


def test_a_function_moved_to_another_folder_reads_its_relative_imports_from_its_old_place(tmp_path):
    # src/a/fees.ts moves to src/b/fees.ts and changes. At the baseline its "./limits" was src/a/limits.ts
    # (GRACE = 3), now it is src/b/limits.ts (GRACE = 7): the baseline closed source reads a's literal.
    _commit(tmp_path, {
        'src/a/limits.ts': 'export const GRACE = 3;\n',
        'src/b/limits.ts': 'export const GRACE = 7;\n',
        'src/a/fees.ts': FEE,
    })
    _git(tmp_path, 'mv', 'src/a/fees.ts', 'src/b/fees.ts')     # Git sees the move: most lines stay the same
    _write(tmp_path, {'src/b/fees.ts': FEE.replace('return !late;', 'return !late || days === 100;')})
    data = json.loads(Path(_prepare(tmp_path)['plan']).read_text())
    moved, = [point for entry in data['files'].values() for point in entry['points'] if point['fn'] == 'fee']
    assert moved['rel'] == 'src/b/fees.ts' and moved['changed'] and not moved['skip'] and not moved['old_skip'], moved
    assert 'const GRACE = 7;' in moved['source'] and 'const GRACE = 3;' in moved['old_source'], moved


def test_vitest_names_the_actual_test_file_for_a_capped_same_group(vitest_home):
    root = _commit(vitest_home / 'same-group-recording-files', {
        'package.json': '{"name":"same-group-recording-files","private":true,"type":"module",'
                        '"scripts":{"test":"vitest run"},"devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/copies.ts': '\n'.join(
            f'// flowguard: same SAMPLE_LIMIT{" ref" if name == "zreference" else ""}\n'
            f'export function {name}(key: string) {{ return key.length >= 0; }}'
            for name in ('one', 'two', 'three', 'four', 'zreference')),
        'src/probe.test.ts': '''
            import { expect, test } from 'vitest';
            import { one, two, three, four } from './copies.js';
            test('check lower case keys', () => {
              for (let count = 0; count < 16; count++) {
                expect(one(`ordinary-a-${count}`)).toBe(true);
                expect(two(`ordinary-b-${count}`)).toBe(true);
                expect(three(`ordinary-c-${count}`)).toBe(true);
                expect(four(`ordinary-d-${count}`)).toBe(true);
              }
            });
        ''',
        'src/rare.test.ts': '''
            import { expect, test } from 'vitest';
            import { zreference } from './copies.js';
            test('the additional key', () => expect(zreference('RARE')).toBe(true));
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='healthy rule with FlowGuard')
    assert _flowguard(root, 'new-task')[0] == 0
    path = root / 'src/copies.ts'
    _write(root, {'src/copies.ts': path.read_text().replace(
        'four(key: string) { return key.length >= 0;',
        'four(key: string) { return key.toLowerCase() === key;')})

    def run(*selectors):
        run = subprocess.run([_tool('npm'), 'test', '--', '--maxWorkers=2', *selectors], cwd=root,
                             env=_environment(), capture_output=True, encoding='utf-8', timeout=180)
        return run.returncode, display_text(ANSI.sub('', run.stderr + run.stdout))

    code, text = run()
    assert code == 0 and re.search(r'Tests +4 passed \(4\)', text), text
    block = _block(text)
    assert len(block) == 2 and '0 red, 1 not compared' in block[0], block
    assert block[1] == (
        'not compared: SAMPLE_LIMIT: comparison unfinished (compared on 64 inputs; 1 recorded input left out)'
        ' -> run npm test -- src/rare.test.ts flowguard.static.test.mjs'), block
    assert 'RARE' not in text, text
    code, full = _flowguard(root, 'show', '--last', '--full')
    assert code == 0 and 'recorded by Vitest file selectors: src/rare.test.ts' in full, full
    # Four unchanged copies share their baselines. The edited copy runs twice. One extra real input.
    assert 'RARE' not in full and f'({(4 + 2) * 64 + 1} jobs)' in full, full

    code, text = run('src/rare.test.ts', 'flowguard.static.test.mjs')
    assert code == 1 and re.search(r'Tests +2 passed \(2\)', text), text
    assert "red: same SAMPLE_LIMIT: on key='RARE'" in '\n'.join(_block(text)), text
    code, text = run('src/probe.test.ts', 'flowguard.static.test.mjs')
    assert code == 0 and 'comparison unfinished' not in text, text


def _sealed_sample(root):
    from contextlib import closing
    from flowguard.intent.config import load_config
    from flowguard.structure import build

    _commit(root, {'src/card.ts': 'export function first(input) { return Object.keys(input)[0]; }'})
    cfg = load_config(root)
    with closing(build(root, roots=cfg.roots)):
        pass
    source = 'function first(input) { return Object.keys(input)[0]; } function last(input) { return Object.keys(input).pop(); }'
    points = [dict(id=name, name=name, params=['input'], old_params=['input'], anchored=False, copies=[],
                   source=source, old_source=source, skip='', old_skip='', call='first') for name in ('a', 'b', 'c')]
    records = [dict(id='a', args=[dict(x=1, y=2)]), dict(id='b', args=[dict(y=2, x=1)]),
               dict(id='c', args=[dict(x=1, y=2)])]
    return cfg, dict(files={'src/card.ts': dict(points=points)}), records, points


def test_sealed_jobs_compare_both_observable_orders_against_each_copy(tmp_path):
    source = '// flowguard: same CARD\nexport function first(input) { return Object.keys(input)[0]; }\n'
    _commit(tmp_path, {'src/a.ts': source, 'src/b.ts': source})
    a, b = ('typescript/src/' + name + '.ts:first' for name in 'ab')
    calls = [dict(id=a, args=[dict(x=1, y=2)], result='x'), dict(id=b, args=[dict(y=2, x=1)], result='y')]
    result, lines = _judged(tmp_path, calls)
    assert result['agreed'] == {'CARD'} and not _copies(result) and result['jobs'] == 2, lines
    # Repeating both orders at one site must still catch a change that affects only the second input.
    (tmp_path / 'src/b.ts').write_text(source.replace('Object.keys(input)[0]', '"x"'))
    for expected in (2, 0):
        result, lines = _judged(tmp_path, [calls[0], dict(calls[1], id=a)])
        assert result['jobs'] == expected and not result['agreed']
        red, = [line.text for line in lines if line.kind == 'red']
        assert red == ('same CARD: on input={"y": 2, "x": 1}: src/a.ts:first returns '
                       "'y', src/b.ts:first returns 'x'"), red
    result, lines = _judged(tmp_path, [dict(calls[1], result='x')])
    changed, = [line.text for line in lines if line.kind == 'changed']
    assert '(input={"y": 2, "x": 1})' in changed, changed


def test_closed_rows_equal_with_and_without_memo(tmp_path, monkeypatch):
    import flowguard
    from flowguard.intent import vitest

    cfg, data, records, points = _sealed_sample(tmp_path)
    worker = tmp_path / 'sealed.mjs'
    shutil.copy(vitest.ADAPTER / worker.name, worker)
    monkeypatch.setattr(vitest, 'ADAPTER', tmp_path)
    original = subprocess.run
    batches = []

    def count(command, **kwargs):
        if command[-1] == str(worker):
            batches.append(json.loads(kwargs['input']))
        return original(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', count)

    def run(count, project=cfg):
        batches.clear()
        rows, reasons, real, cuts, jobs, shared = vitest.closed_rows(data, records, cfg=project)
        assert [len(batch) for batch in batches] == ([count] if count else [])
        assert jobs == count
        return rows, reasons, real, cuts, shared

    # Six requests, two ordered inputs. Sorting the keys of a nested object would lose the second result.
    expected = run(2, None)
    assert [rows[0]['now'] for rows in expected[0].values()] == ['x', 'y', 'x']
    assert run(2) == run(0) == expected
    points[2]['call'] = 'last'
    assert run(1) == run(0) == run(3, None)
    records[2]['args'] = [dict(x=1, z=3)]
    points[0]['source'] = 'function first(input) { return 0; }'
    changed = run(2)
    assert changed == run(0) == run(4, None)
    assert (changed[0]['a'][0]['now'], changed[0]['a'][0]['old'], changed[0]['c'][0]['now']) == (0, 'x', 'z')
    worker.write_bytes(worker.read_bytes() + b'\n// evaluator revision\n')
    assert run(4) == run(0) == changed
    monkeypatch.setattr(flowguard, '__version__', 'different')
    assert run(4) == run(0) == changed
    monkeypatch.setenv('TZ', 'Etc/GMT+5' if os.environ.get('TZ') != 'Etc/GMT+5' else 'UTC')
    assert run(4) == run(0) == changed


def test_sealed_memo_expires_when_a_launcher_changes_node_version(tmp_path, monkeypatch):
    from flowguard.intent import vitest

    cfg, data, records, _ = _sealed_sample(tmp_path)
    monkeypatch.delenv('FLOWGUARD_VITEST_NODE', raising=False)
    real = subprocess.check_output
    version = '20.19.0'

    def launched(command, **options):
        if command[1:2] == ['-p']:
            return json.dumps([shutil.which('node'), dict(node=version)])
        return real(command, **options)

    monkeypatch.setattr(subprocess, 'check_output', launched)
    for version, expected in [('20.19.0', 2), ('20.19.0', 0), ('22.16.0', 2), ('22.16.0', 0)]:
        assert vitest.closed_rows(data, records, cfg=cfg)[4] == expected


def test_sealed_memo_never_confirms_incomplete_jobs(tmp_path, monkeypatch):
    from flowguard.intent import vitest

    cfg, data, records, _ = _sealed_sample(tmp_path)
    with monkeypatch.context() as patch:
        original = subprocess.run

        def incomplete(command, **options):
            if command[-1] != str(vitest.ADAPTER / 'sealed.mjs'):
                return original(command, **options)
            return subprocess.CompletedProcess(command, 0, '[{"reason":"interrupted"},{"value":"y"}]')

        patch.setattr(subprocess, 'run', incomplete)
        rows, reasons, real, _, jobs, _ = vitest.closed_rows(data, records, cfg=cfg)
        assert jobs == 2 and rows['a'] == rows['c'] == []
        assert reasons == {'a': ['interrupted'], 'c': ['interrupted']}
        assert real == {'a': {'interrupted'}, 'c': {'interrupted'}}
    rows, reasons, real, _, jobs, _ = vitest.closed_rows(data, records, cfg=cfg)
    assert jobs == 1 and not reasons and not real
    assert [items[0]['now'] for items in rows.values()] == ['x', 'y', 'x']


def test_omitted_vitest_recordings_only_suggest_existing_files_in_the_same_package(tmp_path, monkeypatch):
    from flowguard.intent.config import load_config
    from flowguard.intent.vitest import _copy_cut_followup, _omitted_recording_files

    root = _commit(tmp_path, {'frontend/src/real.test.ts': '', 'frontend/src/picked.test.ts': '',
                              'frontend/src/linked.test.ts': '', 'frontend/src/another.test.ts': '',
                              'src/elsewhere.test.ts': ''})
    folder = root / 'frontend'
    link = folder / 'src/linked.test.ts'
    realpath = os.path.realpath

    def follow_link(path, *args, **kwargs):
        return str(root / 'src/elsewhere.test.ts') if path == link else realpath(path, *args, **kwargs)

    monkeypatch.setattr(os.path, 'realpath', follow_link)
    monkeypatch.setenv('npm_lifecycle_event', 'test')
    monkeypatch.setenv('npm_lifecycle_script', 'vitest run')
    monkeypatch.setenv('npm_package_json', str(root / 'package.json'))
    records = [
        dict(args=['already compared'], test_file=str(folder / 'src/picked.test.ts')),
        dict(args=['repeat']),
        dict(args=['repeat'], test_file=str(folder / 'src/real.test.ts')),
        dict(args=['additional'], test_file=str(folder / 'src/another.test.ts')),
        dict(args=['linked outside'], test_file=str(link)),
        dict(args=['outside'], test_file=str(root / 'src/elsewhere.test.ts')),
        dict(args=['vanished'], test_file=str(folder / 'src/removed.test.ts')),
    ]
    cut = dict(recorded=5, numbers=0, recording_files=_omitted_recording_files(records, [['already compared']]))
    cfg = load_config(root)
    details, step = _copy_cut_followup(cfg, str(folder), cut, static_reported=False)
    assert details == ['recording test file unavailable for 3 omitted inputs',
                       'recorded by Vitest file selectors: src/another.test.ts, src/real.test.ts']
    assert step == 'start with the Vitest file src/another.test.ts from frontend; python -m flowguard show --last --full'
    assert _copy_cut_followup(cfg, str(folder), dict(recorded=0, numbers=1), static_reported=False) == (
        [], 'python -m flowguard show --last --full',
    )


def test_recorded_inputs_alone_over_the_cap_still_leave_every_constant_a_place_in_vitest(tmp_path):
    # Four copies, 16 distinct far records each: 64 recorded inputs fill the cap alone. The constants 3 and 7
    # still get their place, and the cut is named.
    names = 'fghk'
    _commit(tmp_path, {f'src/{name}.ts': f'// flowguard: same LIMIT\nexport function {name}(days: number) {{ return days <= 3; }}\n'
                       for name in names})
    path = tmp_path / 'src/f.ts'
    path.write_text(path.read_text().replace('<= 3', '<= 7'))
    records = [dict(id=f'typescript/src/{name}.ts:{name}', args=[1000 * (number + 1) + 10 * step], result=False)
               for number, name in enumerate(names) for step in range(16)]
    result, lines = _judged(tmp_path, records)
    reds = [line for line in lines if line.kind == 'red']
    assert [(line.kind, line.text) for line in reds] == [
        ('red', 'same LIMIT: on days=7: src/g.ts:g, src/h.ts:h and src/k.ts:k return false, 1 other copy returns true')], lines
    assert reds[0].detail == ('copies: src/f.ts:f, src/g.ts:g, src/h.ts:h, src/k.ts:k',), reds      # a line names three copies
    assert not [line for line in lines if line.kind == 'before'], lines
    assert _reasons(lines)['LIMIT: comparison unfinished'] == (
        'compared on 64 inputs; 3 recorded inputs left out',
        'recording test file unavailable for 3 omitted inputs',
    ), lines
    # Three unchanged copies reuse their baselines, plus an edited pair and three extra real inputs.
    assert result['jobs'] == (3 + 2) * 64 + 3


@pytest.mark.parametrize('prefix,expression,name', [
    ('import { Number } from "./dep";', 'Number(x)', 'Number'),
    ('import { custom as Number } from "./dep";', 'Number(x)', 'Number'),
    ('import Number from "./dep";', 'Number(x)', 'Number'),
    ('import * as Math from "./dep";', 'Math.floor(x)', 'Math'),
    ('let Number = (x: number) => 99;', 'Number(x)', 'Number'),
    ('var Number = (x: number) => 99;', 'Number(x)', 'Number'),
    ('if (true) { var Number = (x: number) => 99; }', 'Number(x)', 'Number'),
    ('class Number { static value(x: number) { return 99; } }', 'Number.value(x)', 'Number'),
    ('function helper(x: number) { return x; } helper = (x: number) => 99;', 'helper(x)', 'helper'),
    ('function helper(x: number) { return x; } function replace() { helper = (x: number) => 99; }', 'helper(x)', 'helper'),
])
def test_sealed_source_does_not_replace_an_import_or_mutable_binding_with_a_builtin(prefix, expression, name):
    from flowguard.intent.vitest import sealed_source
    source, reason = sealed_source((prefix + '\nexport function f(x: number) { return ' + expression + '; }').encode(), 'src/f.ts', 'f')
    assert source == '' and reason == 'uses imported or mutable binding ' + name, (source, reason)


def test_a_literal_const_imported_from_a_relative_project_file_is_that_literal():
    from flowguard.intent.vitest import ADAPTER, sealed_source
    files = {'src/settings.ts': b'export const GRACE_DAYS = 3;\nexport const NAME = "late";\nexport const BUILT = GRACE_DAYS + 1;\n'
                                b'export const LIMITS = { a: 1 };\nexport const NEGATIVE = -2 as const;\n'}
    read = lambda path: files.get(path)
    source, reason = sealed_source(b'import { GRACE_DAYS as G, NEGATIVE } from "./settings";\n'
                                   b'export function allows(days: number) { return days <= G && days > NEGATIVE; }', 'src/policy.ts', 'allows', read)
    assert not reason and 'const G = 3;' in source and 'const NEGATIVE = -2;' in source and 'import' not in source, (source, reason)
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')],
                         input=json.dumps([dict(source=source, fn='allows', args=[3]), dict(source=source, fn='allows', args=[4])]),
                         capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(run.stdout) == [{'value': True}, {'value': False}], run.stdout + run.stderr
    for line, name in (('import { BUILT } from "./settings";', 'BUILT'), ('import { LIMITS } from "./settings";', 'LIMITS'),
                       ('import { MISSING } from "./settings";', 'MISSING'), ('import { GRACE_DAYS } from "settings";', 'GRACE_DAYS'),
                       ('import type { GRACE_DAYS } from "./settings";', 'GRACE_DAYS'), ('import { GRACE_DAYS } from "./other";', 'GRACE_DAYS')):
        closed, why = sealed_source((line + f'\nexport function f(x: number) {{ return x <= {name} as any; }}').encode(), 'src/policy.ts', 'f', read)
        assert closed == '' and why == 'uses imported or mutable binding ' + name, (line, closed, why)
    # Without a reader, as before, nothing imported is available.
    closed, why = sealed_source(b'import { GRACE_DAYS } from "./settings";\nexport function f(x: number) { return x <= GRACE_DAYS; }', 'src/policy.ts', 'f')
    assert closed == '' and why == 'uses imported or mutable binding GRACE_DAYS'


def test_an_imported_file_is_read_once_per_plan_and_only_for_names_a_function_reads():
    from flowguard.intent.vitest import sealed_source
    files = {'src/constants.ts': ''.join(f'export const C{index} = {index};\n' for index in range(300)).encode()}
    names = [f'C{index}' for index in range(0, 300, 10)]
    policy = ('import { ' + ', '.join(names) + ' } from "./constants";\n'
              + ''.join(f'export function f{j}(x: number) {{ return x <= C{(j % 30) * 10}; }}\n' for j in range(50))
              + 'export function plain(x: number) { return x <= 2; }\n').encode()
    reads = []
    def read(path):
        if path in files:
            reads.append(path)
        return files.get(path)
    tables = {}
    closed, why = sealed_source(policy, 'src/policy.ts', 'plain', read, tables)
    assert not why and reads == []              # no imported name is read: the file is not even opened
    for j in range(50):
        closed, why = sealed_source(policy, 'src/policy.ts', f'f{j}', read, tables)
        assert not why and f'const C{(j % 30) * 10} = {(j % 30) * 10};' in closed and closed.count('const ') == 1, (closed, why)
    assert reads == ['src/constants.ts']        # one read and one parse for the whole plan


def test_an_extensionless_import_resolves_in_the_order_vite_does():
    # Vite tries .mjs, .js, .mts, .ts, .jsx, .tsx: with both settings.js and settings.ts the .js file is the one
    # that runs; a file Vite would pick that is not a script (settings.json) is never passed over for another.
    from flowguard.intent.vitest import sealed_source
    source = b'import { GRACE } from "./settings";\nexport function f(x: number) { return x <= GRACE; }'
    for files, expected in (({'src/settings.js': b'export const GRACE = 3;\n', 'src/settings.ts': b'export const GRACE = 9;\n'}, 'const GRACE = 3;'),
                            ({'src/settings.ts': b'export const GRACE = 9;\n'}, 'const GRACE = 9;')):
        closed, why = sealed_source(source, 'src/policy.ts', 'f', files.get)
        assert not why and expected in closed, (files, closed, why)
    closed, why = sealed_source(source, 'src/policy.ts', 'f', {'src/settings.json': b'{"GRACE": 3}\n',
                                                               'src/settings/index.ts': b'export const GRACE = 9;\n'}.get)
    assert closed == '' and why == 'uses imported or mutable binding GRACE', (closed, why)


def test_an_unused_aliased_import_does_not_hide_the_real_builtin():
    from flowguard.intent.vitest import sealed_source
    source, reason = sealed_source(b'import { Number as Custom } from "./dep"; export function f(x: string) { return Number(x); }', 'src/f.ts', 'f')
    assert not reason and 'return Number(x)' in source and 'Custom' not in source, (source, reason)


def test_negative_zero_is_not_encoded_as_positive_zero(vitest_home):
    root = vitest_home / 'negative-zero'
    _commit(root, {
        'package.json': '{"name":"negative-zero","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            // flowguard: same IDENTITY_NUMBER
            export function identity(x: number) { return x; }
            // flowguard: same NEGATIVE_NUMBER
            export function negative(x: number) { return -0; }
        ''',
        'tests/app.test.ts': '''
            import {it,expect} from 'vitest'; import fs from 'node:fs'; import path from 'node:path';
            import {identity,negative} from '../src/sample';
            it('preserves real negative zero without claiming comparable transport', () => {
              expect(Object.is(identity(-0),-0)).toBe(true);
              expect(Object.is(negative(1),-0)).toBe(true);
              expect(identity(1)).toBe(1);
              expect(identity(-Number.MIN_VALUE)).toBe(-Number.MIN_VALUE);
              const dir=process.env.FLOWGUARD_VITEST_OBS;
              const records=fs.readdirSync(dir).filter(n=>n.endsWith('.jsonl')).flatMap(n=>
                fs.readFileSync(path.join(dir,n),'utf8').trim().split('\\n').filter(Boolean).map(JSON.parse));
              const values=records.filter(r=>'args' in r);
              expect(values).toHaveLength(2); expect(values[0].args).toEqual([1]); expect(values[0].result).toBe(1);
              expect(values[1].args).toEqual([-Number.MIN_VALUE]); expect(values[1].result).toBe(-Number.MIN_VALUE);
              expect(records.filter(r=>r.reason)).toHaveLength(2);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='negative zero fixture')
    code, text = _vitest(root, vitest_home)
    unchecked = _cli_fixture.unchecked(root)
    reason = ['only JSON data arguments and results are recorded', signals.UNTOUCHED_COMPARISON]
    assert code == 0 and unchecked['IDENTITY_NUMBER (src/sample.ts:2)'] == unchecked['NEGATIVE_NUMBER (src/sample.ts:4)'] == reason, text
    from flowguard.intent.vitest import ADAPTER
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')],
                         input=json.dumps([dict(source='function f(x) { return -0; }', fn='f', args=[1])]),
                         capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(run.stdout) == [{'reason': 'negative zero is not compared'}], run.stdout


def test_json_data_arguments_and_results_are_recorded_and_reading_them_runs_no_project_code(vitest_home):
    # Planning Tool's functions take rows and return objects: 4.3 recorded only primitives. Plain objects and arrays
    # are recorded now; a getter, a proxy, a class instance or a $ key is not data, and telling so reads nothing.
    root = vitest_home / 'json-data'
    _commit(root, {
        'package.json': '{"name":"json-data","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            // flowguard: same TOTAL
            export function total(order: { items: { n: number }[] }) { return { sum: order.items.reduce((a, b) => a + b.n, 0) }; }
            // flowguard: same LABEL
            export function label(x: any) { return 'x'; }
        ''',
        'tests/app.test.ts': '''
            import {it,expect} from 'vitest'; import fs from 'node:fs'; import path from 'node:path';
            import {total,label} from '../src/sample';
            it('records data and leaves the rest alone', () => {
              expect(total({items: [{n: 1}, {n: 2}]})).toEqual({sum: 3});
              let reads = 0;
              label({ get n() { reads += 1; return 1; } });
              label(new Proxy({}, { ownKeys() { reads += 100; return []; }, getPrototypeOf() { reads += 100; return Object.prototype; },
                                    getOwnPropertyDescriptor() { reads += 100; return undefined; } }));
              label({ $num: 1 });
              class Box { v = 1; }
              label(new Box());
              expect(reads).toBe(0);
              const dir=process.env.FLOWGUARD_VITEST_OBS;
              const records=fs.readdirSync(dir).filter(n=>n.endsWith('.jsonl')).flatMap(n=>
                fs.readFileSync(path.join(dir,n),'utf8').trim().split('\\n').filter(Boolean).map(JSON.parse));
              expect(records.filter(r=>'args' in r).map(r=>[r.id.split(':').pop(), r.args, r.result]))
                .toEqual([['total', [{items: [{n: 1}, {n: 2}]}], {sum: 3}]]);
              // label is a same copy whose calls returned data: its unrecorded inputs are counted at the end of the
              // file (argument_refusals, U3 d)), not written per call
              expect(records.filter(r=>r.reason).map(r=>r.reason)).toEqual([]);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='json data fixture')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and re.search(r'Tests +\d+ passed', text), text


def test_unsealable_imports_still_leave_real_primitive_calls_for_intent_rules(vitest_home):
    root = vitest_home / 'imported-rule'
    _commit(root, {
        'package.json': '{"name":"imported-rule","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            import {Number} from './dep';
            // flowguard: same CALC
            export function calc(x: number) { return x + 1; }
        ''',
        'src/dep.ts': 'export const Number = (x: number) => 99;\n',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {calc} from '../src/sample'; it('actual result',()=>expect(calc(5)).toBe(6));\n",
        'tests/intent/calc.py': '''
            from flowguard.intent import rule
            @rule('CALC_RULE', decides='next value', fields={'x': int}, anchor='CALC', source='assumed: the result is the input plus one')
            def expected(x):
                return x + 1
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='intent fixture baseline')
    path = root / 'src/sample.ts'
    path.write_text(path.read_text().replace('return x + 1', 'return Number(x)'))
    path = root / 'tests/app.test.ts'
    path.write_text(path.read_text().replace('toBe(6)', 'toBe(99)'))
    code, text = _vitest(root, vitest_home)
    assert code == 1 and 'red: rule CALC_RULE: x=5: rule 6, code 99 at sample.ts:calc -> change the code so sample.ts:calc ' \
                         'follows rule CALC_RULE' in _block(text), text
    assert _cli_fixture.unchecked(root)['CALC (src/sample.ts:3)'] == ['uses imported or mutable binding Number'], text


def test_an_intent_rule_citing_a_rule_has_the_source_gate_of_pytest(vitest_home):
    # Stage 3: the TS observation path checked a rule's expectations without its source; a source this change broke
    # is red there as in pytest's intent items, one already broken at task start is before and fails nothing.
    root = vitest_home / 'cited-rule'
    _commit(root, {
        'package.json': '{"name":"cited-rule","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["SPEC.md"]\n',
        'SPEC.md': 'The next value is the input plus one.\n',
        '.flowguard/rules.toml': '[rule.next]\ntext = "The next value is the input plus one."\n'
                                 "source = 'doc SPEC.md \"The next value is the input plus one.\"'\n",
        'src/sample.ts': '''
            // flowguard: same CALC
            export function calc(x: number) { return x + 1; }
        ''',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {calc} from '../src/sample'; it('actual result',()=>expect(calc(5)).toBe(6));\n",
        'tests/intent/calc.py': '''
            from flowguard.intent import rule
            @rule('CALC_RULE', decides='next value', fields={'x': int}, anchor='CALC', source='rule.next')
            def expected(x):
                return x + 1
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='intent fixture baseline')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'CALC_RULE' not in _cli_fixture.last(root), text
    (root / 'SPEC.md').write_text('The next value is the input plus two.\n', encoding='utf-8')
    code, text = _vitest(root, vitest_home)
    gone = 'rule.next: SPEC.md does not contain "The next value is the input plus one." -> quote the document exactly'
    assert code == 1 and f'red: rule CALC_RULE: {gone}' in _cli_fixture.last(root), text
    _commit(root, message='the quote is gone at the start of the next task')
    assert _flowguard(root, 'new-task')[0] == 0
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'red: rule CALC_RULE' not in _cli_fixture.last(root), text
    # an old broken source says nothing while this change leaves the rule's file alone, and before once it touches it
    assert not [line for line in _block(text) if 'CALC_RULE' in line], text
    intent = root / 'tests/intent/calc.py'
    intent.write_text(intent.read_text(encoding='utf-8') + '# a comment\n', encoding='utf-8')
    (root / 'src/sample.ts').write_text((root / 'src/sample.ts').read_text(encoding='utf-8') + '// a comment\n', encoding='utf-8')
    code, text = _vitest(root, vitest_home)
    shown = _cli_fixture.last(root)
    assert code == 0 and 'red: rule CALC_RULE' not in shown, shown
    assert 'before: source CALC_RULE at tests/intent/calc.py:2 was broken at task start -> there at task start; yours to change if your task is about it\n' \
           f'    {gone}' in shown, shown


def test_a_real_same_file_helper_named_number_does_not_replace_the_comparison_codec():
    from flowguard.intent.vitest import ADAPTER, sealed_source
    source, reason = sealed_source(b'function Number(x: number) { return x + 10; } export function f(x: number) { return Number(x); }', 'src/f.ts', 'f')
    assert not reason, reason
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')],
                         input=json.dumps([dict(source=source, fn='f', args=[5])]), capture_output=True,
                         text=True, check=True, timeout=30)
    assert json.loads(run.stdout) == [{'value': 15}], run.stdout + run.stderr


def test_a_real_same_file_helper_named_date_does_not_replace_the_comparison_codec():
    from flowguard.intent.vitest import sealed_source
    code = b'''
        function Date(x: number) { return x + 10; }
        export function add(x: number) { return Date(x); }
        export function echo(x: { getTime(): number }) { return [Date(x.getTime()), x]; }
    '''
    for name, argument, expected in (
        ('add', 5, 15),
        ('echo', {'$date': 5}, [15, {'$date': 5}]),
    ):
        source, reason = sealed_source(code, 'src/dates.ts', name)
        assert not reason, reason
        assert _sealed(source, name, [argument]) == {'value': expected}


def test_a_real_same_file_helper_named_symbol_does_not_replace_the_comparison_codec():
    from flowguard.intent.vitest import sealed_source
    source, reason = sealed_source(b'''
        function Symbol(x: number) {
            if (x === undefined) throw new Error('missing');
            return x + 10;
        }
        export function f(x: number) { return Symbol(x); }
    ''', 'src/sample.ts', 'f')
    assert not reason, reason
    assert _sealed(source, 'f', [5]) == {'value': 15}


def test_a_construct_the_sealed_comparison_does_not_run_is_named_in_words_in_its_reason():
    """Planning Tool (5.0 gate, gate-7): a run that edited TimeRangeSelector said `not compared: TimeRangeSelector
    (TimeRangeSelector.tsx:39) (unsupported jsx_element)`, the parser's node type. The reason names the construct in
    words: a JSX element, an async function, a yield or a generator, `this`."""
    from flowguard.intent.vitest import sealed_source
    cases = {
        'src/TimeRangeSelector.tsx': (b'const PRESETS = [{ key: "6m", label: "6 months" }];\n'
                                      b'export function TimeRangeSelector({ value }: { value: string }) {\n'
                                      b'  return (<div role="group">{PRESETS.map(({ key }) => <button key={key}>{value}</button>)}</div>);\n}\n',
                                      'TimeRangeSelector', 'holds a JSX element'),
        'src/Badge.tsx': (b'export function Badge() { return <span />; }\n', 'Badge', 'holds a JSX element'),
        'src/load.ts': (b'export async function load(x: number) { return x; }\n', 'load', 'is async'),
        'src/ids.ts': (b'export function* ids(x: number) { yield x; }\n', 'ids', 'holds a yield'),
        'src/none.ts': (b'export function* none(x: number) { return x; }\n', 'none', 'is a generator'),
        'src/self.ts': (b'export function own(this: any) { return this.value; }\n', 'own', 'reads this'),
    }
    for rel, (data, name, words) in cases.items():
        source, reason = sealed_source(data, rel, name)
        assert not source and reason == words, (rel, reason)
        assert '_' not in reason, reason        # no parser node type (jsx_element, await_expression)


def test_literal_arithmetic_uses_the_existing_folder_without_running_calls():
    import ast
    from flowguard.intent.vitest import ADAPTER, sealed_source
    from flowguard.structure.api import _expression
    cached = ast.dump(_expression('HOURS * MINUTES * 60 * 1000'))
    source, reason = sealed_source(b'''
        const HOURS = 24;
        const MINUTES = 60;
        const MS_PER_DAY = HOURS * MINUTES * 60 * 1000;
        const ROUNDED = 9007199254740992 + 1 - 9007199254740992;
        export function duration(days: number) { return days * MS_PER_DAY + ROUNDED; }
    ''', 'src/duration.ts', 'duration')
    assert not reason and 'const MS_PER_DAY = 86400000;' in source and 'const ROUNDED = 0;' in source, (source, reason)
    run = subprocess.run([_tool('node'), str(ADAPTER / 'sealed.mjs')],
                         input=json.dumps([dict(source=source, fn='duration', args=[2])]), capture_output=True,
                         text=True, check=True, timeout=30)
    assert json.loads(run.stdout) == [{'value': 172800000}], run.stdout
    assert ast.dump(_expression('HOURS * MINUTES * 60 * 1000')) == cached
    for expression in ('Date.now()', 'Math.floor(2)', 'config.value', 'getHours() * 60'):
        source, reason = sealed_source(('const TIME = ' + expression + '; export function f(x: number) { return x * TIME; }').encode(), 'src/f.ts', 'f')
        assert not source and reason == 'uses nonliteral constant TIME', (source, reason)


def test_prepare_replaces_cached_timing_and_old_and_new_wrappers_share_one_value(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    from flowguard.intent.vitest import ADAPTER
    _commit(tmp_path, {'src/a.ts': '// flowguard: same LIMIT\nexport function f(x: number) { return x > 3; }\n'})
    cache.remember_baseline(load_config(tmp_path))
    first = _prepare(tmp_path)
    path = Path(first['plan'])
    data = json.loads(path.read_text())
    data['prepare_seconds'] = 9999
    path.write_text(json.dumps(data))
    second = _prepare(tmp_path)
    data = json.loads(path.read_text())
    assert second['plan'] == first['plan'] and second['seconds'] == data['prepare_seconds'] and 0 <= second['seconds'] < 9999
    script = '''
        import {flowguardPlugin} from @INDEX@;
        const options = {plan: @PLAN@, python: ['python'], root: @ROOT@};
        const measured = (settings) => {
            flowguardPlugin(settings).config();
            return Number(process.env.FLOWGUARD_VITEST_PREPARE_SECONDS);
        };
        const legacy = measured(options);
        const current = measured({...options, prepareSeconds: @SECONDS@});
        const overlapping = measured({...options, prepareSeconds: @SECONDS@ + 1});
        console.log(JSON.stringify([legacy, current, overlapping]));
    '''.replace('@INDEX@', json.dumps((ADAPTER / 'index.mjs').as_uri())).replace('@PLAN@', json.dumps(str(path))).replace('@ROOT@', json.dumps(str(tmp_path))).replace('@SECONDS@', json.dumps(second['seconds']))
    run = subprocess.run([_tool('node'), '--input-type=module', '-e', script], text=True, capture_output=True, check=True, timeout=30)
    assert json.loads(run.stdout) == [second['seconds'], second['seconds'], second['seconds'] + 1], run.stdout + run.stderr


def test_existing_wrapper_without_the_timing_argument_receives_this_preparations_time(vitest_home):
    root = vitest_home / 'old-wrapper-timing'
    _commit(root, {
        'package.json': '{"name":"old-wrapper-timing","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '// flowguard: same VALUE\nexport function value(x: number) { return x; }\n',
        'tests/app.test.ts': '''
            import {it,expect} from 'vitest'; import fs from 'node:fs';
            import {value} from '../src/sample';
            it('keeps the value and receives current preparation time', () => {
              expect(value(4)).toBe(4);
              const plan=JSON.parse(fs.readFileSync(process.env.FLOWGUARD_VITEST_PLAN,'utf8'));
              const seconds=Number(process.env.FLOWGUARD_VITEST_PREPARE_SECONDS);
              expect(seconds).toBeGreaterThan(0); expect(seconds).toBe(plan.prepare_seconds);
            });
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    wrapper = root / 'flowguard.vitest.mjs'
    wrapper.write_text(wrapper.read_text().replace(', prepareSeconds: answer.seconds,\n      runStarted: answer.started', ''))
    assert 'prepareSeconds' not in wrapper.read_text() and 'runStarted' not in wrapper.read_text()
    _commit(root, message='legacy wrapper fixture')
    code, text = _vitest(root, vitest_home)
    assert code == 0, text


def test_the_plan_key_covers_the_modules_of_the_records_the_plan_keeps(tmp_path, monkeypatch):
    # Review of 4.3: the plan keeps health.Issue and sources.Known records by their fields; a change of either module
    # alone must make a new plan, or a cached plan rebuilds records of fields the class no longer has.
    from flowguard.intent import anchors, config, health, owners, sources, vitest
    cfg = config.load_config(tmp_path)
    before = vitest._key(cfg, 'c' * 40, [], 'task')
    real = Path.read_bytes
    for module in (anchors, config, health, owners, sources, vitest):
        target = Path(module.__file__).resolve()
        monkeypatch.setattr(Path, 'read_bytes', lambda self: real(self) + (b'#' if self.resolve() == target else b''))
        assert vitest._key(cfg, 'c' * 40, [], 'task') != before, module.__name__
        monkeypatch.setattr(Path, 'read_bytes', real)
    assert vitest._key(cfg, 'c' * 40, [], 'task') == before


def test_a_task_start_folder_where_the_work_tree_now_has_a_file_of_that_name_starts_the_tests(tmp_path):
    """Planning Tool (2026-11-17), FlowGuard 5.0: the frontend tests did not start because prepare read a component
    folder of the task-start commit as a file (`git cat-file failed ...: bad file`), and check --static stopped the
    same way. A folder there is no file at the task start: the file of that name is new, and its function is
    observed; a file that became a folder of that name is read as removed."""
    _commit(tmp_path, {'package.json': '{"name": "shop", "type": "module"}\n',
                       'src/components/card.ts/index.ts': '// flowguard: same CARD\nexport function card(x: number) { return x + 1; }\n',
                       'src/components/panel.ts': '// flowguard: same PANEL\nexport function panel(x: number) { return x + 2; }\n'})
    code, out = _flowguard(tmp_path, 'new-task')
    assert code == 0, out
    shutil.rmtree(tmp_path / 'src/components/card.ts')
    (tmp_path / 'src/components/panel.ts').unlink()
    _write(tmp_path, {'src/components/card.ts': '// flowguard: same CARD\nexport function card(x: number) { return x + 3; }\n',
                      'src/components/panel.ts/index.ts': '// flowguard: same PANEL\nexport function panel(x: number) { return x + 4; }\n'})
    plan = _prepare(tmp_path)
    assert plan['status'] == 'on', plan
    observed = json.loads(Path(plan['plan']).read_text(encoding='utf-8'))
    assert 'src/components/card.ts' in json.dumps(observed), observed
    code, out = _flowguard(tmp_path, 'check', '--static')
    assert code == 0 and 'cat-file' not in out and out.splitlines()[0].startswith('FlowGuard '), out


def _planned(plan, rel):
    data = json.loads(Path(plan['plan']).read_text(encoding='utf-8'))
    return {point['fn']: point for item, value in data['files'].items() if item.endswith(rel) for point in value['points']}


def test_an_import_of_a_folder_reads_its_index_file_at_the_task_start_too(tmp_path):
    """Planning Tool (2026-11-17), FlowGuard 5.0.0, reported by its agent with this reproduction: `./settings`
    names the folder `src/settings`, whose `index.ts` holds the constant. The import probe tries the exact path
    first; the work-tree reader gives None for a folder and the probe goes on, but the task-start reader read the
    folder's tree as a blob (`git cat-file failed ...: bad file`) and the frontend tests did not start. At the task
    start a folder is no file either: the probe goes on to `index.ts`, read as committed (a work-tree edit of it is
    not taken for the baseline), and an existing file at the exact path that is no script still ends the probe, so
    a `settings.ts` beside it is not taken instead."""
    _commit(tmp_path, {'package.json': '{"name": "app", "type": "module"}\n',
                       'src/policy.ts': 'import { LIMIT } from "./settings";\n// flowguard: same ALLOWS\n'
                                        'export function allows(value: number) {\n  return value <= LIMIT;\n}\n',
                       'src/settings/index.ts': 'export const LIMIT = 3;\n',
                       'src/rules.ts': 'import { CAP } from "./caps";\n// flowguard: same UNDER\n'
                                       'export function under(value: number) {\n  return value <= CAP;\n}\n',
                       'src/caps': 'CAP = 9\n', 'src/caps.ts': 'export const CAP = 7;\n'})
    code, out = _flowguard(tmp_path, 'new-task')
    assert code == 0, out
    _write(tmp_path, {'src/policy.ts': 'import { LIMIT } from "./settings";\n// flowguard: same ALLOWS\n'
                                       'export function allows(value: number) {\n  return value < LIMIT;\n}\n',
                      'src/settings/index.ts': 'export const LIMIT = 5;\n',
                      'src/rules.ts': 'import { CAP } from "./caps";\n// flowguard: same UNDER\n'
                                      'export function under(value: number) {\n  return value < CAP;\n}\n'})
    plan = _prepare(tmp_path)
    assert plan['status'] == 'on', plan
    allows = _planned(plan, 'src/policy.ts')['allows']
    assert allows['old_source'].startswith('const LIMIT = 3;\n') and allows['source'].startswith('const LIMIT = 5;\n'), allows
    under = _planned(plan, 'src/rules.ts')['under']
    assert 'CAP = 7' not in under['old_source'] + under['source'], under


def test_a_red_rule_citing_a_picked_option_names_it_as_the_agents_option_and_the_owners_pick(vitest_home):
    # R105: the vitest report prints a picked source as pytest does, the agent's option and the owner's pick.
    from flowguard.map.requests import store_choice
    root = vitest_home / 'picked-rule'
    root.mkdir()
    store_choice(root, b'A', b'What is the next value?\nA. The input plus one.\nB. The input plus two.\n',
                 ['A. The input plus one.'], identifier='R106')
    _commit(root, {
        'package.json': '{"name":"picked-rule","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            // flowguard: same CALC
            export function calc(x: number) { return x + 1; }
        ''',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {calc} from '../src/sample'; it('actual result',()=>expect(calc(5)).toBeGreaterThan(5));\n",
        'tests/intent/calc.py': '''
            from flowguard.intent import rule
            @rule('CALC_RULE', decides='next value', fields={'x': int}, anchor='CALC', source='R106 picked "The input plus one."')
            def expected(x):
                return x + 1
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='intent fixture baseline')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'CALC_RULE' not in _cli_fixture.last(root), text
    (root / 'src/sample.ts').write_text('// flowguard: same CALC\nexport function calc(x: number) { return x + 2; }\n',
                                        encoding='utf-8')
    code, text = _vitest(root, vitest_home)
    shown = _cli_fixture.last(root)
    assert code == 1 and 'red: rule CALC_RULE: ' in shown, text
    assert ('    CALC_RULE source: owner R106 picked "The input plus one." (the agent\'s option, the owner\'s pick)'
            in shown.splitlines()), shown


def test_a_red_rule_citing_an_option_the_owner_did_not_pick_prints_it_as_written(vitest_home):
    # R105-2: a picked source that does not hold is printed as the rule writes it, never as the owner's pick.
    from flowguard.map.requests import store_choice
    root = vitest_home / 'unpicked-rule'
    root.mkdir()
    store_choice(root, b'A', b'What is the next value?\nA. The input plus one.\nB. The input plus two.\n',
                 ['A. The input plus one.'], identifier='R106')
    _commit(root, {
        'package.json': '{"name":"unpicked-rule","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/sample.ts': '''
            // flowguard: same CALC
            export function calc(x: number) { return x + 1; }
        ''',
        'tests/app.test.ts': "import {it,expect} from 'vitest'; import {calc} from '../src/sample'; it('actual result',()=>expect(calc(5)).toBeGreaterThan(5));\n",
        'tests/intent/calc.py': '''
            from flowguard.intent import rule
            @rule('CALC_RULE', decides='next value', fields={'x': int}, anchor='CALC', source='R106 picked "The input plus two."')
            def expected(x):
                return x + 1
        ''',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='intent fixture baseline')
    (root / 'src/sample.ts').write_text('// flowguard: same CALC\nexport function calc(x: number) { return x + 2; }\n',
                                        encoding='utf-8')
    code, text = _vitest(root, vitest_home)
    shown = _cli_fixture.last(root)
    assert code == 1 and 'red: rule CALC_RULE: ' in shown, text
    assert '    CALC_RULE source: R106 picked "The input plus two."' in shown.splitlines(), shown
    assert "the owner's pick" not in shown, shown


# ---- a vitest preparation that waited for another run's write to the cache (round A of 5.1, PTWF-2) ----------

WAITED = re.compile(r'; waited (\d+) s for \.flowguard/cache/(map|task)\.sqlite \(another FlowGuard run was writing it\); [0-9.]+ s$')


def _over(package, test):
    """src/limit.ts of `package`, its `over` marked as an agreement of its own (7.0: only marked functions are observed)."""
    return f'// flowguard: same {package.upper()}_LIMIT\nexport function over(x: number): boolean {{\n  return x {test};\n}}\n'


def _two_packages(root):
    files = {}
    for package in ('web', 'api'):
        files[f'{package}/package.json'] = '{"name": "%s", "private": true, "type": "module"}\n' % package
        files[f'{package}/src/limit.ts'] = _over(package, '> 3')
    return _commit(root, files)


def test_each_package_s_first_line_says_how_long_its_own_preparation_waited_for_the_cache(tmp_path, monkeypatch, capsys):
    """One plan serves both packages' runs of a change. api prepares first and waits for nothing; web prepares while
    another run holds the cache's write lock, waiting in the note of its start. Each report's first line says its own
    preparation's wait: web's names it, api's, whose plan web wrote last, names none."""
    from flowguard.intent import vitest
    from flowguard.map import common
    from tests.structure.test_transactions import holding
    root = _two_packages(tmp_path / 'pt')
    assert _flowguard(root, 'check', '--static')[0] == 0        # the map and the task baseline exist
    (root / 'web/src/limit.ts').write_text(_over('web', '>= 3'), encoding='utf-8', newline='\n')
    monkeypatch.setattr(common, 'CACHE_NOTICE', 0.5)
    api = vitest.prepare(str(root), str(root / 'api'))
    holder = holding(root / '.flowguard/cache/task.sqlite', 'IMMEDIATE', 2)
    try:
        web = vitest.prepare(str(root), str(root / 'web'))
    finally:
        holder.communicate(timeout=30)
    assert api['status'] == web['status'] == 'on' and api['plan'] == web['plan'], (api, web)
    capsys.readouterr()
    titles = {}
    for package, preparation in (('api', api), ('web', web)):
        observations = tmp_path / f'obs-{package}'
        observations.mkdir()
        monkeypatch.setenv('FLOWGUARD_VITEST_PREPARE_SECONDS', str(preparation['seconds']))
        vitest.report(str(root), preparation['plan'], str(observations), str(root / package))
        titles[package] = capsys.readouterr().out.splitlines()[0]
    assert 'waited' not in titles['api'], titles
    found = WAITED.search(titles['web'])
    assert found and titles['web'].startswith('FlowGuard ') and int(found[1]) <= 2, titles


def _titles(root, tmp_path, monkeypatch, capsys, plan, run):
    """The first line of each package's report of one run of the change."""
    from flowguard.intent import vitest
    monkeypatch.setenv('FLOWGUARD_VITEST_PREPARE_SECONDS', '1')
    capsys.readouterr()
    titles = {}
    for package in ('web', 'api'):
        observations = tmp_path / f'obs-{run}-{package}'
        observations.mkdir()
        vitest.report(str(root), plan, str(observations), str(root / package))
        titles[package] = capsys.readouterr().out.splitlines()[0]
    return titles


def test_both_packages_whose_preparations_waited_for_the_cache_say_so_each(tmp_path, monkeypatch, capsys):
    """Round A of 5.1 (PTWF-2): both packages' vitest runs of one change prepare at once while another run writes the
    cache, and both wait. The first fix kept the waits in the plan both packages share: api's preparation, which built
    the plan, removed every plan-*.json after web's preparation had written this one, so web's waits were lost and only
    api's first line said it waited (the Planning Tool shape, 3 of 3 rounds with real vitest). Forced here: web prepares
    behind one holder, in a process of its own as vitest starts it, while api builds the plan; then api notes its start
    behind another. Each package's waits are in its own slot of the last runs, and the plan web's run reads stays."""
    from contextlib import closing
    import sqlite3
    import threading
    from flowguard.intent import vitest
    from flowguard.map import common
    root = _two_packages(tmp_path / 'pt')
    assert _flowguard(root, 'check', '--static')[0] == 0
    for package in ('web', 'api'):
        (root / f'{package}/src/limit.ts').write_text(_over(package, '>= 3'), encoding='utf-8', newline='\n')
    monkeypatch.setattr(common, 'CACHE_NOTICE', 0.5)
    built, prepared = vitest.plan, {}
    boot = ('import sys\nfrom flowguard.map import common\ncommon.CACHE_NOTICE = 0.5\n'
            'from flowguard.intent.vitest import main\nraise SystemExit(main(sys.argv[1:]))\n')
    def plan(*args, **kwargs):
        # api builds the plan: web's preparation runs meanwhile, behind a holder
        # Keep the write lock until web actually encounters it. A fixed delay can expire during imports.
        with closing(sqlite3.connect(root / '.flowguard/cache/map.sqlite')) as holder:
            holder.execute('BEGIN IMMEDIATE')
            command = [sys.executable, '-c', boot, 'prepare', '--root', str(root), '--package', str(root / 'web')]
            with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  encoding='utf-8', env=_environment()) as child:
                watchdog = threading.Timer(120, child.kill)
                watchdog.start()
                try:
                    notes = []
                    for line in child.stderr:
                        notes.append(line)
                        if line.startswith('flowguard: waiting for ') and 'map.sqlite (' in line:
                            holder.rollback()
                            break
                    stdout, stderr = child.communicate()
                finally:
                    watchdog.cancel()
                    watchdog.join()
                stderr = ''.join(notes) + stderr
                assert child.returncode == 0 and 'flowguard: waiting for ' in stderr, stdout + stderr
        prepared['web'] = json.loads(stdout.splitlines()[-1])
        data = built(*args, **kwargs)
        task.execute('BEGIN IMMEDIATE')  # what api's start waits for
        return data
    monkeypatch.setattr(vitest, 'plan', plan)
    task_path = root / '.flowguard/cache/task.sqlite'
    with closing(sqlite3.connect(task_path, check_same_thread=False)) as task, monkeypatch.context() as wait:
        announce = common._waiting
        def release_after_notice(path):
            announce(path)
            if path.samefile(task_path):
                task.rollback()
        wait.setattr(common, '_waiting', release_after_notice)
        api = vitest.prepare(str(root), str(root / 'api'))
    web = prepared['web']
    assert api['status'] == web['status'] == 'on' and api['plan'] == web['plan'] and Path(web['plan']).is_file(), (api, web)
    titles = _titles(root, tmp_path, monkeypatch, capsys, web['plan'], 1)
    for package, title in titles.items():
        found = WAITED.search(title)
        assert found and int(found[1]) <= 2, (package, titles)
        assert found[2] == {'web': 'map', 'api': 'task'}[package], (package, titles)


def test_a_package_whose_preparation_did_not_wait_says_none_when_another_prepares_meanwhile(tmp_path, monkeypatch, capsys):
    """Round A of 5.1 (PTWF-2): the first fix read the plan's waits, added its own and wrote them back under no lock.
    In run 1 of a change web's preparation waits 2 s; in run 2 web prepares between api's read and api's write of the
    plan, so the plan got web's slot of run 1 back, and web's run 2, which waited for nothing, said `waited 2 s`. Each
    preparation now notes its waits in its own slot, under the cache's write lock: neither run-2 line says a wait."""
    from flowguard.intent import vitest
    from flowguard.map import common
    from tests.structure.test_transactions import holding
    root = _two_packages(tmp_path / 'pt')
    assert _flowguard(root, 'check', '--static')[0] == 0
    (root / 'web/src/limit.ts').write_text(_over('web', '>= 3'), encoding='utf-8', newline='\n')
    monkeypatch.setattr(common, 'CACHE_NOTICE', 0.5)
    holder = holding(root / '.flowguard/cache/map.sqlite', 'IMMEDIATE', 2)
    try:
        web = vitest.prepare(str(root), str(root / 'web'))
    finally:
        holder.communicate(timeout=30)
    vitest.prepare(str(root), str(root / 'api'))
    first = _titles(root, tmp_path, monkeypatch, capsys, web['plan'], 1)
    assert WAITED.search(first['web']) and 'waited' not in first['api'], first
    written = common.atomic_write_text
    def interleaved(path, text, *args, **kwargs):      # run 2: web prepares inside api's write of the plan
        monkeypatch.setattr(common, 'atomic_write_text', written)
        assert vitest.prepare(str(root), str(root / 'web'))['status'] == 'on'
        return written(path, text, *args, **kwargs)
    monkeypatch.setattr(common, 'atomic_write_text', interleaved)
    vitest.prepare(str(root), str(root / 'api'))
    second = _titles(root, tmp_path, monkeypatch, capsys, web['plan'], 2)
    assert 'waited' not in second['web'] and 'waited' not in second['api'], second


def test_a_later_preparation_never_removes_the_plan_a_running_report_reads(tmp_path, monkeypatch, capsys):
    """Round A of 5.1, FD2 open 2 (R85: a project's vitest run must not fail because of FlowGuard): web's vitest run is
    in its tests when an edit lands and api's run prepares the new state of the change. api's preparation removed every
    other plan-*.json, and web's report then stopped with `FileNotFoundError: ... plan-....json` (with real vitest:
    `FAIL |flowguard| session.test.mjs > FlowGuard execution side`, `Tests 1 failed | 2 passed (3)`, exit 1). A
    preparation removes only unleased plans. Web's stays while it runs, including when a second web/ run starts.
    It goes with the next preparation after web
    reported, and a plan gone anyway (by hand) is one not compared line of the report, which exits 0 and fails no
    session test."""
    import sqlite3
    from contextlib import closing
    from flowguard.intent import vitest
    root = _two_packages(tmp_path / 'pt')
    assert _flowguard(root, 'check', '--static')[0] == 0
    (root / 'web/src/limit.ts').write_text(_over('web', '>= 3'), encoding='utf-8', newline='\n')
    web = vitest.prepare(str(root), str(root / 'web'))
    (root / 'api/src/limit.ts').write_text(_over('api', '>= 4'), encoding='utf-8', newline='\n')      # an edit meanwhile: another state
    api = vitest.prepare(str(root), str(root / 'api'))
    assert web['status'] == api['status'] == 'on' and web['plan'] != api['plan'] and Path(web['plan']).is_file(), (web, api)
    # The second web/ run replaces the first run's start note. The first run's plan remains leased.
    assert vitest.prepare(str(root), str(root / 'web'))['plan'] == api['plan'] and Path(web['plan']).is_file()
    capsys.readouterr()
    observations = tmp_path / 'obs-web'
    observations.mkdir()            # a test called the marked function: its edit gives the same answer
    (observations / 'obs-1-1.jsonl').write_text(json.dumps(dict(id='typescript/web/src/limit.ts:over', args=[4], result=True)) + '\n',
                                               encoding='utf-8')
    monkeypatch.setenv('FLOWGUARD_VITEST_PREPARE_SECONDS', str(web['seconds']))
    assert vitest.report(str(root), web['plan'], str(observations), str(root / 'web')) == 0
    shown = capsys.readouterr().out.splitlines()
    assert ': 0 red; ' in shown[0] and not [line for line in shown if line.startswith('not compared')], shown
    # web reported, so no run reads its plan now: the next preparation removes it, never api's
    assert vitest.prepare(str(root), str(root / 'api'))['plan'] == api['plan']
    assert not Path(web['plan']).exists() and Path(api['plan']).is_file()
    Path(api['plan']).unlink()          # gone anyway: the run's calls are not compared, said once
    observations = tmp_path / 'obs-api'
    observations.mkdir()
    monkeypatch.setenv('FLOWGUARD_VITEST_PREPARE_SECONDS', str(api['seconds']))
    assert vitest.report(str(root), api['plan'], str(observations), str(root / 'api'), in_test=True) == 0
    saved = json.loads((observations / vitest.SESSION).read_text(encoding='utf-8'))
    name = Path(api['plan']).name
    assert (saved['status'], saved['red']) == (0, 0) and saved['text'].splitlines()[1:] == [
        'not compared: the calls this vitest run recorded (its plan was removed after its preparation) -> not a failure'], saved
    assert ': 0 red, 1 not compared; ' in saved['text'].splitlines()[0], saved
    with closing(sqlite3.connect(root / '.flowguard/cache/task.sqlite')) as con:        # api's slot: its report replaced its note
        last = json.loads(con.execute('SELECT v FROM meta WHERE k = ?', ('last_lines:vitest:api',)).fetchone()[0])
    assert 'started' not in last and last['lines'][0]['detail'] == [
        f'its plan was removed after its preparation (.flowguard/cache/vitest/{name})'], last


def _overlapping_apps(root):
    files = {'pyproject.toml': '[tool.flowguard]\n'}
    for package in ('web', 'api'):
        files.update({
            f'{package}/package.json': json.dumps(dict(name=package, private=True, type='module',
                                                       devDependencies={'vitest': VITEST})),
            f'{package}/src/a.ts': _addend(package, 1),
        })
    return _commit(root, files)


def _addend(package, addend):
    """src/a.ts of `package`, its `f` marked as an agreement of its own (7.0: only marked functions are observed)."""
    return f'// flowguard: same {package.upper()}_F\nexport function f(x: number): number {{ return x + {addend}; }}\n'


def _edit_addend(root, package, addend):
    _write(root, {f'{package}/src/a.ts': _addend(package, addend)})


def _lease_report(root, plan, package, result):
    code, text = _report(root, plan['plan'], package=package,
                         records=[dict(id=f'typescript/{package}/src/a.ts:f', args=[1], result=result)])
    assert code == 0, text
    return text


def _lease_rows(root):
    from flowguard.intent.cache import task_reader
    from flowguard.intent.config import load_config

    with task_reader(load_config(root).cache / 'task.sqlite') as con:
        row = con.execute("SELECT v FROM meta WHERE k = 'vitest_leases'").fetchone()
    return json.loads(row[0]) if row else []


def test_same_package_overlap_preserves_plans_after_another_package_prepares_and_reports(tmp_path):
    from flowguard.intent import vitest

    root = _overlapping_apps(tmp_path)
    assert _flowguard(root, 'new-task')[0] == 0
    _edit_addend(root, 'web', 2)
    first = vitest.prepare(root, root / 'web')
    _edit_addend(root, 'web', 3)
    second = vitest.prepare(root, root / 'web')
    _edit_addend(root, 'api', 4)
    third = vitest.prepare(root, root / 'api')
    assert len({plan['plan'] for plan in (first, second, third)}) == 3

    api_report = _lease_report(root, third, 'api', 5)
    first_report = _lease_report(root, first, 'web', 3)

    _edit_addend(root, 'api', 5)
    fourth = vitest.prepare(root, root / 'api')
    assert Path(fourth['plan']).is_file()
    second_report = _lease_report(root, second, 'web', 4)
    for (result, text) in [(3, first_report), (4, second_report), (5, api_report)]:
        assert f'(x=1) was 2, now {result}' in text and 'its plan was removed' not in text, (first_report, second_report, api_report)
    remaining, = _lease_rows(root)
    assert remaining[0] == Path(fourth['plan']).relative_to(root).as_posix()
    assert Path(fourth['plan']).is_file() and not Path(first['plan']).exists()
    _lease_report(root, fourth, 'api', 6)
    assert _lease_rows(root) == []

    _edit_addend(root, 'api', 6)
    final = vitest.prepare(root, root / 'api')
    path = Path(final['plan'])
    assert set(path.parent.glob('plan-*.json')) == {path}


def test_next_preparation_reclaims_an_expired_lease_and_a_late_report_stays_green(tmp_path):
    import time
    from flowguard.intent import cache, vitest
    from flowguard.intent.config import load_config

    root = _overlapping_apps(tmp_path)
    assert _flowguard(root, 'new-task')[0] == 0
    _edit_addend(root, 'web', 2)
    prior = vitest.prepare(root, root / 'web')['plan']
    relative = Path(prior).relative_to(root).as_posix()
    with cache.task_writer(load_config(root)) as con:
        cache.put_meta(con, 'vitest_leases', json.dumps([[relative, time.time() - 25 * 60 * 60]]))
    _edit_addend(root, 'web', 3)
    current = vitest.prepare(root, root / 'web')['plan']
    assert current != prior and not Path(prior).exists()
    lease, = _lease_rows(root)
    assert lease[0] == Path(current).relative_to(root).as_posix()

    status, outcome = _report(root, prior, package='web', in_test=True)
    assert status == outcome['red'] == 0, outcome
    assert outcome['text'].splitlines()[1:] == [
        'not compared: the calls this vitest run recorded (its plan was removed after its preparation) -> not a failure']
    assert _lease_rows(root) == [lease]


def test_vitest_retry_reuses_its_verdict_and_returns_only_one_lease(vitest_home):
    from flowguard.intent import vitest

    root = _overlapping_apps(vitest_home / 'lease-retry')
    _write(root, {
        'web/src/a.ts': '// flowguard: same AMOUNT ref\nexport function f(x: number) { return x + 1; }\n',
        'web/src/copy.ts': '// flowguard: same AMOUNT\nexport function copy(x: number) { return x + 1; }\n',
        'web/tests/a.test.ts': "import { expect, it } from 'vitest';\nimport { f } from '../src/a';\n"
                               "import { copy } from '../src/copy';\nit('calls both', () => {\n"
                               '  expect(f(1)).toBe(2); expect(copy(1)).toBeGreaterThan(1);\n});\n',
    })
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='fixture with wired tests')
    assert _flowguard(root, 'new-task')[0] == 0
    copy = root / 'web/src/copy.ts'
    copy.write_text(copy.read_text(encoding='utf-8').replace('x + 1', 'x + 2'), encoding='utf-8')
    held = Path(vitest.prepare(root, root / 'web')['plan'])
    original, = _lease_rows(root)
    code, text = _vitest(root / 'web', vitest_home, '--retry=2', '--maxWorkers=2', '--reporter=default')
    assert code == 1 and '(retry x2)' in text and 'red: same AMOUNT' in text, text
    pending, = _lease_rows(root)
    assert pending[0] == original[0] == held.relative_to(root).as_posix()
    assert pending == original, (original, pending)

    _edit_addend(root, 'api', 4)
    vitest.prepare(root, root / 'api')
    assert held.is_file() and pending in _lease_rows(root)


def test_overlapping_real_vitest_runs_compare_each_prepared_source(vitest_home):
    import time
    from flowguard.intent import cache, vitest
    from flowguard.intent.config import load_config

    root = _overlapping_apps(vitest_home / 'lease-overlap')
    test = '''
        import { existsSync, writeFileSync } from 'node:fs';
        import { expect, it } from 'vitest';
        import { f } from '../src/a';

        it('returns the prepared value', async () => {
            expect(f(1)).toBe(Number(process.env.EXPECTED));
            if (process.env.GATE) {
                writeFileSync(process.env.READY, 'called f');
                while (!existsSync(process.env.GATE)) {
                    await new Promise(resolve => setTimeout(resolve, 25));
                }
            }
        }, 120000);
    '''
    _write(root, {f'{package}/tests/a.test.ts': test for package in ('web', 'api')})
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='fixture with wired tests')
    assert _flowguard(root, 'new-task')[0] == 0
    gate, ready = root / 'continue-first', root / 'first-called'
    command = [_tool('node'), str(vitest_home / 'node_modules/vitest/vitest.mjs'), 'run', '--maxWorkers=2']
    processes = []

    def run(package, expected, **environment):
        process = subprocess.Popen(command, cwd=root / package, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   encoding='utf-8', env=dict(_environment(), EXPECTED=str(expected), **environment))
        processes.append(process)
        return process

    def wait_for_launch(process, ready_when):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if ready_when() or process.poll() is not None:
                return
            time.sleep(0.025)
        raise AssertionError('the running fixture did not reach its preparation or call')

    def finish(process, package, expected):
        raw, _ = process.communicate(timeout=120)
        text = display_text(ANSI.sub('', raw))
        assert process.returncode == 0 and 'its plan was removed' not in text, text
        assert any(line.startswith(f'changed: f ({package}/src/a.ts:2): (x=1) was 2, now {expected}')
                   for line in _block(text)), text

    try:
        _edit_addend(root, 'web', 2)
        first = run('web', 3, GATE=str(gate), READY=str(ready))
        wait_for_launch(first, lambda: ready.is_file() and bool(_lease_rows(root)))
        assert ready.is_file() and first.poll() is None
        first_lease, = _lease_rows(root)

        _edit_addend(root, 'web', 3)
        second = run('web', 4)
        wait_for_launch(second, lambda: any(row != first_lease for row in _lease_rows(root)))
        earlier = _lease_rows(root)
        _edit_addend(root, 'api', 4)
        third = run('api', 5)
        wait_for_launch(third, lambda: any(row not in earlier for row in _lease_rows(root)))
        finish(second, 'web', 4)
        finish(third, 'api', 5)
        assert _lease_rows(root) == [first_lease] and first.poll() is None

        gate.touch()
        finish(first, 'web', 3)
    finally:
        gate.touch()
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=30)

    assert _lease_rows(root) == []
    last_web = report_slot(load_config(root), 'vitest:web')
    assert any(line['kind'] == 'changed' and 'now 3' in line['text'] for line in last_web['lines']), last_web
    _edit_addend(root, 'api', 6)
    next_plan = Path(vitest.prepare(root, root / 'api')['plan'])
    assert set(next_plan.parent.glob('plan-*.json')) == {next_plan}

    control = root / 'native.config.mjs'
    control.write_text("export default { test: { include: ['tests/a.test.ts'] } };\n", encoding='utf-8')
    native = subprocess.run([*command, '--config', str(control)], cwd=root / 'web', capture_output=True,
                            encoding='utf-8', timeout=120, env=dict(_environment(), EXPECTED='4'))
    assert native.returncode == 0, native.stdout + native.stderr
    assert '1 passed' in native.stdout and 'FlowGuard execution side' not in native.stdout, native.stdout


def test_a_vitest_run_whose_preparation_waited_for_the_cache_says_so_in_its_first_line(vitest_home):
    """Round A of 5.1: vitest shows a successful preparation's stderr nowhere, so its `flowguard: waiting for ...` line
    (which check --static and pytest print) was lost: the run paused before RUN and its title only reported a longer
    time. Another run holds the cache's write lock while this package's vitest run prepares; its first line says how
    long the preparation waited and for what, and a run that waited for nothing says nothing of it."""
    from tests.structure.test_transactions import holding
    root = vitest_home / 'waited'
    _commit(root, {'package.json': '{"name":"waited","private":true,"type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
                   'src/limit.ts': '// flowguard: same OVER\nexport function over(x: number): boolean {\n  return x > 3;\n}\n',
                   'tests/limit.test.ts': "import { it, expect } from 'vitest';\nimport { over } from '../src/limit';\n"
                                          "it('over', () => { expect(over(4)).toBe(true); });\n"})
    assert _flowguard(root, 'init')[0] == 0
    _commit(root, message='wired')
    assert _flowguard(root, 'check', '--static')[0] == 0        # the map is current: the next build writes the edit only
    (root / 'src/limit.ts').write_text('// flowguard: same OVER\nexport function over(x: number): boolean {\n  return x > 3 && x < 99;\n}\n',
                                       encoding='utf-8', newline='\n')
    holder = holding(root / '.flowguard/cache/map.sqlite', 'IMMEDIATE', 10)    # past CACHE_NOTICE (5 s) on a slow start
    try:
        code, text = _vitest(root, vitest_home)
    finally:
        holder.communicate(timeout=30)
    shown = _block(text)
    found = WAITED.search(shown[0])
    assert code == 0 and found and 5 <= int(found[1]) <= 10, text
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'waited' not in _block(text)[0], text


def test_init_recommends_a_scoped_vitest_script_when_discovery_can_reach_another_suite(tmp_path):
    static = 'flowguard.static.test.mjs'
    scripts = {
        'test': 'vitest run',
        'test:unit': f'vitest run tests/unit {static}',
        'test:integration': 'vitest run tests/integration',
    }
    starts = _script_packages(tmp_path, {
        'scoped': (scripts, ['tests/unit', 'tests/integration']),
        'unscoped': ({**scripts, 'test:unit': 'vitest run ./'}, ['tests/unit', 'tests/integration']),
        'default': ({'test': 'vitest run'}, ['tests/unit']),
    })
    _write(tmp_path, {'AGENTS.md': 'Run `npm run test:unit` in `scoped/`.\n'
                                  'Do not run `npm test` in `scoped/` or its integration tests.\n'})
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0, text
    assert _says(text, 'scoped', 'npm run test:unit') == 'npm run test:unit', text
    assert 'Run it from scoped/.' in text, text
    assert _says(text, 'unscoped', None) is None, text
    assert 'unscoped/package.json script "test" may discover separate suites' in text, text
    assert 'unscoped/package.json script "test:unit" may discover separate suites' in text, text
    assert _says(text, 'default', 'npm test') == 'npm test', text
    for folder, contents in starts.items():
        assert (tmp_path / folder / 'package.json').read_text(encoding='utf-8') == contents
    assert 'Do not run `npm test`' in (tmp_path / 'AGENTS.md').read_text(encoding='utf-8')


def test_a_nearer_ignored_typescript_config_changes_the_plan_key(tmp_path):
    from flowguard.intent import vitest
    from flowguard.intent.config import load_config
    from flowguard.map.inventory import list_files

    _commit(tmp_path, {
        '.gitignore': 'src/tsconfig.json\n',
        'src/file.ts': 'export function read() { return 1; }\n',
        'tsconfig.json': '{"compilerOptions":{"paths":{"@/*":["initial/*"]}}}',
    })
    cfg = load_config(tmp_path)
    first = vitest._key(cfg, 'c' * 40, [], 'task')
    config = tmp_path / 'src/tsconfig.json'
    config.write_text('{"compilerOptions":{"paths":{"@/*":["nearby/*"]}}}', encoding='utf-8')
    assert 'src/tsconfig.json' not in list_files(tmp_path)
    assert vitest._key(cfg, 'c' * 40, [], 'task') != first
    config.unlink()
    assert vitest._key(cfg, 'c' * 40, [], 'task') == first


def test_vitest_reports_ledger_weakening_from_its_own_static_receipt(tmp_path, monkeypatch):
    from flowguard.intent import ledger

    rule = 'An absent amount appears as unknown when loading a preview.'
    source = (
        'export function load(values: Record<string, number>, strict: boolean) {\n'
        '  try { return values.amount; }\n'
        '  catch (error) {\n'
        '    if (strict) throw error;\n'
        '    return null;\n'
        '  }\n'
        '}\n'
    )
    entry = ledger._entry_lines('src/a.ts:load:any', 1,
                                reason='an optional amount is unknown while a record is opened in preview mode',
                                rule=dict(file='policy.txt', text=rule))
    root = _commit(tmp_path / 'project', {
        'package.json': '{"name":"preview","type":"module","scripts":{"test":"vitest run"}}\n',
        'src/a.ts': source + '\n// flowguard: same LIMIT ref\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
        'policy.txt': rule + '\n',
        ledger.LEDGER: ledger.HEADER + '\n'.join(entry) + '\n',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    _commit(root, message='wire the optional adapter before changing a handler')
    edited = root / 'src/a.ts'
    edited.write_text(edited.read_text(encoding='utf-8').replace('    if (strict) throw error;\n', ''), encoding='utf-8')

    receipt = tmp_path / 'static.json'
    with monkeypatch.context() as bridge:
        bridge.setenv('FLOWGUARD_LINES', str(receipt))
        code, text = _flowguard(root, 'check', '--static')
        assert code == 0, text
    static = json.loads(receipt.read_text(encoding='utf-8'))
    code, text = _report(root, _prepare(root)['plan'], static=static)
    assert code == 0, text
    advisory, = [row for row in text.splitlines() if row.startswith('loosened: ')]
    assert 'a.ts:load:any handler no longer passes on the error at a.ts:3' in advisory
    assert 'ledger fallback routing ' in _cli_fixture.last(root)


def test_vitest_checks_a_same_agreement_named_by_its_static_receipt(tmp_path, monkeypatch):
    root = _commit(tmp_path / 'project', {
        'package.json': '{"name":"coverage","type":"module","scripts":{"test":"vitest run"}}\n',
        'src/a.ts': '// flowguard: same LIMIT ref\nexport function over(x: number) { return x > 3; }\n',
        'src/b.ts': '// flowguard: same LIMIT\nexport function enough(x: number) { return x > 3; }\n',
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    _commit(root, message='enable the optional Vitest adapter')
    edited = root / 'src/b.ts'
    edited.write_text(edited.read_text(encoding='utf-8').replace('x > 3', 'x >= 3'), encoding='utf-8')

    code, text = _flowguard(root, 'check', '--static')
    assert code == 0 and 'not checked in this run: same LIMIT ' in text, text
    assert 'the project tests with the FlowGuard plugin compare them' in text, text
    receipt = tmp_path / 'static.json'
    with monkeypatch.context() as bridge:
        bridge.setenv('FLOWGUARD_LINES', str(receipt))
        code, text = _flowguard(root, 'check', '--static')
        assert code == 0, text
    static = json.loads(receipt.read_text(encoding='utf-8'))
    records = [dict(id='typescript/src/a.ts:over', args=[4], result=True)]
    code, text = _report(root, _prepare(root)['plan'], records=records, static=static)
    assert code == 1 and 'red: same LIMIT' in text, text
    assert 'not checked in this run:' not in text, text

    (root / 'vitest.config.mjs').write_text('export default {};\n', encoding='utf-8')
    code, text = _flowguard(root, 'check', '--static')
    assert code == 0 and 'check the other copies by hand' in text, text

    from flowguard.intent.cli import _agreement_steps
    from flowguard.intent.config import load_config
    from flowguard.structure.readers import common

    def missing_parser(*_):
        raise ModuleNotFoundError('optional parser unavailable')

    monkeypatch.setattr(common, 'parse', missing_parser)
    candidate = signals.Line(signals.NOT_CHECKED, 'same:LIMIT', 'typescript/src/b.ts:enough',
                             'same LIMIT (src/b.ts:2)', places=('src/b.ts:2',))
    line, = _agreement_steps(load_config(root), [candidate])
    assert line.step == 'check the other copies by hand'
    assert 'ModuleNotFoundError: optional parser unavailable' in line.detail[0]


def test_vitest_counts_only_edited_functions_outside_agreements_in_the_selected_tests(vitest_home):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    source = ('\ufeff"use client"; const title = globalThis.String("\\u0061");\r\n'
              'export function live(x: number) { "use strict"; return x + 1 }\r\n'
              'export const missed = (x: number) => x - 1\r\n'
              'export function untouched() { return 1 }\r\n')
    root = _commit(vitest_home / 'edited-entries', {
        'package.json': '{"name":"edited","type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/calc.ts': source,
        'tests/calc.test.ts': """
            import { expect, it } from 'vitest'
            import { live, missed } from '../src/calc'
            const outside = missed(4)
            it('first', () => { expect(live(3)).toBe(5); expect(outside).toBe(2) })
            it('second', () => { expect(missed(3)).toBe(1) })
        """,
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    _commit(root, message='enable the adapter')
    _write(root, {'src/calc.ts': source.replace('+ 1', '+ 2').replace('- 1', '- 2')})
    cfg = load_config(root)
    code, text = _vitest(root, vitest_home, '-t', '^first$')
    assert code == 0 and 'partial run' in _block(text)[0] and 'edited function' not in text, text
    shown = _cli_fixture.last(root)
    assert '1 edited function ran in no test of this run\n    src/calc.ts:3 missed' in shown, shown
    saved = report_slot(cfg, cache.vitest_scope(cfg, root, partial=True))
    assert not saved.get('function_tests') and saved['timing']['changed'] == 0, saved
    assert not saved.get('handler_reach')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and _block(text)[1:] == [], text
    assert 'edited function' not in _cli_fixture.last(root)


def test_a_transformed_second_instance_cannot_make_an_edited_function_look_uncalled(vitest_home):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    source = 'export function fee() {return 1}\nexport function spare() {return 1}\n'
    root = _commit(vitest_home / 'edited-variants', {
        'package.json': '{"name":"variants","type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'src/calc.js': source,
        'tests/calc.test.js': """
            import { expect, it } from 'vitest'
            import { fee as other } from '../src/calc.js'
            import { fee } from '../src/calc.js?twice'
            it('variant', () => { expect(typeof other).toBe('function'); expect(fee()).toBe(2) })
        """,
    })
    code, text = _flowguard(root, 'init')
    assert code == 0, text
    config = root / 'vitest.config.mjs'
    first = r"""test: { experimental: { fsModuleCache: true } }, plugins: [{
        name: 'earlier', enforce: 'pre',
        transform(code, id) { if (id.includes('calc.js?twice')) return '// header\n' + code }
    },"""
    config.write_text(config.read_text(encoding='utf-8').replace('plugins: [', first), encoding='utf-8')
    _commit(root, message='load two instances of the same file')
    _write(root, {'src/calc.js': source.replace('1', '2')})
    cfg = load_config(root)
    for selection in ((), ('tests/calc.test.js',)):
        code, text = _vitest(root, vitest_home, *selection)
        assert code == 0 and 'edited function' not in text, text
        saved = report_slot(cfg, cache.vitest_scope(cfg, root, partial=bool(selection)))
        assert saved['tests']['edit_variant'] is True and saved['untested_edits'].keys() == {'unavailable'}
        shown = _cli_fixture.last(root)
        assert 'edited functions: not counted (a Vitest transform' in shown and 'ran in no test' not in shown, shown


def test_edit_observation_needs_current_source_and_all_selected_workers(tmp_path):
    from flowguard.intent import vitest
    from flowguard.intent.config import load_config

    source = 'export class A { read() { return 1 } }\nexport const write = x => ({value: x + 1})\n'
    _commit(tmp_path, {'web/a.js': source, 'admin/a.js': source})
    _write(tmp_path, {file: source.replace('1', '2') for file in (
        'web/a.js', 'admin/a.js', 'web/a.test.js', 'web/a.spec.js', 'web/__tests__/helper.js')})
    plan = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))
    path = tmp_path / 'web/a.js'
    assert set(plan['files']) == {path.as_posix(), (tmp_path / 'admin/a.js').as_posix()}
    sites = plan['files'][path.as_posix()]['edits']['sites']
    read, write = [site['id'] for site in sites]
    cfg = load_config(tmp_path)
    tests = dict(total_files=3, selection_known=True, filters=['file'], end=None,
                 modules={task: dict(file=f'{task}.test.js', project='', state='passed', errors=0,
                                     cases={task: dict(name=task, name_match=True, state='passed')})
                          for task in ['first', 'second']})
    workers = [dict(handler_tests=['first'], handler_sites={read: [], write: []}),
               dict(handler_tests=['second'], handler_sites={read: ['second'], write: []})]

    def result(records, problems=()):
        return vitest._untested_edits(cfg, plan, records, tests, vitest._test_report(tests), path.parent, problems)

    assert result(workers) == {'missed': ['web/a.js:2 write']}
    assert result([workers[0], dict(handler_tests=['second'], handler_sites={})]) == {
        'missed': ['web/a.js:1 A.read', 'web/a.js:2 write']}
    assert result(workers[:1]).keys() == {'unavailable'}
    assert result(workers + workers[:1]).keys() == {'unavailable'}
    assert result(workers, ['worker write failed']).keys() == {'unavailable'}
    assert result([dict(handler_tests=['first', 'second'], handler_sites={})]) == {'unobserved': ['web/a.js']}
    # A module no worker registered cannot erase the sites observed in the other module.
    assert vitest._untested_edits(cfg, plan, workers, tests, vitest._test_report(tests), None, ()) == {
        'missed': ['web/a.js:2 write'], 'unobserved': ['admin/a.js']}
    with pytest.raises(ValueError, match='Vitest test evidence'):
        vitest._validate_worker_tests(dict(tests, edit_variant=1))
    plan['files'][path.as_posix()]['edits']['safe'] = False
    assert result(workers).keys() == {'unavailable'}
    plan['files'][path.as_posix()]['edits']['safe'] = True
    path.write_text(source, encoding='utf-8')
    assert 'changed during the run' in result(workers)['unavailable']
    path.unlink()
    assert 'a.js' in result(workers)['unavailable']


def test_edit_observation_distinguishes_same_line_accessors_and_respects_module_bindings(tmp_path):
    _commit(tmp_path, {'a.js': '', 'shadow.js': ''})
    source = '/* 🍐 */ export class A { get n() { return 1 } set n(v) { this.value = v } }'
    _write(tmp_path, {'a.js': source, 'shadow.js': 'const globalThis = {}; ' + source})
    files = json.loads(Path(_prepare(tmp_path)['plan']).read_text(encoding='utf-8'))['files']
    edits = files[(tmp_path / 'a.js').as_posix()]['edits']
    assert edits['safe']
    assert [s['label'] for s in edits['sites']] == [
        f'a.js:1:{source.index(word) + 1} A.n' for word in ('get n', 'set n')]
    assert not files[(tmp_path / 'shadow.js').as_posix()]['edits']['safe']


def test_ts_catch_reach_recorded_per_test(vitest_home):
    """A ledger alone enables observation. Two catches can share a key and a line, and two tests can share a name."""
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    # Display columns count characters, even when the byte and UTF-16 offsets used during transformation differ.
    pair = ('  try { if (!raw) throw "🍐"; } catch (globalThis) { return globalThis; } '
            'try { return JSON.parse(raw); } catch { return null; }')
    first, second = pair.index('catch') + 1, pair.rindex('catch') + 1
    root = _commit(vitest_home / 'catch-reach', {
        'package.json': '{"name":"catch-reach","type":"module","devDependencies":{"vitest":"' + VITEST + '"}}',
        'pyproject.toml': '[tool.flowguard.ledger]\npaths = ["src"]\n',
        'src/read.ts': '\ufeffexport function read(raw: string) {\r\n' + pair + '\r\n}\r\n',
        'src/errors.js': '''
            export function detail() {
              try { throw { value: 7 }; }
              catch ({ value }) /* { */ { return value; }
            }
            export function fallback() {
              try { throw 3; }
              catch { const globalThis = 8; return globalThis; }
            }
            export function reason(error) {
              try { rethrow(error); }
              catch (caught) { return caught; }
            }
            function rethrow(error) {
              try { throw error; } catch (caught) { throw caught; }
            }
        ''',
        'src/offline.ts': '''
            export function offline(raw: string) {
              try { return JSON.parse(raw); }
              catch { return false; }
            }
        ''',
        'tests/read.test.ts': '''
            import { expect, it } from 'vitest';
            import { read } from '../src/read';
            import { read as variant } from '../src/read?v2';
            import text from '../src/read?raw';
            const outside = read('');
            it('duplicate', () => {
              for (let i = 0; i < 25; ++i) expect(read('')).toBe('🍐');
            });
            it('duplicate', () => {
              expect(text).toContain('export function read');
              expect(text).not.toContain('__flowguard');
              const original = globalThis;
              let value;
              try {
                original.globalThis = undefined;
                value = variant('');
              } finally {
                original.globalThis = original;
              }
              expect(value).toBe('🍐');
            });
            it('normal', () => {
              expect(outside).toBe('🍐');
              expect(read('42')).toBe(42);
              // A detached copy has no module bindings. Neither it nor the recorder may change the answer.
              const detached = Function('return (' + read.toString() + ')')();
              expect(detached('broken')).toBe(null);
            });
        ''',
        'tests/errors.test.ts': '''
            import { expect, it } from 'vitest';
            let release, pending;
            it('destructures', async () => {
              const { detail, fallback, reason } = await import('../src/errors.js');
              expect(detail()).toBe(7);
              expect(fallback()).toBe(8);
              // This continuation belongs to a test that has finished when it runs.
              pending = new Promise(resolve => { release = resolve; }).then(() => reason('late'));
            });
            it('keeps identity', async () => {
              const { reason } = await import('../src/errors.js');
              if (release) {
                release();
                expect(await pending).toBe('late');
              }
              const error = new Error('original');
              expect(reason(error)).toBe(error);
            });
        ''',
    })
    for arguments in (('init',), ('ledger', 'init')):
        code, text = _flowguard(root, *arguments)
        assert code == 0, text
    _commit(root, message='register the existing catches')
    code, text = _vitest(root, vitest_home)
    assert code == 0 and 'handler reach' not in text, text
    _assert_vitest_test_status(_block(text))
    cfg = load_config(root)
    scope = cache.vitest_scope(cfg, root)
    run = report_slot(cfg, scope)
    evidence = run['handler_reach']
    rows = {(key, line, column): tests for key, line, column, tests in evidence['sites']}
    assert len(rows) == len(evidence['sites']) == 6, rows
    duplicates = rows['src/read.ts:read:any', 2, first]
    native = {ident for module in run['tests']['modules'].values() for ident, case in module['cases'].items()
              if case['name'] == 'duplicate' and case['state'] == 'passed'}
    assert len(native) == 2, native
    assert len(duplicates) == len(set(duplicates)) == 2, duplicates
    assert all('tests/read.test.ts::duplicate' in name for name in duplicates), duplicates
    assert rows['src/read.ts:read:any', 2, second] == []
    assert rows['src/offline.ts:offline:any', 3, 3] is None

    code, summary = _flowguard(root, 'ledger', 'check')
    assert code == 0, summary
    count, = [line for line in summary.splitlines() if 'Vitest handler reach' in line]
    assert all(part in count for part in ('4 reached, 1 not reached, 1 unobserved', 'subprocess', 'show --last')), count
    assert 'duplicate' not in summary and 'not reached: ' not in summary and 'unobserved: ' not in summary, summary
    details = _cli_fixture.last(root)
    missed = f'not reached: src/read.ts:2:{second} read:any'
    unloaded = 'unobserved: src/offline.ts:3:3 offline:any'
    assert missed in details and unloaded in details, details
    shared, = [s for s in details.splitlines() if s.startswith(f'reached: src/read.ts:2:{first} read:any by ')]
    assert all(name in shared for name in duplicates), shared
    for line, owner, case in ((3, 'detail', 'destructures'), (7, 'fallback', 'destructures'), (11, 'reason', 'keeps identity')):
        row, = [s for s in details.splitlines() if s.startswith(f'reached: src/errors.js:{line}:3 {owner}:any by ')]
        assert f'tests/errors.test.ts::{case}' in row and row.count('tests/') == 1, row

    code, text = _vitest(root, vitest_home, '-t', '^normal$')
    assert code == 0 and 'partial run' in _block(text)[0], text
    assert report_slot(cfg, scope)['handler_reach'] == evidence
    partial = _cli_fixture.last(root)
    assert partial.count('Vitest handler reach') == 1 and all(s in partial for s in (shared, missed, unloaded)), partial


def test_ledger_catches_obey_source_scope_and_keep_leased_plans_separate(tmp_path):
    """A ledger-only change invalidates preparation even if no source or comparison point changed."""
    body = 'export function read(value) { try { return JSON.parse(value) } catch { return null } }'
    root = _commit(tmp_path, {
        'pyproject.toml': '[tool.flowguard.ledger]\npaths = ["web"]\n',
        'admin/other.js': body,
        'web/directive.js': '#!/usr/bin/env node\n"use strict";\n' + body,
        'web/shadow.js': 'const globalThis = {};\n' + body,
        'web/aliased.js': "import {globalThis as safe} from './shadow.js';\n" + body,
        'web/rethrow.ts': 'export function log() { try { run() } catch (e) { throw e } }',
    })
    assert _prepare(root)['status'] == 'off'
    _write(root, {'.flowguard/ledger.toml': '# register\n'})
    original = Path(_prepare(root)['plan'])
    first = json.loads(original.read_text(encoding='utf-8'))
    observed = {Path(name).relative_to(root).as_posix(): row['reach'] for name, row in first['files'].items()}
    assert set(observed) == {'web/directive.js', 'web/shadow.js', 'web/aliased.js'}
    assert observed['web/directive.js']['entry'] == [3, 0]
    assert observed['web/aliased.js']['safe'] and not observed['web/shadow.js']['safe']
    _write(root, {'pyproject.toml': '[tool.flowguard.ledger]\npaths = ["admin"]\n'})
    changed = Path(_prepare(root)['plan'])
    second = json.loads(changed.read_text(encoding='utf-8'))
    assert list(second['files']) == [(root / 'admin/other.js').as_posix()]
    assert changed != original and json.loads(original.read_text(encoding='utf-8')) == first
