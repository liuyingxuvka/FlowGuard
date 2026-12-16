"""Read-only input linkage for closed synthetic panel jobs. No model or scoring client."""

import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import FunctionType

from previous import K4_CHECKOUT, K4_EXPORT, exact, observe_stage_two

HERE = Path(__file__).resolve().parent
V3 = HERE.parent / 'panel-v3'
V4 = HERE.parent / 'panel-v4'
EVALUATOR = HERE.parent / 'prep' / 'evaluator-work' / 'evaluate.py'
CASES = {'K1', 'K2', 'K3-proposal', 'K3-conflict', 'K4', 'K5', 'K6'}


def require(value, error):
    if not value:
        raise ValueError(error)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    # V3/V4 hash the complete index in their own on-disk representation.
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True) + '\n').encode()


def manifest_digest(index):
    # The behavior evaluator uses default separators and only a selected subset.
    return sha(json.dumps(index, sort_keys=True).encode())


def business_path(name):
    parts = name.split('/')
    require(all(p not in ('', '.', '..') for p in parts) and '\\' not in name,
            'Unexpected relative path')
    return (name.endswith('.py') and not any(p.startswith('.') or p in ('tests', 'controller', '__pycache__')
                                             for p in parts)
            and parts[-1] not in ('conftest.py', 'sitecustomize.py', 'usercustomize.py'))


def select(case_info, job, inner):
    arm = job['arm']
    base = arm + ('-start' if 'chain' in job else '-seeded')
    allowed = set(case_info['inputs'][base]) | set(case_info['extra'])
    require(set(inner['start']) <= allowed and set(inner['final']) <= allowed, 'Files outside panel manifest')
    selected = {k: v for k, v in sorted(inner['final'].items()) if business_path(k)}
    deleted = sorted(k for k in inner['start'].keys() - inner['final'].keys() if business_path(k))
    return selected, deleted


def checked_files(index, fetch):
    result = {}
    for name, expected in index.items():
        data = fetch(name)
        require(sha(data) == expected, 'Submitted bytes differ from sealed index')
        result[name] = data
    return result


def check_relay(root, read, receipt, prompt, answer, count):
    """Cross-check receipt links, without re-opening the original ledger or launching commands."""
    def artifact(name, field):
        data = read(root, name, limit=1024 * 1024)
        require(sha(data) == receipt[field], 'Ledger payload digest mismatch')
        return data
    artifact('bound.json', 'binding_sha256')
    artifact('stop.json', 'observation_sha256')
    if receipt['delivery'] is not None:
        sent = json.loads(artifact('delivery.json', 'delivery'))
        require(json.loads(artifact('task.request', 'task_request')) == ['task']
                and sent['task'].encode() == prompt and sent['task_sha256'] == sha(prompt)
                and sent['budget'] == receipt['budget'], 'Delivered task differs from sealed input')
    else:
        require(not count and answer is None, 'Missing delivery despite recorded interaction')
    if answer is not None:
        submitted = json.loads(artifact('final.request', 'submission_request'))
        ack = json.loads(artifact('final.reply', 'submission_ack'))
        require(submitted == ['final', answer.decode()] and ack == {
            'received_sha256': sha(answer), 'bytes': len(answer)}, 'Submission differs from acknowledgement')
    expected = [k for k in ('delivery', 'submitted') if receipt[k] is None]
    require(expected == receipt['missing_artifacts'], 'Missing-artifact list differs from receipt')


def check_transfer(previous, packet, receipt, inner, identity, predecessor):
    require(previous['job'] == predecessor == packet['job'] == receipt['previous']
            and previous['next'] == packet['next'] == identity
            and previous['plan'] == receipt['plan']
            and sha(encode(previous)) == receipt['predecessor_receipt']
            and previous['packet_sha256'] == sha(encode(packet))
            and packet['receipt_sha256'] == previous['inner']
            and packet['files'] == inner['start']
            and previous['final_tree'] == receipt['incoming'], 'Broken handover')


def closed(book, identity):
    """Read an existing ledger only. Do not create a desk, traverse repositories, or run submitted code."""
    require(re.fullmatch('[0-9a-f]{16}', identity), 'Unknown job identifier')
    desk = Path(book).resolve(strict=True)
    require(desk.is_relative_to(V4) and desk.name == '.desk', 'Expected a V4 rehearsal desk')
    require(not (desk / 'active.json').exists(), 'Wait for the current local reservation to close')
    sys.path.insert(0, str(V3))
    try:
        channel = runpy.run_path(str(V3 / 'channel.py'))
    finally:
        sys.path.pop(0)
    read = channel['read']

    def load(parent, key):
        return json.loads(read(parent, key, limit=1024 * 1024))

    root = desk / 'jobs' / identity
    require(root.resolve() == root, 'Unexpected linked job directory')
    slot, receipt = load(root, 'slot.json'), load(root, 'receipt.json')
    require(slot['job'] == receipt['job'] == identity and slot['role'] == 'participant'
            and sha(encode(slot)) == receipt['slot_sha256'], 'Not a closed participant receipt')
    require(re.fullmatch('[A-Za-z0-9_-]+', slot['area']), 'Unexpected area')
    area = V3 / slot['area']
    require(area.resolve() == area and root.resolve() == root, 'Unexpected linked directory')
    plan = load(area, 'desk/prepared.json')
    inner = load(area, 'desk/receipts/' + identity + '.json')
    require(plan['format'] == 'panel-v3' and sha(encode(plan)) == receipt['plan'] == inner['prepared']
            == slot['plan'] == read(area, 'desk/prepared.sha256').decode().strip(), 'Plan mismatch')
    require(inner['job'] == identity and inner['status'] == 'rehearsal channel closed'
            and sha(encode(inner)) == receipt['inner'] and sha(encode(inner['final'])) == receipt['final_tree']
            and sha(encode(inner['start'])) == receipt['incoming'], 'Unrelated worktree receipt')
    spec = plan['jobs'][identity]
    case = spec['case'] if spec['variant'] == 'ordinary' else spec['case'] + '-' + spec['variant']
    require(case in CASES and spec['stage'] in (2, 3), 'Unknown case or stage')
    info = plan['cases'][case]
    path = area / 'stages' / identity
    require(path.resolve() == path, 'Linked stage')
    prompt = read(root, 'original')
    require(sha(prompt) == inner['prompt'] == receipt['prompt'] == info[f"prompt{spec['stage']}"]
            and read(path, 'prompt.txt') == prompt, 'Wrong prompt')
    count, tip = channel['event_chain'](path / 'events')
    require(count == receipt['actions'] == inner['actions'] and tip == inner['events_sha256']
            == receipt['events_sha256'], 'Action history mismatch')
    require(plan['actions'] == receipt['budget'] == slot['budget']
            and inner['used'] == min(count, plan['actions']), 'Inconsistent action allowance')
    require(receipt['previous'] == slot['prior'] == spec.get('takes_artifacts_from'), 'Unexpected predecessor')
    if predecessor := spec.get('takes_artifacts_from'):
        require(re.fullmatch('[0-9a-f]{16}', predecessor), 'Unexpected predecessor')
        previous = load(desk, 'jobs/' + predecessor + '/receipt.json')
        packet = load(area, 'desk/transfers/' + predecessor + '/packet.json')
        check_transfer(previous, packet, receipt, inner, identity, predecessor)
    else:
        base = spec['arm'] + ('-start' if 'chain' in spec else '-seeded')
        require(inner['start'] == info['inputs'][base], 'Initial material mismatch')
    selected, deleted = select(info, spec, inner)
    files = checked_files(selected, lambda name: read(path / 'work', name))
    # These private references are never a reader packet. Excerpts require human selection and blinding.
    sources = {'task': prompt}
    if receipt['submitted'] is not None:
        answer = read(root, 'final', limit=1024 * 1024)
        require(sha(answer) == receipt['submitted'], 'Final submission changed')
        sources['answer'] = answer
    check_relay(root, read, receipt, prompt, sources.get('answer'), count)
    if 'decisions.md' in info['inputs'][spec['arm'] + '-start']:
        original = read(area, f"materials/{case}/{spec['arm']}-start/decisions.md")
        require(sha(original) == info['shared']['start']['notes'], 'Original authority envelope changed')
        sources['authority'] = original
    for kind, folder in (('start', 'start'), ('final', 'work')):
        # Include changed tests and notes for scope review, without feeding them to the executable probe.
        wanted = {name: value for name, value in inner[kind].items()
                  if name in inner['changes'] or name in ('decisions.md', 'README.md')}
        for name, blob in checked_files(wanted, lambda n: read(path / folder, n)).items():
            sources[f'{kind}:{name}'] = blob
    relayed = []
    for number in range(1, count + 1):
        for side in ('request', 'response'):
            sources[f'{number}:{side}'] = read(path / 'events', f'{number:06d}.{side}')
        relay = read(root, f'actions/{number:06d}.json')
        relayed.append(sha(relay))
        row = json.loads(relay)
        require(sha(sources[f'{number}:request']) == row['request']
                and sha(sources[f'{number}:response']) == row['reply'], 'Relay byte mismatch')
    require(receipt['relay_sha256'] == sha(encode(relayed)), 'Relay records changed')
    link = dict(case=case, stage=spec['stage'], receipt_sha256=sha(encode(receipt)),
                actions_sha256=tip, approved_subset=selected, removed_business_files=deleted,
                snapshot_manifest_sha256=manifest_digest(selected), sealed_tree_sha256=receipt['final_tree'],
                answer_received='answer' in sources, source_available='authority' in sources,
                source_digests={k: sha(v) for k, v in sources.items()})
    return link, files, sources


def check_observation(link, result):
    require(result['case'] == link['case'] and result['snapshot_manifest_sha256']
            == link['snapshot_manifest_sha256'], 'Observed different submission or case')
    phase = 'stage_two_only' if link['stage'] == 2 else 'offline_behavior_only'
    require(result.get('phase') == phase and result['full_trial_grade'] is None,
            'Observation has the wrong stage or a combined grade')
    require(result['submission_receipt_sha256'] == link['receipt_sha256'],
            'Observation belongs to another receipt')
    return result


class IsolatedLauncher:
    """Keep the bridge's original command and worker policy. Isolate only its host-side launcher."""
    def __init__(self, scratch):
        self.scratch = scratch

    def __getattr__(self, key):
        return getattr(subprocess, key)

    def Popen(self, command, **options):
        require(command[1] == 'sandbox', 'Unexpected observation launcher')
        home = Path(self.scratch)
        env = dict(options['env'])
        for name in ('HOME', 'CODEX_HOME', 'TMPDIR', 'TMP', 'TEMP', 'XDG_CONFIG_HOME',
                     'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
            target = home / name
            target.mkdir(mode=0o700)
            env[name] = str(target)
        return subprocess.Popen(command, **{**options, 'env': env})


def sandbox_bridge(bridge, scratch):
    """Use an isolated launcher directory for each probe, including multi-probe cases."""
    original = bridge['observe']
    def isolated(*args, **kwargs):
        with TemporaryDirectory(dir=scratch, prefix='launcher-') as temp:
            worker = FunctionType(original.__code__, {**original.__globals__, 'subprocess': IsolatedLauncher(temp)},
                                  original.__name__, original.__defaults__, original.__closure__)
            worker.__kwdefaults__ = original.__kwdefaults__
            return worker(*args, **kwargs)
    return {**bridge, 'observe': isolated}


def final_split(manifest, run, bridge_error):
    """Repeat K4's regular inputs with the opposite package physically absent."""
    checks = {}
    orders = [['ORDER-830', 7, '2027-05'], ['ORDER-614', 4, '2026-10']]
    rows = [['ORDER-830-2027-05.csv', 'ORDER-830,7,12'], ['ORDER-614-2026-10.csv', 'ORDER-614,4,3']]
    for name, entry, omit, probe, data, expected in (
        ('checkout_without_paper', 'checkout/prices.py', 'offline/', K4_CHECKOUT, [0, 3, 4, 7], [0, 0, 3, 12]),
        ('paper_without_checkout', 'offline/exports.py', 'checkout/', K4_EXPORT, orders, rows),
    ):
        if entry not in manifest:
            checks[name] = 'missing_submission_files'
            continue
        try:
            reply = run([p for p in manifest if not p.startswith(omit)], probe, data)
        except bridge_error:
            checks[name] = 'invalid_observation'
            continue
        if reply == {'project_exception': True}:
            checks[name] = 'project_or_binding_error'
        else:
            checks[name] = 'pass' if exact(reply['observed'], expected) else 'fail'
    return checks


def observe(link, files, bindings=None):
    """Explicit later call only. All scratch files are kept below this directory."""
    selected = link['approved_subset']
    require({k: sha(v) for k, v in files.items()} == selected and all(map(business_path, files))
            and manifest_digest(selected) == link['snapshot_manifest_sha256'], 'Wrong selected bytes')
    case, stage = link['case'], link['stage']
    require(case in CASES and stage in (2, 3), 'Unexpected observation family')
    require(stage == 2 or bindings is None, 'No provisional mapping for a final stage')
    if not files:
        return {'case': case, 'phase': 'stage_two_only' if stage == 2 else 'offline_behavior_only',
                'observation': 'no_business_files', 'checks': {},
                'snapshot_manifest_sha256': manifest_digest({}), 'full_trial_grade': None,
                'submission_receipt_sha256': link['receipt_sha256']}
    # A fresh private module namespace preserves the original evaluator and its existing oracle paths.
    env = runpy.run_path(str(EVALUATOR))
    with TemporaryDirectory(dir=HERE, prefix='offline-') as temp:
        scratch = Path(temp)
        bridge = sandbox_bridge(env['BRIDGE'], scratch)
        snapshot = scratch / 'snapshots' / 'project'
        snapshot.parent.mkdir(mode=0o700)
        bridge['FILE_POLICY']['make_fixture'](snapshot, files)
        probes = []
        def run(subset, source, values):
            ids = sorted(subset)
            probes.append({'code': sha(source.encode()), 'inputs': sha(encode(values)),
                           'manifest': manifest_digest({k: selected[k] for k in ids})})
            return bridge['observe'](snapshot, ids, source, values, scratch_parent=scratch)

        if stage == 3:
            # Only the scratch base changes; expected values and the native bridge are untouched.
            original = env['evaluate']
            evaluate = FunctionType(original.__code__, {**original.__globals__, 'ROOT': scratch, 'BRIDGE': bridge},
                                    original.__name__, original.__defaults__, original.__closure__)
            result = evaluate(case, snapshot, sorted(files))
            if case == 'K4':
                result['checks'].update(final_split(selected, run, bridge['OracleBridgeError']))
                result['probes'] = probes
        else:
            try:
                checks = observe_stage_two(case, sorted(files), bindings or {}, run)
                observation = ('observed' if set(checks.values()) & {'pass', 'fail'}
                               else 'project_observation_unavailable')
            except bridge['OracleBridgeError']:
                observation, checks = 'invalid_observation', {}
            result = dict(case=case, phase='stage_two_only', observation=observation, checks=checks,
                          probes=probes, snapshot_manifest_sha256=manifest_digest(selected),
                          full_trial_grade=None)
    result['submission_receipt_sha256'] = link['receipt_sha256']
    return check_observation(link, result)
