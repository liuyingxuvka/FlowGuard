"""Write-once raw files and their independent first-write byte protection."""

from __future__ import annotations

import json
import os
import re
import shlex
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path

from .common import (atomic_write_text, git_blob, git_common_directory, git_head, git_path_object, git_run,
                     normalize_newlines, sha256_bytes)
from .common import MapError


NO_ORIGINAL_FACT = ("this checkout holds no first commit, first-write receipt or release snapshot of the original "
                    "bytes (a copy without .git, a moved folder, or a Git repository before the first commit)")


class Unverifiable(Exception):
    """No original-byte fact exists for this file here; that is not evidence of an edit."""

    def __init__(self, relative: str, reason=NO_ORIGINAL_FACT):
        self.relative = relative
        self.reason = reason
        super().__init__(f"cannot verify {relative} here: {reason}")


def restore_advice(root, paths, common) -> str:
    """Use an identified original commit, never a possibly damaged or intent-to-add index entry."""
    if common is None:
        return "restore its original bytes from the copy, archive or backup this folder came from"
    root = Path(root).resolve()
    originals = [_first_addition(root, path, common) for path in paths] if not _shallow_boundaries(root) else []
    if originals and all(original is not None for original in originals):
        commits = {original[0] for original in originals}
        if len(commits) == 1:
            command = shlex.join(["git", "-C", str(root), "restore", f"--source={commits.pop()}", "--", *paths])
            return f"restore its original bytes ({command})"
    return "restore its original bytes from the first committed version, archive or backup that holds them"


def _paths(root, relative_path):
    root = Path(root).resolve()
    path = (root / relative_path).resolve()
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError as exc:
        raise MapError(f"immutable file must be inside the project: {relative_path}") from exc
    return root, path, relative


def _common_directory(root: Path):
    return git_common_directory(root)


def _canonical_path(path: Path):
    return Path(os.path.normcase(str(path.resolve()))).as_posix()


def _written_directory(root: Path, common):
    return (common / "flowguard" if common is not None else root / ".flowguard/cache") / "written"


@contextmanager
def archive_write_scope(root: Path):
    """Hold the worktree group's archive write lock until all the record's files and receipts exist."""
    common = _common_directory(root)
    lock = _written_directory(root, common).with_name('archive.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield common


def _written_directories(root: Path, common):
    """Receipt directories for path discovery and write refusal; only the current one supplies a digest."""
    current = _written_directory(root, common)
    previous = _written_directory(root, None)
    return (current,) if current == previous else (current, previous)


def _written_path(root: Path, path: Path, common):
    return _written_directory(root, common) / sha256_bytes(_canonical_path(path).encode("utf-8"))


def _written_paths(root: Path, path: Path, common):
    name = _written_path(root, path, common).name
    return tuple(directory / name for directory in _written_directories(root, common))


def _receipt(path: Path):
    try:
        value = json.loads(path.read_text(encoding="ascii"))
        if (not isinstance(value, dict) or not isinstance(value.get("path"), str)
                or not re.fullmatch("[0-9a-f]{64}", str(value.get("sha256", "")))):
            raise ValueError('expected {"path": ..., "sha256": ...}')
    except (OSError, ValueError) as error:
        raise MapError(f"receipt_unreadable: {path}: {error}") from error
    return value


RELEASE_DIR = Path('.flowguard/release-base')


def _release_records(root):
    path = root / RELEASE_DIR / 'records.json'
    if not path.exists():
        return None
    try:
        item = json.loads(path.read_bytes())
        files = item['files']
        moment = datetime.fromisoformat(item['captured'])
        if (not isinstance(files, dict) or moment.tzinfo is None or moment.utcoffset().total_seconds() != 0
                or any(not isinstance(name, str) or not name.startswith(('.flowguard/requests/', '.flowguard/changes/'))
                       or Path(name).is_absolute() or '..' in Path(name).parts
                       or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
                       for name, digest in files.items())):
            raise ValueError('invalid original-byte snapshot')
        return item
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise MapError(f'release_snapshot_invalid: {path}: {error}') from error


def _stored_digest(root, path, relative, common):
    """One original-byte source, chosen by the file's state; never hash current bytes to learn a baseline.

    Committed in Git: its first committed blob. No Git and in the release snapshot: the snapshot (an
    invalid snapshot raises release_snapshot_invalid). Otherwise: this checkout's first-write receipt for
    the current mode. None of these: Unverifiable."""
    if common is not None:
        first = _first_blob(root, relative, common)
        if first is not None:
            return sha256_bytes(first), 'Git first commit'
    else:
        snapshot = _release_records(root)
        if snapshot is not None and relative in snapshot['files']:
            return snapshot['files'][relative], 'release snapshot'
    written = _written_path(root, path, common)
    if written.is_file():
        return _receipt(written)['sha256'], 'local first-write receipt only; another clone cannot verify it'
    raise Unverifiable(relative)


_ATTRIBUTE_NAMES = ("text", "eol", "filter", "ident", "working-tree-encoding")
_ARCHIVE_ATTRIBUTES = ContextVar('archive_attributes', default=None)


@contextmanager
def archive_attribute_scope(root, paths):
    """Share effective Git attributes in one archive read, loaded on its first actual file check."""
    token = _ARCHIVE_ATTRIBUTES.set((root, paths, {}))
    try:
        yield
    finally:
        _ARCHIVE_ATTRIBUTES.reset(token)


def _batch_attributes(root, relatives):
    paths = {os.fsencode(relative): relative for relative in relatives}
    raw = git_run(root, "check-attr", "-z", "--stdin", *_ATTRIBUTE_NAMES,
                  input=b"\0".join((*paths, b""))).stdout
    fields = raw.split(b"\0")
    rows = list(zip(fields[0:-1:3], fields[1::3], fields[2::3]))
    expected = [(path, name.encode("ascii")) for path in paths for name in _ATTRIBUTE_NAMES]
    if fields[-1] or len(fields) != 3 * len(expected) + 1 or [(path, name) for path, name, _ in rows] != expected:
        raise MapError(f"git check-attr returned malformed attribute data in {root}")
    attributes = {relative: {} for relative in paths.values()}
    for path, name, value in rows:
        attributes[paths[path]][os.fsdecode(name)] = os.fsdecode(value)
    return attributes


def _effective_attributes(root, relative, *, scoped):
    scope = _ARCHIVE_ATTRIBUTES.get() if scoped else None
    if scope is not None and scope[0] == root:
        _, candidates, attributes = scope
        if not attributes:
            attributes.update(_batch_attributes(root, dict.fromkeys((relative, *candidates))))
        if relative in attributes:
            return attributes[relative]
    fields = git_run(root, "check-attr", "-z", *_ATTRIBUTE_NAMES, "--", relative).stdout.split(b"\0")
    return {os.fsdecode(fields[index + 1]): os.fsdecode(fields[index + 2])
            for index in range(0, len(fields) - 1, 3)}


def _attribute_problem(root: Path, relative: str, common, *, scoped=False):
    if common is None:
        return None
    attributes = _effective_attributes(root, relative, scoped=scoped)
    conflicts = {name: value for name, value in attributes.items()
                 if (name == "text" and value != "unset")
                 or (name not in {"text", "eol"} and value not in {"unset", "unspecified"})}
    if conflicts:
        details = ", ".join(f"{name}={value}" for name, value in conflicts.items())
        return f"Git attributes transform immutable bytes in {relative}: {details}; use -text and disable other transforms"
    return None


def prepare_directory(root, relative_dir, extensions):
    """Create a narrow raw-byte guard, preserving an existing attributes file."""
    _, directory, _ = _paths(root, relative_dir)
    directory.mkdir(parents=True, exist_ok=True)
    guard = directory / ".gitattributes"
    if not guard.exists():
        lines = [f"*.{extension.lstrip('.')} -text\n" for extension in extensions]
        with guard.open("xb") as stream:
            stream.write("".join(lines).encode("utf-8"))


def _new_file(root, relative_path):
    root, path, relative = _paths(root, relative_path)
    common = _common_directory(root)
    problem = _attribute_problem(root, relative, common)
    if problem:
        raise MapError(problem)
    candidates = _written_paths(root, path, common)
    written = candidates[0]
    if path.exists() or any(candidate.exists() for candidate in candidates):
        raise MapError(f"immutable file already exists or was written before: {relative}")
    snapshot = _release_records(root)
    if snapshot is not None and relative in snapshot['files']:
        raise MapError(f"immutable file was written before: {relative}")
    if _first_blob(root, relative, common) is not None:
        raise MapError(f"immutable file was committed before: {relative}")
    return path, written


def validate_new_files(root, relative_paths):
    """Check a coupled set before writing its first file; persist no check state."""
    for path in relative_paths:
        _new_file(root, path)


# flowguard: event RECORD_WRITE(root: str | Path, relative_path: str | Path, raw: bytes, _created: list | None)
def write_once(root: str | Path, relative_path: str | Path, raw: bytes, *, _created: list | None = None):
    """Save exact bytes once and protect them outside editable sidecar metadata."""
    path, written = _new_file(root, relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        if _created is not None:
            _created.append(path)
        stream.write(raw)
    written.parent.mkdir(parents=True, exist_ok=True)
    with written.open("x", encoding="ascii") as stream:
        if _created is not None:
            _created.append(written)
        stream.write(json.dumps({"path": path.as_posix(), "sha256": sha256_bytes(raw)}) + "\n")


# flowguard: same ORIGINAL_BYTES(root: str | Path, relative_path: str | Path) -> body: bytes
def read_original_bytes(root: str | Path, relative_path: str | Path) -> bytes:
    """Read a contained original without decoding or changing its byte representation."""
    _, path, _ = _paths(root, relative_path)
    return path.read_bytes()


_ARCHIVE = ".flowguard/requests"
_SHALLOW = "the history is shallow (a clone with fetch-depth 0 reads the first commit)"
_HISTORY = ContextVar('original_file_history', default=None)


@contextmanager
def history_scope():
    """Share the immutable Git additions query and per-file results for one command."""
    if _HISTORY.get() is not None:
        yield
        return
    token = _HISTORY.set({})
    try:
        yield
    finally:
        _HISTORY.reset(token)


def _cached_history(key, read):
    cache = _HISTORY.get()
    if cache is None:
        return read()
    if key not in cache:
        cache[key] = read()
    return cache[key]


def _addition_rows(root, path, *, all_refs=False):
    """List all Git additions for each path in one log, including additions recorded only by a merge."""
    def read():
        if git_head(root) is None:
            return {}
        references = ("--all",) if all_refs else ()
        log = git_run(root, "log", *references, "-m", "--full-history", "--topo-order", "--no-renames",
                      "--diff-filter=A", "--reverse", "--relative", "--format=%x00%H %P", "--name-only", "-z",
                      "--", path)
        rows = {}
        for entry in log.stdout.removeprefix(b"\0").split(b"\0\0"):
            header, _, paths = entry.partition(b"\0")
            if not header:
                continue
            commit, *parents = header.decode("ascii").split()
            for name in paths.removeprefix(b"\n").split(b"\0"):
                if name:
                    rows.setdefault(os.fsdecode(name), {})[commit] = tuple(parents)
        return rows
    return _cached_history((root, path, all_refs), read)


def _shallow_boundaries(root, *, fresh=False):
    def read():
        if fresh:
            shallow, listing = git_run(root, "rev-parse", "--is-shallow-repository", "--git-path", "shallow").stdout.splitlines()
        else:
            shallow = git_run(root, "rev-parse", "--is-shallow-repository").stdout.strip()
            listing = git_run(root, "rev-parse", "--git-path", "shallow").stdout if shallow == b"true" else b""
        if shallow != b"true":
            return set()
        return set((root / os.fsdecode(listing).strip()).read_text(encoding="ascii").splitlines())
    return read() if fresh else _cached_history((root, "shallow boundaries"), read)


def _ancestor(root, earlier, later):
    status = git_run(root, "merge-base", "--is-ancestor", earlier, later, allowed=(0, 1))
    return status.returncode == 0


def _first_additions(root, relative, common):
    """The independent first additions of a path on branches merged into this checkout."""
    if common is None:
        return ()
    root = Path(root).resolve()
    group = _ARCHIVE if relative.startswith(_ARCHIVE + "/") else relative

    def read():
        originals = {}
        for commit, parents in _addition_rows(root, group).get(relative, {}).items():
            if commit in _shallow_boundaries(root):
                raise Unverifiable(relative, _SHALLOW)
            if any(_ancestor(root, earlier, commit) for earlier in originals):
                continue
            if len(parents) > 1 and any(git_path_object(root, parent, relative) is not None for parent in parents):
                continue
            blob = git_blob(root, commit, relative)
            if blob is None:
                raise MapError(f"git log names {commit} as the commit that added {relative}, but it holds no such file")
            originals[commit] = blob
        return tuple(originals.items())

    return _cached_history((root, relative, 'first addition'), read)


def _first_addition(root, relative, common):
    """An immutable original must have one set of bytes."""
    versions = _first_additions(root, relative, common)
    if not versions:
        return None
    first, raw = versions[0]
    for other, candidate in versions[1:]:
        if candidate != raw:
            raise MapError(f"two originals of {relative}: {first}, {other}")
    return first, raw


def _first_blob(root: Path, relative: str, common):
    original = _first_addition(root, relative, common)
    return None if original is None else original[1]


def inspect_integrity(root, relative_path):
    """Return the byte problem, source of the original bytes, and unstaged placeholder notice."""
    root, path, relative = _paths(root, relative_path)
    if not path.is_file():
        return f"immutable file is missing: {relative}", '', ''
    common = _common_directory(root)
    problem = _attribute_problem(root, relative, common, scoped=True)
    if problem:
        return problem, '', ''
    expected, source = _stored_digest(root, path, relative, common)
    if sha256_bytes(read_original_bytes(root, relative)) != expected:
        return f"immutable file bytes changed: {relative}", source, ''
    if common is not None:
        indexed = git_blob(root, ":", relative)
        if indexed is not None and sha256_bytes(indexed) != expected:
            status = git_run(root, "status", "--porcelain=v1", "-z", "--", relative).stdout
            if status[:2] == b" A":
                return None, source, f"intent-to-add, not staged: git add {shlex.quote(relative)} stages its bytes"
            return f"immutable file index bytes changed: {relative}", source, ''
    return None, source, ''


def integrity_problem(root, relative_path):
    """Return the byte diagnostic, raising Unverifiable when no original-byte fact exists here."""
    return inspect_integrity(root, relative_path)[0]


def _named_paths(root: Path, *arguments):
    """Paths a Git listing names; a failing Git raises with its own message."""
    result = git_run(root, *arguments)
    return {os.fsdecode(value).lstrip("\n") for value in result.stdout.split(b"\0") if value.strip(b"\n")}


def _committed_digest(root: Path, relative: str, expected):
    history = git_run(root, "log", "--all", "--format=%H", "--", relative)
    for commit in history.stdout.split():
        blob = git_blob(root, commit.decode("ascii"), relative)  # None: the commit that deleted it
        if blob is not None and sha256_bytes(blob) == expected:
            return True
    return False


def receipt_digests(root, common, *, fresh=False):
    """The stored receipt index keeps old checkout paths; writers read it afresh under the lock."""
    def read():
        receipts = {}
        for directory in _written_directories(root, common):
            for path in directory.iterdir() if directory.is_dir() else ():
                if path.is_file():
                    value = _receipt(path)
                    receipts[Path(value['path'])] = value['sha256']
        return receipts
    return read() if fresh else _cached_history((root, common, 'first-write receipts'), read)


def first_committed_bytes(root, relative):
    return _first_blob(Path(root).resolve(), Path(relative).as_posix(), _common_directory(root))


def first_committed_versions(root, relative):
    """First additions for a ledger that can be initialized independently on merged branches."""
    return _first_additions(Path(root).resolve(), Path(relative).as_posix(), _common_directory(root))


def protected_paths(root, relative_dir) -> set[str]:
    """Discover immutable paths, including files deleted before their first commit."""
    root, directory, relative = _paths(root, relative_dir)
    common = _common_directory(root)
    historical = None
    paths = set()
    snapshot = _release_records(root)
    if snapshot is not None:
        paths.update(name for name in snapshot['files'] if name.startswith(relative.rstrip('/') + '/'))
    group = _ARCHIVE if relative == _ARCHIVE or relative.startswith(_ARCHIVE + "/") else relative
    if common is not None:
        paths.update(_named_paths(root, "ls-files", "-z", "--", relative))
        current = _addition_rows(root, group)
        paths.update(path for path in current if path.startswith(relative + '/'))
    for absolute, digest in receipt_digests(root, common).items():
        if not absolute.is_relative_to(directory):
            continue  # The receipt directory is shared: this receipt is for another directory's file.
        candidate = absolute.relative_to(root).as_posix()
        if common is not None and not absolute.exists() and candidate not in paths:
            if historical is None:
                historical = _addition_rows(root, group, all_refs=True)
            if candidate in historical and _committed_digest(root, candidate, digest):
                continue
        paths.add(candidate)
    return {path for path in paths if Path(path).name != ".gitattributes"}
