"""Transfer only object IDs that the earlier safe path pass authorized."""
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import metadata as meta

export, work = map(Path, sys.argv[1:3])
allowed_file = work / 'historical-offline' / 'approved-requirements.json'
target = work / 'new-metadata.git'
classes = sys.argv[3:]
approved_roles = {'catalog', 'python-config', 'python-source', 'sdk', 'calibrated-test', 'cited-document'}
env = {**meta.env, 'GH_PROMPT_DISABLED': '1'}
notice = dict(phase=classes, requested=0, batches=0, verified_received=0, complete=False)


def quiet(cmd, *, data=None, timeout=45):
    return subprocess.run(cmd, input=data, env=env, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False, timeout=timeout).returncode


def local_blobs(directory):
    result = subprocess.check_output(['git', '--git-dir', str(directory), 'cat-file', '--batch-all-objects',
                                      '--batch-check=%(objecttype) %(objectname)'],
                                     stderr=subprocess.DEVNULL, env=env)
    return {part.split()[1].decode() for part in result.splitlines() if part.startswith(b'blob ')}


def fetch():
    if not set(classes) <= approved_roles or not classes:
        return 'classes were not authorized for this census'
    approved = json.loads(allowed_file.read_text())
    named = set().union(*(approved.get(role, ()) for role in classes))
    if any(not re.fullmatch(r'[a-f0-9]{40}', oid) for oid in named):
        return 'missing-object allowlist is invalid'
    sources = tuple(
        Path(store.git('rev-parse', '--path-format=absolute', '--git-path', 'objects').decode().strip()).resolve()
        for store in meta.stores)
    allowed_root = export.resolve()
    if any(not source.is_relative_to(allowed_root) or not source.is_dir() for source in sources):
        return 'local object sources fell outside the approved copies'
    remote = meta.metadata.git('config', '--get', 'remote.origin.url').decode().strip()
    url = urlsplit(remote)
    if (url.scheme != 'https' or url.hostname != 'github.com' or url.port not in (None, 443)
            or url.username is not None or url.password is not None or url.query or url.fragment
            or not re.fullmatch(r'/liuyingxuvka/[0-9a-zA-Z._-]+', url.path, flags=re.I)):
        return 'copy origin is not the authorized GitHub repository'
    if target.is_symlink():
        return 'new metadata path cannot be a link'
    if not target.exists():
        if quiet(['git', 'init', '--quiet', '--bare', str(target)]):
            return 'private transfer store setup did not succeed'
        (target / 'objects' / 'info' / 'alternates').write_text(''.join(str(path) + '\n' for path in sources))
        if quiet(['git', '--git-dir', str(target), 'remote', 'add', 'origin', remote]):
            return 'private transfer origin could not be set'
        if quiet(['git', '--git-dir', str(target), 'config', 'remote.origin.promisor', 'true']):
            return 'private transfer origin could not be marked as an object source'
        if quiet(['git', '--git-dir', str(target), 'config', 'remote.origin.partialclonefilter', 'blob:none']):
            return 'private transfer filter could not be set'
    catalogue = local_blobs(target)
    to_get = sorted(named - catalogue)
    notice['requested'] = len(to_get)
    for offset in range(0, len(to_get), 20):
        selected = set(to_get[offset:offset + 20])
        cmd = ['git', '--git-dir', str(target), '-c', 'protocol.version=2',
               '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential',
               'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', '--no-auto-maintenance',
               '--no-recurse-submodules', '--filter=blob:none', '--stdin', 'origin']
        payload = ''.join(oid + '\n' for oid in sorted(selected)).encode()
        rc = quiet(cmd, data=payload)
        actual = local_blobs(target)
        notice['batches'] += 1
        delta = actual - catalogue
        if delta - selected:
            return 'transfer received a blob outside the selected object list'
        notice['verified_received'] += len(delta)
        catalogue = actual
        if rc or selected - actual:
            return f'selected-object fetch returned {rc} with {len(selected - actual)} selected objects unavailable'
    notice['complete'] = True
    return ''


if __name__ == '__main__':
    try:
        notice['boundary'] = fetch()
    except (ValueError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, UnicodeError):
        notice['boundary'] = 'isolated selected-object transfer unavailable'
    print(json.dumps(notice, indent=2, sort_keys=True))
    if not notice['complete']:
        sys.exit(2)
