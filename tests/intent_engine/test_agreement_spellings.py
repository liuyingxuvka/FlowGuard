"""New agreement spellings retain the existing facts and actual writer identities."""
from contextlib import closing
import ast
from pathlib import Path
import re
import textwrap

import pytest

from flowguard.intent import anchors, owners
from flowguard.intent.config import load_config
from flowguard.structure import build

ACCOUNT_SCHEMA = 'model Account {\n  id Int @id\n  status String\n  changed Boolean\n}\n'


def _files(root, files):
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source).lstrip(), encoding='utf-8')


def _facts(source):
    source = textwrap.dedent(source).lstrip()
    return anchors.source_facts(ast.parse(source), source, 'policy', 'policy.py')


def test_python_same_and_reference_preserve_units_projection_and_fields():
    facts = _facts('''
        from typing import Annotated
        # flowguard: same LENGTH ref(x: m) -> result[0] fields limit=3
        def reference(x: Annotated[int, 'm']):
            return x < 3, x
        # flowguard: same LENGTH(x: m) -> result[0] fields limit=3
        def copy(x: Annotated[int, 'm']):
            return x < 3, x
    ''')
    assert not facts.get('anchor_issues')
    first, second = facts['anchors']
    assert [(row['kind'], row['name'], row['qual'], row['owner']) for row in (first, second)] == [
        ('sensor', 'LENGTH', 'reference', True), ('sensor', 'LENGTH', 'copy', False)]
    assert first['parameters'][0]['unit'] == 'm'
    assert first['projection'] == second['projection'] == 'result[0]'
    assert first['fields'] == second['fields'] == (('limit', '3'),)


@pytest.mark.parametrize('operation', ['create', 'update'])
def test_together_keeps_partner_values_and_operation(operation):
    facts = _facts(f'# flowguard: together Job.phase Job.state=READY,Job.owner on={operation}\n')
    assert not facts.get('anchor_issues')
    agreement, = facts['anchors']
    assert agreement['kind'] == 'owner'
    assert agreement['name'] == 'Job.phase'
    assert agreement['pairs'] == ('Job.state=READY', 'Job.owner')
    assert agreement['on'] == operation


def test_new_python_positions_follow_configured_import_roots(tmp_path):
    _files(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nroots=["src"]\n',
        'src/policy.py': '''
            # flowguard: writers account.status src/allowed.py:save
            # flowguard: together account.status account.changed except=src/allowed.py:save(owner approved)
        ''',
        'src/allowed.py': '''
            def save(db):
                db.execute("UPDATE account SET status = 'ready'")
        ''',
        'src/other.py': '''
            def save(db):
                db.execute("UPDATE account SET status = 'ready'")
        ''',
    })
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        agreement, = index.named('account.status')
        assert agreement.writers == ('allowed:save',)
        assert agreement.alone == ('allowed:save(owner approved)',)
        assert not [issue for issue in index.issues if issue.name == 'account.status']
        assert graph.node(agreement.writers[0])['file'] == 'src/allowed.py'
        found = owners.owner_writes(owners.Change(load_config(tmp_path), graph, None), index)
    issue, = found.issues
    assert [part[1] for part in issue.parts] == ['src/other.py:save']      # allowed.py's save is the writer


@pytest.mark.parametrize('suffix', ['py', 'ts'])
def test_a_new_bare_writer_does_not_authorize_the_same_name_in_another_file(tmp_path, suffix):
    if suffix == 'py':
        local = '''
            # flowguard: writers account.status save
            def save(db):
                db.execute("UPDATE account SET status = 'ready'")
        '''
        other = '''
            def save(db):
                db.execute("UPDATE account SET status = 'ready'")
        '''
        field = 'account.status'
    else:
        local = '''
            // flowguard: writers Account.status save
            export function save(prisma: any) {
              return prisma.account.update({ where: { id: 1 }, data: { status: 'ready' } });
            }
        '''
        other = '''
            export function save(prisma: any) {
              return prisma.account.update({ where: { id: 2 }, data: { status: 'ready' } });
            }
        '''
        field = 'Account.status'
    _files(tmp_path, {f'local.{suffix}': local, f'other.{suffix}': other,
                      **({'prisma/schema.prisma': ACCOUNT_SCHEMA} if suffix == 'ts' else {})})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        agreement, = index.named(field)
        assert graph.node(agreement.writers[0])['file'] == f'local.{suffix}'
        assert {row['file'] for row in graph.writes(field, by_name=True)} == {f'local.{suffix}', f'other.{suffix}'}
        found = owners.owner_writes(owners.Change(load_config(tmp_path), graph, None), index)
    issue, = found.issues
    assert [part[1] for part in issue.parts] == [f'other.{suffix}:save']    # local's save is the writer


def test_typescript_same_reference_binds_to_the_function_and_not_a_data_role(tmp_path):
    _files(tmp_path, {'policy.ts': '''
        // flowguard: same ROUND ref
        export function reference(value: number) { return Math.round(value); }
        // flowguard: same ROUND
        export function copy(value: number) { return Math.round(value); }
        // flowguard: writers Account.status reference,other.ts:service.save
        // flowguard: together Account.status Account.changed except=other.ts:service.save(owner approved)
    ''', 'other.ts': '''
        export const service = { save(value: number) { return value; } };
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        reference, copy = index.named('ROUND')
        assert (reference.kind, reference.qual, reference.owner) == ('sensor', 'reference', True)
        assert (copy.kind, copy.qual, copy.owner) == ('sensor', 'copy', False)
        assert not [issue for issue in index.issues if issue.name == 'ROUND']
        agreement, = index.named('Account.status')
        assert not [issue for issue in index.issues if issue.name == 'Account.status']
        assert [graph.node(position)['file'] for position in agreement.writers] == ['policy.ts', 'other.ts']
        assert agreement.writers == ('typescript/policy.ts:reference', 'typescript/other.ts:save')
        assert agreement.alone == ('typescript/other.ts:save(owner approved)',)


def test_typescript_positions_use_the_declared_holder_not_a_matching_method_tail(tmp_path):
    _files(tmp_path, {'prisma/schema.prisma': ACCOUNT_SCHEMA, 'policy.ts': '''
        // flowguard: writers Account.status other.ts:service.save
    ''', 'other.ts': '''
        export const service = {
          save(prisma: any) { return prisma.account.update({ where: { id: 1 }, data: { status: 'ready' } }); }
        };
        export const second = {
          save(prisma: any) { return prisma.account.update({ where: { id: 2 }, data: { status: 'ready' } }); }
        };
        export function save(prisma: any) {
          return prisma.account.update({ where: { id: 3 }, data: { status: 'ready' } });
        }
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert not index.issues
        agreement, = index.named('Account.status')
        assert graph.node(agreement.writers[0])['line'] == 2
        rows = graph.writes('Account.status', by_name=True)
        assert {row['line'] for row in rows} == {2, 5, 8}
        # the writes of lines 5 and 8 are outside it, service.save's of line 2 is the writer's (the check of
        # `owner_writes`); the finding names a TS method by its own name, so both are its member `save`
        assert {row['line'] for row in rows if not owners._allowed(row, agreement.writers)} == {5, 8}
        issue, = owners.owner_writes(owners.Change(load_config(tmp_path), graph, None), index).issues
        assert [part[1] for part in issue.parts] == ['other.ts:save'] and issue.files == {'other.ts'}
        _files(tmp_path, {'policy.ts': '// flowguard: writers Account.status other.ts:missing.save\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert any(issue.code == 'position' and issue.level == 'red' and 'missing.save' in issue.message
                   for issue in index.issues)


def test_a_writer_position_holds_the_writes_of_the_callbacks_inside_it(tmp_path):
    # Planning Tool's projectService.create writes inside the arrow function it passes to $transaction; 4.2's bare
    # name allowed that write by its function's name, and the 4.3 position must too. A write outside it is not held.
    _files(tmp_path, {'prisma/schema.prisma': ACCOUNT_SCHEMA, 'service.ts': '''
        // flowguard: writers Account.status service.save
        // flowguard: together Account.status Account.changed except=other.ts:seed(fills it once)
        export const service = {
          async save(prisma: any) {
            return prisma.$transaction(async (tx: any) => {
              await tx.account.update({ where: { id: 1 }, data: { status: 'ready', changed: true } });
            });
          },
        };
        export function close(prisma: any) {
          return prisma.$transaction(async (tx: any) => tx.account.update({ where: { id: 2 }, data: { status: 'x' } }));
        }
    ''', 'other.ts': '''
        export function seed(prisma: any) {
          return prisma.$transaction(async (tx: any) => tx.account.update({ where: { id: 3 }, data: { status: 'y' } }));
        }
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert not index.issues
        writers, = [entry for entry in index.named('Account.status') if entry.writers]
        rows = {(row['file'], row['line']): row for row in graph.writes('Account.status', by_name=True)}
        assert sorted(rows) == [('other.ts', 2), ('service.ts', 6), ('service.ts', 11)]
        assert all('<anonymous' in row['node'] for row in rows.values())
        assert {place for place, row in rows.items() if not owners._allowed(row, writers.writers)} == {
            ('other.ts', 2), ('service.ts', 11)}
        pair, = [entry for entry in index.named('Account.status') if entry.pairs]
        exceptions = [item.partition('(')[0] for item in pair.alone]
        assert {place for place, row in rows.items() if owners._allowed(row, exceptions)} == {('other.ts', 2)}


def test_a_tests_own_write_is_a_fixture_and_not_held_to_a_writers_agreement(tmp_path):
    # Planning Tool's integration tests create projects with a lifecycle status in their fixtures; as for a pair,
    # such a write is the test's own and not a red, while production code outside the writers still is.
    save = "export function %s(prisma: any) {\n  return prisma.account.update({ where: { id: 1 }, data: { status: 'ready' } });\n}\n"
    _files(tmp_path, {'prisma/schema.prisma': ACCOUNT_SCHEMA,
                      'src/local.ts': '// flowguard: writers Account.status save\n' + save % 'save',
                      'src/other.ts': save % 'close',
                      'tests/integration/account.test.ts': save % 'ensureFixtures'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert {row['file'] for row in graph.writes('Account.status', by_name=True)} == {
            'src/local.ts', 'src/other.ts', 'tests/integration/account.test.ts'}
        issue, = owners.owner_writes(owners.Change(load_config(tmp_path), graph, None), index).issues
        assert [part[1] for part in issue.parts] == ['src/other.ts:close'] and issue.files == {'src/other.ts'}
        shown = owners.show_lines(load_config(tmp_path), graph, index, 'Account.status')
    assert [line for line in shown if line.startswith('outside writers')] == ['outside writers: src/other.ts:2 close (update)']
    from tests.intent_engine.test_static_check import _flowguard
    code, view = _flowguard(tmp_path, 'show', 'Account.status', '--full')
    assert code == 0 and 'test fixture (not held): tests/integration/account.test.ts:2 ensureFixtures (update)' in view


def test_typescript_bare_function_and_ambiguous_holders_do_not_borrow_an_object_method(tmp_path):
    _files(tmp_path, {'policy.ts': '''
        // flowguard: writers Account.status save
        export const service = { save(value: number) { return value; } };
        export const second = { save(value: number) { return value + 1; } };
        export function save(value: number) { return value - 1; }
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        agreement, = index.named('Account.status')
        assert not index.issues
        assert graph.node(agreement.writers[0])['line'] == 4
    _files(tmp_path, {'policy.ts': '''
        // flowguard: writers Account.status service.save
        export const service = { save(value: number) { return value; } };
        export const service = { save(value: number) { return value + 1; } };
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert any(issue.code == 'position' and issue.level == 'red' and 'service.save' in issue.message
                   for issue in index.issues)


@pytest.mark.parametrize('suffix', ['py', 'ts'])
@pytest.mark.parametrize('role', ['writers', 'together'])
@pytest.mark.parametrize('missing', ['file', 'function'])
def test_new_positions_reject_missing_source_files_and_functions(tmp_path, suffix, role, missing):
    target = f'not-here.{suffix}:save' if missing == 'file' else f'other.{suffix}:missing'
    marker = '#' if suffix == 'py' else '//'
    comment = f'writers Account.status {target}' if role == 'writers' else \
        f'together Account.status Account.changed except={target}(owner approved)'
    _files(tmp_path, {f'policy.{suffix}': f'{marker} flowguard: {comment}\n',
                      f'other.{suffix}': 'def save(): pass\n' if suffix == 'py' else 'export function save() {}\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        issue, = [issue for issue in index.issues if issue.code == 'position']
    assert (issue.level, issue.file, issue.line, issue.name) == ('red', f'policy.{suffix}', 1, 'Account.status')
    assert target in issue.message


def test_a_historical_slice_keeps_positions_without_claiming_to_resolve_other_sources(tmp_path):
    _files(tmp_path, {'policy.py': '# flowguard: writers Account.status not-here.py:save\n'})
    index = anchors.collect_sources(tmp_path, [('policy.py', 'policy')])
    agreement, = index.named('Account.status')
    assert agreement.writers == ('not-here.py:save',)
    assert not [issue for issue in index.issues if issue.code == 'position']


@pytest.mark.parametrize('suffix', ['py', 'ts'])
@pytest.mark.parametrize('reverse', [False, True])
def test_splitting_a_mixed_agreement_keeps_one_registration_with_both_constraints(tmp_path, suffix, reverse):
    # 5.0: the 4.2 line with writers= and with= is red at its line, no agreement, and its step is the two 4.3 lines;
    # written as the step says, in either order, they are the registration the hand-split comments make
    marker = '#' if suffix == 'py' else '//'
    module = 'policy' if suffix == 'py' else 'typescript/policy.ts'
    function = 'def save(): pass\n' if suffix == 'py' else 'export function save() {}\n'
    old = f'{marker} flowguard: owner Account.status writers={module}:save with=Account.changed on=update\n'
    _files(tmp_path, {f'policy.{suffix}': old + function})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert not index.named('Account.status')
    issue, = index.issues
    assert (issue.level, issue.code, issue.file, issue.line, issue.name) == ('red', 'removed', f'policy.{suffix}', 1, 'Account.status')
    assert issue.message == (f'owner writers= and with= were removed in 5.0 -> write {marker} flowguard: together Account.status '
                             f'Account.changed on=update and, on its own line, {marker} flowguard: writers Account.status save')
    rewrite = [line + '\n' for line in issue.message.partition(' -> write ')[2].split(' and, on its own line, ')]
    separate = [f'{marker} flowguard: writers Account.status save\n',
                f'{marker} flowguard: together Account.status Account.changed on=update\n']
    if reverse:
        rewrite.reverse()
        separate.reverse()
    registrations = []
    for comments in (rewrite, separate):
        _files(tmp_path, {f'policy.{suffix}': ''.join(comments) + function})
        with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
            index = anchors.collect(graph)
        agreement, = index.named('Account.status')
        assert not [issue for issue in index.issues if issue.name == 'Account.status']
        registrations.append((agreement.kind, agreement.name, agreement.module, agreement.writers,
                              agreement.pairs, agreement.on, agreement.alone))
    assert registrations == [('owner', 'Account.status', module, (module + ':save',),
                              ('Account.changed',), 'update', ())] * 2


def test_a_split_registration_still_checks_the_writer_and_the_required_partner(tmp_path):
    _files(tmp_path, {'prisma/schema.prisma': ACCOUNT_SCHEMA, 'policy.ts': '''
        // flowguard: writers Account.status save
        // flowguard: together Account.status Account.changed on=update
        export function save(prisma: any) {
          return prisma.account.update({ where: { id: 1 }, data: { status: 'ready' } });
        }
        export function rogue(prisma: any) {
          return prisma.account.update({ where: { id: 2 }, data: { status: 'ready' } });
        }
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert not [issue for issue in index.issues if issue.name == 'Account.status']
        change = owners.Change(load_config(tmp_path), graph, None)
        assert {row['function'] for row in graph.writes('Account.status', by_name=True)} == {'save', 'rogue'}
        writers = owners.owner_writes(change, index)
        pairs = owners.owner_pairs(change, index)
    writer, = writers.issues
    assert [part[1] for part in writer.parts] == ['policy.ts:rogue']
    assert {issue.name for issue in pairs.issues} == {'pair:Account.status>Account.changed'}
    # both updates miss the partner
    assert sorted(part[1] for part in pairs.issues[0].parts) == ['policy.ts:rogue', 'policy.ts:save']


@pytest.mark.parametrize('suffix', ['py', 'ts'])
@pytest.mark.parametrize('reverse', [False, True])
def test_split_agreements_point_to_each_roles_own_comment(tmp_path, suffix, reverse):
    marker = '#' if suffix == 'py' else '//'
    field = 'account.status' if suffix == 'py' else 'Account.status'
    partner = 'account.changed' if suffix == 'py' else 'Account.changed'
    comments = [f'{marker} flowguard: writers {field} save', f'{marker} flowguard: together {field} {partner}']
    if reverse:
        comments.reverse()
    body = '''
        def save(db):
            db.execute("UPDATE account SET status = 'ready'")
        def rogue(db):
            db.execute("UPDATE account SET status = 'ready'")
    ''' if suffix == 'py' else '''
        export function save(prisma: any) {
          return prisma.account.update({ where: { id: 1 }, data: { status: 'ready' } });
        }
        export function rogue(prisma: any) {
          return prisma.account.update({ where: { id: 2 }, data: { status: 'ready' } });
        }
    '''
    _files(tmp_path, {f'policy.{suffix}': comments[0] + '\n' * 8 + comments[1] + '\n' + textwrap.dedent(body).lstrip(),
                      **({'prisma/schema.prisma': ACCOUNT_SCHEMA} if suffix == 'ts' else {})})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert not index.issues
        raw = graph.file_facts(f'policy.{suffix}')['anchors']
        assert [row['line'] for row in raw] == [1, 9]
        change = owners.Change(load_config(tmp_path), graph, None)
        writers = owners.owner_writes(change, index)
        pairs = owners.owner_pairs(change, index)
        shown = owners.show_lines(load_config(tmp_path), graph, index, field)
    writer_line, pair_line = (9, 1) if reverse else (1, 9)
    assert len(writers.issues) == 1 and writers.issues[0].detail[0] == f'agreement: policy.{suffix}:{writer_line}'
    assert len(pairs.issues) == 1 and f'comment at policy.{suffix}:{pair_line}' in pairs.issues[0].step
    assert shown[0] == f'writers {field} save policy.{suffix}:{writer_line}'          # show spells them as 4.3 does
    assert f'together {field} {partner} policy.{suffix}:{pair_line}' in shown


def test_ambiguous_role_locations_are_labelled_as_canonical_registration(tmp_path):
    _files(tmp_path, {'policy.py': '''
        # flowguard: writers account.status save
        # flowguard: writers account.status other
        def rogue(db):
            db.execute("UPDATE account SET status = 'ready'")
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert any(issue.code == 'owner' and issue.level == 'red' for issue in index.issues)
        found = owners.owner_writes(owners.Change(load_config(tmp_path), graph, None), index)
    assert len(found.issues) == 2
    assert all(issue.detail[0].startswith('agreement: canonical registration policy.py:') for issue in found.issues)


@pytest.mark.parametrize('comments', [
    ['writers Account.status save', 'writers Account.status save'],
    ['writers Account.status save', 'writers Account.status other'],
    ['together Account.status Account.changed', 'together Account.status Account.other'],
    ['together Account.status Account.changed on=create', 'together Account.status Account.changed on=update'],
    ['writers Account.status save', 'together Account.status Account.changed',
     'together Account.status Account.other'],
])
def test_repeated_or_conflicting_data_constraints_are_not_merged(tmp_path, comments):
    _files(tmp_path, {'policy.py': '\n'.join('# flowguard: ' + comment for comment in comments) +
            '\ndef save(): pass\ndef other(): pass\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert len(index.named('Account.status')) == len(comments)
    problems = [issue for issue in index.issues if issue.name == 'Account.status' and issue.code == 'owner']
    assert len(problems) == len(comments)
    assert all(issue.level == 'red' and 'repeated or incompatible data agreements' in issue.message
               for issue in problems)


def test_data_constraints_in_different_files_are_not_combined(tmp_path):
    _files(tmp_path, {'writer.py': '# flowguard: writers Account.status save\ndef save(): pass\n',
                      'pair.py': '# flowguard: together Account.status Account.changed\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert len(index.named('Account.status')) == 2
    assert any(issue.code == 'owner' and 'same file' in issue.message for issue in index.issues)


def test_old_spellings_are_red_at_their_line_with_their_rewrite_on_every_index_read(tmp_path, capsys):
    """5.0 removed the 4.2 spellings: each is red at its line, on a warm read of the index as on the cold one, without a
    notice, and binds nothing. Its step is the 4.3 comment that says the same; a 4.2 bare name in writers= or alone=
    meant the function of that name in every file, so the rewrite names each by its path. Written as the steps say,
    the comments bind what the 4.2 ones did."""
    policy = textwrap.dedent('''
        # flowguard: owner ROUND
        def reference(value: int) -> int:
            return value
        # flowguard: sensor ROUND
        def first(value: int) -> int:
            return value
        # flowguard: sensor ROUND
        def second(value: int) -> int:
            return value
        # flowguard: owner account.status writers=save with=account.changed alone=save(owner approved)
    ''').lstrip()
    _files(tmp_path, {'policy.py': policy, 'store.py': 'def save(db):\n    db.execute("UPDATE account SET status = 1")\n',
                      'archive.py': 'class Archive:\n    def save(self, db):\n        db.execute("UPDATE account SET status = 2")\n'})
    database = tmp_path / 'map.sqlite'
    for warm in (False, True):
        with closing(build(tmp_path, database, workers=1)) as graph:
            if warm:
                assert graph.stats['parsed'] == 0
            index = anchors.collect(graph)
        assert not index.named('ROUND') and not index.named('account.status')
        assert [(issue.level, issue.code, issue.line, issue.name, issue.message) for issue in index.issues] == [
            ('red', 'removed', 1, 'ROUND', 'owner NAME above a function was removed in 5.0 -> write # flowguard: same ROUND ref'),
            ('red', 'removed', 4, 'ROUND', 'sensor was removed in 5.0 -> write # flowguard: same ROUND'),
            ('red', 'removed', 7, 'ROUND', 'sensor was removed in 5.0 -> write # flowguard: same ROUND'),
            ('red', 'removed', 10, 'account.status', 'owner writers=, with= and alone= were removed in 5.0 -> write # flowguard: '
             'together account.status account.changed except=archive.py:Archive.save(owner approved),store.py:save(owner approved) '
             'and, on its own line, # flowguard: writers account.status archive.py:Archive.save,store.py:save')]
        assert capsys.readouterr().err == ''
    lines = policy.splitlines()
    for issue in index.issues:
        lines[issue.line - 1] = '\n'.join(issue.message.partition(' -> write ')[2].split(' and, on its own line, '))
    _files(tmp_path, {'policy.py': '\n'.join(lines) + '\n'})
    with closing(build(tmp_path, database, workers=1)) as graph:
        index = anchors.collect(graph)
    assert not index.issues
    agreement, = index.named('account.status')
    assert agreement.writers == ('archive:Archive.save', 'store:save')
    assert agreement.pairs == ('account.changed',)
    assert agreement.alone == ('archive:Archive.save(owner approved)', 'store:save(owner approved)')
    assert [(a.kind, a.qual, a.owner) for a in index.named('ROUND')] == [
        ('sensor', 'reference', True), ('sensor', 'first', False), ('sensor', 'second', False)]


@pytest.mark.parametrize('comment, wanted', [
    ('sensor LIMIT(days: day) -> allowed: bool calibrated_by=tests/test_a.py::test_a',
     'sensor was removed in 5.0 -> write # flowguard: same LIMIT(days: day)->allowed: bool calibrated_by=tests/test_a.py::test_a'),
    ('owner LIMIT fields days=1', 'owner NAME above a function was removed in 5.0 -> write # flowguard: same LIMIT ref fields days=1'),
    ('owner Job.phase with=Job.state=READY,Job.owner on=update',
     'owner with= was removed in 5.0 -> write # flowguard: together Job.phase Job.state=READY,Job.owner on=update'),
    ('owner Job.phase with=Job.state alone=reserve(bulk import)',
     'owner with= and alone= were removed in 5.0 -> write # flowguard: together Job.phase Job.state '
     'except=policy.py:reserve(bulk import)'),
    ('owner Job.phase writers=reserve,policy:Desk.book,pkg.cache:put_meta',
     'owner writers= was removed in 5.0 -> write # flowguard: writers Job.phase reserve,Desk.book,pkg.cache:put_meta'),
    ('owner Job.phase writers=reserve with=Job.state', 'owner writers= and with= were removed in 5.0 -> write # flowguard: '
     'together Job.phase Job.state and, on its own line, # flowguard: writers Job.phase reserve'),
    ('owner', 'owner was removed in 5.0 -> write # flowguard: same NAME ref above a function, together FIELD PARTNERS or '
     'writers FIELD FUNCTIONS'),
])
def test_each_old_spelling_is_red_with_the_43_comment_that_says_the_same(comment, wanted):
    # the table of upgrade-4.3.md, "Comment spellings": B=value, on= and the other options keep their place; a bare name
    # or a module:function of the comment's own file is written bare (in except= with its path); a module the reader
    # does not know stays as written, and its 4.3 reading names the step (a module position needs its file)
    facts = _facts(f'''
        # flowguard: {comment}
        def reserve(db):
            return db
        class Desk:
            def book(self):
                return 1
    ''')
    assert not facts.get('anchors')
    issue, = facts['anchor_issues']
    assert (issue['level'], issue['code'], issue['line'], issue['message']) == ('red', 'removed', 1, wanted)
    assert 'deprecated' not in issue['message']


def test_show_spells_each_agreement_as_its_43_comment(tmp_path):
    _files(tmp_path, {'policy.py': '''
        # flowguard: writers account.status save,store.py:Store.put
        # flowguard: together account.status account.changed=1 on=update except=store.py:Store.put(bulk import)
        def save(db):
            db.execute("UPDATE account SET status = 'x', changed = 1")
        # flowguard: same ROUND ref
        def round_amount(value: float) -> int:
            return round(value)
    ''', 'store.py': '''
        class Store:
            def put(self, db):
                db.execute("UPDATE account SET status = 'y'")
    '''})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
        assert not index.issues
        cfg = load_config(tmp_path)
        shown = owners.show_lines(cfg, graph, index, 'account.status')
        reference = owners.show_lines(cfg, graph, index, 'ROUND')
    assert shown[0] == 'writers account.status save,store.py:Store.put policy.py:1'
    assert 'together account.status account.changed=1 on=update except=store.py:Store.put(bulk import) policy.py:2' in shown
    assert reference[0].startswith('same ROUND ref policy.py:6; ')
    assert not [line for line in shown + reference
                if re.match(r'(?:owner|with|alone) ', line) or re.search(r'(?:writers|with|alone)=', line)]


def test_old_foreign_spellings_are_red_at_their_line_with_their_rewrite(tmp_path):
    # read by the map's JS/TS reader, whose functions say what a comment is on
    _files(tmp_path, {'policy.ts': '// flowguard: owner ROUND\n// flowguard: sensor ROUND\nexport function copy() {}\n'
                                   '// flowguard: owner Account.status with=Account.changed alone=seed(fills it once)\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert not index.entries
    assert [(issue.level, issue.code, issue.line, issue.message) for issue in index.issues] == [
        ('red', 'removed', 1, 'owner NAME above a function was removed in 5.0 -> write // flowguard: same ROUND ref'),
        ('red', 'removed', 2, 'sensor was removed in 5.0 -> write // flowguard: same ROUND'),
        ('red', 'removed', 4, 'owner with= and alone= were removed in 5.0 -> write // flowguard: together Account.status '
         'Account.changed except=policy.ts:seed(fills it once)')]


def test_an_old_owner_name_on_no_function_is_told_where_same_ref_goes_or_to_delete_the_comment(tmp_path):
    """Review of 5.0: a 4.2 `owner NAME` that no function follows (a navigation name in 4.2 JS/TS) was told it was above
    a function and to write `same NAME ref`, which is red there too, as it names no function. Its step now says where
    `same NAME ref` goes, or to delete the comment; on a function the step stays `same NAME ref`, in JS/TS as in Python
    (in a JS/TS file `same` is on a function declared within the next three lines)."""
    nowhere = 'owner NAME was removed in 5.0; this comment is on no function -> write {} flowguard: same GRACE ref on the ' \
              'line above the function it names, or delete the comment'
    _files(tmp_path, {
        'grace.ts': '// flowguard: owner GRACE\nexport {};\n',
        'later.ts': '// flowguard: owner GRACE\n/**\n * the grace period\n * in days\n */\nexport function later(d: number) { return d; }\n',
        'near.ts': '// flowguard: owner GRACE\n/** in days */\nexport function near(d: number) { return d; }\n',
        'grace.py': '# flowguard: owner GRACE\nLIMIT = 3\n',
        'near.py': '# flowguard: owner GRACE\n# in days\ndef near(days):\n    return days\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert sorted((issue.file, issue.code, issue.line, issue.message) for issue in index.issues) == [
        ('grace.py', 'removed', 1, nowhere.format('#')),
        ('grace.ts', 'removed', 1, nowhere.format('//')),
        ('later.ts', 'removed', 1, nowhere.format('//')),
        ('near.py', 'removed', 1, 'owner NAME above a function was removed in 5.0 -> write # flowguard: same GRACE ref'),
        ('near.ts', 'removed', 1, 'owner NAME above a function was removed in 5.0 -> write // flowguard: same GRACE ref')]


def test_a_removed_spelling_is_rewritten_from_its_own_line_after_a_form_feed(tmp_path):
    """Review of 5.0: the map read a removed spelling's line again by `str.splitlines`, which also breaks at a form feed
    (and \\x0b, \\x1c-\\x1e, \\x85, U+2028, U+2029), while the reader numbered it as the tokenizer does, at newlines
    only: after a form feed line a comment got the rewrite of the comment above it. Python and JS/TS lines are now
    counted at newlines, as their readers number them, so a JS/TS `same` after such a line is on its function too."""
    _files(tmp_path, {
        'app/__init__.py': '',
        'app/a.py': 'class Order:\n    status = ""\n    note = ""\n\x0c\n# flowguard: owner Order.status writers=save\n'
                    '# flowguard: owner Order.note with=Order.status\ndef save(order):\n    order.status = "saved"\n'
                    '    order.note = "n"\n',
        'app/b.py': 'def save(order):\n    order.status = "closed"\n    order.note = "m"\n',
        'app/c.ts': 'export const gap = 1;\x0c\n// flowguard: owner Item.kind writers=put\n// flowguard: same LIMIT\n'
                    'export function put(x: number) { return x > 3; }\nconst s = "a\u2028b";\n'
                    '// flowguard: owner Item.state with=Item.note\n'})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert [(issue.file, issue.line, issue.message) for issue in index.issues] == [
        ('app/a.py', 5, 'owner writers= was removed in 5.0 -> write # flowguard: writers Order.status save,app/b.py:save'),
        ('app/a.py', 6, 'owner with= was removed in 5.0 -> write # flowguard: together Order.note Order.status'),
        ('app/c.ts', 2, 'owner writers= was removed in 5.0 -> write // flowguard: writers Item.kind put'),
        ('app/c.ts', 6, 'owner with= was removed in 5.0 -> write // flowguard: together Item.state Item.note')]
    assert [(anchor.file, anchor.line, anchor.qual) for anchor in index.named('LIMIT')] == [('app/c.ts', 3, 'put')]


@pytest.mark.parametrize('comment', [
    'together Account.status Account.changed on=merge',
    'together Account.status Account.changed except=save(reason)',
    'writers Account.status ../outside.py:save',
    'writers Account.status /outside.py:save',
    'writers Account.status save extra',
    # review of 5.0: a list of commas alone named nothing and was read as an agreement that binds nothing (4.3: red)
    'writers Account.status ,',
    'together Account.status ,',
    'together Account.status , on=update',
    'together Account.status , except=shop/m.py:f(why)',
])
def test_invalid_new_agreements_are_syntax_findings(comment):
    for facts in (_facts('# flowguard: ' + comment + '\n'),
                  anchors.foreign_owners('// flowguard: ' + comment + '\n', 'typescript/policy.ts', 'policy.ts')):
        assert not facts.get('anchors')
        assert facts['anchor_issues'][0]['level'] == 'red'
        assert facts['anchor_issues'][0]['code'] == 'syntax'


@pytest.mark.parametrize('source, expected', [
    ('''from typing import Annotated
# flowguard: same LIMIT(value: seconds)
def decision(value: Annotated[int, 'metres']) -> bool: return value > 0
''', 'unit'),
    ('''# flowguard: same LIMIT ref
def first(value: int) -> bool: return value > 0
# flowguard: same LIMIT ref
def second(value: int) -> bool: return value > 0
''', 'owner'),
    ('''# flowguard: same LIMIT
def first(value: int) -> bool: return value > 0
# flowguard: same LIMIT
def second(other: int) -> bool: return other > 0
''', 'parameters'),     # 5.1: copies that take different parameters are one red of the group
])
def test_new_names_do_not_relax_units_signatures_or_the_single_reference(tmp_path, source, expected):
    _files(tmp_path, {'policy.py': source})
    with closing(build(tmp_path, tmp_path / 'map.sqlite', workers=1)) as graph:
        index = anchors.collect(graph)
    assert any(issue.code == expected and issue.name == 'LIMIT' and issue.level == 'red' for issue in index.issues)
