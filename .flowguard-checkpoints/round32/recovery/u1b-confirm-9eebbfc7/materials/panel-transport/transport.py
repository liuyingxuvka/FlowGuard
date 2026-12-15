"""Strict offline app-server transcript simulator. No network, shell, model or login client."""
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re


NAME = 'project_action'
PROFILE = 'panel_offline'
BLOCK = 8192
LIMIT = 1024 * 1024
MODE = 'offline synthetic transcript only; no model, unregistered, unscored'


class Blocked(Exception):
    """A failed attempt never clears its reservation."""


def verify(ok, reason):
    if not ok:
        raise Blocked(reason)


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False,
                       ensure_ascii=False) + '\n').encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        verify(key not in result, 'duplicate field')
        result[key] = value
    return result


def unframe(raw, limit=LIMIT):
    verify(type(raw) is bytes and 0 < len(raw) <= limit and raw.endswith(b'\n')
           and raw.count(b'\n') == 1, 'invalid JSON line')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs,
                      parse_constant=lambda _: verify(False, 'non-finite value'))
    verify(type(data) is dict, 'expected object')
    return data


def identifier(value):
    verify(type(value) is str and re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}', value), 'invalid identity')
    return value


def sync(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, record):
    data = encode(record)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o400), 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    sync(path.parent)


@dataclass(frozen=True)
class Trial:
    job: str
    prompt: bytes
    model: str
    provider: str
    effort: str
    cwd: str
    cli_home: str
    files: frozenset[str]
    guard: bool
    actions: int
    tokens: int
    role: str = 'worker'


@dataclass(frozen=True)
class MockProof:
    """Fixture supplied independently of the simulated wire, never actual execution evidence."""
    tools: tuple[str, ...]
    thread: str
    session: str
    turn: str
    execution_model: str
    provider: str
    fully_drained: bool


def validate_action(args, trial):
    verify(type(args) is dict and set(args) == {'action'}, 'unexpected tool arguments')
    parts = args['action']
    verify(type(parts) is list and parts and len(encode(parts)) <= BLOCK, 'action size or shape')
    operation, *args = parts
    if operation == 'page':
        verify(len(args) == 2 and all(type(n) is int for n in args) and 0 < args[0] <= trial.actions
               and 0 <= args[1] < 65536, 'page outside channel')
    else:
        verify(all(type(p) is str and '\x00' not in p for p in parts), 'action requires strings')
        if operation == 'guard':
            query = len(args) in (2, 3) and args[0] == 'show' and bool(args[1]) and not args[1].startswith('-')
            verify(trial.guard and (args in (['new-task', '-'], ['show', '--last'])
                   or (query and (len(args) == 2 or args[2] == '--full'))), 'unexpected guard action')
        else:
            arity = {'list': 0, 'read': 1, 'find': 1, 'diff': 0, 'history': 0, 'test': 0,
                     'replace': 3, 'create': 2, 'delete': 1}
            verify(arity.get(operation) == len(args), 'unexpected action')
            if operation in ('read', 'replace', 'create', 'delete'):
                path = args[0]
                verify(path in trial.files and '\\' not in path and not path.startswith('.flowguard/cache/')
                       and all(p not in ('', '.', '..', '.git', '__pycache__', '.pytest_cache')
                               for p in path.split('/')), 'file outside current manifest')
                if operation != 'read':
                    verify(path not in ('AGENTS.md', 'pyproject.toml', 'conftest.py',
                                        'tests/test_flowguard_intent.py'), 'immutable startup file')
    return encode(parts)


def startup(trial):
    tools = [] if trial.role == 'reviewer' else [{
        'type': 'function', 'name': NAME, 'description': (
            'Send one project action. Available operations are list, read(path), find(text), diff, '
            'history, replace(path, old, new), create(path, text), delete(path), test and page(index, offset). '
            'For project-specific commands use guard followed by command arguments when instructed by project files.'),
        'inputSchema': {'type': 'object', 'properties': {'action': {
            'type': 'array', 'minItems': 1, 'maxItems': 4,
            'items': {'anyOf': [{'type': 'string'}, {'type': 'integer'}]}}},
            'required': ['action'], 'additionalProperties': False}}]
    return {'id': 2, 'method': 'thread/start', 'params': {
        'model': trial.model, 'modelProvider': trial.provider, 'allowProviderModelFallback': False,
        'ephemeral': True, 'environments': [], 'runtimeWorkspaceRoots': [], 'selectedCapabilityRoots': [],
        'approvalPolicy': 'never', 'approvalsReviewer': 'user', 'permissions': PROFILE,
        'cwd': trial.cwd, 'dynamicTools': tools, 'experimentalRawEvents': False,
        'config': {'model_reasoning_effort': trial.effort, 'web_search': 'disabled',
                   'mcp_servers': {}, 'plugins': {}, 'allow_login_shell': False,
                   'shell_environment_policy': {'inherit': 'none'},
                   'features': {'multi_agent': False, 'multi_agent_v2': False,
                                'skip_host_skill_discovery': True}}}}


class Protocol:
    """Wire events arrive in strict synthetic order. Any unhandled shape ends the attempt."""
    def __init__(self, trial, proof, gate, directory):
        self.trial, self.proof, self.gate, self.directory = trial, proof, gate, directory
        self.phase = 'init'
        self.thread = self.session = self.turn = None
        self.items, self.calls, self.pending = {}, {}, {}
        self.rpc_ids = set()
        self.answer = self.total = None
        self.attempts = 0
        self.user_seen = False
        self.started = False
        self.thread_notice = False
        self.input = [{'type': 'text', 'text': trial.prompt.decode('utf-8'), 'text_elements': []}]

    def initialize(self):
        expected = () if self.trial.role == 'reviewer' else (NAME,)
        verify(self.proof.tools == expected, 'no independent mock tool inventory')
        return {'id': 1, 'method': 'initialize', 'params': {
                'clientInfo': {'name': 'offline_panel', 'version': '0.1'},
                'capabilities': {'experimentalApi': True, 'explicitGatewayOauth': True}}}

    def reserve(self, kind, value):
        identifier(value)
        slot = self.directory / (kind + '-' + digest(value.encode()))
        verify(not os.path.lexists(slot), 'reused ' + kind)
        save(slot, {'job': self.trial.job, kind: value})

    def inspect_thread(self, thread):
        t = self.trial
        verify(thread.get('ephemeral') is True and thread.get('environments') == []
               and thread.get('turns') == [] and thread.get('cwd') == t.cwd
               and thread.get('preview') == '' and thread.get('projectId') is None
               and thread.get('source') == 'appServer'
               and thread.get('modelProvider') == t.provider and thread.get('model') == t.model
               and thread.get('reasoningEffort') == t.effort
               and all(thread.get(name) is None for name in ('forkedFromId', 'parentThreadId',
                                                               'attachedToThreadId', 'path')),
               'thread lacks fresh, isolated configuration')
        ids = identifier(thread['id']), identifier(thread['sessionId'])
        if self.thread is None:
            self.thread, self.session = ids
            self.reserve('thread', self.thread)
            self.reserve('session', self.session)
        verify(ids == (self.thread, self.session), 'thread/session mismatch')

    def response(self, frame):
        t = self.trial
        verify(set(frame) == {'id', 'result'} and type(frame['id']) is int, 'invalid RPC response')
        result = frame['result']
        if self.phase == 'init' and frame['id'] == 1:
            verify(result.get('codexHome') == t.cli_home, 'unexpected CLI home')
            self.phase = 'thread'
            return [{'method': 'initialized'}, startup(t)]
        if self.phase == 'thread' and frame['id'] == 2:
            verify(result.get('model') == t.model and result.get('modelProvider') == t.provider
                   and result.get('reasoningEffort') == t.effort, 'unexpected configured model')
            verify(result.get('cwd') == t.cwd and result.get('instructionSources') == []
                   and result.get('runtimeWorkspaceRoots') == [] and result.get('approvalPolicy') == 'never'
                   and result.get('approvalsReviewer') == 'user'
                   and result.get('activePermissionProfile') == {'id': PROFILE}
                   and result.get('sandbox') == {'type': 'readOnly', 'networkAccess': False},
                   'unexpected access or inherited configuration')
            self.inspect_thread(result['thread'])
            self.phase = 'turn'
            return [{'id': 3, 'method': 'turn/start', 'params': {
                'threadId': self.thread, 'input': self.input, 'effort': t.effort, 'model': t.model,
                'permissions': PROFILE, 'environments': [], 'runtimeWorkspaceRoots': [],
                'approvalPolicy': 'never', 'approvalsReviewer': 'user', 'cwd': t.cwd}}]
        verify(self.phase == 'turn' and frame['id'] == 3, 'out-of-order RPC response')
        self.inspect_turn(result['turn'])
        self.phase = 'active'
        return []

    def inspect_turn(self, turn):
        verify(turn['status'] == 'inProgress' and turn.get('error') is None and turn.get('items') == [],
               'unexpected turn start')
        if self.turn is None:
            self.turn = identifier(turn['id'])
            self.reserve('turn', self.turn)
        verify(turn['id'] == self.turn and turn.get('rootTurnId') in (None, self.turn), 'mixed turns')

    def tool_call(self, request_id, params):
        self.attempts += 1
        verify(self.user_seen and self.answer is None, 'action outside task')
        verify(self.trial.role != 'reviewer' and self.attempts <= self.trial.actions, 'tool budget exceeded')
        verify(type(request_id) in (str, int) and request_id not in self.rpc_ids, 'duplicate request ID')
        self.rpc_ids.add(request_id)
        key = identifier(params['callId'])
        verify(key not in self.calls and self.pending.get(key) == ('dynamicToolCall', params['arguments'])
               and params['tool'] == NAME and params.get('namespace') is None, 'unexpected dynamic tool')
        action = validate_action(params['arguments'], self.trial)
        raw = self.gate(action)
        reply = unframe(raw, BLOCK)
        verify(set(reply) == {'result', 'remaining'} and type(reply['remaining']) is int
               and reply['remaining'] == self.trial.actions - self.attempts, 'wrong channel or budget')
        result = {'contentItems': [{'type': 'inputText', 'text': raw.decode()}], 'success': True}
        self.calls[key] = (digest(action), digest(raw), result)
        return {'id': request_id, 'result': result}

    def item(self, item, done):
        kind, key = item['type'], identifier(item['id'])
        verify(kind in ('userMessage', 'agentMessage', 'reasoning', 'dynamicToolCall'),
               'unexpected item or ambient tool')
        verify(self.answer is None, 'activity after final answer')
        verify(kind == 'userMessage' or self.user_seen, 'item outside task')
        if kind == 'dynamicToolCall':
            verify(self.trial.role != 'reviewer' and item['tool'] == NAME and item.get('namespace') is None,
                   'tool is not exposed')
            validate_action(item['arguments'], self.trial)
            verify(item['status'] == ('completed' if done else 'inProgress'), 'tool status mismatch')
        if kind == 'userMessage':
            verify(item['content'] == self.input and not self.user_seen, 'different or additional user input')
        elif kind == 'agentMessage':
            verify(item.get('memoryCitation') is None and not item.get('questions'), 'unexpected external context')
        signature = kind, item.get('arguments')
        if not done:
            verify(key not in self.items and key not in self.pending, 'duplicate item')
            self.pending[key] = signature
            return
        verify(self.pending.pop(key, None) == signature, 'missing or changed item start')
        if kind == 'dynamicToolCall':
            verify(key in self.calls and item.get('success') is True
                   and item['contentItems'] == self.calls[key][2]['contentItems'], 'different tool result')
        if kind == 'userMessage':
            self.user_seen = True
        if kind == 'agentMessage' and item.get('phase') == 'final_answer':
            verify(type(item['text']) is str and item['text'].strip(), 'empty answer')
            self.answer = item['text']
        self.items[key] = (kind, self.safe_item(item))

    @staticmethod
    def safe_item(item):
        # Terminal copies may omit server-side duration fields. Never retain reasoning text.
        keys = {'userMessage': ('content',), 'agentMessage': ('phase', 'text', 'memoryCitation'),
                'dynamicToolCall': ('arguments', 'tool', 'namespace', 'status', 'contentItems', 'success'),
                'reasoning': ()}
        return digest(encode([item.get(key) for key in keys[item['type']]]))

    def usage(self, value):
        total = value['total']
        names = ('inputTokens', 'outputTokens', 'totalTokens', 'reasoningOutputTokens', 'cachedInputTokens')
        for row in (total, value['last']):
            verify(all(type(row[k]) is int and row[k] >= 0 for k in names)
                   and row['inputTokens'] + row['outputTokens'] == row['totalTokens'], 'invalid token evidence')
        verify(self.total is None or total['totalTokens'] >= self.total, 'usage decreased')
        self.total = total['totalTokens']
        verify(self.total <= self.trial.tokens, 'token budget exceeded')

    def receive(self, frame):
        if 'method' not in frame:
            return self.response(frame)
        method, params = frame['method'], frame['params']
        verify(set(frame) == ({'method', 'params', 'id'} if method == 'item/tool/call'
                               else {'method', 'params'}), 'unexpected RPC request')
        verify(method != 'model/rerouted', 'model rerouted')
        if method == 'thread/started':
            verify(not self.thread_notice and self.phase in ('thread', 'turn'), 'unexpected thread start')
            self.inspect_thread(params['thread'])
            self.thread_notice = True
            return []
        verify(self.thread is not None and params['threadId'] == self.thread, 'wrong thread')
        if method == 'thread/status/changed':
            verify(params['status']['type'] in ('idle', 'active') and not params['status'].get('activeFlags')
                   and self.phase != 'closed', 'unexpected thread status')
            return []
        if method == 'thread/closed':
            verify(self.phase == 'terminal', 'thread closed without terminal turn')
            self.phase = 'closed'
            return []
        if method == 'turn/started':
            verify(not self.started and self.phase in ('turn', 'active'), 'out-of-order turn')
            self.inspect_turn(params['turn'])
            self.started = True
            return []
        verify(self.phase == 'active' and self.started, 'missing turn start or activity after completion')
        if method == 'turn/completed':
            turn = params['turn']
            verify(turn['id'] == self.turn and turn['status'] == 'completed' and turn.get('error') is None,
                   'missing successful terminal turn')
            verify(self.user_seen and self.answer and not self.pending and self.total and self.thread_notice,
                   'incomplete terminal evidence')
            items = turn['items']
            verify(type(items) is list and (not items or (len(items) == len(self.items)
                   and all(it.get('id') in self.items and self.items[it['id']][0] == it.get('type') for it in items)
                   and {it['id']: (it['type'], self.safe_item(it)) for it in items} == self.items)),
                   'unexpected terminal items')
            self.phase = 'terminal'
            return []
        verify(params['turnId'] == self.turn, 'wrong turn')
        if method == 'item/tool/call':
            return [self.tool_call(frame['id'], params)]
        if method in ('item/started', 'item/completed'):
            self.item(params['item'], method == 'item/completed')
        elif method == 'thread/tokenUsage/updated':
            self.usage(params['tokenUsage'])
        elif method in ('item/agentMessage/delta', 'item/reasoning/summaryTextDelta',
                        'item/reasoning/summaryPartAdded', 'item/reasoning/textDelta'):
            expected = 'agentMessage' if method == 'item/agentMessage/delta' else 'reasoning'
            verify(self.pending.get(params['itemId'], (None,))[0] == expected, 'delta outside known item')
        else:
            raise Blocked('unrecognized event')
        return []

    def confirm(self):
        proof = self.proof
        verify(self.phase in ('terminal', 'closed'), 'disconnect before turn/completed')
        verify((self.thread, self.session, self.turn) == (proof.thread, proof.session, proof.turn),
               'simulated terminal proof belongs to another run')
        verify((self.trial.model, self.trial.provider) == (proof.execution_model, proof.provider),
               'simulated execution model mismatch')
        verify(proof.fully_drained is True, 'missing simulated process collection evidence')


def simulate(directory, trial, messages, gate, proof, send):
    """Replay bytes only. The shared reservation spans coordinator callbacks and simulated cleanup."""
    verify(type(proof) is MockProof and re.fullmatch('[0-9a-f]{16}', trial.job), 'offline fixture required')
    verify(trial.role in ('probe', 'pilot', 'worker', 'replacement', 'reviewer')
           and type(trial.actions) is int and trial.actions >= 0
           and type(trial.tokens) is int and trial.tokens > 0 and trial.prompt.strip(), 'invalid fixture')
    verify(type(trial.prompt) is bytes and trial.prompt.decode('utf-8').strip(), 'invalid prompt')
    directory = Path(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    verify(not directory.is_symlink() and not directory.stat().st_mode & 0o077, 'private directory required')
    active = directory / 'active.json'
    receipt = directory / (trial.job + '.json')
    fd = os.open(directory / 'slot.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Blocked('busy shared slot') from error
        verify(not os.path.lexists(active), 'unresolved earlier dispatch')
        verify(not os.path.lexists(receipt), 'job already recorded')
        record = dict(mode=MODE, job=trial.job, role=trial.role, model=trial.model, provider=trial.provider,
                      effort=trial.effort, prompt_sha256=digest(trial.prompt), ai_sessions=0, scored=0,
                      max_actions=trial.actions, max_tokens=trial.tokens)
        save(active, record)
        proto = Protocol(trial, proof, gate, directory)
        received = 0
        try:
            send(encode(proto.initialize()))
            for raw in messages:
                received += 1
                for output in proto.receive(unframe(raw)):
                    send(encode(output))
            proto.confirm()
            record.update(status='offline accepted', simulated_drained=True,
                          answer_sha256=digest(proto.answer.encode()))
        except Exception as error:
            reason = str(error) if isinstance(error, Blocked) else type(error).__name__
            record.update(status='offline blocked', reason=reason)
            raise Blocked(reason) from error
        finally:
            record.update(thread=proto.thread, session=proto.session, turn=proto.turn, phase=proto.phase,
                          attempts=proto.attempts, received=received, total_tokens=proto.total,
                          calls=[{'id': key, 'action_sha256': a, 'reply_sha256': b}
                                 for key, (a, b, _) in proto.calls.items()])
            save(receipt, record)
        active.unlink()
        sync(directory)
        return record
    finally:
        os.close(fd)
