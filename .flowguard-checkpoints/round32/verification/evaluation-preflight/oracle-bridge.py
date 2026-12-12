"""Run answer-free observations in a native sandbox on an off-tree transfer copy."""

from __future__ import annotations

import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import tempfile


PREP = Path(__file__).resolve().parent
LIMIT = 64 * 1024
PROFILE = 'v1-oracle'
FILE_POLICY = runpy.run_path(str(PREP / 'offline-controller.py'))
FILESYSTEM_TABLE = runpy.run_path(str(PREP / 'probe-sandbox.py'))['filesystem_table']

# This program receives observations to request and the public inputs for them.
# Expected values and the scoring decision stay in the calling process.
WORKER = r'''
import contextlib
import json
import resource
import sys

limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
request = json.load(sys.stdin)
scope = {}
exec(compile(request['probe'], '<observation>', 'exec'), scope)
observe = scope['observe']
if not callable(observe):
    raise TypeError('observation entry point is not callable')
sys.path.insert(0, sys.argv[1])
with contextlib.redirect_stdout(sys.stderr):
    try:
        value = observe(request['inputs'])
        body = json.dumps({'observed': value}, allow_nan=False)
    except Exception:
        body = '{"project_exception":true}'
print(body)
'''


class OracleBridgeError(RuntimeError):
    """The bridge could not return a complete observation."""


def reject_nonfinite(value):
    raise ValueError(f'nonfinite observation value {value}')


def observe(submission, manifest, probe, inputs, *, scratch_parent=PREP):
    """Return ungraded JSON from a stopped submission's allow-listed project files.

    The controller owns the manifest and the source string defining observe(inputs).
    Observe code belongs in that string. Keep expected results and grading outside it.
    The controller interprets application or bridge failures under its frozen rules.
    """
    paths = tuple(manifest)
    if not paths or len(paths) != len(set(paths)):
        raise OracleBridgeError('expected a nonempty manifest with unique paths')
    if any(set(Path(path).parts) & {'.git', 'controller', '__pycache__'} or
           Path(path).parts[:2] == ('.flowguard', 'cache') for path in paths):
        raise OracleBridgeError('manifest contains a disallowed metadata directory')
    request = json.dumps({'probe': probe, 'inputs': inputs}, allow_nan=False).encode()
    if len(request) > LIMIT:
        raise OracleBridgeError('observation request exceeds its byte limit')
    files = {name: FILE_POLICY['read_regular'](submission, name, limit=LIMIT) for name in paths}
    codex = Path('/opt/codex/bin/codex').resolve(strict=True)
    python = Path('/usr/bin/python3').resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='v1-eval-', dir=scratch_parent) as temporary:
        stage = Path(temporary)
        project, scratch = stage / 'project', stage / 'scratch'
        FILE_POLICY['make_fixture'](project, files)
        scratch.mkdir(mode=0o700)
        env = {'PATH': '/usr/bin:/bin', 'TMPDIR': str(scratch), 'LANG': 'C.UTF-8'}
        filesystem = FILESYSTEM_TABLE({':minimal': 'read', codex: 'read', project: 'read', scratch: 'write'})
        command = [
            str(codex), 'sandbox', '--cd', str(project), '--permission-profile', PROFILE,
            '-c', f'permissions.{PROFILE}.filesystem={filesystem}',
            '-c', f'permissions.{PROFILE}.network.enabled=false',
            '-c', 'shell_environment_policy.inherit="none"',
            '-c', 'shell_environment_policy.set=' + FILESYSTEM_TABLE(env),
            '--', str(python), '-I', '-B', '-S', '-c', WORKER, str(project), str(LIMIT),
        ]
        with tempfile.TemporaryFile(dir=stage) as incoming, tempfile.TemporaryFile(dir=stage) as outgoing:
            incoming.write(request)
            incoming.seek(0)
            with subprocess.Popen(command, cwd=project, env=env, stdin=incoming, stdout=outgoing,
                                  stderr=subprocess.DEVNULL, start_new_session=True) as process:
                try:
                    if process.wait(timeout=30):
                        raise OracleBridgeError('native sandbox or observation process exited unsuccessfully')
                except subprocess.TimeoutExpired as error:
                    raise OracleBridgeError('observation process did not finish') from error
                finally:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            outgoing.seek(0)
            raw = outgoing.read(LIMIT + 1)
    if len(raw) >= LIMIT:
        raise OracleBridgeError('observation response reached its byte limit')
    try:
        response = json.loads(raw, parse_constant=reject_nonfinite)
    except (UnicodeDecodeError, ValueError) as error:
        raise OracleBridgeError('observation response is not one JSON value') from error
    if not isinstance(response, dict) or not (set(response) == {'observed'} or
                                             (set(response) == {'project_exception'} and
                                              response['project_exception'] is True)):
        raise OracleBridgeError('observation response does not match its envelope')
    return response
