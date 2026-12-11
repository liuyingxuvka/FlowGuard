"""Count the pinned 7.0.0 site resolver on an external synthetic Python map."""

import json
import sqlite3
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from flowguard import __version__
from flowguard.intent import sources
from flowguard.structure import build
from flowguard.structure.api import MapHandle


PIN = '1978ef770b86001ab427941ea8888c304fefbe3d'
NOISE_COUNTS = (0, 1, 16, 64)
METHOD = 'target.py:Target.accept'
COLLISION = 'target.py:Target.collision'
TARGET = '''class Target:
    value: int

    def __init__(self) -> None:
        self.value = 3
        self.collision = True

    def accept(self) -> bool:
        return self.value <= 3

    def collision(self) -> bool:
        return True
'''
NOISE_MODULE = '''from limit_{index:03d} import SCORE
from peer import Peer


class Other{index:03d}:
    score: int
    peer: Peer

    def __init__(self) -> None:
        self.score = SCORE
        self.peer = Peer()

    def revise(self, other: Peer) -> None:
        self.score = SCORE + 1
        other.score = SCORE


def revise_imported_receivers(other: Other{index:03d}, peer: Peer) -> None:
    other.score = SCORE
    peer.score = SCORE
'''
PEER = '''class Peer:
    score: int = 0
'''
COUNTERS = ('writes', 'writes_to', '_folded', '_python_write_receiver')


def generate(root, noise_count):
    """The target stays byte-identical while unrelated modules add typed writes and imported constants."""
    root.mkdir()
    (root / 'target.py').write_bytes(TARGET.encode('ascii'))
    (root / 'peer.py').write_bytes(PEER.encode('ascii'))
    for index in range(noise_count):
        (root / f'limit_{index:03d}.py').write_bytes(f'SCORE = {index + 10}\n'.encode('ascii'))
        (root / f'noise_{index:03d}.py').write_bytes(NOISE_MODULE.format(index=index).encode('ascii'))


def counted_site(root, database, stats, site, expected):
    """Read an existing map on a new handle. Count setup, first lookup and memo reuse independently."""
    counts = {name: Counter() for name in ('setup', 'first', 'repeat')}
    statements = {name: Counter() for name in counts}
    phase = 'setup'

    with closing(MapHandle(root, database, stats)) as graph:
        def statement(text):
            statements[phase][text.lstrip().split(maxsplit=1)[0].upper()] += 1

        def instrument(name, function):
            def counted(*args, **kwargs):
                counts[phase][name] += 1
                return function(*args, **kwargs)
            return counted

        for name in COUNTERS:
            setattr(graph, name, instrument(name, getattr(graph, name)))
        graph.con.set_trace_callback(statement)
        resolve = sources.site_resolver(graph)
        phase = 'first'
        found = resolve(site)
        assert found == expected, (site, found)
        phase = 'repeat'
        assert resolve(site) == expected, site
        graph.con.set_trace_callback(None)

    return {
        'result': dict(nodes=sorted(found[0]), files=sorted(found[1]), problem=found[2]),
        'counts': {name: dict(sql_statements=sum(statements[name].values()),
                              sql_kinds=dict(statements[name]),
                              calls={call: counts[name][call] for call in COUNTERS})
                   for name in counts},
    }


def counts(work, noise_count):
    root = work / f'noise-{noise_count}'
    generate(root, noise_count)
    database = work / f'noise-{noise_count}.sqlite'
    with closing(build(root, store_path=database, workers=1)) as graph:
        stats = graph.stats
        if noise_count:
            # Confirm the noise is real map evidence. This query is outside the measurement.
            imported = [row for row in graph.writes('Peer.score') if row['file'] == 'noise_000.py']
            assert {row['function'] for row in imported} == {'Other000.revise', 'revise_imported_receivers'}, imported
            assert {row.get('value') for row in imported} == {10}, imported
    expected_method = {'target:Target.accept'}, set(), ''
    expected_collision = (set(), set(), 'site target.py:Target.collision names 2 declarations in target.py: '
                                           'name one function, object.method, constant or Model.field of that file')
    return dict(method=counted_site(root, database, stats, METHOD, expected_method),
                collision=counted_site(root, database, stats, COLLISION, expected_collision))


def main():
    source = Path(sources.__file__).resolve().parents[2]
    commit = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    assert (__version__, commit) == ('7.0.0', PIN), (__version__, commit)
    with TemporaryDirectory(prefix='s6-fixture-', dir=Path(__file__).resolve().parent) as directory:
        captured = {str(size): counts(Path(directory), size) for size in NOISE_COUNTS}
    print(json.dumps(dict(commit=commit, flowguard=__version__, python=sys.version.split()[0],
                          sqlite=sqlite3.sqlite_version, runs=captured), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
