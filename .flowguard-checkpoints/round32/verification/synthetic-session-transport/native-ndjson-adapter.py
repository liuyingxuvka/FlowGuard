"""Validate a captured Codex App Server v2 session. This program cannot launch one.

Each capture line wraps one native stdio message as {"direction":"sent" or
"received","message":{...}}. Start the capture at thread/start after transport
initialization. This profile uses controller-dispatched dynamic tools only.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from jsonschema import Draft7Validator


class ProtocolError(ValueError):
    """A capture does not establish the required protocol evidence."""


REQUESTS = {
    'thread/start': ('v2/ThreadStartParams', 'v2/ThreadStartResponse'),
    'turn/start': ('v2/TurnStartParams', 'v2/TurnStartResponse'),
    'turn/interrupt': ('v2/TurnInterruptParams', 'v2/TurnInterruptResponse'),
}
NOTIFICATIONS = {
    'thread/started', 'thread/status/changed', 'turn/started', 'turn/completed',
    'thread/tokenUsage/updated', 'item/started', 'item/completed',
    'item/agentMessage/delta', 'item/plan/delta', 'item/reasoning/summaryPartAdded',
    'item/reasoning/summaryTextDelta', 'item/reasoning/textDelta',
    'turn/diff/updated', 'turn/plan/updated', 'serverRequest/resolved',
}
ALLOWED_ITEMS = {'userMessage', 'agentMessage', 'plan', 'reasoning', 'dynamicToolCall'}


def require(condition, reason):
    if not condition:
        raise ProtocolError(reason)


def unique_json(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), 'duplicate JSON field')
    return value


def decode(raw):
    def invalid_constant(_):
        raise ProtocolError('non-finite JSON number')

    return json.loads(raw, object_pairs_hook=unique_json, parse_constant=invalid_constant)


def integer(value):
    return type(value) is int and value >= 0


def identifier(value):
    return isinstance(value, str) and bool(value)


def stable_digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class Schemas:
    def __init__(self, root):
        names = {name for pair in REQUESTS.values() for name in pair}
        names.update(('ServerNotification', 'DynamicToolCallParams', 'DynamicToolCallResponse'))
        contents = {name: (root / (name + '.json')).read_bytes() for name in sorted(names)}
        self.digest = stable_digest({name: sha256(raw).hexdigest() for name, raw in contents.items()})
        self.validators = {name: Draft7Validator(decode(raw)) for name, raw in contents.items()}
        schema = self.validators['ServerNotification'].schema
        by_method = {branch['properties']['method']['enum'][0]: branch for branch in schema['oneOf']}
        require(NOTIFICATIONS <= by_method.keys(), 'native schema lacks a registered notification')
        self.notifications = {
            method: Draft7Validator({'definitions': schema['definitions'], **by_method[method]})
            for method in NOTIFICATIONS
        }

    def validate(self, name, value):
        require(self.validators[name].is_valid(value), f'invalid native {name} shape')


class Session:
    def __init__(self, schemas, policy):
        self.schemas, self.policy = schemas, policy
        require(isinstance(policy, dict) and set(policy) == {'model', 'provider', 'effort', 'commands', 'tokens', 'tools'},
                'registration policy needs model, provider, effort, budgets, and tools')
        require(all(identifier(policy[key]) for key in ('model', 'provider', 'effort')),
                'registration needs nonempty model, provider and effort')
        require(all(integer(policy[key]) for key in ('commands', 'tokens')), 'invalid registered budget')
        tools = policy['tools']
        require(isinstance(tools, list) and all(identifier(tool) for tool in tools)
                and len(set(tools)) == len(tools), 'registered tools must have distinct names')
        self.requests, self.calls, self.call_tools = {}, {}, {}
        self.methods, self.thread, self.turn, self.started, self.terminal = set(), None, None, False, None
        self.items, self.seen_items, self.tokens = {}, set(), None
        self.tool_specs, self.dynamic_items, self.thread_acknowledged = (), {}, False

    def request(self, message):
        method, rpc_id = message['method'], message['id']
        require(method in REQUESTS and method not in self.methods and rpc_id not in self.requests,
                'unexpected or repeated client request')
        params = message.get('params')
        self.schemas.validate(REQUESTS[method][0], params)
        if method == 'thread/start':
            require(not self.methods and params.get('ephemeral') is True and params.get('environments') == []
                    and params.get('allowProviderModelFallback') is False
                    and params.get('model') == self.policy['model']
                    and params.get('modelProvider') == self.policy['provider'], 'fresh thread controls differ')
            specs = params.get('dynamicTools') or []
            require(all(tool.get('type') == 'function' for tool in specs)
                    and sorted(tool['name'] for tool in specs)
                    == sorted(self.policy['tools']), 'advertised tools differ from registration')
            self.tool_specs = sorted(specs, key=lambda tool: tool['name'])
        elif method == 'turn/start':
            require(self.thread_acknowledged and params.get('threadId') == self.thread
                    and params.get('model') == self.policy['model'] and params.get('effort') == self.policy['effort']
                    and params.get('environments', []) == [] and not params.get('parentTurnId')
                    and not params.get('rootTurnId') and not params.get('additionalContext')
                    and 'toolOutput' not in params and all(item['type'] == 'text' for item in params['input']),
                    'turn model, context or environment differs')
        else:
            self.check_turn(params)
            require(self.started and self.terminal is None, 'interrupt does not target the active turn')
        self.methods.add(method)
        self.requests[rpc_id] = method

    def response(self, message):
        method = self.requests.pop(message['id'], None)
        require(method is not None and 'result' in message and 'error' not in message,
                'missing successful acknowledgement of client request')
        result = message['result']
        self.schemas.validate(REQUESTS[method][1], result)
        if method == 'thread/start':
            thread = result['thread']
            require(thread['ephemeral'] is True and thread['turns'] == [] and not thread.get('forkedFromId')
                    and not thread.get('parentThreadId') and not thread.get('environments')
                    and result['model'] == self.policy['model'] and result['modelProvider'] == self.policy['provider']
                    and thread['modelProvider'] == self.policy['provider']
                    and thread.get('model', self.policy['model']) == self.policy['model'],
                    'acknowledged thread is reused or its model controls differ')
            self.set_thread(thread['id'])
            self.thread_acknowledged = True
        elif method == 'turn/start':
            self.set_turn(result['turn']['id'])
            for item in result['turn']['items']:
                self.check_item(item)

    def set_thread(self, value):
        require(identifier(value) and self.thread in (None, value), 'thread identity differs')
        self.thread = value

    def set_turn(self, value):
        require(identifier(value) and self.turn in (None, value), 'turn identity differs')
        self.turn = value

    def check_turn(self, params):
        require(self.thread and self.turn and params['threadId'] == self.thread and params['turnId'] == self.turn,
                'event belongs to another thread or turn')

    def tool_request(self, message):
        require(message['method'] == 'item/tool/call' and self.started and self.terminal is None,
                'unexpected server tool request')
        params = message.get('params')
        self.schemas.validate('DynamicToolCallParams', params)
        self.check_turn(params)
        rpc_id, call_id = message['id'], params['callId']
        require(rpc_id not in self.calls and identifier(call_id) and call_id not in self.call_tools
                and params['tool'] in self.policy['tools'] and not params.get('namespace'),
                'unregistered or repeated dynamic tool attempt')
        self.call_tools[call_id] = params['tool']
        self.calls[rpc_id] = False

    def tool_response(self, message):
        rpc_id = message['id']
        require(self.calls.get(rpc_id) is False and 'result' in message and 'error' not in message,
                'dynamic tool acknowledgement does not match an outstanding request')
        self.schemas.validate('DynamicToolCallResponse', message['result'])
        self.calls[rpc_id] = True

    def notification(self, message):
        method = message['method']
        require(method in self.schemas.notifications, f'unapproved server notification: {method}')
        require(self.schemas.notifications[method].is_valid(message), 'invalid native notification shape')
        params = message['params']
        if method == 'thread/started':
            require('thread/start' in self.methods, 'unexpected thread notification')
            self.set_thread(params['thread']['id'])
        elif method == 'turn/started':
            require('turn/start' in self.methods and not self.started and params['threadId'] == self.thread
                    and params['turn']['status'] == 'inProgress', 'unexpected turn startup')
            self.set_turn(params['turn']['id'])
            for item in params['turn']['items']:
                self.check_item(item)
            self.started = True
        elif method == 'turn/completed':
            require(self.started and self.terminal is None and params['threadId'] == self.thread
                    and params['turn']['id'] == self.turn, 'unmatched or repeated terminal notification')
            status = params['turn']['status']
            require(status in {'completed', 'interrupted', 'failed'}, 'turn acknowledgement is not terminal')
            require(all(self.calls.values()) and not self.items, 'terminal turn leaves activity unacknowledged')
            for item in params['turn']['items']:
                self.check_item(item)
            self.terminal = status
        else:
            if 'turnId' in params:
                self.check_turn(params)
            elif 'threadId' in params:
                require(self.thread and params['threadId'] == self.thread, 'notification belongs to another thread')
            if method in {'item/started', 'item/completed'}:
                require(self.started and self.terminal is None, 'tool or display item is outside the active turn')
                item = params['item']
                self.check_item(item)
                self.read_item(method, item)
            if method == 'thread/tokenUsage/updated':
                require(self.started, 'token counter precedes the turn')
                total = params['tokenUsage']['total']['totalTokens']
                require(integer(total) and (self.tokens is None or total >= self.tokens),
                        'native cumulative token counter is invalid or regressed')
                self.tokens = total

    def check_item(self, item):
        require(item['type'] in ALLOWED_ITEMS, 'unapproved native tool or item')
        if item['type'] == 'dynamicToolCall':
            require(item['tool'] in self.policy['tools'] and not item.get('namespace')
                    and self.dynamic_items.setdefault(item['id'], item['tool']) == item['tool'],
                    'unregistered dynamic tool item')

    def read_item(self, method, item):
        item_id, kind = item['id'], item['type']
        require(identifier(item_id), 'item identity is empty')
        if method == 'item/started':
            require(item_id not in self.seen_items, 'repeated item startup')
            self.items[item_id] = kind
            self.seen_items.add(item_id)
        else:
            started_kind = self.items.pop(item_id, None)
            require(started_kind in (None, kind) and (started_kind is not None or item_id not in self.seen_items),
                    'repeated item completion or category changed')
            self.seen_items.add(item_id)

    def accept(self, entry):
        require(isinstance(entry, dict) and set(entry) == {'direction', 'message'}, 'invalid capture envelope')
        side, message = entry['direction'], entry['message']
        require(side in ('sent', 'received') and isinstance(message, dict), 'invalid capture direction or message')
        require('method' not in message or identifier(message['method']), 'invalid RPC method')
        if 'id' in message:
            require(type(message['id']) is int or identifier(message['id']), 'invalid RPC identity')
            if side == 'sent':
                (self.request if 'method' in message else self.tool_response)(message)
            else:
                (self.tool_request if 'method' in message else self.response)(message)
        else:
            require(side == 'received' and identifier(message.get('method')), 'unexpected client notification')
            self.notification(message)


def validate_capture(lines, schemas, policy, *, synthetic=False, previous_thread_digests=()):
    session = Session(schemas, policy)
    for line in lines:
        session.accept(decode(line))
    thread_digest = stable_digest(session.thread)
    require(session.thread_acknowledged and thread_digest not in previous_thread_digests and session.turn and session.started
            and session.terminal and not session.requests, 'fresh thread or acknowledged terminal state is missing')
    require(not Counter(session.dynamic_items.values()) - Counter(session.call_tools.values()),
            'visible tool activity has no matching broker requests')
    commands = len(session.call_tools)
    token_budget = None if session.tokens is None else session.tokens <= policy['tokens']
    return {
        'mode': 'synthetic-transport' if synthetic else 'unverified-capture',
        'scoring_eligible': False,
        'control_sha256': stable_digest((policy, session.tool_specs)),
        'native_schemas_sha256': schemas.digest,
        'thread_sha256': thread_digest,
        'turn_sha256': stable_digest(session.turn),
        'configured_model_matched': True,
        'effective_provider_model_verified': False,
        'terminal_status': session.terminal,
        'commands': commands,
        'within_command_budget': commands <= policy['commands'],
        'observed_cumulative_tokens': session.tokens,
        'within_observed_token_budget': token_budget,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('schema_root', type=Path)
    parser.add_argument('policy', type=Path)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--synthetic', action='store_true')
    args = parser.parse_args()
    try:
        with args.capture.open('rb') as capture:
            result = validate_capture(capture, Schemas(args.schema_root), decode(args.policy.read_bytes()),
                                      synthetic=args.synthetic)
    except (ValueError, OSError) as error:
        print(f'native capture rejected: {error}', file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
