import sys
sys.path.insert(0,'.')
import third
from third import *
from third import _HUB,_handler_program
third.KEEP=False
third.MARK.update({E.PY_THROW:"THROW",E.PY_UNWIND:"UNWIND"})
third.F |= E.PY_RESUME
def sample(scope,mask,dynamic,when='prior',disable=False):
    select,_,sites=_handler_program()
    code=select.__code__
    def foreign(flag):
        def cb(c,offset,*args):
            if c is code:
                seen[phase,flag]+=1
                if disable:return m.DISABLE
        return cb
    tool=1
    m.use_tool_id(tool,'other')
    seen=Counter()
    own=[]
    def observe(frame,event,arg):
        if frame.f_code is code:own.append(event)
        return observe
    def attach():
        if scope=='local':m.set_local_events(tool,code,mask)
        else:m.set_events(tool,mask)
    try:
        for flag in MARK:
            if mask&flag:m.register_callback(tool,flag,foreign(flag))
        if when=='prior':attach()
        phase='pre'
        assert select('first')==11
        runtime=Runtime(Path.cwd(),previous={})
        with HandlerReach(runtime) as reach:
            reach.bind(code,sites['select'])
            if when=='after_bind':attach()
            phase='first'
            with reach.test('first'):assert select('first')==11
            with runtime.record(predicate=lambda c:c is code,callback=observe) if dynamic else nullcontext():
                if when=='after_record':attach()
                phase='second'
                with reach.test('second'):assert select('first')==11
            phase='third'
            with reach.test('third'):assert select('first')==11
        phase='post'
        assert select('first')==11
        return [seen[tag,I] for tag in ('pre','first','second','third','post')],own,reach.hits,reach.issues,runtime.issues
    finally:
        m.set_events(tool,0);m.set_local_events(tool,code,0)
        for flag in MARK:
            if mask&flag:m.register_callback(tool,flag,None)
        m.free_tool_id(tool)
for scope,mask,when in product(('global',),(E.PY_THROW,E.PY_UNWIND,E.PY_RESUME,I|E.PY_THROW,I|E.PY_UNWIND),('prior','after_bind','after_record')):
    try:
        outcome=sample(scope,mask,True,when)
        print(scope,flagsname(mask),when,*outcome)
    except Exception as e:
        print(scope,flagsname(mask),when,'escaped',type(e).__name__,str(e))
