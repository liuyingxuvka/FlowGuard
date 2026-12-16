"""The archive backs a source; it does not prove that the interpretation is correct."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field, replace
import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
from time import perf_counter
import tomllib

from .api import IntentError
from flowguard.map.requests import (REQUEST_DIR, RETIRED_DIR, added_requests, added_since, exact_quote, offer_path,
                                    quote_matches, read_offer_bytes, read_request_bytes, request_states, requests_elsewhere,
                                    RETIRE_UNVERIFIED, sidecar_fields, uncertain_retirement)
from flowguard.map.common import (content_digest, decode_text, document_text, git_blob, git_common_directory, git_head,
                                  git_run, normalize_newlines, sha256_bytes)
from flowguard.structure.readers.registry import RETIRED_SOURCE_REASON, RETIRED_SOURCE_STEP, retired_source


@dataclass
class Source:
    kind: str                   # owner, doc, assumed, lesson; request (`R74 "words"`); picked (`R106 picked "words"`,
                                # words of an option the owner picked among those the agent offered); rule (`rule.<id>`)
    text: str
    rids: tuple = ()
    path: str = ''
    quote: str = ''
    line: int = 0
    rule: str = ''              # the id `rule.<id>` names
    strict: bool = False        # its words are compared exactly (`exact_quote`), never whitespace-folded or elided


CATALOG_ID = r'[A-Za-z0-9][A-Za-z0-9_-]*'          # the id of `[rule.<id>]` and `[known.<id>]`: a TOML bare key
RULE_FORM = re.compile(r'rule\.(' + CATALOG_ID + ')')
REQUEST_FORM = re.compile(r'([A-Za-z][A-Za-z0-9_-]*) "(.*)"', re.S)
CHOICE_FORM = re.compile(r'([A-Za-z][A-Za-z0-9_-]*) picked "(.*)"', re.S)
DOC_FORM = re.compile(r'doc (\S+) "(.*)"', re.S)
CHOICE_NOTE = "the agent's option, the owner's pick"     # how a line names words of a picked option
CHOICES_NOTE = "the agent's options, the owner's picks"  # the same of two picks
PICKED_START = re.compile(r'([A-Za-z][A-Za-z0-9_-]*) picked ')     # a source meant as the picked form


def _canonical(text):
    """The source form of rules.toml and known.toml (design 4.4), or None: `R74 "words"`, `R106 picked "words"` (words
    of the option the owner picked in the choice R106) or `doc PATH "words"`, the words between the first `"` and the
    last one, read as they are written (no escapes)."""
    document = DOC_FORM.fullmatch(text)
    if document:
        return Source('doc', text, path=document[1], quote=document[2], strict=True)
    choice = CHOICE_FORM.fullmatch(text)
    if choice and choice[1] != 'doc':
        return Source('picked', text, (choice[1],), quote=choice[2], strict=True)
    request = REQUEST_FORM.fullmatch(text)
    if request and request[1] != 'doc':
        return Source('request', text, (request[1],), quote=request[2], strict=True)
    return None


def _pick(source):
    """How a line names the words of a picked source: `R106 picked "words"`."""
    return f'{source.rids[0]} picked "{source.quote}"'


def source_text(source, cfg, archive=None):
    """The words a line prints for a source: its quote, or its text when it has none. Words of an option the owner
    picked are printed as what they are, the agent's option and the owner's pick, while the source holds
    (`catalog_authority`); one that does not hold is printed as the rule writes it, never as their pick, and its red
    says why (R105)."""
    if source.kind == 'picked':
        if catalog_authority(source, cfg, archive)[0]:
            return f'owner {_pick(source)} ({CHOICE_NOTE})'
        return source.text
    return source.quote or source.text


SOURCE_WORDS = ('doc', 'owner', 'rule', 'assumed', 'lesson')     # the words that begin a source form, never a request id


def _unquoted_pick(text):
    """What a refusal of a source written as the picked form (`R1 picked ...`, its head a request id) says (after
    `source` or the source itself), or None when it says no more than the list of every form: where the option's
    words go when the text after `R1 picked ` does not start with words between double quotes, and the text after
    their closing double quote when there is some. Any other text that is no picked form (more white space after
    `picked`, a head such as `owner` or `doc`) gets the list, which names the picked form."""
    start = PICKED_START.match(text)
    if start is None or start[1] in SOURCE_WORDS:
        return None
    rest = text[start.end():]
    if rest[:1].isspace():
        return None
    if not rest.startswith('"') or rest.count('"') == 1:
        return f'names a pick: the option\'s words go between double quotes, {start[1]} picked "exact words"'
    after = rest[rest.rindex('"') + 1:]
    return f'names a pick with text after the closing double quote of its words: {after!r}' if after else None


def parse(text, strict=False):
    """The source of an intent declaration, or with `strict` one of rules.toml or known.toml (only `R74 "words"`,
    `R106 picked "words"` and `doc PATH "words"`, compared exactly). An intent declaration may also cite a rule of
    rules.toml (`rule.<id>`, its source checked strictly), the request form or the picked form; its older forms (`owner R1`, `doc PATH "words"` read as shell words,
    `assumed:`, `lesson:`) keep their whitespace-folding comparison."""
    if strict:
        if RULE_FORM.fullmatch(text):
            raise IntentError('a rules.toml or known.toml source quotes the owner\'s words or a document, not another '
                              'entry: R<id> "exact words", R<id> picked "exact words" or doc PATH "exact words"')
        source = _canonical(text)
        if source is None:
            unquoted = _unquoted_pick(text)
            raise IntentError(f'source {unquoted}' if unquoted else 'source is R<id> "exact words" (a stored request), '
                              'R<id> picked "exact words" (an option the owner picked) or doc PATH "exact words" (a '
                              'document of authority_docs)')
        return source
    match = re.fullmatch(r'owner\s+([A-Za-z][A-Za-z0-9_-]*)(?::\s*(.*))?', text.strip(), re.S)
    if match:
        return Source('owner', text, (match[1],))
    cited = RULE_FORM.fullmatch(text.strip())
    if cited:
        return Source('rule', text, rule=cited[1], strict=True)
    if text.startswith('doc '):
        try:
            parts = shlex.split(text)
        except ValueError as error:
            raise IntentError(f'invalid doc source: {error}') from error
        if len(parts) == 3 and parts[2].strip():
            path, colon, line = parts[1].rpartition(':')
            return Source('doc', text, path=path if colon and line.isdigit() else parts[1],
                          quote=parts[2], line=int(line) if colon and line.isdigit() else 0)
        raise IntentError('doc source needs its words: doc PATH "quoted words"; a line number alone can drift')
    for kind in ('assumed', 'lesson'):
        if text.startswith(kind + ':'):
            return Source(kind, text, tuple(re.findall(r'\bR\d+[A-Za-z0-9_-]*\b', text)))
    choice = CHOICE_FORM.fullmatch(text)
    if choice:
        return Source('picked', text, (choice[1],), quote=choice[2], strict=True)
    request = REQUEST_FORM.fullmatch(text)
    if request:
        return Source('request', text, (request[1],), quote=request[2], strict=True)
    unquoted = _unquoted_pick(text)
    raise IntentError(f'source {unquoted}' if unquoted else 'source needs rule.<id> (a rule of .flowguard/rules.toml), '
                      'R<id> "exact words", R<id> picked "exact words", owner R-id, doc PATH "quoted words", assumed: or '
                      'lesson:')


class Archive:
    """Stored owner words, each request checked when a source first cites it: a session pays for the
    requests its rules cite, not for every stored request."""
    def __init__(self, root):
        self.root = Path(root)
        self.present = (self.root / '.flowguard/requests').is_dir()
        self.rows = {}
        self._elsewhere = None

    def read(self, rids):
        """Check the stored requests of `rids` not read yet, with one listing of the archive for all of them
        (`request_states`)."""
        unread = [rid for rid in dict.fromkeys(rids) if rid not in self.rows]
        if self.present and unread:
            self.rows.update(request_states(self.root, unread))

    def row(self, rid):
        """`request_state` of one stored request (None when none is stored), read once."""
        self.read([rid])
        return self.rows.get(rid)

    def missing_here(self, rid):
        """A source missing in the current checkout may have a first-written original in another."""
        if self._elsewhere is None:
            self._elsewhere = requests_elsewhere(self.root)
        places = self._elsewhere.get(rid, ())
        if places:
            where = ', '.join(f'{path} ({"committed there" if committed else "not committed there"})'
                              for path, committed in places)
            return f'{rid} is stored in {where} and not in this checkout', 'bring the existing request into this checkout'
        return None

    def status(self, rid, quote=None):
        """(valid, reason) of the stored request `rid` cited by the intent form `owner R1`, with its `quote` compared
        to the stored bytes as every source reads them (`_legacy_match`: UTF-8, or UTF-16 by its byte order mark);
        bytes that are no such text do not hold, the reason naming the file and the decoder's text (`_unreadable`)."""
        item = self.row(rid)
        if item is None:
            if elsewhere := self.missing_here(rid):
                return False, ' -> '.join(elsewhere)
            return False, f'{rid} missing -> req add the actual owner words'
        if item.get('invalid') or item.get('edited') or item.get('unverified'):
            return False, f'{rid} bytes unverified -> restore the stored original'
        if item.get('retired') or item.get('superseded_by'):
            return False, f'{rid} is no longer current -> cite the current request'
        if quote is not None and item['reply'] == 'selected':
            return False, f'{rid}\'s answer was selected, not written by the owner -> {SELECTED_STEP.format(rid=rid)}'
        if quote is not None:
            raw = read_request_bytes(self.root, rid)
            if unreadable := _unreadable(rid, raw, item['kind'] == 'choice'):
                return False, ' -> '.join(unreadable)
            if not _legacy_match(raw, quote):
                return False, f'{rid} quote gone -> quote the actual stored words'
        return True, f'owner {rid}'


SELECTED_STEP = 'quote the option: {rid} picked "words"'     # a selected reply holds the option, not the owner's words
STORE_STEP = "store the owner's words with python -m flowguard req add - --id {rid}"   # a request not stored
# A pick not stored: a plain request under its id would close the choice route there (the archive is write-once).
CHOICE_STEP = ('store their reply with the options you offered: python -m flowguard req add REPLY --id {rid} --offer FILE '
               '--picked "TEXT"')
# A record whose bytes are no text FlowGuard reads (an older `req add` stored any bytes): the archive keeps them
# (written once) and FlowGuard cannot know which encoding they were meant in, so the route is their original message
# stored again, which supersedes it. The block keeps the fact whole beside such a step (`signals._cap`).
REREAD_STEP = ('store their original message again as UTF-8 text: python -m flowguard req add FILE --id R<n> '
               '--supersedes {rid}')
# Of a choice, the options are the agent's (R105); `as text` keeps the line within the block's WIDTH for a short rule
# name, so its cut keeps `is no UTF-8 or UTF-16 text` (`req add` takes UTF-8, or UTF-16 with a byte order mark).
REREAD_CHOICE_STEP = ('store their reply and the options you offered as text: python -m flowguard req add REPLY '
                      '--id R<n> --offer FILE --picked "TEXT" --supersedes {rid}')


def _unreadable(rid, raw, choice, path=None):
    """(what is wrong, the step) of stored bytes of the record `rid` that a source reads (its request or reply, or with
    `path` a choice's offer) when they are no UTF-8 or UTF-16 text, read by the one decoder of the archive's checks
    (`document_text`): `R1: .flowguard/requests/R1.md is no UTF-8 or UTF-16 text: <the decoder's text>`, the source's
    problem as any other of a stored record, never an error of the rule's test; None when they are text."""
    problem = document_text((REQUEST_DIR / (rid + '.md')).as_posix() if path is None else path, raw)[1]
    if not problem:
        return None
    return f'{rid}: {problem}', (REREAD_CHOICE_STEP if choice else REREAD_STEP).format(rid=rid)


def unreadable_reason(reasons):
    """The first of `reasons` (`what -> step`, a result's grey reasons) that is a cited record's bytes being no text
    (`_unreadable`: its step stores their words again), or None: check --all gives a rule grey for it that step
    (`cli._owner_rules_unverified`), as no restored observability makes such bytes readable."""
    steps = tuple(step.format(rid='') for step in (REREAD_STEP, REREAD_CHOICE_STEP))
    return next((reason for reason in reasons if reason.rpartition(' -> ')[2].startswith(steps)), None)


_ARCHIVES = {}      # resolved root -> (what its request files are, the Archive read from them)


def shared_archive(root):
    """The Archive of `root` for this process, shared by the engine, the static findings, the dependency digests
    and show, so one run checks each cited request once; a fresh one once a file under .flowguard/requests was
    added, removed or rewritten (a request stored, retired or edited, its .gitattributes changed)."""
    root = Path(root).resolve()
    directory = root / REQUEST_DIR
    stamp = tuple(sorted((path.relative_to(directory).as_posix(), status.st_size, status.st_mtime_ns)
                         for path in directory.rglob('*') for status in [path.lstat()])) if directory.is_dir() else ()
    held = _ARCHIVES.get(root)
    if held is None or held[0] != stamp:
        held = _ARCHIVES[root] = (stamp, Archive(root))
    return held[1]


UNREADABLE_STEP = 'save it as UTF-8, or as UTF-16 with its byte order mark'     # a document `document_text` cannot read


# flowguard: same SOURCE_AUTHORITY(src: source, cfg: config, archive: archive, quote: words) -> answer: tuple[bool, str] calibrated_by=tests/test_anchor_self_rules.py::test_authority_anchor_case[EXACT]
def authority(src: Source, cfg: object, archive: object, quote: str | None = None) -> tuple[bool, str]:
    if src.strict:
        return catalog_authority(src, cfg, archive)
    if src.kind == 'owner':
        return archive.status(src.rids[0], quote)
    if src.kind == 'doc':
        if not any(fnmatch.fnmatch(src.path, pattern) for pattern in cfg.authority_docs):
            return False, f'doc {src.path} not listed -> list the agreed authority_docs'
        path = (cfg.root / src.path).resolve()
        if not path.is_relative_to(cfg.root) or not path.is_file():
            return False, f'doc {src.path} gone -> restore or update its source'
        decoded, problem = document_text(src.path, path.read_bytes())
        if problem:
            return False, f'{problem} -> {UNREADABLE_STEP}'
        if not quote_matches(decoded[0], src.quote):
            return False, f'doc quote gone: {src.path} -> update the rule from the original'
        return True, f'doc {src.path}'
    for rid in src.rids:
        valid, reason = archive.status(rid)
        if valid:
            return True, reason
    return False, f'{src.kind} -> confirm against actual owner words'


def provisional(src, cfg, intent_file):
    """A doc and its authority entry written with the rule are visible as green*."""
    if src.kind != 'doc':
        return False
    if git_common_directory(cfg.root) is None or git_head(cfg.root) is None:
        return True
    relative = cfg.rel(intent_file)
    tracked = git_run(cfg.root, 'ls-files', '--error-unmatch', '--', relative, allowed=(0, 1)).returncode == 0
    changes = git_run(cfg.root, 'status', '--porcelain', '--', relative, src.path, 'pyproject.toml').stdout
    if not tracked or changes:
        return True
    history = git_run(cfg.root, 'log', '-1', '--format=%H', '--', relative).stdout.decode().strip()
    if not history:
        return True
    parent = git_run(cfg.root, 'rev-parse', '--verify', history + '^', allowed=(0, 128))
    if parent.returncode:
        return True
    revision = parent.stdout.decode().strip()
    from flowguard.structure.store import UnreadableConfig
    try:        # judged as every source at a commit (`_doc_problem`): no such words then, readable or not, first
        return _doc_problem(cfg, src.path, src.quote, _legacy_match, revision) is not None
    except UnreadableConfig:
        return True     # the words were there; whether the document was listed then is not known, as without it


def _listed_docs(cfg, raw):
    """The `authority_docs` patterns of a commit's pyproject.toml bytes (None: it has none), read as the baseline's
    readers read it (`store.project_config(data=, keys=)`): its `tool` table, [tool.flowguard] and `authority_docs`
    alone are judged, and bytes that do not decode or parse, or one of these of another type, raise UnreadableConfig
    with that text; [] when the file or the key is absent."""
    from flowguard.structure.store import project_config
    return [] if raw is None else project_config(cfg.root, data=raw, keys=('authority_docs',)).get('authority_docs', [])


# ---- the catalog: .flowguard/rules.toml and .flowguard/known.toml (4.3) ------------------------------------

CATALOG_FILES = ('.flowguard/rules.toml', '.flowguard/known.toml')
ACTS = ('leave', 'ask', 'fix', 'ignore', 'reviewed')


@dataclass(frozen=True)
class CatalogRule:
    """`[rule.<id>]` of rules.toml: a rule in force, its one-line text and its source (`R<n> "words"`); `every_task`
    (8.0, `every_task = true`): the rule applies in every task, whatever code the task touches. `sites` (8.0) are the
    places (`path:symbol`, as a known entry's) whose code the rule governs; `nodes`, `files` and `resolved` are those
    sites resolved on the map, as `Known` holds them (`catalog_sites`), a site that names nothing resolving to no node
    and no file."""
    id: str
    text: str
    source: str
    line: int
    every_task: bool = False
    sites: tuple = ()
    nodes: frozenset = frozenset()
    files: frozenset = frozenset()
    resolved: tuple = ()


@dataclass(frozen=True)
class Known:
    """`[known.<id>]` of known.toml: an open matter, its sites (`path:symbol`) and what to do about it; `nodes`
    and `files` are the sites resolved on the map, `resolved` the (nodes, files) of each site in the order of
    `sites`."""
    id: str
    sites: tuple
    why: str
    act: str                    # one of ACTS
    ask: str = ''
    asked: str = ''             # YYYY-MM-DD, once the owner was asked
    fix: str = ''
    source: str = ''
    finding: str = ''           # the finding name FlowGuard can judge (Issue.name or same:NAME)
    line: int = 0
    nodes: frozenset = frozenset()
    files: frozenset = frozenset()
    resolved: tuple = ()
    evidence: str = ''          # actual evidence for a reviewed structure finding
    reviewed_at: str = ''       # UTC timestamp, including the time of this review
    fingerprint: str = ''      # versioned structural proof, never an exception to enforcement


@dataclass
class Catalog:
    """The valid rules and known entries by id, and the input findings of the invalid ones (health.Issue)."""
    rules: dict = field(default_factory=dict)
    known: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)
    rule_bytes: bytes | None = field(default=None, repr=False, compare=False)
    known_bytes: bytes | None = field(default=None, repr=False, compare=False)
    test_links: dict = field(default_factory=dict)
    unknown_links: dict = field(default_factory=dict)


def catalog_files(cfg):
    """The catalog files present in the working tree."""
    return [name for name in CATALOG_FILES if (cfg.root / name).is_file()]


RULES, KNOWN = CATALOG_FILES
PREFIX = {'rule': 'rules', 'known': 'known'}         # the input findings: rules-entry:rule.<id>, known-file:<path>, ...
RULE_KEYS = ('text', 'source')         # each one a rule must hold: `_rule_entry` names a missing one
RULE_OPTIONAL = ('every_task',)        # 8.0: the keys a rule may hold besides them; absent keeps a 7.0 rule's meaning
REVIEW_KEYS = ('evidence', 'reviewed_at', 'fingerprint')
KNOWN_KEYS = ('sites', 'why', 'act', 'ask', 'asked', 'fix', 'source', 'finding', *REVIEW_KEYS)
SHA = re.compile(r'[0-9a-f]{40}([0-9a-f]{24})?')     # a commit id: what it names never changes
_HEADER = re.compile(r'\s*\[\s*(rule|known)\s*\.\s*(?:"([^"\\]*)"|\'([^\']*)\'|([A-Za-z0-9_-]+))\s*\]\s*(?:#.*)?')
_AT = {}            # (root, commit, what) -> what that commit holds: its catalog, a file's bytes, its intent declarations


def _held(cfg, revision, what, compute):
    """`compute()` once per process for a commit (`SHA`); every time for the working tree or a name like HEAD."""
    if revision is None or not SHA.fullmatch(revision):
        return compute()
    key = (str(cfg.root), revision, what)
    if key not in _AT:
        _AT[key] = compute()
    return _AT[key]


def _bytes_at(cfg, revision, path):
    """A file's bytes in the working tree (revision None) or at a commit; None when it is not there."""
    if revision is None:
        target = cfg.root / path
        return target.read_bytes() if target.is_file() else None
    return _held(cfg, revision, 'blob:' + path, lambda: git_blob(cfg.root, revision, path))


def _inside_worktree(top, target):
    """Keep the path in this checkout, including at a submodule or nested checkout boundary."""
    return (target.is_relative_to(top)
            and all(part.casefold() != '.git' for part in target.relative_to(top).parts)
            and not any((parent / '.git').exists() for parent in target.parents
                        if parent != top and parent.is_relative_to(top)))


def document_path(root, relative):
    """(checkout, resolved file, Git path, problem) of a document cited by a rule or the ledger."""
    path = Path(relative)
    invalid = f'{relative} is not a path relative to the repository'
    if not relative or path.is_absolute() or path.drive or re.match(r'^[A-Za-z]:', relative):
        return root, None, '', invalid
    if '\0' in relative:
        return root, None, '', f'cannot resolve {relative!r}: embedded null character'
    try:
        written = Path(os.path.abspath(root / path))
        target = (root / path).resolve()
        if '..' not in path.parts and _inside_worktree(root, written) and _inside_worktree(root, target):
            return root, target, written.relative_to(root).as_posix(), ''
        if git_common_directory(root) is None:
            return root, None, '', invalid
        top = Path(os.fsdecode(git_run(root, 'rev-parse', '--show-toplevel').stdout).rstrip('\r\n')).resolve()
        if not _inside_worktree(top, written) or not _inside_worktree(top, target):
            return top, None, '', f'{relative} lies outside this Git working tree ({top}); documents are read from it'
        return top, target, written.relative_to(top).as_posix(), ''
    except (OSError, RuntimeError, ValueError) as error:
        return root, None, '', f'cannot resolve {relative!r}: {error}'


def _load(raw):
    """(the TOML table, '') of a catalog file's bytes, or (None, what is wrong) when they are not UTF-8 TOML."""
    try:
        return tomllib.loads(raw.decode('utf-8-sig')), ''
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        return None, str(error)


def known_spans(raw, entries):
    """Committed known-table spans proved against decoded entries, excluding separators and fake headers in strings."""
    lines = normalize_newlines(raw).removeprefix(b'\xef\xbb\xbf').split(b'\n')
    starts = []
    for index, line in enumerate(lines):
        if not line.lstrip().startswith(b'['):
            continue
        header, _ = _load(line)
        if header is not None:
            prefix, _ = _load(b'\n'.join(lines[:index]))
            if prefix is not None:
                starts.append((index, header, prefix))
    spans = {}
    for (first, header, prefix), end in zip(starts, [*(row[0] for row in starts[1:]), len(lines)]):
        named = header.get('known', {})
        if len(header) != 1 or not isinstance(named, dict) or len(named) != 1:
            continue
        identifier, body = next(iter(named.items()))
        if body != {} or identifier not in entries or identifier in prefix.get('known', {}):
            continue
        expected = {'known': {identifier: entries[identifier]}}
        last = end
        while last > first + 1 and (not lines[last - 1].strip() or lines[last - 1].lstrip().startswith(b'#')):
            last -= 1
        # A multiline value can end on a line beginning with '#'. Once the complete record parses, the
        # remaining blank and comment lines are separators. Find that first complete end.
        while last < end:
            middle = (last + end) // 2
            if _load(b'\n'.join(lines[first:middle]))[0] == expected:
                end = middle
            else:
                last = middle + 1
        if _load(b'\n'.join(lines[first:last]))[0] == expected:
            spans[identifier] = first + 1, last
    return spans


def _input(name, subject, place, problems, step, files, *, fresh=True, touched=False):
    """The input finding of an invalid catalog file or entry: red in every run (D4), it closes and checks nothing.
    Its line names the file or entry once, as its subject (`red: known.x: act is one of ...`): `place` (the file, or
    `file:table.id`) is the line's place without being repeated in its text. A rule site that names nothing
    (`catalog_sites`) is new (`fresh`) only when this change caused it, else `before`, a line of the daily block when
    this change touches one of `files` or, `touched`, its rule's entry or what the site names otherwise
    (`Issue.record_touched`)."""
    from .health import Issue
    action = ' -> ' + RETIRED_SOURCE_STEP
    if any(problem.endswith(RETIRED_SOURCE_REASON + action) for problem in problems):
        problems = [problem.removesuffix(action) for problem in problems]
        step = RETIRED_SOURCE_STEP
    what = '; '.join(problems)
    # Rank 0 (health.LINES_ONLY): the 4.3 lines report it, and the brief's count of structure problems leaves it out.
    return Issue(name, 0, subject, f'{subject}: {what}', step, files=frozenset(files), family='input',
                 subject=subject, parts=(('', (place,), what, step),), fresh=frozenset({''}) if fresh else frozenset(),
                 detail=tuple(problems), record_touched=touched)


def _date_problem(text):
    """'' for a YYYY-MM-DD calendar date, else what is wrong."""
    match = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', text)
    if not match:
        return f'asked is a date written YYYY-MM-DD, not {text!r}'
    year, month, day = map(int, match.groups())
    if not 1 <= month <= 12 or not 1 <= day <= calendar.monthrange(year, month)[1]:
        return f'asked {text} is no calendar date'
    return ''


def _retired_site_problem(site, path):
    return f'site {site}: {RETIRED_SOURCE_REASON} -> {RETIRED_SOURCE_STEP}' if retired_source(path) else ''


def _site_problem(cfg, site, revision, *, defer_missing=False):
    """'' for a site spelt `path:symbol`, its path relative to the repository (and a file of the working tree), or for
    a Markdown file's path alone (a document), else what is wrong. Which function, method, holder.method, constant
    or Model.field it names is read on the map (`catalog_sites`)."""
    if not isinstance(site, str) or not site:
        return f'a site is a string path:symbol, not {site!r}'
    path, colon, symbol = site.rpartition(':')
    document = not colon and site.endswith('.md')           # a document: the site is the whole file
    if document:
        path = site
    elif not colon:
        return f'site {site} is a bare name: write path:symbol, the path relative to the repository'
    if not path or path.startswith('/') or '\\' in path or ':' in path or any(part in ('', '.', '..') for part in path.split('/')):
        return f'site {site} needs a repository-relative path before the colon (forward slashes, no ..)'
    if not document and not re.fullmatch(r'(?:[^\W\d]|\$)[\w$]*(?:\.(?:[^\W\d]|\$)[\w$]*)*', symbol):
        return f'site {site} needs a function, object.method, constant or Model.field after the colon'
    if revision is None and (problem := _retired_site_problem(site, path)):
        return problem
    if revision is None and not defer_missing and not (cfg.root / path).is_file():
        return f'site {site}: {path} is not a file of this repository'
    return ''


@dataclass(frozen=True)
class NamedTest:
    """One test as a `calibrated_by=` name spells it (`parse_test_name`)."""
    path: str           # its file as spelt before the first `::`; the run and the map read it from the project root
    member: str         # everything after that `::`, as pytest's node id spells it: `Class::name[param]`
    names: tuple        # the `::` parts before the parameter id: the classes, outermost first, then the function
    param: str | None   # the parameter id between the brackets ('' for pytest's empty id `[]`), or None without one


def parse_test_name(text):
    """(NamedTest, '') of a test named as `calibrated_by=` names it, pytest's node id from the project root:
    `path::name` or `path::Class::name` (a class may hold classes), either with `[parameter id]`; else (None, what is
    wrong). It refuses only what names no test on any platform, and a backslash in the path, which named the test on
    Windows only: 7.0 compared every other spelling, so `./x`, `a/../b`, `a//b`, an absolute path inside the project,
    pytest's empty parameter id `[]` and a doctest's `module.function` keep naming their test. The one reader of such a
    name: the plugin's match (`Observations._named_test`), the calibrated test's lookup (`calibration._context`) and
    `named_test`."""
    path, separator, member = text.partition('::')
    if not separator or not path:
        return None, f'{text} names no test: write path::name, the path relative to the project'
    if '\\' in path:
        return None, f'{text} spells its path with a backslash: write it with forward slashes, as pytest does'
    head, bracket, rest = member.partition('[')
    names = tuple(head.split('::'))
    if not all(names):
        return None, f'{text} needs a test name after the path: name or Class::name, either with [parameter id]'
    if bracket and not rest.endswith(']'):
        return None, f'{text} opens a [parameter id] that does not end the name'
    return NamedTest(path, member, names, rest[:-1] if bracket else None), ''


def _rule_entry(value):
    """(CatalogRule fields, problems) of one `[rule.<id>]` table. `every_task` has one spelling, `true`; absent, the
    rule keeps its 7.0 meaning; any other value (`false` too) is a problem of the entry, never read as absent."""
    shape = f'a rule has {", ".join(RULE_KEYS)} and optionally {" and ".join(RULE_OPTIONAL)}'
    problems = [f'unknown key {key} ({shape})' for key in value if key not in RULE_KEYS + RULE_OPTIONAL]
    problems += [f'missing {key}' for key in RULE_KEYS if key not in value]
    text, source = value.get('text'), value.get('source')
    if 'text' in value and (not isinstance(text, str) or not text.strip() or '\n' in text or '\r' in text):
        problems.append('text is one line of words')
    if 'source' in value:
        problems.extend(_source_problems(source))
    if 'every_task' in value and value['every_task'] is not True:
        problems.append(f'every_task is true or absent, not {value["every_task"]!r}')
    return dict(text=text, source=source, every_task=value.get('every_task') is True), problems


def _source_problems(source):
    """What is wrong with the syntax of a catalog source (its words are checked against the archive separately)."""
    if not isinstance(source, str):
        return [f'source is a string R<id> "exact words", R<id> picked "exact words" or doc PATH "exact words", not '
                f'{source!r}']
    if RULE_FORM.fullmatch(source):
        return [f'source {source} cites another catalog entry: quote the owner\'s words or a document instead']
    if _canonical(source) is None:
        unquoted = _unquoted_pick(source)
        return [f'source {source!r} {unquoted}' if unquoted else
                f'source {source!r} is neither R<id> "exact words", R<id> picked "exact words" nor doc PATH "exact words"']
    return []


def _known_entry(cfg, value, revision):
    """(Known fields, problems) of one `[known.<id>]` table (design 4.4; D10: only a structure finding may be ignored)."""
    from .signals import FAMILIES, family_of
    problems = [f'unknown key {key} (known.toml entries have {", ".join(KNOWN_KEYS)})' for key in value if key not in KNOWN_KEYS]
    for key in ('sites', 'why', 'act'):
        if key not in value:
            problems.append(f'missing {key}')
    string_keys = ('why', 'act', 'ask', 'asked', 'fix', 'finding', *REVIEW_KEYS)
    for key in string_keys:
        if key in value and not isinstance(value[key], str):
            problems.append(f'{key} is a string, not {value[key]!r}')
    text = {key: value[key] for key in string_keys if isinstance(value.get(key), str)}
    sites = value.get('sites')
    if 'sites' in value:
        if not isinstance(sites, list) or not sites:
            problems.append('sites is a non-empty list of path:symbol')
            sites = []
        problems.extend(problem for problem in (_site_problem(cfg, site, revision, defer_missing=True)
                                                for site in sites) if problem)
    why, act, finding = text.get('why', ''), text.get('act', ''), text.get('finding', '')
    if 'why' in text and not why.strip():
        problems.append('why says what the matter is: it is empty')
    if 'act' in text and act not in ACTS:
        problems.append(f'act is one of {", ".join(ACTS)}, not {act!r}')
    if act == 'ask' and not text.get('ask', '').strip():
        problems.append('act = "ask" needs ask: the question for the owner')
    if text.get('asked'):
        problems.extend(problem for problem in [_date_problem(text['asked'])] if problem)
    if finding and not family_of(finding):
        problems.append(f'finding {finding} names no finding FlowGuard reports (pair:, values:, same:, ...)')
    if act == 'ignore' and not (finding and family_of(finding) and FAMILIES[family_of(finding)][2]):
        problems.append('act = "ignore" is only for a finding of an automatic structure check (delete:, columns:, '
                        'ondelete:, labels:, uncreated:, copies:, declarations:, writers:); for an agreement of a '
                        'flowguard: comment write except= there')
    if act == 'reviewed':
        from .health import LEGACY_REVIEW_FAMILIES, LEGACY_REVIEW_VERSION, REVIEW_FAMILIES, review_version
        version = review_version(text.get('fingerprint', ''))
        families = LEGACY_REVIEW_FAMILIES if version == LEGACY_REVIEW_VERSION else REVIEW_FAMILIES
        if family_of(finding) not in families:
            problems.append('act = "reviewed" needs an exact structural finding with complete review evidence')
        if not text.get('evidence', '').strip():
            problems.append('act = "reviewed" needs evidence from the review')
        date = text.get('reviewed_at', '')
        if (not re.fullmatch(r'\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\dZ', date)
                or date[:4] == '0000' or _date_problem(date[:10])):
            problems.append('reviewed_at needs a UTC timestamp written YYYY-MM-DDTHH:MM:SSZ')
        if not version:
            problems.append('fingerprint needs a supported structural proof: rerun known add for the finding')
    elif any(key in value for key in REVIEW_KEYS):
        problems.append('evidence, reviewed_at and fingerprint belong only to act = "reviewed"')
    if 'source' in value:
        problems.extend(_source_problems(value['source']))
    fields = dict(sites=tuple(sites) if isinstance(sites, list) else (), why=why, act=act, ask=text.get('ask', ''),
                  asked=text.get('asked', ''), fix=text.get('fix', ''), source=value.get('source', ''), finding=finding,
                  **{key: text.get(key, '') for key in REVIEW_KEYS})
    return fields, problems


def catalog(cfg, revision=None):
    """`.flowguard/rules.toml` and `.flowguard/known.toml` in the working tree, or at the commit `revision`: the valid
    rules and known entries by id in file order, and one input finding (family 'input') per file that is not UTF-8
    TOML, per table outside `[rule.<id>]` / `[known.<id>]` and per invalid entry, which is left out (fail-closed: a
    valid site beside an invalid one does not make the entry count). A missing file is an empty part. The sites are
    resolved on the map by `catalog_sites`; the words of the sources are checked by `catalog_authority`."""
    return _held(cfg, revision, 'catalog', lambda: _read_catalog(cfg, revision))


def working_catalog(change):
    """Share one working-tree catalog among the static findings for this change."""
    return change.held('working catalog', lambda: catalog(change.cfg))


def _read_catalog(cfg, revision, *, contents=None):
    result = Catalog()
    for name, table in ((RULES, 'rule'), (KNOWN, 'known')):
        raw = _bytes_at(cfg, revision, name) if contents is None else contents[name]
        if raw is None:
            continue
        if name == RULES:
            result.rule_bytes = normalize_newlines(raw)
        else:
            result.known_bytes = raw
        data, error = _load(raw)
        if data is None:
            result.issues.append(_input(f'{PREFIX[table]}-file:{name}', name, name, [f'not TOML: {error}'],
                                        f'correct the TOML syntax of {name}', [name]))
            continue
        lines = {}
        for number, text in enumerate(raw.decode('utf-8-sig').splitlines(), 1):
            match = _HEADER.fullmatch(text)
            if match and match[1] == table:
                lines.setdefault(match[2] or match[3] or match[4], number)
        others = [key for key in data if key != table]
        if others or not isinstance(data.get(table, {}), dict):
            result.issues.append(_input(f'{PREFIX[table]}-file:{name}', name, name,
                                        [f'holds only [{table}.<id>] tables, not {", ".join(others) or repr(data[table])}'],
                                        f'move each entry under [{table}.<id>] in {name}', [name]))
        entries = data.get(table, {}) if isinstance(data.get(table, {}), dict) else {}
        for identifier, value in entries.items():
            subject, place = f'{table}.{identifier}', f'{name}:{table}.{identifier}'
            if not re.fullmatch(CATALOG_ID, identifier):
                problems, fields = [f'the id {identifier!r} is letters, digits, - and _'], {}
            elif not isinstance(value, dict):
                problems, fields = [f'[{subject}] is a table of keys, not {value!r}'], {}
            elif table == 'rule':
                fields, problems = _rule_entry(value)
            else:
                fields, problems = _known_entry(cfg, value, revision)
            if problems:
                result.issues.append(_input(f'{PREFIX[table]}-entry:{subject}', subject, place, problems,
                                            f'correct [{subject}] in {name}', [name]))
            elif table == 'rule':
                result.rules[identifier] = CatalogRule(identifier, fields['text'], fields['source'], lines.get(identifier, 0),
                                                       every_task=fields['every_task'])
            else:
                result.known[identifier] = Known(identifier, line=lines.get(identifier, 0), **fields)
    return result


# ---- the words a source cites, now and at a commit (4.7: a quote is judged with the document before the change) ----

def _short(words, width=40):
    return words if len(words) <= width else words[:width - 3] + '...'


def _authority_docs(cfg, revision):
    """The `authority_docs` patterns of `[tool.flowguard]` in pyproject.toml: the configuration's now, the commit's at
    `revision` (none when that commit has no pyproject.toml or no such key; `_listed_docs`, whose UnreadableConfig
    reaches the caller that judges a source at that commit: its state there is not known)."""
    if revision is None:
        return list(cfg.authority_docs)
    return _listed_docs(cfg, _bytes_at(cfg, revision, 'pyproject.toml'))


def authority_docs_readable_at(cfg, revision):
    """Can an optional historical proof read authority_docs using the same types as the source validator?"""
    from flowguard.structure.store import _HISTORICAL_FLOWGUARD_KEYS, _wrong_type

    raw = _bytes_at(cfg, revision, 'pyproject.toml')
    if raw is None:
        return True
    document, problem = _load(raw)
    return not problem and not _wrong_type(document, 'flowguard', {'authority_docs': _HISTORICAL_FLOWGUARD_KEYS['authority_docs']})


def _added(cfg, revision, rid):
    return _held(cfg, revision, 'added:' + rid, lambda: added_since(cfg.root, revision, rid))


def _request_problem(cfg, archive, rid, quote, matches, revision, baseline, picked=False):
    """(what is wrong, the step) of a cited request now (`revision` None: the archive's state) or at a commit (the
    request, its sidecar, a choice's offer and its retire record as that commit holds them, and the requests of today's
    supersession that it holds); None when it holds. `baseline` only words a supersession this task stored. With
    `picked` (`R106 picked "words"`) the words are those of an option the owner picked in a choice (`_picked_problem`);
    the owner's own words of a choice are its reply, which a reply they selected without typing does not hold. The step
    of a record not stored names the route its form needs: `req add --offer --picked` for a pick (CHOICE_STEP). Bytes
    the quote is compared with that are no UTF-8 or UTF-16 text are this source's problem (`_unreadable`)."""
    row = archive.row(rid)
    store = (CHOICE_STEP if picked else STORE_STEP).format(rid=rid)
    if revision is None:
        if (row is None or row['invalid'] or row['edited']) and (elsewhere := archive.missing_here(rid)):
            return elsewhere
        if row is None:
            return f'{rid} is not stored', store
        if row['invalid'] or row['edited']:
            return (f'offer of {rid}' if row['offer_edited'] else rid) + ' differs from its stored original', \
                'restore the stored original'
        retired, later = row['retired'], list(row['superseded_by'])
        current = not retired and not later
        raw = read_request_bytes(cfg.root, rid) if current else None
        record = row
        offer = read_offer_bytes(cfg.root, rid) if current and row['kind'] == 'choice' else None
    else:
        if _added(cfg, revision, rid):
            return f'{rid} was not stored then', store
        retired = _bytes_at(cfg, revision, (RETIRED_DIR / (rid + '.json')).as_posix()) is not None
        later = [other for other in (row['superseded_by'] if row else ()) if not _added(cfg, revision, other)]
        raw = _bytes_at(cfg, revision, (REQUEST_DIR / (rid + '.md')).as_posix())
        sidecar = _bytes_at(cfg, revision, (REQUEST_DIR / (rid + '.json')).as_posix())
        try:
            record = sidecar_fields(sidecar, rid) if sidecar is not None else None
        except ValueError as error:         # that commit's sidecar is no valid record: its words are not judged
            return f'{rid} had no valid sidecar then ({error})', 'restore the stored original'
        offer = (_bytes_at(cfg, revision, offer_path(rid).as_posix())
                 if record is not None and record['kind'] == 'choice' else None)
    if retired:
        return f"{rid} was retired as not the owner's words", "quote the owner's own words"
    if later:
        stored = baseline is not None and revision is None and any(_added(cfg, baseline, other) for other in later)
        return (f'{rid} is superseded by {", ".join(later)}' + (' (stored in this task)' if stored else ''),
                'review replacements and their scope')
    if raw is None or record is None:
        return f'{rid} was not stored then', store
    choice = record['kind'] == 'choice'
    if picked:
        if not choice:
            return f'{rid} holds no offered options', f'quote its words: {rid} "words"'
        return _picked_problem(rid, quote, record['picked'], offer)
    if quote is not None and choice and record['reply'] == 'selected':
        return f"{rid}'s answer was selected, not written by the owner", SELECTED_STEP.format(rid=rid)
    if quote is not None and (unreadable := _unreadable(rid, raw, choice)):
        return unreadable
    if quote is not None and not matches(raw, quote):
        return f'"{_short(quote)}" is not in {rid}', 'quote the stored words exactly'
    return None


def _picked_problem(rid, quote, picked, offer):
    """(what is wrong, the step) of words cited as an option the owner picked in the choice `rid`, or None: they occur
    exactly (`exact_quote`) in one of its picked option texts, and that text in the offer as stored (`offer`, None when
    that commit holds no offer). An offer that is no UTF-8 or UTF-16 text is named as such (`_unreadable`)."""
    if offer is None:
        return f'the offer of {rid} was not stored then', 'restore the stored original'
    if unreadable := _unreadable(rid, offer, True, offer_path(rid).as_posix()):
        return unreadable
    holding = [text for text in picked if exact_quote(text.encode('utf-8'), quote)]
    if not holding:
        if exact_quote(offer, quote):
            return f'"{_short(quote)}" is in the options {rid} offered, not in one the owner picked', \
                f'quote the option {rid} picked'
        return f'"{_short(quote)}" is not in the option {rid} picked', 'quote the picked option exactly'
    if not any(exact_quote(offer, text) for text in holding):
        return f'the option {rid} picked is not in its offer', 'restore the stored original'
    return None


def _doc_problem(cfg, path, quote, matches, revision):
    """(what is wrong, the step) of a cited document now or at a commit, or None. At a commit (`revision`) the
    document's bytes there are judged first: one gone there, no text there or without the words there failed at that
    commit whatever its authority_docs held, so that commit's authority_docs is read only for a document holding the
    words, and a pyproject.toml there that cannot be read for them raises UnreadableConfig (`_authority_docs`): the
    source's state there is not known. Now an unlisted document is named first."""
    if not path or path.startswith('/') or '\\' in path or any(part in ('', '.') for part in path.split('/')):
        return f'doc {path} is not a path relative to the repository', 'cite a document of this repository by its path'
    top, target, relative, problem = document_path(cfg.root, path)
    if problem:
        return f'doc {problem}', 'cite a document of this repository by its path'
    if revision is None:
        raw = target.read_bytes() if target.is_file() else None
    else:
        raw = _held(cfg, revision, f'doc-blob:{top}:{relative}', lambda: git_blob(top, revision, relative))
    held = _words_problem(path, raw, quote, matches)
    if revision is not None and held is not None:
        return held
    if not any(fnmatch.fnmatch(path, pattern) for pattern in _authority_docs(cfg, revision)):
        return (f'{path} is not in authority_docs',
                'list it in [tool.flowguard] authority_docs of pyproject.toml, or cite a listed document')
    return held


def _words_problem(path, raw, quote, matches):
    """(what is wrong, the step) of a document's bytes `raw` (None: it is not there) that should hold `quote`, or
    None when they hold it."""
    if raw is None:
        return f'{path} is gone', 'restore it, or cite the document that holds the words'
    if problem := document_text(path, raw)[1]:          # UTF-16 with its BOM is read; Latin-1 is named (Z-6)
        return problem, UNREADABLE_STEP
    if not matches(raw, quote):
        return f'{path} does not contain "{_short(quote)}"', 'quote the document exactly'
    return None


def _legacy_match(raw, words):
    return quote_matches(decode_text(raw)[0], words)


def _problem(src, cfg, archive, *, revision=None, baseline=None, quote=None):
    """(what is wrong, the step) of a source now (`revision` None) or at a commit, None when it holds: `rule.<id>` by
    its rules.toml entry at the same commit, a request or document by its bytes there. Strict sources compare their
    words exactly (`exact_quote`); the intent forms `owner` (with the rule's `quote`) and `doc` keep `quote_matches`."""
    matches = exact_quote if src.strict else _legacy_match
    if src.kind == 'rule':
        found = catalog(cfg, revision)
        entry = found.rules.get(src.rule)
        if entry is None:
            invalid = any(issue.name in (f'rules-entry:rule.{src.rule}', f'rules-file:{RULES}') for issue in found.issues)
            return ((f'rule.{src.rule} is an invalid entry of {RULES}', f'python -m flowguard show rule.{src.rule}') if invalid
                    else (f'rule.{src.rule} is not in {RULES}', f'add [rule.{src.rule}] to {RULES}, or cite a rule it has'))
        problem = _problem(parse(entry.source, strict=True), cfg, archive, revision=revision, baseline=baseline)
        return None if problem is None else (f'rule.{src.rule}: {problem[0]}', problem[1])
    if src.kind in ('owner', 'request', 'picked'):
        return _request_problem(cfg, archive, src.rids[0], quote if src.kind == 'owner' else src.quote, matches,
                                revision, baseline, picked=src.kind == 'picked')
    if src.kind == 'doc':
        return _doc_problem(cfg, src.path, src.quote, matches, revision)
    raise ValueError(f'an {src.kind}: source is confirmed by a request, never judged by its own words')


def catalog_authority(src, cfg, archive, *, revision=None, baseline=None):
    """(valid, reason) of a strict source (`R74 "words"`, `doc PATH "words"` of the catalog, `rule.<id>`), now or at
    the commit `revision`: the request is stored, neither retired nor superseded, and holds the words exactly after
    `normalize_newlines`; the document is listed in that commit's `authority_docs` and holds them; `rule.<id>` is a
    valid rule of that commit's rules.toml whose own source holds. No permissive comparison follows a strict miss."""
    if archive is None and src.kind != 'doc':
        archive = shared_archive(cfg.root)
    problem = _problem(src, cfg, archive, revision=revision, baseline=baseline)
    if problem is not None:
        return False, f'{problem[0]} -> {problem[1]}'
    return True, (f'rule.{src.rule}' if src.kind == 'rule' else f'owner {src.rids[0]}' if src.kind == 'request'
                  else f'owner {src.rids[0]} picked "{_short(src.quote)}" ({CHOICE_NOTE})' if src.kind == 'picked'
                  else f'doc {src.path}')


# ---- whose words a rule's text is: one grammar for every line that prints a rule of rules.toml (8.0, U3a) ----------

AI_SUMMARY = 'AI summary'           # how a line marks a rule's text that is not the owner's own words
SOURCE_FAILS = 'its source does not hold'       # what a line that would quote a source's words says of one that fails
ORIGINAL_UNVERIFIED = 'original unverifiable here'


def quote_label(source, holds=True):
    """How a line names the words the strict source `source` (`R5 "words"`, `R23 picked "words"`, `doc PATH "words"`)
    quotes, whole and never cut: `owner R5: "words"`; `owner R23 picked: "words" (the agent's option, the owner's pick)`
    (CHOICE_NOTE: the option's words are the agent's, only the pick is the owner's, also where a rule's text equals
    them); `doc docs/x.md: "words"`. A source that does not hold (`holds` False, as `catalog_authority` judged it)
    quotes nothing: `its source does not hold`."""
    if not holds:
        return SOURCE_FAILS
    if source.kind == 'picked':
        return f'owner {source.rids[0]} picked: "{source.quote}" ({CHOICE_NOTE})'
    if source.kind == 'doc':
        return f'doc {source.path}: "{source.quote}"'
    if source.kind == 'request':
        return f'owner {source.rids[0]}: "{source.quote}"'
    raise ValueError(f'a {source.kind} source quotes no words of rules.toml or known.toml')


@dataclass(frozen=True)
class Wording:
    """Whose words the text of a rules.toml rule is (`wording`), and the lines that say so: the brief's and `show
    NAME`'s rule heading (`heading`), `show rules`'s text line (`shown`) and the `recorded:` item of a rule this task added
    (`added`)."""
    rule: CatalogRule
    source: Source              # the rule's source, `parse(rule.source, strict=True)`
    request_quote: bool        # exact match to a stored request quote that holds, even if its original is unverified
    holds: bool | None = None   # the source holds (`catalog_authority`); None where nobody judged it: the text differs
                                # from its request's words, which alone decides that it is a summary
    unverified: bool = False   # the stored quote holds, but its original is beyond the available Git history
    retire_unverified: bool = False  # a possible withdrawal precludes presenting even a stored quote as guidance

    def source_problem(self):
        return RETIRE_UNVERIFIED if self.retire_unverified else SOURCE_FAILS

    def origin(self):
        """Where the source's words come from: `R5`, `the option R23 picked` or `docs/x.md`."""
        if self.source.kind == 'doc':
            return self.source.path
        rid = self.source.rids[0]
        if self.source.kind == 'picked':
            return f'the option {rid} picked' if self.holds and not self.unverified else f'cited {rid}'
        return rid

    def heading(self, name):
        """The brief's heading marks a paraphrase before the text that may be shortened."""
        if self.request_quote and self.unverified:
            return f'{name} (stored quote; {ORIGINAL_UNVERIFIED}):'
        if self.request_quote:
            return f'{name}:'
        note = f'{AI_SUMMARY}; {ORIGINAL_UNVERIFIED}' if self.unverified else AI_SUMMARY
        return f'{name} ({note}):'

    def quote_notice(self, *, include_id=True):
        """What a brief says when it cannot include the full quote."""
        rid = ' ' + self.source.rids[0] if include_id else ''
        return f'stored quote{rid}; {ORIGINAL_UNVERIFIED}' if self.unverified else f'owner{rid}'

    def compact(self, width):
        """Show scope and wording on one line, keeping the full rule ID. Never shorten a quotation or present a broken source as authority."""
        marks = ['every task'] if self.rule.every_task else []
        if count := len(set(self.rule.sites)):
            marks.append(f'{count} place' if count == 1 else f'{count} places')
        head = f'rule.{self.rule.id}: ' + (f'[{", ".join(marks)}] ' if marks else '')
        if self.holds is False:
            return head + self.source_problem() + ' (see --full)'
        text = self.rule.text
        if self.request_quote:
            label = head + self.quote_notice()
            whole = f'{label}: "{text}"'
            return whole if len(whole) <= width and len(whole.splitlines()) == 1 else label + ' (see --full)'
        label = head + AI_SUMMARY + (f' ({ORIGINAL_UNVERIFIED})' if self.unverified else '')
        return label + ': ' + ' '.join(text.splitlines())

    def shown(self):
        """`show rules`'s line of the text, above the source line that quotes the words: `text (the owner's words,
        R5): "words"`, or `summary (AI wording; ...): words` saying whose the quote below is: the owner's, the agent's
        option the owner picked, a document's, or none where the source does not hold."""
        if self.retire_unverified:
            return f'{self.origin()}: {RETIRE_UNVERIFIED}'
        if self.request_quote:
            rid = self.source.rids[0]
            whose = f'stored words, {rid}; {ORIGINAL_UNVERIFIED}' if self.unverified else f"the owner's words, {rid}"
            return f'text ({whose}): "{self.rule.text}"'
        if self.holds is False:
            whose = quote_label(self.source, holds=False)
        elif self.unverified:
            whose = f'source quote found; {ORIGINAL_UNVERIFIED}'
        elif self.source.kind == 'picked':
            whose = f'the source quote below is {CHOICE_NOTE}'
        elif self.source.kind == 'doc':
            whose = f'the source quote below is from {self.source.path}'
        else:
            whose = "only the source quote below is the owner's"
        return f'summary (AI wording; {whose}): {self.rule.text}'

    def added(self):
        """The `recorded:` item of a rule this task added, its source judged (`holds`): `rule.no-timing added (AI
        summary of R5; quote verified)`, `(... quote does not hold)`, or `(the owner's words from R5; quote verified)`."""
        if self.retire_unverified:
            return f'rule.{self.rule.id} added ({self.origin()}; {RETIRE_UNVERIFIED})'
        state = 'quote verified' if self.holds else 'quote does not hold'
        if self.unverified:
            state = f'quote found; {ORIGINAL_UNVERIFIED}'
        origin = self.origin()
        whose = f"the owner's words from {origin}" if self.request_quote else f'{AI_SUMMARY} of {origin}'
        if self.request_quote and self.unverified:
            whose = f'stored words from {origin}'
        return f'rule.{self.rule.id} added ({whose}; {state})'


_COMMON_WORDS = frozenset("""
    about add all also and another any are both but can could did does each either every few for from had has have
    how into its let like make many more much neither not now one only other our out please several should some
    such than that the their them then there these they this those use was were what whatever when where which
    while whoever whose why will with would you your tell may must
""".split() + '是的 可以 需要 请问 修改 如何 帮我'.split())


def _catalog_terms(text):
    """Distinct words and adjacent Han pairs. Never form pairs across punctuation or word boundaries."""
    terms = set()
    for han, word in re.findall(r'([一-鿿]+)|([^\W_一-鿿]+)', text.casefold()):
        if han:
            terms.update(han[i:i+2] for i in range(len(han) - 1) if han[i:i+2] not in _COMMON_WORDS)
        elif len(word) > 2 and word not in _COMMON_WORDS:
            terms.add(word[:-1] if len(word) > 3 and word.endswith('s') and not word.endswith('ss') else word)
    return terms


def catalog_matches(rules, text, cfg, *, brief_wordings=()):
    """Tentative rule suggestions. Never search uncited requests or combine weak hits across sources.

    Require two distinct shared terms and at least two thirds of the strongest overlap. Declaration
    order breaks ties. A match says nothing about approval, validity, or whether the task violates a rule.
    """
    terms = _catalog_terms(text)
    if len(terms) < 2:
        return []
    scored = []
    for rule in rules:
        quote = parse(rule.source, strict=True).quote
        score = len(terms & _catalog_terms(rule.text))
        if quote and quote != rule.text:
            score = max(score, len(terms & _catalog_terms(quote)))
        if score >= 2:
            scored.append((score, rule))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    # A missing citation can be worth repairing but must never outrank or hide a current decision.
    # The brief already verified request citations. Only look up documents with matching terms.
    checked = {said.rule.id: said for said in brief_wordings if said.holds is not None}
    remaining = (rule for _, rule in scored if rule.id not in checked)
    checked.update((said.rule.id, said) for said in rule_wordings(remaining, cfg, brief=True, documents=True))
    matches, broken = [], []
    best = 0
    for score, rule in scored:
        said = checked[rule.id]
        if said.holds is False:
            broken.append(said)
        else:
            best = best or score
            if 3 * score >= 2 * best:
                matches.append(said)
    return matches + broken


def _quotes_owner(rule, source):
    return source.kind == 'request' and rule.text == source.quote


def wording(rule, source, holds, archive, *, brief=False):
    """Classify a rule's text for the brief, show and record notices. Only a text equal to a verified request
    quote is the owner's own wording. A selected option or document quote remains an AI summary even if it matches
    the rule text. The caller passes None when it did not need to verify the source to classify the text."""
    row = archive.row(source.rids[0]) if holds is not None and source.rids else None
    if uncertain_retirement(row):
        return Wording(rule, source, False, False, retire_unverified=True)
    unverified = bool(row and row['unverified'] and (holds or brief))
    return Wording(rule, source, _quotes_owner(rule, source) and bool(holds), holds, unverified)


def rule_wordings(rules, cfg, *, brief=False, documents=False):
    """Attribute rule text. Verify all owner citations in the brief, and also documents for text lookup."""
    entries = [(rule, parse(rule.source, strict=True)) for rule in rules]
    checks = {source.text: source for rule, source in entries if _quotes_owner(rule, source)
              or brief and (source.rids or rule.every_task) or documents and source.kind == 'doc'}
    verified = {}
    archive = None
    if checks:
        archive = Archive(cfg.root) if brief else shared_archive(cfg.root)
        archive.read([source.rids[0] for source in checks.values() if source.rids])
        for text, source in checks.items():
            verified[text] = catalog_authority(source, cfg, archive)[0]
    for rule, source in entries:
        holds = verified.get(source.text) if _quotes_owner(rule, source) or brief or documents else None
        yield wording(rule, source, holds, archive, brief=brief)


def cited(src, cfg, found=None):
    """The source whose words a rule's lines quote: for `rule.<id>` its rules.toml entry's source (the rule source
    itself while the entry is missing or invalid, so the line names rule.<id>); any other source is its own. `found`
    is the working tree's catalog when the caller already read it (one session reads it once)."""
    if src.kind != 'rule':
        return src
    entry = (catalog(cfg) if found is None else found).rules.get(src.rule)
    return src if entry is None else parse(entry.source, strict=True)


OWNER_KINDS = ('owner', 'request', 'picked')       # the sources that name a record of the owner


def conflict_owners(declarations, cfg, archive):
    """The tail of a conflict between two rules (`declarations`, in the order the line names them) whose sources both
    name a record of the owner (OWNER_KINDS, `rule.<id>` by its entry's source), or '' when one does not: only the owner
    can settle which holds. Each side is judged by `authority` and named by what its source holds (R105); the `(owner
    ...)` list names only sides that hold: their typed words by the id, `(owner R1, R2) -> the owner's words of the two
    rules disagree`; a pick by its words, `R1 picked "Three days."`, and `owner R5` on a record whose reply they selected
    without typing as `R5 selected`, with `CHOICE_NOTE`, never as their words. A side whose source does not hold is named
    outside that list as the rule writes it, `THREE cites R2 picked "Three days.", which does not hold`, and is neither
    their choice nor their words (its red says why): `the pick THREE cites` for the picked form or `owner R5` on a selected
    record, `the words THREE cites` for any other, quoted words included (`owner R5` with `quote=`, `THREE cites owner
    R5 "B. Four days.", which does not hold`). Whether a side is a choice follows its source's form, never the record
    alone: `R5 "words"` and `owner R5` with `quote=` quote their words, which a selected record refuses."""
    sides = []
    for declaration in declarations:
        src = cited(parse(declaration.source), cfg)
        if src.kind not in OWNER_KINDS:
            return ''
        rid = src.rids[0]
        quoted = src.kind == 'owner' and declaration.quote is not None     # `owner R5` with quote=: words, no pick
        row = archive.row(rid) if src.kind == 'owner' and not quoted else None
        selected = row is not None and row['kind'] == 'choice' and row['reply'] == 'selected'
        choice = src.kind == 'picked' or selected
        holds = authority(src, cfg, archive, declaration.quote)[0]
        name = _pick(src) if src.kind == 'picked' else f'{rid} selected' if selected else rid
        written = f'{src.text} "{declaration.quote}"' if quoted else src.text
        sides.append((declaration.id, name if holds else f'{declaration.id} cites {written}, which does not hold',
                      choice, holds))
    settle = 'only the owner can settle which holds'
    held = [side for side in sides if side[3]]
    listed = ', '.join(name for _, name, _, _ in held)
    if len(held) == len(sides) and not any(choice for _, _, choice, _ in sides):
        return f"(owner {listed}) -> the owner's words of the two rules disagree; {settle}"
    if len(held) == len(sides) and all(choice for _, _, choice, _ in sides):
        return f"(owner {listed}; {CHOICES_NOTE}) -> the owner's choices behind the two rules disagree; {settle}"
    owners = ', '.join(f'{name} ({CHOICE_NOTE})' if choice else name for _, name, choice, _ in held)
    named = '; '.join(([f'owner {owners}'] if held else []) + [name for _, name, _, holds in sides if not holds])
    nouns, whose = [], "the owner's"
    for rule_id, _, choice, holds in sides:
        if holds:
            nouns.append(f"{whose} {'choice' if choice else 'words'} behind {rule_id}")
            whose = 'their'
        else:
            nouns.append(f"the {'pick' if choice else 'words'} {rule_id} cites")
    return f"({named}) -> {' and '.join(nouns)} disagree; {settle}"


def _declarations_at(cfg, revision):
    """The intent declarations of a commit, by id, as the static scan reads them (`cache.scan` over that commit's
    intent files; no code runs)."""
    from .cache import scan
    from .history import _texts
    return _held(cfg, revision, 'intent', lambda: scan(cfg, _texts(cfg, revision, cfg.rel(cfg.intent)))['rules'])


def source_state(engine, declaration, quote=None):
    """(state, reason) of an intent declaration's source for the engine's verdict: 'ok'; 'grey' for a source that
    cannot be confirmed (a missing request, an unlisted document, an assumption, ...); 'red' when this change broke it;
    'before' when the same citation (the declaration's source and quote unchanged) already failed at the session's
    baseline (`engine.baseline`), judged with that commit's archive, documents and authority_docs (design 4.7, D28).
    Judged so are every failure of a strict source (`rule.<id>`, `R74 "words"`) and a quote gone or a request no
    longer current of the forms `owner` and `doc`; a request stored in this task that supersedes or retires the cited
    one makes it red (D27). Without a baseline nothing is compared (D13): a strict source is grey, and the intent
    forms keep their 4.2.1 colours. A gone quote is red, and the rest are grey. A citation that has the same text as
    before but whose state at the baseline is not known,
    as that commit's document holds its words but its pyproject.toml cannot be read for authority_docs (`_doc_problem`),
    is grey with both texts (`unknown_at_baseline`)."""
    cfg = engine.m.cfg
    src = parse(declaration.source)
    valid, reason = authority(src, cfg, engine.archive, quote)
    if valid:
        return 'ok', reason
    judged = src.strict or src.kind in ('owner', 'doc') and ('quote gone' in reason or 'no longer current' in reason)
    if not judged:
        return 'grey', reason
    if engine.baseline is None:
        return ('red' if not src.strict and 'quote gone' in reason else 'grey'), reason
    if src.strict:
        what, step = _problem(src, cfg, engine.archive, baseline=engine.baseline)
        reason = f'{what} -> {step}'
    old = _declarations_at(cfg, engine.baseline).get(declaration.id)
    if old is None or old['source'] != declaration.source or old.get('quote') != quote:
        return 'red', reason
    from flowguard.structure.store import UnreadableConfig
    try:
        failed = _problem(src, cfg, engine.archive, revision=engine.baseline, quote=quote) is not None
    except UnreadableConfig as error:
        return 'grey', unknown_at_baseline(reason, error)
    return ('before' if failed else 'red'), reason


def unknown_at_baseline(reason, error):
    """The reason of a source that does not hold now (`reason`, `what -> step`) whose state at the baseline is not
    known, as the baseline's document holds its words but the baseline's pyproject.toml cannot be read for
    authority_docs (`_doc_problem`, `_authority_docs`: the UnreadableConfig `error`):
    not compared there, so neither red nor before, as a source without a baseline is grey (D13). The block sums it up
    by the file's text, as the map checks' line of that file (`not compared: 2 items: source rule.exact-add and the
    files this change takes out of the map (baseline pyproject.toml: tool.flowguard is a string)`); `show --last` adds
    what is wrong now: `...; whether this change broke it is not known: AGENTS.md does not contain "..." -> quote the
    document exactly`."""
    return f'{error}; whether this change broke it is not known: {reason}'


# ---- the catalog's findings for the static checks ---------------------------------------------------------------

FUNCTION_VALUES = ('arrow_function', 'function_expression', 'function', 'generator_function')


def _declarations(path, data, symbol, *, type_aliases=True):
    """The module-level declarations of `symbol` in one TS/JS or Python source (`data`, its bytes) that a site may
    name as a constant, whatever its value (design 4.4), each as a fingerprint an edit of it changes and formatting or
    a comment does not: in TS/JS each `const`, `let` or `var` declarator of that name whose value is no function (a
    function is found on the map as a function site), or a type alias when no value declaration uses the name.
    In Python each assignment to it at the top level, also in an
    `if`, `try` or `with` block there, as the map reads a module's constants. A Python source that does not parse
    raises SyntaxError (the caller asks the map first)."""
    from flowguard.map.common import read_source
    from flowguard.map.inventory import syntax_tree
    from ..structure.readers.common import parse
    from ..structure.readers.registry import language_for
    if language_for(path) != 'python':
        source, tree = parse(data, language_for(path))
        return _ecma_declarations(tree, source, symbol, type_aliases=type_aliases)
    return _python_declarations(syntax_tree(read_source(Path(path), data=data)), symbol)


def _ecma_declarations(tree, source, symbol, *, type_aliases):
    from ..structure.readers.common import fingerprint, text
    from ..structure.readers.ecma import unwrap
    found = []
    aliases = []
    for statement in tree.root_node.named_children:
        inner = statement.child_by_field_name('declaration') if statement.type == 'export_statement' else statement
        if inner is None:
            continue
        if type_aliases and inner.type == 'type_alias_declaration':
            name = inner.child_by_field_name('name')
            if name is not None and text(name, source) == symbol:
                aliases.append('type ' + fingerprint(inner, source))
        if inner.type not in ('lexical_declaration', 'variable_declaration'):
            continue
        for item in inner.named_children:
            name, value = item.child_by_field_name('name'), unwrap(item.child_by_field_name('value'))
            if item.type == 'variable_declarator' and name is not None and name.type == 'identifier' \
                    and text(name, source) == symbol and (value is None or value.type not in FUNCTION_VALUES):
                found.append(inner.children[0].type + ' ' + fingerprint(item, source))
    return found or aliases


def _python_declarations(tree, symbol):
    import ast
    found = []
    todo = list(reversed(tree.body))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.If, ast.Try, ast.TryStar, ast.With)):
            todo.extend(reversed([*node.body, *(statement for handler in getattr(node, 'handlers', ()) for statement in handler.body),
                                  *getattr(node, 'orelse', ()), *getattr(node, 'finalbody', ())]))
        elif isinstance(node, ast.Assign) or isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store) and part.id == symbol
                   for target in targets for part in ast.walk(target)):
                found.append(ast.dump(node))
    return found


def _declaration_edited(change, path, symbol, now):
    """Whether this change edits the one declaration of constant `symbol` in `path` (fingerprint `now`): the file
    is new, its baseline did not parse, or its baseline declarations of that name are not just that one."""
    from ..structure.readers.registry import language_for
    if change is None or not change.baseline or path not in change.files:
        return False
    old = {new: old for old, new in change.renamed().items()}.get(path, path)
    data = change.graph._baseline_bytes(change.baseline, old)
    if data is None or language_for(old) == 'python' and change.old_facts(old).get('parse_error'):
        return True
    return _declarations(old, data, symbol) != [now]


def _plain(path, symbol):
    """Whether a site's symbol is a plain name of a Python or TS/JS file: a constant site may name its module-level
    declaration (`_declarations`), which a file that does not parse cannot give."""
    from ..structure.readers.registry import ECMA, language_for
    return '.' not in symbol and language_for(path) in ('python', *ECMA)


def _code_site_names(path, symbol, functions, constants, declarations, *, type_aliases=False):
    if _plain(path, symbol):
        return functions, declarations(type_aliases=type_aliases and not functions)
    return functions + constants, []


def _python_enum(path, signature, raw):
    from ..structure import decide
    from .anchors import _ENUM_BASES

    return path.endswith('.py') and (raw.get('enum') or
                                      bool({base.rpartition('.')[2] for base in decide.class_bases(signature or '')} & _ENUM_BASES))


def _prisma_named_blocks(schema, symbol):
    return [block for block in (*schema['models'], *schema['enums']) if block['name'] == symbol]


def _site_names(path, symbol, functions, constants, declarations, schemas, models, class_field, *, review_types=None):
    """(functions, declarations, fields, tables): what one `path:symbol` site names in one version of its file, the one
    reading of a site's symbol for the map now (`site_resolver`) and for the baseline (`_named_at_baseline`); the site
    names one declaration when the first three hold one item in all. `functions` maps the declared name of each
    function or method of the file (`anchors._Positions`) to its ids; `constants` are the ids of the file's constant
    nodes whose qualified name is the symbol, counted as functions for a dotted symbol or a file of another language;
    `declarations()` gives a plain name's module-level declarations (`_declarations`; the caller has refused a file
    that does not parse, `_plain`); `schemas` are the file's Prisma or SQL schema facts and `models()` the Prisma
    models a SQL site may name a table or column through (`_sql_site`); `class_field(model, name)` says whether a
    class of the file named `model` has its field `name` written, as the map binds writes to it. `tables` are the
    tables and columns the file's SQL statements name (`sql.named`)."""
    from ..structure.readers.sql import named as named_sql
    found, declared = _code_site_names(path, symbol, list(functions.get(symbol, ())), constants, declarations,
                                      type_aliases=review_types is not None)
    model, dot, name = symbol.rpartition('.')
    sql = [schema for schema in schemas if schema['kind'] == 'sql']
    fields = [symbol for schema in schemas if schema['kind'] == 'prisma' for item in schema['models']
              if dot and item['name'] == model and any(column['name'] == name for column in item['fields'])]
    tables = {}
    for schema in sql:
        tables.update(named_sql(schema))
    if review_types is not None and not dot:
        fields += [symbol for schema in schemas if schema['kind'] == 'prisma'
                   for _ in _prisma_named_blocks(schema, symbol)]
    if sql:
        fields += sorted(_sql_site(tables, symbol, models()))
    if dot and not fields and '.' not in model and class_field(model, name):
        fields.append(symbol)
    if review_types is not None and not schemas:
        found = [*found, *review_types()]
    return found, declared, fields, tables


def _named_at_baseline(change, site):
    """Whether `site` named exactly one declaration at the change's baseline: `_site_names` read on the facts the
    map's extractor reads from its file's baseline bytes (`Change.old_facts`, the same record for a file this change
    leaves alone, whose map record holds its nodes apart), the module-level declarations of those bytes, the
    baseline's Prisma models and its writes (`Change.baseline_writes`). A file this change's exclude takes out of the
    map (`Change.newly_excluded`) is read with the module the baseline's map gave it, as `owners.loosened` reads its
    agreements, and its own writes join the baseline's (which read the map for a file the change leaves alone). A
    document's path alone named that document when the baseline held it; a file absent there, one the
    map did not read, or one whose baseline does not parse for a plain name named nothing. Read only for a broken rule
    site that the rule already had at the baseline (`catalog_sites`)."""
    from flowguard.map.common import is_test_file
    from ..structure.api import _schema_rows_of
    from .anchor_syntax import _declared_name
    graph = change.graph
    path, colon, symbol = site.rpartition(':')
    if not colon:
        return graph._baseline_bytes(change.baseline, site) is not None
    excluded = change.newly_excluded()[0]
    facts = graph._baseline_facts(change.baseline, path, excluded[path], is_test_file(path)) if path in excluded \
        else change.old_facts(path)
    if not facts or _plain(path, symbol) and facts['parse_error']:
        return False
    module, nodes = facts['module'], facts['nodes']
    functions = {}
    for node in nodes:
        if node['kind'] in ('function', 'method'):
            functions.setdefault(_declared_name(path, node['qual'], node['raw']), []).append(f'{module}:{node["qual"]}')
    constants = [f'{module}:{symbol}' for node in nodes if node['kind'] == 'const' and node['qual'] == symbol]

    def declarations(*, type_aliases):
        return _declarations(path, graph._baseline_bytes(change.baseline, path), symbol, type_aliases=type_aliases)

    def class_field(model, name):
        if not any(node['kind'] == 'class' and node['qual'] == model for node in nodes):
            return False
        rows = list(change.baseline_writes(symbol))
        if path in excluded:        # no map holds its writes now; its baseline facts give those it made then
            rows += graph.writes(symbol, facts=[dict(facts, file=path)], definitions=change.baseline_definitions())
        return any(row['model'] == model and row['field'] == name for row in rows)
    found, declared, fields, _ = _site_names(path, symbol, functions, constants, declarations,
                                             [schema for _, schema in _schema_rows_of([(path, facts)])],
                                             lambda: change.baseline_definitions().models, class_field)
    return len(found) + len(declared) + len(fields) == 1


def site_resolver(graph, change=None):
    """`resolve(site)` -> (nodes, files, problem) of one `path:symbol` site on the map, as `catalog_sites` reads a
    known.toml or rules.toml site and `docs` a Markdown file's `about` marker (one reading of a site for all). A site that is a
    Markdown file's path alone (`docs/setup.md`) names that document: no node, the file itself. `problem` is '' when
    the site names exactly one function, method, object.method, constant or Model.field of its file; on a .sql file,
    one table or table.column its statements name (`_sql_site`). `text_edits=False` leaves a function's comment
    and whitespace edits out of its file evidence without changing how other kinds of site are resolved.
    With `include_writers=False`, navigation gets only nodes named by the site, without a field's writers."""
    from .anchors import _agreement_positions
    from .owners import row_function
    modules, errors = {}, {}
    for path, module, error in graph.con.execute('SELECT path, module, parse_error FROM file'):
        modules[path], errors[path] = module, error
    positions = _agreement_positions(graph, modules)
    schemas = {}
    for schema in graph.schemas():
        schemas.setdefault(schema['file'], []).append(schema)
    written = {}

    def writes(symbol):
        if symbol not in written:
            written[symbol] = graph.writes(symbol, fold=False)
        return written[symbol]

    def resolve(site, *, text_edits=True, include_writers=True, review=False):
        nodes, files = set(), set()
        path, colon, symbol = site.rpartition(':')
        if not colon and site.endswith('.md'):
            if not (graph.root / site).is_file():
                problem = (f'{site} was deleted in this change' if change and change.baseline
                           and graph._baseline_bytes(change.baseline, site) is not None
                           else f'no such document in this repository')
                return nodes, files, f'site {site}: {problem}'
            return nodes, {site}, ''
        if problem := _retired_site_problem(site, path):
            return nodes, files, problem
        module = modules.get(path)
        if module is None:
            if not (graph.root / path).is_file():
                problem = (f'{path} was deleted in this change' if change and change.baseline
                           and graph._baseline_bytes(change.baseline, path) is not None
                           else f'{path} is not a file of this repository')
                return nodes, files, f'site {site}: {problem}'
            return nodes, files, f'site {site}: the map reads no {path} (excluded, or no source or schema file)'
        mapped = [row[0] for row in graph.con.execute("SELECT id FROM node WHERE module=? AND kind='const' AND qual=?",
                                                      (module, symbol))]
        if _plain(path, symbol) and errors[path]:
            return nodes, files, f'site {site}: {path} does not parse ({errors[path]})'

        def class_field(model, name):
            return bool(graph.con.execute("SELECT 1 FROM node WHERE module=? AND kind='class' AND qual=?",
                                          (module, model)).fetchone()) \
                and any(row['model'] == model and row['field'] == name for row in writes(symbol))

        def declarations(*, type_aliases):
            return _declarations(path, (graph.root / path).read_bytes(), symbol, type_aliases=type_aliases)

        def types():
            return [ident for ident, in graph.con.execute(
                "SELECT id FROM node WHERE file=? AND kind IN ('class', 'interface', 'enum') AND qual=?", (path, symbol))]

        found, declared, fields, tables = _site_names(
            path, symbol, positions[module], mapped, declarations, schemas.get(path, ()), graph._models, class_field,
            review_types=types if review else None)
        sql = any(schema['kind'] == 'sql' for schema in schemas.get(path, ()))
        dot = '.' in symbol
        count = len(found) + len(declared) + len(fields)
        if count != 1:
            extra = ''
            if not count:
                previous = f'{module}:{symbol}'
                moved, unchanged = change.moves().get(previous, ('', False)) if change else ('', False)
                if unchanged and (current := graph.node(moved)):
                    extra = f'; its code is now {current["qual"]} ({current["file"]}:{current["line"]})'
                elif '.' not in symbol:
                    members = sorted(qual for qual in positions[module] if qual.endswith('.' + symbol))
                    if len(members) == 1:
                        extra = f'; {path}:{members[0]} is the one member of that name'
                    elif members:
                        extra = '; members of that name: ' + ', '.join(f'{path}:{member}' for member in members)
            problem = f'site {site} names ' + (f'{count} declarations' if count else 'nothing') + f' in {path}'
            if extra:
                return nodes, files, problem + extra
            return nodes, files, (problem + ': '
                                  + ('name one table or table.column of that file' + ('' if tables else
                                                                                      ' (the map reads no table statement in it)')
                                     if sql else 'name one function, object.method, constant or Model.field of that file'))
        if found:
            nodes.update(found)
            if text_edits and change is not None and change.baseline and path in change.files and any(map(change.edited, found)):
                files.add(path)
        elif declared:
            if mapped:
                nodes.update(mapped)
            elif _declaration_edited(change, path, symbol, declared[0]):
                files.add(path)
        else:
            # A table site (no dot) is written by the rows of that table or model, never by a field of that name.
            def held(rows):
                return [row for row in rows if dot or symbol.casefold() in
                        {str(row.get('model') or '').casefold(), str(row.get('table') or '').casefold()}]
            if include_writers:
                nodes.update(row_function(row) for row in held(writes(symbol)))
                if change is not None and change.baseline:
                    nodes.update(row_function(row) for row in held(change.baseline_writes(symbol)))
            files.add(path)
        return nodes, files, ''
    return resolve


def _pin_digest(value):
    return sha256_bytes(json.dumps(value, sort_keys=True).encode('utf-8'))


def _pin_facts(value):
    """Schema facts without their locations or the reader's raw block hashes."""
    if isinstance(value, dict):
        return {key: _pin_facts(item) for key, item in value.items() if key not in ('line', 'end', 'offset', 'fp')}
    if isinstance(value, list):
        return [_pin_facts(item) for item in value]
    return value


def _sql_pin_order(rows, source):
    """The schema keeps CREATE and change rows separately. Read their order within a shared line only when needed."""
    creates = {row['line'] for row in rows if row['verb'] == 'create'}
    tied = creates & {row['line'] for row in rows if row['verb'] != 'create'}
    if not tied:
        return sorted(rows, key=lambda row: row['line']) or None

    from collections import defaultdict, deque
    from ..structure.readers.sql import line_of, statements

    def key(line, row):
        return line, row['verb'], row['schema'], row['table']

    data = source()
    if data is None:
        return None
    text = normalize_newlines(data).decode('utf-8-sig', errors='replace')
    offsets = defaultdict(deque)
    for row in statements(text):
        line = line_of(text, row['offset'])
        if line in tied and row['verb'] in ('create', 'copy', 'alter', 'drop'):
            offsets[key(line, row)].append(row['offset'])
    ordered = []
    for row in rows:
        line = row['line']
        if line not in tied:
            ordered.append(((line, 0), row))
        elif held := offsets.get(key(line, row)):
            ordered.append(((line, held.popleft()), row))
        else:
            return None
    if any(offsets.values()):
        return None
    return [row for _, row in sorted(ordered, key=lambda item: item[0])]


def _sql_pin_facts(schema, symbol, models, source):
    from ..structure.readers.sql import named

    creates = [dict(row, table=row['name'], verb='create') for row in schema['tables']]
    rows = _sql_pin_order(creates + schema['changes'], source)
    if not rows or not symbol:
        return rows
    matches = _sql_site_parts(named(schema), symbol, models())
    if len(matches) != 1:
        return None
    table, column = next(iter(matches))
    rows = [row for row in rows if table in (row['table'].casefold(), row.get('rename', '').casefold())]
    if len({row['schema'].casefold() for row in rows}) != 1:
        return None                     # the short name cannot identify two qualified tables
    if column:
        def column_facts(row):
            fields = {key: [item for item in row[key] if item['name'].casefold() == column]
                      for key in ('columns', 'add', 'retype') if key in row}
            for key in ('checks', 'ranges'):
                if key in row:
                    fields[key] = [item for item in row[key] if item['column'].casefold() == column]
            if 'drop' in row:
                fields['drop'] = [name for name in row['drop'] if name.casefold() == column]
            if any(fields.values()) or row['verb'] != 'alter' or 'rename' in row:
                return dict(row, **fields)
            return None
        rows = [part for row in rows if (part := column_facts(row)) is not None]
    return rows or None


def _schema_pin(schema, symbol, models, source, *, review=False):
    if schema['kind'] == 'sql':
        facts = _sql_pin_facts(schema, symbol, models, source)
    elif symbol and (not review or '.' in symbol):
        model_name, _, field_name = symbol.rpartition('.')
        fields = [[model['kind'], model['name'], model['table'], field] for model in schema['models']
                  if model['name'] == model_name for field in model['fields'] if field['name'] == field_name]
        facts = fields[0] if len(fields) == 1 else None
    elif symbol:
        blocks = _prisma_named_blocks(schema, symbol)
        facts = blocks[0] if len(blocks) == 1 else None
    else:
        facts = schema['models'] + schema['enums'] or None
    return _pin_digest(_pin_facts(facts)) if facts is not None else None


_PIN_NODE_KINDS = ('function', 'method', 'class', 'const', 'interface', 'enum')


def _pin_node_data(raw):
    from ..structure import store
    return raw if isinstance(raw, dict) else store.unpack(raw)


def _file_pin(rows, language):
    from functools import cache
    from ..structure.api import _ANONYMOUS_POSITION
    from ..structure.readers.registry import ECMA

    if not rows:
        return None
    if language not in ECMA:
        return _pin_digest(sorted((qual, fp) for qual, _, fp, _ in rows))
    # A duplicate declaration can acquire a line suffix on itself or an enclosing scope. Rebuild its name from
    # the exact scope recorded by the reader. Anonymous callbacks use the same spelling as the map's move check.
    positional = {qual: _pin_node_data(raw) for qual, kind, _, raw in rows
                  if kind != 'const' and '@' in qual}

    @cache
    def stable(qual):
        if found := positional.get(qual):
            scope, declared = found['scope'], found['declared_qual']
            if scope:
                return stable(scope) + _ANONYMOUS_POSITION.sub('<anonymous>', declared[len(scope):])
            return _ANONYMOUS_POSITION.sub('<anonymous>', declared)
        return _ANONYMOUS_POSITION.sub('<anonymous>', qual)

    return _pin_digest(sorted((stable(qual), fp) for qual, _, fp, _ in rows))


def _code_pin(path, symbol, rows, source, *, review=False):
    from ..structure.readers.registry import ECMA, language_for
    from .anchor_syntax import _declared_name

    language = language_for(path)
    if not symbol:
        return _file_pin(rows, language)
    kinds = ('function', 'method', 'class', 'interface', 'enum') if review else ('function', 'method', 'class')
    candidates = [fp for qual, kind, fp, raw in rows if kind in kinds
                  and (_declared_name(path, qual, _pin_node_data(raw)) if language in ECMA else qual) == symbol]
    constants = [fp for qual, kind, fp, _ in rows if kind == 'const' and qual == symbol]

    def declarations(*, type_aliases):
        data = source()
        return _declarations(path, data, symbol, type_aliases=type_aliases) if data is not None else None

    candidates, declared = _code_site_names(path, symbol, candidates, constants, declarations, type_aliases=review)
    if declared is None or len(candidates) + len(declared) != 1:
        return None
    if candidates:
        return candidates[0]
    return constants[0] if constants else _pin_digest(declared[0])


def _matching_pin_bytes(file, digest, read):
    data = read(file)
    return data if content_digest(file, data=data) == digest else None


def _prisma_inputs_match(graph, read_current):
    """A model alias can be introduced or made ambiguous by any eligible Prisma input."""
    from flowguard.map.inventory import list_files
    from ..structure.readers.registry import SUFFIXES, language_for
    from ..structure.store import mapped

    suffixes = tuple(suffix for suffix, language in SUFFIXES.items() if language == 'prisma')
    paths = [path for path in list_files(graph.root, fresh=True, suffixes=suffixes)
             if language_for(path) == 'prisma']
    current = mapped(graph.root, paths)
    if set(current) != {path for path, _ in graph._schema_rows() if language_for(path) == 'prisma'}:
        return False
    for path in current:
        held = graph.con.execute('SELECT sha FROM file WHERE path = ?', (path,)).fetchone()
        if held is None or _matching_pin_bytes(graph.root / path, held[0], read_current) is None:
            return False
    return True


def live_site_pins(graph):
    """A pulled comparison shares source reads and a lazy Prisma inventory in this map view."""
    from functools import cache, partial

    read_current = cache(Path.read_bytes)
    verify_prisma = cache(partial(_prisma_inputs_match, graph, read_current))
    return partial(site_pin, graph, read_current=read_current, verify_prisma=verify_prisma)


def site_pin(graph, site, *, read_current=None, verify_prisma=None, review=False):
    """The mapped source fingerprint of a site, or None when no unique declaration can be pinned.

    A named code declaration keeps its map fingerprint, or the semantic stamp of an unindexed constant.
    Whole files use only real declarations. A schema site uses its own fact rows, regardless of their positions
    or which functions write it. A pulled comparison supplies a shared read_current to verify the mapped file
    and, for a named SQL site, its mapped model inputs. Other callers keep the map snapshot and verify any
    additional bytes they need.
    """
    from ..structure.readers.registry import SCHEMA_LANGUAGES, language_for

    path, colon, symbol = site.rpartition(':')
    path, symbol = (path, symbol) if colon else (site, '')
    held = graph.con.execute('SELECT parse_error, sha FROM file WHERE path = ?', (path,)).fetchone()
    if held is None or held[0] or colon and not symbol:
        return None

    file = graph.root / path
    snapshot = None

    def source():
        if snapshot is not None:
            return snapshot
        return _matching_pin_bytes(file, held[1], read_current or Path.read_bytes)

    if read_current is not None:
        snapshot = source()
        if snapshot is None:
            return None
    language = language_for(path)
    if language in SCHEMA_LANGUAGES:
        schemas = graph._schema_rows()
        rows = [schema for file, schema in schemas if file == path]
        if len(rows) != 1 or not rows[0]:
            return None
        if language == 'sql' and symbol and verify_prisma is not None and not verify_prisma():
            return None
        return _schema_pin(rows[0], symbol, graph._models, source, review=review)
    slots = ','.join('?' * len(_PIN_NODE_KINDS))
    rows = graph.con.execute(f'SELECT qual, kind, fp, raw FROM node WHERE file = ? AND kind IN ({slots})',
                             (path, *_PIN_NODE_KINDS)).fetchall()
    return _code_pin(path, symbol, rows, source, review=review)


def historical_site_pin(graph, revision, site, module, models, *, review=False):
    """Apply the same site projection to the map's facts and bytes from one immutable revision."""
    from flowguard.map.common import is_test_file
    from ..structure.readers.registry import SCHEMA_LANGUAGES, language_for

    path, colon, symbol = site.rpartition(':')
    path, symbol = (path, symbol) if colon else (site, '')
    language = language_for(path)
    if language is None or colon and not symbol:
        return None
    facts = graph._baseline_facts(revision, path, module, is_test_file(path))
    if not facts or facts['parse_error']:
        return None

    def source():
        return graph._baseline_bytes(revision, path)

    if language in SCHEMA_LANGUAGES:
        return _schema_pin(facts['schema'], symbol, models, source, review=review)
    rows = [(node['qual'], node['kind'], node['fp'], node.get('raw', {}))
            for node in facts['nodes'] if node['kind'] in _PIN_NODE_KINDS]
    return _code_pin(path, symbol, rows, source, review=review)


def site_navigation(graph, catalog):
    """Validated explicit places and declaration IDs. A Known entry with a broken site cannot supply a call link."""
    entries = [(f'{table}.{entry.id}', entry.sites)
               for table, records in (('rule', catalog.rules), ('known', catalog.known))
               for entry in records.values() if entry.sites and (table == 'rule' or entry.act != 'reviewed')]
    if not entries:
        return {}
    resolve = site_resolver(graph)
    held = {}
    navigation = {}
    for name, sites in entries:
        valid = {}
        for site in sites:
            if site not in held:
                nodes, _, problem = resolve(site, include_writers=False)
                held[site] = None if problem else frozenset(nodes)
            if held[site] is not None:
                valid[site] = held[site]
        if valid and (name.startswith('rule.') or len(valid) == len(set(sites))):
            navigation[name] = valid
    return navigation


def site_neighbors(calls, nodes):
    """The direct callees and callers of the given declarations, using only the map's resolved edges."""
    down, up = calls
    return (set().union(*(down.get(node, ()) for node in nodes)),
            set().union(*(up.get(node, ()) for node in nodes)))


def named_test(graph, name):
    """(node, '') of the pytest test a `calibrated_by=` name names (`parse_test_name`): the test function or method of
    its file on the map, each class part a class directly holding the next part; the `[parameter id]` is left to the
    run, as pytest makes the ids when it collects. The path is read as the run reads it, from the project root, so
    `./x`, `a/../b` and an absolute path inside the project name the file of its project-relative path, which is then
    looked up on the map as a site's file is (`site_resolver`). Else (None, what is unresolved): a member may not
    be declared in the source map even though pytest collects it; a file outside the project, missing, excluded or not parsed says
    so. Not looked up, and said so: a name in a file that is no Python file (a Vitest `file::describe > name` is parsed,
    and the Vitest run checks it), and a name that is no function or method (a doctest's `module.function`, an item a
    plugin collects). A test inherited from a base class or imported by a test module may not be on the map."""
    from ..structure.readers.registry import language_for
    named, problem = parse_test_name(name)
    if problem:
        return None, problem
    root = Path(graph.root).resolve()
    # A looped test alias is an unresolved input, so resolve real paths without raising on inaccessible links.
    file = Path(os.path.realpath(root / named.path))
    if not file.is_relative_to(root):
        return None, f'{name} names a file outside the project'
    path = file.relative_to(root).as_posix()
    if language_for(path) != 'python':
        return None, f'{name}: {path} is no Python file, so the map does not look the test up'
    if not all(part.isidentifier() for part in named.names):
        return None, (f'{name} names no function or method of {path}, so the map does not look it up '
                      '(a doctest, or an item a plugin collects)')
    row = graph.con.execute('SELECT parse_error FROM file WHERE path=?', (path,)).fetchone()
    if row is None:
        if not os.path.isfile(file):
            return None, f'{name}, which does not exist: {path} is not a file of this repository'
        return None, f'{name}: the map reads no {path} (excluded, or no source file)'
    if row[0]:
        return None, f'{name}: {path} does not parse ({row[0]})'
    quals = ['.'.join(named.names[:end]) for end in range(1, len(named.names) + 1)]
    found = {qual: (ident, kind, holder) for ident, qual, kind, holder in graph.con.execute(
        f'SELECT id, qual, kind, cls FROM node WHERE file=? AND qual IN ({",".join("?" * len(quals))})',
        (path, *quals))}
    # A class part is a class held by the part before it (a top-level class holds no `cls`); the test is a function or
    # method of the last class (`test` in a test file); a function nested in a function is no test.
    chain = [found.get(qual) for qual in quals]
    if all(item is not None and item[1] == 'class' and item[2] == (quals[index - 1] if index else '')
           for index, item in enumerate(chain[:-1])) \
            and chain[-1] is not None and chain[-1][1] in ('test', 'function', 'method') \
            and chain[-1][2] == (quals[-2] if len(quals) > 1 else ''):
        return graph.node(chain[-1][0]), ''
    return None, f'{name} is not declared in the source map (pytest collection may supply it)'


def _sql_site(tables, symbol, models):
    return {f'{table}.{column}' if column else table for table, column in _sql_site_parts(tables, symbol, models)}


def _sql_site_parts(tables, symbol, models):
    """The tables (`table`) or columns (`table.column`) of one SQL file that a site's symbol names, by the names its
    statements spell (`sql.named`, casefolded as SQL compares them) or through the Prisma model mapped to that table
    and the field mapped to that column (`Assignment.fteShare` for `assignments.fte_share`)."""
    head, dot, tail = symbol.rpartition('.')
    found = set()
    for key, (table, columns) in tables.items():
        model = models.table_model(table)
        if not dot:
            if symbol.casefold() == key or model == symbol:
                found.add((key, ''))
            continue
        if head.casefold() == key and tail.casefold() in columns:
            found.add((key, tail.casefold()))
        elif model == head:
            field = models.field(model, tail)[0]
            if field is not None and str(field.get('column') or tail).casefold() in columns:
                found.add((key, str(field.get('column') or tail).casefold()))
    return found


def _possible_link(raw):
    """Cheap rejection only. A link always needs a real comment and an unambiguous declaration."""
    return b'flowguard:' in raw and b'rule' in raw and bool(re.search(r'flowguard:\s*rule\b', raw.decode('utf-8', 'replace')))


def may_have_pointers(cfg):
    """Keep a catalog-only lookup independent of building a map until it encounters a possible marker."""
    from flowguard.map.inventory import list_files
    from flowguard.structure.readers.registry import ECMA, SUFFIXES
    from flowguard.structure.store import mapped
    suffixes = tuple(ext for ext, language in SUFFIXES.items() if language in ('python', *ECMA))
    paths = mapped(cfg.root, list_files(cfg.root, suffixes=suffixes))
    return any(_possible_link((cfg.root / path).read_bytes()) for path in paths)


def _previous_pointers(change, current):
    """Reuse unchanged links. Look at the original bytes for a deletion, exclusion or staged rename."""
    from flowguard.structure.readers.registry import ECMA, language_for
    from flowguard.structure.store import _is_test
    graph = change.graph
    removed, exclusions = change.newly_excluded()
    paths = change.baseline_paths()
    added = change.newly_included(current.keys() | paths)
    previous = {file: links for file, links in current.items() if file not in added}
    unknown = {}
    for file in sorted((paths | removed.keys()) - added):
        language = language_for(file)
        if language not in ('python', *ECMA):
            continue
        previous.pop(file, None)
        raw = graph._baseline_bytes(change.baseline, file)
        if not raw or not _possible_link(raw):
            continue
        if file in removed and language in ECMA and not graph.capabilities()['languages'].get(language, {}).get('parsed'):
            unknown[file] = 'excluded file has a possible link and no active reader'
            continue
        module = removed.get(file) or change.module(file)
        facts = graph._baseline_record(change.baseline, file, module, ('rule_pointers', 'parse_error'), _is_test(file))
        if facts.get('parse_error'):
            unknown[file] = 'cannot parse the earlier declaration'
        elif facts.get('rule_pointers'):
            previous[file] = facts['rule_pointers']
    if previous:
        for file, error in graph.con.execute("SELECT path, parse_error FROM file WHERE parse_error != ''"):
            if error and file in previous:
                unknown[file] = 'cannot parse the current declaration'
    if exclusions:
        unknown.update(dict.fromkeys(previous, '; '.join(exclusions[0].detail)))
    return previous, unknown


def _test_name(cfg, data, change):
    """Static file and name patterns only. Selection, parameter IDs and execution belong to pytest."""
    from .deps import _patterns, test_scope
    from flowguard.structure.store import project_config, UnreadableConfig
    keys = ('python_files', 'python_functions', 'python_classes', 'testpaths', 'norecursedirs')
    types = {'ini_options': 'a table', **{'ini_options.' + key: 'a string or an array' for key in keys}}
    options = project_config(cfg.root, data=data, section='pytest', keys=types).get('ini_options', {})
    for key in keys:
        if not all(isinstance(item, str) and item for item in _patterns(options, key, [])):
            raise UnreadableConfig(f'pyproject.toml: pytest {key} needs nonempty string patterns')
    within = test_scope(cfg, options=options, change=change)
    functions = _patterns(options, 'python_functions', ['test'])
    classes = _patterns(options, 'python_classes', ['Test'])

    def fits(label, patterns):
        return any(label.startswith(pattern) or fnmatch.fnmatchcase(label, pattern) for pattern in patterns)

    def name(file, link):
        parts = link['name'].split('.')
        if not within(file):
            return False, ''
        if ((len(parts) == 1 or len(parts) == 2 and link['method'] and fits(parts[0], classes))
                and fits(parts[-1], functions)):
            return True, '::'.join(parts)
        return True, ''
    return name


NO_TEST_NAME = 'no statically named test at this comment'


def _linked(cfg, found, rows, *, change=None):
    """Return a copy. Only production links participate in location checks or loosening."""
    from flowguard.structure.store import _is_test, UnreadableConfig

    if not rows:
        return found, {}
    sites, tests, broken, unknown = {}, {}, {}, {}
    python = {file for file in rows if file.endswith('.py')}
    if python:
        data = (change.graph._baseline_bytes(change.baseline, 'pyproject.toml') or b'') if change else None
        try:
            test_name = _test_name(cfg, data, change)
        except UnreadableConfig as error:
            if not change:
                raise
            unknown = dict.fromkeys(python, str(error))
    for file in sorted(rows):
        for link in rows[file]:
            identifier, problem, name = link['id'], link['problem'], link['name']
            if not problem and identifier not in found.rules:
                problem = 'no current rule with this id'
            test = link['test']
            if not problem:
                if file in unknown:
                    continue
                is_test, test = test_name(file, link) if file in python else (False, test)
                if (_is_test(file) or is_test) and not test:
                    problem = NO_TEST_NAME
            if problem:
                broken.setdefault((file, identifier, name or test, problem), []).append(link['line'])
            elif test:
                tests.setdefault(identifier, []).append(f'{file}::{test}')
            else:
                sites.setdefault(identifier, set()).add(f'{file}:{name}')
    rules = dict(found.rules)
    for identifier, links in sites.items():
        rule = rules[identifier]
        rules[identifier] = replace(rule, sites=tuple(dict.fromkeys((*rule.sites, *sorted(links)))))
    return replace(found, rules=rules, test_links=tests, unknown_links=unknown), broken


def linked_catalog(cfg, graph, current, *, change=None, previous=None):
    """Use the same snapshot for navigation, checks and removals. Never mutate the cached catalogs."""
    rows = graph._stored_parts('rule_pointers')['rule_pointers']
    current, broken = _linked(cfg, current, rows)
    prior, unreadable = {}, set()
    compare = change is not None and change.baseline and previous is not None
    if compare and (rows or previous.rules):
        original, unknown = _previous_pointers(change, rows)
        unreadable = unknown.keys() - original.keys()
        previous, prior = _linked(cfg, previous, original, change=change)
        current = replace(current, unknown_links={**unknown, **previous.unknown_links})
    issues = list(current.issues)
    for key, numbers in broken.items():
        file, identifier, name, problem = key
        subject = f'rule.{identifier}' if identifier else 'rule'
        for i, line in enumerate(numbers):
            place = f'{file}:{line}'
            # Uncertain scope cannot hide a new typo when the old comments could be read.
            uncertain = file in unreadable or (problem == NO_TEST_NAME and file in current.unknown_links)
            new = compare and not uncertain and i >= len(prior.get(key, ()))
            issues.append(_input(f'rule-site:{subject}:{file}:{line}', subject, place, [f'{place} {problem}'],
                                 'correct the flowguard: rule ID comment or restore its rule', (file,), fresh=bool(new)))
    return replace(current, issues=issues), previous


def catalog_sites(graph, entries, change=None, *, semantic_rules=False, previous=None):
    """(entries, findings): the entries of known.toml and rules.toml with their sites resolved on the map by one
    resolver (`site_resolver`), and the findings of the sites that name no single function, method, object.method,
    constant or Model.field of their file. A Model.field is a field of a Prisma model of that file, or of a class the
    file declares that the map binds writes to (a Python class written as `order.status = ...`); on a .sql file a site
    names a table or table.column its statements name (`sql.named`; also as the Prisma Model.field mapped to it). A constant
    is any module-level declaration of a TS/JS or Python file (`_declarations`), whatever its value, or a constant
    node of the map. A Markdown file's path alone names that document. `nodes` holds the node of each function,
    method or constant site the map keeps a node for and, for a Model.field site, the functions that write that field
    (or table or table.column) now and (with `change`) at its baseline; `files` the schema or class file of
    each Model.field, table or table.column site, each
    document site, the file of each other constant site whose declaration this change edits, and the file of each
    function or method site whose text this change edits although its code is the same (a comment or blank line
    inside it: `Change.edited`) (D31: a site is touched when its node changes, or that file changes). For the notice
    of an edit governed by a rule, `semantic_rules` leaves out that text-only evidence for rules.

    A known entry (`Known`; a reviewed one is left out) with such a site is left out and gives one input finding,
    `known-entry:known.<id>`, red in every run (7.0). A rule (`CatalogRule`) stays in force: each site of it that
    names nothing is its own finding, `rule-site:rule.<id>:<site>`, with the same text and hints (`its code is now
    ...` where the map proves the code moved), red only when this change caused it (R126): it adds or edits that
    site, or the site named one declaration at the baseline (`_named_at_baseline`: this change renames, moves,
    deletes or excludes it); otherwise, and without a baseline, `before`, a line where this change touches the site's
    file, edits the rule's entry (`_rule_edited`) or takes the site's file out of the map (`Change.newly_excluded`), and
    with `--all`. Its other sites keep their resolution (`resolved`, in the order of `sites`)."""
    entries = [entry for entry in entries if isinstance(entry, CatalogRule) or entry.act != 'reviewed']
    if not entries:
        return [], []
    resolve = site_resolver(graph, change)
    resolved, issues = [], []
    then = None             # the rules as the baseline held them, read for the first rule site that names nothing
    excluded = {}           # with them, the files this change's exclude takes out of the map
    for entry in entries:
        rule = isinstance(entry, CatalogRule)
        nodes, files, problems, each, remaining = set(), set(), [], [], []
        for site in entry.sites:
            found, held, problem = resolve(site, text_edits=not (rule and semantic_rules))
            if problem:
                problems.append((site, problem))
            else:
                remaining.append(site)
            nodes.update(found)
            files.update(held)
            each.append((frozenset(found), frozenset(held)))
        for index, (site, problem) in enumerate(problems):
            if 'was deleted in this change' in problem:
                if len(entry.sites) == 1:
                    problem += f"; it was the {'rule' if rule else 'entry'}'s only site"
                else:
                    verb = 'remains' if len(remaining) == 1 else 'remain'
                    places = ': ' + ', '.join(remaining) if remaining else ''
                    problem += f'; {len(remaining)} of {len(entry.sites)} sites {verb}' + places
                problems[index] = site, problem
        if rule:
            for site, problem in problems:
                if then is None and change is not None and change.baseline:
                    then = (previous or catalog(change.cfg, change.baseline)).rules
                    excluded = change.newly_excluded()[0]
                before = then.get(entry.id) if then is not None else None
                caused = problem.endswith(RETIRED_SOURCE_REASON + ' -> ' + RETIRED_SOURCE_STEP) or (
                    then is not None and (before is None or site not in before.sites or _named_at_baseline(change, site)))
                file = site.rpartition(':')[0] or site
                touched = not caused and then is not None and (_rule_edited(before, entry) or file in excluded)
                issues.append(_input(f'rule-site:rule.{entry.id}:{site}', f'rule.{entry.id}', f'{RULES}:rule.{entry.id}',
                                     [problem], f'correct the sites of [rule.{entry.id}] in {RULES}',
                                     [RULES, file], fresh=caused, touched=touched))
            resolved.append(replace(entry, nodes=frozenset(nodes), files=frozenset(files), resolved=tuple(each)))
        elif problems:
            issues.append(_input(f'known-entry:known.{entry.id}', f'known.{entry.id}', f'{KNOWN}:known.{entry.id}',
                                 [problem for _, problem in problems], f'correct the sites of [known.{entry.id}] in {KNOWN}',
                                 [KNOWN]))
        else:
            resolved.append(replace(entry, nodes=frozenset(nodes), files=frozenset(files), resolved=tuple(each)))
    return resolved, issues


def _rule_edited(then, now):
    """Whether this change edits a rule's entry of rules.toml (`then` as the baseline held it): any key it saves, its
    text, source, `every_task` or sites; neither its line nor what the map resolves its sites to."""
    return replace(then, line=now.line, nodes=now.nodes, files=now.files, resolved=now.resolved) != now


def _rule_sites_touched(cfg, change, rules):
    """Whether this change touches `.flowguard/rules.toml` or a file a site of `rules` names (edits, deletes or
    renames it away, or its exclude takes it out of the map: `Change.newly_excluded`): only then, or with `--all`, does
    a run resolve rule sites (`findings`). rules.toml is compared with its newlines normalized (`normalize_newlines`),
    so a checkout that writes CRLF (Git's `core.autocrlf`) touches nothing. Without a baseline nothing is touched. A
    site bound through another file, a Model.field whose writes are elsewhere or a SQL site read through a Prisma model,
    is not touched by an edit of that other file alone; `--all` resolves it then."""
    from flowguard.map.common import normalize_newlines
    if not change.baseline:
        return False
    then, now = (_bytes_at(cfg, revision, RULES) for revision in (change.baseline, None))
    if (then is None) != (now is None) or then is not None and normalize_newlines(then) != normalize_newlines(now):
        return True
    paths = {site.rpartition(':')[0] or site for rule in rules for site in rule.sites}
    if paths & (change.files | set(change.newly_excluded()[0])):
        return True
    gone = {path for path in paths if not (cfg.root / path).exists()}      # a file renamed away is no path of `files`
    return bool(gone & change.baseline_paths())


def input_findings(cfg, mapped):
    """The input findings of rules.toml and known.toml that are red in every run, with or without a baseline or a
    source change (D4): an invalid file or entry (`catalog`), and a known entry with a site that names no single
    declaration on the map (`catalog_sites`). `mapped()` gives the map; it is read only when known.toml has valid
    entries whose sites need resolving, never for a rule's sites (those are resolved only where the map checks run,
    `findings`). A run whose map checks do not run (no baseline, no source change) reports these, as `findings` does
    where they run."""
    now = catalog(cfg)
    ordinary = [entry for entry in now.known.values() if entry.act != 'reviewed']
    if not ordinary:
        return list(now.issues)
    return [*now.issues, *catalog_sites(mapped(), ordinary)[1]]


def remaining_finding_sites(cfg, graph, issues):
    """Point from a stale known site to other current members of its own finding."""
    invalid = {issue.subject: issue for issue in issues if issue.name.startswith('known-entry:')
               and ('names nothing in' in issue.text or 'was deleted in this change' in issue.text)}
    if not invalid:
        return issues
    records = catalog(cfg).known
    by_name = {}
    for issue in issues:
        by_name.setdefault(issue.name, []).append(issue)
    updates = {}
    for subject, problem in invalid.items():
        entry = records.get(subject.removeprefix('known.'))
        if not entry or not entry.finding:
            continue
        sites = set()
        for finding in by_name.get(entry.finding, ()):
            for target, _, _, _ in finding.parts:
                node = graph.node(target) if target else None
                if node:
                    site = f'{node["file"]}:{node["qual"]}'
                    if site not in entry.sites:
                        sites.add(site)
        if sites:
            note = f'{entry.finding} still has: ' + ', '.join(f'--site {site}' for site in sorted(sites))
            updates[problem.name] = replace(problem, detail=(*problem.detail, note))
    return [updates.get(issue.name, issue) for issue in issues]


def _cited_files(source):
    """The files whose bytes a catalog source quotes: the request, also a choice's offer for a picked option, or the
    document."""
    if source.kind == 'picked':
        return ((REQUEST_DIR / (source.rids[0] + '.md')).as_posix(), offer_path(source.rids[0]).as_posix())
    return ((REQUEST_DIR / (source.rids[0] + '.md')).as_posix(),) if source.kind == 'request' else (source.path,)


def _source_issue(identifier, file, entry, source, what, step, fresh):
    """The `source:` finding of a catalog entry whose source does not hold; one file-level member, touched when the
    change touches the catalog file or the cited request or document."""
    from .health import Issue
    subject = f'source {identifier}'
    return Issue(f'source:{identifier}', 0, subject, f'{subject}: {what}', step, files=frozenset({file, *_cited_files(source)}),
                 family='source', subject=subject, parts=(('', f'{file}:{identifier}', what, step),),
                 fresh=frozenset({''}) if fresh else frozenset(), detail=(f'{identifier} source: {entry.source}',))


def findings(cfg, graph, change, *, everything=False):
    """The catalog's findings for `owners.static_findings`: the input findings of rules.toml and known.toml (an
    invalid file or entry, a known site that names no single declaration), one `source:` finding per rule or known
    entry whose source does not hold, the rule sites with their verified attribution (`Findings.rules`), and the valid
    known entries with their sites resolved (`Findings.known`). The
    sites of the rules are resolved only when this change touches rules.toml or a file one of them names, or with
    `everything` (`--all`; `_rule_sites_touched`): a site that names nothing is a `rule-site:` finding, red only when
    this change caused it (`catalog_sites`). A
    source finding is new (fresh, so red) unless the same source of the same entry already failed at the baseline,
    judged with that commit's archive, documents and authority_docs (design 4.7: a request stored in this task that
    supersedes or retires the cited one makes it new, D27); without a baseline none is new (D13). A source whose state
    at the baseline is not known, as that commit's document holds its words but its pyproject.toml cannot be read for
    authority_docs (`_doc_problem`, `unknown_at_baseline`), is one not compared line instead, never red nor before.
    Changes to recorded agreements are lines of their own kind, including removal of either catalog file."""
    from flowguard.structure.store import UnreadableConfig
    from .owners import Findings
    from .signals import RECORD_CHANGES, not_compared
    baseline = change.baseline
    present = catalog_files(cfg)
    now = working_catalog(change) if present else Catalog()
    compare = baseline and (present or any(_bytes_at(cfg, baseline, name) is not None for name in CATALOG_FILES))
    then, found = catalog(cfg, baseline) if compare else Catalog(), Findings()
    now, then = linked_catalog(cfg, graph, now, change=change, previous=then)
    for file, reason in now.unknown_links.items():
        found.lines.append(not_compared(f'rule links in {file}', [reason], places=(file,)))
    archive = shared_archive(cfg.root) if present else None
    words = {(table, entry.id): parse(entry.source, strict=True) for table, entries in (('rule', now.rules), ('known', now.known))
             for entry in entries.values() if entry.source}
    if archive is not None:
        archive.read([source.rids[0] for source in words.values() if source.rids])
    if compare:
        started = perf_counter()
        found.lines.extend(catalog_changes(cfg, baseline, before=then, current=now, archive=archive, graph=graph))
        found.phase_seconds[RECORD_CHANGES] = perf_counter() - started
    elif baseline:
        found.lines.extend(request_changes(cfg, baseline))
    if not present:
        found.issues = list(now.issues)
        return found
    governed = [rule for rule in now.rules.values() if rule.sites]
    if governed and not (everything or _rule_sites_touched(cfg, change, governed)):
        governed = []
    resolved, unresolved = catalog_sites(graph, [*now.known.values(), *governed], change, semantic_rules=True, previous=then)
    found.known = [entry for entry in resolved if isinstance(entry, Known)]
    rule_sites = {entry.id: entry for entry in resolved if isinstance(entry, CatalogRule)}
    found.issues = [*now.issues, *unresolved]
    if any(entry.act == 'reviewed' for entry in now.known.values()):
        found.review_entries = list(now.known.values())
    for file, table, entries, before in ((RULES, 'rule', now.rules, then.rules), (KNOWN, 'known', now.known, then.known)):
        for entry in entries.values():
            if not entry.source:
                continue
            source = words[table, entry.id]
            problem = _problem(source, cfg, archive, baseline=baseline)
            if table == 'rule' and entry.id in rule_sites:
                found.rules.append(wording(rule_sites[entry.id], source, problem is None, archive))
            if problem is None:
                continue
            if source.kind == 'doc' and baseline and not (cfg.root / source.path).is_file() \
                    and graph._baseline_bytes(baseline, source.path) is not None:
                problem = f'{source.path} was deleted in this change', problem[1]
            old = before.get(entry.id)
            try:
                held = (baseline is not None and old is not None and old.source == entry.source
                        and _problem(source, cfg, archive, revision=baseline) is not None)
            except UnreadableConfig as error:
                # its state at the baseline is not known: one not compared line, never red nor before
                found.lines.append(not_compared(f'source {table}.{entry.id}', [unknown_at_baseline(' -> '.join(problem), error)],
                                                places=(f'{file}:{table}.{entry.id}',)))
                continue
            found.issues.append(_source_issue(f'{table}.{entry.id}', file, entry, source, *problem,
                                              fresh=baseline is not None and not held))
    return found


def loosened(old, new, *, cfg, baseline=None, archive=None, graph=None):
    """Catalog changes since the baseline, keeping a known removal's finding for the complete delivery.

    A new rule records an agreement. It has its own line, which says whose words its text is and whether its source
    holds (`Wording.added`); its source is also checked independently. A caller that has already loaded catalog
    sources passes its archive.
    """
    from .signals import LOOSENED_STEP, KnownRemoval, Line
    invalid = {issue.name for issue in new.issues}
    baseline_invalid = {issue.name for issue in old.issues}
    lines = []
    size = None
    alternative = None

    def placement(rule):
        nonlocal size, alternative
        if rule.every_task:
            if size is None:
                from .docs import owner_region_size
                size = owner_region_size(cfg, new.rules.values())
            return size
        if rule.sites:
            return ''
        if alternative is None:
            from flowguard.structure.readers.registry import ECMA, SUFFIXES
            if graph is not None:
                languages = graph.capabilities().get('languages', {})
                ecma = any(key in languages for key in ECMA)
            else:
                # Standalone ledger: look up project paths once, only for a rule needing guidance.
                from flowguard.map.inventory import list_files
                from flowguard.structure.store import mapped
                extensions = tuple(ext for ext, lang in SUFFIXES.items() if lang in ECMA)
                ecma = bool(mapped(cfg.root, list_files(cfg.root, suffixes=extensions)))
            alternative = ', or a same copy reached by Vitest' if ecma else ''
        return (f'flowguard: rule {rule.id} on smallest governed functions{alternative}, '
                'every_task only for all tasks')

    def add(identifier, file, text, *, detail=(), finding=''):
        values = ('loosened', f'loosened:{identifier}', '', text, LOOSENED_STEP, (f'{file}:{identifier}',), detail)
        lines.append(KnownRemoval(*values, finding) if finding else Line(*values))

    def value(key, text):
        if key == 'act':
            return text
        if isinstance(text, str) and len(text) > 120:
            text = text[:117] + '...'
        return json.dumps(text, ensure_ascii=False)

    if f'rules-file:{RULES}' not in invalid:
        for identifier, entry in old.rules.items():
            subject = f'rule.{identifier}'
            if f'rules-entry:{subject}' in invalid:
                continue
            current = new.rules.get(identifier)
            if current is None:
                add(subject, RULES, f'{subject} removed from {RULES}')
                continue
            scope = ('now applies to every task' if current.every_task else 'no longer applies to every task'
                     ) if current.every_task != entry.every_task else ''
            for site in dict.fromkeys(entry.sites):
                if site not in current.sites and site.rpartition(':')[0] not in new.unknown_links:
                    lines.append(Line('loosened', f'loosened:{subject}:site:{site}', '',
                                      f'{subject} no longer governs {site}', LOOSENED_STEP, (site,)))
            for site in dict.fromkeys(current.sites):
                if site not in entry.sites and site.rpartition(':')[0] not in new.unknown_links:
                    lines.append(Line('recorded', f'recorded:{subject}:site:{site}', '',
                                      f'{subject} now governs {site}', places=(site,)))
            if entry.source != current.source:
                revised = f'{subject} changed source' + (f' and {scope}' if scope else '')
                if scope and current.every_task:
                    revised += f' ({placement(current)})'
                add(subject, RULES, revised, detail=(f'source: {entry.source} -> {current.source}',))
            elif scope and not current.every_task:
                revised = f'{subject} {scope}' + (' (text also changed)' if entry.text != current.text else '')
                add(subject, RULES, revised)
            elif entry.text != current.text:
                src = parse(current.source, strict=True)
                origin = src.rids[0] if src.rids else src.path
                lines.append(Line('impact', f'rules:{subject}', '', f'rules: {subject} text changed since task start '
                                  f'(source {origin} unchanged' + (f', {scope}' if scope else '') + ')',
                                  step='' if entry.every_task else placement(current), places=(f'{RULES}:{subject}',)))
            elif scope:
                lines.append(Line('recorded', f'recorded:{subject}', '', f'{subject} {scope}',
                                  step=placement(current), places=(f'{RULES}:{subject}',)))
        if f'rules-file:{RULES}' not in baseline_invalid:
            additions = [(entry, parse(entry.source, strict=True)) for identifier, entry in new.rules.items()
                         if identifier not in old.rules and f'rules-entry:rule.{identifier}' not in baseline_invalid]
            requests = [source.rids[0] for _, source in additions if source.rids]
            if archive is None and requests:
                archive = shared_archive(cfg.root)
            if archive is not None:
                archive.read(requests)
            for entry, source in additions:
                subject = f'rule.{entry.id}'
                valid, _ = catalog_authority(source, cfg, archive, baseline=baseline)
                said = wording(entry, source, valid, archive)
                lines.append(Line('recorded', f'recorded:{subject}', '', said.added(), step=placement(entry),
                                  places=(f'{RULES}:{subject}',), detail=(f'source: {entry.source}',)))
    if f'known-file:{KNOWN}' not in invalid:
        for identifier, entry in old.known.items():
            if identifier in new.known:
                current = new.known[identifier]
                if entry.act == current.act == 'reviewed':
                    continue
                changed = [key for key in KNOWN_KEYS if key != 'asked' and getattr(current, key) != getattr(entry, key)]
                if changed:
                    detail = [f'{key}: {value(key, getattr(entry, key))} -> {value(key, getattr(current, key))}'
                              for key in changed]
                    if 'finding' not in changed:
                        detail.append(f'finding: {current.finding or "-"}')
                    if current.source:
                        source = parse(current.source, strict=True)
                        valid, reason = catalog_authority(source, cfg, archive, baseline=baseline)
                        detail.append(f'source: {current.source} ({"quote verified" if valid else "does not hold: " + reason})')
                    add(f'known.{identifier}', KNOWN, f'known.{identifier} changed ({", ".join(changed)})',
                        detail=tuple(detail))
            elif entry.act != 'reviewed' and f'known-entry:known.{identifier}' not in invalid:
                add(f'known.{identifier}', KNOWN, f'known.{identifier} removed from {KNOWN}',
                    detail=(f'act: {entry.act}', f'finding: {entry.finding or "-"}'),
                    finding=entry.finding if entry.act != 'ask' else '')
        if f'known-file:{KNOWN}' not in baseline_invalid:
            for identifier, entry in new.known.items():
                subject = f'known.{identifier}'
                if (entry.act not in ('ask', 'reviewed') and identifier not in old.known
                        and f'known-entry:{subject}' not in baseline_invalid):
                    add(subject, KNOWN, f'{subject} added with act = "{entry.act}"')
    return lines


RECORDED_REQUEST = 'recorded:request.'


def request_changes(cfg, baseline):
    """Inventory notices about added archive pairs, independent of any findings that verify the records."""
    from .signals import Line
    if not baseline:
        return []
    return [Line('recorded', RECORDED_REQUEST + rid, '', f'request archive entry {rid} added',
                 places=((REQUEST_DIR / (rid + '.json')).as_posix(),)) for rid in added_requests(cfg.root, baseline)]


def catalog_changes(cfg, baseline, *, before=None, current=None, archive=None, graph=None):
    """Catalog changes and newly stored requests against a known baseline, using the caller's snapshots when available."""
    if not baseline:
        return []
    stored = request_changes(cfg, baseline)
    if before is None and current is None and not (catalog_files(cfg) or any(
            _bytes_at(cfg, baseline, name) is not None for name in CATALOG_FILES)):
        return stored
    if before is None:
        before = catalog(cfg, baseline)
    if current is None:
        current = catalog(cfg)

    return [*loosened(before, current, cfg=cfg, baseline=baseline, archive=archive, graph=graph), *stored]


def recorded_reviews(cfg, baseline, entries, matched):
    """Announce a matching review added or given a new proof since the task start."""
    from .signals import Line

    if not (baseline and matched):
        return []
    before = {(entry.finding, entry.sites, entry.fingerprint) for entry in catalog(cfg, baseline).known.values()
              if entry.act == 'reviewed'}
    return [Line('recorded', f'recorded:review:{entry.finding}', '', f'reviewed {entry.finding}',
                 places=(f'{KNOWN}:known.{entry.id}',), detail=(f'reviewed at {entry.reviewed_at}',))
            for entry in entries if entry.act == 'reviewed' and entry.finding in matched
            and (entry.finding, entry.sites, entry.fingerprint) not in before]


def citing(declarations):
    """Group the statically read declarations that cite a catalog rule by that rule's id."""
    found = {}
    for item in declarations.values():
        match = RULE_FORM.fullmatch(item['source'].strip()) if isinstance(item['source'], str) else None
        if match:
            found.setdefault(match[1], []).append(item)
    return found


# ---- known add: one entry written by the command ---------------------------------------------------------------

def _known_id(finding, taken):
    """An id for a new entry of `finding` ('' for none): its name with every run of other characters than letters,
    digits, `_` and `-` as one `-`, at most 48 characters, numbered when an entry already has it."""
    base = re.sub(r'[^A-Za-z0-9_-]+', '-', finding).strip('-_').lower()[:48].strip('-_') or 'matter'
    name, number = base, 2
    while name in taken:
        name, number = f'{base}-{number}', number + 1
    return name


def add_known(cfg, graph, finding, *, act, why, ask='', identifier='', sites=(), evidence=''):
    """`python -m flowguard known add`: append one `[known.<id>]` entry to .flowguard/known.toml; returns the Known
    written. `finding` is a finding's name as `show --last` lists it, '' for a matter no check finds. Without `sites`,
    the sites are the places the last run's lines of that finding name that a site can be (`path:symbol` naming one
    function, constant or Model.field on the map, or a document); a site given that names nothing is refused. The
    entry is checked as every run reads it; when the file then does not load, its bytes are put back and the
    command fails. The id defaults to the finding's name (`_known_id`)."""
    from . import cache
    from .signals import family_of
    found = _read_catalog(cfg, None)
    invalid = [issue.subject for issue in found.issues if issue.subject == KNOWN or issue.subject.startswith('known.')]
    if invalid:
        raise ValueError(f'known add: {KNOWN} has input problems ({", ".join(invalid)}); python -m flowguard show rules lists them')
    if finding and not family_of(finding):
        raise ValueError(f'known add: {finding} is not a finding name (pair:..., values:..., same:..., writers:..., ...); '
                         'python -m flowguard show --last names the finding of each line')
    generation = cache.map_generation(graph) if act == 'reviewed' else None
    review, previous = _new_review(cfg, graph, found, finding, sites, evidence) if act == 'reviewed' else ({}, None)
    if previous and identifier and identifier != previous.id:
        raise ValueError(f'known add: {finding} already has the reviewed entry known.{previous.id}')
    if identifier and identifier in found.known and previous is None:
        raise ValueError(f'known add: known.{identifier} is already an entry of {KNOWN}')
    if evidence and not review:
        raise ValueError('known add: --evidence is only for --act reviewed')
    resolve = site_resolver(graph)
    given = list(dict.fromkeys(review.pop('sites', sites)))
    for site in given:
        problem = _site_problem(cfg, site, None) or resolve(site, review=bool(review))[2]
        if problem:
            raise ValueError(f'known add: {problem}')
    if not given and finding:
        places = list(dict.fromkeys(place for run in cache.read_runs(cfg) for line in run['lines'] if line['name'] == finding
                                    for place in line['places']))
        if not places:
            raise ValueError(f'known add: the last run reported no {finding}: python -m flowguard check --all reports '
                             'every finding, or name its sites with --site path:symbol')
        declared = {}           # (file, line) -> the names a declaration or module-level constant there gives
        for row in [*graph.declarations(exported=False), *graph.assignments()]:
            if ':' not in row.get('node', '') and not row.get('field'):
                declared.setdefault((row['file'], row['line']), []).append(row.get('name') or row.get('target'))
        def site_of(place):
            """A place by line (`path:12`) as the constant declared on that line, else the innermost function or
            method around it."""
            match = re.fullmatch(r'(.+):(\d+)', place)
            if not match:
                return place
            path, number = match[1], int(match[2])
            names = list(dict.fromkeys(name for name in declared.get((path, number), ()) if name))
            if len(names) == 1:
                return f'{path}:{names[0]}'
            rows = [row for row in graph.con.execute(
                "SELECT qual, line, end_line FROM node WHERE file = ? AND kind IN ('function', 'method') "
                "AND line <= ? AND coalesce(end_line, line) >= ?", (path, number, number)) if '<' not in row[0]]
            return f'{path}:{min(rows, key=lambda row: (row[2] or row[1]) - row[1])[0]}' if rows else place
        given = list(dict.fromkeys(site for site in map(site_of, places)
                                   if not _site_problem(cfg, site, None) and not resolve(site)[2]))
        if not given:
            raise ValueError(f'known add: no place of {finding} ({", ".join(places)}) is a site: name one with --site '
                             'path:symbol (a function, constant or Model.field of a file, or a table of a .sql file)')
    if not given:
        raise ValueError('known add: name its sites with --site path:symbol, or the finding the last run reported')
    identifier = previous.id if previous else (identifier or _known_id(finding, found.known))
    if not re.fullmatch(CATALOG_ID, identifier):
        raise ValueError(f'known add: an id is letters, digits, - and _, starting with a letter or digit, not {identifier!r}')
    value = dict(sites=given, why=why, act=act, **({'ask': ask} if ask else {}),
                 **({'finding': finding} if finding else {}), **review)
    _, problems = _known_entry(cfg, value, None)
    if problems:
        raise ValueError('known add: ' + '; '.join(problems))
    path = cfg.root / KNOWN
    old = found.known_bytes if act == 'reviewed' else _bytes_at(cfg, None, KNOWN)
    text = old.decode('utf-8-sig') if old is not None else ''
    newline = '\r\n' if '\r\n' in text else '\n'

    def string(words):
        if act == 'reviewed':
            from .ledger import _quote
            return _quote(words)
        return json.dumps(words, ensure_ascii=False)        # a JSON string is a TOML basic string
    lines = [f'[known.{identifier}]', 'sites = [' + ', '.join(map(string, given)) + ']', f'why = {string(why)}',
             f'act = {string(act)}', *([f'ask = {string(ask)}'] if ask else []),
             *([f'finding = {string(finding)}'] if finding else []),
             *(f'{key} = {string(value[key])}' for key in REVIEW_KEYS if key in value)]
    head = text.rstrip('\r\n') + newline * 2 if text.strip() else ''
    bom = b'\xef\xbb\xbf' if old is not None and old.startswith(b'\xef\xbb\xbf') else b''
    if act == 'reviewed':
        from ..map.common import atomic_write_text
        from .health import review_snapshot_problem
        content = (_replace_review(text, previous, newline.join(lines[1:]) + newline, value) if previous
                   else head + newline.join(lines) + newline)
        if tomllib.loads(content)['known'].get(identifier) != value:
            raise ValueError(f'known add: [{identifier}] did not round-trip as a review')
        if problem := review_snapshot_problem(graph, cfg.roots, generation):
            raise ValueError(f'known add: cannot review {finding}: {problem}')
        before_write = path.read_bytes() if path.is_file() else None
        if before_write != old:
            raise ValueError(f'known add: {KNOWN} changed while preparing the review; retry')
        path.parent.mkdir(exist_ok=True)
        atomic_write_text(path, bom.decode('utf-8') + content, newline='')
        return _read_catalog(cfg, None).known[identifier]
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(bom + (head + newline.join(lines) + newline).encode('utf-8'))
    after = _read_catalog(cfg, None)
    if identifier not in after.known or len(after.issues) > len(found.issues):
        if old is None:
            path.unlink()
        else:
            path.write_bytes(old)
        raise ValueError(f'known add: {KNOWN} did not load with the new entry, so it is left as it was: '
                         + '; '.join(issue.text for issue in after.issues))
    return after.known[identifier]


def _replace_review(text, previous, payload, value):
    """Replace one reviewed table's fields and verify that the rest still parses as the same TOML."""
    lines = text.splitlines(keepends=True)
    starts = [(index, match[2] or match[3] or match[4]) for index, line in enumerate(lines)
              if (match := _HEADER.fullmatch(line.rstrip('\r\n'))) and match[1] == 'known']
    matches = [position for position, identifier in starts if identifier == previous.id]
    if len(matches) != 1:
        raise ValueError(f'known add: cannot isolate [known.{previous.id}] in {KNOWN}')
    start = matches[0]
    end = next((position for position, _ in starts if position > start), len(lines))
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith('#')):
        end -= 1
    updated = ''.join([*lines[:start + 1], payload, *lines[end:]])
    expected = tomllib.loads(text)
    expected['known'][previous.id] = value
    if tomllib.loads(updated) != expected:
        raise ValueError(f'known add: replacing [known.{previous.id}] would change other catalog data')
    return updated


def _new_review(cfg, graph, catalog, finding, sites, evidence):
    from datetime import datetime, timezone
    from . import anchors, health, owners
    from .signals import family_of

    if family_of(finding) not in health.REVIEW_FAMILIES or not evidence.strip() or sites:
        raise ValueError('known add: --act reviewed needs an exact structural finding and --evidence TEXT; '
                         'FlowGuard determines every member without --site')
    named = [entry for entry in catalog.known.values() if entry.finding == finding]
    if len(named) > 1 or named and named[0].act != 'reviewed':
        raise ValueError(f'known add: {finding} already has a catalog entry; check it in {KNOWN} before replacing it')
    previous = named[0] if named else None
    start = owners.baseline(cfg)
    if not start:
        raise ValueError('known add: a review needs a task baseline; run python -m flowguard new-task')
    current = owners.static_findings(cfg, graph, anchors.collect(graph), start, reviewing=finding)
    if previous and not current.reviews[finding][0]:
        raise ValueError(f'known add: {finding} already has an active review in known.{previous.id}')
    matches = [issue for issue in current.issues if issue.name == finding]
    fingerprint, reason = health.review_proof(graph, matches)
    if not fingerprint:
        raise ValueError(f'known add: cannot review {finding}: {reason}')
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    return dict(sites=matches[0].review_sites, evidence=evidence, reviewed_at=stamp, fingerprint=fingerprint), previous
