"""P10 offline audit only. Use Python -I -B. No application imports, suite or git."""
from __future__ import annotations
import ast
from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'FlowGuard'))
from flowguard import structure
from flowguard.intent.model_views import _Source, SCOPES, ZOD_BOUNDS, ZOD_SIGNS
from flowguard.map.common import content_digest, is_test_file, read_source
from flowguard.map.inventory import syntax_tree
from flowguard.structure.readers import ecma, prisma
from flowguard.structure.readers.common import parse, position, walk
from flowguard.structure.readers.registry import ECMA, language_for

FAMILIES = ('dataclass', 'pydantic', 'prisma', 'zod')
UNKNOWN = 'uncertain'
YES = 'candidate'
NO = 'excluded'
LIMIT, SIZE, MIN_TRUE = 100, 30, 15


def one(items):
    return next(iter(items)) if len(items) == 1 else None


class Inventory:
    """All path and field identities are transient and private to the operator."""
    def __init__(self, side):
        self.side = side
        self.files = Counter()
        self.declarations = defaultdict(list)
        self.keys = defaultdict(set)
        self.counts = Counter()
        self.reads = {}
        self.unbound = {}

    def declare(self, family, owner, name, status):
        self.declarations[family, owner, name].append(status)
        self.keys[name].add(family)
        self.counts[family, 'declarations'] += 1
        if status == YES:
            self.counts[family, 'required'] += 1

    def add(self, path, span, key, owner=None, family=None):
        site = (self.side, path, *span)
        kinds = set(FAMILIES[:2] if path.endswith('.py') else FAMILIES[2:])
        linked = [(kind, states) for kind in kinds if (not family or family == kind)
                  and (states := self.declarations.get((kind, owner, key)))]
        if len(linked) == 1:
            family, states = linked[0]
            status = one(states) or UNKNOWN
        else:
            if family is None:
                self.unbound[site] = key, kinds
                family = 'unlinked'
            status = UNKNOWN
        row = family, status
        if self.reads.setdefault(site, row) != row:
            raise ValueError('conflicting site')

    def finish(self):
        # A later file may declare a same-spelled field. Never infer an owner from it.
        for site, (key, kinds) in self.unbound.items():
            matches = self.keys.get(key, set()) & kinds
            self.reads[site] = one(matches) or ('mixed' if matches else 'unlinked'), UNKNOWN
        self.unbound.clear()

    def summary(self):
        counts = self.counts.copy()
        counts.update(self.reads.values())
        columns = ('declarations', 'required', YES, NO, UNKNOWN)
        return dict(files=dict(self.files), sites=len(self.reads),
                    families={f: {k: counts[f, k] for k in columns}
                              for f in (*FAMILIES, 'mixed', 'unlinked')})


def ordered(inventories):
    sites = sorted(site for inv in inventories for site, (_, status) in inv.reads.items() if status == YES)
    def rank(index):
        raw = json.dumps(['P10-v1', *sites[index-1]], ensure_ascii=False, separators=(',', ':')).encode()
        return sha256(raw).digest(), index
    return sites, sorted(range(1, len(sites)+1), key=rank)[:SIZE]


def aggregate(inventories):
    sites, sample = ordered(inventories)
    return dict(projects={inv.side: inv.summary() for inv in inventories},
                candidates=len(sites), over_limit=len(sites) > LIMIT,
                insufficient_sample=len(sites) < SIZE, sample=sample,
                incomplete_parse=any(inv.files['parse_problem'] for inv in inventories),
                manual_required=MIN_TRUE, manual_complete=False, all_name_links_verified=False)


def py_span(node, lines):
    def column(line, byte):
        return len(lines[line-1].encode()[:byte].decode())+1
    return node.lineno, column(node.lineno, node.col_offset), node.end_lineno, column(node.end_lineno, node.end_col_offset)


def py_classes(inv, tree, records):
    declared = defaultdict(list)
    for row in records.get('field_types', ()):
        if row.get('declared'):
            declared[row['line'], row['field'].rpartition('.')[2]].append(row)
    resolved = {(r['line'], r['text']): r['resolved'] for r in records.get('symbol_reads', ())}
    def origin(node):
        return resolved.get((node.lineno, ast.unparse(node)))
    for cls in (c for c in tree.body if isinstance(c, ast.ClassDef)):
        data = next((d for d in cls.decorator_list
                     if origin(d.func if isinstance(d, ast.Call) else d) == 'dataclasses.dataclass'), None)
        pyd = any(origin(base) == 'pydantic.BaseModel' for base in cls.bases)
        if not data and not pyd:
            continue
        family = 'dataclass' if data else 'pydantic'
        simple = not cls.keywords and (not cls.bases and len(cls.decorator_list) == 1 if data
                                      else not cls.decorator_list and len(cls.bases) == 1)
        if isinstance(data, ast.Call):
            simple &= not data.args and all(k.arg and (k.arg != 'init' or ast.unparse(k.value) == 'True') for k in data.keywords)
        simple &= not any(isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                          and m.name == '__init__' for m in cls.body)
        for field in cls.body:
            if not isinstance(field, ast.AnnAssign) or not isinstance(field.target, ast.Name):
                continue
            name, default = field.target.id, field.value
            row = one(declared[field.lineno, name])
            if row is None:
                continue
            status = UNKNOWN
            hint = ast.unparse(field.annotation)
            if row.get('optional') or re.search(r'\b(ClassVar|InitVar|KW_ONLY)\b', hint):
                status = NO
            elif simple and not name.startswith('_') and re.fullmatch(
                    r'(?:str|bytes|int|bool|float|list|dict|set|tuple|list\[.+\]|dict\[.+\]|set\[.+\]|tuple\[.+\])', hint):
                if default is None or (pyd and isinstance(default, ast.Constant) and default.value is Ellipsis):
                    status = YES
                elif isinstance(default, ast.Call) and origin(default.func) in {'dataclasses.field', 'pydantic.Field'}:
                    keys = {kw.arg for kw in default.keywords}
                    if keys & {'default', 'default_factory'}:
                        status = NO
                    elif 'init' in keys and any(k.arg == 'init' and ast.unparse(k.value) != 'True' for k in default.keywords):
                        status = NO
                    elif None not in keys and (not default.args or (pyd and len(default.args) == 1
                                               and ast.unparse(default.args[0]) == '...')):
                        status = YES
                    elif pyd and default.args:
                        status = NO
                else:
                    status = NO
            inv.declare(family, row['node'], name, status)


def py_key(node):
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
        return 'attribute', node.attr
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        key, method = node.slice, 'index'
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr' and len(node.args) >= 2:
        key, method = node.args[1], 'getattr'
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get' and node.args:
        key, method = node.args[0], 'get'
    else:
        return None
    return method, key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


def py_sites(inv, path, tree, text, matches):
    # A map row has no column. Count *all* reads on a line before trusting that association.
    all_reads = Counter()
    boolean = {part for node in ast.walk(tree) if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or)
               for part in node.values[:-1]}
    found = []
    for node in ast.walk(tree):
        if not (pair := py_key(node)):
            continue
        method, name = pair
        key = (path, node.lineno, method, name)
        all_reads[key] += 1
        explicit = (method, len(getattr(node, 'args', ()))) in {('getattr', 3), ('get', 2)}
        if explicit or node in boolean:
            found.append((node, key))
    lines = text.split('\n')
    for node, key in found:
        rows = matches.get(key, ())
        owner = one(set(rows)) if len(rows) == all_reads[key] else None
        if isinstance(node, ast.Call) and (node.keywords or any(isinstance(a, ast.Starred) for a in node.args)):
            owner = None
        inv.add(path, py_span(node, lines), key[-1], owner)


def prisma_classes(inv, graph, live):
    used = graph.prisma_schemas_in_use() - graph.prisma_schemas_guessed()
    for schema in prisma.schema_folders([s for s in graph.schemas() if s['kind'] == 'prisma' and s['file'] in live]):
        if not set(schema['files']) <= used:
            continue
        enums = {m['name'] for m in schema['enums']}
        names = {m['name'] for m in schema['models']}
        lines = {f: read_source(graph.root / f).splitlines() for f in schema['files']}
        for model in schema['models']:
            if model['kind'] != 'model':
                continue
            ignored = any(line.strip().startswith('@@ignore') for line in
                          lines[model['file']][model['line']-1:model['end']])
            for col in model['fields']:
                status = YES
                if col['optional'] or col['list'] or col.get('relation') or not prisma.is_column(col, names):
                    status = NO
                elif ignored or '@ignore' in col['attributes'] or col['type'] not in prisma.SCALARS | enums:
                    status = UNKNOWN
                inv.declare('prisma', (schema['file'], model['name']), col['name'], status)


def member(node, name):
    return node.child_by_field_name(name) if node else None


def span(row):
    return tuple(row[k] for k in ('line', 'column', 'end_line', 'end_column'))


def unparen(node):
    while node and node.type == 'parenthesized_expression':
        node = one([n for n in node.named_children if n.type not in ecma.COMMENTS])
    return node


def zod_field(r, node):
    while node and node.type == 'call_expression':
        fn = member(node, 'function')
        prop = r.text(member(fn, 'property'))
        if prop in {'optional', 'nullable', 'nullish', 'default', 'catch', 'prefault'}:
            return NO
        if r.zod_call(node) in {'string', 'number', 'boolean', 'bigint', 'date', 'int', 'enum'}:
            return YES
        if prop not in {*ZOD_BOUNDS, *ZOD_SIGNS, 'int', 'finite', 'length', 'trim', 'email', 'uuid'}:
            return UNKNOWN
        node = member(fn, 'object')
    return UNKNOWN


def js_sites(inv, path, data, records, graph, signatures):
    source, tree = parse(data, language_for(path))
    r = _Source(source, tree)
    models = graph.prisma_fields_in_use()
    deps = defaultdict(list)
    for d in records.get('dependencies', ()):
        if d.get('kind') == 'import' and d.get('alias') and not d.get('scope'):
            deps[d['alias']].append(d)
    calls = {span(row) for row in records.get('syntax_calls', ())}
    reads = {span(row): row for row in records.get('symbol_reads', ())}
    def where(node):
        return span(position(node, source))

    def hides_import(node, name):
        while node:
            if node.type in SCOPES and (node.id, name) in r.constants:
                return True
            if node.type in ecma.FUNCTIONS and name in r.parameters(node):
                return True
            node = node.parent
        return False

    z = one(deps['z'])
    zod = z and z['module'] == 'zod' and z['name'] in {'z', '*', 'default'}
    shapes = {}
    blocked = set()
    expressions = []
    for n in walk(tree.root_node):
        if n.type == 'binary_expression' or n.type == 'augmented_assignment_expression':
            if ecma.operator(n) in {'??', '||', '??=', '||='}:
                left = unparen(member(n, 'left'))
                if left and left.type in {'member_expression', 'subscript_expression'}:
                    expressions.append(left)
        if n.type in {'assignment_expression', 'augmented_assignment_expression', 'update_expression'}:
            name = member(n, 'left') or member(n, 'argument')
            if name and name.type not in {'member_expression', 'subscript_expression'}:
                blocked.update(r.names(name))
        if n.type in {'type_parameter', 'type_alias_declaration', 'class_declaration', 'interface_declaration',
                      'function_declaration', 'function_expression'}:
            blocked.add(r.text(member(n, 'name')))
        if n.type == 'variable_declarator' and n.parent.type == 'variable_declaration':
            blocked.update(r.names(member(n, 'name')))
        if not zod or n.type != 'variable_declarator' or n.parent.children[0].type != 'const':
            continue
        obj, name = member(n, 'value'), member(n, 'name')
        if not name or name.type != 'identifier' or r.zod_call(obj) not in {'object', 'strictObject', 'looseObject'}:
            continue
        shape = r.argument(obj, 0)
        if not shape or shape.type != 'object' or where(obj) not in calls or hides_import(n, 'z'):
            continue
        children = [p for p in shape.named_children if p.type not in ecma.COMMENTS]
        if any(p.type != 'pair' or r.key_name(member(p, 'key')) is None for p in children):
            continue
        owner = (path, where(obj))
        shapes[obj.id] = owner
        for part in children:
            inv.declare('zod', owner, r.key_name(member(part, 'key')), zod_field(r, member(part, 'value')))

    def type_or_const(node, name, row):
        ancestor = node
        while ancestor:
            if ancestor.type in SCOPES and (ancestor.id, name) in r.constants:
                value = r.constants[ancestor.id, name]
                if value and value.parent.type == 'variable_declarator' and value.parent.parent.children[0].type == 'const':
                    return member(value.parent, 'type'), value
                break
            if ancestor.type in ecma.FUNCTIONS and name in r.parameters(ancestor):
                params = member(ancestor, 'parameters')
                if params is None:
                    break
                for arg in params.named_children:
                    if arg.type == 'required_parameter' and r.text(member(arg, 'pattern')) == name and (
                            r.text(arg) in signatures.get(row['node'], '')):
                        return member(arg, 'type'), None
                break
            ancestor = ancestor.parent
        return None, None

    def resolve(node, row):
        receiver = unparen(member(node, 'object'))
        name = r.text(receiver)
        if not receiver or receiver.type != 'identifier' or name in blocked:
            return None, None
        annotation, value = type_or_const(node, name, row)
        hint = r.text(annotation).removeprefix(':').strip()
        schema = None
        if zod and (match := re.fullmatch(r'z\.(?:infer|output)\s*<\s*typeof\s+([\w$]+)\s*>', hint)):
            schema = match.group(1)
        elif not hint and value and value.type == 'call_expression' and where(value) in calls:
            fn = member(value, 'function')
            if r.text(member(fn, 'property')) == 'parse':
                schema = r.text(member(fn, 'object'))
        if schema:
            obj = r.constant(value or node, schema)
            valid = obj and schema not in blocked and 'z' not in blocked and (
                not annotation or not hides_import(annotation, 'z'))
            if valid and obj.id in shapes:
                return shapes[obj.id], 'zod'
            return None, 'zod' if annotation else None
        head, dot, tail = hint.partition('.')
        dep = one(deps.get(head, ()))
        if not dep or head in blocked or (client := graph._client_schema(path, dep['module'])) is None:
            return None, None
        model = tail if dot and dep['name'] in {'*', 'Prisma'} else dep['name'] if not dot else None
        options = [(origin, model) for origin, pkg, _, own in models.get(model, ())
                   if (origin == client if client else not own and pkg == graph.package(path))]
        return one(options), 'prisma'

    for node in expressions:
        loc = where(node)
        row = reads.get(loc)
        if not row or not row.get('field'):
            inv.add(path, loc, None)
            continue
        owner, family = resolve(node, row)
        inv.add(path, loc, row['field'], owner, family)


def collect(side, graph):
    inv = Inventory(side)
    live = {}
    for path, digest, error in graph.con.execute('SELECT path, sha, parse_error FROM file ORDER BY path'):
        language = language_for(path)
        if language not in {*ECMA, 'python', 'prisma'}:
            continue
        if is_test_file(path) or graph.archived(path):
            inv.files['test_or_archive'] += 1
        elif error:
            inv.files['parse_problem'] += 1
        else:
            live[path] = digest
            inv.files[language] += 1

    def checked(path):
        full = graph.root / path
        data = full.read_bytes()
        if content_digest(full, data=data) != live[path]:
            raise ValueError('changed input')
        return data

    prisma_classes(inv, graph, live)
    matches = defaultdict(list)
    for row in graph.field_reads():
        matches[row['file'], row['line'], row['method'], row['field']].append(row['owner']+':'+row['model'])
    signatures = {row['id']: row['sig'] for row in graph.nodes() if row.get('language') in ECMA}
    records = graph._kinds('symbol_reads', 'field_types', 'syntax_calls', 'dependencies')
    py = []
    for path, _, facts in records:
        if path in live and language_for(path) == 'python':
            src = read_source(graph.root / path, data=checked(path))
            tree = syntax_tree(src)
            py_classes(inv, tree, facts)
            py.append((path, tree, src))
    for path, tree, src in py:
        py_sites(inv, path, tree, src, matches)
    for path, _, facts in records:
        if path in live and language_for(path) in ECMA:
            js_sites(inv, path, checked(path), facts, graph, signatures)
    inv.finish()
    return inv


def validate(root):
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root or HERE.is_relative_to(root):
        raise ValueError('snapshot')
    def refuse(e):
        raise e
    for base, dirs, files in os.walk(root, onerror=refuse):
        for name in (*dirs, *files):
            path = Path(base) / name
            if name == '.git' or path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError('snapshot')


def measure_pair(first, second):
    os.environ['PATH'] = ''  # Git-free exported trees only
    os.environ['SQLITE_TMPDIR'] = str(HERE)
    if first.is_relative_to(second) or second.is_relative_to(first):
        raise ValueError('distinct projects')
    for root in (first, second):
        validate(root)
    inventories = []
    for side, root in zip(('A', 'B'), (first, second)):
        with TemporaryDirectory(dir=HERE) as scratch:
            graph = structure.build(root, Path(scratch) / 'map.sqlite', workers=1)
            try:
                inventories.append(collect(side, graph))
            finally:
                graph.close()
                syntax_tree.cache_clear()
    return inventories


def main(args):
    if len(args) != 3 or args[0] != '--frozen-pair' or not sys.flags.isolated or not sys.dont_write_bytecode:
        print('{"error":"require_isolated_frozen_pair"}')
        return 2
    try:
        with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
            summary = aggregate(measure_pair(Path(args[1]), Path(args[2])))
    except Exception:
        print('{"error":"snapshot_or_map_unavailable"}')
        return 2
    print(json.dumps(summary, sort_keys=True))
    return 2 if summary['incomplete_parse'] else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
