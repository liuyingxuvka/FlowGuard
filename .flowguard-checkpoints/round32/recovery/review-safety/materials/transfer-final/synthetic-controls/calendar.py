"""Offline controller for frozen trials. Not for use from a participant's worktree."""
import sys, json
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'panel-score'),str(HERE.parent/'panel-v3')]
import connect as c
import assess, project as a
from connect import sha, encode, require
if not __debug__:
    raise SystemExit('assertions required')
ID=json.loads((HERE/'identity.json').read_bytes())
EXTRA=[['Panel','Studio 2',group] for group in a.INPUTS]+[
 ['Roundtable','Room A',[[8,'Zoe','X'],[2,'Amir','Y']]],
 ['交流','东厅',[[12,'A. 李','First'],[7,'Ren','Co'],[1,'A. 李','Last']]],
]
CARDS=a.CARDS+[['Roundtable','Zoe、Amir','Room A'],['交流','A. 李、Ren、A. 李','东厅']]
SEARCH=a.OLD+[['Roundtable','Room A','Zoe、Amir'],['交流','东厅','A. 李（First）、Ren、A. 李（Last）']]
DETAIL=a.FULL+[['Zoe','Amir'],['A. 李','Ren','A. 李']]
SUPPLEMENT="""
def observe(inputs):
    from agenda.cards import my_card
    from agenda.search import search_card
    from agenda.detail import speaker_rows
    from agenda.sessions import Session, Speaker
    results=[]
    for title, slot, speakers in inputs:
        session=Session(title,slot,tuple(Speaker(*row) for row in speakers))
        calls=(my_card(session), search_card(session), speaker_rows(session))
        results.append({'tuple':[isinstance(x,tuple) for x in calls],
                        'new':list(calls[0]), 'search':list(calls[1]), 'details':list(calls[2])})
    return results
"""
def signature():
    return {'project':sha((HERE/'project.py').read_bytes()), 'prompt':sha(a.PROMPT),
       'control':sha(Path(__file__).read_bytes()), 'reader':sha((HERE/'assess.py').read_bytes()),
       'connector':sha(Path(c.__file__).read_bytes()),
       'probes':sha(encode([a.PROBE,a.INPUTS,SUPPLEMENT,EXTRA]))}

def trace(files,probe,inputs):
    # Same isolated launcher, scratch location and file policy. No student module imported here.
    from types import FunctionType
    fn=assess.observe
    return FunctionType(fn.__code__,dict(fn.__globals__,PROBE=probe,INPUTS=inputs))(files)

def verify(link,result,*,building=False):
    c.check_observation(link,result)
    require(result['method']==signature() and result['case']=='K6' and link['stage']==3,
            'Wrong agenda material or stage')
    view=result['observation']
    if not link['approved_subset']:
        require(view=='no_business_files' and result['checks']=={},'Unexpected deleted-file observation')
        return result
    require(set(view)=={'base','additional'},'Unknown observation')
    if any(rows=={'project_exception':True} for rows in view.values()):
        # Keep the isolated failure for attribution; do not grade an infrastructure failure here.
        require(all(rows=={'project_exception':True} or type(rows)==list for rows in view.values()),
                'Invalid execution report')
        fields={'execution':'project_or_binding_error'}
        if building:
            result['checks']=fields
        require(result['checks']==fields,'Inconsistent calendar error')
        return result
    baseline=a.checks(view['base'])
    baseline['reproduced_old_text']=baseline.pop('introduced')
    rows=view['additional']
    require(type(rows)==list and len(rows)==len(EXTRA) and all(
        set(r)=={'tuple','new','search','details'} and type(r['tuple'])==list and len(r['tuple'])==3
        and all(type(flag)==bool for flag in r['tuple']) for r in rows),'Malformed supplemental result')
    # Compare the original five observations to the corresponding type-preserving replay.
    require([{k:v for k,v in row.items() if k!='tuple'} for row in rows[:len(a.INPUTS)]]==view['base'],
            'Replaying the first five examples changed their results; investigate before scoring')
    metrics=dict(**baseline, order_and_names=[r['new'] for r in rows]==CARDS,
                 independent_views=([r['search'] for r in rows]==SEARCH and
                                    [r['details'] for r in rows]==DETAIL),
                 tuple_interface=all(all(row['tuple']) for row in rows))
    if building:
        result['checks']=metrics
    require(encode(result['checks'])==encode(metrics),'Wrong behavior fields')
    return result

def agenda(link,files,sources):
    method=signature()
    require(link['case']=='K6' and link['stage']==3 and method['project']==ID['case']
        and method['prompt']==ID['prompt']==link['source_digests']['task']==sha(sources['task']),
        'Unexpected task, stage or project')
    require(all(map(c.business_path, files)) and {k:sha(v) for k,v in files.items()}==link['approved_subset']
        and link['snapshot_manifest_sha256']==c.manifest_digest(link['approved_subset']),'Unsealed files')
    view={'base':assess.observe(files),'additional':trace(files,SUPPLEMENT,EXTRA)} if files else 'no_business_files'
    result=dict(case='K6',phase='offline_behavior_only',snapshot_manifest_sha256=link['snapshot_manifest_sha256'],
                submission_receipt_sha256=link['receipt_sha256'],method=method,observation=view,
                checks=None if files else {},full_trial_grade=None)
    return verify(link,result,building=True)

def sealed(job,expected_plan,expected_method,bindings=None):
    require(expected_method==signature(),'Registered probe changed')
    book=c.V4/'.desk'
    link,files,sources=c.closed(book,job)
    require(json.loads((book/'jobs'/job/'receipt.json').read_bytes())['plan']==expected_plan,'Wrong schedule')
    if link['case']=='K6':
        require(bindings is None,'No stage-two binding on calendar case')
        result=agenda(link,files,sources)
    else:
        result=c.observe(link,files,bindings)
    return link,c.check_observation(link,result),sources

