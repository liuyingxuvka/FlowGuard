"""One Map-owned, file-grained dependency identity; unknown inputs are rerun."""
from __future__ import annotations

import ast
import codecs
from functools import cached_property
from importlib.metadata import distributions
import fnmatch
import json
import locale
from pathlib import Path
import site
import sys

from flowguard.map.common import content_digest, read_source
from flowguard.map.requests import offer_path
from .config import pytest_args as _patterns, pytest_configuration
from .sources import RULES, cited, parse


def _digest(text):
    return content_digest(Path('dependencies'), data=text.encode())


def file_digest(path):
    return content_digest(path, source_only=True) if path.is_file() else 'gone'


def _pytest_options(cfg):
    return pytest_configuration(cfg.root)[1]


# pytest's own default; a project's `norecursedirs` replaces it.
NORECURSEDIRS = ['*.egg', '.*', '_darcs', 'build', 'CVS', 'dist', 'node_modules', 'venv', '{arch}']


def matches_pytest(path, patterns):
    """pytest matches a bare pattern against the name, and a path pattern against the full path.
    The same fnmatch_ex semantics apply to python_files and norecursedirs."""
    import os
    for pattern in patterns:
        if os.sep != '/' and os.sep not in pattern:
            pattern = pattern.replace('/', os.sep)
        if os.sep not in pattern:
            if fnmatch.fnmatch(path.name, pattern):
                return True
        elif fnmatch.fnmatch(str(path), pattern if os.path.isabs(pattern) else f'*{os.sep}{pattern}'):
            return True
    return False


def test_roots(cfg, testpaths=None, *, previous_files=None):
    """Resolve pytest's collection roots in the working tree or in the same tree as the earlier options."""
    import glob
    import os
    if testpaths is None:
        testpaths = _patterns(_pytest_options(cfg), 'testpaths', [])
    if not testpaths:
        return [cfg.root]
    if previous_files is not None:
        files = {cfg.root / name for name in previous_files()}
        directories = {folder for f in files for folder in f.parents if folder.is_relative_to(cfg.root)}
    paths = []
    for value in testpaths:
        pattern = Path(os.path.normpath(cfg.root / value))
        folders_only = value.endswith(('/', os.sep)) or pattern.name == '**'
        # A recursive root also lists its children. Pytest visits them under that directory,
        # not as explicitly requested files that bypass python_files.
        if pattern.name == '**':
            pattern = pattern.parent
        if previous_files is None:
            if pattern.is_relative_to(cfg.root) and glob.has_magic(str(pattern.relative_to(cfg.root))):
                matches = glob.iglob(str(pattern.relative_to(cfg.root)), root_dir=cfg.root, recursive=True)
                paths.extend((cfg.root / name).resolve() for name in matches
                             if not folders_only or (cfg.root / name).is_dir())
            elif pattern.is_dir() or not folders_only and pattern.exists():
                paths.append(pattern.resolve())
        elif pattern.is_relative_to(cfg.root):
            parts = pattern.relative_to(cfg.root).parts
            if not glob.has_magic(str(Path(*parts))):
                if pattern in directories or not folders_only and pattern in files:
                    paths.append(pattern)
            else:
                paths.extend(name for name in (directories if folders_only else directories | files)
                             if _root_match(name.relative_to(cfg.root).parts, parts))
    return paths or [cfg.root]


def _root_match(parts, pattern):
    """Match an archived relative path with the same hidden-directory boundary as glob.iglob."""
    if not pattern:
        return not parts
    if pattern[0] == '**':
        return _root_match(parts, pattern[1:]) or bool(parts) and not parts[0].startswith('.') and (
            _root_match(parts[1:], pattern))
    return (bool(parts) and (not parts[0].startswith('.') or pattern[0].startswith('.'))
            and fnmatch.fnmatch(parts[0], pattern[0]) and _root_match(parts[1:], pattern[1:]))


def collection_rules(cfg, *, previous=None, previous_files=None):
    """One pytest configuration for rule links and ambiguous filenames at a given revision."""
    from flowguard.structure.store import UnreadableConfig

    try:
        filename, options = pytest_configuration(cfg.root, previous=previous)
        location = filename or 'pyproject.toml'
        if not isinstance(options, dict):
            raise ValueError(f'{location}: pytest options (ini_options) must be a table')
        for key in ('python_files', 'python_functions', 'python_classes', 'testpaths', 'norecursedirs'):
            if not isinstance(options.get(key, []), (str, list)) or not all(
                    isinstance(item, str) and item for item in _patterns(options, key, [])):
                raise ValueError(f'{location}: pytest {key} needs nonempty string patterns')
    except ValueError as error:
        raise UnreadableConfig(str(error)) from error
    return options, test_scope(cfg, options=options, previous_files=previous_files)


def test_scope(cfg, *, options=None, previous_files=None):
    """pytest's configured default file scope, never production testfile APIs: `testpaths`, `python_files`
    and the folders `norecursedirs` keeps pytest out of (below a testpaths entry, `matches_pytest`)."""
    options = _pytest_options(cfg) if options is None else options
    selected = _patterns(options, 'testpaths', [])
    paths = test_roots(cfg, selected, previous_files=previous_files)
    patterns = _patterns(options, 'python_files', ['test_*.py', '*_test.py'])
    skipped = _patterns(options, 'norecursedirs', NORECURSEDIRS)
    def recursed(path, base):
        return path.is_relative_to(base) and not any(
            matches_pytest(folder, skipped) for folder in path.parents if folder != base and folder.is_relative_to(base))
    def contains(relative, *, include_support=False):
        path = (cfg.root / relative).resolve()
        if not path.is_relative_to(cfg.root) or path.suffix != '.py' or previous_files is None and not path.is_file():
            return False
        # An explicitly selected file bypasses python_files. A helper under a selected directory can be
        # test support for a rule link even when it is not a test pytest will collect.
        matched = matches_pytest(path, patterns)
        return any(path == base or recursed(path, base) and (matched or include_support and base != cfg.root)
                   for base in paths)
    return contains


SENTINEL_FILE = 'tests/test_flowguard_intent.py'      # FlowGuard's own collection test, which init writes


def npm_packages(root):
    """The package.json files `init` serves: the project root's, else those up to two folders down."""
    if (root / 'package.json').is_file():
        return [root / 'package.json']
    return sorted(path for pattern in ('*/package.json', '*/*/package.json') for path in root.glob(pattern)
                  if not any(part == 'node_modules' or part.startswith('.') for part in path.relative_to(root).parts[:-1]))


def _environment(folder):
    """Whether `folder` is a virtual environment as pytest's `_in_venv` reads one: it holds pyvenv.cfg, or conda's
    conda-meta/history. A folder whose files cannot be looked at (no permission to enter it) is left out too: no
    project test in it can be seen here (pytest itself stops with a collection error when it enters one)."""
    try:
        return (folder / 'pyvenv.cfg').is_file() or (folder / 'conda-meta' / 'history').is_file()
    except OSError:
        return True


def own_python_tests(cfg):
    """Whether pytest's default scope (`test_scope`) holds a test file of the project's own, other than
    FlowGuard's sentinel. Folders pytest does not enter (`norecursedirs`, a virtual environment: `_environment`)
    are not read, nor node_modules or a version control folder, whatever the project's norecursedirs says."""
    import os
    options = _pytest_options(cfg)
    scope, skipped = test_scope(cfg, options=options), _patterns(options, 'norecursedirs', NORECURSEDIRS)
    for folder, names, files in os.walk(cfg.root):
        names[:] = [name for name in names if name not in ('node_modules', '__pycache__', '.git', '.hg', '.svn')
                    and not _environment(Path(folder, name))
                    and not matches_pytest(Path(folder, name).resolve(), skipped)]
        for name in files:
            relative = (Path(folder) / name).relative_to(cfg.root).as_posix()
            if name.endswith('.py') and relative != SENTINEL_FILE and scope(relative):
                return True
    return False


def static_only(cfg):
    """A project whose tests npm runs and pytest has none of its own (a TS/JS project): FlowGuard's checks there
    are `check --static` and the npm test it is wired into, never a pytest run."""
    return bool(npm_packages(cfg.root)) and not own_python_tests(cfg)


def test_files(cfg, graph, *, now=None, explicit=None):
    """Potential default or explicitly named Python test files. Never execute imports or fixtures."""
    now = now or Now(cfg, graph)
    options = now.pytest_options
    contains = test_scope(cfg, options=options) if explicit is None else explicit.__contains__
    functions = _patterns(options, 'python_functions', ['test'])
    classes = _patterns(options, 'python_classes', ['Test'])
    def matches(name, patterns):
        return any(name.startswith(pattern) or fnmatch.fnmatchcase(name, pattern) for pattern in patterns)
    def disabled(body):
        return any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == '__test__' for t in n.targets)
                   and isinstance(n.value, ast.Constant) and n.value.value is False for n in body)
    result = set()
    for file, error in graph.con.execute('SELECT path,parse_error FROM file'):
        if not contains(file):
            continue
        if error:
            result.add(file)
            continue
        try:
            body = now.source(file, file_digest(cfg.root / file))[0].body
        except (OSError, SyntaxError):
            result.add(file)
            continue
        if disabled(body):
            continue
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and matches(node.name, functions):
                result.add(file)
            elif isinstance(node, ast.ClassDef) and not disabled(node.body) and (matches(node.name, classes) or node.bases):
                if any(isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and matches(child.name, functions) for child in node.body):
                    result.add(file)
            elif isinstance(node, (ast.Import, ast.ImportFrom)) and options.get('collect_imported_tests', True):
                if any(a.name == '*' or matches(a.asname or a.name.split('.')[-1], [*functions, *classes]) for a in node.names):
                    result.add(file)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(target, ast.Name) and matches(target.id, [*functions, *classes]) for target in targets):
                    result.add(file)
    return result


def project_functions(graph, targets, *, stop=()):
    """The Map's function identities and known project call/read closure."""
    pending, seen, stop = list(targets), set(), set(stop)
    while pending:
        identifier = pending.pop()
        if identifier is None:
            continue
        identifier = graph.canonical(identifier.replace('.<locals>.', '.')) or identifier
        if identifier in seen or identifier in stop:
            continue
        seen.add(identifier)
        node = graph.node(identifier)
        yield identifier, node
        if node:
            pending.extend(edge['dst'] for edge in graph.edges(identifier)
                           if edge['kind'] in {'reads', 'calls'} and edge['prov'] != 'guessed')


def function_fingerprints(graph, targets):
    """Function bodies and their project callees; not an input-closure proof."""
    result = {}
    for identifier, node in project_functions(graph, targets):
        if not node or not node['file']:
            raise ValueError('unmapped project dependency: ' + identifier)
        result.setdefault(node['file'], {})[node['qual']] = node['fp']
    return result


# Builtins whose result depends on their arguments alone; the same names the file closure accepts below.
_PURE = frozenset({'bool', 'int', 'float', 'str', 'len', 'sum', 'min', 'max', 'all', 'any', 'range', 'enumerate',
                   'zip', 'sorted', 'tuple', 'list', 'dict', 'set', 'frozenset', 'abs', 'round'})


def digest(value):
    """One key for a value already reduced to text-stable data (repr of primitives and tuples)."""
    return _digest(repr(value))


def map_stage_keys(change, context):
    """Source cohorts that can affect each static result. Never reuse by changed file alone.

    Keep whole source identities wherever the reader exposes a relevant fact, including the
    facts of intermediate modules. For a file outside a cohort its names, import bindings
    and place in the module search still count. A removed site changes cohort membership.
    The surrounding proof checks the reader, anchors, configuration and Git view.
    """
    from ..map.common import sha256_bytes
    from ..structure import store
    from ..structure.api import _python_assignment_target
    from ..structure.readers.registry import language_for

    graph, paths = change.graph, change.baseline_paths()
    if change.review_families or change.renamed() or change.files != paths:
        return {}
    files = graph.con.execute('SELECT path, module, is_test, parse_error, sha FROM file ORDER BY path').fetchall()
    # Duplicate modules have first/last-row lookup rules. Do not infer their precedence.
    if len({module for _, module, *_ in files}) != len(files):
        return {}
    sources = {path: (sha, path in paths) for path, _, _, _, sha in files}
    if not paths <= sources.keys():
        return {}
    python = {path for path in sources if language_for(path) == 'python'}
    writes, declarations = set(), set()
    bindings = []
    for ident, kind, path in graph.con.execute('SELECT id, kind, file FROM node ORDER BY id'):
        if path in python:
            bindings.append((ident, kind, path))
            if kind in ('const', 'class'):
                declarations.add(path)
                writes.add(path)
        elif path in sources and kind != 'module':
            writes.add(path)  # JS/TS positions may be spelled through a holder or member
    kinds = ('writes', 'assignments.fields', 'assignments.writes', 'field_types', 'collection_fields',
             'exports', 'dependencies', 'anchors', 'facts.imports', 'literals', 'value_sets', 'schema')
    imports = []
    query = (f"SELECT kind,path,data FROM part WHERE kind IN ({','.join('?' for _ in kinds)}) "
             "AND data NOT IN (?,?) ORDER BY kind,path")
    for kind, path, data in graph.con.execute(query, (*kinds, store.pack([]), store.pack({}))):
        if kind in ('facts.imports', 'dependencies'):
            # An alias can cross a bridge that declares no values or writes of its own.
            imports.append((kind, path, sha256_bytes(data)))
            if kind == 'dependencies':
                writes.add(path)
        elif kind == 'literals':
            if path in python:
                declarations.add(path)
        elif kind == 'assignments.fields':
            if path in python and any(_python_assignment_target(name or '') for name in store.unpack(data)):
                writes.add(path)
        elif kind != 'assignments.writes' or path not in python:
            writes.add(path)
            if kind in ('schema', 'value_sets'):
                declarations.add(path)

    # Git can reveal a previously hidden change without another edit. Include
    # removed contributors, even when the current file no longer has such facts.
    for path in paths - (writes & declarations):
        old = change.old_record(path, ('nodes', 'schema', 'value_sets', 'anchors', 'writes', 'assignments',
                                       'exports', 'field_types', 'collection_fields', 'literals', 'dependencies'))
        definitions = old.get('value_sets') or old.get('schema') or any(
            node['kind'] in ('class', 'const') for node in old.get('nodes', ()))
        if definitions or path in python and old.get('literals'):
            declarations.add(path)
        if (definitions or any(old.get(k) for k in ('anchors', 'writes', 'exports', 'field_types', 'collection_fields', 'dependencies'))
                or any(_python_assignment_target(row.get('field') or '') if path in python else row.get('form') == 'member'
                       for row in old.get('assignments', ()))):
            writes.add(path)

    shared = digest((context, graph.roots(), [row[:-1] for row in files], imports))

    def inputs(cohort):
        return [(path, *sources[path]) for path in sorted(cohort)]

    writers = digest((shared, bindings, inputs(writes)))
    result = {'writers': writers, 'owner writes': writers,
              'declarations': digest((shared, inputs(declarations)))}
    # Only share an empty impact across edits. Moves, removals and even a changed
    # condition on a helper call need the ordinary analysis of the current call graph.
    if not paths & writes and not change.moves():
        result['field impact'] = shared
    return result


def _external_providers(path, tops):
    """Check this analysis's filesystem snapshot without consulting or populating process-wide importer caches."""
    if path.is_dir():
        from importlib import machinery
        finder = machinery.FileFinder(str(path),
                                      (machinery.ExtensionFileLoader, machinery.EXTENSION_SUFFIXES),
                                      (machinery.SourceFileLoader, machinery.SOURCE_SUFFIXES),
                                      (machinery.SourcelessFileLoader, machinery.BYTECODE_SUFFIXES))
        return {name for name in tops if finder.find_spec(name) is not None}
    # A Python path can also name a ZIP archive or a subdirectory inside it.
    from zipfile import ZipFile, is_zipfile
    archive = next((p for p in (path, *path.parents) if p.is_file()), None)
    if archive is None or not is_zipfile(archive):
        return set()
    with ZipFile(archive) as package:
        entries = set(package.namelist())
    prefix = path.relative_to(archive)
    suffixes = ('/', '.py', '.pyc', '/__init__.py', '/__init__.pyc')
    return {name for name in tops if any((prefix / name).as_posix() + ext in entries for ext in suffixes)}


class Now:
    def __init__(self, cfg, graph, *, baseline=None, archive=None):
        self.cfg, self.graph, self.memo = cfg, graph, {}
        self.archive = archive
        self.sources = {}
        self.source_inputs = {}
        self._baseline = baseline

    def catalog(self):
        """The working tree's .flowguard/rules.toml and known.toml (`sources.catalog`), read once for the session."""
        if not hasattr(self, '_catalog'):
            from .sources import catalog
            self._catalog = catalog(self.cfg)
        return self._catalog

    def baseline(self):
        """The commit this run compares with: the one it was given, else the task baseline (`cache.session_baseline`)."""
        if self._baseline is None:
            from . import cache
            self._baseline = cache.session_baseline(self.cfg)
        return self._baseline

    def source(self, relative, identity):
        """Rebuildable syntax facts for the current source bytes, never a comparison result."""
        if relative not in self.sources or self.sources[relative][0] != identity:
            tree = ast.parse(read_source(self.cfg.root / relative))
            self.sources[relative] = identity, tree, tuple(ast.walk(tree))
        return self.sources[relative][1:]

    def dependency_syntax(self, relative, identity):
        found = self.source_inputs.get(relative)
        if found is None or found[0] != identity:
            tree, nodes = self.source(relative, identity)
            found = self.source_inputs[relative] = [identity, _source_dependency_facts(tree, relative, nodes)]
        return found[1]

    @cached_property
    def pytest_options(self):
        return _pytest_options(self.cfg)

    @cached_property
    def external_tops(self):
        """Names also available on pytest's external pythonpath. Never import a package to look inside it."""
        from ..structure.paths import project_code

        roots = ((self.cfg.root / name).resolve() for name in _patterns(self.pytest_options, 'pythonpath', []))
        outside = [path for path in roots if path != self.cfg.root and not project_code(str(path), self.cfg.root)]
        if not outside:
            return set()
        tops = {name.partition('.')[0] for name, in self.graph.con.execute('SELECT module FROM file') if name}
        names = {name for name in tops if name.isidentifier()}
        return set().union(*(_external_providers(path, names) for path in outside))

    def __call__(self, key):
        if key not in self.memo:
            kind, _, value = key.partition(':')
            if kind == 'node':
                node = self.graph.node(value)
                digest = node['fp'] if node else 'gone'
            elif kind == 'engine':
                base = Path(__file__).resolve().parents[1]
                locations = list(site.getsitepackages())
                if site.ENABLE_USER_SITE:
                    user = site.getusersitepackages()
                    locations.extend([user] if isinstance(user, str) else user)
                packages = sorted({(item.metadata.get('Name', ''), item.version)
                                   for item in distributions(path=list(dict.fromkeys(locations)))})
                # A C/POSIX locale puts the parent in UTF-8 mode and hands its child C.UTF-8 (PEP 538/540): the
                # two decode alike but differ in utf8_mode, so the effective encoding stands in for that flag.
                flags = tuple((name, getattr(sys.flags, name)) for name in sys.flags.__match_args__ if name != 'utf8_mode')
                context = (str(self.cfg.root), sys.version, repr(flags), codecs.lookup(locale.getpreferredencoding(False)).name,
                           sys.get_int_max_str_digits() if hasattr(sys, 'get_int_max_str_digits') else None)
                digest = _digest('\n'.join(str(path.relative_to(base)) + ':' + file_digest(path)
                                          for path in sorted(base.rglob('*.py'))) + repr(context) + repr(packages))
            elif kind == 'listing':
                listing = '\n'.join(row[0] for row in self.graph.con.execute('SELECT path FROM file ORDER BY path'))
                # A new provider can shadow a previously unambiguous project module without changing any project file.
                if self.external_tops:
                    listing += '\0' + '\0'.join(sorted(self.external_tops))
                digest = _digest(listing)
            elif kind == 'authority':
                from .sources import shared_archive
                if self.archive is None:
                    self.archive = shared_archive(self.cfg.root)
                digest = _digest(repr(self.archive.status(value)))
            elif kind == 'baseline':        # the commit a source was judged with: still the one this run compares with?
                digest = 'compared' if value == self.baseline() else 'other'
            else:
                digest = file_digest(self.cfg.root / value)
            self.memo[key] = digest
        return self.memo[key]


def _literal_paths(tree, relative, modules, nodes):
    """Source-only path expressions; filesystem qualification stays in `_literal_reads`."""
    from flowguard.structure.roots import _path_value
    constructors, namespace, assigned = set(), set(), {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'pathlib':
                    namespace.add(alias.asname or 'pathlib')
                    constructors.add((alias.asname or 'pathlib') + '.Path')
        elif isinstance(node, ast.ImportFrom) and node.module == 'pathlib' and not node.level:
            for alias in node.names:
                if alias.name == 'Path':
                    constructors.add(alias.asname or alias.name)
                    namespace.add(alias.asname or alias.name)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) else []
        for target in targets:
            for part in ast.walk(target):
                if isinstance(part, ast.Name):
                    assigned.setdefault(part.id, []).append(node.value if target is part and isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) else None)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            assigned.setdefault(node.name, []).append(None)
        if isinstance(node, ast.arg):
            assigned.setdefault(node.arg, []).append(None)
    if 'pathlib' in modules or namespace & assigned.keys():
        return [], False
    env = {name: values[0] if len(values) == 1 else None for name, values in assigned.items()}
    def expanded(node, seen=frozenset()):
        return expanded(env[node.id], seen | {node.id}) if isinstance(node, ast.Name) and node.id in env and node.id not in seen else node
    from .cache import _literal
    unreadable = object()
    def literal(node):
        return _literal(node, unreadable) is not unreadable
    def read_open(call):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or call.func.attr != 'open':
            return None
        if not all(literal(value) for value in [*call.args, *(keyword.value for keyword in call.keywords)]) or any(keyword.arg is None for keyword in call.keywords):
            return None
        mode = next((value.value for value in call.keywords if value.arg == 'mode'), call.args[0] if call.args else ast.Constant('r'))
        if not isinstance(mode, ast.Constant) or mode.value not in {'r', 'rt', 'rb'}:
            return None
        return call.func.value
    def path_calls(expression):
        pending, found, names = [expression], set(), set()
        while pending:
            part = pending.pop()
            if isinstance(part, ast.Name) and part.id in env and part.id not in names:
                names.add(part.id)
                if env[part.id] is not None:
                    pending.append(env[part.id])
            if isinstance(part, ast.Call):
                name = ast.unparse(part.func)
                if not (name in constructors and len(part.args) == 1 and not part.keywords
                        or name == 'str' and 'str' not in assigned and len(part.args) == 1 and not part.keywords
                        or isinstance(part.func, ast.Attribute) and part.func.attr in {'resolve', 'absolute'} and not part.args and not part.keywords):
                    return None
                found.add(id(part))
            if isinstance(part, ast.Subscript) and (not isinstance(part.slice, ast.Constant) or type(part.slice.value) is not int or part.slice.value < 0):
                return None
            pending.extend(ast.iter_child_nodes(part))
        return found, names
    def canonical(node):
        if node is None:
            return None
        result = ast.parse(ast.unparse(node), mode='eval').body
        for call in ast.walk(result):
            if isinstance(call, ast.Call) and ast.unparse(call.func) in constructors:
                call.func = ast.Name(id='Path', ctx=ast.Load())
        return result
    candidates = []
    for call in (node for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        if not all(literal(value) for value in [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg is not None)]) or any(keyword.arg is None for keyword in call.keywords):
            continue
        expression, extra = None, set()
        if call.func.attr in {'read_text', 'read_bytes'}:
            expression = call.func.value
        elif call.func.attr == 'open':
            expression = read_open(call)
        elif call.func.attr == 'read':
            stream = expanded(call.func.value)
            expression = read_open(stream)
            if expression is not None:
                extra.add(id(stream))
        if expression is None:
            continue
        calls = path_calls(expression)
        if calls is None:
            continue
        calls, names = calls
        value = _path_value(canonical(expression), relative, {name: canonical(env[name]) for name in names})
        if value is None:
            continue
        candidates.append((calls | extra | {id(call)}, value))
    return candidates, bool(constructors)


def _literal_reads(tree, relative, cfg, modules, *, paths=None):
    """Use the Map's literal path resolver, with actual stdlib import bindings."""
    candidates, trusted = _literal_paths(tree, relative, modules, tuple(ast.walk(tree))) if paths is None else paths
    allowed, files = set(), set()
    for calls, value in candidates:
        path = (cfg.root / value).resolve()
        if not path.is_relative_to(cfg.root) or path.exists() and not path.is_file():
            continue
        allowed.update(calls)
        files.add(cfg.rel(path))
    return allowed, files, trusted


def _dependency_index(graph):
    """Read the unchanged Map once per dependency analysis, never across calls."""
    from flowguard.structure.store import unpack
    facts = {path: (module, unpack(data), sha) for path, module, data, sha in graph.con.execute(
        'SELECT path,module,data,sha FROM file ORDER BY rowid')}
    by_id, targets_by_file, first_by_name = {}, {}, {}
    for node in graph.nodes():
        identifier, file = node['id'], node['file']
        by_id[identifier] = node
        first_by_name.setdefault((file, node['qual']), node)
        if node['kind'] in {'function', 'method', 'test'}:
            targets_by_file.setdefault(file, []).append(identifier)
    imports, unknown = {}, {}
    for edge in graph.imports():
        target = by_id.get(edge['dst'])
        if target and target['file']:
            imports.setdefault(edge['file'], set()).add(target['file'])
        elif edge['prov'] == 'unknown':
            name = edge['dst'].removeprefix('missing:')
            if name.split('.')[0].split(':')[0] not in {'flowguard', 'pytest'}:
                unknown.setdefault(edge['file'], []).append('unverified external import ' + name)
    modules = {module: data for module, data, _ in facts.values()}
    declarations = graph.imports(declarations=True)
    declarations_by_file, exports = {}, {}
    for row in declarations:
        declarations_by_file.setdefault(row['file'], []).append(row)
        if not row.get('typing') and row.get('name'):
            exports.setdefault((row['src'], row['name']), set()).add((row.get('module', ''), row['name']))
    def known_export(module, name, seen=frozenset()):
        entry = by_id.get(module)
        module = entry['module'] if entry and entry['file'] else module
        pair = module, name
        if pair in seen:
            return False
        target = graph.canonical(module + ':' + name)
        if target and (node := graph.node(target)) and node['file']:
            return True
        if module + '.' + name in modules:
            return True
        raw = modules.get(module, {})
        binding = (raw.get('facts') or {}).get('imports', {}).get(name)
        links = set()
        if binding and ':' in binding:
            links.add(tuple(binding.split(':', 1)))
        elif binding in modules:
            return True
        if name in raw.get('bound', ()):
            links.update(exports.get((module, name), ()))
        return bool(links) and all(known_export(origin, member, seen | {pair}) for origin, member in links)
    for declaration in declarations:
        if declaration.get('typing'):
            continue
        module = declaration.get('module', '')
        if module not in modules and module not in {'flowguard.intent', 'flowguard.intent.api', '__future__', 'pathlib', 'pytest'}:
            unknown.setdefault(declaration['file'], []).append('unverified external import ' + module)
        name = declaration.get('name', '')
        if module in modules and name and name != '*' and not known_export(module, name):
            unknown.setdefault(declaration['file'], []).append('unresolved import ' + module + ':' + name)
    return facts, targets_by_file, first_by_name, imports, unknown, modules, declarations_by_file


def _source_dependency_facts(tree, relative, syntax):
    """Compile only source syntax. Module providers, actual paths and values are still checked on every analysis."""
    definitions = {node.name for node in syntax if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    from .loader import api_aliases, api_call_name
    aliases = api_aliases(tree)
    rules = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and any(isinstance(decorator, ast.Call) and api_call_name(decorator, aliases) == 'rule'
                     for decorator in node.decorator_list)}
    project_names, bindings, resources, warnings = set(), {}, [], set()
    for node in syntax:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
        if isinstance(node, (ast.Global, ast.Nonlocal)) or any(isinstance(target, (ast.Attribute, ast.Subscript)) for target in targets):
            warnings.add('unverified shared-state writes')
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == 'pytest_plugins' for target in targets):
                try:
                    plugins = ast.literal_eval(node.value)
                    plugins = [plugins] if isinstance(plugins, str) else plugins
                except (TypeError, ValueError):
                    plugins = None
                if type(plugins) not in (list, tuple, set) or any(plugin != 'flowguard.intent.plugin' for plugin in plugins):
                    warnings.add('unverified pytest plugin inputs')
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = alias.asname or alias.name.split('.')[0]
                project_names.add(bound)
                bindings[bound] = alias.name if isinstance(node, ast.Import) else (node.module or '') + '.' + alias.name
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and Path(node.value).suffix in {'.json', '.yaml', '.yml', '.csv', '.toml', '.txt', '.md'}:
            resources.append(node.value)
    # Only actual fixture decorators are framework declarations. Runtime
    # pytest calls and aliases escaping that declaration remain opaque.
    framework_nodes, framework_calls = set(), set()
    for function in (node for node in syntax if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
        for decorator in function.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            name = ast.unparse(target)
            first, _, rest = name.partition('.')
            qualified = bindings.get(first, first) + ('.' + rest if rest else '')
            if qualified != 'pytest.fixture':
                continue
            if isinstance(decorator, ast.Call):
                try:
                    for argument in [*decorator.args, *(keyword.value for keyword in decorator.keywords)]:
                        ast.literal_eval(argument)
                except (TypeError, ValueError):
                    continue
                if any(keyword.arg is None for keyword in decorator.keywords):
                    continue
                framework_calls.add(id(decorator))
            framework_nodes.update(id(part) for part in ast.walk(decorator))
    pytest_names = {name for name, value in bindings.items() if value == 'pytest' or value.startswith('pytest.')}
    pytest_loads = {id(node) for node in syntax if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                    and node.id in pytest_names}
    positions = {id(node): position for position, node in enumerate(syntax) if isinstance(node, ast.Call)}
    calls = []
    for call in (node for node in syntax if isinstance(node, ast.Call)):
        name = ast.unparse(call.func)
        first, _, rest = name.partition('.')
        module, external = '', ''
        if first in bindings:
            qualified = bindings[first] + ('.' + rest if rest else '')
            owner = bindings[first].split('.')[0]
            if owner not in {'flowguard', '__future__'}:
                module = qualified.rpartition('.')[0]
                external = 'dynamic or external data read' if owner == 'pathlib' else 'unverified external call ' + qualified
        local = isinstance(call.func, ast.Name) and (name in definitions or name in _PURE or name in project_names
                or name in {'rule', 'row', 'flow', 'node', 'relation', 'transition', 'state', 'read'})
        literal_type = isinstance(call.func, ast.Name) and name == 'type' and len(call.args) == 1 and not call.keywords
        declared_rows = (isinstance(call.func, ast.Attribute) and call.func.attr == 'rows'
                         and isinstance(call.func.value, ast.Name) and call.func.value.id in rules)
        imported_member = isinstance(call.func, ast.Attribute) and first in project_names
        unknown = '' if local or literal_type or declared_rows or imported_member else name
        if external or unknown:
            calls.append([positions[id(call)], module, external, unknown, id(call) in framework_calls])
    candidates, trusted = _literal_paths(tree, relative, {}, syntax)
    return dict(resources=resources, warnings=sorted(warnings), calls=calls, trusted=trusted,
                literal_paths=[[sorted(positions[call] for call in covered), value] for covered, value in candidates],
                pytest_loads=[bool(pytest_loads), bool(pytest_loads - framework_nodes)])


def _file_dependencies(cfg, graph, relative, now, index):
    """The current contents, outgoing file dependencies and unresolved reasons for one file."""
    facts, targets_by_file, first_by_name, imports, unknown, modules, declarations = index
    result, pending, reasons = {}, [], []
    path = (cfg.root / relative).resolve()
    if not path.is_relative_to(cfg.root):
        reasons.append('dependency is outside the project: ' + relative)
        return result, pending, reasons
    result[relative] = file_digest(path)
    if path.suffix != '.py':
        return result, pending, reasons
    if not path.is_file():
        if relative in facts:
            reasons.append('Map source identity changed: ' + relative + '; rebuild map before reuse')
        return result, pending, reasons
    if relative not in facts:
        reasons.append('source is not mapped: ' + relative)
        return result, pending, reasons
    module, raw, mapped_digest = facts[relative]
    if result[relative] != mapped_digest:
        reasons.append('Map source identity changed: ' + relative + '; rebuild map before reuse')
    parent = path.parent
    while parent.is_relative_to(cfg.root):
        initializer = parent / '__init__.py'
        if initializer.is_file():
            pending.append(cfg.rel(initializer))
        if parent == cfg.root:
            break
        parent = parent.parent
    if relative == 'conftest.py':
        from .cli import _generated_pytest_conftest
        from .pytest_bootstrap import MARKER
        if _generated_pytest_conftest(cfg, cfg.root / relative, path.read_bytes(), modules=modules):
            # The exact optional registration is part of the engine, but its source and opt-in are project inputs.
            pending.append(MARKER)
            return result, pending, reasons
    pending.extend(imports.get(relative, ()))
    reasons.extend(unknown.get(relative, ()))
    if now.external_tops:
        for row in declarations.get(relative, ()):
            name = row.get('module', '')
            if not row.get('typing') and name in modules and name.partition('.')[0] in now.external_tops:
                reasons.append(f'unverified external import {name} (also mapped in the project)')
    if raw.get('parse_error') or raw.get('unknown_dynamic_imports') or raw.get('star') or raw.get('getattr') or raw.get('syspath'):
        reasons.append('dynamic source boundary in ' + relative)
    try:
        for file, definitions in function_fingerprints(graph, targets_by_file.get(relative, ())).items():
            pending.append(file)
            for qual in definitions:
                if target := first_by_name.get((file, qual)):
                    result['node:' + target['id']] = target['fp']
    except ValueError as error:
        reasons.append(str(error))
    try:
        syntax = now.dependency_syntax(relative, result[relative])
    except (OSError, SyntaxError) as error:
        reasons.append(str(error))
        return result, pending, reasons
    literal_paths = ([], False) if 'pathlib' in modules else (syntax['literal_paths'], syntax['trusted'])
    literal_calls, literal_files, trusted_pathlib = _literal_reads(None, relative, cfg, modules, paths=literal_paths)
    pending.extend(literal_files)
    if not trusted_pathlib and any(row.get('module') == 'pathlib' for row in declarations.get(relative, ())):
        reasons.append('unverified pathlib binding in ' + relative)
    for resource in syntax['resources']:
        pending.extend(cfg.rel(candidate) for candidate in (cfg.root / resource, path.parent / resource)
                       if candidate.resolve().is_relative_to(cfg.root) and candidate.is_file())
    reasons.extend(warning + ' in ' + relative for warning in syntax['warnings'])
    standard_pytest = 'pytest' not in modules
    if syntax['pytest_loads'][standard_pytest]:
        reasons.append('unverified pytest runtime use in ' + relative)
    for position, module, external, unknown_call, fixture in syntax['calls']:
        if position in literal_calls or standard_pytest and fixture:
            continue
        if external and module not in modules:
            reasons.append(external + ' in ' + relative)
        if unknown_call:
            reasons.append('unverified call ' + unknown_call + ' in ' + relative)
    return result, pending, reasons


def _dependency_seeds(cfg, seeds):
    seeds = {cfg.rel(cfg.root / seed) for seed in seeds}
    pending = list(seeds) + ['pyproject.toml', 'pytest.ini', 'setup.cfg', 'tox.ini']
    for seed in seeds:
        parent = (cfg.root / seed).parent
        while parent.is_relative_to(cfg.root):
            pending.extend(cfg.rel(parent / name) for name in ('conftest.py', '__init__.py') if (parent / name).is_file())
            if parent == cfg.root:
                break
            parent = parent.parent
    return pending


def _dependency_closure(cfg, graph, pending, now, index, contributions, *, unresolved=None):
    """Revisit every reachable file, sharing each contribution only within this analysis."""
    pending = list(pending)
    result, reasons, seen = {'<engine>': now('engine:'), '<listing>': now('listing:')}, [], set()
    while pending:
        relative = pending.pop()
        if relative in seen:
            continue
        seen.add(relative)
        if relative not in contributions:
            contributions[relative] = _file_dependencies(cfg, graph, relative, now, index)
        values, outgoing, problems = contributions[relative]
        result.update(values)
        pending.extend(outgoing)
        reasons.extend(problems)
        if problems and unresolved is not None:
            unresolved.add(relative)
    if reasons:
        result['<unresolved>'] = sorted(set(reasons))
    return result


def standard_keys(record):
    return {('engine:' if key == '<engine>' else 'listing:' if key == '<listing>' else key if key.startswith('node:') else 'file:' + key): value
            for key, value in record.items() if key != '<unresolved>'}


def record(cfg, model, rule, results, graph, now=None, found=None):
    """One coarse source/word identity; a grey/failed result never becomes reusable. The records of one
    session may share `now` (its digests) and `found` (seed files -> their dependencies): most rules have
    the same seeds, every declaration's files."""
    seeds = {model.file_of[rule.id], 'pyproject.toml'}
    nodes, authorities = set(), set()
    now = Now(cfg, graph) if now is None else now
    entries = list(results.values()) if isinstance(results, dict) else list(results)
    # All declarations are cheap inputs; this avoids a second lower-model resolver.
    seeds.update(model.file_of.values())
    for declaration in [rule, *model.rules.values(), *model.flows.values()]:
        for home in getattr(declaration, 'homes', ()):
            if home.anchor:
                seeds.add(home.anchor.file)
                nodes.add(home.anchor.target)
                if home.anchor.calibrated_by:
                    seeds.add(home.anchor.calibrated_by.partition('::')[0])
            if hasattr(home, 'scenario'):
                seeds.update((home.scenario.file, home.flow.file))
        for node in getattr(declaration, 'nodes', ()):
            for anchor in model.anchor_index.named(node.reference):
                seeds.add(anchor.file)
                nodes.add(anchor.target)
        source = parse(declaration.source)
        if source.kind == 'rule':           # rule.<id>: the rules.toml entry, and the words its own source cites
            seeds.add(RULES)
            source = cited(source, cfg, now.catalog())
        if source.kind == 'doc':
            seeds.add(source.path)
        for rid in source.rids:
            seeds.update('.flowguard/requests/' + rid + suffix for suffix in ('.md', '.json'))
            seeds.add(offer_path(rid).as_posix())        # a choice's offered options ('gone' for any other record)
            authorities.add(rid)
    for entry in entries:
        seeds.update(entry.get('files', ()))
        for identifier in entry.get('footprint', ()):
            node = graph.node(identifier)
            if node and node['file']:
                seeds.add(node['file'])
    found = {} if found is None else found
    if frozenset(seeds) not in found:
        found[frozenset(seeds)] = _dependency_closure(cfg, graph, _dependency_seeds(cfg, seeds), now,
                                                      _dependency_index(graph), {})
    dependencies = found[frozenset(seeds)]
    keys = standard_keys(dependencies)
    keys['listing:'] = now('listing:')
    keys.update(('authority:' + rid, now('authority:' + rid)) for rid in authorities)
    # A source judged against the session's baseline (red or before), or a rule's anchor whose copies take different
    # parameters (`Engine.anchor_errors`), holds for that baseline only: a run that compares with another commit (after
    # new-task, or with another --base) judges it again.
    keys.update(('baseline:' + commit, 'compared')
                for commit in sorted({entry['source_baseline'] for entry in entries if 'source_baseline' in entry}))
    return dict(dependencies=keys, reasons=list(dependencies.get('<unresolved>', [])), own_nodes=sorted(nodes),
                contracts={child: value for result in entries for child, value in result.get('contracts', {}).items()})


def changed_inputs(saved, now):
    """Known changes for display. Unresolved inputs still preclude reuse, even if none changed."""
    return [key for key, digest in saved['dependencies'].items() if now(key) != digest]


def stale(saved, now):
    if not saved or saved.get('reasons'):
        return ['no complete reusable result']
    return changed_inputs(saved, now)


def reusable(data, identifier, now):
    values = data.get('results', {}).get(identifier, {}).get('items', {}).values()
    return bool(values) and all(value.get('verdict') in {'ok', 'red'} for value in values) and not stale(data.get('deps', {}).get(identifier), now)


def affected(data, model, now):
    from .loader import scenario_plan_edges
    chosen = {identifier for identifier in model.rules if not reusable(data, identifier, now)}
    children = {rule.id: {child for home in rule.homes if hasattr(home, 'argument_plan')
                          for _, child in scenario_plan_edges(rule.id, home.argument_plan)}
                for rule in model.rules.values()}
    while True:
        before = set(chosen)
        keys = {model.rules[identifier].decides for identifier in chosen}
        chosen.update(rule.id for rule in model.rules.values() if rule.decides in keys or children[rule.id] & chosen)
        if chosen == before:
            return sorted(chosen)


def test_dependencies(cfg, graph, now=None, *, analysis=None, previous_syntax=None):
    now = now or Now(cfg, graph)
    files = sorted(test_files(cfg, graph, now=now))
    if not files:
        return {}
    engine = now('engine:')
    if previous_syntax and previous_syntax['engine'] == engine:
        now.source_inputs.update(previous_syntax['files'])
    index = _dependency_index(graph)
    contributions, seeds, unresolved, records = {}, {}, {}, {}
    for file in files:
        seeds[file] = _dependency_seeds(cfg, {file})
        unresolved[file] = set()
        records[file] = _dependency_closure(cfg, graph, seeds[file], now, index, contributions,
                                            unresolved=unresolved[file])
    if analysis is not None:
        analysis.update(contributions=contributions, seeds=seeds, unresolved=unresolved,
                        engine=engine, listing=now('listing:'),
                        syntax=dict(engine=engine, files={file: now.source_inputs[file] for file in contributions
                                                          if file in now.source_inputs}))
    return records


def test_input_snapshot(analysis):
    """Keep content-addressed file contributions and edges once, for the next selection."""
    if any(file.startswith('node:') or file in {'<engine>', '<listing>', '<unresolved>'}
           for file in analysis['contributions']):
        # These unusual literal paths share the legacy record's reserved keys.
        return None
    return dict(engine=analysis['engine'], listing=analysis['listing'],
                seeds={test: sorted(set(seeds)) for test, seeds in analysis['seeds'].items()},
                files={file: [digest((sorted(values.items()), sorted(set(problems)))), sorted(set(outgoing))]
                       for file, (values, outgoing, problems) in analysis['contributions'].items()})


def changed_tests(before, after):
    """Find affected test roots through every incoming edge, including links since removed."""
    if not before or any(before[key] != after[key] for key in ('engine', 'listing')):
        return set(after['seeds'])
    old, new = before['files'], after['files']
    pending = [file for file in old.keys() | new.keys() if old.get(file) != new.get(file)]
    changed = {test for test, seeds in after['seeds'].items() if before['seeds'].get(test) != seeds}
    if not pending:
        return changed
    reverse, roots = {}, {}
    for graph in (old, new):
        for parent, (_, children) in graph.items():
            for child in children:
                reverse.setdefault(child, set()).add(parent)
    for test, seeds in after['seeds'].items():
        for seed in seeds:
            roots.setdefault(seed, set()).add(test)
    seen = set()
    while pending:
        file = pending.pop()
        if file in seen:
            continue
        seen.add(file)
        changed.update(roots.get(file, ()))
        pending.extend(reverse.get(file, ()))
    return changed
