"""Round 27 report witnesses at the existing producers and saved-run views."""
from tests.intent_engine._cli_fixture import report_slot
from dataclasses import replace
from types import SimpleNamespace

from flowguard.intent import cli, docs, health, signals
from tests.intent_engine import _cli_fixture
from tests.intent_engine.test_deliver import entry, issue
from tests.intent_engine.test_static_check import _commit, _static, _write


BEFORE = 'there at task start; yours to change if your task is about it'


def test_held_and_copies_before_lines_group_the_members_but_keep_their_places():
    held = replace(issue('writers:Project.dirty', 'writers', ('a:f', 'project.py:f'), ('b:f', 'edit.py:f')),
                   held='Project.dirty has no writers agreement and 2 files write it')
    copies = issue('copies:_literal', 'copies', ('a:f', 'a.py:_literal'), ('b:f', 'b.py:_literal'))
    lines, _ = signals.deliver([held, copies], touched_functions={'a:f'}, touched_files=(), everything=True)
    assert len(lines) == 2, lines
    assert lines[0].text == 'Project.dirty has no writers agreement and 2 files write it (project.py, edit.py); so at task start'
    assert lines[0].step == 'fix a:f'
    assert 'differed from b.py:_literal at task start' in lines[1].text
    assert lines[1].places == ('a.py:_literal', 'b.py:_literal')
    ordinary, _ = signals.deliver([copies], touched_functions={'a:f'}, touched_files=())
    assert len(ordinary) == 1 and ordinary[0].step == BEFORE
    assert 'this change edits f' in ordinary[0].detail
    assert signals.deliver([copies], touched_functions={'a:other'}, touched_files={'a.py'}) == ([], 0)


def test_saved_run_attributes_a_flowguard_red_and_counts_ignore_entries_and_locations():
    old = issue('delete:x', 'delete', ('a:f', 'src/a.py:f'), ('b:f', 'src/b.py:f'))
    _, ignored = signals.deliver([old], touched_functions=(), touched_files=(), known=[entry('k', 'ignore', 'delete:x')])
    red = signals.Line('red', 'pair:A>B', 'a:f', 'finding', places=('src/a.py:f',))
    run = signals.last_run([red], ignored, scope='repo', run='pytest', stamp=1, baseline='a', kind='task',
                           title='title', seconds=1, tests=_cli_fixture.single_test_outcome(),
                           pytest=dict(exit=1, failed=0, errors=0, stopped='', flowguard_red=True))
    shown = cli._run_lines(run)
    assert 'pytest: exit 1 (FlowGuard red; 0 tests failed)' in shown
    assert '    at src/a.py:f' in shown
    assert 'ignored: 1 entry (2 members) (act = "ignore")' in shown
    pure_test = dict(run, tests=_cli_fixture.single_test_outcome('failed'),
                     pytest=dict(exit=1, failed=1, errors=0, stopped=''))
    assert 'pytest: exit 1, 1 failed' in cli._run_lines(pure_test)
    unrelated = dict(run, pytest=dict(exit=1, failed=0, errors=0, stopped=''))
    assert 'pytest: exit 1, 0 failed' in cli._run_lines(unrelated)


def test_brief_keeps_multiple_writers_separate_from_open_structure_issues(monkeypatch):
    from flowguard.intent import cache
    member = ('a:f', 'src/a.py:f')
    writers = replace(issue('writers:Controller.dialog', 'writers', member), rank=6, short='write Controller.dialog')
    delete = replace(issue('delete:person', 'delete', member), short='delete Person')
    summary = health.summary([writers], 0, 0)
    monkeypatch.setattr(cache, 'structure_summary', lambda cfg: summary)
    assert health.brief_content(None) == ([
        '1 field has multiple writers and no writer agreement: Controller.dialog (last check; check --static --all lists each)'], '')
    summary = health.summary([writers, delete], 0, 0)
    lines, records = health.brief_content(None)
    assert not records
    assert any('highest severity: delete Person' in line and 'Controller.dialog' not in line for line in lines), lines
    assert any('Controller.dialog' in line and 'highest severity' not in line for line in lines), lines


def test_linked_document_follows_only_the_described_function_calling_changed_code(monkeypatch):
    files = {'app:edit': 'app.py', 'api:before': 'api.py', 'helper:after': 'helper.py'}
    graph = SimpleNamespace(resolved_calls=lambda: ({'app:edit': ['helper:after']}, {'app:edit': ['api:before']}))
    monkeypatch.setattr(docs, '_file_of', lambda graph, node: files[node])
    assert docs._linked(graph, {'app:edit'}) == {'api:before': ('calls', 'app:edit', 'api.py')}


def test_impact_cap_keeps_the_added_and_removed_field_names():
    line = ('impact: Runner.execute_with_unrelated_parameters now writes Runner.unrelated, Runner.task_id; '
            'no longer writes Runner.operation; Runner.unrelated: 0 other writers (no writers agreement), '
            '1 reader (untyped reads not counted) -> check them for this change only (python -m flowguard show Runner.unrelated)')
    actual = signals._cap(line)
    assert len(actual) <= signals.WIDTH, actual
    assert 'now writes Runner.unrelated, Runner.task_id' in actual, actual
    assert 'no longer writes Runner.operation' in actual, actual


def test_fields_share_a_line_per_field_and_a_new_class_keeps_individual_details(tmp_path):
    _commit(tmp_path, {'observer.py': 'class Observer:\n    pass\n'})
    _write(tmp_path, {'observer.py': '''
        class Observer:
            def __init__(self):
                self.pending = False
            def poll(self):
                self.pending = True
            def commit(self):
                self.pending = False
            def finish(self):
                self.result = 1
            def read(self):
                return self.pending
    '''})
    code, output = _static(tmp_path)
    report = _cli_fixture.block(output)
    compact = [line for line in report[1:] if line.startswith('impact:')]
    assert code == 0 and '2 impact' in report[0] and len(compact) == 1, output
    assert compact[0].endswith('+1 more: python -m flowguard show --last'), output
    shown = _cli_fixture.last(tmp_path)
    impact = [line for line in shown.splitlines() if line.startswith('impact:')]
    assert len(impact) == 2, shown
    assert any('Observer.pending is newly written by __init__, poll, commit (observer.py); 3 writers, 1 reader' in line
               for line in impact), impact
    assert any('now writes Observer.result' in line for line in impact), impact
    for detail in ('at observer.py:2 Observer.__init__', 'at observer.py:4 Observer.poll', 'at observer.py:6 Observer.commit'):
        assert detail in shown, shown

    _write(tmp_path, {'dialog.py': '''
        class NewDialog:
            def edit(self):
                self.begin = 1
                self.end = 2
    '''})
    code, output = _static(tmp_path, '--all')
    impact = [line for line in output.splitlines() if line.startswith('impact:') and 'NewDialog' in line]
    assert code == 0 and impact == ['impact: NewDialog is new and writes 2 fields (dialog.py)'], output
    shown = _cli_fixture.last(tmp_path)
    assert 'NewDialog.edit now writes NewDialog.begin at dialog.py:' in shown, shown
    assert 'NewDialog.edit now writes NewDialog.end at dialog.py:' in shown, shown


def test_saved_location_falls_back_to_the_mapped_function_definition(tmp_path):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    _commit(tmp_path, {'src/person.ts': 'export function update() { return 1; }\n'})
    assert _static(tmp_path)[0] == 0
    cfg = load_config(tmp_path)
    run = report_slot(cfg, cache.STATIC)
    line = dict(kind='impact', name='impact:position', function='typescript/src/person.ts:update',
                text='update emits a position', step='', places=[], detail=[])
    cache.keep_last(cfg, dict(run, lines=[line]))
    assert '    at src/person.ts:1 update' in _cli_fixture.last(tmp_path).splitlines()

    path = cfg.cache / 'map.sqlite'
    corrupt = b'not a SQLite database'
    path.write_bytes(corrupt)
    shown = _cli_fixture.last(tmp_path).splitlines()
    assert 'impact: update emits a position' in shown, shown
    assert '    at src/person.ts:1 update' not in shown, shown
    diagnostic = '.flowguard/cache/map.sqlite: saved report locations could not be read: file is not a database'
    assert sum(line.startswith(diagnostic) for line in shown) == 1, shown
    assert report_slot(cfg, cache.STATIC)['lines'] == [line]
    assert path.read_bytes() == corrupt
