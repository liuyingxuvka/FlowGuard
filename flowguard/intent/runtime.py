"""Actual-call observation and one source-only sealed execution boundary."""
from __future__ import annotations

import ast
import builtins
import copy
import dis
import enum
import inspect
import importlib.util
import itertools
import json
import math
import os
from pathlib import Path, PosixPath, PurePath, PurePosixPath, PureWindowsPath, WindowsPath
import re
import sys
import threading
import time
import textwrap
import types
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from . import cells, sites
from flowguard.map.common import MapError, read_source, sha256_bytes

is_transport, transport = sites.is_transport, sites.transport
_PRIVATE = ContextVar('flowguard_runtime_private', default=False)
_OBSERVING = ContextVar('flowguard_runtime_observing', default=frozenset())
_HISTORICAL = ContextVar('flowguard_runtime_historical', default=None)
_MISSING = object()
_PERF = time.perf_counter
_FINITE = math.isfinite
_SAFE = {bool, int, float, str, tuple, list, dict, set, frozenset, len, abs, min,
         max, sum, all, any, sorted, round, isinstance, range, enumerate,
         zip, Decimal, date, datetime, timedelta}


def _private_call(function, *args):
    token = _PRIVATE.set(True)
    try:
        return function(*args)
    finally:
        _PRIVATE.reset(token)

def outcome_equal(left, right):
    if isinstance(left, cells.Raised) or isinstance(right, cells.Raised):
        return (isinstance(left, cells.Raised) and isinstance(right, cells.Raised)
                and type(left.error) is type(right.error)
                and str(left.error) == str(right.error))
    return cells.same(left, right)

def _value(fn, bound):
    """One bounded call, for an explicit current object or a compiled closed def."""
    global _CALLING
    scope = types.SimpleNamespace(reason='')
    _install()
    with _bounded(scope):
        previous, _LOCAL.guard = _LOCAL.guard, scope
        _CALLING += 1
        try:
            try:
                value = fn(*bound.args, **bound.kwargs)
            except Exception as error:
                value = cells.Raised(error)
        finally:
            _CALLING -= 1
            _LOCAL.guard = previous
    if scope.reason:
        raise Refused(scope.reason)
    return value

def _raw_value(value):
    """A boundary summary; source-declared readings belong to Capture's callback."""
    if type(value) in (type(None), bool, int, float, str, bytes, Decimal, date, datetime, timedelta):
        return value
    return '<' + type.__getattribute__(type(value), '__name__') + '>'

def _binding(signature, arguments):
    return inspect.BoundArguments(signature, dict(arguments))

def _simple(value):
    kinds = (type(None), bool, int, float, str, Decimal, date, datetime, timedelta)
    if type(value) in kinds:
        return True
    operations = ('__eq__', '__lt__', '__le__', '__gt__', '__ge__', '__bool__', '__int__', '__float__')
    return (type(type(value)) is enum.EnumType and type(inspect.getattr_static(value, '_value_', object())) in kinds
            and all(type(inspect.getattr_static(type(value), name, None)) in
                    (type(None), types.WrapperDescriptorType, types.MethodDescriptorType, types.BuiltinFunctionType)
                    for name in operations))

# The closed environment has values, never a project module or its live globals.
# The statements and expressions a sealed function may not hold, by their syntax class, and the words a reason names
# each by (gate-7: a reason named the class, `unsupported With`), a few words and no clause every reason would repeat
# (GB-3: `, which the sealed comparison does not run` filled the not compared line).
UNRUN_PARTS = {ast.Import: 'holds an import', ast.ImportFrom: 'holds an import', ast.ClassDef: 'holds a class definition',
               ast.Global: 'holds a global statement', ast.Nonlocal: 'holds a nonlocal statement', ast.Yield: 'holds a yield',
               ast.YieldFrom: 'holds a yield', ast.Await: 'holds an await', ast.Try: 'holds a try statement',
               ast.With: 'holds a with statement', ast.AsyncWith: 'holds a with statement'}


class Refused(BaseException):
    pass


class _Globals(dict):
    def __missing__(self, name):
        raise Refused('uses ' + name)


class _Local(threading.local):
    guard = None


_LOCAL, _CALLING, _HOOKED = _Local(), 0, False


def _install():
    global _HOOKED
    if not _HOOKED:
        sys.addaudithook(_audit)
        _HOOKED = True


def _audit(event, args):
    if not _CALLING:
        return      # every audited event of the process comes here: a function's __code__ read, open, import
    scope = _LOCAL.guard
    if scope is not None and (event == 'open' or event.startswith(
            ('os.', 'socket.', 'subprocess.', 'sqlite3.', 'urllib.', '_thread.')) or event == 'import'):
        scope.reason = 'uses ' + event
        raise Refused(scope.reason)


@contextmanager
def _bounded(scope):
    from . import owners
    try:
        with owners.watchdog(owners.TIMEOUT):
            yield
    except owners._Timeout:
        scope.reason = f'exceeded {owners.TIMEOUT:g} seconds without completion'


@contextmanager
def unguarded():
    previous, _LOCAL.guard = _LOCAL.guard, None
    try:
        yield
    finally:
        _LOCAL.guard = previous


def _json(value, *, context=''):
    """JSON text of an inert snapshot, with reserved keys escaped before adding type tags."""
    return json.dumps(_checked(value, frozenset(), context=context), allow_nan=False, ensure_ascii=True, separators=(',', ':'))


def _type_name(value):
    """Read the real type name without invoking an application metaclass."""
    return str.__str__(type.__dict__['__qualname__'].__get__(type(value)))


def _checked(value, trail, *, context=''):
    kind = type(value)
    if kind is type(None) or kind is bool or kind is int or kind is float or kind is str:
        if kind is float and not _FINITE(value):
            raise Refused(_located('non-finite JSON number', context))
        return value
    if kind is PurePosixPath or kind is PosixPath:
        return {'__path__': ['posix', PurePath.as_posix(value)]}
    if kind is PureWindowsPath or kind is WindowsPath:
        return {'__path__': ['windows', PurePath.as_posix(value)]}
    if kind is list or kind is dict or kind is tuple:
        if id(value) in trail:
            raise Refused(_located('cyclic JSON value', context))
        trail = trail | {id(value)}
        if kind is dict:
            if any(type(key) is not str for key in value):
                raise Refused(_located('JSON object keys must be strings', context))
            return {('_' + key if key.startswith('__') else key): _checked(
                item, trail, context=f'argument {key}' if context == 'arguments' else context)
                    for key, item in value.items()}
        items = [_checked(item, trail, context=context) for item in value]
        return {'__tuple__': items} if kind is tuple else items
    bases = type.__dict__['__mro__'].__get__(kind)
    if any(base is PurePath for base in bases):
        message = f'a Path subclass ({_type_name(value)}) is not JSON data'
        raise Refused(_located(message, context))
    if context == 'result' and any('__dataclass_fields__' in type.__dict__['__dict__'].__get__(base) for base in bases):
        raise Refused(f'its result is a dataclass ({_type_name(value)}), not JSON data')
    if context and any(base is str for base in bases):
        kind_name = _type_name(value)
        if context == 'result':
            raise Refused(f'returns {kind_name} (a str subclass); only exact JSON types are compared')
        raise Refused(f'{context} is a str subclass ({kind_name}); only exact JSON types are compared')
    raise Refused(f'{context}: {_type_name(value)} is not JSON data' if context else 'not JSON data')


def _located(message, context):
    return f'{context}: {message}' if context else message


def _decoded(value):
    """Restore only FlowGuard's tags to native inert values. Real dictionary keys are unescaped once."""
    if type(value) is list:
        return [_decoded(item) for item in value]
    if type(value) is not dict:
        return value
    if value.keys() == {'__tuple__'}:
        return tuple(_decoded(item) for item in value['__tuple__'])
    if value.keys() == {'__path__'}:
        flavour, spelling = value['__path__']
        return (PureWindowsPath if flavour == 'windows' else PurePosixPath)(spelling)
    return {(key[1:] if key.startswith('___') else key): _decoded(item) for key, item in value.items()}


def _encoded_equal(left, right):
    """Exact equality for typed snapshots, with pathlib's equality for paths of the same flavour."""
    kind = type(left)
    if kind is not type(right):
        return False
    if kind is dict:
        if left.keys() != right.keys():
            return False
        if left.keys() == {'__path__'}:
            return _decoded(left) == _decoded(right)
        return all(_encoded_equal(item, right[key]) for key, item in left.items())
    if kind is list:
        return len(left) == len(right) and all(_encoded_equal(a, b) for a, b in zip(left, right))
    if kind is float and left == right == 0:
        return math.copysign(1, left) == math.copysign(1, right)
    return left == right


def _clock(*args, **kwargs):
    raise Refused('uses current time')


class _Date(date):
    today = classmethod(_clock)


class _DateTime(datetime):
    now = utcnow = today = classmethod(_clock)


_BUILTINS = {name: getattr(builtins, name) for name in (
    'abs all any bool dict divmod enumerate filter float frozenset int isinstance len list map max min '
    'range repr reversed round set sorted str sum tuple zip').split()}
_BUILTINS.update((name, value) for name, value in vars(builtins).items()
                 if isinstance(value, type) and issubclass(value, Exception))
_MATH = {name: value for name, value in vars(math).items() if not name.startswith('_') and (
    type(value) in (int, float) or type(value) is types.BuiltinFunctionType
    and value.__module__ == 'math' and value.__name__ == name)}
_METHODS = frozenset(('real imag numerator denominator year month day hour minute second microsecond days seconds '
    'date weekday isoweekday isocalendar isoformat fromisoformat total_seconds '
    'lower upper strip lstrip rstrip split rsplit splitlines join replace startswith endswith find rfind '
    'count index isalpha isdigit isdecimal isalnum isspace capitalize title casefold zfill '
    'keys values items get copy bit_length as_integer_ratio quantize normalize is_finite '
    'as_posix name suffix stem parts parent').split())


_REUSABLE_BUILTINS = (abs, all, any, bool, dict, float, int, len, list, max, min, range, round, sum, tuple)
_REUSABLE_SYNTAX = (
    ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Expr, ast.Assign, ast.AnnAssign, ast.Pass, ast.If, ast.IfExp,
    ast.Compare, ast.cmpop, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Pow,
    ast.UnaryOp, ast.unaryop, ast.BoolOp, ast.boolop, ast.Name, ast.Load, ast.Store, ast.Constant, ast.Call, ast.keyword,
    ast.Tuple, ast.List, ast.Dict, ast.Subscript, ast.Slice,
)


def _reusable_literal(value):
    return type(value) in (type(None), bool, int, float, str, bytes) or (
        type(value) is tuple and all(_reusable_literal(item) for item in value))


class SealedProof:
    """The sources and path decisions of one group of completed, context-independent sealed replays."""

    def __init__(self):
        self.files = {}
        self.paths = {}
        self.functions = set()
        self.complete = True

    @staticmethod
    def digest(text):
        return None if text is None else sha256_bytes(text.encode('utf-8'))

    def definition(self, node, env, local, functions):
        for part in ast.walk(node):
            if not isinstance(part, _REUSABLE_SYNTAX) or isinstance(part, (ast.Is, ast.IsNot)):
                self.complete = False
                return
            if isinstance(part, ast.Constant) and not _reusable_literal(part.value):
                self.complete = False
                return
            if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load) and part.id not in local and part.id not in functions:
                value = env.get(part.id, _MISSING)
                if not (_reusable_literal(value) or any(value is fn for fn in _REUSABLE_BUILTINS)
                        or type(value) is types.FunctionType and value in self.functions):
                    self.complete = False
                    return

    def inputs(self):
        return {'files': [[old, file, digest] for (old, file), digest in self.files.items()],
                'paths': [[file, owned] for file, owned in self.paths.items()]}


_MAIN = ast.dump(ast.parse('__name__ == "__main__"', mode='eval').body)


def _immutable(value):
    """A value no code can change in place: what a project module may give another module's sealed def."""
    return type(value) in (type(None), bool, int, float, complex, str, bytes) or (
        type(value) in (tuple, frozenset) and all(_immutable(item) for item in value))


def _loads(tree):
    """Where running this module's top level could change a value its source assigns, as 'LINE what', or ''.
    A function body does not run when the module loads; its decorators, defaults and annotations do, and
    so does every other statement: a call, a decorator, a `with` block, a class made from a base, keyword
    or decorator, or an attribute or item write could rebind a module's names or change them in place."""
    todo = list(reversed(tree.body))
    while todo:
        node = todo.pop()
        if isinstance(node, ast.If) and ast.dump(node.test) == _MAIN:
            todo.extend(reversed(node.orelse))      # the `__main__` block never runs on import
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            if getattr(node, 'decorator_list', None):
                return f'{node.decorator_list[0].lineno} runs a decorator'
            arguments = node.args
            todo.extend([*arguments.defaults, *(value for value in arguments.kw_defaults if value is not None),
                         *(argument.annotation for argument in [*arguments.posonlyargs, *arguments.args,
                           *arguments.kwonlyargs, *([arguments.vararg] if arguments.vararg else []),
                           *([arguments.kwarg] if arguments.kwarg else [])] if argument.annotation is not None),
                         *([node.returns] if getattr(node, 'returns', None) is not None else [])])
            continue
        if isinstance(node, ast.ClassDef) and (node.bases or node.keywords or node.decorator_list):
            return f'{node.lineno} defines a class from a base, keyword or decorator'
        if isinstance(node, ast.Call):
            return f'{node.lineno} calls a function'
        if isinstance(node, (ast.With, ast.AsyncWith)):
            return f'{node.lineno} enters a with block'
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            return f'{node.lineno} writes an attribute or item'
        todo.extend(reversed(list(ast.iter_child_nodes(node))))
    return ''


def _loaded_imports(tree):
    """The import statements that run when the module loads: none inside a function body or `__main__` block."""
    todo = list(tree.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, ast.If) and ast.dump(node.test) == _MAIN:
            todo.extend(node.orelse)
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            todo.extend(child for child in ast.iter_child_nodes(node) if isinstance(child, ast.stmt) or
                        isinstance(child, (ast.excepthandler, ast.match_case)))


@dataclass(frozen=True)
class _Module:
    """One project source for sealed constants and module-level helpers (`Runtime.imports`)."""
    runtime: object
    file: str
    name: str
    old: bool

    def literals(self, binding):
        try:
            return self.runtime._literals(self.file, self.old)
        except Refused as error:        # the module does not parse: only this binding is refused
            raise Refused('uses ' + binding + ': ' + str(error)) from None

    def _loading(self, binding):
        try:
            return self.runtime._loading(self.file, self.name, self.old)
        except Refused as error:        # a module it loads does not parse
            raise Refused('uses ' + binding + ': ' + str(error)) from None

    def value(self, member):
        reason = self._loading(member)
        if reason:
            raise Refused('uses ' + member + ': ' + reason)
        return self.literals(member)[member]

    def function(self, member, chain, compiled):
        """Compile an eligible helper in its own fresh globals without executing its module's top level."""
        if member.startswith('__'):
            return _MISSING
        if self.runtime._text(self.file, self.old) is None:
            raise Refused(f'uses {member}: {self.file} has no baseline version')
        tree = self.runtime._tree(self.file, self.old)
        if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == member for node in tree.body):
            return _MISSING
        key = self.file, member, self.old
        if key in chain:
            raise Refused(f'uses {member} ({self.file}): a cycle of imported functions')
        if key not in compiled:
            try:
                text = self.runtime._text(self.file, self.old)
                imports = self.runtime.imports(self.file, self.name, self.old)
                compiled[key] = _closed(text, member, imports, chain=chain, compiled=compiled,
                                        prepared=lambda: self.runtime._prepared_scope(self.file, self.name, text, self.old))
            except Refused as error:
                raise Refused(f'uses {member} ({self.file}): {error}') from None
        return compiled[key]

    def namespace(self, binding, *, fixed=False):
        """A source namespace: it only supplies fixed constants and helpers compiled on first reference."""
        if fixed or self.runtime._text(self.file, self.old) is None:
            return _ModuleNamespace(self, fixed)
        reason, literals = self._loading(binding), self.literals(binding)
        return (_ModuleNamespace(self, fixed, _withheld=(reason, frozenset(literals))) if reason
                else _ModuleNamespace(self, fixed, **literals))


class _ModuleNamespace(types.SimpleNamespace):
    __slots__ = ('_source', '_fixed')

    def __init__(self, source, fixed, **values):
        super().__init__(**values)
        self._source = source
        self._fixed = fixed


class _Import:
    """An import binding of the sealed file, read only when a sealed function reads its name: `import X.Y`
    (`member` None; `bound` when it binds X rather than an `as` name) or `from X import member`. `imports`
    finds a project module's source (`Runtime.imports`); nothing is imported or executed. A `fixed` binding is one
    the file's own top level reads or may change while it loads (`_scope`): only an immutable literal of it is read."""
    __slots__ = ('imports', 'module', 'level', 'member', 'bound', 'fixed', 'rebound')

    def __init__(self, imports, module, level, member=None, bound=False):
        self.imports, self.module, self.level, self.member, self.bound = imports, module, level, member, bound
        self.fixed = False
        self.rebound = False

    def value(self, chain=None, compiled=None):
        """Read a literal for folding, or a requested namespace or source-only helper during compilation."""
        found = self._found(None if self.rebound else chain, compiled)
        return _MISSING if self.fixed and chain is None and found is not _MISSING and not _immutable(found) else found

    def _found(self, chain, compiled):
        def find(name, level):
            found = self.imports(name, level)
            missing = getattr(self.imports, 'missing', None)
            return missing(name, level) if found is None and chain is not None and missing is not None else found

        if self.member is None:
            found = find(self.module, 0)
            if found is None:
                return _MISSING
            space, parts = found.namespace(self.module, fixed=self.fixed), self.module.split('.')
            if self.rebound:
                space._source = None
            for depth in range(len(parts) - 1, 0, -1) if self.bound else ():
                parent = find('.'.join(parts[:depth]), 0)
                outer = parent.namespace(self.module, fixed=self.fixed) if parent is not None else types.SimpleNamespace()
                if self.rebound and parent is not None:
                    outer._source = None
                setattr(outer, parts[depth], space)
                space = outer
            return space
        owner = self.imports(self.module, self.level)
        if owner is not None:
            if self.member in owner.literals(self.member):
                return owner.value(self.member)
            if chain is not None and (function := owner.function(self.member, chain, compiled)) is not _MISSING:
                return function
        child = find(self.module + '.' + self.member if self.module else self.member, self.level)
        if child is not None:
            space = child.namespace(self.member, fixed=self.fixed)      # `from package import module`
            if self.rebound:
                space._source = None
            return space
        missing_owner = find(self.module, self.level) if owner is None else None
        if missing_owner is not None:
            raise Refused(f'uses {self.member}: {missing_owner.file} has no baseline version')
        return _MISSING


_FOLDED = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/', ast.FloorDiv: '//', ast.Mod: '%', ast.Pow: '**',
           ast.UAdd: '+', ast.USub: '-'}


def _immutable_form(node):
    return isinstance(node, ast.Tuple) or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ('tuple', 'frozenset') and len(node.args) <= 1 and not node.keywords)


def _foldable(node, env):
    """Whether a right side is built only from literals, signs, + - * / // % ** and names, so that no value it reads
    can be changed through the new binding: an operation gives a new value, and a bare name is folded only when it
    names a number, a text or another fold (an alias of a list or a module could change it in place)."""
    if isinstance(node, ast.Name):
        found = env.get(node.id, _MISSING)
        return type(found) is _Fold or _immutable(found)
    if _immutable_form(node):
        if isinstance(node, ast.Tuple):
            return all(_foldable(item, env) for item in node.elts)
        constructor = env.get(node.func.id)
        if constructor is not tuple and constructor is not frozenset:
            return False
        return not node.args or _foldable(node.args[0], env) or (isinstance(node.args[0], (ast.List, ast.Set))
                and all(_foldable(item, env) for item in node.args[0].elts))
    return all(isinstance(part, (ast.Name, ast.Load, ast.Constant, ast.UnaryOp, ast.BinOp, *_FOLDED)) for part in ast.walk(node))


class _Fold:
    """A top-level constant whose right side is `_foldable` (design 4.5): folded by walking it, nothing runs, when a
    sealed function reads it. `bindings` are the values its names had at its line (a literal, an `_Import`, an
    earlier `_Fold`, or _MISSING); a name the module may rebind later (`global` in a function, `blocked` when the
    whole top level is read) is no constant. `order` is its place in the source (line, column): it reads only earlier
    folds."""
    __slots__ = ('name', 'node', 'bindings', 'blocked', 'order', 'result')

    def __init__(self, name, node, bindings, blocked, order):
        self.name, self.node, self.bindings, self.blocked, self.order, self.result = name, node, bindings, blocked, order, None

    def folded(self):
        """(value, '') or (None, why it does not fold). The earlier folds it reads are computed first, in source order,
        so a long chain needs no deep recursion; an imported name is read as `_Import.value` reads it (Refused when
        loading its module could change it)."""
        if self.result is None:
            needed, todo = {}, [self]
            while todo:
                fold = todo.pop()
                if fold.result is None and id(fold) not in needed:
                    needed[id(fold)] = fold
                    todo.extend(item for item in fold.bindings.values() if type(item) is _Fold)
            for fold in sorted(needed.values(), key=lambda item: item.order):
                fold.result = fold._compute()
        return self.result

    def value(self):
        value, why = self.folded()
        if why:
            raise Refused(f'uses {self.name}: {why}')
        return value

    def _compute(self):
        def lookup(name):
            found = self.bindings.get(name, _MISSING)
            if type(found) is _Import:
                found = found.value()
            if found is _MISSING or name in self.blocked:
                return None, f'{name} is not a number or text constant before it'
            if type(found) is _Fold:
                value, why = found.result
                return (None, f'uses {name}: {why}') if why else (value, '')
            return found, ''
        return _fold(self.node, lookup)


def _fold(node, lookup, leaf=None):
    """The value of a right side built from literals, signs, + - * / // % ** and names (`lookup(name)` gives (value,
    why)), one operation at a time with Python's numbers (`features.fold_step`, bounded: nothing past a bound is
    computed), walking the syntax tree without recursion: (value, '') or (None, why it does not fold). Any other part
    is `leaf(part)`'s (value, why), or does not fold. The Python side of `vitest._ecma_fold`; `_Fold` and the old
    module constants of `_literal` fold with it."""
    from ..structure.features import fold_step
    stack, done = [(node, False)], []
    while stack:
        node, ready = stack.pop()
        arithmetic = isinstance(node, (ast.UnaryOp, ast.BinOp)) and type(node.op) in _FOLDED
        if isinstance(node, ast.Constant):
            done.append(node.value)
            continue
        if leaf is None and _immutable_form(node):
            value, why = _fold_collection(node, lookup)
            if why:
                return None, why
            done.append(value)
            continue
        if isinstance(node, ast.Name) or not arithmetic:
            value, why = lookup(node.id) if isinstance(node, ast.Name) else \
                leaf(node) if leaf is not None else (None, 'cannot fold ' + type(node).__name__)
            if why:
                return None, why
            done.append(value)
            continue
        children = [node.operand] if isinstance(node, ast.UnaryOp) else [node.left, node.right]
        if not ready:
            stack.append((node, True))
            stack.extend((child, False) for child in reversed(children))
            continue
        value, why = fold_step(_FOLDED[type(node.op)], done[-len(children):])
        if why:
            return None, why
        del done[-len(children):]
        done.append(value)
    return done[0], ''


def _fold_collection(node, lookup):
    """One immutable collection assembled from literal values and already folded names."""
    constructor, source = (tuple, node) if isinstance(node, ast.Tuple) else (lookup(node.func.id)[0],
                                                                          next(iter(node.args), None))
    if constructor is not tuple and constructor is not frozenset:
        return None, f'{node.func.id} is not the builtin constructor'
    if source is None:
        return constructor(), ''
    if isinstance(source, (ast.List, ast.Set, ast.Tuple)):
        items = []
        for item in source.elts:
            value, why = _fold(item, lookup)
            if why:
                return None, why
            items.append(value)
    else:
        items, why = _fold(source, lookup)
        if why:
            return None, why
        if type(items) not in (str, bytes, tuple, frozenset):
            return None, 'its input is not an immutable collection'
    if not all(_immutable(item) for item in items):
        return None, 'its items are not immutable'
    return constructor(set(items) if isinstance(source, ast.Set) else items), ''


def _receiver(function, arguments):
    """The parameter holding the receiver of a method call (self, or cls of a class method), or None: the
    function is that argument's class attribute as a plain or class method, found without running code."""
    qual = function.__qualname__
    if '.' not in qual or qual.rpartition('.')[0].endswith('<locals>') or not arguments:
        return None
    first, value = next(iter(arguments.items()))
    owner = value if type in type(value).__mro__ else type(value)
    found = inspect.getattr_static(owner, function.__name__, None)
    found = found.__func__ if type(found) is classmethod else found
    return first if found is function else None


def _register(value, spaces):
    """Each module namespace a resolved import binding holds, as a namespace attribute chains may read."""
    if type(value) in (types.SimpleNamespace, _ModuleNamespace):
        spaces[id(value)] = value
        for item in vars(value).values():
            _register(item, spaces)


def _settled(value):
    """Whether no statement can change a sealed global in place: a builtin or a whitelisted module's function or
    class, a number, text, bytes, None, a fold, or a tuple or frozenset of these. A list, dict or set, and a
    module namespace, can change while the module loads."""
    return (type(value) is _Fold or _immutable(value) or type(value) is frozenset and all(_immutable(item) for item in value)
            or isinstance(value, (type, types.BuiltinFunctionType)))


def _outer(node):
    """The parts of a def, lambda or class that run where it stands: its decorators, bases and keywords, defaults
    and annotations."""
    if isinstance(node, ast.ClassDef):
        return [*node.decorator_list, *node.bases, *(keyword.value for keyword in node.keywords)]
    arguments = node.args
    return [*getattr(node, 'decorator_list', ()), *arguments.defaults, *filter(None, arguments.kw_defaults),
            *(argument.annotation for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs,
              *filter(None, [arguments.vararg, arguments.kwarg])] if argument.annotation is not None),
            *filter(None, [getattr(node, 'returns', None)])]


def _parts(nodes):
    """(now, later): the nodes of top-level code that run when the module loads, and those of the function and
    lambda bodies it defines, which run when something calls them. A class body runs, and so do a def's or a
    lambda's decorators, defaults and annotations; a `__main__` block never runs on import."""
    now, later = [], []
    todo = [(node, now) for node in nodes]
    while todo:
        node, into = todo.pop()
        if isinstance(node, ast.If) and ast.dump(node.test) == _MAIN:
            todo.extend((child, into) for child in node.orelse)
            continue
        into.append(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            todo.extend((child, into) for child in _outer(node))
            todo.extend((child, later) for child in (node.body if isinstance(node.body, list) else [node.body]))
        else:
            todo.extend((child, into) for child in ast.iter_child_nodes(node))
    return now, later


def _binds(node):
    """The names one top-level statement binds in the module: a class's or def's name, the names it stores or
    deletes in its own scope (for, with, except and match targets, a walrus, also one in a comprehension), and
    those of the imports it holds. A nested def, lambda, class or comprehension keeps its locals; a `__main__`
    block binds nothing on import."""
    names, todo = set(), [node]
    while todo:
        part = todo.pop()
        if isinstance(part, ast.If) and ast.dump(part.test) == _MAIN:
            todo.extend(part.orelse)
            continue
        if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            if not isinstance(part, ast.Lambda):
                names.add(part.name)
            todo.extend(_outer(part))
            continue
        if isinstance(part, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            names.update(p.target.id for p in ast.walk(part) if isinstance(p, ast.NamedExpr))
            continue
        if isinstance(part, ast.Name) and not isinstance(part.ctx, ast.Load):
            names.add(part.id)
        elif isinstance(part, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and part.name:
            names.add(part.name)
        elif isinstance(part, ast.MatchMapping) and part.rest:
            names.add(part.rest)
        elif isinstance(part, ast.alias):
            names.add(part.asname or part.name.split('.')[0])
        todo.extend(ast.iter_child_nodes(part))
    return names


def _read(nodes):
    return {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}


def _hooks(now):
    """The parts of running code that may call code: each call (with the lambdas in it), each decorator, and of a
    class made from a base, keyword or decorator, its bases and keywords and its methods' bodies, which the base,
    the metaclass or the decorator may run."""
    for node in now:
        if isinstance(node, ast.Call):
            yield node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from node.decorator_list
            if isinstance(node, ast.ClassDef) and (node.bases or node.keywords or node.decorator_list):
                yield from [*node.bases, *(keyword.value for keyword in node.keywords)]
                yield from (statement for method in ast.walk(node) if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                            for statement in method.body)


def _scope(tree, imports=None, *, imported=False):
    """The sealed globals of one module's top level: its literal constants (`ast.literal_eval`, or a `_Fold` of
    literals and constants above it), the whitelisted modules, the import bindings of project modules (`_Import`,
    when `imports` finds their source), its functions and the names nothing may read. A name any function
    declares `global` may be rebound while the program runs and is never a value. Returns (env, functions,
    blocked, namespaces by id, literal constant names). For an `imported` module only its literal constants are
    read: a star import there hides the ones before it.

    Other top-level code (a class, an `if`, a call, an assignment of a value FlowGuard does not read, a def's
    decorators, defaults and annotations) makes unavailable the names it binds (`_binds`), and of the names it
    reads, those whose value could change in place (not `_settled`): where it runs, also a name with no value
    FlowGuard reads (a function or a class; a builtin the sealed globals lack stays as it is), in a function or
    lambda body it defines only a list, dict, set or module namespace. A project binding it reads is `fixed`. Code
    that may run this module's own code (`_hooks` reading one of its defs or classes, or a name whose value may
    hold one, which running code may also reach) makes every value that could change in place unavailable and
    fixes every project binding."""
    modules = {'math': types.SimpleNamespace(**{name: value for name, value in _MATH.items()
               if vars(math).get(name) is value}), 'decimal': types.SimpleNamespace(Decimal=Decimal),
               'datetime': types.SimpleNamespace(date=_Date, datetime=_DateTime, timedelta=timedelta)}
    spaces = {id(space): space for space in modules.values()}
    env = _Globals(__builtins__=_BUILTINS, **_BUILTINS)
    env.blocked_namespaces = {}
    functions, blocked, literals = {}, set(), set()
    code, ours = set(), set()       # the names of this module's defs and classes, and those whose value may hold one
    bound_before = set()

    def effects(nodes, bound, hooks=(), reads=True):
        """(names to make unavailable, project bindings to fix) for running `nodes`, which bind `bound` in the
        module; `hooks` are a def's decorators, and `reads` False leaves the names they read (a literal or a fold
        reads nothing that could change). Keeps `code` and `ours`: what the code binds may hold this module's code
        once it reads some, and so may what a hook hands it to."""
        now, later = _parts(nodes)
        read_now, read_later = _read(now), _read(later)
        defined = {node.name for node in (*now, *later) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        mine = code | ours | defined
        handed = set()
        for hook in (*hooks, *_hooks(now)):
            read = _read(ast.walk(hook))
            if read & mine:
                handed |= read
        runs = bool(handed or read_now & ours)

        def changeable(name, running):
            value = env.get(name, _MISSING)
            if value is _MISSING:
                return running and (name in functions or name in blocked or name not in vars(builtins))
            return type(value) is not _Import and id(value) not in spaces and not _settled(value)
        names = {name for name in read_now if changeable(name, True)} | {name for name in read_later if changeable(name, False)}
        fixed = {name for name in read_now | read_later if type(env.get(name)) is _Import}
        if not reads:
            names, fixed = set(), set()
        if runs:
            names.update(name for name, value in env.items()
                         if name != '__builtins__' and type(value) is not _Import and id(value) not in spaces and not _settled(value))
            fixed.update(name for name, value in env.items() if type(value) is _Import)
        ours.update(name for name in handed if name in blocked or type(env.get(name)) is _Import)
        if runs or (read_now | read_later) & mine:
            ours.update(bound - defined)
        else:
            ours.difference_update(bound - defined)
        code.difference_update(bound - defined)
        code.update(defined & bound)
        ours.difference_update(code)
        return names, fixed

    for n in tree.body:
        names, values, fixed = set(), {}, set()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names, fixed = effects(_outer(n), set(), n.decorator_list)
            for name in names - {n.name}:
                functions.pop(name, None)
                env.pop(name, None)
                blocked.add(name)
                literals.discard(name)
            for name in fixed - names:
                env[name].fixed = True
            functions[n.name] = n
            if id(env.get(n.name)) in spaces:
                env.blocked_namespaces[n.name] = n.lineno
            env.pop(n.name, None)
            blocked.discard(n.name)
            literals.discard(n.name)
            code.add(n.name)
            ours.discard(n.name)
            bound_before.add(n.name)
            continue
        if isinstance(n, ast.Import):
            for a in n.names:
                name = a.asname or a.name.split('.')[0]
                names.add(name)
                if a.name in modules:
                    values[name] = modules[a.name]
                elif imports is not None:    # `import X.Y as Z` binds the module X.Y; `import X.Y` binds X
                    values[name] = _Import(imports, a.name, 0, bound=not a.asname)
                    values[name].rebound = name in bound_before
                bound_before.add(name)
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name == '*':
                    if not imported:
                        raise Refused('uses wildcard import')
                    literals.clear()        # any name before it may be rebound
                    continue
                name = a.asname or a.name
                names.add(name)
                if not n.level and n.module in modules:
                    if not a.name.startswith('_') and hasattr(modules[n.module], a.name):
                        values[name] = getattr(modules[n.module], a.name)
                elif imports is not None and not a.name.startswith('__'):
                    values[name] = _Import(imports, n.module or '', n.level, a.name)
                    values[name].rebound = name in bound_before
                bound_before.add(name)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            if n.value is None:
                continue
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            names = {p.id for target in targets for p in ast.walk(target) if isinstance(p, ast.Name)}
            try:
                value = ast.literal_eval(n.value)
            except (ValueError, TypeError, SyntaxError):
                value = _MISSING
                if all(isinstance(target, ast.Name) for target in targets) and _foldable(n.value, env):
                    value = _Fold(targets[0].id, n.value, {p.id: env.get(p.id, _MISSING) for p in ast.walk(n.value)
                                                           if isinstance(p, ast.Name)}, blocked, (n.lineno, n.col_offset))
            for target in targets:
                if value is not _MISSING and isinstance(target, ast.Name):
                    values[target.id] = value
            # A literal or a fold reads nothing that could change; it, or a target's subscript or attribute, may
            # still run this module's code (`BOX + 1`).
            bound = {p.id for target in targets for p in ast.walk(target) if isinstance(p, ast.Name) and isinstance(p.ctx, ast.Store)}
            bound_before.update(bound)
            read, fixed = effects([n], bound - set(values), reads=value is _MISSING)
            names |= read
        else:
            names = _binds(n)
            bound_before.update(names)
            read, fixed = effects([n], names)
            names = names | read
        for name in names:
            if id(env.get(name)) in spaces:
                env.blocked_namespaces[name] = n.lineno
            functions.pop(name, None)
            env.pop(name, None)
            blocked.add(name)
            literals.discard(name)
        for name in fixed - names:
            env[name].fixed = True
        env.update(values)
        for name, value in values.items():
            if id(value) in spaces:
                env.blocked_namespaces.pop(name, None)
        blocked.difference_update(values)
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            code.difference_update(names)
            ours.difference_update(names)
        code.difference_update(values)
        ours.difference_update(values)
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            literals.update(values)
    for name in {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}:
        functions.pop(name, None)
        env.pop(name, None)
        blocked.add(name)
        literals.discard(name)
    return env, functions, blocked, spaces, literals


def _closed(source, qual, imports=None, *, chain=frozenset(), prepared=None, compiled=None):
    compiled = {} if compiled is None else compiled
    origin = getattr(imports, 'origin', None)
    proof = getattr(imports, 'proof', None)
    if origin:
        chain = chain | {(origin[0], qual, origin[1])}
    if prepared is None:
        env, functions, blocked, spaces, _ = _scope(ast.parse(source), imports)
    else:
        template, functions, blocked, namespaces, _ = prepared()
        # A replay can change a literal in place or resolve a lazy binding.
        # Each run gets fresh globals and keeps aliases between their values.
        memo = {id(_BUILTINS): _BUILTINS}
        mutable = (dict, list, set, tuple, types.SimpleNamespace)
        env = _Globals((name, copy.deepcopy(value, memo) if type(value) in mutable else value)
                       for name, value in template.items())
        env.blocked_namespaces = template.blocked_namespaces
        blocked = set(blocked)
        spaces = {id(space): space for prior in namespaces.values() for space in (memo.get(id(prior), prior),)}
    if qual in blocked:
        raise Refused('uses unavailable binding ' + qual)
    if '.' in qual or qual not in functions:
        raise Refused('not a module-level function')
    todo, used, definitions = [qual], set(), []
    while todo:
        name = todo.pop()
        if name in used:
            continue
        used.add(name)
        n = functions[name]
        if isinstance(n, ast.AsyncFunctionDef) or n.decorator_list or getattr(n, 'type_params', ()):
            raise Refused('decorator, async or type parameters')
        n = copy.deepcopy(n)
        n.returns = None
        for a in [*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs, *([n.args.vararg] if n.args.vararg else []),
                  *([n.args.kwarg] if n.args.kwarg else [])]:
            a.annotation = None
        for value in [*n.args.defaults, *(v for v in n.args.kw_defaults if v is not None)]:
            try:
                ast.literal_eval(value)
            except (ValueError, TypeError, SyntaxError):
                raise Refused('non-literal default') from None
        local = {p.arg for p in [*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs,
                                *([n.args.vararg] if n.args.vararg else []), *([n.args.kwarg] if n.args.kwarg else [])]}
        local.update(p.id for p in ast.walk(n) if isinstance(p, ast.Name) and isinstance(p.ctx, ast.Store))
        for part in ast.walk(n):        # an import or a fold is read only when the function or a helper reads its name
            if isinstance(part, ast.Name) and part.id not in local and type(env.get(part.id)) is _Import:
                value = env[part.id].value(chain, compiled)
                if value is _MISSING:
                    del env[part.id]
                    blocked.add(part.id)
                else:
                    env[part.id] = value
                    _register(value, spaces)
            elif isinstance(part, ast.Name) and part.id not in local and type(env.get(part.id)) is _Fold:
                env[part.id] = env[part.id].value()
        def space(node):
            """The module namespace an attribute chain of global names reads (`math`, `shop.settings`), or None."""
            if isinstance(node, ast.Name):
                found = env.get(node.id) if node.id not in local else None
            elif isinstance(node, ast.Attribute) and (outer := space(node.value)) is not None:
                found = vars(outer).get(node.attr)
            else:
                return None
            return found if id(found) in spaces and spaces[id(found)] is found else None
        for part in ast.walk(n):
            if type(part) in UNRUN_PARTS:
                raise Refused(UNRUN_PARTS[type(part)])
            if isinstance(part, ast.Name) and part.id.startswith('__'):
                raise Refused('uses ' + part.id)
            if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load) and part.id in blocked - local:
                raise Refused('uses unavailable binding ' + part.id)
            if (isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load)
                    and part.id not in local and part.id not in functions and part.id not in env):
                raise Refused('uses ' + part.id)
            if isinstance(part, ast.Attribute):
                if part.attr.startswith('_') or isinstance(part.ctx, (ast.Store, ast.Del)):
                    raise Refused('uses attribute ' + part.attr)
                if isinstance(part.value, ast.Name) and part.value.id not in local \
                        and (line := env.blocked_namespaces.get(part.value.id)) is not None:
                    where = f'{origin[0]}:{line}' if origin else f'line {line}'
                    raise Refused(f'uses {part.value.id}, which top-level code at {where} may change')
                namespace = space(part.value)
                module = namespace is not None
                if type(namespace) is _ModuleNamespace and not hasattr(namespace, part.attr):
                    function = (_MISSING if namespace._source is None else namespace._source.function(part.attr, chain, compiled))
                    if function is not _MISSING:
                        setattr(namespace, part.attr, function)
                    elif namespace._fixed:
                        raise Refused('uses attribute ' + part.attr)
                if module and not hasattr(namespace, part.attr):
                    reason, names = vars(namespace).get('_withheld', ('', ()))
                    raise Refused('uses ' + part.attr + ': ' + reason if part.attr in names else 'uses unavailable attribute ' + part.attr)
                if part.attr not in _METHODS and not module:
                    raise Refused('uses attribute ' + part.attr)
        todo.extend(p.id for p in ast.walk(n) if isinstance(p, ast.Name) and isinstance(p.ctx, ast.Load)
                    and p.id in functions and p.id not in local)
        if proof is not None and proof.complete:
            proof.definition(n, env, local, functions)
        definitions.append(n)
    for name in [name for name, value in env.items() if type(value) in (_Import, _Fold)]:
        del env[name]       # never read: the sealed code has no way to reach it
    exec(compile(ast.fix_missing_locations(ast.Module(body=definitions, type_ignores=[])),
                 '<flowguard-sealed>', 'exec'), env)
    if proof is not None and proof.complete:
        proof.functions.add(env[qual])
    return env[qual]


def _module_at(path, file, module):
    """The module name `path` has under the import root that names `file` `module` (a moved file's name at
    the baseline); '' when `path` is outside that root, so no project import resolves from it."""
    def names(rel):
        parts = list(Path(rel).with_suffix('').parts)
        return parts[:-1] if parts and parts[-1] == '__init__' else parts
    own, old, dotted = names(file), names(path), module.split('.') if module else []
    if not dotted or own[len(own) - len(dotted):] != dotted:
        return ''
    root = own[:len(own) - len(dotted)]
    return '.'.join(old[len(root):]) if old[:len(root)] == root and len(old) > len(root) else ''


def sealed(source, qual, args, kwargs, imports=None, *, prepared=None):
    """Evaluate one source-only function in fresh globals and strict JSON values. `imports` finds the source
    of a project module the function's file imports constants from (`Runtime.imports`)."""
    token = _PRIVATE.set(True)
    try:
        if prepared is None:
            fn = _closed(source, qual, imports)
        else:
            fn = _closed(source, qual, imports, prepared=prepared)
        values = _decoded(_checked({'args': list(args), 'kwargs': kwargs}, frozenset()))
        value = _value(fn, types.SimpleNamespace(args=values['args'], kwargs=values['kwargs']))
        if isinstance(value, cells.Raised):
            error = value.error
            return dict(status='raised', error=dict(type=type(error).__name__, message=str(error)))
        return dict(status='ok', value=_checked(value, frozenset(), context='result'))
    except Refused as error:
        return dict(status='unavailable', reason=str(error))
    except (ValueError, SyntaxError, TypeError, RecursionError) as error:
        return dict(status='unavailable', reason=type(error).__name__ + ': ' + str(error))
    finally:
        _PRIVATE.reset(token)


def _resolve(expression, env):
    if isinstance(expression, ast.Name):
        return env.get(expression.id, vars(builtins).get(expression.id, _MISSING))
    if isinstance(expression, ast.Constant):
        return expression.value
    if isinstance(expression, ast.Attribute):
        owner = _resolve(expression.value, env)
        if type(owner) in (types.ModuleType, type, enum.EnumType):
            return vars(owner).get(expression.attr, _MISSING)
    return _MISSING

def _chain(expression):
    """An attribute/subscript chain from a name, without calls (`CACHE`, `settings.LIMITS['a']`)."""
    while isinstance(expression, (ast.Attribute, ast.Subscript)):
        expression = expression.value
    return isinstance(expression, ast.Name)

def _definition(fn):
    return ast.parse(textwrap.dedent(inspect.getsource(fn))).body[0]

def _functions(tree, prefix='', *, nested=False):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + node.name, node
            if nested:
                yield from _functions(node, prefix + node.name + '.', nested=True)
        elif isinstance(node, ast.ClassDef):
            yield from _functions(node, prefix + node.name + '.', nested=nested)
        elif nested and isinstance(node, (ast.If, ast.With, ast.Try)):
            branch = node.body + getattr(node, 'orelse', []) + getattr(node, 'finalbody', [])
            branch += [entry for handler in getattr(node, 'handlers', []) for entry in handler.body]
            yield from _functions(ast.Module(body=branch, type_ignores=[]), prefix, nested=True)

def _literal(node, constants):
    """The value of an old module constant's right side, computed without running code or a previous module
    initializer: literals and tuples, lists, sets and dicts of values, the `constants` above it, signs and
    + - * / // % ** of numbers and texts (`_fold`, bounded as the sealed environments fold: an exponent outside
    -64..64, a number above 2**256 or a text over 10,000 characters is not computed), and calls of the inert
    constructors Decimal, date, datetime and timedelta. Raises ValueError with why it is not folded."""
    constructors = (Decimal, date, datetime, timedelta)
    allowed = {name: value for name, value in constants.items() if any(value is fn for fn in constructors)}
    def lookup(name):
        return (constants[name], '') if name in constants else (None, 'old constant/default names an unknown value: ' + name)
    def value(part):
        found, why = _fold(part, lookup, leaf)
        if why:
            raise ValueError(why)
        return found
    def leaf(part):
        if isinstance(part, (ast.Tuple, ast.List, ast.Set)) and not any(isinstance(e, ast.Starred) for e in part.elts):
            items = [value(e) for e in part.elts]
            return (tuple(items) if isinstance(part, ast.Tuple) else items if isinstance(part, ast.List) else set(items)), ''
        if isinstance(part, ast.Dict) and None not in part.keys:
            return {value(k): value(v) for k, v in zip(part.keys, part.values)}, ''
        if isinstance(part, ast.Call) and isinstance(part.func, ast.Name) and part.func.id in allowed \
                and not any(isinstance(a, ast.Starred) for a in part.args) and all(k.arg for k in part.keywords):
            return allowed[part.func.id](*map(value, part.args), **{k.arg: value(k.value) for k in part.keywords}), ''
        return None, 'old constant/default is not an inert expression'
    return value(node)

def _literal_equal(left, right):
    """Compare inert source data without running a fixture object's operators."""
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if type(left) in (type(None), bool, int, float, str, bytes, Decimal, date, timedelta):
        return left == right
    if type(left) is datetime:
        return left == right if left.tzinfo is None and right.tzinfo is None else None
    if type(left) in (set, frozenset):
        inert = (type(None), bool, int, float, str, bytes, Decimal, date, timedelta)
        return left == right if all(type(v) in inert for v in (*left, *right)) else None
    if type(left) in (tuple, list):
        if len(left) != len(right):
            return False
        outcomes = [_literal_equal(a, b) for a, b in zip(left, right)]
    elif type(left) is dict and all(type(k) in (str, int, bool) for k in (*left, *right)):
        if left.keys() != right.keys():
            return False
        outcomes = [_literal_equal(left[k], right[k]) for k in left]
    else:
        return None
    return None if None in outcomes else all(outcomes)

def _binding_facts(tree, *, nodes=False):
    """Top-level binding identity; function bodies have their own fingerprints. A bare annotation (`LIMIT: int`)
    binds nothing, as `_scope` reads it. `nodes=True` keeps a class's or value's node where its ast.dump stands, so
    that `_same_binding` dumps only the bindings a caller compares."""
    def dumped(node):
        return node if nodes else ast.dump(node, include_attributes=False)
    result = {}
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign) and statement.value is None:
            continue
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result[statement.name] = ('function', statement.name)
        elif isinstance(statement, ast.ClassDef):
            result[statement.name] = ('class', dumped(statement))
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            for alias in statement.names:
                name = alias.asname or alias.name.split('.')[0]
                result[name] = ('import', alias.name) if isinstance(statement, ast.Import) else \
                    ('from', statement.level, statement.module, alias.name)
        elif isinstance(statement, ast.Delete):
            for node in ast.walk(statement):
                if isinstance(node, ast.Name):
                    result.pop(node.id, None)
        else:
            value = statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else statement
            for node in ast.walk(statement):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    result[node.id] = ('value', dumped(value))
    return result


def _same_binding(old, new, dumps):
    """Whether two `_binding_facts(nodes=True)` entries (None: unbound) are equal as the dumped facts are: a class or
    value binding by its node's ast.dump (`_dumped`), any other by its fact."""
    if old is None or new is None or old[0] != new[0] or old[0] not in ('class', 'value') or old[1] is new[1]:
        return old == new
    return _dumped(old[1], dumps) == _dumped(new[1], dumps)


def _dumped(node, dumps):
    """ast.dump of `node` without positions, computed once per node: `dumps` holds the node with it, so its id stays
    the node's while the caller keeps `dumps`."""
    held = dumps.get(id(node))
    if held is None:
        held = dumps[id(node)] = node, ast.dump(node, include_attributes=False)
    return held[1]


def _binding_reads(tree):
    """{name: the names its top-level binding reads}, by the statement that binds it last, as `_binding_facts` reads
    it. A function, class or import binding reads nothing here (a same-file function is followed by its own body)."""
    reads = {}
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign) and statement.value is None:
            continue
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            reads.pop(statement.name, None)
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            for alias in statement.names:
                reads.pop(alias.asname or alias.name.split('.')[0], None)
        elif isinstance(statement, ast.Delete):
            for node in ast.walk(statement):
                if isinstance(node, ast.Name):
                    reads.pop(node.id, None)
        else:
            value = statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else statement
            loaded = {node.id for node in ast.walk(value) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
            for node in ast.walk(statement):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    reads[node.id] = loaded
    return reads


def _read_through(names, reads):
    """`names` and every name a binding of `reads` (`_binding_reads`) among them reads, at any depth: with
    LIMIT = BASE * 2, a function reading LIMIT reads BASE too."""
    found, todo = set(names), list(names)
    while todo:
        for name in reads.get(todo.pop(), ()):
            if name not in found:
                found.add(name)
                todo.append(name)
    return found


def _changed_constants(old_tree, tree, extra=(), *, facts=None, dumps=None):
    """The top-level constants of a module whose value this change may alter: a value binding whose statement differs
    from the baseline's (`_binding_facts`: edited, added or removed), the names in `extra` (bound to another module's
    changed constant, `_imported_changes`), and every binding whose right side reads one of these at any depth
    (`_binding_reads`, `_read_through`: LIMIT = BASE * 2 changes with BASE). `facts` gives the two trees'
    `_binding_facts(nodes=True)` and `dumps` their nodes' dumps (`_same_binding`) when the caller already holds them."""
    old, new = facts if facts is not None else (_binding_facts(old_tree, nodes=True), _binding_facts(tree, nodes=True))
    dumps = {} if dumps is None else dumps
    direct = {name for name in old.keys() | new.keys() if 'value' in (old.get(name, ('',))[0], new.get(name, ('',))[0])
              and not _same_binding(old.get(name), new.get(name), dumps)} | set(extra)
    reads = _binding_reads(tree)
    return direct | {name for name in reads if _read_through({name}, reads) & direct}


def _absolute(level, name, package):
    """The module `from {'.' * level}{name} import ...` names inside `package` (as importlib resolves it); None for a
    relative import above the top package."""
    if not level:
        return name or ''
    parts = package.split('.') if package else []
    if level - 1 >= len(parts):
        return None
    return '.'.join([*parts[:len(parts) - level + 1], *([name] if name else [])])


def _imported_changes(tree, package, changed):
    """(names, aliases, constants) of a module's top level against other modules' changed constants (`changed`:
    {module: its `_changed_constants`}; `package` the one its relative imports start from): the names its imports
    bind to a changed constant (`from M import X as Y` with X changed, every changed public name of `from M import
    *`); {name: module} of the names bound to a module, read through attribute chains (`import M as Y`, `import M.sub`
    binding M, `from P import M`, M perhaps a submodule; `_reads_changed`); and those names together with the
    constants whose last binding reads a changed constant through such a chain (CAP = m.LIMIT + 1). A later
    binding of a name replaces what an import bound to it."""
    names, aliases, derived = set(), {}, set()
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                local = alias.asname or alias.name.split('.')[0]
                names.discard(local)
                derived.discard(local)
                aliases[local] = alias.name if alias.asname else local
        elif isinstance(statement, ast.ImportFrom):
            source = _absolute(statement.level, statement.module, package)
            for alias in statement.names:
                if source is None:
                    continue
                if alias.name == '*':
                    names.update(name for name in changed.get(source, ()) if not name.startswith('_'))
                    continue
                local = alias.asname or alias.name
                derived.discard(local)
                (names.add if alias.name in changed.get(source, ()) else names.discard)(local)
                aliases[local] = f'{source}.{alias.name}' if source else alias.name
        elif isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.discard(statement.name)
            aliases.pop(statement.name, None)
            derived.discard(statement.name)
        else:
            value = statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else statement
            reads = value is not None and _reads_changed(value, set(), aliases, changed)
            for node in ast.walk(statement):
                if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    names.discard(node.id)
                    aliases.pop(node.id, None)
                    (derived.add if reads and isinstance(node.ctx, ast.Store) else derived.discard)(node.id)
    return names, aliases, names | derived


def constant_users(source, file, module, changed):
    """Follow values through imports and local helpers, respecting each function's actual Python scopes."""
    import symtable

    try:
        tree = ast.parse(source, file)
        stack = [symtable.symtable(source, file, 'exec')]
    except SyntaxError as error:
        raise MapError(f'{file}:{error.lineno}: cannot resolve constant readers: {error.msg}') from error
    tables = {}
    while stack:
        scope = stack.pop()
        stack.extend(scope.get_children())
        if scope.get_type() == 'function':
            tables[scope.get_name(), scope.get_lineno()] = scope

    package = module if file.endswith('__init__.py') else module.rpartition('.')[0]
    _, aliases, imported = _imported_changes(tree, package, changed)
    values = imported | changed.get(module, set())
    reads = _binding_reads(tree)
    functions = dict(_functions(tree))
    for name, node in functions.items():
        stack = [tables[node.name, node.lineno]]
        reads[name] = set()
        while stack:
            scope = stack.pop()
            reads[name].update(s.get_name() for s in scope.get_symbols() if s.is_global() and s.is_referenced())
            stack.extend(scope.get_children())
        if aliases and _reads_changed(node, (), {k: v for k, v in aliases.items() if k in reads[name]}, changed):
            values.add(name)
    return {name for name in functions if _read_through({name}, reads) & values}


def _reads_changed(node, names, aliases, changed):
    """Whether `node` (a function, or the right side of a binding) reads another module's changed constant
    (`changed_reads`)."""
    return bool(changed_reads(node, names, aliases, changed))


def changed_reads(node, names, aliases, changed):
    """The other modules' changed constants `node` reads, as its source spells them, each once in source order: a name
    of `names`, or an attribute chain through a module name of `aliases` to a constant its module's `changed`
    constants hold (`m.LIMIT`, `pkg.limits.LIMIT`; `_imported_changes`)."""
    found = []
    for part in ast.walk(node):
        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load) and part.id in names:
            found.append((part.lineno, part.col_offset, part.id))
        if isinstance(part, ast.Attribute) and isinstance(part.ctx, ast.Load):
            chain, value = [part.attr], part.value
            while isinstance(value, ast.Attribute):
                chain.insert(0, value.attr)
                value = value.value
            if isinstance(value, ast.Name) and value.id in aliases:
                dotted = [*aliases[value.id].split('.'), *chain]
                start = aliases[value.id].count('.') + 1
                index = next((index for index in range(start, len(dotted)) if dotted[index] in changed.get('.'.join(dotted[:index]), ())), None)
                if index is not None:
                    found.append((part.lineno, part.col_offset, '.'.join([value.id, *chain[:index - start + 1]])))
    return list(dict.fromkeys(name for *_, name in sorted(found)))


@dataclass
class Reading:
    name: str
    target: str
    test: str = ''
    status: str = 'ok'
    reasons: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    context: tuple = ()
    baseline: str = ''
    comparison_status: str = 'ok'
    comparison_reasons: list = field(default_factory=list)
    actual: tuple | None = None  # (simple inputs, outcome) of the real call; never a replay.
    lost: str = ''  # why it is grey, when the baseline code in this same context replays cleanly
    fields: dict | None = None  # an anchor's `fields` values at the real call, read before it ran
    field_rows: list = field(default_factory=list)  # the same values at each replayed row (None: not read)
    field_reasons: list = field(default_factory=list)
    actual_inputs: dict = field(default_factory=dict)
    sample: dict | None = None
    json_result: object = None
    index: int = -1
    tests: set = field(default_factory=set)     # every test that called with this encoded input
    unrecorded_arguments: bool = False          # the only recording refusal was in the bound arguments
    calls: int = 1      # the calls it stands for: a refused call after twenty such of its function joins the last

class _ObserverHub:
    """One monitoring/trace owner, with local boundaries and optional discovery."""
    def __init__(self):
        self.records, self.tool = [], None
        self.reaches = []
        self.codes = __import__('weakref').WeakValueDictionary()
        self.trace = self._trace
        self.previous = None
        self.foreign, self.lines = {}, {}
        self.wanted, self.dynamic = set(), False
        self.wanted_lines = set()   # first lines of the observed code, for the Python 3.11 trace fast path

    def index(self):
        """The observed code objects; a dynamic predicate alone needs every call."""
        self.wanted = {key for record in self.records for key in record.codes}
        self.wanted_lines = {code.co_firstlineno for record in self.records for code, _ in record.codes.values()}
        self.dynamic = any(record.predicate is not None for record in self.records)

    def add(self, record):
        current = sys.gettrace()
        external = self.previous if self.records and current is self.trace and not hasattr(sys, 'monitoring') else current
        if not record.entry_only and external is not None and external is not self.trace:
            record.issues.append('another debugger/trace hook is active; observation was not installed')
            return
        if (hasattr(sys, 'monitoring') and record.predicate is not None and not self.dynamic
                and self.discovery_conflict(record)):
            record.issues.append('another tool may lose events; discovery was not installed')
            return
        self.records.append(record)
        self.index()
        try:
            if hasattr(sys, 'monitoring'):
                mon = sys.monitoring
                if self.tool is None:
                    tool = next((n for n in (4, 3) if mon.get_tool(n) is None), None)
                    if tool is None:
                        raise RuntimeError('sys.monitoring IDs 3 and 4 are busy')
                    mon.use_tool_id(tool, 'flowguard-runtime')
                    self.tool = tool
                    self.start_callback = self._start
                    for event, callback in ((mon.events.PY_START, self.start_callback), (mon.events.PY_RESUME, self._resume),
                                            (mon.events.PY_THROW, self._throw), (mon.events.PY_RETURN, self._return),
                                            (mon.events.PY_YIELD, self._return), (mon.events.PY_UNWIND, self._unwind)):
                        mon.register_callback(self.tool, event, callback)
                self.refresh()
                if isinstance(record, HandlerReach):
                    if not self.reaches:
                        self.instruction_callback = self._instruction
                        mon.register_callback(self.tool, mon.events.INSTRUCTION, self.instruction_callback)
                    self.reaches.append(record)
            elif len(self.records) == 1:
                self.previous = sys.gettrace()
                sys.settrace(self.trace)
            record.active = True
        except Exception as error:
            self.records.remove(record)
            self.index()
            if not self.records:
                self.stop()
            record.issues.append('event observation unavailable: ' + type(error).__name__ + ': ' + str(error))

    def refresh(self):
        mon = sys.monitoring
        events = mon.events.PY_UNWIND if any(not isinstance(r, HandlerReach) for r in self.records) else 0
        if self.dynamic:
            events |= mon.events.PY_START | mon.events.PY_RESUME | mon.events.PY_THROW
        if mon.get_events(self.tool) != events:
            mon.set_events(self.tool, events)
        for record in self.records:
            for code, _ in record.codes.values():
                self.local(code)

    def discovery_conflict(self, record):
        """Check globals and known targets before enabling interpreter-wide discovery."""
        outside, global_events = self.other_events(None)
        if not outside:
            return False
        flags = sys.monitoring.events
        if global_events & flags.INSTRUCTION:
            return True
        # Local masks have no system-wide inventory. Avoid activating discovery over
        # an unidentified local-only observer or a shared instruction stream.
        unknown = {tool for tool, mask in outside if not mask}
        registered = (code for code, _ in record.codes.values())
        bound = (code for reach in self.reaches for code, _ in reach.bindings.values())
        for code in itertools.chain(self.codes.values(), registered, bound):
            observers, events = self.other_events(code)
            if events & flags.INSTRUCTION and events & (flags.PY_START | flags.PY_RESUME):
                return True
            unknown.difference_update(tool for tool, mask in observers if mask)
        return bool(unknown)

    def other_events(self, code):
        """CPython combines the other tools' events even when different IDs own each bit."""
        mon = sys.monitoring
        flags = mon.events
        observed = (flags.PY_START | flags.PY_RETURN | flags.PY_YIELD | flags.PY_RESUME
                    | flags.INSTRUCTION | flags.LINE)
        found, combined = [], 0
        for tool in range(6):
            if tool != self.tool and mon.get_tool(tool) is not None:
                mask = mon.get_events(tool)
                if code is not None:
                    mask |= mon.get_local_events(tool, code)
                found.append((tool, mask if code is None else mask & observed))
                combined |= mask
        return tuple(found), combined & observed

    def local(self, code, *, reach=None, entry=False):
        mon = sys.monitoring
        extra = mon.events.INSTRUCTION if reach is not None else mon.events.PY_START
        if reach is None and not entry:
            extra |= mon.events.PY_RETURN | mon.events.PY_YIELD
        current = mon.get_local_events(self.tool, code)
        if not extra & ~current and reach is None:
            return
        others, overlap = self.other_events(code)
        for observer in self.reaches:
            observer.check_events(code, others)
        if reach is not None:
            if overlap & (mon.events.LINE | mon.events.INSTRUCTION):
                # A line callback can disable the very first instruction of a handler.
                raise RuntimeError('another tool is observing lines or instructions')
            reach.monitors[id(code)] = others
            if others:
                extra |= mon.events.PY_START
        if extra & ~current:
            if overlap & mon.events.INSTRUCTION and overlap & extra & ~current:
                for record in self.records:
                    if (id(code) in record.codes or record.predicate is not None) and not record.issues:
                        record.issues.append(f'another tool observes instructions in {code.co_qualname}')
                return
            if reach is not None and overlap & ~current:
                # CPython 3.12/3.13 can lose instruction callbacks when the first shared
                # boundary is added later. Activate the overlap together, then drop only
                # the temporary bits before running code. Never restart disabled offsets.
                self.codes[id(code)] = code
                mon.set_local_events(self.tool, code, current | extra | overlap)
            mon.set_local_events(self.tool, code, current | extra)
        self.codes[id(code)] = code

    def _instruction(self, code, offset):
        armed = False
        for reach in self.reaches:
            binding = reach.bindings.get(id(code))
            if binding and offset in binding[1]:
                armed = True
                reach.hit(binding[1][offset])
        if not armed:
            return sys.monitoring.DISABLE

    def unbind(self, reach):
        mon = sys.monitoring
        self.reaches.remove(reach)
        try:
            if reach.entries and mon.register_callback(self.tool, mon.events.PY_START, self.start_callback) is not self.start_callback:
                reach.edit_error = 'entry observation callback was removed or replaced'
            for key, (code, _) in reach.entries.items():
                current = mon.get_local_events(self.tool, code)
                if not current & mon.events.PY_START:
                    reach.edit_error = f'entry observation removed from {code.co_qualname}'
                elif key not in self.wanted and not any(key in other.entries for other in self.reaches):
                    mon.set_local_events(self.tool, code, current & ~mon.events.PY_START)
            for code, targets in reach.bindings.values():
                reach.check_events(code, self.other_events(code)[0])
                if not targets or any(other.bindings.get(id(code), (None, None))[1] for other in self.reaches):
                    continue
                current = mon.get_local_events(self.tool, code)
                if not current & mon.events.INSTRUCTION:
                    reach.issues.append(f'handler observation removed from {code.co_qualname}')
                else:
                    remove = mon.events.INSTRUCTION
                    if (reach.monitors.get(id(code)) and id(code) not in self.wanted
                            and not any(id(code) in other.entries for other in self.reaches)):
                        remove |= mon.events.PY_START
                    mon.set_local_events(self.tool, code, current & ~remove)
        finally:
            reach.entries.clear()
            reach.bindings.clear()
            reach.monitors.clear()
            if not self.reaches:
                callback = mon.register_callback(self.tool, mon.events.INSTRUCTION, None)
                if callback is not self.instruction_callback:
                    reach.issues.append('handler observation callback was removed or replaced')
                self.instruction_callback = None
            if reach.issues:
                reach.hits.clear()

    def remove(self, record):
        if not record.active:
            return
        if record.interrupted and not hasattr(sys, 'monitoring') and sys.gettrace() is None:
            sys.settrace(self.trace)  # CPython cleared our raising trace callback.
        self.records.remove(record)
        self.index()
        record.active = False
        if not hasattr(sys, 'monitoring'):
            for key in tuple(record.frames):
                if not any(key in other.frames for other in self.records):
                    saved = self.lines.pop(key, None)
                    if saved:
                        saved[0].f_trace_lines = saved[1]
        try:
            if isinstance(record, HandlerReach):
                self.unbind(record)
        finally:
            if self.records and hasattr(sys, 'monitoring'):
                self.refresh()
            elif not self.records:
                self.stop()

    def stop(self):
        if self.tool is not None:
            mon = sys.monitoring
            try:
                mon.set_events(self.tool, 0)
                for code in tuple(self.codes.values()):
                    if mon.get_local_events(self.tool, code):
                        mon.set_local_events(self.tool, code, 0)
            finally:
                try:
                    for event in (mon.events.PY_START, mon.events.PY_RESUME, mon.events.PY_THROW,
                                  mon.events.PY_RETURN, mon.events.PY_YIELD, mon.events.PY_UNWIND):
                        mon.register_callback(self.tool, event, None)
                finally:
                    mon.free_tool_id(self.tool)
                    self.tool = None
                    self.codes.clear()
        elif not hasattr(sys, 'monitoring'):
            if sys.gettrace() is self.trace:
                sys.settrace(self.previous)
            for frame, original in self.lines.values():
                frame.f_trace_lines = original
            self.foreign.clear()
            self.lines.clear()
            self.previous = None

    def dispatch(self, frame, event, arg):
        if event == 'call' and is_transport(frame.f_code):
            return False
        if any(any(frame.f_code is ignored for ignored in record.ignored) for record in self.records):
            return False
        interested = False
        for record in tuple(self.records):
            if event == 'call':
                if _PRIVATE.get() and not record.private:
                    continue
                selected = _private_call(self.selected, record, frame.f_code)
                if not selected:
                    continue
                if _private_call(record.emit, frame, event, arg) and not record.entry_only:
                    record.frames.add(id(frame))
                    interested = True
            elif id(frame) in record.frames:
                _private_call(record.emit, frame, event, arg)
                interested = True
                if event == 'return':
                    record.frames.discard(id(frame))
        if interested and event == 'call' and self.tool is not None:
            self.local(frame.f_code)
        return interested

    def selected(self, record, code):
        entry = record.codes.get(id(code))
        return (entry is not None and entry[0] is code) or (record.predicate is not None and bool(record.predicate(code)))

    def _start(self, code, offset):
        for reach in self.reaches:
            if reach.monitors.get(id(code)):
                reach.check_events(code, self.other_events(code)[0])
            if entry := reach.entries.get(id(code)):
                reach.entered(entry[1])
                if not self.dynamic and id(code) not in self.wanted and len(self.reaches) == 1:
                    return
        self.dispatch(sys._getframe(1), 'call', None)

    def _resume(self, code, offset):
        self.dispatch(sys._getframe(1), 'call', None)

    def _throw(self, code, offset, error):
        self.dispatch(sys._getframe(1), 'call', None)

    def _return(self, code, offset, value):
        self.dispatch(sys._getframe(1), 'return', value)

    def _unwind(self, code, offset, error):
        frame = sys._getframe(1)
        self.dispatch(frame, 'exception', (type(error), error, error.__traceback__))
        self.dispatch(frame, 'return', None)

    def _trace(self, frame, event, arg):
        if event == 'call' and self.previous is None and not self.dynamic and (
                frame.f_lasti == 0 and frame.f_lineno not in self.wanted_lines or id(frame.f_code) not in self.wanted):
            # Python 3.11: an unobserved frame costs one lookup and is not traced further. A fresh call
            # starts on its first line, so the line lookup comes first: reading f_code raises an audit
            # event on 3.11, which the replay guard's hook would see on every call.
            return None
        key = id(frame)
        prior = self.previous if event == 'call' else self.foreign.get(key)
        foreign = prior(frame, event, arg) if prior is not None else None
        if foreign is not None:
            self.foreign[key] = foreign
        else:
            self.foreign.pop(key, None)
        interested = self.dispatch(frame, event, arg)
        if event == 'call' and interested and foreign is None and frame.f_trace_lines:
            self.lines[key] = frame, frame.f_trace_lines
            frame.f_trace_lines = False
        elif event == 'return':
            self.foreign.pop(key, None)
            saved = self.lines.pop(key, None)
            if saved:
                frame.f_trace_lines = saved[1]
        return self.trace if interested or foreign is not None else None

def _cells(function):
    values = []
    for cell in function.__closure__ or ():
        try:
            values.append(cell.cell_contents)
        except ValueError:
            continue  # An empty cell holds no function.
    return values

# Exact built-in types whose values module_codes never walks: no isinstance test it makes can hold for them, and
# none of these types has a __class__ of its own that such a test would read. Only a class whose metaclass is
# `type` is looked up, so no metaclass hash runs.
_INERT = frozenset({str, bytes, int, float, complex, bool, type(None), tuple, list, dict, set, frozenset, types.ModuleType,
                    types.BuiltinFunctionType, types.WrapperDescriptorType, types.MethodDescriptorType,
                    types.GetSetDescriptorType, types.MemberDescriptorType, types.ClassMethodDescriptorType,
                    types.MethodWrapperType})

def _wrapped(value):
    """Read a decorator link without asking the project to look it up."""
    kind = type(value)
    if kind is types.FunctionType:
        return dict.get(value.__dict__, '__wrapped__')
    if type(kind) is type and not issubclass(kind, type):
        return inspect.getattr_static(value, '__wrapped__', None)
    # getattr_static can hash a class or ask its metaclass for __dict__.
    # With custom metaclasses only inspect the built-in dictionaries themselves.
    is_class = issubclass(kind, type)
    bases = type.__dict__['__mro__'].__get__(value if is_class else kind)
    namespaces = [type.__dict__['__dict__'].__get__(base) for base in bases]
    link = next((ns['__wrapped__'] for ns in namespaces if '__wrapped__' in ns), None)
    if not is_class:
        for base, ns in zip(bases, namespaces):
            if '__dict__' in ns:
                slot = ns['__dict__']
                if (type(slot) is types.GetSetDescriptorType and slot.__objclass__ is base
                        and slot.__name__ == '__dict__'):
                    return dict.get(slot.__get__(value), '__wrapped__', link)
                break
    return link


def module_codes(module, wanted, *, exact_types=False, declared_only=False):
    """Code objects of `module` whose (co_filename, qualname without '<locals>') is in `wanted`.

    Observation points are known functions; their code objects get local events,
    so no process-wide call monitoring is needed to find them. Installed shims
    are skipped for the original code they replaced.
    """
    found, seen = [], set()
    files = {file for file, _ in wanted}
    def code_walk(code):
        if id(code) in seen:
            return
        seen.add(id(code))
        # Only code compiled from a wanted file can match; its nested code objects are walked all the same. Anything
        # else (a double's __code__, say) is still asked for its qualname, as each object here always was.
        if (type(code) is not types.CodeType or code.co_filename in files) \
                and (code.co_filename, code.co_qualname.replace('.<locals>.', '.')) in wanted:
            found.append(code)
        for constant in code.co_consts:
            if isinstance(constant, types.CodeType):
                code_walk(constant)
    if type(module) is types.CodeType:
        code_walk(module)
        return found

    # A module inspected just for handler suggestions can contain arbitrary lazy proxies.
    # Asking isinstance(proxy, ...) can run their __class__ getter. Existing anchor walks
    # deliberately include function doubles, so keep their treatment unchanged.
    def exact(value, kind):
        return type(value) is kind

    def value_walk(value, depth, matches=exact if exact_types else isinstance, *, closure=False):
        if matches(value, staticmethod) or matches(value, classmethod):
            value = value.__func__
        if matches(value, property):
            for part in (value.fget, value.fset, value.fdel):
                value_walk(part, depth, matches, closure=closure)
            return
        for _ in range(20):
            if matches(value, types.FunctionType):
                # Follow the same static links for a decorated function kept only in a cell.
                cells = () if closure or type(value) is types.FunctionType and value.__closure__ is None else _cells(value)
                code_walk(value.__code__)
                if (origin := sites.installed_origin(value, follow=False)) is not None:
                    code_walk(origin)
                for cell in cells:
                    if callable(cell) and not issubclass(type(cell), type):
                        value_walk(cell, depth, exact, closure=True)
            elif not callable(value) or id(value) in seen:
                return
            elif issubclass(type(value), type):
                if depth >= 6:
                    return
                seen.add(id(value))
                for part in list(type.__dict__['__dict__'].__get__(value).values()):
                    if type(type(part)) is not type or type(part) not in _INERT:
                        value_walk(part, depth + 1, matches)
            # A hidden object need not be a function or a test double. Do not invoke
            # its __class__ descriptor, or call it to find out what it wraps.
            value = _wrapped(value)
            if type(value) is staticmethod or type(value) is classmethod or type(value) is types.MethodType:
                value = value.__func__
            if value is None:
                return
            matches = exact
    namespace = vars(module)
    if declared_only:
        # A missing or replaced definition cannot establish non-entry. Never inspect unrelated globals.
        values = [namespace.get(name) for name in {qual.partition('.')[0] for _, qual in wanted}]
    else:
        values = list(namespace.values())
    for value in values:
        if type(type(value)) is not type or type(value) not in _INERT:
            value_walk(value, 0)
    return found

class _Record:
    def __init__(self, runtime, codes, predicate, callback, private, ignored, entry_only, events=None):
        pairs = codes.items() if hasattr(codes, 'items') else codes
        self.runtime, self.codes = runtime, {id(code): (code, name) for code, name in pairs}
        self.predicate, self.callback, self.private = predicate, callback, private
        self.ignored, self.entry_only = ignored, entry_only
        self.issues, self.frames, self.pending = [], set(), {}
        self.events = runtime.events if events is None else events
        self.active, self.failed, self.interrupted, self.ambient = False, False, False, None

    def emit(self, frame, event, arg):
        entry = self.codes.get(id(frame.f_code))
        interested = entry is not None and entry[0] is frame.f_code
        if interested and event == 'exception':
            self.pending[id(frame)] = arg[1]
        if interested and event != 'exception':
            error = self.pending.pop(id(frame), None) if event == 'return' else None
            opcode = dis.opname[frame.f_code.co_code[frame.f_lasti]] if frame.f_lasti >= 0 else ''
            raised = error is not None and opcode not in {'RETURN_VALUE', 'RETURN_CONST'}
            code = frame.f_code
            count = code.co_argcount + code.co_kwonlyargcount + bool(code.co_flags & inspect.CO_VARARGS) \
                + bool(code.co_flags & inspect.CO_VARKEYWORDS)
            values = {name: _raw_value(frame.f_locals[name]) for name in code.co_varnames[:count] if name in frame.f_locals}
            self.events.append(dict(anchor=entry[1], phase='raise' if raised else event,
                                    value=_raw_value(error if raised else arg), values=values, test=self.runtime.test))
        if self.callback is not None and not self.failed:
            try:
                interested = self.callback(frame, event, arg) is not None or interested
            except Exception as error:
                self.failed = True
                self.issues.append('observer callback failed: ' + type(error).__name__ + ': ' + str(error))
            except BaseException:
                self.interrupted = True
                raise
        return interested and self.active

    def add_code(self, code, name):
        """Observe one more code object (a module imported later) with local events only."""
        self.codes[id(code)] = (code, name)
        if self.active:
            _HUB.wanted.add(id(code))
            _HUB.wanted_lines.add(code.co_firstlineno)
            if _HUB.tool is not None:
                _HUB.local(code)

    def __enter__(self):
        self.ambient = sys.gettrace()
        _HUB.add(self)
        return self.events

    def __exit__(self, *error):
        expected = _HUB.trace if not hasattr(sys, 'monitoring') else self.ambient
        if self.active and sys.gettrace() is not expected and not (
                self.interrupted and not hasattr(sys, 'monitoring') and sys.gettrace() is None):
            self.issues.append('trace hook changed during anchor observation')
        _HUB.remove(self)
        self.runtime.issues.extend(self.issues)
        self.frames.clear()
        self.pending.clear()

_HUB = _ObserverHub()


class HandlerReach(_Record):
    """Observe handler bodies and edited function entries in ordinary tests, without collecting their calls."""

    def __init__(self, runtime):
        super().__init__(runtime, (), None, None, False, (), True, events=[])
        self.bindings, self.hits = {}, {}
        self.monitors = {}
        self.entries, self.seen, self.edit_error = {}, set(), ''
        self._scope = ContextVar('flowguard_handler_test', default=None)
        self._current = None
        self._process = os.getpid()

    def __enter__(self):
        if hasattr(sys, 'monitoring'):
            _HUB.add(self)
        return self

    def __exit__(self, *error):
        try:
            _HUB.remove(self)
        except (RuntimeError, ValueError, OSError) as failure:
            self.hits.clear()
            self.issues.append(f'cannot stop handler observation: {failure}')

    def bind_entries(self, module, filename, file, edits):
        """Match the actual compiled definition, including nested scopes and same-name accessors."""
        if not self.active:
            return
        wanted = {(filename, name) for name, _ in edits}
        missing = set(edits)
        try:
            for code in module_codes(module, wanted, exact_types=True, declared_only=True):
                site = code.co_qualname.replace('.<locals>.', '.'), code.co_firstlineno
                if site in edits:
                    missing.discard(site)
                    if id(code) not in self.entries:
                        _HUB.local(code, entry=True)
                        self.entries[id(code)] = code, edits[site]
        except (RuntimeError, ValueError, OSError) as error:
            self.edit_error = f'cannot observe edited functions in {file}: {error}'
            return
        if missing:
            self.edit_error = f'cannot identify edited functions in {file}'

    def entered(self, label):
        if _PRIVATE.get() or self._current is None or label in self.seen:
            return
        if self.current_test():
            self.seen.add(label)
        else:
            self.edit_error = f'cannot attribute {label} to the active test'

    def check_events(self, code, current):
        if id(code) in self.monitors and self.monitors[id(code)] != current and not self.issues:
            self.issues.append(f'another tool changed observation of {code.co_qualname}')

    def bind(self, code, sites):
        """Bind all sites of one verified code object once. A match expression may be
        evaluated even when the handler is skipped. Only a position inside its body counts."""
        if not self.active or id(code) in self.bindings:
            return
        # CPython reports a position per two-byte code unit, including inline caches.
        # Disassembly would needlessly format the project's constants and can even fail.
        positions = [(2 * unit, (line, col)) for unit, (line, _, col, _) in enumerate(code.co_positions())
                     if line is not None and col is not None]
        targets = {}
        for key, line, body_at in sites:
            if body_at:
                start, end = tuple(body_at[:2]), tuple(body_at[2:])
                # A finally block may have distinct copies for normal and exceptional exits.
                inside = False
                for offset, position in positions:
                    current = start <= position < end
                    if current and not inside:
                        targets.setdefault(offset, set()).add((key, line))
                    inside = current
        self.bindings[id(code)] = code, targets
        if not targets:
            return
        try:
            _HUB.local(code, reach=self)
        except (RuntimeError, ValueError, OSError) as error:
            targets.clear()
            self.issues.append(f'cannot observe handlers in {code.co_qualname}: {error}')
            return
        for group in targets.values():
            for site in group:
                self.hits.setdefault(site, set())

    @contextmanager
    def test(self, nodeid):
        previous = self._current
        self._current = (nodeid, threading.get_ident())
        token = self._scope.set(self._current)
        try:
            yield
        finally:
            self._scope.reset(token)
            self._current = previous

    def current_test(self):
        # A context copied by an earlier test may survive that test's teardown.
        active = self._current
        if (active is not None and active[0] and self._scope.get() is active and not _PRIVATE.get()
                and active[1] == threading.get_ident() and self._process == os.getpid()):
            return active[0]

    def hit(self, sites):
        if nodeid := self.current_test():
            for site in sites:
                self.hits[site].add(nodeid)


@dataclass
class Patch:
    function: object
    code: object
    defaults: tuple | None
    kwdefaults: dict | None
    node: object
    source: str
    dependencies: tuple = ()

    def callable(self):
        def call(*args, **kwargs):
            result = sealed(self.source, self.node.name, list(args), kwargs)
            if result['status'] == 'unavailable':
                raise Refused(result['reason'])
            if result['status'] == 'raised':
                error = result['error']
                raise getattr(builtins, error['type'], ValueError)(error['message'])
            return _decoded(result['value'])
        return call



class Runtime:
    def __init__(self, root, baseline='HEAD', *, previous=None, proof=None):
        self.root, self.baseline, self.previous = Path(root).resolve(), baseline, previous
        self.proof = proof
        self._baseline_error = ''
        if previous is None:
            from flowguard.map.common import git_run
            try:
                found = git_run(self.root, 'rev-parse', '--verify', baseline + '^{commit}', allowed=(0, 128))
                self.baseline = found.stdout.decode().strip() if not found.returncode else None
                self._baseline_error = '' if self.baseline else 'baseline is unavailable'
            except (MapError, TypeError) as error:
                self.baseline, self._baseline_error = None, str(error)
        self.readings, self.issues, self.events = [], [], []
        self.patches, self.constants, self.unavailable, self.current_constants = {}, {}, {}, {}
        self._sources, self._trees, self._imported, self._projects = {}, {}, {}, {}
        self._interceptions, self._scopes = {}, {}
        self._blobs = {}            # baseline bytes `read_ahead` read for `_source`, which decodes them on first use
        self._texts, self._exported, self._loaded = {}, {}, {}     # project modules the sealed environment reads
        self._renames = None        # {path now: path at the baseline} of the files this change moved (`baseline_place`)
        self._seen, self._test, self.ran, self.seconds = {}, '', set(), 0.0
        self._refused = {}          # {function: the readings of its calls whose arguments are no JSON data}
        self.observation_seconds = {}  # string sites only; timing keeps no observed function or value alive
        self.outcomes = {}          # each ordinary test's phases that did not pass: [(when, outcome, error)]

    @property
    def test(self):
        """The ordinary test whose calls are recorded now; `ran` keeps every test that was current."""
        return self._test

    @test.setter
    def test(self, nodeid):
        self._test = nodeid
        self.ran.add(nodeid)

    def outcome(self, nodeid, when, outcome, excinfo=None):
        """One phase of an ordinary test's run that did not pass (`when`: setup, call or teardown)."""
        self.outcomes.setdefault(nodeid, []).append((when, outcome, excinfo.value if excinfo is not None else None))

    def imports(self, file, module, old=False):
        """How the sealed environment finds a project module that `file` (module `module`) imports: by the
        import root that gives `file` its module name, as the map resolves a project import, and only a
        project source file (never an installed package, a link out of the project or an environment). A
        package's `__init__.py` wins over a module file of the same name, as in Python. The baseline source
        when `old`. Each answer is a `_Module`; None when no project file has the name."""
        parts = list(Path(file).with_suffix('').parts)
        own = module.split('.') if module else []
        package = bool(parts) and parts[-1] == '__init__'
        if package:
            parts.pop()
        if not own or parts[len(parts) - len(own):] != own:
            if self.proof is not None:
                self.proof.complete = False
            return lambda name, level: None          # the name does not follow the path: no import root
        prefix = parts[:len(parts) - len(own)]
        def find(name, level, *, missing=False):
            if level:
                base = own if package else own[:-1]
                if level - 1 > len(base):
                    return None
                name = '.'.join([*base[:len(base) - level + 1], *([name] if name else [])])
            if not name:
                return None
            for candidate in (Path(*prefix, *name.split('.'), '__init__.py'), Path(*prefix, *name.split('.')).with_suffix('.py')):
                relative = candidate.as_posix()
                version = False if missing else old
                if self._project_file(str(self.root / relative)) and self._text(relative, version) is not None:
                    return _Module(self, relative, name, old)
            return None
        find.origin = file, old
        find.proof = self.proof
        if old:
            find.missing = lambda name, level: find(name, level, missing=True)
        return find

    def _text(self, file, old):
        """A project source as Python reads it (PEP 263), once per runtime; the baseline blob when `old`;
        None when there is no such file."""
        if old:
            text = self._source(file)
        elif (file, old) not in self._texts:
            path = self.root / file
            text = self._texts[file, old] = read_source(path) if path.is_file() else None
        else:
            text = self._texts[file, old]
        if self.proof is not None and (old, file) not in self.proof.files:
            self.proof.files[old, file] = self.proof.digest(text)
        return text

    def _tree(self, file, old):
        where = ' at the baseline' if old else ''
        try:
            return self._parsed(self._text(file, old), file)
        except SyntaxError as error:    # its own words: str() names the file differently on Windows
            raise Refused(f'{file} does not parse{where}: {error.msg} (line {error.lineno})') from None
        except ValueError as error:     # a null byte on Python 3.11
            raise Refused(f'{file} does not parse{where}: {error}') from None

    def _literals(self, file, old):
        """{name: value} of the literal constants a project module gives another module's sealed def: assigned
        once at its top level to an immutable literal or one that folds (`_Fold`), never rebound and never `global`
        in a function (`_scope` of an imported module). Read from its source once per runtime."""
        if (file, old) not in self._exported:
            env, _, _, _, literals = _scope(self._tree(file, old), imported=True)
            values = {name: env[name].folded() if type(env[name]) is _Fold else (env[name], '') for name in literals}
            self._exported[file, old] = {name: value for name, (value, why) in values.items()
                                         if not name.startswith('_') and not why and _immutable(value)}
        return self._exported[file, old]

    def _loading(self, file, module, old):
        """Why loading project module `module` (source `file`) could change a value its source assigns, or ''.
        Each package above it, the module itself and every project module these import load first, and none
        may call a function, run a decorator or write an attribute or item while it loads (`_loads`). Each
        source is read once, and the answer is kept, for this runtime. What runs later, outside these modules
        (the importing file's own top level, the program's setup, a test's monkeypatch), can still write a
        module attribute, as it can a same-file constant: the comparison reads the source's value."""
        if (file, old) not in self._loaded:
            reason, todo, seen = '', [(file, module)], {file}
            while todo and not reason:
                current, name = todo.pop()
                tree = self._tree(current, old)
                where = _loads(tree)
                reason = current + ':' + where + ' when the module loads' if where else ''
                find = self.imports(current, name, old)
                targets = [('.'.join(name.split('.')[:depth]), 0) for depth in range(1, name.count('.') + 1)]
                for node in _loaded_imports(tree):
                    if isinstance(node, ast.Import):
                        targets += [('.'.join(a.name.split('.')[:depth]), 0) for a in node.names
                                    for depth in range(1, a.name.count('.') + 2)]
                    else:
                        base = node.module or ''
                        targets += [(base, node.level), *((base + '.' + a.name if base else a.name, node.level)
                                                          for a in node.names if a.name != '*')]
                        targets += [('.'.join(base.split('.')[:depth]), node.level) for depth in range(1, base.count('.') + 1)]
                for target in targets:
                    found = find(*target)
                    if found is not None and found.file not in seen:
                        seen.add(found.file)
                        todo.append((found.file, found.name))
            self._loaded[file, old] = reason
        return self._loaded[file, old]

    def baseline_place(self, file, module):
        """(path, module name) a project file had at the baseline: its old path and the module name that path has
        under the same import root when this change moved it (`git_renames`, read once per runtime), else its own.
        A runtime given its `previous` sources reads no renames."""
        if self._renames is None:
            from flowguard.map.common import git_renames
            self._renames = git_renames(self.root, self.baseline) if self.previous is None and self.baseline else {}
        old = self._renames.get(file)
        return (old, _module_at(old, file, module)) if old else (file, module)

    def _input(self, function, historical=False):
        """(fn, file, module, source) of a function's source: its file now, or (`historical`) its baseline version,
        which a file this change moved has at its old path, with that path's module name (`baseline_place`), so the
        imports of the baseline source resolve as they did there."""
        fn = sites.unwrap(function)
        file, module = Path(inspect.getsourcefile(fn)).resolve().relative_to(self.root).as_posix(), fn.__module__
        if historical:
            file, module = self.baseline_place(file, module)
        source = self._source(file) if historical else (self.root / file).read_text(encoding='utf-8-sig')
        if source is None:
            raise ValueError('function has no baseline source')
        return fn, file, module, source

    def full(self, function):
        """Twenty distinct encoded inputs of the function are recorded: its hook comes off."""
        return len(self._seen.get(sites.unwrap(function), ())) >= 20

    def _prepared_scope(self, file, module, source, historical):
        # Python hashes the source text once and still checks equality on a
        # cache hit, so differing source with a colliding hash cannot be reused.
        key = file, module, historical, source
        if key not in self._scopes:
            self._scopes[key] = _scope(self._parsed(source, file), self.imports(file, module, historical))
        return self._scopes[key]

    def evaluate_sealed(self, file, module, source, qual, args, kwargs, *, historical=False):
        """Evaluate the function in a fresh copy of the cached source scope."""
        return sealed(source, qual, args, kwargs, self.imports(file, module, historical),
                      prepared=lambda: self._prepared_scope(file, module, source, historical))

    def safety(self, function, arguments=None, seen=None, *, historical=False, node=None, reads=None):
        """Compatibility qualification for explicit callers; ordinary hooks never use it."""
        owner = self if historical else (_HISTORICAL.get() or self)
        try:
            old = historical or _HISTORICAL.get() is not None
            fn, file, module, source = owner._input(function, historical=old)
            _closed(source, fn.__qualname__, owner.imports(file, module, old))
            if arguments is not None:
                _json(dict(arguments))
            return ''
        except (Refused, ValueError, TypeError, OSError) as error:
            return str(error)

    def guarded(self, fn, bound, *, current=False):
        owner = _HISTORICAL.get()
        try:
            if current and owner is None:
                return _value(fn, bound), ''
            historical = owner is not None
            owner = owner or self
            function, file, module, source = owner._input(fn, historical=historical)
            answer = sealed(source, function.__qualname__, list(bound.args), dict(bound.kwargs),
                            owner.imports(file, module, historical))
        except (Refused, ValueError, TypeError, OSError) as error:
            return None, str(error)
        if answer['status'] == 'unavailable':
            return None, answer['reason']
        if answer['status'] == 'raised':
            error = answer['error']
            return cells.Raised(getattr(builtins, error['type'], ValueError)(error['message'])), ''
        return _decoded(answer['value']), ''

    def field_values(self, original, bound, fields, line, reading):
        """Explicit fields use the same closed engine; opaque context stays unavailable."""
        try:
            fn, file, module, source = self._input(original)
            parameters = ', '.join(inspect.signature(fn, follow_wrapped=False).parameters)
            values = {}
            for name, expression in fields:
                body = source + f'\ndef _flowguard_field({parameters}):\n    return ({expression})\n'
                answer = sealed(body, '_flowguard_field', list(bound.args), dict(bound.kwargs), self.imports(file, module))
                if answer['status'] != 'ok':
                    reading.field_reasons.append('field ' + name + ': ' + answer.get('reason', str(answer.get('error'))))
                    return
                values[name] = _decoded(answer['value'])
            reading.fields = values
        except (OSError, ValueError, TypeError) as error:
            reading.field_reasons.append(str(error))

    def _time_observation(self, site, started):
        elapsed = _PERF() - started
        self.seconds += elapsed
        self.observation_seconds[site] = self.observation_seconds.get(site, 0.0) + elapsed

    def observe(self, original, bound, *, owner=None, name='', axes=None, private=False, fields=(), line=0, recorded=None,
                named=False, retain_actual=True):
        started = _PERF()
        function = sites.unwrap(owner or original)
        if (_PRIVATE.get() and not private) or function in _OBSERVING.get() \
                or (not private and not named and len(self._seen.get(function, ())) >= 20):
            return original(*bound.args, **bound.kwargs)
        bound.apply_defaults()
        receiver = _receiver(function, bound.arguments)
        try:    # the call's arguments decide args and kwargs; a method call is looked up without its receiver
            key, reason = _json({k: v for k, v in bound.arguments.items() if k != receiver},
                                context='' if retain_actual else 'arguments'), ''
        except (Refused, ValueError, TypeError, RecursionError) as error:
            key, reason = None, str(error)
        seen = self._seen.setdefault(function, {}) if not private else None
        if seen is not None and key is not None and key in seen and not named:
            # This encoded input was recorded before (design 4.5): one encode and one lookup, no reading.
            reading = seen[key]
            reading.tests.add(self.test)
            self._time_observation(reading.target, started)
            return original(*bound.args, **bound.kwargs)
        # A call that cannot be encoded cannot be looked up again, and it is no distinct input: it never takes the hook
        # off. Twenty such calls of a function keep a reading each, and a later one joins the last (`_refused_again`).
        refused = self._refused.setdefault(function, []) if seen is not None and key is None and not named else None
        if refused is not None and len(refused) >= 20:
            return self._refused_again(refused[-1], original, bound, started, retain_actual)
        token = _PRIVATE.set(True)
        observing = _OBSERVING.set(_OBSERVING.get() | {function})
        reading = Reading(name or function.__qualname__, function.__module__ + ':' + function.__qualname__,
                          test=self.test, baseline=self.baseline or '', tests={self.test})
        if retain_actual:
            reading.actual_inputs = dict(bound.arguments)
        if key is None or receiver is not None:
            receiver_reason = 'not JSON data' if retain_actual else 'a method: its receiver is not JSON data'
            reading.reasons.append(reason or receiver_reason)
            reading.unrecorded_arguments = key is None and receiver is None
        else:
            reading.sample = dict(args=json.loads(_json(list(bound.args))), kwargs=json.loads(_json(dict(bound.kwargs))),
                                  inputs=json.loads(key))
        if refused is not None:
            refused.append(reading)
        elif seen is not None and key is not None:
            seen[key] = reading
        if fields:
            self.field_values(original, bound, fields, line, reading)
        reading.index = len(self.readings)
        self.readings.append(reading)
        _OBSERVING.reset(observing)
        _PRIVATE.reset(token)
        self._time_observation(reading.target, started)
        try:
            value = original(*bound.args, **bound.kwargs)
        except BaseException as error:
            started = _PERF()
            if retain_actual:
                reading.actual = (dict(bound.arguments), cells.Raised(error))
            else:
                reading.reasons.append('original call raised ' + _type_name(error))
            self._record(reading, recorded, raised=True)
            self._time_observation(reading.target, started)
            raise
        started = _PERF()
        if retain_actual:
            reading.actual = (dict(bound.arguments), value)
        self._record(reading, recorded, value, retain_actual=retain_actual)
        self._time_observation(reading.target, started)
        return value

    def _refused_again(self, reading, original, bound, started, retain_actual):
        """A call whose arguments are no JSON data after twenty such calls of its function: it joins the last one's
        `reading` with its test, one more of the `calls` it stands for, and when it raised or gave a result that is no
        JSON data, its arguments are no longer the only refusal of that reading."""
        reading.calls += 1
        reading.tests.add(self.test)
        self._time_observation(reading.target, started)
        try:
            value = original(*bound.args, **bound.kwargs)
        except BaseException as error:
            if not retain_actual and (said := 'original call raised ' + _type_name(error)) not in reading.reasons:
                reading.reasons.append(said)
            self._record(reading, None, raised=True)
            raise
        if reading.unrecorded_arguments:
            started = _PERF()
            self._record(reading, None, value, retain_actual=retain_actual)
            self._time_observation(reading.target, started)
        return value

    def _record(self, reading, recorded, value=None, *, raised=False, retain_actual=True):
        if raised:
            reading.unrecorded_arguments = False
        else:
            try:
                reading.json_result = _checked(value, frozenset(), context='' if retain_actual else 'result')
            except (Refused, ValueError, TypeError, RecursionError) as error:
                reading.sample = None
                reading.unrecorded_arguments = False
                reading.reasons.append(str(error))
        if recorded is not None:
            recorded(reading)

    @contextmanager
    def hook(self, function, *, name='', axes=None, private=False, fields=(), line=0, recorded=None, named=False,
             retain_actual=True):
        """Record the real calls of `function` while the hook is open. `named`: the test running now is the
        one a calibrated anchor names, whose calls are recorded even after 20 distinct inputs. Ordinary
        comparison needs only the detached JSON samples and refusal reasons (`retain_actual=False`)."""
        function = sites.unwrap(function)
        if not private and not named and self.full(function):
            yield function
            return
        def callback(original, bound):
            return self.observe(original, bound, owner=function, name=name, axes=axes,
                                private=private, fields=fields, line=line, recorded=recorded, named=named,
                                retain_actual=retain_actual)
        callback.__flowguard_transport__ = (type(self).observe.__code__, type(self)._refused_again.__code__)
        with sites.intercepted(function, callback, keep=lambda: private or named or not self.full(function),
                               prepared=self._interceptions) as original:
            yield original

    @staticmethod
    def observer_issues():
        return [issue for record in _HUB.records for issue in record.issues]

    def record(self, codes=(), *, predicate=None, callback=None, private=False, ignored=(), entry_only=False, events=None):
        return _Record(self, codes, predicate, callback, private, ignored, entry_only, events)

    def axes(self, function, bound, explicit=None):
        return {name: list(values) for name, values in (explicit or {}).items()}

    def register(self, function):
        fn = sites.unwrap(function)
        if fn not in self.patches:
            try:
                _, file, module, source = self._input(fn, historical=True)
                compiled = _closed(source, fn.__qualname__, self.imports(file, module, True))
                self.patches[fn] = Patch(fn, compiled.__code__, compiled.__defaults__, compiled.__kwdefaults__,
                                         dict(_functions(ast.parse(source)))[fn.__qualname__], source)
            except (Refused, ValueError, TypeError, OSError) as error:
                self.unavailable[fn] = str(error)
        return self.patches.get(fn)

    @contextmanager
    def old_code(self):
        token = _HISTORICAL.set(self)
        try:
            yield
        finally:
            _HISTORICAL.reset(token)


    def read_ahead(self, files):
        """Read the baseline bytes of the `files` that `_source` will read, in one batch (`git_blobs`) in place of
        three Git runs each; `_source` decodes each when it first reads it, and reads a file the batch left out
        alone, failing there as before."""
        if self._baseline_error or self.previous is not None:
            return
        from flowguard.map.common import git_blobs
        self._blobs.update(git_blobs(self.root, self.baseline, [file for file in files
                                                                  if file not in self._sources and file not in self._blobs]))

    def _source(self, file):
        if self._baseline_error:
            raise MapError(self._baseline_error)
        if file not in self._sources:
            if self.previous is not None:
                self._sources[file] = self.previous.get(file)
            else:
                from flowguard.map.common import git_blob
                raw = self._blobs.pop(file) if file in self._blobs else git_blob(self.root, self.baseline, file)
                self._sources[file] = raw.decode('utf-8-sig') if raw is not None else None
        return self._sources[file]

    def _constants(self, tree, module, seen=None, *, historical=True, reasons=None):
        """{name: value} of a module's top-level constants as `_literal` computes them from its source, in source
        order, and of the inert constants its `from` imports bind. `reasons` (a dict) receives, for each name an
        assignment binds to no such value, why: the error `_literal` or the constructor it calls raises."""
        seen = set() if seen is None else seen
        if module in seen:
            return {}
        seen = seen | {module}
        constants = {}
        for statement in tree.body:
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target] \
                if isinstance(statement, ast.AnnAssign) else []
            names = [target.id for target in targets if isinstance(target, ast.Name)]
            if targets and statement.value is not None:
                try:
                    value = _literal(statement.value, constants)
                except (ValueError, TypeError, SyntaxError, ArithmeticError) as error:
                    for name in names:
                        constants.pop(name, None)
                        if reasons is not None:
                            reasons[name] = str(error) or type(error).__name__
                else:
                    constants.update((name, value) for name in names)
            elif isinstance(statement, ast.ImportFrom):
                package_owner = sys.modules.get(module)
                package = vars(package_owner).get('__package__', '') if type(package_owner) is types.ModuleType else ''
                name = importlib.util.resolve_name('.' * statement.level + (statement.module or ''), package)
                imported = sys.modules.get(name)
                file = vars(imported).get('__file__') if type(imported) is types.ModuleType else None
                if name == 'decimal':
                    previous = {'Decimal': Decimal}
                elif name == 'datetime':
                    previous = {'date': date, 'datetime': datetime, 'timedelta': timedelta}
                elif file and self._project_file(file):
                    relative = Path(file).resolve().relative_to(self.root).as_posix()
                    source = self._source(relative) if historical else (self.root / relative).read_text(encoding='utf-8-sig')
                    previous = self._module_constants(source, name, seen, historical) if source is not None else {}
                else:
                    previous = {}
                for alias in statement.names:
                    if alias.name in previous:
                        constants[alias.asname or alias.name] = previous[alias.name]
            elif isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                constants.pop(statement.name, None)
            else:
                for part in ast.walk(statement):
                    if isinstance(part, ast.Name) and isinstance(part.ctx, (ast.Store, ast.Del)):
                        constants.pop(part.id, None)  # conditional/dynamic binding is unknown
        return constants

    def _parsed(self, source, filename='<unknown>'):
        """ast.parse(source, filename), once per runtime: callers only read the tree."""
        key = source, filename
        if key not in self._trees:
            self._trees[key] = ast.parse(source, filename)
        return self._trees[key]

    def _module_constants(self, source, module, seen, historical):
        """_constants of a module's source. The same source, module, import path and the same loaded
        modules behind its `from` imports give the same constants, so each is read once per runtime
        (registering every function of a module read it and all its imports' sources again). A copy is
        returned: the values become old constants that a replay puts back into module namespaces."""
        tree = self._parsed(source)
        package_owner = sys.modules.get(module)
        package = vars(package_owner).get('__package__', '') if type(package_owner) is types.ModuleType else ''
        loaded = []
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom):
                name = importlib.util.resolve_name('.' * statement.level + (statement.module or ''), package)
                imported = sys.modules.get(name)
                loaded.append((name, vars(imported).get('__file__') if type(imported) is types.ModuleType else None))
        key = source, module, frozenset(seen), historical, package, tuple(loaded)
        if key not in self._imported:
            self._imported[key] = self._constants(tree, module, seen, historical=historical)
        return copy.deepcopy(self._imported[key])

    def _project_file(self, file):
        """project_code, once per file for this runtime (its callers ask for every name a function reads)."""
        if file not in self._projects:
            from flowguard.structure.paths import project_code
            self._projects[file] = project_code(file, self.root)
        owned = self._projects[file]
        if self.proof is not None:
            path = Path(file)
            if path.is_relative_to(self.root):
                self.proof.paths[path.relative_to(self.root).as_posix()] = owned
            else:
                self.proof.complete = False
        return owned
