"""Vitest records real primitive calls; after tests, Python judges source-only sealed comparisons.

The Vite transform never imports baseline or copy modules. Python reads their source with the existing
reader, passes extracted functions to a separate Node vm, and reports through the shared signals owner.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import re
import shutil
import sys
import time
from pathlib import Path

from .config import INIT_MARK, NPM_PACKAGE_PROBE, RECORDED_PYTHON

ADAPTER = Path(__file__).resolve().parents[1] / 'adapters' / 'vitest'
LIMIT = 64                                       # same-name inputs, after the real tests
_NON_JSON_OBSERVATION = 'only JSON data arguments and results are recorded'
STRING_CONTEXTS = frozenset({'compare', 'case', 'member', 'set'})
WRAPPABLE = ('function_declaration', 'generator_function_declaration')
FUNCTION_VALUES = ('arrow_function', 'function_expression', 'function', 'generator_function')
MEMBER_CALL = '__flowguard_member'
MODULE_FUNCTIONS = ('only module-level functions and the functions a module-level const object literal holds '
                    'are observed; this function is not wrapped')


# ---- prepare ----------------------------------------------------------------------------------------

def _ecma(rel):
    from ..structure.readers.registry import ECMA, language_for
    return language_for(rel) in ECMA


def _differs(cfg, commit):
    """The files the working tree changed against the baseline commit, untracked ones included (none in
    node_modules)."""
    import os
    from ..map.common import git_run
    changed = git_run(cfg.root, 'diff', '--name-only', '-z', '--relative', commit).stdout
    added = git_run(cfg.root, 'ls-files', '--others', '--exclude-standard', '-z').stdout
    return sorted({os.fsdecode(value) for value in (changed + added).split(b'\0') if value and b'node_modules/' not in value})


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _reach_context(cfg):
    """A complete observation names the code under test, even when the comparison uses an older task start."""
    from ..map.common import git_common_directory, git_head
    from . import ledger
    digest = ledger.reach_digest(cfg)
    if digest is None:
        return {}
    return dict(ledger=digest, commit=git_head(cfg.root) if git_common_directory(cfg.root) is not None else None)


def _key(cfg, commit, changed, kind, *, paths=None, retired=(), reach=None):
    """The plan's fingerprint; `kind` is part of it, as the plan's title says whether its commit is a recorded
    task start or HEAD, and so are rules.toml and known.toml, whose entries the plan keeps with their sites
    resolved. The modules of the records the plan keeps by their fields (`health.Issue`, `sources.Known`) are part of
    it too: a plan cached before one of them changed would rebuild records of fields that are no longer theirs.
    Retired comment and declared-site findings are part of the key even without a changed TS/JS file.
    The ledger's scope and mapped inventory can change independently of the diff. Without a diff, two concurrent
    runs must still lease different plans if their handler sources differ."""
    from ..map.common import content_digest
    from ..map.inventory import list_files
    from ..structure.store import mapped, reader_digest
    from . import anchors, config, health, ledger, owners, sources
    from .sources import CATALOG_FILES
    analysis = (anchors, config, health, ledger, owners, sources)
    own = [Path(__file__), *(Path(module.__file__) for module in analysis), *sorted(ADAPTER.glob('*.mjs'))]
    parts = [commit, kind, reader_digest(cfg.root, paths=paths), *(_digest(path.read_bytes()) for path in own)]
    for rel in [*changed, *CATALOG_FILES]:
        path = cfg.root / rel
        parts.append(rel + ':' + (_digest(path.read_bytes()) if path.is_file() else 'deleted'))
    if retired:
        parts.append(json.dumps(retired, ensure_ascii=False, sort_keys=True))
    if reach is None:
        reach = _reach_context(cfg)
    if reach:
        covered = ledger._scope(cfg)
        candidates = [rel for rel in (paths if paths is not None else list_files(cfg.root)) if _ecma(rel) and covered(rel)]
        inventory = mapped(cfg.root, candidates)
        parts.append(json.dumps([reach, inventory]))
        if not commit or kind == 'missing':
            parts.extend(content_digest(cfg.root / rel) for rel in inventory)
    return _digest('\n'.join(parts).encode())[:20]


def _parameters(node, source):
    from ..structure.readers.common import text
    params = node.child_by_field_name('parameters')
    if params is None:
        single = node.child_by_field_name('parameter')
        return [text(single, source)] if single is not None else []
    names = []
    for index, item in enumerate(item for item in params.named_children if item.type != 'comment'):
        pattern = item.child_by_field_name('pattern') or item.child_by_field_name('name') or item
        names.append(text(pattern, source) if pattern.type == 'identifier' else f'arg{index}')
    return names


def _returns(node, source):
    """The return type a JS/TS function declares (`: Project[]`), as written on one line; '' where it declares none."""
    from ..structure.readers.common import text
    returned = node.child_by_field_name('return_type')
    return ' '.join(text(returned, source).removeprefix(':').split()) if returned is not None else ''


def _coordinates(source):
    """Translate parser byte offsets to JavaScript lines and UTF-16 columns."""
    from bisect import bisect_right
    starts = [0, *(match.end() for match in re.finditer(rb'\r\n|[\r\n]|\xe2\x80[\xa8\xa9]', source))]

    def locate(offset):
        line = bisect_right(starts, offset)
        column = len(source[starts[line - 1]:offset].decode('utf-8').encode('utf-16-le')) // 2
        return line, column

    return locate


def _function(node, source, form, insert, **facts):
    return dict(form=form, line=node.start_point.row + 1, node=node, insert=insert, params=_parameters(node, source),
                returns=_returns(node, source), is_async=any(child.type == 'async' for child in node.children),
                generator='generator' in node.type or any(child.type == '*' for child in node.children), **facts)


def _property_name(key, source):
    """Known value of a literal key, as needed to tell whether a later key can replace a function."""
    from ..structure.readers.common import text
    if key is None:
        return None
    if key.type == 'computed_property_name':
        value = next((child for child in key.named_children if child.type != 'comment'), None)
        return _ecma_text(value, source)[0] if value is not None and value.type == 'string' else None
    if key.type == 'string':
        return _ecma_text(key, source)[0]
    spelling = text(key, source)
    return None if '\\' in spelling else spelling


def _members(holder, obj, source, insert, shared):
    from collections import Counter
    from ..structure.readers.common import text
    props = [item for item in obj.named_children if item.type != 'comment']
    keys = [item.child_by_field_name('name') if item.type == 'method_definition' else
            item if item.type == 'shorthand_property_identifier' else item.child_by_field_name('key') for item in props]
    names = [_property_name(key, source) for key in keys]
    counts = Counter(names)
    last_spread = max((index for index, item in enumerate(props) if item.type == 'spread_element'), default=-1)
    last_dynamic = max((index for index, key in enumerate(keys) if key is not None and names[index] is None), default=-1)
    for index, (item, key) in enumerate(zip(props, keys)):
        member = item if item.type == 'method_definition' else item.child_by_field_name('value')
        if key is None or member is None or member.type not in (*FUNCTION_VALUES, 'method_definition'):
            continue
        spelling = text(key, source)
        declared = member.child_by_field_name('name')
        map_qual = text(declared, source) if declared is not None else \
            f'<anonymous@{member.start_point.row + 1},{member.start_point.column + 1}>'
        if any(child.type in ('get', 'set') for child in member.children):
            reason = 'a getter or setter is not wrapped: reading the property runs it'
        elif key.type != 'property_identifier' or '\\' in spelling or (item.type == 'pair' and spelling == '__proto__'):
            reason = 'its key is not a plain name; it is not wrapped'
        elif shared:
            reason = 'its object shares its const declaration with other names; it is not wrapped'
        elif counts[spelling] != 1:
            reason = 'its key is written twice in its object; it is not wrapped'
        elif index < last_spread:
            reason = 'a spread after it in its object can replace it; it is not wrapped'
        elif index < last_dynamic:
            reason = 'a computed key after it in its object can replace it; it is not wrapped'
        else:
            reason = ''
        yield f'{holder}.{spelling}', _function(member, source, 'member', insert, holder=holder, key=spelling,
                                               map_qual=map_qual, reason=reason)


def _declarations(source, tree):
    from ..structure.readers.common import text
    from ..structure.readers.ecma import module_statements
    found = {}
    locate = _coordinates(source)
    first = None
    for statement in module_statements(tree.root_node):
        if first is None:
            first = locate(statement.start_byte)
        inner = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if inner is None:
            continue
        if inner.type in WRAPPABLE:
            name = text(inner.child_by_field_name('name'), source)
            if name:
                found.setdefault(name, _function(inner, source, 'function', first))
        elif inner.type == 'lexical_declaration' and text(inner, source).startswith('const'):
            declarators = [item for item in inner.named_children if item.type == 'variable_declarator']
            insert = locate(statement.end_byte)
            for declarator in declarators:
                value = declarator.child_by_field_name('value')
                name = declarator.child_by_field_name('name')
                if value is None or name is None or name.type != 'identifier':
                    continue
                owner = text(name, source)
                if value.type in FUNCTION_VALUES:
                    found.setdefault(owner, _function(value, source, 'const', insert, const_at=locate(inner.start_byte)))
                while value.type in _ECMA_WRAPPERS:
                    value = next(child for child in value.named_children if child.type != 'comment')
                if value.type == 'object':
                    for member, facts in _members(owner, value, source, insert, len(declarators) != 1):
                        found.setdefault(member, facts)
    return found


def declarations(data, rel):
    """Module-level functions and the functions held by const object literals, with their insertion positions."""
    from ..structure.readers.common import parse
    from ..structure.readers.registry import language_for
    return _declarations(*parse(data, language_for(rel)))


_VITE_EXTENSIONS = ('.mjs', '.js', '.mts', '.ts', '.jsx', '.tsx', '.json')     # Vite's default resolve.extensions


def _relative_module(read, rel, specifier, tables):
    """The first project source Vite resolves for a relative import, parsed once per plan."""
    import posixpath
    from ..structure.readers.common import parse
    from ..structure.readers.registry import language_for
    if read is None or not specifier.startswith('.'):
        return None
    base = posixpath.normpath(posixpath.join(posixpath.dirname(rel), specifier))
    key = ('source', base)
    if key in tables:
        return tables[key]
    stem = base.rpartition('.')[0] if base.endswith(('.js', '.mjs', '.cjs')) else base   # TS: ./x.js names x.ts
    resolved = None
    for path in (base, *(stem + suffix for suffix in (*_VITE_EXTENSIONS, '.cts', '.cjs')),
                 *(base + '/index' + suffix for suffix in _VITE_EXTENSIONS)):
        if path.startswith('../') or path == '..':
            continue
        parsed_key = ('file', path)
        if parsed_key in tables:
            resolved = tables[parsed_key]
            break
        data = read(path)
        if data is None:
            continue
        if _ecma(path):
            resolved = (path, *parse(data, language_for(path)))
        tables[parsed_key] = resolved
        break
    tables[key] = resolved
    return resolved


def _literal_table(read, rel, specifier, tables):
    """Literal top-level constants, read without evaluating the rest of the resolved module."""
    from ..structure.readers.common import text
    resolved = _relative_module(read, rel, specifier, tables)
    if resolved is None:
        return {}
    path, source, tree = resolved
    table_key = ('constants', path)
    if table_key not in tables:
        found = {}
        for statement in tree.root_node.named_children:
            inner = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
            if inner is None or inner.type != 'lexical_declaration' or not text(inner, source).startswith('const'):
                continue
            for item in inner.named_children:
                key, value = item.child_by_field_name('name'), item.child_by_field_name('value')
                while value is not None and value.type in ('as_expression', 'satisfies_expression', 'parenthesized_expression'):
                    value = value.named_children[0]
                if key is None or value is None or key.type != 'identifier':
                    continue
                negative = value.type == 'unary_expression' and text(value, source)[:1] == '-' \
                    and [child.type for child in value.named_children] == ['number']
                found.setdefault(text(key, source), text(value, source) if value.type in ('string', 'number', 'true', 'false', 'null')
                                 or negative else None)
        tables[table_key] = {name: value for name, value in found.items() if value is not None}
    return tables[table_key]


_TYPES = {'type_annotation', 'type_predicate_annotation', 'asserts_annotation', 'type_parameters', 'type_arguments',
          'implements_clause'}
_TYPE_EXPRESSIONS = {'as_expression', 'satisfies_expression', 'non_null_expression'}


def _stripped(node, source):
    """JavaScript spelling of one declaration after removing TypeScript-only syntax."""
    if node.type in _TYPES or (node.type == '?' and node.parent.type == 'optional_parameter'):
        return ''
    if node.type in _TYPE_EXPRESSIONS:
        return _stripped(node.named_children[0], source)
    parts, at = [], node.start_byte
    for child in node.children:
        parts.extend((source[at:child.start_byte].decode(), _stripped(child, source)))
        at = child.end_byte
    parts.append(source[at:node.end_byte].decode())
    return ''.join(parts)


def _module_literal(node):
    """Whether a declaration-only module can initialize a constant from literal data."""
    if node is None:
        return False
    if node.type in _ECMA_WRAPPERS:
        return _module_literal(next((child for child in node.named_children if child.type != 'comment'), None))
    if node.type in ('number', 'string', 'true', 'false', 'null'):
        return True
    if node.type == 'unary_expression':
        return node.children[0].type in ('+', '-') and _module_literal(node.child_by_field_name('argument'))
    if node.type == 'pair':
        key = node.child_by_field_name('key')
        return key is not None and key.type in ('string', 'property_identifier', 'number') \
            and _module_literal(node.child_by_field_name('value'))
    return node.type in ('array', 'object') and all(_module_literal(child) for child in node.named_children if child.type != 'comment')


def _declaration_class(node):
    from ..structure.readers.common import walk
    for child in walk(node):
        if child.type in ('decorator', 'class_static_block', 'accessibility_modifier', 'readonly', 'computed_property_name'):
            return False
        if child.type == 'extends_clause' and child.child_by_field_name('value').type != 'identifier':
            return False
        if child.type in ('public_field_definition', 'field_definition') and any(part.type == 'static' for part in child.children):
            value = child.child_by_field_name('value')
            if value is not None and not _module_literal(value):
                return False
    return True


def _runtime_imports(statement, source, *, include_types=False):
    from ..structure.readers.common import text
    if not include_types and any(token.type == 'type' for token in statement.children):
        return ()
    clause = next((child for child in statement.named_children if child.type == 'import_clause'), None)
    found = []
    for child in clause.named_children if clause is not None else ():
        if child.type == 'identifier':
            found.append((text(child, source), 'default'))
        elif child.type == 'namespace_import':
            found.append((text(child.named_children[-1], source), '*'))
        elif child.type == 'named_imports':
            for item in child.named_children:
                if item.type != 'import_specifier' or (not include_types and any(token.type == 'type' for token in item.children)):
                    continue
                name = item.child_by_field_name('name')
                found.append((text(item.child_by_field_name('alias') or name, source), text(name, source)))
    return tuple(found)


def _closed_module(read, rel, specifier, tables, modules, loading=()):
    """Load a declaration module and every runtime dependency without running any top-level work."""
    from ..structure.readers.common import text
    resolved = _relative_module(read, rel, specifier, tables)
    if resolved is None:
        return None
    path, source, tree = resolved
    if path in modules:
        return path
    if path in loading or tree.root_node.has_error:
        return None
    names, codes, imports, exports = set(), [], {}, {}
    for statement in tree.root_node.named_children:
        kind = statement.type
        if kind in ('comment', 'hash_bang_line'):
            continue
        if kind == 'import_statement':
            if any(token.type == 'type' for token in statement.children):
                continue
            origin = statement.child_by_field_name('source')
            dependency = _closed_module(read, path, text(origin, source)[1:-1], tables, modules, (*loading, path))
            if dependency is None:
                return None
            for alias, name in _runtime_imports(statement, source):
                if name != '*' and name not in modules[dependency][2]:
                    return None
                imports[alias] = dependency, name
            continue
        inner = statement.child_by_field_name('declaration') if kind == 'export_statement' else statement
        if inner is None:
            clause = next((child for child in statement.named_children if child.type == 'export_clause'), None)
            if clause is None:
                return None
            if any(token.type == 'type' for token in statement.children):
                continue
            origin = statement.child_by_field_name('source')
            dependency = _closed_module(read, path, text(origin, source)[1:-1], tables, modules, (*loading, path)) if origin is not None else None
            if origin is not None and dependency is None:
                return None
            for item in clause.named_children:
                if item.type != 'export_specifier' or any(token.type == 'type' for token in item.children):
                    continue
                name = item.child_by_field_name('name')
                exports[text(item.child_by_field_name('alias') or name, source)] = dependency, text(name, source)
            continue
        if inner.type in ('type_alias_declaration', 'interface_declaration', 'function_signature'):
            continue
        if inner.type in (*WRAPPABLE, 'class_declaration'):
            name = text(inner.child_by_field_name('name'), source)
            if not name or (inner.type == 'class_declaration' and not _declaration_class(inner)):
                return None
            introduced = [name]
        elif inner.type == 'lexical_declaration' and text(inner, source).startswith('const'):
            declarations = [part for part in inner.named_children if part.type == 'variable_declarator']
            if not all(part.child_by_field_name('name').type == 'identifier'
                       and _module_literal(part.child_by_field_name('value')) for part in declarations):
                return None
            introduced = [text(part.child_by_field_name('name'), source) for part in declarations]
        else:
            return None
        names.update(introduced)
        codes.append(_stripped(inner, source))
        if kind == 'export_statement':
            if any(token.type == 'default' for token in statement.children):
                exports['default'] = None, introduced[0]
            else:
                exports.update((name, (None, name)) for name in introduced)
    if any(name not in (names | imports.keys() if dependency is None else modules[dependency][2])
           for dependency, name in exports.values()):
        return None
    modules[path] = codes, imports, exports
    return path


def _module_bindings(modules, imported):
    """One namespace per resolved file. Each module has its own local declarations and imported names."""
    registry = '__flowguard_modules'
    names = {name for code, imports, _ in modules.values() for name in imports} | imported.keys()
    written = '\n'.join(line for code, _, _ in modules.values() for line in code)
    while registry in names or registry in written:
        registry += '_'

    def binding(path, name):
        module = f'{registry}[{json.dumps(path)}]'
        return module if name == '*' else f'{module}[{json.dumps(name)}]'

    lines = [f'const [{", ".join(imported)}] = (() => {{', f'const {registry} = Object.create(null);']
    for path, (code, imports, exports) in modules.items():
        lines.append(f'{binding(path, "*")} = (() => {{')
        lines.extend(f'const {alias} = {binding(*target)};' for alias, target in imports.items())
        lines.extend(code)
        published = [f'[{json.dumps(public)}]: {binding(dep, name) if dep is not None else name}'
                     for public, (dep, name) in exports.items()]
        lines.append(f'return {{ {", ".join(published)} }};\n}})();')
    lines.append(f'return [{", ".join(binding(*target) for target in imported.values())}];\n}})();')
    return '\n'.join(lines)


def sealed_source(data, rel, name, read=None, tables=None):
    """Source of the selected function, same-file helpers and constants. Relative imports can supply a literal
    or a declaration module with declaration-only dependencies. Source is read on demand and parsed once per plan."""
    tables = {} if tables is None else tables
    from ..structure.readers.common import parse, text, walk
    from ..structure.readers.registry import language_for
    source, tree = parse(data, language_for(rel))
    declared = _declarations(source, tree)
    selected = declared.get(name)
    if selected is None:
        return '', MODULE_FUNCTIONS
    if selected.get('reason'):
        return '', selected['reason']
    member = selected['form'] == 'member'
    found = {key: facts for key, facts in declared.items() if facts['form'] != 'member'}
    constants, blocked, imported = {}, set(), {}
    for statement in tree.root_node.named_children:
        inner = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if inner is None:
            continue
        if inner.type == 'import_statement':
            origin = inner.child_by_field_name('source')
            specifier = text(origin, source)[1:-1] if origin is not None else ''
            runtime = dict(_runtime_imports(inner, source))
            for alias, exported in _runtime_imports(inner, source, include_types=True):
                if alias in runtime and read is not None and specifier.startswith('.'):
                    imported[alias] = specifier, exported
                else:
                    blocked.add(alias)
        if inner.type in ('class_declaration', 'abstract_class_declaration', 'enum_declaration', 'internal_module'):
            name_node = inner.child_by_field_name('name')
            if name_node is not None:
                blocked.add(text(name_node, source))
        if inner.type not in ('lexical_declaration', 'variable_declaration'):
            continue
        immutable = text(inner, source).startswith('const')
        for item in inner.named_children:
            key, value = item.child_by_field_name('name'), item.child_by_field_name('value')
            if key is not None and immutable and key.type == 'identifier' and value is not None:
                constants[text(key, source)] = value
            elif key is not None:
                blocked.update(text(child, source) for child in walk(key)
                               if child.type in ('identifier', 'shorthand_property_identifier_pattern'))
    pending_bindings = list(tree.root_node.named_children)
    while pending_bindings:
        node = pending_bindings.pop()
        if node.type in ('function_declaration', 'generator_function_declaration', 'arrow_function', 'function_expression',
                         'function', 'class_declaration', 'abstract_class_declaration'):
            continue
        if node.type == 'variable_declarator' and node.parent.type == 'variable_declaration':
            key = node.child_by_field_name('name')
            if key is not None:
                blocked.update(text(child, source) for child in walk(key) if child.type == 'identifier')
        if node.type in ('assignment_expression', 'augmented_assignment_expression', 'update_expression'):
            target = node.child_by_field_name('left') or node.child_by_field_name('argument')
            while target is not None and target.type in ('member_expression', 'subscript_expression'):
                target = target.child_by_field_name('object')
            if target is not None and target.type == 'identifier':
                blocked.add(text(target, source))
        pending_bindings.extend(node.named_children)
    module_names = found.keys() | constants.keys() | blocked | imported.keys()
    for node in walk(tree.root_node):
        if node.type in ('assignment_expression', 'augmented_assignment_expression', 'update_expression'):
            target = node.child_by_field_name('left') or node.child_by_field_name('argument')
            while target is not None and target.type in ('member_expression', 'subscript_expression'):
                target = target.child_by_field_name('object')
            if target is not None and target.type == 'identifier' and text(target, source) in module_names:
                blocked.add(text(target, source))
    forbidden = UNRUN_CONSTRUCTS
    def literal(node):
        if node.type in _TYPE_EXPRESSIONS:
            return literal(node.named_children[0])
        if node.type in ('string', 'number', 'true', 'false', 'null'):
            return True
        if node.type in ('array', 'object', 'pair'):
            return all(literal(child) or child.type == 'property_identifier' for child in node.named_children)
        return node.type == 'unary_expression' and text(node, source)[:1] in '+-' and all(literal(child) for child in node.named_children)
    # Design 4.5: a constant built from number and string literals, signs, + - * / % ** and constants of this file
    # above it is folded in source order (a cycle never folds); one that is no arithmetic is left to `literal`.
    folded, reasons = {}, {}
    def lookup(constant):
        if constant in folded:
            return folded[constant], ''
        if constant in reasons:
            return None, f'uses {constant}: {reasons[constant]}'
        return None, f'{constant} is not a number or text constant before it'
    for constant, node in constants.items():
        if constant not in blocked:
            value, why = _ecma_fold(node, source, lookup)
            if why:
                reasons[constant] = why
            elif why is not None:
                folded[constant] = value
    pending, used, pieces = [name], set(), []
    modules, provided = {}, {}
    selected_member = None
    while pending:
        current = pending.pop()
        if current in used:
            continue
        used.add(current)
        if current in blocked:
            return '', BINDING + current
        if current in imported:
            if current not in provided:
                pieces.append(f'const {current} = {imported[current]};')
            continue
        function = selected if current == name else found.get(current)
        if function is not None:
            node = function['node']
            bad = next((child.type for child in walk(node) if child.type in forbidden), None)
            if function['form'] == 'member' and (function['is_async'] or function['generator']):
                return '', 'is async' if function['is_async'] else 'is a generator'
            spelled = {text(child, source) for child in walk(node) if child.type in ('identifier', 'shorthand_property_identifier')}
            for alias in sorted(spelled & {alias for alias, value in imported.items() if type(value) is tuple}):
                spec, exported = imported[alias]
                value = _literal_table(read, rel, spec, tables).get(exported)
                if value is not None:
                    imported[alias] = value
                    continue
                path = _closed_module(read, rel, spec, tables, modules)
                if path is None or (exported != '*' and exported not in modules[path][2]):
                    blocked.add(alias)
                    del imported[alias]
                else:
                    imported[alias] = None
                    provided[alias] = path, exported
            shadowed = sorted(spelled & blocked)
            if shadowed:
                return '', BINDING + shadowed[0]
            if function['is_async'] or function['generator'] or bad:
                said = UNRUN_CONSTRUCTS[bad] if bad else 'is a generator' if function['generator'] else 'is async'
                return '', said
            code = _stripped(node, source)
            if function['form'] == 'member':
                selected_member = f'({{ {code} }}).{function["key"]}' if node.type == 'method_definition' else code
            else:
                pieces.append(code if function['form'] == 'function' else f'const {current} = {code};')
            pending.extend(text(child, source) for child in walk(node)
                           if child.type == 'identifier' and text(child, source) in found.keys() | constants.keys() | imported.keys())
        else:
            node = constants[current]
            if current in folded:
                pieces.append(f'const {current} = {_ecma_literal(folded[current])};')
            elif literal(node):
                pieces.append(f'const {current} = {_stripped(node, source)};')
            elif current in reasons:
                return '', f'uses {current}: {reasons[current]}'
            else:
                return '', 'uses nonliteral constant ' + current
    body = '\n'.join(reversed(pieces))
    if provided:
        body = _module_bindings(modules, provided) + '\n' + body
    if member:
        return f'const {MEMBER_CALL} = (() => {{\n{body}\nreturn {selected_member};\n}})();', ''
    return body, ''


_ECMA_WRAPPERS = ('parenthesized_expression', 'as_expression', 'satisfies_expression', 'non_null_expression')
_ECMA_ESCAPES = {'n': '\n', 'r': '\r', 't': '\t', 'b': '\b', 'f': '\f', 'v': '\v', '0': '\0', "'": "'", '"': '"',
                 '\\': '\\', '\n': '', '\u2028': '', '\u2029': ''}


def _ecma_fold(node, source, lookup):
    """The value of a constant's right side built from number and string literals, signs, + - * / % ** and names
    (`lookup(name)` gives (value, why)), with JavaScript's doubles (`features.fold_step`), walking the syntax
    tree without recursion: (value, '') or (None, why it does not fold), and (None, None) when the right side is no
    such arithmetic (a call, an object, a template)."""
    from ..structure.features import FOLD_NUMBER, fold_step
    from ..structure.readers.common import text
    from ..structure.readers.ecma import COMMENTS, literal, operator
    stack, done = [(node, False)], []
    while stack:
        item, ready = stack.pop()
        while item is not None and item.type in _ECMA_WRAPPERS:
            item = next((child for child in item.named_children if child.type not in COMMENTS), None)
        if item is None:
            return None, None
        if item.type == 'number':
            valid, number = literal(item, source)
            if not valid or type(number) not in (int, float) or type(number) is int and abs(number) > FOLD_NUMBER \
                    or not math.isfinite(number):
                return None, 'cannot fold ' + text(item, source)
            done.append(float(number))
            continue
        if item.type in ('string', 'identifier'):
            value, why = _ecma_text(item, source) if item.type == 'string' else lookup(text(item, source))
            if why:
                return None, why
            done.append(value)
            continue
        sign = item.type == 'unary_expression' and operator(item) in ('+', '-')
        if not sign and not (item.type == 'binary_expression' and operator(item) in ('+', '-', '*', '/', '%', '**')):
            return None, None
        children = [item.child_by_field_name('argument')] if sign else [item.child_by_field_name('left'), item.child_by_field_name('right')]
        if not ready:
            stack.append((item, True))
            stack.extend((child, False) for child in reversed(children))
            continue
        value, why = fold_step(operator(item), done[-len(children):], javascript=True)
        if why:
            return None, why
        del done[-len(children):]
        done.append(value)
    return done[0], ''


def _ecma_text(node, source):
    """(the text of a JS string literal, '') or (None, why): its fragments, and the escapes that mean one character
    (\\n, \\xHH, \\uHHHH, \\u{H}, a line continuation...). A lone surrogate or any other escape is not read."""
    from ..structure.readers.common import text
    units = []
    for child in node.named_children:
        spelled = text(child, source)
        if child.type == 'string_fragment':
            units.extend(map(ord, spelled))
        elif child.type == 'escape_sequence' and spelled[1:] in _ECMA_ESCAPES:
            units.extend(map(ord, _ECMA_ESCAPES[spelled[1:]]))
        elif child.type == 'escape_sequence' and re.fullmatch(r'\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|u\{[0-9a-fA-F]{1,6}\})', spelled):
            units.append(int(spelled[2:].strip('{}'), 16))
        else:
            return None, 'cannot fold ' + text(node, source)
    joined, at = [], 0
    while at < len(units):
        unit = units[at]
        if 0xD800 <= unit < 0xDC00 and at + 1 < len(units) and 0xDC00 <= units[at + 1] < 0xE000:
            joined.append(chr(0x10000 + (unit - 0xD800) * 0x400 + units[at + 1] - 0xDC00))
            at += 2
            continue
        if 0xD800 <= unit < 0xE000 or unit > 0x10FFFF:
            return None, 'cannot fold ' + text(node, source)
        joined.append(chr(unit))
        at += 1
    return ''.join(joined), ''


def _ecma_literal(value):
    """A folded value as JavaScript source: a whole number below 2**53 without its fraction, -0 kept."""
    if type(value) is float and value.is_integer() and abs(value) < 2 ** 53 and not (value == 0 and math.copysign(1, value) < 0):
        value = int(value)
    return json.dumps(value, ensure_ascii=False)


def _top_level(qual):
    return '.' not in qual and not qual.startswith('<')


def _member_name(row):
    raw = row['raw']
    if raw.get('holder') and raw.get('member'):
        return f'{raw["holder"]}.{raw["member"]}'
    return ''


def _function_site(row):
    """Whether an ECMA declaration is a function the adapter plans or explains when edited."""
    raw = row.get('raw', {})
    return row['kind'] in ('function', 'method') and (
        raw.get('holder_kind') in ('class', 'object') or raw.get('declaration_kind') == 'method_definition'
        or raw.get('callback', '').endswith(':') or _top_level(row['qual']))


def _function_fingerprint(row):
    """Pair a function and its unchanged source across changes to line-numbered map names."""
    raw = row['raw']
    if member := _member_name(row):
        key = member
    elif raw['name'].startswith('<anonymous@'):
        key = (raw['scope'], raw.get('callback'), raw['declaration_kind'])
    else:
        key = raw['declared_qual']
    return key, row['fp']


def _point_declaration(row, declared):
    if row['raw'].get('holder_kind') == 'class':
        return _member_name(row) or row['qual'], None, 'class methods and class fields are not wrapped'
    name = _member_name(row) or row['qual']
    found = declared.get(name)
    if found is None:
        # A plain function and an object method can share the map's unqualified name.
        original = row['raw'].get('declared_qual')
        candidate = declared.get(original)
        if candidate is not None and candidate['form'] != 'member' and candidate['line'] == row['line']:
            return original, candidate, ''
        # A non-identifier property can lack holder facts in the map. Find the AST declaration by its map name.
        for key, candidate in declared.items():
            if candidate.get('map_qual') == row['qual'] and candidate['line'] == row['line']:
                name, found = key, candidate
                break
    return name, found, found.get('reason', '') if found is not None else MODULE_FUNCTIONS


def _binding_spelling(data, rel, name):
    """The tokens, comments left out, of what binds `name` in one JS/TS file (`data` None: no such file, none): each
    top-level declaration of it (an import, a `let`, `var` or `const` declarator, a class, an enum or a function,
    exported too) and each assignment or update of it anywhere (`firstWeekDay = day`), in source order. An edit of
    that binding changes them; a comment or an edit beside it does not."""
    if data is None:
        return ()
    from ..structure.readers.common import parse, text, walk
    from ..structure.readers.registry import language_for
    source, tree = parse(data, language_for(rel))
    def tokens(node):
        found, stack = [], [node]
        while stack:
            item = stack.pop()
            if item.type == 'comment':
                continue
            if item.child_count:
                stack.extend(reversed(item.children))
            else:
                found.append(text(item, source))
        return tuple(found)
    spelled = []
    for statement in tree.root_node.named_children:
        inner = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if inner is None:
            continue
        if inner.type == 'import_statement':
            clause = next((child for child in inner.named_children if child.type == 'import_clause'), None)
            if clause is not None and any(child.type == 'identifier' and text(child, source) == name for child in walk(clause)):
                spelled.append(tokens(inner))
        elif inner.type in ('lexical_declaration', 'variable_declaration'):
            for item in inner.named_children:
                key = item.child_by_field_name('name') if item.type == 'variable_declarator' else None
                if key is not None and any(child.type in ('identifier', 'shorthand_property_identifier_pattern')
                                           and text(child, source) == name for child in walk(key)):
                    spelled.append(tokens(item))
        elif (key := inner.child_by_field_name('name')) is not None and text(key, source) == name:
            spelled.append(tokens(inner))
    for node in walk(tree.root_node):
        if node.type in ('assignment_expression', 'augmented_assignment_expression', 'update_expression'):
            target = node.child_by_field_name('left') or node.child_by_field_name('argument')
            while target is not None and target.type in ('member_expression', 'subscript_expression', 'parenthesized_expression'):
                target = target.child_by_field_name('object') or (target.named_children[0] if target.named_children else None)
            if target is not None and target.type == 'identifier' and text(target, source) == name:
                spelled.append(tokens(node))
    return tuple(spelled)


def _const_reads(source, tree):
    """{name: (tokens, reads)} of each top-level `const NAME = value` (exported too) whose value is no function: the
    tokens of its right side without comments, and the identifiers that right side reads."""
    from ..structure.readers.common import text, walk
    found = {}
    for statement in tree.root_node.named_children:
        inner = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if inner is None or inner.type != 'lexical_declaration' or not text(inner, source).startswith('const'):
            continue
        for item in inner.named_children:
            key, value = item.child_by_field_name('name'), item.child_by_field_name('value')
            if item.type != 'variable_declarator' or key is None or key.type != 'identifier' or value is None \
                    or value.type in ('arrow_function', 'function_expression', 'function'):
                continue
            tokens, stack = [], [value]
            while stack:
                node = stack.pop()
                if node.type == 'comment':
                    continue
                if node.child_count:
                    stack.extend(reversed(node.children))
                else:
                    tokens.append(text(node, source))
            found[text(key, source)] = (tuple(tokens), frozenset(
                text(node, source) for node in walk(value) if node.type in ('identifier', 'shorthand_property_identifier')))
    return found


def _derived(names, constants):
    """`names` and every constant of `constants` (`_const_reads`) whose right side reads one of them, at any depth."""
    readers = {}
    for name, (_, reads) in constants.items():
        for read in reads:
            readers.setdefault(read, set()).add(name)
    found, todo = set(names), list(names)
    while todo:
        for name in readers.get(todo.pop(), ()):
            if name not in found:
                found.add(name)
                todo.append(name)
    return found


def constant_users(root, file, names):
    """Follow the same top-level constants and module helpers as the Vitest plan, without executing them."""
    from ..structure.readers import ecma
    from ..structure.readers.common import parse
    from ..structure.readers.registry import language_for

    source, tree = parse((root / file).read_bytes(), language_for(file))
    if tree.root_node.has_error:
        return set()
    bindings = _const_reads(source, tree)
    for name, entry in _declarations(source, tree).items():
        bindings[entry.get('map_qual', name)] = (), ecma.module_reads(entry['node'], source)
    return _derived(names, bindings)


def _constants_changed(before, now, old_constants, new_constants):
    """Names of module constants whose value this change altered: a literal constant or table (`const NAME =
    literal`, `const TABLE = {...}`) whose value changed, another constant whose right side changed, and every
    constant whose right side reads one of these (`_derived`: LIMIT = BASE * 2 changes with BASE, as the pytest
    side reads a module constant through `runtime._read_through`). `old_constants` and `new_constants` are the
    `_const_reads` of the two versions."""
    def values(facts):
        found = {row['qual']: row['sig'] for row in facts['nodes'] if row['kind'] == 'const' and '.' not in row['qual']}
        found.update({row['name']: json.dumps(row['values'], sort_keys=True) for row in facts.get('const_tables', ())})
        return found
    old, new = values(before), values(now)
    names = {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
    names.update(name for name in (old_constants.keys() | new_constants.keys()) - old.keys() - new.keys()
                 if old_constants.get(name, (None,))[0] != new_constants.get(name, (None,))[0])
    return _derived(names, new_constants)


ABSENT = 'function absent at baseline'
BINDING = 'uses imported or mutable binding '      # the reason `sealed_source` gives, then the binding's name
# The constructs `sealed_source` does not run, by the parser's node type, and the words its reason names each by
# (gate-7: a reason named the node type, `unsupported jsx_element`), a few words and no clause every reason would
# repeat (GB-3: `, which the sealed comparison does not run` filled the not compared line).
UNRUN_CONSTRUCTS = {'enum_declaration': 'holds an enum', 'internal_module': 'holds a namespace',
                    'decorator': 'holds a decorator', 'jsx_element': 'holds a JSX element',
                    'jsx_self_closing_element': 'holds a JSX element', 'meta_property': 'reads new.target or import.meta',
                    'accessibility_modifier': 'holds a public, private or protected modifier',
                    'readonly': 'holds a readonly modifier', 'this': 'reads this', 'await_expression': 'holds an await',
                    'yield_expression': 'holds a yield', 'super': 'reads super'}
NO_BASELINE = 'no baseline'     # a copy's version at the baseline when the run has none to compare with


def _catch_files(cfg, graph, sources):
    """Plan every non-raising catch in ledger scope, independently of the functions selected for wrapping.
    The ledger keeps the reader's display positions. Only insertion points use JavaScript UTF-16 columns."""
    from ..map.common import content_digest, normalize_newlines
    from . import ledger
    covered, by_file = ledger._scope(cfg), {}
    for row in graph.handlers():
        if row['kind'] == 'catch' and row['non_raising'] and covered(row['file']):
            by_file.setdefault(row['file'], []).append(row)
    if not by_file:
        return {}
    mapped = {rel: (sha, error) for rel, sha, error in graph.con.execute('SELECT path, sha, parse_error FROM file')
              if rel in by_file}
    files = {}
    for rel, rows in by_file.items():
        path = cfg.root / rel
        sha, error = mapped[rel]
        raw = sources.get(rel)
        if raw is None and path.is_file():
            raw = path.read_bytes()
        current = raw is not None and content_digest(path, data=raw) == sha
        source = normalize_newlines(raw).removeprefix(b'\xef\xbb\xbf') if current else b''
        locate = _coordinates(source)
        first = rows[0].get('module_byte')
        entry = locate(first) if current and first is not None else None
        sites = []
        for row in rows:
            line, column = row['line'], row['column']
            body = row.get('body_byte')
            at = locate(body) if body and source[body - 1:body] == b'{' else None
            sites.append(dict(id=f'{rel}:{line}:{column}', key=ledger._handler_key(row)[0], line=line, column=column, at=at))
        safe = (not error and entry is not None and not rows[0].get('global_this_bound', True)
                and all(site['at'] is not None for site in sites))
        reach = dict(source=sha, sha=_digest(source), sites=sites, entry=entry, safe=safe)
        files[path.as_posix()] = dict(points=[], reach=reach)
    return files


def _edited_entries(rel, source, tree, rows, functions):
    """Locate edited bodies in the same normalized source the reader fingerprinted. No wrappers or argument reads."""
    from collections import Counter
    from ..structure.readers.common import walk
    from ..structure.readers.ecma import module_binds_global_this, module_statements
    locate = _coordinates(source)
    first = next(module_statements(tree.root_node), None)
    entry = locate(first.start_byte) if first else None
    safe = entry is not None and not tree.root_node.has_error and not module_binds_global_this(tree.root_node, source)
    labels = Counter((row['line'], _member_name(row) or row['qual']) for row in functions)
    ascii_source = source.isascii()
    wanted = {(row['line'], row['column'], row['raw']['declaration_kind']): row for row in rows}
    sites = []
    digest = _digest(source)
    prefix = _digest((rel + '\0' + digest).encode())[:20]
    for node in walk(tree.root_node):
        body = node.child_by_field_name('body')
        if body is None:
            continue
        column = node.start_point.column
        if not ascii_source and column:
            column = len(source[node.start_byte - column:node.start_byte].decode())
        row = wanted.get((node.start_point.row + 1, column + 1, node.type))
        if not row:
            continue
        line, name = row['line'], _member_name(row) or row['qual']
        place = f"{line}:{row['column']}" if labels[line, name] > 1 else str(line)
        site = dict(id=f'edit:{prefix}:{node.start_byte}', label=f'{rel}:{place} {name}')
        if body.type == 'statement_block':
            # Keep "use strict" and other directives first, including in an otherwise empty block.
            at = next(module_statements(body), None)
            site['at'] = locate(at.start_byte if at else body.end_byte - 1)
        elif node.type == 'arrow_function':
            site.update(at=locate(body.start_byte), end=locate(body.end_byte))
        else:
            continue
        sites.append(site)
    return dict(sha=digest, sites=sites, entry=entry, safe=safe and len(sites) == len(rows))


def plan(cfg, commit, changed, key, *, reach=None):
    """The points to observe and everything the Node adapter needs, as one JSON-ready dict. Without a baseline commit
    (`commit` None: outside Git, before the first commit, a recorded task start this repository lacks) nothing has
    changed and the same-name copies have no version at the baseline (`NO_BASELINE`): as in pytest, copies that
    disagree are then red (design 4.7, D13: the title says nothing was compared). Ledger catches need no baseline."""
    from collections import Counter
    from contextlib import closing
    from ..map.common import git_blob, git_renames, is_test_file
    from ..structure import build
    from ..structure.extract import extract
    from ..structure.readers.common import parse
    from ..structure.readers.registry import language_for
    from .anchors import collect
    from .config import is_test_rel
    from .owners import Change, old_parameters
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        index = collect(graph)
        # the copies that took their different parameters at the baseline: their line is old (`judge`), as the
        # static test's is
        took = sorted(old_parameters(Change(cfg, graph, commit), index))
        owners = {anchor.target for anchor in index.entries if anchor.owner}
        modules = {row['file']: row['module'] for row in graph.nodes(kind='module')}
        wanted = {}                     # id -> (name, anchored, rel, qual, why a possible rule home is planned)
        # A `same NAME` mark in a test-side file names no copy here, but a rule may bind it as its home
        # (`loader.load` binds a rule's anchor to every sensor of that name). Only the report loads the rules: such a
        # mark is planned when this change edits its code, and `judge` keeps it only when a rule binds it. A file that
        # holds one is read wherever it lies, in a tests/ or test/ folder too, as pytest observes a rule's home.
        homes, home_files = set(), set()
        for anchor in index.entries:
            if anchor.kind == 'sensor' and _ecma(anchor.file):
                if anchor.source_role != 'test':
                    wanted[anchor.target] = (anchor.name, True, anchor.file, anchor.qual, '')
                else:
                    homes.add(anchor.target)
                    home_files.add(anchor.file)
        old_sources, readers, touched, constants = {}, {}, set(), {}
        sources, current_nodes, edits = {}, {}, {}

        def source_nodes(rel, data=None):
            if rel not in current_nodes:
                sources[rel] = (cfg.root / rel).read_bytes() if data is None else data
                current_nodes[rel] = {row['qual']: row for row in extract(
                    cfg.root, rel, sources[rel], modules[rel], False)['nodes'] if _function_site(row)}
            return current_nodes[rel]

        marked = {}         # the `same NAME` marks of each changed file at the baseline, as (name, function)
        renamed = git_renames(cfg.root, commit) if commit else {}    # a moved file's baseline version is at its old path
        # The modules a file holding a possible rule's home imports from. A test-side file among them that holds none is
        # read only for the constants this change alters there, which reach a home that imports one as a production
        # file's do (B1: tests/helper.mjs holds the home and imports STEP from tests/limits.mjs, the change edits only
        # limits.mjs). Any other test-side file that holds none is not read, and without a home no file's imports are.
        home_imports = {row['resolved'] for path, _, facts in (graph._kinds('dependencies') if home_files else ())
                        if path in home_files for row in facts.get('dependencies', ())
                        if row['kind'] == 'import' and row.get('resolved')}
        for rel in changed:
            helper = is_test_rel(rel) and rel not in home_files
            if rel not in modules or (helper and modules[rel] not in home_imports) or not (cfg.root / rel).is_file():
                continue
            if (cfg.root / rel).read_text(encoding='utf-8-sig').startswith(INIT_MARK):
                continue  # FlowGuard's generated wiring is not an application probe.
            old = git_blob(cfg.root, commit, renamed.get(rel, rel))
            old_sources[rel] = old
            before = extract(cfg.root, rel, old, modules[rel], False) if old is not None else dict(nodes=[], const_tables=[])
            data = (cfg.root / rel).read_bytes()
            now = extract(cfg.root, rel, data, modules[rel], False)
            sources[rel] = data
            functions = [row for row in now['nodes'] if _function_site(row)]
            current_nodes[rel] = {row['qual']: row for row in functions}
            source, tree = parse(data, language_for(rel))
            constants[rel] = _const_reads(source, tree)
            prior_constants = _const_reads(*parse(old, language_for(renamed.get(rel, rel)))) if old is not None else {}
            names = _constants_changed(before, now, prior_constants, constants[rel])
            if names:               # a planned function of a file reading a changed constant compares its sealed source
                readers.setdefault(rel, set()).update(names)
                for file, alias in graph.named_import_aliases(modules[rel], names):
                    readers.setdefault(file, set()).add(alias)
            if helper:
                continue            # it holds no copy and no home, and its declarations are not reported as touched
            prior_names = {row['qual']: member for row in before['nodes'] if _function_site(row) and (member := _member_name(row))}
            # Compare a mark on a member by its actual name even when an arrow moved within the file.
            marked[rel] = {(row['name'], prior_names.get(row['qual'], row['qual']))
                           for row in before.get('anchors', ()) if row['kind'] == 'sensor'}
            prior = {row['qual']: row['fp'] for row in before['nodes']}
            prior_functions = Counter(_function_fingerprint(row) for row in before['nodes'] if _function_site(row))
            # what this change touches (a known entry's site, D31): a declaration it adds, edits or removes
            touched.update(modules[rel] + ':' + row['qual'] for row in now['nodes'] if prior.get(row['qual']) != row['fp'])
            touched.update(modules[rel] + ':' + qual for qual in prior.keys() - {row['qual'] for row in now['nodes']})
            production = not (is_test_file(rel) or is_test_rel(rel) or before.get('parse_error'))
            edited = []
            for row in functions:
                ident = modules[rel] + ':' + row['qual']
                fingerprint = _function_fingerprint(row)
                if prior_functions[fingerprint]:
                    prior_functions[fingerprint] -= 1
                elif ident in homes and ident not in wanted:
                    name = _member_name(row) or row['qual']
                    wanted[ident] = (name, False, rel, row['qual'], 'its code changed')
                elif production and ident not in wanted:
                    edited.append(row)
            if edited:
                edits[(cfg.root / rel).as_posix()] = _edited_entries(rel, source, tree, edited, functions)
        # A possible rule's home that reads a constant this change alters, in its own file or through an import (also
        # through a constant of its file that reads it, CAP = LIMIT + 1), is planned as an edit of its code is, as
        # pytest observes a rule's home that reads one (`plugin.Observations`). No other function is planned for it.
        for rel in sorted(readers.keys() & home_files):
            if rel not in modules:
                continue
            if rel not in constants:
                constants[rel] = _const_reads(*parse((cfg.root / rel).read_bytes(), language_for(rel)))
            names = _derived(readers[rel], constants[rel])
            lines = (cfg.root / rel).read_text(encoding='utf-8').split('\n')
            spelled = re.compile(r'\b(?:' + '|'.join(map(re.escape, sorted(names))) + r')\b')
            for row in source_nodes(rel).values():
                ident = modules[rel] + ':' + row['qual']
                if ident not in homes or ident in wanted:
                    continue
                read = sorted(set(spelled.findall('\n'.join(lines[row['line'] - 1:row['end']]))))
                if read:
                    wanted[ident] = (_member_name(row) or row['qual'], False, rel, row['qual'],
                                     'a constant it reads changed: ' + ', '.join(read))
        numbers, strings = {}, {}
        for row in graph.numbers():
            numbers.setdefault((row['file'], row['function']), []).append(row['value'])
        for row in graph.literals(contexts=STRING_CONTEXTS):
            if isinstance(row['value'], str):
                strings.setdefault((row['file'], row['function']), []).append(row['value'])
        for row in graph.lookup_keys():
            strings.setdefault((row['file'], row['function']), []).extend(row['keys'])
        parsed, points, unplanned = {}, [], []
        tables, old_tables = {}, {}         # each imported file's literals, read once per version
        baseline_files = {renamed.get(rel, rel): data for rel, data in old_sources.items()}    # by baseline path
        for ident, (name, anchored, rel, qual, why) in sorted(wanted.items()):
            node = source_nodes(rel).get(qual)
            if rel not in parsed:
                parsed[rel] = declarations(sources[rel], rel)
            display, found, unavailable = _point_declaration(node, parsed[rel]) if node is not None else (qual, None, MODULE_FUNCTIONS)
            line = node['line'] if node is not None else (graph.node(ident) or {}).get('line', 0)
            name = name if anchored else display
            if unavailable:
                unplanned.append(dict(id=ident, name=name, rel=rel, line=line, reason=unavailable, anchored=anchored))
                continue
            closed, skip = sealed_source(sources[rel], rel, display,
                                         lambda path: (cfg.root / path).read_bytes() if (cfg.root / path).is_file() else None, tables)
            from ..structure.readers.common import walk, text
            from ..structure.readers.ecma import literal
            code, closed_tree = parse(closed.encode(), 'javascript')
            extra_numbers = []
            for token in walk(closed_tree.root_node):
                valid, number = literal(token, code) if token.type == 'number' else (False, None)
                if valid and type(number) in (int, float) and math.isfinite(number):
                    if token.parent.type == 'unary_expression' and text(token.parent, code).startswith('-'):
                        number = -number
                    extra_numbers.append(number)
            old_rel = renamed.get(rel, rel)     # a moved file's baseline imports name files next to its old path
            old = old_sources.get(rel) if rel in old_sources else git_blob(cfg.root, commit, old_rel) if commit else None
            was = declarations(old, old_rel).get(display) if old is not None else None
            prior, old_skip = (sealed_source(old, old_rel, display, lambda path: baseline_files.get(path) if path in baseline_files
                                             else git_blob(cfg.root, commit, path), old_tables) if was is not None
                               else ('', ABSENT if commit else NO_BASELINE))
            member = found['form'] == 'member'
            recordable = not (found['is_async'] or found['generator']) and skip != BINDING + display
            if member and skip:
                recordable = recordable and anchored and skip not in ('reads this', 'reads super') and not skip.startswith(BINDING)
            code_changed = why == 'its code changed' or ident in touched
            changed_source = (rel in changed or rel in readers) and (old is None or closed != prior)
            # this change writes its `same NAME` mark: its file is changed and lacked the mark
            newly_marked = anchored and rel in marked and (name, display) not in marked[rel]
            binding_edited = _binding_edited(cfg, graph, rel, skip, old_sources, modules)
            points.append(dict(id=ident, name=name, anchored=anchored, why=why, owner=ident in owners, rel=rel, file=(cfg.root / rel).as_posix(), fn=display,
                               line=found['line'], target_line=line, form=found['form'], params=found['params'],
                               returns=found['returns'], skip=skip, recordable=recordable, insert=found['insert'],
                               # the tests that entered it: `judge` names an agreement this change edits that no
                               # test reached, as only a recorder installed in a test's worker can tell
                               code_changed=code_changed, test_coverage=recordable and (
                                   code_changed or changed_source or newly_marked or binding_edited),
                               const_at=found.get('const_at'), holder=found.get('holder'), key=found.get('key'),
                               call=MEMBER_CALL if member else display,
                               binding_edited=binding_edited,
                               source=closed, old_source=prior, old_skip=old_skip, old_params=was['params'] if was else [],
                               changed=changed_source, marked=newly_marked,
                               consts=numbers.get((rel, qual), []) + extra_numbers, labels=sorted(set(strings.get((rel, qual), [])))))
        known, inputs = _catalog(cfg, graph)
        if reach is None:
            reach = _reach_context(cfg)
        files = _catch_files(cfg, graph, sources) if reach else {}
        header = dict(reach=reach) if files else {}
        for path, edit in edits.items():
            files.setdefault(path, dict(points=[]))['edits'] = edit
    groups = {}
    for point in points:
        if point['anchored']:
            groups.setdefault(point['name'], []).append(point)
    from .cells import OTHER
    shared = {point['id']: (list(point['consts']), list(point['labels'])) for point in points}
    for point in points:
        peers = [other for other in groups.get(point['name'], ()) if other is not point] if point['anchored'] else []
        consts = point.pop('consts') + [value for other in peers for value in shared[other['id']][0]]
        labels = sorted(set(point.pop('labels')).union(*(shared[other['id']][1] for other in peers)))
        point.update(numbers=sorted({value for value in consts if type(value) in (int, float) and math.isfinite(value)}), strings=labels + [OTHER] if labels else [],
                     bounds=sorted({value for value in consts if isinstance(value, (int, float)) and not isinstance(value, bool)}),
                     copies=[dict(id=other['id'], fn=other['fn'], params=other['params'])
                             for other in peers])
    for point in points:
        files.setdefault(point['file'], dict(points=[]))['points'].append(point)
    return dict(key=key, root=cfg.root.as_posix(), baseline=commit, limit=LIMIT, files=files, unplanned=unplanned,
                touched=sorted(touched), known=known, inputs=inputs, old_parameters=took, **header)


def _binding_edited(cfg, graph, rel, skip, old_sources, modules):
    """Whether this change edits the binding a copy's reason names (`BINDING`: `uses imported or mutable binding
    firstWeekDay`), so that the copy, whose source cannot be sealed, may answer otherwise: what binds that name in
    the copy's file (`_binding_spelling`: a module-level `let` and its assignments, an import) or, for a name imported
    from a project file, that file's binding of the imported name differs between the baseline (`old_sources`, the
    changed files' baseline bytes) and now."""
    if not skip.startswith(BINDING) or not old_sources:
        return False
    name = skip[len(BINDING):]
    files = {module: path for path, module in modules.items()}
    imported = next((facts.get('dependencies', ()) for path, _, facts in graph._kinds('dependencies') if path == rel), ())
    homes = [(rel, name)] + [(files[row['resolved']], row['name']) for row in imported
                             if row['kind'] == 'import' and row['alias'] == name and row['resolved'] in files]
    return any(_binding_spelling(old_sources[path], path, bound) != _binding_spelling((cfg.root / path).read_bytes(), path, bound)
               for path, bound in homes if path in old_sources)


def _plan_input(issue):
    """One input finding in the plan's existing JSON form (`_issue` reads it back)."""
    return dict(dataclasses.asdict(issue), nodes=sorted(issue.nodes), files=sorted(issue.files), fresh=sorted(issue.fresh))


def _catalog(cfg, graph):
    """(known entries, input findings) of .flowguard/known.toml and rules.toml for the plan: the valid entries with
    their sites resolved on the map (`sources.catalog_sites`) and the findings of an invalid file, entry or site, both
    as JSON (`_known`, `_issue` read them back)."""
    from dataclasses import asdict
    from . import sources
    if not sources.catalog_files(cfg):
        return [], []
    found = sources.catalog(cfg)
    entries, unresolved = sources.catalog_sites(graph, found.known.values())
    known = [dict(asdict(entry), sites=list(entry.sites), nodes=sorted(entry.nodes), files=sorted(entry.files),
                  resolved=[[sorted(nodes), sorted(files)] for nodes, files in entry.resolved]) for entry in entries]
    inputs = [_plan_input(issue) for issue in [*found.issues, *unresolved]]
    return known, inputs


def _known(fields):
    """A known entry of the plan (`_catalog`) as `sources.Known`."""
    from .sources import Known
    return Known(**dict(fields, sites=tuple(fields['sites']), nodes=frozenset(fields['nodes']), files=frozenset(fields['files']),
                        resolved=tuple((frozenset(nodes), frozenset(files)) for nodes, files in fields['resolved'])))


def _issue(fields):
    """An input finding of the plan (`_catalog`) as `health.Issue`: a place that names several places is a tuple."""
    from .health import Issue
    parts = tuple((function, tuple(place) if isinstance(place, list) else place, what, step) for function, place, what, step in fields['parts'])
    return Issue(**dict(fields, nodes=frozenset(fields['nodes']), files=frozenset(fields['files']), fresh=frozenset(fields['fresh']),
                        detail=tuple(fields['detail']), parts=parts))


OFF = 'no edited functions, agreement calls or ledger catches to observe in this package'


def _unloadable(cfg):
    """Whether an intent file of the project does not load (`loader.load`'s errors, the red load lines of `judge`)."""
    from .config import intent_files
    from .loader import load
    return bool(intent_files(cfg)) and bool(load(cfg).errors)


def prepare(root, package=None):
    """{'status': 'on', 'plan', 'adapter', 'seconds', 'started'} with this vitest run's plan and lease stamp, or
    {'status': 'off', 'reason',
    'seconds'} for a run that has nothing to observe (no in-package edits or ledger catches, no `same NAME` mark outside
    test code, and no test-side one this change edits or whose constant it alters), a baseline commit, no static test
    wired in its package (`package`, the folder of its vitest config; the root when not given) and nothing else only
    its report says for this change: an invalid known.toml or rules.toml, or a known entry whose sites the change
    touches, which then gets a report without observations when the change edits TS/JS declarations, and an intent
    file that does not load (`judge`'s red load line) when the change edits TS/JS declarations or an intent file.
    A refused retired-language comment or site also needs a report, even without a TS/JS change.
    The first line is always printed (D12): a run whose package has the static test wired prints that test's
    map checks in its block (design 4.7), and a run without a baseline commit (outside Git, before the first commit, a
    recorded task start this repository lacks) compares its same-name copies as pytest does and says in its title
    that nothing was compared with a baseline (D13). A run that is on notes its start in its package's slot of the last
    runs (`cache.stamp_start`), which its report replaces. Each preparation leases its plan (`cache.keep_last`),
    and only plans without active leases are eligible for removal. A lease expires after 24 hours. vitest shows a
    successful preparation's stderr nowhere, so the waits of this
    preparation for the map cache's write lock that passed CACHE_NOTICE (`LOCK_WAITS`, whose stderr line `check
    --static` and pytest show) are kept in that note, the note's own wait among them, and the report's first line says
    them: only this package's runs write its slot, under the cache's write lock, so of two packages that both waited
    each says its own wait and one that did not wait says none."""
    from . import anchors, cache
    from .config import load_config
    from ..map.common import LOCK_WAITS, atomic_write_text
    from ..map.inventory import list_files
    from ..structure.readers.registry import RETIRED_SOURCE_STEP
    started = time.perf_counter()
    since = len(LOCK_WAITS)             # this run's waits for the cache's write lock are those after these
    cfg = load_config(root)
    commit, label, kind = _baseline(cfg)
    differs = _differs(cfg, commit) if commit else []
    changed = [rel for rel in differs if _ecma(rel)]
    paths = list_files(cfg.root)
    retired = [_plan_input(issue) for issue in cache.retired_declaration_inputs(cfg)]
    if comments := anchors.retired_source_issues(cfg.root, paths):
        from .cli import _index_findings
        findings, _ = _index_findings(anchors.Index((), comments), old=frozenset())
        retired.extend(_plan_input(issue) for issue in findings)
    # Same-name functions are always planned, including runs without a source change.
    reach = _reach_context(cfg)
    key = _key(cfg, commit or label or '', changed, kind or 'none', paths=paths, retired=retired, reach=reach)
    path = cfg.cache / 'vitest' / f'plan-{key}.json'
    # Without a baseline commit no diff names the files a plan has read, so such a plan is made again on every run.
    data = _held_plan(path) if commit is not None else None
    if data is None:
        data = plan(cfg, commit, changed, key, reach=reach)
        data['inputs'].extend(retired)
        data.update(baseline=label, baseline_kind=kind)
        path.parent.mkdir(parents=True, exist_ok=True)
    # In a package without the static test only the report says these for an edit of TS/JS declarations, as it did
    # when every changed function was observed.
    touched, files = set(data['touched']), set(differs)
    reported = bool(touched) and bool(data['inputs'] or any(touched.intersection(entry['nodes']) or files.intersection(entry['files'])
                                                            for entry in data['known']))
    refused = bool(retired) or any(issue['step'] == RETIRED_SOURCE_STEP for issue in data['inputs'])
    observe = any(entry['points'] or _inside(cfg, file, package) for file, entry in data['files'].items())
    on = bool(observe or data['unplanned'] or reported or refused or commit is None or _wired(cfg, package))
    if not on and (touched or any((cfg.root / rel).is_relative_to(cfg.intent) for rel in differs)):
        # an intent file that does not load is a red line only the report says (`judge`), read again on each run as
        # the plan holds no intent file
        on = _unloadable(cfg)
    scope = cache.vitest_scope(cfg, package)
    # The run's report replaces its start note; one that never reports (killed, timed out) leaves it, and show --last
    # says so above the package's earlier lines. Each active run leases this plan, independent of the package note.
    preparation_stamp = time.time() if on else None
    cache.keep_last(cfg, started=(scope, preparation_stamp, 'vitest', since) if on else None, plan=path)
    data['prepare_seconds'] = time.perf_counter() - started
    atomic_write_text(path, json.dumps(data, ensure_ascii=False))
    if not on:
        return dict(status='off', reason=OFF, seconds=data['prepare_seconds'])
    return dict(status='on', plan=path.as_posix(), adapter=(ADAPTER / 'index.mjs').as_posix(),
                seconds=data['prepare_seconds'], started=preparation_stamp)


def _baseline(cfg):
    """(the commit a vitest run compares with, the commit its title names, and its kind; each None outside Git):
    vitest records no baseline, so before the first `check --static` (or pytest, or the brief) of a task HEAD stands
    in, and the title says so (`cache.task_baseline`); a recorded task start this repository lacks is no commit."""
    from . import cache
    from ..map.common import git_common_directory, git_run
    if git_common_directory(cfg.root) is None:
        return None, None, None
    label, kind = cache.task_baseline(cfg)
    if kind == 'missing':
        return None, label, kind
    found = git_run(cfg.root, 'rev-parse', '-q', '--verify', (label or 'HEAD') + '^{commit}', allowed=(0, 1))
    commit = None if found.returncode else found.stdout.decode().strip()
    return commit, commit, kind


def _held_plan(path):
    """The plan at `path` as JSON, or None when there is none: not made yet, or removed after its preparation (by
    hand, or by a later preparation once no active lease names it, `cache.keep_last(plan=)`), where a preparation makes
    it and a report says that it is gone."""
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None


# ---- init: wire the plugin into the vitest config ---------------------------------------------------

GENERATED = INIT_MARK + ': FlowGuard\'s execution side for vitest (minimal: vitest, ESM).'
MODULE = GENERATED + '''
// The vitest config imports this file and lists flowguard() in its plugins: two lines marked `flowguard: vitest`.
// Delete those two lines to undo. Only a vitest run loads FlowGuard (vitest sets VITEST before it reads the
// config): `vite build`, `vite` and `vite preview` get no plugin and start no Python, nor does a build or server
// that a test starts (in a vitest worker, VITEST_WORKER_ID is set, also for its child processes), and the plugin
// applies only to the servers vitest itself starts, so the software itself is never changed. In a vitest run it
// records functions marked `flowguard: same NAME`, entries to edited functions, and catches in ledger scope. Otherwise it adds
// only the closing block if flowguard.static.test.mjs is next to this file, there is no baseline commit,
// known.toml or rules.toml has a line for the change or an intent file does not load.
// Comparison runs after the tests, and FlowGuard's lines follow the test summary. Python is found as flowguard.static.test.mjs finds it: FLOWGUARD_PYTHON, then the
// interpreter that ran `flowguard init` on this machine, recorded in @RECORDED@ (git-ignored), then `python3`,
// `python` and, on Windows, `py -3`. When none finds the FlowGuard project package, the
// run gets no plugin and one notice, and the tests run as they would without FlowGuard; with FLOWGUARD_PYTHON
// set, that interpreter must import flowguard.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, @ROOT@);
const RECORDED = path.join(ROOT, ...@RECORDED@.split('/'));
const PACKAGE_PROBE = @PACKAGE_PROBE@;

function interpreters() {
  if (process.env.FLOWGUARD_PYTHON) return [[process.env.FLOWGUARD_PYTHON]];
  const listed = fs.existsSync(RECORDED) ? [[fs.readFileSync(RECORDED, 'utf8').trim()]] : [];
  listed.push(['python3'], ['python']);
  if (process.platform === 'win32') listed.push(['py', '-3']);
  return listed;
}

export default async function flowguard() {
  if (!process.env.VITEST || process.env.VITEST_WORKER_ID) return null;
  const tried = [];
  for (const [command, ...prefix] of interpreters()) {
    const run = spawnSync(command, [...prefix, '-c', PACKAGE_PROBE, 'flowguard.intent.vitest', 'prepare', '--root', ROOT, '--package', HERE], {
      cwd: ROOT, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    });
    const output = ((run.stdout || '') + (run.stderr || '')).trimEnd();
    if (run.error || output.startsWith('FlowGuard interpreter lookup:') || /^ModuleNotFoundError: No module named '?flowguard'?$/.test(output)) {
      tried.push([command, ...prefix].join(' ') + ': ' + (run.error ? run.error.message : output.split('\\n').pop()));
      continue;
    }
    if (run.status !== 0) throw new Error('FlowGuard vitest preparation exit ' + run.status + ':\\n' + output);
    const answer = JSON.parse(run.stdout.trim().split('\\n').pop());
    if (answer.status !== 'on') return null;
    const { flowguardPlugin } = await import(pathToFileURL(answer.adapter).href);
    return flowguardPlugin({ plan: answer.plan, python: [command, ...prefix], root: ROOT, prepareSeconds: answer.seconds,
      runStarted: answer.started });
  }
  if (process.env.FLOWGUARD_PYTHON) {
    throw new Error('FlowGuard: FLOWGUARD_PYTHON cannot import flowguard for the vitest execution side; set it to '
      + 'the interpreter FlowGuard is installed in. Tried:\\n' + tried.join('\\n'));
  }
  console.warn('FlowGuard is not installed here, so this vitest run has no FlowGuard checks; the tests run as without '
    + 'it. Tried:\\n' + tried.join('\\n'));
  return null;
}
'''
CONFIGS = [f'{stem}.config.{ext}' for stem in ('vitest', 'vite') for ext in ('ts', 'mts', 'js', 'mjs', 'cts', 'cjs')]
MARK = 'flowguard: vitest'
IMPORT = "import flowguard from './flowguard.vitest.mjs'; // " + MARK + " (python -m flowguard init; delete this line and flowguard() to undo)"


DEFAULT_INCLUDE = ('**/*.{test,spec}.?(c|m)[jt]s?(x)',)      # vitest's test.include and test.exclude when a config names none
DEFAULT_EXCLUDE = ('**/node_modules/**', '**/.git/**')
_DEFAULT_LISTS = {'configDefaults.include': DEFAULT_INCLUDE, 'defaultInclude': DEFAULT_INCLUDE,
                  'configDefaults.exclude': DEFAULT_EXCLUDE, 'defaultExclude': DEFAULT_EXCLUDE}
_UNREAD_TEST_KEYS = {'root', 'dir', 'projects', 'workspace'}       # the files of such a config are another folder's


def _glob(pattern):
    """A regex for a vitest (picomatch) glob of the syntax read here: `**`, `*`, `?`, `[...]`, `{a,b}` and the extglobs
    `?(a|b)`, `*(..)`, `+(..)`, `@(..)`; None for any other (a negation, `!(..)`, an escape)."""
    out, groups, at = [], [], 0
    closers = {'?': ')?', '*': ')*', '+': ')+', '@': ')'}
    while at < len(pattern):
        char = pattern[at]
        if char in '!\\':
            return None
        if char in closers and pattern[at + 1:at + 2] == '(':
            out.append('(?:')
            groups.append(closers[char])
            at += 2
            continue
        if pattern.startswith('**/', at) and (at == 0 or pattern[at - 1] == '/'):
            out.append('(?:[^/]*/)*')
            at += 3
        elif pattern.startswith('**', at):
            out.append('.*')
            at += 2
        elif char == '*':
            out.append('[^/]*')
            at += 1
        elif char == '?':
            out.append('[^/]')
            at += 1
        elif char == '[':
            end = pattern.find(']', at + 1)
            if end < 0:
                return None
            out.append('[' + re.escape(pattern[at + 1:end]) + ']')
            at = end + 1
        elif char == '{':
            out.append('(?:')
            groups.append(')')
            at += 1
        elif char in ',|' and groups:
            out.append('|')
            at += 1
        elif char in '})' and groups:
            out.append(groups.pop())
            at += 1
        else:
            out.append(re.escape(char))
            at += 1
    return None if groups else re.compile(''.join(out))


def _literal_list(node, source):
    """The strings of a config's array of string literals and of vitest's default lists spread into it
    (`...configDefaults.include`); None for anything else."""
    from ..structure.readers.common import text
    while node is not None and node.type in ('as_expression', 'satisfies_expression', 'parenthesized_expression'):
        node = node.named_children[0]
    if node is None or node.type != 'array':
        return None
    found = []
    for item in node.named_children:
        if item.type == 'string' and all(child.type == 'string_fragment' for child in item.named_children):
            found.append(text(item, source)[1:-1])
        elif item.type == 'spread_element' and text(item.named_children[0], source) in _DEFAULT_LISTS:
            found.extend(_DEFAULT_LISTS[text(item.named_children[0], source)])
        elif item.type != 'comment':
            return None
    return found


def _object_pairs(node, source):
    from ..structure.readers.common import text
    if node is None or node.type != 'object':
        return None
    found = {}
    for item in node.named_children:
        key = item.child_by_field_name('key') if item.type == 'pair' else None
        if key is not None and key.type in ('property_identifier', 'string'):
            found[text(key, source).strip('\'"')] = item.child_by_field_name('value')
        elif item.type not in ('comment', 'method_definition'):
            return None             # a spread, a shorthand or a computed key: what it holds is not read here
    return found


def _config_object(folder):
    from ..structure.readers.common import parse, text
    from ..structure.readers.registry import language_for
    config = next((file for file in CONFIGS if (folder / file).is_file()), None)
    if config is None:
        return None, None, None, None
    source, tree = parse((folder / config).read_bytes(), language_for(config))
    root = tree.root_node
    value = next((statement.child_by_field_name('value') for statement in root.named_children
                  if statement.type == 'export_statement' and any(child.type == 'default' for child in statement.children)), None)
    if value is not None and value.type == 'call_expression' and text(value.child_by_field_name('function'), source) == 'defineConfig':
        arguments = value.child_by_field_name('arguments').named_children
        value = arguments[0] if len(arguments) == 1 else None
    return config, source, root, _object_pairs(value, source)


def adapter_registered(folder):
    """Whether the effective config registers the generated FlowGuard Vitest plugin."""
    from ..structure.readers.common import text

    path = folder / 'flowguard.vitest.mjs'
    if not path.is_file() or not path.read_text(encoding='utf-8-sig').startswith(GENERATED):
        return False
    _, source, root, top = _config_object(folder)
    if root is None or root.has_error or top is None:
        return False
    plugins = top.get('plugins')
    if plugins is None or plugins.type != 'array':
        return False
    calls_adapter = any(
        child.type == 'call_expression'
        and text(child.child_by_field_name('function'), source) == 'flowguard'
        and not child.child_by_field_name('arguments').named_children
        for child in plugins.named_children
    )
    if not calls_adapter:
        return False
    for statement in root.named_children:
        if statement.type != 'import_statement' or any(child.type == 'type' for child in statement.children):
            continue
        module = text(statement.child_by_field_name('source'), source)
        if module not in ("'./flowguard.vitest.mjs'", '"./flowguard.vitest.mjs"'):
            continue
        if any(clause.type == 'import_clause'
               and any(item.type == 'identifier' and text(item, source) == 'flowguard'
                       for item in clause.named_children)
               for clause in statement.named_children):
            return True
    return False


def static_test_runs(folder, name):
    """Whether vitest started in `folder` runs the test file `name` there, by the test.include and test.exclude of
    the config it reads there (vitest.config.*, then vite.config.*; vitest's defaults for a list the config does not
    name, and with no config, where init writes one with the defaults): (True, config, include) or (False, config,
    include), `config` the file's name or None; (None, config, ()) when init cannot read that from the config: its
    default export is no object literal (or defineConfig of one), a list is no literal of strings or vitest's
    default lists, a glob has syntax not read here (`_glob`), or the config names its own root, dir, projects or
    workspace."""
    config, source, _, top = _config_object(folder)
    if config is None:
        return True, None, DEFAULT_INCLUDE
    unread = None, config, ()
    if top is None or 'root' in top:
        return unread
    test = top.get('test')
    lists = {} if test is None else _object_pairs(test, source)
    if lists is None or _UNREAD_TEST_KEYS & lists.keys():
        return unread
    include = _literal_list(lists['include'], source) if 'include' in lists else list(DEFAULT_INCLUDE)
    exclude = _literal_list(lists['exclude'], source) if 'exclude' in lists else list(DEFAULT_EXCLUDE)
    if include is None or exclude is None:
        return unread
    taken, left = ([_glob(glob.removeprefix('./')) for glob in globs] for globs in (include, exclude))
    if None in taken or None in left:
        return unread
    runs = any(pattern.fullmatch(name) for pattern in taken) and not any(pattern.fullmatch(name) for pattern in left)
    return runs, config, tuple(include)


def wire(cfg, package, *, write=Path.write_text):
    """Write `flowguard.vitest.mjs` next to package.json and add it to the vitest config; the text init prints."""
    import os
    folder = package.parent
    data = json.loads(package.read_text(encoding='utf-8-sig'))
    named = {**(data.get('dependencies') or {}), **(data.get('devDependencies') or {})}
    if 'vitest' not in named and 'vitest' not in str((data.get('scripts') or {}).get('test', '')):
        return f'{cfg.rel(package)} does not use vitest: the execution side is not wired there.'
    target = folder / 'flowguard.vitest.mjs'
    if target.exists() and not target.read_text(encoding='utf-8').startswith(GENERATED):
        raise ValueError(f'{target}: an existing file has this name; rename it, then run init again')
    relative = os.path.relpath(cfg.root, folder).replace(os.sep, '/')
    text = (MODULE.replace('@ROOT@', json.dumps(relative)).replace('@RECORDED@', json.dumps(RECORDED_PYTHON))
            .replace('@PACKAGE_PROBE@', json.dumps(NPM_PACKAGE_PROBE)))
    write(target, text, encoding='utf-8', newline='\n')
    config = next((folder / name for name in CONFIGS if (folder / name).is_file()), None)
    if config is None:
        config = folder / 'vitest.config.mjs'
        write(config, INIT_MARK + ": vitest's defaults plus FlowGuard's execution side; "
                          "delete this file to undo.\nimport { defineConfig } from 'vitest/config';\n" + IMPORT + "\n"
                          "export default defineConfig({ plugins: [flowguard()] }); // " + MARK + "\n", encoding='utf-8', newline='\n')
        return f'Generated {cfg.rel(target)} and {cfg.rel(config)}: vitest runs FlowGuard\'s execution side (delete both to undo).'
    text = config.read_text(encoding='utf-8')
    manual = (f'add these two lines to {cfg.rel(config)} yourself: {IMPORT}  and  flowguard(), as the first entry of plugins')
    if 'flowguard.vitest.mjs' in text:
        return f'Generated {cfg.rel(target)}; {cfg.rel(config)} already lists flowguard().'
    if config.suffix in ('.cjs', '.cts') or 'module.exports' in text:
        return f'Generated {cfg.rel(target)}; {cfg.rel(config)} is CommonJS and the execution side supports ESM configs only: {manual}'
    imports = list(re.finditer(r'^import\b[^;]*?;?[ \t]*$', text, re.M | re.S))
    at = imports[-1].end() if imports else 0
    patched = text[:at] + ('\n' if at else '') + IMPORT + ('\n' if not at else '') + text[at:]
    plugins = re.search(r'\bplugins\s*:\s*\[', patched)
    define = re.search(r'\bdefineConfig\(\s*\{', patched)
    if plugins:
        patched = patched[:plugins.end()] + 'flowguard() /* ' + MARK + ' */, ' + patched[plugins.end():]
    elif define:
        # The entry gets a line of its own: what followed `defineConfig({` on its line moves to the next line, so the
        # line comment never swallows it (a one-line config) and deleting the marked line undoes the edit.
        rest = patched[define.end():]
        if not re.match(r'[ \t]*(?:\r?\n|$)', rest):
            rest = rest.lstrip(' \t')
            rest = ('\n' if rest.startswith('}') else '\n  ') + rest
        patched = patched[:define.end()] + '\n  plugins: [flowguard()], // ' + MARK + rest
    else:
        return f'Generated {cfg.rel(target)}; no plugins list or defineConfig({{ in {cfg.rel(config)}: {manual}'
    write(config, patched, encoding='utf-8', newline='')
    return (f'Wired FlowGuard\'s execution side into {cfg.rel(config)} through {cfg.rel(target)} '
            f'(two lines marked `{MARK}`; delete them to undo).')


# ---- report -----------------------------------------------------------------------------------------

def _utc_date(milliseconds):
    from datetime import UTC, datetime, timedelta
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    if -62135596800000 <= milliseconds <= 253402300799999:
        return epoch + timedelta(milliseconds=milliseconds)
    # JavaScript Date also represents ISO extended years. Shift by whole Gregorian cycles to format those exactly.
    cycle, remainder = divmod(milliseconds - 946684800000, 146097 * 86400000)
    date = datetime(2000, 1, 1, tzinfo=UTC) + timedelta(milliseconds=remainder)
    year = date.year + 400 * cycle
    written = f'{year:04d}' if 0 <= year <= 9999 else f'{year:+07d}'
    return {'$date': written + _iso_date(date)[4:]}


def _iso_date(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _raised(error):
    type_name, name = error['type'], error['name']
    return type_name if type_name == name else f'{type_name} ({name})'


class _UndefinedReturn:
    """A result distinct from null, a string, a thrown exception and a missing observation."""
    def __repr__(self):
        return 'undefined'


_UNDEFINED_RETURN = _UndefinedReturn()


def value(encoded):
    """A recorded value in Python: numbers, strings, booleans, None (null or legacy $undef), undefined, datetimes, lists,
    dicts; a thrown error is cells.Raised; unseen data is None with `unseen` set by the caller."""
    from datetime import datetime
    from . import cells as C
    if isinstance(encoded, list):
        return [value(item) for item in encoded]
    if not isinstance(encoded, dict):
        return encoded
    if len(encoded) == 1 and encoded.get('$undefined') is True:
        return _UNDEFINED_RETURN
    if '$num' in encoded:
        return float(encoded['$num'].replace('Infinity', 'inf'))
    if '$undef' in encoded:
        return None
    if '$date' in encoded:
        return _utc_date(encoded['$date'])
    if '$threw' in encoded:
        return C.Raised(Exception(f'{_raised(encoded["$threw"])}: {encoded["$threw"]["message"]}'))
    if '$big' in encoded:
        return int(encoded['$big'])
    if '$set' in encoded:
        return frozenset(json.dumps(item, sort_keys=True) for item in encoded['$set'])
    if '$map' in encoded:
        return tuple(sorted((json.dumps(k, sort_keys=True), json.dumps(v, sort_keys=True)) for k, v in encoded['$map']))
    return {key[1:] if key.startswith('$$') else key: value(item) for key, item in encoded.items()}


def _same(left, right):
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def case_class(point, inputs):
    """The case class of one replayed input: each varied input against the constants its function compares
    (`days<3`, `days=3`, `3<days<10`, `days>10`), a compared string or `other`, a boolean or date as it is."""
    from . import cells as C
    parts, bounds, labels = [], point['bounds'], set(point['strings'])
    for name, encoded in inputs:
        item = value(encoded)
        if isinstance(item, float) and not math.isfinite(item):
            parts.append(f'{name}={item}')
        elif isinstance(item, (int, float)) and not isinstance(item, bool) and bounds:
            if item in bounds:
                parts.append(f'{name}={C.show(item)}')
            elif item < bounds[0]:
                parts.append(f'{name}<{C.show(bounds[0])}')
            elif item > bounds[-1]:
                parts.append(f'{name}>{C.show(bounds[-1])}')
            else:
                low, high = max(b for b in bounds if b < item), min(b for b in bounds if b > item)
                parts.append(f'{C.show(low)}<{name}<{C.show(high)}')
        elif isinstance(item, str):
            parts.append(f'{name}={C.show(item)}' if item in labels else f'{name}=other')
        else:
            parts.append(f'{name}={C.show(item)}')
    return ', '.join(parts)


def _observations(directory, interrupted=(), *, unreadable=None):
    records = []
    for path in sorted(Path(directory).glob('obs-*.jsonl')):
        if path.name in interrupted:
            try:
                raw = path.read_bytes()
            except (PermissionError, FileNotFoundError) as error:
                if unreadable is None:
                    raise
                unreadable.append(f'read interrupted observations from {path}: {error}')
                continue
            # The worker reported a failed append to this file. Only a newline commits an observation.
            raw = raw.rpartition(b'\n')[0]
        else:
            raw = path.read_bytes()
        # JSON strings can contain Unicode line separators. Only the JSONL write's LF ends a record.
        records.extend(json.loads(line) for line in raw.split(b'\n') if line.strip())
    return records


def _visible(text):
    """Project text cannot start a new line or inject control characters into a report."""
    return text if text.isprintable() else repr(text)[1:-1]


def _test_labels(labels):
    from collections import Counter

    labels = {task: _visible(label) for task, label in labels.items()}
    copies = Counter(labels.values())
    return {task: f'{label} [{_visible(task)}]' if copies[label] > 1 else label for task, label in labels.items()}


def _observed_details(cfg, records):
    """The reported Vitest test identities and input-only refusals per observation point, and the points whose
    recording stopped at twenty distinct inputs: a later call of theirs was neither recorded nor counted."""
    observed, refusals, stopped = {}, {}, set()
    for record in records:
        for point, tests in record.get('function_tests', {}).items():
            observed.setdefault(point, {}).update(tests)
        for point, count in record.get('argument_refusals', {}).items():
            if type(count) is not int or count <= 0:
                raise ValueError('a Vitest argument refusal count must be a positive integer')
            refusals[point] = refusals.get(point, 0) + count
        stopped.update(record.get('recording_stopped', ()))
    result = {}
    for point, tests in observed.items():
        labels = {task: f'{cfg.rel(Path(location["file"]))}::{location["name"]}' for task, location in tests.items()}
        result[point] = sorted(_test_labels(labels).values())
    return result, refusals, stopped


def _counterexample(point, records):
    """The order in which the rows of a same-name comparison are read for the input to print: the one closest
    to an input a test actually used (the same booleans, strings and dates first, then the smallest numeric
    distance; year=2025 next to the test's 2026, not a representative far away like year=0), then the smallest
    magnitude, as before."""
    from datetime import datetime
    used = [dict(zip(point['params'], record['args'])) for record in records]
    def number(item):
        return isinstance(item, (int, float)) and not isinstance(item, bool)
    def size(item):
        return abs(item) if number(item) and math.isfinite(item) else math.inf if number(item) else 0
    def apart(name, item, seen):
        if name not in seen:
            return 1, 0.0
        mine, theirs = value(item), value(seen[name])
        if number(mine) and number(theirs):
            finite = math.isfinite(mine) and math.isfinite(theirs)
            return 0, abs(mine - theirs) if finite else 0.0 if _same(item, seen[name]) else math.inf
        if isinstance(mine, datetime) and isinstance(theirs, datetime):
            return 0, abs((mine - theirs).total_seconds()) / 86400
        return int(not _same(item, seen[name])), 0.0
    def key(row):
        nearest = min(((sum(apart(name, item, seen)[0] for name, item in row['in']),
                        sum(apart(name, item, seen)[1] for name, item in row['in'])) for seen in used), default=(0, 0.0))
        return nearest, [size(value(item)) for _, item in row['in']]
    return key


def _inside(cfg, rel, package):
    """Whether a file belongs to the package whose vitest run this is (every file without one)."""
    return package is None or (cfg.root / rel).resolve().is_relative_to(Path(package).resolve())


def shifted(point, args):
    """Why the baseline version of a point takes the arguments `args` as other parameters ('' when it takes them as the
    same): JS/TS passes arguments by position, so a call fits both versions when every position it fills has the same
    parameter name in both (a trailing parameter added or left out keeps it; a required one inserted first does not:
    Planning Tool G80, `businessPersonLabel(record)` became `(kind, record)`). A parameter only renamed counts as
    another one. The reason's head is the same for every function, which the block's summary counts as one
    (`signals._reason`); both versions follow in parentheses (`show --last`)."""
    from .signals import parameters_differ
    now, was = point['params'], point['old_params']
    if all(now[index] == was[index] for index in range(min(len(args), len(now), len(was)))):
        return ''
    return parameters_differ(f'{point["fn"]}({", ".join(was)})', f'{point["fn"]}({", ".join(now)})')


def _omitted_recording_files(records, tried):
    """Keep actual test files for omitted inputs, using the same JSON identity as the selected inputs."""
    picked = {json.dumps(args) for args in tried}
    sources = {}
    for record in records:
        key = json.dumps(record['args'])
        if key in picked:
            continue
        files = sources.setdefault(key, set())
        file = record.get('test_file')
        if isinstance(file, str) and file.isprintable():
            files.add(file)
    return tuple(sources.values())


def _copy_cut_followup(cfg, package, cut, *, static_reported):
    """Use a file a Vitest task actually recorded in this package, without quoting test names or input values."""
    import os
    from .signals import MORE

    folder = Path(package).resolve() if package else cfg.root
    observed = cut.get('recording_files', ())
    names = {}
    for file in set().union(*observed):
        path = Path(file)
        if not path.is_absolute() or not path.is_relative_to(folder) or '..' in path.parts:
            continue
        resolved = Path(os.path.realpath(path))
        if resolved.is_relative_to(folder) and os.path.isfile(resolved):
            names[file] = path.relative_to(folder).as_posix()
    files = sorted(set(names.values()))
    unknown = sum(not any(file in names for file in locations) for locations in observed)
    details = []
    if unknown:
        details.append(f'recording test file unavailable for {unknown} omitted input{"s" if unknown != 1 else ""}')
    if files:
        details.append('recorded by Vitest file selectors: ' + ', '.join(files))
    view = MORE + ' --full'
    if not files:
        return details, view
    first = files[0]
    here = '' if folder == cfg.root else f' from {cfg.rel(folder)}'
    partial = len(files) > 1 or bool(unknown)
    if (os.environ.get('npm_lifecycle_event') == 'test'
            and os.environ.get('npm_lifecycle_script', '').strip() == 'vitest run'
            and Path(os.environ.get('npm_package_json', '')) == folder / 'package.json'
            and re.fullmatch(r'[A-Za-z0-9._][A-Za-z0-9._/-]*', first)):
        static = f' {STATIC_TEST}' if static_reported and os.path.isfile(folder / STATIC_TEST) else ''
        follow = f'{"start with" if partial else "run"} npm test -- {first}{static}{here}'
    else:
        follow = f'{"start with" if partial else "rerun only"} the Vitest file {first}{here}'
    if partial:
        follow += f'; {view}'
    return details, follow


def _sealed_context(worker):
    """The runtime that runs the comparison. A launcher on PATH may select a different Node per project."""
    import os
    import subprocess
    from .. import __version__

    executable = shutil.which('node')
    if not executable:
        raise FileNotFoundError('node')
    node = Path(executable).resolve(strict=True)
    runtime = os.environ.get('FLOWGUARD_VITEST_NODE')
    if not runtime or node != Path(json.loads(runtime)[0]):
        # Older adapters and direct calls have no matching runtime identity.
        runtime = subprocess.check_output([executable, '-p', 'JSON.stringify([process.execPath,process.versions])'],
                                          encoding='utf-8', timeout=30)
    info = node.stat()
    settings = [os.environ.get(name) for name in ('NODE_OPTIONS', 'NODE_ICU_DATA', 'TZ', 'LANG', 'LC_ALL', 'LC_TIME')]
    context = [__version__, _digest(worker.read_bytes()), runtime, str(node), info.st_dev, info.st_ino,
               info.st_size, info.st_mtime_ns, info.st_ctime_ns, settings, time.tzname]
    return executable, _digest(json.dumps(context).encode())


def _sealed_outcomes(cfg, jobs):
    import subprocess
    from .cache import sealed_job_memo

    if not jobs:
        return {}, 0
    worker = ADAPTER / 'sealed.mjs'
    executable, context = _sealed_context(worker)
    with sealed_job_memo(cfg) as memo:
        saved = memo.get('values') if memo.get('context') == context else None
        if not isinstance(saved, dict) or memo.get('digest') != _digest(json.dumps([context, saved]).encode()):
            saved = {}
        outcomes = {key: saved[key] for key in jobs if key in saved}
        missing = [key for key in jobs if key not in outcomes]
        if missing:
            run = subprocess.run([executable, str(worker)], input=json.dumps([jobs[key] for key in missing]),
                                 capture_output=True, text=True, check=True, timeout=max(30, len(missing) * 0.4))
            answers = json.loads(run.stdout)
            if len(answers) != len(missing):
                raise ValueError('sealed comparison returned the wrong number of results')
            outcomes.update(zip(missing, answers))
        if missing or len(outcomes) != len(saved):
            # A refusal, error or interruption is never proof that a later comparison can be omitted.
            values = {key: answer for key, answer in outcomes.items() if 'value' in answer}
            memo.clear()
            if values:
                memo.update(context=context, values=values, digest=_digest(json.dumps([context, values]).encode()))
    return outcomes, len(missing)


def closed_rows(data, records, *, cfg=None):
    """Compare source-only functions after the session, using real JSON inputs and copy neighbours. Returns the
    rows, the reasons by point, the reasons of real calls by point (a call the test made that was not recorded or
    could not run; a copy neighbour that gives NaN is none), by same name what the input limit left out
    (`signals.copy_inputs`) with the actual recording files when available, the number of sealed jobs sent to Node,
    and the selected shared inputs for each group."""
    from .signals import copy_inputs
    points = {point['id']: point for entry in data['files'].values() for point in entry['points']}
    actual, groups, reasons, real = {}, {}, {}, {}
    for record in records:
        if record.get('reason'):
            reasons.setdefault(record['id'], []).append(record['reason'])
            real.setdefault(record['id'], set()).add(record['reason'])
        elif 'args' in record:
            actual.setdefault(record['id'], []).append(record)
    for point in points.values():
        if point['anchored']:
            groups.setdefault(point['name'], []).append(point)
    shared, cuts = {}, {}
    for name, peers in groups.items():
        if len(peers) < 2:
            continue
        # The same union as the pytest side, on the positions of the arguments.
        recorded = [record for peer in peers for record in actual.get(peer['id'], ())]
        inputs, cut = copy_inputs([dict(enumerate(record['args'])) for record in recorded],
                                  [number for peer in peers for number in peer['numbers']], LIMIT, preserve_order=True)
        shared[name] = [[row[index] for index in sorted(row)] for row in inputs]
        if cut['recorded']:
            cut['recording_files'] = _omitted_recording_files(recorded, shared[name])
        cuts[name] = cut
    # JS can observe property order even inside nested arguments. Use the same identity for input
    # selection, real calls and peer lookups, and keep each point's own calls first.
    selected = {name: {json.dumps(args): args for args in samples} for name, samples in shared.items()}
    calls, wanted, jobs, keys = {}, {}, {}, {}
    for ident, point in points.items():
        calls[ident] = {json.dumps(item['args']): item['args'] for item in actual.get(ident, ())}
        wanted[ident] = calls[ident] | selected.get(point['name'], {})
        for prior in (False, True):
            source, why = (point['old_source'], point['old_skip']) if prior else (point['source'], point['skip'])
            if why:
                # without a baseline nothing is compared with one, which the title says (D13)
                if not prior or why not in (point['skip'], NO_BASELINE):
                    reasons.setdefault(ident, []).append(('baseline: ' if prior else '') + why)
                continue
            code = _digest(json.dumps([source, point['call']]).encode())
            for key, args in wanted[ident].items():
                if prior and (why := shifted(point, args)):
                    # its baseline takes these arguments as other parameters: never run, so never a changed line
                    reasons.setdefault(ident, []).append(why)
                    if key in calls[ident]:
                        real.setdefault(ident, set()).add(why)
                    continue
                identity = _digest((code + key).encode())
                keys[ident, prior, key] = identity
                jobs[identity] = dict(source=source, fn=point['call'], args=args)
    outcomes, sent = _sealed_outcomes(cfg, jobs)

    def outcome(ident, prior, key):
        identity = keys.get((ident, prior, key))
        if identity is None:
            return {'$missing': 1}
        result = outcomes[identity]
        why = result.get('reason')
        if 'error' in result:
            error = result['error']
            missing = re.fullmatch(r'(\S+) is not defined', error['message'])
            if error['name'] == 'ReferenceError' and (missing or error['message'].startswith('uses ')):
                why = 'uses ' + missing[1] if missing else error['message']
            elif error['name'] == 'EvalError':
                why = error['message']
            else:
                return {'$threw': error}
        if why:
            reason = ('baseline: ' if prior else '') + _visible(why)
            reasons.setdefault(ident, []).append(reason)
            if key in calls[ident]:
                real.setdefault(ident, set()).add(reason)
            return {'$missing': 1}
        return result['value']
    rows = {}
    for ident, point in points.items():
        rows[ident] = []
        for key, args in wanted[ident].items():
            now = outcome(ident, False, key)
            if isinstance(now, dict) and '$missing' in now:
                continue
            old = outcome(ident, True, key)
            rows[ident].append(dict(
                **{'in': list(zip(point['params'], args))}, now=now, old=old,
                actual=key in calls[ident], call_key=key,
                same=key in selected.get(point['name'], ()),
                copies={copy['id']: outcome(copy['id'], False, key) for copy in point['copies']},
                old_copies={copy['id']: outcome(copy['id'], True, key) for copy in point['copies']}))
    return rows, reasons, real, cuts, sent, shared


def _plain(encoded):
    """A recorded value (read by `value`) as the 4.3 lines spell it with `signals.value_text`: numbers, strings,
    booleans and None as they are; a thrown error {'raises': 'Name: message'}; a date its ISO text; a set or a map
    its JSON items as a list."""
    from datetime import datetime
    from . import cells as C
    def spelled(item):
        if isinstance(item, C.Raised):
            return {'raises': str(item.error)}
        if isinstance(item, datetime):
            return {'$date': _iso_date(item)}
        if isinstance(item, frozenset):
            return [json.loads(member) for member in sorted(item)]
        if isinstance(item, tuple):
            return [[json.loads(key), json.loads(member)] for key, member in item]
        if isinstance(item, list):
            return [spelled(member) for member in item]
        if isinstance(item, dict):
            return {key: spelled(member) for key, member in item.items()}
        return item
    return spelled(value(encoded))


def _shown(encoded):
    from .signals import value_text
    return value_text(_plain(encoded), ecma=True)


def _rule_shown(item):
    from datetime import datetime
    from .cells import show_value
    return _shown(item) if item is None or type(item) in (bool, datetime) else show_value(item)


def _recorded_rule_calls(point, records, kinds):
    """Pair each recorded call's own arguments and return value. A sealed row's actual flag identifies
    a recorded input only. Its answer came from replay, even when the call raised. The decision can
    depend on fields of other rules sharing its key."""
    usable, reasons = [], []
    for record in records:
        if record.get('reason'):
            reasons.append(record['reason'])
        elif record.get('raised'):
            reasons.append('a call raised without a recorded exception value')
        elif 'result' not in record:
            reasons.append('a call has no recorded result')
        else:
            inputs = {name: value(item) for name, item in zip(point['params'], record.get('args', ()))}
            if all(name in inputs and kind.accepts(inputs[name]) for name, kind in kinds.items()):
                usable.append(({name: inputs[name] for name in kinds}, value(record['result'])))
            else:
                reasons.append(f'observation lacks the inputs this decision reads ({", ".join(kinds)})')
    return usable, reasons


def judge(cfg, data, records, package=None, named=frozenset(), *, function_tests=None, static_reported=False,
          argument_refusals=None, recording_stopped=frozenset(), recording_complete=True, tests_ran=False,
          finished=True, partial=False):
    """What this run found, as the 4.3 block reads it (`delivered`): `delivery` holds same-name copies as family
    'same' (one member per input: red where this change broke a pair that agreed at the baseline, before where the
    copies already differed on that input, `signals.copy_partition`), the changed line of each planned function (a
    same-name function, or a rule's home) whose sealed run answers a recorded input differently than its baseline
    does, the rules bound to observed points (red
    where the code disagrees; their source through the gate of `Engine.run_rules`: red where this change broke it,
    before where it already failed at task start), an intent file that does not load and an invalid known.toml or
    rules.toml (red), one not compared item per point, copy group or rule that could not be compared, with its
    reasons, and what the change touches. `known` are the plan's known entries; `agreed` the same names whose copies
    this run compared on every copy and found to agree. A same-name function no test reached is listed as unreached,
    or with the reason its source cannot be sealed, only when this change edits it or writes its mark (R99); so is a
    rule's home this change edits. A new or edited rule without calls at an unchanged home is not compared.
    Unreached is one `not checked in this run` line per function, `NAME (file:line) not
    reached by any test`, named as pytest names it (`same:NAME`, else `rule:ID`, its detail the rules whose home it is),
    where the run proves it: its selected ordinary tests finished, every worker's recording was complete
    (`recording_complete`), and either the recorder of
    the function was installed in a worker whose tests ran and none of them entered it (`function_tests`), or a
    worker reported the tests it ran (`tests_ran`) and none loaded the module of a function whose recorder that module
    installs (its `test_coverage`); otherwise it stays the not compared item it was. A test-side mark the plan holds as a possible rule's home (`plan`) is judged
    only where a loaded rule binds it. `package`
    is the folder of the vitest run: a point in another package cannot be reached by its tests and is not listed as
    unreached. `named` are the same names whose copies this run's map checks already name as taking different
    parameters (`anchors._index`, `static_lines`): their red is that line alone, and no line of this run says it again.
    Where they do not, copies that take different parameters and answered apart are one line of this run, old where
    they took these parameters at the task start (the plan's `old_parameters`, `owners.old_parameters`), as the map
    checks judge them. `argument_refusals` counts actual input-only rejections, apart from the original reasons.
    A complete group comparison can move them to the saved comparison note when the recorder completed, and none of
    the group's copies is in `recording_stopped` (a call after its twenty recorded inputs was neither compared nor
    counted, so its copies are never summarised as agreeing and each refusal keeps its not compared item)."""
    from ..map.common import git_blob
    from . import cache, signals
    from .anchors import _declaration_changes
    from .engine import CONFLICT, Engine, PredicateError, outcome_eq
    from .health import LINES_ONLY, Issue
    from .loader import load, refused_decisions
    from .sources import cited, parse, source_state, source_text
    model = load(cfg)
    # A decision uses every active predicate. The load error below owns a refused declaration.
    refused = refused_decisions(model)
    rules = [rule for rule in model.rules.values() if rule.decides not in refused]
    homed = {}          # function -> the rules whose home it is
    for rule in rules:
        for home in rule.homes:
            if getattr(home, 'vitest_home', False):
                homed.setdefault(home.anchor.target, set()).add(rule.id)
    # A test-side mark is planned as a possible rule's home (`plan`): only one a loaded rule binds is a point here.
    data = dict(data, files={file: dict(entry, points=[point for point in entry['points']
                                                         if point['anchored'] or point['id'] in homed])
                             for file, entry in data['files'].items()},
                unplanned=[item for item in data['unplanned'] if item.get('anchored', False) or item['id'] in homed])
    points = {point['id']: point for entry in data['files'].values() for point in entry['points']}
    affected = {ident for ident, point in points.items() if point['changed'] or point.get('binding_edited')}
    argument_refusals = argument_refusals or {}
    function_tests = function_tests or {}
    function_tests = {ident: tests for ident, tests in function_tests.items()
                      if ident in points and _inside(cfg, points[ident]['rel'], package)}
    said_unreached = set()

    def unreached(ident):
        # The recorder of the function was installed in a worker that ran tests, and none of them entered it; or no
        # worker that ran tests loaded its module, which would have installed it. Without a complete recording, or a
        # worker that reported its tests, an absent entry may be a lost recording, never evidence of no call.
        if not finished or not recording_complete or calls.get(ident):
            return False
        if ident in function_tests:
            return not function_tests[ident]
        return tests_ran and bool(points[ident].get('test_coverage'))

    def not_reached(ident):
        # one line per function, by the identity pytest gives it (`plugin._unreached`): its same group, else the
        # first rule whose home it is; the detail names every rule whose home it is
        if ident in said_unreached:
            return
        said_unreached.add(ident)
        point, rules = points[ident], sorted(homed.get(ident, ()))
        name = f'same:{point["name"]}' if point['anchored'] else f'rule:{rules[0]}'
        lines.append(signals.unreached(name, ident, point['name'], f'{point["rel"]}:{point["target_line"]}', rules,
                                       selected=partial))
    started = time.perf_counter()
    rows, reasons_by_point, real_reasons, cuts, jobs, shared = closed_rows(data, records, cfg=cfg)
    sealed_seconds = time.perf_counter() - started
    calls = {}
    for record in records:
        calls.setdefault(record['id'], []).append(record)
    called = calls.keys() | argument_refusals.keys()
    issues, lines, unchecked = [], [], {}
    edited = set(data['touched'])           # the declarations this change adds, edits or removes
    def skipped(subject, reasons, *, function='', places=(), needs_review=False, members=()):
        entry = unchecked.setdefault((subject, function), dict(places=(), reasons=[], needs_review=False, affected=False))
        entry['places'] = tuple(dict.fromkeys((*entry['places'], *places)))
        entry['reasons'].extend(reason for reason in reasons if reason not in entry['reasons'])
        entry['needs_review'] |= needs_review
        entry['affected'] |= function in affected or any(member in affected for member in members)
    for item in data['unplanned']:
        if _inside(cfg, item['rel'], package):
            where = f'{item["rel"]}:{item["line"]}'
            skipped(f'{item["name"]} ({where})', [item['reason']], function=item['id'], places=(where,),
                    needs_review=item.get('anchored', False))
    for ident, point in points.items():
        where = f'{point["rel"]}:{point["target_line"]}'
        subject = f'{point["name"]} ({where})'
        collected = [dict(row, label=case_class(point, row['in'])) for row in rows.get(ident, ())]
        reasons = list(reasons_by_point.get(ident, []))
        rejected_input = ident in argument_refusals
        if rejected_input:
            # Keep the existing fallback wording until the copy group's comparison can account for these calls.
            reasons.insert(0, _NON_JSON_OBSERVATION)
        if point['skip']:
            reasons.append(point['skip'])
        rows[ident] = collected
        copy_only = any(copy['id'] == ident for other in points.values() for copy in other['copies']
                        if other['id'] in called)
        if ident not in called and not collected:
            # A copy no test reached that this change leaves as it was is an old matter, not this change's (R99),
            # whether or not its source can be sealed: its sealed source is compared (`changed`), and the map's
            # fingerprint of its code (`touched`) tells an edit of one that cannot be sealed, as `binding_edited`
            # tells an edit of the binding its reason names.
            old = point['anchored'] and not copy_only and not (point['changed'] or point['marked'] or point['binding_edited']
                                                               or ident in edited)
            if old:
                continue
            replay_reasons = [reason for reason in reasons if not reason.startswith('baseline: ')]
            if copy_only and replay_reasons:
                # This copy had no real call but replay of another copy's input could not run here.
                skipped(subject, replay_reasons, function=ident, places=(where,))
            elif point['skip'] and _inside(cfg, point['rel'], package):
                skipped(subject, [point['skip']], function=ident, places=(where,))
            elif point['anchored'] and not copy_only and _inside(cfg, point['rel'], package):
                if unreached(ident):
                    not_reached(ident)
                else:
                    reason = 'a test called it but no result was recorded' if function_tests.get(ident) else signals.UNREACHED
                    skipped(subject, [reason], function=ident, places=(where,))
            continue
        if not collected or not point['changed']:
            # Unchanged, it is compared only as a copy: when some of its inputs ran, a copy neighbour that did not
            # (a source number taken as a year that gives NaN) leaves nothing uncompared; a real call still does.
            shown = reasons if not collected else [reason for reason in reasons if reason in real_reasons.get(ident, ())
                                                    or (rejected_input and reason == _NON_JSON_OBSERVATION)]
            if shown:
                skipped(subject, shown, function=ident, places=(where,))
            continue
        actual_rows = [row for row in collected if row['actual']]
        raised = {json.dumps(record['args']) for record in calls.get(ident, ()) if record.get('raised')}
        def replayed_error(row):
            return (isinstance(row['old'], dict) and '$threw' in row['old'] and _same(row['old'], row['now'])
                    and row['call_key'] not in raised)
        compared = [row for row in actual_rows if not (isinstance(row['old'], dict) and '$missing' in row['old'])
                    and not replayed_error(row)]
        if any(replayed_error(row) for row in actual_rows):
            reasons.append('both versions raised the same exception')
        changes = [row for row in compared if not _same(row['old'], row['now'])]
        if changes:
            line = signals.changed_line(point['fn'], ident, point['rel'], point['target_line'],
                                        [({name: _plain(item) for name, item in row['in']}, _plain(row['old']), _plain(row['now']))
                                         for row in changes], len(compared), ecma=True)
            if point['why']:
                # a rule's home is a test-side mark here (`plan`), not pytest's home that no flowguard comment names:
                # the detail's last line names the rules whose home it is and why it was compared
                bound = ', '.join(f'rule {identifier}' for identifier in sorted(homed[ident]))
                line = dataclasses.replace(line, detail=(*line.detail, f'the home of {bound}: compared because {point["why"]}'))
            lines.append(line)
            # A change on one input says nothing about a failed replay of another real test call.
            failures = [why for why in reasons if why in real_reasons.get(ident, ()) and signals.sealed_verdict(why)]
            if failures:
                skipped(subject, failures, function=ident, places=(where,))
        elif reasons or {row['label'] for row in compared} != {row['label'] for row in actual_rows}:
            # a replayed case class none of whose inputs could be compared is no evidence that it did not change
            skipped(subject, reasons or ['a case class could not be compared at the baseline'], function=ident, places=(where,))
    # Same-name copies share replayed inputs. Each input is judged on its own against the copies at the
    # baseline: an old disagreement on one input cannot hide a pair newly broken on another (design 4.5).
    for name, left in cuts.items():
        if cut := signals.copy_cut(name, LIMIT, left):
            members = [point for point in points.values() if point['name'] == name and point['anchored']]
            places = tuple(f'{point["rel"]}:{point["target_line"]}' for point in members)
            details, followup = _copy_cut_followup(cfg, package, left, static_reported=static_reported)
            line = signals.unfinished_copy_comparison(name, [cut.removeprefix(name + ': '), *details],
                                                       followup, places=places)
            lines.append(dataclasses.replace(line, coverage_affected=any(point['id'] in affected for point in members)))
    handled, agreed, compared_new, stopped_agreed = set(), set(), set(), set()
    comparisons = []
    missing = lambda answer: isinstance(answer, dict) and '$missing' in answer
    threw = lambda answer: isinstance(answer, dict) and '$threw' in answer
    unplanned_groups = {item['name'] for item in data['unplanned'] if item.get('anchored')} if argument_refusals else set()
    for ident, point in sorted(points.items(), key=lambda pair: pair[0] not in called):
        name = point['name']
        if not point['copies'] or name in handled:
            continue
        handled.add(name)
        group = [ident, *(copy['id'] for copy in point['copies'])]
        places = {target: f'{points[target]["rel"]}:{points[target]["fn"]}' for target in group}     # the 4.3 places
        reference = next((places[target] for target in group if points[target].get('owner')), None)
        samples = [row for row in rows.get(ident, ()) if row['same']]
        recorded_inputs = {}
        for target in group:
            for record in calls.get(target, ()):
                if 'args' not in record:
                    continue
                key = json.dumps(record['args'])
                files = recorded_inputs.setdefault(key, set())
                file = record.get('test_file')
                if isinstance(file, str) and file.isprintable():
                    files.add(file)
        current_rows, compared_inputs = [], []
        rejected = (sum(argument_refusals.get(target, 0) for target in group)
                    if argument_refusals and recording_complete else 0)
        compared_keys = set() if rejected else None
        # JS/TS passes arguments by position: copies whose parameter names differ at a position an input fills
        # (a check of one project beside a projection of projects) are given it as different inputs; a TS/JS comment
        # declares no other names (`same NAME` alone)
        params = {target: points[target]['params'] for target in group}
        apart = set()
        for row in sorted(samples, key=_counterexample(point, [record for record in calls.get(ident, ()) if 'args' in record])):
            apart |= {frozenset((places[one], places[other])) for one in group for other in group
                      if any(params[one][index] != params[other][index]
                             for index in range(min(len(row['in']), len(params[one]), len(params[other]))))}
            inputs = ', '.join(f'{key}={signals.input_text(_plain(item), ecma=True)}' for key, item in row['in'])
            old = [(target, answer) for target, answer in [(ident, row['old']), *row['old_copies'].items()]
                   if points[target]['old_skip'] not in (ABSENT, NO_BASELINE)]
            answers = [(places[ident], row['now'])]
            answers.extend((places[target], answer) for target, answer in row['copies'].items() if not missing(answer))
            # Put null first in a disagreement involving it, whichever copy supplied the input.
            answers.sort(key=lambda result: result[1] is not None)
            if len(answers) < 2:
                continue
            if all(threw(answer) for _, answer in answers) and all(_same(answer, answers[0][1]) for _, answer in answers):
                if row['call_key'] in recorded_inputs:
                    test_files = []
                    for file in sorted(recorded_inputs[row['call_key']]):
                        path = Path(file)
                        if path.is_absolute() and '..' not in path.parts and path.is_relative_to(cfg.root):
                            test_files.append(path.relative_to(cfg.root).as_posix())
                    skipped(point['name'], ['all copies raised the same exception'], places=(*places.values(), *test_files),
                            needs_review=True, members=group)
                    continue
            if len(answers) == len(group):
                compared_inputs.append(inputs)
                if compared_keys is not None and not any(threw(answer) for _, answer in answers):
                    compared_keys.add(row['call_key'])
            current_rows.append((inputs, answers, {places[target]: (answer, threw(answer)) for target, answer in old if not missing(answer)},
                                 {places[target] for target, answer in old if missing(answer)}))
        fresh, old, unknown = signals.copy_partition(current_rows, _same, _shown, owner=reference, total=len(group),
                                                     words=signals.copy_says)
        differ = any(kept[3] & apart for kept in (*fresh, *old))     # copies of other parameters answered apart
        if differ:
            # where such copies disagree, one line says they take different parameters: red where a line of theirs is,
            # and a line that also shows copies of the same parameters apart keeps those
            text, step = signals.copies_parameters([(places[target], f'({", ".join(params[target])})'
                                                     + (f': {points[target]["returns"]}' if points[target]['returns'] else ''))
                                                    for target in group])
            line = ('', text, step, {pair for kept in (*fresh, *old) for pair in kept[3] & apart})
            # red where this change made them take different parameters, by the baseline's facts as in every runner
            red = point['name'] not in data['old_parameters']
            fresh, old = ([(where, said, then, pairs - apart) for where, said, then, pairs in lines if pairs - apart]
                          for lines in (fresh, old))
            if point['name'] not in named:      # else the map checks' line of this run says it
                fresh, old = ([line, *fresh], old) if red else (fresh, [line, *old])
        if fresh or old:
            issues.append(signals.copies_issue(point['name'], fresh, old, places=list(places.values()),
                                               files={points[target]['rel'] for target in group}))
        if unknown:
            skipped(point['name'], [f'the baseline of a copy could not run; now on {where}: {text}' for where, text, _, _ in unknown],
                    places=tuple(places.values()), needs_review=True, members=group)
        if not compared_inputs:
            continue
        new = all(points[target]['old_skip'] == ABSENT for target in group)
        if new:
            compared_new.update(group)
        if fresh or old or unknown or differ:
            continue
        agreed.add(name)
        if recording_stopped.intersection(group):
            stopped_agreed.add(name)    # checked, but a call after a copy's twenty inputs went uncompared: not `ran`
        summary = ''
        if (compared_keys and name not in named and name not in unplanned_groups
                and not recording_stopped.intersection(group)
                and not cuts[name]['recorded'] and not cuts[name]['numbers']
                and compared_keys == {json.dumps(args) for args in shared[name]}
                and all(new and reason == 'baseline: ' + ABSENT
                        for target in group for reason in reasons_by_point.get(target, ()))):
            summary = signals.copy_recording_summary(name, len(compared_keys), rejected)
            for target in group:
                if target not in argument_refusals:
                    continue
                member = points[target]
                subject = f'{name} ({member["rel"]}:{member["target_line"]})'
                entry = unchecked.get((subject, target))
                if entry:
                    entry['reasons'] = [reason for reason in entry['reasons'] if reason != _NON_JSON_OBSERVATION]
        if new:
            count = len(compared_inputs)
            said = f'same {name} compared on {count} input{"s" if count != 1 else ""}: agree'
            if recording_stopped.intersection(group):
                # a call after a copy's twenty recorded inputs was neither compared nor counted: no agreement is said
                said = said.removesuffix(': agree') + ": a copy's recording stopped at 20 inputs, its later calls not compared"
            comparisons.append('new since the baseline (its history is not compared); ' + (summary or said))
            comparisons.extend(f'    ({inputs})' for inputs in compared_inputs)
        elif summary:
            comparisons.append(summary)
    # Rule comparisons use the calls recorded at each home. Copies share replay inputs above.
    engine = Engine(model)
    # a rule's source is judged with this run's comparison commit, as in pytest: none outside Git, before the first
    # commit or for a recorded task start this repository lacks (whose commit the title still names)
    commit = None if data['baseline_kind'] == 'missing' else data['baseline']
    engine.baseline = commit
    # The plan survives intent edits. Compare just the changed declarations bound to planned functions.
    touched_files = frozenset(_differs(cfg, commit)) if commit else frozenset()
    declarations = {model.file_of[name] for target, names in homed.items() if target in points for name in names}
    changes = _declaration_changes(cfg, declarations & touched_files, lambda file: git_blob(cfg.root, commit, file),
                                   additions=True)
    changed_rules = {name for name, _ in changes}
    for error in model.errors:
        place = f'{error["file"]}:{error["line"]}'
        what, step = signals.load_step(error['msg'])
        issues.append(signals.finding('input', signals.load_finding_name(place, what), f'load {place}', [what], step,
                                      places=(place,), files=(error['file'],)))
    rule_targets, checked_rules, planned_rules, partial_rules = set(), set(), set(), set()
    for rule in rules:
        homes = [home for home in rule.homes if getattr(home, 'vitest_home', False) and home.anchor.target in points]
        if not homes:
            continue
        if (rule.id in changed_rules and len(homes) == len(rule.homes)
                and all(points[home.anchor.target]['anchored'] for home in homes)):
            planned_rules.add(f'rule:{rule.id}')
        elif len(homes) < len(rule.homes):
            partial_rules.add(f'rule:{rule.id}')
        rule_targets.update(home.anchor.target for home in homes)
        declared = f'{model.file_of[rule.id]}:{rule.line}'
        sites = [f'{points[home.anchor.target]["rel"]}:{points[home.anchor.target]["fn"]}' for home in homes]
        whats, at = [], []
        # The source gate of `Engine.run_rules`: a source this change broke (rule.<id> missing or invalid, its words
        # gone, a request superseded in this task) is red, one already broken at task start before; the rule's
        # expectations are checked as pytest's intent items check them. An unconfirmed source (assumed:, a request
        # not stored) adds nothing here, as before.
        state, reason = source_state(engine, rule, rule.quote)
        if state == 'red':
            whats.append(signals.ascii_text(reason))
        elif state == 'before':
            said = signals.ascii_text(reason)
            issues.append(Issue(f'source:{rule.id}', LINES_ONLY, f'source {rule.id}', f'source {rule.id}: {said}', signals.BEFORE_STEP,
                                files=frozenset({model.file_of[rule.id]}), family='source', subject=f'source {rule.id}',
                                parts=(('', declared, said, signals.BEFORE_STEP),), detail=(said,)))
        for home, site in zip(homes, sites):
            ident = home.anchor.target
            point = points[ident]
            if ident not in called and not function_tests.get(ident):
                if (point['test_coverage'] or rule.id in changed_rules) and _inside(cfg, point['rel'], package):
                    if point['recordable'] and unreached(ident):
                        not_reached(ident)
                    else:
                        subject = f'{point["name"]} ({site})'
                        why = f'no comparable observation of {subject}' if point['recordable'] else f'{subject} {point["skip"]}'
                        skipped(f'rule {rule.id}', [why],
                                places=(declared, site), needs_review=True, members=(ident,))
                continue
            if not point['recordable']:
                continue  # The point's own line explains why it could not be observed.
            usable, reasons = _recorded_rule_calls(point, calls.get(ident, ()), engine.kinds(rule.decides))
            if ident in argument_refusals:
                reasons.append(_NON_JSON_OBSERVATION)
            if ident in recording_stopped:
                reasons.append('recording stopped at 20 inputs, later calls not compared')
            compared_rule = False
            for cell, actual in usable:
                try:
                    expected = engine.effective(rule, cell)
                except PredicateError as error:
                    whats.append(str(error).removeprefix(rule.id + ': '))   # a predicate failing on an observed cell is red, as in pytest
                    at.append(site)
                    break
                if expected is CONFLICT or expected is None:
                    continue
                compared_rule = True
                if outcome_eq(expected, actual):
                    continue
                fields = ' '.join(f'{name}={_rule_shown(item)}' for name, item in sorted(cell.items()))
                whats.append(f'{fields} -> rule {_rule_shown(expected)}, code {_rule_shown(actual)} at {site}')
                at.append(site)
                break
            else:
                if not compared_rule and not reasons:
                    reasons.append('no rule result for the recorded inputs' if usable else 'no recorded result')
            if reasons:
                skipped(f'rule {rule.id}', [f'{point["name"]} ({site}) {reason}' for reason in reasons],
                        places=(declared, site), needs_review=True, members=(ident,))
            elif compared_rule:
                checked_rules.add((f'rule:{rule.id}', ident))
        if whats:
            # One red line per rule (D30), its first step from `signals.rule_steps`, the others and the owner's words in
            # its detail, as pytest says a rule's red.
            steps = [step.rstrip('; ') for step in signals.rule_steps(rule.id, at or sites or [rule.id + ' binding'], declared, whats)]
            source = cited(parse(rule.source), cfg)
            issues.append(signals.finding('rule', f'rule:{rule.id}', f'rule {rule.id}', whats, steps[0] if steps else '',
                                          places=tuple(dict.fromkeys((declared, *at, *sites))), files=(model.file_of[rule.id],),
                                          detail=[*steps, f'{rule.id} source: {source_text(source, cfg, engine.archive)}']))
    issues += [_issue(fields) for fields in data['inputs']]
    for (_, function), entry in unchecked.items():
        if function in compared_new:
            entry['reasons'] = [reason for reason in entry['reasons'] if reason != 'baseline: ' + ABSENT]
    for (subject, function), entry in unchecked.items():
        if entry['reasons']:
            point = points.get(function, {})
            hard = entry['needs_review'] or function in rule_targets or point.get('anchored', False)
            line = signals.not_compared(subject, entry['reasons'], function=function, places=entry['places'],
                                        needs_review=hard)
            lines.append(dataclasses.replace(line, coverage_affected=entry['affected']))
    # What the change touches: the files it changed (read now: an intent file's or a document's change does not
    # change the plan), the TS/JS declarations whose code it added, changed or removed (not a change of what a function
    # reads alone, which changes its sealed text), and the members of same-name copies one of whose files it changed
    # (a before line needs that, 4.7). A known entry's own sites are read by the catalog as in pytest (D31: an edit of
    # a site's text, a comment or its spacing too, touches it; `owners.Change.edited`).
    touched = set(data['touched'])
    touched |= {part[0] for issue in issues if issue.family == 'same' and issue.files & touched_files for part in issue.parts}
    # How far HEAD lies after a recorded task start is read now, by the one git call of pytest's title, and not
    # kept in the plan, whose key is the commit and its kind: the title says it as pytest's does.
    kind = data['baseline_kind']
    start = cache.task_start(cfg) if kind == 'task' else (None, None, None)
    changed = [point for point in points.values() if point['changed']]
    return dict(baseline=data['baseline'], baseline_kind=kind,
                baseline_ahead=start[2] if start[:2] == (data['baseline'], 'task') else None,
                delivery=signals.delivery(issues, lines, touched_functions=touched, touched_files=touched_files,
                                          ran={f'same:{name}' for name in agreed - stopped_agreed}),
                known=[_known(fields) for fields in data['known']], agreed=agreed, checked_rules=checked_rules,
                comparisons=comparisons, function_tests=function_tests, planned_rules=planned_rules, partial_rules=partial_rules,
                jobs=jobs, sealed_seconds=sealed_seconds,
                changed=len(changed), changed_files=len({point['rel'] for point in changed}))


def delivered(result):
    """(lines, ignored, said) of a judged run (`judge`) through `signals.deliver`, with the plan's known entries: one
    naming same-name copies this run compared on every copy and found to agree is `known fixed?` (the delivery's
    `ran` names them; only a vitest run compares TypeScript copies). `said` are the known entries one of the lines
    speaks for."""
    from . import signals
    part = result['delivery']
    lines, ignored = signals.deliver(part['issues'], touched_functions=part['touched_functions'], touched_files=part['touched_files'],
                                     known=result['known'], ran=part['ran'], extra=part['lines'])
    red = {line.name for line in lines if line.kind == 'red'}
    said = {line.name for line in lines if line.kind in ('known', 'known fixed?')}
    said |= {f'known.{entry.id}' for entry in result['known'] if entry.finding in red}
    return lines, ignored, said


SESSION = 'report.json'           # in the observations folder: what the session test judged, for the teardown
PLAN_GONE = "the calls this vitest run recorded"    # not compared when the run's plan is gone (`report`)
STATIC = 'static.json'            # in the observations folder: the map checks of flowguard.static.test.mjs (signals.last_run)
STATIC_TEST = 'flowguard.static.test.mjs'       # the static test init writes next to a vitest package.json


def static_lines(observations):
    """The saved map checks of this vitest run (the `signals.last_run` payload with its `title_parts` that
    `check --static` writes for flowguard.static.test.mjs into the observations folder), its lines as `signals.Line`;
    None when the static test did not run in it. The report reads its lines, seconds and ignored count."""
    from .signals import KINDS, Line, RuleSiteQuote
    path = Path(observations) / STATIC
    if not path.is_file():
        return None
    saved = json.loads(path.read_text(encoding='utf-8'))
    lines = [Line(**dict(line, places=tuple(line['places']), detail=tuple(line['detail']),
                         rule_site=RuleSiteQuote(**line['rule_site']) if line.get('rule_site') else None))
             for line in saved['lines']]
    for line in lines:
        if line.kind not in KINDS:
            raise ValueError(f'{path}: {line.name}: kind {line.kind!r} is not one of signals.KINDS')
    return dict(saved, lines=lines)


def merged(own, static, said, stated=frozenset()):
    """The block's lines: this run's, then those of the map checks (`static_lines`), each (kind, name, function) once
    and in KINDS order; a known entry this run already speaks for (`said`) keeps this run's line only, except that a
    `known fixed?` of the map checks is always listed (D8) and replaces this run's `known` line of its entry: the map
    checks judged that entry's finding in the whole project and found it gone, while this run's line only says that
    the change touches the entry's sites (no check of this run judges a family the map checks run). An entry whose
    finding a red line of the map checks states (`stated`: this change added it, and the red names the entry in its
    detail, as `signals.deliver` keeps a new finding red) has no `known` line of this run beside it."""
    from .signals import KINDS
    fixed = {line.name for line in static if line.kind == 'known fixed?'}
    unique = {}
    for line in [*(line for line in own if not (line.kind == 'known' and line.name in fixed | stated)),
                 *(line for line in static if not (line.kind == 'known' and line.name in said))]:
        unique.setdefault((line.kind, line.name, line.function), line)
    return sorted(unique.values(), key=lambda line: KINDS.index(line.kind))


def _wired(cfg, package):
    """Whether the package of this vitest run has the static test init writes (which, when it runs in this run,
    saves its map checks into the observations folder)."""
    path = (Path(package) if package else cfg.root) / STATIC_TEST
    return path.is_file() and path.read_text(encoding='utf-8-sig').startswith(INIT_MARK)


def _unreported_backlog(cfg, package, commit):
    """Inventory, unchecked agreements and archive notices when the static test did not run."""
    from contextlib import closing
    from ..structure import build
    from . import anchors, cache, ledger, owners, signals, sources

    if not commit:
        return signals.standing_backlog((), ledger.unreviewed_production(cfg)), (), 0.0, ()
    changed = _differs(cfg, commit)
    if not changed:
        inventory = cache.structure_inventory(cfg, baseline=commit, with_expiry=True)
        if inventory is not None:
            structure, expired = inventory
            backlog = signals.standing_backlog(structure, ledger.unreviewed_production(cfg), expired=expired)
            return backlog, (), 0.0, sources.request_changes(cfg, commit)
    relevant = any(_inside(cfg, rel, package) for rel in changed)
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        inventory = cache.structure_inventory(cfg, baseline=commit, build=graph.stats['build'], with_expiry=True)
        unchecked, seconds, recorded = (), 0.0, None
        if inventory is None:
            snapshot = owners.static_findings(cfg, graph, anchors.collect(graph), commit, coverage=relevant)
            inventory = snapshot.summary['backlog'], snapshot.summary.get('backlog_expired', ())
            unchecked, seconds = snapshot.unchecked, snapshot.coverage_seconds
            recorded = [line for line in snapshot.lines if line.name.startswith(sources.RECORDED_REQUEST)]
            with graph.con:
                cache.save_structure(graph.con, snapshot.summary)
        elif relevant:
            started = time.perf_counter()
            change = owners.Change(cfg, graph, commit)
            unchecked = anchors.unchecked_agreements(change, anchors.collect(graph), change.touched())
            seconds = time.perf_counter() - started
        structure, expired = inventory
        backlog = signals.standing_backlog(structure, ledger.unreviewed_production(cfg, graph), expired=expired)
        if recorded is None:
            recorded = sources.request_changes(cfg, commit)
        return backlog, unchecked, seconds, recorded


def report(root, plan_path, observations, package=None, *, in_test=False, worker_input=None):
    """Judge one run. The adapter carries its verdict by Vitest's result channel, including a failed observation sink."""
    from .differences import display
    from ..map.common import atomic_write_text

    if worker_input is not None:
        verdict = _report_once(root, plan_path, observations, package, worker_input=worker_input)
        display(json.dumps(verdict, ensure_ascii=False))
        return verdict['status']
    # Preserve the older file receipt for direct callers of --in-test.
    saved = Path(observations) / SESSION
    if saved.is_file():
        verdict = json.loads(saved.read_text(encoding='utf-8'))
    else:
        verdict = _report_once(root, plan_path, observations, package)
        if in_test:
            atomic_write_text(saved, json.dumps(verdict, ensure_ascii=False))
    if not in_test:
        shutil.rmtree(observations)
        display(verdict['text'])
    return verdict['status']


def _report_storage_failure(error):
    """Only a full or unwritable cache can leave a completed verdict available without a saved receipt."""
    import errno
    import sqlite3
    cause = error.__cause__
    if isinstance(cause, OSError):
        return cause.errno in {errno.ENOSPC, errno.EACCES, errno.EPERM, errno.EROFS}
    code = getattr(cause, 'sqlite_errorcode', 0) or 0
    return isinstance(cause, sqlite3.Error) and (code & 0xff) in {sqlite3.SQLITE_FULL, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM}


def _worker_input(raw):
    """Read the live recorder faults and the native test evidence sent with them."""
    payload = json.loads(raw)
    if not isinstance(payload, dict) or set(payload) != {'faults', 'tests'}:
        raise ValueError('Vitest worker input needs faults and tests')
    items = payload['faults']
    if not isinstance(items, list):
        raise ValueError('Vitest observation faults must be a list')
    for fault in items:
        if not isinstance(fault, dict) or set(fault) != {'phase', 'message', 'file'} or not all(
                isinstance(value, str) for value in fault.values()):
            raise ValueError('Vitest observation fault needs its phase, message and observation file')
        if fault['file'] and not re.fullmatch(r'obs-\d+-\d+(?:-\d{20}-[0-9a-f-]{36})?\.jsonl', fault['file']):
            raise ValueError(f'not a Vitest observation file: {fault["file"]}')
    _validate_worker_tests(payload['tests'])
    return payload


def _worker_count(value):
    return type(value) is int and value >= 0


def _validate_worker_tests(tests):
    required = {'total_files', 'selection_known', 'filters', 'modules', 'end'}
    if (not isinstance(tests, dict) or not required <= tests.keys() <= required | {'agreement_failure', 'edit_variant'}
            or ('agreement_failure' in tests and tests['agreement_failure'] is not True)
            or ('edit_variant' in tests and tests['edit_variant'] is not True)
            or not isinstance(tests['selection_known'], bool)):
        raise ValueError('Vitest test evidence needs total_files, selection_known, filters, modules and end')
    total = tests['total_files']
    if total is not None and not _worker_count(total):
        raise ValueError('Vitest test file total must be a nonnegative integer or null')
    filters = tests['filters']
    if not isinstance(filters, list) or not all(isinstance(value, str) for value in filters):
        raise ValueError('Vitest test filters must be a list of strings')
    modules = tests['modules']
    if not isinstance(modules, dict):
        raise ValueError('Vitest test modules must be an object keyed by module ID')
    states = ('pending', 'passed', 'failed', 'skipped')
    for module_id, module in modules.items():
        if (not module_id or not isinstance(module, dict) or set(module) != {'project', 'file', 'state', 'errors', 'cases'}
                or not isinstance(module['project'], str) or not isinstance(module['file'], str)
                or module['state'] not in (None, 'queued', *states)
                or (module['errors'] is not None and not _worker_count(module['errors']))):
            raise ValueError('Vitest test module needs an ID, project, file, state, error count and cases')
        cases = module['cases']
        if not isinstance(cases, dict):
            raise ValueError('Vitest test cases must be an object keyed by case ID')
        for case_id, case in cases.items():
            if (not case_id or not isinstance(case, dict) or set(case) != {'name', 'state', 'name_match'}
                    or not isinstance(case['name'], str) or case['state'] not in states
                    or (case['name_match'] is not None and not isinstance(case['name_match'], bool))):
                raise ValueError('Vitest test case needs an ID, name, state and name match')
    end = tests['end']
    if end is not None and (not isinstance(end, dict) or set(end) != {'reason', 'unhandled_errors'}
                            or end['reason'] not in ('passed', 'failed', 'interrupted')
                            or not _worker_count(end['unhandled_errors'])):
        raise ValueError('Vitest test run end needs a reason and an unhandled error count')


@dataclasses.dataclass(frozen=True)
class _TestReport:
    finished: bool = True
    partial: bool = False
    note: str = ''
    details: tuple[str, ...] = ()
    explain: bool = False

    def line(self, *faults):
        from .signals import RUN_FULL_SUITE
        if not (self.explain or faults):
            return ''
        return 'tests: ' + '; '.join((*self.details, *faults)) + (f' -> {RUN_FULL_SUITE}' if self.partial else '')


def _test_report(tests, *, static_red=False):
    """Use native results for the selected ordinary files and cases. A worker can see those results before run end."""
    if tests is None:       # The older direct report protocol did not send native evidence.
        return _TestReport()
    from collections import Counter

    modules = tests['modules'].values()
    filters = set(tests['filters'])
    file_count = len({(module['project'], module['file']) for module in modules})
    total = tests['total_files']
    selection_known = tests['selection_known'] or (total is not None and file_count == total)
    outstanding_files = sum(module['state'] in (None, 'queued', 'pending') for module in modules)
    file_errors = sum(module['errors'] or 0 for module in modules)
    counts, excluded = Counter(), 0
    for module in modules:
        for case in module['cases'].values():
            if case['name_match'] is False and case['state'] == 'skipped':
                excluded += 1
            else:
                counts[case['state']] += 1
    passed, failed, skipped, pending = (counts[state] for state in ('passed', 'failed', 'skipped', 'pending'))
    reported = passed + failed + skipped
    selected = reported + pending
    end = tests['end'] or {}
    unhandled = end.get('unhandled_errors', 0)
    early = bool(end and (end['reason'] == 'interrupted' or outstanding_files or pending))
    finished = bool(selection_known and not (early or outstanding_files or pending or file_errors or unhandled))
    no_name_match = finished and excluded and not selected
    no_tests = selection_known and not file_count
    all_skipped = finished and skipped and not (passed or failed)
    fewer_files = total is not None and file_count < total
    partial = bool(filters or fewer_files or not finished or no_tests or no_name_match or all_skipped)
    only_agreement_failure = (static_red and tests.get('agreement_failure') and (end or finished)
                              and not (failed or file_errors or unhandled))

    noun = f'test file{"s" if file_count != 1 or total not in (None, 1) else ""}'
    if total is None:
        file_scope = f'{file_count} {noun} selected, total unknown' if tests['selection_known'] else 'total unknown'
    elif 'project' in filters and tests['selection_known']:
        file_scope = f'{file_count} of {total} {noun} selected in active projects'
    elif tests['selection_known']:
        file_scope = f'{file_count} of {total} {noun} selected'
    else:
        file_scope = ''
    case_selection_known = selection_known and not (outstanding_files or file_errors or filters & {'location', 'test-id', 'tags'})
    if early:
        note = 'run ended early'
        if case_selection_known and pending:
            note += f': {reported} of {selected} selected tests reported results, the rest not checked'
    elif failed:
        note = f'{failed} test{"s" * (failed != 1)} failed'
    elif no_name_match:
        note = 'no test matched the name filter'
    elif no_tests:
        note = 'no project test ran'
    elif file_errors:
        note = f'{file_errors} test file error{"s" * (file_errors != 1)}'
    elif unhandled:
        note = f'{unhandled} unhandled test run error{"s" * (unhandled != 1)}'
    elif all_skipped:
        note = 'all selected tests were skipped'
    elif partial:
        if excluded and finished and case_selection_known:
            scope = f'{selected} of {selected + excluded} tests selected'
            if filters - {'name'} or total is None:
                scope += f' in selected files{", " + file_scope if file_scope else ""}'
        else:
            scope = file_scope
        note = f'partial run ({scope})' if scope else 'partial run'
    else:
        note = 'total unknown' if total is None else ''

    details = []
    if no_name_match:
        details.append(note)
    elif reported or pending:
        details.append(f'{passed} passed, {failed} failed')
    elif no_tests or file_errors:
        details.append('no project test ran')
    else:
        details.append('no project test result reported')
    if skipped:
        details.append(f'{skipped} skipped')
    if pending:
        details.append(f'{pending} test{"s" * (pending != 1)} did not finish')
    if outstanding_files:
        details.append(f'{outstanding_files} selected test file{"s" * (outstanding_files != 1)} did not finish')
    if file_errors:
        details.append(f'{file_errors} test file error{"s" * (file_errors != 1)}')
    if unhandled:
        details.append(f'{unhandled} unhandled test run error{"s" * (unhandled != 1)}')
    if excluded:
        details.append(f'{excluded} deselected by the name filter')
    if file_scope and (total is None or fewer_files or filters - {'name'}):
        details.append(file_scope)
    return _TestReport(finished and bool(passed or failed), partial, note, tuple(details),
                       bool((failed or early or no_tests or no_name_match or all_skipped or file_errors or unhandled)
                            and not only_agreement_failure))


def _entry_hits(data, records, tests):
    """Match a worker's entries to its own native tests. A missing worker cannot prove absence."""
    labels, required = {}, set()
    for module in tests['modules'].values():
        for task, case in module['cases'].items():
            if task in labels:
                return None
            labels[task] = f'{module["file"]}::{case["name"]}'
            if case['state'] in ('passed', 'failed'):
                required.add(task)
    if not required:
        return None
    inventory = {site['id'] for entry in data['files'].values() for kind in ('reach', 'edits')
                 for site in entry.get(kind, {}).get('sites', ())}
    observed, hits = set(), {}
    for record in records:
        if 'handler_tests' not in record and 'handler_sites' not in record:
            continue
        tasks, sites = record.get('handler_tests'), record.get('handler_sites')
        if (not isinstance(tasks, list) or not isinstance(sites, dict)
                or not all(isinstance(task, str) and task in labels for task in tasks)):
            return None
        # Never merge a prior worker summary (e.g. an earlier watch run) with a new result for the same test.
        task_ids = set(tasks)
        if len(task_ids) != len(tasks) or not observed.isdisjoint(task_ids):
            return None
        observed.update(task_ids)
        for ident, entered in sites.items():
            if (ident not in inventory or not isinstance(entered, list)
                    or not all(isinstance(task, str) and task in task_ids for task in entered)):
                return None
            hits.setdefault(ident, set()).update(entered)
    # A test can skip itself after entering aroundEach. Static skips never start.
    if not required <= observed:
        return None
    return labels, required, hits


def _untested_edits(cfg, data, records, tests, report, package, problems):
    """The selected tests in this package only. A skipped transform is not evidence of a missed call."""
    from ..map.common import normalize_newlines
    from .signals import edit_summary
    edits = {Path(file): entry['edits'] for file, entry in data['files'].items()
             if 'edits' in entry and _inside(cfg, file, package)}
    if not edits:
        return None
    if problems or not tests or not report.finished:
        return dict(unavailable='incomplete Vitest test results or recordings')
    if tests.get('edit_variant'):
        return dict(unavailable='a Vitest transform changed an edited module before observation')
    if not any(edit['safe'] for edit in edits.values()):
        return dict(unavailable='no edited module has a safe entry observation point')
    observed = _entry_hits(data, records, tests)
    if observed is None:
        return dict(unavailable='missing or inconsistent Vitest worker observations')
    _, required, hits = observed
    missed, unobserved = [], set()
    for path, edit in edits.items():
        if not path.is_relative_to(cfg.root):
            return dict(unavailable=f'cannot safely observe edited functions in {path.name}')
        rel = path.relative_to(cfg.root).as_posix()
        if not edit['safe']:
            unobserved.add(rel)
            continue
        try:
            source = normalize_newlines(path.read_bytes()).removeprefix(b'\xef\xbb\xbf')
        except OSError as error:
            return dict(unavailable=f'cannot verify edited source: {error}')
        if _digest(source) != edit['sha']:
            return dict(unavailable=f'{path.name} changed during the run')
        if any(s['id'] not in hits or hits[s['id']] and hits[s['id']].isdisjoint(required) for s in edit['sites']):
            unobserved.add(rel)
        else:
            missed.extend(s['label'] for s in edit['sites'] if not hits[s['id']])
    return edit_summary(missed, unobserved)


def _catch_reach(cfg, data, records, tests, report, package, problems):
    """Only a complete, matching set of worker observations can establish that a catch was never entered."""
    from ..map.common import MapError
    from . import ledger
    if (not data or not data.get('reach') or problems or not report.finished or report.partial
            or not tests or tests['total_files'] is None):
        return None
    modules = tests['modules'].values()
    if len({(m['project'], m['file']) for m in modules}) != tests['total_files']:
        return None
    observed = _entry_hits(data, records, tests)
    if observed is None:
        return None
    labels, required, hits = observed
    # Disambiguate against all tests, including a same-name test that missed this catch.
    labels = _test_labels(labels)
    inventory, sources = {}, {}
    for filename, entry in data['files'].items():
        if reach := entry.get('reach'):
            path = Path(filename)
            if not path.is_relative_to(cfg.root):
                return None
            file = path.relative_to(cfg.root).as_posix()
            for site in reach['sites']:
                inventory[site['id']] = (file, site, reach['safe'])
            if package is None or path.is_relative_to(package):
                sources[file] = reach['source']
    if not sources:
        return None
    rows = []
    for ident, (file, site, safe) in inventory.items():
        if file not in sources:
            continue
        names = None
        if ident in hits and safe:
            # A dynamically skipped test might be the only visit. It proves neither coverage nor absence.
            entered = hits[ident]
            if not entered or not entered.isdisjoint(required):
                names = sorted(labels[task] for task in entered if task in required)
        rows.append([site['key'], site['line'], site['column'], names])
    evidence = dict(data['reach'], sources=sources, sites=rows, skipped=len(labels) - len(required))
    try:
        if ledger.reach_digest(cfg) == evidence['ledger']:
            _, changed = ledger._observed_handlers(cfg, evidence, vitest=True)
            if not changed:
                return evidence
    except (MapError, OSError, RuntimeError) as error:
        problems.append(f'catch observation: {error}')
    return None


def _report_once(root, plan_path, observations, package, *, worker_input=None):
    """Judge the run, store its lines for show --last and release its plan lease. A missing plan leaves the recorded
    calls unjudged and the static checks visible."""
    import os
    from . import anchors, cache, signals
    from .config import load_config
    from ..map.common import git_files, waited_note
    variable = 'FLOWGUARD_VITEST_PREPARE_SECONDS'
    message = f'{variable} must be set to a finite nonnegative number'
    try:
        prepare = float(os.environ[variable])
    except (KeyError, ValueError) as error:
        raise ValueError(message) from error
    if not math.isfinite(prepare) or prepare < 0:
        raise ValueError(message)
    lease_stamp = os.environ.get('FLOWGUARD_VITEST_STARTED') if worker_input is not None else None
    preparation_stamp = float(lease_stamp) if lease_stamp is not None else None
    if preparation_stamp is not None and not math.isfinite(preparation_stamp):
        raise ValueError('FLOWGUARD_VITEST_STARTED must be a finite number')
    started = time.perf_counter()
    cfg = load_config(root)
    data = _held_plan(Path(plan_path))
    static = static_lines(observations)
    faults = worker_input['faults'] if worker_input is not None else ()
    tests = worker_input['tests'] if worker_input is not None else None
    test_report = _test_report(tests, static_red=bool(static and any(line.kind == 'red' for line in static['lines'])))
    reasons = [f'{fault["phase"]}: {fault["message"]}' for fault in faults]
    records = _observations(observations, {fault['file'] for fault in faults if fault['file']}, unreadable=reasons)
    recorded = sum(record.get('record_seconds', 0) for record in records)
    hooked = sum(record.get('hook_seconds', 0) for record in records)
    sites = {}
    for record in records:
        for site, seconds in record.get('observation_seconds', ()):
            sites[site] = sites.get(site, 0.0) + seconds
    # copies the map checks of this run name as taking different parameters: their line is the one red of the group
    named = {line.name.partition(':')[2] for line in static['lines']
             if line.name.startswith('same:') and line.function == signals.PARAMETERS} if static else frozenset()
    judging = time.perf_counter()
    with cache.baseline_metadata_timing() as verification_metadata:
        if data is None:
            rel = cfg.rel(Path(plan_path))
            _, label, kind = _baseline(cfg)
            result = dict(baseline=label, baseline_kind=kind, baseline_ahead=None, known=[], agreed=set(), comparisons=[],
                          jobs=0, sealed_seconds=0.0, changed=0, changed_files=0, delivery=signals.delivery(
                lines=[signals.not_compared(PLAN_GONE, [f'its plan was removed after its preparation ({rel})'], places=(rel,))]))
        else:
            function_tests, refusals, stopped = _observed_details(cfg, records)
            result = judge(cfg, data, [record for record in records if 'id' in record], package, named,
                           function_tests=function_tests, static_reported=static is not None,
                           argument_refusals=refusals, recording_stopped=stopped, recording_complete=not reasons,
                           tests_ran=any('function_tests' in record for record in records),
                           finished=test_report.finished, partial=test_report.partial)
    edits = _untested_edits(cfg, data, records, tests, test_report, package, reasons) if data else None
    reach = _catch_reach(cfg, data, records, tests, test_report, package, reasons)
    verification = time.perf_counter() - judging - result['sealed_seconds']
    own, ignored, said = delivered(result)
    if reasons:
        own.append(signals.not_compared(signals.VITEST_RECORDING_INCOMPLETE, reasons, scope=True))
    if static is None and _wired(cfg, package):
        # D19: the static test is wired but did not report here (a filtered run, or one written by an init before 4.3);
        # the block prints this item on a line of its own (`signals.render_block`)
        rel = cfg.rel((Path(package) if package else cfg.root) / STATIC_TEST)
        own.append(signals.not_compared(rel, [signals.MAP_CHECKS_NOT_RUN], places=(rel,), scope=True))
    unchecked, reporter_coverage, static_phases = (), 0.0, {}
    with cache.baseline_metadata_timing() as report_metadata:
        if static is None:
            commit = None if result['baseline_kind'] == 'missing' else result['baseline']
            backlog, unchecked, reporter_coverage, request_notices = _unreported_backlog(cfg, package, commit)
            own.extend(request_notices)
            if backlog is not None:
                own.append(backlog)
            static_verdicts = []
        else:
            # Only runtime comparisons belong to a package. Structural uncertainties retain their own next step.
            unchecked, static_verdicts = [], []
            for line in static['lines']:
                if line.kind == signals.NOT_CHECKED and line.name.startswith(('same:', 'rule:', 'flow:')):
                    unchecked.append(line)
                else:
                    static_verdicts.append(line)
            static_phases = {phase['name']: phase['seconds'] for phase in (static.get('timing') or {}).get('phases', ())
                             if phase['name'] != 'static'}
    started_coverage = time.perf_counter()
    if unchecked:
        # a function this run already says no test reached keeps that one line (`judge`, `signals.unchecked_agreements`),
        # which names its rules
        # Where every home of an edited declaration is planned, judge reports each in-package home
        # separately, including missing calls. Keep declaration notices for mixed or unplanned homes.
        planned = result.get('planned_rules', ())
        partial_rules = result.get('partial_rules', ())
        candidates = [line for line in unchecked
                      if (_inside(cfg, signals._path_of(line.places[0]), package) if line.function
                          else line.name not in planned and line.name not in partial_rules)]
        checked = {f'same:{name}' for name in result['agreed']} | set(result.get('checked_rules', ()))
        from .cli import _agreement_steps
        own.extend(_agreement_steps(cfg, signals.unchecked_agreements(
            candidates, [*own, *static_verdicts], checked=checked)))
        # A missing web observation or a web comparison cannot settle the other homes of a mixed rule.
        own.extend(_agreement_steps(cfg, (line for line in unchecked if not line.function and line.name in partial_rules)))
    reporter_coverage += time.perf_counter() - started_coverage
    # a known entry whose finding the map checks give as this change's red speaks in that red's detail alone
    reds = {line.name for line in static_verdicts if line.kind == 'red'}
    lines = merged(own, static_verdicts, said,
                   frozenset(f'known.{entry.id}' for entry in result['known'] if entry.finding in reds))
    carried = {(line.kind, line.name, line.function) for line in static_verdicts}
    red = sum(line.kind == 'red' for line in lines)
    mine = sum(line.kind == 'red' and (line.kind, line.name, line.function) not in carried for line in lines)
    files = git_files(cfg.root)         # the repository's files, which no shortened path of the block may name
    metadata_phase = cache.BASELINE_METADATA_PHASE
    static_seconds = static['seconds'] - sum(static_phases.values()) if static else 0
    static_metadata = static_phases.pop(metadata_phase, 0.0)
    phases = {'prepare': prepare, 'hooks': hooked,
              'recording': recorded, 'sealed compare': result['sealed_seconds'],
              'static': static_seconds, 'verification': verification - verification_metadata[metadata_phase]}
    static_coverage = static_phases.pop(anchors.COVERAGE_PHASE, 0.0)
    if static_coverage or reporter_coverage:
        phases[anchors.COVERAGE_PHASE] = static_coverage + reporter_coverage
    phases[metadata_phase] = static_metadata + verification_metadata[metadata_phase] + report_metadata[metadata_phase]
    phases.update(static_phases)
    phases['report'] = (time.perf_counter() - started - verification - result['sealed_seconds'] - reporter_coverage
                        - report_metadata[metadata_phase])
    seconds = sum(phases.values())
    timing = signals.run_timing(phases, jobs={'sealed compare': result['jobs']}, changed=result['changed'],
                                files=result['changed_files'], observations=sites)
    # the preparation's waits for the cache's write lock, which vitest did not show, as its start note keeps them in
    # this package's slot (`prepare`), read before this report replaces the note
    waits = cache.start_waits(cfg, cache.vitest_scope(cfg, package), started=preparation_stamp)
    def title(note):
        return signals.title(lines, baseline=result['baseline'], kind=result['baseline_kind'], ahead=result['baseline_ahead'],
                             seconds=seconds, note=note)

    from ..structure.store import MapCacheError
    notes = tuple(filter(None, (test_report.note, waited_note(waits))))
    heading = title('; '.join(notes))
    test_faults = ('FlowGuard failed while recording the test run',) if tests is not None and reasons else ()
    tests_line = test_report.line(*test_faults)
    if static:
        ignored = signals.Ignored(ignored + static['ignored'], ignored.entries | set(static.get('ignored_entries', ())))
    # This package's slot replaces its own preparation note. The verdict already exists if the receipt cannot be kept.
    try:
        payload = signals.last_run(lines, ignored, scope=cache.vitest_scope(cfg, package, partial=test_report.partial),
                                   run='vitest', stamp=time.time(), baseline=result['baseline'], kind=result['baseline_kind'],
                                   title=heading, seconds=seconds, compared=result['comparisons'], timing=timing,
                                   function_tests=result.get('function_tests'), tests=tests, tests_line=tests_line,
                                   untested_edits=edits)
        if reach:
            payload['handler_reach'] = dict(reach, started=preparation_stamp)
        cache.keep_last(cfg, payload, release=Path(plan_path), release_started=preparation_stamp)
    except MapCacheError as error:
        if worker_input is None or not _report_storage_failure(error):
            raise
        note = f'the verdict was not saved for show --last: {error}'
        heading = title('; '.join((*notes, note)))
        tests_line = test_report.line(*test_faults, 'FlowGuard failed while saving its verdict')
    return dict(text=signals.render_block(lines, title=heading, files=files, tests_line=tests_line), status=int(bool(red)), red=mine)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m flowguard.intent.vitest')
    parser.add_argument('step', choices=('prepare', 'report'))
    parser.add_argument('--root', required=True)
    parser.add_argument('--plan')
    parser.add_argument('--observations')
    parser.add_argument('--package', help='The folder of the vitest run (its vite root); for prepare, of its vitest config')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--in-test', action='store_true', help='Keep the observations and the file receipt')
    mode.add_argument('--worker-verdict', action='store_true', help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if options.step == 'report' and (not options.plan or not options.observations):
        parser.error('report needs --plan and --observations')
    try:
        if options.step == 'prepare':
            print(json.dumps(prepare(options.root, options.package), ensure_ascii=False))
            return 0
        worker_input = _worker_input(sys.stdin.read()) if options.worker_verdict else None
        return report(options.root, options.plan, options.observations, options.package, in_test=options.in_test,
                      worker_input=worker_input)
    except ValueError as error:
        # what FlowGuard refuses in its own words (the project's pyproject.toml: a TOML error, a [tool.flowguard] value
        # of another type), as `python -m flowguard` says it: the generated module and the adapter end the vitest run
        # with this text, never a traceback
        print(f'flowguard: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
