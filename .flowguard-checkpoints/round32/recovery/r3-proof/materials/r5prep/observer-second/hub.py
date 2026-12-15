from pathlib import Path
from itertools import product
from collections import Counter
from contextlib import contextmanager
import sys, tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[3] / 'tmp/observe-r5'))
from tests.intent_engine.test_shared_observer import _handler_program, HandlerReach, Runtime, _HUB
m=sys.monitoring
E=m.events
I,S,F=E.INSTRUCTION,E.PY_START,E.PY_START|E.PY_RETURN|E.PY_YIELD
base=type(_HUB).local
def candidate(self,code,*,entry=False,instructions=False):
    if not instructions:
        before=m.get_local_events(self.tool,code)
        flags=E.PY_START if entry else E.PY_START|E.PY_YIELD|E.PY_RETURN
        if before & E.INSTRUCTION and flags & ~before and any(
            t != self.tool and m.get_tool(t) is not None for t in range(6)):
            m.set_local_events(self.tool,code,before & ~E.INSTRUCTION)
            m.set_local_events(self.tool,code,before|flags)
            return
    base(self,code,entry=entry,instructions=instructions)
def apply(strategy):
    type(_HUB).local={'before':base,'candidate':candidate}[strategy]
def case(scope,kind,when,warm,disable,foreign=1,option='normal'):
    m.use_tool_id(foreign,'observer')
    select,_,sites=_handler_program()
    code=select.__code__
    seen=Counter()
    own_disabled=Counter()
    own_kept=Counter()
    def other(c,off,*args):
        if c is code:
            seen[off]+=1
            if disable:return m.DISABLE
    def attach():
        if scope=='global':m.set_events(foreign,kind)
        else:m.set_local_events(foreign,code,kind)
    def localcount(c,off):
        out=prev(c,off)
        if c is code:(own_disabled if out is m.DISABLE else own_kept)[off]+=1
        return out
    def run(who):
        with reach.test(who):
            assert select('first')==11
    try:
        m.register_callback(foreign,kind,other)
        if when=='prior':attach()
        with tempfile.TemporaryDirectory() as d:
            runtime=Runtime(Path(d),previous={})
            with HandlerReach(runtime) as reach:
                own=_HUB.tool
                prev=m.register_callback(own,I,localcount)
                try:
                    if option!='reverse':reach.bind(code,sites['select'])
                    if when=='after_bind':attach()
                    if warm:run('warm')
                    if when=='after_warm':attach()
                    if option=='entry':_HUB.local(code,entry=True)
                    for i in range(2):
                        with runtime.record({code:'READ'}):
                            if not i:
                                if option=='reverse':reach.bind(code,sites['select'])
                                if when=='late':attach()
                            run(str(i))
                            if when=='after_first' and not i:attach()
                finally:m.register_callback(own,I,prev)
            assert not reach.issues and not runtime.issues
            assert [e['phase'] for e in runtime.events]==['call','return']*2
            assert m.get_events(foreign)==(kind if scope=='global' else 0)
            assert m.get_local_events(foreign,code)==(kind if scope!='global' else 0)
            assert not reach.hits['KeyError',10]
            seen_after=Counter()
            seen_before=seen.copy()
            assert select('first')==11
            seen_after=seen-seen_before
            return ''.join(sorted(reach.hits['DéjàVu',9])),max(own_disabled.values(),default=0),len(seen_before),sum(seen_before.values()),sum(seen_after.values())
    finally:
        m.set_events(foreign,0)
        m.set_local_events(foreign,code,0)
        m.register_callback(foreign,kind,None)
        m.free_tool_id(foreign)
if __name__=='__main__':
    print(sys.version.split()[0])
    print('variant phase warm disable scope event | hit names, max disables, distinct foreign, foreign total, foreign after FG')
    for args in product(('prior','after_bind','after_warm','late','after_first'),(False,True),(False,True),('local','global'),(S,I,E.LINE,E.PY_RETURN)):
        when,warm,disable,scope,kind=args
        results=[]
        for variant in ('before','candidate'):
            apply(variant)
            results.append(case(scope,kind,when,warm,disable))
        print(*args,'|',*results)
