"""Python read, write and call facts agree on the receiver a source expression proves."""

from contextlib import closing

from flowguard.structure import build
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


DOMAIN = '''
    class Draft:
        ready: bool = False

        def set_ready(self):
            self.ready = True

        def send_packet(self):
            return self.ready

        def get(self):
            return self.ready

    class Board:
        draft: Draft

        def current(self) -> Draft:
            return self.draft

    def make_draft() -> Draft:
        return Draft()
'''


def test_writes_use_annotation_paths_copy_aliases_and_return_types(tmp_path):
    root = _commit(tmp_path, {
        'app/domain.py': DOMAIN,
        'app/work.py': '''
            from copy import deepcopy as copied
            from typing import Any
            from app.domain import Board, Draft, make_draft

            def outer(board: Board):
                def finish():
                    board.draft.ready = True
                def hidden(board):
                    board.draft.ready = True
                return finish, hidden

            def alias(board: Board):
                draft = board.draft
                draft.ready = True

            def chained(board: Board):
                board.current().ready = True

            def duplicate(draft: Draft):
                copied(draft).ready = True

            def factory():
                make_draft().ready = True

            def unknown(draft: Any):
                draft.ready = True

            def keyed(drafts, key):
                drafts[key].ready = True

            def dictionary():
                row = {}
                row['ready'] = True
        ''',
    })
    with closing(build(root)) as graph:
        rows = graph.writes('Draft.ready', by_name=True)
        resolved = {row['function'] for row in rows if row['how'] == 'attribute'}
        unknown = {row['function'] for row in rows if row['how'] == 'name'}
        assert {'outer.finish', 'alias', 'chained', 'duplicate', 'factory'} <= resolved, rows
        assert {'outer.hidden', 'unknown', 'keyed'} <= unknown, rows
        assert not unknown & resolved
        assert all(row.get('owner') == 'app.domain' for row in rows if row['function'] in resolved), rows
    code, shown = _flowguard(root, 'show', 'Draft.ready')
    assert code == 0 and 'writes matched by field name only' in shown and 'untyped writes not counted' in shown, shown


def test_calls_resolve_imported_quoted_typed_aliases_and_tuple_injection(tmp_path):
    root = _commit(tmp_path, {
        'app/domain.py': DOMAIN,
        'elsewhere/domain.py': 'class Draft:\n    def send_packet(self): return False\n',
        'app/work.py': '''
            from typing import Any, TYPE_CHECKING
            from app.domain import Draft
            import app.domain as named
            if TYPE_CHECKING:
                from app.domain import Draft as Later

            def typed(draft: Draft):
                return draft.send_packet()

            def quoted(draft: 'Later'):
                return draft.send_packet()

            def alias(draft: Draft):
                chosen = draft
                return chosen.send_packet()

            def module_alias():
                owner = named.Draft
                return owner.send_packet(None)

            def unknown(item: Any):
                return item.send_packet()

            class Observer:
                def __init__(self, draft: Draft, other):
                    self.draft, self.other = draft, other
                def flush(self):
                    return self.draft.send_packet()
        ''',
    })
    with closing(build(root)) as graph:
        calls = graph.resolved_calls()[1]
        expected = {f'app.work:{value}' for value in ('typed', 'quoted', 'alias', 'module_alias', 'Observer.flush')}
        assert expected <= calls.get('app.domain:Draft.send_packet', set()), calls
        assert 'app.work:unknown' not in calls.get('app.domain:Draft.send_packet', ()), calls
        assert expected.isdisjoint(calls.get('elsewhere.domain:Draft.send_packet', ())), calls
    code, shown = _flowguard(root, 'show', 'app.domain:Draft.send_packet', '--full')
    assert code == 0 and '1 more call matches by name only' in shown and 'matched by name only' in shown and 'unknown' in shown, shown


def test_an_attribute_inferred_outside_init_is_resolved_only_if_all_assignments_agree(tmp_path):
    root = _commit(tmp_path, {
        'app/domain.py': DOMAIN,
        'app/work.py': '''
            from app.domain import Draft

            class Alternative:
                def send_packet(self): return False

            class Consistent:
                def prepare(self): self.draft = Draft()
                def replace(self): self.draft = Draft()
                def flush(self): return self.draft.send_packet()

            class Ambiguous:
                def prepare(self): self.draft = Draft()
                def replace(self): self.draft = Alternative()
                def flush(self): return self.draft.send_packet()
        ''',
    })
    with closing(build(root)) as graph:
        callers = graph.resolved_calls()[1]
        resolved = callers.get('app.domain:Draft.send_packet', set())
        assert 'app.work:Consistent.flush' in resolved, callers
        assert 'app.work:Ambiguous.flush' not in resolved, callers
        assert 'app.work:Ambiguous.flush' not in callers.get('app.work:Alternative.send_packet', ()), callers


def test_type_check_arguments_are_references_and_positive_and_narrowing_is_local(tmp_path):
    root = _commit(tmp_path, {'app.py': '''
        class Draft:
            def __init__(self): self.ready = False
            def send_packet(self): return self.ready

        def checks(item):
            return isinstance(item, Draft) or issubclass(type(item), Draft)

        def creates():
            return Draft()

        def narrowed(item):
            if isinstance(item, Draft) and item.ready:
                item.send_packet()
            return item.send_packet()
    '''})
    with closing(build(root)) as graph:
        callers = graph.resolved_calls()[1]
        assert callers.get('app:Draft.__init__') == {'app:creates'}, callers
        assert callers.get('app:Draft.send_packet') == {'app:narrowed'}, callers
        assert any(row['function'] == 'narrowed' for row in graph.field_reads('Draft.ready'))
        unknown_calls = graph.python_name_calls('app:Draft.send_packet')
        assert len(unknown_calls) == 1 and unknown_calls[0]['node'] == 'app:narrowed', unknown_calls


def test_name_only_call_site_is_shown_even_when_no_edge_can_be_resolved(tmp_path):
    root = _commit(tmp_path, {
        'app/domain.py': DOMAIN,
        'app/work.py': 'def dispatch(draft):\n    return draft.send_packet()\ndef look(draft):\n    return draft.get()\n',
    })
    code, shown = _flowguard(root, 'show', 'app.domain:Draft.send_packet')
    assert code == 0 and '1 call matches by name only (receiver not resolved)' in shown, shown
    assert 'app/work.py:2 dispatch (draft.send_packet)' in shown, shown
    code, common = _flowguard(root, 'show', 'app.domain:Draft.get')
    assert code == 0 and 'matches by name only (receiver not resolved)' not in common, common


def test_old_name_only_writers_remain_before_and_dictionary_keys_remain_unheld(tmp_path):
    marked = DOMAIN.replace('        ready: bool = False',
                            '        # flowguard: writers Draft.ready Draft.set_ready\n        ready: bool = False')
    root = _commit(tmp_path, {
        'app/domain.py': marked,
        'app/work.py': 'def prior(draft):\n    draft.ready = False\n',
    })
    _write(root, {'app/work.py': '''
        def prior(draft):
            draft.ready = True
        def export():
            row = {}
            row['ready'] = True
    '''})
    code, shown = _flowguard(root, 'check', '--static', '--base', 'HEAD', '--all')
    assert code == 0 and 'before: writers Draft.ready' in shown and 'red: writers Draft.ready' not in shown, shown
    _, shown = _flowguard(root, 'show', 'Draft.ready')
    assert 'writes matched by field name only (a writers agreement holds them)' in shown, shown
    assert 'matched by field name only (not held)' in shown and 'export' in shown, shown


def test_a_resolved_receiver_connects_moved_writes_and_marked_documentation(tmp_path):
    root = _commit(tmp_path, {
        'app/domain.py': DOMAIN,
        'app/work.py': 'from app.domain import Draft\n\ndef mark(draft: Draft):\n    draft.ready = True\n',
        'docs/work.md': '# Work\n\n<!-- flowguard: about app/work.py -->\nMarks drafts as ready.\n',
    })
    _write(root, {'app/work.py': 'from app.domain import Draft\n\ndef mark(draft: Draft):\n    draft.set_ready()\n'})
    code, shown = _flowguard(root, 'check', '--static', '--base', 'HEAD', '--all')
    assert code == 0 and 'moved to Draft.set_ready' in shown and 'no longer writes Draft.ready' not in shown, shown
    _commit(root, message='Delegate the update')
    _write(root, {'app/domain.py': DOMAIN.replace('self.ready = True', 'self.ready = False')})
    code, shown = _flowguard(root, 'check', '--static', '--base', 'HEAD', '--all')
    assert code == 0, shown
    assert 'impact: mark of work.py, which work.md:3 describes, calls Draft.set_ready (edited)' in shown, shown
