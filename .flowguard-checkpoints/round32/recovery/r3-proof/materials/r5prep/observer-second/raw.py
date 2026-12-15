import sys
from collections import Counter
from itertools import product
m = sys.monitoring
E = m.events
EVENTS = [E.PY_START,E.PY_RETURN,E.PY_RESUME,E.PY_YIELD,E.LINE,E.INSTRUCTION,E.BRANCH,E.CALL,E.JUMP]
I = E.INSTRUCTION
S = E.PY_START
F = S|E.PY_RETURN|E.PY_YIELD
def f(key):
    try:
        if key == 'first':
            raise RuntimeError
        return {'ok': 7}[key]
    except RuntimeError: return 11
    except KeyError: return 13

def one(a,b,e,warm,disable,mode,when='prior',scope='local'):
    code=f.__code__=f.__code__.replace()
    count = Counter()
    def callback(t,k):
        def observe(c,off,*args):
            if c is code:
                count[t,k,off]+=1
                if t==b and disable or (t==a and k==I and off!=target):
                    return m.DISABLE
        return observe
    target = min(2*n for n, (line,*_) in enumerate(code.co_positions()) if line==f.__code__.co_firstlineno+5)
    def attach():
        if scope=='global':m.set_events(b,e)
        else:m.set_local_events(b,code,e)
    try:
        for t in (a,b):
            m.use_tool_id(t,'probe')
            for k in EVENTS:
                m.register_callback(t,k,callback(t,k))
        if when=='prior':attach()
        if mode=='reverse':m.set_local_events(a,code,F)
        if mode=='combo':m.set_local_events(a,code,I|F)
        else:m.set_local_events(a,code,I|(F if mode=='reverse' else 0))
        if when=='after_bind':attach()
        if warm:assert f('first') == 11
        if when=='after_warm':attach()
        if mode=='candidate':
            m.set_local_events(a,code,0)
            m.set_local_events(a,code,I|F)
        if mode=='split':
            m.set_local_events(a,code,F)
            m.set_local_events(a,code,I|F)
        if mode=='before':m.set_local_events(a,code,I|F)
        if when=='late':attach()
        assert f('first')==11
        assert f('first')==11
        own = {off:n for (t,k,off),n in count.items() if t==a and k==I}
        other = {(k,off):n for (t,k,off),n in count.items() if t==b}
        start = sum(n for (t,k,_),n in count.items() if t==a and k==S)
        ret = sum(n for (t,k,_),n in count.items() if t==a and k==E.PY_RETURN)
        return own,other,start,ret,target
    finally:
        for t in (a,b):
            m.set_events(t,0)
            m.set_local_events(t,code,0)
            for k in EVENTS:m.register_callback(t,k,None)
            m.free_tool_id(t)

def totals():
 for mode in ('before','candidate','split','combo','reverse'):
    fail = Counter()
    sample = {}
    for args in product((1,5),(0,S,F,I,E.LINE,E.BRANCH,E.PY_RETURN,E.PY_RESUME,E.PY_YIELD,E.CALL,E.JUMP,S|I,I|E.LINE,I|F|E.LINE|E.BRANCH),(False,True),(False,True),('prior','after_bind','after_warm','late'),('global','local')):
        b,e,warm,disable,when,scope=args
        a=4
        own,other,start,ret,target=one(a,b,e,warm,disable,mode,when,scope)
        wt_own,wt_other,_,_,_=one(a,b,e,warm,disable,'combo','prior',scope)
        def bad(desc):
            fail[desc]+=1
            if desc not in sample:sample[desc]=args,(own,other,start,ret,target),(wt_own,wt_other)
        if own.get(target,0)!=2+warm:bad('miss')
        if any(n>1 for off,n in own.items() if off!=target):bad('own_reenabled')
        if start!=2+(warm and mode in ('combo','reverse')) or ret!=start:bad('boundary')
        if disable and any(n>1 for n in other.values()):bad('foreign_reenabled')
        if not disable:
            if set(other)!=set(wt_other):bad('foreign_missing')
            elif any(n!=2+(warm and when in ('prior','after_bind')) for n in other.values()):bad('foreign_count')
        if disable and set(other)!=set(wt_other):bad('foreign_disabled_missing')
    print(mode,fail)
    for k in sample:print(k,sample[k])
if __name__=='__main__':totals()
