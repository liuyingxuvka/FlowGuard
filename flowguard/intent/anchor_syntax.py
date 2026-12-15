"""Source syntax and fact records used by the Python and ECMAScript readers.

These helpers use already parsed source and declarations. The anchor index and
runtime observation keep consuming the same records through :mod:`.anchors`.
"""
from __future__ import annotations

import ast
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import io
import keyword
import re
import tokenize

from ..map.common import literal_value, normalize_newlines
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


_NAME = r'[^\W\d][\w.-]*'
# `sensor` and `owner` are the 4.2 spellings 5.0 removed: read only to be red at their line (`_removed`)
_HEAD = re.compile(r'#\s*flowguard:\s*(sensor|states|event|owner|same|together|writers|rule)\b\s*(.*)')
_FOREIGN_HEAD = re.compile(r'//\s*flowguard:\s*(sensor|owner|same|together|writers)\b\s*(.*)$')
_QUAL = r'(?:[^\W\d]|\$)[\w$]*(?:\.(?:[^\W\d]|\$)[\w$]*)*'
_PROJECTION = r'result(?:\[[^\]]*\]|\.[^\W\d]\w*)+'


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


_C_COMMENT_TOKENS = re.compile(
    rb'(?P<line>//)|(?P<block>/\*)|(?P<raw_c>\b(?:u8|u|U|L)?R"(?P<tag>[^()\\\s]{0,16})\()'
    rb"|(?P<number>(?<![\w.])(?:[0-9]|\.[0-9])(?:[\w.]|'[\w]|(?<=[eEpP])[+-])*)|(?P<quote>['\"])"
)
_CS_COMMENT_TOKENS = re.compile(
    rb'(?P<line>//)|(?P<block>/\*)|(?P<raw_cs>\$*(?P<delimiter>"{3,}))|'
    rb'''(?P<quote>\$@"|@\$"|@"|\$"|['"])|(?P<brace>[{}])'''
)
_COMMENT_DIRECTIVE = re.compile(
    rb'(?m)^[ \t]*(?:[*/]+[ \t]*)?(?P<directive>flowguard:)'
    rb'(?:[ \t]*(?:same|rule|sensor|owner)[ \t]+(?P<name>[\w.-]+))?'
)


def _retired_comment_spans(source, *, csharp, removed):
    """Find comments on unsupported source without loading its old grammar."""
    from bisect import bisect_left, bisect_right

    tokens = _CS_COMMENT_TOKENS if csharp else _C_COMMENT_TOKENS

    def quoted(position, spelling):
        mark = spelling[-1:]
        verbatim, interpolated = b'@' in spelling, b'$' in spelling
        while position < len(source):
            character = source[position:position + 1]
            if character == mark:
                if not verbatim or source[position + 1:position + 2] != mark:
                    return position + 1
                position += 2
            elif not verbatim and character == b'\\':
                position += 2
            elif not verbatim and character == b'\n':
                return position
            elif interpolated and character == b'{':
                if source[position + 1:position + 2] == b'{':
                    position += 2
                else:
                    position = yield from scan(position + 1, braces=1)
            else:
                position += 1
        return position

    def scan(position, braces=0):
        while token := tokens.search(source, position):
            kind = token.lastgroup
            position = token.end()
            if kind in ('line', 'block'):
                end = b'\n' if kind == 'line' else b'*/'
                stop = source.find(end, position)
                yield position, stop if stop >= 0 else len(source)
                position = stop + len(end) if stop >= 0 else len(source)
            elif kind == 'raw_c':
                end = b')' + token['tag'] + b'"'
                stop = source.find(end, position)
                # C++ preserves physical bytes inside a raw string. A line splice cannot close it.
                while stop >= 0 and bisect_left(removed, stop + len(end)) != bisect_right(removed, stop):
                    stop = source.find(end, stop + 1)
                position = stop + len(end) if stop >= 0 else len(source)
            elif kind == 'raw_cs':
                end = token['delimiter']
                stop = source.find(end, position)
                opening = b'{' * token[0].count(b'$')
                while opening and (expression := source.find(opening, position)) >= 0 and (stop < 0 or expression < stop):
                    position = yield from scan(expression + len(opening), braces=1)
                    stop = source.find(end, position)
                if stop >= 0:
                    position = stop + len(end)
                elif len(end) < 6 or len(end) % 2:
                    position = len(source)
            elif kind == 'quote':
                position = yield from quoted(position, token[0])
            elif kind == 'brace' and braces:
                braces += 1 if token[0] == b'{' else -1
                if not braces:
                    return position
        return len(source)

    yield from scan(0)


def retired_comment_issues(file, data):
    """The old language's actual directives, with locations in the original file."""
    from bisect import bisect_right
    from pathlib import Path
    from ..structure.readers.registry import RETIRED_SOURCE_REASON, RETIRED_SOURCE_STEP

    csharp = Path(file).suffix.lower() == '.cs'
    original = normalize_newlines(data)
    splice = b'\\\n'
    removed = [match.start() - len(splice) * index
               for index, match in enumerate(re.finditer(re.escape(splice), original))] if not csharp else []
    source = original.replace(splice, b'') if removed else original
    if b'flowguard:' not in source:
        return
    lines = [match.end() for match in re.finditer(b'\n', original)]
    for begin, end in _retired_comment_spans(source, csharp=csharp, removed=removed):
        for marker in _COMMENT_DIRECTIVE.finditer(source[begin:end]):
            offset = begin + marker.start('directive')
            physical = offset + len(splice) * bisect_right(removed, offset)
            line = bisect_right(lines, physical) + 1
            name = (marker['name'] or b'').decode('ascii')
            yield Issue('red', 'retired-source', f'{RETIRED_SOURCE_REASON} -> {RETIRED_SOURCE_STEP}',
                        file, line, name)


def _position(text, file, module):
    """Scope new bare names locally; repository paths are resolved by the source index."""
    from ..structure.readers.registry import (RETIRED_SOURCE_REASON, RETIRED_SOURCE_STEP, language_for, module_name,
                                              retired_source)
    path, colon, qual = text.rpartition(':')
    if not colon:
        if not re.fullmatch(_QUAL, text):
            raise ValueError('a writer needs a function name or repository-relative path:function')
        return module + ':' + text
    if not re.fullmatch(_QUAL, qual) or not path or path.startswith('/') or '\\' in path \
            or any(part in ('', '.', '..') for part in path.split('/')) or ':' in path:
        raise ValueError('a code position needs a repository-relative path:function')
    if retired_source(path):
        raise ValueError(f'{text}: {RETIRED_SOURCE_REASON} -> {RETIRED_SOURCE_STEP}')
    language = language_for(path)
    if language is None:
        raise ValueError('a code position needs a source file path:function')
    target = module if path == file else path if language == 'python' else module_name(path)
    return target + ':' + qual


def _declared_name(file, qual, data):
    """The name a 4.3 position spells a map function by (as `_Positions` reads it): its qual, a JS/TS function's as
    its reader declared it (`data`, the node's raw facts), a member of an object or class with its holder as a member
    access spells it (`service.save`, also the arrow function of `getAll: (params) => ...` as `demandApi.getAll`)."""
    from ..structure.readers.registry import ECMA, language_for
    if language_for(file) not in ECMA:
        return qual
    return (data['holder'] + '.' + data['member']) if data.get('holder') else data['declared_qual']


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


def rule_pointer(identifier, line, *, name='', test='', reason=''):
    """One local link, separate from executable anchors and their comparison inputs."""
    from .sources import CATALOG_ID
    identifier = identifier.strip()
    if not re.fullmatch(CATALOG_ID, identifier):
        reason = 'expected a single rule id'
    if not name and not test and not reason:
        reason = 'put the comment on its own line directly above one named function or test'
    return dict(id=identifier, line=line, name=name, test=test, problem=reason)


def check_pointer_names(data, file):
    """The extractor must map exactly one declaration, including the holder of a JS method."""
    named = {}
    for row in data['nodes']:
        if row['kind'] in ('function', 'method', 'test'):
            spelling = _declared_name(file, row['qual'], row.get('raw', {}))
            named.setdefault(spelling, []).append(row)
    for link in data['rule_pointers']:
        if link['problem'] or link['test']:
            continue
        rows = named.get(link['name'], ())
        declaration = link.pop('declaration', None)
        if len(rows) != 1 or declaration is not None and rows[0]['line'] != declaration:
            link['problem'] = 'the map needs exactly one declaration of ' + link['name']
        else:
            link['method'] = bool(rows[0].get('cls'))


def source_facts(tree, text, module, file, *, source_digest='', is_test=False):
    """Canonical comment parse, called with the extractor's already parsed AST."""
    definitions, entries, problems = _definitions(tree), [], []
    pointers = []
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
        if spelling == 'rule':
            targets = following(line, column) if not token.line[:column].strip() else []
            name = targets[0][0] if len(targets) == 1 else ''
            link = rule_pointer(body, line, name=name)
            if name:
                from .sources import _python_declarations
                if '.' not in name and _python_declarations(tree, name):
                    link['problem'] = 'name is also assigned in this module'
                node = targets[0][1]
                link['declaration'] = min([node.lineno] + [d.lineno for d in node.decorator_list])
            pointers.append(link)
            continue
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
    facts = {'anchors': entries, 'anchor_issues': [asdict(p) for p in problems]} if entries or problems or pointers else {}
    if pointers:
        facts['rule_pointers'] = pointers
    return facts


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


_ENUM_BASES = {'Enum', 'StrEnum', 'IntEnum', 'Flag', 'IntFlag'}


_TYPE_IMPORTS = {'typing': {'Literal', 'Optional', 'Annotated'}, 'decimal': {'Decimal'},
                 'datetime': {'date', 'datetime', 'timedelta'}}
