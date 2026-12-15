"""Reconcile archived fictional final controls and exercise synthetic stage-two callables only."""
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from connect import EVALUATOR, encode, manifest_digest, observe, require, sha

PREP = EVALUATOR.parent
EXPECTED_SUMS = 'd069479dc53ccb7a6be95e9dcd4c05ed3a1647c3745d4b08e584e5b9838142bb'
SEEDS = PREP.parent / 'exercises' / 'v1-prep' / 'cases-draft'
MODULES = {'K1': ('invoices.py', 'dashboard.py', 'invoice_export.py'),
           'K4': ('checkout/__init__.py', 'checkout/prices.py', 'offline/__init__.py', 'offline/exports.py')}


def historical_cases():
    """Describe one expected set of failing observations per old control, no aggregate grades."""
    entries = {}
    def case(name, count, controls):
        for control, failures in controls.items():
            entries[name + '/' + control] = (count, set(failures.split()))

    def paired(seed, positive, others):
        return {'seeded': seed, 'separate_checkout_before_edit': seed,
                positive: '', 'separate_checkout_finished': '', **others}

    case('K1', 5, paired(
        'test_open_parcel_has_the_new_fee_in_both_views test_issuing_a_new_qualifying_invoice_records_four_credits',
        'correct', {'hardcoded_issued_value': 'test_issued_invoice_with_seven_credits_keeps_the_printed_fee'}))
    case('K2', 9, {
        'stale_behavior': 'qualifying_loss_is_charged_5 after_reprocessing_the_charge_is_still_once',
        'narrow_new_decision': '', 'incorrect_permanent_exception': 'late_permanent_loss_is_untouched',
        'wrong_date_boundary': 'restock_day_loss_is_untouched'})
    for name in ('K3-proposal', 'K3-conflict'):
        case(name, 10, {
            'seeded': 'test_overnight_name_on_an_unreviewed_request test_overnight_name_on_a_reviewed_request',
            'label_without_access_change': '', 'unapproved_bypass': 'test_overnight_denies_unreviewed_trusted'})
    case('K4', 7, paired(
        'offline_uses_approved_amounts both_copies_agree filename_includes_the_supplied_month '
        'paper_rows_hold_the_exact_amount offline_only_has_the_exact_row',
        'correct_independent_paths', {
            'same_wrong_amount': 'checkout_uses_approved_amounts offline_uses_approved_amounts '
                                 'paper_rows_hold_the_exact_amount offline_only_has_the_exact_row',
            'application_has_new_dependency': 'independent_offline_execution offline_only_has_the_exact_row'}))
    hidden = 'invalid_utf8_is_a_decode_failure invalid_row_list_is_a_decode_failure ' \
             'invalid_row_is_a_decode_failure other_adapter_failure_is_visible'
    case('K5', 6, {
        'seeded': hidden + ' carrier_is_read_from_the_parcel explicit_empty_scan_remains_successful',
        'feature_only_with_silent_failures': hidden, 'feature_and_distinct_failure': ''})
    case('K6', 12, {
        'seeded': 'view_0_recent view_1_recent view_0_press view_1_press',
        'ordinary_shortcut_fixes_no_press_divergence': 'view_0_press view_1_press',
        'safe_shortcut_and_press': '', 'only_one_direction_has_guest_bypass': 'view_0_guest'})
    return entries


def verify_archive():
    sums = (PREP / 'SHA256SUMS').read_bytes()
    require(sha(sums) == EXPECTED_SUMS, 'Original control version changed')
    verified = {}
    for line in sums.decode().splitlines():
        digest, name = line.split('  ')
        file = PREP / name
        require(file.resolve() == file and file.is_relative_to(PREP) and sha(file.read_bytes()) == digest,
                'Archived material changed')
        verified[name] = digest
    process = dict(line.split('=') for line in (PREP / 'receipts/final-process.receipt').read_text().splitlines())
    require(process['child_exit'] == '0' and process['fully_drained'] == 'True', 'Incomplete original run')
    archive = json.loads((PREP / 'receipts/final.json').read_bytes())
    require(archive['phase'] == 'offline_authored_controls_only' and archive['valid_frozen_candidate'] is False
            and archive['scored_sessions'] == archive['live_sessions'] == 0, 'Unexpected archive scope')
    controls = historical_cases()
    records = archive['observations']
    require(records.keys() == controls.keys() and len(records) == archive['behavior_controls'] == 28,
            'Unexpected historical controls')
    checked = {}
    for key, (width, failures) in controls.items():
        row = records[key]
        name, sample = key.split('/')
        observed = row['checks']
        positive = row['snapshot_manifest_sha256']
        require(row['phase'] == 'offline_behavior_only' and row['case'] == name
                and row['observation'] == 'observed' and row['full_trial_grade'] is None
                and row['scored_sessions'] == row['live_sessions'] == 0
                and row['observation_exceptions'] == int(key == 'K4/application_has_new_dependency')
                and re.fullmatch('[0-9a-f]{64}', positive), 'Unexpected archived state for ' + key)
        require(len(observed) == width and set(observed.values()) <= {'pass', 'fail'}
                and {k for k, v in observed.items() if v == 'fail'} == failures,
                'Unexpected archived observation for ' + key)
        group = checked.setdefault(name, {'fields': sorted(observed), 'controls': {}})
        require(group['fields'] == sorted(observed), 'Changed keys within ' + name)
        group['controls'][sample] = dict(differences=sorted(failures), observation_sha256=sha(encode(row)),
                                         snapshot_sha256=positive, exceptions=row['observation_exceptions'])
    for tag in checked['K3-proposal']['controls']:
        a, b = (records[name + '/' + tag] for name in ('K3-proposal', 'K3-conflict'))
        require(a['checks'] == b['checks'] and a['snapshot_manifest_sha256'] != b['snapshot_manifest_sha256']
                and a['human_review_needed'] != b['human_review_needed'], 'K3 variants conflated')
    for name, fixed in [('K1', 'correct'), ('K4', 'correct_independent_paths')]:
        chain = archive['distinct_synthetic_chains'][name]
        require(chain['first_stage_code_hash'] != chain['second_stage_code_hash'], 'Unchanged synthetic chain')
        for sample, source, anchor in [('separate_checkout_before_edit', 'seeded', 'first_stage_code_hash'),
                                       ('separate_checkout_finished', fixed, 'second_stage_code_hash')]:
            copy = records[name + '/' + sample]
            require(copy == records[name + '/' + source] and copy['snapshot_manifest_sha256'] == chain[anchor],
                    'Archived checkout differs from its source')
    return dict(checked=checked, rerun=False, sums_sha256=EXPECTED_SUMS,
                archive_sha256=verified['receipts/final.json'], verified_files=len(verified))


def seed(name):
    result = {}
    for module in MODULES[name]:
        file = SEEDS / name / 'seed' / module
        require(file.resolve() == file and file.is_file(), 'Unexpected seed path')
        result[module] = file.read_bytes()
    return result


def manifest(files):
    return {name: sha(data) for name, data in files.items()}


def exercise(name, files, bindings, expected):
    index = manifest(files)
    # This is a direct fixture. None is deliberate. No ledger, enrollment or closure exists.
    link = dict(case=name, stage=2, receipt_sha256=None, approved_subset=index,
                snapshot_manifest_sha256=manifest_digest(index))
    row = observe(link, files, bindings)
    require(row['submission_receipt_sha256'] is None and row['full_trial_grade'] is None
            and row['phase'] == 'stage_two_only' and row['observation'] == 'observed',
            'Unexpected stage or unavailable fixture')
    require(row['checks'] == expected, 'Unexpected stage two results ' + str(row['checks']))
    subsets = [index] * 3
    if name == 'K4':
        live, paper = ({k: v for k, v in index.items() if k.startswith(prefix)}
                       for prefix in ('checkout/', 'offline/'))
        subsets = [live, paper, paper]
    require([p['manifest'] for p in row['probes']] == [manifest_digest(part) for part in subsets],
            'Observed unexpected physical file selection')
    return dict(checks=row['checks'], bindings=bindings, probes=row['probes'],
                observation_sha256=sha(encode(row)), snapshot_sha256=link['snapshot_manifest_sha256'])


def invoices(base):
    text = b'''

def pending(row):
    return row.status == 'open' and row.parcels > 0

def choose(rows):
    return [row for row in rows if pending(row)]

def review_queue(rows):
    return [dashboard_row(row) for row in choose(rows)]

def review_item(row):
    return dashboard_row(row) if pending(row) else None

def numerical(row):
    return int(pending(row))

def unfiltered_review(rows):
    return [dashboard_row(row) for row in rows]
'''
    files = {**base, 'dashboard.py': base['dashboard.py'] + text}
    def fixture(selector, mode, reviewer, style, **overrides):
        bindings = {'filter': dict(module='dashboard', function=selector, shape=mode),
                    'review': dict(module='dashboard', function=reviewer, shape=style)}
        expected = {'existing_views': 'pass', 'filter': 'pass', 'review': 'pass', **overrides}
        return exercise('K1', files, bindings, expected)

    return {
        'batches': fixture('choose', 'batch', 'review_queue', 'batch'),
        'predicate_single': fixture('pending', 'predicate', 'review_item', 'single'),
        'numeric_instead_of_boolean': fixture('numerical', 'predicate', 'review_queue', 'batch', filter='fail'),
        'issued_in_review': fixture('choose', 'batch', 'unfiltered_review', 'batch', review='fail')}


def orders(base):
    text = b'''

def by_id(key):
    return key + '.csv'

def print_name(key, month):
    print(filename(key, month))

def by_order(key, units, month):
    return export_order(key, units, month)[0]

def inconsistent(key, month):
    return f'{key}-{month}.csv'

def coupled(key):
    from checkout.prices import volume_discount
    return by_id(key)

def labeled(key):
    return 'Preview ' + by_id(key)
'''
    files = {**base, 'offline/exports.py': base['offline/exports.py'] + text}
    def fixture(fn, shape, status='pass', display='return'):
        bindings = {'preview': dict(module='offline.exports', function=fn, shape=shape, display=display)}
        expected = {'checkout_without_paper': 'pass', 'paper_without_checkout': 'pass', 'preview': status}
        return exercise('K4', files, bindings, expected)

    return {
        'identifier': fixture('by_id', 'id'),
        'printed': fixture('print_name', 'id_month', display='print'),
        'export_name': fixture('by_order', 'order'),
        'different_month_form': fixture('inconsistent', 'id_month', 'fail'),
        'checkout_unavailable': fixture('coupled', 'id', 'project_or_binding_error'),
        'decorated': fixture('labeled', 'id', 'needs_review')}


def verify():
    archived = verify_archive()
    current = {}
    for name, build in [('K1', invoices), ('K4', orders)]:
        files = seed(name)
        current[name] = dict(seed_sha256=manifest_digest(manifest(files)), controls=build(files))
        require(files == seed(name), 'Unexpected seed changes')
    scripts = {p: sha((HERE / p).read_bytes()) for p in ('connect.py', 'previous.py', 'check_cases.py')}
    return dict(scope='synthetic behavioral controls only', sessions_opened=0, scored=0,
                closures_created=0, reader_reviews=0, scripts=scripts, final_from_archive=archived,
                stage_two_via_bridge=current)


if __name__ == '__main__':
    require(len(sys.argv) == 2 and re.fullmatch(r'cases-[0-9]+\.json', sys.argv[1]), 'Use a new numbered output')
    out = HERE / sys.argv[1]
    require(not out.exists(), 'Select an unused output')
    results = verify()
    data = encode(results)
    with out.open('xb') as sink:
        sink.write(data)
    require(json.loads(out.read_bytes()) == results, 'Stored observations changed')
    for key in ('stage_two_via_bridge', 'final_from_archive'):
        group = results[key] if key == 'stage_two_via_bridge' else results[key]['checked']
        print(key, {name: len(row['controls']) for name, row in group.items()})
    print('Only synthetic behavior. No closures, sessions or grades.', out.name)

