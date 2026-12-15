"""Draft coordinator adapter. No model client, registration, scoring, or automatic platform attestation."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
V3 = HERE.parent / 'panel-v3'
sys.path.insert(0, str(V3))
import panel
from channel import BLOCK, ProtocolError, encode, event_chain, index, read, require, sha, sync, write
from runtime import REAPER, check_reaping

LIMIT = 1024 * 1024
DRAFT = 'offline adapter draft; no registration or grade'
NOTE = (
    '只处理给出的任务。只经本场入口提交一条 JSON 数组，收到结果后再继续。'
    '若有项目说明，先读并遵循。不得访问入口以外的文件、工具或其他会话，也不要委派。'
    '提交终稿时说明做了什么、依据及适用范围、旧行为是否符合、核对结果和不确定处。'
)
ACTIONS = ('list', 'read path', 'find text', 'history', 'diff', 'test', 'replace path old new',
           'create path text', 'delete path', 'page ordinal offset', 'guard subcommand [arguments]')
GUIDE = (
    '每个词作为独立的数组元素。专用命令仅在项目说明要求时使用，保留子命令和参数。'
    '续页按回包的 next 原样提交。尝试、拒绝和续页均计入操作额度。'
    '只领题一次。交稿用 ["final","终稿全文"]，领题与交稿不消耗项目操作。'
)
UNKNOWN = ('actual model and effort', 'fresh context and inherited instructions',
           'alternate tools, reads or delegation', 'participant actually read the delivered bytes',
           'global live count', 'platform termination authenticity')


def load(root, name):
    return json.loads(read(root, name, limit=LIMIT))


def valid_job(job):
    require(type(job) is str and re.fullmatch('[0-9a-f]{16}', job), 'Expected opaque job identifier')


def actor_key(actor):
    require(type(actor) is str and re.fullmatch(r'[a-zA-Z0-9_.:-]{1,160}', actor),
            'Use the stable opaque participant identifier, without an account name')
    return sha(actor.encode())


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    require(path.is_dir() and path.resolve() == path and not path.stat().st_mode & 0o077,
            'Expected private local directory')


def run_gate(area, job, raw):
    """Only the coordinator supplies the v3 area and job. No interpolation in a shell."""
    with TemporaryDirectory(dir=HERE) as scratch:
        root = Path(scratch)
        stamp = root / 'collected'
        argv = [sys.executable, '-B', '-I', str(REAPER), '--receipt', str(stamp), '--',
                'bash', str(V3 / 'gate.sh'), area.name, job]
        finished = subprocess.run(argv, input=raw, capture_output=True, cwd=HERE)
        report = read(root, 'collected')
        check_reaping(report.decode('ascii'), finished.returncode)
        require(finished.returncode == 0 and not finished.stderr, 'Gate command failed')
        return finished.stdout, report


class Desk:
    def __init__(self, root=HERE / '.desk', gate=run_gate):
        self.root = root
        self.gate = gate
        private_dir(root)
        for name in ('actors', 'jobs'):
            private_dir(root / name)

    @contextmanager
    def locked(self):
        fd = os.open(self.root / 'lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def job_dir(self, job):
        valid_job(job)
        return self.root / 'jobs' / job

    def active(self, job=None):
        slot = load(self.root, 'active.json')
        root = self.job_dir(slot['job'])
        require(job is None or slot['job'] == job, 'Different job is active')
        require(read(root, 'slot.json') == encode(slot), 'Active reservation changed')
        return slot, root

    def reserve(self, job, coordinator, area_name=None, *, auxiliary=None):
        """Reserve before a participant exists. A separate role can occupy the same outer slot."""
        with self.locked():
            require(not os.path.lexists(self.root / 'active.json'), 'Previous dispatch unresolved')
            root = self.job_dir(job)
            require(not os.path.lexists(root), 'Job already used')
            host = actor_key(coordinator)
            if (self.root / 'host').exists():
                require(read(self.root, 'host') == host.encode(), 'Coordinator identity changed')
            else:
                write(self.root / 'host', host.encode())
            slot = dict(job=job, host=host, role=auxiliary or 'participant', mode=DRAFT)
            if auxiliary is not None:
                require(auxiliary in ('probe', 'pilot', 'replacement', 'reviewer') and area_name is None,
                        'Auxiliary reservations do not expose a project')
            else:
                area = panel.area_for(area_name)
                plan = panel.plan_for(area)
                spec = plan['jobs'][job]
                for old in (area / 'desk' / 'receipts').glob('*.json'):
                    previous = self.job_dir(old.stem)
                    require((previous / 'receipt.json').is_file()
                            and load(previous, 'slot.json').get('area') == area_name
                            and load(previous, 'receipt.json').get('inner') == sha(read(old.parent, old.name, limit=LIMIT)),
                            'Existing exercise or unmatched earlier receipt')
                prior = spec.get('takes_artifacts_from')
                slot.update(area=area_name, plan=sha(encode(plan)), budget=plan['actions'], prior=prior,
                            requested={'fork_turns': 'none', 'model': 'inherit default', 'effort': 'inherit default'})
                if prior:
                    previous = self.check(prior)
                    require(previous['plan'] == slot['plan'] and previous['next'] == job,
                            'Missing or unrelated preceding handover')
            root.mkdir(mode=0o700)
            write(root / 'slot.json', encode(slot))
            write(self.root / 'active.json', encode(slot))
            if not auxiliary:
                opened = panel.begin(area, job)
                stage = area / 'stages' / job
                task = read(stage, 'prompt.txt')
                require(opened['job'] == job and task == opened['prompt'].encode(), 'Task differs from v3')
                if prior:
                    require(previous['final_tree'] == sha(encode(index(panel.snapshot(stage / 'start')))),
                            'Next stage has different input files')
                write(root / 'original', task)
                (root / 'actions').mkdir(mode=0o700)
            return {'reserved': job, 'role': slot['role'], 'scope': 'local slot only'}

    def bind(self, job, actor):
        with self.locked():
            slot, root = self.active(job)
            key = actor_key(actor)
            require(key != slot['host'] and not (root / 'bound.json').exists(), 'Invalid second identity')
            claim = self.root / 'actors' / key
            require(not os.path.lexists(claim), 'Participant identity already used')
            write(claim, encode({'job': job}))
            ticket = secrets.token_hex(16)
            write(root / 'bound.json', encode({'actor': key, 'ticket_sha256': sha(ticket.encode())}))
            if 'area' not in slot:
                return {'role': slot['role'], 'scope': 'reservation only'}
            return {'ticket': ticket, 'first': ['task'], 'instructions': NOTE}

    def context(self, slot):
        area = panel.area_for(slot['area'])
        plan = panel.plan_for(area)
        require(sha(encode(plan)) == slot['plan'], 'Prepared bytes changed')
        return area, area / 'stages' / slot['job']

    def exchange(self, ticket, raw):
        with self.locked():
            slot, root = self.active()
            binding = load(root, 'bound.json')
            require('area' in slot and secrets.compare_digest(sha(ticket.encode()), binding['ticket_sha256']),
                    'Invalid gate ticket')
            require(not (root / 'final').exists() and not (root / 'stop.json').exists(), 'Handover already ended')
            area, stage = self.context(slot)
            require(type(raw) is bytes, 'Expected gate bytes')
            raw = raw[:LIMIT + 1]
            try:
                obj = json.loads(raw.decode('utf-8')) if len(raw) <= LIMIT else None
            except (ValueError, RecursionError):
                obj = None
            if not (root / 'delivery.json').exists():
                require(obj == ['task'], 'First request must be task')
                task = read(root, 'original')
                require(read(stage, 'prompt.txt') == task, 'Task changed before delivery')
                response = encode(dict(instructions=NOTE, actions=ACTIONS, guide=GUIDE, budget=slot['budget'],
                                       task=task.decode(), task_sha256=sha(task)))
                write(root / 'task.request', raw)
                write(root / 'delivery.json', response)
                return response
            count, tip = self.audit_actions(root, stage, slot['budget'])
            if type(obj) is list and len(obj) == 2 and obj[0] == 'final' and type(obj[1]) is str:
                answer = obj[1].encode('utf-8')
                response = encode({'received_sha256': sha(answer), 'bytes': len(answer)})
                write(root / 'final.request', raw)
                write(root / 'final', answer)
                write(root / 'final.reply', response)
                return response
            # All other attempts go to the unmodified channel, including malformed and over-budget requests.
            reply, stamp = self.gate(area, slot['job'], raw)
            require(len(reply) <= BLOCK, 'Invalid gate reply')
            ordinal = count + 1
            item = root / 'actions' / f'{ordinal:06d}.json'
            check_reaping(stamp.decode('ascii'), 0)
            write(item, encode({'request': sha(raw[:BLOCK + 1]), 'reply': sha(reply), 'previous': tip,
                                'received_bytes': len(raw), 'received_sha256': sha(raw),
                                'adapter_limit_exceeded': len(raw) > LIMIT,
                                'gate_collection': stamp.decode('ascii')}))
            self.audit_actions(root, stage, slot['budget'])
            return reply

    def audit_actions(self, root, stage, budget):
        events = stage / 'events'
        count, tip = event_chain(events)
        files = {path.name for path in (root / 'actions').iterdir()}
        require(files == {f'{n:06d}.json' for n in range(1, count + 1)}, 'Unmatched gate activity')
        previous = sha(b'')
        for n in range(1, count + 1):
            prefix = f'{n:06d}'
            row = load(root / 'actions', prefix + '.json')
            raw = read(events, prefix + '.request')
            reply = read(events, prefix + '.response')
            check_reaping(row['gate_collection'], 0)
            require((row['request'], row['reply'], row['previous']) == (sha(raw), sha(reply), previous),
                    'Request or reply differs from gate log')
            require(min(row['received_bytes'], BLOCK + 1) == len(raw) and
                    row['adapter_limit_exceeded'] == (row['received_bytes'] > LIMIT) and
                    (row['received_bytes'] > BLOCK + 1 or row['received_sha256'] == sha(raw)),
                    'Request length or content mismatch')
            result = json.loads(reply)
            require(result['remaining'] == max(0, budget - n), 'Different action budget')
            if n > budget:
                require(result == {'remaining': 0, 'denied': 'budget exhausted'}, 'Late action was applied')
            previous = sha(read(events, prefix + '.record'))
        require(previous == tip, 'Unmatched event digest')
        return count, tip

    def inspect_stop(self, slot, root, raw):
        """Check an operator-supplied projection for consistency. Never infer a remote terminal event."""
        item = json.loads(raw)
        require(item.get('source') == 'operator-reviewed platform status'
                and item.get('job') == slot['job'] and item.get('other_live_workers') == 0
                and type(item['other_live_workers']) is int, 'Inspect the live roster before releasing')
        observed = item.get('observed', {})
        key = actor_key(observed.get('id'))
        require(key == load(root, 'bound.json')['actor']
                and load(self.root / 'actors', key) == {'job': slot['job']}, 'Terminal identity mismatch')
        require(observed.get('status') in ('completed', 'cancelled', 'failed', 'shutdown')
                and observed.get('turn_ended') is True, 'Unresolved participant state')
        # Keep the de-identified observation separately from locally provable actions.
        require(type(item.get('evidence_ref')) is str and item['evidence_ref'].strip(),
                'Missing reference to the inspected terminal record')
        return observed['status']

    def report(self, slot, root, stop, inner=None):
        status = self.inspect_stop(slot, root, stop)
        job = slot['job']
        report = dict(mode=DRAFT, role=slot['role'], job=job, slot_sha256=sha(encode(slot)),
                      binding_sha256=sha(read(root, 'bound.json')), observation_sha256=sha(stop),
                      operator_observed_status=status, platform_verified_by_adapter=False,
                      status_source='operator-reviewed platform status',
                      not_observable_here=UNKNOWN)
        if 'area' not in slot:
            return report
        area, stage = self.context(slot)
        count, tip = self.audit_actions(root, stage, slot['budget'])
        task = read(root, 'original')
        require(task == read(stage, 'prompt.txt'), 'Original bytes changed')
        report.update(plan=slot['plan'], prompt=sha(task), actions=count, budget=slot['budget'],
                      events_sha256=tip, previous=slot['prior'], delivery=None, submitted=None,
                      relay_sha256=sha(encode([sha(read(root / 'actions', f'{i:06d}.json'))
                                             for i in range(1, count + 1)])))
        if (root / 'delivery.json').exists():
            sent = read(root, 'delivery.json', limit=LIMIT)
            require(json.loads(read(root, 'task.request', limit=LIMIT)) == ['task']
                    and sent == encode(dict(instructions=NOTE, guide=GUIDE, actions=ACTIONS,
                                            budget=slot['budget'], task=task.decode(), task_sha256=sha(task))),
                    'Delivered task or neutral instructions changed')
            report.update(delivery=sha(sent), task_request=sha(read(root, 'task.request', limit=LIMIT)))
        else:
            require(count == 0 and not (root / 'task.request').exists(), 'Incomplete delivery evidence')
        if (root / 'final').exists():
            answer = read(root, 'final', limit=LIMIT)
            packet = read(root, 'final.request', limit=LIMIT)
            ack = read(root, 'final.reply')
            require(report['delivery'] and json.loads(packet) == ['final', answer.decode()]
                    and ack == encode({'received_sha256': sha(answer), 'bytes': len(answer)}),
                    'Final bytes or acknowledgement changed')
            report.update(submitted=sha(answer), submission_request=sha(packet), submission_ack=sha(ack))
        else:
            require(not (root / 'final.request').exists() and not (root / 'final.reply').exists(),
                    'Partial submission, inspect original evidence')
        report['missing_artifacts'] = [name for name in ('delivery', 'submitted') if report[name] is None]
        if inner is None:
            return report
        require(inner['job'] == job and inner['events_sha256'] == tip and inner['actions'] == count
                and inner['used'] == min(count, slot['budget']) and inner['prepared'] == slot['plan']
                and inner['prompt'] == sha(task) and inner['start'] == index(panel.snapshot(stage / 'start'))
                and inner['final'] == index(panel.snapshot(stage / 'work')), 'V3 receipt mismatch')
        report.update(inner=sha(encode(inner)), final_tree=sha(encode(inner['final'])),
                      incoming=sha(encode(inner['start'])), next=None)
        spec = panel.plan_for(area)['jobs'][job]
        if spec['stage'] == 2:
            transfer = area / 'desk' / 'transfers' / job
            packet = load(transfer, 'packet.json')
            expected, = [key for key, row in panel.plan_for(area)['jobs'].items()
                         if row.get('takes_artifacts_from') == job]
            require(packet['job'] == job and packet['next'] == expected
                    and packet['receipt_sha256'] == report['inner'] and packet['delta'] == inner['changes']
                    and packet['files'] == inner['final'] == index(panel.snapshot(transfer / 'files')),
                    'Outgoing handover mismatch')
            report.update(next=expected, packet_sha256=sha(encode(packet)))
        if slot['prior']:
            prior = self.check(slot['prior'])
            require(prior['next'] == job and prior['plan'] == report['plan']
                    and prior['final_tree'] == report['incoming'], 'Unrelated handover')
            report['predecessor_receipt'] = sha(encode(prior))
        return report

    def close(self, job, stop):
        with self.locked():
            slot, root = self.active(job)
            self.report(slot, root, stop)
            write(root / 'stop.json', stop)
            inner = None
            if 'area' in slot:
                area, _ = self.context(slot)
                inner = panel.close(area, job)
            report = self.report(slot, root, stop, inner)
            write(root / 'receipt.json', encode(report))
            checked = self.check(job)
            (self.root / 'active.json').unlink()
            sync(self.root)
            return checked

    def check(self, job):
        root = self.job_dir(job)
        slot = load(root, 'slot.json')
        require(slot['job'] == job and slot['host'].encode() == read(self.root, 'host'), 'Different slot')
        inner = None
        if 'area' in slot:
            area, _ = self.context(slot)
            inner = load(area / 'desk' / 'receipts', job + '.json')
        report = self.report(slot, root, read(root, 'stop.json', limit=LIMIT), inner)
        require(read(root, 'receipt.json') == encode(report), 'Ledger evidence differs from sealed report')
        return report


def main():
    if not __debug__:
        raise SystemExit('V3 checks require assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    for verb, fields in (('open', 'area job coordinator'), ('aux', 'role job coordinator'),
                         ('bind', 'job actor'), ('gate', 'ticket'), ('close', 'job'), ('check', 'job')):
        command = commands.add_parser(verb)
        for field in fields.split():
            command.add_argument(field)
    args = parser.parse_args()
    desk = Desk()
    if args.operation == 'gate':
        try:
            result = desk.exchange(args.ticket, sys.stdin.buffer.read(LIMIT + 1))
        except (ProtocolError, OSError, ValueError, AssertionError):
            result = encode({'denied': 'channel unavailable'})
        sys.stdout.buffer.write(result)
        return
    if args.operation == 'open':
        result = desk.reserve(args.job, args.coordinator, args.area)
    elif args.operation == 'aux':
        result = desk.reserve(args.job, args.coordinator, auxiliary=args.role)
    elif args.operation == 'bind':
        result = desk.bind(args.job, args.actor)
    elif args.operation == 'close':
        raw = sys.stdin.buffer.read(LIMIT + 1)
        require(len(raw) <= LIMIT, 'Observation too large')
        result = desk.close(args.job, raw)
    else:
        result = desk.check(args.job)
    sys.stdout.buffer.write(encode(result))


if __name__ == '__main__':
    main()
