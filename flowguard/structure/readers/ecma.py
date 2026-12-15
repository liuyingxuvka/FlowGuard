"""JS/TS syntax facts. Lexical declarations are facts; runtime dispatch stays unknown."""
from __future__ import annotations
import ast
import json
import math
import re
import sys
from .common import blank, parse, text, position, fingerprint, walk
from ..analysis import kinds_shape

SHAPE_K = 64                       # the same bottom-k sketch as the Python map (extract.SHAPE_K)

FUNCTIONS = {'function_declaration', 'function_expression', 'generator_function_declaration',
             'generator_function', 'arrow_function', 'method_definition', 'function_signature', 'method_signature'}
CLASSES = {'class_declaration', 'abstract_class_declaration', 'interface_declaration', 'enum_declaration'}
TYPE_DECLARATIONS = ('class_declaration', 'abstract_class_declaration', 'interface_declaration', 'type_alias_declaration')
OVERLOAD_SIGNATURE = {'function_declaration': 'function_signature', 'generator_function_declaration': 'function_signature',
                      'method_definition': 'method_signature'}
OVERLOAD_CONTAINERS = {'program', 'statement_block', 'class_body', 'switch_case', 'switch_default'}


_ESCAPE = re.compile(r'\\(.)', re.DOTALL)
_SHARED_ESCAPES = frozenset("0bfnrtvxu") | {'\\', '"', "'", '\n'}


def scalar_literal(value):
    """Read the scalar syntax Python and ECMAScript share, leaving other source values unknown."""
    if value in ('true', 'false', 'null'):
        return True, {'true': True, 'false': False, 'null': None}[value]
    string = value.startswith(('"', "'"))
    if string and any(match[1] not in _SHARED_ESCAPES or
                      match[1] == '0' and value[match.end():match.end() + 1].isdigit()
                      for match in _ESCAPE.finditer(value)):
        return False, None
    try:
        parsed = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return False, None
    if string and isinstance(parsed, str) and not any(0xD800 <= ord(char) <= 0xDFFF for char in parsed):
        return True, parsed
    # ECMAScript Number can represent some integers exactly beyond 2**53 - 1.
    if type(parsed) is int and abs(parsed) <= sys.float_info.max and parsed == float(parsed):
        return True, parsed
    if type(parsed) is float and math.isfinite(parsed):
        return True, parsed
    return False, None


def literal(node, source):
    if node is None or node.type not in ('true', 'false', 'null', 'string', 'number'):
        return False, None
    return scalar_literal(text(node, source))


def negative(node):
    """Is `node` a negative number literal, `-1` (a unary minus on a number)?"""
    return node is not None and node.type == 'unary_expression' and operator(node) == '-' \
        and len(node.named_children) == 1 and node.named_children[0].type == 'number'


def signed_literal(node, source):
    """`literal`, a negative number too (`-1`, `-2_147_483_648`), as a constant's value is read: the value of a
    `const NAME = -1` and of each member of an all-literal object (`const RANGE = { MIN: -1, MAX: 1 }`, Z-9)."""
    if not negative(node):
        return literal(node, source)
    known, value = literal(node.named_children[0], source)
    return (True, -value) if known and isinstance(value, (int, float)) else (False, None)


def literal_array(node, source):
    """(True, the values) of a non-empty array of literals, also negative numbers, through `as const`,
    `satisfies` and parentheses (`[0, 5, 50] as const`); (False, None) for anything else, a spread or a hole included."""
    node = unwrap(node)
    if node is None or node.type != 'array':
        return False, None
    values, item_next = [], True
    for item in node.children[1:-1]:            # between [ and ]
        if item.type in COMMENTS:
            continue
        if item.type == ',':
            if item_next:                       # a hole: [, 1] or [1, , 2]
                return False, None
            item_next = True
            continue
        known, value = signed_literal(item, source)
        if not item_next or not known:
            return False, None
        values.append(value)
        item_next = False
    return (True, values) if values else (False, None)


def constant_like(name):
    """A name spelled as a constant (`LIMIT`, `MAX_DAYS`), as decide.named_constant reads Python names."""
    return name.strip('_').isupper()


JSX_NAMES = {'jsx_opening_element', 'jsx_closing_element', 'jsx_self_closing_element', 'nested_identifier'}


def local_names_print(data, language, line, end):
    """The fingerprint of the function with a body on lines `line` to `end` of `data` with each of its own local
    names numbered by its first use instead of spelled: two versions with the same print differ only in what they call
    their locals. A local is a `const`, `let` or `var` variable, a `for` or `catch` variable or a nested function's
    parameter, declared once in the function and used only where that declaration reaches. Its own parameters, a name
    a function or class value takes (`const total = () => ...` is named `total`), a nested function's or class's name,
    a destructured name, a TS parameter property and a JSX tag keep their spelling. None when no such function spans
    those lines or it reaches names by spelling (`eval`, `with`)."""
    import hashlib

    source, tree = parse(data, language)
    found = next((node for node in walk(tree.root_node) if node.type in FUNCTIONS and node.child_by_field_name('body')
                  and (node.start_point.row + 1, node.end_point.row + 1) == (line, end)), None)
    if found is None:
        return None
    spelled = lambda node: text(node, source)
    names = lambda node: {spelled(item) for item in walk(node) if item.type == 'identifier'} if node else set()
    kept = names(found.child_by_field_name('parameters')) | names(found.child_by_field_name('parameter'))
    declared, uses = {}, {}

    def declare(node, scope):
        if node is not None and node.type == 'identifier':
            declared.setdefault(spelled(node), []).append(scope)
        else:
            kept.update(names(node))

    def function_of(node):
        node = node.parent
        while node.type not in FUNCTIONS:
            node = node.parent
        return node

    for item in walk(found):
        if item.type == 'with_statement':
            return None
        if item.type == 'identifier':
            uses.setdefault(spelled(item), []).append(item)
            if item.parent.type in JSX_NAMES:
                kept.add(spelled(item))
        elif item.type == 'variable_declarator':
            declare(item.child_by_field_name('name'), function_of(item) if item.parent.type == 'variable_declaration'
                    else item.parent.parent)
        elif item.type == 'catch_clause':
            declare(item.child_by_field_name('parameter'), item)
        elif item.type == 'for_in_statement' and (kind := item.child_by_field_name('kind')) is not None:
            declare(item.child_by_field_name('left'), function_of(item) if kind.type == 'var' else item)
        elif item.type in CLASSES or item.type == 'class':
            kept.update(names(item.child_by_field_name('name')))
        elif item.type in FUNCTIONS and item != found:
            kept.update(names(item.child_by_field_name('name')))
            parameters = item.child_by_field_name('parameters')
            for parameter in parameters.named_children if parameters else [item.child_by_field_name('parameter')]:
                if any(child.type in ('accessibility_modifier', 'override_modifier', 'readonly')
                       for child in parameter.children):
                    kept.update(names(parameter))
                elif parameter.type in ('required_parameter', 'optional_parameter', 'assignment_pattern'):
                    declare(parameter.child_by_field_name('pattern') or parameter.child_by_field_name('left'), item)
                else:
                    declare(parameter, item)
        if item.type in FUNCTIONS or item.type == 'class':
            target = next((item.parent.child_by_field_name(key) for key in ('name', 'left', 'pattern')
                           if item.parent.child_by_field_name(key) is not None), None)
            kept.update(names(target) if target is not None and target.type == 'identifier' else ())
    if 'eval' in uses:
        return None
    local = {name for name, scopes in declared.items() if len(scopes) == 1 and name not in kept
             and all(scopes[0].start_byte <= use.start_byte and use.end_byte <= scopes[0].end_byte for use in uses[name])}
    numbers, parts, stack = {}, [], [found]
    while stack:
        item = stack.pop()
        if item.type in COMMENTS:
            continue
        if item.children:
            stack.extend(reversed(item.children))
            continue
        value = spelled(item)
        if item.type == 'identifier' and value in local:
            value = numbers.setdefault(value, f'\0{len(numbers)}')
        parts.append((item.type, value))
    return hashlib.sha256(repr(parts).encode('utf-8')).hexdigest()[:20]


COMMENTS = {'comment', 'line_comment', 'block_comment', 'html_comment'}
WRAPPERS = {'parenthesized_expression', 'as_expression', 'satisfies_expression', 'non_null_expression',
            'type_assertion', 'await_expression'}
EQUALITY = {'===', '!==', '==', '!='}
LOG_OBJECTS = {'console', 'logger', 'log', 'logging'}
# The parameter names of the object a request handler answers through (Express `res`, Fastify `reply`, Koa `ctx`;
# a Hono context counts under these names, not under its usual `c`), and the methods that send the answer.
RESPONSE_OBJECTS = {'res', 'reply', 'response', 'ctx'}
ANSWER_METHODS = {'json', 'jsonp', 'send', 'sendStatus', 'sendFile', 'download', 'end', 'redirect', 'render', 'text',
                  'html'}
PRISMA_WRITES = {'create', 'createMany', 'createManyAndReturn', 'update', 'updateMany', 'updateManyAndReturn',
                 'upsert', 'delete', 'deleteMany'}
PRISMA_ARGS = {'data', 'where', 'create', 'update', 'select', 'include', 'omit'}
NESTED = {'create', 'createMany', 'connect', 'connectOrCreate', 'disconnect', 'set', 'update', 'updateMany',
          'upsert', 'delete', 'deleteMany'}
SCALAR_OPS = {'set', 'increment', 'decrement', 'multiply', 'divide', 'push', 'unset'}
RAW_WRITES = {'$executeRaw', '$executeRawUnsafe'}
OPTION_KEYS = ('value', 'key', 'id', 'code')            # the key of a `[{ value: 'K', label: 'L' }]` option
OPTION_LABELS = ('label', 'title', 'text', 'name')      # the text it shows
PRISMA_READS = {'count', 'findFirst', 'findFirstOrThrow', 'findMany', 'findUnique', 'findUniqueOrThrow', 'aggregate',
                'groupBy'}
QUERY_ARGS = {'where', 'select', 'include', 'orderBy', 'take', 'skip', 'distinct', 'cursor', 'by', 'having', 'omit',
              'relationLoadStrategy', '_count', '_sum', '_min', '_max', '_avg'}
COLLECTION_MUTATORS = {
    'array': frozenset('push pop shift unshift splice sort reverse fill copyWithin'.split()),
    'map': frozenset('set delete clear'.split()),
    'set': frozenset('add delete clear'.split()),
}
COLLECTION_MUTATION_NAMES = frozenset().union(*COLLECTION_MUTATORS.values())
LOGIC = {'AND', 'OR', 'NOT'}
ORDER = {'<', '<=', '>', '>='}


def own_kinds(node):
    """Node kinds of one function body in depth-first order, without the bodies of nested functions or
    classes (as Python's own_nodes); operators count, comments do not."""
    out, stack = [], [node]
    while stack:
        item = stack.pop()
        out.append(item.type)
        if item is not node and item.type in FUNCTIONS | CLASSES:
            continue
        children = [child for index, child in enumerate(item.children)
                    if child.is_named and child.type not in COMMENTS or item.field_name_for_child(index) == 'operator']
        stack.extend(reversed(children))
    return out


def unwrap(node, *, await_result=True):
    while (node is not None and node.type in WRAPPERS and node.named_children
           and (await_result or node.type != 'await_expression')):
        node = node.named_children[0]
    return node


def value_of(statement):
    """The value a `return`, `throw` or expression statement carries: its first named child that is not a comment
    (`return /* to the error middleware */ next(error)` returns `next(error)`)."""
    return next((child for child in statement.named_children if child.type not in COMMENTS), None)


def operator(node):
    found = node.child_by_field_name('operator')
    return found.type if found is not None else ''


def anonymous(node):
    """Whether the map names the function or class `node` by its place (`<anonymous@line,column>`, `extract`'s
    `name_of`): it has no name of its own, and no variable declaration or export statement names it. The map counts
    such a callback's calls and writes as those of the function it is in (`owners.named`)."""
    parent = node.parent
    return node.child_by_field_name('name') is None and not (
        parent is not None and parent.type in ('variable_declarator', 'export_statement')) and object_member(node) is None


FIELD_KEYS = {'public_field_definition': 'name', 'field_definition': 'property'}


def object_member(node):
    """The holder and key of a function-valued const object property, or the key of a class field."""
    parent = node.parent
    if node.type not in ('arrow_function', 'function_expression', 'generator_function') or parent is None:
        return None
    if parent.child_by_field_name('value') != node:
        return None
    body = parent.parent
    if parent.type in FIELD_KEYS and body is not None and body.type == 'class_body':
        key = parent.child_by_field_name(FIELD_KEYS[parent.type])
        if key is None or key.type != 'property_identifier':
            return None
        enclosing = body.parent
        holder = None
        if enclosing is not None and enclosing.type == 'class':
            holder = enclosing.child_by_field_name('name')
            declarator = enclosing.parent
            while declarator is not None and declarator.type in WRAPPERS:
                declarator = declarator.parent
            if holder is None and declarator is not None and declarator.type == 'variable_declarator':
                holder = declarator.child_by_field_name('name')
            if holder is None or holder.type not in ('identifier', 'type_identifier'):
                return None
        return holder, key
    if parent.type != 'pair':
        return None
    key, body = parent.child_by_field_name('key'), parent.parent
    if key is None or key.type != 'property_identifier' or body is None or body.type != 'object':
        return None
    declarator = body.parent
    while declarator is not None and declarator.type in WRAPPERS:
        declarator = declarator.parent
    if (declarator is None or declarator.type != 'variable_declarator' or declarator.parent is None
            or declarator.parent.type != 'lexical_declaration' or not any(token.type == 'const' for token in declarator.parent.children)):
        return None
    holder = declarator.child_by_field_name('name')
    return (holder, key) if holder is not None and holder.type == 'identifier' else None


# The parts of a statement or expression that run whenever it does (`call_on_every_path`): of these kinds the parts
# named, of a kind of RUN_WHOLE every part; any other kind (an else, a case, a catch, a destructuring pattern whose
# default runs only for an undefined value, JSX, a kind the query does not know) runs its parts on some paths only.
ALWAYS_PARTS = {'if_statement': ('condition',), 'while_statement': ('condition',), 'switch_statement': ('value',),
                'for_statement': ('initializer', 'condition'), 'for_in_statement': ('right',),
                'ternary_expression': ('condition',), 'do_statement': ('body',), 'variable_declarator': ('value',),
                'labeled_statement': ('body',)}
RUN_WHOLE = {'expression_statement', 'lexical_declaration', 'variable_declaration', 'return_statement', 'statement_block',
             'parenthesized_expression', 'await_expression', 'yield_expression', 'arguments', 'call_expression',
             'new_expression', 'member_expression', 'subscript_expression', 'binary_expression', 'unary_expression',
             'update_expression', 'assignment_expression', 'augmented_assignment_expression', 'sequence_expression',
             'array', 'object', 'pair', 'spread_element', 'template_string', 'template_substitution', 'as_expression',
             'satisfies_expression', 'non_null_expression', 'type_assertion'}
SHORT_CIRCUIT = {'&&', '||', '??', '&&=', '||=', '??='}
LOOPS = {'for_statement', 'for_in_statement', 'while_statement', 'do_statement'}


def _leaves(node, source):
    """Whether `node` holds a return of the function it is in (none of a nested function or class), or a break or
    continue that ends outside it: of a loop, a switch or a label around it. After such a statement the rest of its
    block runs on some paths only."""
    scopes = FUNCTIONS | CLASSES | {'class'}
    stack = [] if node.type in scopes else [(node, 0, 0, frozenset())]
    while stack:
        item, loops, switches, labels = stack.pop()
        if item.type == 'return_statement':
            return True
        if item.type in ('break_statement', 'continue_statement'):
            label = item.child_by_field_name('label')
            if label is not None and text(label, source) not in labels or label is None and not loops \
                    and not (switches and item.type == 'break_statement'):
                return True
        if item.type in LOOPS:
            loops += 1
        elif item.type == 'switch_statement':
            switches += 1
        elif item.type == 'labeled_statement':
            labels |= {text(item.child_by_field_name('label'), source)}
        stack.extend((child, loops, switches, labels) for child in item.named_children if child.type not in scopes)
    return False


def _broken(statement, source):
    """Whether a labeled statement's body holds a break or continue of its label (of no function of its own)."""
    label, scopes = text(statement.child_by_field_name('label'), source), FUNCTIONS | CLASSES | {'class'}
    stack = [statement.child_by_field_name('body')]
    while stack:
        item = stack.pop()
        if item.type in ('break_statement', 'continue_statement') and item.child_by_field_name('label') is not None \
                and text(item.child_by_field_name('label'), source) == label:
            return True
        stack.extend(child for child in item.named_children if child.type not in scopes)
    return False


def _optional(node, source):
    """Whether a call or member access is optional (`x?.name()`, `x?.[key]`, `f?.()`), its own `?.` or its callee's."""
    callee = node.child_by_field_name('function')
    return any(child.type in ('?.', 'optional_chain') for child in node.children) \
        or callee is not None and '?.' in text(callee, source)


def call_on_every_path(source, tree, function, name, lines=None):
    """The fewest anonymous callbacks (`anonymous`) between the function whose text spans the lines `function`
    (first, last) of a parsed JS/TS file (`parse`) and a call of `name` in it (`name(...)`, `x.name(...)`; one that
    starts on a line of `lines` when given) that runs whenever the function returns, or None. Walking from the call
    to the function, each node is of a kind that runs that part whenever it runs (ALWAYS_PARTS: an if's, while's or
    switch's test, a for's start, a ternary's condition, a do-while's or a label's body, a declaration's value;
    RUN_WHOLE): not a branch of an if/else, switch, for, for-in/of, while, try/catch/finally or ternary, not the right
    side of `&&`, `||`, `??` (and their assignments), not optional (`x?.name()`), not in a parameter's or a
    destructuring default, a named function or class of its own, or a labeled statement whose body breaks to its
    label; and in each block after no statement that holds a return, or a break or continue that ends outside it
    (`do { if (s) continue; helper(tx); } while (s)`). A throw ends on an error path, not a return. A callback (its
    body) is counted, not judged: whether the function it is passed to calls it is not read."""
    first, last = function
    fewest = None
    for node in _calls(source, tree, function, name, lines):
        if _optional(node, source):
            continue
        crossed, child, item = 0, node, node.parent
        while item is not None:
            if item.type in FUNCTIONS:
                if child != item.child_by_field_name('body'):           # a parameter's default
                    break
                if not anonymous(item):         # the function itself, or a named function of its own
                    if item.start_point.row + 1 == first and item.end_point.row + 1 == last:
                        fewest = crossed if fewest is None else min(fewest, crossed)
                    break
                crossed += 1
            elif item.type in ALWAYS_PARTS:
                if child not in [item.child_by_field_name(part) for part in ALWAYS_PARTS[item.type]] \
                        or item.type == 'labeled_statement' and _broken(item, source):
                    break
            elif item.type not in RUN_WHOLE:
                break
            elif item.type in ('binary_expression', 'augmented_assignment_expression') and operator(item) in SHORT_CIRCUIT \
                    and child == item.child_by_field_name('right'):
                break
            elif item.type in ('call_expression', 'member_expression', 'subscript_expression') and _optional(item, source) \
                    and child != item.child_by_field_name('object' if item.type != 'call_expression' else 'function'):
                break
            elif item.type == 'statement_block' and any(_leaves(statement, source) for statement in item.named_children
                                                        if statement.end_byte <= child.start_byte):
                break
            child, item = item, item.parent
    return fewest


def _calls(source, tree, function, name, lines):
    """The calls of `name` (`name(...)`, `x.name(...)`, `x?.name(...)`) in the text of the lines `function` (first,
    last) of a parsed JS/TS file, each one that starts on a line of `lines` when given."""
    first, last = function
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.end_point.row + 1 < first or node.start_point.row + 1 > last:
            continue
        stack.extend(node.named_children)
        callee = node.child_by_field_name('function') if node.type == 'call_expression' else None
        if callee is None or (lines is not None and node.start_point.row + 1 not in lines):
            continue
        spelled = callee.child_by_field_name('property') if callee.type == 'member_expression' else callee
        if spelled is not None and text(spelled, source) == name:
            yield node


def calls_in(source, tree, function, name, lines=None):
    """Whether the function whose text spans the lines `function` calls `name` (`_calls`) on any path: where
    `call_on_every_path` gives None, whether the call is there at all."""
    return next(_calls(source, tree, function, name, lines), None) is not None


def named_scope(scope):
    """The enclosing named function for a stable key: anonymous callbacks and disambiguating suffixes drop out."""
    parts = [part.split('@')[0] for part in scope.split('.') if part and not part.startswith('<anonymous')]
    return '.'.join(part for part in parts if part) or '<module>'


def _inline_import_type_error(error):
    """The TypeScript grammar reads `f<typeof import('...')>()` as a comparison followed by an error."""
    if error.type != 'ERROR':
        return False
    tail = [child for child in error.children if child.type not in COMMENTS]
    if [child.type for child in tail] != ['>', 'formal_parameters'] or tail[1].has_error \
            or any(child.type not in COMMENTS for child in tail[1].named_children):
        return False
    head = error.prev_named_sibling
    if head is not None and head.type == 'variable_declarator':
        head = head.child_by_field_name('value')
    if head is None or head.type != 'binary_expression' or head.has_error or operator(head) != '<':
        return False
    callee = head.child_by_field_name('left')
    if callee is not None and callee.type == 'await_expression':
        callee = value_of(callee)
    query = head.child_by_field_name('right')
    if (callee is None or callee.type not in ('identifier', 'member_expression')
            or query is None or query.type != 'unary_expression' or operator(query) != 'typeof'):
        return False
    call = query.child_by_field_name('argument')
    if call is None or call.type != 'call_expression':
        return False
    imported, arguments = call.child_by_field_name('function'), call.child_by_field_name('arguments')
    return (imported is not None and imported.type == 'import' and arguments is not None
            and [child.type for child in arguments.named_children if child.type not in COMMENTS] == ['string'])


def _bound_names(pattern, source):
    """The names a binding pattern binds (`logger`, `{ logger, a: b = 1 }`, `[x, ...rest]`, a parameter), its
    types, default values and keys left out."""
    names, stack = set(), [pattern]
    while stack:
        item = stack.pop()
        if item is None or item.type == 'type_annotation':
            continue
        if item.type in ('identifier', 'shorthand_property_identifier_pattern'):
            names.add(text(item, source))
            continue
        skip = [item.child_by_field_name('value') if item.type in ('required_parameter', 'optional_parameter') else None,
                item.child_by_field_name('right') if item.type in ('assignment_pattern', 'object_assignment_pattern') else None,
                item.child_by_field_name('key') if item.type == 'pair_pattern' else None]
        stack.extend(child for child in item.named_children if not any(child == other for other in skip if other is not None))
    return names


def own_nodes(node):
    stack = list(node.named_children)
    while stack:
        item = stack.pop()
        yield item
        if item.type not in FUNCTIONS | CLASSES:
            stack.extend(item.named_children)


def module_binds_global_this(program, source):
    """A module helper sees module bindings, including a var inside a block, but no catch or function locals.
    Treat an escaped identifier in a binding as a possible spelling of globalThis."""
    if b'globalThis' not in source and b'\\u' not in source:
        return False
    for item in own_nodes(program):
        if item.type == 'import_specifier':
            binding = item.child_by_field_name('alias') or item.child_by_field_name('name')
        elif item.type in ('import_clause', 'namespace_import', 'import_alias', 'import_require_clause'):
            binding = next((child for child in item.named_children if child.type == 'identifier'), None)
        elif item.type == 'variable_declarator' and (item.parent.type == 'variable_declaration'
                or item.parent.parent.type in ('program', 'export_statement')):
            binding = item.child_by_field_name('name')
        elif item.type == 'for_in_statement' and text(item.child_by_field_name('kind'), source) == 'var':
            binding = item.child_by_field_name('left')
        elif item.type == 'assignment_expression' and item.children[0].type == 'using':
            binding = item.child_by_field_name('left')
        elif item.type in ('function_declaration', 'generator_function_declaration', 'class_declaration',
                           'abstract_class_declaration', 'enum_declaration', 'internal_module', 'module'):
            binding = item.child_by_field_name('name')
        else:
            continue
        if binding is None:
            continue
        names = {text(binding, source)} if binding.type == 'type_identifier' else _bound_names(binding, source)
        if any(name == 'globalThis' or '\\u' in name for name in names):
            return True
    return False


def module_statements(program):
    """Module statements after the hashbang and directive prologue, where a recorder can be installed."""
    directive = True
    for statement in program.named_children:
        if statement.type in ('hash_bang_line', 'comment'):
            continue
        if directive and statement.type == 'expression_statement' and [
                child.type for child in statement.named_children if child.type != 'comment'] == ['string']:
            continue
        directive = False
        yield statement


_RULE_COMMENT = re.compile(r'//\s*flowguard:\s*rule\b\s*(.*)')


def _linked_function(target):
    """Only unwrap a declaration and its single initializer. Never reach into an argument or a later statement."""
    if target.type == 'export_statement':
        target = target.child_by_field_name('declaration') or target.child_by_field_name('value')
    if target and target.type in ('lexical_declaration', 'variable_declaration'):
        entries = [child for child in target.named_children if child.type == 'variable_declarator']
        target = entries[0] if len(entries) == 1 else None
    if target and (target.type in FIELD_KEYS or target.type in ('variable_declarator', 'pair')):
        target = target.child_by_field_name('value')
    while target and target.type == 'parenthesized_expression':
        target = next((c for c in target.named_children if c.type not in COMMENTS), None)
    return target if target and target.type in FUNCTIONS else None


def _rule_pointers(tree, source, file, declarations, test_file):
    from flowguard.intent.anchor_syntax import _declared_name, rule_pointer
    for node in walk(tree.root_node):
        if node.type not in ('comment', 'line_comment'):
            continue
        marker = _RULE_COMMENT.fullmatch(text(node, source))
        if marker is None:
            continue
        target = node.next_named_sibling
        while target and target.type in COMMENTS:
            target = target.next_named_sibling
        symbol = test = ''
        if (target and not source[node.start_byte - node.start_point.column:node.start_byte].strip()
                and node.parent.type in ('program', 'statement_block', 'class_body', 'object')):
            function = _linked_function(target)
            if function and function.id in declarations:
                row = declarations[function.id]
                if not row['raw']['name'].startswith('<'):
                    symbol = _declared_name(file, row['qual'], row['raw'])
            elif test_file and target.type == 'expression_statement':
                test = _test_label(target, source)
        yield rule_pointer(marker[1], node.start_point.row + 1, name=symbol, test=test)


def _test_label(statement, source):
    """Display a static Vitest-style test title as a reading aid. No claim of registration or execution."""
    def enclosing():
        current = statement
        while current:
            yield current
            current = current.parent
    suites = []
    for current in enclosing():
        if current.type != 'expression_statement':
            continue
        call = current.named_child(0)
        if not call or call.type != 'call_expression':
            return ''
        callee = text(call.child_by_field_name('function'), source)
        if callee not in (('test', 'it') if not suites else ('describe', 'suite')):
            return ''
        args = call.child_by_field_name('arguments')
        values = [child for child in args.named_children if child.type not in COMMENTS] if args else []
        if len(values) < 2 or values[1].type not in FUNCTIONS:
            return ''
        fixed, value = literal(values[0], source)
        if not fixed or not isinstance(value, str) or not value or not value.isprintable():
            return ''
        suites.append(value)
    return ' > '.join(reversed(suites))


def extract(root, rel, data, module, is_test):
    from .registry import language_for
    from .context import propagate_names
    language = language_for(rel)
    out = blank(module, data, language)
    out.update(queries=[], value_sets=[], typed_fields=[], typed_writes=[], numbers=[], compared_names=[],
               const_tables=[], table_lookups=[], option_lists=[], type_names=[], module_objects=[], value_refs=[])
    source, tree = parse(data, language)
    linked = {} if b'flowguard:' in data and b'rule' in data else None
    handed_on = set(propagate_names(root))
    if tree.root_node.has_error:
        broken = tree.root_node
        while not broken.is_missing and broken.type != 'ERROR':
            broken = next(child for child in broken.children if child.has_error or child.is_missing)
        place = position(broken, source)
        at = f'{place["line"]}:{place["column"]}'
        if broken.is_missing:
            diagnostic = f'MISSING {broken.type!r} at {at}'
        else:
            found = text(broken, source)
            excerpt = found[:80] + ('...' if len(found) > 80 else '')
            diagnostic = f'ERROR at {at} ({json.dumps(excerpt, ensure_ascii=False)})'
        parser = out['parser']
        out['parse_error'] = (f'grammar contains {diagnostic}; {parser["grammar"]} {parser["grammar_version"]}; '
                              'facts are partial syntax only')
        if language in ('typescript', 'tsx') and _inline_import_type_error(broken):
            out['parse_error'] += '. Try declaring `type Module = typeof import("...")` and calling with `<Module>()`.'
    out['exports'], out['bindings'] = {}, []
    used, signatures, overloads = set(), set(), {}

    def field(node, name):
        return node.child_by_field_name(name)

    def string(node):
        valid, value = literal(node, source)
        return value if valid and isinstance(value, str) else None

    def add_dep(node, spelling, name='', alias='', kind='import', scope=''):
        row = dict(module=spelling or '', name=name, alias=alias, kind=kind, scope=scope,
                   relative=bool(spelling and spelling.startswith('.')), **position(node, source))
        if not spelling:
            row['reason'] = 'module specifier is not a literal string'
        out['dependencies'].append(row)
        return row

    def imports(node, scope):
        spelling = string(field(node, 'source'))
        if node.type == 'import_statement':
            clause = next((x for x in node.named_children if x.type == 'import_clause'), None)
            if clause is None:
                add_dep(node, spelling, scope=scope)
            else:
                for item in clause.named_children:
                    if item.type == 'identifier':
                        add_dep(item, spelling, 'default', text(item, source), scope=scope)
                    elif item.type == 'namespace_import':
                        add_dep(item, spelling, '*', text(item.named_children[-1], source), scope=scope)
                    else:
                        for spec in item.named_children:
                            if spec.type == 'import_specifier':
                                name = text(field(spec, 'name'), source)
                                add_dep(spec, spelling, name, text(field(spec, 'alias'), source) or name, scope=scope)
        elif spelling is not None:
            clause = next((x for x in node.named_children if x.type == 'export_clause'), None)
            if clause:
                for spec in clause.named_children:
                    name = text(field(spec, 'name'), source)
                    exported = text(field(spec, 'alias'), source) or name
                    add_dep(spec, spelling, name, exported, 'reexport', scope)
                    out['exports'][exported] = dict(module=spelling, name=name)
            else:
                add_dep(node, spelling, '*', '', 'reexport', scope)
        else:
            clause = next((x for x in node.named_children if x.type == 'export_clause'), None)
            if clause:
                for spec in clause.named_children:
                    name = text(field(spec, 'name'), source)
                    out['exports'][text(field(spec, 'alias'), source) or name] = name

    def local_functions(node):
        result=set();stack=list(node.named_children)
        while stack:
            child=stack.pop()
            if child.type in FUNCTIONS:
                result.add(name_of(child));continue
            if child.type in CLASSES:
                continue
            stack.extend(child.named_children)
        return result

    def bound_names(pattern):
        return _bound_names(pattern, source)

    def scoped_names(node):
        """The names a function's own body binds besides its parameters, which hide an outer or imported name of
        the same spelling there: its `const`, `let` and `var` names (destructured ones too, a `for (var x of ...)`
        variable as well) and assigned names; nested functions and classes left out. A `for (const x of ...)` or `let`
        variable and a `catch (x)` parameter hide it only in their statement (`statement_names`). Return declarations
        and bare assignments separately so an assignment to an outer name is not mistaken for a local declaration."""
        names, mutations, stack = set(), set(), list(node.named_children)
        while stack:
            child = stack.pop()
            if child.type in FUNCTIONS or child.type in CLASSES:
                continue
            if child.type == 'variable_declarator' and (name := field(child, 'name')) is not None and (field(child, 'value') is None or field(child, 'value').type not in FUNCTIONS):
                names.update(bound_names(name))
            if child.type == 'for_in_statement' and field(child, 'kind') is not None and field(child, 'kind').type == 'var':
                names.update(bound_names(field(child, 'left')))
            if child.type in ('assignment_expression','augmented_assignment_expression','update_expression'):
                target=field(child,'left') or field(child,'argument')
                if target and target.type=='identifier':
                    mutations.add(text(target,source))
            stack.extend(child.named_children)
        return names, mutations

    def statement_names(node, child):
        """The names a statement binds for its child `child` alone (Z-3): a `for (const x of xs)` or `for (let k in
        table)` variable in the loop statement, its iterated value `xs` aside, and a `catch (x)` parameter in its catch
        clause. A name used after the loop or in a `finally` is the outer one again; a `var` is the function's
        (`scoped_names`)."""
        if node.type == 'for_in_statement' and field(node, 'kind') is not None and field(node, 'kind').type != 'var' \
                and child != field(node, 'right'):
            return bound_names(field(node, 'left'))
        if node.type == 'catch_clause' and field(node, 'parameter') is not None:
            return bound_names(field(node, 'parameter'))
        return set()

    def name_of(node):
        if (member := object_member(node)) is not None:
            owner, key = member
            return (text(owner, source) + '.' if owner is not None else '') + text(key, source)
        if anonymous(node):
            return f'<anonymous@{node.start_point.row + 1},{node.start_point.column + 1}>'
        name = field(node, 'name')
        if name is not None:
            return text(name, source)
        return text(field(node.parent, 'name'), source) if node.parent.type == 'variable_declarator' else 'default'

    def overload_key(statement, declaration):
        name = field(declaration, 'name')
        if name is None or name.type == 'computed_property_name':
            return None
        modifiers = tuple(child.type for child in declaration.children if child.type in ('static', 'get', 'set'))
        return (text(name, source), statement.type == 'export_statement',
                any(child.type == 'default' for child in statement.children), modifiers)

    def record_overloads(children):
        """Attach consecutive overload declarations to the next implementation in the same syntax container."""
        pending = []
        for statement in children:
            if statement.type in COMMENTS:
                continue
            declaration = field(statement, 'declaration') if statement.type == 'export_statement' else statement
            if declaration is not None and declaration.type in ('function_signature', 'method_signature'):
                pending.append((statement, declaration))
                continue
            if pending and declaration is not None and declaration.type in OVERLOAD_SIGNATURE and field(declaration, 'body'):
                kind = OVERLOAD_SIGNATURE[declaration.type]
                key = overload_key(statement, declaration)
                matched = []
                for preceding, signature in reversed(pending):
                    if signature.type != kind or key is None or overload_key(preceding, signature) != key:
                        break
                    matched.append(dict(line=signature.start_point.row + 1, sig=text(signature, source)))
                    signatures.add(signature.id)
                if matched:
                    overloads[declaration.id] = list(reversed(matched))
            pending.clear()

    def key_of(node):
        if node.type in ('member_expression', 'optional_member_expression'):
            prop = field(node, 'property')
            return text(prop, source) if prop and prop.type in ('property_identifier', 'identifier', 'private_property_identifier') else None
        if node.type == 'subscript_expression':
            return string(field(node, 'index'))
        return None

    # ---- catch clauses: handed on, or a fallback that ends without raising ----------------------
    def enclosing_parameters(node):
        names, item = set(), node.parent
        while item is not None:
            if item.type in FUNCTIONS:
                params = field(item, 'parameters')
                for arg in (params.named_children if params else [field(item, 'parameter')] if field(item, 'parameter') else []):
                    pattern = field(arg, 'pattern') or field(arg, 'name') or arg
                    if pattern is not None and pattern.type == 'identifier':
                        names.add(text(pattern, source))
            item = item.parent
        return names

    def hands_on(expression, error, callbacks, helpers):
        """`next(err)`, `reject(err)`, `callback(err)`, a configured name, or `Promise.reject(...)`."""
        call = unwrap(expression)
        if call is None or call.type != 'call_expression':
            return ''
        callee, args = field(call, 'function'), field(call, 'arguments')
        name = text(callee, source)
        if callee is not None and callee.type == 'identifier' and name in helpers:
            return name
        first = value_of(args) if args is not None else None
        if name == 'Promise.reject':
            return 'Promise.reject'
        if error and first is not None and first.type == 'identifier' and text(first, source) == error \
                and (name in handed_on or callee.type == 'identifier' and name in callbacks):
            return name
        return ''

    def outcome(statements, error, callbacks, handed, in_loop=False, *, helpers=()):
        """(can finish normally, can leave without raising): the TS form of query.handler_outcome."""
        falls, leaves = True, False
        for item in statements:
            if not falls:
                break
            if item.type in COMMENTS or not item.is_named:
                continue
            branch = lambda body, loop=in_loop: outcome(body, error, callbacks, handed, loop, helpers=helpers)
            kind = item.type
            if kind == 'throw_statement':
                handed.add('throw')
                falls = False
            elif kind == 'return_statement':
                value = value_of(item)
                how = hands_on(value, error, callbacks, helpers) if value is not None else ''
                falls, leaves = False, leaves or not how
                if how:
                    handed.add(how)
            elif kind == 'expression_statement':
                how = hands_on(value_of(item), error, callbacks, helpers) if value_of(item) is not None else ''
                if how:
                    handed.add(how)
                    falls = False
            elif kind in ('break_statement', 'continue_statement'):
                falls, leaves = False, leaves or not in_loop
            elif kind == 'statement_block':
                falls, extra = branch(item.named_children)
                leaves |= extra
            elif kind == 'if_statement':
                other = field(item, 'alternative')
                first = branch([field(item, 'consequence')])
                second = branch([x for x in other.named_children if x.type not in COMMENTS]) if other is not None else (True, False)
                falls, leaves = first[0] or second[0], leaves or first[1] or second[1]
            elif kind == 'labeled_statement':
                falls, extra = branch([field(item, 'body')] if field(item, 'body') else [])
                leaves |= extra
            elif kind in ('for_statement', 'for_in_statement', 'while_statement', 'do_statement'):
                leaves |= branch([field(item, 'body')] if field(item, 'body') else [], True)[1]
            elif kind == 'try_statement':
                body, handler, final = field(item, 'body'), field(item, 'handler'), field(item, 'finalizer')
                result = branch(body.named_children if body else [])
                falls, extra = result
                if handler is not None and field(handler, 'body') is not None:
                    caught = branch(field(handler, 'body').named_children)
                    falls, extra = falls or caught[0], extra or caught[1]
                if final is not None and field(final, 'body') is not None:
                    closing = branch(field(final, 'body').named_children)
                    falls, extra = falls and closing[0], extra or closing[1]
                leaves |= extra
            elif kind == 'switch_statement':
                body = field(item, 'body')
                for case in body.named_children if body else []:
                    leaves |= branch([x for x in case.named_children if x != field(case, 'value')], True)[1]
        return falls, leaves

    def logged(statement):
        """`console.error(...)`, `logger.warn(...)`, `this.logger.info(...)`: a statement that only logs."""
        call = unwrap(statement.named_children[0]) if statement.type == 'expression_statement' and statement.named_children else None
        callee = field(call, 'function') if call is not None and call.type == 'call_expression' else None
        receiver = field(callee, 'object') if callee is not None and callee.type == 'member_expression' else None
        last = text(receiver, source).rsplit('.', 1)[-1] if receiver is not None else ''
        return last in LOG_OBJECTS or last.endswith(('Logger', 'logger'))

    def answers(value, parameters):
        """`res.status(500).json({...})`, `reply.code(500).send(...)`, `res.end()`: method calls made one on another
        directly on a parameter of an enclosing function named as a response object (RESPONSE_OBJECTS), the last of
        them an answer method (ANSWER_METHODS), answer the request. Not an answer: a property on the way
        (`res.rows.map(f)`, `response.headers.get(name)`), another last method (`ctx.get('user')`,
        `res.get('Content-Type')`), a local of that name (`const res = await db.query(...)`), or a chain without an
        argument that ends in neither `end()` nor `send()` (`res.text()`, `response.json()` read a fetched response).
        The chain is read through `await` and `void` (`return void res.status(500).json(...)` keeps a handler's
        Promise<void> type and answers the same way)."""
        node, passed, last = unwrap(value), False, None
        while node is not None and node.type == 'unary_expression' and operator(node) == 'void':
            node = unwrap(field(node, 'argument'))
        while node is not None and node.type == 'call_expression':
            callee, arguments = unwrap(field(node, 'function')), field(node, 'arguments')
            if callee is None or callee.type != 'member_expression':
                return False
            passed = passed or any(item.type not in COMMENTS for item in (arguments.named_children if arguments else []))
            last = text(field(callee, 'property'), source) if last is None else last
            node = unwrap(field(callee, 'object'))
        return (last in ANSWER_METHODS and node is not None and node.type == 'identifier'
                and text(node, source) in RESPONSE_OBJECTS & parameters and (passed or last in ('end', 'send')))

    def ending(body, handed, parameters):
        """How a catch body ends (common.ENDINGS): it raises or hands the error on somewhere, returns or assigns a
        substitute, only logs, is empty (a bare `return;`, `continue;` or `break;` leaves without a value or a
        word), or does other work (reports it to the user, answers a request, also by returning the answer:
        `return res.status(500).json(...)`, see answers)."""
        statements = [item for item in (body.named_children if body is not None else []) if item.type not in COMMENTS
                      and item.type not in ('continue_statement', 'break_statement')
                      and not (item.type == 'return_statement' and value_of(item) is None)]
        if handed:
            return 'handed'
        if not statements:
            return 'empty'
        if all(logged(item) for item in statements):
            return 'log'
        if any(item.type == 'return_statement' and value_of(item) is not None and not answers(value_of(item), parameters)
               or item.type in ('assignment_expression', 'augmented_assignment_expression') for item in own_nodes(body)):
            return 'substitute'
        return 'other'

    def raising_helpers():
        """Only bodies which throw in this module; a never annotation alone proves nothing."""
        declarations = {}
        program = tree.root_node
        top = (field(node, 'declaration') if node.type == 'export_statement' else node for node in program.named_children)
        for node in top:
            if node is not None and node.type == 'function_declaration':
                declarations.setdefault(name_of(node), []).append(node)
        rebound = scoped_names(program)
        proven = set()
        for name, nodes in declarations.items():
            if len(nodes) != 1 or name in rebound:
                continue
            node = nodes[0]
            body = field(node, 'body')
            if body is None or any(child.type == 'async' for child in node.children):
                continue
            handed = set()
            if outcome(body.named_children, '', (), handed) == (False, False) and handed == {'throw'}:
                proven.add(name)
        return proven

    def callback_target(node):
        """The nearest callback held by a call assigned to a const, if any."""
        item = node.parent
        while item is not None:
            if item.type in FUNCTIONS:
                arg = item
                while arg.parent is not None and arg.parent.type in WRAPPERS:
                    arg = arg.parent
                args = arg.parent
                call = args.parent if args is not None and args.type == 'arguments' else None
                if call is not None and call.type == 'call_expression':
                    value = call
                    while value.parent is not None and value.parent.type in WRAPPERS:
                        value = value.parent
                    variable = value.parent
                    declaration = variable.parent if variable is not None and variable.type == 'variable_declarator' else None
                    if (declaration is not None and declaration.type == 'lexical_declaration'
                            and text(field(declaration, 'kind'), source) == 'const'):
                        return [text(field(variable, 'name'), source), text(field(call, 'function'), source)]
            item = item.parent
        return []

    def catch(node, owner, scope, shadows):
        parameter, body = field(node, 'parameter'), field(node, 'body')
        error = text(parameter, source) if parameter is not None and parameter.type == 'identifier' else ''
        caught = 'any'            # A JS/TS catch takes every thrown value; the parameter name is not a type.
        annotation = field(node, 'type')
        handed, parameters = set(), enclosing_parameters(node)
        hidden = set(shadows) | parameters | bound_names(parameter)
        if module_raisers:
            holder = node.parent
            while holder is not None:
                if holder.type in FUNCTIONS:
                    hidden |= local_functions(holder)
                holder = holder.parent
        helpers = module_raisers - hidden
        falls, leaves = outcome(body.named_children if body else [], error, parameters, handed, helpers=helpers)
        throws = [item for item in own_nodes(body)] if body is not None else []
        function = named_scope(scope)
        out['handlers'].append(dict(node=owner, file=rel, kind='catch', type=caught, name=error or None,
            annotation=text(annotation.named_children[0], source) if annotation is not None and annotation.named_children else '',
            raises=any(item.type == 'throw_statement' for item in throws),
            reraise=bool(error) and any(item.type == 'throw_statement' and unwrap(value_of(item)) is not None
                                        and text(unwrap(value_of(item)), source) == error for item in throws),
            non_raising=falls or leaves, propagates=sorted(handed) if not (falls or leaves) else [],
            hands_on=sorted(handed), function=function, key=f'{rel}:{function}:{caught}',
            **({'raises_through': sorted(handed & helpers)} if not (falls or leaves) and handed & helpers else {}),
            **({'callback': callback} if (callback := callback_target(node)) else {}),
            ends=ending(body, handed | ({'throw'} if any(item.type == 'throw_statement' for item in throws) else set()),
                        parameters),
            body=text(body, source), **({'body_key': fingerprint(body, source)} if body is not None else {}),
            body_byte=body.start_byte + 1 if body is not None and source.startswith(b'{', body.start_byte) else None,
            **position(node, source)))

    # ---- string literals that decide or name a value -----------------------------------------
    def logged_or_raised(node):
        item = node.parent
        while item is not None and item.type not in FUNCTIONS and item.type != 'program':
            if item.type == 'throw_statement':
                return True
            if item.type == 'arguments' and item.parent is not None:
                call = item.parent
                callee = field(call, 'function') or field(call, 'constructor')
                name = text(callee, source) if callee is not None else ''
                if call.type == 'new_expression' and name.rsplit('.', 1)[-1].endswith(('Error', 'Exception')):
                    return True
                if callee is not None and callee.type == 'member_expression':
                    receiver = field(callee, 'object')
                    last = text(receiver, source).rsplit('.', 1)[-1] if receiver is not None else ''
                    if last in LOG_OBJECTS or last.endswith(('Logger', 'logger')):
                        return True
            item = item.parent
        return False

    def literal_context(node):
        child, parent = node, node.parent
        while parent is not None and (parent.type in WRAPPERS or parent.type == 'ternary_expression' and child != field(parent, 'condition')
                                      or parent.type == 'binary_expression' and operator(parent) in ('??', '||', '&&')):
            child, parent = parent, parent.parent
        if parent is None:
            return ''
        kind = parent.type
        context = ''
        if kind == 'literal_type' and parent.parent is not None and parent.parent.type == 'union_type':
            context = 'union'
        elif kind == 'switch_case' and child == field(parent, 'value'):
            context = 'case'
        elif kind == 'binary_expression' and operator(parent) in EQUALITY:
            other = field(parent, 'right') if child == field(parent, 'left') else field(parent, 'left')
            context = '' if other is not None and other.type == 'unary_expression' and operator(other) == 'typeof' else 'compare'
        elif kind == 'return_statement' or kind == 'arrow_function' and child == field(parent, 'body'):
            context = 'return'
        elif kind == 'array' and child == node:
            holder = parent.parent
            constructor = field(holder.parent, 'constructor') if holder is not None and holder.type == 'arguments' \
                and holder.parent is not None and holder.parent.type == 'new_expression' else None
            context = 'set' if constructor is not None and text(constructor, source) in ('Set', 'ReadonlySet', 'WeakSet') else 'array'
        elif kind == 'arguments' and child == node and parent.parent is not None and parent.parent.type == 'call_expression':
            callee = field(parent.parent, 'function')
            prop = field(callee, 'property') if callee is not None and callee.type == 'member_expression' else None
            context = 'member' if prop is not None and text(prop, source) in ('includes', 'has') else ''
        return '' if not context or logged_or_raised(node) else context

    # ---- Prisma client writes and raw SQL ------------------------------------------------------
    def local_value(identifier, *, const_only=False):
        """The object literal a block-scoped `const name = {...}` holds, with the `name.f = ...` writes
        in that block; a parameter, a reassigned name or several declarations stay unknown."""
        name = text(identifier, source)
        item = identifier.parent
        while item is not None:
            if item.type == 'for_in_statement' and name in bound_names(field(item, 'left')):
                body, over = field(item, 'body'), field(item, 'right')
                if body is not None and body.start_byte <= identifier.start_byte < body.end_byte:
                    loop = next(child.type for child in item.children if child.type in ('in', 'of'))
                    origin = text(field(over, 'function'), source) + '(...)' if over.type == 'call_expression' else text(over, source)
                    return None, [], (f'{name} is the loop variable of for...{loop} over {origin}; '
                                      'the fields of its elements are not visible')
            if item.type in FUNCTIONS:
                parameters = field(item, 'parameters') or field(item, 'parameter')
                if parameters is not None and name in {text(x, source) for x in walk(parameters) if x.type == 'identifier'}:
                    return None, [], f'{name} is a parameter'
            if item.type in ('statement_block', 'program', 'switch_case', 'switch_default'):
                declared = [declarator for statement in item.named_children
                            if statement.type in ('lexical_declaration', 'variable_declaration')
                            for declarator in statement.named_children
                            if declarator.type == 'variable_declarator' and text(field(declarator, 'name'), source) == name]
                if declared:
                    members, rebound = [], False
                    for node in own_nodes(item):
                        if node.type in ('assignment_expression', 'augmented_assignment_expression'):
                            left = field(node, 'left')
                            if left is not None and left.type == 'identifier' and text(left, source) == name:
                                rebound = True
                            elif left is not None and left.type == 'member_expression' and text(field(left, 'object'), source) == name:
                                members.append(left)
                    value = field(declared[0], 'value')
                    if (len(declared) != 1 or value is None or rebound
                            or const_only and declared[0].parent.children[0].type != 'const'):
                        return None, [], f'{name} is not one local object literal'
                    return unwrap(value), members, ''
            item = item.parent
        return None, [], f'{name} is not declared in this file'

    def registry_children(node):
        return [child for child in node.named_children if child.type not in COMMENTS] if node is not None else []

    def registry_name(node):
        return text(node, source) if node is not None and node.type in ('identifier', 'property_identifier') else ''

    def registry_parameters(node):
        arguments = field(node, 'parameters')
        patterns = [field(arg, 'pattern') or arg for arg in registry_children(arguments)] if arguments else [field(node, 'parameter')]
        return [registry_name(pattern) for pattern in patterns]

    def registry_optional(node):
        return any(child.type in ('optional_chain', '?.') for child in node.children)

    def registry_call(node, method):
        """The receiver and arguments of a direct dotted call. Optional dispatch is outside this proof."""
        if node is None or node.type != 'call_expression':
            return None, []
        callee = field(node, 'function')
        if callee is None or callee.type != 'member_expression' or registry_name(field(callee, 'property')) != method:
            return None, []
        if registry_optional(node) or registry_optional(callee):
            return None, []
        return field(callee, 'object'), registry_children(field(node, 'arguments'))

    def registry_fields(node):
        fields = {}
        if node is not None and node.type == 'object':
            for entry in registry_children(node):
                key = registry_name(field(entry, 'key'))
                if entry.type != 'pair' or not key or key in fields or key == '__proto__':
                    return {}
                fields[key] = field(entry, 'value')
        return fields

    def registry_filter_arg(args):
        fields = registry_fields(args[0]) if len(args) == 1 else {}
        return fields.get('where') if set(fields) == {'where'} else None

    def registry_site(node):
        spot = position(node, source)
        return [spot['line'], spot['column']]

    def transaction_guard(node):
        """An awaited helper on the callback's transaction and ID, then a delete on the same pair."""
        if registry_optional(node):
            return None
        ancestors = [node.parent]
        for kind in ('await_expression', 'expression_statement', 'statement_block', 'arrow_function', 'arguments'):
            parent = ancestors[-1]
            if parent is None or parent.type != kind:
                return None
            ancestors.append(parent.parent)
        _, statement, block, callback, _, transaction = ancestors
        receiver, args = registry_call(transaction, '$transaction')
        params = registry_parameters(callback)
        if not registry_name(receiver) or args != [callback] or len(params) != 1 or not params[0]:
            return None
        guard_args = registry_children(field(node, 'arguments'))
        if len(guard_args) != 2 or registry_name(guard_args[0]) != params[0] or guard_args[1].type != 'array':
            return None
        ids = registry_children(guard_args[1])
        statements = registry_children(block)
        if len(ids) != 1 or not (id_name := registry_name(ids[0])) or len(statements) != 2 or statements[0] != statement \
                or [child.type for child in guard_args[1].children if child.type not in COMMENTS] not in (
                    ['[', 'identifier', ']'], ['[', 'identifier', ',', ']']):
            return None
        delete = value_of(statements[1]) if statements[1].type == 'return_statement' else None
        accessor, args = registry_call(delete, 'delete')
        if accessor is None or accessor.type != 'member_expression' or registry_name(field(accessor, 'object')) != params[0] \
                or registry_optional(accessor):
            return None
        selector = registry_fields(registry_filter_arg(args))
        if len(selector) == 1:
            key, value = next(iter(selector.items()))
            if registry_name(value) == id_name:
                return dict(guard=registry_site(node), delete=registry_site(delete), key=key)
        return None

    def registry_count_sites(node):
        """Count candidates in the particular literal registry feeding one awaited Promise.all dispatch."""
        await_node = node.parent
        if await_node is None or await_node.type != 'await_expression':
            return None
        holder = await_node.parent
        if holder is None or holder.type != 'variable_declarator' or field(holder, 'value') != await_node:
            return None
        declaration = holder.parent
        body = declaration.parent
        function = body.parent
        if declaration.type != 'lexical_declaration' or body.type != 'statement_block' or function.type != 'function_declaration':
            return None
        params = registry_parameters(function)
        statements = registry_children(body)
        if len(params) != 2 or not all(params) or len(statements) < 2 or statements[1] != declaration:
            return None
        promise, calls = registry_call(node, 'all')
        if registry_name(promise) != 'Promise' or len(calls) != 1:
            return None
        filtered, maps = registry_call(calls[0], 'map')
        if not registry_name(filtered) or len(maps) != 1 or maps[0].type != 'arrow_function':
            return None
        mapper = maps[0]
        dispatch = field(mapper, 'body')
        entry, args = registry_call(dispatch, 'count')
        if not registry_name(entry) or registry_parameters(mapper) != [registry_name(entry)] or list(map(registry_name, args)) != params:
            return None
        selector, updates, _ = local_value(filtered, const_only=True)
        if selector is None or updates or selector.parent.parent != statements[0]:
            return None
        table, filters = registry_call(selector, 'filter')
        if not registry_name(table) or len(filters) != 1 or filters[0].type != 'arrow_function':
            return None
        predicate = field(filters[0], 'body')
        if predicate is None or predicate.type != 'binary_expression' or operator(predicate) != '===':
            return None
        test = field(predicate, 'left')
        if test is None or test.type != 'member_expression' or registry_optional(test):
            return None
        filter_member = registry_name(field(test, 'object'))
        filter_key = registry_name(field(test, 'property'))
        filter_value = string(field(predicate, 'right'))
        if not filter_member or not filter_key or filter_key == 'count' or filter_value is None or registry_parameters(filters[0]) != [filter_member]:
            return None
        array, updates, _ = local_value(table, const_only=True)
        if array is None or updates or array.type != 'array' or array.parent.type != 'as_expression' \
                or not any(child.type == 'const' for child in array.parent.children) or array.start_byte >= function.start_byte:
            return None
        counts = []
        for item in registry_children(array):
            properties = registry_fields(item)
            if filter_key not in properties or 'count' not in properties or string(properties[filter_key]) is None:
                return None
            if string(properties[filter_key]) != filter_value:
                continue
            counter = properties['count']
            if counter.type != 'arrow_function' or len(names := registry_parameters(counter)) != 2 or not all(names):
                continue
            call = field(counter, 'body')
            accessor, args = registry_call(call, 'count')
            if accessor is None or accessor.type != 'member_expression' or registry_name(field(accessor, 'object')) != names[0] \
                    or registry_optional(accessor):
                continue
            keys = registry_fields(registry_filter_arg(args))
            membership = registry_fields(next(iter(keys.values()))) if len(keys) == 1 else {}
            if set(membership) == {'in'} and registry_name(membership['in']) == names[1]:
                counts.append(registry_site(call))
        return dict(dispatch=registry_site(dispatch), counts=counts) if counts else None

    def add_write(rows, base, path, leaf, at, reason='', written=None):
        rows.append(dict(base, path=path, leaf=leaf, reason=reason, **(written or {}), **position(at, source)))

    def statement_arms(node):
        """Enclosing if statements of this write, outer to inner. Negate the position for else."""
        arms = []
        while (parent := node.parent) is not None and parent.type not in FUNCTIONS and parent.type not in CLASSES:
            if parent.type == 'if_statement':
                position = parent.start_byte + 1
                if node == field(parent, 'consequence'):
                    arms.append(position)
                elif node == field(parent, 'alternative'):
                    arms.append(-position)
            node = parent
        return {'branches': arms[::-1]} if arms else {}

    def in_loop(node):
        """Is a call inside a loop of its function: a for/while/do body, or a callback of `.forEach`/`.map`?"""
        child, parent = node, node.parent
        while parent is not None:
            if parent.type in ('for_statement', 'for_in_statement', 'while_statement', 'do_statement') \
                    and child == field(parent, 'body'):
                return True
            if child.type in FUNCTIONS:
                call = parent.parent if parent.type == 'arguments' else None
                callee = field(call, 'function') if call is not None and call.type == 'call_expression' else None
                prop = field(callee, 'property') if callee is not None and callee.type == 'member_expression' else None
                return prop is not None and text(prop, source) in ('forEach', 'map', 'flatMap')
            child, parent = parent, parent.parent
        return False

    def value_parts(node):
        """[('value', v) | ('ref', 'Name.KEY')] an expression can take: a literal, a member of a named
        object (`Status.ACTIVE`), or each branch of `c ? a : b`; None when any part is not spelled. The
        fallback of `x ?? 'v'` is a part, with ('partial', None) when `x` is not spelled."""
        node = unwrap(node)
        if node is None:
            return None
        if node.type == 'ternary_expression':
            first, second = value_parts(field(node, 'consequence')), value_parts(field(node, 'alternative'))
            return first + second if first is not None and second is not None else None
        if node.type == 'binary_expression' and operator(node) == '??':
            first, second = value_parts(field(node, 'left')), value_parts(field(node, 'right'))
            return None if second is None else (first if first is not None else [('partial', None)]) + second
        valid, value = literal(node, source)
        if valid:
            return [('value', value)]
        if node.type == 'member_expression' and field(node, 'object') is not None and field(node, 'object').type == 'identifier' \
                and field(node, 'property') is not None and field(node, 'property').type == 'property_identifier' \
                and text(field(node, 'property'), source).replace('_', '').isupper():
            return [('ref', text(node, source))]
        return None

    def written_of(node):
        """`values` (literals) and `refs` (`Name.KEY` spellings) of a written expression, when every part is spelled;
        `partial` when only the fallback of `x ?? 'v'` is (the value may also be what `x` holds)."""
        parts = value_parts(node)
        if not parts:
            return {}
        return dict(values=[value for kind, value in parts if kind == 'value'], refs=[value for kind, value in parts if kind == 'ref'],
                    **({'partial': True} if ('partial', None) in parts else {}))

    def object_fields(value, base, prefix, rows, depth=0, *, use=None):
        """Write paths of one Prisma data value: fields, nested operations and what stays unclear. A path only one
        branch of `c ? {...} : {...}` writes, or one side of `c && {...}`, `a || {...}` or `a ?? {...}` writes, is
        `conditional`: one mark per such expression, outermost first, its position and its branch ('LINE:COL?' and
        'LINE:COL:' for the two branches of a ternary, 'LINE:COL&' for the right of `&&`, 'LINE:COL<' and 'LINE:COL>'
        for the left and right of `||` and `??`), so two paths in two branches of one expression are told apart. A
        path both branches (or both sides) write is not conditional there."""
        value = unwrap(value)
        if value is None or depth > 8:
            return
        if value.type == 'array':
            for item in value.named_children:
                object_fields(item, base, prefix, rows, depth + 1)
            return
        where = f'{value.start_point.row + 1}:{value.start_point.column + 1}'
        if value.type == 'ternary_expression':
            branches = (('?', field(value, 'consequence')), (':', field(value, 'alternative')))
        elif value.type == 'binary_expression' and operator(value) == '&&':
            branches = (('&', field(value, 'right')),)
        elif value.type == 'binary_expression' and operator(value) in ('||', '??'):
            branches = (('<', field(value, 'left')), ('>', field(value, 'right')))
        else:
            branches = ()
        if branches:
            found = []
            for mark, item in branches:
                found.append((mark, []))
                object_fields(item, base, prefix, found[-1][1], depth + 1)
            both = set.intersection(*({tuple(row['path']) for row in paths} for _, paths in found)) if len(found) > 1 else set()
            rows.extend(row if tuple(row['path']) in both else dict(row, conditional=[where + mark, *row.get('conditional', ())])
                        for mark, paths in found for row in paths)
            return
        if value.type == 'call_expression':
            callee, args = field(value, 'function'), field(value, 'arguments')
            prop = field(callee, 'property') if callee is not None and callee.type == 'member_expression' else None
            mapper = args.named_children[0] if args is not None and args.named_children else None
            if prop is not None and text(prop, source) == 'map' and mapper is not None and mapper.type in ('arrow_function', 'function_expression'):
                body = unwrap(field(mapper, 'body'))
                if body is not None and body.type == 'statement_block':
                    returned = [item for item in own_nodes(body) if item.type == 'return_statement' and item.named_children]
                    body = returned[0].named_children[0] if len(returned) == 1 else None
                if body is not None:
                    object_fields(body, base, prefix, rows, depth + 1)
                    return
        if value.type in ('identifier', 'shorthand_property_identifier'):
            found, members, reason = local_value(value)
            if found is not None and found != value:
                # Aliases share the object until its final use. Spreads and object literals copy at their own sites.
                use = value.start_byte if use is None else use
                object_fields(found, base, prefix, rows, depth + 1, use=use)
                for member in members:
                    prop = field(member, 'property')
                    if member.parent is not None and member.parent.type == 'assignment_expression' \
                            and unset(field(member.parent, 'right')):
                        continue                    # `data.x = undefined`: no write, as in the literal
                    if member.start_byte >= use:
                        continue
                    arms = set(base.get('branches', ()))
                    arms.update(statement_arms(member).get('branches', ()))
                    if any(-arm in arms for arm in arms):
                        continue
                    path = dict(base, branches=sorted(arms, key=abs)) if arms else base
                    add_write(rows, path, prefix + [text(prop, source)], 'field', member,
                              written=written_of(field(member.parent, 'right')) if member.parent is not None else None)
                return
            add_write(rows, base, prefix + ['...'], 'spread', value, reason)
            return
        if value.type != 'object':
            if value.type not in ('undefined', 'null', 'true', 'false'):
                add_write(rows, base, prefix + ['...'], 'opaque', value,
                          'computed value (' + value.type.replace('_', ' ') + '): written fields are not visible')
            return
        for item in value.named_children:
            if item.type in COMMENTS:
                continue
            if item.type == 'shorthand_property_identifier':
                add_write(rows, base, prefix + [text(item, source)], 'field', item)
            elif item.type == 'spread_element':
                inner = unwrap(item.named_children[0]) if item.named_children else None
                previous = len(rows)
                if inner is not None and inner.type in ('object', 'ternary_expression', 'binary_expression', 'identifier', 'call_expression'):
                    object_fields(inner, base, prefix, rows, depth + 1)
                else:
                    add_write(rows, base, prefix + ['...'], 'spread', item, 'spread object: written fields are not visible')
                if inner is not None:
                    spread = text(inner, source)
                    for row in rows[previous:]:
                        if row['leaf'] == 'opaque' and row['path'][-1:] == ['...']:
                            row['reason'] = f'the fields of the spread {spread} are not visible'
            elif item.type == 'pair':
                key = field(item, 'key')
                name = text(key, source) if key.type == 'property_identifier' else string(key)
                if name is None:
                    add_write(rows, base, prefix + ['...'], 'spread', key, 'computed field name')
                    continue
                nested_value(name, field(item, 'value'), base, prefix, rows, key, depth)
            elif item.type == 'method_definition':
                continue

    def unset(value):
        """`undefined` or `void <expression>`, also as the one operand of `{ set | increment | decrement | multiply |
        divide: ... }`: Prisma leaves the field as it is, so it is no write; null is one. A name that holds undefined
        (`const x = undefined; { x }`) stays a write: that needs the value the name holds."""
        inner = unwrap(value)
        if inner is not None and inner.type == 'object' and len(inner.named_children) == 1 \
                and inner.named_children[0].type == 'pair' \
                and text(field(inner.named_children[0], 'key'), source) in SCALAR_OPS - {'push', 'unset'}:
            inner = unwrap(field(inner.named_children[0], 'value'))
        return inner is not None and (inner.type == 'undefined' or inner.type == 'identifier' and text(inner, source) == 'undefined'
                                      or inner.type == 'unary_expression' and operator(inner) == 'void')

    def nested_value(name, value, base, prefix, rows, key, depth):
        if unset(value):
            return
        inner = unwrap(value)
        keys = {}
        if inner is not None and inner.type == 'object':
            for pair in inner.named_children:
                if pair.type == 'pair' and field(pair, 'key').type == 'property_identifier':
                    keys[text(field(pair, 'key'), source)] = field(pair, 'value')
                elif pair.type not in COMMENTS:
                    keys = {}
                    break
        if not keys or not set(keys) <= NESTED | SCALAR_OPS or set(keys) <= SCALAR_OPS - {'set'}:
            add_write(rows, base, prefix + [name], 'field', key, written=written_of(value))   # a value, or {increment: 1}
            return
        if set(keys) == {'set'} and unwrap(keys['set']) is not None and unwrap(keys['set']).type != 'array':
            add_write(rows, base, prefix + [name], 'field', key, written=written_of(keys['set']))   # scalar { set: value }
            return
        for op, item in keys.items():
            here = prefix + [name, op]
            add_write(rows, base, here, 'delete' if op in ('delete', 'deleteMany') else 'relation', key)
            if op in ('create', 'createMany'):
                part = unwrap(item)
                if op == 'createMany' and part is not None and part.type == 'object':
                    data = [field(x, 'value') for x in part.named_children if x.type == 'pair' and text(field(x, 'key'), source) == 'data']
                    part = data[0] if data else None
                object_fields(part, base, here, rows, depth + 1)
            elif op == 'connectOrCreate':
                for create in members_named(item, 'create'):
                    object_fields(create, base, here, rows, depth + 1)
            elif op in ('update', 'updateMany'):
                for data in update_data(item):
                    object_fields(data, base, here, rows, depth + 1)
            elif op == 'upsert':
                for branch in ('create', 'update'):
                    for part in members_named(item, branch):
                        object_fields(part, base, prefix + [name, branch], rows, depth + 1)

    def members_named(value, name):
        value = unwrap(value)
        items = value.named_children if value is not None and value.type == 'array' else [value]
        for item in items:
            item = unwrap(item)
            if item is not None and item.type == 'object':
                yield from (field(x, 'value') for x in item.named_children
                            if x.type == 'pair' and text(field(x, 'key'), source) == name)

    def update_data(value):
        value = unwrap(value)
        items = value.named_children if value is not None and value.type == 'array' else [value]
        for item in items:
            item = unwrap(item)
            if item is None or item.type != 'object':
                yield item
                continue
            data = [field(x, 'value') for x in item.named_children if x.type == 'pair' and text(field(x, 'key'), source) == 'data']
            yield data[0] if data else item

    def sql_text(node):
        node = unwrap(node)
        if node is None:
            return None
        if node.type == 'template_string':
            return ''.join('?' if part.type == 'template_substitution' else text(part, source)
                           for part in node.named_children)
        if node.type == 'string':
            return string(node)
        if node.type == 'call_expression' and field(node, 'arguments') is not None:
            args = field(node, 'arguments')
            return sql_text(args if args.type == 'template_string' else args.named_children[0] if args.named_children else None)
        return None

    def selector(value):
        """The record a Prisma write's `where` selects: its [key, expression] pairs in key order, each expression's
        text with its whitespace folded; None when `where` is no object literal of plain keys (a variable, a spread,
        a computed key), so the record cannot be read."""
        value = unwrap(value)
        if value is None or value.type != 'object':
            return None
        pairs = []
        for item in value.named_children:
            if item.type in COMMENTS:
                continue
            if item.type == 'shorthand_property_identifier':
                pairs.append([text(item, source)] * 2)
                continue
            key = field(item, 'key') if item.type == 'pair' else None
            name = None if key is None else text(key, source) if key.type == 'property_identifier' else string(key)
            if name is None:
                return None
            pairs.append([name, ' '.join(text(field(item, 'value'), source).split())])
        return sorted(pairs)

    registrations = {}

    def callback_of(node, scope):
        """How the module registers the outermost anonymous function that holds `node`, when no named function
        does (`registration`). None in a named function or at the module's own level."""
        if named_scope(scope) != '<module>' or '<anonymous' not in scope:
            return None
        outer, item = None, node.parent
        while item is not None:
            if item.type in FUNCTIONS:
                outer = item
            item = item.parent
        return None if outer is None else registration(outer)

    def registration(function):
        """How the module registers a module-level anonymous function (a callback no named function holds): the
        call it is passed to with that call's first string argument (`router.put('/:id/leader')`, `#2` and on for
        a further callback registered the same way, in file order), or `key:` for an object member. A callback's
        id says where it starts and moves with every line above it; this does not. None for any other function and
        for a callback no call or member holds (an IIFE)."""
        if not registrations:
            registrations[None] = None                     # read once per file
            stack, counts = [tree.root_node], {}
            while stack:
                item = stack.pop()
                if item.type in CLASSES:
                    continue
                if item.type not in FUNCTIONS:
                    stack.extend(reversed(item.named_children))
                    continue
                if not name_of(item).startswith('<anonymous'):
                    continue
                holder = item.parent
                while holder is not None and holder.type in WRAPPERS:
                    holder = holder.parent
                if holder is not None and holder.type == 'arguments' and holder.parent is not None:
                    call = holder.parent
                    first = next((string(arg) for arg in holder.named_children if string(arg) is not None), None)
                    label = ' '.join(text(field(call, 'function') or field(call, 'constructor'), source).split()) \
                        + (f'({first!r})' if first is not None else '()')
                elif holder is not None and holder.type == 'pair' and field(holder, 'key') is not None:
                    label = text(field(holder, 'key'), source) + ':'
                else:
                    continue
                counts[label] = counts.get(label, 0) + 1
                registrations[item.start_byte] = label + (f'#{counts[label]}' if counts[label] > 1 else '')
        return registrations.get(function.start_byte)

    def prisma_call(node, owner, scope):
        """The write rows of one Prisma client call (or raw SQL write) of `owner`. A Prisma row also carries the
        `selector` of the call's `where` (absent without one, None when unreadable), and a row of a module-level
        callback the `callback` that registers it (`callback_of`)."""
        callee, args = field(node, 'function'), field(node, 'arguments')
        if callee is None or callee.type != 'member_expression' or args is None:
            return
        method = text(field(callee, 'property'), source)
        receiver = field(callee, 'object')
        base = dict(node=owner, file=rel, function=named_scope(scope), call_line=node.start_point.row + 1)
        registered = callback_of(node, scope)
        if registered is not None:
            base['callback'] = registered
        if method in RAW_WRITES:
            base.update(statement_arms(node))
            from .sql import statements
            query = sql_text(args if args.type == 'template_string' else args.named_children[0] if args.named_children else None)
            if query is None:
                out['writes'].append(dict(base, via='sql', statement='?', table=None, schema='', columns=['*'], unclear=True,
                                          receiver=text(receiver, source), reason='SQL text is not a literal', **position(node, source)))
                return
            for row in statements(query):
                if row['verb'] in ('insert', 'update', 'delete'):
                    out['writes'].append(dict(base, via='sql', statement=row['verb'], table=row['table'], schema=row['schema'],
                                              columns=[c['name'] for c in row['columns']] or ['*'], unclear=False,
                                              receiver=text(receiver, source), reason='', **position(node, source)))
            return
        if method in PRISMA_READS and receiver is not None and receiver.type == 'member_expression':
            prisma_query(node, method, receiver, args, base)
            return
        if method not in PRISMA_WRITES or receiver is None or receiver.type != 'member_expression':
            return
        prisma_query(node, method, receiver, args, base, projection_only=True)
        accessor = field(receiver, 'property')
        first = args.named_children[0] if args.named_children else None
        if accessor is None or accessor.type != 'property_identifier' or first is None:
            return
        arg = unwrap(first)
        keys = {text(field(x, 'key'), source): field(x, 'value') for x in arg.named_children if x.type == 'pair'} \
            if arg.type == 'object' else {}
        shorthand = {text(x, source) for x in arg.named_children if x.type == 'shorthand_property_identifier'} if arg.type == 'object' else set()
        if arg.type == 'object' and not (set(keys) | shorthand) & PRISMA_ARGS:
            return                                 # Map.delete(key), cache.update({...}): not a Prisma argument
        if arg.type not in ('object', 'identifier') or arg.type == 'identifier' and method in ('delete', 'deleteMany'):
            return                                 # map.delete(key), set.delete(item)
        base.update(via='prisma', accessor=text(accessor, source), method=method, receiver=text(field(receiver, 'object'), source),
                    call_column=node.start_point.column, **statement_arms(node))
        if 'where' in keys:
            base['selector'] = selector(keys['where'])
        elif 'where' in shorthand:
            base['selector'] = None                # `{ where, data }`: the record is a variable's
        rows = []
        if arg.type == 'identifier':
            add_write(rows, base, [], 'opaque', arg, 'Prisma argument is not an object literal')
        elif method in ('delete', 'deleteMany'):
            add_write(rows, dict(base, loop=True) if in_loop(node) else base, [], 'delete', node)
        elif method == 'upsert':
            for branch in ('create', 'update'):
                if branch in keys:
                    object_fields(keys[branch], dict(base, branch=branch), [], rows)
                elif branch in shorthand:
                    object_fields(next(x for x in arg.named_children if text(x, source) == branch), dict(base, branch=branch), [], rows)
        elif 'data' in keys:
            object_fields(keys['data'], base, [], rows)
        elif 'data' in shorthand:
            object_fields(next(x for x in arg.named_children if x.type == 'shorthand_property_identifier' and text(x, source) == 'data'),
                          base, [], rows)
        out['writes'].extend(rows)

    def holder_of(node):
        """The raw facts of the class or object literal a function is a member of (`nodes[].raw`): {'holder': ''}
        when it is none, else `holder` (its name), `member` (the name a member access spells it by: a method's name,
        a property's key, a class field's name), `holder_kind` ('class' or 'object') and `holder_line` (the first
        line of the class, or of the declaration `const service = {...}` that holds the object, also through `as
        const`, `satisfies` or parentheses). A member is a method definition (`m() {}`) or an arrow function or
        function expression that is a property (`getAll: (params) => ...`, `three: async function () {}`) or a class
        field (`handle = () => ...`), each as Planning Tool's `export const xApi = {` objects hold them (Z-1). A class
        expression is held under its own name (`const Foo = class Bar {}`: Bar), an unnamed one under the name its
        declaration gives it (`const Svc = class {}`: Svc)."""
        parent = node.parent
        if parent is None:
            return {'holder': ''}
        if node.type == 'method_definition':
            body, member = parent, name_of(node)
        elif node.type in ('arrow_function', 'function_expression', 'generator_function') \
                and parent.type in ('pair', *FIELD_KEYS) and field(parent, 'value') == node \
                and (key := field(parent, FIELD_KEYS.get(parent.type, 'key'))) is not None \
                and key.type == 'property_identifier':
            body, member = parent.parent, text(key, source)
        else:
            return {'holder': ''}
        if body is None or body.parent is None:
            return {'holder': ''}
        holder = body.parent
        if body.type == 'class_body' and field(holder, 'name') is not None:
            return dict(holder=text(field(holder, 'name'), source), member=member, holder_kind='class',
                        holder_line=holder.start_point.row + 1)
        kind = 'class' if body.type == 'class_body' else 'object' if body.type == 'object' else None
        if kind == 'class':             # an unnamed class expression: its declaration names it
            holder = holder.parent
        while holder is not None and holder.type in WRAPPERS:
            holder = holder.parent
        if kind is not None and holder is not None and holder.type == 'variable_declarator' and field(holder, 'name') is not None:
            return dict(holder=text(field(holder, 'name'), source), member=member, holder_kind=kind,
                        holder_line=holder.start_point.row + 1)
        return {'holder': ''}

    def module_object(value):
        """What a module-level `const NAME = ...` holds that a member call on NAME reaches besides its own methods:
        {'members': {key: name}} of an object literal's shorthand members, members whose value is a name (`{ create,
        remove: removeEntry }`) and members whose value is a function (`getAll: (params) => ...`, by the name the map
        gives that function, `<anonymous@50,26>`), {'instance_of': C} of `new C(...)`; None otherwise."""
        value = unwrap(value)
        if value is not None and value.type == 'object':
            members = {}
            keys, blocked = set(), set()
            open_members = False
            for item in value.named_children:
                key = field(item, 'key') or field(item, 'name')
                if (key is not None and key.type == 'computed_property_name') or item.type == 'spread_element':
                    open_members = True
                name = (text(item, source) if item.type == 'shorthand_property_identifier' else
                        text(key, source) if key is not None and key.type == 'property_identifier' else string(key))
                if name:
                    if name in keys:
                        blocked.add(name)
                    keys.add(name)
                if item.type == 'shorthand_property_identifier':
                    members[name] = name
                elif item.type == 'pair' and name and (named := unwrap(field(item, 'value'))) is not None:
                    if named.type == 'identifier':
                        members[name] = text(named, source)
                    elif named.type in FUNCTIONS:
                        members[name] = name_of(named)
            return dict(members=members, blocked_members=sorted(blocked), open_members=open_members)
        if value is not None and value.type == 'new_expression' and field(value, 'constructor') is not None \
                and field(value, 'constructor').type == 'identifier':
            return {'instance_of': text(field(value, 'constructor'), source)}
        return None

    def object_of(value):
        """The object literal an argument is, also through one local `const x = {...}`."""
        value = unwrap(value, await_result=False)
        if value is not None and value.type in ('identifier', 'shorthand_property_identifier'):
            found, _, _ = local_value(value, const_only=True)
            value = unwrap(found, await_result=False) if found is not None else value
        return value if value is not None and value.type == 'object' else None

    def object_pairs(value):
        found = object_of(value)
        pairs = {}
        for item in found.named_children if found is not None else ():
            if item.type == 'shorthand_property_identifier':
                pairs[text(item, source)] = item
            elif item.type == 'pair':
                key = field(item, 'key')
                name = text(key, source) if key is not None and key.type == 'property_identifier' else string(key)
                if name is not None:
                    pairs[name] = field(item, 'value')
        return pairs

    def spread_reason(value, label):
        found = object_of(value)
        if found is not None and (spread := next((item for item in found.named_children
                                               if item.type == 'spread_element'), None)) is not None:
            return f'{label} is spread from {text(value_of(spread), source)[:40]}'
        return None

    def unreadable_object(value, label):
        """Why a query argument or its projection does not spell its object's fields here."""
        value = unwrap(value, await_result=False)
        spelling = ' '.join(text(value, source).split())[:40]
        if value.type in ('identifier', 'shorthand_property_identifier'):
            _, _, reason = local_value(value, const_only=True)
            if reason == f'{spelling} is a parameter':
                return f'{label} is a parameter' if label != 'the argument' else reason
            if reason:
                imported = next((row['module'] for row in out['dependencies']
                                 if row['kind'] == 'import' and row.get('alias') == spelling), None)
                if imported:
                    detail = f'{spelling}, imported from {imported}'
                    return f'{label} is {detail}' if label != 'the argument' else f'{spelling} is imported from {imported}'
                return reason if label == 'the argument' else f'{label} is {spelling}, which {reason.removeprefix(spelling + " ")}'
            reason = f'{spelling} is not one local object literal'
            return reason if label == 'the argument' else f'{label} is {spelling}, which is not one local object literal'
        result = 'the result of ' if label != 'the argument' and value.type == 'call_expression' else ''
        return f'{label} is {result}{spelling}'

    def filter_keys(value, depth=0):
        """Field names a Prisma `where` filters on, through AND/OR/NOT, arrays, spreads and one local const."""
        found = unwrap(value)
        if found is None or depth > 6:
            return set()
        if found.type == 'array':
            return set().union(*(filter_keys(item, depth + 1) for item in found.named_children))
        found = object_of(found)
        keys = set()
        for item in found.named_children if found is not None else ():
            if item.type == 'shorthand_property_identifier':
                keys.add(text(item, source))
            elif item.type == 'spread_element' and item.named_children:
                keys |= filter_keys(item.named_children[0], depth + 1)
            elif item.type == 'pair':
                key = field(item, 'key')
                name = text(key, source) if key.type == 'property_identifier' else string(key)
                if name in LOGIC:
                    keys |= filter_keys(field(item, 'value'), depth + 1)
                elif name:
                    keys.add(name)
        return keys

    def prisma_query(node, method, receiver, args, base, *, projection_only=False):
        """A delegated read and the fields/relations its locally visible projection names."""
        accessor = field(receiver, 'property')
        if accessor is None or accessor.type != 'property_identifier':
            return
        first = next((item for item in args.named_children if item.type not in COMMENTS), None)
        value = unwrap(first, await_result=False)
        pairs = object_pairs(value)
        reason = None
        if projection_only:
            if not {'select', 'include'} & pairs.keys():
                return
        elif value is None:
            if method not in ('count', 'findMany', 'findFirst'):
                return
        elif object_of(value) is not None:
            if not pairs.keys() & QUERY_ARGS:
                reason = spread_reason(value, 'the argument')
                if reason is None:
                    if not any(item.type == 'shorthand_property_identifier'
                               for item in object_of(value).named_children):
                        return
                    reason = unreadable_object(value, 'the argument')
        elif value.type in ('identifier', 'call_expression', 'member_expression', 'await_expression',
                           'ternary_expression', 'subscript_expression'):
            reason = unreadable_object(value, 'the argument')
        else:
            return

        loads, counts, selected, uncertain = set(), set(), set(), {}

        def project(pairs, path, seen):
            for part in ('select', 'include'):
                if (pick := pairs.get(part)) is None:
                    continue
                found = object_of(pick)
                if found is None:
                    uncertain[path] = unreadable_object(pick, part)
                    continue
                if found in seen:
                    uncertain[path] = f'{part} repeats a local object literal'
                    continue
                if part == 'select':
                    selected.add(path)
                if spread := spread_reason(pick, part):
                    uncertain[path] = spread
                for field_name, entry in object_pairs(pick).items():
                    if unwrap(entry).type in ('false', 'null'):
                        continue
                    if field_name == '_count':
                        if not path:
                            exact = object_pairs(entry).get('select')
                            counts.update(object_pairs(exact) if exact is not None else ('*',))
                        continue
                    name = path + '.' + field_name if path else field_name
                    loads.add(name)
                    project(object_pairs(entry), name, seen | {found})

        if not reason:
            project(pairs, '', set())
            if '_count' in pairs:
                counts.update(object_pairs(object_pairs(pairs['_count']).get('select')))
        out['queries'].append(dict(base, via='prisma', accessor=text(accessor, source), method=method,
                                   receiver=text(field(receiver, 'object'), source), keys=sorted(filter_keys(pairs.get('where'))),
                                   loads=sorted(loads), counts=sorted(counts), selected=sorted(selected),
                                   **({'projection_only': True} if projection_only else {}),
                                   **({'unresolved': reason} if reason else {}),
                                   **({'unresolved_fields': uncertain} if uncertain else {}), **position(node, source)))

    # ---- declared value sets, annotated fields and the values typed objects give them -----------
    def strings(items):
        values = [string(item) for item in items if item.type not in COMMENTS]
        return values if values and all(isinstance(value, str) for value in values) else None

    def declared_set(value):
        """(kind, values, members) of `[...] as const`, `{K: 'v'} as const` or `new Set([...])`."""
        if value is None:
            return None
        if value.type == 'as_expression' and len(value.named_children) == 1 and text(value, source).rstrip().endswith('const'):
            inner = unwrap(value.named_children[0])
            if inner is not None and inner.type == 'array' and (values := strings(inner.named_children)):
                return 'const-array', values, {}
            if inner is not None and inner.type == 'object':
                pairs = [x for x in inner.named_children if x.type not in COMMENTS]
                members = {text(field(x, 'key'), source): string(field(x, 'value')) for x in pairs if x.type == 'pair'}
                if members and len(members) == len(pairs) and all(isinstance(v, str) for v in members.values()):
                    return 'const-object', list(dict.fromkeys(members.values())), members
            return None
        inner = unwrap(value)
        if inner is not None and inner.type == 'new_expression' and text(field(inner, 'constructor'), source) in ('Set', 'ReadonlySet'):
            arguments = field(inner, 'arguments')
            first = unwrap(arguments.named_children[0]) if arguments is not None and arguments.named_children else None
            if first is not None and first.type == 'array' and (values := strings(first.named_children)):
                return 'set', values, {}
        return None

    def type_set(value):
        """A closed union of string literals (null/undefined allowed), or an alias: `(typeof X)[number]`,
        `(typeof X)[keyof typeof X]` or a plain type name; None for anything else."""
        value = value.named_children[0] if value is not None and value.type == 'parenthesized_type' and value.named_children else value
        if value is None:
            return None
        if value.type in ('union_type', 'literal_type'):
            members, stack = [], [value]
            while stack:
                item = stack.pop(0)
                if item.type == 'union_type':
                    stack[:0] = [x for x in item.named_children if x.type not in COMMENTS]
                elif item.type == 'literal_type' and item.named_children and item.named_children[0].type == 'string':
                    members.append(string(item.named_children[0]))
                elif item.type == 'literal_type' and item.named_children and item.named_children[0].type in ('null', 'undefined'):
                    members.append(None)
                else:
                    return None
            return dict(kind='union', values=[m for m in members if m is not None], optional=None in members) \
                if any(isinstance(m, str) for m in members) else None
        if value.type == 'lookup_type' and len(value.named_children) == 2:
            query = value.named_children[0]
            query = query.named_children[0] if query.type == 'parenthesized_type' and query.named_children else query
            if query.type == 'type_query' and query.named_children and query.named_children[0].type == 'identifier':
                return dict(kind='alias', of=text(query.named_children[0], source))
        if value.type == 'type_identifier':
            return dict(kind='alias', of=text(value, source))
        return None

    def container_of(node):
        """The interface, class or object type alias whose own member `node` is."""
        body = node.parent
        holder = body.parent if body is not None else None
        if body is None or holder is None:
            return ''
        if node.type == 'property_signature' and body.type in ('interface_body', 'object_type') \
                and holder.type in ('interface_declaration', 'type_alias_declaration'):
            return text(field(holder, 'name'), source)
        if node.type == 'public_field_definition' and body.type == 'class_body' and holder.type in CLASSES:
            return text(field(holder, 'name'), source)
        return ''

    def typed_field(node, scope):
        container = container_of(node)
        name, annotation = field(node, 'name'), field(node, 'type')
        if not container or name is None or annotation is None or not annotation.named_children:
            return
        declared = type_set(annotation.named_children[0])
        if declared is None:
            return
        nullable = bool(declared.pop('optional', False))
        optional = nullable or any(not child.is_named and child.type == '?' for child in node.children)
        out['typed_fields'].append(dict(container=container, field=text(name, source), file=rel, optional=optional,
                                        **declared, **position(node, source)))

    def typed_object(value, container, owner, scope):
        """The literal values an object typed as `container` (`const x: T = {...}`, `{...} satisfies T`,
        `{...} as T`) gives its fields."""
        found = unwrap(value) if value is not None and value.type != 'satisfies_expression' else value
        found = found.named_children[0] if found is not None and found.type == 'satisfies_expression' and found.named_children else found
        if found is None or found.type != 'object' or not container:
            return
        for item in found.named_children:
            if item.type == 'pair' and field(item, 'key').type == 'property_identifier' and (values := written_of(field(item, 'value'))):
                out['typed_writes'].append(dict(node=owner, function=named_scope(scope), container=container,
                                                field=text(field(item, 'key'), source), file=rel, **values, **position(item, source)))

    def is_exported(node):
        holder = node.parent
        while holder is not None and holder.type in ('lexical_declaration', 'variable_declaration'):
            holder = holder.parent
        return holder is not None and holder.type == 'export_statement'

    def type_name(node):
        """`T` of a type annotation, `satisfies T` or `as T` that names a type, or `NS.T` (a type of an
        imported namespace); '' otherwise."""
        node = node.named_children[0] if node is not None and node.type == 'type_annotation' and node.named_children else node
        if node is not None and node.type == 'nested_type_identifier' and (module := field(node, 'module')) is not None \
                and module.type == 'identifier' and field(node, 'name') is not None:
            return text(module, source) + '.' + text(field(node, 'name'), source)
        return text(node, source) if node is not None and node.type == 'type_identifier' else ''

    def number_context(node):
        child, parent = node, node.parent
        while parent is not None and (parent.type in WRAPPERS or parent.type == 'unary_expression' and operator(parent) == '-'):
            child, parent = parent, parent.parent
        if parent is None:
            return '', None
        valid, value = literal(node, source)
        if not valid or isinstance(value, bool) or not isinstance(value, (int, float)):
            return '', None
        value = -value if child is not node and text(child, source).lstrip('( ').startswith('-') else value
        if parent.type == 'binary_expression' and operator(parent) in EQUALITY | ORDER:
            return 'compare', value
        if parent.type == 'switch_case' and child == field(parent, 'value'):
            return 'case', value
        return '', None

    # ---- names a decision compares with, and the module tables it looks values up in -----------------
    # A comparison with `LIMIT` or `Kind.ACTIVE` and a lookup `LABELS[type]` are recorded by name here;
    # the map folds them to values (`MapHandle.numbers()`, `literals()`, `lookup_keys()`), also through imports.
    def compared_name(operand, owner, scope):
        operand = unwrap(operand)
        if operand is None or operand.type not in ('identifier', 'member_expression'):
            return
        spelled = text(operand, source)
        parts = spelled.split('.')
        if operand.type == 'member_expression' and (len(parts) != 2 or not all(part.isidentifier() for part in parts)):
            return
        if not any(constant_like(part) for part in parts):
            return
        out['compared_names'].append(dict(node=owner, file=rel, name=spelled, function=named_scope(scope),
                                          **position(operand, source)))

    def const_table(value):
        """({key: literal or None}, {key: the literal as the source spells it, None for any other value}, whole) of a
        module-level `const NAME = {...}` (also `as const`/`satisfies`), or None; `whole` is False when the object has a
        member these leave out (a spread, a shorthand, a method, a computed key)."""
        value = unwrap(value)
        if value is None or value.type != 'object':
            return None
        table, written, whole, distinct = {}, {}, True, True
        for pair in value.named_children:
            if pair.type in COMMENTS:
                continue
            key = field(pair, 'key') if pair.type == 'pair' else None
            known, spelled = literal(key, source)
            name = str(spelled) if known else text(key, source) if key is not None and key.type == 'property_identifier' else None
            if name is None:
                whole = False
                continue
            distinct &= name not in table
            item = unwrap(field(pair, 'value'))
            known, found = signed_literal(item, source)
            table[name] = found if known else None
            written[name] = text(item, source) if known else None
        return (table, written, whole, distinct) if table else None

    def option_list(value):
        """({key: label}, {key: the label as the source spells it}) of a module-level `const NAME = [{ value: 'K',
        label: 'L' }, ...]`: every element an object that spells one of OPTION_KEYS and one of OPTION_LABELS as string
        literals (a dropdown's options); None for any other value."""
        value = unwrap(value)
        if value is None or value.type != 'array' or not value.named_children:
            return None
        table, written, complete = {}, {}, True
        for item in value.named_children:
            item = unwrap(item)
            if item is None or item.type != 'object':
                return None
            spelled, properties = {}, []
            for pair in item.named_children:
                if pair.type in COMMENTS:
                    continue
                key = field(pair, 'key') if pair.type == 'pair' else None
                if key is not None and key.type == 'property_identifier':
                    name = text(key, source)
                    properties.append(name)
                    node = unwrap(field(pair, 'value'))
                    known, found = literal(node, source)
                    if known and isinstance(found, str):
                        spelled[name] = found, text(node, source)
                else:
                    complete = False
            key = next((spelled[name][0] for name in OPTION_KEYS if name in spelled), None)
            label = next((spelled[name] for name in OPTION_LABELS if name in spelled), None)
            if key is None or label is None:
                return None
            complete &= key not in table and len(set(properties)) == len(properties)
            complete &= sum(name in OPTION_KEYS for name in properties) == 1
            complete &= sum(name in OPTION_LABELS for name in properties) == 1
            table[key], written[key] = label
        return table, written, complete

    class_fields = {}

    def collection_kind(type_node, value):
        """A mutable JavaScript built-in spelled by a field's type or by its initializer."""
        hint = type_node.named_children[0] if type_node is not None and type_node.named_children else None
        if hint is not None:
            if hint.type == 'array_type':
                return 'array'
            if hint.type == 'object_type':
                return 'record'
            if hint.type == 'generic_type':
                hint = field(hint, 'name')
            return {'Array': 'array', 'Map': 'map', 'Set': 'set', 'Record': 'record'}.get(text(hint, source))
        value = unwrap(value)
        if value is not None:
            if value.type == 'array':
                return 'array'
            if value.type == 'object':
                return 'record'
            if value.type == 'new_expression':
                return {'Map': 'map', 'Set': 'set'}.get(text(field(value, 'constructor'), source))
        return None

    def class_collections(node):
        kinds = {}
        body = field(node, 'body')
        for member in body.named_children if body is not None else ():
            if member.type in ('public_field_definition', 'field_definition'):
                key = field(member, 'name') or field(member, 'property')
                kinds[text(key, source)] = collection_kind(field(member, 'type'), field(member, 'value'))
            if member.type == 'method_definition' and text(field(member, 'name'), source) == 'constructor' \
                    and (constructor := field(member, 'body')) is not None:
                for assign in own_nodes(constructor):
                    left = field(assign, 'left') if assign.type == 'assignment_expression' else None
                    if left is not None and left.type == 'member_expression' and text(field(left, 'object'), source) == 'this':
                        key = text(field(left, 'property'), source)
                        kinds.setdefault(key, collection_kind(None, field(assign, 'right')))
        return kinds

    def mutation_field(node, cls):
        """A direct object field (a method receiver or an indexed container) and its owning class."""
        node = unwrap(node)
        if node is None or node.type != 'member_expression':
            return None
        receiver, key = field(node, 'object'), field(node, 'property')
        if receiver is None or key is None or key.type != 'property_identifier':
            return None
        spelling, name = text(receiver, source), text(key, source)
        parent = node.parent
        owner = ''
        child = node
        while parent is not None:
            if receiver.type == 'identifier' and spelling in statement_names(parent, child):
                break
            if parent.type in FUNCTIONS:
                if receiver.type == 'this' and parent.type != 'arrow_function':
                    if parent.type == 'method_definition' and parent.parent.type == 'class_body':
                        owner = cls
                    break
                if receiver.type == 'identifier':
                    names, mutations = scoped_names(parent)
                    if spelling in mutations:
                        break
                    params = field(parent, 'parameters') or field(parent, 'parameter')
                    if params is not None and spelling in bound_names(params):
                        owner = next((type_name(field(arg, 'type')) for arg in params.named_children
                                      if text(field(arg, 'pattern') or field(arg, 'name'), source) == spelling), '')
                        break
                    if spelling in names or spelling in local_functions(parent):
                        break
            child, parent = parent, parent.parent
        return receiver, name, owner

    def collection_write(node, owner, scope, cls):
        method = None
        target = None
        if node.type == 'call_expression':
            callee = field(node, 'function')
            if callee is not None and callee.type == 'member_expression':
                method = text(field(callee, 'property'), source)
                if method in COLLECTION_MUTATION_NAMES:
                    target = field(callee, 'object')
        elif node.type in ('assignment_expression', 'augmented_assignment_expression', 'update_expression'):
            indexed = field(node, 'left') or field(node, 'argument')
            if indexed is not None and indexed.type == 'subscript_expression':
                target, method = field(indexed, 'object'), 'item assign'
        elif node.type == 'unary_expression' and operator(node) == 'delete':
            indexed = field(node, 'argument')
            if indexed is not None and indexed.type == 'subscript_expression':
                target, method = field(indexed, 'object'), 'item delete'
        found = mutation_field(target, cls)
        if found is None:
            return False
        receiver, name, class_name = found
        local_class = class_name in class_fields
        if local_class and method not in ('item assign', 'item delete') and \
                method not in COLLECTION_MUTATORS.get(class_fields[class_name].get(name), ()):
            return False
        out['assignments'].append(dict(node=owner, file=rel, function=named_scope(scope), field=name,
                                       target=text(target, source), receiver=text(receiver, source),
                                       model=class_name if local_class else None, literal=False, value=None,
                                       operation='inplace', method=method, form='member',
                                       **({'declared_type': class_name} if class_name and not local_class else {}), **statement_arms(node),
                                       **position(node, source)))
        return method == 'item assign'

    def value_reference(node, scope):
        """A function name held in a literal or handed to a call, with any module constant that holds it."""
        child, parent = node, node.parent
        literal = False
        while parent is not None:
            kind = parent.type
            if kind in ('object', 'array'):
                literal = True
            elif kind == 'pair':
                if field(parent, 'value') != child:
                    return None
            elif kind not in ('parenthesized_expression', 'as_expression', 'satisfies_expression', 'non_null_expression'):
                break
            child, parent = parent, parent.parent
        if parent is not None and parent.type == 'arguments' and parent.parent is not None \
                and parent.parent.type in ('call_expression', 'new_expression'):
            return {'usage': 'passed'}
        if not literal:
            return None
        if not scope and parent is not None and parent.type == 'variable_declarator' and field(parent, 'value') == child:
            declaration = parent.parent
            name = field(parent, 'name')
            if name is not None and name.type == 'identifier' and declaration is not None \
                    and field(declaration, 'kind') is not None and field(declaration, 'kind').type == 'const':
                return {'holder': text(name, source)}
        return {}

    def visit(node, scope='', cls='', parameters=(), shadows=frozenset(), local_shadows=frozenset(), this_holder=None):
        if node.id in signatures:
            return
        if node.type in ('import_statement', 'export_statement'):
            imports(node, scope)
        if node.type in TYPE_DECLARATIONS and not scope and field(node, 'name') is not None:
            # the file declares a type of this name: its typed objects are of its own type (`MapHandle.ts_type_files`)
            out['type_names'].append(dict(name=text(field(node, 'name'), source), file=rel, line=node.start_point.row + 1))
        if node.type in FUNCTIONS | CLASSES:
            name = name_of(node)
            qual = scope + ('.' if scope else '') + name
            declared_qual = qual
            if qual in used:
                qual += '@' + str(node.start_point.row + 1)
            used.add(qual)
            is_class = node.type in CLASSES
            if is_class:
                class_fields.setdefault(qual, class_collections(node))
            params = field(node, 'parameters')
            arg_names = []
            if params:
                for arg in params.named_children:
                    pattern = field(arg, 'pattern') or field(arg, 'name') or arg
                    if pattern.type == 'identifier':
                        arg_names.append(text(pattern, source))
            elif (arg := field(node, 'parameter')) is not None:
                arg_names.append(text(arg, source))
            # A destructured parameter (`run({ logger })`) hides an outer name as a plain parameter does (K5-0).
            destructured = set().union(*(bound_names(arg) for arg in params.named_children)) - set(arg_names) if params else set()
            own_names, mutations = scoped_names(node)
            functions = local_functions(node)
            own_shadows = own_names | mutations | destructured | ((set(parameters) | set(shadows)) - functions - {name})
            own_locals = local_shadows | own_names | destructured | set(arg_names) | functions
            body = field(node, 'body')
            header = source[node.start_byte:(body.start_byte if body else node.end_byte)].decode('utf-8')
            # the return type the function declares (`: Project[]`), as written on one line: a `same` copy names it
            returned = field(node, 'return_type') if not is_class else None
            returns = dict(returns=' '.join(text(returned, source).removeprefix(':').split())) if returned is not None else {}
            row = dict(qual=qual, kind=('interface' if node.type == 'interface_declaration' else 'enum' if node.type == 'enum_declaration' else 'class') if is_class else 'method' if cls else 'function',
                       cls=cls, line=node.start_point.row + 1, end=node.end_point.row + 1,
                       sig=header, doc='', fp=fingerprint(node, source, name),
                       shape=[] if name.startswith('<anonymous') or is_class or body is None
                       else kinds_shape(own_kinds(body))[:SHAPE_K],
                       size=node.descendant_count, raw=dict(name=name, scope=scope, declared_qual=declared_qual, parameters=arg_names,
                       shadows=sorted(own_shadows), declaration_kind=node.type, **holder_of(node), **returns),
                       column=position(node, source)['column'], end_column=position(node, source)['end_column'])
            raw = row['raw']
            if raw['holder']:
                modifiers = node.parent.children if node.parent.type in FIELD_KEYS else node.children
                raw['static_member'] = any(child.type == 'static' for child in modifiers)
                raw['accessor'] = any(child.type in ('get', 'set') for child in node.children)
            if is_class and not scope:
                heritage = next((child for child in node.named_children if child.type == 'class_heritage'), None)
                base = heritage.named_children[0] if heritage is not None and heritage.named_children else None
                if base is not None and base.type == 'extends_clause':
                    base = field(base, 'value')
                if base is not None and base.type == 'identifier':
                    raw['extends'] = text(base, source)
            if node.type != 'arrow_function' or raw.get('holder_kind') == 'class':
                this_holder = (raw['holder'], raw['static_member']) if raw['holder'] and scope in ('', raw['holder']) else None
            if node.id in overloads:
                row['raw']['overload_of'] = overloads[node.id]
            if object_member(node) is not None and field(node, 'name') is not None:
                row['raw']['lexical_name'] = text(field(node, 'name'), source)
            if not scope and name.startswith('<anonymous') and (registered := registration(node)) is not None:
                row['raw']['callback'] = registered     # a module-level callback: how its module registers it
            out['nodes'].append(row)
            if linked is not None and not is_class:
                linked[node.id] = row
            container = node.parent
            while container and container.type in ('variable_declarator','lexical_declaration','variable_declaration','parenthesized_expression'):
                container = container.parent
            if container and container.type == 'export_statement':
                exported = 'default' if 'default' in text(container, source).split()[:3] else name
                out['exports'][exported] = qual
            if not is_class:
                out['bound'].append(name)
            for child in node.named_children:
                if child is not field(node, 'name'):
                    visit(child, qual, qual if is_class else cls, tuple(arg_names), frozenset(own_shadows),
                          own_locals, this_holder)
            return
        owner = module + (':' + scope if scope else '')
        if node.type == 'variable_declarator':
            name_node, value = field(node, 'name'), field(node, 'value')
            name = text(name_node, source)
            valid, number = signed_literal(value, source)
            if valid and name.isupper() and name.replace('_','').isalnum():
                qual = scope + ('.' if scope else '') + name
                at = position(node,source)
                out['nodes'].append(dict(qual=qual,kind='const',cls=cls,line=at['line'],end=at['end_line'],
                    column=at['column'],end_column=at['end_column'],sig=text(value,source),doc='',
                    fp=fingerprint(value,source),shape=[],size=0,raw=dict(name=name,scope=scope)))
                out['keys'].append(('constant',name,at['line'],scope))
        if node.type == 'variable_declarator' and not scope and field(node, 'name') is not None \
                and field(node, 'name').type == 'identifier' and (declared := declared_set(field(node, 'value'))):
            kind, values, members = declared
            out['value_sets'].append(dict(name=text(field(node, 'name'), source), kind=kind, values=values, members=members,
                                          file=rel, exported=is_exported(node), **position(node, source)))
        if node.type == 'type_alias_declaration' and not scope and (declared := type_set(field(node, 'value'))):
            out['value_sets'].append(dict(name=text(field(node, 'name'), source), file=rel, exported=is_exported(node),
                                          **declared, **position(node, source)))
        if node.type in ('property_signature', 'public_field_definition'):
            typed_field(node, scope)
        if node.type == 'public_field_definition' and field(node, 'value') is not None and container_of(node) \
                and field(node, 'name') is not None and (values := written_of(field(node, 'value'))):
            out['typed_writes'].append(dict(node=owner, function=named_scope(scope), container=container_of(node),
                                            field=text(field(node, 'name'), source), file=rel, **values, **position(node, source)))
        if node.type == 'variable_declarator' and (container := type_name(field(node, 'type'))):
            typed_object(field(node, 'value'), container, owner, scope)
        if node.type in ('satisfies_expression', 'as_expression') and len(node.named_children) == 2:
            typed_object(node.named_children[0], type_name(node.named_children[1]), owner, scope)
        if node.type == 'assignment_expression' and cls and (left := field(node, 'left')) is not None \
                and left.type == 'member_expression' and field(left, 'object') is not None and field(left, 'object').type == 'this' \
                and (values := written_of(field(node, 'right'))):
            out['typed_writes'].append(dict(node=owner, function=named_scope(scope), container=cls.rpartition('.')[2],
                                            field=text(field(left, 'property'), source), file=rel, **values, **position(node, source)))
        if node.type == 'catch_clause':
            catch(node, owner, scope, shadows)
        if node.type == 'binary_expression' and operator(node) in EQUALITY | ORDER:
            for side in ('left', 'right'):
                compared_name(field(node, side), owner, scope)
        elif node.type == 'switch_case' and field(node, 'value') is not None:
            compared_name(field(node, 'value'), owner, scope)
        elif node.type == 'subscript_expression':
            table, index = unwrap(field(node, 'object')), unwrap(field(node, 'index'))
            if table is not None and table.type == 'identifier' and constant_like(text(table, source)) \
                    and index is not None and not literal(index, source)[0]:
                out['table_lookups'].append(dict(node=owner, file=rel, name=text(table, source),
                                                 function=named_scope(scope), **position(node, source)))
        if node.type == 'variable_declarator' and not scope and field(node, 'name') is not None \
                and field(node, 'name').type == 'identifier' and (held := module_object(field(node, 'value'))):
            out['module_objects'].append(dict(name=text(field(node, 'name'), source), file=rel, **held, **position(node, source)))
        if node.type == 'variable_declarator' and not scope and field(node, 'name') is not None \
                and field(node, 'name').type == 'identifier' and (table := const_table(field(node, 'value'))) is not None:
            out['const_tables'].append(dict(name=text(field(node, 'name'), source), file=rel, values=table[0],
                                            written=table[1], whole=table[2], review_whole=table[2] and table[3],
                                            **position(node, source)))
        if node.type == 'variable_declarator' and not scope and field(node, 'name') is not None \
                and field(node, 'name').type == 'identifier' and (table := option_list(field(node, 'value'))):
            out['option_lists'].append(dict(name=text(field(node, 'name'), source), file=rel, values=table[0],
                                            written=table[1], review_whole=table[2], **position(node, source)))
        if node.type == 'number' and (found := number_context(node))[0]:
            out['numbers'].append(dict(node=owner, file=rel, value=found[1], context=found[0],
                                       function=named_scope(scope), **position(node, source)))
        elif node.type == 'string' and (context := literal_context(node)):
            valid, value = literal(node, source)
            if valid and isinstance(value, str):
                declared = {}
                if context == 'union':          # the type alias a union member belongs to: type X = 'a' | 'b'
                    holder = node.parent
                    while holder is not None and holder.type not in ('type_alias_declaration', 'program'):
                        holder = holder.parent
                    if holder is not None and holder.type == 'type_alias_declaration' and field(holder, 'name') is not None:
                        declared = {'declaration': text(field(holder, 'name'), source)}
                out['literals'].append(dict(node=owner, file=rel, value=value, context=context,
                                            function=named_scope(scope), **declared, **position(node, source)))
        if node.type == 'call_expression':
            prisma_call(node, owner, scope)
            if node.parent.type == 'await_expression' and not out.get('parse_error'):
                callee = field(node, 'function')
                if text(callee, source) == 'Promise.all' and 'Promise' not in shadows and 'Promise' not in local_shadows:
                    if dispatch := registry_count_sites(node):
                        out.setdefault('prisma_delete_dispatches', []).append(dict(dispatch, node=owner))
                elif callee is not None and callee.type == 'identifier' and (guard := transaction_guard(node)):
                    out.setdefault('prisma_delete_guards', []).append(guard)
        if node.type in ('call_expression', 'new_expression'):
            callee = field(node, 'function') or field(node, 'constructor')
            spelling = text(callee, source)
            args = field(node, 'arguments')
            if spelling in ('require', 'import'):
                first = args.named_children[0] if args and args.named_children else None
                add_dep(node, string(first), kind='dynamic', scope=scope)
            call = dict(node=owner, file=rel, text=spelling, candidate=spelling, scope=scope,
                        parameters=list(parameters), shadows=sorted(shadows), resolved=None,
                        positional_arg_count=len(args.named_children) if args else 0, keyword_count=0,
                        boolop_or_nonfinal=False, **position(node, source))
            if args is not None:
                direct = {text(value, source) for arg in args.named_children
                          if (value := unwrap(arg)) is not None and value.type == 'identifier'} - local_shadows
                if direct:
                    call['direct_arguments'] = direct
            if not callee or callee.type != 'identifier' or node.type == 'new_expression':
                call['reason'] = 'member/computed/constructor dispatch requires semantic context'
            elif spelling in parameters or spelling in shadows:
                call['reason'] = 'callee is a parameter or local value; runtime target is unknown'
            if callee and callee.type == 'member_expression':
                obj, prop = field(callee,'object'), field(callee,'property')
                if obj and prop and obj.type == 'identifier' and prop.type == 'property_identifier':
                    receiver = text(obj, source)
                    call['namespace_candidate'] = [receiver, text(prop, source)]
                    call['member_hidden'] = receiver in local_shadows
                elif obj and prop and obj.type == 'this' and prop.type == 'property_identifier' and this_holder:
                    call['this_holder'] = this_holder
            out['syntax_calls'].append(call)
        item_write = collection_write(node, owner, scope, cls)
        if not item_write and node.type in ('assignment_expression', 'augmented_assignment_expression', 'update_expression', 'variable_declarator', 'pair', 'public_field_definition'):
            target = field(node, 'left') or field(node, 'argument') or field(node, 'name') or field(node, 'key')
            value = field(node, 'right') or field(node, 'value')
            if target:
                known, val = literal(value, source)
                if not known and node.type == 'variable_declarator' and not scope and target.type == 'identifier':
                    # a module constant's negative number (`-1`, Z-9) or array (`[0, 5, 50] as const`)
                    known, val = signed_literal(value, source) if negative(value) else literal_array(value, source)
                key = key_of(target)
                if node.type in ('pair', 'public_field_definition'):
                    key = text(target, source) if target.type in ('property_identifier','identifier') else string(target)
                form = ('member' if target.type in ('member_expression', 'subscript_expression') else
                        'pair' if node.type == 'pair' else 'class-field' if node.type == 'public_field_definition' else
                        'declarator' if node.type == 'variable_declarator' else 'identifier')
                assignment = dict(node=owner, file=rel, target=text(target, source), field=key or '',
                    value=val, literal=known, operation='write', form=form,
                    binding_mutation=node.type in ('assignment_expression','augmented_assignment_expression','update_expression') and target.type=='identifier', **position(node, source))
                if form == 'declarator' and not scope and target.type == 'identifier' \
                        and (kind := field(node.parent, 'kind')) is not None and kind.type == 'const':
                    holder = node.parent.parent
                    if holder.type == 'program':
                        assignment['module_const'] = 'local'
                    elif holder.type == 'export_statement' and holder.parent.type == 'program':
                        assignment['module_const'] = 'exported'
                if assignment['binding_mutation'] and assignment['target'] in local_shadows:
                    assignment['local_binding_mutation'] = True
                if form == 'member' and (receiver := field(target, 'object')) is not None:
                    if this_holder and unwrap(receiver, await_result=False).type == 'this':
                        assignment['member_mutation'] = [this_holder[0], key or '']
                        if key and cls and this_holder == (cls, False):
                            assignment.update(model=cls, receiver='this', function=named_scope(scope),
                                              **statement_arms(node))
                            if node.type == 'assignment_expression':
                                assignment['literal'], assignment['value'] = signed_literal(unwrap(value), source)
                            else:
                                assignment.update(literal=False, value=None)
                    elif receiver.type == 'identifier' and text(receiver, source) not in local_shadows:
                        assignment['member_mutation'] = [text(receiver, source), key or '']
                out['assignments'].append(assignment)
                if key:
                    out['keys'].append(('field', key, node.start_point.row + 1, scope))
        if node.type in ('jsx_self_closing_element','jsx_opening_element'):
            name = text(field(node,'name'),source)
            if name and name[0].isupper():
                reason = '' if name.isidentifier() and name not in shadows and name not in parameters else \
                    'JSX component has no direct lexical binding'
                out['syntax_calls'].append(dict(node=owner,file=rel,text=name,candidate=name,scope=scope,
                    parameters=list(parameters),resolved=None,kind='jsx-element',reason=reason,
                    **position(node,source)))
        if node.type in ('identifier', 'shorthand_property_identifier'):
            name = text(node, source)
            if name not in parameters and name not in shadows and (reference := value_reference(node, scope)) is not None:
                out['value_refs'].append(dict(node=owner, file=rel, text=name, scope=scope,
                                              **reference, **position(node, source)))
        if node.type in ('member_expression', 'subscript_expression'):
            parent = node.parent
            written = parent and parent.type == 'assignment_expression' and field(parent, 'left') == node
            if not written:
                key = key_of(node)
                row = dict(node=owner, file=rel, text=text(node, source), field=key or '',
                           kind='read', resolved=None, **position(node, source))
                if key is None:
                    row['reason'] = 'computed property name is unknown'
                out['symbol_reads'].append(row)
                if key:
                    out['keys'].append(('field', key, node.start_point.row + 1, scope))
        children = node.named_children
        if language != 'javascript' and node.type in OVERLOAD_CONTAINERS:
            record_overloads(children)
        for child in children:
            blocked = statement_names(node, child)
            visit(child, scope, cls, parameters, shadows | blocked, local_shadows | blocked, this_holder)

    for node in tree.root_node.named_children:
        declaration = field(node, 'declaration') if node.type == 'export_statement' else node
        if declaration is not None and declaration.type in CLASSES and field(declaration, 'name') is not None:
            class_fields[name_of(declaration)] = class_collections(declaration)
    module_raisers = raising_helpers()
    names, mutations = scoped_names(tree.root_node)
    visit(tree.root_node, shadows=frozenset(names | mutations))
    catches = [row for row in out['handlers'] if row['non_raising']]
    if catches and not tree.root_node.has_error:
        entry = next(module_statements(tree.root_node), None)
        hidden = module_binds_global_this(tree.root_node, source)
        for row in catches:
            row.update(module_byte=entry.start_byte if entry is not None else None, global_this_bound=hidden)
    out['bindings'] = [row for row in out['dependencies'] if row.get('alias') and row['kind'] == 'import']
    possible_objects = {row['name'] for row in out['value_sets'] if row['kind'] == 'const-object'}
    possible_objects.update(row['alias'] for row in out['bindings'] if row['name'] not in ('default', '*'))
    for call in out['syntax_calls']:
        if arguments := possible_objects.intersection(call.pop('direct_arguments', ())):
            call['direct_arguments'] = sorted(arguments)
    if 'prisma_delete_dispatches' in out and ('Promise' in local_functions(tree.root_node) or
            any(row['alias'] == 'Promise' for row in out['bindings'])):
        del out['prisma_delete_dispatches']
    if class_fields:
        out['collection_fields'] = class_fields
    if b'flowguard:' in data:
        from flowguard.intent.anchor_syntax import foreign_owners
        out.update(foreign_owners(source.decode('utf-8'), module, rel, is_test=is_test, functions=out['nodes']))
        if linked is not None and not tree.root_node.has_error:
            pointers = list(_rule_pointers(tree, source, rel, linked, is_test))
            if pointers:
                from flowguard.intent.anchor_syntax import check_pointer_names
                from flowguard.intent.sources import _ecma_declarations
                for link in pointers:
                    name = link['name']
                    if name and '.' not in name and _ecma_declarations(tree, source, name, type_aliases=False):
                        link['problem'] = 'name is also assigned in this module'
                out['rule_pointers'] = pointers
                check_pointer_names(out, rel)
    return out


def ecma_coverage_keys(parsed, line, end_line, *, column=None, end_column=None):
    """Return exact-syntax and simple local-rename keys of a uniquely mapped function.

    The exact-syntax key preserves the parsed structure and token spelling
    except for comments and proven ECMAScript Number spellings. A local key
    is available only for one plainly bound const with straightforward reads.
    Pass the existing reader's parsed (source, tree) to reuse it across anchors.
    """
    source, tree = parsed
    if tree.root_node.has_error:
        return None
    function = _coverage_function(source, tree.root_node, line, end_line, column, end_column)
    if function is None:
        return None
    positions = _coverage_local_reads(function, source)
    exact = _coverage_syntax(function, source)
    return exact, _coverage_syntax(function, source, positions) if positions else None


def module_reads(function, source):
    """Names read outside local scopes. Property names and shadowed declarations are not module reads."""
    local, reads = {}, []
    for node in walk(function):
        if node.type in FUNCTIONS:
            binding = node.child_by_field_name('parameters') or node.child_by_field_name('parameter')
            scope = node
        elif node.type == 'catch_clause':
            binding, scope = node.child_by_field_name('parameter'), node
        elif node.type == 'variable_declarator':
            binding = node.child_by_field_name('name')
            scope = node.parent.parent
            if node.parent.type == 'variable_declaration':
                while scope.type not in FUNCTIONS:
                    scope = scope.parent
        else:
            if node.type in ('identifier', 'shorthand_property_identifier') and node != function.child_by_field_name('name'):
                reads.append((text(node, source), node.start_byte))
            continue
        for name in _bound_names(binding, source):
            local.setdefault(name, []).append((scope.start_byte, scope.end_byte))
    return {name for name, pos in reads if not any(start <= pos < end for start, end in local.get(name, ()))}


def _coverage_function(source, root, line, end_line, column, end_column):
    selected = None
    pending = [root]
    while pending:
        node = pending.pop()
        start, end = node.start_point.row + 1, node.end_point.row + 1
        if not (start <= line <= end_line <= end):
            continue
        pending.extend(node.named_children)
        if (start, end) != (line, end_line) or node.type not in FUNCTIONS or not node.child_by_field_name('body'):
            continue
        location = position(node, source)
        if column is not None and location['column'] != column:
            continue
        if end_column is not None and location['end_column'] != end_column:
            continue
        if selected is not None:
            return None
        selected = node
    return selected


def _coverage_syntax(function, source, local=()):
    """Keep tree boundaries too, because equal token streams can parse differently."""
    parts, pending = [], [function]
    while pending:
        node = pending.pop()
        if node is None:
            parts.append(None)
        elif node.type in COMMENTS:
            continue
        elif node.children:
            parts.append((node.type,))
            pending.append(None)
            pending.extend(reversed(node.children))
        elif node.id in local:
            parts.append(('local const',))
        else:
            token = text(node, source)
            if node.type == 'number':
                valid, number = scalar_literal(token)
                if valid:
                    parts.append(('Number value', float(number).hex()))
                    continue
            parts.append((node.type, token))
    return tuple(parts)


_COVERAGE_VALUE_PARENTS = {'arguments', 'array', 'binary_expression', 'parenthesized_expression',
                           'return_statement', 'spread_element', 'subscript_expression', 'ternary_expression',
                           'unary_expression'}
_COVERAGE_VALUE_FIELDS = {'member_expression': 'object', 'pair': 'value'}
_COVERAGE_SHORTHANDS = {'shorthand_property_identifier', 'shorthand_property_identifier_pattern'}
_COVERAGE_NESTED_SCOPES = FUNCTIONS | CLASSES | {'class'}


def _coverage_local_reads(function, source):
    """Identify one top-level const declaration and its proven local reads."""
    body = function.child_by_field_name('body')
    if body.type != 'statement_block':
        return ()
    declarations = [stmt for stmt in body.named_children if stmt.type == 'lexical_declaration'
                    and any(part.type == 'const' for part in stmt.children)]
    if len(declarations) != 1:
        return ()
    statement = declarations[0]
    declarators = [part for part in statement.named_children if part.type == 'variable_declarator']
    if len(declarators) != 1:
        return ()
    binding = declarators[0].child_by_field_name('name')
    if (binding is None or binding.type != 'identifier'
            or declarators[0].child_by_field_name('value') is None):
        return ()

    name = text(binding, source)
    positions = {binding.id}
    for node in walk(function):
        if node.type == 'with_statement' or node != function and node.type in _COVERAGE_NESTED_SCOPES:
            return ()
        if node.type != 'identifier' and node.type not in _COVERAGE_SHORTHANDS:
            continue
        spelling = text(node, source)
        if '\\' in spelling or spelling == 'eval':
            return ()
        if spelling != name or node == binding:
            continue
        if node.type != 'identifier' or node.start_byte < statement.end_byte or not _coverage_value_read(node):
            return ()
        positions.add(node.id)
    return positions


def _coverage_value_read(node):
    parent = node.parent
    if parent.type in _COVERAGE_VALUE_PARENTS:
        return True
    field = _COVERAGE_VALUE_FIELDS.get(parent.type)
    return field is not None and parent.child_by_field_name(field) == node
