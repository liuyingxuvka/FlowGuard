"""Owners and copies: one owner per judgment or field, and what this change does to the rest.

A reference (`# flowguard: same NAME ref`) is the function its same-name copies (`same NAME`) follow; the
existing same-name comparison checks those. Copy discovery runs unregistered look-alikes on the
reference's case classes, through the runtime's source-only sealed executor, only in
`check`. A writers agreement (`writers Table.column f,g`) makes a write outside its writers a finding.
Every finding names its members, those this change added fresh (`signals.deliver` gives each its line).
Grouping is a finite sample of representative values, never a proof of equal behavior.
"""
from __future__ import annotations

import ast
from collections import Counter
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass, field
from functools import cached_property
import os
import re
import threading
import time
from itertools import combinations

from flowguard.map.common import git_blob, git_renames, git_run, is_test_file, read_source

SIMILAR_SHAPE = 0.5          # 3-gram Jaccard of two function bodies that counts as a similar structure
TRIVIAL = {0, 1, -1, 2}      # numbers too common to tie two functions together
TIMEOUT = 2.0                # seconds for one function's replay before it is listed as unclear
PEERS = 40                   # look-alikes of one changed function replayed at most, the most similar first


def renamed_imports(graph, renamed):
    """Module names proven by Git moves within an import root."""
    from .runtime import _module_at
    names = {path: module for path, module in graph.con.execute("SELECT path, module FROM file WHERE path LIKE '%.py'")}
    return {previous: names[new] for old, new in renamed.items() if new in names
            if (previous := _module_at(old, new, names[new])) and previous != names[new]}


def rewrite_renamed_imports(tree, imports, package=''):
    """Normalize import paths in an old AST for comparison, without mutating its cached source."""
    from copy import deepcopy
    if not imports:
        return tree
    result = deepcopy(tree)
    for node in ast.walk(result):
        if isinstance(node, ast.Import):
            for alias in node.names:
                alias.name = imports.get(alias.name, alias.name)
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                node.module = imports.get(node.module, node.module)
            elif package and node.module and node.level <= len(package.split('.')):
                parent = '.'.join(package.split('.')[:len(package.split('.')) - node.level + 1])
                actual = parent + '.' + node.module
                moved = imports.get(actual, '')
                if moved.startswith(parent + '.'):
                    node.module = moved[len(parent) + 1:]
    return result


@dataclass
class Findings:
    """What the map checks found, for the 4.3 lines (`signals.deliver`): the findings with their members, the lines
    already of their kind, what this change touches and which families ran; and the session brief's count of open
    structure problems."""
    stats: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)      # health.Issue: open structure problems, old ones too
    summary: dict | None = None                     # count and heaviest names for the session brief
    known: list = field(default_factory=list)       # sources.Known: the entries of known.toml, sites resolved
    lines: list = field(default_factory=list)       # signals.Line of their final kind (impact, loosened, not compared)
    ran: set = field(default_factory=set)           # the families whose checks judged the whole project in this run
                                                    # (a known entry's `known fixed?`; `families_ran`)
    touched_functions: frozenset = frozenset()      # what this change edits or adds: a finding's member there is
    touched_files: frozenset = frozenset()          # touched (`deliver`); files for a file-level member
    old_parameters: frozenset = frozenset()         # the same names whose copies took the different parameters they
                                                    # take now at the baseline (`anchors.parameters_then`)

    def extend(self, other):
        self.issues.extend(other.issues)
        self.known.extend(other.known)
        self.lines.extend(other.lines)
        self.ran |= other.ran
        self.touched_functions |= other.touched_functions
        self.touched_files |= other.touched_files
        self.old_parameters |= other.old_parameters
        for key, value in other.stats.items():
            self.stats[key] = self.stats.get(key, 0) + value
        return self


def _ascii(text):
    """A legacy FlowGuard text with its full-width punctuation written in ASCII (project names stay as they are)."""
    for wide, plain in (('\u3001', ', '), ('\uff1b', '; '), ('\uff1a', ': '), ('\uff08', ' ('), ('\uff09', ')'), ('\uff0c', ', '),
                        ('\u2192', '->')):
        text = text.replace(wide, plain)
    return text


def place(row):
    """A write or query row's place, as known.toml and the 4.3 lines spell one: `path:function`, or `path:line` for a
    module's own code."""
    symbol = row_function(row).partition(':')[2]
    return f'{row["file"]}:{symbol}' if symbol else f'{row["file"]}:{row["line"]}'


SEEDING = re.compile(r'(?i:seed|backfill|migration)s?(?![a-z])')


def seeding(path):
    """Is this a seed, backfill or migration script (a folder or the file's stem `seed`, `seeds`, `backfill...`,
    `migrations`, `seedUsers`, `seed-demo`)? Their writes fill or reshape data once; impact counts leave them out."""
    parts = path.split('/')
    return any(SEEDING.match(part) for part in [*parts[:-1], parts[-1].partition('.')[0]])


# ---- the change: baseline commit, changed files and their facts at the baseline ---------------------

EXCLUDED_UNKNOWN = 'the files this change takes out of the map'     # not compared when the baseline's pyproject.toml
                                                                    # cannot be read (`Change.newly_excluded`)


class Change:
    """The working tree against one baseline commit, read once; no baseline means nothing is new."""

    def __init__(self, cfg, graph, baseline):
        self.cfg, self.graph = cfg, graph
        self.baseline = graph._baseline_revision(baseline) if baseline else None
        self.files = set(graph._git_changed(self.baseline)) if self.baseline else set()
        self._modules = {path: module for path, module in graph.con.execute('SELECT path, module FROM file')}
        self._texts, self._facts, self._delta, self._impact = {}, {}, {}, None
        self._baseline_writes, self._current, self._definitions = {}, {}, None
        self._held = {}

    def held(self, key, compute):
        """One result of this check, computed once (`compute()`) and kept with the change, for the checks that each
        need it (the copies at the baseline)."""
        if key not in self._held:
            self._held[key] = compute()
        return self._held[key]

    def impact(self):
        """The map's changed, added and removed ids against the baseline (read once)."""
        if self._impact is None:
            self._impact = self.graph.impact(since=self.baseline) if self.baseline else dict(changed=[], added=[], removed=[])
        return self._impact

    def touched(self):
        """Functions (named, nested callbacks folded into them) this change edits or adds, and each JS/TS module-level
        callback it edits or adds by the id a pair member names it by (`_member`: a route handler is a member of its
        own)."""
        if not hasattr(self, '_touched'):
            from flowguard.structure.api import _without_moves
            delta = self.delta(sorted(self.files)) if self.baseline else []
            pure_moves = {target for target, unchanged in self.moves().values() if unchanged}
            pure_moves.update(self._import_moves(delta))
            edited = [ident for ident, change, *_ in _without_moves(delta)
                      if change in ('changed', 'added') and ident not in pure_moves]
            self._touched = {named(ident) for ident in edited} | {_member(ident) for ident in edited
                                                                  if _member(ident) != named(ident)}
        return self._touched

    def _import_moves(self, delta):
        """Changed Python functions whose old AST matches after rewriting proven imports."""
        from .runtime import _functions
        from ..structure.extract import fingerprint
        imports = renamed_imports(self.graph, self.renamed())
        if not imports:
            return set()
        current = {row[0]: row[3] for row in delta if row[1] == 'changed'}
        matched = set()
        for path in self.files:
            if not path.endswith('.py') or not self.old_part(path, 'nodes'):
                continue
            module = self.module(path)
            package = module if path.endswith('__init__.py') else module.rpartition('.')[0]
            tree = rewrite_renamed_imports(ast.parse(self.old_text(path)), imports, package)
            for qual, node in _functions(tree):
                ident = f'{module}:{qual}'
                if ident in current and fingerprint(node, node.name) == current[ident]:
                    matched.add(ident)
        return matched

    def moves(self):
        """Old function ids with one current home, and whether their fingerprints match."""
        from flowguard.structure.api import function_moves
        if not hasattr(self, '_moves'):
            old, new = [], []
            for path in sorted(self.baseline_paths()):
                module = self.module(path)
                old.extend((f'{module}:{node["qual"]}', path, node['qual'], node['fp'])
                           for node in self.old_part(path, 'nodes') or ()
                           if node['kind'] in ('function', 'method'))
            for path in sorted(self.files):
                new.extend(self.graph.con.execute(
                    "SELECT id, file, qual, fp FROM node WHERE file = ? AND kind IN ('function','method')", (path,)))
            self._moves = function_moves(old, new, self.renamed())
        return self._moves

    def moved_members(self, name, targets):
        """(old path, old qual, new path, new qual) of unique moved same-name copies."""
        def find():
            old = {}
            for path in self.baseline_paths():
                module = self.module(path)
                nodes = {node['qual']: node for node in self.old_part(path, 'nodes') or ()}
                for row in self.old_part(path, 'anchors') or ():
                    if row['kind'] == 'sensor' and row['name'] == name and row['qual'] in nodes:
                        ident = f'{module}:{row["qual"]}'
                        if self.graph.node(ident) is None:
                            old[ident] = path, row['qual'], nodes[row['qual']]['fp']
            candidates = {}
            for target in sorted(targets):
                node = self.graph.node(target)
                if node and not any(previous['qual'] == node['qual']
                                    for previous in self.old_part(node['file'], 'nodes') or ()):
                    candidates[target] = node
            matches = {}
            for ident, (path, qual, digest) in old.items():
                paired, same_body = self.moves().get(ident, ('', False))
                choices = [paired] if same_body and paired in candidates else [
                    target for target, node in candidates.items() if node['fp'] == digest]
                if len(choices) == 1:
                    matches.setdefault(choices[0], []).append((path, qual))
            return [(older[0][0], older[0][1], candidates[target]['file'], candidates[target]['qual'])
                    for target, older in sorted(matches.items()) if len(older) == 1]

        return self.held(('same-member-moves', name), find)

    def edited(self, ident):
        """Whether this change edits the text of the function or method `ident` (map id) of a file it changes: a line
        from its first to its last differs from the baseline's, a comment or blank line inside it too, or the baseline
        lacks it. Its code alone is `touched`; a known entry's site is touched by either (D31)."""
        node = self.graph.node(ident)
        if node is None or node['file'] not in self.files:
            return False
        file = node['file']
        old = next((item for item in self.old_facts(file).get('nodes', ()) if item['qual'] == node['qual']), None)
        then = self.old_text(file)
        if old is None or then is None:
            return True
        now = read_source(self.graph.root / file).splitlines()
        return now[node['line'] - 1:node['end_line']] != then.splitlines()[old['line'] - 1:old['end']]

    def delta(self, files):
        """The map's delta rows of these files against the baseline, in their order; each file's rows are read
        once per check."""
        missing = [file for file in dict.fromkeys(files) if file not in self._delta]
        if missing:
            found = dict(self.graph._file_deltas(self.baseline, missing))
            self._delta.update({file: found.get(file, []) for file in missing})     # no reader: no rows
        return [row for file in files for row in self._delta[file]]

    def writes(self):
        """Every write row of the map, read once per check; Python right sides are not folded (the structure
        checks ask who writes; a JS/TS or SQL row keeps the literal values its source spells)."""
        if not hasattr(self, '_writes'):
            self._writes = self.graph.writes(by_name=True, fold=False)
        return self._writes

    def old_text(self, file):
        if file not in self._texts:
            raw = self.graph._baseline_bytes(self.baseline, file) if self.baseline else None
            self._texts[file] = raw.decode('utf-8-sig', errors='replace') if raw is not None else None
        return self._texts[file]

    def renamed(self):
        """{old path: new path} of the renames Git reports between the baseline and the working tree (a rename
        staged with `git mv`; an untracked file is no rename to Git), as `git_renames` reads them. Read once."""
        if not hasattr(self, '_renamed'):
            found = git_renames(self.graph.root, self.baseline) if self.baseline else {}
            self._renamed = {old: new for new, old in found.items()}
        return self._renamed

    def baseline_paths(self):
        """The paths whose baseline side this change alters: `files`, and the old path of a staged rename, which
        `files` (Git's rename detection) names by its new path only; as `files`, only paths the map reads
        (`store.mapped`). Read once."""
        if not hasattr(self, '_baseline_paths'):
            from flowguard.structure.store import mapped
            listed = git_run(self.graph.root, 'diff', '--name-only', '-z', '--relative', '--no-renames', self.baseline,
                             '--').stdout if self.baseline else b''
            self._baseline_paths = frozenset(self.files | set(mapped(self.graph.root, [os.fsdecode(name) for name in
                                                                                      listed.split(b'\0') if name],
                                                                     self._ignore())))
        return self._baseline_paths

    def _ignore(self):
        """The map's ignore patterns now (`store.ignored`), read once."""
        if not hasattr(self, '_ignored'):
            from flowguard.structure.store import ignored
            self._ignored = ignored(self.graph.root)
        return self._ignored

    def module(self, file):
        """The module the map names `file` by; for a file the working tree no longer holds (this change deletes it or
        renames it away) the name `graph.impact` gives it (`_file_deltas`). None for a file the map does not read
        (`store.mapped`), such as one its ignore patterns leave out, which it did not read at the baseline either."""
        from flowguard.structure.readers.registry import language_for, module_name
        from flowguard.structure.store import mapped
        if file in self._modules:
            return self._modules[file]
        language = language_for(file)
        if not language or (self.graph.root / file).exists():
            return None
        if not mapped(self.graph.root, [file], self._ignore()):
            return None
        return file[:-3].replace('/', '.') if language == 'python' else module_name(file)

    def newly_excluded(self):
        """({path: module}, unknown): the files the baseline's map read that the map now leaves out: this change edits
        `[tool.flowguard] exclude` (or its pyproject.toml) so that its ignore patterns take a file with a reader out
        of the map (`store.mapped` with the baseline's pyproject.toml and with the current one). Their agreements are
        gone from the map, which `loosened` reports. The module is the name `graph.impact` gives a file the map lacks.
        Empty without a baseline or when pyproject.toml is as at the baseline. Of the baseline's pyproject.toml only
        what this reads is judged, its `tool` table, [tool.flowguard] and `exclude` (`project_config(keys=)`): bytes
        that do not decode or parse, or one of these of another TOML type (`store.UnreadableConfig`), leave those files
        unknown, no files, and `unknown` holds the one `not compared` line that says so in the decoder's or parser's
        words or names the key and the type found, as for a baseline .py file that does not parse; another key of
        another type there is not read, and the files are known. Otherwise `unknown` is (). Read once."""
        if not hasattr(self, '_newly_excluded'):
            from flowguard.structure.readers.registry import language_for, module_name
            from flowguard.structure.store import UnreadableConfig, ignored, mapped, project_config
            from .signals import not_compared
            self._newly_excluded = {}, ()
            root = self.graph.root
            then = self.graph._baseline_bytes(self.baseline, 'pyproject.toml') if self.baseline else None
            now = (root / 'pyproject.toml').read_bytes() if (root / 'pyproject.toml').is_file() else None
            if self.baseline and then != now:
                try:
                    before = ignored(root, project_config(root, data=then or b'', keys=('exclude',)))
                except UnreadableConfig as error:
                    # the baseline's own problem, which this change may repair (R99): which files it takes out of the
                    # map is not known, and every other map check still runs
                    self._newly_excluded = {}, (not_compared(EXCLUDED_UNKNOWN, [str(error)], places=('pyproject.toml',)),)
                else:
                    if before != self._ignore():
                        sources = [path for path in self.graph._baseline_files(self.baseline) if language_for(path)]
                        read = mapped(root, sources, before)
                        kept = set(mapped(root, read, self._ignore()))
                        self._newly_excluded = {path: path[:-3].replace('/', '.') if language_for(path) == 'python'
                                                else module_name(path) for path in read if path not in kept}, ()
        return self._newly_excluded

    def old_facts(self, file):
        """The map facts the same extractor reads from the file's baseline bytes ({} when it was absent, or when
        the map does not read the file)."""
        if file not in self._facts:
            module = self.module(file)
            self._facts[file] = self.graph._baseline_facts(self.baseline, file, module, is_test_file(file)) \
                if self.baseline and module else {}
        return self._facts[file]

    def old_anchors(self, file):
        """The flowguard comments' `anchors` facts of `file` at the baseline (`old_part`), of a file this change renames
        (`renamed`) at its old path; () where the baseline had none, or no such file."""
        was = {new: old for old, new in self.renamed().items()}
        return self.old_part(was.get(file, file), 'anchors') or ()

    def old_part(self, file, kind):
        """One kind of `old_facts(file)` (None when absent), read without decoding the file's whole record."""
        module = self.module(file)
        return self.graph._baseline_part(self.baseline, file, module, kind, is_test_file(file)) \
            if self.baseline and module else None

    def old_record(self, file, kinds):
        """The `kinds` of `old_facts(file)` that it holds ({} as it), without decoding the file's whole record unless
        it is decoded already."""
        if file in self._facts:
            return {kind: self._facts[file][kind] for kind in kinds if kind in self._facts[file]}
        module = self.module(file)
        return self.graph._baseline_record(self.baseline, file, module, kinds, is_test_file(file)) \
            if self.baseline and module else {}

    def baseline_definitions(self):
        """The value sets, constants and schema models of the baseline (`graph.definitions`): those of each path of
        `baseline_paths` read from its baseline facts, the map's for every other file. Built once."""
        if self._definitions is None:
            # the kinds `Definitions` reads
            self._definitions = self.graph.definitions(
                [(path, self.module(path), self.old_record(path, ('value_sets', 'schema', 'language', 'nodes', 'facts')))
                 for path in sorted(self.baseline_paths())])
        return self._definitions

    def baseline_writes(self, target=None, *, by_name=False):
        """`graph.writes(target, by_name=)` as the baseline had them: the facts of every file this change leaves
        alone, and those the same reader finds in the baseline bytes of each path of `baseline_paths` (a file this
        change adds has none; one it deletes or renames away has its old ones), with the values and models resolved
        by the baseline's own definitions (`baseline_definitions`: a set, a constant or a schema this change alters
        gives its old value or binding). Read once per target and spelling."""
        key = (target, by_name)
        if key not in self._baseline_writes:
            paths = self.baseline_paths()
            if paths:
                facts = [data for path, _, data in self.graph.write_records() if path not in paths]
                facts += [dict(record, file=path) for path in sorted(paths)
                          if (record := self.old_record(path, ('language', 'writes', 'assignments', 'field_types',
                                                               'collection_fields', 'exports', 'dependencies')))]
                self._baseline_writes[key] = self.graph.writes(target, by_name=by_name, facts=facts,
                                                               definitions=self.baseline_definitions())
            else:
                self._baseline_writes[key] = self.graph.writes(target, by_name=by_name)
        return self._baseline_writes[key]

    def baseline_field_reads(self, target=None):
        """`graph.field_reads(target)` as the baseline had them: the facts of every file this change leaves alone, and
        those the same reader finds in the baseline bytes of each path of `baseline_paths`, as `baseline_writes` reads
        its writes. Read once per target."""
        key = ('field_reads', target)
        if key not in self._baseline_writes:
            paths = self.baseline_paths()
            kinds = ('field_reads', 'field_types')
            if paths:
                facts = [data for path, _, data in self.graph._kinds(*kinds) if path not in paths]
                facts += [record for path in sorted(paths) if (record := self.old_record(path, kinds))]
                self._baseline_writes[key] = self.graph.field_reads(target, facts=facts)
            else:
                self._baseline_writes[key] = self.graph.field_reads(target)
        return self._baseline_writes[key]

    def facts(self, file, *, old=False):
        """The whole fact record of `file` now (the map's; None when the map does not read it) or (`old`) at the
        baseline: `old_facts` for a path of `baseline_paths`, the map's for any other file, which this change leaves
        alone. Read once."""
        if old and file in self.baseline_paths():
            return self.old_facts(file)
        if file not in self._current:
            self._current[file] = self.graph.file_facts(file)
        return self._current[file]

    def path_of(self, module, *, old=False):
        """The path of a module on the map, or (`old`) also of one this change deletes or renames away (`module`);
        None for any other."""
        if not hasattr(self, '_paths'):
            self._paths = {name: path for path, name in self._modules.items()}
            self._gone_paths = {}
            for path in sorted(self.baseline_paths() - set(self._modules)):
                self._gone_paths.setdefault(self.module(path), path)
        return self._paths.get(module) or (self._gone_paths.get(module) if old else None)

    def calls(self, file, *, old=False):
        """{node: frozenset of names}: what each node of `file` calls as its source spells it, now or (`old`) at the
        baseline (`facts`): its syntax calls by the node that makes them, in any language, and for a Python function
        also the callables it passes on (`run(save)`, `facts.functions[qual].calls`, as the call index reads them;
        a module's own code and a test file have syntax calls alone). {} for a file the map does not read or that
        does not parse. Read once per file and side."""
        key = (file, old)
        if not hasattr(self, '_calls'):
            self._calls = {}
        if key not in self._calls:
            facts = self.facts(file, old=old)
            found = {}
            for call in (facts or {}).get('syntax_calls', ()):
                found.setdefault(call['node'], set()).add(call['text'])
            if facts and facts['language'] == 'python' and facts['facts']:
                module = self.module(file) if old else self._modules.get(file)
                for function, data in facts['facts']['functions'].items():
                    found.setdefault(f'{module}:{function}', set()).update(data['calls'])
            self._calls[key] = {node: frozenset(names) for node, names in found.items()}
        return self._calls[key]

    def callees(self, ident, *, old=False):
        """The names the function `ident` (`module:qual`; a module's own code for `module`) calls as its source
        spells them, the functions nested in it included, now or (`old`) at the baseline (`calls`). A function of no
        mapped file (at the baseline: of no file this change deletes or renames away either), absent from its file or
        in a file that does not parse calls nothing."""
        module, _, qual = ident.partition(':')
        file = self.path_of(module, old=old)
        if file is None:
            return frozenset()
        return frozenset(name for node, names in self.calls(file, old=old).items()
                         if node == ident or qual and node.startswith(ident + '.') for name in names)


def named(ident):
    """A function id without its anonymous callback parts: a callback's writes and calls are its function's."""
    module, _, qual = ident.partition(':')
    return module + (':' + '.'.join(part for part in qual.split('.') if not part.startswith('<anonymous')) if qual else '')


def row_function(row):
    """The named function id of a write or query row (`module:function`)."""
    module = row['node'].partition(':')[0]
    return named(row['node']) if row.get('language', 'python') == 'python' else \
        module + (':' + row['function'] if row.get('function') and row['function'] != '<module>' else '')


def baseline(cfg, base=None):
    """The comparison commit: an explicit --base, else the task baseline (cache.session_baseline)."""
    from . import cache
    return base or cache.session_baseline(cfg)


# ---- data owners --------------------------------------------------------------------------------------

def _allowed(row, writers):
    """Whether one of `writers` (positions `module:function`) wrote `row`: its own code or a callback inside it (a
    transaction's arrow function writes for the method that passes it)."""
    return named(row['node']) in writers


def _write_key(row):
    return row['file'], row['function'], row['kind'], str(row.get('model') or row.get('table')), str(row.get('field') or row.get('db_column'))


def _agreement_line(graph, owner, role):
    """The line of a role's original declaration, before complementary data agreements were combined; None when the
    file holds no single one (`_agreement_place` then names the canonical registration)."""
    facts = graph.file_facts(owner.file)
    rows = [row for row in facts.get('anchors', ()) if row['kind'] == 'owner' and row['name'] == owner.name
            and not row['qual'] and row.get(role)] if facts is not None else []
    return rows[0]['line'] if len(rows) == 1 else None


def _agreement_place(graph, owner, role):
    """A role's original declaration, before complementary data agreements were combined."""
    line = _agreement_line(graph, owner, role)
    return f'{owner.file}:{line}' if line is not None else f'canonical registration {owner.file}:{owner.line}'


def _test_write(graph, row, tests=None):
    """Whether a write row is a test's own (a fixture): not held to a writers agreement, as not to a pair."""
    if tests is None:
        tests = {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    return row['file'] in tests or is_test_file(row['file'])


def _agreed_class(graph, owner, field=None):
    """The map's class (`module:Class`) that a data agreement's field (`field`, its own by default: `Class.field` or
    `Class.*`) names when its comment is in a Python file: the class of that name its module declares or imports, a
    re-export followed to the class's own module (`MapHandle.defining_class`); None in any other case, and the agreement
    then holds a write of every class of that name."""
    if not owner.file.endswith('.py'):
        return None
    return graph.defining_class(f'{owner.module}:{(field or owner.name).rpartition(".")[0]}')


def _of_class(graph, row, cls):
    """Whether a data agreement whose field names the class `cls` (`_agreed_class`) holds the write `row` by its class
    (PEMELPM-318): a Python write bound to another class of the map is not held (an unrelated `tools/build.py`
    `Project` beside `app/domain.py`'s); every other write of the field is, as its name matches: one that names no
    class module (JS/TS, SQL, Prisma, a Python write matched by its field name alone), one whose class is not on the map,
    and any write when `cls` is None."""
    if cls is None or row.get('how') != 'attribute' or not row.get('owner'):
        return True
    found = graph.defining_class(f'{row["owner"]}:{row["model"]}')
    return found is None or found == cls


def holds_field(row, *, graph=None, cls=None):
    """Whether a write row can belong to a field agreement. A Python class agreement can also identify its class."""
    from .health import class_default
    named_only = row.get('how') == 'name'
    if class_default(row) or (named_only and row.get('language', 'python') != 'python'):
        return False
    if row.get('kind') == 'inplace' and row.get('how') != 'attribute':
        return False
    return cls is None or (row.get('form') != 'key' and _of_class(graph, row, cls))


def _held_writes(graph, owner, rows, field=None):
    """The writes of `rows` (those of the agreement's field, or of `field`) that a data agreement holds."""
    cls = _agreed_class(graph, owner, field)
    return [row for row in rows if holds_field(row, graph=graph, cls=cls)]


MATCHED_BY_NAME = ' (matched by field name only)'


def _name_only(row):
    return MATCHED_BY_NAME if row.get('how') == 'name' else ''


def owner_writes(change, index):
    """The `writer:` finding of each data owner's writers agreement that production code writes outside
    (`_writer_issue`); a test's own write is a fixture, not held to it (`_test_write`), and only its own class's writes
    are held, never a class-body default (`_held_writes`)."""
    found, written = Findings(ran={'writer'}), None
    tests = {path for (path,) in change.graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    for owner in (a for a in index.entries if a.kind == 'owner' and a.writers):
        if written is None:
            written = change.graph.writes(by_name=True)        # read once for every owner
        rows = [row for row in _held_writes(change.graph, owner, change.graph.writes_to(written, owner.name))
                if not row.get('unclear') and not _test_write(change.graph, row, tests)]
        outside = [row for row in rows if not _allowed(row, owner.writers)]
        if outside:
            found.issues.append(_writer_issue(change, owner, outside, _agreement_place(change.graph, owner, 'writers')))
    return found


def _member(ident):
    """The name the pair operation gives a function id: `named(ident)`, except that a JS/TS module-level callback
    (`module:<anonymous@L,C>...`, such as a route handler) keeps its outermost part: each handler is its own
    operation, not one `<module>` with every other handler of its file."""
    module, _, qual = ident.partition(':')
    head = qual.split('.')[0]
    return f'{module}:{head}' if head.startswith('<anonymous') else named(ident)


def _writer_names(graph, owner):
    """The functions of a writers agreement as its comment spells them (`projectService.create`, another file's
    `path:function`; `_spelled`), once each: what its step and its `fix:` line tell the code to call."""
    return list(dict.fromkeys(_spelled(graph, owner.module, writer) for writer in owner.writers))


INPLACE_AGREEMENTS = 'writers and together agreements hold changes in place since FlowGuard 6.0.0'


def _write_action(row, field):
    if row['kind'] == 'inplace':
        return f'changes {field} in place ({row["method"]})'
    return f'writes {field}'


def _writer_issue(change, owner, outside, where):
    """The `writer:` finding of one writers agreement: one member per function that writes the field outside it.
    The agreement is the current one, judged on the baseline code too (`Change.baseline_writes`, D2): a function is
    new (fresh) when it writes outside more often now than the baseline code did, so an agreement added over writes
    that were already there leaves them old."""
    from .health import Issue, LINES_ONLY
    now = {}
    for row in outside:
        now.setdefault(row_function(row), []).append(row)
    fresh = set()
    if change.baseline and change.baseline_paths():
        before = {}
        # The baseline's writes read once for every agreement (`writes_to` picks this one's field).
        for row in _held_writes(change.graph, owner, change.graph.writes_to(change.baseline_writes(by_name=True), owner.name)):
            if not row.get('unclear') and not _allowed(row, owner.writers):
                before.setdefault(row_function(row), Counter())[_write_key(row)] += 1
        fresh = {function for function, rows in now.items()
                 if any(count > before.get(function, Counter())[key] for key, count in Counter(map(_write_key, rows)).items())}
    # An old member of an agreement this change added broke none at task start (PEMELPM-254): its before line says what
    # its function did then.
    broken = '' if not change.baseline or _writers_at_start(change, owner) else \
        f'already wrote {owner.name} outside this agreement at task start; this change added the agreement'
    names = _writer_names(change.graph, owner)
    step = 'call ' + ' or '.join(names) + ' instead'
    parts = tuple((function, place(rows[0]),
                   _write_action(next((row for row in rows if row['kind'] == 'inplace'), rows[0]), owner.name)
                   + ' outside ' + ', '.join(names)
                   + (MATCHED_BY_NAME if any(_name_only(row) for row in rows) else ''), step)
                  for function, rows in sorted(now.items()))
    uncertain = tuple(_plain(row) for row in outside if _name_only(row))
    upgrade = (INPLACE_AGREEMENTS,) if any(row['kind'] == 'inplace' and row_function(row) not in fresh
                                          for row in outside) else ()
    return Issue(f'writer:{owner.name}', LINES_ONLY, f'writer {owner.name}',
                 f'{owner.name} is written outside its writers agreement ({where}): ' + '  '.join(place(rows[0]) for _, rows in sorted(now.items())),
                 step, frozenset(now), frozenset(row['file'] for row in outside),
                 family='writer', subject=f'writers {owner.name}', parts=parts, fresh=frozenset(fresh), broken=broken,
                 detail=(f'agreement: {where}', *uncertain, *upgrade,
                         'if the owner agrees that a function may write it, add it to that writers agreement'))


def _writers_at_start(change, owner):
    """Whether the flowguard comments at task start held a writers agreement of the field `owner` names: the baseline
    facts of each file this change alters (`Change.old_part`, a renamed file at its old path), the map's of every
    other file, as `loosened` reads them. Read once per change."""
    def compute():
        paths = change.baseline_paths()
        rows = [row for path, _, data in change.graph._kinds('anchors') if path not in paths for row in data.get('anchors', ())]
        rows += [row for path in sorted(paths) for row in change.old_part(path, 'anchors') or ()]
        return {row['name'].casefold() for row in rows if row['kind'] == 'owner' and row.get('writers')}
    return owner.name.casefold() in change.held('writers at start', compute)


def _call_tree(graph, node, depth=3, up=0, *, fold=named):
    """{function: how}: the function and what it calls, down `depth` levels (first `up` levels of callers, with
    `up`), each id folded by `fold` (`named`: a callback is its function's); JS/TS member calls are resolved by
    name ('name'). With `fold=_member` a module-level callback keeps its own id, and one that calls into the climb
    (which `graph.call_tree` reaches as its bare module, since it climbs to named functions) is a caller too, with
    what it calls `depth` levels down."""
    tree = {}
    def add(found, via='edge'):
        for ident, how in found.items():
            key = fold(ident)
            how = 'name' if 'name' in (via, how) else how
            tree[key] = 'name' if 'name' in (how, tree.get(key)) else how
    add(graph.call_tree(node, depth, up=up))
    if fold is _member and up:
        climbed = graph.call_tree(node, 0, up=up)
        _, upward = graph.call_index()
        for ident, how in climbed.items():
            for caller, edge in upward.get(ident, {}).items():
                key = _member(caller)
                if key != named(caller) and named(caller) in climbed and key not in tree:
                    add(graph.call_tree(key, depth), 'name' if 'name' in (how, edge) else 'edge')
    return tree


OPERATION = 'the same operation (3 caller levels, then 3 callee levels)'


def operation(graph, node, *, fold=named):
    """{named function: how} of the operation a function belongs to: its callers three levels up and what
    each of them calls three levels down, so a caller that writes one field through one helper and its
    partner through another is one operation. Pairs and deletes read the same tree; pairs name a module-level
    callback by itself (`fold=_member`)."""
    return _call_tree(graph, node, 3, up=3, fold=fold)


def creates(row):
    """Does a write row make a row (create, createMany, upsert's create branch, a nested create, SQL INSERT) rather
    than change one that exists?"""
    from .health import INSERTING
    return row['kind'] in INSERTING or row['kind'].startswith(('nested:create', 'nested:upsert:create', 'nested:connectOrCreate'))


def _holds(row, value):
    """Does a write hold a partner's `=value` (None: any value)? Its literal is compared as spelled: a bool or null
    by both languages' spellings, whichever language wrote it (`True`/`true`, `False`/`false`, `None`/`null`; the
    readers read each to the same Python value), a string or number by its text (`str`)."""
    if value is None:
        return True
    values = row.get('values') or ([row['value']] if 'value' in row else [])
    return any(value in _SPELLINGS.get(repr(item), (str(item),)) for item in values)


# The spellings of one written bool or null: a Python `True` and a TS/JS or SQL `true` are one value (PTW-G55-2).
_SPELLINGS = {'True': ('True', 'true'), 'False': ('False', 'false'), 'None': ('None', 'null')}


def _pair_function(row):
    """The member a write row is of in a pair: `row_function(row)`, or the module-level callback that holds a JS/TS
    write (`_member`)."""
    if row.get('language', 'python') != 'python' and row['function'] == '<module>' and '<anonymous' in row['node']:
        return _member(row['node'])
    return row_function(row)


def _same_call(a, b):
    return (a['file'], a['node'], a.get('call_line')) == (b['file'], b['node'], b.get('call_line'))


def _same_record(trigger, partner):
    """(holds, why not confirmed): may a partner write of the trigger's own function write the trigger's record (D20)?
    Yes in the same call. A create of the trigger's own model makes another record than the one the trigger's `where`
    selects, so it does not hold such a trigger. Otherwise yes when either call has no `where` (it makes a row); a
    `where` that cannot be read counts, not confirmed; else one model must select by the same text (another `id` is
    another record) and two models by different text (the same `{ id }` on two models names unrelated records)."""
    if _same_call(trigger, partner):
        return True, ''
    if 'selector' in trigger and 'selector' not in partner and creates(partner) \
            and trigger.get('accessor') == partner.get('accessor'):
        return False, ''
    if 'selector' not in trigger or 'selector' not in partner:
        return True, ''
    if trigger['selector'] is None or partner['selector'] is None:
        return True, 'its where cannot be read'
    return (trigger['selector'] == partner['selector']) == (trigger.get('accessor') == partner.get('accessor')), ''


def _exclusive(marks, others):
    """Do two lists of condition marks (`ecma.object_fields`: position and branch) put their writes in two branches of
    one conditional expression?"""
    branch = {mark[:-1]: mark[-1] for mark in marks}
    return any(branch.get(mark[:-1], mark[-1]) != mark[-1] for mark in others)


def _unconditional(trigger, partner):
    """(holds, why not confirmed) for a partner field the reader marks `conditional` (a spread or a branch of
    `c && {...}`, `c ? {...} : {...}`, `a || {...}`), D21: it holds the pair in the trigger's own call under the
    trigger's own conditions, never from the other branch of a conditional the trigger is written in; a trigger
    written always is not held by it; when the trigger is written under a condition too, the two conditions are not
    compared (a variable may tie them) and it counts, not confirmed."""
    marks = partner.get('conditional')
    if not marks:
        return True, ''
    if _same_call(trigger, partner):
        if _exclusive(trigger.get('conditional') or (), marks):
            return False, ''
        if set(marks) <= set(trigger.get('conditional') or ()):
            return True, ''
    return (True, 'it is written under another condition') if trigger.get('conditional') else (False, '')


def _held(trigger, function, tree, partners):
    """(held, (unconfirmed partner, why) or None): does a partner write [(row, member)] of the operation `tree` hold
    the trigger write of `function`? A partner of the same function must write the same record (`_same_record`),
    and a conditional partner field must be written whenever the trigger is (`_unconditional`)."""
    unconfirmed = None
    for partner, member in partners:
        if member not in tree:
            continue
        holds, why = _unconditional(trigger, partner)
        if holds and member == function:
            holds, record = _same_record(trigger, partner)
            why = why or record
        if holds and not why:
            return True, None
        if holds and unconfirmed is None:
            unconfirmed = (partner, why)
    return unconfirmed is not None, unconfirmed


class _Calls:
    """The baseline side of a pair: whom a baseline write row is of (`current`), and the callee-stability guard (`exact`).

    The baseline result is read with the current operation tree, which is exact for what a change adds (a larger tree
    only holds more) but not for what it takes away: a member missing its partner now may have been held at the
    baseline through a call that is gone. So a member is judged at the baseline only while its tree lost nothing;
    otherwise it counts as new (fail-closed red). The tree lost something when, at the baseline,

    - a function on it, in a file this change alters, called what it no longer calls, or a name its file now imports
      from elsewhere;
    - a function on it called a function this change removes;
    - code of a changed file (a function, a module-level callback, JS/TS module code) called the member or one of its
      callers up to two levels up, and no longer does.

    A call counts only where it may reach a function of the project as the map resolves calls (`reaches`). Test files
    take no part, as in the operation tree. A module-level callback has no stable id (its id says where it starts):
    its baseline counterpart is the callback of the same file with the same code and registration, or else the one
    registered so once on each side (`callbacks`). Not seen: an unchanged call whose target a changed file redirects
    by a re-export, or makes ambiguous by adding a function of the same name. Read once per change."""

    def __init__(self, change):
        self.change = change
        self._maps, self._groups, self._bindings, self._external, self._index = {}, {}, {}, {}, {}
        self._python, self._modules = {}, {}
        self._production = self._tests = self._targets = self._removed = self._defaults = self._by_id = None
        self._lost = self._by_name = None

    def python(self, file):
        """Is `file` Python (else JS/TS: calls never cross the two)?"""
        if file not in self._python:
            from flowguard.structure.readers.registry import language_for
            self._python[file] = language_for(file) == 'python'
        return self._python[file]

    def tests(self):
        """The map's test files."""
        if self._tests is None:
            self._tests = {path for (path,) in self.change.graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
        return self._tests

    def production(self):
        """The paths of `baseline_paths` a reader reads, test files left out."""
        if self._production is None:
            from flowguard.structure.readers.registry import language_for
            self._production = frozenset(path for path in self.change.baseline_paths() if language_for(path)
                                         and self.change.module(path) and path not in self.tests() and not is_test_file(path))
        return self._production

    # ---- module-level callbacks: the same one at the baseline and now ----------------------------------------

    def callbacks(self, file):
        """(baseline id -> current id, current id -> baseline id) of the module-level callbacks of a changed file. A
        baseline callback whose code (fingerprint) a current one has, registered the same way (`ecma.registration`,
        its `#n` aside), is that one, in file order; of the rest, a registration left once on each side pairs them.
        Any other callback is new, or gone."""
        if file not in self._maps:
            import re
            from flowguard.structure import store
            def listed(rows):
                return [(ident, re.sub(r'#\d+$', '', raw.get('callback') or ''), fp)
                        for ident, qual, fp, raw in rows if qual.startswith('<anonymous') and '.' not in qual]
            module = self.change.module(file)
            old = listed((f'{module}:{row["qual"]}', row['qual'], row['fp'], row.get('raw') or {})
                         for row in self.change.old_part(file, 'nodes') or ())
            now = listed((ident, qual, fp, store.unpack(raw) if raw else {}) for ident, qual, fp, raw in self.change.graph.con.execute(
                "SELECT id, qual, fp, raw FROM node WHERE file=? AND qual LIKE '<anonymous%' ORDER BY line", (file,)))
            forward, waiting = {}, {}
            for ident, label, fp in now:
                waiting.setdefault((label, fp), []).append(ident)
            for ident, label, fp in old:
                if waiting.get((label, fp)):
                    forward[ident] = waiting[(label, fp)].pop(0)
            taken = set(forward.values())
            rest_old = [(ident, label) for ident, label, _ in old if ident not in forward]
            rest_now = [(ident, label) for ident, label, _ in now if ident not in taken]
            left, right = Counter(label for _, label in rest_old), Counter(label for _, label in rest_now)
            for ident, label in rest_old:
                if label and left[label] == right[label] == 1:
                    forward[ident] = next(new for new, other in rest_now if other == label)
            self._maps[file] = forward, {new: ident for ident, new in forward.items()}
        return self._maps[file]

    def current(self, row):
        """The member a baseline write row is of, named as the current map names it (`_pair_function`): a module-level
        callback of a changed file by its counterpart (`callbacks`), or by an id no current function has."""
        function = _pair_function(row)
        if function == row_function(row) or row['file'] not in self.change.baseline_paths():
            return function
        return self.callbacks(row['file'])[0].get(function, function + ' (at the baseline)')

    # ---- what each caller of a file calls, and through which binding ----------------------------------------

    def module(self, file):
        """`Change.module(file)`, read once per file."""
        if file not in self._modules:
            self._modules[file] = self.change.module(file)
        return self._modules[file]

    def groups(self, file, *, old=False):
        """{key: names}: what the callers of one file call now or (`old`) at the baseline (`Change.calls`). The key is
        ('fn', id) for a named function, what its nested callbacks call folded in; ('cb', current id) for a module-level
        callback, a baseline one by its counterpart and ('gone', baseline id) without one; ('module', module) for JS/TS
        module code, which calls as a caller does (Python module code is no caller on the operation tree)."""
        if (file, old) not in self._groups:
            forward = self.callbacks(file)[0] if old else None
            found = {}
            for node, names in self.change.calls(file, old=old).items():
                module, _, qual = node.partition(':')
                if not qual:
                    if self.python(file):
                        continue
                    key = ('module', module)
                elif named(node).partition(':')[2]:
                    key = ('fn', named(node))
                elif forward is None:
                    key = ('cb', _member(node))
                else:
                    key = ('cb', forward[_member(node)]) if _member(node) in forward else ('gone', _member(node))
                found.setdefault(key, set()).update(names)
            self._groups[(file, old)] = found
        return self._groups[(file, old)]

    def of(self, file, ident, *, old=False):
        """[(key, names)] of `groups(file, old=)` that belong to the function `ident` of an operation tree: a named
        function with what it nests, a module-level callback, or (a bare module) its module code."""
        index = self._index.setdefault((file, old), {})
        if not index:
            index[None] = []
            for key, names in self.groups(file, old=old).items():
                if key[0] == 'fn':
                    module, _, qual = key[1].partition(':')
                    parts = qual.split('.')
                    for depth in range(1, len(parts) + 1):
                        index.setdefault(f'{module}:{".".join(parts[:depth])}', []).append((key, names))
                elif key[0] in ('cb', 'module'):
                    index.setdefault(key[1], []).append((key, names))
        return index.get(ident, [])

    def binding(self, file, key, name, *, old=False):
        """What binds the first name `name` of a call of the caller `key` of `file` now or at the baseline: a JS/TS
        import (the module as spelled, the name it imports), a Python import (`module:name` or `module`; a function's
        own import first); None when no import does."""
        if (file, old) not in self._bindings:
            facts = self.change.facts(file, old=old) or {}
            if facts.get('language') == 'python':
                data = facts.get('facts') or {}
                module = self.change.module(file) if old else self.change._modules.get(file)
                self._bindings[(file, old)] = dict(data.get('imports') or {}), {
                    f'{module}:{qual}': function.get('local_imports') or {} for qual, function in (data.get('functions') or {}).items()}
            else:
                self._bindings[(file, old)] = {row['alias']: (row['module'], row.get('name')) for row in facts.get('dependencies', ())
                                               if row.get('kind') == 'import' and row.get('alias')}, {}
        top, local = self._bindings[(file, old)]
        ident = key[1] if key[0] == 'fn' else ''
        while ident.partition(':')[2]:
            if name in local.get(ident, {}):
                return local[ident][name]
            module, _, qual = ident.partition(':')
            ident = f'{module}:{qual.rpartition(".")[0]}'
        return top.get(name)

    def lost(self):
        """{key: [(file, name, baseline binding)]}: per caller of the files this change alters (`production`), each
        name it called at the baseline and no longer calls, or now calls through another binding (an import from
        elsewhere)."""
        if self._lost is None:
            self._lost = {}
            for file in sorted(self.production()):
                now = self.groups(file)
                for key, names in self.groups(file, old=True).items():
                    for name in sorted(names):
                        head = name.split('.')[0]
                        then = self.binding(file, key, head, old=True)
                        if name not in now.get(key, ()) or then != self.binding(file, key, head):
                            self._lost.setdefault(key, []).append((file, name, then))
        return self._lost

    # ---- the functions a call may reach ------------------------------------------------------------------------

    def targets(self):
        """{(Python?, name): [target]}: the functions a call may reach, by language and the name a call ends in; a
        target is (id, file, qual, holder): each named function and method of the map outside test files, and each one
        this change removes (`removed`: of a production file it alters, at the baseline and no longer on the map)."""
        if self._targets is None:
            from flowguard.structure import store
            found, ids = {}, set()
            self._by_id = {}
            def add(ident, file, qual, data):
                target = (ident, file, qual, data.get('holder') or (qual.rpartition('.')[0] if '.' in qual else ''))
                name = data.get('member') or data.get('name') or qual.rpartition('.')[2].split('@')[0]
                found.setdefault((self.python(file), name), []).append(target)
                self._by_id[ident] = name, target
                return target
            for ident, file, qual, raw in self.change.graph.con.execute(
                    "SELECT id, file, qual, raw FROM node WHERE kind IN ('function', 'method')"):
                ids.add(ident)
                if file and '<anonymous' not in qual and file not in self.tests() and not is_test_file(file):
                    add(ident, file, qual, store.unpack(raw) if raw and not self.python(file) else {})
            self._removed = []
            for file in sorted(self.production()):
                module = self.change.module(file)
                for row in self.change.old_part(file, 'nodes') or ():
                    ident = f'{module}:{row["qual"]}'
                    if row['kind'] in ('function', 'method') and '<anonymous' not in row['qual'] and ident not in ids:
                        self._removed.append(add(ident, file, row['qual'], row.get('raw') or {}))
            self._targets = found
        return self._targets

    def removed(self):
        """The targets this change removes (`targets`)."""
        self.targets()
        return self._removed

    def defaults(self):
        """The targets each file exports as its default, which a default import calls by another name."""
        if self._defaults is None:
            exported = {path: data['exports'].get('default') for path, _, data in self.change.graph._kinds('exports')
                        if data.get('exports')}
            self._defaults = {target for (python, _), targets in self.targets().items() if not python for target in targets
                              if exported.get(target[1]) == target[2]}
        return self._defaults

    def candidates(self, file, name, binding, among=None):
        """The targets a call `name` of `file` with this binding of its first name may reach by name: those of its
        language its last name names, or, through a JS/TS default import, those exported as a default. `among`
        narrows them."""
        if isinstance(binding, tuple) and binding[1] == 'default' and '.' not in name:
            found = self.defaults()
        else:
            found = self.targets().get((self.python(file), name.rpartition('.')[2]), ())
        return [target for target in found if among is None or target in among]

    def _ecma_external(self, file, module):
        """Is the JS/TS import of `module` (as spelled) in `file` one of a package outside the project: not relative,
        and the map resolves the file's current imports of it nowhere? False for one the file no longer has."""
        if (file, module) not in self._external:
            rows = [row for row in (self.change.facts(file) or {}).get('dependencies', ()) if row.get('module') == module]
            self._external[(file, module)] = bool(rows) and not module.startswith(('.', '/')) \
                and all(row.get('resolved') is None for row in rows)
        return self._external[(file, module)]

    def reaches(self, name, file, binding, target):
        """May the call `name` (as spelled) of `file`, its first name bound by `binding`, reach the function `target`
        (one of `candidates`) as the map resolves calls? JS/TS (the import links and `MapHandle.call_index`): through
        the import that binds its first name, when that imports the target or its holder (a namespace or a default
        import: any), never into a package outside the project; else by name within the target's package, a
        `holder.name` call only to that holder's function when a function of the project has that holder; a Prisma
        client call never. Python (the store's links): through the import, into its module or below; else a plain
        name into the caller's own module, an attribute call anywhere."""
        from flowguard.structure.readers.ecma import PRISMA_READS, PRISMA_WRITES
        ident, place, qual, holder = target
        parts = name.split('.')
        if self.python(file) != self.python(place):
            return False
        if self.python(file):
            module = ident.partition(':')[0]
            if binding is not None:
                bound = binding.partition(':')[0]
                return module in (bound, binding.replace(':', '.')) or module.startswith(bound + '.')
            return len(parts) > 1 or self.module(file) == module
        if len(parts) >= 3 and parts[-1] in PRISMA_WRITES | PRISMA_READS:
            return False
        if binding is not None:
            module, imported = binding
            return not self._ecma_external(file, module) and (imported in ('*', 'default', None, holder)
                                                              or imported == qual.split('.')[0].split('@')[0])
        if self.change.graph.package(file) != self.change.graph.package(place):
            return False
        receiver = parts[-2] if len(parts) > 1 else ''
        return receiver in ('', 'this') or holder == receiver \
            or not any(other[3] == receiver for other in self.targets().get((False, parts[-1]), ()))

    def _reached(self, file, name, binding, among=None):
        return next((target[0] for target in self.candidates(file, name, binding, among)
                     if self.reaches(name, file, binding, target)), None)

    # ---- the guard -----------------------------------------------------------------------------------------------

    def exact(self, tree, function):
        """(exact, why): may the member `function` be judged at the baseline with its current operation `tree`? Not
        when the tree lost a call (see the class)."""
        change, lost, removed = self.change, self.lost(), set(self.removed())
        for ident in tree:
            file = change.path_of(ident.partition(':')[0])
            if file is None or file in self.tests() or is_test_file(file):
                continue
            changed = file in change.baseline_paths()
            if file in self.production():
                for key, _ in self.of(file, ident, old=True):
                    for place, name, binding in lost.get(key, ()):
                        if (reached := self._reached(place, name, binding)) is not None:
                            return False, f'{ident} no longer calls {name} as it did at the baseline ({reached})'
            if removed:
                for key, names in self.of(file, ident, old=changed):
                    for name in sorted(names):
                        binding = self.binding(file, key, name.split('.')[0], old=changed)
                        if (reached := self._reached(file, name, binding, removed)) is not None:
                            return False, f'{ident} calls {reached}, which this change removes'
        if self._by_name is None:
            self._by_name = {}                    # the lost calls by the name they end in; a default import's by None
            for items in lost.values():
                for place, name, binding in items:
                    default = isinstance(binding, tuple) and binding[1] == 'default' and '.' not in name
                    self._by_name.setdefault(None if default else (self.python(place), name.rpartition('.')[2]), []).append(
                        (place, name, binding))
        for ident in change.graph.call_tree(function, 0, up=2):
            if ident not in self._by_id:          # a callback, module code or a test: no call reaches it by name
                continue
            name, target = self._by_id[ident]
            calls = self._by_name.get((self.python(target[1]), name), [])
            calls = calls + (self._by_name.get(None, []) if target in self.defaults() else [])
            for place, spelled, binding in calls:
                if self.reaches(spelled, place, binding, target):
                    return False, f'{place} no longer calls {ident} ({spelled})'
        return True, ''


class _TargetWrites:
    """The rows of `rows` (write rows) that write a target (`_writes_target`), in their order, each target's kept: only
    the rows that name the target's model, table, field or column (`_write_names`) are judged, as no other row can
    write it."""

    def __init__(self, rows, models):
        from flowguard.structure.api import _write_names
        self.rows, self.models, self.named, self.held = rows, models, {}, {}
        for at, row in enumerate(rows):
            names, fields = _write_names(row)
            for name in names | fields:
                self.named.setdefault(name, []).append(at)

    def __call__(self, target):
        from flowguard.structure.api import _writes_target
        if target not in self.held:
            head, dot, tail = target.rpartition('.')
            near = set(self.named.get(head.casefold(), ())) | set(self.named.get(tail.casefold(), ())) if dot \
                else self.named.get(tail.casefold(), ())
            self.held[target] = [self.rows[at] for at in sorted(near) if _writes_target(self.rows[at], target, self.models)]
        return self.held[target]


def _pair_place(row):
    """'path:symbol' of a write's function; 'path:line' for a module-level write or callback."""
    return f'{row["file"]}:{row["function"] if row["function"] != "<module>" else row["line"]}'


def _pair_step(row, partner):
    if row['function'] != '<module>':
        return f'also write {partner} in {row["function"].rpartition(".")[2]}'
    return f'also write {partner} in the callback of {row["callback"]}' if row.get('callback') else \
        f'also write {partner} in the code at line {row["line"]}'


class _Pairs:
    """The writes a together agreement holds and those that miss a partner, read once per change: what `owner_pairs`
    reports and what `show NAME` of the agreement marks (`show_lines`), one reading for both."""

    def __init__(self, change):
        self.change = change
        self.tests = {path for (path,) in change.graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
        self.trees, self.every, self.callers = {}, {}, {}

    def writes(self, target, *, old=False):
        """`graph.writes(target, by_name=True)` (`old`: `Change.baseline_writes`), every row read once per side."""
        change = self.change
        if old not in self.every:
            self.every[old] = _TargetWrites(change.baseline_writes(by_name=True), change.baseline_definitions().models
                                            if change.baseline_paths() else change.graph._models()) if old else \
                _TargetWrites(change.graph.writes(by_name=True), change.graph._models())
        return self.every[old](target)

    def tree_of(self, function):
        if function not in self.trees:
            self.trees[function] = operation(self.change.graph, function, fold=_member)
        return self.trees[function]

    def caller_levels(self, function):
        """Callers up to three edges away, ordered by the first level that reaches them."""
        if function not in self.callers:
            levels = {}
            for depth in range(1, 4):
                for caller in _call_tree(self.change.graph, function, 0, up=depth, fold=_member):
                    if caller != function:
                        levels.setdefault(caller, depth)
            self.callers[function] = levels
        return self.callers[function]

    def partner_details(self, owner, pair, target, written, value, members):
        partners = self.partners(owner, target, self.writes(written), value)
        details = []
        for function, held in members.items():
            operation = self.tree_of(function)
            for row in partners:
                if row['file'] in self.tests or is_test_file(row['file']):
                    continue
                writer = _pair_function(row)
                location = f'{row["file"]}:{row["line"]}'
                if writer not in operation:
                    details.append(f'{pair} is written by {row["function"]} ({location}), outside the operation of '
                                   f'{held["function"]} (callers 3 up / 3 down)')
                if writer == function:
                    continue
                first, second = self.caller_levels(function), self.caller_levels(writer)
                common = first.keys() & second.keys()
                if common:
                    caller = min(common, key=lambda node: (first[node] + second[node], node))
                    place = self.change.graph.node(caller)
                    shown = f'{place["qual"]} ({place["file"]}:{place["line"]})' if place else caller
                    details.append(f'nearest common caller of {held["function"]} and {row["function"]}: {shown}')
        return list(dict.fromkeys(details))

    def triggers(self, owner, written):
        """The writes of `written` the agreement holds: production code of its own class, its `on=` kind, outside
        `except=`, never a class-body default (`_held_writes`)."""
        alone = [item.partition('(')[0] for item in owner.alone]
        return [row for row in _held_writes(self.change.graph, owner, written)
                if not row.get('unclear') and row['file'] not in self.tests and not is_test_file(row['file'])
                and (not owner.on or creates(row) == (owner.on == 'create')) and not _allowed(row, alone)]

    def partners(self, owner, target, rows, value):
        """The writes of `rows` that write the partner `target` (its `=value`) as the agreement names its class
        (`_held_writes`)."""
        return [row for row in _held_writes(self.change.graph, owner, rows, target)
                if not row.get('unclear') and _holds(row, value or None)]

    def misses(self, owner):
        """[(pair, missing, members, unconfirmed, calls)] of each partner some held write misses: the write rows that
        miss it in their order, {function: its first such row}, {function: (row, (partner row, why))} of a hold that
        counts but is not confirmed, and {id(row): whether its operation was read through calls resolved by name}."""
        rows = self.triggers(owner, self.writes(owner.name))
        found = []
        for pair in owner.pairs:
            target, _, value = pair.partition('=')
            model, _, column = target.rpartition('.')
            now = [(row, _pair_function(row)) for row in self.partners(owner, target, self.writes(model if column == '*' else target), value)]
            missing, calls, members, unconfirmed = [], {}, {}, {}
            for row in rows:
                function = _pair_function(row)
                tree = self.tree_of(function)
                held, unsure = _held(row, function, tree, now)
                if not held:
                    missing.append(row)
                    members.setdefault(function, row)
                    calls[id(row)] = 'name' in tree.values() or row.get('language', 'python') != 'python'
                elif unsure is not None:
                    unconfirmed.setdefault(function, (row, unsure))
            if missing:
                found.append((pair, missing, members, unconfirmed, calls))
        return found


def owner_pairs(change, index):
    """`together A B`: each write of a registered field also writes its partner in the same operation
    (`operation`: callers three levels up, then three levels down from them; a JS/TS module-level callback is an
    operation of its own), unless its function is listed in `except=` (`alone`); `on=update` holds only the writes that change
    a row (`on=create` only those that make one, `creates`). A partner of the trigger's own function holds it only
    for the same record (`_same_record`), and a conditional partner field only under the trigger's own condition
    (`_unconditional`). A test's fixture write is not held to the pair.

    One `pair:A>B` finding per agreement and partner, one part per function that misses it (`_pair_function`).
    A part is fresh (this change added it) unless the baseline result has it: the current registration applied to
    the baseline code (the writes of every changed file at the baseline, `Change.baseline_writes`, a module-level
    callback by its counterpart), judged with the current operation tree, and only while that tree lost no call the
    baseline had (`_Calls`; else the part is fresh, fail-closed). Without a baseline nothing is fresh.

    The finding's detail notes a hold that counts but is not confirmed (a `where` that cannot be read, D20; two
    conditions not compared, D21) for each function that has one; an agreement whose every trigger is held has no
    finding, so such a note shows only beside a member that misses its partner."""
    from .health import Issue
    found = Findings()
    pairs, guard = _Pairs(change), _Calls(change)
    for owner in (a for a in index.entries if a.kind == 'owner' and a.pairs):
        for pair, missing, members, unconfirmed, calls in pairs.misses(owner):
            target, _, value = pair.partition('=')
            model, _, column = target.rpartition('.')
            written = model if column == '*' else target
            def where(rows):
                return '  '.join(f'{row["file"]}:{row["line"]} {row["function"]}' for row in rows) \
                    + ('(JS/TS calls resolved by name)' if any(calls[id(row)] for row in rows) else '') \
                    + {'update': '(updates only)', 'create': '(creates only)'}.get(owner.on, '')
            step = (f'write the paired value; an except=path:function(reason) on the together agreement (comment at '
                    f'{_agreement_place(change.graph, owner, "pairs")}) would loosen it, which is the owner\'s decision')
            fresh, detail = set(), []
            if change.baseline:
                then = pairs.triggers(owner, pairs.writes(owner.name, old=True))
                then_partners = [(row, guard.current(row)) for row in pairs.partners(owner, target, pairs.writes(written, old=True), value)]
                for function, row in members.items():
                    old = [item for item in then if guard.current(item) == function and
                           (item['kind'] == 'inplace') == (row['kind'] == 'inplace')]
                    if not old or all(_held(item, function, pairs.tree_of(function), then_partners)[0] for item in old):
                        fresh.add(function)
                        continue
                    exact, why = guard.exact(pairs.tree_of(function), function)
                    if not exact:
                        fresh.add(function)
                        detail.append(f'{_pair_place(row)} counts as new: {why}, so its baseline cannot be read')
            partner = model if column == '*' else pair
            scope = {'update': ' (updates only)', 'create': ' (creates only)'}.get(owner.on, '')
            detail += [f'{_pair_place(row)}: {_pair_place(unsure)} writes {pair}, but {why}: not confirmed'
                       for row, (unsure, why) in unconfirmed.values()]
            detail += [_plain(row) for row in missing if _name_only(row)]
            detail += pairs.partner_details(owner, pair, target, written, value, members)
            if any(calls.values()):
                detail.append('JS/TS calls resolved by name')
            if any(row['kind'] == 'inplace' and function not in fresh for function, row in members.items()):
                detail.append(INPLACE_AGREEMENTS)
            found.issues.append(Issue(
                f'pair:{owner.name}>{pair}', 2, f'pair {owner.name}',
                f'missing paired write: {where(missing)} writes {owner.name}; {OPERATION} does not write {pair}',
                step, frozenset(row_function(row) for row in missing), frozenset(row['file'] for row in missing),
                family='pair', subject=f'together {owner.name}',
                parts=tuple((function, _pair_place(row), f'{_write_action(row, owner.name)} without {pair}{scope}{_name_only(row)}',
                             _pair_step(row, partner))
                            for function, row in members.items()),
                fresh=frozenset(fresh), detail=tuple(detail)))
    return found


# ---- declarations of one name that differ -------------------------------------------------------------

def _declarations(graph):
    """Named value sets the map reads: union type aliases (`type X = 'a' | 'b'`, `X = Literal[...]`) and
    Python enums; {name: [(file, line, values)]}."""
    from flowguard.structure import decide
    from . import anchors
    from flowguard.structure.readers.registry import ECMA, language_for
    found, sets = {}, {}
    for row in graph.declarations():          # JS/TS: unions, `as const` arrays and objects, `new Set`, aliases
        found.setdefault(row['name'], []).append((row['file'], row['line'], frozenset(row['values'])))
    for row in graph.literals(contexts={'union'}):
        if row.get('declaration') and language_for(row['file']) not in ECMA:
            item = sets.setdefault((row['declaration'], row['file']), [row['line'], set()])
            item[0] = min(item[0], row['line'])
            item[1].add(row['value'])
    for (name, file), (line, values) in sets.items():
        found.setdefault(name, []).append((file, line, frozenset(values)))
    from flowguard.structure import store
    for ident, file, line, sig, raw in graph.con.execute("SELECT id,file,line,sig,raw FROM node WHERE kind='class' AND file LIKE '%.py'"):
        if store.unpack(raw).get('enum') or {base.rpartition('.')[2] for base in decide.class_bases(sig or '')} & anchors._ENUM_BASES:
            module, _, cls = ident.partition(':')
            values = frozenset(folded[1] for key, folded in graph._value_env(module).items() if key.startswith(cls + '.')
                               and '.' not in key[len(cls) + 1:] and folded and folded[0] in ('str', 'num'))
            if values:
                found.setdefault(cls.rpartition('.')[2], []).append((file, line, values))
    return found


def declarations_differ(change):
    """Two declarations of one name (union type or enum) with different members, and the declarations of one
    database field (`MapHandle.field_declarations`: each Prisma schema's enum, each SQL CHECK, a JS/TS
    declaration of the enum's name) with different values: a `declarations:` finding of the files declaring it, new
    when a file declares that name otherwise than the baseline code did (`_declared`); a SQL file touches a field's
    finding only where this change edits the statements of the field's table (`health.sql_touched`, gate-7)."""
    found = Findings()
    found.ran.add('declarations')
    named, fields = _declarations(change.graph), change.graph.field_declarations()
    for name, items in sorted([*named.items(), *fields.items()]):
        if len(items) < 2 or len({values for _, _, values in items}) < 2:
            continue
        found.issues.append(_declarations_issue(change, name, items, field=name in fields))
    return found


def _declarations_issue(change, name, items, *, field=False):
    from .health import Issue, LINES_ONLY, _leave
    ordered = sorted(items)
    def declared(values):
        return ' | '.join(map(repr, sorted(values, key=repr)))
    (first, line, values), rest = ordered[0], ordered[1:]
    what = f'declares {declared(values)}; ' + '; '.join(f'{file}:{at} declares {declared(other)}' for file, at, other in rest)
    files = frozenset(file for file, _, _ in items)
    fresh = bool(change.baseline) and bool(change.baseline_paths()) and any(
        _declared(change, name, file, field=field, then=True) != _declared(change, name, file, field=field, then=False)
        for file in sorted(files))
    if field:           # a SQL file touches a field's declarations where this change edits its table's statements
        from .health import sql_touched
        model = name.partition('.')[0]
        tables = {table for table, models in change.graph._models().by_table.items() if model in models}
        files = sql_touched(change, files, tables | {model.casefold()})
    finding = f'declarations:{name}'
    own_step = f'these declarations differ in their values; whether they must differ is the owner\'s decision; {_leave(finding)}'
    return Issue(finding, LINES_ONLY, f'declarations {name}', f'declarations differ: {name}: {first}:{line} {what}',
                 own_step, frozenset(), files, family='declarations', subject=f'declarations {name}',
                 parts=(('', f'{first}:{line}', what, own_step),), fresh=frozenset({''}) if fresh else frozenset())


def _declared(change, name, file, *, field, then):
    """What `file` declares for the declarations finding `name`, positions aside, as the code stands now or (`then`)
    stood at the baseline (its baseline bytes, and the baseline's sets, constants and models: an alias or an enum
    member resolves as it did then): for a set name (`_declarations`), its exported JS/TS sets (an alias with the
    values it names), its Python `Literal` union members and the member values of its Python enums; for a
    database field `Model.field` (`MapHandle.field_declarations`), the type the file's Prisma models give the
    field and the members of the Prisma enums typing it, its CHECK values on the field's column and the exported
    JS/TS sets named like those enums. Only the name's own declarations count: a set, a model or a CHECK added
    beside them leaves the finding as old as it was. Read once per file, name and side."""
    def held():
        from flowguard.structure import decide
        from . import anchors
        graph = change.graph
        definitions = change.baseline_definitions() if then else None
        sets = definitions.sets if then else graph._ts_sets()
        models = definitions.models if then else graph._models()
        old = then and file in change.baseline_paths()          # else the file's code is the map's on both sides
        facts = change.old_facts(file) if old else change.held(('facts now', file), lambda: graph.file_facts(file) or {})

        def ts(names):
            out = []
            for row in facts.get('value_sets') or ():
                if row['name'] in names and row.get('exported'):
                    values = sorted({repr(tuple(other['values'])) for other in sets.get(row['of'], ()) if other['kind'] != 'alias'}) \
                        if row['kind'] == 'alias' else repr(tuple(row['values']))
                    out.append(('ts', row['name'], row['kind'], repr(values)))
            return out
        if field:
            model, _, column = name.partition('.')
            enums = {item['type'] for description in models.by_name.get(model, ()) for item in description['fields']
                     if item['name'] == column}
            schema = facts.get('schema') or {}
            out = ts(enums)
            if schema.get('kind') == 'prisma':
                out += [('type', item['type']) for block in schema.get('models', ()) if block['name'] == model
                        for item in block['fields'] if item['name'] == column]
                out += [('enum', block['name'], tuple(member['name'] for member in block['fields']))
                        for block in schema.get('enums', ()) if block['name'] in enums]
            elif schema.get('kind') == 'sql':
                for item in [*schema.get('tables', ()), *schema.get('changes', ())]:
                    table = item.get('name') or item['table']
                    for check in item.get('checks', ()):
                        found = models.column_field(model, check['column']) if models.table_model(table) == model else None
                        if found is not None and found['name'] == column:
                            out.append(('check', table.casefold(), check['column'].casefold(), tuple(check['values'])))
            return sorted(out)
        out = ts({name})
        out += [('union', repr(value)) for value in sorted({repr(row['value']) for row in facts.get('literals') or ()
                                                            if row.get('context') == 'union' and row.get('declaration') == name})]
        module = change.module(file)
        classes = [(node['qual'], node.get('sig')) for node in facts.get('nodes', ()) if node['kind'] == 'class'] if old \
            else [(qual, sig) for qual, sig in graph.con.execute("SELECT qual, sig FROM node WHERE file = ? AND kind = 'class'", (file,))]
        env = (definitions.env(module) if then else graph._value_env(module)) if module and classes else {}
        for qual, sig in classes:
            if qual.rpartition('.')[2] == name and {base.rpartition('.')[2] for base in decide.class_bases(sig or '')} & anchors._ENUM_BASES:
                out.append(('enum', tuple(sorted(repr(folded[1]) for key, folded in env.items() if key.startswith(qual + '.')
                                                 and '.' not in key[len(qual) + 1:] and folded and folded[0] in ('str', 'num')))))
        return sorted(out)
    return change.held(('declared', name, file, field, then), held)


def _counted(number, noun, plural=None):
    """`1 reader`, `2 readers`, `1 copy`, `3 copies`: a count with its noun in the number it needs."""
    return f'{number} ' + (noun if number == 1 else plural or noun + 's')


# ---- what this change loosened, and the fields it newly writes (4.3) ----------------------------------


def _agreements(rows, modules, moved=None):
    """The agreements of these `anchors` fact rows: {field: {'writers': {writer: row}, 'pairs': {partner: row},
    'alone': {function: row}, 'on': {on: row}}} of the data agreements (writers, together), and {(name, function):
    [rows]} of the same-name copies (`same`, `same NAME ref`). A position is the function it resolves to
    (`module:function`; a Python position in another file keeps its path, which `modules`, {path: module}, maps), so
    a comment moved to another file means the function of that file it now names; `moved` maps the module of a file
    renamed away to its new module."""
    moved = moved or {}

    def resolved(position):
        target, _, qual = position.rpartition(':')
        target = modules.get(target, target)
        return moved.get(target, target) + ':' + qual
    data, same = {}, {}
    for row in rows:
        if row['kind'] == 'owner' and not row.get('qual'):
            item = data.setdefault(row['name'], dict(writers={}, pairs={}, alone={}, on={}))
            for writer in row.get('writers', ()):
                item['writers'].setdefault(resolved(writer), row)
            for partner in row.get('pairs', ()):
                item['pairs'].setdefault(partner, row)
            for exception in row.get('alone', ()):
                item['alone'].setdefault(resolved(exception.partition('(')[0]), row)
            if row.get('pairs'):
                item['on'].setdefault(row.get('on') or '', row)
        elif row['kind'] in ('sensor', 'literal'):
            same.setdefault((row['name'], resolved(row['module'] + ':' + row['qual'])), []).append(row)
    return data, same


def _moved_modules(change, paths, current, before):
    """{old module: new module} of the files this change renames: those Git reports renamed (`Change.renamed`, a
    staged rename), and a file deleted beside one added whose comments (`current`, {path: rows}) are the baseline
    file's (`before`, {path: rows} of `paths` at the baseline), up to the file and module they name (a file moved
    without Git, its comments with it). The rows are a file's `anchors` facts and its removed 4.2 comments as written
    (`_stated`)."""
    moved = {change.module(old): change._modules[new] for old, new in change.renamed().items()
             if new in change._modules and change.module(old)}

    def shape(rows, module):
        def own(value):
            return value.replace(module + ':', '<own>:') if isinstance(value, str) else \
                tuple(own(part) for part in value) if isinstance(value, (list, tuple)) else value
        return repr(sorted(repr(sorted((key, own(value)) for key, value in row.items()
                                       if key not in ('file', 'module', 'line', 'target_line', 'source_digest')
                                       and not (row.get('kind') == 'literal' and key in ('literal', 'values'))))
                           for row in rows))
    gone = {}
    for path in sorted(paths):
        module = change.module(path)
        if path not in change._modules and module and module not in moved and (rows := before[path]):
            gone.setdefault(shape(rows, module), []).append(module)
    added = {}
    for path in sorted(change.files - set(change.renamed().values())):
        if current.get(path) and change.old_text(path) is None:
            added.setdefault(shape(current[path], change._modules[path]), []).append(change._modules[path])
    for key, modules in gone.items():
        if len(modules) == 1 and len(added.get(key, ())) == 1:
            moved[modules[0]] = added[key][0]
    return moved


def _stated(locate, path, module, issues, read):
    """(rows, comments) of one file's removed 4.2 comments: the `anchors` rows their steps state (`anchors.stated`),
    each step read again with the whole map's functions (`locate`, as `anchors.collect` reads it:
    `anchors._relocated`), and each comment as written ({'removed': text}, which names no file: a file moved without
    Git compares by them, `_moved_modules`). `issues` are the file's `anchor_issues` facts; `read()` gives its text and
    its reader's node rows, read only when it holds a removed comment."""
    from .anchors import _REMOVED_HEAD, Issue, _lines, _relocated, stated
    removed = [Issue(**value) for value in issues if value['code'] == 'removed']
    if not removed:
        return [], []
    text, nodes = read()
    lines = _lines(text)
    head = _REMOVED_HEAD['#' if path.endswith('.py') else '//']
    written = [{'removed': found[0].strip()} for issue in removed if 0 < issue.line <= len(lines)
               and (found := head.search(lines[issue.line - 1]))]
    return stated([_relocated(issue, lines, module, locate) for issue in removed], text, path, module, functions=nodes,
                  is_test=is_test_file(path)), written


def loosened(change, index):
    """What this change loosened in the agreements of its `flowguard:` comments (D9), each a `loosened` line: an
    `except=` added, also in a new together; a together partner removed (the whole agreement too); an
    `on=` added to or changed in a together that stays; a writer added to a writers agreement that stays; a writers
    agreement removed; a `same NAME` removed from a function or constant. A 4.2 spelling binds no agreement in 5.0 (it is red at
    its line, `anchors._removed`); here alone, at the baseline and now, it compares as the agreement its red's step
    states (`_stated`), so a rewrite as that step says loosens nothing, while deleting the 4.2 line, or rewriting or
    editing it looser, is loosened as deleting or loosening its rewrite is. The baseline's comments are the old
    `anchors` and `anchor_issues` facts of the files this change edits, deletes or renames away, beside the map's for
    every other file. Positions compare
    as the functions they resolve to, a renamed file's by its new module (`_moved_modules`): a comment moved beside
    another function of the name it spells now names that function. A file moved without Git and edited in its
    comments too is a file deleted and one added."""
    from .signals import LOOSENED_STEP, Line
    found = Findings()
    paths = change.baseline_paths() if change.baseline else frozenset()
    excluded, unknown = change.newly_excluded() if change.baseline else ({}, ())
    found.lines.extend(unknown)
    if not paths and not excluded:
        return found
    from flowguard.structure import store
    from .anchors import _graph_locator, comment_agreements
    graph = change.graph
    # a 4.2 bare name means the functions of that name in the map, at the baseline too, as the step 5.0 prints names them;
    # a file this change takes out of the map keeps the module it had, on both sides
    modules = {path: change.module(path) for path in paths if change.module(path)} | excluded | change._modules
    locate = _graph_locator(graph, modules)

    def nodes(path):
        """The map's functions of a JS/TS file as its reader's node rows (`anchors.foreign_owners` reads them)."""
        return [dict(qual=qual, kind=kind, line=line, raw=store.unpack(raw) if raw else {})
                for qual, kind, line, raw in graph.con.execute("SELECT qual, kind, line, raw FROM node WHERE file = ? AND kind IN "
                                                               "('function', 'method') ORDER BY nid", (path,))]
    # The map's paths as this handle read them (`_kinds`); a path the map no longer holds (another run rebuilt the
    # shared cache) or the disk lost (deleted during a test run) has no current agreements.
    kinds = [(path, error, data if path in change._modules and (graph.root / path).is_file() else {})
             for path, error, data in graph._kinds('anchors', 'anchor_issues')]

    def stated_now(path, data):
        return _stated(locate, path, modules.get(path), data.get('anchor_issues', ()), lambda: (
            read_source(graph.root / path), () if path.endswith('.py') else nodes(path)))
    edited = {path: stated_now(path, data) for path, _, data in kinds if path in paths}
    current = {path: [*data.get('anchors', ()), *edited[path][1]] for path, _, data in kinds if path in paths}
    before, then_rows = {}, {}
    for path in sorted(paths):
        rows, written = _stated(locate, path, change.module(path), change.old_part(path, 'anchor_issues') or (),
                                lambda path=path: (read_source(graph.root / path, data=graph._baseline_bytes(change.baseline, path)),
                                                   () if path.endswith('.py') else change.old_part(path, 'nodes')))
        then_rows[path] = [*(change.old_part(path, 'anchors') or ()), *rows]
        before[path] = [*(change.old_part(path, 'anchors') or ()), *written]
    moved = _moved_modules(change, paths, current, before)
    # A file this change leaves alone states the same rows at the baseline and now: its 4.2 comments are read only when
    # they name a field or NAME a file it alters names too, or a renamed module could read them otherwise (`moved`).
    names = {row['name'] for rows in then_rows.values() for row in rows} | {
        row['name'] for path, _, data in kinds if path in paths for row in [*data.get('anchors', ()), *edited[path][0]]}
    old_rows, new_rows = [], []
    for path, _, data in kinds:
        if path in paths:
            rows = edited[path][0]
        elif moved or names.intersection(issue['name'] for issue in data.get('anchor_issues', ())
                                         if issue['code'] == 'removed'):
            rows = stated_now(path, data)[0]
        else:
            rows = []
        rows = [*data.get('anchors', ()), *rows]
        new_rows.extend(rows)
        if path not in paths:
            old_rows.extend(rows)
    for path in sorted(paths):
        old_rows.extend(then_rows[path])
    for path, module in sorted(excluded.items()):
        # A file the baseline's map read and this change's exclude takes out of the map: its agreements are gone from
        # it. Python's are its baseline facts (the stdlib reader); another file's comment lines are read as text, so
        # a grammar the map no longer needs is never loaded for it (R85).
        data = graph._baseline_bytes(change.baseline, path)
        if path.endswith('.py'):
            rows, _ = _stated(locate, path, module, graph._baseline_part(change.baseline, path, module, 'anchor_issues',
                                                                         is_test_file(path)) or (),
                              lambda path=path, data=data: (read_source(graph.root / path, data=data), ()))
            old_rows.extend([*(graph._baseline_part(change.baseline, path, module, 'anchors', is_test_file(path)) or ()),
                             *rows])
        else:
            old_rows.extend(comment_agreements(read_source(graph.root / path, data=data), module, path,
                                               is_test=is_test_file(path)))
    (then, same_then), (now, same_now) = _agreements(old_rows, modules, moved), _agreements(new_rows, modules)
    files = {module: path for path, module in modules.items()}

    def spelled(position, row):
        """A position as the comment at `row` spells it: a function of its own file bare, another's path:function."""
        target, _, qual = position.rpartition(':')
        return qual if target == row['module'] else f'{files.get(target, target)}:{qual}'

    def line(key, text, row, function='', *, detail=(), suffix=''):
        place = f'{row["file"]}:{row["line"]}'
        if row['file'] in excluded:
            text += ' (its file is now excluded by [tool.flowguard] exclude)'
        found.lines.append(Line('loosened', f'loosened:{key}', function, text + suffix, LOOSENED_STEP, (place,),
                                (f'comment at {place}', *detail)))

    def added(new, old):
        """The positions of `new` the baseline's `old` did not allow."""
        return sorted(new.keys() - old.keys())

    pairs = None
    for name in sorted(then.keys() | now.keys()):
        old, new = then.get(name), now.get(name)
        if new is not None:
            for exception in added(new['alone'], old['alone'] if old else {}):
                row = new['alone'][exception]
                if pairs is None:
                    pairs = _Pairs(change)
                source = read_source(graph.root / row['file']).splitlines()[row['line'] - 1]
                agreement = source.partition('flowguard:')[2].strip()
                module, _, qual = exception.partition(':')
                excluded_name = f'{files.get(module, module)}:{qual}'
                owners = [owner for owner in index.named(name) if owner.kind == 'owner' and owner.pairs
                          and owner.file == row['file'] and any(value.partition('(')[0] == exception for value in owner.alone)]
                held = {}
                for owner in owners:
                    for write in pairs.triggers(owner, pairs.writes(owner.name)):
                        member = graph.node(_pair_function(write))
                        if member is not None and member['qual'] != '<module>':
                            held[member['id']] = f'{member["qual"]} ({member["file"]}:{member["line"]})'
                line(f'except:{name}:{exception}', f'except={spelled(exception, row)} added to together {name}', row,
                     detail=(f'agreement: {agreement}', f'excepted: {excluded_name}',
                             'still held: ' + (', '.join(held.values()) if held else 'no resolved writers')))
        if old is not None and old['pairs']:
            if new is None or not new['pairs']:
                line(f'together:{name}', f'together {name} {",".join(old["pairs"])} removed', next(iter(old['pairs'].values())))
            else:
                for partner in sorted(old['pairs'].keys() - new['pairs'].keys()):
                    line(f'partner:{name}:{partner}', f'{partner} removed from together {name}', old['pairs'][partner])
                for on in sorted(set(new['on']) - set(old['on']) - {''}):
                    was = ', '.join(f'on={value}' for value in sorted(set(old['on']) - {''}))
                    line(f'on:{name}:{on}', (f'on={on} replaces {was} in together {name}' if was else f'on={on} added to together {name}'),
                         new['on'][on])
        if old is not None and old['writers']:
            if new is None or not new['writers']:
                line(f'writers:{name}', f'writers {name} removed', next(iter(old['writers'].values())))
            else:
                for writer in added(new['writers'], old['writers']):
                    row = new['writers'][writer]
                    line(f'writer:{name}:{writer}', f'{spelled(writer, row)} added to writers {name}', row)
    remaining = {}
    for (name, _), rows in same_now.items():
        row = rows[0]
        if row['qual']:
            remaining.setdefault(name, []).append(row)
    same_nouns = {'sensor': 'function', 'literal': 'constant'}
    for (name, function), rows in sorted(same_then.items()):
        members = remaining.get(name, ())
        counts = Counter(member['kind'] for member in members)
        marked = ' and '.join(_counted(counts[kind], noun) for kind, noun in same_nouns.items() if counts[kind])
        suffix = f'; same {name} still marks {marked or _counted(0, same_nouns[rows[0]["kind"]])}'
        if members:
            suffix += ': ' + ', '.join(sorted(f'{member["file"]}:{member["qual"]}' + (' (ref)' if member['owner'] else '')
                                             for member in members))
        for row in rows[len(same_now.get((name, function), ())):]:
            if row['qual']:
                moved_function, same_body = change.moves().get(function, ('', False))
                moves = change.moved_members(name, {target for group, target in same_now if group == name})
                if (same_body and (name, moved_function) in same_now
                        or any((row['file'], row['qual']) == pair[:2] for pair in moves)):
                    continue
                if graph.node(function) is None and (row['file'] in change.files):
                    imports = graph.con.execute("SELECT data FROM part WHERE kind='facts.imports' AND path=?",
                                                (row['file'],)).fetchone()
                    imported = (store.unpack(imports[0]) or {}).get(row['qual']) if imports else None
                    target = graph.canonical(imported) if imported else None
                    reference = next((item for item in same_now.get((name, target), ()) if item.get('owner')), None)
                    if reference is not None:
                        before = f'{row["file"]}:{row["qual"]}'
                        after = f'{reference["file"]}:{reference["qual"]}'
                        found.lines.append(Line('impact', f'same:{name}:delegated:{function}', function,
                                                f'same {name}: copy {before} deleted; it now marks {after} (ref)',
                                                '', (before, after)))
                        continue
                line(f'same:{name}:{function}', f'same {name} removed from {row["file"]}:{row["qual"]}', row, function,
                     suffix=suffix)
            else:       # a JS/TS comment read as text names no function (`comment_agreements`): its line instead
                place = f'{row["file"]}:{row["line"]}'
                line(f'same:{name}:{place}', f'same {name} removed from {place}', row, suffix=suffix)
    return found


def name_only_calls(graph, name):
    """Unresolved callers that still use a particular short function name."""
    from flowguard.structure.analysis import COMMON
    if not name.isidentifier() or name in COMMON:
        return []
    return [f'{file}:{ident.partition(":")[2] or "<module>"}'
            for ident, file in graph.con.execute(
                'SELECT node, file FROM unres WHERE last = ? ORDER BY file, node', (name,))]


def _removed_calls(change):
    """Facts about remaining name-only calls to deleted or renamed functions."""
    from .signals import Line
    found = Findings()
    if not change.baseline:
        return found
    removed = {node['qual'].rpartition('.')[2]
               for path in change.baseline_paths() for node in change.old_part(path, 'nodes') or ()
               if node['kind'] in ('function', 'method')}
    for name in sorted(removed):
        if change.graph.con.execute(
                "SELECT 1 FROM node WHERE short = ? AND kind IN ('function','method') LIMIT 1", (name,)).fetchone():
            continue
        calls = name_only_calls(change.graph, name)
        if calls:
            noun = 'call' if len(calls) == 1 else 'calls'
            verb = 'uses' if len(calls) == 1 else 'use'
            found.lines.append(Line('impact', f'impact:removed-call:{name}', '',
                                    f'{name} was removed; {len(calls)} {noun} by name still {verb} it: {calls[0]}',
                                    '', tuple(calls[:3]), tuple(calls[1:])))
    return found


CALLERS_NAMED = 3           # other callers of a helper a moved-writes line names; more are counted
# how an impact line says what the path queries found of a helper's write of a field, or of the call of it, where they
# did not place it on every path (`_moved_writes`): not seen to run every time, or seen in more callbacks; never a
# condition they did not see
UNSEEN = {'condition': 'where FlowGuard did not see {} run every time', 'callback': 'in a callback'}


def field_impact(change, index):
    """An `impact` line (4.6) when this change edits or adds a function whose set of written fields (`Model.field`
    or `table.column`, bookkeeping columns aside) differs from the baseline code's: the fields it now writes and no
    longer writes, how many other production functions write each of them (seed, backfill and migration
    scripts aside) and whether several files write it without a writers agreement (an open `writers:` problem), and
    how many functions read its model (`MapHandle.queries`, and `MapHandle.sql_reads` of its table; model-level, tests
    included) or, for a field of a Python class, read that field (`MapHandle.field_reads`: through self, an annotated
    name or a declared field type, tests included; the line says `(untyped reads not counted)`, for a read through a
    name nothing types is not one; 5.0.1 said `0 readers of Settings` for every Python class). Counts and one name
    only; the first ten of each in the detail, and a last detail line counts the readers past them;
    `show NAME` lists them. Several new writers of an existing field share its line; a new Python class's field writes
    have one count in the block and the individual facts in `show --last`. A test's, a seed script's or a module's own
    code is no function this reports.

    A field it no longer writes is said as what the code shows of it (PTWF-FIa, PTWF-V125, PEMEL17-18, PTWF-4255):
    while the function still writes that model with data whose fields are not visible (`health.unseen_write`), `update
    writes AbsencePhase.? where it wrote endDate, share, startDate (fields not visible: phase is a parameter)`, for the
    field may still be among them; when a function it calls through a call the map resolved
    (`MapHandle.resolved_calls`) on every path of the function writes it now on every path of its own
    (`_moved_writes`), `set_default's writes of Prefs.model moved to _apply, which it calls (model.py:7)`, with that
    function's other resolved callers, and that function's own line is left out when every field it newly writes is
    one the caller wrote at the baseline (the detail keeps what it said); otherwise `no longer writes`. A delete of
    such a field's model the function did not have at the baseline is added, `now deletes Assignment
    (assignments.ts:9)`. A call the map does not resolve, a call or a write the path queries do not place on every
    path, and one they cannot place (`_Paths`: a function the current text does not hold by the map's name and line, a
    language other than Python and JS/TS, a write that is no assignment or Prisma call) link nothing: the two
    functions keep a line each, as in 5.0.1. Where the call or the write is there but the path queries did not see it
    run on every path (PTWF-V125: the delegation was not visible), the `no longer writes` line names that function and
    what was found, never a condition the reader did not see (5.1 review: a call in both branches of an if, or after
    a `with` not seen never to suppress, is no conditional call): `it calls reactivateOrCreateMember
    (project-membership.ts:3), which writes them where FlowGuard did not see the writes run every time` or `_apply
    (model.py:7), which it calls where FlowGuard did not see the call run every time, writes them` (UNSEEN; `in a
    callback` where it sits in more anonymous callbacks than the baseline's write), `them` (`it` for one field) only
    where those are every field the line names, the fields by name otherwise; the detail gives the call. The block cuts these lines by their
    own rule (`signals._cap_moved`)."""
    from .health import _production_write, _test_files, deleted_model, unseen_write, written_field, writers
    from .signals import Line
    found = Findings()
    touched = change.touched() if change.baseline else set()
    if not touched:
        return found
    graph = change.graph
    tests = _test_files(graph)

    def facts(rows):
        """({function: {field: row}}, {function: {model: row}} of the writes whose fields are not visible,
        {function: {model: row}} of the deletes, {function: {field: [row]}}), production code's, seed scripts aside; a
        row each, the first, and every row of each field last."""
        fields, unseen, deleted, every = {}, {}, {}, {}
        for row in rows:
            if seeding(row['file']):
                continue
            if (key := written_field(row, tests)) is not None:
                fields.setdefault(row_function(row), {}).setdefault(key, row)
                every.setdefault(row_function(row), {}).setdefault(key, []).append(row)
            elif (model := unseen_write(row, tests)) is not None:
                unseen.setdefault(row_function(row), {}).setdefault(model, row)
            elif (model := deleted_model(row, tests)) is not None:
                deleted.setdefault(row_function(row), {}).setdefault(model, row)
        return fields, unseen, deleted, every

    now, unseen, deleted, every = facts(change.writes())
    then, _, deleted_then, _ = facts(change.baseline_writes())
    for previous, (target, _) in change.moves().items():
        old, new = named(previous), named(target)
        if old in then and old != new:
            then.setdefault(new, {}).update(then[old])
        if old in deleted_then and old != new:
            deleted_then.setdefault(new, {}).update(deleted_then[old])
    changes = {}
    for function in sorted(touched):
        written, before = now.get(function, {}), then.get(function, {})
        added, removed = sorted(written.keys() - before.keys()), sorted(before.keys() - written.keys())
        if added or removed:
            changes[function] = added, removed
    moves, delegated, calls, routes = _moved_writes(graph, changes, now, then, unseen, every)
    movers, given = {}, {}
    for function, moved in moves.items():
        for callee, keys in moved:
            movers.setdefault(callee, []).append(function)
            given[function, callee] = set(keys)
    # a helper whose new writes are all its callers' old ones says nothing its caller's moved line does not, unless a
    # field a caller stopped writing did not move to it (the helper writes it on some paths only): its own line says so
    absorbed = {callee for callee, callers in movers.items() if callee in changes and changes[callee][0]
                and not changes[callee][1]
                and set(changes[callee][0]) <= {key for caller in callers for key in then.get(caller, {})}
                and not any(key in changes[caller][1] and key not in given[caller, callee]
                            for caller in callers for key in changes[callee][0])}
    nodes = {}

    def node(ident):
        """(name, file, line) of a function node, read once."""
        if ident not in nodes:
            row = graph.con.execute('SELECT qual, file, line FROM node WHERE id = ?', (ident,)).fetchone()
            nodes[ident] = tuple(row) if row else (ident.partition(':')[2] or ident, '', 0)
        return nodes[ident]

    open_writers, readers_of, writers_of = None, {}, {}
    unnamed_fields = None

    def counts_for(field, row, own, *, grouped=False):
        """The field's standalone counts and fuller detail. `own` are the writers the line already names."""
        nonlocal open_writers, unnamed_fields
        if field not in writers_of:
            writers_of[field] = {writer for writer, items in now.items() if field in items}
        others = sorted(writers_of[field] - own)
        model = field.rpartition('.')[0]
        if row.get('language', 'python') == 'python' and row['how'] == 'attribute':
            # A Python class's field: the functions that read it as `MapHandle.field_reads` types a read (through
            # self, an annotated name or a declared field type), which a read through an untyped name is not.
            if field not in readers_of:
                readers_of[field] = sorted({row_function(read) for read in graph.field_reads(field)})
            readers, read = readers_of[field], field
            if unnamed_fields is None:
                unnamed_fields = {item['field'] for item in graph.writes(by_name=True)
                                  if item['language'] == 'python' and item['how'] == 'name'}
            counted = f', {_counted(len(readers), "reader")}'
            if row['field'] in unnamed_fields:
                counted += ' (untyped reads and writes not counted)'
            elif not grouped:
                counted += ' (untyped reads not counted)'
        else:
            table = row.get('table') or model         # SQL that reads the table (FROM, JOIN) reads the model too
            if (model, table) not in readers_of:
                readers_of[model, table] = sorted({row_function(query) for query in [*graph.queries(model), *graph.sql_reads(table)]})
            readers, read = readers_of[model, table], model
            counted = f', {_counted(len(readers), "reader")} of {model}'
        if open_writers is None:
            open_writers = {issue.name for issue in writers(change, index).issues}
        counted = _counted(len(writers_of[field]), 'writer') + counted if grouped else _counted(len(others), 'other writer') + counted
        if f'writers:{field}' in open_writers:
            writer_count, separator, reader_count = counted.partition(', ')
            counted = writer_count + ' (no writers agreement)' + separator + reader_count
        detail = [f'other writer of {field}: {other}' for other in others[:10]]
        detail += [f'reader of {read}: {reader}' for reader in readers[:10]]
        if len(readers) > 10:
            detail.append(f'{_counted(len(readers) - 10, "more reader")} of {read}: '
                          f'python -m flowguard show {field} --full lists them')
        return counted, detail

    previous_paths = {new: old for old, new in change.renamed().items()}
    old_classes, by_field, new_classes, grouped_fields = {}, {}, {}, {}
    for function, (added, _) in changes.items():
        if function in absorbed or not added:
            continue
        name, file, _ = node(function)
        owner = name.rpartition('.')[0]
        module = function.partition(':')[0]
        for field in added:
            row = now[function][field]
            class_field = (owner and row.get('language', 'python') == 'python' and row['how'] == 'attribute'
                           and field.rpartition('.')[0] == owner.rpartition('.')[2])
            if class_field and module:
                if file not in old_classes:
                    previous = previous_paths.get(file, file)
                    old_classes[file] = {item['qual'] for item in change.old_part(previous, 'nodes') or ()
                                         if item['kind'] == 'class'}
                if owner not in old_classes[file]:
                    new_classes.setdefault((file, owner), []).append((function, field))
                    grouped_fields.setdefault(function, set()).add(field)
                    continue
            by_field.setdefault(field, []).append(function)

    def location(function):
        name, file, line = node(function)
        return f'{file}:{line} {name}' if file and line else function

    for (file, owner), members in new_classes.items():
        fields = {field for _, field in members}
        places = tuple(dict.fromkeys(location(function) for function, _ in members))
        detail = []
        for function, field in sorted(members, key=lambda member: (node(member[0])[2], member[1])):
            counted, facts = counts_for(field, now[function][field], {function})
            detail += [f'{node(function)[0]} now writes {field} at {location(function)}; {counted}', *facts]
        found.lines.append(Line('impact', f'impact:class:{file}:{owner}', members[0][0],
                                f'{owner} is new and writes {_counted(len(fields), "field")} ({file})', places=places,
                                detail=tuple(detail)))
    for field, functions in by_field.items():
        if len(functions) < 2:
            continue
        functions.sort(key=lambda function: (node(function)[1], node(function)[2], function))
        files = tuple(dict.fromkeys(node(function)[1] for function in functions if node(function)[1]))
        if len(files) == 1:
            authors = ', '.join(node(function)[0].rpartition('.')[2] for function in functions) + f' ({files[0]})'
        else:
            authors = ', '.join(position_spelling(graph, function) for function in functions)
        counted, detail = counts_for(field, now[functions[0]][field], set(functions), grouped=True)
        detail = [*(f'new writer of {field}: {location(function)}' for function in functions), *detail]
        found.lines.append(Line('impact', f'impact:field:{field}', functions[0],
                                f'{field} is newly written by {authors}; {counted}',
                                f'check them for this change only (python -m flowguard show {field})',
                                tuple(location(function) for function in functions), tuple(detail)))
        for function in functions:
            grouped_fields.setdefault(function, set()).add(field)

    for function, (added, removed) in changes.items():
        added = [field for field in added if field not in grouped_fields.get(function, ())]
        if function in absorbed or not (added or removed):
            continue
        moved = moves.get(function, [])
        taken = {key for _, keys in moved for key in keys}
        hidden, gone = {}, []
        for key in removed:
            if key in taken:
                continue
            if (holder := key.rpartition('.')[0]) in unseen.get(function, {}):
                hidden.setdefault(holder, []).append(key)
            else:
                gone.append(key)
        fields = [*added, *(key for _, keys in moved for key in keys),
                  *(key for keys in hidden.values() for key in keys), *gone]
        shown = fields[0]
        row = now.get(function, {}).get(shown) or then[function][shown]
        qual = function.partition(':')[2] or function
        here = f'{row["file"]}:{qual}'
        said, places, detail = [], [here], []
        compact_move = False

        def called(callee):
            """(name, place) of `callee`, and the detail lines of the calls of it: a JS/TS call edge holds the call's
            line; a Python one its caller's def line, and a call `_imported_member_calls` resolved has no edge, so
            the call is then named without a place."""
            name, file, line = node(callee)
            sites = sorted({f'{file}:{line}' for src, file, line in graph.con.execute(
                "SELECT src, file, line FROM edge WHERE kind = 'calls' AND dst = ? AND prov != 'guessed'", (callee,))
                if file and named(src) == function}) if row.get('language', 'python') != 'python' else []
            return name, f'{file}:{line}' if file else callee, \
                [f'{qual} calls {name} at {site}' for site in sites] or [f'{qual} calls {name}']
        if added:
            in_place = [key for key in added if now[function][key]['kind'] == 'inplace']
            rebound = [key for key in added if key not in in_place]
            if in_place:
                said.append(f'{qual} now changes {", ".join(in_place)} in place')
            if rebound:
                said.append(f'{qual} now writes {", ".join(rebound)}')
        for callee, keys in moved:
            name, at, calling_at = called(callee)
            route = routes[function, callee]
            compact_move |= bool(route)
            invisible = {key.rpartition('.')[0] for key in keys if key not in now.get(callee, {})}
            prefix = (f"{qual}'s" if not said else 'its') + f' writes of {", ".join(keys)} moved to {name}, which '
            calling = sorted(caller for caller in calls[1].get(callee, ()) if caller not in (function, callee))
            listed = ', '.join(node(caller)[0] for caller in calling[:CALLERS_NAMED]) \
                + (f' and {len(calling) - CALLERS_NAMED} more' if len(calling) > CALLERS_NAMED else '')
            if invisible:
                compact_move = True
                scope = [f'{model}.? ({unseen[callee][model]["reason"]})' for model in sorted(invisible)]
                explicit = sorted({f'{holder}.{field}' for row in change.writes()
                                   if row_function(row) == callee and not row.get('unclear')
                                   if (write := _production_write(row, tests)) is not None
                                   for holder, field in (write,) if holder in invisible and field})
                route_text = ('calls through ' + ', '.join(node(hop)[0] for hop in route) + ' and which it '
                              if route else '')
                said.append(prefix + route_text + 'writes ' + ' and '.join([*scope, *explicit]))
            elif route:
                said.append(prefix + 'it calls through ' + ', '.join(node(hop)[0] for hop in route) + f' ({at})')
            else:
                said.append(prefix + f'it calls ({at})' + (f'; other callers of {name}: {listed}' if listed else ''))
            places.append(at)
            detail += calling_at
            if callee in absorbed:
                detail.append(f'{name} now writes {", ".join(changes[callee][0])}')
            detail += [f'other caller of {name}: {caller}' for caller in calling[:10]] if calling else \
                [f'no other caller of {name} through a call the map resolved']
        for held, keys in hidden.items():
            unclear = unseen[function][held]
            said.append(('' if said else f'{qual} ') + f'writes {held}.? where it wrote '
                        + ', '.join(key.rpartition('.')[2] for key in keys)
                        + ' (fields not visible' + (f': {unclear["reason"]}' if unclear.get('reason') else '') + ')')
        if gone:
            said.append(('' if said else f'{qual} ') + f'no longer writes {", ".join(gone)}')
        for callee, keys, (part, how) in delegated.get(function, ()):
            # PTWF-V125: a helper it calls writes those fields now, where the path queries did not place the call or
            # the write on every path (PEMEL17-18: no move); `them` (`it` for one) only where they are every field the
            # line names
            name, at, calling_at = called(callee)
            them = ('them' if len(keys) > 1 else 'it') if keys == gone == removed and not added else ', '.join(keys)
            where = UNSEEN[how].format('the call' if part == 'call' else 'the writes' if len(keys) > 1 else 'the write')
            said.append(f'{name} ({at}), which it calls {where}, writes {them}' if part == 'call'
                        else f'it calls {name} ({at}), which writes {them} {where}')
            places.append(at)
            detail += calling_at
        for gone_from in sorted({key.rpartition('.')[0] for key in removed} & deleted.get(function, {}).keys()
                                - deleted_then.get(function, {}).keys()):
            at = f'{deleted[function][gone_from]["file"]}:{deleted[function][gone_from]["line"]}'
            said.append(f'now deletes {gone_from} ({at})')
            places.append(at)
        text = '; '.join(said)
        for field in fields:
            mover = next((callee for callee, keys in moved if field in keys), None)
            counted, facts = counts_for(field, now.get(function, {}).get(field) or then[function][field], {function, mover})
            label = f'{field}: ' if len(fields) > 1 else ''
            if not compact_move:
                text += '; ' + label + counted
            if compact_move or label:
                detail.append(label + counted)
            detail += facts
        step = '' if compact_move else f'check them for this change only (python -m flowguard show {shown})'
        found.lines.append(Line('impact', f'impact:{function}', function, text, step, tuple(places), tuple(detail)))
    return found


def _moved_writes(graph, changes, now, then, unseen, every):
    """({function: [(callee, [field])]}, {function: [(callee, [field], (part, how))]}, (down, up)): of each function
    this change made stop writing fields itself, the fields a function it calls through a call the map resolved
    (`MapHandle.resolved_calls`, its anonymous callbacks' calls its own: `named`) writes now, each field to the first
    such callee by id, where that call runs whenever the function returns (`_Paths.call`), the callee's write of the
    field (one of its rows in `every`) runs whenever the callee returns (`_Paths.write`, the same path query at the
    write's place), and the two sit in no more anonymous callbacks together than the field's write did at the
    baseline (`prisma.$transaction(async (tx) => ...)` around both, in the function or in the callee). A call or a
    write under a condition, or one `_Paths` cannot place in the current text, moves nothing: the function and the
    callee keep a line each (PEMEL17-18). Of the fields that moved nowhere, the second map names the first callee by
    id that writes the field where the path queries found the call or the write but not on every path (`found_call`,
    `found_write`): `part` is 'call' or 'write', `how` 'condition' (not seen on every path: under a condition, in a
    loop, a try or a lambda, or in or after a `with` that may suppress) or, where it sits in more anonymous callbacks
    than the baseline's write, 'callback' (PTWF-V125: the line names that delegation). A field of a model the function
    still writes with data whose fields are not visible is none (`unseen`: it may still write it). `down` and `up` are
    the resolved calls by named function, read only when some function stopped writing a field."""
    if not any(removed for _, removed in changes.values()):
        return {}, {}, ({}, {}), {}
    down, up, through = {}, {}, {}
    for src, targets in graph.resolved_calls()[0].items():
        for target in targets:
            caller, callee = named(src), named(target)
            if caller != callee:
                down.setdefault(caller, set()).add(callee)
                up.setdefault(callee, set()).add(caller)
                through.setdefault((caller, callee), set()).add(src)
    moves, maybe, paths, routes = {}, {}, _Paths(graph), {}

    def callees(function):
        reached, pending = {function}, [(function, (), 0)]
        for _ in range(3):
            following = []
            for caller, route, callbacks in pending:
                for callee in sorted(down.get(caller, ()) - reached if caller in down else ()):
                    reach = paths.call(caller, callee, through[caller, callee])
                    if reach is None:
                        if not route and paths.found_call(caller, callee, through[caller, callee]):
                            yield callee, route, None
                        continue
                    reached.add(callee)
                    yield callee, route, callbacks + reach
                    following.append((callee, (*route, callee), callbacks + reach))
            pending = following

    for function, (_, removed) in changes.items():
        left = [key for key in removed if key.rpartition('.')[0] not in unseen.get(function, {})]
        if not left:
            continue
        some = maybe.setdefault(function, {})
        for callee, route, reach in callees(function):
            homes = {key: every[callee][key] if key in now.get(callee, {}) else
                     [unseen[callee][holder]] if (holder := key.rpartition('.')[0]) in unseen.get(callee, {}) else ()
                     for key in left}
            if not (taken := [key for key, rows in homes.items() if rows]):
                continue
            if reach is None:
                for key in taken:
                    if key in now.get(callee, {}):
                        some.setdefault(key, (callee, ('call', 'condition')))
                continue
            inside = {key: paths.write(callee, homes[key]) for key in taken}
            for key in taken:
                if key not in now.get(callee, {}):
                    continue
                if inside[key] is None:
                    if paths.found_write(callee, homes[key]):
                        some.setdefault(key, (callee, ('write', 'condition')))
                elif reach + inside[key] > _callbacks(then[function][key]):
                    some.setdefault(key, (callee, ('call' if reach > _callbacks(then[function][key]) else 'write',
                                                   'callback')))
            if taken := [key for key in taken if inside[key] is not None
                         and reach + inside[key] <= _callbacks(then[function][key])]:
                moves.setdefault(function, []).append((callee, taken))
                routes[function, callee] = route
                left = [key for key in left if key not in taken]
            if not left:
                break
    delegated = {}
    for function, some in maybe.items():
        moved = {key for _, keys in moves.get(function, ()) for key in keys}
        grouped = {}
        for key, (callee, how) in some.items():
            if key not in moved:
                grouped.setdefault((callee, how), []).append(key)
        if grouped:
            delegated[function] = [(callee, sorted(keys), how) for (callee, how), keys in sorted(grouped.items())]
    return moves, delegated, (down, up), routes


def _callbacks(row):
    """How many anonymous callbacks (`<anonymous@line,column>`) a write row's code sits in within its function."""
    return sum(part.startswith('<anonymous') for part in row['node'].partition(':')[2].split('.'))


class _Paths:
    """The path queries `_moved_writes` asks of the current text: whether a call (`call`) or a write (`write`) runs
    whenever its function returns, Python's through `query.on_every_path` and JS/TS's through
    `ecma.call_on_every_path`, and where it does not, whether it is there on some path (`found_call`, `found_write`).
    Each file is parsed once. Where the map has no such function, its def is not found by name and the map's line, or
    its language is neither, no answer is established (None, False) and the two 5.0.1 lines stay."""

    def __init__(self, graph):
        self.graph, self.trees, self.seen, self.bound = graph, {}, {}, {}

    def tree(self, file, language):
        """The parse of `file`'s current text, once: Python's syntax tree, JS/TS's `(source, tree)`."""
        from flowguard.map.inventory import syntax_tree
        from flowguard.structure.readers.common import parse
        if file not in self.trees:
            raw = self.graph.root / file
            self.trees[file] = syntax_tree(read_source(raw)) if language == 'python' else parse(raw.read_bytes(), language)
        return self.trees[file]

    def parsed(self, ident):
        """(node, language, tree) of the function `ident` in its file's current text (Python: its def, found by name
        and the map's line, the first decorator's for a decorated def; JS/TS: `(source, tree)` of the file), or None."""
        from flowguard.structure.readers.registry import ECMA, language_for
        node = self.graph.node(ident)
        if node is None or not node['end_line'] or (language := language_for(node['file'])) != 'python' \
                and language not in ECMA:
            return None
        if language != 'python':
            return node, language, self.tree(node['file'], language)
        own = node['qual'].rpartition('.')[2]
        definition = next((item for item in ast.walk(self.tree(node['file'], language))
                           if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == own
                           and (item.decorator_list[0].lineno if item.decorator_list else item.lineno) == node['line']),
                          None)
        return None if definition is None else (node, language, definition)

    @cached_property
    def tests(self):
        from .health import _test_files
        return _test_files(self.graph)

    @cached_property
    def handlers(self):
        """(rows, names, held) of the map's handlers in production code (a test's are none) that can end without
        raising: their rows, the names of the classes whose `__exit__` may return a true value and of the functions
        holding such a handler or a suppress (a `@contextmanager` generator that swallows the error at its yield is
        one), and whether a name may hold a context manager that suppresses: there is such a class, or a
        `contextlib.suppress(...)` made elsewhere than as a with item."""
        tests = self.tests
        rows = [row for row in self.graph.handlers(language='python') if row['file'] not in tests
                and row['kind'] in ('except', 'finally', 'suppress', 'exit_method') and row['non_raising']]
        names = {row['node'].partition(':')[2].removesuffix('.__aexit__').removesuffix('.__exit__').rpartition('.')[2]
                 for row in rows} - {''}
        made = {file: {item.context_expr.lineno for item in ast.walk(self.tree(file, 'python'))
                       if isinstance(item, ast.withitem)}
                for file in {row['file'] for row in rows if row['kind'] == 'suppress'}}
        return rows, names, any(row['kind'] == 'exit_method' or row['kind'] == 'suppress' and row['line'] not in made[row['file']]
                                for row in rows)

    def never(self, function):
        """`query.may_suppress`'s test of a with item's call in `function` (its map node; the call is an ast node of its
        own body): whether the reader sees that the context manager the call gives never suppresses an error of the
        block. The call reaches, by the definition the map resolves it to (`resolved`), the project's own class with its
        own `__exit__` or `__aexit__` or a def decorated with `contextmanager` or `asynccontextmanager`, whose name is
        none of `handlers`' (a quiet one suppresses), and every production definition of that name is one of these
        (`defined`: a subclass may override a method `self.scope()` reaches). A call the map does not resolve to one
        definition (a library's, `self.session.begin()` where the project defines a `begin` too), a class whose
        `__exit__` it inherits and a def that returns a context manager are not seen."""
        def seen(call):
            if (target := self.resolved(function, call)) is None:
                return False
            node = self.graph.node(target)
            short = node['qual'].removesuffix('.__init__').rpartition('.')[2]
            if node['qual'].endswith('.__init__'):
                node = self.graph.node(target.removesuffix('.__init__'))
            if node is None or node['file'] in self.tests or short in self.handlers[1] or not self.defined(short):
                return False
            return self.exits(node['id']) if node['kind'] == 'class' else self.decorated(node['id'])
        return seen

    def resolved(self, function, call):
        """The map's id of the one definition a Python call in `function` (its map node) reaches, or None. The map's
        call facts give the call's spelling at its line, through the module's imports (`MapHandle.python_calls`:
        `app.ctx.Session` for `Session()` imported from app.ctx); it names a definition as `module:qual` of the
        function's own and enclosing scopes or of the module the import names, a class also by its `__init__`, and
        `self.m` or `cls.m` as a method of the function's class (`MapHandle.canonical`); exactly one of these must be a
        call the map resolved from `function` (`MapHandle.resolved_calls`). The name the call starts with (not `self`
        or `cls`) is bound once in its module and the module has no star import (`query.bindings`): where it is bound
        again, the map does not tell which binding the call reads."""
        from flowguard.structure.analysis import dotted
        raw = dotted(call.func) or ast.unparse(call.func)
        head, bound = raw.partition('.')[0], self.bindings(function['file'])
        if bound['*'] or head not in ('self', 'cls') and bound[head] != 1:
            return None
        spellings = self.spellings.get((function['id'], call.lineno, raw), set())
        if len(spellings) != 1:
            return None
        parts, (module, _, qual) = next(iter(spellings)).split('.'), function['id'].partition(':')
        if parts[0] in ('self', 'cls'):
            named = [f'{module}:{function["cls"]}.{parts[1]}'] if len(parts) == 2 and function['cls'] else []
        elif len(parts) == 1:
            scopes = qual.split('.')
            named = [f'{module}:{".".join(scopes[:depth] + parts)}' for depth in range(len(scopes), -1, -1)]
        else:
            named = ['.'.join(parts[:cut]) + ':' + '.'.join(parts[cut:]) for cut in range(len(parts) - 1, 0, -1)]
        found = {self.graph.canonical(name) for name in (*named, *(f'{name}.__init__' for name in named))} - {None}
        found &= self.graph.resolved_calls()[0].get(function['id'], set())
        return found.pop() if len(found) == 1 else None

    @cached_property
    def spellings(self):
        """{(function, line, text): {spelling}} of the map's Python call facts (`MapHandle.python_calls`)."""
        found = {}
        for row in self.graph.python_calls():
            found.setdefault((row['node'], row['line'], row['text']), set()).add(row['resolved'])
        return found

    def decorated(self, ident):
        """Whether the Python def `ident` is decorated with `contextmanager` or `asynccontextmanager`."""
        found = self.parsed(ident)
        return found is not None and found[1] == 'python' and any(
            ast.unparse(item.func if isinstance(item, ast.Call) else item).rpartition('.')[2]
            in ('contextmanager', 'asynccontextmanager') for item in found[2].decorator_list)

    def defined(self, name):
        """Whether production code defines `name` and each such definition is a Python class with its own `__exit__`
        or `__aexit__` or a def decorated with `contextmanager` or `asynccontextmanager` (`decorated`)."""
        if name not in self.seen:
            rows = [tuple(row) for row in self.graph.con.execute(
                "SELECT id, qual, kind, file FROM node WHERE short = ? AND kind IN ('class', 'function', 'method')",
                (name,)) if row[3] not in self.tests]
            self.seen[name] = bool(rows) and all(self.exits(ident) if kind == 'class' else self.decorated(ident)
                                                 for ident, _, kind, _ in rows)
        return self.seen[name]

    def exits(self, ident):
        """Whether the class `ident` has its own `__exit__` or `__aexit__` (one it inherits is not seen)."""
        return self.graph.con.execute('SELECT 1 FROM node WHERE id IN (?, ?)', (
            f'{ident}.__exit__', f'{ident}.__aexit__')).fetchone() is not None

    def suppresses(self, function):
        """The `query.may_suppress` test of a Python with item's context manager in `function` (its map node): the
        lines of the `contextlib.suppress(...)` calls `handlers` holds in its file, its names, whether a name may hold
        one, the calls the reader sees never suppress (`never`) and the names its module binds (`query.bindings`)."""
        from flowguard.structure.query import may_suppress
        rows, names, held = self.handlers
        file = function['file']
        return may_suppress({row['line'] for row in rows if row['kind'] == 'suppress' and row['file'] == file}, names,
                            held, self.never(function), self.bindings(file))

    def bindings(self, file):
        """`query.bindings` of the Python `file`'s current text, once."""
        from flowguard.structure.query import bindings
        if file not in self.bound:
            self.bound[file] = bindings(self.tree(file, 'python'))
        return self.bound[file]

    def call(self, function, callee, sources):
        """The fewest anonymous callbacks a call of `callee` in `function` sits in where it runs whenever `function`
        returns (Python: `query.call_on_every_path`, never in a callback; JS/TS: `ecma.call_on_every_path`, on the
        lines of the map's call edges from `sources`, `function` and its callbacks, or anywhere in it for a call
        `_imported_member_calls` resolved, which has no edge), or None: a call only on some paths, none spelled with the
        callee's name (an import alias), or a function `parsed` does not find."""
        from flowguard.structure.query import calls, on_every_path
        from flowguard.structure.readers import ecma
        target, found = self.graph.node(callee), self.parsed(function)
        if target is None or found is None:
            return None
        (node, language, parsed), name = found, target['qual'].rpartition('.')[2]
        if language == 'python':
            lines = self.lines(callee, sources)
            if lines is None:
                return None
            reached = on_every_path(parsed, lambda item: calls(item, name) and item.lineno in lines,
                                    self.suppresses(node))
            return 0 if reached else None
        return ecma.call_on_every_path(*parsed, (node['line'], node['end_line']), name, self.lines(callee, sources))

    def lines(self, callee, sources):
        """The lines of the map's JS/TS call edges from `sources` to `callee`, or None (anywhere in the function) when
        one of `sources` has none: a call `_imported_member_calls` resolved."""
        edges = {}
        for src, line in self.graph.con.execute(
                "SELECT src, line FROM edge WHERE kind = 'calls' AND dst = ? AND prov != 'guessed'", (callee,)):
            edges.setdefault(src, set()).add(line)
        return None if any(src not in edges for src in sources) else {line for src in sources for line in edges[src]}

    def found_call(self, function, callee, sources):
        """Whether the current text of `function` holds the call of `callee` that `call` reads, on any path (in Python
        in a nested def, lambda or comprehension too): where `call` gives None, whether the call is there but runs
        only on some paths, or is not placed at all (None from `parsed`, a call not spelled with the callee's
        name)."""
        from flowguard.structure.query import anywhere, calls
        from flowguard.structure.readers import ecma
        target, found = self.graph.node(callee), self.parsed(function)
        if target is None or found is None:
            return False
        (node, language, parsed), name = found, target['qual'].rpartition('.')[2]
        if language == 'python':
            lines = self.lines(callee, sources)
            return lines is not None and anywhere(parsed, lambda item: calls(item, name) and item.lineno in lines)
        return ecma.calls_in(*parsed, (node['line'], node['end_line']), name, self.lines(callee, sources))

    def found_write(self, function, rows):
        """Whether the current text of `function` holds one of the writes `rows` at the place `write` reads it, on any
        path: where `write` gives None, whether the write is there but runs only on some paths."""
        from flowguard.structure.query import anywhere, assigns
        from flowguard.structure.readers import ecma
        if (found := self.parsed(function)) is None:
            return False
        node, language, parsed = found
        return any(language == 'python' and row['method'] == 'assign'
                   and anywhere(parsed, lambda item, row=row: assigns(item, row['line'], row['field']))
                   or language != 'python' and row['how'] == 'prisma'
                   and ecma.calls_in(*parsed, (node['line'], node['end_line']), row['method'], {row['call_line']})
                   for row in rows)

    def write(self, function, rows):
        """The fewest anonymous callbacks a write of one field by `function` (its `rows`, `MapHandle.writes`) sits in
        where it runs whenever `function` returns, read at the write's place as `call` reads a call: in Python an
        assignment to that field on the row's line (`query.assigns`), never in a callback; in JS/TS the Prisma call on
        the row's call line by its method (`tx.projectMember.create(...)`). None where none does, for a write of
        another kind (SQL text, a JS/TS property assignment) and for a function `parsed` does not find."""
        from flowguard.structure.query import assigns, on_every_path
        from flowguard.structure.readers import ecma
        if (found := self.parsed(function)) is None:
            return None
        node, language, parsed = found
        reached = []
        for row in rows:
            if language == 'python' and row['method'] == 'assign':
                if on_every_path(parsed, lambda item, row=row: assigns(item, row['line'], row['field']),
                                 self.suppresses(node)):
                    reached.append(0)
            elif language != 'python' and row['how'] == 'prisma':
                crossed = ecma.call_on_every_path(*parsed, (node['line'], node['end_line']), row['method'], {row['call_line']})
                if crossed is not None:
                    reached.append(crossed)
        return min(reached, default=None)


def static_findings(cfg, graph, index, base=None, *, everything=False, replay=False):
    """The one assembly of owner and structure findings. Without replay (pytest, `check --static`): owner
    writes and pairs, values outside declared sets, declarations of one name that differ, deletes that leave
    children, missing columns and the open structure problems (`health`). `replay` (`check`) also runs copy
    discovery and the changed-alone comparison. `everything` (`--all`) compares every look-alike, not only those this
    change touches. The catalog's findings (`sources.findings`), what the change loosened, the fields it newly
    writes and the documents that describe code it edits (`docs.findings`) join the same list. `old_parameters` names
    the same-name groups whose copies already took their different parameters at the baseline, which every runner's
    finding of such copies reads (`signals.parameters_finding`)."""
    from . import health, sources
    change = Change(cfg, graph, baseline(cfg, base))
    copies = health.copies(change, index)
    found = owner_writes(change, index).extend(owner_pairs(change, index))
    found.extend(sources.findings(cfg, graph, change))
    found.extend(loosened(change, index))
    found.extend(literal_findings(change, index))
    if everything:
        found.lines.extend(site_copy_lines(graph))
    found.extend(field_impact(change, index))
    found.extend(_removed_calls(change))
    from . import docs                  # a document's text that describes code this change edits
    found.extend(docs.findings(change, touched_functions(change), everything=everything))
    found.extend(health.values(change))
    if change.baseline or everything:
        found.extend(declarations_differ(change))
    found.extend(health.deletes(change)).extend(health.columns(change))
    found.extend(health.delete_rules(change))
    found.extend(copies).extend(health.writers(change, index)).extend(health.uncreated(change))
    found.extend(health.labels(change))
    if replay:
        found.extend(discover(cfg, graph, index, change, everything=everything))
        found.extend(changed_alone(cfg, graph, index, change))
    found.issues = sources.remaining_finding_sites(cfg, graph, found.issues)
    found = families_ran(health.assess(found), index)
    found.ran.add('pair')
    found.touched_functions, found.touched_files = touched_functions(change), frozenset(change.files)
    found.old_parameters = old_parameters(change, index)
    return found


def literal_findings(change, index):
    """One static `same` finding for a named group of source literals, compared to its original pairs."""
    from .anchors import literal_copies_equal
    from .signals import finding
    found = Findings()
    for name in sorted({anchor.name for anchor in index.entries if anchor.kind == 'literal'}):
        copies = [anchor for anchor in index.named(name, 'literal') if anchor.source_role == 'production']
        if len(copies) < 2 or any(issue.name == name and issue.level == 'red' for issue in index.issues):
            continue
        pairs = [(left, right) for left, right in combinations(copies, 2)
                 if not literal_copies_equal(left.values, right.values)]
        key = f'same:{name}'
        if not pairs:
            found.ran.add(key)
            continue
        old = {}
        for copy in copies:
            if change.baseline and copy.file in change.files:
                old[copy.target] = next((row['values'] for row in change.old_anchors(copy.file)
                                         if row['kind'] == 'literal' and row['name'] == name and row['qual'] == copy.qual), None)
            else:
                old[copy.target] = copy.values if change.baseline else None
        fresh = any(old[left.target] is None or old[right.target] is None
                    or literal_copies_equal(old[left.target], old[right.target]) for left, right in pairs)
        def place(copy):
            return f'{copy.file}:{copy.qual}'
        places = tuple(dict.fromkeys(place(copy) for pair in pairs for copy in pair))
        messages = [f'{place(left)} and {place(right)} have different literal members' for left, right in pairs]
        found.issues.append(finding('same', key, f'same {name}', messages, 'keep their literal members in agreement',
                                    places=places, files={copy.file for copy in copies}, fresh=fresh,
                                    detail=[f'{place(copy)} = {copy.literal}' for copy in copies]))
    return found


def site_copy_lines(graph):
    """The strong static decision-site pairs available for deliberate review."""
    from ..structure.homes import review_homes
    from .signals import BEFORE_STEP, Line
    for (ident, path, line, qual), candidate in review_homes(graph.con):
        here, there = f'{path}:{line}', f'{candidate["file"]}:{candidate["line"]}'
        other = candidate['id'].partition(':')[2]
        yield Line('before', f'copies-by-sites:{ident}:{candidate["id"]}', ident,
                   f'copies-by-sites: {qual} ({here}) and {other} ({there}) share {candidate["matched"]} strong decision sites',
                   BEFORE_STEP, (here, there), tuple(candidate['sites']))


def old_parameters(change, index):
    """The same names of `index` whose copies took the different parameters they take now at `change`'s baseline
    (`anchors.parameters_then`, the baseline's comment facts of each copy's file this change touches); none without a
    baseline. check --static, `check`, a pytest session and a vitest plan read their finding of such copies by it."""
    from .anchors import parameters_then
    return parameters_then(index, change.files, change.old_anchors if change.baseline else None)


def touched_functions(change):
    """The functions a finding's member is touched by (`signals.deliver`): those this change edits or adds
    (`Change.touched`), and the module of each SQL file it changes, whose statements are that module's own code."""
    if not change.baseline:
        return frozenset()
    return frozenset(change.touched() | {change._modules[file] for file in change.files
                                         if file.endswith('.sql') and file in change._modules})


# ---- replay of candidate functions (check only) ------------------------------------------------------

class _Timeout(BaseException):
    """Raised into a replay that ran too long; not an Exception, so replay never records it as a result."""


@contextmanager
def watchdog(seconds):
    """Interrupt this thread after `seconds` (Windows too: the interpreter's async exception, no signal).
    The interruption is never withdrawn with a NULL exception: on Python 3.11 that leaves the eval breaker
    set, and a traced frame then loops at its first instruction for ever. One sent but not yet raised when
    the block ends is let through here and dropped."""
    target, lock, done = threading.get_ident(), threading.Lock(), threading.Event()
    state = dict(finished=False, fired=False)
    def watch():
        if done.wait(seconds):
            return
        with lock:
            if not state['finished']:
                state['fired'] = True
                ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(target), ctypes.py_object(_Timeout))
    thread = threading.Thread(target=watch, name='flowguard-copy-watchdog', daemon=True)
    thread.start()
    arrived = False
    try:
        yield
    except _Timeout:
        arrived = True
        raise
    finally:
        with lock:
            state['finished'] = True
        done.set()
        if state['fired'] and not arrived:
            try:
                for _ in range(1_000_000):
                    pass        # the interpreter raises a pending interruption at this loop's jump back
            except _Timeout:
                pass  # Sent after the block ended (or caught inside it): the block is over, nothing to interrupt.


def _replay(function, rows, names, previous=None):
    """Collect only the unified sealed executor's per-input outcomes, without importing the project."""
    from .runtime import sealed
    def run(source):
        return [sealed(source, function['qual'], [row[name] for name in names], {}) for row in rows]
    outcomes = run(function['source'])
    if all(value['status'] == 'unavailable' for value in outcomes):
        return None, '; '.join(dict.fromkeys(value['reason'] for value in outcomes))
    before = run(previous) if previous is not None else outcomes
    return dict(now=outcomes, before=before,
                compared=previous is not None and any(_same(a, b) is not None for a, b in zip(before, outcomes))), ''


def _same(left, right):
    """Equal sealed outcomes; unavailable inputs and the same raised exception are not comparisons."""
    from .runtime import _decoded, outcome_equal
    if left['status'] == 'unavailable' or right['status'] == 'unavailable':
        return None
    if left['status'] == right['status'] == 'raised':
        return None if left['error'] == right['error'] else False
    return left['status'] == right['status'] == 'ok' and outcome_equal(_decoded(left['value']), _decoded(right['value']))


def _show(value):
    from .cells import show
    return show(value)


def _outcome(value):
    from .runtime import _decoded
    return f'raised {value["error"]["type"]}' if value['status'] == 'raised' else _show(_decoded(value['value']))


def _not_compared(left, right):
    missing = [(a, b) for a, b in zip(left, right) if _same(a, b) is None]
    reasons = [value['reason'] for pair in missing for value in pair if value['status'] == 'unavailable']
    if any(a['status'] == b['status'] == 'raised' for a, b in missing):
        reasons.append('same raised exception')
    return f'{len(missing)}/{len(left)} inputs not compared: ' + '; '.join(dict.fromkeys(reasons)) if missing else ''


def _order(rows, names):
    """Row indexes in the fixed comparison order: non-finite values, then the representatives (halves and
    small whole numbers from negative up), then boundaries and the code's own literals."""
    import math
    from .cells import representatives
    def rank(index):
        row = rows[index]
        special = [['nan', 'inf', '-inf'].index(repr(row[name])) for name in names
                   if type(row[name]) is float and not math.isfinite(row[name])]
        if special:
            return 0, min(special), index
        fixed = [repr(value) for name in names for value in representatives(_kind_of(row[name]))]
        return 1, min((fixed.index(repr(row[name])) for name in names if repr(row[name]) in fixed), default=len(fixed)), index
    return sorted(range(len(rows)), key=rank)


def _example(rows, names, mine, reference, label='reference'):
    """The first differing finite value and the first differing non-finite one, in the fixed
    representative order (halves, negatives, zero, then boundaries), and how many more differ."""
    import math
    differing = [(rows[index], mine[index], reference[index]) for index in _order(rows, names)
                 if _same(mine[index], reference[index]) is False]
    finite = [item for item in differing if all(not (type(item[0][n]) is float and not math.isfinite(item[0][n])) for n in names)]
    chosen = finite[:1] + [item for item in differing if item not in finite][:1]
    text = '; '.join(', '.join(f'{name}={_show(row[name])}' for name in names) + f' -> {_outcome(a)}({label} returns {_outcome(b)})'
                    for row, a, b in chosen)
    return text + (f'; plus {len(differing) - len(chosen)} other differences' if len(differing) > len(chosen) else '')


def _kind_of(value):
    from .cells import Kind
    return Kind({float: 'float', int: 'int'}.get(type(value), 'dec' if type(value).__name__ == 'Decimal' else 'other'))


# ---- copy discovery against a registered reference ----------------------------------------------------

def _functions(graph, cfg):
    """Callable module-level production functions, with their body shape, numeric constants and sizes."""
    from pathlib import Path
    from flowguard.structure.store import shape_list
    from .runtime import _functions as definitions
    rows, trees, sources = [], {}, {}
    tool = Path(__file__).resolve().parents[1]          # the running FlowGuard package never replays itself
    for ident, file, module, qual, line, end, blob in graph.con.execute(
            "SELECT n.id, n.file, n.module, n.qual, n.line, n.end_line, n.shape FROM node n JOIN file f ON f.path = n.file "
            "WHERE n.kind = 'function' AND f.is_test = 0 AND n.file LIKE '%.py' ORDER BY n.id"):
        path = (cfg.root / file).resolve()
        if '.' in qual or path.is_relative_to(cfg.intent) or path.is_relative_to(tool):
            continue                    # a nested function has no importable name of its own
        if file not in trees:
            try:
                sources[file] = read_source(cfg.root / file)
                trees[file] = dict(definitions(ast.parse(sources[file])))
            except (SyntaxError, OSError, UnicodeError):
                trees[file] = {}
        node = trees[file].get(qual)
        if node is None:
            continue
        if (file, '') not in trees:
            trees[(file, '')] = _module_literals(ast.parse(sources[file]))
        rows.append(dict(id=ident, file=file, module=module, qual=qual, line=line, end=end or line,
                         shape=set(shape_list(blob) if isinstance(blob, bytes) else blob or ()), node=node,
                         constants=_numbers(node), simple=_simple_parameters(node), source=sources[file],
                         literals=_own_literals(node, trees[(file, '')])))
    return rows


_UNREADABLE = object()


def _module_literals(tree):
    """A module's top-level `NAME = literal` constants, {name: (value, line)}, read from source and never run: the
    tables `_own_literals` takes the members of."""
    from .cache import _literal
    found = {}
    for statement in tree.body:
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target] \
            if isinstance(statement, ast.AnnAssign) and statement.value is not None else []
        for target in targets:
            value = _literal(statement.value, _UNREADABLE)
            if isinstance(target, ast.Name) and value is not _UNREADABLE:
                found[target.id] = (value, statement.lineno)
    return found


def _own_literals(node, constants):
    """The strings and numbers a function's own code spells: its constants (no docstring) and the
    members of the module constants it reads (an alias table's keys and values)."""
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    found = [n.value for statement in body for n in ast.walk(statement) if isinstance(n, ast.Constant)]
    for name in sorted({n.id for statement in body for n in ast.walk(statement)
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in constants}):
        value = constants[name][0]
        found.extend([*value.keys(), *value.values()] if isinstance(value, dict) else
                     list(value) if isinstance(value, (tuple, list, set, frozenset)) else [value])
    return list(dict.fromkeys(value for value in found if type(value) in (str, int, float)))


def _numbers(node):
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and type(n.value) in (int, float)
            and n.value not in TRIVIAL}


def _simple_parameters(node):
    """The positional parameter names when all are simple or unannotated; None for any other signature."""
    from .anchors import _annotation, _parameter_role
    arguments = node.args
    if arguments.vararg or arguments.kwarg or arguments.kwonlyargs:
        return None
    names = [a for a in (*arguments.posonlyargs, *arguments.args)]
    if any(_parameter_role(_annotation(a.annotation)) != 'input' and _annotation(a.annotation) not in LOOSE for a in names):
        return None
    return [a.arg for a in names]


LOOSE = {'object', 'Any', 'typing.Any'}      # annotations that say nothing about the input: read as unannotated


def _inferred(values):
    """The input kind a function's own literals suggest for an unannotated (or Any/object) parameter."""
    from .cells import Kind
    kinds = {type(value) for value in values}
    return Kind('str') if str in kinds else Kind('float') if kinds & {int, float} else None


def _similarity(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _rare_numbers(graph):
    from ..structure.homes import rare_frequency
    from ..structure.store import unpack
    key = 'rare_copy_numbers'
    if key not in graph._derived:
        counts = Counter()
        rows = graph.con.execute("SELECT raw FROM node WHERE kind IN ('function','method')").fetchall()
        for (raw,) in rows:
            counts.update(unpack(raw).get('copy_numbers', ()))
        graph._derived[key] = {value for value, count in counts.items() if value not in TRIVIAL and rare_frequency(count, len(rows))}
    return graph._derived[key]


def _look_alikes(functions, home, excluded, rare):
    """Copy candidates of one function: the same number of simple parameters, and a similar body shape
    or a rare shared number beyond the trivial values. The shape evidence is stronger than a number alone."""
    if home['simple'] is None:
        return []
    chosen = []
    for row in functions:
        if (row['id'] == home['id'] or row['id'] in excluded or row['simple'] is None
                or len(row['simple']) != len(home['simple'])):
            continue
        score = _similarity(row['shape'], home['shape'])
        numbers = row['constants'] & home['constants'] & rare
        if score >= SIMILAR_SHAPE or numbers:
            chosen.append((score, row, numbers))
    return sorted(chosen, key=lambda match: (-match[0], match[1]['id']))


def look_alikes(cfg, graph, target, excluded=()):
    """`show`'s static copy pointers for a function: look-alikes that were not run, with the reason."""
    functions = _functions(graph, cfg)
    home = next((row for row in functions if row['id'] == target), None)
    if home is None:
        return []
    out = []
    for shape, row, shared in _look_alikes(functions, home, set(excluded), _rare_numbers(graph)):
        reasons = ([f'similar body {shape:.2f}'] if shape >= SIMILAR_SHAPE else []) + \
                  ([f'shared number {", ".join(map(repr, sorted(shared)))}'] if shared else [])
        # Its own strength: `strong` means the same decision sites (structure/homes.py); a look-alike was
        # neither run nor matched by site, so a different field or boundary may share its shape.
        out.append(dict(id=row['id'], file=row['file'], line=row['line'], how='look-alike', strength='look-alike',
                        score=round(shape, 2), reason='look-alike, not run: ' + '; '.join(reasons)))
    return out


def _classes(cfg, anchor, literals=()):
    """The owner's case classes, fixed numeric representatives and the literals of the compared code,
    one row set for every candidate; (rows, kinds, reason)."""
    from . import anchors, cells as C, differences as D
    if any(p.role == 'context' and p.source_type not in LOOSE for p in anchor.parameters):
        return None, {}, 'reference needs test-context arguments; no cases can run independently'
    try:
        view = anchors.decision_reading(cfg.root, anchor)
    except (ValueError, SyntaxError, OSError) as error:
        return None, {}, f'reference is unavailable: {error}'
    kinds = dict(view.kinds)
    for parameter in anchor.parameters:
        if parameter.name not in kinds and (kind := _inferred(literals)) is not None:
            kinds[parameter.name] = kind
    if not kinds or set(kinds) != {p.name for p in anchor.parameters}:
        return None, {}, 'reference inputs are not simple types'
    if set(view.kinds) == set(kinds):
        rows = [dict(region.inputs) for region in D.joint_partition(view, view).regions]
    else:
        rows = [{name: (C.points(kind, [v for v in literals if kind.accepts(v)]) or [C.OTHER])[0] for name, kind in kinds.items()}]
    points = {name: [row[name] for row in rows] for name in kinds}
    extra = {name: [C.coerce(value, kind) for value in literals if kind.accepts(C.coerce(value, kind))] for name, kind in kinds.items()}
    return D._with_representatives(rows, kinds, points, [], extra), kinds, ''


def _category(same, total, shape):
    """A look-alike that answers as the reference on `same` of `total` representative values: a copy (all of them), a
    diverged copy (at least half, with a similar body `shape`), or None."""
    if same == total:
        return 'copy'
    if 2 * same >= total and shape >= SIMILAR_SHAPE:
        return 'diverged copy'
    return None


def discover(cfg, graph, index, change, *, everything=False):
    """Unregistered look-alikes of each reference (`same NAME ref`), grouped by their results on its classes: a `copies:` finding
    of each diverged copy and each copy this change adds beside a reference the baseline had. A reference whose
    classes cannot be built or that cannot run itself, and a look-alike that cannot run or has no comparable input,
    leave copy discovery incomplete (`COPY_DISCOVERY` is not in `found.ran`)."""
    found = Findings()
    impact = change.impact() if change.baseline else dict(added=[], changed=[])
    added, edited = set(impact['added']), set(impact['changed'])
    owners = _references(index)
    if not owners:
        if added:
            found.lines.extend(_matching_body_leads(graph, added))
        return found
    started = time.perf_counter()
    functions = _functions(graph, cfg)
    rare = _rare_numbers(graph)
    by_id = {row['id']: row for row in functions}
    registered = {a.target for a in index.entries if a.kind == 'sensor'}
    candidates_seen, complete = 0, True      # complete: every candidate of every reference compared
    for owner in owners:
        home = by_id.get(owner.target)
        if home is None:
            complete = False
            continue
        old_owner = _owner_at_baseline(change, owner)
        names = [p.name for p in owner.parameters]
        candidates = [row for _, row, _ in _look_alikes(functions, home, registered, rare) if len(row['simple']) == len(names)]
        new_owner = change.baseline and not old_owner
        shown = [row for row in candidates if everything or new_owner or row['id'] in added
                 or row['file'] in change.files]
        candidates_seen += len(candidates)
        complete = complete and len(shown) == len(candidates)       # all of them only with --all or a new reference
        if not shown:
            continue
        # One row set for all: the owner's classes, fixed representatives and every compared function's literals.
        rows, kinds, reason = _classes(cfg, owner, list(dict.fromkeys(
            value for row in (home, *shown) for value in row['literals'])))
        label = f'{owner.name} ({owner.file}:{owner.target_line})'
        reference = None if reason else _replay(home, rows, names)[0]
        if reference is None:
            complete = False
            continue
        groups, unclear = {}, False
        for row in shown:
            result, _ = _replay(row, rows, names)
            outcomes = result['now'] if result is not None else ()
            compared = [_same(a, b) for a, b in zip(outcomes, reference['now']) if _same(a, b) is not None]
            if not compared:
                unclear = True          # it cannot run, or has no comparable input
                continue
            category = _category(sum(compared), len(compared), _similarity(row['shape'], home['shape']))
            if category is None:
                continue
            # Grouped by the first difference from the owner in the fixed representative order.
            first = next(((index, _outcome(a)) for index in _order(rows, names)
                          for a, b in [(outcomes[index], reference['now'][index])] if _same(a, b) is False), None)
            groups.setdefault((category, first), []).append((row, outcomes))
        complete = complete and not unclear
        order = {'copy': 0, 'diverged copy': 1}
        for (category, _), group in sorted(groups.items(), key=lambda item: (order[item[0][0]], item[1][0][0]['id'])):
            members = [row for row, _ in group]
            places = '  '.join(f'{row["file"]}:{row["line"]}' for row in members)
            if category == 'copy':
                compared_count = sum(_same(a, b) is not None for a, b in zip(group[0][1], reference['now']))
                text = f'{category}: {len(members)} copies (match the reference on {compared_count} representative values; not a proof): {places}'
            else:
                apart = len({tuple(str(value) for value in outcomes) for _, outcomes in group}) > 1
                text = (f'{category} {len(members)} copies: {_example(rows, names, group[0][1], reference["now"])}: {places}'
                        + ('(same first difference; these copies also differ on other representative values)' if apart else ''))
            fresh = [row for row in members if row['id'] in added]
            # The 4.3 finding: a copy of the reference is a `copies:` member (a structure finding, never red, D1); one this
            # change adds or edits is new (its baseline version is not compared here, so it never was broken at the task
            # start), the reference and the copies the baseline had as they were are old (the agreement is the current one).
            from .health import Issue, LINES_ONLY, copies_step
            # The step says how they resemble and who decides (R101), as the structural copies' (`health.copies_step`).
            if category == 'copy':
                step = copies_step(f'copies:{owner.name}', f'they answer as the reference {owner.qual} on {compared_count} '
                                   'representative values (not a proof)',
                                   f'calling {owner.qual} or marking each copy same {owner.name} keeps them in agreement')
            else:
                share = min(_similarity(row['shape'], home['shape']) for row in members)
                step = copies_step(f'copies:{owner.name}', f'they resemble the reference {owner.qual} (structural similarity {share:.2f})',
                                   f'calling {owner.qual} or marking each copy same {owner.name} makes them agree')
            parts = tuple((row['id'], f'{row["file"]}:{row["qual"]}', f'is a {category} of the reference {owner.file}:{owner.qual}',
                           step) for row in members)
            facts = dict(family='copies', subject=f'copies of {owner.name}', parts=parts,
                         broken=f'was a {category} of the reference at task start',
                         fresh=frozenset(row['id'] for row in members if row['id'] in added and old_owner or row['id'] in edited))
            if category == 'diverged copy':
                found.issues.append(Issue(f'copies:{owner.name}', 5, f'copy {owner.name}', f'reference {label}: {text}', step,
                                          frozenset({owner.target, *(row['id'] for row in members)}),
                                          frozenset({owner.file, *(row['file'] for row in members)}), **facts))
            elif category == 'copy' and fresh and old_owner:
                found.issues.append(Issue(f'copies:{owner.name}', LINES_ONLY, f'copy {owner.name}', f'reference {label}: {text}',
                                          step, frozenset(row['id'] for row in members),
                                          frozenset(row['file'] for row in members), **facts))
    found.stats.update(copy_candidates=candidates_seen, copy_seconds=time.perf_counter() - started)
    covered = {part[0] for issue in found.issues for part in issue.parts}
    if unmatched := added - covered:
        found.lines.extend(_matching_body_leads(graph, unmatched, added))
    if complete:
        found.ran.add(COPY_DISCOVERY)
    return found


def _matching_body_leads(graph, candidates, added=None):
    """Show one existing decision implementation of a differently named new body, without replay or a verdict."""
    from ..structure.store import unpack
    from .signals import Line
    added = candidates if added is None else added
    functions, old = [], {}
    for ident, path, qual, raw in graph.con.execute(
            "SELECT n.id,n.file,n.qual,n.raw FROM node n JOIN file f ON f.path=n.file "
            "WHERE n.kind IN ('function','method') AND f.is_test=0 AND n.file LIKE '%.py' ORDER BY n.id"):
        if body := unpack(raw).get('body_fp'):
            row = (ident, path, qual)
            if ident in candidates:
                functions.append((*row, body))
            elif ident not in added:
                old.setdefault(body, []).append(row)
    for ident, path, qual, body in functions:
        match = next(((other_path, other_qual) for _, other_path, other_qual in old.get(body, ())
                      if qual.rpartition('.')[2] != other_qual.rpartition('.')[2]), None)
        if match:
            here, there = f'{path}:{qual}', f'{match[0]}:{match[1]}'
            yield Line('impact', f'matching-body:{ident}', ident,
                       f'{here} is new; its body matches {there} (structural similarity 1.00)',
                       "reusing it or marking both same NAME keeps them together; whether they must stay separate is the owner's decision",
                       (here, there))


def _references(index):
    """The registered references (`same NAME ref` on a production function) whose unregistered copies `discover`
    looks for."""
    return [a for a in index.entries if a.kind == 'sensor' and a.owner and a.source_role == 'production' and not a.issues]


STRUCTURAL_COPIES, COPY_DISCOVERY = 'structural copies', 'copy discovery'     # the two checks naming `copies:` findings


def families_ran(found, index):
    """Put into `found.ran` the families every check of which judged the whole project in this run, as a known
    entry's `known fixed?` needs (`signals.deliver`): the checks add their family themselves, except `copies`, whose
    findings come from two checks: the structural one (`health.copies`, every run) and copy discovery (`discover`,
    `check` only, the copies of each registered reference; all of them only with `--all`). The family ran when the
    first did and the second did too, or there is no reference whose copy it could name. The changed-alone
    comparison judges only what a change edits, so its family never ran in this sense."""
    if STRUCTURAL_COPIES in found.ran and (COPY_DISCOVERY in found.ran or not _references(index)):
        found.ran.add('copies')
    else:
        found.ran.discard('copies')
    return found


def _owner_at_baseline(change, owner):
    """Did the baseline commit already declare this owner (same name and function)?"""
    if not change.baseline:
        return False
    text = change.old_text(owner.file)
    if text is None or 'flowguard:' not in text:
        return False
    from .anchors import foreign_owners, source_facts
    if not owner.file.endswith('.py'):
        rows = foreign_owners(text, owner.module, owner.file).get('anchors', ())
    else:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return False
        rows = source_facts(tree, text, owner.module, owner.file).get('anchors', ())
    if owner.kind == 'owner':                   # a data owner: the same rule, its pairs included
        return any(row['kind'] == 'owner' and row['name'] == owner.name and tuple(row.get('pairs', ())) == owner.pairs
                   for row in rows)
    return any(row['name'] == owner.name and row['qual'] == owner.qual and row.get('owner') for row in rows)


# ---- one changed, its former twins not (unregistered too) ---------------------------------------------

def changed_alone(cfg, graph, index, change):
    """A changed function whose old version agreed with unchanged look-alikes on every representative
    value, while the new one differs: those copies probably needed the same change. When one of the changed
    functions has a flowguard comment (`same NAME`), that name's `changed-alone:` finding (red) names them."""
    from . import cells as C
    from .anchors import Parameter, parameter_kind, _annotation
    found = Findings()
    if not change.baseline:
        return found
    started = time.perf_counter()
    impact = change.impact()
    touched = set(impact['changed']) | set(impact['added'])
    if not any(ident.partition(':')[0] for ident in impact['changed']):
        return found                      # nothing changed: no function to compare with its look-alikes
    functions = _functions(graph, cfg)
    by_id = {row['id']: row for row in functions}
    anchored = {a.target: a for a in index.entries if a.kind == 'sensor'}
    alone, examined = {}, 0
    for ident in sorted(set(impact['changed'])):
        row = by_id.get(ident)
        old_text = change.old_text(row['file']) if row else None
        if row is None or row['simple'] is None or not row['simple'] or old_text is None:
            continue
        from .runtime import _functions as definitions
        try:
            old_node = dict(definitions(ast.parse(old_text))).get(row['qual'])
        except SyntaxError:
            continue
        if old_node is None or _simple_parameters(old_node) != row['simple']:
            continue
        from flowguard.structure.extract import own_nodes, shape, strip_doc
        old_shape = set(shape(own_nodes(strip_doc(old_node.body))))
        old_numbers = _numbers(old_node)
        peers = [other for other in functions if other['id'] not in touched
                 and other['simple'] is not None and len(other['simple']) == len(row['simple'])
                 and (_similarity(other['shape'], old_shape) >= SIMILAR_SHAPE or other['constants'] & old_numbers)]
        peers = sorted(peers, key=lambda other: (-_similarity(other['shape'], old_shape), other['id']))[:PEERS]
        if not peers:
            continue
        kinds = {}
        for argument in (*row['node'].args.posonlyargs, *row['node'].args.args):
            try:
                kind = parameter_kind(Parameter(argument.arg, '', _annotation(argument.annotation), 'input', True), 0.0)
            except ValueError:
                kind = None
            if kind is None:
                break
            kinds[argument.arg] = kind
        if len(kinds) != len(row['simple']):
            continue
        literals = [n.value for tree in (old_node, row['node']) for n in ast.walk(tree) if isinstance(n, ast.Constant)]
        axes = {name: list(dict.fromkeys([*C.points(kind, [C.coerce(v, kind) for v in literals if kind.accepts(C.coerce(v, kind))]),
                                          *C.representatives(kind)], ))
                for name, kind in kinds.items()}
        base = {name: values[0] for name, values in axes.items()}
        rows = [dict(base, **{name: value}) for name, values in axes.items() for value in values]
        mine, why = _replay(row, rows, row['simple'], old_text)
        missing = _not_compared(mine['before'], mine['now']) if mine is not None else why
        if missing:
            found.lines.append(_not_compared_line(row, missing))
        if mine is None or not mine['compared'] or not any(_same(a, b) is False for a, b in zip(mine['before'], mine['now'])):
            continue            # no comparable old version, or the edit kept every representative's result
        examined += 1
        twins = []
        for peer in peers:
            theirs, _ = _replay(peer, rows, row['simple'])
            if theirs is None:
                continue
            if missing := _not_compared(mine['before'], theirs['now']):
                found.lines.append(_not_compared_line(peer, missing))
            comparison = [_same(a, b) for a, b in zip(mine['before'], theirs['now']) if _same(a, b) is not None]
            if comparison and all(comparison) and any(_same(a, b) is False for a, b in zip(mine['now'], theirs['now'])):
                twins.append(peer)
        if twins:
            alone[row['id']] = (row, sorted(twins, key=lambda peer: peer['id']))
    merged = {}
    for row, twins in alone.values():     # several edits that left the same copies behind: one finding
        merged.setdefault(tuple(peer['id'] for peer in twins), (twins, []))[1].append(row)
    for twins, changed in merged.values():
        # The owner among the changed is the one named: its copies follow it, as the same-name red says.
        owned = [item for item in changed if item['id'] in anchored and anchored[item['id']].owner]
        row = owned[0] if owned else min(changed, key=lambda item: (len(item['qual']), item['qual']))
        anchor = anchored[row['id']] if owned else next((anchored[item['id']] for item in changed if item['id'] in anchored), None)
        if anchor is None:
            continue            # only a changed function with a flowguard comment has a finding
        # The owner is the reference: its copies follow it, and a copy that left it goes back to it. Without
        # one among them no copy is chosen: an intended change goes to every copy, any other is undone.
        owner = next((peer for peer in twins if peer['id'] in anchored and anchored[peer['id']].owner
                      and anchored[peer['id']].name == anchor.name), None)
        quals = ', '.join(item['qual'] for item in changed)
        if anchor.owner:
            step = f'update together, or call {row["qual"]}'
        elif owner:
            step = f'make {quals} match reference {owner["qual"]}({owner["file"]}:{owner["line"]})'
        else:
            step = f'first decide which copy is correct: for an intended change, update together or call {row["qual"]}; otherwise make {quals} return to the original behavior'
        found.issues.append(_changed_alone_issue(anchor, changed, twins, _ascii(step)))
    found.stats.update(changed_examined=examined, changed_seconds=time.perf_counter() - started)
    return found


def _not_compared_line(row, reason):
    """A `not compared` line of the changed-alone comparison: a function whose old and new results (or a copy's)
    could not be compared on some inputs."""
    from .signals import Line
    place = f'{row["file"]}:{row["qual"]}'
    return Line('not compared', 'not compared:' + row['id'], row['id'], f'{place} ({reason})', 'not a failure', (place,), (reason,))


def _changed_alone_issue(anchor, changed, twins, step):
    """The `changed-alone:` finding of one registered name: one member per changed function whose unchanged former
    copies now answer differently. New by construction: the comparison is this change's old against its new code."""
    from .health import Issue, LINES_ONLY
    copies = '  '.join(f'{peer["file"]}:{peer["qual"]}' for peer in twins)
    what = (f'changed behavior; {_counted(len(twins), "copy", "copies")} that answered the same '
            + ('is' if len(twins) == 1 else 'are') + f' unchanged: {copies}')
    parts = tuple((item['id'], f'{item["file"]}:{item["qual"]}', what, step) for item in changed)
    return Issue(f'changed-alone:{anchor.name}', LINES_ONLY, f'changed alone {anchor.name}',
                 f'{anchor.name}: ' + ', '.join(place for _, place, _, _ in parts) + ' ' + what, step,
                 frozenset(item['id'] for item in changed), frozenset(item['file'] for item in changed),
                 family='changed-alone', subject=f'same {anchor.name}', parts=parts,
                 fresh=frozenset(item['id'] for item in changed))


def check_findings(cfg, graph, index, base=None, *, everything=False, static=None):
    """`check`: the static findings with copy discovery and the changed-alone comparison."""
    if static is None:
        return static_findings(cfg, graph, index, base, everything=everything, replay=True)
    # Pytest already assembled the static facts. Replay remains outside its session and can add
    # copy issues; the combined summary counts those without running the static checks twice.
    from . import health
    change = Change(cfg, graph, baseline(cfg, base))
    found = discover(cfg, graph, index, change, everything=everything).extend(changed_alone(cfg, graph, index, change))
    return health.assess(families_ran(Findings().extend(static).extend(found), index))


def show_lines(cfg, graph, index, name):
    """`show NAME` of an owner, each agreement in its 4.3 spelling with its place: a writers agreement with the writes
    outside it, a together agreement with its except= functions, a reference (`same NAME ref`) with its unregistered
    look-alikes; and for a writers or together agreement the fix the red line leaves out (4.7: a red line names no
    way to silence it)."""
    lines, listed = [], set()
    name_outside = set()
    agreements = index.named(name)
    for owner in agreements:
        if owner.kind == 'owner' and owner.writers:
            rows, _, outside = _writers_rows(graph, owner)
            where = _agreement_place(graph, owner, "writers")
            lines.append(_writers_head(graph, owner))
            lines.extend('outside writers: ' + _plain(row) for row in outside if not _name_only(row))
            name_outside.update(_write_site(row) for row in outside if _name_only(row))
            unclear = [row for row in rows if row.get('unclear')]
            lines.extend('unclear: ' + _plain(row) + f' {row.get("reason", "")}' for row in unclear)
            listed.update(_write_site(row) for row in [*outside, *unclear])
            if outside:
                lines.append(f'fix: call {" or ".join(_writer_names(graph, owner))} instead; adding a '
                             f"function to the writers agreement ({where}) loosens it, which is the owner's decision")
        if owner.kind == 'owner' and owner.pairs:
            lines.append(_together_head(graph, owner))
            broken = _together_misses(cfg, graph, owner)
            lines.extend(f'missing {pair}: ' + _plain(row) for pair, missing in broken for row in missing)
            listed.update(_write_site(row) for _, missing in broken for row in missing)
            if broken:
                lines.append(_pair_fix(graph, owner, [pair for pair, _ in broken]))
        if owner.kind == 'literal':
            lines.append(f'same {owner.name}{" ref" * owner.owner} {owner.file}:{owner.target_line} '
                         f'{owner.qual} = {owner.literal}')
        if owner.kind == 'sensor' and owner.owner:
            functions = _functions(graph, cfg)
            home = next((row for row in functions if row['id'] == owner.target), None)
            registered = {a.target for a in index.entries if a.kind == 'sensor'}
            if home is None:
                continue
            similar = [row for _, row, _ in _look_alikes(functions, home, registered, _rare_numbers(graph))]
            lines.append(f'same {owner.name} ref {owner.file}:{owner.target_line}; {len(similar)} unregistered look-alikes '
                         '(not run here; check --all compares them)')
            lines.extend(f'look-alike {row["file"]}:{row["line"]} {row["qual"]}' for row in similar)
    lines.extend(name_write_lines(graph, agreements, name, listed=listed, outside=name_outside))
    return lines


def _plain(row, *, match=True):
    """One write as `show_lines` lists it: `file:line function (kind, value ...)`."""
    value = f', value {row["value"]!r}' if 'value' in row else ''
    action = f'{row["method"]}, in place' if row['kind'] == 'inplace' else row['kind']
    return f'{row["file"]}:{row["line"]} {row["function"]} ({action}{value})' + (_name_only(row) if match else '')


def _together_misses(cfg, graph, owner):
    """[(partner, the write rows that miss it)] of a together agreement, as the block's pair finding reads them
    (`_Pairs.misses`, no baseline): the writes `show NAME` marks, before the fix line it then prints. Read once per
    map handle and agreement (`show_lines` and `agreement_writes` both ask)."""
    held = graph._derived.setdefault('together_misses', {})
    key = (owner.name, owner.file, owner.line)
    if key not in held:
        held[key] = [(pair, missing) for pair, missing, *_ in _Pairs(Change(cfg, graph, None)).misses(owner)]
    return held[key]


def _writers_head(graph, owner):
    """A writers agreement in its 4.3 spelling with its place, the first line `show_lines` gives it."""
    writers = ','.join(_spelled(graph, owner.module, writer) for writer in owner.writers)
    return f'writers {owner.name} {writers} {_agreement_place(graph, owner, "writers")}'


def _together_head(graph, owner):
    """A together agreement in its 4.3 spelling (on= and except= kept) with its place, as `show_lines` gives it."""
    exceptions = ','.join(_spelled(graph, owner.module, item.partition('(')[0], path=True) + '(' + item.partition('(')[2]
                          for item in owner.alone)
    return (f'together {owner.name} {",".join(owner.pairs)}' + (f' on={owner.on}' if owner.on else '')
            + (f' except={exceptions}' if exceptions else '') + f' {_agreement_place(graph, owner, "pairs")}')


def agreement_heads(graph, index):
    """[(name, line, file, names)] of every comment agreement of the source index, for the first lines of `show NAME`
    and `show PATH` (`cli._concerning`): a writers or a together agreement and each `same NAME` or `same NAME ref`
    copy; `line` as `show_lines` spells it with its place (a data agreement's comment line, the function a `same`
    copy marks), `file` the file it is written in, and `names` what it concerns: its field and each partner field
    (`Model.field`, `Model.*` for every field of that model), a `same` copy's NAME, and as sites `path:symbol` (the
    symbol as a known.toml site writes it) each writers and except= function, the function a `same` copy marks and
    the function a data agreement's comment sits right above (blank, comment and decorator lines between)."""
    from flowguard.structure import store
    from .anchors import _declared_name
    texts = {}

    def site(position):
        row = graph.con.execute('SELECT file, qual, raw FROM node WHERE id = ?', (position,)).fetchone()
        return f'{row[0]}:{_declared_name(row[0], row[1], store.unpack(row[2]) if row[2] else {})}' if row else None

    def below(file, line):
        if line is None:
            return None
        if file not in texts:
            path = graph.root / file
            texts[file] = read_source(path).splitlines() if path.is_file() else []
        lines, first = texts[file], line
        while first < len(lines) and (not lines[first].strip() or lines[first].lstrip().startswith(('#', '//'))):
            first += 1
        declared = first
        while declared < len(lines) and lines[declared].lstrip().startswith('@'):
            declared += 1
        row = graph.con.execute("SELECT id FROM node WHERE file = ? AND line IN (?, ?) AND kind IN ('function', 'method') "
                                'ORDER BY line DESC LIMIT 1', (file, first + 1, declared + 1)).fetchone()
        return site(row[0]) if row else None
    heads = []
    for anchor in index.entries:
        if anchor.kind == 'owner' and (anchor.writers or anchor.pairs):
            if anchor.writers:
                sites = [*map(site, anchor.writers), below(anchor.file, _agreement_line(graph, anchor, 'writers'))]
                heads.append((anchor.name, _writers_head(graph, anchor), anchor.file, [anchor.name, *filter(None, sites)]))
            if anchor.pairs:
                sites = [*(site(item.partition('(')[0]) for item in anchor.alone),
                         below(anchor.file, _agreement_line(graph, anchor, 'pairs'))]
                heads.append((anchor.name, _together_head(graph, anchor), anchor.file,
                              [anchor.name, *(pair.partition('=')[0] for pair in anchor.pairs), *filter(None, sites)]))
        elif anchor.kind in ('sensor', 'literal'):
            heads.append((anchor.name, f'same {anchor.name}{" ref" * anchor.owner} {anchor.file}:{anchor.target_line}',
                          anchor.file, [anchor.name, *filter(None, [f'{anchor.file}:{anchor.qual}' if anchor.kind == 'literal'
                                                                    else site(anchor.target)])]))
    return heads


def field_spellings(graph):
    """{casefolded spelling: its spellings as the schema declares them} of each Prisma model field and of each
    model's every field: `Model.field` and the `table.column` of its `@@map` and `@map` name the same column, and
    `Model.*` and `table.*` every column of that table, so `show project_requests.status` finds what a known site or
    an agreement writes as `ProjectRequest.status` (and `ProjectMember.*` for `show project_members`), and the
    other way round."""
    found = {}
    for schema in graph.schemas():
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            table = item.get('table') or item['name']
            pairs = [({f'{item["name"]}.{column["name"]}', f'{table}.{column.get("column") or column["name"]}'})
                     for column in item.get('fields', ())] + [{f'{item["name"]}.*', f'{table}.*'}]
            for names in pairs:
                for name in names:
                    found.setdefault(name.casefold(), set()).update(names)
    return found


def _field_writes(graph, name):
    """The field's write rows and name matches, shared by its show sections."""
    fields = graph._derived.setdefault('agreement_field_writes', {})
    if name not in fields:
        fields[name] = graph.writes(name, by_name=True)
    return fields[name]


def name_write_lines(graph, agreements, name, *, listed=(), outside=()):
    held, unheld = _name_matches(graph, agreements, name)
    matched = [row for row in held if _name_only(row) and (_write_site(row) not in listed or _write_site(row) in outside)]
    lines = []
    if matched:
        writers = any(owner.kind == 'owner' and owner.writers for owner in agreements)
        caption = ' (a writers agreement holds them)' if writers else ''
        lines.append('writes matched by field name only' + caption)
        for row in matched:
            prefix = 'outside writers: ' if _write_site(row) in outside else '  '
            lines.append(prefix + _plain(row))
    if unheld:
        lines.append('matched by field name only (not held)')
        lines.extend('  ' + _plain(row, match=False) for row in unheld)
    if matched or unheld:
        lines.append('untyped writes not counted')
    return lines


def _name_matches(graph, agreements, name):
    """The field's name matches, split according to whether any agreement of that field holds them."""
    classes = {_agreed_class(graph, owner) for owner in agreements if owner.kind == 'owner' and (owner.writers or owner.pairs)}
    held, unheld = [], []
    tests = {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    for row in _field_writes(graph, name):
        if (_name_only(row) or row.get('form') == 'key') and not _test_write(graph, row, tests):
            if classes:
                accepted = any(holds_field(row, graph=graph, cls=cls) for cls in classes)
            else:
                accepted = row.get('language') == 'python' and row.get('form') != 'key' and row.get('kind') != 'inplace'
            (held if accepted else unheld).append(row)
    return held, unheld


def _write_site(row):
    return row['file'], row['line'], row['function'], row['kind']


def _writers_rows(graph, owner):
    """(every write of a writers agreement's field that it holds, also by field name alone (`_held_writes`: of its own
    class, no class-body default); the test fixtures among them; the writes outside its writers that are neither unclear
    nor a fixture), as `show_lines` lists them."""
    tests = {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    rows = _held_writes(graph, owner, _field_writes(graph, owner.name))
    fixtures = [row for row in rows if _test_write(graph, row, tests)]
    outside = [row for row in rows if not row.get('unclear') and not _allowed(row, owner.writers) and row not in fixtures]
    return rows, fixtures, outside


def other_class(graph, index, name, row):
    """What `show NAME` of a data agreement's field says of a write that no agreement of `name` holds by its class
    (`_of_class`, PEMELPM-318): `another class, tools.build:Project: not held`; '' for any other write."""
    agreements = [owner for owner in index.named(name) if owner.kind == 'owner' and (owner.writers or owner.pairs)]
    if not agreements or any(_of_class(graph, row, _agreed_class(graph, owner)) for owner in agreements):
        return ''
    return f'another class, {graph.defining_class(row["owner"] + ":" + row["model"])}: not held'


def agreement_writes(cfg, graph, index, name):
    """{(file, line, function, kind)} of the writes `show_lines` lists for the agreements of `name` (outside a writers
    agreement's writers, test fixtures it does not allow, unclear ones; a together agreement's writes that miss a
    partner): `show` lists every other write of the field once."""
    agreements = index.named(name)
    _, unheld = _name_matches(graph, agreements, name)
    listed = {_write_site(row) for row in unheld}
    for owner in agreements:
        if owner.kind == 'owner' and owner.writers:
            rows, _, outside = _writers_rows(graph, owner)
            listed.update(_write_site(row) for row in [*outside, *(row for row in rows if row.get('unclear'))])
        if owner.kind == 'owner' and owner.pairs:
            listed.update(_write_site(row) for _, missing in _together_misses(cfg, graph, owner) for row in missing)
    return listed


def _spelled(graph, module, position, *, path=False):
    """A writers or except= position (`module:function`) as a 4.3 comment in `module` spells it: a function of that
    file bare (except= needs its path, `path`), another file's path:function, a JS/TS function by its declared name
    (`anchors._declared_name`); a position the map does not hold as it is (its comment's line is red)."""
    from flowguard.structure import store
    from .anchors import _declared_name
    row = graph.con.execute('SELECT file, module, qual, raw FROM node WHERE id = ?', (position,)).fetchone()
    if row is None:
        return position
    file, own, qual, raw = row
    declared = _declared_name(file, qual, store.unpack(raw) if raw else {})
    return declared if own == module and not path else f'{file}:{declared}'


def position_spelling(graph, position):
    """A map function (`module:qual`) as a step that tells the agent to write a writers or together comment spells it:
    its file and the name a comment's position resolves to it by (`_spelled` with its path, `anchors._declared_name`:
    `backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry` for a method of an object literal
    or class, a Python function's qual)."""
    return _spelled(graph, None, position, path=True)


def _pair_fix(graph, owner, pairs):
    """The fix line `show_lines` prints after the writes that miss a partner (`pairs`, as the agreement spells them)."""
    scope = {'update': ' (the agreement holds updates only)', 'create': ' (the agreement holds creates only)'}.get(owner.on, '')
    return (f'fix: also write {", ".join(pairs)} in the same operation as each write marked missing{scope}; an '
            f'except=path:function(reason) on the together agreement ({_agreement_place(graph, owner, "pairs")}) loosens '
            'it, which is the owner\'s decision and the next run shows as loosened')


def model_known(graph, model):
    """Does the map know `model`: a Prisma model of that name (or of that table, `@@map`), a SQL table, a top-level
    TS interface, class or type alias, or a class of the map (Python, C#)? `show Model.field` lists the zod keys of
    the field's name only for a model it knows (`declaration_lines`)."""
    folded = model.casefold()
    for schema in graph.schemas():
        if schema['kind'] == 'prisma':
            if any(item['name'] == model or (item.get('table') or '').casefold() == folded for item in schema.get('models', ())):
                return True
        elif any((item.get('name') or item.get('table') or '').casefold() == folded
                 for item in [*schema.get('tables', ()), *schema.get('changes', ())]):
            return True
    if model in graph.ts_type_files():
        return True
    return graph.con.execute("SELECT 1 FROM node WHERE kind = 'class' AND (qual = ? OR qual LIKE ?) LIMIT 1",
                             (model, '%.' + model)).fetchone() is not None


def field_absent(graph, model, field):
    """What the map knows `model` as when that has no field `field`: the Prisma models of that name or `@@map`
    table and the SQL tables of that name, whose fields and columns the map reads (`Prisma model Job (table
    jobs)`, `database table bookings`), and the top-level TS types of that name (`TS type Job`); [] when none of
    them is a Prisma model or SQL table, or one of them has the field: a Prisma field of that name or column
    (`@map`), a column of that name in a table of the model (its `@@map` table too) as the SQL descriptions the
    columns check compares give it (`sql.describe`: each file's CREATE TABLE, ALTER ADD, DROP and RENAME COLUMN
    in order, SQLite's rebuild `ALTER TABLE new_t RENAME TO t`, the Prisma migrations of a folder as one; a
    CREATE TABLE ... AS SELECT has every column) or as an upgrade script's ALTER ADD gives a table another file
    creates (`altered`), a TS type's member (a TS type that `extends` another, or whose
    members are not an object type, counts as having it). `show Model.field` then lists no zod key of that name,
    which would match by the name alone (`declaration_lines`)."""
    from ..structure.readers.sql import describe
    folded, column = model.casefold(), field.casefold()
    known, tables = [], {folded}
    for schema in graph.schemas():
        if schema['kind'] != 'prisma':
            continue
        for item in schema.get('models', ()):
            if item['name'] == model or (item.get('table') or '').casefold() == folded:
                if any(entry['name'] == field or (entry.get('column') or '').casefold() == column for entry in item.get('fields', ())):
                    return []
                tables.add((item.get('table') or item['name']).casefold())
                known.append(f'Prisma model {item["name"]}' + (f' (table {item["table"]})' if item['name'] != model else ''))
    for description in describe(graph.schemas()):        # the tables as the columns check reads them
        for key, table in description['tables'].items():
            if key in tables:
                if table['columns'] is None or column in table['columns']:
                    return []           # a CREATE TABLE ... AS SELECT does not spell its columns
                if key == folded:
                    known.append(f'database table {table["name"]}')
        if any(column in description['altered'].get(key, ()) for key in tables):
            return []
    if not known:
        return []
    for path in sorted(graph.ts_type_files().get(model, ())):
        members = _ts_members(graph, path, model)
        if members is None or field in members:
            return []
        known.append(f'TS type {model}')
    return list(dict.fromkeys(known))


def _ts_members(graph, path, name):
    """The member names of the top-level TS interfaces, object type aliases and classes `name` of one file (its
    fields, methods and a constructor's parameter properties); None when one of them has members this does not
    read: it `extends` another, is a type alias of anything but an object type, or has an index signature."""
    from ..structure.readers.common import parse, text
    from ..structure.readers.registry import language_for
    source, tree = parse((graph.root / path).read_bytes(), language_for(path))
    members, seen = set(), False
    for statement in tree.root_node.named_children:
        node = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if node is None or node.type not in ('interface_declaration', 'type_alias_declaration', 'class_declaration',
                                             'abstract_class_declaration') \
                or text(node.child_by_field_name('name'), source) != name:
            continue
        seen = True
        body = node.child_by_field_name('value') if node.type == 'type_alias_declaration' else node.child_by_field_name('body')
        if body is None or body.type not in ('object_type', 'interface_body', 'class_body') or any(
                child.type == 'extends_type_clause' or child.type == 'class_heritage' and any(
                    part.type == 'extends_clause' for part in child.named_children) for child in node.named_children):
            return None
        for member in body.named_children:
            if member.type == 'index_signature':
                return None
            key = member.child_by_field_name('name')
            if key is not None:
                members.add(text(key, source)[1:-1] if key.type == 'string' else text(key, source))
            if member.type == 'method_definition' and text(key, source) == 'constructor':
                for parameter in member.child_by_field_name('parameters').named_children:
                    pattern = parameter.child_by_field_name('pattern')
                    if pattern is not None and pattern.type == 'identifier' and any(
                            child.type in ('accessibility_modifier', 'override_modifier') or child.type == 'readonly'
                            for child in parameter.children):
                        members.add(text(pattern, source))
    return members if seen else None


def _declared_by_tests(row):
    """Do only test files declare this value set (`MapHandle.value_sets` row): the files declaring a TS type's member
    with it (its `scope`), or the files of an enum or a CHECK (`is_test_file`, the map's test flag)?"""
    return all(map(is_test_file, row['scope'] if row['kind'] == 'ts-type' else row['files']))


def _where(places):
    """The places of one declaration as `show` prints them: the first three, then how many more."""
    return ', '.join(places[:3]) + (f' and {len(places) - 3} more' if len(places) > 3 else '')


def value_sets_named(graph, name, *, file=None):
    """[(values, where, files, used, enum)] of the value sets declared under `name`, one selection for the values lines
    of `show NAME` (`declaration_lines`) and a `generate values NAME` region (`docs.generated`): for `Model.field` the
    map's value sets of that key (`MapHandle.value_sets`: an enum of a schema in use, a CHECK, a TS type's member),
    then the enum each Prisma schema the value gate does not read types the field with; for any other name the JS/TS
    value sets declared under it (`MapHandle.declarations(exported=False)`), then the Prisma enums of that name in
    every schema the map reads (`_schema_enums`). A set only test files declare is left out (`is_test_file`,
    `_declared_by_tests`). `where` is what its values line prints in parentheses (a schema not in use says so),
    `files` the files that declare it, `used` False for the enum of a schema the code does not use (which show lists
    and a region does not write), `enum` whether it is a Prisma enum (which a region prefers)."""
    model, dot, field = name.partition('.')
    found = {}
    if dot and field and '.' not in field:
        for item in graph.value_sets():
            if item['name'] == name and not _declared_by_tests(item) and (file is None or file in item['files']):
                places, files, kinds = found.setdefault(tuple(item['values']), ([], [], set()))
                places.append(item['where'])
                files.extend(item['files'])
                kinds.add(item['kind'])
        rows = [(values, _where(places), tuple(dict.fromkeys(files)), True, 'prisma-enum' in kinds)
                for values, (places, files, kinds) in found.items()]
        return rows + [row for row in _schema_enums(graph, model=model, field=field) if file is None or file in row[2]]
    for item in graph.declarations(exported=False):
        if item['name'] == name and not is_test_file(item['file']) and (file is None or file == item['file']):
            places, files = found.setdefault(tuple(item['values']), ([], []))
            places.append(f'{item["file"]}:{item["line"]}')
            files.append(item['file'])
    rows = [(values, _where(places), tuple(dict.fromkeys(files)), True, False)
            for values, (places, files) in found.items()]
    return rows + [row for row in _schema_enums(graph, enum=name) if file is None or file in row[2]]


def _schema_enums(graph, *, enum=None, model=None, field=None):
    """[(values, where, files, used, True)] of Prisma enums (`archived` files and test files left out), one row per enum
    name, members and state of its schema: with `enum`, each enum of that name in every schema the map reads; with `model`
    and `field`, the enum that types the field in each schema the value gate does not read (`MapHandle.value_sets`
    holds the enums of the schemas in use): a schema not in use (`prisma_schemas_in_use`: a provider template such as
    `schema.sqlite.prisma`), and a guessed schema whose model a schema in use defines. `where` names the enum and
    where it is declared, then the schema's state unless it is in use: `enum AssignmentStatus
    backend/prisma/schema.sqlite.prisma:36, a schema not in use`; `used` whether the code uses that schema for it (a
    schema in use; a guessed one where no schema in use defines the model, as `MapHandle.value_sets` takes it)."""
    from flowguard.structure.readers.prisma import schema_folders
    in_use, guessed = graph.prisma_schemas_in_use(), graph.prisma_schemas_guessed()
    schemas = schema_folders(graph._live_prisma())
    defined = {item['name'] for schema in schemas if schema['files'][0] in in_use and schema['files'][0] not in guessed
               for item in schema['models']}
    found = {}
    for schema in schemas:
        first = schema['files'][0]
        enums = {item['name']: item for item in schema['enums']}
        if enum is not None:
            why = '' if first in in_use and first not in guessed else 'a schema not in use' if first not in in_use \
                else 'a guessed schema'
            named = [enums[enum]] if enum in enums else []
        elif first in in_use and (first not in guessed or model not in defined):
            continue                    # value_sets holds this schema's enums
        else:
            why = 'a schema not in use' if first not in in_use else 'a guessed schema; a schema in use defines the model'
            named = [enums[column['type']] for item in schema['models'] if item['name'] == model
                     for column in item['fields'] if column['name'] == field and column['type'] in enums]
        for item in named:
            if item['fields'] and not is_test_file(item['file']):
                values = tuple(member['name'] for member in item['fields'])
                found.setdefault((values, item['name'], why), []).append((item['file'], item['line']))
    rows = []
    for (values, name, why), places in found.items():
        state = why if len(places) == 1 else {'a guessed schema': 'guessed schemas'}.get(why, why.replace('a schema', 'schemas'))
        where = f'enum {name} ' + ', '.join(f'{file}:{line}' for file, line in places) + (f', {state}' if why else '')
        rows.append((values, where, tuple(dict.fromkeys(file for file, _ in places)), why in ('', 'a guessed schema'),
                     True))
    return rows


def _spelled_value(written):
    """A JS/TS table value as a table line prints it: the literal as the source spells it (`'Day'`, `"Day"`, `true`,
    `null`, `8`), `(not a literal)` for any other expression (`appConfig.isProduction`)."""
    return '(not a literal)' if written is None else written


def mapped_fields(graph, name):
    """{`Model.field`: (model, field)} of the Prisma fields a `Model.field` or `table.column` names, in the schemas'
    order: a model by its name or its `@@map` table, a field by its name or its `@map` column, compared casefolded
    but a model's and a field's own name (code-0: `show assignments.fte_share` answers with Assignment.fteShare as
    `show Assignment.fteShare` does); {} for a name without one dot."""
    model, dot, field = name.partition('.')
    if not dot or not field or '.' in field:
        return {}
    folded, column = model.casefold(), field.casefold()
    found = {}
    for schema in graph.schemas():
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            if item['name'] == model or (item.get('table') or '').casefold() == folded:
                for entry in item.get('fields', ()):
                    if entry['name'] == field or (entry.get('column') or '').casefold() == column:
                        found.setdefault(f'{item["name"]}.{entry["name"]}', (item['name'], entry['name']))
    return found


CAMEL_WORDS = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+')     # `PSPElement`: PSP, Element


def _schema_models(schema, models):
    """The models of `models` a zod schema object belongs to (gate-3, GB-2): of those whose camel-case words its name
    holds as consecutive words, in any letter case, the one with the longest name (`lendingAssignmentCreateSchema`
    holds Assignment and LendingAssignment and belongs to LendingAssignment; `createAssignmentSchema` belongs to
    Assignment; `batchAssignSchema`, whose words are batch, assign and schema, to none); each of several equally
    long ones."""
    words = [word.casefold() for word in CAMEL_WORDS.findall(schema)]
    held = []
    for model in dict.fromkeys(models):
        parts = [word.casefold() for word in CAMEL_WORDS.findall(model)]
        if parts and any(words[start:start + len(parts)] == parts for start in range(len(words) - len(parts) + 1)):
            held.append(model)
    longest = max(map(len, held), default=0)
    return {model for model in held if len(model) == longest}


def _zod_lines(graph, names, models, *, paths=None):
    """The `zod key` lines of `declaration_lines` for the object keys `names` (`zod_bounds`, matched by the name
    alone): those of the field's own schema objects first, the ones that belong to one of `models` among the map's
    Prisma models and `models` (`_schema_models`, gate-3), then one line that says the others are keys of the same name
    in other schema objects, then those; in file and line order."""
    keys = {}
    for key in dict.fromkeys(names):
        keys.update(zod_bounds(graph, key, paths=paths))
    every = [*models, *(item['name'] for schema in graph.schemas() if schema['kind'] == 'prisma'
                        for item in schema.get('models', ()))]
    own, other = [], []
    for (file, schema, key, bounds), at in sorted(keys.items(), key=lambda item: (item[0][0], item[1][0])):
        (own if _schema_models(schema, every) & set(models) else other).append(
            f'zod key {key} in {schema}: {bounds} (' + _where([f'{file}:{line}' for line in at]) + ')')
    if not other:
        return own
    said = ('the zod line below is a key of the same name in another schema object' if len(other) == 1 else
            f'the {len(other)} zod lines below are keys of the same name in other schema objects') + ', matched by the name only'
    return [*own, said, *other]


def declaration_lines(graph, name, *, file=None):
    """`show NAME` (4.4): what the map already read about a name, ahead of who writes and reads it. For `Model.field`
    or `table.column`, the Prisma fields it names (`mapped_fields`: by the model's name or `@@map` table, the field's
    name or `@map` column), each distinct declaration in the Prisma schemas and in the SQL files with the files that
    declare it so (declarations that differ between files are lines of their own), the zod number schemas of an
    object key of the field's name and of each Prisma field's name (`_zod_lines`: the schema objects that belong to the
    model first, by the longest model name their name holds; only for a model the map knows, `model_known`, and not
    for a field its Prisma models, SQL tables and TS types lack, `field_absent`) and its value sets and those of each Prisma field (`value_sets_named`: an enum of a
    schema in use, a CHECK, a TS type, then the enum of each Prisma schema not in use that types the field); for a
    bare name, the value of a JS/TS module-level literal constant, an array of literals too, and of a module-level
    object whose every value is a literal and that no labels or values line shows (`const HOURS_PER_PERIOD = { DAY: 8,
    WEEK: 40 }`; a Python, C, C++ or C# module constant gives none: their rows name a field), the declaration of a
    module-level constant whose value is a call (`_called_constants`: `const batchAssignSchema = z.object(...)`, with
    the zod lines of the keys of the schema object of that name), the members of each value set declared under that
    name (a JS/TS set, a Prisma enum) and the keys and labels of each JS/TS table of that name the labels check reads
    (`MapHandle.labels_read`; another module-level object gives no line), each label as the source spells it. A value
    set, constant or table only test files declare is left out (`is_test_file`); a CHECK that code builds as a string
    and runs (`$executeRawUnsafe`) is not read: only `.sql` files give ranges and CHECK sets. A column line gives the
    type each SQL description (`sql.describe`, as the columns check reads them: a file, or a Prisma migrations folder
    as its migrations leave it, archives left out) ends with, at its last declaration, and the type an upgrade
    script's ALTER TABLE ADD gives a table another file creates (`added`)."""
    import json
    from ..structure.readers.sql import describe

    lines = []
    schemas = [schema for schema in graph.schemas() if file is None or file == schema['file']]
    model, dot, field = name.partition('.')
    if dot and field and '.' not in field:
        if not model_known(graph, model):
            return lines
        mapped = mapped_fields(graph, name)
        declared, tables, wanted = {}, {model.casefold()}, {field.casefold()}
        for schema in schemas:
            for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
                for column in item.get('fields', ()):
                    spelled = f'{item["name"]}.{column["name"]}'
                    if mapped.get(spelled) == (item['name'], column['name']):
                        tables.add((item.get('table') or item['name']).casefold())
                        text = column['type'] + ('[]' if column.get('list') else '') + ('?' if column.get('optional') else '')
                        text += f' {column["attributes"]}' if column.get('attributes') else ''
                        declared.setdefault((spelled, text), []).append(f'{schema["file"]}:{column["line"]}')
                        wanted.add((column.get('column') or column['name']).casefold())
        sql, bounded = {}, {}
        # Each SQL description's column as the columns check reads it (`sql.describe` of the files that are not
        # `archived`): the type its last declaration gives, a migrations folder's rebuilds applied (pt-smoke-1), and
        # the column an upgrade script adds to a table another file creates (code-0).
        for description in describe([schema for schema in schemas if not graph.archived(schema['file'])]):
            for key, table in description['tables'].items():
                if key in tables:
                    for column, last in table['declared'].items():
                        if column in wanted:
                            sql.setdefault(f'{table["name"]}.{table["columns"][column]} {last["type"] or "(no type)"}',
                                           []).append(f'{last["file"]}:{last["line"]}')
            for key, added in description['added'].items():
                if key in tables:
                    for column, last in added.items():
                        if column in wanted:
                            sql.setdefault(f'{last["table"]}.{last["name"]} {last["type"] or "(no type)"}',
                                           []).append(f'{last["file"]}:{last["line"]}')
        for schema in schemas:
            if schema['kind'] != 'sql':
                continue
            for item in [*schema.get('tables', ()), *schema.get('changes', ())]:
                if (item.get('name') or item.get('table') or '').casefold() in tables:
                    for bound in item.get('ranges', ()):
                        if bound['column'].casefold() in wanted:
                            low = f'{bound["low"]} {"<=" if bound["low_inclusive"] else "<"} ' if 'low' in bound else ''
                            high = f' {"<=" if bound["high_inclusive"] else "<"} {bound["high"]}' if 'high' in bound else ''
                            table_name = item.get('name') or item.get('table')
                            bounded.setdefault(f'{table_name}.{bound["column"]}: {low}{bound["column"]}{high}', []).append(
                                f'CHECK {schema["file"]}:{bound["line"]}')
        lines.extend(f'declared {spelled}: {text} ({_where(places)})' for (spelled, text), places in declared.items())
        lines.extend(f'column {text} ({_where(places)})' for text, places in sql.items())
        lines.extend(f'range {text} ({_where(places)})' for text, places in bounded.items())
        if not field_absent(graph, model, field):        # a key of a field the model lacks matches by its name alone
            lines.extend(_zod_lines(graph, [field, *(own for _, own in mapped.values())],
                                    [model, *(owner for owner, _ in mapped.values())],
                                    paths={file} if file is not None else None))
        for spelled in dict.fromkeys([name, *mapped]):
            lines.extend(f'values {spelled}: {" | ".join(map(str, values))} ({where})'
                         for values, where, *_ in value_sets_named(graph, spelled, file=file))
        return list(dict.fromkeys(lines))
    constants, tables = {}, {}
    declared_at = {(item['file'], item['line']) for item in graph.declarations(exported=False) if item['name'] == name and (file is None or file == item['file'])}
    for row in graph.assignments():
        if (file is None or file == row['file']) and row.get('target') == name and not row.get('field') and row.get('literal') and ':' not in row['node'] \
                and not is_test_file(row['file']) and (row['file'], row['line']) not in declared_at:
            constants.setdefault(json.dumps(row['value'], ensure_ascii=False), []).append(f'{row["file"]}:{row["line"]}')
    # The tables the labels check reads, their labels as the source spells them; a `{K: 'V'} as const` code object
    # is a value set: its values line only.
    labelled = set()
    for row in graph.labels_read(graph.label_rows()):
        if (file is None or file == row['file']) and row['name'] == name and (row['file'], row['line']) not in declared_at and not is_test_file(row['file']):
            labels = ', '.join(f'{key} {_spelled_value(row["written"][key])}' for key in row['values'])
            tables.setdefault(labels, []).append(f'{row["file"]}:{row["line"]}')
            labelled.add((row['file'], row['line']))
    # Another module-level object whose every value is a literal is a constant (pt-smoke-2: HOURS_PER_PERIOD), as the
    # source spells it; one with any other value, or a member the reader leaves out, prints nothing.
    objects = {}
    for row in graph.label_rows():
        if (file is None or file == row['file']) and row['kind'] == 'const_tables' and row['name'] == name and row['whole'] and None not in row['written'].values() \
                and not is_test_file(row['file']) and (row['file'], row['line']) not in declared_at | labelled:
            value = '{ ' + ', '.join(f'{key}: {spelled}' for key, spelled in row['written'].items()) + ' }'
            objects.setdefault(value, []).append(f'{row["file"]}:{row["line"]}')
    lines.extend(f'const {name} = {value} ({_where(places)})' for value, places in [*constants.items(), *objects.items()])
    for spelled, path, line in _called_constants(graph, name, declared_at, file=file):        # gate-4: a zod schema, a call
        lines.append(f'{spelled} ({path}:{line})')
        lines.extend(f'zod key {key} in {schema}: {bounds} (' + _where([f'{path}:{at}' for at in places]) + ')'
                     for (_, schema, key, bounds), places in zod_bounds(graph, schema=name, paths={path}).items())
    lines.extend(f'values {name}: {" | ".join(map(str, values))} ({where})'
                 for values, where, *_ in value_sets_named(graph, name, file=file))
    lines.extend(f'table {name}: {labels} ({_where(places)})' for labels, places in tables.items())
    return list(dict.fromkeys(lines))


CALLEE = re.compile(r"[\w$.<>\[\]?,'\" ]+")       # a callee a declaration line spells: names, members, type arguments


def _first_call(node):
    """The call a value makes first: through the callee of each call and the object of each member access, down to
    the call whose callee holds no other call (`z.object(...)` of `z.object({...}).strict()`, `wrap(...)` of
    `wrap(z.object({...}))`, `foo(...)` of `await foo().bar`); None for a value without a call."""
    found = None
    while node is not None:
        if node.type in ('call_expression', 'new_expression'):
            found = node
            node = node.child_by_field_name('function' if node.type == 'call_expression' else 'constructor')
        elif node.type in ('member_expression', 'subscript_expression'):
            node = node.child_by_field_name('object')
        elif node.type in ('parenthesized_expression', 'non_null_expression', 'as_expression', 'satisfies_expression',
                           'await_expression'):
            node = node.named_children[0] if node.named_children else None
        else:
            break
    return found


def _called_constants(graph, name, excluded=frozenset(), *, file=None):
    """[(declaration, file, line)] of the JS/TS module-level declarations of `name` outside test files whose value is
    no literal and holds a call (gate-4, Planning Tool's `show batchAssignSchema` printed only names that share a
    word): the keyword and the value up to its first call (`_first_call`), as the source spells it with its white
    space folded, then `(...)` for the arguments (`const batchAssignSchema = z.object(...)`, `export const
    lendingUpdateSchema = requireAtLeastOneValue(...)` as `const lendingUpdateSchema = requireAtLeastOneValue(...)`,
    `const cache = new Map<string, number>(...)`); a callee that is no name or member (an IIFE) is `(...)` too. A
    value without a call (an object, a template string, a function, a name) gives none, and so does a declaration
    at a place in `excluded` (a value set's)."""
    from ..structure.readers.common import parse, text
    from ..structure.readers.registry import ECMA, language_for
    rows = {}
    for row in graph.assignments(include_unknown=True):
        if (file is None or file == row['file']) and row.get('target') == name and not row.get('field') and not row.get('literal') and row.get('form') == 'declarator' \
                and ':' not in row['node'] and language_for(row['file']) in ECMA and not is_test_file(row['file']) \
                and (row['file'], row['line']) not in excluded:
            rows.setdefault(row['file'], set()).add(row['line'])
    found = []
    for file, wanted in rows.items():
        source, tree = parse((graph.root / file).read_bytes(), language_for(file))
        for statement in tree.root_node.named_children:
            declaration = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
            if declaration is None or declaration.type not in ('lexical_declaration', 'variable_declaration'):
                continue
            keyword = declaration.children[0].type
            for declarator in declaration.named_children:
                spot = declarator.child_by_field_name('name')
                value = declarator.child_by_field_name('value')
                if declarator.type != 'variable_declarator' or spot is None or text(spot, source) != name \
                        or spot.start_point.row + 1 not in wanted or value is None:
                    continue
                call = _first_call(value)
                if call is None:
                    continue
                given = call.child_by_field_name('arguments')
                end = given.start_byte if given is not None else call.end_byte
                callee = re.sub(r'\s*\.\s*', '.', ' '.join(source[value.start_byte:end].decode('utf-8').split()))
                callee = callee if CALLEE.fullmatch(callee) else '(...)'
                tail = '' if given is None else '`...`' if given.type == 'template_string' else '(...)'
                found.append((f'{keyword} {name} = {callee}{tail}', file, spot.start_point.row + 1))
    return found


def model_lines(graph, name, *, file=None):
    """`show MODEL` and `show table` (5.0, Planning Tool's `show CapacityCalendarEntry` printed only functions that
    share a word with it): a Prisma model of that name or `@@map` table, or a SQL table of that name, as one line per
    Prisma schema that declares it, with its `@@map` table and its number of fields (`model CapacityCalendarEntry
    (table capacity_calendar_entries): 20 fields (backend/prisma/schema.prisma:984)`), one line per SQL description
    that has the table (`sql.describe`: a file, or a Prisma migrations folder as its migrations leave the table) with
    its number of columns, archives left out as the column lines and the columns check leave them out
    (`MapHandle.archived`, Z-8: `docs/database-history/...` describes no database), then one line that counts its
    writes (`MapHandle.writes` rows of the model or table, one per write call) and its reads (`MapHandle.queries` of
    the model, `MapHandle.sql_reads` of its tables) and names the view that lists a field's: `show MODEL.FIELD`. []
    for any other name."""
    from ..structure.readers.sql import describe
    folded = name.casefold()
    lines, models, tables = [], set(), set()
    schemas = [schema for schema in graph.schemas() if file is None or schema['file'] == file]
    for schema in schemas:
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            table = item.get('table') or item['name']
            if item['name'] == name or table.casefold() == folded:
                models.add(item['name'])
                tables.add(table.casefold())
                mapped = f' (table {table})' if table != item['name'] else ''
                lines.append(f'model {item["name"]}{mapped}: {_counted(len(item.get("fields", ())), "field")} '
                             f'({schema["file"]}:{item["line"]})')
    tables.add(folded)
    for description in describe([schema for schema in schemas if not graph.archived(schema['file'])]):
        for key, table in sorted(description['tables'].items()):
            if key in tables:
                columns = 'columns the CREATE TABLE ... AS SELECT does not spell' if table['columns'] is None \
                    else _counted(len(table['columns']), 'column')
                where = f'{table["file"]}:{table["line"]}'
                if description['description'].endswith('/'):        # a migrations folder, read as one
                    where = f'{description["description"]} as its migrations leave it, created at {where}'
                lines.append(f'table {table["name"]}: {columns} ({where})')
    if not lines:
        return []
    written = [row for row in graph.writes(name) if row.get('model') in models
               or str(row.get('table') or '').casefold() in tables]
    calls = {(row['file'], row['call_line'], row['function'], row['kind']) for row in written}
    reads = [*(row for model in sorted(models) for row in graph.queries(model)),
             *(row for table in sorted(tables) for row in graph.sql_reads(table))]
    shown = sorted(models)[0] if models else name
    readers = {(row['file'], row['function']) for row in reads}
    lines.append(f'{shown} on the map: {_counted(len(calls), "write")} in '
                 f'{_counted(len({(row["file"], row["function"]) for row in written}), "function")}, '
                 f'{_counted(len(reads), "read")} in {_counted(len(readers), "function")}: python -m flowguard show '
                 f'{shown}.{"FIELD" if models else "COLUMN"} lists the writes and reads of one')
    return lines


HOLDER_METHODS = 3      # the methods a holder line names without --full


def method_holders(graph, name):
    """{(file, kind, place): [(line, member)]} of the module-level object literals (`export const capacityService =
    {`) and classes named `name` whose members the map holds, each member by its line: a function or method node
    whose `holder` is `name` and that no other function holds (`MapHandle.call_index` reads them so), named as a
    member access spells it (`member`: a method definition, and an arrow function or function expression that is a
    property or a class field, `getAll: (params) => ...`, so `show name.member` finds each, `cli._held_methods`). Kind
    and place are the reader's (`holder_kind`, `holder_line`: the class's line, or that of the declaration holding the
    object; a class expression `const Foo = class Bar {}` is the class Bar there)."""
    from flowguard.structure import store
    found = {}
    for file, qual, line, raw in graph.con.execute(
            "SELECT file, qual, line, raw FROM node WHERE kind IN ('function', 'method') AND file IS NOT NULL"):
        data = store.unpack(raw) if raw else {}
        if data.get('holder') == name and data.get('scope', '') in ('', name):
            found.setdefault((file, data['holder_kind'], data['holder_line']), []).append((line, data['member']))
    return found


def holder_lines(graph, name, *, full=False):
    """`show NAME` of a method holder (K3-0, Planning Tool's `show capacityService` said `not on the map` of
    `export const capacityService = {`): one line per object literal or class of that name (`method_holders`), with
    its place, its number of members and the first HOLDER_METHODS in line order, all of them with `full`: `object
    capacityService (backend/src/services/capacity.service.ts:482): 7 methods: sliceDateRangeByMonth,
    sliceDateRangeByIsoWeek, getCapacityEntriesInRange and 4 more (python -m flowguard show capacityService.METHOD
    prints one)`. The place is the map's own (`holder_line` of its members' node rows), never a search of the
    source (Z-2: `const Svc = class Svc {` has no `const Svc = {`)."""
    lines = []
    for (file, kind, place), methods in sorted(method_holders(graph, name).items()):
        methods.sort()
        names = [method for _, method in methods]
        shown = names if full or len(names) <= HOLDER_METHODS + 1 else names[:HOLDER_METHODS]
        rest = f' and {len(names) - len(shown)} more' if len(shown) < len(names) else ''
        lines.append(f'{kind} {name} ({file}:{place}): {_counted(len(names), "method")}: {", ".join(shown)}{rest} '
                     f'(python -m flowguard show {name}.METHOD prints one)')
    return lines


def field_models_line(graph, name):
    """`show FIELD` of a bare field name (5.0, Planning Tool's `show fteShare` printed only functions that share a word
    with it): one line naming the Prisma models that declare a field of that name or `@map` column, each as the
    `Model.field` its own view takes (`Prisma models with a field fteShare: AbsencePhase.fteShare, Assignment.fteShare
    (python -m flowguard show MODEL.FIELD lists the facts of one)`); '' when none does."""
    folded = name.casefold()
    found = sorted({f'{item["name"]}.{column["name"]}' for schema in graph.schemas() if schema['kind'] == 'prisma'
                    for item in schema.get('models', ()) for column in item.get('fields', ())
                    if column['name'] == name or (column.get('column') or '').casefold() == folded})
    return (f'Prisma models with a field {name}: {", ".join(found)} (python -m flowguard show MODEL.FIELD lists the '
            'facts of one)') if found else ''


NEAREST = 0.75          # difflib ratio from which a field of the model is named as the one a misspelt query meant


def nearest_field(graph, model, field):
    """The field of `model` nearest to `field`, a name `field_absent` found the model lacks: among the fields of its
    Prisma models (by name or `@@map` table; a field's `@map` column too) and the columns of its SQL tables, the
    closest by `difflib` from a ratio of NEAREST, compared casefolded (`CapacityCalendarEntry.valeu` gives `value`);
    '' when none is that close."""
    import difflib
    from ..structure.readers.sql import describe
    folded, names, tables = model.casefold(), {}, {model.casefold()}
    for schema in graph.schemas():
        for item in schema.get('models', ()) if schema['kind'] == 'prisma' else ():
            if item['name'] == model or (item.get('table') or '').casefold() == folded:
                tables.add((item.get('table') or item['name']).casefold())
                for column in item.get('fields', ()):
                    for spelled in (column['name'], column.get('column') or column['name']):
                        names.setdefault(spelled.casefold(), spelled)
    for description in describe(graph.schemas()):
        for key, table in description['tables'].items():
            if key in tables and table['columns']:
                for spelled in table['columns'].values():
                    names.setdefault(spelled.casefold(), spelled)
    close = difflib.get_close_matches(field.casefold(), sorted(names), n=1, cutoff=NEAREST)
    return names[close[0]] if close else ''


ZOD_BOUNDS = {'min': ('low', True), 'gte': ('low', True), 'gt': ('low', False), 'max': ('high', True),
              'lte': ('high', True), 'lt': ('high', False)}
ZOD_SIGNS = {'positive': ('low', '0', False), 'nonnegative': ('low', '0', True), 'negative': ('high', '0', False),
             'nonpositive': ('high', '0', True)}
ZOD_UNREAD = ('refine', 'superRefine', 'transform', 'pipe')     # checks a zod line names and does not read
ZOD_VALUES = {'parse', 'safeParse', 'parseAsync', 'safeParseAsync', 'spa', 'decode', 'decodeAsync', 'safeDecode',
              'safeDecodeAsync', 'encode', 'encodeAsync', 'safeEncode', 'safeEncodeAsync', 'isOptional', 'isNullable',
              'toJSONSchema'}       # the calls of a schema that return no schema: a parsed value, a flag
ZOD_OBJECTS = {'object', 'strictObject', 'looseObject', 'extend', 'safeExtend'}     # the calls a schema's shape is given to
ZOD_WRAPS = {'optional': 0, 'nullable': 0, 'nullish': 0, 'preprocess': 1}      # z.optional(X), z.preprocess(fn, X): X's place
CHAIN = {'call_expression', 'member_expression', 'parenthesized_expression', 'as_expression', 'satisfies_expression',
         'non_null_expression'}
# where a `const` or `let` is visible; a `for (const x of ...)` variable and a `catch (x)` parameter in their statement
SCOPES = {'program', 'statement_block', 'switch_case', 'switch_default', 'for_statement', 'for_in_statement', 'catch_clause'}
JS_NUMBER = re.compile(r'[+-]?(?:0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?)')


def _js_number(spelled):
    """The value of a JS numeric literal as `_Source.number` spells it (`-2_147_483_648`, `0x10`, `1e3`), else None
    (a bigint, a name)."""
    if spelled is None or not JS_NUMBER.fullmatch(spelled):
        return None
    plain = spelled.replace('_', '')
    return int(plain, 0) if re.match(r'[+-]?0[xXoObB]', plain) else float(plain)


class _Source:
    """One JS/TS file's syntax for `zod_bounds`: its `const` and `let` declarations by the scope holding them (a
    name such a scope or a function binds otherwise hides the outer ones), and the call chains and numbers they
    name."""

    def __init__(self, source, tree):
        from ..structure.readers.common import text, walk
        self.text = lambda node: text(node, source)
        self.constants = {}             # {(scope id, name): value node, None for a binding whose value is not read}
        for node in walk(tree.root_node):
            if node.type == 'lexical_declaration' and node.children[0].type in ('const', 'let'):
                scope = node.parent
                while scope is not None and scope.type not in SCOPES:
                    scope = scope.parent
                for declarator in node.named_children:
                    name = declarator.child_by_field_name('name')
                    if scope is None or declarator.type != 'variable_declarator' or name is None:
                        continue
                    if name.type == 'identifier':
                        self.constants[scope.id, self.text(name)] = declarator.child_by_field_name('value')
                    else:                       # `const { share } = ...`: a name that hides, its value not read
                        self.constants.update(((scope.id, bound), None) for bound in self.names(name))
            elif node.type == 'for_in_statement' and node.child_by_field_name('kind') is not None:
                self.constants.update(((node.id, bound), None) for bound in self.names(node.child_by_field_name('left')))
            elif node.type == 'catch_clause':
                self.constants.update(((node.id, bound), None) for bound in self.names(node.child_by_field_name('parameter')))

    def constant(self, node, name):
        """The value of the `const NAME` (or `let NAME = ...`) that `node` sees: the nearest enclosing scope's, else
        None, also when a nearer binding hides it (a parameter of an enclosing function, a `let` without a value,
        a `for (const NAME of ...)` variable, a `catch (NAME)` parameter, a destructured `const { NAME }`)."""
        from ..structure.readers.ecma import FUNCTIONS
        while node is not None:
            if node.type in SCOPES and (node.id, name) in self.constants:
                return self.constants[node.id, name]
            if node.type in FUNCTIONS and name in self.parameters(node):
                return None
            node = node.parent
        return None

    def parameters(self, function):
        """The names a function's parameters bind (their patterns; types and default values left out)."""
        return {name for part in ('parameters', 'parameter') for name in self.names(function.child_by_field_name(part))}

    def names(self, pattern):
        """The names a binding pattern binds (`share`, `{ share, a: b = 1 }`, `[x, ...rest]`, a parameter list),
        types and default values left out."""
        names, stack = set(), [pattern]
        while stack:
            node = stack.pop()
            if node is None or node.type == 'type_annotation':
                continue
            if node.type in ('identifier', 'shorthand_property_identifier_pattern'):
                names.add(self.text(node))
                continue
            skip = [node.child_by_field_name('value') if node.type in ('required_parameter', 'optional_parameter') else None,
                    node.child_by_field_name('right') if node.type in ('assignment_pattern', 'object_assignment_pattern') else None,
                    node.child_by_field_name('key') if node.type == 'pair_pattern' else None]
            stack.extend(child for child in node.named_children if not any(child == other for other in skip if other is not None))
        return names

    def argument(self, call, index):
        """A call's argument at `index`, comments left out; None when it has fewer."""
        from ..structure.readers.ecma import COMMENTS
        arguments = call.child_by_field_name('arguments')
        given = [child for child in arguments.named_children if child.type not in COMMENTS] if arguments is not None else []
        return given[index] if index < len(given) else None

    def number(self, node):
        """A numeric constant's value as the source spells it (`2147483647`, `-2_147_483_648`), through
        parentheses, `as const` and `satisfies`; None for anything else."""
        from ..structure.readers.ecma import operator, unwrap
        node = unwrap(node)
        if node is not None and node.type == 'number':
            return self.text(node)
        if node is not None and node.type == 'unary_expression' and operator(node) in ('-', '+') and len(node.named_children) == 1:
            inner = self.number(node.named_children[0])
            return operator(node) + inner if inner is not None else None
        return None

    def number_steps(self, node, seen=frozenset()):
        """The calls of a zod number schema's chain after its base call (`z.number(`, `z.coerce.number(`), from
        the base outward, as [(method, call)]: those of each same-file or function-local `const` the chain starts
        from first (`fte.max(1)` of `const fte = z.number().min(0)`: min, then max), those of the schema that
        `z.optional(X)`, `z.nullable(X)`, `z.nullish(X)` and `z.preprocess(fn, X)` wrap in place of the base, and
        both schemas of `X.pipe(Y)`, as both run (X's, then Y's at the pipe's place); a Y it cannot read as a number
        schema (an imported schema, `z.transform(fn)`, another schema) keeps X's calls and stands as one unread step
        at its place, `('transform', call)` for `z.transform(` and `('pipe', call)` otherwise; None when the chain is
        not a number schema (`z.string(`, `z.array(`, `.array()` of a number, `.parse(` of one, a pipe from another
        schema, a name no such const holds)."""
        steps = []
        while node is not None and node.type in CHAIN:
            if node.type == 'call_expression':
                callee = node.child_by_field_name('function')
                if callee is None or callee.type != 'member_expression':
                    return None
                steps.append((self.text(callee.child_by_field_name('property')), node))
                node = callee.child_by_field_name('object')
            elif node.type == 'member_expression':
                steps.append((self.text(node.child_by_field_name('property')), None))
                node = node.child_by_field_name('object')
            else:
                node = node.named_children[0] if node.named_children else None
        if node is None or node.type != 'identifier':
            return None
        steps.reverse()
        if self.text(node) == 'z':
            names = [name for name, _ in steps[:2]]
            if names[:1] == ['number'] and steps[0][1] is not None:
                base, inner = 1, []
            elif names == ['coerce', 'number'] and steps[0][1] is None and steps[1][1] is not None:
                base, inner = 2, []
            elif names[:1] and names[0] in ZOD_WRAPS and steps[0][1] is not None:
                base, inner = 1, self.number_steps(self.argument(steps[0][1], ZOD_WRAPS[names[0]]), seen)
            else:
                return None
        else:
            value = self.constant(node, self.text(node))
            if value is None or value.id in seen:
                return None
            base, inner = 0, self.number_steps(value, seen | {value.id})
        if inner is None:
            return None
        found = list(inner)
        for name, call in steps[base:]:
            if call is None or name == 'array' or name in ZOD_VALUES:
                return None             # a property read, `.array()`, a parsed value: no number schema
            if name == 'pipe':
                target = self.argument(call, 0)
                if (piped := self.number_steps(target, seen)) is not None:
                    found.extend(piped)
                else:
                    found.append(('transform' if self.zod_call(target) == 'transform' else 'pipe', call))
            else:
                found.append((name, call))
        return found

    def zod_call(self, node):
        """The method of a direct `z.METHOD(...)` call (`transform` of `z.transform(fn)`), else None."""
        from ..structure.readers.ecma import unwrap
        node = unwrap(node)
        callee = node.child_by_field_name('function') if node is not None and node.type == 'call_expression' else None
        if callee is None or callee.type != 'member_expression' or self.text(callee.child_by_field_name('object')) != 'z':
            return None
        return self.text(callee.child_by_field_name('property'))

    def bound(self, call):
        """(spelled, value) of a bound call's first argument: as the source spells it, a name with its value when a
        `const` it sees holds a number (`MAX_FTE_SHARE=2.0`), and its value as a number when it is one (None for a
        name without a value, `Number.MAX_SAFE_INTEGER`); None without an argument."""
        argument = self.argument(call, 0)
        if argument is None:
            return None
        if argument.type == 'identifier':
            value = self.constant(argument, self.text(argument))
            spelled = self.number(value) if value is not None else None
            return (f'{self.text(argument)}={spelled}', _js_number(spelled)) if spelled is not None else (self.text(argument), None)
        return ' '.join(self.text(argument).split()), _js_number(self.number(argument))

    def refines(self, pair, key):
        """The refines of the schema object a key's `pair` is given in that concern that key, in chain order: each
        `refine(` or `superRefine(` on the chain of its `z.object({...})` (`.extend({...})`, ...) whose function
        destructures the key (`({ value, unitType }) => ...`) or whose arguments name it as the path of an issue
        (`{ path: ['value'] }`); another refine of the object adds nothing."""
        from ..structure.readers.ecma import COMMENTS, FUNCTIONS, unwrap
        from ..structure.readers.common import walk
        shape = pair.parent
        call = shape.parent.parent if shape is not None and shape.parent is not None and shape.parent.type == 'arguments' else None
        if call is None or call.type != 'call_expression' or self.argument(call, 0) != shape:
            return []
        callee = call.child_by_field_name('function')
        if callee is None or callee.type != 'member_expression' or self.text(callee.child_by_field_name('property')) not in ZOD_OBJECTS:
            return []
        found, node = [], call
        while node.parent is not None and node.parent.type in CHAIN and (
                node.parent.type != 'call_expression' or node.parent.child_by_field_name('function') == node):
            parent = node.parent
            method = self.text(node.child_by_field_name('property')) if node.type == 'member_expression' else None
            if parent.type == 'call_expression' and method in ('refine', 'superRefine'):
                check = unwrap(self.argument(parent, 0))
                first = None
                if check is not None and check.type in FUNCTIONS:
                    given = check.child_by_field_name('parameters')
                    first = next((child for child in given.named_children if child.type not in COMMENTS), None) \
                        if given is not None else None
                    first = first.child_by_field_name('pattern') if first is not None and first.type in (
                        'required_parameter', 'optional_parameter') else first
                destructured = first is not None and first.type == 'object_pattern' and any(
                    self.text(child) == key if child.type == 'shorthand_property_identifier_pattern' else
                    self.text(child.child_by_field_name('left')) == key if child.type == 'object_assignment_pattern' else
                    child.type == 'pair_pattern' and self.key_name(child.child_by_field_name('key')) == key
                    for child in first.named_children)
                pathed = any(item.type == 'pair' and self.key_name(item.child_by_field_name('key')) == 'path'
                             and (path := item.child_by_field_name('value')) is not None and path.type == 'array'
                             and (head := next((part for part in path.named_children if part.type not in COMMENTS), None))
                             is not None and head.type == 'string' and self.key_name(head) == key
                             for item in walk(parent.child_by_field_name('arguments')))
                if destructured or pathed:
                    found.append(method)
            node = parent
        return found

    def key_name(self, key):
        """An object key's or a string's name as the source spells it: `value`, `'value'`; None for a computed key."""
        if key is None:
            return None
        if key.type in ('property_identifier', 'identifier', 'shorthand_property_identifier_pattern'):
            return self.text(key)
        return self.text(key)[1:-1] if key.type == 'string' else None


def _narrowed(kept, side, spelled, value, inclusive):
    """One side's bounds of a zod line after one more check of the chain, as zod keeps every check: [(spelled,
    value, inclusive)] in chain order, where of two bounds the line can compare (both numbers, a const with its
    value too, or the same spelling) the stricter stays in the earlier one's place, an exclusive bound being stricter
    than an inclusive one of the same value, and a bound it cannot compare with the others (a name without a value)
    is kept beside them."""
    for index, (other, number, closed) in enumerate(kept):
        if other == spelled or value is not None and number is not None:
            if other == spelled or value == number:
                stricter = closed and not inclusive
            else:
                stricter = value < number if side == 'high' else value > number
            if stricter:
                kept[index] = (spelled, value, inclusive)
            return kept
    kept.append((spelled, value, inclusive))
    return kept


def zod_bounds(graph, field=None, *, schema=None, paths=None):
    """{(file, schema object, key, bounds text): [line]} of the zod number schemas that an object key `field` is given
    in the TS/JS files outside tests, matched by the key's name alone; with `schema`, those of every key (or of
    `field`) whose schema object is the one of that name, in `paths` when given (`show NAME` of a module-level zod
    object, `declaration_lines`). A key counts when its own schema chain is a
    number schema: its base call is `z.number(` or `z.coerce.number(`, directly (`field: z.number()...`), inside
    `z.optional(`, `z.nullable(`, `z.nullish(` or `z.preprocess(fn, ...)`, piped (`X.pipe(Y)`, both read when Y is a
    number schema, else X's with Y named as below)
    or through a `const NAME = ...` of the same file that the key names (`field: NAME...`; a function's own `const`
    or `let` for a key inside it; a nearer parameter, loop variable or catch parameter of that name hides it), so an
    array, object or string key whose nested schemas hold numbers gets no line. The bounds are every check of the
    constant's chain and the key's own, as zod keeps them all: of two bounds of one side that the line can compare
    (numbers, a const with its value) the stricter, and one it cannot compare beside the other (`fteShare <= 2 and
    <= MAX`), as the source spells them: `min`, `gte`, `gt`, `max`, `lte`, `lt`, `positive()`, `nonnegative()`,
    `negative()` and `nonpositive()`; a bound that is a name stays that name, with its value as spelled when a
    `const` it sees holds a number (`MAX_FTE_SHARE=2`, `MIN_SAP_REFERENCE=-2_147_483_648`). A `refine`,
    `superRefine` or `transform` on the chain, and a pipe into a schema it cannot read (`z.transform(fn)` named as a
    transform), is named, not read (`, and a refine that is not read may reject more`), and so is a refine of the
    enclosing schema object that names the key (`_Source.refines`). The schema object is the nearest enclosing
    `z.object(`/`.extend(` (also `strictObject`, `looseObject`, `safeExtend`) whose result the source names (`const NAME
    = z.object(`, `NAME: z.object(`), else the declaration holding the key (`const NAME = wrap(z.object(`), else `an
    unnamed object`. A text reading for `show`, which names each place."""
    from ..structure.readers.common import parse, text, walk
    from ..structure.readers.registry import ECMA, language_for
    if field is None and schema is None:
        raise ValueError('zod_bounds needs a key name or a schema object name')
    found = {}
    pattern = re.compile(rb'\bz\s*\.')
    for (path,) in graph.con.execute('SELECT path FROM file ORDER BY path'):
        language = language_for(path)
        if language not in ECMA or is_test_file(path) or paths is not None and path not in paths:
            continue
        data = (graph.root / path).read_bytes()
        if any(needle.encode() not in data for needle in (field, schema) if needle) or not pattern.search(data):
            continue
        source, tree = parse(data, language)
        reader = _Source(source, tree)

        def head(call):
            """The node a call chain's value goes to: the end of `z.object({...}).strict().refine(...)`'s chain."""
            node = call
            while node.parent is not None and node.parent.type in CHAIN and (
                    node.parent.type != 'call_expression' or node.parent.child_by_field_name('function') == node):
                node = node.parent
            return node

        def named(node):
            """The name the source gives the value `node`: its declarator's or its key's, else None."""
            holder = node.parent
            if holder is not None and holder.type == 'variable_declarator' and holder.child_by_field_name('value') == node:
                return text(holder.child_by_field_name('name'), source)
            if holder is not None and holder.type == 'pair' and holder.child_by_field_name('value') == node:
                return reader.key_name(holder.child_by_field_name('key'))
            return None

        def schema_of(pair):
            holder = pair.parent
            while holder is not None:
                if holder.type == 'call_expression':
                    callee = holder.child_by_field_name('function')
                    method = callee.child_by_field_name('property') if callee is not None and callee.type == 'member_expression' else None
                    if method is not None and text(method, source) in ZOD_OBJECTS and (name := named(head(holder))):
                        return name
                holder = holder.parent
            holder = pair.parent
            while holder is not None and holder.type != 'variable_declarator':
                holder = holder.parent
            return text(holder.child_by_field_name('name'), source) if holder is not None else 'an unnamed object'

        for pair in walk(tree.root_node):
            key = reader.key_name(pair.child_by_field_name('key')) if pair.type == 'pair' else None
            if key is None or field is not None and key != field:
                continue
            steps = reader.number_steps(pair.child_by_field_name('value'))
            if steps is None or schema is not None and schema_of(pair) != schema:
                continue
            sides, unread = {'low': [], 'high': []}, []
            for method, call in steps:
                if method in ZOD_BOUNDS and (bound := reader.bound(call)) is not None:
                    side, inclusive = ZOD_BOUNDS[method]
                    _narrowed(sides[side], side, *bound, inclusive)
                elif method in ZOD_SIGNS:
                    side, bound, inclusive = ZOD_SIGNS[method]
                    _narrowed(sides[side], side, bound, 0, inclusive)
                elif method in ZOD_UNREAD and method not in unread:
                    unread.append(method)
            unread.extend(method for method in dict.fromkeys(reader.refines(pair, key)) if method not in unread)
            low, high = sides['low'], sides['high']
            shown = (f'{low[0][0]} {"<=" if low[0][2] else "<"} ' if low else '') + key + (
                f' {"<=" if high[0][2] else "<"} {high[0][0]}' if high else '') if low or high else f'{key} (no bounds)'
            shown += ''.join(f' and {">=" if inclusive else ">"} {spelled}' for spelled, _, inclusive in low[1:])
            shown += ''.join(f' and {"<=" if inclusive else "<"} {spelled}' for spelled, _, inclusive in high[1:])
            if unread:
                kinds = [f'a {method}' for method in unread]
                shown += (f', and {" and ".join([", ".join(kinds[:-1]), kinds[-1]] if len(kinds) > 1 else kinds)} that '
                          f'{"is" if len(kinds) == 1 else "are"} not read may reject more')
            found.setdefault((path, schema_of(pair), key, shown), []).append(pair.start_point.row + 1)
    return found


def python_read_line(row, name, when=''):
    """The `reads` line of one Python read of the field `name` (a `MapHandle.field_reads` row): `reads Pane._hovered
    app/pane.py:11 Pane.highlighted (attribute)`, a whole-object read by its call (`(asdict)`), `when` after it."""
    whole = ' (whole record)' if row['field'] == '*' else ''
    return f'reads {name} {row["file"]}:{row["line"]} {row["function"]} ({row["method"]}){whole}{when}'


def _prisma_field_context(graph, target, *, full):
    """Defaults left alone by a visible create and declared database cascades into a field."""
    model, _, name = target.rpartition('.')
    models = graph._models()
    column, schema = models.field(model, name)
    if column is None:
        return []
    lines = []
    default = re.search(r'@default\((?:[^()]|\([^()]*\))*\)', column.get('attributes', ''))
    if default:
        calls = {}
        for row in graph.writes(model):
            if row['how'] == 'prisma' and row.get('model') == model and creates(row):
                key = row['file'], row['call_line'], row['function'], row['kind']
                calls.setdefault(key, []).append(row)
        places = [f'{file}:{line} {function} ({"upsert create" if kind == "upsert:create" else kind})'
                  for (file, line, function, kind), rows in calls.items()
                  if all(row['field'] != name and not row['unclear'] for row in rows)]
        if places:
            visible = places if full else places[:3]
            more = f'; {len(places) - len(visible)} more (--full lists them)' if len(visible) < len(places) else ''
            lines.append(f'creates of {model} that leave {name} to its default ({default[0]}): ' + ', '.join(visible) + more)
    for relation in schema['fields']:
        spec = relation.get('relation') or {}
        if name not in spec.get('fields', ()) or not re.search(r'\bonUpdate\s*:\s*Cascade\b', relation.get('attributes', '')):
            continue
        for key, reference in zip(spec['fields'], spec.get('references', ())):
            if key != name:
                continue
            parent = relation['type'] + '.' + reference
            writers = list(dict.fromkeys(f'{row["function"]} ({row["file"]}:{row["line"]})'
                                        for row in graph.writes(parent)
                                        if not row['unclear'] and row['how'] == 'prisma'))
            shown = writers if full else writers[:3]
            more = f', {len(writers) - len(shown)} more (--full lists them)' if len(shown) < len(writers) else ''
            lines.append(f'updated by the database (onUpdate: Cascade from {parent}, {schema["file"]}:{relation["line"]})'
                         + (f' when written by: {", ".join(shown)}{more}' if shown else ''))
    return lines


def whole_record_line(graph, name, former):
    """Current whole-record readers of a class that previously declared this field."""
    model, _, field = name.rpartition('.')
    previous = {(row['owner'], row['model']) for row in former if row['field'] == '*'}
    current = {(row['owner'], row['model']) for row in graph.field_reads(name) if row['field'] == '*'}
    readers = list(dict.fromkeys(f'{row["function"]} ({row["method"]})' for row in graph.field_reads()
                                 if row['field'] == '*' and (row['owner'], row['model']) in previous - current))
    return f'whole-record copies of {model} (it no longer declares {field}): ' + ', '.join(readers) if readers else ''


def field_lines(graph, name, written, marks=None, *, full=False):
    """`show Model.field` (4.6): the functions that read its model (`MapHandle.queries`; model-level, as the facts
    keep only a read's filter keys; for `table.column` each Prisma model `mapped_fields` resolves it to) or, in SQL,
    its table (`MapHandle.sql_reads`), the Python reads of a class's field (`MapHandle.field_reads`, one line per
    place: `reads Pane._hovered app/pane.py:11 Pane.highlighted (attribute)`), the callers one level up of each
    function that writes it (an edge guessed by a name alone left out) and the test files whose imports reach a file that writes it (file-level facts), each
    with what `marks(files)`, {file: words}, says of it (`cli._test_marks`: a test the project's test scope leaves
    out, or one in a folder its scripts run as a suite that reaches real databases and services)."""
    model = name.partition('.')[0]
    targets = sorted({f'{owner}.{field}' for owner, field in mapped_fields(graph, name).values()}) or [name]
    tables = {row.get('table') or model for row in written} or {model}
    lines = []
    for target in targets:
        lines.extend(_prisma_field_context(graph, target, full=full))
        for row in graph.query_fields(target):
            unresolved = (' (fields not resolved' + (': ' + row['reason'] if row['reason'] else '') + ')'
                          if row['reason'] is not None else '')
            lines.append(f'reads {row["target"]}{unresolved} {row["file"]}:{row["line"]} '
                         f'{row["function"]} ({row["method"]}{row["via_path"]})')
    lines.extend(f'reads {model} {row["file"]}:{row["line"]} {row["function"]} ({row["method"]})'
                 for table in sorted(tables) for row in graph.sql_reads(table))
    lines.extend(dict.fromkeys(python_read_line(row, name) for row in graph.field_reads(name)))
    for function in dict.fromkeys(row_function(row) for row in written if not row.get('unclear')):
        for caller in graph.callers(function, 1, guessed=False):
            node = graph.node(caller) or {}
            lines.append(f'caller of {function.partition(":")[2] or function}: {caller.partition(":")[2] or caller}'
                         + (f' ({node["file"]}:{node["line"]})' if node.get('file') else ''))
    tests = graph._tests_for(sorted({row['file'] for row in written}), set())
    visible = {file: distance for file, distance in tests.items() if full or distance <= 1}
    said = marks(visible) if marks is not None and visible else {}
    for file, distance in visible.items():
        how = 'directly' if distance <= 1 else 'through ' + _counted(distance - 1, 'import')
        lines.append(f"test {file} imports a writer's module ({how})" + (f' ({said[file]})' if file in said else ''))
    if len(visible) < len(tests):
        hidden = len(tests) - len(visible)
        lines.append(f'{hidden} more {"tests import" if hidden != 1 else "test imports"} it through other modules '
                     '(--full lists them)')
    return lines
