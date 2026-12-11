"""Produce aggregate-only P11 observations from privacy-filtered existing PT practice objects."""
import argparse
import ast
from collections import Counter, defaultdict
from fnmatch import fnmatch
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import sys
import tokenize
import tomllib
from types import SimpleNamespace

# Metadata-only module makes its curated object inventory before any blob selection.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import metadata as meta

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('export')
parser.add_argument('out', type=Path)
parser.add_argument('--owners', required=True, type=Path)
parser.add_argument('--history', action='store_true')
parser.add_argument('--extra-store', type=Path)
args = parser.parse_args()
sys.path.insert(0, str(args.owners))
from flowguard.intent import cache, sources
from flowguard.map.requests import REQUEST_DIR, RETIRED_DIR, exact_quote, offer_path, sidecar_fields
from flowguard.structure.store import project_config

assert meta.metadata.git('rev-parse', '--is-shallow-repository') == b'false\n'
public_cfg = SimpleNamespace(root=args.owners)
audit_stores = [*meta.stores]
if args.extra_store is not None:
    separate = meta.Store(args.extra_store)
    audit_stores.append(separate)
    meta.presence.update((oid, separate) for oid, (kind, _) in separate.kinds.items()
                         if kind == 'blob' and oid not in meta.presence)

history = [row.decode().split() for row in meta.metadata.git(
           'rev-list', '--parents', '--reverse', '--topo-order', meta.head).splitlines()]
absent = Counter()
requirements = defaultdict(set)
observed_references = defaultdict(set)
states = {}
transitions = Counter()
coverage = Counter()
provenance_versions = defaultdict(set)
all_anchors = set()
markers = re.compile(r'(?:^|\s)calibrated_by=([^\s]+)')
directive = re.compile(r'^#\s*flowguard:\s*')


def relative(name):
    path = PurePosixPath(name)
    return name and not path.is_absolute() and not any(part == '..' for part in path.parts) and str(path) == name


@lru_cache(maxsize=256)
def local(oid):
    return meta.presence[oid].read(oid, 'blob')


def input_at(tree, path, usage):
    if not relative(path) or not meta.classification(path)[0]:
        return None, 'deferred-privacy-path'
    oid = tree.get(path)
    if oid is None:
        return None, 'tree-path-absent-or-nonregular'
    if oid not in meta.presence:
        requirements[usage].add(oid)
        absent[usage] += 1
        return None, 'deferred-missing-object'
    return local(oid), ''


def request_path(base, rid, suffix):
    return str(base / (rid + suffix))


@lru_cache(maxsize=512)
def config_data(oid):
    try:
        return project_config(public_cfg.root, data=local(oid), keys=('intent', 'authority_docs')), ''
    except (ValueError, TypeError, UnicodeError):
        return {}, 'deferred-unreadable-config'


@lru_cache(maxsize=512)
def sidecar(oid, rid):
    try:
        return sidecar_fields(local(oid), rid)
    except (ValueError, UnicodeError):
        return None


@lru_cache(maxsize=128)
def rules(oid):
    try:
        root = tomllib.loads(local(oid).decode('utf-8-sig'))
    except (ValueError, UnicodeError):
        return (), 1
    table = root.get('rule')
    if not isinstance(table, dict):
        return (), 1
    rows = []
    bad = 0
    for name, row in table.items():
        fields, issues = sources._rule_entry(row) if isinstance(row, dict) else ({}, True)
        if issues or not re.fullmatch(sources.CATALOG_ID, name):
            bad += 1
        else:
            rows.append((name, fields['source']))
    return tuple(rows), bad


def intact(content, record):
    return len(content) == record['bytes'] and hashlib.sha256(content).hexdigest() == record['sha256']


def archive_index(tree, root):
    def local_path(relative_name):
        return root + relative_name if root else relative_name
    prefix = local_path(REQUEST_DIR.as_posix()) + '/'
    file_paths = {name: oid for name, oid in tree.items() if name.startswith(prefix)}
    replaced = set()
    for name, oid in file_paths.items():
        usage = meta.role(name)
        provenance_versions[name].add(oid)
        if usage != 'request-sidecar':
            continue
        if oid not in meta.presence:
            requirements['request-sidecar'].add(oid)
            absent['request-sidecar'] += 1
            continue
        record = sidecar(oid, PurePosixPath(name).stem)
        if record is None:
            coverage['invalid_request_sidecars'] += 1
        else:
            replaced.update(record.get('supersedes', ()))
    return local_path, replaced


def source_status(source, strict, quote, tree, docs, catalog_rows, archive):
    if not source:
        return 'deferred-nonliteral-source'
    try:
        src = sources.parse(source, strict=strict)
    except (ValueError, sources.IntentError):
        return 'deferred-source-grammar'
    if src.kind in ('assumed', 'lesson'):
        return 'deferred-provisional-source'
    if src.kind == 'rule':
        cited = catalog_rows.get(src.rule)
        return source_status(cited, True, None, tree, docs, catalog_rows, archive) \
            if cited else 'possible-missing-catalog-source'
    path, replaced = archive
    if src.kind == 'doc':
        if docs is None:
            return 'deferred-unreadable-config'
        if not any(fnmatch(src.path, pattern) for pattern in docs):
            return 'possible-unlisted-authority-document'
        blob, problem = input_at(tree, path(src.path), 'cited-document')
        if problem:
            return problem
        if sources.document_text(src.path, blob)[1]:
            return 'deferred-unreadable-document'
        matcher = exact_quote if src.strict else sources._legacy_match
        return 'holds-via-document' if matcher(blob, src.quote) else 'possible-broken-document-quote'
    rid = src.rids[0]
    if path(request_path(RETIRED_DIR, rid, '.json')) in tree:
        return 'possible-retired-request'
    if rid in replaced:
        return 'possible-superseded-request'
    key = path(request_path(REQUEST_DIR, rid, '.json'))
    if key not in tree:
        return 'possible-missing-request-sidecar'
    if tree[key] not in meta.presence:
        return 'deferred-missing-object'
    record = sidecar(tree[key], rid)
    if record is None:
        return 'deferred-invalid-request-sidecar'
    raw, problem = input_at(tree, path(request_path(REQUEST_DIR, rid, '.md')), 'cited-request-body')
    if problem:
        return problem
    if not intact(raw, record):
        return 'deferred-unverified-request-body'
    if src.kind == 'picked':
        if record['kind'] != 'choice':
            return 'possible-request-not-choice'
        offer, problem = input_at(tree, path(offer_path(rid).as_posix()), 'cited-request-offer')
        if problem:
            return problem
        if not intact(offer, record['offer']):
            return 'deferred-unverified-request-offer'
        if sources.document_text('.md', offer)[1]:
            return 'deferred-unreadable-request-offer'
        return 'possible-broken-pick' if sources._picked_problem(rid, src.quote, record['picked'], offer) \
            else 'holds-via-pick'
    wanted = src.quote if src.strict else quote
    if wanted and record['kind'] == 'choice' and record['reply'] == 'selected':
        return 'possible-selected-not-typed'
    if wanted and sources.document_text('.md', raw)[1]:
        return 'deferred-unreadable-request-body'
    matcher = exact_quote if src.strict else sources._legacy_match
    return 'holds-via-request' if wanted is None or matcher(raw, wanted) else 'possible-broken-request-quote'


@lru_cache(maxsize=2048)
def calibration_cases(oid):
    raw = local(oid)
    if b'calibrated_by' not in raw:
        return set(), False
    hits = set()
    try:
        for token in tokenize.tokenize(io.BytesIO(raw).readline):
            if token.type == tokenize.COMMENT and directive.match(token.string) and (match := markers.search(token.string)):
                hits.add((token.start[0], match[1]))
    except (SyntaxError, tokenize.TokenError, UnicodeError):
        return hits, True
    return hits, False


def find_definition(blob, names):
    try:
        body = ast.parse(blob).body
    except (SyntaxError, UnicodeError):
        return 'deferred-unreadable-test'
    for name in names[:-1]:
        classes = [node for node in body if isinstance(node, ast.ClassDef) and node.name == name]
        if len(classes) != 1 or classes[0].bases:
            return 'deferred-class-or-inherited-test'
        body = classes[0].body
    wanted = names[-1]
    hits = [node for node in body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == wanted]
    other = [node for node in body if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
        (alias.asname or alias.name.split('.')[0]) in (wanted, '*') for alias in node.names)]
    if other or len(hits) > 1:
        return 'deferred-shadowed-or-imported-test'
    if not hits:
        return 'possible-missing-test-definition'
    return 'definition-holds-with-parameter-deferred' if len(hits) and hits[0].decorator_list else 'definition-holds'


def calibration_test(tree, selector):
    named, error = sources.parse_test_name(selector)
    if error:
        return 'deferred-selector-grammar'
    if not named.path.endswith('.py') or not all(name.isidentifier() for name in named.names):
        return 'deferred-non-python-selector'
    normalized = PurePosixPath(named.path).as_posix()
    body, problem = input_at(tree, normalized, 'calibrated-test')
    if problem:
        return problem
    return find_definition(body, named.names)


def scan_sdk(blobs):
    texts = dict((file, local(oid)) for file, oid in blobs if oid in meta.presence)
    observed = cache.scan(public_cfg, texts)
    return tuple(observed['rules'].values()), len(observed['errors'])


def scan_snapshot(commit, parents):
    paths, denied_pts = meta.approved_tree(meta.commit_tree(commit))
    counts = Counter()
    state = {}
    def record(family, key, status):
        typed = (family, *key)
        state[typed] = status
        counts[(family, status)] += 1
        observed_references[family].add(typed)
        for parent in parents:
            earlier = states.get(parent, {}).get(typed)
            if earlier is not None and earlier != status:
                transitions[(family, earlier, status)] += 1

    roots = {''}
    roots.update(name.removesuffix('.flowguard/rules.toml') for name in paths if meta.role(name) == 'catalog')
    roots.update(name.removesuffix('pyproject.toml') for name in paths if meta.role(name) == 'python-config')
    for root in sorted(roots):
        catalog_path = root + '.flowguard/rules.toml'
        pyproject = root + 'pyproject.toml'
        configuration = paths.get(pyproject)
        cfg, cfg_problem = {}, ''
        if configuration in meta.presence:
            cfg, cfg_problem = config_data(configuration)
        elif configuration:
            requirements['python-config'].add(configuration)
            absent['python-config'] += 1
            cfg_problem = 'deferred-missing-object'
        if cfg_problem:
            coverage['scope_config_deferred'] += 1
        docs = None if cfg_problem else cfg.get('authority_docs', [])
        oid = paths.get(catalog_path)
        rows = ()
        if oid in meta.presence:
            rows, rejected = rules(oid)
            coverage['invalid_catalog_inputs'] += rejected
        elif oid:
            absent['catalog'] += 1
            requirements['catalog'].add(oid)
        archive = archive_index(paths, root) if oid or any(path.startswith(root + 'tests/intent/') for path in paths) \
            else (lambda rel: root + rel, set())
        directory = root + cfg.get('intent', 'tests/intent').rstrip('/') + '/'
        if not relative(directory.rstrip('/')) or not meta.classification(directory.rstrip('/'))[0]:
            coverage['sdk_roots_deferred'] += 1
            continue
        sdk_files = [(path, oid) for path, oid in paths.items() if path.startswith(directory) and
                     path.endswith('.py') and not PurePosixPath(path).name.startswith('_')]
        if sdk_files:
            for name, file_oid in sdk_files:
                if file_oid not in meta.presence:
                    absent['sdk'] += 1
                    requirements['sdk'].add(file_oid)
            declarations, errors = scan_sdk(sdk_files)
            coverage['sdk_static_input_issues'] += errors
            for item in declarations:
                record('sdk', (root, item['id']), source_status(
                    item.get('source'), False, item.get('quote'), paths, docs, dict(rows), archive))
        for name, source in rows:
            record('catalog', (root, name), source_status(source, True, None, paths, docs, dict(rows), archive))

    for path, oid in paths.items():
        if not path.lower().endswith('.py'):
            continue
        if oid not in meta.presence:
            requirements['python-source'].add(oid)
            absent['python-source'] += 1
            continue
        coverage['python_path_observations_examined'] += 1
        markers, failed = calibration_cases(oid)
        if failed:
            coverage['calibration_tokenizer_issues'] += 1
        for line, selector in sorted(markers):
            all_anchors.add((path, selector))
            record('calibration', (path, selector), calibration_test(paths, selector))
    states[commit] = state
    return counts


def safe_report(counts):
    return {family: {kind: count for (match, kind), count in counts.items() if match == family}
            for family in sorted({key[0] for key in counts})}


def run():
    head_rows = scan_snapshot(meta.head, [])
    head_coverage = coverage.copy()
    if args.history:
        history_rows = Counter()
        coverage.clear()
        for commit, *parents in history:
            history_rows.update(scan_snapshot(commit, parents))
    else:
        history_rows = Counter()
    for store in audit_stores:
        store.close()
    assert 'pytest' not in sys.modules
    with (args.out / 'approved-requirements.json').open('w') as handle:
        # Local transfer allowlist: real object identities only, no source body or name.
        json.dump({key: sorted(value) for key, value in requirements.items()}, handle, indent=2)
    return dict(head=safe_report(head_rows), history_range_commits=len(history), scans_requested='head-and-history' if args.history else 'head',
                history=safe_report(history_rows), transitions={' '.join(key): value for key, value in sorted(transitions.items())},
                absent_path_occurrences=absent, missing_vetted_versions={key: len(value) for key, value in requirements.items()},
                distinct_refs={key: len(refs) for key, refs in observed_references.items()}, coverage=coverage, head_coverage=head_coverage,
                archived_paths_observed=len(provenance_versions),
                archived_paths_with_multiple_versions=sum(len(versions) > 1 for versions in provenance_versions.values()))


if __name__ == '__main__':
    try:
        print(json.dumps(run(), indent=2, sort_keys=True))
    except (ValueError, TypeError, OSError, KeyError, UnicodeError, SyntaxError, AssertionError):
        raise SystemExit('privacy-preserving static census could not be completed') from None
