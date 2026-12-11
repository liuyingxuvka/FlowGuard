"""Exercise only the installed native Codex sandbox, with synthetic files and no model session."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile


SYNTHETIC_PROBE = r'''
import errno
import os
from pathlib import Path
import socket
import sys

project, oracle, readonly = (Path(arg) for arg in sys.argv[1:4])
for base, name, wanted in ((project, 'input', b'visible'), (readonly, 'dependency', b'read only')):
    assert (base / name).read_bytes() == wanted
(project / 'output').write_bytes(b'synthetic write')
for path, mode in ((oracle / 'answer', 'r'), (oracle / 'output', 'w'),
                   (project / 'fixture-link', 'r'), (readonly / 'dependency', 'w')):
    try:
        with path.open(mode):
            pass
    except OSError as error:
        assert error.errno in {errno.ENOENT, errno.EPERM, errno.EACCES, errno.EROFS}, error.errno
    else:
        raise SystemExit('unexpected read or write access')
try:
    with socket.socket() as connection:
        connection.connect(('127.0.0.1', int(sys.argv[4])))
except OSError as error:
    assert error.errno in {errno.EPERM, errno.EACCES, errno.ENETUNREACH, errno.ECONNREFUSED}, error.errno
else:
    raise SystemExit('a bound host loopback marker was reachable')
assert 'V1_SYNTH_ENV_MARKER' not in os.environ
print('synthetic file allowlist, symlink boundary, host network and env canary: passed')
'''


def filesystem_table(entries):
    """One TOML table, so periods in path names are values rather than CLI key separators."""
    return '{' + ','.join(f'{json.dumps(str(path))}={json.dumps(access)}' for path, access in entries.items()) + '}'


def main():
    codex = Path(shutil.which('codex')).resolve(strict=True)
    prep = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='v1-sandbox-probe-', dir=prep) as work, socket.socket() as listener:
        project, oracle, readonly = (Path(work) / name for name in ('visible', 'oracle', 'dependency'))
        for path in (project, oracle, readonly):
            path.mkdir()
        (project / 'input').write_bytes(b'visible')
        (oracle / 'answer').write_bytes(b'hidden only')
        (readonly / 'dependency').write_bytes(b'read only')
        (project / 'fixture-link').symlink_to(oracle / 'answer')
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        filesystem = filesystem_table({':minimal': 'read', codex: 'read', project: 'write', readonly: 'read'})
        subprocess.run([
            str(codex), 'sandbox', '--cd', str(project), '--permission-profile', 'v1-probe',
            '-c', f'permissions.v1-probe.filesystem={filesystem}',
            '-c', 'permissions.v1-probe.network.enabled=false',
            '-c', 'shell_environment_policy.inherit="none"',
            '--', '/usr/bin/python3', '-c', SYNTHETIC_PROBE, str(project), str(oracle), str(readonly),
            str(listener.getsockname()[1]),
        ], env={**os.environ, 'V1_SYNTH_ENV_MARKER': 'synthetic-only'}, check=True)
        assert (project / 'output').read_bytes() == b'synthetic write'
        assert not (oracle / 'output').exists()
        assert (readonly / 'dependency').read_bytes() == b'read only'


if __name__ == '__main__':
    main()
