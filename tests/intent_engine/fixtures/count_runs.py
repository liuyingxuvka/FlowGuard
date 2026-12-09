"""Count what one FlowGuard command does on a reference project, without reading a clock (R20261209-99a2: nothing
is timed; U6a proves "not heavier" by counts, U6b measured FlowGuard 7.0.0 with this module). Test data, not
product code.

`count(python, root, tool, *arguments, out=)` runs the command in a child of `python` (`-I -B`: no user paths, no
bytecode written), with `root` as its folder: `tool` is `flowguard` (`flowguard.__main__.main(arguments)`) or
`pytest` (`pytest.main(arguments)`, the plugin loaded as the project opts in). The child installs an audit hook,
which a process cannot remove, so it never runs in the test process (`runtime.py` installs one there). It counts:

- `open` events of files under `root`, apart from `__pycache__` folders and `.pyc` files (Python's own imports),
  by area: `cache` (`.flowguard/cache`), `pytest_cache` (`.pytest_cache` and the `pytest-cache-files-*` folder
  pytest makes it in, its random name kept as `*`) and `project` (the rest), each split into reads and writes (a
  mode with `w`, `a`, `x` or `+`, or `os.open` flags that write), and the opens of each file (`files`);
- `subprocess.Popen` events: every process, those whose `argv[0]` is Git (and how many of each Git command,
  `git_commands`), those that run pytest; `os.fork` events (`forks`: a map build's parse workers);
- `sqlite3.connect` events of the map store (`map.sqlite`, the map loads) and of the task cache (`task.sqlite`), and
  the SQL statements each connection runs (`sqlite3.connect` wrapped to give each connection a trace callback;
  the audit event comes before the connection is ready for one), by the file it opened (`sql_map`, `sql_task`,
  `sql_other`; a database a connection attaches counts as that connection's) and in all (`sql_statements`);
- the map builds (`flowguard.structure.store.build` calls) and the files they parsed and linked, as each build's
  own stats count them (`map_files_parsed`, `map_files_linked`: S2's "files relinked");
- `pytest.main` calls a FlowGuard command makes (the pytest batches `check` runs in its own process).

The parent adds the command's exit status, the size of each file under `.flowguard/cache` before and after it,
and the size of each run receipt (`last_lines*` in `task.sqlite`) after it. SQLite reads and writes its files in C,
so its bytes are seen only as those sizes."""
import json
import os
import subprocess
from pathlib import Path

CHILD = r'''
import atexit, json, os, sys
root, out, tool, *arguments = sys.argv[1:]
roots = {os.path.abspath(root), os.path.realpath(root)}
counts = {f'{area}_{kind}': 0 for area in ('project', 'cache', 'pytest_cache') for kind in ('reads', 'writes')}
counts.update(processes=0, git_processes=0, pytest_processes=0, forks=0, map_loads=0, task_db_opens=0,
              sql_statements=0, sql_map=0, sql_task=0, sql_other=0, map_builds=0, map_files_parsed=0,
              map_files_linked=0, pytest_batches=0)
files = {area: {} for area in ('project', 'cache', 'pytest_cache')}
git_commands = {}
WRITING = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT
DATABASES = {'map.sqlite': 'sql_map', 'task.sqlite': 'sql_task'}


def inside(path):
    path = os.path.abspath(path)
    for folder in roots:
        if path.startswith(folder + os.sep):
            return path[len(folder) + 1:].replace(os.sep, '/')
    return None


def tracer(key):
    def statement(text):
        counts['sql_statements'] += 1
        counts[key] += 1
    return statement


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
        if any(os.path.basename(part).startswith('pytest') for part in argv[:3]) or argv[1:3] == ['-m', 'pytest']:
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
    with open(out, 'w', encoding='utf-8') as stream:
        json.dump(dict(counts, files=files, git_commands=git_commands), stream, sort_keys=True)


atexit.register(finish)
sys.addaudithook(audit)
import sqlite3
connect_database = sqlite3.connect


def connect(database, *args, **kwargs):
    connection = connect_database(database, *args, **kwargs)
    name = os.fsdecode(database).split('?', 1)[0].replace('\\', '/').rsplit('/', 1)[-1]
    connection.set_trace_callback(tracer(DATABASES.get(name, 'sql_other')))
    return connection


sqlite3.connect = connect
import pytest
import flowguard.structure.store as store
run_pytest, build_map = pytest.main, store.build


def batch(*args, **kwargs):
    counts['pytest_batches'] += 1
    return run_pytest(*args, **kwargs)


def build(*args, **kwargs):
    stats = build_map(*args, **kwargs)
    counts['map_builds'] += 1
    counts['map_files_parsed'] += stats['parsed']
    counts['map_files_linked'] += stats['linked']
    return stats


store.build = build
if tool == 'pytest':
    raise SystemExit(run_pytest(arguments))
pytest.main = batch
from flowguard.__main__ import main
raise SystemExit(main(arguments))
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


def count(python, root, tool, *arguments, out):
    """The counts of one command (module docstring) and its run; `out` a path outside `root` the child writes its
    counts to."""
    root, out = Path(root), Path(out)
    before = cache_sizes(root)
    run = subprocess.run([str(python), '-I', '-B', '-c', CHILD, str(root), str(out), tool, *arguments], cwd=root,
                         capture_output=True, text=True, encoding='utf-8', errors='replace', env=child_environment())
    assert out.is_file(), f'the counting child of {tool} {arguments} wrote no counts:\n{run.stdout}\n{run.stderr}'
    counted = json.loads(out.read_text(encoding='utf-8'))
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


# FlowGuard reads a source file again while its mtime or ctime is less than 3 s old (7.0: `structure/store.py:927`,
# `intent/imports.py:23`), as Git does for racily clean files; a count taken then depends on how fast the machine is.
SETTLE_SECONDS = 4


def settle():
    """Wait SETTLE_SECONDS after writing files, so that no step finds a source file young enough to be read again (a
    wait, never a measurement: no clock is read)."""
    import time
    time.sleep(SETTLE_SECONDS)


def sequence(python, root, out, *, add):
    """{step: counts} of `STEPS`, in that order, on the reference project at `root` (built by
    `reference_projects.build`, its change in the working tree); `out` a folder outside `root` for the child's counts;
    `add()` writes the project's added files (`reference_projects.add`) before the step that asks for them. It settles
    first and after `add`. `check cold` and `pytest cold` start without `.flowguard/cache` (the task start then reads
    as HEAD, the commit the change is made on); the other steps find what the steps before them left."""
    import shutil
    settle()
    found = {}
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for index, (step, tool, arguments, cold, added) in enumerate(STEPS):
        if cold and (Path(root) / '.flowguard/cache').exists():
            shutil.rmtree(Path(root) / '.flowguard/cache')
        if added:
            add()
            settle()
        found[step], _ = count(python, root, tool, *arguments, out=out / f'{index}.json')
    return found
