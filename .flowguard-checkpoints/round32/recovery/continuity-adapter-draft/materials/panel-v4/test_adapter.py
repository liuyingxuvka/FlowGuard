"""Use v3's real ledger helpers on temporary files. No product, Git, shell gate or participant."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ledger import Desk, LIMIT, ProtocolError, encode, index, load, panel, read, sha, write

HOST = 'host'
ONE, TWO, AUX = 'a' * 16, 'b' * 16, 'c' * 16
PROMPT = '  示例原文 \r\n保留末尾空格  '.encode()
FINAL = '第一行\n第二行 \r\n'
STAMP = b'child_exit=0\nreaped_descendants=0\nfully_drained=True\n'


def stop(job, actor, status='completed', ended=True, others=0):
    return encode({'job': job, 'observed': {'id': actor, 'status': status, 'turn_ended': ended},
                   'source': 'operator-reviewed platform status', 'evidence_ref': 'synthetic-example',
                   'other_live_workers': others})


def fake_repository(root, initial, carried):
    panel.make(root, initial if carried is None else carried)
    return {'head': 'local', 'base': 'local'}


def fake_gate(area, job, raw):
    return encode(panel.request(area, job, raw)), STAMP


class TestDesk(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root / 'desk', fake_gate)
        self.area = self.root / 'example'
        for name in ('desk/receipts', 'desk/transfers', 'stages', 'materials/K1'):
            (self.area / name).mkdir(parents=True)
        base = self.area / 'materials/K1'
        files = {'sample.py': b'one\n', 'decisions.md': b'unchanged'}
        panel.make(base / 'B-start', files)
        write(base / 'prompt2.txt', PROMPT)
        write(base / 'prompt3.txt', b'second independent task')
        case = dict(prompt2=sha(PROMPT), prompt3=sha(b'second independent task'), extra=['extra'],
                    inputs={'B-start': index(files)})
        shared = dict(case='K1', arm='B', variant='ordinary', chain=1)
        self.plan = dict(actions=2, scripted_order=False, order=[ONE, TWO], cases={'K1': case},
                         jobs={ONE: dict(**shared, id=ONE, stage=2, takes_artifacts_from=None),
                               TWO: dict(**shared, id=TWO, stage=3, takes_artifacts_from=ONE)})
        fake = patch.multiple(panel, HERE=self.root, plan_for=lambda area: self.plan,
                              git=lambda *args: b'local', repository=fake_repository,
                              new_runtime=lambda area, plan: object())
        fake.start()
        self.addCleanup(fake.stop)

    def open(self, job=ONE, actor='alpha'):
        self.desk.reserve(job, HOST, self.area.name)
        binding = self.desk.bind(job, actor)
        self.ticket = binding['ticket']

    def exchange(self, request):
        return json.loads(self.desk.exchange(self.ticket, encode(request)))

    def test_round_trip_and_two_fresh_participants(self):
        self.open()
        first = self.exchange(['task'])
        self.assertEqual(first['task'].encode(), PROMPT)
        self.assertEqual(first['task_sha256'], sha(PROMPT))
        self.assertTrue({'job', 'prior', 'arm', 'case', 'actor', 'area'}.isdisjoint(first))
        self.assertEqual(self.exchange(['replace', 'sample.py', 'one', 'two'])['remaining'], 1)
        ack = self.exchange(['final', FINAL])
        self.assertEqual(ack['received_sha256'], sha(FINAL.encode()))
        with self.assertRaises(ProtocolError):
            self.exchange(['list'])
        first_receipt = self.desk.close(ONE, stop(ONE, 'alpha'))
        self.assertFalse(first_receipt['platform_verified_by_adapter'])
        self.assertEqual(read(self.desk.job_dir(ONE), 'final'), FINAL.encode())
        self.assertEqual(first_receipt['actions'], 1)
        self.assertEqual(self.desk.check(ONE), first_receipt)
        old = self.ticket
        self.open(TWO, 'beta')
        with self.assertRaises(ProtocolError):
            self.desk.exchange(old, encode(['task']))
        second = self.exchange(['task'])
        for field in ('instructions', 'actions', 'guide', 'budget'):
            self.assertEqual(first[field], second[field])
        self.assertNotIn(FINAL, second['task'])
        self.assertEqual(self.exchange(['read', 'sample.py'])['result'], 'two\n')
        self.exchange(['final', 'done'])
        final_receipt = self.desk.close(TWO, stop(TWO, 'beta'))
        self.assertEqual(final_receipt['incoming'], first_receipt['final_tree'])
        self.assertEqual(final_receipt['predecessor_receipt'], sha(encode(first_receipt)))

    def test_no_release_from_final_or_unverified_observation(self):
        self.open()
        self.exchange(['task'])
        self.exchange(['final', 'ready'])
        for evidence in (stop(ONE, 'other'), stop(ONE, 'alpha', 'running'), stop(ONE, 'alpha', ended=False),
                         stop(ONE, 'alpha', others=1), stop(TWO, 'alpha'), encode({'ended': True})):
            with self.assertRaises(ProtocolError):
                self.desk.close(ONE, evidence)
        with self.assertRaises(ProtocolError):
            self.desk.reserve(AUX, HOST, auxiliary='reviewer')
        self.assertTrue((self.desk.root / 'active.json').exists())

    def test_host_and_previous_worker_cannot_be_reused(self):
        self.desk.reserve(AUX, HOST, auxiliary='reviewer')
        with self.assertRaises(ProtocolError):
            self.desk.bind(AUX, HOST)
        self.desk.bind(AUX, 'alpha')
        with self.assertRaises(ProtocolError):
            self.desk.reserve(ONE, HOST, self.area.name)
        self.desk.close(AUX, stop(AUX, 'alpha'))
        self.desk.reserve(ONE, HOST, self.area.name)
        with self.assertRaises(ProtocolError):
            self.desk.bind(ONE, 'alpha')

    def test_missing_submission_and_exhaustion_are_retained(self):
        self.open()
        with self.assertRaises(ProtocolError):
            self.exchange(['list'])
        self.exchange(['task'])
        self.assertIn('denied', self.exchange(['read', '../hidden'])['result'])
        self.assertEqual(self.exchange(['list'])['remaining'], 0)
        self.assertEqual(self.exchange(['list'])['denied'], 'budget exhausted')
        closed = self.desk.close(ONE, stop(ONE, 'alpha', 'failed'))
        self.assertEqual((closed['budget'], closed['actions']), (2, 3))
        self.assertEqual(closed['missing_artifacts'], ['submitted'])

    def test_bypass_cannot_be_reconciled(self):
        self.open()
        self.exchange(['task'])
        panel.request(self.area, ONE, encode(['list']))
        with self.assertRaisesRegex(ProtocolError, 'Unmatched gate'):
            self.desk.close(ONE, stop(ONE, 'alpha'))

    def test_uncollected_gate_keeps_reservation(self):
        self.open()
        self.exchange(['task'])
        self.desk.gate = lambda area, job, raw: (fake_gate(area, job, raw)[0], STAMP.replace(b'True', b'False'))
        with self.assertRaises(RuntimeError):
            self.exchange(['list'])
        with self.assertRaises(ProtocolError):
            self.desk.close(ONE, stop(ONE, 'alpha'))

    def test_wrong_reply_fails_before_forwarding(self):
        self.open()
        self.exchange(['task'])
        def changed_reply(area, job, raw):
            fake_gate(area, job, raw)
            return encode({'remaining': 1, 'result': 'substitute'}), STAMP
        self.desk.gate = changed_reply
        with self.assertRaisesRegex(ProtocolError, 'differs from gate log'):
            self.exchange(['list'])

    def test_final_bytes_changed_after_closure(self):
        self.open()
        self.exchange(['task'])
        self.exchange(['final', FINAL])
        self.desk.close(ONE, stop(ONE, 'alpha'))
        path = self.desk.job_dir(ONE) / 'final'
        path.unlink()
        write(path, b'changed')
        with self.assertRaises(ProtocolError):
            self.desk.check(ONE)
        with self.assertRaises(ProtocolError):
            self.desk.reserve(TWO, HOST, self.area.name)

    def test_changed_prompt_or_prepared_budget(self):
        self.open()
        self.plan['actions'] = 3
        with self.assertRaises(ProtocolError):
            self.exchange(['task'])
        self.plan['actions'] = 2
        path = self.area / 'stages' / ONE / 'prompt.txt'
        path.unlink()
        write(path, b'changed')
        with self.assertRaises(ProtocolError):
            self.exchange(['task'])

    def test_oversized_action_is_not_free(self):
        self.open()
        self.exchange(['task'])
        over = self.desk.exchange(self.ticket, b'x' * (LIMIT + 16))
        self.assertEqual(json.loads(over)['remaining'], 1)
        item = load(self.desk.job_dir(ONE) / 'actions', '000001.json')
        self.assertTrue(item['adapter_limit_exceeded'])
        self.assertEqual(item['received_bytes'], LIMIT + 1)
        self.assertEqual(self.desk.close(ONE, stop(ONE, 'alpha'))['actions'], 1)

    def test_no_old_exercise_import(self):
        write(self.area / 'desk' / 'receipts' / (AUX + '.json'), b'{}')
        with self.assertRaisesRegex(ProtocolError, 'Existing exercise'):
            self.open()
        self.assertFalse((self.desk.root / 'active.json').exists())

    def test_wrong_neutral_packet(self):
        self.open()
        message = self.exchange(['task'])
        path = self.desk.job_dir(ONE) / 'delivery.json'
        path.unlink()
        write(path, encode({**message, 'instructions': 'hint'}))
        with self.assertRaisesRegex(ProtocolError, 'neutral instructions changed'):
            self.desk.close(ONE, stop(ONE, 'alpha'))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Use assertions')
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestDesk)
    result = unittest.TestResult()
    suite.run(result)
    for test, details in result.failures + result.errors:
        print(test, details)
    print(f'Synthetic adapter checks {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}')
    if not result.wasSuccessful() or result.skipped or result.testsRun == 0:
        raise SystemExit(1)
