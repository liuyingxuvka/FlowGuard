"""Replay synthetic protocol messages only. No real participant, credential, process, or network."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from transport import (save, Blocked, MockProof, NAME, PROFILE, Trial, digest, encode, simulate, unframe)


TRIAL = Trial('a' * 16, '测试原文\n'.encode(), 'mock-engine', 'offline', 'medium', '/mock/empty',
              '/mock/cli', frozenset({'main.py'}), False, 1, 15)
PROOF = MockProof((NAME,), 'thread-0', 'session-0', 'turn-0', TRIAL.model, TRIAL.provider, True)
REPLY = encode({'remaining': 0, 'result': ['main.py']})


def sample(action=None, reviewer=False):
    thread = dict(id=PROOF.thread, sessionId=PROOF.session, ephemeral=True, environments=[], turns=[],
                  model=TRIAL.model, modelProvider=TRIAL.provider, reasoningEffort='medium', cwd=TRIAL.cwd,
                  cliVersion='mock', createdAt=0, updatedAt=0, source='appServer', status={'type': 'idle'},
                  preview='', projectId=None)
    base = dict(threadId=thread['id'], turnId=PROOF.turn)

    def event(method, **params):
        return {'method': method, 'params': {**base, **params}}

    def item_pair(kind, key, **fields):
        item = dict(type=kind, id=key, **fields)
        return [event('item/started', item=deepcopy(item), startedAtMs=0),
                event('item/completed', item=item, completedAtMs=0)]

    turn = dict(id=PROOF.turn, status='inProgress', items=[])
    data = [
        {'id': 1, 'result': dict(codexHome=TRIAL.cli_home, userAgent='mock', platformOs='linux',
                                 platformFamily='unix')},
        {'id': 2, 'result': dict(thread=thread, model=TRIAL.model, modelProvider=TRIAL.provider,
                                 reasoningEffort=TRIAL.effort, approvalPolicy='never', approvalsReviewer='user',
                                 cwd=TRIAL.cwd, runtimeWorkspaceRoots=[], instructionSources=[],
                                 activePermissionProfile={'id': PROFILE},
                                 sandbox={'type': 'readOnly', 'networkAccess': False})},
        {'method': 'thread/started', 'params': {'thread': deepcopy(thread)}},
        {'id': 3, 'result': {'turn': turn}},
        {'method': 'turn/started', 'params': {'threadId': PROOF.thread, 'turn': deepcopy(turn)}},
        *item_pair('userMessage', 'user', content=[{'type': 'text', 'text': TRIAL.prompt.decode(),
                                                   'text_elements': []}]),
    ]
    if not reviewer:
        args = {'action': action or ['list']}
        opened, closed = item_pair('dynamicToolCall', 'call-1', tool=NAME, namespace=None,
                                   arguments=args, status='inProgress')
        closed['params']['item'].update(status='completed', success=True,
                                       contentItems=[{'type': 'inputText', 'text': REPLY.decode()}])
        request = event('item/tool/call', callId='call-1', tool=NAME, arguments=args)
        data.extend([opened, dict(request, id=77), closed])
    usage = dict(inputTokens=10, outputTokens=5, totalTokens=15, cachedInputTokens=0, reasoningOutputTokens=0)
    data += [
        *item_pair('agentMessage', 'answer', phase='final_answer', text='mock reply'),
        event('thread/tokenUsage/updated', tokenUsage={'total': usage, 'last': usage}),
        {'method': 'turn/completed', 'params': {'threadId': PROOF.thread, 'turn': dict(turn, status='completed')}},
    ]
    return data


def verify_schema(schema, outgoing):
    """Check used method names, required fields and field spelling, not a full JSON Schema validator."""
    def load(name):
        return json.loads((schema / (name + '.json')).read_bytes())

    def methods(name):
        return {row['properties']['method']['enum'][0] for row in load(name)['oneOf']}

    def fields(spec, value):
        assert set(spec.get('required', ())) <= set(value) <= set(spec['properties']), value.keys()

    for event in outgoing:
        if 'method' not in event:
            fields(load('DynamicToolCallResponse'), event['result'])
        elif 'id' in event:
            assert event['method'] in methods('ClientRequest')
            path = {'initialize': 'v1/InitializeParams', 'thread/start': 'v2/ThreadStartParams',
                    'turn/start': 'v2/TurnStartParams'}[event['method']]
            fields(load(path), event['params'])
        else:
            assert event['method'] in methods('ClientNotification')
    fields(load('v2/ThreadStartParams')['definitions']['DynamicToolSpec']['oneOf'][0],
           outgoing[2]['params']['dynamicTools'][0])
    for event in sample():
        if 'method' not in event:
            fields(load({1: 'v1/InitializeResponse', 2: 'v2/ThreadStartResponse',
                         3: 'v2/TurnStartResponse'}[event['id']]), event['result'])
            continue
        assert event['method'] in methods('ServerRequest' if 'id' in event else 'ServerNotification')
        kind = {'item/started': 'v2/ItemStartedNotification', 'item/completed': 'v2/ItemCompletedNotification',
                'thread/started': 'v2/ThreadStartedNotification', 'turn/started': 'v2/TurnStartedNotification',
                'turn/completed': 'v2/TurnCompletedNotification', 'item/tool/call': 'DynamicToolCallParams',
                'thread/tokenUsage/updated': 'v2/ThreadTokenUsageUpdatedNotification'}[event['method']]
        fields(load(kind), event['params'])
    return digest((schema / 'codex_app_server_protocol.schemas.json').read_bytes())


def replay(root, data, trial=TRIAL, proof=PROOF, gate=lambda raw: REPLY, emit=lambda raw: None):
    frames = (it if type(it) is bytes else encode(it) for it in data)
    return simulate(root, trial, frames, gate, proof, emit)


def rejection(callback, reason):
    try:
        callback()
    except Blocked as error:
        assert reason in str(error), (reason, str(error))
    else:
        raise AssertionError(f'missing rejection for {reason}')


def negative(root, reason, data, trial=TRIAL, proof=PROOF, gate=lambda raw: REPLY):
    rejection(lambda: replay(root, data, trial, proof, gate), reason)
    assert (root / 'active.json').exists()
    record = unframe((root / (trial.job + '.json')).read_bytes())
    assert record['status'] == 'offline blocked' and record['ai_sessions'] == record['scored'] == 0
    rejection(lambda: replay(root, sample()), 'unresolved earlier dispatch')


def changed(idx, key, value):
    data = sample()
    node = data[idx]
    for name in key[:-1]:
        node = node[name]
    node[key[-1]] = value
    return data


def offline(root):
    writes, actions = [], []

    def gate(raw):
        actions.append(raw)
        review = replace(TRIAL, job='b' * 16, role='reviewer', actions=0)
        rejection(lambda: replay(root / 'good', sample(reviewer=True), review, replace(PROOF, tools=())),
                  'busy shared slot')
        return REPLY

    record = replay(root / 'good', sample(), gate=gate, emit=lambda wire: writes.append(unframe(wire)))
    assert not (root / 'good' / 'active.json').exists()
    assert record['status'] == 'offline accepted' and record['total_tokens'] == 15
    assert record['attempts'] == 1 and record['answer_sha256'] == digest(b'mock reply')
    assert all(word not in encode(record) for word in [b'createdAt', b'duration', b'startedAt', b'mock reply'])
    assert actions == [encode(['list'])]
    assert writes[0]['params']['capabilities']['experimentalApi']
    thread, turn = writes[2]['params'], writes[3]['params']
    assert thread['ephemeral'] and not thread['allowProviderModelFallback']
    assert thread['environments'] == turn['environments'] == [] and len(thread['dynamicTools']) == 1
    assert writes[4]['id'] == 77
    schema_hash = verify_schema(HERE / 'tmp/schema', writes)
    rejection(lambda: replay(root / 'good', sample()), 'job already recorded')
    negative(root / 'good', 'reused thread', sample(), trial=replace(TRIAL, job='b' * 16))

    review_out = []
    replay(root / 'review', sample(reviewer=True), replace(TRIAL, role='reviewer', actions=0),
           replace(PROOF, tools=()), emit=lambda raw: review_out.append(unframe(raw)))
    assert review_out[2]['params']['dynamicTools'] == []
    for idx, action in enumerate([['guard', 'new-task', '-'], ['guard', 'show', '--last']]):
        sent = []
        replay(root / f'guard-{idx}', sample(action), replace(TRIAL, guard=True),
               gate=lambda raw: sent.append(raw) or REPLY)
        assert sent == [encode(action)]

    messages = sample()
    variants = [
        ('disconnect', messages[:-1]),
        ('simulated process collection', messages, TRIAL, replace(PROOF, fully_drained=False)),
        ('simulated execution model', messages, TRIAL, replace(PROOF, execution_model='different')),
        ('terminal proof belongs', messages, TRIAL, replace(PROOF, turn='turn-3')),
        ('tool inventory', messages, TRIAL, replace(PROOF, tools=(NAME, 'shell'))),
        ('configured model', changed(1, ['result', 'model'], 'different')),
        ('fresh, isolated', changed(1, ['result', 'thread', 'environments'], None)),
        ('fresh, isolated', changed(1, ['result', 'thread', 'parentThreadId'], 'parent')),
        ('fresh, isolated', changed(1, ['result', 'thread', 'preview'], 'previous')),
        ('item outside task', messages[:5] + messages[7:]),
        ('inherited configuration', changed(1, ['result', 'instructionSources'], ['mock-instruction'])),
        ('inherited configuration', changed(1, ['result', 'sandbox', 'networkAccess'], True)),
        ('inherited configuration', changed(1, ['result', 'activePermissionProfile', 'id'], ':workspace')),
        ('wrong turn', changed(8, ['params', 'turnId'], 'another')),
        ('wrong thread', changed(8, ['params', 'threadId'], 'another')),
        ('unexpected dynamic tool', changed(8, ['params', 'tool'], 'unregistered')),
        ('unexpected RPC request', changed(8, ['method'], 'item/commandExecution/requestApproval')),
        ('ambient tool', changed(7, ['params', 'item', 'type'], 'commandExecution')),
        ('unexpected guard action', sample(['guard', 'show', '--last'])),
        ('unexpected guard action', sample(['guard', 'new-task', 'alternate']), replace(TRIAL, guard=True)),
        ('unexpected action', sample(['shell'])),
        ('file outside', sample(['read', '../other'])),
        ('duplicate request ID', messages[:9] + [messages[8]] + messages[9:], replace(TRIAL, actions=2),
         PROOF, lambda raw: encode({'remaining': 1, 'result': ['main.py']})),
        ('budget exceeded', messages, replace(TRIAL, actions=0)),
        ('token budget exceeded', messages, replace(TRIAL, tokens=14)),
        ('incomplete terminal', messages[:-2] + messages[-1:]),
        ('missing successful terminal', changed(-1, ['params', 'turn', 'status'], 'interrupted')),
        ('unexpected terminal items', changed(-1, ['params', 'turn', 'items'],
                                              [{'type': 'fileChange', 'id': 'unexpected'}])),
        ('model rerouted', messages[:-1] + [{'method': 'model/rerouted',
                                             'params': {'threadId': PROOF.thread}}]),
        ('duplicate field', [b'{"id":1,"id":2}\n']),
        ('wrong channel', messages, TRIAL, PROOF, lambda raw: encode({'denied': 'channel unavailable'})),
        ('tool is not exposed', messages, replace(TRIAL, role='reviewer'), replace(PROOF, tools=())),
    ]
    for counter, case in enumerate(variants):
        negative(root / str(counter), *case)
    print('mock successes=4, negative fixtures=', len(variants),
          ', shared busy slot, job and thread replay rejected; model calls=0, scores=0', sep='')
    print('experimental schema sha256', schema_hash)
    if sys.argv[1:] == ['--evidence']:
        rejected = [unframe((root / str(i) / (TRIAL.job + '.json')).read_bytes()) for i in range(len(variants))]
        save(HERE / 'offline-checks.json', {
            'source': 'installed CLI experimental JSON schema and simulated frames only',
            'schema_sha256': schema_hash, 'ai_sessions': 0, 'scored': 0, 'positive_cases': 4,
            'negative_cases': len(variants), 'synthetic_success_receipt': record,
            'verified_denials': [row['reason'] for row in rejected],
            'extra_checks': ['occupied slot', 'replayed job', 'reused thread'],
            'scripts': {name: digest((HERE / name).read_bytes()) for name in ['test_offline.py', 'transport.py']}
        })


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Checks require assertions')
    with TemporaryDirectory(dir=HERE / 'tmp') as work:
        offline(Path(work))
