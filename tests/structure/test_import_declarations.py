"""Declaration policy consumes source facts, including unused aliased stdlib imports."""
from contextlib import closing
import sqlite3

import pytest

from flowguard.structure import build
from flowguard.structure import store


def test_declarations_include_external_aliases_and_keep_typing_distinct(tmp_path):
    (tmp_path / 'app.py').write_text(
        'from typing import TYPE_CHECKING\n'
        'from contextlib import suppress as quiet\n'
        'from warnings import filterwarnings as hush\n'
        'if TYPE_CHECKING:\n'
        '    from warnings import warn\n'
        'def f():\n'
        '    import os as system\n'
        'raise RuntimeError("must never import this source")\n')
    with closing(build(tmp_path, workers=1)) as graph:
        links = list(graph.imports())
        rows = list(graph.imports(declarations=True))
        assert all(row['kind'] != 'import-declaration' for row in links)
        assert {(row['module'], row['name'], row['line'], row['typing']) for row in rows} == {
            ('typing', 'TYPE_CHECKING', 1, False), ('contextlib', 'suppress', 2, False),
            ('warnings', 'filterwarnings', 3, False), ('warnings', 'warn', 5, True),
            ('os', '', 7, False)}
        assert all(row['prov'] == 'source' and row['file'] == 'app.py' for row in rows)


def test_changed_declarations_replace_old_source_facts(tmp_path):
    path = tmp_path / 'app.py'
    path.write_text('from warnings import filterwarnings as hush\n')
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.imports(declarations=True)[0]['name'] == 'filterwarnings'
    path.write_text('from contextlib import suppress as quiet\n')
    with closing(build(tmp_path, workers=1)) as graph:
        rows = graph.imports(declarations=True)
        assert [(row['module'], row['name']) for row in rows] == [('contextlib', 'suppress')]


def test_indexed_declarations_keep_their_order_fields_and_link_updates(tmp_path):
    root = tmp_path / 'project'
    root.mkdir()
    provider = root / 'settings.ts'
    provider.write_text('export const CAP = 3;\nexport const BASE = 9;\nexport function read() { return CAP; }\n',
                        encoding='utf-8')
    consumer = root / 'app.ts'
    consumer.write_text("import { CAP as limit, CAP as backup, BASE as stable } from './settings';\n"
                        "import { read as inspect } from './settings';\n"
                        "import { thing } from 'external';\n", encoding='utf-8')
    (root / 'bad.ts').write_text('const = ;\n', encoding='utf-8')
    (root / 'legacy.C').write_text('#include "compat.h"\n', encoding='utf-8')
    (root / 'using.cs').write_text('using Tool = Example.Tool;\n', encoding='utf-8')
    (root / 'app.py').write_text('import os\n', encoding='utf-8')
    database = tmp_path / 'map.sqlite'
    target = 'typescript/settings.ts'
    with closing(build(root, database, workers=1)) as graph:
        def only_declarations(operation, table, column, *_):
            if operation == sqlite3.SQLITE_READ and table == 'file' and column == 'data':
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        graph.con.set_authorizer(only_declarations)
        ts = graph.imports(declarations=True, language='typescript')
        assert [(row['alias'], row['dst']) for row in ts] == [
            ('limit', target), ('backup', target), ('stable', target), ('inspect', target), ('thing', 'external')]
        assert ts[-1]['resolved'] is None and 'resolved_name' not in ts[-1]
        assert ts[0]['resolved'] == target and 'resolved_name' not in ts[0]
        assert ts[-2]['resolved_name'] == target + ':read'
        assert list(graph.named_import_aliases(target, {'CAP'})) == [('app.ts', 'limit'), ('app.ts', 'backup')]
        old_limit = graph.con.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 2)
        try:
            assert list(graph.named_import_aliases(target, {'CAP', 'BASE', 'unused'})) == [
                ('app.ts', 'limit'), ('app.ts', 'backup'), ('app.ts', 'stable')]
        finally:
            graph.con.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, old_limit)
        [python_row] = graph.imports(declarations=True, language='python')
        assert 'alias' not in python_row and 'language' not in python_row
        [cpp_row] = graph.imports(declarations=True, language='cpp')
        assert cpp_row['kind'] == 'include' and 'end_column' not in cpp_row
        assert graph.imports(declarations=True, language='csharp')[0]['alias'] == 'Tool'
        assert not graph.query_coverage()['complete']  # A parse error remains visible with no declaration row.

    provider.unlink()
    with closing(build(root, database, workers=1)) as incremental, \
            closing(build(root, tmp_path / 'full.sqlite', workers=1)) as full:
        assert incremental.imports(declarations=True) == full.imports(declarations=True)
        assert incremental.imports() == full.imports()
        assert incremental.query_coverage() == full.query_coverage()
        [unresolved, *_] = incremental.imports(declarations=True, language='typescript')
        assert unresolved['dst'] == './settings' and unresolved['resolved'] is None
        assert list(incremental.named_import_aliases(target, {'CAP'})) == []

    consumer.unlink()
    with closing(build(root, database, workers=1)) as graph:
        assert not graph.imports(declarations=True, language='typescript')


def test_import_index_backfill_is_atomic_and_reuses_old_facts(tmp_path, monkeypatch):
    (tmp_path / 'app.py').write_text('from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import os\n')
    with closing(build(tmp_path, workers=1)) as graph:
        database = graph.path
        rows = graph.imports(declarations=True)
        generation = graph.stats['build']
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('DROP TABLE import_declaration')  # Compatible map before declaration indexing.

    insert = store._insert_imports

    def fail_after_writing(connection, files):
        insert(connection, files)
        raise sqlite3.OperationalError('forced declaration backfill failure')

    with monkeypatch.context() as temporary:
        temporary.setattr(store, '_insert_imports', fail_after_writing)
        with pytest.raises(store.MapCacheError, match='forced declaration backfill failure'):
            build(tmp_path, workers=1)
    with closing(sqlite3.connect(database)) as connection:
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='import_declaration'").fetchone()

    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.stats['parsed'] == graph.stats['linked'] == 0
        assert graph.stats['build'] == generation
        assert graph.imports(declarations=True) == rows


def test_definition_expressions_are_source_calls_in_the_outer_scope(tmp_path):
    (tmp_path / 'app.py').write_text(
        'import pytest as p\nimport warnings as w\n'
        '@p.mark.filterwarnings("ignore")\n'
        'def test_x(value=w.filterwarnings("ignore")):\n    pass\n')
    with closing(build(tmp_path, workers=1)) as graph:
        calls = {(row['resolved'], row['node'], row['line']) for row in graph.calls()}
        assert ('pytest.mark.filterwarnings', 'app', 3) in calls
        assert ('warnings.filterwarnings', 'app', 4) in calls
        assert not graph.edges('app:test_x', kind='calls')


def test_symbol_reads_and_unknown_assignment_targets_are_explicit_opt_in(tmp_path):
    (tmp_path / 'app.py').write_text(
        'import pytest as p\n'
        'deferred = p.skip\n'
        'also = deferred\n'
        'collect_ignore = ["test_other.py"]\n'
        'literal_none = None\n')
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.calls() == []
        reads = graph.calls(include_reads=True)
        assert any(row['resolved'] == 'pytest.skip' and row['read'] and row['line'] == 2 for row in reads)
        assert any(row['resolved'] == 'pytest.skip' and row['read'] and row['line'] == 3 for row in reads)
        assert [(row['field'], row['value']) for row in graph.assignments()] == [('app:literal_none', None)]
        unknown = {row['field']: row for row in graph.assignments(include_unknown=True) if not row['literal']}
        assert 'app:collect_ignore' in unknown and unknown['app:collect_ignore']['value'] is None
        assert not unknown['app:collect_ignore']['unresolved']


def test_old_reader_cache_reparses_unchanged_source_before_new_fact_queries(tmp_path):
    (tmp_path / 'app.py').write_text('import pytest\nlater = pytest.skip\n')
    with closing(build(tmp_path, workers=1)) as graph:
        database = graph.path
    # Simulate the old reader's persisted facts, not a source edit or cache deletion.
    with sqlite3.connect(database) as connection:
        data = store.unpack(connection.execute('SELECT data FROM file').fetchone()[0])
        data.pop('symbol_reads')
        connection.execute('UPDATE file SET data=?', (store.pack(data),))
        connection.execute("UPDATE meta SET v='reader-before-source-reads' WHERE k='reader_digest'")
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.stats['parsed'] == 1
        assert any(row['resolved'] == 'pytest.skip' and row.get('read')
                   for row in graph.calls(include_reads=True))
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.stats['parsed'] == 0
        assert graph.con.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
