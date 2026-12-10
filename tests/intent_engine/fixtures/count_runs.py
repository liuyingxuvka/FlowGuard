"""Count what one FlowGuard command does on a reference project, without reading a clock (R20261209-99a2: nothing
is timed; U6a proves "not heavier" by counts, U6b measured FlowGuard 7.0.0 with this module). Test data, not
product code.

`count(python, root, tool, *arguments, out=)` runs the command with `root` as its folder. `tool` is

- `flowguard` (`flowguard.__main__.main(arguments)`) or `pytest` (`pytest.main(arguments)`, the plugin loaded as the
  project opts in): one child of `python` (`-I -B`: no user paths, no bytecode written, standard input empty) counts
  itself;
- `vitest` (`node node_modules/vitest/vitest.mjs *arguments`, the first `node_modules/vitest` at or above `root`):
  Vitest gets `python` as `FLOWGUARD_PYTHON`, and every Python process of the run (FlowGuard's `prepare` and its
  `report --worker-verdict`) counts itself through the `sitecustomize` module `SITE` puts first on `PYTHONPATH`; it
  then loads the `sitecustomize` it hides. The step's counts are the sum over those processes (`counted_processes`).

Each counting process installs an audit hook, which a process cannot remove, so it never runs in the test process
(`runtime.py` installs one there). It counts:

- `open` events of files under `root`, apart from `__pycache__` folders and `.pyc` files (Python's own imports),
  by area: `cache` (`.flowguard/cache`), `pytest_cache` (`.pytest_cache` and the `pytest-cache-files-*` folder
  pytest makes it in) and `project` (the rest), each split into reads and writes (a mode with `w`, `a`, `x` or `+`,
  or `os.open` flags that write), and the opens of each file (`files`). A name made of a process id, a clock or
  random characters is kept as `*`, so that `files` names the same files on every run: pytest's folder, and in the
  cache the Vitest observation folder and files (`obs-<pid>-<ms>/obs-<pid>-<thread>-<ticks>-<uuid>.jsonl`) and the
  `tempfile` names an atomic write replaces (`tmp` and eight characters);
- `subprocess.Popen` events: every process, those whose `argv[0]` is Git (and how many of each Git command,
  `git_commands`), those that run pytest (a pytest program, or `-m pytest` wherever the interpreter's own options
  put it); `os.fork` events (`forks`: a map build's parse workers);
- `sqlite3.connect` events of the map store (`map.sqlite`, the map loads) and of the task cache (`task.sqlite`), and
  the SQL statements each connection runs (`sqlite3.connect` wrapped to give each connection a trace callback;
  the audit event comes before the connection is ready for one), by the file it opened (`sql_map`, `sql_task`,
  `sql_other`; a database a connection attaches counts as that connection's) and in all (`sql_statements`);
- the map builds (`flowguard.structure.store.build` calls) and the files they parsed and linked, as each build's
  own stats count them (`map_files_parsed`, `map_files_linked`: S2's "files relinked");
- the map check stages `owners.static_findings` read from its memo (`map_stages_loaded`: `_loaded_map_stage` calls)
  and those it computed and saved for the memo (`map_stages_saved`: `_saved_map_stage` calls; a stage computed while
  no memo is kept, as under `--all`, is in neither: U19c's "stages computed" after `check --static`);
- the lookups of `flowguard.intent.flow._resolved` (`resolved_calls`, hits and misses of its `lru_cache`) and the
  paths it resolved (`resolved_misses`), when the process imported that module (U19b);
- the jobs sent to the sealed comparison (`sealed_jobs`: the JSON list a `sealed.mjs` process gets on its standard
  input, through `Popen.communicate`; U19a);
- the bytes the process read from its standard input (`stdin_bytes`: in a Vitest run, what the Vitest side sent
  `report --worker-verdict`; U11a);
- `pytest.main` calls a FlowGuard command makes (the pytest batches `check` runs in its own process).

`count` adds the command's exit status, the number of processes counted, the size of each file under
`.flowguard/cache` before and after it, and the size of each run receipt (`last_lines*` in `task.sqlite`) after it.
SQLite reads and writes its files in C, so its bytes are seen only as those sizes. Not every size is FlowGuard's own
doing: `check-output.txt` keeps pytest's output, whose length depends on the machine (an installed FlowGuard, unlike
an editable one, makes pytest warn that it cannot rewrite modules already imported, naming their absolute path) and
on the seconds pytest prints; a comparison reads the bytes a step wrote (after minus before) or leaves that file out.
Some sizes differ by a few bytes from run to run because 7.0 writes the seconds a step took into the file: the run
receipts, and the Vitest plan (`vitest/plan-*.json`, its `prepare_seconds`); this module reads no clock itself.
The child of a `pytest` step imports FlowGuard before pytest starts, to count its map builds, so the same warning
reaches that step's pytest output; what FlowGuard reads and runs is unchanged."""
import json
import os
import shutil
import subprocess
from pathlib import Path

# The whole-number counts of a step, in the order a capture compares repeats by (`capture_7_0.keep`, which leaves
# out the cache totals: it keeps each cache file's largest size).
NUMBERS = ('git_processes', 'processes', 'pytest_processes', 'forks', 'counted_processes', 'project_reads',
           'project_writes', 'cache_reads', 'cache_writes', 'pytest_cache_reads', 'pytest_cache_writes', 'map_loads',
           'task_db_opens', 'sql_statements', 'sql_map', 'sql_task', 'sql_other', 'map_builds', 'map_files_parsed',
           'map_files_linked', 'map_stages_loaded', 'map_stages_saved', 'resolved_calls', 'resolved_misses',
           'pytest_batches', 'sealed_jobs', 'stdin_bytes', 'cache_bytes_before', 'cache_bytes_after', 'exit')

# Installs the counters in the process that runs it; `root` (the project) and `out` (where its counts go at exit)
# are set before it. It defines `run_pytest` (pytest's own `main`) and `batch` (that `main`, counted).
COUNTER = r'''
import atexit, json, os, re, sys
roots = {os.path.abspath(root), os.path.realpath(root)}
counts = {f'{area}_{kind}': 0 for area in ('project', 'cache', 'pytest_cache') for kind in ('reads', 'writes')}
counts.update(processes=0, git_processes=0, pytest_processes=0, forks=0, map_loads=0, task_db_opens=0,
              sql_statements=0, sql_map=0, sql_task=0, sql_other=0, map_builds=0, map_files_parsed=0,
              map_files_linked=0, map_stages_loaded=0, map_stages_saved=0, resolved_calls=0, resolved_misses=0,
              pytest_batches=0, sealed_jobs=0, stdin_bytes=0)
files = {area: {} for area in ('project', 'cache', 'pytest_cache')}
git_commands = {}
WRITING = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT
DATABASES = {'map.sqlite': 'sql_map', 'task.sqlite': 'sql_task'}
PYTEST_PROGRAMS = ('pytest', 'pytest.exe', 'py.test', 'py.test.exe')
# Cache names that hold a process id, a clock or random characters, and what `files` keeps of them.
RANDOM_NAMES = ((re.compile(r'obs-[0-9]+-[0-9]+'), 'obs-*'),
                (re.compile(r'obs-[0-9]+-[0-9]+-[0-9]{20}-[0-9a-f-]{36}[.]jsonl'), 'obs-*.jsonl'),
                (re.compile(r'tmp[a-z0-9_]{8}'), 'tmp*'))


def inside(path):
    path = os.path.abspath(path)
    for folder in roots:
        if path.startswith(folder + os.sep):
            return path[len(folder) + 1:].replace(os.sep, '/')
    return None


def steady(relative):
    """`relative` with each cache name that varies between runs kept as `*` (`RANDOM_NAMES`)."""
    parts = relative.split('/')
    for index, part in enumerate(parts):
        for pattern, kept in RANDOM_NAMES:
            if pattern.fullmatch(part):
                parts[index] = kept
    return '/'.join(parts)


def tracer(key):
    def statement(text):
        counts['sql_statements'] += 1
        counts[key] += 1
    return statement


def runs_pytest(argv):
    """Whether a started process runs pytest: its program or an argument is a pytest program, or its arguments hold
    `-m pytest` (or `-mpytest`) wherever the interpreter's own options (`-I`, `-X utf8`, ...) put it."""
    return (os.path.basename(argv[0]).lower().startswith(('pytest', 'py.test'))
            or any(os.path.basename(part).lower() in PYTEST_PROGRAMS for part in argv[1:])
            or '-mpytest' in argv
            or any(part == '-m' and following == 'pytest' for part, following in zip(argv, argv[1:])))


def audit(event, args):
    if event == 'open':
        path, mode, flags = args
        if path is None or isinstance(path, int):
            return
        relative = inside(os.fsdecode(path))
        if relative is None or relative.endswith('.pyc') or '__pycache__' in relative.split('/'):
            return
        top, _, rest = relative.partition('/')
        if top.startswith('pytest-cache-files-'):
            relative = 'pytest-cache-files-*/' + rest
        area = ('cache' if relative.startswith('.flowguard/cache/') else
                'pytest_cache' if top == '.pytest_cache' or top.startswith('pytest-cache-files-') else 'project')
        if area == 'cache':
            relative = steady(relative)
        writes = any(letter in mode for letter in 'wax+') if isinstance(mode, str) else bool(flags & WRITING)
        counts[f'{area}_{"writes" if writes else "reads"}'] += 1
        files[area][relative] = files[area].get(relative, 0) + 1
    elif event == 'subprocess.Popen':
        argv = args[1]
        argv = [os.fsdecode(part) for part in argv] if isinstance(argv, (list, tuple)) else os.fsdecode(argv).split()
        counts['processes'] += 1
        if argv and os.path.basename(argv[0]) in ('git', 'git.exe'):
            counts['git_processes'] += 1
            index, command = 1, ''
            while index < len(argv) and not command:
                if argv[index] in ('-C', '-c'):
                    index += 2
                elif argv[index].startswith('-'):
                    index += 1
                else:
                    command = argv[index]
            git_commands[command] = git_commands.get(command, 0) + 1
        elif argv and runs_pytest(argv):
            counts['pytest_processes'] += 1
    elif event == 'os.fork':
        counts['forks'] += 1
    elif event == 'sqlite3.connect':
        name = os.fsdecode(args[0]).split('?', 1)[0].replace('\\', '/').rsplit('/', 1)[-1]
        if name == 'map.sqlite':
            counts['map_loads'] += 1
        elif name == 'task.sqlite':
            counts['task_db_opens'] += 1


def finish():
    flow = sys.modules.get('flowguard.intent.flow')
    if flow is not None:
        looked_up = flow._resolved.cache_info()
        counts['resolved_calls'] = looked_up.hits + looked_up.misses
        counts['resolved_misses'] = looked_up.misses
    with open(out, 'w', encoding='utf-8') as stream:
        json.dump(dict(counts, files=files, git_commands=git_commands), stream, sort_keys=True)


atexit.register(finish)
sys.addaudithook(audit)
import sqlite3
import subprocess
connect_database = sqlite3.connect


def connect(database, *args, **kwargs):
    connection = connect_database(database, *args, **kwargs)
    name = os.fsdecode(database).split('?', 1)[0].replace('\\', '/').rsplit('/', 1)[-1]
    connection.set_trace_callback(tracer(DATABASES.get(name, 'sql_other')))
    return connection


sqlite3.connect = connect
communicate_process = subprocess.Popen.communicate


def communicate(process, input=None, timeout=None):
    program = process.args[-1] if isinstance(process.args, (list, tuple)) else process.args
    if input is not None and os.path.basename(os.fsdecode(program)) == 'sealed.mjs':
        counts['sealed_jobs'] += len(json.loads(input))
    return communicate_process(process, input, timeout)


subprocess.Popen.communicate = communicate
import pytest
import flowguard.structure.store as store
import flowguard.intent.owners as owners
run_pytest, build_map = pytest.main, store.build
loaded_stage, saved_stage = owners._loaded_map_stage, owners._saved_map_stage


def batch(*args, **kwargs):
    counts['pytest_batches'] += 1
    return run_pytest(*args, **kwargs)


def build(*args, **kwargs):
    stats = build_map(*args, **kwargs)
    counts['map_builds'] += 1
    counts['map_files_parsed'] += stats['parsed']
    counts['map_files_linked'] += stats['linked']
    return stats


def loaded(*args, **kwargs):
    counts['map_stages_loaded'] += 1
    return loaded_stage(*args, **kwargs)


def saved(*args, **kwargs):
    counts['map_stages_saved'] += 1
    return saved_stage(*args, **kwargs)


store.build, owners._loaded_map_stage, owners._saved_map_stage = build, loaded, saved
'''

# The child of a `flowguard` or `pytest` step: `python -I -B -c CHILD root out tool *arguments`.
CHILD = 'import sys\nroot, out, tool, *arguments = sys.argv[1:]\n' + COUNTER + r'''
if tool == 'pytest':
    raise SystemExit(run_pytest(arguments))
pytest.main = batch
from flowguard.__main__ import main
raise SystemExit(main(arguments))
'''

# The `sitecustomize` of a `vitest` step: each Python process the run starts counts itself into its own file in
# COUNT_RUNS_OUT (`NAME.started` first, `NAME.json` at exit), reads its whole standard input once to count it and
# gives the same bytes to the program, then runs the `sitecustomize` this one hides (the interpreter's own).
SITE = r'''
import os, sys
root = os.environ['COUNT_RUNS_ROOT']
name = f'{os.getpid()}-{os.urandom(4).hex()}'
out = os.path.join(os.environ['COUNT_RUNS_OUT'], name + '.json')
open(os.path.join(os.environ['COUNT_RUNS_OUT'], name + '.started'), 'x').close()
''' + COUNTER + r'''
pytest.main = batch
if sys.stdin is not None:
    import io
    data = sys.stdin.buffer.read()
    counts['stdin_bytes'] += len(data)
    sys.stdin = io.TextIOWrapper(io.BytesIO(data), encoding=sys.stdin.encoding, errors=sys.stdin.errors,
                                 newline=None if os.name == 'nt' else '\n')
import importlib.machinery, importlib.util
here = os.path.dirname(os.path.abspath(__file__))
hidden = importlib.machinery.PathFinder.find_spec(
    'sitecustomize', [folder for folder in sys.path if os.path.abspath(folder or os.curdir) != here])
if hidden is not None:
    hidden.loader.exec_module(importlib.util.module_from_spec(hidden))
'''


def cache_sizes(root):
    """{path below `.flowguard/cache`: size in bytes} of the files there now."""
    cache = Path(root) / '.flowguard/cache'
    return {path.relative_to(cache).as_posix(): path.stat().st_size
            for path in sorted(cache.rglob('*')) if path.is_file()} if cache.is_dir() else {}


def receipt_sizes(root):
    """{key: bytes} of each run receipt `cache.save_last` keeps in `.flowguard/cache/task.sqlite` (`last_lines` for
    pytest and check, `last_lines:static` for check --static, ...), read without changing the file."""
    import sqlite3
    from contextlib import closing
    path = Path(root) / '.flowguard/cache/task.sqlite'
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        return {key: size for key, size in connection.execute(
            "SELECT k, length(CAST(v AS BLOB)) FROM meta WHERE k LIKE 'last_lines%' ORDER BY k")}


def child_environment():
    """The child's environment: this one without the variables that steer pytest or FlowGuard (`FG2_MAP_WORKERS`
    sets the map's parse workers), so that a count does not depend on the shell or on the test session that runs it."""
    return {key: value for key, value in os.environ.items()
            if not key.startswith(('PYTEST_', 'FLOWGUARD_', 'FG2_', 'COV_CORE_')) and key != 'PYTHONBREAKPOINT'}


def vitest_command(root):
    """[node, vitest.mjs] of the first `node_modules/vitest` at or above `root`, as Node resolves `vitest` there."""
    node = shutil.which('node')
    assert node, 'a Vitest step needs node on PATH'
    for folder in (Path(root), *Path(root).parents):
        script = folder / 'node_modules/vitest/vitest.mjs'
        if script.is_file():
            return [node, str(script)]
    raise AssertionError(f'no node_modules/vitest at or above {root}')


def _summed(records):
    """One step's counts from those of each process: whole numbers added, the opens of each file and the Git
    commands added by name."""
    total = {'files': {area: {} for area in ('project', 'cache', 'pytest_cache')}, 'git_commands': {}}
    for record in records:
        for key, value in record.items():
            if key == 'files':
                for area, opened in value.items():
                    for name, times in opened.items():
                        total['files'][area][name] = total['files'][area].get(name, 0) + times
            elif key == 'git_commands':
                for command, times in value.items():
                    total['git_commands'][command] = total['git_commands'].get(command, 0) + times
            else:
                total[key] = total.get(key, 0) + value
    return total


def _vitest(python, root, arguments, out):
    """The summed counts of a Vitest run in `root` (module docstring) and its run; `out` gets those counts, and the
    folders `out` + `.site` and `out` + `.processes`, which must not exist yet, the sitecustomize and each process's
    own counts."""
    site, processes = out.with_name(out.name + '.site'), out.with_name(out.name + '.processes')
    site.mkdir()
    processes.mkdir()
    (site / 'sitecustomize.py').write_text(SITE, encoding='utf-8')
    environment = dict(child_environment(), PYTHONPATH=str(site), PYTHONDONTWRITEBYTECODE='1',
                       FLOWGUARD_PYTHON=str(python), COUNT_RUNS_ROOT=str(root), COUNT_RUNS_OUT=str(processes))
    run = subprocess.run([*vitest_command(root), *arguments], cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, encoding='utf-8', errors='replace', env=environment)
    started = {path.name[:-len('.started')] for path in processes.glob('*.started')}
    finished = {path.stem: json.loads(path.read_text(encoding='utf-8')) for path in processes.glob('*.json')}
    assert started and started == set(finished), \
        f'vitest {arguments}: {len(started)} Python processes started, {len(finished)} wrote counts:\n{run.stdout}\n{run.stderr}'
    counted = dict(_summed(finished.values()), counted_processes=len(finished))
    out.write_text(json.dumps(counted, sort_keys=True), encoding='utf-8')
    return counted, run


def count(python, root, tool, *arguments, out):
    """The counts of one command (module docstring) and its run; `out` a path outside `root` for the counts."""
    root, out = Path(root), Path(out)
    before = cache_sizes(root)
    if tool == 'vitest':
        counted, run = _vitest(python, root, arguments, out)
    else:
        run = subprocess.run([str(python), '-I', '-B', '-c', CHILD, str(root), str(out), tool, *arguments], cwd=root,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8',
                             errors='replace', env=child_environment())
        assert out.is_file(), f'the counting child of {tool} {arguments} wrote no counts:\n{run.stdout}\n{run.stderr}'
        counted = dict(json.loads(out.read_text(encoding='utf-8')), counted_processes=1)
    after = cache_sizes(root)
    return dict(counted, exit=run.returncode, cache_before=before, cache_after=after,
                cache_bytes_before=sum(before.values()), cache_bytes_after=sum(after.values()),
                receipts=receipt_sizes(root)), run


STEPS = (
    # (step, tool, arguments, empty the cache first, write the project's added files first)
    ('check cold', 'flowguard', ('check',), True, False),
    ('check warm', 'flowguard', ('check',), False, False),
    ('check --static', 'flowguard', ('check', '--static'), False, False),
    ('new-task', 'flowguard', ('new-task',), False, False),
    ('pytest warm', 'pytest', ('-q',), False, False),
    ('pytest cold', 'pytest', ('-q',), True, False),
    ('check --static after add', 'flowguard', ('check', '--static'), False, True),
)
# The steps of a project with a Vitest package (`reference_projects.PROJECTS[name]['vitest']`) after STEPS: a Vitest
# run, then the same run again on the unchanged tree (U19a: 0 sealed jobs for such a run).
VITEST_STEPS = (
    ('vitest', 'vitest', ('run',), False, False),
    ('vitest again', 'vitest', ('run',), False, False),
)


def steps(vitest):
    """The steps of a project, with or without its Vitest steps."""
    return STEPS + VITEST_STEPS if vitest else STEPS


# FlowGuard reads a source file again while its mtime or ctime is less than 3 s old (7.0: `structure/store.py:927`,
# `intent/imports.py:23`), as Git does for racily clean files; a count taken then depends on how fast the machine is.
SETTLE_SECONDS = 4


def settle():
    """Wait SETTLE_SECONDS after writing files, so that no step finds a source file young enough to be read again (a
    wait, never a measurement: no clock is read)."""
    import time
    time.sleep(SETTLE_SECONDS)


def sequence(python, root, out, *, add, vitest=False):
    """{step: counts} of `steps(vitest)`, in that order, on the reference project at `root` (built by
    `reference_projects.build`, its change in the working tree); `out` a folder outside `root` for the counts;
    `add()` writes the project's added files (`reference_projects.add`) before the step that asks for them. It waits
    twice: before the first step and right after `add`. `check cold` and `pytest cold` start without
    `.flowguard/cache` (the task start then reads as HEAD, the commit the change is made on); the other steps find
    what the steps before them left."""
    settle()
    found = {}
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for index, (step, tool, arguments, cold, added) in enumerate(steps(vitest)):
        if cold and (Path(root) / '.flowguard/cache').exists():
            shutil.rmtree(Path(root) / '.flowguard/cache')
        if added:
            add()
            settle()
        found[step], _ = count(python, root, tool, *arguments, out=out / f'{index}.json')
    return found
