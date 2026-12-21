"""Field changes, model read evidence, and nearby source facts shown by the ordinary CLI."""
from tests.intent_engine.test_static_check import _commit, _flowguard, _static, _static_details, _write


def show(root, query, *flags):
    code, text = _flowguard(root, 'show', query, *flags)
    assert code == 0, text
    return text.splitlines()


def test_agreements_include_typed_collection_changes_and_preserve_baseline(tmp_path):
    base = '''
        # flowguard: writers Journal.items Journal.__init__,Journal.add
        # flowguard: together Journal.tags Journal.total
        class Journal:
            tags: list[str]
            total: int
            items: list[str]
            def __init__(self):
                self.items = []
                self.tags = []
                self.total = 0
            def add(self, note):
                self.items.append(note)
            def old(self, note):
                self.items.append(note)

        def unknown(journal, note):
            journal.items.append(note)

        # flowguard: together Journal.total Journal.tags
    '''
    root = _commit(tmp_path, {'journal.py': base})
    assert _flowguard(root, 'new-task')[0] == 0
    code, text = _static(root)
    assert code == 0 and '0 red' in text and 'writers Journal.items at journal.py:Journal.old' not in text, text
    code, text = _static(root, '--all')
    assert code == 0 and 'before: writers Journal.items at journal.py:Journal.old was broken at task start' in text, text
    assert 'writers and together agreements hold changes in place since FlowGuard 6.0.0' in '\n'.join(show(root, '--last'))
    lines = show(root, 'Journal.items', '--full')
    assert 'outside writers: journal.py:14 Journal.old (append, in place)' in lines
    assert 'changes in place: journal.py:12 Journal.add (append)' in lines
    assert 'matched by field name only (not held)' in lines
    assert not any('reads Journal.items' in line for line in lines)

    _write(root, {'journal.py': base + '''
        def slip(journal: Journal, note):
            journal.items.extend([note])
            journal.tags.append(note)
    '''})
    code, text = _static(root)
    assert code == 1 and ': 2 red' in text and sum(line.startswith('red: ') for line in text.splitlines()) == 2, text
    saved = show(root, '--last')
    assert any(line.startswith('red: writers Journal.items: journal.py:slip changes Journal.items in place (extend) outside')
               for line in saved), saved
    assert any(line.startswith('red: together Journal.tags: journal.py:slip changes Journal.tags in place (append) without Journal.total')
               for line in saved), saved
    assert 'slip now changes Journal.items, Journal.tags in place' in text

    _write(root, {'journal.py': base + '''
        def append_outside(journal: Journal, note):
            journal.items.append(note)

        def increase_total(journal: Journal):
            journal.total += 1
    '''})
    code, text = _static(root)
    assert code == 1 and ': 2 red' in text and sum(line.startswith('red: ') for line in text.splitlines()) == 2, text
    saved = show(root, '--last')
    assert {line for line in saved if line.startswith('red: ')} == {
        'red: writers Journal.items: journal.py:append_outside changes Journal.items in place (append) '
        'outside Journal.__init__, Journal.add -> call Journal.__init__ or Journal.add instead',
        'red: together Journal.total: journal.py:increase_total writes Journal.total without Journal.tags '
        '-> also write Journal.tags in increase_total',
    }, text


def test_field_views_count_direct_test_imports_and_place_fixtures_last(tmp_path):
    root = _commit(tmp_path, {
        'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths=["tests"]\n',
        '.github/workflows/ci.yml': 'jobs:\n  job:\n    steps:\n      - run: python -m pytest checks/test_extra.py\n',
        'app/__init__.py': '',
        'app/route.py': 'from app.room import Room\n',
        'app/room.py': '''
            # flowguard: writers Room.reserved Room.close,Room.open
            class Room:
                reserved: bool = False
                def close(self):
                    self.reserved = True
                def open(self):
                    self.reserved = False
                def check(self):
                    return self.reserved
        ''',
        'tests/test_direct.py': 'from app.room import Room\n\ndef test_direct(): pass\n',
        'tests/test_indirect.py': 'from app.route import Room\n\ndef test_indirect(): pass\n',
        'checks/test_extra.py': 'from app.room import Room\n\ndef test_extra(): pass\n',
        'app/test_inputs.py': 'from app.room import Room\n\ndef read_data(): return Room()\n',
        'tests/test_fixtures.py': 'from app.room import Room\n\ndef scenario(r: Room):\n' + '    r.reserved = True\n' * 18,
    })
    lines = show(root, 'Room.reserved')
    facts = '\n'.join(lines)
    assert "test tests/test_direct.py imports a writer's module (directly)" in lines
    assert '1 more test imports it through other modules (--full lists them)' in lines
    assert '18 test fixture writes (not held), tests/test_fixtures.py among them: --full lists them' in lines
    assert facts.index('declares Room.reserved') < facts.index('writes Room.reserved') < facts.index('reads Room.reserved')
    assert facts.index('reads Room.reserved') < facts.index('18 test fixture writes')
    lines = show(root, 'Room.reserved', '--full')
    assert "test tests/test_indirect.py imports a writer's module (through 1 import)" in lines
    assert sum(line.startswith('test fixture (not held):') for line in lines) == 18
    assert any(line.startswith("test checks/test_extra.py imports a writer's module") for line in lines)
    assert not any(line.startswith("test app/test_inputs.py") for line in lines)
    assert any("outside pytest's default discovery (testpaths, python_files, norecursedirs); "
               'a command that names the file still runs it; named by .github/workflows/ci.yml' in line for line in lines)


def test_field_views_keep_a_class_default_as_a_declaration_and_trace_real_writers(tmp_path):
    root = _commit(tmp_path, {
        'shop/__init__.py': '',
        'shop/models.py': 'class Booking:\n    total: int = 0\n',
        'shop/storage.py': 'from shop.models import Booking\n\ndef load_booking():\n    return Booking()\n',
        'shop/checkout.py': '''
            from shop.models import Booking

            def finalize(booking: Booking):
                booking.total = 6

            def pay(booking: Booking):
                finalize(booking)
        ''',
        'tests/test_storage.py': 'from shop.models import Booking\nfrom shop.storage import load_booking\n'
                                 '\ndef test_reads_booking():\n    assert isinstance(load_booking(), Booking)\n',
        'tests/test_checkout.py': 'from shop.checkout import pay\n\ndef test_can_pay():\n    assert callable(pay)\n',
    })
    for flags in ((), ('--full',)):
        lines = show(root, 'Booking.total', *flags)
        assert 'declares Booking.total shop/models.py:2 Booking (default 0)' in lines, lines
        assert 'writes Booking.total shop/checkout.py:4 finalize (assign)' in lines, lines
        assert 'caller of finalize: pay (shop/checkout.py:6)' in lines, lines
        assert "test tests/test_checkout.py imports a writer's module (directly)" in lines, lines
        assert not any(line.startswith(('caller of Booking:', "test tests/test_storage.py imports a writer's module"))
                       for line in lines), lines


def test_same_named_definitions_and_test_only_module_view(tmp_path):
    root = _commit(tmp_path, {
        'app/__init__.py': 'from app.spare import Editor\n',
        'app/spare.py': 'class Editor: pass\n',
        'app/main.py': 'from app.regular import Editor\n',
        'app/regular.py': 'class Editor: pass\n',
        'tests/test_editor.py': 'from app import Editor\n\ndef _host(): pass\ndef _widget(): pass\ndef test_editor(): pass\n',
        'packaging/setup.py': 'def package(): pass\n',
        'packaging/README.md': '# Packaging\n',
    })
    lines = show(root, 'Editor', '--full')
    assert 'app/spare.py:Editor: imported by 1 production file, 1 test file (tests/test_editor.py)' in lines
    assert 'app/regular.py:Editor: imported by 1 production file, 0 test files' in lines
    assert not any('imported by' in line for line in show(root, 'app/spare.py:Editor'))
    test_file = show(root, 'tests/test_editor.py')
    assert 'module tests/test_editor.py: 1 file, 0 functions, 3 test functions' in test_file
    assert not any('flowguard: about' in line for line in test_file)
    pack = show(root, 'packaging/')
    assert 'no registered contract (no about marker names packaging/)' in pack
    assert 'unmarked text nearby: packaging/README.md' in pack


def test_whole_record_only_reads_fields_the_class_still_declares(tmp_path):
    base = '''
        from dataclasses import asdict, dataclass, replace
        @dataclass
        class Size:
            width: int = 0
            filled: bool = False
        def repack(size: Size, width: int):
            return replace(size, width=width)
        def serialize(size: Size):
            return asdict(size)
    '''
    root = _commit(tmp_path, {'size.py': base})
    assert _flowguard(root, 'new-task')[0] == 0
    old = show(root, 'Size.filled', '--full')
    assert sum('(whole record)' in line for line in old) == 2, old
    _write(root, {'size.py': base.replace('            filled: bool = False\n', '')})
    removed = show(root, 'Size.filled', '--full')
    assert 'whole-record copies of Size (it no longer declares filled): repack (replace), serialize (asdict)' in removed
    assert not any(line.startswith('reads Size.filled') for line in removed)


def test_prisma_create_defaults_cascades_and_literal_written_values(tmp_path):
    root = _commit(tmp_path, {
        'prisma/schema.prisma': '''
            model Manager {
              id String @id
              code String @unique
              rooms Room[] @relation("cascade")
              others Room[] @relation("noaction")
            }
            model Room {
              id String @id
              managerCode String?
              manager Manager? @relation("cascade", fields: [managerCode], references: [code], onUpdate: Cascade)
              otherCode String?
              other Manager? @relation("noaction", fields: [otherCode], references: [code], onUpdate: NoAction)
              active Boolean @default(false)
            }
        ''',
        'seed.ts': '''
            function seed(client) {
                client.room.create({ data: { id: 'one' } });
                client.room.upsert({ where: { id: 'two' }, update: {}, create: { id: 'two' } });
            }
        ''',
        'change.ts': '''
            function renumber(client, code) {
                client.manager.update({ where: { id: 'm' }, data: { code } });
            }
            function mark(client) {
                client.room.create({ data: { id: 'three', active: true } });
                client.room.create({ data: { id: 'four', active: false } });
            }
        ''',
    })
    active = show(root, 'Room.active', '--full')
    assert 'creates of Room that leave active to its default (@default(false)): seed.ts:2 seed (create), seed.ts:3 seed (upsert create)' in active
    assert sum(line.endswith(' = true') or line.endswith(' = false') for line in active) == 2
    assert 'updated by the database (onUpdate: Cascade from Manager.code, prisma/schema.prisma:10) when written by: renumber (change.ts:2)' in show(root, 'Room.managerCode')
    assert not any('updated by the database' in line for line in show(root, 'Room.otherCode'))


def test_old_opaque_reader_is_only_before_on_a_full_check(tmp_path):
    root = _commit(tmp_path, {
        'prisma/schema.prisma': 'model Entry {\n  id String @id\n  label String\n}\nmodel Memo {\n  id String @id\n  text String\n}\n',
        'archive.ts': 'function history(client, args) { return client.entry.findMany(args); }\n',
        'notes.ts': "function addNote(client, text) { return client.memo.create({ data: { id: text, text } }); }\n",
    })
    assert _flowguard(root, 'new-task')[0] == 0
    with (root / 'notes.ts').open('a') as source:
        source.write("function addTwo(client, text) { return client.memo.create({ data: { id: text, text } }); }\n")
    code, text = _static(root)
    assert code == 0 and '0 red' in text and 'uncreated Entry' not in text, text
    code, text = _static_details(root)
    assert code == 0 and 'before: uncreated Entry at archive.ts:history was broken at task start' in text, text
