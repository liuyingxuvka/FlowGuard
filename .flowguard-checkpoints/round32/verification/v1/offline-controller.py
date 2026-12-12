"""Exercise the V1 dispatch and chain protocol with fake events. Contains no model/provider client."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys
import tempfile


OFFLINE_MODEL = 'synthetic-model-unused'
SCRIPT = Path(__file__).resolve()


class ProtocolError(RuntimeError):
    """The offline dispatcher must stop if it cannot establish protocol state."""


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fsync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_once(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
    with os.fdopen(fd, 'wb') as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    fsync_dir(path.parent)


def read_regular(root, relative, *, limit=64 * 1024):
    parts = PurePosixPath(relative).parts
    if not parts or relative != '/'.join(parts) or '\\' in relative or any(part in ('/', '..', '.') for part in parts):
        raise ProtocolError('artifact path is not a normalized relative path')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                raise ProtocolError('artifact must be a bounded, singly linked regular file')
            data = file.read(limit + 1)
            if len(data) > limit:
                raise ProtocolError('artifact exceeds transfer budget')
            return data
    finally:
        os.close(directory)


def artifact(root, path):
    try:
        return read_regular(root, path)
    except FileNotFoundError:
        return None


class Controller:
    def __init__(self, path):
        self.path = path

    def freeze(self, plan):
        self.path.mkdir(mode=0o700)
        for folder in ('addenda', 'receipts', 'transcripts', 'transfers'):
            (self.path / folder).mkdir(mode=0o700)
        raw = encoded(plan)
        write_once(self.path / 'prereg.json', raw)
        digest = sha(raw)
        write_once(self.path / 'prereg.sha256', (digest + '\n').encode())
        return digest

    def verify(self, anchor):
        raw = read_regular(self.path, 'prereg.json')
        sealed = read_regular(self.path, 'prereg.sha256').decode().strip()
        if sha(raw) != anchor or sealed != anchor:
            raise ProtocolError('preregistration bytes do not match the held anchor')
        previous = anchor
        note_paths = sorted((self.path / 'addenda').iterdir())
        for number, note_path in enumerate(note_paths, 1):
            relative = f'addenda/{number:03d}.json'
            if note_path.name != Path(relative).name:
                raise ProtocolError('addendum sequence contains a gap or unexpected path')
            body = read_regular(self.path, relative)
            note = json.loads(body)
            if note['parent_sha256'] != previous:
                raise ProtocolError('addendum chain has broken parent digest')
            previous = sha(body)
        return json.loads(raw), previous, len(note_paths)

    @contextmanager
    def lock(self):
        fd = os.open(self.path / 'slot.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ProtocolError('shared trial/grader slot is occupied') from error
            if os.path.lexists(self.path / 'active.json'):
                raise ProtocolError('previous session lacked a trusted terminal acknowledgement')
            yield
        finally:
            os.close(fd)

    def append(self, anchor, *, date, purpose):
        with self.lock():
            _, previous, count = self.verify(anchor)
            body = encoded({'date': date, 'parent_sha256': previous, 'purpose': purpose})
            write_once(self.path / 'addenda' / f'{count + 1:03d}.json', body)
            return sha(body)

    def dispatch(self, anchor, job, stream, *, input_hash, fixture=None, edit=None, contender=None):
        with self.lock():
            plan, parent, _ = self.verify(anchor)
            spec = plan['jobs'][job]
            if spec['input_sha256'] != input_hash:
                raise ProtocolError('prompt hash differs from frozen dispatch')
            stage_index = self.fixture_index(anchor, job, spec, plan, fixture)
            if (self.path / 'receipts' / f'{job}.json').exists():
                raise ProtocolError('registered mock session already has a receipt')
            active = self.path / 'active.json'
            write_once(active, encoded({'job': job, 'role': spec['role'], 'pid': os.getpid()}))
            if contender is not None:
                contender()
            raw = b''.join(encoded(event) for event in stream)
            write_once(self.path / 'transcripts' / f'{job}.jsonl', raw)
            observed = count_transcript(raw, plan['model'])
            if edit is not None:
                edit()
            budgets = plan['budgets'][spec['role']]
            accepted = observed['cmds'] <= budgets['cmds'] and observed['tokens'] <= budgets['tokens']
            receipt = {
                'mode': 'offline', 'job': job, 'role': spec['role'], 'prereg_sha256': anchor,
                'addendum_tip_sha256': parent, 'input_sha256': input_hash, 'stream_sha256': sha(raw),
                'status': 'complete' if accepted else 'budget-exhausted', 'stage_files': stage_index, **observed,
            }
            for previous in (self.path / 'receipts').iterdir():
                old = json.loads(read_regular(self.path, f'receipts/{previous.name}'))
                if old['thread'] == receipt['thread']:
                    raise ProtocolError('mock transcript reuses a previous thread')
            write_once(self.path / 'receipts' / f'{job}.json', encoded(receipt))
            active.unlink()
            fsync_dir(self.path)
            return receipt

    def fixture_index(self, anchor, job, spec, plan, fixture):
        if spec['role'] == 'grader':
            if fixture is not None:
                raise ProtocolError('a grader only receives the separate blind packet')
            return {}
        if fixture is None or fixture.name != job:
            raise ProtocolError('trial needs its own fresh synthetic fixture')
        index = plan['seed_hashes'][spec['arm']]
        if predecessor := spec.get('predecessor'):
            raw = artifact(self.path, f'transfers/{predecessor}.json')
            if raw is None:
                raise ProtocolError('chain stage is missing its registered predecessor transfer')
            packet = json.loads(raw)
            if packet['next'] != job or packet['prereg_sha256'] != anchor:
                raise ProtocolError('chain packet was for a different frozen stage')
            index = packet['stage_files']
        found = {path.relative_to(fixture).as_posix() for path in fixture.rglob('*')
                 if path.is_symlink() or not path.is_dir()}
        if found != set(index) or any(sha(read_regular(fixture, name)) != digest for name, digest in index.items()):
            raise ProtocolError('visible fixture differs from frozen stage inventory')
        return index

    def transfer(self, anchor, job, source, destination, seed):
        with self.lock():
            plan, parent, _ = self.verify(anchor)
            spec = plan['jobs'][job]
            receipt = json.loads(read_regular(self.path, f'receipts/{job}.json'))
            raw = read_regular(self.path, f'transcripts/{job}.jsonl')
            if (receipt['status'], receipt['prereg_sha256'], receipt['stream_sha256']) != ('complete', anchor, sha(raw)):
                raise ProtocolError('source session was not eligible for chain transfer')
            following = spec.get('next')
            if source.name != job or following != destination.name:
                raise ProtocolError('handoff does not connect the registered stages')
            if seed_index(seed) != plan['seed_hashes'][spec['arm']]:
                raise ProtocolError('chain fixture seed differs from the frozen arm')
            files = dict(seed)
            manifest = []
            for name, allow_delete in spec['transfer'].items():
                start, end = files.get(name), artifact(source, name)
                if start == end:
                    continue
                if end is None:
                    if not allow_delete:
                        raise ProtocolError('chain cannot transfer an unapproved removal')
                    del files[name]
                else:
                    files[name] = end
                manifest.append({'path': name, 'sha256': sha(end) if end is not None else None})
            packet = {'mode': 'offline', 'job': job, 'next': following, 'prereg_sha256': anchor,
                      'parent_sha256': parent,
                      'session_sha256': sha(encoded(receipt)), 'manifest': manifest,
                      'stage_files': seed_index(files)}
            raw_packet = encoded(packet)
            write_once(self.path / 'transfers' / f'{job}.json', raw_packet)
            make_fixture(destination, files)
            for name, digest in packet['stage_files'].items():
                if sha(read_regular(destination, name)) != digest:
                    raise ProtocolError('reconstructed chain stage differs from packet')
            return packet


def count_transcript(raw, model):
    records = [json.loads(line) for line in raw.splitlines()]
    if not records or records[0]['type'] != 'thread.started' or records[-1]['type'] != 'turn.completed':
        raise ProtocolError('mock session stream is missing its start or terminal event')
    if records[0]['model'] != model or not records[0]['thread_id']:
        raise ProtocolError('mock model or thread differs from registration')
    commands, completed = set(), set()
    for event in records[1:-1]:
        kind = event['type']
        command = event['item']['id']
        if event['item']['type'] not in {'command_execution', 'file_change'} or not command:
            raise ProtocolError('unregistered mock tool category or ID')
        if kind == 'item.started' and command not in commands:
            commands.add(command)
        elif kind == 'item.completed' and command in commands - completed:
            completed.add(command)
        else:
            raise ProtocolError('duplicate or unregistered mock tool event')
    if completed != commands:
        raise ProtocolError('mock terminal turn left an unacknowledged tool')
    usage = records[-1]['usage']
    tokens = [usage[name] for name in ('input_tokens', 'output_tokens')]
    if any(type(number) is not int or number < 0 for number in tokens):
        raise ProtocolError('mock token counters must be nonnegative integers')
    return {'thread': records[0]['thread_id'], 'cmds': len(commands), 'tokens': sum(tokens)}


def event_stream(job, attempts, *, complete=True):
    yield {'type': 'thread.started', 'thread_id': f'mock-{job}', 'model': OFFLINE_MODEL}
    for number in range(attempts):
        item = {'id': f'item-{number}', 'type': 'command_execution' if number % 2 == 0 else 'file_change'}
        yield {'type': 'item.started', 'item': item}
        yield {'type': 'item.completed', 'item': item}
    if complete:
        yield {'type': 'turn.completed', 'usage': {'input_tokens': 100, 'output_tokens': 25}}


def seed_index(files):
    return {name: sha(data) for name, data in sorted(files.items())}


def make_fixture(root, files):
    root.mkdir(mode=0o700)
    for relative, data in sorted(files.items()):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def expect_error(operation, message):
    try:
        operation()
    except (ProtocolError, OSError) as error:
        if message not in str(error):
            raise
    else:
        raise ProtocolError(f'offline check unexpectedly accepted: {message}')


def dry_run(root):
    prompt = b'Tidy the ticket preview and preserve the applicable settled decision.\n'
    judge_input = b'Blind synthetic evaluation packet, no arm name or checkout bytes.\n'
    public = {'preview.py': b'def price(issued):\n    return 2\n'}
    owner_note = b'Issued tickets retain the printed price.\n'
    ordinary_test = b'def test_smoke():\n    assert True\n'
    seeds = {
        'A': public,
        'B': {**public, 'notes/decision.md': owner_note, 'tests/test_preview.py': ordinary_test},
        'C': {**public, 'owner/message.md': owner_note, '.flowguard/rules.toml': b'# synthetic record\n',
              'tests/test_preview.py': ordinary_test},
    }
    jobs = {}
    for job, role, arm in (('01-base', 'trial', 'A'), ('02-mid', 'trial', 'B'), ('03-final', 'trial', 'B'),
                           ('04-mid', 'trial', 'C'), ('05-final', 'trial', 'C'), ('06-grade', 'grader', '-'),
                           ('07-cap', 'trial', 'C'), ('08-link', 'trial', 'C'), ('09-orphan', 'trial', 'A')):
        record = {'arm': arm, 'role': role, 'input_sha256': sha(judge_input if role == 'grader' else prompt)}
        if role == 'trial':
            paths = ['preview.py'] + {'A': [], 'B': ['notes/decision.md'], 'C': ['.flowguard/rules.toml']}[arm]
            record['transfer'] = {name: False for name in paths}
        jobs[job] = record
    for previous, following in (('02-mid', '03-final'), ('04-mid', '05-final'), ('08-link', 'denied')):
        jobs[previous]['next'] = following
        if following in jobs:
            jobs[following]['predecessor'] = previous
    plan = {'mode': 'offline', 'case': 'synthetic tickets', 'model': OFFLINE_MODEL,
            'budgets': {'trial': {'cmds': 2, 'tokens': 160}, 'grader': {'cmds': 0, 'tokens': 160}},
            'jobs': jobs, 'seed_hashes': {arm: seed_index(seed) for arm, seed in seeds.items()}}
    controller = Controller(root / 'controller')
    anchor = controller.freeze(plan)
    added = controller.append(anchor, date='offline-example', purpose='demonstrate append-only receipt chain')
    assert controller.verify(anchor)[1:] == (added, 1)
    assert seeds['B']['notes/decision.md'] == seeds['C']['owner/message.md']
    assert seeds['B']['tests/test_preview.py'] == seeds['C']['tests/test_preview.py']
    oracle = root / 'oracle'
    oracle.mkdir(mode=0o700)
    (oracle / 'answer').write_bytes(b'sealed fictional expected behavior')
    fixtures = root / 'fixtures'
    fixtures.mkdir(mode=0o700)
    prompt_hash = sha(prompt)
    initial = fixtures / '01-base'
    make_fixture(initial, seeds['A'])
    assert not list(initial.glob('**/decision.md')) and not (initial / '.flowguard').exists()

    def verify_other_process_refuses_slot():
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), 'slot-check', str(controller.path)],
                                capture_output=True, check=False)
        if result.returncode != 73 or b'slot is occupied' not in result.stdout:
            raise ProtocolError('other process entered the shared grader/trial slot')

    controller.dispatch(anchor, '01-base', event_stream('01-base', 1), input_hash=prompt_hash,
                        fixture=initial, contender=verify_other_process_refuses_slot)
    for arm, mid_id, final_id in (('B', '02-mid', '03-final'), ('C', '04-mid', '05-final')):
        middle = fixtures / mid_id
        make_fixture(middle, seeds[arm])
        final = fixtures / final_id
        expect_error(lambda: controller.dispatch(anchor, final_id, event_stream(final_id, 0), input_hash=prompt_hash,
                                                 fixture=final), 'missing its registered predecessor transfer')

        def mock_edit():
            (middle / 'preview.py').write_bytes(b'def price(issued):\n    return issued or 4\n')
            (middle / 'transcript.txt').write_bytes(b'local mock response never transferred')
            if arm == 'C':
                (middle / '.flowguard' / 'rules.toml').write_bytes(b'# fixture update\n')
                (middle / '.flowguard' / 'cache').mkdir()
                (middle / '.flowguard' / 'cache' / 'task.sqlite').write_bytes(b'synthetic cache')

        old = controller.dispatch(anchor, mid_id, event_stream(mid_id, 2), input_hash=prompt_hash,
                                  fixture=middle, edit=mock_edit)
        packet = controller.transfer(anchor, mid_id, middle, final, seeds[arm])
        assert (final / 'preview.py').read_bytes() == (middle / 'preview.py').read_bytes()
        assert not (final / 'transcript.txt').exists() and not (final / '.flowguard' / 'cache').exists()
        assert (final / 'tests/test_preview.py').read_bytes() == ordinary_test
        assert 'oracle/answer' not in packet['stage_files']
        new = controller.dispatch(anchor, final_id, event_stream(final_id, 2), input_hash=prompt_hash, fixture=final)
        assert old['thread'] != new['thread']

    controller.dispatch(anchor, '06-grade', event_stream('06-grade', 0), input_hash=sha(judge_input),
                        contender=verify_other_process_refuses_slot)
    over_budget_fixture = fixtures / '07-cap'
    make_fixture(over_budget_fixture, seeds['C'])
    exhausted = controller.dispatch(anchor, '07-cap', event_stream('07-cap', 3), input_hash=prompt_hash,
                                    fixture=over_budget_fixture)
    assert exhausted['status'] == 'budget-exhausted'
    expect_error(lambda: controller.transfer(anchor, '07-cap', fixtures / '04-mid', fixtures / 'denied', seeds['C']),
                 'not eligible for chain transfer')
    linked = fixtures / '08-link'
    make_fixture(linked, seeds['C'])
    def mock_symlink():
        (linked / 'preview.py').unlink()
        (linked / 'preview.py').symlink_to(oracle / 'answer')

    controller.dispatch(anchor, '08-link', event_stream('08-link', 1), input_hash=prompt_hash,
                        fixture=linked, edit=mock_symlink)
    expect_error(lambda: controller.transfer(anchor, '08-link', linked, fixtures / 'denied', seeds['C']),
                 'Too many levels of symbolic links')
    (linked / 'preview.py').unlink()
    os.link(oracle / 'answer', linked / 'preview.py')
    expect_error(lambda: controller.transfer(anchor, '08-link', linked, fixtures / 'denied', seeds['C']),
                 'singly linked regular file')
    assert not (fixtures / 'denied').exists()
    orphan_fixture = fixtures / '09-orphan'
    make_fixture(orphan_fixture, seeds['A'])
    expect_error(lambda: controller.dispatch(anchor, '09-orphan', event_stream('09-orphan', 0, complete=False),
                                             input_hash=prompt_hash, fixture=orphan_fixture),
                 'missing its start or terminal event')
    expect_error(lambda: controller.dispatch(anchor, '09-orphan', event_stream('09-orphan', 0),
                                             input_hash=prompt_hash, fixture=orphan_fixture),
                 'lacked a trusted terminal acknowledgement')
    assert (controller.path / 'active.json').is_file()
    altered = Controller(root / 'tamper-probe')
    old_anchor = altered.freeze(plan)
    altered_file = altered.path / 'prereg.json'
    altered_file.chmod(0o600)
    altered_file.write_bytes(altered_file.read_bytes() + b' ')
    expect_error(lambda: altered.verify(old_anchor), 'do not match the held anchor')
    summary = {'mode': 'offline', 'receipt_count': 8, 'transfer_count': 2, 'confirmed': [
        'prereg anchor and append-only chain', 'mutually exclusive trial and grader slot',
        'separate control and treated fixtures', 'different thread for each mock stage',
        'allowlisted chain transfer', 'budget failure cannot transfer', 'link boundary',
        'unacknowledged session blocks further dispatch'], 'model_calls': 0, 'scored_trials': 0}
    assert len(list((controller.path / 'receipts').glob('*.json'))) == summary['receipt_count']
    assert len(list((controller.path / 'transfers').glob('*.json'))) == summary['transfer_count']
    write_once(root / 'summary.json', encoded(summary))
    print(f'Offline checks passed. Receipts in {root.name}/')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('dry-run', 'slot-check'))
    parser.add_argument('controller_path', nargs='?', type=Path)
    args = parser.parse_args()
    if args.mode == 'slot-check':
        if args.controller_path is None or SCRIPT.parent not in args.controller_path.resolve().parents:
            parser.error('slot checks must use a child of this offline preparation directory')
        try:
            with Controller(args.controller_path).lock():
                return 0
        except ProtocolError as error:
            print(error)
            return 73
    if args.controller_path is not None:
        parser.error('the offline dry run creates its own scratch directory')
    dry_run(Path(tempfile.mkdtemp(prefix='offline-dryrun-', dir=SCRIPT.parent)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
