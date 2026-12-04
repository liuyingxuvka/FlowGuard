"""Facts about models, fields and source declarations for the show and docs commands."""

from __future__ import annotations

import re

from flowguard.map.common import is_test_file


def _counted(number, noun, plural=None):
    """`1 reader`, `2 readers`, `1 copy`, `3 copies`: a count with its noun in the number it needs."""
    return f'{number} ' + (noun if number == 1 else plural or noun + 's')


def field_spellings(graph):
    """{casefolded spelling: its spellings as the schema declares them} of each Prisma model field and of each
    model's every field: `Model.field` and the `table.column` of its `@@map` and `@map` name the same column, and
    `Model.*` and `table.*` every column of that table, so `show project_requests.status` finds what a known site or
    an agreement writes as `ProjectRequest.status` (and `ProjectMember.*` for `show project_members`), and the
    other way round."""
    found = {}
    for schema in graph.schemas():
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            table = item.get('table') or item['name']
            pairs = [({f'{item["name"]}.{column["name"]}', f'{table}.{column.get("column") or column["name"]}'})
                     for column in item.get('fields', ())] + [{f'{item["name"]}.*', f'{table}.*'}]
            for names in pairs:
                for name in names:
                    found.setdefault(name.casefold(), set()).update(names)
    return found


def model_known(graph, model):
    """Does the map know `model`: a Prisma model of that name (or of that table, `@@map`), a SQL table, a top-level
    TS interface, class or type alias, or a class of the map (Python, C#)? `show Model.field` lists the zod keys of
    the field's name only for a model it knows (`declaration_lines`)."""
    folded = model.casefold()
    for schema in graph.schemas():
        if schema['kind'] == 'prisma':
            if any(item['name'] == model or (item.get('table') or '').casefold() == folded for item in schema.get('models', ())):
                return True
        elif any((item.get('name') or item.get('table') or '').casefold() == folded
                 for item in [*schema.get('tables', ()), *schema.get('changes', ())]):
            return True
    if model in graph.ts_type_files():
        return True
    return graph.con.execute("SELECT 1 FROM node WHERE kind = 'class' AND (qual = ? OR qual LIKE ?) LIMIT 1",
                             (model, '%.' + model)).fetchone() is not None


def field_absent(graph, model, field):
    """What the map knows `model` as when that has no field `field`: the Prisma models of that name or `@@map`
    table and the SQL tables of that name, whose fields and columns the map reads (`Prisma model Job (table
    jobs)`, `database table bookings`), and the top-level TS types of that name (`TS type Job`); [] when none of
    them is a Prisma model or SQL table, or one of them has the field: a Prisma field of that name or column
    (`@map`), a column of that name in a table of the model (its `@@map` table too) as the SQL descriptions the
    columns check compares give it (`sql.describe`: each file's CREATE TABLE, ALTER ADD, DROP and RENAME COLUMN
    in order, SQLite's rebuild `ALTER TABLE new_t RENAME TO t`, the Prisma migrations of a folder as one; a
    CREATE TABLE ... AS SELECT has every column) or as an upgrade script's ALTER ADD gives a table another file
    creates (`altered`), a TS type's member (a TS type that `extends` another, or whose
    members are not an object type, counts as having it). `show Model.field` then lists no zod key of that name,
    which would match by the name alone (`declaration_lines`)."""
    from ..structure.readers.sql import describe
    folded, column = model.casefold(), field.casefold()
    known, tables = [], {folded}
    for schema in graph.schemas():
        if schema['kind'] != 'prisma':
            continue
        for item in schema.get('models', ()):
            if item['name'] == model or (item.get('table') or '').casefold() == folded:
                if any(entry['name'] == field or (entry.get('column') or '').casefold() == column for entry in item.get('fields', ())):
                    return []
                tables.add((item.get('table') or item['name']).casefold())
                known.append(f'Prisma model {item["name"]}' + (f' (table {item["table"]})' if item['name'] != model else ''))
    for description in describe(graph.schemas()):        # the tables as the columns check reads them
        for key, table in description['tables'].items():
            if key in tables:
                if table['columns'] is None or column in table['columns']:
                    return []           # a CREATE TABLE ... AS SELECT does not spell its columns
                if key == folded:
                    known.append(f'database table {table["name"]}')
        if any(column in description['altered'].get(key, ()) for key in tables):
            return []
    if not known:
        return []
    for path in sorted(graph.ts_type_files().get(model, ())):
        members = _ts_members(graph, path, model)
        if members is None or field in members:
            return []
        known.append(f'TS type {model}')
    return list(dict.fromkeys(known))


def _ts_members(graph, path, name):
    """The member names of the top-level TS interfaces, object type aliases and classes `name` of one file (its
    fields, methods and a constructor's parameter properties); None when one of them has members this does not
    read: it `extends` another, is a type alias of anything but an object type, or has an index signature."""
    from ..structure.readers.common import parse, text
    from ..structure.readers.registry import language_for
    source, tree = parse((graph.root / path).read_bytes(), language_for(path))
    members, seen = set(), False
    for statement in tree.root_node.named_children:
        node = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if node is None or node.type not in ('interface_declaration', 'type_alias_declaration', 'class_declaration',
                                             'abstract_class_declaration') \
                or text(node.child_by_field_name('name'), source) != name:
            continue
        seen = True
        body = node.child_by_field_name('value') if node.type == 'type_alias_declaration' else node.child_by_field_name('body')
        if body is None or body.type not in ('object_type', 'interface_body', 'class_body') or any(
                child.type == 'extends_type_clause' or child.type == 'class_heritage' and any(
                    part.type == 'extends_clause' for part in child.named_children) for child in node.named_children):
            return None
        for member in body.named_children:
            if member.type == 'index_signature':
                return None
            key = member.child_by_field_name('name')
            if key is not None:
                members.add(text(key, source)[1:-1] if key.type == 'string' else text(key, source))
            if member.type == 'method_definition' and text(key, source) == 'constructor':
                for parameter in member.child_by_field_name('parameters').named_children:
                    pattern = parameter.child_by_field_name('pattern')
                    if pattern is not None and pattern.type == 'identifier' and any(
                            child.type in ('accessibility_modifier', 'override_modifier') or child.type == 'readonly'
                            for child in parameter.children):
                        members.add(text(pattern, source))
    return members if seen else None


def _declared_by_tests(row):
    """Do only test files declare this value set (`MapHandle.value_sets` row): the files declaring a TS type's member
    with it (its `scope`), or the files of an enum or a CHECK (`is_test_file`, the map's test flag)?"""
    return all(map(is_test_file, row['scope'] if row['kind'] == 'ts-type' else row['files']))


def _where(places):
    """The places of one declaration as `show` prints them: the first three, then how many more."""
    return ', '.join(places[:3]) + (f' and {len(places) - 3} more' if len(places) > 3 else '')


def value_sets_named(graph, name, *, file=None):
    """[(values, where, files, used, enum)] of the value sets declared under `name`, one selection for the values lines
    of `show NAME` (`declaration_lines`) and a `generate values NAME` region (`docs.generated`): for `Model.field` the
    map's value sets of that key (`MapHandle.value_sets`: an enum of a schema in use, a CHECK, a TS type's member),
    then the enum each Prisma schema the value gate does not read types the field with; for any other name the JS/TS
    value sets declared under it (`MapHandle.declarations(exported=False)`), then the Prisma enums of that name in
    every schema the map reads (`_schema_enums`). A set only test files declare is left out (`is_test_file`,
    `_declared_by_tests`). `where` is what its values line prints in parentheses (a schema not in use says so),
    `files` the files that declare it, `used` False for the enum of a schema the code does not use (which show lists
    and a region does not write), `enum` whether it is a Prisma enum (which a region prefers)."""
    model, dot, field = name.partition('.')
    found = {}
    if dot and field and '.' not in field:
        for item in graph.value_sets():
            if item['name'] == name and not _declared_by_tests(item) and (file is None or file in item['files']):
                places, files, kinds = found.setdefault(tuple(item['values']), ([], [], set()))
                places.append(item['where'])
                files.extend(item['files'])
                kinds.add(item['kind'])
        rows = [(values, _where(places), tuple(dict.fromkeys(files)), True, 'prisma-enum' in kinds)
                for values, (places, files, kinds) in found.items()]
        return rows + [row for row in _schema_enums(graph, model=model, field=field) if file is None or file in row[2]]
    for item in graph.declarations(exported=False):
        if item['name'] == name and not is_test_file(item['file']) and (file is None or file == item['file']):
            places, files = found.setdefault(tuple(item['values']), ([], []))
            places.append(f'{item["file"]}:{item["line"]}')
            files.append(item['file'])
    rows = [(values, _where(places), tuple(dict.fromkeys(files)), True, False)
            for values, (places, files) in found.items()]
    return rows + [row for row in _schema_enums(graph, enum=name) if file is None or file in row[2]]


def _schema_enums(graph, *, enum=None, model=None, field=None):
    """[(values, where, files, used, True)] of Prisma enums (`archived` files and test files left out), one row per enum
    name, members and state of its schema: with `enum`, each enum of that name in every schema the map reads; with `model`
    and `field`, the enum that types the field in each schema the value gate does not read (`MapHandle.value_sets`
    holds the enums of the schemas in use): a schema not in use (`prisma_schemas_in_use`: a provider template such as
    `schema.sqlite.prisma`), and a guessed schema whose model a schema in use defines. `where` names the enum and
    where it is declared, then the schema's state unless it is in use: `enum AssignmentStatus
    backend/prisma/schema.sqlite.prisma:36, a schema not in use`; `used` whether the code uses that schema for it (a
    schema in use; a guessed one where no schema in use defines the model, as `MapHandle.value_sets` takes it)."""
    from flowguard.structure.readers.prisma import schema_folders
    in_use, guessed = graph.prisma_schemas_in_use(), graph.prisma_schemas_guessed()
    schemas = schema_folders(graph._live_prisma())
    defined = {item['name'] for schema in schemas if schema['files'][0] in in_use and schema['files'][0] not in guessed
               for item in schema['models']}
    found = {}
    for schema in schemas:
        first = schema['files'][0]
        enums = {item['name']: item for item in schema['enums']}
        if enum is not None:
            why = '' if first in in_use and first not in guessed else 'a schema not in use' if first not in in_use \
                else 'a guessed schema'
            named = [enums[enum]] if enum in enums else []
        elif first in in_use and (first not in guessed or model not in defined):
            continue                    # value_sets holds this schema's enums
        else:
            why = 'a schema not in use' if first not in in_use else 'a guessed schema; a schema in use defines the model'
            named = [enums[column['type']] for item in schema['models'] if item['name'] == model
                     for column in item['fields'] if column['name'] == field and column['type'] in enums]
        for item in named:
            if item['fields'] and not is_test_file(item['file']):
                values = tuple(member['name'] for member in item['fields'])
                found.setdefault((values, item['name'], why), []).append((item['file'], item['line']))
    rows = []
    for (values, name, why), places in found.items():
        state = why if len(places) == 1 else {'a guessed schema': 'guessed schemas'}.get(why, why.replace('a schema', 'schemas'))
        where = f'enum {name} ' + ', '.join(f'{file}:{line}' for file, line in places) + (f', {state}' if why else '')
        rows.append((values, where, tuple(dict.fromkeys(file for file, _ in places)), why in ('', 'a guessed schema'),
                     True))
    return rows


def _spelled_value(written):
    """A JS/TS table value as a table line prints it: the literal as the source spells it (`'Day'`, `"Day"`, `true`,
    `null`, `8`), `(not a literal)` for any other expression (`appConfig.isProduction`)."""
    return '(not a literal)' if written is None else written


def mapped_fields(graph, name):
    """{`Model.field`: (model, field)} of the Prisma fields a `Model.field` or `table.column` names, in the schemas'
    order: a model by its name or its `@@map` table, a field by its name or its `@map` column, compared casefolded
    but a model's and a field's own name (code-0: `show assignments.fte_share` answers with Assignment.fteShare as
    `show Assignment.fteShare` does); {} for a name without one dot."""
    model, dot, field = name.partition('.')
    if not dot or not field or '.' in field:
        return {}
    folded, column = model.casefold(), field.casefold()
    found = {}
    for schema in graph.schemas():
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            if item['name'] == model or (item.get('table') or '').casefold() == folded:
                for entry in item.get('fields', ()):
                    if entry['name'] == field or (entry.get('column') or '').casefold() == column:
                        found.setdefault(f'{item["name"]}.{entry["name"]}', (item['name'], entry['name']))
    return found


CAMEL_WORDS = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+')     # `PSPElement`: PSP, Element


def _schema_models(schema, models):
    """The models of `models` a zod schema object belongs to (gate-3, GB-2): of those whose camel-case words its name
    holds as consecutive words, in any letter case, the one with the longest name (`lendingAssignmentCreateSchema`
    holds Assignment and LendingAssignment and belongs to LendingAssignment; `createAssignmentSchema` belongs to
    Assignment; `batchAssignSchema`, whose words are batch, assign and schema, to none); each of several equally
    long ones."""
    words = [word.casefold() for word in CAMEL_WORDS.findall(schema)]
    held = []
    for model in dict.fromkeys(models):
        parts = [word.casefold() for word in CAMEL_WORDS.findall(model)]
        if parts and any(words[start:start + len(parts)] == parts for start in range(len(words) - len(parts) + 1)):
            held.append(model)
    longest = max(map(len, held), default=0)
    return {model for model in held if len(model) == longest}


def _zod_lines(graph, names, models, *, paths=None):
    """The `zod key` lines of `declaration_lines` for the object keys `names` (`zod_bounds`, matched by the name
    alone): those of the field's own schema objects first, the ones that belong to one of `models` among the map's
    Prisma models and `models` (`_schema_models`, gate-3), then one line that says the others are keys of the same name
    in other schema objects, then those; in file and line order."""
    keys = {}
    for key in dict.fromkeys(names):
        keys.update(zod_bounds(graph, key, paths=paths))
    every = [*models, *(item['name'] for schema in graph.schemas() if schema['kind'] == 'prisma'
                        for item in schema.get('models', ()))]
    own, other = [], []
    for (file, schema, key, bounds), at in sorted(keys.items(), key=lambda item: (item[0][0], item[1][0])):
        (own if _schema_models(schema, every) & set(models) else other).append(
            f'zod key {key} in {schema}: {bounds} (' + _where([f'{file}:{line}' for line in at]) + ')')
    if not other:
        return own
    said = ('the zod line below is a key of the same name in another schema object' if len(other) == 1 else
            f'the {len(other)} zod lines below are keys of the same name in other schema objects') + ', matched by the name only'
    return [*own, said, *other]


def declaration_lines(graph, name, *, file=None):
    """`show NAME` (4.4): what the map already read about a name, ahead of who writes and reads it. For `Model.field`
    or `table.column`, the Prisma fields it names (`mapped_fields`: by the model's name or `@@map` table, the field's
    name or `@map` column), each distinct declaration in the Prisma schemas and in the SQL files with the files that
    declare it so (declarations that differ between files are lines of their own), the zod number schemas of an
    object key of the field's name and of each Prisma field's name (`_zod_lines`: the schema objects that belong to the
    model first, by the longest model name their name holds; only for a model the map knows, `model_known`, and not
    for a field its Prisma models, SQL tables and TS types lack, `field_absent`) and its value sets and those of each Prisma field (`value_sets_named`: an enum of a
    schema in use, a CHECK, a TS type, then the enum of each Prisma schema not in use that types the field); for a
    bare name, the value of a JS/TS module-level literal constant, an array of literals too, and of a module-level
    object whose every value is a literal and that no labels or values line shows (`const HOURS_PER_PERIOD = { DAY: 8,
    WEEK: 40 }`; a Python, C, C++ or C# module constant gives none: their rows name a field), the declaration of a
    module-level constant whose value is a call (`_called_constants`: `const batchAssignSchema = z.object(...)`, with
    the zod lines of the keys of the schema object of that name), the members of each value set declared under that
    name (a JS/TS set, a Prisma enum) and the keys and labels of each JS/TS table of that name the labels check reads
    (`MapHandle.labels_read`; another module-level object gives no line), each label as the source spells it. A value
    set, constant or table only test files declare is left out (`is_test_file`); a CHECK that code builds as a string
    and runs (`$executeRawUnsafe`) is not read: only `.sql` files give ranges and CHECK sets. A column line gives the
    type each SQL description (`sql.describe`, as the columns check reads them: a file, or a Prisma migrations folder
    as its migrations leave it, archives left out) ends with, at its last declaration, and the type an upgrade
    script's ALTER TABLE ADD gives a table another file creates (`added`)."""
    import json
    from ..structure.readers.sql import describe

    lines = []
    schemas = [schema for schema in graph.schemas() if file is None or file == schema['file']]
    model, dot, field = name.partition('.')
    if dot and field and '.' not in field:
        if not model_known(graph, model):
            return lines
        mapped = mapped_fields(graph, name)
        declared, tables, wanted = {}, {model.casefold()}, {field.casefold()}
        for schema in schemas:
            for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
                for column in item.get('fields', ()):
                    spelled = f'{item["name"]}.{column["name"]}'
                    if mapped.get(spelled) == (item['name'], column['name']):
                        tables.add((item.get('table') or item['name']).casefold())
                        text = column['type'] + ('[]' if column.get('list') else '') + ('?' if column.get('optional') else '')
                        text += f' {column["attributes"]}' if column.get('attributes') else ''
                        declared.setdefault((spelled, text), []).append(f'{schema["file"]}:{column["line"]}')
                        wanted.add((column.get('column') or column['name']).casefold())
        sql, bounded = {}, {}
        # Each SQL description's column as the columns check reads it (`sql.describe` of the files that are not
        # `archived`): the type its last declaration gives, a migrations folder's rebuilds applied (pt-smoke-1), and
        # the column an upgrade script adds to a table another file creates (code-0).
        for description in describe([schema for schema in schemas if not graph.archived(schema['file'])]):
            for key, table in description['tables'].items():
                if key in tables:
                    for column, last in table['declared'].items():
                        if column in wanted:
                            sql.setdefault(f'{table["name"]}.{table["columns"][column]} {last["type"] or "(no type)"}',
                                           []).append(f'{last["file"]}:{last["line"]}')
            for key, added in description['added'].items():
                if key in tables:
                    for column, last in added.items():
                        if column in wanted:
                            sql.setdefault(f'{last["table"]}.{last["name"]} {last["type"] or "(no type)"}',
                                           []).append(f'{last["file"]}:{last["line"]}')
        for schema in schemas:
            if schema['kind'] != 'sql':
                continue
            for item in [*schema.get('tables', ()), *schema.get('changes', ())]:
                if (item.get('name') or item.get('table') or '').casefold() in tables:
                    for bound in item.get('ranges', ()):
                        if bound['column'].casefold() in wanted:
                            low = f'{bound["low"]} {"<=" if bound["low_inclusive"] else "<"} ' if 'low' in bound else ''
                            high = f' {"<=" if bound["high_inclusive"] else "<"} {bound["high"]}' if 'high' in bound else ''
                            table_name = item.get('name') or item.get('table')
                            bounded.setdefault(f'{table_name}.{bound["column"]}: {low}{bound["column"]}{high}', []).append(
                                f'CHECK {schema["file"]}:{bound["line"]}')
        lines.extend(f'declared {spelled}: {text} ({_where(places)})' for (spelled, text), places in declared.items())
        lines.extend(f'column {text} ({_where(places)})' for text, places in sql.items())
        lines.extend(f'range {text} ({_where(places)})' for text, places in bounded.items())
        if not field_absent(graph, model, field):        # a key of a field the model lacks matches by its name alone
            lines.extend(_zod_lines(graph, [field, *(own for _, own in mapped.values())],
                                    [model, *(owner for owner, _ in mapped.values())],
                                    paths={file} if file is not None else None))
        for spelled in dict.fromkeys([name, *mapped]):
            lines.extend(f'values {spelled}: {" | ".join(map(str, values))} ({where})'
                         for values, where, *_ in value_sets_named(graph, spelled, file=file))
        return list(dict.fromkeys(lines))
    constants, tables = {}, {}
    declared_at = {(item['file'], item['line']) for item in graph.declarations(exported=False) if item['name'] == name and (file is None or file == item['file'])}
    for row in graph.assignments():
        if (file is None or file == row['file']) and row.get('target') == name and not row.get('field') and row.get('literal') and ':' not in row['node'] \
                and not is_test_file(row['file']) and (row['file'], row['line']) not in declared_at:
            constants.setdefault(json.dumps(row['value'], ensure_ascii=False), []).append(f'{row["file"]}:{row["line"]}')
    # The tables the labels check reads, their labels as the source spells them; a `{K: 'V'} as const` code object
    # is a value set: its values line only.
    labelled = set()
    for row in graph.labels_read(graph.label_rows()):
        if (file is None or file == row['file']) and row['name'] == name and (row['file'], row['line']) not in declared_at and not is_test_file(row['file']):
            labels = ', '.join(f'{key} {_spelled_value(row["written"][key])}' for key in row['values'])
            tables.setdefault(labels, []).append(f'{row["file"]}:{row["line"]}')
            labelled.add((row['file'], row['line']))
    # Another module-level object whose every value is a literal is a constant (pt-smoke-2: HOURS_PER_PERIOD), as the
    # source spells it; one with any other value, or a member the reader leaves out, prints nothing.
    objects = {}
    for row in graph.label_rows():
        if (file is None or file == row['file']) and row['kind'] == 'const_tables' and row['name'] == name and row['whole'] and None not in row['written'].values() \
                and not is_test_file(row['file']) and (row['file'], row['line']) not in declared_at | labelled:
            value = '{ ' + ', '.join(f'{key}: {spelled}' for key, spelled in row['written'].items()) + ' }'
            objects.setdefault(value, []).append(f'{row["file"]}:{row["line"]}')
    lines.extend(f'const {name} = {value} ({_where(places)})' for value, places in [*constants.items(), *objects.items()])
    for spelled, path, line in _called_constants(graph, name, declared_at, file=file):        # gate-4: a zod schema, a call
        lines.append(f'{spelled} ({path}:{line})')
        lines.extend(f'zod key {key} in {schema}: {bounds} (' + _where([f'{path}:{at}' for at in places]) + ')'
                     for (_, schema, key, bounds), places in zod_bounds(graph, schema=name, paths={path}).items())
    lines.extend(f'values {name}: {" | ".join(map(str, values))} ({where})'
                 for values, where, *_ in value_sets_named(graph, name, file=file))
    lines.extend(f'table {name}: {labels} ({_where(places)})' for labels, places in tables.items())
    return list(dict.fromkeys(lines))


CALLEE = re.compile(r"[\w$.<>\[\]?,'\" ]+")       # a callee a declaration line spells: names, members, type arguments


def _first_call(node):
    """The call a value makes first: through the callee of each call and the object of each member access, down to
    the call whose callee holds no other call (`z.object(...)` of `z.object({...}).strict()`, `wrap(...)` of
    `wrap(z.object({...}))`, `foo(...)` of `await foo().bar`); None for a value without a call."""
    found = None
    while node is not None:
        if node.type in ('call_expression', 'new_expression'):
            found = node
            node = node.child_by_field_name('function' if node.type == 'call_expression' else 'constructor')
        elif node.type in ('member_expression', 'subscript_expression'):
            node = node.child_by_field_name('object')
        elif node.type in ('parenthesized_expression', 'non_null_expression', 'as_expression', 'satisfies_expression',
                           'await_expression'):
            node = node.named_children[0] if node.named_children else None
        else:
            break
    return found


def _called_constants(graph, name, excluded=frozenset(), *, file=None):
    """[(declaration, file, line)] of the JS/TS module-level declarations of `name` outside test files whose value is
    no literal and holds a call (gate-4, Planning Tool's `show batchAssignSchema` printed only names that share a
    word): the keyword and the value up to its first call (`_first_call`), as the source spells it with its white
    space folded, then `(...)` for the arguments (`const batchAssignSchema = z.object(...)`, `export const
    lendingUpdateSchema = requireAtLeastOneValue(...)` as `const lendingUpdateSchema = requireAtLeastOneValue(...)`,
    `const cache = new Map<string, number>(...)`); a callee that is no name or member (an IIFE) is `(...)` too. A
    value without a call (an object, a template string, a function, a name) gives none, and so does a declaration
    at a place in `excluded` (a value set's)."""
    from ..structure.readers.common import parse, text
    from ..structure.readers.registry import ECMA, language_for
    rows = {}
    for row in graph.assignments(include_unknown=True):
        if (file is None or file == row['file']) and row.get('target') == name and not row.get('field') and not row.get('literal') and row.get('form') == 'declarator' \
                and ':' not in row['node'] and language_for(row['file']) in ECMA and not is_test_file(row['file']) \
                and (row['file'], row['line']) not in excluded:
            rows.setdefault(row['file'], set()).add(row['line'])
    found = []
    for file, wanted in rows.items():
        source, tree = parse((graph.root / file).read_bytes(), language_for(file))
        for statement in tree.root_node.named_children:
            declaration = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
            if declaration is None or declaration.type not in ('lexical_declaration', 'variable_declaration'):
                continue
            keyword = declaration.children[0].type
            for declarator in declaration.named_children:
                spot = declarator.child_by_field_name('name')
                value = declarator.child_by_field_name('value')
                if declarator.type != 'variable_declarator' or spot is None or text(spot, source) != name \
                        or spot.start_point.row + 1 not in wanted or value is None:
                    continue
                call = _first_call(value)
                if call is None:
                    continue
                given = call.child_by_field_name('arguments')
                end = given.start_byte if given is not None else call.end_byte
                callee = re.sub(r'\s*\.\s*', '.', ' '.join(source[value.start_byte:end].decode('utf-8').split()))
                callee = callee if CALLEE.fullmatch(callee) else '(...)'
                tail = '' if given is None else '`...`' if given.type == 'template_string' else '(...)'
                found.append((f'{keyword} {name} = {callee}{tail}', file, spot.start_point.row + 1))
    return found


def model_lines(graph, name, *, file=None):
    """`show MODEL` and `show table` (5.0, Planning Tool's `show CapacityCalendarEntry` printed only functions that
    share a word with it): a Prisma model of that name or `@@map` table, or a SQL table of that name, as one line per
    Prisma schema that declares it, with its `@@map` table and its number of fields (`model CapacityCalendarEntry
    (table capacity_calendar_entries): 20 fields (backend/prisma/schema.prisma:984)`), one line per SQL description
    that has the table (`sql.describe`: a file, or a Prisma migrations folder as its migrations leave the table) with
    its number of columns, archives left out as the column lines and the columns check leave them out
    (`MapHandle.archived`, Z-8: `docs/database-history/...` describes no database), then one line that counts its
    writes (`MapHandle.writes` rows of the model or table, one per write call) and its reads (`MapHandle.queries` of
    the model, `MapHandle.sql_reads` of its tables) and names the view that lists a field's: `show MODEL.FIELD`. []
    for any other name."""
    from ..structure.readers.sql import describe
    folded = name.casefold()
    lines, models, tables = [], set(), set()
    schemas = [schema for schema in graph.schemas() if file is None or schema['file'] == file]
    for schema in schemas:
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            table = item.get('table') or item['name']
            if item['name'] == name or table.casefold() == folded:
                models.add(item['name'])
                tables.add(table.casefold())
                mapped = f' (table {table})' if table != item['name'] else ''
                lines.append(f'model {item["name"]}{mapped}: {_counted(len(item.get("fields", ())), "field")} '
                             f'({schema["file"]}:{item["line"]})')
    tables.add(folded)
    for description in describe([schema for schema in schemas if not graph.archived(schema['file'])]):
        for key, table in sorted(description['tables'].items()):
            if key in tables:
                columns = 'columns the CREATE TABLE ... AS SELECT does not spell' if table['columns'] is None \
                    else _counted(len(table['columns']), 'column')
                where = f'{table["file"]}:{table["line"]}'
                if description['description'].endswith('/'):        # a migrations folder, read as one
                    where = f'{description["description"]} as its migrations leave it, created at {where}'
                lines.append(f'table {table["name"]}: {columns} ({where})')
    if not lines:
        return []
    written = [row for row in graph.writes(name) if row.get('model') in models
               or str(row.get('table') or '').casefold() in tables]
    calls = {(row['file'], row['call_line'], row['function'], row['kind']) for row in written}
    reads = [*(row for model in sorted(models) for row in graph.queries(model)),
             *(row for table in sorted(tables) for row in graph.sql_reads(table))]
    shown = sorted(models)[0] if models else name
    readers = {(row['file'], row['function']) for row in reads}
    lines.append(f'{shown} on the map: {_counted(len(calls), "write")} in '
                 f'{_counted(len({(row["file"], row["function"]) for row in written}), "function")}, '
                 f'{_counted(len(reads), "read")} in {_counted(len(readers), "function")}: python -m flowguard show '
                 f'{shown}.{"FIELD" if models else "COLUMN"} lists the writes and reads of one')
    return lines


HOLDER_METHODS = 3      # the methods a holder line names without --full


def method_holders(graph, name):
    """{(file, kind, place): [(line, member)]} of the module-level object literals (`export const capacityService =
    {`) and classes named `name` whose members the map holds, each member by its line: a function or method node
    whose `holder` is `name` and that no other function holds (`MapHandle.call_index` reads them so), named as a
    member access spells it (`member`: a method definition, and an arrow function or function expression that is a
    property or a class field, `getAll: (params) => ...`, so `show name.member` finds each, `cli._held_methods`). Kind
    and place are the reader's (`holder_kind`, `holder_line`: the class's line, or that of the declaration holding the
    object; a class expression `const Foo = class Bar {}` is the class Bar there)."""
    from flowguard.structure import store
    found = {}
    for file, qual, line, raw in graph.con.execute(
            "SELECT file, qual, line, raw FROM node WHERE kind IN ('function', 'method') AND file IS NOT NULL"):
        data = store.unpack(raw) if raw else {}
        if data.get('holder') == name and data.get('scope', '') in ('', name):
            found.setdefault((file, data['holder_kind'], data['holder_line']), []).append((line, data['member']))
    return found


def holder_lines(graph, name, *, full=False):
    """`show NAME` of a method holder (K3-0, Planning Tool's `show capacityService` said `not on the map` of
    `export const capacityService = {`): one line per object literal or class of that name (`method_holders`), with
    its place, its number of members and the first HOLDER_METHODS in line order, all of them with `full`: `object
    capacityService (backend/src/services/capacity.service.ts:482): 7 methods: sliceDateRangeByMonth,
    sliceDateRangeByIsoWeek, getCapacityEntriesInRange and 4 more (python -m flowguard show capacityService.METHOD
    prints one)`. The place is the map's own (`holder_line` of its members' node rows), never a search of the
    source (Z-2: `const Svc = class Svc {` has no `const Svc = {`)."""
    lines = []
    for (file, kind, place), methods in sorted(method_holders(graph, name).items()):
        methods.sort()
        names = [method for _, method in methods]
        shown = names if full or len(names) <= HOLDER_METHODS + 1 else names[:HOLDER_METHODS]
        rest = f' and {len(names) - len(shown)} more' if len(shown) < len(names) else ''
        lines.append(f'{kind} {name} ({file}:{place}): {_counted(len(names), "method")}: {", ".join(shown)}{rest} '
                     f'(python -m flowguard show {name}.METHOD prints one)')
    return lines


def field_models_line(graph, name):
    """`show FIELD` of a bare field name (5.0, Planning Tool's `show fteShare` printed only functions that share a word
    with it): one line naming the Prisma models that declare a field of that name or `@map` column, each as the
    `Model.field` its own view takes (`Prisma models with a field fteShare: AbsencePhase.fteShare, Assignment.fteShare
    (python -m flowguard show MODEL.FIELD lists the facts of one)`); '' when none does."""
    folded = name.casefold()
    found = sorted({f'{item["name"]}.{column["name"]}' for schema in graph.schemas() if schema['kind'] == 'prisma'
                    for item in schema.get('models', ()) for column in item.get('fields', ())
                    if column['name'] == name or (column.get('column') or '').casefold() == folded})
    return (f'Prisma models with a field {name}: {", ".join(found)} (python -m flowguard show MODEL.FIELD lists the '
            'facts of one)') if found else ''


NEAREST = 0.75          # difflib ratio from which a field of the model is named as the one a misspelt query meant


def nearest_field(graph, model, field):
    """The field of `model` nearest to `field`, a name `field_absent` found the model lacks: among the fields of its
    Prisma models (by name or `@@map` table; a field's `@map` column too) and the columns of its SQL tables, the
    closest by `difflib` from a ratio of NEAREST, compared casefolded (`CapacityCalendarEntry.valeu` gives `value`);
    '' when none is that close."""
    import difflib
    from ..structure.readers.sql import describe
    folded, names, tables = model.casefold(), {}, {model.casefold()}
    for schema in graph.schemas():
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            if item['name'] == model or (item.get('table') or '').casefold() == folded:
                tables.add((item.get('table') or item['name']).casefold())
                for column in item.get('fields', ()):
                    for spelled in (column['name'], column.get('column') or column['name']):
                        names.setdefault(spelled.casefold(), spelled)
    for description in describe(graph.schemas()):
        for key, table in description['tables'].items():
            if key in tables and table['columns']:
                for spelled in table['columns'].values():
                    names.setdefault(spelled.casefold(), spelled)
    close = difflib.get_close_matches(field.casefold(), sorted(names), n=1, cutoff=NEAREST)
    return names[close[0]] if close else ''


ZOD_BOUNDS = {'min': ('low', True), 'gte': ('low', True), 'gt': ('low', False), 'max': ('high', True),
              'lte': ('high', True), 'lt': ('high', False)}
ZOD_SIGNS = {'positive': ('low', '0', False), 'nonnegative': ('low', '0', True), 'negative': ('high', '0', False),
             'nonpositive': ('high', '0', True)}
ZOD_UNREAD = ('refine', 'superRefine', 'transform', 'pipe')     # checks a zod line names and does not read
ZOD_VALUES = {'parse', 'safeParse', 'parseAsync', 'safeParseAsync', 'spa', 'decode', 'decodeAsync', 'safeDecode',
              'safeDecodeAsync', 'encode', 'encodeAsync', 'safeEncode', 'safeEncodeAsync', 'isOptional', 'isNullable',
              'toJSONSchema'}       # the calls of a schema that return no schema: a parsed value, a flag
ZOD_OBJECTS = {'object', 'strictObject', 'looseObject', 'extend', 'safeExtend'}     # the calls a schema's shape is given to
ZOD_WRAPS = {'optional': 0, 'nullable': 0, 'nullish': 0, 'preprocess': 1}      # z.optional(X), z.preprocess(fn, X): X's place
CHAIN = {'call_expression', 'member_expression', 'parenthesized_expression', 'as_expression', 'satisfies_expression',
         'non_null_expression'}
# where a `const` or `let` is visible; a `for (const x of ...)` variable and a `catch (x)` parameter in their statement
SCOPES = {'program', 'statement_block', 'switch_case', 'switch_default', 'for_statement', 'for_in_statement', 'catch_clause'}
JS_NUMBER = re.compile(r'[+-]?(?:0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?)')


def _js_number(spelled):
    """The value of a JS numeric literal as `_Source.number` spells it (`-2_147_483_648`, `0x10`, `1e3`), else None
    (a bigint, a name)."""
    if spelled is None or not JS_NUMBER.fullmatch(spelled):
        return None
    plain = spelled.replace('_', '')
    return int(plain, 0) if re.match(r'[+-]?0[xXoObB]', plain) else float(plain)


class _Source:
    """One JS/TS file's syntax for `zod_bounds`: its `const` and `let` declarations by the scope holding them (a
    name such a scope or a function binds otherwise hides the outer ones), and the call chains and numbers they
    name."""

    def __init__(self, source, tree):
        from ..structure.readers.common import text, walk
        self.text = lambda node: text(node, source)
        self.constants = {}             # {(scope id, name): value node, None for a binding whose value is not read}
        for node in walk(tree.root_node):
            if node.type == 'lexical_declaration' and node.children[0].type in ('const', 'let'):
                scope = node.parent
                while scope is not None and scope.type not in SCOPES:
                    scope = scope.parent
                for declarator in node.named_children:
                    name = declarator.child_by_field_name('name')
                    if scope is None or declarator.type != 'variable_declarator' or name is None:
                        continue
                    if name.type == 'identifier':
                        self.constants[scope.id, self.text(name)] = declarator.child_by_field_name('value')
                    else:                       # `const { share } = ...`: a name that hides, its value not read
                        self.constants.update(((scope.id, bound), None) for bound in self.names(name))
            elif node.type == 'for_in_statement' and node.child_by_field_name('kind') is not None:
                self.constants.update(((node.id, bound), None) for bound in self.names(node.child_by_field_name('left')))
            elif node.type == 'catch_clause':
                self.constants.update(((node.id, bound), None) for bound in self.names(node.child_by_field_name('parameter')))

    def constant(self, node, name):
        """The value of the `const NAME` (or `let NAME = ...`) that `node` sees: the nearest enclosing scope's, else
        None, also when a nearer binding hides it (a parameter of an enclosing function, a `let` without a value,
        a `for (const NAME of ...)` variable, a `catch (NAME)` parameter, a destructured `const { NAME }`)."""
        from ..structure.readers.ecma import FUNCTIONS
        while node is not None:
            if node.type in SCOPES and (node.id, name) in self.constants:
                return self.constants[node.id, name]
            if node.type in FUNCTIONS and name in self.parameters(node):
                return None
            node = node.parent
        return None

    def parameters(self, function):
        """The names a function's parameters bind (their patterns; types and default values left out)."""
        return {name for part in ('parameters', 'parameter') for name in self.names(function.child_by_field_name(part))}

    def names(self, pattern):
        """The names a binding pattern binds (`share`, `{ share, a: b = 1 }`, `[x, ...rest]`, a parameter list),
        types and default values left out."""
        names, stack = set(), [pattern]
        while stack:
            node = stack.pop()
            if node is None or node.type == 'type_annotation':
                continue
            if node.type in ('identifier', 'shorthand_property_identifier_pattern'):
                names.add(self.text(node))
                continue
            skip = [node.child_by_field_name('value') if node.type in ('required_parameter', 'optional_parameter') else None,
                    node.child_by_field_name('right') if node.type in ('assignment_pattern', 'object_assignment_pattern') else None,
                    node.child_by_field_name('key') if node.type == 'pair_pattern' else None]
            stack.extend(child for child in node.named_children if not any(child == other for other in skip if other is not None))
        return names

    def argument(self, call, index):
        """A call's argument at `index`, comments left out; None when it has fewer."""
        from ..structure.readers.ecma import COMMENTS
        arguments = call.child_by_field_name('arguments')
        given = [child for child in arguments.named_children if child.type not in COMMENTS] if arguments is not None else []
        return given[index] if index < len(given) else None

    def number(self, node):
        """A numeric constant's value as the source spells it (`2147483647`, `-2_147_483_648`), through
        parentheses, `as const` and `satisfies`; None for anything else."""
        from ..structure.readers.ecma import operator, unwrap
        node = unwrap(node)
        if node is not None and node.type == 'number':
            return self.text(node)
        if node is not None and node.type == 'unary_expression' and operator(node) in ('-', '+') and len(node.named_children) == 1:
            inner = self.number(node.named_children[0])
            return operator(node) + inner if inner is not None else None
        return None

    def number_steps(self, node, seen=frozenset()):
        """The calls of a zod number schema's chain after its base call (`z.number(`, `z.coerce.number(`), from
        the base outward, as [(method, call)]: those of each same-file or function-local `const` the chain starts
        from first (`fte.max(1)` of `const fte = z.number().min(0)`: min, then max), those of the schema that
        `z.optional(X)`, `z.nullable(X)`, `z.nullish(X)` and `z.preprocess(fn, X)` wrap in place of the base, and
        both schemas of `X.pipe(Y)`, as both run (X's, then Y's at the pipe's place); a Y it cannot read as a number
        schema (an imported schema, `z.transform(fn)`, another schema) keeps X's calls and stands as one unread step
        at its place, `('transform', call)` for `z.transform(` and `('pipe', call)` otherwise; None when the chain is
        not a number schema (`z.string(`, `z.array(`, `.array()` of a number, `.parse(` of one, a pipe from another
        schema, a name no such const holds)."""
        steps = []
        while node is not None and node.type in CHAIN:
            if node.type == 'call_expression':
                callee = node.child_by_field_name('function')
                if callee is None or callee.type != 'member_expression':
                    return None
                steps.append((self.text(callee.child_by_field_name('property')), node))
                node = callee.child_by_field_name('object')
            elif node.type == 'member_expression':
                steps.append((self.text(node.child_by_field_name('property')), None))
                node = node.child_by_field_name('object')
            else:
                node = node.named_children[0] if node.named_children else None
        if node is None or node.type != 'identifier':
            return None
        steps.reverse()
        if self.text(node) == 'z':
            names = [name for name, _ in steps[:2]]
            if names[:1] == ['number'] and steps[0][1] is not None:
                base, inner = 1, []
            elif names == ['coerce', 'number'] and steps[0][1] is None and steps[1][1] is not None:
                base, inner = 2, []
            elif names[:1] and names[0] in ZOD_WRAPS and steps[0][1] is not None:
                base, inner = 1, self.number_steps(self.argument(steps[0][1], ZOD_WRAPS[names[0]]), seen)
            else:
                return None
        else:
            value = self.constant(node, self.text(node))
            if value is None or value.id in seen:
                return None
            base, inner = 0, self.number_steps(value, seen | {value.id})
        if inner is None:
            return None
        found = list(inner)
        for name, call in steps[base:]:
            if call is None or name == 'array' or name in ZOD_VALUES:
                return None             # a property read, `.array()`, a parsed value: no number schema
            if name == 'pipe':
                target = self.argument(call, 0)
                if (piped := self.number_steps(target, seen)) is not None:
                    found.extend(piped)
                else:
                    found.append(('transform' if self.zod_call(target) == 'transform' else 'pipe', call))
            else:
                found.append((name, call))
        return found

    def zod_call(self, node):
        """The method of a direct `z.METHOD(...)` call (`transform` of `z.transform(fn)`), else None."""
        from ..structure.readers.ecma import unwrap
        node = unwrap(node)
        callee = node.child_by_field_name('function') if node is not None and node.type == 'call_expression' else None
        if callee is None or callee.type != 'member_expression' or self.text(callee.child_by_field_name('object')) != 'z':
            return None
        return self.text(callee.child_by_field_name('property'))

    def bound(self, call):
        """(spelled, value) of a bound call's first argument: as the source spells it, a name with its value when a
        `const` it sees holds a number (`MAX_FTE_SHARE=2.0`), and its value as a number when it is one (None for a
        name without a value, `Number.MAX_SAFE_INTEGER`); None without an argument."""
        argument = self.argument(call, 0)
        if argument is None:
            return None
        if argument.type == 'identifier':
            value = self.constant(argument, self.text(argument))
            spelled = self.number(value) if value is not None else None
            return (f'{self.text(argument)}={spelled}', _js_number(spelled)) if spelled is not None else (self.text(argument), None)
        return ' '.join(self.text(argument).split()), _js_number(self.number(argument))

    def refines(self, pair, key):
        """The refines of the schema object a key's `pair` is given in that concern that key, in chain order: each
        `refine(` or `superRefine(` on the chain of its `z.object({...})` (`.extend({...})`, ...) whose function
        destructures the key (`({ value, unitType }) => ...`) or whose arguments name it as the path of an issue
        (`{ path: ['value'] }`); another refine of the object adds nothing."""
        from ..structure.readers.ecma import COMMENTS, FUNCTIONS, unwrap
        from ..structure.readers.common import walk
        shape = pair.parent
        call = shape.parent.parent if shape is not None and shape.parent is not None and shape.parent.type == 'arguments' else None
        if call is None or call.type != 'call_expression' or self.argument(call, 0) != shape:
            return []
        callee = call.child_by_field_name('function')
        if callee is None or callee.type != 'member_expression' or self.text(callee.child_by_field_name('property')) not in ZOD_OBJECTS:
            return []
        found, node = [], call
        while node.parent is not None and node.parent.type in CHAIN and (
                node.parent.type != 'call_expression' or node.parent.child_by_field_name('function') == node):
            parent = node.parent
            method = self.text(node.child_by_field_name('property')) if node.type == 'member_expression' else None
            if parent.type == 'call_expression' and method in ('refine', 'superRefine'):
                check = unwrap(self.argument(parent, 0))
                first = None
                if check is not None and check.type in FUNCTIONS:
                    given = check.child_by_field_name('parameters')
                    first = next((child for child in given.named_children if child.type not in COMMENTS), None) \
                        if given is not None else None
                    first = first.child_by_field_name('pattern') if first is not None and first.type in (
                        'required_parameter', 'optional_parameter') else first
                destructured = first is not None and first.type == 'object_pattern' and any(
                    self.text(child) == key if child.type == 'shorthand_property_identifier_pattern' else
                    self.text(child.child_by_field_name('left')) == key if child.type == 'object_assignment_pattern' else
                    child.type == 'pair_pattern' and self.key_name(child.child_by_field_name('key')) == key
                    for child in first.named_children)
                pathed = any(item.type == 'pair' and self.key_name(item.child_by_field_name('key')) == 'path'
                             and (path := item.child_by_field_name('value')) is not None and path.type == 'array'
                             and (head := next((part for part in path.named_children if part.type not in COMMENTS), None))
                             is not None and head.type == 'string' and self.key_name(head) == key
                             for item in walk(parent.child_by_field_name('arguments')))
                if destructured or pathed:
                    found.append(method)
            node = parent
        return found

    def key_name(self, key):
        """An object key's or a string's name as the source spells it: `value`, `'value'`; None for a computed key."""
        if key is None:
            return None
        if key.type in ('property_identifier', 'identifier', 'shorthand_property_identifier_pattern'):
            return self.text(key)
        return self.text(key)[1:-1] if key.type == 'string' else None


def _narrowed(kept, side, spelled, value, inclusive):
    """One side's bounds of a zod line after one more check of the chain, as zod keeps every check: [(spelled,
    value, inclusive)] in chain order, where of two bounds the line can compare (both numbers, a const with its
    value too, or the same spelling) the stricter stays in the earlier one's place, an exclusive bound being stricter
    than an inclusive one of the same value, and a bound it cannot compare with the others (a name without a value)
    is kept beside them."""
    for index, (other, number, closed) in enumerate(kept):
        if other == spelled or value is not None and number is not None:
            if other == spelled or value == number:
                stricter = closed and not inclusive
            else:
                stricter = value < number if side == 'high' else value > number
            if stricter:
                kept[index] = (spelled, value, inclusive)
            return kept
    kept.append((spelled, value, inclusive))
    return kept


def zod_bounds(graph, field=None, *, schema=None, paths=None):
    """{(file, schema object, key, bounds text): [line]} of the zod number schemas that an object key `field` is given
    in the TS/JS files outside tests, matched by the key's name alone; with `schema`, those of every key (or of
    `field`) whose schema object is the one of that name, in `paths` when given (`show NAME` of a module-level zod
    object, `declaration_lines`). A key counts when its own schema chain is a
    number schema: its base call is `z.number(` or `z.coerce.number(`, directly (`field: z.number()...`), inside
    `z.optional(`, `z.nullable(`, `z.nullish(` or `z.preprocess(fn, ...)`, piped (`X.pipe(Y)`, both read when Y is a
    number schema, else X's with Y named as below)
    or through a `const NAME = ...` of the same file that the key names (`field: NAME...`; a function's own `const`
    or `let` for a key inside it; a nearer parameter, loop variable or catch parameter of that name hides it), so an
    array, object or string key whose nested schemas hold numbers gets no line. The bounds are every check of the
    constant's chain and the key's own, as zod keeps them all: of two bounds of one side that the line can compare
    (numbers, a const with its value) the stricter, and one it cannot compare beside the other (`fteShare <= 2 and
    <= MAX`), as the source spells them: `min`, `gte`, `gt`, `max`, `lte`, `lt`, `positive()`, `nonnegative()`,
    `negative()` and `nonpositive()`; a bound that is a name stays that name, with its value as spelled when a
    `const` it sees holds a number (`MAX_FTE_SHARE=2`, `MIN_SAP_REFERENCE=-2_147_483_648`). A `refine`,
    `superRefine` or `transform` on the chain, and a pipe into a schema it cannot read (`z.transform(fn)` named as a
    transform), is named, not read (`, and a refine that is not read may reject more`), and so is a refine of the
    enclosing schema object that names the key (`_Source.refines`). The schema object is the nearest enclosing
    `z.object(`/`.extend(` (also `strictObject`, `looseObject`, `safeExtend`) whose result the source names (`const NAME
    = z.object(`, `NAME: z.object(`), else the declaration holding the key (`const NAME = wrap(z.object(`), else `an
    unnamed object`. A text reading for `show`, which names each place."""
    from ..structure.readers.common import parse, text, walk
    from ..structure.readers.registry import ECMA, language_for
    if field is None and schema is None:
        raise ValueError('zod_bounds needs a key name or a schema object name')
    found = {}
    pattern = re.compile(rb'\bz\s*\.')
    for (path,) in graph.con.execute('SELECT path FROM file ORDER BY path'):
        language = language_for(path)
        if language not in ECMA or is_test_file(path) or paths is not None and path not in paths:
            continue
        data = (graph.root / path).read_bytes()
        if any(needle.encode() not in data for needle in (field, schema) if needle) or not pattern.search(data):
            continue
        source, tree = parse(data, language)
        reader = _Source(source, tree)

        def head(call):
            """The node a call chain's value goes to: the end of `z.object({...}).strict().refine(...)`'s chain."""
            node = call
            while node.parent is not None and node.parent.type in CHAIN and (
                    node.parent.type != 'call_expression' or node.parent.child_by_field_name('function') == node):
                node = node.parent
            return node

        def named(node):
            """The name the source gives the value `node`: its declarator's or its key's, else None."""
            holder = node.parent
            if holder is not None and holder.type == 'variable_declarator' and holder.child_by_field_name('value') == node:
                return text(holder.child_by_field_name('name'), source)
            if holder is not None and holder.type == 'pair' and holder.child_by_field_name('value') == node:
                return reader.key_name(holder.child_by_field_name('key'))
            return None

        def schema_of(pair):
            holder = pair.parent
            while holder is not None:
                if holder.type == 'call_expression':
                    callee = holder.child_by_field_name('function')
                    method = callee.child_by_field_name('property') if callee is not None and callee.type == 'member_expression' else None
                    if method is not None and text(method, source) in ZOD_OBJECTS and (name := named(head(holder))):
                        return name
                holder = holder.parent
            holder = pair.parent
            while holder is not None and holder.type != 'variable_declarator':
                holder = holder.parent
            return text(holder.child_by_field_name('name'), source) if holder is not None else 'an unnamed object'

        for pair in walk(tree.root_node):
            key = reader.key_name(pair.child_by_field_name('key')) if pair.type == 'pair' else None
            if key is None or field is not None and key != field:
                continue
            steps = reader.number_steps(pair.child_by_field_name('value'))
            if steps is None or schema is not None and schema_of(pair) != schema:
                continue
            sides, unread = {'low': [], 'high': []}, []
            for method, call in steps:
                if method in ZOD_BOUNDS and (bound := reader.bound(call)) is not None:
                    side, inclusive = ZOD_BOUNDS[method]
                    _narrowed(sides[side], side, *bound, inclusive)
                elif method in ZOD_SIGNS:
                    side, bound, inclusive = ZOD_SIGNS[method]
                    _narrowed(sides[side], side, bound, 0, inclusive)
                elif method in ZOD_UNREAD and method not in unread:
                    unread.append(method)
            unread.extend(method for method in dict.fromkeys(reader.refines(pair, key)) if method not in unread)
            low, high = sides['low'], sides['high']
            shown = (f'{low[0][0]} {"<=" if low[0][2] else "<"} ' if low else '') + key + (
                f' {"<=" if high[0][2] else "<"} {high[0][0]}' if high else '') if low or high else f'{key} (no bounds)'
            shown += ''.join(f' and {">=" if inclusive else ">"} {spelled}' for spelled, _, inclusive in low[1:])
            shown += ''.join(f' and {"<=" if inclusive else "<"} {spelled}' for spelled, _, inclusive in high[1:])
            if unread:
                kinds = [f'a {method}' for method in unread]
                shown += (f', and {" and ".join([", ".join(kinds[:-1]), kinds[-1]] if len(kinds) > 1 else kinds)} that '
                          f'{"is" if len(kinds) == 1 else "are"} not read may reject more')
            found.setdefault((path, schema_of(pair), key, shown), []).append(pair.start_point.row + 1)
    return found


def python_read_line(row, name, when=''):
    """The `reads` line of one Python read of the field `name` (a `MapHandle.field_reads` row): `reads Pane._hovered
    app/pane.py:11 Pane.highlighted (attribute)`, a whole-object read by its call (`(asdict)`), `when` after it."""
    whole = ' (whole record)' if row['field'] == '*' else ''
    return f'reads {name} {row["file"]}:{row["line"]} {row["function"]} ({row["method"]}){whole}{when}'


def whole_record_line(graph, name, former):
    """Current whole-record readers of a class that previously declared this field."""
    model, _, field = name.rpartition('.')
    previous = {(row['owner'], row['model']) for row in former if row['field'] == '*'}
    current = {(row['owner'], row['model']) for row in graph.field_reads(name) if row['field'] == '*'}
    readers = list(dict.fromkeys(f'{row["function"]} ({row["method"]})' for row in graph.field_reads()
                                 if row['field'] == '*' and (row['owner'], row['model']) in previous - current))
    return f'whole-record copies of {model} (it no longer declares {field}): ' + ', '.join(readers) if readers else ''
