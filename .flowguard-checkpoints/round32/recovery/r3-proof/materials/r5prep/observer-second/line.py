from itertools import product
from collections import Counter
import sys
m=sys.monitoring
E=m.events
S,L,I=E.PY_START,E.LINE,E.INSTRUCTION
def target(x):
    try:
        raise ValueError
    except ValueError:
        return 11
def trial(plan,t=1,scope='local',other=L,off=True,ownlineno=True):
    code=target.__code__=target.__code__.replace()
    pos=[(2*i,line)for i,(line,_,c,_)in enumerate(code.co_positions()) if line==target.__code__.co_firstlineno+4]
    where=pos[0][0]
    seen=Counter()
    def callback(u,k):
        def cb(c,o,*args):
            if c is code:
                seen[u,k,i,o]+=1
                if (u==t and off or u==4 and k==I and o!=where):return m.DISABLE
        return cb
    try:
        for tool in (4,t):
            m.use_tool_id(tool,'observe')
            for f in (S,I,L):
                if f!=L or ownlineno or tool!=4:m.register_callback(tool,f,callback(tool,f))
        if scope=='local':m.set_local_events(t,code,other)
        else:m.set_events(t,other)
        for val in plan:m.set_local_events(4,code,val)
        for i in range(3):assert target(1)==11
        m.set_local_events(4,code,0)
        for i in range(3,5):assert target(1)==11
        return [seen[4,I,n,where]for n in range(3)],[sum(v for (u,k,j,o),v in seen.items() if u==t and k==L and j==n) for n in range(5)],where
    finally:
        for tool in (4,t):
            m.set_events(tool,0);m.set_local_events(tool,code,0)
            for f in (S,I,L):m.register_callback(tool,f,None)
            m.free_tool_id(tool)
if __name__=='__main__':
    for plan in ([I],[I|S],[I|L],[I|L,I],[I|L|S,I],[I|S,I],[L,I]):
        for p in (True,False):
            print(plan,p,trial(plan,ownlineno=p), trial(plan,other=S|L,ownlineno=p))
