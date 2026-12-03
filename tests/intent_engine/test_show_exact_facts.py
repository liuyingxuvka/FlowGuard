"""Exact navigation in the same map used by the rest of the public CLI."""

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import _commit, _flowguard, _git, _write


def show(root, query, *flags):
    code, text = _flowguard(root, 'show', query, *flags)
    assert code == 0, text
    return text.splitlines()


def test_exact_constants_fields_and_aliases_precede_word_matches(tmp_path):
    root = _commit(tmp_path, {
        'app/settings.py': '''
            from dataclasses import dataclass
            UI_HINTING = 'full'
            LIMIT_DAYS = 5
            EVENT_RULES = ('usable', 'visible')
            def font_options():
                return UI_HINTING
            def grace(age):
                return age > LIMIT_DAYS
            @dataclass
            class Settings:
                hinting: str = UI_HINTING
                reopen_last: bool = True
        ''',
        'app/other.py': 'LIMIT_DAYS = 7\n',
        'app/consumer.py': 'from app.settings import UI_HINTING, grace as time_limit\n',
        'app/text.py': 'def join_text(): pass\ndef render_ui_text(): pass\n',
        'app/panel.py': 'from app.text import join_text, render_ui_text\n',
        'app/cite.py': 'def citation_text(): pass\n',
        'app/runner.py': 'class Runner: pass\n',
        'app/tasks.py': 'from app.runner import Runner as TaskRunner\n',
    })
    limits = show(root, 'LIMIT_DAYS')
    assert any('app/settings.py:3 = 5' in line for line in limits), limits
    assert any('app/other.py:1 = 7' in line for line in limits), limits
    assert any('2 declarations; values differ' in line for line in limits), limits
    assert any('read by grace (app/settings.py:7)' in line for line in limits), limits
    by_path = show(root, 'app/settings.py:LIMIT_DAYS')
    assert any('app/settings.py:3 LIMIT_DAYS = 5' in line for line in by_path), by_path
    assert not any('copies not searched' in line or 'app/other.py' in line for line in by_path), by_path
    hinting = show(root, 'UI_HINTING')
    assert any('UI_HINTING = \'full\'' in line for line in hinting), hinting
    assert any('font_options' in line and 'read by' in line for line in hinting), hinting
    assert any('Settings.hinting' in line and 'default' in line for line in hinting), hinting
    assert any('Settings.reopen_last' in line and 'default True' in line for line in show(root, 'reopen_last'))
    assert any('EVENT_RULES' in line and 'app/settings.py:4' in line for line in show(root, 'EVENT_RULES'))
    citation = show(root, 'citation_text')
    assert any('app/cite.py:1' in line for line in citation), citation
    assert not any('app.panel:join_text' in line for line in citation), citation
    assert any('exact view: python -m flowguard show app.cite:citation_text' in line for line in citation), citation
    citation = show(root, 'citation_text', '--full')
    header = next(i for i, line in enumerate(citation) if line.startswith('word matches:'))
    assert any('app.panel:join_text' in line for line in citation[header + 1:]), citation
    assert show(root, 'Pane.render')[1].startswith('not on the map:')
    exact = show(root, 'TaskRunner')
    assert any('app.tasks:TaskRunner' in line for line in exact if not line.startswith('word matches:')), exact


def test_exact_schema_details_precede_a_test_getter_and_file_queries_are_scoped(tmp_path):
    root = _commit(tmp_path, {
        'prisma/schema.prisma': 'model EntryLink {\n  id String @id\n  @@map("entry_links")\n}\n',
        'other/schema.prisma': 'model EntryLink {\n  id String @id\n  @@map("entry_links")\n}\n',
        'tests/links.test.ts': "export const fixtures = { get entryLink() { return { id: 'fixture' }; } };\n",
    })
    for query in ('EntryLink', 'entry_links', 'prisma/schema.prisma:EntryLink'):
        lines = show(root, query)
        facts = [line for line in lines[1:] if not line.startswith('Map')]
        assert facts[0].startswith('model EntryLink (table entry_links):'), lines
        if ':' in query:
            assert all('other/schema.prisma' not in line and 'tests/links.test.ts' not in line for line in lines), lines
    assert any('tests/links.test.ts:1' in line for line in show(root, 'tests/links.test.ts:fixtures.entryLink'))


def test_dotted_locations_and_python_helpers_in_test_files_use_the_same_nodes(tmp_path):
    root = _commit(tmp_path, {
        'app/documents/rendering.py': 'def _image_key():\n    return "svg"\n',
        'tests/screenshots/capture_demo.py': 'def capture_demo():\n    return "snapshot"\n',
    })
    dotted = show(root, 'app.documents.rendering._image_key')
    assert '(read as app.documents.rendering:_image_key)' in '\n'.join(dotted), dotted
    assert any('app/documents/rendering.py:1' in line for line in dotted), dotted
    direct = show(root, 'tests/screenshots/capture_demo.py:capture_demo')
    assert any('tests/screenshots/capture_demo.py:1' in line for line in direct), direct
    assert not any(line.startswith('word matches:') for line in direct), direct
    overview = show(root, 'tests/screenshots/capture_demo.py')
    assert any('1 test function' in line for line in overview), overview
    _write(root, {'pyproject.toml': '[tool.flowguard]\nexclude = ["tests/screenshots/**"]\n'})
    for query in ('tests/screenshots/capture_demo.py', 'tests/screenshots/capture_demo.py:capture_demo'):
        assert any('is excluded from the map' in line for line in show(root, query))


def test_string_decisions_and_module_readings_use_only_indexed_places(tmp_path):
    root = _commit(tmp_path, {
        'app/commands.py': '''
            COMMANDS = {'open_folder': 1}
            MENU = ('open_folder', 'close_folder')
            PROTECTED = frozenset({'open_folder'})
            def available(command):
                return command == 'open_folder'
            def dispatch(command):
                if command == 'open_folder':
                    return True
            def unrelated():
                local = {'open_folder': True}
                return 'hidden_message'
            def runtime_label():
                return read_name('ENABLE_STOCK_REFRESH')
        ''',
    })
    matched = show(root, 'open_folder')
    assert any("string 'open_folder': compared at app/commands.py:5 available (command ==)" in line for line in matched), matched
    assert any('key of COMMANDS (app/commands.py:1)' in line for line in matched), matched
    assert any('member of MENU (app/commands.py:2)' in line for line in matched), matched
    assert any('member of PROTECTED (app/commands.py:3)' in line for line in matched), matched
    assert not any('unrelated' in line for line in matched), matched
    assert any('not on the map' in line for line in matched), matched
    unindexed = show(root, 'hidden_message')
    assert not any(line.startswith('string ') for line in unindexed), unindexed
    assert any('other string literals and resource text are not searched' in line for line in unindexed), unindexed
    assert any('argument 1 of read_name in runtime_label (app/commands.py:12)' in line
               for line in show(root, 'ENABLE_STOCK_REFRESH'))


def test_outside_deleted_and_moved_paths_report_their_location(tmp_path):
    root = _commit(tmp_path / 'project', {
        'app/old.py': 'def existing(): return 1\n',
        'app/deleted.py': 'def retired(): return 2\n',
    })
    _write(tmp_path, {'elsewhere/notes.md': 'Private notes\n'})
    assert 'lies outside the project root' in '\n'.join(show(root, '../elsewhere/notes.md'))
    code, text = _flowguard(root, 'new-task')
    assert code == 0, text
    _git(root, 'mv', 'app/old.py', 'app/new.py')
    _git(root, 'rm', 'app/deleted.py')
    assert 'app/old.py moved to app/new.py in this change' in show(root, 'app/old.py')
    assert 'app/deleted.py was deleted since the task start' in show(root, 'app/deleted.py')


def test_finding_id_reads_singular_and_repeated_rows_with_details(tmp_path):
    root = _commit(tmp_path, {'app.py': 'def amount(): return 1\n'})
    cfg = load_config(root)
    first = signals.Line('before', 'copies:amount', text='an earlier duplicate', step='leave it alone', detail=('place A',))
    second = signals.Line('before', 'copies:amount', text='a second duplicate', detail=('place B',))
    unrelated = signals.Line('before', 'copies:elsewhere', text='another finding')
    cache.keep_last(cfg, signals.last_run(
        [first, second, unrelated], 0, scope=cache.STATIC, run='check --static',
        stamp=1720000000, baseline=None, kind='static', title='checked', seconds=0.1))
    lines = show(root, 'copies:amount')
    assert 'before: an earlier duplicate -> leave it alone' in lines and '    place A' in lines, lines
    assert 'before: a second duplicate' in lines and '    place B' in lines, lines
    assert not any('another finding' in line or 'word matches:' in line for line in lines), lines
    missing = show(root, 'copies:nonexistent')
    assert any('finding copies:nonexistent: not in the last run (check --static at ' in line for line in missing), missing


def test_a_spaced_exact_name_beats_import_aliases_and_multiple_fields_are_listed(tmp_path):
    root = _commit(tmp_path, {
        'app/stack.py': 'class ProjectStack:\n    retain_history: bool = True\n\n'
                        'def project_stack(): return ProjectStack()\n',
        'app/other.py': 'class Other:\n    retain_history: bool = False\n',
        'app/view.py': 'from app.stack import ProjectStack as ProjectRecord\n',
    })
    short = show(root, 'project stack')
    assert 'app.stack:ProjectStack app/stack.py:1' in short[1], short
    assert not any('ProjectRecord (app/view.py) ->' in line for line in short), short
    assert not any(line.startswith('app.stack:project_stack ') for line in short), short
    full = show(root, 'project stack', '--full')
    words = next(i for i, line in enumerate(full) if line.startswith('word matches:'))
    assert 'ProjectRecord (app/view.py) ->' in '\n'.join(full[words:]), full
    assert 'app.stack:project_stack app/stack.py:4' in full[words + 1:], full
    fields = show(root, 'retain_history')
    assert 'fields named retain_history:' in fields, fields
    assert any('ProjectStack.retain_history (app/stack.py:2, default True)' in line for line in fields), fields
    assert any('Other.retain_history (app/other.py:2, default False)' in line for line in fields), fields


def test_a_file_qualified_constant_does_not_list_a_same_named_foreign_declaration(tmp_path):
    root = _commit(tmp_path, {
        'app/limits.ts': 'export const LIMIT_MS = 60;\n',
        'app/alternate.ts': 'export const LIMIT_MS = 120;\n',
    })
    lines = show(root, 'app/limits.ts:LIMIT_MS')
    assert 'const LIMIT_MS = 60 (app/limits.ts:1)' in lines, lines
    assert not any('alternate.ts' in line for line in lines), lines
