"""Code-owned observation points. Parsing belongs to the existing source map.

An anchor declares a role; it does not prove the author's interpretation.  Pure
observation calls the real, source-verified function in the execution session.
Unproved initialization/calls stay grey and require a calibrated project test.
"""
from __future__ import annotations

import ast
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import enum
from functools import lru_cache
import importlib
import inspect
import io
import json
import keyword
import math
from pathlib import Path, PosixPath, WindowsPath
import re
import sys
import tokenize
import types
import typing

from ..map.common import content_digest, read_source, is_test_file, literal_value
from . import cells
from .anchor_syntax import (Anchor, FIELDS_HELP, Issue, Parameter, _DATA_OWNER, _ENUM_BASES, _FOREIGN_HEAD,
                            _HEAD, _NAME, _NO_LITERAL, _OLD_OPTION, _PROJECTION, _QUAL, _SEQUENCES,
                            _TOOL_PRAGMA, _TYPES, _TYPE_IMPORTS, _agreement, _annotated_arguments,
                            _annotation, _base_type, _class_nodes, _data_owner, _declared_name,
                            _definitions, _enum_names, _field_items, _hashable_literal, _inline,
                            _kind, _lines, _literal_assignment, _literal_member, _locator,
                            _parameter_role, _parts, _position, _projection_path, _removed,
                            _return_type, _source_types, _split_fields, _status, _tokens, _type_id,
                            _type_node, _unit, foreign_owners, retired_comment_issues, source_facts)


@dataclass
class Index:
    entries: tuple[Anchor, ...]
    issues: tuple[Issue, ...] = ()
    root_origins: tuple[tuple[str, str], ...] = ()

    @property
    def by_name(self):
        result = {}
        for anchor in self.entries:
            result.setdefault(anchor.name, []).append(anchor)
        return {name: tuple(values) for name, values in result.items()}

    def diagnostics(self, found):
        """Supplement Python's execution slice with map-only violations, without adding foreign replay targets."""
        if not found or not found.comment_issues:
            return self.issues
        return tuple(dict.fromkeys((*self.issues, *(issue for issue in found.comment_issues if issue.level == 'red'))))

    def named(self, name, kind=None):
        return tuple(a for a in self.by_name.get(name, ()) if kind is None or a.kind == kind)

    @property
    def status(self):
        return _status(self.issues)


COVERAGE_PHASE = 'agreement coverage'


def declaration_sites(model, identifier, declared):
    """The places and function IDs of the rule or flow declaration and its bindings."""
    if identifier in model.rules:
        entry = model.rules[identifier]
        anchors = [home.anchor for home in entry.homes if home.anchor is not None]
    else:
        entry = model.flows[identifier]
        by_name = model.anchor_index.by_name if model.anchor_index is not None else {}
        anchors = [anchor for node in entry.nodes for anchor in by_name.get(node.reference, ())]
    places = [declared] if declared else []
    places.extend(f'{anchor.file}:{anchor.target_line}' for anchor in anchors)
    if entry.source.startswith('doc ') and not any(
            error['file'] == model.file_of[identifier] and error['line'] == entry.line for error in model.errors):
        from .sources import parse
        path = parse(entry.source).path
        relative = Path(path)
        if path and not relative.is_absolute() and not relative.drive and '\\' not in path and '..' not in relative.parts:
            places.append(relative.as_posix())
    return tuple(dict.fromkeys(places)), {anchor.target for anchor in anchors}


def _constant_readers(change, sensors):
    """A constant-only edit can affect a marked function with an identical body."""
    from ..structure.readers.registry import ECMA, language_for

    python, bindings = {}, {}
    for ident, kind, _, _, then, now in change.delta(change.files):
        if kind != 'changed' or then == now:
            continue
        node = change.graph.node(ident)
        if not node or node['kind'] != 'const':
            continue
        file = node['file']
        if language_for(file) in ECMA:
            bindings.setdefault(file, set()).add(node['qual'])
        elif file.endswith('.py'):
            python.setdefault(change.module(file), set()).add(node['qual'])
    if not (python or bindings):
        return set()
    readers = {}
    files = {anchor.file for anchor in sensors}
    if python:
        from . import runtime
        imports = {row['file'] for row in change.graph.imports(declarations=True)
                   if row.get('module') in python or f"{row.get('module')}.{row.get('name')}" in python}
        for file in files:
            module = change.module(file)
            if file.endswith('.py') and (module in python or file in imports):
                readers[file] = runtime.constant_users(read_source(change.cfg.root / file), file, module, python)
    if bindings:
        from . import vitest
        for file, names in list(bindings.items()):
            for origin, alias in change.graph.named_import_aliases(change.module(file), names):
                bindings.setdefault(origin, set()).add(alias)
        for file in files & bindings.keys():
            readers[file] = vitest.constant_users(change.cfg.root, file, bindings[file])
    return {a.target for a in sensors if a.qual in readers.get(a.file, ())}


def _declaration_changes(cfg, paths, baseline_bytes, *, additions=False, events=frozenset()):
    """Compare declarations in edited intent files. Only an event edit can affect a flow in another file."""
    from . import cache
    edits = {file for file in paths if (cfg.root / file).is_relative_to(cfg.intent)
             and not Path(file).name.startswith('_') and (cfg.root / file).is_file()}
    if not edits and not events:
        return
    # A changed event can belong to a flow in an unchanged file. Otherwise read just the edited declarations.
    now = None if events else {file: (cfg.root / file).read_bytes() for file in edits}
    current = cache.scan(cfg, now, literal_sites=True, definitions=True)['rules']
    before = {file: raw for file in edits if (raw := baseline_bytes(file)) is not None}
    earlier = cache.scan(cfg, before, literal_sites=True, definitions=True)['rules'] if before else {}
    for name, item in current.items():
        changed = item['definition'] != earlier[name]['definition'] if name in earlier else additions
        if changed or events.intersection(item.get('nodes', {}).values()):
            yield name, item


def _edited_declarations(change, index):
    """Changes to existing declarations or the bindings of events their flows actually reference."""
    from . import signals
    cfg = change.cfg
    if not cfg.intent.is_dir():
        return []
    paths = {file for file in change.files if file.endswith('.py')}
    current = {(a.file, a.qual, a.name) for a in index.entries if a.kind == 'event' and a.file in paths}
    old = {(file, row['qual'], row['name']) for file in paths for row in change.old_anchors(file)
           if row['kind'] == 'event'}
    events = {name for _, _, name in old ^ current}
    notices = []
    for name, item in _declaration_changes(cfg, paths, lambda file: change.graph._baseline_bytes(change.baseline, file),
                                            events=events):
        place = f'{item["file"]}:{item["line"]}'
        family = item['kind']
        notices.append(signals.Line(signals.NOT_CHECKED, f'{family}:{name}',
                                    text=f'{family} {name} ({place})', places=(place,)))
    return notices


def unchecked_agreements(change, index, touched, *, model=None):
    """Find existing explicit agreements affected by a source edit, without executing their declarations."""
    from collections import defaultdict
    from . import signals

    if not change.baseline or not change.files:
        return []
    declarations = _edited_declarations(change, index)
    sensors = [anchor for anchor in index.entries if anchor.kind == 'sensor' and not is_test_file(anchor.file)]
    readers = _constant_readers(change, sensors) if sensors else set()
    touched = touched | readers
    names = {anchor.name for anchor in sensors if anchor.target in touched}
    if not names:
        return declarations
    groups = defaultdict(list)
    for anchor in sensors:
        if anchor.name in names:
            groups[anchor.name].append(anchor)
    affected = change.baseline_paths()
    old_members = defaultdict(set)
    for path in affected:
        for row in change.old_part(path, 'anchors') or ():
            if row['kind'] == 'sensor' and row['name'] in names:
                old_members[row['name']].add((path, row['qual']))

    old_nodes, source_keys = {}, {}

    def before(anchor):
        if anchor.file not in old_nodes:
            old_nodes[anchor.file] = {row['qual']: row for row in change.old_part(anchor.file, 'nodes') or ()}
        return old_nodes[anchor.file].get(anchor.qual)

    def keys(anchor, node, historical=False):
        from ..structure.readers import ecma
        from ..structure.readers.registry import ECMA, language_for
        from ..structure.readers.common import parse

        language = language_for(anchor.file)
        if language not in ECMA:
            return (node['fp'], None)
        key = anchor.file, historical
        if key not in source_keys:
            source = change.old_text(anchor.file) if historical else read_source(change.cfg.root / anchor.file)
            source_keys[key] = parse(source.encode('utf-8'), language) if source is not None else None
        parsed = source_keys[key]
        if parsed is None:
            return None
        return ecma.ecma_coverage_keys(parsed, node['line'], node['end'] if historical else node['end_line'],
                                       column=node.get('column'), end_column=node.get('end_column'))

    def material(anchor):
        if anchor.target in readers:
            return None, None  # comparing function syntax cannot settle a difference in a value it reads
        old, new = before(anchor), change.graph.node(anchor.target)
        if not old or not new or old['fp'] == new['fp']:
            return None
        old_key, new_key = keys(anchor, old, True), keys(anchor, new)
        if old_key and new_key and (old_key[0] == new_key[0] or
                                    old_key[1] is not None and old_key[1] == new_key[1]):
            return None
        return old_key, new_key

    stable = {}
    findings = []
    for name, group in groups.items():
        current = {(anchor.file, anchor.qual) for anchor in group}
        unchanged = {member for member in current if member[0] not in affected}
        if old_members[name] | unchanged != current:
            continue  # A new, removed or relocated member has no existing coverage gap.
        edited = [(anchor, proof) for anchor in group
                  if anchor.target in touched and (proof := material(anchor)) is not None]
        stable[name] = [anchor for anchor, _ in edited]
        if len(group) < 2 or not edited:
            continue
        if len(edited) == len(group):
            old, new = zip(*(proof for _, proof in edited))
            if all(old) and all(new) and len({key[0] for key in old}) == len({key[0] for key in new}) == 1:
                continue  # All copies made the same edit to their matching source bodies.
        for anchor, _ in edited:
            place = f'{anchor.file}:{anchor.target_line}'
            findings.append(signals.Line(signals.NOT_CHECKED, f'same:{name}', anchor.target,
                                         f'same {name} ({place})', places=(place,)))
    if any(stable.values()):
        for identifier, anchor, declaration in _coverage_rule_homes(change.cfg, stable, model):
            place = f'{anchor.file}:{anchor.target_line}'
            findings.append(signals.Line(signals.NOT_CHECKED, f'rule:{identifier}', anchor.target,
                                         f'rule {identifier} ({place})', places=(place, declaration)))
    named = {line.name for line in findings}
    findings.extend(line for line in declarations if line.name not in named)
    return sorted(findings, key=lambda line: (line.name, line.places, line.function))


def _coverage_rule_homes(cfg, groups, model):
    """Read actual resolved homes during pytest, or strictly declarative homes during static checks."""
    if model is not None:
        edited = {anchor.target: anchor for group in groups.values() for anchor in group}
        for identifier, rule in model.rules.items():
            for target in dict.fromkeys(home.target for home in rule.homes if not hasattr(home, 'scenario')):
                if target in edited:
                    yield identifier, edited[target], f'{model.file_of[identifier]}:{rule.line}'
    else:
        from . import cache

        for identifier, rule in cache.scan(cfg)['rules'].items():
            if rule.get('kind') != 'rule':
                continue
            for name in dict.fromkeys(rule.get('direct_anchors', ())):
                for anchor in groups.get(name, ()):
                    yield identifier, anchor, f'{rule["file"]}:{rule["line"]}'


@dataclass(frozen=True)
class Observation:
    status: str
    value: object = None
    reasons: tuple[str, ...] = ()
    anchor: str = ''


@dataclass(frozen=True)
class DecisionReading:
    kinds: dict
    reading: object
    issues: tuple[Issue, ...]
    node: object
    literal_globals: dict
    fingerprint: str
    dependencies: dict = field(default_factory=dict)
    dependencies_complete: bool = True


_SESSION = ContextVar('flowguard_anchor_session', default=None)
# What one verified session already read about a source anchor before calling it: the project's sources,
# configuration and import path are fixed for the session (imports.prepare refuses a change).
_SESSION_FACTS = ContextVar('flowguard_anchor_session_facts', default=None)

def _indexed_agreement(anchor, modules, positions=None):
    """Resolve the positions of a writers or together agreement to the source map's actual function identities."""
    if anchor.kind != 'owner':
        return anchor
    issues = list(anchor.issues)
    def resolve(position):
        target, colon, qual = position.rpartition(':')
        target = modules.get(target, target)
        if positions is not None:
            matches = positions[target].get(qual, ())
            if len(matches) == 1:
                return matches[0]
            issues.append(Issue('red', 'position', f'cannot resolve {position} to one declared function; '
                                'use the actual function or object and method in that source file',
                                anchor.file, anchor.line, anchor.name))
        return target + colon + qual
    writers = tuple(resolve(value) for value in anchor.writers)
    alone = tuple(resolve(value.partition('(')[0]) + '(' + value.partition('(')[2] for value in anchor.alone)
    return replace(anchor, writers=writers, alone=alone, issues=tuple(issues))


class _Positions(dict):
    """{module: {declared qual: [function id]}}, each module's entry read from the map when first asked for."""

    def __init__(self, graph, foreign):
        super().__init__()
        self.graph, self.foreign = graph, foreign

    def __missing__(self, module):
        from ..structure import store
        declared = {}
        for file, qual, raw in self.graph.con.execute(
                "SELECT file, qual, raw FROM node WHERE module = ? AND kind IN ('function', 'method') ORDER BY nid", (module,)):
            name = _declared_name(file, qual, store.unpack(raw)) if module in self.foreign else qual
            declared.setdefault(name, []).append(module + ':' + qual)
        self[module] = declared
        return declared


def _agreement_positions(graph, modules):
    """Actual function ids, retaining the foreign reader's named object holders: {module: {declared qual: [id]}}, a
    module's read when it is first asked for (`positions[module]`; one that is no module of the map has none)."""
    from ..structure.readers.registry import ECMA, language_for
    return _Positions(graph, {module for file, module in modules.items() if language_for(file) in ECMA})


_REMOVED_HEAD = {'#': re.compile(r'#\s*flowguard:\s*(sensor|owner)\b\s*(.*)'),
                 '//': re.compile(r'//\s*flowguard:\s*(sensor|owner)\b\s*(.*)$')}


def _graph_locator(graph, modules):
    """`_locator` over every function of the map."""
    from ..structure import store

    def named(short):
        return [(file, module, qual, _declared_name(file, qual, store.unpack(raw) if raw else {}))
                for file, module, qual, raw in graph.con.execute(
            "SELECT file, module, qual, raw FROM node WHERE short = ? AND kind IN ('function', 'method') ORDER BY file, line",
            (short,))]
    return _locator(named, modules)


def _relocated(issue, lines, module, locate):
    """A `removed` issue of the map's facts whose rewrite names functions (a 4.2 writers= or alone=), its rewrite read
    again with the whole project's functions (`locate`): one file's reader knew only its own. `lines` are the file's
    lines as its reader numbered the issue (`_lines`); any other removed spelling's rewrite is its reader's."""
    if issue.code != 'removed' or not 0 < issue.line <= len(lines):
        return issue
    match = _REMOVED_HEAD['#' if issue.file.endswith('.py') else '//'].search(lines[issue.line - 1])
    if not match or not re.search(r'(?<!\S)(?:writers|alone)=', match[2]):
        return issue
    # a data owner's rewrite does not depend on a following function
    return _removed(*match.groups(), issue.file, module, issue.line, locate, followed=True)


def stated(issues, text, file, module, *, functions=(), is_test=False):
    """The `anchors` fact rows the steps of these `removed` issues of one file state: each issue's step names the 4.3
    comment to write (after ` -> write `; an owner line with both writers= and with= names two, joined by ` and, on its
    own line, `), and the file's 4.3 reader (`source_facts`, or `foreign_owners` with `functions`, the reader's node
    rows of the file) reads that comment standing at the issue's line of `text` in the place of the 4.2 one, a `same`
    on the function the 4.2 comment is on. These are the agreements the 4.2 comments said, for `owners.loosened` alone
    to compare: the 4.2 comment stays red and binds nothing. A step that names no comment the reader reads (a
    placeholder such as `together A.b PARTNERS`, or `same NAME ref` on no function) states no row. Rows are as the map
    keeps them (lists for tuples)."""
    python = file.endswith('.py')
    lines = _lines(text)
    starts = {}             # {line: column of the 4.2 comment}, where its reader found it
    if python:
        tree = ast.parse(text)
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT and _REMOVED_HEAD['#'].fullmatch(token.string):
                starts[token.start[0]] = token.start[1]
    else:
        for number, line in enumerate(lines, 1):
            found = _FOREIGN_HEAD.search(line)
            if found and found[1] in ('sensor', 'owner'):
                starts[number] = found.start()
    steps = {issue.line: issue.message.partition(' -> write ')[2].split(' and, on its own line, ')
             for issue in issues if issue.code == 'removed' and issue.line in starts}
    rows = []
    for nth in range(max(map(len, steps.values()), default=0)):
        written, at = list(lines), set()
        for number, comments in steps.items():
            if nth < len(comments):
                written[number - 1] = lines[number - 1][:starts[number]] + comments[nth]
                at.add(number)
        text_now = '\n'.join(written)
        data = source_facts(tree, text_now, module, file, is_test=is_test) if python else \
            foreign_owners(text_now, module, file, is_test=is_test, functions=functions)
        rows.extend(row for row in data.get('anchors', ()) if row['line'] in at)
    return json.loads(json.dumps(rows))


def parameter_kind(parameter, actual=...):
    """One input-kind owner; actual values never override explicit context roles."""
    if parameter.role == 'context' and not (parameter.inferred and isinstance(actual, enum.Enum)):
        return None
    try:
        kind = _kind(parameter.source_type)
        if kind is None:
            raise ValueError('None alone has no varying domain')
        return kind
    except (ValueError, SyntaxError, TypeError, AttributeError):
        if isinstance(actual, enum.Enum):
            return cells.kind_of(type(actual))
        if parameter.source_type == '?' and actual is not ...:
            if type(actual) in (bool, int, float, str, Decimal, date, datetime, timedelta):
                return cells.kind_of(type(actual))
            if parameter.inferred:
                return None
        raise ValueError(f'{parameter.name}: simple source type or actual primitive is unavailable') from None


@lru_cache(maxsize=256)
def runtime_starts(path, digest):
    """The code start for each definition, cached by the source bytes the capture checked."""
    try:
        tree = ast.parse(read_source(path), filename=str(path))
    except (OSError, SyntaxError, ValueError) as error:
        return {}, f'{type(error).__name__}: {error}'
    return {(qual, node.lineno): node.decorator_list[0].lineno if node.decorator_list else node.lineno
            for qual, (node, _) in _definitions(tree).items() if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}, ''


def literal_copies_equal(left, right):
    """Tuple and list order matters within their own type; different sequence types compare by membership."""
    a, *left = left
    b, *right = right
    if a == b:
        return left == right
    sequences = {kind.__name__ for kind in _SEQUENCES}
    return a in sequences and b in sequences and set(left) == set(right)


def comment_agreements(text, module, file, *, is_test=False):
    """The agreements the `// flowguard:` comment lines of a JS/TS source state, read without its grammar (a file the
    map no longer reads, which `owners.loosened` compares at the baseline): the together and writers rows
    `foreign_owners` reads, and each `same NAME` (`same NAME ref`) as a sensor row whose function is unknown (`qual`
    ''). Only a line that is a `//` comment is read: a `flowguard:` inside a string, a template or other text is no
    agreement, and neither is one after code on its line."""
    lines = [line if re.match(r'\s*//', line) else '' for line in _lines(text)]
    rows = [row for row in foreign_owners('\n'.join(lines), module, file, is_test=is_test).get('anchors', ())
            if row['kind'] == 'owner']
    role = 'test' if is_test else 'production'
    for number, line in enumerate(lines, 1):
        found = _FOREIGN_HEAD.search(line)
        if found and found[1] == 'same':
            _, name, reference = _agreement('same', found[2], foreign=True)
            if re.fullmatch(_NAME, name.strip()):
                rows.append(asdict(Anchor('sensor', name.strip(), file, module, '', number, number, source_role=role,
                                          owner=reference)))
    return rows


def _anchor(data):
    data = dict(data)
    data['parameters'] = tuple(Parameter(**p) for p in data.get('parameters', ()))
    data['issues'] = tuple(Issue(**p) for p in data.get('issues', ()))
    data['values'] = tuple(data.get('values', ()))
    data['writers'] = tuple(data.get('writers', ()))
    data['pairs'] = tuple(data.get('pairs', ()))
    data['alone'] = tuple(data.get('alone', ()))
    data['fields'] = tuple(tuple(item) for item in data.get('fields', ()))
    return Anchor(**data)


def project(anchor, value):
    """The part of an actual result a projected sensor compares; a raised outcome stays raised."""
    if not anchor.projection or isinstance(value, cells.Raised):
        return value
    for kind, key in _projection_path(anchor.projection):
        if kind == 'attr':
            if isinstance(value, (dict, list, tuple)) or inspect.getattr_static(value, key, _NO_VALUE) is _NO_VALUE:
                raise ValueError(f'{anchor.projection}: the result has no attribute {key}')
            value = getattr(value, key)
        else:
            if type(value) not in (tuple, list, dict) or type(value) is dict and key not in value or \
                    type(value) is not dict and not (type(key) is int and -len(value) <= key < len(value)):
                raise ValueError(f'{anchor.projection}: the result has no item {key!r}')
            value = value[key]
    return value


_NO_VALUE = object()


def _data_agreements(entries):
    """Combine only one writer declaration and one complementary pair declaration."""
    groups = {}
    for number, anchor in enumerate(entries):
        if anchor.kind == 'owner':
            groups.setdefault(anchor.name, []).append((number, anchor))
    combined, omitted = {}, set()
    for group in groups.values():
        if len(group) != 2:
            continue
        writers = [(number, anchor) for number, anchor in group
                   if anchor.writers and not (anchor.pairs or anchor.on or anchor.alone)]
        pairs = [(number, anchor) for number, anchor in group if anchor.pairs and not anchor.writers]
        if len(writers) != 1 or len(pairs) != 1:
            continue
        writer_number, writer = writers[0]
        pair_number, pair = pairs[0]
        if (writer.file, writer.module, writer.source_role, writer.source_digest) != \
                (pair.file, pair.module, pair.source_role, pair.source_digest):
            continue
        if any(anchor.owner or anchor.qual or anchor.parameters or anchor.values or anchor.fields or anchor.issues
               or anchor.output or anchor.output_type or anchor.calibrated_by or anchor.receiver
               for anchor in (writer, pair)):
            continue
        first, second = sorted((writer_number, pair_number))
        combined[first] = replace(pair, writers=writer.writers)
        omitted.add(second)
    return tuple(combined.get(number, anchor) for number, anchor in enumerate(entries) if number not in omitted)


def _comment_mark(file):
    """How a flowguard comment starts in the syntax of `file`: `//` in JS/TS, `#` in Python."""
    from ..structure.readers.registry import ECMA, language_for
    return '//' if language_for(file) in ECMA else '#'


def _place(anchor):
    """An anchor's place as a line names it: `path:function`, `path:line` for a comment on no function."""
    return f'{anchor.file}:{anchor.qual}' if anchor.qual else f'{anchor.file}:{anchor.line}'


def _called(anchor):
    """`(parameters)` of a copy as its source spells them, `: type` after it where its source declares a return type."""
    return '(' + ', '.join(p.source for p in anchor.parameters) + ')' + (f': {anchor.returns}' if anchor.returns else '')


def _parameters_issue(name, group):
    """The one red of a same-name group whose copies take different parameters (`_index`), in the words of a
    comparison that runs them (`signals.copies_parameters`): each copy `path:function(parameters)`, with the return
    type its source declares, and its step apart (`Issue.step`), so that a rule or flow bound to the anchor states the
    fact with its own step (`Issue.stated`). Its detail says what a comment can say there: a Python copy maps its
    parameters to the reference's names (`# flowguard: same NAME(days=<its parameter>)`); a JS/TS comment names none."""
    from .signals import FOREIGN_PARAMETERS, copies_parameters
    text, step = copies_parameters([(_place(anchor), _called(anchor)) for anchor in group])
    reference = next((anchor for anchor in group if anchor.owner), group[0])
    wanted = [p.name for p in reference.parameters]
    detail = []
    for anchor in group:
        own = [p.name for p in anchor.parameters]
        if anchor is not reference and _comment_mark(anchor.file) == '#' and own != wanted and len(own) == len(wanted):
            # parameters correspond only by name; the mapping is written, never guessed from position or type
            detail.append(f'parameters correspond only by name: write # flowguard: same {name}('
                          + ', '.join(f'{p}=<its parameter>' for p in wanted)
                          + f') above {_place(anchor)} if it is a copy of {_place(reference)}')
    if any(_comment_mark(anchor.file) == '//' for anchor in group):
        detail.append(FOREIGN_PARAMETERS)
    return Issue('red', 'parameters', text, group[0].file, group[0].line, name,
                 places=tuple(_place(anchor) for anchor in group), detail=tuple(detail), step=step)


def _conflicts(group):
    """What the anchors of one name declare differently, each with the places that declare it, as {what: which}:
    roles (`same` beside `event`, other states values), the input parameters they take, units (the output's name, an
    input's unit), return types and input types. A label or unit left out, and a type the source does not give, is
    unknown, never a difference."""
    def spelled(anchor):
        kind = {'sensor': 'same', 'literal': 'same on a literal',
                'owner': 'together' if anchor.pairs else 'writers'}.get(anchor.kind, anchor.kind)
        return kind + (' ' + ','.join(map(str, anchor.values)) if anchor.values and anchor.kind != 'literal' else '')
    def apart(label, values, key=lambda value: value):
        """`label` and each value with its place, of [(value, place)] holding more than one known value; else ''."""
        values = [(value, place) for value, place in values if value not in ('', '?')]
        return label + ', '.join(f'{value} at {place}' for value, place in values) \
            if len({key(value) for value, _ in values}) > 1 else ''
    found = {}
    if len({(anchor.kind, () if anchor.kind == 'literal' else anchor.values) for anchor in group}) > 1:
        found['roles'] = ', '.join(f'{spelled(anchor)} at {_place(anchor)}' for anchor in group)
    inputs = [(set(p.name for p in a.inputs if not (p.inferred and p.source_type == '?')), set(p.name for p in a.inputs))
              for a in group]
    if any(required - allowed for required, _ in inputs for _, allowed in inputs):
        found['parameters'] = ', '.join(_place(anchor) + _called(anchor) for anchor in group)
    names = list(dict.fromkeys(p.name for a in group for p in a.inputs))
    units = [apart('output ', [(a.output, _place(a)) for a in group]),
             *(apart(f'parameter {key} ', [(p.unit, _place(a)) for a in group for p in a.inputs if p.name == key])
               for key in names)]
    returned = apart('', [(a.output_type, _place(a)) for a in group], _type_id)
    typed = [apart(f'parameter {key} ', [(p.source_type, _place(a)) for a in group for p in a.inputs if p.name == key],
                   _type_id) for key in names]
    for kind, said in (('units', units), ('return types', [returned]), ('parameter types', typed)):
        if any(said):
            found[kind] = '; '.join(part for part in said if part)
    return found


def _index(entries, problems):
    """The index of the anchors and their issues: besides each anchor's own, a group of one name whose anchors
    declare different roles, parameters, units or types. Copies that take different parameters and differ in
    nothing else but their return types are one red that names each copy with its parameters (`_parameters_issue`);
    any other difference is red at each comment of the group, naming what differs and where (`_conflicts`). A name
    with more than one reference or data agreement is red at each, its step in its file's comment syntax."""
    index = Index(_data_agreements(tuple(entries)))
    for name, group in index.by_name.items():
        found = _conflicts(group)
        if found and set(found) <= {'parameters', 'return types'} \
                and len({tuple(p.name for p in anchor.parameters) for anchor in group}) > 1:
            problems.append(_parameters_issue(name, group))
        elif found:
            said = ' and '.join(f'{kind} ({which})' for kind, which in found.items())
            for anchor in group:
                problems.append(Issue('red', 'identity', f'same anchor {name} has conflicting {said}', anchor.file,
                                      anchor.line, name))
        owners = [anchor for anchor in group if anchor.owner or anchor.kind == 'owner']
        if len(owners) > 1:
            data_only = all(anchor.kind == 'owner' and not anchor.qual and (anchor.writers or anchor.pairs)
                            for anchor in owners)
            for anchor in owners:
                places = ', '.join(f'{a.file}:{a.line}' for a in owners)
                message = (f'{name} has repeated or incompatible data agreements ({places}): '
                           'use one writers declaration and one together declaration in the same file; '
                           'multiple together declarations or different on= scopes cannot share one registration') if data_only else \
                    (f'{name} has {len(owners)} references ({places}): '
                     f'keep one reference; mark the copies {_comment_mark(anchor.file)} flowguard: same ' + name)
                problems.append(Issue('red', 'owner', message, anchor.file, anchor.line, name))
    index.issues = tuple(problems)
    return index


def parameters_then(index, touched, then):
    """The same names of `index` whose copies take different parameters (by their names, as `_parameters_issue` and
    `check` find them) and took these parameters at the task start: their finding (`signals.parameters_finding`) is
    then old (R99), whatever else this change edits in a copy's file. A copy took them where its file is one this
    change leaves alone (not in `touched`, the files it edits, adds, deletes or renames: the file holds its comment and
    function as at the baseline), or where the `anchors` facts the map's reader read from that file's baseline bytes
    (`then(file)`, `owners.Change.old_anchors`: a renamed file's at its old path) hold a `same NAME` comment on the same
    function with parameters of the same names and the same mapping (`same NAME(days=overdue_days)`). Where this change
    adds or changes a copy's parameters, its comment or its mapping, the finding is this change's. `then` None: no
    baseline is known, and no group is old."""
    if then is None:
        return frozenset()
    def spelled(parameters):
        """The names a copy's parameters take, each with the source parameter it maps (`Parameter.alias`)."""
        return tuple((item['name'], item['alias']) if isinstance(item, dict) else (item.name, item.alias)
                     for item in parameters)
    def took(copy):
        return copy.file not in touched or any(
            row['kind'] == 'sensor' and row['name'] == copy.name and row['qual'] == copy.qual
            and spelled(row['parameters']) == spelled(copy.parameters) for row in then(copy.file))
    old = set()
    for name, group in index.by_name.items():
        copies = [anchor for anchor in group if anchor.kind == 'sensor']
        if len({tuple(p.name for p in anchor.parameters) for anchor in copies}) > 1 and all(map(took, copies)):
            old.add(name)
    return frozenset(old)


def retired_source_issues(root, files=None):
    """Read the former readers' directives without adding those files to the map."""
    from ..map.inventory import list_files
    from ..structure.paths import project_files
    from ..structure.readers.registry import retired_source
    from ..structure.store import mapped

    candidates = [file for file in (list_files(root) if files is None else files) if retired_source(file)]
    if not candidates:
        return ()
    candidates = mapped(root, candidates)
    owned = project_files([str(root / file) for file in candidates], root)
    return tuple(issue for file, inside in zip(candidates, owned) if inside and (root / file).is_file()
                 for issue in retired_comment_issues(file, (root / file).read_bytes()))


def collect(graph):
    """Read the single stored source index, including anchored project tests."""
    entries, problems, field_types = [], [], []
    files = list(graph.con.execute('SELECT path, sha, module FROM file'))
    shas = {file: sha for file, sha, module in files}
    modules = {file: module for file, sha, module in files}
    positions = _agreement_positions(graph, modules)
    locate = _graph_locator(graph, modules)
    # Only the kinds the index reads; assignments only when a declared set needs the value gate.
    for file, error, data in graph._kinds('anchors', 'anchor_issues', 'field_types', 'rule_pointers'):
        if not (graph.root / file).is_file():
            continue        # a file deleted since the map read it (during a test run) holds no comment now
        if error and file.endswith('.py'):
            problems.append(Issue('grey', 'source-syntax', error, file))
        for value in data.get('anchors', ()):
            anchor = _indexed_agreement(_anchor(dict(value, source_digest=shas[file])), modules, positions)
            entries.append(anchor)
            problems.extend(anchor.issues)
        issues = [Issue(**value) for value in data.get('anchor_issues', ())]
        # a removed 4.2 spelling's rewrite names the functions it meant in every file of the map
        lines = _lines(read_source(graph.root / file)) if any(issue.code == 'removed' for issue in issues) else []
        problems.extend(_relocated(issue, lines, modules[file], locate) for issue in issues)
        field_types.extend(data.get('field_types', ()))
    classes = dict(graph.con.execute("SELECT id, sig FROM node WHERE kind='class'"))
    table = declared_sets(entries, field_types, classes, graph._value_env)
    if table:      # one value gate over the assignment facts of the files that assign a declared field
        problems.extend(value_gate(table, [graph._folded(row) for row in graph.assignments_to(table)
                                           if row['field'] in table]))
    index = _index(entries, [*problems, *retired_source_issues(graph.root, graph._retired_paths)])
    index.root_origins = tuple((item['path'], item['how']) for item in graph.roots())
    return index


def declared_sets(entries, field_types=(), classes=None, constants=None, foreign=()):
    """The one table of declared value sets the value gate reads, keyed `module:Class.field`: each
    `# flowguard: states` anchor, and each class field annotated with an enum (`status: RunStatus`),
    whose members' folded values are its set. `classes` gives a class id's signature (its bases);
    `constants(module)` the module's folded constants. `foreign` adds the rows other languages declare
    (`MapHandle.value_sets()`), keyed by their `field` (`Model.field`, `ts:Type.field`); a second set of one
    field (a Prisma enum and a SQL CHECK) is kept in `also`, and a value must be in each. A foreign set keeps
    its `kind`, `guessed`, `files`, `place`, `scope` (the schemas or files whose writes it alone judges) and
    `excluded_packages` (the packages whose writes it does not judge)."""
    from ..structure import decide
    table = {}
    for anchor in entries:
        if anchor.kind == 'states':
            table[anchor.module + ':' + anchor.name] = dict(name=anchor.name, values=tuple(anchor.values),
                                                            where=f'states {anchor.file}:{anchor.line}')
    for row in field_types:
        bases = decide.class_bases((classes or {}).get(row['type']) or '')
        if not {base.rpartition('.')[2] for base in bases} & _ENUM_BASES or constants is None:
            continue
        module, _, cls = row['type'].partition(':')
        values = tuple(folded[1] for key, folded in constants(module).items() if key.startswith(cls + '.')
                       and '.' not in key[len(cls) + 1:] and folded and folded[0] in ('str', 'num'))
        if values:
            table.setdefault(row['field'], dict(name=row['field'].partition(':')[2],
                                                values=values + ((None,) if row.get('optional') else ()),
                                                where=f'enum {row["type"]} ({row["file"]}:{row["line"]})'))
    for row in foreign:             # MapHandle.value_sets(): Prisma enums, SQL CHECK sets, JS/TS annotated members
        declared = dict(name=row['name'], values=tuple(row['values']), where=row['where'], fold=row['fold'],
                        file=row['file'], files=row['files'], kind=row['kind'], guessed=row['guessed'], place=row['place'],
                        scope=row['scope'], excluded_packages=row['excluded_packages'])
        if collation := row.get('collation'):
            declared['collation'] = collation
        key = row.get('field', row['key'])
        if key in table:
            table[key].setdefault('also', []).append(declared)
        else:
            table[key] = declared
    return table


def outside_sets(table, writes):
    """(write, declared set, value) for every readable value written to a declared field that its set (or
    one of its sets) does not hold. A write whose value cannot be read (a parameter, a call) is not judged;
    a set with `fold` compares text without case; a SQL Server BIN2 set compares supported text case
    sensitively, padding the shorter string with spaces. A set does not judge the
    writes of a package (the write's `package`) in its `excluded_packages`, and a set with a `scope` judges
    only the writes whose `scope` (the schema or declaring file the write is resolved to) is in it."""
    from ..structure.readers.sql import SQL_SERVER_BIN2, bin2_text
    for row in writes:
        first = table.get(row.get('gate', row['field']))       # a write's `gate` key, when its field name is not it
        values = row.get('values') or ([row['value']] if row.get('literal') else None)
        if first is None or values is None:
            continue
        for declared in (first, *first.get('also', ())):
            if declared.get('excluded_packages') and row['package'] in declared['excluded_packages']:
                continue
            if declared.get('scope') and row['scope'] not in declared['scope']:
                continue
            for value in values:
                if declared.get('collation') == SQL_SERVER_BIN2:
                    if not bin2_text(value):
                        continue
                    text = value.rstrip(' ')
                    held = any(allowed.rstrip(' ') == text for allowed in declared['values'])
                elif declared.get('fold') and isinstance(value, str):
                    held = any(isinstance(allowed, str) and allowed.casefold() == value.casefold() for allowed in declared['values'])
                else:
                    held = any(type(value) is type(allowed) and value == allowed for allowed in declared['values'])
                if not held:
                    yield row, declared, value


def value_gate(table, writes):
    """Every value written to a declared field must be in its declared set (red otherwise)."""
    issues = []
    for row, declared, value in outside_sets(table, writes):
        issues.append(Issue('red', 'states-values',
                            f'code writes {declared["name"]}={value!r}; allowed: '
                            + ' | '.join(map(repr, declared['values'])) + f' ({row["file"]}:{row["line"]})'
                            f' -> write a declared value; to add one, change the declaration first ({declared["where"]})',
                            row['file'], row['line'], declared['name']))
    return issues


def collect_sources(root, files_with_modules):
    """Same facts/index for a historical source slice, without a second full map.

    Entries are (relative_file, module[, is_test]); source identity uses the same
    reader digest as the map. No project module is imported. A removed 4.2 spelling's red is its file's reader's,
    whose rewrite knows that file's functions only: the map's index (`collect`) names those of every file, and
    `differences._source_index` takes its reds from there.
    """
    root = Path(root)
    files_with_modules = tuple(files_with_modules)
    modules = {item[0]: item[1] for item in files_with_modules}
    entries, problems = [], []
    for item in files_with_modules:
        file, module, *role = item
        raw = (root / file).read_bytes()
        try:
            text = read_source(root / file, data=raw)
            tree = ast.parse(text, str(root / file))
        except SyntaxError as error:
            # An unparsable file is unknown, not a verdict: only this file stays grey.
            problems.append(Issue('grey', 'source-syntax', str(error), file, error.lineno or 0))
            continue
        data = source_facts(tree, text, module, file, source_digest=content_digest(root / file, data=raw), is_test=bool(role and role[0]))
        for value in data.get('anchors', ()):
            anchor = _indexed_agreement(_anchor(value), modules)
            entries.append(anchor)
            problems.extend(anchor.issues)
        problems.extend(Issue(**value) for value in data.get('anchor_issues', ()))
        if any(value['kind'] == 'states' for value in data.get('anchors', ())):
            problems.extend(_slice_gate(root, file, module, raw, [_anchor(value) for value in data['anchors']]))
    return _index(entries, problems)


def _slice_gate(root, file, module, raw, entries):
    """The value gate on one file of a source slice, with that file's own constants (no map)."""
    from ..structure import decide
    from ..structure.api import _fold_values
    from ..structure.extract import extract
    facts = extract(root, file, raw, module, False)
    env = decide.own_env([(node['qual'], node['sig']) for node in facts['nodes'] if node['kind'] == 'const'])
    classes = {module + ':' + node['qual']: node['sig'] for node in facts['nodes'] if node['kind'] == 'class'}
    writes = []
    for row in facts.get('assignments', ()):
        values = _fold_values(row['expr'], env) if row.get('expr') else None
        writes.append(dict(row, values=values) if values else row)
    return value_gate(declared_sets(entries, facts.get('field_types', ()), classes, lambda name: env if name == module else {}), writes)


def _source(root, anchor):
    path = Path(root) / anchor.file
    return _parse_anchor(path, anchor, _anchor_bytes(path, anchor))


def _anchor_bytes(path, anchor):
    raw = path.read_bytes() if anchor.source_digest else None
    if raw is None or content_digest(path, data=raw) != anchor.source_digest:
        raise ValueError(f'{anchor.target}: anchor source changed; rebuild the map')
    return raw


def _parse_anchor(path, anchor, raw):
    text = read_source(path, data=raw)
    tree = ast.parse(text, str(path))
    current = source_facts(tree, text, anchor.module, anchor.file, source_digest=anchor.source_digest,
                           is_test=anchor.source_role == 'test' or is_test_file(anchor.file) or anchor.file.endswith('conftest.py'))
    if anchor not in [_anchor(row) for row in current.get('anchors', ())]:
        raise ValueError(f'{anchor.target}: anchor metadata does not match the source comment')
    found = _definitions(tree).get(anchor.qual)
    if not found or not isinstance(found[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise ValueError(f'{anchor.target}: observation function is gone')
    return path.resolve(), tree, found[0]


def _literal_globals(tree):
    """Fold literals and known stdlib value constructors, never project imports."""
    from .runtime import _fold, _immutable_form
    result = {'tuple': tuple, 'frozenset': frozenset}
    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            result.pop(statement.name, None)
        elif isinstance(statement, ast.ImportFrom):
            allowed = _TYPE_IMPORTS.get(statement.module, ())
            for alias in statement.names:
                target = alias.asname or alias.name
                result.pop(target, None)
                if alias.name in allowed and alias.name in _TYPES:
                    result[target] = _TYPES[alias.name]
        elif isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value is not None:
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            previous = dict(result)
            for target in targets:
                if isinstance(target, ast.Name):
                    result.pop(target.id, None)
            value = literal_value(statement.value, _NO_LITERAL)
            if value is _NO_LITERAL:
                call = statement.value
                if _immutable_form(call):
                    value, why = _fold(call, lambda name: (previous[name], '') if name in previous else (None, 'unfolded name ' + name))
                    if why:
                        continue
                else:
                    constructor = previous.get(call.func.id) if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) else None
                    if constructor not in (Decimal, date, datetime, timedelta):
                        continue
                    try:
                        value = constructor(*(ast.literal_eval(v) for v in call.args), **{k.arg: ast.literal_eval(k.value) for k in call.keywords})
                    except (ValueError, TypeError, SyntaxError, ArithmeticError):
                        continue
            for target in targets:
                if isinstance(target, ast.Name):
                    result[target.id] = value
    return {name: value for name, value in result.items() if value is not tuple and value is not frozenset}


def _read_decision(function, parameters, env, file, line, name, initial=()):
    kinds, issues = {}, list(initial)
    for parameter in parameters:
        if parameter.role == 'context':
            continue
        try:
            kind = parameter_kind(parameter)
            if kind is None:
                raise ValueError('None alone has no varying domain')
            kinds[parameter.name] = kind
        except (SyntaxError, ValueError, TypeError, AttributeError) as error:
            issues.append(Issue('grey', 'range-missing', f'{parameter.name}: {error}', file, line, name))
    reading = cells.read_predicate(types.SimpleNamespace(__globals__=env), kinds, node=function)
    for parameter, kind in kinds.items():
        evidence = kind.name in ('bool', 'enum') or reading.consts.get(parameter) or any(parameter in plane.coefs for plane in reading.planes) or any(parameter in link for link in reading.links)
        if not evidence:
            issues.append(Issue('grey', 'range-missing', f'{parameter}: no readable comparison bounds or finite type', file, line, name))
    issues.extend(Issue('grey', 'range-incomplete', reason, file, line, name) for reason in reading.reasons)
    return kinds, reading, issues


def decision_reading(graph_or_root, anchor):
    """Canonical static cells/linear reading; never imports project annotations."""
    root = Path(graph_or_root if isinstance(graph_or_root, (str, Path)) else graph_or_root.root)
    _, tree, function = _source(root, anchor)
    env = _literal_globals(tree)
    initial = anchor.issues
    if any(parameter.alias for parameter in anchor.parameters):
        function, problem = _declared_names(function, anchor.parameters)
        initial += (Issue('grey', 'parameter-map', problem, anchor.file, anchor.line, anchor.name),) if problem else ()
    kinds, reading, issues = _read_decision(function, anchor.parameters, env, anchor.file, anchor.line, anchor.name, initial)
    from ..structure.extract import fingerprint
    definitions, dependencies, seen, complete = _definitions(tree), {}, set(), True
    pure = _pure_bindings(tree)
    def dependency(node, qual):
        nonlocal complete
        if qual in seen:
            return
        seen.add(qual)
        dependencies['node:' + anchor.module + ':' + qual] = fingerprint(node, node.name)
        locals_ = {a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
        locals_ |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - locals_
        for name in names:
            if name in env:
                dependencies['literal:' + anchor.module + ':' + name] = content_digest(root / anchor.file, data=repr(env[name]).encode())
                if not (_immutable(env[name]) or any(env[name] is constructor for constructor in (Decimal, date, datetime, timedelta))):
                    complete = False
            elif name in definitions and isinstance(definitions[name][0], ast.FunctionDef):
                dependency(definitions[name][0], name)
            elif name not in _TYPES and name not in _PURE_BUILTINS | _ERRORS | pure:
                complete = False
    dependency(function, anchor.qual)
    return DecisionReading(kinds, reading, tuple(issues), function, env,
                           fingerprint(function, function.name), dependencies, complete)


def _declared_names(function, parameters):
    """A copy of the function read under its declared parameter names (days for overdue_days), never run."""
    import copy
    renamed = {p.alias: p.name for p in parameters if p.alias}
    taken = {n.id for n in ast.walk(function) if isinstance(n, ast.Name)} | {a.arg for a in ast.walk(function) if isinstance(a, ast.arg)}
    clash = sorted((set(renamed.values()) & taken) - set(renamed))
    if clash:
        return function, 'parameter mapping cannot be read: the copy already uses ' + ', '.join(clash)
    class Rename(ast.NodeTransformer):
        def visit_Name(self, node):
            return ast.copy_location(ast.Name(id=renamed.get(node.id, node.id), ctx=node.ctx), node)
        def visit_arg(self, node):
            node.arg = renamed.get(node.arg, node.arg)
            return node
    return Rename().visit(copy.deepcopy(function)), ''


@contextmanager
def _execution_session(root, facts=None):
    """Only the verified execution worker/pytest integration opens this session. `facts` keeps what its
    observations read about a source anchor (a pytest session passes one record for all its items)."""
    token = _SESSION.set(Path(root).resolve())
    facts_token = _SESSION_FACTS.set({} if facts is None else facts)
    try:
        # The backend owns calibration facts in the same worker lifetime.
        from .calibration import _execution_session as backend_session
        with backend_session(root):
            yield
    finally:
        _SESSION_FACTS.reset(facts_token)
        _SESSION.reset(token)


def _session_fact(key, compute):
    """compute() once per verified session for `key`; outside a session (no record) every call computes."""
    facts = _SESSION_FACTS.get()
    if facts is None:
        return compute()
    if key not in facts:
        facts[key] = compute()
    return facts[key]


def observe(root, anchor, values):
    """Reuse the verified session for this project or ask the calibration worker to observe it."""
    if _SESSION.get() == Path(root).resolve():
        return _observe_current(root, anchor, values)
    from .calibration import execute
    return execute(root, anchor, values)


@dataclass
class NativePreparation:
    sources: dict = field(default_factory=dict)
    refusals: dict = field(default_factory=dict)


def _observe_current(root, anchor, values, *, preparation=None):
    if _SESSION.get() != Path(root).resolve():
        raise RuntimeError('project observation requires the verified execution session')
    # Worker and in-process verification use this one boundary. Synthetic
    # sensor calls must not become coverage of an ordinary project test.
    from .flow import _without_ordinary_observers
    with _without_ordinary_observers():
        return _observe_verified(root, anchor, values, preparation=preparation)


def _observe_verified(root, anchor, values, *, preparation=None):
    if anchor.issues:
        return Observation(anchor.status, reasons=tuple(i.message for i in anchor.issues), anchor=anchor.target)
    if anchor.kind == 'states':
        return Observation('grey', reasons=('state fields are read by their existing project lifecycle check',), anchor=anchor.target)
    try:
        # The digest is checked on every call; the parse and the comment check once per session and digest.
        source_file = Path(root) / anchor.file
        raw = _anchor_bytes(source_file, anchor)
        digest = anchor.source_digest
        key = ('source', str(root), anchor, digest)
        if preparation is None:
            path, tree, function = _session_fact(key, lambda: _parse_anchor(source_file, anchor, raw))
        else:
            # Only share static, content-checked preparation across standalone native observations. Imports,
            # loaded module state and every actual function call are evaluated separately for each input.
            key += (source_file.resolve(),)
            if key not in preparation.sources:
                preparation.sources[key] = _parse_anchor(source_file, anchor, raw)
            path, tree, function = preparation.sources[key]
    except (ValueError, SyntaxError, OSError) as error:
        return Observation('red', reasons=(str(error),), anchor=anchor.target)
    if anchor.calibrated_by:
        from .calibration import _observe_current as calibrated
        return calibrated(root, anchor, values)
    if anchor.kind != 'sensor' or anchor.source_role != 'production':
        return Observation('grey', reasons=('direct observation needs a production sensor; use its project test',), anchor=anchor.target)
    if set(values) != {p.name for p in anchor.parameters}:
        return Observation('red', reasons=('observation fields differ from the real anchor parameters',), anchor=anchor.target)
    for parameter in anchor.parameters:
        try:
            kind = _kind(parameter.source_type)  # point container shapes are not a pure finite input proof
            value = values[parameter.name]
            # A float parameter's representative values include NaN and the infinities.
            accepted = _accepts(parameter.source_type, value) or kind is not None and kind.name == 'float' \
                and type(value) is float and not math.isfinite(value)
        except (ValueError, SyntaxError, TypeError, AttributeError):
            return Observation('grey', reasons=(f'{parameter.name}: simple source type is not known',), anchor=anchor.target)
        if not accepted:
            return Observation('red', reasons=(f'{parameter.name}: input does not have source type {parameter.source_type}',), anchor=anchor.target)
    from .config import load_config, search_paths, setup_path
    from .imports import prepare
    cfg = _session_fact(('config', str(root)), lambda: load_config(root))
    setup_path(cfg, _session_fact(('search paths', str(root)), lambda: search_paths(cfg)))
    try:
        # The same anchor source, import path and loaded standard modules give the same reasons.
        loaded = tuple((name, getattr(sys.modules.get(name), '__file__', None),
                        getattr(getattr(sys.modules.get(name), '__spec__', None), 'origin', None))
                       for name in sorted(_PURE_MODULES | _TYPE_IMPORTS.keys()))
        key = ('imports', anchor, digest, tuple(sys.path), loaded)
        if preparation is None:
            reasons = list(_session_fact(key, lambda: tuple(_import_reasons(cfg, anchor, tree, function))))
        else:
            key += (path,)
            held = preparation.refusals.get(key)
            if held is not None and held[0].matches(cfg):
                reasons = held[1]
            else:
                proof = _ImportProof()
                reasons = tuple(_import_reasons(cfg, anchor, tree, function, proof=proof))
                if reasons:
                    preparation.refusals[key] = proof, reasons
    except (ValueError, SyntaxError, OSError, ImportError) as error:
        return Observation('red', reasons=(f'source verification: {type(error).__name__}: {error}',), anchor=anchor.target)
    if reasons:
        return Observation('grey', reasons=tuple(reasons), anchor=anchor.target)
    if preparation is not None:
        # A successful proof may reach native imports and application code. Fresh initialization evidence is
        # required after that boundary even when every on-disk input stayed the same.
        preparation.refusals.clear()
    try:
        prepare(cfg.root)
        fn = importlib.import_module(anchor.module)
        for name in anchor.qual.split('.'):
            fn = getattr(fn, name)
    except (ValueError, SyntaxError, OSError, ImportError, AttributeError, TypeError) as error:
        return Observation('red', reasons=(f'loading source anchor: {type(error).__name__}: {error}',), anchor=anchor.target)
    code = getattr(fn, '__code__', None)
    if code is None or Path(code.co_filename).resolve() != path or fn.__qualname__.replace('.<locals>', '') != anchor.qual:
        return Observation('red', reasons=('loaded callable does not match the actual source anchor',), anchor=anchor.target)
    values = {parameter.source: values[parameter.name] for parameter in anchor.parameters}
    positional = [values[a.arg] for a in function.args.posonlyargs]
    kwargs = {name: value for name, value in values.items() if name not in {a.arg for a in function.args.posonlyargs}}
    from .runtime import Runtime
    runtime = Runtime(root, previous={})
    bound = inspect.signature(fn, follow_wrapped=False).bind(*positional, **kwargs)
    problem = runtime.safety(fn, bound.arguments)
    if problem:
        return Observation('grey', reasons=(problem,), anchor=anchor.target)
    value, refused = runtime.guarded(fn, bound, current=True)
    if refused:
        return Observation('grey', reasons=(refused,), anchor=anchor.target)
    if isinstance(value, cells.Raised) and isinstance(value.error, ImportError):
        # An import inside the function failed in this observation's environment: not its behaviour.
        return Observation('grey', reasons=(f'unavailable: import failed during observation: {type(value.error).__name__}: {value.error}',), anchor=anchor.target)
    if isinstance(value, cells.Raised):
        return Observation('ok', value=value, anchor=anchor.target)
    if anchor.projection:
        try:
            return Observation('ok', value=project(anchor, value), anchor=anchor.target)
        except ValueError as error:
            return Observation('grey', reasons=(str(error),), anchor=anchor.target)
    try:
        accepted = _accepts(anchor.output_type, value)
    except (ValueError, SyntaxError, TypeError, AttributeError):
        return Observation('grey', value=value, reasons=('simple return type is not known',), anchor=anchor.target)
    return Observation('ok' if accepted else 'red', value=value,
                       reasons=() if accepted else (f'real return does not have declared type {anchor.output_type}',), anchor=anchor.target)


def _accepts(spec, value):
    """Point shape validation, never a finite domain or a purity proof.

    Annotation syntax is read, not evaluated. Exact builtins/stdlib paths prevent
    custom iterators, __fspath__, __class_getitem__ and coercion from running here.
    Unknown actual objects/cycles are unsupported (grey), not made into literals.
    """
    any_node = ast.Name(id='Any', ctx=ast.Load())
    active = set()
    containers = {'list': list, 'dict': dict, 'tuple': tuple, 'List': list, 'Dict': dict, 'Tuple': tuple,
                  'typing.List': list, 'typing.Dict': dict, 'typing.Tuple': tuple}

    def validate(node):
        name = ast.unparse(node)
        if name in ('Any', 'typing.Any', 'Path', 'pathlib.Path', 'bytes', 'None') or name in containers:
            return
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            validate(node.left)
            validate(node.right)
            return
        if isinstance(node, ast.Subscript):
            base = ast.unparse(node.value)
            args = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
            if base in ('Annotated', 'typing.Annotated') and len(args) >= 2:
                validate(args[0])
                return
            if base in ('Optional', 'typing.Optional') and len(args) == 1:
                validate(args[0])
                return
            if base in ('Union', 'typing.Union') and args or base in containers:
                kind = containers.get(base)
                if kind is list and len(args) != 1 or kind is dict and len(args) != 2:
                    raise ValueError('point container annotation has the wrong number of types')
                if kind is tuple and len(args) == 2 and isinstance(args[1], ast.Constant) and args[1].value is Ellipsis:
                    args = args[:1]
                for argument in args:
                    validate(argument)
                return
        _kind(name)  # rejects unknown classes/calls, including inside empty containers

    def union(parts, actual):
        unknown = False
        for part in parts:
            try:
                if check(part, actual):
                    return True
            except ValueError:
                unknown = True
        if unknown:
            raise ValueError('point union contains an unsupported type')
        return False

    def container(kind, args, actual):
        if type(actual) is not kind:
            return False
        if id(actual) in active:
            raise ValueError('cyclic point values are not supported')
        active.add(id(actual))
        try:
            if kind is dict:
                if args is None:
                    args = [any_node, any_node]
                if len(args) != 2:
                    raise ValueError('dict point annotation needs key and value types')
                return all(check(args[0], k) and check(args[1], v) for k, v in actual.items())
            if kind is list:
                if args is not None and len(args) != 1:
                    raise ValueError('list point annotation needs one item type')
                return all(check(args[0] if args is not None else any_node, v) for v in actual)
            if args is None:
                return all(check(any_node, v) for v in actual)
            if len(args) == 2 and isinstance(args[1], ast.Constant) and args[1].value is Ellipsis:
                return all(check(args[0], v) for v in actual)
            return len(args) == len(actual) and all(check(t, v) for t, v in zip(args, actual))
        finally:
            active.remove(id(actual))

    def check(node, actual):
        name = ast.unparse(node)
        if name in ('Any', 'typing.Any'):
            if type(actual) in (type(None), bool, int, float, str, bytes, Decimal, date, datetime, timedelta, PosixPath, WindowsPath):
                return True
            if type(actual) in (list, dict, tuple):
                return container(type(actual), None, actual)
            raise ValueError('point value has an unsupported object type')
        if name in ('Path', 'pathlib.Path'):
            return type(actual) in (PosixPath, WindowsPath)
        if name in containers:
            return container(containers[name], None, actual)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return union([node.left, node.right], actual)
        if isinstance(node, ast.Subscript):
            base = ast.unparse(node.value)
            args = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
            if base in ('Annotated', 'typing.Annotated') and args:
                return check(args[0], actual)
            if base in ('Optional', 'typing.Optional') and len(args) == 1:
                return actual is None or check(args[0], actual)
            if base in ('Union', 'typing.Union'):
                return union(args, actual)
            if base in containers:
                return container(containers[base], args, actual)
        if name == 'bytes':
            return type(actual) is bytes
        if _base_type(name) == 'None':
            return actual is None
        kind = _kind(name)
        if actual is None:
            return kind.optional or kind.name == 'enum' and None in kind.literals
        if kind.name == 'enum':
            return any(type(actual) is type(v) and actual == v for v in kind.literals)
        expected = {'bool': (bool,), 'int': (int,), 'float': (int, float), 'str': (str,),
                    'dec': (Decimal,), 'date': (date,), 'datetime': (datetime,), 'td': (timedelta,)}[kind.name]
        return type(actual) in expected and not (type(actual) is float and not math.isfinite(actual)) \
            and not (type(actual) is Decimal and not actual.is_finite()) \
            and not (type(actual) is datetime and actual.tzinfo is not None and type(actual.tzinfo) is not timezone)

    node = _type_node(spec)
    validate(node)
    return check(node, value)


def _immutable(value):
    return type(value) in (str, bool, int, float, Decimal, date, datetime, timedelta, type(None)) or type(value) is tuple and all(_immutable(x) for x in value)


_PURE_BUILTINS = {'abs', 'min', 'max', 'round', 'len', 'int', 'float', 'str', 'bool'}
_PURE_MODULES = {'math'}     # standard modules of pure functions: importing them initializes nothing of the project


def _pure_bindings(tree):
    """Module names and functions bound by `import math` / `from math import floor` at module level."""
    names = set()
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            names.update(a.asname or a.name for a in statement.names if a.name in _PURE_MODULES)
        elif isinstance(statement, ast.ImportFrom) and not statement.level and statement.module in _PURE_MODULES:
            names.update(a.asname or a.name for a in statement.names if a.name != '*')
    return names
_ERRORS = {'ValueError', 'TypeError', 'ZeroDivisionError', 'OverflowError', 'AssertionError', 'RuntimeError', 'KeyError'}
_INTRINSICS = {'Decimal', 'date', 'datetime', 'timedelta'}


class _ImportProof:
    """One input-independent refusal's actual search, ownership and source facts, within a native batch."""

    def __init__(self):
        self.imports = {}
        self.ownership = {}
        self.sources = {}

    @staticmethod
    def signature(spec):
        return (spec.origin, spec.submodule_search_locations is not None) if spec is not None else None

    def matches(self, cfg):
        from .imports import _find
        from ..structure.paths import project_files
        specs = {}
        try:
            if any(self.signature(_find(name, specs)) != signature for name, signature in self.imports.items()):
                return False
            if list(self.ownership.values()) != project_files(list(self.ownership), cfg.root):
                return False
            return all(path.resolve() == resolved and content_digest(resolved) == digest
                       for path, (resolved, digest) in self.sources.items())
        except (OSError, ImportError, RuntimeError):
            return False  # Recompute the refusal from the current input and let the existing reader diagnose its errors.


def _import_reasons(cfg, anchor, tree, function, *, proof=None):
    """Verify initialization before importing an otherwise unobserved function."""
    from .imports import _find
    from ..structure.paths import project_code
    reasons, checked, pending = {}, set(), deque()
    specs, ownership = {}, {}

    def find(name):
        spec = _find(name, specs)
        if proof is not None:
            proof.imports[name] = proof.signature(spec)
        return spec

    def owned(path):
        if path not in ownership:
            ownership[path] = project_code(path, cfg.root)
        return ownership[path]

    if proof is not None:
        proof.ownership = ownership
    def unknown(message, depth=0):
        reasons[message] = min(depth, reasons.get(message, depth))
    if anchor.receiver:
        unknown('instance/class receiver needs a calibrated project test')
    if isinstance(function, ast.AsyncFunctionDef) or function.args.vararg or function.args.kwarg:
        unknown('async/variadic execution is not proved pure')
    globals_ = _literal_globals(tree)
    definitions = _definitions(tree)
    bindings = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    bindings |= set(globals_)
    bindings |= {a.asname or a.name.split('.')[0] for s in tree.body if isinstance(s, ast.Import) for a in s.names}
    bindings |= {a.asname or a.name for s in tree.body if isinstance(s, ast.ImportFrom) for a in s.names}
    imports = {}

    def annotation_safe(node, type_names):
        if node is None or isinstance(node, ast.Constant) and (node.value is None or isinstance(node.value, str)):
            return True
        if isinstance(node, ast.Name):
            return node.id in _TYPES or node.id in type_names or node.id in definitions
        if isinstance(node, ast.Subscript):
            return isinstance(node.value, ast.Name) and type_names.get(node.value.id) in ('Literal', 'Optional', 'Annotated') and \
                (annotation_safe(node.slice, type_names) or isinstance(node.slice, ast.Tuple)
                 and all(annotation_safe(x, type_names) for x in node.slice.elts))
        if isinstance(node, ast.Constant):
            return type(node.value) in (bool, int, float)
        return isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) and \
            annotation_safe(node.left, type_names) and annotation_safe(node.right, type_names)

    def definition_safe(node, postponed, type_names):
        if isinstance(node, ast.ClassDef):
            if node.decorator_list or node.keywords or any(not isinstance(b, ast.Name) or b.id != 'object' for b in node.bases):
                unknown(f'module class initialization is not proved pure: {node.name}')
            statements(node.body, postponed, type_names)
            return
        if node.decorator_list:
            unknown(f'function decorators are not proved pure: {node.name}')
        for value in [*node.args.defaults, *[x for x in node.args.kw_defaults if x is not None]]:
            if literal_value(value, _NO_LITERAL) is _NO_LITERAL:
                unknown(f'function default initialization is not a literal: {node.name}')
        if not postponed and not all(annotation_safe(x, type_names)
                                     for x in [node.returns, *[a.annotation for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)]]):
            unknown(f'function annotation initialization is not proved pure: {node.name}')

    def imported(module, names, origin=None, depth=0):
        if module in _PURE_MODULES and not owned(getattr(sys.modules.get(module), '__file__', None) or 'built-in'):
            return
        for count in range(1, len(module.split('.')) + 1):
            name = '.'.join(module.split('.')[:count])
            spec = find(name)
            if spec is None or not spec.origin:
                unknown(f'module initialization import is unresolved: {name}')
                continue
            trusted = name in _TYPE_IMPORTS and name in sys.modules and spec.origin == getattr(sys.modules[name].__spec__, 'origin', None)
            if trusted and names <= _TYPE_IMPORTS[name]:
                continue
            if not str(spec.origin).endswith('.py') or not owned(spec.origin):
                unknown(f'module initialization of {name} is not proved pure')
                continue
            pending.append((Path(spec.origin), name, origin, depth))
        # A from import may initialize a child submodule, not only its package.
        for member in sorted(names):
            child = find(module + '.' + member)
            if child and child.origin:
                if str(child.origin).endswith('.py') and owned(child.origin):
                    pending.append((Path(child.origin), module + '.' + member, origin, depth))
                else:
                    unknown(f'imported child initialization is not proved pure: {module}.{member}')

    def statements(body, postponed, type_names, module='', path='', origin=None, depth=0):
        for statement in body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                definition_safe(statement, postponed, type_names)
            elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str) or isinstance(statement, ast.Pass):
                continue
            elif isinstance(statement, ast.ImportFrom) and statement.module == '__future__':
                if any(a.name != 'annotations' for a in statement.names):
                    unknown('unknown future initialization')
            elif isinstance(statement, (ast.Import, ast.ImportFrom)):
                imported_at = f'{path}:{statement.lineno}' if path else None
                if isinstance(statement, ast.Import):
                    for alias in statement.names:
                        imported(alias.name, set(), imported_at, depth + 1)
                else:
                    name = statement.module or ''
                    if statement.level:
                        spec = find(module) if module else None
                        package = module if spec and spec.submodule_search_locations is not None else module.rpartition('.')[0]
                        try:
                            name = importlib.util.resolve_name('.' * statement.level + name, package)
                        except ImportError as error:
                            unknown(f'relative module initialization is unresolved: {error}')
                            continue
                    names = {a.name for a in statement.names}
                    if '*' in names:
                        unknown('star import initialization is not proved pure')
                    imported(name, names, imported_at, depth + 1)
                    if name in _TYPE_IMPORTS and module == anchor.module:
                        type_names.update({a.asname or a.name: a.name for a in statement.names if a.name in _TYPE_IMPORTS[name]})
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                if not all(isinstance(t, ast.Name) for t in targets):
                    if origin is not None:
                        unknown(f'{origin} imports {module}, whose initialization writes an attribute or item '
                                f'at {path}:{statement.lineno}', depth)
                    else:
                        unknown('module initialization writes an attribute or item')
                if statement.value is not None and literal_value(statement.value, _NO_LITERAL) is _NO_LITERAL:
                    unknown('module initialization computes a nonliteral value')
                if isinstance(statement, ast.AnnAssign) and not postponed and not annotation_safe(statement.annotation, type_names):
                    unknown('module field annotation initialization is not proved pure')
            elif isinstance(statement, ast.If) and ast.dump(statement.test) == ast.dump(ast.parse('__name__ == "__main__"', mode='eval').body):
                statements(statement.orelse, postponed, type_names, module, path, origin, depth)
            else:
                unknown(f'module initialization contains {type(statement).__name__}')

    def module_safe(path, module, origin, depth):
        lexical = path
        path = path.resolve()
        if path in checked:
            return
        checked.add(path)
        if path == (cfg.root / anchor.file).resolve():
            module_tree = tree
            if proof is not None:
                proof.sources[lexical] = path, anchor.source_digest
        else:
            raw = path.read_bytes()
            module_tree = ast.parse(read_source(path, data=raw), str(path))
            if proof is not None:
                proof.sources[lexical] = path, content_digest(path, data=raw)
        postponed = any(isinstance(s, ast.ImportFrom) and s.module == '__future__' and any(a.name == 'annotations' for a in s.names) for s in module_tree.body)
        type_names = imports if module == anchor.module else {}
        statements(module_tree.body, postponed, type_names, module, cfg.rel(path), origin, depth)

    # Importing a package child executes each parent initializer as well.
    imported(anchor.module, set())
    # Visit the nearest import first, including a direct import discovered after an indirect one.
    while pending:
        module_safe(*pending.popleft())
    if (bindings & set(_TYPES)) - set(imports):
        unknown('simple type name is shadowed by a project binding')
    if reasons:
        unknown('a calibrated_by=TEST binding reads the call from that test\'s own run, without this proof',
                depth=max(reasons.values()) + 1)
    return sorted(reasons, key=reasons.__getitem__)
