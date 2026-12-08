"""Field agreements distinguish writes from same-named keys and properties."""

from contextlib import closing

from flowguard.structure import build
from tests.intent_engine.test_class_writers import _compact_red, _plain_pytest, _reds
from tests.intent_engine.test_static_check import _block, _commit, _flowguard, _last, _pytest, _static, _static_details, _write


def test_python_keys_are_visible_but_do_not_write_a_class_field(tmp_path):
    root = _commit(tmp_path, {
        'controller.py': '''
            class Selection:
                def __init__(self, value):
                    self.value = value

            class Controller:
                # flowguard: writers Controller.selection Controller.__init__,Controller.select
                def __init__(self):
                    self.selection = None

                def select(self, selection):
                    self.selection = selection
        ''',
        'store.py': '''
            import json
            from controller import Selection

            def export_saved(text, selection):
                raw = json.loads(text)
                raw['selection'] = Selection(**selection)
                return raw
        ''',
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    })
    assert _flowguard(root, 'new-task')[0] == 0
    code, text = _static(root, '--all')
    assert code == 0 and not [line for line in _block(text, everything=True) if 'writers Controller.selection' in line], text

    with closing(build(root)) as graph:
        rows = graph.writes('Controller.selection', by_name=True)
        assert next(row for row in rows if row['function'] == 'export_saved')['form'] == 'key'

    _write(root, {'decode.py': '''
        import json

        def decode(text):
            raw = json.loads(text)
            raw['selection'] = str(raw['selection'])
            return raw
    ''', 'test_selection.py': '''
        from controller import Controller
        from decode import decode
        from store import export_saved

        def test_selection():
            controller = Controller()
            item = export_saved('{}', {'value': 3})
            controller.select(item['selection'])
            assert controller.selection.value == 3
            assert decode('{"selection": 3}') == {'selection': '3'}
    '''})
    code, text = _plain_pytest(root)
    assert code == 0 and '1 passed' in text, text
    code, text = _pytest(root)
    assert code == 0 and '1 passed' in text and not _reds(text), text
    code, shown = _flowguard(root, 'show', 'Controller.selection')
    assert code == 0 and 'matched by field name only (not held)' in shown, shown
    assert 'decode.py:5 decode' in shown and 'store.py:6 export_saved' in shown, shown
    assert 'outside writers:' not in shown and 'fix:' not in shown, shown

    _write(root, {'dispatch.py': '''
        from controller import Controller

        def choose(window, item):
            c = window.controller
            c.selection = item

        def typed(c: Controller, item):
            c.selection = item
    '''})
    code, text = _static(root)
    assert code == 1 and _compact_red(text, 2).endswith('+1 more: python -m flowguard show --last'), text
    reds = [line for line, _ in _last(root, 'red: ')]
    assert len(reds) == 2, reds
    assert any('dispatch.py:choose' in line and '(matched by field name only)' in line for line in reds), reds
    assert any('dispatch.py:typed' in line and '(matched by field name only)' not in line for line in reds), reds
    code, shown = _flowguard(root, 'show', 'Controller.selection')
    assert code == 0 and 'outside writers: dispatch.py:5 choose (assign) (matched by field name only)' in shown, shown
    _commit(root, message='the same writes at task start')
    assert _flowguard(root, 'new-task')[0] == 0
    code, text = _static(root, '--all')
    assert code == 0 and 'before: writers Controller.selection at dispatch.py:choose' in text, text
    code, shown = _flowguard(root, 'show', '--last')
    assert code == 0 and 'dispatch.py:5 choose (assign) (matched by field name only)' in shown, shown


def test_python_keys_keep_their_name_match_for_a_table_agreement(tmp_path):
    root = _commit(tmp_path, {
        'schema.sql': 'CREATE TABLE entries (id INTEGER PRIMARY KEY, label TEXT);\n',
        'store.py': '''
            # flowguard: writers entries.label save
            def save(db, label):
                db.execute('UPDATE entries SET label = ?', (label,))
        ''',
    })
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'other.py': '''
        def copy(row, label):
            row['label'] = label
    '''})
    code, text = _static(root)
    assert code == 1 and len(_reds(text)) == 1, text
    assert 'other.py:copy writes entries.label outside save (matched by field name only)' in _reds(text)[0], text


def test_typescript_local_properties_are_not_held_but_real_prisma_writes_are(tmp_path):
    root = _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Ticket {
              id String @id
              stateId String
              title String
            }
        ''',
        'src/writer.ts': '''
            // flowguard: writers Ticket.stateId setState
            export async function setState(prisma: any, id: string, stateId: string) {
              return await prisma.ticket.update({ where: { id }, data: { stateId } });
            }
        ''',
        'src/list.ts': '''
            export function find(prisma: any, value: string) {
              const where: any = {};
              where.stateId = value;
              return prisma.ticket.findMany({ where });
            }
        ''',
    })
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'web/form.tsx': '''
        export function submit(send: any, state: string) {
          const payload: Record<string, unknown> = { title: 'Untitled' };
          payload.stateId = state;
          send(payload);
        }
    ''', 'src/title.ts': '''
        export async function retitle(prisma: any) {
          return await prisma.ticket.updateMany({ where: { stateId: 'NEW' }, data: { title: 'Updated' } });
        }
    '''})
    code, text = _static_details(root)
    assert code == 0 and not [line for line in _block(text, everything=True) if 'writers Ticket.stateId' in line], text
    code, shown = _flowguard(root, 'show', 'Ticket.stateId')
    assert code == 0 and 'matched by field name only (not held)' in shown, shown
    assert 'src/list.ts:3 find' in shown and 'web/form.tsx:3 submit' in shown, shown
    assert 'retitle' not in shown and 'outside writers:' not in shown and 'fix:' not in shown, shown

    _write(root, {'src/admin.ts': '''
        export async function direct(prisma: any, where: any, stateId: string) {
          return await prisma.ticket.update({ where, data: { stateId } });
        }

        export async function assembled(prisma: any, where: any, stateId: string) {
          const data: any = {};
          data.stateId = stateId;
          return await prisma.ticket.update({ where, data });
        }
    '''})
    code, text = _static(root)
    assert code == 1 and _compact_red(text, 2).endswith('+1 more: python -m flowguard show --last'), text
    reds = [line for line, _ in _last(root, 'red: ')]
    assert all('(matched by field name only)' not in line for line in reds), reds
    assert sorted(line.split(' writes ', 1)[0].rsplit(':', 1)[1] for line in reds) == ['assembled', 'direct'], reds
    code, shown = _flowguard(root, 'show', 'Ticket.stateId')
    assert code == 0 and shown.count(' assembled (') == 1, shown
    assert 'outside writers: src/admin.ts:7 assembled (update)' in shown, shown


def test_augmented_assignment_and_attribute_deletion_are_writes(tmp_path):
    base = '''
        class Box:
            # flowguard: writers Box.total Box.__init__
            # flowguard: together Box.tags Box.count
            def __init__(self):
                self.total = 0
                self.tags = []
                self.count = 0
    '''
    root = _commit(tmp_path, {'box.py': base})
    assert _flowguard(root, 'new-task')[0] == 0
    _write(root, {'box.py': base + '''
            def retag(self, tag):
                self.tags = [tag]
                self.count += 1
    '''})
    code, text = _static(root)
    assert code == 0 and not _reds(text), text
    _write(root, {'actions.py': '''
        from box import Box

        def increase(box: Box, n):
            box.total += n

        def remove(box: Box):
            del box.total
    '''})
    code, text = _static(root)
    assert code == 1, text
    compact = _compact_red(text, 2)
    assert 'actions.py:increase writes' in compact and 'actions.py:remove writes' in compact, text
    reds = [line for line, _ in _last(root, 'red: ')]
    assert sorted(line.split(' writes ', 1)[0].rsplit(':', 1)[1] for line in reds) == ['increase', 'remove'], reds
    with closing(build(root)) as graph:
        reads = graph.field_reads('Box.total')
        assert sorted((row['function'], row['line']) for row in reads) == [('increase', 4)]
