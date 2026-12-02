"""One executable site for TS overloads across the map's consumers."""
from flowguard.intent import cli, vitest
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import _commit, _git, _static, _write


def test_overloaded_writer_keeps_its_agreement_and_a_real_other_writer_is_red(tmp_path, capsys):
    writer = '''
        export async function save(db: any, id: number | number[], status: string) {
            await db.record.updateMany({ where: { id }, data: { status } });
        }
    '''
    marker = '// flowguard: writers Record.status save\n'
    baseline = marker + writer
    _commit(tmp_path, {
        'src/writer.ts': baseline,
        'schema.prisma': 'model Record {\n  id Int @id\n  status String\n}\n',
    })
    assert cli.main(['--root', str(tmp_path), 'new-task']) == 0
    capsys.readouterr()
    declarations = '''
        export function save(db: any, id: number, status: string): Promise<void>;
        export function save(db: any, id: number[], status: string): Promise<void>;
    '''
    _write(tmp_path, {'src/writer.ts': marker + declarations + writer})
    status, out = _static(tmp_path, '--all')
    assert status == 0 and not any(line.startswith('red:') for line in out.splitlines()), out

    _write(tmp_path, {'src/other.ts': writer.replace('save', 'reset')})
    status, out = _static(tmp_path, '--all')
    red, = [line for line in out.splitlines() if line.startswith('red:')]
    assert status == 1 and 'other.ts:reset' in red and 'outside save' in red, out

    _write(tmp_path, {'src/writer.ts': baseline + writer.replace('await ', 'return ')})
    status, out = _static(tmp_path, '--all')
    assert status == 1 and 'cannot resolve typescript/src/writer.ts:save to one declared function' in out, out


def test_about_same_vitest_and_show_resolve_the_implementation(tmp_path, capsys):
    _commit(tmp_path, {'src/choice.ts': '''
        // flowguard: same CHOICE
        export function pick(value: unknown) { return value; }
    '''})
    baseline = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    assert cli.main(['--root', str(tmp_path), 'new-task']) == 0
    capsys.readouterr()
    _write(tmp_path, {'src/choice.ts': '''
        // flowguard: same CHOICE
        export function pick(value: number): number;
        // Each declaration documents a supported input type.
        export function pick(value: string): string;
        export function pick(value: unknown) { return value; }
    ''', 'src/uses.ts': '''
        import { pick } from './choice';
        function calendar() { return pick(3); }
        function detail() { return pick('active'); }
    ''', 'docs/choice.md': '<!-- flowguard: about src/choice.ts:pick -->\n\nReturns the input.'})

    status, out = _static(tmp_path, '--all')
    assert status == 0 and not any(line.startswith('red:') for line in out.splitlines()), out
    root = str(tmp_path)
    assert cli.main(['--root', root, 'show', 'CHOICE']) == 0
    assert 'anchor CHOICE -> typescript/src/choice.ts:pick src/choice.ts:5' in capsys.readouterr().out
    assert cli.main(['--root', root, 'show', 'src/choice.ts:pick']) == 0
    shown = capsys.readouterr().out
    assert 'overload: function pick(value: number): number;' in shown
    assert 'overload: function pick(value: string): string;' in shown
    assert 'called by 2 functions through resolved calls: calendar (src/uses.ts:2), detail (src/uses.ts:3)' in shown

    current = vitest.plan(load_config(tmp_path), baseline, ['src/choice.ts'], 'overloads')
    point, = current['files'][(tmp_path / 'src/choice.ts').as_posix()]['points']
    assert (point['id'], point['line'], point['target_line'], point['name']) == ('typescript/src/choice.ts:pick', 5, 5, 'CHOICE')
