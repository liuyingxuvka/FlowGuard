"""Shared source identity, Git reads and original-word boundaries."""
from __future__ import annotations

import errno
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache, wraps
from pathlib import Path
from time import perf_counter

CACHE_RELDIR = Path('.flowguard') / 'cache'
CACHE_TIMEOUT = 30      # seconds every connection to the map cache waits for another process's lock: a reader as long
                        # as a writer, so a run that reads while another commits waits for it instead of failing (R85)
CACHE_NOTICE = 5        # seconds `begin_write` waits for the cache's write lock before it says what it waits for
LOCK_WAITS = []         # (cache path, seconds) of each wait of this process for a cache's write lock that passed
                        # CACHE_NOTICE (`begin_write`): the vitest preparation, whose stderr vitest shows nowhere,
                        # reports them in its run's first line (`waited_note`)
SOURCE_EXTS = {'.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.go', '.rs',
               '.java', '.kt', '.cs', '.rb', '.php', '.swift', '.c', '.h', '.cpp', '.hpp'}
DEFAULT_IGNORE = ['.flowguard/**', '.git/**', '**/__pycache__/**', 'node_modules/**',
                  'dist/**', 'build/**', '.venv/**', 'venv/**', '**/*.min.js']


@dataclass
class _StepTimes:
    seconds: dict[str, float] = field(default_factory=dict)
    calls: dict[str, int] = field(default_factory=dict)


@dataclass
class _StepFrame:
    children: float = 0.0


_COMMAND_STEPS = ContextVar('flowguard_command_steps', default=None)
_STEP_FRAME = ContextVar('flowguard_step_frame', default=None)


def steps_active():
    return _COMMAND_STEPS.get() is not None


@contextmanager
def timed_step(name):
    """Record wall time for a step, excluding its timed children."""
    timing = _COMMAND_STEPS.get()
    if timing is None:
        yield
        return
    parent = _STEP_FRAME.get()
    frame = _StepFrame()
    token = _STEP_FRAME.set(frame)
    started = perf_counter()
    try:
        yield
    finally:
        elapsed = perf_counter() - started
        _STEP_FRAME.reset(token)
        if parent is not None:
            parent.children += elapsed
        timing.seconds[name] = timing.seconds.get(name, 0.0) + elapsed - frame.children
        timing.calls[name] = timing.calls.get(name, 0) + 1


@contextmanager
def command_steps(command):
    """Print opt-in timings beside a completed command's ordinary result."""
    if command not in ('check', 'check --static', 'new-task') or os.environ.get('FLOWGUARD_TIMING') != '1' or steps_active():
        yield
        return
    timing = _StepTimes()
    token = _COMMAND_STEPS.set(timing)
    started = perf_counter()
    try:
        yield
    finally:
        _COMMAND_STEPS.reset(token)
    wall = perf_counter() - started
    measured = sum(timing.seconds.values())
    print(f'FlowGuard steps ({command}): wall {wall:.6f} s, measured {measured:.6f} s, unassigned {wall - measured:.6f} s',
          file=sys.stderr)
    for name, seconds in timing.seconds.items():
        calls = timing.calls[name]
        print(f'  {name}: {seconds:.6f} s ({calls} call{"s" if calls != 1 else ""})', file=sys.stderr)



class MapError(Exception):
    """The map file is missing or invalid; the message says what to fix."""


class GitBatchUnavailable(MapError):
    """Git lacks the NUL-delimited object protocol; use the ordinary Git reads."""


@dataclass(frozen=True)
class GitObject:
    oid: str
    kind: str
    size: int
    data: bytes | None


_OBJECT_HEADER = re.compile(rb'([0-9a-f]{40}|[0-9a-f]{64}) (blob|tree|commit|tag) (0|[1-9][0-9]*)')


class GitObjects:
    """Read objects on demand from one Git process scoped to one working directory.

    Git's `missing` frame can also mean it could not read the indicated object.
    The caller must distinguish it from a path absent from a verified tree or index.
    """

    def __init__(self, root):
        self.root = root
        self._resources = ExitStack()
        self._process = None
        self._failure = None

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        status, diagnostic, extra = self._finish(abort=kind is not None)
        if kind is None and (status or extra):
            message = 'unexpected output after the last object' if extra else f'exit status {status}'
            raise self._error(status, diagnostic, message)

    def _start(self):
        # A temporary stderr file lets Git report errors without waiting for a
        # second pipe reader. Unbuffered input makes disposal safe after EPIPE.
        self._stderr = self._resources.enter_context(tempfile.TemporaryFile())
        command = ['git', '-C', str(self.root), 'cat-file', '--batch-command', '--buffer', '-Z']
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=self._stderr, bufsize=0, env={**os.environ, 'LC_ALL': 'C'})
        except FileNotFoundError as error:
            raise MapError('git executable not found: FlowGuard reads the project\'s Git state with it; '
                           'install Git or put it on PATH') from error
        except OSError as error:
            raise MapError(f'git cat-file failed in {self.root}: {error}') from error
        self._process = self._resources.enter_context(process)
        self._output = self._resources.enter_context(io.BufferedReader(process.stdout))

    def _finish(self, *, abort=False):
        process, self._process = self._process, None
        if process is None:
            self._resources.close()
            return 0, b'', False
        try:
            if abort and process.poll() is None:
                process.kill()
            process.stdin.close()
            extra = not abort and bool(self._output.read(1))
            if extra and process.poll() is None:
                process.kill()
            status = process.wait()
            self._stderr.seek(0)
            return status, self._stderr.read(), extra
        finally:
            if process.poll() is None:
                process.kill()
            self._resources.close()

    def _error(self, status, diagnostic, reason):
        if status == 129 and (b"unknown switch `Z'" in diagnostic or b"unknown option `batch-command'" in diagnostic):
            return GitBatchUnavailable('installed Git does not support NUL-delimited object commands')
        detail = os.fsdecode(diagnostic).strip()
        if detail:
            reason += ': ' + detail
        return MapError(f'git cat-file failed in {self.root}: {reason}')

    def info(self, expression: str | bytes) -> GitObject | None:
        return self._query(b'info', expression)

    def read(self, expression: str | bytes) -> GitObject | None:
        return self._query(b'contents', expression)

    def _query(self, command, expression):
        if self._failure is not None:
            error_type, message = self._failure
            raise error_type(message)
        expression = os.fsencode(expression)
        if not expression or b'\0' in expression:
            raise ValueError('invalid Git object expression')
        if self._process is None:
            self._start()
        try:
            # Issue one request and drain its exact response before sending the
            # next, so neither the input pipe nor Git's buffered output can fill.
            pending = memoryview(command + b' ' + expression + b'\0flush\0')
            while pending:
                written = self._process.stdin.write(pending)
                if not written:
                    raise OSError('short Git batch request write')
                pending = pending[written:]
            self._process.stdin.flush()
            return self._frame(expression, contents=command == b'contents')
        except (EOFError, OSError, ValueError) as error:
            # EOF and EPIPE allow Git's own exit and diagnostic to be read. An
            # invalid frame can still leave unread data blocking the child.
            status, diagnostic, _ = self._finish(abort=not isinstance(error, (BrokenPipeError, EOFError)))
            failure = self._error(status, diagnostic, str(error))
            self._failure = type(failure), str(failure)
            raise failure from error

    def _frame(self, expression, *, contents):
        header = bytearray()
        for _ in range(max(256, len(expression) + 32)):
            byte = self._output.read(1)
            if byte == b'\0':
                break
            if not byte:
                raise EOFError('unexpected end of Git object header')
            header.extend(byte)
        else:
            raise ValueError('overlong Git object header')
        if header == expression + b' missing':
            return None
        match = _OBJECT_HEADER.fullmatch(header)
        if match is None:
            raise ValueError('invalid Git object header')
        oid, kind, raw_size = match.groups()
        size = int(raw_size)
        if size > sys.maxsize:
            raise ValueError('Git object size exceeds the platform limit')
        data = None
        if contents:
            data = self._output.read(size)
            if len(data) != size:
                raise EOFError(f'incomplete Git object ({len(data)} of {size} bytes)')
            terminator = self._output.read(1)
            if not terminator:
                raise EOFError('missing Git object terminator')
            if terminator != b'\0':
                raise ValueError('invalid Git object terminator')
        return GitObject(oid.decode('ascii'), kind.decode('ascii'), size, data)


_GIT_READS = ContextVar('flowguard_git_reads', default=None)
_GIT_REF = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})\Z')
_GIT_LOCATION_OVERRIDES = ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',
                           'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES')


@dataclass(frozen=True)
class _GitLocation:
    common: Path
    index: Path
    top: Path
    prefix: str
    head: str
    shallow: bytes
    symbolic_head: bool | None


@dataclass(frozen=True)
class _GitInventory:
    cached: tuple[bytes, ...]
    others: tuple[bytes, ...]
    stage: dict[str, str]


def _nul_list(names):
    return b''.join(name + b'\0' for name in names)


def _plain_git_name(name):
    return all(32 <= byte < 127 and byte not in b'"\\' for byte in name)


def _literal_git_file(relative):
    return (relative not in ('', '.') and not relative.startswith((':', '/'))
            and '..' not in relative.split('/') and not Path(relative).drive)


class _GitReads:
    """Related Git inputs acquired together by a single source-only command."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.location = self._location()
        self._inventory = None
        self._index_stat = None
        self._results = {}
        self._commit_kinds = {}
        self._objects = None
        self._objects_unavailable = False
        self._stack = ExitStack()

    def _location(self):
        result = _run_git(self.root, ('rev-parse', '--path-format=absolute', '--is-inside-work-tree',
                          '--is-inside-git-dir', '--git-common-dir', '--is-shallow-repository',
                          '--git-path', 'index', '--show-toplevel', '--show-prefix', 'HEAD', 'HEAD^{commit}',
                          '--symbolic-full-name', 'HEAD'), allowed=(0, 1, 128, 129))
        rows = result.stdout.splitlines()
        if result.returncode or len(rows) not in (9, 10) or rows[:2] != [b'true', b'false'] or rows[7] != rows[8]:
            return None
        common, shallow, index, top, prefix, head = map(os.fsdecode, rows[2:8])
        if not _GIT_REF.fullmatch(head) or shallow not in ('true', 'false'):
            return None
        symbolic = None
        if len(rows) == 10 and not result.stderr:
            if rows[9] == b'HEAD':
                symbolic = False
            elif rows[9].startswith(b'refs/'):
                symbolic = True
        return _GitLocation(Path(common).resolve(), Path(index), Path(top).resolve(), prefix, head, rows[3], symbolic)

    def matches(self, root):
        return self.location is not None and Path(root).resolve() in (self.root, self.location.top)

    def _listing(self):
        result = _run_git(self.root, ('ls-files', '-t', '--stage', '-z', '--cached', '--others',
                          '--exclude-standard'), allowed=(0, 1, 128, 129))
        if result.returncode:
            return None
        cached, others, stage = [], [], {}
        for line in result.stdout.split(b'\0'):
            if not line:
                continue
            if line.startswith(b'? '):
                others.append(line[2:])
                continue
            metadata, tab, name = line.partition(b'\t')
            fields = metadata.split()
            if not tab or len(fields) != 4:
                return None
            _, mode, oid, status = fields
            cached.append(name)
            if status == b'0' and mode != b'160000':
                stage[os.fsdecode(name)] = oid.decode('ascii')
        return _GitInventory(tuple(cached), tuple(others), stage)

    def inventory(self):
        try:
            stat = self.location.index.stat()
        except OSError:
            return None                 # Let the original Git query diagnose the actual index.
        identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if self._inventory is None or self._index_stat != identity:
            if self._index_stat is not None and self._index_stat != identity:
                self._results.clear()
            self._inventory = self._listing()
            self._index_stat = identity
        return self._inventory

    def _listed(self, arguments):
        requests = {
            ('ls-files', '-z', '-co', '--exclude-standard'): 'all',
            ('ls-files', '-z'): 'cached',
            ('ls-files', '--others', '--exclude-standard', '-z'): 'untracked',
            ('ls-files', '--others', '--exclude-standard'): 'untracked_text',
        }
        kind = requests.get(arguments)
        prefix = arguments[3] if len(arguments) == 4 and arguments[:3] == ('ls-files', '-z', '--') else None
        if kind is None and (prefix is None or prefix != '.flowguard/requests'):
            return None
        files = self.inventory()
        if files is None:
            return None
        if prefix:
            path = os.fsencode(prefix)
            return _nul_list(name for name in files.cached if name == path or name.startswith(path + b'/'))
        if kind == 'cached':
            return _nul_list(files.cached)
        if kind == 'all':
            return _nul_list((*files.others, *files.cached))
        if kind == 'untracked':
            return _nul_list(files.others)
        if all(map(_plain_git_name, files.others)):
            return b''.join(name + b'\n' for name in files.others)
        return None

    def _changed(self, revision):
        if self.inventory() is None:
            return None
        key = 'changes', revision
        if key in self._results:
            return self._results[key]
        result = _run_git(self.root, ('diff', '--name-status', '-z', '--relative', revision, '--'),
                          allowed=(0, 1, 128, 129))
        fields = result.stdout.split(b'\0')
        statuses, names = fields[:-1:2], fields[1:-1:2]
        # A forced rename scan can differ from the default scan. Keep the original calls whenever additions
        # and deletions can pair, a rename/copy was found, or Git used a shape we cannot project unambiguously.
        safe = (not result.returncode and fields[-1] == b'' and len(statuses) == len(names)
                and all(status in (b'A', b'D', b'M', b'T', b'U', b'X', b'B') for status in statuses)
                and not (b'A' in statuses and b'D' in statuses))
        self._results[key] = tuple(names) if safe else None
        return self._results[key]

    def _difference(self, arguments):
        if len(arguments) < 3 or arguments[-1] != '--' or not _GIT_REF.fullmatch(arguments[-2]):
            return None
        options = arguments[1:-2]
        if options not in (('--name-only', '--relative'),
                           ('--name-only', '-z', '--relative', '--no-renames'),
                           ('-M', '--name-status', '-z', '--relative', '--diff-filter=R')):
            return None
        names = self._changed(arguments[-2])
        if names is None:
            return None
        if options[0] == '-M':
            return b''
        if '-z' in options:
            return _nul_list(names)
        if all(map(_plain_git_name, names)):
            return b''.join(name + b'\n' for name in names)
        return None

    def _ordered(self, root, arguments):
        key = root, arguments
        if key not in self._results:
            result = _run_git(root, arguments, allowed=(0, 1, 128, 129))
            self._results[key] = result.stdout if not result.returncode else None
        return self._results[key]

    def object(self, expression, *, contents=False):
        if self._objects_unavailable:
            return None
        if self._objects is None:
            self._objects = self._stack.enter_context(GitObjects(self.root))
        try:
            return self._objects.read(expression) if contents else self._objects.info(expression)
        except GitBatchUnavailable:
            self._objects_unavailable = True
            return None                 # Older Git still answers the same ordinary object commands.

    def commit(self, revision):
        if not _GIT_REF.fullmatch(revision):
            return False
        if revision == self.location.head:
            return True
        if revision not in self._commit_kinds:
            item = self.object(revision)
            self._commit_kinds[revision] = item is not None and item.kind == 'commit'
        return self._commit_kinds[revision]

    def tree_object(self, root, revision, relative):
        if not _literal_git_file(relative) or not self.commit(revision):
            return None
        prefix = self.location.prefix if Path(root).resolve() == self.root else ''
        return self.object(revision + ':' + prefix + relative)

    def stdout(self, root, arguments):
        if arguments == ('rev-parse', '--is-shallow-repository'):
            return self.location.shallow + b'\n'
        if arguments == ('rev-parse', '--show-toplevel'):
            return os.fsencode(self.location.top) + b'\n'
        if arguments in (('rev-parse', '-q', '--verify', self.location.head + '^{commit}'),
                         ('rev-parse', '--verify', self.location.head + '^{commit}')):
            return self.location.head.encode('ascii') + b'\n'
        if (arguments[:-1] in (('rev-parse', '-q', '--verify'), ('rev-parse', '--verify'))
                and arguments[-1].endswith('^{commit}') and self.commit(revision := arguments[-1][:-9])):
            return revision.encode('ascii') + b'\n'
        if arguments == ('rev-list', '--left-right', '--count', f'{self.location.head}...HEAD'):
            return b'0\t0\n'
        if arguments[0] == 'ls-files' and root == self.root:
            return self._listed(arguments)
        if arguments[0] == 'diff' and root == self.root:
            return self._difference(arguments)
        if (arguments[0] == 'ls-tree' and arguments[1:3] == ('-r', '-z') and len(arguments) == 4
                and _GIT_REF.fullmatch(arguments[3])):
            return self._ordered(root, arguments)
        if (arguments[:3] == ('rev-list', '--left-right', '--count') and len(arguments) == 4
                and arguments[3].endswith('...HEAD') and _GIT_REF.fullmatch(arguments[3][:-7])):
            return self._ordered(root, arguments)
        if arguments[:2] == ('cat-file', 'blob') and len(arguments) == 3 and _GIT_REF.fullmatch(arguments[2]):
            item = self.object(arguments[2], contents=True)
            return item.data if item is not None and item.kind == 'blob' else None
        return None


@contextmanager
def git_read_scope(root):
    """Share fresh, read-only Git inputs within static checking and task preview."""
    place = Path(root).resolve()
    if (_GIT_READS.get() is not None or any(name in os.environ for name in _GIT_LOCATION_OVERRIDES)
            or not any((parent / '.git').exists() for parent in (place, *place.parents))):
        yield
        return
    view = _GitReads(place)
    token = _GIT_READS.set(view)
    try:
        with view._stack:
            yield
    finally:
        _GIT_READS.reset(token)


def _git_reads(root):
    view = _GIT_READS.get()
    return view if view is not None and view.matches(root) else None



def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()



def _run_git(root, arguments, *, allowed=(0,), input=None, env=None):
    try:
        result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, input=input, env=env)
    except FileNotFoundError as error:
        raise MapError("git executable not found: FlowGuard reads the project's Git state with it; "
                       "install Git or put it on PATH") from error
    if result.returncode not in allowed:
        reason = os.fsdecode(result.stderr).strip() or f"exit status {result.returncode}"
        raise MapError(f"git {arguments[0]} failed in {root}: {reason}")
    return result


def git_run(root, *arguments: str, allowed=(0,), input: bytes | None = None, env=None) -> subprocess.CompletedProcess:
    """Run Git with its own errors. A read scope can share known source-only calls."""
    if arguments and 0 in allowed and input is None and env is None and (view := _git_reads(root)) is not None:
        data = view.stdout(Path(root).resolve(), arguments)
        if data is not None:
            return subprocess.CompletedProcess(['git', '-C', str(root), *arguments], 0, data, b'')
    return _run_git(root, arguments, allowed=allowed, input=input, env=env)



def git_common_directory(root) -> Path | None:
    """Decide the Git mode once: the repository's shared Git directory, or None when root is in no Git repository.

    A .git in root or a parent, or GIT_DIR, means a repository. Git exits 128 both where there is none and for a
    repository it cannot open (one owned by another user, a damaged .git), so in a repository that exit raises; a
    folder in no repository needs no Git executable. A folder inside the Git directory itself (a cache under
    .git/) has no work tree, so Git says it is not inside one and it is read as a folder without Git. Any other
    folder outside a work tree (a checkout whose repository says core.bare=true) raises with Git's refusal."""
    if (view := _git_reads(root)) is not None:
        return view.location.common
    place = Path(root).resolve()
    repository = "GIT_DIR" in os.environ or any((folder / ".git").exists() for folder in (place, *place.parents))
    if not repository and shutil.which("git") is None:
        return None
    result = git_run(root, "rev-parse", "--is-inside-work-tree", "--is-inside-git-dir", "--git-common-dir",
                     allowed=(0, 128))
    if result.returncode:
        if repository:
            reason = os.fsdecode(result.stderr).strip() or f"exit status {result.returncode}"
            raise MapError(f"git rev-parse failed in {root}: {reason}")
        return None
    inside, in_git_directory, directory = (os.fsdecode(result.stdout).strip().split("\n") + ["", ""])[:3]
    if inside.strip() != "true":
        if in_git_directory.strip() == "true":
            return None
        git_run(root, "rev-parse", "--show-toplevel")  # raises with Git's refusal ("must be run in a work tree")
        raise MapError(f"git rev-parse in {root} names a repository but no work tree")
    directory = Path(directory.strip())
    return (directory if directory.is_absolute() else Path(root) / directory).resolve()



def git_head(root) -> str | None:
    """The HEAD commit of a Git repository, or None on a branch that has no commit yet.

    A HEAD that names neither a commit nor a branch still to be born (a broken branch ref, a damaged detached
    HEAD) raises with Git's own diagnosis."""
    if (view := _git_reads(root)) is not None:
        return view.location.head
    found = git_run(root, "rev-parse", "-q", "--verify", "HEAD", allowed=(0, 1))
    if not found.returncode:
        return os.fsdecode(found.stdout).strip()
    if git_run(root, "symbolic-ref", "-q", "HEAD", allowed=(0, 1, 128)).returncode == 0:
        return None  # HEAD names a branch with no commit yet; a broken branch ref makes symbolic-ref exit 128
    git_run(root, "log", "-1", "--format=%H")  # raises with Git's diagnosis ("your current branch appears to be broken")
    raise MapError(f"HEAD in {root} names no commit and no new branch")



def git_symbolic_head(root) -> bool:
    """Whether HEAD is attached, from the same Git snapshot as its resolved commit in a static check."""
    view = _git_reads(root)
    if view is not None and view.location.symbolic_head is not None:
        return view.location.symbolic_head
    return git_run(root, 'symbolic-ref', '-q', 'HEAD', allowed=(0, 1)).returncode == 0


def git_path_object(root, revision: str, relative: str) -> str | None:
    """The blob id of the file `relative` at a tree-ish, or in the index (stage 0) when revision is ":".

    None when Git lists no file there: no entry, or one that is no file (a folder, whose tree took the place of a
    file of that name in an earlier commit or will in a later one, or a submodule's commit). Git lists entries with
    ls-tree and ls-files, which exit 0 with no entry for an absent path and fail with Git's message for a tree or
    index it cannot read; rev-parse --verify exits 1 for both, so it never answers this question."""
    relative = Path(relative).as_posix()  # Git lists names with "/", relative to root
    view = _git_reads(root)
    if revision == ":":
        if (view is not None and Path(root).resolve() == view.root and _literal_git_file(relative)
                and (files := view.inventory()) is not None):
            return files.stage.get(relative)
        literal = {**os.environ, "GIT_LITERAL_PATHSPECS": "1"}  # the name is one file, never a glob pattern
        listing, field = git_run(root, "ls-files", "--stage", "-z", "--", relative, env=literal).stdout, 1
    else:
        if view is not None and (item := view.tree_object(root, revision, relative)) is not None:
            return item.oid if item.kind == 'blob' else None
        listing, field = git_run(root, "ls-tree", "-z", revision, "--", relative).stdout, 2
    for row in listing.split(b"\0"):
        description, _, name = row.partition(b"\t")
        fields = description.split()
        if os.fsdecode(name) == relative and (revision != ":" or fields[2] == b"0"):
            # ls-tree: mode, type, object; ls-files --stage: mode, object, stage (a submodule's mode is 160000)
            is_file = fields[1] == b"blob" if revision != ":" else fields[0] != b"160000"
            return os.fsdecode(fields[field]) if is_file else None
    return None



def git_blob(root, revision: str, relative: str) -> bytes | None:
    """The raw bytes of `relative` at a commit, or in the index when revision is ":", in a known Git repository.

    None only when no file is there (no entry, a folder or a submodule, `git_path_object`); a commit missing from
    this clone, a tree Git cannot read or a failing Git raises."""
    if revision != ":" and git_run(root, "rev-parse", "-q", "--verify", revision + "^{commit}", allowed=(0, 1)).returncode:
        raise MapError(f"commit {revision} is not in the Git repository at {root}")
    found = git_path_object(root, revision, relative)
    if found is None:
        return None
    return git_run(root, "cat-file", "blob", found).stdout


def git_blobs(root, revision: str, relatives) -> dict[str, bytes | None]:
    """What git_blob(root, revision, path) gives of each of `relatives` at one commit, by the path as given, read
    with one commit check, one listing per batch of paths and one `cat-file --batch` in place of three Git runs per
    path. Only what this batch reads as git_blob does is given: a path a listing of several paths reads otherwise
    (a folder another path lies in, `..` or a magic name Git rewrites), an object that is no blob, and every path of
    a commit, listing or batch Git cannot read are left out, for git_blob to read alone when its caller reads it:
    None for a folder or a submodule, which is no file there, else Git's message."""
    return git_blob_batches(root, {revision: relatives}, verify_allowed=(0, 1)).get(revision, {})


def _git_listed_blobs(root, revision, relatives, verify_allowed):
    wanted = {relative: Path(relative).as_posix() for relative in dict.fromkeys(relatives)}
    if not wanted or git_run(root, "rev-parse", "-q", "--verify", revision + "^{commit}", allowed=verify_allowed).returncode:
        return {}
    names = list(dict.fromkeys(wanted.values()))
    folders = {name[:index] for name in names for index, char in enumerate(name) if char == "/"}
    listed = [name for name in names if name not in folders and not name.startswith((":", "/")) and ".." not in name.split("/")]
    if (view := _git_reads(root)) is not None and len(listed) == len(names):
        entries = {name: view.tree_object(root, revision, name) for name in listed}
        if all(item is not None and item.kind == 'blob' for item in entries.values()):
            return {relative: entries[name].oid for relative, name in wanted.items()}
    objects, batch, length = {}, [], 0
    for index, name in enumerate(listed):
        batch.append(name)
        length += len(name) + 1
        if length > 8000 or index == len(listed) - 1:     # a command line Windows accepts
            listing = git_run(root, "ls-tree", "-z", revision, "--", *batch, allowed=(0, 1, 128))
            if listing.returncode:
                return {}
            asked = set(batch)
            for row in listing.stdout.split(b"\0"):
                description, _, entry = row.partition(b"\t")
                entry = os.fsdecode(entry)
                if entry in asked and entry not in objects:     # git_path_object: the first entry of that name
                    objects[entry] = os.fsdecode(description.split()[2])
            batch, length = [], 0
    eligible = set(listed)
    return {relative: objects.get(name) for relative, name in wanted.items() if name in eligible}


def git_blob_batches(root, requests, *, verify_allowed=(0, 1, 128)):
    """The safe read-ahead subset of git_blob reads, keyed first by revision and then path.

    Resolve each revision's paths as in git_blobs, then read the distinct objects together. A path left out of
    the batch is still read by git_blob at the time its caller needs it, with Git's ordinary errors.
    """
    listed = {revision: _git_listed_blobs(root, revision, paths, verify_allowed)
              for revision, paths in requests.items()}
    blobs = git_blob_objects(root, (oid for objects in listed.values() for oid in objects.values() if oid is not None))
    return {revision: {relative: blobs.get(found) for relative, found in objects.items()
                       if found is None or found in blobs}
            for revision, objects in listed.items()}


def git_blob_objects(root, objects):
    """Read the distinct blob ids from a tree listing through the same batched Git view."""
    unique = dict.fromkeys(objects)
    blobs = {}
    view = _git_reads(root) if unique else None
    if view is not None:
        for found in unique:
            item = view.object(found, contents=True)
            if item is not None and item.kind == 'blob':
                blobs[found] = item.data
    pending = unique.keys() - blobs.keys()
    if pending:
        unique = [found for found in unique if found in pending]
        output = git_run(root, "cat-file", "--batch", input=("\n".join(unique) + "\n").encode(), allowed=(0, 1, 128))
        if output.returncode:
            return {}
        output, position = output.stdout, 0
        for found in unique:
            end = output.index(b"\n", position)
            header, position = output[position:end].split(), end + 1
            if len(header) == 3:
                size = int(header[2])
                if header[1] == b"blob":
                    blobs[found] = output[position:position + size]
                position += size + 1
    return blobs


def git_renames(root, revision: str) -> dict[str, str]:
    """{path now: path at `revision`} of each file Git's rename detection (`diff -M`) finds moved since that
    commit, both paths relative to root (`--relative`: below the repository's top folder a move across root's edge
    is none). Git compares only the files it tracks, so a file moved without `git add` (an untracked one) is no
    rename. The one reader of renames: the map's `Change.renamed` and the comparisons read it."""
    parts = git_run(root, "diff", "-M", "--name-status", "-z", "--relative", "--diff-filter=R", revision, "--").stdout.split(b"\0")
    return {os.fsdecode(parts[index + 2]): os.fsdecode(parts[index + 1])
            for index in range(0, len(parts) - 2, 3) if parts[index].startswith(b"R")}


def git_files(root) -> frozenset[str]:
    """The project's files under root, relative to root: in a Git work tree the files Git lists, tracked ones and
    untracked ones it does not ignore; outside Git the files the map's own folder walk finds (`inventory.list_files`,
    which skips .git, node_modules, __pycache__ and .venv). A run reads them once for its block, whose shortened
    paths may name no other of these files (`signals.render_block`): `a/orders.py` beside `b/orders.py` is
    `a/orders.py`, with Git or without."""
    if git_common_directory(root) is None:
        from .inventory import list_files
        return frozenset(list_files(Path(root)))
    listed = git_run(root, "ls-files", "-z").stdout + git_run(root, "ls-files", "--others", "--exclude-standard", "-z").stdout
    return frozenset(os.fsdecode(name) for name in listed.split(b"\0") if name)



def atomic_write_text(path: Path, text: str, *, newline=None) -> None:
    """Replace the file atomically, leaving no partial shared file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False,
                                         newline=newline) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)



def normalize_newlines(data: bytes) -> bytes:
    """Canonical physical source newlines for fingerprints and equivalence checks."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


# The byte order marks project text may start with, and the encoding each selects.
TEXT_BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


def decode_text(data: bytes) -> tuple[str, bytes, str]:
    """(text, bom, encoding) of project text that FlowGuard reads and may write back, such as AGENTS.md and
    CLAUDE.md: a BOM selects UTF-8 or UTF-16 (little or big endian, as Windows PowerShell 5.1's `>` writes it) and is
    not part of the text; without one the bytes are UTF-8. `bom + text.encode(encoding)` gives the bytes back. Raises
    UnicodeDecodeError for bytes that encoding cannot read (a Latin-1 file)."""
    for bom, encoding in TEXT_BOMS:
        if data.startswith(bom):
            return data[len(bom):].decode(encoding), bom, encoding
    return data.decode("utf-8"), b"", "utf-8"


NO_TEXT = "is no UTF-8 or UTF-16 text"     # what `document_text` says of bytes `decode_text` cannot read


def document_text(name: str, data: bytes) -> tuple[tuple[str, bytes, str] | None, str]:
    """((text, bom, encoding), '') of a project document FlowGuard compares text from or writes back (AGENTS.md and
    CLAUDE.md for the brief and init, a document a rule's source quotes, the file of a ledger entry's rule), read by
    `decode_text`, the one route for all of them (Z-6); (None, problem) when its bytes are no such text, the problem
    naming the file and giving the decoder's own error (`AGENTS.md is no UTF-8 or UTF-16 text: 'utf-8' codec can't
    decode byte 0xe9 in position 3: invalid continuation byte`), which the caller reports or raises."""
    try:
        return decode_text(data), ""
    except UnicodeDecodeError as error:
        return None, f"{name} {NO_TEXT}: {error}"



def literal_value(node, default=None):
    """The literal value of a Python syntax node or source text, or `default` when it is none: the one literal
    reader of the package (the map's JS/TS constants, the cache screen, the owners' constants, the dependency
    closure). A value too deep to read is not a literal either."""
    import ast
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return default


def content_digest(path: Path, *, data: bytes | None = None, source_only: bool = False) -> str:
    """Normalize source newlines; a checked non-source input keeps its real bytes.

    The default preserves the existing general content identity. Input receipts
    select source_only so binary/resources cannot alias different staged bytes.
    """
    raw = path.read_bytes() if data is None else data
    if not source_only or path.suffix in SOURCE_EXTS:
        raw = normalize_newlines(raw)
    return sha256_bytes(raw)



def read_source(path: Path, *, data: bytes | None = None) -> str:
    """Read Python's declared encoding strictly. Other source text keeps the UTF-8 replacement policy."""
    raw = path.read_bytes() if data is None else data
    data = normalize_newlines(raw)
    if path.suffix != '.py':
        return data.decode('utf-8-sig', errors='replace')
    encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    try:
        return data.decode(encoding)
    except (LookupError, UnicodeDecodeError) as error:
        raise SyntaxError(str(error)) from error



def safe_stdio() -> None:
    """Print text the console code page cannot encode as escapes instead of crashing (Windows cp1252/GBK)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass



class ClosedOutputPipe(BrokenPipeError):
    """The CLI's stdout consumer closed the pipe."""


class _PipeOutput:
    """Identify a broken pipe by the stdout operation that encountered it."""
    def __init__(self, stream):
        self.stream = stream

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def _output(self, operation, *args):
        try:
            return getattr(self.stream, operation)(*args)
        except OSError as exc:
            if isinstance(exc, BrokenPipeError) or sys.platform == "win32" and exc.errno == errno.EINVAL:
                raise ClosedOutputPipe("closed stdout pipe") from exc
            raise

    def write(self, text):
        return self._output("write", text)

    def flush(self):
        return self._output("flush")



def quiet_broken_pipe(command):
    """Exit quietly when a consumer closes stdout, including buffered final output."""
    @wraps(command)
    def run(*args, **kwargs):
        original = sys.stdout
        if not isinstance(original, _PipeOutput):
            sys.stdout = _PipeOutput(original)
        output = sys.stdout
        try:
            result = command(*args, **kwargs)
            output.flush()
            return result
        except ClosedOutputPipe:
            # Prevent another buffered write during interpreter shutdown.
            sys.stdout = open(os.devnull, "w")
            return 0
        finally:
            if sys.stdout is output:
                sys.stdout = original
    return run






def cache_dir(root: Path) -> Path:
    """Disposable cache ignores itself, including in newly adopted repositories."""
    directory = root / CACHE_RELDIR
    directory.mkdir(parents=True, exist_ok=True)
    ignore = directory / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return directory


def begin_write(con) -> None:
    """BEGIN IMMEDIATE on a connection to the map cache, waiting for another process's write as long as any
    connection waits (CACHE_TIMEOUT). Once the wait passes CACHE_NOTICE seconds, one stderr line says what it waits
    for, so a run another FlowGuard run holds up is not silent, and the wait is kept in LOCK_WAITS once it ends; a
    wait that runs out raises sqlite3's error to the caller."""
    import threading
    import time
    name = Path(con.execute('PRAGMA database_list').fetchone()[2])
    notice = threading.Timer(CACHE_NOTICE, _waiting, (name,))
    notice.daemon = True
    started = time.monotonic()
    notice.start()
    try:
        con.execute('BEGIN IMMEDIATE')
    finally:
        notice.cancel()
        notice.join()
    if (waited := time.monotonic() - started) >= CACHE_NOTICE:
        LOCK_WAITS.append((name, waited))


def _waiting(path: Path) -> None:
    here = Path.cwd()
    shown = path.relative_to(here).as_posix() if path.is_relative_to(here) else str(path)
    print(f'flowguard: waiting for {shown} (another FlowGuard run is writing it; {CACHE_NOTICE} s so far, '
          f'at most {CACHE_TIMEOUT} s)', file=sys.stderr, flush=True)


def waited_note(waits) -> str:
    """What a run's first line says of its waits for a cache's write lock that passed CACHE_NOTICE (LOCK_WAITS pairs,
    each path as the run names it), the seconds summed by path: `waited 9 s for .flowguard/cache/map.sqlite (another
    FlowGuard run was writing it)`; '' for none."""
    summed = {}
    for path, seconds in waits:
        summed[path] = summed.setdefault(path, 0) + seconds
    return '; '.join(f'waited {seconds:.0f} s for {path} (another FlowGuard run was writing it)'
                     for path, seconds in summed.items())



def norm(path: str) -> str:
    path = path.replace("\\", "/")
    return path[2:] if path.startswith("./") else path



@lru_cache(maxsize=4096)
def _glob_regex(pattern: str) -> "re.Pattern[str]":
    regex, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            regex, i = regex + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            regex, i = regex + ".*", i + 2
        else:
            c = pattern[i]
            regex += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
            i += 1
    return re.compile(regex)



def glob_match(path: str, pattern: str) -> bool:
    """Glob where '**' crosses directories and '*' stays inside one path segment."""
    return _glob_regex(pattern).fullmatch(path) is not None



def matches_any(path: str, patterns: list[str]) -> bool:
    return any(glob_match(path, p) for p in patterns)


def archive_patterns(configured=None):
    """Paths kept as historical records rather than live project code."""
    if configured is None:
        return ('**/docs/**',)
    if not isinstance(configured, list) or not all(isinstance(item, str) and item.strip('/') for item in configured):
        raise ValueError('[tool.flowguard] archives must be a list of path patterns')
    return tuple(item.strip('/') for item in configured)


def is_archived(path, patterns):
    return any(glob_match(path, pattern) or glob_match(path, pattern + '/**') for pattern in patterns)



def in_test_directory(path: str) -> bool:
    parts = path.split("/")[:-1]
    return "tests" in parts or "test" in parts or "__tests__" in parts


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (name.startswith("test_") or name.endswith("_test.py") or ".test." in name
            or ".spec." in name or in_test_directory(path))



@dataclass
class Finding:
    level: str        # error | warn | info
    code: str         # stable machine code, e.g. file_unmapped
    component: str    # component id or "" when not attributable
    message: str

    def line(self) -> str:
        return f"{self.level.upper():5} {self.code:24} {self.component or '-':26} {self.message}"
