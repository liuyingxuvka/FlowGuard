"""SQLite storage of the map and its incremental build (C-1).

A build verifies the source bytes, re-extracts only files whose bytes changed (or whose module
name changed), and re-links only those files, the files that import them (two levels through a
package `__init__`), files whose missing imports a new module may now satisfy, and files whose
guessed calls name a short name that was added or removed. Edges carry a provenance: `resolved`
(1.x `discover._resolve` through imports), `guessed` (an attribute call linked only because one
function in the repository has that name) or `observed` (added by a tracer). A vanished id is kept
in `gone` with its fingerprint, so `moved()` can propose where it went; nothing is re-pointed. The files are
parsed with no lock held; the write lock is taken only to write (`build`), so parallel runs wait for a write alone.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import sqlite3
import stat
import sys
import time
import zlib
from array import array
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

from flowguard.map.common import CACHE_RELDIR, CACHE_TIMEOUT, DEFAULT_IGNORE, MapError, begin_write, cache_dir, \
    content_digest, in_test_directory, is_test_file, matches_any, read_source, timed_step
from flowguard.map.discover import _class_ref, _constructor_calls, _injected_classes, _resolve, _resolve_injected, _scope_imports
from flowguard.map.inventory import list_files
from . import analysis as fgs
from . import decide, roots as rootmod
from .extract import extract, syntax_tree
from .receivers import ReceiverTypes
from .roots import syspath_entries
from .paths import project_files
from .readers.registry import ECMA, language_for, module_name, OTHER_SOURCE, retired_source

FORMAT = "flowguard-map-6"
PART_PATH_INDEX = 'CREATE INDEX IF NOT EXISTS part_path ON part(path)'
FILE_MODULE_INDEX = 'CREATE INDEX IF NOT EXISTS file_module ON file(module)'
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS root(path TEXT PRIMARY KEY, how TEXT, rank INT);
CREATE TABLE IF NOT EXISTS file(path TEXT PRIMARY KEY, sha TEXT, module TEXT, names TEXT, is_test INT,
  parse_error TEXT, loc INT, build INT, syspath TEXT, data BLOB, physical_lines INT);
CREATE TABLE IF NOT EXISTS node(nid INTEGER PRIMARY KEY, id TEXT UNIQUE, file TEXT, module TEXT, qual TEXT,
  short TEXT, kind TEXT, cls TEXT, line INT, end_line INT, sig TEXT, doc TEXT, fp TEXT, shape BLOB, size INT,
  effects TEXT, raw BLOB, build INT);
CREATE INDEX IF NOT EXISTS node_file ON node(file);
CREATE INDEX IF NOT EXISTS node_fp ON node(fp);
CREATE INDEX IF NOT EXISTS node_short ON node(short);
CREATE INDEX IF NOT EXISTS node_module ON node(module, kind);
CREATE TABLE IF NOT EXISTS edge(src TEXT, dst TEXT, kind TEXT, prov TEXT, file TEXT, line INT);
CREATE INDEX IF NOT EXISTS edge_src ON edge(src);
CREATE INDEX IF NOT EXISTS edge_dst ON edge(dst);
CREATE INDEX IF NOT EXISTS edge_file ON edge(file);
CREATE TABLE IF NOT EXISTS site(node TEXT, line INT, field TEXT, op TEXT, const TEXT, value TEXT, vkind TEXT,
  identity TEXT, leads TEXT, neg INT, pred TEXT, file TEXT, sigs TEXT);
CREATE INDEX IF NOT EXISTS site_node ON site(node);
CREATE INDEX IF NOT EXISTS site_identity ON site(identity);
CREATE INDEX IF NOT EXISTS site_file ON site(file);
CREATE TABLE IF NOT EXISTS key(node TEXT, kind TEXT, value TEXT, line INT, file TEXT);
CREATE INDEX IF NOT EXISTS key_kv ON key(kind, value);
CREATE INDEX IF NOT EXISTS key_file ON key(file);
CREATE TABLE IF NOT EXISTS tok(tid INTEGER PRIMARY KEY, tok TEXT UNIQUE, kind TEXT);
CREATE TABLE IF NOT EXISTS post(tid INT, nid INT, PRIMARY KEY(tid, nid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS post_nid ON post(nid);
CREATE TABLE IF NOT EXISTS unres(node TEXT, last TEXT, file TEXT, line INT, spelling TEXT);
CREATE INDEX IF NOT EXISTS unres_last ON unres(last);
CREATE INDEX IF NOT EXISTS unres_file ON unres(file);
CREATE TABLE IF NOT EXISTS gone(id TEXT, fp TEXT, kind TEXT, shape BLOB, file TEXT, sig TEXT, build INT, readers TEXT);
CREATE INDEX IF NOT EXISTS gone_id ON gone(id);
CREATE TABLE IF NOT EXISTS delta(build INT, id TEXT, change TEXT, old_fp TEXT, new_fp TEXT, old_sig TEXT,
  new_sig TEXT, file TEXT);
CREATE INDEX IF NOT EXISTS delta_file ON delta(file, build);
CREATE TABLE IF NOT EXISTS part(kind TEXT, path TEXT, data BLOB, PRIMARY KEY(kind, path)) WITHOUT ROWID;
"""
IMPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS import_declaration(file TEXT, line INT, dst TEXT, ordinal INT,
  kind TEXT, name TEXT, alias TEXT, data TEXT, PRIMARY KEY(file, line, dst, ordinal)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS import_declaration_target ON import_declaration(dst, kind, name);
"""
GUESS_MIN = 4                                       # fgmap: a short name of more than 3 letters, not COMMON
SKETCH = 4                                          # shape postings per node (the smallest 3-gram hashes)


def pack(obj) -> bytes:
    return zlib.compress(json.dumps(obj, separators=(",", ":")).encode(), 1)


def unpack(blob):
    return json.loads(zlib.decompress(blob)) if blob else {}


def _declaration_rows(file, module, facts):
    # Keep source emission order for declarations with the same file, line and target.
    for declaration in facts.get('dependencies', ()):
        yield dict(declaration, src=module, dst=declaration.get('resolved') or declaration['module'],
                   node=module, file=file, prov='source', language=facts.get('language'))
    for typing, group in ((False, facts.get('lines_all', {})), (True, facts.get('typing', {}))):
        for identity, lines in group.items():
            imported, _, name = identity.partition(':')
            for line in lines:
                yield dict(src=module, dst=identity, node=module, file=file, line=line, kind='import-declaration',
                           prov='source', module=imported, name=name, typing=typing)


def _insert_imports(con, files):
    con.executemany('INSERT INTO import_declaration VALUES(?,?,?,?,?,?,?,?)', (
        (file, row['line'], row['dst'], ordinal, row['kind'], row.get('name'), row.get('alias') or None,
         json.dumps(row, separators=(',', ':')))
        for file, module, facts in files for ordinal, row in enumerate(_declaration_rows(file, module, facts))))


def save_imports(con, file, module, facts):
    """Replace a file's source declarations in the same transaction as its final facts."""
    con.execute('DELETE FROM import_declaration WHERE file=?', (file,))
    _insert_imports(con, ((file, module, facts),))


def import_declarations(con):
    return (json.loads(data) for (data,) in con.execute(
        'SELECT data FROM import_declaration ORDER BY file,line,dst,ordinal'))


def named_import_aliases(con, target, names):
    """Alias projections for the changed module, in declaration order."""
    rows = _select_in(con, "SELECT file,line,ordinal,alias FROM import_declaration WHERE dst=? AND kind='import' "
                      'AND name IN ({bindings}) AND alias IS NOT NULL', sorted(names), leading=(target,))
    return ((file, alias) for file, _, _, alias in sorted(rows, key=lambda row: row[:3]))


def save_facts(con, path: str, facts: dict, *, lookups=()) -> None:
    """A file's stored facts: the whole record in `file.data`, and each kind once more in `part`.

    A query that needs one or two kinds of every file (languages, anchors, writes) reads those parts
    instead of unpacking every file's whole record. Derived parts index the record: `facts.imports`
    is the `imports` of the `facts` kind, `assignments.fields` the fields its assignments write,
    `assignments.writes` the assignment rows `MapHandle.writes` reads (every row of a Python record, the
    member assignments with a field of a JS/TS one) and `syntax_calls.unresolved` [node, file, text, hidden, line] of
    each JS/TS syntax call the linker left unresolved, a JSX element aside (what `MapHandle.call_index` resolves
    by name), `hidden` saying whether a parameter or a local name hides the call's first name at the call itself (a
    `for (const x of ...)` variable only in its loop). `syntax_calls.this` and `assignments.member_dispatch`
    hold the sparse receiver contexts and binding changes needed to resolve member calls. A derived part with nothing in it is not stored; a reader
    reads its absence as empty."""
    con.execute("UPDATE file SET data=? WHERE path=?", (pack(facts), path))
    con.execute("DELETE FROM part WHERE path=?", (path,))
    rows = [(kind, path, pack(value)) for kind, value in facts.items()]
    if lookups:
        # The existing (kind, path) index also serves as the reverse index of local module probes.
        present = pack(True)
        rows.extend((lookup, path, present) for lookup in sorted(lookups))
    if isinstance(facts.get("facts"), dict) and "imports" in facts["facts"]:
        rows.append(("facts.imports", path, pack(facts["facts"]["imports"])))
    language = facts.get("language", "python")
    if facts.get("assignments"):
        fields = {row.get("field") for row in facts["assignments"]}
        rows.append(("assignments.fields", path, pack(sorted(fields - {None}) + ([None] if None in fields else []))))
        written = facts["assignments"] if language == "python" else \
            [row for row in facts["assignments"] if row.get("form") == "member" and row.get("field")] if language in ECMA else []
        if written:
            rows.append(("assignments.writes", path, pack(written)))
    if language in ECMA:
        unresolved = [[call["node"], call["file"], call["text"], call.get("member_hidden", False), call["line"]]
                      for call in facts.get("syntax_calls", ()) if not (call.get("resolved") or call.get("kind") == "jsx-element")]
        if unresolved:
            rows.append(("syntax_calls.unresolved", path, pack(unresolved)))
        lexical_this = [[call["node"], call["line"], call["text"], *call["this_holder"]]
                        for call in facts.get("syntax_calls", ()) if call.get("this_holder")]
        if lexical_this:
            rows.append(("syntax_calls.this", path, pack(lexical_this)))
        declarations = [row['target'] for row in facts.get('assignments', ()) if row['form'] == 'declarator' and ':' not in row['node']]
        rebound = [row['target'] for row in facts.get('assignments', ())
                   if row.get('binding_mutation') and not row.get('local_binding_mutation')]
        changed = [row['member_mutation'] for row in facts.get('assignments', ()) if row.get('member_mutation')]
        if declarations or rebound or changed:
            rows.append(("assignments.member_dispatch", path, pack(dict(declarations=declarations, rebound=rebound, changed=changed))))
    con.executemany("INSERT INTO part VALUES(?,?,?)", rows)


def _select_in(con, sql, values, *, clock=None, phase='', leading=()):
    """Bind each distinct value once, below the connection's variable limit."""
    values = tuple(dict.fromkeys(values))
    limit = con.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
    size = min(500, limit - max(1, len(leading)))
    if values and size < 1:
        raise sqlite3.OperationalError(f'{phase}: SQLite variable limit {limit} leaves no room for one binding')
    for start in range(0, len(values), max(size, 1)):
        batch = values[start:start + size]
        if clock is not None:
            clock['phase'] = f'{phase} ({len(batch)} SQL bindings, limit {limit})'
        yield from con.execute(sql.format(bindings=','.join('?' * len(batch))), (*leading, *batch))


def parts(con, kinds) -> dict:
    """{kind: {path: value}} of the stored parts of these kinds; a file without a kind has no entry."""
    found = {kind: {} for kind in kinds}
    for kind, path, blob in _select_in(con, "SELECT kind, path, data FROM part WHERE kind IN ({bindings})", found):
        found[kind][path] = unpack(blob)
    return found


def shape_blob(values: list[int]) -> bytes:
    return array("I", values).tobytes()


def shape_list(blob) -> list[int]:
    a = array("I")
    a.frombytes(blob or b"")
    return list(a)


SCHEMA_NAMES = frozenset(re.findall(r'CREATE (?:TABLE|INDEX) IF NOT EXISTS (\w+)', SCHEMA))


def format_of(con, database='main'):
    """The cache's recorded format, or None for a new SQLite file."""
    tables = con.execute(f"SELECT name FROM {database}.sqlite_master WHERE type='table'").fetchall()
    if ('meta',) not in tables:
        return 'unrecorded' if tables else None
    row = con.execute(f"SELECT v FROM {database}.meta WHERE k='format'").fetchone()
    if not row:
        return 'unrecorded'
    return row[0] if isinstance(row[0], str) else repr(row[0])


def build_schema(con, schema, version, database='main'):
    """Install one cache schema in the caller's write transaction."""
    for sql in schema.split(';'):
        if sql.strip():
            con.execute(re.sub(r'(CREATE (?:TABLE|INDEX) IF NOT EXISTS )(\w+)', rf'\g<1>{database}.\2', sql, count=1))
    con.execute(f"INSERT INTO {database}.meta VALUES('format',?)", (version,))


def reset_schema(con, schema, version, database='main'):
    """Discard a stale cache schema without committing until its replacement is complete."""
    for kind, name in con.execute(f"SELECT type, name FROM {database}.sqlite_master "
                                  "WHERE type IN ('table','view') AND name NOT GLOB 'sqlite_*'").fetchall():
        quoted = '"' + name.replace('"', '""') + '"'
        con.execute(f'DROP {kind} {database}.{quoted}')
    build_schema(con, schema, version, database)


def _ready(con):
    return format_of(con) == FORMAT and SCHEMA_NAMES <= {
        name for (name,) in con.execute('SELECT name FROM sqlite_master')}


def _ensure_access_paths(con, *, ecma):
    """Add optional access paths to a compatible map without discarding the stored graph."""
    def paths():
        return {name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE name IN "
                                                "('file_module', 'part_path', 'import_declaration', 'import_declaration_target')")}

    required = {'file_module', 'import_declaration', 'import_declaration_target'}
    if ecma:
        required.add('part_path')
    if required <= paths():
        return
    with con:
        begin_write(con)
        before = paths()
        con.execute(FILE_MODULE_INDEX)
        if ecma:
            con.execute(PART_PATH_INDEX)
        for sql in IMPORT_SCHEMA.split(';'):
            if sql.strip():
                con.execute(sql)
        if 'import_declaration' not in before:
            rows = con.execute('SELECT path,module,data FROM file')
            _insert_imports(con, ((file, module, unpack(data)) for file, module, data in rows))


class MapCacheError(MapError):
    """A cache operation refused with the original error and its filesystem context."""

    def __init__(self, path, action, error, *, refusal=''):
        relative = CACHE_RELDIR / path.name
        name = relative.as_posix() if path.parts[-len(relative.parts):] == relative.parts else path.as_posix()
        self.path = path
        self.corrupt = getattr(error, 'sqlite_errorcode', None) == sqlite3.SQLITE_NOTADB
        message = f'{name}: {action}: {error}; {_cache_space(path)}'
        if refusal:
            message += f'; {refusal}'
        super().__init__(message)


def _cache_space(path):
    """Report the current cache size and the free space on the filesystem that would hold it."""
    folder = next((parent for parent in path.parents if parent.is_dir()), path.parent)
    try:
        size = path.stat().st_size if path.is_file() else 0
        free = shutil.disk_usage(folder).free
    except OSError as error:
        return f'cache size or free space unavailable: {error}'
    return f'{size} bytes; {free} bytes free on its filesystem ({free // 1_000_000} MB)'


def connect(path: Path) -> sqlite3.Connection:
    """SQLite owns serialization and rollback; a failed cache read is never an empty map. A cache that holds the
    schema and its format row opens without a lock. A new cache gets its schema. A cache of a different version
    is rebuilt with all its source facts by `build`. A project's `.flowguard/cache` is made through `common.cache_dir`,
    so its `*` .gitignore is there from the
    first command that opens the map (`new-task` included); any other folder is only made."""
    phase = 'open connection'
    try:
        with ExitStack() as cleanup:
            if path.parent.parts[-2:] == CACHE_RELDIR.parts:
                cache_dir(path.parent.parent.parent)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(path, timeout=CACHE_TIMEOUT)
            cleanup.callback(con.close)
            con.execute('PRAGMA journal_mode=DELETE')
            con.execute('PRAGMA synchronous=FULL')
            phase = 'read schema'
            if format_of(con) is None:
                phase = 'initialize schema'
                with con:
                    begin_write(con)
                    if format_of(con) is None:
                        build_schema(con, SCHEMA + IMPORT_SCHEMA, FORMAT)
            cleanup.pop_all()
    except (sqlite3.DatabaseError, OSError) as error:
        raise MapCacheError(path, f'SQLite cache could not be opened ({phase})', error,
                            refusal='no cache result was accepted') from error
    return con


def cache_format(path):
    """A read-only format probe. An unreadable database is an error, never a new cache."""
    from contextlib import closing
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=CACHE_TIMEOUT)) as con:
            return format_of(con)
    except sqlite3.DatabaseError as error:
        raise MapCacheError(path, 'cache format could not be read', error) from error


class UnreadableConfig(ValueError):
    """A pyproject.toml FlowGuard cannot read: its bytes are no UTF-8 text or no TOML, or its `tool` table, tool
    section or a key a reader reads has another TOML type than FlowGuard reads (`FLOWGUARD_KEYS` of [tool.flowguard],
    the reader's own of another section). Its text names the file, the project's own `pyproject.toml`, a package's own
    below it (`pkg/pyproject.toml`, `project_config(path=)`) or a baseline commit's `baseline pyproject.toml`
    (`project_config(data=)`), and what is wrong in the decoder's or the parser's own words (`baseline pyproject.toml
    does not parse: Invalid statement (at line 4, column 1)`) or as the key and the type found, the type it needs in
    parentheses (`baseline pyproject.toml: tool.flowguard.exclude is an integer (not an array of strings)`): the block's
    line sums a reason up by its head before a parenthesis, which keeps the key and the type found for every key."""


class RemovedConfigKey(UnreadableConfig):
    """A previously valid setting in an active pyproject.toml that needs migration."""


_HOLDS = {'a table': lambda value: type(value) is dict, 'a string': lambda value: type(value) is str,
          'an integer': lambda value: type(value) is int, 'an array': lambda value: type(value) is list,
          'an array of strings': lambda value: type(value) is list and all(type(item) is str for item in value),
          'a string or an array': lambda value: type(value) in (str, list)}
_ABSENT = object()      # a dotted key the file does not hold (`_wrong_type`)
# The keys [tool.flowguard] takes and the TOML type of each; their readers check what a value of that type may be
# (`load_config`: positive screen_lines, a skip policy's names, the ledger's keys; `archived`, `propagate_names`).
FLOWGUARD_KEYS = {'roots': 'an array of strings', 'intent': 'a string', 'exclude': 'an array of strings',
                  'authority_docs': 'an array of strings', 'screen_lines': 'an integer',
                  'skip_policy': 'a string', 'ledger': 'a table', 'propagate': 'an array of strings',
                  'archives': 'an array of strings'}
_HISTORICAL_FLOWGUARD_KEYS = {**FLOWGUARD_KEYS, 'check_lines': 'an integer'}


def _toml_type(value) -> str:
    """The TOML type of a value tomllib read, as a line names it (`an integer`, `a table`)."""
    import datetime
    return {bool: 'a boolean', int: 'an integer', float: 'a float', str: 'a string', list: 'an array', dict: 'a table',
            datetime.datetime: 'a date-time', datetime.date: 'a date', datetime.time: 'a time'}[type(value)]


def _wrong_type(document: dict, section: str, keys) -> str:
    """What of a parsed pyproject.toml has another TOML type than FlowGuard reads, the first in the file's order: its
    `tool` table, the table `tool.<section>`, and for [tool.flowguard] each of the keys and types in `keys` it
    holds: `tool.flowguard.exclude is an integer (not an array of strings)`, an array's item that is no string by its
    position, `tool.flowguard.exclude[1] is an integer (not a string)`; for another section `keys` maps each dotted key
    its reader reads to the type it reads (`{'ini_options': 'a table', 'ini_options.pythonpath': 'a string or an
    array'}`), judged in that order where every table above it is a table; '' when each has its type."""
    tool = document.get('tool', {})
    found = [('tool', tool, 'a table')]
    if type(tool) is dict:
        settings = tool.get(section, {})
        found.append((f'tool.{section}', settings, 'a table'))
        if section == 'flowguard' and type(settings) is dict:
            found += [(f'tool.flowguard.{key}', value, keys[key]) for key, value in settings.items()
                      if key in keys]
        elif type(settings) is dict and isinstance(keys, dict):
            for key, expected in keys.items():
                value, parts = settings, key.split('.')
                for part in parts:
                    value = value.get(part, _ABSENT) if type(value) is dict else _ABSENT
                if value is not _ABSENT:
                    found.append((f'tool.{section}.{key}', value, expected))
    for key, value, expected in found:
        if not _HOLDS[expected](value):
            if expected == 'an array of strings' and type(value) is list:
                index, item = next((index, item) for index, item in enumerate(value) if type(item) is not str)
                return f'{key}[{index}] is {_toml_type(item)} (not a string)'
            return f'{key} is {_toml_type(value)} (not {expected})'
    return ''


def project_config(root: Path, *, section='flowguard', data=None, keys=None, path='pyproject.toml') -> dict:
    """Read a tool section from the project's existing TOML (`path`, relative to `root`: its own pyproject.toml, or a
    package's own below it, `pkg/pyproject.toml`, as the map's import roots read it, `roots.config_roots`), or from
    `data`, the bytes of a pyproject.toml as a baseline commit holds it (b'' for none). What a reader reads must be
    readable and of its type, nothing else: its `tool` table and tool section, and of [tool.flowguard] the `keys` it
    reads (every key of FLOWGUARD_KEYS when None, as `load_config` reads the section; a reader of the baseline names
    its own, `Change.newly_excluded` `exclude`), of another section the dotted keys `keys` maps to their types
    (`_wrong_type`); the section it returns holds only those keys (of a dotted key, its first part). Bytes that do not
    decode or parse, or a value of another type, raise UnreadableConfig, whose text names the file (`path`, or
    `baseline pyproject.toml` for `data`) with what is wrong; a key the reader does not read is not judged, so a wrong
    one there never stops it. An active reader of a retired setting gets RemovedConfigKey and a migration step.
    Historical reads keep the old value and check its old type when requested. A file that cannot be opened raises
    its OSError."""
    return _project_sections(root, path, {section: keys}, data=data)[section]


def _project_sections(root, path, sections, *, data=None):
    """Check related tables against one read of the file, without sharing across calls."""
    import tomllib
    subject = 'baseline pyproject.toml'
    if data is None:
        subject, path = path, Path(root) / path
        if not path.exists() and not path.is_symlink():
            return {section: {} for section in sections}
    try:
        document = tomllib.loads(data.decode('utf-8-sig') if data is not None else path.read_text(encoding='utf-8-sig'))
    except UnicodeDecodeError as error:
        raise UnreadableConfig(f'{subject} is no UTF-8 text: {error}') from error
    except tomllib.TOMLDecodeError as error:
        raise UnreadableConfig(f'{subject} does not parse: {error}') from error
    return {name: _section(document, subject, name, keys, historical=data is not None)
            for name, keys in sections.items()}


def _section(document, subject, section, keys, *, historical):
    if section == 'flowguard':
        types = FLOWGUARD_KEYS if not historical else _HISTORICAL_FLOWGUARD_KEYS
        judged = types if keys is None else {key: types[key] for key in keys if key in types}
    else:
        judged = keys if keys is not None else {}
    if problem := _wrong_type(document, section, judged):
        raise UnreadableConfig(f'{subject}: {problem}')
    settings = document.get('tool', {}).get(section, {})
    read = None if keys is None else {key.partition('.')[0] for key in keys}
    if section == 'flowguard' and not historical and 'check_lines' in settings and (read is None or 'check_lines' in read):
        raise RemovedConfigKey(f'{subject}: unknown key check_lines was removed in 8.0 -> remove the key, rerun the '
                               'check, then use python -m flowguard show --last --full to see all findings')
    return settings if read is None else {key: value for key, value in settings.items() if key in read}


_READER_SOURCE_FILES = {
    'python': ('map/inventory.py', 'map/discovery_syntax.py', 'structure/extract.py', 'structure/analysis.py',
               'structure/query.py', 'structure/roots.py', 'structure/receivers.py', 'structure/readers/sql.py',
               'intent/anchor_syntax.py', 'intent/cells.py'),
    'ecma': ('structure/readers/ecma.py', 'structure/readers/sql.py', 'structure/analysis.py',
             'intent/anchor_syntax.py', 'intent/cells.py'),
    'prisma': ('structure/readers/prisma.py',),
    'sql': ('structure/readers/sql.py',),
}
_LINK_SOURCE_FILES = ('structure/store.py', 'structure/readers/link.py', 'structure/readers/context.py',
                      'structure/readers/registry.py', 'structure/analysis.py', 'structure/query.py',
                      'structure/roots.py', 'structure/paths.py', 'structure/decide.py', 'structure/features.py',
                      'structure/receivers.py', 'map/common.py', 'map/inventory.py', 'map/discover.py')


def _reader_identity(value):
    return content_digest(Path(__file__), data=json.dumps(value, sort_keys=True, separators=(',', ':')).encode())


def _reader_code(languages):
    """Version the actual extraction owners and the separate graph linker."""
    package = Path(__file__).resolve().parents[1]
    read = {}

    def sources(paths):
        for path in paths:
            if path not in read:
                read[path] = content_digest(package / path)
        return [(path, read[path]) for path in paths]

    per_language = {}
    native = ('map/common.py', 'structure/readers/registry.py')
    foreign = (*native, 'structure/readers/common.py')
    for language in sorted(languages):
        owner = 'ecma' if language in ECMA else language
        shared = native if language == 'python' else foreign
        per_language[language] = sources((*shared, *_READER_SOURCE_FILES[owner]))
    return per_language, sources(_LINK_SOURCE_FILES)


def reader_digest(root=None, *, paths=None):
    """Reader and linker identities, including actual project context when it is available."""
    if root is not None:
        files = mapped(root, list_files(root) if paths is None else paths)
        manifest, _ = _reader_manifest(root, [path for path in files if language_for(path)])
        return _reader_identity(manifest)
    from .readers.registry import SUFFIXES
    return _reader_identity((FORMAT, sys.version, _reader_code(set(SUFFIXES.values()))))


def _reader_manifest(root, paths):
    from .readers.context import TypeScriptConfigs, reader_contexts
    languages = {language_for(path) for path in paths}
    readers, link = _reader_code(languages)
    contexts = reader_contexts(root, languages)
    typescript = TypeScriptConfigs(root)
    directories = {posixpath.dirname(path): path for path in paths if language_for(path) in ECMA}
    resolution = {}
    for path in directories.values():
        selected = typescript.inputs(path)
        if selected['path']:
            # The nearest config for a surviving directory is fixed by the set of selected paths.
            # Adding another directory under the same config changes no existing resolution.
            resolution[selected['path']] = selected['digest']
    manifest = {
        'source': {language: _reader_identity((FORMAT, code, contexts[language])) for language, code in readers.items()},
        'link': _reader_identity((FORMAT, link, resolution)),
    }
    return manifest, typescript


def source_reader_digest(root, language):
    """The active reader for a historical language absent from the current file set."""
    from .readers.context import reader_contexts
    readers, _ = _reader_code({language})
    return _reader_identity((FORMAT, readers[language], reader_contexts(root, {language})[language]))


def stored_readers(con):
    identity = dict(con.execute("SELECT k,v FROM meta WHERE k IN ('reader_digest','reader_parts')"))
    digest = identity.get('reader_digest')
    if 'reader_parts' not in identity:
        return digest, None
    return digest, _verified_reader_parts(identity['reader_parts'], digest)


@lru_cache(maxsize=8)
def _verified_reader_parts(document, digest):
    parts = json.loads(document)
    if (isinstance(parts, dict) and isinstance(parts.get('source'), dict) and isinstance(parts.get('link'), str)
            and _reader_identity(parts) == digest):
        return parts
    return None


class Linker:
    """Name resolution for one build: every module name, the 1.x resolver's inputs, constant envs."""

    def __init__(self, con, root: Path, file_names: dict, every: dict, root_dirs: list[str], multi=None,
                 syspath=None, root_diagnostics=None, typescript_configs=None):
        self.con, self.root = con, root
        self.typescript_configs = typescript_configs
        self.root_diagnostics = root_diagnostics if root_diagnostics is not None else []
        self.primary = {f: ns[0][0] for f, ns in file_names.items()}
        self.mod_to_path = {n: f for f, ns in file_names.items() for n, _ in ns}
        self.every = every
        self.multi = multi or {}                     # a module name several files can have, by root
        self.syspath = {f: [d for _, d in v] for f, v in (syspath or {}).items() if v}
        self.root_dirs = root_dirs
        self.namespaces = {".".join(n.split(".")[:i]) for n in list(every) + list(self.mod_to_path)
                           for i in range(1, n.count(".") + 1)} - set(every) - set(self.mod_to_path)
        self.py_paths = tuple(sorted(file_names))
        self.tops = {n.split(".")[0] for n in every} | {n.split(".")[0] for n in self.mod_to_path}
        self._data, self._own = {}, {}
        self._stored_import_bindings = {}
        self.index = {}
        self.short = {}
        for file, qual, kind, cls in con.execute(
                "SELECT file, qual, kind, cls FROM node WHERE kind IN ('function','method','class')"):
            if language_for(file) != 'python':
                continue
            if kind != "class":
                self.index.setdefault(file, {})[qual] = {"class": cls}
                last = qual.rsplit(".", 1)[-1]
                self.short.setdefault(last, set()).add(f"{self.primary.get(file, '?')}:{qual}")
        self.tids = {}
        self.resolve_errors = []                     # 1.x _resolve recursion on self-referring constructors
        self.consts = {i for (i,) in con.execute("SELECT id FROM node WHERE kind='const'")}
        self.names = {}
        self._external: dict = {}
        self._envp: dict = {}
        self._suffix = None
        self.injected = None
        self._receivers = None
        self._classes = None

    def _receiver_name(self, ident):
        module, _, qual = ident.partition(':')
        return self.canon(module, qual)

    def typed_calls(self, data):
        """The Python method IDs proved by typed receivers in this file, indexed by call spelling."""
        hints = [row for row in data.get('syntax_calls', ()) if row.get('receiver')]
        if not hints:
            return {}
        if self._receivers is None:
            self._classes = {name for (name,) in self.con.execute("SELECT id FROM node WHERE kind='class'")}
            records = parts(self.con, ('field_types',))['field_types'].values()
            self._receivers = ReceiverTypes(({'field_types': fields} for fields in records),
                                            self._receiver_name, self._classes.__contains__)
        resolved = {}
        for row in hints:
            owner = self._receivers.resolve(*row['receiver'])
            if owner is False:
                resolved[id(row)] = False
            if not owner:
                continue
            module, _, qual = owner.partition(':')
            path = self.mod_to_path.get(module) or self.every.get(module)
            target = qual + '.' + row['member']
            if target in self.index.get(path, {}):
                resolved[id(row)] = f'{self.primary[path]}:{target}'
        return resolved

    def data(self, path: str) -> dict:
        if path not in self._data:
            row = self.con.execute("SELECT data FROM file WHERE path=?", (path,)).fetchone()
            self._data[path] = unpack(row[0]) if row else {}
        return self._data[path]

    def facts(self):
        linker = self

        class View(dict):
            """Facts loaded on first use; `get` loads too (1.x `_resolve` calls facts.get(path, {}), and a
            plain dict.get would make an edge depend on which files an earlier link happened to load)."""
            def __missing__(self, path):
                value = linker.data(path).get("facts") or {"functions": {}, "classes": [], "imports": {}, "instances": {}}
                self[path] = value
                return value

            def get(self, path, default=None):
                return self[path] if path in linker.primary else default
        return View()

    def choose(self, name: str, importer: str, want: str = "") -> str:
        """The file an ambiguous module name means for one importer: the one that binds the imported name,
        then the one under a directory the importer puts on sys.path (latest insert first), then the one
        whose root holds the importer (deepest), then the one in the importer's own directory."""
        files = list(dict.fromkeys(self.multi[name]))
        if want:
            binding = [f for f in files if self.binds(f, want)]
            if len(binding) == 1:
                return binding[0]
            files = binding or files
        rel = name.replace(".", "/")

        def root_of(f):
            for tail in (rel + ".py", rel + "/__init__.py"):
                if f == tail:
                    return ""
                if f.endswith("/" + tail):
                    return f[:-len(tail) - 1]
            return None
        roots = {f: root_of(f) for f in files}
        for d in reversed(self.syspath.get(importer, [])):
            hit = [f for f in files if roots[f] == d]
            if hit:
                return hit[0]
        under = [f for f in files if roots[f] is not None and (roots[f] == "" or importer.startswith(roots[f] + "/"))]
        if under:
            return max(under, key=lambda f: len(roots[f]))
        here = posixpath.dirname(importer)
        return next((f for f in files if roots[f] == here), self.mod_to_path.get(name) or self.every.get(name) or files[0])

    def binds(self, f: str, name: str) -> bool:
        """Does file f bind `name` by itself: a module-level name, a lazy export, or a submodule of its package."""
        d = self.data(f)
        if name in d.get("bound", []) or name in d.get("lazy", {}):
            return True
        if f == "__init__.py" or f.endswith("/__init__.py"):
            base = posixpath.dirname(f)
            return any(posixpath.join(base, name + tail) in self.primary for tail in (".py", "/__init__.py"))
        return False

    def exact(self, name: str, importer: str, want: str = "") -> str | None:
        """The file a module name means exactly (no prefix fallback), or None. An ambiguous name is chosen
        per importer (`choose`), with `want` the name a `from` import takes from it."""
        if name in self.multi:
            return self.choose(name, importer, want)
        if name in self.mod_to_path:
            return self.mod_to_path[name]
        if name in self.every:
            return self.every[name]
        here = posixpath.dirname(importer)
        if posixpath.join(here, "__init__.py") not in self.primary:
            rel = name.replace(".", "/")
            for cand in (posixpath.join(here, rel + ".py"), posixpath.join(here, rel, "__init__.py")):
                if cand in self.primary:
                    return cand
        return None

    def envp(self, ident: str | None) -> list:
        """The name-carrying parameters of a getenv wrapper (extract.env_reads), or []."""
        if not ident:
            return []
        if ident not in self._envp:
            row = self.con.execute("SELECT raw FROM node WHERE id=?", (ident,)).fetchone()
            self._envp[ident] = (unpack(row[0]).get("envp", []) if row and row[0] else [])
        return self._envp[ident]

    def external(self, top: str) -> bool:
        """Should local inference abstain because this name is external or the environment cannot answer?"""
        if top not in self._external:
            self._external[top] = bool(rootmod.installed_tops({top}, self.root, diagnostics=self.root_diagnostics))
        return self._external[top]

    def by_suffix(self, mod: str, importer: str, want: str = "") -> str | None:
        """The repository file an import names when no import root reaches it, by file path: a module of
        that dotted path in the importer's directory (pytest and scripts put it on sys.path), else under one
        of the importer's parent directories (the deepest), else the only such file in the repository. With
        `want`, the file must bind that name (or have it as a submodule). None when nothing or several files
        fit equally, and for a top-level name the interpreter finds outside the repository."""
        if not mod or self.external(mod.split(".")[0]):
            return None
        if self._suffix is None:
            self._suffix = {}
            for path in self.py_paths:
                parts = path[:-3].split("/")
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                for i in range(len(parts)):
                    self._suffix.setdefault(".".join(parts[i:]), []).append(path)
        files = [f for f in self._suffix.get(mod, []) if f != importer and (not want or self.binds(f, want))]
        if not files:
            return None
        rel = mod.replace(".", "/")

        def base(f):                                  # the directory that would have to be on sys.path
            tail = f[:-len("/__init__.py")] if f.endswith("/__init__.py") else f[:-3]
            if tail == rel:
                return ""
            return tail[:-len(rel) - 1] if tail.endswith("/" + rel) else None
        here = posixpath.dirname(importer)
        under = [(len(b), f) for f in files if (b := base(f)) is not None and (b == "" or here == b or
                                                                             here.startswith(b + "/"))]
        if under:
            best = max(n for n, _ in under)
            top = [f for n, f in under if n == best]
            return top[0] if len(top) == 1 else None
        return files[0] if len(files) == 1 else None

    def relative(self, importer: str, level: int, module: str, name: str) -> tuple[str, str] | None:
        """(file, module name as the map knows it) of a relative import resolved against the importer's
        directory, for a relative import that no package name anchors."""
        d = posixpath.dirname(importer)
        for _ in range(level - 1):
            d = posixpath.dirname(d)
        rel = posixpath.join(d, module.replace(".", "/")) if module else d
        if module:
            for cand in (rel + ".py", rel + "/__init__.py"):
                if cand in self.primary and self.binds(cand, name):
                    return cand, self.primary[cand]
            for cand in (rel + "/" + name + ".py", rel + "/" + name + "/__init__.py"):
                if cand in self.primary:
                    return cand, self.primary[cand]
            return None
        for cand in (posixpath.join(rel, name + ".py"), posixpath.join(rel, name, "__init__.py")):
            if cand in self.primary:
                return cand, self.primary[cand]
        init = posixpath.join(rel, "__init__.py") if rel else "__init__.py"
        if init in self.primary and self.binds(init, name):
            return init, self.primary[init]
        return None

    def is_module(self, name: str) -> bool:
        return name in self.mod_to_path or name in self.every

    def _import_bindings(self, path):
        # A file being linked can already have its imports normalized in memory.
        # Otherwise its small projection avoids unpacking unrelated file facts.
        if path not in self._data:
            if path in self._stored_import_bindings:
                return self._stored_import_bindings[path]
            row = self.con.execute("SELECT kind,data FROM part WHERE kind IN ('facts.imports','facts') AND path=? "
                                   'ORDER BY kind DESC LIMIT 1', (path,)).fetchone()
            if row is not None:
                kind, encoded = row
                bindings = unpack(encoded)
                if kind == 'facts':
                    bindings = (bindings or {}).get('imports', {})
                self._stored_import_bindings[path] = bindings
                return bindings
        return (self.data(path).get("facts") or {}).get("imports", {})

    def canon(self, mod: str, name: str, depth: int = 0) -> str | None:
        """`module:NAME` of a constant reached as mod.name, through submodules and re-exports."""
        parts = name.split(".")
        while len(parts) > 1 and self.is_module(f"{mod}.{parts[0]}"):
            mod, parts = f"{mod}.{parts[0]}", parts[1:]
        if len(parts) == 1 and self.is_module(f"{mod}.{parts[0]}"):
            return None
        path = self.mod_to_path.get(mod) or self.every.get(mod)
        dotted = ".".join(parts)
        if path is None:
            return f"{mod}:{dotted}"
        primary = self.primary[path]
        if f"{primary}:{dotted}" in self.consts or f"{primary}:{parts[0]}" in self.consts or depth >= 3:
            return f"{primary}:{dotted}"
        binding = self._import_bindings(path).get(parts[0])
        rest = ".".join(parts[1:])
        if binding and ":" in binding:
            m2, _, n2 = binding.partition(":")
            return self.canon(m2, n2 + (f".{rest}" if rest else ""), depth + 1)
        if binding and rest:
            return self.canon(binding, rest, depth + 1)
        return f"{primary}:{dotted}"

    def own_env(self, module: str) -> dict:
        if module not in self._own:
            path = self.mod_to_path.get(module) or self.every.get(module)
            rows = self.con.execute("SELECT qual, sig FROM node WHERE file=? AND kind='const' ORDER BY line",
                                    (path,)).fetchall() if path else []
            self._own[module] = decide.own_env(rows)
        return self._own[module]


def _is_test(rel: str) -> bool:
    return is_test_file(rel) or rel.endswith("conftest.py")


def _test_support(path):
    return in_test_directory(path) or Path(path).name == 'conftest.py'


def _ambiguous_test_filename(path):
    """Only refine a filename heuristic. Preserve explicit roles and test support."""
    return path.endswith('.py') and _is_test(path) and not _test_support(path)


def _test_roles(root, files):
    """Only a Python filename outside test support folders needs disambiguating."""
    tests = {f for f in files if _is_test(f)}
    ambiguous = {f for f in tests if _ambiguous_test_filename(f)}
    if ambiguous:
        from flowguard.intent.config import Config
        from flowguard.intent.deps import collection_rules
        _, collected = collection_rules(Config(root))
        tests.difference_update(f for f in ambiguous if not collected(f, include_support=True))
    return tests


@timed_step('map build')
def build(root, db_path=None, *, roots=None, force=False, workers=None, _retired_paths=None, _source_bytes=None) -> dict:
    """Commit one complete map build, or leave the last complete build unchanged.

    The write lock is held only while a build writes. The files are read and planned against the map as it is, in
    one read transaction, and those that changed are parsed into memory with no transaction open; a map that already
    holds these files takes no write lock at all. Under BEGIN IMMEDIATE the files are read and planned once more
    against the map as it is then (`_build`): a file another process wrote with these bytes in the meantime is left
    as it is, a file whose bytes changed since the parse is parsed again there, and the rest is written from memory.
    So a parallel FlowGuard run waits for this build's write, not for its parse (R85), and the map is what one build
    at the moment of the write gives. Optional private outputs take retired paths and requested source bytes
    from the accepted read of the working tree, without adding either to the map or the stats."""
    t0 = time.perf_counter()
    root = Path(root).resolve()
    db_path = Path(db_path) if db_path else root / '.flowguard/cache/map.sqlite'
    con = connect(db_path)
    try:
        from ..intent import cache
        memo = dict(syspath={}, installed={}, retired_paths=() if _retired_paths is not None else None,
                    source_bytes=dict.fromkeys(_source_bytes) if _source_bytes is not None else None)
        ready, clock = {}, dict(start=t0, phase='plan build')
        stats, previous_format = None, None
        if _ready(con):
            clock['phase'] = 'plan build'
            stats = _prepare(con, root, roots, force, workers, memo, ready, clock)
        if stats is None:
            with con:
                clock['phase'] = 'acquire build write lock'
                con.execute('ATTACH DATABASE ? AS task', (str(cache.task_path(db_path)),))
                begin_write(con)
                clock['locked'] = time.perf_counter()
                clock['phase'] = 'prepare map and task cache schemas'
                cache.ready_task(con, 'task')
                if not _ready(con):
                    before = format_of(con)
                    clock['phase'] = f'rebuild schema from {before}'
                    reset_schema(con, SCHEMA + IMPORT_SCHEMA, FORMAT)
                    if before not in (None, FORMAT):
                        previous_format = before
                        cache.put_meta(con, 'map_rebuild_notice', before, database='task')
                con.execute(FILE_MODULE_INDEX)
                if 'workers' not in clock:
                    clock.update(workers=0, planned=clock['locked'], parsed=clock['locked'])
                stats = _build(con, root, roots, force, workers, memo, ready, clock)
                prepared = time.perf_counter()
                clock['phase'] = 'commit build'
        committed = time.perf_counter()
    except sqlite3.DatabaseError as error:
        raise MapCacheError(db_path, f'SQLite cache build failed at {clock["phase"]}', error,
                            refusal='no partial build was accepted') from error
    finally:
        con.close()
    stats['seconds'] = round(committed - t0, 3)
    if previous_format is not None:
        stats['previous_format'] = previous_format
    if 'phases' in stats:
        stats['phases']['commit'] = round(committed - prepared, 3)
    if _retired_paths is not None:
        _retired_paths[:] = memo['retired_paths']
    if _source_bytes is not None:
        _source_bytes.update(memo['source_bytes'])
    return stats


def ignored(root, config=None):
    """The patterns of the paths a map of `root` never reads: FlowGuard's defaults and `[tool.flowguard] exclude`,
    of the project's pyproject.toml or of `config`, one `[tool.flowguard]` section (`project_config(data=)`: as a
    baseline commit had it)."""
    # A real package may be named venv (CPython has one). Environment ownership
    # is decided by project_code, including pyvenv.cfg, rather than that name.
    config = project_config(root) if config is None else config
    return [pattern for pattern in DEFAULT_IGNORE if pattern != 'venv/**'] + [str(p) for p in config.get("exclude", [])]


def mapped(root, paths, ignore=None):
    """The paths of `paths` (relative to `root`, in their order) a map of `root` reads or lists: none its ignore
    patterns match (`ignore`, else `ignored(root)`: `[tool.flowguard] exclude` among them), and of the files a reader
    reads (`language_for`) only those `project_files` accepts as project code, none inside an interpreter's or a
    dependency's environment. The one decision of which paths a map reads: the build, the change set against a
    baseline (`MapHandle._git_changed`, and so `impact` and `owners.Change.files`) and `owners.Change.baseline_paths`
    take it, so a file the map leaves out is never parsed at the baseline either (R85)."""
    root = Path(root)
    patterns = ignored(root) if ignore is None else ignore
    kept = [path for path in paths if not matches_any(path, patterns)]
    sources = [path for path in kept if language_for(path)]
    owned = dict(zip(sources, project_files([str(root / path) for path in sources], root)))
    return [path for path in kept if owned.get(path, True)]


def _local_source_device(root):
    # Windows ctime can be birth time, and remote file systems can serve cached
    # attributes. Recognize local Linux devices with an inode change time.
    if sys.platform != 'linux':
        return None
    try:
        device = root.stat().st_dev
        devices = Path('/proc/self/mountinfo').read_bytes().splitlines()
    except OSError:
        return None  # The source reader below still opens and verifies the files.
    token = f'{os.major(device)}:{os.minor(device)}'.encode('ascii')
    kinds = set()
    for row in devices:
        mount, _, backing = row.partition(b' - ')
        fields = mount.split()
        if len(fields) > 2 and fields[2] == token:
            kinds.add(backing.split(b' ', 1)[0])
    if kinds and kinds <= {b'ext4', b'xfs', b'tmpfs'}:
        return device
    return None


def _source_state(info, device, cutoff):
    """An old, fine-grained state on a supported device, for one build's two passes."""
    if (info.st_dev == device and info.st_ino and stat.S_ISREG(info.st_mode)
            and info.st_ctime_ns % 1_000_000_000 and max(info.st_mtime_ns, info.st_ctime_ns) < cutoff):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    return None


def _current_source_state(path, device, cutoff):
    try:
        return _source_state(path.lstat(), device, cutoff)
    except OSError:
        return None  # The actual open below retains the original read error if the path is unusable.


def _file_bytes(root, sources, *, sampled, previous):
    blobs, shas = {}, {}
    have_states = previous is not None and any(state is not None for _, _, state in previous.values())
    device = _local_source_device(root) if sampled is not None or have_states else None
    # File systems can round timestamps or reuse a recent clock tick even when
    # they expose nanoseconds. Do not use any recent change time as evidence.
    cutoff = time.time_ns() - 3_000_000_000 if device is not None else 0
    for relative in sources:
        path = root / relative
        old = previous.get(relative) if previous else None
        if (old is not None and old[2] is not None and device is not None
                and _current_source_state(path, device, cutoff) == old[2]):
            blobs[relative], shas[relative] = old[0], old[1]
            continue
        state = None
        if sampled is not None and device is not None:
            with path.open('rb') as source:
                before = _source_state(os.fstat(source.fileno()), device, cutoff)
                data = source.read()
                if before is not None and before == _source_state(os.fstat(source.fileno()), device, cutoff):
                    state = before
        else:
            data = path.read_bytes()
        # If metadata could not prove it, compare the actual bytes. A file with
        # different bytes still gets the normal newline-aware digest.
        if old is not None and data == old[0]:
            data, sha = old[:2]
        else:
            sha = content_digest(path, data=data)
        blobs[relative], shas[relative] = data, sha
        if sampled is not None:
            sampled[relative] = data, sha, state
    return blobs, shas


def _files(root, *, sampled=None, previous=None, fresh=False) -> dict:
    """The files a build of `root` maps, as they are now: their paths (`mapped`), the source files among them and the
    Python ones, each source file's bytes and digest, and the digest of the readers with the project's reader context
    (`tool`). It reads no cache, so a build reads the files before it opens a transaction."""
    listed = list_files(root, fresh=True) if fresh else list_files(root)
    files = mapped(root, listed)
    py = [f for f in files if language_for(f)]
    blobs, shas = _file_bytes(root, py, sampled=sampled, previous=previous)
    readers, typescript = _reader_manifest(root, py)
    return dict(files=files, py=py, python_files=[f for f in py if language_for(f) == 'python'], blobs=blobs,
                shas=shas, tool=_reader_identity(readers), readers=readers, typescript_configs=typescript)


def _capture_build_inputs(disk, memo):
    """Keep only the requested paths and bytes until the build commits."""
    if memo['retired_paths'] is not None:
        memo['retired_paths'] = tuple(path for path in disk['files'] if retired_source(path))
    if (source_bytes := memo['source_bytes']) is not None:
        for path in source_bytes:
            source_bytes[path] = disk['blobs'].get(path)


def _prepare(con, root, roots, force, workers, memo, ready, clock):
    """The part of a build that takes no lock: read the files, plan against the map in one read transaction, and parse
    the files that changed into `ready`, with no transaction open; the stats of a build that finds the map holding
    these files already, else None."""
    sampled = {}
    disk = _files(root, sampled=sampled)
    clock['phase'] = 'index existing module names and import declarations'
    memo['ecma_index'] = any(lang in disk['readers']['source'] for lang in ECMA)
    _ensure_access_paths(con, ecma=memo['ecma_index'])
    clock['phase'] = 'plan build'
    with con:
        con.execute('BEGIN')                          # one view of the map to plan against, released before the parse
        plan = _plan(con, root, disk, roots, force, memo)
        if not plan['changes']:
            _capture_build_inputs(disk, memo)
            return _unchanged(con, disk, plan)
    clock['planned'] = time.perf_counter()
    clock['workers'] = _parse(root, disk, plan, workers, ready)
    clock['parsed'] = time.perf_counter()
    memo['source_reads'] = sampled
    return None


def _plan(con, root, disk, roots, force, memo) -> dict:
    """What a build of the files `disk` holds (`_files`) changes in the map `con` holds now: the files to parse again
    (`redo`: changed bytes, or the same bytes under another module name), the removed ones, the import roots and the
    module names, and `changes`, False when the map holds exactly these files already. `memo` keeps the sys.path
    entries read from a file's bytes and the top-level names installed outside the repository for the second plan of
    the same build."""
    py, python_files, blobs, shas = disk['py'], disk['python_files'], disk['blobs'], disk['shas']
    old = {p: (s, n, sp, t) for p, s, n, sp, t in con.execute("SELECT path, sha, names, syspath, is_test FROM file")}
    tests = _test_roles(root, py)
    changed = {f for f in py if f not in old or old[f][0] != shas[f] or old[f][3] != (f in tests)}
    _, previous = stored_readers(con)
    if force or previous is None:
        changed = set(py)
    else:
        reader_changes = {language for language, key in disk['readers']['source'].items()
                          if previous['source'].get(language) != key}
        changed.update(f for f in py if language_for(f) in reader_changes)
    same_reader = not force and previous == disk['readers']
    link_changed = previous is None or previous['link'] != disk['readers']['link']
    removed = set(old) - set(blobs)
    syspath = {}
    for f in py:
        if f in changed:
            if f in python_files and (b"sys.path" in blobs[f] or b"addsitedir" in blobs[f]):
                if (f, shas[f]) not in memo['syspath']:
                    try:
                        memo['syspath'][f, shas[f]] = syspath_entries(syntax_tree(read_source(root / f, data=blobs[f])), f)
                    except SyntaxError:
                        memo['syspath'][f, shas[f]] = []
                syspath[f] = memo['syspath'][f, shas[f]]
        elif old[f][2]:
            syspath[f] = json.loads(old[f][2])
    root_diagnostics = []
    found_roots = rootmod.detect(root, disk['files'], python_files, {f: v for f, v in syspath.items() if v},
                                 diagnostics=root_diagnostics)
    if roots is not None:
        explicit = []
        for value in roots:
            path = Path(value)
            if path.is_absolute():
                path = path.resolve()
                if not path.is_relative_to(root):
                    raise ValueError(f'import root must be inside the project: {path}')
                value = path.relative_to(root).as_posix()
            normalized = rootmod._norm('', str(value).replace('\\', '/'))
            if normalized is None:
                raise ValueError(f'import root must be inside the project: {value}')
            explicit.append((normalized, "[tool.flowguard] roots"))
        found_roots = sorted(dict(found_roots + explicit).items(), key=lambda item: (-len(item[0]), item[0]))
    tops = frozenset(rootmod.implicit_tops(python_files, found_roots))
    if tops not in memo['installed']:
        environment_errors = []
        installed = rootmod.installed_tops(tops, root, diagnostics=environment_errors) if tops else set()
        memo['installed'][tops] = installed, environment_errors
    installed, environment_errors = memo['installed'][tops]
    root_diagnostics.extend(environment_errors)
    file_names, every, multi = rootmod.names(python_files, found_roots, installed)
    for f in py:
        if f not in file_names:
            name = module_name(f)
            file_names[f] = [(name, '')]
            every[name] = f
    old_roots = con.execute("SELECT path, how FROM root ORDER BY rank").fetchall()
    roots_changed = [tuple(r) for r in old_roots] != [tuple(r) for r in found_roots]
    renamed = {f for f in py if f not in changed and old[f][1] != json.dumps(file_names[f])}
    return dict(changed=changed, removed=removed, renamed=renamed, redo=changed | renamed, roots_changed=roots_changed,
                syspath=syspath, found_roots=found_roots, file_names=file_names, every=every, multi=multi,
                old_files=old, tests=tests, old_roots=old_roots, root_diagnostics=root_diagnostics, same_reader=same_reader,
                link_changed=link_changed, changes=bool(changed or removed or renamed or roots_changed or not same_reader))


def _unchanged(con, disk, plan) -> dict:
    """The stats of a build that finds the map holding these files already."""
    lines = 'SELECT COALESCE(SUM(physical_lines),0) FROM file WHERE is_test=?'
    return {"files": len(disk['py']), "parsed": 0, "linked": 0, "removed": 0, "changed": False,
            "roots": [{"path": p, "how": h} for p, h in plan['found_roots']],
            "build": int(con.execute("SELECT v FROM meta WHERE k='build'").fetchone()[0]),
            "source_lines": con.execute(lines, (0,)).fetchone()[0], "test_lines": con.execute(lines, (1,)).fetchone()[0],
            "capabilities": _capabilities(con, disk['files'], plan['root_diagnostics'])}


def _facts_key(f, disk, plan) -> tuple:
    """What one file's extracted facts depend on: its path, its bytes, its module name and the readers with their
    context."""
    return f, disk['shas'][f], plan['file_names'][f][0][0], f in plan['tests'], disk['readers']['source'][language_for(f)]


def _parse(root, disk, plan, workers, ready) -> int:
    """Extract the files `plan` parses again that `ready` does not hold yet into `ready` (by `_facts_key`); the number
    of processes the extraction used."""
    order = [f for f in sorted(plan['redo']) if _facts_key(f, disk, plan) not in ready]
    extracted, used = extract_all(root, [(f, disk['blobs'][f], plan['file_names'][f][0][0], f in plan['tests']) for f in order],
                                  workers=workers)
    ready.update(zip((_facts_key(f, disk, plan) for f in order), extracted))
    return used


def _constructor_owners(linker, facts, calls):
    """The files that own classes constructed by the changed callers."""
    found = set()
    for file, function, callee, _ in calls:
        target = _class_ref(callee, function, file, facts, linker.index, linker.mod_to_path,
                            py_paths=linker.py_paths, import_roots=linker.root_dirs)
        if target:
            found.add(target.partition('#')[0])
    return found


def _old_constructor_owners(con, root, plan, paths, clock):
    """Resolve the disappearing evidence while its own names, imports and class nodes still exist."""
    data = {path: unpack(blob) for path, blob in _select_in(
        con, "SELECT path,data FROM part WHERE kind='facts' AND path IN ({bindings})",
        sorted(paths), clock=clock, phase=f'old constructor lookup of {len(paths)} files')}
    calls = list(_constructor_calls(data, data))
    if not calls:
        return set()
    names = {path: json.loads(row[1]) for path, row in plan['old_files'].items()}
    linker = Linker(con, root, names, {}, [path for path, _ in plan['old_roots']])
    facts = linker.facts()
    facts.update(data)
    return _constructor_owners(linker, facts, calls)


def _external_link_facts(data):
    """The information another file's linker can read from this file's extracted facts."""
    language = data.get('language', 'python')
    if language == 'python':
        bindings = data.get('facts') or {}
        functions = {name: {key: value for key, value in function.items()
                            if key in ('class', 'local_imports', 'params', 'ctor_calls')}
                     for name, function in bindings.get('functions', {}).items()}
        return ({key: data.get(key) for key in ('bound', 'lazy', 'submodules', 'getattr', 'star', 'field_types')},
                {key: value for key, value in bindings.items() if key != 'functions'}, functions)
    if language in ECMA:
        # Foreign resolution follows exports, namespace and re-export aliases and module rebinding.
        rebound = sorted({row['target'] for row in data.get('assignments', ())
                          if row.get('binding_mutation') and not row.get('local_binding_mutation')})
        exports = [(row.get('module'), row.get('name')) for row in data.get('dependencies', ())
                   if row.get('kind') == 'reexport']
        return data.get('exports'), data.get('bindings'), exports, rebound
    return None


def _external_link_nodes(nodes, python):
    """Identities and signatures, plus fields loaded by env wrapper or foreign export resolution."""
    key = 'envp' if python else 'declared_qual'
    consts = [(qual, sig) for qual, kind, _, sig, _ in nodes if kind == 'const']
    values = [(qual, kind, cls, sig, raw.get(key)) for qual, kind, cls, sig, raw in nodes if kind != 'const']
    # Python folds these assignments in their original order.
    return consts, sorted(values, key=lambda row: row[:4])


def _same_link_surfaces(con, disk, plan, ready, clock):
    """Files whose body or positions changed but whose effects on other files' links did not."""
    if not plan['same_reader'] or plan['roots_changed'] or plan['renamed']:
        return set()
    known = {f: ready[_facts_key(f, disk, plan)] for f in plan['redo'] & plan['old_files'].keys()
             if _facts_key(f, disk, plan) in ready}
    paths = sorted(f for f, data in known.items() if not data['parse_error'] and _external_link_facts(data) is not None)
    rows = {}
    for file, qual, kind, cls, sig, raw in _select_in(
            con, 'SELECT file,qual,kind,cls,sig,raw FROM node WHERE file IN ({bindings}) AND '
                 "kind NOT IN ('module','alias','missing') ORDER BY line,nid",
            paths, clock=clock, phase='read existing external link nodes'):
        rows.setdefault(file, []).append((qual, kind, cls, sig, unpack(raw)))
    unchanged = set()
    for file, blob in _select_in(con, "SELECT path,data FROM file WHERE path IN ({bindings}) AND parse_error = ''",
                                 paths, clock=clock, phase='read existing external link facts'):
        before, after = unpack(blob), known[file]
        if before.get('language', 'python') != after.get('language', 'python'):
            continue
        # SQL stores JSON lists. A freshly extracted record can still contain tuples.
        if unpack(pack(_external_link_facts(before))) != unpack(pack(_external_link_facts(after))):
            continue
        python = language_for(file) == 'python'
        new_nodes = [(n['qual'], n['kind'], n['cls'], n['sig'], n.get('raw') or {})
                     for n in sorted(after['nodes'], key=lambda node: node['line'])]
        if _external_link_nodes(rows.get(file, ()), python) == _external_link_nodes(new_nodes, python):
            unchanged.add(file)
    return unchanged


def _build(con, root, roots, force, workers, memo, ready, clock):
    """The write of one build, under the write lock: the files are read and planned again against the map as it now
    is, so what another process wrote meanwhile counts, and only what still differs is written; a file `ready` holds
    no facts for (its bytes changed since the parse, or the map now names it differently) is parsed here."""
    clock['phase'] = 'plan build under the write lock'
    disk = _files(root, previous=memo.pop('source_reads', None))
    _capture_build_inputs(disk, memo)
    plan = _plan(con, root, disk, roots, force, memo)
    if not plan['changes']:
        return _unchanged(con, disk, plan)
    py, blobs, shas, files = disk['py'], disk['blobs'], disk['shas'], disk['files']
    removed, renamed, redo = plan['removed'], plan['renamed'], plan['redo']
    file_names, every, multi, found_roots = plan['file_names'], plan['every'], plan['multi'], plan['found_roots']
    syspath, roots_changed, tool_digest = plan['syspath'], plan['roots_changed'], disk['tool']
    stats = {"files": len(py), "parsed": 0, "linked": 0, "removed": len(removed), "build": None,
             "roots": [{"path": p, "how": h} for p, h in found_roots]}
    build_no = int((con.execute("SELECT v FROM meta WHERE k='build'").fetchone() or [0])[0]) + 1
    clock['phase'] = 'advance the site history build'
    previous_history_build = con.execute("SELECT v FROM task.meta WHERE k='site_history_build'").fetchone()
    from ..intent.cache import put_meta
    put_meta(con, 'site_history_build', str((int(previous_history_build[0]) if previous_history_build else 0) + 1),
             database='task')
    touched = redo | removed
    ecma = any(lang in disk['readers']['source'] for lang in ECMA)
    if ecma and not memo.get('ecma_index'):
        con.execute(PART_PATH_INDEX)  # a rebuilt schema or the first foreign source appeared under the lock
    snapshot = {row[0]: row for row in _select_in(
        con, "SELECT id, fp, kind, shape, file, sig, short FROM node WHERE file IN ({bindings})",
        sorted(touched), clock=clock, phase=f'snapshot of {len(touched)} files')}
    old_modules = {r[0] for r in snapshot.values() if r[2] in ("module", "alias")}
    stable = _same_link_surfaces(con, disk, plan, ready, clock)
    affected = touched - stable
    # A changed or removed constructor call can change which collaborator its target uses.
    relink_all = plan['link_changed'] or roots_changed or bool(renamed)
    relink = set(redo)
    if not relink_all:
        relink |= _old_constructor_owners(con, root, plan, affected, clock)
    readers, importers = {}, set()
    for src, dst, kind, file in _select_in(
            con, "SELECT src, dst, kind, file FROM edge WHERE dst IN ({bindings})", snapshot,
            clock=clock, phase=f'edge lookup of {len(snapshot)} changed nodes'):
        if kind != 'refers':
            readers.setdefault(dst, set()).add(src)
        if snapshot[dst][4] in affected:
            relink.add(file)
            if kind.startswith('imports'):
                importers.add(file)
    inits = sorted(f for f in importers if f.endswith("__init__.py"))
    relink |= {f for (f,) in _select_in(
        con, "SELECT DISTINCT file FROM edge WHERE kind LIKE 'imports%' AND dst IN "
             "(SELECT id FROM node WHERE kind IN ('module','alias') AND file IN ({bindings}))",
        inits, clock=clock, phase=f're-export lookup of {len(inits)} packages')}
    for f in sorted(touched):
        clock['phase'] = f'delete old facts for {f}'
        _delete_file(con, f, keep_file=f in redo, keep_implicit_aliases=f in stable)
    t_read = time.perf_counter()
    stats["workers"] = max(clock['workers'], _parse(root, disk, plan, workers, ready))
    for f in sorted(redo):                            # stored in path order whatever process read the file
        clock['phase'] = f'store {f}'
        _store_file(con, f, ready.pop(_facts_key(f, disk, plan)), shas[f], file_names[f], f in plan['tests'], build_no)
        stats["parsed"] += 1
    t_extract = time.perf_counter()
    for f in removed:
        clock['phase'] = f'remove {f}'
        con.execute("DELETE FROM file WHERE path=?", (f,))
        con.execute("DELETE FROM part WHERE path=?", (f,))
    new_modules = {ns[0][0] for f in redo for ns in [file_names[f]]}
    added_names = new_modules - old_modules
    if affected and ecma and not relink_all:
        from .readers.link import lookup_keys
        relink.update(path for (path,) in _select_in(
            con, "SELECT DISTINCT path FROM part WHERE kind IN ({bindings})",
            sorted({key for file in affected for key in lookup_keys(file)}), clock=clock,
            phase='local import and re-export lookups'))
    relink |= {f for (f,) in _select_in(
        con, "SELECT DISTINCT file FROM edge WHERE dst IN ({bindings})",
        sorted(f"missing:{name}" for name in added_names), clock=clock,
        phase=f'missing import lookup of {len(added_names)} modules')}
    shorts = {r[6] for r in snapshot.values() if r[2] in ('function', 'method') and r[4] in affected}
    shorts |= {short for (short,) in _select_in(
        con, "SELECT short FROM node WHERE file IN ({bindings}) AND kind IN ('function','method')",
        sorted(redo - stable), clock=clock, phase='function name lookup of changed link surfaces')}
    shorts = sorted(short for short in shorts if short and len(short) >= GUESS_MIN and short not in fgs.COMMON)
    relink |= {f for (f,) in _select_in(
        con, "SELECT DISTINCT file FROM unres WHERE last IN ({bindings})", shorts,
        clock=clock, phase=f'unresolved call lookup of {len(shorts)} names')}
    if relink_all:
        relink = set(py)
    relink &= set(py)
    clock['phase'] = 'store import roots'
    con.execute("DELETE FROM root")
    con.executemany("INSERT INTO root VALUES(?,?,?)", [(p, h, i) for i, (p, h) in enumerate(found_roots)])
    linker = Linker(con, root, file_names, every, [p for p, _ in found_roots], multi, syspath,
                    root_diagnostics=plan['root_diagnostics'], typescript_configs=disk['typescript_configs'])
    linker.names = file_names
    facts = linker.facts()
    if not relink_all:
        clock['phase'] = 'resolve new constructor owners'
        relink |= _constructor_owners(linker, facts, _constructor_calls(facts, sorted(redo - stable))) & set(py)
    for f in sorted(relink):
        clock['phase'] = f'link {f}'
        if f not in redo:
            _unlink_file(con, f)
        _link_file(con, linker, facts, f)
        stats["linked"] += 1
    clock['phase'] = 'remove unused nodes'
    con.execute("DELETE FROM node WHERE kind IN ('missing','alias') AND id NOT IN (SELECT dst FROM edge) "
                "AND id NOT IN (SELECT src FROM edge)")
    t_link = time.perf_counter()
    _record_delta(con, snapshot, readers, build_no, redo, clock=clock)
    clock['phase'] = 'store build metadata and counts'
    con.execute("INSERT OR REPLACE INTO meta VALUES('build', ?)", (str(build_no),))
    con.execute("INSERT OR REPLACE INTO meta VALUES('reader_digest', ?)", (tool_digest,))
    con.execute("INSERT OR REPLACE INTO meta VALUES('reader_parts', ?)", (json.dumps(disk['readers'], sort_keys=True),))
    con.execute("INSERT OR REPLACE INTO meta VALUES('built_at', ?)", (time.strftime("%Y-%m-%dT%H:%M:%S"),))
    stats['source_lines'] = con.execute('SELECT COALESCE(SUM(physical_lines),0) FROM file WHERE is_test=0').fetchone()[0]
    stats['test_lines'] = con.execute('SELECT COALESCE(SUM(physical_lines),0) FROM file WHERE is_test=1').fetchone()[0]
    t_end = time.perf_counter()
    stats["phases"] = {"read": round(clock['planned'] - clock['start'] + t_read - clock['locked'], 2),
                       "extract": round(clock['parsed'] - clock['planned'] + t_extract - t_read, 2),
                       "wait": round(clock['locked'] - clock['parsed'], 2),
                       "link": round(t_link - t_extract, 2), "store": round(t_end - t_link, 2)}
    stats.update(build=build_no, seconds=round(time.perf_counter() - clock['start'], 3), changed=True,
                 resolve_errors=linker.resolve_errors[:20], resolve_error_count=len(linker.resolve_errors),
                 capabilities=_capabilities(con, files, plan['root_diagnostics']))
    return stats


def _delete_file(con, f: str, keep_file: bool, *, keep_implicit_aliases=False) -> None:
    _unlink_file(con, f)
    con.execute("DELETE FROM post WHERE nid IN (SELECT nid FROM node WHERE file=?)", (f,))
    con.execute("DELETE FROM node WHERE file=? AND kind != 'missing' AND NOT (? AND kind='alias' AND build=0)",
                (f, keep_implicit_aliases))
    if not keep_file:
        con.execute("DELETE FROM file WHERE path=?", (f,))
        con.execute("DELETE FROM part WHERE path=?", (f,))
        con.execute('DELETE FROM import_declaration WHERE file=?', (f,))


def _unlink_file(con, f: str) -> None:
    """Remove what linking wrote for one file (edges, sites, keys, postings, unresolved calls)."""
    con.execute("DELETE FROM edge WHERE file=? AND prov != 'observed'", (f,))
    con.execute("INSERT INTO task.site_history SELECT *,(SELECT CAST(v AS INT) FROM task.meta WHERE k='site_history_build') "
                "FROM site WHERE file=? ON CONFLICT DO UPDATE SET line=excluded.line, build=excluded.build", (f,))
    con.execute("DELETE FROM site WHERE file=?", (f,))
    con.execute("DELETE FROM key WHERE file=?", (f,))
    con.execute("DELETE FROM unres WHERE file=?", (f,))
    con.execute("DELETE FROM post WHERE nid IN (SELECT nid FROM node WHERE file=? AND kind IN ('function','method'))", (f,))


PARALLEL_MIN = 48          # files re-read in one build before extraction runs in worker processes


def workers_wanted(n_files: int) -> int:
    """Worker processes for extracting n files: FG2_MAP_WORKERS when set (0 or 1: in this process), else one
    per usable CPU (at most 8) once there are PARALLEL_MIN files. Workers are forked, so only a process
    with a single thread uses them (forking a threaded process can deadlock); otherwise the build is serial."""
    import os
    import threading
    want = os.environ.get("FG2_MAP_WORKERS", "")
    if want.strip():
        count = int(want)
    elif n_files < PARALLEL_MIN:
        return 1
    else:
        count = min(8, len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1)
    import multiprocessing
    if count <= 1 or "fork" not in multiprocessing.get_all_start_methods() or threading.active_count() > 1:
        return 1
    return min(count, max(n_files, 1))


def _extract_one(task):
    root, rel, data, module, is_test = task
    return extract(root, rel, data, module, is_test)


def extract_all(root: Path, tasks: list[tuple], *, workers=None) -> tuple[list[dict], int]:
    """extract() of every (rel, bytes, module, is_test), in the given order, and the number of processes used.
    Each file's facts depend on that file alone, so a pool gives the same facts as one process; the
    results come back in task order and are stored in that order (a deterministic merge)."""
    jobs = [(root, rel, data, module, is_test) for rel, data, module, is_test in tasks]
    n = workers_wanted(len(jobs)) if workers is None else min(max(int(workers), 1), max(len(jobs), 1))
    if n <= 1:
        return [_extract_one(j) for j in jobs], 1
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(max_workers=n, mp_context=multiprocessing.get_context("fork" if "fork" in multiprocessing.get_all_start_methods() else "spawn")) as pool:
        return list(pool.map(_extract_one, jobs, chunksize=max(1, min(16, len(jobs) // (n * 4) or 1)))), n


def _store_file(con, f, facts, sha, names, is_test, build_no) -> None:
    module = names[0][0]
    facts['locations'] = {n['qual']: dict(column=n.get('column',1), end_column=n.get('end_column'))
                          for n in facts.get('nodes', [])}
    keep ={k: facts[k] for k in ("imports", "import_lines", "lines_all", "import_reads", "literal_dynamic_imports",
                                  "unknown_dynamic_imports", "lazy", "bound", "keys", "facts", "optional",
                                  "star", "getattr", "submodules", "doc", "typing", "dirrel",
                                  "handlers", "literal_sets", "assignments", "syntax_calls", "symbol_reads", "value_refs",
                                  "language", "parser", "locations", "dependencies", "exports", "bindings",
                                  "anchors", "anchor_issues", "rule_pointers",
                                  "writes", "literals", "schema", "field_types", "queries", "value_sets",
                                  "prisma_delete_guards", "prisma_delete_dispatches",
                                  "typed_fields", "typed_writes", "field_reads", "numbers", "compared_names", "const_tables",
                                  "table_lookups", "option_lists", "type_names", "module_objects", "collection_fields") if k in facts}
    con.execute("INSERT OR REPLACE INTO file VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (f, sha, module, json.dumps(names), int(is_test), facts["parse_error"], facts["loc"], build_no,
                 json.dumps(facts["syspath"]), None, facts.get('source_lines',0)))
    save_facts(con, f, keep)
    if keep.get('language', 'python') == 'python':
        save_imports(con, f, module, keep)
    rows = [(module, f, module, "", "", "module", "", 1, None, "", facts.get("doc", ""), facts.get("module_fp", sha[:20]),
             b"", 0, "", b"", build_no)]
    for alias, _root in names[1:]:
        rows.append((alias, f, module, "", "", "alias", "", 1, None, f"alias of {module} (root {_root or '.'})", "",
                     sha[:20], b"", 0, "", b"", build_no))
    effects = {s: sorted({e[0] for e in fn.get("effects", [])}) for s, fn in facts.get("facts", {}).get("functions", {}).items()}
    for n in facts["nodes"]:
        rows.append((f"{module}:{n['qual']}", f, module, n["qual"], n["qual"].rsplit(".", 1)[-1], n["kind"], n["cls"],
                     n["line"], n["end"], n["sig"], n["doc"], n["fp"], shape_blob(n["shape"]), n["size"],
                     ",".join(effects.get(n["qual"], [])), pack(n["raw"]) if n.get("raw") else b"", build_no))
    con.executemany("INSERT OR REPLACE INTO node(id, file, module, qual, short, kind, cls, line, end_line, sig, doc, fp,"
                    " shape, size, effects, raw, build) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def _resolve_call(lk, facts, call: str, sym: str, f: str):
    """Resolve Python calls. Excessive resolution depth is reported in the build stats.
    When the resolver finds nothing, a name bound by an import (also inside the function) is followed through
    package re-exports (`from pkg import f` where pkg/__init__.py has `from .impl import f`)."""
    try:
        found = _resolve(call, sym, f, facts, lk.index, lk.mod_to_path, py_paths=lk.py_paths, import_roots=lk.root_dirs)
    except RecursionError as error:
        lk.resolve_errors.append(f"{f}:{sym}: {call}: {error}")
        return None
    if found or (found := _follow_export(lk, facts, call, sym, f)):
        return found
    parts = call.split('.')
    if len(parts) != 3 or parts[0] != 'self' or not facts[f].get('injected'):
        return None
    if lk.injected is None:
        for file in lk.primary:
            data = facts[file]
            for name, function in data.get('functions', {}).items():
                if 'params' in function:
                    lk.index[file][name]['params'] = function['params']
        lk.injected = _injected_classes(facts, lk.index, lk.mod_to_path,
                                       py_paths=lk.py_paths, import_roots=lk.root_dirs)
    return _resolve_injected(call, sym, f, facts[f], lk.index, lk.injected)


def _follow_export(lk, facts, call: str, sym: str, f: str, depth: int = 4, *, binding=None) -> str | None:
    parts = call.split(".")
    bound = binding if binding is not None else _scope_imports(facts[f], sym).get(parts[0], "")
    if not bound:
        return None
    mod, _, name = bound.partition(":")
    chain = ([name] if name else []) + parts[1:]
    importer = f
    for _ in range(depth):
        if not chain:
            return None
        if len(chain) > 1 and (sub := lk.exact(f"{mod}.{chain[0]}", importer)):
            mod, chain = lk.primary[sub], chain[1:]              # pkg.sub.f(): into the submodule
            continue
        path = lk.exact(mod, importer, chain[0])
        if path is None:
            return None
        index, symbol = lk.index.get(path, {}), ".".join(chain)
        if symbol in index:
            return f"{path}#{symbol}"
        if f"{symbol}.__init__" in index:
            return f"{path}#{symbol}.__init__"
        if len(chain) == 1 and symbol in facts[path].get("classes", ()):
            return f"{path}#{symbol}"
        again = facts[path].get("imports", {}).get(chain[0])     # a re-export: follow it into its module
        if not again or again == f"{mod}:{chain[0]}":
            return None
        mod, _, name = again.partition(":")
        chain, importer = ([name] if name else []) + chain[1:], path
    return None


def _tid(con, cache: dict, tok: str) -> int:
    if tok not in cache:
        row = con.execute("SELECT tid FROM tok WHERE tok=?", (tok,)).fetchone()
        if row is None:
            cur = con.execute("INSERT INTO tok(tok, kind) VALUES(?, ?)", (tok, tok.split(":", 1)[0]))
            cache[tok] = cur.lastrowid
        else:
            cache[tok] = row[0]
    return cache[tok]


def _link_python_calls(lk, facts, file, data, functions):
    """Resolve each actual call site with its receiver facts before the existing lexical resolver."""
    module = lk.primary[file]
    typed = lk.typed_calls(data)
    syntax = {}
    for row in data.get('syntax_calls', ()):
        symbol = row['node'].partition(':')[2]
        if symbol in functions and row['call_spelling']:
            syntax.setdefault(symbol, {}).setdefault(row['call_spelling'], []).append(row)
    edges, unres, targets = [], [], {}
    for symbol, fn in functions.items():
        src = f'{module}:{symbol}'
        sites = syntax.get(symbol, {})
        for call in sorted(set(fn.get('calls', ())) | set(sites)):
            occurrences = sites.get(call, ())
            need_lexical = not occurrences or any(id(row) not in typed for row in occurrences)
            target = _resolve_call(lk, facts, call, symbol, file) if need_lexical else None
            path, _, name = (target or '').partition('#')
            lexical = f'{lk.primary.get(path, path)}:{name}' if path else None
            linked = set()
            for row in occurrences or (None,):
                bound = typed.get(id(row), lexical)
                line = row['line'] if row is not None else fn['line']
                if bound:
                    linked.add(bound)
                    if bound != src:
                        edges.append((src, bound, 'calls', 'resolved', file, line))
                elif '.' in call and row is not None:
                    last = call.rsplit('.', 1)[1]
                    if len(last) >= GUESS_MIN and last not in fgs.COMMON:
                        unres.append((src, last, file, row['line'], row['text']))
                        matches = lk.short.get(last, set())
                        if len(matches) == 1 and (guessed := next(iter(matches))) != src:
                            edges.append((src, guessed, 'calls', 'guessed', file, row['line']))
            if len(linked) == 1:
                targets[symbol, call] = next(iter(linked))
    return list(dict.fromkeys(edges)), unres, targets


def _link_python_references(lk, facts, file, data):
    module = lk.primary[file]
    reads = [row for row in data.get('symbol_reads', ()) if row.get('value_reference')]
    if not reads:
        return
    scopes = {ident for (ident,) in lk.con.execute(
        "SELECT id FROM node WHERE file=? AND kind IN ('function','method','test')", (file,))}
    for row in reads:
        spelling = row['value_reference']
        scope = row['node'].partition(':')[2]
        binding = row.get('binding')
        if binding:
            # Test files keep references even though their calls do not enter the Python discovery facts.
            result = _follow_export(lk, facts, spelling, scope, file, binding=binding)
        else:
            result = _resolve_call(lk, facts, spelling, scope, file)
        path, _, name = (result or '').partition('#')
        if name not in lk.index.get(path, {}) or (name.endswith('.__init__') and not spelling.endswith('.__init__')):
            continue
        holder = f'{module}:{row.get("holder", "")}'
        src = row['node'] if row['node'] in scopes else holder if holder in lk.consts else module
        yield src, f'{lk.primary[path]}:{name}', 'refers', 'resolved', file, row['line']


def _link_file(con, lk: Linker, facts, f: str) -> None:
    data = lk.data(f)
    module = lk.primary[f]
    if data.get('language', 'python') != 'python':
        from .readers.link import link
        return link(con, lk, f, data)
    edges, sites, keys, posts, unres = [], [], [], [], []
    edges += [(alias, module, "alias", "resolved", f, 0) for alias, _ in lk.names[f][1:]]
    edges += [(module, f'unknown-import:{f}:{item["line"]}', 'imports-dynamic', 'unknown', f, item['line'])
              for item in data.get('unknown_dynamic_imports', [])]
    lines = data.get("import_lines", {})
    every_line = data.get("lines_all", {})
    optional = set(data.get("optional", []))
    # runtime imports (one edge per statement), then imports under `if TYPE_CHECKING:` (kind imports-typing)
    plan = [(imp, every_line.get(imp, [lines[imp]]), "") for imp in data.get("imports", []) if imp in lines]
    plan += [(imp, at, "imports-typing") for imp, at in sorted(data.get("typing", {}).items())]
    plan += [(imp, at, 'imports-lazy') for imp, at in sorted(data.get('import_reads', {}).items())]
    plan += [(imp, at, 'imports-dynamic') for imp, at in sorted(data.get('literal_dynamic_imports', {}).items())]
    for imp, at, kind_as in plan:                      # an imports entry without a line is an attribute read
        mod, _, name = imp.partition(":")
        target = lk.exact(mod, f, name)
        if kind_as == 'imports-lazy' and target is not None:
            declared = lk.data(target).get('lazy', {})
            if not declared or name != '*' and name not in declared:
                continue  # An ordinary attribute does not add another module import.
        dst, prov = None, "resolved"
        if target is None:
            parts = mod.split(".")                     # os.path: a submodule os.py binds at run time
            for cut in range(len(parts) - 1, 0, -1):
                head = lk.exact(".".join(parts[:cut]), f)
                if head and lk.data(head).get("submodules"):
                    target, mod = head, ".".join(parts[:cut])
                    break
        if target is None and mod in lk.namespaces:   # PEP 420: a directory without __init__.py
            if not name or name == "*":
                continue                               # `import tools.parity` binds a directory: nothing to link
            sub = lk.exact(f"{mod}.{name}", f)
            if sub:
                target, mod = sub, f"{mod}.{name}"
            else:
                dst = f"missing:{imp}"
        elif target is None:
            found = lk.by_suffix(mod, f, name if name and name != "*" else "")
            if found:                                  # no import root reaches it: a file of that dotted path
                target, prov, kind_as = found, "guessed", kind_as or "imports-unrooted"
            elif mod.split(".")[0] in lk.tops:
                dst = f"missing:{mod}"
        elif name and name != "*" and not (name.startswith("__") and name.endswith("__")):
            sub = lk.exact(f"{mod}.{name}", f)
            tdata = lk.data(target)
            lazy = tdata.get('lazy', {}).get(name)
            if lazy and (owner := lk.exact(lazy, f)):
                # The facade mapping is itself a dependency; only the named
                # export reaches its declared owner, not every sibling module.
                edges += [(module, lk.primary[target], kind_as or 'imports-lazy', 'resolved', f, line) for line in at]
                target, mod, kind_as = owner, lazy, kind_as or 'imports-lazy'
            elif sub:
                target, mod = sub, f"{mod}.{name}"
            elif not (name in tdata.get("bound", []) or name in tdata.get("lazy", {}) or tdata.get("getattr")
                      or tdata.get("star") or tdata.get("parse_error")):
                dst = f"missing:{imp}"
        if target is not None and dst is None:
            if name == '*' and kind_as == 'imports-lazy':
                # Reflection of an unknown name and __all__ can read any
                # declared export. These are potential static dependencies.
                for declared in sorted(set(lk.data(target).get('lazy', {}).values())):
                    if owner := lk.exact(declared, f):
                        edges += [(module, lk.primary[owner], 'imports-lazy', 'resolved', f, line) for line in at]
            if lk.mod_to_path.get(mod) == target:
                dst = mod
            elif mod not in lk.mod_to_path and mod != lk.primary[target] and target in lk.multi.get(mod, [lk.every.get(mod)]):
                dst = mod                              # an implicit second name a real import uses
                con.execute("INSERT OR IGNORE INTO node(id, file, module, qual, kind, sig, fp, build) VALUES(?,?,?,?,?,?,?,?)",
                            (mod, target, lk.primary[target], "", "alias", f"alias of {lk.primary[target]} (used by {f})",
                             "", 0))
                edges.append((mod, lk.primary[target], "alias", "resolved", f, 0))
            else:
                dst = lk.primary[target]               # an ambiguous name, as this importer means it
        if dst and dst.startswith("missing:"):
            con.execute("INSERT OR IGNORE INTO node(id, kind, sig, build) VALUES(?, 'missing', ?, 0)",
                        (dst, f"imported by {f}:{at[0]}"))
        if dst and dst != module:
            for line in at:                            # one edge per import statement
                kind = kind_as or ("imports-optional" if line in optional else "imports")
                edges.append((module, dst, kind, prov, f, line))
    for level, rmod, name, line in data.get("dirrel", []):   # `from . import X` that no package name anchors
        hit = lk.relative(f, level, rmod, name)
        if hit and hit[1] != module:
            edges.append((module, hit[1], "imports-optional" if line in optional else "imports", "resolved", f, line))
    ff = data.get("facts") or {}
    imports = ff.get("imports", {})
    scopes = [imports] + [fn.get("local_imports", {}) for fn in ff.get("functions", {}).values()]
    for table in scopes:                                   # names as the store knows them (primary module names),
        for local, target in list(table.items()):         # also for imports inside functions
            mod, sep, name = target.partition(":")
            path = lk.exact(mod, f, name) if mod in lk.multi else lk.mod_to_path.get(mod) or lk.every.get(mod)
            if path and lk.primary.get(path) != mod:
                table[local] = lk.primary[path] + sep + name
    own_rows = con.execute("SELECT qual, sig FROM node WHERE file=? AND kind='const' ORDER BY line", (f,)).fetchall()
    own = decide.own_env(own_rows)
    env = decide.module_env(own, imports, lk.own_env, lk.canon)
    bases = {q: decide.class_bases(sig) for q, sig in con.execute(
        "SELECT qual, sig FROM node WHERE file=? AND kind='class'", (f,))}
    calls, unres, resolved = _link_python_calls(lk, facts, f, data, ff.get('functions', {}))
    edges.extend(calls)
    edges.extend(_link_python_references(lk, facts, f, data))
    for nid, qual, cls, rawb in con.execute(
            "SELECT nid, qual, cls, raw FROM node WHERE file=? AND kind IN ('function','method')", (f,)).fetchall():
        raw = unpack(rawb)
        src = f"{module}:{qual}"
        lex = raw.get("lex", {})

        def target_of(name):
            if (qual, name) in resolved:
                return resolved[(qual, name)]
            t = _resolve_call(lk, facts, name, qual, f)
            return f"{lk.primary.get(t.partition('#')[0], '?')}:{t.partition('#')[2]}" if t else None
        feeds = {t for name in raw.get("feeds", []) if (t := target_of(name)) and t != src}
        edges += [(src, t, "feeds", "resolved", f, 0) for t in sorted(feeds)]
        cbases = bases.get(cls, [])
        local = (ff.get("functions", {}).get(qual) or {}).get("local_imports") or {}
        fimports = {**imports, **local} if local else imports      # `from plat.runtime import MIN_PYTHON` inside
        fenv = decide.module_env(own, fimports, lk.own_env, lk.canon) if local else env
        cenv = decide.class_env(fenv, cls, cbases)
        own_names = set(own)
        rows = [decide.fold_site(s, cenv, lex, module, cls, fimports, own_names, lk.canon, cbases)
                for s in raw.get("sites", [])]
        env_names = sorted(t[4:] for t in decide.env_tokens(raw, cenv, lex))
        sigs_of = []
        for r, s in zip(rows, raw.get("sites", [])):
            if r["pred"] and (t := target_of(r["pred"])):
                r["pred"] = t
            r["env"] = s.get("env", 0)
            sigs = decide.site_signatures(r, cenv, lex, raw.get("subj", ()), env_names)
            sigs_of += sigs
            sites.append((src, r["line"], r["field"], r["op"], r["const"], r["value"], r["vkind"], r["identity"],
                          r["lead"], r["neg"], r["pred"], f, json.dumps(sigs)))
        for line,kind,text in raw.get('results',[]):
            if text.strip().casefold() in ('','pass','error','ok'):
                continue
            signature = 'sg:r:'+text
            sigs_of.append(signature)
        for name in raw.get("consts", []):
            if (ident := decide.identity(name, module, cls, fimports, own_names, {}, lk.canon, bases=cbases)) in lk.consts:
                edges.append((src, ident, "reads", "resolved", f, 0))
        toks = decide.env_tokens(raw, cenv, lex)
        if raw.get("cargs"):                           # calls into a getenv wrapper name their variables
            toks |= decide.wrapper_env(raw["cargs"], cenv, lex, lambda call: lk.envp(target_of(call)))
        toks |= set(sigs_of) | {f"sg:cfg:{k[1]}"[:200] for k in data.get("keys", []) if k[0] == "config" and k[3] == qual}
        for tok in toks:
            posts.append((_tid(con, lk.tids, tok), nid))
    for kind, value, line, qual in data.get("keys", []):
        node = f"{module}:{qual}" if qual and not qual.startswith("<") else module
        keys.append((node, kind, str(value)[:200], line, f))
    seen, unique = set(), []
    for e in edges:                                    # ordinary links keep their first line; imports and refs keep sites
        key = (e[0], e[1], e[2], e[3], e[5] if e[2].startswith("imports") or e[2] == 'refers' else 0)
        if key not in seen:
            seen.add(key)
            unique.append(e)
    con.executemany("INSERT INTO edge VALUES(?,?,?,?,?,?)", unique)
    con.executemany("INSERT INTO site VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", sites)
    con.executemany("INSERT INTO key VALUES(?,?,?,?,?)", keys)
    con.executemany("INSERT OR IGNORE INTO post VALUES(?,?)", posts)
    con.executemany("INSERT INTO unres VALUES(?,?,?,?,?)", unres)


def _record_delta(con, snapshot: dict, readers: dict, build_no: int, redo, *, clock) -> None:
    """Delta rows of this build: removed, changed and added nodes of every file it re-read, including a
    new file, whose nodes are all `added` (design 3.7: new nodes are in the dirty set)."""
    files = {r[4] for r in snapshot.values()} | set(redo)
    now = {row[0]: row for row in _select_in(
        con, "SELECT id, fp, kind, shape, file, sig FROM node WHERE file IN ({bindings})",
        sorted(files), clock=clock, phase=f'delta lookup of {len(files)} files')}
    clock['phase'] = 'store changed and removed nodes'
    retired = {file for file in files if retired_source(file)}
    rows, gone = [], []
    for i, r in snapshot.items():
        if r[2] in ("missing", "alias") or r[4] in retired:
            continue
        if i not in now and not con.execute("SELECT 1 FROM node WHERE id=?", (i,)).fetchone():
            rows.append((build_no, i, "removed", r[1], None, r[5], None, r[4]))
            if r[2] in ("function", "method", "test", "class", "const"):    # anchors and tests may move
                gone.append((i, r[1], r[2], r[3], r[4], r[5], build_no, json.dumps(sorted(readers.get(i, ())))))
        elif i in now and now[i][1] != r[1]:
            rows.append((build_no, i, "changed", r[1], now[i][1], r[5], now[i][5], r[4]))
    for i, r in now.items():
        if i not in snapshot and r[2] not in ("missing", "alias"):
            rows.append((build_no, i, "added", None, r[1], None, r[5], r[4]))
    con.executemany("INSERT INTO delta VALUES(?,?,?,?,?,?,?,?)", rows)
    con.executemany("INSERT INTO gone VALUES(?,?,?,?,?,?,?,?)", gone)
    con.execute("DELETE FROM gone WHERE id IN (SELECT id FROM node)")
    con.execute("DELETE FROM delta WHERE build < ?", (build_no - 20,))


def _capabilities(con, files, root_diagnostics):
    """Inventory semantics are explicit: parsing never promises foreign execution."""
    languages = {}
    stored = parts(con, ('language', 'parser'))
    for path, error in con.execute('SELECT path,parse_error FROM file'):
        language = stored['language'].get(path, 'python')
        from .readers.registry import query_support
        record = languages.setdefault(language, dict(files=0, parsed=0, errors=0, native_home=language == 'python',
                    queries=query_support(language),
                    parser=stored['parser'].get(path, {'engine':'stdlib ast'})))
        record['files'] += 1
        record['errors' if error else 'parsed'] += 1
    unsupported = [path for path in files if Path(path).suffix.lower() in OTHER_SOURCE]
    from .readers.registry import available
    from .readers.context import config_files
    coverage = dict(languages=languages, available=available(), parser_inputs=config_files(files), unsupported_files=unsupported,
                    meaning='static source facts; grammar parse is not execution or complete semantic resolution')
    if root_diagnostics:
        coverage['root_diagnostics'] = [dict(subject=subject, error=error)
                                        for subject, error in dict.fromkeys(root_diagnostics)]
    return coverage
