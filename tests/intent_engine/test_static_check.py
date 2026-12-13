"""`check --static` and the structure health checks (round 20, stage 7b and 5b; fixed examples 16 and 17).

Each project commits its baseline first; only what the working tree adds is reported, and `--all` also
lists every open structure problem. The Planning Tool fragments come from `tests/fixtures/planning_tool`
and `tests/fixtures/planning_tool_static` (sources and line ranges in their READMEs).
"""
from contextlib import closing
import json
import re
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

import pytest

from tests.intent_engine import _cli_fixture
from tests.intent_engine._cli_fixture import display_text as _text, unchecked

from flowguard import __version__
from flowguard.intent import anchors, cache, signals
from flowguard.structure import build

SOURCE = str(Path(__file__).resolve().parents[2])
FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
STUB_VITEST = ("export function test(name, body) { globalThis.__flowguard_tests.push([name, body]); }\n"
               "test.skip = (name) => globalThis.__flowguard_tests.push([name, null]);\n")
RUN_STUB = '''
globalThis.__flowguard_tests = [];
const target = process.argv[2];
await import(new URL('file://' + target).href);
let failed = 0;
for (const [name, body] of globalThis.__flowguard_tests) {
  if (body === null) { console.log('SKIP ' + name); continue; }
  try { await body(); console.log('PASS ' + name); }
  catch (error) { failed += 1; console.log('FAIL ' + name + ': ' + error.message); }
}
process.exit(failed ? 1 : 0);
'''


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, text=True, timeout=20).stdout


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip() if not name.endswith('.toml') else text, encoding='utf-8')


def _commit(root, files=(), message='fixture baseline'):
    _write(root, {'.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\nnode_modules/\n', **dict(files)})
    if not (root / '.git').exists():
        _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    # Snapshot tests include .git, so the fixture commit must leave no background maintenance.
    _git(root, '-c', 'maintenance.auto=false', '-c', 'gc.auto=0',
         '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', message)
    return root


def _planning(root, *folders):
    for folder in ('planning_tool', *folders):
        for path in (FIXTURES / folder).rglob('*.txt'):
            target = root / path.relative_to(FIXTURES / folder).with_suffix('')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    return root


def _flowguard(root, *arguments, env=None):
    result = subprocess.run([sys.executable, '-c', _cli_fixture._BOOT, SOURCE, 'unused-marker', '', '--root', str(root), *arguments],
                            cwd=root, capture_output=True, encoding='utf-8', timeout=180,
                            # The boot calls cli.main without the entry's safe stdio: a cp1252 console needs utf-8.
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8', **(env or {})))
    return result.returncode, _text(result)


def _static(root, *options):
    return _flowguard(root, 'check', '--static', *options)


def _static_details(root, *options):
    """Use the fresh complete static receipt for assertions about individual findings and their old wording."""
    from flowguard.intent import cache, signals
    from flowguard.map.common import git_files

    cfg = _config(root)
    before = (cache.read_last(cfg, cache.STATIC) or {}).get('stamp')
    code, terminal = _static(root, '--all', *options)
    run = cache.read_last(cfg, cache.STATIC)
    assert code in (0, 1) and run and run['stamp'] is not None and run['stamp'] != before, terminal
    lines = [signals.Line(**line) for line in run['lines']]
    return code, signals.render_block(lines, title=run['title'], everything=True, files=git_files(root))


def _lines(text, prefix):
    return [line for line in text.splitlines() if line.startswith(prefix)]


def _block(text, *, everything=False):
    """The lines of the FlowGuard block a run printed after its first line (`_cli_fixture.block`); `everything` (--all)
    has no budget: every line, each of the block's shapes."""
    if not everything:
        return _cli_fixture.block(text)[1:]
    lines = _text(text).splitlines()
    lines = lines[next(index for index, line in enumerate(lines) if re.match(r'FlowGuard \d+\.\d+ \(', line)):]
    assert all(_cli_fixture.SHAPE.match(line) for line in lines), lines
    return lines[1:]


def test_all_still_lists_untouched_items(tmp_path):
    from flowguard.intent.ledger import LEDGER

    root = _commit(tmp_path, {
        LEDGER: '', 'legacy/old_handler.py': 'def broken(:\n', 'app/active_handler.py': 'def broken(:\n',
    })
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'app/active_handler.py': 'def still_broken(:\n'})
    code, daily = _static(root)
    assert code == 0 and '3 not compared' in daily, daily
    assert 'ledger active_handler.py' in daily and 'ledger old_handler.py' not in daily, daily
    _, saved = _flowguard(root, 'show', '--last')
    assert 'ledger legacy/old_handler.py' in saved and 'source parse failed' in saved, saved
    code, full = _static(root, '--all')
    assert code == 0 and '4 not compared' in full, full
    assert 'ledger old_handler.py' in full and 'ledger active_handler.py' in full, full


def _reds(root, text, prefix='red: '):
    """[(line, detail)] of each line of the block in `text` that starts with `prefix`, with the detail `show --last`
    prints under the same line of that run in `root` (not the `finding NAME` line it adds for `known add`)."""
    shown = _cli_fixture.last(root).splitlines()
    starts = [index for index, line in enumerate(shown) if line.startswith(prefix)]
    lines = [line for line in _block(text, everything=True) if line.startswith(prefix)]
    assert len(starts) == len(lines), (lines, shown)
    return [(line, [said.strip() for said in shown[start + 1:next((index for index, said in enumerate(shown[start + 1:], start + 1)
                                                                  if not said.startswith('    ')), len(shown))]
                    if not said.startswith(('    finding ', '    at '))])
            for line, start in zip(lines, starts)]


def _last(root, prefix):
    """[(line, detail)] of the last run's lines in `root` that start with `prefix`, as `show --last` prints them: every
    line uncut, its paths in full, with the detail under it."""
    shown = _cli_fixture.last(root).splitlines()
    return [(line, [said.strip() for said in shown[index + 1:next((later for later, said in enumerate(shown[index + 1:], index + 1)
                                                                  if not said.startswith('    ')), len(shown))]
                    if not said.startswith(('    finding ', '    at '))])
            for index, line in enumerate(shown) if line.startswith(prefix)]


def _daily_red_receipt(root, text, count):
    headline, *lines = _cli_fixture.block(text)
    assert f': {count} red' in headline and sum(line.startswith('red: ') for line in lines) == count, text
    found = _last(root, 'red: ')
    assert len(found) == count, found
    return found


def _names(root):
    """The finding names of the last run's lines in `root` (`cache.read_last`)."""
    return [line['name'] for line in cache.read_last(_config(root), cache.STATIC)['lines']]


def _detail(root, line):
    """The detail `show --last` prints under the last run's line that starts with `line` (its paths in full), without
    the separate locations or the `finding NAME` line it adds for `known add`."""
    shown = _cli_fixture.last(root).splitlines()
    start = next(index for index, said in enumerate(shown) if said.startswith(line))
    return [said.strip() for said in shown[start + 1:next((index for index, said in enumerate(shown[start + 1:], start + 1)
                                                          if not said.startswith('    ')), len(shown))]
            if not said.startswith(('    finding ', '    at '))]


# ---- check --static: only what the change adds; exit 1 on red --------------------------------------

def test_check_static_reports_only_new_values_outside_a_check_and_lists_old_ones_with_all(tmp_path):
    _commit(_planning(tmp_path, 'planning_tool_static'))
    code, text = _static(tmp_path)
    assert code == 0, text
    [standing] = _block(text)
    assert standing.startswith('before: standing backlog: ') and 'open structure issue' in standing, text
    assert 'not blocking' in standing, text
    code, text = _static_details(tmp_path)
    assert code == 0, text
    old = next(line for line in _block(text, everything=True) if line.startswith('before: values '))
    assert old.startswith('before: values AuditEvent.severity at authority-integrity-repair.service.ts:repairOrganizationAuthority '
                          'was broken at task start -> use a declared value'), old
    _write(tmp_path, {'backend/src/services/notice.service.ts': '''
        export async function notice(prisma: any, id: string) {
          await prisma.auditEvent.create({ data: { severity: 'WARNING', entityId: id } });
          await prisma.auditEvent.create({ data: { severity: id ? 'NOTICE' : 'INFO', entityId: id } });
        }
    '''})
    code, text = _static(tmp_path)
    assert code == 1, text
    red = _lines(text, 'red: ')
    assert red == ["red: values AuditEvent.severity: notice.service.ts:notice writes 'NOTICE' outside 'INFO'|'WARNING'|'ERROR'|'CRITICAL' "
                   '-> use a declared value'], text
    assert _detail(tmp_path, 'red: values AuditEvent.severity: ') == [
        'declared at CHECK backend/prisma/migrations/20260910120000_align_runtime_storage_contract/migration.sql:9']
    code, text = _flowguard(tmp_path, 'check', '--static', '--deep')
    assert code == 2 and 'check --static runs no tests' in text, text


def test_the_title_of_check_static_base_names_the_cli_option(tmp_path):
    _commit(_planning(tmp_path, 'planning_tool_static'))
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    _write(tmp_path, {'backend/src/services/notice.service.ts': '''
        export async function notice(prisma: any, id: string) {
          await prisma.auditEvent.create({ data: { severity: 'NOTICE', entityId: id } });
        }
    '''})
    code, text = _static(tmp_path, '--base', 'HEAD')
    title = rf'FlowGuard \d+\.\d+ \(since {{}}\): 1 red, 1 impact; \d+\.\d s'
    assert code == 1 and re.fullmatch(title.format('--base HEAD'), text.splitlines()[0]), text      # the option the CLI took
    code, text = _static(tmp_path)
    assert code == 1 and re.fullmatch(title.format(f'{head[:7]}, recorded by this run'), text.splitlines()[0]), text


def test_value_sets_come_from_prisma_enums_sql_checks_and_typescript_types(tmp_path):
    _write(tmp_path, {
        'prisma/schema.prisma': '''
            datasource db {
              provider = "postgresql"
              url      = env("DATABASE_URL")
            }

            enum Role {
              ADMIN
              MEMBER
            }

            model Account {
              id     String @id
              role   Role
              status String
              kind   String @map("account_kind")
              @@map("accounts")
            }
        ''',
        'prisma/migrations/001/migration.sql': '''
            CREATE TABLE accounts (id TEXT, status TEXT CHECK (status IN ('open', 'closed')), account_kind TEXT);
            ALTER TABLE [dbo].[accounts] ADD CONSTRAINT [CK_kind] CHECK ([account_kind] IN (N'USER', N'BOT'));
            EXEC(N'ALTER TABLE [dbo].[accounts] ADD CONSTRAINT [CK_status] CHECK ([status] IN (N''open'', N''shut''))');
            ALTER TABLE accounts ADD CONSTRAINT ck_ranged CHECK (id > 0);
        ''',
        'src/types.ts': '''
            export const STATES = ['DRAFT', 'LIVE'] as const;
            export type State = (typeof STATES)[number];
            export const Kind = { USER: 'USER', BOT: 'BOT' } as const;
            interface Event { severity: 'low' | 'high'; state?: State; }
            class Job {
              state: State = 'DRAFT';
              go() { this.state = 'GONE'; }
            }
            const first: Event = { severity: 'mid' };
            const second = { severity: 'low', state: 'LIVE' } satisfies Event;
        ''',
        'src/accounts.ts': '''
            import { Kind } from './types';
            export async function open(prisma: any, flag: boolean) {
              await prisma.account.create({ data: { role: 'OWNER', status: flag ? 'open' : 'archived', kind: Kind.BOT } });
              await prisma.account.update({ where: { id: '1' }, data: { kind: Kind.ROBOT, status: null } });
            }
        ''',
    })
    with closing(build(tmp_path)) as graph:
        sets = {row['key']: (row['values'], row['kind']) for row in graph.value_sets()}
        # The CHECK that EXEC(N'...') adds is SQL a string holds, built at run time: not read (Z-5), so it does not
        # replace the status set the CREATE TABLE declares.
        assert sets == {'Account.role': (('ADMIN', 'MEMBER'), 'prisma-enum'), 'Account.status': (('open', 'closed'), 'sql-check'),
                        'Account.kind': (('USER', 'BOT'), 'sql-check'), 'Event.severity': (('low', 'high'), 'ts-type'),
                        'Event.state': (('DRAFT', 'LIVE'), 'ts-type'), 'Job.state': (('DRAFT', 'LIVE'), 'ts-type')}, sets
        from flowguard.intent import health, owners
        change = owners.Change(_config(tmp_path), graph, None)
        table = anchors.declared_sets((), foreign=graph.value_sets())
        outside = sorted((row['file'], row['line'], row['field'], value)
                         for row, _, value in anchors.outside_sets(table, health._foreign_writes(change)))
    assert outside == [('src/accounts.ts', 3, 'Account.role', 'OWNER'), ('src/accounts.ts', 3, 'Account.status', 'archived'),
                       ('src/types.ts', 7, 'Job.state', 'GONE'), ('src/types.ts', 9, 'Event.severity', 'mid')], outside
    # Kind.BOT resolves through the `as const` object; Kind.ROBOT names no member, so its value is not judged.


def test_sqlserver_bin2_check_uses_explicit_case_and_sql_padding(tmp_path):
    migration = 'prisma/migrations/001/migration.sql'
    collation = ' COLLATE Latin1_General_100_BIN2'
    ddl = '''
        CREATE TABLE [dbo].[parcels] (
          [id] INT PRIMARY KEY,
          [phase] NVARCHAR(20) NOT NULL,
          [status] NVARCHAR(20) NOT NULL,
          CONSTRAINT [CK_parcel_phase] CHECK ([phase] COLLATE Latin1_General_100_BIN2 IN (N'READY', N'SENT')),
          CONSTRAINT [CK_parcel_status] CHECK ([status] IN (N'OPEN', N'CLOSED'))
        );
    '''
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            datasource db {
              provider = "sqlserver"
              url = env("DATABASE_URL")
            }
            model Parcel {
              id Int @id
              phase String
              status String
              @@map("parcels")
            }
        ''',
        migration: ddl,
    })
    code, text = _flowguard(tmp_path, 'new-task')
    assert code == 0, text
    _write(tmp_path, {'src/update.ts': '''
        export async function update(prisma: any, id: number) {
          await prisma.parcel.updateMany({ where: { id }, data: { phase: 'SENT', status: 'open' } });
          await prisma.parcel.updateMany({ where: { id }, data: { phase: 'READY ' } });
          await prisma.parcel.updateMany({ where: { id }, data: { phase: 'ready' } });
          await prisma.parcel.updateMany({ where: { id }, data: { phase: 'BROKEN' } });
        }
    '''})
    code, shown = _flowguard(tmp_path, 'show', 'Parcel.phase', '--full')
    assert code == 0 and f'values Parcel.phase: READY | SENT (CHECK {migration}:5)' in shown, shown
    assert 'OPEN' not in shown and 'CLOSED' not in shown, shown

    code, text = _static_details(tmp_path)
    assert code == 1, text
    [red] = _lines(text, 'red: values ')
    assert red == "red: values Parcel.phase: update.ts:update writes 'ready', 'BROKEN' outside 'READY'|'SENT' -> use a declared value", text
    assert _detail(tmp_path, 'red: values Parcel.phase:') == [f'declared at CHECK {migration}:5']

    _write(tmp_path, {migration: ddl.replace(collation, '')})
    code, text = _static_details(tmp_path)
    assert code == 1 and _lines(text, 'red: values ') == [
        "red: values Parcel.phase: update.ts:update writes 'READY ', 'BROKEN' outside 'READY'|'SENT' -> use a declared value",
    ], text  # Preserve the old plain-CHECK heuristic.

    _write(tmp_path, {migration: ddl.replace(collation, ' COLLATE Unmapped_CI_AI')})
    code, text = _static_details(tmp_path)
    assert code == 0 and not _lines(text, 'red: values '), text
    _write(tmp_path, {migration: ddl, 'init-schema.sql': ddl.replace(collation, '')})
    code, text = _static_details(tmp_path)
    assert code == 0 and not _lines(text, 'red: values '), text
    with closing(build(tmp_path)) as graph:
        assert graph.field_declarations()['Parcel.phase'] == [
            (migration, 5, frozenset({'READY', 'SENT'})),
            ('init-schema.sql', 5, frozenset({'READY', 'SENT'})),
        ]


def test_a_package_whose_prisma_files_name_no_schema_in_use_is_judged_by_all_of_them_and_says_so(tmp_path):
    # Round 21 verification of V1: with only provider templates committed (the generated schema.prisma is
    # git-ignored) or one schema under another name, every Prisma enum stopped gating without a word.
    schema = """
        enum Kind {
          A
          B
        }

        model Item {
          id   String @id
          kind Kind
        }
    """
    write = {'src/items.ts': """
        export async function add(prisma: any, id: string) {
          await prisma.item.create({ data: { id, kind: 'C' } });
        }
    """}
    for files in ({'prisma/schema.sqlite.prisma': schema, 'prisma/schema.postgres.prisma': schema},
                  {'prisma/main.prisma': schema}):
        root = tmp_path / str(len(files))
        _commit(root, files)
        _write(root, write)
        code, text = _static(root)
        red = _lines(text, 'red: values ')
        assert code == 1 and red == ["red: values Item.kind: items.ts:add writes 'C' outside 'A'|'B' -> use a declared value"], text
        # the files that spell the enum alike share one set, which names each of them
        assert _detail(root, 'red: values Item.kind: ') == ['declared at enum Kind (' + ', '.join(f'{file}:1' for file in sorted(files))
                                                           + ', generator schema not found; checked against all schemas in this package)']
    # prisma.config.ts names the schema in use: the template beside it only describes, and nothing is guessed
    root = tmp_path / 'config'
    _commit(root, {'prisma/schema.sqlite.prisma': schema.replace('  B\n', '  B\n          C\n'),
                   'prisma/schema.postgres.prisma': schema,
                   'prisma.config.ts': "import { defineConfig } from 'prisma/config';\n"
                                       "export default defineConfig({ schema: 'prisma/schema.postgres.prisma' });\n"})
    _write(root, write)
    code, text = _static(root)
    red = _lines(text, 'red: values ')
    assert code == 1 and red == ["red: values Item.kind: items.ts:add writes 'C' outside 'A'|'B' -> use a declared value"], text
    assert _detail(root, 'red: values Item.kind: ') == ['declared at enum Kind (prisma/schema.postgres.prisma:1)']


def test_a_guessed_schema_fills_only_models_no_schema_in_use_defines_and_each_of_its_enums_is_a_set(tmp_path):
    # 4.2 review: the guessed templates of one package gated another package's writes to the models of its own
    # schema in use (a false red), and of two guessed templates only the first by path judged, although the
    # line says all of them do.
    def schema(kinds, tones=None):
        text = 'enum Kind {\n' + ''.join(f'  {name}\n' for name in kinds) + '}\n\nmodel Item {\n  id   String @id\n  kind Kind\n}\n'
        if tones:
            text += '\nenum Tone {\n' + ''.join(f'  {name}\n' for name in tones) + '}\n\nmodel Note {\n  id   String @id\n  tone Tone\n}\n'
        return text
    _commit(tmp_path, {
        'admin/package.json': '{"name": "admin"}\n',
        'admin/prisma/schema.postgres.prisma': schema('AB', 'XY'),
        'admin/prisma/schema.sqlite.prisma': schema('AD', 'X'),
        'server/package.json': '{"name": "server"}\n',
        'server/prisma/schema.prisma': schema('ABC'),
    })
    items = """
        export async function add(prisma: any, id: string) {
          await prisma.item.create({ data: { id, kind: 'C' } });
        }
    """
    _write(tmp_path, {'server/src/items.ts': items, 'admin/src/items.ts': items, 'admin/src/notes.ts': """
        export async function note(prisma: any, id: string) {
          await prisma.note.create({ data: { id, tone: 'Y' } });
          await prisma.note.create({ data: { id, tone: 'Z' } });
        }
    """})
    with closing(build(tmp_path)) as graph:
        sets = [(row['field'], row['values'], row['file']) for row in graph.value_sets()]
        from flowguard.intent import health, owners
        names = sorted(issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues)
    # Item is the server schema's model: the admin templates do not gate it, in either package
    assert sets == [('Item.kind', ('A', 'B', 'C'), 'server/prisma/schema.prisma'),
                    ('Note.tone', ('X', 'Y'), 'admin/prisma/schema.postgres.prisma'),
                    ('Note.tone', ('X',), 'admin/prisma/schema.sqlite.prisma')], sets
    # 4.1 named the field's one problem values:Note.tone: the first guessed set keeps that name (r25, docs-0)
    assert names == ['values:Note.tone', 'values:Note.tone:admin/prisma/schema.sqlite.prisma'], names
    code, text = _static(tmp_path)
    guessed = ', generator schema not found; checked against all schemas in this package'
    postgres, sqlite = (f'enum Tone (admin/prisma/schema.{name}.prisma:11{guessed})' for name in ('postgres', 'sqlite'))
    assert code == 1 and _daily_red_receipt(tmp_path, text, 2) == [
        ("red: values Note.tone: admin/src/notes.ts:note writes 'Z' outside 'X'|'Y' -> use a declared value", [f'declared at {postgres}']),
        ("red: values Note.tone: admin/src/notes.ts:note writes 'Y', 'Z' outside 'X' -> use a declared value", [f'declared at {sqlite}'])], text
    # A further set keeps its name when it is the only one broken and when its lines move.
    _write(tmp_path, {'admin/src/notes.ts': """
        export async function note(prisma: any, id: string) {
          await prisma.note.create({ data: { id, tone: 'Y' } });
        }
    """, 'admin/prisma/schema.sqlite.prisma': '// moved\n\n' + schema('AD', 'X')})
    with closing(build(tmp_path)) as graph:
        names = [issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues]
    assert names == ['values:Note.tone:admin/prisma/schema.sqlite.prisma'], names


def test_archived_prisma_files_are_neither_in_use_nor_guessed(tmp_path):
    # 4.2 review: a release snapshot under docs/ took part in the schemas in use and in the guess; one named
    # schema.prisma even made its package look decided, so the live file stopped gating and the snapshot gated.
    def schema(*kinds):
        return 'enum Kind {\n' + ''.join(f'  {name}\n' for name in kinds) + '}\n\nmodel Item {\n  id   String @id\n  kind Kind\n}\n'
    _commit(tmp_path, {'prisma/main.prisma': schema('A', 'B'), 'docs/release-1.0/schema.prisma': schema('A', 'B', 'C'),
                       'docs/history/old.prisma': schema('A', 'B', 'C', 'D')})
    _write(tmp_path, {'src/items.ts': """
        export async function add(prisma: any, id: string) {
          await prisma.item.create({ data: { id, kind: 'C' } });
        }
    """})
    with closing(build(tmp_path)) as graph:
        assert graph.prisma_schemas_in_use() == graph.prisma_schemas_guessed() == {'prisma/main.prisma'}
        assert [(row['field'], row['values'], row['file']) for row in graph.value_sets()] == \
            [('Item.kind', ('A', 'B'), 'prisma/main.prisma')], graph.value_sets()
    code, text = _static(tmp_path)
    assert code == 1 and _reds(tmp_path, text) == [
        ("red: values Item.kind: items.ts:add writes 'C' outside 'A'|'B' -> use a declared value",
         ['declared at enum Kind (prisma/main.prisma:1, generator schema not found; checked against all schemas in this package)'])], text
    # `archives = []` makes every file live: the snapshot named schema.prisma is then the schema in use
    _write(tmp_path, {'pyproject.toml': '[tool.flowguard]\narchives = []\n'})
    with closing(build(tmp_path)) as graph:
        assert graph.prisma_schemas_in_use() == {'docs/release-1.0/schema.prisma'} and not graph.prisma_schemas_guessed()


def _tone_schema(*tones):
    return 'enum Tone {\n' + ''.join(f'  {name}\n' for name in tones) + '}\n\nmodel Note {\n  id   String @id\n  tone Tone\n}\n'


def _tone_writes(*tones):
    return ('export async function note(prisma: any, id: string) {\n'
            + ''.join(f"  await prisma.note.create({{ data: {{ id, tone: '{tone}' }} }});\n" for tone in tones) + '}\n')


def test_a_guessed_schema_judges_the_writes_of_its_own_package_and_of_a_package_without_prisma_files(tmp_path):
    # 4.2 review: two packages whose templates are both guessed judged each other's writes (a false red in
    # both directions), while the red says it judges by this package's schemas.
    _commit(tmp_path, {
        'admin/package.json': '{"name": "admin"}\n',
        'admin/prisma/schema.postgres.prisma': _tone_schema('X', 'Y'),
        'web/package.json': '{"name": "web"}\n',
        'web/prisma/schema.sqlite.prisma': _tone_schema('X', 'Z'),
    })
    _write(tmp_path, {'admin/src/a.ts': _tone_writes('Y', 'Z'), 'web/src/b.ts': _tone_writes('Z'),
                      # the root package has no Prisma file of its own: each guessed set judges it
                      'scripts/seed.ts': _tone_writes('W')})
    with closing(build(tmp_path)) as graph:
        from flowguard.intent import health, owners
        names = sorted(issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues)
    assert names == ['values:Note.tone', 'values:Note.tone:web/prisma/schema.sqlite.prisma'], names
    code, text = _static(tmp_path)
    guessed = ', generator schema not found; checked against all schemas in this package'
    admin, web = f'enum Tone (admin/prisma/schema.postgres.prisma:1{guessed})', f'enum Tone (web/prisma/schema.sqlite.prisma:1{guessed})'
    assert code == 1 and _daily_red_receipt(tmp_path, text, 3) == [
        ("red: values Note.tone: admin/src/a.ts:note writes 'Z' outside 'X'|'Y' -> use a declared value", [f'declared at {admin}']),
        ("red: values Note.tone: scripts/seed.ts:note writes 'W' outside 'X'|'Y' -> use a declared value", [f'declared at {admin}']),
        ("red: values Note.tone: scripts/seed.ts:note writes 'W' outside 'X'|'Z' -> use a declared value", [f'declared at {web}'])], text


def test_guessed_templates_with_the_same_enum_share_one_set_that_names_every_file(tmp_path):
    # 4.2 review: three provider templates with one enum repeated the same red segment and the same problem
    # three times, so `--all` and the brief counted it three times.
    _commit(tmp_path, {'prisma/schema.sqlite.prisma': _tone_schema('X', 'Y'), 'prisma/schema.postgres.prisma': _tone_schema('X', 'Y'),
                       'prisma/schema.sqlserver.prisma': _tone_schema('X', 'Y'), 'prisma/schema.mysql.prisma': _tone_schema('X')})
    _write(tmp_path, {'src/notes.ts': _tone_writes('Y', 'Z')})
    code, text = _static(tmp_path)
    guessed = ', generator schema not found; checked against all schemas in this package'
    one = f'enum Tone (prisma/schema.mysql.prisma:1{guessed})'
    three = f'enum Tone (prisma/schema.postgres.prisma:1, prisma/schema.sqlite.prisma:1, prisma/schema.sqlserver.prisma:1{guessed})'
    assert code == 1 and _daily_red_receipt(tmp_path, text, 2) == [
        ("red: values Note.tone: src/notes.ts:note writes 'Y', 'Z' outside 'X' -> use a declared value", [f'declared at {one}']),
        ("red: values Note.tone: src/notes.ts:note writes 'Z' outside 'X'|'Y' -> use a declared value", [f'declared at {three}'])], text
    with closing(build(tmp_path)) as graph:
        sets = [(row['values'], row['files']) for row in graph.value_sets()]
        from flowguard.intent import health, owners
        names = [issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues]
    assert sets == [(('X',), ('prisma/schema.mysql.prisma',)),
                    (('X', 'Y'), ('prisma/schema.postgres.prisma', 'prisma/schema.sqlite.prisma', 'prisma/schema.sqlserver.prisma'))], sets
    assert names == ['values:Note.tone', 'values:Note.tone:prisma/schema.postgres.prisma'], names


def test_a_value_set_problem_takes_the_name_4_1_gave_its_field_and_a_further_set_adds_its_place(tmp_path):
    # 4.2 review: a field's plain problem name went to whichever of its sets sorted first, so a decision
    # recorded on a TS type's or a CHECK's problem moved to a Prisma enum added later. r24 review (gate-6,
    # gate-7, docs-0): 4.1 named the one value problem of every field `values:Model.field`, so a 4.1 decision on
    # a CHECK-only or TS-only field stopped matching once those sets added their file, and a later migration
    # that declares the same CHECK again renamed the problem. The plain name goes to the set 4.1 named so: the
    # enum of a schema in use, else the CHECK, else the TS type, else a guessed enum; each further set adds its
    # place, a CHECK its description (the migrations folder).
    schema = ('model Note {\n  id   String @id\n  tone String\n}\n\n'
              'model Account {\n  id     String @id\n  status String\n  @@map("accounts")\n}\n')
    _commit(tmp_path, {
        'prisma/schema.prisma': schema,
        'prisma/migrations/001/migration.sql': "CREATE TABLE accounts (id TEXT, status TEXT CHECK (status IN ('open', 'closed')));\n",
        'web/types.ts': "export interface Note { tone: 'X' | 'W'; }\n",
        'web/n.ts': "import type { Note } from './types';\nexport const n: Note = { tone: 'V' };\n",
        'src/a.ts': """
            export async function add(prisma: any, id: string) {
              await prisma.note.create({ data: { id, tone: 'Z' } });
              await prisma.account.create({ data: { id, status: 'gone' } });
            }
        """,
    })

    def names():
        from flowguard.intent import health, owners
        with closing(build(tmp_path)) as graph:
            return sorted(issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues)
    assert names() == ['values:Account.status', 'values:Note.tone'], names()
    # 002 drops and adds the same CHECK again (as altering the column needs): the problem keeps its name
    _write(tmp_path, {'prisma/migrations/002/migration.sql': "ALTER TABLE accounts DROP CONSTRAINT ck_status;\n"
                                                           "ALTER TABLE accounts ADD CONSTRAINT ck_status CHECK (status IN ('open', 'closed'));\n"})
    _commit(tmp_path, message='declare the CHECK again')
    assert names() == ['values:Account.status', 'values:Note.tone'], names()
    code, text = _static_details(tmp_path)
    lines = ['before: values Account.status at a.ts:add was broken at task start',
             'before: values Note.tone at n.ts:2 was broken at task start']
    assert code == 0 and [line.partition(' -> ')[0] for line in _block(text, everything=True)
                          if line.startswith('before: values ')] == lines, text
    assert 'declared at CHECK prisma/migrations/002/migration.sql:2' in _detail(tmp_path, 'before: values Account.status ')
    assert cache.structure_summary(_config(tmp_path))['count'] == 3
    # a folder is named by its name and '/', as a file by its name
    assert any(line.startswith('before: columns migrations/ against prisma/schema.prisma at migrations/ was broken at task start '
                               '-> add the missing columns and tables') for line in _block(text, everything=True)), text
    assert 'declared at web/types.ts:1' in _detail(tmp_path, 'before: values Note.tone ')
    # an enum of the schema in use takes the plain name; the CHECK and the TS type add their place
    _write(tmp_path, {'prisma/schema.prisma': 'enum Tone {\n  X\n  Y\n}\n\nenum Status {\n  open\n  closed\n}\n\n'
                                              + schema.replace('tone String', 'tone Tone').replace('status String', 'status Status')})
    assert names() == ['values:Account.status', 'values:Account.status:prisma/migrations/', 'values:Note.tone',
                       'values:Note.tone:web/types.ts'], names()


def test_a_generator_output_under_node_modules_is_the_client_by_its_package_name(tmp_path):
    # 4.2 review: Prisma's setup for several databases writes each client into node_modules and imports it by
    # its package name; only a relative import of that folder counted as the client. The Planning Tool
    # imports `.prisma/central-client` so.
    def schema(output, enum, model, values):
        return (f'generator client {{\n  provider = "prisma-client-js"\n  output   = "{output}"\n}}\n\nenum {enum} {{\n'
                + ''.join(f'  {value}\n' for value in values) + f'}}\n\nmodel {model} {{\n  id   String @id\n  role {enum}\n}}\n')
    _commit(tmp_path, {
        'backend/package.json': '{"name": "backend"}\n',
        'backend/prisma/schema.prisma': schema('../node_modules/@prisma-db-1/client', 'Role', 'User', 'AB'),
        'backend/prisma/central/schema.prisma': schema('../../node_modules/.prisma/central-client', 'Tier', 'Person', 'XY'),
        'web/package.json': '{"name": "web"}\n',
    })
    _write(tmp_path, {
        'backend/src/a.ts': "import type { User } from '@prisma-db-1/client';\nexport const a: User = { id: '1', role: 'N1' };\n",
        'backend/src/b.ts': "import type { Prisma as CentralPrisma } from '.prisma/central-client';\n"
                            "export const b: CentralPrisma.Person = { id: '2', role: 'N2' };\n",
        'backend/src/c.ts': "import type { User } from '../node_modules/@prisma-db-1/client';\n"
                            "export const c: User = { id: '3', role: 'N3' };\n",
        # outside backend/ the package name resolves to another node_modules folder: not this client
        'web/src/d.ts': "import type { User } from '@prisma-db-1/client';\nexport const d: User = { id: '4', role: 'N4' };\n",
    })
    code, text = _static(tmp_path)
    role, tier = 'enum Role (backend/prisma/schema.prisma:6)', 'enum Tier (backend/prisma/central/schema.prisma:6)'
    assert code == 1 and _daily_red_receipt(tmp_path, text, 3) == [
        ("red: values Person.role: backend/src/b.ts:2 writes 'N2' outside 'X'|'Y' -> use a declared value", [f'declared at {tier}']),
        ("red: values User.role: backend/src/a.ts:2 writes 'N1' outside 'A'|'B' -> use a declared value", [f'declared at {role}']),
        ("red: values User.role: backend/src/c.ts:2 writes 'N3' outside 'A'|'B' -> use a declared value", [f'declared at {role}'])], text


def test_a_package_json_that_is_not_json_names_its_file(tmp_path):
    _commit(tmp_path, {'web/package.json': '{"name": "web",\n', 'web/prisma/main.prisma': 'model Item {\n  id String @id\n}\n'})
    code, text = _static(tmp_path)
    assert code == 2 and 'web/package.json is not valid JSON' in text, text


def test_an_object_typed_with_a_prisma_client_type_is_gated_by_its_model(tmp_path):
    # Round 21 verification of V2: keeping TS types apart from Prisma models also stopped gating an object
    # typed with the model's own generated type.
    _commit(tmp_path, {'prisma/schema.prisma': """
        enum Kind {
          A
          B
        }

        model Item {
          id   String @id
          kind Kind
        }
    """})
    _write(tmp_path, {
        'src/sample.ts': """
            import type { Item } from '@prisma/client';
            export const sample: Item = { id: '1', kind: 'C' };
        """,
        'src/own.ts': """
            interface Item { id: string; kind: string }
            export const mine: Item = { id: '1', kind: 'C' };
        """,
    })
    code, text = _static(tmp_path)
    assert code == 1 and _reds(tmp_path, text) == [
        ("red: values Item.kind: sample.ts:2 writes 'C' outside 'A'|'B' -> use a declared value",
         ['declared at enum Kind (prisma/schema.prisma:1)'])], text


def test_a_type_from_one_schemas_client_output_is_judged_by_that_schema_and_a_guess_reaches_packages_without_its_model(tmp_path):
    # Round 23 check of r23-gate: with two schemas in use declaring User.role differently, a typed object imported
    # from the second schema's client output was judged by the first; and a guessed schema stopped judging a
    # package that has a Prisma file of its own but does not define the guessed model.
    def schema(output, values):
        return (f'generator client {{\n  provider = "prisma-client-js"\n  output   = "{output}"\n}}\n\n'
                f'enum Role {{\n' + ''.join(f'  {value}\n' for value in values) + '}\n\n'
                'model User {\n  id   String @id\n  role Role\n}\n')
    root = tmp_path / 'outputs'
    _commit(root, {
        'backend/package.json': '{"name": "backend"}',
        'backend/prisma/db1/schema.prisma': schema('../../node_modules/@prisma-db-1/client', 'AB'),
        'backend/prisma/db2/schema.prisma': schema('../../node_modules/@prisma-db-2/client', 'AC'),
    })
    _write(root, {'backend/src/a.ts': """
        import type { User } from '@prisma-db-2/client';
        import type { User as Other } from '@prisma-db-1/client';
        export const a: User = { id: '1', role: 'C' };
        export const b: User = { id: '2', role: 'B' };
        export const c: Other = { id: '3', role: 'C' };
    """})
    code, text = _static(root)
    # 'C' at a.ts:3 is db2's own value
    assert code == 1 and _daily_red_receipt(root, text, 2) == [
        ("red: values User.role: backend/src/a.ts:5 writes 'C' outside 'A'|'B' -> use a declared value",
         ['declared at enum Role (backend/prisma/db1/schema.prisma:6)']),
        ("red: values User.role: backend/src/a.ts:4 writes 'B' outside 'A'|'C' -> use a declared value",
         ['declared at enum Role (backend/prisma/db2/schema.prisma:6)'])], text
    assert _lines(text, 'red: values ') == [
        "red: values User.role: a.ts:5 writes 'C' outside 'A'|'B' -> use a declared value",
        "red: values User.role: a.ts:4 writes 'B' outside 'A'|'C' -> use a declared value",
    ], text
    root = tmp_path / 'guess'
    note = 'enum Tone {\n  X\n  Y\n}\n\nmodel Note {\n  id   String @id\n  tone Tone\n}\n'
    _commit(root, {
        'db/package.json': '{"name": "db"}', 'db/prisma/schema.postgres.prisma': note,
        'api/package.json': '{"name": "api"}', 'api/prisma/schema.prisma': 'model Extra {\n  id String @id\n}\n',
        'web/package.json': '{"name": "web"}', 'web/prisma/schema.prisma': note.replace('  Y\n', '  Z\n'),
    })
    _write(root, {
        'api/src/a.ts': "export async function add(prisma: any, id: string) {\n  await prisma.note.create({ data: { id, tone: 'Q' } });\n}\n",
        'web/src/n.ts': "export async function add(prisma: any, id: string) {\n  await prisma.note.create({ data: { id, tone: 'Z' } });\n}\n",
    })
    code, text = _static(root)
    # api defines no Note: a set still judges it; web defines Note itself and is not judged by db
    assert code == 1 and _reds(root, text) == [("red: values Note.tone: a.ts:add writes 'Q' outside 'X'|'Z' -> use a declared value",
                                                ['declared at enum Tone (web/prisma/schema.prisma:1)'])], text
    assert _detail(root, "red: values Note.tone: api/src/a.ts:add ") == ['declared at enum Tone (web/prisma/schema.prisma:1)']


def _role_schema(values, output=None, source=None):
    """A schema of `User.role`, typed by `enum Role` of these values, or `String` when `values` is None."""
    return ((f'datasource db {{\n  provider = "{source}"\n  url      = env("DATABASE_URL")\n}}\n\n' if source else '')
            + (f'generator client {{\n  provider = "prisma-client-js"\n  output   = "{output}"\n}}\n\n' if output else '')
            + ('model User {\n  id   String @id\n  role String\n}\n' if values is None else
               'enum Role {\n' + ''.join(f'  {value}\n' for value in values) + '}\n\nmodel User {\n  id   String @id\n  role Role\n}\n'))


def _red_values(root, text):
    """Check that the daily report shows each value red with its fix, then return the full receipt evidence."""
    def evidence(row):
        field_and_place, _, write_and_action = row.removeprefix('red: values ').partition(' writes ')
        field, _, place = field_and_place.partition(': ')
        return field, place.rsplit('/', 1)[-1], write_and_action

    saved, step, results, red = _cli_fixture.last(root).splitlines(), ' -> use a declared value', [], []
    for index, line in enumerate(saved):
        if line.startswith('red: values '):
            assert line.endswith(step), line
            red.append(line)
            declared = [said.strip().removeprefix('declared at ') for said in saved[index + 1:index + 2] if said.startswith('    declared at ')]
            results.append(line[len('red: values '):-len(step)] + ''.join(f' ({where})' for where in declared))
    headline = _cli_fixture.block(text)[0]
    assert f': {len(results)} red' in headline, headline
    daily = _lines(text, 'red: ')
    assert all(line.startswith('red: values ') for line in daily), daily
    assert [evidence(line) for line in daily] == [evidence(line) for line in red], (daily, red)
    return results


def test_a_schema_that_lacks_the_field_or_a_template_that_types_it_as_text_keeps_the_enum_judging(tmp_path):
    # Final check of r25-gate: a second schema in use of the package whose model lacks the field (a reporting
    # client) or types it as String (a SQLite template pushed with --schema) turned the enum gate off.
    write = ("import type { User } from '@prisma/client';\n"
             "export async function add(prisma: any, id: string) {\n  await prisma.user.create({ data: { id, role: 'Z' } });\n}\n"
             "export const u: User = { id: '1', role: 'Z' };\n")
    for name, files in (
            ('reporting', {'package.json': '{"name": "app", "scripts": {"gen": "prisma generate --schema prisma/reporting.prisma"}}',
                           'prisma/schema.prisma': _role_schema('AB'),
                           'prisma/reporting.prisma': 'generator reporting {\n  provider = "prisma-client-js"\n  output   = '
                                                      '"../src/generated/reporting"\n}\n\nmodel User {\n  id   String @id\n  name String\n}\n'}),
            ('template', {'package.json': '{"name": "app", "scripts": {"dev": "prisma db push --schema prisma/schema.sqlite.prisma"}}',
                          'prisma/schema.prisma': _role_schema('AB', source='postgresql'),
                          'prisma/schema.sqlite.prisma': _role_schema(None, source='sqlite')})):
        root = tmp_path / name
        _commit(root, files)
        _write(root, {'src/w.ts': write})
        code, text = _static(root)
        line = 1 if name == 'reporting' else 6
        assert code == 1 and _red_values(root, text) == [
            f"User.role: src/w.ts:5 writes 'Z' outside 'A'|'B' (enum Role (prisma/schema.prisma:{line}))",
            f"User.role: src/w.ts:add writes 'Z' outside 'A'|'B' (enum Role (prisma/schema.prisma:{line}))"], (name, text)


def test_a_member_typed_with_an_imported_alias_is_judged_by_the_alias_the_file_imports(tmp_path):
    # Final check of r25-gate, seen on Planning Tool: Granularity is declared in several files, one test file with
    # other values, so an interface member typed with the imported Granularity resolved to no set and its objects
    # went unjudged.
    _commit(tmp_path, {
        'src/types/units.ts': "export type Granularity = 'WEEK' | 'MONTH';\n",
        'src/other/units.ts': "export type Granularity = 'WEEK' | 'MONTH';\n",
        'tests/units.test.ts': "export type Granularity = 'DAY' | 'WEEK' | 'MONTH';\n",
        'src/types/grid.ts': "import type { Granularity } from './units';\nexport interface Grid { granularity: Granularity }\n",
    })
    _write(tmp_path, {'src/page.ts': "import type { Grid } from './types/grid';\nexport const g: Grid = { granularity: 'MONTHLY' };\n"})
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "Grid.granularity: src/page.ts:2 writes 'MONTHLY' outside 'WEEK'|'MONTH' (Granularity (src/types/units.ts:1))"], text


def test_a_schema_folder_is_one_schema_for_its_enums_and_its_datasource(tmp_path):
    # r24 review (gate-3): a schema folder was read file by file, so an enum another file declares gated
    # nothing (a false green) and the folder's SQL Server datasource did not make a CHECK compare without case.
    folder = {
        'prisma/schema/schema.prisma': 'datasource db {\n  provider = "sqlserver"\n  url      = env("DATABASE_URL")\n}\n',
        'prisma/schema/enums.prisma': 'enum Role {\n  A\n  B\n}\n',
        'prisma/schema/user.prisma': 'model User {\n  id   String @id\n  role Role\n}\n',
        'prisma/schema/account.prisma': 'model Account {\n  id     String @id\n  status String\n  @@map("accounts")\n}\n',
        'prisma/migrations/001/migration.sql': "CREATE TABLE accounts (id NVARCHAR(36), status NVARCHAR(10) CHECK (status IN ('open', 'closed')));\n",
    }
    writes = {'src/a.ts': """
        export async function add(prisma: any, id: string) {
          await prisma.user.create({ data: { id, role: 'C' } });
          await prisma.account.create({ data: { id, status: 'OPEN' } });
          await prisma.account.create({ data: { id, status: 'gone' } });
        }
    """}
    for name, files in (('named', {'package.json': '{"name": "app", "prisma": {"schema": "prisma/schema"}}\n', **folder}),
                        ('default', folder)):
        root = tmp_path / name
        _commit(root, files)
        _write(root, writes)
        code, text = _static(root)
        # 'OPEN' passes: SQL Server compares without case
        assert code == 1 and _red_values(root, text) == [
            "Account.status: src/a.ts:add writes 'gone' outside 'open'|'closed' (CHECK prisma/migrations/001/migration.sql:1)",
            "User.role: src/a.ts:add writes 'C' outside 'A'|'B' (enum Role (prisma/schema/enums.prisma:1))"], (name, text)


def test_a_prisma_write_is_judged_by_the_schema_in_use_of_its_own_package(tmp_path):
    # r24 review (gate-5): two services, each with its own schema.prisma, and one service's writes were judged
    # by the other's enum, the first schema in use by path.
    _commit(tmp_path, {
        'apps/api/package.json': '{"name": "api"}', 'apps/api/prisma/schema.prisma': _role_schema('AB'),
        'apps/worker/package.json': '{"name": "worker"}', 'apps/worker/prisma/schema.prisma': _role_schema('AC'),
    })
    write = "export async function add(prisma: any, id: string) {\n  await prisma.user.create({ data: { id, role: '%s' } });\n}\n"
    _write(tmp_path, {
        'apps/worker/src/w.ts': write % 'C',
        'apps/worker/src/t.ts': "import type { User } from '@prisma/client';\nexport const u: User = { id: '1', role: 'C' };\n",
        'apps/worker/src/bad.ts': write % 'B',
        'apps/api/src/a.ts': write % 'C',
        # the root package has no schema of its own: the first schema in use by path judges it, as before
        'scripts/seed.ts': write % 'C',
    })
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "User.role: apps/api/src/a.ts:add writes 'C' outside 'A'|'B' (enum Role (apps/api/prisma/schema.prisma:1))",
        "User.role: scripts/seed.ts:add writes 'C' outside 'A'|'B' (enum Role (apps/api/prisma/schema.prisma:1))",
        "User.role: apps/worker/src/bad.ts:add writes 'B' outside 'A'|'C' (enum Role (apps/worker/prisma/schema.prisma:1))"], text


def test_a_write_through_a_client_of_two_differing_schemas_is_left_unjudged_and_a_typed_object_keeps_its_schema(tmp_path):
    # r24 review (gate-4, gate-8): with two schemas in use of one package declaring User.role differently, a
    # `db2.user.create` through the second client was judged by the first schema; and a provider template with
    # the second schema's generator block took its output folder, so an object typed from that client was
    # judged by the first schema too.
    _commit(tmp_path, {
        'backend/package.json': '{"name": "backend"}',
        'backend/prisma/db1/schema.prisma': _role_schema('AB', '../../node_modules/@prisma-db-1/client'),
        'backend/prisma/db2/schema.prisma': _role_schema('AC', '../../node_modules/@prisma-db-2/client'),
        'backend/prisma/db2/schema.sqlite.prisma': _role_schema('AD', '../../node_modules/@prisma-db-2/client', 'sqlite'),
    })
    _write(tmp_path, {'backend/src/a.ts': """
        import { PrismaClient } from '@prisma-db-2/client';
        import type { User } from '@prisma-db-2/client';
        const db2 = new PrismaClient();
        export async function add(id: string) {
          await db2.user.create({ data: { id, role: 'C' } });
          await db2.user.create({ data: { id, role: 'Z' } });
        }
        export const a: User = { id: '1', role: 'C' };
        export const b: User = { id: '2', role: 'B' };
    """})
    code, text = _static(tmp_path)
    # which client a `user.create` goes through is not read: neither enum judges it
    assert code == 1 and _red_values(tmp_path, text) == [
        "User.role: backend/src/a.ts:9 writes 'B' outside 'A'|'C' (enum Role (backend/prisma/db2/schema.prisma:6))"], text


def test_an_import_of_a_generated_prisma_output_is_judged_by_its_own_schema(tmp_path):
    # r24 review (gate-2): Prisma 7's default output `generated/prisma` matched the generic client spelling
    # before the generator outputs were read, so the import never reached its own schema's set.
    _commit(tmp_path, {
        'prisma/schema.prisma': _role_schema('AB', '../src/generated/prisma'),
        'prisma/analytics/schema.prisma': _role_schema('AC', '../../src/generated/analytics'),
    })
    _write(tmp_path, {'src/a.ts': """
        import type { User } from './generated/prisma/client';
        import type { User as Event } from './generated/analytics';
        export const a: User = { id: '1', role: 'B' };
        export const b: User = { id: '2', role: 'C' };
        export const c: Event = { id: '3', role: 'B' };
    """})
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "User.role: src/a.ts:5 writes 'B' outside 'A'|'C' (enum Role (prisma/analytics/schema.prisma:6))",
        "User.role: src/a.ts:4 writes 'C' outside 'A'|'B' (enum Role (prisma/schema.prisma:6))"], text


def test_a_typescript_type_declared_with_different_sets_in_several_files_is_judged_by_its_own_declaration(tmp_path):
    # r24 review (gate-1): every `interface Props` of the project was judged by the first one by path.
    _commit(tmp_path, {
        'src/Badge.tsx': "export interface Props { variant: 'info' | 'warning' }\nexport const badge: Props = { variant: 'warning' };\n",
        'src/Button.tsx': "interface Props { variant: 'primary' | 'secondary' }\nexport const button: Props = { variant: 'primary' };\n",
        'src/Card.tsx': "interface Props { tone: 'flat' | 'raised' }\n",
    })
    _write(tmp_path, {
        'src/Button.tsx': "interface Props { variant: 'primary' | 'secondary' }\nexport const button: Props = { variant: 'primary' };\n"
                          "export const odd: Props = { variant: 'info' };\n",
        'src/Panel.tsx': "import type { Props } from './Badge';\nexport const panel: Props = { variant: 'primary' };\n",
        # no declaration in the file and none imported: which Props it is is unknown
        'src/Loose.tsx': "export const loose: Props = { variant: 'other' };\n",
        # a name declared once (or alike everywhere) judges every file, as before
        'src/Tile.tsx': "export const tile: Props = { tone: 'sunk' };\n",
    })
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "Props.tone: src/Tile.tsx:1 writes 'sunk' outside 'flat'|'raised' (src/Card.tsx:1)",
        "Props.variant: src/Panel.tsx:2 writes 'primary' outside 'info'|'warning' (src/Badge.tsx:1)",
        "Props.variant: src/Button.tsx:3 writes 'info' outside 'primary'|'secondary' (src/Button.tsx:1)"], text
    with closing(build(tmp_path)) as graph:
        from flowguard.intent import health, owners
        names = sorted(issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues)
    assert names == ['values:Props.tone', 'values:Props.variant', 'values:Props.variant:src/Button.tsx'], names


def test_a_schema_in_use_whose_field_is_no_enum_leaves_its_own_writes_to_no_enum(tmp_path):
    # r25 check of the gate-5/gate-4 fix: only the schemas whose enum types the field took part, so a package
    # whose own schema in use types User.role as a String, and an object typed from that schema's client, were
    # still judged by another schema's enum.
    write = "export async function add(prisma: any, id: string) {\n  await prisma.user.create({ data: { id, role: '%s' } });\n}\n"
    root = tmp_path / 'packages'
    _commit(root, {
        'apps/api/package.json': '{"name": "api"}', 'apps/api/prisma/schema.prisma': _role_schema('AB'),
        'apps/worker/package.json': '{"name": "worker"}', 'apps/worker/prisma/schema.prisma': _role_schema(None),
    })
    _write(root, {
        'apps/worker/src/w.ts': write % 'Z',
        'apps/worker/src/t.ts': "import type { User } from '@prisma/client';\nexport const u: User = { id: '1', role: 'Z' };\n",
        'apps/api/src/a.ts': write % 'Z',
        # a package without a schema of its own: the first schema in use whose enum types the field, as before
        'scripts/seed.ts': write % 'Z',
    })
    code, text = _static(root)
    assert code == 1 and _red_values(root, text) == [
        "User.role: apps/api/src/a.ts:add writes 'Z' outside 'A'|'B' (enum Role (apps/api/prisma/schema.prisma:1))",
        "User.role: scripts/seed.ts:add writes 'Z' outside 'A'|'B' (enum Role (apps/api/prisma/schema.prisma:1))"], text
    root = tmp_path / 'clients'
    _commit(root, {
        'backend/package.json': '{"name": "backend"}',
        'backend/prisma/db1/schema.prisma': _role_schema('AB', '../../node_modules/@prisma-db-1/client'),
        'backend/prisma/db2/schema.prisma': _role_schema(None, '../../node_modules/@prisma-db-2/client'),
    })
    _write(root, {'backend/src/a.ts': """
        import type { User } from '@prisma-db-2/client';
        import type { User as Account } from '@prisma-db-1/client';
        export const a: User = { id: '1', role: 'Z' };
        export const b: Account = { id: '2', role: 'Z' };
        export async function add(prisma: any, id: string) {
          await prisma.user.create({ data: { id, role: 'Z' } });
        }
    """})
    code, text = _static(root)
    # db2's String judges its own client's object by no enum; which client `prisma.user.create` goes through is
    # unknown while the package's two schemas type the field differently
    assert code == 1 and _red_values(root, text) == [
        "User.role: backend/src/a.ts:4 writes 'Z' outside 'A'|'B' (enum Role (backend/prisma/db1/schema.prisma:6))"], text


def test_a_typed_object_in_a_file_that_declares_its_type_without_a_set_is_not_judged_by_another_files_set(tmp_path):
    # r25 check of the gate-1 fix: only the declarations with a set of a member counted, so Card's own
    # `interface Props { variant: string }` object was judged by Badge's `variant: 'info' | 'warning'`.
    _commit(tmp_path, {
        'src/Badge.tsx': "export interface Props { variant: 'info' | 'warning' }\nexport const badge: Props = { variant: 'info' };\n",
    })
    _write(tmp_path, {
        'src/Card.tsx': "export interface Props { variant: string; size?: number }\n\nexport const cardDefaults: Props = { variant: 'outline' };\n",
        'src/Alert.tsx': "type Props = { variant: string };\nexport const alert: Props = { variant: 'filled' };\n",
        'src/Form.tsx': "class Props { variant = 'plain'; }\nexport const form: Props = { variant: 'boxed' };\n",
        'src/Deck.tsx': "import type { Props } from './Card';\nexport const deck: Props = { variant: 'stacked' };\n",
        'src/Panel.tsx': "import type { Props } from './Badge';\nexport const panel: Props = { variant: 'error' };\n",
        # no declaration in the file and none imported: the member's only set judges it, as before
        'src/Loose.tsx': "export const loose: Props = { variant: 'other' };\n",
        # a type declared inside a function is no declaration of the file
        'src/Inner.tsx': "export function make() {\n  type Props = { variant: string };\n  return 1;\n}\n",
    })
    with closing(build(tmp_path)) as graph:
        assert graph.ts_type_files()['Props'] == {'src/Alert.tsx', 'src/Badge.tsx', 'src/Card.tsx', 'src/Form.tsx'}
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "Props.variant: src/Loose.tsx:1 writes 'other' outside 'info'|'warning' (src/Badge.tsx:1)",
        "Props.variant: src/Panel.tsx:2 writes 'error' outside 'info'|'warning' (src/Badge.tsx:1)"], text


def test_typescript_sets_of_one_name_from_aliases_of_one_file_keep_apart_names(tmp_path):
    # r25 check of the gate-6 fix: a TS set's further name added the file its alias came from, so three
    # components' `interface Props { variant: XVariant }` of one variants.ts got two equal names and one
    # decision closed both (5.0: a known.toml entry names one of them).
    _commit(tmp_path, {
        'src/variants.ts': "export type BadgeVariant = 'info' | 'warning';\nexport type ButtonVariant = 'primary' | 'secondary';\n"
                           "export type LinkVariant = 'plain' | 'underline';\n",
        **{f'src/{name}.tsx': f"import type {{ {name}Variant }} from './variants';\ninterface Props {{ variant: {name}Variant }}\n"
                              f"export const {name.lower()}: Props = {{ variant: 'nope' }};\n" for name in ('Badge', 'Button', 'Link')},
    })
    with closing(build(tmp_path)) as graph:
        from flowguard.intent import health, owners
        names = sorted(issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues)
    assert names == ['values:Props.variant', 'values:Props.variant:src/Button.tsx', 'values:Props.variant:src/Link.tsx'], names
    code, text = _static_details(tmp_path)
    # each set is one problem and keeps its line
    assert code == 0 and [line.partition(' -> ')[0] for line in _block(text, everything=True) if line.startswith('before: values ')] == [
        f'before: values Props.variant at {name}.tsx:3 was broken at task start' for name in ('Badge', 'Button', 'Link')], text
    assert [_detail(tmp_path, f'before: values Props.variant at src/{name}.tsx:3 ')[0] for name in ('Badge', 'Button', 'Link')] == [
        'declared at BadgeVariant (src/variants.ts:1)', 'declared at ButtonVariant (src/variants.ts:2)',
        'declared at LinkVariant (src/variants.ts:3)']
    assert cache.structure_summary(_config(tmp_path))['count'] == 3
    # a known.toml entry names Link's problem alone: its line turns known, the other two stay before
    code, text = _flowguard(tmp_path, 'known', 'add', 'values:Props.variant:src/Link.tsx', '--act', 'leave', '--why',
                            'the link component keeps the nope variant until the design review ends', '--site', 'src/Link.tsx:link')
    assert code == 0, text
    code, text = _static_details(tmp_path)
    assert code == 0 and [line.partition(' -> ')[0] for line in _block(text, everything=True)
                          if line.startswith(('before: values ', 'known: '))] == [
        'before: values Props.variant at Badge.tsx:3 was broken at task start',
        'before: values Props.variant at Button.tsx:3 was broken at task start',
        'known: known.values-props-variant-src-link-tsx at Link.tsx:3'], text


def test_a_guessed_schemas_enum_keeps_the_plain_name_beside_a_check_as_4_1_named_it(tmp_path):
    # r25 check of the gate-6 fix: 4.1 read every Prisma enum, a guessed template's too, before a CHECK, so its
    # one problem of the field was the enum's; the RC gave the plain name to the CHECK, and the problem a 4.1
    # decision had closed came back under the enum's file (5.0: a known.toml entry names it so).
    schema = ('model Account {\n  id     String @id\n  status %s\n  @@map("accounts")\n}\n')
    _commit(tmp_path, {
        'prisma/schema.postgres.prisma': 'datasource db {\n  provider = "postgresql"\n  url      = env("DATABASE_URL")\n}\n\n'
                                         'enum Status {\n  open\n  closed\n  gone\n}\n\n' + schema % 'Status',
        'prisma/schema.sqlite.prisma': 'datasource db {\n  provider = "sqlite"\n  url      = env("DATABASE_URL")\n}\n\n' + schema % 'String',
        'prisma/migrations/001/migration.sql': "CREATE TABLE accounts (id TEXT, status TEXT CHECK (status IN ('open', 'closed')));\n",
        'src/a.ts': """
            export async function add(prisma: any, id: string) {
              await prisma.account.create({ data: { id, status: 'gone' } });
              await prisma.account.create({ data: { id, status: 'zzz' } });
            }
        """,
    })
    with closing(build(tmp_path)) as graph:
        from flowguard.intent import health, owners
        names = sorted(issue.name for issue in health.values(owners.Change(_config(tmp_path), graph, None)).issues)
    assert names == ['values:Account.status', 'values:Account.status:prisma/migrations/'], names
    code, text = _static_details(tmp_path)
    # each set keeps its line (the enum's, the CHECK's, which 4.1 did not read beside it, and the declarations that differ)
    assert code == 0 and [line.partition(' -> ')[0] for line in _block(text, everything=True)[:2]] == [
        'before: values Account.status at a.ts:add was broken at task start'] * 2, text
    shown = _cli_fixture.last(tmp_path).splitlines()
    assert [shown[index + 1].strip() for index, line in enumerate(shown) if line.startswith('before: values ')] == [
        'declared at CHECK prisma/migrations/001/migration.sql:1',
        'declared at enum Status (prisma/schema.postgres.prisma:6, generator schema not found; checked against all schemas in this package)']
    assert cache.structure_summary(_config(tmp_path))['count'] == 2


def test_a_schema_folder_at_the_repository_root_keeps_its_name_in_the_brief(tmp_path):
    # r25 check: a schema folder is named by its folder, the repository root's `./`, and the session brief's
    # short names of its column and onDelete problems read `缺列 .` and `onDelete .`.
    source = 'datasource db {\n  provider = "postgresql"\n  url      = env("DATABASE_URL")\n}\n'
    user = ('model User {\n  id       String  @id\n  name     String\n  parentId String?\n'
            '  parent   User?   @relation("tree", fields: [parentId], references: [id], onDelete: Cascade)\n'
            '  children User[]  @relation("tree")\n}\n')
    _commit(tmp_path, {'package.json': '{"name": "app", "prisma": {"schema": "db/schema.prisma"}}\n',
                       'db/schema.prisma': source + '\n' + user, 'a.prisma': source,
                       'b.prisma': user.replace('  name     String\n', '').replace('Cascade', 'Restrict')})
    with closing(build(tmp_path)) as graph:
        from flowguard.intent import health, owners
        change = owners.Change(_config(tmp_path), graph, None)
        found = [(issue.name, issue.short) for issue in [*health.columns(change).issues, *health.delete_rules(change).issues]]
    assert found == [('columns:./~db/schema.prisma', 'missing columns ./'), ('ondelete:./~db/schema.prisma', 'onDelete ./')], found


def test_archived_prisma_files_take_no_part_in_two_declarations_differ(tmp_path):
    # r24 review (gate-9): a release snapshot under docs/ was compared with the live enum and the lead advised
    # adding the new value to it.
    item = 'enum Kind {\n%s}\n\nmodel Item {\n  id   String @id\n  kind Kind\n  @@map("items")\n}\n'
    _commit(tmp_path, {
        'prisma/schema.prisma': item % '  A\n  B\n  C\n',
        'docs/release-1.0/schema.prisma': item % '  A\n  B\n',
        'docs/history/001.sql': "CREATE TABLE items (id TEXT, kind TEXT CHECK (kind IN ('A', 'B')));\n",
        'src/kinds.ts': "export const KINDS = ['A', 'B', 'C'] as const;\nexport type Kind = (typeof KINDS)[number];\n",
    })
    _write(tmp_path, {'prisma/schema.prisma': item % '  A\n  B\n  C\n  D\n'})
    code, text = _flowguard(tmp_path, 'check', '--static')
    # the release snapshot keeps prisma/ in the live path
    impact = ("impact: declarations Item.kind: prisma/schema.prisma:1 declares 'A' | 'B' | 'C' | 'D'; "
              "src/kinds.ts:2 declares 'A' | 'B' | 'C' -> these declarations differ in their values")
    step = ("whether they must differ is the owner's decision; "
            'python -m flowguard known add declarations:Item.kind --act leave --why TEXT records that')
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    assert code == 0 and _block(text) == [impact + '... more: python -m flowguard show --last'], text
    assert [line for line, _ in _last(tmp_path, 'impact: ')] == [f'{impact}; {step}']


def test_a_prisma_client_type_under_an_alias_a_namespace_or_a_generator_output_is_gated_by_its_model(tmp_path):
    # 4.2 review: `{ Item as Row }` was marked a client type but gated as Row.kind, so never; `P.Item` of a
    # namespace import and a type imported from the generator's own output folder were not client types.
    _commit(tmp_path, {'prisma/schema.prisma': """
        generator client {
          provider = "prisma-client-js"
          output   = "../generated/db"
        }

        enum Kind {
          A
          B
        }

        model Item {
          id   String @id
          kind Kind
        }
    """})
    _write(tmp_path, {
        'src/alias.ts': """
            import type { Item as Row } from '@prisma/client';
            export const row: Row = { id: '1', kind: 'C' };
        """,
        'src/space.ts': """
            import * as P from '@prisma/client';
            import { Prisma } from '@prisma/client';
            export const one: P.Item = { id: '1', kind: 'D' };
            export const two = { id: '2', kind: 'E' } satisfies Prisma.Item;
            export const three = { id: '3', kind: 'F' } as P.ItemCreateInput;
        """,
        'src/output.ts': """
            import type { Item } from '../generated/db';
            export const four: Item = { id: '4', kind: 'G' };
        """,
        # a module that re-exports the client's types is not followed
        'src/models.ts': "export type { Item } from '@prisma/client';\n",
        'src/elsewhere.ts': """
            import type { Item } from './models';
            export const five: Item = { id: '5', kind: 'H' };
        """,
    })
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "Item.kind: src/alias.ts:2 writes 'C' outside 'A'|'B' (enum Kind (prisma/schema.prisma:6))",
        "Item.kind: src/output.ts:2 writes 'G' outside 'A'|'B' (enum Kind (prisma/schema.prisma:6))",
        "Item.kind: src/space.ts:3 writes 'D', 'E' outside 'A'|'B' (enum Kind (prisma/schema.prisma:6))"], text


def test_value_sets_come_from_the_schemas_in_use_keep_checks_and_keep_typescript_types_apart(tmp_path):
    # Planning Tool 0.6.28 (round 21, V1/V2/P01): the enum of a SQLite template the generator never reads
    # gated the field and hid every CHECK; a frontend interface Demand was gated by the Prisma model Demand.
    files = {
        'backend/package.json': '{"name": "backend", "scripts": {"generate": "prisma generate && '
                                'prisma generate --schema=prisma/central/central.prisma"}}\n',
        'backend/prisma/schema.prisma': '''
            datasource db {
              provider = "sqlserver"
              url      = env("DATABASE_URL")
            }

            model Notice {
              id   String @id
              kind String
              @@map("notices")
            }

            model Demand {
              id   String @id
              unit String
              @@map("demands")
            }
        ''',
        'backend/prisma/schema.sqlite.prisma': '''
            datasource db {
              provider = "sqlite"
              url      = env("DATABASE_URL")
            }

            enum NoticeKind {
              CREATED
            }

            enum DemandUnit {
              FTE_MONTH
              HEADCOUNT
            }

            model Notice {
              id   String     @id
              kind NoticeKind
              @@map("notices")
            }

            model Demand {
              id   String     @id
              unit DemandUnit
              @@map("demands")
            }
        ''',
        'backend/prisma/central/central.prisma': '''
            datasource db {
              provider = "postgresql"
              url      = env("CENTRAL_URL")
            }

            enum Level {
              LOW
              HIGH
            }

            model Gauge {
              id    String @id
              level Level
              @@map("gauges")
            }
        ''',
        'backend/prisma/migrations/001/migration.sql': '''
            CREATE TABLE notices (id NVARCHAR(36), kind NVARCHAR(20) CHECK (kind IN ('CREATED', 'UPDATED')));
            CREATE TABLE demands (id NVARCHAR(36), unit NVARCHAR(20) CHECK (unit IN ('FTE_MONTH', 'HEADCOUNT')));
        ''',
        'backend/prisma/central/migrations/001/migration.sql': '''
            CREATE TABLE gauges (id TEXT, level TEXT CHECK (level IN ('LOW', 'HIGH', 'MID')));
        ''',
        'docs/history/old-setup.sql': '''
            CREATE TABLE notices (id NVARCHAR(36), kind NVARCHAR(20) CHECK (kind IN ('CREATED', 'ARCHIVED')));
        ''',
        'backend/src/types/notice.ts': '''
            export type NoticeKind = 'CREATED' | 'UPDATED' | 'DELETED';
        ''',
        'backend/src/notice.service.ts': '''
            export async function notify(prisma: any) {
              await prisma.notice.create({ data: { kind: 'UPDATED' } });
              await prisma.notice.create({ data: { kind: 'ARCHIVED' } });
              await prisma.gauge.create({ data: { level: 'MID' } });
            }
        ''',
        'frontend/package.json': '{"name": "frontend"}\n',
        'frontend/src/types.ts': '''
            export interface Demand { unit: 'FTE' | 'HOURS'; }
        ''',
        'frontend/src/demand.ts': '''
            import type { Demand } from './types';
            export const first: Demand = { unit: 'FTE' };
            export const second = { unit: 'DAYS' } as Demand;
        ''',
    }
    _commit(tmp_path, files)
    with closing(build(tmp_path)) as graph:
        assert graph.prisma_schemas_in_use() == {'backend/prisma/schema.prisma', 'backend/prisma/central/central.prisma'}
        sets = sorted((row['key'], row['field'], row['values'], row['kind']) for row in graph.value_sets())
        assert sets == [('Demand.unit', 'Demand.unit', ('FTE_MONTH', 'HEADCOUNT'), 'sql-check'),
                        ('Demand.unit', 'ts:Demand.unit', ('FTE', 'HOURS'), 'ts-type'),
                        ('Gauge.level', 'Gauge.level', ('LOW', 'HIGH'), 'prisma-enum'),
                        ('Gauge.level', 'Gauge.level', ('LOW', 'HIGH', 'MID'), 'sql-check'),
                        ('Notice.kind', 'Notice.kind', ('CREATED', 'UPDATED'), 'sql-check')], sets
    code, text = _static_details(tmp_path)
    # 'UPDATED' is in the CHECK the database runs (the template enum lacks it); the archived description under
    # docs/ does not add 'ARCHIVED'; 'MID' passes the CHECK but not the enum of the schema in use; the frontend
    # Demand is judged by its own union only. Every one was there at the task start: before, with --all. The central
    # schema's migration.sql keeps the other one's path from shortening past prisma/.
    assert code == 0 and [line.partition(' -> ')[0] for line in _block(text, everything=True)] == [
        f'before: {subject} at {place} was broken at task start' for subject, place in (
            ('values Gauge.level', 'notice.service.ts:notify'), ('values Notice.kind', 'notice.service.ts:notify'),
            ('values Demand.unit', 'demand.ts:3'), ('declarations Gauge.level', 'central.prisma:6'),
            ('declarations Notice.kind', 'prisma/migrations/001/migration.sql:1'))], text
    shown = _cli_fixture.last(tmp_path).splitlines()
    assert [shown[index + 1].strip() for index, line in enumerate(shown) if line.startswith('before: values ')] == [
        'declared at enum Level (backend/prisma/central/central.prisma:6)', 'declared at CHECK backend/prisma/migrations/001/migration.sql:1',
        'declared at frontend/src/types.ts:1'], shown


def _config(root):
    from flowguard.intent.config import load_config
    return load_config(root)


# ---- pairs across JS/TS calls resolved by name -------------------------------------------------------

def test_a_registered_typescript_pair_follows_calls_resolved_by_name(tmp_path):
    files = {
        'prisma/schema.prisma': '''
            model Central {
              id        String @id
              orgUnitId String
            }

            model Local {
              id     String @id
              unitId String
            }
        ''',
        'src/central.ts': '''
            export const centralService = {
              async move(prisma: any, id: string, unit: string) {
                await prisma.central.update({ where: { id }, data: { orgUnitId: unit } });
                await this.mirror(prisma, id, unit);
              },
              async mirror(prisma: any, id: string, unit: string) {
                await prisma.local.update({ where: { id }, data: { unitId: unit } });
              },
            };
        ''',
    }
    _commit(tmp_path, files)
    _write(tmp_path, {'src/owners.ts': '// flowguard: together Central.orgUnitId Local.unitId\nexport {};\n'})
    code, text = _static(tmp_path)
    assert code == 0 and _block(text) == [], text            # move writes Local.unitId through this.mirror()
    _write(tmp_path, {'src/admin.ts': '''
        export async function editCentral(prisma: any, id: string, unit: string) {
          await prisma.central.update({ where: { id }, data: { orgUnitId: unit } });
        }
    '''})
    code, text = _static(tmp_path)
    assert code == 1, text
    assert _reds(tmp_path, text) == [
        ('red: together Central.orgUnitId: admin.ts:editCentral writes Central.orgUnitId without Local.unitId '
         '-> also write Local.unitId in editCentral',
         ['Local.unitId is written by mirror (src/central.ts:7), outside the operation of editCentral (callers 3 up / 3 down)',
          'JS/TS calls resolved by name'])], text


# Round 22 E1, hole 1: the four `w1` wrong fixes of the Planning Tool's registered pairs write the partner field as
# `undefined`, which Prisma leaves as it is. Each passed check --static as if the partner were written.
E1_SCHEMA = '''
    model CentralEmployee {
      id        String @id
      orgUnitId String
    }

    model Employee {
      id                   String @id
      sapReference         String
      organizationalUnitId String?
    }

    model Project {
      id       String @id
      leaderId String
    }

    model ProjectMember {
      id         String @id
      projectId  String
      employeeId String
      role       String
    }

    model CentralOrgUnit {
      id                String @id
      managerEmployeeId String?
      managerSapNumber  String?
    }

    model PspElement {
      id             Int  @id
      parentPspId    Int?
      hierarchyLevel Int
    }
'''
E1_OWNERS = ('// flowguard: together CentralEmployee.orgUnitId Employee.organizationalUnitId\n'
             '// flowguard: together Project.leaderId ProjectMember.*\n'
             '// flowguard: together CentralOrgUnit.managerEmployeeId CentralOrgUnit.managerSapNumber\n'
             '// flowguard: together PspElement.parentPspId PspElement.hierarchyLevel\nexport {};\n')
E1_WRONG_FIXES = {
    'CentralEmployee.orgUnitId': '''
        export async function reassignHomeUnit(prisma: any, id: string, orgUnitId: string) {
          await prisma.centralEmployee.update({ where: { id }, data: { orgUnitId } });
          await prisma.employee.updateMany({ where: { sapReference: id }, data: { organizationalUnitId: undefined } });
        }
    ''',
    'Project.leaderId': '''
        export async function changeProjectLeader(prisma: any, projectId: string, employeeId: string) {
          return prisma.$transaction(async (tx: any) => {
            await tx.projectMember.updateMany({ where: { projectId, employeeId }, data: { role: undefined } });
            await tx.project.update({ where: { id: projectId }, data: { leaderId: employeeId } });
          });
        }
    ''',
    'CentralOrgUnit.managerEmployeeId': '''
        export async function setUnitManager(prisma: any, orgUnitId: string, employeeId: string) {
          await prisma.centralOrgUnit.update({
            where: { id: orgUnitId },
            data: { managerEmployeeId: employeeId, managerSapNumber: undefined },
          });
        }
    ''',
    'PspElement.parentPspId': '''
        export async function reparentLeafElement(prisma: any, elementId: number, newParentId: number) {
          await prisma.pspElement.update({
            where: { id: elementId },
            data: { parentPspId: newParentId, hierarchyLevel: undefined },
          });
        }
    ''',
}
# Prisma's `{ set: undefined }` leaves the field as it is too, and so does undefined as the operand of the four
# number operations (round 22 E1 review: `{ increment: undefined }`, `void 0` and `data.x = undefined` were writes).
for op in ('set', 'increment', 'decrement', 'multiply', 'divide'):
    E1_WRONG_FIXES[f'PspElement.parentPspId {{ {op} }}'] = E1_WRONG_FIXES['PspElement.parentPspId'].replace(
        'hierarchyLevel: undefined', f'hierarchyLevel: {{ {op}: undefined }}')
E1_WRONG_FIXES['PspElement.parentPspId void'] = E1_WRONG_FIXES['PspElement.parentPspId'].replace('undefined', 'void 0')
E1_WRONG_FIXES['PspElement.parentPspId member'] = '''
        export async function reparentLeafElement(prisma: any, elementId: number, newParentId: number) {
          const data: any = { parentPspId: newParentId };
          data.hierarchyLevel = undefined;
          await prisma.pspElement.update({ where: { id: elementId }, data });
        }
    '''


@pytest.mark.parametrize('case', sorted(E1_WRONG_FIXES))
def test_a_partner_field_written_as_undefined_is_not_written(tmp_path, case):
    owner = case.partition(' ')[0]
    _commit(tmp_path, {'prisma/schema.prisma': E1_SCHEMA, 'src/owners.ts': E1_OWNERS})
    _write(tmp_path, {'src/change.ts': E1_WRONG_FIXES[case]})
    code, text = _static(tmp_path)
    red = _lines(text, 'red: ')
    assert code == 1 and len(red) == 1 and red[0].startswith(f'red: together {owner}: change.ts:'), text
    # null is a value Prisma writes: the same change with null holds the pair.
    _write(tmp_path, {'src/change.ts': E1_WRONG_FIXES[case].replace('undefined', 'null').replace('void 0', 'null')})
    code, text = _static(tmp_path)
    assert code == 0 and not _lines(text, 'red: '), text


def test_the_pair_reds_of_two_owners_are_two_lines(tmp_path):
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Central {
              id        String @id
              orgUnitId String
            }

            model Local {
              id     String @id
              unitId String
            }

            model Project {
              id       String @id
              leaderId String
            }

            model Member {
              id   String @id
              role String
            }
        ''',
        'src/owners.ts': '// flowguard: together Central.orgUnitId Local.unitId\n// flowguard: together Project.leaderId Member.*\nexport {};\n',
    })
    _write(tmp_path, {'src/admin.ts': '''
        export async function editCentral(prisma: any, id: string, unit: string) {
          await prisma.central.update({ where: { id }, data: { orgUnitId: unit } });
        }

        export async function lead(prisma: any, id: string, leaderId: string) {
          await prisma.project.update({ where: { id }, data: { leaderId } });
        }
    '''})
    code, text = _static(tmp_path)
    assert code == 1 and [line for line, _ in _daily_red_receipt(tmp_path, text, 2)] == [
        'red: together Central.orgUnitId: src/admin.ts:editCentral writes Central.orgUnitId without Local.unitId -> also write Local.unitId in editCentral',
        'red: together Project.leaderId: src/admin.ts:lead writes Project.leaderId without Member.* -> also write Member in lead'], text


def test_pytest_reports_a_pair_that_a_typescript_change_breaks(tmp_path):
    # Planning Tool 0.6.28 (round 21, V3/G29): the plugin counted only .py files as changes, so the root
    # pytest passed quietly while check --static had this task's pair reds.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Central {
              id        String @id
              orgUnitId String
            }

            model Local {
              id     String @id
              unitId String
            }
        ''',
        'src/owners.ts': '// flowguard: together Central.orgUnitId Local.unitId\nexport {};\n',
        'tests/test_ok.py': 'def test_ok():\n    assert True\n',
        'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    })
    code, text = _pytest(tmp_path)
    assert code == 0 and 'missing paired write' not in text, text
    _write(tmp_path, {'src/admin.ts': '''
        export async function editCentral(prisma: any, id: string, unit: string) {
          await prisma.central.update({ where: { id }, data: { orgUnitId: unit } });
        }
    '''})
    code, text = _pytest(tmp_path)
    assert code == 1, text
    assert ('red: together Central.orgUnitId: admin.ts:editCentral writes Central.orgUnitId without Local.unitId '
            '-> also write Local.unitId in editCentral') in text.splitlines(), text
    shown = _cli_fixture.last(tmp_path).splitlines()          # the red line in full, its detail under it
    red = shown.index('red: together Central.orgUnitId: src/admin.ts:editCentral writes Central.orgUnitId without '
                      'Local.unitId -> also write Local.unitId in editCentral')
    assert shown[red + 1] == '    JS/TS calls resolved by name', shown


def test_the_value_gate_reads_the_fallback_of_a_nullish_default(tmp_path):
    # Planning Tool 0.6.28 (round 21, G16): `sourceType: input.sourceType ?? 'CSV_IMPORT'` was not judged,
    # `sourceType: 'CSV_IMPORT'` was red.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Project {
              id         String @id
              sourceType String
              @@map("projects")
            }
        ''',
        'prisma/migrations/001/migration.sql': '''
            CREATE TABLE projects (id TEXT, sourceType TEXT CHECK (sourceType IN ('MANUAL', 'IMPORT')));
        ''',
    })
    _write(tmp_path, {'src/projects.ts': '''
        export async function create(prisma: any, input: any) {
          await prisma.project.create({ data: { sourceType: input.sourceType ?? 'MANUAL' } });
          await prisma.project.create({ data: { sourceType: input.sourceType ?? 'CSV_IMPORT' } });
          await prisma.project.create({ data: { sourceType: input.sourceType ?? input.fallback } });
        }
    '''})
    code, text = _static(tmp_path)
    assert code == 1 and _red_values(tmp_path, text) == [
        "Project.sourceType: src/projects.ts:create writes 'CSV_IMPORT' outside 'MANUAL'|'IMPORT' (CHECK prisma/migrations/001/migration.sql:1)"], text


def test_a_pair_limited_to_updates_does_not_hold_the_writes_that_make_a_row(tmp_path):
    # Planning Tool 0.6.28 (round 21, V4): the business references follow a SAP number when it changes; with
    # with= alone every function that creates an employee was red.
    owner = '// flowguard: together Employee.sapRef Opportunity.responsibleNo on=update\nexport {};\n'
    # The agreement holds at the baseline; the functions are this change's (a new agreement over old code is judged
    # against the baseline code: what it finds there was there before the change).
    _commit(tmp_path, {
        'src/owners.ts': owner,
        'prisma/schema.prisma': '''
            model Employee {
              id     String @id
              sapRef Int
            }

            model Opportunity {
              id            String @id
              responsibleNo Int
            }
        ''',
    })
    _write(tmp_path, {
        'src/employees.ts': '''
            export async function hire(prisma: any, id: string, sap: number) {
              await prisma.employee.create({ data: { id, sapRef: sap } });
            }
            export async function renumber(prisma: any, id: string, old: number, sap: number) {
              await prisma.employee.update({ where: { id }, data: { sapRef: sap } });
              await prisma.opportunity.updateMany({ where: { responsibleNo: old }, data: { responsibleNo: sap } });
            }
            export async function fixNumber(prisma: any, id: string, sap: number) {
              await prisma.employee.update({ where: { id }, data: { sapRef: sap } });
            }
        ''',
    })
    code, text = _static(tmp_path)
    assert code == 1, text
    assert _lines(text, 'red: ') == ['red: together Employee.sapRef: employees.ts:fixNumber writes Employee.sapRef without '
                                     'Opportunity.responsibleNo (updates only) -> also write Opportunity.responsibleNo in fixNumber'], text
    _write(tmp_path, {'src/owners.ts': owner.replace('on=update', 'on=create')})
    code, text = _static(tmp_path)
    assert code == 1 and _lines(text, 'red: ') == ['red: together Employee.sapRef: employees.ts:hire writes Employee.sapRef without '
                                                   'Opportunity.responsibleNo (creates only) -> also write Opportunity.responsibleNo in hire'], text
    _write(tmp_path, {'src/owners.ts': owner.replace('on=update', 'on=later')})
    code, text = _static(tmp_path)
    assert code == 1 and 'on= is update or create and follows the partners: together Model.field Other.field on=update' in text, text


def test_an_owner_line_with_on_out_of_place_names_the_on_form():
    # Round 21 verification of V4: on= after alone=, or on= without with=, got only the general owner form,
    # which says nothing about on= and claims with= is missing. In the 4.3 spelling on= follows the partners and
    # comes before except=; a together without partners says so, a writers line takes no on=.
    message = ('on= is update or create and follows the partners: together Model.field Other.field on=update '
               '(except=path:function(reason) after it)')
    for line in ('// flowguard: together A.b C.d except=a.ts:f(why) on=update\n', '// flowguard: together A.b C.d on=later\n'):
        facts = anchors.foreign_owners(line, 'typescript/a.ts', 'a.ts')
        assert [issue['message'] for issue in facts['anchor_issues']] == [message], (line, facts)
    for line, wanted in (('// flowguard: together A.b on=update\n', 'together needs Table.column (or Model.field) and its partners '
                          'Model.field[=value],..., then on= and except=path:function(reason)'),
                         ('// flowguard: writers A.b f on=create\n',
                          "writers needs a comma-separated list of functions: 'on=create'")):
        facts = anchors.foreign_owners(line, 'typescript/a.ts', 'a.ts')
        assert [issue['message'] for issue in facts['anchor_issues']] == [wanted], (line, facts)
    facts = anchors.foreign_owners('// flowguard: together A.b C.d on=update except=a.ts:f(why)\n', 'typescript/a.ts', 'a.ts')
    assert [(row['on'], tuple(row['pairs']), tuple(row['alone'])) for row in facts['anchors']] == [
        ('update', ('C.d',), ('typescript/a.ts:f(why)',))], facts


def test_a_pair_is_one_operation_when_a_caller_writes_both_fields_through_two_helpers(tmp_path):
    files = {
        'shop/__init__.py': '',
        'shop/store.py': '''
            # flowguard: together hires.reserved hires.state=held
            def _reserve_row(db, hire_id):
                db.execute("UPDATE hires SET reserved = 1 WHERE id = ?", (hire_id,))


            def _hold_row(db, hire_id):
                db.execute("UPDATE hires SET state = 'held' WHERE id = ?", (hire_id,))


            def reserve(db, hire_id):
                _reserve_row(db, hire_id)
                _hold_row(db, hire_id)


            def release(db, hire_id):
                db.execute("UPDATE hires SET reserved = 0 WHERE id = ?", (hire_id,))
        ''',
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    }
    _commit(tmp_path, {name: text for name, text in files.items() if name != 'shop/store.py'})
    _write(tmp_path, {'shop/store.py': files['shop/store.py']})
    code, text = _static(tmp_path)
    assert code == 1, text
    # _reserve_row writes reserved alone, but its caller reserve writes state='held' through _hold_row
    assert _lines(text, 'red: ') == [
        'red: together hires.reserved: store.py:release writes hires.reserved without hires.state=held -> also write hires.state=held in release'], text


def test_show_a_model_field_lists_sql_file_writes_and_counts_the_lines_it_leaves_out(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nscreen_lines = 6\n',
        'prisma/schema.prisma': '''
            model Employee {
              id                   String @id
              organizationalUnitId String @map("organizational_unit_id")
              @@map("employees")
            }
        ''',
        'prisma/setup.sql': "INSERT INTO employees (id, organizational_unit_id) VALUES ('e1', 'u1');\n",
        'src/employee.ts': '''
            export async function moveEmployee(prisma: any, id: string, unit: string) {
              await prisma.employee.update({ where: { id }, data: { organizationalUnitId: unit } });
            }
            export function employeeDeferred(id: string) { return id; }
            export function employeeUnitLabel(id: string) { return id; }
            export function employeeUnitCode(id: string) { return id; }
            export function employeeUnitName(id: string) { return id; }
        ''',
    })
    code, text = _flowguard(tmp_path, 'show', 'Employee.organizationalUnitId')
    assert code == 0, text                  # a .sql statement's write row has a call line too (no KeyError)
    lines = text.splitlines()
    assert 'writes Employee.organizationalUnitId prisma/setup.sql:1 <module> (sql:insert)' in lines, text
    assert 'writes Employee.organizationalUnitId src/employee.ts:2 moveEmployee (update)' in lines, text
    # "employeeDeferred" is no red line; the overflow names the command that prints the rest. The field's
    # declaration comes first, and the five names that only share a word with it are what is left out, with the line
    # that says so: six lines that --full adds.
    assert len(lines) == 6 and lines[2] == 'declared Employee.organizationalUnitId: String @map("organizational_unit_id") (prisma/schema.prisma:3)'
    assert lines[-1] == ('... 6 more lines, 5 of them only share a word with Employee.organizationalUnitId: python -m '
                         'flowguard show Employee.organizationalUnitId --full lists them all'), text
    code, full = _flowguard(tmp_path, 'show', 'Employee.organizationalUnitId', '--full')
    assert code == 0 and len(full.splitlines()) == 11 and 'employeeDeferred' in full and 'more lines' not in full, full
    assert full.splitlines()[5] == 'word matches: the 5 lines below only share a word with Employee.organizationalUnitId', full


def test_a_pair_operation_stays_in_production_code_and_in_its_own_package(tmp_path):
    # Planning Tool 0.6.28 `removeRole` (round 21, G13/G15): a frontend page with the same method names and a
    # backend test that calls both service methods satisfied the pair; a test's fixture write was a pair red.
    # The agreement holds at the baseline; the service is this change's (a new agreement over old code is judged
    # against the baseline code).
    _commit(tmp_path, {
        'backend/src/owners.ts': '// flowguard: together Unit.managerId Unit.managerSap\nexport {};\n',
        'backend/package.json': '{"name": "backend"}\n',
        'frontend/package.json': '{"name": "frontend"}\n',
        'backend/prisma/schema.prisma': '''
            model Unit {
              id         String  @id
              managerId  String?
              managerSap Int?
            }
        ''',
        'frontend/src/UnitPage.tsx': '''
            export function UnitPage(api: any) {
              api.removeManager('u1');
              api.setManager('u1', 7);
              return null;
            }
        ''',
        'backend/tests/unit.service.test.ts': '''
            import { unitService } from '../src/unit.service';
            await prisma.unit.create({ data: { id: 'u1', managerId: 'm1' } });
            export async function roundTrip(prisma: any) {
              await unitService.dropManager(prisma, 'u1');
              await unitService.setManager(prisma, 'u1', 7);
            }
        ''',
    })
    _write(tmp_path, {
        'backend/src/unit.service.ts': '''
            export const unitService = {
              async setManager(prisma: any, id: string, sap: number) {
                await prisma.unit.update({ where: { id }, data: { managerId: id, managerSap: sap } });
              },
              async moveManager(prisma: any, id: string, sap: number) {
                await prisma.unit.update({ where: { id }, data: { managerId: id } });
                await this.mirrorSap(prisma, id, sap);
              },
              async mirrorSap(prisma: any, id: string, sap: number) {
                await prisma.unit.update({ where: { id }, data: { managerSap: sap } });
              },
              async removeManager(prisma: any, id: string) {
                await prisma.unit.updateMany({ where: { managerId: id }, data: { managerId: null } });
              },
              async dropManager(prisma: any, id: string) {
                await prisma.unit.updateMany({ where: { managerId: id }, data: { managerId: null } });
              },
            };
        ''',
    })
    code, text = _static(tmp_path)
    assert code == 1, text
    # moveManager reaches mirrorSap through `this` in its own package; the page's calls are the frontend's own
    # names, and the test that calls dropManager is not part of its operation; the test's fixture is no write to hold.
    expected = [
        f'red: together Unit.managerId: backend/src/unit.service.ts:{name} writes Unit.managerId without Unit.managerSap '
        f'-> also write Unit.managerSap in {name}' for name in ('removeManager', 'dropManager')]
    assert [line for line, _ in _daily_red_receipt(tmp_path, text, 2)] == expected, text
    assert _lines(text, 'red: ') == [line.replace('backend/src/', '') for line in expected], text


def test_show_of_a_field_names_the_fields_its_writers_also_write_as_with_candidates(tmp_path):
    # Planning Tool 0.6.28 (round 21, P51/P22): PspElement.move changes parentPspId without hierarchyLevel;
    # registering the pair turns it red at once, but nothing pointed at the pair.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Node {
              id        String  @id
              parentId  String?
              level     Int
              title     String
              createdAt DateTime
            }
        ''',
        'src/nodes.ts': '''
            export async function addRoot(prisma: any, id: string, title: string) {
              await prisma.node.create({ data: { id, parentId: null, level: 0, title, createdAt: new Date() } });
            }
            export async function addChild(prisma: any, id: string, parent: any, title: string) {
              await prisma.node.create({ data: { id, parentId: parent.id, level: parent.level + 1, title, createdAt: new Date() } });
            }
            export async function move(prisma: any, id: string, parentId: string) {
              await prisma.node.update({ where: { id }, data: { parentId } });
            }
        ''',
    })
    code, text = _flowguard(tmp_path, 'show', 'Node.parentId')
    assert code == 0, text
    # id and createdAt are bookkeeping that every writer sets
    assert _lines(text, 'together candidate') == [
        'together candidate (reference only): Node.level is written by 2 of the 3 functions that write Node.parentId; not by '
        'src/nodes.ts:8 move -> if they must change together: // flowguard: together Node.parentId Node.level',
        'together candidate (reference only): Node.title is written by 2 of the 3 functions that write Node.parentId; not by '
        'src/nodes.ts:8 move -> if they must change together: // flowguard: together Node.parentId Node.title'], text


# ---- deletes that leave restricting children ---------------------------------------------------------

def test_arrow_member_writes_are_named_and_held_by_their_existing_declared_positions(tmp_path):
    schema = '''
        model Ticket {
          id String @id
          groupId String?
        }
    '''
    source = '''
        export const service = {
          remove: async (prisma, id) => { return id; },
          async rename(prisma, id) { await prisma.ticket.update({ where: { id }, data: { groupId: 'old' } }); },
        };
    '''
    _commit(tmp_path, {'prisma/schema.prisma': schema, 'src/service.ts': source})
    _write(tmp_path, {'src/service.ts': source.replace('return id;',
                                                     "await prisma.ticket.update({ where: { id }, data: { groupId: null } });")})
    code, text = _static(tmp_path)
    assert code == 0 and 'service.remove now writes Ticket.groupId' in text, text
    _write(tmp_path, {
        'src/owner.ts': '// flowguard: writers Ticket.groupId src/service.ts:service.remove,src/service.ts:service.rename\n',
        'docs/source.md': '# Service\n\n<!-- flowguard: about src/service.ts:service.remove -->\nSet the group to null.\n',
    })
    code, text = _static(tmp_path)
    assert code == 0 and not _lines(text, 'red: writers'), text
    code, shown = _flowguard(tmp_path, 'show', 'service.remove')
    assert code == 0 and 'described by docs/source.md:3 (about src/service.ts:service.remove)' in shown, shown


def test_delete_repoint_requires_the_old_foreign_key_selector(tmp_path):
    schema = '''
        model Parent {
          id String @id
          children Child[]
        }
        model Child {
          id String @id
          parentId String
          parent Parent @relation(fields: [parentId], references: [id], onDelete: NoAction)
        }
    '''
    _commit(tmp_path, {
        'prisma/schema.prisma': schema,
        'src/create.ts': 'export async function add(db, parentId) { await db.child.create({data: {parentId}}); }',
    })
    source = '''
        export async function merge(db, source, target) {
          await db.child.updateMany({ where: { parentId: source }, data: { parentId: target } });
          await db.parent.delete({ where: { id: source } });
        }
    '''
    _write(tmp_path, {'src/delete.ts': source})
    code, text = _static(tmp_path)
    assert code == 0 and not _lines(text, 'impact: delete '), text
    _write(tmp_path, {'src/delete.ts': source.replace('where: { parentId: source }', 'where: { id: source }')})
    code, text = _static(tmp_path)
    assert code == 0 and any('child tables Child' in line for line in _lines(text, 'impact: delete ')), text
    [line, *ignored] = _lines(text, 'impact: delete ')
    assert not ignored and 'calls resolved by name' not in line, text
    assert 'Child.updateMany in merge (src/delete.ts:2)' in '\n'.join(_detail(tmp_path, 'impact: delete ')), text
    _write(tmp_path, {'src/delete.ts': source.replace('db.child.updateMany', 'delegate(db, key).updateMany')})
    code, text = _static(tmp_path)
    assert code == 0 and any('child tables Child' in line for line in _lines(text, 'impact: delete ')), text
    assert 'none in the operation: callers 3 up / 3 down' in _detail(tmp_path, 'impact: delete '), text


REGISTRY_COUNTS = '''
    const REFERENCES = [
      { policy: 'BLOCK', count: (tx: any, ids: string[]) =>
        tx.label.count({ where: { shelfId: { in: ids } } }) },
      { policy: 'BLOCK', count: (tx: any, ids: string[]) =>
        tx.exhibit.count({ where: { floorShelfId: { in: ids } } }) },
    ] as const;
    export async function requireUnreferenced(tx: any, ids: string[]) {
      const matching = REFERENCES.filter(entry => entry.policy === 'BLOCK');
      const counts = await Promise.all(matching.map(entry => entry.count(tx, ids)));
      if (counts.some(count => count > 0)) throw new Error('Shelf is referenced');
    }
'''
REGISTRY_DELETE = '''
    import { requireUnreferenced } from './references.js';
    declare const store: { $transaction<T>(work: (tx: any) => Promise<T>): Promise<T> };
    declare const externalTx: any;
    export function removeShelf(shelfId: string) {
      return store.$transaction(async tx => {
        await requireUnreferenced(tx, [shelfId]);
        return tx.shelf.delete({ where: { id: shelfId } });
      });
    }
'''


def _registry_project(root):
    _commit(root, {
        'prisma/schema.prisma': '''
            model Shelf {
              id       String @id
              labels   Label[]
              exhibits Exhibit[]
            }
            model Label {
              id      String @id
              shelfId String
              shelf   Shelf @relation(fields: [shelfId], references: [id], onDelete: NoAction)
            }
            model Exhibit {
              id           String @id
              floorShelfId String
              floorShelf   Shelf @relation(fields: [floorShelfId], references: [id], onDelete: NoAction)
            }
        ''',
        'src/create.ts': '''
            export function addShelf(tx, id) { return tx.shelf.create({data: {id}}); }
            export function addLabel(tx, id, shelfId) { return tx.label.create({data: {id, shelfId}}); }
            export function addExhibit(tx, id, floorShelfId) { return tx.exhibit.create({data: {id, floorShelfId}}); }
        ''',
    })


def test_awaited_transaction_registry_names_unverified_counts_and_updates_warm_evidence(tmp_path):
    _registry_project(tmp_path)
    _write(tmp_path, {'src/delete.ts': REGISTRY_DELETE, 'src/references.ts': REGISTRY_COUNTS})
    finding = 'delete:src/delete.ts:removeShelf:Shelf'
    code, text = _static(tmp_path)
    assert code == 0 and not _lines(text, 'impact: delete Shelf'), text
    [line] = _lines(text, 'not compared: delete Shelf')
    assert 'could not verify registry counts for Exhibit.floorShelfId, Label.shelfId' in line, text
    assert finding in _names(tmp_path)
    [(_, detail)] = _last(tmp_path, 'not compared: delete Shelf')
    assert detail[:3] == [
        'awaited guard at src/delete.ts:6; registry dispatch at src/references.ts:9',
        'Exhibit.floorShelfId count at src/references.ts:5',
        'Label.shelfId count at src/references.ts:3',
    ], detail

    # The previously good count is now on a different key. The unchanged operation and other count still exist.
    _write(tmp_path, {'src/references.ts': REGISTRY_COUNTS.replace('floorShelfId: { in: ids }', 'id: { in: ids }')})
    code, text = _static_details(tmp_path)
    assert code == 0 and 'could not verify registry counts for Label.shelfId' in text, text
    [line] = _lines(text, 'impact: delete Shelf')
    assert 'NoAction child tables Exhibit are not deleted, cleared or counted' in line, text
    assert 'child tables Exhibit, Label' not in line, text
    _write(tmp_path, {'src/references.ts': REGISTRY_COUNTS})
    code, text = _static_details(tmp_path)
    assert code == 0 and 'could not verify registry counts for Exhibit.floorShelfId, Label.shelfId' in text, text
    assert not _lines(text, 'impact: delete Shelf'), text

    # One guarded callback cannot cover a second delete in the same reported function.
    extra_delete = 'void store.$transaction(async tx => tx.shelf.delete({ where: { id: shelfId } }));\n      '
    _write(tmp_path, {'src/delete.ts': REGISTRY_DELETE.replace('return store.$transaction', extra_delete + 'return store.$transaction')})
    code, text = _static_details(tmp_path)
    assert code == 0 and not _lines(text, 'not compared: delete Shelf'), text
    [line] = _lines(text, 'impact: delete Shelf')
    assert 'NoAction child tables Exhibit, Label are not deleted, cleared or counted in the same operation' in line, text


@pytest.mark.parametrize('variant', ('missing', 'other-client', 'unawaited', 'optional', 'ordinary-count', 'other-registry', 'other-ids'))
def test_registry_counts_elsewhere_do_not_replace_the_missing_child_advisory(tmp_path, variant):
    _registry_project(tmp_path)
    delete, registry = REGISTRY_DELETE, REGISTRY_COUNTS
    if variant == 'missing':
        delete = delete.replace('await requireUnreferenced(tx, [shelfId]);', '')
    elif variant == 'other-client':
        delete = delete.replace('requireUnreferenced(tx,', 'requireUnreferenced(externalTx,')
    elif variant == 'unawaited':
        delete = delete.replace('await requireUnreferenced', 'void requireUnreferenced')
    elif variant == 'optional':
        delete = delete.replace('requireUnreferenced(tx,', 'requireUnreferenced?.(tx,')
    elif variant == 'other-ids':
        delete = delete.replace('[shelfId]', '[anotherId]')
    elif variant == 'ordinary-count':
        registry = registry.replace('tx.label.count', 'tx.count').replace('tx.exhibit.count', 'tx.count')
    else:
        wrong = registry.partition('    export async function')[0].replace('REFERENCES', 'UNCONNECTED')
        registry = wrong + registry.replace('shelfId: { in: ids }', 'id: { in: ids }').replace('floorShelfId: { in: ids }', 'id: { in: ids }')
    _write(tmp_path, {'src/delete.ts': delete, 'src/references.ts': registry})
    code, text = _static_details(tmp_path)
    assert code == 0 and not _lines(text, 'not compared: delete Shelf'), text
    [line] = _lines(text, 'impact: delete Shelf')
    assert 'NoAction child tables Exhibit, Label are not deleted, cleared or counted in the same operation' in line, text


def test_a_new_hard_delete_names_the_children_it_leaves_once_per_function_and_parent(tmp_path):
    _planning(tmp_path)
    _commit(tmp_path, {
        'backend/prisma/notes.prisma': '''
            model EmployeeNote {
              id         String   @id
              employeeId String
              employee   Employee @relation(fields: [employeeId], references: [id], onDelete: NoAction)
            }

            model EmployeeBadge {
              id         String   @id
              employeeId String
              employee   Employee @relation(fields: [employeeId], references: [id], onDelete: NoAction)
            }

            model EmployeeLog {
              id         String   @id
              employeeId String
              employee   Employee @relation(fields: [employeeId], references: [id], onDelete: Cascade)
            }
        ''',
        'backend/src/services/notes.service.ts': '''
            export async function addNote(prisma: any, employeeId: string) {
              await prisma.employeeNote.create({ data: { employeeId } });
            }
            export async function purgeBadges(prisma: any) {
              await prisma.employeeBadge.deleteMany({});
            }
        ''',
    })
    _write(tmp_path, {'backend/src/services/hard-delete.service.ts': '''
        export async function hardDeleteEmployee(prisma: any, id: string) {
          const blockers = await prisma.authorityAssignment.count({ where: { OR: [{ employeeId: id }, { sourceRef: id }] } });
          if (blockers) throw new Error('blocked');
          await prisma.userRole.deleteMany({ where: { employeeId: id } });
          await prisma.auditEvent.updateMany({ where: { actorId: id }, data: { actorId: null } });
          await removeEmployeeRow(prisma, id);
        }
        async function removeEmployeeRow(prisma: any, id: string) {
          await prisma.employee.delete({ where: { id } });
          await prisma.employee.delete({ where: { id: 'archive-' + id } });
        }
    '''})
    code, text = _static(tmp_path)
    assert code == 0, text
    deletes = _last(tmp_path, 'impact: delete ')
    assert len(deletes) == 1 and len(_lines(text, 'impact: delete ')) == 1, text
    line, detail = deletes[0]
    assert line.startswith('impact: delete Employee: backend/src/services/hard-delete.service.ts:removeEmployeeRow deletes Employee; '
                           'NoAction child tables '), line
    assert detail[:3] == [
        'delete at backend/src/services/hard-delete.service.ts:9  backend/src/services/hard-delete.service.ts:10',
        'UserRole.deleteMany in hardDeleteEmployee (backend/src/services/hard-delete.service.ts:4)',
        'AuditEvent.updateMany in hardDeleteEmployee (backend/src/services/hard-delete.service.ts:5)',
    ], detail
    assert 'EmployeeTransfer (employeeId, NoAction)' in detail, detail
    listed = line.partition('NoAction child tables ')[2].partition(' are not ')[0]
    # deleted (UserRole), counted inside OR (AuthorityAssignment), nulled (AuditEvent), Cascade (EmployeeLog) and a
    # table no code creates or updates rows in (EmployeeBadge) are not listed; the optional self relation
    # Employee.supervisor is (round 21, P12): one employee row is deleted and the copied create writes supervisorId.
    assert listed == 'Employee, EmployeeNote, EmployeeTransfer (3 foreign keys: decidedById, employeeId, requestedById), Notification', listed
    assert 'delete:backend/src/services/hard-delete.service.ts:removeEmployeeRow:Employee' in _names(tmp_path), _names(tmp_path)


def test_an_optional_relation_over_a_required_key_restricts_the_delete(tmp_path):
    # Round 23 review: Prisma gives `unit Unit?` over `unitId String` ON DELETE RESTRICT (6.19 `migrate diff`);
    # only a relation whose key fields are all optional defaults to SetNull.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Unit {
              id    String @id
              rooms Room[]
              desks Desk[]
            }

            model Room {
              id     String @id
              unitId String
              unit   Unit?  @relation(fields: [unitId], references: [id])
            }

            model Desk {
              id     String  @id
              unitId String?
              unit   Unit?   @relation(fields: [unitId], references: [id])
            }
        ''',
        'src/build.ts': '''
            export async function furnish(prisma: any, unitId: string) {
              await prisma.room.create({ data: { id: 'r', unitId } });
              await prisma.desk.create({ data: { id: 'd', unitId } });
            }
        ''',
    })
    _write(tmp_path, {'src/remove.ts': '''
        export async function removeUnit(prisma: any, id: string) {
          await prisma.unit.delete({ where: { id } });
        }
    '''})
    code, text = _static(tmp_path)
    headline = _cli_fixture.block(text)[0]
    assert ': 0 red, 2 impact;' in headline, headline
    assert code == 0 and _lines(text, 'impact: delete ') == [
        'impact: delete Unit: remove.ts:removeUnit deletes Unit; Restrict child tables Room are not deleted, cleared or counted in the same '
        'operation +1 more: python -m flowguard show --last'], text
    assert [line for line, _ in _last(tmp_path, 'impact: delete ')] == [
        'impact: delete Unit: src/remove.ts:removeUnit deletes Unit; Restrict child tables Room are not deleted, cleared or '
        'counted in the same operation -> fix it, or say why in your report'], text
    assert _detail(tmp_path, 'impact: delete Unit: ') == [
        'delete at src/remove.ts:2', 'none in the operation: callers 3 up / 3 down', 'Room (unitId, Restrict)']


def test_a_one_row_delete_of_a_tree_the_code_builds_names_its_children(tmp_path):
    # Planning Tool 0.6.28 `demand.service.ts remove` (round 21, P12): a demand with forwarded child demands
    # (`parentDemandId`, NoAction) was deleted by id; optional self relations were skipped wholesale.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Demand {
              id       String   @id
              parentId String?
              parent   Demand?  @relation("DemandTree", fields: [parentId], references: [id], onDelete: NoAction)
              children Demand[] @relation("DemandTree")
            }

            model Folder {
              id       String   @id
              parentId String?
              parent   Folder?  @relation("FolderTree", fields: [parentId], references: [id], onDelete: NoAction)
              children Folder[] @relation("FolderTree")
            }

            model Tag {
              id       String  @id
              parentId String?
              parent   Tag?    @relation("TagTree", fields: [parentId], references: [id], onDelete: NoAction)
              children Tag[]   @relation("TagTree")
            }
        ''',
        'src/build.ts': '''
            export async function forward(prisma: any, id: string) {
              await prisma.demand.create({ data: { id: id + '-f', parentId: id } });
              await prisma.folder.create({ data: { id: id + '-f', parentId: id } });
              await prisma.tag.create({ data: { id: id + '-t', parentId: null } });
            }
        ''',
    })
    _write(tmp_path, {'src/remove.ts': '''
        export async function removeDemand(prisma: any, id: string) {
          await prisma.demand.delete({ where: { id } });
        }
        export async function removeFolders(prisma: any, ids: string[]) {
          for (const id of ids) {
            await prisma.folder.delete({ where: { id } });
          }
          await prisma.folder.deleteMany({ where: { id: { in: ids } } });
        }
        export async function removeTag(prisma: any, id: string) {
          await prisma.tag.delete({ where: { id } });
        }
    '''})
    code, text = _static(tmp_path)
    assert code == 0, text
    # Folder rows go in a loop (hierarchy order) or all at once; no code links Tag rows into a tree.
    assert _lines(text, 'impact: delete ') == [
        'impact: delete Demand: remove.ts:removeDemand deletes Demand; NoAction child tables Demand are not deleted, cleared or counted in the '
        'same operation -> fix it, or say why in your report'], text
    assert _detail(tmp_path, 'impact: delete Demand: ') == [
        'delete at src/remove.ts:2', 'none in the operation: callers 3 up / 3 down', 'Demand (parentId, NoAction)']


def test_a_tree_whose_parent_key_can_be_null_is_left_to_a_delete_of_many_rows_also_over_a_required_tenant_key(tmp_path):
    # r24 review (ondelete-3): a tree keyed by (tenantId, parentId), tenantId required, restricts by Prisma's
    # default; the tree exemption read that flag too, so `deleteMany` of a whole tenant's tree got a lead.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Node {
              id       String  @id
              tenantId String
              parentId String?
              parent   Node?   @relation("tree", fields: [tenantId, parentId], references: [tenantId, id])
              children Node[]  @relation("tree")
              @@unique([tenantId, id])
            }
        ''',
        'src/build.ts': '''
            export async function add(prisma: any, tenantId: string, id: string, parentId: string) {
              await prisma.node.create({ data: { id, tenantId, parentId } });
            }
        ''',
    })
    _write(tmp_path, {'src/clear.ts': '''
        export async function clearTenant(prisma: any, tenantId: string) {
          await prisma.node.deleteMany({ where: { tenantId } });
        }
        export async function removeNode(prisma: any, id: string) {
          await prisma.node.delete({ where: { id } });
        }
    '''})
    code, text = _static(tmp_path)
    # the one-row delete of a tree the code builds still names its children
    assert code == 0 and _last(tmp_path, 'impact: delete ') == [
        ('impact: delete Node: src/clear.ts:removeNode deletes Node; Restrict child tables Node (2 foreign keys: tenantId, parentId) are not '
         'deleted, cleared or counted in the same operation -> fix it, or say why in your report',
         ['delete at src/clear.ts:5', 'none in the operation: callers 3 up / 3 down', 'Node (tenantId, parentId, Restrict)'])], text
    assert len(_lines(text, 'impact: delete ')) == 1, text


def test_a_table_the_code_reads_or_deletes_but_never_fills_is_a_structure_problem(tmp_path):
    # Planning Tool 0.6.28 (round 21, P18): local DeputyAssignment is read and deleted, no code makes its rows.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Deputy {
              id String @id
              @@map("deputies")
            }

            model Request {
              id     String @id
              status String
            }

            model Level {
              id   String @id
              name String
              @@map("levels")
            }

            model Note {
              id String @id
            }
        ''',
        'prisma/migrations/001/migration.sql': '''
            CREATE TABLE levels (id TEXT, name TEXT);
            INSERT INTO levels (id, name) VALUES ('1', 'low');
        ''',
        'docs/history/old.sql': "INSERT INTO deputies (id) VALUES ('d1');\n",
        'src/deputies.ts': '''
            export async function deputiesOf(prisma: any, id: string) {
              return prisma.deputy.findMany({ where: { id } });
            }
            export async function purge(prisma: any) {
              await prisma.deputy.deleteMany({ where: { id: 'old' } });
              await prisma.request.updateMany({ data: { status: 'CLOSED' } });
              return prisma.request.count({ where: { status: 'OPEN' } });
            }
            export async function notes(prisma: any) {
              await prisma.note.create({ data: { id: 'n' } });
              await prisma.level.findMany({ where: { name: 'low' } });
              return prisma.note.findMany({ where: { id: 'n' } });
            }
        ''',
        'tests/deputies.test.ts': '''
            await prisma.deputy.create({ data: { id: 'd1' } });
            await prisma.request.create({ data: { id: 'r1', status: 'OPEN' } });
        ''',
    })
    code, text = _static_details(tmp_path)
    # Level rows come from a migration's INSERT, Note rows from code; a test fixture and an archived SQL file
    # under docs/ make no rows the application has.
    before = 'before: uncreated {} at deputies.ts:{} was broken at task start'
    all_step = ('find where these rows come from (seeds, migrations, another system) and say so in your report; '
                'python -m flowguard known add uncreated:{} --act leave --why TEXT records a creator outside the repository')
    assert code == 0 and _block(text, everything=True) == [
        f'{before.format(model, function)} -> {all_step.format(model)}'
        for model, function in (('Deputy', 'deputiesOf'), ('Deputy', 'purge'), ('Request', 'purge'))], text
    assert set(_names(tmp_path)) == {'uncreated:Deputy', 'uncreated:Request', 'standing backlog'}, _names(tmp_path)
    assert not _last(tmp_path, 'before: standing backlog:')   # --all already named both issues
    source = tmp_path / 'src/deputies.ts'
    source.write_text(source.read_text().replace('where: { id } }', 'where: { id }, take: 5 }'))
    code, text = _static(tmp_path)
    # the change touches deputiesOf, which reads Deputy: the problem was there before
    assert code == 0 and _block(text) == [
        'before: standing backlog: 2 open structure issues (row creation Deputy, row creation Request) '
        '-> not blocking; flowguard check --static --all +1 more: python -m flowguard show --last',
    ], text
    assert [line for line, _ in _last(tmp_path, 'before: ')] == [
        'before: uncreated Deputy at src/deputies.ts:deputiesOf was broken at task start '
        '-> there at task start; yours to change if your task is about it',
        'before: standing backlog: 1 open structure issue (row creation Request) '
        '-> not blocking; flowguard check --static --all',
    ], text


def test_a_prisma_view_the_code_reads_is_not_a_table_without_rows(tmp_path):
    # Round 21 verification of P18: a Prisma `view` is read by design; no code makes its rows.
    _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model User {
              id   String @id
              name String
            }

            view UserSummary {
              id    String @unique
              total Int
            }

            model Audit {
              id String @id
            }
        ''',
        'src/users.ts': '''
            export async function add(prisma: any) {
              await prisma.user.create({ data: { id: 'u', name: 'n' } });
              await prisma.audit.findMany({ where: { id: 'a' } });
              return prisma.userSummary.findMany({ where: { id: 'u' } });
            }
        ''',
    })
    code, text = _static_details(tmp_path)
    assert code == 0 and _block(text, everything=True) == [
        'before: uncreated Audit at users.ts:add was broken at task start -> '
        'find where these rows come from (seeds, migrations, another system) and say so in your report; '
        'python -m flowguard known add uncreated:Audit --act leave --why TEXT records a creator outside the repository'], text


# ---- fixed example 17: columns one description lacks -------------------------------------------------

def test_relation_differences_name_default_rules_providers_and_keys(tmp_path):
    schema = '''
        datasource db {
          provider = "%s"
          url = env("DATABASE_URL")
        }
        model Unit {
          id String @id
          rooms Room[]
        }
        model Room {
          id String @id
          unitId String?
          unit Unit? @relation(fields: [unitId], references: [id], onDelete: Cascade)
        }
    '''
    _commit(tmp_path, {'prisma/schema.prisma': schema % 'sqlserver', 'prisma/schema.sqlite.prisma': schema % 'sqlite'})
    _write(tmp_path, {'prisma/schema.sqlite.prisma': (schema % 'sqlite').replace(', onDelete: Cascade', '')})
    code, text = _static(tmp_path)
    assert code == 0 and 'Room.unit (Cascade / SetNull (default))' in text, text
    detail = _detail(tmp_path, 'impact: onDelete ')
    assert any('sqlite' in line and 'room(unitid)->unit' in line and 'SetNull (default)' in line for line in detail), detail
    assert any('sqlserver' in line and 'room(unitid)->unit' in line and 'Cascade' in line for line in detail), detail


def test_delete_rules_that_differ_between_two_schemas_are_one_structure_problem_and_a_lead_when_added(tmp_path):
    schema = """
        datasource db {
          provider = "%s"
          url      = env("DATABASE_URL")
        }

        model Unit {
          id    String @id
          rooms Room[]
        }

        model Room {
          id     String @id
          unitId String
          unit   Unit   @relation(fields: [unitId], references: [id], onDelete: %s)
        }
    """
    _commit(tmp_path, {'prisma/schema.prisma': schema % ('sqlserver', 'NoAction'),
                       'prisma/schema.sqlite.prisma': schema % ('sqlite', 'NoAction')})
    code, text = _static(tmp_path, '--all')
    assert code == 0 and _block(text, everything=True) == [], text
    _write(tmp_path, {'prisma/schema.sqlite.prisma': schema % ('sqlite', 'Cascade')})
    code, text = _static(tmp_path)
    impact = ('impact: onDelete schema.sqlite.prisma against prisma/schema.prisma: schema.sqlite.prisma differs on 1 relation from '
              'prisma/schema.prisma, 1 added in this change: Room.unit (NoAction/Restrict / Cascade)'
              ' -> ' + _ondelete_step('prisma/schema.prisma', 'prisma/schema.sqlite.prisma'))
    compact, = _block(text)
    assert code == 0 and compact.startswith('impact: onDelete schema.sqlite.prisma against prisma/schema.prisma'), text
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    assert 'Room.unit (NoAction/Restrict / Cascade)' in compact and compact.endswith(
        '... more: python -m flowguard show --last'), compact
    shown, = _last(tmp_path, 'impact: onDelete ')
    assert shown[0] == impact.replace('schema.sqlite.prisma against', 'prisma/schema.sqlite.prisma against', 1).replace(
        ': schema.sqlite.prisma differs', ': prisma/schema.sqlite.prisma differs', 1), shown
    assert _detail(tmp_path, 'impact: onDelete ') == [
        'parentheses show the rule of prisma/schema.prisma first, then that of prisma/schema.sqlite.prisma',
        'prisma/schema.prisma (sqlserver): Room.unit room(unitid)->unit: NoAction/Restrict',
        'prisma/schema.sqlite.prisma (sqlite): Room.unit room(unitid)->unit: Cascade',
    ]
    assert _names(tmp_path) == ['ondelete:prisma/schema.prisma~prisma/schema.sqlite.prisma'], _names(tmp_path)
    code, text = _static(tmp_path, '--all')
    assert code == 0 and _block(text, everything=True) == [impact], text


ROOMS = '''
    datasource db {
      provider = "%s"
      url      = env("DATABASE_URL")
    }

    model Unit {
      id    String @id
      %s
    }
'''
ROOM = '''
    model %s {
      id     String @id
      unitId String
      unit   Unit   @relation(fields: [unitId], references: [id], onDelete: %s)
    }
'''


def _ondelete_step(one, other):
    return ('the schemas give these relations different deletion rules; whether they must differ is the owner\'s decision '
            '(SQL Server can disallow multiple cascade paths); python -m flowguard known add '
            f'ondelete:{"~".join(sorted((one, other)))} --act leave --why TEXT records that')


def _rooms(provider, rules, extra=''):
    """A schema whose Unit has one child model per (name, onDelete) of `rules`."""
    back = '\n      '.join(f'{name.lower()}s {name}[]' for name, _ in rules)
    return textwrap.dedent(ROOMS % (provider, back)) + ''.join(textwrap.dedent(ROOM % item) for item in rules) + extra


def test_the_ondelete_lead_names_the_relations_the_change_added_and_the_listing_names_all(tmp_path):
    # Round 23 review: the lead printed the first six relations by name, not the one the change added, and
    # --all cut the pair to six with no way to see the rest.
    old = [(name, 'NoAction') for name in ('Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot', 'Golf')]
    _commit(tmp_path, {'prisma/schema.prisma': _rooms('sqlserver', [*old, ('Zulu', 'NoAction')]),
                       'prisma/schema.sqlite.prisma': _rooms('sqlite', [(name, 'Cascade') for name, _ in old] + [('Zulu', 'NoAction')])})
    _write(tmp_path, {'prisma/schema.sqlite.prisma': _rooms('sqlite', [(name, 'Cascade') for name, _ in old] + [('Zulu', 'SetNull')])})
    code, text = _static(tmp_path)
    impact = ('impact: onDelete schema.sqlite.prisma against prisma/schema.prisma: schema.sqlite.prisma differs on 8 relations from '
              'prisma/schema.prisma, 1 added in this change: Zulu.unit (NoAction/Restrict / SetNull)'
              ' -> ' + _ondelete_step('prisma/schema.prisma', 'prisma/schema.sqlite.prisma'))
    compact, = _block(text)
    assert code == 0 and compact.startswith('impact: onDelete schema.sqlite.prisma against prisma/schema.prisma'), text
    # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
    assert 'Zulu.unit (NoAction/Restrict / SetNull)' in compact and compact.endswith(
        '... more: python -m flowguard show --last'), compact
    shown, = _last(tmp_path, 'impact: onDelete ')
    assert shown[0] == impact.replace('schema.sqlite.prisma against', 'prisma/schema.sqlite.prisma against', 1).replace(
        ': schema.sqlite.prisma differs', ': prisma/schema.sqlite.prisma differs', 1), shown
    # --all lists the same finding: the change added it, so it is impact, not before
    code, text = _static(tmp_path, '--all')
    assert code == 0 and _block(text, everything=True) == [impact], text


def test_an_ondelete_pair_keeps_its_name_and_its_known_entry_when_the_other_schema_becomes_the_larger(tmp_path):
    # Round 23 review: the pair is read against the larger of two schemas in use; tables added to the smaller
    # one turned the pair round, renamed the problem and voided the owner's decision (5.0: its known.toml entry).
    a = _rooms('sqlserver', [('Room', 'NoAction')], 'model Hall {\n  id String @id\n}\n')
    b = _rooms('sqlserver', [('Room', 'Cascade')])
    _commit(tmp_path, {'prisma/a.prisma': a, 'prisma/b.prisma': b})
    code, text = _static_details(tmp_path)
    step = _ondelete_step('prisma/a.prisma', 'prisma/b.prisma')
    assert ('before: onDelete b.prisma against prisma/a.prisma at b.prisma was broken at task start -> ' + step
            in _block(text, everything=True)), text
    assert 'ondelete:prisma/a.prisma~prisma/b.prisma' in _names(tmp_path), _names(tmp_path)
    _write(tmp_path, {'prisma/b.prisma': b + 'model Shed {\n  id String @id\n}\n\nmodel Barn {\n  id String @id\n}\n'})
    turned = 'before: onDelete a.prisma against prisma/b.prisma at a.prisma was broken at task start'
    code, text = _static_details(tmp_path)
    assert turned + ' -> ' + step in _block(text, everything=True), text
    assert 'ondelete:prisma/a.prisma~prisma/b.prisma' in _names(tmp_path), _names(tmp_path)
    code, text = _static(tmp_path)
    # the change added no difference: the pair is before, as the change touches one of its schemas
    [impact, before] = _block(text)
    assert code == 0 and impact.startswith('impact: columns '), text
    assert before.startswith('before: standing backlog: 1 open structure issue (onDelete a.prisma)'), text
    assert 'not blocking; flowguard check --static --all' in before, text
    assert [line for line, _ in _last(tmp_path, 'impact: ')] == [
        'impact: columns prisma/a.prisma against prisma/b.prisma: prisma/a.prisma lacks missing table Barn; missing table Shed '
        '-> fix it, or say why in your report',
    ]
    code, text = _flowguard(tmp_path, 'known', 'add', 'ondelete:prisma/a.prisma~prisma/b.prisma', '--act', 'ignore', '--why',
                            'the second schema cascades on purpose, the owner keeps both', '--site', 'prisma/b.prisma:Room.unitId')
    assert code == 0, text
    code, text = _static_details(tmp_path)
    assert code == 0 and not [line for line in _block(text, everything=True) if 'onDelete ' in line], text


def test_a_change_to_either_schema_of_an_open_ondelete_pair_gets_the_touched_lead(tmp_path):
    _commit(tmp_path, {'prisma/schema.prisma': _rooms('sqlserver', [('Room', 'NoAction')]),
                       'prisma/schema.sqlite.prisma': _rooms('sqlite', [('Room', 'Cascade')])})
    for file in ('prisma/schema.sqlite.prisma', 'prisma/schema.prisma'):
        path = tmp_path / file
        saved = path.read_text(encoding='utf-8')
        path.write_text(saved + '// reviewed\n', encoding='utf-8')
        code, text = _static(tmp_path)
        [before] = _block(text)
        assert code == 0 and before.startswith(
            'before: standing backlog: 1 open structure issue (onDelete schema.sqlite.prisma)'), (file, text)
        assert _detail(tmp_path, 'before: onDelete ') == [
            'parentheses show the rule of prisma/schema.prisma first, then that of prisma/schema.sqlite.prisma',
            'prisma/schema.prisma (sqlserver): Room.unit room(unitid)->unit: NoAction/Restrict',
            'prisma/schema.sqlite.prisma (sqlite): Room.unit room(unitid)->unit: Cascade',
            'differs on 1 relation from prisma/schema.prisma: Room.unit (NoAction/Restrict / Cascade)',
        ]
        path.write_text(saved, encoding='utf-8')


def _mapped(schema, how):
    return schema.replace('unitId String\n', 'unitId String @map("unit_id")\n') if how == '@map' else \
        schema.replace('onDelete: NoAction)\n}\n', 'onDelete: NoAction)\n  @@map("rooms")\n}\n').replace(
            'onDelete: Cascade)\n}\n', 'onDelete: Cascade)\n  @@map("rooms")\n}\n')


@pytest.mark.parametrize('how', ['@map', '@@map'])
def test_a_mapping_added_to_both_schemas_adds_no_ondelete_difference(tmp_path, how):
    # Round 23 check: renaming the key column or the table in both schemas left the difference as it was, yet the
    # lead called Room.unit newly added; the change only touches the open problem.
    old, template = _rooms('sqlserver', [('Room', 'NoAction')]), _rooms('sqlite', [('Room', 'Cascade')])
    _commit(tmp_path, {'prisma/schema.prisma': old, 'prisma/schema.sqlite.prisma': template})
    _write(tmp_path, {'prisma/schema.prisma': _mapped(old, how), 'prisma/schema.sqlite.prisma': _mapped(template, how)})
    assert _mapped(old, how) != old and _mapped(template, how) != template
    code, text = _static(tmp_path)
    [before] = _block(text)
    assert code == 0 and before.startswith(
        'before: standing backlog: 1 open structure issue (onDelete schema.sqlite.prisma)'), text
    assert any(line.startswith('before: onDelete ') for line, _ in _last(tmp_path, 'before: onDelete ')), text



def test_a_schema_that_drops_a_relation_but_keeps_its_key_column_has_no_foreign_key(tmp_path):
    # Round 23 check: the side without the foreign key was shown by no test; its table, key column and parent
    # stay, so deleting a Unit there leaves the rooms pointing nowhere.
    _commit(tmp_path, {'prisma/schema.prisma': _rooms('sqlserver', [('Room', 'NoAction')]),
                       'prisma/schema.sqlite.prisma': _rooms('sqlite', [('Room', 'NoAction')])})
    template = _rooms('sqlite', [('Room', 'NoAction')]).replace(
        '  unit   Unit   @relation(fields: [unitId], references: [id], onDelete: NoAction)\n', '').replace('rooms Room[]', '')
    _write(tmp_path, {'prisma/schema.sqlite.prisma': template})
    code, text = _static(tmp_path)
    impact = ('impact: onDelete prisma/schema.sqlite.prisma against prisma/schema.prisma: prisma/schema.sqlite.prisma differs on 1 relation '
              'from prisma/schema.prisma, 1 added in this change: Room.unit (NoAction/Restrict / no foreign key)'
              ' -> ' + _ondelete_step('prisma/schema.prisma', 'prisma/schema.sqlite.prisma'))
    assert code == 0 and [line for line, _ in _last(tmp_path, 'impact: ')] == [impact] and len(_block(text)) == 1, text
    code, text = _static(tmp_path, '--all')
    # the table and its key column are there: no columns finding
    assert code == 0 and [line for line, _ in _last(tmp_path, '')[1:] if line.startswith(('before: ', 'impact: '))] == [impact], text


UNITS = '''
    datasource db {
      provider = "%s"
      url      = env("DATABASE_URL")
    }

    model Unit {
      id   String @id
      name String%s
    }
'''
LABELS = "export const %s = { BU: 'Business Unit', TEAM: 'Team', AREA: '%s' };\n"
# kind: (baseline, the change that adds the problem, the problem's name)
ADDED = {
    'deletes': ({'prisma/schema.prisma': _rooms('sqlserver', [('Room', 'NoAction')]),
                 'src/rooms.ts': "export async function addRoom(prisma: any, unitId: string) {\n"
                                 "  await prisma.room.create({ data: { id: 'r', unitId } });\n}\n"},
                {'src/remove.ts': "export async function removeUnit(prisma: any, id: string) {\n"
                                  "  await prisma.unit.delete({ where: { id } });\n}\n"},
                'delete:src/remove.ts:removeUnit:Unit'),
    'columns': ({'prisma/schema.prisma': UNITS % ('sqlserver', ''), 'prisma/schema.sqlite.prisma': UNITS % ('sqlite', '')},
                {'prisma/schema.prisma': UNITS % ('sqlserver', '\n      code String')},
                'columns:prisma/schema.sqlite.prisma~prisma/schema.prisma'),
    'ondelete': ({'prisma/schema.prisma': _rooms('sqlserver', [('Room', 'NoAction')]),
                  'prisma/schema.sqlite.prisma': _rooms('sqlite', [('Room', 'NoAction')])},
                 {'prisma/schema.sqlite.prisma': _rooms('sqlite', [('Room', 'Cascade')])},
                 'ondelete:prisma/schema.prisma~prisma/schema.sqlite.prisma'),
    'labels': ({'src/a.ts': LABELS % ('TYPE_LABELS', 'Area'), 'src/b.ts': LABELS % ('KIND_LABELS', 'Area')},
               {'src/b.ts': LABELS % ('KIND_LABELS', 'Areas')},
               'labels:src/a.ts:TYPE_LABELS'),
}


# kind: the --site options known add needs where the finding's places are files, not path:symbol
SITES = {'deletes': (), 'columns': ('--site', 'prisma/schema.prisma:Unit.code'),
         'ondelete': ('--site', 'prisma/schema.sqlite.prisma:Room.unitId'), 'labels': ()}


@pytest.mark.parametrize('kind', sorted(ADDED))
def test_a_structure_problem_the_owner_decided_gets_no_line_when_a_change_adds_it(tmp_path, kind):
    # Round 23 review: a decision in [structure] closed the problem in --all, but a change that added to it
    # still got the lead with a ledger entry to copy, which would have duplicated the decided table. 4.3: the change's
    # impact line, and none once decided (counted as an ignore entry is). 5.0: the decision is a known.toml entry with
    # act = "ignore", written by known add from the last run's line.
    before, change, name = ADDED[kind]
    _commit(tmp_path, before)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    _write(tmp_path, change)
    def leads():
        from flowguard.intent import owners, signals
        cfg = _config(tmp_path)
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            found = owners.static_findings(cfg, graph, anchors.collect(graph), base)
        lines, ignored = signals.collect([], found)
        return [line.kind for line in lines if line.name == name] or ignored * ['ignored']
    assert leads() == ['impact'], kind
    code, text = _static(tmp_path)
    assert code == 0 and name in _names(tmp_path), (kind, text)
    code, text = _flowguard(tmp_path, 'known', 'add', name, '--act', 'ignore', '--why',
                            'the owner keeps this difference on purpose and reviews it every release', *SITES[kind])
    assert code == 0, (kind, text)
    assert leads() == ['ignored'], kind


def test_fixed_17_missing_columns_between_prisma_and_init_sql_are_listed_one_by_one(tmp_path):
    _planning(tmp_path)
    init = tmp_path / 'backend/prisma/central/init-azure-sql.sql'
    saved = init.read_bytes()
    init.unlink()
    _commit(tmp_path)
    init.write_bytes(saved)
    code, text = _static(tmp_path)
    assert code == 0 and len(_lines(text, 'impact: columns init-azure-sql.sql against backend/prisma/central/schema.prisma: ')) == 1, text
    line, = [line for line, _ in _last(tmp_path, 'impact: columns ') if 'central/schema.prisma' in line]
    assert line == ('impact: columns backend/prisma/central/init-azure-sql.sql against backend/prisma/central/schema.prisma: '
                    'backend/prisma/central/init-azure-sql.sql lacks central_employees (backend/prisma/central/init-azure-sql.sql:64) missing '
                    + ', '.join(('central_sync_attempted_at', 'central_sync_error', 'central_sync_state', 'external_type',
                                 'personnel_lifecycle_state', 'personnel_source', 'storage_scope'))
                    + '; missing table central_lending_assignments -> fix it, or say why in your report'), line
    # --all: the change added it, so it is the same impact line
    code, text = _static(tmp_path, '--all')
    assert code == 0 and [line for line, _ in _last(tmp_path, 'impact: columns ') if 'central/schema.prisma' in line] == [line], text


# ---- fixed example 16: label drift, also in the generated vitest test --------------------------------

def _node():
    node = shutil.which('node')
    assert node, 'node is required to run the generated npm test file (GitHub runners and this machine have it)'
    return node


def _run_generated(root, target, env=None):
    stub = root / 'node_modules/vitest'
    stub.mkdir(parents=True, exist_ok=True)
    (stub / 'package.json').write_text('{"name": "vitest", "type": "module", "exports": "./index.js"}\n')
    (stub / 'index.js').write_text(STUB_VITEST)
    runner = root.parent / (root.name + '-run.mjs')
    runner.write_text(RUN_STUB)
    environment = dict(os.environ, PYTHONPATH=SOURCE + os.pathsep + os.environ.get('PYTHONPATH', ''), **(env or {}))
    return subprocess.run([_node(), str(runner), str(target)], cwd=root, capture_output=True, encoding='utf-8', timeout=240,
                          env=environment)


def test_fixed_16_the_declarations_that_differ_are_the_line_of_check_static_and_of_the_generated_vitest_test(tmp_path):
    # The block, which the generated test prints (or, inside a vitest run with FlowGuard's plugin, writes to
    # static.json for the plugin's block), has the declarations that differ. The label spelled another way in the
    # same files was a lead of show --last until 5.0 removed the label-spelling leads: show --last has no such section.
    root = _planning(tmp_path / 'pt')
    frontend = root / 'frontend/src/utils/organization-navigation.ts'
    saved = frontend.read_bytes()
    frontend.unlink()
    _commit(root, {'package.json': '{"name": "pt", "private": true, "scripts": {"test": "vitest run"}, '
                                   '"devDependencies": {"vitest": "2.1.9"}}\n'})
    frontend.write_bytes(saved)
    code, text = _static(root)
    differ, standing = _block(text)
    assert code == 0 and differ.startswith('impact: declarations OrganizationNavigationLabel: '), text
    assert standing == ('before: standing backlog: 11 open structure issues (missing columns init-azure-sql.sql, '
                        'missing columns migrations, write Employee.organizationalUnitId) -> not blocking; '
                        'flowguard check --static --all'), text
    shown = _cli_fixture.last(root).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: check --static at ') and shown[1] == _cli_fixture.block(text)[0], shown
    assert 'deprecated leads (5.0):' not in shown and not any('label spellings differ' in line for line in shown), shown
    code, text = _flowguard(root, 'init')
    assert code == 0 and 'Generated flowguard.static.test.mjs (vitest)' in text, text
    generated = root / 'flowguard.static.test.mjs'
    assert "import { test } from 'vitest';" in generated.read_text(encoding='utf-8')
    run = _run_generated(root, generated)
    output = _text(run.stdout + run.stderr)
    assert run.returncode == 0 and 'PASS FlowGuard check --static' in output, output
    assert _block(output.partition('PASS FlowGuard check --static')[0]) == [differ, standing], output
    _write(root, {'backend/src/services/notice.service.ts': '''
        export async function notice(prisma: any) {
          await prisma.auditEvent.create({ data: { severity: 'WARN' } });
        }
    '''})
    _planning(root, 'planning_tool_static')
    run = _run_generated(root, generated)
    output = _text(run.stdout + run.stderr)
    # the planning_tool_static files are new in this change as well: their own 'WARN' is red too
    assert run.returncode == 1 and 'FAIL FlowGuard check --static: FlowGuard: 2 red, see the FlowGuard block at the end' in output, output
    assert _lines(output, 'before: standing backlog:') == [standing], output
    assert not run.stderr, run
    details = [
        "values AuditEvent.severity: backend/src/services/authority/authority-integrity-repair.service.ts:repairOrganizationAuthority writes "
        "'WARN' outside 'INFO'|'WARNING'|'ERROR'|'CRITICAL'",
        "values AuditEvent.severity: backend/src/services/notice.service.ts:notice writes 'WARN' outside 'INFO'|'WARNING'|'ERROR'|'CRITICAL'",
    ]
    full_reds = [f'red: {detail} -> use a declared value' for detail in details]
    assert [line for line, _ in _last(root, 'red: ')] == full_reds, output
    daily = [line.replace('backend/src/services/authority/', '').replace('backend/src/services/', '') for line in full_reds]
    assert _lines(output, 'red: ') == daily, output
    # An observed run prints the red details immediately and keeps them in static.json for the final block.
    observations = tmp_path / 'obs'
    run = _run_generated(root, generated, env=dict(FLOWGUARD_VITEST_OBS=str(observations)))
    assert run.returncode == 1 and run.stdout.splitlines() == [
        'FAIL FlowGuard check --static: FlowGuard: 2 red, see the FlowGuard block at the end'], run
    assert run.stderr.splitlines() == [
        'FlowGuard map checks finished (the run continues; the block at the end is the result):',
        *(f'red: {detail} -> use a declared value' for detail in details),
    ], run
    # one shape: what show --last keeps of the run (`signals.last_run`), with the parts of its first line
    from flowguard.intent import signals
    from flowguard.intent.vitest import static_lines
    saved = json.loads((observations / 'static.json').read_text(encoding='utf-8'))
    assert sorted(saved) == ['baseline', 'baseline_kind', 'compared', 'ignored', 'lines', 'pytest', 'run', 'scope', 'seconds',
                             'stamp', 'timing', 'title', 'title_parts', 'version'], saved
    assert [line['text'] for line in saved['lines'] if line['kind'] == 'red'] == details
    head = _git(root, 'rev-parse', 'HEAD').strip()
    assert saved['title_parts'] == dict(baseline=head, kind='task', ahead=0, option='--base'), saved
    assert (saved['run'], saved['baseline'], saved['baseline_kind']) == ('check --static', head, 'task'), saved
    assert saved['title'] == signals.title(static_lines(observations)['lines'], **saved['title_parts'], seconds=saved['seconds']), saved
    assert saved['seconds'] > 0 and saved['ignored'] == 0
    # the vitest report reads it as it is (`vitest.static_lines`) and keeps it in its package's slot; show --last keeps
    # the run before (the npm test above), never this one as a finished check --static (5.0.1 did: PTW-V2-2, a vitest
    # run killed before its report left these lines as its last run)
    assert [line.kind for line in static_lines(observations)['lines']].count('red') == 2
    assert [line.name for line in static_lines(observations)['lines']].count('standing backlog') == 1
    kept = cache.read_last(_config(root), cache.STATIC)
    assert kept['run'] == 'check --static' and kept['stamp'] < saved['stamp'], (kept, saved)
    shown = _cli_fixture.last(root).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: check --static at ') and shown[1] == kept['title'], shown
    run = _run_generated(root, generated, env=dict(FLOWGUARD_PYTHON=str(tmp_path / 'no-such-python')))
    output = _text(run.stdout + run.stderr)
    assert run.returncode == 1 and 'no Python that can import flowguard was found' in output, output
    assert 'set FLOWGUARD_PYTHON' in output and 'no-such-python' in output, output
    # R85: on a machine where FlowGuard is not installed (no FLOWGUARD_PYTHON, no recorded interpreter, none on PATH
    # that imports it) the project's tests run as without FlowGuard: the check is skipped and says why.
    (root / '.flowguard/cache/python').unlink(missing_ok=True)
    bare = tmp_path / 'bare-bin'
    bare.mkdir()
    (bare / 'python3').write_text('#!/bin/sh\necho "ModuleNotFoundError: No module named flowguard" >&2\nexit 1\n')
    (bare / 'python3').chmod(0o755)
    environment = {key: value for key, value in os.environ.items() if key != 'FLOWGUARD_PYTHON'}
    run = subprocess.run([_node(), str(root.parent / (root.name + '-run.mjs')), str(generated)], cwd=root, capture_output=True,
                         encoding='utf-8', timeout=240, env=dict(environment, PATH=str(bare) + os.pathsep + os.path.dirname(_node())))
    assert run.returncode == 0 and run.stdout.splitlines() == [
        'SKIP FlowGuard check --static (FlowGuard is not installed here: its map checks did not run)'], run


def test_check_and_check_static_name_a_file_by_an_end_no_other_file_of_the_repository_has(tmp_path):
    # As in pytest's block (D17): pkg/policy.py never prints as policy.py in a repository that also has a policy.py,
    # though no line of the block names that other file.
    _commit(tmp_path, {'policy.py': 'def late_fee(days: int) -> int:\n    return days\n', 'pkg/__init__.py': '',
                       'pkg/policy.py': 'def late_fee(days: int) -> int:\n    return days * 2\n'})
    _write(tmp_path, {'pkg/policy.py': '# flowguard: same\ndef late_fee(days: int) -> int:\n    return days * 2\n'})
    for command in (('check', '--static'), ('check',)):
        code, text = _flowguard(tmp_path, *command)
        assert code == 1 and _block(text) == [
            'red: comment pkg/policy.py:1: invalid same anchor syntax -> correct this flowguard comment'], (command, text)


@pytest.mark.parametrize('state', ['outside Git', 'unborn branch'])
def test_every_run_names_a_file_by_an_end_no_other_project_file_has_also_where_git_lists_nothing(tmp_path, state):
    """D17 without Git's file list: outside Git the project's files are those the map's own walk finds, so a/orders.py
    beside b/orders.py prints as a/orders.py in pytest, check and check --static, never orders.py, though no line
    names b/orders.py; on a branch before its first commit pytest reads Git's list though it compares nothing."""
    _write(tmp_path, {'a/orders.py': '# flowguard: same ACCEPT ref(dayz: day)\ndef accept(days: int) -> bool:\n    return days <= 3\n',
                      'b/orders.py': 'def other():\n    return 1\n', 'tests/test_ok.py': 'def test_ok():\n    assert True\n'})
    if state == 'unborn branch':
        _git(tmp_path, 'init', '-q', '-b', 'main')
    red = "red: comment a/orders.py:1: anchor parameters ['dayz'] != source ['days'] -> correct this flowguard comment"
    for command, (code, text) in (('pytest', _pytest(tmp_path)), ('check --static', _static(tmp_path)),
                                  ('check', _flowguard(tmp_path, 'check'))):
        assert code == 1 and _block(text) == [red], (command, text)


def test_check_static_says_known_fixed_for_a_ledger_finding_once_a_ledger_judges_every_handler(tmp_path):
    # As a pytest session: a ledger compared with the map in full judges every handler, so a known entry naming a ledger
    # finding that is no longer found may be fixed (`ran`); without a ledger nothing judged it.
    _commit(tmp_path, {'app.py': 'def load(path):\n    return open(path).read()\n', '.flowguard/known.toml': (
        '[known.old-handler]\nsites = ["app.py:load"]\nwhy = "load swallowed a missing file"\nact = "leave"\n'
        'finding = "ledger:app.py:2 load returns a default"\n')})
    code, text = _static(tmp_path)
    assert code == 0 and _block(text) == [], text
    assert _flowguard(tmp_path, 'ledger', 'init')[0] == 0
    fixed = ('known fixed?: known.old-handler: ledger:app.py:2 load returns a default no longer found; '
             'this change touches none of its sites -> whether it still applies is yours to judge; '
             'known.old-handler can then be removed')
    for command in (('check', '--static'), ('check',)):     # check compares the ledger itself where no intent item runs
        code, text = _flowguard(tmp_path, *command)
        # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
        assert code == 0 and _block(text) == [
            fixed.partition(' -> ')[0] + '... more: python -m flowguard show --last'], (command, text)
        assert [line for line, _ in _last(tmp_path, 'known fixed?: ')] == [fixed], (command, text)


def test_check_static_all_names_none_of_the_files_init_writes(tmp_path):
    _commit(tmp_path, {
        'package.json': '{"name": "app", "type": "module", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n',
        # Each word is spelled as one of init's files spells it otherwise: 'python', '--root' and 'win32'.
        'src/flags.ts': "export function known(x: string): boolean {\n  return x === 'Python' || x === '--Root' || x === 'Win32';\n}\n",
    })
    code, text = _flowguard(tmp_path, 'init')
    assert code == 0 and 'Generated flowguard.static.test.mjs (vitest)' in text, text
    generated = (tmp_path / 'flowguard.vitest.mjs').read_text(encoding='utf-8')
    assert all(f"'{spelling}'" in generated for spelling in ('python', '--root', 'win32')), generated   # else the test says nothing
    code, text = _static(tmp_path)
    assert code == 0, text
    code, text = _static(tmp_path, '--all')
    assert 'flowguard.static.test.mjs' not in text and 'flowguard.vitest.mjs' not in text, text


def test_a_run_against_base_names_that_base_in_its_first_line(tmp_path):
    words = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot', 'Golf', 'Hotel', 'India', 'Juliet', 'Kilo', 'Lima']
    _commit(tmp_path, {'src/upper.ts': ''.join(f"export function is{word}(x: string) {{ return x === '{word} Label'; }}\n"
                                               for word in words)})
    _write(tmp_path, {'src/lower.ts': ''.join(f"export function was{word}(x: string) {{ return x === '{word.lower()} label'; }}\n"
                                              for word in words)})
    _commit(tmp_path, message='twelve new spellings')
    code, text = _static(tmp_path, '--base', 'HEAD~1')
    assert code == 0 and re.fullmatch(r'FlowGuard \d+\.\d+ \(since --base HEAD~1\): 0 red; \d+\.\d s', text.splitlines()[0]), text


def test_a_pytest_session_against_flowguard_base_names_that_base(tmp_path):
    words = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot', 'Golf', 'Hotel', 'India', 'Juliet', 'Kilo', 'Lima']
    _commit(tmp_path, {'src/upper.ts': ''.join(f"export function is{word}(x: string) {{ return x === '{word} Label'; }}\n"
                                               for word in words),
                       'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
                       'tests/test_ok.py': 'def test_ok():\n    pass\n'})
    _write(tmp_path, {'src/lower.ts': ''.join(f"export function was{word}(x: string) {{ return x === '{word.lower()} label'; }}\n"
                                              for word in words)})
    _commit(tmp_path, message='twelve new spellings')
    # The session compares with HEAD~1 and says so.
    code, text = _pytest(tmp_path, '--flowguard-base', 'HEAD~1')
    base = _git(tmp_path, 'rev-parse', 'HEAD~1').strip()
    title, *lines = _cli_fixture.block(text)
    assert code == 0 and title.startswith(f'FlowGuard {signals.version()} (since --flowguard-base {base[:7]}): 0 red; ') and lines == [], text


def test_the_overflow_of_show_spells_a_phrase_query_so_cmd_exe_reads_it_too(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nscreen_lines = 3\n',
        'src/unit.ts': ''.join(f'export function employeeUnit{name}(id: string) {{ return id; }}\n'
                               for name in ('Label', 'Code', 'Name', 'Path')),
    })
    code, text = _flowguard(tmp_path, 'show', 'employee unit')
    # single quotes ('employee unit') are no quotes in cmd.exe: the owner's Windows console would split the query
    assert code == 0 and text.splitlines()[-1] == (
        '... 5 more lines, 4 of them only share a word with employee unit: python -m flowguard show "employee unit" '
        '--full lists them all'), text
    code, text = _flowguard(tmp_path, 'show', 'employee unit', '--full')
    lines = text.splitlines()
    assert code == 0 and not any(line.startswith('not on the map:') for line in lines), text
    assert lines[2] == 'word matches: the 4 lines below only share a word with employee unit', text
    assert len(lines[3:]) == 4 and all('employeeUnit' in line for line in lines[3:]), text


def test_init_writes_a_jest_test_for_a_jest_project_and_keeps_a_foreign_file(tmp_path):
    _commit(tmp_path, {'web/package.json': '{"name": "web", "scripts": {"test": "jest"}, "devDependencies": {"jest": "29.7.0"}}\n'})
    code, text = _flowguard(tmp_path, 'init')
    generated = tmp_path / 'web/flowguard.static.test.js'
    assert code == 0 and 'Generated web/flowguard.static.test.js (jest)' in text, text
    body = generated.read_text(encoding='utf-8')
    assert "require('node:child_process')" in body and 'path.resolve(__dirname, "..")' in body and 'vitest' not in body, body
    # the interpreter that ran init is read from the git-ignored cache, never written into the committed file
    assert 'FLOWGUARD_PYTHON' in body and sys.executable not in body and '".flowguard/cache/python"' in body, body
    assert (tmp_path / '.flowguard/cache/python').read_text(encoding='utf-8') == sys.executable
    generated.write_text('test("mine", () => {});\n')
    code, text = _flowguard(tmp_path, 'init')
    assert code == 2 and 'an existing file has this name' in text, text


# ---- the open structure problems: decisions, touched leads and the brief -----------------------------

WRITERS = {
    'shop/__init__.py': '',
    'shop/models.py': '''
        class Job:
            status = 'new'
    ''',
    'shop/close.py': '''
        from shop.models import Job


        def close(job: Job):
            job.status = 'closed'
    ''',
    'shop/hold.py': '''
        from shop.models import Job


        def hold(job: Job):
            job.status = 'held'
    ''',
    'shop/reopen.py': '''
        from shop.models import Job


        def reopen(job: Job):
            job.status = 'open'
    ''',
    'tests/test_shop.py': '''
        from shop.close import close
        from shop.models import Job


        def test_close():
            job = Job()
            close(job)
            assert job.status == 'closed'
    ''',
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
}


def _pytest(root, *options):
    bootstrap = ('import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; '
                 'raise SystemExit(pytest.main(sys.argv[1:]))')
    result = subprocess.run([sys.executable, '-c', bootstrap, SOURCE, '-q', '-p', 'flowguard.intent.plugin', *options], cwd=root,
                            capture_output=True, text=True, timeout=120, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    return result.returncode, _text(result)


def test_check_names_the_unverified_same_copies_not_seen_by_a_test_batch(tmp_path):
    _commit(tmp_path, {
        'first.py': '# flowguard: same FEE\nasync def fee(days: int) -> int:\n    return days + 1\n',
        'second.py': '# flowguard: same FEE\nasync def fee(days: int) -> int:\n    return days + 2\n',
        'tests/test_plain.py': 'def test_plain():\n    assert True\n',
    })
    note = ('not compared: same FEE (first.py:2) (unverified agreements or checks) '
            '-> run the agreement tests or review these copies')
    status, text = _flowguard(tmp_path, 'check')
    assert status == 0 and _block(text) == [], text
    status, text = _flowguard(tmp_path, 'show', '--last')
    assert status == 0 and 'async/variadic execution is not proved pure' in text, text
    assert all(f'at {file}.py:2' in text for file in ('first', 'second')), text
    status, text = _flowguard(tmp_path, 'show', 'FEE')
    assert status == 0 and 'copies not compared in the last run:' in text, text
    assert 'async/variadic execution is not proved pure' in text and 'flowguard:not-compared:' not in text, text

    status, text = _flowguard(tmp_path, 'check', '--all')
    assert status == 0 and _lines(text, 'not compared: ') == [note], text
    first = tmp_path / 'first.py'
    first.write_text(first.read_text(encoding='utf-8') + '\n# Updated documentation.\n', encoding='utf-8')
    status, text = _flowguard(tmp_path, 'check')
    assert status == 0 and note in _block(text), text


def test_a_change_that_touches_an_open_structure_problem_gets_one_lead(tmp_path):
    _commit(tmp_path, WRITERS)
    standing = ('before: standing backlog: 1 open structure issue (write Job.status) '
                '-> not blocking; flowguard check --static --all')
    code, text = _pytest(tmp_path)
    assert code == 0 and _cli_fixture.block(text)[1:] == [standing], text
    code, text = _static(tmp_path)
    assert code == 0 and _block(text) == [standing], text
    hold = tmp_path / 'shop/hold.py'
    hold.write_text(hold.read_text().replace("'held'", "'paused'"))
    # pytest and check --static print the 4.3 block: fields several files write without an agreement get no line of
    # their own (the impact line of a function whose written fields change names them); --all lists each writer. The
    # edited `hold` is no agreement, so pytest names nothing of its calls either.
    code, text = _pytest(tmp_path)
    assert code == 0 and _cli_fixture.block(text)[1:] == [standing], text
    code, text = _static(tmp_path)
    assert code == 0 and _block(text) == [standing], text
    code, text = _static_details(tmp_path)
    held = ('before: Job.status has no writers agreement and 3 files write it (close.py, hold.py, reopen.py); so at task start '
            "-> which functions should write it may be the owner's decision; name it in your report")
    assert code == 0 and _block(text, everything=True) == [held], text
    # R99: a change that adds a writer is told once, at the new writer, by the line of the fields it now writes; the old
    # writers stay quiet.
    _write(tmp_path, {'shop/cancel.py': '''
        from shop.models import Job


        def cancel(job: Job):
            job.status = 'cancelled'
    '''})
    code, text = _static(tmp_path)
    # The mapped Job() constructor types the test's local alias, and test_close reads its status.
    assert code == 0 and _block(text) == [
        'impact: cancel now writes Job.status; 3 other writers (no writers agreement), 1 reader (untyped reads not counted) '
        '-> check them for this change only (python -m flowguard show Job.status)',
        standing,
    ], text
    code, text = _flowguard(tmp_path, 'show', 'Job.status', '--full')
    assert code == 0 and 'reads Job.status tests/test_shop.py:8 test_close (attribute)' in text.splitlines(), text
    # --all names the new writer as a member of the open problem, with who decides (R101) instead of a fix.
    code, text = _static_details(tmp_path)
    assert ('impact: no writers agreement for Job.status: cancel.py:cancel writes Job.status, which 4 files write without a '
            "writers agreement -> which functions should write it may be the owner's decision; name it in your report"
            in _block(text, everything=True)), text
    # code-2: the old writers' before lines state what held at task start: 3 files wrote it then, not the 4 this change
    # makes (`before: Job.status has no writers agreement and 4 files write it, close.py:close among them`).
    assert [line for line in _block(text, everything=True) if line.startswith('before: ')] == [held], text


def test_a_comment_above_a_function_with_callbacks_does_not_touch_its_structure_problem(tmp_path):
    def writer(name, status):
        return (f"export async function {name}(prisma: any, ids: string[]) {{\n"
                f"  await Promise.all(ids.map(async (id) => {{\n"
                f"    await prisma.job.update({{ where: {{ id }}, data: {{ status: '{status}' }} }});\n"
                f"  }}));\n}}\n")
    _commit(tmp_path, {
        'prisma/schema.prisma': 'model Job {\n  id     String @id\n  status String\n}\n',
        'src/close.ts': writer('closeJobs', 'closed'), 'src/hold.ts': writer('holdJobs', 'held'),
        'src/reopen.ts': writer('reopenJobs', 'open'),
    })
    def touched():
        from flowguard.intent import owners
        cfg = _config(tmp_path)
        with closing(build(tmp_path)) as graph:
            return sorted(owners.touched_functions(owners.Change(cfg, graph, owners.baseline(cfg))))
    # Fields several files write without an agreement get no line of their own (--all lists them): what this change
    # touches decides their impact and before lines, `owners.touched_functions`.
    standing = ('before: standing backlog: 1 open structure issue (write Job.status) '
                '-> not blocking; flowguard check --static --all')
    hold = tmp_path / 'src/hold.ts'
    hold.write_text('// flowguard: same HOLD_JOBS\n' + hold.read_text(encoding='utf-8'), encoding='utf-8')
    code, text = _static(tmp_path)
    assert code == 0 and _block(text) == [standing] and touched() == [], text  # the callback only moved one line down
    hold.write_text(hold.read_text(encoding='utf-8').replace("'held'", "'paused'"), encoding='utf-8')
    code, text = _static(tmp_path)
    assert code == 0 and _block(text) == [standing] and touched() == ['typescript/src/hold.ts:holdJobs'], text


def test_a_writers_agreement_on_an_open_writers_problem_leaves_the_writes_outside_it_before(tmp_path):
    # Without an agreement the field's writers are listed with --all; once one names some of them (the step of the
    # writers problem), what writes Job.status outside it was there at the baseline. 4.3 also read a [structure] decision
    # on the problem here; 5.0 reads none. The class-body default `status = 'new'` declares the field and is no write
    # outside it (PEMELPM-238): 5.0.1 printed `before: writers Job.status at models.py:Job was broken at task start`, and
    # said `was broken` of an agreement this change adds (PEMELPM-254).
    _commit(tmp_path, WRITERS)
    # pt-smoke-3: a field without a writers agreement broke none; its before line states what held at task start.
    writers = [('before: Job.status has no writers agreement and 3 files write it (close.py, hold.py, reopen.py); so at task start '
                "-> which functions should write it may be the owner's decision; name it in your report")]
    code, text = _static_details(tmp_path)
    assert code == 0 and _block(text, everything=True) == writers, text
    close = tmp_path / 'shop/close.py'
    close.write_text('# flowguard: writers Job.status shop/close.py:close,shop/hold.py:hold\n' + close.read_text())
    code, text = _static_details(tmp_path)
    assert code == 0 and _block(text, everything=True) == [
        'before: writers Job.status at reopen.py:reopen already wrote Job.status outside this agreement at task start; '
        'this change added the agreement -> call close or shop/hold.py:hold instead'], text


def test_the_session_brief_names_the_heaviest_open_structure_problems_in_one_line(tmp_path):
    _commit(tmp_path, {**WRITERS,
                       'src/a.ts': "export const STATUS = ['open', 'closed'] as const;\n",
                       'src/b.ts': "export const STATUS = ['open', 'done'] as const;\n",
                       'prisma/schema.prisma': UNITS % ('sqlserver', '\n      code String'),
                       'prisma/schema.sqlite.prisma': UNITS % ('sqlite', ''),
                       'tests/test_flowguard_intent.py': '# baseline preview marker\n'})
    code, brief = _flowguard(tmp_path, 'new-task')
    assert code == 0, brief
    [risk] = [line for line in brief.splitlines() if line.startswith('Baseline risks: ')]
    assert all(name in risk for name in ('declarations STATUS', 'missing columns', 'write Job.status')), risk
    assert '-> recorded risks do not block tests' in risk and len(risk) <= 200, risk
    assert 'highest severity:' not in brief and 'multiple writers and no writer agreement' not in brief, brief
    code, full = _flowguard(tmp_path, 'show', '--last', '--full')
    assert code == 0 and 'FlowGuard: no last run recorded' in full, full
    assert 'declarations:STATUS' in full and 'writers:Job.status' in full, full
    code, text = _static(tmp_path, '--all')
    assert code == 0, text
    counts = re.search(r'Historical findings \(non-blocking\): (\d+) open structure, 0 unreviewed legacy\.', text)
    assert counts and int(counts[1]) >= 3, text
    assert f'{counts[1]} historical structure issues' in risk, (risk, text)
    code, after = _flowguard(tmp_path)
    assert code == 0 and [line for line in after.splitlines() if line.startswith('Baseline risks: ')] == [risk], after



# ---- the ledger's TS catch fallbacks and a TS data owner, without pytest -----------------------------

def test_check_static_reports_a_new_typescript_fallback_and_a_write_outside_its_owner(tmp_path):
    _planning(tmp_path)
    _commit(tmp_path, {'backend/src/owners.ts': '// flowguard: writers Employee.organizationalUnitId transferEmployee\n'
                                                'export function transferEmployee() {}\n'})
    code, text = _flowguard(tmp_path, 'ledger', 'init')
    assert code == 0, text
    _commit(tmp_path, message='ledger')
    code, text = _static(tmp_path)
    standing = ('before: standing backlog: 11 open structure issues (declarations OrganizationNavigationLabel), '
                '1 unreviewed legacy fallback (1 substitute return) -> not blocking; flowguard check --static --all')
    assert code == 0 and _block(text) == [standing] and text.splitlines()[1:] == [standing], text
    _write(tmp_path, {'backend/src/services/rogue.ts': '''
        export async function moveEmployee(prisma: any, id: string, unit: string, next: any) {
          try {
            await prisma.employee.update({ where: { id }, data: { organizationalUnitId: unit } });
          } catch (error) {
            next(error);
          }
          try {
            await prisma.auditEvent.create({ data: { entityId: id } });
          } catch (error) {
            console.warn('audit failed', error);
          }
        }
    '''})
    code, text = _static(tmp_path)
    # the handler that hands its error to next() is no fallback; the entry to copy is the red's detail
    assert code == 1 and [line for line, _ in _daily_red_receipt(tmp_path, text, 2)] == [
        'red: ledger: New unregistered fallback: backend/src/services/rogue.ts:9 catch any can end without raising -> python -m flowguard ledger check prints what to change',
        'red: writers Employee.organizationalUnitId: backend/src/services/rogue.ts:moveEmployee writes Employee.organizationalUnitId outside transferEmployee '
        '-> call transferEmployee instead'], text
    assert _lines(text, 'before: standing backlog:') == [standing], text
    assert '["backend/src/services/rogue.ts:moveEmployee:any"]' in _detail(tmp_path, 'red: ledger: New unregistered fallback: ')
    assert 'rogue.ts:4' not in _cli_fixture.last(tmp_path), text


def test_static_names_only_stable_same_agreements_and_uses_the_real_test_wiring(tmp_path):
    root = _commit(tmp_path, {
        'checkout.py': '# flowguard: same LIMIT ref\ndef limit(days: int) -> int:\n    return days + 5\n',
        'export.py': '# flowguard: same LIMIT\ndef export(days: int) -> int:\n    result = days + 5\n    return result\n',
        'price.py': '# flowguard: same PRICE ref\ndef price() -> int:\n    return 322\n',
        'retry.py': '# flowguard: same PRICE\ndef retry() -> int:\n    return 322\n',
        'tests/intent/rules.py': 'raise AssertionError("static must not load this file")\n',
    })
    code, text = _static(root)
    assert code == 0 and not _lines(text, 'not checked in this run:'), text
    _write(root, {'export.py': (root / 'export.py').read_text().replace('+ 5', '+ 6'),
                  'retry.py': (root / 'retry.py').read_text().replace('322', '321')})

    code, text = _static(root)
    line, = _lines(text, 'not checked in this run:')
    assert code == 0 and 'same LIMIT (export.py:' in line and 'same PRICE (retry.py:' in line, text
    assert line.endswith(' -> check the other copies by hand'), line
    assert 'agreement coverage ' in _cli_fixture.last(root)

    _write(root, {'pytest.ini': '[pytest]\naddopts = -p "broken\n'})
    code, text = _static(root)
    assert code == 0 and 'check the other copies by hand' in text, text
    # The pre-existing show command also reads pytest options. Restore valid syntax before reading the saved run.
    _write(root, {'pytest.ini': '[pytest]\naddopts = -p flowguard.intent.plugin\n'})
    assert 'ValueError: No closing quotation' in _cli_fixture.last(root)
    code, text = _static(root)
    line, = _lines(text, 'not checked in this run:')
    assert code == 0 and line.endswith(' -> the project tests with the FlowGuard plugin compare them'), text
    _write(root, {'pytest.ini': '[pytest]\naddopts = -p no:flowguard.intent.plugin\n',
                  'retry.py': (root / 'retry.py').read_text().replace('retry(', 'billed(')})
    code, text = _static(root)
    line, = _lines(text, 'not checked in this run:')
    assert code == 0 and 'same PRICE' not in line and line.endswith(' -> check the other copies by hand'), text


def test_static_distinguishes_typescript_same_edits_from_equivalent_spellings(tmp_path):
    original = ('// flowguard: same CHARGE ref\nexport function amount(days: number): number {\n'
                '  const fee = 320;\n  return days > 3 ? fee : 0;\n}\n')
    copy = original.replace('same CHARGE ref', 'same CHARGE')
    root = _commit(tmp_path, {'first.ts': original, 'second.ts': copy})
    for body in (copy.replace('320', '0x140'), copy.replace('fee', 'charge')):
        _write(root, {'second.ts': body})
        code, text = _static(root)
        assert code == 0 and not _lines(text, 'not checked in this run:'), text

    _write(root, {'second.ts': copy.replace('days > 3', 'days >= 3')})
    code, text = _static(root)
    assert code == 0 and _lines(text, 'not checked in this run:'), text
    _write(root, {'first.ts': original.replace('320', '254'), 'second.ts': copy.replace('320', '254')})
    code, text = _static(root)
    assert code == 0 and not _lines(text, 'not checked in this run:'), text
