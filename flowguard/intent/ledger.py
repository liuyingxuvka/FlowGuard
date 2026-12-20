"""The fallback ledger: every handler that can end without raising, counted per function, with why it may
stay and the written rule it serves (`.flowguard/ledger.toml`).

The facts are the map's own: `handlers()` (an `except` that does not raise on every path, also when only one
branch raises, `contextlib.suppress` under any alias, a `return`/`break`/`continue` inside `finally`, an
`__exit__` that may return a true value) and the resolved `calls()` of the warning filters. A key is
`file:function:caught`, the same key the owner's handler lists use; `<module>` stands for code outside any
function and `BARE` for a bare `except`. The count in the ledger must equal the count in the code: one more
is red until it is listed, one fewer or a vanished key is red until the entry is corrected. Each entry states
what the handler does and why it may stay (at least eight words) and cites a written rule as a file and a
sentence that file must contain; the sentence is checked on every run.

`contextlib.suppress(T, ...)` whose types are named and not broad is listed as `except T: pass` is, with the same key
form (`file:function:suppress(T, ...)`), count, reason and rule (R106, option 3A). Bare `except`, `except
Exception`/`BaseException`, a `contextlib.suppress` of `Exception`/`BaseException` or of no named type, warning
filters, an exit from `finally` and an `__exit__` that may return true cannot be listed: they are red until the
code changes. The one
exception is the place the owner allowed by picking an offered option (`OWNER_ALLOWED`, R106): FlowGuard's own
pytest session finish, whose `except Exception` reports FlowGuard's internal error after pytest's summary. Its entry
is listed only while its rule quotes that choice's offered options (`.flowguard/requests/offers/R106.md`) with words of
the option they picked, as `R106 picked "words"` holds (`sources.catalog_authority`).
`ledger init` records the existing handlers as legacy (`rule = "legacy"`), which also covers those forms; a
legacy entry can only shrink, never grow, compared with the ledger at the task's baseline commit and with
the record `ledger init` kept. Deleting a ledger that the baseline commit still has is red as well. A legacy entry
whose handler was reviewed may say so with `reviewed = "why it may stay"` (at least eight words) beside its count
(R106, option 2B): it stays legacy, its form stays one that cannot be newly listed, and the ledger counts it as
reviewed instead of calling it unreviewed (`summary`, `open_legacy`).

Other languages supply handler rows through their map reader with the same fields (`node`, `file`, `line`,
`kind`, `type`, `non_raising`, and for `except`/`catch` rows `ends`: how the body ends); the language comes from
the file suffix. `check --all` lists the legacy entries of production code whose handlers carry on with a
substitute value, only log or are empty (`open_legacy`). A file whose reader cannot supply
handlers, or that does not parse, is listed as not checked; it is never read as having no handlers.

The `[structure]` and `[unverified]` sections, which FlowGuard 4.3 announced for removal, are gone in 5.0: a ledger
that still has one gets one red input line naming it and what replaces it (`REMOVED_SECTIONS`); what it holds is not
read.
"""
from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from functools import cache
import json
import math
from pathlib import Path
import re
from time import perf_counter
import tomllib

from flowguard.map.common import MapError, document_text, git_blob, glob_match, normalize_newlines, read_source, timed_step
from flowguard.structure.readers.registry import ECMA, language_for

LEDGER = '.flowguard/ledger.toml'
INIT_RECORD = 'ledger-init.json'
LEGACY_RULE = 'legacy'
_LEGACY_RULE_MARKERS = (LEGACY_RULE, '旧账')  # the previous standalone marker remains valid in saved ledgers
LEGACY_REASON = 'Legacy, unreviewed: this fallback existed when ledger init recorded it; when editing it, explain what it does, why it may remain, and the written rule it serves'
PLACEHOLDER_REASON = 'Replace with the real reason: what this handler does and why it may remain (at least 8 words)'
PLACEHOLDER_RULE = dict(file='file containing the written rule', text='an exact sentence that must occur in that file')
_OLD_PLACEHOLDER_REASON = '换成真实的理由：这处做了什么、为什么可以留（不少于 8 个词）'
_OLD_PLACEHOLDER_RULE = ('成文规矩所在的文件', '该文件里必须出现的一句话')
MIN_WORDS = 8
FIELDS = {'count', 'reason', 'rule'}
REVIEWED = 'reviewed'       # the optional field of a legacy entry whose handler was reviewed (R106, option 2B)
# The sections beside the handler entries that FlowGuard 5.0 removed (4.3 announced both), each with what a project does
# instead. A ledger that still has one gets one red input line for it (`Result.sections`, `section_removed`); what the
# section holds is never read.
REMOVED_SECTIONS = {
    'structure': ('delete the section and record each decision in .flowguard/known.toml: '
                  'python -m flowguard known add NAME --act leave|ignore --why TEXT'),
    'unverified': "delete the section; nothing replaces it: restore each rule's observability so it is checked again",
}
WARNING_FILTERS = {'warnings.simplefilter', 'warnings.filterwarnings', 'warnings.catch_warnings',
                   'pytest.mark.filterwarnings'}
BROAD = {'Exception', 'BaseException', 'builtins.Exception', 'builtins.BaseException'}
# The broad handlers the owner allowed by picking an offered option, each by its key and that choice's id: only
# FlowGuard's own session finish (R106, option 1A); every other broad form stays refused.
OWNER_ALLOWED = {'flowguard/intent/plugin.py:finish_verified:Exception': 'R106'}
CJK = re.compile(r'[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯]')
HEADER = f"""# FlowGuard fallback ledger: each entry records a function's handler that can end without raising; keys are "file:function:caught type".
# count is this function's number of handlers of this kind; reason states when they run, what the caller receives,
# what happens to stored data, and why they may remain (at least {MIN_WORDS} words);
# rule points to a written rule: {{ file = "file", text = "an exact sentence that must occur in that file" }}; every test session checks that the sentence remains.
# New handlers, changed counts, missing code or a missing rule sentence fail pytest. Entries with rule = "{LEGACY_RULE}" are recorded by ledger init and can only decrease;
# after a review such an entry may add {REVIEWED} = "why it may stay" (at least {MIN_WORDS} words) and is then counted as reviewed.
# contextlib.suppress(T) of named types is listed like except T: pass. Bare except, except Exception/BaseException, suppress of Exception/BaseException or of no type,
# warning filters, return/break/continue in finally, and __exit__ methods that may return a truthy value cannot be newly registered: fix the code.
"""
# A handler list a project already keeps as a test: string keys "path.py:function:caught" next to a
# handler scan. Recognised by content, never by file name.
OWN_LIST_KEY = re.compile(r'''["'][\w./-]*\.py:[A-Za-z_<][\w.<>]*:[^"'\n]+["']''')


@dataclass(frozen=True)
class Fallback:
    """One place where an error can end without being raised."""
    key: str
    file: str
    function: str
    caught: str
    line: int
    kind: str
    language: str
    refused: str        # why this form can never be listed; empty when it may be listed with a reason
    ends: str           # how its body ends (readers.common.ENDINGS)
    body: str = ''
    node: str = ''
    callback: tuple[str, str] = ()


# How the other forms end: `contextlib.suppress`, a warning filter and an `__exit__` that returns true drop the
# error without a word; a `return` in `finally` replaces it with its value.
FORM_ENDS = {'suppress': 'empty', 'warning_filter': 'empty', 'exit_method': 'empty', 'finally': 'substitute'}
# The legacy entries `--all` lists, the most worrying first: production code that carries on with a substitute
# value, only logs, or says nothing.
OPEN_ENDS = {'substitute': 'returns or substitutes another value', 'log': 'only logs', 'empty': 'empty body'}
LEGACY_ENDINGS = ('log', 'substitute', 'callback', 'empty', 'other', 'unclear')
LEGACY_STEP = ('review each handler. If callers need the error, let it raise or propagate; otherwise make reason explain '
               'what it does, why it may remain, and point rule to a written rule')


@dataclass(frozen=True)
class Finding:
    text: str
    fix: tuple[str, ...] = ()
    file: str = ''
    step: str = ''
    key: str = field(default='', kw_only=True)


@dataclass(frozen=True)
class LedgerChange:
    key: str
    text: str
    detail: tuple[str, ...] = ()
    line: int = 0


@dataclass(frozen=True)
class LegacyItem:
    """One production legacy ledger key and the evidence currently found for its handlers."""
    key: str
    ending: str
    locations: tuple[str, ...]
    endings: tuple[str, ...]
    broad: bool
    count: int
    reason: str
    reviewed: str
    problem: str = ''

    @property
    def name(self):
        return f'ledger:legacy:{self.key}'


@dataclass
class Result:
    present: bool
    entries: int = 0
    legacy: int = 0
    reviewed: int = 0   # the legacy entries whose `reviewed` says why their handler may stay
    legacy_tests: int = 0
    legacy_archived: int = 0
    fallbacks: int = 0
    red: list[Finding] = field(default_factory=list)
    before: list[Finding] = field(default_factory=list)
    impacts: list[Finding] = field(default_factory=list)
    grey: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)   # the REMOVED_SECTIONS the ledger still has, each one red line
    unchecked_files: dict[str, str] = field(default_factory=dict)
    production_legacy: dict[str, int] = field(default_factory=lambda: dict(total=0, broad=0, substitute=0, log=0, empty=0))
    legacy_inventory: tuple[LegacyItem, ...] = ()  # full live inventory, requested only for a health check
    loosened: list[LedgerChange] = field(default_factory=list)
    phase_seconds: dict[str, float] = field(default_factory=dict, compare=False)   # timings, not findings

    def unverified_source(self, file, subject, reason):
        note = f'{subject} is unverified: {reason}'
        self.grey.append(note)
        self.unchecked_files[note] = file


def section_removed(name):
    """One input refusal, shared by ledger check, pytest and both check modes."""
    if name not in REMOVED_SECTIONS:
        return (LEDGER, f'[{_quote(name)}] uses the 5.x grouping for member handlers',
                'run python -m flowguard ledger check with FlowGuard 7.x and review the split before upgrading')
    return LEDGER, f'[{name}] was removed in 5.0', REMOVED_SECTIONS[name]


def path(cfg) -> Path:
    return cfg.root / LEDGER


def _quote(text) -> str:
    """A TOML basic string; JSON's escapes are TOML's, except that TOML also refuses a raw DEL."""
    return json.dumps(str(text), ensure_ascii=False).replace('\x7f', '\\u007f')


def _scope(cfg):
    """The files the ledger covers: every mapped source file unless [tool.flowguard.ledger] narrows it."""
    def covers(pattern, file):
        pattern = pattern.strip('/')
        return glob_match(file, pattern) or glob_match(file, pattern + '/**')
    return lambda file: (any(covers(pattern, file) for pattern in cfg.ledger_paths)
                         and not any(covers(pattern, file) for pattern in cfg.ledger_exclude))


def _python_refusal(kind, caught):
    if kind == 'except':
        if caught == 'BARE':
            return 'bare except swallows every error, including KeyboardInterrupt'
        types = ast.parse(caught, mode='eval').body
        names = {ast.unparse(item) for item in (types.elts if isinstance(types, ast.Tuple) else [types])}
        if names & BROAD:
            return 'catching ' + ', '.join(sorted(names & BROAD)) + ' hides unrelated programming errors together'
        return ''
    if kind == 'suppress':
        # `suppress(T, ...)` as the map reader writes it: listed as `except (T, ...): pass` is (R106, option 3A).
        arguments = ast.parse(caught, mode='eval').body.args
        names = {ast.unparse(item) for argument in arguments
                 for item in (argument.elts if isinstance(argument, ast.Tuple) else [argument])}
        if not arguments or any(isinstance(argument, ast.Starred) for argument in arguments):
            return 'contextlib.suppress names no error type, so what it swallows is not visible'
        if names & BROAD:
            return 'contextlib.suppress of ' + ', '.join(sorted(names & BROAD)) + ' hides unrelated programming errors together'
        return ''
    return {'warning_filter': 'a warning filter hides warnings',
            'finally': 'return/break/continue in finally discards an active error',
            'exit_method': '__exit__ may return a truthy value and swallow errors from the with block'}[kind]


FIXES = {'except': 'catch specific error types, or re-raise on every path',
         'suppress': 'name the specific error types it may swallow and record the reason, or let the error propagate',
         'warning_filter': 'remove the filter; use pytest.warns to assert warnings in tests',
         'finally': 'move return/break/continue outside finally',
         'exit_method': 'make __exit__ return None or False'}


def _handler_key(row):
    language = language_for(row['file'])
    caught = row['type'] or ('BARE' if language == 'python' else row['kind'])
    function = row['function'] if language in ECMA else row['node'].partition(':')[2] or '<module>'
    return f"{row['file']}:{function}:{caught}", function, caught, language


def reach_digest(cfg):
    """A ledger change, including its configured scope, requests a fresh complete observation."""
    from .deps import digest
    ledger = path(cfg)
    return digest((normalize_newlines(ledger.read_bytes()), cfg.ledger_paths, cfg.ledger_exclude)) if ledger.is_file() else None


def python_handler_sites(cfg, graph):
    """Use the same inventory as the fallback check. Keep separate locations for a repeated key."""
    covered, files = _scope(cfg), {}
    for row in graph.handlers(language='python'):
        if row['kind'] == 'except' and row['non_raising'] and covered(row['file']):
            key, qual, _, _ = _handler_key(row)
            sites = files.setdefault(row['file'], {}).setdefault(qual, [])
            sites.append((key, row['line'], row.get('body_at')))
    return files


def _observed_handlers(cfg, evidence, *, vitest=False):
    """Validate the saved inventory before using any path or attributing a missed handler to a test."""
    from ..map.common import content_digest

    sources = evidence.get('sources')
    commit = evidence.get('commit')
    if (not isinstance(sources, dict) or not sources or 'commit' not in evidence
            or commit is not None and (not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', commit))):
        raise MapError('invalid handler observation header')

    def printable(value):
        return isinstance(value, str) and value and value.isprintable()

    sites = {}
    files = set()
    for row in evidence['sites']:
        if not isinstance(row, list) or len(row) != (4 if vitest else 3):
            raise MapError('invalid handler observation row')
        key, line, *columns, tests = row
        column = columns[0] if columns else None
        if vitest and (type(column) is not int or column < 1):
            raise MapError('invalid handler observation column')
        if (not printable(key) or type(line) is not int or line < 1
                or tests is not None and (not isinstance(tests, list) or not all(map(printable, tests)))):
            raise MapError('invalid handler observation site')
        file, _, owner = key.partition(':')
        function, _, caught = owner.partition(':')
        if file not in sources or not function or not caught or (file, line, column, owner) in sites:
            raise MapError('invalid handler observation location')
        files.add(file)
        sites[file, line, column, owner] = tests
    if files != sources.keys():
        raise MapError('invalid handler observation inventory')
    covered, changed = _scope(cfg), set()
    for file, sha in sources.items():
        source = cfg.root / file
        if (not covered(file) or Path(file).anchor or '..' in Path(file).parts or language_for(file) not in (ECMA if vitest else ('python',))
                or source.resolve() != source or not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha)):
            raise MapError('invalid handler observation path or digest')
        if not source.is_file() or content_digest(source) != sha:
            changed.add(file)
    return {site: tests for site, tests in sites.items() if site[0] not in changed}, sorted(changed)


def handler_report(cfg, *, runs=None, full=False):
    """Keep the last complete observation of each suite separate from its most recent selection."""
    from . import cache as saved
    lines = []
    try:
        packages = saved.vitest_observations(cfg) if runs is None else {
            r['scope']: r['handler_reach'] for r in runs if r['scope'].startswith(saved.VITEST) and 'handler_reach' in r}
    except (MapError, OSError, RuntimeError) as error:
        lines.append('Vitest handler reach: unknown; ' + ' '.join(str(error).splitlines()))
        packages = {}
    for scope in [None, *sorted(packages)]:
        label = f'Vitest handler reach ({scope.removeprefix(saved.VITEST)}): ' if scope else 'Python handler reach: '
        try:
            evidence = packages[scope] if scope else saved.handler_reach(cfg)
            if scope or evidence is not None:
                lines.extend(_reach_lines(cfg, label, evidence, runs is not None, vitest=bool(scope), full=full))
            elif path(cfg).is_file():
                previous = saved.previous_pytest(cfg) if runs is None else next((r for r in runs if r['scope'] == saved.REPO), None)
                if previous and previous.get('run') == 'pytest' and previous.get('stamp') is not None:
                    version = previous.get('version')
                    origin = f' (last full pytest: FlowGuard {version})' if version else ''
                    lines.append(label + f'unknown{origin}; no complete observation. Run the full suite on Python 3.12 or later.')
        except (MapError, OSError, RuntimeError) as error:
            lines.append(label + 'unknown; ' + ' '.join(str(error).splitlines()))
    return [' | '.join(lines)] if lines and runs is None else lines


def _reach_lines(cfg, label, evidence, details, *, vitest=False, full=False):
    from .signals import PLACES
    if not isinstance(evidence, dict) or not isinstance(evidence.get('sites'), list):
        raise MapError('invalid handler observation')
    if not evidence.get('ledger') or evidence['ledger'] != reach_digest(cfg):
        step = 'Run all package tests.' if vitest else 'Run the full suite on Python 3.12 or later.'
        return [label + 'unknown; ledger changed since the last observation. ' + step]
    sites, changed = _observed_handlers(cfg, evidence, vitest=vitest)
    head = (evidence['commit'] or 'uncommitted')[:12]
    counts = 'unknown'
    if sites:
        reached = sum(bool(tests) for tests in sites.values())
        unseen = sum(tests == [] for tests in sites.values())
        counts = f'{reached} reached, {unseen} not reached, {len(sites) - reached - unseen} unobserved'
    if changed:
        counts += f', {len(changed)} changed file{"s" if len(changed) != 1 else ""} excluded'
    scope = 'last complete observation'
    if vitest:
        skipped = evidence.get('skipped', 0)
        if type(skipped) is not int or skipped < 0:
            raise MapError('invalid skipped test count')
        # Vitest can report tests excluded by .only as skipped. Never imply they were run.
        scope = 'last observed tests, matching sources only'
        if skipped:
            scope += f', {skipped} skipped or excluded'
    summary = f'{label}{counts} ({scope} at {head}; active test thread only, no subprocesses)'
    if not details:
        return [summary + ' -> python -m flowguard show --last']
    lines = [summary, *(f'unknown: {file} (source changed since observation)' for file in changed)]
    for (file, line, column, owner), tests in sorted(sites.items()):
        position = f'{file}:{line}:{column}' if column else f'{file}:{line}'
        status = 'unobserved' if tests is None else 'reached' if tests else 'not reached'
        suffix = ''
        if tests:
            shown = tests if full else tests[:PLACES]
            suffix = ' by ' + ', '.join(shown)
            if len(shown) < len(tests):
                suffix += f' (+{len(tests) - len(shown)} more; show --last --full)'
        lines.append(f'{status}: {position} {owner}{suffix}')
    return lines


def _fallback_rows(rows):
    found = {}
    for row in sorted(rows, key=lambda row: (row['file'], row['line'])):
        key, function, caught, language = _handler_key(row)
        refused = _python_refusal(row['kind'], caught) if language == 'python' else ''
        ends = row['ends'] if row['kind'] in ('except', 'catch') else FORM_ENDS[row['kind']]
        found.setdefault(key, []).append(Fallback(key, row['file'], function, caught, row['line'], row['kind'],
                                                   language, refused, ends, row.get('body_key', row.get('body', '')),
                                                   row['node'], tuple(row.get('callback', ()))))
    return found


def _handler_facts(cfg, graph):
    covered = _scope(cfg)
    graph.reset_query_coverage()
    handlers = [row for row in graph.handlers() if covered(row['file'])]
    rows = [row for row in handlers if row['non_raising']]
    raisers = {key: (tuple(row['raises_through']), tuple(row.get('callback', ())))
               for row in handlers if row.get('raises_through')
               for key in (_handler_key(row)[0],)}
    rows += [dict(row, kind='warning_filter', type=row['resolved']) for row in graph.python_calls()
             if row['resolved'] in WARNING_FILTERS and language_for(row['file']) == 'python' and covered(row['file'])]
    unread = {file: issue['reason'] for issue in graph.query_coverage()['issues']
              for file in issue['files'] if covered(file)}
    return _fallback_rows(rows), unread, raisers


def _handler_projection(cfg, graph, *, memo):
    """Reuse only an exact map projection, then compare it with live ledger authority."""
    from . import cache as memo_cache
    from ..map.common import sha256_bytes
    from .deps import digest
    generation = memo_cache.map_generation(graph) if memo else None
    if generation is None:
        return _handler_facts(cfg, graph)
    version = graph.con.execute('PRAGMA data_version').fetchone()[0]
    covered = _scope(cfg)
    rows = graph.con.execute("SELECT kind, path, data FROM part WHERE kind IN ('handlers','syntax_calls','language') "
                             "ORDER BY kind,path")
    facts = [(kind, path, sha256_bytes(raw)) for kind, path, raw in rows if covered(path)
             and (kind != 'syntax_calls' or language_for(path) == 'python')]
    attrs = [row for row in graph.con.execute('SELECT path,parse_error FROM file ORDER BY path') if covered(row[0])]
    evidence = digest((generation, sha256_bytes(Path(__file__).read_bytes()), cfg.ledger_paths, cfg.ledger_exclude,
                       graph.capabilities().get('unsupported_files'), facts, attrs))
    saved = memo_cache.map_memo(graph, 'ledger_handler_facts')
    if saved and saved['evidence'] == evidence and graph.con.execute('PRAGMA data_version').fetchone()[0] == version:
        graph.reset_query_coverage()
        graph._mark_query('handlers')
        graph._mark_query('calls')
        found, unread, raisers = saved['data']
        return ({key: [Fallback(**dict(row, callback=tuple(row['callback']))) for row in items] for key, items in found.items()},
                unread, {key: (tuple(names), tuple(callback)) for key, (names, callback) in raisers.items()})
    found, unread, raisers = _handler_facts(cfg, graph)
    memo_cache.save_ledger_handler_facts(graph, generation, version, evidence,
                                        [{key: [asdict(item) for item in items] for key, items in found.items()}, unread, raisers])
    return found, unread, raisers


def fallbacks(cfg, graph):
    """({key: [Fallback, ...]}, {file: why it was not checked}) for the ledger's scope."""
    found, unread, _ = _handler_facts(cfg, graph)
    return found, unread


def _file_category(cfg):
    from ..map.common import archive_patterns, is_archived
    from ..structure.store import _is_test
    archives = archive_patterns(cfg.archives)

    @cache
    def category(file):
        if _is_test(file):
            return 'test'
        return 'archived' if is_archived(file, archives) else 'production'

    return category


def _production_entries(cfg, entries, *, category=None):
    if not entries:
        return []
    if category is None:
        category = _file_category(cfg)
    covered = _scope(cfg)
    return [entry for entry in entries.values() if entry.legacy
            and category(file := entry.key.partition(':')[0]) == 'production' and covered(file)]


def _unreviewed_keys(cfg, entries):
    return [entry.key for entry in _production_entries(cfg, entries) if not entry.reviewed]


def _legacy_items(entries, found, unread):
    """Produce one item per ledger key, keeping broad handlers as a risk annotation."""
    priority = {ending: index for index, ending in enumerate(LEGACY_ENDINGS)}
    result = []
    for entry in entries:
        rows = found.get(entry.key, ())
        ends = tuple(item.ends for item in rows)
        problem = unread.get(entry.key.partition(':')[0], '')
        ending = 'unclear'
        if not problem and rows:
            ending = min(('callback' if kind == 'handed' else kind for kind in ends), key=priority.__getitem__)
            if len(rows) != entry.count:
                problem = f'ledger records {entry.count} handlers; found {len(rows)} with this key'
        elif not problem:
            problem = 'no current non-propagating handler matches this recorded key'
        result.append(LegacyItem(entry.key, ending, tuple(f'{item.file}:{item.line}' for item in rows), ends,
                                 any(item.kind == 'except' and item.refused for item in rows),
                                 entry.count, entry.reason, entry.reviewed, problem))
    return tuple(sorted(result, key=lambda item: (priority[item.ending], item.key)))


@timed_step('ledger')
def legacy_inventory(cfg, graph, *, key=None):
    """Live production legacy inventory, optionally by exact ledger key, without a previous run receipt."""
    ledger = path(cfg)
    if not ledger.is_file():
        return ()
    entries, red, malformed, _ = parse(ledger.read_text(encoding='utf-8-sig'))
    if malformed is None:
        raise ValueError(red[0].text)
    if key is not None:
        if key in malformed:
            problem = next(finding.text for finding in red if finding.text.startswith(f'Fallback ledger entry {_quote(key)}:'))
            raise ValueError(problem)
        entries = {key: entries[key]} if key in entries else {}
    selected = _production_entries(cfg, entries)
    if not selected:
        return ()
    found, unread, _ = _handler_projection(cfg, graph, memo=True)
    return _legacy_items(selected, found, unread)


def _legacy_groups(keys, found):
    groups = {}
    for key in sorted(keys):
        items = found.get(key, ())
        endings = {item.ends for item in items}
        if worst := next((ends for ends in OPEN_ENDS if ends in endings), None):
            groups.setdefault(worst, []).append(items)
    return {ends: groups[ends] for ends in OPEN_ENDS if ends in groups}


def _production_legacy(keys, found):
    groups = _legacy_groups(keys, found)
    broad = sum(any(item.kind == 'except' and item.refused for item in found.get(key, ())) for key in keys)
    return dict(total=len(keys), broad=broad, **{ends: len(groups.get(ends, ())) for ends in OPEN_ENDS})


def _preview_inventory(cfg):
    """Valid entries for an advisory view, and whether they cover the whole ledger."""
    ledger = path(cfg)
    if not ledger.is_file():
        return {}, True
    decoded, _ = document_text(LEDGER, ledger.read_bytes())
    if decoded is None or decoded[2] != 'utf-8':
        return None, False
    entries, red, malformed, sections = parse(decoded[0])
    return (entries if malformed is not None else None), not (red or sections)


def _preview_entries(cfg):
    return _preview_inventory(cfg)[0]


def citations(cfg, file, *, full, again):
    """Reverse written paths like _sentence_problem. No source reads or handler scans for this view."""
    from .sources import document_path
    _, wanted, _, problem = document_path(cfg.root, file)
    if problem:
        return []
    warning = 'ledger citations: incomplete -> flowguard ledger check'
    _, _, _, problem = document_path(cfg.root, LEDGER)
    if problem:
        return [warning, f'  {problem}']
    entries, complete = _preview_inventory(cfg)
    lines = [] if complete else [warning]
    if not entries:
        return lines

    @cache
    def target(relative):
        _, resolved, _, problem = document_path(cfg.root, relative)
        if problem:
            if not lines:
                lines.append(warning)
            if full:
                lines.append(f'  {_quote(problem)}')
        return resolved

    passages = {}
    for key, entry in entries.items():
        if not entry.legacy and target(entry.rule[0]) == wanted:
            passages.setdefault(' '.join(entry.rule[1].split()), []).append(key)
    if not passages:
        return lines
    count = sum(map(len, passages.values()))
    subject = '1 entry cites' if count == 1 else f'{count} entries cite'
    summary = f'ledger citations: {subject} {len(passages)} passage{"s" if len(passages) != 1 else ""}'
    if not full:
        return [*lines, f'{summary} -> show {again} --full']
    lines.append(summary)
    for sentence, keys in passages.items():
        lines.append(f'  {_quote(sentence)}')
        lines.extend('    ' + _quote(key)[1:-1] for key in keys)
    return lines


@timed_step('ledger')
def unreviewed_production(cfg, graph=None):
    """Current ledger inventory, with measured risks from an available map or a registered example for a brief."""
    entries = _preview_entries(cfg) or {}
    keys = _unreviewed_keys(cfg, entries)
    found = fallbacks(cfg, graph)[0] if graph is not None and keys else {}
    result = _production_legacy(keys, found)
    if graph is None and keys:
        key = min(keys, key=lambda key: (key.rpartition(':')[2] not in BROAD | {'BARE'}, key))
        result['example'] = key.rpartition(':')[0]
    return result


def legacy_heading(groups):
    from .owners import _counted
    total = sum(len(group) for group in groups.values())
    return f"""{_counted(total, "legacy production handler")} {"does" if total == 1 else "do"} not propagate errors ({LEDGER}, rule = "{LEGACY_RULE}", unreviewed; grouped by handler body):"""


def legacy_location(items):
    return f'{_where(items)} {items[0].function}'


@timed_step('ledger')
def open_legacy(cfg, graph, *, structured=False):
    """Unreviewed production legacy entries with a non-propagating body, once per key, by worst ending."""
    ledger = path(cfg)
    groups = {}
    if ledger.is_file():
        entries, _, malformed, _ = parse(ledger.read_text(encoding='utf-8-sig'))
        if malformed is not None:
            found, _ = fallbacks(cfg, graph)
            groups = _legacy_groups(_unreviewed_keys(cfg, entries), found)
    if structured:
        return groups
    if not groups:
        return []
    from .owners import _counted
    return [legacy_heading(groups), *(f'   {OPEN_ENDS[ends]}: {_counted(len(items), "handler")}: '
                                      + ', '.join(map(legacy_location, items)) for ends, items in groups.items()),
            f'   Next: {LEGACY_STEP}']


@timed_step('ledger')
def fallback_preview(cfg, graph, found=None, *, limit=3, unregistered=False, include_empty=True):
    """Bounded production examples, ordered by refused form, substitution, then empty body."""
    entries = _preview_entries(cfg) if unregistered else {}
    if entries is None:
        return []
    if found is None:
        found, _ = fallbacks(cfg, graph)
    category = _file_category(cfg)
    endings = {'substitute': 1, **({'empty': 2} if include_empty else {})}
    candidates = [(0 if item.refused else endings[item.ends], item) for key, items in found.items() if key not in entries
                  for item in items if category(item.file) == 'production' and (item.refused or item.ends in endings)]
    candidates.sort(key=lambda pair: (pair[0], pair[1].file, pair[1].line, pair[1].key))
    lines = [f'  {item.file}:{item.line} {item.function} ({item.caught} -> {item.ends})' for _, item in candidates[:limit]]
    if len(candidates) > limit:
        lines.append(f'  +{len(candidates) - limit} more')
    return lines


def words(text) -> int:
    """Words separated by white space; two CJK characters count as one word."""
    cjk = len(CJK.findall(text))
    latin = [token for token in CJK.sub(' ', text).split() if re.search(r'\w', token)]
    return len(latin) + math.ceil(cjk / 2)


@dataclass(frozen=True)
class Entry:
    key: str
    count: int
    reason: str
    rule: object        # a legacy marker as stored, or (file, text)
    reviewed: str = ''  # a legacy entry's review: why it may stay (REVIEWED); '' when it was not reviewed

    @property
    def legacy(self):
        return self.rule in _LEGACY_RULE_MARKERS


def parse(text):
    """({key: Entry}, [Finding], {malformed key}, [section]) from the ledger's text: every malformed entry is a red
    finding; `section` names each of the REMOVED_SECTIONS the text still has, whose contents are not read."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return {}, [Finding(f"""Cannot read fallback ledger {LEDGER}: {error}""", ("correct this file's TOML syntax",))], None, []
    entries, red, malformed, sections = {}, [], set(), []
    for key, value in data.items():
        if key in REMOVED_SECTIONS:
            sections.append(key)
            continue
        if key.count(':') < 2 or not isinstance(value, dict):
            red.append(Finding(f"""Fallback ledger item {_quote(key)} is not an entry: the key must be "file:function:caught type" and the value a table""",
                               ('remove it, or write count, reason and rule below ["file:function:caught type"]',)))
            continue
        problems = [f"""unknown field {name}""" for name in sorted(set(value) - FIELDS - {REVIEWED})]
        problems += [f"""missing {name}""" for name in sorted(FIELDS - set(value))]
        count, reason, rule = value.get('count'), value.get('reason'), value.get('rule')
        legacy = rule in _LEGACY_RULE_MARKERS
        if 'count' in value and (type(count) is not int or count < 1):
            problems.append('count must be a positive integer')
        if 'reason' in value:
            if not isinstance(reason, str):
                problems.append('reason must be a string')
            elif reason.strip() in (PLACEHOLDER_REASON, _OLD_PLACEHOLDER_REASON):
                problems.append('reason is still a placeholder: explain what this handler does and why it may remain')
            elif words(reason) < MIN_WORDS:
                problems.append(f"""reason has {words(reason)} words; at least {MIN_WORDS} are required: explain what this handler does and why it may remain""")
        if 'rule' in value and not legacy:
            if (not isinstance(rule, dict) or set(rule) != {'file', 'text'}
                    or not all(isinstance(rule[name], str) and rule[name].strip() for name in ('file', 'text'))):
                problems.append('rule must be { file = "file", text = "an exact sentence that must occur in that file" }')
            else:
                rule = (rule['file'], rule['text'])
        reviewed = value.get(REVIEWED, '')
        if REVIEWED in value:
            if not legacy:
                problems.append(f'{REVIEWED} belongs to a legacy entry (rule = "{LEGACY_RULE}"); the reason and rule of a listed entry are its review')
            elif not isinstance(reviewed, str):
                problems.append(f'{REVIEWED} must be a string')
            elif reviewed.strip() in (LEGACY_REASON, PLACEHOLDER_REASON, _OLD_PLACEHOLDER_REASON):
                problems.append(f'{REVIEWED} repeats a text FlowGuard wrote: state why this handler may stay')
            elif words(reviewed) < MIN_WORDS:
                problems.append(f"""{REVIEWED} has {words(reviewed)} words; at least {MIN_WORDS} are required: state why this handler may stay""")
        if problems:
            red.append(Finding(f"""Fallback ledger entry {_quote(key)}: """ + '; '.join(problems),
                               ('correct this entry following the instructions at the start of ledger.toml',)))
            malformed.add(key)
            continue
        entries[key] = Entry(key, count, reason, rule, reviewed)
    return entries, red, malformed, sorted(sections)


def _sentence_problem(cfg, rule, texts):
    from .sources import document_path
    relative, sentence = rule
    if (relative, sentence) in ((PLACEHOLDER_RULE['file'], PLACEHOLDER_RULE['text']), _OLD_PLACEHOLDER_RULE):
        return 'rule is still a placeholder: name the file containing the written rule and quote an exact sentence'
    if relative not in texts:            # read as every project document is, UTF-16 with its BOM too (Z-6)
        _, target, _, problem = document_path(cfg.root, relative)
        if problem:
            return f'rule file {problem}'
        if target == path(cfg).resolve():
            return 'rule cannot refer to the ledger itself'
        if not target.is_file():
            return f"""rule file {relative} does not exist"""
        decoded, problem = document_text(relative, target.read_bytes())
        texts[relative] = (' '.join(decoded[0].split()) if decoded else ''), problem
    text, problem = texts[relative]
    if problem:
        return f'rule file {problem}'
    if ' '.join(sentence.split()) not in text:
        return f"""rule sentence {_quote(sentence)} is missing from {relative}"""
    return ''


def _owner_allowed(cfg, entry):
    """'' when `entry` is the broad handler the owner allowed (`OWNER_ALLOWED`) and its rule quotes words of the option
    they picked in that choice, from its offers file; else why it does not."""
    from flowguard.map.requests import offer_path
    from . import sources
    choice = OWNER_ALLOWED[entry.key]
    relative, sentence = entry.rule
    if relative != offer_path(choice).as_posix():
        return f'its rule must quote the options {choice} offered ({offer_path(choice).as_posix()}), where the owner picked it'
    holds, why = sources.catalog_authority(sources.parse(f'{choice} picked "{sentence}"', strict=True), cfg, None)
    return '' if holds else why


def _entry_lines(key, count, reason=PLACEHOLDER_REASON, rule=None):
    rule = PLACEHOLDER_RULE if rule is None else rule
    if rule in _LEGACY_RULE_MARKERS:
        rule = LEGACY_RULE
    shown = _quote(rule) if isinstance(rule, str) else '{ file = ' + _quote(rule['file']) + ', text = ' + _quote(rule['text']) + ' }'
    return ['[' + _quote(key) + ']', f'count = {count}', 'reason = ' + _quote(reason), 'rule = ' + shown]


def _where(items):
    lines = [str(item.line) for item in items]
    return items[0].file + ':' + ','.join(lines)


def _what(item):
    return {'except': f'except {item.caught}', 'suppress': item.caught, 'warning_filter': item.caught + '()',
            'finally': 'return/break/continue in finally', 'exit_method': '__exit__ returns a truthy value'}.get(item.kind, f'{item.kind} {item.caught}')


def _baseline_ledger(cfg, baseline):
    """(the ledger's bytes at the baseline commit or None, why that commit could not be read)."""
    if not baseline:
        return None, ''
    try:
        return git_blob(cfg.root, baseline, LEDGER), ''
    except MapError as error:
        # A baseline commit this clone cannot read vouches for nothing.
        return None, f'Cannot read baseline commit {baseline[:12]}: {error}'


@timed_step('ledger')
def absent(cfg, baseline) -> Result:
    """No ledger now: red for a proven deletion, unverified if the baseline could not be read."""
    before, reason = _baseline_ledger(cfg, baseline)
    if reason:
        return Result(present=False, grey=[reason])
    return Result(present=False) if before is None else removed(baseline)


def removed(baseline) -> Result:
    return Result(present=False, red=[Finding(
        f"""Fallback ledger {LEDGER} existed at the baseline but is now missing: deleting the ledger cannot clear a fallback failure""",
        (f"""restore it with git checkout {baseline[:12]} -- {LEDGER}, then correct the code or entries identified by red lines; if the ledger is intentionally retired, commit its removal and start a new task with python -m flowguard new-task""",))])


def _legacy_reference(cfg, notes, origins):
    """The first committed ledger or, before its first commit, the init receipt."""
    from flowguard.map.records import Unverifiable, first_committed_versions
    try:
        originals = first_committed_versions(cfg.root, LEDGER)
    except Unverifiable:
        return None, f'the history is shallow; the first commit of {LEDGER} is not known here (fetch-depth 0)'
    if originals:
        reference = {}
        for commit, raw in originals:
            entries, _, _, _ = parse(raw.decode('utf-8-sig'))
            for key, entry in entries.items():
                if entry.legacy:
                    reference[key] = max(reference.get(key, 0), entry.count)
                    origins.setdefault(key, []).append((commit, entry.count))
        commits = ', '.join(commit[:12] for commit, _ in originals)
        if len(originals) > 1:
            count = 'twice' if len(originals) == 2 else f'{len(originals)} times'
            notes.append(f'{LEDGER} was first added {count} ({commits}); legacy entries are compared with '
                         + ('both' if len(originals) == 2 else 'all'))
            return reference, f'the first commits of {LEDGER} ({commits}) record'
        return reference, f'the first commit of {LEDGER} ({commits}) records'
    record = cfg.cache / INIT_RECORD
    relative = f'.flowguard/cache/{INIT_RECORD}'
    if record.is_file():
        try:
            saved = json.loads(record.read_text(encoding='utf-8'))
        except json.JSONDecodeError as error:
            raise MapError(f'{relative}: the ledger init record cannot be read: {error}') from error
        return saved['legacy'], f'{relative} records'
    return None, f'{LEDGER} has no commit and {relative} is missing'


def _old_fallbacks(change, files):
    return _fallback_rows(row for file in change.baseline_paths() & files
                          for row in change.old_part(file, 'handlers') or () if row['non_raising'])


def _template(entry, key, *, legacy_review=False):
    if entry.legacy:
        reason = entry.reviewed if legacy_review and entry.reviewed else PLACEHOLDER_REASON
        return tuple(_entry_lines(key, entry.count, reason))
    return tuple(_entry_lines(key, entry.count, entry.reason, dict(zip(('file', 'text'), entry.rule))))


def _callback(function, callback):
    if not callback:
        return ''
    name, callee = callback
    return (f' (in the callback {callee} receives for const {name}; handlers in a callback count '
            f'for the enclosing named function {function})')


def _missing_callback(key, old, found, callback):
    """Keep the original callback's location, or explain a key registered under a callback variable."""
    file, function, caught = key.split(':', 2)
    if callback:
        return _callback(function, callback)
    if key in old:
        return _callback(function, old[key][0].callback)
    if language_for(file) not in ECMA:
        return ''
    matches = {(item.function, item.callback) for group in found.values() for item in group
               if item.file == file and item.caught == caught and item.callback and item.callback[0] == function}
    return _callback(*next(iter(matches))) if len(matches) == 1 else ''


def _bodies(items):
    return sorted(item.body for item in items)


def _rationale_change(entry, previous, problem):
    """The recorded words compared with the same task start as the handler body."""
    if previous is None:
        detail = f' {problem}.' if problem else ''
        return ('Its recorded rationale could not be compared with the task baseline.' + detail
                + ' Check that it describes the current handler.')
    fields = [('reason', entry.reason, previous.reason)]
    if entry.reviewed or previous.reviewed:
        fields.append(('review', entry.reviewed, previous.reviewed))
    changes = [name for name, current, old in fields if current != old]
    if changes:
        return f'Its recorded {" and ".join(changes)} also changed since task start. Check the rationale against the current handler.'
    names = ' and '.join(name for name, _, _ in fields)
    verb = 'is' if len(fields) == 1 else 'are'
    return f'Its recorded {names} {verb} unchanged since task start. Check the rationale against the current handler.'


def _entry_value(entry, field):
    value = getattr(entry, field)
    if field == 'rule' and not entry.legacy:
        return f'{value[0]}: {value[1]}'
    return str(value) if value else '(none)'


def _recorded_changes(entries, previous, invalid):
    for key, entry in sorted(entries.items()):
        if key in invalid:
            continue
        old = previous.get(key)
        if old is None:
            yield LedgerChange(key, 'entry added',
                               tuple(f'{label}: {_entry_value(entry, label)}' for label in ('reason', 'rule')))
            continue
        changes, detail = [], []
        if entry.count > old.count:
            changes.append(f'count +{entry.count - old.count}')
            detail.append(f'count: {old.count} to {entry.count}')
        for field in ('reason', 'rule', 'reviewed'):
            if getattr(old, field) != getattr(entry, field):
                label = 'review' if field == 'reviewed' else field
                changes.append(f'{label} changed')
                detail.extend((f'previous {label}: {_entry_value(old, field)}',
                               f'current {label}: {_entry_value(entry, field)}'))
        if changes:
            yield LedgerChange(key, 'entry changed (' + ', '.join(changes) + ')', tuple(detail))


def _weakened_handlers(entry, previous, old, current):
    """Pair the key's handlers in source order, using the reader's error-routing fact."""
    if (previous is None or previous.reason != entry.reason or previous.rule != entry.rule
            or len(old) != len(current) or len(current) != entry.count or _bodies(old) == _bodies(current)):
        return ()
    return tuple(after for before, after in zip(old, current)
                 if before.ends == 'handed' and after.ends != 'handed' and before.body != after.body)


def _paired_changes(change, entries, old, found, result):
    if change is None:
        return set()
    missing = {key: entries[key] for key in (old.keys() & entries.keys()) - found.keys()}
    added = [key for key in found.keys() - entries.keys() - old.keys() if found[key][0].file in change.files]
    options = {}
    for key, entry in missing.items():
        first = old[key][0]
        if len(old[key]) != entry.count:
            continue
        matching = []
        for candidate in added:
            items = found[candidate]
            target = items[0]
            if len(items) != entry.count or target.kind != first.kind:
                continue
            if (first.file, first.function) == (target.file, target.function) and target.caught != first.caught:
                if not target.refused:
                    matching.append((candidate, 'types'))
            elif first.caught == target.caught and all(_bodies(items)) and _bodies(items) == _bodies(old[key]):
                if target.refused:
                    if not entry.legacy or change.moves().get(first.node) != (target.node, True):
                        continue
                matching.append((candidate, 'move'))
        if len(matching) > 1:
            peer = change.moves().get(first.node)
            continuous = [match for match in matching if peer == (found[match[0]][0].node, True)]
            if len(continuous) == 1:
                matching = continuous
        options[key] = matching
    paired = set()
    ordered = sorted((key, *choices[0]) for key, choices in options.items() if len(choices) == 1)
    for key, candidate, kind in sorted(ordered, key=lambda row: row[2] == 'types'):
        if sum(any(other[0] == candidate for other in choices) for choices in options.values()) != 1:
            continue
        entry, item = entries[key], found[candidate][0]
        first = old[key][0]
        where = f'{first.file}:{first.function}'
        if kind == 'types':
            text = f'caught types of {where} changed from {first.caught} to {item.caught}'
            step = 'rename the key and check its reason again'
        elif item.refused:
            text = (f'legacy entry {_quote(key)} matches {candidate} (same count and handler body); '
                    'a broad handler is accepted only under the key ledger init recorded (R106)')
            step = f'keep it in {first.function}, catch named types and list them with their reason and rule, or let the error propagate'
        else:
            text = (f'moved: entry {_quote(key)} matches {candidate} (same caught type, count and handler body); '
                    'the ledger reads an entry only under its key')
            step = ('rename the key and supply its reason and rule' if entry.legacy
                    else 'rename the key and confirm its reason still applies; its rule can stay')
        template_key = f'{item.file}:{item.function}:<named types>' if item.refused else candidate
        result.red.append(Finding(text, _template(entry, template_key, legacy_review=bool(item.refused)), item.file, step))
        paired.update((key, candidate))
    return paired


def _legacy_member_key(item, members):
    """A handler's 5.x key, derived from the declarations that now name an object member or class field."""
    from ..structure.readers.ecma import named_scope
    names = item.function.split('.')
    for qual, start, lexical in members:
        width = len(qual)
        if names[:width] == qual:
            names[start:width] = [lexical] if lexical else []
    return f'{item.file}:{named_scope(".".join(names))}:{item.caught}'


def _member_migrations(graph, found):
    from ..structure.readers.ecma import named_scope
    from ..structure.store import unpack
    scopes, older = {}, {}
    for key, items in found.items():
        item = items[0]
        if item.language not in ECMA or '.' not in item.function:
            continue
        if item.file not in scopes:
            members = []
            for qual, facts in graph.con.execute("SELECT qual, raw FROM node WHERE file=? AND kind IN ('function','method')",
                                                (item.file,)):
                raw = unpack(facts) if facts else {}
                holder, member = raw.get('holder'), raw.get('member')
                if not holder or not member or raw.get('declaration_kind') not in (
                        'arrow_function', 'function_expression', 'generator_function'):
                    continue
                own = raw.get('name')
                if not (own == f'{holder}.{member}' or (raw.get('holder_kind') == 'class' and own == member)):
                    continue
                scope = raw.get('scope') or ''
                start = len(named_scope(scope).split('.')) if named_scope(scope) != '<module>' else 0
                members.append((named_scope(qual).split('.'), start, raw.get('lexical_name')))
            scopes[item.file] = sorted(members, key=lambda member: len(member[0]), reverse=True)
        prior = _legacy_member_key(item, scopes[item.file])
        if prior != key:
            older[key] = prior
    return older


def _old_member_groups(result, entries, found, older, excluded, old):
    """Recognize a complete old grouping. A real move from a current key still needs review."""
    groups = {}
    for key, prior in older.items():
        if prior in entries and key not in entries:
            groups.setdefault(prior, []).append(key)
    covered = set()
    for prior, members in groups.items():
        if prior in excluded or any(key in excluded or key not in found for key in members):
            continue
        count = entries[prior].count
        if len(old.get(prior, ())) == count:
            continue
        if count == len(found.get(prior, ())) + sum(len(found[key]) for key in members):
            result.sections.append(prior)
            covered.update((prior, *members))
    return covered


def _read_evaluation(data, inventory):
    for level in ('red', 'before', 'impacts'):
        data[level] = [Finding(**dict(finding, fix=tuple(finding['fix']))) for finding in data[level]]
    data['loosened'] = [LedgerChange(**dict(item, detail=tuple(item['detail']))) for item in data.get('loosened', ())]
    return Result(**data, legacy_inventory=inventory)


@timed_step('ledger')
def evaluate(cfg, graph, *, baseline=None, memo=True, inventory=False) -> Result:
    """Compare the ledger with the code. `baseline` is the task's baseline commit (None outside Git)."""
    ledger = path(cfg)
    if not ledger.is_file():
        return absent(cfg, baseline)
    text = ledger.read_text(encoding='utf-8-sig')
    entries, red, malformed, sections = parse(text)
    result = Result(present=True, entries=len(entries), legacy=sum(entry.legacy for entry in entries.values()),
                    reviewed=sum(bool(entry.reviewed) for entry in entries.values()), red=red, sections=sections)
    if malformed is None:
        return result                       # An unreadable ledger is compared with nothing until it is corrected.
    from collections import Counter
    from .owners import Change, _counted
    from . import cache as memo_cache
    from .deps import digest
    from .signals import FALLBACK_ROUTING, RECORD_CHANGES
    found, unread, raisers = _handler_projection(cfg, graph, memo=memo)
    result.fallbacks = sum(len(items) for items in found.values())
    covered, texts = _scope(cfg), {}
    legacy = [entry for entry in entries.values() if entry.legacy]
    if legacy:
        category = _file_category(cfg)
        counts = Counter(category(entry.key.partition(':')[0]) for entry in legacy)
        result.legacy_tests, result.legacy_archived = counts['test'], counts['archived']
        production = _production_entries(cfg, entries, category=category)
        result.production_legacy = _production_legacy([entry.key for entry in production if not entry.reviewed], found)
        if inventory:
            result.legacy_inventory = _legacy_items(production, found, unread)
    origins = {}
    recorded = cache(lambda: _legacy_reference(cfg, result.notes, origins))
    reference, provenance = recorded() if legacy else ({}, '')
    if reference is None:
        result.grey.append(f'{_counted(len(legacy), "legacy entry", "legacy entries")} '
                           f'{"is" if len(legacy) == 1 else "are"} unverified: {provenance}')
    before_bytes, missing_baseline = _baseline_ledger(cfg, baseline)
    if missing_baseline:
        result.notes.append(missing_baseline)
    change = Change(cfg, graph, baseline) if baseline and not missing_baseline else None
    generation = memo_cache.map_generation(graph) if memo else None
    version = graph.con.execute('PRAGMA data_version').fetchone()[0] if generation is not None else None
    evidence, verified_rules = None, {}
    if (generation is not None and not unread and not missing_baseline and reference is not None
            and not (change and change.baseline_paths()) and not OWNER_ALLOWED.keys() & entries.keys()
            and not any(items[0].refused and key in entries and not entries[key].legacy for key, items in found.items())):
        # In this lane, no old handler, rename or broad owner grant can keep changing the ledger decision.
        # Legacy provenance and every written rule this decision cites are still verified in this run.
        evidence = digest((generation, Path(__file__).read_bytes(), baseline, before_bytes, text,
                           cfg.ledger_paths, cfg.ledger_exclude, cfg.archives, reference, provenance, origins, result.notes,
                           found, raisers))
        saved = memo_cache.map_memo(graph, 'ledger_evaluation')
        if saved and saved['evidence'] == evidence and all(
                _sentence_problem(cfg, tuple(rule), texts) == expected for rule, expected in saved['rules']) \
                and graph.con.execute('PRAGMA data_version').fetchone()[0] == version:
            reused = _read_evaluation(saved['result'], result.legacy_inventory)
            reused.phase_seconds = {RECORD_CHANGES: 0.0, FALLBACK_ROUTING: 0.0}
            return reused
    files = {key.partition(':')[0] for key in entries.keys() | found.keys()}
    old = _old_fallbacks(change, files) if change is not None and entries else {}
    started = perf_counter()
    old_entries, old_problems, old_invalid = {}, [], set()
    rationale_problem = ''
    if legacy and before_bytes is not None:
        old_entries, old_problems, old_invalid, _ = parse(before_bytes.decode('utf-8-sig'))
    elif change is not None and before_bytes is not None:
        if before_bytes == text.encode('utf-8'):
            old_entries, old_invalid = entries, malformed
        else:
            decoded, rationale_problem = document_text(LEDGER, before_bytes)
            if decoded is not None:
                if decoded[2] == 'utf-8':
                    old_entries, problems, old_invalid, _ = parse(decoded[0])
                    if old_invalid is None:
                        rationale_problem = problems[0].text
                else:
                    rationale_problem = f'{LEDGER} at the task baseline uses an unsupported encoding ({decoded[2]})'
    if change is not None and change.baseline and old_invalid is not None and not rationale_problem:
        result.loosened.extend(_recorded_changes(entries, old_entries, old_invalid))
    result.phase_seconds[RECORD_CHANGES] = perf_counter() - started
    # A newly moved catch does not acquire the old enclosing function's allowance.
    # A real 5.x split already has the member in the original source.
    older = {key: prior for key, prior in _member_migrations(graph, found).items()
             if prior not in old or key in old}

    @cache
    def original_change(commit):
        return change if change and commit == change.baseline else Change(cfg, graph, commit)

    @cache
    def original_handlers(commit, file):
        return _fallback_rows(row for row in original_change(commit).old_part(file, 'handlers') or ()
                              if row['non_raising'])

    @cache
    def reference_key(key):
        if key not in older or reference is not None and key in reference:
            return key
        prior = older[key]
        # Consult the original source only for ambiguous member keys. A top-level
        # catch does not become a historical member by committing its move.
        versions = origins.get(prior, ())
        if versions:
            for commit, count in versions:
                original = original_handlers(commit, key.partition(':')[0])
                if key in original or len(original.get(prior, ())) != count:
                    return prior
            return key
        return prior

    # An original 5.x group can be split once. After that each registered
    # member has its own limit, even if the original group total stays flat.
    def task_key(key):
        return key if key in old_entries else reference_key(key)

    totals, task_totals, baseline_totals = Counter(), Counter(), Counter()
    for entry in legacy:
        totals[reference_key(entry.key)] += entry.count
        task_totals[task_key(entry.key)] += entry.count
    for entry in old_entries.values():
        if entry.legacy:
            baseline_totals[entry.key] += entry.count
    original_baseline = Counter()
    for key, count in baseline_totals.items():
        original_baseline[reference_key(key)] += count
    beyond_first = {key for key, count in totals.items() if reference is not None and count > reference.get(key, 0)}
    beyond_baseline = ({key for key, count in task_totals.items() if count > baseline_totals[key]}
                       if before_bytes is not None and not old_problems else set())
    overfull = {entry.key for entry in legacy
                if reference_key(entry.key) in beyond_first or task_key(entry.key) in beyond_baseline}
    complete = {key: items for key, items in found.items() if items[0].file not in unread}
    split = _old_member_groups(result, entries, complete, older, overfull | malformed, old)
    paired = _paired_changes(change, {key: entry for key, entry in entries.items()
                                     if key not in split and key.partition(':')[0] not in unread}, old,
                             {key: items for key, items in complete.items() if key not in split}, result)
    reported = set()
    absent_from_partial = set()
    changed_handlers = []
    for key in sorted((set(found) | set(entries)) - malformed - paired - split):
        items, entry = found.get(key, []), entries.get(key)
        file = key.partition(':')[0]
        listed = entry.count if entry else 0
        if key in overfull:
            group = reference_key(key)
            historic = original_baseline[group] >= totals[group]
            original = group in beyond_first and not (historic and task_key(key) in beyond_baseline)
            prior = group if original else task_key(key)
            if (original, prior) not in reported:
                claimed = totals[prior] if original else task_totals[prior]
                previous = f' (5.x\'s {_quote(prior)} included)' if claimed != listed or prior != key else ''
                if original:
                    heading = 'Only ledger init may record legacy entries'
                    authority = f'{provenance} {reference.get(prior, 0)}'
                    destination = result.before if historic else result.red
                else:
                    heading = 'Legacy count grew'
                    start = ('the Git index baseline' if change.baseline == ':' else
                             f'the task baseline ({change.baseline[:12]})')
                    authority = f'{start} records {baseline_totals[prior]}'
                    destination = result.red
                destination.append(Finding(
                    f'{heading}: {_quote(key)} claims {_counted(claimed, "legacy handler")}{previous}; {authority}',
                    ('legacy entries cannot increase: supply the real reason and rule'
                     + ('' if not items or not items[0].refused else '; this form cannot be registered; fix the code'),), file))
                reported.add((original, prior))
            continue
        if not items:
            if file in unread:
                result.unverified_source(file, key, unread[file])
                absent_from_partial.add(file)
            elif not covered(file):
                result.red.append(Finding(f"""File for fallback ledger entry {_quote(key)} is outside the ledger scan scope""",
                                          ('remove this entry or correct [tool.flowguard.ledger] paths/exclude',)))
            else:
                names, callback = raisers.get(key, ((), ())) if listed == 1 else ((), ())
                removed = change is not None and key in old and change.old_part(file, 'parse_error') == ''
                heading = 'Code disappeared' if removed else 'Ledger entry has no matching fallback'
                absence = 'none remain in the code' if removed else 'no matching handler was found in the current code'
                why = (f'{key}: its handler always raises through ' + ', '.join(names) if names else
                       f'ledger entry {_quote(key)} records {_counted(listed, "handler")}, but {absence}')
                where = _missing_callback(key, old if removed else {}, found, callback)
                result.red.append(Finding(f'{heading}: {why}{where}',
                                          ('remove this entry from .flowguard/ledger.toml',), file,
                                          'remove the entry' if names else ''))
            continue
        first = items[0]
        allowed = '' if entry and not entry.legacy and key in OWNER_ALLOWED and first.kind == 'except' else None
        if allowed is not None:
            allowed = _owner_allowed(cfg, entry)
        if first.refused and allowed != '' and not (entry and entry.legacy and len(items) <= listed):
            red = f"""Form cannot be registered: {_where(items)} {_what(first)} ({key}): {first.refused}"""
            if allowed:
                red += f'; the owner allowed this handler (OWNER_ALLOWED), but {allowed}'
            elif entry and not entry.legacy:
                red += '; a ledger entry cannot clear this failure'
            fix = [FIXES[first.kind] + ('; then remove this ledger entry' if entry else '')]
            if entry and not entry.legacy and len(items) <= (recorded()[0] or {}).get(key, 0):
                fix.append(f'or, since ledger init recorded it, keep rule = "{LEGACY_RULE}" and state the review in {REVIEWED} = "why it may stay"')
            result.red.append(Finding(red, tuple(fix)))
            continue
        if entry and not entry.legacy:
            problem = _sentence_problem(cfg, entry.rule, texts)
            verified_rules[entry.rule] = problem
            if problem:
                result.red.append(Finding(f"""Fallback ledger entry {_quote(key)}: {problem}""",
                                          ('quote an exact written rule that occurs in that file',)))
        if entry and key in old and len(items) == len(old[key]) == listed and _bodies(items) != _bodies(old[key]):
            reason = _rationale_change(entry, old_entries.get(key), rationale_problem)
            result.impacts.append(Finding(f'{key} handler body changed since task start. {reason}', file=file, key=key))
            if file not in unread:
                changed_handlers.append((entry, old_entries.get(key), old[key], items))
        if len(items) > listed:
            if not entry:
                text = f"""New unregistered fallback: {_where(items)} {_what(first)} can end without raising"""
            elif entry.legacy:
                text = f"""New fallback: {_where(items)} {_what(first)} now has {len(items)} handlers; the legacy entry records only {listed}"""
            else:
                text = f"""More fallbacks: {_where(items)} {_what(first)} now has {len(items)} handlers; the ledger records {listed}"""
            fix = ['to retain this handler, in .flowguard/ledger.toml ' + ('write this entry (replace the old entry):' if entry else 'add:'),
                   *_entry_lines(key, len(items),
                                 rule=None if not entry or entry.legacy else dict(file=entry.rule[0], text=entry.rule[1]),
                                 reason=PLACEHOLDER_REASON if not entry or entry.legacy else entry.reason),
                   'otherwise change the code to let the error propagate']
            callback = next((item.callback for item in items if item.callback), ())
            result.red.append(Finding(text + _callback(first.function, callback), tuple(fix), file))
        elif len(items) < listed:
            if file in unread:
                result.unverified_source(file, key, unread[file])
            else:
                result.red.append(Finding(f"""Fewer fallbacks: {_quote(key)} records {_counted(listed, "handler")}, but only {len(items)} {"remains" if len(items) == 1 else "remain"} ({_where(items)})""",
                                          (f"""change this entry to count = {len(items)}""",)))
    started = perf_counter()
    for entry, previous, past, current in changed_handlers:
        for item in _weakened_handlers(entry, previous, past, current):
            result.loosened.append(LedgerChange(item.key, 'handler no longer passes on the error',
                                                (f'current handler ending: {item.ends}',), item.line))
    result.phase_seconds[FALLBACK_ROUTING] = perf_counter() - started
    observed_files = {items[0].file for items in found.values()}
    for file, reason in sorted(unread.items()):
        if file not in absent_from_partial or file in observed_files:
            result.unverified_source(file, file, reason)
    if evidence is not None and ledger.is_file() and ledger.read_text(encoding='utf-8-sig') == text:
        saved = asdict(result)
        del saved['legacy_inventory'], saved['phase_seconds']
        memo_cache.save_ledger_evaluation(graph, generation, version, evidence, saved, list(verified_rules.items()))
    return result


def lines(result) -> list[str]:
    """The red findings in full, each followed by its next step, which can be copied as written; then each section 5.0
    removed (`section_removed`)."""
    out = [*result.notes]
    for level, findings in (('red', result.red), ('before', result.before), ('impact', result.impacts)):
        for finding in findings:
            out.append(f'{level}: {finding.text}' + (f' -> {finding.step}' if finding.step else ''))
            out.extend('    ' + line for line in finding.fix)
    for name in result.sections:
        subject, what, step = section_removed(name)
        out.append(f'red: {subject}: {what} -> {step}')
    return out


def summary(result) -> str:
    """The ledger's count line; `N of them reviewed` once a legacy entry says it was reviewed (`reviewed`)."""
    from .owners import _counted
    reviewed = f', {result.reviewed} of them reviewed' if result.reviewed else ''
    split = ''
    if result.legacy_tests or result.legacy_archived:
        production = result.legacy - result.legacy_tests - result.legacy_archived
        split = f': {production} in production, {result.legacy_tests} in tests'
        if result.legacy_archived:
            split += f', {result.legacy_archived} archived'
    before = f', {len(result.before)} before' if result.before else ''
    impact = f', {len(result.impacts)} impact' if result.impacts else ''
    return (f"FlowGuard fallback ledger: {_counted(result.entries, 'entry', 'entries')} ({result.legacy} legacy{split}{reviewed}), "
            f"{_counted(result.fallbacks, 'code handler')}; {len(result.red) + len(result.sections)} red{before}{impact}, "
            f"{len(result.grey)} unverified")


def loosened_lines(result):
    """Each changed record or affected handler, for both the compact and full views."""
    from .signals import LOOSENED_STEP, Line, ascii_text

    lines = []
    for item in result.loosened:
        file = item.key.partition(':')[0]
        place = f'{file}:{item.line}' if item.line else ''
        text = f'ledger: {item.key} {item.text}' + (f' at {place}' if place else '')
        lines.append(Line('loosened', f'loosened:ledger:{item.key}', place, ascii_text(text), LOOSENED_STEP,
                          (place, LEDGER) if place else (file, LEDGER), tuple(map(ascii_text, item.detail))))
    return lines


def extra_lines(result):
    """Non-red ledger findings shared by standalone checks and pytest."""
    from dataclasses import replace
    from .signals import Line, ascii_text, not_compared
    unchecked = {}
    for note in result.grey:
        unchecked.setdefault(result.unchecked_files.get(note, ''), []).append(ascii_text(note))
    impacts = {item.key: item.text for item in result.impacts if item.key}
    folded = set()
    lines = []
    for item, line in zip(result.loosened, loosened_lines(result), strict=True):
        if item.key in impacts and item.key not in folded:
            line = replace(line, detail=(*line.detail, ascii_text(impacts[item.key])))
            folded.add(item.key)
        lines.append(line)
    lines.extend(Line('impact', f'ledger:{item.text}', '', f'ledger: {ascii_text(item.text)}', '', (item.file,))
                 for item in result.impacts if item.key not in folded)
    review = "FlowGuard could not read this file's handlers: review its exceptional paths by reading the code"
    lines.extend(replace(not_compared(f'ledger {file}', reasons, places=(file, LEDGER), needs_review=True), step=review)
                 if file else not_compared('ledger', reasons, places=(LEDGER,)) for file, reasons in unchecked.items())
    return lines


def _overlapping_lists(tree, found):
    """Literal per-handler counts shared with this scan. Relative keys must identify a unique handler."""
    from flowguard.map.common import literal_value
    for stmt in tree.body:
        match stmt:
            case ast.Assign([ast.Name(name)], ast.Dict(keys, values)) | ast.AnnAssign(ast.Name(name), _, ast.Dict(keys, values)):
                pass
            case _:
                continue
        for key, value in zip(keys, values, strict=True):
            parts = literal_value(key)
            if isinstance(parts, tuple) and len(parts) == 3 and all(isinstance(p, str) for p in parts):
                suffix = '/' + ':'.join(parts)
                matches = [k for k in found if ('/' + k).endswith(suffix)]
                parts = matches[0] if len(matches) == 1 else None
            if not isinstance(parts, str) or parts not in found or not OWN_LIST_KEY.fullmatch(repr(parts)):
                continue
            if isinstance(value, ast.Tuple) and value.elts:
                value = value.elts[0]
            if isinstance(value, ast.Call):
                value = next((kw.value for kw in value.keywords if kw.arg == 'count'), None)
            count = literal_value(value)
            if type(count) is int and count == len(found[parts]):
                yield name
                break


def _counter_helpers(tree, uses):
    """Require a Counter reading the helper's input. Counting the declared list alone is insufficient."""
    sites = {(r['line'], r['text']) for r in uses if r['resolved'] == 'collections.Counter' and not r.get('read')}
    if not sites:
        return
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or not fn.args.args:
            continue
        for call in ast.walk(fn):
            if not isinstance(call, ast.Call) or not call.args or (call.lineno, ast.unparse(call.func)) not in sites:
                continue
            if any(isinstance(n, ast.Name) and n.id == fn.args.args[0].arg for n in ast.walk(call.args[0])):
                yield fn.name
                break


def _checks_counts(tree, calls, lists, counters):
    """Match an equality against an inventory, directly or through a local counting function."""
    from flowguard.structure.extract import own_nodes

    def resolved(call):
        return calls.get((call.lineno, ast.unparse(call.func))) if isinstance(call, ast.Call) else None

    def scan(loop, body):
        match loop.target, loop.iter:
            case ast.Name(row), ast.Call(ast.Attribute(ast.Name(name), 'handlers')) if names.get(name) == 'map':
                fields = {n.slice.value for n in ast.walk(body) if isinstance(n, ast.Subscript)
                          and isinstance(n.value, ast.Name) and n.value.id == row and isinstance(n.slice, ast.Constant)}
                return {'file', 'node', 'type', 'non_raising'} <= fields
        return False

    def source(expr):
        match expr:
            case ast.Name(name):
                return names.get(name)
            case ast.Call() if resolved(expr) == 'flowguard.structure.build':
                return 'map'
            case ast.Call(args=[ast.Name(name)]) if resolved(expr) in counters and names.get(name) == 'map':
                return 'counts'
            case ast.Call(ast.Name(helper)):
                return ('call', helper)
            case ast.ListComp(generators=[loop]) if scan(loop, expr):
                return 'keys'
            case ast.JoinedStr() if any(isinstance(n, ast.Name) and names.get(n.id) == 'row' for n in ast.walk(expr)):
                return 'key'
            case ast.DictComp(ast.Name(key), ast.Call(ast.Attribute(ast.Name(keys), 'count'), [ast.Name(arg)])):
                if key == arg and names.get(keys) == 'keys':
                    return 'counts'
            case ast.DictComp(generators=[ast.comprehension(_, ast.Call(ast.Attribute(ast.Name(name), 'items')))]):
                if names.get(name) == 'inventory':
                    return 'inventory'

    producers, compared = {'counts'}, set()
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        names = dict.fromkeys(lists, 'inventory')
        for node in own_nodes(fn.body):
            match node:
                case ast.withitem(ast.Call(args=[call]) as cm, ast.Name(name)) if resolved(cm) == 'contextlib.closing':
                    names[name] = source(call)
                case ast.Assign([ast.Name(name)], value) | ast.AnnAssign(ast.Name(name), _, value):
                    names[name] = source(value)
                case ast.For() if scan(node, node):
                    names[node.target.id] = 'row'
                case ast.Assign([ast.Subscript(ast.Name(name), ast.Name(key))], value):
                    if names.get(key) == 'key' and ast.unparse(value) == f'{name}.get({key}, 0) + 1':
                        names[name] = 'counts'
                case ast.Return(value) if source(value) == 'counts':
                    producers.add(('call', fn.name))
                case ast.Assert(ast.Compare(left, [ast.Eq()], [right])):
                    for side in (left, right):
                        if resolved(side) in counters and len(side.args) == 2 and source(side.args[1]) == 'inventory':
                            return True
                    sides = {source(left), source(right)}
                    if 'inventory' in sides:
                        compared.update(sides)
    return not producers.isdisjoint(compared)


def own_list_tests(cfg, graph, found=None):
    """Check the scanner's module and tests importing a matching inventory from it."""
    if found is None:
        found, _ = fallbacks(cfg, graph)
    rows = graph.calls(include_reads=True, language='python')
    by_file = {}
    for row in rows:
        by_file.setdefault(row['file'], []).append(row)
    own = []
    for file, uses in sorted(by_file.items()):
        legacy = any(r['resolved'] == 'ast.ExceptHandler' for r in uses)
        if not legacy and not any(r['text'].endswith('.handlers') for r in uses):
            continue
        source = read_source(cfg.root / file)
        if legacy and OWN_LIST_KEY.search(source):
            own.append(file)
            continue
        tree = ast.parse(source)
        lists = set(_overlapping_lists(tree, found))
        if not lists:
            continue
        module = uses[0]['node'].partition(':')[0]
        counters = set(_counter_helpers(tree, uses))
        imports = {module + '.' + name for name in lists}
        clients = {r['file'] for r in rows if r['resolved'] in imports}
        for client in clients | {file}:
            calls = {(r['line'], r['text']): r['resolved'] for r in by_file[client] if not r.get('read')}
            if client == file:
                test, names = tree, lists
                helpers = counters if any(r['resolved'] == 'ast.Try' for r in uses) else set()
            else:
                test = ast.parse(read_source(cfg.root / client))
                names = {r['text'] for r in by_file[client] if r['resolved'] in imports}
                helpers = {module + '.' + name for name in counters}
            if _checks_counts(test, calls, names, helpers):
                own.append(file)
                break
    return own


def render_ledger(found) -> str:
    out = [HEADER]
    for key in sorted(found):
        out.append('\n'.join(_entry_lines(key, len(found[key]), reason=LEGACY_REASON, rule=LEGACY_RULE)) + '\n')
    return '\n'.join(out)


def init(cfg, graph):
    """Record every existing fallback as legacy; refuse a second ledger or a second handler list."""
    ledger = path(cfg)
    if ledger.exists():
        raise ValueError(f'{LEDGER} already exists; edit its entries instead of starting it again')
    found, unread = fallbacks(cfg, graph)
    own = own_list_tests(cfg, graph, found)
    if own:
        raise ValueError(f'this project already keeps its own handler list in {", ".join(own)}; '
                         'a second list can duplicate entries even when the scope differs. Choose one list for '
                         'the shared handlers and review the remaining scope before migrating. No ledger was created.')
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(render_ledger(found), encoding='utf-8', newline='\n')
    cfg.cache.mkdir(parents=True, exist_ok=True)
    (cfg.cache / INIT_RECORD).write_text(json.dumps(dict(legacy={key: len(items) for key, items in found.items()}),
                                                    ensure_ascii=False, sort_keys=True), encoding='utf-8')
    refused = sum(1 for items in found.values() if items[0].refused)
    from .owners import _counted
    report = [f"""FlowGuard fallback ledger created: {LEDGER}, {_counted(len(found), "legacy entry", "legacy entries")}, {_counted(sum(map(len, found.values())), "handler")} ({_counted(refused, "form")} cannot be newly registered). New handlers, changed counts and missing code will fail pytest; commit this file."""]
    if preview := fallback_preview(cfg, graph, found, limit=5):
        report += ['Existing production fallbacks are recorded at this baseline and do not fail current tests:', *preview]
    report += [f"""Unverified: {file}: {reason}""" for file, reason in sorted(unread.items())]
    return report
