"""Prepare templates and confirm input balance. Does not dispatch any live job or write to a trial ledger."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FunctionType, SimpleNamespace
import json, sys
if not __debug__:
    raise SystemExit('Assertions required')
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'panel-v3')]
from project import p,parity,design,fold_evidence,sha,encode,index,require,write,PROMPT
anchor=json.loads((HERE/'identity.json').read_text())
def agenda(run,label,location):
    if label!='K6':
        return p.create_materials(run,label,location)
    require(sha((HERE/'project.py').read_bytes())==anchor['case'],'qualification code changed')
    require(sha(PROMPT)==anchor['prompt'],'qualification text changed')
    info=design(location,parity.clean_activation(run,run.scratch))
    qualified=p.area_for('qual-agenda-independent')/'materials/K6'
    for version in ('start','seeded'):
        for arm in 'AB':
            key=arm+'-'+version
            require(p.snapshot(qualified/key)==p.snapshot(location/key), 'ordinary or log project changed')
    require(sha(encode(info['inputs']['A-seeded']))==anchor['start'],'input altered')
    return info

def build(area,commit,source,venv,seed):
    inp=SimpleNamespace(commit=commit,source=source,venv=venv,seed=seed,actions=40,scripted_order=False)
    prepare=FunctionType(p.prepare.__code__,dict(p.prepare.__globals__,create_materials=agenda))
    prepared=prepare(area,inp)
    assert prepared['candidate']['commit']==commit
    print('unscored templates',prepared)
    assert prepared['seed_trials']==60 and prepared['chain_trials']==24 and prepared['templates']==7
    assert not list((area/'desk'/'receipts').iterdir())
    return prepared

def validate(area):
    plan=p.plan_for(area)
    require(not plan['scripted_order'] and plan['actions']==40,'unregistered action variant')
    case=area/'materials'/'K6'
    require((case/'prompt3.txt').read_bytes()==PROMPT,'unknown prompt')
    engine=p.new_runtime(area,plan)
    with TemporaryDirectory(dir=area/'tmp') as tmp:
        root=Path(tmp)/'project'
        start=p.snapshot(case/'C-start')
        current=p.snapshot(case/'C-seeded')
        state=p.repository(root,start,current)
        def invoke(*argv,task=None):
            outcome=engine.run(root,'guard',*argv,task=task)
            require(outcome['exit']==0 and outcome['fully_drained'], 'failed tool calibration')
            return outcome['feedback']
        brief=invoke('new-task','-',task=PROMPT)
        rules=invoke('show','rules','--full')
        rule=invoke('show','rule.Q601')
        require(invoke('show','Q601')==rule,'identifier lookup differs')
        doc=invoke('show','decisions.md','--full')
        require('Q601' in doc,'decision absent from named document')
        evidence=fold_evidence(brief,rules,rule,(root/'.flowguard/rules.toml').read_text(),
                               (root/'decisions.md').read_text(),sha(PROMPT))
        require(evidence['folded'] and evidence['full_rows']==37, 'folding qualification failed')
        require(p.snapshot(root)==current,'setup changed the project')
        print('entry check',state,evidence)
    parity.TESTS['K6']='public_names'
    parity.main(area.name)
    assert not list((area/'desk'/'receipts').iterdir())
    print('ordinary runs, setup and catalog checks finished without dispatch')

if __name__=='__main__':
    op,name,*rest=sys.argv[1:]
    area=p.area_for(name)
    if op=='build':
        assert len(rest)==4
        build(area,*rest)
    elif op=='validate':
        assert not rest
        validate(area)
    else:
        raise SystemExit('choose build or validate')

