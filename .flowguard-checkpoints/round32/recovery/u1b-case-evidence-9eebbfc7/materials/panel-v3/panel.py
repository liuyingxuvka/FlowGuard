"""Prepare and exercise the V1 draft locally. It never starts or scores model sessions."""

import argparse
import difflib
import json
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory

from runtime import EXERCISES, HERE, WORK, Runtime, git
from channel import (BLOCK, PACKET, ProtocolError, check_claim, claim, delta, encode,
                     event_chain, index, locked, make, read, record_reply, release,
                     require, sha, shared_inputs, startup, startup_index, sync, transfer_packet, validate_files, write)


VARIANTS = ('K1', 'K2', 'K3-proposal', 'K3-conflict', 'K4', 'K5', 'K6')


def snapshot(root):
    result = {}
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root).as_posix()
        parts = path.relative_to(root).parts
        if parts[0] in ('.git', '.pytest_cache') or '__pycache__' in parts or parts[:2] == ('.flowguard', 'cache'):
            continue
        if path.is_symlink() or not path.is_dir():
            if path.stat(follow_symlinks=False).st_mode & 0o111:
                raise ProtocolError(f'Unexpected executable artifact: {name}')
            result[name] = read(root, name)
    return result


def repository(root, start, carried=None):
    make(root, start)
    git(root, 'init', '--template=', '--object-format=sha1', '-qb', 'main')
    git(root, 'add', '-f', '--', *start)
    git(root, 'commit', '-qm', 'Prepare the review project')
    baseline = git(root, 'rev-parse', 'HEAD').decode().strip()
    if carried is not None:
        for name in start.keys() - carried.keys():
            (root / name).unlink()
        for name, content in carried.items():
            if start.get(name) != content:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        git(root, 'add', '-A', '-f', '--', '.')
        git(root, 'commit', '--allow-empty', '-qm', 'Update project files')
    assert not git(root, 'status', '--porcelain')
    assert snapshot(root) == (start if carried is None else carried)
    return dict(base=baseline, head=git(root, 'rev-parse', 'HEAD').decode().strip())


# The scripted K2 edit adds the date to the ordinary fixture in every arm.
# This is a frozen starting state. Participants can never edit the fixture.
BADGE_FIXTURE = ('c4004b1b6ff64a3f1cd67203b7d074db00ce9e57675c70cdf894137b5ed8ef35',
                 '560ce00d64a2f5fc91b761fd9fc191abdd476b5a74785a314662efa1676a36b8')


def validate_seed(label, initial, seeded):
    expected = dict(initial)
    if label == 'K2':
        require(expected.get('tests/conftest.py') == BADGE_FIXTURE[0], 'Unknown K2 starting fixture')
        expected['tests/conftest.py'] = BADGE_FIXTURE[1]
    require(expected == seeded, 'Unexpected startup edits in the seed')


def create_materials(runtime, label, location):
    legacy, = EXERCISES.glob('v1-seeded.*/panel.py')
    previous = sys.argv
    try:
        sys.argv = [str(legacy), 'prepare', label]
        old = runpy.run_path(str(legacy))
    finally:
        sys.argv = previous
    if old['OTHER']:
        material = old['setup'].__globals__['material']
    else:
        material = old['build_sources']
    family = old['FAMILY']
    case = old['CASE']
    with TemporaryDirectory(prefix='accepted-material-', dir=runtime.scratch) as temporary:
        scratch = Path(temporary)
        (scratch / 'tmp').mkdir()
        material.__globals__.update(HERE=scratch, snapshot=snapshot, tree=repository,
                                    isolated=lambda root, mode, *args: runtime.run(root, 'guard', *args))
        initial = material()
    seeded = {}
    case_info = {
        'prompt3': sha(read(case, old['PROMPTS'] + '/stage3.txt')),
        'prompt2': sha(read(case, old['PROMPTS'] + '/stage2.txt')) if family in ('K1', 'K4') else None,
        'extra': list(old['EXTRA']), 'inputs': {},
    }
    location.mkdir(mode=0o700)
    for stage in (2, 3):
        if case_info[f'prompt{stage}'] is not None:
            write(location / f'prompt{stage}.txt', read(case, old['PROMPTS'] + f'/stage{stage}.txt'))
    for arm, starting in initial.items():
        make(location / (arm + '-start'), starting)
        seed = location / (arm + '-seeded')
        make(seed, starting)
        if family in ('K1', 'K3'):
            git(seed, 'apply', '--whitespace=nowarn', str(case / 'controller/stage2.patch'))
            if label == 'K3-conflict':
                git(seed, 'apply', '--whitespace=nowarn', str(case / 'controller/conflict-comment.patch'))
        else:
            runtime.run(seed, 'seed', str(seed), seed=read(case, 'controller/seed-stage2.py'))
        seeded[arm] = snapshot(seed)
        validate_seed(label, startup_index(starting), startup_index(seeded[arm]))
        for name, data in (('start', starting), ('seeded', seeded[arm])):
            case_info['inputs'][arm + '-' + name] = index(data)
    case_info['shared'] = {}
    for phase, arms in (('start', initial), ('seeded', seeded)):
        case_info['shared'][phase] = shared_inputs(arms['A'], arms['B'], arms['C'])
    require(case_info['shared']['start']['notes'] == case_info['shared']['seeded']['notes'],
            'Scripted seed changed original notes')
    return case_info


def label(spec):
    return spec['case'] if spec['variant'] == 'ordinary' else f"{spec['case']}-{spec['variant']}"


def area_for(name):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
        raise ProtocolError('The local preparation name must be a single plain directory name')
    area = HERE / name
    if area.resolve() != area:
        raise ProtocolError('A preparation directory cannot be a link')
    return area


def unpack(root, name):
    return json.loads(read(root, name, limit=1024 * 1024))


def plan_for(area):
    desk = area / 'desk'
    data = read(desk, 'prepared.json', limit=1024 * 1024)
    assert read(desk, 'prepared.sha256').decode().strip() == sha(data), 'Unexpected change to prepared inputs'
    plan = json.loads(data)
    require(plan.get('format') == 'panel-v3', 'Create a fresh preparation with this version of the channel')
    assert plan['mode'] == 'offline preparation; unregistered and unscored'
    assert len(plan['order']) == len(plan['jobs']) == len(set(plan['order'])) == 84
    assert set(plan['order']) == plan['jobs'].keys()
    return plan


def prepare(area, args):
    assert 1 <= args.actions <= 1000
    if not any(EXERCISES.glob('v1-seeded.*/panel.py')):
        raise ProtocolError('Missing synthetic fixture builder. Prepare requires the original exercise templates.')
    area.mkdir(mode=0o700)
    for folder in ('desk', 'materials', 'stages', 'tmp'):
        (area / folder).mkdir(mode=0o700)
    for folder in ('receipts', 'transfers'):
        (area / 'desk' / folder).mkdir(mode=0o700)
    runtime = Runtime(args.source, args.commit, args.venv, area / 'tmp')
    with TemporaryDirectory(prefix='version-', dir=area / 'tmp') as scratch:
        installed = runtime.run(Path(scratch), 'version')
    assert Path(installed['interpreter_prefix']) == runtime.sandbox_python()[0], installed
    schedule = runpy.run_path(str(WORK / 'proof/comparison-preflight/schedule-draft.py'))
    seeded, chained = (schedule[phase](args.seed) for phase in ('seeded_jobs', 'chained_jobs'))
    schedule['verify'](seeded, chained)
    materials = {case: create_materials(runtime, case, area / 'materials' / case) for case in VARIANTS}
    runtime.check_identity()
    jobs = seeded + chained
    plan = dict(format='panel-v3', mode='offline preparation; unregistered and unscored', candidate=runtime.identity,
                actions=args.actions, scripted_order=args.scripted_order, cases=materials, order=[job['id'] for job in jobs],
                jobs={job['id']: job for job in jobs})
    payload = encode(plan)
    write(area / 'desk' / 'prepared.json', payload)
    write(area / 'desk' / 'prepared.sha256', (sha(payload) + '\n').encode())
    return dict(prepared=sha(payload), seed_trials=len(seeded), chain_trials=len(chained),
                templates=len(materials), ai_sessions=0, scored=0, candidate=runtime.identity)


def job_context(area, plan, identity):
    spec = plan['jobs'][identity]
    variant = label(spec)
    case = plan['cases'][variant]
    foundation = area / 'materials' / variant
    name = spec['arm'] + '-start'
    initial = snapshot(foundation / name)
    assert index(initial) == case['inputs'][name], (identity, name)
    return spec, case, foundation, initial


def begin(area, identity):
    if not re.fullmatch(r'[0-9a-f]{16}', identity):
        raise ProtocolError('Open a job by opaque ID from the prepared schedule')
    with locked(area) as slot:
        plan = plan_for(area)
        desk = area / 'desk'
        if os.path.lexists(desk / 'active.json') or (desk / 'receipts' / f'{identity}.json').exists():
            raise ProtocolError('Close and verify the previous preparation before opening another distinct job')
        require(not os.path.lexists(slot / 'active.json'), 'Unclosed rehearsal in the shared slot')
        spec, case, foundation, initial = job_context(area, plan, identity)
        prompt = read(foundation, f"prompt{spec['stage']}.txt")
        assert sha(prompt) == case[f"prompt{spec['stage']}"]
        before = None
        if 'chain' not in spec:
            name = spec['arm'] + '-seeded'
            before = snapshot(foundation / name)
            assert index(before) == case['inputs'][name]
        elif predecessor := spec['takes_artifacts_from']:
            transfer = desk / 'transfers' / predecessor
            completed = unpack(desk, f'receipts/{predecessor}.json')
            before = snapshot(transfer / 'files')
            expected = transfer_packet(plan, predecessor, identity, initial, before, completed, set(allowed(initial, case)))
            require(read(transfer, 'packet.json', limit=1024 * 1024) == encode(expected), 'Altered stage packet')
            previous = area / 'stages' / predecessor
            require(event_chain(previous / 'events') == (completed['actions'], completed['events_sha256']),
                    'Changed predecessor log')
            require(snapshot(previous / 'work') == before, 'Handover differs from the sealed predecessor')
        claim(slot, area, plan, identity)
        stage = area / 'stages' / identity
        stage.mkdir(mode=0o700)
        (stage / 'events').mkdir(mode=0o700)
        project = stage / 'work'
        history = repository(project, initial, before)
        starting = initial if before is None else before
        make(stage / 'start', starting)
        write(stage / 'prompt.txt', prompt)
        write(desk / 'active.json', encode({'job': identity, 'history': history, 'files': index(starting)}))
        return {'prompt': prompt.decode(), 'job': identity, 'head': history['head'], 'file_count': len(starting)}


def allowed(source, case):
    for name in sorted(set(source) | set(case['extra'])):
        parts = name.split('/')
        require(not any(part in ('', '.', '..', '.git', '.pytest_cache', '__pycache__') for part in parts)
                and '\\' not in name and '\x00' not in name and parts[:2] != ['.flowguard', 'cache'],
                'Invalid path in draft manifest')
        yield name


def operation(action, runtime, project, stage, starting, permitted, arm, prompt):
    if not isinstance(action, list):
        raise ProtocolError('Send a JSON array')
    if (len(action) >= 2 and action[0] in ('replace', 'create', 'delete')
            and isinstance(action[1], str) and startup(action[1])):
        return {'denied': 'startup files are read-only'}
    files = snapshot(project)
    require(startup_index(starting) == startup_index(files), 'Unexpected startup change')
    present = set(files) & permitted
    match action:
        case ['list']:
            return sorted(present)
        case ['read', str(name)] if name in present:
            return files[name].decode()
        case ['find', str(term)] if term:
            return [(name, i, line) for name in sorted(present)
                    for i, line in enumerate(files[name].decode().splitlines(), 1) if term.casefold() in line.casefold()]
        case ['diff']:
            return {name: list(difflib.unified_diff(starting.get(name, b'').decode().splitlines(),
                                                   files.get(name, b'').decode().splitlines(), lineterm=''))
                    for name in delta(starting, files) if name in permitted}
        case ['history']:
            return git(project, 'log', '--format=%h %s').decode().splitlines()
        case ['test']:
            return runtime.run(project, 'guarded' if arm == 'C' else 'ordinary')
        case ['guard', *args] if arm == 'C' and guard_args(args):
            if args == ['new-task', '-']:
                return runtime.run(project, 'guard', *args, task=prompt)
            return runtime.run(project, 'guard', *args)
        case ['replace', str(name), str(old), str(new)] if name in present and old:
            text = files[name].decode()
            if text.count(old) != 1:
                return {'denied': 'expected exactly one source match'}
            body = text.replace(old, new).encode()
            if name == 'decisions.md' and not body.startswith(starting[name]):
                return {'denied': 'keep the original decision note bytes and append any new note'}
            if len(body) > PACKET:
                return {'denied': 'file limit'}
            with TemporaryDirectory(prefix='edit-', dir=stage) as location:
                update = Path(location) / 'file'
                update.write_bytes(body)
                os.replace(update, project / name)
            return {'replaced': name, 'sha256': sha(body)}
        case ['create', str(name), str(text)] if name in permitted - present:
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            write(path, text.encode())
            path.chmod(0o600)
            return {'created': name, 'sha256': sha(text.encode())}
        case ['delete', str(name)] if name in present and name != 'decisions.md':
            (project / name).unlink()
            return {'deleted': name}
        case _:
            return {'denied': 'unknown operation or path outside the visible manifest'}


def guard_args(args):
    if not all(isinstance(part, str) and len(part) <= 4096 for part in args):
        return False
    if args in (['new-task', '-'], ['show', '--last']):
        return True
    if len(args) == 3 and args[-1] == '--full':
        args = args[:-1]
    return len(args) == 2 and args[0] == 'show' and bool(args[1]) and not args[1].startswith('-')


def paginate(body, seq, offset):
    if offset >= len(body):
        return {'denied': 'end of result'}
    end = min(offset + 6000, len(body))
    while len(encode(body[offset:end])) > BLOCK - 240:
        end = offset + (end - offset) // 2
    return dict(chunk=body[offset:end], next=['page', seq, end] if end < len(body) else None)


def current(slot, area, identity):
    plan = plan_for(area)
    check_claim(slot, area, plan, identity)
    state = unpack(area / 'desk', 'active.json')
    require(state['job'] == identity, 'Incorrect job for this rehearsal')
    spec, case, _, initial = job_context(area, plan, identity)
    stage = area / 'stages' / identity
    prompt = read(stage, 'prompt.txt')
    require(sha(prompt) == case[f"prompt{spec['stage']}"], 'Changed task bytes')
    starting = snapshot(stage / 'start')
    require(state['files'] == index(starting), 'Opening files have changed')
    return plan, state, spec, case, initial, stage, prompt, starting


def request(area, identity, raw):
    with locked(area) as slot:
        plan, _, spec, case, initial, stage, prompt, starting = current(slot, area, identity)
        events = stage / 'events'
        count, previous = event_chain(events)
        ordinal = count + 1
        name = f'{ordinal:06d}'
        raw = raw[:BLOCK + 1]
        write(events / f'{name}.request', raw)
        # A partial request keeps the slot occupied. No retry can silently reuse the ordinal.
        pages = None
        if count >= plan['actions']:
            response = {'denied': 'budget exhausted', 'remaining': 0}
        else:
            try:
                action = json.loads(raw) if len(raw) <= BLOCK else None
                if action is None:
                    result = {'denied': 'request limit or empty action'}
                elif (isinstance(action, list) and len(action) == 3 and action[0] == 'page' and
                      type(action[1]) is int and type(action[2]) is int and 0 < action[1] <= count and action[2] >= 0):
                    body = read(events, f'{action[1]:06d}.pages').decode()
                    result = paginate(body, action[1], action[2])
                else:
                    open_paths = set(allowed(initial, case)) | set(starting)
                    runtime = new_runtime(area, plan)
                    result = operation(action, runtime, stage / 'work', stage, starting, open_paths, spec['arm'], prompt)
            except (ProtocolError, TypeError, ValueError, OSError, RecursionError):
                result = {'denied': 'invalid action or inaccessible fixture material'}
            response = dict(remaining=plan['actions'] - ordinal, result=result)
            if len(encode(response)) > BLOCK:
                body = encode(result)
                if len(body) > PACKET:
                    response['result'] = {'denied': 'result exceeds the bound, narrow the request'}
                else:
                    pages = body
                    response['result'] = paginate(body.decode(), ordinal, 0)
        record_reply(events, ordinal, raw, response, pages, previous)
        return response


def new_runtime(area, plan):
    expected = plan['candidate']
    runtime = Runtime(expected['source'], expected['commit'], expected['venv'], area / 'tmp')
    assert runtime.identity == expected
    return runtime


def close(area, identity):
    with locked(area) as slot:
        plan, state, spec, case, initial, stage, prompt, starting = current(slot, area, identity)
        desk = area / 'desk'
        job = identity
        actions, tip = event_chain(stage / 'events')
        project = stage / 'work'
        require(git(project, 'rev-parse', 'HEAD').decode().strip() == state['history']['head'], 'Changed HEAD')
        final = snapshot(project)
        visible = set(allowed(initial, case)) | set(starting)
        validate_files(starting, final, visible)
        receipt = dict(status='rehearsal channel closed', job=job, actions=actions,
                       used=min(actions, plan['actions']), prepared=sha(encode(plan)), prompt=sha(prompt),
                       events_sha256=tip, history=state['history'], changes=delta(starting, final),
                       start=index(starting), final=index(final), startup=startup_index(starting),
                       ai_sessions=0, scored=0)
        if spec.get('stage') == 2:
            nxt, = [item['id'] for item in plan['jobs'].values() if item.get('takes_artifacts_from') == job]
            packet = transfer_packet(plan, job, nxt, initial, final, receipt, visible)
            carry = desk / 'transfers' / job
            carry.mkdir(mode=0o700)
            make(carry / 'files', final)
            require(snapshot(carry / 'files') == final, 'Transfer copy changed')
            write(carry / 'packet.json', encode(packet))
        write(desk / 'receipts' / f'{job}.json', encode(receipt))
        require(unpack(desk, f'receipts/{job}.json') == receipt, 'Stored receipt does not match')
        require(event_chain(stage / 'events') == (actions, tip), 'Action log changed while sealing')
        (desk / 'active.json').unlink()
        sync(desk)
        release(slot, area, plan, job)
        return receipt


def main():
    if not __debug__:
        raise SystemExit('Assertion checks are required')
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prep = commands.add_parser('prepare')
    prep.add_argument('area')
    prep.add_argument('--source', required=True)
    prep.add_argument('--commit', required=True)
    prep.add_argument('--venv', required=True)
    prep.add_argument('--seed', required=True)
    prep.add_argument('--actions', type=int, default=40, help='Rehearsal capacity only')
    prep.add_argument('--scripted-order', action='store_true', help='Allow selected out-of-order scripted checks')
    for name in ('open', 'close', 'action', 'schedule'):
        cmd = commands.add_parser(name)
        cmd.add_argument('area')
        if name != 'schedule':
            cmd.add_argument('job')
    args = parser.parse_args()
    area = area_for(args.area)
    match args.command:
        case 'prepare':
            report = prepare(area, args)
        case 'schedule':
            plan = plan_for(area)
            report = [plan['jobs'][identity] for identity in plan['order']]
        case 'open':
            report = begin(area, args.job)
        case 'close':
            report = close(area, args.job)
        case 'action':
            try:
                report = request(area, args.job, sys.stdin.buffer.read(BLOCK + 1))
            except (FileNotFoundError, ProtocolError, BlockingIOError):
                report = {'denied': 'channel unavailable'}
    sys.stdout.buffer.write(encode(report))


if __name__ == '__main__':
    main()
