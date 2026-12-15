import sys
sys.path.insert(0,'.')
from hub import *
from hub import _HUB,_handler_program
from contextlib import nullcontext
from types import ModuleType
F |= E.PY_RESUME
MARK = {E.PY_START:'S', E.PY_RETURN:'R', E.PY_YIELD:'Y', E.PY_RESUME:'T', E.INSTRUCTION:'I', E.LINE:'L', E.BRANCH:'B', E.CALL:'C'}
def flagsname(mask):
    return ''.join(ch for f,ch in MARK.items() if f&mask)
def foreign(hub,code):
    return tuple((t,(m.get_events(t)|m.get_local_events(t,code))&(I|F|E.LINE)) for t in range(6)
                 if t!=hub.tool and m.get_tool(t) is not None and (m.get_events(t)|m.get_local_events(t,code))&(I|F|E.LINE))
def snapshot(self,code,*,entry=False,instructions=False):
    current=m.get_local_events(self.tool,code)
    if current & I:
        for reach in self.reaches:
            if id(code) in getattr(reach,"outsiders",{}) and foreign(self,code)!=reach.outsiders[id(code)] and not reach.issues:
                reach.issues.append("external monitoring changed since bind")
    extra=I if instructions else S if entry else F
    if extra & ~current:
        outsiders=foreign(self,code)
        mask=0
        for t,events in outsiders:mask|=events
        if (mask & I and extra & ~current & mask) or (instructions and mask & E.LINE):
            raise RuntimeError(f'external INSTRUCTION or LINE blocks {code.co_qualname}')
        if instructions:
            for reach in self.reaches:
                if id(code) in reach.bindings:
                    if not hasattr(reach,'outsiders'):reach.outsiders={}
                    reach.outsiders.setdefault(id(code),outsiders)
            if mask & F & ~current:
                m.set_local_events(self.tool,code,current|extra|(mask&F))
                if KEEP:
                    self.codes[id(code)]=code
                    return
    base(self,code,entry=entry,instructions=instructions)
saved=type(_HUB).unbind
def finish(self,reach):
    for key,external in getattr(reach,'outsiders',{}).items():
        code,targets=reach.bindings[key]
        if foreign(self,code)!=external:
            reach.issues.append('external monitoring changed')
    saved(self,reach)
type(_HUB).local=snapshot
type(_HUB).unbind=finish

def run(f,scope,kind,placement='prior',disable=False,inside='handler',warm=False,fg=True,tool=1):
    select,sites=f()
    code=select.__code__
    seen=Counter()
    paused=Counter()
    live=Counter()
    phase=''
    def callback(flag):
        def cb(c,off,*args):
            if c is code:
                seen[phase,flag,off]+=1
                if disable:return m.DISABLE
        return cb
    def tally(c,off):
        result=prev(c,off)
        if c is code:(paused if result is m.DISABLE else live)[off]+=1
        return result
    def attach():
        if scope=='global':m.set_events(tool,kind)
        else:m.set_local_events(tool,code,kind)
    def detach():
        m.set_events(tool,0)
        m.set_local_events(tool,code,0)
    def call(tag):
        nonlocal phase
        phase=tag
        def once():
            actual=select('first')
            if f==ordinary:assert actual==11
            else:assert list(actual)==[11]
        if tag in ('pre','post') or not fg:once()
        else:
            with reach.test(tag):once()
    m.use_tool_id(tool,'observer')
    try:
        for event in MARK:
            if event&kind:m.register_callback(tool,event,callback(event))
        if placement=='prior':attach()
        if warm:call('pre')
        runtime=Runtime(Path.cwd(),previous={}) if fg else None
        def record():
            return runtime.record({code:'READ'}) if fg else nullcontext()
        def entry():
            if fg:
                module=ModuleType('shop')
                module.select=select
                reach.bind_entries(module,code.co_filename,'shop.py',{('select',code.co_firstlineno):'select'})
        with (record() if inside=='reverse' else nullcontext()):
            with (HandlerReach(runtime) if fg else nullcontext()) as reach:
                if fg:
                    prev=m.register_callback(_HUB.tool,I,tally)
                    if inside=='entry_first':entry()
                    reach.bind(code,sites)
                try:
                    if placement=='after_bind':attach()
                    call('warm')
                    if placement=='after_warm':attach()
                    if inside=='entry_after':entry()
                    for n in ('a','b'):
                        with (record() if inside!='reverse' else nullcontext()):
                            if placement=='late' and n=='a':attach()
                            call(n)
                            if n=='a' and placement in ('after_first','transient'):attach()
                            if n=='b' and placement=='transient':detach()
                finally:
                    if fg:m.register_callback(_HUB.tool,I,prev)
        call('post')
        if not fg:return seen
        return seen, reach.hits, list(reach.issues),reach.edit_error,list(runtime.issues),paused,live,list(runtime.events),reach.seen
    finally:
        detach()
        for event in MARK:
            if event&kind:m.register_callback(tool,event,None)
        m.free_tool_id(tool)
def ordinary():
    fn,_,sites=_handler_program()
    return fn,sites['select']
def generator():
    scope={}
    source='''def select(key):
    try:
        raise ValueError
    except ValueError:
        yield 11
'''
    exec(compile(source,'shop.py','exec'),scope)
    return scope['select'],[('ValueError',4,(5,8,5,16))]
def main(kinds,placements,insides,functions,scopes,disables,warms,tools):
    count=Counter()
    sample={}
    for args in product(functions,scopes,kinds,placements,disables,insides,warms,tools):
        fn,scope,kind,placement,disable,inside,warm,tool=args
        options=dict(f=fn,scope=scope,kind=kind,placement=placement,disable=disable,inside=inside,warm=warm,tool=tool)
        reference=run(**options,fg=False)
        seen,hits,issues,edit_error,runtime_issues,paused,live,events,edits=run(**options)
        def add(label):
            count[label]+=1
            sample.setdefault(label,(fn.__name__,scope,flagsname(kind),placement,disable,inside,warm,tool,
                                    hits,issues,edit_error,runtime_issues,
                                    dict(list((reference-seen).items())[:3]),dict(list((seen-reference).items())[:3]),
                                    max(paused.values(),default=0),len(events),edits))
        count['cases']+=1
        if seen!=reference:
            if seen-reference:add('extra_foreign')
            if reference-seen:add('missing_foreign')
        if max(paused.values(),default=0)>1:add('repeated_disable')
        if issues:
            add('unavailable')
            if hits:add('failed_with_hits')
        else:
            if next(iter(hits.values()),set())!={'warm','a','b'}:add('missed_handler')
            if fn==ordinary and hits.get(('KeyError',10)):add('false_positive')
        if edit_error:add('edit_error')
        if not edit_error and inside.startswith('entry') and edits!={'select'}:add('missed_edit')
        if runtime_issues:add('runtime_issues')
        if not runtime_issues and fn==ordinary and len(events)!=(6 if inside=='reverse' else 4):add('missing_record')
    print('KEEP',KEEP,count,flush=True)
    for label,args in sample.items():print(label,args)
if __name__=='__main__':
    print(sys.version.split()[0],flush=True)
    KEEP=False
    if sys.argv[1]=='stable':
        for KEEP in (False,):
            main((S,E.PY_RETURN,E.PY_YIELD,E.LINE,E.PY_RESUME,F,F|E.LINE|E.BRANCH),['prior'],['handler','reverse','entry_first','entry_after'],[ordinary,generator],['local','global'],[False,True],[False,True],[1])
    if sys.argv[1]=='late':
        for event in (S,E.PY_RETURN,E.PY_YIELD,E.LINE,I,I|S):
            print('testing',flagsname(event),flush=True)
            main((event,),['after_bind','after_warm','late','after_first'],['handler','reverse','entry_first','entry_after'],[ordinary],['local','global'],[False,True],[False],[1])
    if sys.argv[1]=='instruction':
        main((I,I|S,I|F,I|E.PY_RETURN,I|E.LINE),['prior'],['handler','reverse','entry_first','entry_after'],[ordinary],['local','global'],[False,True],[False,True],[1])
    if sys.argv[1]=='transient':
        main((I,S,E.PY_RETURN),['transient'],['handler','reverse','entry_first','entry_after'],[ordinary],['local','global'],[False,True],[False],[1])
