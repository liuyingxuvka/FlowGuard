"""Retired public calls refuse explicitly; source bindings retain real cache/proof boundaries."""
from contextlib import closing
from pathlib import Path

import pytest

from flowguard.intent import api,calibration,history
from flowguard.intent.engine import Engine
from flowguard.intent.loader import load
from flowguard.intent import deps
from flowguard.structure import build
from tests.intent_engine._source_fixture import annotate,source_sessions
from tests.intent_engine.test_incremental import fixture,execute


def test_removed_adapter_execution_is_not_a_second_public_path():
    assert not hasattr(api,'Home')
    assert not hasattr(api.Rule,'home')
    assert not hasattr(Engine,'call_adapter')
    assert not hasattr(Engine,'run_distinct')
    assert not (Path(api.__file__).parent/'guards.py').exists()


@pytest.mark.parametrize('old',["@R.home('app:accept')\ndef mirror(c,fn):return c.days<=3\n",'from flowguard.intent.api import Home\n'])
def test_old_binding_is_refused_before_intent_execution_with_a_rebuild_route(tmp_path,old):
    (tmp_path/'tests/intent').mkdir(parents=True)
    (tmp_path/'tests/intent/policy.py').write_text('raise RuntimeError("must not execute")\nfrom flowguard.intent import rule\n@rule("R",decides="eligibility",fields={"days":int},source="assumed: fixture")\ndef R(days):return days<=3\n'+old)
    model=load(root=tmp_path)
    assert model.errors and all('removed'in e['msg']and'rebuild'in e['msg']for e in model.errors)


# 5.0 removed the intent API 4.3 announced; each name says what to do instead (design 4.7: never ignored silently).
FLOW_ORDER = 'declare the order as flow(ID, source=..., nodes=[Node(...), ...], edges=[...])'
NO_STATE_CHANGES = 'delete it; use an ordinary test to check the state change'
REMOVED = {
    'precedes': 'precedes was removed in 5.0 -> ' + FLOW_ORDER,
    'guarded_by': 'guarded_by was removed in 5.0 -> ' + FLOW_ORDER,
    'transitions': 'transitions was removed in 5.0 -> ' + NO_STATE_CHANGES,
    'Transition': 'Transition was removed in 5.0 -> ' + NO_STATE_CHANGES,
    'flow(transitions=)': 'flow(transitions=) was removed in 5.0 -> delete transitions= from this flow; 5.0 checks no state changes',
    'checks': 'checks was removed in 5.0 -> bind the rule to its scenario test with flow(ID, ..., relations=[Relation(RULE, {...}, Read(...))])',
    'distinct': ('distinct was removed in 5.0 -> delete it; make rules sharing a decides= key agree where they overlap, and '
                 'python -m flowguard known add copies:NAME --act ignore --why TEXT records copies that are meant to differ '
                 'once python -m flowguard check --all lists them'),
    'structure_rule': ('structure_rule was removed in 5.0 -> delete it; use the ledger for a fallback '
                       'or an ordinary test for the source fact'),
    'allow': 'allow was removed in 5.0 -> delete it with its structure_rule',
    'states': 'states() was removed in 8.0 -> write an ordinary test, or a rule with rows',
}


@pytest.mark.parametrize('old,found', [
    ('from flowguard.intent import precedes, guarded_by\nprecedes("SAVED", "PUBLISHED")\n', [(2, 'precedes'), (2, 'guarded_by')]),
    ('from flowguard.intent import transitions, checks\n', [(2, 'transitions'), (2, 'checks')]),
    ('from flowguard.intent.api import Transition, structure_rule, allow\n', [(2, 'Transition'), (2, 'structure_rule'), (2, 'allow')]),
    ("import flowguard.intent as fg\nfg.distinct('A', 'B', why='different roles', source='assumed: separation')\n", [(3, 'distinct')]),
    ("from flowguard.intent import distinct as separate\nseparate('A', 'B', why='different roles', source='assumed: separation')\n",
     [(2, 'distinct')]),
    ("from flowguard.intent import distinct\n@distinct('A', 'B', why='different roles', source='assumed: separation')\n"
     "def adapter(c, fn): raise RuntimeError('cannot be called')\n", [(2, 'distinct')]),
    ("from flowguard.intent import *\n@structure_rule('PATHS', source='assumed: paths')\ndef PATHS(graph): return []\n"
     "def own(checks): return checks\n", [(3, 'structure_rule')]),
    ("from flowguard.intent import flow, Node\nflow('F', source='assumed: f', nodes=[Node('a')], edges=[], transitions=[])\n",
     [(3, 'flow(transitions=)')]),
    ("from flowguard.intent.api import states as values\n", [(2, 'states')]),
    ("import flowguard.intent as fg\nfg.states('orders:Order.level', ['open'], source='assumed: fixture')\n",
     [(3, 'states')]),
    ("from flowguard.intent import *\nstates('orders:Order.level', ['open'], source='assumed: fixture')\n",
     [(3, 'states')]),
    ("from flowguard.intent import api as intent_api\n"
     "intent_api.states('orders:Order.level', ['open'], source='assumed: fixture')\n", [(3, 'states')]),
    ("from flowguard.intent import *\ndef f(states): return states\n"
     "states('orders:Order.level', ['open'], source='assumed: fixture')\n", [(4, 'states')]),
    ("fg = None\nimport flowguard.intent as fg\n"
     "fg.states('orders:Order.level', ['open'], source='assumed: fixture')\n", [(4, 'states')]),
    ("import flowguard.intent as fg\nfg.states('orders:Order.level', ['open'], source='assumed: fixture')\n"
     "fg = None\n", [(3, 'states')]),
])
def test_a_removed_intent_name_is_refused_before_the_file_runs_with_what_to_do(tmp_path, old, found):
    (tmp_path/'tests/intent').mkdir(parents=True)
    (tmp_path/'tests/intent/policy.py').write_text('raise RuntimeError("must not execute")\n' + old)
    expected = [dict(file='tests/intent/policy.py', line=line, msg=REMOVED[name]) for line, name in found]
    assert load(root=tmp_path).errors == expected
    from flowguard.intent import cache
    from flowguard.intent.config import load_config
    assert cache.scan(load_config(tmp_path))['errors'] == expected        # the static screen and history read the same


def test_a_local_states_name_is_still_ordinary_python(tmp_path):
    intent = tmp_path / 'tests/intent'
    intent.mkdir(parents=True)
    (intent / 'policy.py').write_text(
        'from flowguard.intent import *\n'
        'from flowguard.intent import api, api as typed, api as local_class, api as conditional\n'
        'from types import SimpleNamespace\n'
        'def states(): return 1\n'
        'api = SimpleNamespace(states=lambda: 2)\n'
        'typed: object = SimpleNamespace(states=lambda: 3)\n'
        'class local_class:\n'
        '    @staticmethod\n'
        '    def states(): return 4\n'
        'if True:\n'
        '    conditional = SimpleNamespace(states=lambda: 5)\n'
        'direct = api.states()\n'
        'annotated = typed.states()\n'
        'from_class = local_class.states()\n'
        'from_conditional = conditional.states()\n'
        'assert (states(), direct, annotated, from_class, from_conditional) == (1, 2, 3, 4, 5)\n')
    model = load(root=tmp_path)
    assert model.errors == [] and model.declared_items() == []


def test_a_removed_name_read_in_python_raises_what_to_do():
    import flowguard.intent as fg
    for name in ('precedes', 'guarded_by', 'transitions', 'Transition', 'checks', 'distinct', 'structure_rule', 'allow', 'states'):
        for module in (fg, api):
            with pytest.raises(api.IntentError) as raised:
                getattr(module, name)
            assert str(raised.value) == REMOVED[name]
        assert name not in fg.__all__ and name not in api.__all__
    with pytest.raises(api.IntentError, match=r'line \d+: flow\(transitions=\) was removed in 5\.0 -> delete transitions='):
        fg.flow('F', source='assumed: f', nodes=[fg.Node('a')], edges=[], transitions=())
    with pytest.raises(AttributeError):
        fg.no_such_name


def test_a_removed_name_and_a_rule_marker_are_red_lines_of_the_block_in_pytest_and_check(tmp_path):
    from tests.intent_engine._cli_fixture import block, last
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest
    root = _project(tmp_path / 'p', {
        'orders.py': '''
            def accept(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_orders.py': '''
            import pytest
            from orders import accept

            @pytest.mark.rule('ACCEPT')
            def test_accept():
                assert accept(3)
        ''',
        'tests/intent/order_rules.py': '''
            from flowguard.intent import precedes
            precedes('SAVED', 'PUBLISHED', source='assumed: a draft is saved before it is published')
        ''',
        # a removed name the file reaches only when it runs: the same line, its replacement the step, nothing cut
        'tests/intent/same_rules.py': '''
            from flowguard.intent import api
            getattr(api, 'distinct')('A', 'B')
        ''',
        'tests/intent/states_rules.py': '''
            from flowguard.intent import states
            states('orders:Order.level', ['open'], source='assumed: fixture')
        '''})
    lines = ['red: load tests/intent/order_rules.py:1: precedes was removed in 5.0 -> ' + FLOW_ORDER
             + '; until then none of its file is checked',
             'red: load tests/intent/same_rules.py:2: ' + REMOVED['distinct'] + '; until then none of its file is checked',
             'red: load tests/intent/states_rules.py:1: ' + REMOVED['states'] + '; until then none of its file is checked',
             'red: marker tests/test_orders.py:4: pytest.mark.rule was removed in 5.0 -> delete the marker; a rule is checked at '
             'its anchors, not through marked tests']
    for command in (_pytest, _cli):
        result, text = command(root, '-q') if command is _pytest else command(root, 'check', '--all')
        assert result.returncode == 1, text
        if command is _pytest:
            headline, *daily = block(result)
            assert ': 4 red;' in headline
            assert sorted(daily) == [line.replace('tests/intent/', '').replace('tests/test_orders.py', 'test_orders.py')
                                     for line in lines], text
        saved = last(root)
        assert sorted(line for line in saved.splitlines() if line.startswith('red: ')) == lines, saved
        assert 'deprecated' not in result.stderr and 'PytestUnknownMarkWarning' not in text, text


def test_a_retired_states_api_in_a_collected_test_file_refuses_before_import(tmp_path):
    from tests.intent_engine._cli_fixture import last
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest

    root = _project(tmp_path / 'project', {
        'tests/intent/test_old_states.py': """
            from pathlib import Path
            Path('old-module-ran').touch()
            from flowguard.intent import states

            def test_would_run():
                assert False
        """,
        'tests/intent/test_retained.py': """
            from pathlib import Path

            def test_an_ordinary_test_runs():
                Path('ordinary-ran').touch()
        """,
    })
    for command, arguments in ((_pytest, ('-q',)), (_cli, ('check', '--all'))):
        result, text = command(root, *arguments)
        assert result.returncode == 1, text
        assert not (root / 'old-module-ran').exists()
        assert (root / 'ordinary-ran').exists()
        (root / 'ordinary-ran').unlink()
        assert [line for line in last(root).splitlines() if line.startswith('red: ')] == [
            'red: load tests/intent/test_old_states.py:3: ' + REMOVED['states'] + '; until then none of its file is checked'
        ]


RULE_OPTION_STEPS = {
    'overrides': 'write the agreed exception in the predicates so overlapping rules agree',
    'supersedes': 'keep the rule ID and its homes, update its source, and use row(retired=...) for a retired case',
    'total': 'exercise the required cases in an ordinary test',
    'uses': 'declare the lower reading with a Flow Node and Relation, or cover it with an ordinary test',
    'confirmed': 'cite the recorded owner words, choice or authorized document directly',
}
RULE_ARGUMENTS = "'R', 'decision', 'assumed: example', {'flag': bool}"


def _retired_rule_refusal(option):
    return f'rule(..., {option}=...) was removed in 8.0 -> {RULE_OPTION_STEPS[option]}'


@pytest.mark.parametrize('option', RULE_OPTION_STEPS)
def test_retired_rule_options_reject_dynamic_keywords_before_registration(option):
    options = {option: object()}
    with pytest.raises(api.IntentError) as raised:
        api.rule('R', 'decision', 'assumed: example', {'flag': bool}, **options)
    assert str(raised.value) == _retired_rule_refusal(option)


@pytest.mark.parametrize('imports, spelling, argument, option', [
    ('from flowguard.intent import rule', 'rule', 'overrides=()', 'overrides'),
    ('from flowguard.intent import rule as decide', 'decide', 'supersedes=()', 'supersedes'),
    ('from flowguard.intent import api', 'api.rule', '**{**{"total": True}}', 'total'),
    ('import flowguard.intent.api as sdk', 'sdk.rule', 'uses=()', 'uses'),
    ('from flowguard.intent.api import *', 'rule', 'confirmed=None', 'confirmed'),
])
def test_retired_rule_options_are_refused_before_evaluating_saved_decorators(tmp_path, imports, spelling, argument, option):
    from flowguard.intent import cache
    from flowguard.intent.config import load_config

    path = tmp_path / 'tests/intent/policy.py'
    path.parent.mkdir(parents=True)
    path.write_text(f'raise RuntimeError("must not execute")\n{imports}\n'
                    f'@{spelling}({RULE_ARGUMENTS}, {argument})\n'
                    'def decide_case(flag): return flag\n')
    expected = [dict(file='tests/intent/policy.py', line=3, msg=_retired_rule_refusal(option))]
    cfg = load_config(tmp_path)
    assert load(cfg).errors == expected
    assert cache.scan(cfg)['errors'] == expected


def test_retired_rule_positional_slots_cannot_bind_retained_options():
    # Values of the former options are irrelevant. In particular, a former
    # fifth argument cannot become equivalent= after deleting those options.
    old_args = ('R', 'decision', 'assumed: example', {'flag': bool}, (), (), True, (), None)
    with pytest.raises(api.IntentError) as raised:
        api.rule(*old_args, equivalent=('app.py:2', 'an independent equivalence reason'))
    assert str(raised.value) == _retired_rule_refusal('overrides')


def test_multiple_retired_rule_options_keep_their_own_load_steps(tmp_path):
    from tests.intent_engine._cli_fixture import last
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest

    root = _project(tmp_path / 'p', {
        'tests/intent/test_positions.py': f"""
            from pathlib import Path
            from flowguard.intent import rule
            Path('obsolete-module-ran').touch()
            @rule({RULE_ARGUMENTS}, *[(), (), True, (), None])
            def decide_case(flag):
                return flag
        """,
        'tests/intent/runtime_keyword.py': f"""
            from flowguard.intent import rule
            options = {{'total': True}}
            @rule('RUNTIME', 'decision', 'assumed: example', {{'flag': bool}}, **options)
            def decide_case(flag):
                return flag
        """,
    })
    expected = {f'red: load tests/intent/test_positions.py:4: {_retired_rule_refusal(option)}; '
                'until then none of its file is checked' for option in RULE_OPTION_STEPS}
    expected.add(f'red: load tests/intent/runtime_keyword.py:3: {_retired_rule_refusal("total")}; '
                 'until then none of its file is checked')
    for command, arguments in ((_pytest, ('-q',)), (_cli, ('check', '--all'))):
        result, output = command(root, *arguments)
        assert result.returncode == 1 and not (root / 'obsolete-module-ran').exists(), output
        lines = last(root).splitlines()
        assert {line for line in lines if line.startswith('red: ')} == expected, lines


def test_ordinary_calls_with_the_same_option_names_remain_ordinary(tmp_path):
    path = tmp_path / 'tests/intent/local.py'
    path.parent.mkdir(parents=True)
    path.write_text("""
from flowguard.intent import rule
from types import SimpleNamespace

def rule(*, total, confirmed):
    return total and confirmed

answer = rule(total=True, confirmed=True)
ordinary = SimpleNamespace(rule=rule)
other_answer = ordinary.rule(total=True, confirmed=True)
assert answer and other_answer
""")
    model = load(root=tmp_path)
    assert model.errors == [] and model.declared_items() == []


def test_source_contract_change_invalidates_with_Map_function_and_file_scope(tmp_path):
    root,cfg,module=fixture(tmp_path)
    outside=root/'outside.py'
    outside.write_text('def unrelated(x): return x + 1\n')
    model,graph,saved,result=execute(cfg)
    assert not saved['reasons'] and result['verdict']=='ok'
    target=module+':accept'
    node_key,file_key='node:'+target,'file:'+module+'.py'
    assert saved['dependencies'][node_key]==graph.node(target)['fp']
    assert file_key in saved['dependencies']
    state={'deps':{'LIMIT':saved},'results':{'LIMIT':{'items':{'cells':result}}}}
    source=root/(module+'.py')
    original=source.read_text()
    graph.close()
    outside.write_text('def unrelated(x): return x + 99\n')
    with closing(build(root))as current:
        now=deps.Now(cfg,current)
        assert deps.stale(saved,now)==[]
        assert deps.reusable(state,'LIMIT',now)
    # The function fingerprint stays local, while the declared file dependency
    # conservatively invalidates any body change in that same file.
    source.write_text(original.replace('return x + 1','return x + 99'))
    with closing(build(root))as current:
        now=deps.Now(cfg,current)
        assert now(node_key)==saved['dependencies'][node_key]
        assert file_key in deps.stale(saved,now) and node_key not in deps.stale(saved,now)
        assert not deps.reusable(state,'LIMIT',now)
    contract=original.replace('LIMIT(x: x)','LIMIT(x: count)')
    assert contract!=original
    source.write_text(contract)
    with closing(build(root))as current:
        now=deps.Now(cfg,current)
        assert now(node_key)==saved['dependencies'][node_key]
        assert file_key in deps.stale(saved,now)
        assert not deps.reusable(state,'LIMIT',now)


def test_updating_the_same_rule_preserves_its_equivalence_and_current_source(tmp_path):
    path = tmp_path / 'tests/intent/policy.py'
    path.parent.mkdir(parents=True)
    (tmp_path / 'app.py').write_text(annotate('def accept(days): return days <= 3\n', 'accept', 'GRACE', {'days': 'int'}))
    declaration = """from flowguard.intent import rule, row
@rule('GRACE', decides='grace', fields={{'days': int}}, source={source!r},
      anchor='GRACE', quote='Only a three-day grace period.', equivalent=('app.py:2', 'an independent reason'))
def grace(days):
    return days <= 3

grace.rows(row(days=2, expect=True, why='the grace period is active'),
           row(days=4, expect=False, why='the grace period ended', retired='replaced by the current case'))
"""
    named = []
    for source in ('owner R1', 'owner R2'):
        path.write_text(declaration.format(source=source))
        model = load(root=tmp_path)
        assert model.errors == [] and list(model.rules) == ['GRACE'], model.errors
        rule = model.rules['GRACE']
        binding, = rule.homes
        assert isinstance(binding, api._AnchorBinding) and binding.target == 'app:accept'
        assert binding.equivalent == rule.equivalent == (('app.py:2', 'an independent reason'),)
        assert rule.source == source and rule.quote == 'Only a three-day grace period.'
        assert [row.inputs for row in rule.live_rows] == [{'days': 2}]
        assert rule.all_rows[1].retired == 'replaced by the current case'
        named.append(model.declared_items())
    assert named[0] == named[1] and len(named[0]) == 3


def test_separate_scenario_bindings_cannot_form_a_rule_cycle(tmp_path):
    from flowguard.intent.anchors import Anchor
    from flowguard.intent.config import load_config
    from flowguard.intent.loader import Model, ScenarioBinding, _validate

    model = Model(load_config(tmp_path))
    for identifier in ('A', 'B'):
        item = api.Rule(identifier, identifier, 'assumed: fixture', {'flag': bool}, lambda flag: flag)
        model.rules[identifier] = item
        model.file_of[identifier] = 'tests/intent/scenarios.py'
    anchor = Anchor('sensor', 'BOUND', 'app.py', 'app', 'bound', 1, 2)
    original = {'fields': {'flag': 'flag'}, 'children': {}}

    def bind(identifier, child):
        item = model.rules[identifier]
        plan = {'fields': {}, 'children': {child: {'field': 'flag', 'plan': original}}}
        item.homes.append(ScenarioBinding(item, None, anchor, anchor, {}, 'tests/test_scenario.py::test_case',
                                          argument_plan=plan))

    bind('A', 'B')
    _validate(model)
    assert model.errors == []
    bind('B', 'A')
    _validate(model)
    assert [error['msg'] for error in model.errors] == [
        'A: scenario witness mapping contains a rule cycle',
        'B: scenario witness mapping contains a rule cycle',
    ]


def test_old_unanchored_existing_function_is_unknown_not_invented_new_code(tmp_path):
    from tests.intent_engine.test_incremental import git
    root,cfg,module=fixture(tmp_path,'return x <= 4')
    source=root/(module+'.py')
    source.write_text('def accept(x): return x <= 4\n')
    git(root,'init','-q');git(root,'add','.');git(root,'commit','-qm','Old source predates the observation comment')
    old=git(root,'rev-parse','HEAD')
    source.write_text(annotate('def accept(x): return x <= 3\n','accept','LIMIT',{'x':'int'}))
    model=load(cfg);rule=model.rules['LIMIT']
    result=history.proven(cfg,rule,rule.live_rows[0],old)
    assert result['status']=='unknown',result
    assert any('no corresponding observation anchor' in r['reason']for r in result['homes'])


def test_history_tool_failure_cannot_satisfy_a_business_exception(tmp_path):
    (tmp_path/'tests/intent').mkdir(parents=True)
    (tmp_path/'app.py').write_text(annotate('def accept(x):return 7\n','accept','LIMIT',{'x':'int'}))
    (tmp_path/'tests/intent/policy.py').write_text('''from flowguard.intent import rule,row,Refused
@rule('LIMIT',decides='refusal',fields={'x':int},anchor='LIMIT',source='assumed: actual business refusal required')
def LIMIT(x):return Refused('Exception')
LIMIT.rows(row(x=4,expect=Refused('Exception'),why='a tool error is not the requested actual refusal'))
''')
    model=load(root=tmp_path);rule=model.rules['LIMIT']
    result=history._probe(tmp_path,rule,rule.live_rows[0])
    assert result['status']=='unknown',result
    assert any('observation unavailable'in r['reason']for r in result['homes'])
