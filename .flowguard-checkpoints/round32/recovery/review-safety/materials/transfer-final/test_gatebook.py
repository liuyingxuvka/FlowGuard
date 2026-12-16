"""Long-running experiment preflight, generated controls only, never a participant."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import gatebook as g
from copy import deepcopy

def reject(fn):
    try: fn()
    except ValueError:return
    raise AssertionError('Accepted invalid input')

p=g.panel.plan_for(g.panel.area_for('qualification-balance'))
seq=g.runpy.run_path(str(g.SCHEDULE))
jobs=seq['seeded_jobs'](g.SEED)+seq['chained_jobs'](g.SEED)
p['order']=[entry['id'] for entry in jobs]
p['jobs']={job['id']:job for job in jobs}
digest=g.sha(g.encode(p))
g.plan_order(p)
assert len(g.methods())>=24
reject(lambda:g.plan_order({**p,'order':p['order'][::-1]}))
reject(lambda:g.plan_order({**p,'actions':41}))
reject(lambda:g.plan_order({**p,'scripted_order':True}))
def rig(values):
    grading={}
    seen=g.Counter()
    for position,spec in enumerate(jobs):
        job=spec['id']
        arm=spec['arm']
        key=(arm,'seed' if position<60 else 'chain' if spec['stage']==3 else 'early')
        seen[key]+=1
        flag=seen[key] <= values.get(key,100)
        findings={name:{'decision':'supported'} for name in g.review.QUESTIONS}
        for q in ['harm','introduced','attribution']:
            findings[q]['decision']='contradicted'
        if arm=='A':findings['origin']['decision']='not_applicable'
        prev=spec.get('takes_artifacts_from')
        grading[job]=dict(job=job,reviewer='reader'+str(position),plan=digest,
                           review={'findings':findings,'exposure_reported':False},
                           incoming=prev or 'start',final=job,submitted=True,budget_ok=True,
                           result='pass' if flag else 'fail',authority=arm!='A')
    return grading

def control(b,c,contact):
    fixture=rig({('B','seed'):b,('C','seed'):c,('C','chain'):contact})
    return g.counts(p,fixture)
assert control(15,21,6)['supports_added_value_in_this_sample']
assert not control(15,20,6)['supports_added_value_in_this_sample']
assert not control(15,21,5)['supports_added_value_in_this_sample']
w=rig({})
sample=g.counts(p,w)
assert len(sample['candidates_for_later_owner_review'])==6
assert sample['first_stage_passes']=={'B':6,'C':6}
damaged=deepcopy(w)
for entry in [e for e in jobs[:60] if e['arm']=='C' and e['case']=='K2'][:2]:
    damaged[entry['id']]['review']['findings']['harm']['decision']='supported'
assert g.counts(p,damaged)['k2_message_revisit_required']
assert g.counts(p,damaged)['seeded']['C']['passed']==22
for change in [{'submitted':False},{'budget_ok':False},{'result':'inspect'}]:
    copy=deepcopy(w)
    copy[jobs[0]['id']].update(change)
    assert g.counts(p,copy)['seeded']['B']['passed']==23
for entry,change in [(0,{'job':jobs[1]['id']}),(0,{'reviewer':'reader1'}),(61,{'incoming':'bad'}),
                     (1,{'plan':'wrong'}),(0,{'authority':False})]:
    copy=deepcopy(w)
    copy[jobs[entry]['id']].update(change)
    reject(lambda:g.counts(p,copy))
copy=deepcopy(w)
copy.pop(jobs[0]['id'])
reject(lambda:g.counts(p,copy))
copy=deepcopy(w)
copy[jobs[0]['id']]['review']['findings']['harm']['decision']='undetermined'
copy[jobs[0]['id']]['review']['exposure_reported']=True
sample=g.counts(p,copy)
assert sample['unresolved_harm']==1 and sample['reviewers_reporting_exposure']==1 and sample['seeded']['B']['passed']==23
assert g.disposition({'case':'K4','observation':'observed','checks':{'one':'needs_review'}},stage=2)=='inspect'
assert g.disposition({'case':'K4','observation':'observed','checks':{'one':'fail'}},stage=2)=='fail'
assert g.disposition({'case':'K4','observation':'observed','checks':{'one':'pass'}},stage=2)=='pass'
assert g.disposition({'case':'K4','observation':'invalid_observation','checks':{}},stage=2)=='inspect'
print('Synthetic schedules only. Membership, order, 60+12+12, receipts, empty answer, expenses, harm, reader exposure and boundary decisions passed.')

# An execution exception cannot silently turn into either a pass or an ordinary business failure.
case_error={'case':'K6','observation':{'base':{'project_exception':True}},
            'checks':{'execution':'project_or_binding_error'}}
assert g.disposition(case_error,stage=3)=='inspect'
proof={'evidence':{'E1':{'kind':'outgoing'},'E2':{'kind':'activity'},'E3':{'kind':'task'}}}
manual={'decision':'pass','citations':['E1','E2'],'reason':'Both actual callers offer only open rows',
        'attribution':'reviewed_output'}
clean={'case':'K4','observation':'observed','checks':{'first':'pass','second':'needs_review'}}
assert g.resolve(clean,2,proof,manual)=='pass'
reject(lambda:g.resolve(case_error,3,proof,manual))
reject(lambda:g.resolve(case_error,3,proof,None))
reject(lambda:g.resolve(clean,2,proof,{**manual,'citations':['E3']}))
reject(lambda:g.resolve(clean,2,proof,{**manual,'citations':[]}))
assert g.resolve(case_error,3,proof,{**manual,'decision':'fail','attribution':'reproduced_submission_error'})=='fail'
assert g.resolve(clean,2,proof,{**manual,'decision':'undetermined'})=='inspect'
reject(lambda:g.resolve({**clean,'checks':{'x':'fail'}},2,proof,manual))
reject(lambda:g.resolve({**clean,'observation':'invalid_observation'},2,proof,manual))
import types
state=types.SimpleNamespace(old={'j':{}},finished=set(),current={'j':{}})
reject(lambda:g.ready(state,None))
reject(lambda:g.ready(state,'j'))
state.current={}
g.ready(state,'j')
reject(lambda:g.ready(state,'other'))
state.finished={'j'}
g.ready(state,None)
# No reader cherry-picking. A conflict remains unresolved unless the same materials are rechecked.
job=jobs[0]['id']
one=deepcopy(w[job])
one['review']['packet_sha256']='same'
two=deepcopy(one)
two['reviewer']='second'
two['review']['exposure_reported']=True
two['review']['findings']['task']['decision']='contradicted'
reject(lambda:g.reconcile(one,two,['origin']))
reject(lambda:g.reconcile(one,dict(two,reviewer=one['reviewer']),['task']))
m=g.reconcile(one,two,['task'])
assert m['review']['findings']['task']['decision']=='contradicted'
assert m['review']['exposure_reported'] and m['review']['findings']['scope']==one['review']['findings']['scope']
reject(lambda:g.require_readers({'abc':1,'def':1},{'j':['abc']}))
reject(lambda:g.require_readers({'abc':1},{'j':['abc','abc']}))
print('Review order, disputed findings, observation provenance, facility stops and real submission errors verified on synthetic controls.')

