"""Independent exercise of actual event delivery with another tool enabled."""
from pathlib import Path
import sys, tempfile
sys.path.insert(0,str(Path.cwd()))
from tests.intent_engine.test_shared_observer import _handler_program, HandlerReach, Runtime, _HUB
m=sys.monitoring
if sys.argv[1]=='candidate':
    local=type(_HUB).local
    def combine(self,code,*,entry=False,instructions=False):
        if not instructions:
            before=m.get_local_events(self.tool,code)
            flags=m.events.PY_START if entry else m.events.PY_START|m.events.PY_YIELD|m.events.PY_RETURN
            if before & m.events.INSTRUCTION and flags & ~before and any(
                t != self.tool and m.get_tool(t) is not None for t in range(6)):
                m.set_local_events(self.tool,code,before & ~m.events.INSTRUCTION)
                m.set_local_events(self.tool,code,before|flags)
                return
        local(self,code,entry=entry,instructions=instructions)
    type(_HUB).local=combine
def case(front,kind,placement,reverse,variant):
    tool=m.COVERAGE_ID
    m.use_tool_id(tool,'observer')
    try:
        seen=[]
        select,_,sites=_handler_program()
        code=select.__code__
        def other(c,*args):
            if c is code:seen.append(c)
        m.register_callback(tool,kind,other)
        def attach():
            if placement=='global':m.set_events(tool,kind)
            else:m.set_local_events(tool,code,kind)
        if front:attach()
        with tempfile.TemporaryDirectory() as d:
            runtime=Runtime(Path(d),previous={})
            with HandlerReach(runtime) as reach:
                if not reverse:reach.bind(code,sites['select'])
                if not front:attach()
                if variant=='entry':
                    _HUB.local(code,entry=True)
                for turn in ('first','second','control'):
                    with reach.test(turn),runtime.record({code:'READ'}):
                        if reverse:reach.bind(code,sites['select'])
                        if turn=='control':assert select('ok')==7
                        else:assert select('first')==11
            assert not reach.issues and not runtime.issues
            assert [e['phase'] for e in runtime.events]==['call','return']*3
            assert m.get_events(tool)==(kind if placement=='global' else 0)
            assert m.get_local_events(tool,code)==(kind if placement!='global' else 0)
            if kind in (m.events.PY_START,m.events.PY_RETURN):assert len(seen)==3
            return reach.hits[('DéjàVu',9)]=={'first','second'} and not reach.hits[('KeyError',10)]
    finally:
        m.set_events(tool,0)
        m.set_local_events(tool,code,0)
        m.register_callback(tool,kind,None)
        m.free_tool_id(tool)
from itertools import product
n=0;bad=[]
for arg in product([True,False],(1,4,8,64,32,2),('global','local'),(False,True),('entry','full')):
    n+=1
    if not case(*arg):bad.append(arg)
print(sys.version_info[:2],sys.argv[1],n,len(bad))
if bad:print(bad[:2])
