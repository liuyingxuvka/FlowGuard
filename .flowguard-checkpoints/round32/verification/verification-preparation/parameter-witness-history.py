"""Check test parameter input tables of published FlowGuard from Git blobs and AST."""
import ast
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

repo, out = map(Path, sys.argv[1:])
git = ['git', '-C', str(repo)]
tip = '1978ef770b86001ab427941ea8888c304fefbe3d'
support = 'tests/intent_support.py'
history = json.loads((out / 'history-inventory.json').read_text())
selectors = sorted({record['identity'][-1] for record in history['head']
                    if record['identity'][0] == 'calibration'})
test_paths = sorted({selector.partition('::')[0] for selector in selectors})
paths = [support, *test_paths]
revision_rows = subprocess.check_output(
    [*git, 'log', '-m', '--full-history', '--format=%H', tip, '--', *paths], text=True).splitlines()
changes = [*dict.fromkeys([tip, *revision_rows])]
loaded = {}


def constants(statements):
    return {target.id: ast.literal_eval(node.value) for node in statements
            if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Tuple, ast.List, ast.Constant))
            for target in node.targets if isinstance(target, ast.Name)}


def observe(test, parameter, values, helper):
    marks = [dec for dec in test.decorator_list if isinstance(dec, ast.Call)
             and ast.unparse(dec.func) == 'pytest.mark.parametrize']
    if not marks:
        return 'no-literal-parametrization'
    if len(marks) > 1:
        data = [values[mark.args[1].id] for mark in reversed(marks)]
        return 'parameter-input-holds' if all(part in {str(value) for value in items}
            for part, items in zip(parameter.split('-', len(marks) - 1), data, strict=True)) else 'parameter-input-missing'
    mark = marks[0]
    ids = next((arg.value for arg in mark.keywords if arg.arg == 'ids'), None)
    if ast.unparse(mark.args[1]) == 'tuple(QuoteCase)':
        expected = ast.unparse(ids) == 'lambda q: q.name'
        enum = next(node for node in helper if isinstance(node, ast.ClassDef) and node.name == 'QuoteCase')
        return 'parameter-input-holds' if expected and parameter in constants(enum.body) else 'parameter-input-missing'
    if isinstance(mark.args[1], ast.Name):
        data = values[mark.args[1].id]
        labels = values[ids.id] if ids is not None else data
        return 'parameter-input-holds' if len(data) == len(labels) and parameter in labels else 'parameter-input-missing'
    return 'parameter-input-holds' if parameter in {'-'.join(map(str, pair)) for pair in ast.literal_eval(mark.args[1])}         else 'parameter-input-missing'


rows = []
counts = Counter()
seen = set()
for commit in changes:
    tree = {}
    for entry in subprocess.check_output([*git, 'ls-tree', '-r', '-z', commit, '--', *paths]).split(b'\0'):
        if not entry:
            continue
        stat, name = entry.split(b'\t')
        _, kind, oid = stat.split()
        if kind == b'blob':
            tree[name.decode()] = oid.decode()
    for path, oid in tree.items():
        if oid not in loaded:
            loaded[oid] = ast.parse(subprocess.check_output([*git, 'cat-file', 'blob', oid]), filename=path).body
    for selector in selectors:
        path, _, member = selector.partition('::')
        version = tree.get(path)
        if version is None:
            continue
        helper = tree.get(support) if path == 'tests/test_anchor_self_rules.py' else None
        identity = selector, version, helper
        if identity in seen:
            continue
        seen.add(identity)
        member, param = member[:-1].split('[')
        definitions = [node for node in loaded[version] if isinstance(node, ast.FunctionDef) and node.name == member]
        status = observe(definitions[0], param, constants(loaded[version]), loaded.get(helper, ()))             if len(definitions) == 1 else 'test-definition-missing'
        counts[status] += 1
        rows.append((selector, commit, version, helper, status))
assert len({row[0] for row in rows}) == len(selectors)
assert 'pytest' not in sys.modules
print(json.dumps(dict(checked_change_commits=changes, counts=counts, samples=rows), indent=2))
