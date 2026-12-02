"""Static source navigation follows direct anchors and Flow reading bindings."""
from contextlib import closing

from flowguard.intent import anchors, cache, cli
from flowguard.intent.config import load_config
from flowguard.structure import build


APP = '''# flowguard: same grace(days: day) -> allowed: bool calibrated_by=tests/test_app.py::test_allowed
def owner(days: int) -> bool:
    return days <= 3
# flowguard: same grace(days: day) -> allowed: bool
def declared_copy(days: int) -> bool:
    return days <= 3
# flowguard: same preview(days: day) -> visible: bool
def declared_separate(days: int) -> bool:
    return days <= 3
def missed_payment_copy(days: int) -> bool:
    """The same payment policy copied into another channel."""
    return days <= 3
def chart_preview(days: int) -> bool:
    """An independent chart rendering window, not a payment eligibility policy."""
    return days <= 3
'''

RULE = '''from flowguard.intent import rule, row
OWNER = 'grace'
@rule('GRACE', decides='payment eligibility', fields={'days':int},
      source='doc POLICY.md "Late payments have a three day grace."', anchor=OWNER)
def GRACE(days):
    return days <= 3
GRACE.rows(row(days=4, expect=False, why='fourth day refused'))
'''


def project(tmp_path, *, flow_only=False, wildcard=False):
    root = tmp_path/'project';root.mkdir()
    (root/'app.py').write_text(APP)
    (root/'POLICY.md').write_text('Late payments have a three day grace.\n')
    (root/'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["POLICY.md"]\n')
    folder=root/'tests/intent';folder.mkdir(parents=True)
    (root/'tests/test_app.py').write_text('''from app import owner
import pytest
# flowguard: event case(days: int) calibrated_by=tests/test_app.py::test_allowed[2]
@pytest.mark.parametrize('days',[2])
def test_allowed(days: int):
    assert owner(days) == (days <= 3)
''')
    body=RULE
    if flow_only:
        body=body.replace(', anchor=OWNER','')
        body += '''
from flowguard.intent import flow,Node as N,Read as R,Relation as Rel
POINTS=(N('scenario','case'),N('answer','grace',phase='return'))
flow('CASE_MODEL',source='assumed: explicit test scenario and actual return',nodes=POINTS,
     edges=(('scenario','answer'),),
     relations=(Rel(GRACE,{'days':R('scenario','arg.days')},R('answer'),on='answer'),))
'''
        if wildcard:body=body.replace('from flowguard.intent import flow,Node as N,Read as R,Relation as Rel',
                                      'from flowguard.intent import *\nN=Node\nR=Read\nRel=Relation')
    (folder/'policy.py').write_text(body)
    return root,load_config(root)


def test_direct_rule_show_finds_actual_source_and_calibration_without_import(tmp_path,capsys):
    root,cfg=project(tmp_path)
    path=cfg.intent/'policy.py';path.write_text('raise RuntimeError("navigation must not execute project intent")\n'+path.read_text())
    facts=cache.scan(cfg)
    assert facts['rules']['GRACE']['anchors']==['grace']
    assert cli.show(cfg,'GRACE')==0
    text=capsys.readouterr().out
    assert 'anchor grace -> app:owner app.py:2' in text
    assert 'calibrated_by=tests/test_app.py::test_allowed' in text
    assert 'unbound candidate app:missed_payment_copy app.py:10:' in text
    assert 'unbound candidate app:chart_preview app.py:13:' in text
    assert 'unbound candidate app:declared_copy ' not in text
    assert 'unbound candidate app:declared_separate ' not in text


def test_flow_relation_only_rule_and_flow_show_both_resolve_their_nodes(tmp_path,capsys):
    root,cfg=project(tmp_path,flow_only=True)
    facts=cache.scan(cfg)
    assert facts['rules']['GRACE']['homes']==[]
    assert set(facts['rules']['GRACE']['anchors'])=={'grace','case'}
    assert facts['rules']['GRACE']['flows']==['CASE_MODEL']
    assert cli.show(cfg,'GRACE')==0
    text=capsys.readouterr().out
    assert 'via flow CASE_MODEL' in text and 'app:owner app.py:2' in text
    assert 'tests/test_app.py::test_allowed[2]' in text
    assert cli.show(cfg,'CASE_MODEL')==0
    model=capsys.readouterr().out
    assert 'anchor grace' in model and 'anchor case' in model


def test_flow_constructor_wildcard_aliases_reuse_the_loader_alias_owner(tmp_path):
    _,cfg=project(tmp_path,flow_only=True,wildcard=True)
    facts=cache.scan(cfg)
    assert set(facts['rules']['GRACE']['anchors'])=={'grace','case'}
    assert facts['rules']['CASE_MODEL']['navigation_unknown']==[]


def test_imported_rule_alias_and_literal_node_alias_are_resolved_without_import(tmp_path):
    _,cfg=project(tmp_path)
    path=cfg.intent/'policy.py';path.write_text('raise RuntimeError("never import")\n'+RULE)
    (cfg.intent/'relations.py').write_text('''from .policy import GRACE as payment
from flowguard import intent as fg
SOURCE='case'
NODES=(fg.Node('source',SOURCE),fg.Node('destination','grace'))
fg.flow('IMPORTED',source='assumed: source navigation',nodes=NODES,
    relations=(fg.Relation(payment,{'days':fg.Read('source','arg.days')},fg.Read('destination')),))
''')
    facts=cache.scan(cfg)
    assert set(facts['rules']['GRACE']['anchors'])=={'grace','case'}
    assert facts['rules']['GRACE']['flows']==['IMPORTED']
    assert facts['rules']['IMPORTED']['navigation_unknown']==[]


def test_unresolved_flow_navigation_is_information_not_a_new_load_gate(tmp_path):
    _,cfg=project(tmp_path,flow_only=True)
    path=cfg.intent/'policy.py'
    path.write_text(path.read_text().replace("R('answer')","R('absent')")
                    .replace("{'days':R('scenario','arg.days')}",'read_inputs()'))
    facts=cache.scan(cfg)
    assert facts['errors']==[]
    unknown=facts['rules']['CASE_MODEL']['navigation_unknown']
    assert 'reading node: absent' in unknown
    assert 'input mapping: read_inputs()' in unknown


def test_short_source_hints_are_globally_capped_and_full_keeps_all(tmp_path,capsys):
    root,cfg=project(tmp_path)
    (root/'app.py').write_text(APP[:APP.index('# flowguard: same grace',1)] +
        ''.join(f'def copy_{i}(days: int)->bool:\n    return days <= 3\n'for i in range(7)))
    path=cfg.intent/'policy.py';path.write_text(RULE)
    assert cli.show(cfg,'GRACE')==0
    short=capsys.readouterr().out
    assert short.count('unbound candidate ')==3 and '4 more source candidates' in short
    assert cli.show(cfg,'GRACE',full=True)==0
    full=capsys.readouterr().out
    assert full.count('unbound candidate ')==7


def test_red_and_grey_cached_findings_remain_in_short_show(tmp_path,capsys,monkeypatch):
    _,cfg=project(tmp_path)
    data=cache.read(cfg)
    messages=[f'precise red {i}'for i in range(12)]+[f'precise grey {i}'for i in range(12)]
    data['results']={'GRACE':{'items':{'reading':{'verdict':'red','red':messages[:12],'grey':messages[12:],'info':[]}}}}
    monkeypatch.setattr(cache,'read',lambda _:data)
    assert cli.show(cfg,'GRACE')==0
    text=capsys.readouterr().out
    assert all(message in text for message in messages)


def test_unmodelled_anchor_is_an_information_pointer_not_a_failure(tmp_path,capsys):
    """An anchor no rule names is no failure. A `same` agreement is compared without a model (gate-6: Planning Tool's
    `show ISO_WEEKS_IN_YEAR` said `info: not referenced by a current model`), so its view says nothing of one; the
    anchor is still among those no model references."""
    root=tmp_path/'project';root.mkdir();(root/'app.py').write_text(APP[:APP.index('# flowguard: same grace',1)])
    cfg=load_config(root)
    assert cli.show(cfg,'grace')==0
    out=capsys.readouterr().out
    assert out.startswith('show grace\n') and 'anchor grace -> ' in out and 'not referenced by a current model' not in out, out
    with closing(build(root,root/'outside-map.sqlite')) as graph:index=anchors.collect(graph)
    assert cli._unmodelled(index, cache.scan(cfg), root=cfg.root) == ['grace']


def test_dynamic_navigation_ref_stays_unknown_without_becoming_a_load_failure(tmp_path,capsys):
    _,cfg=project(tmp_path)
    path=cfg.intent/'policy.py';path.write_text(RULE.replace('anchor=OWNER','anchor=choose_anchor()'))
    facts=cache.scan(cfg)
    assert facts['errors']==[]
    assert facts['rules']['GRACE']['anchors']==['unresolved:choose_anchor()']
    assert cli.show(cfg,'GRACE')==0
    assert 'navigation unknown: unresolved:choose_anchor()' in capsys.readouterr().out


def test_actual_state_reading_counts_as_a_model_reference(tmp_path):
    root,cfg=project(tmp_path,flow_only=True)
    path=root/'app.py'
    path.write_text(path.read_text()+'''\n# flowguard: states Work.status = new | ready
class Work:
    status = 'new'
''')
    intent=cfg.intent/'policy.py'
    intent.write_text(intent.read_text().replace("R('answer')", "R('answer','state.Work.status',equals='ready')"))
    facts=cache.scan(cfg)
    assert 'Work.status' in facts['rules']['GRACE']['anchors']
    assert 'Work.status' in facts['rules']['CASE_MODEL']['anchors']
    with closing(build(root,root/'outside-map.sqlite')) as graph:index=anchors.collect(graph)
    assert 'Work.status' not in cli._unmodelled(index,facts)


def test_missing_plugin_counts_direct_anchors_without_executing_intent(tmp_path):
    root,cfg=project(tmp_path)
    path=cfg.intent/'policy.py'
    path.write_text('raise AssertionError("diagnostics must not execute intent")\n'+path.read_text())
    facts=cache.scan(cfg)
    declared,unresolved=cache.declaration_names(cfg,facts)
    assert len([name for name in declared if name.startswith('GRACE[')])==5
    assert not any(name.endswith(':live]') for name in declared)
    declared,unresolved=cache.declaration_names(cfg,facts,deep=True)
    assert len([name for name in declared if name.startswith('GRACE[')])==7
    assert unresolved==[]
    assert 'GRACE[app.owner:cells]' in declared and 'GRACE[app.declared_copy:live]' in declared


def test_show_never_marks_a_look_alike_of_another_field_or_boundary_as_the_same_decision(tmp_path, capsys):
    # `strong` means the same decision sites; a look-alike was neither run nor matched by site.
    import json
    root = tmp_path / 'grace'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[tool.flowguard]\n', encoding='utf-8')
    (root / 'app.py').write_text('# flowguard: same GRACE\n'
                                 'def owner(days: int) -> bool: return days <= 3\n'
                                 'def copy(days): return days <= 3\n'
                                 'def other_field(hours): return hours <= 72\n'
                                 'def next_boundary(days): return days <= 4\n', encoding='utf-8')
    assert cli.show(load_config(root), 'GRACE', full=True) == 0
    rows = {row['id']: row for row in (json.loads(line.partition('unbound candidate ')[2])
                                        for line in capsys.readouterr().out.splitlines() if 'unbound candidate ' in line)}
    assert {'app:other_field', 'app:next_boundary'} <= rows.keys(), rows
    for name in ('app:other_field', 'app:next_boundary'):
        assert rows[name]['strength'] == 'look-alike' and rows[name]['how'] == 'look-alike', rows[name]
        assert rows[name]['reason'].startswith('look-alike, not run: '), rows[name]
    assert all(row['strength'] != 'strong' or row['how'] != 'look-alike' for row in rows.values()), rows


def test_show_ignores_empty_historical_sites_but_keeps_their_signed_peers(tmp_path, capsys):
    from tests._pure_helpers import git, write

    files = {
        'app/parts.py': 'def read_limit(node, flag):\n    if flag:\n        return 2\n    if node.version >= 3:\n        return 1\n    return 0\n',
        'app/display.py': 'from app.parts import read_limit\n\ndef present(node):\n    return read_limit(node, True)\n',
        'app/toggle.py': 'def enabled(flag):\n    if flag:\n        return True\n    return False\n',
        'app/copy.py': 'def copy_limit(node):\n    return node.version >= 3\n',
    }
    for path, body in files.items():
        write(tmp_path, path, body)
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'previous policy')
    cfg = load_config(tmp_path)
    for target in ('app/parts.py:read_limit', 'app/toggle.py:enabled'):
        assert cli.show(cfg, target) == 0
        capsys.readouterr()

    write(tmp_path, 'app/parts.py', 'def read_limit(node, flag):\n    if flag == "on":\n        return 2\n    if node.version >= 4:\n        return 1\n    return 0\n')
    write(tmp_path, 'app/toggle.py', 'def enabled(flag):\n    return flag\n')
    assert cli.show(cfg, 'app/toggle.py:enabled') == 0
    text = capsys.readouterr().out
    assert 'copies not searched:' in text
    assert 'stale copy?' not in text
    assert cli.show(cfg, 'app/parts.py:read_limit') == 0
    text = capsys.readouterr().out
    assert 'present' in text
    assert 'stale copy? still matches old 3' in text


def test_show_keeps_a_caller_after_historical_method_sites_disappear(tmp_path, capsys):
    from tests._pure_helpers import git, write

    template = '''\
class Viewer:
    def frontend(self):
        return self._fit()

    def _fit(self):
{body}
'''
    path = 'viewer.py'
    git(tmp_path, 'init', '-q', '-b', 'main')
    write(tmp_path, path, template.format(body='        if self.ready:\n            return 1\n        return 2'))
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'previous viewer')
    cfg = load_config(tmp_path)
    assert cli.show(cfg, 'viewer.py:Viewer._fit') == 0
    capsys.readouterr()
    write(tmp_path, path, template.format(body='        width, height = self.bounds()\n        return width < height'))
    assert cli.show(cfg, 'viewer.py:Viewer._fit') == 0
    capsys.readouterr()
    write(tmp_path, path, template.format(body='        return self.bounds()'))
    assert cli.show(cfg, 'viewer.py:Viewer._fit') == 0
    output = capsys.readouterr().out
    assert 'call: Viewer.frontend' in output
    assert 'copies not searched:' in output
