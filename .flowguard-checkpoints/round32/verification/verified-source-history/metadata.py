"""Gather only aggregate allowed-path and object-availability data from copied PT Git stores."""
from collections import Counter, defaultdict
from functools import lru_cache
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import subprocess
import sys

export, out = map(Path, sys.argv[1:3])
policy = runpy.run_path(str(export / 'export_pt.py'))
safe_name = policy['ARCHIVE']['valid_name']
category = policy['category']
prefixes = ('649941b4', '12a2faae', '37ee5331')
head_label, baseline_label, later_label = prefixes
head = json.loads((export / f'{head_label}.receipt.json').read_text())['pin']
env = {key: val for key, val in os.environ.items() if not key.startswith('GIT_') and key not in {'DATABASE_URL', 'CENTRAL_DATABASE_URL', 'FLOWGUARD_PYTHON'}}
env.update(GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0',
           GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null')


class Store:
    def __init__(self, path):
        self.path = path
        self.batch = None
        self.kinds = {oid.decode(): (kind.decode(), int(size))
                      for kind, oid, size in (row.split() for row in self.git(
                          'cat-file', '--batch-all-objects',
                          '--batch-check=%(objecttype) %(objectname) %(objectsize)',
                      ).splitlines())}

    def git(self, *args):
        cmd = ['git', '-C', str(self.path), *args]
        return subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True).stdout

    def read(self, oid, kind):
        existing, size = self.kinds[oid]
        if kind != existing:
            raise ValueError('wrong local object type')
        if self.batch is None:
            self.batch = subprocess.Popen(['git', '-C', str(self.path), 'cat-file', '--batch'], env=env,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.batch.stdin.write(oid.encode() + b'\n')
        self.batch.stdin.flush()
        oid_from_git, kind_from_git, actual_size = self.batch.stdout.readline().decode().split()
        if (oid, kind, size) != (oid_from_git, kind_from_git, int(actual_size)):
            raise ValueError('read does not match the verified object')
        raw = self.batch.stdout.read(size)
        if len(raw) != size or self.batch.stdout.read(1) != b'\n':
            raise ValueError('object stream truncated')
        return raw

    def close(self):
        if self.batch is not None:
            self.batch.stdin.close()
            self.batch.stdout.close()
            if self.batch.wait():
                raise ValueError('object stream failed')


def role(name):
    path = PurePosixPath(name)
    if path.name == 'pyproject.toml':
        return 'python-config'
    if name == '.flowguard/rules.toml' or name.endswith('/.flowguard/rules.toml'):
        return 'catalog'
    if '/tests/intent/' in '/' + name and path.suffix == '.py' and not path.name.startswith('_'):
        return 'default-intent'
    if path.suffix.casefold() == '.py':
        return 'python-source'
    if '/.flowguard/requests/' in '/' + name and path.suffix in {'.json', '.md'}:
        leaf_scope = path.parent.name
        if leaf_scope == 'retired' and path.suffix == '.json':
            return 'request-retirement'
        if leaf_scope in {'offers', 'offer'} and path.suffix == '.md':
            return 'request-offer'
        if leaf_scope == 'requests' and path.suffix == '.json':
            return 'request-sidecar'
        if leaf_scope == 'requests' and path.suffix == '.md':
            return 'request-body'
    return ''


stores = [Store(export / ('.objects-' + label)) for label in prefixes]
metadata = stores[0]
presence = {oid: store for store in reversed(stores) for oid, (kind, _) in store.kinds.items() if kind == 'blob'}


@lru_cache(maxsize=16384)
def classification(name):
    if not safe_name(name):
        return False, 'unsafe'
    if PurePosixPath(name).name.casefold().startswith('.env'):
        return False, 'environment'
    letter = category(name)
    return (False, letter) if letter else (True, '')


@lru_cache(maxsize=256)
def approved_tree(oid, prefix=''):
    raw = metadata.read(oid, 'tree')
    result = {}
    blocked = Counter()
    cursor = 0
    while cursor < len(raw):
        space = raw.index(b' ', cursor)
        end = raw.index(b'\0', space + 1)
        mode = int(raw[cursor:space], 8)
        name = prefix + raw[space + 1:end].decode('utf-8')
        oid_value = raw[end + 1:end + 21].hex()
        cursor = end + 21
        allowed, denied = classification(name)
        if not allowed:
            blocked[denied] += 1
            if mode != 0o40000 and (kind := role(name)):
                blocked['filtered-' + kind] += 1
        elif mode == 0o40000:
            nested, child_blocked = approved_tree(oid_value, name + '/')
            result.update(nested)
            blocked.update(child_blocked)
        elif mode in (0o100644, 0o100755):
            result[name] = oid_value
        else:
            blocked['nonregular'] += 1
            blocked['nonregular-mode-' + format(mode, 'o')] += 1
            if kind := role(name):
                blocked['nonregular-' + kind] += 1
    return result, blocked


def commit_tree(commit):
    value = metadata.read(commit, 'commit').partition(b'\n')[0].split()
    if len(value) != 2 or value[0] != b'tree':
        raise ValueError('bad commit tree header')
    return value[1].decode()


def inventory():
    history = [line.decode().split() for line in metadata.git(
        'rev-list', '--parents', '--reverse', '--topo-order', head
    ).splitlines()]
    counters = defaultdict(set)
    records = Counter()
    occurrences = Counter()
    omitted = Counter()
    missing = Counter()
    latest = Counter()
    for commit, *parents in history:
        paths, omitted_paths = approved_tree(commit_tree(commit))
        omitted.update(omitted_paths)
        scope = Counter()
        for path, oid in paths.items():
            kind = role(path)
            if not kind:
                continue
            counters[kind].add(oid)
            scope[kind] += 1
            if commit == head:
                latest[kind] += 1
            if oid not in presence:
                missing[kind] += 1
        records.update(scope.keys())
        occurrences.update(scope)
    present = {kind: oids & presence.keys() for kind, oids in counters.items()}
    details = dict(history_commits=len(history), merge_parent_edges=sum(len(row) - 1 for row in history),
                   present_stores=len(stores), snapshots_with_class=records, head_path_count=latest,
                   history_path_occurrences=occurrences, omitted_entry_observations=dict(omitted),
                   classes={kind: dict(unique_oids=len(oids), existing=len(present[kind]),
                        missing=len(oids - presence.keys()), missing_snapshot_path_occurrences=missing[kind],
                        existing_bytes=sum(presence[oid].kinds[oid][1] for oid in present[kind]))
                        for kind, oids in sorted(counters.items())})
    for store in stores:
        store.close()
    return details


if __name__ == '__main__':
    if len(sys.argv) != 3 or not re.fullmatch(r'[a-f0-9]{40}', head):
        raise SystemExit(2)
    try:
        result = inventory()
    except (ValueError, OSError, subprocess.CalledProcessError, KeyError, UnicodeError):
        raise SystemExit('privacy-preserving metadata census could not be completed') from None
    print(json.dumps(result, indent=2, sort_keys=True))
