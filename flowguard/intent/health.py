"""Structure health: the map checks that need no test run, and the open structure problems they leave.

Each check reads the one map (`MapHandle.writes()`, `value_sets()`, `queries()`, `children()`,
`schema_gaps()`, `label_tables()`, `call_tree()`): a value outside its declared set, a delete that leaves
restricting children, a column one description of a table lacks, two same-name functions whose bodies differ.
Every problem, old ones too, is an `Issue` with a stable name and its members, those this change added fresh;
`signals.deliver` gives each member its line. The owner's decision on an issue is a `.flowguard/known.toml` entry
that names it (`python -m flowguard known add NAME --act leave|ignore --why TEXT`, read by `signals.deliver`): one
with `act = "leave"` turns the issue's before lines into known lines and leaves it in the session brief's count, one
with `act = "ignore"` counts its members without a line where its family may be ignored and takes it out of that count
(`assess`). An issue keeps its name from run to run, so the entry keeps naming it.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re

from flowguard.map.common import is_test_file, read_source

LINES_ONLY = 0               # the rank of a finding only the 4.3 lines report: no brief count
BOOKKEEPING = {'id', 'createdat', 'updatedat', 'created_at', 'updated_at', 'createdbyid', 'updatedbyid',
               'created_by', 'updated_by', 'revision', 'version'}     # written by every writer on purpose
WRITER_FILES = 3             # files writing one field without an owner before it is an issue
# R99, R101: a change that adds a writer is told so once; which functions should write the field is a design matter.
WRITER_STEP = "which functions should write it may be the owner's decision; name it in your report"
SIMILAR_COPY = 0.8           # shape similarity for copy discovery and explicit lookups
UNNAMED_FEATURES = 16       # a larger minimum without the evidence of a shared name
COPY_PEER_PHASE = 'copy peer impact'
CREATING = ('create', 'createMany', 'createManyAndReturn', 'upsert:create', 'upsert:update', 'update', 'updateMany',
            'updateManyAndReturn', 'sql:insert', 'sql:update')   # code that makes or keeps rows of a table
DELETING = ('delete', 'deleteMany', 'nested:delete', 'nested:deleteMany', 'sql:delete')
INSERTING = ('create', 'createMany', 'createManyAndReturn', 'upsert:create', 'sql:insert')      # code that makes rows
RESTRICTING = ('NoAction', 'Restrict')
NO_KEY = 'no foreign key'       # a schema whose table has a relation's key columns but no @relation on them


@dataclass(frozen=True)
class Issue:
    """One finding (an open structure problem, and from 4.3 every other finding too): a stable name, its
    severity rank, a short name for the session brief, the problem with every place, the next step to copy,
    and the functions and files that touch it. A finding's identity is (name, the function of one part)."""
    name: str
    rank: int
    short: str
    text: str
    step: str
    nodes: frozenset = frozenset()
    files: frozenset = frozenset()
    # The 4.3 lines (`signals.deliver`)
    family: str = ''             # a key of `signals.FAMILIES` ('pair', 'values', 'delete', ...)
    subject: str = ''            # what the finding is about: 'together Project.leaderId', 'same ISO_WEEKS_IN_YEAR'
    parts: tuple = ()            # one (function, place, what, red_step) per member; function '' for a file-level finding,
                                 # place 'path:symbol' (or 'path:line') relative to the repository
    fresh: frozenset = frozenset()   # the members' functions absent from the baseline result: this change added them
    detail: tuple = ()           # further lines only `show --last` and `show NAME` print
    held: str = ''               # a fact a before line states as already true at task start, for a finding that breaks
                                 # no agreement ('Job.status has no writers agreement and 4 files write it')
    joint: str = ''              # the text of the one impact line of a finding this change added every member of, after
                                 # its subject ('a.py:f and b.py:f differ'); '' for a line per member
    broken: str = ''             # what a before line says of an old member after its place; '' for its family's
                                 # (`signals.BROKEN`): 'was a diverged copy of the reference at task start'
    held_files: tuple = ()       # files that established `held` at task start, including any removed since then
    review_sites: tuple = ()    # complete member sites supplied by the structural finding's owner
    review_facts: tuple = ()    # the finding owner's position-independent review evidence
    record_touched: bool = False  # this change touches the saved record a before finding is about, or what it names,
                                  # where `files` cannot show it (a rule whose entry it edits: `.flowguard/` is no file
                                  # of a change; a site file its exclude takes out of the map): the before line shows in
                                  # the daily block (8.0 severity policy; `sources.catalog_sites`)


def _findings():
    from .owners import Findings
    return Findings()


def _places(rows):
    return '  '.join(dict.fromkeys(f'{row["file"]}:{row["line"]}' for row in rows))


# ---- values outside a declared set (Prisma enums, SQL CHECK, JS/TS annotated members) --------------

def _foreign_writes(change, facts=None, *, baseline=False):
    """Write rows outside Python with a readable value, keyed for the gate by `Model.field`, each with its
    file's `package` (a guessed schema's set judges only some packages) and its `scope`: the schema in use
    whose enum judges it, or the file whose declaration of a TS type judges it (None: none). `baseline` reads
    the baseline code instead (`Change.baseline_writes`, and the typed members with the baseline's own constants
    and models), scoped by the schemas and types in use now."""
    from flowguard.structure.api import _module_stem
    graph = change.graph
    # The schemas in use that define a model (schema, its package, {field: enum values}), in path order; the
    # files that declare each TS type name, and those declaring a member with each of its sets.
    models, type_files, declaring = graph.prisma_fields_in_use(), graph.ts_type_files(), {}
    for row in graph.value_sets():
        if row['kind'] == 'ts-type':
            declaring.setdefault(row['field'], []).append(row['scope'])

    def schema_of(row, key, client):
        """A typed object of one schema's client output: that schema; any other write: the schema in use of
        its own package that types the field with an enum (the nearest package defining the model), unless the
        package's clients disagree (which client wrote it is unknown): two schemas type it with different enums,
        or one with a client of its own (a generator `output`, another database) types it as text. A schema that
        lacks the field, or a template without a client of its own that types it as text (SQLite has no enums),
        neither judges nor stands in the way; when no schema of the package types it with an enum, no enum
        judges it. A package with none: the first schema in use by path whose enum types the field."""
        model, _, field = key.partition('.')
        found = [(schema, package, fields, client_of) for schema, package, fields, client_of in models.get(model, ())]
        if client in {schema for schema, _, _, _ in found}:
            return client
        for package in graph._packages_up(row['file']):
            own = [(schema, fields, client_of) for schema, owner, fields, client_of in found if owner == package]
            if own:
                enums = [(schema, fields[field]) for schema, fields, _ in own if fields.get(field)]
                apart = any(field in fields and not fields[field] and client_of for _, fields, client_of in own)
                return enums[0][0] if enums and len({values for _, values in enums}) == 1 and not apart else None
        return next((schema for schema, _, fields, _ in found if fields.get(field)), None)

    def file_of(row, gate):
        """The file whose declaration of a TS type judges a typed object: its own file when that declares the
        type's name, else the module it imports the type from by a relative path when that one does, judged only
        by a set that file declares the member with; neither: the member's only set, none when it has several."""
        sets = declaring[gate]
        files = type_files.get(row['container'], frozenset()).union(*sets)
        if row['file'] in files:
            return row['file']
        imported = next((file for file in sorted(files) if row['type_from'] and _module_stem(file) == row['type_from']), None)
        if imported is not None:
            return imported
        return sets[0][0] if len(sets) == 1 else None

    typed, definitions = facts, None
    if baseline:
        # The baseline code: every file's writes as the baseline had them, resolved by its own definitions, and
        # the typed members of the files this change leaves alone and of the baseline bytes of the others.
        paths = change.baseline_paths()
        rows = change.baseline_writes()
        typed = [data for path, _, data in graph._kinds('language', 'typed_writes', 'dependencies') if path not in paths]
        typed += [record for record in map(change.old_facts, sorted(paths)) if record]
        definitions = change.baseline_definitions()
    else:
        rows = graph.writes(facts=facts) if facts is not None else change.writes()
    out = [dict(row, field=f'{row["model"]}.{row["field"]}', values=[v for v in row.get('values', ()) if v is not None],
                scope=schema_of(row, f'{row["model"]}.{row["field"]}', None))
           for row in rows if row.get('model') and not row.get('unclear') and row.get('language', 'python') != 'python'
           and row.get('values')]
    # gated by the TS type's own sets; a type the file imports from the Prisma client by its model's sets
    # (`model`: the imported model's name, also under an alias or a namespace)
    for row in graph.typed_writes(facts=typed, definitions=definitions):
        if not row.get('values'):
            continue
        key = f'{row["model"]}.{row["field"]}'
        if row['prisma']:
            extra = dict(scope=schema_of(row, key, row['schema']))
        else:
            gate = f'ts:{row["container"]}.{row["field"]}'
            extra = dict(gate=gate, scope=file_of(row, gate) if gate in declaring else None)
        out.append(dict(row, field=key, values=[v for v in row['values'] if v is not None], **extra))
    return [dict(row, package=graph.package(row['file'])) for row in out if row['values']]


# The kinds of set in the order that takes a field's plain problem name, `values:NAME`, the name 4.1 gave the
# one problem of each field: 4.1 read every Prisma enum first (a guessed schema's too), a CHECK only for a field
# without one, and a TS type only for a name with neither.
PLAIN_FIRST = ('prisma-enum', 'sql-check', 'ts-type')


def _issue_names(sets):
    """{(gate key, where): problem name} of every declared set: one problem per set, named without line
    numbers, so a name stays put across runs and when lines move. Of the sets of one name, an enum (of a
    schema in use before a guessed one), else the CHECK, else the TS type is `values:NAME` (the first by where
    it is declared among sets of one kind); each further set adds its `place`: the schema, the CHECK's
    description (a migrations folder, `prisma/migrations/`, or the .sql file), the first TS file declaring the
    member with it, the first file of a guessed set; and its values when one file declares two sets."""
    by_name, out = {}, {}
    for row in sets:
        by_name.setdefault(row['name'], []).append(row)
    for name, rows in by_name.items():
        rows, taken = sorted(rows, key=lambda row: (PLAIN_FIRST.index(row['kind']), row['guessed'], row['place'])), set()
        for index, row in enumerate(rows):
            issue = f'values:{name}' + (f':{row["place"]}' if index else '')
            if issue in taken:
                issue += ':' + '|'.join(map(str, row['values']))
            taken.add(issue)
            out[row['field'], row['where']] = issue
    return out


def _review_literals(values):
    """Keep the value gate's typed equality, including booleans distinct from numbers."""
    return tuple(sorted(((type(value).__name__, value) for value in values), key=repr))


def _review_prisma_fields(graph, target):
    """The mapped field and its table/namespace bindings, projected without other fields."""
    model, _, name = target.rpartition('.')
    rows = []
    for table in graph._models().by_name.get(model, ()):
        fields = [field for field in table['fields'] if field['name'] == name]
        database = table.get('review_database')
        if len(fields) != 1 or database is None:
            return ()
        field = fields[0]
        relation = field['relation']
        relation = (relation['name'], tuple(relation['fields']), tuple(relation['references'])) if relation else ()
        shape = (field['type'], field['column'], field['optional'], field['list'], field['on_delete'], relation)
        rows.append((f'{table["file"]}:{target}', table['kind'], table['table'], tuple(sorted(database.items())), shape))
    return tuple(sorted(rows, key=lambda row: row[0]))


def _review_prisma_source(row, evidence):
    """The unique direct reader row for the field this mapped Prisma write names."""
    field = row['field'].rpartition('.')[2]
    if row.get('nested') or not row.get('schema') or not row.get('db_column'):
        return None
    rows = [write for write in evidence.get('writes', ()) if write.get('via') == 'prisma'
            and write['call_line'] == row['call_line']
            and write['accessor'] == row['accessor'] and write['method'] == row['method']
            and write['path'] == [field]]
    matched = [write for write in rows if all(write[key] == row[key] for key in ('node', 'line', 'column'))]
    if len(matched) == 1 and (len(rows) == 1 or all('call_column' in write for write in rows)):
        return matched[0]
    return None


def _review_value_write(graph, row):
    """The stable written value evidence, tied to the gate's actual type/client and source occurrence."""
    from .owners import position_spelling, row_function

    identity = row_function(row)
    site = position_spelling(graph, identity)
    if site == identity:
        return None
    evidence = graph.file_facts(row['file']) or {}
    if row.get('how') == 'prisma':
        raw = _review_prisma_source(row, evidence)
        parameters, hidden = graph._review_writer_scope(row, evidence)
        if raw is None or row['receiver'] not in parameters:
            return None
        binding = (row['kind'], row['schema'], row['table'], row['db_column'], row['accessor'], row['receiver'])
    elif 'container' in row:
        rows = [item for item in evidence.get('typed_writes', ())
                if all(item[key] == row[key] for key in ('container', 'node', 'line', 'column'))
                and item['field'] == row['field'].rpartition('.')[2]]
        if len(rows) != 1 or rows[0].get('refs'):
            return None
        raw, hidden = rows[0], set()
        binding = (row['container'], row['prisma'], row['schema'], row['type_from'])
    else:
        return None
    literals, bindings = graph._review_writer_values(dict(raw, partial=False), hidden)
    actual = _review_literals(value for value in literals if value is not None)
    if actual != _review_literals(row['values']):
        return None
    return (site, binding, row['field'], row['scope'], row['package'], bool(raw.get('partial')),
            actual, bindings)


def _review_enum_domain(graph, declared):
    """Which live schemas contribute this enum and its database spellings, including split schemas."""
    from ..structure.readers.prisma import schema_folders

    model, _, name = declared['name'].rpartition('.')
    sites, enums = [], []
    for schema in schema_folders(graph._live_prisma()):
        if not declared['guessed'] and schema['file'] not in declared['scope']:
            continue
        for table in schema['models']:
            if table['name'] != model:
                continue
            types = {field['type'] for field in table['fields'] if field['name'] == name}
            for enum in schema['enums']:
                if enum['name'] not in types or enum['file'] not in declared['files']:
                    continue
                if _review_literals(field['name'] for field in enum['fields']) != _review_literals(declared['values']):
                    continue
                members, database = enum.get('review_members'), enum.get('review_database')
                if members is None or database is None:
                    return (), ()
                site = f'{enum["file"]}:{enum["name"]}'
                sites.append(site)
                enums.append((site, schema['file'], schema['provider'], table['file'], tuple(sorted(database.items())),
                              tuple(sorted(map(tuple, members)))))
    if not enums or {site.rpartition(':')[0] for site in sites} != set(declared['files']):
        return (), ()
    return tuple(sites), tuple(sorted(enums))


def _review_type_domain(graph, declared):
    """Name the typed member's declaration and the unique source of a closed set it uses."""
    container, _, name = declared['name'].rpartition('.')
    sites, positions, origins = [], [], set()
    allowed = _review_literals(declared['values'])
    for file in declared['scope']:
        evidence = graph.file_facts(file) or {}
        members = []
        for member in evidence.get('typed_fields', ()):
            if (member['container'], member['field']) != (container, name):
                continue
            if member['kind'] == 'union':
                values, origin_file, origin_name = member['values'], file, ''
            else:
                values, origin = graph._ts_values(member['of'], file, review=True)
                if not values or not origin['review']:
                    continue
                origin_file, origin_name = origin['file'], origin['name']
                definitions = [item for item in graph._ts_sets().get(origin_name, ()) if item['file'] == origin_file]
                if len(definitions) != 1 or definitions[0]['kind'] == 'alias':
                    return (), ()
            if _review_literals(values) == allowed:
                members.append((origin_file, origin_name, member.get('of', ''), member['optional']))
        if len(members) != 1:
            return (), ()
        origin_file, origin_name, reference, optional = members[0]
        site = f'{file}:{container}'
        sites.append(site)
        if origin_name:
            sites.append(f'{origin_file}:{origin_name}')
        origins.add(origin_file)
        positions.append((site, name, origin_file, origin_name, reference, optional))
    return (tuple(sites), tuple(sorted(positions))) if origins == set(declared['files']) else ((), ())


def _review_value_basis(graph, gate, declared, items):
    """Complete witness to this interpreted value domain and every outside-set write occurrence."""
    kind, name = declared['kind'], declared['name']
    fields = () if kind == 'ts-type' else _review_prisma_fields(graph, name)
    if kind != 'ts-type' and not fields:
        return (), ()
    if kind == 'sql-check':
        checks = graph.review_check_sources(name)
        if len({namespace for _, _, _, namespace, _, _, _ in checks}) != 1:
            return (), ()
        domain_sites = tuple(f'{file}:{table}.{column}' for _, file, table, _, column, _, _ in checks)
        domain = tuple((description, file, table, namespace, column, _review_literals(values), mode)
                       for description, file, table, namespace, column, values, mode in checks)
    elif kind == 'prisma-enum':
        domain_sites, domain = _review_enum_domain(graph, declared)
    else:
        domain_sites, domain = _review_type_domain(graph, declared)
    if not domain or any(row['function'] == '<module>' for row, _ in items):
        return (), ()
    writes = []
    sites = {*domain_sites, *(site for site, *_ in fields)}
    for row, value in items:
        write = _review_value_write(graph, row)
        if write is None:
            return (), ()
        sites.add(write[0])
        sites.update(f'{file}:{name}' for _, _, file, name in write[-1])
        writes.append((write, _review_literals((value,))[0]))
    policy = (kind, gate, declared['guessed'], declared['fold'], declared.get('collation', ''),
              tuple(sorted(declared['scope'])), tuple(sorted(declared['excluded_packages'])),
              _review_literals(declared['values']))
    return tuple(sorted(sites)), (policy, fields, tuple(sorted(domain, key=repr)), tuple(sorted(writes, key=repr)))


def values(change):
    """A value written outside its declared set is a `values` finding, one member per function writing it; a member
    is new where its function writes that value outside the set more often than the baseline code did. One gate
    decides (`anchors.outside_sets`)."""
    from .anchors import declared_sets, outside_sets
    from .owners import place, row_function
    found = _findings()
    found.ran.add('values')
    sets = change.graph.value_sets()
    if not sets:
        return found
    names = _issue_names(sets)
    table = declared_sets((), foreign=sets)
    outside = list(outside_sets(table, _foreign_writes(change)))
    if not outside:
        return found
    key = lambda row, declared, value: (row['file'], row_function(row), row['field'], declared['where'], repr(value))
    now = Counter(key(row, declared, value) for row, declared, value in outside)
    # The 4.3 baseline (D2): the sets declared now, applied to the baseline code with its own constants and schemas.
    # A write is new when its function writes that value outside the set more often than the baseline code did; a
    # set this change narrows over writes that were already there leaves them old.
    then = None if not change.baseline else now if not change.baseline_paths() else Counter(
        key(row, declared, value) for row, declared, value in outside_sets(table, _foreign_writes(change, baseline=True)))
    by_field = {}
    for row, declared, value in outside:
        by_field.setdefault((row.get('gate', row['field']), declared['where']), (declared, []))[1].append((row, value))
    for (gate, where), (declared, items) in sorted(by_field.items()):
        name, issue_name = declared['name'], names[gate, where]
        allowed = '|'.join(map(str, declared['values']))
        text = ('Value outside the declared set: ' + '  '.join(f'{row["file"]}:{row["line"]} {name}={value!r}' for row, value in items)
                + f'; allowed {allowed} ({where})')
        step = 'use a value from the declared set; to add a value, change its declaration first (' + where + ')'
        members = {}
        for row, value in items:
            members.setdefault(row_function(row), (row, {}))[1].setdefault(repr(value), (row, declared, value))
        declared_values = '|'.join(map(repr, declared['values']))
        parts = tuple((function, place(row), 'writes ' + ', '.join(written) + f' outside {declared_values}', 'use a declared value')
                      for function, (row, written) in sorted(members.items()))
        new = frozenset(function for function, (_, written) in members.items() if then is not None
                        and any(now[key(*item)] > then[key(*item)] for item in written.values()))
        sites, facts = (_review_value_basis(change.graph, gate, declared, items)
                        if 'values' in change.review_families and not new else ((), ()))
        found.issues.append(Issue(issue_name, 1, f'value {name}', text, step,
                                  frozenset(row_function(row) for row, _ in items), frozenset(row['file'] for row, _ in items),
                                  family='values', subject=f'values {items[0][0]["field"]}',
                                  parts=parts, fresh=new, detail=(f'declared at {where}',),
                                  review_sites=sites, review_facts=facts))
    return found


# ---- deletes that leave restricting children (Prisma) --------------------------------------------

def _db_review_live(graph, file, tests, *, ignore_archives):
    return file not in tests and not is_test_file(file) and not (ignore_archives and graph.archived(file))


def _db_review_covered(graph, tests, *, ignore_archives):
    """An absence is reviewable only within the production sources the readers could cover."""
    def live(file):
        return _db_review_live(graph, file, tests, ignore_archives=ignore_archives)

    coverage = graph.capabilities()
    unread = graph.con.execute("SELECT path FROM file WHERE coalesce(sha, '') = '' OR coalesce(parse_error, '') <> ''")
    return not (coverage.get('root_diagnostics') or any(live(file) for (file,) in unread)
                or any(live(file) for file in (*coverage.get('unsupported_files', ()), *graph._retired_paths))
                or any(live(file) and schema.get('unread') for file, schema in graph._schema_rows()))


def _db_review_model(graph, model):
    """The unambiguous Prisma table binding, without the datasource URL or unrelated columns."""
    from ..structure.readers.prisma import lower_first, schema_folders

    models = graph._models()
    descriptions = models.by_name.get(model, ())
    if len(descriptions) != 1 or models.by_accessor.get(lower_first(model)) != model:
        return None
    description = descriptions[0]
    database = description.get('review_database')
    if description['kind'] != 'model' or database is None:
        return None
    if 'review_db_schemas' not in graph._derived:
        schemas = [dict(schema, file=file) for file, schema in graph._schema_rows()]
        graph._derived['review_db_schemas'] = {
            file: (schema['provider'], tuple(sorted(schema['outputs'])))
            for schema in schema_folders(schemas) for file in schema['files']
        }
    file = description['file']
    return (f'{file}:{model}', lower_first(model), description['table'], tuple(sorted(database.items())),
            graph._derived['review_db_schemas'][file])


def _db_row_facts(graph, rows, *, sites):
    """The mapped operations, without positions, expression text or unrelated argument values."""
    from .deps import digest

    operations = []
    for row in rows:
        how = row.get('how', 'prisma')
        receiver = row.get('receiver') or ''
        selector = row.get('selector')
        if how == 'prisma':
            evidence = graph.file_facts(row['file']) or {}
            scope = row if 'call_line' in row else dict(row, call_line=row['line'])
            parameters, hidden = graph._review_writer_scope(scope, evidence)
            selector = graph._review_writer_selector(row, parameters, hidden)
            if receiver not in parameters or selector is None:
                return None
            sites.update(f'{fact[1]}:{fact[2]}' for _, fact in selector if fact[0] == 'imported literal')
        elif selector is not None:
            selector = tuple((key, digest(value)) for key, value in selector)
        operations.append((row['file'], row['function'], how, row['method'], row.get('kind'), row['model'],
                           row.get('accessor'), row.get('table'), row.get('schema'), row.get('field'), row.get('db_column'),
                           digest(receiver) if receiver else '', bool(row.get('nested')), bool(row.get('loop')), selector,
                           tuple(row.get('keys', ())), tuple(row.get('counts', ())), tuple(row.get('loads', ())),
                           bool(row.get('projection_only')), bool(row.get('partial')), None in (row.get('values') or ()),
                           tuple(mark[-1] for mark in row.get('conditional', ()))))
    return tuple(sorted(operations, key=repr))


def _restricts(child):
    """NoAction/Restrict, or no onDelete on a relation whose key can never be null (Prisma's default
    Restrict, also under an optional relation field; a relation whose key fields are all optional defaults
    to SetNull and does not block the delete)."""
    return child['on_delete'] in RESTRICTING or not child['on_delete'] and child['required']


def _handled(child, parent, rows, queries, back):
    """Does a write or read delete, clear, repoint or count the child's rows of this parent?"""
    keys = set(child['keys']) | {child['relation']}
    for row in rows:
        if row.get('model') != child['child']:
            continue
        if row['kind'] in DELETING or row['kind'] == 'disconnect':
            return True
        if row['field'] not in child['keys'] or row.get('partial'):
            continue
        if None in (row.get('values') or ()):
            return True
        if row['kind'] in ('update', 'updateMany') and any(key == row['field'] for key, _ in row.get('selector') or ()):
            return True
    for row in queries:
        if row.get('projection_only'):
            continue
        if row.get('model') == child['child'] and set(row['keys']) & keys:
            return True
        if row.get('model') == parent and ('*' in row['counts'] or set(row['counts']) & back or set(row['loads']) & back):
            return True
    return False


def _registry_evidence(models, child, guards):
    """The count sites for this foreign key, when every grouped delete passes the referenced key to a guard."""
    references = {tuple(field['relation']['references'])
                  for description in models.by_name.get(child['child'], ()) if description['file'] == child['file']
                  for field in description['fields'] if field['name'] == child['relation'] and field.get('relation')}
    if len(child['keys']) != 1 or len(references) != 1:
        return []
    counts = []
    for guard in guards:
        if (guard['key'],) not in references:
            return []
        matched = [row for row in guard['counts'] if row['model'] == child['child'] and tuple(row['keys']) == child['keys']]
        if not matched:
            return []
        counts.extend(matched)
    return counts


def _registry_children(change, models, parent, function, name, member, calls, children, registry):
    """Keep certainty only about unguarded relations and save the exact uncertain ones as a coverage line."""
    from .signals import UNTOUCHED_COMPARISON, not_compared

    guards = [registry.get((row['file'], row['line'], row['column'])) for row in calls]
    if not all(guards):
        return children, None
    open_children, uncertain = {}, {}
    evidence_files = {row['file'] for row in calls}
    for model, relations in children.items():
        for relation in relations:
            if counts := _registry_evidence(models, relation, guards):
                uncertain[f"{model}.{relation['keys'][0]}"] = counts
                evidence_files.add(relation['file'])
                evidence_files.update(row['file'] for row in counts)
            else:
                open_children.setdefault(model, []).append(relation)
    if not uncertain:
        return children, None
    detail = [f"awaited guard at {guard['guard']}; registry dispatch at {guard['dispatch']}" for guard in guards]
    count_sites = {f"{row['file']}:{row['line']}" for rows in uncertain.values() for row in rows}
    for key, rows in uncertain.items():
        detail.extend(f"{key} count at {row['file']}:{row['line']}" for row in rows)
    if not change.files.intersection(evidence_files):
        detail.append(UNTOUCHED_COMPARISON)
    places = tuple(dict.fromkeys([*(f"{row['file']}:{row['line']}" for row in calls),
                                 *(guard['guard'] for guard in guards), *(guard['dispatch'] for guard in guards),
                                 *sorted(count_sites)]))
    subject = f"delete {parent} in {function}: could not verify registry counts for {', '.join(uncertain)}"
    return open_children, not_compared(subject, detail, finding=name, function=member, places=places, needs_review=True)


def _delete_review(graph, parent, calls, children, open_children, creators, links, scope, tree):
    """The actual restricting links, row origins and local operation where no cleanup was found."""
    from .anchor_syntax import _declared_name
    from .owners import named
    from ..structure.store import unpack

    parent_binding = _db_review_model(graph, parent)
    if parent_binding is None or 'name' in tree.values():
        return (), ()
    sites, relations = set(), []
    models = graph._models()
    for child in children:
        model, relation = child['child'], child['relation']
        binding = _db_review_model(graph, model)
        definition, description = models.field(model, relation)
        if binding is None or definition is None or description['file'] != child['file']:
            return (), ()
        link = definition['relation']
        keys = [(models.field(model, key)[0], models.field(parent, ref)[0])
                for key, ref in zip(child['keys'], link['references'])]
        if len(keys) != len(child['keys']) or len(keys) != len(link['references']) or any(
                field is None for pair in keys for field in pair):
            return (), ()
        site = f'{child["file"]}:{model}.{relation}'
        sites.add(site)
        back = tuple(sorted(field['name'] for field in models.by_name[parent][0]['fields'] if field['type'] == model))
        columns = tuple(tuple((field['name'], field['column'], field['type'], field['optional']) for field in pair)
                        for pair in keys)
        relations.append((site, binding, link['name'], columns, child['on_delete'], child['required'],
                          child['nullable'], back, child in open_children.get(model, ())))
    child_models = {child['child'] for child in children}
    related = {parent, *child_models}
    relevant = [row for row in scope if row.get('model') in related or row.get('model') is None]
    if any(row.get('kind') == 'sql:?' or row.get('how') == 'prisma' and not row.get('model')
           or row.get('model') in related and not row.get('projection_only') and
           (row.get('unclear') or row.get('unresolved') or row.get('unresolved_fields') or row.get('selector', ()) is None)
           for row in relevant):
        return (), ()
    covered = {(row['file'], row.get('call_line', row['line']), '.'.join((row['receiver'], row['accessor'], row['method'])))
               for row in scope if row.get('model') and row.get('accessor') and row.get('receiver')}
    for ident in tree:
        node = graph.con.execute("SELECT file,qual,raw FROM node WHERE id=? AND kind IN ('function','method')", (ident,)).fetchone()
        if node is None:
            return (), ()
        file, qual, raw = node
        symbol = _declared_name(file, qual, unpack(raw))
        sites.add(f'{file}:{symbol}')
        if any(not call.get('resolved') and (file, call['line'], call['text']) not in covered
               for call in (graph.file_facts(file) or {}).get('syntax_calls', ()) if named(call['node']) == ident):
            return (), ()
    self_keys = {key for child in children if child['child'] == parent and child['nullable'] for key in child['keys']}
    operations = tuple(_db_row_facts(graph, rows, sites=sites) for rows in (
        calls, (row for row in relevant if row.get('model')),
        (row for model in child_models for row in creators.get(model, ())),
        (row for key in self_keys for row in links.get((parent, key), ())),
    ))
    if any(group is None for group in operations):
        return (), ()
    return tuple(sorted(sites)), (parent_binding, tuple(sorted(relations)), *operations)


def deletes(change):
    """A Prisma delete of a parent whose restricting children (NoAction/Restrict) are not deleted, nulled
    or counted anywhere in the same operation: the function's callers three levels up and what they call
    three levels down (JS/TS calls resolved by name). Tables the code never creates rows in are left out, and
    so is a self relation whose parent key can be null (a tree) unless one row is deleted and code creates rows
    with that self reference. One finding per (function, parent), new when this change adds it."""
    from .owners import named, operation, place, row_function
    found = _findings()
    found.ran.add('delete')
    graph = change.graph
    models = graph._models()
    if not models.by_name:
        return found
    writes = [row for row in change.writes() if row.get('how') in ('prisma', 'sql')]
    rows = [row for row in writes if row.get('model')]
    tests = {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    # A table no production code creates or updates rows in (only deletes or counts them) holds no rows the
    # code makes; its restricting relations are left out.
    created = {}
    for row in rows:
        if (row['file'] not in tests and not is_test_file(row['file']) and
                (row['kind'] in CREATING or row['kind'].startswith(
                    ('nested:create', 'nested:upsert', 'nested:update', 'nested:connectOrCreate')))):
            created.setdefault(row['model'], []).append(row)
    all_queries = graph.queries()
    queries = [row for row in all_queries if row.get('model')]
    registry = None
    by_function = {}
    for row in [*writes, *all_queries]:
        by_function.setdefault(row_function(row), []).append(row)
    groups = {}
    for row in rows:
        if row['kind'] not in DELETING[:4] or row.get('how') != 'prisma' or row['file'] in tests:
            continue
        groups.setdefault((row['file'], row['function'], row['model'], row_function(row)), []).append(row)
    # Rows production code creates or keeps with a self reference set (`parentDemandId: id`): a tree of that table.
    trees = {}
    for row in rows:
        if (row['file'] not in tests and not is_test_file(row['file'])
                and (row['kind'] in CREATING or row['kind'] == 'connect'
                     or row['kind'].startswith(('nested:create', 'nested:upsert', 'nested:connect')))
                and not (row.get('values') and not row.get('partial') and all(value is None for value in row['values']))):
            trees.setdefault((row['model'], row['field']), []).append(row)
    complete = 'delete' in change.review_families and groups and _db_review_covered(graph, tests, ignore_archives=False)
    for (file, function, parent, ident), calls in sorted(groups.items()):
        # A self relation whose parent key can be null (a tree's parent: the root has none) is read only for a
        # delete of one row, outside a loop, of a table whose rows code links into a tree: a deleteMany or a
        # loop in hierarchy order removes children with their parents in ways this reading does not follow.
        one_row = any(row['kind'] in ('delete', 'nested:delete') and not row.get('loop') for row in calls)
        children = [child for child in graph.children(parent) if _restricts(child) and child['child'] in created
                    and not (child['child'] == parent and child['nullable']
                             and not (one_row and any((parent, key) in trees for key in child['keys'])))]
        if not children:
            continue
        tree = operation(graph, ident)
        scope = [item for node in tree for item in by_function.get(node, ())]
        own = {(row['file'], row['call_line']) for row in calls}      # a delete never handles its own children
        near = [item for item in scope if item.get('model') and (item['file'], item.get('call_line')) not in own]
        back = {field['name'] for description in models.by_name.get(parent, []) for field in description['fields']}
        open_children = {}
        for child in children:
            fields = {field['name'] for description in models.by_name.get(parent, []) for field in description['fields']
                      if field['type'] == child['child']}
            if not _handled(child, parent, [item for item in near if 'kind' in item], [item for item in near if 'counts' in item],
                            fields & back):
                open_children.setdefault(child['child'], []).append(child)
        if not open_children:
            continue
        name, member = f'delete:{file}:{function}:{parent}', named(ident)
        unchecked = None
        if registry is None:
            registry = graph._delete_registry(queries)
        if registry:
            open_children, unchecked = _registry_children(change, models, parent, function, name, member, calls, open_children, registry)
            if unchecked is not None:
                found.lines.append(unchecked)
            if not open_children:
                continue
        by_name = 'name' in tree.values()
        parts = []
        for child_name, relations in open_children.items():
            keys = [key for relation in relations for key in relation['keys']]
            parts.append(child_name + (f' ({len(keys)} foreign keys: {", ".join(keys)})' if len(keys) > 1 else ''))
        actions = '/'.join(dict.fromkeys(relation['on_delete'] or 'Restrict' for items in open_children.values() for relation in items))
        text = (f'Delete leaves child rows: {_places(calls)} {function} deletes {parent}; {actions} child tables {", ".join(parts)} '
                f'are not deleted, cleared or counted in the same operation' + (' (calls resolved by name)' if by_name else ''))
        step = ('delete or clear these child rows first, or count them and reject deletion; if the database is meant to reject '
                f'the delete, {_leave(name)}')
        fresh = bool(change.baseline) and (file in change.files and _fresh_delete(change, file, function, parent)
                                          or bool(change.files & {child['file'] for items in open_children.values() for child in items}))
        child_models = {child['child'] for child in children}
        cleanup = sorted({(row['file'], row.get('call_line', row['line']), row['function'], row['model'], row['kind'])
                          for row in near if 'kind' in row and row.get('model') in child_models
                          and (row['kind'] in DELETING or row['kind'] in ('update', 'updateMany', 'disconnect'))})
        detail = [f'delete at {_places(calls)}']
        detail.extend(f'{model}.{kind} in {function} ({rel}:{line})' for rel, line, function, model, kind in cleanup)
        if not cleanup:
            detail.append('none in the operation: callers 3 up / 3 down')
        what = (f'deletes {parent}; {actions} child tables {", ".join(parts)} are not deleted, cleared or counted in the same operation'
                + (' (calls resolved by name)' if by_name else ''))
        detail.extend(f'{child} ({", ".join(relation["keys"])}, {relation["on_delete"] or "Restrict"})'
                      for child, relations in open_children.items() for relation in relations)
        sites, facts = ((), ())
        if complete and not fresh and unchecked is None:
            sites, facts = _delete_review(graph, parent, calls, children, open_children, created, trees, scope, tree)
        found.issues.append(Issue(name, 4, f'delete {parent} ({function})', text, step,
                                  frozenset({member}), frozenset({file}),
                                  family='delete', subject=f'delete {parent}', parts=((member, place(calls[0]), what, step),),
                                  fresh=frozenset({member}) if fresh else frozenset(), detail=tuple(detail),
                                  review_sites=sites, review_facts=facts))
    return found


def _fresh_delete(change, file, function, parent):
    """Did the baseline version of this file lack a delete of `parent` in `function`?"""
    facts = change.old_facts(file)
    if not facts:
        return True
    old = [row for row in change.graph.writes(facts=[facts]) if row.get('model') == parent and row['function'] == function
           and row['kind'] in DELETING[:4]]
    return not old


def _leave(name):
    """The part of a structure finding's step that records it as left on purpose: `known add` writes the known.toml
    entry from the finding's places in the last run."""
    return f'python -m flowguard known add {name} --act leave --why TEXT records that'


# ---- columns one description of a table lacks -----------------------------------------------------

def _schema_files(graph, *names):
    """The files of these descriptions: a file is itself, a Prisma schema folder (`prisma/schema/`, `./` at
    the root; `readers.prisma.schema_folders`) its Prisma files; a migrations folder has none."""
    import posixpath
    folders = {'' if name == './' else name[:-1] for name in names if name.endswith('/')}
    return frozenset({name for name in names if not name.endswith('/')}
                     | {row['file'] for row in graph.schemas() if row.get('kind') == 'prisma' and posixpath.dirname(row['file']) in folders})


def _short_path(path):
    """A description's last path part for the session brief: a file's name, a folder's name (`migrations`,
    `schema` of `prisma/schema/`); the repository root's schema folder stays `./`."""
    name = path.rstrip('/').rpartition('/')[2]
    return path if name in ('', '.') else name


def _sql_tables_edited(change, file):
    """The tables (casefolded) whose statements this change edits in one SQL file (gate-7, R99: a one-line edit of
    Planning Tool's assignments CHECK in azure-sql-setup.sql gave `before` lines for the declarations of six other
    tables of that file and for its columns finding): a table whose CREATE TABLE, ALTER TABLE or DROP TABLE lines
    (`sql.table_statements`, a comment inside them too) differ from the baseline's, or that the baseline file lacks;
    every table of the file when the baseline lacks the file (under its name before a rename). No table without a
    baseline, or when the change leaves the file as it was or removes it. Read once per file."""
    from flowguard.map.common import normalize_newlines
    from ..structure.readers.sql import table_statements

    def edited():
        if not change.baseline or file not in change.files or not (change.graph.root / file).is_file():
            return frozenset()
        now = table_statements(normalize_newlines((change.graph.root / file).read_bytes()).decode('utf-8-sig', errors='replace'))
        raw = change.graph._baseline_bytes(change.baseline, {new: old for old, new in change.renamed().items()}.get(file, file))
        then = table_statements(normalize_newlines(raw).decode('utf-8-sig', errors='replace')) if raw is not None else {}
        return frozenset(table for table in now.keys() | then.keys() if now.get(table) != then.get(table))
    return change.held(('sql tables edited', file), edited)


def sql_touched(change, files, tables):
    """The files of a finding about `tables` (casefolded names) that this change touches it through: a SQL file only
    when the change edits a statement of one of those tables in it (`_sql_tables_edited`), any other file as it is
    (gate-7: an old problem of one table is not pushed by an edit of another table's statements in the same file)."""
    return frozenset(file for file in files if not file.endswith('.sql') or _sql_tables_edited(change, file) & tables)


def _gap_key(item):
    return item['table'].casefold(), item['description'], item['schema']


def _schema_review(graph, rows):
    proofs = [row.get('review') for row in rows]
    if not proofs or any(proof is None for proof in proofs):
        return {}
    checked = graph._derived.setdefault('review_schema_inputs', {})
    for path in sorted({path for proof in proofs for path in proof['files']}):
        if path not in checked:
            mapped = graph.con.execute('SELECT sha, parse_error FROM file WHERE path = ?', (path,)).fetchone()
            checked[path] = bool(mapped and mapped[0] and not mapped[1])
        if not checked[path]:
            return {}
    return dict(review_sites=tuple(sorted({site for proof in proofs for site in proof['sites']})),
                review_facts=tuple(proof['facts'] for proof in proofs))


def columns(change):
    """Columns (and tables) one description has and another lacks (`MapHandle.schema_gaps()`): one issue per pair of
    descriptions with every table and column, new when this change adds a gap; a SQL description touches it only
    where this change edits the statements of one of those tables (`sql_touched`)."""
    found = _findings()
    found.ran.add('columns')
    gaps = change.graph.schema_gaps(include_review='columns' in change.review_families)
    if not gaps:
        return found
    before = None
    changed = {item for item in change.files if item.endswith(('.prisma', '.sql'))}
    if change.baseline and changed:
        schemas = []
        for row in change.graph.schemas():
            if row['file'] in changed:
                facts = change.old_facts(row['file'])
                if facts.get('schema'):
                    schemas.append(dict(facts['schema'], file=row['file']))
            else:
                schemas.append(row)
        before = {(_gap_key(item), name) for item in change.graph.schema_gaps(schemas)
                  for name in [*item['missing'], *item['extra']]}
    pairs = {}
    for item in gaps:
        pairs.setdefault((item['description'], item['schema']), []).append(item)
    for (description, schema), items in sorted(pairs.items()):
        parts, fresh = [], False
        for item in items:
            if item['kind'].endswith('-table'):
                parts.append(f'missing table {item["table"]}')
            else:
                parts.append(f'{item["table"]}' + (f' ({item["file"]}:{item["line"]})' if item.get('file') else '')
                             + (f' missing {", ".join(item["missing"])}' if item['missing'] else '')
                             + (f'{"; " if item["missing"] else " "}extra {", ".join(item["extra"])}' if item.get('extra') else ''))
            fresh = fresh or before is not None and any((_gap_key(item), name) not in before
                                                         for name in [*item['missing'], *item['extra']])
        text = f'Columns missing between descriptions: {description} against {schema}: ' + '; '.join(parts)
        step = f'add the missing columns and tables; if this description is obsolete, mark it unused or remove it ({description})'
        found.issues.append(Issue(f'columns:{description}~{schema}', 3, f'missing columns {_short_path(description)}',
                                  text, step, frozenset(), sql_touched(change, _schema_files(change.graph, schema, description),
                                                                       {item['table'].casefold() for item in items}),
                                  family='columns', subject=f'columns {description} against {schema}',
                                  parts=(('', description, 'lacks ' + '; '.join(_ascii_part(part) for part in parts), step),),
                                  fresh=frozenset({''}) if fresh else frozenset(),
                                  **_schema_review(change.graph, items)))
    return found


def _ascii_part(text):
    from .owners import _ascii
    return _ascii(text).strip()


def delete_rules(change):
    """Relations whose delete rule differs between two Prisma schemas of one database, a side without the
    foreign key included (`MapHandle.schema_delete_rules()`): code tested against one deletes rows the other
    refuses to delete, or nulls what the other keeps. One issue per pair, named by its two schemas (a file, or
    a schema folder `prisma/schema/`) in path order (whichever the pair is read against), listing every
    relation, new when this change adds a relation that differs."""
    from .owners import _counted
    found = _findings()
    found.ran.add('ondelete')
    rules = change.graph.schema_delete_rules(include_details=True, include_review='ondelete' in change.review_families)
    if not rules:
        return found

    def idents(item, relation):
        """One relation of one pair by its foreign key and by its name, whichever file the pair is read
        against: a relation is new only when neither was there with the same rules (a `@map` or `@@map`
        added to both schemas changes the key and keeps the name; a model renamed under its `@@map` keeps
        the key)."""
        name, rule, other, key = relation
        pair, rules = frozenset((item['schema'], item['description'])), frozenset({(item['schema'], rule), (item['description'], other)})
        return {(pair, 'key', key, rules), (pair, 'name', name, rules)}

    def action(rule, side):
        return NO_KEY if rule is None else rule + (' (default)' if side['default'] else '')

    def listed(relations, details):
        parts = []
        for row in relations:
            name, rule, other, _ = row
            schema, description = details[row]
            parts.append(f'{name} ({action(rule, schema)} / {action(other, description)})')
        return ', '.join(parts)

    before = None
    changed = {item for item in change.files if item.endswith('.prisma')}
    if change.baseline and changed:
        schemas = []
        for row in change.graph.schemas():
            facts = change.old_facts(row['file']) if row['file'] in changed else None
            if facts is None:
                schemas.append(row)
            elif facts.get('schema'):
                schemas.append(dict(facts['schema'], file=row['file']))
        before = set().union(*(idents(item, relation) for item in change.graph.schema_delete_rules(schemas)
                               for relation in item['relations']))
    for item in rules:
        schema, description, relations = item['schema'], item['description'], item['relations']
        details = dict(zip(relations, item['relation_details']))
        detail = [f'parentheses show the rule of {schema} first, then that of {description}']
        for side, path in enumerate((schema, description)):
            provider = details[relations[0]][side]['provider'] or 'provider unspecified'
            keys = [f'{row[0]} {details[row][side]["key"] or NO_KEY}: {action(row[side + 1], details[row][side])}'
                    for row in relations]
            detail.append(f'{path} ({provider}): ' + '; '.join(keys))
        head = f'onDelete differs: {description} against {schema}: '
        legend = f'parentheses show {schema}\'s rule first, then this description\'s rule'
        count = _counted(len(relations), 'relation')
        text = head + f'{count} ({legend}): ' + listed(relations, details)
        name = 'ondelete:' + '~'.join(sorted((schema, description)))
        step = ('the schemas give these relations different deletion rules; whether they must differ is the owner\'s decision '
                f'(SQL Server can disallow multiple cascade paths); {_leave(name)}')
        fresh = [relation for relation in relations if before is not None and before.isdisjoint(idents(item, relation))]
        what = (f'differs on {count} from {schema}'
                + (f', {len(fresh)} added in this change' if fresh else '') + ': ' + _ascii_part(listed(fresh or relations, details)))
        found.issues.append(Issue(name, 4, f'onDelete {_short_path(description)}', text, step, frozenset(),
                                  _schema_files(change.graph, schema, description),
                                  family='ondelete', subject=f'onDelete {description} against {schema}',
                                  parts=(('', description, what, step),), fresh=frozenset({''}) if fresh else frozenset(),
                                  detail=tuple(detail), **_schema_review(change.graph, (item,))))
    return found


# ---- module-level copies --------------------------------------------------------------------------

_MODULE_FUNCTIONS = (
    " FROM node n JOIN file f ON f.path = n.file "
    "WHERE n.kind = 'function' AND f.is_test = 0 AND n.qual NOT LIKE '%.%' AND n.qual NOT LIKE '<%'")


def similar_elsewhere(graph, index, node, candidates):
    """Only for a requested node view. Without a shared name, require twice the usual eight distinct
    shape features: a short idiom is weak evidence. Compare bodies independently of the declaration
    size, which includes comments in TypeScript. Keep any stronger decision-site matches in their view.
    Read only the map. A resemblance neither creates an agreement nor says which behavior is correct."""
    from flowguard.structure.store import shape_list, unpack
    from .owners import _similarity
    registered = {anchor.target for anchor in index.entries if anchor.kind == 'sensor'}
    if node['kind'] != 'function' or node['id'] in registered or is_test_file(node['file']):
        return []

    def member(raw):
        # Object methods have simple names in the JS/TS map. A default export has no named holder.
        facts = unpack(raw)
        return facts.get('holder') or facts.get('declaration_kind') == 'method_definition'

    here = graph.con.execute('SELECT n.shape, n.raw' + _MODULE_FUNCTIONS + ' AND n.id = ?', (node['id'],)).fetchone()
    if not here or member(here[1]):
        return []
    shape = set(shape_list(here[0]))
    if len(shape) < UNNAMED_FEATURES:
        return []
    registered.update(candidate['id'] for candidate in candidates)
    query = 'SELECT n.id, n.file, n.qual, n.line, n.shape, n.raw' + _MODULE_FUNCTIONS + ' AND n.file != ? AND n.qual != ?'
    matches = []
    for ident, file, qual, line, blob, raw in graph.con.execute(query, (node['file'], node['qual'])):
        if ident in registered or is_test_file(file):
            continue
        other = set(shape_list(blob))
        if (len(other) >= UNNAMED_FEATURES and (share := _similarity(shape, other)) >= SIMILAR_COPY
                and not member(raw)):
            matches.append((-share, file, line, qual))
    return [f'{qual} ({file}:{line})' for _, file, line, qual in sorted(matches)]


def _module_functions(change, *, before=False):
    """The module-level production functions `copies` compares, in path and line order: (id, file, qual,
    fp, line, shape). `before` reads each file this change edits from its baseline bytes, as the code stood
    at the task's start; a file the change adds has none then, and one it deletes is left out (its functions are
    no one's copy any more)."""
    query = 'SELECT n.id, n.file, n.qual, n.fp, n.line, n.shape' + _MODULE_FUNCTIONS
    rows = [row for row in change.graph.con.execute(query)
            if not (before and row[1] in change.files)]
    if before:
        moved = {new: old for old, new in change.renamed().items()}
        edited = sorted(file for (file,) in change.graph.con.execute('SELECT path FROM file WHERE is_test = 0')
                        if file in change.files)
        rows += [(f'{change._modules[file]}:{node["qual"]}', file, node['qual'], node['fp'], node['line'], node['shape'])
                 for file in edited for node in change.old_part(moved.get(file, file), 'nodes') or ()
                 if node['kind'] == 'function' and '.' not in node['qual'] and not node['qual'].startswith('<')]
    return sorted(rows, key=lambda row: (row[1], row[4], row[0]))


def _copies_ignore_command(name):
    return f'python -m flowguard known add {name} --act ignore --why TEXT'


def copies_step(name, resemble, agree):
    """Explain resemblance, agreement and the owner's decision about keeping copies separate (R101).

    Use the ignore command when no proof-bound review is available. The impact line states this guidance,
    and the before line keeps it in its detail (`signals.deliver`).
    """
    return (f"{resemble}; {agree}; whether they must stay separate is the owner's decision; "
            f'if they must: {_copies_ignore_command(name)}')


def review_command(name):
    return f'python -m flowguard known add "{name}" --act reviewed --why TEXT --evidence TEXT'


def copies_review_step(name, step):
    """Use the evidence-bound review command once the current group has been proved reviewable."""
    return step.replace(_copies_ignore_command(name), review_command(name))


DIFF_LINES = 400            # lines of each body `_first_difference` compares at most
DIFF_TEXT = 60              # characters of each side of a first difference shown
CALLERS_NAMED = 3           # callers a copy's detail line names; more are counted


def _body(root, file, line, end):
    """The lines of one function's source on the map, (number, folded text), its blank lines left out: CRLF and CR
    read as LF (`read_source`, through `normalize_newlines`), each line's runs of white space as one space."""
    text = read_source(root / file).split('\n')[line - 1:end or line]
    return [(line + offset, ' '.join(row.split())) for offset, row in enumerate(text) if row.strip()]


def _first_difference(root, one, other, *, groups=None):
    """`first difference: app/psp.py:5 break | web/psp.py:5 raise ValueError("cycle")`: the first lines of two copies'
    bodies (`_body`, at most DIFF_LINES each) where difflib finds them apart, each side cut to DIFF_TEXT characters, a
    side with no line there `(no line)`. It only locates the difference: what each copy answers is for the tests."""
    (file_a, line_a, end_a), (file_b, line_b, end_b) = one, other
    a, b = _body(root, file_a, line_a, end_a)[:DIFF_LINES], _body(root, file_b, line_b, end_b)[:DIFF_LINES]
    if groups is not None:
        return groups.result(('difference', one, other, a, b), lambda: _difference_lines(one, other, a, b))
    return _difference_lines(one, other, a, b)


def _difference_lines(one, other, a, b):
    import difflib
    file_a, _, end_a = one
    file_b, _, end_b = other
    codes = difflib.SequenceMatcher(None, [row for _, row in a], [row for _, row in b], autojunk=False).get_opcodes()
    found = next(((i, j, tag) for tag, i, _, j, _ in codes if tag != 'equal'), None)
    if found is None:
        return (f'first difference: none in the first {DIFF_LINES} lines of each with white space folded'
                if DIFF_LINES in (len(a), len(b)) else 'first difference: none with white space folded')

    def side(file, rows, index, empty, end):
        if empty or index >= len(rows):
            number = rows[index][0] if index < len(rows) else (rows[-1][0] + 1 if rows else end)
            return f'{file}:{number} (no line)'
        number, text = rows[index]
        return f'{file}:{number} ' + (text if len(text) <= DIFF_TEXT else text[:DIFF_TEXT - 3] + '...')
    i, j, tag = found
    return (f'first difference: {side(file_a, a, i, tag == "insert", end_a)} | '
            f'{side(file_b, b, j, tag == "delete", end_b)}')


def _signature(qual, sig):
    """A function's signature as its copy's detail names it: the map's `sig` (`(title, rows)` in Python, `function
    total(items: number[]): number` in TS/JS), headed by the function's name when it lacks it."""
    said = (sig or '').strip().removesuffix('=>').strip()
    return said if said.partition('(')[0].strip().endswith(qual) else qual + said


def _copies_detail(change, items, similar, *, groups=None):
    """The detail of a `copies` finding (`show --last`): each copy's place, signature and the functions that call
    it through a call the map resolved (`MapHandle.resolved_calls`), then the first line where each later copy's body
    differs from the first one's (`_first_difference`)."""
    graph = change.graph
    callers = graph.resolved_calls()[1]
    ids = [ident for _, members in items for ident, *_ in members]
    nodes = {row[0]: row[1:] for row in graph.con.execute(
        f"SELECT id, qual, file, line, end_line, sig FROM node WHERE id IN ({','.join('?' * len(ids))})", ids)}
    detail = []
    for _, members in items:
        for ident, file, *_ in members:
            qual, _, line, _, sig = nodes[ident]
            calling = sorted(caller for caller in callers.get(ident, ()) if caller != ident and not caller.startswith(ident + '.'))
            placed = {row[0]: row[1:] for row in graph.con.execute(
                f"SELECT id, qual, file, line FROM node WHERE id IN ({','.join('?' * len(calling))})", calling)} if calling else {}
            named = [f'{placed[caller][0]} ({placed[caller][1]}:{placed[caller][2]})' if caller in placed else caller
                     for caller in calling[:CALLERS_NAMED]]
            more = f' and {len(calling) - CALLERS_NAMED} more' if len(calling) > CALLERS_NAMED else ''
            called = (f'called by {len(calling)} function{"s" * (len(calling) != 1)} through '
                      f'{"a resolved call" if len(calling) == 1 else "resolved calls"}: {", ".join(named)}{more}' if calling
                      else 'called by no function through a call the map resolved')
            share = f'structural similarity {similar[ident]:.2f} to the first copy; ' if ident in similar else ''
            detail.append(f'{file}:{line} {_signature(qual, sig)}: {share}{called}')
    for _, members in items:
        (first, *rest) = [(file, nodes[ident][2], nodes[ident][3]) for ident, file, *_ in members]
        detail.extend(_first_difference(change.graph.root, first, other, groups=groups) for other in rest)
    return tuple(detail)


def _copy_members(rows):
    """Indexes and similarity of members that match the first row in structure but differ in body."""
    first = rows[0]
    members = []
    for position, row in enumerate(rows[1:], 1):
        share = len(row[4] & first[4]) / len(row[4] | first[4])
        if row[1] != first[1] and row[2] != first[2] and share >= SIMILAR_COPY:
            members.append([position, share])
    return members


def _copy_clusters(rows):
    """Keep the original first-member group and find disjoint groups among the remaining rows."""
    matched = _copy_members(rows)
    groups = [(0, matched)] if matched else []
    remaining = set(range(1, len(rows)))
    remaining.difference_update(position for position, _ in matched)
    if len(remaining) < 2 or len({rows[position][2] for position in remaining}) == 1:
        return groups

    by_shape = {}
    for position in remaining:
        for feature in rows[position][4]:
            by_shape.setdefault(feature, set()).add(position)
    for first in sorted(remaining):
        if first not in remaining:
            continue
        remaining.remove(first)
        candidates = set().union(*(by_shape[feature] for feature in rows[first][4])) & remaining
        positions = [first, *sorted(candidates)]
        matched = [[positions[position], share] for position, share in _copy_members([rows[index] for index in positions])]
        if matched:
            remaining.difference_update(position for position, _ in matched)
            groups.append((first, matched))
    return groups


class _HealthGroups:
    def __init__(self, graph, name):
        from . import cache
        from ..map.common import sha256_bytes
        self.graph = graph
        self.name = name
        self.generation = cache.map_generation(graph)
        self.version = graph.con.execute('PRAGMA data_version').fetchone()[0]
        self.algorithm = sha256_bytes(Path(__file__).read_bytes())
        self.previous = (cache.map_memo(graph, name) or {}) if self.generation is not None else {}
        self.current = {}

    def result(self, identity, compute):
        from .deps import digest
        key = digest((self.algorithm, identity))
        value = self.previous[key] if key in self.previous else compute()
        self.current[key] = value
        return value

    def save(self):
        from . import cache
        if self.generation is not None and self.current != self.previous:
            cache.save_health_groups(self.graph, self.generation, self.version, self.name, self.current)


def _extra_copy_name(qual, path):
    """The structural identity of a group outside the first file's group."""
    from ..map.common import sha256_bytes

    label = re.sub(r'[^A-Za-z0-9_]', '_', qual)
    anchor = sha256_bytes(f'{qual}\0{path}'.encode('utf-8'))[:32]
    return f'copies:{label}@{anchor}'


def copies(change, index, *, before=False, reuse=False, grouped=None):
    """Module-level functions with one name in different files, almost the same structure (3-gram shape
    similarity SIMILAR_COPY or more) but different bodies: copies that drifted apart. The groups rooted at each
    name's first file retain their existing issues by file set. Other matching groups get their own issues.
    A registered sensor is not listed. `before`: the problems as they stood at the change's
    baseline (`_module_functions`). A member's impact line names the copies whose bodies differ from its own
    (`app/report_c.py:_section and app/report_a.py:_section, app/report_b.py:_section differ`); when this change added
    every member of a finding of two files (`Issue.joint`), its one impact line names both, `app/psp.py:display_ancestry
    and web/psp.py:display_ancestry differ`. The step says how they resemble and who decides (`copies_step`); the
    detail (`_copies_detail`) locates the difference, and is read only for the problems as they stand now."""
    from flowguard.structure.store import shape_list
    from .owners import STRUCTURAL_COPIES
    found = _findings()
    found.ran.add(STRUCTURAL_COPIES)          # the `copies` family also needs copy discovery (`owners.families_ran`)
    registered = {anchor.target for anchor in index.entries if anchor.kind == 'sensor'}
    groups = {}
    for ident, file, qual, fp, line, blob in _module_functions(change, before=before):
        if ident in registered or is_test_file(file):
            continue
        shape = set(shape_list(blob) if isinstance(blob, bytes) else blob or ())
        if len(shape) >= 8:
            groups.setdefault(qual, []).append((ident, file, fp, line, shape))
    own_groups = reuse and grouped is None and not before
    if own_groups:
        grouped = _HealthGroups(change.graph, 'copy_groups')
    by_files, discovered, similar = {}, [], {}  # similar: {member: its shape similarity to the first member}
    for name, rows in sorted(groups.items()):
        if len(rows) < 2:
            continue
        clusters = (_copy_clusters(rows) if grouped is None else grouped.result(
            ('clusters', before, name, [(*row[:4], sorted(row[4])) for row in rows]), lambda: _copy_clusters(rows)))
        for first, matched in clusters:
            members = [rows[first], *(rows[position] for position, _ in matched)]
            similar.update((rows[position][0], share) for position, share in matched)
            files = frozenset(row[1] for row in members)
            if first == 0:
                by_files.setdefault(files, []).append((name, members))
            else:
                discovered.append((files, [(name, members)], _extra_copy_name(name, rows[first][1])))
    ordered = [(files, items, 'copies:' + '+'.join(name for name, _ in items))
               for files, items in sorted(by_files.items(), key=lambda item: sorted(item[0]))]
    ordered.extend(discovered)
    then = None
    if not before and ordered and change.baseline and change.baseline_paths():
        # The problems at the baseline, read once per change (`static_findings` asks for them too); a change that
        # alters no file has the baseline's code, so none of its members is new (`then` stays None).
        then = {issue.name: issue.nodes for issue in change.held(
            'copies before', lambda: copies(change, index, before=True, grouped=grouped)).issues}
    for files, items, name in ordered:
        names = [qual for qual, _ in items]
        text = (f'Same-named functions have different bodies (structural similarity at least {SIMILAR_COPY:g}): '
                + '; '.join(f'{qual} ' + '  '.join(f'{file}:{line}' for _, file, _, line, _ in members) for qual, members in items))
        shares = sorted({round(similar[row[0]], 2) for _, members in items for row in members[1:]})
        labels = [qual.strip('_').upper() for qual in names]
        step = copies_step(name, f'they resemble (structural similarity {shares[0]:.2f}' + (f' to {shares[-1]:.2f})' if len(shares) > 1 else ')'),
                           'keeping one implementation or marking each copy ' + (
                               f'same {labels[0]}' if len(labels) == 1 else
                               'of each function with a same NAME of its own (' + ', '.join(labels) + ')') + ' makes them agree')
        nodes = frozenset(row[0] for _, members in items for row in members)
        # Only short words lie between the places a line names, which the block keeps whole (`signals._cap`): the
        # step leaves the text little room.
        parts = tuple((ident, f'{file}:{qual}', 'and ' + ', '.join(
                          f'{other}:{qual}' for _, other, fp_other, *_ in members if other != file and fp_other != fp) + ' differ', step)
                      for qual, members in items for ident, file, fp, *_ in members)
        fresh = nodes - then.get(name, frozenset()) if then is not None else frozenset()
        joint = (', '.join(' and '.join(f'{file}:{qual}' for _, file, *_ in members) for qual, members in items) + ' differ'
                 if len(files) == 2 and fresh == nodes else '')
        found.issues.append(Issue(name, 5, f'copy {names[0]}' + (f' ({len(names)} total)' if len(names) > 1 else ''),
                                  text, step, nodes, files, family='copies',
                                  subject='copies ' + '+'.join(names[:3]) + (f' (+{len(names) - 3} more)' if len(names) > 3 else ''), parts=parts,
                                  fresh=fresh, joint=joint, review_sites=tuple(sorted(part[1] for part in parts)),
                                  detail=() if before else _copies_detail(
                                      change, items, similar, groups=grouped)))
    if own_groups:
        grouped.save()
    return found


def copy_peer_impacts(issues, touched, known, renames_only):
    """Name all existing peers when exactly one member of an unregistered copy group was edited, by more than a
    respelling of its own local names (`renames_only(id)`)."""
    from .signals import COPY_PEER_NOTICE, Line, ignore_covers

    for issue in issues:
        if (issue.family != 'copies' or not issue.review_sites or not issue.nodes & touched
                or ignore_covers(issue, known)):
            continue
        groups = {}
        # Several functions in the same files can belong to one finding. Each edit belongs to its own copy group.
        for member in issue.parts:
            site = member[1]
            groups.setdefault(site.rpartition(':')[2], []).append(member)
        for members in groups.values():
            edited = [member for member in members if member[0] in touched]
            if len(edited) != 1:
                continue
            function, place, difference, _ = edited[0]
            peers = tuple(site for ident, site, _, _ in members if ident != function)
            # A new member's existing impact already names these locations when it differs from every peer.
            if function in issue.fresh and difference == f'and {", ".join(peers)} differ' or renames_only(function):
                continue
            yield Line('impact', COPY_PEER_NOTICE + issue.name, function,
                       f'{place} changed; same-named peers: {", ".join(peers)}',
                       'check whether they need the same edit', (place, *peers), (f'finding {issue.name}',))


# ---- fields several files write without an owner -------------------------------------------------

def class_default(row):
    """Whether a write row is a class-body default (`dirty: bool = False`, `dirty: bool = field(default=False)` in the
    body of `class Project`, a nested class's too): the field's declaration with its starting value, which writes no
    instance's field. Every writers, together and pair computation leaves it out (PEMELPM-238), and `show` lists it as
    the declaration it is. A method of the class, `__post_init__` and `__init__` too, writes; so does a method named
    like its class, and a function named like a class of another module that it writes. Only the Python reader records
    such a row: its function is the class itself, of its own module (`owner`)."""
    return row.get('language', 'python') == 'python' and row.get('how') == 'attribute' and bool(row.get('model')) \
        and row['function'] == row['model'] and row.get('owner') == row['node'].partition(':')[0]


def _production_write(row, tests):
    """(holder, field) of a write row of production code, whatever its field; None for a row the writers check leaves
    out for where it is: a test's, a class-body default (`class_default`), a module's own code, a patch of a module's
    class, a row of no model or table. `tests` are the map's test files."""
    from .owners import holds_field
    holder, name = row.get('model') or row.get('table'), row.get('field') or row.get('db_column')
    if row.get('language', 'python') == 'python' and row['how'] == 'attribute' and '.' in str(holder):
        return None             # `module.Class.method = ...` patches a module's class; it writes no data field
    if not holder or row['file'] in tests or is_test_file(row['file']) or row['function'] == '<module>' \
            or not holds_field(row):
        return None
    return holder, name


def written_field(row, tests):
    """The `Holder.field` a production write row writes, as the writers check counts it; None for a row it leaves
    out: a test's, a bookkeeping column, a class-body default, a module's own code, a patch of a module's class, a
    write whose field is not visible, a delete. `tests` are the map's test files."""
    found = _production_write(row, tests)
    if found is None or row.get('unclear') or found[1] in ('*', '?', None) or str(found[1]).casefold() in BOOKKEEPING:
        return None
    return f'{found[0]}.{found[1]}'


def unseen_write(row, tests):
    """The model (or table, or Python class) of a production write row whose fields are not visible, which
    `written_field` leaves out: data the reader cannot see into (`{...phase, absenceRecordId: id}` writes
    `AbsencePhase.?`, unclear: `phase is a parameter`), SQL that names no columns. None for any other row, a delete
    too (`deleted_model`)."""
    found = _production_write(row, tests)
    if found is None or row.get('kind') in DELETING or not (row.get('unclear') or found[1] in ('*', '?')):
        return None
    return found[0]


def deleted_model(row, tests):
    """The model (or table) a production write row deletes rows of (`DELETING`: delete, deleteMany, a nested delete,
    SQL DELETE); None for any other row."""
    found = _production_write(row, tests)
    return found[0] if found is not None and row.get('kind') in DELETING else None


def _test_files(graph):
    return {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}


def writers(change, index, rows=None, *, listed=False, reuse=False):
    """A model field written from WRITER_FILES or more production files with no data owner: an issue for
    the owner to decide (`check --all`, `show`); bookkeeping columns are left out. `rows` limits the
    writes read (show of one field). A member (a function writing it) is new when the baseline code had no such
    issue or that function did not write it then. `listed`: the view lists each write below the issue (`show
    Model.field`), so its text counts the places instead of naming them again."""
    from .owners import by_field_class, position_spelling, row_function
    found = _findings()
    found.ran.add('writers')
    owned = {anchor.name.casefold() for anchor in index.entries if anchor.kind == 'owner'}
    tests = _test_files(change.graph)

    def unowned(rows, bindings):
        by_field = {}
        for row in rows:
            if (key := written_field(row, tests)) is not None:
                by_field.setdefault(key, []).append(row)
        shared = {}
        for name, members in by_field.items():
            if name.casefold() in owned or len({row['file'] for row in members}) < WRITER_FILES:
                continue
            for cls, group in by_field_class(bindings, members).items():
                if len({row['file'] for row in group}) >= WRITER_FILES:
                    shared[name, cls] = group
        return shared

    by_field = unowned(change.writes() if rows is None else rows, change.graph)
    before = None
    if by_field and rows is None and change.baseline:
        before = unowned(change.baseline_writes(), change.baseline_definitions()) if change.baseline_paths() else by_field
    groups = _HealthGroups(change.graph, 'writer_groups') if reuse and rows is None else None
    ordered = sorted(by_field, key=lambda key: (-len({row['file'] for row in by_field[key]}), key[0], key[1] or ''))
    for name, cls in ordered:
        members = by_field[name, cls]
        functions = list(dict.fromkeys(position_spelling(change.graph, row_function(row)) for row in members))
        earlier = before.get((name, cls), []) if before is not None else None
        if groups is None:
            found.issues.append(_writer_group(name, members, functions, earlier, listed))
        else:
            from .owners import _loaded_map_stage, _saved_map_stage
            cached = groups.result((name, members, functions, earlier, listed), lambda: _saved_map_stage(
                _writer_stage(name, members, functions, earlier, listed)))
            found.issues.extend(_loaded_map_stage(cached).issues)
    if groups is not None:
        groups.save()
    return found


def _writer_stage(name, members, functions, earlier, listed):
    found = _findings()
    found.issues.append(_writer_group(name, members, functions, earlier, listed))
    return found


def _writer_group(name, rows, functions, earlier, listed):
    """The complete field cohort after reading current and baseline writer identities."""
    from .owners import place, row_function
    files = {row['file'] for row in rows}
    places = dict.fromkeys(f'{row["file"]}:{row["line"]}' for row in rows)
    text = (f'{name} is written by {len(files)} files in {len(places)} places without a registered writer '
            'agreement (the writes lines below list them)') if listed else \
        f'{name} is written by {len(files)} files without a registered writer agreement: ' + '  '.join(places)
    comment = '//' if any(row.get('language', 'python') != 'python' for row in rows) else '#'
    step = (f'if one place should own {name}, write {comment} flowguard: writers {name} {",".join(functions)} with only the '
            f'writers that should stay; which those are may be the owner\'s decision, so leave it unless your task is about it')
    members = {}
    for row in rows:
        members.setdefault(row_function(row), row)
    what = f'writes {name}, which {len(files)} files write without a writers agreement'
    # What held at task start (code-2): the files that wrote it at the baseline, not with the writers this change
    # adds. A field the baseline had no such problem of has only members this change added, which state no fact.
    started = rows if not earlier else earlier
    held_files = tuple(dict.fromkeys(row['file'] for row in started))
    review_sites, review_facts = _writer_review_basis(rows, place)
    return Issue(f'writers:{name}', 6, f'write {name}', text, step,
                              frozenset(row_function(row) for row in rows), frozenset(files),
                              family='writers',
                              subject=f'no writers agreement for {name}',
                              held=f'{name} has no writers agreement and {len(held_files)} files write it',
                              held_files=held_files,
                              parts=tuple((function, place(row), what, WRITER_STEP)
                                          for function, row in sorted(members.items())),
                              fresh=frozenset(set(members) - {row_function(row) for row in earlier}) if earlier is not None else frozenset(),
                              review_sites=review_sites, review_facts=review_facts)


def _writer_review_basis(rows, place):
    """Only a direct write to a bound scalar has complete binding origins in these rows."""
    if any(row['how'] != 'prisma' or row.get('nested') is not False or not row.get('schema') or not row.get('db_column')
           for row in rows):
        return (), ()
    facts = tuple(sorted((place(row), row['accessor'], row['model'], row['field'], row['db_column'], row['table'],
                          row['schema'], row['kind']) for row in rows))
    sites = {where for where, *_ in facts}
    sites.update(f'{row["schema"]}:{row["model"]}.{row["field"]}' for row in rows)
    return tuple(sorted(sites)), facts


def writers_review_problem(graph, issue):
    """A qualified writer group still needs a single binding and a covered source inventory."""
    model, _, name = issue.name.partition(':')[2].rpartition('.')
    models = graph._models()
    field, description = models.field(model, name)
    if len(models.by_name.get(model, ())) != 1 or field is None or models.is_relation(field) or field['list']:
        return 'the data field has no unique scalar binding in the mapped Prisma schemas'
    if f'{description["file"]}:{model}.{name}' not in issue.review_sites:
        return 'the source binding used by these writers changed'
    if 'writer_review_gaps' not in graph._derived:
        # A saved owner stage does not mark its queries. Read the actual current
        # writes once when the first writer review is verified on this handle.
        writes = graph.writes(by_name=True, fold=False)
        tests = _test_files(graph)
        coverage = {file for gap in graph.query_coverage()['issues'] if gap['query'] == 'writes' for file in gap['files']}
        opaque = {row['file'] for row in writes if row['how'] in ('prisma', 'sql') and row.get('unclear')}
        graph._derived['writer_review_gaps'] = tuple(sorted(file for file in coverage | opaque
                                                            if file not in tests and not is_test_file(file)))
    gaps = graph._derived['writer_review_gaps']
    return f'not every production write can be checked ({gaps[0]})' if gaps else ''


# ---- fields written together with one field: together candidates for show -----------------------

PARTNER_SHARE = 0.5          # share of a field's writing functions that also write a field before it is a together candidate
PARTNERS_SHOWN = 5


def co_written(change, name, index):
    """Lines for `show Model.field`: other fields most of its production writers also write in the same
    function, each with the writers that leave it out and the `together FIELD PARTNER` line to copy. Reference
    only: writing two fields together often is no rule until the owner says so. A field that a together agreement
    of the source `index` already pairs with this one, in either order, is no candidate (`show` lists the agreement).
    A list of several writers that leave a candidate out, which the line of an earlier candidate names already, is said
    once."""
    from .owners import holds_field, row_function
    agreed = [(anchor.name.casefold(), pair.partition('=')[0].casefold()) for anchor in index.entries
              if anchor.kind == 'owner' for pair in anchor.pairs]

    def paired(one, other):         # `together A B` or `together B A`; `Model.*` pairs every field of Model
        return any({one, other} == {field, pair} or pair.endswith('.*') and (field, pair[:-1]) in (
            (one, other.rpartition('.')[0] + '.'), (other, one.rpartition('.')[0] + '.')) for field, pair in agreed)
    tests = {path for (path,) in change.graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    def field_of(row):
        holder, column = row.get('model') or row.get('table'), row.get('field') or row.get('db_column')
        if not holds_field(row) or row.get('unclear') or not holder or column in ('*', '?', None) \
                or row['file'] in tests or is_test_file(row['file']) or row['function'] == '<module>':
            return None
        return f'{holder}.{column}'
    by_function, places = {}, {}
    for row in change.writes():
        key = field_of(row)
        if key is not None:
            by_function.setdefault(row_function(row), set()).add(key)
            if key.casefold() == name.casefold():
                places.setdefault(row_function(row), f'{row["file"]}:{row["line"]} {row["function"]}')
    writers = sorted(places)
    if len(writers) < 2:
        return []
    shared = Counter(other for function in writers for other in by_function[function]
                     if other.casefold() != name.casefold() and other.rpartition('.')[2].casefold() not in BOOKKEEPING)
    target = next(key for function in writers for key in by_function[function] if key.casefold() == name.casefold())
    comment = '//' if any(ident.startswith(('typescript/', 'tsx/', 'javascript/')) for ident in writers) else '#'
    lines, named = [], {}           # named: the candidate whose line names each list of writers that leave it out
    shared = Counter({other: count for other, count in shared.items() if not paired(target.casefold(), other.casefold())})
    for other, count in sorted(shared.items(), key=lambda item: (-item[1], item[0]))[:PARTNERS_SHOWN]:
        if count < 2 or count < PARTNER_SHARE * len(writers):
            break
        alone = tuple(places[function] for function in writers if other not in by_function[function])
        # A list of several writers another line names already is said once: `not by the 3 functions named for
        # Employee.email` (one writer is named again: its place is as short).
        tail = '' if not alone else f'; not by {"  ".join(alone)}' if alone not in named or len(alone) == 1 else \
            f'; not by the {len(alone)} functions named for {named[alone]}'
        named.setdefault(alone, other)
        lines.append(f'together candidate (reference only): {other} is written by {count} of the {len(writers)} functions '
                     f'that write {target}{tail} -> if they must change together: {comment} flowguard: together {target} '
                     f'{other}')
    return lines


# ---- tables code reads or deletes but never makes rows in -----------------------------------------

def _uses(graph, models, writes, queries):
    """{model: {verb: rows}} of the models production code reads, deletes or updates and never makes rows in, with
    these schema models, write rows and query rows (`uncreated`)."""
    views = {name for name, items in models.by_name.items() if all(item['kind'] == 'view' for item in items)}
    tests = _test_files(graph)
    def live(row):
        return row['file'] not in tests and not is_test_file(row['file']) and not graph.archived(row['file'])
    rows = [row for row in writes if row.get('how') in ('prisma', 'sql') and row.get('model') and live(row)]
    made = {row['model'] for row in rows if row['kind'] in INSERTING
            or row['kind'].startswith(('nested:create', 'nested:upsert', 'nested:connectOrCreate'))}
    uses = {}
    for row in [*rows, *(row for row in queries if row.get('model') and live(row))]:
        if row['model'] in made or row['model'] in views:
            continue
        verb = 'delete' if 'kind' in row and row['kind'] in DELETING else 'update' if 'kind' in row else 'read'
        uses.setdefault(row['model'], {}).setdefault(verb, []).append(row)
    return {model: verbs for model, verbs in uses.items() if set(verbs) != {'update'}}  # only updated: see writers


def _baseline_queries(change, models):
    """The Prisma reads of the baseline code, bound to the baseline's models by accessor as `MapHandle.queries`
    binds them: the map's for the files this change leaves alone, the baseline bytes' for the others."""
    paths = change.baseline_paths()
    facts = [data for path, _, data in change.graph._kinds('language', 'queries') if path not in paths]
    facts += [record for record in map(change.old_facts, sorted(paths)) if record]
    return [dict(row, model=models.by_accessor.get(row['accessor']), language=data.get('language'))
            for data in facts for row in data.get('queries', ())]


UNCREATED_KEPT = 3          # task-start places an uncreated line names; more are counted


def _unknown_creator_targets(graph, writes, tests):
    """Models whose absence of creation cannot be established by the mapped write facts."""
    models = graph._models()
    unknown = {model for file, schema in graph._schema_rows() if schema.get('kind') == 'sql'
               and _db_review_live(graph, file, tests, ignore_archives=True)
               for change in schema['changes'] if change['verb'] == 'copy'
               for model in models.by_table.get(change['table'].casefold(), ())}
    nested = set()
    for row in writes:
        how = row.get('how')
        if how not in ('sql', 'prisma') or not _db_review_live(graph, row['file'], tests, ignore_archives=True):
            continue
        if how == 'sql':
            if row['kind'] == 'sql:?':
                return models.by_name.keys()
            if row['kind'] == 'sql:insert' and not row.get('model'):
                unknown.update(models.by_table.get((row.get('table') or '').casefold(), ()))
        elif row['kind'].removeprefix('nested:') in (*CREATING, 'upsert', 'connectOrCreate') and row.get('unclear'):
            # An opaque create/upsert/update payload can hide nested creation through its model's relations.
            if not row.get('model'):
                return models.by_name.keys()
            pending = [row['model']]
            while pending:
                target = pending.pop()
                if target not in nested:
                    nested.add(target)
                    pending.extend(field['type'] for description in models.by_name.get(target, ()) for field in description['fields']
                                   if field['type'] in models.by_name)
    return unknown | nested


def _uncreated_review(graph, model, verbs):
    """The scoped absence of a creator and every production operation using the table."""
    from .owners import row_function

    binding = _db_review_model(graph, model)
    if binding is None:
        return (), ()
    sites = {binding[0]}
    operations = []
    for verb, rows in sorted(verbs.items()):
        facts = _db_row_facts(graph, rows, sites=sites)
        if facts is None:
            return (), ()
        operations.append((verb, facts))
        for row in rows:
            symbol = row_function(row).partition(':')[2]
            if not symbol:
                return (), ()
            sites.add(f'{row["file"]}:{symbol}')
    return tuple(sorted(sites)), (binding, tuple(operations),
                                  'no production create, upsert or INSERT in the mapped sources')


def uncreated(change):
    """A Prisma model production code reads or deletes (also updates) while no production code or live SQL in the
    files FlowGuard reads makes its rows (create, createMany, upsert, a nested create, INSERT): the rows come from
    elsewhere (seeds, migrations, another system) or the reads are dead. A Prisma `view` has no rows to make. One issue
    per model. A member (a function that uses the model) is new when the baseline code did not use it so, or made its
    rows; a new member's line says which functions used the model so at the task start (PTWF-V116a), and its step
    names the route that records a creator outside the repository (PTWF-G61): FlowGuard reads no seed it does not map,
    and no other system."""
    from .owners import place, row_function
    found = _findings()
    found.ran.add('uncreated')
    graph = change.graph
    if not graph._models().by_name:
        return found

    def members_of(verbs):
        """{function: (its first row, [verb])} of one model's uses."""
        members = {}
        for verb in ('read', 'delete', 'update'):
            for row in verbs.get(verb, ()):
                members.setdefault(row_function(row), (row, []))[1].append(verb)
        return members

    writes = change.writes()
    uses = _uses(graph, graph._models(), writes, graph.queries())
    then = None
    if uses and change.baseline and not change.baseline_paths():
        then = {model: members_of(verbs) for model, verbs in uses.items()}
    elif uses and change.baseline:
        models = change.baseline_definitions().models
        then = {model: members_of(verbs)
                for model, verbs in _uses(graph, models, change.baseline_writes(), _baseline_queries(change, models)).items()}
    tests = _test_files(graph) if uses else set()
    complete = 'uncreated' in change.review_families and uses and _db_review_covered(graph, tests, ignore_archives=True)
    unknown = _unknown_creator_targets(graph, writes, tests) if complete else ()
    for model, verbs in sorted(uses.items()):
        text = (f'Rows of {model}: ' + ', '.join(f'{verb} {_places(verbs[verb])}' for verb in ('read', 'delete', 'update') if verb in verbs)
                + f'; no create/upsert/INSERT of {model} found in the files FlowGuard reads')
        step = ('find where these rows come from (seeds, migrations, another system) and say so in your report; '
                f'python -m flowguard known add uncreated:{model} --act leave --why TEXT records a creator outside the '
                'repository')
        members = members_of(verbs)
        old = then.get(model, {}) if then is not None else {}
        earlier = ''
        if old:
            did = ' and '.join(dict.fromkeys({'read': 'read', 'delete': 'deleted', 'update': 'updated'}[verb]
                                             for _, (_, used) in sorted(old.items()) for verb in used))
            places = [place(row) for _, (row, _) in sorted(old.items())]
            earlier = (f'; {model} was already {did} so at task start ({", ".join(places[:UNCREATED_KEPT])}'
                       + (f' and {len(places) - UNCREATED_KEPT} more' if len(places) > UNCREATED_KEPT else '') + ')')
        parts = tuple((function, place(row), ' and '.join(verb + 's' for verb in dict.fromkeys(done)) + f' {model}; no creator found'
                       + (earlier if function not in old else ''), step)
                      for function, (row, done) in sorted(members.items()))
        fresh = frozenset(set(members) - set(old)) if then is not None else frozenset()
        sites, facts = _uncreated_review(graph, model, verbs) if complete and model not in unknown and not fresh else ((), ())
        found.issues.append(Issue(f'uncreated:{model}', 7, f'row creation {model}', text, step,
                                  frozenset(row_function(row) for items in verbs.values() for row in items),
                                  frozenset(row['file'] for items in verbs.values() for row in items),
                                  family='uncreated',
                                  subject=f'uncreated {model}', parts=parts,
                                  fresh=fresh, review_sites=sites, review_facts=facts))
    return found


# ---- label tables that disagree --------------------------------------------------------------------

def labels(change, named=None, *, reuse=False):
    """Label tables that disagree (`MapHandle.label_tables()`): copies of one table of labels that spell a
    key's label differently, and lookup tables that lack a key their copies have. One issue per family, new when this
    change adds one of its tables or changes its keys or labels (`_table_changed`); its files are those of the tables
    whose declaration this change edits (`_table_edited`), so an old disagreement is a `before` line only then, not for
    an edit elsewhere in a file that holds one of them; with `named` only the families with a table of that name
    (`show NAME`)."""
    from .deps import digest

    found = _findings()
    found.ran.add('labels')
    for family in change.graph.label_tables(reuse=reuse):
        tables = family['tables']
        if named is not None and all(table['name'] != named for table in tables):
            continue
        names = [table['name'] for table in tables]
        def ref(i):
            return names[i] if names.count(names[i]) == 1 else f'{names[i]} ({tables[i]["file"].rpartition("/")[2]}:{tables[i]["line"]})'
        parts = [f'{key} ' + ' versus '.join(f'{label!r} ({", ".join(ref(i) for i in where)})' for label, where in spelled.items())
                 for key, spelled in family['differ'].items()]
        parts += [f'{ref(i)} lacks {", ".join(keys)}' for i, keys in family['lacking'].items()]
        text = ('Label tables disagree: ' + ', '.join(f'{table["file"]}:{table["line"]} {table["name"]}' for table in tables)
                + ': ' + '; '.join(parts))
        head = tables[0]
        name = f'labels:{head["file"]}:{head["name"]}'
        # Who decides whether the differences are meant is said, as in the writers and together steps (R101).
        repairs = [*(['align their labels'] if family['differ'] else []),
                   *(['add the missing keys'] if family['lacking'] else [])]
        step = (f'derive these tables from one source, or {" and ".join(repairs)}; whether the differences are meant '
                f"(abbreviations or another purpose) is the owner's decision; if they are, {_leave(name)}")
        fresh = bool(change.baseline) and any(_table_changed(change, table) for table in tables)
        review_tables = ()
        if all(table.get('review_whole') for table in tables):
            review_tables = tuple(sorted(
                (f'{table["file"]}:{table["name"]}', digest((table['kind'], sorted(table['values'].items()))))
                for table in tables))
        found.issues.append(Issue(name, 8, f'labels {head["name"]}', text, step, frozenset(),
                                  frozenset(table['file'] for table in tables if _table_edited(change, table)),
                                  family='labels', subject=f'labels {head["name"]}',
                                  parts=(('', f'{head["file"]}:{head["name"]}', 'disagrees with '
                                          + ', '.join(f'{table["file"]}:{table["name"]}' for table in tables[1:]) + ': '
                                          + _ascii_part('; '.join(parts)), 'derive these tables from one source'),),
                                  fresh=frozenset({''}) if fresh else frozenset(),
                                  review_sites=tuple(sorted(f'{table["file"]}:{table["name"]}' for table in tables)),
                                  review_facts=review_tables))
    return found


def _table_edited(change, table):
    """Whether this change edits the declaration of a label table: a line from its first to its last differs from the
    baseline table's of that name, a comment inside it too, or the baseline lacks it; never without a baseline."""
    if not change.baseline or table['file'] not in change.files:
        return False
    old = [row for row in change.old_facts(table['file']).get(table['kind'], ()) if row['name'] == table['name']]
    then = change.old_text(table['file'])
    if not old or then is None:
        return True
    now = read_source(change.graph.root / table['file']).splitlines()
    return now[table['line'] - 1:table['end_line']] != then.splitlines()[old[0]['line'] - 1:old[0]['end_line']]


def _table_changed(change, table):
    """Whether this change adds the table or changes its keys or labels."""
    if table['file'] not in change.files:
        return False
    old = [row for row in change.old_facts(table['file']).get(table['kind'], ()) if row['name'] == table['name']]
    return not old or {key: value for key, value in old[0]['values'].items() if key} != table['values']


# ---- the brief ---------------------------------------------------------------------------------

def _order(issues):
    """By severity; fields without an owner by how many files write them, the most first."""
    return sorted(issues, key=lambda issue: (issue.rank, -len(issue.files) if issue.rank == 6 else 0, issue.name))


def summary(issues, regions, unwritable):
    """The count and the three heaviest short names, which the session brief shows; fields without an
    owner are counted apart (they wait for the owner, not for a fix); `regions`, the generated regions of the
    documents that are out of date (`docs.findings`), and `unwritable`, how many of them cannot be written."""
    ordered = _order([issue for issue in issues if issue.rank != LINES_ONLY])
    problems = [issue for issue in ordered if issue.rank != 6]
    fields = [issue.name.partition(':')[2] for issue in ordered if issue.rank == 6]
    return dict(count=len(problems), writers=len(fields), top=[issue.short for issue in problems[:3]], writer_fields=fields[:3],
                regions=regions, unwritable=unwritable)


def standing_inventory(issues, known):
    """Ordered identities and short labels of open findings with a member already present at the task start.

    Declaration mismatches and fields with multiple writers belong here even though the task brief counts them
    separately. A field that only reached the writer threshold in this change has no historical members here.
    """
    from .signals import ignore_covers
    standing = {issue.name: issue.short for issue in _order(issues)
                if (issue.rank != LINES_ONLY or issue.family == 'declarations')
                and any(member not in issue.fresh for member, *_ in issue.parts)
                and not ignore_covers(issue, known)}
    return [[name, short] for name, short in standing.items()]


def inventory_items(graph, found, entries, *, reviewable):
    """Locate the current rows of the shared inventory, including active reviews for full inspection."""
    from .signals import HealthItem

    current = {name: [] for name, _ in found.summary['backlog']}
    for issue in found.issues:
        if issue.name in current:
            current[issue.name].append(issue)

    claims = {}
    for entry in entries:
        claims.setdefault(entry.finding, []).append(entry)

    def item(name, issues, state):
        family = issues[0].family
        places = tuple(dict.fromkeys(place for issue in issues for place in finding_places(issue)))
        count = len(set().union(*(issue.files for issue in issues))) if family == 'writers' else None
        named = claims.get(name, ())
        can_review = (state == 'open' and reviewable and family in REVIEW_FAMILIES
                      and (not named or len(named) == 1 and named[0].act == 'reviewed')
                      and bool(review_proof(graph, issues)[0]))
        return HealthItem(name, family, places, count, state, can_review)

    opened = [item(name, issues, 'open') for name, issues in current.items() if issues]
    reviewed = [item(name, issues, 'reviewed') for name, (reason, issues) in sorted(found.reviews.items()) if not reason]
    return [*opened, *reviewed]


def finding_places(issue):
    """The locations attached to any current member, retaining order and the full repository path."""
    return tuple(dict.fromkeys(place for _, site, _, _ in issue.parts
                               for place in (site if isinstance(site, tuple) else (site,)) if place))


LEGACY_REVIEW_VERSION = 'structure-v1:'
REVIEW_VERSION = 'structure-v2:'
LEGACY_REVIEW_FAMILIES = frozenset({'copies', 'labels', 'writers'})
REVIEW_FAMILIES = LEGACY_REVIEW_FAMILIES | {
    'columns', 'declarations', 'delete', 'ondelete', 'pair', 'uncreated', 'values',
}


def review_version(fingerprint):
    version, separator, value = fingerprint.partition(':')
    prefix = version + separator
    if prefix in (LEGACY_REVIEW_VERSION, REVIEW_VERSION) and re.fullmatch(r'[0-9a-f]{64}', value):
        return prefix
    return ''


def review_proof(graph, matches, *, version=REVIEW_VERSION):
    """The versioned proof of one fully located historical structural group, or why it cannot be reviewed."""
    from .deps import digest
    if version not in (LEGACY_REVIEW_VERSION, REVIEW_VERSION):
        return '', 'the stored review uses an unsupported structural proof'
    if len(matches) != 1:
        return '', 'the structural finding is absent' if not matches else 'the finding name identifies several groups'
    issue = matches[0]
    sites = issue.review_sites
    families = LEGACY_REVIEW_FAMILIES if version == LEGACY_REVIEW_VERSION else REVIEW_FAMILIES
    if issue.family not in families or not sites or len(sites) != len(set(sites)):
        return '', 'the current structural check cannot prove every member'
    if issue.fresh:
        return '', 'the finding has a member this task introduced'
    if issue.family == 'writers' and (problem := writers_review_problem(graph, issue)):
        return '', problem
    sources = []
    for file in sorted({site.rpartition(':')[0] for site in sites}):
        row = graph.con.execute('SELECT sha, module, parse_error FROM file WHERE path = ?', (file,)).fetchone()
        if not row or not row[0] or row[2]:
            return '', f'{file} has no complete map evidence'
        sources.append((file, row[0], row[1]))
    if version == LEGACY_REVIEW_VERSION:
        facts = issue.review_facts if issue.family == 'writers' else ()
        return version + digest((issue.name, issue.family, sites, sorted(issue.nodes), sources, facts)), ''
    facts, problem = _review_member_facts(graph, issue, {file: sha for file, sha, _ in sources})
    return ('', problem) if problem else (version + digest((issue.name, issue.family, sites, facts)), '')


def _review_member_facts(graph, issue, source_hashes):
    from .sources import site_pin

    if issue.family == 'labels':
        if tuple(table[0] for table in issue.review_facts) != issue.review_sites:
            return (), 'the current label check cannot prove every table'
        return issue.review_facts, ''
    extended = issue.family not in LEGACY_REVIEW_FAMILIES
    pins = tuple((site, site_pin(graph, site, review=extended)) for site in issue.review_sites)
    if any(pin is None for _, pin in pins):
        return (), 'the current structural check cannot prove every member declaration'
    if extended:
        if not issue.review_facts:
            return (), 'the current structural check cannot prove the defining facts'
        return issue.review_facts, ''
    shapes = _review_function_syntax(graph, issue.nodes, source_hashes)
    if shapes is None:
        return (), 'the current structural check cannot prove every member syntax'
    if issue.family == 'copies':
        return (pins, shapes), ''

    model, _, field = issue.name.partition(':')[2].rpartition('.')
    operations, problem = graph.review_writer_operations(model, field, issue.files)
    if problem:
        return (), problem
    definition, model_row = graph._models().field(model, field)
    schema_site = f'{model_row["file"]}:{model}.{field}'
    if {operation[0] for operation in operations} != set(issue.review_sites) - {schema_site}:
        return (), 'the current writer check cannot prove every member operation'
    database = model_row.get('review_database')
    if database is None:
        return (), 'the current writer check cannot prove the table database binding'
    enum, problem = _review_field_enum(graph, model_row['file'], definition['type'])
    return ((), problem) if problem else ((pins, shapes, operations, tuple(sorted(database.items())), enum), '')


def _review_function_syntax(graph, nodes, source_hashes):
    """Include JS parse boundaries so unchanged tokens cannot hide a changed statement."""
    from ..map.common import content_digest
    from ..structure.readers.common import parse
    from ..structure.readers.ecma import ecma_coverage_keys
    from ..structure.readers.registry import ECMA, language_for
    from .deps import digest

    parsed = graph._derived.setdefault('review_parsed', {})
    signatures = []
    for ident in sorted(nodes):
        node = graph.node(ident)
        if node is None:
            return None
        file = node['file']
        language = language_for(file)
        if language not in ECMA:
            continue
        expected = source_hashes.get(file)
        key = file, expected
        if key not in parsed:
            path = graph.root / file
            if not expected or not path.is_file():
                return None
            data = path.read_bytes()
            if content_digest(path, data=data) != expected:
                return None
            parsed[key] = parse(data, language)
        proof = ecma_coverage_keys(parsed[key], node['line'], node['end_line'], column=node.get('column'),
                                   end_column=node.get('end_column'))
        if proof is None:
            return None
        signatures.append((file, node['qual'], digest(proof[0])))
    return tuple(sorted(signatures))


def _review_field_enum(graph, model_file, field_type):
    from ..structure.readers.prisma import SCALARS, schema_folders

    if field_type in SCALARS:
        return (), ''
    schemas = (dict(schema, file=file) for file, schema in graph._schema_rows() if schema.get('kind') == 'prisma')
    matches = [entry for schema in schema_folders(schemas) if model_file in schema['files']
               for entry in schema['enums'] if entry['name'] == field_type]
    if len(matches) != 1:
        return (), 'the data field has no unique mapped enum definition'
    entry = matches[0]
    database, members = entry.get('review_database'), entry.get('review_members')
    if database is None or members is None:
        return (), 'the current writer check cannot prove the field enum database binding and members'
    return (entry['file'], entry['name'], tuple(sorted(database.items())), tuple(map(tuple, members))), ''


def review_snapshot_problem(graph, roots, generation):
    """Check that the evidence about to be saved still describes the live source inventory."""
    from ..structure import store
    from .cache import map_generation
    from .config import load_config

    if load_config(graph.root).roots != roots:
        return 'the import roots changed since the structural check read them; retry'
    disk = store._files(graph.root, fresh=True)
    mapped = dict(graph.con.execute('SELECT path, sha FROM file'))
    reader, _ = store.stored_readers(graph.con)
    if mapped != disk['shas'] or reader != disk['tool']:
        return 'the source inventory changed since the structural check read it; retry'
    plan = store._plan(graph.con, graph.root, disk, roots, False, {'syspath': {}, 'installed': {}})
    if not generation or map_generation(graph) != generation:
        return 'the map changed since the structural check read it; retry'
    return 'the map inputs changed since the structural check read them; retry' if plan['changes'] else ''


def review_matches(graph, issues, entries):
    """Find which stored reviews still match exactly, and keep the reason for focused lookup."""
    named = {entry.finding for entry in entries if entry.act == 'reviewed'}
    if not named:
        return {}
    groups = {name: [] for name in named}
    records = {name: [] for name in named}
    for issue in issues:
        if issue.name in groups:
            groups[issue.name].append(issue)
    for entry in entries:
        if entry.finding in records:
            records[entry.finding].append(entry)
    result = {}
    for name in groups:
        matches, same_name = groups[name], records[name]
        if len(same_name) != 1:
            result[name] = ('the finding has conflicting catalog entries', matches)
            continue
        review = same_name[0]
        fingerprint, reason = review_proof(graph, matches, version=review_version(review.fingerprint))
        if fingerprint and (fingerprint != review.fingerprint or review.sites != matches[0].review_sites):
            reason = 'the members or their source evidence changed'
        result[name] = (reason, matches)
    return result


def _review_site_touched(change, resolve, site, functions, *, extended):
    from . import sources

    path, _, symbol = site.rpartition(':')
    nodes, files, problem = resolve(site, include_writers=False, review=extended)
    if nodes & functions:
        return True
    if extended:
        if path not in change.baseline_paths() and path not in change.newly_excluded()[0]:
            return False
        old_path = next((old for old, new in change.renamed().items() if new == path), path)
        before = sources.historical_site_pin(change.graph, change.baseline, f'{old_path}:{symbol}',
                                             change.module(old_path), lambda: change.baseline_definitions().models,
                                             review=True)
        return before != sources.site_pin(change.graph, site, review=True)
    if problem:
        removed = path in change.baseline_paths() and not (change.graph.root / path).exists()
        if removed or path in change.renamed() or path in change.newly_excluded()[0]:
            return sources._named_at_baseline(change, site)
        if path in change.files:
            current = change.graph.con.execute('SELECT parse_error FROM file WHERE path = ?', (path,)).fetchone()
            if current and (current[0] or problem.startswith(f'site {site} names nothing in {path}')):
                return sources._named_at_baseline(change, site)
        module = change.module(path)
        return bool(module and f'{module}:{symbol}' in change.moves()
                    and sources._named_at_baseline(change, site))
    if not files & change.files:
        return False
    if path.endswith('.prisma'):
        old_path = next((old for old, new in change.renamed().items() if new == path), path)
        before = sources.historical_site_pin(change.graph, change.baseline, f'{old_path}:{symbol}',
                                             change.module(old_path), lambda: change.baseline_definitions().models)
        now = sources.site_pin(change.graph, site)
        return before is not None and now is not None and before != now
    return True


def add_expired_reviews(change, found, *, everything):
    """Record expiry only on a review's still-open structural identity and locate its daily notice."""
    from . import owners, signals, sources

    expired = {}
    for name, _ in found.summary['backlog']:
        reason, issues = found.reviews.get(name, ('', ()))
        if reason and issues:
            expired[name] = reason, issues
    found.summary['backlog_expired'] = list(expired)
    if not expired or not (everything or change.baseline):
        return
    earlier, touched = {}, {}
    if not everything:
        earlier = sources.catalog(change.cfg, change.baseline).known
        resolve = sources.site_resolver(change.graph, change)

    def site_touched(site, extended):
        key = site, extended
        if key not in touched:
            touched[key] = _review_site_touched(change, resolve, site, found.touched_functions, extended=extended)
        return touched[key]

    reported = set()
    for entry in found.review_entries:
        name = entry.finding
        if entry.act != 'reviewed' or name not in expired or name in reported:
            continue
        reason, issues = expired[name]
        sites = tuple(dict.fromkeys((*entry.sites, *(site for issue in issues for site in issue.review_sites))))
        previous = earlier.get(entry.id)
        record_touched = previous is None or any(getattr(previous, key) != getattr(entry, key)
                                                for key in sources.KNOWN_KEYS)
        changed = ()
        if not everything:
            extended = issues[0].family not in LEGACY_REVIEW_FAMILIES
            changed = tuple(site for site in sites if site_touched(site, extended))
            if not changed and issues[0].family == 'pair':
                registration = owners.pair_review_registration(change, issues[0])
                if registration:
                    changed = (registration,)
        if everything or record_touched or changed:
            places = changed or sites
            location = f' ({places[0]})' if changed else ''
            title = f'{signals.REVIEW_EXPIRED}: {name} (known.{entry.id}, {entry.reviewed_at[:10]})'
            detail = (f'reviewed at {entry.reviewed_at}', entry.why, entry.evidence,
                      *(text for issue in issues for text in (issue.text, *issue.detail)))
            found.lines.append(signals.Line('before', name, '', f'{title}: {reason}{location}',
                                            f'review it again with {review_command(name)}, or fix it', places, detail))
            reported.add(name)


def brief_content(cfg, *, include_structure=True):
    """Read the cached structure facts and generated-region record once for the task brief."""
    from . import cache
    data = cache.structure_summary(cfg)
    if not data:
        return [], ""
    from .owners import _counted
    lines = []
    if include_structure:
        top = data['top']
        fields = data.get('writer_fields')
        if fields is None:       # older summaries mixed the writer fields in with the highest-severity issues
            fields = [name.removeprefix('write ') for name in top if name.startswith('write ')]
            top = [name for name in top if not name.startswith('write ')]
        if data['count']:
            lines.append(_counted(data['count'], 'open structure issue') + ('; highest severity: ' + '; '.join(top) if top else '')
                         + ' (last check; check --static --all lists each with its next step, check --all also copies that drifted apart)')
        if others := data['writers']:
            lines.append(f'{_counted(others, "field")} {"has" if others == 1 else "have"} multiple writers and no writer agreement'
                         + (': ' + ', '.join(fields) if fields else '') + ' (last check; check --static --all lists each)')
    regions, unwritable = data['regions'], data['unwritable']
    counted, when = f'{regions} generated region{"s" * (regions != 1)}', '(last check or docs run)'
    record = ''
    if regions and not unwritable:
        record = (f'{counted} {"are" if regions != 1 else "is"} out of date {when}: '
                  f'python -m flowguard docs rewrites {"them" if regions != 1 else "it"}')
    elif regions and regions == unwritable:
        record = f'{counted} cannot be written {when}: python -m flowguard docs says why'
    elif regions:
        record = (f'{counted} are out of date, {unwritable} of them cannot be written {when}: '
                  'python -m flowguard docs rewrites the others and says why')
    if expired := data.get('backlog_expired'):
        from .signals import review_expiry_count

        count = review_expiry_count(len(set(expired) & dict(data.get('backlog', ())).keys()))
        if count:
            note = f'{count} -> python -m flowguard check --static --all lists the reviews'
            record = f'{record}; {note}' if record else note
    if references := data.get('references'):
        note = f'{references} reference {"discrepancy" if references == 1 else "discrepancies"} (last check): check --static --all'
        record = f'{record}; {note}' if record else note
    return lines, record


def assess(found):
    """`found` with its `summary` for the session brief: every issue it holds but those known.toml's ignore entries
    cover (`signals.ignore_covers`, its entries `found.known`), as 4.3's `[structure]` decision closed one. Any other entry
    (`leave`, `ask`, `fix`) keeps its issue counted, for it is still open; an entry changes only the lines
    (`signals.deliver`). The generated regions out of date and those that cannot be written are those
    `docs.findings` counted."""
    from .signals import ignore_covers
    found.summary = summary([issue for issue in found.issues if not ignore_covers(issue, found.known)],
                            found.stats['stale_regions'], found.stats['unwritable_regions'])
    if found.stats.get('references'):
        found.summary['references'] = found.stats['references']
    return found
