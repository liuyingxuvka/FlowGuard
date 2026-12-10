"""Independent controls for forgotten boundaries and false evidence, not implementation mirrors."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import textwrap
import uuid

import pytest

from flowguard.intent.config import load_config
from flowguard.intent.engine import Engine, _bump
from flowguard.intent.loader import load
from tests.intent_engine._source_fixture import annotate, native, scenario, source_engine, source_sessions


def project(tmp_path, code, declarations):
    root = tmp_path / uuid.uuid4().hex
    root.mkdir()
    module = 'sample_' + root.name
    code=textwrap.dedent(code)
    scenarios=[]
    if code.strip():
        import ast
        tree=ast.parse(code)
        bindings=[(n.name,n.name) for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {'accept','second','always','later'}]
        for cls in (n for n in tree.body if isinstance(n,ast.ClassDef)):
            bindings += [(cls.name+'.'+n.name,n.name)for n in cls.body if isinstance(n,ast.FunctionDef)and n.name=='accept']
        (root/'tests').mkdir()
        for target,short in bindings:
            name='LIMIT' if short in {'accept','second'} else short.upper()
            call='app.'+target+'(days)'
            instance='.'in target and not any(isinstance(d,ast.Name)and d.id in {'classmethod','staticmethod'}for d in next(n for n in next(c for c in tree.body if isinstance(c,ast.ClassDef)and c.name==target.split('.')[0]).body if isinstance(n,ast.FunctionDef)and n.name==short).decorator_list)
            if instance:
                call='app.'+target.replace('.', '().',1)+'(days)'
                scenarios.append((target,call))
            else:
                testnode=native(root,module,target,name+'_'+short.upper(),{'days':'int'},call=call) if '.'in target else ''
                code=annotate(code,target,name,{'days':'int'},calibrated_by=testnode)
    for target,call in scenarios:
        declarations=declarations.replace(", anchor='LIMIT'",'')
        code,declarations=scenario(root,module,code,declarations,rule='LIMIT',target=target,
            parameters={'days':'int'},source_parameters={'days':'int'},
            body='answer='+call+'\nassert type(answer) is bool')
    (root / (module + '.py')).write_text(code)
    folder = root / 'tests/intent'
    folder.mkdir(parents=True)
    header = 'from flowguard.intent import rule, row, Refused, D\n'
    (folder / 'policy.py').write_text(header + textwrap.dedent(declarations).replace('PKG', module))
    model = load(load_config(root))
    return model, source_engine(model), module


SINGLE = '''
@rule('LIMIT', decides='limit', source='assumed: a known boundary', fields={'days': int}, anchor='LIMIT')
def LIMIT(days):
    return days <= 3
LIMIT.rows(row(days=4, expect=False, why='a previously fixed fourth-day error'))
'''


def test_a_later_session_regression_is_found_in_the_real_home(tmp_path):
    model, engine, module = project(tmp_path, 'def accept(days): return days <= 4', SINGLE)
    assert not model.errors
    rule = model.rules['LIMIT']
    result = engine.run_home(rule, rule.homes[0], 'cells')
    assert result['verdict'] == 'red'
    assert 'days=4' in result['red'][0] and 'rule False, code True' in result['red'][0]


def test_every_bound_copy_is_checked(tmp_path):
    extra = ""  # Both source sensors deliberately share LIMIT.
    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3\ndef second(days): return days <= 4', SINGLE + extra)
    rule = model.rules['LIMIT']
    assert engine.run_home(rule, rule.homes[0], 'cells')['verdict'] == 'ok'
    assert engine.run_home(rule, rule.homes[1], 'cells')['verdict'] == 'red'


@pytest.mark.parametrize('body', ['days=LIMIT_VALUE', 'days=1 + 3', 'days=make_value()', '**dict(days=4)'])
def test_row_computations_are_rejected_before_execution(tmp_path, body):
    text = SINGLE.replace('days=4, expect=False', body + ', expect=False')
    model, _, _ = project(tmp_path, 'def accept(days): return days <= 3', text)
    assert any('must be a literal' in error['msg'] for error in model.errors)


def test_row_reason_and_domain_are_required(tmp_path):
    for text, expected in [(SINGLE.replace("why='a previously fixed fourth-day error'", "why=''"), 'why='),
                           (SINGLE.replace('return days <= 3', 'return True if days <= 3 else None'), 'outside the predicate domain')]:
        model, _, _ = project(tmp_path, 'def accept(days): return days <= 3', text)
        assert any(expected in error['msg'] for error in model.errors)


def test_assumptions_cannot_turn_green(tmp_path):
    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3', SINGLE)
    result = engine.run_rules(model.rules['LIMIT'])
    assert result['verdict'] == 'grey'
    assert any('assumed' in reason for reason in result['grey'])


@pytest.mark.parametrize('left,right', [
    ('x + y <= 3', 'x + y <= 4'), ('x - y < 3', 'x - y <= 3'),
    ('x + 2*y <= 5', 'x + 2*y <= 6'), ('2*x - y > 1', '2*x - y >= 1'),
    ('x/2 + y <= 4', 'x/2 + y <= 5'), ('x + y >= 2', 'x + y > 2'),
    ('x - y <= -2', 'x - y <= -1'), ('-x + y < 0', '-x + y <= 0'),
])
def test_multifield_linear_conflicts_are_complete(tmp_path, left, right):
    text = f'''\n@rule('A', decides='limit', source='assumed: A', fields={{'x': D, 'y': D}})
def A(x,y): return {left}
@rule('B', decides='limit', source='assumed: B', fields={{'x': D, 'y': D}})
def B(x,y): return {right}
'''
    model, engine, _ = project(tmp_path, '', text)
    assert not model.errors
    result = engine.check_key('limit')
    assert result['label'] == 'complete' and result['conflicts']


@pytest.mark.parametrize('operator,decided', [('<', 2), ('<=', 3), ('==', 3)])
def test_undecided_cells_remain_visible_without_a_coverage_failure(tmp_path, operator, decided):
    text = f'''\n@rule('A', decides='limit', source='assumed: A', fields={{'x': int}})
def A(x): return True if x {operator} 3 else None
'''
    model, engine, _ = project(tmp_path, '', text)
    assert not model.errors
    rule = model.rules['A']
    assert engine.effective(rule, {'x': decided}) is True
    assert engine.effective(rule, {'x': 9}) is None
    gap = engine.check_key('limit')['gaps']
    assert gap['n'] == len(gap['cells']) > 0
    result = engine.run_rules(rule)
    assert not result['red'], result
    assert f"{gap['n']} cells of limit have no rule (python -m flowguard show A lists them)" in result['info']


@pytest.mark.parametrize('operator', ['<', '<=', '=='])
def test_consistent_pairs_share_a_decision_key(tmp_path, operator):
    text = f'''\n@rule('A', decides='limit', source='assumed: A', fields={{'x': int}})
def A(x): return x {operator} 3
@rule('B', decides='limit', source='assumed: B', fields={{'x': int}})
def B(x): return x {operator} 3
'''
    model, engine, _ = project(tmp_path, '', text)
    assert not model.errors
    result = engine.check_key('limit')
    assert result['label'] == 'complete' and not result['conflicts'] and not result['gaps'], result


def test_two_disagreeing_rules_of_one_key_are_a_conflict_since_distinct_is_gone(tmp_path):
    # 5.0 removed distinct: 4.3 let distinct('A', 'B', ...) silence this conflict and the joint checks of the pair
    text = '''
@rule('A', decides='limit', source='assumed: A', fields={'x': int})
def A(x): return x <= 3
@rule('B', decides='limit', source='assumed: B', fields={'x': int})
def B(x): return x <= 4
'''
    model, engine, _ = project(tmp_path, '', text)
    assert not model.errors
    assert [(item['a'], item['b']) for item in engine.check_key('limit')['conflicts']] == [('A', 'B')]
    result = engine.run_rules(model.rules['A'])
    assert result['verdict'] == 'red' and any('conflict' in line for line in result['red']), result


def test_two_keys_on_one_decision_site_are_one_decision_under_two_names_since_distinct_is_gone(tmp_path):
    # 5.0 removed distinct, which 4.3 offered as the second answer of this question: merging the keys is the one left
    text = SINGLE + '''
@rule('GRACE', decides='grace', source='assumed: the same boundary', fields={'days': int}, anchor='LIMIT')
def GRACE(days):
    return days <= 3
'''
    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3', text)
    assert not model.errors
    rule = model.rules['LIMIT']
    result = engine.run_live(rule, rule.homes[0])
    names = [line for line in result['grey'] if line.startswith('one decision under two names? LIMIT / GRACE ')]
    assert len(names) == 1 and names[0].endswith('(merge the keys)'), result


@pytest.mark.parametrize('expression', ['x*y <= 3', 'x**2 + y <= 3'])
def test_non_linear_rules_never_read_green(tmp_path, expression):
    text = f'''\n@rule('A', decides='limit', source='assumed: nonlinear', fields={{'x': D, 'y': D}})
def A(x,y): return {expression}
'''
    model, engine, _ = project(tmp_path, '', text)
    result = engine.run_rules(model.rules['A'])
    assert result['verdict'] == 'grey' and result['label'] != 'complete'


def test_predicate_borrowing_project_constant_is_not_independent(tmp_path):
    text = SINGLE.replace("@rule('LIMIT'", "from PKG import LIMIT_VALUE\n@rule('LIMIT'").replace('return days <= 3', 'return days <= LIMIT_VALUE')
    model, engine, _ = project(tmp_path, 'LIMIT_VALUE=3\ndef accept(days): return days <= LIMIT_VALUE', text)
    result = engine.run_rules(model.rules['LIMIT'])
    assert result['verdict'] == 'grey'
    assert any('borrows' in line for line in result['grey'])


def test_loaded_project_import_is_traced_without_a_module_spec(tmp_path, monkeypatch):
    import sys

    text = SINGLE.replace("@rule('LIMIT'", "from PKG import LIMIT_VALUE\n@rule('LIMIT'").replace(
        'return days <= 3', 'return days <= LIMIT_VALUE')
    model, engine, module = project(tmp_path, 'LIMIT_VALUE = 3\ndef accept(days): return days <= LIMIT_VALUE', text)
    rule = model.rules['LIMIT']
    assert f'LIMIT_VALUE from {module}' in engine.borrowed(rule)
    monkeypatch.setattr(sys.modules[module], '__spec__', None)
    assert f'LIMIT_VALUE from {module}' in engine.borrowed(rule)


def test_unresolvable_import_reports_its_actual_error(tmp_path, monkeypatch):
    import importlib.util
    import sys

    text = SINGLE.replace("@rule('LIMIT'", "from PKG import LIMIT_VALUE\n@rule('LIMIT'").replace(
        'return days <= 3', 'return days <= LIMIT_VALUE')
    model, engine, module = project(tmp_path, 'LIMIT_VALUE = 3\ndef accept(days): return days <= LIMIT_VALUE', text)
    find_spec = importlib.util.find_spec

    def missing_spec(name, *args, **kwargs):
        if name == module:
            raise ImportError('actual loaded provider could not be located')
        return find_spec(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, module)
    monkeypatch.setattr(importlib.util, 'find_spec', missing_spec)
    assert any(module in reason and 'ImportError: actual loaded provider could not be located' in reason
               for reason in engine.borrowed(model.rules['LIMIT']))


@pytest.mark.parametrize('modified', [False, True])
def test_missing_or_changed_rule_source_is_not_silently_independent(tmp_path, modified):
    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3', SINGLE)
    rule = model.rules['LIMIT']
    engine.rr_space(rule.decides)
    source = Path(rule.file)
    if modified:
        source.write_text(source.read_text(encoding='utf-8').replace('days <= 3', 'days <= 2'), encoding='utf-8')
    else:
        source.unlink()

    source_incomplete = [reason for reason in engine.borrowed(rule) if 'source' in reason and 'unavailable' in reason]
    assert source_incomplete, engine.borrowed(rule)
    reasons = engine.independence(rule)
    assert any('source' in reason and 'unavailable' in reason for reason in reasons), reasons
    assert not any(reason.startswith('rule borrows the code') for reason in reasons), reasons


def test_unreadable_predicate_body_reports_its_actual_error(tmp_path, monkeypatch):
    import inspect

    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3', SINGLE)
    rule = model.rules['LIMIT']
    read = inspect.getsource

    def unreadable(fn):
        if fn is rule.pred:
            raise OSError('could not read the predicate body')
        return read(fn)

    monkeypatch.setattr(inspect, 'getsource', unreadable)
    assert any('predicate source unavailable: OSError: could not read the predicate body' in reason
               for reason in engine.borrowed(rule))


def test_import_provenance_accepts_the_rule_loaders_utf8_bom(tmp_path):
    file = tmp_path / 'tests/intent/policy.py'
    file.parent.mkdir(parents=True)
    file.write_text('from flowguard.intent import rule\n' + SINGLE.partition('LIMIT.rows')[0].replace(
        ", anchor='LIMIT'", ''), encoding='utf-8-sig')
    model = load(root=tmp_path)
    assert not model.errors, model.errors
    assert Engine(model).borrowed(model.rules['LIMIT']) == []


def test_missing_test_alias_source_is_not_silently_independent(tmp_path, monkeypatch):
    import importlib

    text = SINGLE.partition('LIMIT.rows')[0].replace('return days <= 3', 'return days <= support.COPY')
    model, engine, module = project(tmp_path, 'LIMIT_VALUE = 3\ndef accept(days): return days <= LIMIT_VALUE', text)
    rule = model.rules['LIMIT']
    helper = model.cfg.root / f'test_{module}_support.py'
    helper.write_text(f'from {module} import LIMIT_VALUE as COPY\n', encoding='utf-8')
    support = importlib.import_module(helper.stem)
    monkeypatch.setitem(rule.pred.__globals__, 'support', support)
    assert 'support.COPY (from project code)' in engine.borrowed(rule)
    reasons = engine.independence(rule)
    assert any('COPY' in reason and 'borrows' in reason for reason in reasons), reasons

    fresh = Engine(model)
    helper.unlink()
    reasons = fresh.independence(rule)
    assert any(helper.name in reason and 'unavailable' in reason for reason in reasons), reasons
    assert any(helper.name in reason and 'unavailable' in reason for reason in fresh.borrowed(rule))


def test_perturbation_keeps_date_and_duration_bounds_representable():
    for lower, upper in ((date.min, date.max),
                         (datetime.min.replace(tzinfo=timezone.utc), datetime.max.replace(tzinfo=timezone.utc)),
                         (timedelta.min, timedelta.max)):
        assert lower < _bump(lower, -1) < upper
        assert lower < _bump(upper) < upper
    origin = timedelta(days=1)
    assert _bump(origin, -1) < origin < _bump(origin)


def test_binding_never_entered_is_a_failure(tmp_path):
    old = SINGLE + "\n@LIMIT.home('PKG:accept')\ndef mirror(c,fn): return c.days <= 3\n"
    model, _, _ = project(tmp_path, 'def accept(days): return days <= 3', old)
    assert any('Rule.home() call adapters were removed' in e['msg'] and 'rebuild' in e['msg'] for e in model.errors)


@pytest.mark.parametrize('scenario_binding', [False, True])
def test_observation_backend_errors_reach_the_caller(tmp_path, monkeypatch, scenario_binding):
    from flowguard.intent import anchors, calibration
    from flowguard.intent.engine import ObservationUnavailable

    code = ('class Policy:\n    def accept(self, days): return days <= 3\n' if scenario_binding
            else 'def accept(days): return days <= 3\n')
    model, engine, _ = project(tmp_path, code, SINGLE)
    assert not model.errors, model.errors
    home, = model.rules['LIMIT'].homes
    owner, name = (calibration, '_observe_scenario_current') if scenario_binding else (anchors, 'observe')
    assert hasattr(home, 'scenario') is scenario_binding

    for status in ('grey', 'red'):
        monkeypatch.setattr(owner, name, lambda *_: anchors.Observation(status, reasons=('explicit observation result',)))
        answer = engine.call(home, {'days': 4}, None)
        assert isinstance(answer.error, ObservationUnavailable)
        assert answer.error.status == status and str(answer.error) == 'explicit observation result'

    def broken_backend(*args):
        raise RuntimeError('observation backend failed unexpectedly')

    monkeypatch.setattr(owner, name, broken_backend)
    with pytest.raises(RuntimeError, match='observation backend failed unexpectedly'):
        engine.call(home, {'days': 4}, None)


@pytest.mark.parametrize('boundary', ['home', 'callee', 'compile'])
def test_deep_probe_reports_the_source_it_could_not_measure(tmp_path, monkeypatch, boundary):
    from flowguard.intent import sites

    code = 'def accept(days): return lower(days)\ndef lower(days): return days <= 3\n'
    model, engine, module = project(tmp_path, code, SINGLE)
    rule = model.rules['LIMIT']
    read = sites.sites_of
    target = 'lower' if boundary == 'callee' else 'accept'

    def unread_source(fn):
        if fn.__name__ == target:
            raise sites.NotMutable(f'cannot read the saved {target} source')
        return read(fn)

    def unread_probe(*args, **kwargs):
        raise sites.NotMutable('cannot compile the deep probe')

    if boundary == 'compile':
        monkeypatch.setattr(sites, 'probe_code', unread_probe)
        expected = 'cannot compile the deep probe'
    else:
        monkeypatch.setattr(sites, 'sites_of', unread_source)
        expected = f'cannot read the saved {target} source'

    measured = engine.probe(rule, rule.homes[0])
    assert any(module in reason and expected in reason for reason in measured['unmeasured']), measured
    checked = engine.run_live(rule, rule.homes[0])
    assert checked['verdict'] == 'grey' and any(expected in reason for reason in checked['grey']), checked


def test_failing_bounded_input_retains_the_original_probe_reason(tmp_path, monkeypatch):
    from flowguard.intent.engine import PredicateError, WitnessUnavailable

    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3', SINGLE)
    rule = model.rules['LIMIT']
    effective = engine.effective
    variants = engine._witness_variants

    def failed_point(declaration, cell):
        if cell.get('days') == 4:
            raise PredicateError('failed predicate at days=4', cell=cell, rule_id=declaration.id)
        return effective(declaration, cell)

    def missing_witness(declaration, cell):
        if cell.get('days') == 3:
            raise WitnessUnavailable('no lower witness at days=3')
        return variants(declaration, cell)

    monkeypatch.setattr(engine, 'effective', failed_point)
    monkeypatch.setattr(engine, '_witness_variants', missing_witness)
    measured = engine.probe(rule, rule.homes[0])
    assert sorted(reason.rpartition(': ')[2] for reason in measured['unmeasured']) == [
        'failed predicate at days=4', 'no lower witness at days=3']


def test_static_boundary_refusal_prints_the_original_reader_error(tmp_path, monkeypatch):
    from flowguard.intent import engine as computation

    model, engine, _ = project(tmp_path, 'def accept(days): return days <= 3', SINGLE)
    model.deep = False
    read = computation.read_predicate

    def unread_home(fn, fields):
        if fn.__name__ == 'accept':
            raise OSError('unreadable home source')
        return read(fn, fields)

    monkeypatch.setattr(computation, 'read_predicate', unread_home)
    result = engine.run_home(model.rules['LIMIT'], model.rules['LIMIT'].homes[0], 'cells')
    assert result['verdict'] == 'grey' and any(
        'OSError: unreadable home source' in reason and 'check --deep' in reason for reason in result['grey']), result


def test_zero_realized_sites_are_not_vacuously_live(tmp_path):
    model, engine, _ = project(tmp_path, 'def accept(days): return True', SINGLE)
    result = engine.run_live(model.rules['LIMIT'], model.rules['LIMIT'].homes[0])
    assert result['verdict'] == 'grey' and any('nothing to require' in line for line in result['grey'])


def test_mutation_is_restored_after_liveness(tmp_path):
    model, engine, module = project(tmp_path, 'def accept(days): return days <= 3', SINGLE)
    rule = model.rules['LIMIT']
    function = engine.home_sites(rule.homes[0].target)[0]
    original = function.__code__
    result = engine.run_live(rule, rule.homes[0])
    assert result['verdict'] == 'ok' and result['k'] == result['n'] > 0
    assert function.__code__ is original and function(4) is False


@pytest.mark.parametrize('expression', ['x <= -3', 'x != 3', 'x > 3'])
def test_three_more_consistent_pairs(tmp_path, expression):
    text = f'''\n@rule('A', decides='same', source='assumed: A', fields={{'x': int}})
def A(x): return {expression}
@rule('B', decides='same', source='assumed: B', fields={{'x': int}})
def B(x): return {expression}
'''
    model, engine, _ = project(tmp_path, '', text)
    assert not model.errors
    result = engine.check_key('same')
    assert result['label'] == 'complete' and not result['conflicts']


def test_unreached_second_site_is_not_a_false_green(tmp_path):
    code = '''
    def accept(days):
        if days <= 3:
            return True
        return False
        if days > 99:
            return True
    '''
    model, engine, _ = project(tmp_path, code, SINGLE)
    result = engine.run_live(model.rules['LIMIT'], model.rules['LIMIT'].homes[0])
    assert result['verdict'] == 'grey'
    assert any('unreached site' in line for line in result['grey'])


def test_unmodelled_status_writes_do_not_create_rules(tmp_path):
    model, _, _ = project(tmp_path, "class Hire:\n def create(self): self.status='held'", '')
    assert model.declared_items() == []


@pytest.mark.parametrize('decoration', ['classmethod', 'staticmethod'])
def test_method_homes_keep_their_real_binding(tmp_path, decoration):
    parameters = 'cls, days' if decoration == 'classmethod' else 'days'
    code = f'class Policy:\n    @{decoration}\n    def accept({parameters}): return days <= 3\n'
    text = SINGLE.replace('PKG:accept', 'PKG:Policy.accept')
    model, engine, _ = project(tmp_path, code, text)
    rule = model.rules['LIMIT']
    result = engine.run_home(rule, rule.homes[0], 'cells')
    # Design 4.5/6.4 excludes methods from sealed comparisons; no false agreement.
    assert result['verdict'] == 'grey' and result['entered'] is False
    assert result['red'] == []
    assert result['grey'] == ['not a module-level function -> strengthen or split the lower contract']


@pytest.mark.parametrize('imports,call', [
    ('from flowguard.intent import row as case', 'case'),
    ('import flowguard.intent as fg', 'fg.row'),
    ('import flowguard.intent', 'flowguard.intent.row'),
    ('from flowguard import intent as fg', 'fg.row'),
    ('import flowguard.intent as fg\ncase = fg.row', 'case'),
])
def test_row_alias_cannot_turn_a_computation_into_a_literal(tmp_path, imports, call):
    declaration = imports + '\n' + SINGLE.replace('row(days=4', call + '(days=int("4")')
    model, _, _ = project(tmp_path, 'def accept(days): return days <= 3', declaration)
    assert any('must be a literal' in error['msg'] for error in model.errors)


@pytest.mark.parametrize('before,after', [('fg = None\n', ''), ('', 'fg = None\n')])
def test_qualified_literal_rules_and_rows_survive_an_unrelated_assignment(tmp_path, before, after):
    from flowguard.intent import cache

    declaration = (before + 'import flowguard.intent as fg\n'
                   + SINGLE.replace('@rule(', '@fg.rule(').replace('.rows(row(', '.rows(fg.row(') + after)
    model, _, _ = project(tmp_path, 'def accept(days): return days <= 3', declaration)
    assert model.errors == [], model.errors
    assert len(model.rules['LIMIT'].live_rows) == 1
    assert cache.scan(model.cfg)['rules']['LIMIT']['rows'] == 1


def test_a_computed_row_from_an_outside_helper_is_refused(tmp_path):
    # The helper's function body is intentionally outside the intent AST.
    code = '''
    from flowguard.intent import row
    def make(): return row(days=int('4'), expect=False, why='computed outside')
    def accept(days): return days <= 3
    '''
    text = SINGLE.replace("LIMIT.rows(row(days=4, expect=False, why='a previously fixed fourth-day error'))",
                          'from PKG import make\nLIMIT.rows(*[make()])')
    model, _, _ = project(tmp_path, code, text)
    assert any('verified literal' in error['msg'] for error in model.errors)
