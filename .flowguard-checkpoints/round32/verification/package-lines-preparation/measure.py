"""Count committed package lines and Python per-commit changes on public Git trees."""
from collections import Counter, defaultdict
import csv
from pathlib import Path, PurePosixPath
import subprocess
import sys

repo, destination = map(Path, sys.argv[1:])
git = ['git', '-C', str(repo)]
units = {
    '09c86773':'U1 (every_task part)', 'b050c11e':'U2a', 'e4a628e5':'U2a follow-up',
    '1d220b7f':'U2b', 'e67c6a51':'U2b follow-up',
    '0a1697ff':'U3a', '74c8f879':'U3b', 'abc6acab':'U4', '9e154cde':'U5',
    '91b76d82':'U6a/S6', '867f3a02':'U7', '561c41b4':'U8a', '72bda82d':'U8b',
    'aba40775':'U9', '083de218':'R1', 'ca423ddd':'R2', '7b519164':'R4', '69b8dec4':'R6',
    '85345c20':'U10a', 'ef79433b':'U10b', '7824d73f':'U10c', '0f63a00a':'U10d',
    '0473f1da':'U11a', '9024b7bd':'U11b', 'e760b39c':'U12a', '4ce046a2':'U12b', '879a3d5a':'U13a',
}
pins = {'legacy-definition-control': 'v6.2.0', 'released-baseline': '1978ef770b86001ab427941ea8888c304fefbe3d',
        'accepted-u13a': '879a3d5aed0846ee94b0476556e34d9588b58187'}


def get(*args):
    return subprocess.check_output([*git, *args])


assert get('rev-parse', 'v7.0.0').decode().strip() == pins['released-baseline']
assert get('rev-parse', '--is-shallow-repository') == b'false\n'
assert get('merge-base', pins['released-baseline'], pins['accepted-u13a']).decode().strip() == pins['released-baseline']
batch = subprocess.Popen([*git, 'cat-file', '--batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def blob(oid):
    batch.stdin.write(oid+b'\n')
    batch.stdin.flush()
    name, kind, size = batch.stdout.readline().split()
    assert (name, kind) == (oid, b'blob')
    payload = batch.stdout.read(int(size))
    assert batch.stdout.read(1) == b'\n'
    return payload


def directory_counts(pin, path):
    layers = defaultdict(Counter)
    for item in get('ls-tree', '-r', '-z', pin, '--', path).split(b'\0'):
        if not item:
            continue
        header, name = item.split(b'\t')
        mode, kind, ident = header.split()
        suffix = PurePosixPath(name.decode()).suffix or '<none>'
        if kind != b'blob' or mode not in (b'100644', b'100755'):
            layers['all']['excluded_nonregular'] += 1
            continue
        raw = blob(ident)
        for family in {'all', suffix, 'without-nul' if b'\0' not in raw else 'with-nul'}:
            row = layers[family]
            row['files'] += 1
            row['lf'] += raw.count(b'\n')
            row['git_text_lines'] += raw.count(b'\n') + bool(raw and not raw.endswith(b'\n'))
            row['nonblank'] += sum(bool(line.strip()) for line in raw.split(b'\n'))
            row['bytes'] += len(raw)
    return dict(sorted(layers.items()))


def python_delta(parent, commit):
    result = Counter()
    numstat = get('diff', '--numstat', '-z', '--no-renames', '--no-ext-diff', '--no-textconv',
                  '--diff-algorithm=myers', parent, commit, '--', 'flowguard')
    for record in numstat.split(b'\0'):
        if not record:
            continue
        additions, deletions, name = record.split(b'\t', 2)
        if not name.endswith(b'.py'):
            continue
        assert additions.isdigit() and deletions.isdigit()
        result.update(added=int(additions), removed=int(deletions), files=1)
    return result


def main():
    import json
    snapshots = {}
    for label, pin in pins.items():
        snapshots[label] = dict(commit=get('rev-parse', pin).decode().strip(),
                                **{folder: directory_counts(pin, folder) for folder in ('flowguard', 'tests')})
    batch.stdin.close()
    batch.stdout.close()
    assert batch.wait() == 0

    start, stop = (snapshots[label]['commit'] for label in ('released-baseline', 'accepted-u13a'))
    chain = get('rev-list', '--reverse', '--first-parent', start+'..'+stop).decode().splitlines()
    full_chain = get('rev-list', '--reverse', '--topo-order', start+'..'+stop).decode().splitlines()
    first_parent = set(chain)
    parent = start
    rows = []
    aggregate = Counter()
    for commit in chain:
        assert get('rev-parse', commit+'^1').decode().strip() == parent
        summary = get('show','-s','--format=%s',commit).decode().rstrip('\n')
        delta = python_delta(parent, commit)
        aggregate.update(delta)
        rows.append(dict(commit=commit, parent=parent, unit=units.get(commit[:8], ''),
                         added=delta['added'], removed=delta['removed'],
                         net=delta['added']-delta['removed'], files=delta['files'], summary=summary))
        parent = commit
    direct = python_delta(start, stop)
    package_old = snapshots['released-baseline']['flowguard']['.py']
    package_new = snapshots['accepted-u13a']['flowguard']['.py']
    assert parent == stop
    assert package_new['git_text_lines'] - package_old['git_text_lines'] == direct['added'] - direct['removed']
    assert aggregate['added'] - aggregate['removed'] == direct['added'] - direct['removed']
    side_rows = []
    for commit in full_chain:
        if commit in first_parent:
            continue
        side_parent = get('rev-parse', commit+'^1').decode().strip()
        delta = python_delta(side_parent, commit)
        side_rows.append(dict(commit=commit, parent=side_parent, added=delta['added'], removed=delta['removed'],
                              net=delta['added']-delta['removed']))
    value = dict(snapshots=snapshots, first_parent_count=len(chain), off_first_parent=side_rows,
                 full_set_count=len(full_chain),
                 first_parent_python_totals=dict(aggregate, net=aggregate['added']-aggregate['removed']),
                 direct_python=dict(direct, net=direct['added']-direct['removed']))
    (destination/'sizes.json').write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
    with (destination/'python-first-parent.csv').open('w',newline='') as output:
        writer=csv.DictWriter(output,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for label, snap in snapshots.items():
        print(label, snap['commit'])
        for category in ('flowguard','tests'):
            print(' ',category, {kind: row['lf'] for kind,row in snap[category].items()})
    print('first-parent', value['first_parent_count'], value['first_parent_python_totals'])
    print('direct', value['direct_python'])


if __name__ == '__main__':
    main()
