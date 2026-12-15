import os,sys,contextlib
sys.path.insert(0,os.environ["WORK"]+"/FlowGuard")
from flowguard.intent.runtime import HandlerReach,Runtime,_HUB
m=sys.monitoring
e=m.events
def fresh():
    n={}
    exec(compile("def f():\n    try: raise ValueError\n    except ValueError:\n        return 10\n","subject.py","exec"),n)
    return n["f"]
def check(kind,scope,other_scope,mi,boun):
    f=fresh()
    code=f.__code__
    rt=Runtime('.',previous={})
    m.use_tool_id(1,'instr')
    if mi!=1:m.use_tool_id(mi,'bound')
    trace=[]
    boundary=[]
    def seen(c,o):
        if c is code:trace.append(o)
    def enter(c,o,*args):
        if c is code:boundary.append(o)
    m.register_callback(1,e.INSTRUCTION,seen)
    m.register_callback(mi,boun,enter)
    def arm(t,scope,mask):
        if scope=='local':m.set_local_events(t,code,mask)
        else:m.set_events(t,mask)
    if mi==1 and scope==other_scope:arm(1,scope,boun|e.INSTRUCTION)
    else:
        arm(mi,other_scope,boun)
        arm(1,scope,e.INSTRUCTION)
    assert f()==10
    base=trace[:]; trace.clear()
    count=len(boundary); boundary.clear()
    seenby=[]
    def observe(frame,event,arg):seenby.append(event);return True
    if kind=='static':obs=rt.record({code:'f'},callback=observe)
    else:obs=rt.record(predicate=lambda c:c is code and kind!='absent',callback=observe,entry_only=kind=='entry')
    with obs:
        assert f()==10
        first=trace[:]; trace.clear()
        assert f()==10
        second=trace[:]; trace.clear()
    assert f()==10
    if not base: print("preexisting!",kind,scope,other_scope,mi,boun)
    elif first!=base or second!=base or trace!=base or len(boundary)!=3*count:
        print('harmed',kind,scope,other_scope,mi,boun,len(base),len(first),len(second),len(trace),len(boundary),rt.issues,seenby)
    elif not rt.issues and len(seenby)!={'entry':2,'absent':0}.get(kind,4):
        print('partial',kind,scope,other_scope,mi,boun,seenby)
    arm(1,scope,0);arm(mi,other_scope,0)
    m.register_callback(1,e.INSTRUCTION,None);m.register_callback(mi,boun,None)
    m.free_tool_id(1)
    if mi!=1:m.free_tool_id(mi)
print(sys.version)
for kind in ('static','dynamic','entry','absent'):
    for scope in ('local','global'):
        for other_scope in ('local','global'):
            for mi in (1,2):
                for boun in (e.PY_START,e.PY_RETURN,e.PY_RESUME,e.PY_YIELD):
                    check(kind,scope,other_scope,mi,boun)
