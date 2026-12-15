"""Isolated static census. Output is restricted to aggregate counts and fixed labels."""
import ast
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import runpy
import stat
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from return_cases import Analyze, YES, UNKNOWN, field, has_type
from flowguard.intent.anchor_syntax import _FOREIGN_HEAD, _agreement
from flowguard.intent.anchors import collect
from flowguard.intent.cache import scan
from flowguard.intent.config import load_config, intent_files
from flowguard.intent.loader import api_aliases, api_call_name
from flowguard.structure import build, store
from flowguard.structure.readers.common import parse, position, text, walk
from flowguard.structure.readers.ecma import COMMENTS, FUNCTIONS, _linked_function
from flowguard.structure.readers.registry import language_for

TS = {'typescript', 'tsx'}


class Refused(Exception):
    """Only fixed, source-independent reason codes can be rendered."""


_protected = None


def write_boundary(event, args):
    """Catch accidental Python writes. The caller supplies a separately isolated read-only tree."""
    if _protected is None:
        return
    def check(path, descriptor=None):
        if not isinstance(path, (str, bytes)):
            return
        location = Path(os.fsdecode(path))
        if descriptor is not None and descriptor >= 0 and not location.is_absolute():
            location = Path('/proc/self/fd') / str(descriptor) / location
        location = location.resolve()
        if not location.is_relative_to(HERE) or location.is_relative_to(_protected):
            raise Refused('write_boundary')
    if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
        check(args[0])
    if event == 'sqlite3.connect' and args[0] != ':memory:':
        check(args[0])
    if event in {'os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.chown', 'os.utime'}:
        check(args[0], args[-1])
    if event == 'os.truncate':
        check(args[0])
    if event == 'os.rename':
        check(args[0], args[2])
        check(args[1], args[3])


@contextmanager
def protect(root):
    global _protected
    _protected = root.resolve()
    try:
        yield
    finally:
        _protected = None


@contextmanager
def quiet():
    # Keep incidental messages from parsers, git, SQLite and Python warnings out of the report.
    with open(os.devnull, 'w') as discard:
        originals = [os.dup(fd) for fd in (1, 2)]
        try:
            for fd in (1, 2):
                os.dup2(discard.fileno(), fd)
            yield
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for fd, saved in zip((1, 2), originals):
                os.dup2(saved, fd)
                os.close(saved)


def check_root(root, *, synthetic):
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise Refused('input_directory')
    root = root.resolve()
    if HERE.is_relative_to(root) or (not synthetic and root.is_relative_to(HERE)):
        raise Refused('input_overlaps_tools')
    if any(key in os.environ for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR')):
        raise Refused('external_git_environment')
    if (root / '.git').is_file() or not (root / '.git').exists() and any(
            (parent / '.git').exists() for parent in root.parents):
        raise Refused('external_git_state')
    os.environ.update(GIT_CEILING_DIRECTORIES=str(root.parent), GIT_OPTIONAL_LOCKS='0',
                      GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                      GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.fsmonitor', GIT_CONFIG_VALUE_0='false')
    def fail(error):
        raise Refused('inventory_access') from error
    # No reads outside an approved copy via a redirected directory, source, config or intent file.
    for parent, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        for name in dirs + files:
            path = Path(parent) / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                if not path.resolve().is_relative_to(root):
                    raise Refused('external_link')
                mode = path.stat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise Refused('special_file')
    cfg = load_config(root)
    if any(not path.resolve().is_relative_to(root) for path in [*cfg.roots, cfg.intent]):
        raise Refused('external_configuration')
    return cfg


def bindings(cfg, index, issues):
    summary = scan(cfg)
    issues['invalid_declarations'] += len(summary['errors'])
    # scan() omits a decorator without a literal id. Check for such omissions without importing user code.
    for path in intent_files(cfg):
        try:
            tree = ast.parse(path.read_bytes())
        except SyntaxError:
            continue  # counted by scan
        aliases = api_aliases(tree)
        recognized = {dec for fn in tree.body if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                      for dec in fn.decorator_list if isinstance(dec, ast.Call) and api_call_name(dec, aliases) == 'rule'}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or api_call_name(call, aliases) != 'rule':
                continue
            identifier = next((k.value for k in call.keywords if k.arg == 'id'), call.args[0] if call.args else None)
            if (call not in recognized or not isinstance(identifier, ast.Constant)
                    or not isinstance(identifier.value, str) or any(k.arg is None for k in call.keywords)):
                issues['unresolved_declaration'] += 1
    result = defaultdict(set)
    checked = 0
    for item in summary['rules'].values():
        if item['kind'] != 'rule':
            continue
        checked += 1
        for name in set(item.get('direct_anchors', ())):
            candidates = index.named(name, 'sensor')
            if not candidates:
                issues['unresolved_binding'] += 1
            for anchor in candidates:
                if language_for(anchor.file) in TS:
                    result[(anchor.file, anchor.line, anchor.target)].add(item['id'])
    return checked, result


def syntax_matches(source, tree):
    real = {}
    functions = {}
    for node in walk(tree.root_node):
        if node.type in FUNCTIONS:
            where = position(node, source)
            functions[(where['line'], where['column'])] = node
        if node.type not in {'comment', 'line_comment'}:
            continue
        marker = _FOREIGN_HEAD.fullmatch(text(node, source))
        if not marker or marker[1] != 'same':
            continue
        if source[node.start_byte - node.start_point.column:node.start_byte].strip():
            continue
        _, name, _ = _agreement('same', marker[2], foreign=True)
        target = node.next_named_sibling
        while target and target.type in COMMENTS:
            target = target.next_named_sibling
        fn = _linked_function(target) if target and node.parent.type in {
            'program', 'statement_block', 'class_body', 'object', 'switch_case', 'switch_default'} else None
        real[node.start_point.row + 1] = (name.strip(), fn)
    return real, functions


def marked_file(graph, rel, data, indexed, bound, counters, issues):
    source, tree = parse(data, language_for(rel))
    if tree.root_node.has_error:
        issues['parse_error_files'] += 1
        return {}
    comments, functions = syntax_matches(source, tree)
    counters['actual_comment_lines'] += len(comments)
    by_line = {anchor.line: anchor for anchor in indexed}
    issues['unindexed_or_invalid_comment'] += len(comments.keys() - by_line.keys())
    mapped = {row['id']: row for row in graph.nodes(file=rel) if row['kind'] in {'function', 'method'}}
    raw = {ident: store.unpack(blob) for ident, blob in graph.con.execute(
        "SELECT id,raw FROM node WHERE file=? AND kind IN ('function','method')", (rel,)) if blob}
    valid = {}
    for anchor in indexed:
        ident = anchor.target
        if anchor.line not in comments:
            counters['discarded_noncomment_index_rows'] += 1
            continue
        name, direct = comments[anchor.line]
        row = mapped.get(ident)
        fn = functions.get((row['line'], row.get('column'))) if row else None
        overload_lines = {entry['line'] for entry in raw.get(ident, {}).get('overload_of', ())}
        signature = (direct is not None and direct.type in {'function_signature', 'method_signature'}
                     and direct.start_point.row + 1 in overload_lines)
        if (not row or not fn or not field(fn, 'body') or direct is None or name != anchor.name
                or not (fn.id == direct.id or signature)):
            issues['ambiguous_or_unlocated_mark'] += 1
            continue
        counters['validated_mark_lines'] += 1
        if ident in valid:
            valid[ident]['rules'].update(bound[(rel, anchor.line, ident)])
            continue
        declared = has_type(field(fn, 'return_type'), 'undefined') or any(
            n.start_point.row + 1 in overload_lines and n.type in {'function_signature', 'method_signature'}
            and has_type(field(n, 'return_type'), 'undefined') for n in functions.values())
        async_fn = any(n.type == 'async' for n in fn.children)
        generator = 'generator' in fn.type or any(n.type == '*' for n in fn.children)
        valid[ident] = dict(test=anchor.source_role == 'test', rules=set(bound[(rel, anchor.line, ident)]),
                            declared=declared, async_fn=async_fn, generator=generator,
                            class_method=raw.get(ident, {}).get('holder_kind') == 'class',
                            outcomes=set() if async_fn or generator else Analyze(source, fn).run())
    return valid


def totals(targets, counters, issues, *, mapped_files, indexed, rules):
    active = [item for item in targets.values() if not item['test'] or item['rules']]
    sync = [item for item in active if not (item['async_fn'] or item['generator'])]
    witnessed = [item for item in sync if item['outcomes'] & YES]
    declared = [item for item in sync if item['declared']]
    union = [item for item in sync if item['declared'] or item['outcomes'] & YES]
    unknown = [item for item in sync if UNKNOWN in item['outcomes']]
    unresolved = [item for item in unknown if not item['declared'] and not item['outcomes'] & YES]
    no_hit = len(sync) - len(union) - len(unresolved)
    issues = {k: v for k, v in sorted(issues.items()) if v}
    state = ('static_hit' if union else 'inconclusive' if issues or unresolved or not mapped_files
             else 'no_static_hit')
    counts = {
        'typescript_files': mapped_files, 'intent_rule_declarations': rules,
        'indexed_mark_lines': indexed, 'actual_comment_lines': counters['actual_comment_lines'],
        'discarded_noncomment_index_rows': counters['discarded_noncomment_index_rows'],
        'validated_mark_lines': counters['validated_mark_lines'],
        'distinct_marked': len(targets), 'production_marked': sum(not t['test'] for t in targets.values()),
        'rule_bound': sum(bool(t['rules']) for t in active),
        'rule_target_pairs': sum(len(t['rules']) for t in active),
        'production_and_bound': sum(bool(t['rules']) and not t['test'] for t in active),
        'test_only_unbound_excluded': len(targets) - len(active),
        'target_union': len(active), 'async_functions': sum(t['async_fn'] for t in active),
        'generators': sum(t['generator'] for t in active), 'synchronous': len(sync),
        'sync_class_members_not_wrapped': sum(t['class_method'] for t in sync),
        'declared_undefined': len(declared), 'return_path': len(witnessed),
        'both_declared_and_return_path': len(witnessed) + len(declared) - len(union),
        'static_positive_union': len(union), 'without_static_hit': no_hit,
        'unknown_only': len(unresolved), 'unknown_including_partial': len(unknown),
    }
    if counts['target_union'] != counts['production_marked'] + counts['rule_bound'] - counts['production_and_bound']:
        raise Refused('count_invariant')
    return {'status': state, 'static_only': True, 'counts': counts, 'scope_issues': issues,
            'evidence_by_function': dict(sorted(Counter(
                reason for t in witnessed for reason in t['outcomes'] & YES).items()))}


def census(root, *, synthetic=False):
    with protect(root):
        return _census(root, synthetic=synthetic)


def _census(root, *, synthetic):
    cfg = check_root(root, synthetic=synthetic)
    issues, counters, targets = Counter(), Counter(), {}
    with tempfile.TemporaryDirectory(prefix='isolated-map-', dir=HERE) as scratch, closing(
            build(cfg.root, roots=cfg.roots, store_path=Path(scratch) / 'probe.sqlite', workers=1)) as graph:
        index = collect(graph)
        rules, bound = bindings(cfg, index, issues)
        by_file = defaultdict(list)
        for anchor in index.entries:
            if anchor.kind == 'sensor' and language_for(anchor.file) in TS:
                by_file[anchor.file].append(anchor)
        mapped_files = 0
        for rel, error in graph.con.execute('SELECT path,parse_error FROM file ORDER BY path'):
            if language_for(rel) not in TS:
                continue
            mapped_files += 1
            if error:
                issues['parse_error_files'] += 1
                continue
            data = (cfg.root / rel).read_bytes()
            if rel not in by_file and b'flowguard:' not in data:
                continue
            result = marked_file(graph, rel, data, by_file.get(rel, ()), bound, counters, issues)
            for ident, info in result.items():
                targets[(rel, ident)] = info
        count = sum(len(group) for group in by_file.values())
        return totals(targets, counters, issues, mapped_files=mapped_files, indexed=count, rules=rules)


def main(argv):
    # No positional defaults. Keep all source-dependent strings and exceptions off stdout/stderr.
    sys.addaudithook(write_boundary)
    with quiet():
        try:
            if argv == ['--self-test']:
                result = runpy.run_path(str(HERE / 'synthetic.py'))['verify'](census, HERE)
            elif len(argv) == 2 and argv[0] == '--root':
                result = census(Path(argv[1]))
            else:
                raise Refused('expected_self_test_or_root')
        except Refused as problem:
            result = {'status': 'refused', 'reason': str(problem)}
        except Exception:
            result = {'status': 'inconclusive', 'reason': 'analysis_failed'}
    print(json.dumps(result, sort_keys=True))
    return 2 if 'reason' in result else 1 if result['status'] in {'inconclusive', 'synthetic_failed'} else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
