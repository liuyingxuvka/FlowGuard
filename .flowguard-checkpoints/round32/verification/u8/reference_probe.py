"""Synthetic U8 fixtures and a bounded read of the official FlowGuard 7.0.0 map."""

from contextlib import closing
from itertools import combinations
import json
from pathlib import Path
import subprocess

from flowguard import __version__
from flowguard.intent import anchors, health, owners, signals
from flowguard.intent.config import load_config
from flowguard.structure import build
from flowguard.structure.store import shape_list


HERE = Path(__file__).resolve().parent
PYTHON_TOTAL = '''def total(items, rate):
    subtotal = 0
    for item in items:
        if item > {limit}:
            subtotal += item * rate
        else:
            subtotal += item
    return round(subtotal, 2)
'''
TYPESCRIPT_TOTAL = '''export function {name}(items: number[], rate: number): number {{
    let subtotal = 0;
    for (const item of items) {{
        if (item > {limit}) {{ subtotal += item * rate; }}
        else {{ subtotal += item; }}
    }}
    return Math.round(subtotal * 100) / 100;
}}
'''
UNRELATED_TYPESCRIPT = '''export function discoveredTotal(source: Record<string, string>): string {
    const labels = Object.entries(source)
        .filter(([name, value]) => name.length && value.startsWith('item:'))
        .map(([name, value]) => ({ name, parts: value.split(':').slice(1) }));
    return labels.map(label => label.parts.join(label.name)).join('|');
}
'''
FIXTURES = {
    'same-name-two-languages': {
        'a_python.py': PYTHON_TOTAL.format(limit=10),
        'b_python.py': PYTHON_TOTAL.format(limit=20),
        'c_typescript.ts': TYPESCRIPT_TOTAL.format(name='total', limit=30),
        'd_typescript.ts': TYPESCRIPT_TOTAL.format(name='total', limit=40),
    },
    'same-files-two-groups': {
        'a_unrelated.ts': UNRELATED_TYPESCRIPT,
        'b_amounts.ts': '\n'.join(TYPESCRIPT_TOTAL.format(name=name, limit=limit)
                                for name, limit in (('retainedTotal', 10), ('discoveredTotal', 30))),
        'c_amounts.ts': '\n'.join(TYPESCRIPT_TOTAL.format(name=name, limit=limit)
                                for name, limit in (('retainedTotal', 20), ('discoveredTotal', 40))),
    },
}


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True, timeout=15).strip()


def synthetic_repository(name):
    root = HERE / name
    root.mkdir(exist_ok=True)
    files = {'.gitignore': '.flowguard/cache/\n__pycache__/\n', 'pyproject.toml': '[tool.flowguard]\n', **FIXTURES[name]}
    for filename, text in files.items():
        path = root / filename
        if path.exists():
            assert path.read_text(encoding='utf-8') == text, filename
        else:
            path.write_text(text, encoding='utf-8')
    if not (root / '.git').exists():
        git(root, 'init', '-q', '-b', 'main')
        git(root, 'add', '--', *files)
        git(root, '-c', 'user.name=FlowGuard synthetic fixture', '-c', 'user.email=fixture@example.invalid',
            'commit', '-qm', 'Commit synthetic U8 task baseline')
    assert git(root, 'status', '--porcelain') == ''
    return root


def bounded_read(root):
    cfg = load_config(root)
    base = git(root, 'rev-parse', 'HEAD')
    with closing(build(root, workers=1, roots=cfg.roots)) as graph:
        change = owners.Change(cfg, graph, base)
        index = anchors.collect(graph)
        assert not change.files
        rows = {}
        for ident, file, qual, digest, line, blob in health._module_functions(change):
            shape = set(shape_list(blob) if isinstance(blob, bytes) else blob or ())
            rows.setdefault(qual, []).append((file, digest, shape))
        shapes = {
            name: {
                'size_by_file': {row[0]: len(row[2]) for row in bucket},
                'similarity_by_pair': [
                    {'files': [a[0], b[0]], 'similarity': len(a[2] & b[2]) / len(a[2] | b[2]),
                     'different_body': a[1] != b[1]}
                    for a, b in combinations(bucket, 2)
                ],
            }
            for name, bucket in rows.items()
        }
        found = health.copies(change, index)
        result, ignored = signals.deliver(found.issues, touched_functions=(), touched_files=(), everything=True)
        issues = []
        for issue in found.issues:
            fingerprint, _ = health.review_proof(graph, [issue])
            issues.append({'name': issue.name, 'files': sorted(issue.files), 'members': list(issue.review_sites),
                           'fresh': sorted(issue.fresh), 'reviewable': bool(fingerprint),
                           'review_fingerprint': fingerprint})
        deliveries = [{'kind': line.kind, 'name': line.name, 'text': line.text, 'places': list(line.places)}
                      for line in result]
    return dict(base=base, shapes=shapes, issues=issues, deliveries=deliveries, ignored=int(ignored))


def pair(data, name, first, second):
    return next(row for row in data['shapes'][name]['similarity_by_pair'] if row['files'] == [first, second])


def main():
    assert __version__ == '7.0.0', __version__
    data = {name: bounded_read(synthetic_repository(name)) for name in FIXTURES}
    mixed = data['same-name-two-languages']
    shared = data['same-files-two-groups']
    assert [(issue['name'], issue['members']) for issue in mixed['issues']] == [
        ('copies:total', ['a_python.py:total', 'b_python.py:total'])]
    assert [(issue['name'], issue['members']) for issue in shared['issues']] == [
        ('copies:retainedTotal', ['b_amounts.ts:retainedTotal', 'c_amounts.ts:retainedTotal'])]
    for fixture, name, first, second in (
        (mixed, 'total', 'a_python.py', 'b_python.py'),
        (mixed, 'total', 'c_typescript.ts', 'd_typescript.ts'),
        (shared, 'retainedTotal', 'b_amounts.ts', 'c_amounts.ts'),
        (shared, 'discoveredTotal', 'b_amounts.ts', 'c_amounts.ts'),
    ):
        entry = pair(fixture, name, first, second)
        assert entry['similarity'] == 1 and entry['different_body']
        assert all(fixture['shapes'][name]['size_by_file'][file] >= 8 for file in (first, second))
    for file in ('c_typescript.ts', 'd_typescript.ts'):
        assert pair(mixed, 'total', 'a_python.py', file)['similarity'] < 0.8
    for file in ('b_amounts.ts', 'c_amounts.ts'):
        assert pair(shared, 'discoveredTotal', 'a_unrelated.ts', file)['similarity'] < 0.8
    assert shared['shapes']['discoveredTotal']['size_by_file']['a_unrelated.ts'] >= 8
    assert all(fixture['issues'][0]['fresh'] == [] and fixture['issues'][0]['reviewable']
               and {line['kind'] for line in fixture['deliveries']} == {'before'} for fixture in data.values())
    print(json.dumps({'version': __version__, 'fixtures': data}, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
