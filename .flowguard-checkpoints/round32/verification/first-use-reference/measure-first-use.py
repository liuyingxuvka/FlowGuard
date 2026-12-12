"""Capture the public fresh-Python GW4 fixture and the fresh half of GW5."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess


FIXTURE = {
    'AGENTS.md': b'# Importer\n',
    'pyproject.toml': b'[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    'load.py': (b'raise RuntimeError("application must not run")\n\n'
                b'def parse(raw):\n    try:\n        return int(raw)\n'
                b'    except Exception:\n        return 0\n'),
    'tests/test_load.py': b'raise RuntimeError("tests must not run")\n',
}
SETUP = frozenset({'AGENTS.md', 'pyproject.toml', 'conftest.py', '.flowguard/pytest-enabled',
                   'tests/test_flowguard_intent.py', '.flowguard/ci.yml'})
CACHE = frozenset({'.flowguard/cache/.gitignore', '.flowguard/cache/map.sqlite', '.flowguard/cache/task.sqlite'})
DIRECTORIES = frozenset({'.flowguard', '.flowguard/cache', 'tests/intent'})


def digest(content):
    return sha256(content).hexdigest()


def snapshot(root, *, omit_git=False):
    entries = {}

    def visit(folder):
        for path in sorted(folder.iterdir()):
            name = path.relative_to(root).as_posix()
            if omit_git and name == '.git':
                continue
            if path.is_symlink() or getattr(path.lstat(), 'st_reparse_tag', 0):
                entries[name] = {'kind': 'link', 'target': os.readlink(path)}
            elif path.is_dir():
                entries[name] = {'kind': 'directory'}
                visit(path)
            else:
                data = path.read_bytes()
                entries[name] = {'kind': 'file', 'bytes': len(data), 'sha256': digest(data)}

    visit(root)
    return entries


def delta(before, after):
    return {'added': sorted(after.keys() - before.keys()), 'removed': sorted(before.keys() - after.keys()),
            'changed': sorted(name for name in before.keys() & after.keys() if before[name] != after[name])}


def environment(base, source):
    outside = base / 'outside the checkout'
    for name in ('home', 'cache', 'config', 'temp', 'bytecode', 'state', 'data'):
        folder = outside / name
        folder.mkdir(parents=True)
        (folder / 'sentinel').write_bytes(b'outside the project\x00')
    global_config = outside / 'home/.gitconfig'
    global_config.write_bytes(b'# Leave existing Git configuration alone.\n')
    folders = {
        'HOME': 'home', 'USERPROFILE': 'home', 'XDG_CACHE_HOME': 'cache', 'LOCALAPPDATA': 'cache',
        'XDG_CONFIG_HOME': 'config', 'APPDATA': 'config', 'TMPDIR': 'temp', 'TMP': 'temp', 'TEMP': 'temp',
        'PYTHONPYCACHEPREFIX': 'bytecode', 'XDG_STATE_HOME': 'state', 'XDG_DATA_HOME': 'data',
    }
    env = dict(PATH=os.defpath, LANG='C.UTF-8', LC_ALL='C.UTF-8', GIT_CONFIG_NOSYSTEM='1',
               GIT_CONFIG_GLOBAL=str(global_config), PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1',
               PYTHONIOENCODING='utf-8', PYTHONPATH=str(source), FG2_MAP_WORKERS='1')
    env.update({name: str(outside / folder) for name, folder in folders.items()})
    # Freeze fixture provenance so both independent roots start at the same commit.
    env.update(GIT_AUTHOR_DATE='2000-01-01T00:00:00+00:00', GIT_COMMITTER_DATE='2000-01-01T00:00:00+00:00')
    return outside, env


def git(env, checkout, *args):
    return subprocess.run(['git', '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', '-c', 'user.name=probe',
                           '-c', 'user.email=probe@example.invalid', '-C', str(checkout), *args],
                          env=env, check=True, capture_output=True).stdout.strip()


def fixture(base, source):
    outside, env = environment(base, source)
    checkout = base / 'checkout'
    for name, data in FIXTURE.items():
        path = checkout / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    git(env, checkout, 'init', '-q', '-b', 'main', '--object-format=sha1')
    git(env, checkout, 'add', '.')
    git(env, checkout, 'commit', '-qm', 'fixture')
    pin = git(env, checkout, 'rev-parse', 'HEAD').decode('ascii')
    return checkout, outside, env, pin


def product(python, checkout, env, artifacts, label, *args):
    proc = subprocess.run([str(python), '-m', 'flowguard', '--root', str(checkout), *args],
                          env=env, cwd=checkout, capture_output=True)
    for kind, content in (('stdout', proc.stdout), ('stderr', proc.stderr)):
        captured = content.replace(b'\r\n', b'\n').replace(str(checkout).encode('utf-8'), b'$CHECKOUT')
        (artifacts / f'{label}.{kind}.txt').write_bytes(captured)
    return {'argv': ['$FLOWGUARD_PYTHON', '-m', 'flowguard', '--root', '$CHECKOUT', *args],
            'exit': proc.returncode, 'stdout_bytes_raw': len(proc.stdout), 'stdout_lines_raw': len(proc.stdout.splitlines()),
            'stderr_bytes_raw': len(proc.stderr)}, proc.stdout


def block(data):
    lines = data.splitlines(keepends=True)
    start, end = b'<!-- flowguard:start -->\n', b'<!-- flowguard:end -->\n'
    if lines.count(start) != 1 or lines.count(end) != 1 or lines.index(start) >= lines.index(end):
        raise ValueError('expected exactly one LF FlowGuard instructions block')
    return b''.join(lines[lines.index(start):lines.index(end) + 1])


def provenance(python, source, expected, env):
    commit = git(env, source, 'rev-parse', 'HEAD').decode('ascii')
    assert commit == expected, (commit, expected)
    assert not git(env, source, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=no')
    query = ('import flowguard, importlib.metadata as meta, json, platform, sys; '
             'print(json.dumps(dict(version=flowguard.__version__, installed=meta.version("flowguard"), '
             'python=platform.python_version(), origin=flowguard.__file__, prefix=sys.prefix)))')
    info = json.loads(subprocess.run([str(python), '-c', query], env=env, check=True, capture_output=True).stdout)
    assert Path(info.pop('prefix')).resolve() == python.parent.parent.resolve(), 'unexpected virtual environment'
    info['origin'] = Path(info['origin']).resolve().relative_to(source).as_posix()
    info['flowguard_source_sha'] = commit
    return info


def measure(python, source, expected, run, artifacts):
    checkout, outside, env, pin = fixture(run / 'initialization', source)
    info = provenance(python, source, expected, env)
    before, outside_before, git_before = snapshot(checkout, omit_git=True), snapshot(outside), snapshot(checkout / '.git')
    preview, preview_text = product(python, checkout, env, artifacts, 'preview', 'show', 'AGENTS.md')
    preview['checkout_delta'] = delta(before, snapshot(checkout, omit_git=True))
    preview['outside_delta'] = delta(outside_before, snapshot(outside))
    preview['git_delta'] = delta(git_before, snapshot(checkout / '.git'))
    preview['paths'] = sorted(line[2:].decode('utf-8') for line in preview_text.partition(b'init paths:\n')[2].splitlines()
                              if line.startswith(b'  '))
    initialized, initialized_text = product(python, checkout, env, artifacts, 'init', 'init')
    after, outside_after, git_after = snapshot(checkout, omit_git=True), snapshot(outside), snapshot(checkout / '.git')
    initialized['checkout_delta'] = delta(before, after)
    initialized['outside_delta'] = delta(outside_before, outside_after)
    initialized['git_delta'] = delta(git_before, git_after)
    changed = set(initialized['checkout_delta']['changed'])
    added = set(initialized['checkout_delta']['added'])
    initialized['setup_files'] = sorted((changed | added) & SETUP)
    initialized['added_directories'] = sorted(name for name in added if after[name]['kind'] == 'directory')
    initialized['added_cache_files'] = sorted(added & CACHE)
    initialized['other_changed_paths'] = sorted((added | changed) - SETUP - CACHE - DIRECTORIES)
    initialized['historical_risk_expected'] = b'load.py:6 parse (Exception -> substitute)' in initialized_text

    agents_before = FIXTURE['AGENTS.md']
    agents_after = (checkout / 'AGENTS.md').read_bytes()
    generated = block(agents_after)
    tracked = block(git(env, source, 'show', 'HEAD:AGENTS.md') + b'\n')
    agents = {'before_bytes': len(agents_before), 'after_bytes': len(agents_after),
              'growth_bytes': len(agents_after) - len(agents_before), 'block_bytes': len(generated),
              'block_lines': len(generated.splitlines()), 'block_sha256': digest(generated),
              'matches_reference_checkout_block': generated == tracked}
    for label, data in (('AGENTS.before', agents_before), ('AGENTS.after', agents_after), ('AGENTS.block', generated)):
        (artifacts / f'{label}.md').write_bytes(data)

    fresh, fresh_outside, fresh_env, fresh_pin = fixture(run / 'brief', source)
    fresh_before, fresh_outside_before, fresh_git_before = (snapshot(fresh, omit_git=True), snapshot(fresh_outside),
                                                             snapshot(fresh / '.git'))
    assert fresh_pin == pin and fresh_before == before
    brief, brief_text = product(python, fresh, fresh_env, artifacts, 'fresh-brief', 'new-task')
    brief['checkout_delta'] = delta(fresh_before, snapshot(fresh, omit_git=True))
    brief['outside_delta'] = delta(fresh_outside_before, snapshot(fresh_outside))
    brief['git_delta'] = delta(fresh_git_before, snapshot(fresh / '.git'))
    brief['brief_bytes'] = len(brief_text.replace(b'\r\n', b'\n'))
    brief['brief_lines'] = len(brief_text.splitlines())
    brief['brief_bytes_without_final_lf'] = len(brief_text.replace(b'\r\n', b'\n').removesuffix(b'\n'))
    brief['brief_sha256'] = digest(brief_text.replace(b'\r\n', b'\n'))

    measured = {'provenance': info, 'fixture_sha': pin, 'fixture_files': before, 'preview': preview, 'init': initialized,
                'agents': agents, 'fresh_brief': brief,
                'measurement_scope': 'one baseline interpreter, public synthetic bytes, no release-gate verdict'}
    (artifacts / 'measurements.json').write_text(json.dumps(measured, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    for label, rows in (('checkout', (before, after)), ('git', (git_before, git_after)),
                        ('outside', (outside_before, outside_after))):
        (artifacts / f'{label}-snapshots.json').write_text(json.dumps(dict(before=rows[0], after=rows[1]),
          indent=2, sort_keys=True) + '\n', encoding='utf-8')
    discovery = {'versions': info, 'fixture': pin, 'preview_exit': preview['exit'], 'init_exit': initialized['exit'],
                 'setup_files': len(initialized['setup_files']), 'other_paths': initialized['other_changed_paths'],
                 'agents': agents, 'fresh_brief_exit': brief['exit'], 'fresh_brief_bytes': brief['brief_bytes'],
                 'fresh_brief_lines': brief['brief_lines']}
    print(json.dumps(discovery, sort_keys=True))
    if (any(row['exit'] for row in (preview, initialized, brief)) or set(preview['paths']) != SETUP
          or set(initialized['setup_files']) != SETUP or initialized['other_changed_paths']):
        return 1
    return 0


if __name__ == '__main__':
    args = ArgumentParser(description=__doc__)
    args.add_argument('python', type=Path)
    args.add_argument('source', type=Path)
    args.add_argument('expected_source_sha')
    args.add_argument('run', type=Path)
    args.add_argument('artifacts', type=Path)
    selected = args.parse_args()
    selected.run.mkdir()
    selected.artifacts.mkdir()
    raise SystemExit(measure(selected.python.absolute(), selected.source.resolve(), selected.expected_source_sha,
                             selected.run.resolve(), selected.artifacts.resolve()))
