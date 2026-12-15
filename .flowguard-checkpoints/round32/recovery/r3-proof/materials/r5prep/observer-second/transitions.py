import sys
from itertools import product
from collections import Counter,defaultdict
m=sys.monitoring
E=m.events
I,S,L,F=E.INSTRUCTION,E.PY_START,E.LINE,E.PY_START|E.PY_RETURN|E.PY_YIELD
def f(x):
    return x+1
a,b=4,1
def case(seq,scope='local',disabled=False):
    code=f.__code__=f.__code__.replace()
    count=Counter()
    def cb(t,k):
        def op(c,o,*args):
            if c is code:
                count[t,k,o]+=1
                if t==b and disabled:return m.DISABLE
        return op
    for t in (a,b):
        m.use_tool_id(t,'observer')
        for event in (E.PY_START,E.PY_YIELD,E.PY_RETURN,E.INSTRUCTION,E.LINE,E.CALL):
            m.register_callback(t,event,cb(t,event))
    events=[]
    try:
        for action in seq:
            if action=='run':
                count.clear()
                assert f(1)==2
                events.append(tuple(sum(n for (t1,k1,o1),n in count.items() if t1==t and k1==k) for t,k in ((a,I),(b,I),(b,L),(a,S),(b,S))))
            elif action<0:
                if scope=='local': m.set_local_events(b,code,-action)
                else: m.set_events(b,-action)
            else:m.set_local_events(a,code,action)
        return events
    finally:
        for t in (a,b):
            m.set_events(t,0)
            m.set_local_events(t,code,0)
            for event in (E.PY_START,E.PY_YIELD,E.PY_RETURN,E.INSTRUCTION,E.LINE,E.CALL):
                m.register_callback(t,event,None)
            m.free_tool_id(t)

if __name__=='__main__':
 for before in ([-I],[-I,'run'],[I,-I],[I,-I,'run'],[I,'run',-I],[-S,I],[-S,I,'run'],[-L,I],[-L,I,'run']):
    groups=defaultdict(list)
    for seq in ([],[0],[F],[L],[I|L],[F|I|L],[L,I],[I,F],[I,0],[F,I],[F,L],[I|F,0],[0,F],[0,I],[0,F,I],[0,L],[0,L,I]):
        test=before+seq+[I|F,'run',0,'run']
        events=case(test)
        groups[tuple(events)].append(seq)
    print(before)
    for ev,seq in groups.items():print(ev,seq)
