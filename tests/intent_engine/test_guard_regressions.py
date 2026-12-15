"""The actual adapter/refusal reproductions from the supplied dogfood reports."""
from pathlib import Path
import textwrap
import uuid
import json
import subprocess

import pytest

from flowguard.intent.config import load_config
from flowguard.intent.engine import Engine
from flowguard.intent.loader import load
from tests.intent_engine._source_fixture import annotate, source_engine, source_sessions


def make(tmp_path, code, intent, helper='', *, bindings=None, retired=False):
    root = tmp_path / ('p' + uuid.uuid4().hex)
    root.mkdir()
    name = 'subject_' + uuid.uuid4().hex
    code=textwrap.dedent(code).replace('PKG',name)
    intent=textwrap.dedent(intent).replace('PKG',name)
    (root / 'tests/intent').mkdir(parents=True)
    for target,(anchor,parameters) in (bindings or {}).items():
        code=annotate(code,target,anchor,parameters)
    (root / (name + '.py')).write_text(code)
    (root / 'tests/intent/rules.py').write_text(intent)
    if helper:
        (root / ('tests/world_' + name + '.py')).write_text(textwrap.dedent(helper).replace('PKG', name))
    (root / 'pyproject.toml').write_text('[tool.flowguard]\nroots=[".","tests"]\n')
    model = load(load_config(root))
    if not retired:assert not model.errors, model.errors
    return model, source_engine(model)


STORE = '''
def open_store(): return {'members': [], 'next': 1}
def add_member(store, ended):
    identifier = store['next']
    store['next'] += 1
    store['members'].append({'id': identifier, 'ended': ended})
    return identifier
def lapse_notices(store):
    return [{'member_id': m['id']} for m in store['members'] if m['ended'] > 3]
'''
MEMBERS = '''
import PKG
def world(c):
    store = PKG.open_store()
    member = PKG.add_member(store, c.ended)
    return store, member
'''
NOTICE = '''
from flowguard.intent import rule,row
@rule('LAPSE',decides='lapse',fields={'ended':int},source='assumed: after grace')
def LAPSE(ended): return ended > 3
LAPSE.rows(row(ended=4,expect=True,why='the first lapsed day'))
'''


@pytest.mark.parametrize('body', [
    "store,member=world(c)\n    return c.ended in [n['member_id'] for n in fn(store)]",
    "store,member=world(c)\n    answer=c.ended>3\n    fn(store)\n    return answer",
])
def test_a_case_mirror_still_cannot_replace_the_result(tmp_path, body):
    old=NOTICE+"\n@LAPSE.home('PKG:lapse_notices')\ndef mirror(c,fn):\n    "+body+"\n"
    model,_=make(tmp_path,STORE,old,MEMBERS,retired=True)
    assert any('call adapters were removed' in e['msg']and'rebuild'in e['msg']for e in model.errors)


WORKSHOPS = '''
from datetime import date,timedelta
def open_store(): return {'workshops':{},'next':1}
def add_workshop(store,when,fee):
    identifier=store['next']
    store['next']+=1
    store['workshops'][identifier]={'when':when,'fee':fee}
    return identifier
def withdraw(store,identifier,today):
    workshop=store['workshops'][identifier]
    refund=workshop['when']-timedelta(days=2)>=today
    return refund and workshop['fee']!='0'
'''
WORKSHOP_WORLD = '''
from datetime import date,timedelta
import PKG
TODAY=date(2026,5,20)
def setup(days):
    store=PKG.open_store()
    return store,PKG.add_workshop(store,TODAY+timedelta(days=days),'10')
def rigged(c):
    store=PKG.open_store()
    return store,PKG.add_workshop(store,TODAY+timedelta(days=10),'10' if c.days_before>=2 else '0')
'''
WAIVE = '''
from flowguard.intent import rule,row
@rule('WAIVE',decides='waived',fields={'days_before':int},source='assumed: refund threshold')
def WAIVE(days_before): return None if days_before<0 else days_before>=2
WAIVE.rows(row(days_before=2,expect=True,why='two days is early enough'))
'''


def test_a_builder_cannot_encode_the_policy_in_a_fee(tmp_path):
    old=WAIVE+"\n@WAIVE.home('PKG:withdraw')\ndef rigged_builder(c,fn):\n    store,workshop=rigged(c)\n    return fn(store,workshop,TODAY)\n"
    model,_=make(tmp_path,WORKSHOPS,old,WORKSHOP_WORLD,retired=True)
    assert any('call adapters were removed' in e['msg']and'rebuild'in e['msg']for e in model.errors)








def test_retiring_a_case_keeps_the_rule_home_without_binding_another_anchor(tmp_path):
    code = 'def access(days): return days <= 7\ndef workshop(days): return days <= 3\n'
    intent = """from flowguard.intent import rule, row
@rule('GRACE', decides='grace', fields={'days': int}, anchor='ACCESS', source='assumed: new seven-day rule')
def GRACE(days): return days <= 7
GRACE.rows(row(days=4, expect=False, why='old fourth-day lesson', retired='new decision has seven days'),
           row(days=7, expect=True, why='new last grace day'))
"""
    model, _ = make(tmp_path, code, intent,
                    bindings={'access': ('ACCESS', {'days': 'int'}), 'workshop': ('WORKSHOP', {'days': 'int'})})
    assert model.errors == []
    grace = model.rules['GRACE']
    home, = grace.homes
    assert home.target.endswith(':access')
    old, current = grace.all_rows
    assert old.retired == 'new decision has seven days' and grace.live_rows == [current]


@pytest.mark.parametrize('calls_business_method', [False, True])
def test_selfuse_refusal_syntax_does_not_whitelist_its_business_methods(tmp_path, calls_business_method):
    intent = '''
    from flowguard.intent import Refused, rule
    @rule('REFUSAL',decides='refusal',fields={'refuse':bool},source='assumed: one refusal value')
    def REFUSAL(refuse):
        return BODY
    '''
    body = "Refused(ValueError, contains='unknown').matches(ValueError('unknown'))" if calls_business_method else "Refused(ValueError, contains='unknown') if refuse else True"
    model, engine = make(tmp_path, '', intent.replace('BODY', body))
    from flowguard.intent import Refused
    sdk_file = Refused.__init__.__code__.co_filename
    # This is exactly the self-hosting boundary: DSL implementation belongs to
    # the maintained project, while the declarations remain test-side code.
    engine.is_project = lambda filename: filename == sdk_file
    reasons = engine.independence(model.rules['REFUSAL'])
    assert bool(reasons) == calls_business_method, reasons
    if calls_business_method:
        assert any('circular' in reason for reason in reasons)


def test_a_real_proven_row_clears_and_preserves_the_display_star(tmp_path):
    from flowguard.intent import history
    from flowguard.structure import build
    from contextlib import closing

    root = tmp_path / ('proof_' + uuid.uuid4().hex)
    root.mkdir()
    module = root.name

    def git(*args):
        return subprocess.run(['git', '-C', str(root), '-c', 'user.name=proof', '-c', 'user.email=proof@example.invalid', *args],
                              check=True, capture_output=True).stdout.decode().strip()

    (root / 'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["policy.txt"]\n')
    (root / 'policy.txt').write_text('At most three days.\n')
    source = root / (module + '.py')
    source.write_text(annotate('def accept(days): return days <= 4\n','accept','LIMIT',{'days':'int'}))
    git('init', '-q')
    git('add', '.')
    git('commit', '-qm', 'Existing wrong fourth-day behavior')
    old = git('rev-parse', 'HEAD')
    source.write_text(annotate('def accept(days): return days <= 3\n','accept','LIMIT',{'days':'int'}))
    folder = root / 'tests/intent'
    folder.mkdir(parents=True)
    path = folder / 'rule.py'
    path.write_text(f'''from flowguard.intent import rule,row
@rule('LIMIT',decides='acceptance',fields={{'days':int}},anchor='LIMIT',source='doc policy.txt "At most three days."')
def LIMIT(days): return days <= 3
LIMIT.rows(row(days=4,expect=False,why='the real fourth-day correction'))
''')
    git('add', '.')
    git('commit', '-qm', 'Fix the home and retain its exact counterexample')
    model = load(load_config(root))
    assert not model.errors
    rule = model.rules['LIMIT']
    assert Engine(model).run_rules(rule)['provisional'] is True
    proof = history.proven(model.cfg, rule, rule.live_rows[0], base=old)
    assert proof['status'] == 'proven', proof
    assert proof['base'] == old
    from flowguard.intent import cache
    with cache.task_writer(model.cfg) as task:
        task.execute('INSERT INTO result VALUES(?,?,?,?,?)',
                     ('tests/intent/rule.py::LIMIT[rules]', 'LIMIT', 'ok',
                      json.dumps(dict(kind='rules', verdict='ok', provisional=True, proven_rows=[proof])), 1.0))
    result = Engine(model).run_rules(rule)
    assert result['provisional'] is False
    assert result['proven_rows'] == [proof]
    path.write_text(path.read_text().replace('expect=False', 'expect=True'))
    changed = load(model.cfg)
    result = Engine(changed).run_rules(changed.rules['LIMIT'])
    assert result['provisional'] is True
    assert result['proven_rows'] == []
    assert result['verdict'] == 'red'
