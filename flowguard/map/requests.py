"""Store owner bytes once and derive request facts without a mutable index."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from .common import (MapError, decode_text, document_text, git_blob, git_common_directory, git_head, git_run,
                     normalize_newlines, sha256_bytes, timed_step)
from .records import (Unverifiable, archive_attribute_scope, archive_write_scope, first_committed_bytes,
                      history_scope, inspect_integrity,
                      integrity_problem, prepare_directory, protected_paths, read_original_bytes, receipt_digests,
                      restore_advice, validate_new_files, write_once)

REQUEST_DIR = Path('.flowguard/requests')
RETIRED_DIR = REQUEST_DIR / 'retired'
OFFER_DIR = REQUEST_DIR / 'offers'      # a choice's offered options: the agent's words, never listed as a request
REQUEST_ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]*\Z')
# Every stored kind: a FlowGuard before 5.0 also stored glossary and adoption records, which stay part of the archive
# and keep loading; 5.0 stores requests (`store_request`) and, since 5.1, the owner's pick among options the agent
# offered (`store_choice`, kind `choice`).
KINDS = ('request', 'glossary', 'adoption', 'choice')
CHOICE_FIELDS = ('offer', 'picked', 'reply')        # a choice's own sidecar fields; no other kind has one of them
REPLIES = ('typed', 'selected')     # the owner typed their reply, or picked an option with no words of their own
RETIRE_FIELDS = {'id', 'kind', 'not_owner', 'request_sha256', 'retired'}


# flowguard: event REQUEST_STORE(root: Path, raw: bytes, identifier: str | None, supersedes: tuple | list, name: str)
def store_request(root: Path, raw: bytes, *, identifier: str | None = None, supersedes: tuple | list = (),
                  name: str = 'the request') -> dict:
    """Store the owner's words `raw` once, byte for byte, as a request record (kind `request`); `name` says where they
    came from (the file `req add` read) in a refusal of bytes that are no text (`_text_problem`)."""
    return _store(root, raw, identifier, supersedes, name=name)


def offer_path(identifier: str) -> Path:
    """Where a choice keeps the options the agent offered (`.flowguard/requests/offers/<id>.md`)."""
    return OFFER_DIR / (identifier + '.md')


def _occurrences(text: str, part: str) -> int:
    """How often `part` occurs in `text`, overlapping occurrences counted."""
    count, at = 0, text.find(part)
    while at >= 0:
        count, at = count + 1, text.find(part, at + 1)
    return count


def store_choice(root: Path, reply: bytes, offer: bytes, picked: tuple | list, *, identifier: str | None = None,
                 selected: bool = False, supersedes: tuple | list = (), name: str = 'the reply',
                 offer_name: str = 'the offer') -> dict:
    """Store the owner's pick among options the agent offered, once, byte for byte (kind `choice`): `reply` is their
    answer as it reached the agent (with `selected`, the answer an interface returned for a pick they did not type),
    `offer` the exact text the agent showed them, the agent's words, kept apart in `offers/<id>.md`, and `picked` the
    whole text of each option they picked as the offer spells it, each occurring exactly once in it (compared after
    `normalize_newlines`). The mapping from their reply to an option is the agent's statement; it is stored beside the
    reply, never as their words. A reply or an offer that is no text is refused before anything is written, named by
    `name` or `offer_name` (`_text_problem`)."""
    if not offer:
        raise MapError('choice_offer_empty: the offer is empty; pass the exact question and options the owner saw, '
                       'byte for byte')
    if problem := _text_problem(offer_name, offer):
        raise MapError(f'choice_offer_unreadable: {problem}')
    text = normalize_newlines(decode_text(offer)[0].encode('utf-8')).decode('utf-8')
    picked = list(picked)
    if not picked:
        raise MapError('choice_picked_missing: name the option the owner picked with --picked TEXT, its whole text as '
                       'the offer spells it (once for each option they picked)')
    for number, option in enumerate(picked):
        if not isinstance(option, str) or not option.strip():
            raise MapError(f'choice_picked_empty: a picked option is its text, not {option!r}')
        if option in picked[:number]:
            raise MapError(f'choice_picked_repeated: {json.dumps(option, ensure_ascii=False)} is named twice')
        count = _occurrences(text, normalize_newlines(option.encode('utf-8')).decode('utf-8'))
        if count != 1:
            raise MapError(f'choice_picked_{"absent" if count == 0 else "ambiguous"}: '
                           f'{json.dumps(option, ensure_ascii=False)} occurs {count} times in the offer; pass the whole '
                           'text of the picked option, as the offer spells it, so that it occurs exactly once')
    fields = dict(offer=dict(sha256=sha256_bytes(offer), bytes=len(offer)), picked=picked,
                  reply='selected' if selected else 'typed')
    return _store(root, reply, identifier, supersedes, name=name, choice=(fields, offer))


def _text_problem(name, raw):
    """What is wrong with owner bytes (or a choice's offer) `req add` was given that are no UTF-8 or UTF-16 text, read by
    the decoder every source reads them with (`document_text`), or ''. FlowGuard cannot know which encoding such bytes
    were meant in, and the archive keeps the bytes it is given once: `.flowguard/requests/R1.md` holding Latin-1 could
    never be quoted, so they are refused, naming `name` and the decoder's text."""
    problem = document_text(name, raw)[1]
    return problem and (f'{problem}; nothing is stored: FlowGuard compares quotes with text, so it stores only UTF-8 '
                        'text, or UTF-16 with its byte order mark')


@history_scope()
def _store(root, raw, identifier, supersedes, *, name, choice=None):
    """Write one record once: the owner's bytes, a choice's offer (`choice` = (its sidecar fields, the offer's bytes)),
    then the sidecar, each with its first-write receipt; nothing is written when one of them could not be, nor for
    bytes that are no text (`_text_problem`, `name` saying where they came from)."""
    root = Path(root).resolve()
    if not raw:
        raise MapError('request_empty: no owner words received; pass a nonempty file or pipe the request text to stdin')
    if problem := _text_problem(name, raw):
        raise MapError(f'request_unreadable: {problem}')
    if identifier is not None and not REQUEST_ID.fullmatch(identifier):
        raise MapError('request_id_invalid: use [A-Za-z][A-Za-z0-9_-]*, for example R9 or Owner_note')
    with archive_write_scope(root) as common:
        return _store_locked(root, common, raw, identifier, supersedes, choice)


def _store_locked(root, common, raw, identifier, supersedes, choice):
    supersedes = list(dict.fromkeys(supersedes))
    validate_request_links(root, [dict(id=value, part=False) for value in supersedes])
    received = datetime.now(timezone.utc).isoformat()
    digest = sha256_bytes(raw)
    existing = set(_identifiers(root)) | set(_stems(root, RETIRED_DIR))
    receipts = _request_receipts(root, common, fresh=True)
    refs = git_run(root, 'for-each-ref', '--format=%(objectname) %(refname:short)', 'refs/heads', 'refs/remotes').stdout \
        if common is not None else b''

    def occupied(value):
        if value in existing:
            return _occupied(root, value, digest, existing | receipts.keys(), refs)
        if value in receipts:
            place, path, _ = receipts[value][0]
            if path.suffix == '.md' and path.is_file():
                return f'request_exists: {value} is already stored in {place} (first-write receipt)'
            return f'request_exists: {value} is occupied by a first-write receipt in {place} for {path.relative_to(place)}'
        if ref := _request_ref(root, refs, value):
            return f'request_exists: {value} exists on {ref}'
        return ''

    if identifier is None:
        prefix = 'R' + received[:10].replace('-', '') + '-'
        for width in range(4, len(digest) + 1, 2):
            identifier = prefix + digest[:width]
            if not (problem := occupied(identifier)):
                break
            same = any(path.suffix == '.md' and original == digest for _, path, original in receipts.get(identifier, ()))
            if choice is None and (same or 'same bytes are stored' in problem):
                raise MapError(problem)
        else:
            raise MapError(f'request_exists: all automatic IDs for {prefix}{digest} are already occupied; pass --id')
    elif problem := occupied(identifier):
        raise MapError(problem)
    item = dict(id=identifier, kind='request' if choice is None else 'choice', sha256=digest, received=received,
                bytes=len(raw), **(choice[0] if choice else {}))
    if supersedes:
        item['supersedes'] = supersedes
    prepare_directory(root, REQUEST_DIR, ('.md', '.json'))      # its `*.md -text` also guards offers/
    body = REQUEST_DIR / (identifier + '.md')
    sidecar = body.with_suffix('.json')
    metadata = (json.dumps(item, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    validate_new_files(root, (body, sidecar, *([offer_path(identifier)] if choice else [])))
    created, complete = [], False
    try:
        write_once(root, body, raw, _created=created)
        if choice:
            write_once(root, offer_path(identifier), choice[1], _created=created)
        write_once(root, sidecar, metadata, _created=created)
        complete = True
    finally:
        if not complete:
            for path in reversed(created):
                path.unlink(missing_ok=True)
    return item


def _request_ref(root, refs, identifier):
    """The first local or remote-tracking ref that holds this request or its retirement."""
    branches = [line.split(b' ', 1) for line in refs.splitlines()]
    if not branches:
        return None
    paths = (REQUEST_DIR / (identifier + '.md'), RETIRED_DIR / (identifier + '.json'))
    objects = b''.join(oid + b':' + path.as_posix().encode('ascii') + b'\n'
                       for oid, _ in branches for path in paths)
    kinds = git_run(root, 'cat-file', '--batch-check=%(objecttype)', input=objects).stdout.splitlines()
    return next((os.fsdecode(ref) for index, (_, ref) in enumerate(branches)
                 if b'blob' in kinds[index * len(paths):(index + 1) * len(paths)]), None)


def _request_receipts(root, common, *, fresh=False):
    """ID -> (checkout path, original path, digest) from request and retirement receipts."""
    found = {}
    for path, digest in sorted(receipt_digests(root, common, fresh=fresh).items()):
        parent = path.parent
        if parent.parts[-len(REQUEST_DIR.parts):] == REQUEST_DIR.parts and path.suffix == '.md':
            checkout = path.parents[len(REQUEST_DIR.parts)]
        elif parent.parts[-len(RETIRED_DIR.parts):] == RETIRED_DIR.parts and path.suffix == '.json':
            checkout = path.parents[len(RETIRED_DIR.parts)]
        else:
            continue
        if REQUEST_ID.fullmatch(path.stem):
            found.setdefault(path.stem, []).append((checkout, path, digest))
    return found


def requests_elsewhere(root: Path) -> dict:
    """Absent here, present in a checkout with a shared first-write receipt, grouped by request ID."""
    root = Path(root).resolve()
    common = git_common_directory(root)
    if common is None:
        return {}
    foreign = {}
    heads = {}
    for identifier, originals in _request_receipts(root, common).items():
        relative = REQUEST_DIR / (identifier + '.md')
        if (root / relative).is_file():
            continue
        for checkout, path, digest in originals:
            if checkout != root and path == checkout / relative and path.is_file():
                if checkout not in heads:
                    heads[checkout] = git_head(checkout) if git_common_directory(checkout) == common else None
                if heads[checkout] is not None:
                    stored = git_blob(checkout, heads[checkout], relative.as_posix())
                    committed = stored is not None and sha256_bytes(stored) == digest
                    foreign.setdefault(identifier, []).append((checkout, committed))
    return foreign


def request_checkout_lines(root: Path) -> list[str]:
    """The request list and brief share the same evidence of an original in another worktree."""
    by_place = {}
    for identifier, locations in requests_elsewhere(root).items():
        for location in locations:
            by_place.setdefault(location, set()).add(identifier)
    lines = []
    for (checkout, committed), identifiers in sorted(by_place.items()):
        numbers = sorted(int(identifier[1:]) for identifier in identifiers if re.fullmatch(r'R[1-9][0-9]*', identifier))
        spans = []
        for number in numbers:
            if spans and number == spans[-1][1] + 1:
                spans[-1][1] = number
            else:
                spans.append([number, number])
        names = [f'R{start}-R{end}' if start != end else f'R{start}' for start, end in spans]
        names.extend(sorted(identifiers - {f'R{number}' for number in numbers}))
        state = 'committed there' if committed else 'not committed there'
        verb = 'is' if len(identifiers) == 1 else 'are'
        lines.append(f'{", ".join(names)} {verb} stored in {checkout} and not in this checkout ({state})')
    return lines


def _occupied(root, identifier, digest, existing, refs):
    body = REQUEST_DIR / (identifier + '.md')
    root_body = root / body
    common = git_common_directory(root)
    receipts = receipt_digests(root, common)
    if root_body.is_file():
        occupied = f'is stored at {body.as_posix()}'
        row = owner_word(root, identifier)
        same = (not any(row[key] for key in ('edited', 'invalid', 'unverified'))
                and sha256_bytes(read_request_bytes(root, identifier)) == digest)
    elif root_body in receipts:
        occupied = f'is occupied by a first-write receipt of the deleted {body.as_posix()}'
        same = False
    else:
        occupied = f'is occupied by the protected archive path {body.as_posix()}'
        same = False
    numbered = re.fullmatch(r'(.*?)([0-9]+)', identifier)
    prefix, number = (numbered[1], int(numbered[2]) + 1) if numbered else (identifier + '-', 2)
    while prefix + str(number) in existing or _request_ref(root, refs, prefix + str(number)):
        number += 1
    match = f'; the same bytes are stored as {identifier}' if same else ''
    return f'request_exists: {identifier} {occupied}{match}; {prefix}{number} is free'


def read_offer_bytes(root: Path, identifier: str) -> bytes:
    """The options the agent offered for the choice `identifier`, as stored."""
    return read_original_bytes(root, offer_path(identifier))


# flowguard: same REQUEST_BODY(root: Path, identifier: str) -> body: bytes
def read_request_bytes(root: Path, identifier: str) -> bytes:
    """Read the actual request body, keeping its identity separate from the sidecar."""
    return read_original_bytes(root, REQUEST_DIR / (identifier + '.md'))


# flowguard: same REQUEST_METADATA(path: Path, identifier: str) -> metadata: dict
def _metadata(path: Path, identifier: str) -> dict:
    """The one sidecar validator: any malformed sidecar is a ValueError."""
    return sidecar_fields(path.read_bytes(), identifier)


def sidecar_fields(raw: bytes, identifier: str) -> dict:
    """The fields of a sidecar's bytes (`_metadata`; a commit's sidecar too): any malformed sidecar is a ValueError. A
    choice needs its offer {sha256, bytes}, its picked option texts and its reply (typed or selected); every other kind
    has none of them."""
    item = json.loads(raw)
    if (not isinstance(item, dict) or item.get('id') != identifier
            or not REQUEST_ID.fullmatch(identifier) or item.get('kind') not in KINDS
            or not re.fullmatch(r'[0-9a-f]{64}', str(item.get('sha256', '')))
            or type(item.get('bytes')) is not int or item['bytes'] < 0
            or not isinstance(item.get('received'), str)):
        raise ValueError('invalid request sidecar fields')
    received = datetime.fromisoformat(item['received'])
    if received.tzinfo is None or received.utcoffset().total_seconds() != 0:
        raise ValueError('received must be UTC')
    supersedes = item.get('supersedes', [])
    if not isinstance(supersedes, list) or any(not isinstance(value, str) or not REQUEST_ID.fullmatch(value)
                                               for value in supersedes):
        raise ValueError('supersedes must list request IDs')
    present = [key for key in CHOICE_FIELDS if key in item]
    if item['kind'] != 'choice' and present:
        raise ValueError(f'{", ".join(present)} belong to a choice record, not a {item["kind"]}')
    if item['kind'] == 'choice':
        offer, picked = item.get('offer'), item.get('picked')
        if (not isinstance(offer, dict) or set(offer) != {'sha256', 'bytes'}
                or not re.fullmatch(r'[0-9a-f]{64}', str(offer['sha256'])) or type(offer['bytes']) is not int
                or offer['bytes'] < 1 or not isinstance(picked, list) or not picked
                or any(not isinstance(text, str) or not text.strip() for text in picked)
                or item.get('reply') not in REPLIES):
            raise ValueError('a choice has offer {sha256, bytes}, picked [option texts] and reply typed or selected')
    return item


def _stems(root: Path, directory: Path) -> list[str]:
    """Record names directly inside one directory, on disk or protected."""
    paths = {path for suffix in ('*.md', '*.json') for path in (root / directory).glob(suffix)}
    paths.update(Path(path) for path in protected_paths(root, directory)
                 if Path(path).suffix in {'.md', '.json'} and Path(path).parent == directory)
    return sorted({path.stem for path in paths})


def _identifiers(root: Path) -> list[str]:
    return _stems(root, REQUEST_DIR)


def _attribute_paths(root, identifiers=None):
    """Plan the roles an archive read may use, without inspecting any candidate's bytes."""
    for directory, suffix in ((REQUEST_DIR, '.md'), (REQUEST_DIR, '.json'), (OFFER_DIR, '.md'), (RETIRED_DIR, '.json')):
        folder = root / directory
        paths = (folder.glob('*' + suffix) if identifiers is None else
                 (folder / (identifier + suffix) for identifier in identifiers))
        yield from (path.relative_to(root).as_posix() for path in paths)


def _retire_record(root: Path, identifier: str) -> dict:
    """A retire record whose bytes are protected and whose sha names the request it retires.

    A request sidecar that cannot be read, or that was edited since it was stored, is that sidecar's own
    finding (request_meta_edited), never an edit of this record: the link is checked only against a
    readable sidecar, and a mismatch blames this record only when the sidecar's own bytes hold."""
    relative = RETIRED_DIR / (identifier + '.json')
    problem = integrity_problem(root, relative)
    if problem:
        raise ValueError(problem)
    item = json.loads((root / relative).read_bytes())
    if (not isinstance(item, dict) or not RETIRE_FIELDS <= set(item) or set(item) - RETIRE_FIELDS - {'note'}
            or item['id'] != identifier or item['kind'] != 'retired' or item['not_owner'] is not True
            or not isinstance(item.get('note', ''), str)):
        raise ValueError('invalid retire record fields')
    sidecar_path = REQUEST_DIR / (identifier + '.json')
    try:
        sidecar = _metadata(root / sidecar_path, identifier)
    except (OSError, ValueError):
        return item  # the sidecar's own finding names it
    if item['request_sha256'] != sidecar['sha256']:
        mismatch = f'it names other bytes than {identifier}'
        try:
            if integrity_problem(root, sidecar_path):
                return item  # the sidecar was edited: its own finding names it
        except Unverifiable as error:
            raise ValueError(f'{mismatch}; the request sidecar cannot be verified here: {error.reason}') from error
        raise ValueError(mismatch)
    return item


def _missing_record(path: Path, relative: Path):
    """What stands where a retire record should be when no regular file is there; None when one is."""
    name = relative.as_posix()
    if path.is_file():
        return None
    if path.is_symlink():
        return (f"is missing: {name} is a symbolic link to {os.readlink(path)}"
                + ("" if path.exists() else ", which does not exist"))
    if path.is_dir():
        return f"is missing: a directory stands at {name}"
    if os.path.lexists(path):
        return f"is missing: {name} is not a regular file"
    return f"is missing: {name} was deleted"


def _retire_states(root: Path, *, identifiers=None) -> dict:
    """(kind, problem) of every retire record: the one check behind status and map check.

    kind is None (verified here), 'unverified', 'missing', 'unreadable' or 'edited'."""
    states = {}
    for identifier in _stems(root, RETIRED_DIR):
        if identifiers is not None and identifier not in identifiers:
            continue
        relative = RETIRED_DIR / (identifier + '.json')
        missing = _missing_record(root / relative, relative)
        if missing:
            states[identifier] = ('missing', missing)
            continue
        try:
            _retire_record(root, identifier)
            states[identifier] = (None, None)
        except Unverifiable as error:
            states[identifier] = ('unverified', f'cannot be checked here: {error.reason}')
        except OSError as error:
            states[identifier] = ('unreadable', f"cannot be read: {error}")
        except ValueError as error:
            states[identifier] = ('edited', f"edited: {error}")
    return states


@history_scope()
def retired_requests(root: Path) -> dict:
    """Every retire record as written, by request ID, with its integrity problem (None when verified here).

    The problems remain visible independently of whether that record retires the current request."""
    root = Path(root).resolve()
    with archive_attribute_scope(root, _attribute_paths(root)):
        return {identifier: problem for identifier, (_, problem) in _retire_states(root).items()}


@history_scope()
def retire_request(root: Path, identifier: str, *, note: str | None = None) -> dict:
    """Record once that a stored text is not the owner's words; the stored bytes stay as they are."""
    root = Path(root).resolve()
    relative = RETIRED_DIR / (identifier + '.json')
    if identifier in _stems(root, RETIRED_DIR):
        raise MapError(f'request_retired: {identifier} is already retired ({relative.as_posix()})')
    validate_request_links(root, [dict(id=identifier, part=False)])
    sidecar = _metadata(root / REQUEST_DIR / (identifier + '.json'), identifier)
    item = dict(id=identifier, kind='retired', not_owner=True, request_sha256=sidecar['sha256'],
                retired=datetime.now(timezone.utc).isoformat())
    if note:
        item['note'] = note
    prepare_directory(root, REQUEST_DIR, ('.md', '.json'))
    raw = (json.dumps(item, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    validate_new_files(root, (relative,))
    write_once(root, relative, raw)
    return item


def _request_problems(root: Path, identifier: str, unverified: list, *, protection=None, sidecar_only=False):
    """(owner text problem, sidecar problem, sidecar, offer problem) of one stored request: the one check map check and
    status use. A choice's offer is checked as its owner text is (original bytes, sidecar digest and size); the offer
    problem is None for every other kind.

    A file with no original-byte fact here is added to `unverified`; the owner text is then still checked
    against its sidecar digest. Reverse links depend on the sidecar alone, never on a reply or an offer."""
    body = REQUEST_DIR / (identifier + '.md')
    meta = body.with_suffix('.json')
    def problem_of(path):
        try:
            problem, source, notice = inspect_integrity(root, path)
        except Unverifiable as error:
            unverified.append(path)
            if protection is not None:
                protection[path] = ('', '', error.reason)
            return None
        if protection is not None:
            protection[path] = (source, notice, '')
        return problem
    body_problem = None if sidecar_only else problem_of(body)
    meta_problem = problem_of(meta)
    try:
        item = _metadata(root / meta, identifier)
    except (OSError, ValueError) as error:
        item = None
        meta_problem = meta_problem or str(error)
    if sidecar_only:
        return None, meta_problem, item, None
    if item is not None and meta_problem is None and (root / body).is_file():
        raw = read_request_bytes(root, identifier)
        if sha256_bytes(raw) != item['sha256'] or len(raw) != item['bytes']:
            body_problem = body_problem or 'bytes differ from the immutable sidecar'
    offer_problem = None
    if item is not None and meta_problem is None and item['kind'] == 'choice':
        offer = offer_path(identifier)
        offer_problem = problem_of(offer)
        if offer_problem is None and (root / offer).is_file():
            raw = read_offer_bytes(root, identifier)
            if sha256_bytes(raw) != item['offer']['sha256'] or len(raw) != item['offer']['bytes']:
                offer_problem = 'bytes differ from the immutable sidecar'
    return body_problem, meta_problem, item, offer_problem




def request_commits(root: Path) -> dict:
    """The one parser for Request trailers, with explicit history and syntax limits."""
    root = Path(root).resolve()
    if git_common_directory(root) is None:
        return dict(commits=[], known=False, unknown=["request commit history unavailable: no Git repository"])
    if git_head(root) is None:
        return dict(commits=[], known=True, unknown=[])
    unknown = []
    if git_run(root, 'rev-parse', '--is-shallow-repository').stdout.strip() == b'true':
        unknown.append('request commit history is shallow; earlier symbol/request links are unknown')
    log = git_run(root, 'log', '--format=%H%x00%P%x00%B%x1e', '-E', '--grep=^Request:')
    commits = []
    for entry in log.stdout.decode('utf-8', errors='replace').split('\x1e'):
        if not entry.strip():
            continue
        commit, parents, body = entry.strip('\n').split('\0', 2)
        requests = []
        for line in body.splitlines():
            if not line.startswith('Request:'):
                continue
            identifiers = re.split(r'[,\s]+', line[len('Request:'):].strip())
            if not identifiers or any(not REQUEST_ID.fullmatch(value) for value in identifiers):
                unknown.append(f'commit {commit[:12]} has malformed Request: line: {line}')
                continue
            requests.extend(identifiers)
        commits.append(dict(commit=commit, parents=parents.split(), requests=list(dict.fromkeys(requests))))
    return dict(commits=commits, known=True, unknown=unknown)


def request_citations(root: Path) -> tuple[dict, bool]:
    """Live citation facts come from the one Request trailer parser."""
    cited = {}
    history = request_commits(root)
    for entry in history['commits']:
        for identifier in entry['requests']:
            cited.setdefault(identifier, []).append('commit ' + entry['commit'][:7])
    return cited, history['known']


def _readable(path: Path) -> bytes | None:
    """One read for advisory relationship screening; the record's own integrity check reports its failures."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _receipt_retirement(root, identifier, common, digest):
    """Associate a deleted local retirement only with its checkout's saved request bytes."""
    relative = RETIRED_DIR / (identifier + '.json')
    receipts = receipt_digests(root, common)
    for path in receipts:
        if (path.parts[-len(relative.parts):] == relative.parts and not path.exists()
                and (earlier := receipts.get(path.parent.parent / (identifier + '.md'))) is not None):
            if path == root / relative and earlier == digest:
                return True, f'record missing: {relative.as_posix()} was deleted'
            if earlier != digest:
                return False, f'a retire record for other bytes of {identifier} existed only in this checkout (deleted, receipt only)'
    return False, ''


def _retirement(root, identifier, retired, common, item):
    kind, problem = retired.get(identifier, ('absent', None))
    if kind in (None, 'edited', 'unreadable'):
        return True, problem or ''
    if kind == 'unverified':
        return False, 'retire record unverified: ' + problem
    if kind == 'missing' and common is not None:
        # A committed retirement remains independent of the damaged checkout copy.
        original = first_committed_bytes(root, RETIRED_DIR / (identifier + '.json'))
        if original is not None and item and json.loads(original).get('request_sha256') == item['sha256']:
            return True, 'record missing: ' + problem
    if item is not None:
        dismissed, note = _receipt_retirement(root, identifier, common, item['sha256'])
        return dismissed, note or (problem or '')
    return False, problem or ''


def _owner_row(root, identifier, retired, cited, common):
    # The row holds no owner words. Its protection facts are a property of the original evidence.
    unverified, protection = [], {}
    edited, invalid, item, offer = _request_problems(root, identifier, unverified, protection=protection)
    is_retired, retire_note = _retirement(root, identifier, retired, common, item)
    sources = dict.fromkeys(source for source, _, _ in protection.values() if source)
    notices = [notice for _, notice, _ in protection.values() if notice]
    unavailable = next((reason for _, _, reason in protection.values() if reason), '')
    facts = dict(retired=is_retired, retire_note=retire_note, unverified=unverified,
                 protection='; '.join(sources), protection_unavailable=unavailable, notices=notices)
    if invalid is not None:
        # A sidecar whose bytes can be read but are not the stored ones was edited; only a sidecar that
        # cannot be read is unreadable. Either way none of its fields are trusted or shown.
        files = [(REQUEST_DIR / (identifier + suffix)).as_posix() for suffix in ('.md', '.json')]
        problem = f'{invalid}; {restore_advice(root, files, common)}'
        readable = item is not None or _readable(root / REQUEST_DIR / (identifier + '.json')) is not None
        return dict(id=identifier, kind=None, received='', supersedes=[],
                    superseded_by=[], cited_by=[],
                    edited=problem if readable else None, invalid=None if readable else problem,
                    offer='', picked=[], reply='', offer_edited=False, **facts)
    offer_edited = edited is None and offer is not None
    if edited is not None:
        edited = f"{edited}; {restore_advice(root, [(REQUEST_DIR / (identifier + '.md')).as_posix()], common)}"
    elif offer_edited:
        # The options the agent offered are part of the record: an edited offer makes the whole record unverified.
        edited = (f"offer of {identifier} differs from its stored original ({offer}); "
                  f"{restore_advice(root, [offer_path(identifier).as_posix()], common)}")
    choice = item['kind'] == 'choice'
    return dict(id=identifier, kind=item['kind'], received=item['received'],
                supersedes=item.get('supersedes', []), superseded_by=[],
                cited_by=cited.get(identifier, []), edited=edited, invalid=None,
                offer=offer_path(identifier).as_posix() if choice else '', picked=list(item['picked']) if choice else [],
                reply=item['reply'] if choice else '', offer_edited=offer_edited, **facts)


@timed_step('request integrity')
@history_scope()
def owner_word(root: Path, identifier: str) -> dict | None:
    """One on-disk request's display facts; archive links remain in owner_words."""
    root = Path(root).resolve()
    if not REQUEST_ID.fullmatch(identifier) or not (root / REQUEST_DIR / (identifier + '.md')).is_file():
        return None
    with archive_attribute_scope(root, _attribute_paths(root, (identifier,))):
        retired = _retire_states(root, identifiers={identifier})
        return _owner_row(root, identifier, retired, {}, git_common_directory(root))


def request_state(root: Path, identifier: str) -> dict | None:
    """owner_words' row for one stored request (None when there is none), checking only that request's
    files and the requests whose sidecar may name it as superseded, not every stored request.
    `cited_by` is not read here (it is history, not a state)."""
    return request_states(root, [identifier])[identifier]


@timed_step('request integrity')
@history_scope()
def request_states(root: Path, identifiers) -> dict:
    """`request_state` of each identifier ({id: row, or None when it is not stored}), the archive's listing, its
    retire records and each sidecar read once for all of them: every row a source check cites costs that
    request's own files, not another listing of the archive."""
    root = Path(root).resolve()
    stored = _identifiers(root)
    states = dict.fromkeys(identifiers)
    wanted = [identifier for identifier in states if identifier in stored]
    if not wanted:
        return states
    with archive_attribute_scope(root, _attribute_paths(root, stored)):
        common = git_common_directory(root)
        retired = _retire_states(root, identifiers=set(wanted))
        rows = {identifier: _owner_row(root, identifier, retired, {}, common) for identifier in wanted}
        for other in stored:
            meta = root / REQUEST_DIR / (other + '.json')
            raw = _readable(meta)
            if raw is None:
                continue        # without a readable sidecar its row is invalid and supersedes nothing
            # A JSON id is one whole string. Escapes and wide encodings need the regular validator.
            if b'\\u' in raw or b'\0' in raw:
                named = wanted
            elif b'"supersedes"' in raw:
                named = [identifier for identifier in wanted if b'"' + identifier.encode() + b'"' in raw]
            else:
                continue
            if not named:
                continue
            if other in rows:
                supersedes = rows[other]['supersedes']
            else:
                _, problem, item, _ = _request_problems(root, other, [], sidecar_only=True)
                supersedes = item.get('supersedes', ()) if not problem and item else ()
            for identifier in named:
                if identifier in supersedes:
                    rows[identifier]['superseded_by'].append(other)
    states.update(rows)
    return states


@timed_step('request integrity')
@history_scope()
def owner_words(root: Path) -> dict:
    """Stored owner words, newest first, with supersession, retirement and citations; never a to-do state.

    Each integrity problem carries its restore step, in any source project."""
    root = Path(root).resolve()
    with archive_attribute_scope(root, _attribute_paths(root)):
        retired = _retire_states(root)
        common = git_common_directory(root)
        cited, commits_known = request_citations(root)
        rows = [_owner_row(root, identifier, retired, cited, common) for identifier in _identifiers(root)]
    by_id = {row['id']: row for row in rows}
    for row in rows:
        for old in row['supersedes']:
            if old in by_id:
                by_id[old]['superseded_by'].append(row['id'])
    rows.sort(key=lambda row: (row['received'], row['id']), reverse=True)
    problems = {identifier: problem if problem.startswith('cannot be checked here') else
                f"{problem}; {restore_advice(root, [(RETIRED_DIR / (identifier + '.json')).as_posix()], common)}"
                for identifier, (_, problem) in retired.items() if problem is not None}
    return dict(rows=rows, commit_links_known=commits_known, retire_problems=problems)




@history_scope()
def validate_request_links(root: Path, links) -> None:
    """Require real stored owner bytes, not just a syntactically valid target id."""
    import shlex

    root = Path(root).resolve()
    for link in links:
        identifier = link['id']
        if not REQUEST_ID.fullmatch(identifier):
            raise MapError(f'request_link_invalid: {identifier!r}; use a stored request ID')
        body = REQUEST_DIR / (identifier + '.md')
        meta = body.with_suffix('.json')
        if not (root / body).is_file() or not (root / meta).is_file():
            command = shlex.join(['python', '-m', 'flowguard', 'req', 'add', '<owner-file>',
                                  '--id', identifier, '--root', str(root)])
            raise MapError(f'request_unknown: {identifier} is not stored; store it first: {command}')
        retired = RETIRED_DIR / (identifier + '.json')
        row = owner_word(root, identifier)
        if row['retired']:
            raise MapError(f"request_retired: {identifier} was retired as not the owner's words ({retired.as_posix()}); "
                           "quote or link the owner's own words")
        if row['retire_note'].startswith('retire record unverified:'):
            raise MapError(f"request_retired: {identifier}: {row['retire_note']}")
        for path, code in ((body, 'owner_text_edited'), (meta, 'request_meta_edited')):
            try:
                problem = integrity_problem(root, path)
            except Unverifiable as error:
                raise MapError(f'request_unverifiable: {identifier}: {error}; link or quote it in a checkout that '
                               'holds one') from error
            if problem:
                raise MapError(f'{code}: {problem}')
        try:
            item = _metadata(root / meta, identifier)
            raw = read_request_bytes(root, identifier)
            if sha256_bytes(raw) != item['sha256'] or len(raw) != item['bytes']:
                raise ValueError('owner bytes differ from the sidecar')
        except ValueError as error:
            raise MapError(f'request_meta_edited: {identifier}: {error}') from error
        if item['kind'] == 'choice':        # its offer, as its owner text: original bytes, sidecar digest and size
            offer = offer_path(identifier)
            try:
                problem = integrity_problem(root, offer)
            except Unverifiable as error:
                raise MapError(f'request_unverifiable: {identifier}: {error}; link or quote it in a checkout that '
                               'holds one') from error
            if problem:
                raise MapError(f'offer_edited: offer of {identifier} differs from its stored original: {problem}')
            raw = read_offer_bytes(root, identifier)
            if sha256_bytes(raw) != item['offer']['sha256'] or len(raw) != item['offer']['bytes']:
                raise MapError(f'offer_edited: offer of {identifier} differs from its sidecar')


# flowguard: same QUOTE_MATCH(text: words, quote: words) -> matched: bool calibrated_by=tests/test_anchor_self_rules.py::test_quote_anchor_case[EXACT]
def quote_matches(text: str, quote: str) -> bool:
    """Compare owner words exactly, permitting only whitespace runs and ... elision."""
    source = ' '.join(text.split())
    position = 0
    fragments = [fragment for fragment in quote.split('...') if fragment.strip()]
    if not fragments:
        return False
    for fragment in fragments:
        fragment = ' '.join(fragment.split())
        found = source.find(fragment, position)
        if found < 0:
            return False
        position = found + len(fragment)
    return bool(quote.strip())


def exact_quote(raw: bytes, quote: str) -> bool:
    """The strict quote of `.flowguard/rules.toml` and `.flowguard/known.toml`: `quote` occurs in `raw` exactly,
    after only CRLF and CR become LF on both sides (`normalize_newlines`). No whitespace is folded and `...` is three
    dots, not an elision; an empty quote matches nothing. The bytes are read as every project document is
    (`decode_text`: UTF-8, or UTF-8 or UTF-16 by their BOM, which is no word); bytes that are no such text raise
    UnicodeDecodeError, so a caller that reads a document checks it first (`document_text`)."""
    words = normalize_newlines(quote.encode('utf-8')).decode('utf-8')
    return bool(words) and words in normalize_newlines(decode_text(raw)[0].encode('utf-8')).decode('utf-8')


def added_since(root: Path, baseline: str, identifier: str) -> bool:
    """Whether the request `identifier` was stored after `baseline`: its sidecar is not in that commit. Requests are
    only ever added, so a request that supersedes another and was stored in this task is exactly this case. Its fields
    are read by the one sidecar validator (`request_state`), never here."""
    return git_blob(root, baseline, (REQUEST_DIR / (identifier + '.json')).as_posix()) is None


def added_requests(root: Path, baseline: str) -> tuple[str, ...]:
    """List new local archive entries, including untracked ones. Request integrity is checked separately."""
    root = root.resolve()
    directory = root / REQUEST_DIR
    if directory.parent.is_symlink() or directory.is_symlink() or directory.resolve() != directory:
        return ()
    retirement = directory / RETIRED_DIR.name
    retired = set()
    if not retirement.is_symlink() and retirement.resolve() == retirement:
        retired = {path.stem for path in retirement.glob('*.json') if not path.is_symlink() and path.is_file()}
    stored = set()
    for path in directory.glob('*.json'):
        body = path.with_suffix('.md')
        if (path.stem not in retired and REQUEST_ID.fullmatch(path.stem)
                and not (path.is_symlink() or body.is_symlink()) and path.is_file() and body.is_file()):
            stored.add(path.stem)
    if not stored:
        return ()
    # A diff misses new untracked records. Comparing live names with one tree listing also covers staged and
    # committed additions, without a Git object lookup for each request.
    listing = git_run(root, 'ls-tree', '-z', baseline, '--', REQUEST_DIR.as_posix() + '/').stdout
    for row in filter(None, listing.split(b'\0')):
        entry, name = row.split(b'\t', 1)
        path = Path(os.fsdecode(name))
        if entry.split()[1] == b'blob' and path.suffix == '.json':
            stored.discard(path.stem)
    return tuple(sorted(stored))
