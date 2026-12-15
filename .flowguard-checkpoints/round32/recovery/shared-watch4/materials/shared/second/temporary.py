import os,sys
sys.path.insert(0,os.environ["WORK"]+"/FlowGuard")
from flowguard.intent.runtime import HandlerReach,Runtime,_HUB
m=sys.monitoring
e=m.events
class Probe:
    def __init__(self, runtime, code, name, mode,scope):
        self.rt=runtime
        self.code=code
        self.name=name
        self.flag=getattr(e,name)
        self.mode=mode
        self.scope=scope
        self.seen=[]
        self.logs=[]
        m.use_tool_id(1,'ordinary')
        m.register_callback(1,self.flag,self.event)
    def event(self,c,*args):
        if c is self.code:self.seen.append(args[0])
        if self.mode=='disable':return m.DISABLE
    def arm(self,on=True):
        if self.scope=='local':m.set_local_events(1,self.code,self.flag if on else 0)
        else:m.set_events(1,self.flag if on else 0)
    def close(self):
        self.arm(False); m.register_callback(1,self.flag,None);m.free_tool_id(1)
    def run(self,f):
        with HandlerReach(self.rt) as h:
            h.bind(self.code,[("bad",3,(4,8,4,17))])
            with h.test("a"):assert f()==10
            self.arm()
            with h.test("b"):assert f()==10
            self.arm(False)
            with h.test("c"):assert f()==10
        got=h.hits.get(("bad",3),set())
        if not h.issues and got!={'a','b','c'}:
            print("wrong!",self.name,self.mode,self.scope,got,self.seen)
        self.close()
def fresh():
    n={}
    exec(compile("def f():\n    try: raise ValueError\n    except ValueError:\n        return 10\n","subject.py","exec"),n)
    return n["f"]
print(sys.version)
for mode in ('normal','disable'):
    for scope in ('local','global'):
        for name in 'PY_START PY_RETURN PY_RESUME PY_YIELD INSTRUCTION LINE CALL JUMP BRANCH'.split():
            f=fresh()
            p=Probe(Runtime('.',previous={}),f.__code__,name,mode,scope)
            p.run(f)
