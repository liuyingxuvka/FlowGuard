"""Prisma schema facts and the binding of Prisma client write paths to models, fields and columns.

The schema reader is line based: `model`, `view`, `type` and `enum` blocks; field name, type,
`?`/`[]`, `@map("...")`, `@relation(name?, fields: [...], references: [...])`, and the block
attribute `@@map("...")`. Prisma is never run. A field whose type names a model of a mapped schema
is a relation (no column of its own); every other field is a column.

`bind` turns the syntax paths the TS/JS reader records for `<client>.<accessor>.<method>(...)`
into writes: the accessor names a model (`centralEmployee` -> `CentralEmployee`), a nested
operation follows the relation to its model, and `connect`/`connectOrCreate`/`disconnect`/`set`
write the foreign-key fields that `@relation(fields: [...])` names, on whichever side holds them.
"""
from __future__ import annotations

import hashlib
import posixpath
import re

BLOCK = re.compile(r'^\s*(model|view|type|enum)\s+([A-Za-z_]\w*)\s*\{\s*$')
FIELD = re.compile(r'^\s*([A-Za-z_]\w*)\s+([A-Za-z_]\w*(?:\([^)]*\))?)(\[\])?(\?)?(?:\s+(.*))?$')
MAP = re.compile(r'@map\(\s*(?:name\s*:\s*)?"([^"]*)"')
BLOCK_MAP = re.compile(r'@@map\(\s*(?:name\s*:\s*)?"([^"]*)"')
_MAPPED_NAME = r'\(\s*(?:name\s*:\s*)?"((?:\\.|[^"\\])*)"\s*\)'
_REVIEW_BLOCK_ATTRIBUTE = re.compile(r'@@(map|schema)\b')
_REVIEW_BLOCK_BINDING = re.compile(r'@@(map|schema)\s*' + _MAPPED_NAME + r'\s*(?://.*)?')
_REVIEW_ENUM_MEMBER = re.compile(r'([A-Za-z_]\w*)(?:\s*@map\s*' + _MAPPED_NAME + r')?\s*(?://.*)?')
ON_DELETE = re.compile(r'@relation\(.*\bonDelete\s*:\s*(\w+)')
OUTPUT = re.compile(r'\boutput\s*=\s*"([^"]*)"')
# The datasource's url: env("NAME") or a literal string.
URL = re.compile(r'^\s*url\s*=\s*(?:env\(\s*"([^"]*)"\s*\)|"([^"]*)")')
SCALARS = {'String', 'Boolean', 'Int', 'BigInt', 'Float', 'Decimal', 'DateTime', 'Json', 'Bytes'}
CONNECTING = {'connect', 'connectOrCreate', 'disconnect', 'set'}


def _strip_comment(line: str) -> str:
    out, quote = [], False
    for i, ch in enumerate(line):
        if ch == '"' and (i == 0 or line[i - 1] != '\\'):
            quote = not quote
        if not quote and line[i:i + 2] == '//':
            break
        out.append(ch)
    return ''.join(out).rstrip()


def _list(text: str, key: str) -> list[str]:
    found = re.search(key + r'\s*:\s*\[([^\]]*)\]', text)
    return [item.strip() for item in found.group(1).split(',') if item.strip()] if found else []


def relation(attributes: str):
    """name, fields and references of an `@relation(...)` attribute, or None."""
    found = re.search(r'@relation\((.*)\)', attributes)
    if not found and '@relation' not in attributes:
        return None
    body = found.group(1) if found else ''
    name = re.match(r'\s*(?:name\s*:\s*)?"([^"]*)"', body)
    return dict(name=name.group(1) if name else '', fields=_list(body, 'fields'), references=_list(body, 'references'))


def _review_binding(block, line):
    """Keep the exact named database binding, or mark its evidence incomplete."""
    attribute = _REVIEW_BLOCK_ATTRIBUTE.match(line)
    database = block['review_database']
    if attribute is None or database is None:
        return
    name = attribute.group(1)
    bound = _REVIEW_BLOCK_BINDING.fullmatch(line)
    if bound is None or name in database:
        block['review_database'] = None
    else:
        database[name] = bound.group(2)


def read(text: str) -> dict:
    """Models (with fields), enums, the datasource provider and url (`env:NAME` or the literal) and the
    generators' `output` folders (as written, relative to the schema's folder) of one schema text."""
    models, enums, provider, block, errors, outputs, url = [], [], '', None, [], [], ''
    datasource = generator = False

    def close(end):
        body = '\n'.join(block.pop('text'))
        block['end'] = end
        block['fp'] = hashlib.sha256(' '.join(body.split()).encode()).hexdigest()[:20]
        members = block.get('review_members')
        if members is not None and (not members or len({name for name, _ in members}) != len(members)):
            block['review_members'] = None
        (enums if block['kind'] == 'enum' else models).append(block)

    for number, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if block is not None and BLOCK.match(line):
            errors.append(f"line {number}: {block['kind']} {block['name']} (line {block['line']}) has no closing brace")
            close(number - 1)
            block = None
        if block is None:
            if re.match(r'^\s*datasource\s+\w+\s*\{', line):
                datasource = True
                continue
            if (found := re.match(r'^\s*generator\s+\w+\s*\{(.*)$', line)):
                outputs += OUTPUT.findall(found.group(1))
                generator = '}' not in found.group(1)
                continue
            if generator:
                outputs += OUTPUT.findall(line)
                generator = '}' not in line
                continue
            if datasource:
                if (found := re.match(r'^\s*provider\s*=\s*"([^"]*)"', line)):
                    provider = found.group(1)
                if (found := URL.match(line)):
                    url = f'env:{found.group(1)}' if found.group(1) is not None else found.group(2)
                if line.strip() == '}':
                    datasource = False
                continue
            if (found := BLOCK.match(line)):
                kind, name = found.groups()
                block = dict(kind=kind, name=name, line=number, end=number, table=name, mapped=False,
                             fields=[], text=[], review_database={})
                if kind == 'enum':
                    block['review_members'] = []
            continue
        block['text'].append(line)
        if line.strip() == '}':
            close(number)
            block = None
            continue
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith('@@'):
            _review_binding(block, raw.strip())
            if block['kind'] != 'enum' and (found := BLOCK_MAP.search(stripped)):
                block['table'], block['mapped'] = found.group(1), True
            continue
        if block['kind'] == 'enum':
            block['fields'].append(dict(name=stripped.split()[0], line=number))
            members = block['review_members']
            if members is not None:
                found = _REVIEW_ENUM_MEMBER.fullmatch(raw.strip())
                if found is None:
                    block['review_members'] = None
                else:
                    name, mapped = found.groups()
                    members.append((name, name if mapped is None else mapped))
            continue
        found = FIELD.match(line)
        if not found:
            continue
        name, kind, many, optional, attributes = found.groups()
        attributes = attributes or ''
        mapped = MAP.search(attributes)
        block['fields'].append(dict(name=name, type=kind, list=bool(many), optional=bool(optional), line=number,
                                    column=mapped.group(1) if mapped else name, mapped=bool(mapped),
                                    relation=relation(attributes), attributes=attributes.strip(),
                                    on_delete=on_delete.group(1) if (on_delete := ON_DELETE.search(attributes)) else ''))
    if block is not None:
        errors.append(f"{block['kind']} {block['name']} (line {block['line']}) has no closing brace")
        close(len(text.splitlines()))
    return dict(kind='prisma', provider=provider, url=url, models=models, enums=enums, errors=errors, outputs=outputs)


def extract(root, rel, data, module, is_test):
    from flowguard.map.common import normalize_newlines
    from .common import blank
    from .registry import language_for
    out = blank(module, data, language_for(rel), parser=dict(engine='flowguard', grammar='prisma-schema', version='1'))
    text = normalize_newlines(data).decode('utf-8-sig', errors='replace')
    schema = read(text)
    if schema['errors']:
        out['parse_error'] = '; '.join(schema['errors'])
    for item in schema['models'] + schema['enums']:
        out['nodes'].append(dict(qual=item['name'], kind='enum' if item['kind'] == 'enum' else 'model', cls='',
                                 line=item['line'], end=item['end'], column=1, end_column=1,
                                 sig=f"{item['kind']} {item['name']}" + (f" @@map(\"{item['table']}\")" if item.get('mapped') else ''),
                                 doc='', fp=item['fp'], shape=[], size=len(item['fields']),
                                 raw=dict(name=item['name'], table=item.get('table', item['name']))))
    for model in schema['models']:
        out['keys'].append(('model', model['name'], model['line'], model['name']))
        out['keys'].append(('table', model['table'], model['line'], model['name']))
    out['schema'] = schema
    return out


# ---- binding Prisma client writes to models ----------------------------------------------------

def lower_first(name: str) -> str:
    return name[:1].lower() + name[1:]


class Models:
    """Every mapped schema's models by name; a model described by several schemas keeps each."""

    def __init__(self, schemas):
        self.by_name: dict[str, list[dict]] = {}
        for file, schema in schemas:
            for model in schema.get('models', []):
                if model['kind'] in ('model', 'view'):
                    self.by_name.setdefault(model['name'], []).append(dict(model, file=file))
        self.by_accessor = {lower_first(name): name for name in self.by_name}
        self.by_table = {}
        for name, descriptions in self.by_name.items():
            for description in descriptions:
                for key in {description['table'].casefold(), name.casefold()}:
                    self.by_table.setdefault(key, set()).add(name)

    def table_model(self, table):
        found = self.by_table.get((table or '').casefold(), set())
        return next(iter(found)) if len(found) == 1 else None

    def column_field(self, model, column, *, with_model=False):
        """The field matched by its Prisma or SQL name, optionally with its declaring model."""
        for description in self.by_name.get(model, []):
            for field in description['fields']:
                if is_column(field, self.by_name) and column.casefold() in (field['column'].casefold(), field['name'].casefold()):
                    return (field, description) if with_model else field
        return (None, None) if with_model else None

    def field(self, model: str, name: str):
        for description in self.by_name.get(model, []):
            for field in description['fields']:
                if field['name'] == name:
                    return field, description
        return None, None

    def children(self, parent: str):
        """[(child model, relation field, key fields, onDelete, required, file, line, nullable)] of every
        relation whose foreign key (on the child) references `parent`; one row per child relation, whichever
        schema describes it. `required`: the key can never be null (`key_required`), so Prisma's default
        refuses the delete; `nullable`: a row can point at no parent (the relation field or a key field is
        optional), as the root of a tree does."""
        found = {}
        for name, descriptions in self.by_name.items():
            for description in descriptions:
                fields = {item['name']: item for item in description['fields']}
                for field in description['fields']:
                    rel = field.get('relation') or {}
                    if field['type'] == parent and rel.get('fields'):
                        nullable = field['optional'] or any(key in fields and fields[key]['optional'] for key in rel['fields'])
                        found.setdefault((name, field['name']), (name, field['name'], tuple(rel['fields']),
                                                                field.get('on_delete', ''), key_required(field, description),
                                                                description['file'], field['line'], nullable))
        return [found[key] for key in sorted(found)]

    def is_relation(self, field) -> bool:
        return field is not None and (field['type'] in self.by_name or field.get('relation') is not None)

    def foreign_keys(self, model: str, field):
        """(model holding the key, key fields) of relation `field` on `model`."""
        rel = field.get('relation') or {}
        if rel.get('fields'):
            return model, rel['fields']
        name = rel.get('name', '')
        for description in self.by_name.get(field['type'], []):
            for other in description['fields']:
                other_rel = other.get('relation') or {}
                if other['type'] == model and other_rel.get('fields') and other_rel.get('name', '') == name:
                    return field['type'], other_rel['fields']
        return None, []


def bind(rows, models: Models):
    """Writes with model, field and column, from one reader's Prisma path rows (one row per written
    field per statement arm and call: the first path that reaches it keeps its position). A row keeps the call's `selector` (its
    `where`), the `callback` that registers its module-level function and, when every path that reaches the field
    is conditional, the `conditional` positions of the first."""
    out, seen = [], {}
    for row in rows:
        base = {key: row[key] for key in ('node', 'function', 'file', 'line', 'column', 'call_line', 'call_column', 'loop', 'selector',
                                          'callback', 'conditional', 'branches') if key in row}
        base.update(how='prisma', method=row['method'], receiver=row.get('receiver', ''), accessor=row['accessor'])
        model = models.by_accessor.get(row['accessor'])
        kind = row['method'] + (':' + row['branch'] if row.get('branch') else '')
        if model is None:
            found = [dict(base, model=None, field=row['path'][0] if row['path'] else '*', db_column=None, table=None,
                          kind=kind, nested=False, unclear=True, schema=None,
                          reason=f"accessor {row['accessor']!r} names no model in a mapped Prisma schema")]
        else:
            written = {key: row[key] for key in ('values', 'refs', 'partial') if key in row}
            found = _walk(base, models, model, row['path'], row['leaf'], kind, row.get('reason', ''), written)
        for item in found:
            key = (item['file'], item['node'], item.get('call_line'), row.get('call_column'),
                   item['model'], item['field'], item['kind'], tuple(item.get('branches', ())))
            if key not in seen:
                seen[key] = len(out)
                out.append(item)
            elif 'conditional' not in item:
                out[seen[key]].pop('conditional', None)     # another path writes the field whatever the condition
    return out


def _write(base, models, model, field_name, kind, *, unclear=False, reason='', nested=False, written=None):
    field, description = models.field(model, field_name)
    table = (description or (models.by_name.get(model) or [{}])[0]).get('table')
    if field is None and field_name not in ('*', '?'):
        reason = reason or f'{model}.{field_name} is not a field of the mapped schema'
    return dict(base, model=model, field=field_name, db_column=field['column'] if field else None, table=table,
                kind=kind, nested=nested, unclear=unclear, reason=reason,
                schema=(description or {}).get('file'), **(written or {}))


CREATING = {'create', 'createMany', 'upsert', 'connectOrCreate'}


def _walk(base, models, model, path, leaf, kind, reason, written=None):
    """Follow [field, op, field, op, ..., field|op] through relations; '...' is a spread at that level."""
    out, nested, op, i = [], False, '', 0
    opaque = reason or 'written value is not an object literal'
    while i < len(path):
        name = path[i]
        if name == '...':
            return out + [_write(base, models, model, '?', kind, unclear=True, nested=nested,
                                 reason=reason or 'spread object: written fields are not visible')]
        if i == len(path) - 1:
            return out + [_write(base, models, model, name, kind, nested=nested, written=written)]
        op = path[i + 1]
        field, _ = models.field(model, name)
        if not models.is_relation(field):
            return out + [_write(base, models, model, name, kind, nested=nested, written=written)]   # {increment: 1}, {set: v}
        holder, keys = models.foreign_keys(model, field)
        if op in CONNECTING or op in CREATING:
            if holder is None:
                out.append(_write(base, models, model, name, op if op in CONNECTING else 'nested:' + op, unclear=True,
                                  nested=True, reason=f'{model}.{name}: no @relation(fields: [...]) on either side '
                                                      '(implicit join table)'))
            else:
                out += [_write(base, models, holder, key, op if op in CONNECTING else 'nested:' + op, nested=True)
                        for key in keys]
        if op in CONNECTING and op != 'connectOrCreate':
            return out
        model, kind, nested = field['type'], 'nested:' + op, True
        i += 2
    if leaf in ('opaque', 'spread'):
        out.append(_write(base, models, model, '?', kind, unclear=True, nested=nested, reason=opaque))
    elif leaf == 'delete' or op in ('delete', 'deleteMany'):
        out.append(_write(base, models, model, '*', kind, nested=nested))
    return out


def bind_sql(rows, models: Models):
    """SQL write statements as writes: the table names a model through @@map or its name, a column a
    field through @map or its name; unknown names stay as written, with no model. A statement in a .sql
    file is not called from anywhere: its call line is its own line, as every write row has one."""
    out = []
    for row in rows:
        base = {key: row[key] for key in ('node', 'function', 'file', 'line', 'column', 'branches') if key in row}
        base['call_line'] = row['call_line'] if 'call_line' in row else row['line']
        model = models.table_model(row.get('table'))
        values = row.get('values', {})
        for name in row['columns']:
            field = models.column_field(model, name) if model and name != '*' else None
            if name in values:                       # the literal the statement writes, only when spelled
                base_value = dict(base, value=values[name])
            else:
                base_value = base
            out.append(dict(base_value, how='sql', method=row['statement'], kind='sql:' + row['statement'], model=model,
                            field=field['name'] if field else ('*' if name == '*' else None), table=row.get('table'),
                            db_column=name, nested=False, unclear=bool(row.get('unclear')) or name == '*' and row['statement'] != 'delete',
                            reason=row.get('reason') or ('' if model or not row.get('table') else
                                                         f"table {row['table']!r} names no model in a mapped Prisma schema"),
                            schema=None, receiver=row.get('receiver', '')))
    return out


def schema_folders(schemas) -> list[dict]:
    """The Prisma schemas as the generator reads them, in path order: several Prisma files in one folder of
    which at most one has a datasource, none declaring a block (model, view, type, enum) another declares,
    are one schema split into files, named by the folder (`prisma/schema/`), with the models, enums and
    generator `outputs` of all its files and the datasource (`provider`, `url`) of the one that has it. Every
    other Prisma file is a schema of its own: schema files and provider templates side by side, each with its
    own datasource, or copies that repeat each other's models. Each model and enum keeps the `file` that
    declares it; `files` lists the schema's files."""
    folders = {}
    for schema in sorted((item for item in schemas if item.get('kind') == 'prisma'), key=lambda item: item['file']):
        folders.setdefault(posixpath.dirname(schema['file']), []).append(schema)

    def tagged(members, kind):
        return [dict(block, file=schema['file']) for schema in members for block in schema[kind]]
    out = []
    for folder, members in folders.items():
        sources = [schema for schema in members if schema['provider']]
        blocks = [block['name'] for schema in members for block in [*schema['models'], *schema['enums']]]
        if len(members) < 2 or len(sources) > 1 or len(blocks) != len(set(blocks)):
            out += [dict(schema, files=(schema['file'],), models=tagged([schema], 'models'), enums=tagged([schema], 'enums'))
                    for schema in members]
            continue
        out.append(dict(kind='prisma', file=folder + '/' if folder else './', files=tuple(schema['file'] for schema in members),
                        provider=sources[0]['provider'] if sources else '', url=sources[0]['url'] if sources else '',
                        models=tagged(members, 'models'), enums=tagged(members, 'enums'),
                        outputs=[output for schema in members for output in schema['outputs']],
                        errors=[error for schema in members for error in schema['errors']]))
    return sorted(out, key=lambda schema: schema['file'])


def is_column(field, model_names) -> bool:
    """A scalar, enum or Unsupported(...) field; a relation to an unmapped model (`T[]`, `@relation`) is not."""
    if field['type'] in SCALARS or field['type'].startswith('Unsupported('):
        return True
    return field['type'] not in model_names and field.get('relation') is None and not field['list']


def prisma_tables(schema, model_names) -> dict:
    """{table: {name, model, file, line, columns}} of one Prisma schema (`schema_folders`), each table in the
    file that declares its model; relation fields have no column."""
    out = {}
    for model in schema['models']:
        if model['kind'] != 'model':
            continue
        columns = {f['column'].casefold(): f['column'] for f in model['fields'] if is_column(f, model_names)}
        out[model['table'].casefold()] = dict(name=model['table'], model=model['name'], file=model['file'],
                                              line=model['line'], columns=columns)
    return out


def _review_model(schema, table):
    models = [model for model in schema['models'] if model['kind'] == 'model' and model['table'].casefold() == table]
    if len(models) == 1 and models[0].get('review_database') is not None:
        return models[0]
    return None


def _review_table_facts(model):
    return model['file'], model['name'], model['table'], tuple(sorted(model['review_database'].items()))


def _review_field_facts(field):
    return field['name'], field['column'], field['type'], field['optional'], field['list']


def _review_model_fields(model, names, *, columns=False):
    matches = []
    for name in names:
        fields = [field for field in model['fields'] if not field['relation']
                  and (field['column'].casefold() if columns else field['name']) == name]
        if len(fields) != 1:
            return None
        matches.append(fields[0])
    return matches


def _review_sql_columns(table, columns, inputs):
    from .sql import named

    key = table['name'].casefold()
    namespaces = {row['schema'] for schema in inputs.values() for row in [*schema['tables'], *schema['changes']]
                  if key in (row.get('name', row.get('table', '')).casefold(), row.get('rename', '').casefold())}
    if len(namespaces) != 1:
        return None
    sites, fields, declarations = [], [], {}
    for column in columns:
        if column not in table['columns']:
            continue
        origin = table['declared'].get(column)
        if origin is None:
            return None
        file = origin['file']
        if file not in declarations:
            declarations[file] = named(inputs[file])
        spelling, known = declarations[file].get(key, ('', {}))
        if column not in known:
            return None
        sites.append(f'{file}:{spelling}.{known[column]}')
        fields.append((file, table['columns'][column], origin['type']))
    return sites, (table['name'], next(iter(namespaces)), tuple(fields))


def _review_gap_side(schema, table, columns, sql_inputs):
    if table is None:
        return (), None
    if sql_inputs is not None:
        return _review_sql_columns(table, columns, sql_inputs)
    model = _review_model(schema, table['name'].casefold())
    if model is None:
        return None
    fields = _review_model_fields(model, [name for name in columns if name in table['columns']], columns=True)
    if fields is None:
        return None
    sites = [f"{model['file']}:{model['name']}.{field['name']}" for field in fields]
    return sites, (_review_table_facts(model), tuple(map(_review_field_facts, fields)))


def _review_gap(row, left, right, left_schema, right_schema, sql_inputs):
    if right_schema.get('partial'):
        return None
    columns = sorted(left['columns']) if right is None else sorted({name.casefold() for name in row['missing'] + row['extra']})
    reference = _review_gap_side(left_schema, left, columns, None)
    description = _review_gap_side(right_schema, right, columns, sql_inputs)
    if reference is None or description is None:
        return None
    return dict(sites=(*reference[0], *description[0]), files=(*left_schema['files'], *right_schema['files']),
                facts=(row['kind'], row['schema'], row['description'], row['table'], tuple(columns),
                       tuple(row['missing']), tuple(row['extra']), reference[1], description[1]))


def gaps(schemas, in_use=frozenset(), package=None, *, include_review=False) -> list[dict]:
    """Missing columns (and, for a near-complete description, missing tables) between descriptions. Each
    description is compared once, with the Prisma schema it describes (`reference`): a SQL description and a
    schema not `in_use` (a provider template) with one in use when one shares at least half as many of their
    tables as the schema sharing the most (a schema of another database may share a table name), two schemas in
    use with each other. A schema whose tables and columns all occur in a schema of another `package` (a
    client that reads part of the database) is a projection: what it leaves out is no gap. A SQL description
    with a CREATE TABLE whose table is not spelled (`partial`) lacks no table, only columns of the tables it
    shows; a table it copies (`AS SELECT`, columns None) lacks no column. The Prisma schemas are those of
    `schema_folders` (a schema folder is one, named by the folder, in use when one of its files is)."""
    from .sql import describe
    described, in_use, package, by_name = _prisma_schemas(schemas, in_use, package)
    sql = {item['description']: item for item in describe(schemas)}
    sql_by_file = {item['file']: item for item in schemas if item['kind'] == 'sql'} if include_review else {}
    out = []

    def record(row, left, right):
        if include_review:
            description = row['description']
            opposite = sql.get(description)
            inputs = {file: sql_by_file[file] for file in opposite['files']} if opposite is not None else None
            row['review'] = _review_gap(row, left, right, by_name[row['schema']],
                                        opposite if opposite is not None else by_name[description], inputs)
        out.append(row)

    def compare(left_id, left, right_id, right, kind, partial=False):
        common = set(left) & set(right)
        for key in sorted(common):
            a, b = left[key], right[key]
            if b['columns'] is None:
                continue                        # CREATE TABLE ... AS SELECT: the columns are not spelled
            missing = sorted(name for cf, name in a["columns"].items() if cf not in b["columns"])
            extra = sorted(name for cf, name in b['columns'].items() if cf not in a['columns'])
            if missing or extra:
                record(dict(kind=kind, table=a['name'], model=a.get('model'), schema=left_id, description=right_id,
                            file=b['file'], line=b['line'], missing=missing, extra=extra), a, b)
        if 2 * len(common) >= len(left) and common and not partial:
            for key in sorted(set(left) - set(right)):
                record(dict(kind=kind + '-table', table=left[key]['name'], model=left[key].get('model'), schema=left_id,
                            description=right_id, file=None, line=None, missing=['<table>'], extra=[]), left[key], None)

    for ident, row in sql.items():
        tables = row['tables']
        chosen = _reference(ident, tables, described, in_use)
        if chosen:
            compare(chosen[0], chosen[1], ident, tables, 'sql', row['partial'])
    for left, right in _schema_pairs(described, in_use, package):
        compare(*left, *right, 'prisma')
    return out


def _prisma_schemas(schemas, in_use, package):
    """(described, in use, package, by name) of the Prisma schemas among `schemas` (`schema_folders`):
    [(name, prisma_tables)] in path order, the names of those with a file `in_use`, the package of a name (that
    of its first file) and {name: schema}."""
    folders = schema_folders(schemas)
    names = {model['name'] for schema in folders for model in schema['models']}
    by_name = {schema['file']: schema for schema in folders}
    used = frozenset(schema['file'] for schema in folders if set(schema['files']) & set(in_use))
    package = package or (lambda file: '')
    return ([(schema['file'], prisma_tables(schema, names)) for schema in folders], used,
            lambda name: package(by_name[name]['files'][0]), by_name)


def _near(ident, file):
    mine, theirs = ident.rstrip('/').split('/')[:-1], file.split('/')[:-1]
    return next((i for i, (a, b) in enumerate(zip(mine, theirs)) if a != b), min(len(mine), len(theirs)))


def _reference(ident, tables, candidates, in_use):
    """The schema a description is a copy of: of the schemas sharing its tables, one in use when one shares
    at least half as many as the schema sharing the most (one table name in common is another database); then
    the most shared tables, the most columns in them (a projection names fewer), the nearest folder and the
    name."""
    shared = [(file, model_tables) for file, model_tables in candidates if file != ident and set(tables) & set(model_tables)]
    most = max((len(set(tables) & set(model_tables)) for _, model_tables in shared), default=0)
    shared = [item for item in shared if item[0] in in_use and 2 * len(set(tables) & set(item[1])) >= most] or shared
    def rank(item):
        common = set(tables) & set(item[1])
        return len(common), sum(len(item[1][key]['columns']) for key in common), _near(ident, item[0])
    return max(shared, key=rank, default=None)


def _schema_pairs(described, in_use, package):
    """[(reference, description)] of Prisma schemas `(file, prisma_tables)`: each compared once with its
    `_reference` (a schema in use only with another in use), read against the schema in use, else the larger;
    a projection in another package (its tables and columns all in the reference) is left out."""
    def weight(item):
        return item[0] in in_use, len(item[1]), sum(len(table['columns']) for table in item[1].values())

    def within(small, large):
        return all(key in large and set(table['columns']) <= set(large[key]['columns']) for key, table in small.items())

    pairs, out = {}, []
    for file, tables in described:
        others = [item for item in described if item[0] in in_use] if file in in_use else described
        chosen = _reference(file, tables, others, in_use)
        if chosen:
            pairs.setdefault(frozenset((file, chosen[0])), sorted([chosen, (file, tables)], key=lambda item: item[0]))
    for left, right in (pairs[key] for key in sorted(pairs, key=sorted)):
        left, right = (right, left) if weight(right) > weight(left) else (left, right)
        if package(left[0]) != package(right[0]) and within(right[1], left[1]):
            continue
        out.append((left, right))
    return out


def key_required(field, model) -> bool:
    """Whether a relation's foreign key can never be null: the relation field or one of its key fields
    (`@relation(fields: [...])`) is required. Prisma's default delete rule follows it: Restrict when
    required, SetNull only when every key field is optional (`unitId String` under `unit Unit?` restricts;
    `prisma migrate diff` writes ON DELETE RESTRICT). A key field the model does not declare (Prisma
    refuses that schema) counts as required."""
    fields = {item['name']: item for item in model['fields']}
    return not field['optional'] or not all(name in fields and fields[name]['optional'] for name in field['relation']['fields'])


def _foreign_keys(schema):
    """[(table, key columns, parent table, Model.field, delete rule, is default)] of a Prisma schema's relations
    (`schema_folders`: a schema folder's files together) that hold a foreign key (`@relation(fields: [...])`
    on a `model`), in schema order: the tables and the key columns as mapped (`@@map`, `@map`; case folded,
    columns sorted), the way the database names the key, so a model or relation renamed under the same mapping
    is the same key. The rule is the relation's `onDelete`, else Prisma's default (`key_required`); NoAction
    and Restrict both refuse the delete and read as one. A key field or a related model the schema does not
    declare (Prisma refuses that schema) reads as its own column or table."""
    tables = {model['name']: model['table'] for model in schema['models']}
    out = []
    for model in schema['models']:
        if model['kind'] != 'model':
            continue
        fields = {field['name']: field for field in model['fields']}
        for field in model['fields']:
            if field.get('relation') and field['relation'].get('fields'):
                written = field.get('on_delete')
                rule = written or ('Restrict' if key_required(field, model) else 'SetNull')
                columns = tuple(sorted((fields[name]['column'] if name in fields else name).casefold()
                                       for name in field['relation']['fields']))
                parent = tables[field['type']] if field['type'] in tables else field['type']
                out.append((model['table'].casefold(), columns, parent.casefold(), f"{model['name']}.{field['name']}",
                            'NoAction/Restrict' if rule in ('NoAction', 'Restrict') else rule, not written))
    return out


def _matched(mine, theirs):
    """[(foreign key, foreign key)] of two schemas' `_foreign_keys`, None where one schema has none: the same
    table, key columns and parent table first (in schema order); then one from the same table to the same
    parent table over some of the same columns, whose key columns differ between the two."""
    rest, pairs, left = list(theirs), [], []
    for key in mine:
        same = next((other for other in rest if other[:3] == key[:3]), None)
        if same is None:
            left.append(key)
        else:
            rest.remove(same)
            pairs.append((key, same))
    for key in left:
        near = next((other for other in rest if other[0] == key[0] and other[2] == key[2] and set(other[1]) & set(key[1])), None)
        if near is not None:
            rest.remove(near)
        pairs.append((key, near))
    return pairs + [(None, other) for other in rest]


def _review_relation(schema, key, counterpart):
    table, columns, parent_table, *_ = key or counterpart
    model, parent = _review_model(schema, table), _review_model(schema, parent_table)
    if model is None or parent is None:
        return None
    place = f"{model['file']}:{model['name']}."
    binding = (schema['file'], schema['provider'], _review_table_facts(model), _review_table_facts(parent))
    if key is None:
        fields = _review_model_fields(model, columns, columns=True)
        if fields is None:
            return None
        return tuple(place + field['name'] for field in fields), (*binding, None, tuple(map(_review_field_facts, fields)))

    field = key[3].rpartition('.')[2]
    declarations = [row for row in model['fields'] if row['name'] == field and row['type'] == parent['name'] and row['relation']]
    if len(declarations) != 1:
        return None
    relation = declarations[0]
    fields, references = relation['relation']['fields'], relation['relation']['references']
    if not fields or not len(fields) == len(set(fields)) == len(references) == len(set(references)):
        return None
    local, remote = _review_model_fields(model, fields), _review_model_fields(parent, references)
    if local is None or remote is None:
        return None
    edges = tuple((_review_field_facts(left), _review_field_facts(right)) for left, right in zip(local, remote))
    facts = (field, relation['relation']['name'], relation['optional'], relation['on_delete'], key[4], key[5], edges)
    return (place + field,), (*binding, facts)


def delete_rules(schemas, in_use=frozenset(), package=None, *, include_details=False, include_review=False) -> list[dict]:
    """Relations whose delete rule differs between two Prisma schemas of one database (the pairs `gaps`
    compares): {schema, description, relations: [(Model.field, rule in schema, rule in description, key)]}
    by name. Relations are matched by their foreign key (`_matched`; `key` is `table(columns)->parent`, the
    schema's when both have one) and named as the schema names them, as the description does when only it
    has the key. A side whose table has the key's columns and whose parent table exists, but that has no
    relation from that table to that parent over them, has no foreign key (rule None): deleting the parent
    there leaves the rows pointing nowhere. A table, column or parent table one side lacks is the column
    check's (`gaps`): no foreign key could be there. A schema folder is one schema (`schema_folders`), named
    by the folder. A missing foreign key is reported only between two databases: a second client schema with
    the same provider and datasource url (`url`: its datasource's, else the one its `prisma.config.*` gives,
    which `schemas` carry) reads the database the other one made, and its leaving the relation out is no
    missing key; so does a copy with the same provider and url that is no second client (a provider template
    a sync script copies onto `schema.prisma`), and a foreign key it lacks is not reported."""
    described, in_use, package, by_name = _prisma_schemas(schemas, in_use, package)
    tables = dict(described)

    def one_database(a, b):
        (provider, url), (other, other_url) = ((by_name[name]['provider'], by_name[name]['url']) for name in (a, b))
        return bool(provider) and provider == other and bool(url) and url == other_url

    def holds(tables, key):
        table, columns, parent = key[:3]
        return table in tables and parent in tables and all(column in tables[table]['columns'] for column in columns)

    def key_text(key):
        table, columns, parent = key[:3]
        return f'{table}({",".join(columns)})->{parent}'

    def side(path, key):
        return dict(provider=by_name[path]['provider'], key=key_text(key) if key else None,
                    default=key[5] if key else False)

    out = []
    for (left, _), (right, _) in _schema_pairs(described, in_use, package):
        differ, proofs, same = [], [], one_database(left, right)
        for mine, theirs in _matched(_foreign_keys(by_name[left]), _foreign_keys(by_name[right])):
            if mine is None and (same or not holds(tables[left], theirs)) or theirs is None and (same or not holds(tables[right], mine)):
                continue
            rule, other = mine[4] if mine else None, theirs[4] if theirs else None
            if rule != other:
                key = mine or theirs
                differ.append(((key[3], rule, other, key_text(key)), (side(left, mine), side(right, theirs))))
                if include_review:
                    proofs.append((_review_relation(by_name[left], mine, theirs), _review_relation(by_name[right], theirs, mine)))
        if differ:
            differ.sort(key=lambda item: (item[0][0], item[0][3]))
            finding = dict(schema=left, description=right, relations=[row for row, _ in differ])
            if include_details:
                finding['relation_details'] = [facts for _, facts in differ]
            if include_review and all(a is not None and b is not None for a, b in proofs):
                sites = tuple(site for pair in proofs for side_sites, _ in pair for site in side_sites)
                facts = tuple(sorted((tuple(sorted((a[1], b[1]))) for a, b in proofs), key=repr))
                finding['review'] = dict(sites=sites, files=(*by_name[left]['files'], *by_name[right]['files']), facts=(same, facts))
            out.append(finding)
    return out
