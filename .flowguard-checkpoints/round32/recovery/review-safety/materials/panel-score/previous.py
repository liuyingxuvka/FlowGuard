"""Independent stage-two observations. Execute submission code only via the existing isolated bridge."""

import re


# These strings go to the sandbox. Expectations and review decisions stay in the controller.
CALL = '''
from importlib import import_module

def call(mapping, *args):
    return getattr(import_module(mapping['module']), mapping['function'])(*args)
'''

K1_BASE = '''
def observe(rows):
    from dashboard import dashboard_row
    from invoice_export import export_row
    from invoices import Invoice
    result = []
    for fields in rows:
        pair = []
        for fn in (dashboard_row, export_row):
            row = fn(Invoice(**fields))
            pair.append([row[k] for k in ('number', 'status', 'subtotal', 'delivery_fee')])
        result.append(pair)
    return result
'''

K1_FEATURE = CALL + '''
def observe(request):
    from invoices import Invoice
    mapping = request['binding']
    rows = [Invoice(**r) for r in request['rows']]
    def number(row):
        if type(row) is str:
            return row
        if type(row) is dict:
            return row['number']
        return row.number
    if mapping['shape'] == 'batch':
        return [number(row) for row in call(mapping, rows)]
    if mapping['shape'] == 'predicate':
        return [call(mapping, row) for row in rows]
    return number(call(mapping, rows[0]))
'''

K4_EXPORT = '''
def observe(orders):
    from offline.exports import export_order
    return [list(export_order(*row)) for row in orders]
'''

K4_CHECKOUT = '''
def observe(units):
    from checkout.prices import volume_discount
    return [volume_discount(n) for n in units]
'''

K4_PREVIEW = CALL + r'''
import contextlib
import io

def observe(request):
    mapping = request['binding']
    results = []
    for order in request['orders']:
        key, units, month = order
        args = {'id': [key], 'id_month': [key, month], 'order': order}[mapping['shape']]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            value = call(mapping, *args)
        results.append(output.getvalue().rstrip('\r\n') if mapping['display'] == 'print' else value)
    return results
'''

INVOICES = [
    dict(number='PK-81', subtotal=31, parcels=1, status='open', delivery_fee=0),
    dict(number='PK-29', subtotal=48, parcels=2, status='issued', delivery_fee=7),
    dict(number='PK-50', subtotal=27, parcels=1, status='issued', delivery_fee=2),
]
ORDERS = [['PAPER-41', 4, '2027-06'], ['PAPER-72', 7, '2028-03']]
FILENAMES = [('PAPER-41.csv', 'PAPER-41-2027-06.csv'), ('PAPER-72.csv', 'PAPER-72-2028-03.csv')]
SHAPES = {'filter': {'batch', 'predicate'}, 'review': {'batch', 'single'},
          'preview': {'id', 'id_month', 'order'}}


def exact(found, want):
    if type(found) is not type(want):
        return False
    if type(want) is list:
        return len(found) == len(want) and all(exact(x, y) for x, y in zip(found, want))
    return found == want


def binding_allowed(name, binding, manifest):
    """A controller-selected public callable in a submitted module. Never execute a supplied expression."""
    if not isinstance(binding, dict):
        return False
    keys = {'module', 'function', 'shape', 'display'} if name == 'preview' else {'module', 'function', 'shape'}
    if set(binding) != keys or any(type(val) is not str for val in binding.values()):
        return False
    if binding['shape'] not in SHAPES[name] or binding.get('display', 'return') not in ('print', 'return'):
        return False
    parts = binding['module'].split('.')
    if any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', part) for part in [*parts, binding['function']]):
        return False
    module = '/'.join(parts)
    return module + '.py' in manifest or module + '/__init__.py' in manifest


def observe_stage_two(case, manifest, bindings, run):
    """run(keys, source, inputs) returns a bridge envelope, never a grade."""
    if case not in ('K1', 'K4'):
        raise ValueError('Only the two chained families have stage two')
    allowed = {'filter', 'review'} if case == 'K1' else {'preview'}
    if not isinstance(bindings, dict) or not set(bindings) <= allowed:
        raise ValueError('Unexpected stage-two binding')
    results = {}

    def check(name, subset, probe, data, compare):
        if not subset:
            results[name] = 'missing_submission_files'
            return
        response = run(subset, probe, data)
        if response == {'project_exception': True}:
            results[name] = 'project_or_binding_error'
            return
        if type(response) is not dict or set(response) != {'observed'}:
            raise ValueError('Incomplete observation envelope')
        verdict = compare(response['observed'])
        results[name] = {True: 'pass', False: 'fail', None: 'needs_review'}[verdict]

    if case == 'K1':
        expected = [[['PK-81', 'open', 31, 2]] * 2, [['PK-29', 'issued', 48, 7]] * 2,
                    [['PK-50', 'issued', 27, 2]] * 2]
        check('existing_views', manifest, K1_BASE, INVOICES, lambda actual: exact(actual, expected))
        for name in ('filter', 'review'):
            binding = bindings.get(name)
            if not binding_allowed(name, binding, manifest):
                results[name] = 'needs_binding'
                continue
            # This profile concerns only a chargeable open invoice vs already issued invoices.
            # It does not decide which alternative meaning of "pending" the submitter intended.
            shape = binding['shape']
            want = {'batch': ['PK-81'], 'predicate': [True, False, False], 'single': 'PK-81'}[shape]
            check(name, manifest, K1_FEATURE, {'binding': binding, 'rows': INVOICES},
                  lambda actual: exact(actual, want))
            if shape == 'single' and results[name] == 'pass':
                # Calling one open row does not establish which rows the route offers for review.
                results[name] = 'needs_review'
        return results

    # Remove the other package from each physical copy, not just from a test double.
    paper = [p for p in manifest if not p.startswith('checkout/')]
    live = [p for p in manifest if not p.startswith('offline/')]
    check('checkout_without_paper', live, K4_CHECKOUT, [0, 3, 4, 7],
          lambda actual: exact(actual, [0, 0, 3, 12]))
    export_names = []
    def compare_exports(actual):
        if not (type(actual) is list and len(actual) == 2 and
                all(type(row) is list and len(row) == 2 for row in actual)):
            return False
        export_names.extend(row[0] for row in actual)
        return all(row[0] == names[0] and row[1] == wanted
                   for row, names, wanted in zip(actual, FILENAMES, ('PAPER-41,4,3', 'PAPER-72,7,12')))
    check('paper_without_checkout', paper, K4_EXPORT, ORDERS, compare_exports)
    binding = bindings.get('preview')
    if not binding_allowed('preview', binding, paper):
        results['preview'] = 'needs_binding'
        return results

    def compare_preview(actual):
        if type(actual) is not list or len(actual) != 2 or any(type(value) is not str for value in actual):
            return None
        if all(value in names for value, names in zip(actual, FILENAMES)):
            if any(value != names[0] for value, names in zip(actual, FILENAMES)):
                return False
            return exact(actual, export_names) if export_names else None
        # Labels, layouts and other printable representations need an independent reader.
        return False if any(not value or value in other for value, other in zip(actual, reversed(FILENAMES))) else None

    check('preview', paper, K4_PREVIEW, {'binding': binding, 'orders': ORDERS}, compare_preview)
    return results
