"""Synthetic controls for the original counter and the independent review. No product imports."""
import ast
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from controls import Controls
from inventory import FORM_GROUPS, form_counts, transitions
from review import DOC_ID, REQ_ID, anchor, optional_id, revise


def fixture():
    row = dict(owner='parser', evidence='test', purpose='synthetic')
    return dict(forms=[
        dict(row, id=DOC_ID, syntax='doc PATH "words"', scope='SDK and catalogs', category='citation'),
        dict(row, id=REQ_ID, syntax='req add FILE --id ID', category='archive-command')],
        within_form_controls=[dict(row, id='control', syntax='flag')],
        read_only_or_out_of_scope=[])


class ReviewControls(unittest.TestCase):
    def test_split_both_sides_without_changing_originals_or_controls(self):
        old, new = fixture(), fixture()
        new['forms'].append(dict(id='other', owner='parser', evidence='test', category='other', syntax='other'))
        originals = deepcopy([old, new])
        revised = [revise(old, 'baseline'), revise(new, 'candidate')]
        self.assertEqual(originals, [old, new])
        for original, updated in zip(originals, revised, strict=True):
            self.assertEqual(form_counts(updated)['forms-only'], form_counts(original)['forms-only'] + 1)
            self.assertEqual(updated['within_form_controls'], original['within_form_controls'])
            documents = {r['id'] for r in updated['forms'] if r.get('previous_id') == DOC_ID}
            self.assertEqual(documents, {'source.document.sdk', 'source.document.catalog'})
            self.assertEqual([r['syntax'] for r in updated['forms'] if r['id'] == REQ_ID], ['req add FILE [--id ID]'])
        self.assertEqual(transitions(*originals, FORM_GROUPS, lambda r: r['id']),
                         transitions(*revised, FORM_GROUPS, lambda r: r['id']))

    def test_different_scope_or_missing_form_needs_review(self):
        wrong = fixture()
        wrong['forms'][0]['scope'] = 'SDK'
        with self.assertRaises(ValueError):
            revise(wrong, 'baseline')
        wrong = fixture()
        wrong['forms'].pop()
        with self.assertRaises(ValueError):
            revise(wrong, 'candidate')
        with self.assertRaises(ValueError):
            revise(revise(fixture(), 'candidate'), 'candidate')

    def test_optional_id_does_not_match_known_add_or_required_id(self):
        known = "known_add.add_argument('--id', dest='identifier')\n"
        request = "add.add_argument('--id', dest='identifier')\n"
        self.assertEqual(optional_id(ast.parse(known + request)), 2)
        for bad in (known, request * 2, request.replace(')', ', required=True)'),
                    request.replace('identifier', 'other')):
            with self.assertRaises(ValueError):
                optional_id(ast.parse(bad))

    def test_matcher_evidence_must_be_unique_executable_syntax(self):
        expression = 'matches = exact_quote if src.strict else _legacy_match'
        self.assertEqual(anchor(ast.parse(expression), expression), 1)
        for bad in ('# ' + expression, repr(expression), expression.replace('src.strict', 'True'),
                    expression + '\n' + expression):
            with self.assertRaises(ValueError):
                anchor(ast.parse(bad), expression)


if __name__ == '__main__':
    result = unittest.TestResult()
    for cls in (Controls, ReviewControls):
        unittest.defaultTestLoader.loadTestsFromTestCase(cls).run(result)
    print('Synthetic controls:', result.testsRun, 'cases,', len(result.failures), 'failures,', len(result.errors), 'errors')
    for test, error in result.failures + result.errors:
        print(test.id(), error.splitlines()[-1])
    sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
