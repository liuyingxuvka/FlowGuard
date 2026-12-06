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


@dataclass(frozen=True)
class Issue:
    level: str
    code: str
    message: str
    file: str = ''
    line: int = 0
    name: str = ''
    places: tuple = ()      # a finding of several comments (code 'parameters'): each copy's `path:function`
    detail: tuple = ()      # further lines only `show --last` prints
    step: str = ''          # the next step of a finding of several comments, apart from its fact (`message`)

    def __post_init__(self):
        # a cached issue comes back from JSON with lists
        object.__setattr__(self, 'places', tuple(self.places))
        object.__setattr__(self, 'detail', tuple(self.detail))

    @property
    def stated(self):
        """The issue as a rule or a flow bound to its anchor states it (`Engine.anchor_errors`, `flow`): a finding of
        several comments (code 'parameters'), whose fact names the copies, after the anchor it is about (`same anchor
        PROJECT_SCOPE: scope.py:can_view(user, project): bool and ... take different parameters`), so that the rule's
        own step follows it; any other issue's message, which names its anchor itself."""
        return f'same anchor {self.name}: {self.message}' if self.places else self.message


def _status(issues):
    return 'red' if any(i.level == 'red' for i in issues) else 'grey' if issues else 'ok'


@dataclass(frozen=True)
class Parameter:
    name: str
    unit: str
    source_type: str
    role: str = 'input'
    inferred: bool = False
    alias: str = ''          # the source parameter this declared name maps to: ELIGIBLE(days=overdue_days)

    @property
    def source(self):
        return self.alias or self.name


@dataclass(frozen=True)
class Anchor:
    kind: str
    name: str
    file: str
    module: str
    qual: str
    line: int
    target_line: int
    parameters: tuple[Parameter, ...] = ()
    output: str = ''
    output_type: str = ''
    values: tuple = ()
    calibrated_by: str = ''
    issues: tuple[Issue, ...] = ()
    source_digest: str = ''
    receiver: str = ''
    source_role: str = 'production'
    owner: bool = False      # `# flowguard: same NAME ref` on a function: the reference its same-name copies follow
    writers: tuple = ()      # `# flowguard: writers Table.column f,path:g`: the module:function positions that may write it
    pairs: tuple = ()        # `together Table.column Model.field[=value],...`: fields every write of this one also writes
    alone: tuple = ()        # its `except=path:function(reason),...`: writers that may write it alone, with why
    on: str = ''             # `on=update` / `on=create`: the pairs hold only for writes that change a row / make one
    projection: str = ''     # `-> result[0]` / `-> result.ok`: copies are compared on this part of the result
    fields: tuple = ()       # `fields days=(today - hire.due).days`: rule fields read from each call's own arguments
    returns: str = ''        # the return type its source declares, as written (`bool`, `Project[]`): named, never compared
    literal: str = ''        # the source value of a static `same` assignment

    @property
    def inputs(self):
        return tuple(p for p in self.parameters if p.role == 'input')

    @property
    def contexts(self):
        return tuple(p for p in self.parameters if p.role == 'context')

    @property
    def target(self):
        return self.module + ':' + self.qual

    @property
    def status(self):
        return _status(self.issues)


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

    def named(self, name, kind=None):
        return tuple(a for a in self.by_name.get(name, ()) if kind is None or a.kind == kind)

    @property
    def status(self):
        return _status(self.issues)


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


_NAME = r'[^\W\d][\w.-]*'
# `sensor` and `owner` are the 4.2 spellings 5.0 removed: read only to be red at their line (`_removed`)
_HEAD = re.compile(r'#\s*flowguard:\s*(sensor|states|event|owner|same|together|writers)\b\s*(.*)')
_FOREIGN_HEAD = re.compile(r'//\s*flowguard:\s*(sensor|owner|same|together|writers)\b\s*(.*)$')
_QUAL = r'(?:[^\W\d]|\$)[\w$]*(?:\.(?:[^\W\d]|\$)[\w$]*)*'
_PROJECTION = r'result(?:\[[^\]]*\]|\.[^\W\d]\w*)+'
_SESSION = ContextVar('flowguard_anchor_session', default=None)
# What one verified session already read about a source anchor before calling it: the project's sources,
# configuration and import path are fixed for the session (imports.prepare refuses a change).
_SESSION_FACTS = ContextVar('flowguard_anchor_session_facts', default=None)
_TYPES = {'bool': bool, 'int': int, 'float': float, 'str': str, 'None': type(None),
          'Decimal': Decimal, 'date': date, 'datetime': datetime, 'timedelta': timedelta}

_TOOL_PRAGMA = re.compile(r"""
    '(?:\\.|[^'\\])*(?:'|$) | "(?:\\.|[^"\\])*(?:"|$) | \x60(?:\\.|[^\x60\\])*(?:\x60|$)
    | (?P<pragma>(?<!\S)(?:
        \#\s*(?:noqa(?:\s*:\s*[^#]*)? | type:\s*ignore(?:\[[^\]\n]*\])? | (?:pragma|pylint):\s*[^#]*)
        | //\s*eslint-disable-line(?:\s+(?:(?!//).)*)?
    ))\s*$
""", re.X)


def _agreement(kind, body, *, foreign=False):
    """Translate the public spellings into the one existing anchor representation: (kind, body, reference). `same`
    is a `sensor`, `same NAME ref` its reference, and `together` and `writers` are an `owner` of a field."""
    for token in _TOOL_PRAGMA.finditer(body):
        if token['pragma'] and token['pragma'].startswith('//') == foreign:
            body = body[:token.start()].rstrip()
            break
    if kind == 'same':
        reference = re.match(r'(' + _NAME + r')\s+ref\b(.*)', body)
        return 'sensor', reference[1] + reference[2] if reference else body, bool(reference)
    if kind in ('together', 'writers'):
        parts = re.fullmatch(r'(' + _NAME + r')\s+(\S+)(.*)', body)
        if parts is None:
            rest = f': {body!r}' if body else ''
            raise ValueError(f'{kind} needs a field and its {"partners" if kind == "together" else "writers"}{rest}')
        name, values, options = parts.groups()
        if kind == 'writers' and options.strip():
            raise ValueError(f'writers needs a comma-separated list of functions: {options.strip()!r}')
        if kind == 'together':
            if re.search(r'(?<!\S)(?:writers|with|alone)=', options):
                raise ValueError('together options are on= and except=')
            options = re.sub(r'(?<!\S)except=', 'alone=', options)
        return 'owner', name + (' with=' if kind == 'together' else ' writers=') + values + options, False
    return kind, body, False


def _position(text, file, module):
    """Scope new bare names locally; repository paths are resolved by the source index."""
    from ..structure.readers.registry import language_for, module_name
    path, colon, qual = text.rpartition(':')
    if not colon:
        if not re.fullmatch(_QUAL, text):
            raise ValueError('a writer needs a function name or repository-relative path:function')
        return module + ':' + text
    if not re.fullmatch(_QUAL, qual) or not path or path.startswith('/') or '\\' in path \
            or any(part in ('', '.', '..') for part in path.split('/')) or ':' in path:
        raise ValueError('a code position needs a repository-relative path:function')
    language = language_for(path)
    if language is None:
        raise ValueError('a code position needs a source file path:function')
    target = module if path == file else path if language == 'python' else module_name(path)
    return target + ':' + qual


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


def _declared_name(file, qual, data):
    """The name a 4.3 position spells a map function by (as `_Positions` reads it): its qual, a JS/TS function's as
    its reader declared it (`data`, the node's raw facts), a member of an object or class with its holder as a member
    access spells it (`service.save`, also the arrow function of `getAll: (params) => ...` as `demandApi.getAll`)."""
    from ..structure.readers.registry import ECMA, language_for
    if language_for(file) not in ECMA:
        return qual
    return (data['holder'] + '.' + data['member']) if data.get('holder') else data['declared_qual']


_REMOVED_HEAD = {'#': re.compile(r'#\s*flowguard:\s*(sensor|owner)\b\s*(.*)'),
                 '//': re.compile(r'//\s*flowguard:\s*(sensor|owner)\b\s*(.*)$')}
_OLD_OPTION = re.compile(r'(?<!\S)(?:writers|with|alone|on)=')


def _locator(named, modules):
    """`locate(name)` for `_removed`: the functions a 4.2 writer or alone= name meant, [(file, declared name)]. A bare
    name meant every function of that name or ending in `.name`, in any file (4.2's `_allowed`), a `module:function`
    that module's function. `named(short)` gives (file, module, qual, declared name) of the functions whose qual ends
    in `short`; `modules` is {file: module}."""
    files = {module: file for file, module in modules.items()}

    def locate(name):
        target, colon, qual = name.rpartition(':')
        rows = named((qual if colon else name).rpartition('.')[2])
        if colon:
            found = [(file, declared) for file, module, own, declared in rows if module == target and own == qual]
            return found or ([(files[target], qual)] if target in files else [])
        return list(dict.fromkeys((file, declared) for file, module, own, declared in rows
                                  if name in (own, declared) or own.endswith('.' + name) or declared.endswith('.' + name)))
    return locate


def _graph_locator(graph, modules):
    """`_locator` over every function of the map."""
    from ..structure import store

    def named(short):
        return [(file, module, qual, _declared_name(file, qual, store.unpack(raw) if raw else {}))
                for file, module, qual, raw in graph.con.execute(
            "SELECT file, module, qual, raw FROM node WHERE short = ? AND kind IN ('function', 'method') ORDER BY file, line",
            (short,))]
    return _locator(named, modules)


def _removed(kind, body, file, module, line, locate, *, followed):
    """The red of a FlowGuard 4.2 comment spelling, which 5.0 removed, at its line: `sensor NAME`, `owner NAME` above a
    function, and the data owners `owner A with=B,C on=... alone=f(reason)` and `owner A writers=f,g`. Nothing of the
    comment is read with its old meaning; its step is the 4.3 comment that says the same (upgrade-4.3.md, "Comment
    spellings"): `same NAME`, `same NAME ref`, `together A B,C` (`B=value` and `on=` kept), `except=path:f(reason)`
    and `writers A f,g`, and an owner line with both writers= and with= becomes a together line and a writers line.
    A 4.2 bare name in alone= or writers= meant the function of that name in any file, a 4.2 `module:function` that
    module's function: `locate(name)` gives the functions it meant (`_locator`), each spelled as 4.3 does, a function
    of the comment's own file bare (with its path in except=, which needs one) and another file's path:function. A
    name that meant no function stays as written (with the comment's own path in except=). `followed` says whether the
    comment is on a function as `same` needs one (declared right after it): a bare `owner NAME` on no function names
    none, and its step says where `same NAME ref` goes, or to delete the comment."""
    comment = '#' if file.endswith('.py') else '//'
    body = body.strip()
    name = (re.match(_NAME, body) or [''])[0]

    def issue(feature, *rewrites, why='', after=''):
        step = ' and, on its own line, '.join(f'{comment} flowguard: {_inline(text)}' for text in rewrites)
        verb = 'were' if ' and ' in feature else 'was'
        return Issue('red', 'removed', f'{feature} {verb} removed in 5.0{why} -> write {step}{after}', file, line, name)

    def positions(value, path):
        found = locate(value)
        if not found:
            return [f'{file}:{value}' if path and ':' not in value else value]
        return [declared if where == file and not path else f'{where}:{declared}' for where, declared in found]
    if kind == 'sensor':
        return issue('sensor', 'same ' + (body or 'NAME'))
    listed = _DATA_OWNER.fullmatch(body)
    if listed and (listed['writers'] or listed['with'] or listed['alone'] or listed['on']):
        writers = dict.fromkeys(position for value in (listed['writers'] or '').split(',') if value
                                for position in positions(value, False))
        exceptions = dict.fromkeys(f'{position}({reason}' for item in re.findall(r'[^\s(),]+\([^()]*\)', listed['alone'] or '')
                                   for target, _, reason in [item.partition('(')] for position in positions(target, True))
        partners = ','.join(value for value in (listed['with'] or '').split(',') if value)
        rewrites = []
        if listed['with'] or listed['on'] or listed['alone']:
            rewrites.append(f'together {name} {partners or "PARTNERS"}' + (f' on={listed["on"]}' if listed['on'] else '')
                            + (' except=' + ','.join(exceptions) if exceptions else ''))
        if writers:
            rewrites.append(f'writers {name} ' + ','.join(writers))
        features = [option + '=' for option in ('writers', 'with', 'alone') if listed[option]] or ['on=']
        if rewrites:            # a writers= list of commas alone says no 4.3 comment
            return issue('owner ' + ' and '.join([', '.join(features[:-1]), features[-1]] if len(features) > 1 else features),
                         *rewrites)
    elif name and not _OLD_OPTION.search(body):
        if not followed:
            return issue('owner NAME', f'same {name} ref{body[len(name):]}', why='; this comment is on no function',
                         after=' on the line above the function it names, or delete the comment')
        return issue('owner NAME above a function', f'same {name} ref{body[len(name):]}')
    return issue('owner', 'same NAME ref above a function, together FIELD PARTNERS or writers FIELD FUNCTIONS')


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


def _lines(text):
    """A source's lines as its readers number them: Python's tokenizer and the JS/TS parser break a line only at a
    newline, every \\r\\n and lone \\r being one (as `read_source` and the readers' `parse` make them), never at a form
    feed or another character `str.splitlines` breaks at (\\x0b, \\x0c, \\x1c-\\x1e, \\x85, U+2028, U+2029)."""
    return text.replace('\r\n', '\n').replace('\r', '\n').split('\n')


def _inline(spelled):
    """A comment's or the code's own spelling inside a message: its ` -> ` written `->`, as ` -> ` is where a FlowGuard
    line puts its next step (`red: comment a.py:5: anchor return type bool->extra != source bool -> correct ...`)."""
    return str(spelled).replace(' -> ', '->')


def _annotation(node):
    if node is None:
        return '?'
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ast.unparse(node)


def _type_node(text):
    node = ast.parse(text, mode='eval').body
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return _type_node(node.value)
    return node


def _annotated_arguments(node):
    if (isinstance(node, ast.Subscript) and ast.unparse(node.value).split('.')[-1] == 'Annotated'
            and isinstance(node.slice, ast.Tuple) and len(node.slice.elts) >= 2):
        return node.slice.elts
    return ()


def _kind(text):
    """Types are syntax, never eval of a project's annotations."""
    node = _type_node(text)
    if isinstance(node, ast.Name) and node.id in _TYPES:
        return cells.kind_of(_TYPES[node.id])
    if isinstance(node, ast.Constant) and node.value is None:
        return None
    if isinstance(node, ast.Subscript):
        name = ast.unparse(node.value).removeprefix('typing.')
        if name == 'Annotated':
            arguments = _annotated_arguments(node)
            if not arguments:
                raise ValueError('Annotated requires a type and metadata')
            return _kind(ast.unparse(arguments[0]))
        if name == 'Optional':
            result = _kind(ast.unparse(node.slice))
            result.optional = True
            return result
        if name == 'Literal':
            values = ast.literal_eval(node.slice)
            values = values if isinstance(values, tuple) else (values,)
            if not values or any(type(v) not in (bool, int, float, str, type(None)) for v in values):
                raise ValueError('Literal needs simple literal values')
            return cells.Kind('enum', literals=values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        a, b = ast.unparse(node.left), ast.unparse(node.right)
        if a == 'None' or b == 'None':
            result = _kind(b if a == 'None' else a)
            result.optional = True
            return result
    raise ValueError(f'unsupported simple type: {text}')


def _source_types(tree):
    aliases, modules = {}, {}
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and not statement.level:
            allowed = _TYPE_IMPORTS.get(statement.module, ())
            aliases.update({a.asname or a.name: a.name for a in statement.names if a.name in allowed})
        elif isinstance(statement, ast.Import):
            modules.update({a.asname or a.name: a.name for a in statement.names if a.name in ('typing', 'decimal', 'datetime')})
    def annotation(node):
        if node is None:
            return '?'
        class Names(ast.NodeTransformer):
            def visit_Name(self, current):
                return ast.Name(id=aliases.get(current.id, current.id), ctx=ast.Load())
            def visit_Attribute(self, current):
                if isinstance(current.value, ast.Name) and current.value.id in modules and current.attr in _TYPE_IMPORTS[modules[current.value.id]]:
                    return ast.Name(id=current.attr, ctx=ast.Load())
                return self.generic_visit(current)
        # Parse a fresh expression; never mutate the extractor's source AST.
        return ast.unparse(Names().visit(_type_node(_annotation(node))))
    return annotation


def _parameter_role(text, enum_names=()):
    if text == '?' or text in enum_names:
        return 'input'  # The runtime may infer this one parameter from an actual primitive.
    try:
        _kind(text)
        return 'input'
    except (ValueError, SyntaxError, TypeError, AttributeError):
        return 'context'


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


def _enum_names(tree, bases=('Enum', 'IntEnum', 'StrEnum')):
    names, modules = set(), set()
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.module == 'enum' and not statement.level:
            names.update(a.asname or a.name for a in statement.names if a.name in bases)
        elif isinstance(statement, ast.Import):
            modules.update(a.asname or a.name for a in statement.names if a.name == 'enum')
    return {n.name for n in tree.body if isinstance(n, ast.ClassDef) and any(
        isinstance(b, ast.Name) and b.id in names or isinstance(b, ast.Attribute) and
        isinstance(b.value, ast.Name) and b.value.id in modules and b.attr in bases for b in n.bases)}


def _base_type(text):
    try:
        node = _type_node(text)
    except SyntaxError:
        return text
    if arguments := _annotated_arguments(node):
        return ast.unparse(arguments[0])
    return ast.unparse(node).removeprefix('typing.')


def _type_id(text):
    try:
        kind = _kind(text)
        return (kind.name, kind.optional, tuple(sorted((type(v).__name__, repr(v)) for v in kind.literals))) if kind else ('None',)
    except (ValueError, SyntaxError, TypeError, AttributeError):
        return _base_type(text)


def _unit(text):
    if text == '?':
        return ''
    arguments = _annotated_arguments(_type_node(text))
    if len(arguments) == 2 and isinstance(arguments[1], ast.Constant) and isinstance(arguments[1].value, str):
        return arguments[1].value
    return ''


def _definitions(tree):
    """Use the map's spelling of lexical quals, without executing a definition."""
    found = {}
    def visit(body, prefix='', cls=''):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = prefix + node.name
                found[qual] = (node, cls)
                visit(node.body, qual + '.', qual if isinstance(node, ast.ClassDef) else '')
            elif isinstance(node, (ast.If, ast.Try, ast.With)):
                visit(node.body + getattr(node, 'orelse', []) + getattr(node, 'finalbody', [])
                      + [s for h in getattr(node, 'handlers', []) for s in h.body], prefix, cls)
    visit(tree.body)
    return found


@lru_cache(maxsize=256)
def runtime_starts(path, digest):
    """The code start for each definition, cached by the source bytes the capture checked."""
    try:
        tree = ast.parse(read_source(path), filename=str(path))
    except (OSError, SyntaxError, ValueError) as error:
        return {}, f'{type(error).__name__}: {error}'
    return {(qual, node.lineno): node.decorator_list[0].lineno if node.decorator_list else node.lineno
            for qual, (node, _) in _definitions(tree).items() if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}, ''


def _class_nodes(node):
    stack = list(node.body)
    while stack:
        current = stack.pop()
        if isinstance(current, ast.ClassDef):
            continue
        yield current
        stack.extend(ast.iter_child_nodes(current))


def _parts(text, delimiter=','):
    """Split annotations without splitting Literal['a', 'b'] or quoted units."""
    start, depth, result = 0, 0, []
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type != tokenize.OP:
            continue
        if token.string in ('(', '[', '{'):
            depth += 1
        elif token.string in (')', ']', '}'):
            depth -= 1
        elif token.string == delimiter and depth == 0:
            result.append(text[start:token.start[1]].strip())
            start = token.end[1]
    return result + ([text[start:].strip()] if text[start:].strip() else [])


FIELDS_HELP = ('syntax: fields name=expression name=expression; expressions use the function parameters and module names, for example '
               '# flowguard: same FEE fields days=(today - hire.due).days member=customer.is_member')


def _tokens(text):
    return [token for token in tokenize.generate_tokens(io.StringIO(text).readline)
            if token.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER, tokenize.INDENT, tokenize.DEDENT)]


def _split_fields(body):
    """(head, field text or None): an anchor's head before its top-level `fields` keyword. `fields` is
    the keyword when a field name follows it, so `-> fields: int` stays an output name."""
    tokens, depth = _tokens(body), 0
    for index, token in enumerate(tokens):
        if token.type == tokenize.OP and token.string in ('(', '[', '{'):
            depth += 1
        elif token.type == tokenize.OP and token.string in (')', ']', '}'):
            depth -= 1
        elif index and depth == 0 and token.type == tokenize.NAME and token.string == 'fields' and (
                index + 1 == len(tokens) or tokens[index + 1].type == tokenize.NAME):
            return body[:token.start[1]].rstrip(), body[token.end[1]:].strip()
    return body, None


def _field_items(text):
    """[(name, expression)] of `name=expression name=expression`; ValueError says what is wrong.
    An expression runs to the next top-level `name=`; `==` and keyword arguments inside calls stay in it."""
    tokens, depth, starts = _tokens(text), 0, []
    for index, token in enumerate(tokens):
        if token.type == tokenize.OP and token.string in ('(', '[', '{'):
            depth += 1
        elif token.type == tokenize.OP and token.string in (')', ']', '}'):
            depth -= 1
        elif depth == 0 and token.type == tokenize.NAME and index + 1 < len(tokens) \
                and tokens[index + 1].type == tokenize.OP and tokens[index + 1].string == '=':
            starts.append(index)
    if not starts or starts[0] != 0:
        raise ValueError('fields must be followed by name=expression' + (f', {text!r} is not' if text else ''))
    items = []
    for position, index in enumerate(starts):
        name = tokens[index].string
        end = tokens[starts[position + 1]].start[1] if position + 1 < len(starts) else len(text)
        expression = text[tokens[index + 1].end[1]:end].strip()
        if keyword.iskeyword(name):
            raise ValueError(f'field name {name} is a Python keyword')
        if not expression:
            raise ValueError(f'field {name} has no expression')
        try:
            ast.parse(expression, mode='eval')
        except SyntaxError as error:
            raise ValueError(f'field {name} expression {expression} is not a Python expression ({error.msg})') from None
        items.append((name, expression))
    names = [name for name, _ in items]
    if len(set(names)) != len(names):
        raise ValueError('duplicate field names: ' + ', '.join(sorted({name for name in names if names.count(name) > 1})))
    return tuple(items)


def _return_type(node, params):
    if node.returns is not None:
        return _annotation(node.returns)
    def value_type(value):
        if value is None:
            return 'None'
        if isinstance(value, ast.Constant):
            return 'None' if value.value is None else type(value.value).__name__
        if isinstance(value, ast.Compare) or isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not):
            return 'bool'
        if isinstance(value, ast.Name):
            return params.get(value.id, '?')
        if isinstance(value, ast.IfExp):
            a, b = value_type(value.body), value_type(value.orelse)
            return a if a == b else '?'
        if isinstance(value, ast.BoolOp):
            types = {value_type(x) for x in value.values}
            return next(iter(types)) if len(types) == 1 else '?'
        return '?'
    def returns(body):
        if not body:
            return False
        last = body[-1]
        return isinstance(last, (ast.Return, ast.Raise)) or isinstance(last, ast.If) and returns(last.body) and returns(last.orelse)
    own = []
    def walk(body):
        for n in body:
            if isinstance(n, ast.Return):
                own.append(value_type(n.value))
            elif not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for _, field in ast.iter_fields(n):
                    if isinstance(field, list) and any(isinstance(x, ast.stmt) for x in field):
                        walk([x for x in field if isinstance(x, ast.stmt)])
    walk(node.body)
    if not returns(node.body):
        own.append('None')
    kinds = set(own)
    return next(iter(kinds)) if len(kinds) == 1 else '?'


_SEQUENCES = (tuple, list, set, frozenset)
_NO_LITERAL = object()


def _literal_member(value):
    """One stable, typed value key for the map, independent of collection ordering in the running process."""
    kind = type(value)
    if kind is dict:
        member = tuple(sorted((_literal_member(key), _literal_member(part)) for key, part in value.items()))
    elif kind in _SEQUENCES:
        items = tuple(map(_literal_member, value))
        member = tuple(sorted(items)) if kind in (set, frozenset) else items
    else:
        member = repr(value)
    return kind.__name__, member


def _hashable_literal(value):
    return all(map(_hashable_literal, value)) if type(value) is tuple else type(value) not in (dict, list, set)


def _literal_assignment(node, constructors):
    """A single, module-level name assigned source literals, including the builtin `frozenset` of a literal."""
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
    elif isinstance(node, ast.AnnAssign):
        target = node.target
    else:
        return None
    if not isinstance(target, ast.Name) or node.value is None:
        return None
    expression = node.value
    if isinstance(expression, ast.Call):
        if not isinstance(expression.func, ast.Name) or expression.func.id not in constructors:
            return None
        if expression.func.id == 'frozenset':
            if expression.keywords or len(expression.args) > 1:
                return None
            items = literal_value(expression.args[0], _NO_LITERAL) if expression.args else ()
            if type(items) not in (*_SEQUENCES, dict) or not all(map(_hashable_literal, items)):
                return None
            values = tuple(sorted({repr(_literal_member(item)) for item in items}))
            return target.id, ('frozenset', *values), ast.unparse(node.value)
    value = literal_value(expression, _NO_LITERAL)
    if value is _NO_LITERAL:
        return None
    kind = type(value)
    if kind is dict:
        values = sorted(repr(_literal_member(item)) for item in value)
    else:
        values = [repr(item) for item in _literal_member(value)[1]] if kind in _SEQUENCES else [repr(_literal_member(value))]
    return target.id, (kind.__name__, *values), ast.unparse(node.value)


def literal_copies_equal(left, right):
    """Tuple and list order matters within their own type; different sequence types compare by membership."""
    a, *left = left
    b, *right = right
    if a == b:
        return left == right
    sequences = {kind.__name__ for kind in _SEQUENCES}
    return a in sequences and b in sequences and set(left) == set(right)


def source_facts(tree, text, module, file, *, source_digest='', is_test=False):
    """Canonical comment parse, called with the extractor's already parsed AST."""
    definitions, entries, problems = _definitions(tree), [], []
    enum_names, annotation = _enum_names(tree), _source_types(tree)
    lines = _lines(text)
    from ..structure.extract import module_bindings
    constructors = {'set', 'frozenset'} - module_bindings(tree, text) if 'set' in text else set()
    def issue(level, code, message, line, name=''):
        return Issue(level, code, message, file, line, name)

    def following(line, column):
        """(qual, node, class) of each function a comment at `line` and `column` is on: declared after it at its
        indentation, with only blank and comment lines between."""
        found = []
        for qual, (node, cls) in definitions.items():
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            first = min([node.lineno] + [d.lineno for d in node.decorator_list if d.lineno > line])
            if first > line and len(lines[first - 1]) - len(lines[first - 1].lstrip()) == column and \
                    all(not s.strip() or s.lstrip().startswith('#') for s in lines[line:first - 1]):
                found.append((qual, node, cls))
        return found
    # this file's own functions: the reader of one file knows no other (`collect` reads a removed spelling again)
    locate = _locator(lambda short: [(file, module, qual, qual) for qual, (node, _) in definitions.items()
                                     if not isinstance(node, ast.ClassDef) and qual.rpartition('.')[2] == short],
                      {file: module})
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        match = _HEAD.fullmatch(token.string) if token.type == tokenize.COMMENT else None
        if not match:
            continue
        spelling, body = match.groups()
        line, column = token.start
        if spelling in ('sensor', 'owner'):
            problems.append(_removed(spelling, body, file, module, line, locate, followed=bool(following(line, column))))
            continue
        try:
            kind, body, reference = _agreement(spelling, body)
        except ValueError as error:
            problems.append(issue('red', 'syntax', str(error), line))
            continue
        calibration = re.search(r'\s+calibrated_by=(\S+)(?=\s+fields\s|\s*$)', body)
        calibrated_by = calibration[1] if calibration else ''
        body = body[:calibration.start()] + body[calibration.end():] if calibration else body
        local = []
        try:
            body, field_text = _split_fields(body)
            fields = _field_items(field_text) if field_text is not None else ()
        except (ValueError, tokenize.TokenError) as error:
            # A wrong anchor is red at its own line, with the way to write it.
            reason = (f'invalid anchor: unmatched parentheses or quotes ({error.args[0]})' if isinstance(error, tokenize.TokenError)
                      else f'invalid fields: {error}')
            problems.append(issue('red', 'syntax', f'{file}:{line} {reason}' + ('' if isinstance(error, tokenize.TokenError)
                                  else '. ' + FIELDS_HELP), line))
            continue
        if fields and kind in ('states', 'event'):
            problems.append(issue('red', 'syntax', f'{file}:{line} fields apply only to same NAME and same NAME ref anchors. {FIELDS_HELP}', line))
            continue
        if kind == 'owner':
            data_owner = _data_owner(spelling, body, file, module, line, is_test)
            if isinstance(data_owner, dict) and fields:
                problems.append(issue('red', 'syntax', f'{file}:{line} {spelling} cannot have fields; fields apply only to decision functions. {FIELDS_HELP}', line))
                continue
            (entries if isinstance(data_owner, dict) else problems).append(data_owner)
            continue
        if kind == 'states':
            parsed = re.fullmatch(r'(' + _NAME + r')\s*=\s*(.+)', body)
            if not parsed or '.' not in parsed[1]:
                problems.append(issue('red', 'syntax', 'states needs Class.field = value | value', line))
                continue
            name, raw = parsed.groups()
            cls, _, field_name = name.rpartition('.')
            target = definitions.get(cls)
            values = []
            # _split_fields already tokenized this line and reported any unbalanced syntax.
            for part in _parts(raw, '|'):
                value = literal_value(part, _NO_LITERAL)
                if value is _NO_LITERAL:
                    value = part if part.isidentifier() else None
                if value is None and part != 'None':
                    local.append(issue('red', 'states-values', f'unsupported state literal: {part}', line, name))
                if type(value) not in (str, bool, int, float, type(None)):
                    local.append(issue('red', 'states-values', 'states need simple literal values', line, name))
                    value = repr(value)
                values.append(value)
            if len(set(map(repr, values))) != len(values):
                local.append(issue('red', 'states-values', 'state values repeat', line, name))
            if not values:
                local.append(issue('red', 'states-values', 'states need at least one literal value', line, name))
            field_nodes = []
            if target and isinstance(target[0], ast.ClassDef):
                field_nodes = [n for n in _class_nodes(target[0]) if isinstance(n, (ast.Assign, ast.AnnAssign)) and
                               any(isinstance(t, ast.Name) and t.id == field_name or isinstance(t, ast.Attribute) and
                                   isinstance(t.value, ast.Name) and t.value.id == 'self' and t.attr == field_name
                                   for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))]
            if not field_nodes:
                local.append(issue('red', 'target-missing', f'state field {name} is not in source', line, name))
            # The values written to the field are checked by value_gate, over all of its writes.
            entry = Anchor(kind, name, file, module, name, line, field_nodes[0].lineno if field_nodes else 0,
                           values=tuple(values), calibrated_by=calibrated_by, issues=tuple(local),
                           source_digest=source_digest, source_role='test' if is_test else 'production')
        else:
            parsed = re.fullmatch(r'(' + _NAME + r')(?:\s*\((.*)\))?(?:\s*->\s*(?:(' + _NAME + r')\s*:\s*(.+)|(' + _PROJECTION + r')))?\s*', body)
            if not parsed or kind == 'event' and (parsed[3] or parsed[5]) or parsed[5] and not _projection_path(parsed[5]):
                unread = (parsed[5] or parsed[3]) if parsed else body
                problem = f': {unread!r}' if unread else ''
                problems.append(issue('red', 'syntax', f'invalid {spelling} anchor syntax{problem}', line))
                continue
            name, raw, output_name, output_type, projection = parsed.groups()
            if kind == 'sensor' and column == 0 and not reference \
                    and raw is output_name is output_type is projection is None and not fields and not calibrated_by:
                candidate = next((node for node in tree.body if node.lineno > line), None)
                if candidate is not None and all(not row.strip() or row.lstrip().startswith('#')
                                                 for row in lines[line:candidate.lineno - 1]):
                    literal = _literal_assignment(candidate, constructors)
                    if literal is not None:
                        qual, values, written = literal
                        entries.append(asdict(Anchor('literal', name, file, module, qual, line, candidate.lineno,
                            values=values, source_digest=source_digest, source_role='test' if is_test else 'production',
                            owner=reference, literal=written)))
                        continue
            candidates = following(line, column)
            qual, node, cls = min(candidates, key=lambda x: x[1].lineno) if candidates else ('', None, '')
            declared, context, aliases = [], [], {}
            try:
                sides = _parts(raw, ';') if raw is not None else []
                if len(sides) > 2:
                    raise ValueError('anchor has more than one context separator')
                for part in _parts(sides[0]) if sides else ():
                    item = re.fullmatch(r'([^\W\d]\w*)(?:\s*=\s*([^\W\d]\w*))?(?:\s*:\s*(.+))?', part)
                    if item is None:
                        raise ValueError(f'invalid parameter: {part}')
                    declared.append((item[1], item[3]))
                    if item[2] and item[2] != item[1]:
                        aliases[item[2]] = item[1]
                context = _parts(sides[1]) if len(sides) == 2 else []
                if any(not item.isidentifier() for item in context):
                    raise ValueError('context parameters need names')
            except (ValueError, tokenize.TokenError) as error:
                local.append(issue('red', 'syntax', str(error), line, name))
            names = [p[0] for p in declared] + context
            source_of = {value: key for key, value in aliases.items()}       # declared name -> source parameter
            spelled = [source_of.get(item, item) for item in names]          # the source spelling of each parameter
            if len(set(names)) != len(names) or len(set(spelled)) != len(spelled):
                local.append(issue('red', 'signature', 'anchor parameters repeat', line, name))
            names, canonical = spelled, source_of
            actual, receiver, return_type = {}, '', '?'
            if node is None:
                local.append(issue('red', 'target-missing', 'anchor has no following function in source', line, name))
            else:
                args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                if cls and args and args[0].arg in ('self', 'cls'):
                    receiver = args.pop(0).arg
                try:
                    actual = {a.arg: annotation(a.annotation) for a in args}
                    return_type = annotation(node.returns) if node.returns is not None else _return_type(node, actual)
                except SyntaxError as error:
                    problems.append(issue('red', 'syntax', f'cannot read source annotation: {error.msg}', line, name))
                    continue
                if raw is not None and (len(names) != len(actual) or set(names) != set(actual)):
                    pos = node.args.posonlyargs + node.args.args
                    defaults = (pos[len(pos) - len(node.args.defaults):] +
                                [arg for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults) if default is not None])
                    added = [arg.arg for arg in defaults if arg.arg in actual and arg.arg not in names]
                    hint = (f"; source adds {', '.join(added)} (with defaults); an anchor lists inputs it holds fixed after ';'"
                            if added else '')
                    local.append(issue('red', 'signature', f'anchor parameters {_inline(names)} != source {_inline(list(actual))}{hint}', line, name))
                if node.args.vararg or node.args.kwarg:
                    local.append(issue('grey', 'variadic', 'variadic parameters require a calibrated test', line, name))
            meanings = {canonical.get(key, key): value for key, value in declared} if raw is not None else {key: None for key in actual}
            params = []
            if aliases and calibrated_by:
                local.append(issue('grey', 'parameter-map', 'a parameter mapping needs a directly observed sensor, not a calibration test', line, name))
            for parameter in sorted(dict.fromkeys([*meanings, *context]), key=lambda p: list(actual).index(p) if p in actual else len(actual)):
                source_type, meaning = actual.get(parameter, '?'), meanings.get(parameter)
                role = 'context' if parameter in context or len(sides) < 2 and _parameter_role(source_type, enum_names) == 'context' else 'input'
                if source_type == '?' and raw is not None and role == 'input':
                    local.append(issue('grey', 'type-missing', f'parameter {parameter} has no source type', line, name))
                unit = _unit(source_type) if kind == 'sensor' else ''
                if kind == 'sensor':
                    if meaning == '?':
                        local.append(issue('grey', 'unit-missing', f'parameter {parameter} needs its unit confirmed', line, name))
                    if meaning is not None and unit and unit != meaning:
                        local.append(issue('red', 'unit', f'parameter {parameter} unit {_inline(meaning)} != source {_inline(unit)}', line, name))
                elif meaning is not None and meaning != '?' and _type_id(meaning) != _type_id(source_type) and source_type != '?':
                    local.append(issue('red', 'type', f'parameter {parameter} type {_inline(meaning)} != source {_inline(source_type)}', line, name))
                params.append(Parameter(aliases.get(parameter, parameter), (meaning if meaning is not None else unit) if kind == 'sensor' else '',
                                        source_type, role, len(sides) < 2, parameter if parameter in aliases else ''))
            taken = set(actual) | {p.name for p in params} | ({receiver} if receiver else set())
            for field_name, _ in fields:
                if field_name in taken:
                    local.append(issue('red', 'syntax', f'{file}:{line} field {field_name} matches a parameter: parameters are already rule fields, '
                                       f'do not repeat them in fields. {FIELDS_HELP}', line, name))
            output_name = output_name or ''
            output_type = output_type or (return_type if kind == 'sensor' and not projection else '')
            if kind == 'sensor' and not projection:
                if output_type == '?' or return_type == '?':
                    local.append(issue('grey', 'return-missing', 'return type cannot be checked from source', line, name))
                elif _type_id(output_type) != _type_id(return_type):
                    local.append(issue('red', 'return', f'anchor return type {_inline(output_type)} != source {_inline(return_type)}', line, name))
            entry = Anchor(kind, name, file, module, qual, line, node.lineno if node else 0,
                           tuple(params), output_name, output_type, calibrated_by=calibrated_by,
                           issues=tuple(local), source_digest=source_digest, receiver=receiver,
                           source_role='test' if is_test else 'production', owner=reference,
                           projection=projection or '', fields=fields,
                           returns=ast.unparse(node.returns) if node is not None and node.returns is not None else '')
        entries.append(asdict(entry))
    return {'anchors': entries, 'anchor_issues': [asdict(p) for p in problems]} if entries or problems else {}


_DATA_OWNER = re.compile(r'(?P<name>' + _NAME + r')(?:\s+writers=(?P<writers>\S+))?(?:\s+with=(?P<with>\S+))?'
                         r'(?:\s+on=(?P<on>\S+))?(?:\s+alone=(?P<alone>(?:[^\s(),]+\([^()]*\),?)+))?\s*')


def _data_owner(spelling, body, file, module, line, is_test):
    """A `writers` or `together` comment, as `_agreement` translated it (`Table.column writers=f,path:g` or
    `Table.column with=Model.field[=value],... on=update alone=path:f(reason),...`), as an owner anchor (a dict) whose
    positions are `module:function` (another file's as `path:function` until `_indexed_agreement`), or a syntax Issue."""
    listed = _DATA_OWNER.fullmatch(body.strip())
    writers = tuple(dict.fromkeys(part for part in (listed['writers'] or '').split(',') if part)) if listed else ()
    pairs = tuple(dict.fromkeys(part for part in (listed['with'] or '').split(',') if part)) if listed else ()
    alone = tuple(re.findall(r'[^\s(),]+\([^()]*\)', listed['alone'] or '')) if listed else ()
    on = (listed['on'] or '') if listed else ''
    # an on= the line spells (also one after except=, which the form does not read) gets the on= form
    if on not in ('', 'update', 'create') or not listed and re.search(r'(?:^|\s)on=', body):
        return Issue('red', 'syntax', 'on= is update or create and follows the partners: together Model.field Other.field '
                     'on=update (except=path:function(reason) after it)', file, line)
    # a list of commas alone (`writers A.b ,`, `together A.b , on=update`) names no writer and no partner
    if not listed or '.' not in listed['name'].strip('.') or not (writers or pairs) \
            or any('.' not in pair.partition('=')[0].strip('.') for pair in pairs):
        return Issue('red', 'syntax', 'together needs Table.column (or Model.field) and its partners Model.field[=value],..., '
                     'then on= and except=path:function(reason)' if spelling == 'together' else
                     'writers needs Table.column (or Model.field) and its functions: writers Table.column f,path:g', file, line)
    try:
        writers = tuple(_position(value, file, module) for value in writers)
        exceptions = []
        for value in alone:
            target, _, reason = value.partition('(')
            if ':' not in target:
                raise ValueError('except needs a repository-relative path:function(reason)')
            exceptions.append(_position(target, file, module) + '(' + reason)
        alone = tuple(exceptions)
    except ValueError as error:
        return Issue('red', 'syntax', str(error), file, line)
    return asdict(Anchor('owner', listed['name'], file, module, '', line, line, writers=writers, pairs=pairs, alone=alone,
                         on=on, source_role='test' if is_test else 'production'))


def foreign_owners(text, module, file, *, is_test=False, functions=()):
    """`// flowguard: writers Table.column fn,...` and `// flowguard: together Table.column Model.field,... on=...
    except=...` in a JS/TS source: foreign code does not run here, so these check static writes. `// flowguard: same
    NAME` (and `same NAME ref`) names the function declared on the next lines (`functions` are the reader's node rows);
    the vitest adapter observes it, and same-name functions are copies. A 4.2 spelling (`sensor`, `owner`) is red at
    its line with its 4.3 rewrite (`_removed`)."""
    entries, problems = [], []
    lines = _lines(text)            # numbered as the reader numbers its functions' lines
    declared = [(file, module, row['qual'], _declared_name(file, row['qual'], row['raw']))
                for row in functions if row.get('kind') in ('function', 'method')]
    # this file's own functions: the reader of one file knows no other (`collect` reads a removed spelling again)
    locate = _locator(lambda short: [item for item in declared if item[2].rpartition('.')[2] == short], {file: module})

    def following(number):
        """Each named function whose body or overload starts on one of the next three lines, with that line."""
        found = []
        for row in functions:
            if row.get('kind') not in ('function', 'method') or row['qual'].rpartition('.')[2].startswith('<anonymous'):
                continue
            declarations = [item['line'] for item in row['raw'].get('overload_of', ())] + [row['line']]
            if (first := next((line for line in declarations if number < line <= number + 3), None)) is not None:
                found.append((first, row))
        return found
    for number, line in enumerate(lines, 1):
        found = _FOREIGN_HEAD.search(line)
        if not found:
            continue
        spelling, body = found.groups()
        if spelling in ('sensor', 'same') and not re.match(r'\s*//', line):
            continue
        if spelling in ('sensor', 'owner'):
            problems.append(asdict(_removed(spelling, body, file, module, number, locate, followed=bool(following(number)))))
            continue
        try:
            kind, body, reference = _agreement(spelling, body, foreign=True)
        except ValueError as error:
            problems.append(asdict(Issue('red', 'syntax', str(error), file, number)))
            continue
        if kind == 'sensor':
            name = body.strip()
            following_rows = following(number)
            if not re.fullmatch(_NAME, name):
                unread = f', cannot read {name!r}' if name else ''
                problems.append(asdict(Issue('red', 'syntax', f'{file}:{number}: same needs one NAME{unread}: // flowguard: same NAME',
                                             file, number)))
            elif not following_rows:
                problems.append(asdict(Issue('red', 'syntax', f'{file}:{number}: same {name} needs a function declared on the next line',
                                             file, number, name)))
            else:
                _, target = min(following_rows, key=lambda entry: entry[0])
                params = tuple(Parameter(value, '', '', 'input', True) for value in target.get('raw', {}).get('parameters', ()))
                entries.append(asdict(Anchor('sensor', name, file, module, target['qual'], number, target['line'], params,
                                             source_role='test' if is_test else 'production', owner=reference,
                                             returns=target.get('raw', {}).get('returns', ''))))
            continue
        owner = _data_owner(spelling, body, file, module, number, is_test)
        (entries if isinstance(owner, dict) else problems).append(owner if isinstance(owner, dict) else asdict(owner))
    return {'anchors': entries, 'anchor_issues': problems} if entries or problems else {}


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


def _projection_path(text):
    """The fixed read steps of `result[0]`, `result['ok']` or `result.ok.value`; None for anything else."""
    try:
        node = ast.parse(text, mode='eval').body
    except SyntaxError:
        return None
    steps = []
    while isinstance(node, (ast.Subscript, ast.Attribute)):
        if isinstance(node, ast.Attribute):
            steps.append(('attr', node.attr))
        elif isinstance(node.slice, ast.Constant) and type(node.slice.value) in (int, str):
            steps.append(('item', node.slice.value))
        else:
            return None
        node = node.value
    return tuple(reversed(steps)) if isinstance(node, ast.Name) and node.id == 'result' and steps else None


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


def collect(graph):
    """Read the single stored source index, including anchored project tests."""
    entries, problems, field_types = [], [], []
    files = list(graph.con.execute('SELECT path, sha, module FROM file'))
    shas = {file: sha for file, sha, module in files}
    modules = {file: module for file, sha, module in files}
    positions = _agreement_positions(graph, modules)
    locate = _graph_locator(graph, modules)
    # Only the kinds the index reads; assignments only when a declared set needs the value gate.
    for file, error, data in graph._kinds('anchors', 'anchor_issues', 'field_types'):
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
    index = _index(entries, problems)
    index.root_origins = tuple((item['path'], item['how']) for item in graph.roots())
    return index


_ENUM_BASES = {'Enum', 'StrEnum', 'IntEnum', 'Flag', 'IntFlag'}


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
        key = row.get('field', row['key'])
        if key in table:
            table[key].setdefault('also', []).append(declared)
        else:
            table[key] = declared
    return table


def outside_sets(table, writes):
    """(write, declared set, value) for every readable value written to a declared field that its set (or
    one of its sets) does not hold. A write whose value cannot be read (a parameter, a call) is not judged;
    a set with `fold` compares text without case (the database's collation does); a set does not judge the
    writes of a package (the write's `package`) in its `excluded_packages`, and a set with a `scope` judges
    only the writes whose `scope` (the schema or declaring file the write is resolved to) is in it."""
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
                if declared.get('fold') and isinstance(value, str):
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
    if not anchor.source_digest or content_digest(path) != anchor.source_digest:
        raise ValueError(f'{anchor.target}: anchor source changed; rebuild the map')
    text = read_source(path)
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
    """One entry: verified session preserves real mutant/probe function objects."""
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
        digest = content_digest(source_file)
        key = ('source', str(root), anchor, digest)
        if preparation is None:
            path, tree, function = _session_fact(key, lambda: _source(root, anchor))
        else:
            # Only share static, content-checked preparation across standalone native observations. Imports,
            # loaded module state and every actual function call are evaluated separately for each input.
            key += (source_file.resolve(),)
            if key not in preparation.sources:
                preparation.sources[key] = _source(root, anchor)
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
_TYPE_IMPORTS = {'typing': {'Literal', 'Optional', 'Annotated'}, 'decimal': {'Decimal'},
                 'datetime': {'date', 'datetime', 'timedelta'}}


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
