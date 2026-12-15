"""Local helper tests with invented bytes. Never launch a sandbox, Git, pytest, or a model."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import channel
import panel
from runtime import Runtime, stdin_payload


FIRST = 'a' * 16
NEXT = 'b' * 16
TASK = '原文  \r\n\nSecond line, no trailing newline'.encode()


class Stub:
    def __init__(self):
        self.calls = []

    def run(self, root, mode, *args, task=None):
        self.calls.append((mode, args, stdin_payload(mode, args, None, task)))
        return {'exit': 0, 'feedback': 'stub'}


def fake_repository(root, initial, carried):
    channel.make(root, initial if carried is None else carried)
    return {'head': 'mock', 'base': 'mock'}


class Helpers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=panel.HERE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.area = self.root / 'one'
        self.stage = self.area / 'stages' / FIRST
        self.events = self.stage / 'events'
        self.marker = self.root / '.panel-slot' / 'active.json'
        self.start = {'a.py': b'one\n', 'old': b'discard', 'decisions.md': b'old note\n'}
        case = {'prompt2': channel.sha(TASK), 'prompt3': channel.sha(b'next'),
                'inputs': {'C-start': channel.index(self.start)}, 'extra': ['new']}
        shared = dict(case='K1', arm='C', variant='ordinary', chain=1)
        self.plan = dict(actions=10, scripted_order=False, order=[FIRST, NEXT], cases={'K1': case},
                         jobs={FIRST: dict(**shared, id=FIRST, stage=2, takes_artifacts_from=None),
                               NEXT: dict(**shared, id=NEXT, stage=3, takes_artifacts_from=FIRST)})
        for area in (self.area, self.root / 'two'):
            for name in ('desk/receipts', 'desk/transfers', 'stages', 'materials/K1'):
                (area / name).mkdir(parents=True)
            foundation = area / 'materials' / 'K1'
            channel.make(foundation / 'C-start', self.start)
            channel.write(foundation / 'prompt2.txt', TASK)
            channel.write(foundation / 'prompt3.txt', b'next')
        self.stub = Stub()
        fake = patch.multiple(panel, plan_for=lambda area: self.plan, new_runtime=lambda area, plan: self.stub,
                              git=lambda *args: b'mock', repository=fake_repository)
        fake.start()
        self.addCleanup(fake.stop)

    def action(self, *parts):
        return panel.request(self.area, FIRST, channel.encode(parts))['result']

    def test_exact_input_and_reply(self):
        self.assertEqual(panel.begin(self.area, FIRST)['prompt'].encode(), TASK)
        self.action('guard', 'new-task', '-')
        self.action('guard', 'show', '--last')
        for args in (['new-task'], ['new-task', 'substitute'], ['new-task', '--task', 'alternate'],
                     ['new-task', '-', 'x'], ['show', '--last', '--full']):
            self.assertIn('denied', self.action('guard', *args))
        self.assertEqual(self.stub.calls, [('guard', ('new-task', '-'), TASK), ('guard', ('show', '--last'), b'')])
        raw = b' [ "read", "a.py" ] \r\n'
        response = panel.request(self.area, FIRST, raw)
        self.assertEqual(channel.read(self.events, '000008.request'), raw)
        self.assertEqual(channel.read(self.events, '000008.response'), channel.encode(response))
        receipt = panel.close(self.area, FIRST)
        self.assertEqual((receipt['actions'], receipt['events_sha256']), channel.event_chain(self.events))
        self.assertEqual((receipt['scored'], receipt['ai_sessions']), (0, 0))
        self.assertFalse(self.marker.exists())

    def test_guard_is_one_arm_only(self):
        panel.begin(self.area, FIRST)
        for arm in 'AB':
            denied = panel.operation(['guard', 'new-task', '-'], self.stub, self.stage / 'work',
                                     self.stage, self.start, set(self.start), arm, TASK)
            self.assertIn('denied', denied)
        self.assertFalse(self.stub.calls)

    def test_native_launch_arguments_without_starting_a_process(self):
        runner = Runtime.__new__(Runtime)
        runner.scratch = self.root
        runner.runtime = runner.source = runner.venv = runner.packages = self.root
        runner.python = runner.executable = self.root / 'dummy-python'
        runner.version = 'unused'
        runner.sandbox_python = lambda: (self.root, runner.python)
        sent = []

        def no_exec(command, **options):
            sent.append(options['input'])
            Path(command[command.index('--receipt') + 1]).write_text('fully_drained=True\n')
            options['stdout'].write(b'{}')
            return type('Finished', (), {'returncode': 0})

        with patch('runtime.subprocess.run', no_exec):
            runner.run(self.root, 'guard', 'new-task', '-', task=TASK)
            runner.run(self.root, 'guard', 'show', '--last')
            for args, payload in ((('new-task', '-'), {}), (('show', '--last'), {'task': TASK}),
                                  (('new-task', '--task', 'override'), {}),
                                  (('new-task', '-'), {'seed': TASK, 'task': TASK})):
                with self.assertRaises(ValueError):
                    runner.run(self.root, 'guard', *args, **payload)
        self.assertEqual(sent, [TASK, b''])

    def test_bound_prompt_mismatch_is_not_an_input(self):
        panel.begin(self.area, FIRST)
        (self.stage / 'prompt.txt').unlink()
        channel.write(self.stage / 'prompt.txt', b'wrong task')
        with self.assertRaises(channel.ProtocolError):
            self.action('guard', 'new-task', '-')
        self.assertFalse(self.stub.calls)
        self.assertTrue(self.marker.exists())

    def test_slot_is_shared_and_blocks_stale_callers(self):
        with channel.locked(self.area):
            with self.assertRaises(BlockingIOError):
                panel.begin(self.root / 'two', FIRST)
        panel.begin(self.area, FIRST)
        with self.assertRaises(channel.ProtocolError):
            panel.begin(self.root / 'two', FIRST)
        with self.assertRaises(channel.ProtocolError):
            panel.close(self.root / 'two', FIRST)
        with self.assertRaises(channel.ProtocolError):
            panel.request(self.area, NEXT, b'["list"]')
        with self.assertRaises(channel.ProtocolError):
            panel.close(self.area, NEXT)
        panel.close(self.area, FIRST)
        panel.begin(self.root / 'two', FIRST)
        with self.assertRaises(channel.ProtocolError):
            panel.request(self.area, FIRST, b'["list"]')

    def test_partial_open_holds_the_slot(self):
        with patch('panel.repository', side_effect=OSError('mock failure')):
            with self.assertRaises(OSError):
                panel.begin(self.area, FIRST)
        self.assertTrue(self.marker.exists())
        with self.assertRaises(channel.ProtocolError):
            panel.begin(self.root / 'two', FIRST)

    def test_unfinished_attempt_cannot_be_closed(self):
        panel.begin(self.area, FIRST)
        channel.write(self.events / '000001.request', b'["list"]')
        with self.assertRaises(FileNotFoundError):
            panel.close(self.area, FIRST)
        self.assertTrue(self.marker.exists())

    def test_limit_denials_are_recorded(self):
        self.plan['actions'] = 2
        panel.begin(self.area, FIRST)
        raw = b'\xff\x00'
        self.assertIn('denied', panel.request(self.area, FIRST, raw)['result'])
        self.assertIn('denied', panel.request(self.area, FIRST, b'x' * 9000)['result'])
        self.assertEqual(panel.request(self.area, FIRST, b'["list"]')['denied'], 'budget exhausted')
        self.assertEqual(channel.read(self.events, '000001.request'), raw)
        self.assertEqual(len(channel.read(self.events, '000002.request')), 8193)
        receipt = panel.close(self.area, FIRST)
        self.assertEqual((receipt['actions'], receipt['used']), (3, 2))

    def test_pages_and_changed_response(self):
        panel.begin(self.area, FIRST)
        (self.stage / 'work/a.py').write_bytes(b'x' * 11000)
        page = self.action('read', 'a.py')
        after = self.action(*page['next'])
        self.assertEqual(json.loads(page['chunk'] + after['chunk']), 'x' * 11000)
        (self.events / '000001.response').unlink()
        channel.write(self.events / '000001.response', b'{}')
        with self.assertRaises(channel.ProtocolError):
            panel.close(self.area, FIRST)
        self.assertTrue(self.marker.exists())

    def test_closed_receipt_matches_transferred_bytes(self):
        panel.begin(self.area, FIRST)
        self.action('replace', 'a.py', 'one', 'two')
        self.action('delete', 'old')
        self.action('create', 'new', 'added')
        self.action('replace', 'decisions.md', 'old note\n', 'old note\nappended')
        receipt = panel.close(self.area, FIRST)
        self.assertIsNone(receipt['changes']['old'])
        self.assertEqual(panel.begin(self.area, NEXT)['prompt'], 'next')
        stage = self.area / 'stages' / NEXT
        self.assertEqual(panel.snapshot(stage / 'start'), {'a.py': b'two\n', 'new': b'added',
                                                            'decisions.md': b'old note\nappended'})
        self.assertFalse(list((stage / 'events').iterdir()))
        self.assertFalse(panel.close(self.area, NEXT)['changes'])

    def test_packet_cannot_redefine_receipt(self):
        panel.begin(self.area, FIRST)
        panel.close(self.area, FIRST)
        transfer = self.area / 'desk' / 'transfers' / FIRST
        (transfer / 'files/a.py').write_bytes(b'tampered')
        packet = panel.unpack(transfer, 'packet.json')
        files = panel.snapshot(transfer / 'files')
        packet.update(files=channel.index(files), delta=channel.delta(self.start, files))
        (transfer / 'packet.json').unlink()
        channel.write(transfer / 'packet.json', channel.encode(packet))
        with self.assertRaises(channel.ProtocolError):
            panel.begin(self.area, NEXT)
        self.assertFalse(self.marker.exists())

    def test_order_and_manifest(self):
        with channel.locked(self.area) as slot:
            with self.assertRaises(channel.ProtocolError):
                channel.claim(slot, self.area, self.plan, NEXT)
        for path in ('../x', '/elsewhere', '.git/config', '.flowguard/cache/task', 'a//b', 'x\\y'):
            with self.assertRaises(channel.ProtocolError):
                list(panel.allowed(self.start, {'extra': [path]}))


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Helpers)
    result = unittest.TestResult()
    suite.run(result)
    for test, details in result.failures + result.errors:
        print(test, details)
    print(f'Offline helper checks {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}')
    if not result.wasSuccessful() or result.skipped or result.testsRun == 0:
        raise SystemExit(1)
