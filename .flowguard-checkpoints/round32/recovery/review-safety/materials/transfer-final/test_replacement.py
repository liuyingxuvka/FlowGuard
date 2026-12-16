"""Only isolated synthetic fixtures. No Git commands, participant processes or real desk access."""
import ast
import json
from pathlib import Path
import runpy
import shutil
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parent
HOST = 'synthetic-host'
S, F, L, R, PRIOR = [f'{i:016x}' for i in (1, 2, 3, 100, 101)]


def setup_copy(root):
    audit = root / 'audit'
    for name in ('panel-v3/channel.py', 'panel-v3/panel.py', 'panel-v3/runtime.py',
                 'panel-v4/ledger.py', 'transfer-final/replacement.py', 'panel-score/review.py',
                 'panel-score/connect.py', '../proof/v1/offline-controller.py'):
        dst = audit / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE.parent / name, dst)
    sys.path.insert(0, str(audit / 'transfer-final'))
    import replacement as tool
    assert all(p.is_relative_to(root) for p in (tool.HERE, tool.BOOK, tool.V3, tool.SHARED,
                                                tool.panel.HERE, tool.ledger.HERE, tool.panel.WORK))
    # Pull only the pure packet check. No observer, execution sandbox or evaluator.
    connect = ModuleType('connect')
    connect.encode, connect.sha, connect.require = tool.encode, tool.sha, tool.require
    src = ast.parse((audit / 'panel-score/connect.py').read_text())
    src.body = [node for node in src.body if isinstance(node, ast.FunctionDef)
                and node.name == 'check_observation']
    exec(compile(src, '<check_observation>', 'exec'), connect.__dict__)
    with patch.dict(sys.modules, connect=connect):
        packet = runpy.run_path(str(audit / 'panel-score/review.py'))['packet']
    return tool, packet


def repository(root, start, carried=None):
    work = start if carried is None else carried
    t.panel.make(root, work)
    return {'base': sha(encode(t.panel.index(start)))[:40], 'head': sha(encode(t.panel.index(work)))[:40]}


def head(path, *args):
    assert args == ('rev-parse', 'HEAD')
    return sha(encode(t.panel.index(t.panel.snapshot(path.parent / 'start'))))[:40].encode()


def gate(area, job, raw):
    reply = t.panel.request(area, job, raw)
    return encode(reply), b'child_exit=0\nreaped_descendants=0\nfully_drained=True\n'


class Practice(unittest.TestCase):
    def setUp(self):
        self.area = area = t.V3 / 'synthetic'
        self.authority = b'Synthetic authority.'
        inputs = {'example.py': b'initial', 'decisions.md': self.authority}
        seed = dict(inputs, **{'example.py': b'seed'})
        for folder in ('desk/receipts', 'desk/transfers', 'materials/K1', 'stages', 'tmp'):
            (area / folder).mkdir(mode=0o700, parents=True)
        case = {'inputs': {}, 'extra': ['handover.md']}
        for phase, data in (('B-start', inputs), ('B-seeded', seed)):
            t.panel.make(area / 'materials/K1' / phase, data)
            case['inputs'][phase] = t.panel.index(data)
        for name in ('prompt2', 'prompt3'):
            t.write(area / 'materials/K1' / (name + '.txt'), name.encode())
            case[name] = sha(name.encode())
        order = [f'{i:016x}' for i in range(1, 85)]
        jobs = {j: dict(id=j, stage=3, case='K1', variant='ordinary', arm='B') for j in order}
        jobs[F].update(chain='trial', stage=2, takes_artifacts_from=None)
        jobs[L].update(chain='trial', takes_artifacts_from=F)
        plan = dict(format='panel-v3', mode='offline preparation; unregistered and unscored',
                    candidate={'stub': True}, actions=40, scripted_order=False,
                    order=order, jobs=jobs, cases={'K1': case})
        raw = encode(plan)
        self.pin = sha(raw)
        self.prepared = area / 'desk/prepared.json'
        t.write(self.prepared, raw)
        t.write(area / 'desk/prepared.sha256', (self.pin + '\n').encode())
        self.desk = t.ledger.Desk(t.BOOK, gate)
        self.close(PRIOR, 'prior', role='probe')
        t.write(t.HERE / 'register.json', encode(dict(area=area.name, plan=self.pin, prior_jobs=[PRIOR])))
        self.close(S, 'seed')

    def tearDown(self):
        for folder in (self.area, t.BOOK, t.SHARED, t.ARCHIVE, t.READER):
            if folder.exists():
                shutil.rmtree(folder)
        (t.HERE / 'register.json').unlink()

    def close(self, job, actor, edit=None, role=None, refused=None):
        book = self.desk
        book.reserve(job, HOST, self.area.name if not role else None, auxiliary=role)
        if refused:
            with self.assertRaises(t.ledger.ProtocolError):
                book.bind(job, refused)
        token = book.bind(job, actor)
        if not role:
            def send(*parts):
                return json.loads(book.exchange(token['ticket'], encode(parts)))
            send('task')
            send('list')
            if edit:
                self.assertEqual(send('create', 'handover.md', edit)['result']['created'], 'handover.md')
            send('final', 'synthetic answer')
        stop = dict(source='operator-reviewed platform status', job=job,
                    observed=dict(id=actor, status='completed', turn_ended=True),
                    evidence_ref='scripting fixture', other_live_workers=0)
        return book.close(job, encode(stop))

    def fault(self, job):
        return dict(job=job, plan=self.pin, receipt_sha256=sha(encode(self.desk.check(job))),
                    cause='review_channel_failure' if job == R else 'environment_mismatch',
                    reason='Synthetic failure.', evidence_ref='exercise-1', evidence='synthetic diagnostic',
                    facility_only=True, no_later_dispatch=True, same_input_verified=True, other_live_workers=0)

    def park(self, job):
        result = t.run('park', job, HOST, self.fault(job))
        proof = result['mapping_sha256']
        self.assertEqual(result['status'], 'parked')
        self.assertEqual(result, t.run('verify', job, proof))
        self.refuse('verify', job, 'a' * 64)
        self.refuse('finish', job, proof, clear=True)
        return proof

    def finish(self, job, proof):
        self.assertEqual(t.run('verify', job, proof)['status'], 'closed-unconfirmed')
        self.refuse('finish', job, proof)
        report = t.run('finish', job, proof, clear=True)
        self.assertEqual(report['status'], 'sealed')
        self.assertNotEqual(report['old_actor'], report['replacement']['actor'])
        self.refuse('finish', job, proof, clear=True)
        self.refuse('park', job, HOST, self.fault(job))
        self.assertEqual(t.run('verify', job, proof), report)

    def refuse(self, *args, **kw):
        with self.assertRaises((t.ledger.ProtocolError, OSError, ValueError, AssertionError, KeyError)):
            t.run(*args, **kw)

    def reviewer(self):
        t.READER.mkdir(mode=0o700)
        sources = dict(task=b'prompt3', authority=self.authority, answer=b'synthetic answer')
        link = dict(case='K1', stage=3, receipt_sha256=sha(encode(self.desk.check(S))),
                    source_digests={k: sha(v) for k, v in sources.items()}, snapshot_manifest_sha256='stub',
                    source_available=True, answer_received=True)
        obs = dict(case='K1', snapshot_manifest_sha256='stub', phase='offline_behavior_only',
                   submission_receipt_sha256=link['receipt_sha256'], full_trial_grade=None,
                   observation='synthetic', checks=[])
        public, private = packet(link, obs, sources, [(k, 0, len(v)) for k, v in sources.items()],
                                 blinding='reviewed')
        doc = dict(job=R, subject=S, prior_jobs=sorted(t.names(t.BOOK / 'jobs')), plan=self.pin,
                   receipt_sha256=link['receipt_sha256'], packet_sha256=private['packet_sha256'])
        for suffix, obj in (('.json', doc), ('.public.json', public), ('.private.json', private)):
            t.write(t.READER / (R + suffix), encode(obj))
        self.close(R, 'reader', role='reviewer')

    def test_all_stage_positions(self):
        seed = self.park(S)
        self.close(S, 'seed2', refused='seed')
        self.finish(S, seed)
        self.close(F, 'first', edit='rejected transfer')
        first = self.park(F)
        prior_copy = t.ARCHIVE / F / 'attempt/transfer/files/handover.md'
        self.assertEqual(prior_copy.read_text(), 'rejected transfer')
        source = self.close(F, 'first2', edit='actual transfer', refused='first')
        self.finish(F, first)
        target = self.close(L, 'last')
        self.assertEqual(source['final_tree'], target['incoming'])
        last = self.park(L)
        target2 = self.close(L, 'last2', refused='last')
        self.assertEqual(target2['incoming'], target['incoming'])
        self.assertEqual(target2['predecessor_receipt'], sha(encode(source)))
        self.assertEqual((self.area / 'stages' / L / 'start/handover.md').read_text(), 'actual transfer')
        self.finish(L, last)
        self.assertEqual(t.run('verify', F, first)['status'], 'sealed')
        self.assertEqual(sha(self.prepared.read_bytes()), self.pin)

    def test_reviewer_only(self):
        original = t.digest(t.BOOK / 'jobs' / S)
        self.reviewer()
        self.refuse('park', S, HOST, self.fault(S))
        self.refuse('park', R, HOST, dict(self.fault(R), cause='participant_channel_failure'))
        proof = self.park(R)
        self.close(R, 'reader2', role='reviewer', refused='reader')
        self.finish(R, proof)
        self.assertEqual(t.digest(t.BOOK / 'jobs' / S), original)
        self.close(F, 'first')
        self.assertEqual(t.run('verify', R, proof)['status'], 'sealed')
        public = t.READER / (R + '.public.json')
        public.unlink()
        t.write(public, encode({'stage': 3}))
        self.refuse('verify', R, proof)

    def test_explicit_evidence(self):
        row = self.fault(S)
        for changes in (dict(cause='answer_wrong'), dict(cause='budget_exhausted'),
                        dict(cause='review_channel_failure'), dict(evidence=' '), dict(reason=''),
                        dict(evidence_ref=''), dict(other_live_workers=False), dict(no_later_dispatch=False),
                        dict(facility_only=False), dict(same_input_verified=False), dict(receipt_sha256='bad')):
            self.refuse('park', S, HOST, dict(row, **changes))
        self.refuse('park', S, 'other', row)
        self.refuse('park', '../job', HOST, row)
        self.assertFalse(t.ARCHIVE.exists())

    def test_later_or_incomplete(self):
        row = self.fault(S)
        for root in (t.SHARED, self.area / 'desk', t.BOOK):
            path = root / 'active.json'
            path.symlink_to('missing')
            self.refuse('park', S, HOST, row)
            path.unlink()
        with t.held(t.SHARED):
            self.refuse('park', S, HOST, row)
        self.close(F, 'first')
        self.refuse('park', S, HOST, row)
        stage = self.area / 'stages' / L
        stage.mkdir()
        self.refuse('park', F, HOST, self.fault(F))
        self.assertFalse(t.ARCHIVE.exists())

    def test_unsafe_and_mutated_paths(self):
        row = self.fault(S)
        stage = self.area / 'stages' / S
        extra = stage / 'work/.git'
        extra.symlink_to(stage, target_is_directory=True)
        self.refuse('park', S, HOST, row)
        extra.unlink()
        extra.hardlink_to(stage / 'prompt.txt')
        self.refuse('park', S, HOST, row)
        extra.unlink()
        t.ARCHIVE.symlink_to(self.area)
        self.refuse('park', S, HOST, row)
        t.ARCHIVE.unlink()
        (self.area / 'materials/K1/B-seeded/example.py').write_bytes(b'changed')
        self.refuse('park', S, HOST, row)
        self.assertFalse(t.ARCHIVE.exists())

    def test_conflicting_review_positions(self):
        self.reviewer()
        other = 'a' * 16
        doc = t.load(t.READER / (R + '.json'))
        t.write(t.READER / (other + '.json'), encode(dict(doc, job=other)))
        for suffix in ('.public.json', '.private.json'):
            t.write(t.READER / (other + suffix), (t.READER / (R + suffix)).read_bytes())
        self.close(other, 'reader3', role='reviewer')
        self.refuse('park', other, HOST, self.fault(other) | {'cause': 'review_channel_failure'})
        self.assertFalse(t.ARCHIVE.exists())

    def test_mapping_bytes(self):
        proof = self.park(S)
        path = t.ARCHIVE / S / 'mapping.json'
        data = path.read_bytes()
        path.unlink()
        t.write(path, data + b' ')
        self.refuse('verify', S, proof)

    def test_broken_predecessor(self):
        self.close(F, 'first', edit='staged')
        self.close(L, 'last')
        row = self.fault(L)
        (self.area / 'desk/transfers' / F / 'files/handover.md').write_bytes(b'changed')
        self.refuse('park', L, HOST, row)
        self.assertFalse(t.ARCHIVE.exists())

    def test_old_tamper_blocks(self):
        proof = self.park(S)
        (t.ARCHIVE / S / 'attempt/stage/work/example.py').write_bytes(b'changed')
        self.refuse('verify', S, proof)

    def test_partial_move_stays_blocked(self):
        row = self.fault(S)
        rename = Path.rename
        def fail(path, dest):
            if dest.name == 'outer':
                raise OSError('Synthetic interruption')
            return rename(path, dest)
        with patch.object(Path, 'rename', fail):
            self.refuse('park', S, HOST, row)
        self.assertTrue((t.BOOK / 'jobs' / S / 'receipt.json').is_file())
        self.assertTrue((t.ARCHIVE / S / 'attempt/inner.json').is_file())
        with self.assertRaises(t.ledger.ProtocolError):
            self.desk.reserve(S, HOST, self.area.name)
        self.refuse('park', S, HOST, row)


if __name__ == '__main__':
    if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit('Run via python3 -I -B')
    with TemporaryDirectory(dir=SOURCE, prefix='synthetic-replacement-') as tmp:
        t, packet = setup_copy(Path(tmp))
        encode, sha = t.encode, t.sha
        t.panel.repository = repository
        t.panel.git = head
        t.panel.new_runtime = lambda area, plan: None
        cases = unittest.defaultTestLoader.getTestCaseNames(Practice)
        for name in cases:
            instance = Practice(name)
            instance.setUp()
            try:
                getattr(instance, name)()
            finally:
                instance.tearDown()
        print(f'Synthetic checks passed {len(cases)}')
