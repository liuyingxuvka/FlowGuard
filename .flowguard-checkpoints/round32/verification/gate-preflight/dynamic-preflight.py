"""Draft evidence comparator for the dynamic and reviewed round-32 weight gates."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sys


REFERENCE = '1978ef770b86001ab427941ea8888c304fefbe3d'
SETUP = {'AGENTS.md', 'pyproject.toml', 'conftest.py', '.flowguard/pytest-enabled',
         'tests/test_flowguard_intent.py', '.flowguard/ci.yml'}
ALLOWANCES = {'known_ageing': 40, 'a2_expired_counts': 30}
NOTE = b'; no project tests run'
BRIEFS = ('brief_fresh', 'brief_pemel')
CLEAN = ('clean_fresh', 'clean_demo', 'clean_pemel')
RUNS = ('init', *BRIEFS, *CLEAN, 'dirty_demo')
TITLE = re.compile(rb'^FlowGuard \d+\.\d+ \([^\n]*\): (\d+) red(?=[,;]|$)')


def need(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    found = {}
    for key, value in pairs:
        need(key not in found, f'duplicate JSON key {key!r}')
        found[key] = value
    return found


def unpack(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique)


def strings(values):
    need(isinstance(values, list) and all(isinstance(value, str) and value for value in values),
         'expected a list of nonempty strings')
    need(len(values) == len(set(values)), 'list contains duplicate identities')
    return values


def integer(value):
    need(type(value) is int and value >= 0, 'expected a nonnegative integer')
    return value


def hexdigest(value, length):
    need(isinstance(value, str) and re.fullmatch(f'[0-9a-f]{{{length}}}', value), 'invalid digest')
    return value


def relative_path(value):
    path = PurePosixPath(value)
    need(path.parts and not path.is_absolute() and '..' not in path.parts and '\\' not in value
         and ':' not in value and path.as_posix() == value, 'invalid evidence-relative path')
    return path


def raw(root, reference):
    path = (root / relative_path(reference['path'])).resolve()
    need(path.is_relative_to(root) and path.is_file(), 'evidence file is absent or outside its bundle')
    data = path.read_bytes()
    need(sha256(data).hexdigest() == hexdigest(reference['sha256'], 64), 'evidence digest mismatch')
    return data


def interpreter_minor(interp):
    for field in ('implementation', 'version', 'platform'):
        need(isinstance(interp[field], str) and interp[field], f'missing interpreter {field}')
    for field in ('binary_sha256', 'ordinary_dependencies_sha256'):
        hexdigest(interp[field], 64)
    version = re.match(r'^(\d+\.\d+)(?:\.|$)', interp['version'])
    need(version is not None, 'interpreter version must identify its Python minor')
    return version[1]


def provenance(decl_root, declaration, evidence):
    need(evidence['declaration_sha256'] == declaration['sha256'], 'evidence has another declaration')
    need(declaration['reference'] == REFERENCE and declaration['candidate'] != REFERENCE, 'source pin mismatch')
    hexdigest(declaration['candidate'], 40)
    interp = declaration['interpreter']
    minor = interpreter_minor(interp)
    for role, version in (('reference', '7.0.0'), ('candidate', declaration['candidate_version'])):
        arm = evidence['arms'][role]
        need(isinstance(version, str) and version and arm['version'] == version, f'{role} version mismatch')
        need(arm['committed_source'] == declaration[role] and arm['source_clean'] is True, f'{role} source mismatch')
        observed = arm['interpreter']
        fixed = ('implementation', 'platform', 'ordinary_dependencies_sha256')
        need(interpreter_minor(observed) == minor and all(observed[field] == interp[field] for field in fixed),
             f'{role} Python minor or fixed interpreter inputs differ')
        if role == 'reference':
            need(observed == interp, 'reference interpreter does not match its declaration')
    for name in RUNS:
        plan = declaration['runs'][name]
        fixture = plan['fixture']
        hexdigest(fixture['commit'], 40)
        hexdigest(fixture['contents_sha256'], 64)
        if name in ('brief_pemel', 'clean_pemel'):
            origin = hexdigest(fixture['origin_commit'], 40)
            basis = plan['project_basis']
            if basis['kind'] == 'historical':
                need(origin.startswith('dd5966b4'), 'historical project pin must match dd5966b4')
            else:
                need(basis['kind'] == 'authorized-replacement' and basis['reason'].strip()
                     and raw(decl_root, basis['authorization']).strip(), 'replacement project basis needs authorization')
        argv = plan['argv']
        need(isinstance(argv, list) and argv and all(isinstance(x, str) and x for x in argv), 'missing argv')
        for role in ('reference', 'candidate'):
            record = evidence['arms'][role]['runs'][name]
            need(record['fixture'] == fixture and record['argv'] == argv, f'{role} {name} fixture/argv mismatch')
            integer(record['exit'])
    candidate = evidence['arms']['candidate']['interpreter']
    return {'python_minor': minor, 'differences': {field: dict(reference=interp[field], candidate=candidate[field])
            for field in ('version', 'binary_sha256') if interp[field] != candidate[field]}}


def snapshot(root, ref):
    data = unpack(raw(root, ref))
    for image in (data['before'], data['after']):
        need(isinstance(image, dict), 'snapshot must be a path map')
        for name, entry in image.items():
            relative_path(name)
            if entry['kind'] == 'file':
                integer(entry['bytes'])
                hexdigest(entry['sha256'], 64)
            elif entry['kind'] == 'link':
                need(isinstance(entry['target'], str), 'link without target')
            else:
                need(entry['kind'] == 'directory', 'unknown snapshot path kind')
    return data['before'], data['after']


def compare_init(root, decl, ref, cand):
    def inspect(run):
        before, after = snapshot(root, run['checkout'])
        git_before, git_after = snapshot(root, run['git'])
        outside_before, outside_after = snapshot(root, run['outside'])
        raw(root, run['raw_output'])
        need(git_before.get('HEAD', {}).get('kind') == 'file' and outside_before,
             'missing Git or outside initialization snapshot')
        changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
        need(all(image['AGENTS.md']['kind'] == 'file' for image in (before, after)), 'missing AGENTS.md bytes')
        growth = after['AGENTS.md']['bytes'] - before['AGENTS.md']['bytes']
        setup = changed & SETUP
        other = {name: after[name]['kind'] if name not in before else 'prior path changed'
                 for name in changed - SETUP}
        live_setup = all(after.get(name, {}).get('kind') == 'file' for name in setup)
        isolated = git_before == git_after and outside_before == outside_after and live_setup
        return before, setup, other, growth, isolated

    plan = decl['runs']['init']
    disposable = plan['disposable_additions']
    need(isinstance(disposable, dict), 'GW4 requires an explicit disposable-path convention')
    for name, kind in disposable.items():
        relative_path(name)
        allowed = (name.startswith('.flowguard/cache/') and kind in ('file', 'directory')
                   or name in {'.flowguard', '.flowguard/cache', 'tests/intent'} and kind == 'directory')
        need(allowed, 'invalid GW4 disposable path')
    old, new = inspect(ref), inspect(cand)
    need(old[0] == new[0], 'GW4 initial checkout snapshots differ')
    need(ref['exit'] == 0 and old[1] == SETUP and old[4] and old[2] == disposable, 'unusable GW4 reference')
    passed = cand['exit'] == 0 and new[4] and new[2].items() <= old[2].items() and new[3] <= 2042
    return passed, {'setup_paths': sorted(new[1]), 'other_changes': len(new[2]),
                    'agents_growth': {'reference': old[3], 'candidate': new[3]}}


def extent(value, size):
    start, end = map(integer, value)
    need(start < end <= size, 'invalid capture span')
    return start, end


def measure(root, plan, record, config):
    full = raw(root, record['raw_output'])
    if plan['extraction'] == 'whole':
        need('span' not in record, 'whole-output convention does not accept a slice')
        fragment = full
    else:
        need(plan['extraction'] == 'line-span', 'unknown extraction convention')
        start, end = extent(record['span'], len(full))
        need((not start or full[start - 1:start] == b'\n') and (end == len(full) or full[end - 1:end] == b'\n'),
             'report slice must use line boundaries')
        fragment = full[start:end]
    measured = fragment.replace(b'\r\n', b'\n') if config['newlines'] == 'crlf-to-lf' else fragment
    need(measured and b'\r' not in measured, 'empty report or undeclared newline style')
    measured.decode('utf-8')
    if config['terminal_lf'] == 'exclude-one':
        measured = measured.removesuffix(b'\n')
    lines = measured.count(b'\n') + int(bool(measured) and not measured.endswith(b'\n'))
    return measured, {'raw_capture_bytes': len(full), 'raw_slice_bytes': len(fragment), 'bytes': len(measured),
                      'lines': lines}


def new_facts(patterns, pair, records):
    rows = []
    groups = tuple(ALLOWANCES)
    for report, record in zip(pair, records, strict=True):
        offsets = record['allow_spans']
        need(offsets.keys() == ALLOWANCES.keys(), 'GW5 requires both named allowance groups')
        used = []
        counts = {}
        for group in groups:
            matches = []
            for span in offsets[group]:
                start, stop = extent(span, len(report))
                need(not any(start < b and a < stop for a, b in used), 'overlapping brief allowance spans')
                used.append((start, stop))
                found = report[start:stop]
                need(patterns[group].fullmatch(found), f'{group} span does not match the declared phrase')
                matches.append(found)
            counts[group] = Counter(matches)
        rows.append(counts)
    before, after = rows
    return {group: sum(len(text) * count for text, count in (after[group] - before[group]).items())
            for group in groups}


def red_count(text):
    found = TITLE.match(text)
    need(found is not None, 'missing recognizable FlowGuard end-block title')
    return int(found[1])


def cli_counts(inventory):
    commands = strings(inventory['command_names'])
    need(commands, 'empty CLI inventory')
    operations = [(row['scope'], row['name']) for row in inventory['operations']]
    need(len(set(operations)) == len(operations) and all(scope in commands and isinstance(name, str) and name
         for scope, name in operations),
         'invalid CLI operation inventory')
    tabs = [set()] * 4
    for pos, group in enumerate(('visible_options', 'manually_parsed_public_options',
                                 'compatibility_only_options', 'refusal_only_options')):
        valid = {''} | set(commands) | {f'{scope} {name}' for scope, name in operations}
        rows = [(row['scope'], row['spelling']) for row in inventory[group]]
        need(len(set(rows)) == len(rows) and all(scope in valid
             and re.fullmatch(r'--[a-zA-Z0-9][a-zA-Z0-9-]*|-[a-zA-Z0-9]', spelling)
             and spelling not in ('-h', '--help') for scope, spelling in rows),
             'invalid CLI options')
        need(not set(rows) & set().union(*tabs[:pos]), 'CLI option classification overlaps')
        tabs[pos] = set(rows)
    visible, manual, compatibility, _ = tabs
    public = visible | manual
    accepted = public | compatibility
    result = {'commands': len(commands), 'operations': len(operations)}
    for label, options in (('visible', visible), ('public', public), ('accepted', accepted)):
        result[f'{label}-distinct'] = len({spelling for _, spelling in options})
        result[f'{label}-scoped'] = len(options)
    return result


def form_counts(inventory):
    ids = []
    for key in ('forms', 'within_form_controls', 'read_only_or_out_of_scope'):
        rows = inventory[key]
        names = strings([row['id'] for row in rows])
        need(all(isinstance(row[field], str) and (row[field] or key == 'read_only_or_out_of_scope' and field == 'evidence')
                 for row in rows for field in ('syntax', 'owner', 'evidence')), 'incomplete form inventory row')
        need(not set(ids) & set(names), 'overlapping form identities')
        ids.extend(names)
    forms = len(inventory['forms'])
    need(forms > 0, 'empty curatable form inventory')
    return {'forms-only': forms, 'forms-and-controls': forms + len(inventory['within_form_controls']),
            'excluded': len(inventory['read_only_or_out_of_scope'])}


def gates(decl_root, root, declaration, evidence):
    pairing = provenance(decl_root, declaration, evidence)
    for key in ('workflow', 'cli', 'forms', 'brief_spans'):
        need(raw(decl_root, declaration['review'][key]).strip(), f'missing reviewed {key} convention')
    need(declaration['form_convention'].strip(), 'missing saved-form counting convention')
    scope = declaration['output']
    need(scope['newlines'] in ('lf', 'crlf-to-lf') and scope['terminal_lf'] in ('include', 'exclude-one'),
         'missing explicit output byte convention')
    need(declaration['brief_facts'].keys() == ALLOWANCES.keys(), 'missing brief allowance convention')
    patterns = {key: re.compile(value.encode('utf-8')) for key, value in declaration['brief_facts'].items()}
    for key, pattern in patterns.items():
        need(pattern.pattern and pattern.fullmatch(b'') is None, f'empty {key} phrase convention')

    rows = []
    before, after = [evidence['arms'][name] for name in ('reference', 'candidate')]
    for arm in (before, after):
        need(arm['reviewed_complete'] is True, 'manual inventories require completeness review')
    workflows = [unpack(raw(root, arm['workflow'])) for arm in (before, after)]
    for review, arm in zip(workflows, (before, after), strict=True):
        need(review['source'] == arm['committed_source'] and strings(review['sources']), 'missing reviewed instruction sources')
    required = [strings(review['required_per_task']) for review in workflows]
    rows.append(('GW3', required[1] == ['new-task'], {'reference': required[0], 'candidate': required[1]}))
    old, new = before['runs'], after['runs']
    rows.append(('GW4', *compare_init(root, declaration, old['init'], new['init'])))

    for name in (*BRIEFS, *CLEAN, 'dirty_demo'):
        plan = declaration['runs'][name]
        need(plan['method'].strip(), f'missing extraction rationale for {name}')
        records = (old[name], new[name])
        measured, sizes = zip(*(measure(root, plan, run, scope) for run in records), strict=True)
        details = dict(zip(('reference', 'candidate'), sizes, strict=True))
        if name in ('brief_pemel', 'clean_pemel'):
            details['project_basis'] = {'kind': plan['project_basis']['kind'],
                                        'origin_commit': plan['fixture']['origin_commit'],
                                        'historical_referenced_prefix': 'dd5966b4'}
        a, b = sizes
        if name in BRIEFS:
            need(records[0]['exit'] == 0 and all(re.match(rb'^FlowGuard \d+\.\d+ brief', text)
                 for text in measured), 'unusable brief measurement')
            added = new_facts(patterns, measured, records) if name == 'brief_pemel' else {}
            cap = 196 if name == 'brief_fresh' else 1226
            details.update(base_bytes=cap, printed_allowance_bytes=added)
            within = all(size <= ALLOWANCES[group] for group, size in added.items())
            passed = records[1]['exit'] == 0 and within and b['lines'] <= 8 and b['bytes'] <= cap + sum(added.values())
            rows.append((f'GW5/{name}', passed, details))
        elif name in CLEAN:
            need(records[0]['exit'] == 0 and red_count(measured[0]) == 0, 'unusable clean reference block')
            allow = plan['allow_no_project_tests']
            need(type(allow) is bool, 'missing explicit GW6 note applicability')
            title_a, title_b = [text.splitlines()[0] for text in measured]
            has_note = re.compile(re.escape(NOTE) + rb'(?=;|$)').search
            extra = len(NOTE) if allow and not has_note(title_a) and has_note(title_b) else 0
            details['added_note_allowance_bytes'] = extra
            passed = (records[1]['exit'] == 0 and red_count(measured[1]) == 0
                      and b['lines'] <= a['lines'] and b['bytes'] <= a['bytes'] + extra)
            rows.append((f'GW6/{name}', passed, details))
        else:
            for run in records:
                integer(run['native_exit'])
                integer(run['guard_exit'])
            need(records[0]['exit'] == records[0]['native_exit'] == 0 and records[0]['guard_exit'] == 1
                 and red_count(measured[0]) >= 2, 'unusable dirty demo reference')
            lines = measured[1].splitlines()
            counts = Counter(match[1] for line in lines if (match := re.match(rb'^red: (ledger|same)\b', line)))
            passed = (records[1]['exit'] == records[1]['native_exit'] == 0 and records[1]['guard_exit'] == 1
                      and red_count(measured[1]) == 2 and b['lines'] <= 3 and counts == {b'ledger': 1, b'same': 1}
                      and not any(line.startswith(b'tests:') for line in lines))
            rows.append(('GW7', passed, details))

    for key, count in (('cli', cli_counts), ('forms', form_counts)):
        data = []
        for arm in (before, after):
            inventory = unpack(raw(root, arm[key]))
            need(inventory['source'] == arm['committed_source'], f'{key} inventory has another source')
            data.append(count(inventory))
        base, candidate = data
        if key == 'cli':
            basis = declaration['cli_option_count']
            need(basis in candidate.keys() - {'commands', 'operations'}, 'unknown CLI option counting convention')
            rows.append(('GW8', candidate['commands'] <= 8 and candidate['operations'] <= 6 and candidate[basis] <= 19,
                         {'option_basis': basis, 'reference': base, 'candidate': candidate}))
        else:
            basis = declaration['form_count']
            need(basis in candidate.keys() - {'excluded'}, 'unknown form-count convention')
            rows.append(('GW10', candidate[basis] <= 58, {'form_basis': basis, 'reference': base, 'candidate': candidate}))
    return pairing, rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('declaration', type=Path)
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args(argv)
    try:
        declared = args.declaration.read_bytes()
        evidence = unpack(args.evidence.read_bytes())
        pairing, rows = gates(args.declaration.resolve().parent, args.evidence.resolve().parent,
                              dict(unpack(declared), sha256=sha256(declared).hexdigest()), evidence)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, re.error) as error:
        print(f'draft dynamic preflight: missing or malformed evidence ({type(error).__name__}): {error}', file=sys.stderr)
        return 2
    print('PAIRING', json.dumps(pairing, sort_keys=True))
    for gate, passed, details in rows:
        print(gate, 'PASS' if passed else 'FAIL', json.dumps(details, sort_keys=True))
    print('GW12 REPORT', json.dumps(evidence.get('report_only', 'not supplied'), sort_keys=True))
    print('Draft dynamic and reviewed gates only. No release verdict.')
    return int(any(not passed for _, passed, _ in rows))


if __name__ == '__main__':
    sys.exit(main())
