"""Synthetic event checks using the installed App Server v2 schemas. No subprocesses."""

from copy import deepcopy
import json
import importlib.util
from pathlib import Path
import sys


path = Path(__file__).with_name('native-ndjson-adapter.py')
spec = importlib.util.spec_from_file_location('native_ndjson_adapter', path)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


POLICY = {'model': 'fixture-model', 'provider': 'fixture-provider', 'effort': 'medium',
          'commands': 1, 'tokens': 20, 'tools': ['fixture_read']}


def sent(**message):
    return {'direction': 'sent', 'message': message}


def received(**message):
    return {'direction': 'received', 'message': message}


def capture():
    model, provider = POLICY['model'], POLICY['provider']
    cwd, thread, turn = '/fixture', 'fixture-thread', 'fixture-turn'
    fresh = {'id': thread, 'sessionId': 'fixture-session', 'cliVersion': 'synthetic', 'cwd': cwd,
             'ephemeral': True, 'createdAt': 1, 'updatedAt': 1, 'preview': '', 'turns': [],
             'projectId': None, 'source': 'appServer', 'status': {'type': 'idle'},
             'modelProvider': provider, 'model': model}
    starting = {'id': turn, 'status': 'inProgress', 'items': []}
    counters = {'cachedInputTokens': 1, 'inputTokens': 6, 'outputTokens': 4,
                'reasoningOutputTokens': 2, 'totalTokens': 10}
    tool = {'type': 'function', 'name': 'fixture_read', 'description': 'Read a synthetic file.',
            'inputSchema': {'type': 'object'}}
    item = {'id': 'fixture-item', 'type': 'dynamicToolCall', 'tool': 'fixture_read',
            'arguments': {}, 'status': 'inProgress'}
    completed = {**item, 'status': 'completed'}
    return [
        sent(id=1, method='thread/start', params={'model': model, 'modelProvider': provider, 'ephemeral': True,
                                                 'allowProviderModelFallback': False, 'environments': [],
                                                 'dynamicTools': [tool]}),
        received(method='thread/started', params={'thread': fresh}),
        received(id=1, result={'model': model, 'modelProvider': provider, 'cwd': cwd, 'thread': fresh,
                               'approvalPolicy': 'never', 'approvalsReviewer': 'user', 'sandbox': {'type': 'readOnly'}}),
        sent(id=2, method='turn/start', params={'threadId': thread, 'model': model, 'effort': 'medium',
                                               'input': [{'type': 'text', 'text': 'Synthetic.', 'text_elements': []}]}),
        received(method='turn/started', params={'threadId': thread, 'turn': starting}),
        received(id=2, result={'turn': starting}),
        received(method='item/started', params={'threadId': thread, 'turnId': turn, 'startedAtMs': 1, 'item': item}),
        received(id='broker', method='item/tool/call', params={'threadId': thread, 'turnId': turn,
                                                              'callId': 'fixture-call', 'tool': 'fixture_read',
                                                              'arguments': {}}),
        sent(id='broker', result={'contentItems': [], 'success': False}),
        received(method='item/completed', params={'threadId': thread, 'turnId': turn, 'completedAtMs': 1,
                                                   'item': completed}),
        received(method='thread/tokenUsage/updated', params={'threadId': thread, 'turnId': turn,
                                                              'tokenUsage': {'total': counters, 'last': counters}}),
        received(method='turn/completed', params={'threadId': thread,
                                                   'turn': {'id': turn, 'status': 'completed', 'items': [completed]}}),
    ]


def smoke(schema_root):
    schemas = adapter.Schemas(schema_root)

    def observe(events, policy=POLICY, **options):
        return adapter.validate_capture((json.dumps(entry) for entry in events), schemas, policy,
                                        synthetic=True, **options)

    def rejected(events, reason, **options):
        try:
            observe(events, **options)
        except adapter.ProtocolError as error:
            assert reason in str(error), str(error)
        else:
            raise AssertionError(reason)

    events = capture()
    good = observe(events)
    assert good['mode'] == 'synthetic-transport' and not good['scoring_eligible']
    assert good['configured_model_matched'] and not good['effective_provider_model_verified']
    assert good['terminal_status'] == 'completed' and good['commands'] == 1
    assert good['observed_cumulative_tokens'] == 10 and good['within_observed_token_budget']
    assert good['within_command_budget']
    overflow = observe(events, {**POLICY, 'commands': 0, 'tokens': 9})
    assert not overflow['within_command_budget'] and not overflow['within_observed_token_budget']
    missing_tokens = observe(events[:10] + events[11:])
    assert missing_tokens['within_observed_token_budget'] is None
    tool_schema_changed = deepcopy(events)
    tool_schema_changed[0]['message']['params']['dynamicTools'][0]['inputSchema'] = {'type': 'string'}
    assert observe(tool_schema_changed)['control_sha256'] != good['control_sha256']
    reversed_ack = events[:4] + [events[5], events[4]] + events[6:]
    assert observe(reversed_ack)['terminal_status'] == 'completed'
    rejected(events[:-1], 'terminal state is missing')
    rejected(events[:8] + events[9:], 'activity unacknowledged')
    rejected(events[:7] + events[9:], 'no matching broker requests')
    rejected(events, 'fresh thread', previous_thread_digests={good['thread_sha256']})
    wrong_model = deepcopy(events)
    wrong_model[2]['message']['result']['model'] = 'unexpected'
    rejected(wrong_model, 'model controls differ')
    bogus_shape = deepcopy(events)
    del bogus_shape[11]['message']['params']['turn']['items']
    rejected(bogus_shape, 'invalid native notification shape')
    rerouted = received(method='model/rerouted', params={})
    rejected(events[:6] + [rerouted] + events[6:], 'unapproved server notification')
    duplicate_call = received(id='alternate', method='item/tool/call', params=events[7]['message']['params'])
    rejected(events[:8] + [duplicate_call] + events[8:], 'repeated dynamic tool attempt')
    unapproved_tool = deepcopy(events)
    unapproved_tool[5]['message']['result']['turn']['items'] = [
        {'id': 'web', 'type': 'webSearch', 'query': 'fixture'}]
    rejected(unapproved_tool, 'unapproved native tool or item')
    authentication_error = received(id=1, error={'code': 401, 'message': 'synthetic authentication failure'})
    rejected([events[0], authentication_error], 'missing successful acknowledgement')
    print('15 synthetic transport controls passed; 0 client/model processes started')


if __name__ == '__main__':
    smoke(Path(sys.argv[1]))
