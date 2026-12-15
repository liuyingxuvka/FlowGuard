"""What a change loosens in its `flowguard:` comments (design 4.7, D9; stage 3 lane C): each is one `loosened`
line, never red and never silent, and the owner must say yes. Tightening (a partner, writer or exception removed
from what it allowed, an on= dropped, a new agreement) is not loosened.

Each fixture commits its baseline and edits the working tree; the lines are `owners.loosened`'s, passed through
`signals.deliver` as lines already of their kind.
"""
from contextlib import closing

import pytest

from flowguard.intent import anchors, owners, signals
from flowguard.intent.config import load_config
from flowguard.map import requests
from flowguard.structure import build
from tests.intent_engine import _cli_fixture
from tests.intent_engine.test_plugin import run as run_pytest
from tests.intent_engine.test_static_check import _commit, _git, _static, _write

SCHEMA = 'model Item {\n  id    String @id\n  state String\n  note  String\n  kind  String\n}\n'
BODY = """export async function setState(prisma: any) {
  await prisma.item.update({ where: { id: '1' }, data: { state: 'A', note: 'n', kind: 'k' } });
}
export async function legacy(prisma: any) {
  await prisma.item.update({ where: { id: '2' }, data: { state: 'B' } });
}
"""
LABEL = '// flowguard: same LABEL\nexport function label(x: string) { return x; }\n'


def _app(*comments, label=LABEL):
    return '\n'.join(comments) + '\n' + BODY + label


def _loosened(root, base='HEAD'):
    cfg = load_config(root)
    with closing(build(root, roots=cfg.roots)) as graph:
        found = owners.loosened(owners.Change(cfg, graph, base), anchors.collect(graph))
    lines, _ = signals.deliver([], touched_functions=(), touched_files=(), extra=found.lines)
    assert all(line.kind == 'loosened' and line.step == "name it in your report; loosening an agreement is the owner's decision" for line in lines)
    return [line.text for line in lines], lines


BASE = _app('// flowguard: together Item.state Item.note,Item.kind', '// flowguard: writers Item.note setState')


def test_an_exception_on_an_on_a_writer_or_a_removed_partner_same_or_writers_agreement_is_loosened(tmp_path):
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': BASE,
                       'app/gone.ts': '// flowguard: same LABEL\nexport function label(x: string) { return x + 1; }\n',
                       'app/w.ts': '// flowguard: writers Item.kind setKind\nexport function setKind() { return 1; }\n'})
    _write(tmp_path, {'app/a.ts': _app('// flowguard: together Item.state Item.note on=update except=app/a.ts:legacy(old import)',
                                       '// flowguard: writers Item.note setState,app/w.ts:setKind', label=''),
                      'app/w.ts': 'export function setKind() { return 1; }\n'})
    (tmp_path / 'app/gone.ts').unlink()
    texts, lines = _loosened(tmp_path)
    assert sorted(texts) == sorted([
        'except=legacy added to together Item.state',
        'Item.kind removed from together Item.state',
        'on=update added to together Item.state',
        'app/w.ts:setKind added to writers Item.note',        # a function of another file, spelled as the comment does
        'writers Item.kind removed',
        'same LABEL removed from app/a.ts:label; same LABEL still marks 0 functions',
        'same LABEL removed from app/gone.ts:label; same LABEL still marks 0 functions',
    ])
    same = next(line for line in lines if line.text.startswith('same LABEL removed from app/a.ts:label;'))
    assert same.function == 'typescript/app/a.ts:label' and same.places == ('app/a.ts:9',)      # the baseline's comment
    exception = next(line for line in lines if line.text.startswith('except='))
    assert exception.name == 'loosened:except:Item.state:typescript/app/a.ts:legacy' and exception.places == ('app/a.ts:1',)


def test_a_new_agreement_with_an_exception_is_loosened_and_tightening_is_not(tmp_path):
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA,
                       'app/a.ts': _app('// flowguard: together Item.state Item.note on=update except=app/a.ts:legacy(old)',
                                        '// flowguard: writers Item.note setState,legacy')})
    # A partner added, the on= dropped (it now holds creates too), the exception and a writer removed: tighter.
    _write(tmp_path, {'app/a.ts': _app('// flowguard: together Item.state Item.note,Item.kind',
                                       '// flowguard: writers Item.note setState',
                                       '// flowguard: together Item.kind Item.note except=app/a.ts:setState(seeded)',
                                       '// flowguard: writers Item.kind setState')})
    texts, _ = _loosened(tmp_path)
    assert texts == ['except=setState added to together Item.kind']
    # An on= that changes scope is loosened too.
    _write(tmp_path, {'app/a.ts': _app('// flowguard: together Item.state Item.note on=create except=app/a.ts:legacy(old)',
                                       '// flowguard: writers Item.note setState,legacy')})
    assert _loosened(tmp_path)[0] == ['on=create replaces on=update in together Item.state']


def test_removed_copy_and_new_exception_name_what_the_agreements_still_hold(tmp_path):
    reference = LABEL.replace('same LABEL', 'same LABEL ref')
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': BASE, 'app/names.ts': reference})
    changed = _app('// flowguard: together Item.state Item.note,Item.kind except=app/a.ts:legacy(old import)',
                   '// flowguard: writers Item.note setState', label=LABEL.split('\n', 1)[1])
    _write(tmp_path, {'app/a.ts': changed})
    texts, lines = _loosened(tmp_path)
    assert 'same LABEL removed from app/a.ts:label; same LABEL still marks 1 function: app/names.ts:label (ref)' in texts
    exception = next(line for line in lines if line.text.startswith('except='))
    assert 'agreement: together Item.state Item.note,Item.kind except=app/a.ts:legacy(old import)' in exception.detail
    assert 'excepted: app/a.ts:legacy' in exception.detail
    assert any(line.startswith('still held: setState (app/a.ts:') for line in exception.detail)


def test_the_python_comment_spellings_are_read_the_same_way(tmp_path):
    source = '''# flowguard: writers Order.status close
# flowguard: together Order.status Order.reason,Order.at
class Order:
    status: str
    reason: str
    at: str


# flowguard: same LIMIT
def close(order: Order):
    order.status = "x"
    order.reason = "y"
    order.at = "z"
'''
    _commit(tmp_path, {'app/__init__.py': '', 'app/order.py': source})
    _write(tmp_path, {'app/order.py': source.replace('Order.reason,Order.at', 'Order.reason except=app/order.py:reopen(legacy)')
                      .replace('writers Order.status close', 'writers Order.status close,reopen').replace('# flowguard: same LIMIT\n', '')})
    assert sorted(_loosened(tmp_path)[0]) == sorted([
        'Order.at removed from together Order.status', 'except=reopen added to together Order.status',
        'reopen added to writers Order.status', 'same LIMIT removed from app/order.py:close; same LIMIT still marks 0 functions'])


SCRIPT = """export async function main(prisma: any) {
  await prisma.item.update({ where: { id: '3' }, data: { state: 'C', kind: 'c' } });
}
export async function other(prisma: any) {
  await prisma.item.update({ where: { id: '4' }, data: { state: 'D', kind: 'd' } });
}
"""


OLD = _app('// flowguard: owner Item.state with=Item.note alone=main(app/s.ts fills it)',
           '// flowguard: owner Item.kind writers=setState,main')


def test_rewriting_the_old_spellings_as_their_red_says_loosens_nothing(tmp_path):
    # 5.0 binds no 4.2 spelling: each is red at its line, its step the 4.3 comment, which names each function a 4.2
    # bare name meant (the function of that name in any file) by its path, or bare in its own file. What this change
    # loosened compares the agreement that step states, at the baseline too, so the rewrite the step says is no
    # looser (Planning Tool's upgrade showed two lines when it was).
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/s.ts': SCRIPT, 'app/a.ts': OLD})
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        index = anchors.collect(graph)
    assert not index.named('Item.state') and not index.named('Item.kind')
    removed = [(issue.file, issue.line, issue.message) for issue in index.issues if issue.code == 'removed']
    assert removed == [
        ('app/a.ts', 1, 'owner with= and alone= were removed in 5.0 -> write // flowguard: together Item.state Item.note '
                        'except=app/s.ts:main(app/s.ts fills it)'),
        ('app/a.ts', 2, 'owner writers= was removed in 5.0 -> write // flowguard: writers Item.kind setState,app/s.ts:main')]
    _write(tmp_path, {'app/a.ts': _app(*(message.partition(' -> write ')[2] for _, _, message in removed))})
    assert _loosened(tmp_path)[0] == []
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        index = anchors.collect(graph)
    assert not index.issues
    assert [(agreement.writers, agreement.pairs, agreement.alone) for agreement in index.named('Item.state')] == [
        ((), ('Item.note',), ('typescript/app/s.ts:main(app/s.ts fills it)',))]
    assert [agreement.writers for agreement in index.named('Item.kind')] == [
        ('typescript/app/a.ts:setState', 'typescript/app/s.ts:main')]
    # Another function than the old name allowed is still loosened, with a path or bare.
    _write(tmp_path, {'app/a.ts': _app('// flowguard: together Item.state Item.note except=app/s.ts:other(fills it)',
                                       '// flowguard: writers Item.kind setState,app/s.ts:main,legacy')})
    assert sorted(_loosened(tmp_path)[0]) == ['except=app/s.ts:other added to together Item.state',
                                              'legacy added to writers Item.kind']
    # An unchanged 4.2 line compares as itself.
    _write(tmp_path, {'app/a.ts': OLD + 'export const more = 1;\n'})
    assert _loosened(tmp_path)[0] == []


def test_deleting_or_loosening_an_old_spelling_is_loosened(tmp_path):
    # The 4.2 line is red until it is rewritten; deleting it instead, or rewriting it looser than its step, loosens
    # the agreement it stated, as deleting or loosening its 4.3 rewrite does.
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/s.ts': SCRIPT, 'app/a.ts': OLD})
    _write(tmp_path, {'app/a.ts': _app('// nothing')})
    texts, lines = _loosened(tmp_path)
    assert sorted(texts) == ['together Item.state Item.note removed', 'writers Item.kind removed']
    assert sorted(line.places for line in lines) == [('app/a.ts:1',), ('app/a.ts:2',)]      # the baseline's 4.2 lines
    # A partner dropped and a writer added in the rewrite.
    _write(tmp_path, {'app/a.ts': _app('// flowguard: together Item.state Item.kind except=app/s.ts:main(app/s.ts fills it)',
                                       '// flowguard: writers Item.kind setState,app/s.ts:main,legacy')})
    assert sorted(_loosened(tmp_path)[0]) == ['Item.note removed from together Item.state', 'legacy added to writers Item.kind']
    # A 4.2 line edited looser is read as its own step says, on the current side too.
    _write(tmp_path, {'app/a.ts': _app('// flowguard: owner Item.state with=Item.note alone=main(app/s.ts fills it),other(too)',
                                       '// flowguard: owner Item.kind writers=setState,main,legacy')})
    assert sorted(_loosened(tmp_path)[0]) == ['except=app/s.ts:other added to together Item.state',
                                              'legacy added to writers Item.kind']


def test_the_old_python_spellings_compare_as_their_rewrite(tmp_path):
    source = '''# flowguard: owner Order.status writers=close with=Order.reason,Order.at
class Order:
    status: str
    reason: str
    at: str


# flowguard: sensor LIMIT
def close(order: Order):
    order.status = "x"
    order.reason = "y"
    order.at = "z"


# flowguard: owner LIMIT
def limit(order: Order):
    return order.status
'''
    _commit(tmp_path, {'app/__init__.py': '', 'app/order.py': source})
    # Edited in the old spelling, it is read as the rewrite each of its lines' red states.
    _write(tmp_path, {'app/order.py': source.replace('with=Order.reason,Order.at', 'with=Order.reason alone=reopen(legacy)')
                      .replace('writers=close', 'writers=close,reopen').replace('# flowguard: sensor LIMIT\n', '')})
    assert sorted(_loosened(tmp_path)[0]) == sorted([
        'Order.at removed from together Order.status', 'except=reopen added to together Order.status',
        'reopen added to writers Order.status',
        'same LIMIT removed from app/order.py:close; same LIMIT still marks 1 function: app/order.py:limit (ref)'])
    # Rewritten as the reds say, nothing is loosened; deleted, each agreement is.
    _write(tmp_path, {'app/order.py': source.replace('# flowguard: owner Order.status writers=close with=Order.reason,Order.at',
                                                     '# flowguard: together Order.status Order.reason,Order.at\n'
                                                     '# flowguard: writers Order.status close')
                      .replace('sensor LIMIT', 'same LIMIT').replace('owner LIMIT', 'same LIMIT ref')})
    assert _loosened(tmp_path)[0] == []
    _write(tmp_path, {'app/order.py': source.replace('# flowguard: owner Order.status writers=close with=Order.reason,Order.at\n', '')
                      .replace('# flowguard: sensor LIMIT\n', '').replace('# flowguard: owner LIMIT\n', '')})
    assert sorted(_loosened(tmp_path)[0]) == sorted([
        'together Order.status Order.reason,Order.at removed', 'writers Order.status removed',
        'same LIMIT removed from app/order.py:close; same LIMIT still marks 0 functions',
        'same LIMIT removed from app/order.py:limit; same LIMIT still marks 0 functions'])


def test_an_old_same_name_spelling_in_js_compares_on_its_function(tmp_path):
    sensor = '// flowguard: sensor LABEL\nexport function label(x: string) { return x; }\n'
    reference = '// flowguard: owner LABEL\nexport function label(x: string) { return x + 1; }\n'
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': _app(label=sensor), 'app/ref.ts': reference})
    current_reference = reference.replace('owner LABEL', 'same LABEL ref')
    _write(tmp_path, {'app/a.ts': _app(), 'app/ref.ts': current_reference})
    assert _loosened(tmp_path)[0] == []
    # The renamed copy keeps its mark and body. The reference loses its mark.
    renamed = sensor.replace('export function label', 'export function other')
    _write(tmp_path, {'app/a.ts': _app(label=renamed),
                      'app/ref.ts': reference.replace('// flowguard: owner LABEL\n', '')})
    assert _loosened(tmp_path)[0] == [
        'same LABEL removed from app/ref.ts:label; same LABEL still marks 1 function: app/a.ts:other']
    # Actual deletion and a renamed mark on a different body still lose the old copy.
    for current_copy, survivors in (
        ('', '1 function: app/ref.ts:label (ref)'),
        (renamed.replace('return x;', 'return x.trim();'), '2 functions: app/a.ts:other, app/ref.ts:label (ref)'),
    ):
        _write(tmp_path, {'app/a.ts': _app(label=current_copy), 'app/ref.ts': current_reference})
        assert _loosened(tmp_path)[0] == [f'same LABEL removed from app/a.ts:label; same LABEL still marks {survivors}']


def test_an_old_spelling_in_a_file_the_change_leaves_alone_still_states_its_agreement(tmp_path):
    # Read at the baseline and now alike, it keeps the partner another file's together drops.
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': _app('// flowguard: owner Item.state with=Item.note'),
                       'app/b.ts': '// flowguard: together Item.state Item.note,Item.kind\nexport const b = 1;\n'})
    _write(tmp_path, {'app/b.ts': '// flowguard: together Item.state Item.kind\nexport const b = 1;\n'})
    assert _loosened(tmp_path)[0] == []
    _write(tmp_path, {'app/b.ts': '// flowguard: together Item.state Item.note\nexport const b = 1;\n'})
    assert _loosened(tmp_path)[0] == ['Item.kind removed from together Item.state']


def test_a_file_moved_without_git_keeps_its_old_spellings(tmp_path):
    old = _app(*OLD.split(chr(10))[:2], label='// flowguard: sensor LABEL\nexport function label(x: string) { return x; }\n')
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/s.ts': SCRIPT, 'app/a.ts': old})
    (tmp_path / 'app/a.ts').rename(tmp_path / 'app/b.ts')
    assert _loosened(tmp_path)[0] == []


def test_moving_a_comment_between_files_or_renaming_a_file_loosens_nothing_and_no_baseline_compares_nothing(tmp_path):
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': BASE})
    _git(tmp_path, 'mv', 'app/a.ts', 'app/b.ts')
    assert _loosened(tmp_path)[0] == []
    # A comment moved to another file means the same functions when it names them by that file's path.
    _write(tmp_path, {'app/b.ts': BODY + LABEL,
                      'app/c.ts': '// flowguard: together Item.state Item.note,Item.kind\n// flowguard: writers Item.note app/b.ts:setState\n'})
    assert _loosened(tmp_path)[0] == []
    _write(tmp_path, {'app/c.ts': 'export const none = 1;\n'})
    assert len(_loosened(tmp_path)[0]) == 2 and _loosened(tmp_path, base=None)[0] == []


def test_a_file_moved_without_git_keeps_its_agreements(tmp_path):
    # Git sees a deleted file and an untracked one; their comments, the same up to the file they name, moved together.
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': BASE})
    (tmp_path / 'app/a.ts').rename(tmp_path / 'app/b.ts')
    _write(tmp_path, {'app/b.ts': (tmp_path / 'app/b.ts').read_text(encoding='utf-8') + 'export const more = 1;\n'})
    assert _loosened(tmp_path)[0] == []


BOOKING = '''class Booking:
    unit_id = None
    employee_id = None


# flowguard: owner Booking.unit_id writers=reserve
# flowguard: owner Booking.employee_id with=Booking.unit_id alone=move(reason)
def reserve(b, u, e):
    b.unit_id = u
    b.employee_id = e


def move(b, u):
    b.unit_id = u
'''


def test_a_renamed_python_file_compares_its_own_and_other_files_positions_by_the_module_they_name(tmp_path):
    # A Python position in another file keeps its path (anchors._position); a renamed file's old spellings are read
    # over the current map, so their own functions are spelled by the new path. Both resolve to the new module.
    _commit(tmp_path, {'pkg/__init__.py': '', 'pkg/old.py': BOOKING})
    _git(tmp_path, 'mv', 'pkg/old.py', 'pkg/new.py')
    assert _loosened(tmp_path)[0] == []
    _write(tmp_path, {'pkg/new.py': BOOKING.replace('owner Booking.unit_id writers=reserve', 'writers Booking.unit_id reserve')
                      .replace('owner Booking.employee_id with=Booking.unit_id alone=move(reason)',
                               'together Booking.employee_id Booking.unit_id except=pkg/new.py:move(reason)')})
    assert _loosened(tmp_path)[0] == []
    _write(tmp_path, {'pkg/new.py': BOOKING.replace('alone=move(reason)', 'alone=move(reason),reserve(also)')})
    assert _loosened(tmp_path)[0] == ['except=reserve added to together Booking.employee_id']
    # The same file moved without Git.
    _git(tmp_path, 'mv', 'pkg/new.py', 'pkg/old.py')
    _write(tmp_path, {'pkg/old.py': BOOKING})
    _git(tmp_path, 'add', 'pkg/old.py')
    (tmp_path / 'pkg/old.py').rename(tmp_path / 'pkg/new.py')
    assert _loosened(tmp_path)[0] == []


def test_a_python_path_position_follows_its_renamed_target_file(tmp_path):
    _commit(tmp_path, {'pkg/__init__.py': '', 'pkg/b.py': 'class Booking:\n    unit_id = None\n\n\ndef reserve(b, u):\n    b.unit_id = u\n',
                       'pkg/a.py': '# flowguard: writers Booking.unit_id pkg/b.py:reserve\nX = 1\n'})
    _git(tmp_path, 'mv', 'pkg/b.py', 'pkg/c.py')
    _write(tmp_path, {'pkg/a.py': '# flowguard: writers Booking.unit_id pkg/c.py:reserve\nX = 1\n'})
    assert _loosened(tmp_path)[0] == []


SAVE = "export async function save(prisma: any) {\n  await prisma.item.update({ where: { id: '1' }, data: { state: '%s' } });\n}\n"


def test_a_comment_moved_to_a_file_with_a_same_named_function_names_another_function(tmp_path):
    # A bare name is the function of the comment's own file (design 4.4): moved beside another save, the agreement
    # lets that save write the field and no longer the first one; a same mark moved so compares another function.
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': '// flowguard: writers Item.state save\n' + SAVE % 'a',
                       'app/b.ts': SAVE % 'b', 'app/ref.ts': '// flowguard: same LABEL ref\nexport function label(x: string) { return x; }\n',
                       'app/c.ts': '// flowguard: same LABEL\n' + 'export function label(x: string) { return x + 1; }\n',
                       'app/d.ts': 'export function label(x: string) { return x + 2; }\n'})
    _write(tmp_path, {'app/a.ts': SAVE % 'a', 'app/b.ts': '// flowguard: writers Item.state save\n' + SAVE % 'b',
                      'app/c.ts': 'export function label(x: string) { return x + 1; }\n',
                      'app/d.ts': '// flowguard: same LABEL\n' + 'export function label(x: string) { return x + 2; }\n'})
    texts, lines = _loosened(tmp_path)
    removal = ('same LABEL removed from app/c.ts:label; same LABEL still marks 2 functions: '
               'app/d.ts:label, app/ref.ts:label (ref)')
    assert sorted(texts) == [removal, 'save added to writers Item.state']
    writer = next(line for line in lines if line.text.startswith('save added'))
    assert writer.places == ('app/b.ts:1',) and writer.name == 'loosened:writer:Item.state:typescript/app/b.ts:save'
    # Moved beside the other save but naming the first one by its path, the agreement means what it meant.
    _write(tmp_path, {'app/b.ts': '// flowguard: writers Item.state app/a.ts:save\n' + SAVE % 'b'})
    assert _loosened(tmp_path)[0] == [removal]


def test_an_exception_moved_with_its_comment_is_loosened_only_when_it_names_another_function(tmp_path):
    together = '// flowguard: together Item.state Item.note except=app/%s.ts:save(old import)\n'
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': together % 'a' + SAVE % 'a', 'app/b.ts': SAVE % 'b'})
    _write(tmp_path, {'app/a.ts': SAVE % 'a', 'app/b.ts': together % 'a' + SAVE % 'b'})
    assert _loosened(tmp_path)[0] == []
    _write(tmp_path, {'app/b.ts': together % 'b' + SAVE % 'b'})
    assert _loosened(tmp_path)[0] == ['except=save added to together Item.state']


def test_the_static_assembly_carries_the_loosened_lines(tmp_path):
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/a.ts': _app('// flowguard: writers Item.note setState')})
    _write(tmp_path, {'app/a.ts': _app('// flowguard: writers Item.note setState,legacy')})
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        found = owners.static_findings(cfg, graph, anchors.collect(graph), 'HEAD')
    assert [(line.kind, line.text) for line in found.lines if line.kind == 'loosened'] == [
        ('loosened', 'legacy added to writers Item.note')]


def test_stored_requests_are_recorded_in_a_project_without_a_catalog(tmp_path):
    root = _commit(tmp_path, {'fees.py': 'def fee():\n    return 2\n'})
    requests.store_request(root, b'Keep the fee at two.', identifier='R1')
    _commit(root)
    baseline = _git(root, 'rev-parse', 'HEAD').strip()
    requests.store_request(root, b'First new decision.', identifier='R2')
    _commit(root)
    requests.store_request(root, b'Second new decision.', identifier='R3')
    _git(root, 'add', '.flowguard/requests')
    requests.store_request(root, b'Third new decision.', identifier='R4')
    _write(root, {'.flowguard/requests/R5.json': '{}'})
    requests.store_request(root, b'Temporary fixture, later retired.', identifier='R6')
    requests.retire_request(root, 'R6')
    (root / '.flowguard/requests/retired/R4.json').mkdir()

    status, output = _static(root, '--base', baseline)
    assert status == 0, output
    compact = [line for line in output.splitlines() if line.startswith('recorded: ')]
    assert len(compact) == 1 and '+1 more:' in compact[0], output
    saved = [line for line in _cli_fixture.last(root).splitlines() if line.startswith('recorded: ')]
    assert saved == [f'recorded: request archive entry R{number} added' for number in (2, 3, 4)], saved


def test_request_only_edit_is_reported_by_pytest_with_a_cold_or_warm_map(tmp_path):
    root = _commit(tmp_path, {'test_fees.py': 'def test_fee():\n    assert 2 > 0\n'})
    baseline = _git(root, 'rev-parse', 'HEAD').strip()
    requests.store_request(root, b'Keep the fee at two.', identifier='R1')
    expected = 'recorded: request archive entry R1 added'
    for _ in range(2):
        result = run_pytest(root, '--flowguard-base', baseline)
        assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
        assert _cli_fixture.block(result).count(expected) == 1, result.stdout


def test_an_already_committed_request_adds_no_recorded_line(tmp_path):
    root = _commit(tmp_path, {'fees.py': 'def fee():\n    return 2\n'})
    requests.store_request(root, b'Keep the fee at two.', identifier='R1')
    _commit(root)
    status, output = _static(root, '--base', 'HEAD')
    assert status == 0 and 'recorded: ' not in output, output


@pytest.mark.parametrize('before,after,text_edit,expected', [
    (False, True, False, 'recorded: rule.fees now applies to every task'),
    (True, False, False, 'loosened: rule.fees no longer applies to every task'),
    (True, False, True, 'loosened: rule.fees no longer applies to every task (text also changed)'),
    (False, True, True, 'impact: rules: rule.fees text changed'),
])
def test_every_task_flip_is_reported_once_in_the_same_catalog_sink(tmp_path, before, after, text_edit, expected):
    def rule(enabled, text):
        return (f'[rule.fees]\ntext = "{text}"\nsource = \'doc fees.md "Keep the same fee."\'\n'
                + ('every_task = true\n' if enabled else ''))

    root = _commit(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["fees.md"]\n',
        'fees.md': 'Keep the same fee.\n',
        'fees.py': 'def fee():\n    return 2\n',
        '.flowguard/rules.toml': rule(before, 'Keep the same fee.'),
    })
    _write(root, {'.flowguard/rules.toml': rule(after, 'Use the same fee.' if text_edit else 'Keep the same fee.')})
    status, output = _static(root, '--all')
    assert status == 0, output
    for report in (output, _cli_fixture.last(root)):
        changes = [line for line in report.splitlines() if line.startswith(('recorded:', 'loosened:', 'impact:'))
                   and 'rule.fees' in line]
        assert len(changes) == 1 and expected in changes[0], report
        if after:
            assert 'every-task block: 1 rule, ' in changes[0] and ' bytes' in changes[0], report
        assert 'smallest governed functions' not in changes[0]


def test_archive_notice_does_not_certify_an_invalid_pair(tmp_path):
    root = _commit(tmp_path, {'fees.py': 'def fee():\n    return 2\n'})
    _write(root, {'.flowguard/requests/R3.json': '{}', '.flowguard/requests/R3.md': 'An unverified draft.'})
    status, output = _static(root, '--base', 'HEAD')
    assert status == 0 and 'recorded: request archive entry R3 added' in output, output
    assert 'owner request R3' not in output and 'An unverified draft.' not in output, output


def test_one_git_listing_for_one_or_fifty_added_requests(tmp_path, monkeypatch):
    root = _commit(tmp_path, {'fees.py': 'def fee():\n    return 2\n'})
    calls = []
    original = requests.git_run

    def counted(root, *arguments):
        calls.append(arguments)
        return original(root, *arguments)

    for first, last in ((1, 1), (2, 50)):
        for number in range(first, last + 1):
            requests.store_request(root, f'Fixture request {number}.'.encode(), identifier=f'R{number:02d}')
        with monkeypatch.context() as context:
            context.setattr(requests, 'git_run', counted)
            assert requests.added_requests(root, 'HEAD') == tuple(f'R{number:02d}' for number in range(1, last + 1))
    assert calls == [('ls-tree', '-z', 'HEAD', '--', '.flowguard/requests/')] * 2
