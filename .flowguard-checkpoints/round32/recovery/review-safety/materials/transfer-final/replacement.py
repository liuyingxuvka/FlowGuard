"""V1 coordinator only. Archive a closed attempt and verify one manual replacement."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys

HERE = Path(__file__).absolute().parent
V4 = HERE.parent / 'panel-v4'
V3 = HERE.parent / 'panel-v3'
if not __debug__ or any(p.resolve(strict=True) != p for p in (HERE, V3, V4)):
    raise RuntimeError('Use the original unlinked controller with assertions')
sys.path.insert(0, str(V4))
import ledger
from ledger import (LIMIT, actor_key, encode, panel, read, require, sha, sync, valid_job, write)

BOOK = V4 / '.desk'
SHARED = V3 / '.panel-slot'
ARCHIVE = HERE / 'replacements'
READER = HERE / 'reader'
FAULTS = {
    'participant': {'candidate_mismatch', 'environment_mismatch', 'opening_material_error',
                    'evidence_leak', 'participant_channel_failure'},
    'reviewer': {'review_channel_failure', 'independent_evaluation_unavailable'},
}


def directory(path):
    require(path.resolve(strict=True) == path and path.is_dir(), 'Expected unlinked directory')
    return path


def names(path):
    return {p.name for p in directory(path).iterdir()}


def decode(data):
    def unique(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs), 'Duplicate JSON field')
        return value
    return json.loads(data.decode('utf8'), object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, 'Invalid JSON number'))


def load(path):
    return decode(read(directory(path.parent), path.name, limit=LIMIT))


def digest(path):
    """Cover even ignored Git and cache files. Never follow links or read devices."""
    directory(path.parent)
    def walk(item):
        info = item.lstat()
        if stat.S_ISDIR(info.st_mode):
            return {p.name: walk(p) for p in item.iterdir()}
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                'Unsafe entry in controller or stage')
        return sha(read(item.parent, item.name, limit=16 * LIMIT))
    return sha(encode(walk(path)))


@contextmanager
def held(folder):
    path = directory(folder) / 'lock'
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Unsafe slot lock')
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDWR | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Unsafe slot lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def identifiers(rows):
    require(type(rows) is list and rows == sorted(set(rows)), 'Missing or ambiguous earlier roster')
    for job in rows:
        valid_job(job)
    return set(rows)


def incident(row, job, plan, old):
    required = {'job', 'plan', 'receipt_sha256', 'cause', 'reason', 'evidence_ref', 'evidence',
                'facility_only', 'no_later_dispatch', 'other_live_workers', 'same_input_verified'}
    require(type(row) is dict and set(row) == required and row['job'] == job
            and row['plan'] == plan and row['receipt_sha256'] == old['receipt_sha256'],
            'Bind the incident to this plan and exact closed receipt')
    require(row['cause'] in FAULTS[old['role']] and row['facility_only'] is True
            and row['no_later_dispatch'] is True and row['same_input_verified'] is True
            and type(row['other_live_workers']) is int and row['other_live_workers'] == 0,
            'Only an isolated, confirmed facility fault permits a replacement')
    for field in ('reason', 'evidence_ref', 'evidence'):
        require(type(row[field]) is str and row[field].strip(), 'Record cause and inspected evidence')
    require(len(encode(row)) <= LIMIT // 4, 'Incident too large')


class Closed:
    """Inspect both existing ledgers under their normal locks, before any move."""
    def __init__(self):
        self.register = load(HERE / 'register.json')
        self.area = directory(panel.area_for(self.register['area']))
        self.inner = directory(self.area / 'desk')
        for folder in (BOOK, self.inner, SHARED):
            require(not os.path.lexists(folder / 'active.json'), 'Unresolved local reservation')
        for folder in (BOOK / 'jobs', BOOK / 'actors'):
            directory(folder)
        self.desk = ledger.Desk(BOOK)
        self.host = read(BOOK, 'host').decode('ascii')
        self.plan = panel.plan_for(self.area)
        self.pin = self.register['plan']
        require(read(self.inner, 'prepared.json', limit=LIMIT) == encode(self.plan)
                and sha(encode(self.plan)) == self.pin and self.plan['scripted_order'] is False
                and self.plan['actions'] == 40, 'Different preparation, ordering or budget')
        self.before = identifiers(self.register['prior_jobs'])
        self.live = names(BOOK / 'jobs')  # existing closed records, not a platform roster
        self.archived = names(ARCHIVE) if os.path.lexists(ARCHIVE) else set()
        require(self.before <= self.live and self.before.isdisjoint(self.archived | set(self.plan['order'])),
                'Registration roster mismatch')
        self.formal = (self.live - self.before) | self.archived
        for job in self.live | self.archived | set(self.plan['order']):
            valid_job(job)
        projects = self.formal & set(self.plan['order'])
        self.order = self.plan['order'][:len(projects)]
        require(set(self.order) == projects, 'Non-prefix project slots')
        actual = projects & self.live
        require(names(self.inner / 'receipts') == {job + '.json' for job in actual}
                and names(self.area / 'stages') == actual
                and names(self.inner / 'transfers') == {j for j in actual if self.stage(j) == 2},
                'Partial, extra or missing stage, receipt or handover')
        self.readers = {}
        for key in self.formal - projects:
            doc = load(READER / (key + '.json'))
            require(doc['job'] == key and doc['subject'] in projects and doc['plan'] == self.pin,
                    'Unbound reviewer or different project')
            self.readers[key] = doc
        if os.path.lexists(READER):
            require(names(READER) == {j + suffix for j in self.readers
                                       for suffix in ('.json', '.public.json', '.private.json')},
                    'Unmatched review binding')
        last_review = -1
        for job in sorted(self.readers, key=lambda j: len(self.readers[j]['prior_jobs'])):
            doc = self.readers[job]
            prior = identifiers(doc['prior_jobs'])
            offset = len(prior) - len(self.before)
            require(last_review < offset <= len(self.order) and prior == self.before | set(self.order[:offset])
                    and doc['subject'] in prior,
                    'Ambiguous review order or target')
            self.order.insert(offset, job)
            last_review = offset
        self.claims = {}
        self.current = {}
        self.old = {}
        self.finished = set()
        for job in self.before:
            outer = directory(BOOK / 'jobs' / job)
            receipt = load(outer / 'receipt.json')
            require(receipt['job'] == job and receipt['binding_sha256'] == sha(read(outer, 'bound.json')),
                    'Unresolved earlier identity')
            self.actor(job, outer)
        for pos, job in enumerate(self.order):
            role = 'reviewer' if job in self.readers else 'participant'
            context = self.review(job) if role == 'reviewer' else self.project(job)
            if job in self.live:
                self.current[job] = self.inspect(job, role, context)
            if job in self.archived:
                self.archive(job, pos, role, context)
        require(names(BOOK / 'actors') == set(self.claims), 'Unmatched or removed identity claim')

    def actor(self, job, root):
        key = load(root / 'bound.json')['actor']
        require(re.fullmatch('[0-9a-f]{64}', key) and key != self.host and key not in self.claims
                and load(BOOK / 'actors' / key) == {'job': job}, 'Missing or reused actor')
        self.claims[key] = job
        return key

    def stage(self, job):
        return self.plan['jobs'][job]['stage']

    def paths(self, job):
        paths = {}
        if job not in self.readers:
            paths['stage'] = self.area / 'stages' / job
            if self.stage(job) == 2:
                paths['transfer'] = self.inner / 'transfers' / job
            paths['inner.json'] = self.inner / 'receipts' / (job + '.json')
        # Keep the V4 reservation blocker in place until all inner data is safe.
        paths['outer'] = BOOK / 'jobs' / job
        return paths

    def project(self, job):
        spec = self.plan['jobs'][job]
        stage = spec['stage']
        label = panel.label(spec)
        arm = spec['arm']
        require(spec['id'] == job and label in panel.VARIANTS and arm in ('A', 'B', 'C')
                and stage in (2, 3), 'Unsupported project')
        folder = directory(self.area / 'materials' / label)
        case = self.plan['cases'][label]
        prompt = sha(read(folder, f'prompt{stage}.txt'))
        require(prompt == case[f'prompt{stage}'], 'Different prompt')
        def material(suffix):
            key = arm + '-' + suffix
            digest(folder / key)
            files = panel.snapshot(directory(folder / key))
            require(panel.index(files) == case['inputs'][key], 'Changed project materials')
            return files
        initial = material('start')
        prior = spec.get('takes_artifacts_from')
        previous = None
        if 'chain' not in spec:
            require(stage == 3 and not prior, 'Inconsistent single stage')
            starting = material('seeded')
        elif stage == 2:
            require(not prior, 'Unexpected first-stage input')
            starting = initial
        else:
            require(prior in self.current, 'Predecessor not sealed')
            previous = self.current[prior]['receipt_sha256']
            starting = panel.snapshot(self.inner / 'transfers' / prior / 'files')
            require(self.current[prior]['next'] == job and self.current[prior]['final_tree']
                    == sha(encode(panel.index(starting))), 'Unrelated incoming transfer')
        return dict(prompt=prompt, incoming=sha(encode(panel.index(starting))), prior=prior,
                    predecessor_receipt=previous)

    def review(self, job):
        doc = self.readers[job]
        public = load(READER / (job + '.public.json'))
        private = load(READER / (job + '.private.json'))
        target = self.current[doc['subject']]
        require(sha(encode(public)) == doc['packet_sha256'] == private['packet_sha256']
                and target['receipt_sha256'] == private['receipt_sha256'] == doc['receipt_sha256']
                and private['blinding'] in ('reviewed', 'exposed')
                and public['stage'] == self.stage(doc['subject'])
                and public['answer_supplied'] is (target['submitted'] is not None),
                'Different review packet or submission')
        return dict(subject=doc['subject'], packet_sha256=doc['packet_sha256'],
                    receipt_sha256=doc['receipt_sha256'], submitted=target['submitted'],
                    binding=sha(encode(doc)), private=sha(encode(private)))

    def inspect(self, job, role, context):
        paths = self.paths(job)
        contents = {k: digest(path) for k, path in paths.items()}
        outer = paths['outer']
        slot = load(outer / 'slot.json')
        require(slot['role'] == role and slot['job'] == job and slot['mode'] == ledger.DRAFT,
                'Different reservation type')
        if role == 'participant':
            require(slot['area'] == self.area.name and slot['plan'] == self.pin and slot['budget'] == 40
                    and slot['prior'] == context['prior'], 'Unexpected participant reservation')
        else:
            require('area' not in slot, 'Reviewer has a project')
        report = self.desk.check(job)
        row = dict(role=role, actor=self.actor(job, outer), receipt_sha256=sha(encode(report)),
                   input=context, contents=contents, slot_sha256=report['slot_sha256'])
        if role == 'reviewer':
            return row
        inner = load(paths['inner.json'])
        start = panel.snapshot(paths['stage'] / 'start')
        end = panel.snapshot(paths['stage'] / 'work')
        require(report['prompt'] == context['prompt'] and report['incoming'] == context['incoming']
                and report.get('predecessor_receipt') == context['predecessor_receipt']
                and inner['status'] == 'rehearsal channel closed'
                and inner['changes'] == panel.delta(start, end)
                and inner['startup'] == panel.startup_index(start), 'Different sealed task or history')
        _, case, _, initial = panel.job_context(self.area, self.plan, job)
        allowed = set(panel.allowed(initial, case))
        panel.validate_files(start, end, allowed | set(start))
        if self.stage(job) == 2:
            packet = panel.transfer_packet(self.plan, job, report['next'], initial, end, inner, allowed)
            require(read(paths['transfer'], 'packet.json', limit=LIMIT) == encode(packet),
                    'Different transfer manifest')
        row.update(inner=report['inner'], history=inner['history'], submitted=report['submitted'],
                   final_tree=report['final_tree'], next=report['next'])
        return row

    def archive(self, job, pos, role, context):
        folder = directory(ARCHIVE / job)
        raw = read(folder, 'mapping.json', limit=LIMIT)
        mapping = decode(raw)
        require(raw == encode(mapping), 'Changed mapping bytes')
        old = mapping['old']
        require(mapping['job'] == job and mapping['position'] == pos + 1
                and mapping['register_sha256'] == sha(encode(self.register))
                and mapping['host'] == self.host and mapping['prior'] == self.order[:pos]
                and old['role'] == role and old['input'] == context, 'Changed replacement binding')
        incident(mapping['incident'], job, self.pin, old)
        attempt = directory(folder / 'attempt')
        require(names(attempt) == set(self.paths(job))
                and {k: digest(attempt / k) for k in self.paths(job)} == old['contents']
                and self.actor(job, attempt / 'outer') == old['actor']
                and sha(read(attempt / 'outer', 'receipt.json', limit=LIMIT)) == old['receipt_sha256'],
                'Incomplete archive or prior identity changed')
        self.old[job] = mapping
        if job in self.current:
            new = self.current[job]
            require(new['actor'] != old['actor'] and new['slot_sha256'] == old['slot_sha256']
                    and new.get('history') == old.get('history'), 'Different slot, history or reused actor')
        files = names(folder)
        if 'result.json' in files:
            require(job in self.current and read(folder, 'result.json', limit=LIMIT) == encode(self.result(job)),
                    'Replacement closure mismatch')
            self.finished.add(job)
        else:
            require(job == self.order[-1], 'A later seat preceded verification')
        require(files - {'result.json'} == {'attempt', 'mapping.json'}, 'Unknown archive files')

    def park(self, job, host, fault):
        require(actor_key(host) == self.host, 'Coordinator changed')
        require(job not in self.archived and self.order and job == self.order[-1],
                'Only the last, unreplaced seat is eligible')
        old = self.current[job]
        incident(fault, job, self.pin, old)
        mapping = dict(job=job, host=self.host, position=len(self.order), prior=self.order[:-1],
                       register_sha256=sha(encode(self.register)), incident=fault, old=old)
        paths = self.paths(job)
        require(all(p.lstat().st_dev == HERE.stat().st_dev for p in paths.values()),
                'Archive requires same-filesystem renames')
        if not os.path.lexists(ARCHIVE):
            ARCHIVE.mkdir(mode=0o700)
            sync(HERE)
        folder = directory(ARCHIVE) / job
        folder.mkdir(mode=0o700)
        sync(ARCHIVE)
        attempt = folder / 'attempt'
        attempt.mkdir(mode=0o700)
        write(folder / 'mapping.json', encode(mapping))
        for name, path in paths.items():
            require(not os.path.lexists(attempt / name) and digest(path) == old['contents'][name],
                    'Changed source during archive')
            path.rename(attempt / name)
            sync(attempt)
            sync(path.parent)
        return sha(encode(mapping))

    def result(self, job):
        mapping = self.old[job]
        return dict(job=job, mapping_sha256=sha(encode(mapping)), role=mapping['old']['role'],
                    old_actor=mapping['old']['actor'], old_receipt=mapping['old']['receipt_sha256'],
                    replacement=self.current.get(job))


def run(command, job, proof, fault=None, *, clear=False):
    valid_job(job)
    require(command in ('park', 'verify', 'finish') and (command != 'finish' or clear is True),
            'Unresolved replacement, stop and review the facility status')
    with held(BOOK), held(SHARED):
        state = Closed()
        if command == 'park':
            proof = state.park(job, proof, fault)
            state = Closed()
        require(job in state.old and proof == sha(encode(state.old[job])), 'Unknown mapping digest')
        result = state.result(job)
        if command == 'finish':
            require(job == state.order[-1] and job not in state.finished and job in state.current,
                    'Expected a fully closed replacement before any later seat')
            write(ARCHIVE / job / 'result.json', encode(result))
            state = Closed()
        status = 'sealed' if job in state.finished else 'closed-unconfirmed' if job in state.current else 'parked'
        return dict(status=status, **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for op in ('park', 'verify', 'finish'):
        cmd = commands.add_parser(op)
        cmd.add_argument('job')
        cmd.add_argument('proof', metavar='HOST' if op == 'park' else 'MAPPING_SHA256')
        if op == 'finish':
            cmd.add_argument('--facility-clear', action='store_true', required=True)
    args = parser.parse_args()
    try:
        fault = None
        if args.command == 'park':
            raw = sys.stdin.buffer.read(LIMIT + 1)
            require(len(raw) <= LIMIT, 'Incident too large')
            fault = decode(raw)
        result = run(args.command, args.job, args.proof, fault, clear=getattr(args, 'facility_clear', False))
    except ledger.ProtocolError as exc:
        raise SystemExit(f'STOP. {exc}. Preserve state for inspection.') from None
    except (OSError, ValueError, AssertionError, KeyError, TypeError, AttributeError, IndexError,
            RecursionError, RuntimeError) as exc:
        raise SystemExit(f'STOP. {type(exc).__name__}. Inspect state without retrying.') from None
    sys.stdout.buffer.write(encode(result))


if __name__ == '__main__':
    main()
