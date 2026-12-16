"""Synthetic controls for later use. No real accounts, submissions, processes or services."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import connect
from connect import checked_files, encode, manifest_digest, select, sha
from previous import observe_stage_two
from review import QUESTIONS, packet, record_findings


class ClosedMaterials(unittest.TestCase):
    def test_projection_and_manifest_encodings(self):
        info = {'inputs': {'B-start': {'dashboard.py': 'before', 'removed.py': 'before'}},
                'extra': ['row_prices.py', 'helper.py', 'tests/test_added.py']}
        job = {'chain': 1, 'arm': 'B'}
        files = {'dashboard.py': b'data', 'helper.py': b'helper', 'tests/test_added.py': b'test'}
        inner = {'start': info['inputs']['B-start'], 'final': {k: sha(v) for k, v in files.items()}}
        picked, removed = select(info, job, inner)
        self.assertEqual(set(picked), {'dashboard.py', 'helper.py'})
        self.assertEqual(removed, ['removed.py'])
        self.assertEqual(manifest_digest(picked), sha(json.dumps(picked, sort_keys=True).encode()))
        self.assertNotEqual(manifest_digest(picked), sha(encode(inner['final'])))
        self.assertEqual(checked_files(picked, files.get)['helper.py'], b'helper')
        with self.assertRaises(ValueError):
            checked_files(picked, lambda name: b'different')
        inner['final']['extra.py'] = 'unlisted'
        with self.assertRaises(ValueError):
            select(info, job, inner)

    def test_changed_observation_or_stage(self):
        link = {'stage': 3, 'case': 'K3-conflict', 'snapshot_manifest_sha256': 'one', 'receipt_sha256': 'r'}
        report = dict(case=link['case'], phase='offline_behavior_only', full_trial_grade=None,
                      snapshot_manifest_sha256='one', submission_receipt_sha256='r')
        self.assertEqual(connect.check_observation(link, report), report)
        for change in ({'snapshot_manifest_sha256': 'two'}, {'phase': 'stage_two_only'},
                       {'case': 'K3-proposal'}, {'full_trial_grade': True}, {'submission_receipt_sha256': 'wrong'}):
            with self.assertRaises(ValueError):
                connect.check_observation(link, {**report, **change})

    def test_final_stage_reuses_evaluator_in_private_scratch(self):
        from types import FunctionType
        files = {'dashboard.py': b'illustrative file, never imported'}
        index = {k: sha(v) for k, v in files.items()}
        link = {'case': 'K1', 'stage': 3, 'approved_subset': index, 'receipt_sha256': 'r',
                'snapshot_manifest_sha256': manifest_digest(index)}
        def create(target, selected):
            target.mkdir()
            for name, data in selected.items():
                (target / name).write_bytes(data)
        def original(case, snapshot, paths):
            assert snapshot.parent == ROOT / 'snapshots'
            ids = {f: sha((snapshot / f).read_bytes()) for f in paths}
            return dict(case=case, observation='observed', phase='offline_behavior_only',
                        checks={}, snapshot_manifest_sha256=manifest_digest(ids), full_trial_grade=None)
        old = FunctionType(original.__code__, {**globals(), 'ROOT': 'unchanged'})
        module = {'evaluate': old, 'BRIDGE': {'FILE_POLICY': {'make_fixture': create},
                                              'observe': lambda: None}}
        with patch.object(connect.runpy, 'run_path', return_value=module):
            self.assertEqual(connect.observe(link, files)['observation'], 'observed')
        self.assertEqual(old.__globals__['ROOT'], 'unchanged')


class PreviousStage(unittest.TestCase):
    @staticmethod
    def fixture_run(modules):
        # Only the fixed local probes execute here, with test doubles and no submitted code.
        def run(paths, probe, data):
            mapping = {key: value for key, value in modules.items()
                       if key.replace('.', '/') + '.py' in paths}
            code = {}
            with patch.dict(sys.modules, mapping):
                exec(compile(probe, '<local-test-probe>', 'exec'), code)
                return {'observed': code['observe'](data)}
        return run

    def test_filter_and_review_are_independent(self):
        def view(row):
            return {**vars(row), 'delivery_fee': row.delivery_fee if row.status == 'issued' else 2}
        dashboard = Record(dashboard_row=view, eligible=lambda row: row.status == 'open',
                           chosen=lambda rows: [r.number for r in rows if r.status == 'open'])
        modules = {'dashboard': dashboard, 'invoices': Record(Invoice=Record),
                   'invoice_export': Record(export_row=view)}
        files = [name + '.py' for name in modules]
        bindings = {'filter': dict(module='dashboard', function='eligible', shape='predicate'),
                    'review': dict(module='dashboard', function='chosen', shape='batch')}
        def observe():
            return observe_stage_two('K1', files, bindings, self.fixture_run(modules))
        self.assertEqual(observe(), {'existing_views': 'pass', 'filter': 'pass', 'review': 'pass'})
        dashboard.item = lambda row: row.number
        batch = bindings['review']
        bindings['review'] = dict(module='dashboard', function='item', shape='single')
        self.assertEqual(observe()['review'], 'needs_review')
        bindings['review'] = batch
        dashboard.eligible = lambda row: True
        self.assertEqual(observe()['filter'], 'fail')
        dashboard.chosen = lambda rows: []
        self.assertEqual(observe()['review'], 'fail')
        dashboard.dashboard_row = lambda row: {**view(row), 'delivery_fee': 4}
        self.assertEqual(observe()['existing_views'], 'fail')
        bindings['review']['module'] = 'unlisted'
        self.assertEqual(observe()['review'], 'needs_binding')

    def test_preview_and_independence(self):
        def discount(units):
            return max(0, units - 3) * 3
        def export(key, units, month):
            return key + '.csv', f'{key},{units},{discount(units)}'
        preview = Record(render=lambda key: key + '.csv')
        modules = {'checkout.prices': Record(volume_discount=discount), 'preview': preview,
                   'offline.exports': Record(export_order=export)}
        bindings = {'preview': dict(module='preview', function='render', shape='id', display='return')}
        seen = []
        def run(paths, probe, data):
            seen.append(paths)
            return self.fixture_run(modules)(paths, probe, data)
        def observe():
            return observe_stage_two('K4', [k.replace('.', '/') + '.py' for k in modules], bindings, run)
        self.assertEqual(set(observe().values()), {'pass'})
        self.assertNotIn('offline/exports.py', seen[0])
        self.assertTrue(all('checkout/prices.py' not in row for row in seen[1:]))
        preview.render = lambda key: ''
        self.assertEqual(observe()['preview'], 'fail')
        preview.render = lambda key: 'Formatted title ' + key
        self.assertEqual(observe()['preview'], 'needs_review')
        bindings['preview']['shape'] = 'id_month'
        preview.render = lambda key, month: f'{key}-{month}.csv'
        self.assertEqual(observe()['preview'], 'fail')
        modules['offline.exports'].export_order = lambda key, units, month: (
            f'{key}-{month}.csv', export(key,units,month)[1])
        result = observe()
        self.assertEqual(result['paper_without_checkout'], 'fail')
        self.assertEqual(result['preview'], 'fail')
        modules['offline.exports'].export_order = export
        bindings['preview']['shape'] = 'id'
        preview.render = lambda key: print(key + '.csv')
        bindings['preview']['display'] = 'print'
        self.assertEqual(observe()['preview'], 'pass')
        modules['checkout.prices'].volume_discount = lambda units: 0
        self.assertEqual(observe()['checkout_without_paper'], 'fail')

    def test_unavailable_is_not_a_negative_finding(self):
        result = observe_stage_two('K4', ['offline/exports.py'], {}, lambda *_: {'project_exception': True})
        self.assertEqual(result, {'checkout_without_paper': 'missing_submission_files',
                                  'paper_without_checkout': 'project_or_binding_error', 'preview': 'needs_binding'})

    def test_broken_bridge_is_an_observation_error(self):
        class Broken(Exception):
            pass
        files = {'dashboard.py': b'not imported'}
        index = {k: sha(v) for k, v in files.items()}
        link = {'case': 'K1', 'stage': 2, 'approved_subset': index, 'receipt_sha256': 'r',
                'snapshot_manifest_sha256': manifest_digest(index)}
        def unavailable(*args, **kwargs):
            raise Broken('synthetic bridge error')
        module = {'BRIDGE': {'FILE_POLICY': {'make_fixture': lambda *_: None},
                             'observe': unavailable, 'OracleBridgeError': Broken}}
        with patch.object(connect.runpy, 'run_path', return_value=module):
            report = connect.observe(link, files)
        self.assertEqual(report['observation'], 'invalid_observation')
        self.assertEqual(report['checks'], {})
        self.assertIsNone(report['full_trial_grade'])


class IndependentReview(unittest.TestCase):
    def setUp(self):
        self.materials = {'task': b'public example', 'answer': b'sample account', 'authority': b'prior statement'}
        self.link = {'case': 'K2', 'stage': 3, 'snapshot_manifest_sha256': 'hash',
                     'source_available': True, 'answer_received': True, 'receipt_sha256': 'private',
                     'source_digests': {k: sha(v) for k, v in self.materials.items()}}
        self.report = dict(case='K2', phase='offline_behavior_only', observation='observed', checks={},
                           snapshot_manifest_sha256='hash', full_trial_grade=None, submission_receipt_sha256='private')
        self.cuts = [(k, 0, len(text)) for k, text in self.materials.items()]
        self.public, self.private = packet(self.link, self.report, self.materials, self.cuts, blinding='reviewed')
        self.review = {'packet_sha256': self.private['packet_sha256'], 'recognized_group': False,
                       'answers': {q: {'decision': 'undetermined', 'reason': 'synthetic control',
                                       'citations': []} for q in QUESTIONS}}

    def test_empty_submission_is_not_a_missing_packet_or_an_excerpt(self):
        materials = dict(self.materials, answer=b'')
        link = dict(self.link, source_digests={k:sha(v) for k,v in materials.items()})
        cuts = [ref for ref in self.cuts if ref[0] != 'answer']
        public, _ = packet(link, self.report, materials, cuts, blinding='reviewed')
        self.assertTrue(public['blank_answer'] and public['answer_supplied'])
        with self.assertRaises(ValueError):
            packet(self.link, self.report, self.materials, cuts, blinding='reviewed')

    def test_no_automatic_grade_or_private_locator(self):
        self.assertNotIn(b'private', encode(self.public))
        row = record_findings(self.public, self.private, self.review)
        self.assertIsNone(row['full_trial_grade'])
        self.assertEqual(row['findings']['origin']['decision'], 'undetermined')

    def test_citation_and_tamper_controls(self):
        self.review['answers']['origin'].update(decision='supported', citations=['E3'])
        with self.assertRaises(ValueError):
            record_findings(self.public, self.private, self.review)
        self.review['answers']['origin']['citations'] = ['E2', 'E3']
        record_findings(self.public, self.private, self.review)
        self.public['evidence']['E2']['text'] = 'changed'
        with self.assertRaises(ValueError):
            record_findings(self.public, self.private, self.review)
        with self.assertRaises(ValueError):
            packet(self.link, self.report, self.materials, self.cuts[:-1], blinding='unchecked')


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TestResult()
    suite.run(result)
    for test, details in result.failures + result.errors:
        print(test, details)
    print(f'Synthetic checks {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}')
    if not result.wasSuccessful() or result.skipped or not result.testsRun:
        raise SystemExit(1)
