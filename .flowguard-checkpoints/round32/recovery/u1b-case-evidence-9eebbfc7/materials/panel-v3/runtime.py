"""Native sandbox for the synthetic panel. It contains no model client."""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import tomllib
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1]
EXERCISES = HERE.parent / 'prep' / 'exercises'
DEPENDENCIES = ('_pytest', 'pytest', 'py.py', 'pluggy', 'packaging', 'iniconfig', 'pygments')
BINARY = Path('/opt/codex/bin/codex')
GIT_ENV = {
    'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'GIT_CONFIG_GLOBAL': '/dev/null',
    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_OPTIONAL_LOCKS': '0',
    'GIT_AUTHOR_NAME': 'Fixture', 'GIT_AUTHOR_EMAIL': 'fixture@localhost',
    'GIT_COMMITTER_NAME': 'Fixture', 'GIT_COMMITTER_EMAIL': 'fixture@localhost',
    'GIT_AUTHOR_DATE': '2000-01-01T00:00:00Z', 'GIT_COMMITTER_DATE': '2000-01-01T00:00:00Z',
}
CAP = 128 * 1024
REAPER = WORK / 'tools' / 'reap-processes.py'


def work_path(value):
    value = str(value)
    path = WORK / value[6:] if value.startswith('$WORK/') else Path(value)
    resolved = path.resolve()
    if value.startswith('$WORK/') and not resolved.is_relative_to(WORK):
        raise ValueError('Escaping workspace reference')
    return resolved


def work_label(path):
    return '$WORK/' + path.relative_to(WORK).as_posix()


def isolated_home(directory):
    directory.mkdir(mode=0o700)
    return {key: str(directory) for key in ('HOME', 'TMPDIR', 'TEMP', 'TMP', 'XDG_CONFIG_HOME',
                                           'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME')}


def check_reaping(body, code):
    values = dict(line.split('=', 1) for line in body.splitlines())
    if (list(values) != ['child_exit', 'reaped_descendants', 'fully_drained'] or len(body.splitlines()) != 3
            or values.get('child_exit') != str(code) or values.get('fully_drained') != 'True'
            or not re.fullmatch('[0-9]+', values['reaped_descendants'])):
        raise RuntimeError('Missing or mismatched process collection receipt')
    return int(values['reaped_descendants'])


def stdin_payload(mode, values, seed, task):
    """Only the trusted fixture builder and the bound task prompt may supply stdin."""
    if mode == 'seed' and type(seed) is bytes and task is None:
        return seed
    if mode == 'guard' and values == ('new-task', '-'):
        if seed is not None or type(task) is not bytes or not task.strip():
            raise ValueError('new-task - requires the exact prepared prompt')
        return task
    if seed is not None or task is not None or (mode == 'guard' and values[:1] == ('new-task',)):
        raise ValueError('Unregistered stdin or task syntax')
    return b''


def git(root, *argv):
    return subprocess.check_output(
        ['/usr/bin/git', '-c', 'core.autocrlf=false', '-c', 'core.hooksPath=/dev/null', '-C', str(root), *argv],
        env=GIT_ENV, stdin=subprocess.DEVNULL,
    )


def committed(source, commit):
    assert re.fullmatch(r'[a-f0-9]{40}', commit), 'Supply a full commit SHA'
    assert Path(git(source, 'rev-parse', '--show-toplevel').decode().strip()) == source, source
    assert git(source, 'rev-parse', 'HEAD').decode().strip() == commit, 'Candidate HEAD differs from the supplied commit'
    assert not git(source, 'status', '--porcelain', '--untracked-files=all'), 'Candidate has tracked or untracked edits'
    return git(source, 'rev-parse', 'HEAD^{tree}').decode().strip()


def table(mapping):
    return '{' + ','.join(f'{json.dumps(str(key))}={json.dumps(str(value))}' for key, value in mapping.items()) + '}'


CHILD = r'''
import contextlib, io, json, os, re, resource, sys
from importlib.util import find_spec
from pathlib import Path

resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
packages, source, version, mode, *values = sys.argv[1:]
if source:
    # An editable path entry can require directory enumeration at the checkout root.
    # Locate the same package through a narrow read-only link under the launcher.
    sys.path.insert(0, str(Path(sys.prefix) / 'modules'))
    import flowguard
    from importlib.metadata import version as package_version
    assert Path(flowguard.__file__).resolve() == Path(source) / 'flowguard/__init__.py'
    assert package_version('flowguard') == version and flowguard.__version__ == version
else:
    sys.path.insert(0, packages)
    assert find_spec('flowguard') is None

if mode == 'seed':
    sys.argv = ['seed-stage2.py', values[0]]
    exec(compile(sys.stdin.read(), 'seed-stage2.py', 'exec'), {'__name__': '__main__'})
    print('{}')
else:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        if mode == 'guard':
            from flowguard.__main__ import main
            result = {'exit': main(values)}
        elif mode == 'version':
            result = {'version': flowguard.__version__, 'interpreter_prefix': sys.prefix}
        else:
            import pytest
            sys.path.insert(0, os.getcwd())
            reports = []
            def record(report):
                if report.failed or getattr(report, 'when', '') == 'call' or report.skipped:
                    reports.append([report.nodeid, report.outcome, str(report.longrepr)[:700] if report.failed else ''])
            class Events:
                def pytest_runtest_logreport(self, report):
                    record(report)
                def pytest_collectreport(self, report):
                    record(report)
            flags = ['-p', 'no:terminal', '-p', 'no:cacheprovider']
            if source:
                flags = ['-p', 'flowguard.intent.pytest_bootstrap', *flags]
            result = {'exit': int(pytest.main([*flags, 'tests'], plugins=[Events()])), 'reports': reports}
    raw = stdout.getvalue() + stderr.getvalue()
    without_run_clock = [line for line in raw.splitlines()
        if not line.startswith(('time:', 'task started at '))]
    title = re.compile(r'^(FlowGuard .*?); \d+(?:\.\d+)? s$')
    result['feedback'] = '\n'.join(title.sub(r'\1', line) for line in without_run_clock)
    print(json.dumps(result, ensure_ascii=False))
'''


class Runtime:
    """Accept only a task-local editable installation tied to one clean committed checkout."""

    def __init__(self, source, commit, venv, scratch):
        self.source, self.commit, self.venv = work_path(source), commit, work_path(venv)
        self.scratch = Path(scratch).resolve()
        self.tree = committed(self.source, commit)
        assert not self.venv.is_relative_to(self.source), 'Use a virtual environment outside the source checkout'
        assert self.scratch.is_relative_to(HERE) and self.scratch.is_dir(), self.scratch
        assert (self.venv / 'pyvenv.cfg').is_file(), self.venv
        config = dict(line.split(' = ', 1) for line in (self.venv / 'pyvenv.cfg').read_text().splitlines() if ' = ' in line)
        assert config.get('include-system-site-packages') == 'false', 'Use an isolated venv'
        self.python = self.venv / 'bin' / 'python'
        self.executable = self.python.resolve(strict=True)
        self.runtime = self.executable.parent.parent
        self.packages, = (self.venv / 'lib').glob('python*/site-packages')
        dist, = self.packages.glob('flowguard-*.dist-info')
        origin = json.loads((dist / 'direct_url.json').read_bytes())
        url = urlparse(origin['url'])
        assert url.scheme == 'file' and not url.netloc and Path(unquote(url.path)).resolve() == self.source, origin
        assert origin.get('dir_info', {}).get('editable') is True, 'Preinstall this checkout with pip -e in the venv'
        self.version = tomllib.loads((self.source / 'pyproject.toml').read_text())['project']['version']
        assert all((self.packages / name).exists() for name in DEPENDENCIES), self.packages

    @property
    def identity(self):
        return dict(source=work_label(self.source), commit=self.commit, tree=self.tree,
                    version=self.version, venv=work_label(self.venv))

    def check_identity(self):
        assert committed(self.source, self.commit) == self.tree, 'The checked-out tree changed'

    def sandbox_python(self):
        # Absolute interpreter aliases inside a mounted venv need not exist inside the sandbox.
        # Keep venv startup and the exact installed packages through a read-only local launcher.
        mirror = self.scratch / 'installed-runtime'
        linker = mirror / 'bin' / 'python'
        packages = mirror / self.packages.relative_to(self.venv)
        module = mirror / 'modules' / 'flowguard'
        package = self.source / 'flowguard'
        if package.resolve(strict=True) != package or not package.is_dir():
            raise ValueError('Product package must be a real directory under the checkout')
        if not mirror.exists():
            linker.parent.mkdir(parents=True, mode=0o700)
            linker.symlink_to(self.executable)
            packages.parent.mkdir(parents=True)
            packages.symlink_to(self.packages, target_is_directory=True)
            module.parent.mkdir(mode=0o700)
            module.symlink_to(package, target_is_directory=True)
            (mirror / 'pyvenv.cfg').write_text(f'home = {self.executable.parent}\ninclude-system-site-packages = false\n')
        assert linker.readlink() == self.executable and packages.readlink() == self.packages
        assert module.readlink() == package and module.resolve(strict=True) == package
        return mirror, linker

    def run(self, root, mode, *values, seed=None, task=None):
        root = root.resolve(strict=True)
        assert root.is_relative_to(HERE), root
        assert mode in ('version', 'guard', 'guarded', 'ordinary', 'seed'), mode
        payload_in = stdin_payload(mode, values, seed, task)
        engine = mode in ('version', 'guard', 'guarded')
        if mode == 'guard' and values != ('init',):
            (root / '.flowguard' / 'cache').mkdir(parents=True, exist_ok=True)
        if mode == 'guarded':
            (root / '.flowguard' / 'cache').mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='native-', dir=self.scratch) as temp:
            path = Path(temp)
            worker = path / 'worker'
            environment = dict(GIT_ENV, PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
                               PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', **isolated_home(worker))
            launcher = path / 'launcher'
            launcher_environment = dict(GIT_ENV, PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
                                        CODEX_HOME=str(launcher / 'cli'), **isolated_home(launcher))
            (launcher / 'cli').mkdir(mode=0o700)
            # The CLI does not allow its executable helpers under the system temporary directory.
            (launcher / 'tmp').mkdir(mode=0o700)
            for key in ('TMPDIR', 'TMP', 'TEMP'):
                launcher_environment[key] = str(launcher / 'tmp')
            allowed = {':minimal': 'read', BINARY: 'read', self.runtime: 'read',
                       root: 'write' if mode == 'seed' or values == ('init',) else 'read', worker: 'write'}
            executable = self.executable
            if engine:
                mirror, executable = self.sandbox_python()
                allowed[mirror] = 'read'
                allowed[self.packages] = 'read'
                allowed[self.source / 'flowguard'] = 'read'
                if mode != 'version' and values != ('init',):
                    allowed[root / '.flowguard' / 'cache'] = 'write'
            else:
                allowed.update((self.packages / name, 'read') for name in DEPENDENCIES)
            for location in allowed:
                if isinstance(location, Path) and self.source.is_relative_to(location.resolve()):
                    raise ValueError('A read root covers the product checkout')
                if isinstance(location, Path) and launcher.is_relative_to(location.resolve()):
                    raise ValueError('A read root covers private launcher files')
            reaper = REAPER
            proof = path / 'reaped.txt'
            cmd = [str(self.python), '-I', '-B', str(reaper), '--receipt', str(proof), '--',
                   str(BINARY), 'sandbox', '--cd', str(root), '--permission-profile', 'v1-rehearsal',
                   '-c', 'permissions.v1-rehearsal.filesystem=' + table(allowed),
                   '-c', 'permissions.v1-rehearsal.network.enabled=false',
                   '-c', 'shell_environment_policy.inherit="none"',
                   '-c', 'shell_environment_policy.set=' + table(environment), '--', str(executable), '-I', '-B']
            if not engine:
                cmd.append('-S')
            cmd += ['-c', CHILD, str(self.packages), str(self.source) if engine else '', self.version, mode, *values]
            with (path / 'stdout').open('w+b') as out, (path / 'stderr').open('w+b') as err:
                completed = subprocess.run(cmd, input=payload_in, stdout=out, stderr=err,
                                           cwd=root, env=launcher_environment)
                out.seek(0)
                err.seek(0)
                payload, diagnostics = out.read(CAP + 1), err.read(CAP + 1)
            check_reaping(proof.read_text(), completed.returncode)
            if completed.returncode or diagnostics or len(payload) > CAP:
                raise RuntimeError(f'Native sandbox failed in {mode} ({completed.returncode}): {diagnostics[-2000:].decode(errors="replace")}')
            result = json.loads(payload)
            result['fully_drained'] = True
            return result
