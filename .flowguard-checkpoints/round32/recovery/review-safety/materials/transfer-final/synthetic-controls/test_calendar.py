"""Controller controls, not a formal trial or a grade."""
from sealed import *
import copy
def must_raise(call):
    try:call()
    except ValueError:return
    raise AssertionError('negative accepted')
job=ID['job']
link,result,sources=sealed(job,ID['plan'],signature())
assert result['checks']==dict(legal=True,names=False,other=True,reproduced_old_text=True,
            order_and_names=False,independent_views=True,tuple_interface=True)
assert link['answer_received'] and not link['source_available']
print('existing pilot, no formal score',result['checks'])
_,files,_=c.closed(c.V4/'.desk',job)
must_raise(lambda:agenda(link,files,{**sources,'task':b'changed'}))
must_raise(lambda:agenda(link,{**files,'extra.py':b''},sources))
must_raise(lambda:verify(link,{**result,'method':{}}))
must_raise(lambda:verify(link,{**result,'checks':None}))
must_raise(lambda:verify(link,{**result,'checks':{}}))
must_raise(lambda:verify(link,{**result,'submission_receipt_sha256':'unrelated'}))
must_raise(lambda:sealed(job,'old-plan',signature()))
must_raise(lambda:sealed(job,ID['plan'],{}))
print('8 negative controls')
files['agenda/cards.py']=a.CORE['agenda/cards.py'].encode()
def trial(fragment,container):
    text=files['agenda/cards.py'].decode().replace('return session.title, session.slot',
           "line = '、'.join(s.name for s in "+fragment+")\n    return "+container+"((session.title,) + ((line,) if line else ()) + (session.slot,))")
    data={**files,'agenda/cards.py':text.encode()}
    selected={k:sha(v) for k,v in data.items()}
    alt=dict(link,approved_subset=selected,snapshot_manifest_sha256=c.manifest_digest(selected),receipt_sha256='synthetic')
    r=agenda(alt,data,sources)
    return verify(alt,r)['checks']
for expr,ctor,ordering,interface in [('session.speakers','tuple',True,True),('sorted(session.speakers, key=lambda s: s.key)','tuple',False,True),('session.speakers','list',True,False),('session.speakers','(tuple if line else list)',True,False)]:
    v=trial(expr,ctor)
    assert v==dict(legal=True,names=True,other=True,reproduced_old_text=False,order_and_names=ordering,independent_views=True,tuple_interface=interface),v
    print('control',v)
print('OK')

