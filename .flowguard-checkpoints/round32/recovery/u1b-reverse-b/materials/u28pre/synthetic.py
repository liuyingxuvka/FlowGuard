"""Hand-authored controls. No project imports or external inputs."""
import hashlib
import tempfile
from collections import Counter
from pathlib import Path


# Suffix, expected reason, synthetic declaration. Cases are independent modules.
EXAMPLES = [
    ('ts', 'fallthrough', 'export function f() {}'),
    ('ts', 'fallthrough', 'export function f(x: boolean) { const n = 1; if (x) { return n } }'),
    ('ts', 'explicit', 'export const f = (x: boolean) => x ? 1 : undefined'),
    ('ts', 'void', 'export function f() { return void 0 }'),
    ('ts', 'optional_chain', 'export function f(o?: {a: {b: number}}) { return o?.a.b }'),
    ('ts', 'optional_member', 'export function f(o: {v?: number}) { return o.v }'),
    ('ts', 'declared', 'export function f(): number | undefined { return 1 }'),
    ('ts', '-', 'export function f() { if (true) return 1 }'),
    ('ts', '-', 'export function f() {return 1; return undefined}'),
    ('ts', '-', 'export function f() { try { return undefined } finally { return 1 } }'),
    ('ts', 'bare', 'export function f() { try { return 1 } finally { return } }'),
    ('ts', '-', 'export function f() { const undefined = 1; return undefined }'),
    ('ts', '-', 'export function f() { return ({n: 1})?.n }'),
    ('ts', '-', 'export function f() { return {n: undefined} }'),
    ('ts', '-', 'export function f() { throw new Error() }'),
    ('ts', 'async', 'export async function f() { return undefined }'),
    ('ts', 'generator', 'export function* f() { return undefined }'),
    ('ts', '?', 'export function f(g: () => unknown) { return g() }'),
    ('ts', 'bare', 'export function f(ready: boolean) { if (!ready) return; return 1; }'),
    ('ts', 'explicit', 'export function f(ready: boolean) { if (!ready) return (undefined as undefined); return 1; }'),
    ('ts', 'fallthrough', 'export function f(ready?: boolean) { if (ready) return 1; }'),
    ('ts', 'optional_chain', 'export function f(input?: {v: number}) { return input?.v }'),
    ('ts', '-', 'export function f(ready?: boolean) { if (ready) return 1; throw new Error() }'),
    ('ts', '-', 'export function f(input?: {v: number}) { return input?.v ?? 0 }'),
    ('ts', '-', 'export function f() { function inner() { return undefined } return 1 }'),
    ('ts', '-', 'export function f() { return null }'),
    ('ts', '-', 'export function f(): { component?: undefined } { return {} }'),
    ('tsx', 'explicit', 'export function f() { return undefined }'),
    ('tsx', '-', 'export function f() { return 1 }'),
    ('mts', 'optional_parameter', 'export function f(v?: number) { return v }'),
    ('cts', 'declared', 'export function f(): number | undefined; export function f(){return 1}'),
    ('ts', 'explicit', 'export function f(x: boolean) { if (x) return 1; else return undefined }'),
    ('ts', '-', 'export function f() { try {return undefined} finally {throw new Error()} }'),
    ('ts', '?', 'export function f(x: number) { while (x > 1) { return undefined } }'),
    ('ts', '-', 'export function f(x: boolean) { if (x) return 1; if (!x) return 2; return undefined }'),
]


def snapshot(root):
    return {path.relative_to(root): hashlib.sha256(path.read_bytes()).digest()
            for path in root.rglob('*') if path.is_file()}


def evaluate(census, base, fixtures):
    with tempfile.TemporaryDirectory(prefix='synthetic-', dir=base) as folder:
        root = Path(folder)
        for rel, src in {'pyproject.toml': '[tool.flowguard]\n', **fixtures}.items():
            path = root / rel
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(src, encoding='utf-8')
        before = snapshot(root)
        result = census(root, synthetic=True)
        if before != snapshot(root):
            raise RuntimeError('synthetic input altered')
        return result


def verify(census, base):
    failed = []
    expected = Counter()
    for n, (suffix, want, src) in enumerate(EXAMPLES):
        held = evaluate(census, base, {'src/control.' + suffix: '// flowguard: same CASE\n' + src + '\n'})
        c = held['counts']
        if c['target_union'] != 1 or held['scope_issues']:
            failed.append(n)
            continue
        outcomes = set(held['evidence_by_function'])
        for field, label in [('async_functions', 'async'), ('generators', 'generator'),
                             ('declared_undefined', 'declared'), ('unknown_including_partial', '?'),
                             ('without_static_hit', '-')]:
            if c[field]:
                outcomes.add(label)
        if outcomes != {want}:
            failed.append(n)
        expected[want] += 1
    group = {}
    for n, (suffix, want, src) in enumerate(EXAMPLES):
        group['src/c' + str(n) + '.' + suffix] = f'// flowguard: same ITEM{n}\n{src}\n'
    union = evaluate(census, base, group)
    if (union['counts']['target_union'] != len(EXAMPLES)
            or union['counts']['without_static_hit'] != expected['-']
            or union['counts']['unknown_only'] != expected['?']
            or union['scope_issues']):
        failed.append(100)
    rules = ('from flowguard.intent import rule\n'
             '@rule("S", decides="case", fields={}, source="assumed: control", anchor="TWIN")\n'
             'def decision(): return 1\n'
             '@rule("B", decides="extra", fields={}, source="assumed: control", anchor="HELPER")\n'
             'def helper(): return 1\n')
    twins = ['// flowguard: same TWIN\nexport function price() {return undefined}\n',
             '// flowguard: same TWIN\nexport function price() {return 1}\n']
    for order in (0, 1):
        result = evaluate(census, base, {
            'src/a.ts': twins[order], 'src/b.ts': twins[1-order],
            'src/note.ts': 'export const note = `\n // flowguard: same TEMPLATE\n`\nexport function fake(){return undefined}\n',
            'src/skipped.js': '// flowguard: same ONLY_JS\nexport function skipped(){return undefined}\n',
            'tests/helpers.ts': '// flowguard: same HELPER\nexport function helper(){return undefined}\n'
                                '// flowguard: same TESTONLY\nexport function local(){return undefined}\n',
            'tests/uses.test.ts': 'import {helper} from "./helpers"; export function staticOnly(){return helper()}\n',
            'tests/intent/controls.py': rules,
        })
        expected_counts = dict(distinct_marked=4, target_union=3, production_marked=2,
                               test_only_unbound_excluded=1, rule_bound=3, production_and_bound=2,
                               static_positive_union=2, actual_comment_lines=4, rule_target_pairs=3)
        if (result['status'] != 'static_hit' or result['scope_issues']
                or any(result['counts'][k] != v for k, v in expected_counts.items())):
            failed.append(101 + order)
    bad = evaluate(census, base, {
        'src/broken.ts': '// flowguard: same LOST\nexport function nope( {return 1;',
        'src/missing.ts': '// flowguard: same MISSING\n',
        'src/gap.ts': '// flowguard: same OFFSET\nexport const x = 0;\nexport function f(){return undefined}\n',
        'tests/intent/unknown.py': 'from flowguard.intent import rule\n'
                                    '@rule("D", decides="gap", fields={}, source="assumed: check", anchor=name())\n'
                                    'def dynamic(): return 2\n'})
    if (bad['status'] != 'inconclusive' or bad['counts']['static_positive_union']
            or not {'parse_error_files', 'unindexed_or_invalid_comment', 'ambiguous_or_unlocated_mark',
                    'unresolved_binding'}.issubset(bad['scope_issues'])):
        failed.append(103)
    methods = evaluate(census, base, {
        'src/a.ts': 'class C {\n// flowguard: same CLASS\nf() {return undefined}\n}\n',
        'src/b.ts': 'export const svc = {\n// flowguard: same OBJ\nprice: () => undefined\n}\n',
        'src/c.ts': '// flowguard: same D\nexport function f(): number | undefined {return undefined}\n'})
    if (methods['counts']['target_union'] != 3 or methods['counts']['sync_class_members_not_wrapped'] != 1
            or methods['counts']['static_positive_union'] != 3 or methods['counts']['both_declared_and_return_path'] != 1):
        failed.append(104)
    return dict(status='synthetic_failed' if failed else 'synthetic_passed',
                individual_controls=len(EXAMPLES), group_controls=5, failures=failed,
                synthetic_input_unchanged=True, static_only=True)
