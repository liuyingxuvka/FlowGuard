"""Local helper tests with invented bytes. Never launch a sandbox, Git, pytest, or a model."""

import json
from pathlib import Path
import tempfile
import sys
import tomllib
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channel
import panel
from runtime import Runtime, check_reaping, stdin_payload, work_label, work_path
from selfcheck import fold_evidence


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
        runner.scratch = self.root / 'scratch'
        runner.runtime, runner.source, runner.venv = (self.root / k for k in ('base', 'product', 'env'))
        runner.packages = runner.venv / 'lib' / 'python3' / 'site-packages'
        runner.python = runner.executable = runner.runtime / 'bin' / 'dummy-python'
        app = self.root / 'fixture'
        for path in (runner.scratch, runner.source / 'flowguard', runner.packages, runner.python.parent, app):
            path.mkdir(parents=True)
        runner.python.touch()
        runner.version = 'unused'
        sent, launchers, workers = [], [], []

        def no_exec(command, **options):
            sent.append(options['input'])
            env = options['env']
            home = Path(env['HOME'])
            launchers.append(home)
            self.assertTrue(home.is_dir() and Path(env['CODEX_HOME']).parent == home)
            self.assertTrue(all(env[k] == str(home) for k in ('XDG_STATE_HOME', 'XDG_DATA_HOME')))
            self.assertTrue(all(env[k] == str(home / 'tmp') for k in ('TMPDIR', 'TMP', 'TEMP')))
            self.assertTrue(Path(env['TMPDIR']).is_dir())
            self.assertFalse(Path(env['CODEX_HOME']).is_relative_to(Path(env['TMPDIR'])))
            policy, = (item for item in command if item.startswith('permissions.v1-rehearsal.filesystem='))
            allow = tomllib.loads('allowed=' + policy.split('=', 1)[1])['allowed']
            setting, = (item for item in command if item.startswith('shell_environment_policy.set='))
            worker_env = tomllib.loads('worker=' + setting.split('=', 1)[1])['worker']
            workers.append(Path(worker_env['HOME']))
            self.assertNotEqual(workers[-1], home)
            self.assertEqual(allow[str(workers[-1])], 'write')
            self.assertFalse(any(home.is_relative_to(Path(key)) for key in allow if key.startswith('/')))
            self.assertNotIn(str(runner.source), allow)
            self.assertNotIn(str(runner.venv), allow)
            if '-S' in command:
                self.assertNotIn(str(runner.source / 'flowguard'), allow)
            else:
                self.assertEqual(allow[str(runner.source / 'flowguard')], 'read')
                mirror = runner.sandbox_python()[0]
                self.assertEqual((mirror / 'modules/flowguard').resolve(), runner.source / 'flowguard')
            Path(command[command.index('--receipt') + 1]).write_text(
                'child_exit=0\nreaped_descendants=2\nfully_drained=True\n')
            options['stdout'].write(b'{}')
            return type('Finished', (), {'returncode': 0})

        with patch('runtime.subprocess.run', no_exec):
            runner.run(app, 'guard', 'new-task', '-', task=TASK)
            runner.run(app, 'guard', 'show', '--last')
            runner.run(app, 'ordinary')
            for args, payload in ((('new-task', '-'), {}), (('show', '--last'), {'task': TASK}),
                                  (('new-task', '--task', 'override'), {}),
                                  (('new-task', '-'), {'seed': TASK, 'task': TASK})):
                with self.assertRaises(ValueError):
                    runner.run(app, 'guard', *args, **payload)
            with self.assertRaisesRegex(ValueError, 'covers the product checkout'):
                runner.run(self.root, 'guard', 'show', '--last')
            with self.assertRaisesRegex(ValueError, 'private launcher files'):
                runner.run(runner.scratch, 'version')
        self.assertEqual(sent, [TASK, b'', b''])
        self.assertEqual(len(set(launchers + workers)), 6)
        self.assertFalse(any(path.exists() for path in launchers + workers))
        self.assertEqual(work_path(work_label(app)), app)
        self.assertTrue(work_label(app).startswith('$WORK/'))

    def test_reaping_proof(self):
        receipt = 'child_exit=0\nreaped_descendants=2\nfully_drained=True\n'
        self.assertEqual(check_reaping(receipt, 0), 2)
        for invalid in (receipt.replace('child_exit=0', 'child_exit=1'), receipt.replace('True', 'False'),
                        receipt.replace('=2', '=-2'), receipt + 'fully_drained=True\n'):
            with self.assertRaises(RuntimeError):
                check_reaping(invalid, 0)

    def test_frozen_ordinary_fixture_change_is_only_for_k2_before_the_task(self):
        a, b = [{'tests/conftest.py': value} for value in panel.BADGE_FIXTURE]
        panel.validate_seed('K2', a, b)
        for job, old, new in [('K3', a, b), ('K2', a, a), ('K2', {}, b), ('K2', a, {**b, 'pyproject.toml': 'x'})]:
            with self.assertRaises(channel.ProtocolError):
                panel.validate_seed(job, old, new)

    def test_startup_edits_and_transfer_denied(self):
        work = self.root / 'work'
        protected = channel.ACTIVATION | {'tests/conftest.py', 'pytest.ini'}
        initial = {name: b'original' for name in protected}
        channel.make(work, initial)
        for name in protected:
            for action in (['replace', name, 'original', 'other'], ['delete', name], ['create', name, 'other']):
                reply = panel.operation(action, self.stub, work, self.root, initial, protected, 'C', TASK)
                self.assertEqual(reply, {'denied': 'startup files are read-only'})
            altered = {**initial, name: b'changed'}
            with self.assertRaises(channel.ProtocolError):
                channel.validate_files(initial, altered, protected)
        self.assertEqual(panel.snapshot(work), initial)
        reply = panel.operation(['create', 'setup.cfg', 'other'], self.stub, work,
                                self.root, initial, protected | {'setup.cfg'}, 'C', TASK)
        self.assertIn('denied', reply)
        self.assertFalse((work / 'setup.cfg').exists())
        self.assertEqual(panel.operation(['read', 'AGENTS.md'], self.stub, work, self.root,
                                         initial, protected, 'C', TASK), 'original')

    def test_balanced_inputs(self):
        a = {'app.py': b'code', 'tests/test_app.py': b'public'}
        b = {**a, 'decisions.md': b'owner words', 'tests/test_policy.py': b'policy'}
        c = {**b, **{name: b'installed' for name in channel.ACTIVATION}, '.flowguard/rules.toml': b'rule'}
        proof = channel.shared_inputs(a, b, c)
        self.assertEqual(proof['notes'], channel.sha(b['decisions.md']))
        self.assertEqual(set(proof['tests']), {'tests/test_policy.py', 'tests/test_app.py'})
        for name in ('decisions.md', 'tests/test_policy.py', 'tests/test_hidden_hint.py', 'app.py'):
            with self.assertRaises(channel.ProtocolError):
                channel.shared_inputs(a, b, {**c, name: b'changed'})

    def test_fold_needs_full_count_and_original_text(self):
        brief = 'rule.Q602 (AI summary): other; +1 more: python -m flowguard show rules'
        target = 'rule.Q601:\n    summary (from decisions.md): target text\n'
        full = target + 'rule.Q602:\n    other'
        rules = '[rule.Q601]\ntext="target text"\n[rule.Q602]\ntext="other"'
        def check(short=brief, catalog=full, single=target, notes='target text'):
            return fold_evidence(short, catalog, single, rules, notes, 'mock')['folded']
        self.assertTrue(check())
        self.assertFalse(check(short=brief.replace('Q602', 'Q601')))
        self.assertFalse(check(short=brief.replace('+1', '+2')))
        self.assertFalse(check(short='unrelated'))
        self.assertFalse(check(catalog=full.replace('Q601', 'Q603')))
        self.assertFalse(check(single=target.replace('target text', 'incorrect')))
        self.assertFalse(check(notes='absent'))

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

    def test_handover_checks_startup_and_task_hashes(self):
        panel.begin(self.area, FIRST)
        receipt = panel.close(self.area, FIRST)
        self.assertEqual(receipt['startup'], channel.startup_index(self.start))
        for field, value in (('prompt', 'changed'), ('startup', {'AGENTS.md': 'extra'}), ('used', 8)):
            with self.assertRaises(channel.ProtocolError):
                channel.transfer_packet(self.plan, FIRST, NEXT, self.start, self.start,
                                        {**receipt, field: value}, set(self.start))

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
