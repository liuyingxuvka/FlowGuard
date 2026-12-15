from pathlib import Path
from types import SimpleNamespace as NS
import json, sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent/'monitor'))
from capture import watch
from flowguard.intent import plugin, vitest
import flowguard
assert Path(flowguard.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
path=Path(os.environ['FG_BOUNDARY_CAPTURE'])
src='function size(input) { return input.length <= 2; }'
points=[dict(id=key,name='SIZE',params=['input'],old_params=['input'],anchored=True,copies=[], numbers=[2],
             source=src,old_source=src,skip='',old_skip='',call='size') for key in ('a','b')]
data=dict(files={'a.js':dict(points=points)})
calls=[dict(id='a',args=['xx'])]
sys.setprofile(watch)
try:
    rows,_,_,cuts,sent,shared=vitest.closed_rows(data,calls)
    points=[dict(anchor=NS(owner=False),target=key,file=key+'.py',qual='size') for key in ('a','b')]
    item=plugin.compare_copies('SIZE',points,[],lambda p:'def size(x): return len(x)<=2',None,lambda key:key)
finally:
    sys.setprofile(None)
def found(key):
    return json.loads((path/(key+str(os.getpid()))).read_bytes())
web=found('web')
assert web['sent']==sent
assert web['groups']==[dict(name='SIZE',records=[['xx']], inputs=shared['SIZE'],num_members=2,both=True,have_baseline=True)]
assert found('group')==dict(name='SIZE',records=[],inputs=[],num_members=2,ran=item.ran)
print('both capture paths ok',len(shared['SIZE']),web['jobs'],sent)

