from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys

work, parent = map(Path, sys.argv[1:])
fixtures=work/'FlowGuard/tests/intent_engine/fixtures'
sys.path.insert(0,str(fixtures))
from count_runs import count, settle
from reference_projects import build
assert subprocess.check_output(['git','-C',str(work/'FlowGuard'),'rev-parse','HEAD'],text=True).strip().startswith('4bf1f90f')
root=parent/'project'
build('known',root)
settle()
for slot,args in enumerate((('check',),('check',),('check','--static'))):
    measured,run=count(work/'venv/bin/python',root,'flowguard',*args,out=parent/f'prep-{slot}.json')
    assert run.returncode==0 and measured['map_builds']>0

from flowguard.intent import cli
files={str(root/rel):rel for rel in ('.flowguard/known.toml','app/orders.py','pyproject.toml')}
reads={rel:Counter() for rel in files.values()}
def audit(event,args):
    if event!='open' or not isinstance(args[0],(str,bytes)):
        return
    key=files.get(os.fsdecode(args[0]))
    if key is None:
        return
    stack=[]
    frame=sys._getframe().f_back
    while frame is not None and len(stack)<7:
        name=frame.f_code.co_filename
        if '/flowguard/' in name:
            stack.append(name.rsplit('/flowguard/',1)[1]+':'+frame.f_code.co_name)
        frame=frame.f_back
    reads[key][' -> '.join(stack)] += 1
sys.addaudithook(audit)
from contextlib import redirect_stdout
from io import StringIO
buf=StringIO()
with redirect_stdout(buf):
    result=cli.main(['--root',str(root),'new-task'])
assert result==0 and 'known.weekend' in buf.getvalue()
print(json.dumps({key:dict(rows) for key,rows in reads.items()},indent=2))
