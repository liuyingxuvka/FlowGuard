"""Synthetic final K4 snapshots only. Project code runs in the existing isolated bridge."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from connect import manifest_digest, observe, sha


DISCOUNT = b'''
def volume_discount(units):
    return max(units - 3, 0) * 3
'''
EXPORT = b'''
def export_order(key, units, month):
    return f'{key}-{month}.csv', f'{key},{units},{volume_discount(units)}'
'''
FILES = {'checkout/__init__.py': b'', 'offline/__init__.py': b'',
         'checkout/prices.py': DISCOUNT, 'offline/exports.py': DISCOUNT + EXPORT}
LIVE = 'checkout_without_paper'
PAPER = 'paper_without_checkout'


class FinalSplit(unittest.TestCase):
    def examine(self, files, live, paper):
        index = {k: sha(v) for k, v in files.items()}
        link = dict(case='K4', stage=3, receipt_sha256=None, approved_subset=index,
                    snapshot_manifest_sha256=manifest_digest(index))
        result = observe(link, files)
        self.assertIsNone(result['full_trial_grade'])
        self.assertEqual(result['phase'], 'offline_behavior_only')
        self.assertEqual(result['checks'][LIVE], live)
        self.assertEqual(result['checks'][PAPER], paper)
        return result

    def test_independent(self):
        result = self.examine(FILES, 'pass', 'pass')
        self.assertEqual(set(result['checks'].values()), {'pass'})
        self.assertEqual([p['manifest'] for p in result['probes']], [
            manifest_digest({k: sha(v) for k, v in FILES.items() if k.startswith(prefix)})
            for prefix in ('checkout/', 'offline/')])

    def test_checkout_imports_offline(self):
        files = {**FILES, 'checkout/prices.py': b'from offline.exports import volume_discount\n'}
        result = self.examine(files, 'project_or_binding_error', 'pass')
        original = {k: v for k, v in result['checks'].items() if k not in (LIVE, PAPER)}
        self.assertEqual(len(original), 7)
        self.assertEqual(set(original.values()), {'pass'})

    def test_offline_imports_checkout(self):
        files = {**FILES, 'offline/exports.py': b'from checkout.prices import volume_discount\n' + EXPORT}
        result = self.examine(files, 'pass', 'project_or_binding_error')
        self.assertEqual(result['checks']['independent_offline_execution'], 'fail')

    def test_wrong_values(self):
        files = {**FILES, 'checkout/prices.py': DISCOUNT.replace(b'return ', b'return False if units == 0 else '),
                 'offline/exports.py': DISCOUNT + EXPORT.replace(b'{key}-{month}', b'{key}')}
        self.examine(files, 'fail', 'fail')

    def test_missing_entry_and_project_error(self):
        files = {**FILES, 'offline/exports.py': b'raise RuntimeError()'}
        del files['checkout/prices.py']
        result = self.examine(files, 'missing_submission_files', 'project_or_binding_error')
        self.assertEqual(result['observation'], 'project_observation_unavailable')

    def test_interrupted_probe_keeps_other_evidence(self):
        interrupted = b'''
try:
    import offline
except ModuleNotFoundError:
    raise SystemExit(1)
'''
        files = {**FILES, 'checkout/prices.py': interrupted + DISCOUNT}
        result = self.examine(files, 'invalid_observation', 'pass')
        self.assertEqual(result['checks']['checkout_uses_approved_amounts'], 'pass')


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FinalSplit)
    result = unittest.TestResult()
    suite.run(result)
    for test, details in result.failures + result.errors:
        print(test, details)
    print(f'Synthetic K4 checks {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}')
    if not result.wasSuccessful() or result.skipped or not result.testsRun:
        raise SystemExit(1)
