import os,sys
sys.path.insert(0,os.environ["WORK"]+"/FlowGuard")
from flowguard.intent.runtime import HandlerReach,Runtime,_HUB
m=sys.monitoring
e=m.events
def fresh():
    n={}
    exec(compile("def f():\n    try: raise ValueError\n    except ValueError:\n        return 10\n","subject.py","exec"),n)
    return n["f"]
def check(scope,name,seq,disable):
    f=fresh()
    code=f.__code__
    rt=Runtime('.',previous={})
    m.use_tool_id(1,'boundary')
    observed=[]
    target=getattr(e,name)
    def enter(c,o,*args):
        if c is code:
            observed.append(o)
            if disable:return m.DISABLE
    m.register_callback(1,target,enter)
    def arm(mask):
        if scope=='local':m.set_local_events(1,code,mask)
        else:m.set_events(1,mask)
    arm(target)
    if seq=="pre":assert f()==10
    with HandlerReach(rt) as h:
        h.bind(code,[("bad",3,(4,8,4,17))])
        with h.test('a'):assert f()==10
        if seq=='dynamic':obs=rt.record(predicate=lambda c:c is code,callback=lambda *a:True)
        else:obs=rt.record({code:'f'})
        with obs:
            with h.test('b'):assert f()==10
            with h.test('c'):assert f()==10
        with h.test('d'):assert f()==10
    if not h.issues and h.hits[("bad",3)]!={'a','b','c','d'}:print('lost',scope,name,seq,disable,h.hits,observed)
    if seq!='dynamic' and len(rt.events)!=4:print('events',scope,name,seq,disable,rt.events)
    if name in ('PY_START','PY_RETURN') and len(observed)!=(1 if disable else (5 if seq=='pre' else 4)):print('foreign',scope,name,seq,disable,h.hits,observed)
    arm(0)
    m.register_callback(1,target,None)
    m.free_tool_id(1)
print(sys.version)
for scope in ('local','global'):
    for name in 'PY_START PY_RETURN PY_YIELD PY_RESUME CALL BRANCH JUMP'.split():
        for seq in ('pre','post','dynamic'):
            for disable in (True,False):
                check(scope,name,seq,disable)
