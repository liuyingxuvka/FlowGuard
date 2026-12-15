"""Conservative static return analysis for the synthetic census. Never evaluate TS."""
from itertools import product

from flowguard.structure.readers.common import text
from flowguard.structure.readers.ecma import COMMENTS, FUNCTIONS, CLASSES, operator, value_of, own_nodes

YES = frozenset({'bare', 'explicit', 'void', 'optional_chain', 'optional_member',
                 'optional_parameter', 'fallthrough'})
UNKNOWN = 'unknown'
NEXT = 'next'
VALUE = 'value'
NULL = 'null'
THROW = 'throw'
TYPE_LAYERS = {'type_annotation', 'parenthesized_type', 'union_type', 'literal_type'}
IGNORABLE = {'function_declaration', 'generator_function_declaration', 'empty_statement',
             'interface_declaration', 'type_alias_declaration', 'debugger_statement'}


def field(node, key):
    return node.child_by_field_name(key) if node else None


def parts(node):
    return [n for n in node.named_children if n.type not in COMMENTS] if node else []


def unwrapped(node):
    while node and node.type in {'parenthesized_expression', 'as_expression',
                                 'satisfies_expression', 'non_null_expression', 'type_assertion'}:
        values = parts(node)
        node = values[-1 if node.type == 'type_assertion' else 0] if values else None
    return node


def has_type(node, *names):
    if not node:
        return False
    return node.type in names or (node.type in TYPE_LAYERS and any(has_type(n, *names) for n in parts(node)))


def singleton(node):
    while node and node.type in {'type_annotation', 'parenthesized_type'}:
        children = parts(node)
        node = children[0] if len(children) == 1 else None
    return node


def literal_result(node):
    if not node:
        return None
    if node.type in {'number', 'true', 'false', 'string', 'regex', 'template_string',
                     'arrow_function', 'function_expression', 'array', 'object', 'class'}:
        return VALUE
    if node.type == 'null':
        return NULL
    return None


def has_question(node):
    return any(x.type == '?' for x in node.children)


def shadow(source, function):
    """Resolve a single local immutable literal, otherwise flag any possible rebinding."""
    if b'undefined' not in source and b'\\u' not in source:
        return None
    def matches(binding):
        return binding and (text(binding, source) == 'undefined' or '\\u' in text(binding, source)
                            or binding.type in {'object_pattern', 'array_pattern'}
                            and 'undefined' in text(binding, source))
    inner = True
    cursor = function
    while cursor:
        if cursor.type in FUNCTIONS | {'program'}:
            if matches(field(cursor, 'name')):
                return UNKNOWN
            for param in parts(field(cursor, 'parameters')) + [field(cursor, 'parameter')]:
                if matches(field(param, 'pattern') or param):
                    return UNKNOWN
            for item in own_nodes(cursor):
                if item.type in {'variable_declarator', 'function_declaration', 'class_declaration',
                                 'import_specifier', 'catch_clause'}:
                    name = field(item, 'alias') or field(item, 'name') or field(item, 'parameter')
                    if matches(name):
                        if (inner and item.type == 'variable_declarator'
                                and item.parent.parent == field(function, 'body')
                                and text(field(item.parent, 'kind'), source) == 'const'
                                and parts(field(function, 'body'))[0] == item.parent):
                            return literal_result(unwrapped(field(item, 'value'))) or UNKNOWN
                        return UNKNOWN
                if item.type in {'import_clause', 'namespace_import'} and any(
                        n.type == 'identifier' and matches(n) for n in parts(item)):
                    return UNKNOWN
            inner = False
        cursor = cursor.parent
    return None


class Analyze:
    def __init__(self, source, fn):
        self.source = source
        self.fn = fn
        self.undefined = shadow(source, fn)
        self.params = {}
        self.bools = {}
        self.constants = {}
        self.unsafe = False
        for param in parts(field(fn, 'parameters')):
            name = field(param, 'pattern')
            if not name or name.type not in {'identifier', 'undefined'}:
                continue
            key = text(name, source)
            typ = singleton(field(param, 'type'))
            optional = param.type == 'optional_parameter' and not field(param, 'value')
            self.params[key] = (optional, typ)
            if text(typ, source) == 'boolean':
                self.bools[key] = (True, False, None) if optional else (True, False)
        for item in own_nodes(fn):
            if item.type in {'assignment_expression', 'augmented_assignment_expression', 'update_expression'}:
                self.unsafe = True
            if item.type == 'variable_declarator':
                name = text(field(item, 'name'), source)
                if name in self.params:
                    self.unsafe = True
                if (item.parent.parent == field(fn, 'body') and text(field(item.parent, 'kind'), source) == 'const'
                        and (value := literal_result(unwrapped(field(item, 'value'))))):
                    self.constants[name] = value
        self.state = {}

    def truth(self, node):
        node = unwrapped(node)
        if node is None:
            return None
        if node.type in {'true', 'false', 'null'}:
            return node.type == 'true'
        if node.type == 'identifier' and (name := text(node, self.source)) in self.state:
            return bool(self.state[name])
        if node.type == 'unary_expression' and operator(node) == '!':
            value = self.truth(field(node, 'argument'))
            return None if value is None else not value
        return None

    def expression(self, node):
        node = unwrapped(node)
        if node is None:
            return {UNKNOWN}
        kind = node.type
        if literal := literal_result(node):
            return {literal}
        if kind in {'undefined', 'identifier'}:
            name = text(node, self.source)
            if name == 'undefined':
                return {self.undefined or 'explicit'}
            if name in self.constants:
                return {self.constants[name]}
            if name in self.params:
                optional, typ = self.params[name]
                if name in self.state:
                    return {'optional_parameter'} if self.state[name] is None else {VALUE}
                if optional or has_type(typ, 'undefined'):
                    return {'optional_parameter', VALUE}
                if text(typ, self.source) in {'boolean', 'number', 'string', 'bigint'}:
                    return {VALUE}
            return {UNKNOWN}
        if kind == 'unary_expression':
            if operator(node) == 'void':
                operand = unwrapped(field(node, 'argument'))
                if literal_result(operand) or (operand and operand.type == 'identifier'
                                              and text(operand, self.source) in self.params):
                    return {'void'}
                return {UNKNOWN}
            if operator(node) in {'!', '~', '-', '+', 'typeof', 'delete'}:
                return {VALUE}
        if kind == 'ternary_expression':
            return self.branch(node, self.expression)
        if kind == 'binary_expression':
            op = operator(node)
            if op == '??':
                # Coalescing consumes an optional input. It cannot yield undefined if its fallback is defined.
                fallback = self.expression(field(node, 'right'))
                if fallback <= {VALUE, NULL}:
                    return {VALUE} | fallback
                lhs = self.expression(field(node, 'left'))
                return (lhs - YES - {NULL}) | (fallback if lhs & (YES | {NULL}) else set())
            if op in ('&&', '||'):
                lhs = self.truth(field(node, 'left'))
                if lhs is None:
                    return {UNKNOWN}
                return self.expression(field(node, 'right' if lhs == (op == '&&') else 'left'))
            return {VALUE}
        if kind in {'member_expression', 'subscript_expression', 'call_expression'}:
            return self.member(node)
        return {UNKNOWN}

    def member(self, node):
        cursor, chain = node, []
        while cursor and cursor.type in {'member_expression', 'subscript_expression', 'call_expression'}:
            chain.append(cursor)
            cursor = field(cursor, 'object') or field(cursor, 'function')
        base = unwrapped(cursor)
        if base is None:
            return {UNKNOWN}
        first = chain[-1]
        optional_chain = bool(field(first, 'optional_chain'))
        name = text(field(first, 'property'), self.source)
        if base.type == 'object' and len(chain) == 1:
            members = parts(base)
            if all(m.type == 'pair' and field(m, 'key').type == 'property_identifier' for m in members):
                for pair in reversed(members):
                    if text(field(pair, 'key'), self.source) == name:
                        return self.expression(field(pair, 'value'))
            return {UNKNOWN}
        if base.type != 'identifier':
            return {UNKNOWN}
        key = text(base, self.source)
        if key not in self.params:
            return {UNKNOWN}
        maybe, typ = self.params[key]
        possible = set()
        for link in reversed(chain):
            if field(link, 'optional_chain') and (maybe or has_type(typ, 'undefined', 'null')):
                possible.add('optional_chain')
            elif maybe and not field(link, 'optional_chain'):
                possible.add(THROW)
            if not typ or typ.type != 'object_type' or link.type != 'member_expression':
                return possible | {UNKNOWN}
            properties = [n for n in parts(typ) if n.type == 'property_signature'
                          and text(field(n, 'name'), self.source) == text(field(link, 'property'), self.source)]
            if len(properties) != 1:
                return possible | {UNKNOWN}
            prop = properties[0]
            typ = singleton(field(prop, 'type'))
            maybe = has_question(prop) or has_type(typ, 'undefined')
        if maybe:
            possible.add('optional_member')
        if not maybe and text(typ, self.source) not in {'boolean', 'number', 'string', 'bigint'}:
            possible.add(UNKNOWN)
        return possible | {VALUE}

    def branch(self, node, visit):
        condition = self.truth(field(node, 'condition'))
        if condition is not None:
            return visit(field(node, 'consequence' if condition else 'alternative'))
        a = visit(field(node, 'consequence'))
        b = visit(field(node, 'alternative'))
        # Unknown branch feasibility cannot establish an existential positive alone.
        return a if a == b else {UNKNOWN}

    def statement(self, node):
        if node is None:
            return {NEXT}
        kind = node.type
        if kind in IGNORABLE:
            return {NEXT}
        if kind in {'lexical_declaration', 'variable_declaration'}:
            for decl in parts(node):
                value = unwrapped(field(decl, 'value'))
                if value and not literal_result(value):
                    return {UNKNOWN}
            return {NEXT}
        if kind in {'statement_block', 'else_clause'}:
            result = {NEXT}
            for item in parts(node):
                if NEXT not in result:
                    break
                result = (result - {NEXT}) | self.statement(item)
            return result
        if kind == 'throw_statement':
            return {THROW}
        if kind == 'return_statement':
            value = value_of(node)
            return self.expression(value) if value else {'bare'}
        if kind == 'if_statement':
            return self.branch(node, self.statement)
        if kind == 'try_statement':
            result = self.statement(field(node, 'body'))
            if (handler := field(node, 'handler')) and THROW in result:
                result = (result - {THROW}) | self.statement(field(handler, 'body'))
            if (last := field(node, 'finalizer')):
                final = self.statement(field(last, 'body'))
                # Unknown statements may not terminate. Do not claim a final result in that case.
                if UNKNOWN in result:
                    return {UNKNOWN}
                result = ((result if NEXT in final else set()) | (final - {NEXT}))
            return result
        return {UNKNOWN}

    def run(self):
        body = field(self.fn, 'body')
        if not body or self.unsafe:
            return {UNKNOWN}
        if len(self.bools) > 5:
            self.bools = {}
        result = set()
        for values in product(*self.bools.values()):
            self.state = dict(zip(self.bools, values))
            current = self.statement(body) if body.type == 'statement_block' else self.expression(body)
            result.update(current - {NEXT})
            if NEXT in current:
                result.add('fallthrough')
        return result
