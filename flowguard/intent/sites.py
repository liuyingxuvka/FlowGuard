"""Resolve project functions and record calls through hooks compiled from their verified source."""
from __future__ import annotations

import __future__
import ast
import importlib
import inspect
import linecache
import sys
import types
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock

from . import imports

# Function code and the metadata needed to interpret it are shared across contexts.
_INSTALL_LOCK = Lock()
_INSTALLED = {}
_TRANSPORT = {}


def is_transport(code):
    return id(code) in _TRANSPORT


def source_caller(frame):
    """The actual caller with only this runtime's exact transport frames removed."""
    parent = frame.f_back
    while parent is not None and is_transport(parent.f_code):
        parent = parent.f_back
    return parent


def installed_replacement(code):
    with _INSTALL_LOCK:
        return any(fn.__code__ is code and code is not original
                   for fn, (original, _) in _INSTALLED.items())


@contextmanager
def transport(codes):
    entries = {id(code): code for code in codes if code is not None}
    with _INSTALL_LOCK:
        for key, code in entries.items():
            _, count = _TRANSPORT.get(key, (code, 0))
            _TRANSPORT[key] = code, count + 1
    try:
        yield
    finally:
        with _INSTALL_LOCK:
            for key, code in entries.items():
                _, count = _TRANSPORT[key]
                if count == 1:
                    del _TRANSPORT[key]
                else:
                    _TRANSPORT[key] = code, count - 1


class NotMutable(Exception):
    pass


class TraceConflict(NotMutable):
    """A project owns its live code. Report the observation gap even on unchanged agreements."""


def resolve(target: str):
    module, _, qual = target.partition(":")
    return _member(importlib.import_module(module), qual)


def _member(obj, qual):
    for part in qual.split("."):
        owner = obj
        obj = vars(owner).get(part, getattr(owner, part)) if isinstance(owner, type) else getattr(owner, part)
        if isinstance(obj, classmethod):
            obj = getattr(owner, part)
        elif isinstance(obj, staticmethod):
            obj = obj.__func__
        elif isinstance(obj, property):
            obj = obj.fget
    return obj


def resolve_loaded(target: str):
    """Resolve a calibration target without importing it ahead of its test fixtures."""
    module, _, qual = target.partition(':')
    if module not in sys.modules:
        raise NotMutable('calibration target was not imported by test collection/setup')
    return _member(sys.modules[module], qual)


def unwrap(fn):
    """The function whose code runs: decorators unwrapped, a bound method's function, a class's __init__."""
    if isinstance(fn, type):
        fn = fn.__init__
    fn = inspect.unwrap(fn)
    return fn.__func__ if inspect.ismethod(fn) else fn


def code_key(code) -> tuple:
    return (code.co_filename, code.co_firstlineno)


class _Read(list):
    """Lines given to inspect.getblock, counting how many its tokenizer takes and whether it asked past the last."""
    taken, ended = 0, False

    def __iter__(self):
        for line in list.__iter__(self):
            self.taken += 1
            yield line
        self.ended = True


_BLOCKS = {}
_INSPECT = inspect.getsource, inspect.getsourcelines, inspect.unwrap, inspect.findsource, inspect.getblock


def _source(fn):
    """inspect.getsource(fn), the steps of inspect.getsourcelines for a function: findsource, then getblock. Every
    test's call hooks tokenize the same few functions, so a block is reused while the lines its tokenizer took are
    the same, and the file still ends there if it took them all; any other text is tokenized again. The tokenizer
    reports no warnings; each actual compilation still parses the source and reports its warnings.
    Anything but a plain function without __wrapped__ (which getsource would unwrap to itself) is getsource's alone,
    so an object that only claims to be a function is read exactly as getsource reads it, and so is every function
    while a test has replaced one of the inspect functions this path stands for or skips."""
    if type(fn) is not types.FunctionType or hasattr(fn, '__wrapped__') or \
            (inspect.getsource, inspect.getsourcelines, inspect.unwrap, inspect.findsource, inspect.getblock) != _INSPECT:
        return inspect.getsource(fn)
    lines, lnum = inspect.findsource(fn)
    rest, key = lines[lnum:], (fn.__code__.co_filename, lnum)
    if key in _BLOCKS:
        taken, ended, block = _BLOCKS[key]
        if (len(rest) == len(taken) if ended else len(rest) >= len(taken)) and tuple(rest[:len(taken)]) == taken:
            return ''.join(block)
    read = _Read(rest)
    block = inspect.getblock(read)
    if read.taken >= len(block):    # a getblock that took its lines another way is not kept
        _BLOCKS[key] = tuple(rest[:read.taken]), read.ended, block
    return ''.join(block)


def _imported(fn):
    """NotMutable when the file of fn's code holds other bytes than when FlowGuard's import finder loaded it: a file
    saved during the run (by another agent, or a test) can hold another function at the code's lines, or none."""
    code = fn.__code__
    if imports.changed_since_import(fn.__module__, code.co_filename):
        raise NotMutable(f'source of {imports.project_path(code.co_filename)} changed on disk after import')


def _elsewhere(fn):
    code = fn.__code__
    return NotMutable(f'source of {imports.project_path(code.co_filename)} no longer holds {fn.__qualname__} '
                      f'at line {code.co_firstlineno}')


def _parse(fn):
    """The parse of fn's own text, from which its call hook is compiled. A file saved after its
    import can hold other text at fn's lines (inspect.findsource then reads the nearest def above inserted lines, or
    fails), so the text counts as fn's only while the file holds the bytes FlowGuard's import finder loaded (checked
    before and after the read, and when the read fails), starts at the line fn's code starts at (its first
    decorator's) and defines fn's code name. The last two also guard a module another loader read: its bytes were
    not recorded."""
    _imported(fn)
    code = fn.__code__
    try:
        text = _source(fn)
        lines = linecache.getlines(code.co_filename, fn.__globals__)
        if not 0 < code.co_firstlineno <= len(lines) or not text.startswith(lines[code.co_firstlineno - 1]):
            raise _elsewhere(fn)
        # Removing indentation also rewrites multiline string contents, even blank
        # lines inside a module-level literal. Parse the exact block in its own columns.
        if text.startswith((' ', '\t', '\f')):
            tree = ast.parse('if True:\n' + text)
            tree.body = tree.body[0].body
            ast.increment_lineno(tree, -1)
        else:
            tree = ast.parse(text)
    except (OSError, SyntaxError):
        _imported(fn)       # the file was saved while it was read
        raise
    _imported(fn)
    fdef = tree.body[0]
    defined = isinstance(fdef, (ast.FunctionDef, ast.AsyncFunctionDef))
    if not defined and code.co_name == '<lambda>':
        raise NotMutable("not a function definition")
    if not defined or fdef.name != code.co_name:
        raise _elsewhere(fn)
    return tree, fdef


def _hook_code(tree, source):
    # Read the inner code without evaluating defaults, annotations or imports.
    flags = source.co_flags & __future__.annotations.compiler_flag
    module = compile(tree, source.co_filename, 'exec', flags=flags, dont_inherit=True)
    code = next(item for item in module.co_consts if isinstance(item, types.CodeType))
    if getattr(tree.body[0], 'type_params', ()):
        # Python 3.12+ wraps a generic function in a scope that builds its type parameters.
        code = next(item for item in code.co_consts
                    if isinstance(item, types.CodeType) and item.co_name == source.co_name)
    # A closure-free local function or a method on a generic class can still be nested.
    if source.co_flags & inspect.CO_NESTED:
        code = code.replace(co_flags=code.co_flags | inspect.CO_NESTED)
    return code


def _match_body(tree, fdef, fn, source):
    """A traced call stays in this frame. Never run a body that differs from the live one."""
    fdef.lineno = 1  # the first decorator, when present
    ast.increment_lineno(tree, source.co_firstlineno - 1)
    receivers = {n.func.value.id for n in ast.walk(fdef) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)}
    if receivers:
        # CPython compiles a.method() differently when a is imported. Restore just those
        # symbol flags in the compiler's view. The enclosing module is never executed.
        import symtable
        filename = source.co_filename
        symbols = symtable.symtable(''.join(linecache.getlines(filename, fn.__globals__)), filename, 'exec')
        names = [ast.alias(name=s.get_name()) for s in symbols.get_symbols() if s.is_imported() and s.get_name() in receivers]
        if names:
            tree.body.append(ast.fix_missing_locations(ast.Import(names)))
    if _hook_code(tree, source) != source:
        raise TraceConflict('the live function differs from its source; cannot preserve project tracing')


def _original_constants(code, source):
    # Keep shared literals and the actual code of nested functions (including method qualnames).
    # The guard can introduce True and None. Keyword names for the fallback call come last.
    original = iter(c for c in source.co_consts if c is not True and c is not None)
    constants = tuple(c if c is True or c is None else next(original, c) for c in code.co_consts)
    restored = code.replace(co_consts=constants)
    # Python 3.11 can drop trailing constants from a folded branch when the
    # guard already supplies True. Check every retained slot against the compiler.
    if restored != code:
        raise TraceConflict('the hook cannot preserve the original constants')
    return restored


def _recompile(fn, body, *, verify_body=False):
    """Compile a call hook with the function's signature and original source position."""
    fn = unwrap(fn)
    tree, fdef = _parse(fn)
    if "." in fn.__qualname__ and any(isinstance(n, ast.Attribute) and n.attr.startswith("__")
                                      and not n.attr.endswith("__") for n in ast.walk(fdef)):
        raise NotMutable("private names in a method")
    fdef.decorator_list = []
    fdef.returns = None
    a = fdef.args
    a.defaults, a.kw_defaults = [], [None] * len(a.kwonlyargs)
    for arg in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]:
        arg.annotation = None
    source = installed_origin(fn) or fn.__code__
    if verify_body:
        _match_body(tree, fdef, fn, source)
    body(fdef)
    ast.fix_missing_locations(tree)
    if not verify_body:
        ast.increment_lineno(tree, source.co_firstlineno - 1)
    code = _hook_code(tree, source)
    if code.co_freevars != source.co_freevars:
        raise NotMutable("free variables differ")
    if verify_body:
        code = _original_constants(code, source)
    return code.replace(co_qualname=source.co_qualname)


@contextmanager
def installed(fn, code):
    fn = unwrap(fn)
    with _INSTALL_LOCK:
        previous = fn.__code__
        original, active = _INSTALLED.get(fn, (previous, []))
        scope = _Installation(code, previous)
        fn.__code__ = code
        active.append(scope)
        _INSTALLED[fn] = original, active
    try:
        yield
    finally:
        with _INSTALL_LOCK:
            index = active.index(scope)
            active.pop(index)
            if index == len(active):
                fn.__code__ = scope.previous
            elif active[index].previous is scope.code:
                active[index].previous = scope.previous
            if not active:
                del _INSTALLED[fn]


@dataclass(eq=False)
class _Installation:
    code: types.CodeType
    previous: types.CodeType


def installed_origin(fn, *, follow=True):
    # Every capture asks this of every function it walks.
    if follow and (type(fn) is not types.FunctionType or hasattr(fn, '__wrapped__')):
        fn = unwrap(fn)
    entry = _INSTALLED.get(fn)
    return entry[0] if entry is not None else None


def _interception(fn, guarded):
    free = fn.__code__.co_freevars
    if free == ('__class__',) and 'super' in fn.__code__.co_names:
        raise NotMutable('uses super() (free variable __class__): its calls are not recorded')
    if free:
        raise NotMutable('is a closure over ' + ', '.join(free))
    # Such a call returns a coroutine or a generator, not its result: say which the function is.
    for kind, test in (('an async generator', inspect.isasyncgenfunction), ('async', inspect.iscoroutinefunction),
                       ('a generator', inspect.isgeneratorfunction)):
        if test(fn):
            raise NotMutable(f'is {kind}; its calls are not recorded')
    signature = inspect.signature(fn, follow_wrapped=False)
    if any(p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in signature.parameters.values()):
        raise NotMutable('takes *args or **kwargs')
    original = types.FunctionType(fn.__code__, fn.__globals__, fn.__name__)
    key = '__flowguard_calibration_' + str(id(original))
    while key in fn.__globals__ or key in fn.__code__.co_varnames or key in fn.__code__.co_names:
        key += '_'
    def body(fdef):
        args = [ast.Name(p.name, ast.Load()) for p in signature.parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        keywords = [ast.keyword(p.name, ast.Name(p.name, ast.Load()))
                    for p in signature.parameters.values() if p.kind == p.KEYWORD_ONLY]
        call = ast.Return(ast.Call(ast.Name(key, ast.Load()), args, keywords))
        if not guarded:
            fdef.body = [call]
            return
        # A project can install and restore a trace entirely inside one test. Checking only
        # at test boundaries misses it. No Python helper or extra local in the traced frame.
        guard = ast.parse(f'if {key}.trace.current() is not None and ('
                          f'{key}.trace.current() is not {key}.trace.hub.trace or '
                          f'{key}.trace.hub.previous is not None):\n    {key}.trace.missed = True').body[0]
        source = installed_origin(fn) or fn.__code__
        first = next((line for _, _, line in source.co_lines() if line and line != source.co_firstlineno),
                     source.co_firstlineno)
        for node in ast.walk(guard):
            if hasattr(node, 'lineno'):
                node.lineno = node.end_lineno = first
        doc = [fdef.body.pop(0)] if ast.get_docstring(fdef) is not None else []
        guard.body.extend(fdef.body)
        guard.orelse = [call]
        fdef.body = [*doc, guard]
    return original, signature, key, _recompile(fn, body, verify_body=guarded)


@contextmanager
def intercepted(fn, callback, *, keep=None, prepared=None, trace=None):
    """One mechanical call hook on the same function object, including imported aliases.

    A foreign trace needs the original caller. In that case the checked body runs
    inline and reports an observation gap. Otherwise a clone with the same globals
    and defaults supplies the final return or exception after all finally blocks.
    A session may reuse the compiled transport while its imported source holds.
    """
    fn = unwrap(fn)
    if not isinstance(fn, types.FunctionType):
        raise NotMutable('is not a Python function')
    if trace is not None:
        # The project can retain the code between tests after the hook was cached.
        source = installed_origin(fn) or fn.__code__
        if any(value is source for value in tuple(fn.__globals__.values())):
            raise TraceConflict("the module keeps the function's code object, so its identity must not change")
    fingerprint = None
    if prepared is not None:
        _imported(fn)  # Every test still checks the file against the bytes read at import.
        fingerprint = imports.imported_hash(fn.__code__.co_filename, name=fn.__module__)
    if fingerprint is None:
        original, signature, key, code = _interception(fn, trace is not None)
    else:
        cache_key = fn, id(fn.__code__), fingerprint, trace is not None
        if cache_key not in prepared:
            original, signature, key, code = _interception(fn, trace is not None)
            # The native call has already supplied every parameter, including its current defaults.
            shape = inspect.Signature(inspect.Parameter(p.name, p.kind) for p in signature.parameters.values())
            prepared[cache_key] = original, shape, key, code
        original, signature, key, code = prepared[cache_key]
    original.__defaults__ = fn.__defaults__
    original.__kwdefaults__ = fn.__kwdefaults__
    original.__annotations__ = fn.__annotations__
    absent = object()
    previous = fn.__globals__.get(key, absent)

    def restore_binding():
        if fn.__globals__.get(key) is invoke:
            if previous is absent:
                fn.__globals__.pop(key)
            else:
                fn.__globals__[key] = previous

    def invoke(*args, **kwargs):
        try:
            return callback(original, signature.bind(*args, **kwargs))
        finally:
            if keep is not None and not keep():
                with _INSTALL_LOCK:
                    # A nested hook can call this shim as its original. It
                    # must remain callable until the outer scope closes.
                    if fn.__code__ is code:
                        prior_code = original.__code__
                        fn.__code__ = prior_code
                        for scope in _INSTALLED[fn][1]:
                            if scope.previous is code:
                                scope.previous = prior_code
                        restore_binding()
    invoke.trace = trace
    original.__flowguard_transport__ = (code, invoke.__code__)
    mechanical = (*original.__flowguard_transport__, getattr(callback, '__code__', None),
                  *getattr(callback, '__flowguard_transport__', ()))
    fn.__globals__[key] = invoke
    try:
        with transport(mechanical), installed(fn, code):
            yield original
    finally:
        restore_binding()
        if fingerprint is not None:
            # Reusable code and parameter shape outlive this hook. Its live metadata belongs to this scope.
            original.__defaults__ = None
            original.__kwdefaults__ = None
            original.__annotations__ = {}
