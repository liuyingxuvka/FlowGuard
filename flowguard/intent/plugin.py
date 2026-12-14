"""Ordinary pytest owns execution; this plugin adds intent items and records the anchored calls of the tests.

PYTEST_DONT_REWRITE: `python -m flowguard check` imports this module before its pytest session loads it
with `-p`; the plugin is no test module, so pytest skips rewriting it instead of warning that it came late.
"""
from __future__ import annotations

from collections import Counter
from functools import cache, partial
import gc
from contextlib import closing, ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
from types import CodeType

import pytest
from _pytest.python import importtestmodule, path_matches_patterns

from ..map.common import begin_write, steps_active, timed_step
from .config import load_config, project_code
from .engine import Engine
from .loader import load, scenario_plan_edges
from .readings import FLOWGUARD_PYTEST_FAILURE, classify, classify_collection

SENTINEL = 'test_flowguard_intent'
FLOW_STEP = 'make the observed path follow flow {id}'
NO_SKIP = 'this suite allows no skip, expected failure or early exit: a check that did not run is never reported as fine'
_CURRENT = None
_SIGNALS = ContextVar('flowguard_signals', default=None)
_TEST_REPORT = ContextVar('flowguard_test_report', default=None)
_COMMAND_PHASES = {'hooks': 'pytest hooks', 'baseline runs': 'pytest baseline runs',
                   'current runs': 'pytest current runs', 'verification': 'pytest verification'}
# the finding family of a declaration's intent items by their kind (a rule's are `rule:`)
ITEM_KINDS = {'flow': 'flow'}


class SignalReports(list):
    """One check's reports (JSON data), its already computed static findings and, for the 4.3 block, each batch's
    `signals.delivery` (`signals.collect` merges them with the static findings); the last two are never serialized."""
    def __init__(self, everything=False):
        super().__init__()
        self.everything = everything
        self.static = {}
        self.deliveries = []
        self.pytest_batches = []
        self.edit_batches = []
        self.agreement_results = set()
        self.agreement_seconds = 0.0
        self.changed_points = {}        # the changed agreement functions the batches observed, function -> file
        self.copy_comparisons = []
        self.copy_evidence = {}
        self.ledger_phase_seconds = Counter()
        self.ordinary_targets = ()


@contextmanager
def collect_signals(*, everything=False):
    """Let a multi-batch check render its runtime facts exactly once."""
    reports = SignalReports(everything)
    token = _SIGNALS.set(reports)
    try:
        yield reports
    finally:
        _SIGNALS.reset(token)


def observation_payload(value, seen=frozenset()):
    # Types are compared by identity only, so no class hook of an observed value runs.
    kind = type(value)
    if kind is str or kind is int or kind is bool or kind is _NONE or kind is float and math.isfinite(value):
        return value
    if (kind is dict or kind is list or kind is tuple) and id(value) not in seen:
        seen = seen | {id(value)}
        if kind is dict:
            if all(type(key) is str for key in value):
                return {key: observation_payload(part, seen) for key, part in value.items()}
        else:
            return [observation_payload(part, seen) for part in value]
    namespace = type.__dict__['__dict__'].__get__(kind)
    module = namespace.get('__module__', 'builtins')
    return {'unverified_type': (module if type(module) is str else '?') + '.' + type.__dict__['__qualname__'].__get__(kind)}


_NONE = type(None)

def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=repr)


# flowguard: states Session.sentinel = None | 'failed' | 'ok'
class Session:
    def __init__(self, config):
        timing = time.perf_counter()
        self.config = config
        self.owns_host = False
        self.owns_root = False
        try:
            self.cfg = load_config(config.rootpath)
        except ValueError as error:
            # the project's own pyproject.toml refused with its text (a [tool.flowguard] value of another type, an
            # unknown key), as pytest refuses a pyproject.toml that does not parse: no traceback
            raise pytest.UsageError(str(error)) from error
        self.is_project = project_code(self.cfg)
        self.model = self.engine = self.map = None
        self.collected, self.selected, self.deferred = set(), set(), set()
        self.results, self.readings, self.durations = {}, {}, {}
        self.marked = []                 # `file:line` of each collected test marked pytest.mark.rule, which 5.0 removed
        self.sentinel = None
        self.ordinary_selected, self.early_exit, self.session_errors = set(), [], []
        self.ordinary_selection_known = False
        self.selected_tests, self.deselected_tests, self.collection_errors = set(), set(), set()
        self.flowguard_check_error = False
        self.flowguard_collection_errors = set()
        self.repeated_selection, self.test_reports = {}, {}
        self.reported_duplicates = Counter()
        self.failures = dict(failed=0, error=0)     # pytest's own counts of the session's failed and error reports
        self.pytest_outcome = None                   # `session_outcome`, fixed with the session's verdict (`_verify`)
        self.selection = ()                         # why the run is partial, fixed with its verdict
        self.mode, self.no_test = '', False          # collection/setup mode or a pytest run with no executed tests
        self.start_error = None                     # the task cache refused the start, reported with the map checks
        self.addopts_env = os.environ.get('PYTEST_ADDOPTS', '')
        self.internal_block = ''        # the block of FlowGuard's own error when the session has no observations
        self.native_internal = None     # configuration and startup can fail before pytest reaches session finish
        self.ordinary_files, self.ordinary_deselected = set(), False
        self.node_files = set()                     # files named by individual pytest node selectors
        self.plugin_deselected = set()
        self.last_test = None
        self.completed = set()
        self.process_calls, self.closed = [], False
        self.main_process = os.getpid()
        self.main_thread = threading.get_ident()
        self.started = time.time()
        self.events, self.anchor_issues = [], []
        self.anchor_source_issues = set()
        self.capture_plan = None
        self.calibration_facts, self.anchor_facts = {}, {}
        self._runtime = None
        self.observations = None
        self.source_items = ()
        self.complete_collection = None
        self.ledger_result = None
        self.ledger_judged = False      # the ledger was compared with the map in full (a known entry's `known fixed?`)
        self.sentinel_ledger = False
        self.session_red = []            # reds only the session decides: a failed JUnit testcase
        self.finishing = None            # when the session's own judgement began (`pytest_sessionfinish`)
        self._timing = threading.local()
        self._timing_lock = threading.Lock()
        self._command_steps = steps_active()
        self.phase_seconds = Counter()
        self.map_subphases = Counter()
        self.map_work = Counter()
        self.setup_seconds = 0.0
        self.tool_seconds = time.perf_counter() - timing

    @property
    def run_scope(self):
        from .cache import PARTIAL, REPO
        return PARTIAL if self.selection else REPO

    def test_evidence(self):
        """Record each ordinary ID once with its selection decision and reported phases."""
        selected = dict.fromkeys(self.deselected_tests, False)
        selected.update(dict.fromkeys(self.selected_tests, True))
        items = {}
        for node in selected.keys() | self.test_reports.keys():
            entry = items[node] = dict(selected=selected.get(node))
            executions = self.test_reports.get(node, ())
            if len(executions) > 1:
                entry['executions'] = executions
            elif executions:
                entry.update(executions[0])
            else:
                entry['phases'] = {}
            if node in self.repeated_selection:
                entry['selected_count'] = self.repeated_selection[node]
                entry['reported_count'] = self.reported_duplicates[node]
        tests = dict(selection_known=self.ordinary_selection_known, items=items,
                     collection_errors=sorted(self.collection_errors, key=lambda node: node or ''))
        if self.flowguard_collection_errors:
            tests['flowguard_collection_errors'] = sorted(self.flowguard_collection_errors, key=lambda node: node or '')
        return tests

    def pytest_batch(self, *, early=False):
        from .signals import PytestBatch
        selection = self.selection
        if early and 'ended early' not in selection:
            selection = (*selection, 'ended early')
        outcome = self.pytest_outcome
        stopped = outcome['stopped']
        maxfail = stopped == 'stopped early (-x)' or stopped.startswith('stopped early (--maxfail=')
        last = self.results.get(self.last_test, {})
        rule_red = last.get('verdict') == 'red' and last.get('kind') != 'load'
        sentinel_red = ((self.sentinel == 'failed' or self.sentinel_ledger) and self.last_test not in self.selected_tests
                        and (self.last_test or '').rpartition('::')[2] == SENTINEL)
        return PytestBatch(outcome, self.test_evidence(), selection,
                           own_failure='FlowGuard internal error' in self.selection,
                           agreement_stop=bool(maxfail and outcome['exit'] == 1 and (rule_red or sentinel_red)),
                           execution_failure=self.flowguard_check_error or bool(self.flowguard_collection_errors))

    @property
    def runtime(self):
        """The session's one runtime; Observations gives it its baseline. Made only when something needs
        it before then, so a session does not resolve its baseline twice."""
        if self._runtime is None:
            from .runtime import Runtime
            self._runtime = Runtime(self.cfg.root)
        return self._runtime

    @runtime.setter
    def runtime(self, value):
        self._runtime = value

    @contextmanager
    def verification(self):
        from .anchors import _execution_session
        from .calibration import _execution_session as calibrated_session
        with calibrated_session(self.cfg.root, facts=self.calibration_facts), \
                _execution_session(self.cfg.root, facts=self.anchor_facts):
            yield

    def close(self):
        global _CURRENT
        _CURRENT = self.previous_session
        self.closed = True
        for module, name, real, refused in reversed(self.process_calls):
            if getattr(module, name) is refused:
                setattr(module, name, real)
        from .imports import release_host, release_root
        if self.owns_root:
            release_root(self.cfg.root)
        if self.owns_host:
            release_host(self.cfg.root)
        if self.map is not None:
            self.map.close()

    def guard_process_exit(self, config):
        recording = (config.getoption('--flowguard-record-tests', default=False)
                     or getattr(getattr(config, 'known_args_namespace', None), 'flowguard_record_tests', False))
        if self.process_calls or not (self.cfg.skip_policy == 'forbid' or recording):
            return
        modules = {id(module): module for module in (os, sys.modules.get(os.name)) if module is not None}
        for module in modules.values():
            for name in ('_exit', 'execv', 'execve', 'execl', 'execle', 'execlp', 'execlpe', 'execvp', 'execvpe'):
                real = getattr(module, name, None)
                if real is not None:
                    refused = self.refuse_process_call(real, module.__name__ + '.' + name)
                    self.process_calls.append((module, name, real, refused))
                    setattr(module, name, refused)

    def refuse_process_call(self, real, label):
        def refused(*args, **kwargs):
            if self.closed or os.getpid() != self.main_process:
                return real(*args, **kwargs)
            reason = f'{label}() would end or replace the test process'
            self.early_exit.append(reason)
            guidance = NO_SKIP if self.cfg.skip_policy == 'forbid' else 'selected tests did not finish; do not report this check as passed'
            pytest.fail(reason + '; ' + guidance, pytrace=False)
        return refused

    @contextmanager
    def timed(self, phase=None):
        """Count nested work once, assigning a named child phase its own time. Imports in another thread have
        their own active timer and add their work to the same session."""
        parent = getattr(self._timing, 'active', None)
        if parent is not None and (phase is None or phase == parent[0]):
            yield
            return
        active = [phase, time.perf_counter(), 0.0]
        self._timing.active = active
        try:
            command_phase = _COMMAND_PHASES.get(phase) if self._command_steps else None
            if command_phase is None:
                yield
            else:
                with timed_step(command_phase):
                    yield
        finally:
            elapsed = time.perf_counter() - active[1]
            self._timing.active = parent
            if parent is not None:
                parent[2] += elapsed
            with self._timing_lock:
                if parent is None:
                    self.tool_seconds += elapsed
                if phase is not None:
                    self.phase_seconds[phase] += elapsed - active[2]

    def baseline_metadata_timing(self):
        from .cache import BASELINE_METADATA_PHASE, baseline_metadata_timing
        return baseline_metadata_timing(partial(self.timed, BASELINE_METADATA_PHASE))

    def get_model(self, session=None):
        if self.model is None:
            with self.timed(), self.verification():
                importer = partial(_pytest_loader, session) if session is not None else None
                self.model = load(self.cfg, pytest_loader=importer)
                self.phase_seconds['map'] += self.model.map_seconds
                self.map_work.update(self.model.map_work)
                self.model.deep = self.config.getoption('--flowguard-deep', default=False)
                self.engine = Engine(self.model)
        return self.model

    def prepare_declaration(self, declaration):
        """Calibrate only a selected contract, before its probe installs code."""
        from .calibration import _prepare, _prepare_scenario, probe_context
        from .flow import _registered_flow, _flow_export, Unverified
        model = self.get_model()
        if model.errors or probe_context(self.config):
            return
        pending = [declaration]
        seen = set()
        while pending:
            reference = pending.pop()
            try:
                flow = _registered_flow(reference, model.flows)
            except Unverified:
                continue  # The Flow checker reports an unregistered boundary.
            identifier = getattr(reference, 'id', reference)
            if flow is not None:
                if flow.id in seen:
                    continue
                seen.add(flow.id)
                pending.extend(relation.rule for relation in flow.relations)
                pending.extend(node.model for node in flow.nodes if node.model is not None)
                try:
                    pending.append(_flow_export(flow, model.rules)[0])
                except Unverified:
                    pass  # Missing/ambiguous exports remain grey at their owner.
                continue
            if identifier in seen or identifier not in model.rules:
                continue
            seen.add(identifier)
            rule = model.rules[identifier]
            pending.extend(other.id for other in model.key(rule.decides) if other.id not in seen)
            for binding in rule.homes:
                if hasattr(binding, 'scenario'):
                    pending.extend(child for _, child in scenario_plan_edges(identifier, binding.argument_plan))
                    _prepare_scenario(self.cfg.root, binding)
                elif getattr(binding, 'anchor', None) and binding.anchor.calibrated_by and not binding.anchor.fields:
                    # A `fields` anchor is checked on its tests' calls; its calibrated test is not rerun.
                    _prepare(self.cfg.root, binding.anchor)

    def rule_contracts(self):
        """A rule whose items all ran in this session takes its contract from those actual results;
        a Flow with that rule as a lower model reads it. Rerunning it after more items ran is the same."""
        from traceback import format_exception
        from .engine import PredicateError
        model = self.model
        for identifier, rule in model.rules.items():
            required = {model.file_of[identifier] + '::' + name for name in model.items_of(rule)}
            if required <= self.results.keys():
                parts = [self.results[item] for item in required]
                owner = model.file_of[identifier] + '::' + identifier + '[rules]'
                result = self.results[owner]
                if 'own_contract' in result:
                    continue
                try:
                    result['own_contract'] = self.engine.contract_summary(rule, parts=parts)
                except PredicateError as error:
                    result['own_contract'] = self.engine.failed_contract(rule, error, parts=parts)
                    if error.rule_id in (None, identifier):
                        result['contract_failure'] = dict(message=result['own_contract']['reasons'][0],
                                                          detail=''.join(format_exception(error)).splitlines())

    def get_map(self):
        """The session's map, built once. A pyproject.toml the build reads for import roots that cannot be read (a
        package's own below the root, or a table of the project's own that `load_config` does not read:
        `roots.config_roots`) stops the build as any other map error does, a MapError with the file's text, which the
        session routes as one (`Observations._map`, `report`): pytest's own summary and exit, then the map checks' red
        line (R85)."""
        if self.map is None:
            from flowguard.structure import build
            from flowguard.structure.store import UnreadableConfig
            from ..map.common import MapError
            try:
                with self.timed('map'):
                    self.map = build(self.cfg.root, roots=self.cfg.roots)
                    self.map_work.update({name: self.map.stats[name] for name in ('parsed', 'linked')})
            except UnreadableConfig as error:
                raise MapError(str(error)) from error
        return self.map

    def ledger(self):
        """The fallback ledger compared with the map once per session; a failed comparison is red with its error."""
        if self.ledger_result is None:
            from . import cache, ledger
            from ..map.common import MapError
            if not ledger.path(self.cfg).is_file():
                # Without a ledger only its deletion is checked, from the baseline diff the session already read.
                observed = self.observations
                gone = observed is not None and ledger.LEDGER in observed.differs
                self.ledger_result = ledger.removed(observed.runtime.baseline or 'HEAD') if gone else ledger.Result(present=False)
                return self.ledger_result
            try:
                graph = self.observations._map() if self.observations is not None else self.get_map()
                if graph is None:
                    entries, red, _, sections = ledger.parse(ledger.path(self.cfg).read_text(encoding='utf-8-sig'))
                    self.ledger_result = ledger.Result(present=True, entries=len(entries), red=red, sections=sections)
                    return self.ledger_result
                with self.baseline_metadata_timing():
                    baseline = self.config.getoption('--flowguard-base', default=None) or cache.session_baseline(self.cfg)
                with self.timed('map checks'):
                    self.ledger_result = ledger.evaluate(self.cfg, graph, baseline=baseline,
                                                         memo=not self.config.getoption('--flowguard-complete'))
                self.map_subphases.update(self.ledger_result.phase_seconds)
                self.ledger_judged = True
            except (MapError, OSError, UnicodeError) as error:
                self.ledger_result = ledger.Result(present=True, red=[ledger.Finding(
                    f'fallback ledger check did not complete: {type(error).__name__}: {error}', ('correct this error and rerun the tests',))])
        return self.ledger_result


def _metadata_value(value):
    """Hash only exact inert data; unknown objects never run cache-key hooks."""
    from datetime import date, datetime, timedelta
    from decimal import Decimal
    import math
    kind = type(value)
    for number, native in enumerate((type(None), bool, int, str, bytes)):
        if kind is native:
            return number, value
    if kind is float:
        return ('float', value.hex()) if math.isfinite(value) else None
    if kind is Decimal:
        return ('decimal', value.as_tuple()) if value.is_finite() else None
    if kind is datetime:
        return ('datetime', value.isoformat(), value.fold) if value.tzinfo is None else None
    if kind is date:
        return 'date', value.isoformat()
    if kind is timedelta:
        return 'timedelta', value.days, value.seconds, value.microseconds
    if kind is tuple:
        values = tuple(_metadata_value(item) for item in value)
        return ('tuple', values) if all(item is not None for item in values) else None
    for number, constructor in enumerate((bool, int, float, str, bytes, Decimal, date, datetime, timedelta)):
        if value is constructor:
            return 'constructor', number
    return None


def _canonical(point, name):
    """The declared name of a source parameter (`ELIGIBLE(days=overdue_days)` reads overdue_days as days)."""
    anchor = point.get('anchor')
    return next((p.name for p in anchor.parameters if p.alias == name), name) if anchor else name


def _spelled(point, name):
    """The source parameter spelling of a declared name."""
    anchor = point.get('anchor')
    return next((p.source for p in anchor.parameters if p.name == name), name) if anchor else name


def _declared(point, inputs):
    return {_canonical(point, name): value for name, value in inputs.items()}


def _sealed_numbers(tree, qual):
    """The numbers a same-name copy works with in the sealed environment: the int and float literals of the
    function and of the same-file functions it calls, and of the literal module constants they read (each
    number of a tuple, list, set or dict constant too), in that order. `-5` is -5, and 1 and 1.0 stay apart.
    None when the module has no such function."""
    import ast
    functions = {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if qual not in functions:
        return None
    constants = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            literal = _literal_numbers(node.value)
            for target in targets:
                if isinstance(target, ast.Name):
                    if literal is not None:
                        constants[target.id] = literal
                    else:
                        constants.pop(target.id, None)
    numbers, todo, seen, read = [], [qual], set(), []
    while todo:
        name = todo.pop(0)
        if name in seen:
            continue
        seen.add(name)
        negated = set()
        for part in ast.walk(functions[name]):
            if isinstance(part, ast.UnaryOp) and isinstance(part.op, ast.USub) and _numeric(part.operand):
                numbers.append(-part.operand.value)
                negated.add(id(part.operand))
            elif _numeric(part) and id(part) not in negated:
                numbers.append(part.value)
            elif isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load):
                if part.id in functions:
                    todo.append(part.id)
                elif part.id in constants:
                    read.extend(constants[part.id])
    return list({(type(number), number): number for number in [*numbers, *read]}.values())


NO_RECORDED_INPUTS = 'no recorded JSON inputs'      # why a same-name group the run reached was not compared at all


def compare_copies(name, points, recorded, source, run, place, *, no_inputs=NO_RECORDED_INPUTS, said=False,
                   took=False):
    """The sealed comparison of the copies of one same name (design 4.5), in pytest and in check alike: the copies
    (`points`: anchor, target, file, module, qual of each) run in the closed environment, never imported, on the
    inputs `signals.copy_inputs` makes of the `recorded` ones ({declared name: value}) and the numbers the copies use,
    now and at the baseline. `source(point, old)` is a copy's source text (None: no baseline source), `run(point,
    sample, old)` one sealed run of it, `place(target)` a copy's `path:line`, which the reason of a pair whose
    baseline could not run names it by (`signals.copy_answers`). Returns what the run reports: `grey` reasons (not
    compared), the `same:NAME` finding (`signals.copies_issue`: a pair red where this change broke it, old where it
    already differed at the baseline) or None, and `ran` when every copy answered every compared input.
    `agreed_inputs` counts the successful complete inputs of an otherwise conclusive agreement. `no_inputs`
    says why nothing was compared when no input could be made ('': nothing is said). `said`: the group's flowguard
    comments already show copies that take different parameters (`anchors._index`), whose one red is theirs; an input
    a copy cannot take is still not run on it, and no line of this comparison says so again. Otherwise such copies are
    one line, old where they took these parameters at the task start (`took`: `anchors.parameters_then`, by the
    baseline's facts, as every runner judges their finding), else this change's."""
    import ast
    from types import SimpleNamespace
    from . import cells as C, runtime as R, signals
    out = SimpleNamespace(grey=[], issue=None, ran=False, agreed_inputs=0, unclassified=False, evidence=None)
    def value(result):
        return result.get('value') if result['status'] == 'ok' else {'raises': result.get('error')}
    def equal(left, right):
        return R._encoded_equal(left, right)
    numbers = [number for point in points for number in _sealed_numbers(ast.parse(source(point)), point['qual']) or ()]
    inputs, left = signals.copy_inputs(recorded, numbers)
    recorded_keys = {json.dumps(row, sort_keys=True) for row in recorded}
    if not inputs and no_inputs:
        out.grey.append(name + ': ' + no_inputs)
    if cut := signals.copy_cut(name, 64, left):
        out.grey.append(cut)
    places = {point['target']: place(point['target']) + ' ' + point['qual'] for point in points}
    owner = next((places[point['target']] for point in points if point['anchor'].owner), None)
    named = {point['target']: f'{point["file"]}:{point["qual"]}' for point in points}     # the 4.3 places
    rows = []       # (input, current answers, baseline answers, places whose baseline could not run)
    complete_values = 0
    unavailable = False     # a copy that could not run sealed on an input: the copies were not all compared
    unrun = {}      # {place: why its baseline could not run}, said where a pair it is in is not compared
    # Copies that take different parameters: an input one of them takes and another cannot be given (a boolean check
    # of a project beside a list projection of projects) is not run on that one; its raised TypeError was no answer.
    signatures = {point['target']: _signature(source(point), point['qual']) for point in points}
    unfit = set()       # pairs of copies an input fits one of and not the other
    for row in inputs:
        fitting = {point['target'] for point in points if signatures[point['target']] is None
                   or _fits(signatures[point['target']][0], {_spelled(point, key) for key in row})}
        if fitting:     # an input no copy takes by name is run as it is: the copies say why
            unfit |= {frozenset((one, other)) for one in fitting for other in signatures if other not in fitting}
        answered = []       # (point, current outcome, baseline outcome or None) of each copy that ran sealed
        for point in points:
            if fitting and point['target'] not in fitting:
                continue
            spelled = {_spelled(point, key): v for key, v in row.items()}
            node = dict(R._functions(ast.parse(source(point)))).get(point['qual'])
            positional = [spelled.pop(p.arg) for p in node.args.posonlyargs if p.arg in spelled] if node else []
            sample = dict(args=positional, kwargs=spelled)
            now = run(point, sample)
            if now['status'] == 'unavailable':
                # This copy is not compared; the copies that ran still are (design 4.5, 6.4).
                out.grey.append(name + ': ' + places[point['target']] + ' ' + now.get('reason', ''))
                unavailable = True
                continue
            past_text = source(point, True)
            # a baseline that does not parse may have had the copy: it runs there, which says why it is not compared
            existed = past_text is not None and _baseline_defines(past_text, point['qual']) is not False
            answered.append((point, now, run(point, sample, True) if existed else None))
        outcomes = [result for _, result, _ in answered]
        for point, _, past in answered:
            if past is not None and past['status'] == 'unavailable':
                unrun.setdefault(places[point['target']], past.get('reason', ''))
        if len(outcomes) < 2:
            continue
        if all(result['status'] == 'raised' for result in outcomes) and all(equal(result, outcomes[0]) for result in outcomes[1:]):
            if json.dumps(row, sort_keys=True) in recorded_keys:
                out.grey.append(name + ': copies raise exceptions')
                continue
        if len(outcomes) == len(points) and all(result['status'] == 'ok' for result in outcomes):
            complete_values += 1
        rows.append((row,
                     [(point['target'], value(result)) for point, result, _ in answered],
                     {point['target']: (value(past), past['status'] == 'raised') for point, _, past in answered
                      if past is not None and past['status'] != 'unavailable'},
                     {point['target'] for point, _, past in answered
                      if past is not None and past['status'] == 'unavailable'}))
    def spelled(labels, show):
        """The rows with each input and copy's target spelled as `show` and `labels` write them."""
        return [(', '.join(f'{key}={show(value)}' for key, value in row.items()), [(labels[target], value) for target, value in now],
                 {labels[target]: past for target, past in old.items()}, {labels[target] for target in unknown})
                for row, now, old, unknown in rows]
    def show(value):
        return C.show(R._decoded(value))
    open_lines = signals.copy_partition(spelled(places, show), equal, show, owner, len(points))[2]
    if open_lines:
        out.unclassified = True
        why = '; '.join(f'{place}: {reason}' for place, reason in unrun.items() if reason)
        out.grey.append(name + ': baseline comparison unavailable' + (f' ({why})' if why else '') + '; current copies disagree ('
                        + '; '.join(f'{where}, {text}' for where, text, _, _ in open_lines) + ')')
    reference = next((named[point['target']] for point in points if point['anchor'].owner), None)
    parameters = None
    if unfit and not said:
        # an old matter where every copy took these parameters at the baseline as well (R99, `took`), else this change's
        text, step = signals.copies_parameters([(named[point['target']], signatures[point['target']][1]) for point in points])
        line = ('', text, step, {frozenset((named[one], named[other])) for one, other in unfit})
        parameters = (line, took)
    out.evidence = signals.CopyEvidence(tuple(spelled(named, lambda value: signals.value_text(R._decoded(value)))),
                                        reference, tuple(named.values()), parameters)
    out.issue = next(iter(out.evidence.findings(name)), None)
    out.ran = bool(rows) and not unavailable and not open_lines and not unfit
    if out.ran and not (out.grey or out.issue or unrun or said) and len(rows) == len(inputs):
        out.agreed_inputs = complete_values
    return out


def _parse_baseline(text):
    """(tree, '') of a file's source at the baseline; (None, the parser's words) when it does not parse there, as in a
    commit that held a syntax error. A comparison at the baseline is then not compared, with these words, never a
    crash and never a pass."""
    import ast
    try:
        return ast.parse(text), ''
    except (SyntaxError, ValueError) as error:      # ValueError: a null byte on Python 3.11
        words = f'{error.msg} (line {error.lineno})' if isinstance(error, SyntaxError) else str(error)
        return None, 'does not parse at the baseline: ' + words


_UNREAD = object()      # a default `_signature` does not read: not a constant


DELETED_DURING_RUN = 'its file was deleted during the run'
CHANGED_DURING_RUN = 'its file changed during the run'


def run_source(path, digest=''):
    """(text, '') of a project file at session finish as the session's tests ran it; (None, why) when it no longer
    holds those bytes: `its file was deleted during the run`, or `its file changed during the run` when its bytes
    differ from those FlowGuard's import finder loaded (`imports.imported_hash`), or, for a file no test imported (a
    same-name copy compared sealed), from those the session's index read (`digest`, `content_digest`), and when it
    no longer parses. A point of such a file is not compared with that reason, never read as it is now (R85)."""
    from flowguard.map.common import content_digest, read_source
    from .imports import imported_hash
    from importlib import util
    if not path.is_file():
        return None, DELETED_DURING_RUN
    data = path.read_bytes()
    imported = imported_hash(path)
    if imported is not None and util.source_hash(data) != imported or \
            imported is None and digest and content_digest(path, data=data) != digest:
        return None, CHANGED_DURING_RUN
    if _parse_baseline(data)[0] is None:         # Python parses the source bytes with their own encoding
        return None, CHANGED_DURING_RUN
    return read_source(path, data=data), ''


def _signature(text, qual):
    """(inspect.Signature, its spelling) of the module-level function or method `qual` of the Python source `text`, read
    from its parameters without running them: a default is its value where it is a constant (`None`, `False`, `3`,
    `'a'`), else `_UNREAD`; the spelling is the parameters as written, annotations left out (`(x, strict=False)`). None
    when the source does not define `qual` or does not parse."""
    import ast
    import inspect
    from .runtime import _functions
    tree, _ = _parse_baseline(text)
    node = dict(_functions(tree)).get(qual) if tree is not None else None
    if node is None:
        return None
    P, given = inspect.Parameter, node.args
    positional = [*given.posonlyargs, *given.args]
    defaults = [None] * (len(positional) - len(given.defaults)) + list(given.defaults)
    def value(default):
        return P.empty if default is None else default.value if isinstance(default, ast.Constant) else _UNREAD
    parameters = [P(arg.arg, P.POSITIONAL_ONLY if number < len(given.posonlyargs) else P.POSITIONAL_OR_KEYWORD,
                    default=value(default))
                  for number, (arg, default) in enumerate(zip(positional, defaults))]
    if given.vararg is not None:
        parameters.append(P(given.vararg.arg, P.VAR_POSITIONAL))
    parameters += [P(arg.arg, P.KEYWORD_ONLY, default=value(default))
                   for arg, default in zip(given.kwonlyargs, given.kw_defaults)]
    if given.kwarg is not None:
        parameters.append(P(given.kwarg.arg, P.VAR_KEYWORD))
    def bare(arg):
        return ast.arg(arg.arg) if arg is not None else None
    unannotated = ast.arguments(posonlyargs=list(map(bare, given.posonlyargs)), args=list(map(bare, given.args)),
                                vararg=bare(given.vararg), kwonlyargs=list(map(bare, given.kwonlyargs)),
                                kw_defaults=given.kw_defaults, kwarg=bare(given.kwarg), defaults=given.defaults)
    return inspect.Signature(parameters), f'({ast.unparse(unannotated)})'


def baseline_call(sample, now, old, name):
    """(call, '') of a recorded call (`sample`: its `inputs`, every parameter's value as the call ran, defaults
    included) for the baseline version of its function, or (None, why) when the call does not fit it. `now` and `old`
    are the two versions' `_signature`s of the function `name`. Each value goes to the parameter of its name, and every
    required parameter of the baseline needs one; a parameter the baseline lacks is left out where the call left it
    to its constant default (a trailing `strict=False` added keeps `over(4)` compared; the hook sees every call with
    its defaults applied, so `over(4, False)` is the same call). A call that would fit only by position (`(record)`
    given `(kind, record)`'s arguments) is no call of the same input: its replay would compare another input, not a
    change (Planning Tool G80: `undefined [directory unavailable]`, `raises TypeError ... positional argument`). Its
    reason is `signals.parameters_differ`."""
    import inspect
    from .runtime import _decoded
    from .signals import parameters_differ
    P = inspect.Parameter
    (current, spelled), (past, was) = now, old
    why = parameters_differ(name + was, name + spelled)
    inputs, variadic = sample['inputs'], (P.VAR_POSITIONAL, P.VAR_KEYWORD)
    for key, item in inputs.items():
        default = current.parameters[key].default if key in current.parameters else _UNREAD
        value = _decoded(item)
        if key not in past.parameters and not (default is not _UNREAD and type(default) is type(value) and default == value):
            return None, why
    arguments, gap = {}, False      # gap: a positional parameter of the baseline left to its default
    for key, parameter in past.parameters.items():
        mine = current.parameters.get(key)
        if key not in inputs or mine is None:
            if parameter.kind not in variadic and parameter.default is P.empty:
                return None, why
            gap = gap or parameter.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD)
            continue
        if (parameter.kind in variadic or mine.kind in variadic) and parameter.kind is not mine.kind:
            return None, why
        if gap and parameter.kind in (P.POSITIONAL_ONLY, P.VAR_POSITIONAL):
            if parameter.kind is P.POSITIONAL_ONLY or inputs[key]:
                return None, why    # it could only be passed after the one left out
            continue                # no extra positional argument
        arguments[key] = inputs[key]
    call = inspect.BoundArguments(past, arguments)
    return dict(args=list(call.args), kwargs=dict(call.kwargs)), ''


def _fits(signature, names):
    """Whether an input of these parameter `names` can be given to a function of `signature` as `compare_copies` gives
    it: its positional-only parameters by position (none left out before one given), the others by keyword, and
    every required parameter given."""
    import inspect
    P = inspect.Parameter
    parameters, variadic = signature.parameters, (P.VAR_POSITIONAL, P.VAR_KEYWORD)
    keywords = any(parameter.kind is P.VAR_KEYWORD for parameter in parameters.values())
    positional = [name for name, parameter in parameters.items() if parameter.kind is P.POSITIONAL_ONLY]
    given = [name for name in positional if name in names]
    if given != positional[:len(given)]:
        return False
    if any((name not in parameters or parameters[name].kind in variadic) and not keywords for name in names):
        return False
    return all(name in names for name, parameter in parameters.items()
               if parameter.kind not in variadic and parameter.default is P.empty)


def _baseline_defines(text, qual):
    """Whether the baseline source `text` defines the module-level function `qual`; None when it does not parse
    (`_parse_baseline`): what it defined then is unknown."""
    from .runtime import _functions
    tree, _ = _parse_baseline(text)
    return None if tree is None else qual in dict(_functions(tree))


def _numeric(node):
    import ast
    return isinstance(node, ast.Constant) and type(node.value) in (int, float)


def _literal_numbers(node):
    """The numbers of a literal expression (a number, `-5`, or a tuple, list, set or dict of literals), in source
    order; None when the expression is not such a literal. A string, bytes, bool or None literal has none."""
    import ast
    if isinstance(node, ast.Constant):
        return [node.value] if _numeric(node) else []
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)) and _numeric(node.operand):
        return [-node.operand.value if isinstance(node.op, ast.USub) else node.operand.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        parts = node.elts
    elif isinstance(node, ast.Dict) and all(key is not None for key in node.keys):
        parts = [part for pair in zip(node.keys, node.values) for part in pair]
    else:
        return None
    found = [_literal_numbers(part) for part in parts]
    return None if any(numbers is None for numbers in found) else [number for numbers in found for number in numbers]


class Observations:
    """Connect loaded source points to the one runtime during ordinary tests."""
    def __init__(self, state):
        import ast
        from importlib.util import source_hash
        from . import anchors, cache, differences
        from .runtime import (Runtime, _binding_facts, _binding_reads, _changed_constants, _dumped, _functions,
                              _imported_changes, _read_through, _same_binding, changed_reads)
        from ..map.common import MapError, content_digest, git_files, git_renames, git_run, read_source
        from ..structure.readers.registry import language_for
        from ..structure.store import UnreadableConfig
        self.state, self.cfg = state, state.cfg
        self.requested_base = state.config.getoption('--flowguard-base', default=None)
        self.comparison_requested = bool(self.requested_base)
        # The first session of a task records HEAD as its baseline when none is recorded, so commits made during
        # the task keep what it changed reported; a recorded one is never moved here (only the brief and new-task
        # move it, and say why). --flowguard-base names its own baseline and records nothing, and so does a session
        # that only collects tests (IDE discovery), which is no task's first run. The title says how far HEAD
        # lies after a recorded start, and names one this repository lacks (kind 'missing': nothing is compared).
        self.baseline_error = state.start_error
        task = kind = self.baseline_ahead = None
        self.baseline_context = ''
        if self.baseline_error is None and not self.comparison_requested:
            try:
                task, kind, self.baseline_ahead = cache.task_start(self.cfg, record=not state.mode,
                                                                  map_timer=partial(state.timed, 'map'))
                self.baseline_context = cache.baseline_context(self.cfg, kind, self.baseline_ahead)
            except MapError as error:
                self.baseline_error = error
        self.baseline_kind = 'base' if self.comparison_requested else kind or 'HEAD'
        self.missing = task if kind == 'missing' else None
        baseline = None if self.baseline_error is not None else self.requested_base or task or 'HEAD'
        self.runtime = state.runtime = Runtime(self.cfg.root, baseline)
        if self.requested_base and self.runtime._baseline_error:
            error = self.runtime._baseline_error
            if error == 'baseline is unavailable':
                error = cache.base_problem(self.cfg, self.requested_base) or error
            raise pytest.UsageError(error)
        # The flowguard comments: the model's index, else read without the map (`differences._source_index`), which
        # names their modules by the map's import roots. Where those roots cannot be read (a pyproject.toml they read,
        # `roots.config_roots`), or the map the loader needed could not be built (`Model.map_error`), none is read:
        # the session compares no function, and the map checks' red line gives the error's text (`report`, R85), while
        # its tests run as they would without FlowGuard.
        self.map_error = str(self.baseline_error) if self.baseline_error is not None else state.model.map_error
        self.map_missed = []        # what the session could not compare without its map (`_map`)
        if self.map_error is None:
            try:
                self.index = state.model.anchor_index or differences._source_index(self.cfg.root, state.get_map)
            except (MapError, UnreadableConfig) as error:
                self.map_error = str(error)
        if self.map_error is not None:
            self.index = anchors.Index(())
            self.map_missed.append('the flowguard comments were not read, so no function one names was compared')
        state.model.anchor_index = self.index
        self.renamed = {}       # a moved file's baseline version is at its old path
        self.import_hashes = {}  # same bytes as digests, compared with the loader without a second read
        self.digests = {}       # {changed file: content_digest of the bytes the session read at its start} (`run_source`)
        self.unhooked = set()   # the points a test could not hook (`_bind_module`), whose grey line already says why
        self.unparsed = {}      # {changed file: why its baseline version does not parse}, each comparison's reason there
        # the project's files, which no shortened path of the block may name: Git's list, else the map's walk
        self.repository = git_files(self.cfg.root)
        changed = added = b''
        try:
            # paths relative to the project's root, also below the repository's top folder, as every other reader's
            if baseline is not None:
                changed = git_run(self.cfg.root, 'diff', '--name-only', '-z', '--relative', baseline, '--').stdout
                added = git_run(self.cfg.root, 'ls-files', '--others', '--exclude-standard', '-z').stdout
            self.files = {os.fsdecode(value) for value in (changed + added).split(b'\0')
                          if value and value.endswith(b'.py') and state.is_project(str(self.cfg.root / os.fsdecode(value)))}
            self.differs = {os.fsdecode(value) for value in changed.split(b'\0') if value}
            # Any other changed file the map lists is a change too, as in check --static: the map checks read a TS/JS,
            # Prisma or SQL file, and a Markdown document or any file an about marker names (`docs.findings`: a data
            # file, a generated copy). 5.0.1 ran them only for a source file, so a change that edited model.json, or
            # wrote a marker that names nothing, said nothing in pytest (PEMEL23-11). A file the map leaves out
            # (`store.mapped`: its ignore patterns, [tool.flowguard] exclude among them) is none.
            from ..structure.store import mapped
            self.mapped = set(mapped(self.cfg.root, [os.fsdecode(value) for value in (changed + added).split(b'\0')
                                                     if value and language_for(os.fsdecode(value)) != 'python']))
            if baseline is not None:
                self.renamed = git_renames(self.cfg.root, baseline)
            # every file the change edits, adds or deletes: a finding's member there is touched (`signals.deliver`)
            self.touched = {os.fsdecode(value) for value in (changed + added).split(b'\0') if value}
        except MapError:
            self.files = set()
            self.differs = set()
            self.mapped = set()
            self.touched = set()
        # pyproject.toml holds what the map reads ([tool.flowguard] exclude, roots): a change of it runs the map checks,
        # which report the agreements of a file it takes out of the map (`owners.loosened`)
        self.configured = 'pyproject.toml' in self.touched
        self.points = {a.target: dict(anchor=a, target=a.target, file=a.file, module=a.module, qual=a.qual,
                                     name=a.name, kind=a.kind, node=None)
                       for a in self.index.entries if a.kind in ('sensor', 'event') and a.source_role != 'test'
                       and a.file.endswith('.py')}
        self.changed, self.records, self.grey = bool(self.files), [], []
        self.metadata, self.bound, self.event_codes, self.payload = {}, {}, {}, None
        self.replay_jobs = Counter()
        self.hooked_methods = set()
        self.structure = None
        self.old_copies = set()     # the same names whose copies this change leaves as they were (`_compare`)
        self.fresh_copies = set()
        self.unverified_copies = set()
        self.checked_copies = set()
        self.partly_ran = set()     # same groups compared where a copy's recording stopped (`_compare`): not in `ran`
        self.function_tests = {}
        self.observed_hooks, self.entry_coverage_gaps = set(), set()
        self.loaded_files = set()   # the files of points whose module a test (or FlowGuard) loaded (`_bind_module`)
        self.unreached = []         # the agreements this change edits that no selected test reached (`report`)
        self.old_parameters = None  # the same names whose copies took their different parameters at the task start
                                    # (`_parameters_then`)
        self.event_record = self.capture = None
        self.reach = self.reach_result = None
        self.text = ''
        self.final = None           # FlowGuard's own seconds in the session, taken once after all its work (`_final`)
        self.note = ''              # what the first line says the session did not cover (`ended_early`, set by `_verify`)
        self.tests_line = ''
        self.session_red = []       # set by report(): the reds no failed test carries
        # The 4.3 lines (`signals.collect`): findings by (name, member), what was not compared and why, the changed
        # lines, and for `show --last` the unchanged points an explicit comparison compared.
        self.findings, self.unchecked, self.changes, self.compared = {}, {}, [], []
        self.copy_comparisons, self.summarized_argument_calls = [], set()
        self.lines, self.ignored, self.carried = [], 0, set()
        self.copies = []            # the same-name findings of `_compare` (`signals.copies_issue`)
        self.issues = []            # other findings made whole: a source that failed at the baseline, catalog problems
        # what this session's own checks judged in full, for a known entry's `known fixed?` (`signals.deliver`): the
        # ledger family, and by name the same-name copies compared sealed, the declarations whose items all ran
        self.ran = set()
        self.agreement_results = set()
        self.agreement_map_seconds = 0.0
        self.rules = {}
        for rule in state.model.rules.values():
            for home in rule.homes:
                if not hasattr(home, 'scenario'):
                    self.rules.setdefault(home.target, []).append(rule)
        self.by_file, self.rels = {}, {}
        self.unwatched = set()
        views, trees, facts, dumps = {}, {}, {}, {}
        moved_imports, mapped_modules = {}, {}
        def parsed(file):
            """(tree now, tree at the baseline) of a changed file; of another file, which reads a changed constant
            through an import, its one tree twice. A baseline version that does not parse reads as an empty module:
            every function and constant of the file counts as changed, and each comparison at the baseline is not
            compared, in the parser's words (`self.unparsed`, `_compare`; an importer's sealed run says them too)."""
            if file not in trees:
                raw = (self.cfg.root / file).read_bytes()
                self.digests[file] = content_digest(self.cfg.root / file, data=raw)    # its bytes as the session began
                tree = ast.parse(read_source(self.cfg.root / file, data=raw))
                if file in self.files:
                    if hasattr(sys, 'monitoring'):
                        self.import_hashes[file] = source_hash(raw)
                    path = self.renamed.get(file, file)
                    old = self.runtime._source(path)
                    old_tree, why = _parse_baseline(old) if old else (None, '')
                    if why:
                        self.unparsed[file] = f'{path} {why}'
                    if old_tree is not None and moved_imports:
                        from .owners import rewrite_renamed_imports
                        module = mapped_modules.get(file, '')
                        package = module if file.endswith('__init__.py') else module.rpartition('.')[0]
                        old_tree = rewrite_renamed_imports(old_tree, moved_imports, package)
                    trees[file] = tree, old_tree or ast.Module(body=[], type_ignores=[])
                else:
                    trees[file] = tree, tree
            return trees[file]
        def bindings(file):
            """(baseline, current) `_binding_facts(nodes=True)` of a parsed file, read once. `dumps` keeps the ast.dump
            of each node compared (`_same_binding`, `_dumped`) while `trees` keeps the trees."""
            if file not in facts:
                tree, old_tree = parsed(file)
                facts[file] = _binding_facts(old_tree, nodes=True), _binding_facts(tree, nodes=True)
            return facts[file]
        # Another module's constant this change alters reaches a file through its imports (`from m import LIMIT`,
        # `m.LIMIT`), also a file whose own text is the same: {module: its changed constants}, and {file: (the
        # file's constants that change with them, the names its imports bind to them, its module names)} of each
        # file importing one, as the vitest plan follows imports (`runtime._imported_changes`).
        changed_modules, imported = {}, {}
        graph = self._map() if self.files else None
        if graph is not None:
            # the map's Python files; whether one is project code is asked only where an importer of a module is
            # looked for (`project`), not of every file
            modules = {path: module for path, module, error in graph.con.execute('SELECT path, module, parse_error FROM file')
                       if path.endswith('.py') and not error}
            mapped_modules.update(modules)
            if self.renamed:
                from .owners import renamed_imports
                moved_imports.update(renamed_imports(graph, {old: new for new, old in self.renamed.items()}))
            importers = {}          # module: the files importing from it, or it as a submodule (`from P import M`)
            for row in graph.imports(declarations=True):
                if row['file'] in modules and row.get('module'):
                    importers.setdefault(row['module'], set()).add(row['file'])
                    if row.get('name') and row['name'] != '*':
                        importers.setdefault(row['module'] + '.' + row['name'], set()).add(row['file'])
            def project(file):
                return state.is_project(str(self.cfg.root / file))
            # the baseline versions `parsed` reads below, in one batch
            self.runtime.read_ahead(sorted(self.renamed.get(file, file) for file in self.files))
            pending = sorted((file for file in self.files if any(map(project, importers.get(modules.get(file), ())))),
                             reverse=True)
            while pending:
                file = pending.pop()
                tree, old_tree = parsed(file)
                module = modules[file]
                names, aliases, extra = _imported_changes(tree, module if file.endswith('__init__.py') else module.rpartition('.')[0],
                                                          changed_modules)
                constants = _changed_constants(old_tree, tree, extra, facts=bindings(file), dumps=dumps)
                imported[file] = constants, names, aliases
                if constants - changed_modules.get(module, set()):
                    changed_modules[module] = changed_modules.get(module, set()) | constants
                    pending.extend(sorted({other for other in importers.get(module, ()) if project(other)} - {file}))
        def function(file, qual):
            """The current node of `qual` in `file` and why the function changed since the baseline, '' when it did not:
            its code (a function new since then too), or a top-level binding it reads (a module constant), also
            through the constants that binding reads (LIMIT = BASE * 2 changes with BASE, as
            `vitest._constants_changed` reads it), or another module's changed constant it reads through an import
            (`imported`): `a constant it reads changed: BASE, m.LIMIT`."""
            if file not in views:
                tree, old_tree = parsed(file)
                views[file] = (dict(_functions(tree)), dict(_functions(old_tree)), *bindings(file), _binding_reads(tree))
            current_functions, prior_functions, old_facts, now_facts, reads = views[file]
            node, prior = current_functions.get(qual), prior_functions.get(qual)
            if node is None or prior is None or prior is not node and _dumped(prior, dumps) != _dumped(node, dumps):
                return node, 'its code changed'
            loaded = {part.id for part in ast.walk(node) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load)}
            through = _read_through(loaded, reads)
            constants, names, aliases = imported.get(file, (set(), set(), {}))
            read = sorted(name for name in through
                          if not _same_binding(old_facts.get(name), now_facts.get(name), dumps) or name in constants)
            read += [name for name in changed_reads(node, names, aliases, changed_modules) if name not in read]
            return node, 'a constant it reads changed: ' + ', '.join(read) if read else ''
        def reaches(file, qual):
            """Whether `qual` or a same-file function it calls, at any depth, changed: its sealed run executes them
            all (design 4.5), as the vitest plan compares the closed source with its helpers."""
            todo, seen = [qual], set()
            while todo:
                name = todo.pop()
                if name in seen:
                    continue
                seen.add(name)
                node, changed = function(file, name)
                if changed:
                    return True
                todo.extend(part.id for part in ast.walk(node) if isinstance(part, ast.Name)
                            and isinstance(part.ctx, ast.Load) and part.id in views[file][0])
            return False
        # A before/after comparison is due for a function whose sealed run changed, not for its unchanged neighbours.
        for point in self.points.values():
            point['changed'] = (point['file'] in self.files or point['file'] in imported) and reaches(point['file'], point['qual'])
        # An imported constant touches a reader too. Only a direct edit outside an agreement gets an
        # entry probe. Its inputs and results are never collected or compared.
        self.edited_functions = set()
        self.edit_sites = {}
        self.edit_result = dict(unavailable='entry observation did not finish')
        if graph is not None:
            # The existing map supplies module ownership for a rule's home that no flowguard comment names: the one
            # changed function without a comment that becomes a point. 7.0 compares no other function before and after.
            # The running FlowGuard never observes its own observation code: hooking the
            # changed Runtime.observe (or a replay helper) re-enters itself without end.
            from ..map.common import is_test_file
            tool, own, eligible = Path(__file__).resolve().parents[1], {}, {}
            for row in graph.nodes():
                if (row['file'] not in self.files and row['file'] not in imported) or row['kind'] not in ('function', 'method') \
                        or not state.is_project(str(self.cfg.root / row['file'])):
                    continue
                if row['file'] not in own:
                    own[row['file']] = (self.cfg.root / row['file']).resolve().is_relative_to(tool)     # once per file
                if own[row['file']]:
                    continue
                node, why = function(row['file'], row['qual'])
                if (row['file'] in self.files and row['id'] not in self.rules and row['id'] not in self.points
                        and row['file'] not in self.unparsed and not is_test_file(row['file'])):
                    eligible.setdefault(row['file'], set()).add(row['qual'])
                if node is None or not why:
                    continue
                if row['id'] not in self.rules:
                    self.edited_functions.add(row['id'])
                    continue
                params = tuple(anchors.Parameter(arg.arg, '', anchors._annotation(arg.annotation),
                                                anchors._parameter_role(anchors._annotation(arg.annotation)), True)
                               for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                               if arg.arg not in ('self', 'cls'))
                self.points.setdefault(row['id'], dict(anchor=None, parameters=params, target=row['id'], file=row['file'],
                                                       module=row['module'], qual=row['qual'], name=row['qual'], kind='sensor',
                                                       node=node, changed=True, why=why))
            for file, names in eligible.items():
                tree, old = parsed(file)
                # Pair exact bodies first. E.g. a setter and a getter have one name but different entries.
                before = Counter((qual, _dumped(node, dumps)) for qual, node in _functions(old, nested=True) if qual in names)
                for qual, node in _functions(tree, nested=True):
                    if qual not in names:
                        continue
                    key = qual, _dumped(node, dumps)
                    if before[key]:
                        before[key] -= 1
                    else:
                        first = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                        self.edit_sites.setdefault(file, {})[qual, first] = f'{file}:{node.lineno} {qual}'
        for point in self.points.values():
            if point['anchor'] is None and '.' in point['qual'] and point['target'] not in self.rules:
                location = self._place(point['target'])
                self._unchecked(f"{point['qual']} ({location})",
                                ['a method or nested function: only module-level functions are compared'],
                                function=point['target'], places=(location,))
                continue
            self.by_file.setdefault(point['file'], []).append(point)
        self.modules = frozenset(point['module'] for points in self.by_file.values() for point in points)

    def edit_receipt(self, tests):
        """A detail of this run alone. Never turn a partial recording into a claim about missed tests."""
        from .signals import complete_pytest_observation
        if not self.edit_sites:
            return None
        if not hasattr(sys, 'monitoring'):
            return dict(unavailable='requires Python 3.12 or newer')
        if (self.state.mode or self.state.session_errors or 'ended early' in self.state.selection
                or not tests or not complete_pytest_observation(tests, selected_only=True)):
            return dict(unavailable='incomplete pytest test results')
        return self.edit_result

    def _map(self):
        """The session's map, or None when it cannot be built (a reader whose extra is not installed, Git, the
        cache, a pyproject.toml its import roots read) or could not be read when the session began (`map_error`, not
        built again): the session then compares only the functions a flowguard comment names in the files this change
        edits, and the map checks' red line gives the error's text (`report`, R85). Its tests run as they would without
        FlowGuard."""
        from ..map.common import MapError
        if self.map_error is None:
            try:
                return self.state.get_map()
            except MapError as error:
                self.map_error = str(error)
        missed = ("the homes of rules that no flowguard comment names, and the functions a flowguard comment names that "
                  "import a constant this change alters, were not compared")
        if missed not in self.map_missed:
            self.map_missed.append(missed)
        return None

    @contextmanager
    def _handler_inputs(self, *, edits=None, handlers=True):
        """Guard only reads for optional evidence. Project imports and tests run outside this guard."""
        from ..map.common import MapError
        try:
            yield
        except (MapError, OSError) as error:
            if edits is not None:
                edits.edit_error = str(error)
            if handlers:
                self._unchecked('handler observation', [str(error)])

    def _handler_plan(self):
        from ..map.common import git_head
        from . import cache, ledger
        with self._handler_inputs():
            digest = ledger.reach_digest(self.cfg)
            if not digest or (cache.handler_reach(self.cfg) or {}).get('ledger') == digest:
                return None
            if _selection(self.state, (), (), False, ''):
                return None
            graph = self._map()
            if graph is None:
                return None
            sites = ledger.python_handler_sites(self.cfg, graph)
            if not sites:
                return None
            hashes = {path: sha for path, sha in graph.con.execute("SELECT path,sha FROM file") if path in sites}
            return sites, dict(ledger=digest, commit=git_head(self.cfg.root), sources=hashes)

    @contextmanager
    def handler_observation(self):
        """One binding per loaded module, independent of test order and of the copy recorder."""
        from importlib.util import source_hash
        from ..map.common import content_digest
        from . import signals
        from .imports import current_hash, imported_hash, observe_imports, unverified_instances
        from .runtime import HandlerReach, module_codes
        plan = None if self.state.deselected_tests else self._handler_plan()
        if plan is None and not self.edit_sites:
            yield
            return
        sites, evidence = plan or ({}, None)
        unobserved = set(self.edit_sites)

        def bind(filename, module, source=None, *, direct=False):
            if not filename:
                return
            file = self.cfg.rel(filename)
            targets, edits = {} if direct else sites.get(file, {}), self.edit_sites.get(file, {})
            if not targets and not edits:
                return
            with self._handler_inputs(edits=reach if edits else None, handlers=bool(targets)):
                path = self.cfg.root / file
                fingerprint = imported_hash(path, name=module.__name__) if source is None else source_hash(source)
                verify_edits = edits and fingerprint != self.import_hashes[file]
                if source is None and (targets or verify_edits):
                    source = path.read_bytes()
                    if fingerprint != source_hash(source):
                        if targets:
                            reach.issues.append(f'{file} changed since import')
                        if edits:
                            reach.edit_error = f'{file} changed since import or used another loader'
                        return
                # Compare normalized bytes only on a raw hash mismatch (e.g. a checkout changed CRLF).
                if targets or verify_edits:
                    digest = content_digest(path, data=source)
                    if targets and digest != evidence['sources'].get(file):
                        reach.issues.append(f'{file} differs from the planned source')
                        targets = {}
                    if verify_edits and digest != self.digests[file]:
                        reach.edit_error = f'{file} differs from the planned source'
                        edits = {}
                if targets:
                    for code in module_codes(module, {(filename, qual) for qual in targets}, exact_types=True):
                        reach.bind(code, targets[code.co_qualname.replace('.<locals>.', '.')])
                if edits:
                    reach.bind_entries(module, filename, file, edits)
                    unobserved.discard(file)

        def loaded(module):
            bind(vars(module).get('__file__'), module)

        direct = partial(bind, direct=True) if self.edit_sites else None
        with HandlerReach(self.runtime) as reach, observe_imports(self.cfg.root, loaded, before_exec=bind, direct_code=direct):
            self.reach = reach
            try:
                yield
            finally:
                self.reach = None
        if self.edit_sites:
            with self._handler_inputs(edits=reach, handlers=False):
                unobserved.update(unverified_instances(self.cfg.root, self.edit_sites.keys() - unobserved))
                for file in self.edit_sites:
                    path = self.cfg.root / file
                    if current_hash(path) != self.import_hashes[file] and content_digest(path) != self.digests[file]:
                        reach.edit_error = f'{file} changed during the run'
                        break
            if reach.edit_error or reach.issues:
                self.edit_result = dict(unavailable=reach.edit_error or reach.issues[0])
            else:
                # A file with no verified import might have run by path or in another process.
                self.edit_result = signals.edit_summary(
                    (label for file, group in self.edit_sites.items() if file not in unobserved
                     for label in group.values() if label not in reach.seen), unobserved)
        if not sites:
            return
        if reach.issues:
            self._unchecked('handler observation', reach.issues)
        elif reach.hits and ('handler observation', '') not in self.unchecked:
            evidence['sites'] = [[key, line, sorted(reach.hits[key, line]) if (key, line) in reach.hits else None]
                                 for groups in sites.values() for items in groups.values() for key, line, _ in items]
            self.reach_result = evidence

    def confirmed_reach(self):
        from .ledger import reach_digest
        if self.reach_result:
            with self._handler_inputs():
                if self.reach_result['ledger'] == reach_digest(self.cfg):
                    return self.reach_result

    def _module(self, module):
        import types
        from .runtime import _PRIVATE, unguarded
        # Each test offers every loaded project module again, and most hold no point: with no capture open and the
        # module's file already placed, nothing below would act on it.
        if self.capture is None and type(module) is types.ModuleType:
            filename = vars(module).get('__file__')
            if type(filename) is str and filename in self.rels and not self.by_file.get(self.rels[filename]):
                return None
        token = _PRIVATE.set(True)
        try:
            # A module first imported inside a replayed call is bound by FlowGuard, not by that call.
            with self.state.timed('hooks'), unguarded():
                if self.capture is not None:
                    self.capture.loaded(module)
                return self._bind_module(module)
        finally:
            _PRIVATE.reset(token)

    def _bind_module(self, module):
        import types
        filename = getattr(module, '__file__', None)
        if not filename:
            return
        if filename not in self.rels:
            self.rels[filename] = self.cfg.rel(filename)
        points = self.by_file.get(self.rels[filename], ())
        if not points and type(module) is types.ModuleType and type(filename) is str:
            self.unwatched.add(filename)
        if points:
            self.loaded_files.add(self.rels[filename])
        for point in points:
            if point['target'] in self.bound:
                continue
            value, receiver = module, None
            for part in point['qual'].split('.'):
                receiver = value if isinstance(value, type) else None
                value = vars(value).get(part) if isinstance(value, (types.ModuleType, type)) else None
                value = value.__func__ if isinstance(value, (staticmethod, classmethod)) else value
            if not isinstance(value, types.FunctionType):
                continue
            from . import sites
            fn = sites.unwrap(value)
            point['fn'], point['receiver'] = fn, receiver
            self.bound[point['target']] = point
            if point['kind'] == 'event':
                self.event_codes[id(fn.__code__)] = (fn.__code__, point['name'])
                if self.event_record is not None:
                    self.event_record.add_code(fn.__code__, point['name'])
                continue
            if point['changed']:
                code = sites.installed_origin(fn) or fn.__code__
                path = code.co_filename
                if path not in self.rels:
                    self.rels[path] = self.cfg.rel(path)
                point['native_source'] = code.co_qualname == point['qual'] and self.rels[path] == point['file']
                if not point['native_source']:
                    self.entry_coverage_gaps.add(point['target'])
            try:
                anchor = point['anchor']
                original = self.scopes.enter_context(self.runtime.hook(fn, name=point['name'],
                    recorded=lambda reading, point=point: self._recorded(point, reading),
                    fields=anchor.fields if anchor else (), line=anchor.line if anchor else 0,
                    named=bool(anchor and anchor.calibrated_by and self._named_test(self.runtime.test, anchor.calibrated_by)),
                    retain_actual=point['target'] in self.rules or bool(anchor and anchor.calibrated_by)))
                point['original'] = original
                if receiver is not None:
                    self.hooked_methods.add(point['target'])
            except (ValueError, TypeError, sites.NotMutable) as error:
                line = getattr(point['anchor'], 'target_line', 0) or getattr(point['node'], 'lineno', 0)
                reason = str(error)
                self._unchecked_point(point, line, [reason])
                self.unhooked.add(point['target'])      # its not compared line says why (`_compare` adds none)
            else:
                if point.get('native_source'):
                    self.observed_hooks.add(point['target'])

    def _recorded(self, point, reading):
        self.records.append((reading.index, point, None, [], None))

    def _touched_copy(self, point):
        """Whether this change edits a same-name copy (`changed`: its sealed run differs) or writes its mark: its file is
        a changed one whose baseline version has no `same NAME` mark on that function. A file new since the baseline or
        whose baseline does not parse has every function changed."""
        from . import anchors
        if point['changed'] or point['file'] not in self.files:
            return point['changed']
        path = self.renamed.get(point['file'], point['file'])
        text = self.runtime._source(path)
        tree, why = _parse_baseline(text)
        if tree is None:
            raise ValueError(f'{path} {why}, yet {point["qual"]} is unchanged')
        facts = anchors.source_facts(tree, text, point['module'], point['file'])
        marks = {(row['name'], row['qual']) for row in facts['anchors'] if row['kind'] == 'sensor'} if facts else set()
        return (point['name'], point['qual']) not in marks

    def _compare(self):
        """Only after the session: sources and JSON samples enter the sealed owner."""
        import ast
        from . import runtime as R, signals
        sources, samples, items = {}, {}, []
        def source(point, old=False):
            key = point['file'], old
            if key not in sources:
                sources[key] = (None if self.runtime._baseline_error else self.runtime._source(self.renamed.get(key[0], key[0]))) \
                    if old else run_source(self.cfg.root / key[0], getattr(point['anchor'], 'source_digest', '')
                                           or self.digests.get(key[0], ''))
            return sources[key] if old else sources[key][0]
        def lost(point):
            """Why `point`'s file no longer holds the source the tests ran (`run_source`), '' while it does: its
            points are not compared."""
            source(point)
            return sources[point['file'], False][1]
        def run(point, sample, old=False):
            if old and point['file'] in self.unparsed:      # its baseline does not parse: not compared, in its words
                return dict(status='unavailable', reason=self.unparsed[point['file']])
            text = source(point, old)
            file, module = point['file'], point['module']
            if old and file in self.renamed:        # at the baseline a moved file imported from its old place
                file, module = self.renamed[file], R._module_at(self.renamed[file], file, module)
            if text is None:
                return dict(status='unavailable', reason='no baseline source')
            phase = 'baseline runs' if old else 'current runs'
            self.replay_jobs[phase] += 1
            with self.state.timed(phase):
                return self.runtime.evaluate_sealed(file, module, text, point['qual'], R._decoded(sample['args']),
                                                    R._decoded(sample['kwargs']), historical=old)
        def value(out):
            return out.get('value') if out['status'] == 'ok' else {'raises': out.get('error')}
        def equal(left, right):
            return R._encoded_equal(left, right)
        def comparable(a, b):
            return (a['status'] != 'unavailable' and b['status'] != 'unavailable'
                    and not (a['status'] == b['status'] == 'raised' and a['error'] == b['error']))
        refused_calls = {}
        for index, point, _, _, _ in self.records:
            reading = self.runtime.readings[index]
            if reading.sample is not None:
                samples.setdefault(point['target'], {})[json.dumps(reading.sample, sort_keys=True)] = reading.sample
            elif point['anchor'] and point['kind'] == 'sensor':
                refused_calls.setdefault(point['name'], {})[index] = reading
        for target, calls in samples.items():
            calls = list(calls.values())
            point = self.points[target]
            # Before/after only for a function that changed; an unchanged copy still joins its group below.
            if not point['changed']:
                continue
            line = getattr(point['anchor'], 'target_line', 0) or getattr(point['node'], 'lineno', 0)
            if lost(point):
                if target not in self.unhooked:     # a later test's hook said it already: `source of ... changed`
                    self._unchecked(f'{point["name"]} ({point["file"]}:{line})', [lost(point)], function=target,
                                    places=(f'{point["file"]}:{line}',))
                continue
            rows, changes, reasons = [], [], []
            # the recorded calls are replayed at the baseline as calls of the same inputs (`baseline_call`)
            past = _signature(source(point, True), point['qual']) \
                if source(point, True) is not None and point['file'] not in self.unparsed else None
            signature = _signature(source(point), point['qual']) if past is not None else None
            for sample in calls:
                if past is None and source(point, True) is not None and point['file'] not in self.unparsed \
                        and '.' not in point['qual']:
                    reasons.append('new since the task start')
                    continue
                call, why = baseline_call(sample, signature, past, point['qual'].rpartition('.')[2]) \
                    if past is not None and signature is not None \
                    else (sample, '')
                if why:
                    reasons.append(why)
                    continue
                old, now = run(point, call, True), run(point, sample)
                if not comparable(old, now):
                    reasons.append(old.get('reason') or now.get('reason') or 'both versions raise the same exception')
                    continue
                inputs = _declared(point, sample['inputs'])
                rows.append((inputs, value(now)))
                if not equal(old, now):
                    changes.append((inputs, value(old), value(now)))
            items.append(dict(name=point['name'], file=point['file'], line=line,
                              unanchored=point['anchor'] is None, status='grey' if reasons else 'ok', complete=not reasons,
                              rows=rows, changed=changes, total=len(calls), reasons=list(dict.fromkeys(reasons))))
            if changes:
                self.changes.append(signals.changed_line(point['qual'], target, point['file'], line, changes, len(rows),
                                                         why=point['why'] if point['anchor'] is None else '', decode=R._decoded))
            elif reasons:
                self._unchecked_point(point, line, reasons)
            elif self.comparison_requested:
                self.compared.append(f'{point["name"]} ({point["file"]}:{line}): {len(rows)} inputs compared, none differs')
        groups = {}
        for point in self.points.values():
            if point['anchor'] and point['kind'] == 'sensor':
                groups.setdefault(point['name'], []).append(point)
        reached = {point['target'] for _, point, _, _, _ in self.records}      # the copies a test called
        # the groups whose comments show copies that take different parameters: the comments' red says it (`report`)
        apart = {issue.name for issue in self.index.issues if issue.level == 'red' and issue.code == 'parameters'}
        for name, points in groups.items():
            if len(points) < 2:
                continue
            # a copy whose file was deleted or rewritten during the run is not compared; the others still are
            available = []
            for point in points:
                if lost(point):
                    place = self._place(point['target'])
                    self._unchecked(f'{point["qual"]} ({place})', [lost(point)], function=point['target'], places=(place,))
                else:
                    available.append(point)
            if len(available) < 2:
                continue
            # copies as they were at the baseline are an old matter (R99), not this change's: when no test reached
            # them they say nothing, and when a test's call of one gave no JSON input neither does that (`report`);
            # check --all compares every group itself
            fresh = any(map(self._touched_copy, available))
            if fresh:
                self.fresh_copies.add(name)
            else:
                self.old_copies.add(name)
                if not any(point['target'] in reached for point in available):
                    continue
            recorded = [_declared(point, sample['inputs']) for point in available
                        for sample in samples.get(point['target'], {}).values()]
            with timed_step('same-name copies'):
                found = compare_copies(name, available, recorded, source, run, self._place,
                                       no_inputs=NO_RECORDED_INPUTS if fresh else '', said=name in apart,
                                       took=name in self._parameters_then())
            # The copies agreed on every input and their other calls only had arguments that are no JSON data: one line
            # counts those calls (`Reading.calls`). Not where a copy's recording stopped at twenty distinct inputs
            # (`Runtime.full`): its later calls were neither compared nor counted, and each refused call keeps its line.
            refusals = refused_calls.get(name)
            stopped = any(point['target'] in self.unhooked or 'fn' in point and self.runtime.full(point['fn'])
                          for point in points)
            if (fresh and found.agreed_inputs and len(available) == len(points)
                    and refusals and all(reading.unrecorded_arguments for reading in refusals.values())
                    and 'ended early' not in self.state.selection
                    and not self.state.session_errors
                    and not stopped):
                self.summarized_argument_calls.update(refusals)
                self.copy_comparisons.append(signals.copy_recording_summary(
                    name, found.agreed_inputs, sum(reading.calls for reading in refusals.values())))
            if fresh or found.ran:
                self.checked_copies.add(name)
            if fresh and found.grey:
                self.unverified_copies.add(name)
            self.grey.extend(found.grey)
            if found.issue is not None:
                self.copies.append(found.issue)
                collector = _SIGNALS.get()
                if collector is not None and collector.everything:
                    collector.copy_evidence.setdefault(name, []).append((found.issue, found.evidence))
            if found.ran and stopped:
                # its later calls went uncompared: checked, but a known entry of the group is not read as fixed (`ran`)
                self.partly_ran.add(f'same:{name}')
            elif found.ran:
                self.ran.add(f'same:{name}')        # every copy answered every compared input sealed
        return items

    @contextmanager
    def scope(self, item):
        from .imports import loaded_outside, observe_imports
        self.runtime.test = item.nodeid
        self.event_codes, self.event_record = {}, None
        with ExitStack() as self.scopes:
            self.bound = {}
            unwatched = self.unwatched if self.capture is None else ()
            with observe_imports(self.cfg.root, self._module, unwatched=unwatched):
                for name in self.modules:
                    # a module a test loaded by path under the map's name is not the module FlowGuard imported
                    # (`imports.loaded_outside`): its functions are never hooked, so no reading of it is compared
                    if (module := sys.modules.get(name)) is not None and not loaded_outside(module):
                        self._module(module)
                yield

    @staticmethod
    def _rule_rows(point, reading):
        """(rule inputs, outcome) of each call one reading holds, and why a call's fields were not read.
        The replayed rows when the replay is valid, else the real call: a refused replay still leaves the
        real call's own inputs and outcome. A `fields` anchor's values join each call's parameters."""
        replayed = reading.status == 'ok' and reading.rows
        if not (point['anchor'] and point['anchor'].fields):
            return (reading.rows if replayed else [reading.actual] if reading.actual else []), []
        if replayed:
            rows = [({**inputs, **values}, outcome) for (inputs, outcome), values in zip(reading.rows, reading.field_rows)
                    if values is not None]
        else:
            rows = [({**reading.actual[0], **reading.fields}, reading.actual[1])] \
                if reading.actual and reading.fields is not None else []
        return rows, list(reading.field_reasons)

    def rule_calls(self, rule, home):
        """The calls of a `fields` anchor the tests reached in this session, as (rule inputs, outcome,
        test), and why fields could not be read. The calibrated test is special evidence; other observed calls can
        also disagree with the rule."""
        calls, reasons = [], []
        for index, point, part, unknown, cause in self.records:
            if point['target'] != home.target or index >= len(self.runtime.readings):
                continue
            reading = self.runtime.readings[index]
            rows, why = self._rule_rows(point, reading)
            calls.extend((inputs, outcome, test) for inputs, outcome in rows for test in sorted(reading.tests))
            reasons.extend(why)
        return calls, list(dict.fromkeys(reasons))

    def _named_test(self, nodeid, selector):
        """Whether the pytest node id `nodeid` is the test a `calibrated_by=` name (`selector`, read by
        `sources.parse_test_name`) names, as 7.0 compares them: the whole name after the path exactly (`test_y` is not
        `test_y[a]`), and the same file, each path resolved from its own root (pytest's rootpath may differ from the
        project's). A name the parser refuses names no test, on every platform: a backslash in its path too."""
        from .sources import parse_test_name
        named, problem = parse_test_name(selector)
        test_file, _, test_name = nodeid.partition('::')
        return not problem and test_name == named.member \
            and (self.state.config.rootpath / test_file).resolve() == (self.cfg.root / named.path).resolve()

    def _rule_signals(self):
        """Check already observed values; partial pytest never invents full receipts."""
        from . import cells as C
        from .engine import CONFLICT, PredicateError, outcome_eq
        from .loader import item_names
        from .signals import rule_call_detail
        engine, checked = self.state.engine, {}
        for index, point, part, unknown, cause in self.records:
            if index >= len(self.runtime.readings):
                continue
            reading = self.runtime.readings[index]
            rows, reasons = self._rule_rows(point, reading)
            for rule in self.rules.get(point['target'], ()):
                if point['anchor'] and point['anchor'].fields and any(
                        self.state.model.file_of[rule.id] + '::' + name in self.state.results
                        for name in item_names(rule.id, [point['target']])[1:]):
                    continue    # this session's own items of the rule on the anchor report its calls
                self.grey.extend(rule.id + ': ' + reason for reason in reasons)
                if not rows:
                    self.grey.append(rule.id + ': no verified current reading in this test context')
                    continue
                active = self.state.model.active(rule.decides)
                if any(self._parsed(other) is None for other in active):
                    continue    # a rule the loader refused: its load line is red, nothing of it is judged
                for other in active:
                    if other.id not in checked:
                        item = self.state.model.file_of[other.id] + '::' + other.id + '[rules]'
                        checked[other.id] = self.state.results.get(item) or engine.run_rules(other)
                guards = [checked[other.id] for other in active]
                if reasons := [reason for guard in guards for reason in guard['grey']]:
                    self.grey.extend(rule.id + ': ' + reason for reason in reasons)
                    continue
                for message in (message for guard in guards for message in guard['red']):
                    self._rule_red(rule, message)
                required = {field for other in active for field in other.fields}
                for inputs, actual in rows:
                    if not required <= inputs.keys():
                        self.grey.append(rule.id + ': this reading does not expose all rule inputs')
                        continue
                    try:
                        expected = engine.effective(rule, inputs)
                    except PredicateError as error:
                        self._rule_red(rule, str(error).removeprefix(rule.id + ': '), place=self._site(point['target']))
                        continue
                    if expected is CONFLICT:
                        continue  # The independent rule conflict above owns this red.
                    if expected is not None:
                        self.agreement_results.add((f'rule:{rule.id}', point['target']))
                    if expected is not None and not outcome_eq(expected, actual):
                        said = f'{C.show_cell(inputs)} -> rule {C.show_value(expected)}, code {C.show_value(actual)}'
                        selector = point['anchor'].calibrated_by if point['anchor'] else ''
                        named = tuple(rule_call_detail(test, inputs, bool(selector) and not self._named_test(test, selector))
                                      for test in sorted(reading.tests) if test)
                        self._rule_red(rule, f'{said} at {self._site(point["target"])}', place=self._site(point['target']),
                                       detail=named)
                        break

    def _flow_signals(self):
        """Check actual projected readings without proving or replaying a contract: a red relation is the flow's red
        finding, what could not be checked is not compared."""
        from dataclasses import replace
        from .flow import runtime_check, _rule, _test_entry_references, Unverified
        from .sources import authority, source_text
        state, guards = self.state, {}
        self.grey.extend(state.anchor_issues)
        self.grey.extend(sorted(state.anchor_source_issues))
        observed_anchors = {event.anchor for event in state.events}
        observed_calls = {event.anchor for event in state.events if event.phase == 'call'}
        for identifier, model in state.model.flows.items():
            if f'{state.model.file_of[identifier]}::{identifier}[flow]' in state.results:
                continue  # The explicitly selected Flow item owns its complete check.
            if not observed_anchors.intersection(node.reference for node in model.nodes):
                continue
            entries = _test_entry_references(model, self.index)
            if entries and not entries.intersection(observed_calls):
                continue  # A sensor called outside this explicit scenario is not its case.
            if self._parsed(model) is None:
                continue  # the loader refused it: its load line is red, nothing of it is judged
            relations, grey, quotes = [], [], {}
            for relation in model.relations:
                try:
                    rule = _rule(relation, state.model.rules)
                except Unverified:
                    relations.append(relation)  # The reading owner reports the unknown rule.
                    continue
                reasons = []
                for active in state.model.active(rule.decides):
                    if active.id not in guards and self._parsed(active) is None:
                        guards[active.id] = ([f'refused by the loader ({self._declared_at(active.id)})'], active.source)
                    elif active.id not in guards:
                        source = self._parsed(active)
                        valid, reason = authority(source, self.cfg, state.engine.archive, active.quote)
                        borrowed = state.engine.borrowed(active)
                        guards[active.id] = (([reason] if not valid else []) + borrowed,
                                             source_text(source, self.cfg, state.engine.archive))
                    reasons.extend(active.id + ': ' + reason for reason in guards[active.id][0])
                    quotes[active.id] = guards[active.id][1]
                if reasons:
                    grey.extend(reasons)
                else:
                    relations.append(relation)
            observed = runtime_check(replace(model, relations=tuple(relations)), state.events, self.index,
                                     rules=state.model.rules, engine=state.engine, _observed_only=True)
            source = self._parsed(model)
            valid, reason = authority(source, self.cfg, state.engine.archive)
            observed['grey'].extend([*grey, *([] if valid else [reason])])
            self.grey.extend(identifier + ': ' + reason for reason in observed['grey'])
            if observed['red']:
                if (quote := source_text(source, self.cfg, state.engine.archive)) not in quotes.values():
                    quotes[identifier] = quote
                where = f'{state.model.file_of[identifier]}:{model.line}'
                for reason in observed['red']:
                    cases = re.findall(r'(?<![\w./-])[\w./-]+\.py::[\w./#\[\]-]+', reason)    # the tests' cases it names
                    self._found('flow', f'flow:{identifier}', f'flow {identifier}', reason, FLOW_STEP.format(id=identifier),
                                places=(where, *cases), detail=[f'{name} source: {quote}' for name, quote in quotes.items()])

    def report(self, *, finished):
        """Judge the session: the 4.3 lines (`self.lines`, `signals.collect`) of every finding the session decides,
        and the report the runtime_observations payload keeps and `check` reads of its batch (the baseline, the
        compared items and FlowGuard's own seconds). A session where pytest ran no test reports just its source checks.
        `finished` is False for a session whose first line says it ended early (`ended_early`, judged by `_verify` as
        pytest ended the session). True when a line is red."""
        timing = time.perf_counter()
        from . import cache, signals, sources
        from .imports import imported_hash, loaded_outside
        model, items = self.state.model, []
        unrecorded = {}         # {same name: {copy: its not compared line of calls that gave no JSON input}}
        if not self.state.no_test:
            with self.state.timed('verification'):
                self._rule_signals()
                self._flow_signals()
            items = self._compare()
            # A file a test loaded by path and no test imported: its changed functions were never hooked (`scope`). One
            # a test also imported keeps its hooks, but a call through the copy loaded by path is not observed: no test
            # of the run is shown to have left a function of it unreached (`by_path`).
            outside, by_path = set(), set()
            for name, (path, loader) in sorted(loaded_outside().items()):
                file = self.cfg.rel(path)
                if file in self.edit_sites:
                    self.edit_result = dict(unavailable=f'{file} loaded by path outside the observer')
                if not any(point['changed'] for point in self.by_file.get(file, ())):
                    continue
                if imported_hash(path) is None:
                    self._unchecked(file, [f'loaded by path as {name} ({loader}), not through import'], places=(file,), scope=True)
                    outside.add(file)
                else:
                    by_path.add(file)
            # Only a call due for a comparison is `not compared`: a function that changed itself, or one of two or
            # more same-name copies this change edits or marks (`_compare`). A lone unchanged `same` function has nothing
            # to compare it with.
            copies = Counter(point['name'] for point in self.points.values() if point['anchor'] and point['kind'] == 'sensor')
            for index, point, _, _, _ in self.records:
                reading = self.runtime.readings[index]
                self.function_tests.setdefault(point['target'], set()).update(reading.tests & self.state.ordinary_selected)
                missing = reading.sample is None and index not in self.summarized_argument_calls
                if missing and (point['changed'] or copies[point['name']] > 1 and point['name'] not in self.old_copies):
                    line = getattr(point['anchor'], 'target_line', 0) or getattr(point['node'], 'lineno', 0)
                    said = self._unchecked_point(point, line, reading.reasons or ['no comparable JSON result'])
                    if point['anchor']:
                        unrecorded.setdefault(point['name'], {})[point['target']] = said
            # An agreement this change edits (a `same NAME` function, a rule's home) that no selected test called: its
            # hook was in place in every test that imported it, or every selected test ran and none imported its
            # module, so no test of this run reached it (`unreached`), unless a same-name comparison of its copies or
            # its rule's own intent item ran it, which settles it. One whose module was loaded but whose calls were not
            # observable (no hook of its own code, or a copy of its file loaded by path), or whose module no test
            # imported in a run that ended before its selected tests had all run, keeps that reason. So does every
            # other one such a run left unsettled: a selected test that never ran may call it. Whether the run ended
            # early is the first line's own judgement (`finished`): the failed readings the completion policy gives the
            # tests that never ran do not make it finished.
            already_reported = {function for _, function in self.unchecked if function}
            entered = {result['target'] for result in self.state.results.values()
                       if result.get('target') and result.get('entered')}
            for target, point in self.points.items():
                if (point['changed'] and point['kind'] == 'sensor' and not self.function_tests.get(target)
                        and target not in already_reported and point['file'] not in outside
                        and not (point['anchor'] and point['name'] in self.unverified_copies)):
                    line = getattr(point['anchor'], 'target_line', 0) or getattr(point['node'], 'lineno', 0)
                    settled = target in entered or bool(point['anchor'] and point['name'] in self.checked_copies)
                    if (target in self.entry_coverage_gaps or point['file'] in by_path
                            or target not in self.observed_hooks and (point['file'] in self.loaded_files or not finished)
                            or not (finished or settled)):
                        self._unchecked_point(point, line, ['its calls were not observable in this run'])
                    elif not settled:
                        self._unreached(point, line)
            for item, result in self.state.results.items():
                if result.get('verdict') == 'grey':
                    self._unchecked_declaration(item.partition('::')[2], result.get('rule'),
                                                [str(reason) for reason in result.get('grey', ())] or ['unverified'])
                # an intent item's red is already a failed test; a declaration that does not load is the model's error below
                if result.get('red') and result.get('kind') != 'load':
                    self.carried.add(self._item_red(result))
                if result.get('before'):
                    self._item_before(item, result)
            # A rule whose anchor's copies took the different parameters they take now at the task start
            # (`Engine.anchor_errors`) is before as the comments' finding is, with the rule's own step, where no red of the
            # rule's stands beside it: one run never says that fact red and before.
            for result in self.state.results.values():
                rule = model.rules.get(result.get('rule') or '')
                if result.get('anchor_before') and rule is not None and \
                        self.findings.get((f'rule:{rule.id}', ''), dict(old=True)).get('old'):
                    for message in result['anchor_before']:
                        self._rule_red(rule, message, place=self._site(result['target']) if result.get('target') else None,
                                       old=True, files=result.get('files', ()))
                if (failure := result.get('contract_failure')) is not None:
                    self._rule_red(model.rules[result['rule']], failure['message'], detail=failure['detail'])
            self._judged_names()
        syntax = []             # files that cannot be parsed: only they are unverified
        for issue in self.index.issues:
            if issue.level == 'red' and issue.code == 'parameters':
                continue        # copies that take different parameters: one line, judged with the map checks below
            elif issue.level == 'red':
                place = f'{issue.file}:{issue.line}' if issue.line else issue.file
                what, step = signals.split_step(signals.ascii_text(issue.message))
                self._found('input', f'comment:{place}:{issue.code}', f'comment {place}', what,
                            step or 'correct this flowguard comment', places=(place,), files=(issue.file,))
            elif issue.code == 'source-syntax':
                syntax.append(f'{issue.file}' + (f':{issue.line}' if issue.line else '')
                              + ': cannot be parsed, only this file is unverified: ' + issue.message)
                self._unchecked(issue.file, ['cannot be parsed: ' + signals.ascii_text(issue.message)],
                                places=(issue.file,), scope=True)
        found, inventory, expired = None, (), ()
        collector = _SIGNALS.get()
        if collector is None:
            from .history import row_changes
            self.changes.extend(row_changes(self.cfg, self.runtime.baseline, self.touched))
        catalog = sources.catalog_files(self.cfg)
        from ..map.common import MapError
        if self.map_error is None:      # else the map could not be built when the session began (`_map`)
            try:
                if self.changed or self.mapped or self.configured or set(sources.CATALOG_FILES) & self.touched:
                    # The map checks need no replay: owner writes and pairs, values, the catalog, structure problems.
                    from . import anchors, owners
                    graph = self.state.get_map()   # the map's index also holds the TS/JS owners (check --static reads it)
                    everything = collector.everything if collector is not None else False
                    key = (self.cfg.root, self.requested_base, everything)
                    if collector is not None and key in collector.static:
                        found = collector.static[key]
                    else:
                        with self.state.timed('map checks'):
                            found = owners.static_findings(self.cfg, graph, anchors.collect(graph), self.runtime.baseline,
                                                          everything=everything, coverage=True, coverage_model=model)
                        self.agreement_map_seconds = found.coverage_seconds
                        self.state.map_subphases.update(found.phase_seconds)
                        if collector is not None:
                            collector.static[key] = found
                    self.structure = found.summary         # the session brief's count of open structure problems
                else:
                    with self.state.timed('map checks'):
                        if collector is None and self.runtime.baseline:
                            inventory = cache.structure_inventory(self.cfg, baseline=self.runtime.baseline, with_expiry=True)
                            if inventory is None:
                                # A cold inventory is source evidence only. Keep the existing selection of verdicts.
                                from . import anchors, owners
                                graph = self.state.get_map()
                                snapshot = owners.static_findings(self.cfg, graph, anchors.collect(graph),
                                                                  self.runtime.baseline)
                                self.structure = snapshot.summary
                                self.state.map_subphases.update(snapshot.phase_seconds)
                                self.changes.extend(line for line in snapshot.lines
                                                    if line.name.startswith(sources.RECORDED_REQUEST))
                            else:
                                inventory, expired = inventory
                                self.changes.extend(sources.request_changes(self.cfg, self.runtime.baseline))
                        if catalog:
                            # Invalid catalog entries are red even when an unchanged run skips the map checks (D4).
                            self.issues.extend(sources.input_findings(self.cfg, self.state.get_map))
            except MapError as error:
                self.map_error = str(error)
                found = None
        # Copies the comments show to take different parameters: one line, old where they took these parameters at
        # the task start, as check --static judges it (`_parameters_then`)
        old = self._parameters_then()
        for issue in self.index.issues:
            if issue.level == 'red' and issue.code == 'parameters':
                self.issues.append(signals.parameters_finding(issue.name, signals.ascii_text(issue.message), issue.step,
                                                              issue.places, old=issue.name in old, detail=issue.detail))
        for error in model.errors:
            place = f'{error["file"]}:{error["line"]}'
            what, step = signals.load_step(error['msg'])
            self._found('input', signals.load_finding_name(place, what), f'load {place}', what, step, places=(place,),
                        files=(error['file'],))
        from .api import removed
        for place in self.state.marked:
            self._found('input', f'marker:{place}', f'marker {place}', *signals.split_step(removed('pytest.mark.rule')),
                        places=(place,), files=(place.rpartition(':')[0],))
        ignored_reasons = [[reason] for reason in dict.fromkeys([*self.grey, *syntax])]
        ignored_reasons.extend([f'{subject}: {reason}' for reason in entry['reasons']]
                               for (subject, function), entry in self.unchecked.items() if function)
        items = [dict(name='uncovered', status='grey', complete=False, changes=[], changed=0, total=0, reasons=reasons)
                 for reasons in ignored_reasons] + items
        fallbacks = self.state.ledger()
        if self.state.ledger_judged and not fallbacks.grey:
            self.ran.add('ledger')          # every entry and handler compared with the map
        from .ledger import LEDGER, extra_lines, section_removed
        for old, findings in ((False, fallbacks.red), (True, fallbacks.before)):
            for finding in findings:
                places = (LEDGER, *re.findall(r'(?<![\w./-])[\w./-]+\.[A-Za-z]\w*:\d+', finding.text))
                key = self._found('ledger', f'ledger:{finding.text}', 'ledger', signals.ascii_text(finding.text),
                                  finding.step or signals.LEDGER_STEP, places=places,
                                  files=(LEDGER, finding.file) if finding.file else (LEDGER,), detail=list(finding.fix))
                self.findings[key]['old'] = old
                if self.state.sentinel_ledger and not old:
                    self.carried.add(key)
        self.changes.extend(extra_lines(fallbacks))
        for name in fallbacks.sections:     # a section 5.0 removed: one red input line, its contents unread
            subject, what, step = section_removed(name)
            self._found('input', f'ledger-section:{name}', subject, what, step, places=(LEDGER,), files=(LEDGER,))
        if self.map_error is not None:
            # The application tests retain their verdict. The one map red carries everything that needed that map.
            if catalog:
                self.issues.extend(sources.catalog(self.cfg).issues)
            what, step = signals.split_step(signals.ascii_text(self.map_error))
            named = what.partition(': ')[0]
            detail = ['the map checks of this change did not run', *self.map_missed]
            cache_path = named in ('.flowguard/cache/map.sqlite', '.flowguard/cache/task.sqlite')
            if cache_path:
                detail.append('not run: same-name and rule-home comparisons, writers agreements (the map cache was unavailable)')
                for refusal in ('; no cache result was accepted', '; no partial build was accepted'):
                    if what.endswith(refusal):
                        what = what.removesuffix(refusal)
                        detail.append(refusal.removeprefix('; '))
                step = step or 'rerun after correction'
            self._found('input', 'session:map checks', 'map checks', what, step or 'correct this error and rerun the tests',
                        places=(named,) if not cache_path and named in self.repository else (), detail=detail)
        for reason in dict.fromkeys(self.grey):
            subject, why = signals._grey(signals.ascii_text(reason))
            if why == 'async/generator anchor is not observed by this synchronous scope':
                matches = [(key, entry) for key, entry in self.unchecked.items()
                           if key[1].rpartition(':')[2] == subject]
                if len(matches) == 1:
                    (label, function), entry = matches[0]
                    self._unchecked(label, [why], function=function, places=entry['places'])
                    continue
            if subject in self.unverified_copies:
                # A copy whose calls gave no JSON input has its own line, which says why: that line takes the group's
                # `no recorded JSON inputs`, and the group's line names the other copies, so no copy is named twice.
                own = unrecorded.get(subject, {}) if why == NO_RECORDED_INPUTS else {}
                for label, function in own.values():
                    self._unchecked(label, [why], function=function)
                if places := tuple(self._place(copy.target) for copy in self.index.named(subject, 'sensor')
                                   if copy.target not in own):
                    self._unchecked(subject, [why], places=places, needs_review=True)
            else:
                self._unchecked_declaration(subject or why, subject, [why])
        report = dict(baseline=self.missing or self.runtime.baseline, baseline_kind=self.baseline_kind,
                      baseline_ahead=self.baseline_ahead,
                      source_changed=self.changed or bool(self.mapped),
                      comparison_requested=self.comparison_requested and not self.state.no_test, items=items,
                      checked_copies=sorted(self.checked_copies),
                      production_legacy=fallbacks.production_legacy,
                      function_tests={target: sorted(tests) for target, tests in self.function_tests.items()},
                      seconds=self.state.tool_seconds + getattr(self.runtime, 'seconds', 0) + time.perf_counter() - timing)
        delivery = self.delivery()
        self.lines, self.ignored = signals.collect([delivery], found)
        from .anchors import COVERAGE_PHASE
        with self.state.timed(COVERAGE_PHASE):
            if found is not None and found.unchecked:
                self._report_agreement_coverage(found, collector)
        if collector is None:
            structure = self.structure['backlog'] if self.structure is not None else inventory or ()
            if self.structure is not None:
                expired = self.structure.get('backlog_expired', ())
            standing = signals.standing_backlog(structure, fallbacks.production_legacy, expired=expired)
            if standing is not None:
                self.lines.append(standing)
        from dataclasses import fields
        from .flow import Event
        names = [field.name for field in fields(Event)]
        self.payload = observation_payload(dict(stamp=self.state.started, baseline=self.runtime.baseline, items=report,
                                  events=[{name: getattr(event, name) for name in names}
                                          for event in self.state.events if type(event) is Event]))
        if collector is not None:
            # `check` reads its batch's report and delivery, and renders the block itself.
            collector.append(report)
            collector.deliveries.append(delivery)
            collector.agreement_seconds += self.state.phase_seconds[COVERAGE_PHASE]
            collector.changed_points.update((target, point['file']) for target, point in self.points.items()
                                            if point.get('changed') and point['kind'] == 'sensor')
            collector.copy_comparisons.extend(self.copy_comparisons)
            collector.ledger_phase_seconds.update(fallbacks.phase_seconds)
        # The reds no failed test carries: a lost observation, a copy, a static finding; the ledger's
        # unless the sentinel test already failed on it.
        self.session_red = [line for line in self.lines if line.kind == 'red' and (line.name, line.function) not in self.carried]
        return any(line.kind == 'red' for line in self.lines)

    def _report_agreement_coverage(self, found, collector):
        from . import signals
        from .cli import _agreement_steps

        # an agreement this run's tests did not reach keeps the one line that says so (`_unreached`), which also names the
        # rules whose home it is (`signals.unchecked_agreements`)
        checked = self.agreement_results | self.partly_ran | {name for name in self.ran if name.startswith('same:')}
        for result in self.state.results.values():
            if result.get('target') and signals.verified_rule_home(result):
                checked.add((f'rule:{result.get("rule")}', result['target']))
        if collector is not None:
            collector.agreement_results.update(checked)
        else:
            self.lines.extend(_agreement_steps(
                self.cfg, signals.unchecked_agreements(found.unchecked, self.lines, checked=checked)))

    def _parameters_then(self):
        """The same names whose copies took the different parameters they take now at this session's baseline
        (`anchors.parameters_then`, as `owners.old_parameters` judges them for check --static): the comments' finding
        of such copies and this session's comparison of them are old there (`report`, `compare_copies`). A copy's file
        this change touches is read at the baseline through the session's map (`owners.Change.old_anchors`), built only
        then; where the map cannot be built (`_map`, whose red line says why) such a copy's facts are not known and its
        group is this change's, as without a baseline. Judged once per session."""
        from . import anchors, owners
        if self.old_parameters is None:
            held = []
            def then(file):
                if not held:
                    graph = self._map()
                    held.append(owners.Change(self.cfg, graph, self.runtime.baseline) if graph is not None else None)
                return held[0].old_anchors(file) if held[0] is not None else ()
            self.old_parameters = anchors.parameters_then(self.index, self.touched,
                                                          then if self.runtime.baseline else None)
        return self.old_parameters

    def delivery(self):
        """What this session gives the block (`signals.delivery`): its own findings, the changed and not compared
        lines, and the functions and files the change touches (a same-name finding where one of its copies' files
        is touched; the static findings add their own)."""
        from . import signals
        issues = [signals.finding(entry['family'], name, entry['subject'], entry['whats'], entry['step'], function=function,
                                  places=entry['places'], files=entry['files'], detail=entry['detail'],
                                  fresh=not entry.get('old'))
                  for (name, function), entry in self.findings.items()]
        issues += self.copies + self.issues
        touched = {target for target, point in self.points.items() if point.get('changed')} | self.edited_functions
        touched |= {part[0] for issue in self.copies if issue.files & self.touched for part in issue.parts}
        unchecked = []
        for (subject, function), entry in self.unchecked.items():
            point = self.points.get(function)
            reasons = entry['reasons']
            if point and not point['changed'] and point['name'] not in self.fresh_copies:
                reasons = [*reasons, signals.UNTOUCHED_COMPARISON]
            review = entry['needs_review'] or bool(point and point['anchor'] and point['name'] in self.unverified_copies)
            line = signals.not_compared(subject, reasons, function=function, places=entry['places'],
                                        needs_review=review, scope=entry['scope'])
            unchecked.append(replace(line, coverage_affected=entry['coverage_affected']))
        return signals.delivery(issues, [*self.changes, *unchecked, *self.unreached], touched_functions=touched,
                                touched_files=self.touched, ran=self.ran)

    def seconds(self):
        """FlowGuard's own time in this session so far: its setup, collection and recording, and its judgement."""
        return self.state.tool_seconds + getattr(self.runtime, 'seconds', 0)

    def block(self, seconds):
        """The end-of-run block with FlowGuard's own seconds, native test facts and the agreement findings."""
        from . import signals
        heading = signals.title(self.lines, baseline=self.missing or self.runtime.baseline, kind=self.baseline_kind,
                                ahead=self.baseline_ahead, seconds=seconds, note=self.note,
                                baseline_context=self.baseline_context)
        return signals.render_block(self.lines, title=heading, files=self.repository, tests_line=self.tests_line)

    def last(self, seconds, *, tests):
        """The payload `cache.save_last` keeps for `show --last` (`signals.last_run`) in the `repo` slot, with pytest's own
        outcome (`session_outcome`, set when the session's verdict is fixed)."""
        from . import anchors, cache, signals
        measured = self.state.phase_seconds
        phases = {'setup': self.state.setup_seconds, 'map': measured['map'], 'map checks': measured['map checks'],
                  'hooks': measured['hooks'], 'recording': self.runtime.seconds,
                  'baseline runs': measured['baseline runs'], 'current runs': measured['current runs'],
                  'verification': measured['verification'], cache.BASELINE_METADATA_PHASE: measured[cache.BASELINE_METADATA_PHASE]}
        if anchors.COVERAGE_PHASE in measured:
            phases['map checks'] = max(0.0, phases['map checks'] - self.agreement_map_seconds)
            phases[anchors.COVERAGE_PHASE] = self.agreement_map_seconds + measured[anchors.COVERAGE_PHASE]
        phases['map checks'] = max(0.0, phases['map checks'] - sum(self.state.map_subphases.values()))
        phases.update(self.state.map_subphases)
        phases['report'] = max(0.0, seconds - sum(phases.values()))
        changed = [point for point in self.points.values() if point.get('changed') and point['kind'] == 'sensor']
        timing = signals.run_timing(phases, jobs={key: self.replay_jobs[key] for key in ('baseline runs', 'current runs')},
                                    changed=len(changed), files=len({point['file'] for point in changed}),
                                    hooked=len(self.hooked_methods), observations=self.runtime.observation_seconds,
                                    map_work={name: self.state.map_work[name] for name in ('parsed', 'linked')})
        return signals.last_run(self.lines, self.ignored, scope=self.state.run_scope, run='pytest', stamp=self.state.started,
                                baseline=self.missing or self.runtime.baseline, kind=self.baseline_kind,
                                title=self.block(seconds).partition('\n')[0], seconds=seconds,
                                compared=[*self.compared, *self.copy_comparisons],
                                pytest=self.state.pytest_outcome, selection=self.state.selection, timing=timing,
                                function_tests={target: sorted(tests) for target, tests in self.function_tests.items()},
                                tests=tests, tests_line=self.tests_line, untested_edits=self.edit_receipt(tests))

    def _found(self, family, name, subject, what, step, *, function='', places=(), files=(), detail=()):
        """Add `what` to the finding (name, function) of this session; returns that key."""
        entry = self.findings.setdefault((name, function), dict(family=family, subject=subject, step=step, places=tuple(places),
                                                                files=set(), whats=[], detail=[]))
        entry['whats'].append(what)
        entry['places'] = tuple(dict.fromkeys((*entry['places'], *places)))
        entry['files'].update(file for file in files if file)
        for line in detail:
            if line not in entry['detail']:
                entry['detail'].append(line)
        if entry['step'] is None:
            entry['step'] = step
        return name, function

    def _unchecked(self, subject, reasons, *, function='', places=(), needs_review=False, scope=False, coverage_affected=False):
        """Add why `subject` (a function when `function`, its id) was not compared; returns its key."""
        entry = self.unchecked.setdefault((subject, function), dict(places=tuple(places), reasons=[], needs_review=False,
                                                                    scope=False, coverage_affected=False))
        entry['reasons'].extend(reason for reason in reasons if reason not in entry['reasons'])
        entry['needs_review'] |= needs_review
        entry['scope'] |= scope
        entry['coverage_affected'] |= coverage_affected
        return subject, function

    def _unchecked_declaration(self, label, identifier, reasons):
        from .anchors import declaration_sites
        model = self.state.model
        if identifier in model.rules or identifier in model.flows:
            places, bindings = declaration_sites(model, identifier, self._declared_at(identifier))
            affected = any(target in self.edited_functions or self.points.get(target, {}).get('changed') for target in bindings)
            self._unchecked(label, reasons, places=places, needs_review=True, coverage_affected=affected)
        else:
            self._unchecked(label, reasons)

    def _unreached(self, point, line):
        """The `not checked in this run` line of an edited agreement no test of this run reached, by its own identity
        (`same:NAME`, or `rule:ID` for a rule's home no flowguard comment names) and function, as
        `anchors.unchecked_agreements` names an agreement the map shows affected."""
        from . import signals
        rules = sorted({rule.id for rule in self.rules.get(point['target'], ())})
        name = f'same:{point["name"]}' if point['anchor'] else f'rule:{rules[0]}'
        selected = bool(signals.pytest_selectors(self.state.selection) or self.state.deselected_tests)
        self.unreached.append(signals.unreached(name, point['target'], point['name'], f'{point["file"]}:{line}', rules,
                                               selected=selected))

    def _unchecked_point(self, point, line, reasons):
        place = f'{point["file"]}:{line}'
        return self._unchecked(f'{point["name"]} ({place})', reasons, function=point['target'], places=(place,))

    def _site(self, target):
        """A function's place as the 4.3 lines spell one: `path:qualified name`."""
        point = self.points.get(target)
        return f'{point["file"]}:{point["qual"]}' if point is not None else target

    def _declared_at(self, identifier):
        model = self.state.model
        declaration = model.rules.get(identifier) or model.flows.get(identifier)
        return f'{model.file_of[identifier]}:{declaration.line}' if declaration is not None and identifier in model.file_of else ''

    def _parsed(self, declaration):
        """The parsed source of a declaration the loader accepted (`loader._validate` parsed it), else None: the loader
        refused it, a source that does not parse among the reasons, which is the red `load FILE:LINE` line (D4), and the
        session judges nothing of it (its items fail on their own)."""
        if _refused(self.state.model, declaration):
            return None
        from .sources import parse
        return parse(declaration.source)

    def _rule_red(self, rule, what, *, place=None, old=False, files=(), detail=()):
        """A red of rule `rule`: an intent rule's own check, or the code at one of its homes (`place`). One line per
        rule (D30: its member is the rule): the rule's own reds first, then the code's, its step from
        `signals.rule_steps` over every red the engine gave it (a row the rule contradicts is the row's red, not the
        code's), every step and the owner's words in its detail. `old`: the rule's line is before, stating its anchor's
        copies that took their different parameters at the task start (`Engine.anchor_errors`); it is touched where the
        change touches the rule's file or one of those copies' `files`."""
        from . import signals
        from .sources import source_text
        model = self.state.model
        where = self._declared_at(rule.id)
        source = self._parsed(rule)
        sites = [self._site(home.target) for home in rule.homes if not hasattr(home, 'scenario')]
        said = what
        found = re.match(r'(?:\S+: )?(\d+ of \d+ (?:cells|rows) disagree); smallest (.+? -> rule .+?)(?: \((row L\d+)\))?$', what)
        if found and place:     # the engine's count of one home: its smallest input first, as the code's red reads
            what = f'{found[2]} at {place} ({found[1]}' + (f', {found[3]})' if found[3] else ')')
        key = self._found('rule', f'rule:{rule.id}', f'rule {rule.id}', what, None,
                          places=tuple(dict.fromkeys(item for item in (where, place, *sites) if item)),
                          files=(model.file_of.get(rule.id, ''), *files))
        entry = self.findings[key]
        entry.setdefault('old', old)
        entry.setdefault('said', []).append(said)
        entry.setdefault('witnesses', []).extend(detail)
        entry.setdefault('at', []).extend([place] if place and place not in entry['at'] else [])
        # where the code disagrees, else every home (a scenario rule: the places its reds name)
        homes = entry['at'] or sites or [rule.id + ' binding']
        entry['whats'].sort(key=lambda text: not text.startswith(('self: ', 'row ', 'conflict ')))
        changed = self.touched if self.baseline_kind == 'task' and sites and not any(
            site.partition(':')[0] in self.touched for site in sites) else ()
        steps = [step.rstrip('; ') for step in signals.rule_steps(rule.id, homes, where, entry['said'], changed_files=changed)]
        entry['step'] = steps[0] if steps else ''
        entry['detail'] = [*steps, *dict.fromkeys(entry['witnesses']), f'{rule.id} source: ' + (source_text(source, self.cfg, self.state.engine.archive)
                                                              if source is not None else rule.source)]
        return key

    def _item_name(self, identifier, kind):
        """The finding name of a declaration's intent item (`_item_red`): `rule:ID` of a rule, else its kind's."""
        if identifier in self.state.model.rules:
            return f'rule:{identifier}'
        return f'{ITEM_KINDS.get(kind, "rule")}:{identifier}'

    def _judged_names(self):
        """Put into `ran` the finding names of the declarations every intent item of which this session judged (none
        unverified, nor its check on the observed calls, nor refused by the loader): `rule:ID` (or `flow:ID`, ...), and
        `source:ID` when every item passed, which no source of its that fails does."""
        verdicts, kinds = {}, {}
        for result in self.state.results.values():
            if result['rule']:
                verdicts.setdefault(result['rule'], []).append(result['verdict'])
                kinds.setdefault(result['rule'], result.get('kind'))
        model = self.state.model
        for identifier, found in verdicts.items():
            declaration = model.rules.get(identifier) or model.flows.get(identifier)
            if 'grey' in found or any(str(reason).startswith(identifier + ': ') for reason in self.grey) \
                    or declaration is not None and _refused(model, declaration):
                continue
            self.ran.add(self._item_name(identifier, kinds[identifier]))
            if all(verdict == 'ok' for verdict in found):
                self.ran.add(f'source:{identifier}')

    def _item_red(self, result):
        """The red of a failed intent item: its rule's or flow's (the item's target its member), already a failed test."""
        from . import signals
        model, identifier = self.state.model, result.get('rule') or ''
        target = result.get('target') or ''
        if identifier in model.rules:
            key = None
            for message in result['red']:
                failure = result.get('contract_failure', {})
                if failure.get('message', '').startswith(str(message).removeprefix(identifier + ' ')):
                    message = failure['message']
                key = self._rule_red(model.rules[identifier], str(message), place=self._site(target) if target else None,
                                     detail=result.get('call_details', ()))
            return key
        kind = ITEM_KINDS.get(result.get('kind'), 'rule')
        step = FLOW_STEP.format(id=identifier) if kind == 'flow' else \
            f'correct the code or {kind} {identifier} at {self._declared_at(identifier)}'
        key = None
        for message in result['red']:
            key = self._found('flow' if kind == 'flow' else 'rule', f'{kind}:{identifier}', f'{kind} {identifier}',
                              signals.ascii_text(message), step, function=target,
                              places=(self._declared_at(identifier),) if self._declared_at(identifier) else ())
        return key

    def _item_before(self, item, result):
        """A cited source that already failed at the baseline (`engine._judged`): before where the change touches the
        file that declares it, never red."""
        from . import signals
        from .health import Issue, LINES_ONLY
        identifier = result.get('rule') or item.partition('::')[2]
        where = self._declared_at(identifier) or item.partition('::')[0]
        reasons = tuple(dict.fromkeys(signals.ascii_text(reason) for reason in result['before']))
        subject = f'source {identifier}'
        self.issues.append(Issue(f'source:{identifier}', LINES_ONLY, subject, f'{subject}: {reasons[0]}', signals.BEFORE_STEP,
                                 files=frozenset({where.partition(':')[0]}), family='source', subject=subject,
                                 parts=(('', where, reasons[0], signals.BEFORE_STEP),), detail=reasons))

    def _place(self, target):
        point = self.points.get(target)
        if point is None:
            return target
        return f"{point['file']}:{getattr(point['anchor'], 'target_line', 0) or getattr(point['node'], 'lineno', 0)}"








def pytest_addoption(parser):
    from .cache import base_commit
    group = parser.getgroup('flowguard')
    group.addoption('--flowguard-base', default=None, type=base_commit, help='Compare with this baseline commit')
    group.addoption('--flowguard-deep', action='store_true', help='Include explicit decision probes and mutation-survival checks')
    group.addoption('--flowguard-complete', action='store_true', help='Require the complete ordinary collection without filters')
    group.addoption('--flowguard-rules', default=None, help='Run these changed rules; other fully collected rules are deferred to the cache')
    group.addoption('--flowguard-record-tests', action='store_true', help='Record the ordinary tests actually selected by check')


COLLECTION_SELECTORS = {'keyword': '-k', 'markexpr': '-m', 'deselect': '--deselect', 'ignore': '--ignore',
                        'ignore_glob': '--ignore-glob', 'lf': '--lf', 'stepwise': '--sw', 'stepwise_skip': '--sw-skip',
                        'collectonly': '--collect-only', 'setuponly': '--setup-only', 'setupplan': '--setup-plan',
                        'flowguard_rules': '--flowguard-rules'}
COLLECTION_OVERRIDES = {'testpaths', 'python_files', 'python_classes', 'python_functions',
                        'norecursedirs', 'collect_imported_tests', 'addopts'}


def _collection_overrides(options):
    return [value for value in options.override_ini or () if value.partition('=')[0].strip() in COLLECTION_OVERRIDES]


def _require_complete_collection(config, state):
    options = config.option
    if (not config.getoption('--flowguard-record-tests') or config.getoption('--flowguard-rules') is not None
            or getattr(config.args_source, 'name', '') == 'ARGS'
            or any(getattr(options, name, None) for name in (*COLLECTION_SELECTORS, 'newfirst'))
            or _collection_overrides(options)
            or state.ordinary_deselected):
        raise pytest.UsageError('complete checks require the full ordinary collection: no paths, filters or collection overrides')


def _selection(state, missing, declared, early, no_test):
    """The reasons this verdict does not cover the repository's complete default pytest selection."""
    from shlex import split
    from .deps import test_roots
    config = state.config
    invocation = config.invocation_params
    paths = [(invocation.dir / arg).resolve() for arg in config.args if '::' not in arg]
    covers = all(any(root.is_relative_to(path) for path in paths)
                 for root in test_roots(state.cfg, config.getini('testpaths')))
    reasons = [arg for arg in config.args if '::' in arg or not covers]
    arguments = [*split(state.addopts_env), *invocation.args]
    options = config._parser.parse_known_args(arguments)
    for name, flag in COLLECTION_SELECTORS.items():
        value = getattr(options, name, None)
        if value is True:
            reasons.append(flag)
        elif isinstance(value, (tuple, list)):
            reasons.extend(f'{flag} {entry}' for entry in value)
        elif value or name == 'flowguard_rules' and value is not None:
            reasons.append(f'{flag} {value}'.rstrip())
    reasons.extend(f'-o {value}' for value in _collection_overrides(options))
    if state.mode and state.mode not in reasons:
        reasons.append(state.mode)
    if state.plugin_deselected and any(arg.startswith('-') for arg in arguments):
        count = len(state.plugin_deselected)
        reasons.append(f'deselected {count} test{"s" if count != 1 else ""}')
    if missing:
        reasons.append(f'selected {len(state.selected)} of {len(declared)} intent items')
    if state.collection_errors:
        reasons.append('collection failed')
    if early:
        reasons.append('ended early')
    if no_test:
        reasons.append(no_test)
    return tuple(reasons)



def pytest_load_initial_conftests(early_config):
    _session(early_config)


def _session(config):
    global _CURRENT
    from .imports import prepare, hold_root
    try:
        nested = (_CURRENT is not None and _CURRENT.main_process == os.getpid()
                  and _CURRENT.main_thread == threading.get_ident())
        claimed = prepare(config.rootpath, host=not nested)
    except ValueError as error:
        raise pytest.UsageError(str(error)) from error
    if not hasattr(config, '_flowguard_intent'):
        state = config._flowguard_intent = Session(config)
        state.owns_host = claimed
        state.owns_root = hold_root(state.cfg.root)
        state.previous_session, _CURRENT = _CURRENT, state
        config.add_cleanup(state.close)
        config.add_cleanup(partial(_internal_error_at_cleanup, state))
    config._flowguard_intent.guard_process_exit(config)
    return config._flowguard_intent


def pytest_configure(config):
    # pytest.mark.rule was removed in 5.0: the name stays registered only so that a test using it gets the removal's
    # red line (`pytest_collection_modifyitems`), not pytest's unknown-marker warning or error
    config.addinivalue_line('markers', 'rule(ID): removed in 5.0; a test marked so is a red line of the FlowGuard block')
    _refuse_distribution(config)
    _session(config)
    if not config.pluginmanager.has_plugin('flowguard-block'):
        config.pluginmanager.register(Block(), 'flowguard-block')


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    """Record the controller's start before collecting any tests. Only its final report can give it a verdict."""
    from .cache import PARTIAL, stamp_start, task_writer
    from ..map.common import LOCK_WAITS
    from ..structure.store import MapCacheError

    config = session.config
    state = config._flowguard_intent
    state.mode = next((COLLECTION_SELECTORS[name] for name in ('collectonly', 'setupplan', 'setuponly')
                       if getattr(config.option, name, False)), '')
    if state.previous_session is not None or _SIGNALS.get() is not None or hasattr(config, 'workerinput'):
        return
    since = len(LOCK_WAITS)
    with state.timed():
        try:
            with task_writer(state.cfg) as con:
                waits = [(state.cfg.rel(path), seconds) for path, seconds in LOCK_WAITS[since:]]
                stamp_start(con, PARTIAL, state.started, 'pytest', waits)
        except MapCacheError as error:
            state.start_error = error


def _refuse_distribution(config):
    """One pytest process judges the whole session; distributed workers are refused before any test runs.

    The session verdicts (a lost observation, a Flow over every test's events, the sentinel's complete
    collection, the ledger) need every test of the run in one process. pytest-xdist runs them in workers,
    and its controller reads a worker's exit status only for an interrupt, so a red found there would end
    as a green run. Its own options, read the way it reads them (`dist` with `tx`, or a worker's
    `workerinput`), are set before any `pytest_configure`."""
    option = config.option
    worker = hasattr(config, 'workerinput')
    distributed = getattr(option, 'dist', 'no') != 'no' and bool(getattr(option, 'tx', None)) and not option.collectonly
    if worker or distributed:
        raise pytest.UsageError(
            'FlowGuard judges a test session in one pytest process: pytest-xdist workers (-n, --dist, --tx) '
            'would end a red found in a worker as a passed run -> run pytest without -n, or with -n 0')


def _intent_path(path, config):
    folder = config._flowguard_intent.cfg.intent
    return (path.suffix == '.py' and not path.name.startswith('_')
            and (path.is_relative_to(folder) or path.parent.resolve().is_relative_to(folder.resolve())))


def _pytest_file(path, session):
    return session.isinitpath(path) or path_matches_patterns(path, session.config.getini('python_files'))


def _pytest_loader(session, path):
    # The model also reads declarations outside the selected pytest paths.
    # Give a file its pytest identity only where pytest can collect that path.
    resolved = path.resolve()
    for initial in sorted(session._initialpaths, key=lambda entry: (len(entry.parts), entry), reverse=True):
        root = initial.resolve()
        if not resolved.is_relative_to(root):
            continue
        selected = initial / resolved.relative_to(root)
        if not _pytest_file(selected, session):
            continue
        for place in (selected, *selected.parents):
            if place == initial:
                return partial(importtestmodule, selected, session.config)
            if session.gethookproxy(place.parent).pytest_ignore_collect(collection_path=place, config=session.config):
                break


def pytest_collect_file(file_path, parent):
    # The ordinary Python collector calls our makemodule hook for matching files.
    if _intent_path(file_path, parent.config) and not _pytest_file(file_path, parent.session):
        return IntentFile.from_parent(parent, path=file_path)


def pytest_pycollect_makemodule(module_path, parent):
    if _intent_path(module_path, parent.config):
        return IntentModule.from_parent(parent, path=module_path)


class IntentFailure(Exception):
    pass


class IntentFile(pytest.File):
    def collect(self):
        state = self.config._flowguard_intent
        model = state.get_model(self.session)
        rel = model.cfg.rel(self.path)
        for nodeid in model.declared_items():
            file, _, name = nodeid.partition('::')
            if file != rel:
                continue
            if name == 'load':
                kind, rid, target = 'load', None, None
            else:
                rid, detail = name.split('[', 1)
                detail = detail[:-1]
                target, _, kind = detail.rpartition(':')
                if not target:
                    kind, target = detail, None
                else:
                    target = next((h.target for h in model.rules[rid].homes if h.short == target), target)
            yield IntentItem.from_parent(self, name=name, kind=kind, rule_id=rid, target=target)


class IntentModule(IntentFile, pytest.Module):
    def _getobj(self):
        model = self.config._flowguard_intent.get_model(self.session)
        loaded = model.test_modules[model.cfg.rel(self.path)]
        if isinstance(loaded, BaseException):
            raise loaded
        return loaded

    def collect(self):
        yield from super().collect()
        model = self.config._flowguard_intent.get_model(self.session)
        if model.test_modules.get(model.cfg.rel(self.path), self) is not None:
            yield from pytest.Module.collect(self)


class IntentItem(pytest.Item):
    def __init__(self, *, kind, rule_id, target, **kwargs):
        super().__init__(**kwargs)
        self.kind, self.rule_id, self.target = kind, rule_id, target

    def runtest(self):
        state = self.config._flowguard_intent
        with state.timed('verification'), state.verification():
            return self.run_verified()

    def run_verified(self):
        if hasattr(self, '_evaluation_error'):
            error, traceback = self._evaluation_error
            raise error.with_traceback(traceback)
        result = self._prepared_result if hasattr(self, '_prepared_result') else self.evaluate_verified()
        state = self.config._flowguard_intent
        state.results[self.nodeid] = dict(result, rule=self.rule_id, target=self.target)
        if result['verdict'] == 'red':
            raise IntentFailure('\n'.join(result['red']))

    def evaluate_verified(self):
        state = self.config._flowguard_intent
        model, engine = state.model, state.engine
        declaration = model.rules.get(self.rule_id) or model.flows.get(self.rule_id)
        if declaration is not None:
            state.prepare_declaration(declaration)
        if self.kind == 'load':
            red = [f"{e['file']}:{e['line']}: {e['msg']}" for e in model.errors if e['file'] == model.cfg.rel(self.path)]
            result = dict(kind='load', verdict='red', red=red, grey=[], info=[])
        elif self.kind == 'flow':
            # Flow items run after every ordinary test and every other intent item, so the session's anchor
            # events and its rules' contracts are complete here: the item itself is red, grey or green.
            state.rule_contracts()
            result = engine.run_flow(model.flows[self.rule_id], state.events, state.anchor_issues)
        else:
            rule = model.rules[self.rule_id]
            if self.kind == 'rules':
                result = engine.run_rules(rule)
            else:
                home = next(h for h in rule.homes if h.target == self.target)
                result = engine.run_live(rule, home) if self.kind == 'live' else engine.run_home(rule, home, self.kind)
        return result

    def repr_failure(self, excinfo):
        return str(excinfo.value) if isinstance(excinfo.value, IntentFailure) else super().repr_failure(excinfo)

    def reportinfo(self):
        state = self.config._flowguard_intent
        model = state.model
        declaration = model.rules.get(self.rule_id) or model.flows.get(self.rule_id)
        return self.path, max(0, declaration.line - 1) if declaration else 0, self.name


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(session, config, items):
    from .calibration import probe_context
    if probe_context(config):
        return  # A private source subtree cannot replace the real collection.
    state = config._flowguard_intent
    # Pytest has already resolved filename and --pyargs selectors, including their invocation directory.
    # Pytest 8.0 stores each resolved argument as a (path, parts) tuple. Later versions give it named fields.
    arguments = (arg if isinstance(arg, tuple) else (arg.path, arg.parts) for arg in session._initial_parts)
    state.node_files = {state.cfg.rel(path) for path, parts in arguments if parts}
    state.marked = [f'{state.cfg.rel(item.path)}:{item.reportinfo()[1] + 1}' for item in items
                    if not isinstance(item, IntentItem) and any(item.iter_markers('rule'))]
    state.collected = {i.nodeid for i in items if isinstance(i, IntentItem)}
    if config.getoption('--flowguard-complete', default=False):
        _require_complete_collection(config, state)
        state.complete_collection = {item.nodeid for item in items}
    only = config.getoption('--flowguard-rules')
    if only is None or state.model is None:
        return
    requested = {name for name in only.split(',') if name}
    keys = {r.decides for name, r in state.model.rules.items() if name in requested}
    requested |= {r.id for r in state.model.rules.values() if r.decides in keys}
    keep, drop = [], []
    for item in items:
        (drop if isinstance(item, IntentItem) and item.rule_id is not None and item.rule_id not in requested else keep).append(item)
    state.deferred = {item.nodeid for item in drop}
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session):
    state = session.config._flowguard_intent
    with state.timed(), state.baseline_metadata_timing():
        _finish_collection(session, state)


@contextmanager
def _uncollected():
    """No cyclic garbage collection while the block runs, and the collector as it was after it: the changed files'
    syntax trees that Observations builds are many objects in no cycle, so collecting while they are built only
    rescans them, and they are freed without it once read."""
    collecting = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if collecting:
            gc.enable()


def _finish_collection(session, state):
    if state.complete_collection is not None and {item.nodeid for item in session.items} != state.complete_collection:
        raise pytest.UsageError('another selection changed the full ordinary collection')
    state.get_model(session)
    with _uncollected():
        state.observations = Observations(state)
    state.engine.call_sites = state.observations.rule_calls
    state.engine.named_test = state.observations._named_test
    state.engine.baseline = state.observations.runtime.baseline
    state.engine.parameters_then = state.observations._parameters_then
    state.source_items = tuple(item for item in session.items if not isinstance(item, IntentItem) and item.name != SENTINEL)
    intent = [item for item in session.items if isinstance(item, IntentItem)]
    # A Flow reads its lower rules' contracts from their items' results, so Flow items run last.
    session.items[:] = [*state.source_items, *(item for item in intent if item.kind != 'flow'),
                       *(item for item in intent if item.kind == 'flow'),
                       *(item for item in session.items if item.name == SENTINEL)]


@cache
def _sentinel_code():
    from .cli import SENTINEL as source
    compiled = compile(source, '<FlowGuard sentinel>', 'exec', dont_inherit=True)
    return next(code for code in compiled.co_consts if isinstance(code, CodeType) and code.co_name == SENTINEL)


def _is_reported_test(item, state):
    """Exclude the generated sentinel from evidence without filtering user tests that share its name or path."""
    if isinstance(item, IntentItem):
        return False
    if item.name != SENTINEL or not isinstance(item, pytest.Function) or not isinstance(item.parent, pytest.Module):
        return True
    from .deps import SENTINEL_FILE
    if item.path not in (item.config.rootpath / SENTINEL_FILE, state.cfg.root / SENTINEL_FILE):
        return True
    code = getattr(item.obj, '__code__', None)
    if not isinstance(code, CodeType):
        return True
    generated = _sentinel_code()
    # Pytest already loaded the function. Compare executable code while permitting layout changes in earlier templates.
    return code.replace(co_filename=generated.co_filename, co_firstlineno=generated.co_firstlineno,
                        co_linetable=generated.co_linetable) != generated


@pytest.hookimpl(tryfirst=True, wrapper=True)
def pytest_runtestloop(session):
    state = session.config._flowguard_intent
    if state.complete_collection is not None and {item.nodeid for item in session.items} != state.complete_collection:
        raise pytest.UsageError('another selection changed the full ordinary collection')
    state.selected = {i.nodeid for i in session.items if isinstance(i, IntentItem)}
    state.ordinary_selected = {i.nodeid for i in session.items if not isinstance(i, IntentItem) and i.name != SENTINEL}
    reported = [item.nodeid for item in session.items if _is_reported_test(item, state)]
    state.selected_tests = set(reported)
    state.ordinary_selection_known = True
    if len(reported) != len(state.selected_tests):
        state.repeated_selection = {node: count for node, count in Counter(reported).items() if count > 1}

    if (hasattr(sys, 'monitoring') and reported and state.previous_session is None and state.observations is not None
            and not state.start_error):
        with state.observations.handler_observation():
            return (yield)
    return (yield)


def pytest_deselected(items):
    from .calibration import probe_context
    if any(probe_context(item.config) for item in items):
        return
    ordinary = {item.nodeid for item in items if not isinstance(item, IntentItem)}
    if _CURRENT is not None and ordinary:
        _CURRENT.ordinary_deselected = True
        _CURRENT.deselected_tests.update(item.nodeid for item in items if _is_reported_test(item, _CURRENT))
        # Pytest's own filters already have a reason in the selection. Only a separate plugin's deselection adds a count.
        caller = sys._getframe(1)
        while caller is not None and caller.f_globals.get('__name__', '').startswith('pluggy.'):
            caller = caller.f_back
        if caller is not None and not caller.f_globals.get('__name__', '').startswith('_pytest.'):
            _CURRENT.plugin_deselected.update(ordinary)


def pytest_keyboard_interrupt(excinfo):
    if _CURRENT is not None and isinstance(excinfo.value, pytest.exit.Exception):
        _CURRENT.early_exit.append(f'the run was ended early by pytest.exit({excinfo.value.msg!r})')


def _native_internal_context(trace):
    """Find the actual pytest phase and item in the hook calls that reached the error."""
    from pluggy import HookCaller
    from traceback import FrameSummary
    from _pytest.main import wrap_session

    session, item, phase = None, None, 'pytest'
    stages = {'pytest_configure': 'configuration', 'pytest_sessionstart': 'session start',
              'pytest_collection': 'collection', 'pytest_runtestloop': 'test run'}
    while True:
        frame = trace.tb_frame
        code = frame.f_code
        if code is wrap_session.__code__:
            session = frame.f_locals['session']
        if code in (HookCaller.__call__.__code__, HookCaller.call_historic.__code__):
            hook = frame.f_locals['self'].name
            phase = stages.get(hook, phase)
            if hook.startswith('pytest_runtest_'):
                arguments = frame.f_locals['kwargs']
                if isinstance(test := arguments.get('item'), pytest.Item):
                    item = test.nodeid
                if isinstance(report := arguments.get('report'), pytest.TestReport):
                    item, phase = report.nodeid, report.when
                if (call := arguments.get('call')) is not None:
                    phase = call.when
                elif hook in ('pytest_runtest_setup', 'pytest_runtest_call', 'pytest_runtest_teardown'):
                    phase = hook.removeprefix('pytest_runtest_')
        if trace.tb_next is None:
            return session, phase, item, FrameSummary(code.co_filename, trace.tb_lineno, code.co_name, lookup_line=False)
        trace = trace.tb_next


def pytest_internalerror(excrepr, excinfo):
    """Keep pytest's original diagnostic and let its native reporter print it."""
    from .runtime import _PRIVATE
    state = _CURRENT
    if state is None or _PRIVATE.get():
        return
    session, phase, item, where = _native_internal_context(excinfo.tb)
    if session is not None and session.config is not state.config:
        return
    own = _flowguard_exception(excinfo, state.cfg.root)
    context = f' in {item}' if item else f' during {phase}'
    label = 'FlowGuard internal error' if own else 'pytest internal error'
    line = internal_error_line(excinfo.value, where=where, root=state.cfg.root, context=context, label=label,
                               detail=tuple(str(excrepr).splitlines()))
    line = replace(line, name='session:pytest internal error')
    state.native_internal = dict(session=session, phase=phase, item=item, own=own, line=line, type=excinfo.typename)


def _missing(state, declared):
    missing = (declared - state.collected) | (declared - state.selected - state.deferred)
    if state.deferred:
        from .cache import task_reader
        with task_reader(state.cfg.cache / 'task.sqlite') as connection:
            cached = {row[0] for row in connection.execute('SELECT item FROM result')} if connection is not None else set()
        missing |= state.deferred - cached
    return sorted(missing)


# flowguard: event SENTINEL_CHECK(config: pytest.Config)
def sentinel(config: pytest.Config):
    state = getattr(config, '_flowguard_intent', None)
    if state is None:
        from .cache import scan, declaration_names
        cfg = load_config(config.rootpath)
        summary = scan(cfg)
        declared, unresolved = declaration_names(cfg, summary)
        incomplete = '; static declaration errors also need correction' if summary['errors'] else ''
        if unresolved:
            incomplete += '; additional scenario bindings are not counted without the plugin: ' + ', '.join(unresolved)
        raise AssertionError(f'FlowGuard plugin not loaded: 0 of {len(declared)} intent items; missing '
                             + ', '.join(declared[:3]) + incomplete + ' -> load -p flowguard.intent.plugin')
    model = state.get_model()
    declared = set(model.declared_items())
    missing = _missing(state, declared)
    state.sentinel = 'failed' if missing else 'ok'
    from .calibration import probe_context
    from . import ledger
    fallbacks = ledger.Result(present=False) if probe_context(config) else state.ledger()
    # The sentinel judges the handlers it lists; a section 5.0 removed is the block's red input line, not counted here.
    from dataclasses import replace
    red = ('\n' + ledger.summary(replace(fallbacks, sections=[])) + ' -> run python -m flowguard ledger check for all '
           'differences and entries to copy\n' + '\n'.join('red: ' + finding.text for finding in fallbacks.red)) if fallbacks.red else ''
    if missing:
        missing_items = set(missing)
        calibration = sorted({binding.anchor.calibrated_by
                              for rid, rule in model.rules.items()
                              if any(f'{model.file_of[rid]}::{item}' in missing_items for item in model.items_of(rule))
                              for binding in rule.homes if getattr(binding, 'anchor', None)
                              and binding.anchor.calibrated_by
                              and not any(state.observations._named_test(test.nodeid, binding.anchor.calibrated_by)
                                          for test in state.source_items)})
        include = state.cfg.rel(state.cfg.intent)
        if calibration:
            include += ' and the calibrated_by tests ' + ', '.join(calibration)
        raise AssertionError(f'only {len(declared) - len(missing)} of {len(declared)} intent items collected or reusable; '
                             f'missing {", ".join(missing[:3])} -> include {include} in the same collection' + red)
    if red:
        # The intent collection is complete; only the ledger fails this sentinel.
        state.sentinel_ledger = True
        pytest.fail(red.lstrip('\n'), pytrace=False)


def _skip_violation(item, call, report):
    policy = item.config._flowguard_intent.cfg.skip_policy
    if (policy == 'forbid' and hasattr(report, 'wasxfail')) or (policy != 'platform' and report.skipped):
        what = ('is marked as expected to fail' if hasattr(report, 'wasxfail') else 'was skipped') if policy == 'forbid' else 'ended skipped'
        reason = report.wasxfail if hasattr(report, 'wasxfail') else _skip_reason(report)
        report.outcome = 'failed'
        guidance = NO_SKIP if policy == 'forbid' else 'this suite allows no skips: a skip hides why the test could not run'
        report.longrepr = f'{item.nodeid} {what} ({reason or "no reason given"}); {guidance}'
        report._flowguard_skip_violation = True
        if hasattr(report, 'wasxfail'):
            del report.wasxfail
        return
    if not report.skipped:
        return
    from _pytest.skipping import evaluate_condition, evaluate_xfail_marks
    if hasattr(report, 'wasxfail') and evaluate_xfail_marks(item) is not None:
        return
    if not hasattr(report, 'wasxfail') and call.when == 'setup':
        for mark in item.iter_markers('skipif'):
            conditions = mark.args or ((mark.kwargs['condition'],) if 'condition' in mark.kwargs else ())
            if not conditions or any(evaluate_condition(item, mark, condition)[0] for condition in conditions):
                return
    error = call.excinfo.value if call.excinfo is not None else None
    hidden = (error.__cause__ or error.__context__) if error is not None else None
    prefix = f'skip raised while handling {type(hidden).__name__}: {hidden}; ' if hidden is not None else 'skip '
    report.outcome = 'failed'
    report.longrepr = prefix + 'not from a skipif or xfail marker; no effective skipif/xfail marker -> fail the test and report the original error'
    report._flowguard_skip_violation = True
    if hasattr(report, 'wasxfail'):
        del report.wasxfail


def _skip_reason(report):
    text = str(report.longrepr[2]) if isinstance(report.longrepr, tuple) else str(report.longrepr)
    return text.removeprefix('Skipped: ')


@contextmanager
def _record_test_reports(state, nodeid):
    """Associate final native reports with one selected item's protocol, including its retry attempts."""
    reports = []
    token = _TEST_REPORT.set((nodeid, reports) if nodeid is not None else None)
    try:
        yield
    finally:
        _TEST_REPORT.reset(token)
        if reports:
            state.test_reports.setdefault(nodeid, []).extend(reports)
            if nodeid in state.repeated_selection:
                state.reported_duplicates[nodeid] += 1


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    state = item.config._flowguard_intent
    from .runtime import _PRIVATE
    if _PRIVATE.get():
        yield
        return
    ordinary = not isinstance(item, IntentItem) and item.name != SENTINEL
    # Setup-plan reports dummy fixtures. Setup-only reports actual fixture phases.
    nodeid = item.nodeid if state.mode != COLLECTION_SELECTORS['setupplan'] and _is_reported_test(item, state) else None
    if state.mode:
        with _record_test_reports(state, nodeid):
            yield
        return
    if isinstance(item, IntentItem):
        # Evaluate before pytest sets up this intent item. A source test replay
        # can then use its own real fixture lifecycle in the same Session.
        from .calibration import session as source_session
        try:
            state.get_model()
            with state.timed('verification'), state.verification(), \
                    source_session(state.runtime, state.source_items, nextitem=item, events=state.events):
                item._prepared_result = item.evaluate_verified()
        except Exception as error:
            item._evaluation_error = error, error.__traceback__
    state.last_test = item.nodeid
    capture = None
    with ExitStack() as scopes:
        with state.timed('hooks'):  # entering the test's observation scopes is FlowGuard's own work
            if nodeid and state.observations is not None and state.observations.reach is not None:
                scopes.enter_context(state.observations.reach.test(nodeid))
            if ordinary and state.observations is not None:
                scopes.enter_context(state.observations.scope(item))
            from .calibration import probe_context
            # Anchor events are always recorded (local events on anchored code only), so
            # show NAME has data after a plain pytest run. A source change keeps the
            # Flows' test-entry filter: no old-code rerun reads the other events (design 6.5). Without
            # one (no Flows, or a Flow that starts in production code) an anchor no Flow reads is sampled.
            if (ordinary and state.model is not None and state.model.anchor_index.entries
                    and not probe_context(item.config)):
                if state.capture_plan is None:
                    from .flow import CapturePlan
                    state.capture_plan = CapturePlan(state.cfg.root)
                capture = scopes.enter_context(state.capture_plan.capture(state.model.anchor_index, item.nodeid,
                                                                           models=state.model.flows.values()))
                if state.observations is not None:
                    # Modules imported during this test add their anchored code to the capture.
                    state.observations.capture = capture
                    scopes.callback(setattr, state.observations, 'capture', None)
        try:
            with _record_test_reports(state, nodeid):
                yield
        finally:
            if capture:
                with state.timed('hooks'):
                    scopes.close()
                    state.events.extend(capture.events)
                    state.anchor_issues.extend(issue for issue in capture.issues if issue not in capture.anchor_issues)
                    state.anchor_source_issues.update(capture.anchor_issues)


@pytest.hookimpl(tryfirst=True)
def pytest_report_teststatus(report, config):
    """A grey intent item is its own outcome, not a pass: U with -q, UNVERIFIED with -v, `N unverified`
    in the summary. The exit status does not change; no warning, skip or xfail is involved."""
    if report.when == 'call' and report.passed and getattr(report, 'flowguard_unverified', False):
        return 'unverified', 'U', 'UNVERIFIED'


def _flowguard_exception(excinfo, root):
    """Recognize an implementation fault from the raw, innermost frame of the reported exception."""
    if excinfo is None or root == _PACKAGE.parent or issubclass(excinfo.type, IntentFailure):
        return False
    trace = excinfo.tb
    while trace.tb_next is not None:
        trace = trace.tb_next
    code = trace.tb_frame.f_code
    # These are deliberate policy failures even if their last frame is in the plugin.
    if code is sentinel.__code__ and excinfo.type is AssertionError:
        return False
    if code.co_qualname == Session.refuse_process_call.__qualname__ + '.<locals>.refused':
        return False
    file = Path(code.co_filename)
    return file.is_absolute() and Path(os.path.realpath(file)).is_relative_to(_PACKAGE)


def _own_subtest_summary(state, report, reports):
    """Pytest 9 can fail an otherwise passed call to summarize its failed subtests."""
    module = sys.modules.get('_pytest.subtests')
    key = getattr(module, 'failed_subtests_key', None)
    count = state.config.stash.get(key, {}).get(getattr(report, 'id', report.nodeid), 0) if key is not None else 0
    if not count:
        return False
    # The count is per node. A retry plugin can reset it before the next attempt,
    # so only the latest failed subtests still represented by pytest contribute.
    executions = (*state.test_reports.get(report.nodeid, ()), *reports)
    failed = [index in execution.get('flowguard_subtest_errors', ()) for execution in executions
              for index, status in enumerate(execution.get('subtests', ())) if status == 'failed']
    return len(failed) >= count and all(failed[-count:])


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_logreport(report):
    was_passed = report.passed
    yield
    if _CURRENT is None:
        return
    from .runtime import _PRIVATE
    if _PRIVATE.get():
        return
    own_error = report.failed and getattr(report, '_flowguard_error', False)
    active = _TEST_REPORT.get()
    if active is None or report.nodeid != active[0]:
        if own_error:
            _CURRENT.flowguard_check_error = True
        return
    _, reports = active
    status = report.outcome
    if hasattr(report, 'wasxfail'):
        status = {'passed': 'xpassed', 'skipped': 'xfailed'}.get(status, status)
    builtin = getattr(sys.modules.get('_pytest.subtests'), 'SubtestReport', ())
    external = getattr(sys.modules.get('pytest_subtests.plugin'), 'SubTestReport', ())
    subtest = isinstance(report, builtin) or isinstance(report, external)
    phases = reports[-1]['phases'] if reports else {}
    # A retry can emit subtests before it logs the next attempt's buffered setup.
    retry_started = subtest and 'teardown' in phases and 'rerun' in phases.values()
    if not reports or retry_started or not subtest and report.when in phases:
        reports.append(dict(phases={}))
    execution = reports[-1]
    if subtest:
        subtests = execution.setdefault('subtests', [])
        if own_error:
            execution.setdefault('flowguard_subtest_errors', []).append(len(subtests))
        subtests.append(status)
    else:
        execution['phases'][report.when] = status
        own_summary = was_passed and report.failed and report.when == 'call' and _own_subtest_summary(_CURRENT, report, reports)
        if own_error or own_summary:
            execution.setdefault('flowguard_errors', []).append(report.when)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    from .runtime import _PRIVATE
    if _PRIVATE.get():
        return
    state = item.config._flowguard_intent
    if isinstance(item, IntentItem) and report.when == 'call' and report.passed:
        report.flowguard_unverified = state.results.get(item.nodeid, {}).get('verdict') == 'grey'
        if report.flowguard_unverified:
            # JUnit XML reads the item's properties at teardown: a grey item is not written as a plain pass.
            item.user_properties.append(('flowguard_outcome', 'unverified'))
    if state.complete_collection is not None and report.when == 'teardown':
        state.completed.add(item.nodeid)
    _skip_violation(item, call, report)
    skip_violation = getattr(report, '_flowguard_skip_violation', False)
    own_error = report.failed and not skip_violation and _flowguard_exception(call.excinfo, state.cfg.root)
    if report.failed:           # as pytest's summary counts them: a failed call is failed, a failed setup or teardown an error
        state.failures['failed' if report.when == 'call' else 'error'] += 1
        if own_error:
            report._flowguard_error = True
    if not report.passed and not isinstance(item, IntentItem) and state.observations is not None:
        state.runtime.outcome(item.nodeid, report.when, report.outcome, call.excinfo)       # what calibration reads
    state.durations[item.nodeid] = state.durations.get(item.nodeid, 0.0) + report.duration
    if item.name == SENTINEL and report.when == 'call':
        state.sentinel = 'ok' if report.passed or state.sentinel_ledger else 'failed'
    if isinstance(item, IntentItem) or item.name == SENTINEL:
        return
    if report.failed or report.skipped or report.when == 'call':
        captured = '\n'.join(str(text) for _, text in getattr(report, 'sections', []))
        if skip_violation:
            kind, reason = 'code', ('unguarded skip' if state.cfg.skip_policy == 'platform' else 'forbidden test outcome')
        elif own_error:
            kind, reason = 'flowguard_error', FLOWGUARD_PYTEST_FAILURE
        else:
            kind, reason = classify(call.when, call.excinfo, state.cfg, text=str(report.longrepr or '') + captured) if report.failed else ('', '')
        state.readings[item.nodeid] = dict(outcome=report.outcome, kind=kind, reason=reason, phase=call.when, seconds=state.durations[item.nodeid])
    elif item.nodeid in state.readings:
        state.readings[item.nodeid]['seconds'] = state.durations[item.nodeid]


def _check_collection_targets(session, ordinary):
    """Group contiguous explicit files only where stock pytest will collect exactly those files.

    Leave pytest's logical arguments and initial-path predicates intact. This changes only the
    native collector's walk through a flat directory of ordinary test modules.
    """
    initial = session._initial_parts
    if pytest.__version__.partition('.')[0] not in {'8', '9'} or len(ordinary) < 2:
        return initial
    config = session.config
    hooks = ('pytest_collection', 'pytest_collectstart', 'pytest_collectreport', 'pytest_collect_file',
             'pytest_collect_directory', 'pytest_ignore_collect', 'pytest_make_collect_report',
             'pytest_pycollect_makemodule', 'pytest_pycollect_makeitem')
    owners = {getattr(impl.function, '__module__', '') or ''
              for hook in hooks for impl in getattr(config.pluginmanager.hook, hook).get_hookimpls()}
    if any(not owner.startswith('_pytest.') and owner != __name__ for owner in owners):
        return initial
    if any(config.getoption(option, False) for option in
           ('pyargs', 'keepduplicates', 'doctestmodules', 'collectonly', 'ignore', 'ignore_glob')):
        return initial
    paths = []
    for argument in initial:
        if isinstance(argument, tuple) and len(argument) == 2:
            path, names = argument
        elif type(argument).__module__ == '_pytest.main' and type(argument).__name__ == 'CollectionArgument':
            path, names = argument.path, argument.parts
            if getattr(argument, 'module_name', None) is not None or getattr(argument, 'parametrization', None) is not None:
                return initial
        else:
            return initial
        if names or not isinstance(path, Path):
            return initial
        paths.append(path)
    if len(set(paths)) != len(paths):
        return initial
    groups = {}
    for index, path in enumerate(paths):
        if path in ordinary:
            groups.setdefault(path.parent, []).append(index)
    replacements, covered = {}, set()
    for directory, indices in groups.items():
        if len(indices) < 2 or indices != list(range(indices[0], indices[-1] + 1)):
            continue
        files = [paths[index] for index in indices]
        if any(path not in files and (path.is_relative_to(directory) or directory.is_relative_to(path)) for path in paths):
            continue
        if directory.resolve() != directory or not _flat_test_directory(directory, files):
            continue
        argument = initial[indices[0]]
        replacements[indices[0]] = (directory, []) if isinstance(argument, tuple) else replace(argument, path=directory)
        covered.update(indices[1:])
    if not covered:
        return initial
    if steps_active():
        print(f'FlowGuard pytest collection paths: {len(initial)} -> {len(initial) - len(covered)}', file=sys.stderr)
    return [replacements.get(index, argument) for index, argument in enumerate(initial) if index not in covered]


def _flat_test_directory(directory, files):
    """Prove the contents and order of a directory before using native directory collection."""
    try:
        with os.scandir(directory) as scan:
            entries = sorted((entry for entry in scan
                              if not (entry.name == '__pycache__' and entry.is_dir(follow_symlinks=False))),
                             key=lambda entry: entry.name)
            return files == [Path(entry.path) for entry in entries] and all(
                entry.is_file(follow_symlinks=False) for entry in entries)
    except OSError:
        # Native collection owns an unreadable directory and reports its original error.
        return False


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    reports = _SIGNALS.get()
    original = None
    if reports is not None and reports.ordinary_targets and isinstance(collector, pytest.Session):
        original = getattr(collector, '_initial_parts', None)
        if original is not None:
            collector._initial_parts = _check_collection_targets(collector, reports.ordinary_targets)
    try:
        outcome = yield
    finally:
        if original is not None:
            collector._initial_parts = original
    report = outcome.get_result()
    if report.passed and isinstance(collector, pytest.Module) and collector.path.name != SENTINEL + '.py':
        collector.config._flowguard_intent.ordinary_files.add(collector.config._flowguard_intent.cfg.rel(collector.path))
    violation = report.skipped
    if violation:
        call = getattr(report, 'call', None)
        error = call.excinfo.value if call is not None and call.excinfo is not None else None
        hidden = (error.__cause__ or error.__context__) if error is not None else None
        cause = f' while handling {type(hidden).__name__}: {hidden}' if hidden is not None else ''
        report.outcome = 'failed'
        policy = collector.config._flowguard_intent.cfg.skip_policy
        if policy != 'platform':
            guidance = NO_SKIP if policy == 'forbid' else 'this suite allows no skips: a skip hides why the tests could not run'
            report.longrepr = f'{report.nodeid} was skipped while it was collected ({_skip_reason(report)}); {guidance}'
        else:
            report.longrepr = (f'{report.nodeid} skipped while collected, not from a skipif or xfail marker; '
                               f'collection skip{cause}: {report.longrepr!s} -> report the missing dependency or original error; do not skip collection')
    if report.failed:
        from .runtime import _PRIVATE
        state = collector.config._flowguard_intent
        state.failures['error'] += 1           # a collection error, as pytest's summary counts it
        call = getattr(report, 'call', None)
        if violation:
            kind, reason = 'code', 'unguarded collection skip'
        elif not _PRIVATE.get() and call is not None and _flowguard_exception(call.excinfo, state.cfg.root):
            report._flowguard_error = True
            kind, reason = 'flowguard_error', FLOWGUARD_PYTEST_FAILURE
        else:
            kind, reason = classify_collection(str(report.longrepr), state.cfg)
        state.readings[report.nodeid] = dict(outcome='failed', kind=kind, reason=reason, phase='collect', seconds=0.0)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_collectreport(report):
    yield
    if _CURRENT is not None and report.failed:
        from .runtime import _PRIVATE
        if not _PRIVATE.get():
            node = report.nodeid or None
            _CURRENT.collection_errors.add(node)
            if getattr(report, '_flowguard_error', False):
                _CURRENT.flowguard_collection_errors.add(node)


def _meta(con, name, value):
    from .cache import put_meta
    put_meta(con, name, _json(value))


def _final(state):
    """The block's time, taken once: FlowGuard's own work in the session up to its last write (`_save_last`, the last
    step of the session's transaction), so the terminal, junit's flowguard::session case and show --last print one
    first line."""
    observed = state.observations
    if observed is not None and observed.text and observed.final is None:
        observed.final = _seconds(state)
        observed.text = observed.block(observed.final)


def _save_last(con, state, tests):
    """The session's lines for `show --last` (`cache.save_last`), when this run prints the block: the last write of
    its transaction, with the block's final time (`_final`)."""
    if state.observations is not None and state.observations.text:
        from .cache import save_last
        _final(state)
        save_last(con, state.observations.last(state.observations.final, tests=tests))


def _save_readings(con, state):
    con.executemany('INSERT OR REPLACE INTO reading VALUES(?,?,?,?,?,?,?)',
                    [(test, r['outcome'], r['kind'], r['reason'], r['phase'], r['seconds'], state.started)
                     for test, r in state.readings.items()])


def _save_ordinary_collection(con, session, state):
    options = session.config.option
    collecting = state.mode == COLLECTION_SELECTORS['collectonly']
    filters = ('keyword', 'markexpr', 'deselect', 'lf', 'stepwise', 'stepwise_skip')
    completed = {pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED}
    if collecting:
        completed.add(pytest.ExitCode.NO_TESTS_COLLECTED)
    if (session.exitstatus not in completed or state.session_errors or state.collection_errors
            or state.early_exit or state.ordinary_deselected or state.mode and not collecting
            or any(getattr(options, name, None) for name in filters) or _collection_overrides(options)
            or any(reading['phase'] == 'collect' for reading in state.readings.values())):
        return
    from .cache import save_test_collection
    files = {file: set() for file in state.ordinary_files - state.node_files}
    selected = (item.nodeid for item in state.source_items) if collecting else state.ordinary_selected
    for test in selected:
        if test.partition('::')[0] in files:
            files[test.partition('::')[0]].add(test)
    files = {file: tests for file, tests in files.items() if collecting or tests <= state.readings.keys()}
    save_test_collection(con, files, state.started)


def _completion_policy(session, state, declared):
    if session.exitstatus != pytest.ExitCode.OK:
        return
    options = session.config.option
    recording = session.config.getoption('--flowguard-record-tests')
    if not recording and (options.collectonly or getattr(options, 'setuponly', False) or getattr(options, 'setupplan', False)):
        return
    strict = state.cfg.skip_policy == 'forbid'
    if not strict and not recording:
        return
    problems = list(state.early_exit) if strict or recording else []
    failed = sorted(test for test, reading in state.readings.items() if reading['outcome'] == 'failed')
    if failed:
        problems.append(f'{len(failed)} test(s) failed ({", ".join(failed[:3])})')
    missing = sorted(_unrun(state))
    if missing:
        problems.append(f'{len(missing)} selected test(s) never ran ({", ".join(missing[:3])})')
    if recording and declared:
        if state.sentinel != 'ok':
            problems.append('the intent sentinel did not execute successfully')
        if state.selected - state.results.keys():
            problems.append('selected intent items never ran')
    if problems:
        reason = '; '.join(problems)
        guidance = NO_SKIP if strict else 'selected tests did not finish; do not report this check as passed'
        print('\nFlowGuard: ' + reason + '; ' + guidance, file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        state.session_errors = problems
        failed = set(missing)
        if state.early_exit and state.last_test in state.ordinary_selected:
            failed.add(state.last_test)
        for test in failed:
            state.readings[test] = dict(outcome='failed', kind='code', reason=reason, phase='run', seconds=state.durations.get(test, 0.0))


@pytest.hookimpl(tryfirst=True)     # the session verdict exists before junitxml writes its file
def pytest_sessionfinish(session, exitstatus):
    """The session's verdict and its transaction; the block prints later, after pytest's summary (`Block`)."""
    state = session.config._flowguard_intent
    state.setup_seconds = max(0.0, state.tool_seconds - sum(state.phase_seconds.values()))
    state.finishing = time.perf_counter()
    with state.timed():
        with state.verification():
            result = finish_verified(session, exitstatus)
        _junit_session(session, state)
    return result


class Block:
    """FlowGuard's block after pytest's own summary (design 4.7, D25).

    The outermost wrapper of `pytest_sessionfinish` (tryfirst): after it yields, the verdict above, junitxml and every
    other implementation and wrapper, the terminal summary and its `N passed` line among them, have finished, so the
    block is the last thing the run prints, with -q, --no-summary, -p no:terminal and after an interrupt alike."""

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_sessionfinish(self, session, exitstatus):
        result = yield
        _display(session.config._flowguard_intent)
        return result


def _display(state):
    """Print the block as the verdict fixed it (`_final`: its time is FlowGuard's own work in the session). A console
    that cannot take it leaves the committed verdict as it is and records why in the observations."""
    observed = state.observations
    text = (observed.text if observed is not None else '') or state.internal_block
    if not text:
        return
    from .differences import display
    reporter = state.config.pluginmanager.get_plugin('terminalreporter')
    if reporter is not None and reporter._tw.width_of_current_line:
        reporter._tw.line()             # never after the progress line of the last test
    try:
        display(text)
    except (OSError, ValueError) as error:
        if state.observations is None or state.observations.payload is None:    # the block of an internal error
            print(f'FlowGuard: the verdict is committed; its block could not be shown: {type(error).__name__}: {error}',
                  file=sys.stderr)
            return
        state.observations.payload['display_unavailable'] = type(error).__name__
        from .cache import task_writer
        from ..structure.store import MapCacheError
        if (state.cfg.cache / 'task.sqlite').is_file():
            try:
                with task_writer(state.cfg) as con:
                    _meta(con, 'runtime_observations', state.observations.payload)
            except MapCacheError as failure:
                print(f'FlowGuard: the verdict is committed; recording that its block could not be shown failed: {failure}',
                      file=sys.stderr)


def _seconds(state):
    """FlowGuard's own time in the session so far, its judgement in `pytest_sessionfinish` included."""
    return state.observations.seconds() + (time.perf_counter() - state.finishing if state.finishing is not None else 0)


def _junit_session(session, state):
    """A red that only the session decides is a failed `flowguard::session` testcase in JUnit XML.

    The XML otherwise counts the ordinary tests alone, so a lost observation or a ledger red that exits
    1 would read `failures="0"`. Only the junitxml plugin receives these reports, the same way it
    receives every test's; the terminal counts and the cache do not change."""
    from _pytest.junitxml import xml_key
    xml = session.config.stash.get(xml_key, None)
    if xml is None or not state.session_red:
        return
    text = '\n'.join(dict.fromkeys(state.session_red))
    for when, outcome, longrepr in (('call', 'failed', text), ('teardown', 'passed', None)):
        xml.pytest_runtest_logreport(pytest.TestReport('flowguard::session', ('flowguard', None, 'session'),
                                                       {}, outcome, longrepr, when))


def finish_verified(session, exitstatus):
    """The session's verdict and its records; then the block's text with its final time (`_final`, already taken where
    the transaction kept the run for show --last), whose lines junit's flowguard::session case carries.

    FlowGuard's own error anywhere in this verdict never replaces pytest's outcome (R85): the owner allowed this one
    broad handler (R106, their pick of option 1A), and only here. The run gives pytest's own summary as usual, then the
    block with one line, `red: session: FlowGuard internal error: KeyError: 'app/x.py' (flowguard/intent/owners.py:1342
    stated_now)`, exits non-zero, and keeps the whole traceback for show --last (`_internal_error`). Every other error
    of FlowGuard keeps its own route."""
    state = session.config._flowguard_intent
    try:
        _verify(session, exitstatus)
        _final(state)
        observed = state.observations
        if observed is not None and observed.session_red:
            state.session_red.extend(observed.text.splitlines() or ['red: ' + line.text for line in observed.session_red])
        state.native_internal = None
    except Exception as error:      # R106: FlowGuard's own error, reported with its text after pytest's summary
        state.selection += ('FlowGuard internal error',)
        _internal_error(session, state, error)
    _append_pytest_batch(state)


def _append_pytest_batch(state):
    collector = _SIGNALS.get()
    if collector is not None and state.previous_session is None and state.pytest_outcome is not None:
        batch = state.pytest_batch()
        collector.pytest_batches.append(batch)
        if state.selected_tests and state.observations is not None:
            collector.edit_batches.append(state.observations.edit_receipt(batch.tests))


_PACKAGE = Path(__file__).resolve().parents[1]      # FlowGuard's own code, which an internal error's line names


def internal_error_line(error, *, where=None, root=None, context='', label='FlowGuard internal error', detail=None):
    """The red line of FlowGuard's own error at session finish (R106): `session: FlowGuard internal error: TYPE: TEXT
    (FILE:LINE FUNCTION)`, the place the innermost frame of FlowGuard's own code (else the innermost frame), and the
    whole traceback as its detail, which show --last prints."""
    import traceback
    from .signals import Line
    from ..structure.store import MapCacheError
    reported = error
    if where is None:
        reported = error.__cause__ if isinstance(error, MapCacheError) and error.__cause__ is not None else error
        frames = traceback.extract_tb(reported.__traceback__)
        own = [frame for frame in frames if Path(frame.filename).resolve().is_relative_to(_PACKAGE)]
        where = (own or frames)[-1]
    path = Path(where.filename).resolve()
    file = where.filename
    if path.is_relative_to(_PACKAGE):
        file = path.relative_to(_PACKAGE.parent).as_posix()
    elif root is not None and path.is_relative_to(root):
        file = path.relative_to(root).as_posix()
    text = f'session: {label}{context}: {type(reported).__name__}: {reported} ({file}:{where.lineno} {where.name})'
    if detail is None:
        detail = tuple(''.join(traceback.format_exception(type(error), error, error.__traceback__)).rstrip().splitlines())
    return Line('red', 'session:internal error', '', text, '', (), detail)


def _bare_error_verdict(state, lines, batch, note, tests_line):
    """Make a verdict from the evidence that exists even if verification never ran."""
    from . import signals
    heading = signals.title(lines, baseline=None, kind='HEAD', seconds=state.tool_seconds, note=note)
    state.internal_block = signals.render_block(lines, title=heading, tests_line=tests_line)
    return signals.last_run(lines, 0, scope=state.run_scope, run='pytest', stamp=state.started, baseline=None,
                            kind='HEAD', title=heading, seconds=state.tool_seconds, pytest=state.pytest_outcome,
                            selection=state.selection, tests=batch.tests, tests_line=tests_line)


def _native_error_lines(state, native):
    """Keep the diagnostic beside pytest's outcome and return its FlowGuard finding, if any."""
    own, line = native['own'], native['line']
    diagnostic = dict(phase=native['phase'], item=native['item'], origin='flowguard' if own else 'pytest')
    if own:
        state.flowguard_check_error = True
        collector = _SIGNALS.get()
        if collector is not None and state.previous_session is None:
            # Two failed batches have two native findings even if they have the same cause.
            line = replace(line, name=f'{line.name}:{len(collector.pytest_batches)}')
    else:
        diagnostic.update(text=line.text.removeprefix('session: '), detail=line.detail)
    state.pytest_outcome['internal_error'] = diagnostic
    return [line] if own else []


def _native_error_payload(state, session, native):
    """Publish the unfinished native run when there are no observations to verify."""
    from . import signals
    session = session if session is not None else native['session']
    state.selection = (_selection(state, (), (), True, '') if state.ordinary_selection_known else ('ended early',))
    state.pytest_outcome = (session_outcome(session, state) if session is not None else
                            dict(exit=int(pytest.ExitCode.INTERNAL_ERROR), failed=state.failures['failed'],
                                 errors=state.failures['error'], stopped=''))
    lines = _native_error_lines(state, native)
    state.session_red.extend('red: ' + line.text for line in lines)
    batch = state.pytest_batch()
    note, tests_line = signals.pytest_test_report((batch,))
    collector = _SIGNALS.get()
    if collector is not None and state.previous_session is None:
        collector.deliveries.append(signals.delivery([], lines))
        return
    return _bare_error_verdict(state, lines, batch, note, tests_line)


def _internal_error_at_cleanup(state):
    """pytest configuration and startup can fail before pytest calls session finish."""
    if state.native_internal is not None:
        _internal_error(None, state)
        _append_pytest_batch(state)
        _display(state)


def _verdict_error_payload(session, state, error, native):
    """What the session gives when FlowGuard's own verdict failed (`finish_verified`, R106): the block, its lines so far
    and the internal error's red line after pytest's own summary (`Block`), a non-zero exit (a run never passes because
    FlowGuard broke), junit's flowguard::session case, and show --last with the whole traceback."""
    from . import signals
    line = internal_error_line(error)
    flowguard_red = native is None and session.exitstatus == pytest.ExitCode.OK
    if flowguard_red:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    state.pytest_outcome = session_outcome(session, state)
    if flowguard_red:
        state.pytest_outcome['flowguard_red'] = True
    lines = _native_error_lines(state, native) if native is not None else []
    lines.append(line)
    batch = state.pytest_batch()
    note, tests_line = signals.pytest_test_report((batch,))
    observed = state.observations
    if observed is not None:
        observed.lines = [*observed.lines, *(found for found in lines if found not in observed.lines)]
        observed.note = observed.note or note
        observed.tests_line = tests_line
        observed.final = _seconds(state)
        observed.text = observed.block(observed.final)
        payload = observed.last(observed.final, tests=batch.tests)
    else:       # the session ended before it could compare anything (its collection did not finish)
        payload = _bare_error_verdict(state, lines, batch, note, tests_line)
    collector = _SIGNALS.get()
    if collector is not None and state.previous_session is None:
        collector.deliveries.append(signals.delivery([], lines))
        if observed is not None:
            observed.text = ''
        else:
            state.internal_block = ''
    # the reds the verdict had found before it failed, then its own error
    state.session_red.extend(['red: ' + found.text for found in (observed.session_red if observed is not None else ())]
                             + ['red: ' + found.text for found in lines])
    return payload


def _internal_error(session, state, error=None):
    """Keep the internal-error verdict once and report any refusal from the task cache."""
    from .cache import save_last, task_writer
    from ..structure.store import MapCacheError
    native = state.native_internal
    state.native_internal = None
    if error is not None:
        payload = _verdict_error_payload(session, state, error, native)
        error_type = type(error).__name__
    else:
        payload = _native_error_payload(state, session, native)
        if payload is None:     # an enclosing check owns the verdict
            return
        error_type = native['type']
    try:
        with task_writer(state.cfg) as con:
            if native is not None:
                _save_readings(con, state)
            save_last(con, payload)
    except MapCacheError as failure:
        print(f'FlowGuard: show --last could not keep the internal error ({error_type}): {failure}',
              file=sys.stderr)


def _refused(model, declaration):
    """Whether the loader refused `declaration` at its own line (`loader._validate`: its source does not parse, a field
    or a rule it names does not fit, ...): its load line is red, and no session check or record judges it."""
    return any(error['file'] == model.file_of[declaration.id] and error['line'] == declaration.line for error in model.errors)


def session_outcome(session, state):
    """pytest's own outcome of the session, which `show --last` prints beside FlowGuard's lines of it (the block's
    `0 red` counts agreements, not tests): its exit status as the session ends, the failed and error reports as its
    summary counts them, and how it stopped before its selected tests had run, '' when it did not: `interrupted`,
    the early end FlowGuard recorded (`pytest.exit`, a refused process exit), or pytest's `-x`/`--maxfail` stop."""
    stopped = list(state.early_exit)
    if int(session.exitstatus) == pytest.ExitCode.INTERRUPTED and not stopped:
        stopped.append('interrupted')
    if session.shouldfail:
        maxfail = session.config.option.maxfail
        stopped.append('stopped early (-x)' if maxfail == 1 else f'stopped early (--maxfail={maxfail})' if maxfail
                       else f'stopped early ({session.shouldfail})')
    elif session.shouldstop:
        stopped.append(f'stopped early ({session.shouldstop})')
    outcome = dict(exit=int(session.exitstatus), failed=state.failures['failed'], errors=state.failures['error'],
                   stopped='; '.join(stopped))
    return dict(outcome, mode=state.mode) if state.mode else outcome


def _unrun(state):
    """The selected ordinary tests of the session without a reading: those that never ran (-x, --maxfail, an interrupt,
    pytest.exit, an internal error). `_completion_policy` names them, and `ended_early` counts them, before the policy
    records them as failed: after it, only `ended_early`'s judgement says that the run did not finish."""
    return state.ordinary_selected - state.readings.keys()


def ended_early(session, exitstatus, unrun):
    """Whether pytest stopped before finishing, as opposed to deliberately only collecting or setting up."""
    options = session.config.option
    if options.collectonly or getattr(options, 'setuponly', False) or getattr(options, 'setupplan', False):
        return False
    return bool(unrun or exitstatus in (pytest.ExitCode.INTERRUPTED, pytest.ExitCode.INTERNAL_ERROR))


def _verify(session, exitstatus):
    state = session.config._flowguard_intent
    native, observed = state.native_internal, state.observations
    if native is not None and observed is None:
        _internal_error(session, state)
        return
    from .calibration import probe_context
    if probe_context(session.config):
        declared = set(state.model.declared_items()) if state.model is not None else set()
        _completion_policy(session, state, declared)
        return  # Unselected intent is not part of this ordinary-test probe.
    model = state.get_model()
    with state.timed('verification'), state.baseline_metadata_timing():
        from . import cache, signals
        from ..structure.store import MapCacheError
        declared = set(model.declared_items())
        ended, unrun = exitstatus, len(_unrun(state))     # as pytest ended the session; before the completion policy runs
        no_test = (f'no test ran (pytest exit {int(ended)})'
                   if ended in (pytest.ExitCode.USAGE_ERROR, pytest.ExitCode.NO_TESTS_COLLECTED) else '')
        state.no_test = bool(no_test or state.mode)
        if state.complete_collection is not None:
            unfinished = state.complete_collection - state.completed
            if unfinished:
                state.session_errors.append('complete collection did not finish: ' + ', '.join(sorted(unfinished)[:3]))
                if native is None:
                    session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if native is None:
            _completion_policy(session, state, declared)
        if not state.no_test:
            state.rule_contracts()
        error = observed.baseline_error if observed is not None else None
        cache_refused = isinstance(error, MapCacheError) and error.path.name == 'task.sqlite'
        # Judge the stop before using the final exit and per-item evidence to describe it in the block.
        early = native is not None or not no_test and ended_early(session, ended, unrun)
        if not cache_refused:
            missing = _missing(state, declared)
            # A native stop can leave an uncovered selection even when the legacy reading has no distinct node left.
            stopped = not state.no_test and (session.shouldfail or session.shouldstop) and (
                not state.selected_tests <= state.test_reports.keys() or any(
                    state.reported_duplicates[node] < count for node, count in state.repeated_selection.items()))
            early = bool(early or state.early_exit or stopped)
            state.selection = _selection(state, missing, declared, early, no_test)
        elif native is not None:
            state.selection = ('ended early',)
        flowguard_red = False
        reach = observed.confirmed_reach() if observed is not None else None
        reported_red = observed is not None and observed.report(finished=not early)
        if native is None and reported_red and not no_test:
            flowguard_red = ended == pytest.ExitCode.OK and not unrun and not state.session_errors
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        state.session_red[:0] = state.session_errors
        exitstatus = session.exitstatus
        state.pytest_outcome = session_outcome(session, state)
        if flowguard_red:
            state.pytest_outcome['flowguard_red'] = True
        collector = _SIGNALS.get()
        if native is not None:
            lines = _native_error_lines(state, native)
            observed.lines.extend(lines)
            observed.session_red.extend(lines)
            if collector is not None and state.previous_session is None and lines:
                collector.deliveries.append(signals.delivery([], lines))
        tests = None
        if observed is not None:
            if collector is None:
                batch = state.pytest_batch(early=early)
                tests = batch.tests
                note, observed.tests_line = signals.pytest_test_report((batch,))
                observed.note = no_test or note
                observed.text = observed.block(observed.seconds())
            if cache_refused:
                return                          # This is the cache that already refused the session.
        attempt = dict(declared=len(declared), collected=len(state.collected), selected=len(state.selected),
                       deferred=len(state.deferred), missing=missing, sentinel=state.sentinel, exit=int(exitstatus),
                       errors=state.session_errors, stamp=state.started, deep=model.deep,
                       unverified=sorted(item for item, result in state.results.items() if result.get('verdict') == 'grey'))
        if state.complete_collection is not None:
            attempt['complete_collection'] = dict(collected_nodeids=sorted(state.complete_collection),
                                                   completed_nodeids=sorted(state.completed))
        map_error = observed is not None and observed.map_error is not None
        needs_map = declared or (observed is not None and observed.records)
        mapping = state.get_map() if needs_map and not map_error else state.map
        available_cache = any((state.cfg.cache / name).is_file() for name in ('map.sqlite', 'task.sqlite'))
        if not (available_cache or state.events or map_error or mapping is not None):
            return
        complete = (native is None and not state.no_test and mapping is not None and not missing
                    and state.sentinel == 'ok' and not state.session_errors)
        records = {}
        if complete:
            from .deps import Now, record
            fresh = {result['rule'] for result in state.results.values() if result['rule'] is not None}
            now, found = Now(state.cfg, mapping), {}    # one session's digests for every result
            now.archive = state.engine.archive
            for rid in fresh:
                declaration = model.rules.get(rid) or model.flows.get(rid)
                if _refused(model, declaration):
                    continue
                records[rid] = record(state.cfg, model, declaration,
                                      [r for r in state.results.values() if r['rule'] == rid], mapping, now, found)
        if mapping is not None and observed is not None and observed.structure is not None:
            with mapping.con:
                cache.save_structure(mapping.con, observed.structure)
    try:
        with ExitStack() as transaction:
            with state.timed('verification'):
                con = transaction.enter_context(cache.task_writer(state.cfg))
                _meta(con, 'intent_attempt', attempt)
                if (reach and not state.selection and not early and not state.session_errors
                        and not state.no_test and not state.deselected_tests
                        and signals.complete_pytest_observation(tests or state.test_evidence())):
                    _meta(con, 'python_handler_reach', reach)
                if not state.no_test and observed is not None and observed.payload is not None:
                    _meta(con, 'runtime_observations', observed.payload)
                if complete:
                    _meta(con, 'intent_collection', attempt)
                    # A complete collection's results are all the current intent results there are.
                    con.executemany('DELETE FROM result WHERE item=?', [(item,) for (item,) in con.execute('SELECT item FROM result').fetchall()
                                                                        if item not in declared])
                    for item, result in state.results.items():
                        con.execute('INSERT OR REPLACE INTO result VALUES(?,?,?,?,?)',
                                    (item, result['rule'], result['verdict'], _json(result), state.started))
                    cache.save_dependencies(con, records)
                _save_readings(con, state)
                _save_ordinary_collection(con, session, state)
            # Finish timing verification before saving the last run in this transaction.
            _save_last(con, state, tests)
    except MapCacheError as error:
        if not (map_error and error.__cause__ is not None and str(error.__cause__) in observed.map_error):
            raise
        # The same storage failure also prevented saving this verdict. Keep the red already shown.
        print(f'FlowGuard: show --last could not keep the map failure: {error}', file=sys.stderr)
