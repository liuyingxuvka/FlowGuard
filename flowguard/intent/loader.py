"""Read declarations once; report rejected intent as a failing pytest collection item."""
from __future__ import annotations

import ast
from enum import Enum
import importlib.util
from pathlib import Path
import sys
import traceback

from . import api
from .api import REMOVED, IntentError, Rule, is_retired_message, removed, retired_rule_arguments
from .flow import Read, Relation, _UNSET
from .config import intent_files, load_config, setup_path
from .imports import prepare, source_spec
from .sources import parse as parse_source
from ..map.common import read_source, sha256_bytes


LITERAL_CALLS = {'D', 'Decimal', 'date', 'datetime', 'timedelta', 'Refused'}


def api_aliases(tree):
    """Resolve spellings of the one SDK API, including ordinary Python import aliases."""
    aliases = {}
    modules = {'flowguard.intent', 'flowguard.intent.api'}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in modules:
            for name in node.names:
                if name.name == '*':
                    exports = api.__all__ if node.module == 'flowguard.intent.api' else (
                        'rule', 'row', 'flow', 'Node', 'Read', 'Relation', 'D', 'Refused')
                    aliases.update({key: key for key in exports})
                else:
                    aliases[name.asname or name.name] = name.name
        elif isinstance(node, ast.ImportFrom) and node.module == 'flowguard':
            for name in node.names:
                if name.name == 'intent':
                    aliases[name.asname or name.name] = '@module'
        elif isinstance(node, ast.Import):
            for name in node.names:
                if name.name in modules:
                    aliases[name.asname or name.name] = '@module'
    for node in tree.body:
        if isinstance(node, ast.Assign):
            name = api_call_name(node.value, aliases, function=True)
            if name:
                aliases.update({target.id: name for target in node.targets if isinstance(target, ast.Name)})
    return aliases


def api_call_name(node, aliases, *, function=False):
    expression = node if function else node.func
    if isinstance(expression, ast.Name):
        return aliases.get(expression.id, '')
    if isinstance(expression, ast.Attribute):
        if aliases.get(ast.unparse(expression.value)) == '@module':
            return expression.attr
    return ''


# flowguard: same ROW_LITERAL(node: expression) -> allowed: bool calibrated_by=tests/test_anchor_self_rules.py::test_expression_anchor_case[direct-1]
def is_literal(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (int, float, str, bool, type(None)))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return isinstance(node.operand, ast.Constant) and type(node.operand.value) in (int, float)
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(is_literal(value) for value in node.elts)
    if isinstance(node, ast.Call):
        name = node.func.id if isinstance(node.func, ast.Name) else ''
        args = node.args[1:] if name == 'Refused' and node.args and isinstance(node.args[0], ast.Name) else node.args
        return name in LITERAL_CALLS and all(is_literal(value) for value in args) and all(key.arg and is_literal(key.value) for key in node.keywords)
    return isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)


# flowguard: same ROW_PROBLEMS(tree: source, rel: path) -> problems: list[dict] calibrated_by=tests/test_anchor_self_rules.py::test_program_anchor_case[direct-1]
def literal_problems(tree: ast.AST, rel: str) -> list[dict]:
    problems = []
    aliases = api_aliases(tree)
    rule_names = {function.name for function in tree.body
                  if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and any(isinstance(d, ast.Call) and api_call_name(d, aliases) == 'rule'
                          for d in function.decorator_list)}
    rebuild = 'call adapters were removed; rebuild the original test using source anchors and Flow relations'
    problems.extend(dict(file=rel, line=line, msg=removed(name)) for line, name in _removed_names(tree, aliases))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in {'flowguard.intent', 'flowguard.intent.api'}:
            if any(name.name == 'Home' for name in node.names):
                problems.append(dict(file=rel, line=node.lineno, msg='Home ' + rebuild))
        if (isinstance(node, ast.Attribute) and node.attr == 'home'
                and isinstance(node.value, ast.Name) and node.value.id in rule_names):
            problems.append(dict(file=rel, line=node.lineno, msg='Rule.home() ' + rebuild))
        if not isinstance(node, ast.Call) or api_call_name(node, aliases) != 'row':
            continue
        for key in node.keywords:
            valid = (isinstance(key.value, ast.Constant) and isinstance(key.value.value, (str, type(None)))) if key.arg in {'why', 'retired'} else is_literal(key.value)
            if key.arg is None or not valid:
                problems.append(dict(file=rel, line=node.lineno, msg=f'row {key.arg or "**mapping"} must be a literal'))
    return problems


def _retired_rule_call(call):
    """Read explicit argument positions and literal expansions without evaluating a declaration."""
    arguments = list(call.args)
    positional_count = 0
    while arguments:
        argument = arguments.pop()
        if not isinstance(argument, ast.Starred):
            positional_count += 1
        elif isinstance(argument.value, (ast.List, ast.Tuple)):
            arguments.extend(argument.value.elts)

    names = {keyword.arg for keyword in call.keywords if keyword.arg is not None}
    mappings = [keyword.value for keyword in call.keywords
                if keyword.arg is None and isinstance(keyword.value, ast.Dict)]
    while mappings:
        mapping = mappings.pop()
        for key, value in zip(mapping.keys, mapping.values):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                names.add(key.value)
            elif key is None and isinstance(value, ast.Dict):
                mappings.append(value)
    return retired_rule_arguments(positional_count, names)


def sdk_statement_aliases(tree):
    """SDK names each top-level statement can resolve before its own assignments."""
    from ..structure.query import bindings

    aliases = {}
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    supported = {'@module', *api.__all__}
    for statement in tree.body:
        yield statement, aliases
        value = statement.value if isinstance(statement, (ast.Expr, ast.Assign, ast.AnnAssign)) else None
        introduced = {}
        if isinstance(statement, definitions):
            shadowed = {statement.name}
        elif isinstance(statement, ast.AnnAssign) and value is None:
            shadowed = set()
        else:
            shadowed = bindings(statement)
        if isinstance(statement, ast.Import) or isinstance(statement, ast.ImportFrom) and not statement.level:
            imports = api_aliases(ast.Module(body=[statement], type_ignores=[]))
            introduced.update((name, kind) for name, kind in imports.items() if kind in supported)
            if isinstance(statement, ast.ImportFrom) and statement.module == 'flowguard.intent':
                introduced.update((alias.asname or alias.name, '@module') for alias in statement.names
                                  if alias.name == 'api')
        else:
            kind = api_call_name(value, aliases, function=True)
            if kind in supported:
                targets = statement.targets if isinstance(statement, ast.Assign) else (
                    (statement.target,) if isinstance(statement, ast.AnnAssign) else ())
                introduced.update((target.id, kind) for target in targets if isinstance(target, ast.Name))
        # Other writes, including conditional assignments and wildcard imports, cannot prove the SDK name.
        aliases = {name: kind for name, kind in aliases.items()
                   if name.partition('.')[0] not in shadowed and '*' not in shadowed}
        aliases.update(introduced)


def _direct_retirements(tree):
    """Resolve obsolete SDK calls at module statements and decorators as their names are bound."""
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    for statement, aliases in sdk_statement_aliases(tree):
        value = statement.value if isinstance(statement, (ast.Expr, ast.Assign, ast.AnnAssign)) else None
        expressions = statement.decorator_list if isinstance(statement, definitions) else (value,)
        for expression in expressions:
            call = isinstance(expression, ast.Call)
            target = expression.func if call else expression
            name = api_call_name(target, aliases, function=True)
            if name == 'states' and isinstance(target, ast.Attribute):
                yield target.lineno, target.col_offset, name
            elif name == 'rule' and call:
                for label in _retired_rule_call(expression):
                    yield expression.lineno, expression.col_offset, label


def _removed_names(tree, aliases):
    """(line, name) of each use of a retired intent API (`api.REMOVED`), read from the file's AST before it runs:
    a removed name imported from the SDK or read from its module (`fg.precedes`), `flow(..., transitions=...)`, and
    after `from flowguard.intent import *` a removed name the file reads without defining it."""
    modules = {'flowguard.intent', 'flowguard.intent.api'}
    nodes = list(ast.walk(tree))
    star = any(isinstance(node, ast.ImportFrom) and node.module in modules and any(a.name == '*' for a in node.names)
               for node in nodes)
    if star:
        from ..structure.extract import own_nodes

        def bound_names(scope):
            return {name for node in scope for name in (
                [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                else [a.asname or a.name.partition('.')[0] for a in node.names if a.name != '*']
                if isinstance(node, (ast.Import, ast.ImportFrom))
                else [node.id] if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
                else [node.arg] if isinstance(node, ast.arg) else [])}

        # A parameter of another function cannot shadow a use in the module's own body.
        module_nodes = set(own_nodes(tree.body))
        module_bound = bound_names(module_nodes)
        bound = bound_names(nodes)
    found = list(_direct_retirements(tree)) if aliases else []
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, 'level', 0):
            module = getattr(node, 'module', None)
            if module == 'flowguard.intent.flow_paths':
                found.append((node.lineno, node.col_offset, module))
            else:
                for alias in node.names:
                    path = f'{module}.{alias.name}' if module else alias.name
                    if path in REMOVED and path.startswith('flowguard.intent.'):
                        found.append((alias.lineno, alias.col_offset, path))
        if isinstance(node, ast.ImportFrom) and node.module in modules:
            found.extend((a.lineno, a.col_offset, a.name) for a in node.names if a.name in REMOVED)
        elif (isinstance(node, ast.Attribute) and node.attr != 'states' and node.attr in REMOVED
              and aliases.get(ast.unparse(node.value)) == '@module'):
            found.append((node.lineno, node.col_offset, node.attr))
        elif (isinstance(node, ast.Name) and star and node.id in REMOVED and isinstance(node.ctx, ast.Load)
              and node.id not in (module_bound if node in module_nodes else bound)):
            found.append((node.lineno, node.col_offset, node.id))
        elif (isinstance(node, ast.Call) and api_call_name(node, aliases) == 'flow'
              and any(key.arg == 'transitions' for key in node.keywords)):
            found.append((node.lineno, node.col_offset, 'flow(transitions=)'))
    return [(line, name) for line, _, name in sorted(found)]


def item_names(identifier, homes=(), kind='rule'):
    """The one pytest item naming scheme, also used by static failure diagnostics."""
    if kind != 'rule':
        return [f'{identifier}[{kind}]']
    return ([f'{identifier}[rules]']
            + [f'{identifier}[{target.replace(":", ".")}:{part}]' for target in homes for part in ('rows', 'cells')])


def _refused(model, declaration):
    """A declaration refused at its own line has a load red. Neither test runner should try to judge it."""
    return any(error['file'] == model.file_of[declaration.id] and error['line'] == declaration.line for error in model.errors)


def refused_decisions(model):
    """A decision needs all its predicates, even when the rejected one has no home of its own."""
    if not model.errors:
        return set()
    return {rule.decides for rule in model.rules.values() if _refused(model, rule)}


class Model:
    def __init__(self, cfg):
        self.cfg = cfg
        self.rules, self.flows = {}, {}
        self.anchor_index = None
        self.map_seconds = 0.0          # the build that loads the anchors, if this model needed one
        self.map_work = {}
        # the text of the error that stopped the map build this load needed for its rules' flowguard comments (`load`)
        self.map_error = None
        self.scenario_issues = {}
        self.errors, self.files = [], []
        self.file_of, self.kinds = {}, {}
        self.intent_lines = 0
        self.literal_rows = set()
        self.test_modules = {}

    def key(self, key):
        return [r for r in self.rules.values() if r.decides == key]

    def keys(self):
        return sorted({r.decides for r in self.rules.values()})

    def active(self, key):
        return self.key(key)

    def items_of(self, rule):
        return item_names(rule.id, [h.target for h in rule.homes])

    def declared_items(self):
        result = [f'{rel}::load' for rel in self.files if any(e['file'] == rel for e in self.errors)]
        result += [f'{self.file_of[r.id]}::{name}' for r in self.rules.values() for name in self.items_of(r)]
        result += [f'{self.file_of[flow.id]}::{name}' for flow in self.flows.values()
                   for name in item_names(flow.id, kind='flow')]
        return sorted(result)


def _error_line(error, path):
    frames = traceback.extract_tb(error.__traceback__)
    return next((f.lineno for f in reversed(frames) if Path(f.filename) == path), 0)


class ScenarioBinding(api._AnchorBinding):
    """A test's logical inputs and a fixed real reading, never a call adapter.

    The production anchor remains the footprint target. The scenario
    anchor identifies the ordinary test function whose arguments the existing
    execution backend may change. The Flow owns every data projection.
    """
    def __init__(self, rule, flow, scenario, anchor, field_map, testnode, relation_indices=(),
                 actual_anchors=(), measurement_anchors=(), anchor_index=None, argument_plan=None):
        super().__init__(rule, anchor, equivalent=rule.equivalent)
        self.flow, self.scenario = flow, scenario
        self.field_map, self.testnode = dict(field_map), testnode
        self.observed_rule = rule.id
        self.relation_indices = tuple(relation_indices)
        self.actual_anchors = tuple(actual_anchors) or (anchor,)
        self.measurement_anchors = tuple(measurement_anchors) or self.actual_anchors
        self.anchor_index = anchor_index
        self.observed_fields = tuple(rule.fields)
        self.argument_plan = argument_plan or dict(fields=dict(field_map), children={})

    @property
    def actual_targets(self):
        return tuple(anchor.target for anchor in self.actual_anchors)

    @property
    def targets(self):
        return tuple(anchor.target for anchor in self.measurement_anchors)


def scenario_plan_edges(identifier, plan):
    """Dependencies of a scenario's explicit child argument plans."""
    pending = [(identifier, plan)]
    while pending:
        parent, arguments = pending.pop()
        for child, binding in arguments['children'].items():
            yield parent, child
            pending.append((child, binding['plan']))


def _bind_scenarios(model):
    """Derive bindings from the four-element model, without another registry."""
    index = model.anchor_index
    for flow in model.flows.values():
        nodes = {node.name: node for node in flow.nodes}
        if not any(node.name in flow.starts and node.phase == 'call'
                   and any(anchor.source_role == 'test' for anchor in index.named(node.reference)) for node in flow.nodes):
            continue  # Production graphs check readings; ordinary test-entry graphs drive scenarios.
        groups = {}
        def unbound(identifier, reason):
            model.scenario_issues.setdefault(identifier, []).append(f'{flow.id}: {reason}')
        def plain_argument(read):
            return (read.field.startswith('arg.') and len(read.field.split('.')) == 2
                    and read.view == '' and read.equals is _UNSET and read.occurrence is None)
        def same_read(left, right):
            return (isinstance(left, Read) and isinstance(right, Read)
                    and (left.node, left.field, left.view, left.occurrence) == (right.node, right.field, right.view, right.occurrence)
                    and (left.equals is _UNSET and right.equals is _UNSET
                         or type(left.equals) is type(right.equals) and left.equals == right.equals))
        def argument_plan(rule, relation, visiting=(), owner=flow):
            if rule.id in visiting:
                raise ValueError('scenario witness mapping contains a rule cycle')
            if set(relation.inputs) != set(rule.fields) or not all(isinstance(read, Read) for read in relation.inputs.values()):
                raise ValueError('scenario inputs must bind every original rule field')
            local_nodes = {node.name: node for node in owner.nodes}
            entries, fields, children = set(), {}, {}
            for name, read in relation.inputs.items():
                if plain_argument(read):
                    if read.node not in local_nodes:
                        raise ValueError('scenario argument node is absent')
                    entries.add(local_nodes[read.node].reference)
                    fields[name] = read.field[4:]
                    continue
                lower_node = local_nodes.get(read.node)
                child_id = getattr(lower_node.model, 'id', lower_node.model) if lower_node else None
                from .flow import _registered_flow, _flow_export, Unverified
                try:
                    child_flow = _registered_flow(lower_node.model, model.flows) if lower_node else None
                    exported = _flow_export(child_flow, model.rules) if child_flow else None
                except Unverified as error:
                    raise ValueError(str(error)) from error
                if exported:
                    child_id = exported[0].id
                    if (lower_node.reference, lower_node.phase, read.field, read.view, read.equals) != (
                            exported[2].reference, exported[2].phase, exported[1].actual.field,
                            exported[1].actual.view, exported[1].actual.equals):
                        raise ValueError('parent lower reading must preserve the explicit child export projection')
                child = model.rules.get(child_id)
                if child is None:
                    raise ValueError('a non-argument input needs an explicit lower Rule node')
                sources = [other for other in owner.relations if isinstance(other, Relation)
                           and getattr(other.rule, 'id', other.rule) == child_id and same_read(other.actual, read)]
                nested_owner = owner
                if not sources and exported:
                    sources, nested_owner = [exported[1]], child_flow
                if len(sources) != 1 or child_id in children:
                    raise ValueError('the lower outcome needs one explicit original-input relation')
                entry, nested = argument_plan(child, sources[0], (*visiting, rule.id), nested_owner)
                entries.add(entry)
                children[child_id] = dict(field=name, plan=nested)
            if len(entries) != 1:
                raise ValueError('scenario arguments need one explicit test entry; mixed scopes are not guessed')
            return next(iter(entries)), dict(fields=fields, children=children)
        for position, relation in enumerate(flow.relations):
            if not isinstance(relation, Relation):
                continue  # Flow validation reports invalid declarations.
            identifier = getattr(relation.rule, 'id', relation.rule)
            rule = model.rules.get(identifier)
            if rule is None or relation.actual is None:
                continue  # A bool invariant does not provide a decision witness.
            if not isinstance(relation.actual, Read):
                unbound(identifier, 'a scenario outcome needs one explicit actual Read'); continue
            try:
                case_name, plan = argument_plan(rule, relation)
            except ValueError as error:
                unbound(identifier, str(error)); continue
            case_nodes = [node for node in flow.nodes if node.reference == case_name and node.phase == 'call']
            case_node = case_nodes[0] if len(case_nodes) == 1 else None
            measured_node = nodes.get(relation.actual.node)
            if case_node is None or measured_node is None:
                unbound(identifier, 'scenario input or measured node is absent'); continue
            if case_node.name not in flow.starts or case_node.phase != 'call':
                unbound(identifier, 'scenario logical inputs must come from a declared call entry'); continue
            scenarios = index.named(case_node.reference, 'event')
            if len(scenarios) != 1 or scenarios[0].source_role != 'test':
                unbound(identifier, 'scenario entry must name one real ordinary-test event anchor'); continue
            scenario = scenarios[0]
            field_map = plan['fields']
            def parameters(part):
                return set(part['fields'].values()) | set().union(*(parameters(child['plan']) for child in part['children'].values()))
            if not parameters(plan) <= {parameter.name for parameter in scenario.parameters}:
                unbound(identifier, 'scenario field names do not match the actual test parameters'); continue
            actual = [anchor for anchor in index.named(measured_node.reference)
                      if anchor.source_role == 'production' and anchor.kind in {'sensor', 'event'}]
            if not actual:
                unbound(identifier, 'actual reading has no production anchor'); continue
            key = identifier, scenario.target
            group = groups.setdefault(key, dict(rule=rule, scenario=scenario, field_map=field_map,
                                               plan=plan, actual={}, actual_nodes=set(), indices=[], ambiguous=False))
            if group['plan'] != plan:
                unbound(identifier, 'the same scenario has conflicting logical argument mappings')
                group['ambiguous'] = True
            group['actual'].update((anchor.target, anchor) for anchor in actual)
            group['actual_nodes'].add(measured_node.name)
            group['indices'].append(position)
        for group in groups.values():
            if group['ambiguous']:
                continue
            rule, scenario = group['rule'], group['scenario']
            actual = list(group['actual'].values())
            tests = {anchor.calibrated_by for anchor in actual if anchor.calibrated_by}
            testnode = scenario.calibrated_by or (next(iter(tests)) if len(tests) == 1 else '')
            if not testnode:
                unbound(rule.id, 'calibrated_by must select one real scenario test for all outcome branches'); continue
            measured = {}
            needed = set(group['actual_nodes'])
            while True:
                more = {edge[0] for edge in flow.edges if len(edge) == 2 and edge[1] in needed}
                if more <= needed:
                    break
                needed.update(more)
            for node in flow.nodes:
                if node.name in needed and (node.model is None or node.name in group['actual_nodes']):
                    measured.update((anchor.target, anchor) for anchor in index.named(node.reference)
                                    if anchor.source_role == 'production' and anchor.kind in {'sensor', 'event'})
            primary = next((anchor for target, anchor in measured.items() if target in group['actual']), actual[0])
            existing = next((home for home in rule.homes if home.target == primary.target), None)
            if existing is not None:
                if isinstance(existing, ScenarioBinding) and (existing.flow.id, existing.scenario.target) != (flow.id, scenario.target):
                    unbound(rule.id, 'several scenarios share one production target; their contract items are not conflated')
                continue  # Keep existing checks until a measured migration replaces them.
            rule.homes.append(ScenarioBinding(rule, flow, scenario, primary, group['field_map'], testnode,
                                             group['indices'], actual, tuple(measured.values()), index, group['plan']))


def _private_module(path):
    # Names are private to a project, including a pytest host checking temporary projects.
    name = '_flowguard_intent_' + sha256_bytes(str(path).encode())
    spec = source_spec(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# flowguard: event CHECK_LOAD(cfg: Config | None, root: Path | None, anchor_index: object, map_path: Path | None, pytest_loader: object)
def load(cfg: Config | None = None, root: Path | None = None, *, anchor_index: object = None,
         map_path: Path | None = None, pytest_loader=None):
    cfg = cfg or load_config(root)
    setup_path(cfg)
    prepare(cfg.root, declaration_config=cfg if pytest_loader is None else None)
    model = Model(cfg)
    for path in intent_files(cfg):
        rel = cfg.rel(path)
        import_test = pytest_loader(path) if pytest_loader is not None else None
        model.files.append(rel)
        try:
            text = read_source(path)
            model.intent_lines += len(text.splitlines())
            tree = ast.parse(text, str(path))
        except SyntaxError as error:
            if import_test is None:
                model.errors.append(dict(file=rel, line=error.lineno or 0, msg=str(error)))
            tree = None
        errors = literal_problems(tree, rel) if tree is not None else []
        model.errors.extend(errors)
        if import_test is None and (tree is None or errors):
            continue
        if import_test is not None and any(is_retired_message(error['msg']) for error in errors):
            # Pytest still collects the load item. An obsolete SDK name must stop the file before import.
            model.test_modules[rel] = None
            continue
        try:
            module = import_test() if import_test is not None else _private_module(path)
        except BaseException as error:
            outcome = any(base.__module__ == '_pytest.outcomes' and base.__name__ == 'OutcomeException'
                          for base in type(error).__mro__)
            if not isinstance(error, Exception) and not outcome:
                raise
            if import_test is not None:
                # The pytest collector reports its own import error and exit status.
                model.test_modules[rel] = error
            else:
                model.errors.append(dict(file=rel, line=_error_line(error, path), msg=f'{type(error).__name__}: {error}'))
            continue
        if import_test is not None:
            model.test_modules[rel] = module
        if tree is None or errors:
            continue
        aliases = api_aliases(tree)
        model.literal_rows.update((str(path), n.lineno, n.end_lineno, n.col_offset, n.end_col_offset)
                                  for n in ast.walk(tree) if isinstance(n, ast.Call) and api_call_name(n, aliases) == 'row')
        for item in vars(module).get('_flowguard_declarations', ()):
            if item.id in model.file_of:
                model.errors.append(dict(file=rel, line=item.line, msg=f'duplicate declaration {item.id}'))
                continue
            owner = model.rules if isinstance(item, Rule) else model.flows
            owner[item.id], model.file_of[item.id] = item, rel
    needs_anchors = model.flows or any(rule.anchors for rule in model.rules.values())
    if needs_anchors:
        from contextlib import closing
        from ..structure import build
        from flowguard.map.common import MapError
        from flowguard.structure.store import UnreadableConfig
        from .anchors import Index, collect
        if anchor_index is not None:
            model.anchor_index = anchor_index
        else:
            try:
                with closing(build(cfg.root, roots=cfg.roots, store_path=map_path)) as graph:
                    model.map_seconds = graph.stats['seconds']
                    model.map_work = {name: graph.stats[name] for name in ('parsed', 'linked')}
                    model.anchor_index = collect(graph)
            except (MapError, UnreadableConfig) as error:
                # The map cannot be built (a reader whose extra is not installed, Git, the cache, a pyproject.toml its
                # import roots read): no comment is read, so each rule's binding of one is not run, with this text
                # (`Engine.anchor_errors`), and a pytest session gives it as its map checks' red line (R85); check and
                # show build the map themselves and stop with it (exit 2).
                model.map_error = str(error)
                model.anchor_index = Index(())
        for rule in model.rules.values():
            rule.homes.clear()
            for name in rule.anchors:
                candidates = model.anchor_index.named(name, 'sensor')
                rule.homes.extend(api._AnchorBinding(rule, anchor, equivalent=rule.equivalent) for anchor in candidates)
                if not candidates:
                    rule.homes.append(api._AnchorBinding(rule, None, name=name))
        _bind_scenarios(model)
    _validate(model)
    return model


def _validate(model):
    from .cells import kind_of
    from .sources import _retired_site_problem

    def refuse(item, message, line=None):
        model.errors.append(dict(file=model.file_of[item.id], line=line or item.line, msg=f'{item.id}: {message}'))

    for item in [*model.rules.values(), *model.flows.values()]:
        try:
            parse_source(item.source)
        except IntentError as error:
            refuse(item, str(error))
        references = item.anchors if isinstance(item, Rule) else (getattr(node, 'reference', None) for node in item.nodes)
        for reference in references:
            if isinstance(reference, str) and (problem := _retired_site_problem(reference, reference.rpartition(':')[0])):
                refuse(item, problem)
    for rule in model.rules.values():
        for name, spec in rule.fields.items():
            try:
                kind = kind_of(spec)
                prior = model.kinds.setdefault(rule.decides, {}).setdefault(name, kind)
                if prior != kind:
                    refuse(rule, f'field {name} has incompatible types under one decides key')
            except ValueError as error:
                refuse(rule, f'field {name}: {error}')
        for row in rule.all_rows:
            if row.origin not in model.literal_rows:
                refuse(rule, 'row must come from a verified literal row(...) call in the intent files', row.line)
                continue
            if set(row.inputs) != set(rule.fields):
                refuse(rule, 'row fields do not match the declared fields', row.line)
                continue
            for name, value in row.inputs.items():
                kind = model.kinds.get(rule.decides, {}).get(name)
                if kind and not kind.accepts(value):
                    refuse(rule, f'row {name}={value!r} is outside its declared type', row.line)
            if row.retired is None:
                try:
                    if rule.eval(row.inputs) is None:
                        refuse(rule, 'row is outside the predicate domain (the predicate returned None, which means no opinion)', row.line)
                except Exception as error:
                    refuse(rule, f'predicate raises {type(error).__name__}: {error}', row.line)

    # Individual plans reject recursion while they are built. Check their shared graph as well:
    # separate Flow bindings can each supply an otherwise valid half of the same cycle.
    children = {}
    for rule in model.rules.values():
        for home in rule.homes:
            if isinstance(home, ScenarioBinding):
                for parent, child in scenario_plan_edges(rule.id, home.argument_plan):
                    children.setdefault(parent, set()).add(child)
    for identifier in model.rules:
        pending, seen = list(children.get(identifier, ())), set()
        while pending:
            child = pending.pop()
            if child == identifier:
                refuse(model.rules[identifier], 'scenario witness mapping contains a rule cycle')
                break
            if child not in seen:
                seen.add(child)
                pending.extend(children.get(child, ()))
