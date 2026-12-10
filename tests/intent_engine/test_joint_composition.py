"""A lower outcome must hide detail jointly, not just one witness at a time."""
from pathlib import Path
from contextlib import contextmanager
import subprocess
import sys
import uuid

import pytest

from tests.intent_engine._cli_fixture import check as run_check
from tests.intent_engine._source_fixture import source_engine, source_sessions

from flowguard.intent import cli
from flowguard.intent.config import load_config
from flowguard.intent.engine import Engine
from flowguard.intent.loader import load


def project(tmp_path, children=2, *, coupled=False, detail_enum=False, unreadable=False,
            nested=False, detail_kind=None):
    """Real functions plus an ordinary native scenario, with no call adapter."""
    root = tmp_path / ('joint_' + uuid.uuid4().hex)
    root.mkdir()
    module = 'joint_app_' + uuid.uuid4().hex
    definitions = 'joint_types_' + uuid.uuid4().hex
    names = ('left', 'right', 'third')[:children]
    (root / 'tests/intent').mkdir(parents=True)
    (root / 'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["SPEC.txt"]\n')
    (root / 'SPEC.txt').write_text('Each gate returns flag; detail is incidental.\nApproval is exactly the conjunction of the gate outcomes.\n')
    enum = 'from enum import IntEnum\nclass Detail(IntEnum):\n    ZERO=0\n    ONE=1\n    TWO=2\n' if detail_enum else ''
    if enum:
        (root / (definitions + '.py')).write_text(enum)
    detail_type, literal = ('Detail', 'Detail.ZERO') if detail_enum else ('bool', 'False')
    if unreadable:
        detail_type, literal = 'float', '0.0'
    elif detail_kind is not None:
        detail_type = detail_kind.__name__
        literal = '0' if detail_kind is int else 'False'
    shared = f'from {definitions} import Detail\n' if detail_enum else ''
    source = 'from __future__ import annotations\n' + shared
    intent = 'from flowguard.intent import rule,row,flow,Node,Read,Relation\n' + shared
    native = 'import pytest\nfrom types import SimpleNamespace\n' + shared + f'import {module} as app\n'
    fields = [name + '_' + field for name in names for field in (('flag', 'detail', 'spare') if nested else ('flag', 'detail'))]
    parameters = ', '.join(field + ': ' + (detail_type if field.endswith('_detail') else 'bool') for field in fields)
    testnode = 'tests/test_native_' + module + '.py::test_case'
    for name in names:
        identifier = name.upper()
        source += f'''# flowguard: same gate_{name}(flag: flag, detail: detail) -> accepted: bool
 def {name}_gate(flag: bool, detail: {detail_type}) -> bool:
    if flag:
        return True
    return False
'''.replace('\n def ', '\ndef ')
        predicate = 'flag and detail * detail < 4' if unreadable else 'flag'
        binding = '' if detail_enum else f",anchor='gate_{name}'"
        intent += f'''@rule('{identifier}',decides='{name}_ok',source='doc SPEC.txt "Each gate returns flag; detail is incidental."',fields={{'flag':bool,'detail':{detail_type}}}{binding})
def {identifier}(flag,detail): return {predicate}
{identifier}.rows(row(flag=True,detail={literal},expect=True,why='approval with baseline detail'),row(flag=False,detail={literal},expect=False,why='refusal with baseline detail'))
'''
    levels = list(names)
    if nested:
        levels = ['first', 'second']
        for leaf, middle in zip(names, levels):
            source += f'''# flowguard: same gate_{middle}(flag: flag, detail: detail, spare: spare) -> accepted: bool calibrated_by={testnode}
def {middle}(flag: bool, detail: {detail_type}, spare: bool) -> bool:
    if {leaf}_gate(flag, detail):
        return True
    return False
'''
            intent += f'''@rule('{middle.upper()}',decides='{middle}_ok',source='doc SPEC.txt "Each gate returns flag; detail is incidental."',fields={{'{leaf}_ok':bool,'spare':bool}})
def {middle.upper()}({leaf}_ok,spare): return {leaf}_ok
'''
    gates = ' and '.join((f'{level}({leaf}.flag, {leaf}.detail, {leaf}.spare)' if nested
                          else f'{leaf}_gate({leaf}.flag, {leaf}.detail)')
                         for leaf, level in zip(names, levels))
    hidden = ' + '.join(f'int({name}.detail)' for name in names)
    limit = children * (2 if detail_enum else 1)
    answer = f'({hidden} != {limit})' if coupled else 'True'
    source += f'''# flowguard: same approve({', '.join(name + ': data' for name in names)}) -> approved: bool calibrated_by={testnode}
def approve({', '.join(name + ': object' for name in names)}) -> bool:
    approved = {gates}
    if not approved:
        return False
    return {answer}
'''
    for field in fields:
        default = literal if field.endswith('_detail') else 'True' if field.endswith('_flag') else 'False'
        native += f'@pytest.fixture\ndef {field}(): return {default}\n'
    native += '# flowguard: event CASE(' + parameters + ') calibrated_by=' + testnode + '\n'
    native += 'def test_case(' + parameters + '):\n'
    for name in names:
        native += f'    {name}=SimpleNamespace(flag={name}_flag,detail={name}_detail' + (f',spare={name}_spare' if nested else '') + ')\n'
        native += f'    app.{name}_gate({name}_flag,{name}_detail)\n'
    if nested:
        for leaf, middle in zip(names, levels):
            native += f'    app.{middle}({leaf}_flag,{leaf}_detail,{leaf}_spare)\n'
    native += '    assert type(app.approve(' + ','.join(names) + ')) is bool\n'
    schema = ','.join(repr(name + '_ok') + ':bool' for name in levels)
    arguments = ','.join(name + '_ok' for name in levels)
    condition = ' and '.join(name + '_ok' for name in levels)
    intent += f'''@rule('TOP',decides='approved',source='doc SPEC.txt "Approval is exactly the conjunction of the gate outcomes."',fields={{{schema}}})
def TOP({arguments}): return {condition}
TOP.rows(row({','.join(name + '_ok=True'for name in levels)},expect=True,why='approved outcomes are sufficient together'))
'''
    nodes = ["Node('case','CASE')"]
    nodes += [f"Node('{name}','gate_{name}',phase='return',model='{name.upper()}',caller='case')" for name in names]
    if nested:
        nodes += [f"Node('{name}','gate_{name}',phase='return',model='{name.upper()}',caller='case')" for name in levels]
    nodes += ["Node('approval','approve',phase='return',caller='case')", "Node('done','CASE',phase='return')"]
    chain = ['case', *names, *(levels if nested else []), 'approval', 'done']
    relations = [f"Relation('{name.upper()}',{{'flag':Read('case','arg.{name}_flag'),'detail':Read('case','arg.{name}_detail')}},Read('{name}'),on='{name}')" for name in names]
    if nested:
        relations += [f"Relation('{middle.upper()}',{{'{leaf}_ok':Read('{leaf}'),'spare':Read('case','arg.{leaf}_spare')}},Read('{middle}'),on='{middle}')" for leaf,middle in zip(names,levels)]
    relations += ["Relation('TOP',{" + ','.join(repr(name + '_ok') + f":Read('{name}')"for name in levels) + "},Read('approval'),on='approval')"]
    intent += "flow('JOINT',source='doc SPEC.txt \"Approval is exactly the conjunction of the gate outcomes.\"',nodes=[" + ','.join(nodes) + '],edges=' + repr(list(zip(chain,chain[1:]))) + ',relations=[' + ','.join(relations) + '])\n'
    (root / (module + '.py')).write_text(source)
    (root / testnode.split('::')[0]).write_text(native)
    (root / 'tests/intent/policy.py').write_text(intent)
    model = load(load_config(root))
    assert not model.errors, model.errors
    return model, Engine(model)


@contextmanager
def native(engine):
    """Use the same verified source and calibration lifetime as the pytest plugin."""
    from flowguard.intent.anchors import _execution_session as actual_session
    from flowguard.intent import calibration
    current = calibration._CURRENT.get()
    if current is None or current.runtime.root != engine.m.cfg.root:
        deep = engine.m.deep
        try:
            source_engine(engine.m)
        finally:
            engine.m.deep = deep
    facts = engine.__dict__.setdefault('_native_test_facts', {})
    with actual_session(engine.m.cfg.root), calibration._execution_session(engine.m.cfg.root, facts=facts):
        for rule in engine.m.rules.values():
            for binding in rule.homes:
                if hasattr(binding, 'scenario'):
                    prepared = calibration._prepare_scenario(engine.m.cfg.root, binding)
                    assert prepared['status'] == 'ok', (rule.id, prepared)
        yield

def parts(model, engine, identifier):
    rule = model.rules[identifier]
    with native(engine):
        return [engine.run_rules(rule), *(engine.run_home(rule, rule.homes[0], part) for part in ('rows', 'cells')),
                engine.run_live(rule, rule.homes[0])]


@pytest.mark.parametrize('partial', [False, True])
def test_only_a_proved_lower_range_restricts_its_own_generated_cases(tmp_path, partial, source_sessions):
    model, _ = project(tmp_path)
    module = model.rules['LEFT'].homes[0].target.partition(':')[0]
    source = model.cfg.root / (module + '.py')
    original = source.read_text()
    gate = 'def left_gate(flag: bool, detail: bool) -> bool:\n    if flag:\n        return True\n    return False\n'
    assert gate in original
    source.write_text(original.replace(gate, 'def left_gate(flag: bool, detail: bool) -> bool:\n    return True\n') + """
# flowguard: same DIRECT_APPROVAL(left_ok: left_ok, right_ok: right_ok) -> accepted: bool
def direct_approval(left_ok: bool, right_ok: bool) -> bool:
    return left_ok and right_ok
""")
    policy = model.cfg.root / 'tests/intent/policy.py'
    original = policy.read_text()
    old = 'def LEFT(flag,detail): return flag'
    assert old in original
    predicate = 'True if flag else None' if partial else 'True'
    modified = original.replace(old, 'def LEFT(flag,detail): return ' + predicate)
    modified = modified.replace(",row(flag=False,detail=False,expect=False,why='refusal with baseline detail')", '', 1)
    old = "fields={'left_ok':bool,'right_ok':bool})"
    assert old in modified
    modified = modified.replace(old, "fields={'left_ok':bool,'right_ok':bool},anchor='DIRECT_APPROVAL')")
    modified += "TOP.rows(row(left_ok=False,right_ok=True,expect=False,why='explicit refusal remains an input'))\n"
    policy.write_text(modified)
    model = load(model.cfg)
    assert not model.errors, model.errors
    engine = Engine(model)
    top = model.rules['TOP']
    scenario_home, = [home for home in top.homes if hasattr(home, 'argument_plan')]
    direct_home, = [home for home in top.homes if not hasattr(home, 'argument_plan')]
    with native(engine):
        assert len(engine.cases(top, direct_home, 'cells')) == 4
        assert len(engine.cases(top, scenario_home, 'cells')) == (4 if partial else 2)
        rows = engine.cases(top, scenario_home, 'rows')
    assert any(not inputs['left_ok'] and expected is False for inputs, expected, _ in rows), rows


@pytest.mark.parametrize('nested', [False, True], ids=['observed-fields', 'nested-flow'])
def test_a_cached_contract_does_not_prove_an_exhaustive_lower_code_range(tmp_path, nested, source_sessions):
    model, _ = project(tmp_path, nested=nested)
    policy = model.cfg.root / 'tests/intent/policy.py'
    original = policy.read_text()
    if nested:
        identifier, field = 'FIRST', 'first_ok'
        original = original.replace('def FIRST(left_ok,spare): return left_ok', 'def FIRST(left_ok,spare): return True')
    else:
        identifier, field = 'LEFT', 'left_ok'
        module = model.rules[identifier].homes[0].target.partition(':')[0]
        source = model.cfg.root / (module + '.py')
        original_source = source.read_text()
        anchor = '# flowguard: same gate_left(flag: flag, detail: detail) -> accepted: bool'
        assert anchor in original_source
        source.write_text(original_source.replace(anchor, anchor + ' fields flag=flag detail=detail', 1))
        original = original.replace('def LEFT(flag,detail): return flag', 'def LEFT(flag,detail): return True')
        original = original.replace(",row(flag=False,detail=False,expect=False,why='refusal with baseline detail')", '', 1)
    policy.write_text(original)
    model = load(model.cfg)
    assert not model.errors, model.errors
    engine = Engine(model)
    child, top = model.rules[identifier], model.rules['TOP']
    with native(engine):
        assert any(not cell[field] for cell, _, _ in engine.cases(top, top.homes[0], 'cells'))
        # A completed earlier item can supply only a verdict and the declared outcome domain.
        parts = [{'kind': 'rules', 'verdict': 'ok'}]
        kinds = ('rows', 'cells', 'live') if model.deep else ('rows', 'cells')
        parts += [{'kind': kind, 'target': home.target, 'verdict': 'ok'} for home in child.homes for kind in kinds]
        contract = engine.contract_summary(child, parts=parts)
        assert contract['verdict'] == 'ok' and contract['complete'] and contract['outcomes'] == [['bool', 'True']]
        assert any(not cell[field] for cell, _, _ in engine.cases(top, top.homes[0], 'cells'))


def test_an_unreadable_lower_domain_does_not_claim_joint_coverage(tmp_path):
    model, engine = project(tmp_path, unreadable=True)
    with native(engine):
        result = engine.run_home(model.rules['TOP'], model.rules['TOP'].homes[0], 'cells')
    assert result['verdict'] == 'grey', result
    assert any('complete rules' in reason for reason in result['grey'])
    assert not result['composition']['checked_all_witnesses']
    assert not result['composition']['finite_domain']

