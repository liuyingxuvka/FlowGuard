"""Read P11 historical snapshots using one Git object stream and static product owners."""
import ast
from collections import Counter, defaultdict
from fnmatch import fnmatch
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tokenize
import tomllib
from types import CodeType, SimpleNamespace

repo, owners, out = (Path(arg).resolve() for arg in sys.argv[1:])
tip = '1978ef770b86001ab427941ea8888c304fefbe3d'
git = ['git', '-C', str(repo)]


def only_static(event, args):
    if event == 'exec' and isinstance(args[0], CodeType):
        filename = args[0].co_filename
        if filename and not filename.startswith('<'):
            file = Path(filename).resolve()
            if file.is_relative_to(repo / 'tests') or file.is_relative_to(owners / 'tests'):
                raise RuntimeError('do not execute project tests')
    if event == 'subprocess.Popen' and os.path.basename(os.fsdecode(args[0])) != 'git':
        raise RuntimeError('only read-only git commands in this census')


sys.addaudithook(only_static)
sys.path.insert(0, str(owners))
from flowguard.intent import cache, sources
from flowguard.map.requests import REQUEST_DIR, RETIRED_DIR, exact_quote, offer_path, sidecar_fields
from flowguard.structure.store import project_config

body_dir = REQUEST_DIR.as_posix()
retire_dir = RETIRED_DIR.as_posix()
config = SimpleNamespace(root=owners)
assert subprocess.check_output([*git, 'rev-parse', 'v7.0.0']).decode().strip() == tip
assert subprocess.check_output([*git, 'rev-parse', '--is-shallow-repository']) == b'false\n'
assert subprocess.check_output(['git', '-C', owners, 'rev-parse', 'HEAD']) == b'e760b39c53522f075b5b550797908a313f5d25fa\n'
assert not subprocess.check_output(['git', '-C', owners, 'status', '--porcelain'])
parents_before_child = [line.split() for line in subprocess.check_output(
    [*git, 'rev-list', '--reverse', '--topo-order', '--parents', tip], text=True).splitlines()]
batch = subprocess.Popen([*git, 'cat-file', '--batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


@lru_cache(maxsize=256)
def obj(oid):
    batch.stdin.write(oid.encode('ascii') + b'\n')
    batch.stdin.flush()
    name, kind, size = batch.stdout.readline().split()
    assert name.decode() == oid
    data = batch.stdout.read(int(size))
    assert batch.stdout.read(1) == b'\n'
    return data


@lru_cache(maxsize=256)
def files(oid):
    data = obj(oid)
    rest = memoryview(data)
    start = 0
    result = {}
    while start < len(data):
        space = data.index(b' ', start)
        end = data.index(b'\0', space + 1)
        mode = data[start:space]
        name = os.fsdecode(data[space + 1:end])
        item = rest[end + 1:end + 21].hex()
        if mode == b'40000':
            result.update((name + '/' + tail, value) for tail, value in files(item).items())
        else:
            result[name] = (mode, item)
        start = end + 21
    return result


def read(tree, path):
    info = tree.get(path)
    return None if info is None or not info[0].startswith(b'100') else obj(info[1])


@lru_cache(maxsize=None)
def py_markers(oid):
    raw = obj(oid)
    if b'calibrated_by' not in raw:
        return (), False
    rows = []
    try:
        tokens = tokenize.tokenize(io.BytesIO(raw).readline)
        for token in tokens:
            if (token.type == tokenize.COMMENT and (start := re.match(r'^#\s*flowguard:\s*', token.string))
                    and (val := re.search(r'(?:^|\s)calibrated_by=([^\s]+)', token.string))):
                label = token.string[start.end():].split('(', 1)[0].split('->', 1)[0].strip()
                rows.append((token.start[0], label, val[1]))
    except (SyntaxError, tokenize.TokenError, UnicodeError):
        return tuple(rows), True
    return tuple(rows), False


@lru_cache(maxsize=None)
def py_definitions(oid, names):
    try:
        body = ast.parse(obj(oid)).body
    except (SyntaxError, UnicodeError):
        return 'deferred-unreadable-test'
    for name in names[:-1]:
        definitions = [node for node in body if isinstance(node, ast.ClassDef) and node.name == name]
        if not definitions:
            return 'candidate-missing-test-class'
        if len(definitions) != 1:
            return 'deferred-shadowed-class'
        if len(names) > 1 and definitions[0].bases:
            inherited = True
        else:
            inherited = False
        body = definitions[0].body
    wanted = names[-1]
    functions = [node for node in body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == wanted]
    rebindings = [node for node in body if
                  isinstance(node, ast.ClassDef) and node.name == wanted or
                  isinstance(node, (ast.Import, ast.ImportFrom))
                  and any((alias.asname or alias.name.split('.')[0]) == wanted or alias.name == '*' for alias in node.names)
                  or isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign))
                  and any(isinstance(child, ast.Name) and child.id == wanted and isinstance(child.ctx, ast.Store)
                          for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                          for child in ast.walk(target))]
    if rebindings or len(functions) > 1:
        return 'deferred-shadowed-or-imported-test'
    if not functions:
        if len(names) > 1 and inherited:
            return 'deferred-inherited-test'
        return 'candidate-missing-test-definition'
    return 'definition-holds'


def calibrate(selector, tree):
    named, error = sources.parse_test_name(selector)
    if error:
        return 'deferred-selector-format', error
    posix = PurePosixPath(named.path)
    if posix.is_absolute() or '..' in posix.parts:
        return 'deferred-nonlocal-test', named.path
    if not named.path.endswith('.py') or not all(part.isidentifier() for part in named.names):
        return 'deferred-nonfunction-test', named.path
    path = str(posix)
    info = tree.get(path)
    if info is None:
        return 'candidate-missing-test-file', path
    mode, oid = info
    if not mode.startswith(b'100'):
        return 'deferred-nonregular-test', path
    return py_definitions(oid, named.names), path


@lru_cache(maxsize=None)
def settings(oid):
    if oid is None:
        return {}, False
    try:
        return project_config(config.root, data=obj(oid), keys=('intent', 'authority_docs')), False
    except (TypeError, ValueError) as problem:
        return {}, str(problem)


@lru_cache(maxsize=None)
def catalog(oid):
    try:
        raw = tomllib.loads(obj(oid).decode('utf-8-sig'))
    except (tomllib.TOMLDecodeError, UnicodeError):
        return {}, 1
    table = raw.get('rule', {})
    if not isinstance(table, dict):
        return {}, 1
    good, invalid = {}, 0
    for slug, fields in table.items():
        value, errors = sources._rule_entry(fields) if isinstance(fields, dict) else ({}, ['bad table'])
        if errors or not re.fullmatch(sources.CATALOG_ID, slug):
            invalid += 1
        else:
            good[slug] = value['source']
    return good, invalid


@lru_cache(maxsize=None)
def declaration_blobs(blobs, legacy):
    listing = dict((file, obj(oid)) for file, oid in blobs)
    result = cache.scan(config, listing, literal_sites=False)
    rows = tuple((item['id'], item['file'], item['line'], item.get('source'), item.get('quote'))
                 for item in result['rules'].values())
    return rows, tuple((row['file'], row['line'], row['msg'].partition(':')[0]) for row in result['errors'])


@lru_cache(maxsize=None)
def metadata(oid, r_id):
    try:
        return sidecar_fields(obj(oid), r_id)
    except (ValueError, UnicodeError):
        return None


def supersedes(files_at_rev):
    result = defaultdict(list)
    for path, (mode, oid) in files_at_rev.items():
        if mode.startswith(b'100') and PurePosixPath(path).parent.as_posix() == body_dir and path.endswith('.json'):
            seen = metadata(oid, PurePosixPath(path).stem)
            if seen:
                for rid in seen.get('supersedes', ()):
                    result[rid].append(seen['id'])
    return result


def integrity(payload, fields):
    return len(payload) == fields['bytes'] and hashlib.sha256(payload).hexdigest() == fields['sha256']


def source_status(text, quote, strict, tree, docs, rules, replaced):
    if not text:
        return 'deferred-nonliteral-source', ''
    try:
        item = sources.parse(text, strict=strict)
    except (ValueError, sources.IntentError):
        return 'deferred-source-syntax', ''
    if item.kind in {'assumed', 'lesson'}:
        return 'deferred-provisional-source', item.kind
    if item.kind == 'rule':
        cited = rules.get(item.rule)
        if cited is None:
            return 'candidate-missing-catalog-reference', item.rule
        return source_status(cited, None, True, tree, docs, rules, replaced)
    match = exact_quote if item.strict else sources._legacy_match
    if item.kind == 'doc':
        path = item.path
        posix = PurePosixPath(path)
        if not path or '\\' in path or posix.is_absolute() or '..' in posix.parts or str(posix) != path:
            return 'deferred-document-path', path
        raw = read(tree, path)
        problem = sources._words_problem(path, raw, item.quote, match)
        if raw is None:
            return ('deferred-document-path' if path in tree else 'candidate-missing-document'), path
        if sources.document_text(path, raw)[1]:
            return 'deferred-unreadable-document', path
        if problem:
            return 'candidate-lost-document-quote', path
        if docs is None:
            return 'deferred-unreadable-config', path
        if not any(fnmatch(path, pat) for pat in docs):
            return 'candidate-unlisted-document', path
        return 'source-holds', path
    rid = item.rids[0]
    if f'{retire_dir}/{rid}.json' in tree:
        return 'candidate-retired-source', rid
    if rid in replaced:
        return 'candidate-superseded-source', rid
    stored = tree.get(f'{body_dir}/{rid}.json')
    raw = read(tree, f'{body_dir}/{rid}.md')
    if not stored or raw is None:
        return 'candidate-missing-request-data', rid
    if not stored[0].startswith(b'100') or (record := metadata(stored[1], rid)) is None:
        return 'deferred-invalid-request-sidecar', rid
    if not integrity(raw, record):
        return 'deferred-unverified-request-bytes', rid
    if item.kind == 'picked':
        offer = read(tree, offer_path(rid).as_posix())
        if record['kind'] != 'choice':
            return 'candidate-not-choice', rid
        if offer is None or not integrity(offer, record['offer']):
            return 'deferred-unverified-offer', rid
        if sources.document_text(offer_path(rid).as_posix(), offer)[1]:
            return 'deferred-unreadable-offer', rid
        if sources._picked_problem(rid, item.quote, record['picked'], offer):
            return 'candidate-lost-picked-quote', rid
    else:
        expected = quote if item.kind == 'owner' else item.quote
        if expected and record['kind'] == 'choice' and record['reply'] == 'selected':
            return 'candidate-selected-not-owner-quote', rid
        if expected and sources.document_text(rid, raw)[1]:
            return 'deferred-unreadable-owner-request', rid
        if expected and not match(raw, expected):
            return 'candidate-lost-request-quote', rid
    return 'source-holds', rid


round31 = set(subprocess.check_output(
    [*git, 'rev-list', 'v6.3.0..v7.0.0'], text=True).splitlines())
stats = Counter()
phase = Counter()
issues = defaultdict(list)
status = Counter()
readable = {}
ever = defaultdict(set)
transitions = []
buckets = defaultdict(list)

for sha, *parents in parents_before_child:
    tree = files(obj(sha).splitlines()[0].split()[1].decode('ascii'))
    settings_oid = tree.get('pyproject.toml', (None, None))[1]
    cfg, settings_error = settings(settings_oid)
    state = {}
    in_round31 = sha in round31
    def accept(key, result, line=None):
        label, witness = result
        status[(key[0], label)] += 1
        if in_round31:
            phase[(key[0], label)] += 1
        row = (label, witness, line)
        state[key] = row
        identity = (key, label, witness)
        if identity not in ever[key[0]]:
            ever[key[0]].add(identity)
            if label.startswith(('candidate-', 'deferred-')):
                buckets[label].append((sha, key, witness, line, tuple(parents)))
        for parent in parents:
            earlier = readable[parent].get(key)
            if earlier is not None and earlier[0] != label:
                transitions.append((parent, sha, key, earlier, row))

    if settings_error:
        stats['unreadable_config_snapshots'] += 1
        issues['config'].append((sha, settings_error))
    rules_and_known = tree.get('.flowguard/rules.toml')
    if rules_and_known is None:
        good, errors = {}, 0
    elif not rules_and_known[0].startswith(b'100'):
        good, errors = {}, 1
    else:
        good, errors = catalog(rules_and_known[1])
    if errors:
        stats['invalid_catalog_snapshots'] += 1
        issues['catalog'].append((sha, errors))
    if rules_and_known is not None:
        stats['snapshots_with_catalog'] += 1
    refs = []
    for slug, source in good.items():
        refs.append((('catalog', slug, '.flowguard/rules.toml'), source, None, True, None))
    prefix = cfg.get('intent', 'tests/intent').rstrip('/') + '/'
    sdk = tuple(sorted((name, oid) for name, (mode, oid) in tree.items()
                       if mode.startswith(b'100') and name.startswith(prefix) and name.endswith('.py')
                       and not PurePosixPath(name).name.startswith('_')))
    if sdk:
        stats['snapshots_with_sdk_files'] += 1
        declarations, failures = declaration_blobs(sdk, cfg.get('intent'))
        if failures:
            stats['snapshots_with_sdk_scan_issues'] += 1
            issues['sdk'].append((sha, failures))
        for slug, file, line, source, quote in declarations:
            refs.append((('sdk', slug, file), source, quote, False, line))
    replaced = supersedes(tree) if refs else {}
    for key, source, quote, strict, line in refs:
        accept(key, source_status(source, quote, strict, tree,
                                  None if settings_error else cfg.get('authority_docs', ()), good, replaced), line)
    any_marker = False
    for path, (mode, oid) in tree.items():
        if path.endswith('.py') and mode.startswith(b'100'):
            markers, failed = py_markers(oid)
            if failed:
                stats['marker_tokenizer_failures'] += 1
            for line, label, selector in markers:
                accept(('calibration', path, label, selector), calibrate(selector, tree), line)
                any_marker = True
    if any_marker:
        stats['snapshots_with_python_calibration'] += 1
    readable[sha] = state
batch.stdin.close()
batch.stdout.close()
assert batch.wait() == 0
assert 'pytest' not in sys.modules and not any(n == 'tests' or n.startswith('tests.') for n in sys.modules)
assert not subprocess.check_output(['git', '-C', owners, 'status', '--porcelain'])
evidence = dict(tip=tip, snapshots=len(parents_before_child), counts=stats,
                statuses={family: {label: count for (k, label), count in status.items() if k == family} for family in ever},
                distinct_findings=dict((key, len(values)) for key, values in ever.items()),
                suspect_inventory=buckets, transitions=transitions, inputs_to_review=issues,
                round31=dict(snapshots=len(round31), statuses={family: {label: count for (k, label), count
                             in phase.items() if k == family} for family in ever}))
evidence['head'] = [{ 'identity': key, 'status': row} for key, row in readable[tip].items()]
(out / 'history-inventory.json').write_text(json.dumps(evidence, indent=2) + '\n')
print(json.dumps({key: evidence[key] for key in ('tip', 'snapshots', 'counts', 'statuses', 'distinct_findings')}, indent=2))
