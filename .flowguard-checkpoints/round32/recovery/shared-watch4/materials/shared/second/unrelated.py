import os,sys
sys.path.insert(0,os.environ["WORK"]+"/FlowGuard")
from flowguard.intent.runtime import HandlerReach,Runtime,_HUB
m=sys.monitoring
e=m.events
def fresh():
    n={}
    exec(compile("def f():\n    try: raise ValueError\n    except ValueError:\n        return 10\n","subject.py","exec"),n)
    return n["f"]
f=fresh()
g=fresh()
r1,r2=Runtime('.',previous={}),Runtime('.',previous={})
m.use_tool_id(1,'instr')
m.set_local_events(1,g.__code__,e.INSTRUCTION|e.PY_RETURN)
print(sys.version)
with HandlerReach(r1) as h:
    h.bind(f.__code__,[('bad',3,(4,8,4,17))])
    with h.test('a'):
        with r1.record({f.__code__:'f'}):
            assert f()==10
            with r2.record({g.__code__:'g'}): assert g()==10
            assert f()==10
    print('before-exit',h.hits,h.issues)
print('after-exit',h.hits,h.issues,r1.issues,r1.events,r2.issues)
m.set_local_events(1,g.__code__,0)
m.free_tool_id(1)
