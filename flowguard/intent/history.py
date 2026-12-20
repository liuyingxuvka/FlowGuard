"""Preserve literal regressions and compare previous functions in verified current inputs."""
from __future__ import annotations

import ast
import inspect
import json
import os
from pathlib import Path
import re
from dataclasses import dataclass

from flowguard.map.common import (MapError, content_digest, git_blob, git_blob_batches, git_common_directory, git_head,
                                  git_path_object, git_read_scope, git_run, normalize_newlines, sha256_bytes)
from .cache import scan


def _texts(cfg, revision, folder):
    """{path: source bytes} of the Python files under `folder` at `revision`, both relative to the project's root: ls-tree
    names them from there, and `./` makes `git show` read them from there too, also below the repository's top
    folder (a bare `revision:path` is read from that top folder)."""
    paths = git_run(cfg.root, 'ls-tree', '-r', '--name-only', '-z', revision, '--', folder).stdout.split(b'\0')
    return {path.decode(): normalize_newlines(git_run(cfg.root, 'show', revision + ':./' + path.decode()).stdout)
            for path in paths if path.endswith(b'.py') and not Path(path.decode()).name.startswith('_')}


def _registered(tree, declarations, module, rows):
    """Read direct declarations in source order. Later bindings cannot change an already registered example."""
    from ..structure.query import bindings
    from .cache import row_arguments, row_binding
    from .loader import sdk_statement_aliases

    held, rules, methods, imports = {}, {}, {}, {}

    def method(expr):
        if isinstance(expr, ast.Attribute) and expr.attr == 'rows' and isinstance(expr.value, ast.Name):
            return rules.get(expr.value.id)
        if isinstance(expr, ast.Name):
            return methods.get(expr.id)
        return None

    for stmt, aliases in sdk_statement_aliases(tree):
        definition = isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        value = stmt.value if isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign)) else None
        if isinstance(stmt, ast.AnnAssign) and value is None:
            continue
        # Rule.rows returns the same Rule. Read the innermost registration first.
        target, chain = value, []
        while isinstance(target, ast.Call) and isinstance(target.func, ast.Attribute) and target.func.attr == 'rows':
            chain.append(target)
            target = target.func.value
        if isinstance(target, ast.Call) and method(target.func):
            chain.append(target)
            owner = method(target.func)
        else:
            owner = rules.get(target.id) if isinstance(target, ast.Name) else None
        if owner:
            for call in reversed(chain):
                destination = rows.setdefault(owner, [])
                for arg in call.args:
                    destination.extend(row_arguments(arg, aliases, held, imports))
        for part in ast.walk(stmt):
            if isinstance(part, ast.Call) and part not in chain and (indirect := method(part.func)):
                rows.setdefault(indirect, []).append((None, {}, {}))
            # If a group was changed indirectly, its original contents no longer prove a removal.
            mutation = None
            if isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute) and part.func.attr in {
                    'append', 'extend', 'insert', 'pop', 'remove', 'clear', '__setitem__', '__delitem__'}:
                mutation = part.func.value
            elif isinstance(part, ast.Subscript) and isinstance(part.ctx, (ast.Store, ast.Del)):
                mutation = part.value
            elif isinstance(part, ast.AugAssign):
                mutation = part.target
            if isinstance(mutation, ast.Name) and isinstance(group := held.get(mutation.id), list):
                group[:] = [(None, {}, {})]

        # Take the right hand side before discarding names rebound by this statement.
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []
        saved = row_binding(value, aliases, held, imports) if targets else None
        original = value.id if isinstance(value, ast.Name) else ''
        registered, binding = method(value), imports.get(original)
        shadowed = {stmt.name} if definition else bindings(stmt)
        imports = dict(imports)
        for name in shadowed:
            for table in (held, rules, methods, imports):
                table.pop(name, None)
        for target in targets:
            if isinstance(target, ast.Name):
                held[target.id] = saved
                if owner:
                    rules[target.id] = owner
                if registered:
                    methods[target.id] = registered
                if binding:
                    imports[target.id] = binding
        if isinstance(stmt, ast.ImportFrom):
            package = module.split('.')[:-stmt.level] if stmt.level else []
            source = '.'.join([*package, stmt.module or '']).strip('.')
            for entry in stmt.names:
                imports[entry.asname or entry.name] = source + '.' + entry.name
        if stmt in declarations:
            rules[stmt.name] = declarations[stmt]
        if isinstance(stmt, ast.ClassDef):
            imported = module + '.' + stmt.name
            imports[stmt.name] = imported
            if any(isinstance(base, ast.Name) and imports.get(base.id) in {'enum.Enum', 'enum.IntEnum', 'enum.StrEnum'}
                   for base in stmt.bases):
                for item in stmt.body:
                    if not isinstance(item, ast.Assign):
                        continue
                    member = item.value
                    if isinstance(member, ast.Constant):
                        literal = member.value
                    elif isinstance(member, ast.Name) and (key := imported + '.' + member.id) in imports:
                        literal = imports[key]
                    else:
                        continue
                    for target in item.targets:
                        if isinstance(target, ast.Name) and not target.id.startswith('_'):
                            imports[imported + '.' + target.id] = literal


def _row_value(node, imports, aliases):
    """A typed identity for a closed literal. Neither current nor historical project code runs here."""
    from datetime import date, datetime, timedelta
    from decimal import Decimal
    from .api import Refused
    from .loader import api_call_name, is_literal
    from .runtime import _literal

    if not is_literal(node):
        raise ValueError(f'not a literal: {ast.unparse(node)}')
    if isinstance(node, (ast.Tuple, ast.List)):
        return type(node), tuple(_row_value(child, imports, aliases) for child in node.elts)
    if isinstance(node, ast.Attribute):
        # Members are qualified by the defining import, not by a local alias or just the member name.
        owner = imports.get(node.value.id)
        if owner is None:
            raise ValueError(f'unknown member: {ast.unparse(node)}')
        key = owner + '.' + node.attr
        return ('enum', owner, imports[key]) if key in imports else ('member', owner, node.attr)
    if isinstance(node, ast.Call) and api_call_name(node, aliases) == 'Refused':
        kwargs = {key.arg: key.value for key in node.keywords}
        args = list(node.args)
        exc = args.pop(0) if args else kwargs.pop('type', None)
        if exc is None:
            raise ValueError('missing exception type in Refused')
        name = (imports.get(exc.id, exc.id).rsplit('.', 1)[-1] if isinstance(exc, ast.Name) else _literal(exc, {}))
        if not isinstance(name, str):
            raise ValueError('unresolved exception type in Refused')
        return Refused, Refused(name, *(_literal(arg, {}) for arg in args),
                                **{key: _literal(value, {}) for key, value in kwargs.items()})
    constructors = {'decimal.Decimal': Decimal, 'datetime.date': date, 'datetime.datetime': datetime,
                    'datetime.timedelta': timedelta}
    available = {name: constructors[path] for name, path in imports.items() if path in constructors}
    sdk = {'D': Decimal, 'date': date, 'datetime': datetime, 'timedelta': timedelta}
    available.update((name, sdk[kind]) for name, kind in aliases.items() if kind in sdk)
    value = _literal(node, available)
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError('non-finite decimal')
    return type(value), value


def _case(node, imports, aliases):
    """Separate the identity of a row from the result and justification someone can edit."""
    values = {key.arg: key.value for key in node.keywords}
    if node.args or None in values or not {'expect', 'why'} <= values.keys():
        raise ValueError('incomplete literal row')
    expected = values.pop('expect')
    reason = values.pop('why')
    retired = values.pop('retired', None)
    fields = tuple((name, _row_value(value, imports, aliases)) for name, value in sorted(values.items()))
    answer = _row_value(expected, imports, aliases), _row_value(reason, imports, aliases)
    inputs = ' '.join(f'{key}={ast.unparse(values[key])}' for key in sorted(values))
    record = dict(inputs=inputs, retired=retired is not None and isinstance(retired, ast.Constant) and retired.value)
    return fields, answer, record, f'expect {ast.unparse(expected)} (why: {ast.unparse(reason)})'


def _cases(calls):
    """Keep one bucket per input. An unresolved registration cannot establish a removal."""
    buckets, unknown = {}, []
    for node, imports, aliases in calls:
        try:
            if node is None:
                raise ValueError('conditional or indirect row registration')
            key, answer, record, text = _case(node, imports, aliases)
            buckets.setdefault(key, []).append((answer, text, record))
        except (ValueError, TypeError, ArithmeticError) as error:
            unknown.append(str(error) or type(error).__name__)
    return buckets, unknown


def _changes(rid, old, new):
    """Cancel exact matches first so reordering repeated inputs never changes the judgement."""
    from .signals import Line, not_compared
    before, old_unknown = _cases(old)
    now, new_unknown = _cases(new)
    if old_unknown or new_unknown:
        yield not_compared(f'rule {rid} rows', old_unknown + new_unknown, needs_review=True)
    ordinal = 0
    for key in dict.fromkeys([*before, *now]):
        remaining = list(now.get(key, ()))
        missing = []
        for case in before.get(key, ()):
            match = next((i for i, other in enumerate(remaining) if other[0] == case[0]), None)
            if match is not None:
                remaining.pop(match)
            elif not case[2]['retired']:
                missing.append(case)
        for _, text, record in missing:
            if not remaining and new_unknown:
                continue
            after = remaining.pop(0)[1] if remaining else 'removed'
            ordinal += 1
            yield Line('loosened', f'loosened:row:{rid}', str(ordinal),
                       f'rule {rid} row {record["inputs"]}: {text} -> {after}',
                       "name it in your report; ask before changing the owner's decision unless newer owner words replace it")
        for _, text, record in remaining:
            if not old_unknown and not record['retired']:
                ordinal += 1
                yield Line('recorded', f'recorded:row:{rid}', str(ordinal),
                           f'rule {rid} row {record["inputs"]} added: {text}')


def check(cfg, base=None):
    """Return whole-rule errors and separate nonblocking edits to registered examples."""
    from .config import intent_files
    from .owners import baseline
    revision = baseline(cfg, base)
    if revision is None:
        return [], []
    previous = _texts(cfg, revision, cfg.rel(cfg.intent))
    current = {cfg.rel(path): normalize_newlines(path.read_bytes()) for path in intent_files(cfg)}
    if previous == current:
        return [], []
    then, now = {}, {}
    old = scan(cfg, previous, registrations=lambda *args: _registered(*args, then))
    new = scan(cfg, current, registrations=lambda *args: _registered(*args, now))
    red, notices = [], []
    for rid, rule in old['rules'].items():
        if rid not in new['rules']:
            red.append(f'rule removed without preserving its ID: {rid} ({rule["file"]})'
                       ' -> restore the rule ID and its bindings, then review its source (only rows can be retired)')
        else:
            notices.extend(_changes(rid, then.get(rid, ()), now.get(rid, ())))
    for rid in sorted(new['rules'].keys() - old['rules'].keys()):
        notices.extend(_changes(rid, (), now.get(rid, ())))
    return red, notices


def row_changes(cfg, revision, touched=None):
    """Native and static runs need only row notices. The check wrapper already owns its comparison."""
    if not revision or not cfg.intent.is_dir():
        return []
    if touched is not None and not any((cfg.root / rel).is_relative_to(cfg.intent) for rel in touched):
        return []
    return check(cfg, revision)[1]


_BLAME_ROW = re.compile(rb'([0-9a-f]{40}(?:[0-9a-f]{24})?) [0-9]+ ([0-9]+)(?: [0-9]+)?')
_PIN_RECORD = 'known_pin_record:v1:'
_PIN_SITES = 'known_pin_sites:v1:'


@dataclass(frozen=True)
class KnownPin:
    state: str
    text: str
    detail: tuple[str, ...] = ()


def _known_pin_context(root, *, verify=False):
    """The exact HEAD and real shallow roots. Replacement graphs do not attest a committed recording."""
    from flowguard.map.records import _shallow_boundaries

    common = git_common_directory(root)
    if common is None or (head := git_head(root)) is None:
        return None, 'not pinned: no committed Git history'
    if verify:
        head = git_run(root, 'rev-parse', '--verify', 'HEAD').stdout.decode('ascii').strip()
    refs = os.environ.get('GIT_REPLACE_REF_BASE', 'refs/replace/')
    if git_run(root, 'for-each-ref', '--format=%(refname)', refs).stdout or (common / 'info/grafts').exists() \
            or os.environ.get('GIT_GRAFT_FILE'):
        return None, 'not pinned: Git replacement or graft history cannot attest this question'
    return (head, sorted(_shallow_boundaries(root, fresh=True))), ''


def _known_content(raw):
    from .sources import _load

    if raw is None:
        return {}
    data, _ = _load(raw)
    if data is None or not isinstance(entries := data.get('known', {}), dict):
        return None
    return entries


def _question(fields):
    """An asked date or a permutation of the same sites does not record a new question."""
    from .sources import KNOWN_KEYS

    return (tuple(sorted(set(fields['sites']))), *(fields[key] for key in KNOWN_KEYS if key not in ('asked', 'sites')))


def _question_at(cfg, revision, records, identifier):
    from .sources import _known_entry

    if records is None:
        return None
    if not isinstance(value := records.get(identifier), dict):
        return ()
    fields, problems = _known_entry(cfg, value, revision)
    return () if problems else _question(fields)


def _known_blame(root, head, path):
    """(origin, boundary) for each physical line, from complete porcelain rows."""
    held, line, boundary = {}, None, False
    data = git_run(root, 'blame', '--line-porcelain', '--ignore-revs-file', '', head, '--', path).stdout
    for raw in data.split(b'\n'):
        if match := _BLAME_ROW.fullmatch(raw):
            line = int(match[2])
            commit, boundary = match[1].decode('ascii'), False
        elif line is not None and raw == b'boundary':
            boundary = True
        elif line is not None and raw.startswith(b'\t'):
            held[line] = commit, boundary
            line = None
    return held


def _known_ancestors(cfg, head, path):
    """Path history with unchanged commits elided and all merge parents retained by Git's parent rewriting."""
    output = git_run(cfg.root, 'log', '--full-history', '--parents', '--topo-order', '--no-follow', '--no-renames',
                     '--no-show-signature', '--no-notes', '--no-color', '--format=%H %P', head, '--', path).stdout
    ancestry = {row[0]: tuple(row[1:]) for raw in output.decode('ascii').splitlines() if (row := raw.split())}
    blobs = git_blob_batches(cfg.root, {revision: [path] for revision in ancestry}, verify_allowed=(0,))
    by_data, records = {}, {}
    for revision in ancestry:
        selected = blobs.get(revision, {})
        raw = selected[path] if path in selected else git_blob(cfg.root, revision, path)
        if raw not in by_data:
            by_data[raw] = _known_content(raw)
        records[revision] = by_data[raw]
    return ancestry, records


def _known_origin(cfg, head, boundaries, blame, identifier, material, ancestry, records):
    """Find one complete recording, following every same-record parent without ordering branches by dates."""
    parents = {parent for held in ancestry.values() for parent in held}
    starts = [head] if head in ancestry else list(ancestry.keys() - parents)
    states = {revision: _question_at(cfg, revision, record, identifier) for revision, record in records.items()}
    unknown = 'not pinned: Git history does not prove one complete recording of this question'
    if not starts or any(states.get(origin) != material for origin in starts):
        return '', unknown
    seen, origins, cutoffs = set(), set(), set()
    while starts:
        revision = starts.pop()
        if revision in seen:
            continue
        seen.add(revision)
        if revision in boundaries:
            cutoffs.add(revision)
            continue
        previous = ancestry[revision]
        if any(states.get(parent) is None for parent in previous):
            return '', unknown
        same = [parent for parent in previous if states[parent] == material]
        if same:
            starts.extend(same)
        else:
            origins.add(revision)
    if cutoffs:
        named = cutoffs & {commit for commit, boundary in blame if boundary}
        return '', f'not pinned (history ends at {min(named or cutoffs)[:7]})'
    if len(origins) == 1:
        return next(iter(origins)), ''
    return '', unknown


def _known_pin_key(prefix, value):
    return prefix + sha256_bytes(json.dumps(value, separators=(',', ':')).encode('utf-8'))


def _known_pin_cached(con, key):
    row = con.execute('SELECT v FROM meta WHERE k=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


class _HistoricalPins:
    """Shared historical reader and disposable commit/path results for one pulled report."""

    def __init__(self, graph, pending):
        self.graph, self.pending = graph, pending
        self.paths, self.models = {}, {}
        reader = graph.con.execute("SELECT v FROM meta WHERE k='reader_digest'").fetchone()
        self.reader = reader[0] if reader else ''

    def _paths(self, revision):
        from ..structure.readers.registry import language_for
        from ..structure.store import ignored, mapped, project_config

        if revision not in self.paths:
            graph = self.graph
            raw = graph._baseline_bytes(revision, 'pyproject.toml')
            settings = project_config(graph.root, data=raw or b'', keys=('exclude',))
            sources = [path for path in graph._baseline_files(revision) if language_for(path)]
            self.paths[revision] = set(mapped(graph.root, sources, ignored(graph.root, settings)))
        return self.paths[revision]

    def _models(self, revision):
        from ..structure.readers.prisma import Models
        from ..structure.readers.registry import language_for, module_name

        if revision not in self.models:
            rows = []
            for path in sorted(self._paths(revision)):
                if language_for(path) == 'prisma':
                    schema = self.graph._baseline_part(revision, path, module_name(path), 'schema')
                    if schema and not schema['errors']:
                        rows.append((path, schema))
            self.models[revision] = Models(rows)
        return self.models[revision]

    def at(self, revision, site):
        from .sources import historical_site_pin
        from ..structure.readers.registry import language_for, module_name

        path, colon, symbol = site.rpartition(':')
        path = path if colon else site
        key = _known_pin_key(_PIN_SITES, (revision, path, self.reader))
        held = self.pending.get(key)
        if held is None:
            held = _known_pin_cached(self.graph.con, key) or {}
        if symbol in held:
            return held[symbol]
        if path not in self._paths(revision):
            return None
        language = language_for(path)
        module = path.removesuffix('.py').replace('/', '.') if language == 'python' else module_name(path)
        pinned = historical_site_pin(self.graph, revision, site, module, lambda: self._models(revision))
        if pinned is not None:
            self.pending[key] = dict(held, **{symbol: pinned})
        return pinned


def _compare_question(history, revision, sites, current_pin):
    changed, absent, same = [], [], []
    for site in dict.fromkeys(sites):
        before = history.at(revision, site)
        now = current_pin(site)
        if before is None or now is None:
            absent.append(f'not pinned: {site} has no comparable {"recorded" if before is None else "current"} source')
        elif before != now:
            changed.append(f'{site} changed since this question was recorded at {revision[:7]}')
        else:
            same.append(f'{site} matches the recorded source at {revision[:7]}')
    detail = (*changed, *absent, *same)
    if changed:
        return KnownPin('stale', 'recorded question may be stale: ' + changed[0], detail[1:])
    if absent:
        return KnownPin('unavailable', detail[0], detail[1:])
    return KnownPin('fresh', f'code still matches this question at {revision[:7]}', detail)


def _compare_known(cfg, graph, entries, context, pending, raw):
    from .sources import KNOWN, KNOWN_KEYS, _bytes_at, known_spans, live_site_pins

    head, boundaries = context
    if raw is None:
        raw = _bytes_at(cfg, None, KNOWN)
    current = _known_content(raw)
    blob = git_path_object(cfg.root, head, KNOWN)
    held = git_run(cfg.root, 'cat-file', 'blob', blob).stdout if blob else None
    recorded = _known_content(held)
    spans = known_spans(held, recorded) if held and recorded is not None else {}
    compared, counts = {}, []
    for entry in entries:
        identifier = entry.id
        material = _question({key: getattr(entry, key) for key in KNOWN_KEYS})
        if _question_at(cfg, None, current, identifier) != material or _question_at(cfg, head, recorded, identifier) != material:
            compared[identifier] = KnownPin('unavailable', 'not pinned: this question has no matching committed record')
        elif identifier not in spans:
            compared[identifier] = KnownPin('unavailable', 'not pinned: the recorded question has no proved TOML span')
        else:
            counts.append((entry, material, spans[identifier]))
    origins = history_rows = None
    history = _HistoricalPins(graph, pending)
    current_pin = live_site_pins(graph)
    for entry, material, span in counts:
        key = _known_pin_key(_PIN_RECORD, (blob, span))
        saved = _known_pin_cached(graph.con, key)
        if isinstance(saved, dict) and saved.get('context') == [head, boundaries]:
            revision = saved['revision']
        else:
            if origins is None:
                origins = _known_blame(cfg.root, head, KNOWN)
            first, last = span
            evidence = [origins.get(line) for line in range(first, last + 1)]
            if not all(evidence):
                compared[entry.id] = KnownPin('unavailable', 'not pinned: Git blame did not cover the complete record')
                continue
            if history_rows is None:
                history_rows = _known_ancestors(cfg, head, KNOWN)
            revision, problem = _known_origin(cfg, head, set(boundaries), evidence, entry.id, material, *history_rows)
            if problem:
                compared[entry.id] = KnownPin('unavailable', problem)
                continue
            pending[key] = dict(context=[head, boundaries], revision=revision)
        compared[entry.id] = _compare_question(history, revision, entry.sites, current_pin)
    if _bytes_at(cfg, None, KNOWN) != raw:
        return None
    return compared


def known_pins(cfg, graph, entries, *, raw=None):
    """Pulled evidence for active owner questions. A Git failure is named and cannot reset a question's age."""
    from .cache import put_meta
    from ..structure.store import UnreadableConfig

    ask = [entry for entry in entries if entry.act == 'ask']
    if not ask:
        return {}
    try:
        with git_read_scope(cfg.root):
            context, problem = _known_pin_context(cfg.root)
            if problem:
                return {entry.id: KnownPin('unavailable', problem) for entry in ask}
            pending = {}
            result = _compare_known(cfg, graph, ask, context, pending, raw)
            if result is None or _known_pin_context(cfg.root, verify=True)[0] != context:
                return {entry.id: KnownPin('unavailable', 'not pinned: Git or the question changed during comparison')
                        for entry in ask}
            if pending and not graph._read_only:
                with graph.con:
                    for key, value in pending.items():
                        put_meta(graph.con, key, json.dumps(value))
            return result
    except (MapError, OSError, UnreadableConfig) as error:
        return {entry.id: KnownPin('unavailable', f'not pinned: {error}') for entry in ask}


def self_confirmed(cfg, rule, engine):
    """Derive green* from the row's semantic introduction, without a second ledger.

    Uncommitted changes compare with HEAD; committed rows compare homes in their
    own introduction commit. Later edits cannot combine two different moments.
    The per-engine memo avoids repeating Git/AST work for rows in the same file.
    """
    head = git_run(cfg.root, 'rev-parse', '--verify', 'HEAD', allowed=(0, 128))
    if head.returncode:
        return dict(pending=bool(rule.live_rows and rule.homes), reason='new row/home pair has no previous commit',
                    changed_rows=[row.line for row in rule.live_rows], changed_homes=[home.target for home in rule.homes])
    memo = getattr(engine, '_history_facts', None)
    if memo is None:
        memo = engine._history_facts = {}
    current = scan(cfg)['rules'].get(rule.id, {})
    relative = current.get('file', cfg.rel(rule.file))
    if ('commits', relative) not in memo:
        memo[('commits', relative)] = git_run(cfg.root, 'log', '--format=%H', '--', relative).stdout.decode().splitlines()
    commits = memo[('commits', relative)]
    blobs, prefetched = {}, set()

    def read_ahead(requests):
        fresh = {revision: list(dict.fromkeys(path for path in paths if (revision, path) not in prefetched))
                 for revision, paths in requests.items()}
        prefetched.update((revision, path) for revision, paths in fresh.items() for path in paths)
        for revision, paths in git_blob_batches(cfg.root, fresh).items():
            blobs.update(((revision, path), raw) for path, raw in paths.items())

    def blob(revision, path):
        key = (revision, path)
        return blobs[key] if key in blobs else git_blob(cfg.root, revision, path)

    def facts(index):
        revision = commits[index]
        key = ('rows', revision, relative)
        if key not in memo:
            # Bound read-ahead: most new or changed rows stop at the most recent revision.
            if (revision, relative) not in prefetched:
                width = 8 if index else 1
                read_ahead({other: [relative] for other in commits[index:index + width]
                            if ('rows', other, relative) not in memo})
            raw = blob(revision, relative)
            blobs.pop((revision, relative), None)
            prefetched.discard((revision, relative))
            memo[key] = scan(cfg, {relative: raw.decode('utf-8-sig')})['rules'] if raw is not None else {}
        return memo[key].get(rule.id, {}).get('row_records', [])

    def identity(row):
        return (tuple(sorted(row['fields'].items())), row.get('expect'))

    def origin(row):
        introduced = 'WORKTREE'
        for index, revision in enumerate(commits):
            if identity(row) not in {identity(old) for old in facts(index) if not old['retired']}:
                break
            introduced = revision
        return introduced

    from flowguard.structure.extract import extract
    from .sites import unwrap
    def home_fp(revision, relative, qual, module):
        key = ('home', revision, relative, qual)
        if key not in memo:
            raw = (cfg.root / relative).read_bytes() if revision == 'WORKTREE' else blob(revision, relative)
            memo[key] = next((node['fp'] for node in extract(cfg.root, relative, raw, module, False)['nodes'] if node['qual'] == qual), None) if raw is not None else None
        return memo[key]

    changed_rows, changed_homes = [], set()
    for row in current.get('row_records', []):
        if row['retired']:
            continue
        revision = origin(row)
        before = 'HEAD' if revision == 'WORKTREE' else revision + '^'
        parent = git_run(cfg.root, 'rev-parse', '--verify', before, allowed=(0, 128))
        homes = []
        for home in rule.homes:
            if getattr(home, 'vitest_home', False):
                continue  # a web binding cannot be imported as a Python module
            fn = engine.home_sites(home.target)[0]
            code = getattr(unwrap(fn), '__code__', None) if fn is not None else None
            if code is None or not Path(code.co_filename).resolve().is_relative_to(cfg.root):
                continue
            source, qual = cfg.rel(code.co_filename), code.co_qualname.replace('.<locals>.', '.')
            homes.append((home.target, source, qual, home.target.partition(':')[0]))
        revisions = [before] if parent.returncode == 0 else []
        if revision != 'WORKTREE':
            revisions.append(revision)
        read_ahead({rev: [source for _, source, qual, _ in homes if ('home', rev, source, qual) not in memo]
                    for rev in revisions})
        for target, source, qual, module in homes:
            old = home_fp(before, source, qual, module) if parent.returncode == 0 else None
            if home_fp(revision, source, qual, module) != old:
                changed_rows.append(row['line'])
                changed_homes.add(target)
    pending = bool(changed_rows and changed_homes)
    return dict(pending=pending, reason='rows and homes changed together' if pending else '',
                changed_rows=sorted(set(changed_rows)), changed_homes=sorted(changed_homes))


def current_row_signature(rule, row):
    """Identify a literal case and its present interpretation, without line-number churn."""
    def function_body(function):
        import textwrap
        from flowguard.structure.extract import fingerprint
        tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
        definition = tree.body[0]
        definition.decorator_list = []
        return fingerprint(definition, definition.name)
    def binding_facts(binding):
        from dataclasses import asdict
        if hasattr(binding, 'scenario'):
            from dataclasses import fields, is_dataclass
            from .flow import _UNSET
            def semantic(value):
                if value is _UNSET:return {'unset':True}
                if is_dataclass(value):return {field.name:semantic(getattr(value,field.name)) for field in fields(value)}
                if hasattr(value,'id'):return {'id':value.id}
                if isinstance(value,dict):return {key:semantic(item) for key,item in value.items()}
                if isinstance(value,(list,tuple)):return [semantic(item) for item in value]
                return repr(value)
            return dict(flow=semantic(binding.flow),scenario=asdict(binding.scenario),anchor=asdict(binding.anchor),
                        field_map=binding.field_map,testnode=binding.testnode,actual_targets=binding.actual_targets,targets=binding.targets,
                        relation_indices=binding.relation_indices,argument_plan=semantic(binding.argument_plan))
        return dict(target=binding.target, name=binding.name,
                    anchor=asdict(binding.anchor) if binding.anchor else None,
                    equivalent=binding.equivalent)
    facts = dict(rule=rule.id, decides=rule.decides, source=rule.source,
                 quote=getattr(rule, 'quote', None), fields={name: repr(kind) for name, kind in rule.fields.items()},
                 inputs={name: (type(value).__module__, type(value).__qualname__, repr(value)) for name, value in row.inputs.items()},
                 expect=repr(row.expect), predicate=function_body(rule.pred),
                 homes=[binding_facts(home) for home in rule.homes])
    return content_digest(Path('row-proof'), data=json.dumps(facts, sort_keys=True).encode())


def confirmation(cfg, rule, engine=None):
    """Reuse bound previous-function evidence; merely entering a test never clears pending."""
    from .cache import read
    memo = getattr(engine, '_proven_results', None) if engine is not None else None
    if memo is None:
        memo = read(cfg)['results']
        if engine is not None:
            engine._proven_results = memo
    retained = [proof for result in memo.get(rule.id, {}).get('items', {}).values()
                for proof in result.get('proven_rows', []) if proof.get('status') == 'proven']
    if not retained:
        return dict(cleared=False, proven_rows=[], reason='')
    signatures = {current_row_signature(rule, row) for row in rule.live_rows}
    proofs = {}
    for proof in retained:
        if proof.get('signature') in signatures:
            proofs[proof['signature']] = proof
    return dict(cleared=bool(proofs), proven_rows=list(proofs.values()),
                reason='a retained row failed in previous functions/constants with the same verified inputs and passes now' if proofs else '')


def _historical_home(runtime, home, values):
    """An absent function is new code; an absent comment or environment is not."""
    from . import anchors, sites
    from .runtime import _functions
    anchor=home.anchor
    file,module=runtime.baseline_place(anchor.file,anchor.module)     # a file this change moved: its old path and name
    source=runtime._source(file)
    if source is None:return dict(status='unknown',reason='old module location cannot be restored')
    tree=ast.parse(source)
    definition=dict(_functions(tree)).get(anchor.qual)
    if definition is None:
        reasons={}
        assigned=all(isinstance(node,(ast.Assign,ast.AnnAssign)) and all(isinstance(t,ast.Name) for t in (node.targets if isinstance(node,ast.Assign) else [node.target])) for node in tree.body)
        constants=runtime._constants(tree,module,reasons=reasons) if assigned else {}    # only assignments can be inert
        inert=assigned and all(t.id in constants for node in tree.body for t in (node.targets if isinstance(node,ast.Assign) else [node.target]))
        if inert:return dict(status='new code',reason='old production function is absent')
        # the first old constant that did not fold says why, e.g. a power whose exponent is past the folding bound
        unfolded=next(((name,reasons[name]) for name in reasons if name not in constants),None)
        return dict(status='unknown',reason='old dynamic function binding cannot be restored'+(f': old constant {unfolded[0]} is not folded: {unfolded[1]}' if unfolded else ''))
    facts=anchors.source_facts(tree,source,module,file)
    previous=next((old for old in facts.get('anchors',()) if old['name']==anchor.name and old['qual']==anchor.qual),None)
    if previous is None:return dict(status='unknown',reason='old source has no corresponding observation anchor')
    previous=anchors._anchor(previous)
    if previous.parameters!=anchor.parameters or any(getattr(previous,name)!=getattr(anchor,name) for name in
            ('kind','output','output_type','projection','fields','values','calibrated_by')):
        return dict(status='unknown',reason='old observation meaning cannot be restored')
    function=sites.unwrap(sites.resolve_loaded(anchor.target))
    if runtime.register(function) is None:return dict(status='unknown',reason=runtime.unavailable.get(function,'old function unavailable'))
    # Qualification and later evaluation both use the historical source in fresh sealed globals.
    # Live module bindings are deliberately irrelevant; no old code is installed into them.
    signature = inspect.signature(function, follow_wrapped=False)
    supplied = {parameter.source: values[parameter.name] for parameter in anchor.parameters if parameter.name in values}
    positional = [supplied[parameter.name] for parameter in signature.parameters.values()
                  if parameter.kind is inspect.Parameter.POSITIONAL_ONLY and parameter.name in supplied]
    keywords = {name: value for name, value in supplied.items()
                if name in signature.parameters and signature.parameters[name].kind is not inspect.Parameter.POSITIONAL_ONLY}
    arguments = signature.bind(*positional, **keywords)
    arguments.apply_defaults()
    problem = runtime.safety(function, arguments.arguments, historical=True)
    if problem:
        return dict(status='unknown', reason=problem)
    if hasattr(home,'scenario'):
        from .calibration import _context
        _,item=_context(runtime.root,home.testnode)
        files={home.testnode.partition('::')[0]}|{Path(definition.func.__code__.co_filename).resolve().relative_to(runtime.root).as_posix() for definitions in item._fixtureinfo.name2fixturedefs.values() for definition in definitions if hasattr(definition.func,'__code__') and Path(definition.func.__code__.co_filename).resolve().is_relative_to(runtime.root)}
        if any(normalize_newlines((runtime._source(file) or '').encode())!=normalize_newlines((runtime.root/file).read_text(encoding='utf-8-sig').encode()) for file in files):
            return dict(status='unknown',reason='old test context cannot be restored')
        return dict(status='unknown',reason='not compared: old scenario event/path replay is unavailable; a leaf does not establish the previous path')
    return None


def _probe(root, rule, row, *, runtime=None):
    from .loader import load
    from .engine import Engine,WitnessUnavailable
    from .calibration import _prepare,_prepare_scenario
    from .sites import NotMutable
    from .cells import same,Raised
    from contextlib import nullcontext
    model=load(root=root)
    if model.errors or rule.id not in model.rules:return dict(status='unknown',reason=str(model.errors))
    engine=Engine(model)
    current=model.rules[rule.id]
    literal=next((item for item in current.live_rows if item.line==row.line),None)
    if literal is None or current_row_signature(current,literal)!=current_row_signature(rule,row):
        return dict(status='unknown',reason='row is not the current literal regression')
    if not current.homes:return dict(status='unknown',reason='no real homes bound')
    answers=[]
    for home in current.homes:
        answer=dict(home=home.target)
        if home.anchor is None:
            answer.update(status='unknown',reason='source observation unavailable: no real anchor')
        elif getattr(home, 'vitest_home', False):
            from .signals import WEB_RULE
            answer.update(status='unknown', reason=WEB_RULE)
        else:
            if hasattr(home,'scenario'):_prepare_scenario(model.cfg.root,home)
            elif home.anchor.calibrated_by:_prepare(model.cfg.root,home.anchor)
            try:
                boundary=_historical_home(runtime,home,row.inputs) if runtime is not None else None
                if boundary:answer.update(boundary)
                else:
                    with runtime.old_code() if runtime is not None else nullcontext():
                        got=engine.call(home,row.inputs,None)
                    if isinstance(got,Raised) and (isinstance(got.error,WitnessUnavailable) or not same(row.expect,got) and isinstance(got.error,(ImportError,OSError))):
                        answer.update(status='unknown',reason='source observation unavailable: '+str(got.error))
                    else:answer.update(status='regression' if same(row.expect,got) else 'proven',actual=repr(got))
            except (MapError, OSError, ValueError, SyntaxError, TypeError, ImportError, AttributeError, NotMutable) as error:
                answer.update(status='unknown', reason=f'{type(error).__name__}: {error}')
        answers.append(answer)
    statuses={answer['status'] for answer in answers}
    return dict(status='unknown' if 'unknown' in statuses else 'proven' if 'proven' in statuses
                else 'new code' if statuses=={'new code'} else 'regression',homes=answers)


def proven(cfg, rule, row, base=None):
    """Compare old functions/constants in the same verified inputs, not an old project run."""
    from .runtime import Runtime
    from .owners import baseline
    try:
        revision = baseline(cfg, base)
        if base is not None:
            git_run(cfg.root, 'rev-parse', '--verify', base + '^{commit}')
    except MapError as error:return dict(status='unknown',reason=str(error))
    if revision is None:return dict(status='unknown',reason='no previous commit')
    current=_probe(cfg.root,rule,row)
    if current['status']!='regression':
        return dict(status='unknown',reason='current row does not pass at every home',current=current)
    result=_probe(cfg.root,rule,row,runtime=Runtime(cfg.root,revision))
    result.update(base=git_run(cfg.root,'rev-parse',revision+'^{commit}').stdout.decode().strip(),
                  signature=current_row_signature(rule,row),
                  scope='previous functions and constants in the same verified inputs/test context; not the whole previous project')
    return result
